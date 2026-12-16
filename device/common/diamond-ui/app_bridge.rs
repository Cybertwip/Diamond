// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Display actual app pixels while the dashboard retains fbdev, touch and Back.
use std::{
    fs::{self, File, OpenOptions}, io::{self, Read, Write},
    os::unix::{fs::{FileExt, MetadataExt, OpenOptionsExt}, net::UnixStream, process::CommandExt},
    path::Path, process::{Child, Command, ExitStatus, Stdio}, time::{Duration, Instant},
};
use super::input::Touch;

const SESSION_ROOT: &str = "/run/diamond-app/session";
const MAX_FRAME_BYTES: usize = 64 * 1024 * 1024;
const O_NOFOLLOW: i32 = 0x20000;
extern "C" { fn kill(pid: i32, signal: i32) -> i32; }

fn invalid(message: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidData, message) }

/// The compositor and input bridge share one logical landscape viewport.
/// Display rotation has already been applied by the input decoder. Only remove
/// the title bar here; rotating again would move app input away from its pixels.
pub fn content_touch(event: Touch, width: i32, height: i32, top: i32) -> Option<Touch> {
    if width <= 0 || top < 0 || height <= top { return None; }
    match event {
        Touch::Down(x, y) if x >= 0 && x < width && y >= top && y < height => Some(Touch::Down(x, y - top)),
        Touch::Down(_, _) => None,
        Touch::Move(x, y) => Some(Touch::Move(x.clamp(0, width - 1), (y - top).clamp(0, height - top - 1))),
        Touch::Up(x, y) => Some(Touch::Up(x.clamp(0, width - 1), (y - top).clamp(0, height - top - 1))),
        Touch::Cancel => Some(Touch::Cancel),
    }
}

fn supervisor_error(bytes: &[u8], pid: u32) -> Option<String> {
    if bytes.len() > 512 { return None; }
    let text = std::str::from_utf8(bytes).ok()?;
    let (identity, message) = text.split_once('\n')?;
    if identity != pid.to_string() { return None; }
    let message = message.strip_suffix('\n').unwrap_or(message);
    if message.is_empty() || message.len() > 255 || !message.bytes().all(|byte| (32..=126).contains(&byte)) { return None; }
    Some(message.to_owned())
}

fn read_supervisor_error(pid: u32) -> Option<String> {
    let file = OpenOptions::new().read(true).custom_flags(O_NOFOLLOW)
        .open(Path::new(SESSION_ROOT).join("error")).ok()?;
    let meta = file.metadata().ok()?;
    if !meta.is_file() || meta.uid() != 0 || meta.mode() & 0o022 != 0 || meta.len() > 512 { return None; }
    let mut bytes = Vec::new(); file.take(513).read_to_end(&mut bytes).ok()?;
    supervisor_error(&bytes, pid)
}

#[derive(Clone, Debug)]
struct XwdLayout { offset: u64, width: usize, height: usize, stride: usize, end: usize }

impl XwdLayout {
    fn parse(header: &[u8], file_bytes: u64, width: usize, height: usize) -> io::Result<Self> {
        if header.len() != 100 { return Err(invalid("incomplete application frame header")); }
        let words: Vec<_> = header.chunks_exact(4).map(|bytes| u32::from_be_bytes(bytes.try_into().unwrap())).collect();
        let size = words[0] as usize;
        if !(100..=4096).contains(&size) || words[1] != 7 || words[2] != 2 || words[3] != 24
            || words[4] as usize != width || words[5] as usize != height || words[6] != 0
            || words[7] != 0 || words[11] != 32 || words[13] != 4
            || (words[14], words[15], words[16]) != (0xff0000, 0xff00, 0xff)
            || words[19] > 65536 || width == 0 || height == 0 || width > 4096 || height > 4096 {
            return Err(invalid("application frame is not the requested bounded TrueColor Xvfb layout"));
        }
        let stride = words[12] as usize;
        if stride < width * 4 || stride > width * 4 + 4096 { return Err(invalid("invalid application frame stride")); }
        let offset = size.checked_add(words[19] as usize * 12).ok_or_else(|| invalid("frame color-table overflow"))?;
        let end = offset.checked_add(stride.checked_mul(height).ok_or_else(|| invalid("frame extent overflow"))?)
            .ok_or_else(|| invalid("frame length overflow"))?;
        if end > MAX_FRAME_BYTES || end as u64 > file_bytes { return Err(invalid("application frame is truncated or too large")); }
        Ok(Self { offset: offset as u64, width, height, stride, end })
    }
}

