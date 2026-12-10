// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The boot animator and dashboard share one presentation lock. Dashboard
// readiness requests retirement after fb0 preparation; a separate release
// acknowledgement proves the animator restored that framebuffer before input.
// A prepared userspace frame replaces the kernel's static Microsoft frame.
use super::fbdev::{Framebuffer, Rotation};
use mixos_j36::boot_splash;
use std::{fs::{self, File, OpenOptions}, io, os::fd::AsRawFd,
    path::Path, sync::mpsc, thread, time::{Duration, Instant}};

pub const READY: &str = "/run/mixos-ui-ready";
pub const RELEASE: &str = "/run/mixos-splash-release";
const LOCK: &str = "/run/mixos-display.lock";
extern "C" { fn flock(fd: i32, operation: i32) -> i32; }

pub struct DisplayLock(File);
pub struct Guard<'a>(&'a File);
impl DisplayLock {
    pub fn open() -> io::Result<Self> { Self::at(Path::new(LOCK)) }
    fn at(path: &Path) -> io::Result<Self> {
        let file = OpenOptions::new().read(true).write(true).create(true).truncate(false).open(path)?;
        if !file.metadata()?.is_file() {
            return Err(io::Error::new(io::ErrorKind::InvalidData,"display lock is not a regular file"));
        }
        Ok(Self(file))
    }
    pub fn acquire(&self) -> io::Result<Guard<'_>> {
        loop {
            if unsafe { flock(self.0.as_raw_fd(),2) } == 0 { return Ok(Guard(&self.0)); }
            let error=io::Error::last_os_error();
            if error.kind()!=io::ErrorKind::Interrupted { return Err(error); }
        }
    }
}
impl Drop for Guard<'_> {
    fn drop(&mut self) { unsafe { flock(self.0.as_raw_fd(),8); } }
}

#[derive(Clone,Copy,Debug,PartialEq,Eq)]
pub enum Release { Pending, Confirmed, Unconfirmed }
pub fn release_state()->Release {parse_release(&fs::read_to_string(RELEASE).unwrap_or_default())}
fn parse_release(value:&str)->Release {
    match value.trim(){"confirmed"|"not-started"=>Release::Confirmed,"unconfirmed"=>Release::Unconfirmed,_=>Release::Pending}
}
fn publish_release(confirmed:bool)->io::Result<()> {
    let temporary=format!("{RELEASE}.new");
    fs::write(&temporary,if confirmed{"confirmed\n"}else{"unconfirmed\n"})?;
    fs::rename(temporary,RELEASE)
}

// Clear/present the complete queried logical framebuffer. The shared artwork
// stays proportional, while its background extends across the whole display.
// Target/source allocations are reused for every frame; no device state here.
pub fn render(target: &mut [u8], width: usize, height: usize, _source: &mut [u32], phase: usize) {
    assert_eq!(target.len(),width*height*4);
    let mut screen=super::new_screen(File::open("/dev/null").expect("preview sink"),width,height);
    super::native_splash::Scene::new(&mut screen).draw(&mut screen,phase);
    target.copy_from_slice(&screen.pixels);
}

