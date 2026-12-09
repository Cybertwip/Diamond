// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The boot animator and dashboard share one presentation lock. Readiness is
// published while that lock is held, after the dashboard's successful commit.
// A prepared userspace frame replaces the kernel's static Microsoft frame.
use super::fbdev::{Framebuffer, Rotation};
use mixos_j36::boot_splash;
use std::{fs::{self, File, OpenOptions}, io, os::fd::AsRawFd,
    path::Path, thread, time::{Duration, Instant}};

pub const READY: &str = "/run/mixos-ui-ready";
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

// Letterbox the shared 640x480 spinner into the queried logical framebuffer.
// Target/source allocations are reused for every frame; no device state here.
pub fn render(target: &mut [u8], width: usize, height: usize, source: &mut [u32], phase: usize) {
    assert_eq!(target.len(),width*height*4);
    assert!(source.len()>=boot_splash::WIDTH*boot_splash::HEIGHT);
    boot_splash::render_frame(source,8,false,"STARTING DIAMOND",phase);
    let w=width.min(height*boot_splash::WIDTH/boot_splash::HEIGHT).max(1);
    let h=(w*boot_splash::HEIGHT/boot_splash::WIDTH).max(1).min(height);
    let left=(width-w)/2;let top=(height-h)/2;
    target.fill(0);
    for y in 0..h {
        for x in 0..w {
            let pixel=source[(y*boot_splash::HEIGHT/h)*boot_splash::WIDTH+x*boot_splash::WIDTH/w];
            let at=((top+y)*width+left+x)*4;
            target[at..at+4].copy_from_slice(&pixel.to_le_bytes());
        }
    }
}

pub fn run(rotation: Rotation) -> io::Result<()> {
    let lock=DisplayLock::open()?;
    let mut failures=0u32;
    let mut framebuffer=loop {
        if Path::new(READY).exists() { return Ok(()); }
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
    let mut pixels=vec![0u8;width*height*4];
    let mut source=vec![0u32;boot_splash::WIDTH*boot_splash::HEIGHT];
    let start=Instant::now();let mut ready=false;
    loop {
        let frame=Instant::now();
        render(&mut pixels,width,height,&mut source,boot_splash::spin_phase(start.elapsed().as_micros()));
        {
            let _guard=lock.acquire()?;
            // Check inside the writer lock, so a prepared spinner frame can
            // never overwrite a dashboard that just declared itself ready.
            if Path::new(READY).exists() || Path::new("/run/mixos-shutdown").exists() { return Ok(()); }
            framebuffer.present(&pixels)?;
            if !ready {
                fs::write("/run/mixos-splash-ready","diamond-first-frame-committed\n")?;
                eprintln!("Diamond spinner: first frame committed; waiting for dashboard handoff");
                ready=true;
            }
        }
        if let Some(wait)=Duration::from_millis(40).checked_sub(frame.elapsed()) { thread::sleep(wait); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn frames_move_and_remain_bounded_in_both_landscape_sizes() {
        for (w,h) in [(1024,600),(640,480)] {
            let mut source=vec![0;boot_splash::WIDTH*boot_splash::HEIGHT];
            let mut a=vec![0;w*h*4];let mut b=a.clone();
            // A quarter-turn is identical for this symmetric octahedron.
            render(&mut a,w,h,&mut source,0);render(&mut b,w,h,&mut source,128);
            assert!(a!=b,"spinner must change between nonsymmetric phases");assert!(a.iter().any(|v|*v!=0));
            if w==1024 { assert!(a[..112*4].iter().all(|v|*v==0)); }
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