struct Frame { file: File, layout: XwdLayout, pixels: Vec<u8> }
impl Frame {
    fn open(path: &Path, width: usize, height: usize) -> io::Result<Self> {
        let file = OpenOptions::new().read(true).custom_flags(O_NOFOLLOW).open(path)?;
        let meta = file.metadata()?;
        if !meta.is_file() { return Err(invalid("application scanout is not a regular file")); }
        let mut header = [0u8; 100]; file.read_exact_at(&mut header, 0)?;
        let layout = XwdLayout::parse(&header, meta.len(), width, height)?;
        let pixels = vec![0; layout.stride * layout.height];
        Ok(Self { file, layout, pixels })
    }
    fn copy_into(&mut self, destination: &mut [u8], stride: usize, top: usize) -> io::Result<()> {
        let last = top.checked_add(self.layout.height).and_then(|rows| rows.checked_mul(stride))
            .ok_or_else(|| invalid("application compositor extent overflow"))?;
        if self.layout.width * 4 > stride || destination.len() < last { return Err(invalid("application does not fit compositor")); }
        // Read instead of mmap: a truncated/terminated Xvfb cannot SIGBUS the dashboard.
        self.file.read_exact_at(&mut self.pixels, self.layout.offset)?;
        for (row, source) in self.pixels.chunks_exact(self.layout.stride).enumerate() {
            let start = (top + row) * stride;
            destination[start..start + self.layout.width * 4].copy_from_slice(&source[..self.layout.width * 4]);
        }
        Ok(())
    }
}

use super::super::debug_bridge::Output;
use std::os::unix::process::ExitStatusExt;

pub struct Session {
    child: Child, started: Instant, stopping: Option<Instant>, reaped: bool,
    width: usize, height: usize, frame: Option<Frame>, input: Option<UnixStream>,
    pub error: Option<String>,
    debug_output: Option<Output>,
    debug_headless: bool,
}

pub fn valid_app(id: &str) -> bool { matches!(id, "xbox" | "media" | "virtua" | "games" | "phone" | "network" | "alice" | "android" | "box86" | "camera" | "neogeo" | "books") }

impl Session {
    pub fn spawn(id: &str, path: Option<&Path>, width: usize, height: usize) -> io::Result<Self> {
        if !valid_app(id) || !(160..=4096).contains(&width) || !(120..=4096).contains(&height)
            || width.checked_mul(height).is_none_or(|pixels| pixels > 4 * 1024 * 1024) {
            return Err(invalid("unsupported application or viewport"));
        }
        if path.is_some_and(|path| !path.is_absolute()) { return Err(invalid("application file must have an absolute path")); }
        let mut log = OpenOptions::new().create(true).append(true).mode(0o600)
            .custom_flags(O_NOFOLLOW).open("/run/diagnostics/apps-runtime.log")?;
        let metadata = log.metadata()?;
        if !metadata.is_file() || metadata.uid() != 0 { return Err(invalid("application runtime log is not a root-owned file")); }
        // Bound repeated failed starts without losing the immediate prior log.
        if metadata.len() > 512 * 1024 {
            fs::rename("/run/diagnostics/apps-runtime.log", "/run/diagnostics/apps-runtime.previous.log")?;
            log = OpenOptions::new().create_new(true).append(true).mode(0o600)
                .custom_flags(O_NOFOLLOW).open("/run/diagnostics/apps-runtime.log")?;
        }
        writeln!(log, "diamond-app: starting {id} ({width}x{height})")?;
        let mut command = Command::new("/sbin/diamond-app");
        command.arg("launch").arg(id);
        if let Some(path) = path {
            if id == "neogeo" {
                if path.parent() != Some(Path::new("/neogeo")) { return Err(invalid("invalid game shortcut")); }
                command.arg("--game").arg(path.file_name().ok_or_else(|| invalid("missing game ID"))?);
            } else { command.arg(path); }
        }
        let child = command.arg("--width").arg(width.to_string()).arg("--height").arg(height.to_string())
            .stdin(Stdio::null()).stdout(log.try_clone()?).stderr(log).process_group(0).spawn()?;
        Ok(Self { child, started: Instant::now(), stopping: None, reaped: false,
            width, height, frame: None, input: None, error: None, debug_output: None, debug_headless: false })
    }

