// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Alcatel 9006W entry point for the real Diamond dashboard renderer/artwork.
// The J36 main function and its hardware/service initialization are excluded
// by the alcatel-9006w Cargo feature.

mod fbdev;
mod input;
mod app_bridge;
mod touch_controls;
mod orientation;
mod calibration;
mod frame_clock;
mod boot_animation;

use super::{blend, fit_text, home_scene, icon, menu_card, text_width, Icon, Screen};
use fbdev::{Framebuffer, Rotation};
use input::{Event, Touch};
use calibration::{Calibration, Guide};
use frame_clock::{FrameClock, POLL_INTERVAL};
use touch_controls::{Rect, Keyboard, Key, Gamepad, Pointer};
use std::{cell::RefCell, fs::{self, File, OpenOptions}, io::{self, Read, Write},
    os::unix::fs::PermissionsExt, path::{Path, PathBuf}, process::{Command, Stdio},
    sync::mpsc, thread, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};

const STATE_DIR: &str = "/run/mixos-userdata/mixos";
const SETTINGS: &str = "/run/mixos-userdata/mixos/alcatel-ui.settings";
const FILE_ROOT: &str = "/storage/Device";
const TARGET_HELPER: &str = "/sbin/mixos-target";
const TITLE_HEIGHT: i32 = 78;
const TILE_COUNT: usize = 7;
const ICONS: [Icon; 6] = [Icon::Games, Icon::Media, Icon::Browser, Icon::Storage, Icon::Settings, Icon::Xbox];
const LABELS: [&str; TILE_COUNT] = ["Games", "Media", "Firefox", "Storage", "Settings", "Xbox", "Phone"];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Page { Home, Application(&'static str), Files(FileKind), Settings, Device, Edl, Power, Calibration }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum FileKind { Storage, Media, Games }

struct Options {
    preview: Option<PathBuf>, width: usize, height: usize, rotation: Option<Rotation>,
    preview_page: Page, preview_select: usize,
    calibrate_touch:bool,
    boot_splash:bool,
}

fn invalid(message: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidInput, message) }

fn options(args: &[String]) -> io::Result<Option<Options>> {
    let mut value = Options { preview: None, width: 1024, height: 600,
        rotation: None, preview_page: Page::Home, preview_select: 0,calibrate_touch:false,boot_splash:false };
    let mut at = 0;
    let mut preview_arguments=false;
    while at < args.len() {
        let option = args[at].as_str();
        if option == "--help" || option == "-h" {
            if args.len() != 1 { return Err(invalid("--help must be used alone")); }
            println!("Diamond dashboard — Alcatel 9006W\n\n\
                dashboard [--rotation 90|270] [--calibrate-touch]\n\
                dashboard --boot-splash [--rotation 90|270]\n\
                dashboard --render-preview FILE.ppm [--width 1024 --height 600]\n\
                          [--preview-page home|settings|device|edl|power|calibration] [--preview-select 0..6]\n\n\
                Normal mode opens fb0 and Goodix evdev, queries their actual layout/ranges,\n\
                and keeps the existing USB console independent. Preview renders the same\n\
                Diamond artwork without opening devices, reading sysfs, or running services.");
            return Ok(None);
        }
        if option=="--calibrate-touch" {value.calibrate_touch=true;at+=1;continue;}
        if option=="--boot-splash" {value.boot_splash=true;at+=1;continue;}
        at += 1;
        let argument = args.get(at).ok_or_else(|| invalid("missing option value"))?;
        if matches!(option,"--width"|"--height"|"--preview-page"|"--preview-select"){preview_arguments=true;}
        match option {
            "--render-preview" => value.preview = Some(PathBuf::from(argument)),
            "--width" => value.width = argument.parse().map_err(|_| invalid("invalid preview width"))?,
            "--height" => value.height = argument.parse().map_err(|_| invalid("invalid preview height"))?,
            "--rotation" => value.rotation = Some(match argument.as_str() {
                "90"=>Rotation::R90,"270"=>Rotation::R270,_=>return Err(invalid("Alcatel orientation must be landscape: 90 or 270")),
            }),
            "--preview-select" => value.preview_select = argument.parse().map_err(|_| invalid("invalid preview selection"))?,
            "--preview-page" => value.preview_page = match argument.as_str() {
                "home" => Page::Home, "settings" => Page::Settings,
                "device" => Page::Device, "edl" => Page::Edl, "power"=>Page::Power,
                "calibration"=>Page::Calibration,
                _ => return Err(invalid("unknown preview page")),
            },
            _ => return Err(invalid("unknown dashboard option; use --help")),
        }
        at += 1;
    }
    if !(320..=2048).contains(&value.width) || !(320..=2048).contains(&value.height)
        || value.width < value.height || value.width * value.height > 4 * 1024 * 1024 || value.preview_select >= TILE_COUNT {
        return Err(invalid("preview dimensions or selected tile are outside their bounded range"));
    }
    if value.preview.is_none() && preview_arguments {
        return Err(invalid("preview settings require --render-preview"));
    }
    if value.preview.is_some()&&value.calibrate_touch{return Err(invalid("--calibrate-touch is for the live dashboard; use --preview-page calibration for a preview"));}
    if value.boot_splash&&(value.preview.is_some()||value.calibrate_touch){return Err(invalid("--boot-splash cannot be combined with preview or calibration"));}
    Ok(Some(value))
}

fn new_screen(file: File, width: usize, height: usize) -> Screen {
    Screen { file, mapped: None, width, height, stride: width * 4,
        pixels: vec![0; width * height * 4], gpu: None, retiring: None, gpu_failed: false,
        framebuffer_retry: Instant::now(), dashboard_ready: true, light: false }
}

fn bounded_text(path: impl AsRef<Path>, maximum: usize) -> io::Result<String> {
    let mut bytes = Vec::new();
    File::open(path)?.take(maximum as u64 + 1).read_to_end(&mut bytes)?;
    if bytes.len() > maximum { return Err(io::Error::new(io::ErrorKind::InvalidData, "attribute exceeds its bound")); }
    String::from_utf8(bytes).map(|s| s.trim().to_owned())
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "attribute is not UTF-8"))
}

fn attribute(path: &str) -> String { bounded_text(path, 4096).unwrap_or_else(|_| "Unavailable".into()) }

fn backlight_directory(class_root: &Path) -> io::Result<PathBuf> {
    let legacy = class_root.join("leds/lcd-backlight");
    if legacy.join("max_brightness").is_file() { return Ok(legacy); }
    let mut selected = None;
    for entry in fs::read_dir(class_root.join("backlight"))? {
        let path = entry?.path();
        let compatible = bounded_text(path.join("device/of_node/compatible"), 4096).unwrap_or_default();
        if compatible.split('\0').any(|token| token == "pwm-backlight") {
            if selected.is_some() { return Err(invalid("multiple PWM backlights; no device selected")); }
            selected = Some(path);
        }
    }
    selected.ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "board backlight unavailable"))
}

fn brightness_at(directory: &Path) -> io::Result<(u32, u32)> {
    let maximum: u32 = bounded_text(directory.join("max_brightness"), 32)?.parse()
        .map_err(|_| invalid("invalid backlight maximum"))?;
    let current: u32 = bounded_text(directory.join("brightness"), 32)?.parse()
        .map_err(|_| invalid("invalid backlight value"))?;
    if maximum == 0 || maximum > 65535 || current > maximum { return Err(invalid("backlight values are outside range")); }
    Ok((current, maximum))
}

fn brightness() -> io::Result<(u32, u32)> {
    brightness_at(&backlight_directory(Path::new("/sys/class"))?)
}

fn set_brightness(percent: u32) -> io::Result<()> {
    let directory = backlight_directory(Path::new("/sys/class"))?;
    let (_, maximum) = brightness_at(&directory)?;
    // Preserve the observed legacy backlight, or use the unique upstream
    // PWM backlight. Never turn a working panel fully dark from the UI.
    let value = ((maximum * percent.clamp(5, 100) + 50) / 100).max(1);
    fs::write(directory.join("brightness"), format!("{value}\n"))
}

fn usb_state(sysfs: &Path) -> io::Result<String> {
    if let Ok(state) = bounded_text(sysfs.join("class/android_usb/android0/state"), 128) {
        return Ok(state);
    }
    let controller = bounded_text(sysfs.join("kernel/config/usb_gadget/diamond-9006w/UDC"), 128)?;
    if controller.is_empty() { return Ok("USB console unbound".into()); }
    if controller == "." || controller == ".." || controller.contains('/') || controller.contains('\0') {
        return Err(invalid("invalid gadget controller name"));
    }
    bounded_text(sysfs.join("class/udc").join(controller).join("state"), 128)
}

fn battery_state(class: &Path) -> io::Result<String> {
    let mut selected = None;
    for entry in fs::read_dir(class)? {
        let path = entry?.path();
        if bounded_text(path.join("type"),32).ok().as_deref() != Some("Battery") {continue;}
        if selected.is_some() {return Err(invalid("multiple batteries; no gauge selected"));}
        selected=Some(path);
    }
    let path=selected.ok_or_else(||io::Error::new(io::ErrorKind::NotFound,"Battery monitor unavailable"))?;
    if bounded_text(path.join("present"),16).ok().as_deref()==Some("0") {return Ok("No battery".into());}
    let status=bounded_text(path.join("status"),64).unwrap_or_else(|_|"Status unknown".into());
    let capacity=bounded_text(path.join("capacity"),16).ok().and_then(|value|value.parse::<u32>().ok()).filter(|value|*value<=100);
    let voltage=bounded_text(path.join("voltage_now"),32).ok().and_then(|value|value.parse::<u32>().ok()).filter(|value|(1_000_000..=6_000_000).contains(value));
    let mut result=status;
    if let Some(value)=capacity {result.push_str(&format!(" {value}%"));}
    else {result.push_str(" --%");}
    if let Some(value)=voltage {result.push_str(&format!(" {:.2}V",value as f32/1_000_000.));}
    Ok(result)
}

