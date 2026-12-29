// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#![cfg_attr(not(feature = "touch-dashboard"), deny(warnings))]
// Handheld and touch builds share the renderer, Home, system panels and controls.
// Only the default handheld entry point initializes J36 devices.
#![cfg_attr(feature = "touch-dashboard", allow(dead_code, unused_imports))]
#[path = "../native_panel.rs"]
mod native_panel;
#[path = "../shared_dashboard.rs"]
mod shared_dashboard;
#[cfg_attr(not(feature = "touch-dashboard"), allow(dead_code))]
#[path = "../../../../common/diamond-ui/physical_gamepad.rs"]
mod physical_gamepad;
#[path = "../updates.rs"]
mod updates;
#[path = "../notifications.rs"]
mod phone_notifications;
#[path = "../archive_extract.rs"]
mod archive_extract;
#[path = "../archive_ui.rs"]
mod archive_ui;
#[path = "../wifi.rs"]
mod wifi;
#[cfg(target_os="linux")]
#[path = "../library_launch.rs"]
mod library_launch;
#[path = "../clock.rs"]
mod clock;
use diamond_j36::preferences;
#[path = "../keyboard.rs"]
mod keyboard;
#[path = "../debug_bridge.rs"]
mod debug_bridge;
#[path = "../debug_pairings.rs"]
mod debug_pairings;
use diamond_j36::{game_install, layout, library};
#[path = "../power.rs"]
mod power;
#[path = "../storage.rs"]
mod storage;
use diamond_j36::{boot_splash, localization};
const ATLAS_SIDE: usize = 1024;
const FONT_ATLAS: &[u8; ATLAS_SIDE * ATLAS_SIDE] = include_bytes!("../../../assets/ui/font.a8");
use preferences::Fields;
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    os::{fd::{AsRawFd, OwnedFd}, raw::{c_int, c_ulong}, unix::{fs::{FileExt, MetadataExt, OpenOptionsExt}, net::UnixStream, process::CommandExt}},
    path::{Path, PathBuf},
    process::{Child, Command, ExitStatus, Stdio},
    sync::{mpsc, Arc, Mutex, Condvar},
    thread,
    time::{Duration, Instant},
};

extern "C" { fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int; fn kill(pid: c_int, signal: c_int) -> c_int; }
extern "C" { fn flock(fd: c_int, operation: c_int) -> c_int; }
#[cfg(target_os = "linux")]
extern "C" { fn prctl(option: c_int, ...) -> c_int; fn getppid() -> c_int; }

// A small GLES2 worker keeps the Rust dashboard statically linked. The socket
// carries one batch of position/colour vertices per frame, then a status byte.
const GPU_RETIRE_GRACE:Duration=Duration::from_secs(5);
#[cfg(feature = "touch-dashboard")]
const GPU_SCANOUT_UNCONFIRMED:&str="/run/diamond-gpu-scanout-unconfirmed";

struct RetiringGpu { child:Option<Child>, deadline:Instant, killed:bool, wait_error:bool }
impl RetiringGpu {
    fn new(child:Child)->Self {Self{child:Some(child),deadline:Instant::now()+GPU_RETIRE_GRACE,killed:false,wait_error:false}}
    fn poll(&mut self)->Option<ExitStatus> {
        let child=self.child.as_mut()?;
        match child.try_wait() {
            Ok(Some(status))=>{self.child=None;return Some(status);},
            Err(error)=>if !self.wait_error {eprintln!("Diamond: GPU release wait failed: {error}");self.wait_error=true;},
            Ok(None)=>{},
        }
        if !self.killed&&Instant::now()>=self.deadline {
            eprintln!("Diamond: GPU retirement exceeded five seconds; terminating worker without claiming scanout restoration");
            let _=child.kill();self.killed=true;
        }
        None
    }
    #[cfg(feature = "touch-dashboard")]
    fn finish(mut self)->bool {
        let deadline=self.deadline+Duration::from_millis(250);
        while Instant::now()<deadline {
            if let Some(status)=self.poll(){return restored_scanout(status);}
            thread::sleep(Duration::from_millis(10));
        }
        false
    }
}
impl Drop for RetiringGpu {
    fn drop(&mut self) {
        if let Some(mut child)=self.child.take() {
            let deadline=self.deadline;
            // Keep the child handle until it is reaped; a PID-only delayed
            // signal could accidentally target a reused process identifier.
            thread::spawn(move||{
                while Instant::now()<deadline {
                    if matches!(child.try_wait(),Ok(Some(_))){return;}
                    thread::sleep(Duration::from_millis(10));
                }
                let _=child.kill();let _=child.wait();
            });
        }
    }
}
#[cfg(feature = "touch-dashboard")]
fn restored_scanout(status:ExitStatus)->bool {
    // C worker: 0=normal restore, 1=render failure but confirmed restore/no
    // submitted frame, 3=retained-unconfirmed. Signals are also unconfirmed.
    matches!(status.code(),Some(0|1))
}

#[cfg(all(test,feature = "touch-dashboard"))]
mod gpu_retirement_tests {
    use super::*;
    use std::os::unix::process::ExitStatusExt;
    #[test]
    fn renderer_failure_is_distinct_from_unconfirmed_scanout_restoration() {
        assert!(restored_scanout(ExitStatus::from_raw(0)));
        assert!(restored_scanout(ExitStatus::from_raw(1<<8)));
        for status in [2<<8,3<<8,9,15] {assert!(!restored_scanout(ExitStatus::from_raw(status)));}
        assert!(GPU_RETIRE_GRACE>=Duration::from_secs(5));
    }
    #[test]
    fn retirement_reaps_exit_status_and_forced_timeout_cannot_confirm_scanout() {
        fn wait(owner:&mut RetiringGpu)->ExitStatus {
            let deadline=Instant::now()+Duration::from_secs(2);
            loop {
                if let Some(status)=owner.poll(){return status;}
                assert!(Instant::now()<deadline,"test worker failed to exit");
                thread::sleep(Duration::from_millis(1));
            }
        }
        let child=Command::new("sh").args(["-c","exit 3"]).spawn().unwrap();
        let mut owner=RetiringGpu::new(child);
        assert_eq!(wait(&mut owner).code(),Some(3));assert!(owner.child.is_none());
        let child=Command::new("sh").args(["-c","exec sleep 10"]).spawn().unwrap();
        let mut owner=RetiringGpu::new(child);owner.deadline=Instant::now();
        assert!(!restored_scanout(wait(&mut owner)),"termination does not confirm KMS restoration");
        assert!(owner.killed);assert!(owner.child.is_none());
    }
}

#[cfg(feature = "joinet-j13")]
#[path = "../../../../common/diamond-ui/pvr.rs"]
mod pvr;

// Version 14 permits a row range to update the previous application texture.
const PVR_PROTOCOL: u8 = 14;

#[derive(Default, Debug, PartialEq, Eq)]
struct GpuPacket {
    vertices: Vec<u8>,
    surface: Vec<u8>,
    #[cfg(feature = "touch-dashboard")]
    app_pixels: Option<std::sync::Arc<Vec<u8>>>,
}
impl GpuPacket {
    fn header(&self)->u32 {
        let count=(self.vertices.len()/40) as u32;
        count | if self.surface.is_empty(){0}else{0x8000_0000}
    }
}
// Return the allocation with its acknowledgment. A Pixi home frame may
// contain close to a MiB of vertices; do not malloc/free it every vblank.
type GpuAcknowledgment = (io::Result<()>, GpuPacket);
#[cfg(feature = "touch-dashboard")]
enum NextFrame {
    Prepared(GpuPacket),
    Sent,
}
type PackedVertex = [[u8; 4]; 10];

struct Gpu {
    child: Option<Child>,
    frames: mpsc::SyncSender<GpuPacket>,
    results: mpsc::Receiver<GpuAcknowledgment>,
    in_flight: bool,
    #[cfg(feature = "touch-dashboard")]
    pending_touch: Option<NextFrame>,
    vertices: Vec<u8>,
    #[cfg(feature = "touch-dashboard")]
    app_texture: Vec<u8>,
    #[cfg(feature = "touch-dashboard")]
    app_pixels: Option<std::sync::Arc<Vec<u8>>>,
}
// USB displays also create DRM cards. Match the actual driver before
// opening GBM, even when the GPU registered after the display adapter.
fn lima_node(sys: &Path, dev: &Path) -> Option<PathBuf> {
    let driver = |node: &str| {
        let device = dev.join(node);
        (device.exists() && fs::read_link(sys.join(node).join("device/driver"))
            .is_ok_and(|link| link.file_name().is_some_and(|name| name == "lima"))).then_some(device)
    };
    (128..144).find_map(|n|driver(&format!("renderD{n}")))
        .or_else(||(0..16).find_map(|n|driver(&format!("card{n}"))))
}

const GPU_WARNING: &str = "GRAPHICS FALLBACK ACTIVE";
fn gpu_backoff(attempt: u32) -> Duration {
    Duration::from_millis(match attempt { 0 | 1 => 150, 2 => 400, 3 => 1000, 4 => 2000, _ => 5000 })
}

#[test]
fn prefer_lima_over_a_usb_display_and_retry_transient_failures() {
    use std::os::unix::fs::symlink;
    let root = std::env::temp_dir().join(format!("diamond-drm-{}", std::process::id()));
    let sys = root.join("sys");
    let dev = root.join("dev");
    fs::create_dir_all(&dev).unwrap();
    let add = |name: &str, driver: &str| {
        let dir = sys.join(name).join("device");
        fs::create_dir_all(&dir).unwrap();
        symlink(Path::new("/drivers").join(driver),dir.join("driver")).unwrap();
        fs::write(dev.join(name), "").unwrap();
    };
    add("card0", "udl");
    assert_eq!(lima_node(&sys,&dev), None);
    add("card1", "lima");
    assert_eq!(lima_node(&sys,&dev), Some(dev.join("card1")));
    add("renderD129", "lima");
    assert_eq!(lima_node(&sys,&dev), Some(dev.join("renderD129")));
    fs::remove_dir_all(root).unwrap();
    assert!(gpu_backoff(1) < Duration::from_millis(200));
    assert_eq!(gpu_backoff(100), Duration::from_secs(5));
}

impl Gpu {
    fn open(width: usize, height: usize, node: &Path) -> io::Result<Self> {
        let mut command = Command::new(layout::path("/usb/system/gpu/lib/ld-linux-armhf.so.3", "/usb/gpu/lib/ld-linux-armhf.so.3"));
        command.args(["--library-path", layout::path("/usb/system/gpu/lib", "/usb/gpu/lib"), layout::path("/usb/system/gpu/render", "/usb/gpu/render")])
            .arg(width.to_string()).arg(height.to_string()).arg(node)
            .env_remove("LIBGL_ALWAYS_SOFTWARE").env_remove("LD_PRELOAD")
            .env("GALLIUM_DRIVER","lima").env("EGL_PLATFORM","gbm")
            .env("GBM_BACKENDS_PATH", layout::path("/usb/system/gpu/gbm", "/usb/gpu/gbm"))
            .env("MESA_LOADER_DRIVER_OVERRIDE", "lima")
            .env("MESA_SHADER_CACHE_DISABLE", "true");
        if Path::new("/usb/system/apps").is_symlink() {
            command.env("LIBGL_DRIVERS_PATH", "/usb/system/apps/usr/lib/arm-linux-gnueabihf/dri")
                .env("__EGL_VENDOR_LIBRARY_FILENAMES", "/usb/system/apps/usr/share/glvnd/egl_vendor.d/50_mesa.json");
        }
        Self::spawn(command, 11)
    }
    #[cfg(feature = "touch-dashboard")]
    fn open_touch(width: usize,height: usize,rotation: u16,role: &str) -> io::Result<Self> {
        if cfg!(feature="joinet-j13") {
            if (width,height)!=(1024,600) || !matches!(rotation,0|180) || role!="dashboard" {
                return Err(io::Error::other("unsupported J13 display mode"));
            }
            let mut command=Command::new("/opt/diamond/bin/pvr-render");
            let log=OpenOptions::new().create(true).append(true).open("/run/diagnostics/powervr.log")?;
            command.arg(rotation.to_string()).stderr(log)
                .env("LD_LIBRARY_PATH","/system/vendor/lib/egl:/system/vendor/lib:/system/lib")
                .env_remove("LD_PRELOAD");
            return Self::spawn(command,PVR_PROTOCOL);
        }
        let root="/opt/diamond/runtime";
        if !Path::new("/run/diamond-gpu-firmware-ready").is_file() {
            return Err(io::Error::new(io::ErrorKind::NotFound,"Adreno firmware is not ready"));
        }
        let libraries=format!("{root}/usr/lib/arm-linux-gnueabihf:{root}/lib/arm-linux-gnueabihf");
        let mut command=Command::new(format!("{root}/usr/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3"));
        command.args(["--library-path",&libraries,"/opt/diamond/drivers/usr/bin/diamond-gpu-render"])
            .arg(width.to_string()).arg(height.to_string()).arg(rotation.to_string()).arg(role)
            .env("LIBGL_DRIVERS_PATH",format!("{root}/usr/lib/arm-linux-gnueabihf/dri"))
            .env("GBM_BACKENDS_PATH",format!("{root}/usr/lib/arm-linux-gnueabihf/gbm"))
            .env("__EGL_VENDOR_LIBRARY_FILENAMES",format!("{root}/usr/share/glvnd/egl_vendor.d/50_mesa.json"))
            .env("MESA_LOADER_DRIVER_OVERRIDE","msm").env("GALLIUM_DRIVER","freedreno")
            .env("EGL_PLATFORM","gbm").env("MESA_SHADER_CACHE_DIR","/run/diamond-gpu-cache")
            .env_remove("LIBGL_ALWAYS_SOFTWARE").env_remove("LD_PRELOAD");
        Self::spawn(command,10)
    }
    fn spawn(mut command: Command, protocol: u8) -> io::Result<Self> {
        let (channel, worker) = UnixStream::pair()?;
        // The Alcatel starts this handshake on a background worker. A cold
        // GPU may take longer to initialize than the socket's old 3s write budget.
        let startup_timeout=if matches!(protocol,10|11){Duration::from_secs(15)}else{Duration::from_secs(10)};
        channel.set_read_timeout(Some(startup_timeout))?;
        // Cold library paging after an OTA also affects the initial 1 MiB upload.
        channel.set_write_timeout(Some(startup_timeout))?;
        let input = OwnedFd::from(worker.try_clone()?);
        let output = OwnedFd::from(worker);
        let child = command.stdin(Stdio::from(input)).stdout(Stdio::from(output)).spawn()?;
        let mut status = [0];
        let mut channel = channel;
        let mut child = child;
        let startup = channel.write_all(FONT_ATLAS).and_then(|_| channel.read_exact(&mut status)).and_then(|_| {
            if status[0] == protocol { Ok(()) } else { Err(io::Error::other("GPU renderer protocol mismatch")) }
        }).and_then(|_| channel.write_all(&home_scene::artwork::atlas()))
          .and_then(|_| {
            #[cfg(feature = "joinet-j13")]
            if protocol == PVR_PROTOCOL { return channel.write_all(&pvr::resting_poses()?); }
            Ok(())
          })
          .and_then(|_| channel.read_exact(&mut status)).and_then(|_| {
            if status[0] == 1 {Ok(())} else {Err(io::Error::other("GPU icon texture initialization failed"))}
        });
        let startup = startup.and_then(|_| channel.set_read_timeout(Some(Duration::from_secs(2))))
            .and_then(|_| channel.set_write_timeout(Some(Duration::from_secs(3))));
        if let Err(error) = startup {
            // No frame was sent yet. Close both sides of the protocol, let
            // the worker log the exact startup failure, then reap it before
            // returning Err. The Alcatel UI may resume fbdev modesets only
            // after this background handshake returns.
            drop(channel);
            let deadline = Instant::now() + Duration::from_secs(2);
            loop {
                match child.try_wait() {
                    Ok(Some(status)) => { eprintln!("Diamond: GPU startup worker exited: {status}"); break; },
                    Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(10)),
                    _ => { let _ = child.kill(); let _ = child.wait(); break; },
                }
            }
            return Err(error);
        }
        let (frames, incoming) = mpsc::sync_channel::<GpuPacket>(if protocol==PVR_PROTOCOL { 2 } else { 1 });
        let (done, results) = mpsc::sync_channel(1);
        thread::spawn(move || {
            #[cfg(feature = "joinet-j13")]
            if protocol == PVR_PROTOCOL {
                return pvr::run(channel, incoming, done);
            }
            while let Ok(packet) = incoming.recv() {
                let result = (|| {
                    // An empty packet is the explicit graceful-retire command.
                    channel.write_all(&packet.header().to_le_bytes())?;
                    channel.write_all(&packet.vertices)?;
                    channel.write_all(&packet.surface)?;
                    #[cfg(feature = "touch-dashboard")]
                    if let Some(pixels) = &packet.app_pixels { channel.write_all(pixels)?; }
                    channel.read_exact(&mut status)?;
                    // Mali may drop a frame when fb0's short-lived lock is
                    // busy. This is not a hardware-renderer failure. Adreno
                    // still requires a completed KMS page-flip acknowledgment.
                    if status[0] == 1 || (protocol == 11 && status[0] == 2) { Ok(()) }
                    else { Err(io::Error::other("GPU frame failed")) }
                })();
                let failed = result.is_err();
                if done.send((result,packet)).is_err() || failed { break; }
            }
        });
        Ok(Self { child: Some(child), frames, results, in_flight: false, vertices: Vec::new(),
            #[cfg(feature = "touch-dashboard")] app_pixels: None,
            #[cfg(feature = "touch-dashboard")] pending_touch: None,
            #[cfg(feature = "touch-dashboard")] app_texture: Vec::new() })
    }
    // Reset transient layers on every newly constructed frame. The vertex
    // batch and optional surface travel together, including through the queue.
    #[cfg(feature = "touch-dashboard")]
    fn begin_touch_frame(&mut self) {
        self.vertices.clear(); self.app_texture.clear();
        #[cfg(feature = "touch-dashboard")]
        self.app_pixels.take();
    }
    #[cfg(feature = "touch-dashboard")]
    fn app_surface(&mut self, pixels: &[u8], width: usize, height: usize, top: usize) -> io::Result<()> {
        self.app_layer(pixels.len(),width,height,top)?;
        self.app_texture.extend_from_slice(pixels);
        Ok(())
    }
    #[cfg(feature = "touch-dashboard")]
    fn app_snapshot(&mut self, pixels: std::sync::Arc<Vec<u8>>, width: usize, height: usize, top: usize) -> io::Result<()> {
        self.app_layer(pixels.len(),width,height,top)?;
        self.app_pixels=Some(pixels);
        Ok(())
    }
    #[cfg(feature = "touch-dashboard")]
    fn app_layer(&mut self, bytes: usize, width: usize, height: usize, top: usize) -> io::Result<()> {
        let rows=height.checked_sub(top).ok_or(io::ErrorKind::InvalidData)?;
        self.app_quad(bytes,(width,rows),(width,height),[0,top as i32,width as i32,height as i32])
    }
    #[cfg(feature = "touch-dashboard")]
    fn app_quad(&mut self, bytes: usize, source: (usize,usize), viewport: (usize,usize),
                [left,top,right,bottom]: [i32;4]) -> io::Result<()> {
        let (width,rows)=source;
        let size=width.checked_mul(rows).and_then(|v|v.checked_mul(4)).ok_or(io::ErrorKind::InvalidData)?;
        if width==0 || rows==0 || width>2048 || rows>2048 || bytes!=size || !self.app_texture.is_empty()
            || viewport.0==0 || viewport.1==0 || left>=right || top>=bottom {
            return Err(io::Error::other("invalid application texture extent"));
        }
        self.app_texture.extend_from_slice(&(width as u32).to_le_bytes());
        self.app_texture.extend_from_slice(&(rows as u32).to_le_bytes());
        // XWD is little-endian XRGB (B,G,R,X bytes). The fragment shader
        // swizzles BGR and forces opaque alpha; avoid a CPU conversion pass.
        for (x,y,u,v) in [(left,top,4.,0.),(right,top,5.,0.),(right,bottom,5.,1.),
                          (left,top,4.,0.),(right,bottom,5.,1.),(left,bottom,4.,1.)] {
            self.vertex((x as f32,y as f32),0xffffff,(u,v),1.,viewport.0,viewport.1);
        }
        Ok(())
    }
    fn take_frame(&mut self) -> GpuPacket {
        GpuPacket{vertices:std::mem::take(&mut self.vertices),
            #[cfg(feature = "touch-dashboard")] app_pixels:self.app_pixels.take(),
            #[cfg(feature = "touch-dashboard")] surface:std::mem::take(&mut self.app_texture),
            #[cfg(not(feature = "touch-dashboard"))] surface:Vec::new()}
    }
    fn recycle(&mut self, mut packet: GpuPacket) {
        // A completed packet is no longer used by the worker. Reuse storage,
        // never its contents. A prepared (newer) frame must not be overwritten.
        if self.vertices.is_empty() && packet.vertices.capacity() > self.vertices.capacity() {
            packet.vertices.clear();
            self.vertices = packet.vertices;
        }
        #[cfg(feature = "touch-dashboard")]
        if self.app_texture.is_empty() && packet.surface.capacity() > self.app_texture.capacity() {
            packet.surface.clear();
            self.app_texture = packet.surface;
        }
    }
    fn vertex(&mut self, point: (f32, f32), rgb: u32, uv: (f32, f32), alpha: f32, width: usize, height: usize) {
        let v = Self::pack_vertex([2.*point.0/width as f32-1., 1.-2.*point.1/height as f32, 0., 1.], rgb, uv, alpha);
        self.vertices.extend_from_slice(v.as_flattened());
    }
    fn model_vertex(&mut self, point: (f32,f32), z: f32, rgb: u32, width: usize,height: usize) {
        let v = Self::pack_model_vertex(point, z, rgb, width, height);
        self.vertices.extend_from_slice(v.as_flattened());
    }
    fn pack_model_vertex(point: (f32,f32), z: f32, rgb: u32, width: usize, height: usize) -> PackedVertex {
        // Both GPU workers already treat homogeneous w!=1 as an ordered
        // depth-tested batch. Projected XY is fixed; preserve it after division.
        const W: f32 = 2.;
        Self::pack_vertex([W*(2.*point.0/width as f32-1.), W*(1.-2.*point.1/height as f32),
                          -W*z/32., W],rgb,(-1.,-1.),1.)
    }
    fn pack_vertex(clip: [f32;4], rgb: u32, uv: (f32,f32), alpha: f32) -> PackedVertex {
        // Exact normalized channels with no divisions in the per-vertex path.
        const CHANNEL: [f32; 256] = {
            let mut table = [0.; 256];
            let mut i = 0;
            while i < 256 { table[i] = i as f32 / 255.; i += 1; }
            table
        };
        let [x,y,z,w]=clip;
        let [b,g,r,_] = rgb.to_le_bytes();
        [x,y,z,w,CHANNEL[r as usize],CHANNEL[g as usize],CHANNEL[b as usize],uv.0,uv.1,alpha].map(f32::to_le_bytes)
    }
    fn triangle(&mut self, points: [(f32, f32); 3], rgb: u32, width: usize, height: usize) {
        for point in points { self.vertex(point, rgb, (-1.,-1.), 1., width, height); }
    }
    fn glyph(&mut self, x: i32, y: i32, w: i32, h: i32, sx: usize, sy: usize, sw: usize, sh: usize, color: u32, width: usize, height: usize) {
        let points = [(x,y,sx,sy),(x+w,y,sx+sw,sy),(x+w,y+h,sx+sw,sy+sh),(x,y+h,sx,sy+sh)];
        for i in [0,1,2,0,2,3] {
            let (px,py,u,v) = points[i];
            self.vertex((px as f32,py as f32),color,(u as f32/ATLAS_SIDE as f32,v as f32/ATLAS_SIDE as f32),1.,width,height);
        }
    }
    fn retire(mut self) -> Option<RetiringGpu> {
        #[cfg(feature = "touch-dashboard")]
        let _ = self.frames.try_send(GpuPacket::default()); // Restore prepared fb0 at vblank.
        let child = self.child.take()?;
        #[cfg(not(feature = "touch-dashboard"))]
        let child = {let mut child=child;let _=child.kill();child};
        Some(RetiringGpu::new(child))
    }
    fn poll_touch(&mut self) -> io::Result<bool> {
        self.wait_touch(Duration::ZERO)
    }
    fn wait_touch(&mut self, timeout: Duration) -> io::Result<bool> {
        if !self.in_flight { return Ok(false); }
        match self.results.recv_timeout(timeout) {
            Ok((result, reusable)) => {
                self.in_flight=false; result?;
                self.recycle(reusable);
                #[cfg(feature = "touch-dashboard")]
                if let Some(next)=self.pending_touch.take() {
                    if let NextFrame::Prepared(packet)=next {
                        self.frames.try_send(packet).map_err(|_|io::Error::other("Adreno worker unavailable"))?;
                    }
                    self.in_flight=true;
                }
                Ok(true)
            },
            Err(mpsc::RecvTimeoutError::Timeout) => Ok(false),
            Err(mpsc::RecvTimeoutError::Disconnected) => Err(io::Error::other("GPU worker stopped")),
        }
    }
    #[cfg(feature = "touch-dashboard")]
    fn can_prepare_touch(&self) -> bool { self.pending_touch.is_none() }
    #[cfg(feature = "touch-dashboard")]
    fn frames_before_next_touch(&self) -> u64 {
        u64::from(self.in_flight)+u64::from(self.pending_touch.is_some())
    }
    #[cfg(feature = "touch-dashboard")]
    fn submit_touch(&mut self) -> io::Result<bool> {
        self.queue_touch(cfg!(feature="joinet-j13"))
    }
    #[cfg(feature = "touch-dashboard")]
    fn queue_touch(&mut self, pipeline: bool) -> io::Result<bool> {
        // KMS accepts the next frame only after the preceding flip. SGX
        // can receive that same frame ahead of time. Both keep a maximum
        // of two frames outstanding, including the one being displayed.
        if self.pending_touch.is_some() { return Ok(false); }
        let packet=self.take_frame();
        if self.in_flight && !pipeline { self.pending_touch=Some(NextFrame::Prepared(packet)); }
        else {
            self.frames.try_send(packet).map_err(|_|io::Error::other("GPU worker unavailable"))?;
            if self.in_flight { self.pending_touch=Some(NextFrame::Sent); }
            self.in_flight=true;
        }
        Ok(true)
    }
    #[cfg(feature = "touch-dashboard")]
    fn finish(self)->bool {
        self.retire().is_some_and(RetiringGpu::finish)
    }
    fn present(&mut self) -> io::Result<()> {
        let reusable = if self.in_flight {
            match self.results.try_recv() {
                Ok((result, reusable)) => { self.in_flight = false; result?; Some(reusable) }
                Err(mpsc::TryRecvError::Empty) => {
                    self.vertices.clear();
                    #[cfg(feature = "touch-dashboard")]
                    self.app_pixels.take();
                    #[cfg(feature = "touch-dashboard")]
                    self.app_texture.clear();
                    return Ok(());
                }
                Err(mpsc::TryRecvError::Disconnected) => return Err(io::Error::other("Mali worker stopped")),
            }
        } else { None };
        let packet=self.take_frame();
        if let Some(reusable)=reusable { self.recycle(reusable); }
        self.frames.try_send(packet).map_err(|_| io::Error::other("Mali worker unavailable"))?;
        self.in_flight = true;
        Ok(())
    }
}
impl Drop for Gpu {
    fn drop(&mut self) {
        if let Some(child) = self.child.take() {
            #[cfg(not(feature = "touch-dashboard"))]
            {
            let mut child=child;
            let _ = child.kill();
            // A stalled GPU ioctl must not prevent the CPU renderer from resuming.
            thread::spawn(move || { let _ = child.wait(); });
            }
            #[cfg(feature = "touch-dashboard")]
            {
                let _=self.frames.try_send(GpuPacket::default());
                drop(RetiringGpu::new(child));
            }
        }
    }
}

fn glyph_scale(c: char, scale: i32) -> i32 {
    if ('\u{2e80}'..='\u{9fff}').contains(&c) || ('\u{ac00}'..='\u{d7af}').contains(&c) {
        scale.max(2)
    } else { scale }
}
fn text_width(text: &str, scale: i32) -> i32 {
    text.chars().map(|c| 6 * glyph_scale(c, scale)).sum()
}
fn fit_text(text: &str, scale: i32, width: i32) -> &str {
    let mut used = 0;
    for (offset, c) in text.char_indices() {
        used += 6 * glyph_scale(c, scale);
        if used > width { return &text[..offset]; }
    }
    text
}

struct Screen {
    file: File,
    mapped: Option<diamond_j36::framebuffer::Scanout>,
    width: usize,
    height: usize,
    stride: usize,
    pixels: Vec<u8>,
    gpu: Option<Gpu>,
    retiring: Option<RetiringGpu>,
    #[cfg(feature = "touch-dashboard")]
    gpu_scanout_unconfirmed:bool,
    gpu_failed: bool,
    framebuffer_retry: Instant,
    dashboard_ready: bool,
    splash_valid: bool,
    presented: bool,
    light: bool,
}
impl Screen {
    fn open() -> io::Result<Self> {
        let file = OpenOptions::new().read(true).write(true).open("/dev/fb0")?;
        let mut var = [0u32; 40];
        let mut fix = [0u32; 20];
        if unsafe { ioctl(file.as_raw_fd(), 0x4600, var.as_mut_ptr()) } < 0
            || unsafe { ioctl(file.as_raw_fd(), 0x4602, fix.as_mut_ptr()) } < 0 {
            return Err(io::Error::last_os_error());
        }
        let (width, height, stride) = (var[0] as usize, var[1] as usize, fix[11] as usize);
        if var[6] != 32 || var[8] != 16 || var[11] != 8 || var[14] != 0
            || var[4] != 0 || var[5] != 0 || width < 320 || height < 240 || stride < width * 4 {
            return Err(io::Error::new(io::ErrorKind::Unsupported, "Expected J36 x8r8g8b8 framebuffer"));
        }
        let len = stride.checked_mul(height).ok_or(io::ErrorKind::InvalidData)?;
        let mapped = diamond_j36::framebuffer::Scanout::map(&file, len, fix[5] as usize);
        Ok(Self { file, mapped, width, height, stride, pixels: vec![0; len], gpu: None, retiring: None,
            #[cfg(feature = "touch-dashboard")] gpu_scanout_unconfirmed:false,
            gpu_failed: false, framebuffer_retry: Instant::now(), dashboard_ready: false, splash_valid:false,presented:false, light: false })
    }
    fn retire_gpu(&mut self) {
        if let Some(gpu) = self.gpu.take() { self.retiring = gpu.retire(); }
    }
    fn gpu_released(&mut self) -> bool {
        if let Some(child) = &mut self.retiring {
            let Some(status)=child.poll() else{return false;};
            #[cfg(feature = "touch-dashboard")]
            // The J13 pans within fbdev. The CPU renderer can reselect its
            // page even after a worker failure. It never competes for DRM.
            if !cfg!(feature="joinet-j13") && !restored_scanout(status) {
                self.gpu_scanout_unconfirmed=true;self.gpu_failed=true;
                let message=format!("GPU exit {status}; scanout restoration unconfirmed; input/display transitions inhibited until recovery\n");
                eprintln!("Diamond: {message}");let _=fs::write(GPU_SCANOUT_UNCONFIRMED,message);
            }
            #[cfg(not(feature = "touch-dashboard"))]
            let _=status;
            self.retiring = None;
        }
        true
    }
    fn surface(&self, color: u32) -> u32 {
        let r = (color >> 16) & 255;
        let g = (color >> 8) & 255;
        let b = color & 255;
        if !self.light {
            let gray = (r*54 + g*183 + b*19) / 256;
            return gray * 0x010101;
        }
        let saturation = r.max(g).max(b) - r.min(g).min(b);
        blend(0xf4f7fc, color, if saturation > 45 { 0.32 } else { 0.12 })
    }
    fn foreground(&self, color: u32) -> u32 {
        if self.light { blend(0x101b31, color, 0.10) } else { color }
    }
    fn pixel(&mut self, x: i32, y: i32, rgb: u32) {
        if x < 0 || y < 0 || x >= self.width as i32 || y >= self.height as i32 { return; }
        let offset = y as usize * self.stride + x as usize * 4;
        self.pixels[offset..offset+4].copy_from_slice(&rgb.to_le_bytes());
    }
    fn rect(&mut self, x: i32, y: i32, w: i32, h: i32, color: u32) {
        if self.gpu.is_some() {
            let (a,b,c,d) = ((x as f32,y as f32),((x+w) as f32,y as f32),((x+w) as f32,(y+h) as f32),(x as f32,(y+h) as f32));
            self.triangle(a,b,c,color); self.triangle(a,c,d,color);
            return;
        }
        let left = x.max(0).min(self.width as i32) as usize * 4;
        let right = (x+w).max(0).min(self.width as i32) as usize * 4;
        if left >= right { return; }
        let color = color.to_le_bytes();
        for j in y.max(0)..(y+h).min(self.height as i32) {
            let offset = j as usize * self.stride;
            for pixel in self.pixels[offset+left..offset+right].chunks_exact_mut(4) {
                pixel.copy_from_slice(&color);
            }
        }
    }
    fn triangle(&mut self, a: (f32,f32), b: (f32,f32), c: (f32,f32), color: u32) {
        let edge = |p: (f32,f32), q: (f32,f32), x: f32, y: f32|
            (q.0-p.0)*(y-p.1)-(q.1-p.1)*(x-p.0);
        let area = edge(a,b,c.0,c.1);
        if !area.is_finite() || area.abs()<0.001 { return; }
        if let Some(gpu) = &mut self.gpu {
            gpu.triangle([a,b,c], color, self.width, self.height);
            return;
        }
        let sign = area.signum();
        let min_x = a.0.min(b.0).min(c.0).floor().max(0.) as i32;
        let max_x = a.0.max(b.0).max(c.0).ceil().min(self.width as f32) as i32;
        let min_y = a.1.min(b.1).min(c.1).floor().max(0.) as i32;
        let max_y = a.1.max(b.1).max(c.1).ceil().min(self.height as f32) as i32;
        for y in min_y..max_y {
            for x in min_x..max_x {
                let (x0,y0) = (x as f32+0.5,y as f32+0.5);
                if edge(a,b,x0,y0)*sign >= 0. && edge(b,c,x0,y0)*sign >= 0.
                    && edge(c,a,x0,y0)*sign >= 0. { self.pixel(x,y,color); }
            }
        }
    }
    fn shaded_triangle(&mut self, p: [(f32,f32);3], colors: [u32;3]) {
        self.shaded_triangle_layer(p,colors,None);
    }
    fn shaded_model_triangle(&mut self,p:[(f32,f32);3],z:[f32;3],colors:[u32;3],depth:Option<&mut home_scene::MeshDepth>) {
        self.shaded_triangle_layer(p,colors,Some((z,depth)));
    }
    fn shaded_triangle_layer(&mut self, p: [(f32,f32);3], colors: [u32;3],
                             mut model:Option<([f32;3],Option<&mut home_scene::MeshDepth>)>) {
        let [a,b,c]=p;
        let area=(b.0-a.0)*(c.1-a.1)-(b.1-a.1)*(c.0-a.0);
        if !area.is_finite() || area.abs()<0.001 {return;}
        if let Some(gpu)=&mut self.gpu {
            for (i,(point,color)) in p.into_iter().zip(colors).enumerate() {
                if let Some((z,_))=&model {
                    gpu.model_vertex(point,z[i],color,self.width,self.height);
                } else {
                    gpu.vertex(point,color,(-1.,-1.),1.,self.width,self.height);
                }
            }
            return;
        }
        let top_left=|(a,b):((f32,f32),(f32,f32))| {
            let (a,b)=if area>0. {(a,b)}else{(b,a)};
            b.1<a.1 || (b.1==a.1 && b.0>a.0)
        };
        let inclusive=[(b,c),(c,a),(a,b)].map(top_left);
        let left=a.0.min(b.0).min(c.0).floor().max(0.) as i32;
        let right=a.0.max(b.0).max(c.0).ceil().min(self.width as f32) as i32;
        let top=a.1.min(b.1).min(c.1).floor().max(0.) as i32;
        let bottom=a.1.max(b.1).max(c.1).ceil().min(self.height as f32) as i32;
        let channels=[16u32,8,0].map(|shift|colors.map(|color|((color>>shift)&255) as f32));
        for y in top..bottom {
            for x in left..right {
                let dx=x as f32+0.5-a.0;
                let dy=y as f32+0.5-a.1;
                let v=(dx*(c.1-a.1)-dy*(c.0-a.0))/area;
                let w=((b.0-a.0)*dy-(b.1-a.1)*dx)/area;
                let u=1.-v-w;
                if ![u,v,w].into_iter().zip(inclusive).all(|(weight,edge)|weight>0. || (weight==0. && edge)) {continue;}
                if let Some((z,depth))=&mut model {
                    if !depth.as_deref_mut().is_some_and(|d| d.occupy(x,y,z[0]*u+z[1]*v+z[2]*w)) {continue;}
                }
                let [r,g,b]=channels.map(|[ca,cb,cc]|(ca*u+cb*v+cc*w).round() as u32);
                self.pixel(x,y,(r<<16)|(g<<8)|b);
            }
        }
    }
    fn text(&mut self, x: i32, y: i32, text: &str, scale: i32, color: u32) {
        let label = localization::translate(text).to_uppercase();
        let available = (self.width as i32 - x - 8).max(6);
        let scale = (1..=scale.max(1)).rev().find(|&size| text_width(&label, size) <= available).unwrap_or(1);
        self.text_case(x,y,fit_text(&label,scale,available),scale,color);
    }
    fn rounded(&mut self, x: i32, y: i32, w: i32, h: i32, radius: i32, color: u32) {
        self.rounded_gradient(x,y,w,h,radius,color,color);
    }
    fn rounded_gradient(&mut self, x: i32, y: i32, w: i32, h: i32, radius: i32, top: u32, bottom: u32) {
        if w <= 0 || h <= 0 { return; }
        self.rounded_colors(x,y,w,h,radius,self.surface(top),self.surface(bottom));
    }
    fn rounded_colors(&mut self, x: i32, y: i32, w: i32, h: i32, radius: i32, top: u32, bottom: u32) {
        if w <= 0 || h <= 0 { return; }
        let r = radius.max(0).min(w/2).min(h/2) as f32;
        if let Some(gpu) = &mut self.gpu {
            if r==0. {
                // A flat full-screen gradient is two triangles, not four
                // degenerate rounded-corner fans with antialias fringes.
                let a=(x as f32,y as f32);let b=((x+w) as f32,y as f32);
                let c=((x+w) as f32,(y+h) as f32);let d=(x as f32,(y+h) as f32);
                for (p,color) in [(a,top),(b,top),(c,bottom),(a,top),(c,bottom),(d,bottom)] {
                    gpu.vertex(p,color,(-1.,-1.),1.,self.width,self.height);
                }
                return;
            }
            let mut points = Vec::with_capacity(36);
            for (cx,cy,start) in [(x as f32+w as f32-r,y as f32+r,-90.),(x as f32+w as f32-r,y as f32+h as f32-r,0.),(x as f32+r,y as f32+h as f32-r,90.),(x as f32+r,y as f32+r,180.)] {
                for i in 0..=8 {
                    let angle = (start+i as f32*90./8.).to_radians();
                    points.push((cx+r*angle.cos(),cy+r*angle.sin()));
                }
            }
            let center = (x as f32+w as f32/2.,y as f32+h as f32/2.);
            let color = |p: (f32,f32)| blend(top,bottom,((p.1-y as f32)/h as f32).clamp(0.,1.));
            for i in 0..points.len() {
                let a=points[i]; let b=points[(i+1)%points.len()];
                for p in [center,a,b] { gpu.vertex(p,color(p),(-1.,-1.),1.,self.width,self.height); }
                let outer = |p: (f32,f32)| {
                    let dx = p.0-center.0; let dy=p.1-center.1;
                    let len = dx.hypot(dy).max(1.);
                    (p.0+dx/len,p.1+dy/len)
                };
                for (p,alpha) in [(a,1.),(b,1.),(outer(b),0.),(a,1.),(outer(b),0.),(outer(a),0.)] {
                    gpu.vertex(p,color(p),(-1.,-1.),alpha,self.width,self.height);
                }
            }
            return;
        }
        for row in 0..h {
            let dy=(r-(row as f32+0.5)).max(r-(h as f32-row as f32-0.5)).max(0.);
            let inset=if dy>0. {r-(r*r-dy*dy).max(0.).sqrt()} else {0.};
            let color=blend(top,bottom,row as f32/(h-1).max(1) as f32);
            let inner=inset.ceil() as i32;
            self.rect(x+inner,y+row,w-2*inner,1,color);
            if inner>0 {
                let alpha=inner as f32-inset;
                self.blend_pixel(x+inner-1,y+row,color,alpha);
                self.blend_pixel(x+w-inner,y+row,color,alpha);
            }
        }
    }
    fn blend_pixel(&mut self, x: i32, y: i32, color: u32, alpha: f32) {
        if x<0 || y<0 || x>=self.width as i32 || y>=self.height as i32 { return; }
        let at=y as usize*self.stride+x as usize*4;
        let background=u32::from_le_bytes(self.pixels[at..at+4].try_into().unwrap());
        self.pixel(x,y,blend(background,color,alpha));
    }
    fn text_case(&mut self, x: i32, y: i32, text: &str, scale: i32, color: u32) {
        if scale <= 0 { return; }
        let color = self.foreground(color);
        let mut left = x;
        for c in text.chars() {
            // CJK strokes need a larger minimum cell even in compact labels.
            let draw_scale = glyph_scale(c,scale);
            let w = 6 * draw_scale;
            let h = 7 * draw_scale;
            if left >= self.width as i32 { break; }
            if c != ' ' {
                let atlas_scale = draw_scale.clamp(1, 3) as usize;
                if c.is_ascii_graphic() {
                    let (sw,sh)=(6*atlas_scale,9*atlas_scale);
                    let columns=ATLAS_SIDE/(sw+2);
                    let index=c as usize-32;
                    let sx=index%columns*(sw+2)+1;
                    let sy=[884,922,963][atlas_scale-1]+index/columns*(sh+2)+1;
                    self.atlas_glyph(left,y-draw_scale,w,9*draw_scale,sx,sy,sw,sh,color);
                    left+=w;
                    continue;
                }
                let (sw, sh) = (6 * atlas_scale, 7 * atlas_scale);
                let columns = ATLAS_SIDE / (sw + 2);
                let index = diamond_j36::font::glyph_index(c)
                    .or_else(|| diamond_j36::font::glyph_index('?')).unwrap_or(0);
                let sx = index % columns * (sw + 2) + 1;
                let sy = [0, 80, 288][atlas_scale - 1] + index / columns * (sh + 2) + 1;
                if sx + sw > ATLAS_SIDE || sy + sh > ATLAS_SIDE { left += w; continue; }
                self.atlas_glyph(left,y,w,h,sx,sy,sw,sh,color);
            }
            left += w;
        }
    }
    fn atlas_glyph(&mut self,x:i32,y:i32,w:i32,h:i32,sx:usize,sy:usize,sw:usize,sh:usize,color:u32) {
        if let Some(gpu) = &mut self.gpu {
            gpu.glyph(x, y, w, h, sx, sy, sw, sh, color, self.width, self.height);
        } else {
            for dy in 0..h {
                for dx in 0..w {
                    let alpha = FONT_ATLAS[(sy + dy as usize * sh / h as usize) * ATLAS_SIDE + sx + dx as usize * sw / w as usize];
                    if alpha != 0 { self.blend_pixel(x+dx,y+dy,color,alpha as f32/255.); }
                }
            }
        }
    }
    fn present_splash(&mut self, pixels: &[u32]) -> io::Result<()> {
        self.present_splash_frame(pixels, false)
    }
    fn present_splash_frame(&mut self, pixels:&[u32], animation:bool) -> io::Result<()> {
        let partial=self.prepare_splash(pixels,animation)?;
        self.present_frame(animation,partial)
    }
    fn prepare_splash(&mut self, pixels:&[u32], animation:bool) -> io::Result<bool> {
        let viewport = boot_splash::Viewport::new(self.width, self.height)
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "Invalid splash dimensions"))?;
        if pixels.len() < boot_splash::WIDTH * boot_splash::HEIGHT {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "Incomplete splash frame"));
        }
        // These frames are prepared on the CPU. Retire any GPU batch before
        // present(), otherwise it would submit old vertices instead of pixels.
        self.retire_gpu();
        // Only the gem and loading ring change during launch. Copy the
        // caption and background again after an overlay or a missed lock.
        let partial = animation && self.splash_valid && self.mapped.is_some() &&
            self.width==boot_splash::WIDTH && self.height==boot_splash::HEIGHT;
        if partial {
            for (top,bottom,left,right) in boot_splash::ANIMATION_RECTS {
                for y in top..bottom {
                    let row=&pixels[y*self.width+left..y*self.width+right];
                    let bytes=unsafe { std::slice::from_raw_parts(row.as_ptr().cast(),row.len()*4) };
                    self.pixels[y*self.stride+left*4..y*self.stride+right*4].copy_from_slice(bytes);
                }
            }
            return Ok(true);
        }
        for (y,row) in self.pixels.chunks_exact_mut(self.stride).take(self.height).enumerate() {
            if self.width == boot_splash::WIDTH && self.height == boot_splash::HEIGHT {
                let source = &pixels[y * self.width..(y+1) * self.width];
                // The display and ARM userspace both use little-endian XRGB8888.
                let bytes = unsafe { std::slice::from_raw_parts(source.as_ptr().cast(),self.width*4) };
                row[..bytes.len()].copy_from_slice(bytes);
            } else {
                for (x,pixel) in row.chunks_exact_mut(4).take(self.width).enumerate() {
                    pixel.copy_from_slice(&viewport.pixel(pixels,x,y).to_le_bytes());
                }
            }
        }
        Ok(false)
    }
    fn present(&mut self) -> io::Result<()> {
        self.present_frame(false,false)
    }
    fn present_frame(&mut self, animation:bool, partial:bool) -> io::Result<()> {
        self.splash_valid=false;
        self.presented=false;
        if let Some(gpu) = &mut self.gpu {
            if let Err(error) = gpu.present() {
                eprintln!("Diamond: Mali frame failed: {error}; switching to CPU");
                self.gpu_failed = true;
                self.retire_gpu();
            } else {self.presented=true;}
            return Ok(());
        }
        // A retiring GPU may be stalled inside EGL. The scanout lock is
        // acquired only around writes, so CPU frames can safely continue.
        let fd = self.file.as_raw_fd();
        if unsafe { flock(fd, 2 | 4) } != 0 {
            let error = io::Error::last_os_error();
            if matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted) { return Ok(()); }
            self.recover_framebuffer(error);
            return Ok(());
        }
        let result = (|| {
            // The dashboard may win the first-frame race against the PID1
            // spinner. It too must retire the old producer only with a ready
            // frame and the scanout lock held.
            if !self.dashboard_ready { diamond_j36::framebuffer::release_kernel_splash()?; }
            if let (true,Some(scanout))=(partial,&mut self.mapped) {
                for (top,bottom,left,right) in boot_splash::ANIMATION_RECTS {
                    for y in top..bottom {
                        let start=y*self.stride+left*4;
                        scanout.write(start,&self.pixels[start..y*self.stride+right*4])?;
                    }
                }
                Ok(())
            } else if self.stride == self.width * 4 {
                match &mut self.mapped {
                    Some(scanout) => scanout.write(0, &self.pixels),
                    None => self.file.write_all_at(&self.pixels, 0),
                }
            } else {
                for y in 0..self.height {
                    let start = y * self.stride;
                    let row = &self.pixels[start..start+self.width*4];
                    match &mut self.mapped {
                        Some(scanout) => scanout.write(start, row)?,
                        None => self.file.write_all_at(row, start as u64)?,
                    }
                }
                Ok(())
            }
        })();
        let first_frame = result.is_ok() && !self.dashboard_ready;
        self.presented = result.is_ok();
        self.splash_valid = result.is_ok() && animation;
        if first_frame {
            // Publish ownership before unlocking, otherwise the spinner can
            // acquire the lock and paint over this completed dashboard frame.
            self.dashboard_ready = fs::write("/dashboard-ready", "1").is_ok();
            if std::env::var("DIAMOND_MEDIA").is_ok_and(|medium| matches!(medium.as_str(), "SD" | "USB" | "eMMC")) {
                let _ = fs::write("/first-media-dashboard-frame", "1");
            }
        }
        unsafe { flock(fd, 8); }
        match result {
            Err(error) if matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted) || error.raw_os_error() == Some(16) => Ok(()),
            Err(error) => { self.recover_framebuffer(error); Ok(()) },
            Ok(()) => {
                // Storage and hardware workers depend on an actual scanout write.
                if first_frame {
                    if let Ok(uptime) = fs::read_to_string("/proc/uptime") {
                        if let Some(seconds) = uptime.split_whitespace().next() {
                            if let Ok(mut file) = File::create_new("/first-dashboard-frame") {
                                let _ = file.write_all(seconds.as_bytes());
                            }
                        }
                    }
                }
                Ok(())
            },
        }
    }
    fn recover_framebuffer(&mut self, error: io::Error) {
        if Instant::now() < self.framebuffer_retry { return; }
        self.framebuffer_retry = Instant::now() + Duration::from_secs(2);
        eprintln!("Diamond: framebuffer write: {error}; retrying display");
        if let Ok(reopened) = Self::open() {
            if (self.width, self.height, self.stride) == (reopened.width, reopened.height, reopened.stride) {
                self.file = reopened.file;
                self.mapped = reopened.mapped;
            }
        }
    }
}

