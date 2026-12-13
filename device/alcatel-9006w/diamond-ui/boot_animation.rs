// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The boot animator and dashboard share one presentation lock. Dashboard
// handoff request retires the CPU-only boot presenter before any dashboard
// modeset. Readiness is published only after the dashboard commits a frame.
// A prepared userspace frame replaces the kernel's static Microsoft frame.
use super::fbdev::{Framebuffer, Rotation};
use diamond_j36::boot_splash;
use std::{fs::{self, File, OpenOptions}, io, os::fd::AsRawFd,
    path::Path, thread, time::{Duration, Instant}};

pub const READY: &str = "/run/diamond-ui-ready";
pub const RELEASE: &str = "/run/diamond-splash-release";
pub const HANDOFF: &str = "/run/diamond-dashboard-handoff";
const HANDOFF_TIMEOUT: Duration = Duration::from_secs(12);
const LOCK: &str = "/run/diamond-display.lock";
const CHARGE_PARK: &str = "/run/diamond-charge-park";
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
    match value.trim(){"confirmed"|"not-started"|"cpu-exited"=>Release::Confirmed,"unconfirmed"=>Release::Unconfirmed,_=>Release::Pending}
}
fn publish_release(confirmed:bool)->io::Result<()> {
    let temporary=format!("{RELEASE}.new");
    fs::write(&temporary,if confirmed{"confirmed\n"}else{"unconfirmed\n"})?;
    fs::rename(temporary,RELEASE)
}

// Never make dashboard readiness a prerequisite for releasing the spinner.
// A separate request means that the first frame is prepared in RAM, not that
// it is already visible. There is no hardware operation in this wait.
pub fn request_handoff()->io::Result<()> {
    fs::write(HANDOFF,"dashboard-frame-prepared\n")?;
    let deadline=Instant::now()+HANDOFF_TIMEOUT;
    loop {
        match release_state() {
            Release::Confirmed=>return Ok(()),
            Release::Unconfirmed=>return Err(io::Error::other("boot presenter release unconfirmed; see boot-splash.log")),
            Release::Pending if Instant::now()>=deadline=>return Err(io::Error::new(io::ErrorKind::TimedOut,"boot presenter did not release within 12 seconds; see boot-splash.log")),
            Release::Pending=>thread::sleep(Duration::from_millis(20)),
        }
    }
}

