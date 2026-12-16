// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Linux evdev adapter: Goodix and Silead multitouch, legacy ABS touch and
// keyboard/board keys. Input ranges are queried; panel dimensions are not
// assumed to equal the controller's raw coordinate range.

use super::fbdev::Rotation;
use super::calibration::Calibration;
use super::physical_gamepad;
use std::{fs::{self, File, OpenOptions}, io::{self, Read, Write},
    os::{fd::AsRawFd, raw::{c_int, c_long, c_ulong}, unix::fs::{MetadataExt,OpenOptionsExt}},
    path::PathBuf, sync::mpsc, thread, time::{Duration, Instant}};

extern "C" { fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int; }

// Wait without consuming any events. The regular input loop still owns
// decoding, contact cancellation and handling disconnected devices.
#[cfg(target_os="linux")]
fn wait_readable(fds: impl Iterator<Item = c_int>, timeout: Duration) -> bool {
    #[repr(C)]
    #[derive(Clone, Copy)]
    struct PollFd { fd: c_int, events: i16, revents: i16 }
    extern "C" { fn poll(fds: *mut PollFd, n: c_ulong, timeout: c_int) -> c_int; }
    let mut watch = [PollFd { fd: -1, events: 1, revents: 0 }; 32]; // POLLIN
    let mut count = 0;
    for fd in fds {
        if count == watch.len() { return false; }
        watch[count].fd = fd;
        count += 1;
    }
    if count == 0 { return false; }
    let ms = timeout.as_millis().min(c_int::MAX as u128) as c_int;
    // SAFETY: poll receives the initialized prefix of a live C-layout array.
    let result = unsafe { poll(watch.as_mut_ptr(), count as c_ulong, ms) };
    result >= 0 || io::Error::last_os_error().kind() == io::ErrorKind::Interrupted
}

const EV_SYN: u16 = 0;
const EV_KEY: u16 = 1;
const EV_ABS: u16 = 3;
const SYN_REPORT: u16 = 0;
const SYN_MT_REPORT: u16 = 2;
const SYN_DROPPED: u16 = 3;
// QEMU's absolute virtio tablet reports contact as BTN_LEFT.
const BTN_TOUCH: u16 = if cfg!(feature = "diamond-virtual") { 0x110 } else { 330 };
const ABS_X: u16 = 0;
const ABS_Y: u16 = 1;
const ABS_MT_SLOT: u16 = 47;
const ABS_MT_POSITION_X: u16 = 53;
const ABS_MT_POSITION_Y: u16 = 54;
const ABS_MT_TRACKING_ID: u16 = 57;
const TRACE_PATH:&str="/run/diagnostics/touch-input.log";
const TRACE_REQUEST:&str="/run/diagnostics/touch-trace";
const TRACE_LIMIT:usize=64*1024;
const TRACE_RECORDS:usize=96;

// Write only metadata and completed/cancelled gesture summaries, never every
// motion packet. The budget is shared by all devices and cannot grow the log
// without bound. An explicit empty touch-trace file starts another capture.
struct TraceLog { file:Option<File>, bytes:usize, remaining:usize }
impl TraceLog {
    fn new()->Self {
        let file=match fs::create_dir_all("/run/diagnostics").and_then(|_|File::create(TRACE_PATH)) {
            Ok(file)=>Some(file),Err(error)=>{eprintln!("Diamond: touch mapping log unavailable: {error}");None},
        };
        let mut value=Self{file,bytes:0,remaining:TRACE_RECORDS};
        value.record(format!("Diamond touch mapping v3 for {}. Calibration uses normalized evdev coordinates. Native is the panel, logical is the displayed landscape.\n", super::TABLET));
        value.record(format!("kernel={} capture_limit_bytes={TRACE_LIMIT} capture_limit_records={TRACE_RECORDS}\n",
            fs::read_to_string("/proc/sys/kernel/osrelease").unwrap_or_default().trim()));
        value
    }
    fn active(&self)->bool {self.file.is_some()&&self.remaining>0&&self.bytes<TRACE_LIMIT}
    fn record(&mut self,line:String) {
        if !self.active(){return;}
        if self.bytes.saturating_add(line.len())>TRACE_LIMIT {self.remaining=0;return;}
        if self.file.as_mut().unwrap().write_all(line.as_bytes()).is_err(){self.file=None;return;}
        self.bytes+=line.len();self.remaining-=1;
    }
}

#[derive(Clone,Copy,Debug)]
struct TraceGesture { start:(i32,i32), last:(i32,i32), frames:u32, clipped_frames:u32 }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Axis { pub minimum: i32, pub maximum: i32 }

