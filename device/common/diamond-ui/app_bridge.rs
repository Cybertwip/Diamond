// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Display actual app pixels while the dashboard retains fbdev, touch and Back.
use std::{
    fs::{self, File, OpenOptions}, io::{self, Read, Write},
    os::unix::{fs::{FileExt, MetadataExt, OpenOptionsExt}, net::UnixStream, process::CommandExt},
    path::{Path,PathBuf}, process::{Child, Command, ExitStatus, Stdio}, time::{Duration, Instant},
};
use super::input::Touch;
use std::sync::{Arc, mpsc};

const SESSION_ROOT: &str = "/run/diamond-app/session";
const MAX_FRAME_BYTES: usize = 64 * 1024 * 1024;
const O_NOFOLLOW: i32 = 0x20000;
extern "C" { fn kill(pid: i32, signal: i32) -> i32; }

fn invalid(message: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidData, message) }

/// The compositor and input bridge share one logical landscape viewport.
/// Display rotation has already been applied by the input decoder. Only remove
/// the status strip here; rotating again would move app input away from its pixels.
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

fn read_supervisor_error(root:&Path, pid: u32) -> Option<String> {
    let file = OpenOptions::new().read(true).custom_flags(O_NOFOLLOW)
        .open(root.join("error")).ok()?;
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

// Xvfb writes through a mapping. File timestamps and input activity cannot
// tell us whether a timer, video decoder or background task drew a frame.
// Keep two possible in-flight snapshots plus one writable sample. Never
// map the file here: a truncated XWD must not SIGBUS the dashboard.
#[derive(Default)]
struct AppMonitor {
    buffers: [Arc<Vec<u8>>; 3],
    current: Option<usize>,
    next_probe: Option<Instant>,
}

impl AppMonitor {
    fn poll(&mut self, file: &File, layout: &XwdLayout, now: Instant) -> io::Result<bool> {
        if self.next_probe.is_some_and(|next| now < next) { return Ok(false); }
        let Some((slot, pixels)) = self.buffers.iter_mut().enumerate()
            .find_map(|(i, buffer)| {
                if Some(i) == self.current { return None; }
                Arc::get_mut(buffer).map(|bytes| (i, bytes))
            }) else { return Ok(false); };
        let row_bytes = layout.width * 4;
        pixels.resize(layout.stride * layout.height, 0);
        file.read_exact_at(pixels, layout.offset)?;
        if layout.stride != row_bytes {
            for row in 1..layout.height {
                let start = row * layout.stride;
                pixels.copy_within(start..start + row_bytes, row * row_bytes);
            }
            pixels.truncate(row_bytes * layout.height);
        }
        if self.current.is_some_and(|i| self.buffers[i] == self.buffers[slot]) {
            self.next_probe = Some(now + Duration::from_millis(16));
            return Ok(false);
        }
        self.current = Some(slot);
        self.next_probe = None;
        Ok(true)
    }

    fn snapshot(&self) -> Option<Arc<Vec<u8>>> {
        self.current.map(|i| Arc::clone(&self.buffers[i]))
    }
}

#[derive(Default)]
pub struct SamplingTiming {
    pub reads: u32,
    pub unchanged: u32,
    pub damage_events: u32,
    pub peak: Duration,
    pub total: Duration,
}

struct Sample {
    changed: Option<Arc<Vec<u8>>>,
    next_probe: Option<Instant>,
    elapsed: Duration,
}

impl AppMonitor {
    fn sample(&mut self, file: &File, layout: &XwdLayout) -> io::Result<Sample> {
        let start = Instant::now();
        let changed = if self.poll(file, layout, start)? { self.snapshot() } else { None };
        Ok(Sample { changed, next_probe: self.next_probe, elapsed: start.elapsed() })
    }
}

// Slow down repeated reads of an unchanged framebuffer. Always sample
// again promptly on input or when the app starts producing new pixels.
#[derive(Default)]
struct IdleSamples {
    repeats: u8,
    reduced: bool,
}
impl IdleSamples {
    fn delay(&mut self, unchanged: bool) -> Duration {
        if !unchanged { self.repeats = 0; return Duration::ZERO; }
        self.repeats = self.repeats.saturating_add(1);
        Duration::from_millis(match self.repeats {
            0..=7 => 0,
            8..=15 => 24,
            _ if self.reduced => 120,
            _ => 48,
        })
    }
}

// One request at a time. Retain the last complete snapshot for overlays;
// never wait for a multi-megabyte XWD read on the input/animation thread.
// Closing either channel stops the worker, including on a parked session.
struct AppReader {
    request: mpsc::SyncSender<bool>,
    result: mpsc::Receiver<io::Result<Sample>>,
    pending: bool,
    idle: IdleSamples,
    keyboard_request: Option<bool>,
    damage_enabled: bool,
    redraw: bool,
    next_probe: Option<Instant>,
    current: Option<Arc<Vec<u8>>>,
}

impl AppReader {
    fn start(file: &File, layout: &XwdLayout) -> io::Result<Self> {
        let file = file.try_clone()?;
        let layout = layout.clone();
        let (request, requests) = mpsc::sync_channel(1);
        let (results, result) = mpsc::sync_channel(1);
        std::thread::Builder::new().name("app-scanout".into()).spawn(move || {
            let mut monitor = AppMonitor::default();
            for redraw in requests {
                if redraw { monitor.next_probe = None; }
                if results.send(monitor.sample(&file, &layout)).is_err() { break; }
            }
        })?;
        Ok(Self { request, result, pending: false, idle: IdleSamples::default(),
            keyboard_request: None, damage_enabled: false, redraw: false, next_probe: None, current: None })
    }

    // Probe only the reverse direction of the private command socket.
    // MSG_DONTWAIT keeps the bounded write timeout on input commands intact.
    #[cfg(target_os = "linux")]
    fn update_damage(&mut self, input: &UnixStream, timing: &mut SamplingTiming) {
        use std::os::fd::AsRawFd;
        extern "C" { fn recv(fd: i32, bytes: *mut u8, len: usize, flags: i32) -> isize; }
        const MSG_DONTWAIT: i32 = 0x40;
        let mut bytes = [0u8; 256];
        let n = unsafe { recv(input.as_raw_fd(), bytes.as_mut_ptr(), bytes.len(), MSG_DONTWAIT) };
        if n == 0 {
            // A disconnected stream is permanently readable.
            self.damage_enabled = false;
        } else if n > 0 {
            let mut damage = 0;
            for &byte in &bytes[..n as usize] {
                match byte {
                    b'D' => damage += 1,
                    b'T' | b'P' => self.keyboard_request = Some(true),
                    b'H' => self.keyboard_request = Some(false),
                    _ => {}
                }
            }
            if damage == 0 { return; }
            timing.damage_events = timing.damage_events.saturating_add(damage);
            self.damage_enabled = true;
            // Don't lose a change that arrived during an earlier frame read.
            self.redraw = true;
        }
    }

    fn poll(&mut self, now: Instant, timing: &mut SamplingTiming) -> io::Result<bool> {
        let mut changed = false;
        if self.pending {
            match self.result.try_recv() {
                Err(mpsc::TryRecvError::Empty) => return Ok(false),
                Err(mpsc::TryRecvError::Disconnected) => return Err(io::Error::other("app reader stopped")),
                Ok(sample) => {
                    self.pending = false;
                    let sample = sample?;
                    self.next_probe = sample.next_probe;
                    // With both older snapshots still queued the sampler
                    // defers a read. Don't count that as a static frame.
                    if sample.changed.is_some() || sample.next_probe.is_some() {
                        let delay = self.idle.delay(sample.changed.is_none());
                        if !delay.is_zero() { self.next_probe = Some(now + delay); }
                        timing.reads += 1;
                        timing.unchanged += u32::from(sample.changed.is_none());
                        timing.peak = timing.peak.max(sample.elapsed);
                        timing.total += sample.elapsed;
                    }
                    if let Some(pixels) = sample.changed {
                        self.current = Some(pixels);
                        changed = true;
                    }
                    // Keep a slow fallback probe for a missed notification. A
                    // previous helper sends no data and keeps adaptive polling.
                    if self.damage_enabled && (changed || sample.next_probe.is_some()) {
                        self.next_probe = Some(now + Duration::from_secs(1));
                    }
                }
            }
        }
        if self.redraw || self.next_probe.is_none_or(|next| now >= next) {
            self.request.try_send(self.redraw).map_err(|_| io::Error::other("app reader unavailable"))?;
            self.redraw = false;
            self.pending = true;
        }
        Ok(changed)
    }
}

struct Frame {
    file: File, layout: XwdLayout, pixels: Vec<u8>,
    monitor: AppMonitor,
    reader: Option<AppReader>,
}
impl Frame {
    fn open(path: &Path, width: usize, height: usize) -> io::Result<Self> {
        let file = OpenOptions::new().read(true).custom_flags(O_NOFOLLOW).open(path)?;
        let meta = file.metadata()?;
        if !meta.is_file() { return Err(invalid("application scanout is not a regular file")); }
        let mut header = [0u8; 100]; file.read_exact_at(&mut header, 0)?;
        let layout = XwdLayout::parse(&header, meta.len(), width, height)?;
        Ok(Self { file, layout, pixels: Vec::new(),
            monitor: AppMonitor::default(),
            reader: None,
        })
    }
    fn snapshot(&self) -> Option<Arc<Vec<u8>>> {
        self.reader.as_ref().and_then(|reader| reader.current.clone())
            .or_else(|| self.monitor.snapshot())
    }
    fn copy_into(&mut self, destination: &mut [u8], stride: usize, top: usize) -> io::Result<bool> {
        let last = top.checked_add(self.layout.height).and_then(|rows| rows.checked_mul(stride))
            .ok_or_else(|| invalid("application compositor extent overflow"))?;
        if self.layout.width * 4 > stride || destination.len() < last { return Err(invalid("application does not fit compositor")); }
        // Fullscreen app snapshots are packed even if the XWD rows have
        // padding. While a sample is pending, reuse the last complete one
        // for overlay changes without reading the file on the UI thread.
        if self.layout.width * 4 == stride && last == destination.len() {
            if let Some(pixels) = self.snapshot() {
                destination[top * stride..last].copy_from_slice(&pixels);
                return Ok(true);
            }
            if self.reader.is_some() { return Ok(false); }
        }
        // Read instead of mmap: a truncated/terminated Xvfb cannot SIGBUS the dashboard.
        self.pixels.resize(self.layout.stride * self.layout.height, 0);
        self.file.read_exact_at(&mut self.pixels, self.layout.offset)?;
        if self.layout.width * 4 == stride && self.layout.stride == stride {
            destination[top * stride..last].copy_from_slice(&self.pixels);
            return Ok(true);
        }
        for (row, source) in self.pixels.chunks_exact(self.layout.stride).enumerate() {
            let start = (top + row) * stride;
            destination[start..start + self.layout.width * 4].copy_from_slice(&source[..self.layout.width * 4]);
        }
        Ok(true)
    }
}

use super::super::debug_bridge::Output;
use std::os::unix::process::ExitStatusExt;

pub struct Session {
    pub slot:u8, root:PathBuf,
    child: Child, started: Instant, startup_limit: Duration, stopping: Option<Instant>, reaped: bool,
    width: usize, height: usize, frame: Option<Frame>, input: Option<UnixStream>,
    pub error: Option<String>,
    debug_output: Option<Output>,
    debug_headless: bool,
}

pub fn valid_app(id: &str) -> bool { matches!(id, "xbox" | "media" | "virtua" | "games" | "phone" | "network" | "alice" | "android" | "box86" | "camera" | "neogeo" | "books") }

impl Session {
    pub fn take_keyboard_request(&mut self) -> Option<bool> {
        self.frame.as_mut()?.reader.as_mut()?.keyboard_request.take()
    }

    pub fn spawn(id: &str, path: Option<&Path>, width: usize, height: usize, slot:u8) -> io::Result<Self> {
        if !valid_app(id) || !(160..=4096).contains(&width) || !(120..=4096).contains(&height)
            || width.checked_mul(height).is_none_or(|pixels| pixels > 4 * 1024 * 1024) {
            return Err(invalid("unsupported application or viewport"));
        }
        if slot>6 || path.is_some_and(|path| id!="android" && !path.is_absolute()) { return Err(invalid("invalid session slot or application path")); }
        let root=if slot==0 {PathBuf::from(SESSION_ROOT)} else {PathBuf::from(format!("/run/diamond-app-{slot}/session"))};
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
        if slot!=0 {command.env("DIAMOND_APP_SLOT",slot.to_string());}
        command.arg("launch").arg(id);
        if let Some(path) = path {
            if matches!(id,"android"|"box86"|"virtua") {
                command.env("DIAMOND_LAUNCH_ENTRY",path);
            } else if id == "neogeo" {
                if path.parent() != Some(Path::new("/neogeo")) { return Err(invalid("invalid game shortcut")); }
                command.arg("--game").arg(path.file_name().ok_or_else(|| invalid("missing game ID"))?);
            } else { command.arg(path); }
        }
        let child = command.arg("--width").arg(width.to_string()).arg("--height").arg(height.to_string())
            .stdin(Stdio::null()).stdout(log.try_clone()?).stderr(log).process_group(0).spawn()?;
        // Allow display setup in addition to the supervisor's window deadline.
        let startup_limit=Duration::from_secs(if id=="box86" && path.is_some() {210} else {90});
        Ok(Self { child, slot, root, started: Instant::now(), startup_limit, stopping: None, reaped: false,
            width, height, frame: None, input: None, error: None, debug_output: None, debug_headless: false })
    }

    pub fn spawn_debug(id:&str,args:&[String],width:usize,height:usize,output:Output)->io::Result<Self> {
        let mut child=Command::new("/sbin/diamond-app")
            .args(["debug-launch",id,&width.to_string(),&height.to_string(),"--"])
            .args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
            .process_group(0).spawn()?;
        output.attach(&mut child);
        Ok(Self{child,slot:0,root:PathBuf::from(SESSION_ROOT),started:Instant::now(),startup_limit:Duration::from_secs(90),stopping:None,reaped:false,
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
    pub fn take_launch(&self, id:&str)->Option<PathBuf> {
        if self.slot==0 || self.closing() || !self.ready() {return None;}
        // Claim an atomic publication into the root-only session directory.
        // A guest cannot address another launcher, provide a shell command or
        // select its executable. The unprivileged launcher checks its library.
        let source=self.root.join("tmp/.diamond-open");
        if !source.exists() {return None;}
        let path=self.root.join("request");
        fs::rename(source,&path).ok()?;
        let file=OpenOptions::new().read(true).custom_flags(O_NOFOLLOW|0x800).open(&path);
        let _=fs::remove_file(path);
        let file=file.ok()?;
        let meta=file.metadata().ok()?;
        if !meta.is_file() || meta.uid()!=65534 || meta.mode()&0o077!=0 || meta.len()>=4096 {return None;}
        let mut item=String::new();
        file.take(4096).read_to_string(&mut item).ok()?;
        launch_item(id,&item)
    }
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
            if !status.success() && self.error.is_none() { self.error = read_supervisor_error(&self.root,self.child.id()); }
            if self.slot!=0 {let _=fs::remove_dir_all(&self.root);}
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
            if !self.ready() && self.started.elapsed() > self.startup_limit {
                self.fail("Application display did not become ready before its deadline");
            }
        }
        Ok(None)
    }

    fn connect(&mut self) -> io::Result<()> {
        // A boot-only update may be paired with an older single-session
        // supervisor. Accept its original endpoint only for this child PID.
        let legacy = self.slot!=0 && !self.root.join("ready").exists();
        let root = if legacy {Path::new(SESSION_ROOT)} else {self.root.as_path()};
        let marker = OpenOptions::new().read(true).custom_flags(O_NOFOLLOW).open(root.join("ready"))?;
        let meta = marker.metadata()?;
        if !meta.is_file() || meta.uid() != 0 || meta.mode() & 0o022 != 0 { return Err(invalid("untrusted app readiness marker")); }
        let mut pid = String::new(); marker.take(32).read_to_string(&mut pid)?;
        if pid != format!("{}\n", self.child.id()) { return Ok(()); }
        let frame = Frame::open(&root.join("scanout/Xvfb_screen0"), self.width, self.height)?;
        let input = UnixStream::connect(root.join("bridge/input.sock"))?;
        input.set_write_timeout(Some(Duration::from_millis(20)))?;
        if legacy {self.slot=0;self.root=PathBuf::from(SESSION_ROOT);}
        self.frame = Some(frame); self.input = Some(input);
        Ok(())
    }

    pub fn present(&mut self, pixels: &mut [u8], stride: usize, top: usize) -> io::Result<bool> {
        if self.closing() { return Ok(false); }
        if let Some(frame) = &mut self.frame { frame.copy_into(pixels, stride, top) } else { Ok(false) }
    }

    pub fn fills_content(&self, width: usize, height: usize, top: usize) -> bool {
        self.width == width && self.height.checked_add(top) == Some(height)
    }

    pub fn monitor_app(&mut self, now: Instant, timing: &mut SamplingTiming, reduced: bool) -> io::Result<bool> {
        if self.closing() { return Ok(true); }
        let Some(frame) = &mut self.frame else { return Ok(true); }; // starting spinner
        if frame.reader.is_none() && frame.monitor.current.is_none() {
            // Low-memory fallback keeps using the bounded synchronous path.
            match AppReader::start(&frame.file, &frame.layout) {
                Ok(reader) => frame.reader = Some(reader),
                Err(error) => eprintln!("Diamond: synchronous app reads: {error}"),
            }
        }
        if let Some(reader) = &mut frame.reader {
            reader.idle.reduced = reduced;
            #[cfg(target_os = "linux")]
            if let Some(input) = self.input.as_ref() { reader.update_damage(input, timing); }
            return Ok(reader.poll(now, timing)? || reader.current.is_none());
        }
        frame.monitor.poll(&frame.file, &frame.layout, now)
    }

    pub fn app_snapshot(&self) -> Option<Arc<Vec<u8>>> {
        if self.closing() { return None; }
        self.frame.as_ref()?.snapshot()
    }

    /// Freeze one complete XWD frame before parking the reader. CPU rendering
    /// also uses the validated frame layout, never the composited display with
    /// its notifications, keyboard or lock screen.
    pub fn preview_frame(&self) -> io::Result<Option<Arc<Vec<u8>>>> {
        if let Some(snapshot) = self.app_snapshot() { return Ok(Some(snapshot)); }
        if self.closing() { return Ok(None); }
        let Some(frame) = &self.frame else { return Ok(None); };
        let mut monitor = AppMonitor::default();
        monitor.poll(&frame.file, &frame.layout, Instant::now())?;
        Ok(monitor.snapshot())
    }

    pub fn reading_app(&self) -> bool {
        self.frame.as_ref().and_then(|frame| frame.reader.as_ref()).is_some_and(|r| r.pending)
    }

    pub fn redraw_stream(&self) -> Option<&UnixStream> {
        let reader = self.frame.as_ref()?.reader.as_ref()?;
        if reader.damage_enabled && !reader.pending && !reader.redraw {
            self.input.as_ref()
        } else { None }
    }

    pub fn pause_reader(&mut self) {
        if let Some(frame) = &mut self.frame { frame.reader = None; }
    }

    pub fn send(&mut self, command: &str) -> io::Result<()> {
        if command.len() > 300 || !command.ends_with('\n') || command[..command.len()-1].contains('\n')
            || command.bytes().any(|byte| byte != b'\n' && !(32..=126).contains(&byte)) {
            return Err(invalid("invalid input bridge command"));
        }
        if self.closing() { return Ok(()); }
        if let Some(input) = &mut self.input {
            input.write_all(command.as_bytes())?;
            if let Some(reader) = self.frame.as_mut().and_then(|frame| frame.reader.as_mut()) {
                reader.idle.repeats = 0;
                reader.next_probe = None;
                reader.redraw = true;
            }
        }
        Ok(())
    }
}

fn launch_item(id:&str, item:&str)->Option<PathBuf> {
    if item.is_empty() || item.len()>=4096 || item.chars().any(char::is_control) {return None;}
    let path=Path::new(item);
    if path.components().any(|p|p==std::path::Component::ParentDir){return None;}
    let engine=diamond_j36::virtua::guest_runtime(item)?;
    if id!="virtua" && id!=engine {return None;}
    Some(path.to_owned())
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
    #[test]
    fn launcher_entries_cannot_select_commands_or_other_app_types() {
        for (id, item) in [("android", "org.example.game"), ("virtua", "/tmp/SD/virtua/Run"),
                           ("box86", "/volumes/SD/windows/Example Game.exe")] {
            assert_eq!(launch_item(id, item).as_deref(), Some(Path::new(item)));
        }
        for (id, item) in [("android", "--run"), ("android", "bad..name"), ("android", "/tmp/file"),
                           ("box86", "cmd.exe"), ("box86", "/tmp/../file"), ("virtua", "/tmp/a\nb"),
                           ("usb-debug", "/tmp/file")] {
            assert_eq!(launch_item(id, item), None);
        }
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn damage_wakes_a_static_frame_even_during_a_pending_read() {
        let path = std::env::temp_dir().join(format!("diamond-damage-{}", std::process::id()));
        let mut data = header(2, 3, 8);
        data.resize(128, 1);
        fs::write(&path, data).unwrap();
        let writer = OpenOptions::new().write(true).open(&path).unwrap();
        let frame = Frame::open(&path, 2, 3).unwrap();
        fs::remove_file(path).unwrap();
        let (input, mut bridge) = UnixStream::pair().unwrap();
        let mut timing = SamplingTiming::default();
        let mut reader = AppReader::start(&frame.file, &frame.layout).unwrap();
        reader.update_damage(&input, &mut timing);
        assert!(!reader.damage_enabled); // earlier helper
        let now = Instant::now();
        reader.poll(now, &mut timing).unwrap();
        bridge.write_all(b"DTDH").unwrap();
        reader.update_damage(&input, &mut timing);
        assert!(reader.pending && reader.redraw && reader.damage_enabled);
        assert_eq!(reader.keyboard_request.take(), Some(false));
        bridge.write_all(b"P").unwrap();
        reader.update_damage(&input, &mut timing);
        assert_eq!(reader.keyboard_request.take(), Some(true));
        let idle = |reader: &mut AppReader, timing: &mut SamplingTiming| {
            let deadline = Instant::now() + Duration::from_secs(2);
            while reader.pending {
                reader.poll(now, timing).unwrap();
                assert!(Instant::now() < deadline);
                std::thread::yield_now();
            }
        };
        idle(&mut reader, &mut timing);
        assert_eq!((timing.reads, timing.damage_events), (2, 2));
        reader.poll(now + Duration::from_millis(900), &mut timing).unwrap();
        assert!(!reader.pending);
        writer.write_all_at(&[42], 104).unwrap();
        bridge.write_all(b"D").unwrap();
        reader.update_damage(&input, &mut timing);
        reader.poll(now, &mut timing).unwrap();
        idle(&mut reader, &mut timing);
        assert_eq!(reader.current.as_ref().unwrap()[0], 42);
        reader.poll(now + Duration::from_secs(1), &mut timing).unwrap();
        assert!(reader.pending); // fallback if an event is lost
    }

    #[test]
    fn unchanged_frames_back_off_and_changes_reset_the_delay() {
        let mut idle = IdleSamples::default();
        for _ in 0..7 { assert_eq!(idle.delay(true), Duration::ZERO); }
        for _ in 0..12 { idle.delay(true); }
        assert_eq!(idle.delay(true), Duration::from_millis(48));
        idle.reduced = true;
        assert_eq!(idle.delay(true), Duration::from_millis(120));
        assert_eq!(idle.delay(false), Duration::ZERO);
        assert_eq!(idle.delay(true), Duration::ZERO);
    }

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
    fn fullscreen_cpu_uses_complete_samples_and_preserves_the_status_strip() {
        let path = std::env::temp_dir().join(format!("diamond-cpu-frame-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        let mut bytes = header(2, 2, 12);
        bytes.resize(104, 0);
        for row in [1, 2] {
            bytes.extend_from_slice(&[row; 8]);
            bytes.extend_from_slice(&[99; 4]);
        }
        fs::write(&path, bytes).unwrap();
        let writer = OpenOptions::new().write(true).open(&path).unwrap();
        let mut frame = Frame::open(&path, 2, 2).unwrap();
        fs::remove_file(path).unwrap();
        frame.reader = Some(AppReader::start(&frame.file, &frame.layout).unwrap());
        let mut target = [90; 24];
        assert!(!frame.copy_into(&mut target, 8, 1).unwrap());
        assert_eq!(target, [90; 24]);
        let reader = frame.reader.as_mut().unwrap();
        reader.damage_enabled = true;
        let mut timing = SamplingTiming::default();
        let deadline = Instant::now() + Duration::from_secs(3);
        while !reader.poll(Instant::now(), &mut timing).unwrap() {
            assert!(Instant::now() < deadline);
            std::thread::yield_now();
        }
        // The next sample cannot be read. An overlay still uses the first
        // finished image, with no synchronous second read of the XWD.
        writer.set_len(104).unwrap();
        reader.redraw = true;
        assert!(!reader.poll(Instant::now(), &mut timing).unwrap());
        assert!(reader.pending);
        assert!(frame.copy_into(&mut target, 8, 1).unwrap());
        assert_eq!(target.as_slice(), [[90; 8], [1; 8], [2; 8]].concat());
        assert!(frame.pixels.is_empty());
    }
    #[test]
    fn background_reader_coalesces_requests_and_keeps_observing_idle_apps() {
        let path = std::env::temp_dir().join(format!("diamond-reader-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        let mut bytes = header(2, 3, 8);
        bytes.resize(104+24, 3);
        fs::write(&path, bytes).unwrap();
        let writer = OpenOptions::new().write(true).open(&path).unwrap();
        let frame = Frame::open(&path, 2, 3).unwrap();
        fs::remove_file(path).unwrap();
        let mut timing = SamplingTiming::default();
        let mut reader = AppReader::start(&frame.file, &frame.layout).unwrap();
        assert!(!reader.poll(Instant::now(), &mut timing).unwrap());
        assert!(reader.pending);
        let deadline = Instant::now() + Duration::from_secs(3);
        let wait = |reader: &mut AppReader, timing: &mut SamplingTiming| -> io::Result<()> {
            loop {
                if reader.poll(Instant::now(), timing)? { return Ok(()); }
                assert!(Instant::now() < deadline, "timed out waiting for app pixels");
                std::thread::sleep(Duration::from_millis(1));
            }
        };
        wait(&mut reader, &mut timing).unwrap();
        let first = reader.current.clone().unwrap();
        while timing.unchanged == 0 {
            assert!(Instant::now() < deadline);
            assert!(!reader.poll(Instant::now(), &mut timing).unwrap());
            std::thread::sleep(Duration::from_millis(1));
        }
        writer.write_all_at(&[9; 8], 104+16).unwrap();
        wait(&mut reader, &mut timing).unwrap();
        assert_eq!(first.as_slice(), &[3; 24]);
        assert_eq!(reader.current.as_ref().unwrap()[16..], [9; 8]);
        assert_eq!(timing.reads - timing.unchanged, 2);
        writer.set_len(104+12).unwrap();
        assert_eq!(wait(&mut reader,&mut timing).unwrap_err().kind(), io::ErrorKind::UnexpectedEof);
    }

    #[test]
    fn app_monitor_ignores_padding_but_finds_idle_changes_and_preserves_queued_frames() {
        let path = std::env::temp_dir().join(format!("diamond-monitor-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        let mut bytes = header(2, 3, 12);
        bytes.resize(104, 0);
        for row in 1..=3 {
            bytes.extend_from_slice(&[row; 8]);
            bytes.extend_from_slice(&[99; 4]);
        }
        fs::write(&path, bytes).unwrap();
        let writer = OpenOptions::new().write(true).open(&path).unwrap();
        let mut frame = Frame::open(&path, 2, 3).unwrap();
        fs::remove_file(path).unwrap();
        let start = Instant::now();
        let poll = |frame: &mut Frame, ms| {
            frame.monitor.poll(&frame.file, &frame.layout, start + Duration::from_millis(ms))
        };
        assert!(poll(&mut frame, 0).unwrap());
        let first = frame.monitor.snapshot().unwrap();
        assert_eq!(first.as_slice(), [[1; 8], [2; 8], [3; 8]].concat());
        writer.write_all_at(&[17; 4], 104 + 8).unwrap(); // padding only
        assert!(!poll(&mut frame, 1).unwrap());
        writer.write_all_at(&[4; 8], 104 + 12).unwrap();
        assert!(!poll(&mut frame, 2).unwrap()); // static polling interval
        assert!(poll(&mut frame, 17).unwrap()); // app changed without input
        let second = frame.monitor.snapshot().unwrap();
        assert_eq!(second.as_slice(), [[1; 8], [4; 8], [3; 8]].concat());
        writer.write_all_at(&[5; 8], 104).unwrap();
        assert!(poll(&mut frame, 18).unwrap());
        writer.write_all_at(&[6; 8], 104 + 24).unwrap();
        assert!(!poll(&mut frame, 19).unwrap()); // both older buffers still in use
        assert_eq!(first.as_slice(), [[1; 8], [2; 8], [3; 8]].concat());
        assert!(frame.pixels.is_empty(), "GPU polling must not allocate CPU compositing storage");
        drop(first);
        assert!(poll(&mut frame, 20).unwrap());
        let latest = frame.monitor.snapshot().unwrap();
        assert_eq!(latest.as_slice(), [[5; 8], [4; 8], [6; 8]].concat());
        // Switching to the CPU still composites into the correct partial layout.
        let mut target = [0x55; 48];
        frame.copy_into(&mut target,12,1).unwrap();
        assert_eq!(&target[..12], &[0x55;12]);
        for row in 0..3 {
            let start = 12 + row * 12;
            assert_eq!(&target[start..start + 8], &latest[row * 8..row * 8 + 8]);
            assert_eq!(&target[start + 8..start + 12], &[0x55; 4]);
        }
        drop(second);
        writer.set_len(104 + 24).unwrap();
        assert!(poll(&mut frame, 21).is_err());
        assert!(Arc::ptr_eq(&frame.monitor.snapshot().unwrap(), &latest));
    }
    #[test]
    fn app_pixels_and_cropped_taps_share_hardcoded_physical_landscape_points() {
        // The app is 1024x564 under the 36-pixel status strip. These physical
        // portrait coordinates are independent fixtures, not values computed
        // with Rotation::to_physical (which could hide a matching inverse bug).
        assert_eq!(super::super::APP_TOP, 36);
        let markers = [
            ((0, 0), (563, 0), (36, 1023)),
            ((1023, 0), (563, 1023), (36, 0)),
            ((0, 563), (0, 0), (599, 1023)),
            ((1023, 563), (0, 1023), (599, 0)),
            ((100, 200), (363, 100), (236, 923)),
        ];
        let path = std::env::temp_dir().join(format!("diamond-app-rotation-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        let mut bytes = header(1024, 564, 4096); bytes.resize(104 + 4096 * 564, 0);
        for (index, ((x, y), _, _)) in markers.iter().enumerate() {
            let offset = 104 + (y * 1024 + x) * 4;
            bytes[offset..offset + 4].copy_from_slice(&(0x123400u32 + index as u32).to_le_bytes());
        }
        fs::write(&path, bytes).unwrap();
        let mut frame = Frame::open(&path, 1024, 564).unwrap();
        let mut logical = vec![0; 1024 * 600 * 4];
        frame.copy_into(&mut logical, 4096, 36).unwrap();
        assert!(logical[..36 * 4096].iter().all(|byte| *byte == 0));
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
                assert_eq!((x, y), (*app_x, app_y + 36));
                let mut pointer = Pointer::new(); let now = Instant::now();
                assert_eq!(pointer.touch(content_touch(Touch::Down(x as i32, y as i32), 1024, 600, 36).unwrap(), now), vec![format!("M {app_x} {app_y}\n")]);
                assert_eq!(pointer.touch(content_touch(Touch::Up(x as i32, y as i32), 1024, 600, 36).unwrap(), now),
                    vec![format!("M {app_x} {app_y}\n"), "B 1 1\n".into(), "B 1 0\n".into()]);
            }
        }
        fs::remove_file(path).unwrap();
    }
    #[test]
    fn app_horizontal_drags_keep_the_same_x_axis_in_both_landscapes() {
        for (rotation, start, end) in [(Rotation::R90, (363, 100), (363, 320)),
                                      (Rotation::R270, (236, 923), (236, 703))] {
            let point = |(x, y)| rotation.from_physical(x, y, 600, 1024);
            let (sx, sy) = point(start); let (ex, ey) = point(end);
            assert_eq!((sx, sy, ex, ey), (100, 236, 320, 236));
            let mut pointer = Pointer::new(); let now = Instant::now();
            pointer.touch(content_touch(Touch::Down(sx as i32, sy as i32), 1024, 600, 36).unwrap(), now);
            assert_eq!(pointer.tick(now + Duration::from_millis(500)), vec!["M 100 200\n", "B 1 1\n"]);
            assert_eq!(pointer.touch(content_touch(Touch::Move(ex as i32, ey as i32), 1024, 600, 36).unwrap(), now), vec!["M 320 200\n"]);
            assert_eq!(pointer.touch(content_touch(Touch::Up(ex as i32, ey as i32), 1024, 600, 36).unwrap(), now), vec!["B 1 0\n"]);
        }
    }
    #[test]
    fn app_status_strip_is_excluded_and_held_contacts_clip_to_content_edges() {
        for (x, y) in [(100,35),(-1,200),(1024,200),(100,600)] {
            assert_eq!(content_touch(Touch::Down(x,y),1024,600,36),None);
        }
        assert_eq!(content_touch(Touch::Move(-5,20),1024,600,36),Some(Touch::Move(0,0)));
        assert_eq!(content_touch(Touch::Up(1100,800),1024,600,36),Some(Touch::Up(1023,563)));
        assert_eq!(content_touch(Touch::Cancel,1024,600,36),Some(Touch::Cancel));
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
    fn failed_supervisor_returns_silently_without_stealing_the_current_screen() {
        use super::super::{App,Page,ParkedApp,Rotation};
        for (page,parked,expected) in [
            (Page::Application("box86"),false,Page::Settings),
            (Page::Power,false,Page::Power),
            (Page::Device,true,Page::Device),
            (Page::Recent,true,Page::Home),
        ] {
            let mut app=App::new(true,Rotation::R0);
            app.page=page;
            app.app_return=Page::Settings;
            app.power_return=Page::Application("box86");
            if parked {app.parked_app=Some(ParkedApp{id:"box86",controls:(false,false)});}
            let mut child=Command::new("/bin/sh").args(["-c","exit 1"]).process_group(0).spawn().unwrap();
            assert!(!child.wait().unwrap().success());
            app.session=Some(Session{child,slot:0,root:PathBuf::from(SESSION_ROOT),started:Instant::now(),startup_limit:Duration::from_secs(90),stopping:None,reaped:false,width:640,height:444,
                frame:None,input:None,error:Some("private supervisor diagnostics".into()),debug_output:None,debug_headless:false});
            app.poll_session(640,480);
            assert!(app.session.is_none() && app.parked_app.is_none());
            assert_eq!(app.page,expected);
            assert!(app.notice.is_empty() && app.notice_pending.is_empty());
            if page==Page::Power {assert_eq!(app.power_return,Page::Settings);}
            if !parked && page!=Page::Power {
                app.launch("box86",None,640,480);
                assert_eq!(app.page,Page::Application("box86"));
            }
        }
    }
    #[test]
    fn crashed_guest_resumes_the_last_app_if_its_launcher_was_dismissed() {
        use super::super::{App,Page,Rotation};
        let mut app=App::new(true,Rotation::R0);
        app.launch("books",None,640,480);
        app.park_current(640,480);
        app.launch("box86",Some("/volumes/SD/windows/game.exe".into()),640,480);
        let mut child=Command::new("/bin/sh").args(["-c","exit 1"]).process_group(0).spawn().unwrap();
        child.wait().unwrap();
        app.session=Some(Session{child,slot:0,root:PathBuf::from(SESSION_ROOT),started:Instant::now(),startup_limit:Duration::from_secs(90),stopping:None,reaped:false,width:640,height:444,
            frame:None,input:None,error:Some("test guest exit".into()),debug_output:None,debug_headless:false});
        app.poll_session(640,480);
        assert_eq!(app.page,Page::Application("books"));
        assert!(app.parked_app.is_none() && app.app_path.is_none() && app.notice.is_empty());
    }

    #[test]
    fn close_leaves_the_spinner_and_replays_only_the_last_tile_after_reaping() {
        use super::super::{App,Page,Rotation};
        for navigate_away in [false,true] {
            let mut app=App::new(true,Rotation::R0);
            app.page=Page::Application("box86");
            app.app_return=Page::Home;
            let child=Command::new("/bin/sleep").arg("30").process_group(0).spawn().unwrap();
            app.session=Some(Session{child,slot:0,root:PathBuf::from(SESSION_ROOT),started:Instant::now(),startup_limit:Duration::from_secs(90),stopping:None,reaped:false,width:640,height:444,
                frame:None,input:None,error:None,debug_output:None,debug_headless:false});
            app.close_to(Page::Home,640,480);
            assert_eq!(app.page,Page::Home);
            assert!(app.session.as_ref().unwrap().closing());
            app.launch("android",None,640,480);
            app.launch("box86",None,640,480);
            assert_eq!(app.pending_launch,Some("box86"));
            if navigate_away {app.page=Page::Settings;}
            app.session.as_mut().unwrap().child.wait().unwrap();
            app.poll_session(640,480);
            assert_eq!(app.page,if navigate_away {Page::Settings}else{Page::Application("box86")});
            assert!(app.pending_launch.is_none()&&app.notice.is_empty());
        }
    }
    #[test]
    fn session_stop_reaps_its_owned_child_without_terminating_an_unrelated_process() {
        let child=Command::new("/bin/sleep").arg("30").process_group(0).spawn().unwrap();
        let mut unrelated=Command::new("/bin/sleep").arg("30").process_group(0).spawn().unwrap();
        let mut session=Session{child,slot:0,root:PathBuf::from(SESSION_ROOT),started:Instant::now(),startup_limit:Duration::from_secs(90),stopping:None,reaped:false,width:1024,height:522,frame:None,input:None,error:None,debug_output:None,debug_headless:false};
        session.stop();assert!(session.closing());
        let deadline=Instant::now()+Duration::from_secs(2);
        while session.poll().unwrap().is_none(){assert!(Instant::now()<deadline);std::thread::sleep(Duration::from_millis(5));}
        assert!(session.reaped);assert!(unrelated.try_wait().unwrap().is_none());
        unrelated.kill().unwrap();unrelated.wait().unwrap();
    }
}