    pub fn spawn_debug(id:&str,args:&[String],width:usize,height:usize,output:Output)->io::Result<Self> {
        let mut child=Command::new("/sbin/diamond-app")
            .args(["debug-launch",id,&width.to_string(),&height.to_string(),"--"])
            .args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
            .process_group(0).spawn()?;
        output.attach(&mut child);
        Ok(Self{child,started:Instant::now(),stopping:None,reaped:false,
            width,height,frame:None,input:None,error:None,debug_output:Some(output),
            debug_headless:args==["--diamond-install-only"]})
    }

    pub fn debug_pid(&self)->Option<u32> {
        self.debug_output.as_ref()?;
        let marker=OpenOptions::new().read(true).custom_flags(O_NOFOLLOW)
            .open(Path::new(SESSION_ROOT).join("debug-pid")).ok()?;
        let meta=marker.metadata().ok()?;
        if !meta.is_file()||meta.uid()!=0||meta.mode()&0o022!=0 {return None;}
        let mut pids=String::new();
        marker.take(48).read_to_string(&mut pids).ok()?;
        let (parent,child)=pids.trim_end().split_once(' ')?;
        (parent.parse::<u32>().ok()?==self.child.id()).then(||child.parse().ok()).flatten()
    }

    pub fn ready(&self) -> bool { self.frame.is_some() && self.input.is_some() }
    pub fn closing(&self) -> bool { self.stopping.is_some() }

    pub fn stop(&mut self) {
        if self.stopping.is_none() && !self.reaped {
            self.input.take(); // Helper releases all held mouse/gamepad state on disconnect.
            // Signal only the supervisor created by this Session. It reaps its children.
            unsafe { kill(self.child.id() as i32, 15); }
            self.stopping = Some(Instant::now());
        }
    }

    pub fn fail(&mut self, error: impl ToString) { self.error = Some(error.to_string()); self.stop(); }

    pub fn poll(&mut self) -> io::Result<Option<ExitStatus>> {
        if let Some(status) = self.child.try_wait()? {
            if let Some(output)=&self.debug_output {
                output.exited(status.code().unwrap_or_else(||128+status.signal().unwrap_or(0)));
            }
            if !status.success() && self.error.is_none() { self.error = read_supervisor_error(self.child.id()); }
            self.reaped = true; return Ok(Some(status));
        }
        if let Some(started) = self.stopping {
            if started.elapsed() >= Duration::from_secs(5) {
                // Escalation remains confined to the group this dashboard created.
                unsafe { kill(-(self.child.id() as i32), 9); }
            }
            return Ok(None);
        }
        if !self.debug_headless&&!self.ready() {
            match self.connect() {
                Ok(_) => {},
                Err(error) if error.kind() == io::ErrorKind::NotFound || error.kind() == io::ErrorKind::ConnectionRefused => {},
                Err(error) => self.fail(format!("Application display: {error}")),
            }
            if !self.ready() && self.started.elapsed() > Duration::from_secs(90) {
                self.fail("Application display did not become ready within 90 seconds; see apps-runtime.log");
            }
        }
        Ok(None)
    }