fn storage_description(application:Option<&str>,preferences:Option<&str>)->String {
    let application=match application {
        Some("emmc")=>"Application data: eMMC",Some("unavailable")=>"Application data unavailable",
        Some("ram")|None=>"Application data: temporary RAM",_=>"Application storage state unknown",
    };
    let preferences=if preferences==Some("emmc"){ "eMMC preferences" }else{ "RAM preferences" };
    format!("{application}; {preferences}")
}

#[derive(Clone)]
struct Status {
    kernel: String, battery: String, usb: String, uptime: String,
    brightness: Option<u32>, backlight: String,
    landscape:Option<Rotation>,orientation:String,
    storage:String,
    active_calls:u32,
}

impl Status {
    fn preview() -> Self {
        Self { kernel: "Preview: no kernel probed".into(), battery: "Preview".into(),
            usb: "Not probed in preview".into(), uptime: "Not probed".into(),
            brightness: None, backlight: "Not probed in preview".into(),landscape:None,orientation:"Not probed in preview".into(),storage:"Not probed in preview".into(),active_calls:0 }
    }
    fn read() -> Self {
        let light = brightness();
        let (landscape,orientation)=orientation::read(Path::new("/sys/bus/iio/devices"));
        Self {
            kernel: attribute("/proc/sys/kernel/osrelease"),
            battery: battery_state(Path::new("/sys/class/power_supply")).unwrap_or_else(|_|"Battery unavailable".into()),
            usb: usb_state(Path::new("/sys")).unwrap_or_else(|_| "Unavailable".into()),
            uptime: attribute("/proc/uptime").split_whitespace().next().unwrap_or("Unavailable").to_owned(),
            brightness: light.as_ref().ok().map(|(current, maximum)| current * 100 / maximum),
            backlight: light.map(|(current, maximum)| format!("{current} / {maximum}"))
                .unwrap_or_else(|e| format!("Unavailable: {e}")),
            landscape,orientation,
            storage:storage_description(bounded_text("/run/mixos-storage-kind",16).ok().as_deref(),
                bounded_text("/run/mixos-preferences-ready",16).ok().as_deref()),
            active_calls:bounded_text("/run/mixos-call-active",16).ok().and_then(|value|value.parse::<u32>().ok()).filter(|value|*value<=64).unwrap_or(0),
        }
    }
}