fn retire_requested()->bool {
    Path::new(HANDOFF).is_file() || Path::new("/run/diamond-shutdown").exists()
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

// The PM8916 monitor may have only a voltage estimate. Keep its provenance
// visible and use the shared unknown indicator when no gauge is available.
fn charge_level(class: &Path) -> (i32, bool) {
    super::battery_read(class).ok()
        .and_then(|battery| battery.capacity.map(|n| (n as i32, battery.estimated)))
        .unwrap_or((-1, false))
}

pub fn draw_charge_park(screen: &mut super::Screen, percent: i32, estimated: bool) {
    let mut source = vec![0; boot_splash::WIDTH * boot_splash::HEIGHT];
    boot_splash::render_charge_park(&mut source, percent, "HOLD POWER TO START");
    if estimated {
        boot_splash::centered_text(&mut source, "ESTIMATED", 357, 2, 0xffe0e2e6);
    }
    let viewport = boot_splash::Viewport::new(screen.width, screen.height).expect("validated display geometry");
    assert!(viewport.write_xrgb8888(&source, &mut screen.pixels, screen.stride));
}

pub fn run(rotation: Rotation) -> io::Result<()> {
    let lock=DisplayLock::open()?;
    let mut failures=0u32;
    let mut framebuffer=loop {
        if retire_requested() { publish_release(true)?;return Ok(()); }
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
    // PID 1 owns the transition and the key watcher. This display-only loop
    // never opens input devices or changes charging policy.
    let mut last_level = None;
    let mut next_sample = Instant::now();
    while Path::new(CHARGE_PARK).is_file() && !retire_requested() {
        if Instant::now() >= next_sample {
            let level = charge_level(Path::new("/sys/class/power_supply"));
            if last_level != Some(level) {
                draw_charge_park(&mut screen, level.0, level.1);
                let _guard = lock.acquire()?;
                if retire_requested() || !Path::new(CHARGE_PARK).is_file() { break; }
                let retain = framebuffer.retain_boot_scanout();
                framebuffer.present_spinner(&screen.pixels, (0, 0, width, height), retain)?;
                if last_level.is_none() { eprintln!("Diamond charge park: first frame committed"); }
                last_level = Some(level);
            }
            next_sample = Instant::now() + Duration::from_secs(5);
        }
        thread::sleep(Duration::from_millis(200));
    }
    // The first spinner frame must also replace the logo and caption outside
    // its usual animation rectangle.
    if last_level.is_some() { framebuffer.invalidate(); }
    let mut scene=super::native_splash::Scene::new(&mut screen);
    // Recovery policy: the early animator is deliberately CPU-only. Do not
    // acquire DRM master here: a slow or failed GPU startup must not strand
    // the dashboard. The dashboard may acquire Adreno after its first frame.
    let viewport=boot_splash::Viewport::new(width,height).expect("validated display geometry");
    let(top,bottom,left,right)=viewport.animation_bounds();
    let dirty=(left.saturating_sub(2),top.saturating_sub(2),(right+2).min(width),(bottom+2).min(height));
    let start=Instant::now();let mut ready=false;let mut retain_scanout=false;
    loop {
        let frame=Instant::now();
        {
            let guard=lock.acquire()?;
            if retire_requested() {
                drop(guard);
                eprintln!("Diamond spinner: CPU writer retired before dashboard commit");
                publish_release(true)?;
                return Ok(());
            }
            scene.draw(&mut screen,boot_splash::spin_phase(start.elapsed().as_micros()));
            if !ready {
                retain_scanout=framebuffer.retain_boot_scanout();
            }
            framebuffer.present_spinner(&screen.pixels,dirty,retain_scanout)?;
            if !ready {
                fs::write("/run/diamond-splash-ready","diamond-first-frame-committed\n")?;
                eprintln!("Diamond spinner: first frame ready; CPU-only startup, retained scanout: {retain_scanout}");
                ready=true;
            }
        }
        // The MSM8916 ARM32 port can have only one online CPU. Keep the
        // boot animation responsive without consuming the entire core while
        // the read-only apps image is being verified. Phase stays wall-clock.
        thread::sleep(Duration::from_millis(40).saturating_sub(frame.elapsed())
            .max(Duration::from_millis(5)));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parked_screen_matches_the_shared_renderer_and_marks_estimates() {
        let mut screen = super::super::new_screen(File::open("/dev/null").unwrap(), 1024, 600);
        let mut source = vec![0; boot_splash::WIDTH * boot_splash::HEIGHT];
        let viewport = boot_splash::Viewport::new(1024, 600).unwrap();
        assert_eq!(charge_level(Path::new("/dev/null")), (-1, false));
        for percent in [-1, 0, 50, 100] {
            draw_charge_park(&mut screen, percent, false);
            boot_splash::render_charge_park(&mut source, percent, "HOLD POWER TO START");
            let mut expected = vec![0; screen.pixels.len()];
            assert!(viewport.write_xrgb8888(&source, &mut expected, screen.stride));
            assert!(expected == screen.pixels);
        }
        draw_charge_park(&mut screen, 50, false);
        let measured = screen.pixels.clone();
        draw_charge_park(&mut screen, 50, true);
        assert!(measured != screen.pixels);
        // The spinner's first prepared frame must replace all parked pixels.
        let mut clean = super::super::new_screen(File::open("/dev/null").unwrap(), 1024, 600);
        super::super::native_splash::Scene::new(&mut screen).draw(&mut screen, 93);
        super::super::native_splash::Scene::new(&mut clean).draw(&mut clean, 93);
        assert!(clean.pixels == screen.pixels);
    }

    #[test]
    fn prepared_dashboard_never_substitutes_for_confirmed_spinner_release() {
        for state in ["","pending\n","starting\n","dashboard-fb-prepared\n","dashboard-frame-prepared\n"] {assert_eq!(parse_release(state),Release::Pending);}
        assert_eq!(parse_release("confirmed\n"),Release::Confirmed);
        assert_eq!(parse_release("not-started\n"),Release::Confirmed);
        assert_eq!(parse_release("cpu-exited\n"),Release::Confirmed);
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