#[cfg(test)]
mod fullscreen_splash_tests {
    use super::*;

    #[test]
    fn launcher_titles_are_only_for_display() {
        let (legacy, none) = collection_guest("com.aurora.store").unwrap();
        assert!(none.is_none());
        assert_eq!(app_label(&legacy), "Aurora Store");
        let (guest, title) = collection_guest("com.aurora.store\tAurora Test").unwrap();
        assert_eq!(legacy, guest);
        assert_eq!(title.as_deref(), Some("Aurora Test"));
        assert!(collection_guest("bad/item\tReader").is_none());
        assert!(collection_guest("org.example.app\tReader\nGbad.id").is_none());
        assert!(collection_guest("org.example.app\ta\tb").is_none());
    }

    fn fixture(width: usize,height: usize,padding: usize,mapped: bool)
        -> (Screen,PathBuf,Vec<u8>) {
        static SERIAL: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
        let serial = SERIAL.fetch_add(1,std::sync::atomic::Ordering::Relaxed);
        let path = std::env::temp_dir().join(format!("diamond-dashboard-splash-{}-{serial}",std::process::id()));
        let stride = width*4+padding;
        let before = vec![0x5a;stride*height+19];
        fs::write(&path,&before).unwrap();
        let file = OpenOptions::new().read(true).write(true).open(&path).unwrap();
        let scanout = if mapped { diamond_j36::framebuffer::Scanout::map(&file,stride*height,before.len()) } else { None };
        assert_eq!(scanout.is_some(),mapped);
        (Screen { file,mapped:scanout,width,height,stride,pixels:vec![0x33;stride*height],
            gpu:None,retiring:None,
            #[cfg(feature = "touch-dashboard")] gpu_scanout_unconfirmed:false,
            gpu_failed:false,framebuffer_retry:Instant::now(),dashboard_ready:true,splash_valid:false,presented:false,light:false },path,before)
    }