    fn connect(&mut self) -> io::Result<()> {
        let root = Path::new(SESSION_ROOT);
        let marker = OpenOptions::new().read(true).custom_flags(O_NOFOLLOW).open(root.join("ready"))?;
        let meta = marker.metadata()?;
        if !meta.is_file() || meta.uid() != 0 || meta.mode() & 0o022 != 0 { return Err(invalid("untrusted app readiness marker")); }
        let mut pid = String::new(); marker.take(32).read_to_string(&mut pid)?;
        if pid != format!("{}\n", self.child.id()) { return Ok(()); }
        let frame = Frame::open(&root.join("scanout/Xvfb_screen0"), self.width, self.height)?;
        let input = UnixStream::connect(root.join("bridge/input.sock"))?;
        input.set_write_timeout(Some(Duration::from_millis(20)))?;
        self.frame = Some(frame); self.input = Some(input);
        Ok(())
    }

    pub fn present(&mut self, pixels: &mut [u8], stride: usize, top: usize) -> io::Result<bool> {
        if self.closing() { return Ok(false); }
        if let Some(frame) = &mut self.frame { frame.copy_into(pixels, stride, top)?; Ok(true) } else { Ok(false) }
    }

    pub fn send(&mut self, command: &str) -> io::Result<()> {
        if command.len() > 300 || !command.ends_with('\n') || command[..command.len()-1].contains('\n')
            || command.bytes().any(|byte| byte != b'\n' && !(32..=126).contains(&byte)) {
            return Err(invalid("invalid input bridge command"));
        }
        if self.closing() { return Ok(()); }
        if let Some(input) = &mut self.input { input.write_all(command.as_bytes())?; }
        Ok(())
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        self.input.take();
        if !self.reaped {
            // Emergency process cleanup only for our owned process group.
            unsafe { kill(-(self.child.id() as i32), 9); }
            let _ = self.child.wait();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::{fbdev::{Bitfield, FixInfo, Layout, Rotation, VarInfo}, touch_controls::Pointer};
    fn header(width: u32, height: u32, stride: u32) -> Vec<u8> {
        let words: [u32; 25] = [104,7,2,24,width,height,0,0,32,0,32,32,stride,4,0xff0000,0xff00,0xff,8,256,0,width,height,0,0,0];
        words.into_iter().flat_map(u32::to_be_bytes).collect()
    }
    #[test]
    fn xwd_accepts_exact_native_truecolor_content_geometry_and_row_padding() {
        let layout = XwdLayout::parse(&header(1024,522,4112), 104+4112*522, 1024,522).unwrap();
        assert_eq!((layout.width,layout.height,layout.stride,layout.offset), (1024,522,4112,104));
        assert_eq!(layout.end,104+4112*522);
    }
    #[test]
    fn app_pixels_and_cropped_taps_share_hardcoded_physical_landscape_points() {
        // The app is 1024x522 under the 78-pixel title bar. These physical
        // portrait coordinates are independent fixtures, not values computed
        // with Rotation::to_physical (which could hide a matching inverse bug).
        let markers = [
            ((0, 0), (521, 0), (78, 1023)),
            ((1023, 0), (521, 1023), (78, 0)),
            ((0, 521), (0, 0), (599, 1023)),
            ((1023, 521), (0, 1023), (599, 0)),
            ((100, 200), (321, 100), (278, 923)),
        ];
        let path = std::env::temp_dir().join(format!("diamond-app-rotation-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        let mut bytes = header(1024, 522, 4096); bytes.resize(104 + 4096 * 522, 0);
        for (index, ((x, y), _, _)) in markers.iter().enumerate() {
            let offset = 104 + (y * 1024 + x) * 4;
            bytes[offset..offset + 4].copy_from_slice(&(0x123400u32 + index as u32).to_le_bytes());
        }
        fs::write(&path, bytes).unwrap();
        let mut frame = Frame::open(&path, 1024, 522).unwrap();
        let mut logical = vec![0; 1024 * 600 * 4];
        frame.copy_into(&mut logical, 4096, 78).unwrap();
        assert!(logical[..78 * 4096].iter().all(|byte| *byte == 0));
        let var = VarInfo { xres:600, yres:1024, xres_virtual:600, yres_virtual:1024, bits_per_pixel:32,
            red:Bitfield{offset:16,length:8,msb_right:0}, green:Bitfield{offset:8,length:8,msb_right:0},
            blue:Bitfield{offset:0,length:8,msb_right:0}, transp:Bitfield{offset:24,length:8,msb_right:0},
            ..VarInfo::default() };
        let fix = FixInfo { visual:2, line_length:2400, smem_len:2400 * 1024, ..FixInfo::default() };
        let layout = Layout::validate(&var, &fix).unwrap();
        for rotation in [Rotation::R90, Rotation::R270] {
            let mut physical = vec![0; layout.mapped_len];
            layout.copy_rgb(&mut physical, &logical, rotation).unwrap();
            for (index, ((app_x, app_y), p90, p270)) in markers.iter().enumerate() {
                let (physical_x, physical_y) = if rotation == Rotation::R90 { *p90 } else { *p270 };
                let offset = (physical_y * 600 + physical_x) * 4;
                assert_eq!(&physical[offset..offset + 4], &(0xff123400u32 + index as u32).to_le_bytes());
                let (x, y) = rotation.from_physical(physical_x, physical_y, 600, 1024);
                assert_eq!((x, y), (*app_x, app_y + 78));
                let mut pointer = Pointer::new(); let now = Instant::now();
                assert_eq!(pointer.touch(content_touch(Touch::Down(x as i32, y as i32), 1024, 600, 78).unwrap(), now), vec![format!("M {app_x} {app_y}\n")]);
                assert_eq!(pointer.touch(content_touch(Touch::Up(x as i32, y as i32), 1024, 600, 78).unwrap(), now),
                    vec![format!("M {app_x} {app_y}\n"), "B 1 1\n".into(), "B 1 0\n".into()]);
            }
        }
        fs::remove_file(path).unwrap();
    }
    #[test]
    fn app_horizontal_drags_keep_the_same_x_axis_in_both_landscapes() {
        for (rotation, start, end) in [(Rotation::R90, (321, 100), (321, 320)),
                                      (Rotation::R270, (278, 923), (278, 703))] {
            let point = |(x, y)| rotation.from_physical(x, y, 600, 1024);
            let (sx, sy) = point(start); let (ex, ey) = point(end);
            assert_eq!((sx, sy, ex, ey), (100, 278, 320, 278));
            let mut pointer = Pointer::new(); let now = Instant::now();
            pointer.touch(content_touch(Touch::Down(sx as i32, sy as i32), 1024, 600, 78).unwrap(), now);
            assert_eq!(pointer.tick(now + Duration::from_millis(500)), vec!["M 100 200\n", "B 1 1\n"]);
            assert_eq!(pointer.touch(content_touch(Touch::Move(ex as i32, ey as i32), 1024, 600, 78).unwrap(), now), vec!["M 320 200\n"]);
            assert_eq!(pointer.touch(content_touch(Touch::Up(ex as i32, ey as i32), 1024, 600, 78).unwrap(), now), vec!["B 1 0\n"]);
        }
    }
    #[test]
    fn app_titlebar_is_excluded_and_held_contacts_clip_to_content_edges() {
        for (x, y) in [(100,77),(-1,200),(1024,200),(100,600)] {
            assert_eq!(content_touch(Touch::Down(x,y),1024,600,78),None);
        }
        assert_eq!(content_touch(Touch::Move(-5,20),1024,600,78),Some(Touch::Move(0,0)));
        assert_eq!(content_touch(Touch::Up(1100,800),1024,600,78),Some(Touch::Up(1023,521)));
        assert_eq!(content_touch(Touch::Cancel,1024,600,78),Some(Touch::Cancel));
    }
    #[test]
    fn xwd_rejects_wrong_viewport_endianness_masks_and_unbounded_tables() {
        let original = header(1024,522,4096);
        for (field,value) in [(0,99),(1,6),(2,1),(3,32),(4,600),(5,1024),(6,1),(7,1),(11,24),
            (12,1),(12,100_000),(13,3),(14,0xff),(19,u32::MAX)] {
            let mut bad = original.clone(); bad[field*4..field*4+4].copy_from_slice(&value.to_be_bytes());
            assert!(XwdLayout::parse(&bad,MAX_FRAME_BYTES as u64,1024,522).is_err(), "field {field}");
        }
        assert!(XwdLayout::parse(&original,104+4096*522-1,1024,522).is_err());
        assert!(XwdLayout::parse(&original[..99],u64::MAX,1024,522).is_err());
    }
    #[test]
    fn app_ids_are_explicit_without_shell_or_arbitrary_commands() {
        for id in ["xbox","media","virtua","games","phone","network","alice","android","box86","camera","neogeo","books"] { assert!(valid_app(id)); }
        for id in ["", "sh", "browser", "firefox", "../browser", "browser;reboot", "reboot"] { assert!(!valid_app(id)); }
    }
    #[test]
    fn supervisor_error_is_bound_to_the_owned_child_and_plain_single_line() {
        assert_eq!(supervisor_error(b"123\nXvfb exited with status 1 before startup completed\n",123),
                   Some("Xvfb exited with status 1 before startup completed".into()));
        for bytes in [b"124\nold failure\n".as_slice(), b"123\n", b"123\nbad\nsecond\n", b"123\n\x1b[2J\n"] {
            assert!(supervisor_error(bytes,123).is_none());
        }
        assert!(supervisor_error(&[b'x';513],123).is_none());
    }
    #[test]
    fn truncated_scanout_returns_error_without_mapping_or_corrupting_titlebar() {
        let path=std::env::temp_dir().join(format!("diamond-frame-{}-{}",std::process::id(),std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        let mut bytes=header(2,1,8);bytes.extend_from_slice(&[0;4]);bytes.extend_from_slice(&[1,2,3,0,4,5,6,0]);
        fs::write(&path,bytes).unwrap();
        let mut frame=Frame::open(&path,2,1).unwrap();let mut pixels=vec![90;24];
        frame.copy_into(&mut pixels,8,2).unwrap();assert_eq!(&pixels[..16],&[90;16]);
        assert_eq!(&pixels[16..],&[1,2,3,0,4,5,6,0]);
        OpenOptions::new().write(true).open(&path).unwrap().set_len(104).unwrap();
        assert!(frame.copy_into(&mut pixels,8,2).is_err());
        fs::remove_file(path).unwrap();
    }
    #[test]
    fn session_stop_reaps_its_owned_child_without_terminating_an_unrelated_process() {
        let child=Command::new("/bin/sleep").arg("30").process_group(0).spawn().unwrap();
        let mut unrelated=Command::new("/bin/sleep").arg("30").process_group(0).spawn().unwrap();
        let mut session=Session{child,started:Instant::now(),stopping:None,reaped:false,width:1024,height:522,frame:None,input:None,error:None,debug_output:None,debug_headless:false};
        session.stop();assert!(session.closing());
        let deadline=Instant::now()+Duration::from_secs(2);
        while session.poll().unwrap().is_none(){assert!(Instant::now()<deadline);std::thread::sleep(Duration::from_millis(5));}
        assert!(session.reaped);assert!(unrelated.try_wait().unwrap().is_none());
        unrelated.kill().unwrap();unrelated.wait().unwrap();
    }
}