struct Background {width:usize,height:usize,stride:usize,light:bool,pixels:Vec<u8>}
struct Assets { models: [home_scene::Model; 6],background:RefCell<Option<Background>> }
impl Assets {
    fn new() -> Self { Self { models: ICONS.map(home_scene::Model::new),background:RefCell::new(None) } }
    fn paint_background(&self,screen:&mut Screen) {
        let mut cache=self.background.borrow_mut();
        if let Some(background)=cache.as_ref().filter(|b|(b.width,b.height,b.stride,b.light)==(screen.width,screen.height,screen.stride,screen.light)) {
            screen.pixels.copy_from_slice(&background.pixels);return;
        }
        screen.rounded_gradient(0,0,screen.width as i32,screen.height as i32,0,0x191919,0x050505);
        *cache=Some(Background{width:screen.width,height:screen.height,stride:screen.stride,light:screen.light,pixels:screen.pixels.clone()});
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Action { Select(usize), Activate(usize), Open, Back, Home, Settings, Device,
    Brightness(i32), Theme, Rotate, Edl, ConfirmEdl, Power, PowerOff, Reboot,
    File(usize), Launch(&'static str), Retry, Keyboard, Key(Key), Pad, AutoRotate, Volume(&'static str),Calibrate,CancelCalibration }

struct Hit { rect: Rect, action: Action }
struct Gesture { start:(i32,i32),max:(i32,i32),at:Instant,band:bool,carousel:f32,files_scroll:usize }
struct FileEntry { name:String,detail:String,path:PathBuf,directory:bool }

fn carousel_offset(index:usize,position:f32)->f32 {
    let half=TILE_COUNT as f32/2.;
    (index as f32-position+half).rem_euclid(TILE_COUNT as f32)-half
}
fn band_rect(width:i32,height:i32)->Rect {Rect{x:0,y:TITLE_HEIGHT+14,w:width,h:height-TITLE_HEIGHT-72}}
fn tile_rect(width:i32,height:i32,index:usize,position:f32)->Rect {
    let band=band_rect(width,height);let pitch=width/3;
    Rect{x:width/2+(carousel_offset(index,position)*pitch as f32).round() as i32-pitch/2,
        y:band.y,w:pitch,h:band.h}
}
fn back_rect()->Rect {Rect{x:12,y:15,w:76,h:48}}
fn power_rect(width:i32)->Rect {Rect{x:width-96,y:15,w:84,h:48}}

struct App {
    page: Page,
    selected: usize,
    carousel: f32,
    angles: [f32; TILE_COUNT],
    focus: [f32; TILE_COUNT],
    light: bool,
    rotation: Rotation,
    status: Status,
    display: String,
    touch: String,
    notice: String,
    notice_until: Instant,
    gesture: Option<Gesture>,
    hits: Vec<Hit>,
    busy: bool,
    preview: bool,
    files: Vec<FileEntry>,
    file_directory: PathBuf,
    files_scroll:usize,
    session: Option<app_bridge::Session>,
    app_return:Page,
    app_path:Option<PathBuf>,
    app_error:Option<String>,
    closing_to:Option<Page>,
    power_return:Page,
    power_controls:(bool,bool),
    pending_system:Option<&'static str>,
    pending_launch:Option<&'static str>,
    keyboard:Keyboard,
    gamepad:Gamepad,
    pointer:Pointer,
    power_down:Option<Instant>,
    auto_rotate:bool,
    orientation_stability:orientation::Stability,
    calibration:Calibration,
    calibrated:bool,
    calibration_guide:Option<Guide>,
    calibration_return:Page,
    animation_until:Instant,
}

impl App {
    fn new(preview: bool, rotation: Rotation) -> Self {
        Self { page: Page::Home, selected: 0, carousel: 0., angles: [0.; TILE_COUNT], focus: [0.; TILE_COUNT],
            light: false, rotation, status: Status::preview(), display: String::new(),
            touch: if preview { "Not probed in preview".into() } else { "Waiting for Goodix evdev".into() },
            notice: String::new(), notice_until: Instant::now(), gesture: None, hits: Vec::new(),
            busy: false, preview, files: Vec::new(),file_directory:PathBuf::from(FILE_ROOT),files_scroll:0,
            session:None,app_return:Page::Home,app_path:None,app_error:None,closing_to:None,
            power_return:Page::Home,power_controls:(false,false),pending_system:None,pending_launch:None,keyboard:Keyboard::new(),gamepad:Gamepad::new(),pointer:Pointer::new(),power_down:None,
            auto_rotate:true,orientation_stability:orientation::Stability::new(),
            calibration:Calibration::default(),calibrated:false,calibration_guide:None,calibration_return:Page::Home,
            animation_until:Instant::now()+Duration::from_millis(600) }
    }
    fn start_calibration(&mut self,width:usize,height:usize) {
        self.calibration_return=if matches!(self.page,Page::Calibration|Page::Application(_)){Page::Home}else{self.page};
        self.release_input(width as i32,height as i32);
        self.calibration_guide=Some(Guide::new(width,height,self.rotation));
        self.page=Page::Calibration;self.notice_until=Instant::now();
        self.orientation_stability.reset();
    }
    fn cancel_calibration(&mut self) {
        self.calibration_guide=None;self.page=self.calibration_return;self.gesture=None;
        self.notice("Touch setup skipped. Open Settings to try again.");
    }
    fn animate(&mut self) {self.animation_until=Instant::now()+Duration::from_millis(450);}
    fn animating(&self,now:Instant)->bool {
        self.page==Page::Home&&(now<self.animation_until||self.gesture.as_ref().is_some_and(|g|g.band)
            ||carousel_offset(self.selected,self.carousel).abs()>0.002
            ||self.focus.iter().enumerate().any(|(i,&v)|(v-if i==self.selected{1.}else{0.}).abs()>0.01))
    }
    fn notice(&mut self, text: impl Into<String>) { self.notice = text.into(); self.notice_until = Instant::now() + Duration::from_secs(5); }
    fn hit(&mut self, rect: Rect, action: Action) { self.hits.push(Hit { rect, action }); }
    fn activate(&mut self,width:usize,height:usize) {
        match self.selected {
            0=>self.open_files(FileKind::Games),1=>self.open_files(FileKind::Media),
            2=>self.launch("browser",None,width,height),3=>self.open_files(FileKind::Storage),
            4=>self.page=Page::Settings,5=>self.launch("xbox",None,width,height),
            6=>self.launch("phone",None,width,height),_=>{},
        }
    }
    fn open_files(&mut self,kind:FileKind) {
        self.page=Page::Files(kind);self.file_directory=PathBuf::from(FILE_ROOT);self.files_scroll=0;self.refresh_files();
    }
    fn refresh_files(&mut self) {
        self.files.clear();
        let root=Path::new(FILE_ROOT);
        if !self.file_directory.starts_with(root) {self.notice("File location outside Device storage");return;}
        let canonical_root=match root.canonicalize(){Ok(path)=>path,Err(error)=>{self.notice(format!("Device files unavailable: {error}"));return;}};
        match fs::read_dir(&self.file_directory) {
            Ok(entries) => {
                for entry in entries.take(2048).filter_map(Result::ok) {
                    let Ok(kind) = entry.file_type() else { continue; };
                    if !kind.is_file()&&!kind.is_dir() {continue;}
                    let Ok(canonical)=entry.path().canonicalize() else {continue;};
                    if !canonical.starts_with(&canonical_root) {continue;}
                    let path=entry.path();
                    let label = entry.file_name().to_string_lossy().chars()
                        .filter(|c| !c.is_control()).take(128).collect::<String>();
                    let detail = if kind.is_dir() { "Folder".into() }
                        else { entry.metadata().map(|m| format!("{} bytes", m.len())).unwrap_or_else(|_| "File".into()) };
                    self.files.push(FileEntry{name:label,detail,path,directory:kind.is_dir()});
                }
                self.files.sort_by(|a,b|b.directory.cmp(&a.directory).then_with(||a.name.to_lowercase().cmp(&b.name.to_lowercase())));
            }
            Err(e) => self.notice(format!("Device files unavailable: {e}")),
        }
    }
    fn launch(&mut self,id:&'static str,path:Option<PathBuf>,width:usize,height:usize) {
        if self.session.is_some() {self.notice("Close the current application first");return;}
        if !matches!(self.page,Page::Application(_)) {self.app_return=self.page;}
        self.page=Page::Application(id);self.app_path=path;self.app_error=None;self.closing_to=None;
        self.keyboard.visible=false;self.gamepad=Gamepad::new();self.gamepad.visible=matches!(id,"xbox"|"games");
        self.pointer=Pointer::new();self.gesture=None;
        if self.preview {return;}
        match app_bridge::Session::spawn(id,self.app_path.as_deref(),width,height-TITLE_HEIGHT as usize) {
            Ok(session)=>self.session=Some(session),Err(error)=>self.app_error=Some(format!("Could not start {id}: {error}")),
        }
    }
    fn send(&mut self,commands:Vec<String>) {
        if let Some(session)=&mut self.session {
            for command in commands {if let Err(error)=session.send(&command) {session.fail(format!("Application input: {error}"));break;}}
        }
    }
    fn release_input(&mut self,width:i32,height:i32) {
        let commands=self.pointer.touch(Touch::Cancel,Instant::now());self.send(commands);
        self.gamepad.visible=false;let commands=self.gamepad.update(&[],width,height);self.send(commands);
        self.gesture=None;self.keyboard.visible=false;
    }
    fn close_to(&mut self,page:Page,width:i32,height:i32) {
        self.pending_launch=None;
        self.release_input(width,height);
        if let Some(session)=&mut self.session {session.stop();self.closing_to=Some(page);}
        else {self.page=page;self.app_error=None;}
    }
    fn rotate_to(&mut self,rotation:Rotation,width:i32,height:i32) {
        let controls=(self.keyboard.visible,self.gamepad.visible);
        self.release_input(width,height);self.rotation=rotation;
        self.keyboard.visible=controls.0;self.gamepad.visible=controls.1;
    }
    fn poll_session(&mut self,width:usize,height:usize) {
        let result=match &mut self.session {Some(session)=>session.poll(),None=>return};
        match result {
            Ok(Some(status))=>{
                let session=self.session.take().unwrap();
                self.app_error=session.error.clone().or_else(||(!status.success()).then(||format!("Application exited {status}; see /run/diagnostics/apps-runtime.log")));
                if self.pending_system.is_none() {
                    if let Some(page)=self.closing_to.take() {self.page=page;self.app_error=None;}
                    else if self.app_error.is_none() {self.page=self.app_return;}
                    else if self.page==Page::Power {self.power_return=self.app_return;}
                }
                self.keyboard.visible=false;self.gamepad=Gamepad::new();self.pointer=Pointer::new();self.gesture=None;
                if self.pending_system.is_none(){if let Some(id)=self.pending_launch.take(){self.launch(id,None,width,height);}}
            },
            Ok(None)=>{},Err(error)=>{if let Some(session)=&mut self.session {session.fail(format!("Application supervisor: {error}"));}},
        }
    }
    fn app_touch(&mut self,event:Touch,width:i32,height:i32)->bool {
        if !matches!(self.page,Page::Application(_))||self.session.as_ref().is_none_or(|session|!session.ready()||session.closing()) {return false;}
        let now=Instant::now();
        if self.pointer.active() {
            let mapped=match event {
                Touch::Move(x,y)=>Touch::Move(x.clamp(0,width-1),(y-TITLE_HEIGHT).clamp(0,height-TITLE_HEIGHT-1)),
                Touch::Up(x,y)=>Touch::Up(x.clamp(0,width-1),(y-TITLE_HEIGHT).clamp(0,height-TITLE_HEIGHT-1)),
                other=>other,
            };
            let commands=self.pointer.touch(mapped,now);self.send(commands);return true;
        }
        if let Touch::Down(x,y)=event {
            if self.gamepad.captures(width,height,x,y) {self.gesture=None;return true;}
            let keyboard_top=self.keyboard.keys(width,height).first().map(|key|key.rect.y).unwrap_or(height);
            if y>=TITLE_HEIGHT&&(!self.keyboard.visible||y<keyboard_top) {
                let commands=self.pointer.touch(Touch::Down(x,y-TITLE_HEIGHT),now);self.send(commands);self.gesture=None;return true;
            }
        }
        false
    }
    fn input(&mut self, event: Event, width: i32,height:i32) -> Option<Action> {
        self.animate();
        if self.page==Page::Calibration {
            match event {
                Event::Touch(touch)=>{
                    let completed=self.calibration_guide.as_mut().and_then(|guide|guide.touch(touch));
                    if let Some(calibration)=completed {
                        self.calibration=calibration;self.calibrated=true;
                        self.calibration_guide=None;self.page=self.calibration_return;self.gesture=None;
                        if self.preview{self.notice("Touch calibration complete.");}
                        else{match save_preferences(self){
                            Ok(())=>{eprintln!("Diamond: measured touch calibration saved");self.notice("Touch calibration saved.");},
                            Err(error)=>self.notice(format!("Touch calibrated for this session; settings could not be saved: {error}")),
                        }}
                    }
                    return None;
                },
                Event::Key(114|1|158)=>return Some(Action::CancelCalibration),
                Event::Key(115)=>{if let Some(guide)=&mut self.calibration_guide{guide.restart();}return None;},
                Event::Power(_)=>{},
                Event::Key(_)=>return None,
            }
        }
        match event {
            Event::Power(down)=>{self.power_down=if down{Some(Instant::now())}else{None};None},
            Event::Key(code) => match code {
                103 | 105 => Some(Action::Select((self.selected + TILE_COUNT-1) % TILE_COUNT)),
                106 | 108 => Some(Action::Select((self.selected + 1) % TILE_COUNT)),
                114=>Some(Action::Volume("down")),115=>Some(Action::Volume("up")),
                28 => Some(if self.page == Page::Home { Action::Open } else { Action::Home }),
                1 | 158 => Some(Action::Back),116=>Some(Action::Power),139 => Some(Action::Settings),
                172 => Some(Action::Home), _ => None,
            },
            Event::Touch(Touch::Cancel) => {self.gesture=None;self.carousel=self.selected as f32;None},
            Event::Touch(Touch::Down(x,y)) => {
                self.gesture=Some(Gesture{start:(x,y),max:(0,0),at:Instant::now(),
                    band:self.page==Page::Home&&band_rect(width,height).contains(x,y),carousel:self.carousel,files_scroll:self.files_scroll});None
            },
            Event::Touch(Touch::Move(x,y)) => {
                if let Some(gesture)=&mut self.gesture {
                    let(dx,dy)=(x-gesture.start.0,y-gesture.start.1);
                    gesture.max.0=gesture.max.0.max(dx.abs());gesture.max.1=gesture.max.1.max(dy.abs());
                    if gesture.band&&gesture.max.0>18&&gesture.max.0>gesture.max.1 {
                        self.carousel=(gesture.carousel-dx as f32/(width as f32/3.)).rem_euclid(TILE_COUNT as f32);
                    }
                    if matches!(self.page,Page::Files(_))&&gesture.start.1>=TITLE_HEIGHT&&gesture.max.1>18 {
                        let rows=((height-160)/56).max(1) as usize;
                        self.files_scroll=(gesture.files_scroll as i32-dy/56).clamp(0,self.files.len().saturating_sub(rows) as i32) as usize;
                    }
                }
                None
            }
            Event::Touch(Touch::Up(x,y)) => {
                let Some(gesture)=self.gesture.take() else{return None;};
                let(dx,dy)=(x-gesture.start.0,y-gesture.start.1);
                let(max_x,max_y)=(gesture.max.0.max(dx.abs()),gesture.max.1.max(dy.abs()));
                if gesture.band&&max_x>18&&max_x>max_y {
                    self.carousel=(gesture.carousel-dx as f32/(width as f32/3.)).rem_euclid(TILE_COUNT as f32);
                    let mut selected=self.carousel.round() as usize%TILE_COUNT;
                    if selected==self.selected&&dx.abs()>width/10 {selected=(selected+if dx<0{1}else{TILE_COUNT-1})%TILE_COUNT;}
                    return Some(Action::Select(selected));
                }
                if max_x>18||max_y>18||gesture.at.elapsed()>Duration::from_secs(2){return None;}
                self.hits.iter().rev().find(|hit|hit.rect.contains(gesture.start.0,gesture.start.1)&&hit.rect.contains(x,y)).map(|hit|hit.action)
            }
        }
    }
    fn power_tick(&mut self,now:Instant)->Option<Action> {
        if self.power_down.is_some_and(|pressed|now.duration_since(pressed)>=Duration::from_millis(1200)) {
            self.power_down=None;Some(Action::Power)
        }else{None}
    }
}

fn save_preferences(app: &App) -> io::Result<()> {
    // The boot storage service owns this path's RAM/eMMC mapping. The UI never
    // mounts a partition or chooses a storage device itself.
    fs::create_dir_all(STATE_DIR)?;
    let temp = format!("{SETTINGS}.new");
    let mut file = OpenOptions::new().write(true).create(true).truncate(true).open(&temp)?;
    file.set_permissions(fs::Permissions::from_mode(0o600))?;
    file.write_all(preferences_text(app).as_bytes())?;
    drop(file);
    fs::rename(temp, SETTINGS)
}

fn load_preferences(app: &mut App) {
    let Ok(text) = bounded_text(SETTINGS, 512) else { return; };
    apply_preferences(app,&text);
}

fn preferences_text(app:&App)->String {
    let mut text=format!("theme={}\nrotation={}\nauto_rotate={}\n",if app.light{"light"}else{"dark"},app.rotation.degrees(),if app.auto_rotate{"on"}else{"off"});
    if app.calibrated{text.push_str(&format!("touch_calibration={}\n",app.calibration.encode()));}
    text
}

fn apply_preferences(app:&mut App,text:&str) {
    for line in text.lines() {
        if line == "theme=light" { app.light = true; }
        if line == "auto_rotate=off" { app.auto_rotate=false; }
        if let Some(value) = line.strip_prefix("rotation=") {
            if let Ok(rotation) = Rotation::parse(value) { app.rotation = rotation; }
        }
        if let Some(value)=line.strip_prefix("touch_calibration=") {
            if let Some(calibration)=Calibration::parse(value){app.calibration=calibration;app.calibrated=true;}
        }
    }
}

fn wrapped(screen: &mut Screen, x: i32, mut y: i32, text: &str, scale: i32, width: i32, color: u32) -> i32 {
    let limit = (width / (6 * scale)).max(1) as usize;
    let mut line = String::new();
    for word in text.split_whitespace() {
        if !line.is_empty() && line.chars().count() + 1 + word.chars().count() > limit {
            screen.text_case(x, y, &line, scale, color); y += 13 * scale; line.clear();
        }
        if !line.is_empty() { line.push(' '); }
        line.push_str(word);
    }
    if !line.is_empty() { screen.text_case(x, y, fit_text(&line, scale, width), scale, color); y += 13 * scale; }
    y
}

fn button(screen: &mut Screen, app: &mut App, rect: Rect, label: &str, action: Action, accent: bool) {
    let fill = if accent { 0x146a5c } else { 0x292929 };
    screen.rounded(rect.x, rect.y, rect.w, rect.h, 12, fill);
    let scale = if text_width(label, 2) <= rect.w - 18 { 2 } else { 1 };
    let text = fit_text(label, scale, rect.w - 16);
    screen.text_case(rect.x + (rect.w-text_width(text,scale))/2, rect.y+(rect.h-7*scale)/2,
        text, scale, 0xffffff);
    app.hit(rect, action);
}

fn card(screen: &mut Screen, app: &mut App, rect: Rect, kind: Icon, label: &str, value: &str, action: Action) {
    menu_card(screen, rect.x, rect.y, rect.w, rect.h, 0., kind, label, value);
    app.hit(rect, action);
}

fn page_title(page:Page)->&'static str {
    match page {
        Page::Home=>"DIAMOND",Page::Settings=>"Settings",Page::Device=>"Device info",
        Page::Edl=>"Qualcomm EDL",Page::Power=>"Power",Page::Calibration=>"Touch setup",
        Page::Files(FileKind::Games)=>"Games",Page::Files(FileKind::Media)=>"Media",Page::Files(FileKind::Storage)=>"Device files",
        Page::Application(id)=>match id {"browser"=>"Firefox","xbox"=>"Xbox","media"=>"Media","games"=>"Games","phone"=>"Phone","network"=>"Wi-Fi",_=>"Application"},
    }
}

fn draw_phone(screen:&mut Screen,rect:Rect,focus:f32) {
    let cx=rect.x+rect.w/2;let cy=rect.y+(rect.h-52)/2;
    let size=((rect.w-24).min(rect.h-65) as f32*(0.68+0.32*focus)) as i32;
    let left=cx-size/3;let top=cy-size/2;
    screen.rounded(left+7,top+7,size*2/3,size,20,0x12493e);
    screen.rounded(left,top,size*2/3,size,20,0x3cd2a6);
    screen.rounded(left+10,top+22,size*2/3-20,size-42,8,0x132e29);
    let hand=size/6;
    screen.rounded(cx-hand,cy-hand/2,hand/2,hand,6,0xd6fff0);
    screen.rounded(cx-hand,cy+hand/3,hand*2,hand/2,6,0xd6fff0);
    screen.rounded(cx+hand/2,cy-hand/2,hand/2,hand,6,0xd6fff0);
    screen.rounded(cx-9,top+7,18,4,2,0x154b40);
    let y=cy+((rect.w-24).min(rect.h-65) as f32*0.51) as i32+5;
    screen.text_case(cx-text_width("Phone",2)/2,y,"Phone",2,blend(0xa6acb2,0xffffff,focus));
    if focus>0.7 {screen.text_case(cx-text_width("Calls and messages",1)/2,y+31,"Calls and messages",1,0xb4c6d3);}
}

fn render(screen: &mut Screen, app: &mut App, assets: &Assets, _phase: f32, delta: f32) {
    app.hits.clear();screen.light=app.light;
    let (w,h)=(screen.width as i32,screen.height as i32);
    assets.paint_background(screen);
    let easing=(delta*10.).clamp(0.,1.);
    if !app.gesture.as_ref().is_some_and(|gesture|gesture.band&&gesture.max.0>18) {
        app.carousel=(app.carousel+carousel_offset(app.selected,app.carousel)*easing).rem_euclid(TILE_COUNT as f32);
    }
    for n in 0..TILE_COUNT {
        app.focus[n]+=(if app.page==Page::Home&&app.selected==n {1.}else{0.}-app.focus[n])*easing;
        if n==app.selected {if Instant::now()<app.animation_until{app.angles[n]=(app.angles[n]+delta*1.25).rem_euclid(std::f32::consts::TAU);}}
        else {app.angles[n]*=1.-easing;}
    }
    match app.page {
        Page::Home=>{
            for n in 0..TILE_COUNT {
                let rect=tile_rect(w,h,n,app.carousel);
                if rect.x+rect.w<=0||rect.x>=w {continue;}
                if n<6 {
                    let detail=match n {0=>"Choose a game",1=>"Audio and video",2=>"Web browser",3=>"Browse your files",4=>"Display and network",_=>"Cloud gaming"};
                    home_scene::tile(screen,&assets.models[n],(rect.x,rect.y,rect.w,rect.h),
                        app.angles[n],app.focus[n],ICONS[n],LABELS[n],detail);
                }else {draw_phone(screen,rect,app.focus[n]);}
                let left=rect.x.max(0);let right=(rect.x+rect.w).min(w);
                if right-left>=48 {app.hit(Rect{x:left,w:right-left,..rect},Action::Activate(n));}
            }
            let dots=TILE_COUNT as i32*20;
            for n in 0..TILE_COUNT {screen.rounded((w-dots)/2+n as i32*20,h-48,7,7,3,if n==app.selected{0x6addc4}else{0x444b4b});}
            let hint="Swipe the band  /  Touch an app to open";
            screen.text_case((w-text_width(hint,1))/2,h-25,hint,1,0xaab9bf);
        },
        Page::Settings=>{
            let margin=24;let gap=16;let cw=(w-2*margin-gap)/2;let ch=((h-TITLE_HEIGHT-125)/4).clamp(62,100);
            let bright=app.status.brightness.map(|n|format!("{n}%")).unwrap_or_else(||"Unavailable".into());
            let y=TITLE_HEIGHT+18;
            card(screen,app,Rect{x:margin,y,w:cw,h:ch},Icon::Brightness,"Brightness -",&bright,Action::Brightness(-10));
            card(screen,app,Rect{x:margin+cw+gap,y,w:cw,h:ch},Icon::Brightness,"Brightness +",&bright,Action::Brightness(10));
            card(screen,app,Rect{x:margin,y:y+ch+10,w:cw,h:ch},Icon::Theme,"Theme",if app.light{"Light"}else{"Dark"},Action::Theme);
            card(screen,app,Rect{x:margin+cw+gap,y:y+ch+10,w:cw,h:ch},Icon::Joystick,"Landscape side","Flip 180 degrees",Action::Rotate);
            card(screen,app,Rect{x:margin,y:y+2*(ch+10),w:cw,h:ch},Icon::Wifi,"Wi-Fi","Connect and manage networks",Action::Launch("network"));
            card(screen,app,Rect{x:margin+cw+gap,y:y+2*(ch+10),w:cw,h:ch},Icon::Settings,"Device info","Live hardware readings",Action::Device);
            card(screen,app,Rect{x:margin,y:y+3*(ch+10),w:cw,h:ch},Icon::Storage,"Enter EDL","Confirm to restart",Action::Edl);
            card(screen,app,Rect{x:margin+cw+gap,y:y+3*(ch+10),w:cw,h:ch},Icon::Joystick,"Auto landscape",if app.auto_rotate{"On (requires MPU6050)"}else{"Off / manual side"},Action::AutoRotate);
            button(screen,app,Rect{x:margin,y:y+4*(ch+10),w:w-2*margin,h:42},"Calibrate touch",Action::Calibrate,false);
        },
        Page::Calibration=>{
            if let Some(guide)=&app.calibration_guide {
                let (x,y)=guide.target();
                let text=format!("Touch setup: {} of 5",guide.step()+1);
                screen.text_case((w-text_width(&text,2))/2,32,&text,2,0xffffff);
                // No mapped button is required: every single-finger tap records
                // a sample, and the physical volume keys retry/skip the guide.
                let message=fit_text(guide.message,1,w-40);
                screen.text_case((w-text_width(message,1))/2,TITLE_HEIGHT+10,message,1,0xc6d6d0);
                screen.text_case((w-text_width("Volume +: start again    Volume -: skip",1))/2,h-24,"Volume +: start again    Volume -: skip",1,0xabbcb5);
                let color=if guide.contact_received(){0xffd074}else{0x7cffe0};
                screen.rounded(x-22,y-22,45,45,22,0x25534a);
                screen.rect(x-28,y-2,57,5,color);
                screen.rect(x-2,y-28,5,57,color);
                screen.rounded(x-4,y-4,9,9,4,0xffffff);
            }
        },
        Page::Device=>{
            let rows=[("Kernel",app.status.kernel.clone()),("Framebuffer",app.display.clone()),("Touch",app.touch.clone()),
                ("USB console",app.status.usb.clone()),("Battery",app.status.battery.clone()),("Backlight",app.status.backlight.clone()),
                ("Accelerometer",app.status.orientation.clone()),("Storage",app.status.storage.clone())];
            let mut y=TITLE_HEIGHT+18;
            for (title,value) in rows {screen.text_case(24,y,title,2,0x86c7bf);y=wrapped(screen,250,y+3,&value,1,w-276,0xe1e8e9).max(y+24)+25;}
            screen.text_case(24,h-25,"Readings are reported by this tablet; unavailable values are not estimated.",1,0x9caeb4);
        },
        Page::Edl=>{
            let y=(h-280)/2+20;let x=(w-680).max(32)/2;let cw=w-2*x;
            screen.rounded(x,y,cw,280,22,0x292929);
            screen.text_case(x+28,y+30,"Enter Qualcomm EDL?",3,0xffffff);
            wrapped(screen,x+28,y+82,"This restarts the tablet into its USB flashing mode. The display and console disconnect. Nothing is flashed by this action.",2,cw-56,0xd1dadd);
            button(screen,app,Rect{x:x+28,y:y+208,w:(cw-72)/2,h:48},"Cancel",Action::Back,false);
            button(screen,app,Rect{x:x+cw/2+8,y:y+208,w:(cw-72)/2,h:48},"Enter EDL",Action::ConfirmEdl,true);
        },
        Page::Power=>{
            let x=(w-620).max(32)/2;let cw=w-2*x;let y=TITLE_HEIGHT+50;
            screen.rounded(x,y,cw,h-y-48,22,0x292929);
            screen.text_case(x+28,y+28,"Power",3,0xffffff);
            wrapped(screen,x+28,y+74,"Close applications and safely power off, or restart the tablet.",2,cw-56,0xd1dadd);
            let bw=cw-56;let bh=50;
            button(screen,app,Rect{x:x+28,y:y+132,w:bw,h:bh},"Power off",Action::PowerOff,true);
            button(screen,app,Rect{x:x+28,y:y+195,w:bw,h:bh},"Restart",Action::Reboot,false);
            button(screen,app,Rect{x:x+28,y:y+258,w:bw,h:bh},"Cancel",Action::Back,false);
        },
        Page::Files(kind)=>{
            let location=app.file_directory.strip_prefix(FILE_ROOT).unwrap_or(Path::new(""));
            let label=if location.as_os_str().is_empty(){"Device storage".into()}else{format!("Device / {}",location.display())};
            screen.text_case(24,TITLE_HEIGHT+20,fit_text(&label,2,w-48),2,0xcfe4de);
            if app.files.is_empty() {
                let message=match kind {FileKind::Games=>"No games in this folder",FileKind::Media=>"No media files in this folder",FileKind::Storage=>"This folder is empty"};
                icon(screen,w/2-42,h/2-90,84,Icon::Storage,0xd4a07a);
                screen.text_case((w-text_width(message,2))/2,h/2+20,message,2,0xf0f0f0);
                wrapped(screen,80,h/2+65,"Place your files under /storage/Device from the USB shell, then reopen this folder.",1,w-160,0x9aaeb5);
            }else{
                let rows=((h-160)/56).max(1) as usize;
                for (row,index) in (app.files_scroll..app.files.len()).take(rows).enumerate() {
                    let entry=&app.files[index];let y=TITLE_HEIGHT+58+row as i32*56;
                    let rect=Rect{x:24,y,w:w-48,h:49};
                    screen.rounded(rect.x,rect.y,rect.w,rect.h,10,0x292929);
                    screen.text_case(38,y+9,fit_text(&entry.name,2,w-300),2,0xffffff);
                    screen.text_case(w-230,y+18,fit_text(&entry.detail,1,196),1,0xabc7be);
                    app.hit(rect,Action::File(index));
                }
                let footer=format!("{} files and folders  /  Swipe to scroll",app.files.len());
                screen.text_case(24,h-20,&footer,1,0xaab9bf);
            }
        },
        Page::Application(_)=>{
            let presented=match app.session.as_mut() {
                Some(session)=>match session.present(&mut screen.pixels,screen.stride,TITLE_HEIGHT as usize) {
                    Ok(value)=>value,Err(error)=>{session.fail(format!("Application frame: {error}"));false},
                },None=>false,
            };
            if !presented {
                let message=app.app_error.clone().or_else(||app.session.as_ref().and_then(|session|session.error.clone()));
                let title=if message.is_some(){"Application could not continue"}else if app.preview{"Application preview"}else{"Starting application..."};
                screen.text_case(40,TITLE_HEIGHT+65,title,2,0xe1f1eb);
                if let Some(error)=message {wrapped(screen,40,TITLE_HEIGHT+110,&error,2,w-80,0xdfc0ac);
                    if app.session.is_none() {button(screen,app,Rect{x:40,y:h-105,w:170,h:50},"Try again",Action::Retry,true);}}
                else {wrapped(screen,40,TITLE_HEIGHT+110,"The title-bar Back button stays available while the application starts.",2,w-80,0xa8bcb6);}
            }
            if app.gamepad.visible&&app.session.as_ref().is_some_and(|session|session.ready()&&!session.closing()) {
                for (cx,cy,r) in Gamepad::sticks(w,h) {screen.rounded(cx-r,cy-r,r*2,r*2,r,0x22483f);screen.rounded(cx-12,cy-12,24,24,12,0x8bb4a8);}
                for cap in Gamepad::caps(w,h) {
                    screen.rounded(cap.rect.x,cap.rect.y,cap.rect.w,cap.rect.h,12,0x284c42);
                    let scale=if text_width(cap.label,2)<cap.rect.w-8{2}else{1};
                    screen.text_case(cap.rect.x+(cap.rect.w-text_width(cap.label,scale))/2,cap.rect.y+(cap.rect.h-7*scale)/2,cap.label,scale,0xffffff);
                }
            }
            if app.keyboard.visible {
                let caps=app.keyboard.keys(w,h);let y=caps.first().map(|cap|cap.rect.y).unwrap_or(h);
                screen.rect(0,y-8,w,h-y+8,0x1c302a);
                for cap in caps {button(screen,app,cap.rect,&cap.label,Action::Key(cap.key),matches!(cap.key,Key::Return));}
            }
            if app.session.as_ref().is_some_and(|session|session.closing()) {
                screen.rounded(w/2-160,TITLE_HEIGHT+18,320,44,12,0x344c43);
                screen.text_case(w/2-135,TITLE_HEIGHT+34,"Closing application...",2,0xffffff);
            }
        },
    }
    // The calibration guide is intentionally independent of mapped controls.
    if app.page==Page::Calibration{return;}
    // Draw the native title bar last. An application cannot cover Back/Power.
    screen.rect(0,0,w,TITLE_HEIGHT,0x141c19);
    if app.page==Page::Home {
        let diamond=[(25.,20.),(40.,35.),(25.,50.),(10.,35.)];
        screen.triangle(diamond[0],diamond[1],diamond[2],0x65d8d0);screen.triangle(diamond[0],diamond[2],diamond[3],0xb0f3e7);
        screen.text_case(51,26,"DIAMOND",3,0xffffff);
        screen.text_case(52,54,"ALCATEL ONETOUCH PIXI 7 4G",1,0xaeb8c1);
        let battery=fit_text(&app.status.battery,1,(w-370).max(80));
        screen.text_case(w-115-text_width(battery,1),25,battery,1,0xc3d2d5);
        let clock=if app.preview{"PREVIEW".to_owned()}else{
            let seconds=SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs();
            if seconds<1577836800{"TIME NOT SET".into()}else{format!("{:02}:{:02} UTC",seconds/3600%24,seconds/60%60)}
        };
        screen.text_case(w-115-text_width(&clock,1),47,&clock,1,0x9aa7ae);
    }else{
        button(screen,app,back_rect(),"Back",Action::Back,false);
        screen.text_case(104,30,fit_text(page_title(app.page),3,(w-440).max(100)),3,0xffffff);
        if let Page::Application(id)=app.page {
            button(screen,app,Rect{x:w-218,y:15,w:110,h:48},"Keyboard",Action::Keyboard,app.keyboard.visible);
            if matches!(id,"xbox"|"games") {button(screen,app,Rect{x:w-314,y:15,w:84,h:48},"Pad",Action::Pad,app.gamepad.visible);}
        }
    }
    if app.page!=Page::Power {button(screen,app,power_rect(w),"Power",Action::Power,false);}
    if app.status.active_calls>0&&app.page!=Page::Power {
        button(screen,app,Rect{x:w/2-155,y:15,w:220,h:48},"Call active / Phone",Action::Launch("phone"),true);
    }
    if app.busy||Instant::now()<app.notice_until {
        let text=if app.busy{"Closing applications and applying system action..."}else{app.notice.as_str()};
        screen.rounded(18,TITLE_HEIGHT+7,w-36,40,10,0x36413f);
        screen.text_case(30,TITLE_HEIGHT+22,fit_text(text,1,w-60),1,0xffffff);
    }
}

fn write_ppm(file: &mut File, screen: &Screen) -> io::Result<()> {
    write!(file,"P6\n{} {}\n255\n",screen.width,screen.height)?;
    let mut row=Vec::with_capacity(screen.width*3);
    for source in screen.pixels.chunks_exact(screen.stride) {
        row.clear();
        for pixel in source.chunks_exact(4) { row.extend_from_slice(&[pixel[2],pixel[1],pixel[0]]); }
        file.write_all(&row)?;
    }
    file.flush()
}

fn preview(options: Options, path: &Path) -> io::Result<()> {
    // The only opened path is the explicitly requested output file.
    let mut output=File::create(path)?;
    let mut screen=new_screen(output.try_clone()?,options.width,options.height);
    let mut app=App::new(true,options.rotation.unwrap_or(Rotation::R90));
    app.page=options.preview_page; app.selected=options.preview_select;
    app.carousel=app.selected as f32; app.focus[app.selected]=1.;
    app.display=format!("{}x{} preview canvas; no fbdev opened",options.width,options.height);
    if app.page==Page::Calibration{app.start_calibration(options.width,options.height);}
    render(&mut screen,&mut app,&Assets::new(),0.65,0.);
    write_ppm(&mut output,&screen)
}

enum Work { Brightness(u32), Target(&'static str), Volume(&'static str) }

fn action_worker() -> (mpsc::Sender<Work>,mpsc::Receiver<Result<String,String>>) {
    let (send,work)=mpsc::channel();let (done,receive)=mpsc::channel();
    thread::spawn(move || while let Ok(action)=work.recv() {
        let result=match action {
            Work::Brightness(value)=>set_brightness(value).map(|_|format!("Brightness set to {value}%")).map_err(|error|error.to_string()),
            Work::Volume(direction)=>{
                if !Path::new("/sbin/mixos-volume").is_file(){Err("Volume control unavailable: this image has no /sbin/mixos-volume helper".into())}
                else{match Command::new("/sbin/mixos-volume").arg(direction).stdin(Stdio::null()).output(){
                    Ok(output)=>{
                        let report=String::from_utf8_lossy(if output.status.success(){&output.stdout}else{&output.stderr}).trim().to_owned();
                        if output.status.success(){Ok(if report.is_empty(){"Audio helper applied the volume action".into()}else{report})}
                        else{Err(if report.is_empty(){format!("Volume helper exited {}; inspect mixos-status audio",output.status)}else{report})}
                    },Err(error)=>Err(format!("Volume control unavailable: {error}")),
                }}
            },
            Work::Target(target)=>{
                // The target helper owns identity checks, graceful service shutdown,
                // sync and the supported reboot/poweroff operation. No shell fallback.
                match Command::new(TARGET_HELPER).arg(target).stdin(Stdio::null()).output() {
                    Ok(output)=>{
                        let text=String::from_utf8_lossy(&output.stderr).trim().to_owned();
                        if output.status.success(){Err(format!("{target} helper returned; transition is not confirmed"))}
                        else{Err(if text.is_empty(){format!("{target} helper exited {}",output.status)}else{text})}
                    },Err(error)=>Err(format!("Cannot start {target} helper: {error}")),
                }
            },
        };
        if done.send(result).is_err(){break;}
    });
    (send,receive)
}

fn dispatch(app:&mut App,action:Action,width:usize,height:usize,work:&mpsc::Sender<Work>)->io::Result<()> {
    if app.busy{return Ok(());}
    app.animate();
    let(w,h)=(width as i32,height as i32);
    match action {
        Action::Select(index)=>{if app.page==Page::Home{app.selected=index%TILE_COUNT;}},
        Action::Activate(index)=>{if app.page==Page::Home{app.selected=index%TILE_COUNT;app.activate(width,height);}},
        Action::Open=>{if app.page==Page::Home{app.activate(width,height);}},
        Action::Back=>match app.page {
            Page::Calibration=>app.cancel_calibration(),
            Page::Power=>{app.page=app.power_return;app.keyboard.visible=app.power_controls.0;app.gamepad.visible=app.power_controls.1;},
            Page::Application(_)=>app.close_to(app.app_return,w,h),
            Page::Edl|Page::Device=>app.page=Page::Settings,
            Page::Files(_)=>{
                if app.file_directory!=Path::new(FILE_ROOT){app.file_directory.pop();app.files_scroll=0;app.refresh_files();}
                else{app.page=Page::Home;}
            },_=>app.page=Page::Home,
        },
        Action::Home=>app.close_to(Page::Home,w,h),
        Action::Settings=>app.close_to(Page::Settings,w,h),
        Action::Device=>app.page=Page::Device,
        Action::Calibrate=>{if app.session.is_none(){app.start_calibration(width,height);}else{app.notice("Close the application before touch setup.");}},
        Action::CancelCalibration=>{if app.page==Page::Calibration{app.cancel_calibration();}},
        Action::Edl=>app.page=Page::Edl,
        Action::ConfirmEdl|Action::PowerOff|Action::Reboot=>{
            let target=match action {
                Action::ConfirmEdl if app.page==Page::Edl=>Some("edl"),
                Action::PowerOff if app.page==Page::Power=>Some("poweroff"),
                Action::Reboot if app.page==Page::Power=>Some("reboot"),_=>None,
            };
            if let Some(target)=target {
                app.release_input(w,h);if let Some(session)=&mut app.session{session.stop();}
                app.pending_launch=None;app.pending_system=Some(target);app.busy=true;
            }
        },
        Action::Power=>{
            if app.page!=Page::Power {app.power_return=app.page;app.power_controls=(app.keyboard.visible,app.gamepad.visible);app.release_input(w,h);app.page=Page::Power;}
        },
        Action::Brightness(change)=>{
            if let Some(value)=app.status.brightness {
                work.send(Work::Brightness((value as i32+change).clamp(5,100) as u32)).map_err(|_|io::Error::other("system worker stopped"))?;
                app.busy=true;
            }else{app.notice("Backlight control unavailable");}
        },
        Action::Volume(direction)=>{
            work.send(Work::Volume(direction)).map_err(|_|io::Error::other("system worker stopped"))?;app.busy=true;
        },
        Action::Theme=>{app.light=!app.light;if let Err(error)=save_preferences(app){app.notice(format!("Theme kept in memory: {error}"));}},
        Action::Rotate=>{
            app.auto_rotate=false;app.orientation_stability.reset();app.rotate_to(app.rotation.opposite(),w,h);
            if let Err(error)=save_preferences(app){app.notice(format!("Orientation kept in memory: {error}"));}
        },
        Action::AutoRotate=>{
            app.auto_rotate=!app.auto_rotate;app.orientation_stability.reset();
            if let Err(error)=save_preferences(app){app.notice(format!("Orientation kept in memory: {error}"));}
        },
        Action::File(index)=>{
            let Page::Files(kind)=app.page else{return Ok(());};
            let Some(entry)=app.files.get(index) else{return Ok(());};
            let path=entry.path.clone();
            if entry.directory{app.file_directory=path;app.files_scroll=0;app.refresh_files();}
            else{
                let app_id=match kind {
                    FileKind::Games=>Some("games"),FileKind::Media=>Some("media"),
                    FileKind::Storage=>match path.extension().and_then(|value|value.to_str()).map(str::to_ascii_lowercase).as_deref(){
                        Some("mp4"|"mkv"|"avi"|"webm"|"mp3"|"flac"|"wav"|"ogg"|"m4a"|"aac")=>Some("media"),
                        Some("nes"|"sfc"|"smc"|"gb"|"gbc"|"gba"|"gen"|"md"|"sms"|"gg"|"pce"|"cue"|"iso"|"chd"|"zip")=>Some("games"),_=>None,
                    },
                };
                if let Some(id)=app_id{app.launch(id,Some(path),width,height);}else{app.notice("Choose a supported media file or game; no application is associated with this file.");}
            }
        },
        Action::Launch(id)=>{
            if app.session.is_some(){
                if app.page!=Page::Application(id){app.close_to(Page::Home,w,h);app.pending_launch=Some(id);}
            }else{app.launch(id,None,width,height);}
        },
        Action::Retry=>{if let Page::Application(id)=app.page{app.launch(id,app.app_path.clone(),width,height);}},
        Action::Keyboard=>{
            let commands=app.pointer.touch(Touch::Cancel,Instant::now());app.send(commands);
            app.keyboard.visible=!app.keyboard.visible;
            if app.keyboard.visible{app.gamepad.visible=false;let commands=app.gamepad.update(&[],w,h);app.send(commands);}
        },
        Action::Key(key)=>{if let Some(command)=app.keyboard.apply(key){app.send(vec![command]);}},
        Action::Pad=>{
            let commands=app.pointer.touch(Touch::Cancel,Instant::now());app.send(commands);
            app.gamepad.visible=!app.gamepad.visible;app.keyboard.visible=false;
            if !app.gamepad.visible{let commands=app.gamepad.update(&[],w,h);app.send(commands);}
        },
    }
    Ok(())
}

fn run_live(options: Options) -> io::Result<()> {
    let display_lock=boot_animation::DisplayLock::open()?;
    let mut app=App::new(false,Rotation::R90);load_preferences(&mut app);
    if let Some(rotation)=options.rotation{app.rotation=rotation;}
    let mut framebuffer=Framebuffer::open(app.rotation)?;
    app.rotation=app.rotation.landscape(framebuffer.layout.width,framebuffer.layout.height);
    framebuffer.rotation=app.rotation;
    let (width,height)=framebuffer.dimensions();
    let mut screen=new_screen(framebuffer.file_clone()?,width,height);
    let mut inputs=input::Input::new(framebuffer.layout.width,framebuffer.layout.height,app.rotation);
    if options.calibrate_touch||!app.calibrated{app.start_calibration(width,height);}
    else{inputs.set_calibration(app.calibration);}
    app.display=format!("{} {}: {}x{}, stride {}, {} bpp",framebuffer.path,framebuffer.id,
        framebuffer.layout.width,framebuffer.layout.height,framebuffer.layout.stride,framebuffer.layout.bytes_per_pixel*8);
    eprintln!("Diamond Alcatel UI: {}",app.display);
    eprintln!("Diamond: landscape {}; shared renderer and supervised ARM applications",app.rotation.degrees());
    eprintln!("Diamond: touch {}; input polling 8 ms; changed/animated frames limited to 33 ms",if app.calibrated{"calibration restored"}else{"first-use setup"});
    let assets=Assets::new();let (status_tx,status_rx)=mpsc::sync_channel(1);
    thread::spawn(move || loop {
        if let Err(mpsc::TrySendError::Disconnected(_))=status_tx.try_send(Status::read()){break;}
        thread::sleep(Duration::from_secs(1));
    });
    let (work,result)=action_worker();let started=Instant::now();let mut previous=started;let mut ready=false;
    let mut frame_clock=FrameClock::new(started);let mut notice_visible=false;
    loop {
        let polled=Instant::now();
        while let Ok(status)=status_rx.try_recv(){
            frame_clock.invalidate();
            if app.auto_rotate&&app.calibration_guide.is_none()&&framebuffer.layout.width<framebuffer.layout.height&&!app.busy
                &&app.gesture.is_none()&&!app.pointer.active()&&inputs.contacts().is_empty() {
                if let Some(rotation)=app.orientation_stability.sample(status.landscape,app.rotation,Instant::now()) {
                    app.rotate_to(rotation,screen.width as i32,screen.height as i32);
                }
            }else{app.orientation_stability.reset();}
            app.status=status;
        }
        while let Ok(result)=result.try_recv(){frame_clock.invalidate();app.busy=false;match result {
            Ok(message)=>app.notice(message),Err(error)=>{eprintln!("Diamond: {error}");app.notice(error);}
        }}
        let before=(app.page,app.session.as_ref().map(|s|(s.ready(),s.closing())));
        app.poll_session(screen.width,screen.height);
        if before!=(app.page,app.session.as_ref().map(|s|(s.ready(),s.closing()))){frame_clock.invalidate();}
        if app.session.is_none(){if let Some(target)=app.pending_system.take(){
            work.send(Work::Target(target)).map_err(|_|io::Error::other("system worker stopped"))?;
        }}
        inputs.set_calibration(if app.calibration_guide.is_some(){Calibration::default()}else{app.calibration});
        for event in inputs.poll(){
            frame_clock.invalidate();
            if app.busy{continue;}
            let was_calibrating=app.page==Page::Calibration;
            if let Event::Touch(touch)=event{if app.app_touch(touch,screen.width as i32,screen.height as i32){continue;}}
            if let Some(action)=app.input(event,screen.width as i32,screen.height as i32){dispatch(&mut app,action,screen.width,screen.height,&work)?;}
            // Events already decoded in this batch use the old transform. Do
            // not replay them into controls after calibration starts/finishes.
            if was_calibrating!=(app.page==Page::Calibration){break;}
        }
        if let Some(action)=app.power_tick(Instant::now()){frame_clock.invalidate();dispatch(&mut app,action,screen.width,screen.height,&work)?;}
        if matches!(app.page,Page::Application(_)) {
            let commands=app.pointer.tick(Instant::now());app.send(commands);
            for contacts in inputs.take_contact_frames(){
                let commands=app.gamepad.update(&contacts,screen.width as i32,screen.height as i32);app.send(commands);
            }
            let commands=app.gamepad.update(&inputs.contacts(),screen.width as i32,screen.height as i32);app.send(commands);
        }
        if app.rotation!=framebuffer.rotation {
            framebuffer.rotation=app.rotation;inputs.set_rotation(app.rotation);app.gesture=None;
            let(width,height)=framebuffer.dimensions();screen=new_screen(framebuffer.file_clone()?,width,height);
            frame_clock.invalidate();
        }
        if app.touch!=inputs.description{app.touch=inputs.description.clone();frame_clock.invalidate();}
        let now=Instant::now();
        let visible=app.busy||now<app.notice_until;
        if visible!=notice_visible{notice_visible=visible;frame_clock.invalidate();}
        let animated=app.animating(now)||matches!(app.page,Page::Application(_))&&app.session.is_some();
        if frame_clock.due(now,animated) {
            let delta=now.duration_since(previous).as_secs_f32().min(0.2);previous=now;
            render(&mut screen,&mut app,&assets,started.elapsed().as_secs_f32(),delta);
            let _display_guard=display_lock.acquire()?;
            framebuffer.present(&screen.pixels)?;
            frame_clock.presented(now);
            if !ready{
                eprintln!("Diamond: first framebuffer commit completed; dashboard UI running");
                fs::write(boot_animation::READY,"fbdev-commit-completed\n")?;ready=true;
            }
        }
        // Input and application lifecycle checks continue while a static page
        // sleeps. A redraw never makes us wait an additional whole frame.
        if let Some(wait)=POLL_INTERVAL.checked_sub(polled.elapsed()){thread::sleep(wait);}
    }
}

pub fn run() -> io::Result<()> {
    let args=std::env::args().skip(1).collect::<Vec<_>>();
    let Some(options)=options(&args)? else {return Ok(());};
    if options.boot_splash {boot_animation::run(options.rotation.unwrap_or(Rotation::R90))}
    else if let Some(path)=options.preview.clone() {preview(options,&path)} else {run_live(options)}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn calibration_is_reachable_without_correct_touch_and_settings_roundtrip_it() {
        let mut app=App::new(true,Rotation::R90);
        assert!(!app.calibrated);
        app.start_calibration(1024,600);
        assert_eq!(app.page,Page::Calibration);
        assert_eq!(app.input(Event::Key(114),1024,600),Some(Action::CancelCalibration));
        let(tx,_rx)=mpsc::channel();dispatch(&mut app,Action::CancelCalibration,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Home);assert!(!app.calibrated);
        app.start_calibration(1024,600);
        for _ in 0..5 {
            let (x,y)=app.calibration_guide.as_ref().unwrap().target();
            app.input(Event::Touch(Touch::Down(x,y)),1024,600);
            app.input(Event::Touch(Touch::Up(x,y)),1024,600);
        }
        assert_eq!(app.page,Page::Home);assert!(app.calibrated);
        let text=preferences_text(&app);assert!(text.len()<512);
        let mut restored=App::new(true,Rotation::R270);apply_preferences(&mut restored,&text);
        assert_eq!(restored.rotation,Rotation::R90);assert!(restored.calibrated);
        let result=restored.calibration.apply(0.25,0.75);
        assert!((result.0-0.25).abs()<0.001&&(result.1-0.75).abs()<0.001);
        assert!(options(&["--calibrate-touch".into()]).unwrap().unwrap().calibrate_touch);
    }
    #[test]
    fn cached_background_has_identical_pixels_and_invalidates_on_theme_or_geometry() {
        let assets=Assets::new();
        for (width,height,light) in [(400,320,false),(400,320,false),(400,320,true),(512,320,true)] {
            let mut actual=new_screen(File::open("/dev/null").unwrap(),width,height);actual.light=light;
            let mut expected=new_screen(File::open("/dev/null").unwrap(),width,height);expected.light=light;
            expected.rounded_gradient(0,0,width as i32,height as i32,0,0x191919,0x050505);
            assets.paint_background(&mut actual);assert_eq!(actual.pixels,expected.pixels);
        }
    }
    #[test]
    fn static_home_stops_animating_after_the_selection_transition() {
        let mut app=App::new(true,Rotation::R90);let now=Instant::now();
        app.animation_until=now;app.carousel=0.;app.focus[0]=1.;
        assert!(!app.animating(now+Duration::from_secs(10)));
        app.selected=1;assert!(app.animating(now+Duration::from_secs(10)));
    }
    struct SysfsFixture(PathBuf);
    impl SysfsFixture {
        fn new() -> Self {
            let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
            let root = std::env::temp_dir().join(format!("diamond-sysfs-{}-{nonce}", std::process::id()));
            fs::create_dir_all(&root).unwrap();
            Self(root)
        }
        fn write(&self, name: &str, data: &[u8]) {
            let path = self.0.join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, data).unwrap();
        }
    }
    impl Drop for SysfsFixture { fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); } }
    #[test]
    fn mainline_backlight_selection_checks_compatible_and_refuses_ambiguity() {
        let fixture = SysfsFixture::new();
        fixture.write("backlight/unrelated/device/of_node/compatible", b"unrelated,light\0");
        fixture.write("backlight/backlight/device/of_node/compatible", b"pwm-backlight\0");
        fixture.write("backlight/backlight/max_brightness", b"255\n");
        fixture.write("backlight/backlight/brightness", b"128\n");
        let selected = backlight_directory(&fixture.0).unwrap();
        assert_eq!(selected, fixture.0.join("backlight/backlight"));
        assert_eq!(brightness_at(&selected).unwrap(), (128,255));
        fixture.write("backlight/second/device/of_node/compatible", b"pwm-backlight\0");
        assert!(backlight_directory(&fixture.0).is_err());
        fixture.write("leds/lcd-backlight/max_brightness", b"255\n");
        assert_eq!(backlight_directory(&fixture.0).unwrap(), fixture.0.join("leds/lcd-backlight"));
    }
    #[test]
    fn usb_status_follows_our_bound_mainline_controller_and_preserves_legacy() {
        let fixture = SysfsFixture::new();
        fixture.write("kernel/config/usb_gadget/diamond-9006w/UDC", b"ci_hdrc.0\n");
        fixture.write("class/udc/ci_hdrc.0/state", b"configured\n");
        assert_eq!(usb_state(&fixture.0).unwrap(), "configured");
        fixture.write("kernel/config/usb_gadget/diamond-9006w/UDC", b"../../outside\n");
        assert!(usb_state(&fixture.0).is_err());
        fixture.write("kernel/config/usb_gadget/diamond-9006w/UDC", b"\n");
        assert_eq!(usb_state(&fixture.0).unwrap(), "USB console unbound");
        fixture.write("class/android_usb/android0/state", b"CONFIGURED\n");
        assert_eq!(usb_state(&fixture.0).unwrap(), "CONFIGURED");
    }
    #[test]
    fn preview_is_explicit_and_dimensions_are_bounded() {
        assert!(options(&["--width".into(),"1024".into()]).is_err());
        assert!(options(&["--render-preview".into(),"view.ppm".into(),"--width".into(),"99999".into()]).is_err());
        let parsed=options(&["--render-preview".into(),"view.ppm".into(),"--preview-page".into(),"settings".into()]).unwrap().unwrap();
        assert_eq!(parsed.preview_page,Page::Settings);
    }
    #[test]
    fn edl_requires_a_new_complete_tap_inside_the_confirmation_control() {
        let mut app=App::new(true,Rotation::R0);
        app.page=Page::Edl;
        app.hit(Rect{x:300,y:500,w:200,h:60},Action::ConfirmEdl);
        assert!(app.input(Event::Touch(Touch::Up(350,520)),1024,600).is_none());
        app.input(Event::Touch(Touch::Down(350,520)),1024,600);
        app.input(Event::Touch(Touch::Cancel),1024,600);
        assert!(app.input(Event::Touch(Touch::Up(350,520)),1024,600).is_none());
        app.input(Event::Touch(Touch::Down(350,520)),1024,600);
        app.input(Event::Touch(Touch::Move(450,520)),1024,600);
        assert!(app.input(Event::Touch(Touch::Up(350,520)),1024,600).is_none());
        app.input(Event::Touch(Touch::Down(350,520)),1024,600);
        assert!(matches!(app.input(Event::Touch(Touch::Up(350,520)),1024,600),Some(Action::ConfirmEdl)));
    }
    #[test]
    fn a_swipe_navigates_without_launching_an_application() {
        let mut app=App::new(true,Rotation::R0);
        app.input(Event::Touch(Touch::Down(400,400)),1024,600);
        assert!(matches!(app.input(Event::Touch(Touch::Up(100,410)),1024,600),Some(Action::Select(1))));
        assert_eq!(app.page,Page::Home);
    }
    #[test]
    fn direct_tile_tap_activates_without_an_open_button_and_drag_return_never_taps() {
        let mut app=App::new(true,Rotation::R90);
        let rect=tile_rect(1024,600,1,0.);app.hit(rect,Action::Activate(1));
        let(x,y)=(rect.x+rect.w/2,rect.y+100);
        app.input(Event::Touch(Touch::Down(x,y)),1024,600);
        assert_eq!(app.input(Event::Touch(Touch::Up(x,y)),1024,600),Some(Action::Activate(1)));
        app.input(Event::Touch(Touch::Down(x,y)),1024,600);
        app.input(Event::Touch(Touch::Move(x-90,y)),1024,600);
        assert!(app.carousel>0.2);
        assert!(matches!(app.input(Event::Touch(Touch::Up(x,y)),1024,600),Some(Action::Select(_))));
    }
    #[test]
    fn titlebar_back_cannot_be_triggered_by_app_area_or_partial_touch() {
        let mut app=App::new(true,Rotation::R90);app.page=Page::Application("browser");
        app.hit(back_rect(),Action::Back);
        app.input(Event::Touch(Touch::Down(40,120)),1024,600);
        assert_eq!(app.input(Event::Touch(Touch::Up(40,40)),1024,600),None);
        app.input(Event::Touch(Touch::Down(40,40)),1024,600);
        assert_eq!(app.input(Event::Touch(Touch::Up(40,40)),1024,600),Some(Action::Back));
        assert!(back_rect().y+back_rect().h<=TITLE_HEIGHT);
        assert!(!band_rect(1024,600).contains(40,40));
    }
    #[test]
    fn power_hold_opens_menu_once_before_hardware_emergency_reset_and_poweroff_is_explicit() {
        let mut app=App::new(true,Rotation::R90);let now=Instant::now();app.power_down=Some(now);
        assert_eq!(app.power_tick(now+Duration::from_millis(1199)),None);
        assert_eq!(app.power_tick(now+Duration::from_millis(1200)),Some(Action::Power));
        assert_eq!(app.power_tick(now+Duration::from_secs(3)),None);
        let(tx,_rx)=mpsc::channel();dispatch(&mut app,Action::PowerOff,1024,600,&tx).unwrap();
        assert!(app.pending_system.is_none());
        dispatch(&mut app,Action::Power,1024,600,&tx).unwrap();
        dispatch(&mut app,Action::PowerOff,1024,600,&tx).unwrap();
        assert_eq!(app.pending_system,Some("poweroff"));assert!(app.busy);
    }
    #[test]
    fn battery_reports_measured_voltage_and_never_invents_capacity() {
        let fixture=SysfsFixture::new();
        fixture.write("pm8916-battery/type",b"Battery\n");fixture.write("pm8916-battery/status",b"Charging\n");
        fixture.write("pm8916-battery/voltage_now",b"3980000\n");fixture.write("pm8916-usb/type",b"USB\n");
        assert_eq!(battery_state(&fixture.0).unwrap(),"Charging --% 3.98V");
        fixture.write("pm8916-battery/capacity",b"63\n");assert_eq!(battery_state(&fixture.0).unwrap(),"Charging 63% 3.98V");
        fixture.write("pm8916-battery/capacity",b"101\n");assert!(battery_state(&fixture.0).unwrap().contains("--%"));
        fixture.write("another/type",b"Battery\n");assert!(battery_state(&fixture.0).is_err());
    }
    #[test]
    fn all_native_pages_keep_controls_inside_landscape_and_back_in_the_titlebar() {
        let assets=Assets::new();let mut screen=new_screen(File::open("/dev/null").unwrap(),1024,600);
        for page in [Page::Home,Page::Settings,Page::Device,Page::Edl,Page::Power,Page::Files(FileKind::Media),Page::Application("browser")] {
            let mut app=App::new(true,Rotation::R90);app.page=page;app.keyboard.visible=matches!(page,Page::Application(_));
            render(&mut screen,&mut app,&assets,0.4,0.);
            assert!(screen.pixels.iter().any(|byte|*byte!=0));
            for hit in &app.hits {
                assert!(hit.rect.x>=0&&hit.rect.y>=0&&hit.rect.x+hit.rect.w<=1024&&hit.rect.y+hit.rect.h<=600,"{page:?}: {:?}",hit.rect);
            }
            if page==Page::Home{assert!(!app.hits.iter().any(|hit|matches!(hit.action,Action::Open|Action::Select(_))));}
            else {assert!(app.hits.iter().any(|hit|hit.action==Action::Back&&hit.rect==back_rect()));}
        }
    }
    #[test]
    fn real_call_indicator_is_a_titlebar_return_to_phone_action() {
        let assets=Assets::new();let mut screen=new_screen(File::open("/dev/null").unwrap(),1024,600);
        let mut app=App::new(true,Rotation::R90);app.status.active_calls=1;
        render(&mut screen,&mut app,&assets,0.,0.);
        let hit=app.hits.iter().find(|hit|hit.action==Action::Launch("phone")).unwrap();
        assert!(hit.rect.y+hit.rect.h<=TITLE_HEIGHT);
        let(tx,_rx)=mpsc::channel();dispatch(&mut app,Action::Launch("phone"),1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Application("phone"));
        // Going Back leaves call ownership with the modem broker.
        dispatch(&mut app,Action::Back,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Home);assert_eq!(app.status.active_calls,1);
    }
    #[test]
    fn unavailable_storage_never_claims_successful_ram_or_persistent_preferences() {
        assert_eq!(storage_description(Some("unavailable"),Some("ram")),"Application data unavailable; RAM preferences");
        assert_eq!(storage_description(Some("emmc"),Some("ram")),"Application data: eMMC; RAM preferences");
        assert_eq!(storage_description(Some("emmc"),Some("emmc")),"Application data: eMMC; eMMC preferences");
    }
}