impl Axis {
    fn normalized(self,value:i32)->f64 {
        (i64::from(value.clamp(self.minimum,self.maximum))-i64::from(self.minimum)) as f64
            /(i64::from(self.maximum)-i64::from(self.minimum)) as f64
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Protocol { Slots(usize), TypeA, Single }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Touch { Down(i32, i32), Move(i32, i32), Up(i32, i32), Cancel }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Event {
    Touch(Touch),
    // Raw normalized samples for the guide; never dashboard/app coordinates.
    CalibrationTouch(Touch),
    Key(u16),SelectReleased,Power(bool),Controller(physical_gamepad::Report),
}
fn touch_event(touch:Touch,capture:bool)->Event {if capture {Event::CalibrationTouch(touch)}else{Event::Touch(touch)}}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ContactPoint { pub id: i32, pub x: i32, pub y: i32 }

#[derive(Clone, Copy, Debug, Default)]
struct Contact { active: bool, id: i32, x: Option<i32>, y: Option<i32> }

#[derive(Clone, Copy, Debug)]
struct RawEvent { kind: u16, code: u16, value: i32 }

fn decode_event(bytes: &[u8], word_bytes: usize) -> Option<RawEvent> {
    let at = word_bytes.checked_mul(2)?;
    if !matches!(word_bytes, 4 | 8) || bytes.len() != at + 8 { return None; }
    Some(RawEvent { kind: u16::from_ne_bytes(bytes[at..at+2].try_into().ok()?),
        code: u16::from_ne_bytes(bytes[at+2..at+4].try_into().ok()?),
        value: i32::from_ne_bytes(bytes[at+4..at+8].try_into().ok()?) })
}

pub struct Decoder {
    protocol: Protocol,
    x: Axis,
    y: Axis,
    width: usize,
    height: usize,
    rotation: Rotation,
    calibration: Calibration,
    capture:bool,
    slots: Vec<Contact>,
    slot: usize,
    current: Contact,
    frame: Vec<Contact>,
    pointer: Option<(i32, i32)>,
    pointer_id: Option<i32>,
    button: bool,
    button_seen: bool,
    button_supported: bool,
    dropping: bool,
    suppress: bool,
    needs_resync: bool,
    contacts: Vec<ContactPoint>,
    contacts_suppressed: bool,
    contact_frames: Vec<Vec<ContactPoint>>,
    trace_enabled:bool,
    trace_gesture:Option<TraceGesture>,
    trace_lines:Vec<String>,
}

impl Decoder {
    pub fn new(protocol: Protocol, x: Axis, y: Axis, width: usize, height: usize,
               rotation: Rotation) -> io::Result<Self> {
        if x.maximum <= x.minimum || y.maximum <= y.minimum || width == 0 || height == 0
            || matches!(protocol, Protocol::Slots(n) if n == 0 || n > 32) {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid touch ranges or slot count"));
        }
        Ok(Self { protocol, x, y, width, height, rotation,calibration:Calibration::default(),capture:false,
            slots: vec![Contact::default(); match protocol { Protocol::Slots(n) => n, _ => 0 }],
            slot: 0, current: Contact::default(), frame: Vec::new(), pointer: None, pointer_id: None,
            button: false, button_seen: false, button_supported: protocol == Protocol::Single,
            dropping: false, suppress: false, needs_resync: false,
            contacts: Vec::new(), contacts_suppressed: false, contact_frames:Vec::new(),
            trace_enabled:false,trace_gesture:None,trace_lines:Vec::new() })
    }

    fn set_rotation(&mut self, rotation: Rotation) {
        self.finish_trace("mapping-change");
        let held=self.suppress || self.contacts_suppressed || self.dropping || self.needs_resync
            || self.pointer.is_some() || match self.protocol {
                Protocol::Slots(_)=>self.slots.iter().any(|contact|contact.active),
                Protocol::TypeA=>self.current.active || self.frame.iter().any(|contact|contact.active),
                Protocol::Single=>self.button,
            };
        self.rotation = rotation;
        self.pointer = None;
        self.pointer_id = None;
        // A held finger must release under the new transform. When all fingers
        // have already released (the normal end of calibration), consuming the
        // next new tap would make the corrected touchscreen seem unresponsive.
        self.suppress = held;
        self.contacts.clear();
        self.contacts_suppressed = held;
        self.contact_frames.clear();
    }

    fn set_capture(&mut self,capture:bool) {
        if self.capture==capture{return;}
        self.finish_trace("capture-change");
        self.capture=capture;self.set_rotation(self.rotation);
    }

    fn set_calibration(&mut self, calibration:Calibration) {
        self.finish_trace("calibration-change");
        self.calibration=calibration;
        // Changing the transform cannot turn an already-held finger into a
        // tap on the newly mapped control. Multitouch overlays reset too.
        self.set_rotation(self.rotation);
    }

    fn point(&self,x:i32,y:i32)->(i32,i32) {
        let(x,y)=(self.x.normalized(x),self.y.normalized(y));
        if self.capture {
            return ((x*super::calibration::SAMPLE_MAX as f64).round() as i32,
                (y*super::calibration::SAMPLE_MAX as f64).round() as i32);
        }
        let (x,y)=self.calibration.apply(x,y);
        let (x,y)=self.rotation.from_physical(
            (x*(self.width-1) as f64).round() as usize,
            (y*(self.height-1) as f64).round() as usize,self.width,self.height);
        (x as i32,y as i32)
    }

    fn trace_metadata(&self)->String {
        format!("protocol={:?} evdev_x={}..{} evdev_y={}..{} native={}x{} rotation={} dispatch={} calibration={}\n",
            self.protocol,self.x.minimum,self.x.maximum,self.y.minimum,self.y.maximum,self.width,self.height,
            self.rotation.degrees(),if self.capture{"calibration-raw"}else{"logical"},self.calibration.encode())
    }

    fn trace_point(&self,raw:(i32,i32))->String {
        let normalized=(self.x.normalized(raw.0),self.y.normalized(raw.1));
        let native=self.calibration.apply(normalized.0,normalized.1);
        let native=((native.0*(self.width-1) as f64).round() as usize,
            (native.1*(self.height-1) as f64).round() as usize);
        let logical=self.rotation.from_physical(native.0,native.1,self.width,self.height);
        format!("evdev=({},{}),normalized=({:.5},{:.5}),native=({},{}),logical=({},{})",
            raw.0,raw.1,normalized.0,normalized.1,native.0,native.1,logical.0,logical.1)
    }

    fn finish_trace(&mut self,reason:&str) {
        if let Some(gesture)=self.trace_gesture.take() {
            // A single read contains at most 64 evdev records, but retain an
            // independent cap even if the batch size changes later.
            if self.trace_enabled&&self.trace_lines.len()<16 {
                self.trace_lines.push(format!("gesture {reason} frames={} out_of_range_frames={} start=[{}] end=[{}]\n",
                    gesture.frames,gesture.clipped_frames,self.trace_point(gesture.start),self.trace_point(gesture.last)));
            }
        }
    }

    fn trace_frame(&mut self,raw:Option<(i32,i32)>,event:Option<Touch>)->Option<Touch> {
        if !self.trace_enabled {self.trace_gesture=None;return event;}
        if let Some(raw)=raw {
            let clipped=u32::from(raw.0<self.x.minimum||raw.0>self.x.maximum||raw.1<self.y.minimum||raw.1>self.y.maximum);
            if matches!(event,Some(Touch::Down(..))) {
                self.trace_gesture=Some(TraceGesture{start:raw,last:raw,frames:1,clipped_frames:clipped});
            }else if let Some(gesture)=&mut self.trace_gesture {
                gesture.last=raw;gesture.frames=gesture.frames.saturating_add(1);
                gesture.clipped_frames=gesture.clipped_frames.saturating_add(clipped);
            }
        }
        match event {
            Some(Touch::Up(..))=>self.finish_trace("release"),
            Some(Touch::Cancel)=>self.finish_trace("cancel"),_=>{},
        }
        event
    }

    fn finish_frame(&mut self) -> Option<Touch> {
        let contacts: Vec<Contact> = match self.protocol {
            Protocol::Slots(_) => self.slots.iter().copied().filter(|c| c.active).collect(),
            Protocol::TypeA => {
                if self.current.active && self.current.x.is_some() && self.current.y.is_some() {
                    self.frame.push(self.current);
                }
                self.current = Contact::default();
                let result = std::mem::take(&mut self.frame);
                if self.button_seen && !self.button { Vec::new() } else { result }
            }
            Protocol::Single => if self.button { vec![self.current] } else { Vec::new() },
        };
        let raw=contacts.first().and_then(|contact|Some((contact.x?,contact.y?)));
        // Menus keep their single-finger cancellation semantics. The explicit
        // gamepad overlay can separately consume the complete, synchronized
        // slot frame for independent stick/button fingers. Dropped frames and
        // orientation changes suppress both paths until all contacts release.
        self.contacts.clear();
        if self.contacts_suppressed {
            if contacts.is_empty() { self.contacts_suppressed = false; }
        } else if matches!(self.protocol, Protocol::Slots(_)) || contacts.len() <= 1 {
            for contact in &contacts {
                if let (Some(x),Some(y))=(contact.x,contact.y) {
                    let (x,y)=self.point(x,y);
                    self.contacts.push(ContactPoint{id:contact.id,x,y});
                }
            }
        }
        self.contact_frames.push(self.contacts.clone());
        if contacts.len() > 1 {
            self.suppress = true;
            self.pointer_id = None;
            let event=self.pointer.take().map(|_| Touch::Cancel);
            return self.trace_frame(raw,event);
        }
        if self.suppress {
            if contacts.is_empty() { self.suppress = false; }
            self.pointer_id = None;
            let event=self.pointer.take().map(|_| Touch::Cancel);
            return self.trace_frame(raw,event);
        }
        let identity = contacts.first().map(|contact| contact.id);
        if self.pointer.is_some() && identity.is_some() && self.pointer_id != identity {
            self.pointer = None;
            self.pointer_id = None;
            self.suppress = true;
            return self.trace_frame(raw,Some(Touch::Cancel));
        }
        let point = contacts.first().and_then(|contact| Some((contact.x?, contact.y?)))
            .map(|(x,y)| self.point(x,y));
        let event=match (self.pointer, point) {
            (None, Some((x,y))) => { self.pointer = point; self.pointer_id = identity; Some(Touch::Down(x,y)) }
            (Some(old), Some((x,y))) if old != (x,y) => { self.pointer = point; Some(Touch::Move(x,y)) }
            (Some((x,y)), None) => { self.pointer = None; self.pointer_id = None; Some(Touch::Up(x,y)) }
            _ => None,
        };
        self.trace_frame(raw,event)
    }

    fn feed(&mut self, event: RawEvent) -> Option<Touch> {
        if event.kind == EV_SYN && event.code == SYN_DROPPED {
            self.finish_trace("syn-dropped");
            self.dropping = true;
            self.suppress = true;
            self.current = Contact::default();
            self.frame.clear();
            self.pointer = None;
            self.pointer_id = None;
            self.contacts.clear();
            self.contacts_suppressed = true;
            self.contact_frames.push(Vec::new());
            return Some(Touch::Cancel);
        }
        if self.dropping {
            if event.kind == EV_SYN && event.code == SYN_REPORT {
                self.dropping = false;
                self.needs_resync = true;
            }
            return None;
        }
        if event.kind == EV_KEY && event.code == BTN_TOUCH {
            self.button = event.value != 0;
            self.button_seen = true;
            self.button_supported = true;
        }
        if event.kind == EV_ABS {
            if let Protocol::Slots(_) = self.protocol {
                if event.code == ABS_MT_SLOT {
                    self.slot = usize::try_from(event.value).unwrap_or(usize::MAX);
                } else if let Some(contact) = self.slots.get_mut(self.slot) {
                    match event.code {
                        ABS_MT_TRACKING_ID => {
                            // evdev suppresses unchanged ABS values even across
                            // tracking IDs. Preserve each slot's coordinate
                            // cache so a stationary axis need not be repeated.
                            contact.active = event.value >= 0;
                            contact.id = event.value;
                        }
                        ABS_MT_POSITION_X => contact.x = Some(event.value),
                        ABS_MT_POSITION_Y => contact.y = Some(event.value),
                        _ => {},
                    }
                }
            } else {
                match event.code {
                    ABS_MT_TRACKING_ID if self.protocol == Protocol::TypeA => {
                        self.current.id = event.value; self.current.active = event.value >= 0;
                    }
                    ABS_MT_POSITION_X if self.protocol == Protocol::TypeA => {
                        self.current.x = Some(event.value); self.current.active = true;
                    }
                    ABS_MT_POSITION_Y if self.protocol == Protocol::TypeA => {
                        self.current.y = Some(event.value); self.current.active = true;
                    }
                    ABS_X if self.protocol == Protocol::Single => self.current.x = Some(event.value),
                    ABS_Y if self.protocol == Protocol::Single => self.current.y = Some(event.value),
                    _ => {},
                }
            }
        }
        if event.kind == EV_SYN && event.code == SYN_MT_REPORT && self.protocol == Protocol::TypeA {
            if self.current.active && self.current.x.is_some() && self.current.y.is_some() {
                if self.frame.len() < 33 { self.frame.push(self.current); }
            }
            self.current = Contact::default();
        }
        if event.kind == EV_SYN && event.code == SYN_REPORT { return self.finish_frame(); }
        None
    }

    fn batch(&mut self, bytes: &[u8], word_bytes: usize) -> (Vec<Event>, bool) {
        let mut result = Vec::new();
        for record in bytes.chunks_exact(word_bytes * 2 + 8) {
            if let Some(raw) = decode_event(record, word_bytes) {
                let was_dropping = self.dropping;
                if let Some(event) = self.feed(raw) { result.push(touch_event(event,self.capture)); }
                // The actual Goodix device also advertises the tablet's
                // capacitive Menu/Back/Home keys, separately from MT contacts.
                if !was_dropping && raw.kind == EV_KEY && raw.value == 1
                    && matches!(raw.code, 139 | 158 | 172) { result.push(Event::Key(raw.code)); }
                if self.needs_resync {
                    // The ioctl state can be newer than any later record in
                    // this buffer. Those records must not replay as new taps.
                    return (result, true);
                }
            }
        }
        (result, false)
    }

    fn resync(&mut self, file: &File, after_drop: bool) {
        self.needs_resync = false;self.dropping=false;
        if let Protocol::Slots(count) = self.protocol {
            let query = |code: u16| -> io::Result<Vec<i32>> {
                let mut values = vec![0i32; count + 1];
                values[0] = i32::from(code);
                let request = 0x8000_450au64 | ((values.len() * 4) as u64) << 16;
                if unsafe { ioctl(file.as_raw_fd(), request as c_ulong, values.as_mut_ptr()) } < 0 {
                    Err(io::Error::last_os_error())
                } else { Ok(values) }
            };
            if let (Ok(ids), Ok(xs), Ok(ys)) = (query(ABS_MT_TRACKING_ID), query(ABS_MT_POSITION_X), query(ABS_MT_POSITION_Y)) {
                for (index, contact) in self.slots.iter_mut().enumerate() {
                    let id = ids[index + 1];
                    *contact = Contact { active: id >= 0, id, x: Some(xs[index+1]), y: Some(ys[index+1]) };
                }
                let mut values = [0i32; 6];
                if unsafe { ioctl(file.as_raw_fd(), 0x8018_456f as c_ulong, values.as_mut_ptr()) } >= 0
                    && values[0] >= 0 && (values[0] as usize) < count { self.slot = values[0] as usize; }
                // A held finger after a dropped frame must be released before
                // it can activate any UI control, including EDL confirmation.
                self.suppress = after_drop || self.slots.iter().any(|c| c.active);
                self.contacts_suppressed = self.suppress;
            } else {
                eprintln!("Diamond: touch resync failed; waiting for tracked contacts to release: {}", io::Error::last_os_error());
            }
        } else if self.button_supported {
            let mut held = [0u8; 96];
            if unsafe { ioctl(file.as_raw_fd(), 0x8060_4518 as c_ulong, held.as_mut_ptr()) } >= 0 {
                self.button = held[BTN_TOUCH as usize / 8] & (1 << (BTN_TOUCH % 8)) != 0;
                self.button_seen = true;
                self.suppress = after_drop || self.button;
                self.contacts_suppressed = self.suppress;
            }
        }
    }
}

fn axis(file: &File, code: u16) -> io::Result<Axis> {
    let mut values = [0i32; 6];
    let request = 0x8018_4500 as c_ulong | (0x40 + c_ulong::from(code));
    if unsafe { ioctl(file.as_raw_fd(), request, values.as_mut_ptr()) } < 0 {
        return Err(io::Error::last_os_error());
    }
    if values[2] <= values[1] { return Err(io::Error::new(io::ErrorKind::InvalidData, "empty evdev axis range")); }
    Ok(Axis { minimum: values[1], maximum: values[2] })
}

fn test_bit(bytes: &[u8], code: usize) -> bool {
    bytes.get(code / 8).map(|b| b & (1 << (code % 8)) != 0).unwrap_or(false)
}

// Opening an evdev node can wake the underlying sensor. Avoid doing that
// on every hotplug scan for unrelated sensors and headset switches. All
// supported controllers must emit EV_KEY. Some kernels return a blank
// key bitmap for sensors, so check the event types independently.
fn lacks_key_events(events: &str) -> bool {
    u64::from_str_radix(events.trim(), 16).is_ok_and(|bits| bits & (1 << EV_KEY) == 0)
}

struct Device {
    node: Node,
    file: File,
    path: PathBuf,
    touch: Option<Decoder>,
    controller:Option<physical_gamepad::Decoder>,id:u64,
    resync_pending: bool,
}

// O_NONBLOCK only affects event reads. Driver open, sysfs and evdev
// capability queries can sleep. Keep one scan in flight and leave every
// active descriptor on the input thread throughout discovery.
type Node = (u64, u64);
type Known = Vec<(u64, PathBuf, Node)>;
fn node(meta: fs::Metadata) -> Node { (meta.ino(), meta.rdev()) }

#[derive(Default)]
struct Scan {
    removed: Vec<u64>,
    added: Vec<(Device, String)>,
    messages: Vec<String>,
    restart_trace: bool,
    elapsed: Duration,
}

impl Scan {
    fn discover(&mut self, mut known: Known, width: usize, height: usize) {
        self.restart_trace = fs::remove_file(TRACE_REQUEST).is_ok();
        known.retain(|(id, path, identity)| {
            let present = fs::metadata(path).map(node).ok() == Some(*identity);
            if !present { self.removed.push(*id); }
            present
        });
        let Ok(entries) = fs::read_dir("/dev/input") else { return; };
        let mut paths: Vec<_> = entries.take(128).filter_map(Result::ok)
            .filter(|e| e.file_name().to_string_lossy().strip_prefix("event")
                .is_some_and(|n| !n.is_empty() && n.chars().all(|c| c.is_ascii_digit())))
            .map(|e| e.path()).collect();
        paths.sort();
        for path in paths {
            if known.iter().any(|(_,p,_)| *p == path) { continue; }
            let sys_name = PathBuf::from("/sys/class/input").join(path.file_name().unwrap()).join("device/name");
            let name = fs::read_to_string(&sys_name).unwrap_or_default().trim().to_owned();
            let is_touch = (super::BOARD.accepts_touch)(&name, &sys_name);
            let is_keys = super::BOARD.keypad(&name);
            if !is_touch && !is_keys {
                let capabilities = sys_name.with_file_name("capabilities");
                if fs::read_to_string(capabilities.join("ev")).is_ok_and(|ev| lacks_key_events(&ev))
                    || fs::read_to_string(capabilities.join("key")).is_ok_and(|keys| physical_gamepad::lacks_face_buttons(&keys))
                { continue; }
            }
            let file=match OpenOptions::new().read(true).custom_flags(0x800).open(&path) {
                Ok(file)=>file,Err(error)=>{self.messages.push(format!("device={} open failed: {error}\n",path.display()));continue;},
            };
            let controller=if is_touch{None}else{physical_gamepad::Decoder::open(&file)};
            if !is_touch&&!is_keys&&controller.is_none(){continue;}
            let touch = if is_touch {
                let mut bits = [0u8; 16];
                if unsafe { ioctl(file.as_raw_fd(), 0x8010_4523 as c_ulong, bits.as_mut_ptr()) } < 0 { continue; }
                let mt = test_bit(&bits, ABS_MT_POSITION_X as usize) && test_bit(&bits, ABS_MT_POSITION_Y as usize);
                let (xcode, ycode, protocol) = if mt {
                    let protocol = if test_bit(&bits, ABS_MT_SLOT as usize) {
                        let mut values = [0i32; 6];
                        if unsafe { ioctl(file.as_raw_fd(), 0x8018_456f as c_ulong, values.as_mut_ptr()) } < 0
                            || values[1] != 0 || !(0..32).contains(&values[2]) { continue; }
                        Protocol::Slots(values[2] as usize + 1)
                    } else { Protocol::TypeA };
                    (ABS_MT_POSITION_X, ABS_MT_POSITION_Y, protocol)
                } else if test_bit(&bits, ABS_X as usize) && test_bit(&bits, ABS_Y as usize) {
                    (ABS_X, ABS_Y, Protocol::Single)
                } else { continue; };
                let (x,y)=match (axis(&file,xcode),axis(&file,ycode)) {
                    (Ok(x),Ok(y))=>(x,y),(x,y)=>{self.messages.push(format!("device={} axis query failed: x={x:?} y={y:?}\n",path.display()));continue;},
                };
                match Decoder::new(protocol, x, y, width, height, Rotation::R0) {
                    Ok(mut decoder) => {
                        let mut keys = [0u8; 96];
                        if unsafe { ioctl(file.as_raw_fd(), 0x8060_4521 as c_ulong, keys.as_mut_ptr()) } >= 0 {
                            decoder.button_supported = test_bit(&keys, BTN_TOUCH as usize);
                        }
                        if protocol == Protocol::Single && !decoder.button_supported { continue; }
                        decoder.suppress = true;
                        decoder.contacts_suppressed = true;
                        Some(decoder)
                    }
                    Err(_) => continue,
                }
            } else { None };
            let Ok(identity) = file.metadata().map(node) else { continue; };
            if fs::metadata(&path).map(node).ok() != Some(identity) { continue; }
            self.added.push((Device { node:identity, file, path, touch, controller,
                id:0, resync_pending:false }, name));
        }
    }
}

struct Discovery {
    request: mpsc::SyncSender<Known>,
    result: mpsc::Receiver<Scan>,
    pending: bool,
    next: Instant,
}
impl Discovery {
    fn start(probe: impl Fn(&mut Scan, Known) + Send + 'static) -> io::Result<Self> {
        let (request, requests) = mpsc::sync_channel(1);
        let (results, result) = mpsc::sync_channel(1);
        thread::Builder::new().name("input-discovery".into()).spawn(move || {
            while let Ok(known) = requests.recv() {
                let start = Instant::now();
                let mut scan = Scan::default();
                probe(&mut scan, known);
                scan.elapsed = start.elapsed();
                if results.send(scan).is_err() { break; }
            }
        })?;
        Ok(Self { request, result, pending:false, next:Instant::now() })
    }

    fn poll(&mut self, now: Instant, devices: &[Device]) -> Option<Scan> {
        if self.pending {
            let scan = self.result.try_recv().ok()?;
            self.pending = false;
            self.next = now + Duration::from_secs(2);
            return Some(scan);
        }
        if now >= self.next {
            let known = devices.iter().map(|d| (d.id, d.path.clone(), d.node)).collect();
            self.pending = self.request.try_send(known).is_ok();
        }
        None
    }
}

pub struct Input {
    devices: Vec<Device>,
    discovery: Discovery,
    max_scan: Duration,
    rotation: Rotation,
    calibration:Calibration,
    capture:bool,
    event_buffer:[u8;1536],
    pub description: String,
    contact_frames:Vec<Vec<ContactPoint>>,
    trace:TraceLog,
    pending:Vec<Event>,next_device_id:u64,
}

impl Input {
    pub fn new(width: usize, height: usize, rotation: Rotation) -> io::Result<Self> {
        let discovery = Discovery::start(move |scan, known| scan.discover(known, width, height))?;
        Ok(Self { devices: Vec::new(), discovery, max_scan: Duration::ZERO, rotation,
            calibration:Calibration::default(),capture:false,event_buffer:[0;1536],
            description: super::TOUCH_WAIT.into(),contact_frames:Vec::new(),trace:TraceLog::new(),pending:Vec::new(),next_device_id:1 })
    }
    pub fn controller_connected(&self)->bool{self.devices.iter().any(|device|device.controller.is_some())}
    pub fn touch_connected(&self)->bool{self.devices.iter().any(|device|device.touch.is_some())}

    pub fn set_rotation(&mut self,rotation:Rotation) {
        if self.rotation==rotation{return;}
        self.rotation=rotation;self.contact_frames.clear();
        for device in &mut self.devices {
            if let Some(touch)=&mut device.touch {
                touch.set_rotation(rotation);
                for line in touch.trace_lines.drain(..){self.trace.record(line);}
                self.trace.record(touch.trace_metadata());
                // Records queued while the previous orientation was visible
                // cannot activate a target after the new frame is committed.
                device.resync_pending=true;
            }
        }
    }

    pub fn discard_pending_contacts(&mut self) {
        self.contact_frames.clear();
        for device in &mut self.devices {
            if let Some(touch)=&mut device.touch {
                touch.finish_trace("display-ownership-transition");
                // The orientation can stay the same while the visible owner
                // changes. A finger held across that boundary is not a new
                // press on the newly revealed dashboard/application.
                touch.set_rotation(self.rotation);
                for line in touch.trace_lines.drain(..){self.trace.record(line);}
                device.resync_pending=true;
            }
        }
    }

    pub fn set_calibration_capture(&mut self,capture:bool) {
        if self.capture==capture{return;}
        self.capture=capture;self.contact_frames.clear();
        for device in &mut self.devices {if let Some(touch)=&mut device.touch{
            touch.set_capture(capture);
            for line in touch.trace_lines.drain(..){self.trace.record(line);}
            self.trace.record(touch.trace_metadata());
        }}
    }

    pub fn set_calibration(&mut self,calibration:Calibration) {
        if calibration==self.calibration{return;}
        self.calibration=calibration;
        self.contact_frames.clear();
        for device in &mut self.devices {
            if let Some(touch)=&mut device.touch{
                touch.set_calibration(calibration);
                for line in touch.trace_lines.drain(..){self.trace.record(line);}
                self.trace.record(touch.trace_metadata());
            }
        }
    }

    pub fn contacts(&self) -> Vec<ContactPoint> {
        self.devices.iter().find_map(|device|device.touch.as_ref())
            .map(|decoder|decoder.contacts.clone()).unwrap_or_default()
    }
    pub fn take_contact_frames(&mut self)->Vec<Vec<ContactPoint>> {std::mem::take(&mut self.contact_frames)}

    fn poll_discovery(&mut self, now: Instant) {
        if let Some(scan) = self.discovery.poll(now, &self.devices) {
            self.max_scan = self.max_scan.max(scan.elapsed);
            if scan.restart_trace {
                self.trace = TraceLog::new();
                for device in &mut self.devices {if let Some(touch)=&mut device.touch{
                    touch.trace_gesture=None;touch.trace_lines.clear();
                    self.trace.record(format!("device={} {}",device.path.display(),touch.trace_metadata()));
                }}
            }
            for line in scan.messages { self.trace.record(line); }
            self.devices.retain(|device| {
                if !scan.removed.contains(&device.id) { return true; }
                if device.controller.is_some() {
                    self.pending.push(Event::Controller(physical_gamepad::Report {
                        id:device.id, state:physical_gamepad::State::default(), connected:false,
                    }));
                }
                if device.touch.is_some() { self.pending.push(touch_event(Touch::Cancel, self.capture)); }
                false
            });
            for (mut device, name) in scan.added {
                device.id = self.next_device_id;
                self.next_device_id = self.next_device_id.wrapping_add(1);
                if let Some(touch) = &mut device.touch {
                    // A rotation, calibration or display handoff can finish while
                    // a driver is opening. Discard old events before the first tap.
                    touch.rotation = self.rotation;
                    touch.calibration = self.calibration;
                    touch.capture = self.capture;
                    device.resync_pending = true;
                    self.description = format!("{}: {} {:?}; X {}..{}, Y {}..{}", device.path.display(),
                        name, touch.protocol, touch.x.minimum, touch.x.maximum, touch.y.minimum, touch.y.maximum);
                    eprintln!("Diamond: {}", self.description);
                    self.trace.record(format!("device={} name={name:?} {}",device.path.display(), touch.trace_metadata()));
                }
                self.devices.push(device);
            }
            if !self.touch_connected() { self.description = super::TOUCH_WAIT.into(); }
        }
    }

    pub fn take_scan_duration(&mut self) -> Duration { std::mem::take(&mut self.max_scan) }

    pub fn wait_for_activity(&self, timeout: Duration, redraw: Option<&std::os::unix::net::UnixStream>) {
        #[cfg(target_os="linux")]
        if self.pending.is_empty() {
            let devices = self.devices.iter().map(|d| d.file.as_raw_fd());
            if wait_readable(devices.chain(redraw.map(AsRawFd::as_raw_fd)), timeout) { return; }
        }
        #[cfg(not(target_os="linux"))]
        let _ = redraw;
        thread::sleep(timeout.min(super::POLL_INTERVAL));
    }

    pub fn poll(&mut self) -> Vec<Event> {
        self.poll_discovery(Instant::now());
        let mut result = std::mem::take(&mut self.pending);
        self.contact_frames.clear();
        let contact_frames=&mut self.contact_frames;let capture=self.capture;let trace=&mut self.trace;
        let word_bytes = std::mem::size_of::<c_long>();
        let event_bytes = word_bytes * 2 + 8;
        let bytes=&mut self.event_buffer[..event_bytes*64];
        self.devices.retain_mut(|device| {
            for _ in 0..4 {
                match device.file.read(bytes) {
                    Ok(0) => { result.push(touch_event(Touch::Cancel,capture));if device.controller.is_some(){result.push(Event::Controller(physical_gamepad::Report{id:device.id,state:physical_gamepad::State::default(),connected:false}));} return false; }
                    Ok(count) => {
                        if count % event_bytes != 0 {
                            eprintln!("Diamond: malformed evdev event boundary at {}", device.path.display());
                            if device.controller.is_some(){result.push(Event::Controller(physical_gamepad::Report{id:device.id,state:physical_gamepad::State::default(),connected:false}));}
                            result.push(touch_event(Touch::Cancel,capture)); return false;
                        }
                        if device.resync_pending {
                            // Drain the pre-query queue without interpretation.
                            // Work remains bounded per poll even if input floods.
                            continue;
                        }
                        if let Some(touch) = &mut device.touch {
                            touch.trace_enabled=trace.active();
                            let (events, resync) = touch.batch(&bytes[..count], word_bytes);
                            for line in touch.trace_lines.drain(..){trace.record(format!("device={} {line}",device.path.display()));}
                            result.extend(events);
                            contact_frames.append(&mut touch.contact_frames);
                            device.resync_pending = resync;
                            continue;
                        }
                        if let Some(controller)=&mut device.controller{
                            for record in bytes[..count].chunks_exact(event_bytes){if let Some(raw)=decode_event(record,word_bytes){
                                if let Some(state)=controller.feed(&device.file,raw.kind,raw.code,raw.value){result.push(Event::Controller(physical_gamepad::Report{id:device.id,state,connected:true}));}
                            }}
                            continue;
                        }
                        for record in bytes[..count].chunks_exact(event_bytes) {
                            let Some(raw) = decode_event(record, word_bytes) else { continue; };
                            let code=super::BOARD.key(raw.code);
                            if raw.kind==EV_KEY&&code==116&&matches!(raw.value,0|1) {
                                result.push(Event::Power(raw.value==1));
                            }else if raw.kind==EV_KEY && matches!(code,28|96) && raw.value==0 {
                                result.push(Event::SelectReleased);
                            }else if raw.kind == EV_KEY && (raw.value == 1 || (raw.value == 2 && matches!(code,114|115)))&&(1..=255).contains(&code) {
                                result.push(Event::Key(code));
                            }
                        }
                    }
                    Err(error) if error.kind() == io::ErrorKind::WouldBlock => {
                        if device.resync_pending {
                            if let Some(touch) = &mut device.touch { let after_drop=touch.needs_resync||touch.dropping;touch.resync(&device.file,after_drop); }
                            device.resync_pending = false;
                        }
                        break;
                    }
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                    Err(error) => {
                        eprintln!("Diamond: input {} disconnected: {}", device.path.display(), error);
                        result.push(touch_event(Touch::Cancel,capture));if device.controller.is_some(){result.push(Event::Controller(physical_gamepad::Report{id:device.id,state:physical_gamepad::State::default(),connected:false}));}return false;
                    }
                }
            }
            true
        });
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(target_os="linux")]
    #[test]
    fn idle_wait_wakes_for_input_or_redraw_without_eating_the_event() {
        use std::os::unix::net::UnixStream;
        let (mut key, mut keys) = UnixStream::pair().unwrap();
        let (mut helper, mut redraw) = UnixStream::pair().unwrap();
        let fds = [keys.as_raw_fd(), redraw.as_raw_fd()];
        let mut byte = [0];
        for (tx, rx) in [(&mut key, &mut keys), (&mut helper, &mut redraw)] {
            tx.write_all(b"D").unwrap();
            let start = Instant::now();
            assert!(wait_readable(fds.into_iter(), Duration::from_secs(2)));
            assert!(start.elapsed() < Duration::from_secs(1));
            rx.read_exact(&mut byte).unwrap();
            assert_eq!(byte, *b"D");
        }
        let start = Instant::now();
        assert!(wait_readable(fds.into_iter(), Duration::from_millis(20)));
        assert!(start.elapsed() >= Duration::from_millis(15));
        assert!(!wait_readable(std::iter::empty(), Duration::from_secs(1)));
    }

    #[test]
    fn slow_discovery_does_not_block_input_or_queue_duplicate_scans() {
        let (began, started) = mpsc::channel();
        let (release, wait) = mpsc::channel();
        let mut scanner = Discovery::start(move |result, _| {
            began.send(()).unwrap();
            wait.recv_timeout(Duration::from_secs(3)).unwrap();
            result.removed.push(7);
        }).unwrap();
        let now = Instant::now();
        assert!(scanner.poll(now, &[]).is_none());
        started.recv_timeout(Duration::from_secs(3)).unwrap();
        // Simulate many frames across another scan deadline while open
        // remains blocked. No poll can wait on the driver's response.
        for i in 0..300 {
            assert!(scanner.poll(now + Duration::from_millis(i*16), &[]).is_none());
        }
        release.send(()).unwrap();
        let deadline = Instant::now() + Duration::from_secs(3);
        let later = now + Duration::from_secs(5);
        loop {
            if let Some(scan) = scanner.poll(later, &[]) {
                assert_eq!(scan.removed, [7]);
                break;
            }
            assert!(Instant::now() < deadline);
            thread::yield_now();
        }
        assert!(!scanner.pending);
        assert!(scanner.poll(later + Duration::from_secs(1), &[]).is_none());
        assert!(!scanner.pending);
        assert!(started.try_recv().is_err());
    }

    #[test]
    fn controller_scan_preserves_both_kernel_word_sizes_and_unknown_capabilities() {
        use physical_gamepad::lacks_face_buttons as lacks_gamepad_buttons;
        assert!(lacks_key_events("9\n")); // EV_SYN and EV_ABS
        for ev in ["b\n", "3", "", "unknown"] { assert!(!lacks_key_events(ev)); }
        assert!(lacks_gamepad_buttons("400 0 0 0 0 0 0 0 0 0 0")); // BTN_TOUCH, 32-bit
        assert!(lacks_gamepad_buttons("400 0 0 0 0 0")); // BTN_TOUCH, 64-bit
        assert!(!lacks_gamepad_buttons("400 80000 0 0 0 0 0 0 0 0 0")); // BTN_NORTH
        assert!(lacks_gamepad_buttons("0\n"));
        assert!(lacks_gamepad_buttons("100000 0 0 0\n")); // 32-bit KEY_POWER
        assert!(lacks_gamepad_buttons("10000000000000 0\n")); // 64-bit KEY_POWER
        for keys in ["10000 0 0 0 0 0 0 0 0 0\n", "1000000000000 0 0 0 0\n", "", "invalid"] {
            assert!(!lacks_gamepad_buttons(keys));
        }
    }

    #[cfg(feature = "joinet-j13")]
    #[test]
    fn j13_native_tenth_slot_uses_panel_coordinates_once() {
        // Stock gslX680 is a type B device. Its driver already applies
        // the board XML's raw sensor rotation before publishing evdev.
        let axis = Axis { minimum: 0, maximum: 2048 };
        let mut d = Decoder::new(Protocol::Slots(10), axis, axis, 1024, 600, Rotation::R0).unwrap();
        event(&mut d, EV_ABS, ABS_MT_SLOT, 9);
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, 65535);
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 1024);
        event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 2048);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Down(512, 599)));
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, -1);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Up(512, 599)));
    }

    #[cfg(feature = "joinet-j13")]
    #[test]
    fn j13_type_a_preserves_native_landscape_and_releases_empty_frame() {
        for rotation in [Rotation::R0, Rotation::R180] {
            // A synthetic controller with nonzero minima and twice the panel resolution.
            let mut d = Decoder::new(Protocol::TypeA, Axis { minimum: 2, maximum: 2048 },
                Axis { minimum: 1, maximum: 1199 }, 1024, 600, rotation).unwrap();
            let point = if rotation == Rotation::R0 { (0, 599) } else { (1023, 0) };
            event(&mut d, EV_ABS, ABS_MT_POSITION_X, 2);
            event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 1199);
            event(&mut d, EV_SYN, SYN_MT_REPORT, 0);
            assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Down(point.0, point.1)));
            event(&mut d, EV_SYN, SYN_MT_REPORT, 0);
            assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Up(point.0, point.1)));
        }
    }
    #[test]
    fn display_ownership_change_discards_held_contacts_even_without_rotation() {
        let mut decoder=Decoder::new(Protocol::Slots(1),Axis{minimum:0,maximum:599},
            Axis{minimum:0,maximum:1023},600,1024,Rotation::R90).unwrap();
        event(&mut decoder,EV_ABS,ABS_MT_TRACKING_ID,1);
        event(&mut decoder,EV_ABS,ABS_MT_POSITION_X,299);
        event(&mut decoder,EV_ABS,ABS_MT_POSITION_Y,800);
        assert_eq!(event(&mut decoder,EV_SYN,SYN_REPORT,0),Some(Touch::Down(800,300)));
        let mut input=Input{devices:vec![Device{node:(0,0),file:File::open("/dev/null").unwrap(),path:"test-evdev".into(),
                touch:Some(decoder),controller:None,id:1,resync_pending:false}],discovery:Discovery::start(|_,_|{}).unwrap(),max_scan:Duration::ZERO,
            rotation:Rotation::R90,calibration:Calibration::default(),capture:false,event_buffer:[0;1536],
            description:String::new(),contact_frames:vec![vec![ContactPoint{id:1,x:800,y:300}]],
            trace:TraceLog{file:None,bytes:0,remaining:0},pending:Vec::new(),next_device_id:2};
        input.discard_pending_contacts();
        assert!(input.contact_frames.is_empty());assert!(input.contacts().is_empty());
        assert!(input.devices[0].resync_pending,"queued events must drain before a live-state query");
        let decoder=input.devices[0].touch.as_mut().unwrap();
        event(decoder,EV_ABS,ABS_MT_POSITION_Y,240);
        assert!(event(decoder,EV_SYN,SYN_REPORT,0).is_none(),"held finger cannot become a new control press");
        event(decoder,EV_ABS,ABS_MT_TRACKING_ID,-1);
        assert!(event(decoder,EV_SYN,SYN_REPORT,0).is_none());
        event(decoder,EV_ABS,ABS_MT_TRACKING_ID,2);
        event(decoder,EV_ABS,ABS_MT_POSITION_X,299);event(decoder,EV_ABS,ABS_MT_POSITION_Y,800);
        assert_eq!(event(decoder,EV_SYN,SYN_REPORT,0),Some(Touch::Down(800,300)),
            "the first fresh press after release remains usable");
    }
    #[test]
    fn stock_gt967_native_events_repair_the_physical_horizontal_swipe() {
        use super::super::{Action,App};
        // Independent controller fixtures verified against the real upstream
        // touchscreen helper in mainline/test_touch_mount.py and against the
        // exact stock binary, not produced by Rotation::to_physical.
        // R90 controller: (223,299)->(503,299)->(783,299).
        // R270 controller: (800,300)->(520,300)->(240,300).
        for(rotation,native)in [
            (Rotation::R90,[(299,800),(299,520),(299,240)]),
            (Rotation::R270,[(300,223),(300,503),(300,783)]),
        ] {
            let events=portrait_trace(rotation,false,&native,4);
            assert_eq!(events,vec![Event::Touch(Touch::Down(800,300)),
                Event::Touch(Touch::Move(520,300)),Event::Touch(Touch::Move(240,300)),
                Event::Touch(Touch::Up(240,300))]);
            let mut app=App::new(true,rotation);let mut action=None;
            for event in events {action=app.input(event,1024,600).or(action);}
            assert_eq!(action,Some(Action::Select(app.tiles()[2])),"the 560px horizontal drag crosses two carousel tiles");
        }
        // The former DT exposed those controller coordinates unchanged as
        // X0..599/Y0..1023: this physical swipe became vertical and clipped.
        let mut old=App::new(true,Rotation::R90);
        for event in portrait_trace(Rotation::R90,false,&[(223,299),(503,299),(783,299)],4) {
            assert_eq!(old.input(event,1024,600),None);
        }
    }

    #[test]
    fn mapping_diagnostic_keeps_actual_raw_endpoints_and_detects_clipping() {
        let mut d=Decoder::new(Protocol::Slots(1),Axis{minimum:0,maximum:599},
            Axis{minimum:0,maximum:1023},600,1024,Rotation::R90).unwrap();
        d.trace_enabled=true;
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,1);
        event(&mut d,EV_ABS,ABS_MT_POSITION_X,299);event(&mut d,EV_ABS,ABS_MT_POSITION_Y,800);
        event(&mut d,EV_SYN,SYN_REPORT,0);
        event(&mut d,EV_ABS,ABS_MT_POSITION_Y,240);event(&mut d,EV_SYN,SYN_REPORT,0);
        assert!(d.trace_lines.is_empty(),"motion packets must not write diagnostic records");
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);event(&mut d,EV_SYN,SYN_REPORT,0);
        assert_eq!(d.trace_lines.len(),1);
        let line=d.trace_lines.pop().unwrap();
        assert!(line.contains("frames=2 out_of_range_frames=0"));
        assert!(line.contains("evdev=(299,800)"));assert!(line.contains("logical=(800,300)"));
        assert!(line.contains("evdev=(299,240)"));assert!(line.contains("logical=(240,300)"));
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,2);
        event(&mut d,EV_ABS,ABS_MT_POSITION_X,783);event(&mut d,EV_SYN,SYN_REPORT,0);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);event(&mut d,EV_SYN,SYN_REPORT,0);
        let line=d.trace_lines.pop().unwrap();assert!(line.contains("out_of_range_frames=1"));
        assert!(line.contains("evdev=(783,240)"),"must not disguise a bad kernel range with the clamped value");
    }

    #[test]
    fn mapping_diagnostic_has_a_hard_shared_output_budget() {
        let path=std::env::temp_dir().join(format!("diamond-touch-trace-budget-{}",std::process::id()));
        let file=File::create(&path).unwrap();
        let mut log=TraceLog{file:Some(file),bytes:0,remaining:TRACE_RECORDS};
        for _ in 0..10_000 {log.record("x".repeat(1000));}
        assert!(fs::metadata(&path).unwrap().len()<=TRACE_LIMIT as u64);
        assert!(!log.active());let bytes=log.bytes;log.record("must not append".into());assert_eq!(log.bytes,bytes);
        drop(log);fs::remove_file(path).unwrap();
    }

    #[test]
    fn measured_transform_precedes_landscape_rotation_and_updates_every_contact() {
        let mut d=decoder(Protocol::Slots(2));
        d.rotation=Rotation::R90;
        d.calibration=Calibration::parse("v3-kernel-native-panel,0,-1,1,1,0,0").unwrap();
        for (slot,x,y) in [(0,20,-10),(1,620,1014)] {
            event(&mut d,EV_ABS,ABS_MT_SLOT,slot);
            event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,slot+10);
            event(&mut d,EV_ABS,ABS_MT_POSITION_X,x);
            event(&mut d,EV_ABS,ABS_MT_POSITION_Y,y);
        }
        event(&mut d,EV_SYN,SYN_REPORT,0);
        assert_eq!(d.contacts,vec![ContactPoint{id:10,x:0,y:0},ContactPoint{id:11,x:1023,y:599}]);
        d.set_calibration(Calibration::default());
        event(&mut d,EV_SYN,SYN_REPORT,0);assert!(d.contacts.is_empty());
        for slot in [0,1]{event(&mut d,EV_ABS,ABS_MT_SLOT,slot);event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);}
        event(&mut d,EV_SYN,SYN_REPORT,0);
        event(&mut d,EV_ABS,ABS_MT_SLOT,0);event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,20);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(0,599)));
    }
    #[test]
    fn vendor_and_mainline_pmic_inputs_are_keys_without_accepting_other_inputs() {
        // These are the input names emitted by qpnp-power-on and the
        // upstream pm8941-pwrkey driver, not platform-device names.
        for name in ["qpnp_pon", "pm8941_pwrkey", "pm8941_resin", "gpio-keys", "Diamond Pixi7 volume keys", "USB Keyboard"] {
            assert!(super::super::board::PIXI.keypad(name), "key input was skipped: {name}");
        }
        for name in ["Goodix Capacitive TouchScreen", "pm8941-pwrkey", "Qualcomm modem", ""] {
            assert!(!super::super::board::PIXI.keypad(name), "unrelated input was accepted: {name}");
        }
    }

    fn decoder(protocol: Protocol) -> Decoder {
        Decoder::new(protocol, Axis { minimum: 20, maximum: 620 },
            Axis { minimum: -10, maximum: 1014 }, 600, 1024, Rotation::R0).unwrap()
    }
    fn event(d: &mut Decoder, kind: u16, code: u16, value: i32) -> Option<Touch> {
        d.feed(RawEvent { kind, code, value })
    }
    #[test]
    fn arm32_and_host64_input_event_layouts_decode_identically() {
        for word in [4, 8] {
            let mut record = vec![0; word * 2 + 8];
            let at = word * 2;
            record[at..at+2].copy_from_slice(&3u16.to_ne_bytes());
            record[at+2..at+4].copy_from_slice(&53u16.to_ne_bytes());
            record[at+4..].copy_from_slice(&(-123i32).to_ne_bytes());
            let parsed = decode_event(&record, word).unwrap();
            assert_eq!((parsed.kind, parsed.code, parsed.value), (3, 53, -123));
        }
    }
    #[test]
    fn slots_commit_only_at_syn_and_map_queried_minimum_maximum() {
        let mut d = decoder(Protocol::Slots(5));
        event(&mut d, EV_ABS, ABS_MT_SLOT, 2);
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, 37);
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 620);
        assert_eq!(event(&mut d, EV_ABS, ABS_MT_POSITION_Y, -10), None);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Down(599, 0)));
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, -1);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Up(599, 0)));
    }
    #[test]
    fn reused_slot_keeps_unchanged_axes_between_tracking_ids() {
        let mut d = decoder(Protocol::Slots(1));
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, 1);
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 20);
        event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 1014);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Down(0, 1023)));
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, -1);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Up(0, 1023)));
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, 2);
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 620);
        // No repeated Y event: input core still has the same slot Y value.
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Down(599, 1023)));
    }
    #[test]
    fn calibration_change_after_release_does_not_swallow_the_next_tap() {
        let mut d=decoder(Protocol::Slots(1));
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,1);
        event(&mut d,EV_ABS,ABS_MT_POSITION_X,20);event(&mut d,EV_ABS,ABS_MT_POSITION_Y,1014);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(0,1023)));
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Up(0,1023)));
        d.set_calibration(Calibration::parse("v3-kernel-native-panel,-1,0,1,0,1,0").unwrap());
        assert!(!d.suppress);assert!(!d.contacts_suppressed);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,2);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(599,1023)));
        assert_eq!(d.contacts,vec![ContactPoint{id:2,x:599,y:1023}]);
    }
    #[test]
    fn mapping_change_during_an_unsynchronized_contact_still_requires_release() {
        let mut d=decoder(Protocol::Slots(1));
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,1);
        event(&mut d,EV_ABS,ABS_MT_POSITION_X,20);event(&mut d,EV_ABS,ABS_MT_POSITION_Y,1014);
        // A contact already collected before SYN_REPORT must not cross the
        // transform change as a fresh touch on the new calibration/control.
        d.set_rotation(Rotation::R90);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),None);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);event(&mut d,EV_SYN,SYN_REPORT,0);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,2);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(1023,599)));
    }
    #[test]
    fn five_calibration_taps_accept_third_and_sparse_axes_through_real_event_layouts() {
        use super::super::calibration::Guide;
        for word_bytes in [4,8] {for rotation in [Rotation::R90,Rotation::R270] {
            for swapped in [false,true] {for flip_x in [false,true] {for flip_y in [false,true] {
                let mut decoder=Decoder::new(Protocol::Slots(10),Axis{minimum:0,maximum:599},
                    Axis{minimum:0,maximum:1023},600,1024,rotation).unwrap();
                decoder.set_capture(true);
                // Even a stale matrix cannot influence calibration capture.
                decoder.calibration=Calibration::parse("v3-kernel-native-panel,0,-1,1,1,0,0").unwrap();
                let mut guide=Guide::new(1024,600,rotation);
                let mut previous: Option<(i32,i32)>=None;
                let mut result=None;
                for step in 0..5 {
                    let target=guide.target();
                    let (x,y)=rotation.to_physical(target.0 as usize,target.1 as usize,600,1024);
                    let(mut x,mut y)=(x as f64/599.,y as f64/1023.);
                    if flip_x{x=1.-x;}if flip_y{y=1.-y;}if swapped{std::mem::swap(&mut x,&mut y);}
                    let (x,y)=((x*599.).round() as i32,(y*1023.).round() as i32);
                    let mut raw=vec![(EV_ABS,ABS_MT_TRACKING_ID,40+step as i32)];
                    // Linux input core omits unchanged per-slot axes. In the
                    // unrotated controller mapping, tap two only changes Y;
                    // tap three only changes X, including across tracking IDs.
                    if previous.is_none_or(|point|point.0!=x){raw.push((EV_ABS,ABS_MT_POSITION_X,x));}
                    if previous.is_none_or(|point|point.1!=y){raw.push((EV_ABS,ABS_MT_POSITION_Y,y));}
                    raw.extend([(EV_KEY,BTN_TOUCH,1),(EV_SYN,SYN_REPORT,0),
                        (EV_ABS,ABS_MT_TRACKING_ID,-1),(EV_KEY,BTN_TOUCH,0),(EV_SYN,SYN_REPORT,0)]);
                    let mut bytes=Vec::new();
                    for (kind,code,value) in raw {
                        bytes.resize(bytes.len()+word_bytes*2,0);
                        bytes.extend_from_slice(&kind.to_ne_bytes());bytes.extend_from_slice(&code.to_ne_bytes());
                        bytes.extend_from_slice(&value.to_ne_bytes());
                    }
                    let (events,resync)=decoder.batch(&bytes,word_bytes);assert!(!resync);
                    assert_eq!(events.len(),2,"every complete tap must have down and up events");
                    for event in events {if let Event::CalibrationTouch(touch)=event{result=guide.touch_raw(touch);}else{panic!("guide received mapped coordinates");}}
                    if step<4 {assert_eq!(guide.step(),step+1,"cross {} did not advance",step+1);}
                    previous=Some((x,y));
                }
                let calibration=result.expect("all five taps must validate");
                decoder.set_calibration(calibration);decoder.set_capture(false);
                // The first fresh finger after cross five must be accepted,
                // even when evdev omits BOTH unchanged position attributes.
                event(&mut decoder,EV_ABS,ABS_MT_TRACKING_ID,60);
                let Some(Touch::Down(x,y))=event(&mut decoder,EV_SYN,SYN_REPORT,0) else {panic!("first post-calibration touch was consumed");};
                let target=guide.target();assert!((x-target.0).abs()<=1&&(y-target.1).abs()<=1);
                event(&mut decoder,EV_ABS,ABS_MT_TRACKING_ID,-1);
                assert_eq!(event(&mut decoder,EV_SYN,SYN_REPORT,0),Some(Touch::Up(x,y)));
                let(mut x,mut y)=(0.28,0.72);
                if flip_x{x=1.-x;}if flip_y{y=1.-y;}if swapped{std::mem::swap(&mut x,&mut y);}
                let corrected=calibration.apply(x,y);
                assert!((corrected.0-0.28).abs()<0.004 && (corrected.1-0.72).abs()<0.004);
            }}}
        }}
    }
    #[test]
    fn contact_identity_switch_without_release_frame_cancels_gesture() {
        let mut d = decoder(Protocol::Slots(1));
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, 1);
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 20);
        event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 0);
        event(&mut d, EV_SYN, SYN_REPORT, 0);
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, 2);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Cancel));
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, -1);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), None);
    }
    #[test]
    fn type_a_empty_contact_frame_releases_touch() {
        let mut d = decoder(Protocol::TypeA);
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 20);
        event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 1014);
        event(&mut d, EV_SYN, SYN_MT_REPORT, 0);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Down(0, 1023)));
        event(&mut d, EV_SYN, SYN_MT_REPORT, 0);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), Some(Touch::Up(0, 1023)));
    }
    #[test]
    fn multiple_fingers_cancel_and_cannot_become_a_tap() {
        let mut d = decoder(Protocol::Slots(2));
        for (slot, x) in [(0,20),(1,620)] {
            event(&mut d, EV_ABS, ABS_MT_SLOT, slot);
            event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, slot + 1);
            event(&mut d, EV_ABS, ABS_MT_POSITION_X, x);
            event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 0);
        }
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), None);
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, -1);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), None);
        event(&mut d, EV_ABS, ABS_MT_SLOT, 0);
        event(&mut d, EV_ABS, ABS_MT_TRACKING_ID, -1);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), None);
        assert!(!d.suppress);
    }
    #[test]
    fn dropped_frames_cancel_and_discard_through_sync_boundary() {
        let mut d = decoder(Protocol::TypeA);
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 20);
        event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 0);
        event(&mut d, EV_SYN, SYN_REPORT, 0);
        assert_eq!(event(&mut d, EV_SYN, SYN_DROPPED, 0), Some(Touch::Cancel));
        event(&mut d, EV_ABS, ABS_MT_POSITION_X, 620);
        event(&mut d, EV_ABS, ABS_MT_POSITION_Y, 1014);
        assert_eq!(event(&mut d, EV_SYN, SYN_REPORT, 0), None);
        assert!(d.needs_resync);
        assert!(d.pointer.is_none());
    }
    #[test]
    fn records_after_recovery_sync_are_discarded_before_query_not_replayed_as_taps() {
        let mut d = decoder(Protocol::Slots(1));
        let mut bytes = Vec::new();
        for (kind,code,value) in [(EV_SYN,SYN_DROPPED,0i32),(EV_SYN,SYN_REPORT,0),
            (EV_ABS,ABS_MT_TRACKING_ID,42),(EV_ABS,ABS_MT_POSITION_X,20),
            (EV_ABS,ABS_MT_POSITION_Y,0),(EV_SYN,SYN_REPORT,0),
            (EV_ABS,ABS_MT_TRACKING_ID,-1),(EV_SYN,SYN_REPORT,0)] {
            bytes.extend_from_slice(&[0u8;8]);
            bytes.extend_from_slice(&kind.to_ne_bytes());
            bytes.extend_from_slice(&code.to_ne_bytes());
            bytes.extend_from_slice(&value.to_ne_bytes());
        }
        let (events,resync)=d.batch(&bytes,4);
        assert!(resync);
        assert_eq!(events,vec![Event::Touch(Touch::Cancel)]);
        assert!(d.pointer.is_none());
        assert!(!d.slots[0].active);
    }
    #[test]
    fn malformed_ranges_and_slot_counts_are_rejected() {
        assert!(Decoder::new(Protocol::Slots(33), Axis {minimum:0,maximum:1},
            Axis {minimum:0,maximum:1}, 600, 1024, Rotation::R0).is_err());
        assert!(Decoder::new(Protocol::Single, Axis {minimum:1,maximum:1},
            Axis {minimum:0,maximum:1}, 600, 1024, Rotation::R0).is_err());
    }
    #[test]
    fn goodix_independent_slot_frames_keep_tracking_ids_and_landscape_coordinates() {
        let mut decoder=Decoder::new(Protocol::Slots(10),Axis{minimum:0,maximum:599},Axis{minimum:0,maximum:1023},600,1024,Rotation::R90).unwrap();
        for (slot,id,x,y) in [(0,77,0,0),(1,88,599,1023)] {
            event(&mut decoder,EV_ABS,ABS_MT_SLOT,slot);event(&mut decoder,EV_ABS,ABS_MT_TRACKING_ID,id);
            event(&mut decoder,EV_ABS,ABS_MT_POSITION_X,x);event(&mut decoder,EV_ABS,ABS_MT_POSITION_Y,y);
        }
        event(&mut decoder,EV_SYN,SYN_REPORT,0);
        assert_eq!(decoder.contacts,vec![ContactPoint{id:77,x:0,y:599},ContactPoint{id:88,x:1023,y:0}]);
        // A quick release in the same host poll is a separate frame, not lost.
        event(&mut decoder,EV_ABS,ABS_MT_TRACKING_ID,-1);event(&mut decoder,EV_SYN,SYN_REPORT,0);
        assert_eq!(decoder.contact_frames.len(),2);assert_eq!(decoder.contact_frames[0].len(),2);assert_eq!(decoder.contact_frames[1].len(),1);
        decoder.set_rotation(Rotation::R270);event(&mut decoder,EV_SYN,SYN_REPORT,0);
        assert!(decoder.contacts.is_empty()); // Held fingers never survive a rotation as new inputs.
        event(&mut decoder,EV_ABS,ABS_MT_SLOT,0);event(&mut decoder,EV_ABS,ABS_MT_TRACKING_ID,-1);event(&mut decoder,EV_SYN,SYN_REPORT,0);
        event(&mut decoder,EV_ABS,ABS_MT_TRACKING_ID,99);event(&mut decoder,EV_SYN,SYN_REPORT,0);
        assert_eq!(decoder.contacts,vec![ContactPoint{id:99,x:1023,y:0}]);
        event(&mut decoder,EV_SYN,SYN_DROPPED,0);assert!(decoder.contacts.is_empty());
        assert!(decoder.contact_frames.last().unwrap().is_empty());
    }
    fn portrait_trace(rotation:Rotation,swapped:bool,points:&[(i32,i32)],word:usize)->Vec<Event> {
        let(xmax,ymax)=if swapped{(1023,599)}else{(599,1023)};
        let mut decoder=Decoder::new(Protocol::Slots(1),Axis{minimum:0,maximum:xmax},Axis{minimum:0,maximum:ymax},600,1024,rotation).unwrap();
        if swapped{decoder.calibration=Calibration::parse("v3-kernel-native-panel,0,-1,1,1,0,0").unwrap();}
        let mut events=vec![(EV_ABS,ABS_MT_TRACKING_ID,23)];let mut previous=None;
        for &(x,y) in points {
            if previous.is_none_or(|point:(i32,i32)|point.0!=x){events.push((EV_ABS,ABS_MT_POSITION_X,x));}
            if previous.is_none_or(|point:(i32,i32)|point.1!=y){events.push((EV_ABS,ABS_MT_POSITION_Y,y));}
            events.push((EV_SYN,SYN_REPORT,0));previous=Some((x,y));
        }
        events.extend([(EV_ABS,ABS_MT_TRACKING_ID,-1),(EV_SYN,SYN_REPORT,0)]);
        let mut bytes=Vec::new();
        for(kind,code,value)in events{bytes.resize(bytes.len()+word*2,0);bytes.extend_from_slice(&kind.to_ne_bytes());bytes.extend_from_slice(&code.to_ne_bytes());bytes.extend_from_slice(&value.to_ne_bytes());}
        let(events,resync)=decoder.batch(&bytes,word);assert!(!resync);events
    }
    #[test]
    fn raw_portrait_horizontal_and_vertical_traces_drive_the_displayed_carousel_axes() {
        use super::super::{Action,App,Page};
        // These are fixed portrait controller recordings for a left swipe at
        // logical y=300 and a downward swipe at logical x=512. Expected points
        // do not use Rotation::to_physical/from_physical to generate fixtures.
        for word in [4,8] {for(rotation,swapped,horizontal,vertical)in [
            (Rotation::R90,false,[(299,800),(299,650),(299,500)],[(449,512),(299,512),(149,512)]),
            (Rotation::R270,false,[(300,223),(300,373),(300,523)],[(150,511),(300,511),(450,511)]),
            (Rotation::R90,true,[(800,300),(650,300),(500,300)],[(512,150),(512,300),(512,450)]),
            (Rotation::R270,true,[(223,299),(373,299),(523,299)],[(511,449),(511,299),(511,149)]),
        ] {
            let left=portrait_trace(rotation,swapped,&horizontal,word);
            assert_eq!(left,vec![Event::Touch(Touch::Down(800,300)),Event::Touch(Touch::Move(650,300)),Event::Touch(Touch::Move(500,300)),Event::Touch(Touch::Up(500,300))]);
            let mut app=App::new(true,rotation);let mut action=None;
            for event in left{action=app.input(event,1024,600).or(action);}
            assert_eq!(action,Some(Action::Select(app.tiles()[1])));assert_eq!(app.page,Page::Home);
            let mut right=horizontal;right.reverse();let mut action=None;let mut app=App::new(true,rotation);
            for event in portrait_trace(rotation,swapped,&right,word){action=app.input(event,1024,600).or(action);}
            assert_eq!(action,Some(Action::Select(*app.tiles().last().unwrap())));
            let down=portrait_trace(rotation,swapped,&vertical,word);
            assert_eq!(down,vec![Event::Touch(Touch::Down(512,150)),Event::Touch(Touch::Move(512,300)),Event::Touch(Touch::Move(512,450)),Event::Touch(Touch::Up(512,450))]);
            let mut app=App::new(true,rotation);
            for event in down{assert_eq!(app.input(event,1024,600),None,"vertical landscape movement must not select a carousel tile");}
            assert_eq!(app.carousel,0.);
        }}
    }
    #[test]
    fn raw_portrait_taps_hit_the_actual_shared_tile_in_both_landscapes_and_calibrated_mounts() {
        use super::super::{Action,App,Assets,Icon,Page,ICONS,new_screen,render,dispatch};
        use std::sync::mpsc;
        let assets=Assets::new();
        let settings=ICONS.iter().position(|icon|matches!(icon,Icon::Settings)).unwrap();
        for(rotation,swapped,raw)in [(Rotation::R90,false,(299,512)),(Rotation::R270,false,(300,511)),
            (Rotation::R90,true,(512,300)),(Rotation::R270,true,(511,299))] {
            let mut app=App::new(true,rotation);app.selected=settings;app.carousel=app.selected_slot() as f32;app.focus[settings]=1.;
            let mut screen=new_screen(File::open("/dev/null").unwrap(),1024,600);render(&mut screen,&mut app,&assets,0.,0.);
            let mut action=None;let events=portrait_trace(rotation,swapped,&[raw],4);
            assert_eq!(events,vec![Event::Touch(Touch::Down(512,300)),Event::Touch(Touch::Up(512,300))]);
            for event in events{action=app.input(event,1024,600).or(action);}
            assert_eq!(action,Some(Action::Activate(settings)));
            let(tx,_rx)=mpsc::channel();dispatch(&mut app,action.unwrap(),1024,600,&tx).unwrap();assert_eq!(app.page,Page::Settings);
        }
    }
    #[test]
    fn raw_capture_ignores_saved_matrix_and_rotation_then_first_new_tap_is_live() {
        let mut d=Decoder::new(Protocol::Slots(1),Axis{minimum:0,maximum:599},Axis{minimum:0,maximum:1023},600,1024,Rotation::R270).unwrap();
        d.calibration=Calibration::parse("v3-kernel-native-panel,0,-1,1,1,0,0").unwrap();d.set_capture(true);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,1);event(&mut d,EV_ABS,ABS_MT_POSITION_X,0);event(&mut d,EV_ABS,ABS_MT_POSITION_Y,1023);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(0,super::super::calibration::SAMPLE_MAX)));
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);assert!(matches!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Up(_, _))));
        d.set_calibration(Calibration::default());d.set_capture(false);
        // No ABS coordinate repeat: the controller kept both values in its slot.
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,2);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(0,0)));
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Up(0,0)));
    }
    #[test]
    fn orientation_change_waits_for_held_contact_release_without_consuming_next_new_tap() {
        let mut d=Decoder::new(Protocol::Slots(1),Axis{minimum:0,maximum:599},Axis{minimum:0,maximum:1023},600,1024,Rotation::R90).unwrap();
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,1);event(&mut d,EV_ABS,ABS_MT_POSITION_X,299);event(&mut d,EV_ABS,ABS_MT_POSITION_Y,800);
        assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(800,300)));
        d.set_rotation(Rotation::R270);
        event(&mut d,EV_ABS,ABS_MT_POSITION_Y,500);assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),None);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),None);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,2);assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(523,299)));
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,-1);assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Up(523,299)));
        d.set_rotation(Rotation::R90);
        event(&mut d,EV_ABS,ABS_MT_TRACKING_ID,3);assert_eq!(event(&mut d,EV_SYN,SYN_REPORT,0),Some(Touch::Down(500,300)));
    }

}