pub fn run(rotation: Rotation) -> io::Result<()> {
    let lock=DisplayLock::open()?;
    let mut failures=0u32;
    let mut framebuffer=loop {
        if Path::new(READY).exists() { publish_release(true)?;return Ok(()); }
        match Framebuffer::open_for_splash(rotation) {
            Ok(framebuffer)=>break framebuffer,
            Err(error)=>{
                if failures%20==0 { eprintln!("Diamond spinner waiting for framebuffer: {error}"); }
                failures=failures.wrapping_add(1);
                thread::sleep(Duration::from_millis(250));
            }
        }
    };
    framebuffer.rotation=rotation.landscape(framebuffer.layout.width,framebuffer.layout.height);
    let (width,height)=framebuffer.dimensions();
    let mut screen=super::new_screen(framebuffer.file_clone()?,width,height);
    let mut scene=super::native_splash::Scene::new(&mut screen);
    // A native CPU spinner is valid before the signed GPU firmware arrives.
    // Do not keep the user on a static Microsoft screen for the old 30 s wait.
    // Keep the static frame only until the first complete spinner commit.
    let mut gpu_attempted=false;
    let mut gpu_pending=None;
    let viewport=boot_splash::Viewport::new(width,height).expect("validated display geometry");
    let(top,bottom,left,right)=viewport.animation_bounds();
    let dirty=(left.saturating_sub(2),top.saturating_sub(2),(right+2).min(width),(bottom+2).min(height));
    let start=Instant::now();let mut ready=false;
    loop {
        let frame=Instant::now();
        if ready && !gpu_attempted && !Path::new(READY).exists()
            && !Path::new("/run/mixos-shutdown").exists()
            && Path::new("/run/mixos-gpu-firmware-ready").is_file() {
            gpu_attempted=true;
            let (tx,rx)=mpsc::sync_channel(1);
            let rotation=framebuffer.rotation.degrees();
            thread::spawn(move||{let _=tx.send(super::super::Gpu::open_alcatel(width,height,rotation,"spinner"));});
            gpu_pending=Some(rx);
        }
        if let Some(rx)=&gpu_pending {
            match rx.try_recv() {
                Ok(Ok(gpu))=>{framebuffer.invalidate();screen.gpu=Some(gpu);gpu_pending=None;eprintln!("Diamond spinner: native vector rendering on Adreno; KMS page-flip pacing");},
                Ok(Err(error))=>{gpu_pending=None;eprintln!("Diamond spinner: hardware path unavailable ({error}); continuing native CPU fallback");},
                Err(mpsc::TryRecvError::Disconnected)=>{gpu_pending=None;eprintln!("Diamond spinner: hardware startup worker stopped");},
                Err(mpsc::TryRecvError::Empty)=>{},
            }
        }
        scene.draw(&mut screen,boot_splash::spin_phase(start.elapsed().as_micros()));
        {
            let _guard=lock.acquire()?;
            // Check inside the writer lock, so a prepared spinner frame can
            // never overwrite a dashboard that just declared itself ready.
            if Path::new(READY).exists() || Path::new("/run/mixos-shutdown").exists() {
                drop(_guard);
                // A pending opener has not rendered. Retire it before acknowledging display release.
                if let Some(rx)=gpu_pending.take(){if let Ok(Ok(gpu))=rx.recv(){let _=gpu.finish();}}
                let confirmed=if let Some(gpu)=screen.gpu.take(){gpu.finish()}
                    else if let Some(retiring)=screen.retiring.take(){retiring.finish()}
                    else{!screen.gpu_scanout_unconfirmed};
                publish_release(confirmed)?;
                return Ok(());
            }
            let committed=if let Some(gpu)=&mut screen.gpu {
                match gpu.present_completed() {
                    Ok(())=>true,
                    Err(error)=>{
                        eprintln!("Diamond spinner GPU frame failed: {error}; preparing CPU fallback");
                        screen.retire_gpu();framebuffer.invalidate();scene.invalidate();scene.draw(&mut screen,boot_splash::spin_phase(start.elapsed().as_micros()));
                        false
                    },
                }
            }else if screen.gpu_released()&&!screen.gpu_scanout_unconfirmed{
                framebuffer.present_region(&screen.pixels,dirty)?;true
            }else{false};
            if !ready && committed {
                fs::write("/run/mixos-splash-ready","diamond-first-frame-committed\n")?;
                eprintln!("Diamond spinner: first frame committed; waiting for dashboard handoff");
                ready=true;
            }
        }
        // A successful GPU frame has already waited for the real display's
        // vblank. The fallback has a 60 Hz ceiling, never an extra fixed delay.
        if screen.gpu.is_none() {
            if let Some(wait)=Duration::from_micros(16_667).checked_sub(frame.elapsed()){thread::sleep(wait);}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn prepared_dashboard_never_substitutes_for_confirmed_spinner_release() {
        for state in ["","pending\n","starting\n","dashboard-fb-prepared\n"] {assert_eq!(parse_release(state),Release::Pending);}
        assert_eq!(parse_release("confirmed\n"),Release::Confirmed);
        assert_eq!(parse_release("not-started\n"),Release::Confirmed);
        assert_eq!(parse_release("unconfirmed\n"),Release::Unconfirmed);
    }
    #[test]
    fn frames_move_and_clear_the_whole_display_at_any_aspect_ratio() {
        for (w,h) in [(1024,600),(640,480),(1280,720),(600,1024),(1001,601)] {
            let mut source=vec![0;boot_splash::WIDTH*boot_splash::HEIGHT];
            let mut a=vec![0xa5;w*h*4];let mut b=a.clone();
            // A quarter-turn is identical for this symmetric octahedron.
            render(&mut a,w,h,&mut source,0);render(&mut b,w,h,&mut source,128);
            assert!(a!=b,"spinner must change between nonsymmetric phases");
            for pixel in a.chunks_exact(4) {
                assert_eq!(pixel[3],255,"every visible pixel is opaque, including margins");
                assert_ne!(pixel,&[0xa5;4],"no inherited pixel survives");
            }
            // The old Alcatel path left these entire side bands pure black.
            if w==1024 {
                for y in 0..h {
                    let at=y*w*4;
                    for x in (0..112).chain(912..1024) {
                        assert_eq!(&a[at+x*4..at+x*4+4],&a[at+112*4..at+113*4]);
                        assert_eq!(&a[at+x*4..at+x*4+4],&b[at+x*4..at+x*4+4]);
                    }
                }
            }
        }
    }

    #[test]
    fn full_landscape_spinner_clears_both_rotated_scanouts_without_touching_padding() {
        use super::super::fbdev::{Bitfield,FixInfo,Layout,VarInfo};
        let channel=|offset|Bitfield{offset,length:8,msb_right:0};
        let var=VarInfo{xres:600,yres:1024,xres_virtual:608,yres_virtual:1030,
            xoffset:3,yoffset:2,bits_per_pixel:32,red:channel(16),green:channel(8),
            blue:channel(0),transp:channel(24),..VarInfo::default()};
        let fix=FixInfo{line_length:2432,smem_len:2432*1030,visual:2,..FixInfo::default()};
        let layout=Layout::validate(&var,&fix).unwrap();
        let mut source=vec![0;boot_splash::WIDTH*boot_splash::HEIGHT];
        let mut frame=vec![0xa5;1024*600*4];
        render(&mut frame,1024,600,&mut source,128);
        for rotation in [Rotation::R90,Rotation::R270] {
            let mut scanout=vec![0xa5;fix.smem_len as usize];
            layout.copy_rgb(&mut scanout,&frame,rotation).unwrap();
            for (row,bytes) in scanout.chunks_exact(2432).enumerate() {
                if !(2..1026).contains(&row) {
                    assert!(bytes.iter().all(|v|*v==0xa5));
                    continue;
                }
                assert!(bytes[..12].iter().chain(bytes[2412..].iter()).all(|v|*v==0xa5));
                for px in 0..600 {
                    // Independent explicit inverse of each physical landscape.
                    let py=row-2;
                    let (x,y)=if rotation==Rotation::R90 {(py,599-px)} else {(1023-py,px)};
                    let at=(y*1024+x)*4;
                    assert_eq!(&bytes[12+px*4..16+px*4],&frame[at..at+4],"{rotation:?} {px},{py}");
                }
            }
        }
    }

    #[test]
    fn dashboard_ready_under_lock_prevents_a_queued_spinner_write() {
        use std::sync::mpsc;
        let path=std::env::temp_dir().join(format!("diamond-handoff-{}",std::process::id()));
        let ready=path.with_extension("ready");
        let _=fs::remove_file(&ready);
        let dashboard=DisplayLock::at(&path).unwrap();
        let animator=DisplayLock::at(&path).unwrap();
        let guard=dashboard.acquire().unwrap();
        let (tx,rx)=mpsc::channel();
        let check=ready.clone();
        let worker=thread::spawn(move||{
            let _guard=animator.acquire().unwrap();
            tx.send(check.exists()).unwrap();
        });
        assert!(rx.recv_timeout(Duration::from_millis(20)).is_err());
        fs::write(&ready,"committed").unwrap();drop(guard);
        assert!(rx.recv_timeout(Duration::from_secs(2)).unwrap());
        worker.join().unwrap();let _=fs::remove_file(path);let _=fs::remove_file(ready);
    }
}