    #[test]
    fn first_menu_shows_current_and_all_parked_cards_without_evicting_any() {
        let (mut screen,path,_) = fixture(640,480,0,false);
        let pixels=|value| Arc::new(vec![value;640*480*4]);
        let mut apps:Vec<_>=(0..BACKGROUND_LIMIT).map(|i| BackgroundApp {
            library: None, label: Default::default(), identity:(PathBuf::from(i.to_string()),vec![]), child:None,control:None,output:None,
            snapshot:Some(diamond_j36::hyper64::Frame::park(pixels(10+i as u8),false)),
        }).collect();
        let mut card=AppPreview::from_pixels(pixels(13));
        card.started-=Duration::from_secs(1);
        assert_eq!(card.focus(&apps),3);
        let current=card.current_bounds(640,480,&apps);
        draw_recents(&mut screen,&mut apps,4,3);
        shared_dashboard::app_card(&mut screen,current,Some(&card.snapshot),480,640*4,true);
        for index in 0..4 {
            let r=recent_bounds(640,480,4,index,index==3);
            let center=(r.y+r.h/2) as usize*screen.stride+(r.x+r.w/2) as usize*4;
            assert_eq!(screen.pixels[center],10+index as u8);
        }
        for index in [2,1,0,0] {
            card.navigate(&apps,false);
            assert_eq!(card.focus(&apps),index);
        }
        card.navigate(&apps,true);
        assert_eq!(card.focus(&apps),1);
        apps.remove(0);
        assert_eq!(card.focus(&apps),0);
        apps.remove(0);
        assert_eq!(card.focus(&apps),apps.len());
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn menu_in_the_game_grid_previews_the_library_even_with_no_background_apps() {
        use DashboardShortcut::*;
        for key in [0x13c, 88] {
            assert_eq!(dashboard_shortcut(key, false, 0), Some(PreviewLibrary));
            assert_eq!(dashboard_shortcut(key, false, 3), Some(PreviewLibrary));
            assert_eq!(dashboard_shortcut(key, true, 0), Some(Settings));
            assert_eq!(dashboard_shortcut(key, true, 3), Some(Recent(2)));
        }
        for home in [false, true] {
            assert_eq!(dashboard_shortcut(0x134, home, 3), Some(Settings));
            assert_eq!(dashboard_shortcut(0x130, home, 0), None);
        }
    }

    #[test]
    fn library_card_preserves_the_directory_cursor_and_frame_until_closed() {
        let (mut screen, path, _) = fixture(640, 480, 0, false);
        let mut games = FileBrowser::at(library::GAMES);
        games.parents.push(games.root.clone());
        games.directory = games.root.join("favorites");
        games.entries = (0..20).map(|i| (games.directory.join(format!("Game {i}")), false)).collect();
        games.selected = 16;
        let preview = AppPreview::library(&mut screen, &games, &wifi::Status::default());
        assert!(preview.snapshot.iter().any(|b| *b != 0x33));
        let mut apps = vec![BackgroundApp::park_library(&mut games, &preview)];
        apps.retain_mut(BackgroundApp::running);
        assert_eq!(apps.len(), 1);
        assert_eq!(games.selected, 0);
        assert_eq!(games.directory, games.root);
        let (index, mut card) = take_library(&mut apps, &mut games).unwrap();
        assert_eq!(index, 0);
        assert_eq!(card.snapshot.as_mut().unwrap().pixels().unwrap(), &preview.snapshot);
        assert_eq!(games.selected, 16);
        assert_eq!(games.directory, games.root.join("favorites"));
        assert_eq!(games.parents, [games.root.clone()]);
        assert!(apps.is_empty());
        assert!(take_library(&mut apps, &mut games).is_none());
        apps.push(BackgroundApp::park_library(&mut games, &preview));
        apps.remove(0); // Close in Recent Apps.
        assert!(take_library(&mut apps, &mut games).is_none());
        assert_eq!(games.selected, 0);
        assert!(games.parents.is_empty());
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn guests_stay_separate_from_a_single_parked_launcher() {
        let collection = collection_identity();
        let android = (collection.0.clone(), vec![PathBuf::from("android")]);
        let guest = collection_guest("org.example.app").unwrap().0;
        assert!(accepts_guest(&collection,&guest));
        assert!(accepts_guest(&android,&guest));
        assert!(!accepts_guest(&guest,&guest));
        assert!(!accepts_guest(&android,&collection));
        let mut recents = Vec::new();
        for identity in [collection.clone(), guest.clone(), collection.clone()] {
            park_task(&mut recents,BackgroundApp { library:None, label:Default::default(),
                identity,snapshot:None,child:None,control:None,output:None });
        }
        assert_eq!(recents.len(),2);
        assert_eq!(parked_index(&recents,&guest),Some(0));
        assert_eq!(parked_index(&recents,&collection),Some(1));
    }

    #[test]
    fn recents_expands_the_selected_frame_without_a_launch_splash() {
        let identity = (PathBuf::from(layout::app_runner()), vec![PathBuf::from("virtua")]);
        let parked = [BackgroundApp { library: None, label: Default::default(), identity: identity.clone(), snapshot: None,
            child: None, control: None, output: None }];
        assert_eq!(parked_index(&parked, &identity), Some(0));
        assert_eq!(parked_index(&parked, &(identity.0, vec![PathBuf::from("android")])), None);
        let pixels = Arc::new(vec![0x63; 640*480*4]);
        for count in 1..=BACKGROUND_LIMIT+1 {
            for index in 0..count {
                let origin = recent_bounds(640, 480, count, index, true);
                let mut card = AppPreview::from_pixels(pixels.clone());
                card.expand(origin);
                let start = card.bounds(640, 480, Duration::ZERO);
                let mid = card.bounds(640, 480, AppPreview::RESUME/2);
                let end = card.bounds(640, 480, AppPreview::RESUME);
                assert_eq!((start.x,start.y,start.w,start.h), (origin.x,origin.y,origin.w,origin.h));
                assert!(start.w < mid.w && mid.w < end.w && start.h < mid.h && mid.h < end.h);
                assert_eq!((end.x,end.y,end.w,end.h), (0,0,640,480));
                assert!(Arc::ptr_eq(&card.snapshot, &pixels));
            }
        }
    }

    #[test]
    fn streaming_launch_updates_only_the_animation_after_a_complete_frame() {
        let (mut screen,path,mut expected)=fixture(640,480,12,true);
        let mut source=vec![0;640*480];
        boot_splash::render_frame(&mut source,6,false,"Aurora Store",0);
        let viewport=boot_splash::Viewport::new(640,480).unwrap();
        for phase in [0,22,213,923] {
            boot_splash::animate(&mut source,6,phase);
            screen.present_splash_frame(&source,true).unwrap();
            assert!(screen.splash_valid);
            assert!(viewport.write_xrgb8888(&source,&mut expected,screen.stride));
            assert_eq!(fs::read(&path).unwrap(),expected);
        }
        screen.present().unwrap();
        assert!(!screen.splash_valid);
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn splash_covers_each_visible_pixel_and_preserves_padding() {
        let mut source = vec![0;boot_splash::WIDTH*boot_splash::HEIGHT];
        boot_splash::render_frame(&mut source,8,false,"STARTING DIAMOND",128);
        for (width,height) in [(640,480),(1024,600),(721,987)] {
            for padding in [0,13] { for mapped in [false,true] {
                let (mut screen,path,mut expected) = fixture(width,height,padding,mapped);
                let viewport = boot_splash::Viewport::new(width,height).unwrap();
                for y in 0..height { for x in 0..width {
                    let at = y*screen.stride+x*4;
                    expected[at..at+4].copy_from_slice(&viewport.pixel(&source,x,y).to_le_bytes());
                }}
                screen.present_splash(&source).unwrap();
                assert_eq!(fs::read(&path).unwrap(),expected,"{width}x{height} padding={padding} mapped={mapped}");
                fs::remove_file(path).unwrap();
            }}
        }
    }

    #[test]
    fn mesh_depth_reuses_vertex_wire_format_and_keeps_2d_layers() {
        let (frames,_incoming)=mpsc::sync_channel(1);
        let (_done,results)=mpsc::sync_channel(1);
        let mut gpu=Gpu{child:None,frames,results,in_flight:false,
            #[cfg(feature = "touch-dashboard")] app_pixels:None, vertices:Vec::new(),
            #[cfg(feature="touch-dashboard")] pending_touch:None,
            #[cfg(feature="touch-dashboard")] app_texture:Vec::new()};
        let point=(30.,40.);
        for z in [4.,-4.] {
            gpu.model_vertex(point,z,0xffffff,120,100);
        }
        gpu.vertex(point,0xffffff,(-1.,-1.),1.,120,100);
        assert_eq!(gpu.vertices.len(),120);
        let read=|v:usize,c:usize|f32::from_le_bytes(gpu.vertices[v*40+c*4..][..4].try_into().unwrap());
        assert_eq!((read(0,0)/read(0,3),read(0,1)/read(0,3)),(read(2,0),read(2,1)));
        assert!(read(0,2)/read(0,3)<read(1,2)/read(1,3));
        assert_eq!(read(0,3),2.);
        assert_eq!(read(2,3),1.);
    }

    #[test]
    fn ordinary_gpu_packet_preserves_vertex_wire_format() {
        let (frames,_incoming)=mpsc::sync_channel(1);
        let (_done,results)=mpsc::sync_channel(1);
        let mut gpu=Gpu{child:None,frames,results,in_flight:false,
            #[cfg(feature = "touch-dashboard")] app_pixels:None, vertices:vec![0x7f;120],
            #[cfg(feature="touch-dashboard")] pending_touch:None,
            #[cfg(feature="touch-dashboard")] app_texture:Vec::new()};
        let packet=gpu.take_frame();
        assert_eq!(packet.header(),3);
        assert_eq!(packet.vertices,vec![0x7f;120]);
        assert!(packet.surface.is_empty());
        assert!(gpu.vertices.is_empty());
    }
    #[cfg(feature="touch-dashboard")]
    #[test]
    fn app_texture_packet_is_atomic_and_not_reused_on_home() {
        let (frames,_incoming)=mpsc::sync_channel(1);
        let (_done,results)=mpsc::sync_channel(1);
        let mut gpu=Gpu{child:None,frames,results,in_flight:false,
            #[cfg(feature = "touch-dashboard")] app_pixels:None, pending_touch:None,vertices:Vec::new(),app_texture:Vec::new()};
        let pixels=vec![0x29;16*8*4];
        assert!(gpu.app_surface(&pixels[..10],16,12,4).is_err());
        gpu.app_surface(&pixels,16,12,4).unwrap();
        let packet=gpu.take_frame();
        assert_eq!(packet.header(),0x8000_0000u32|6);
        assert_eq!(packet.vertices.len(),240);
        assert_eq!(&packet.surface[..4],&16u32.to_le_bytes());
        assert_eq!(&packet.surface[4..8],&8u32.to_le_bytes());
        assert_eq!(&packet.surface[8..],&pixels);
        gpu.begin_touch_frame();
        gpu.vertices.resize(120,0);
        assert_eq!(gpu.take_frame().header(),3);
        // The preview moves the quad, never the texture coordinates or
        // payload dimensions. A swipe may put the top outside the viewport.
        gpu.app_quad(pixels.len(),(16,8),(16,12),[2,-3,14,3]).unwrap();
        let first:Vec<_>=gpu.vertices[..40].chunks_exact(4)
            .map(|b|f32::from_le_bytes(b.try_into().unwrap())).collect();
        assert_eq!((first[0],first[1],first[7],first[8]),(-0.75,1.5,4.,0.));
        assert_eq!(gpu.app_texture.len(),8);
    }
    #[cfg(feature="touch-dashboard")]
    #[test]
    fn touch_prepares_one_frame_ahead_without_early_kms_submission() {
        let (frames,incoming)=mpsc::sync_channel(1);
        let (done,results)=mpsc::sync_channel(1);
        let mut gpu=Gpu{child:None,frames,results,in_flight:false,
            #[cfg(feature = "touch-dashboard")] app_pixels:None, pending_touch:None,
            vertices:vec![1;120],app_texture:Vec::new()};
        assert!(gpu.queue_touch(false).unwrap());
        let first=incoming.try_recv().unwrap();
        assert_eq!(first.vertices,vec![1;120]);
        gpu.vertices=vec![2;120];
        assert!(gpu.can_prepare_touch());
        assert!(gpu.queue_touch(false).unwrap());
        assert!(!gpu.can_prepare_touch());
        assert_eq!(gpu.frames_before_next_touch(),2);
        assert!(matches!(incoming.try_recv(),Err(mpsc::TryRecvError::Empty)));
        gpu.vertices=vec![3;120];
        assert!(!gpu.queue_touch(false).unwrap());
        assert!(!gpu.wait_touch(Duration::from_millis(1)).unwrap());
        assert_eq!(gpu.frames_before_next_touch(),2);
        assert!(matches!(incoming.try_recv(),Err(mpsc::TryRecvError::Empty)));
        done.send((Ok(()),first)).unwrap();
        assert!(gpu.wait_touch(Duration::from_millis(2)).unwrap());
        let second=incoming.try_recv().unwrap();
        assert_eq!(second.vertices,vec![2;120]);
        assert_eq!(gpu.vertices,vec![3;120],"recycling did not overwrite a newer frame");
        assert!(gpu.can_prepare_touch());
        assert_eq!(gpu.frames_before_next_touch(),1);
        done.send((Ok(()),second)).unwrap();
        assert!(gpu.poll_touch().unwrap());
        assert!(!gpu.in_flight);
    }
    #[cfg(feature="joinet-j13")]
    #[test]
    fn sgx_app_frames_use_ordered_row_updates_across_overlays_and_page_changes() {
        use std::sync::Arc;
        let (host,mut renderer) = UnixStream::pair().unwrap();
        renderer.set_read_timeout(Some(Duration::from_secs(3))).unwrap();
        let (frames,incoming) = mpsc::sync_channel(2);
        let (done,results) = mpsc::sync_channel(1);
        let worker = thread::spawn(move || pvr::run(host,incoming,done));
        let mut gpu = Gpu { child:None, frames, results, in_flight:false, pending_touch:None,
            vertices:Vec::new(), app_texture:Vec::new(), app_pixels:None };
        let read_frame = |socket: &mut UnixStream, header: u32, payload: &[u8]| {
            let mut word = [0; 4];
            socket.read_exact(&mut word).unwrap();
            assert_eq!(u32::from_le_bytes(word), header);
            let mut vertices = vec![0; (header as usize & 0x0fff_ffff) * 40];
            socket.read_exact(&mut vertices).unwrap();
            let mut body = vec![0; payload.len()];
            socket.read_exact(&mut body).unwrap();
            assert_eq!(body, payload);
        };
        let pixels = Arc::new(vec![1; 24]);
        gpu.app_snapshot(Arc::clone(&pixels), 2, 4, 1).unwrap();
        assert_eq!(gpu.app_texture.len(), 8);
        assert!(Arc::ptr_eq(gpu.app_pixels.as_ref().unwrap(), &pixels));
        assert!(gpu.submit_touch().unwrap());
        // Queue a keyboard overlay before the original frame is acknowledged.
        gpu.begin_touch_frame();
        gpu.app_snapshot(Arc::clone(&pixels), 2, 4, 1).unwrap();
        gpu.triangle([(0.,0.),(1.,0.),(0.,1.)],0xffffff,2,4);
        assert!(gpu.submit_touch().unwrap());
        let full = [&[2,0,0,0,3,0,0,0][..], pixels.as_slice()].concat();
        read_frame(&mut renderer,0x8000_0006,&full);
        read_frame(&mut renderer,0x9000_0009,&[0;8]);
        renderer.write_all(&[1,1]).unwrap();
        for _ in 0..2 { assert!(gpu.wait_touch(Duration::from_secs(3)).unwrap()); }

        let changed = Arc::new([[1;8], [7;8], [1;8]].concat());
        gpu.begin_touch_frame();
        gpu.app_snapshot(Arc::clone(&changed),2,4,1).unwrap();
        assert!(gpu.submit_touch().unwrap());
        read_frame(&mut renderer,0x9000_0006,&[[1,0,0,0,1,0,0,0], [7;8]].concat());
        renderer.write_all(&[1]).unwrap();
        assert!(gpu.wait_touch(Duration::from_secs(3)).unwrap());
        // A discarded preparation neither updates nor carries the texture.
        gpu.begin_touch_frame();
        gpu.app_snapshot(Arc::clone(&pixels),2,4,1).unwrap();
        gpu.begin_touch_frame();
        gpu.triangle([(0.,0.),(1.,0.),(0.,1.)],0xffffff,2,4);
        assert!(gpu.submit_touch().unwrap());
        read_frame(&mut renderer,3,&[]);
        renderer.write_all(&[1]).unwrap();
        assert!(gpu.wait_touch(Duration::from_secs(3)).unwrap());
        // Returning with the exact same Arc still needs a complete upload.
        for (width,rows) in [(2,3), (3,2)] {
            gpu.begin_touch_frame();
            gpu.app_snapshot(Arc::clone(&changed),width,rows+1,1).unwrap();
            assert!(gpu.submit_touch().unwrap());
            let dims = [(width as u32).to_le_bytes(), (rows as u32).to_le_bytes()].concat();
            read_frame(&mut renderer,0x8000_0006,&[dims.as_slice(), changed.as_slice()].concat());
            renderer.write_all(&[1]).unwrap();
            assert!(gpu.wait_touch(Duration::from_secs(3)).unwrap());
        }
        gpu.frames.send(GpuPacket::default()).unwrap();
        read_frame(&mut renderer,0,&[]);
        worker.join().unwrap();
    }
    #[cfg(feature="joinet-j13")]
    #[test]
    fn sgx_receives_the_second_frame_before_the_first_acknowledgment() {
        let (host,mut renderer)=UnixStream::pair().unwrap();
        renderer.set_read_timeout(Some(Duration::from_secs(3))).unwrap();
        let (frames,incoming)=mpsc::sync_channel(2);
        let (done,results)=mpsc::sync_channel(1);
        let worker=thread::spawn(move || pvr::run(host,incoming,done));
        let mut gpu=Gpu{child:None,frames,results,in_flight:false,
            #[cfg(feature = "touch-dashboard")] app_pixels:None, pending_touch:None,
            vertices:vec![1;120],app_texture:Vec::new()};
        assert!(gpu.submit_touch().unwrap());
        gpu.vertices=vec![2;120];
        assert!(gpu.submit_touch().unwrap());
        assert!(!gpu.submit_touch().unwrap());
        assert_eq!(gpu.frames_before_next_touch(),2);
        for id in [1,2] {
            let mut frame=[0u8;124];
            renderer.read_exact(&mut frame).unwrap();
            assert_eq!(frame[..4],3u32.to_le_bytes());
            assert_eq!(frame[4..],[id;120]);
        }
        assert!(!gpu.poll_touch().unwrap());
        renderer.write_all(&[1,1]).unwrap();
        for left in [1,0] {
            assert!(gpu.wait_touch(Duration::from_secs(3)).unwrap());
            assert_eq!(gpu.frames_before_next_touch(),left);
        }
        gpu.frames.send(GpuPacket::default()).unwrap();
        let mut end=[1u8;4];
        renderer.read_exact(&mut end).unwrap();
        assert_eq!(end,[0;4]);
        worker.join().unwrap();
    }
    #[cfg(feature="touch-dashboard")]
    #[test]
    fn pixi_gpu_reuses_two_allocations_during_sustained_presentation() {
        let (frames,incoming)=mpsc::sync_channel(1);
        let (done,results)=mpsc::sync_channel(1);
        let mut gpu=Gpu{child:None,frames,results,in_flight:false,
            #[cfg(feature = "touch-dashboard")] app_pixels:None, pending_touch:None,
            vertices:Vec::with_capacity(960_000),app_texture:Vec::with_capacity(4096)};
        let first=gpu.vertices.as_ptr();
        let first_texture=gpu.app_texture.as_ptr();
        let prepare=|gpu:&mut Gpu,n:u8|{
            gpu.begin_touch_frame();
            gpu.vertices.resize(960_000,n);
            if n%3!=0 {gpu.app_texture.resize(4096,n);}
            assert!(gpu.queue_touch(false).unwrap());
        };
        prepare(&mut gpu,1);
        let mut rendering=incoming.recv().unwrap();
        gpu.vertices=Vec::with_capacity(960_000);
        gpu.app_texture=Vec::with_capacity(4096);
        let second=gpu.vertices.as_ptr();
        let second_texture=gpu.app_texture.as_ptr();
        for index in 2..=2048 {
            let current=index as u8;
            prepare(&mut gpu,current);
            assert!(!gpu.can_prepare_touch());
            assert_eq!(rendering.vertices[0],current.wrapping_sub(1));
            let vertex=if index%2==0 {first}else{second};
            let texture=if index%2==0 {first_texture}else{second_texture};
            assert_eq!(rendering.vertices.as_ptr(),vertex);
            assert_eq!(rendering.surface.as_ptr(),texture);
            if current.wrapping_sub(1)%3==0 {assert!(rendering.surface.is_empty());}
            done.send((Ok(()),rendering)).unwrap();
            assert!(gpu.poll_touch().unwrap());
            assert!(gpu.can_prepare_touch());
            assert!(gpu.vertices.is_empty() && gpu.app_texture.is_empty());
            rendering=incoming.try_recv().unwrap();
        }
    }
    #[test]
    fn cpu_splash_retires_pending_gpu_vertices_before_presenting() {
        let (mut screen,path,before) = fixture(640,480,0,false);
        let (frames,incoming) = mpsc::sync_channel(1);
        let (_done,results) = mpsc::sync_channel(1);
        screen.gpu = Some(Gpu { child:None,frames,results,in_flight:false,
            #[cfg(feature = "touch-dashboard")] app_pixels:None, vertices:vec![0x7f;120],
            #[cfg(feature = "touch-dashboard")] pending_touch:None,
            #[cfg(feature = "touch-dashboard")] app_texture:Vec::new() });
        let mut source = vec![0;boot_splash::WIDTH*boot_splash::HEIGHT];
        boot_splash::render_frame(&mut source,8,false,"STARTING DIAMOND",0);
        screen.present_splash(&source).unwrap();
        assert!(screen.gpu.is_none());
        #[cfg(feature="touch-dashboard")]
        assert_eq!(incoming.try_recv().unwrap(),GpuPacket::default(),"only the graceful restore command is allowed");
        assert!(matches!(incoming.try_recv(),Err(mpsc::TryRecvError::Disconnected)));
        let presented = fs::read(&path).unwrap();
        assert_ne!(presented,before);
        let expected: Vec<u8> = source.iter().flat_map(|pixel| pixel.to_le_bytes()).collect();
        assert_eq!(&presented[..expected.len()],&expected);
        assert_eq!(&presented[expected.len()..],&before[expected.len()..]);
        fs::remove_file(path).unwrap();
    }
}

type BrowserEntries = Vec<(PathBuf, bool)>;
type BrowserScan = (BrowserEntries, std::collections::HashMap<PathBuf, String>);
type MountIdentity = (u64, Option<u64>);

fn volume_identity(volume: &Path) -> io::Result<Option<MountIdentity>> {
    let mounts = fs::read_to_string("/proc/self/mountinfo")?;
    Ok(mounts.lines().find_map(|line| {
        let mut fields = line.split_whitespace();
        let id = fields.next()?.parse().ok()?;
        let device = fields.nth(1)?;
        if Path::new(fields.nth(1)?) != volume { return None; }
        Some((id, library::disk_sequence(&Path::new("/sys/dev/block").join(device))))
    }))
}

#[derive(Clone, Copy)]
enum FileCommand { Copy, Cut, Paste, Delete }

impl FileCommand {
    fn label(self) -> &'static str {
        match self { Self::Copy => "COPY", Self::Cut => "CUT", Self::Paste => "PASTE", Self::Delete => "DELETE" }
    }
}

enum FileMenu {
    Commands(usize),
    ConfirmDelete(storage::Selection),
}

fn button_hints(s: &mut Screen, x: i32, y: i32, width: i32, hints: &[(&str, &str)]) {
    shared_dashboard::hints(s,x,y,width,hints);
}

struct FileBrowser {
    show_hidden: bool,
    media: bool,
    root: PathBuf,
    directory: PathBuf,
    parents: Vec<PathBuf>,
    volume_mount: Option<(PathBuf, MountIdentity)>,
    mount_probe: Option<(PathBuf, mpsc::Receiver<io::Result<Option<MountIdentity>>>)>,
    entries: BrowserEntries,
    neogeo: diamond_j36::neogeo::Library,
    volume_labels: std::collections::HashMap<PathBuf,String>,
    selected: usize,
    preferred: Option<PathBuf>,
    scan: Option<(PathBuf, mpsc::Receiver<io::Result<BrowserScan>>)>,
    scan_failed: bool,
    menu: Option<FileMenu>,
    clipboard: Option<(storage::Selection, bool)>,
}
impl FileBrowser {
    fn new(media: bool) -> Self {
        let mut browser = Self::at(if media { library::MEDIA } else { "/storage" });
        browser.refresh();
        browser
    }
    fn at(root: &str) -> Self {
        let media = root == library::MEDIA;
        let root = PathBuf::from(root);
        Self { show_hidden: false, media, directory: root.clone(), parents: Vec::new(), volume_mount: None, mount_probe: None, root, entries: Vec::new(), selected: 0,
            neogeo: Default::default(), volume_labels: Default::default(), preferred: None, scan: None, scan_failed: false, menu: None, clipboard: None }
    }
    fn set_visibility(&mut self, show_hidden: bool) {
        if self.show_hidden != show_hidden {
            self.show_hidden = show_hidden;
            self.scan = None;
            self.refresh();
        }
    }
    fn refresh(&mut self) {
        if let Some(volume) = library::removable_root(&self.directory) {
            if self.mount_probe.as_ref().is_none_or(|(pending, _)| pending != &volume) {
                let (tx, rx) = mpsc::channel();
                self.mount_probe = Some((volume.clone(), rx));
                thread::spawn(move || { let _ = tx.send(volume_identity(&volume)); });
            }
        } else { self.volume_mount = None; self.mount_probe = None; }
        if self.scan.is_some() || self.menu.is_some() { return; }
        let directory = self.directory.clone();
        let path = directory.clone();
        let media = self.media;
        let show_hidden = self.show_hidden;
        let root = self.root.clone();
        let volumes = !media && directory == self.root;
        let (tx, rx) = mpsc::sync_channel(1);
        thread::spawn(move || {
            if media || root == Path::new(library::GAMES) {
                // Resolve labels on the scan worker, never from the render loop.
                let _ = tx.send(library::entries(&path,&root,show_hidden).map(|entries| {
                    let labels = entries.iter().filter_map(|(path, _)| {
                        game_install::app_id(path)?;
                        Some((path.clone(), game_install::installed_title(path)?))
                    }).collect();
                    (entries, labels)
                }));
                return;
            }
            if image_browsable() && path.starts_with("/storage/Library") {
                let root = if media { "/share" } else { "/storage/Library" };
                let entries = diamond_j36::virtua::library_entries(Path::new(layout::share_image()), &path, Path::new(root), Some(show_hidden));
                let _ = tx.send(entries.map(|mut entries| {
                    entries.sort_by(|a,b| (!a.1, &a.0).cmp(&(!b.1, &b.0)));
                    (entries, Default::default())
                }));
                return;
            }
            let parent_device = volumes.then(|| fs::metadata(&path).ok()).flatten().map(|metadata| metadata.dev());
            let mut entries: BrowserEntries = fs::read_dir(path).into_iter().flatten().flatten()
                .filter_map(|entry| {
                    if !library::visible(&entry,show_hidden) { return None; }
                    let kind = entry.file_type().ok()?;
                    let path = entry.path();
                    let library = !media && path == Path::new("/storage/Library");
                    if library && !Path::new("/storage-local").exists() && !image_browsable() { return None; }
                    if volumes && path == Path::new(layout::DEVICE_CARD) { return None; }
                    if let Some(parent_device) = parent_device {
                        if !library && entry.metadata().ok()?.dev() == parent_device { return None; }
                    }
                    if kind.is_dir() || kind.is_file() || library {
                        Some((path, kind.is_dir() || library))
                    } else { None }
                }).collect();
            entries.sort_by(|a,b| (!a.1, &a.0).cmp(&(!b.1, &b.0)));
            let _ = tx.send(Ok((entries, Default::default())));
        });
        self.scan = Some((directory, rx));
    }
    fn poll(&mut self) {
        // Check the insertion even when a file menu is open or a directory read
        // is stuck on unplug. Linux may reuse the device name and the mount ID.
        if let Some((volume, rx)) = &self.mount_probe {
            match rx.try_recv() {
                Ok(Ok(identity)) => {
                    let same_path = library::removable_root(&self.directory).as_ref() == Some(volume);
                    if same_path && (identity.is_none() || self.volume_mount.as_ref()
                        .is_some_and(|(path, old)| path == volume && Some(*old) != identity)) {
                        self.directory = self.root.clone();
                        self.parents.clear();
                        self.entries.clear();
                        self.preferred = None;
                        self.selected = 0;
                        self.clipboard = None;
                        self.menu = None;
                        self.scan = None;
                        self.refresh();
                    } else {
                        if same_path { self.volume_mount = identity.map(|id| (volume.clone(), id)); }
                        self.mount_probe = None;
                    }
                }
                Err(mpsc::TryRecvError::Empty) => {}
                _ => self.mount_probe = None,
            }
        }
        if self.menu.is_some() { return; }
        let Some((directory, rx)) = &self.scan else { return; };
        let entries = match rx.try_recv() {
            Ok(entries) => entries,
            Err(mpsc::TryRecvError::Empty) => return,
            Err(mpsc::TryRecvError::Disconnected) => Err(io::ErrorKind::Interrupted.into()),
        };
        let current = *directory == self.directory;
        self.scan = None;
        if !current { self.refresh(); return; }
        // Publication moves an owned game folder to a private staging name.
        // A browser opened before the update may still point inside it.
        if entries.as_ref().is_err_and(|e| matches!(e.kind(), io::ErrorKind::NotFound | io::ErrorKind::NotADirectory))
            && self.return_to_games() {
            self.refresh();
            return;
        }
        let previous = self.preferred.take().or_else(|| self.entries.get(self.selected).map(|entry| entry.0.clone()));
        self.scan_failed = entries.is_err();
        let (entries, labels) = entries.unwrap_or_default();
        self.entries = entries;
        if self.directory==self.root && self.root==Path::new(library::GAMES) {
            self.entries.extend(self.neogeo.keys().cloned().map(|p|(p,false)));
        }
        self.volume_labels = fs::read_dir(layout::VOLUME_LABELS).into_iter().flatten().flatten()
            .filter_map(|e| Some((Path::new("/storage").join(e.file_name()), fs::read_to_string(e.path()).ok()?))).collect();
        self.volume_labels.extend(labels);
        self.selected = previous.and_then(|p| self.entries.iter().position(|entry| entry.0 == p)).unwrap_or(0);
    }
    fn return_to_games(&mut self) -> bool {
        if self.root != Path::new(library::GAMES) { return false; }
        let Some(name) = self.directory.strip_prefix(&self.root).ok()
            .and_then(|p|p.iter().next()).and_then(|name|name.to_str())
            .filter(|id|game_install::valid_app_id(id)) else { return false; };
        self.preferred = Some(Path::new(game_install::APPS).join(name));
        self.directory = self.root.clone();
        self.parents.clear();
        self.entries.clear();
        self.scan_failed = false;
        self.selected = 0;
        true
    }
    fn enter(&mut self, directory: PathBuf) {
        self.parents.push(std::mem::replace(&mut self.directory,directory));
        self.selected=0;
        self.preferred=None;
        self.entries.clear();
        self.refresh();
    }
    fn back(&mut self) -> bool {
        let Some(parent) = self.parents.pop() else { return false; };
        self.preferred = Some(self.directory.clone());
        self.directory = parent;
        self.entries.clear();
        self.selected = 0;
        self.refresh();
        true
    }
    fn archive_row(&self, path: &Path, directory: bool, local_ready: bool, pc_mode: bool) -> Option<shared_dashboard::ArchiveRow> {
        use shared_dashboard::ArchiveRow;
        if self.root != Path::new("/storage") || directory || !path.starts_with(&self.root)
            || library::private_path(path) || !archive_extract::is_archive(path) {
            return None;
        }
        Some(if pc_mode || (!local_ready && path.starts_with("/storage/Library")) {
            ArchiveRow::ReadOnly
        } else {
            ArchiveRow::Extract
        })
    }
    fn commands(&self) -> Vec<FileCommand> {
        let mut commands = Vec::new();
        if self.directory == self.root || (self.directory.starts_with("/storage/Library") &&
            !Path::new("/storage-local").exists()) { return commands; }
        if self.entries.get(self.selected).is_some() {
            commands.extend([FileCommand::Copy, FileCommand::Cut]);
        }
        if self.clipboard.is_some() { commands.push(FileCommand::Paste); }
        if self.entries.get(self.selected).is_some() { commands.push(FileCommand::Delete); }
        commands
    }
    fn menu_key(&mut self, key: u16, notifications: &mut Notifications) -> Option<&'static str> {
        let menu = self.menu.take()?;
        if matches!(key, 1 | 0x131 | 0x134) { return None; }
        match menu {
            FileMenu::Commands(row) => {
                let commands = self.commands();
                if commands.is_empty() { return None; }
                let row = row.min(commands.len() - 1);
                match key {
                    103 => self.menu = Some(FileMenu::Commands(row.saturating_sub(1))),
                    108 => self.menu = Some(FileMenu::Commands((row + 1).min(commands.len() - 1))),
                    28 | 0x130 | 0x13b => match commands[row] {
                        FileCommand::Paste => {
                            let Some((source, cut)) = self.clipboard.as_ref() else { return None; };
                            let source = source.clone();
                            let (directory, cut) = (self.directory.clone(), *cut);
                            let progress = Arc::new(storage::CopyProgress::default());
                            let worker_progress = Arc::clone(&progress);
                            notifications.start_file_operation(Some(progress), move || {
                                storage::paste(&source, &directory, cut, &worker_progress)
                            });
                        }
                        command => {
                            let (path, _) = self.entries.get(self.selected)?;
                            let source = match storage::Selection::new(path.clone()) {
                                Ok(source) => source,
                                Err(error) => { eprintln!("Diamond: storage selection: {error}"); return Some("FILE UNAVAILABLE"); }
                            };
                            match command {
                                FileCommand::Copy | FileCommand::Cut => {
                                    self.clipboard = Some((source, matches!(command, FileCommand::Cut)));
                                    return Some("SELECT DESTINATION AND PASTE");
                                }
                                FileCommand::Delete => self.menu = Some(FileMenu::ConfirmDelete(source)),
                                FileCommand::Paste => unreachable!(),
                            }
                        }
                    },
                    _ => self.menu = Some(FileMenu::Commands(row)),
                }
            }
            FileMenu::ConfirmDelete(source) => {
                if matches!(key, 28 | 0x130 | 0x13b) {
                    if self.clipboard.as_ref().is_some_and(|(file, _)| file.path.starts_with(&source.path)) {
                        self.clipboard = None;
                    }
                    notifications.start_file_operation(None, move || storage::delete(&source).map(|()| storage::Transfer::Complete));
                } else { self.menu = Some(FileMenu::ConfirmDelete(source)); }
            }
        }
        None
    }
    fn draw(&self, screen: &mut Screen, pc_mode: bool, local_ready: bool, usb_status: &str, operation_busy: bool) {
        let(w,h)=(screen.width as i32,screen.height as i32);
        let games=self.root==Path::new(library::GAMES);
        let storage_root=!self.media&&!games&&self.directory==self.root;
        let show_usb_status=storage_root&&!usb_status.is_empty();
        let location=if self.directory==self.root {String::new()}
            else if self.directory==Path::new("/storage/Library") {"VIRTUA".to_owned()}
            else {self.volume_labels.get(&self.directory).cloned().unwrap_or_else(||self.directory.file_name().unwrap_or_default().to_string_lossy().into_owned())};
        let (start,visible)=if games {
            let grid=shared_dashboard::GameGrid::new(w,h);
            (grid.start(self.selected),grid.capacity())
        } else {
            let visible=shared_dashboard::file_visible(h,storage_root,show_usb_status);
            (self.selected.saturating_sub(visible-1),visible)
        };
        let names:Vec<String>=self.entries.iter().skip(start).take(visible).map(|(path,_)| {
            if let Some(game)=self.neogeo.get(path) {game.title.clone()}
            else if path==Path::new("/storage/Library") {"VIRTUA".into()}
            else if path==Path::new(library::DOWNLOADS) {"Downloads".into()}
            else {self.volume_labels.get(path).cloned().unwrap_or_else(||path.file_name().unwrap_or_default().to_string_lossy().into_owned())}
        }).collect();
        let entries:Vec<_>=self.entries.iter().skip(start).take(visible).zip(&names).map(|((path,directory),name)|shared_dashboard::FileEntry{
            name,directory:*directory,cover:self.neogeo.get(path).map(|item|item.cover.as_slice()),
            installed:games && game_install::app_id(path).is_some(),
            archive:self.archive_row(path,*directory,local_ready,pc_mode),
            origin:if path==Path::new("/storage/Library") {
                if local_ready {"LOCAL STORAGE"} else if pc_mode {"SHARED WITH COMPUTER / READ ONLY"} else {"LOCAL STORAGE UNAVAILABLE"}
            }else if path.file_name().is_some_and(|n|n.as_encoded_bytes().starts_with(b"mmcblk")) {"SD"}else{"USB"},
        }).collect();
        let empty_message=if self.entries.is_empty()&&self.scan.is_none() {Some(
            if self.scan_failed {"DIRECTORY UNAVAILABLE"}
            else if !local_ready&&storage_root {if pc_mode {"SWITCH TO STANDARD MODE"} else {"LOCAL STORAGE UNAVAILABLE"}}
            else {"NO FILES / ADD VIA STORAGE"})} else {None};
        shared_dashboard::files(screen,shared_dashboard::Files{
            kind:if games {shared_dashboard::FileKind::Games { offset:start, total:self.entries.len() }} else if self.media {shared_dashboard::FileKind::Media} else {shared_dashboard::FileKind::Storage},
            location:&location,volume_root:storage_root,pc_mode,entries:&entries,
            start:0,selected:if games {self.selected} else {self.selected-start},empty_message,
            usb_status:if show_usb_status {usb_status} else {""},
        });
        let selected_archive=self.entries.get(self.selected)
            .and_then(|(path,directory)|self.archive_row(path,*directory,local_ready,pc_mode));
        let hints: &[(&str,&str)] = match &self.menu {
            Some(FileMenu::ConfirmDelete(_)) => &[("A","DELETE"),("B","CANCEL")],
            Some(FileMenu::Commands(_)) => &[("A","SELECT"),("B","CANCEL")],
            None if games && !self.entries.is_empty() => &[("A","OPEN/PLAY"),("B","BACK"),("MENU","RECENT APPS")],
            None if games => &[("B","BACK"),("MENU","RECENT APPS")],
            None if self.media && !self.entries.is_empty() => &[("A","OPEN/PLAY"),("B","BACK")],
            None if self.media => &[("B","BACK")],
            None if selected_archive==Some(shared_dashboard::ArchiveRow::Extract) && !operation_busy && !self.commands().is_empty()
                => &[("A","EXTRACT"),("Y","COMMANDS"),("B","BACK")],
            None if selected_archive==Some(shared_dashboard::ArchiveRow::Extract) => &[("A","EXTRACT"),("B","BACK")],
            None if pc_mode && !local_ready && self.directory.starts_with("/storage/Library") => &[("A","OPEN"),("B","BACK")],
            None if !operation_busy && !self.commands().is_empty() => &[("A","OPEN"),("Y","COMMANDS"),("B","BACK")],
            None => &[("A","OPEN"),("B","BACK")],
        };
        button_hints(screen,24,h-45,w-48,hints);
        if let Some(menu) = &self.menu {
            let width = (w-48).min(390);
            let x = (w-width)/2;
            let y = h/2-88;
            screen.rounded(x,y,width,176,14,0x18243d);
            match menu {
                FileMenu::Commands(row) => for (i, command) in self.commands().iter().enumerate() {
                    let top = y+12+i as i32*38;
                    if i == *row { screen.rounded(x+12,top,width-24,33,8,0x2469ac); }
                    screen.text(x+24,top+6,command.label(),2,0xffffff);
                },
                FileMenu::ConfirmDelete(selection) => {
                    screen.text(x+20,y+20,"DELETE SELECTED ITEM?",2,0xffffff);
                    let name = selection.path.file_name().unwrap_or_default().to_string_lossy();
                    screen.text_case(x+20,y+62,fit_text(&name,2,width-40),2,0xffffff);

                }
            }
        }
    }
}
struct AppPreview {
    snapshot: Arc<Vec<u8>>,
    started: Instant,
    expanding: Option<shared_dashboard::Rect>,
    // The foreground app stays in its own slot until a switch is confirmed.
    // Track a background choice by identity in case a process exits.
    selected: Option<AppIdentity>,
}

fn recent_bounds(w:i32,h:i32,count:usize,index:usize,selected:bool)->shared_dashboard::Rect {
    let span=((w-32)/(count as i32).max(1)).min(w*3/4);
    let width=span-if selected {14}else{30};
    let height=width*h/w;
    shared_dashboard::Rect{x:(w-span*count as i32)/2+index as i32*span+(span-width)/2,
        y:(h-height)/2,w:width,h:height}
}
fn draw_recents(screen: &mut Screen, background: &mut [BackgroundApp], count: usize, selected: usize) {
    for (i,app) in background.iter_mut().enumerate() {
        let rect=recent_bounds(screen.width as i32,screen.height as i32,count,i,i==selected);
        let (rows,stride)=(screen.height,screen.stride);
        let pixels = app.snapshot.as_mut().and_then(diamond_j36::hyper64::Frame::pixels);
        shared_dashboard::app_card(screen,rect,pixels,rows,stride,i==selected);
        if pixels.is_none() {
            let label=app.label.get_or_init(|| app_label(&app.identity));
            screen.text_case(rect.x+8,rect.y+8,fit_text(label,1,rect.w-16),1,0xffffff);
        }
    }
}

impl AppPreview {
    const RESUME:Duration=Duration::from_millis(165);
    fn from_pixels(snapshot:Arc<Vec<u8>>)->Self {
        Self {snapshot,started:Instant::now(),expanding:None,selected:None}
    }
    fn new(screen: &Screen) -> Self {
        let mut snapshot=vec![0;screen.pixels.len()];
        let _=screen.file.read_exact_at(&mut snapshot,0);
        Self::from_pixels(Arc::new(snapshot))
    }
    fn library(screen: &mut Screen, games: &FileBrowser, status: &wifi::Status) -> Self {
        // The Mali worker can own scanout. Draw a complete CPU snapshot rather
        // than reading back an unrelated frame from fb0.
        screen.retire_gpu();
        shared_dashboard::background(screen, 0.);
        status.draw(screen);
        shared_dashboard::divider(screen);
        shared_dashboard::title(screen, "GAME LIBRARY");
        games.draw(screen, false, true, "", false);
        Self::from_pixels(Arc::new(screen.pixels.clone()))
    }
    fn expand(&mut self, origin:shared_dashboard::Rect) {
        self.started=Instant::now();
        self.expanding=Some(origin);
    }
    fn focus(&self, apps: &[BackgroundApp]) -> usize {
        self.selected.as_ref().and_then(|id| parked_index(apps,id)).unwrap_or(apps.len())
    }
    fn navigate(&mut self, apps: &[BackgroundApp], forward: bool) {
        let index = self.focus(apps);
        let next = if forward { index+1 } else { index.saturating_sub(1) };
        self.selected = apps.get(next).map(|app| app.identity.clone());
    }
    fn current_bounds(&self,w:i32,h:i32,apps:&[BackgroundApp]) -> shared_dashboard::Rect {
        let elapsed=self.started.elapsed();
        if self.expanding.is_some() || apps.is_empty() { return self.bounds(w,h,elapsed); }
        let target=recent_bounds(w,h,apps.len()+1,apps.len(),self.focus(apps)==apps.len());
        let t=1.-(1.-(elapsed.as_secs_f32()*4.).min(1.)).powi(3);
        let scale=|v:i32| (v as f32*t).round() as i32;
        shared_dashboard::Rect{x:scale(target.x),y:scale(target.y),w:w-scale(w-target.w),h:h-scale(h-target.h)}
    }
    fn bounds(&self,w:i32,h:i32,elapsed:Duration)->shared_dashboard::Rect {
        if let Some(from)=self.expanding {
            let remaining=(1.-(elapsed.as_secs_f32()/Self::RESUME.as_secs_f32()).min(1.)).powi(3);
            let scale=|v:i32| (v as f32*remaining).round() as i32;
            return shared_dashboard::Rect{x:scale(from.x),y:scale(from.y),w:w-scale(w-from.w),h:h-scale(h-from.h)};
        }
        let t=1.-(1.-(elapsed.as_secs_f32()*4.).min(1.)).powi(3);
        let (x,y)=((w as f32*t/8.) as i32,(h as f32*t/8.) as i32);
        shared_dashboard::Rect{x,y,w:w-2*x,h:h-2*y}
    }
    fn draw(&self, screen: &mut Screen, status: &wifi::Status, alerts:&mut phone_notifications::Overlay,
            apps:&mut [BackgroundApp]) {
        let rect=self.current_bounds(screen.width as i32,screen.height as i32,apps);
        shared_dashboard::background(screen,0.);
        let focus=self.focus(apps);
        if self.expanding.is_none() { draw_recents(screen,apps,apps.len()+1,focus); }
        shared_dashboard::app_card(screen,rect,Some(&self.snapshot),screen.height,screen.stride,focus==apps.len());
        if rect.y>=36 {status.draw(screen);}
        alerts.draw(screen);
    }
}
// Stream and many USB gamepads only report transitions. Synthesize one
// keyboard hold per press, independently for each pad and button. Leave
// normal game input and devices with native EV_KEY repeats unchanged.
#[derive(Default)]
struct ButtonHolds {
    select: Option<Instant>,
    shift: Option<Instant>,
}
impl ButtonHolds {
    fn event(&mut self, code: u16, value: i32, now: Instant) {
        let slot = match code {
            0x130 => &mut self.select,
            0x13a => &mut self.shift,
            _ => return,
        };
        if value == 1 {
            slot.get_or_insert(now + Duration::from_millis(450));
        } else {
            *slot = None;
        }
    }

    fn poll(&mut self, now: Instant, keys: &mut Vec<u16>) {
        for (slot, key) in [(&mut self.select, keyboard::HELD_SELECT), (&mut self.shift, keyboard::HELD_SHIFT)] {
            if slot.is_some_and(|deadline| now >= deadline) {
                *slot = None;
                keys.push(key);
            }
        }
    }
}

#[test]
fn stream_holds_latch_shift_once_and_cancel_on_release_or_native_repeat() {
    let now = Instant::now();
    let mut holds = ButtonHolds::default();
    let mut pressed = Vec::new();
    let mut k = keyboard::Keyboard::new(32, false);
    for key in [108,108,0x130] { k.key(key); }
    holds.event(0x130, 1, now);
    holds.poll(now + Duration::from_millis(449), &mut pressed);
    assert!(pressed.is_empty());
    holds.poll(now + Duration::from_millis(450), &mut pressed);
    holds.poll(now + Duration::from_secs(2), &mut pressed);
    assert_eq!(pressed, [keyboard::HELD_SELECT]);
    for key in [pressed.pop().unwrap(),103,103] { k.key(key); }
    for _ in 0..2 { assert_eq!(k.inline_key(28).1.as_deref(), Some("TQ\n")); }

    holds.event(0x130, 1, now);
    holds.event(0x13a, 1, now);
    holds.event(0x130, 0, now);
    holds.poll(now + Duration::from_secs(1), &mut pressed);
    assert_eq!(pressed, [keyboard::HELD_SHIFT]);
    holds.event(0x13a, 1, now);
    holds.event(0x13a, 2, now);
    holds.poll(now + Duration::from_secs(1), &mut pressed);
    assert_eq!(pressed.len(), 1);
}

struct InputDevice {
    holds: ButtonHolds,
    path: PathBuf,
    file: File,
    usb: bool,
    meta: u8,
    pad: Option<physical_gamepad::Decoder>,
    navigation: LibraryNavigation,
}

// Use only physical left-stick and hat events here. The D-pad buttons
// already arrive through key(), and games have their own controller broker.
#[derive(Default)]
struct LibraryNavigation {
    direction: Option<u16>,
    repeat: Option<Instant>,
    blocked: bool,
}
impl LibraryNavigation {
    fn axes(&mut self, axes: [i32;8]) {
        let (x,y) = if axes[6]!=0 || axes[7]!=0 {
            (axes[6]*32767,axes[7]*32767)
        } else { (axes[0],axes[1]) };
        let next = match x.abs().max(y.abs()) {
            0..=8192 => None,
            8193..=14999 => return,
            _ => {
                let horizontal = if (x.abs()-y.abs()).abs() < 4000 && self.direction.is_some() {
                    matches!(self.direction,Some(105|106))
                } else { x.abs() >= y.abs() };
                Some(if horizontal { if x<0 {105} else {106} } else if y<0 {103} else {108})
            }
        };
        if self.direction!=next {
            self.direction=next;
            self.repeat=None;
            if next.is_none() { self.blocked=false; }
        }
    }
    fn step(&mut self, active:bool, now:Instant)->Option<u16> {
        let direction=self.direction?;
        if !active { self.blocked=true; }
        if self.blocked || self.repeat.is_some_and(|at|now<at) { return None; }
        let delay=if self.repeat.is_some(){120}else{360};
        self.repeat=Some(now+Duration::from_millis(delay));
        Some(direction)
    }
}

#[test]
fn library_navigation_uses_left_stick_and_hat_without_replaying_held_input() {
    let mut nav=LibraryNavigation::default();
    let now=Instant::now();
    nav.axes([2500,0,30000,0,0,0,0,0]);
    assert_eq!(nav.step(true,now),None);
    nav.axes([24000,0,0,0,0,0,0,0]);
    assert_eq!(nav.step(true,now),Some(106));
    nav.axes([20000,20700,0,0,0,0,0,0]);
    assert_eq!(nav.step(true,now+Duration::from_millis(200)),None);
    assert_eq!(nav.step(true,now+Duration::from_millis(360)),Some(106));
    assert_eq!(nav.step(false,now+Duration::from_secs(1)),None);
    assert_eq!(nav.step(true,now+Duration::from_secs(2)),None);
    nav.axes([0;8]);
    nav.axes([0,0,0,0,0,0,0,-1]);
    assert_eq!(nav.step(true,now+Duration::from_secs(2)),Some(103));
}

#[test]
fn usb_keyboard_uses_dashboard_bindings_only_while_dashboard_owns_input() {
    let mut dev=InputDevice { holds: Default::default(), path: "/dev/null".into(), file: File::open("/dev/null").unwrap(), usb: true, meta: 0,
        pad:None, navigation:Default::default() };
    for (raw, mapped) in [(1,0x131),(15,15),(28,0x130),(96,0x130)] {
        assert_eq!(dev.key(raw,1,false),Some(mapped));
        assert_eq!(dev.key(raw,1,true),None);
    }
    for raw in [1,15,28,50,88,96,139,172] { assert_eq!(dev.key(raw,1,true),None); }
    for meta in [125,126] {
        assert_eq!(dev.key(meta,1,true),None);
        assert_eq!(dev.key(50,1,true),Some(KEY_MANAGE_APP));
        assert_eq!(dev.key(50,2,true),None);
        assert_eq!(dev.key(meta,0,true),None);
        assert_eq!(dev.key(50,1,true),None);
    }
    assert_eq!(dev.key(0x110,1,false),None);
    dev.usb=false;
    assert_eq!(dev.key(139,1,true),Some(0x13c));
}

const KEY_MANAGE_APP: u16 = 0xfff0;

impl InputDevice {
    fn sync_meta(&mut self) {
        let mut held = [0u8; 96];
        self.meta = 0;
        self.holds = ButtonHolds::default();
        if self.usb && unsafe { ioctl(self.file.as_raw_fd(), 0x8060_4518, held.as_mut_ptr()) } >= 0 {
            for (bit, code) in [125usize, 126].into_iter().enumerate() {
                self.meta |= ((held[code / 8] >> (code % 8)) & 1) << bit;
            }
        }
    }

    fn key(&mut self, code: u16, value: i32, app_owns_keyboard: bool) -> Option<u16> {
        if self.usb && matches!(code, 0x130 | 0x13a) {
            self.holds.event(code, value, Instant::now());
        }
        if self.usb && matches!(code, 125 | 126) {
            let bit = 1 << (code - 125);
            if value == 0 { self.meta &= !bit; } else { self.meta |= bit; }
        }
        if self.usb && app_owns_keyboard && code < 256 {
            return (code == 50 && self.meta != 0 && value == 1).then_some(KEY_MANAGE_APP);
        }
        let key = match code {
            0x110..=0x117 => return None,
            1 => 0x131, 28 | 96 => 0x130,
            0x220 => 103, 0x221 => 108, 0x222 => 105, 0x223 => 106,
            139 | 172 => 0x13c, _ => code,
        };
        match value {
            1 => Some(key),
            2 if matches!(key,103|108|105|106|114|115) => Some(key),
            2 if key == 0x130 => Some(keyboard::HELD_SELECT),
            2 if key == 0x13a => Some(keyboard::HELD_SHIFT),
            _ => None,
        }
    }
}

fn discover_inputs(known: Vec<PathBuf>, found: mpsc::Sender<InputDevice>) {
    let mut paths: Vec<_> = fs::read_dir("/dev/input").into_iter().flatten().flatten()
        .filter(|entry| entry.file_name().to_string_lossy().starts_with("event"))
        .map(|entry| entry.path()).filter(|path| !known.contains(path)).collect();
    paths.sort();
    for path in paths {
        if let Ok(file) = OpenOptions::new().read(true).custom_flags(0x800).open(&path) {
            let mut id = [0u16; 4];
            let identified = unsafe { ioctl(file.as_raw_fd(), 0x8008_4502, id.as_mut_ptr()) } >= 0;
            if identified && id[0] == 6 { continue; } // BUS_VIRTUAL managed application controller
            let usb = identified && id[0] == 3;
            let pad=physical_gamepad::Decoder::open(&file);
            let mut device = InputDevice { holds: Default::default(), path, file, usb, meta: 0, pad, navigation:Default::default() };
            device.sync_meta();
            if found.send(device).is_err() { break; }
        }
    }
}

struct InputDiscovery {
    scan: Option<mpsc::Receiver<InputDevice>>,
    next: Instant,
}

impl InputDiscovery {
    fn poll(&mut self, devices: &mut Vec<InputDevice>, now: Instant) {
        if let Some(scan) = &self.scan {
            loop {
                match scan.try_recv() {
                    Ok(device) => devices.push(device),
                    Err(mpsc::TryRecvError::Empty) => return,
                    Err(mpsc::TryRecvError::Disconnected) => break,
                }
            }
            self.scan = None;
        }
        if now >= self.next {
            let known = devices.iter().map(|d| d.path.clone()).collect();
            let (tx, rx) = mpsc::channel();
            // Opening evdev may resume a USB interface even with O_NONBLOCK.
            // Existing descriptors stay with the UI and report ENODEV on unplug.
            thread::spawn(move || discover_inputs(known, tx));
            self.scan = Some(rx);
            self.next = now + Duration::from_secs(1);
        }
    }
}

fn keys(devices: &mut Vec<InputDevice>) -> Vec<u16> {
    read_keys(devices,None,false,false)
}

fn read_keys(devices:&mut Vec<InputDevice>, mut view:Option<&mut gamepad_view::View>, app_owns_keyboard:bool, local_only:bool) -> Vec<u16> {
    let mut keys = Vec::new();
    let mut bytes = [0u8;16*32];
    devices.retain_mut(|device| {
        // ARM32 kernel evdev ABI: 8-byte timeval, type/code, signed value.
        // Bound each descriptor's work even while analog axes are noisy.
        for _ in 0..8 {
            match device.file.read(&mut bytes) {
                Ok(0) => return false,
                Ok(n) => {
                    for e in bytes[..n].chunks_exact(16) {
                        let kind = u16::from_ne_bytes([e[8],e[9]]);
                        let code = u16::from_ne_bytes([e[10],e[11]]);
                        let value = i32::from_ne_bytes(e[12..16].try_into().unwrap());
                        if let Some(v)=view.as_deref_mut() {
                            v.event(&device.path,kind,code,value,Instant::now());
                        }
                        if kind==0 || kind==3 && matches!(code,0|1|16|17) {
                            if let Some(state)=device.pad.as_mut().and_then(|pad|pad.feed(&device.file,kind,code,value)) {
                                device.navigation.axes(state.axes);
                            }
                        }
                        if kind == 1 {
                            if local_only && device.usb {continue;}
                            if let Some(key) = device.key(code, value, app_owns_keyboard) { keys.push(key); }
                        } else if kind == 0 && code == 3 {
                            device.sync_meta();
                        }
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(_) => return false,
            }
        }
        if device.usb {
            if local_only { device.holds = ButtonHolds::default(); }
            else { device.holds.poll(Instant::now(), &mut keys); }
        }
        true
    });
    keys
}

// Each potentially blocking service owns a separate coalescing mailbox.
// The UI never waits for storage, a mixer process, or a sysfs transaction.
#[derive(Clone)]
struct Service<T> {
    pending: Arc<(Mutex<Option<T>>, Condvar)>,
}
impl<T: Send + 'static> Service<T> {
    fn new(mut action: impl FnMut(T) + Send + 'static) -> Self {
        Self::interruptible(move |task, _| action(task))
    }
    fn interruptible(mut action: impl FnMut(T, &dyn Fn(Duration) -> bool) + Send + 'static) -> Self {
        let pending = Arc::new((Mutex::new(None), Condvar::new()));
        let mailbox = Arc::clone(&pending);
        thread::spawn(move || loop {
            let (lock, ready) = &*mailbox;
            let mut item = lock.lock().unwrap();
            while item.is_none() { item = ready.wait(item).unwrap(); }
            let task = item.take().unwrap();
            drop(item);
            action(task, &|delay| {
                let (next, _) = ready.wait_timeout_while(lock.lock().unwrap(), delay, |p| p.is_none()).unwrap();
                next.is_some()
            });
        });
        Self { pending }
    }
    fn submit(&self, item: T) {
        let (lock, ready) = &*self.pending;
        *lock.lock().unwrap() = Some(item);
        ready.notify_one();
    }
}

const BACKLIGHT: &str = "/sys/class/backlight/j36-backlight";
const DEFAULT_BRIGHTNESS: u8 = 40;

// PID 1 probes the backlight after the first dashboard frame. Wait only on
// the brightness worker, and let a newer sleep/wake request cancel a retry.
fn set_backlight(dir: &Path, percent: Option<u8>, superseded: &dyn Fn(Duration) -> bool) -> Option<io::Result<()>> {
    let write = || -> io::Result<()> {
        let level = if let Some(percent) = percent {
            let max = fs::read_to_string(dir.join("max_brightness"))?.trim().parse::<u32>()
                .ok().filter(|&n| n > 0).ok_or_else(|| io::Error::other("Invalid brightness range"))?;
            (u64::from(max) * u64::from(percent.min(100)) / 100).max(1)
        } else { 0 };
        OpenOptions::new().write(true).truncate(true).open(dir.join("brightness"))?
            .write_all(level.to_string().as_bytes())
    };
    for _ in 0..40 {
        match write() {
            Err(e) if matches!(e.kind(), io::ErrorKind::NotFound | io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted)
                || matches!(e.raw_os_error(), Some(16 | 19)) => { // Linux EBUSY / ENODEV
                if superseded(Duration::from_millis(50)) { return None; }
            }
            result => return Some(result),
        }
    }
    Some(write())
}

#[test]
fn delayed_backlight_probe_respects_sleep_and_reports_persistent_failures() {
    let dir = std::env::temp_dir().join(format!("diamond-backlight-{}",std::process::id()));
    fs::create_dir(&dir).unwrap();
    let max = dir.join("max_brightness");
    let brightness = dir.join("brightness");
    assert!(set_backlight(&dir, Some(80), &|_| true).is_none());
    assert_eq!(set_backlight(&dir, None, &|_| false).unwrap().unwrap_err().kind(), io::ErrorKind::NotFound);
    let attempts = std::cell::Cell::new(0);
    set_backlight(&dir, Some(40), &|_| {
        attempts.set(attempts.get() + 1);
        match attempts.get() {
            1 => fs::write(&max, "1023\n").unwrap(),
            2 => fs::write(&brightness, "358").unwrap(),
            _ => panic!("backlight was ready"),
        }
        false
    }).unwrap().unwrap();
    assert_eq!(attempts.get(), 2);
    assert_eq!(fs::read_to_string(&brightness).unwrap(), "409");
    set_backlight(&dir, None, &|_| panic!()).unwrap().unwrap();
    assert_eq!(fs::read_to_string(&brightness).unwrap(), "0");
    fs::write(&max, "0").unwrap();
    assert!(set_backlight(&dir, Some(40), &|_| panic!()).unwrap().is_err());
    fs::remove_dir_all(dir).unwrap();
}

struct SoundCue {
    cancel: mpsc::SyncSender<()>,
    finished: mpsc::Receiver<()>,
}

impl SoundCue {
    fn play(name: &'static str) -> Self {
        let (cancel, requests) = mpsc::sync_channel(1);
        let (done, finished) = mpsc::channel();
        let deadline = Instant::now() + Duration::from_millis(700);
        thread::spawn(move || {
            // exec may fault in the player from storage during USB handover.
            if matches!(requests.try_recv(), Err(mpsc::TryRecvError::Empty)) {
                if let Ok(mut child) = Command::new("/usb/system/bin/ui-sound")
                    .arg(format!("/usb/system/assets/audio/{name}.pcm"))
                    .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn() {
                    while matches!(child.try_wait(), Ok(None)) {
                        let remaining = deadline.saturating_duration_since(Instant::now());
                        if remaining.is_zero() || !matches!(requests.recv_timeout(remaining.min(Duration::from_millis(20))),
                            Err(mpsc::RecvTimeoutError::Timeout)) {
                            let _ = child.kill();
                            let _ = child.wait();
                            break;
                        }
                    }
                }
            }
            let _ = done.send(());
        });
        Self { cancel, finished }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum SetupStep { Waiting, Language, Clock, Complete }

#[derive(Clone)]
struct Settings {
    volume: u8,
    muted: bool,
    light: bool,
    brightness: u8,
    speaker: bool,
    auto_audio: bool,
    show_hidden: bool,
    clock_configured: bool,
    warm_boot: bool,
    notification_mode: phone_notifications::Mode,
    passcode_lock: bool,
    auto_lock: AutoLock,
    gamepad_protocol: shared_dashboard::GamepadProtocol,
    language: Option<usize>,
}
impl Settings {
    // The bootloader passes a locale only for a tagged choice in the RTC.
    // A dashboard on flash can appear before userdata is mounted, then be
    // replaced by the apps dashboard. Neither should ask a second time.
    fn setup_step(&mut self, retained: Option<usize>, clock_valid: bool, ready: bool) -> SetupStep {
        self.language = self.language.or(retained);
        self.clock_configured |= clock_valid;
        if self.language.is_some() && self.clock_configured { SetupStep::Complete }
        else if !ready { SetupStep::Waiting }
        else if self.language.is_none() { SetupStep::Language }
        else { SetupStep::Clock }
    }

    fn from_fields(fields: &Fields) -> Self {
        let mut settings = Self { volume: 4, muted: false, light: false, brightness: DEFAULT_BRIGHTNESS, speaker: true, auto_audio: true, show_hidden: false, clock_configured: false, warm_boot: true, passcode_lock: true, auto_lock: AutoLock::DEFAULT, notification_mode: phone_notifications::Mode::Alert, gamepad_protocol: Default::default(), language: None };
        for (key, value) in fields {
            match key.as_str() {
                "volume" => settings.volume = value.parse::<u8>().unwrap_or(4).min(6),
                "muted" => settings.muted = value == "1",
                "theme" => settings.light = value == "light",
                "brightness" => settings.brightness = value.parse::<u8>().unwrap_or(DEFAULT_BRIGHTNESS).clamp(5,100),
                "speaker" => settings.speaker = value == "1",
                "show_hidden" => settings.show_hidden = value == "1",
                "auto_audio" => settings.auto_audio = value == "1",
                "clock_configured" => settings.clock_configured = value == "1",
                "warm_boot" => settings.warm_boot = value == "1",
                "passcode_lock" => settings.passcode_lock = value != "0",
                "auto_lock_minutes" => settings.auto_lock = AutoLock::parse(value),
                "notifications" => settings.notification_mode = phone_notifications::Mode::parse(value).unwrap_or_default(),
                "gamepad_protocol" => settings.gamepad_protocol = shared_dashboard::GamepadProtocol::parse(value),
                "language" => settings.language = localization::parse(value),
                _ => {}
            }
        }
        if settings.muted { settings.volume = 0; }
        settings.muted = settings.volume == 0;
        settings
    }
    fn fields(&self) -> Fields {
        let mut fields: Fields = [
            ("volume", self.volume.to_string()), ("muted", (self.muted as u8).to_string()),
            ("theme", if self.light { "light" } else { "dark" }.into()),
            ("brightness", self.brightness.to_string()), ("speaker", (self.speaker as u8).to_string()),
            ("show_hidden", (self.show_hidden as u8).to_string()),
            ("auto_audio", (self.auto_audio as u8).to_string()), ("warm_boot", (self.warm_boot as u8).to_string()),
            ("clock_configured", (self.clock_configured as u8).to_string()),
            ("passcode_lock",(self.passcode_lock as u8).to_string()),
            ("auto_lock_minutes", self.auto_lock.minutes.to_string()),
            ("notifications",self.notification_mode.value().into()),
            ("gamepad_protocol",self.gamepad_protocol.wire().into()),
        ].into_iter().map(|(key, value)| (key.into(), value)).collect();
        if let Some(language) = self.language { fields.insert("language".into(), localization::CODES[language].into()); }
        fields
    }
    fn audio(&self, jack: Option<bool>) -> io::Result<()> {
        let speaker = if self.auto_audio { jack.map(|inserted| !inserted).unwrap_or(self.speaker) } else { self.speaker };
        let status = Command::new(layout::path("/usb/system/bin/mixer", "/usb/system/mixer"))
            .args([self.volume.to_string(), ((!self.muted) as u8).to_string(), (speaker as u8).to_string()])
            .status()?;
        if status.success() { Ok(()) } else { Err(io::Error::other("Audio mixer unavailable")) }
    }
}
#[test]
fn passcode_lock_is_opt_out_and_saved() {
    let mut fields=Fields::new();
    assert!(Settings::from_fields(&fields).passcode_lock);
    fields.insert("passcode_lock".into(),"invalid".into());
    let mut settings=Settings::from_fields(&fields);
    assert!(settings.passcode_lock);
    settings.passcode_lock=false;
    assert!(!Settings::from_fields(&settings.fields()).passcode_lock);
}

#[test]
fn first_setup_uses_confirmed_steps_and_waits_for_userdata() {
    use SetupStep::*;
    let mut s = Settings::from_fields(&Fields::new());
    assert_eq!(s.setup_step(None, false, false), Waiting);
    assert_eq!(s.setup_step(None, false, true), Language);
    s.language = Some(2);
    assert_eq!(s.setup_step(None, false, true), Clock);
    s.clock_configured = true;
    let mut reboot = Settings::from_fields(&s.fields());
    assert_eq!(reboot.setup_step(Some(0), false, true), Complete);
    assert_eq!(reboot.language, Some(2));
    let mut flash = Settings::from_fields(&Fields::new());
    assert_eq!(flash.setup_step(Some(0), true, false), Complete);
    let mut only_language = Settings::from_fields(&Fields::new());
    assert_eq!(only_language.setup_step(Some(4), false, false), Waiting);
    assert_eq!(only_language.setup_step(Some(4), false, true), Clock);
    let mut only_clock = Settings::from_fields(&Fields::new());
    assert_eq!(only_clock.setup_step(None, true, true), Language);
    only_clock.language = Some(0);
    assert_eq!(only_clock.setup_step(None, true, true), Complete);
}

#[test]
fn gamepad_protocol_persists_independently_of_usb_mode() {
    use shared_dashboard::GamepadProtocol;
    let mut settings=Settings::from_fields(&Fields::new());
    assert_eq!(settings.gamepad_protocol,GamepadProtocol::Gip);
    settings.gamepad_protocol=settings.gamepad_protocol.next();
    let fields=settings.fields();
    assert_eq!(fields.get("gamepad_protocol").map(String::as_str),Some("hid"));
    assert_eq!(Settings::from_fields(&fields).gamepad_protocol,GamepadProtocol::Hid);
}

struct SettingsSave {
    changes: preferences::Changes,
    disk: Service<(u64, Fields)>,
}
impl SettingsSave {
    fn submit(&mut self, generation: u64, settings: &Settings) {
        self.changes.record(settings.fields());
        if !self.changes.pending.is_empty() {
            // /run is private to this boot. Stage before Home is shown so a
            // Dashboard relaunch can resume even during card discovery.
            if let Err(e) = preferences::write(Path::new(layout::SETTINGS_PENDING), &self.changes.pending) {
                eprintln!("Diamond: staging settings: {e}");
            }
        }
        self.disk.submit((generation, self.changes.pending.clone()));
    }
}
// Query the current switch state, including a plug inserted before boot.
// Unsupported devices must return None rather than reporting an unplugged jack.
fn jack_inserted() -> Option<bool> {
    for entry in fs::read_dir("/sys/class/input").into_iter().flatten().flatten() {
        let name = entry.file_name();
        if !name.to_string_lossy().starts_with("event") { continue; }
        let caps = fs::read_to_string(entry.path().join("device/capabilities/sw")).unwrap_or_default();
        let mask = caps.split_whitespace().last().and_then(|s| u64::from_str_radix(s,16).ok()).unwrap_or(0);
        if mask & (1 << 2) == 0 { continue; } // SW_HEADPHONE_INSERT
        if let Ok(file) = OpenOptions::new().read(true).custom_flags(0x800).open(Path::new("/dev/input").join(name)) {
            let mut switches = [0u8; 8];
            // EVIOCGSW(8): _IOC(_IOC_READ, 'E', 0x1b, 8).
            if unsafe { ioctl(file.as_raw_fd(), 0x8008_451b, switches.as_mut_ptr()) } >= 0 { return Some(switches[0] & (1 << 2) != 0); }
        }
    }
    for entry in fs::read_dir("/sys/class/extcon").into_iter().flatten().flatten() {
        if let Ok(state) = fs::read_to_string(entry.path().join("state")) {
            for line in state.lines() {
                match line.trim() { "HEADPHONE=1" => return Some(true), "HEADPHONE=0" => return Some(false), _ => {} }
            }
        }
    }
    None
}

#[derive(Clone, Copy)]
enum Icon { Games, Media, Settings = 3, Wifi, Storage, Volume, Headphones, Brightness, Joystick, Clock, Theme, Xbox, Alice, Notifications, Phone, Camera }
fn icon(s: &mut Screen, x: i32, y: i32, size: i32, kind: Icon, color: u32) {
    // New service icons are vector shapes, not indexes beyond the fixed atlas.
    if matches!(kind,Icon::Camera) {
        s.rounded(x+size/12,y+size/4,size*5/6,size*3/5,size/10,color);
        s.rounded(x+size/4,y+size/7,size/3,size/5,size/16,color);
        s.rounded(x+size*3/10,y+size*7/20,size*2/5,size*2/5,size/5,s.surface(0x182c3b));
        s.rounded(x+size*2/5,y+size*9/20,size/5,size/5,size/10,color);
        return;
    }
    if matches!(kind,Icon::Phone) {
        let t=(size/6).max(2);
        for i in 0..size/2 {s.rounded(x+size/5+i/3,y+size/4+i,t,t,t/2,color);}
        s.rounded(x+size/5,y+size/8,size/3,t*2,t/2,color);
        s.rounded(x+size/3,y+size*5/8,size/3,t*2,t/2,color);
        return;
    }
    if matches!(kind,Icon::Alice|Icon::Notifications) {
        let line=(size/16).max(1);
        if matches!(kind,Icon::Alice) {
            s.rounded(x+size/8,y+size/4,size*3/4,size/2,line*2,color);
            s.rect(x+size/8+line,y+size/4+line,size*3/4-line*2,size/2-line*2,s.surface(0x17202e));
            for step in 0..size*3/8 {s.rect(x+size/8+step,y+size/4+step/2,line,line,color);s.rect(x+size*7/8-step-line,y+size/4+step/2,line,line,color);}
        } else {
            s.rounded(x+size/4,y+size/5,size/2,size*3/5,size/5,color);
            s.rect(x+size/5,y+size*7/10,size*3/5,line*2,color);
            s.rounded(x+size*2/5,y+size*4/5,size/5,size/8,size/16,color);
        }
        return;
    }
    // The lower atlas rows contain original 80px antialiased icon masks.
    let sx = kind as usize * 84 + 2;
    let sy = 802;
    if let Some(gpu) = &mut s.gpu {
        gpu.glyph(x,y,size,size,sx,sy,80,80,color,s.width,s.height);
    } else {
        for dy in 0..size {
            for dx in 0..size {
                let alpha = FONT_ATLAS[(sy + dy as usize * 80 / size as usize) * ATLAS_SIDE
                    + sx + dx as usize * 80 / size as usize];
                if alpha != 0 { s.blend_pixel(x+dx,y+dy,color,alpha as f32/255.); }
            }
        }
    }
}
fn blend(a: u32, b: u32, t: f32) -> u32 {
    let channel = |shift: u32| {
        let x = ((a >> shift) & 255) as f32;
        let y = ((b >> shift) & 255) as f32;
        ((x + (y-x)*t).round() as u32) << shift
    };
    channel(16) | channel(8) | channel(0)
}
#[path = "../home_scene.rs"]
mod home_scene;
#[path = "../gamepad_view.rs"]
mod gamepad_view;
fn menu_card(s: &mut Screen, x: i32, y: i32, w: i32, h: i32, focus: f32, kind: Icon, label: &str, value: &str) {
    let accent = match kind {
        Icon::Xbox => 0x69c636, Icon::Games => 0x13c98b, Icon::Media => 0xd54d90, Icon::Settings => 0x7c63ef, Icon::Wifi => 0x078fe5,
        Icon::Storage => 0xe07832, Icon::Volume => 0x326bdc,
        Icon::Headphones => 0x9c4ddc, Icon::Brightness => 0xd68b23,
        Icon::Joystick => 0x0ba77e, Icon::Clock => 0x216ac4, Icon::Theme => 0x887bd9,
        Icon::Alice => 0x60bdd2, Icon::Notifications => 0xe1b565, Icon::Phone => 0x32ac86, Icon::Camera => 0x4fbcc4,
    };
    let lift = (focus*4.) as i32;
    let (x,y,w,h) = (x-lift,y-lift,w+lift*2,h+lift*2);
    let fill = blend(0x141414, 0x303030, focus);
    s.rounded(x+2,y+5,w,h,19,0x080808);
    let border = blend(0x353535,0xe8e8e8,focus);
    s.rounded(x,y,w,h,16,border);
    let inset = if focus > 0.5 {3} else {1};
    s.rounded_gradient(x+inset,y+inset,w-2*inset,h-2*inset,16-inset,
        blend(fill,0x505050,0.30+focus*0.16),fill);
    let size = (h-20).clamp(20,72).min((w/3).max(20));
    let icon_y = y+(h-size)/2;
    icon(s,x+12,icon_y,size,kind,if s.light { blend(accent,0x17243e,0.30) } else { blend(accent,0xffffff,0.22+focus*0.13) });
    let tx = x+24+size;
    let available = (x+w-tx-8).max(6);
    let label = localization::translate(label.trim()).to_uppercase();
    let value = if value.trim().is_empty() { String::new() }
        else { localization::translate(value.trim()).to_uppercase() };
    let title_scale = if text_width(&label,2) <= available {2} else {1};
    let subtitle = !value.is_empty() && value != label;
    let title_y = if subtitle { y+h/2-16 } else { y+(h-7*title_scale)/2 };
    s.text_case(tx,title_y,fit_text(&label,title_scale,available),title_scale,0xffffff);
    if subtitle { s.text_case(tx,y+h/2+6,fit_text(&value,1,available),1,0xe0edff); }
}
fn draw_language_picker(s: &mut Screen, selected: usize) {
    draw_language_picker_pressed(s,selected,None);
}
fn draw_language_picker_pressed(s: &mut Screen, selected: usize, pressed:Option<usize>) {
    let w = s.width as i32;
    let h = s.height as i32;
    s.text(24,88,"CHOOSE LANGUAGE",2,0xffffff);

    // Flag artwork from Flagcdn, in language order: GB ES FR IT PT DE JP KR CN.
    const FLAGS: &[u8; 9 * 48 * 30 * 4] = include_bytes!("../../../assets/ui/language-flags.rgba");
    for (i,name) in localization::NAMES.iter().enumerate() {
        let rect=shared_dashboard::language_rect(w,h,i);
        let(x,y)=(rect.x,rect.y);
        let visual=rect.pressed(pressed==Some(i),3,3);
        s.rounded(visual.x,visual.y,visual.w,visual.h,12,if i==selected {0x438ed8} else {0x273b58});
        let fx=x+12; let fy=y+10;
        let flag = &FLAGS[i*48*30*4..(i+1)*48*30*4];
        for row in 0..30 {
            let mut col = 0;
            while col < 48 {
                let offset = (row*48+col)*4;
                let rgba = &flag[offset..offset+4];
                let mut end = col+1;
                while end < 48 && &flag[(row*48+end)*4..(row*48+end+1)*4] == rgba { end += 1; }
                if rgba[3] != 0 {
                    let rgb = u32::from_be_bytes([0, rgba[0], rgba[1], rgba[2]]);
                    s.rect(fx+col as i32, fy+row as i32, (end-col) as i32, 1, rgb);
                }
                col = end;
            }
        }
        s.text_case(x+12,y+46,name,2,0xffffff);
    }
    s.text(24,h-45,"A SELECT   B BACK",2,0xc9dbef);
}
fn draw_clock_editor(s: &mut Screen, value: &[u64;5], field: usize, first: bool, busy: bool) {
    let (w,h) = (s.width as i32,s.height as i32);
    s.rounded_gradient(16,h/2-91,w-32,182,18,0x344c70,0x202e48);
    s.text(32,h/2-76,if first {"WELCOME / DATE AND TIME"} else {"DATE AND TIME"},3,0xf4f6ff);
    s.text(32,h/2-47,"SET THE CURRENT UTC DATE AND TIME",1,0xaebdd6);
    let labels = [format!("{:04}",value[0]),format!("{:02}",value[1]),format!("{:02}",value[2]),format!("{:02}",value[3]),format!("{:02}",value[4])];
    let width = (w-66)/5;
    for (i,label) in labels.iter().enumerate() {
        let x=28+i as i32*width;
        s.text(x+4,h/2-25,["YEAR","MONTH","DAY","HOUR","MINUTE"][i],1,0xaebdd6);
        s.rounded(x,h/2-12,width-5,40,10,if i==field {0x1787bf} else {0x172238});
        let scale=if width>=85 {3} else {2};
        s.text(x+(width-5-label.len() as i32*6*scale)/2,h/2-12+(40-7*scale)/2,label,scale,0xffffff);
    }
    s.text(32,h/2+49,if busy {"SAVING CLOCK..."} else if first {"D-PAD EDIT   A CONTINUE"} else {"D-PAD EDIT   A SAVE   B CANCEL"},2,0xf4f6ff);
}

fn recalibrate() -> io::Result<()> {
    let devices = fs::read_dir("/sys/bus/platform/drivers/j36-mt6592-input")?;
    for device in devices.flatten() {
        let attr = device.path().join("recenter");
        if attr.exists() { return fs::write(attr, "1"); }
    }
    Err(io::Error::other("Joystick calibration unavailable"))
}
fn volume_overlay(screen: &mut Screen, settings: &Settings, game: bool) -> io::Result<()> {
    let x = screen.width as i32 - 212;
    let y = 12;
    screen.rounded(x,y,200,60,14,0x111e34);
    screen.text(x+12,y+8,if settings.muted { "SILENT" } else { "VOLUME" },2,0xf6f5ff);
    screen.rounded(x+12,y+36,176,12,6,0x39334e);
    if !settings.muted { screen.rounded(x+12,y+36,176*i32::from(settings.volume)/6,12,6,0x8d79ff); }
    if game {
        // Write only the overlay rectangle, leaving the game's other pixels intact.
        for row in y as usize..(y+60) as usize {
            let start = row * screen.stride + x as usize * 4;
            if let Err(error) = screen.file.write_all_at(&screen.pixels[start..start+800],start as u64) {
                eprintln!("Diamond: volume overlay: {error}");
                break;
            }
        }
    }
    Ok(())
}
fn power_pressed() -> Option<bool> {
    match fs::read_to_string("/sys/class/power_supply/usb/power_key_pressed").ok()?.trim() {
        "1" => Some(true),
        "0" => Some(false),
        _ => None,
    }
}
#[derive(Debug, PartialEq, Eq)]
enum PowerAction { Sleep, Wake, Menu, Shutdown }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct AutoLock {
    minutes: u8,
}

impl AutoLock {
    // Store the duration itself so adding a choice doesn't change saved settings.
    const CHOICES: [u8; 5] = [1, 5, 10, 20, 0];
    const DEFAULT: Self = Self { minutes: 5 };

    fn parse(value: &str) -> Self {
        value.parse().ok().filter(|m| Self::CHOICES.contains(m))
            .map(|minutes| Self { minutes }).unwrap_or(Self::DEFAULT)
    }

    fn step(&mut self, forward: bool) {
        let i = Self::CHOICES.iter().position(|&m| m == self.minutes).unwrap();
        let n = Self::CHOICES.len();
        self.minutes = Self::CHOICES[(i + if forward { 1 } else { n - 1 }) % n];
    }

    fn label(self) -> String {
        if self.minutes == 0 { return "NEVER".into(); }
        localization::translate("{} MIN").replace("{}", &self.minutes.to_string())
    }
}

// The J36 keeps polling the PMIC in screen-off standby. Inactivity can
// request that state only. It never synthesizes a power button press.
#[derive(Default)]
struct IdleLock {
    since: Option<Instant>,
}

impl IdleLock {
    fn activity(&mut self, now: Instant) {
        self.since = Some(now);
    }

    fn due(&mut self, now: Instant, enabled: bool, timeout: AutoLock) -> bool {
        if !enabled || timeout.minutes == 0 {
            self.since = None;
            return false;
        }
        let elapsed = now.saturating_duration_since(*self.since.get_or_insert(now));
        if elapsed < Duration::from_secs(u64::from(timeout.minutes) * 60) { return false; }
        self.since = None;
        true
    }
}

#[test]
fn auto_lock_choices_cycle_both_ways_and_survive_a_settings_reload() {
    let mut settings = Settings::from_fields(&Fields::new());
    assert_eq!(settings.auto_lock.minutes, 5);
    for expected in [10, 20, 0, 1, 5] {
        settings.auto_lock.step(true);
        settings = Settings::from_fields(&settings.fields());
        assert_eq!(settings.auto_lock.minutes, expected);
    }
    for expected in [1, 0, 20, 10, 5] {
        settings.auto_lock.step(false);
        assert_eq!(settings.auto_lock.minutes, expected);
    }
    for bad in ["", "-1", "3", "21", "256", "invalid"] {
        assert_eq!(AutoLock::parse(bad), AutoLock::DEFAULT);
    }
}

#[test]
fn dashboard_idle_lock_counts_from_the_last_input() {
    let mut idle = IdleLock::default();
    let start = Instant::now();
    for minutes in [1, 5, 10, 20] {
        let timeout = AutoLock { minutes };
        let delay = Duration::from_secs(u64::from(minutes) * 60);
        let input = start + delay - Duration::from_secs(1);
        assert!(!idle.due(start, true, timeout));
        assert!(!idle.due(input, true, timeout));
        idle.activity(input);
        assert!(!idle.due(start + delay, true, timeout));
        assert!(!idle.due(input + delay - Duration::from_millis(1), true, timeout));
        assert!(idle.due(input + delay, true, timeout));
    }
}

#[test]
fn standby_foreground_and_never_do_not_count_toward_idle_lock() {
    let mut idle = IdleLock::default();
    let start = Instant::now();
    let timeout = AutoLock::DEFAULT;
    for (enabled, choice) in [(false, timeout), (true, AutoLock::parse("0"))] {
        idle.activity(start);
        for hour in 1..=24 {
            assert!(!idle.due(start + Duration::from_secs(hour * 3600), enabled, choice));
        }
        let wake = start + Duration::from_secs(24 * 3600);
        assert!(!idle.due(wake, true, timeout));
        assert!(idle.due(wake + Duration::from_secs(300), true, timeout));
    }
}

struct PowerButton {
    since: Option<Instant>,
    unavailable_since: Option<Instant>,
    consumed: bool,
}

// A wake sample must be newer than both the lock frame and its backlight
// write. Queued samples from a dark screen never count as unlock presses.
fn preview_lit(frame:Option<Instant>,light:Option<Instant>,until:Option<Instant>,at:Instant)->bool {
    matches!((frame,light,until),(Some(f),Some(l),Some(u)) if f<=l && l<=at && at<u)
}

#[test]
fn power_requires_a_lit_lock_preview() {
    let frame=Instant::now();
    let lit=frame+Duration::from_millis(30);
    let end=frame+Duration::from_secs(15);
    assert!(!preview_lit(None,Some(frame),Some(end),frame));
    assert!(!preview_lit(Some(frame),None,Some(end),lit));
    assert!(!preview_lit(Some(frame),Some(lit),Some(end),frame));
    assert!(preview_lit(Some(frame),Some(lit),Some(end),lit));
    assert!(!preview_lit(Some(frame),Some(lit),Some(end),end));
}

impl PowerButton {
    fn new() -> Self {
        // The power-on press may still be held when the first frame appears.
        Self { since: None, unavailable_since: None, consumed: true }
    }

    fn require_release(&mut self) {
        self.since = None;
        self.consumed = true;
    }

    fn sample(&mut self, at: Instant, pressed: Option<bool>, standby: bool, menu_open: bool, enabled: bool) -> Option<PowerAction> {
        let Some(pressed) = pressed else {
            let unavailable = *self.unavailable_since.get_or_insert(at);
            if at.duration_since(unavailable) >= Duration::from_millis(250) { self.require_release(); }
            return None;
        };
        self.unavailable_since = None;
        if !enabled {
            self.since = None;
            self.consumed = pressed;
            return None;
        }
        if !pressed {
            let since = self.since.take();
            let consumed = std::mem::take(&mut self.consumed);
            if consumed || menu_open { return None; }
            return since.map(|start| if at.duration_since(start) >= Duration::from_secs(1) {
                PowerAction::Menu
            } else { PowerAction::Sleep });
        }
        if self.consumed { return None; }
        if standby {
            self.since = None;
            self.consumed = true;
            return Some(PowerAction::Wake);
        }
        let held = at.duration_since(*self.since.get_or_insert(at));
        if !menu_open && held >= Duration::from_secs(1) {
            self.require_release();
            return Some(PowerAction::Menu);
        }
        if menu_open && held >= Duration::from_secs(2) {
            self.require_release();
            return Some(PowerAction::Shutdown);
        }
        None
    }
}

#[cfg(test)]
mod power_button_tests {
    use super::*;

    #[test]
    fn tap_sleeps_and_next_press_wakes() {
        let now = Instant::now();
        let mut button = PowerButton::new();
        assert_eq!(button.sample(now, Some(false), false, false, true), None);
        assert_eq!(button.sample(now, Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_millis(150), Some(false), false, false, true), Some(PowerAction::Sleep));
        assert_eq!(button.sample(now + Duration::from_secs(2), Some(true), true, false, true), Some(PowerAction::Wake));
        assert_eq!(button.sample(now + Duration::from_secs(4), Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(5), Some(false), false, false, true), None);
    }

    #[test]
    fn holding_opens_the_menu_before_release() {
        let now = Instant::now();
        let mut button = PowerButton::new();
        assert_eq!(button.sample(now, Some(false), false, false, true), None);
        assert_eq!(button.sample(now, Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_millis(950), None, false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(1), Some(true), false, false, true), Some(PowerAction::Menu));
        assert_eq!(button.sample(now + Duration::from_secs(3), Some(true), false, true, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(4), Some(false), false, true, true), None);
    }

    #[test]
    fn transition_consumes_held_button() {
        let now = Instant::now();
        let mut button = PowerButton::new();
        assert_eq!(button.sample(now, Some(false), false, false, true), None);
        assert_eq!(button.sample(now, Some(true), false, false, false), None);
        assert_eq!(button.sample(now + Duration::from_secs(2), Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(3), Some(false), false, false, true), None);
    }

    #[test]
    fn power_on_hold_never_sleeps_or_opens_the_menu() {
        let now = Instant::now();
        let mut button = PowerButton::new();
        assert_eq!(button.sample(now, Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(1), Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(3), Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(4), Some(false), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(5), Some(true), false, false, true), None);
        assert_eq!(button.sample(now + Duration::from_millis(5200), Some(false), false, false, true), Some(PowerAction::Sleep));
    }

    #[test]
    fn shutdown_requires_a_fresh_hold_without_failed_samples() {
        let now = Instant::now();
        let mut button = PowerButton::new();
        assert_eq!(button.sample(now, Some(false), false, true, true), None);
        assert_eq!(button.sample(now, Some(true), false, true, true), None);
        assert_eq!(button.sample(now + Duration::from_millis(450), None, false, true, true), None);
        assert_eq!(button.sample(now + Duration::from_millis(750), None, false, true, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(2), Some(true), false, true, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(3), Some(false), false, true, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(4), Some(true), false, true, true), None);
        assert_eq!(button.sample(now + Duration::from_secs(6), Some(true), false, true, true), Some(PowerAction::Shutdown));
        assert_eq!(button.sample(now + Duration::from_secs(7), Some(false), false, true, true), None);
    }
}

#[derive(Clone,Copy,Debug,PartialEq,Eq)]
enum OverlayRevision { Clear, Alert(u64), Update(u64) }

#[derive(Default)]
struct NotificationControl {
    runner:Option<u32>,revision:Option<OverlayRevision>,captured:bool,
    pending:Option<(u32,OverlayRevision,bool,Instant)>,
    acknowledged_at:Option<Instant>,
}
impl NotificationControl {
    fn displayed(&self,revision:OverlayRevision)->bool {
        self.revision==Some(revision) && self.pending.is_none()
    }
    // A progress repaint leaves the same prompt visible while the runner
    // composites it. A new prompt or a stalled runner needs a fresh receipt.
    fn update_visible(&self, revision:OverlayRevision)->bool {
        self.revision==Some(revision)
            && self.pending.is_none_or(|(_,next,_,_)|next==revision)
            && self.acknowledged_at.is_some_and(|at|at.elapsed()<Duration::from_secs(1))
    }
}
struct AppControl {
    notification:NotificationControl,
    channel: UnixStream,
    sequence: u32,
    incoming: Vec<u8>,
    last_progress: Instant,
    ready: bool,
    app_pid: Option<u32>,
    keyboard_request: Option<u8>,
    guest_request: Option<(AppIdentity, Option<String>)>,
    background_request: bool,
    suspended: bool,
    stopped_during_launch: bool,
}
impl AppControl {
    fn new(channel: UnixStream) -> Self {
        Self {
            notification: NotificationControl::default(), channel, sequence: 0,
            incoming: Vec::new(), last_progress: Instant::now(), ready: false, app_pid: None,
            keyboard_request: None, guest_request: None, background_request: false,
            suspended: false, stopped_during_launch: false,
        }
    }

    fn record_progress(&mut self) {
        self.last_progress = Instant::now();
    }

    fn observe(&mut self, response: &[u8]) {
        match response {
            b"L\n" => self.record_progress(),
            b"R\n" if self.ready => { self.ready=false; self.background_request=false; self.record_progress(); }
            b"H\n" => { self.ready=true; self.record_progress(); }
            b"B\n" if self.ready && !self.suspended => self.background_request = true,
            b"KT\n" | b"KP\n" | b"KH\n" => self.keyboard_request=Some(response[1]),
            _ => if let Some(value)=response.strip_prefix(b"G").and_then(|v|v.strip_suffix(b"\n")) {
                if self.guest_request.is_none() {
                    self.guest_request=std::str::from_utf8(value).ok().and_then(collection_guest);
                }
            } else if let Some(value)=response.strip_prefix(b"N").and_then(|v|v.strip_suffix(b"\n")) {
                self.notification.runner=std::str::from_utf8(value).ok().and_then(|v|v.parse::<u32>().ok()).filter(|pid|*pid>1);
            } else if let Some(value)=response.strip_prefix(b"A").and_then(|v|v.strip_suffix(b"\n")) {
                if let Some(sequence)=std::str::from_utf8(value).ok().and_then(|v|u32::from_str_radix(v,16).ok()) {
                    if let Some((pending,revision,captured,_))=self.notification.pending {
                        if sequence==pending {
                            self.notification.revision=Some(revision);
                            self.notification.captured=captured;
                            self.notification.pending=None;
                            self.notification.acknowledged_at=Some(Instant::now());
                        }
                    }
                }
            } else if let Some(value)=response.strip_prefix(b"I").and_then(|v| v.strip_suffix(b"\n")) {
                if let Some(pid)=std::str::from_utf8(value).ok().and_then(|v| v.parse::<u32>().ok()).filter(|pid| *pid>1) {
                    self.app_pid=Some(pid);
                }
            }
        }
    }

    fn poll(&mut self) -> io::Result<()> {
        if self.suspended { return Ok(()); }
        self.channel.set_nonblocking(true)?;
        let result = (|| {
            let mut bytes = [0; 256];
            for _ in 0..16 {
                match self.channel.read(&mut bytes) {
                    Ok(0) => break,
                    Ok(size) => self.incoming.extend_from_slice(&bytes[..size]),
                    Err(error) if error.kind() == io::ErrorKind::WouldBlock => break,
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                    Err(error) => return Err(error),
                }
            }
            while let Some(end) = self.incoming.iter().position(|b| *b == b'\n') {
                let response: Vec<_> = self.incoming.drain(..=end).collect();
                self.observe(&response);
            }
            Ok(())
        })();
        self.channel.set_nonblocking(false)?;
        result
    }

    fn notification(&mut self,screen:&mut Screen,alerts:&mut phone_notifications::Overlay, update:Option<&updates::Updates>)->io::Result<()> {
        let Some(runner)=self.notification.runner else{return Ok(());};
        if self.suspended||screen.gpu.is_some()||screen.retiring.is_some(){return Ok(());}
        let revision=if let Some(update)=update {OverlayRevision::Update(update.revision())}
            else if alerts.visible() {OverlayRevision::Alert(alerts.revision())} else {OverlayRevision::Clear};
        // Only refresh the animated popup. Keep a single transfer in flight.
        if self.notification.displayed(revision) && (!update.is_some_and(updates::Updates::restart_prompt)
            || self.notification.acknowledged_at.is_some_and(|at|at.elapsed()<Duration::from_millis(60))) {
            return Ok(());
        }
        if self.notification.pending.is_some_and(|(_,sent,_,at)|sent==revision && at.elapsed()<Duration::from_millis(400)){return Ok(());}
        let path=format!("/run/j36/notifications-{runner}");
        let nofollow=if cfg!(any(target_arch="arm",target_arch="aarch64")){0x8000}else{0x20000};
        let file=OpenOptions::new().write(true).custom_flags(nofollow|0x800).open(path)?;
        let info=file.metadata()?;
        if !info.is_file()||info.uid()!=0||info.mode()&0o077!=0 {return Err(io::ErrorKind::PermissionDenied.into());}
        if unsafe {flock(file.as_raw_fd(),2|4)}!=0{return Ok(());}
        let capture=update.is_some()||alerts.captures();
        let result:io::Result<()>=(||{
            let (width,height)=(screen.width as i32,screen.height as i32);
            let rect=if let Some(update)=update {
                update.draw(screen);
                update.bounds(width,height)
            } else {
                let rect=alerts.bounds(width,height);
                alerts.draw(screen);
                rect
            };
            let(x,y,w,h)=rect.map(|r|(r.x as u32,r.y as u32,r.w as u32,r.h as u32)).unwrap_or((0,0,0,0));
            self.sequence=self.sequence.wrapping_add(1);
            let bytes=w.checked_mul(h).and_then(|v|v.checked_mul(4)).filter(|v|*v<=16*1024*1024).ok_or(io::ErrorKind::InvalidData)?;
            let header=[0x31414c44u32,1,self.sequence,screen.width as u32,screen.height as u32,x,y,w,h,bytes];
            let mut data=Vec::with_capacity(40+bytes as usize);
            for word in header{data.extend_from_slice(&word.to_le_bytes());}
            for row in y..y+h {
                let start=row as usize*screen.stride+x as usize*4;
                data.extend_from_slice(&screen.pixels[start..start+w as usize*4]);
            }
            file.write_all_at(&data,0)?;file.set_len(data.len() as u64)?;
            self.notification.pending=Some((self.sequence,revision,capture,Instant::now()));
            Ok(())
        })();
        unsafe {flock(file.as_raw_fd(),8);}
        result?;
        let opcode=if capture || revision==OverlayRevision::Clear {'A'}else{'I'};
        self.channel.write_all(format!("{opcode}{:08x}\n",self.sequence).as_bytes())
    }

    fn request(&mut self, pause: bool) -> io::Result<()> {
        self.sequence = self.sequence.wrapping_add(1);
        let command = format!("{}{:08x}\n", if pause { 'P' } else { 'R' }, self.sequence);
        self.channel.write_all(command.as_bytes())?;
        let deadline = Instant::now() + Duration::from_secs(2);
        loop {
            while let Some(end) = self.incoming.iter().position(|b| *b == b'\n') {
                let response: Vec<_> = self.incoming.drain(..=end).collect();
                self.observe(&response);
                if response == command.as_bytes() {
                    self.record_progress();
                    return Ok(());
                }
            }
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() { return Err(io::Error::new(io::ErrorKind::TimedOut, "Application pause handshake")); }
            self.channel.set_read_timeout(Some(remaining))?;
            let mut bytes = [0; 64];
            let size = self.channel.read(&mut bytes)?;
            if size == 0 { return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "Application control closed")); }
            self.incoming.extend_from_slice(&bytes[..size]);
        }
    }
}

impl Drop for AppControl {
    fn drop(&mut self) {
        if let Some(pid)=self.notification.runner {let _=fs::remove_file(format!("/run/j36/notifications-{pid}"));}
    }
}

#[cfg(test)]
#[test]
fn update_needs_its_own_runner_presentation_receipt() {
    let (channel,_peer)=UnixStream::pair().unwrap();
    let mut control=AppControl::new(channel);
    let update=OverlayRevision::Update(7);
    control.notification.revision=Some(OverlayRevision::Alert(7));
    control.notification.pending=Some((9,update,true,Instant::now()));
    control.observe(b"A00000008\n");
    assert!(!control.notification.displayed(update));
    control.observe(b"A00000009\n");
    assert!(control.notification.displayed(update));
    control.notification.pending=Some((10,update,true,Instant::now()));
    assert!(control.notification.update_visible(update));
    control.notification.acknowledged_at=Some(Instant::now()-Duration::from_secs(2));
    assert!(!control.notification.update_visible(update));
    control.notification.pending=Some((10,OverlayRevision::Clear,false,Instant::now()));
    assert!(!control.notification.update_visible(update));
    control.observe(b"A00000009\n");
    assert!(!control.notification.displayed(update));
    control.observe(b"A0000000a\n");
    assert!(control.notification.displayed(OverlayRevision::Clear));
    assert!(!control.notification.captured);
}

#[cfg(test)]
#[test]
fn application_control_matches_acknowledgement_sequence() {
    let (channel, mut peer) = UnixStream::pair().unwrap();
    let worker = thread::spawn(move || {
        let mut command = [0; 10];
        peer.read_exact(&mut command).unwrap();
        assert_eq!(&command, b"P00000001\n");
        peer.write_all(b"R00000000\nP0000").unwrap();
        peer.write_all(b"0001\n").unwrap();
        peer.read_exact(&mut command).unwrap();
        assert_eq!(&command, b"R00000002\n");
        peer.write_all(&command).unwrap();
    });
    let mut control = AppControl::new(channel);
    control.request(true).unwrap();
    control.request(false).unwrap();
    assert!(!control.ready, "a pause ACK is not a rendered frame");
    worker.join().unwrap();
}

#[cfg(test)]
#[test]
fn activity_background_request_requires_a_foreground_frame() {
    let (channel, mut peer) = UnixStream::pair().unwrap();
    let mut control = AppControl::new(channel);
    peer.write_all(b"B\nH\nB").unwrap();
    control.poll().unwrap();
    assert!(control.ready && !control.background_request);
    peer.write_all(b"\nB\n").unwrap();
    control.poll().unwrap();
    assert!(control.background_request);
    control.observe(b"R\n");
    assert!(!control.background_request);
    control.observe(b"H\n");
    control.suspended = true;
    control.observe(b"B\n");
    assert!(!control.background_request);
}

// The managed renderer releases scanout before the entire application group
// is frozen. The dashboard and its system service threads remain runnable.
fn group_stopped(pid: u32) -> bool {
    let Ok(entries) = fs::read_dir("/proc") else { return false; };
    let mut found = false;
    for entry in entries.flatten() {
        if entry.file_name().to_string_lossy().parse::<u32>().is_err() { continue; }
        let Ok(stat) = fs::read_to_string(entry.path().join("stat")) else { continue; };
        let Some((_, tail)) = stat.rsplit_once(") ") else { continue; };
        let mut fields = tail.split_whitespace();
        let state = fields.next();
        if fields.nth(1).and_then(|s| s.parse::<u32>().ok()) != Some(pid) { continue; }
        found = true;
        if !matches!(state, Some("T" | "t" | "Z" | "X")) { return false; }
    }
    found
}

fn publish_keyboard(screen: &mut Screen, editor: &keyboard::Keyboard, control: &mut AppControl) -> io::Result<()> {
    let top = editor.draw_panel(screen, 0) as usize;
    let file = OpenOptions::new().write(true).open("/run/j36/browser-keyboard")?;
    while unsafe { flock(file.as_raw_fd(), 2) } != 0 {
        let error=io::Error::last_os_error();
        if error.kind()!=io::ErrorKind::Interrupted { return Err(error); }
    }
    let result: io::Result<()> = (|| {
        file.write_all_at(&(top as u32).to_le_bytes(), 0)?;
        let row = screen.width * 4;
        if screen.stride == row {
            file.write_all_at(&screen.pixels[top*row..], 4)?;
        } else {
            for y in top..screen.height {
                let offset = y * screen.stride;
                file.write_all_at(&screen.pixels[offset..offset+row], (4+(y-top)*row) as u64)?;
            }
        }
        Ok(())
    })();
    unsafe { flock(file.as_raw_fd(), 8); }
    result?;
    control.channel.write_all(b"K\n")
}

fn signal_game(game: &Option<Child>, control: &mut Option<AppControl>, signal: c_int) -> bool {
    let Some(game) = game else { return true; };
    let group = -(game.id() as c_int);
    let result = (|| -> io::Result<()> {
        if signal == 19 {
            if let Some(control) = control.as_mut() {
                if control.suspended { return Ok(()); }
                control.poll()?;
                if !control.ready {
                    // Snapshot and codec preparation can precede the runner's
                    // control loop. Stop the whole foreground group at this point.
                    if unsafe { kill(group,19) }!=0 { return Err(io::Error::last_os_error()); }
                    let until=Instant::now()+Duration::from_millis(350);
                    while !group_stopped(game.id()) && Instant::now()<until { thread::sleep(Duration::from_millis(3)); }
                    let idle=OpenOptions::new().read(true).open("/dev/fb0").is_ok_and(|f| unsafe { flock(f.as_raw_fd(),2|4)==0 });
                    if idle && group_stopped(game.id()) {
                        control.stopped_during_launch=true;
                        control.suspended=true;
                        return Ok(());
                    }
                    unsafe { kill(group,18); }
                }
                control.request(true)?;
                control.suspended = true;
                return Ok(());
            }
            if unsafe { kill(group, 19) } != 0 { return Err(io::Error::last_os_error()); }
            let deadline = Instant::now() + Duration::from_millis(350);
            while !group_stopped(game.id()) {
                if Instant::now() >= deadline { return Err(io::Error::other("Application group did not suspend")); }
                thread::sleep(Duration::from_millis(5));
            }
            if let Some(control) = control.as_mut() { control.suspended = true; }
        } else if signal == 18 {
            if let Some(control) = control.as_mut() {
                if control.stopped_during_launch {
                    if unsafe { kill(group,18) }!=0 { return Err(io::Error::last_os_error()); }
                    control.stopped_during_launch=false;
                } else if control.suspended { control.request(false)?; }
                control.suspended = false;
                control.last_progress = Instant::now();
            } else if unsafe { kill(group, 18) } != 0 { return Err(io::Error::last_os_error()); }
        } else if unsafe { kill(group, signal) } != 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    })();
    if let Err(error) = result {
        eprintln!("Diamond: application lifecycle: {error}");
        if signal==19 {
            // A delayed pause ACK can arrive after the menu key. Restore the
            // foreground owner and leave the app available on the next press.
            if let Some(control)=control.as_mut() {
                if !control.stopped_during_launch {
                    control.sequence=control.sequence.wrapping_add(1);
                    let _=writeln!(control.channel,"R{:08x}",control.sequence);
                }
            }
            unsafe { kill(group,18); }
        }
        return false;
    }
    true
}

fn request_app_exit(child: &Child) -> Instant {
    // For detached/background groups the caller still needs immediate termination.
    unsafe { kill(-(child.id() as c_int), 9); }
    Instant::now()
}
fn request_foreground_exit(child: &Child, control: &mut Option<AppControl>) -> Instant {
    let group=-(child.id() as c_int);
    if let Some(control)=control {
        // A launch may have been stopped as a group. Let its supervisor reap Xvfb
        // and the app and release input/scanout before the next run.
        unsafe { kill(group,18); }
        if control.channel.write_all(b"Q\n").is_ok() {return Instant::now()+Duration::from_secs(4);}
    }
    unsafe {kill(group,15);kill(group,18);}
    Instant::now()+Duration::from_secs(3)
}

// Native games own their display directly. Stop drawing the loading screen as
// soon as a game opens scanout, including a game using DRM instead of fbdev.
fn watch_native_display() -> Option<File> {
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::FromRawFd;
        extern "C" {
            fn inotify_init1(flags: c_int) -> c_int;
            fn inotify_add_watch(fd: c_int, path: *const std::ffi::c_char, mask: u32) -> c_int;
        }
        let fd = unsafe { inotify_init1(0x800 | 0x80000) }; // NONBLOCK | CLOEXEC
        if fd < 0 { return None; }
        let watch = unsafe { File::from_raw_fd(fd) };
        let mut active = false;
        for path in [b"/dev/fb0\0".as_slice(), b"/dev/dri/card0\0"] {
            active |= unsafe { inotify_add_watch(fd,path.as_ptr().cast(),0x20) } >= 0; // IN_OPEN
        }
        active.then_some(watch)
    }
    #[cfg(not(target_os = "linux"))]
    None
}

type AppIdentity = (PathBuf, Vec<PathBuf>);

fn sd_apps_ready() -> bool {
    !Path::new("/usb/diamond-apps.marker").is_file() ||
        (Path::new(layout::SD_READY).is_file() && !Path::new("/storage-cancel").exists()
         && !Path::new(layout::SD_INITIALIZE).exists() && !Path::new(layout::SD_ERASE_PERCENT).exists())
}

fn requires_sd((path, args): &AppIdentity) -> bool {
    if path != Path::new(layout::app_runner()) {
        return path.starts_with(layout::SD_ROOT) || path.starts_with("/share");
    }
    match args.first().and_then(|arg| arg.to_str()) {
        Some("virtua" | "android" | "box86" | "debug-app" | "library-game" | "neogeo" | "camera") => true,
        Some("media") => args.get(1).is_some_and(|p| p.starts_with("/share") || p.starts_with(layout::SD_ROOT)),
        _ => false,
    }
}

#[test]
fn sd_gate_covers_launcher_guests_and_direct_installs() {
    assert!(requires_sd(&collection_identity()));
    assert!(requires_sd(&managed_app("Test").unwrap()));
    for name in ["android", "box86", "camera", "neogeo", "library-game"] {
        assert!(requires_sd(&(layout::app_runner().into(), vec![name.into()])));
    }
    assert!(!requires_sd(&(layout::app_runner().into(), vec!["xbox".into()])));
    assert!(!requires_sd(&(layout::app_runner().into(), vec!["media".into(), "/storage/Device/test".into()])));
}

fn collection_guest(request: &str) -> Option<(AppIdentity, Option<String>)> {
    let (item, title) = match request.split_once('\t') {
        None => (request, None),
        Some((item, name)) if !name.trim().is_empty() && name.chars().count() <= 80 &&
            !name.chars().any(char::is_control) => (item, Some(name.to_owned())),
        _ => return None,
    };
    let runtime = diamond_j36::virtua::guest_runtime(item)?;
    if let Some(id) = item.strip_prefix("/volumes/Virtua/") {
        return Some((managed_app(id)?, title));
    }
    Some(((PathBuf::from(layout::app_runner()), vec![PathBuf::from(runtime), PathBuf::from(item)]), title))
}

fn collection_identity() -> AppIdentity {
    (PathBuf::from(layout::app_runner()), vec![PathBuf::from("virtua")])
}

fn managed_app(id: &str) -> Option<AppIdentity> {
    game_install::valid_app_id(id).then(|| (PathBuf::from(layout::app_runner()),
        vec![PathBuf::from("debug-app"), PathBuf::from(id)]))
}
fn game_launch(path: PathBuf) -> io::Result<AppIdentity> {
    match library::game_launch(&path)? {
        library::GameLaunch::Managed(id) => managed_app(id).ok_or_else(|| io::ErrorKind::InvalidData.into()),
        library::GameLaunch::Dynamic => Ok((PathBuf::from(layout::app_runner()),vec![PathBuf::from("library-game"),path])),
        library::GameLaunch::Static => Ok((path,Vec::new())),
    }
}
fn camera_identity(identity:&AppIdentity)->bool {
    identity.0==Path::new(layout::app_runner()) && identity.1.first().is_some_and(|arg|arg==Path::new("camera"))
}
fn image_browsable() -> bool { library::image_available() }
fn debug_app_id(identity: &AppIdentity) -> Option<&str> {
    if identity.0==Path::new(layout::app_runner()) && identity.1.first().is_some_and(|p| p==Path::new("debug-app")) {
        identity.1.get(1)?.to_str()
    } else { None }
}
const BACKGROUND_LIMIT: usize = 3;
fn usb_label(mode:&str)->&'static str {
    shared_dashboard::usb_label(mode)
}
#[derive(Clone, Copy, PartialEq)]
enum ResetScope { Settings, Device, Pairings }

struct RestoreMenu {
    scope: ResetScope,
    step: u8,
    confirm: bool,
}
impl RestoreMenu {
    fn new() -> Self { Self { scope: ResetScope::Settings, step: 0, confirm: false } }
    fn draw(&self, screen: &mut Screen) {
        let w=(screen.width as i32-24).min(560);
        let x=(screen.width as i32-w)/2;
        let y=(screen.height as i32-202)/2;
        screen.rounded_gradient(x,y,w,202,16,0x33383c,0x171a1c);
        let device=self.scope==ResetScope::Device;
        let pairings=self.scope==ResetScope::Pairings;
        let title=if pairings && self.step>0 {"REVOKE ALL DEBUG PAIRINGS?"} else {match self.step { 0=>"RESTORE", 1=>"CONFIRM RESTORE", _=>"FINAL CONFIRMATION" }};
        screen.text(x+20,y+16,title,2,0xffffff);
        let lines=if pairings {
            ["Revoke all USB Debug pairings.", "Every computer will need approval again."]
        } else if device {
            ["Erase settings, pairings, Wi-Fi, profiles", "and internal Files. VIRTUA games and media stay."]
        } else { ["Reset dashboard preferences to defaults.", "Keep networks, pairings, profiles and files."] };
        for (i,line) in lines.iter().enumerate() { screen.text_case(x+20,y+55+20*i as i32,line,1,0xe4e8e6); }
        let choices: &[&str]=if self.step==0 { &["SETTINGS","DEVICE","USB DEBUG"] }
            else if pairings { &["CANCEL","REVOKE ALL"] }
            else if self.step==1 { &["CANCEL","CONTINUE"] }
            else if device { &["CANCEL","RESET AND RESTART"] } else { &["CANCEL","RESET SETTINGS"] };
        let selected=if self.step==0 {self.scope as usize} else {usize::from(self.confirm)};
        let stride=(w-32)/choices.len() as i32;
        for (i,label) in choices.iter().enumerate() {
            let left=x+16+stride*i as i32;
            if i==selected {screen.rounded(left,y+112,stride-4,44,8,0x465750);}
            let scale=if text_width(label,2)<=stride-20{2}else{1};
            screen.text(left+9,y+126,label,scale,0xffffff);
        }
        screen.text(x+20,y+172,"A SELECT   B BACK",1,0xe4e8e6);
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum AttachmentDialog { Usb, Update, Sd }

#[derive(Default)]
struct StorageStatus {
    mode: &'static str,
    switching: bool,
    ready: bool,
    local: bool,
    notice: String,
    usb: String,
    announce_connection: bool,
    attachment: String,
    update: String,
    sd: String,
    erase_percent: Option<u32>,
}

impl StorageStatus {
    fn usb_event(&self) -> &'static str {
        match self.usb.trim() {
            "USB HUB CONNECTED" => "USB HUB CONNECTED",
            "DISPLAYLINK ACTIVE" => "DISPLAYLINK ACTIVE",
            "UNSUPPORTED DISPLAYLINK" => "UNSUPPORTED DISPLAYLINK",
            "CONNECT MONITOR" => "CONNECT MONITOR",
            "NO DISPLAY MODE" => "NO DISPLAY MODE",
            "DISPLAYLINK UNAVAILABLE" => "DISPLAYLINK UNAVAILABLE",
            "USB CONNECTED" | "USB STORAGE READY" | "USB STORAGE UNAVAILABLE" => "USB CONNECTED",
            "USB DISCONNECTED" => "USB DISCONNECTED",
            "CHECK USB ADAPTER" => "CHECK USB ADAPTER",
            "VIRTUA EXPORT FAILED" => "VIRTUA EXPORT FAILED",
            _ => "",
        }
    }

    fn read_mode(value: &str, fallback: &'static str) -> &'static str {
        match value {
            "pc" => "pc", "gip" => "gip", "hid" => "hid", "charge" => "charge",
            "standard" => "standard", _ => fallback,
        }
    }

    fn read(previous_mode: &'static str, connections: &mut diamond_j36::usb::ConnectionNotices) -> Self {
        let read = |path| fs::read_to_string(path).unwrap_or_default();
        let mode = Self::read_mode(read("/storage-mode").trim(), previous_mode);
        let switching = Path::new("/storage-cancel").exists();
        let ready = !switching && Path::new("/storage-done").exists();
        let notice = if !switching && !ready && Path::new("/storage-error").exists() {
            if mode == "pc" { "VIRTUA EXPORT FAILED" } else { "LOCAL STORAGE UNAVAILABLE" }.into()
        } else { read("/storage-notice") };
        let usb = if switching { String::new() } else {
            read(if mode == "pc" { diamond_j36::USB_PC_STATUS } else { diamond_j36::USB_HOST_STATUS })
        };
        let mut attachment = read(layout::USB_ATTACHMENT);
        let announce_connection = connections.announce(mode == "pc", &attachment, usb.trim(),
            || read(diamond_j36::usb::HOST_ID).trim() == "0");
        if !attachment.is_empty() && attachment == read(layout::USB_SEEN) { attachment.clear(); }
        Self {
            mode, switching, ready, local: ready && Path::new("/storage-local").exists(), notice, usb, announce_connection,
            attachment, update: read(layout::UPDATE_OFFER), sd: read(layout::SD_OFFER),
            erase_percent: read(layout::SD_ERASE_PERCENT).trim().parse().ok().filter(|&n| n <= 100),
        }
    }

    fn monitor(&self) -> mpsc::Receiver<Self> {
        let (tx, rx) = mpsc::sync_channel(1);
        let mut mode = self.mode;
        let mut connections = diamond_j36::usb::ConnectionNotices::default();
        thread::spawn(move || loop {
            let snapshot = Self::read(mode, &mut connections);
            mode = snapshot.mode;
            if tx.send(snapshot).is_err() { break; }
            thread::sleep(Duration::from_millis(100));
        });
        rx
    }
}

#[test]
fn dashboard_warm_relaunch_preserves_each_reported_usb_mode() {
    for expected in ["standard", "pc", "charge", "hid", "gip"] {
        assert_eq!(StorageStatus::read_mode(expected, "standard"), expected);
    }
    assert_eq!(StorageStatus::read_mode("", "gip"), "gip");
}

#[derive(Default)]
struct AttachmentQueue(std::collections::VecDeque<(AttachmentDialog,String)>);

impl AttachmentQueue {
    fn observe(&mut self, kind: AttachmentDialog, value: &str, seen: &str) {
        self.0.retain(|(k, old)| *k != kind || (!value.is_empty() && value != seen && old == value));
        if !value.is_empty() && value != seen && !self.0.iter().any(|(k,_)| *k == kind) {
            self.0.push_back((kind, value.to_owned()));
        }
    }
}

#[test]
fn attachment_dialogs_wait_for_dismissal_and_discard_removed_media() {
    use AttachmentDialog::*;
    let mut q = AttachmentQueue::default();
    q.observe(Sd,"card","");
    q.observe(Usb,"cable","");
    q.observe(Update,"bundle","");
    q.observe(Usb,"cable","");
    assert_eq!(q.0.front().unwrap().0,Sd);
    q.observe(Sd,"card","card");
    assert_eq!(q.0.front().unwrap().0,Usb);
    q.observe(Update,"","");
    q.observe(Usb,"","");
    assert!(q.0.is_empty());
}

struct UsbPrompt {
    token:String, selected:usize, snapshot:Vec<u8>, suspended:Option<u32>,
}
impl UsbPrompt {
    fn draw(&self, screen:&mut Screen) {
        screen.pixels.copy_from_slice(&self.snapshot);
        let hint=if shared_dashboard::USB_MODES[self.selected]==shared_dashboard::UsbMode::Gamepad
            && !Path::new("/usb/system/bin/gamepad-usb").is_file() {"GAMEPAD REQUIRES APP CARD"}
            else {"A SELECT   B CLOSE"};
        shared_dashboard::usb_mode_prompt(screen,self.selected,hint);
    }
    fn restore(self,screen:&mut Screen,child:&Option<Child>,control:&mut Option<AppControl>,resume:bool) {
        screen.pixels.copy_from_slice(&self.snapshot);
        let _=screen.present();
        if resume && self.suspended.is_some() && self.suspended==child.as_ref().map(Child::id) { signal_game(child,control,18); }
    }
}
struct BackgroundApp {
    // The game grid is owned by the dashboard and has no child process.
    library: Option<Box<FileBrowser>>,
    label: std::cell::OnceCell<String>,
    snapshot: Option<diamond_j36::hyper64::Frame>,
    output: Option<debug_bridge::Output>,
    identity: AppIdentity,
    child: Option<Child>,
    control: Option<AppControl>,
}
impl BackgroundApp {
    fn running(&mut self) -> bool {
        self.library.is_some() || self.child.as_mut().is_some_and(|child| matches!(child.try_wait(), Ok(None)))
    }

    fn park_library(games: &mut FileBrowser, preview: &AppPreview) -> Self {
        let library = std::mem::replace(games, FileBrowser::at(library::GAMES));
        Self {
            identity: (library.root.clone(), Vec::new()),
            library: Some(Box::new(library)),
            snapshot: Some(diamond_j36::hyper64::Frame::park(preview.snapshot.clone(), false)),
            label: Default::default(), child: None, control: None, output: None,
        }
    }
}

// All entry points (Virtua, standalone Home tile and Recent Apps) take the
// same card back. Dropping a parked card also drops its directory and cursor.
fn take_library(background: &mut Vec<BackgroundApp>, games: &mut FileBrowser) -> Option<(usize, BackgroundApp)> {
    let index = background.iter().position(|app| app.library.is_some())?;
    let mut app = background.remove(index);
    *games = *app.library.take()?;
    Some((index, app))
}

#[derive(Debug, PartialEq, Eq)]
enum DashboardShortcut { Settings, Recent(usize), PreviewLibrary }

fn dashboard_shortcut(key: u16, home: bool, parked: usize) -> Option<DashboardShortcut> {
    match key {
        0x13c | 88 if !home => Some(DashboardShortcut::PreviewLibrary),
        0x13c | 88 if parked > 0 => Some(DashboardShortcut::Recent(parked - 1)),
        0x13c | 88 | 0x134 => Some(DashboardShortcut::Settings),
        _ => None,
    }
}

fn park_task(background: &mut Vec<BackgroundApp>, app: BackgroundApp) {
    // One task per launch identity. A failed guest must never leave a
    // second launcher in Recents when the original task resumes.
    background.retain(|old|old.identity != app.identity);
    background.push(app);
}

fn accepts_guest(launcher:&AppIdentity, guest:&AppIdentity)->bool {
    launcher.0==Path::new(layout::app_runner()) && launcher.1.len()==1 &&
        match launcher.1[0].to_str() {
            Some("virtua")=>true,
            Some("android"|"box86")=>guest.0==launcher.0 && guest.1.len()==2 &&
                guest.1.first()==launcher.1.first(),
            _=>false,
        }
}

fn parked_index(background: &[BackgroundApp], identity: &AppIdentity) -> Option<usize> {
    background.iter().position(|app| &app.identity == identity)
}
fn app_label((path,args): &AppIdentity) -> String {
        if path == Path::new(library::GAMES) { return localization::translate("GAME LIBRARY").to_owned(); }
        match args.first().and_then(|arg| arg.to_str()) {
            Some("xbox") => "Xbox".to_owned(),
            Some("android") if args.get(1).is_some_and(|v| v == Path::new("com.aurora.store")) => "Aurora Store".to_owned(),
            Some("android") if args.get(1).is_some_and(|v| v == Path::new("org.fdroid.fdroid")) => "F-Droid".to_owned(),
            Some("android" | "box86" | "virtua") if args.len()==2 =>
                args[1].file_name().unwrap_or_default().to_string_lossy().into_owned(),
            Some("android") => "Android".to_owned(),
            Some("box86") => "Windows".to_owned(),
            Some("virtua") => "Virtua".to_owned(),
            Some("neogeo") => args.get(1).map(|id|id.to_string_lossy().into_owned()).unwrap_or_else(||"NeoGeo".to_owned()),
            Some("books") => "Books".to_owned(),
            Some("debug-app") => args.get(1).map(|id| {
                id.to_str().filter(|s| game_install::valid_app_id(s))
                    .and_then(|s| game_install::installed_title(&Path::new(game_install::APPS).join(s)))
                    .unwrap_or_else(|| id.to_string_lossy().into_owned())
            }).unwrap_or_default(),
            Some("library-game") => args.get(1).and_then(|p|p.file_name()).map(|s|s.to_string_lossy().into_owned()).unwrap_or_default(),
            Some("browser") => "Firefox".to_owned(),
            Some("media") => args.get(1).and_then(|path| path.file_name()).map(|name| name.to_string_lossy().into_owned()).unwrap_or_else(|| localization::translate("MEDIA").to_owned()),
            _ => path.file_stem().map(|name| name.to_string_lossy().into_owned()).unwrap_or_else(|| localization::translate("GAMES").to_owned()),
        }
}
fn exit_code(status: std::process::ExitStatus) -> i32 {
    use std::os::unix::process::ExitStatusExt;
    status.code().unwrap_or_else(|| 128 + status.signal().unwrap_or(0))
}

impl Drop for BackgroundApp {
    fn drop(&mut self) {
        if let Some(mut child) = self.child.take() {
            if let Ok(Some(status)) = child.try_wait() {
                if let Some(out) = &self.output { out.exited(exit_code(status)); }
                return;
            }
            request_app_exit(&child);
            let output = self.output.take();
            thread::spawn(move || {
                if let (Ok(status), Some(out)) = (child.wait(), output) { out.exited(exit_code(status)); }
            });
        }
    }
}

fn power_overlay(screen: &mut Screen, selected: usize, game: bool) -> io::Result<()> {
    shared_dashboard::power(screen,selected);
    let panel=shared_dashboard::power_layout(screen.width as i32,screen.height as i32).panel;
    let(x,y)=(panel.x,panel.y);
    if game {
        for row in y as usize..(y+212) as usize {
            let start = row*screen.stride+x as usize*4;
            if let Err(error) = screen.file.write_all_at(&screen.pixels[start..start+296*4],start as u64) {
                eprintln!("Diamond: power overlay: {error}");
                break;
            }
        }
    }
    Ok(())
}

fn device_info() -> Vec<(String, String)> {
    fn read(path: &str) -> String {
        fs::read_to_string(path).ok().map(|v| v.trim_matches(|c: char| c.is_whitespace() || c == '\0').to_owned())
            .filter(|v| !v.is_empty()).unwrap_or_else(|| "Unavailable".into())
    }
    fn field(text: &str, name: &str) -> Option<String> {
        text.lines().filter_map(|line| line.split_once(':')).find(|(key,_)| key.trim() == name)
            .map(|(_,value)| value.trim().to_owned())
    }
    fn count_cpus(text: &str) -> Option<usize> {
        let mut count = 0usize;
        for entry in text.split(',') {
            let (first,last) = entry.split_once('-').unwrap_or((entry,entry));
            let (first,last) = (first.parse::<usize>().ok()?, last.parse::<usize>().ok()?);
            count = count.checked_add(last.checked_sub(first)?.checked_add(1)?)?;
        }
        Some(count)
    }
    let cpu = read("/proc/cpuinfo");
    let model = field(&cpu,"model name").or_else(|| field(&cpu,"Hardware"))
        .or_else(|| field(&cpu,"Processor")).unwrap_or_else(|| "Unavailable".into());
    let online = count_cpus(&read("/sys/devices/system/cpu/online"));
    let possible = count_cpus(&read("/sys/devices/system/cpu/possible"));
    let cores = format!("{} {} / {} {}", online.map_or("?".into(), |v| v.to_string()), localization::translate("ONLINE"), possible.map_or("?".into(), |v| v.to_string()), localization::translate("DETECTED"));
    let mem = read("/proc/meminfo");
    let memory = |name| field(&mem,name).and_then(|v| v.split_whitespace().next()?.parse::<u64>().ok())
        .map_or("Unavailable".into(), |kb| format!("{} MiB",kb/1024));
    let mut rows = vec![
        ("Device".into(),read("/proc/device-tree/model")),
        ("Linux kernel".into(),read("/proc/sys/kernel/osrelease")),
        ("Processor".into(),model),
        ("CPU cores".into(),cores),
    ];
    rows.extend(diamond_j36::ram64::Memory::read().rows());
    rows.extend([
        ("Available memory".into(),memory("MemAvailable")),
        ("Swap capacity".into(),memory("SwapTotal")),
        ("Free swap".into(),memory("SwapFree")),
    ]);
    let version = |path| fs::read_to_string(path).ok().map(|v| v.trim().to_owned());
    let boot = version("/firmware-version");
    let system = version("/usb/system/firmware-version");
    rows.push(("Firmware".into(), format!("Diamond Virtua {}", boot.as_deref().unwrap_or("(earlier build)"))));
    if boot != system {
        rows.push(("System card".into(), system.unwrap_or_else(|| if Path::new("/usb/system").is_dir() {
            "Earlier build".into()
        } else { "Offline".into() })));
    }
    if let Ok(seconds) = fs::read_to_string("/first-dashboard-frame") {
        rows.push(("Kernel to dashboard".into(), format!("{} s",seconds.trim())));
    }
    if let Ok(error) = fs::read_to_string(layout::PREFS_ERROR) {
        rows.push(("Settings storage".into(), error.trim().to_owned()));
    }
    if let Ok(mode) = fs::read_to_string("/storage-mode") {
        rows.push(("USB mode".into(), match mode.trim() { "pc" => "PC / OTG device", "hid" | "gip" => "Gamepad", _ => "Standard / OTG host" }.into()));
        if let Ok(source) = fs::read_to_string("/sys/class/power_supply/usb/source_kind") {
            rows.push(("Power source".into(),source.trim().to_owned()));
        }
        let udc = diamond_j36::usb::otg_udc().ok();
        if mode.trim() == "pc" && udc.is_none() {
            let controller = match diamond_j36::usb::controller_child() {
                Ok(path) if path.join("driver").exists() => "MUSB driver bound, no UDC".into(),
                Ok(_) => "MUSB child has no driver".into(),
                Err(error) => error.to_string(),
            };
            rows.push(("USB controller".into(), controller));
        }
        let state = if mode.trim() == "standard" {
            let mut devices = None;
            if let Ok(entries) = fs::read_dir("/sys/bus/usb/devices") {
                for path in entries.flatten().map(|e| e.path()) {
                    if path.join("idVendor").is_file() && path.canonicalize().is_ok_and(|p| diamond_j36::usb::is_otg_controller_path(&p)) {
                        let count = devices.get_or_insert(0);
                        if !path.file_name().unwrap_or_default().to_string_lossy().starts_with("usb") { *count += 1; }
                    }
                }
            }
            devices.map_or_else(|| "Host controller offline".into(), |n| format!("Host / {n} devices"))
        } else { udc.map_or_else(|| "Unavailable".into(), |path| {
            let field = |name| fs::read_to_string(path.join(name)).unwrap_or_default().trim().to_owned();
            format!("{} / {}",field("state"),field("current_speed"))
        }) };
        rows.push(("USB link".into(),state));
        let debug = if !Path::new(layout::DEBUG_SELECTED).exists() { "Off" }
            else if Path::new(layout::DEBUG_RUNNING).exists() { "Service ready" } else { "Offline" };
        rows.push(("USB debug bridge".into(), debug.into()));
        rows.push(("VIRTUA".into(), if Path::new("/storage-exported").exists() { "Exported" } else if Path::new("/storage-ejected").exists() { "Ejected by computer" } else if Path::new("/storage-local").exists() { "Local" } else { "Offline" }.into()));
        if let Ok(error) = fs::read_to_string("/usb-host-error") { rows.push(("Host error".into(),error)); }
        if let Ok(error) = fs::read_to_string("/storage-error") { rows.push(("USB error".into(),error)); }
    }
    let mut thermal = Vec::new();
    if let Ok(zones) = fs::read_dir("/sys/class/thermal") {
        for zone in zones.flatten().filter(|z| z.file_name().to_string_lossy().starts_with("thermal_zone")) {
            let name = fs::read_to_string(zone.path().join("type")).unwrap_or_else(|_| zone.file_name().to_string_lossy().into_owned());
            let value = fs::read_to_string(zone.path().join("temp")).ok().and_then(|v| v.trim().parse::<i64>().ok())
                .map_or("Unavailable".into(), |v| format!("{:.1} C",v as f64/1000.));
            thermal.push((name.trim().to_owned(),value));
        }
    }
    thermal.sort();
    if thermal.is_empty() { rows.push(("Thermals".into(),"No sensors reported".into())); }
    rows.extend(thermal);
    rows
}

#[derive(Clone, Copy)]
enum NoticeAction { Dismiss, Save, Clock, Storage }

struct FileOperation {
    result: mpsc::Receiver<io::Result<storage::Transfer>>,
    progress: Option<Arc<storage::CopyProgress>>,
    started: Instant,
}

struct Notification {
    message: String,
    action: NoticeAction,
    started: Option<Instant>,
    copy_complete: bool,
}

#[derive(Default)]
struct Notifications {
    previous: String,
    previous_storage: String,
    sd_erase_percent: Option<u32>,
    previous_usb: &'static str,
    pending: std::collections::VecDeque<(String, NoticeAction)>,
    active: Option<Notification>,
    operation: Option<FileOperation>,
    archives: archive_ui::ArchiveUi,
}
impl Notifications {
    fn file_busy(&self) -> bool { self.operation.is_some() || self.archives.active() }
    fn enqueue(&mut self, message: &str) {
        if message.is_empty() { return; }
        let action = if message.contains("SETTINGS") && !message.contains("STORAGE") && (message.contains("RETRY") || message == "SETTINGS SAVE PENDING" || message.contains(':')) { NoticeAction::Save }
            else if message.starts_with("CLOCK:") || message == "CLOCK ERROR / RETRY" { NoticeAction::Clock }
            else if message.contains("STORAGE") { NoticeAction::Storage }
            else { NoticeAction::Dismiss };
        if self.active.as_ref().is_some_and(|n| n.message == message) || self.pending.iter().any(|(pending, _)| pending == message) { return; }
        if self.pending.len() >= 6 { self.pending.pop_front(); }
        self.pending.push_back((message.into(), action));
    }
    fn update(&mut self, notice: &str, storage: &str) {
        if self.previous != notice { self.previous = notice.into(); self.enqueue(notice); }
        if self.previous_storage != storage {
            if !storage.is_empty() {
                self.previous_storage = storage.into();
                self.enqueue(storage);
                let _ = fs::write("/storage-notice-seen", storage);
            }
        }
        if self.active.as_ref().is_some_and(|n| n.started.is_some_and(|start| start.elapsed() >= Duration::from_secs(6))) { self.active = None; }
        if self.active.is_none() {
            self.active = self.pending.pop_front().map(|(message, action)| Notification { message, action, started: None, copy_complete: false });
        }
    }
    fn update_usb(&mut self, snapshot: &StorageStatus) {
        let message = snapshot.usb_event();
        // A rapid PC replug can change the attachment ID without an
        // intervening disconnected snapshot. Host events use status edges.
        let new_pc = snapshot.mode == "pc" && snapshot.announce_connection;
        if message == self.previous_usb && !new_pc { return; }
        let old = self.previous_usb;
        self.previous_usb = message;
        self.pending.retain(|(pending, _)| pending != old);
        if self.active.as_ref().is_some_and(|active| active.message == old) { self.active = None; }
        if message != "USB CONNECTED" || snapshot.announce_connection {
            self.enqueue(message);
        }
    }
    fn start_file_operation(&mut self, progress: Option<Arc<storage::CopyProgress>>,
        run: impl FnOnce() -> io::Result<storage::Transfer> + Send + 'static) {
        let (tx, rx) = mpsc::sync_channel(1);
        thread::spawn(move || { let _ = tx.send(run()); });
        self.operation = Some(FileOperation { result: rx, progress, started: Instant::now() });
    }
    fn poll_file_operation(&mut self) -> bool {
        let Some(op) = &self.operation else { return false; };
        let result = match op.result.try_recv() {
            Ok(result) => result,
            Err(mpsc::TryRecvError::Empty) => return false,
            Err(mpsc::TryRecvError::Disconnected) => Err(io::Error::other("Storage worker exited")),
        };
        let copy_complete = op.progress.is_some() && matches!(result, Ok(storage::Transfer::Complete));
        let message = match result {
            Ok(storage::Transfer::Complete) => "FILE OPERATION COMPLETE",
            Ok(storage::Transfer::SourceCleanupFailed(error)) => {
                eprintln!("Diamond: cut source cleanup: {error}");
                "COPIED / CUT INCOMPLETE"
            }
            Err(error) => {
                eprintln!("Diamond: file operation: {error}");
                match error.kind() {
                    io::ErrorKind::AlreadyExists => "DESTINATION ALREADY EXISTS",
                    io::ErrorKind::PermissionDenied | io::ErrorKind::ReadOnlyFilesystem => "STORAGE IS READ-ONLY",
                    io::ErrorKind::StorageFull => "NOT ENOUGH SPACE",
                    io::ErrorKind::FileTooLarge => "FILE TOO LARGE",
                    io::ErrorKind::NotFound => "FILE UNAVAILABLE",
                    _ => "FILE OPERATION FAILED",
                }
            }
        };
        self.operation = None;
        self.active = Some(Notification { message: message.into(), action: NoticeAction::Dismiss,
            started: None, copy_complete });
        true
    }
    fn take_action(&mut self) -> Option<NoticeAction> {
        if self.archives.visible(Instant::now()) || self.operation.as_ref().is_some_and(|op| op.progress.is_some()) { return None; }
        self.active.take().map(|n| n.action)
    }
    fn draw_transfer(screen: &mut Screen, message: &str, percent: Option<u32>, start: Instant) {
        let width = (screen.width as i32 - 32).min(420);
        let x = (screen.width as i32 - width) / 2;
        screen.rounded_gradient(x,12,width,62,13,0x355d86,0x182c48);
        screen.text_case(x+16,22,fit_text(localization::translate(message),2,width-85),2,0xf4f6ff);
        let track = width - 32;
        screen.rounded(x+16,53,track,8,4,0x102033);
        if let Some(value) = percent {
            screen.text_case(x+width-64,22,&format!("{value}%"),2,0x9cebd6);
            let filled = (track * value as i32) / 100;
            if filled > 0 { screen.rounded(x+16,53,filled,8,4,0x79e9c4); }
        } else {
            let offset = (start.elapsed().as_millis() % 1200) as i32 * (track-48) / 1200;
            screen.rounded(x+16+offset,53,48,8,4,0x79e9c4);
        }
    }
    fn draw(&mut self, screen: &mut Screen, show_action: bool) {
        if self.archives.draw(screen, Instant::now()) { return; }
        if let Some(percent) = self.sd_erase_percent {
            let message = if percent < 100 { "ERASING SD CARD" } else { "FORMATTING SD CARD" };
            Self::draw_transfer(screen, message, Some(percent), Instant::now());
            return;
        }
        if let Some(op) = &self.operation {
            if let Some(progress) = &op.progress {
                Self::draw_transfer(screen, "TRANSFERRING FILES", progress.percent(), op.started);
                return;
            }
        }
        let Some(n) = &mut self.active else { return; };
        if n.copy_complete {
            Self::draw_transfer(screen, &n.message, Some(100), *n.started.get_or_insert_with(Instant::now));
            return;
        }
        let elapsed=n.started.get_or_insert_with(Instant::now).elapsed().as_secs_f32();
        let action=match n.action {NoticeAction::Dismiss=>"DISMISS",NoticeAction::Save=>"RETRY SAVE",
            NoticeAction::Clock=>"SET DATE/TIME",NoticeAction::Storage=>"OPEN STORAGE"};
        shared_dashboard::system_notice(screen,&n.message,elapsed,show_action.then_some(action),true);
    }
}

fn debug_launch(message: &str) -> Option<(&str, AppIdentity, bool)> {
    let (body, encoded, legacy) = if let Some(args)=message.strip_prefix("STARTV ") { (args,true,false) }
        else if let Some(id)=message.strip_prefix("START ") { (id,false,false) } else { (message,false,true) };
    let mut fields=body.split(' ');
    let id=fields.next()?;
    let mut identity=managed_app(id)?;
    let args=&mut identity.1;
    for word in fields {
        if !encoded || args.len()>=34 || word.len()%2!=0 || !word.bytes().all(|b| b.is_ascii_hexdigit()) { return None; }
        let bytes=(0..word.len()).step_by(2).map(|i| u8::from_str_radix(&word[i..i+2],16).ok()).collect::<Option<Vec<_>>>()?;
        if bytes.contains(&0) { return None; }
        args.push(PathBuf::from(String::from_utf8(bytes).ok()?));
    }
    Some((id,identity,legacy))
}

#[test]
fn archive_action_is_storage_only_and_respects_writable_ownership() {
    use shared_dashboard::ArchiveRow;
    let browser=FileBrowser::at("/storage");
    let library=Path::new("/storage/Library/downloads/example.ZIP");
    let external=Path::new("/storage/usb/music.7z");
    assert_eq!(browser.archive_row(library,false,true,false),Some(ArchiveRow::Extract));
    assert_eq!(browser.archive_row(library,false,false,false),Some(ArchiveRow::ReadOnly));
    assert_eq!(browser.archive_row(external,false,true,true),Some(ArchiveRow::ReadOnly));
    assert_eq!(browser.archive_row(external,true,true,false),None);
    assert_eq!(browser.archive_row(Path::new("/storage/.diamond-android/private.zip"),false,true,false),None);
    assert_eq!(FileBrowser::at("/share/games").archive_row(Path::new("/share/games/game.zip"),false,true,false),None);
    assert_eq!(FileBrowser::at("/share/media").archive_row(external,false,true,false),None);
}

#[test]
fn debug_launch_preserves_literals_and_refuses_invalid_argv() {
    let (id,(_,args),legacy)=debug_launch("STARTV test 2d2d6465627567 612062  2431").unwrap();
    assert_eq!(id,"test");
    assert_eq!(args,["debug-app","test","--debug","a b","","$1"].map(PathBuf::from));
    assert!(!legacy);
    for invalid in ["START ../escape","STARTV app ff","STARTV app 00","START app extra","STARTV app xyz"] {
        assert!(debug_launch(invalid).is_none());
    }
}

#[test]
fn updated_game_folder_returns_to_its_package_card() {
    let mut games = FileBrowser::at(library::GAMES);
    assert!(!games.return_to_games());
    games.directory = games.root.join("game-123/bin");
    games.parents.push(games.root.clone());
    games.entries.push((games.directory.join("start"), false));
    games.scan_failed = true;
    assert!(games.return_to_games());
    assert_eq!(games.directory, games.root);
    assert_eq!(games.preferred, Some(Path::new(game_install::APPS).join("game-123")));
    assert!(games.parents.is_empty() && games.entries.is_empty() && !games.scan_failed);
    games.directory = PathBuf::from("/storage/other/game-123");
    assert!(!games.return_to_games());
}

#[test]
fn games_and_usb_share_managed_launch_identity() {
    let game=managed_app("example-1.2").unwrap();
    assert!(game_launch(Path::new(game_install::APPS).join("missing-test-package")).is_err());
    assert_eq!(debug_app_id(&game),Some("example-1.2"));
    for request in ["START example-1.2","STARTV example-1.2","example-1.2"] {
        assert_eq!(debug_launch(request).unwrap().1,game);
    }
    for invalid in [".hidden","bad id","../escape"] {
        assert!(managed_app(invalid).is_none());
        assert!(game_launch(Path::new(game_install::APPS).join(invalid)).is_err());
    }
}

struct PairPrompt {
    peer: PathBuf,
    name: String,
    fingerprint: String,
    expires: Instant,
}
impl PairPrompt {
    fn new(peer: &Path, request: &str) -> Option<Self> {
        let (key,name)=request.split_once(' ')?;
        if key.len()!=24 || !key.bytes().all(|b| b.is_ascii_hexdigit()) || name.is_empty() ||
            name.len()>63 || name.chars().any(char::is_control) { return None; }
        let fingerprint=(0..24).step_by(4).map(|i| key[i..i+4].to_ascii_uppercase()).collect::<Vec<_>>().join(" ");
        Some(Self { peer: peer.to_owned(), name: name.into(), fingerprint, expires: Instant::now()+Duration::from_secs(60) })
    }
    fn draw(&self, screen: &mut Screen) {
        let (w,h)=(screen.width as i32,screen.height as i32);
        screen.rounded_gradient(0,0,w,h,0,0x101622,0x192638);
        let x=28;
        let width=w-2*x;
        let y=(h-222)/2;
        screen.rounded_gradient(x,y,width,222,14,0x263b51,0x192638);
        screen.rounded(x+16,y+16,4,34,2,0x71d7bd);
        screen.text(x+30,y+24,"PAIR USB COMPUTER",2,0xf1f5fc);
        let name=fit_text(&self.name,2,width-54);
        screen.text_case(x+24,y+64,name,2,0xf2dfac);
        screen.text_case(x+24,y+87,fit_text(&self.name[name.len()..],2,width-54),2,0xf2dfac);
        screen.text(x+24,y+119,"COMPUTER KEY",1,0xb6c5d7);
        screen.text_case(x+24,y+139,&self.fingerprint,2,0xe1f1f6);
        button_hints(screen,x+24,y+179,width-48,&[("Y","TRUST COMPUTER"),("B","DENY")]);
    }
}

#[cfg(target_os = "linux")]
#[path = "../media_stream.rs"]
mod media_stream;

fn publish_android_state(path: &Path, snapshot: &[u8]) -> io::Result<()> {
    let temp = path.with_extension("new");
    let _ = fs::remove_file(&temp);
    let mut file = OpenOptions::new().write(true).create_new(true).mode(0o644).open(&temp)?;
    file.write_all(snapshot)?;
    fs::rename(temp, path)
}

// Only public state bits leave the dashboard. Never expose the credential or its metadata.
// Version, interactive, keyguard visible, passcode enabled, alerts enabled (Android DiamondState).
#[derive(Clone, Copy, PartialEq, Eq)]
struct AndroidSession {
    interactive: bool,
    locked: bool,
    passcode: bool,
    alerts: bool,
}
impl AndroidSession {
    fn snapshot(self, enrolled: bool) -> [u8; 2] {
        [1, self.interactive as u8 | (self.locked as u8) << 1
            | ((self.passcode && enrolled) as u8) << 2 | (self.alerts as u8) << 3]
    }
}

struct AndroidSessionPublisher {
    worker: Service<AndroidSession>,
    last: Option<AndroidSession>,
    refresh: Instant,
}
impl AndroidSessionPublisher {
    fn new() -> Self {
        let mut published = None;
        let worker = Service::new(move |session: AndroidSession| {
            let bytes = session.snapshot(session.passcode && native_panel::enrolled());
            if published != Some(bytes)
                && publish_android_state(Path::new("/run/diamond-alerts/session"), &bytes).is_ok() {
                published = Some(bytes);
            }
        });
        Self { worker, last: None, refresh: Instant::now() }
    }
    fn update(&mut self, now: Instant, state: AndroidSession) {
        // Enrollment can change outside the dashboard. Keep filesystem access off the frame thread.
        if self.last != Some(state) || now >= self.refresh {
            self.worker.submit(state);
            self.last = Some(state);
            self.refresh = now + Duration::from_secs(2);
        }
    }
}

#[test]
fn android_session_distinguishes_dark_preview_and_unlock() {
    let mut state = AndroidSession { interactive: false, locked: true, passcode: true, alerts: true };
    assert_eq!(state.snapshot(true), [1, 14]);
    state.interactive = true;
    assert_eq!(state.snapshot(true), [1, 15]);
    state.locked = false;
    assert_eq!(state.snapshot(true), [1, 13]);
    assert_eq!(state.snapshot(false), [1, 9]);
    state.passcode = false;
    state.alerts = false;
    assert_eq!(state.snapshot(true), [1, 1]);
}

#[cfg(feature = "touch-dashboard")]
#[path = "../../../../common/diamond-ui/ui.rs"]
mod touch_dashboard;

#[cfg(feature = "touch-dashboard")]
fn main() -> io::Result<()> {
    touch_dashboard::run()
}

#[cfg(not(feature = "touch-dashboard"))]
fn main() -> io::Result<()> {
    #[cfg(target_os = "linux")]
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--run-library-game")) {
        use std::os::unix::process::ExitStatusExt;
        let path=std::env::args_os().nth(3).ok_or(io::ErrorKind::InvalidInput)?;
        let status=library_launch::run(Path::new(&path),std::env::args_os().nth(2).as_deref()==Some(std::ffi::OsStr::new("library-game")))?;
        std::process::exit(status.code().unwrap_or(128+status.signal().unwrap_or(1)));
    }
    #[cfg(target_os = "linux")]
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--play-shared-media")) {
        let path = std::env::args_os().nth(3).ok_or(io::ErrorKind::InvalidInput)?;
        return media_stream::play(Path::new(&path));
    }
    std::panic::set_hook(Box::new(|info| {
        eprintln!("Diamond dashboard panic: {info}");
        let _ = fs::write(layout::path("/usb/config/dashboard-panic.log", "/usb/dashboard-panic.log"), info.to_string());
    }));
    // Association and DHCP run independently of display and application activity.
    let mut wifi = wifi::Wifi::new();
    // The scanout may still be coming up after the kernel splash handoff.
    let deadline = Instant::now() + Duration::from_secs(5);
    let mut waiting = false;
    let mut screen = loop {
        match Screen::open() {
            Ok(screen) => break screen,
            Err(error) => {
                if Instant::now() >= deadline {
                    return Err(io::Error::new(error.kind(), format!("Dashboard framebuffer unavailable: {error}")));
                }
                if !waiting {
                    eprintln!("Diamond: waiting for Dashboard framebuffer: {error}");
                    waiting = true;
                }
                thread::sleep(Duration::from_millis(100));
            }
        }
    };
    let mut devices = Vec::new();
    let mut input_discovery = InputDiscovery { scan: None, next: Instant::now() };
    input_discovery.poll(&mut devices, Instant::now());
    let mut games = FileBrowser::at(library::GAMES);
    let (power_tx, power_rx) = mpsc::channel();
    thread::spawn(move || loop {
        let pressed = power_pressed();
        if power_tx.send((Instant::now(), pressed)).is_err() { break; }
        thread::sleep(Duration::from_millis(50));
    });
    let (status_tx, status_rx) = mpsc::sync_channel(1);
    thread::spawn(move || {
        let mut meter = diamond_j36::battery_gauge::Meter::default();
        let mut budget = diamond_j36::battery_gauge::BackgroundBudget::default();
        loop {
            let snapshot = wifi::Status::read(&mut meter, &mut budget);
            if let Err(mpsc::TrySendError::Disconnected(_)) = status_tx.try_send(snapshot) { break; }
            thread::sleep(Duration::from_secs(1));
        }
    });
    let (notice_tx, notice_rx) = mpsc::sync_channel::<String>(8);
    let reporter = |name: &'static str, result: io::Result<()>, tx: &mpsc::SyncSender<String>| {
        if let Err(error) = result {
            eprintln!("Diamond: {name}: {error}");
            let _ = tx.try_send(format!("{name} ERROR"));
        }
    };
    let audio_tx = notice_tx.clone();
    let audio = Service::new(move |(s, jack): (Settings, Option<bool>)| reporter("AUDIO", s.audio(jack), &audio_tx));
    let display_tx = notice_tx.clone();
    let illuminated=Arc::new(Mutex::new(None));
    let light=Arc::clone(&illuminated);
    let display = Service::interruptible(move |s: Option<Settings>, superseded| {
        let Some(result) = set_backlight(Path::new(BACKLIGHT), s.as_ref().map(|s| s.brightness), superseded)
            else { return; };
        *light.lock().unwrap()=(s.is_some() && result.is_ok()).then(Instant::now);
        reporter("BACKLIGHT",result,&display_tx);
    });
    let factory = preferences::read(Path::new("/opt/diamond/etc/settings")).unwrap_or_default();
    let path = Path::new(layout::settings());
    let internal = layout::preferences_ready().then(|| preferences::read(path));
    let mut loaded_preferences = matches!(internal, Some(Ok(_)));
    let mut fields = factory.clone();
    if let Some(Ok(internal)) = internal { fields.extend(internal); }
    let pending = preferences::read(Path::new(layout::SETTINGS_PENDING)).unwrap_or_default();
    fields.extend(pending.clone());
    let mut settings = Settings::from_fields(&fields);
    let retained_language = localization::device_language().ok().flatten().or_else(localization::boot_language);
    let setup = settings.setup_step(retained_language, clock::now().is_some(), loaded_preferences);
    // Keep first boot usable if the internal volume cannot be read.
    let mut setup_wait = (setup == SetupStep::Waiting).then(|| Instant::now() + Duration::from_secs(3));
    let mut alerts=phone_notifications::Overlay::new(settings.notification_mode);
    let alert_client=phone_notifications::Client::new();
    let (save_tx, save_rx) = mpsc::channel();
    let mut save = SettingsSave {
        changes: preferences::Changes { previous: settings.fields(), pending },
        disk: Service::new(move |(generation, edits): (u64, Fields)| {
            let result = if layout::preferences_ready() {
                preferences::merge(path, &factory, &edits).map(|fields| Settings::from_fields(&fields))
            } else { Err(io::Error::new(io::ErrorKind::NotConnected, "internal preferences unavailable")) };
            let _ = save_tx.send((generation, result));
        }),
    };
    let splash_locale = Service::new(|language| {
        if let Err(e) = localization::save_device_language(language) { eprintln!("Diamond: boot splash language: {e}"); }
    });
    if let Some(language) = settings.language { splash_locale.submit(language); }
    let (clock_tx, clock_rx) = mpsc::channel();
    let clock_service = Service::new(move |value| { let _ = clock_tx.send(clock::set(value)); });
    let calibration_service = Service::new(move |()| {
        let _ = notice_tx.try_send(recalibrate().map(|_| "STICKS RECENTERED".into()).unwrap_or_else(|error| { eprintln!("Diamond: calibration: {error}"); "CALIBRATION FAILED".into() }));
    });
    let mut generation = u64::from(!save.changes.pending.is_empty());
    let mut committed = 0;
    let mut failed = None;
    let mut next_save_attempt = None;
    let mut next_preferences_check = Instant::now();
    let mut read_on_mount = !loaded_preferences;
    let mut pending_notice = false;
    if generation > 0 { save.submit(generation, &settings); }
    let mut exit_pending: Option<i32> = None;
    let mut power_requested = None;
    let mut power_exit_started = None;
    let mut power_pixels = Vec::new();
    let mut launch_splash: Option<(AppIdentity, Instant, Vec<u32>)> = None;
    let mut xbox_start_retried=false;
    let mut launch_timed_out=false;
    let debug_launcher = (|| -> io::Result<std::os::unix::net::UnixDatagram> {
        use std::os::unix::fs::PermissionsExt;
        let path = "/run/j36/debug-launch";
        fs::create_dir_all("/run/j36")?;
        if let Err(e) = fs::remove_file(path) {
            if e.kind() != io::ErrorKind::NotFound { return Err(e); }
        }
        let s = std::os::unix::net::UnixDatagram::bind(path)?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
        s.set_nonblocking(true)?;
        Ok(s)
    })().inspect_err(|e| eprintln!("Diamond: debug app launcher: {e}")).ok();
    let mut pairing: Option<PairPrompt> = None;
    let mut waiting_pair: Option<PairPrompt> = None;
    let mut waiting_power_menu = false;
    let mut debug_logs = debug_bridge::Launches::default();
    // USB launches reserve a token before the renderer releases the display.
    // Menu launches allocate their own output only when a new child is needed.
    let mut pending_output: Option<debug_bridge::Output> = None;
    let mut launch_pending: Option<(PathBuf, Vec<PathBuf>)> = None;
    let mut browsing: Option<FileBrowser> = None;
    let mut paused: Option<AppPreview> = None;
    let mut browser_running = false;
    let mut browser_start_retried = false;
    let mut browser_retry_at = Instant::now();
    let mut native_display = None;
    let mut browser_keyboard: Option<(keyboard::Keyboard, bool)> = None;
    let mut notice = std::env::var("DIAMOND_NOTICE").unwrap_or_default();
    let mut notifications = Notifications { previous_storage: fs::read_to_string("/storage-notice-seen").unwrap_or_default(), ..Notifications::default() };
    let mut settings_dirty = false;
    let mut settings_completion = (generation > 0).then_some(generation);

    let mut pad_mode = None;
    let mut pad_controls = false;
    let mut gip_view = gamepad_view::View::default();
    let mut storage_status = StorageStatus {
        mode: StorageStatus::read_mode(&std::env::var("DIAMOND_USB_MODE").unwrap_or_default(), "standard"),
        ..StorageStatus::default()
    };
    let storage_updates = storage_status.monitor();
    let can_switch_usb = matches!(std::env::var("DIAMOND_MEDIA").as_deref(), Ok("SD" | "FLASH" | "eMMC"));
    let mut restore_menu: Option<RestoreMenu> = None;
    let mut usb_prompt: Option<UsbPrompt> = None;
    let mut usb_ack=fs::read_to_string(layout::USB_SEEN).unwrap_or_default();
    let mut update_seen = String::new();
    let mut dialogs = AttachmentQueue::default();
    let mut dialog_backdrop: Option<Vec<u8>> = None;
    let mut modal_was_open = false;
    let mut sd_seen = String::new();
    let mut sd_prompt: Option<(String, bool)> = None;

    let mut mode_pending: Option<&str> = None;
    screen.light = settings.light;
    let mut language_selected = settings.language.unwrap_or(0);
    localization::set(language_selected);
    let mut language_picker = setup == SetupStep::Language;
    let mut initial_settings = false;
    let mut initial_display = false;
    let mut status = wifi::Status::default();
    let mut settings_open = false;
    let mut home = true;
    let mut updates = updates::Updates::new();
    let home_tiles = shared_dashboard::home_tiles(false);
    let mut home_selected = 0usize;
    let mut home_focus = [0.0f32;home_scene::COUNT];
    let mut spin = home_scene::Spin::default();
    let mut home_angles = [0.0f32;home_scene::COUNT];
    let home_meshes = shared_dashboard::HOME_MESHES.map(home_scene::Model::for_home);
    let mut carousel_position = 0.0;
    let mut settings_focus = [0.0f32;shared_dashboard::SETTINGS_COUNT];
    game_install::start();
    let animation_start = Instant::now();
    let mut page_started = Instant::now();
    let mut last_page = 255u8;
    let mut last_frame = Instant::now();
    let mut cue: Option<SoundCue> = None;
    let mut last_cue = Instant::now();
    let mut vault = native_panel::Panel::default();
    let mut setup_required = setup != SetupStep::Complete;
    let mut clock_busy = false;
    let mut jack = None;
    let (jack_tx, jack_rx) = mpsc::sync_channel(1);
    thread::spawn(move || loop {
        if let Err(mpsc::TrySendError::Disconnected(_)) = jack_tx.try_send(jack_inserted()) { break; }
        thread::sleep(Duration::from_millis(350));
    });
    let mut setting_row: usize = 0;
    let mut device_info_open = false;
    let mut info_scroll = 0usize;
    let mut info_rows = Vec::new();
    let mut info_rx: Option<mpsc::Receiver<Vec<(String,String)>>> = None;
    let mut next_info = Instant::now();
    let mut calibration = false;
    let mut clock_editor: Option<([u64; 5], usize)> = if setup == SetupStep::Clock {
        Some((clock::now().unwrap_or([2020,1,1,0,0]),0))
    } else { None };
    let mut child: Option<Child> = None;
    let mut app_control: Option<AppControl> = None;
    let mut app_exiting = None;
    let mut active_output: Option<debug_bridge::Output> = None;
    let mut active_identity: Option<AppIdentity> = None;
    let mut background: Vec<BackgroundApp> = Vec::new();
    let mut recent_selection: Option<usize> = None;
    let mut collection = collection_identity();
    let mut collection_child: Option<AppIdentity> = None;
    let mut collection_label: Option<String> = None;
    let mut native_volume_snapshot: Option<Vec<u8>> = None;
    let mut overlay_until = Instant::now();
    let gpu_requested = std::env::var("DIAMOND_GPU").as_deref() == Ok("1");
    let mut gpu_retry = Instant::now();
    let mut gpu_failures = 0u32;
    let mut last_renderer = "";
    let mut gpu_pending: Option<mpsc::Receiver<io::Result<Gpu>>> = None;
    let mut power_button = PowerButton::new();
    let mut idle_lock = IdleLock::default();
    let mut sleep_requested = false;
    let mut power_menu = false;
    let mut power_row = 0usize;
    // A replacement dashboard must not bypass an existing screen lock.
    // Present the lock screen on recovery so Power can wake it normally.
    let mut standby = std::env::var("DIAMOND_START_LOCKED").as_deref() == Ok("1");
    let mut preview_until = standby.then(|| Instant::now() + Duration::from_secs(15));
    let mut preview_frame: Option<Instant> = None;
    let mut lock_private=standby && settings.passcode_lock && native_panel::enrolled();
    let mut lock_error=false;
    let mut lock_dirty=true;
    let mut preview_refresh=Instant::now();
    let update_frame=std::cell::Cell::new(None::<(u64,Instant)>);
    let mut previous_update=None;
    let mut boot_pending = std::env::var("DIAMOND_BOOT_PENDING").ok().filter(|p| !p.is_empty());
    let mut clear_retry = Instant::now();
    let (boot_clear_tx, boot_clear_rx) = mpsc::channel();
    let mut boot_clear_in_flight = false;
    let mut android_session = AndroidSessionPublisher::new();
    let mut power_policy = power::Policy::new();
    let power_updates = Service::new(move |(foreground, standby, group)| power_policy.update(foreground, standby, group));
    let mut last_power_context = None;
    let mut next_power_check = Instant::now();
    let mut storage_was_ready = false;
    let mut warm_launchers = std::env::var("DIAMOND_MEDIA").as_deref() != Ok("FLASH");
    let mut last_storage_refresh = Instant::now();
    loop {
        // Expose the dashboard's own state separately from app rendering
        // and the sysfs backlight. Only publish on a transition.
        let renderer = if screen.gpu.is_some() { "Mali-450 (Lima)" }
            else if screen.retiring.is_some() { "Releasing GPU" }
            else if child.is_some() { "Application active" }
            else if gpu_pending.is_some() { "Starting Mali" }
            else if !gpu_requested { "Framebuffer (GPU disabled)" }
            else if screen.gpu_failed || Instant::now() < gpu_retry { "Framebuffer (GPU retry pending)" }
            else { "Framebuffer" };
        if renderer != last_renderer {
            let _ = fs::write("/run/diamond-dashboard-renderer", renderer);
            last_renderer = renderer;
        }
        lock_dirty |= alert_client.poll(&mut alerts,Instant::now());
        let frame = Instant::now();
        input_discovery.poll(&mut devices, frame);
        if exit_pending.is_none() {
            if let Some(code) = power_requested.take() {
                if committed < generation {
                    generation += 1;
                    save.submit(generation, &settings);
                }
                if standby { display.submit(Some(settings.clone())); }
                app_exiting = child.as_ref().map(|child| request_foreground_exit(child,&mut app_control));
                wifi.stop();
                notifications.archives.cancel("Cancelled for power transition", frame);
                screen.retire_gpu();
                power_exit_started = Some(frame);
                let _ = fs::write("/power-transition", "1");
                exit_pending = Some(code);
                notice = "POWER TRANSITION".into();
            }
        }
        if let Ok(snapshot) = storage_updates.try_recv() {
            notifications.update_usb(&snapshot);
            notifications.sd_erase_percent = snapshot.erase_percent;
            for (kind, token, seen) in [(AttachmentDialog::Usb, &snapshot.attachment, &mut usb_ack),
                (AttachmentDialog::Update, &snapshot.update, &mut update_seen),
                (AttachmentDialog::Sd, &snapshot.sd, &mut sd_seen)] {
                // USB and SD tokens identify an insertion. A missing snapshot
                // during a mode change closes the dialog without forgetting
                // the choice. Only update offers can reuse the same token.
                if kind == AttachmentDialog::Update && token.is_empty() { seen.clear(); }
                dialogs.observe(kind, token, seen);
            }
            storage_status = snapshot;
        }
        let storage_switching = storage_status.switching;
        let local_ready = storage_status.local;
        let pc_mode = storage_status.mode == "pc";
        let charge_only = storage_status.mode == "charge";
        if storage_status.ready && !storage_was_ready {
            if let Some(browser) = &mut browsing { browser.refresh(); }
        }
        storage_was_ready = storage_status.ready;
        if warm_launchers && screen.dashboard_ready && !standby && !storage_switching &&
            storage_status.ready && child.is_none() && launch_pending.is_none() && exit_pending.is_none() {
            warm_launchers = false;
            // This is a one-shot read-ahead hint, never a speculative launch.
            let _ = thread::Builder::new().name("launcher-cache".into()).spawn(|| {
                let _ = Command::new(layout::app_runner()).arg("--warm-launchers")
                    .env("LD_LIBRARY_PATH", "/usb/system/apps/lib/arm-linux-gnueabihf")
                    .stdin(Stdio::null()).status();
            });
        }
        // A presented dashboard frame completes boot, including the setup screen.
        if let Ok(result) = boot_clear_rx.try_recv() {
            boot_clear_in_flight = false;
            match result {
                Ok(()) => boot_pending = None,
                Err(error) => { eprintln!("Diamond: boot marker: {error}"); clear_retry = frame + Duration::from_secs(2); }
            }
        }
        if !boot_clear_in_flight && boot_pending.is_some() && screen.dashboard_ready && Path::new("/dashboard-ready").exists() {
            if frame >= clear_retry {
                if let Some(path) = boot_pending.clone() {
                    boot_clear_in_flight = true;
                    let tx = boot_clear_tx.clone();
                    thread::spawn(move || {
                        let result = (|| -> io::Result<()> {
                            match fs::remove_file(&path) {
                                Ok(()) => {},
                                Err(e) if e.kind() == io::ErrorKind::NotFound => {},
                                Err(e) => return Err(e),
                            }
                            if let Some(parent) = Path::new(&path).parent() { File::open(parent)?.sync_all()?; }
                            Ok(())
                        })();
                        let _ = tx.send(result);
                    });
                }
            }
        }
        if storage_switching || pc_mode || (!local_ready && notifications.archives.source()
            .is_some_and(|path| path.starts_with("/storage/Library"))) {
            notifications.archives.cancel("Cancelled while storage access changed", frame);
        }
        let extracted = notifications.archives.poll(frame).refresh_directory;
        let files_finished = notifications.poll_file_operation();
        let games_visible = !home && !settings_open && browsing.is_none() && child.is_none()
            && paused.is_none() && launch_pending.is_none() && !storage_switching;
        if games_visible { games.set_visibility(settings.show_hidden); }
        if let Some(browser) = &mut browsing { browser.set_visibility(settings.show_hidden); }
        if let Some(browser) = &mut browsing {
            if storage_switching || exit_pending.is_some() ||
                (!local_ready && browser.directory.starts_with("/storage/Library")) {
                browser.clipboard = None;
                browser.menu = None;
            } else if !local_ready && browser.clipboard.as_ref()
                .is_some_and(|(file, _)| file.path.starts_with("/storage/Library")) {
                browser.clipboard = None;
            }
            if files_finished {
                if browser.clipboard.as_ref().is_some_and(|(file, cut)| *cut && !file.path.exists()) {
                    browser.clipboard = None;
                }
                browser.scan = None;
                browser.refresh();
            }
            if extracted.as_ref()==Some(&browser.directory) {
                browser.scan = None;
                browser.refresh();
            }
            browser.poll();
        }
        if last_storage_refresh.elapsed() >= Duration::from_secs(1) {
            if games_visible { games.refresh(); }
            if let Some(browser) = &mut browsing { browser.refresh(); }
            last_storage_refresh = frame;
        }
        wifi.poll();
        if let Ok(snapshot) = status_rx.try_recv() { status = snapshot; }
        if let Some(rx) = &info_rx {
            match rx.try_recv() {
                Ok(rows) => { info_rows = rows; info_rx = None; }
                Err(mpsc::TryRecvError::Disconnected) => info_rx = None,
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        if device_info_open && info_rx.is_none() && Instant::now() >= next_info {
            next_info = Instant::now() + Duration::from_secs(2);
            let (tx,rx) = mpsc::channel();
            thread::spawn(move || { let _ = tx.send(device_info()); });
            info_rx = Some(rx);
        }
        status.update_wifi(&wifi);
        lock_dirty |= updates.poll(wifi.network_online() && !status.reduced_background,frame);
        let arrival=alerts.take_arrival() || (updates.visible() && updates.lock_preview()!=previous_update);
        previous_update=updates.lock_preview();
        status.update_clock();

        if let Ok(message) = notice_rx.try_recv() { notice = message; }
        while let Ok((target, result)) = save_rx.try_recv() {
            if target != generation { continue; }
            match result {
                Ok(restored) => {
                    committed = target;
                    failed = None;
                    next_save_attempt = None;
                    if !save.changes.pending.is_empty() {
                        if let Err(e) = fs::remove_file(layout::SETTINGS_PENDING) {
                            if e.kind() != io::ErrorKind::NotFound { eprintln!("Diamond: clear staged settings: {e}"); }
                        }
                        save.changes.pending.clear();
                    }
                    if pending_notice {
                        notifications.pending.retain(|(message, _)| message != "SETTINGS SAVE PENDING");
                        if notifications.active.as_ref().is_some_and(|n| n.message == "SETTINGS SAVE PENDING") { notifications.active = None; }
                        settings_completion = Some(target);
                        pending_notice = false;
                    }
                    if !loaded_preferences {
                        loaded_preferences = true;
                        read_on_mount = false;
                        settings = restored;
                        settings.setup_step(retained_language, clock::now().is_some(), true);
                        save.changes.previous = settings.fields();
                        screen.light = settings.light;
                        if initial_display && !standby { display.submit(Some(settings.clone())); }
                        if initial_settings { audio.submit((settings.clone(), jack)); }
                        if let Some(language) = settings.language {
                            language_selected = language;
                            localization::set(language);
                            splash_locale.submit(language);
                        }
                        if setup_required { setup_wait = Some(frame); }
                    }
                }
                Err(error) => {
                    failed = Some(target);
                    next_save_attempt = Some(frame + Duration::from_secs(3));
                    if !pending_notice && !save.changes.pending.is_empty() {
                        pending_notice = true;
                        eprintln!("Diamond: saving settings: {error}");
                        notifications.enqueue("SETTINGS SAVE PENDING");
                    }
                }
            }
        }
        if setup_wait.is_some_and(|until| frame >= until) && !clock_busy {
            setup_wait = None;
            let step = settings.setup_step(retained_language, clock::now().is_some(), true);
            setup_required = step != SetupStep::Complete;
            language_picker = step == SetupStep::Language;
            if step == SetupStep::Clock {
                clock_editor.get_or_insert(([2020,1,1,0,0],0));
            } else {
                clock_editor = None;
            }
        }
        if exit_pending.is_none() && frame >= next_preferences_check {
            next_preferences_check = frame + if setup_wait.is_some() { Duration::from_millis(100) } else { Duration::from_secs(1) };
            let mounted = read_on_mount && layout::preferences_ready();
            if mounted || next_save_attempt.is_some_and(|when| frame >= when) {
                if mounted { read_on_mount = false; }
                next_save_attempt = None;
                save.disk.submit((generation, save.changes.pending.clone()));
            }
        }
        if settings_completion.is_some_and(|target| committed >= target) {
            settings_completion = None;
            notifications.enqueue("SETTINGS SAVED");
        }
        notifications.update(&notice, &storage_status.notice);
        let vault_allowed = !setup_required && !language_picker && clock_editor.is_none() && !calibration && child.is_none();
        if vault_allowed || vault.checking() { lock_dirty |= vault.poll(screen.width, screen.height); }
        let mut resume_standby=false;
        if let Some((purpose,result))=vault.take_result() {
            use native_panel::{Purpose,Reply};
            match (purpose,result) {
                (Purpose::Resume,Reply::Ok) if standby && preview_until.is_some_and(|until| frame < until) => resume_standby=true,
                (Purpose::Disable,Reply::Ok) if !standby => {
                    settings.passcode_lock=false;
                    settings_dirty=true;
                    generation+=1;
                    save.submit(generation,&settings);
                }
                (Purpose::Resume,Reply::Unavailable)=>lock_error=true,
                (Purpose::Disable,Reply::Unavailable)=>notice="PASSCODE UNAVAILABLE / RETRY".into(),
                _=>{}
            }
            lock_dirty=true;
        }
        let vault_visible = vault_allowed && vault.active() && !standby && !power_menu;
        if !setup_required && !vault.active() && !Path::new("/setup-complete").exists() {
            let _ = fs::write("/setup-complete", "1");
        }
        if let Ok(detected) = jack_rx.try_recv() {
            if jack != detected { jack = detected; if initial_settings && settings.auto_audio { audio.submit((settings.clone(), jack)); } }
        }
        if let Ok(result) = clock_rx.try_recv() {
            clock_busy = false;
            match result {
                Ok(warning) => {
                    clock_editor = None;
                    if let Some(warning) = warning { notice = warning; }
                    if setup_required || !settings.clock_configured {
                        settings.clock_configured = true;
                        generation += 1;
                        save.submit(generation, &settings);
                        settings_completion = Some(generation);
                        setup_required = false;
                        settings_open = false;
                        home = true;
                    } else {
                        settings_dirty = true;
                    }
                }
                Err(error) => { eprintln!("Diamond: clock: {error}"); notice = "CLOCK ERROR / RETRY".into(); },
            }
        }
        if let Some(player) = &cue {
            if launch_pending.is_some() || exit_pending.is_some() || mode_pending.is_some() || storage_switching || settings.muted {
                let _ = player.cancel.try_send(());
            }
            if !matches!(player.finished.try_recv(), Err(mpsc::TryRecvError::Empty)) { cue = None; }
        }
        let previous = pad_mode;
        pad_mode = match storage_status.mode { "hid" => Some("hid"), "gip" => Some("gip"), _ => None };
        if pad_mode != previous {
            pad_controls = pad_mode.is_some();
            gip_view = gamepad_view::View::default();
        }
        let debug_selected=settings_open && match fs::read_to_string("/run/diamond-debug.pending") {
            Ok(value)=>value.trim()!="off",
            Err(_)=>Path::new(layout::debug_marker()).exists() || Path::new(layout::DEBUG_SELECTED).exists(),
        };
        let usb_status = storage_status.usb.trim();
        let usb_event = storage_status.usb_event();
        background.retain_mut(BackgroundApp::running);
        if exit_pending.is_some() { background.clear(); recent_selection = None; }
        else if mode_pending.is_some_and(|request| !matches!(request,"debug-on"|"debug-off")) {
            background.retain(|app| app.identity.0 == Path::new(layout::app_runner()) &&
                app.identity.1.first().and_then(|arg|arg.to_str()).is_some_and(|arg| matches!(arg,"browser"|"xbox")));
            recent_selection = None;
        }
        if recent_selection.is_none() && paused.as_ref().is_none_or(|card|card.expanding.is_some()) {
            for frame in background.iter_mut().filter_map(|app| app.snapshot.as_mut()) { frame.hide(); }
        }
        if background.is_empty() { recent_selection = None; }
        else if let Some(selected) = &mut recent_selection { *selected = (*selected).min(background.len()-1); }
        if let Some(request) = mode_pending.take().filter(|_| exit_pending.is_none()) {
            if !matches!(request,"debug-on"|"debug-off") {
                notifications.archives.cancel("Cancelled for storage mode change", frame);
            }
            let pending = "/storage-mode-request.tmp";
            if fs::write(pending, request).and_then(|_| fs::rename(pending, layout::MODE_REQUEST)).is_err() {
                notice = "STORAGE UNAVAILABLE".into();
                if pad_mode==Some("gip") {gip_view=gamepad_view::View::default();}
            }
        }
        let settings_modal = vault_visible || restore_menu.is_some() || setup_required || language_picker || clock_editor.is_some()
            || calibration || wifi.editing_password() || recent_selection.is_some()
            || browsing.as_ref().is_some_and(|browser| browser.menu.is_some()) || games.menu.is_some();
        let attachment_open = usb_prompt.is_some() || dialog_backdrop.is_some();
        if let Some(socket) = &debug_launcher {
            let enabled=Path::new(layout::DEBUG_SELECTED).exists();
            let busy=restore_menu.is_some() || child.is_some() || launch_pending.is_some() || exit_pending.is_some() || standby;
            if waiting_pair.as_ref().is_some_and(|p| !enabled || busy || frame >= p.expires || !p.peer.exists()) {
                if let Some(p) = waiting_pair.take() { let _ = socket.send_to(b"deny",p.peer); }
            }
            if waiting_pair.is_some() && !attachment_open && !settings_modal && !power_menu {
                pairing = waiting_pair.take();
                let _ = keys(&mut devices);
            }
            if pairing.as_ref().is_some_and(|p| !enabled || busy || frame>=p.expires || !p.peer.exists()) {
                if let Some(p)=pairing.take() { let _=socket.send_to(b"deny",p.peer); }
            }
            let mut packet=[0u8;1024];
            if let Ok((n,peer))=socket.recv_from(&mut packet) {
                if let Some(client)=peer.as_pathname() {
                    let message=std::str::from_utf8(&packet[..n]).unwrap_or("");
                    let answer=if !enabled { Some(b"USB Debug is off".to_vec()) }
                    else if let Some(args)=message.strip_prefix("LOG ") { Some(debug_logs.reply(args)) }
                    else if let Some(request)=message.strip_prefix("RUNSTATUS ") {
                        Some(if let Some((id,token))=request.split_once(' ') { debug_logs.status(id,token) }
                            else { b"Invalid launch status request".to_vec() })
                    }
                    else if message.starts_with("APPSTATUS ") || message.starts_with("STOP ") {
                        let (action,id)=message.split_once(' ').unwrap();
                        let active=active_identity.as_ref().and_then(debug_app_id)==Some(id);
                        let pending=launch_pending.as_ref().and_then(debug_app_id)==Some(id);
                        let parked=background.iter().position(|app| debug_app_id(&app.identity)==Some(id));
                        if action=="STOP" {
                            if active && app_exiting.is_none() {
                                app_exiting=child.as_ref().map(|c| request_foreground_exit(c,&mut app_control));
                            } else if let Some(pos)=parked { background.remove(pos); }
                            else if pending {
                                launch_pending=None;
                                if let Some(log)=pending_output.take() { log.failed(&io::Error::new(io::ErrorKind::Interrupted,"Launch cancelled")); }
                            }
                            Some(b"OK ".to_vec())
                        } else {
                            let control=if active { app_control.as_ref() } else { parked.and_then(|i| background[i].control.as_ref()) };
                            let pid=control.and_then(|c| c.app_pid);
                            let running=(active && child.is_some()) || parked.is_some() || pending;
                            let code=debug_logs.latest(id).and_then(|log| log.exit_code());
                            let number=|v: Option<i64>| v.map_or_else(||"null".to_owned(),|n| n.to_string());
                            Some(format!("OK {{\"running\":{running},\"pid\":{},\"exit_code\":{}}}",number(pid.map(i64::from)),number(code.map(i64::from))).into_bytes())
                        }
                    }
                    else if let Some(request)=message.strip_prefix("PAIR ") {
                        if busy || pairing.is_some() || waiting_pair.is_some() { Some(b"Return to the idle Dashboard to pair".to_vec()) }
                        else if let Some(prompt)=PairPrompt::new(client,request) {
                            if attachment_open || settings_modal || power_menu {
                                waiting_pair=Some(prompt);
                            } else {
                                let _=keys(&mut devices);
                                pairing=Some(prompt);
                            }
                            None
                        } else { Some(b"Invalid pairing request".to_vec()) }
                    } else {
                        let Some((id,identity,legacy))=debug_launch(message) else {
                            let _=socket.send_to(b"Invalid application or arguments",client);
                            continue;
                        };
                        let installed=Path::new(game_install::APPS).join(id);
                        if exit_pending.is_some() || standby || power_menu || pairing.is_some() {
                            Some(b"Finish the system dialog or wake the device to launch".to_vec())
                        }
                        else if !sd_apps_ready() { Some(b"SD card not ready".to_vec()) }
                        else if active_identity.as_ref().is_some_and(camera_identity) { Some(b"Close Camera before starting a debug app".to_vec()) }
                        else if !installed.is_file() && !installed.is_dir() { Some(b"App is not installed".to_vec()) }
                        else {
                            let restarting = active_identity.as_ref().and_then(debug_app_id) == Some(id);
                            if child.is_some() && !restarting && app_exiting.is_none() {
                                if browser_keyboard.take().is_some() {
                                    if let Some(control) = &mut app_control { let _ = control.channel.write_all(b"O\n"); }
                                }
                                if !signal_game(&child, &mut app_control, 19) {
                                    let _ = socket.send_to(b"Foreground app could not release the display",client);
                                    continue;
                                }
                                if let Some(identity) = active_identity.take() {
                                    if background.len() >= BACKGROUND_LIMIT { background.remove(0); }
                                    park_task(&mut background, BackgroundApp { library: None, label: Default::default(), snapshot:paused.as_ref().map(|p| diamond_j36::hyper64::Frame::park(p.snapshot.clone(), screen.gpu.is_some())),output: active_output.take(), identity,
                                        child: child.take(), control: app_control.take() });
                                }
                            }
                            match debug_logs.begin(id) {
                                Ok((token, output)) => {
                                    if let Some(log) = pending_output.replace(output) { log.failed(&io::Error::new(io::ErrorKind::Interrupted,"Launch superseded")); }
                                    if restarting && app_exiting.is_none() {
                                        app_exiting = child.as_ref().map(|c| request_foreground_exit(c,&mut app_control));
                                    }
                                    background.retain(|app| debug_app_id(&app.identity) != Some(id));
                                    paused = None;
                                    recent_selection = None;
                                    browser_keyboard = None;
                                    native_volume_snapshot = None;
                                    browser_running = false;
                                    browser_retry_at = frame;
                                    screen.retire_gpu();
                                    launch_pending=Some(identity);
                                    Some(if legacy { b"queued".to_vec() } else { format!("OK {token}").into_bytes() })
                                }
                                Err(e) => Some(e.to_string().into_bytes()),
                            }
                        }
                    };
                    if let Some(answer)=answer { let _=socket.send_to(&answer,client); }
                }
            }
        }
        let gpu_released = screen.gpu_released();
        if let Some(code) = exit_pending {
            if power_exit_started.is_some_and(|start: Instant| start.elapsed() >= Duration::from_secs(8)) {
                eprintln!("Diamond: dashboard service shutdown deadline reached");
                std::process::exit(code);
            }
            if (committed >= generation || failed == Some(generation)) && gpu_released && gpu_pending.is_none() && child.is_none() && cue.is_none() && wifi.stopped()
                && notifications.operation.is_none() {
                std::process::exit(code);
            }
        }
        // A root Activity's moveTaskToBack() is a normal task switch. Keep
        // its process and preview so opening it from Recents resumes it.
        let background_requested = app_control.as_mut()
            .is_some_and(|c| std::mem::take(&mut c.background_request));
        if background_requested && child.is_some() && active_identity.is_some() &&
            launch_pending.is_none() && exit_pending.is_none() && app_exiting.is_none() &&
            !standby && !power_menu && paused.is_none() && pairing.is_none() && !attachment_open &&
            signal_game(&child, &mut app_control, 19) {
            let identity = active_identity.take().unwrap();
            let return_to_collection = collection_child.as_ref() == Some(&identity) &&
                parked_index(&background, &collection).is_some();
            if !return_to_collection && background.len() >= BACKGROUND_LIMIT { background.remove(0); }
            let preview = AppPreview::new(&screen);
            park_task(&mut background, BackgroundApp {
                library: None, label: Default::default(), identity,
                snapshot: Some(diamond_j36::hyper64::Frame::park(preview.snapshot, screen.gpu.is_some())),
                output: active_output.take(), child: child.take(), control: app_control.take(),
            });
            if return_to_collection {
                launch_pending = Some(collection.clone());
                browser_retry_at = frame;
            }
            launch_splash = None;
            native_volume_snapshot = None;
            recent_selection = None;
            home = true;
            home_selected = 0;
            browsing = None;
            settings_open = false;
            let _ = keys(&mut devices);
        }
        // Only the foreground collection can issue guest requests. Hand
        // off the framebuffer and controllers before starting another runner.
        if active_identity.is_some() && child.is_some() &&
            launch_pending.is_none() && exit_pending.is_none() && app_exiting.is_none() &&
            !standby && !power_menu && paused.is_none() && pairing.is_none() && !attachment_open {
            if let Some((guest,label))=app_control.as_mut().filter(|c|c.ready).and_then(|c|c.guest_request.take()) {
                let parent=active_identity.as_ref().unwrap();
                if !accepts_guest(parent,&guest) { continue; }
                if requires_sd(&guest) && !sd_apps_ready() {
                    notice = "SD CARD NOT READY".into();
                } else if signal_game(&child,&mut app_control,19) {
                    collection=parent.clone();
                    if background.len()>=BACKGROUND_LIMIT && parked_index(&background,&guest).is_none() { background.remove(0); }
                    park_task(&mut background, BackgroundApp {
                        library: None, label: Default::default(), snapshot:None, output:active_output.take(), identity:collection.clone(),
                        child:child.take(), control:app_control.take()
                    });
                    active_identity=None;
                    collection_child=Some(guest.clone());
                    collection_label=label;
                    launch_pending=Some(guest);
                    launch_splash=None;
                    browser_retry_at=frame;
                    screen.retire_gpu();
                } else {
                    notice="COULD NOT PAUSE VIRTUA".into();
                }
            }
        }
        // Native and managed J36 applications own fb0 while foreground.
        // Even the managed runner must wait for the previous worker to be
        // reaped; a pending startup must never race a new app's first frame.
        // Recheck after queuing, before the splash, process spawn or resume.
        if launch_pending.as_ref().is_some_and(requires_sd) && !sd_apps_ready() {
            launch_pending = None;
            launch_splash = None;
            collection_child = None;
            collection_label = None;
            notice = "SD CARD NOT READY".into();
            if let Some(log) = pending_output.take() { log.failed(&io::Error::other("SD card not ready")); }
        }
        let runner_pending = launch_pending.as_ref().is_some_and(|(path,_)| path == Path::new(layout::app_runner()));
        if !attachment_open && pairing.is_none() && child.is_none() && paused.is_none()
            && gpu_released && screen.gpu.is_none() && gpu_pending.is_none()
            && (runner_pending || cue.is_none())
            && exit_pending.is_none() && frame >= browser_retry_at {
            if let Some((game,args)) = launch_pending.take() {
                // The grid's directory identifies a built-in task. Never pass it
                // to Command, even if a storage transition discarded its card.
                if game == Path::new(library::GAMES) {
                    recent_selection = None;
                    if let Some((index, mut card)) = take_library(&mut background, &mut games) {
                        home = false;
                        let origin = recent_bounds(screen.width as i32, screen.height as i32, background.len()+1, index, true);
                        let mut preview = card.snapshot.as_mut().and_then(diamond_j36::hyper64::Frame::pixels)
                            .cloned().map(AppPreview::from_pixels)
                            .unwrap_or_else(|| AppPreview::library(&mut screen, &games, &status));
                        preview.expand(origin);
                        paused = Some(preview);
                        games.refresh();
                    }
                    continue;
                }
                let managed = game == Path::new(layout::app_runner());
                let launches_browser = managed && args.first().is_some_and(|arg| arg == Path::new("browser"));
                let launches_debug = managed && args.first().is_some_and(|arg| arg == Path::new("debug-app"));
                let media = managed && args.first().is_some_and(|a| a == Path::new("media"));
                let on_share = args.get(1).is_some_and(|p| p.starts_with("/share"));
                if media && on_share && (storage_switching || Path::new(layout::MODE_REQUEST).exists()) {
                    launch_pending=Some((game,args));
                    browser_retry_at=frame+Duration::from_millis(150);
                    continue;
                }
                let identity = (game.clone(), args.clone());
                active_identity = Some(identity.clone());
                launch_timed_out=false;
                browser_running = launches_browser;
                app_control = None;
                app_exiting = None;
                let from_recents = recent_selection.take().is_some();
                native_volume_snapshot = None;
                if let Some(index) = parked_index(&background, &identity) {
                    let mut app = background.remove(index);
                    active_output = app.output.take();
                    child = app.child.take();
                    app_control = app.control.take();
                    let _ = keys(&mut devices);
                    if let Some(pixels) = app.snapshot.as_mut().and_then(diamond_j36::hyper64::Frame::pixels) {
                        let mut preview=AppPreview::from_pixels(pixels.clone());
                        let (w,h)=(screen.width as i32,screen.height as i32);
                        preview.expand(if from_recents { recent_bounds(w,h,background.len()+1,index,true) }
                            else { preview.bounds(w,h,Duration::from_secs(1)) });
                        paused=Some(preview);
                        continue;
                    }
                    if !signal_game(&child, &mut app_control, 18) {
                        app_exiting = Some(Instant::now());
                        if browser_running {
                            // A suspended runner can disappear before its resume ACK.
                            // Reap it before launching a fresh browser and display.
                            launch_pending = Some(identity);
                        }
                    }
                    continue;
                }
                if managed && !media && !matches!(args.first().and_then(|p| p.to_str()), Some("books" | "camera")) {
                    let _=fs::write("/app-gpu-request","1");
                }
                while !background.is_empty() && fs::read_to_string("/proc/meminfo").ok()
                    .and_then(|text| text.lines().find_map(|line| line.strip_prefix("MemAvailable:").and_then(|v| v.split_whitespace().next()).and_then(|v| v.parse::<u64>().ok())))
                    .is_some_and(|available| available < 96*1024) {
                    background.remove(0);
                }
                let debug_output = if launches_debug {
                    pending_output.take().or_else(|| {
                        let id = args.get(1)?.to_str()?;
                        debug_logs.begin(id).ok().map(|(_, output)| output)
                    })
                } else { None };
                let mut command = if (managed && args.first().is_some_and(|a| a==Path::new("library-game"))) ||
                    (!managed && library::accepts(&game,Path::new(library::GAMES))) {
                    let mut cmd=Command::new(layout::dashboard());
                    cmd.arg("--run-library-game");
                    if !managed { cmd.arg("native").arg(&game); }
                    cmd
                } else if media && (!local_ready || !on_share || args.get(1).and_then(|p| p.extension())
                    .is_some_and(|ext| ext.eq_ignore_ascii_case("mp4"))) {
                    let mut command = Command::new(layout::dashboard());
                    command.arg("--play-shared-media");
                    command
                } else { Command::new(&game) };
                if managed {
                    let channel = (|| -> io::Result<_> {
                        let (channel, peer) = UnixStream::pair()?;
                        channel.set_write_timeout(Some(Duration::from_millis(150)))?;
                        command.stdin(Stdio::from(OwnedFd::from(peer)));
                        Ok(AppControl::new(channel))
                    })();
                    match channel {
                        Ok(channel) => app_control = Some(channel),
                        Err(error) => { if let Some(log)=&debug_output { log.failed(&error); } eprintln!("Diamond: application: {error}"); notice = "APPLICATION ERROR".into(); browser_running = false; continue; }
                    }
                    command.env("LD_LIBRARY_PATH", "/usb/system/apps/lib/arm-linux-gnueabihf");
                    let log = match args.first().and_then(|arg| arg.to_str()) {
                        Some("browser") => "/usb/config/browser.log",
                        Some("xbox") => "/usb/config/xbox.log",
                        _ => "/usb/config/media.log",
                    };
                    if debug_output.is_some() {
                        command.stdout(Stdio::piped()).stderr(Stdio::piped());
                    } else if let Ok(file) = OpenOptions::new().create(true).append(true).open(log) {
                        let _ = (&file).write_all(b"\n--- Application launch ---\n");
                        if let Ok(output) = file.try_clone() { command.stdout(Stdio::from(output)); }
                        command.stderr(Stdio::from(file));
                    }
                }
                if managed && args.len()==2 &&
                    matches!(args[0].to_str(),Some("virtua" | "android" | "box86")) {
                    command.arg(&args[0]).env("DIAMOND_LAUNCH_ENTRY",&args[1]);
                } else {
                    command.args(args);
                }
                command.process_group(0);
                if game.exists() { command.current_dir(game.parent().unwrap_or(Path::new("/"))); }
                #[cfg(target_os = "linux")]
                {
                    let parent = std::process::id() as c_int;
                    unsafe { command.pre_exec(move || {
                        if prctl(1, 9 as c_ulong, 0 as c_ulong, 0 as c_ulong, 0 as c_ulong) != 0 {
                            return Err(io::Error::last_os_error());
                        }
                        if getppid() != parent { return Err(io::Error::other("Dashboard exited")); }
                        Ok(())
                    }); }
                }
                let _ = fs::write("/app-cpu-request","1");
                power::prepare_game(&mut command);
                native_display = if managed { None } else { watch_native_display() };
                match command.spawn() {
                    Ok(mut game) => {
                        if let Some(log)=&debug_output { log.attach(&mut game); }
                        active_output = debug_output;
                        child=Some(game);
                    }
                    Err(error) => { if let Some(log)=&debug_output { log.failed(&error); } eprintln!("Diamond: application: {error}"); notice = "APPLICATION ERROR".into(); browser_running = false; app_control = None; }
                }
            }
        }
        if !initial_display && screen.dashboard_ready {
            initial_display = true;
            display.submit(if standby && preview_until.is_none() { None } else { Some(settings.clone()) });
        }
        if !initial_settings && Path::new("/audio-ready").exists() {
            initial_settings = true;
            audio.submit((settings.clone(), jack));
        }
        if exit_pending.is_some() { standby = false; power_menu = false; sleep_requested = false; }
        for (sample_at, pressed) in power_rx.try_iter() {
            let enabled = screen.dashboard_ready && exit_pending.is_none() && launch_pending.is_none();
            if pressed == Some(true) { idle_lock.activity(frame); }
            match power_button.sample(sample_at, pressed, standby, power_menu, enabled) {
                Some(PowerAction::Shutdown) => {
                    power_requested = Some(72);
                    break;
                }
                Some(PowerAction::Wake) => {
                    let lit=preview_lit(preview_frame,*illuminated.lock().unwrap(),preview_until,sample_at);
                    if !lit {
                        preview_until=Some(frame+Duration::from_secs(15));
                        lock_dirty=true;
                    } else if vault.checking() {
                        vault.cancel_check();
                        preview_until=None;
                        preview_frame=None;
                        display.submit(None);
                    } else {
                        lock_private |= settings.passcode_lock && native_panel::enrolled();
                        if lock_private {
                            lock_error=false;
                            vault.verify(native_panel::Purpose::Resume,screen.width,screen.height);
                            preview_until=Some(frame+Duration::from_secs(60));
                            lock_dirty=true;
                        } else {resume_standby=true;}
                    }
                }
                Some(PowerAction::Menu) => waiting_power_menu = true,
                Some(PowerAction::Sleep) => sleep_requested = true,
                None => {}
            }
        }
        // A running app or USB gamepad owns its input. Start a fresh idle
        // interval when the dashboard takes it back, including after unlock.
        let dashboard_idle = screen.dashboard_ready && !standby && !pad_controls
            && (child.is_none() || paused.is_some() || power_menu)
            && launch_pending.is_none() && app_exiting.is_none()
            && exit_pending.is_none() && power_requested.is_none();
        if std::mem::take(&mut sleep_requested) || idle_lock.due(frame, dashboard_idle, settings.auto_lock) {
            if browser_keyboard.take().is_some() { if let Some(control) = &mut app_control { let _ = control.channel.write_all(b"O\n"); } }
            let camera_open=active_identity.as_ref().is_some_and(camera_identity);
            if camera_open && app_exiting.is_none() {
                app_exiting=child.as_ref().map(|c|request_foreground_exit(c,&mut app_control));
            }
            if camera_open || signal_game(&child,&mut app_control,19) {
                native_volume_snapshot = None;
                standby = true;
                vault.cancel_check();
                lock_private=settings.passcode_lock && native_panel::enrolled();
                lock_error=false;
                screen.retire_gpu();
                waiting_power_menu = false;
                power_menu = false;
                display.submit(None);
            }
        }
        if resume_standby && standby {
            standby = false;
            preview_until = None;
            preview_frame = None;
            if active_identity.as_ref().is_some_and(camera_identity) {
                if app_exiting.is_none() { app_exiting=child.as_ref().map(|c|request_foreground_exit(c,&mut app_control)); }
            } else if let Some(identity) = active_identity.take().filter(|_| child.is_some()) {
                if background.len() >= BACKGROUND_LIMIT { background.remove(0); }
                park_task(&mut background, BackgroundApp { library: None, label: Default::default(), snapshot:paused.as_ref().map(|p| diamond_j36::hyper64::Frame::park(p.snapshot.clone(), screen.gpu.is_some())),output: active_output.take(), identity, child: child.take(), control: app_control.take() });
            }
            paused = None;
            browser_running = false;
            browser_keyboard = None;
            native_volume_snapshot = None;
            browsing = None;
            settings_open = false;
            device_info_open = false;
            recent_selection = None;
            home = true;
            let _ = keys(&mut devices);
            display.submit(Some(settings.clone()));
        }
        if waiting_power_menu && !attachment_open && !settings_modal && pairing.is_none() && !standby && exit_pending.is_none() {
            waiting_power_menu = false;
            if browser_keyboard.take().is_some() { if let Some(control) = &mut app_control { let _ = control.channel.write_all(b"O\n"); } }
            if signal_game(&child,&mut app_control,19) {
                native_volume_snapshot = None;
                power_menu = true;
                mode_pending = None;
                power_row = 0;
            }
        }
        if native_volume_snapshot.is_some() && !updates.visible() && !alerts.visible() && frame >= overlay_until && !standby && !power_menu && paused.is_none() {
            if let Some(snapshot) = native_volume_snapshot.take() {
                screen.pixels.copy_from_slice(&snapshot);
                let _ = screen.present();
                let _ = keys(&mut devices);
                signal_game(&child,&mut app_control,18);
            }
        }
        let foreground = child.is_some() && !standby && !power_menu && paused.is_none();
        android_session.update(frame, AndroidSession {
            interactive: !standby || preview_until.is_some(), locked: standby,
            passcode: settings.passcode_lock, alerts: alerts.mode() == phone_notifications::Mode::Alert,
        });
        let power_context = (foreground, standby, child.as_ref().map(Child::id));
        if Some(power_context) != last_power_context || frame >= next_power_check {
            power_updates.submit(power_context);
            last_power_context = Some(power_context);
            next_power_check = frame + Duration::from_secs(1);
        }
        if standby || power_menu { gip_view.cancel_hold(); }
        if standby {
            update_frame.set(None);
            updates.take_restart(frame,false);
            let lit=preview_lit(preview_frame,*illuminated.lock().unwrap(),preview_until,frame);
            let keys=read_keys(&mut devices,None,false,true);
            if arrival || keys.iter().any(|&key| key!=116) {
                preview_until=Some(frame+Duration::from_secs(if vault.checking(){60}else{15}));
                lock_dirty=true;
                if lit && vault.checking() {
                    for key in keys.into_iter().filter(|&key|key!=116) {vault.key(key);}
                }
            }
            if let Some(until)=preview_until {
                if frame >= until {
                    vault.cancel_check();
                    display.submit(None);
                    preview_until=None;
                    preview_frame=None;
                } else if screen.gpu_released() && (preview_frame.is_none() || lock_dirty || frame>=preview_refresh) {
                    if vault.checking() {
                        vault.draw(&mut screen);
                    } else {
                        let battery=status.capacity.map(|n|format!("{n}%")).unwrap_or_default();
                        alerts.draw_locked(&mut screen,&clock::label(),&battery,false,lock_private,updates.lock_preview(),lock_error);
                    }
                    screen.present()?;
                    if screen.presented {
                        if preview_frame.is_none() || !lit {
                            preview_frame=Some(Instant::now());
                            display.submit(Some(settings.clone()));
                        }
                        preview_refresh=frame+Duration::from_secs(1);
                        lock_dirty=false;
                    }
                }
            }
            thread::sleep(Duration::from_millis(40));
            continue;
        }
        // Retry the first faults quickly. A valid handshake alone is
        // insufficient: wait for an actual completed GPU frame to recover.
        if screen.gpu_failed {
            screen.gpu_failed=false;
            gpu_failures=gpu_failures.saturating_add(1);
            gpu_retry=frame+gpu_backoff(gpu_failures);
            if gpu_failures == 4 { notifications.enqueue(GPU_WARNING); }
        }
        // The renderer lives on the system volume, independent of VIRTUA
        // being exported to a PC. Wait for readiness, not a fixed boot delay.
        let can_render = gpu_requested && screen.dashboard_ready && storage_status.ready
            && recent_selection.is_none() && paused.is_none() && usb_prompt.is_none()
            && !setup_required && !language_picker && child.is_none()
            && exit_pending.is_none() && launch_pending.is_none();
        if can_render && screen.gpu.is_none() && gpu_pending.is_none() && gpu_released && frame >= gpu_retry {
            if let Some(node)=lima_node(Path::new("/sys/class/drm"),Path::new("/dev/dri")) {
                let (tx,rx) = mpsc::channel();
                let (w,h) = (screen.width,screen.height);
                thread::spawn(move || { let _ = tx.send(Gpu::open(w,h,&node)); });
                gpu_pending = Some(rx);
            } else {
                // Driver registration is asynchronous during boot.
                gpu_retry=frame+Duration::from_millis(150);
            }
        }
        if let Some(rx) = &gpu_pending {
            match rx.try_recv() {
                Ok(Ok(gpu)) => {
                    if can_render {
                        screen.gpu = Some(gpu); gpu_retry=frame; screen.presented=false;
                        eprintln!("Diamond: Mali dashboard renderer active");
                    } else { screen.retiring = gpu.retire(); }
                    gpu_pending = None;
                }
                Ok(Err(error)) => {
                    eprintln!("Diamond: Mali startup: {error}");
                    let _=fs::write("/run/diamond-gpu-last-error",format!("Mali startup: {error}"));
                    gpu_pending = None;
                    screen.gpu_failed = true;
                }
                Err(mpsc::TryRecvError::Disconnected) => { gpu_pending = None; screen.gpu_failed = true; }
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        if games_visible { games.poll(); }
        if let Some(game) = &mut child {
            if let Some(deadline) = app_exiting {
                if Instant::now() >= deadline {
                    unsafe { kill(-(game.id() as c_int), 9); }
                }
            } else if let Some(control) = &mut app_control {
                if let Err(error) = control.poll() {
                    eprintln!("Diamond: application control polling: {error}");
                    unsafe { kill(-(game.id() as c_int), 9); }
                }
                let windows = active_identity.as_ref().is_some_and(|(_,args)| args.len()==2 && args[0]==Path::new("box86"));
                let startup = Duration::from_secs(if windows { 195 } else { 120 });
                let timeout = if control.ready { Duration::from_secs(30) } else { startup };
                if !control.suspended && (control.last_progress.elapsed() >= timeout ||
                    (!control.ready&&launch_splash.as_ref().is_some_and(|(_,start,_)|start.elapsed()>=startup))) {
                    eprintln!("Diamond: application renderer stalled; stopping process group");
                    launch_timed_out=!control.ready;
                    unsafe { kill(-(game.id() as c_int), 9); }
                }
            }
            match game.try_wait() {
                Ok(Some(status)) => {
                    if let Some(output)=active_output.take() {
                        use std::os::unix::process::ExitStatusExt;
                        output.exited(status.code().unwrap_or_else(|| 128+status.signal().unwrap_or(0)));
                    }
                    unsafe { kill(-(game.id() as c_int), 9); }
                    launch_timed_out |= status.code()==Some(124) && app_control.as_ref().is_some_and(|c|!c.ready);
                    notice = if launch_timed_out { "APPLICATION STARTUP TIMED OUT".into() } else if status.success() || app_exiting.is_some() { String::new() }
                    else if browser_running { eprintln!("Diamond: browser exited: {status}; config/browser.log"); "FIREFOX EXITED".into() }
                    else { eprintln!("Diamond: application exited: {status}"); "APPLICATION EXITED".into() };
                    if status.code()==Some(42) && app_exiting.is_none() && !power_menu &&
                        active_identity.as_ref().is_some_and(|(path,args)|path==Path::new(layout::app_runner()) &&
                            args.len()==1 && args.first().is_some_and(|a|a==Path::new("virtua"))) {
                        home=false;
                        take_library(&mut background, &mut games);
                        games.neogeo=diamond_j36::neogeo::library(layout::app_runner());
                        games.refresh();
                        notice.clear();
                    }
                    let retry = browser_running && app_control.as_ref().is_some_and(|c| c.ready)
                        && app_exiting.is_none() && !status.success() && !browser_start_retried
                        && !standby && !power_menu && paused.is_none() && exit_pending.is_none();
                    let retry_xbox=active_identity.as_ref().is_some_and(|(path,args)|path==Path::new(layout::app_runner())&&args.first().is_some_and(|a|a==Path::new("xbox")))
                        && app_control.as_ref().is_some_and(|c|!c.ready)&&!status.success()&&!xbox_start_retried&&!launch_timed_out
                        && app_exiting.is_none()&&!standby&&!power_menu&&paused.is_none()&&exit_pending.is_none();
                    if retry_xbox {
                        xbox_start_retried=true;
                        launch_pending=active_identity.clone();
                        launch_splash=None;
                        browser_retry_at=Instant::now()+Duration::from_secs(1);
                        notice.clear();
                        eprintln!("Diamond: Xbox exited before first frame; one clean retry: {status}");
                    }
                    if retry {
                        browser_start_retried = true;
                        launch_pending = active_identity.clone();
                        browser_retry_at = Instant::now() + Duration::from_secs(2);
                        notice.clear();
                        eprintln!("Diamond: retrying browser after abnormal exit: {status}");
                    }
                    if collection_child.is_some() && active_identity==collection_child {
                        if !status.success() && app_exiting.is_none() {
                            if let Some(index)=parked_index(&background,&collection) {
                                if let Some(parent)=&mut background[index].control {
                                    let _=parent.channel.write_all(if launch_timed_out {b"!T\n"} else {b"!E\n"});
                                }
                            }
                        }
                        collection_child=None;
                        collection_label=None;
                        if launch_pending.is_none() && exit_pending.is_none() && !standby && !power_menu &&
                            paused.is_none() && app_exiting.is_none() && parked_index(&background,&collection).is_some() {
                            launch_pending=Some(collection.clone());
                            launch_splash=None;
                            browser_retry_at=frame;
                        }
                    }
                    child = None;
                    active_identity = None;
                    native_volume_snapshot = None;
                    app_control = None;
                    app_exiting = None;
                    let _ = keys(&mut devices);
                    paused = None;
                    browser_keyboard = None;
                    browser_running = false;
                }
                Ok(None) => {},
                Err(error) => { eprintln!("Diamond: application: {error}"); notice = "APPLICATION ERROR".into(); unsafe { kill(-(game.id() as c_int), 9); } child = None; active_identity = None; native_volume_snapshot = None; app_control = None; app_exiting = None; paused = None; browser_keyboard = None; browser_running = false; let _ = keys(&mut devices); }
            }
        }
        if app_exiting.is_none() && !standby && !power_menu && paused.is_none() && !alerts.captures() {
            if let Some(control) = &mut app_control {
                if let Some(request) = control.keyboard_request.take() {
                    if request == b'H' {
                        if browser_keyboard.take().is_some() {
                            let _ = control.channel.write_all(b"O\n");
                            let _ = keys(&mut devices);
                        }
                    } else if browser_keyboard.is_none() {
                        let editor = keyboard::Keyboard::new(256, request == b'P');
                        if publish_keyboard(&mut screen, &editor, control).is_ok() {
                            browser_keyboard = Some((editor, !browser_running));
                            let _ = keys(&mut devices);
                        }
                    }
                }
            }
        }
        use AttachmentDialog::{Usb, Update, Sd};
        let other_modal = settings_modal || power_menu || standby || pairing.is_some() || paused.is_some() || browser_keyboard.is_some();
        let allow_dialog = !other_modal && !modal_was_open && exit_pending.is_none() && !updates.visible();
        modal_was_open = other_modal;
        let media_allowed = child.is_none() && (launch_pending.is_none() || dialog_backdrop.is_some()) && !storage_switching && !pad_controls;
        // A queued dialog can outlive the data link while VBUS stays high.
        let next = dialogs.0.iter().find(|(kind,_)| match kind {
            Usb => can_switch_usb && storage_status.mode == "standard",
            _ => media_allowed,
        });
        let usb_token = next.filter(|(kind,_)| *kind == Usb).map(|(_,token)| token);
        if usb_prompt.as_ref().is_some_and(|p| Some(&p.token) != usb_token) {
            if let Some(p)=usb_prompt.take() { p.restore(&mut screen,&child,&mut app_control,paused.is_none()); }
        }
        if next.is_none_or(|(kind,_)| *kind != Sd) { sd_prompt = None; }
        if usb_token.is_some() || next.is_none() || other_modal {
            if let Some(saved) = dialog_backdrop.take() { screen.pixels = saved; if !power_menu {alerts.draw(&mut screen);}
                screen.present()?; }
        }
        if allow_dialog && usb_prompt.is_none() && native_volume_snapshot.is_none() {
            if let Some(token) = usb_token.filter(|t| t.as_str() != usb_ack).cloned() {
                let suspend=child.is_some() && paused.is_none();
                if !suspend || signal_game(&child,&mut app_control,19) {
                    let external_frame = suspend || screen.gpu.is_some() || screen.retiring.is_some();
                    screen.retire_gpu();
                    let mut snapshot=screen.pixels.clone();
                    if external_frame { let _=screen.file.read_exact_at(&mut snapshot,0); }
                    let _ = keys(&mut devices);
                    usb_prompt=Some(UsbPrompt {token,selected:0,snapshot,
                        suspended:if suspend {child.as_ref().map(Child::id)} else {None}});
                }
            }
        }
        if let Some(prompt)=usb_prompt.as_mut().filter(|_|!other_modal && exit_pending.is_none() && !updates.visible()) {
            let mut dismiss=false;
            let alert_keys=alerts.captures();
            for key in keys(&mut devices) {
                idle_lock.activity(frame);
                if alert_keys {alerts.key(key,Instant::now());continue;}
                match key {
                    103|105=>prompt.selected=(prompt.selected+shared_dashboard::USB_MODES.len()-1)%shared_dashboard::USB_MODES.len(),
                    106|108=>prompt.selected=(prompt.selected+1)%shared_dashboard::USB_MODES.len(),
                    1|0x131|28|0x130|0x13b=>{
                        let mode=if matches!(key, 1|0x131) { shared_dashboard::UsbMode::Standard }
                                 else { shared_dashboard::USB_MODES[prompt.selected] };
                        if mode==shared_dashboard::UsbMode::Gamepad && !Path::new("/usb/system/bin/gamepad-usb").is_file() {continue;}
                        let request=format!("{} {}",prompt.token.trim(),mode.request(settings.gamepad_protocol));
                        if fs::write("/storage-mode-request.tmp",request).and_then(|_|fs::rename("/storage-mode-request.tmp",layout::MODE_REQUEST)).is_ok() { dismiss=true; }
                    }
                    _=>{}
                }
                if dismiss {break;}
            }
            if dismiss {
                let prompt=usb_prompt.take().unwrap();
                dialogs.0.retain(|(kind,_)| *kind != Usb);
                usb_ack=prompt.token.clone();
                let _=fs::write(layout::USB_SEEN,&usb_ack);
                prompt.restore(&mut screen,&child,&mut app_control,paused.is_none());
            } else {
                prompt.draw(&mut screen);
                if !power_menu {alerts.draw(&mut screen);}
                screen.present()?;
            }
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if allow_dialog && media_allowed {
            if let Some((kind,offer)) = next.filter(|(k,_)| *k != Usb) {
                if dialog_backdrop.is_none() {
                    dialog_backdrop = Some(screen.pixels.clone());
                    let _ = keys(&mut devices);
                }
                screen.pixels.copy_from_slice(dialog_backdrop.as_ref().unwrap());
                if *kind == Sd && sd_prompt.as_ref().is_none_or(|(id,_)| id != offer) {
                    sd_prompt = Some((offer.clone(),false));
                }
            }
            if let Some((_,update_offer)) = next.filter(|(kind,_)| *kind == Update) {
                let signed=update_offer.split_once(' ').filter(|(id,_)| id.len()==64 && id.bytes().all(|b|b.is_ascii_hexdigit()));
                let alert_keys=alerts.captures();
                for key in keys(&mut devices) {
                    idle_lock.activity(frame);
                    if alert_keys {alerts.key(key,Instant::now());continue;}
                    match key {
                        1|0x131=>update_seen=update_offer.clone(),
                        28|0x130 if signed.is_some() && Path::new(layout::PREFS_READY).is_file()=>{
                            let path=Path::new(layout::PREFS).join(layout::UPDATE_PENDING);
                            let temp=path.with_extension("tmp");
                            if fs::write(&temp,signed.unwrap().0)
                                .and_then(|_|std::fs::File::open(&temp)?.sync_all())
                                .and_then(|_|fs::rename(temp,path))
                                .and_then(|_|std::fs::File::open(layout::PREFS)?.sync_all()).is_ok() {
                                power_requested=Some(73);
                            } else { notice="UPDATE REQUEST FAILED".into();update_seen=update_offer.clone(); }
                        }
                        _=>{}
                    }
                }
                if &update_seen == update_offer {
                    dialogs.0.retain(|(kind,_)| *kind != Update);
                    screen.pixels = dialog_backdrop.take().unwrap();
                    if !power_menu {alerts.draw(&mut screen);}
                screen.present()?;
                    continue;
                }
                let x=(screen.width as i32-420)/2;
                let y=(screen.height as i32-126)/2;
                screen.rounded_gradient(x,y,420,126,14,0x33383c,0x171a1c);
                screen.text(x+16,y+15,"PENDRIVE UPDATE",2,0xffffff);
                screen.text(x+16,y+55,signed.map_or("INVALID UPDATE SIGNATURE",|(_,v)|v),2,0xffffff);
                screen.text(x+16,y+95,if signed.is_none() {"B DISMISS"} else {"A RESTART AND INSTALL   B CANCEL"},1,0xffffff);
                if !power_menu {alerts.draw(&mut screen);}
                screen.present()?;
                thread::sleep(Duration::from_millis(32));
                continue;
            }
            if let Some((id, confirm)) = &mut sd_prompt {
                let mut dismissed = false;
                let alert_keys=alerts.captures();
                for key in keys(&mut devices) {
                    idle_lock.activity(frame);
                    if alert_keys {alerts.key(key,Instant::now());continue;}
                    match key {
                        1 | 0x131 => dismissed = true,
                        28 | 0x130 if !*confirm => *confirm = true,
                        0x134 if *confirm => {
                            if fs::read_to_string(layout::SD_OFFER).as_deref().ok() == Some(id.as_str()) {
                                dismissed = fs::write("/run/diamond-sd-initialize.tmp", id.as_bytes())
                                    .and_then(|_| fs::rename("/run/diamond-sd-initialize.tmp", layout::SD_INITIALIZE)).is_ok();
                            }
                        }
                        _ => continue,
                    }
                    break;
                }
                let w = (screen.width as i32 - 16).min(450);
                let x = (screen.width as i32 - w) / 2;
                let y = (screen.height as i32 - 152) / 2;
                screen.rounded_gradient(x,y,w,152,16,0x33383c,0x171a1c);
                screen.text(x+16,y+14,if *confirm { "ERASE ENTIRE SD CARD?" } else { "INITIALIZE ENTIRE SD CARD?" },2,0xffffff);
                let (identity, label) = id.split_once('\n').unwrap_or(("", "SD card"));
                let card = identity.split_whitespace().nth(3).and_then(|s| s.parse().ok()).unwrap_or(0);
                screen.text_case(x+16,y+44,fit_text(label,2,w-32),2,0xffffff);
                let capacity = |sectors:u64| {
                    let bytes = sectors.saturating_mul(512);
                    if bytes >= 1_000_000_000 { format!("{:.1} GB", bytes as f64 / 1e9) }
                    else { format!("{} MB", bytes / 1_000_000) }
                };
                let detail = format!("Entire card  {}", capacity(card));
                screen.text_case(x+16,y+70,&detail,1,0xffffff);
                screen.text(x+16,y+92,if *confirm { "ALL PARTITIONS AND FILES WILL BE ERASED." } else { "INITIALIZATION WIPES ALL PARTITIONS AND FILES." },1,0xf2f5f3);
                screen.text(x+16,y+119,if *confirm { "Y WIPE ENTIRE CARD   B CANCEL" } else { "A CONTINUE   B KEEP FILES" },1,0xffffff);
                if dismissed {
                    sd_seen = id.clone();
                    sd_prompt = None;
                    dialogs.0.retain(|(kind,_)| *kind != Sd);
                    screen.pixels = dialog_backdrop.take().unwrap();
                }
                if !power_menu {alerts.draw(&mut screen);}
                screen.present()?;
                thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
                continue;
            }
        }
        let update_open=updates.visible() && !power_menu && !standby && exit_pending.is_none()
            && !alerts.visible() && !setup_required && !calibration && !vault.checking()
            && !storage_status.switching && notifications.sd_erase_percent.is_none();
        let foreground=child.is_some() && paused.is_none() && !power_menu && !standby && exit_pending.is_none();
        if foreground {
            if let Some(control)=&mut app_control {
                let _=control.poll();
                if let Err(error)=control.notification(&mut screen,&mut alerts,update_open.then_some(&updates)) {
                    if error.kind()!=io::ErrorKind::NotFound {eprintln!("Diamond notification presentation unavailable: {error}");}
                }
            }
        }
        // Direct framebuffer clients have no runner to composite the card.
        // Use the same pause/snapshot handoff as the native volume overlay.
        if foreground && (update_open || alerts.visible()) && native_volume_snapshot.is_none()
            && app_control.as_ref().is_none_or(|c|c.ready && c.notification.runner.is_none())
            && signal_game(&child,&mut app_control,19) {
            let mut snapshot=vec![0;screen.pixels.len()];
            let _=screen.file.read_exact_at(&mut snapshot,0);
            native_volume_snapshot=Some(snapshot);
        }
        let gip = pad_controls && !setup_required && pad_mode==Some("gip") && !power_menu && exit_pending.is_none();
        if gip { gip_view.discover(frame,&devices); }
        let app_owns_keyboard = child.is_some() && app_control.as_ref().is_none_or(|c|c.ready) && paused.is_none()
            && !power_menu && pairing.is_none() && !standby
            && !alerts.captures() && !update_open;
        let mut pressed=read_keys(&mut devices,gip.then_some(&mut gip_view),app_owns_keyboard,vault_visible || pairing.is_some());
        let selecting_games=games_visible && !power_menu && !standby && !pad_controls && !vault_visible
            && recent_selection.is_none() && pairing.is_none() && !alerts.captures() && !wifi.active();
        let selecting_apps = (recent_selection.is_some() || paused.as_ref().is_some_and(|c|c.expanding.is_none()))
            && !power_menu && !standby && pairing.is_none() && !alerts.captures();
        pressed.extend(devices.iter_mut().filter_map(|d|d.navigation.step(selecting_games || selecting_apps,frame)));
        if gip && !storage_switching && gip_view.update(Instant::now(),&devices) {
            mode_pending=Some("pc");
        }
        let alert_keys=!power_menu && !vault.checking() && alerts.captures();
        for key in pressed {
            idle_lock.activity(frame);
            if update_open && !matches!(key,114|115|116) {
                updates.key(key);
                continue;
            }
            if alert_keys&&!matches!(key,114|115) {
                if child.is_none()||paused.is_some()||native_volume_snapshot.is_some()||app_control.as_ref().is_some_and(|control|control.notification.captured && control.notification.revision==Some(OverlayRevision::Alert(alerts.revision()))) {alerts.key(key,Instant::now());}
                continue;
            }
            if vault_visible && !matches!(key,114|115|116) {
                vault.key(key);
                continue;
            }
            if key == KEY_MANAGE_APP && browser_keyboard.take().is_some() {
                if let Some(control) = &mut app_control { let _ = control.channel.write_all(b"O\n"); }
            }
            let key = if key == KEY_MANAGE_APP { 0x13c } else if key == 15 {
                if child.is_some() || launch_pending.is_some() || recent_selection.is_some() || games_visible || paused.is_some() ||
                    (home && !settings_open && browsing.is_none() && !background.is_empty()) { 0x13c } else { 0x134 }
            } else { key };
            if matches!(key,114|115) && !standby && exit_pending.is_none() && app_exiting.is_none() {
                settings.volume = if key == 114 { settings.volume.saturating_sub(1) } else { (settings.volume+1).min(6) };
                settings.muted = settings.volume == 0;
                audio.submit((settings.clone(), jack));
                if !setup_required { generation += 1; save.submit(generation, &settings); }
                overlay_until = Instant::now() + Duration::from_secs(2);
                if let Some(control) = &mut app_control {
                    let level = if settings.muted { 0 } else { settings.volume };
                    let _ = control.channel.write_all(format!("V{level}\n").as_bytes());
                } else if child.is_some() && native_volume_snapshot.is_none() && paused.is_none() && !power_menu {
                    if signal_game(&child, &mut app_control, 19) {
                        let mut snapshot = vec![0; screen.pixels.len()];
                        let _ = screen.file.read_exact_at(&mut snapshot, 0);
                        native_volume_snapshot = Some(snapshot);
                    }
                }
                continue;
            }
            if pad_controls && !setup_required && !standby && !power_menu && exit_pending.is_none() {
                if !gip && matches!(key,0x13c|88) {
                    pad_controls = false;
                    settings_open = true;
                    setting_row = 5;
                }
                continue;
            }
            if pairing.is_some() && !standby && !power_menu && exit_pending.is_none() {
                let answer=match key { 0x134|21 => Some("allow"), 1|0x131 => Some("deny"), _=>None };
                if let (Some(answer),Some(socket))=(answer,&debug_launcher) {
                    if let Some(p)=pairing.take() { let _=socket.send_to(answer.as_bytes(),p.peer); }
                }
                continue;
            }
            if exit_pending.is_some() || app_exiting.is_some() { continue; }
            if child.is_none() && launch_pending.is_some() && paused.is_none() && !power_menu && !matches!(key,0x13c|88) { continue; }
            if child.is_none() && launch_pending.is_none() && !settings.muted && settings.volume > 0 && cue.is_none()
                && Path::new("/audio-ready").exists() && last_cue.elapsed() > Duration::from_millis(90) {
                let sound = match key {
                    103|108|105|106 => Some("move"),
                    28|0x130|0x13b if !home && !settings_open && !setup_required && !games.entries.is_empty() => Some("launch"),
                    28|0x130|0x13b => Some("select"),
                    1|0x131 => Some("back"),
                    _ => None,
                };
                if let Some(sound) = sound {
                    cue = Some(SoundCue::play(sound));
                    last_cue = Instant::now();
                }
            }
            if power_menu {
                match key {
                    103 => power_row = power_row.saturating_sub(1),
                    108 => power_row = (power_row+1).min(2),
                    1|0x131 => { power_menu = false; if paused.is_none() && browser_keyboard.is_none() { signal_game(&child,&mut app_control,18); } },
                    28|0x130 => {
                        if power_row < 2 {
                            power_menu = false;
                            power_requested = Some(72+power_row as i32);
                        } else {
                            sleep_requested = true;
                        }
                        break;
                    }
                    _ => {}
                }
                continue;
            }
            if child.is_some() || launch_pending.is_some() || paused.is_some() {
                if let Some((editor,url)) = &mut browser_keyboard {
                    let (outcome, input) = if matches!(key,0x13c|88) { (keyboard::Outcome::Cancel, None) } else { editor.inline_key(key) };
                    if let Some(control) = &mut app_control {
                        if let Some(input) = input { let _ = control.channel.write_all(input.as_bytes()); }
                        if matches!(outcome, keyboard::Outcome::Editing) {
                            let _ = publish_keyboard(&mut screen, editor, control);
                        } else {
                            let _ = control.channel.write_all(if *url && matches!(outcome, keyboard::Outcome::Done) { b"O\nE\n" } else { b"O\n" });
                            control.keyboard_request = None;
                        }
                    }
                    if !matches!(outcome, keyboard::Outcome::Editing) { browser_keyboard = None; break; }
                } else if let Some(card) = &mut paused {
                    if card.expanding.is_some() { continue; }
                    let index = card.focus(&background);
                    let switching = matches!(key,28|0x130|0x13b) && index < background.len();
                    let resume = switching.then(||background[index].identity.clone());
                    if switching && requires_sd(&background[index].identity) && !sd_apps_ready() {
                        notice = "SD CARD NOT READY".into();
                        continue;
                    }
                    match key {
                        103|105|106|108 => card.navigate(&background,matches!(key,106|108)),
                        0x133 if index < background.len() => {
                            background.remove(index);
                            card.selected=background.get(index).map(|app|app.identity.clone());
                        }
                        28|0x130|0x13b if !switching => {
                            card.expand(card.current_bounds(screen.width as i32,screen.height as i32,&background));
                            break;
                        }
                        0x13c|88|1|0x131|0x133|28|0x130|0x13b => {
                            if child.is_none() && launch_pending.is_none() {
                                if key == 0x133 {
                                    games = FileBrowser::at(library::GAMES);
                                } else {
                                    if !switching && background.len() >= BACKGROUND_LIMIT { background.remove(0); }
                                    park_task(&mut background, BackgroundApp::park_library(&mut games, card));
                                }
                                paused = None;
                            } else if child.is_none() {
                                launch_pending=None;
                                if let Some(log)=pending_output.take() { log.failed(&io::Error::new(io::ErrorKind::Interrupted,"Launch cancelled")); }
                                active_identity=None;
                                paused=None;
                            } else if key!=0x133 && !active_identity.as_ref().is_some_and(camera_identity) {
                                if let Some(identity)=active_identity.take() {
                                    // The pending resume takes its slot back on the next pass.
                                    if !switching && background.len()>=BACKGROUND_LIMIT {background.remove(0);}
                                    park_task(&mut background, BackgroundApp { library: None, label: Default::default(), snapshot:Some(diamond_j36::hyper64::Frame::park(card.snapshot.clone(), screen.gpu.is_some())),
                                        output:active_output.take(),identity,child:child.take(),control:app_control.take() });
                                    paused=None;
                                    browser_running=false;
                                    browser_keyboard=None;
                                    let _=keys(&mut devices);
                                } else {
                                    app_exiting=child.as_ref().map(|child|request_foreground_exit(child,&mut app_control));
                                }
                            } else {
                                app_exiting=child.as_ref().map(|child|request_foreground_exit(child,&mut app_control));
                            }
                            if let Some(resume)=resume {
                                recent_selection=parked_index(&background,&resume);
                                launch_pending=Some(resume);
                                browser_start_retried=false;
                                browser_retry_at=Instant::now();
                            }
                            home=true;
                            home_selected=0;
                            browsing=None;
                            settings_open=false;
                            break;
                        }
                        _=>{}
                    }
                } else if (browser_running && matches!(key,0x133|0x134)) ||
                    (key == keyboard::HELD_SHIFT && active_identity.as_ref().is_some_and(|(path, args)|
                        path == Path::new(layout::app_runner()) && args.len() == 2 &&
                        matches!(args[0].to_str(),Some("android" | "box86")))) {
                    if let Some(control) = &mut app_control {
                        let editor = keyboard::Keyboard::new(256,false);
                        if publish_keyboard(&mut screen, &editor, control).is_ok() {
                            if key == 0x134 { let _ = control.channel.write_all(b"F\n"); }
                            browser_keyboard = Some((editor,!browser_running || key==0x134));
                        }
                    }
                    break;
                } else if matches!(key,0x13c|88) {
                    if !signal_game(&child,&mut app_control,19) { break; }
                    paused = Some(if let Some(snapshot) = native_volume_snapshot.take() {
                        AppPreview::from_pixels(Arc::new(snapshot))
                    } else { AppPreview::new(&screen) });
                    if !settings.muted && settings.volume > 0 && cue.is_none() {
                        cue = Some(SoundCue::play("pause"));
                    }
                    break;
                }
                continue;
            }
            if language_picker {
                match key {
                    105 => language_selected = (language_selected+8)%9,
                    106 => language_selected = (language_selected+1)%9,
                    103 => language_selected = (language_selected+6)%9,
                    108 => language_selected = (language_selected+3)%9,
                    28|0x130 => {
                        settings.language = Some(language_selected);
                        localization::set(language_selected);
                        splash_locale.submit(language_selected);
                        settings.clock_configured |= clock::now().is_some();
                        generation += 1;
                        save.submit(generation, &settings);
                        language_picker = false;
                        if setup_required && !settings.clock_configured {
                            clock_editor = Some((clock::now().unwrap_or([2020,1,1,0,0]),0));
                        } else if setup_required {
                            setup_required = false;
                            settings_completion = Some(generation);
                        } else {
                            settings_dirty = true;
                        }
                    },
                    1|0x131 if !setup_required => language_picker = false,
                    _ => {}
                }
                continue;
            }
            if wifi.active() { wifi.key(key); continue; }
            if let Some(selected) = &mut recent_selection {
                match key {
                    103 | 105 => *selected = selected.saturating_sub(1),
                    108 | 106 => *selected = (*selected+1).min(background.len().saturating_sub(1)),
                    28 | 0x130 | 0x13b => if let Some(app) = background.get(*selected) {
                        if requires_sd(&app.identity) && !sd_apps_ready() {
                            notice = "SD CARD NOT READY".into();
                            continue;
                        }
                        browser_start_retried = false;
                        browser_retry_at = Instant::now();
                        launch_pending = Some(app.identity.clone());
                        screen.retire_gpu();
                        break;
                    },
                    0x133 => if *selected < background.len() { background.remove(*selected); },
                    0x13c | 88 | 1 | 0x131 => recent_selection = None,
                    _ => {},
                }
                continue;
            }
            if key == 0x134 && mode_pending.is_none() && !setup_required && clock_editor.is_none() && !calibration
                && browsing.as_ref().is_none_or(|browser| browser.media || (pc_mode && browser.directory == browser.root)) {
                if let Some(action) = notifications.take_action() {
                    match action {
                        NoticeAction::Dismiss => {},
                        NoticeAction::Save => { generation += 1; save.submit(generation, &settings); notice.clear(); },
                        NoticeAction::Clock => { clock_editor = Some((clock::now().unwrap_or([2020,1,1,0,0]),0)); },
                        NoticeAction::Storage => { settings_open = false; device_info_open = false; home = true; browsing = Some(FileBrowser::new(false)); },

                    }
                    continue;
                }
            }
            if let Some((value, field)) = &mut clock_editor {
                if clock_busy { continue; }
                match key {
                    105 => *field = field.saturating_sub(1),
                    106 => *field = (*field+1).min(4),
                    103|108 => {
                        let (lo,hi) = match *field { 0 => (2020,2095), 1 => (1,12), 2 => (1,clock::days_in_month(value[0],value[1])), 3 => (0,23), _ => (0,59) };
                        value[*field] = if key == 103 { if value[*field] == hi {lo} else {value[*field]+1} } else if value[*field] == lo {hi} else {value[*field]-1};
                        value[2] = value[2].min(clock::days_in_month(value[0],value[1]));
                    }
                    28|0x130 => { clock_service.submit(*value); clock_busy = true; }
                    1|0x131 if !setup_required => clock_editor = None,
                    _ => {}
                }
                continue;
            }
            if setup_required { continue; }
            if calibration {
                if matches!(key, 28 | 0x130) {
                    calibration_service.submit(());
                    notice = "RECENTERING".into();
                    calibration = false;
                } else if matches!(key, 1 | 0x131) { calibration = false; }
                continue;
            }
            if device_info_open {
                match key {
                    103 => info_scroll = info_scroll.saturating_sub(1),
                    108 => info_scroll = (info_scroll+1).min(info_rows.len().saturating_sub(1)),
                    1|0x131|0x13c|88 => device_info_open = false,
                    _ => {}
                }
                continue;
            }
            if let Some(menu)=restore_menu.as_mut() {
                match key {
                    103|105|106|108 => if menu.step==0 {
                        let choices=[ResetScope::Settings,ResetScope::Device,ResetScope::Pairings];
                        menu.scope=choices[(menu.scope as usize + if matches!(key,103|105){2}else{1})%3];
                    } else { menu.confirm=!menu.confirm; },
                    1|0x131|0x13c => { restore_menu=None; }
                    28|0x130 => {
                        if menu.step>0 && !menu.confirm { restore_menu=None; }
                        else if menu.scope==ResetScope::Pairings && menu.step==1 {
                            restore_menu=None;
                            notice=match debug_pairings::revoke_all() {
                                Ok(true)=>"DEBUG PAIRINGS REVOKED",
                                Ok(false)=>"TEMPORARY PAIRINGS REVOKED. STORAGE OFFLINE",
                                Err(_)=>"COULD NOT REVOKE ALL PAIRINGS",
                            }.into();
                        }
                        else if menu.step<2 { menu.step+=1; menu.confirm=false; }
                        else {
                            let device=menu.scope==ResetScope::Device;
                            restore_menu=None;
                            if device {
                                match preferences::request_factory_reset() {
                                    Ok(()) => { power_requested=Some(73); break; },
                                    Err(err) => { eprintln!("Diamond: factory reset: {err}"); notice="DEVICE RESET UNAVAILABLE".into(); }
                                }
                            } else {
                                let clock_configured=settings.clock_configured;
                                settings=Settings::from_fields(&Fields::new());
                                settings.clock_configured=clock_configured;
                                settings.language=Some(0);
                                language_selected=0;
                                localization::set(0);
                                splash_locale.submit(0);
                                screen.light=settings.light;
                                audio.submit((settings.clone(),jack));
                                display.submit(Some(settings.clone()));
                                generation+=1;
                                save.changes.pending.extend(settings.fields());
                                save.submit(generation,&settings);
                                settings_completion=Some(generation);
                            }
                        }
                    },
                    _=>{},
                }
                continue;
            }
            if settings_open {
                use shared_dashboard::Setting as S;
                if let Some(direction) = shared_dashboard::SettingDirection::from_key(key) {
                    setting_row = shared_dashboard::settings_move(setting_row, direction);
                    continue;
                }
                let setting = S::at(setting_row).unwrap_or(S::Volume);
                let mut changed = false;
                match key {
                    1|0x131|0x13c|88 => {
                        settings_open = false;
                        if settings_dirty {
                            settings_dirty = false;
                            settings_completion = Some(generation);
                        }
                    },
                    28|0x130|0x133 => {
                        let up = key != 0x133;
                        if !up && !setting.adjustable() { continue; }
                        match setting {
                            S::HiddenItems => { settings.show_hidden = !settings.show_hidden; changed = true; }
                            S::Volume => { settings.volume = if up {(settings.volume+1).min(6)} else {settings.volume.saturating_sub(1)}; settings.muted = settings.volume == 0; changed = true; }
                            S::Theme => { settings.light = !settings.light; screen.light = settings.light; changed = true; }
                            S::AudioOutput => {
                                if settings.auto_audio { settings.auto_audio = false; settings.speaker = true; }
                                else if settings.speaker { settings.speaker = false; }
                                else { settings.auto_audio = true; settings.speaker = true; }
                                changed = true;
                            }
                            S::Brightness => { settings.brightness = if up {(settings.brightness+5).min(100)} else {settings.brightness.saturating_sub(5).max(5)}; changed = true; }
                            S::Input => calibration = true,
                            S::Usb => {
                                if can_switch_usb {
                                    mode_pending = Some(if debug_selected { "debug-off" } else { "debug-on" });
                                } else {
                                    notice = "USB DEBUG IS UNAVAILABLE IN THIS BOOT".into();
                                }
                            }
                            S::GamepadProtocol => { settings.gamepad_protocol=settings.gamepad_protocol.next(); changed=true; }
                            S::Wifi => if matches!(key,28|0x130) { wifi.open(); },
                            S::DateTime => if matches!(key,28|0x130) { clock_editor = Some((clock::now().unwrap_or([2020,1,1,0,0]),0)); },
                            S::DeviceInfo => { device_info_open = true; info_scroll = 0; next_info = Instant::now(); },
                            S::Language => { language_picker = true; language_selected = settings.language.unwrap_or(0); },
                            S::WarmBoot => { settings.warm_boot = !settings.warm_boot; changed = true; },
                            S::Power => { power_menu = true; power_row = 0; },
                            S::Recovery => restore_menu = Some(RestoreMenu::new()),
                            S::AutoLock => { settings.auto_lock.step(up); changed = true; }
                            S::PasscodeLock => {
                                if settings.passcode_lock && native_panel::enrolled() {
                                    vault.verify(native_panel::Purpose::Disable,screen.width,screen.height);
                                } else {
                                    settings.passcode_lock = !settings.passcode_lock;
                                    changed = true;
                                }
                            }
                            S::Notifications => { alerts.toggle_mode();settings.notification_mode=alerts.mode();changed=true; },
                        }
                    }
                    _ => {}
                }
                if changed {
                    settings_dirty = true;
                    if setting == S::Brightness { display.submit(Some(settings.clone())); }
                    else if matches!(setting, S::Volume|S::AudioOutput) { audio.submit((settings.clone(), jack)); }
                    generation += 1; save.submit(generation, &settings);
                    if matches!(setting, S::Volume|S::AudioOutput) { overlay_until = Instant::now()+Duration::from_secs(2); }
                }
                continue;
            }
            if let Some(browser) = &mut browsing {
                if storage_switching { browser.menu = None; }
                if browser.menu.is_some() {
                    if let Some(message) = browser.menu_key(key, &mut notifications) { notice = message.into(); }
                    continue;
                }
                match key {
                    103 => browser.selected = browser.selected.saturating_sub(1),
                    108 => browser.selected = (browser.selected+1).min(browser.entries.len().saturating_sub(1)),
                    1|0x131 => if !browser.back() { browsing = None; },
                    0x134 if !notifications.file_busy() && !storage_switching && !browser.media && (local_ready || !browser.directory.starts_with("/storage/Library")) => {
                        if !browser.commands().is_empty() { browser.menu = Some(FileMenu::Commands(0)); }
                    }
                    28|0x130|0x13b => {
                        if !local_ready && !image_browsable() && (browser.entries.get(browser.selected).is_some_and(|(p,_)| p.starts_with("/share")) || browser.directory.starts_with("/storage/Library")
                            || browser.entries.get(browser.selected).is_some_and(|(p,_)| p == Path::new("/storage/Library"))) {
                            notice = "LOCAL STORAGE UNAVAILABLE".into();
                        } else if let Some((path,is_dir)) = browser.entries.get(browser.selected).cloned() {
                            if is_dir { browser.enter(path); }
                            else if let Some(action)=browser.archive_row(&path,is_dir,local_ready,pc_mode) {
                                match action {
                                    shared_dashboard::ArchiveRow::ReadOnly => notice="ARCHIVE LOCATION IS READ-ONLY".into(),
                                    shared_dashboard::ArchiveRow::Extract if storage_switching || notifications.file_busy() => {
                                        notice="ANOTHER FILE OPERATION IS RUNNING".into();
                                    },
                                    shared_dashboard::ArchiveRow::Extract => notifications.archives.start(&path,frame),
                                }
                            }
                            else if browser.media {
                                screen.retire_gpu();
                                launch_pending = Some((PathBuf::from(layout::app_runner()),vec![PathBuf::from("media"),path]));
                            }
                        }
                    }
                    _ => {}
                }
                continue;
            }
            if let Some(shortcut) = dashboard_shortcut(key, home, background.len()) {
                match shortcut {
                    DashboardShortcut::Settings => {
                        settings_open = true;
                        if home { setting_row = 0; } else { notice.clear(); }
                    }
                    DashboardShortcut::Recent(index) => recent_selection = Some(index),
                    DashboardShortcut::PreviewLibrary => {
                        paused = Some(AppPreview::library(&mut screen, &games, &status));
                        notice.clear();
                        if !settings.muted && settings.volume > 0 && cue.is_none() {
                            cue = Some(SoundCue::play("pause"));
                        }
                    }
                }
                break;
            }
            if home {
                match key {
                    105|103 => home_selected = (home_selected+home_tiles.len()-1)%home_tiles.len(),
                    106|108 => home_selected = (home_selected+1)%home_tiles.len(),
                    28|0x130|0x13b => match home_tiles[home_selected] {
                        0 if std::env::var("DIAMOND_MEDIA").as_deref()==Ok("FLASH") => {
                            home = false;
                            take_library(&mut background, &mut games);
                            games.neogeo = diamond_j36::neogeo::library(layout::app_runner());
                            games.refresh();
                        },
                        1 => browsing = Some(FileBrowser::new(true)),
                        4 => {
                            if std::env::var("DIAMOND_MEDIA").as_deref() == Ok("FLASH") {
                                notice = "INTERNAL APPS OFFLINE".into();
                            } else {
                                let _=fs::write("/app-gpu-request","1");
                                screen.retire_gpu();
                                browser_start_retried = false;
                                xbox_start_retried=false;
                                browser_retry_at = Instant::now();
                                launch_pending = Some((PathBuf::from(layout::app_runner()),vec![PathBuf::from("xbox")]));
                            }
                        }
                        2 => browsing = Some(FileBrowser::new(false)),
                        0 | 7 | 8 => {
                            if std::env::var("DIAMOND_MEDIA").as_deref() == Ok("FLASH") {
                                notice = "INTERNAL APPS OFFLINE".into();
                            } else if !sd_apps_ready() {
                                notice = "SD CARD NOT READY".into();
                            } else {
                                screen.retire_gpu();
                                launch_pending = Some((PathBuf::from(layout::app_runner()),vec![PathBuf::from(match home_tiles[home_selected] {0=>"virtua",7=>"android",_=>"box86"})]));
                            }
                        },
                        12 => {
                            if !vault.open(screen.width, screen.height) {
                                notice = "VAULT NEEDS THE APPS IMAGE".into();
                            }
                        }
                        9 | 10 | 11 => {
                            if std::env::var("DIAMOND_MEDIA").as_deref() == Ok("FLASH") {
                                notice = "INTERNAL APPS OFFLINE".into();
                            } else if home_tiles[home_selected] != 11 && !sd_apps_ready() {
                                notice = "SD CARD NOT READY".into();
                            } else {
                                screen.retire_gpu();
                                launch_pending = Some((PathBuf::from(layout::app_runner()),vec![PathBuf::from(match home_tiles[home_selected] {10=>"neogeo",11=>"books",_=>"camera"})]));
                            }
                        },
                        _ => { settings_open = true; setting_row = 0; },
                    },
                    _ => {}
                }
                continue;
            }
            match key {
                103|105|106|108 => games.selected=shared_dashboard::GameGrid::new(screen.width as i32,screen.height as i32)
                    .navigate(games.selected,games.entries.len(),key),
                28|0x130|0x13b => if let Some((path,dir))=games.entries.get(games.selected).cloned() {
                    if dir { games.enter(path); }
                    else if games.neogeo.contains_key(&path) {
                        screen.retire_gpu();
                        launch_pending=Some((PathBuf::from(layout::app_runner()),
                            vec![PathBuf::from("neogeo"),PathBuf::from(path.file_name().unwrap())]));
                    }
                    else {
                        match game_launch(path) {
                            Ok(identity) => {
                                screen.retire_gpu();
                                launch_pending = Some(identity);
                            }
                            Err(_) => notice = "APPLICATION UNAVAILABLE".into(),
                        }
                    }
                },
                1|0x131 => { if !games.back() { home=true; } notice.clear(); },
                _=>{},
            }
        }
        // Drain the current input batch before committing to restart. Neither
        // a stale runner ACK nor an obscured dashboard prompt counts as visible.
        let runner=foreground && app_control.as_ref().is_some_and(|c|c.notification.runner.is_some() && c.ready);
        let presented=if !update_open || standby || power_menu || power_requested.is_some() {
            update_frame.set(None);
            false
        } else if runner {
            update_frame.set(None);
            app_control.as_ref().is_some_and(|c| c.notification.update_visible(OverlayRevision::Update(updates.revision())))
        } else {
            update_frame.get().is_some_and(|(rev,at)| rev==updates.revision() && at.elapsed()<Duration::from_secs(1))
        };
        if updates.take_restart(Instant::now(),presented) {power_requested=Some(73);}
        // The next iteration takes ownership of shutdown. Do not present
        // the underlying dashboard or app after dismissing the power menu.
        if sleep_requested || (power_requested.is_some() && exit_pending.is_none()) { continue; }
        if child.is_none() || standby || paused.is_some() || power_menu || native_volume_snapshot.is_some() {
            native_display = None;
        } else if let Some(watch) = native_display.as_mut() {
            let mut events = [0u8;256];
            if !matches!(watch.read(&mut events),Err(error) if error.kind()==io::ErrorKind::WouldBlock) {
                native_display = None;
            }
        }
        if child.is_none()&&launch_pending.is_some()&&paused.is_none()&&
            launch_splash.as_ref().is_some_and(|(_,start,_)|start.elapsed()>=Duration::from_secs(90)) {
            launch_pending=None;launch_splash=None;active_identity=None;
            if let Some(log)=pending_output.take() { log.failed(&io::Error::new(io::ErrorKind::TimedOut,"Launch timed out")); }
            notice="APPLICATION STARTUP TIMED OUT".into();home=true;
        }
        // All dashboard-owned surfaces finish in the same order, including
        // full-screen native panels and the paired-device dialog.
        let present_ui=|screen:&mut Screen| -> io::Result<()> {
            if power_menu {power_overlay(screen,power_row,false)?;}
            if Instant::now()<overlay_until {volume_overlay(screen,&settings,false)?;}
            if update_open {updates.draw(screen);}
            screen.present()?;
            if update_open && screen.presented {
                update_frame.set(Some((updates.revision(),Instant::now())));
            }
            Ok(())
        };
        // Input queues a selection one frame before the launch loop runs.
        // Keep the selected card on screen through the GPU handoff. If its
        // child exits meanwhile, the next pass can still start it normally.
        if child.is_none() && !power_menu && exit_pending.is_none() &&
            launch_pending.as_ref().and_then(|id| parked_index(&background,id)).is_some() {
            launch_splash=None;
            thread::sleep(Duration::from_millis(16).saturating_sub(frame.elapsed()));
            continue;
        }
        let opening = if child.is_none() { launch_pending.as_ref() }
            else if (native_display.is_some() || app_control.as_ref().is_some_and(|c| !c.suspended && !c.ready))
                && paused.is_none() && !power_menu && app_exiting.is_none() { active_identity.as_ref() }
            else { None };
        if let Some(identity) = opening.filter(|_| !power_menu && paused.is_none() && exit_pending.is_none()) {
            screen.retire_gpu();
            if launch_splash.as_ref().is_none_or(|(app, _, _)| app != identity) {
                screen.splash_valid=false;
                let label = collection_label.as_ref().filter(|_| collection_child.as_ref()==Some(identity))
                    .cloned().unwrap_or_else(||app_label(identity));
                let mut pixels = vec![0; boot_splash::WIDTH * boot_splash::HEIGHT];
                boot_splash::render_frame(&mut pixels, 6, false, &label, 0);
                launch_splash = Some((identity.clone(), frame, pixels));
            }
            if let Some((_, start, pixels)) = &mut launch_splash {
                boot_splash::animate(pixels, 6, boot_splash::spin_phase(start.elapsed().as_micros()));
                if update_open || alerts.visible() {
                    screen.prepare_splash(pixels,false)?;
                    alerts.draw(&mut screen);
                    present_ui(&mut screen)?;
                } else {
                    screen.present_splash_frame(pixels,true)?;
                    if Instant::now()<overlay_until {volume_overlay(&mut screen,&settings,true)?;}
                }
            }
            thread::sleep(Duration::from_millis(16).saturating_sub(frame.elapsed()));
            continue;
        }
        launch_splash = None;
        if exit_pending.is_some() || (launch_pending.is_some() && paused.is_none()) {
            if let Some(code @ (72 | 73)) = exit_pending {
                if screen.gpu_released() && gpu_pending.is_none() && child.is_none() {
                    power_pixels.resize(boot_splash::WIDTH * boot_splash::HEIGHT, 0);
                    let elapsed = power_exit_started.unwrap_or(frame).elapsed();
                    boot_splash::render_titled(&mut power_pixels, 8, false,
                        if code == 72 { "SHUTTING DOWN" } else { "RESTARTING" },
                        "STOPPING SERVICES", boot_splash::spin_phase(elapsed.as_micros()));
                    screen.present_splash(&power_pixels)?;
                }
            } else if child.is_none() && screen.gpu_released() {
                screen.rect(0,0,screen.width as i32,screen.height as i32,screen.surface(0x10192c));
                notifications.draw(&mut screen, true);
                if !power_menu {alerts.draw(&mut screen);}
                present_ui(&mut screen)?;
            }
            thread::sleep(Duration::from_millis(16).saturating_sub(frame.elapsed()));
            continue;
        }
        if child.is_some() || paused.is_some() {
            if power_menu {
                let _ = power_overlay(&mut screen,power_row,true);
                if Instant::now()<overlay_until {let _ = volume_overlay(&mut screen,&settings,true);}
            }
            else if let Some(menu) = &paused {
                // Keep exclusive display ownership until the last complete
                // snapshot has replaced the card, even for a static X window.
                if menu.expanding.is_some() && menu.started.elapsed()>=AppPreview::RESUME && app_exiting.is_none() {
                    screen.pixels.copy_from_slice(&menu.snapshot);
                    screen.present()?;
                    paused=None;
                    if !signal_game(&child,&mut app_control,18) { app_exiting=Some(Instant::now()); }
                    continue;
                }
                menu.draw(&mut screen, &status, &mut alerts, &mut background);
                present_ui(&mut screen)?;
                if menu.expanding.is_some() || menu.started.elapsed()<Duration::from_millis(250) {
                    thread::sleep(Duration::from_millis(16).saturating_sub(frame.elapsed()));
                    continue;
                }
            } else if let Some(snapshot) = &native_volume_snapshot {
                screen.pixels.copy_from_slice(snapshot);
                if !power_menu {alerts.draw(&mut screen);}
                present_ui(&mut screen)?;
            }
            thread::sleep(Duration::from_millis(40));
            continue;
        }
        if let Some(prompt)=pairing.as_ref().filter(|_| !power_menu && !standby) {
            prompt.draw(&mut screen);
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if language_picker || recent_selection.is_some() { screen.retire_gpu(); }
        // Input, timers and service results have already been processed. Do not
        // tessellate a dashboard frame that cannot yet be submitted to Mali.
        if let Some(gpu) = &mut screen.gpu {
            if gpu.in_flight {
                match gpu.poll_touch() {
                    Ok(false) => { thread::sleep(Duration::from_millis(2)); continue; },
                    Ok(true) => {
                        if gpu_failures > 0 {
                            gpu_failures=0;
                            notifications.pending.retain(|(message,_)|message!=GPU_WARNING);
                            if notifications.active.as_ref().is_some_and(|n|n.message==GPU_WARNING) {
                                notifications.active=None;
                            }
                        }
                    }
                    Err(error) => {
                        eprintln!("Diamond: dashboard GPU completion: {error}");
                        screen.gpu_failed = true;
                        screen.retire_gpu();
                    }
                }
            }
        }
        let delta = frame.duration_since(last_frame).as_secs_f32().min(0.12);
        last_frame = frame;
        let easing = 1. - (-delta*15.).exp();
        let (w,h) = (screen.width as i32,screen.height as i32);
        let page = if setup_required { 0 } else if device_info_open { 5 } else if settings_open { 1 } else if browsing.is_some() { 4 } else if home { 2 } else { 3 };
        if page != last_page { last_page = page; page_started = frame; }
        let progress = (page_started.elapsed().as_secs_f32()*4.5).min(1.);
        let slide = ((1.-progress).powi(3)*22.) as i32;
        let phase = animation_start.elapsed().as_secs_f32();
        shared_dashboard::background(&mut screen,phase);
        let offset = home_scene::offset(home_selected,carousel_position,home_tiles.len());
        carousel_position = if offset.abs() < 0.002 { home_selected as f32 }
            else { (carousel_position + offset*easing).rem_euclid(home_tiles.len() as f32) };
        spin.advance(&mut home_angles, home.then_some(home_tiles[home_selected]), delta, easing);
        for (i, focus) in home_focus.iter_mut().enumerate() {
            let target = (i == home_tiles[home_selected]) as u8 as f32;
            *focus += (target - *focus)*easing;
            if (*focus-target).abs() < 0.002 { *focus = target; }
        }
        for (i, focus) in settings_focus.iter_mut().enumerate() {
            *focus += ((i == setting_row) as u8 as f32 - *focus)*easing;
        }
        status.draw(&mut screen);
        shared_dashboard::divider(&mut screen);
        if pad_controls && !setup_required {
            screen.text(24,49,usb_label(pad_mode.unwrap_or("hid")),2,0xb7c4d9);
            if pad_mode==Some("gip") {
                gip_view.draw(&mut screen,&home_meshes[0],Instant::now());
            } else {
                if let Ok(state) = fs::read_to_string("/run/j36/gamepad-status") {
                    screen.text(24,96,state.trim(),2,0xffffff);
                }
                button_hints(&mut screen,24,h-45,w-48,&[("MENU","SETTINGS")]);
            }
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if vault_allowed && vault.active() && !standby {
            vault.draw(&mut screen);
            if !vault.checking() {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if !wifi.active() && recent_selection.is_none() { shared_dashboard::title(&mut screen,if setup_required && setup_wait.is_none() { "FIRST TIME SETUP" } else if device_info_open { "DEVICE INFO" } else if settings_open { "SETTINGS" } else if let Some(b) = &browsing { if b.media { "MEDIA" } else { "STORAGE" } } else if home { "HOME" } else { "GAME LIBRARY" }); }
        if language_picker {
            draw_language_picker(&mut screen,language_selected);
            notifications.draw(&mut screen, true);
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if setup_required && setup_wait.is_none() {
            if let Some((value,field)) = &clock_editor {
                draw_clock_editor(&mut screen,value,*field,true,clock_busy);
            } else {
                screen.text(24,h/2-12,"INITIALIZING CLOCK...",2,0xf4f6ff);
            }
            if !wifi.active() && mode_pending.is_none() && !calibration { notifications.draw(&mut screen, true); }
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if device_info_open {
            let visible=shared_dashboard::info_visible(h);
            info_scroll=info_scroll.min(info_rows.len().saturating_sub(visible));
            shared_dashboard::device_info(&mut screen,&info_rows,info_scroll);
            button_hints(&mut screen,24,h-45,w-48,&[("PAD","SCROLL"),("B","BACK")]);
            if !wifi.active() && mode_pending.is_none() && !setup_required && clock_editor.is_none() && !calibration { notifications.draw(&mut screen, true); }
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if settings_open && wifi.active() {
            wifi.draw(&mut screen);
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if settings_open {
            let route = if settings.auto_audio { match jack { Some(true) => "AUTO / HEADPHONES", Some(false) => "AUTO / SPEAKER", None => "AUTO / NO JACK SENSOR" } } else if settings.speaker { "SPEAKER" } else { "HEADPHONES" };
            use shared_dashboard::Setting as S;
            let rows = shared_dashboard::settings_rows(|setting| match setting {
                S::Volume => shared_dashboard::settings_percent(Some(
                    if settings.muted { 0 } else { (u32::from(settings.volume) * 100 + 3) / 6 })),
                S::HiddenItems => if settings.show_hidden {"ON"} else {"OFF"}.into(),
                S::AudioOutput => route.into(),
                S::Brightness => shared_dashboard::settings_percent(Some(u32::from(settings.brightness))),
                S::Input => "RECENTER JOYSTICKS".into(),
                S::Usb => if !can_switch_usb {"UNAVAILABLE"} else if debug_selected {"PC DEBUG ON"} else {"PC DEBUG OFF"}.into(),
                S::GamepadProtocol => settings.gamepad_protocol.label().into(),
                S::Wifi => wifi.label(),
                S::DateTime => "SET UTC".into(),
                S::DeviceInfo => "SYSTEM / THERMALS".into(),
                S::Language => localization::NAMES[settings.language.unwrap_or(0)].into(),
                S::WarmBoot => if settings.warm_boot {"ON"} else {"OFF"}.into(),
                S::Theme => if settings.light {"LIGHT"} else {"DARK"}.into(),
                S::Power => "POWER OPTIONS".into(),
                S::Recovery => "RESET OPTIONS".into(),
                S::PasscodeLock => if settings.passcode_lock { "YES" } else { "NO" }.into(),
                S::AutoLock => settings.auto_lock.label(),
                S::Notifications => alerts.mode().title().into(),
            });
            let start=shared_dashboard::settings_start(setting_row,screen.height as i32);
            shared_dashboard::settings_page(&mut screen,&rows,&settings_focus,start,slide);
            if let Some(menu)=&restore_menu {
                menu.draw(&mut screen);
                if !power_menu {alerts.draw(&mut screen);}
                present_ui(&mut screen)?;
                thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
                continue;
            }
            if calibration {
                screen.rounded(24,h/2-32,w-48,76,16,0x2469ac);
                screen.text(36,h/2-20,"RELEASE BOTH STICKS",2,0xf0efff);
                screen.text(36,h/2+6,"A RECENTER   B CANCEL",2,0xf0efff);
            }
            if let Some((value, field)) = &clock_editor { draw_clock_editor(&mut screen,value,*field,false,clock_busy); }
            button_hints(&mut screen,24,h-45,w-48,shared_dashboard::settings_hints(setting_row));
            if !wifi.active() && mode_pending.is_none() && !setup_required && clock_editor.is_none() && !calibration { notifications.draw(&mut screen, true); }
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if let Some(browser) = &browsing {
            browser.draw(&mut screen,pc_mode,local_ready,usb_status,notifications.file_busy());
            if !wifi.active() && mode_pending.is_none() && !setup_required && clock_editor.is_none() && !calibration {
                notifications.draw(&mut screen, browser.media || (pc_mode && browser.directory == browser.root));
            }
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if let Some(selected) = recent_selection {
            let count=background.len();
            draw_recents(&mut screen,&mut background,count,selected);
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        if home {
            let mode = usb_label(pad_mode.unwrap_or(if pc_mode {"pc"} else if charge_only {"charge"} else {"standard"}));
            let link = match usb_event {
                "CHECK USB ADAPTER" => "CHECK USB ADAPTER",
                "DISPLAYLINK ACTIVE" => "DISPLAYLINK",
                "USB CONNECTED" => "CONNECTED",
                "USB DISCONNECTED" => "DISCONNECTED",
                "VIRTUA EXPORT FAILED" => "VIRTUA EXPORT FAILED",
                _ => "",
            };
            let storage_status = if link.is_empty() { mode.into() } else {
                format!("{} / {}", localization::translate(mode), localization::translate(link))
            };
            shared_dashboard::home(&mut screen,shared_dashboard::Home{
                tiles:home_tiles,
                models:&home_meshes,carousel:carousel_position,angles:&home_angles,focus:&home_focus,
                phase,slide,storage:&storage_status,
            });
            button_hints(&mut screen,24,h-45,w-48,if background.is_empty() { &[("PAD","SELECT"),("A","OPEN")] } else { &[("A","OPEN"),("MENU","RECENT APPS")] });
            if !wifi.active() && mode_pending.is_none() && !setup_required && clock_editor.is_none() && !calibration { notifications.draw(&mut screen, true); }
            if !power_menu {alerts.draw(&mut screen);}
            present_ui(&mut screen)?;
            thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
            continue;
        }
        games.draw(&mut screen,pc_mode,local_ready,usb_status,false);
        if !wifi.active() && mode_pending.is_none() && !setup_required && clock_editor.is_none() && !calibration { notifications.draw(&mut screen, true); }
        if !power_menu {alerts.draw(&mut screen);}
        present_ui(&mut screen)?;
        thread::sleep(Duration::from_nanos(16_666_667).saturating_sub(frame.elapsed()));
    }
}
