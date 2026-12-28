// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Shared touch dashboard. Device capabilities and input adapters live in board.rs.

mod fbdev;
mod input;
mod app_bridge;
#[cfg(target_os = "linux")]
mod zram;
mod app_flow;
mod tasks;
mod touch_controls;
mod orientation;
mod calibration;
mod frame_clock;
mod boot_animation;
mod native_splash;
mod radio_status;
use super::physical_gamepad;
mod native_wifi;
mod device_identity;
mod battery_estimate;
mod touch_policy;
mod volume_control;
mod usb_ui;
mod volumes;
#[cfg(target_os="linux")]
mod sd_library;
#[cfg(target_os="linux")]
mod sd_format;
mod sd_prompt;
use volumes::Category;
mod debug_usb;
mod xbox_touch;
mod screen_lock;
use super::native_panel::{self, Purpose, Reply};
#[cfg(feature = "joinet-j13")]
#[path = "../../joinet-j13/tablet.rs"]
mod joinet;

use super::{archive_extract,archive_ui,phone_notifications};
use super::{fit_text, home_scene, menu_card, text_width, shared_dashboard as view, Icon, Screen};
use fbdev::{Framebuffer, Rotation};
use input::{Event, Touch};
use calibration::{Calibration, Guide};
use frame_clock::{FrameClock, POLL_INTERVAL};
use touch_controls::{Rect, Keyboard, Key, Gamepad, Pointer};
use std::{cell::RefCell, fs::{self, File, OpenOptions}, io::{self, Read, Write},
    path::{Path, PathBuf}, process::{Command, Stdio},
    sync::mpsc, thread, time::{Duration, Instant}};

const UI_REVISION: &str = "r22.3.54-shared-touch";
mod board;
use board::{BOARD, Renderer, Usb, Recovery};
const J13: bool = cfg!(feature = "joinet-j13");
const VIRTUAL: bool = cfg!(feature = "diamond-virtual");
const ACTIONS_USB: bool = matches!(BOARD.usb, Usb::Actions);
const DEFAULT_ROTATION: Rotation = BOARD.rotation;
const TABLET: &str = BOARD.name;
const TOUCH_WAIT: &str = BOARD.touch_hint;
const STATE_DIR: &str = if J13 { "/mnt/private/.diamond-settings" } else { "/run/diamond-userdata/diamond" };
const SETTINGS: &str = BOARD.settings;
pub(super) const OTA_BOARD: Option<&str> = BOARD.ota;
const FILE_ROOT: &str = "/storage/Device";
const LIBRARY_ID: &str = "game-library";

// The tablet supervisor opens loose games from Device with execute permission.
// A package or NeoGeo shortcut uses its own launcher and never enters this path.
fn device_game(path:&Path, root:&Path)->bool {
    use std::os::unix::fs::MetadataExt;
    path.starts_with(root) && fs::symlink_metadata(path).is_ok_and(|m|m.is_file() && m.mode()&0o111!=0)
        && diamond_j36::library::local_game(path).is_ok()
}
const SD_CARD: &str = "/storage/SD";
const SD_READY: &str = "/run/diamond-sd-ready";
const TARGET_HELPER: &str = "/sbin/diamond-target";
const TITLE_HEIGHT: i32 = 78;
const APP_TOP: i32 = 36; // Only the shared status strip is outside the app viewport.
const DEVICE_INFO_ROWS: usize = 13;
const TILE_COUNT: usize = view::HOME_COUNT;
const ICONS: [Icon; TILE_COUNT] = view::HOME_ICONS;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Page { Home, Recent, Application(&'static str), Files(FileKind), Settings, Device, Defaults, RevokeDebug, Edl, Power, Calibration, TouchSettings, Language, Wifi, BrightnessLevel, VolumeLevel, DateTime }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum FileKind { Storage, Media, Games }

#[derive(Clone, Copy, PartialEq, Eq)]
enum PreviewLoop { Carousel, Tile }

struct Options {
    preview: Option<PathBuf>, width: usize, height: usize, rotation: Option<Rotation>,
    preview_loop: Option<PreviewLoop>,
    preview_status: Option<String>,
    preview_page: Page, preview_select: usize, preview_light:bool, preview_phone:bool, preview_controller:bool, preview_notification:Option<String>,
    calibrate_touch:bool,
    preview_archive:bool,
    boot_splash:bool, preview_lock:bool, preview_charge_park:bool,
}

fn invalid(message: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidInput, message) }

fn options(args: &[String]) -> io::Result<Option<Options>> {
    let mut value = Options { preview: None, width: 1024, height: 600, preview_loop: None, preview_status: None,
        rotation: None, preview_page: Page::Home, preview_select: 0,preview_light:false,preview_phone:!J13,preview_controller:false,preview_notification:None,calibrate_touch:false,preview_archive:false,boot_splash:false,preview_lock:false,preview_charge_park:false };
    let mut at = 0;
    let mut preview_arguments=false;
    while at < args.len() {
        let option = args[at].as_str();
        if option == "--help" || option == "-h" {
            if args.len() != 1 { return Err(invalid("--help must be used alone")); }
            let rotations = if J13 { "0|180" } else { "90|270" };
            let recovery = if J13 { "adfu" } else { "edl" };
            let last_tile = TILE_COUNT - 1;
            println!("Diamond dashboard — {TABLET}\n\n\
                dashboard [--rotation {rotations}] [--calibrate-touch]\n\
                dashboard --boot-splash [--rotation {rotations}]\n\
                dashboard --render-preview FILE.ppm [--width 1024 --height 600]\n\
                dashboard --render-carousel-loop FRAMES.ppm [--width 640 --height 360] [--preview-controller on]\n\
                dashboard --render-tile-loop FRAMES.ppm --preview-select 0..{last_tile} [--width 1920 --height 1080]\n\
                          [--boot-splash]\n\
                          [--preview-page home|recents|settings|device|defaults|revoke|{recovery}|power|lock|charge-park|calibration|touch|language|wifi|xbox|archive] [--preview-select 0..{last_tile}]\n\
                          [--preview-theme dark|light] [--preview-phone on|off] [--preview-controller on|off]\n\
                          [--preview-status \"YYYY-MM-DD HH:MM UTC\"] [--preview-notification call|sms|reply|alice]\n\n\
                --preview-status shows a fixed clock, connected radios and a charging battery.\n\
                Normal mode queries fb0 and the touchscreen's evdev axes. Preview renders the same\n\
                Diamond artwork without opening devices, reading sysfs, or running services.\n\
                Loop modes write 16 fps PPM frames for encoding.");
            return Ok(None);
        }
        if option=="--calibrate-touch" {value.calibrate_touch=true;at+=1;continue;}
        if option=="--boot-splash" {value.boot_splash=true;at+=1;continue;}
        at += 1;
        let argument = args.get(at).ok_or_else(|| invalid("missing option value"))?;
        if matches!(option,"--width"|"--height") || option.starts_with("--preview-") { preview_arguments=true; }
        match option {
            "--render-preview" | "--render-carousel-loop" | "--render-tile-loop" => {
                if value.preview.is_some() { return Err(invalid("choose a single preview output")); }
                value.preview = Some(PathBuf::from(argument));
                value.preview_loop = match option {
                    "--render-carousel-loop" => Some(PreviewLoop::Carousel),
                    "--render-tile-loop" => Some(PreviewLoop::Tile),
                    _ => None,
                };
            }
            "--width" => value.width = argument.parse().map_err(|_| invalid("invalid preview width"))?,
            "--height" => value.height = argument.parse().map_err(|_| invalid("invalid preview height"))?,
            "--rotation" => value.rotation = Some(match argument.as_str() {
                "0" if J13||VIRTUAL=>Rotation::R0, "180" if J13||VIRTUAL=>Rotation::R180,
                "90"=>Rotation::R90,"270"=>Rotation::R270,_=>return Err(invalid("Unsupported tablet rotation")),
            }),
            "--preview-select" => value.preview_select = argument.parse().map_err(|_| invalid("invalid preview selection"))?,
            "--preview-theme" => value.preview_light=match argument.as_str(){"dark"=>false,"light"=>true,_=>return Err(invalid("preview theme must be dark or light"))},
            "--preview-notification" => value.preview_notification=Some(argument.clone()),
            "--preview-status" => value.preview_status=Some(argument.clone()),
            "--preview-controller"=>value.preview_controller=match argument.as_str(){"on"=>true,"off"=>false,_=>return Err(invalid("preview controller must be on or off"))},
            "--preview-phone" => value.preview_phone=match argument.as_str(){"on"=>true,"off"=>false,_=>return Err(invalid("preview phone capability must be on or off"))},
            "--preview-page" => {
                value.preview_lock=argument=="lock";
                value.preview_archive=argument=="archive";
                value.preview_charge_park=argument=="charge-park";
                value.preview_page=match argument.as_str() {
                "charge-park" => Page::Home,
                "defaults"=>Page::Defaults, "revoke"=>Page::RevokeDebug,
                "adfu" if J13 => Page::Edl,
                "home"|"lock" => Page::Home, "recents" => Page::Recent, "settings" => Page::Settings,
                "archive" => Page::Files(FileKind::Storage), "device" => Page::Device, "edl" => Page::Edl, "power"=>Page::Power,
                "calibration"=>Page::Calibration,"touch"=>Page::TouchSettings,"language"=>Page::Language,"wifi"=>Page::Wifi,"clock"=>Page::DateTime,"xbox"=>Page::Application("xbox"),
                _ => return Err(invalid("unknown preview page")),
                };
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
        return Err(invalid("preview settings require a render output"));
    }
    if value.preview_loop.is_some() && (value.preview_page != Page::Home || value.preview_lock || value.preview_charge_park || value.boot_splash || value.preview_notification.is_some()) {
        return Err(invalid("loop previews render the unobstructed home page only"));
    }
    if value.preview.is_some()&&value.calibrate_touch{return Err(invalid("--calibrate-touch is for the live dashboard; use --preview-page calibration for a preview"));}
    if value.boot_splash&&value.calibrate_touch{return Err(invalid("--boot-splash cannot be combined with calibration"));}
    Ok(Some(value))
}

pub(super) fn new_screen(file: File, width: usize, height: usize) -> Screen {
    Screen { file, mapped: None, width, height, stride: width * 4,
        pixels: vec![0; width * height * 4], gpu: None, retiring: None, gpu_scanout_unconfirmed:false, gpu_failed: false,
        framebuffer_retry: Instant::now(), dashboard_ready: true, splash_valid: false, presented: false, light: false }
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
    if let Some(path) = BOARD.backlight {
        let actions = class_root.join(path);
        if actions.join("max_brightness").is_file() { return Ok(actions); }
    }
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
    if J13 {
        return bounded_text(sysfs.join("class/udc/aotg_udc.0/state"), 128);
    }
    let controller = bounded_text(sysfs.join("kernel/config/usb_gadget/diamond-9006w/UDC"), 128)?;
    if controller.is_empty() { return Ok("USB console unbound".into()); }
    if controller == "." || controller == ".." || controller.contains('/') || controller.contains('\0') {
        return Err(invalid("invalid gadget controller name"));
    }
    bounded_text(sysfs.join("class/udc").join(controller).join("state"), 128)
}

struct Battery {description:String,capacity:Option<u32>,voltage:Option<u32>,present:Option<bool>,charging:bool,estimated:bool}
impl Battery {
    fn stabilize_meter(&mut self, gauge: &mut touch_policy::BatteryDisplay, usb_online: bool) {
        let shown = gauge.meter.capacity(self.capacity, self.voltage, usb_online && self.charging);
        if let Some(raw) = self.capacity.filter(|v| Some(*v) != shown) {
            let label = shown.map_or_else(|| "--%".to_owned(), |pct| format!("{pct}%"));
            self.description = self.description.replacen(&format!(" {raw}%"), &format!(" {label}"), 1);
            self.capacity = shown;
        }
    }

    fn meter(&self)->String {
        if self.present==Some(false) {return "NO BAT".into();}
        if let Some(value)=self.capacity {return value.to_string();}
        // Keep the same battery symbol as J36. Voltage remains in Device Info;
        // without a calibrated gauge it cannot establish a charge percentage.
        if self.present==Some(true) {"BAT".into()}else{"BAT ?".into()}
    }
}
fn battery_read(class: &Path) -> io::Result<Battery> {
    let mut selected = None;
    for entry in fs::read_dir(class)? {
        let path = entry?.path();
        if bounded_text(path.join("type"),32).ok().as_deref() != Some("Battery") {continue;}
        if selected.is_some() {return Err(invalid("multiple batteries; no gauge selected"));}
        selected=Some(path);
    }
    let path=selected.ok_or_else(||io::Error::new(io::ErrorKind::NotFound,"Battery monitor unavailable"))?;
    let present=match bounded_text(path.join("present"),16).ok().as_deref(){Some("0")=>Some(false),Some("1")=>Some(true),_=>None};
    if present==Some(false) {return Ok(Battery{description:"No battery".into(),capacity:None,voltage:None,present,charging:false,estimated:false});}
    let status=bounded_text(path.join("status"),64).unwrap_or_else(|_|"Status unknown".into());
    let voltage=bounded_text(path.join("voltage_now"),32).ok().and_then(|value|value.parse::<u32>().ok()).filter(|value|(1_000_000..=6_000_000).contains(value));
    let charging=status=="Charging";
    // ATC260x exposes 0% at 0 V until the first sample. A valid voltage
    // makes a reported 0% meaningful, but cannot supply a percentage itself.
    let measured=diamond_j36::battery_gauge::reported_capacity(&path).map(u32::from)
        .filter(|&pct| pct!=0 || voltage.is_some() || path.file_name().and_then(|v|v.to_str())!=Some("atc260x-battery"));
    let estimate=if measured.is_none() && present==Some(true) && path.file_name().and_then(|v|v.to_str())==Some("pm8916-battery") {
        let temp=bounded_text(path.join("temp"),16).ok().and_then(|v|v.parse::<i32>().ok());
        let id=bounded_text(path.join("device/battery_id_ohms"),16).ok().and_then(|v|v.parse::<u32>().ok());
        // Prefer a hardware OCV reading. If absent, show a clearly marked,
        // display-only estimate using the captured cell's voltage/temperature
        // table. Charging/load can bias terminal voltage substantially; it
        // is not measured state of charge and must never control the charger.
        let ocv=bounded_text(path.join("voltage_ocv"),32).ok().and_then(|v|v.parse::<u32>().ok())
            .filter(|v|(3_000_000..=4_300_000).contains(v));
        ocv.or(voltage).zip(temp).zip(id).and_then(|((uv,t),id)|
            battery_estimate::estimate(uv,t,id).map(|percent|(percent,ocv.is_none())))
    }else{None};
    let estimated=estimate.is_some();
    let capacity=measured.or(estimate.map(|(percent,_)|percent));
    let mut result=status;
    if let Some(value)=capacity {
        if let Some((_,loaded))=estimate {
            let source=if loaded&&charging {"charging voltage estimate"}else if loaded {"terminal voltage estimate"}else{"OCV estimate"};
            result.push_str(&format!(" ~{value}% ({source}; not measured charge)"));
        }else{result.push_str(&format!(" {value}%"));}
    }
    else {result.push_str(" --%");if charging&&present==Some(true){result.push_str(" (charge gauge unavailable)");}}
    if let Some(value)=voltage {result.push_str(&format!(" {:.2}V",value as f32/1_000_000.));}
    Ok(Battery{description:result,capacity,voltage,present,charging,estimated})
}
#[cfg(test)]
fn battery_state(class:&Path)->io::Result<String>{battery_read(class).map(|value|value.description)}

fn storage_description(application:Option<&str>,preferences:Option<&str>)->String {
    if VIRTUAL && application==Some("virtio") && preferences==Some("virtio") {
        return "VirtIO data and preferences".into();
    }
    let application=match application {
        Some("emmc")=>"Application data: eMMC",Some("unavailable")=>"Application data unavailable",
        Some("ram")|None=>"Application data: temporary RAM",_=>"Application storage state unknown",
    };
    let preferences=match preferences {
        Some("actd") if J13=>"private internal preferences",
        Some("unavailable") if J13=>"preferences unavailable",
        Some("emmc")=>"eMMC preferences",_=>"RAM preferences",
    };
    format!("{application}; {preferences}")
}

fn audio_state(data:&serde_json::Value) -> Option<(volume_control::Level, &'static str)> {
    if data["available"].as_bool()!=Some(true){return None;}
    if BOARD.software_volume {
        let gain=data["gain"].as_u64().filter(|v|*v<=volume_control::MAX_GAIN as u64)? as u32;
        let output=match data["route"].as_str()? {
            "speaker"=>"SPEAKER / TEST",
            "headphones"=>"HEADPHONES / TEST",
            "automatic"=>"AUTO / TEST",
            _=>return None,
        };
        return Some((volume_control::Level{gain,muted:false},output));
    }
    let levels=data["levels"].as_array()?;
    if levels.len()!=3{return None;}
    let mut gain=0;
    for level in levels {gain=gain.max(level.as_u64().filter(|v|*v<=124)? as u32);}
    Some((volume_control::Level{gain:gain.min(volume_control::MAX_GAIN),muted:data["muted"].as_bool()?},"SYSTEM MANAGED"))
}

fn read_audio() -> Option<(volume_control::Level, &'static str)> {
    let data=serde_json::from_str(&bounded_text("/run/diamond-audio/status.json",4096).ok()?).ok()?;
    audio_state(&data)
}

#[derive(Clone)]
struct Status {
    memory: diamond_j36::ram64::Memory,
    kernel: String, battery: String, usb: String, uptime: String, reduced_background: bool,
    #[cfg(feature = "joinet-j13")]
    hdmi: String,
    brightness: Option<u32>, volume:Option<volume_control::Level>, audio_output:&'static str, backlight: String,
    orientation:String,
    storage:String,
    active_calls:u32,
    battery_meter:String,charging:bool,clock:String,radio:radio_status::Radio,
}

impl Status {
    fn changed_on(&self, page: Page, old: &Self) -> bool {
        page == Page::Device || (page == Page::Settings && self.audio_output != old.audio_output)
            || self.clock != old.clock || self.battery_meter != old.battery_meter || self.charging != old.charging
            || self.radio != old.radio || self.active_calls != old.active_calls
            || self.volume != old.volume || self.usb != old.usb || self.brightness != old.brightness
    }
    fn preview() -> Self {
        Self { memory: Default::default(), reduced_background:false, kernel: "Preview: no kernel probed".into(), battery: "Preview".into(),
            #[cfg(feature = "joinet-j13")]
            hdmi: "Not probed in preview".into(),
            usb: "Not probed in preview".into(), uptime: "Not probed".into(),
            audio_output:if J13 {"UNAVAILABLE"} else {"SYSTEM MANAGED"},
            brightness: None,volume:None, backlight: "Not probed in preview".into(),orientation:"Not probed in preview".into(),storage:"Not probed in preview".into(),active_calls:0,
            battery_meter:"BAT ?".into(),charging:false,clock:"DATE/TIME ?".into(),radio:radio_status::Radio::default() }
    }
    fn demo(clock: String, phone: bool) -> Self {
        let battery = Battery {
            description: "86% charging".into(), capacity: Some(86), voltage: None,
            present: Some(true), charging: true, estimated: false,
        };
        Self {
            clock, battery_meter: battery.meter(), charging: battery.charging, battery: battery.description,
            radio: radio_status::Radio {
                wifi_connected: true, wifi_dbm: Some(-48),
                available: phone, registered: phone, quality: phone.then_some(88),
            },
            ..Self::preview()
        }
    }
    fn read(gauge:&mut touch_policy::BatteryDisplay, discovery:&mut usb_ui::Discovery) -> Self {
        let light = brightness();
        let supplies=if VIRTUAL {"/run/virtual-power"} else {"/sys/class/power_supply"};
        let mut battery=battery_read(Path::new(supplies));
        let online=diamond_j36::battery_gauge::external_power(Path::new(supplies));
        let usb=usb_state(Path::new("/sys")).unwrap_or_else(|_| "Unavailable".into());
        if !matches!(BOARD.usb,Usb::None) {
            discovery.observe(Instant::now(),online,&usb);
        }
        let measured=battery.as_ref().ok().filter(|b|!b.estimated).and_then(|b|b.capacity);
        let reduced_background=gauge.budget.observe(Instant::now(),online,measured);
        if let Some(value)=battery.as_mut().ok().filter(|b| !b.estimated) {
            value.stabilize_meter(gauge,online);
        } else {
            gauge.meter.capacity(None,None,false);
        }
        let estimate=battery.as_ref().ok().filter(|b|b.estimated).and_then(|b|b.capacity);
        let filtered=gauge.sample(estimate);
        if let Ok(value)=&mut battery {
            if let (true,Some(raw),Some(stable))=(value.estimated,value.capacity,filtered) {
                value.capacity=Some(stable);
                value.description=value.description.replace(&format!("~{raw}%"),&format!("~{stable}%"));
            }
        }
        let uptime=attribute("/proc/uptime");
        let radio=radio_status::read(Path::new("/run/diamond-radio-status"),radio_status::uptime_ms(&uptime));
        let audio=read_audio();
        Self {
            memory: diamond_j36::ram64::Memory::read(),
            reduced_background, kernel: attribute("/proc/sys/kernel/osrelease"),
            #[cfg(feature = "joinet-j13")]
            hdmi: joinet::hdmi(Path::new("/sys/class")),
            battery_meter:gauge.meter.charging_summary().unwrap_or_else(||
                battery.as_ref().map(Battery::meter).unwrap_or_else(|_|"BAT ?".into())),
            charging:battery.as_ref().is_ok_and(|value|value.charging),
            battery:battery.map(|value|value.description).unwrap_or_else(|_|"Battery unavailable".into()),
            clock:super::clock::label(),radio,
            usb,
            uptime: uptime.split_whitespace().next().unwrap_or("Unavailable").to_owned(),
            brightness: light.as_ref().ok().map(|(current, maximum)| current * 100 / maximum),
            volume: audio.map(|v|v.0),
            audio_output:audio.map(|v|v.1).unwrap_or(if J13 {"UNAVAILABLE"} else {"SYSTEM MANAGED"}),
            backlight: light.map(|(current, maximum)| format!("{current} / {maximum}"))
                .unwrap_or_else(|e| format!("Unavailable: {e}")),
            orientation:String::new(),
            storage:storage_description(bounded_text("/run/diamond-storage-kind",16).ok().as_deref(),
                bounded_text("/run/diamond-preferences-ready",16).ok().as_deref()),
            active_calls:bounded_text("/run/diamond-call-active",16).ok().and_then(|value|value.parse::<u32>().ok()).filter(|value|*value<=64).unwrap_or(0),
        }
    }
}

struct Background {width:usize,height:usize,stride:usize,light:bool,pixels:Vec<u8>}
struct Assets { models: [home_scene::Model; TILE_COUNT],background:RefCell<Option<Background>> }
impl Assets {
    fn new() -> Self { Self { models: view::HOME_MESHES.map(home_scene::Model::for_home),background:RefCell::new(None) } }
    fn paint_background(&self,screen:&mut Screen) {
        if let Some(gpu)=&mut screen.gpu {
            gpu.begin_touch_frame();
            view::background(screen,0.);
            return;
        }
        let mut cache=self.background.borrow_mut();
        if let Some(background)=cache.as_ref().filter(|b|(b.width,b.height,b.stride,b.light)==(screen.width,screen.height,screen.stride,screen.light)) {
            screen.pixels.copy_from_slice(&background.pixels);return;
        }
        view::background(screen,0.);
        *cache=Some(Background{width:screen.width,height:screen.height,stride:screen.stride,light:screen.light,pixels:screen.pixels.clone()});
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Action { Select(usize), Activate(usize), Open, Back, Home, Settings, Device, Wifi, DateTime, ClockDigit(u8), ClockErase, ClockSave,
    Brightness(i32), SetBrightness(u32), SetVolume(u32), AudioTest, Theme, Rotate, Defaults, RevokeDebug, ConfirmRevoke, Edl, ConfirmEdl, Power, PowerOff, Reboot, LockScreen,
    MediaFilter(Category), File(usize), Extract(usize), Launch(&'static str), Keyboard, Key(Key), Pad, AutoRotate, Volume(&'static str),Calibrate,CancelCalibration,Setting(usize),AdjustSetting(i32),MoveSetting(view::SettingDirection),Navigate(i32),TouchSettings,ToggleHidden,ToggleNotifications,TogglePasscode,Language,ChooseLanguage(usize),Info(&'static str),UsbMode,GamepadProtocol,AppSwitcher,ResumeApp,CloseApp,GestureBack }

#[derive(Clone, Copy)]
struct Hit { rect: Rect, action: Action }
struct Gesture { start:(i32,i32),max:(i32,i32),at:Instant,band:bool,carousel:f32,files_scroll:usize,settings_scroll:i32, page:Page, pressed:Option<Hit> }
#[derive(Clone, Copy)]
enum Edge { Bottom, Left, Top }

#[derive(Clone)]
struct FileEntry { name:String,path:PathBuf,directory:bool }
impl FileEntry {
    fn archive_row(&self, kind:FileKind) -> Option<view::ArchiveRow> {
        if kind!=FileKind::Storage || self.directory || diamond_j36::library::private_path(&self.path)
            || !archive_extract::is_archive(&self.path) {
            return None;
        }
        if self.path.starts_with(FILE_ROOT) {Some(view::ArchiveRow::Extract)}
        else if self.path.starts_with("/storage") {Some(view::ArchiveRow::ReadOnly)}
        else {None}
    }
    fn zipped_game(&self) -> bool {
        self.path.extension().and_then(|ext|ext.to_str()).is_some_and(|ext|ext.eq_ignore_ascii_case("zip"))
    }
}


#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct ParkedApp { id:&'static str, controls:(bool,bool) }

fn band_rect(width:i32,height:i32)->Rect {Rect{x:0,y:82,w:width,h:height-150}}
#[cfg(test)]
fn tile_rect(width:i32,height:i32,index:usize,position:f32)->Rect {
    let(x,y,w,h)=home_scene::bounds(width,height,index,position,TILE_COUNT);Rect{x,y,w,h}
}
fn touch_rect(rect:view::Rect)->Rect {Rect{x:rect.x,y:rect.y,w:rect.w,h:rect.h}}
fn pressed_rect(rect:Rect,active:bool,max_x:i32,max_y:i32)->Rect {
    touch_rect(view::Rect{x:rect.x,y:rect.y,w:rect.w,h:rect.h}.pressed(active,max_x,max_y))
}

// A power action has its own visual lifecycle, independent of ordinary work.
// Wait for the first completed spinner frame when possible, but never make
// a hardware power action depend indefinitely on a display driver.
struct PowerTransition {
    target: &'static str,
    began: Instant,
    submitted_after: Option<u64>,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum PowerHandoff { Wait, RetireRenderer, CancelUnreleasedRenderer, Ready }
impl PowerTransition {
    fn draw(&self,screen:&mut Screen,now:Instant) {
        if let Some(gpu)=&mut screen.gpu {gpu.begin_touch_frame();}
        native_splash::draw_system_spinner(screen,now.saturating_duration_since(self.began).as_secs_f32(),self.label_at(now));
    }
    fn prepare_restore(&self,screen:&mut Screen,framebuffer:&mut Framebuffer,now:Instant)->io::Result<()> {
        // Both page-flipping fbdev and KMS restore the original CPU page
        // on GPU exit. Replace the old desktop before asking them to exit.
        let gpu=screen.gpu.take();
        self.draw(screen,now);
        screen.gpu=gpu;
        framebuffer.prepare_gpu_handoff(&screen.pixels)
    }
    fn may_dispatch(&self,now:Instant,completed:u64)->bool {
        self.submitted_after.is_some_and(|n|completed>n) ||
            now.saturating_duration_since(self.began)>=Duration::from_secs(1)
    }
    fn handoff(&self,now:Instant,completed:u64,gpu:bool,retiring:bool,initializing:bool)->PowerHandoff {
        if gpu||retiring||initializing {
            // A known live DRM worker must not compete with the kernel's
            // atomic shutdown. This deadline cancels before the request;
            // it never bypasses a stuck display handoff.
            if now.saturating_duration_since(self.began)>=Duration::from_secs(20){
                return PowerHandoff::CancelUnreleasedRenderer;
            }
            if gpu&&self.may_dispatch(now,completed){return PowerHandoff::RetireRenderer;}
            return PowerHandoff::Wait;
        }
        if self.may_dispatch(now,completed){PowerHandoff::Ready}else{PowerHandoff::Wait}
    }
    fn label(&self)->&'static str {
        match self.target {"poweroff"=>"SHUTTING DOWN", "reboot"=>"RESTARTING DIAMOND", _=>"RESTARTING"}
    }
    fn label_at(&self,now:Instant)->&'static str {
        if now.saturating_duration_since(self.began)>=Duration::from_secs(30){
            "DEVICE STILL TRANSITIONING"
        }else{self.label()}
    }
}

// The built-in grid has no bridge session. Keep its state with its card so
// opening Storage or Media in the meantime cannot overwrite its selection.
struct LibraryState {
    directory: PathBuf,
    selected: usize,
    files: Vec<FileEntry>,
    neogeo: diamond_j36::neogeo::Library,
}

struct App {
    vault:super::native_panel::Panel,
    usb:usb_ui::UsbUi,
    page: Page,
    clock_digits: String,
    device_identity:device_identity::Client,
    alerts:phone_notifications::Overlay,
    wifi:native_wifi::Panel,
    controller_available:bool, touch_available:bool, physical:physical_gamepad::Broker,
    xbox_touch:xbox_touch::Controls,
    selected: usize,
    carousel: f32,
    spin: home_scene::Spin,
    angles: [f32; TILE_COUNT],
    focus: [f32; TILE_COUNT],
    light: bool,
    phone_capable:bool,show_hidden:bool,setting_selected:usize,settings_scroll:i32,settings_touch_active:bool,touch_setting_selected:usize,setting_focus:[f32;view::SETTINGS_COUNT],info_scroll:usize,power_selected:usize,language_selected:usize,
    rotation: Rotation,
    status: Status,
    display: String,
    touch: String,
    volume: volume_control::Control,
    recovery_second: bool,
    saved_gain: Option<u32>,
    saved_brightness: Option<u32>,
    notice: String,
    notice_until: Instant,
    notice_started: Instant,
    notice_pending: std::collections::VecDeque<String>,
    notice_touch: Option<Rect>,
    gesture: Option<Gesture>,
    edge_gesture: Option<(Edge,(i32,i32))>,
    flow: app_flow::Flow,
    sd_prompt: sd_prompt::Prompt,
    home_slide: f32,
    hits: Vec<Hit>,
    busy: bool,
    preview: bool,
    files: Vec<FileEntry>,
    neogeo: diamond_j36::neogeo::Library,
    volumes: volumes::Volumes,
    media_scan: Option<volumes::Scan>,
    media_catalog: Vec<FileEntry>,
    media_filter: Category,
    file_directory: PathBuf,
    files_scroll:usize,
    archives: archive_ui::ArchiveUi,
    session: Option<app_bridge::Session>,
    debug_run: Option<String>,
    debug_usb: debug_usb::DebugUsb,
    parked_app:Option<ParkedApp>,
    parked_library:Option<LibraryState>,
    last_active:u64,
    recent_from_app:bool,
    cards:Vec<tasks::Card>,
    retiring_apps:Vec<app_bridge::Session>,
    app_return:Page,
    app_path:Option<PathBuf>,
    closing_to:Option<Page>,
    power_return:Page,
    power_controls:(bool,bool),
    pending_system:Option<&'static str>,
    power_transition:Option<PowerTransition>,
    pending_launch:Option<&'static str>,
    keyboard:Keyboard,
    gamepad:Gamepad,
    pointer:Pointer,
    holding_select:bool,
    power_down:Option<Instant>,
    screen_lock:screen_lock::Lock,
    passcode_lock:bool,
    lock_private:bool,
    lock_error:bool,
    auto_rotate:bool,
    orientation_stability:orientation::Stability,
    calibration:Calibration,
    calibrated:bool,
    calibration_guide:Option<Guide>,
    calibration_return:Page,
    animation_until:Instant,
}

impl App {
    fn tiles(&self) -> &'static [usize] { view::home_tiles(self.phone_capable) }
    fn selected_slot(&self) -> usize {
        self.tiles().iter().position(|&id| id == self.selected).unwrap_or(0)
    }
    fn supports(&self, id: &str) -> bool {
        self.phone_capable || !matches!(id, "alice" | "phone")
    }
    fn new(preview: bool, rotation: Rotation) -> Self {
        Self { sd_prompt:Default::default(),recovery_second:false,saved_gain:None, saved_brightness:None, vault:super::native_panel::Panel::default(), usb:usb_ui::UsbUi::new(), page: Page::Home, clock_digits:String::new(), device_identity:device_identity::Client::default(), alerts:phone_notifications::Overlay::new(phone_notifications::Mode::Alert),wifi:native_wifi::Panel::new(preview),controller_available:false,touch_available:preview,physical:physical_gamepad::Broker::default(),xbox_touch:xbox_touch::Controls::new(), selected: 0, carousel: 0., spin:home_scene::Spin::default(), angles: [0.; TILE_COUNT], focus: [0.; TILE_COUNT],
            light: false,phone_capable:true,show_hidden:false,setting_selected:0,settings_scroll:0,settings_touch_active:false,touch_setting_selected:0,setting_focus:[0.;view::SETTINGS_COUNT],info_scroll:0,power_selected:0,language_selected:0, rotation, status: Status::preview(), display: String::new(),
            touch: if preview { "Not probed in preview".into() } else { TOUCH_WAIT.into() },
            volume:volume_control::Control::default(),notice: String::new(), notice_until: Instant::now(),notice_started:Instant::now(),notice_pending:std::collections::VecDeque::new(),notice_touch:None, gesture: None, edge_gesture:None,flow:app_flow::Flow::default(),home_slide:0., hits: Vec::new(),
            busy: false, preview, files: Vec::new(),volumes:Default::default(),media_scan:None,media_catalog:Vec::new(),media_filter:Category::All,neogeo:Default::default(),file_directory:PathBuf::from(FILE_ROOT),files_scroll:0,
            archives:archive_ui::ArchiveUi::default(),session:None,debug_run:None,debug_usb:debug_usb::DebugUsb::default(),parked_app:None,parked_library:None,last_active:0,recent_from_app:false,cards:Vec::new(),retiring_apps:Vec::new(),app_return:Page::Home,app_path:None,closing_to:None,
            power_return:Page::Home,power_controls:(false,false),pending_system:None,power_transition:None,pending_launch:None,keyboard:Keyboard::new(),gamepad:Gamepad::new(),pointer:Pointer::new(),holding_select:false,power_down:None,screen_lock:screen_lock::Lock::default(),passcode_lock:true,lock_private:false,lock_error:false,
            auto_rotate:true,orientation_stability:orientation::Stability::new(),
            calibration:Calibration::default(),calibrated:false,calibration_guide:None,calibration_return:Page::Home,
            animation_until:Instant::now()+Duration::from_millis(600) }
    }
    fn start_calibration(&mut self,width:usize,height:usize) {
        self.calibration_return=if matches!(self.page,Page::Calibration|Page::Application(_)){Page::Home}else{self.page};
        self.release_input(width as i32,height as i32);
        self.calibration_guide=Some(Guide::new(width,height,self.rotation));
        self.page=Page::Calibration;self.notice_until=Instant::now();self.notice_pending.clear();self.notice_touch=None;
        self.orientation_stability.reset();
    }
    fn cancel_calibration(&mut self) {
        self.calibration_guide=None;self.page=self.calibration_return;self.gesture=None;
        self.notice("Touch setup skipped. Open Settings to try again.");
    }
    fn animate(&mut self) {self.animation_until=Instant::now()+Duration::from_millis(450);}
    fn animating(&self,now:Instant)->bool {
        if self.power_transition.is_some(){return true;}
        if self.alerts.animating(now)||self.flow.moving(){return true;}
        if !self.busy&&now<self.notice_until&&(now.saturating_duration_since(self.notice_started)<Duration::from_millis(450)||self.notice_until.saturating_duration_since(now)<Duration::from_millis(350)){return true;}
        match self.page {
            Page::Home=>true,
            Page::Settings=>self.controller_available&&now<self.animation_until&&self.setting_focus.iter().enumerate().any(|(i,&v)|(v-if i==self.setting_selected{1.}else{0.}).abs()>0.01),
            _=>false,
        }
    }
    fn notice(&mut self,text:impl Into<String>) {
        let text=text.into();let now=Instant::now();
        if text.is_empty()||(now<self.notice_until&&self.notice==text)||self.notice_pending.contains(&text){return;}
        if self.notice_pending.len()>=6{self.notice_pending.pop_front();}
        self.notice_pending.push_back(text);self.advance_notice(now);
    }
    fn advance_notice(&mut self,now:Instant)->bool {
        if self.busy||self.archives.visible(now)||now<self.notice_until||self.page==Page::Calibration{return false;}
        if self.notice_touch.is_some(){return false;}
        if let Some(text)=self.notice_pending.pop_front(){self.notice=text;self.notice_started=now;self.notice_until=now+Duration::from_secs(6);return true;}
        false
    }
    fn dismiss_notice(&mut self,now:Instant){self.notice_until=now;self.advance_notice(now);}
    fn notice_rect(&self,width:i32,now:Instant)->Option<Rect>{
        if self.busy||self.archives.visible(now)||now>=self.notice_until||self.page==Page::Calibration{return None;}
        Some(touch_rect(view::system_notice_bounds(width,now.saturating_duration_since(self.notice_started).as_secs_f32())))
    }
    fn hit(&mut self, rect: Rect, action: Action) { self.hits.push(Hit { rect, action }); }
    fn pressed_action(&self)->Option<Action> {
        self.gesture.as_ref().filter(|g|g.page==self.page&&g.max.0<=touch_policy::SLOP&&g.max.1<=touch_policy::SLOP&&g.at.elapsed()<=Duration::from_secs(2))
            .and_then(|g|g.pressed.map(|h|h.action))
    }
    fn cancel_gestures(&mut self){self.gesture=None;self.edge_gesture=None;self.flow.release();self.wifi.cancel_touch();}
    fn activate(&mut self,width:usize,height:usize) {
        match self.selected {
            0=>self.launch("virtua",None,width,height),1=>self.open_files(FileKind::Media),
            2=>self.open_files(FileKind::Storage),
            3=>{self.setting_selected=0;self.settings_scroll=0;self.settings_touch_active=false;self.page=Page::Settings;},4=>self.launch("xbox",None,width,height),5=>self.launch("alice",None,width,height),6=>self.launch("phone",None,width,height),7=>self.launch("android",None,width,height),8=>self.launch("box86",None,width,height),9=>self.launch("camera",None,width,height),
            10=>self.launch("neogeo",None,width,height),11=>self.launch("books",None,width,height),
            12=>self.open_vault(width,height),
            _=>{},
        }
    }
    fn open_vault(&mut self,width:usize,height:usize) {
        #[cfg(feature = "joinet-j13")]
        if !self.preview {
            if attribute("/run/diamond-j13-vault-storage")!="actd" {
                self.notice("Vault needs private internal storage.");
                return;
            }
            if let Some(message)=joinet::apps_message("vault",&joinet::apps_state()) {
                self.notice(message);
                return;
            }
        }
        if self.preview || BOARD.usb==Usb::None || !self.vault.open(width,height) {
            self.notice(if J13 {"Vault could not start. Check the installed apps version."}
                        else {"Vault needs the Diamond apps image."});
        } else if J13 {
            self.usb.open_vault(Instant::now());
        }
    }
    fn show_sd_prompt(&self)->bool {
        self.sd_prompt.visible() && self.session.is_none() && !self.busy && !self.usb.active()
            && !self.debug_usb.active() && !self.vault.active() && !self.alerts.visible()
            && !matches!(self.usb.mode.as_str(),"pc"|"vault"|"hid")
            && matches!(self.page,Page::Home|Page::Files(FileKind::Storage|FileKind::Media))
    }
    fn open_files(&mut self,kind:FileKind) {
        if kind == FileKind::Games && self.select_card(LIBRARY_ID, &None) {
            self.resume_parked();
            return;
        }
        if kind==FileKind::Storage {self.sd_prompt.reopen();}
        self.neogeo.clear();
        if kind==FileKind::Games && !self.preview {
            self.neogeo=diamond_j36::neogeo::library("/sbin/diamond-app");
        }
        self.volumes=volumes::Volumes::read(self.usb.mode=="pc");
        self.page=Page::Files(kind);self.file_directory=PathBuf::from(FILE_ROOT);self.files_scroll=0;self.refresh_files();
    }
    fn filter_media(&mut self,category:Category) {
        self.media_filter=category;
        self.files_scroll=0;
        self.files=self.media_catalog.iter().filter(|item|category==Category::All ||
            volumes::category(&item.path)==Some(category)).cloned().collect();
    }
    fn refresh_files(&mut self) {
        self.media_catalog.clear();
        self.files.clear();
        if self.page==Page::Files(FileKind::Games) && self.file_directory==Path::new(FILE_ROOT) {
            if !self.preview { self.files.extend(debug_usb::installed_games()); }
            self.files.extend(self.neogeo.iter().map(|(path,item)| FileEntry {
                name:item.title.clone(), path:path.clone(), directory:false,
            }));
        }
        self.media_scan=None;
        let root=match self.page {
            Page::Files(FileKind::Storage)=>{
                let Some(root)=self.volumes.root(&self.file_directory) else {
                    self.file_directory=FILE_ROOT.into();
                    self.files=self.volumes.entries();
                    return;
                };
                root
            }
            Page::Files(FileKind::Media)=>{
                self.files_scroll=0;
                if self.volumes.card.is_some(){self.media_scan=Some(volumes::scan(self.volumes.image));}
                return;
            }
            _=>PathBuf::from(FILE_ROOT),
        };
        if !self.file_directory.starts_with(&root)||diamond_j36::library::private_path(&self.file_directory) {self.notice("File location unavailable");return;}
        if root==Path::new(SD_CARD) && self.volumes.image {
            match volumes::exported_entries(&self.file_directory,self.show_hidden) {
                Ok(entries)=>{
                    self.files=entries.into_iter().take(2048).filter(|(path,_)|!diamond_j36::library::private_path(path))
                        .map(|(path,directory)|FileEntry{name:path.file_name().unwrap_or_default().to_string_lossy().chars()
                            .filter(|c|!c.is_control()).take(128).collect(),path,directory}).collect();
                    self.files.sort_by(|a,b|b.directory.cmp(&a.directory).then_with(||a.name.to_lowercase().cmp(&b.name.to_lowercase())));
                }
                Err(_)=>self.notice("DIAMOND is updating. Reopen this folder after the transfer."),
            }
            return;
        }
        let canonical_root=match root.canonicalize(){Ok(path)=>path,Err(error)=>{self.notice(format!("Device files unavailable: {error}"));return;}};
        match fs::read_dir(&self.file_directory) {
            Ok(entries) => {
                for entry in entries.take(2048).filter_map(Result::ok) {
                    let Ok(kind) = entry.file_type() else { continue; };
                    if !kind.is_file()&&!kind.is_dir() {continue;}
                    let Ok(canonical)=entry.path().canonicalize() else {continue;};
                    if !canonical.starts_with(&canonical_root)||diamond_j36::library::private_path(&canonical)||diamond_j36::library::private_path(&entry.path()) {continue;}
                    if self.page==Page::Files(FileKind::Games) && kind.is_file() && !device_game(&canonical,&canonical_root) {continue;}
                    let path=entry.path();
                    let label = entry.file_name().to_string_lossy().chars()
                        .filter(|c| !c.is_control()).take(128).collect::<String>();
                    if !self.show_hidden&&label.starts_with('.'){continue;}
                    self.files.push(FileEntry{name:label,path,directory:kind.is_dir()});
                }
                self.files.sort_by(|a,b|b.directory.cmp(&a.directory).then_with(||a.name.to_lowercase().cmp(&b.name.to_lowercase())));
            }
            Err(e) => self.notice(format!("Device files unavailable: {e}")),
        }
    }
    fn launch(&mut self,id:&'static str,path:Option<PathBuf>,width:usize,height:usize) {
        if !self.supports(id) { return; }
        #[cfg(feature = "joinet-j13")]
        if !self.preview {
            if let Some(message) = joinet::apps_message(id, &joinet::apps_state()) {
                self.notice(message);
                return;
            }
        }
        if self.parked_app.is_some() && self.select_card(id,&path) {
            self.resume_parked();
            return;
        }
        if self.parked_app.is_some() && self.debug_run.is_some() {
            self.flow.overview();self.page=Page::Recent;return;
        }
        if !self.preview && matches!(id,"android"|"box86"|"virtua") {
            if let Some(message)=volumes::sd_message() {self.notice(message);return;}
        }
        let Some(slot)=self.free_slot(id) else {
            self.notice("Swipe a card up in Recent Apps to free a display.");
            return;
        };
        self.save_card();
        if let Some(session)=&self.session {
            // An exit may still be reaping Wine helpers when the user taps
            // a tile. Only the last request may acquire the private display.
            if session.closing() && self.pending_system.is_none() && path.is_none() {
                self.pending_launch=Some(id);
            }else{self.notice("Close the current application first");}
            return;
        }
        let commands=self.physical.commands(false);self.send(commands);
        if !matches!(self.page,Page::Application(_)|Page::Recent) {self.app_return=self.page;}
        self.flow=app_flow::Flow::default();
        self.page=Page::Application(id);self.app_path=path;self.closing_to=None;
        self.keyboard=Keyboard::new();self.gamepad=Gamepad::new();self.gamepad.visible=(id=="games" || (id=="neogeo" && self.app_path.is_some()))&&self.touch_available&&!self.controller_available;
        self.gamepad.xbox=id=="xbox";
        self.xbox_touch=xbox_touch::Controls::new();
        self.pointer=Pointer::new();self.cancel_gestures();
        if self.preview {return;}
        match app_bridge::Session::spawn(id,self.app_path.as_deref(),width,height-APP_TOP as usize,slot) {
            Ok(session)=>self.session=Some(session),
            Err(error)=>{
                eprintln!("Diamond: could not start {id}: {error}");
                self.page=self.app_return;self.app_path=None;self.gamepad=Gamepad::new();self.previous_card(true);
            },
        }
    }
    fn send(&mut self,commands:Vec<String>) {
        if self.parked_app.is_some(){return;}
        if let Some(session)=&mut self.session {
            for command in commands {if let Err(error)=session.send(&command) {session.fail(format!("Application input: {error}"));break;}}
        }
    }
    fn release_selection(&mut self) {
        if std::mem::take(&mut self.holding_select) {self.send(vec!["K 36 0\n".into()]);}
    }
    fn release_input(&mut self,width:i32,height:i32) {
        self.release_selection();
        let commands=self.physical.commands(false);self.send(commands);
        let commands=self.pointer.touch(Touch::Cancel,Instant::now());self.send(commands);
        self.gamepad.visible=false;let commands=self.gamepad.update(&[],width,height);self.send(commands);
        self.cancel_gestures();self.keyboard.visible=false;
    }
    fn freeze_app(&mut self) {
        if let Some(session)=&self.session {
            match session.preview_frame() {
                Ok(frame)=>self.flow.freeze(frame),
                Err(error)=>eprintln!("Diamond: app preview: {error}"),
            }
        }
    }
    fn reset_dashboard(&mut self) {
        if self.page!=Page::Home {self.home_slide=1.;}
        self.selected=self.tiles()[0];
        self.settings_scroll=0;self.info_scroll=0;self.files_scroll=0;
        self.setting_selected=0;self.settings_touch_active=false;
        self.recovery_second=false;
    }
    fn park_current(&mut self,width:i32,height:i32) {
        if self.page==Page::Application("camera") {
            self.close_to(Page::Home,width,height);
            return;
        }
        let id = match self.page {
            Page::Files(FileKind::Games) => {
                self.save_card();
                self.flow = app_flow::Flow::default();
                // Render the same grid without system overlays, even with GPU scanout.
                if let Ok(file) = File::open("/dev/null") {
                    let mut frame = new_screen(file, width as usize, height as usize);
                    frame.light = self.light;
                    view::background(&mut frame, 0.);
                    view::title(&mut frame, page_title(self.page));
                    file_rows(&mut frame, self, FileKind::Games, None);
                    frame.pixels.drain(..APP_TOP as usize * frame.stride);
                    self.flow.freeze(Some(std::sync::Arc::new(frame.pixels)));
                }
                self.parked_library = Some(LibraryState {
                    directory: std::mem::replace(&mut self.file_directory, FILE_ROOT.into()),
                    selected: std::mem::take(&mut self.files_scroll),
                    files: std::mem::take(&mut self.files),
                    neogeo: std::mem::take(&mut self.neogeo),
                });
                self.app_return = Page::Home;
                LIBRARY_ID
            }
            Page::Application(id) => id,
            _ => return,
        };
        if id != LIBRARY_ID && !self.preview && self.session.as_ref().is_none_or(|s|s.closing()) {
            // A failed or already closing application cannot be retained.
            self.close_to(Page::Home,width,height);return;
        }
        let controls=(self.keyboard.visible,self.gamepad.visible);
        if self.flow.showing_app() {self.freeze_app();}
        self.flow.dismiss();
        self.release_input(width,height);
        self.record_foreground();
        self.parked_app=Some(ParkedApp{id,controls});
        self.closing_to=None;self.pending_launch=None;
        self.page=Page::Home;
        // No stop(), drop(), second spawn(), or process signal here.
        self.animate();
    }
    fn resume_parked(&mut self) {
        let Some(parked)=self.parked_app else{return;};
        if let Some(library) = self.parked_library.take() {
            self.parked_app = None;
            self.flow = app_flow::Flow::default();
            self.cancel_gestures();
            self.recent_from_app = false;
            self.page = Page::Files(FileKind::Games);
            self.media_scan = None;
            self.file_directory = library.directory;
            self.files_scroll = library.selected;
            self.files = library.files;
            self.neogeo = library.neogeo;
            self.previous_card(false);
            self.animate();
            return;
        }
        if !self.preview&&self.session.as_ref().is_none_or(|s|s.closing()) {
            self.notice("Application is no longer available.");return;
        }
        if self.page==Page::Wifi{self.wifi.close();}
        self.parked_app=None;self.flow.select();self.cancel_gestures();
        self.page=Page::Application(parked.id);self.recent_from_app=false;
        self.keyboard.visible=parked.controls.0;
        self.gamepad.visible=parked.controls.1&&!self.controller_available;
        self.pointer=Pointer::new();self.animate();
    }
    fn close_to(&mut self,page:Page,width:i32,height:i32) {
        self.pending_launch=None;
        if self.page==Page::Wifi{self.wifi.close();}
        self.release_input(width,height);
        // Dashboard navigation must not implicitly close a retained app.
        if self.parked_app.is_some() {self.page=page;return;}
        if let Some(session)=&mut self.session {
            session.stop();
            self.closing_to=Some(page);
            // The input bridge is already disconnected. A closing session
            // can never supply a first frame for the startup spinner.
            if matches!(self.page,Page::Application(_)){self.page=page;}
        }
        else {self.page=page;}
    }
    fn rotate_to(&mut self,rotation:Rotation,width:i32,height:i32) {
        let controls=(self.keyboard.visible,self.gamepad.visible);
        self.release_input(width,height);self.alerts.cancel_touch();self.notice_touch=None;self.rotation=rotation;
        self.keyboard.visible=controls.0;self.gamepad.visible=controls.1;
    }
    fn poll_session(&mut self,width:usize,height:usize) {
        self.poll_cards(width,height);
        let result=match &mut self.session {Some(session)=>session.poll(),None=>return};
        match result {
            Ok(Some(status))=>{
                let session=self.session.take().unwrap();
                self.holding_select=false;
                let debug=self.debug_run.take().is_some();
                let was_parked=self.parked_app.take().is_some();
                let foreground=matches!(self.page,Page::Application(_)) && !was_parked;
                // Virtua hands gamepad shortcuts and native games back to
                // the original browser without passing any untrusted path.
                if status.code()==Some(42) && self.page==Page::Application("virtua") &&
                    !was_parked && self.closing_to.is_none() && self.pending_system.is_none() {
                    self.keyboard.visible=false;
                    self.pointer=Pointer::new();
                    self.cancel_gestures();
                    self.app_path=None;
                    self.previous_card(false);
                    self.open_files(FileKind::Games);
                    return;
                }
                self.app_path=None;
                if let Some(error)=&session.error {
                    eprintln!("Diamond: application ended: {error}");
                    if !was_parked && self.pending_system.is_none() && self.closing_to.is_none()
                        && error.starts_with("A writable ext4 SD card is required.") {
                        self.notice(volumes::sd_message().unwrap_or("Insert a writable ext4 SD card to use this app."));
                    }
                } else if !status.success() {
                    eprintln!("Diamond: application exited {status}");
                }
                if debug&&status.success()&&session.error.is_none()&&self.closing_to.is_none()&&self.pending_system.is_none() {
                    self.notice("USB Debug application finished.");
                }
                if was_parked {
                    self.flow=app_flow::Flow::default();
                    let resume=self.page==Page::Recent && self.recent_from_app;
                    if self.page==Page::Recent {
                        self.cancel_gestures();
                        self.page=if resume {self.app_return}else{Page::Home};
                    }
                    if self.power_return==Page::Recent {self.power_return=Page::Home;}
                    // A background exit cannot interrupt the active dashboard
                    // page, menu, or gesture. System transitions still wait for
                    // the reaped session via pending_system in the main loop.
                    self.closing_to=None;self.pending_launch=None;
                    self.previous_card(resume);
                    return;
                }
                if self.pending_system.is_none() {
                    let destination=self.closing_to.take().unwrap_or(self.app_return);
                    let destination=if matches!(destination,Page::Application(_)){Page::Home}else{destination};
                    if self.page==Page::Power && matches!(self.power_return,Page::Application(_)) {
                        self.power_return=destination;
                        self.power_controls=(false,false);
                    } else if matches!(self.page,Page::Application(_)){self.page=destination;}
                }
                self.keyboard.visible=false;self.gamepad=Gamepad::new();self.pointer=Pointer::new();self.cancel_gestures();
                self.previous_card(foreground && self.pending_launch.is_none());
                if let Some(id)=self.pending_launch.take(){
                    if self.pending_system.is_none()&&self.page==Page::Home {self.launch(id,None,width,height);}
                }
            },
            Ok(None)=>{},Err(error)=>{if let Some(session)=&mut self.session {session.fail(format!("Application supervisor: {error}"));}},
        }
    }
    fn edge_touch(&mut self,event:Touch,width:i32,height:i32)->Option<Option<Action>> {
        // System navigation owns these contacts before an app, keyboard or
        // list sees them. Never replay a failed edge swipe as a click.
        if self.page==Page::Calibration{return None;}
        match event {
            Touch::Down(x,y) if y>=height-touch_policy::EDGE ||
                (matches!(self.page,Page::Application(_)) && y<APP_TOP && !self.vault.active()) ||
                (x<touch_policy::EDGE && (self.vault.active() || self.page!=Page::Home &&
                    y>=if matches!(self.page,Page::Application(_)){APP_TOP}else{TITLE_HEIGHT})) => {
                let edge=if y>=height-touch_policy::EDGE{Edge::Bottom}
                    else if y<APP_TOP&&!self.vault.active(){Edge::Top}else{Edge::Left};
                self.cancel_gestures();self.edge_gesture=Some((edge,(x,y)));
                let commands=self.pointer.touch(Touch::Cancel,Instant::now()); self.send(commands);
                let commands=self.gamepad.update(&[],width,height); self.send(commands);
                Some(None)
            },
            Touch::Move(x,y) if self.edge_gesture.is_some()=>{
                if let Some((Edge::Bottom,(sx,sy)))=self.edge_gesture {
                    let rise=sy-y;
                    if !self.vault.active() && rise>(sx-x).abs() && rise>touch_policy::SLOP {
                        match self.page {
                            Page::Application(id) if id!="camera"=>{
                                if self.flow.showing_app(){self.freeze_app();}
                                self.flow.drag_app(rise,height);
                            }
                            Page::Recent=>self.flow.drag_card(rise,height),
                            _=>{},
                        }
                    }
                }
                Some(None)
            },
            Touch::Up(x,y) if self.edge_gesture.is_some()=>{
                let (edge,start)=self.edge_gesture.take().unwrap();
                self.flow.release();
                let action=match edge {
                    Edge::Bottom if self.vault.active() && touch_policy::swipe_up(start,(x,y),height)=>Some(Action::GestureBack),
                    Edge::Bottom if touch_policy::swipe_up(start,(x,y),height)=>Some(match self.page {
                        Page::Application(_)|Page::Files(FileKind::Games)=>Action::AppSwitcher,
                        Page::Home if self.parked_app.is_some() && self.selected_slot()==0=>Action::AppSwitcher,
                        _=>Action::Home,
                    }),
                    Edge::Top if touch_policy::swipe_up((x,y),start,height)=>Some(
                        if start.0>width/2 && matches!(self.page,Page::Application("xbox"|"games"|"neogeo")) {
                            Action::Pad
                        }else{Action::Keyboard}),
                    Edge::Left if touch_policy::swipe_right(start,(x,y),width)=>Some(Action::GestureBack),
                    _=>None,
                };Some(action)
            },
            Touch::Cancel if self.edge_gesture.is_some()=>{self.edge_gesture=None;self.flow.release();Some(None)},
            _=>None,
        }
    }
    fn sync_xbox_controls(&mut self,now:Instant,width:i32,height:i32)->bool {
        if !matches!(self.page,Page::Application("xbox")){return false;}
        let ready=self.preview||self.session.as_ref().is_some_and(|s|s.ready()&&!s.closing());
        if !self.preview{self.xbox_touch.poll(now,ready);}
        let blocked=!ready||self.keyboard.visible||self.usb.active()
            ||self.alerts.modal()||self.busy;
        let visible=self.xbox_touch.visible(self.touch_available,self.controller_available,blocked);
        if visible==self.gamepad.visible{return false;}
        self.gamepad.visible=visible;
        let commands=self.pointer.touch(Touch::Cancel,now);self.send(commands);
        let commands=self.gamepad.update(&[],width,height);self.send(commands);
        true
    }
    fn app_touch(&mut self,event:Touch,width:i32,height:i32)->bool {
        if !self.flow.showing_app() && matches!(self.page,Page::Application(_)) {return true;}
        if !matches!(self.page,Page::Application(_))||self.session.as_ref().is_none_or(|session|!session.ready()||session.closing()) {return false;}
        let now=Instant::now();
        if self.pointer.active() {
            let mapped=app_bridge::content_touch(event,width,height,APP_TOP).unwrap_or(Touch::Cancel);
            let commands=self.pointer.touch(mapped,now);self.send(commands);return true;
        }
        if let Touch::Down(x,y)=event {
            if self.gamepad.captures(width,height,x,y) {self.gesture=None;return true;}
            let keyboard_top=self.keyboard.keys(width,height).first().map(|key|key.rect.y-8).unwrap_or(height);
            if y>=APP_TOP&&(!self.keyboard.visible||y<keyboard_top) {
                if let Some(mapped)=app_bridge::content_touch(Touch::Down(x,y),width,height,APP_TOP){
                    let commands=self.pointer.touch(mapped,now);self.send(commands);self.gesture=None;return true;
                }
            }
        }
        false
    }
    fn input(&mut self, event: Event, width: i32,height:i32) -> Option<Action> {
        self.animate();
        if event==Event::SelectReleased {self.release_selection();return None;}
        if matches!(self.page,Page::Application("android"|"box86"|"virtua")) &&
            self.session.as_ref().is_some_and(|s|s.ready()&&!s.closing()) {
            if let Event::Key(code)=event {
                if matches!(code,28|96|0x130|0x13b) {
                    // Keep Xvfb Return down through a hold. A synthetic tap
                    // would activate the tile before its options can open.
                    if !self.holding_select {self.holding_select=true;self.send(vec!["K 36 1\n".into()]);}
                    return None;
                }
                if let Some(key)=match code {103=>Some(65362),105=>Some(65361),106=>Some(65363),108=>Some(65364),_=>None} {
                    self.send(vec![format!("S {key}\n")]);return None;
                }
            }
        }
        if self.page==Page::Application("camera") &&
            self.session.as_ref().is_some_and(|session|session.ready()&&!session.closing()) {
            if let Event::Key(code)=event {
                let key=match code {
                    103=>Some(65362),105=>Some(65361),106=>Some(65363),108=>Some(65364),
                    28|0x130|0x13b=>Some(65293),1|158|0x131|0x13a=>Some(65307),_=>None,
                };
                if let Some(key)=key {self.send(vec![format!("S {key}\n")]);return None;}
            }
        }
        if self.page==Page::Wifi {
            match event{
                Event::Touch(touch)=>return self.wifi.touch(touch,width,height).then_some(Action::Back),
                Event::Key(key) if !matches!(key,114|115|116)=>return self.wifi.key(key).then_some(Action::Back),
                _=>{},
            }
        }
        if self.page==Page::Calibration {
            match event {
                Event::CalibrationTouch(touch)=>{
                    let completed=self.calibration_guide.as_mut().and_then(|guide|guide.touch_raw(touch));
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
                Event::Touch(_)|Event::Key(_)|Event::SelectReleased|Event::Controller(_)=>return None,
            }
        }
        match event {
            Event::CalibrationTouch(_)|Event::SelectReleased|Event::Controller(_)=>None,
            Event::Power(down)=>self.power_event(down,Instant::now()),
            Event::Key(code) => match code {
                103|105|106|108 if matches!(self.page, Page::Settings | Page::TouchSettings) =>
                    view::SettingDirection::from_key(code).map(Action::MoveSetting),
                103|105|106|108 if self.page==Page::Files(FileKind::Games) => {
                    let next=view::GameGrid::new(width,height).navigate(self.files_scroll,self.files.len(),code);
                    Some(Action::Navigate(next as i32-self.files_scroll as i32))
                }
                103=>Some(Action::Navigate(if self.page==Page::Language{-3}else{-1})),
                105=>Some(Action::Navigate(-1)),106=>Some(Action::Navigate(1)),
                108=>Some(Action::Navigate(if self.page==Page::Language{3}else{1})),
                114=>Some(Action::Volume("down")),115=>Some(Action::Volume("up")),
                28|0x130|0x13b => Some(Action::Open),
                1 | 158|0x131|0x13a => Some(Action::Back),116=>Some(Action::Power),
                139|0x13c if matches!(self.page,Page::Application(_)|Page::Files(FileKind::Games))=>Some(Action::AppSwitcher),
                139|0x13c if self.page==Page::Recent || (self.page==Page::Home&&self.parked_app.is_some())=>Some(Action::AppSwitcher),
                139|0x13c => Some(Action::Settings),
                0x133 if self.page==Page::Recent=>Some(Action::CloseApp),
                0x133 if self.page==Page::Settings=>Some(Action::AdjustSetting(-1)),
                0x136=>Some(Action::Navigate(-1)),0x137=>Some(Action::Navigate(1)),
                0x134 if matches!(self.page,Page::Application(_))=>Some(Action::Keyboard),
                0x134 if self.page==Page::Files(FileKind::Storage)
                    && self.files.get(self.files_scroll).is_some_and(|entry|entry.archive_row(FileKind::Storage)==Some(view::ArchiveRow::Extract))
                    =>Some(Action::Extract(self.files_scroll)),
                172 => Some(Action::Home), _ => None,
            },
            Event::Touch(Touch::Cancel) => {self.flow.release();self.gesture=None;self.carousel=self.selected_slot() as f32;None},
            Event::Touch(Touch::Down(x,y)) => {
                self.gesture=Some(Gesture{start:(x,y),max:(0,0),at:Instant::now(),
                    band:self.page==Page::Home&&band_rect(width,height).contains(x,y),carousel:self.carousel,
                    files_scroll:if self.page==Page::Device{self.info_scroll}else{self.files_scroll},
                    settings_scroll:if self.page==Page::Settings && self.controller_available && !self.settings_touch_active {
                        view::touch_settings_offset(view::settings_start(self.setting_selected,height),view::SETTINGS_COUNT,height)
                    } else { self.settings_scroll },
                    page:self.page,pressed:self.hits.iter().rev().find(|hit|hit.rect.contains(x,y)).copied()});None
            },
            Event::Touch(Touch::Move(x,y)) => {
                if let Some(gesture)=&mut self.gesture {
                    let(dx,dy)=(x-gesture.start.0,y-gesture.start.1);
                    gesture.max.0=gesture.max.0.max(dx.abs());gesture.max.1=gesture.max.1.max(dy.abs());
                    if gesture.page!=self.page{return None;}
                    if self.page==Page::Recent && gesture.max.1>touch_policy::SLOP && gesture.max.1>gesture.max.0 {
                        self.flow.drag_card(-dy,height);
                    }
                    if gesture.band&&gesture.max.0>18&&gesture.max.0>gesture.max.1 {
                        self.carousel=(gesture.carousel-dx as f32/(width as f32/3.)).rem_euclid(view::home_tiles(self.phone_capable).len() as f32);
                    }
                    if matches!(self.page,Page::Files(_))&&gesture.start.1>=TITLE_HEIGHT&&gesture.max.1>18&&gesture.max.1>gesture.max.0 {
                        if self.page==Page::Files(FileKind::Games) {
                            let grid=view::GameGrid::new(width,height);
                            let page=grid.start(gesture.files_scroll);
                            self.files_scroll=if dy < -36 && page+grid.capacity()<self.files.len() {
                                page+grid.capacity()
                            } else if dy > 36 && page>0 {
                                page-grid.capacity()
                            } else { gesture.files_scroll };
                        } else {
                            let volumes=self.page==Page::Files(FileKind::Storage)&&self.file_directory==Path::new(FILE_ROOT);
                            let rows=view::file_visible(height,volumes,false);
                            let stride=if volumes {62}else{44};
                            self.files_scroll=(gesture.files_scroll as i32-dy/stride).clamp(0,self.files.len().saturating_sub(rows) as i32) as usize;
                        }
                    }
                    if self.page==Page::Device&&gesture.start.1>=TITLE_HEIGHT&&gesture.max.1>18&&gesture.max.1>gesture.max.0 {
                        self.info_scroll=(gesture.files_scroll as i32-dy/42).clamp(0,DEVICE_INFO_ROWS.saturating_sub(view::info_visible(height)) as i32) as usize;
                    }
                    if self.page==Page::Settings&&gesture.start.1>=TITLE_HEIGHT&&gesture.max.1>18&&gesture.max.1>gesture.max.0 {
                        let (content,viewport)=view::touch_settings_extents(view::SETTINGS_COUNT,height);
                        if content > viewport {
                            self.settings_touch_active = true;
                            self.settings_scroll=touch_policy::scroll_offset(gesture.settings_scroll,dy,content,viewport);
                        }
                    }
                }
                None
            }
            Event::Touch(Touch::Up(x,y)) => {
                self.flow.release();
                let Some(gesture)=self.gesture.take() else{return None;};
                let(dx,dy)=(x-gesture.start.0,y-gesture.start.1);
                let(max_x,max_y)=(gesture.max.0.max(dx.abs()),gesture.max.1.max(dy.abs()));
                if gesture.page!=self.page{return None;}
                if self.page==Page::Power {
                    let panel=touch_rect(view::power_layout(width,height).panel);
                    let outside=!panel.contains(gesture.start.0,gesture.start.1)&&!panel.contains(x,y);
                    if touch_policy::swipe_right(gesture.start,(x,y),width) ||
                        outside && max_x.max(max_y)<=touch_policy::SLOP && gesture.at.elapsed()<=Duration::from_secs(2) {
                        return Some(Action::Back);
                    }
                }
                if gesture.band&&max_x>18&&max_x>max_y {
                    self.carousel=(gesture.carousel-dx as f32/(width as f32/3.)).rem_euclid(view::home_tiles(self.phone_capable).len() as f32);
                    let tiles=self.tiles();
                    let mut selected=self.carousel.round() as usize%tiles.len();
                    if selected==self.selected_slot()&&dx.abs()>width/10 {selected=(selected+if dx<0{1}else{tiles.len()-1})%tiles.len();}
                    return Some(Action::Select(tiles[selected]));
                }
                if self.page==Page::Recent && !self.cards.is_empty() && dx.abs()>width/10 && dx.abs()>max_y*2 {
                    return Some(Action::Navigate(-dx.signum()));
                }
                if self.page==Page::Recent&&gesture.at.elapsed()<=Duration::from_secs(2)
                    &&touch_policy::swipe_up(gesture.start,(x,y),height)
                    &&max_x*2<dy.abs() {
                    return Some(if gesture.pressed.is_some_and(|hit|hit.action==Action::ResumeApp){
                        Action::CloseApp
                    }else{Action::Home});
                }
                if max_x>touch_policy::SLOP||max_y>touch_policy::SLOP||gesture.at.elapsed()>Duration::from_secs(2){return None;}
                if self.page==Page::Recent&&gesture.pressed.is_none(){return Some(Action::Home);}
                let pressed=gesture.pressed?;
                self.hits.iter().rev().find(|hit|hit.action==pressed.action&&hit.rect.contains(gesture.start.0,gesture.start.1)&&hit.rect.contains(x,y)).map(|hit|hit.action)
            }
        }
    }
    // Outer Some consumes the event. Inner None means the hold or gesture
    // is still in progress, or that Power masked an unrelated shortcut.
    fn system_input(&mut self,event:Event,w:i32,h:i32,ready:bool)->Option<Option<Action>> {
        match event {
            Event::Power(down)=>Some(self.power_event(down,Instant::now())),
            Event::Key(116)=>Some(Some(Action::Power)),
            Event::Key(key @ (114|115)) if self.page!=Page::Calibration=>
                Some(Some(Action::Volume(if key==115 {"up"} else {"down"}))),
            _ if self.page==Page::Power=>{
                if !ready || self.busy {return Some(None);}
                Some(self.input(event,w,h).filter(|a|matches!(a,Action::Back|Action::Navigate(_)|
                    Action::Open|Action::PowerOff|Action::Reboot|Action::LockScreen)))
            }
            _=>None,
        }
    }
    fn power_event(&mut self, pressed:bool, now:Instant)->Option<Action> {
        if pressed {
            self.power_down.get_or_insert(now);
            return None;
        }
        let started=self.power_down.take()?;
        if self.page==Page::Power {return None;}
        Some(if now.saturating_duration_since(started)>=Duration::from_millis(1200) {
            Action::Power
        } else {Action::LockScreen})
    }

    fn lock_screen(&mut self,w:i32,h:i32) {
        if self.busy||self.power_transition.is_some()||self.page==Page::Calibration
            ||self.screen_lock.captures_input(){return;}
        let controls=if self.page==Page::Power {
            self.page=self.power_return;
            self.power_controls
        } else {(self.keyboard.visible,self.gamepad.visible)};
        self.release_input(w,h);
        self.notice_touch=None;
        self.keyboard.visible=controls.0;
        self.gamepad.visible=controls.1;
        if self.usb.active(){self.usb.contacts(&[],w,h);}
        self.power_down=None;
        self.vault.cancel_check();
        self.lock_error=false;
        self.lock_private=self.passcode_lock && native_panel::enrolled();
        self.screen_lock.lock(Instant::now());
    }

    fn set_passcode_lock(&mut self, enabled:bool) {
        self.passcode_lock=enabled;
        if !self.preview {
            if let Err(error)=save_preferences(self) {
                self.notice(format!("Passcode Lock kept in memory: {error}"));
            }
        }
    }

    fn power_tick(&mut self,now:Instant)->Option<Action> {
        if self.power_down.is_some_and(|pressed|now.duration_since(pressed)>=Duration::from_millis(1200)) {
            self.power_down=None;Some(Action::Power)
        }else{None}
    }
}

fn preferences_ready() -> bool {
    !J13 || bounded_text("/run/diamond-preferences-ready",16).is_ok_and(|v|v=="actd")
}

fn write_preferences(path:&Path,text:&str)->io::Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    let temp=path.with_extension("settings.new");
    // A previous shutdown may have interrupted the rename. Never truncate
    // an existing link, even in a directory reserved for the dashboard.
    match fs::remove_file(&temp) {
        Ok(())=>{}, Err(e) if e.kind()==io::ErrorKind::NotFound=>{}, Err(e)=>return Err(e),
    }
    let mut file=OpenOptions::new().write(true).create_new(true).mode(0o600).open(&temp)?;
    file.write_all(text.as_bytes())?;
    drop(file);
    fs::rename(&temp,path)
}

fn save_preferences(app: &App) -> io::Result<()> {
    // The boot helper creates and checks the J13 directory on internal actd.
    if !preferences_ready(){return Err(io::Error::other("internal settings unavailable"));}
    if !J13 {fs::create_dir_all(STATE_DIR)?;}
    write_preferences(Path::new(SETTINGS),&preferences_text(app))
}

fn load_preferences(app: &mut App) {
    if !preferences_ready(){return;}
    if J13 {
        use std::os::unix::fs::MetadataExt;
        let Ok(info)=fs::symlink_metadata(SETTINGS) else{return;};
        if !info.is_file()||info.uid()!=0||info.nlink()!=1||info.mode()&0o077!=0{return;}
    }
    let Ok(text) = bounded_text(SETTINGS, 512) else { return; };
    if text.lines().filter_map(|line|line.strip_prefix("touch_calibration=")).any(|value|Calibration::parse(value).is_none()){eprintln!("Diamond: earlier touch calibration ignored after the stock GT967 mounting correction; repeat the five crosses once");}
    apply_preferences(app,&text);
}

fn preferences_text(app:&App)->String {
    let mut text=format!("theme={}\nrotation={}\nauto_rotate={}\nshow_hidden={}\nlanguage={}\n",if app.light{"light"}else{"dark"},app.rotation.degrees(),if app.auto_rotate{"on"}else{"off"},app.show_hidden,super::localization::current());
    text.push_str(&format!("passcode_lock={}\n",app.passcode_lock as u8));
    text.push_str(&format!("notifications={}\ngamepad_protocol={}\n",app.alerts.mode().value(),app.usb.protocol.wire()));
    if app.calibrated{text.push_str(&format!("touch_calibration={}\n",app.calibration.encode()));}
    if let Some(gain)=app.saved_gain {text.push_str(&format!("volume={gain}\n"));}
    if let Some(level)=app.saved_brightness {text.push_str(&format!("brightness={level}\n"));}
    text
}

fn apply_preferences(app:&mut App,text:&str) {
    for line in text.lines() {
        if let Some(value)=line.strip_prefix("volume=") {
            app.saved_gain=value.parse().ok().filter(|&n|n<=volume_control::MAX_GAIN);
        }
        if let Some(value)=line.strip_prefix("brightness=") {
            app.saved_brightness=value.parse().ok().filter(|n|(5..=100).contains(n));
        }
        if let Some(value)=line.strip_prefix("gamepad_protocol="){if !ACTIONS_USB {app.usb.protocol=view::GamepadProtocol::parse(value);}}
        if let Some(value)=line.strip_prefix("passcode_lock="){app.passcode_lock=value!="0";}
        if let Some(mode)=line.strip_prefix("notifications=").and_then(phone_notifications::Mode::parse){app.alerts=phone_notifications::Overlay::new(mode);}
        if line == "theme=light" { app.light = true; }
        if line == "show_hidden=true"{app.show_hidden=true;}
        if let Some(language)=line.strip_prefix("language=").and_then(|v|v.parse::<usize>().ok()).filter(|v|*v<super::localization::NAMES.len()){super::localization::set(language);}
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
    let visual=pressed_rect(rect,app.pressed_action()==Some(action),5,3);
    screen.rounded(visual.x,visual.y,visual.w,visual.h,12,fill);
    let scale = if text_width(label, 2) <= rect.w - 18 { 2 } else { 1 };
    let text = fit_text(label, scale, rect.w - 16);
    screen.text_case(rect.x + (rect.w-text_width(text,scale))/2, rect.y+(rect.h-7*scale)/2,
        text, scale, 0xffffff);
    app.hit(rect, action);
}

fn card(screen: &mut Screen, app: &mut App, rect: Rect, kind: Icon, label: &str, value: &str, action: Action) {
    let visual=pressed_rect(rect,app.pressed_action()==Some(action),3,3);
    menu_card(screen,visual.x,visual.y,visual.w,visual.h,0.,kind,label,value);
    app.hit(rect, action);
}

fn page_title(page:Page)->&'static str {
    match page {
        Page::Home=>"HOME",Page::Recent=>"RECENT APPS",Page::Settings=>"SETTINGS",Page::Device=>"DEVICE INFO",Page::BrightnessLevel=>"BRIGHTNESS",Page::VolumeLevel=>"VOLUME",Page::DateTime=>"DATE / TIME",
        Page::Defaults | Page::RevokeDebug => "RESTORE / RECOVERY",
        Page::Edl=>if BOARD.recovery==Recovery::AdfuInfo {"Actions ADFU"} else {"Qualcomm EDL"},Page::Power=>"Power",Page::Calibration=>"TOUCH SETUP",Page::TouchSettings=>"TOUCH",Page::Language=>"SETTINGS",Page::Wifi=>"WI-FI",
        Page::Files(FileKind::Games)=>"GAME LIBRARY",Page::Files(FileKind::Media)=>"MEDIA LIBRARY",Page::Files(FileKind::Storage)=>"STORAGE",
        Page::Application(id)=>match id {"xbox"=>"Xbox","media"=>"Media","games"=>"Games","virtua"=>"Virtua","phone"=>"Phone","network"=>"Wi-Fi","alice"=>"Alice","android"=>"Android","box86"=>"Windows","camera"=>"Camera","neogeo"=>"NeoGeo","books"=>"Books","usb-debug"=>"USB Debug",_=>"Application"},
    }
}

fn footer(screen:&mut Screen,app:&mut App,hints:&[(&str,&str)],actions:&[Option<Action>]) {
    // Controller hints remain for actual controllers, never as touch buttons.
    if !app.controller_available{return;}
    let areas=view::hints_for(screen,24,screen.height as i32-45,screen.width as i32-48,hints,true);
    for(area,action)in areas.into_iter().zip(actions){if let Some(action)=action {app.hit(touch_rect(area),*action);}}
}

fn setting_rows(app:&App)->[(Icon,&'static str,String);view::SETTINGS_COUNT] {
    use view::Setting as S;
    view::settings_rows(|setting| match setting {
        S::Volume => view::settings_percent(app.volume.displayed(app.status.volume,Instant::now()).map(|v|v.percent())),
        S::HiddenItems => if app.show_hidden {"ON"}else{"OFF"}.into(),
        S::AudioOutput => app.status.audio_output.into(),
        S::Brightness => view::settings_percent(app.status.brightness),
        S::Input => "TOUCH / CALIBRATION".into(),
        S::Usb => if ACTIONS_USB && (!app.usb.available || app.usb.token.is_empty()) {"USB SERVICE UNAVAILABLE".into()}
            else if app.usb.available {view::usb_label(&app.usb.mode).into()}else{"CONNECT USB".into()},
        S::GamepadProtocol if ACTIONS_USB && !app.usb.pad_available => "UNAVAILABLE".into(),
        S::GamepadProtocol => app.usb.protocol.label().into(),
        S::Wifi => if app.status.radio.wifi_connected{"CONNECTED"}else{"OFFLINE"}.into(),
        S::DateTime => "SET UTC".into(),
        S::DeviceInfo => "SYSTEM / SENSORS".into(),
        S::Language => super::localization::NAMES[super::localization::current()].into(),
        S::WarmBoot => "UNAVAILABLE".into(),
        S::Theme => if app.light{"LIGHT"}else{"DARK"}.into(),
        S::Power => "POWER OPTIONS".into(),
        S::Recovery => match BOARD.recovery { Recovery::Unavailable=>"UNAVAILABLE", Recovery::AdfuInfo=>"ADFU / USB DEBUG", Recovery::Edl=>"EDL / USB DEBUG" }.into(),
        S::PasscodeLock => if app.passcode_lock {"YES"}else{"NO"}.into(),
        S::Notifications => app.alerts.mode().title().into(),
    })
}

fn setting_action(setting:view::Setting,change:i32)->Option<Action> {
    use view::Setting as S;
    if change < 0 && !setting.adjustable() { return None; }
    Some(match setting {
        S::Volume=>Action::Volume(if change<0{"down"}else{"up"}),
        S::HiddenItems=>Action::ToggleHidden,
        S::AudioOutput if BOARD.software_volume=>Action::AudioTest,
        S::AudioOutput=>Action::Info("Audio output is selected by the system audio route."),
        S::Brightness=>Action::Brightness(if change<0{-5}else{5}),
        S::Input=>Action::TouchSettings,
        S::Usb=>Action::UsbMode,
        S::GamepadProtocol if ACTIONS_USB=>Action::Info("Use USB mode to start the HID gamepad when available."),
        S::GamepadProtocol=>Action::GamepadProtocol,
        S::Wifi=>Action::Wifi,
        S::DateTime=>Action::DateTime,
        S::DeviceInfo=>Action::Device,
        S::Language=>Action::Language,
        S::WarmBoot=>Action::Info("Warm boot is unavailable on this device."),
        S::Theme=>Action::Theme,
        S::Power=>Action::Power,
        S::Recovery if BOARD.recovery==Recovery::Unavailable=>Action::Info("Recovery is unavailable on this target."),
        S::Recovery=>Action::Defaults,
        S::PasscodeLock=>Action::TogglePasscode,
        S::Notifications=>Action::ToggleNotifications,
    })
}

const TOUCH_SETTING_ACTIONS: [Action; 3] = [Action::Calibrate, Action::Rotate, Action::AutoRotate];

fn render(screen: &mut Screen, app: &mut App, assets: &Assets, phase: f32, delta: f32) {
    let vault=app.vault.active() && app.session.is_none() && app.page!=Page::Calibration;
    render_frame(screen,app,assets,phase,delta,vault,None);
}

fn render_frame(screen:&mut Screen,app:&mut App,assets:&Assets,phase:f32,delta:f32,
                vault:bool,update:Option<&super::updates::Updates>) {
    app.hits.clear();screen.light=app.light;
    if let Some(transition)=&app.power_transition {
        transition.draw(screen,Instant::now());
        return; // no navigation, banners, notifications, or volume overlays
    }
    if app.screen_lock.view()!=screen_lock::View::Awake {
        if let Some(gpu)=&mut screen.gpu {gpu.begin_touch_frame();}
        screen.light=false;
        if app.screen_lock.view()==screen_lock::View::Dark {
            screen.rect(0,0,screen.width as i32,screen.height as i32,0);
        } else if app.vault.checking() {
            app.vault.draw_with_usb_status(screen,None);
        } else {
            let battery=view::battery_percent(&app.status.battery_meter).map(|level|format!("{level}%"));
            app.alerts.draw_locked(screen,&app.status.clock,battery.as_deref().unwrap_or(&app.status.battery_meter),
                app.touch_available,app.lock_private,update.and_then(|u|u.lock_preview()),app.lock_error);
        }
        return; // lock owns the entire framebuffer, including banners and app overlays
    }
    // Native panels own their background, but all awake frames finish
    // with the same system overlays, including frames with a GPU app texture.
    if vault {
        screen.light=false;
        if let Some(gpu)=&mut screen.gpu {gpu.begin_touch_frame();}
        app.vault.draw_with_usb_status(screen,app.usb.vault_status());
    } else {
        render_page(screen,app,assets,phase,delta);
        if app.page==Page::Calibration {return;}
    }
    let (w,h)=(screen.width as i32,screen.height as i32);
    if app.page==Page::Power {
        app.hits.clear();
        view::power_for_pressed(screen,if app.controller_available{app.power_selected}else{usize::MAX},app.controller_available,
            match app.pressed_action(){Some(Action::PowerOff)=>Some(0),Some(Action::Reboot)=>Some(1),Some(Action::LockScreen)=>Some(2),_=>None});
        let layout=view::power_layout(w,h);
        for(rect,action)in layout.rows.into_iter().zip([Action::PowerOff,Action::Reboot,Action::LockScreen]){app.hit(touch_rect(rect),action);}
    }
    let now=Instant::now();
    if app.volume.visible(now) {
        let x=w-212;
        // Keep independent system notices readable on small displays.
        let notice=!vault && app.page!=Page::Power && !app.busy && (app.archives.visible(now)||now<app.notice_until);
        let y=if notice && x<(w+420)/2 {90}else{12};
        screen.rounded(x,y,200,60,14,0x111e34);
        let level=app.volume.displayed(app.status.volume,now);
        let label=match level {Some(v) if v.percent()==0=>"SILENT",Some(_)=>"VOLUME",None=>"UNAVAILABLE"};
        screen.text(x+12,y+8,label,2,0xf6f5ff);
        screen.rounded(x+12,y+36,176,12,6,0x39334e);
        if let Some(level)=level {let fill=176*level.percent() as i32/100;
            if fill>0{screen.rounded(x+12,y+36,fill,12,6,0x8d79ff);}}
    }
    if app.page!=Page::Power && !app.vault.checking() {
        if let Some(update)=update {update.draw(screen);}
        app.alerts.draw(screen);
    }
}

fn file_rows(screen:&mut Screen, app:&App, kind:FileKind, pressed:Option<Action>)->Vec<(usize,view::Rect)> {
    let (w,h)=(screen.width as i32,screen.height as i32);
    let location=app.file_directory.strip_prefix(FILE_ROOT).unwrap_or(Path::new(""));
    let volume_root=kind==FileKind::Storage&&app.file_directory==Path::new(FILE_ROOT);
    let label=if volume_root {String::new()}
        else if kind==FileKind::Media {
            if w>=660 {format!("DIAMOND   /   {} items",app.files.len())}else{String::new()}
        }
        else if let Ok(path)=app.file_directory.strip_prefix(SD_CARD){format!("DIAMOND / {}",path.display())}
        else if kind==FileKind::Storage {app.file_directory.strip_prefix("/storage").unwrap_or(&app.file_directory).display().to_string()}
        else if location.as_os_str().is_empty(){"Game library".into()}else{format!("Games / {}",location.display())};
    let empty=match kind {
        FileKind::Storage|FileKind::Media if app.sd_prompt.pending()=>"SD CARD NEEDS EXT4 SETUP IN STORAGE",
        FileKind::Storage|FileKind::Media if app.volumes.unavailable.is_some()=>app.volumes.unavailable.unwrap(),
        FileKind::Media if app.media_scan.is_some()=>"SCANNING DIAMOND",
        FileKind::Media if app.volumes.card.is_none()=>"INSERT SD CARD TO VIEW MEDIA",
        FileKind::Media if app.media_filter==Category::Music=>"NO MUSIC ON DIAMOND",
        FileKind::Media if app.media_filter==Category::Videos=>"NO VIDEOS ON DIAMOND",
        FileKind::Media=>"NO MUSIC OR VIDEOS ON DIAMOND",
        FileKind::Storage if volume_root && app.usb.mode=="pc"=>"DIAMOND IS CONNECTED TO PC",
        FileKind::Storage if volume_root=>"INSERT AN SD CARD OR USB DRIVE",
        FileKind::Storage=>"EMPTY FOLDER",
        _=>"NO GAMES",
    };
    let (offset,limit)=if kind==FileKind::Games {
        let grid=view::GameGrid::new(w,h);
        (grid.start(app.files_scroll),grid.capacity())
    } else { (0,app.files.len()) };
    let entries:Vec<_>=app.files.iter().skip(offset).take(limit).map(|entry|view::FileEntry{
        name:&entry.name,directory:entry.directory,origin:if entry.path==Path::new(SD_CARD){"Removable storage"}else{"USB storage"},archive:entry.archive_row(kind),
        cover:app.neogeo.get(&entry.path).map(|item|item.cover.as_slice()),
        installed:kind==FileKind::Games && debug_usb::installed_id(&entry.path).is_some(),
    }).collect();
    view::files_pressed(screen,view::Files{
        kind:match kind{FileKind::Games=>view::FileKind::Games{offset,total:app.files.len()},FileKind::Media=>view::FileKind::Media,FileKind::Storage=>view::FileKind::Storage},
        location:&label,volume_root,pc_mode:app.usb.mode=="pc",entries:&entries,start:app.files_scroll-offset,selected:if app.controller_available{app.files_scroll}else{usize::MAX},
        empty_message:app.files.is_empty().then_some(empty),usb_status:"",
    },match pressed{Some(Action::File(i)|Action::Extract(i))=>Some(i),_=>None})
}

fn render_page(screen:&mut Screen,app:&mut App,assets:&Assets,phase:f32,delta:f32) {
    let (w,h)=(screen.width as i32,screen.height as i32);
    if let Some(gpu)=&mut screen.gpu {
        gpu.begin_touch_frame();
        // Keep the decorative gradient still while PowerVR reuses the
        // parts of Home outside the rotating mesh.
        let still = matches!(BOARD.renderer, Renderer::PowerVr)
            && matches!(app.page, Page::Home | Page::Application(_));
        view::background(screen, if still { 0. } else { phase });
    }else{assets.paint_background(screen);}
    let page=if app.page==Page::Power {app.power_return}else{app.page};
    app.flow.advance(delta,app.parked_app.is_some());
    app.home_slide*=(-18.*delta.min(0.04)).exp();
    if app.home_slide<0.002 {app.home_slide=0.;}
    let easing=(delta*10.).clamp(0.,1.);
    if !app.gesture.as_ref().is_some_and(|gesture|gesture.band&&gesture.max.0>18) {
        let slot=app.selected_slot();
        let count=app.tiles().len();
        let offset=home_scene::offset(slot,app.carousel,count);
        app.carousel=if offset.abs()<0.002 {slot as f32}else{(app.carousel+offset*easing).rem_euclid(count as f32)};
    }
    app.spin.advance(&mut app.angles, (page==Page::Home).then_some(app.selected), delta, easing);
    for n in 0..TILE_COUNT {
        let target=if page==Page::Home&&app.selected==n {1.}else{0.};
        app.focus[n]+=(target-app.focus[n])*easing;
        if (app.focus[n]-target).abs()<0.002 {app.focus[n]=target;}
    }
    for(i,focus)in app.setting_focus.iter_mut().enumerate(){*focus+=((i==app.setting_selected) as u8 as f32-*focus)*easing;}
    // Press state is independent of controller focus or the selected row.
    // An overlay owns its own hits and must not press the hidden page.
    let pressed=if app.page==Page::Power{None}else{app.pressed_action()};
    match page {
        Page::Home=>{
            let storage=if app.usb.mode!="standard" {view::usb_label(&app.usb.mode)}
                else if !app.preview&&app.status.usb.eq_ignore_ascii_case("configured"){ "STANDARD MODE / CONNECTED" }else{"STANDARD MODE"};
            let areas=view::home_pressed(screen,view::Home{tiles:app.tiles(),models:&assets.models,carousel:app.carousel,angles:&app.angles,
                focus:&app.focus,phase,slide:(app.home_slide*h as f32*0.23) as i32,storage},match pressed{Some(Action::Activate(i))=>Some(i),_=>None});
            for(index,rect)in areas {
                app.hit(touch_rect(rect),Action::Activate(index));
            }
            if app.controller_available {
                footer(screen,app,&[("PAD","SELECT"),("A","OPEN")],&[Some(Action::Navigate(1)),Some(Action::Open)]);
            }
            if app.flow.returning() {
                app.hits.clear();
                app.flow.draw(screen);
            }
        },
        Page::Recent=>{
            if app.parked_app.is_some() {
                let card=app.flow.draw(screen);
                app.hit(card,Action::ResumeApp);
                if !app.cards.is_empty() {
                    for x in [w/25,w-w/25-6] {
                        screen.rounded(x,h/2-16,6,32,3,0x97b9ff);
                    }
                }
            }
        },
        Page::Settings=>{
            let areas=if app.controller_available && !app.settings_touch_active {
                view::settings_page_pressed(screen,&setting_rows(app),&app.setting_focus,view::settings_start(app.setting_selected,h),0,
                    match pressed{Some(Action::Setting(i))=>Some(i),_=>None})
            }else{
                let (content,viewport)=view::touch_settings_extents(view::SETTINGS_COUNT,h);
                app.settings_scroll=app.settings_scroll.clamp(0,(content-viewport).max(0));
                view::touch_settings_pressed(screen,&setting_rows(app),app.settings_scroll,match pressed{Some(Action::Setting(i))=>Some(i),_=>None})
            };
            for(index,rect)in areas{app.hit(touch_rect(rect),Action::Setting(index));}
            if !app.settings_touch_active {
                let hints = view::settings_hints(app.setting_selected);
                let actions:&[Option<Action>]=if hints.len()==4{
                    &[Some(Action::Navigate(1)),Some(Action::Open),Some(Action::AdjustSetting(-1)),Some(Action::Back)]
                }else{
                    &[Some(Action::Navigate(1)),Some(Action::Open),Some(Action::Back)]
                };
                footer(screen,app,hints,actions);
            }
        },
        Page::Language=>{
            super::draw_language_picker_pressed(screen,if app.controller_available{app.language_selected}else{usize::MAX},
                match pressed{Some(Action::ChooseLanguage(i))=>Some(i),_=>None});
            for index in 0..super::localization::NAMES.len(){app.hit(touch_rect(view::language_rect(w,h,index)),Action::ChooseLanguage(index));}
            screen.rect(0,h-60,w,60,screen.surface(0x080808));
            footer(screen,app,&[("A","SELECT"),("B","BACK")],&[Some(Action::ChooseLanguage(app.language_selected)),Some(Action::Back)]);
        },
        Page::TouchSettings=>{
            let rows=[
                (Icon::Joystick,"TOUCH SETUP","CALIBRATE".into()),
                (Icon::Joystick,"LANDSCAPE SIDE",format!("{} DEGREES",app.rotation.degrees())),
                (Icon::Joystick,"AUTO LANDSCAPE",if !app.auto_rotate{"OFF / MANUAL"}else if app.status.orientation.starts_with("Auto rotation unavailable"){"ON / SENSOR UNAVAILABLE"}else{"ON"}.into()),
            ];
            let mut focus = [0.;TOUCH_SETTING_ACTIONS.len()];
            if app.controller_available { focus[app.touch_setting_selected] = 1.; }
            let areas=view::settings_page_pressed(screen,&rows,&focus,0,0,
                pressed.and_then(|p|TOUCH_SETTING_ACTIONS.iter().position(|a|*a==p)));
            for(index,rect)in areas {app.hit(touch_rect(rect),TOUCH_SETTING_ACTIONS[index]);}
            footer(screen,app,&[("PAD","SELECT"),("A","OPEN"),("B","BACK")],
                &[Some(Action::MoveSetting(view::SettingDirection::Down)),Some(Action::Open),Some(Action::Back)]);
        },
        Page::BrightnessLevel|Page::VolumeLevel=>{
            let brightness=page==Page::BrightnessLevel;
            let value=if brightness{app.status.brightness}else{app.volume.displayed(app.status.volume,Instant::now()).map(|v|v.percent())};
            let title=if brightness{"DISPLAY BRIGHTNESS"}else{"AUDIO VOLUME"};
            screen.text_case(32,108,title,3,0xe5edf5);
            let label=value.map(|v|format!("{v}%")).unwrap_or_else(||"Unavailable".into());
            screen.text_case(32,146,&label,3,0xe5edf5);
            if let Some(value)=value {
                let x=32;let width=w-64;let unit=width/20;let y=h/2-28;
                for i in 0..20 {
                    let percent=if brightness{(i+1) as u32*5}else{(i*100/19) as u32};
                    let rect=Rect{x:x+i*unit,y,w:unit-2,h:56};
                    let action=if brightness{Action::SetBrightness(percent)}else{Action::SetVolume(percent)};
                    let visual=pressed_rect(rect,pressed==Some(action),1,3);
                    screen.rounded(visual.x,visual.y,visual.w,visual.h,4,if percent<=value{0x378e79}else{0x293746});
                    app.hit(rect,action);
                }
                screen.text_case(x,y+68,if brightness{"Tap a level (5–100%)"}else{"Tap a volume level"},2,0xb7c4d9);
            }
        },
        Page::DateTime=>{
            // UTC is explicit until the packaged timezone database is available.
            // A dedicated input keypad is not a controller-style settings footer.
            let x=24;let left=(w/2-48).max(160);
            screen.text_case(x,104,"SET UTC DATE / TIME",2,0xe5edf5);
            let mut digits=app.clock_digits.clone();while digits.len()<12 {digits.push('_');}
            let value=format!("{}-{}-{}  {}:{}",&digits[0..4],&digits[4..6],&digits[6..8],&digits[8..10],&digits[10..12]);
            let scale=if text_width(&value,3)<=left {3}else{2};
            screen.text_case(x,155,&value,scale,0xe5edf5);
            screen.text_case(x,204,"YYYY MM DD HH MM (UTC)",1,0xb7c4d9);
            wrapped(screen,x,236,"Enter the 12 digits, then tap Save. Swipe right to return without saving.",2,left,0xb7c4d9);
            let px=w/2;let pw=w-px-24;let cell=(pw-16)/3;let cell_h=((h-124)/4).min(82).max(34);
            for (i,label) in ["1","2","3","4","5","6","7","8","9","ERASE","0","SAVE"].iter().enumerate() {
                let action=match i {9=>Action::ClockErase,10=>Action::ClockDigit(0),11=>Action::ClockSave,_=>Action::ClockDigit((i+1) as u8)};
                let rect=Rect{x:px+(i%3) as i32*(cell+8),y:94+(i/3) as i32*(cell_h+4),w:cell,h:cell_h};
                button(screen,app,rect,label,action,i==11);
            }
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
            let mut rows:Vec<(String,String)>=vec![
                ("KERNEL".into(),app.status.kernel.clone()),
            ];
            rows.extend(app.status.memory.rows());
            rows.extend([
                ("FRAMEBUFFER".into(),app.display.clone()),("TOUCH".into(),app.touch.clone()),
                ("USB CONSOLE".into(),app.status.usb.clone()),("BATTERY".into(),app.status.battery.clone()),("BACKLIGHT".into(),app.status.backlight.clone()),
                ("ACCELEROMETER".into(),app.status.orientation.clone()),("STORAGE".into(),app.status.storage.clone()),
                ("UPTIME".into(),app.status.uptime.clone()),
            ]);
            #[cfg(feature = "joinet-j13")]
            rows.extend([("BOARD".into(), TABLET.into()), ("HDMI".into(), app.status.hdmi.clone())]);
            #[cfg(not(feature = "joinet-j13"))]
            if BOARD.usb==Usb::None {
                rows.extend([
                    ("BOARD".into(), TABLET.into()),
                    ("PROFILE".into(), attribute("/etc/diamond-model")),
                ]);
            } else {
                rows.extend([
                    ("MODEM".into(),if !app.status.radio.available{"UNAVAILABLE"}else if !app.status.radio.registered{"NOT REGISTERED"}else{"REGISTERED"}.into()),
                    ("IMEI".into(),app.device_identity.label().to_owned()),
                ]);
            }
            debug_assert_eq!(rows.len(),DEVICE_INFO_ROWS);
            app.info_scroll=app.info_scroll.min(rows.len().saturating_sub(view::info_visible(h)));
            view::device_info(screen,&rows,app.info_scroll);
            footer(screen,app,&[("LB","UP"),("RB","DOWN"),("B","BACK")],&[Some(Action::Navigate(-1)),Some(Action::Navigate(1)),Some(Action::Back)]);
        },
        Page::Wifi=>app.wifi.draw(screen,app.controller_available),
        Page::Defaults | Page::RevokeDebug => {
            let x=(w-680).max(32)/2;
            let cw=w-2*x;
            let y=(h-272)/2+20;
            let second=app.recovery_second;
            screen.rounded(x,y,cw,272,22,0x202527);
            if page==Page::Defaults {
                screen.text_case(x+24,y+24,"Recovery options",3,0xffffff);
                let title=if BOARD.recovery==Recovery::AdfuInfo {"Actions ADFU information"} else {"Qualcomm EDL mode"};
                button(screen,app,Rect{x:x+24,y:y+78,w:cw-48,h:62},title,Action::Edl,!second);
                button(screen,app,Rect{x:x+24,y:y+158,w:cw-48,h:62},"Revoke all debug pairings",Action::RevokeDebug,second);
            } else {
                screen.text_case(x+24,y+24,"Revoke all debug pairings?",if cw>=540{3}else{2},0xffffff);
                wrapped(screen,x+24,y+82,"Every computer will need approval again, including the one connected now. Your apps, files and other settings stay intact.",2,cw-48,0xd1dadd);
                button(screen,app,Rect{x:x+24,y:y+196,w:(cw-64)/2,h:52},"Cancel",Action::Back,!second);
                button(screen,app,Rect{x:x+cw/2+8,y:y+196,w:(cw-64)/2,h:52},"Revoke all",Action::ConfirmRevoke,second);
            }
        },
        Page::Edl if BOARD.recovery==Recovery::AdfuInfo=>{
            let x=(w-680).max(32)/2;
            let y=(h-280)/2+20;
            screen.rounded(x,y,w-2*x,280,22,0x292929);
            screen.text_case(x+28,y+30,"Actions ADFU",3,0xffffff);
            wrapped(screen,x+28,y+82,"Recovery requires the physical Volume Up button when connecting USB with the tablet powered off. No software reboot or firmware installation is available.",2,w-2*x-56,0xd1dadd);
            button(screen,app,Rect{x:x+28,y:y+208,w:w-2*x-56,h:48},"Back",Action::Back,false);
        },
        Page::Edl=>{
            let y=(h-280)/2+20;let x=(w-680).max(32)/2;let cw=w-2*x;
            screen.rounded(x,y,cw,280,22,0x292929);
            screen.text_case(x+28,y+30,"Enter Qualcomm EDL?",3,0xffffff);
            wrapped(screen,x+28,y+82,"This restarts the tablet into its USB flashing mode. The display and console disconnect. Nothing is flashed by this action.",2,cw-56,0xd1dadd);
            button(screen,app,Rect{x:x+28,y:y+208,w:(cw-72)/2,h:48},"Cancel",Action::Back,false);
            button(screen,app,Rect{x:x+cw/2+8,y:y+208,w:(cw-72)/2,h:48},"Enter EDL",Action::ConfirmEdl,true);
        },
        Page::Power=>{}, // The shared overlay is drawn after the underlying page.
        Page::Files(kind)=>{
            let areas=file_rows(screen,app,kind,pressed);
            if kind==FileKind::Media {
                let span=112.min((w-48)/3);
                for (i,(category,title)) in [(Category::All,"ALL"),(Category::Music,"MUSIC"),(Category::Videos,"VIDEOS")].into_iter().enumerate() {
                    let x=w-24-(3-i as i32)*span;
                    let active=app.media_filter==category || pressed==Some(Action::MediaFilter(category));
                    screen.rounded(x,74,span-5,28,9,if active{0x326686}else{0x1e2b39});
                    screen.text(x+(span-5-text_width(title,2))/2,81,title,2,0xf2f6fc);
                    app.hit(Rect{x,y:71,w:span,h:34},Action::MediaFilter(category));
                }
            }
            for(index,rect)in areas {
                let archive=app.files[index].archive_row(kind);
                app.hit(touch_rect(rect),Action::File(index));
                if archive==Some(view::ArchiveRow::Extract) {
                    let badge=view::file_archive_badge(w,rect.y,view::ArchiveRow::Extract);
                    app.hit(Rect{x:badge.x-8,y:rect.y,w:badge.w+16,h:rect.h},Action::Extract(index));
                }
            }
            if app.files.is_empty(){footer(screen,app,&[("B","BACK")],&[Some(Action::Back)]);}
            else {
                let selected=app.files_scroll;
                let entry=app.files.get(selected);
                match entry.and_then(|entry|entry.archive_row(kind)) {
                    Some(view::ArchiveRow::Extract) if entry.is_some_and(FileEntry::zipped_game) => footer(screen,app,&[("A","PLAY"),("Y","EXTRACT"),("B","BACK")],
                        &[Some(Action::File(selected)),Some(Action::Extract(selected)),Some(Action::Back)]),
                    archive => {
                        let label=match archive {
                            Some(view::ArchiveRow::Extract)=>"EXTRACT",
                            Some(view::ArchiveRow::ReadOnly)=>"READ ONLY",
                            None if kind==FileKind::Media=>"PLAY",
                            None if kind==FileKind::Storage=>"OPEN",
                            None=>"OPEN/PLAY",
                        };
                        footer(screen,app,&[("A",label),("B","BACK")],&[Some(Action::File(selected)),Some(Action::Back)]);
                    },
                }
            }
        },
        Page::Application(_) if !app.flow.showing_app()=>{
            app.flow.draw(screen);
        },
        Page::Application(_)=>{
            let presented=match (&mut app.session, &mut screen.gpu) {
                // Keep the latest complete snapshot independent of overlays.
                (Some(session), Some(gpu)) if session.fills_content(screen.width,screen.height,APP_TOP as usize) => {
                    match session.app_snapshot().map(|pixels|
                        gpu.app_snapshot(pixels,screen.width,screen.height,APP_TOP as usize)
                    ).transpose() {
                        Ok(ready) => ready.is_some(),
                        Err(error) => {session.fail(format!("Application frame: {error}"));false},
                    }
                },
                (Some(session),gpu)=>match session.present(&mut screen.pixels,screen.stride,APP_TOP as usize) {
                    Ok(true)=>{
                        // The Xvfb bridge provides a CPU-produced surface, not
                        // a reason to release KMS. Draw it in the same GPU batch
                        // before the status bar, keyboard and alerts.
                        if let Some(gpu)=gpu {
                            let start=APP_TOP as usize*screen.stride;
                            if let Err(error)=gpu.app_surface(&screen.pixels[start..],screen.width,screen.height,APP_TOP as usize) {
                                session.fail(format!("Application texture: {error}"));false
                            }else{true}
                        }else{true}
                    },
                    Ok(false)=>false,Err(error)=>{session.fail(format!("Application frame: {error}"));false},
                },(None,_)=>false,
            };
            if !presented {
                if app.preview {
                    screen.text_case(40,APP_TOP+65,"Application preview",2,0xe1f1eb);
                } else {
                    app.flow.draw_startup(screen,phase);
                }
            }
            if app.gamepad.visible&&(app.preview||app.session.as_ref().is_some_and(|session|session.ready()&&!session.closing())) {
                if app.gamepad.xbox {
                    xbox_touch::draw(screen,&app.gamepad);
                }else{
                for (i,(cx,cy,r)) in Gamepad::sticks(w,h).into_iter().enumerate() {
                    let(dx,dy)=app.gamepad.stick_offset(i,r);
                    screen.rounded(cx-r,cy-r,r*2,r*2,r,0x22483f);screen.rounded(cx+dx-12,cy+dy-12,24,24,12,0x8bb4a8);
                }
                for cap in Gamepad::caps(w,h) {
                    let visual=pressed_rect(cap.rect,app.gamepad.cap_pressed(&cap),3,3);
                    screen.rounded(visual.x,visual.y,visual.w,visual.h,12,0x284c42);
                    let scale=if text_width(cap.label,2)<cap.rect.w-8{2}else{1};
                    screen.text_case(cap.rect.x+(cap.rect.w-text_width(cap.label,scale))/2,cap.rect.y+(cap.rect.h-7*scale)/2,cap.label,scale,0xffffff);
                }
                }
            }
            if app.keyboard.visible {
                let pressed=if matches!(app.pressed_action(),Some(Action::Key(_))) {
                    app.gesture.as_ref().map(|gesture|gesture.start)
                }else{None};
                app.keyboard.draw(screen,pressed);
                for cap in app.keyboard.keys(w,h) {app.hit(cap.rect,Action::Key(cap.key));}
            }
        },
    }
    // The calibration guide does not depend on mapped touch controls.
    if app.page==Page::Calibration{return;}
    if page!=Page::Calibration {
        let radio=app.status.radio;
        let phone=view::status_bar(screen,view::StatusBar{
            clock:&app.status.clock,battery:&app.status.battery_meter,charging:app.status.charging,connected:radio.wifi_connected,signal:radio.wifi_dbm,
            cellular:app.phone_capable.then_some(view::Cellular{available:radio.available,registered:radio.registered,
                quality:radio.quality,active_call:app.status.active_calls>0}),
        });
        // Signal is a status indicator, not a permanent Phone shortcut in touch mode.
        if app.controller_available {if let Some(rect)=phone {app.hit(touch_rect(rect),Action::Launch("phone"));}}
        view::divider(screen);
        if !matches!(page,Page::Application(_)|Page::Recent) {view::title(screen,page_title(page));}
        if matches!(page,Page::Recent|Page::Application(_)|Page::Files(FileKind::Games)) && app.touch_available && !app.keyboard.visible {
            screen.rounded(w/2-46,h-10,92,5,2,0xd6d9e2);
        }
    }
    let now=Instant::now();
    let archive_visible=!app.busy&&app.page!=Page::Power&&app.archives.draw(screen,now);
    if !app.busy&&!archive_visible&&now<app.notice_until {
        view::system_notice(screen,&app.notice,now.saturating_duration_since(app.notice_started).as_secs_f32(),Some("DISMISS"),app.controller_available);
    }
    if app.show_sd_prompt() {
        app.hits.clear();
        app.sd_prompt.draw(screen,app.controller_available);
        return;
    }
    if app.usb.active() {
        app.hits.clear();
        app.usb.draw(screen,phase);
    }
    if app.debug_usb.active() {app.hits.clear();app.debug_usb.draw(screen);}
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
    if options.preview_charge_park {
        boot_animation::draw_charge_park(&mut screen, 50, true);
        return write_ppm(&mut output,&screen);
    }
    if options.boot_splash {
        native_splash::Scene::new(&mut screen).draw(&mut screen,93);
        return write_ppm(&mut output,&screen);
    }
    let mut app=App::new(true,options.rotation.unwrap_or(DEFAULT_ROTATION));
    if let Some(clock) = options.preview_status {
        app.status = Status::demo(clock, options.preview_phone);
    }
    app.page=options.preview_page; app.selected=options.preview_select;app.light=options.preview_light;app.phone_capable=options.preview_phone;app.controller_available=options.preview_controller;app.alerts.set_controller(app.controller_available);
    if app.page==Page::Application("xbox"){
        app.launch("xbox",None,options.width,options.height);
        app.xbox_touch.toggle(false);
        app.sync_xbox_controls(Instant::now(),options.width as i32,options.height as i32);
    }
    if app.page==Page::Wifi{app.wifi.open();}
    if options.preview_archive {
        app.file_directory=PathBuf::from(FILE_ROOT).join("Archives");
        for name in ["Release-notes.txt","backup.tar.gz","demo-game.zip"] {
            app.files.push(FileEntry{name:name.into(),path:app.file_directory.join(name),directory:false});
        }
        app.files_scroll=1;
        app.archives=archive_ui::ArchiveUi::preview(&app.files[1].path,Instant::now());
    }
    if options.preview_lock {
        let now=Instant::now();
        app.screen_lock.lock(now);app.screen_lock.activity(now);app.touch_available=true;
    }
    app.setting_focus[app.setting_selected]=1.;
    if !app.tiles().contains(&app.selected) {app.selected=0;}
    app.carousel=app.selected_slot() as f32; app.focus[app.selected]=1.;
    app.display=format!("{}x{} preview canvas; no fbdev opened",options.width,options.height);
    if app.page==Page::Calibration{app.start_calibration(options.width,options.height);}
    if let Some(fixture)=&options.preview_notification{app.alerts.preview(fixture).map_err(invalid)?;}
    let assets=Assets::new();
    if options.preview_loop == Some(PreviewLoop::Carousel) {
        // Capture the same easing, focus change, and rotation as the live view.
        // Warm up one lap so the last-to-first wrap has no initial jump.
        const FPS: f32 = 16.;
        // Play the live easing at half speed so each step is readable in a README.
        const STEP: f32 = 0.5 / FPS;
        const FRAMES_PER_TILE: usize = 12;
        let tiles = app.tiles();
        let start = app.selected_slot();
        let lap = FRAMES_PER_TILE * tiles.len();
        // Start on the centered selection, including for static WebP viewers.
        let first = lap + FRAMES_PER_TILE - 1;
        for frame in 0..first+lap {
            let step = frame % lap;
            app.selected=tiles[(start + step/FRAMES_PER_TILE) % tiles.len()];
            render(&mut screen,&mut app,&assets,step as f32 * STEP,STEP);
            if frame >= first { write_ppm(&mut output,&screen)?; }
        }
        return Ok(());
    }
    if options.preview_loop == Some(PreviewLoop::Tile) {
        // One exact period. Pixel output remains the shared home scene, with
        // neighboring tiles at rest and the selected object rocking in place.
        const FRAMES: usize = 36;
        let selected=app.selected;
        for frame in 0..FRAMES {
            let phase=std::f32::consts::TAU * frame as f32 / FRAMES as f32;
            app.angles[selected]=0.22 + 0.47 * phase.sin();
            render(&mut screen,&mut app,&assets,(phase+std::f32::consts::PI)/1.4,0.);
            write_ppm(&mut output,&screen)?;
        }
        return Ok(());
    }
    render(&mut screen,&mut app,&assets,0.65,0.);
    write_ppm(&mut output,&screen)
}

#[derive(Clone, Copy, Debug)]
enum Work { RevokeDebug, Brightness(u32), Target(&'static str), Volume(u32), AudioTest, Clock([u8;12]) }

fn action_worker() -> (mpsc::Sender<Work>,mpsc::Sender<Work>,mpsc::Receiver<(Work,Result<String,String>)>) {
    let (send,work)=mpsc::channel();let (volume_send,volume_work)=mpsc::channel();let (done,receive)=mpsc::channel();
    // A clock, brightness or power helper must never hold up the audio worker.
    for inbox in [work,volume_work] {
    let done=done.clone();
    thread::spawn(move || while let Ok(action)=inbox.recv() {
        let result=match action {
            Work::RevokeDebug=>match super::debug_pairings::revoke_all(){
                Ok(true)=>Ok("All debug pairings revoked.".into()),
                Ok(false)=>Err("Temporary pairings revoked. Internal storage unavailable.".into()),
                Err(e)=>Err(format!("Could not revoke all debug pairings. {e}")),
            },
            Work::Brightness(value)=>set_brightness(value).map(|_|format!("Brightness set to {value}%")).map_err(|error|error.to_string()),
            Work::Volume(gain)=>{
                // The J13 uses an absolute software level on the Actions
                // playback service. Pixi retains its ALSA mixer and 0 dB limit.
                let (helper,verb)=if BOARD.software_volume {(TARGET_HELPER,"volume-set")}else{("/sbin/diamond-volume","set")};
                if gain>volume_control::MAX_GAIN {Err("Invalid volume target".into())}
                else{match Command::new(helper).arg(verb).arg(gain.to_string()).stdin(Stdio::null()).output(){
                    Ok(output) if output.status.success()=>{
                        if read_audio().map(|v|v.0)==Some(volume_control::Level{gain,muted:false}){Ok(String::new())}
                        else{Err("Volume readback does not match requested gain".into())}
                    },
                    Ok(output)=>Err(format!("Volume helper exited {}",output.status)),
                    Err(error)=>Err(format!("Volume control unavailable: {error}")),
                }}
            },
            Work::AudioTest=>match Command::new(TARGET_HELPER).arg("audio-test").stdin(Stdio::null()).output(){
                Ok(out) if out.status.success()=>Ok(String::from_utf8_lossy(&out.stdout).trim().to_owned()),
                Ok(out)=>Err(String::from_utf8_lossy(&out.stderr).trim().to_owned()),
                Err(error)=>Err(format!("Audio test unavailable: {error}")),
            },
            Work::Clock(digits)=>{
                // ASCII digits are validated by dispatch; the target helper
                // validates the actual calendar and restricts clock_settime to the board.
                let text=std::str::from_utf8(&digits).unwrap_or("");
                if text.len()!=12||!text.bytes().all(|b|b.is_ascii_digit()){Err("Invalid date/time".into())}
                else{
                    let value=format!("{}-{}-{}T{}:{}:00Z",&text[0..4],&text[4..6],&text[6..8],&text[8..10],&text[10..12]);
                    match Command::new(TARGET_HELPER).arg("clock-set").arg(value).stdin(Stdio::null()).output(){
                        Ok(out) if out.status.success()=>Ok(String::from_utf8_lossy(&out.stdout).trim().to_owned()),
                        Ok(out)=>Err(String::from_utf8_lossy(&out.stderr).trim().to_owned()),
                        Err(error)=>Err(format!("Clock setting unavailable: {error}")),
                    }
                }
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
        if done.send((action,result)).is_err(){break;}
    });
    }
    (send,volume_send,receive)
}

fn dispatch(app:&mut App,action:Action,width:usize,height:usize,work:&mpsc::Sender<Work>)->io::Result<()> {
    if app.power_transition.is_some() || app.screen_lock.captures_input(){return Ok(());}
    if let Action::Volume(direction)=action {
        app.volume.step(direction=="up",app.status.volume,Instant::now());
        return Ok(());
    }
    if app.busy{return Ok(());}
    app.cancel_gestures();app.animate();
    let(w,h)=(width as i32,height as i32);
    match action {
        Action::AppSwitcher=>match app.page {
            Page::Application(_)|Page::Files(FileKind::Games)=>{
                app.park_current(w,h);
                if app.parked_app.is_some(){app.recent_from_app=true;app.flow.overview();app.page=Page::Recent;}
            },
            Page::Home if app.parked_app.is_some()=>{app.recent_from_app=false;app.flow.overview();app.page=Page::Recent;},
            Page::Recent=>return dispatch(app,Action::Home,width,height,work),
            _=>{},
        },
        Action::ResumeApp=>{if matches!(app.page,Page::Home|Page::Recent){app.resume_parked();}},
        Action::CloseApp=>{
            if matches!(app.page,Page::Home|Page::Recent)&&app.parked_app.is_some(){
                let resume=app.page==Page::Recent && app.recent_from_app;
                app.dismiss_task(resume);
            }
        },
        Action::GestureBack=>{
            if app.page==Page::Wifi {if app.wifi.key(1){app.page=Page::Settings;}return Ok(());}
            if matches!(app.page,Page::Application(_))&&app.keyboard.visible {return dispatch(app,Action::Keyboard,width,height,work);}
            // Native communications views handle Escape locally.
            if matches!(app.page,Page::Application("phone"|"alice"))&&app.session.as_ref().is_some_and(|session|session.ready()&&!session.closing()) {
                app.send(vec!["S 65307\n".into()]);return Ok(());
            }
            return dispatch(app,Action::Back,width,height,work);
        },
        Action::TogglePasscode=>{
            if app.passcode_lock && native_panel::enrolled() {
                app.vault.verify(Purpose::Disable,width,height);
            } else {app.set_passcode_lock(!app.passcode_lock);}
        }
        Action::ToggleNotifications=>{app.alerts.toggle_mode();if !app.preview{if let Err(error)=save_preferences(app){app.notice(format!("Notifications kept in memory: {error}"));}}},
        Action::Select(index)=>{if app.page==Page::Home&&app.tiles().contains(&index){app.selected=index;}},
        Action::Activate(index)=>{if app.page==Page::Home&&app.tiles().contains(&index){app.selected=index;app.activate(width,height);}},
        Action::Open=>match app.page {
            Page::Home=>app.activate(width,height),
            Page::Recent=>return dispatch(app,Action::ResumeApp,width,height,work),
            Page::Settings=>{
                app.settings_touch_active=false;
                if let Some(action)=view::Setting::at(app.setting_selected).and_then(|s|setting_action(s,1)){
                    return dispatch(app,action,width,height,work);
                }
            },
            Page::Defaults=>return dispatch(app,if app.recovery_second{Action::RevokeDebug}else{Action::Edl},width,height,work),
            Page::RevokeDebug=>return dispatch(app,if app.recovery_second{Action::ConfirmRevoke}else{Action::Back},width,height,work),
            Page::TouchSettings=>return dispatch(app,TOUCH_SETTING_ACTIONS[app.touch_setting_selected],width,height,work),
            Page::Power=>return dispatch(app,[Action::PowerOff,Action::Reboot,Action::LockScreen][app.power_selected],width,height,work),
            Page::Files(_)=>return dispatch(app,Action::File(app.files_scroll),width,height,work),
            Page::Language=>return dispatch(app,Action::ChooseLanguage(app.language_selected),width,height,work),
            _=>{},
        },
        Action::Navigate(change)=>match app.page {
            Page::Recent=>app.step_card(change),
            Page::Home=>{
                let tiles=app.tiles();
                app.selected=tiles[(app.selected_slot() as i32+change).rem_euclid(tiles.len() as i32) as usize];
            },
            Page::Settings=>app.setting_selected=(app.setting_selected as i32+change).rem_euclid(view::SETTINGS_COUNT as i32) as usize,
            Page::Defaults|Page::RevokeDebug=>app.recovery_second=!app.recovery_second,
            Page::Power=>app.power_selected=(app.power_selected as i32+change).rem_euclid(3) as usize,
            Page::Language=>app.language_selected=(app.language_selected as i32+change).rem_euclid(super::localization::NAMES.len() as i32) as usize,
            Page::Device=>app.info_scroll=(app.info_scroll as i32+change).clamp(0,DEVICE_INFO_ROWS.saturating_sub(view::info_visible(h)) as i32) as usize,
            Page::Files(_)=>app.files_scroll=(app.files_scroll as i32+change).clamp(0,app.files.len().saturating_sub(1) as i32) as usize,
            _=>{},
        },
        Action::MoveSetting(direction)=>match app.page {
            Page::Settings=>{
                app.settings_touch_active=false;
                app.setting_selected=view::settings_move(app.setting_selected,direction);
            },
            Page::TouchSettings=>{
                app.touch_setting_selected=view::settings_move_in(app.touch_setting_selected,direction,TOUCH_SETTING_ACTIONS.len());
            },
            _=>{},
        },
        Action::Setting(index)=>{if app.page==Page::Settings{
            if let Some(setting)=view::Setting::at(index) {
                app.setting_selected=index;
                // This action comes from a hit region. A paired controller
                // must not disable the device's direct-touch value selectors.
                if setting.adjustable() {
                    app.page=if setting==view::Setting::Volume {Page::VolumeLevel}else{Page::BrightnessLevel};
                } else if let Some(action)=setting_action(setting,1) {
                    return dispatch(app,action,width,height,work);
                }
            }
        }},
        Action::AdjustSetting(change)=>{if app.page==Page::Settings{
            app.settings_touch_active=false;
            if let Some(action)=view::Setting::at(app.setting_selected).and_then(|s|setting_action(s,change)){
                return dispatch(app,action,width,height,work);
            }
        }},
        Action::TouchSettings=>{app.touch_setting_selected=0;app.page=Page::TouchSettings;},
        Action::ToggleHidden=>{app.show_hidden=!app.show_hidden;if !app.preview{if let Err(error)=save_preferences(app){app.notice(format!("Settings kept in memory: {error}"));}}},
        Action::Language=>{app.language_selected=super::localization::current();app.page=Page::Language;},
        Action::ChooseLanguage(index)=>{if app.page==Page::Language&&index<super::localization::NAMES.len(){
            super::localization::set(index);app.page=Page::Settings;
            if !app.preview{if let Err(error)=save_preferences(app){app.notice(format!("Language kept in memory: {error}"));}}
        }},
        Action::GamepadProtocol=>{
            app.usb.protocol=app.usb.protocol.next();
            if !app.preview{if let Err(error)=save_preferences(app){app.notice(format!("Gamepad setting kept in memory: {error}"));}}
        },
        Action::UsbMode=>{
            if app.usb.available&&!app.usb.token.is_empty(){
                app.release_input(width as i32,height as i32);
                app.usb.open_settings();
            }else if ACTIONS_USB {app.notice("USB service unavailable.");}
            else{app.notice("Connect a USB host to select a mode.");}
        },
        Action::AudioTest=>{
            if BOARD.software_volume && !app.preview && app.page==Page::Settings {
                work.send(Work::AudioTest).map_err(|_|io::Error::other("audio worker stopped"))?;
                app.busy=true;
            }
        },
        Action::Info(text)=>app.notice(text),
        Action::LockScreen=>app.lock_screen(w,h),
        Action::Back if app.page==Page::Recent=>return dispatch(app,Action::Home,width,height,work),
        Action::Back=>match app.page {
            Page::Wifi=>{app.wifi.close();app.page=Page::Settings;},
            Page::Calibration=>app.cancel_calibration(),
            Page::Power=>{
                app.hits.clear();
                app.page=app.power_return;app.keyboard.visible=app.power_controls.0;app.gamepad.visible=app.power_controls.1;
            },
            Page::Application("android"|"box86"|"virtua") if app.app_path.is_none() => {
                // Back navigates the launcher's own folders and dialogs.
                // Only the app switcher may dismiss the launcher itself.
                if app.session.as_ref().is_some_and(|s|s.ready()&&!s.closing()) {
                    app.send(vec!["S 65307\n".into()]);
                }
            },
            Page::Application(_)=>{
                app.release_input(w,h);
                app.dismiss_task(true);
            },
            Page::Edl|Page::RevokeDebug=>{app.recovery_second=false;app.page=Page::Defaults;},
            Page::Defaults|Page::Device|Page::TouchSettings|Page::Language|Page::VolumeLevel|Page::BrightnessLevel|Page::DateTime=>app.page=Page::Settings,
            Page::Files(_)=>{
                if app.volumes.root(&app.file_directory).as_ref()==Some(&app.file_directory){app.file_directory=PathBuf::from(FILE_ROOT);app.files_scroll=0;app.refresh_files();}
                else if app.file_directory!=Path::new(FILE_ROOT){app.file_directory.pop();app.files_scroll=0;app.refresh_files();}
                else{app.page=Page::Home;}
            },_=>app.page=Page::Home,
        },
        Action::Home=>{
            let leaving_app=matches!(app.page,Page::Application(_)|Page::Files(FileKind::Games)|Page::Recent)
                || (app.page==Page::Power && matches!(app.power_return,Page::Application(_)|Page::Files(FileKind::Games)|Page::Recent));
            if !leaving_app {app.reset_dashboard();}
            if app.page==Page::Recent || app.page==Page::Power && app.power_return==Page::Recent {app.flow.dismiss();}
            if matches!(app.page,Page::Application(_)|Page::Files(FileKind::Games)){app.park_current(w,h);}
            else if app.page==Page::Power&&matches!(app.power_return,Page::Application(_)|Page::Files(FileKind::Games)) {
                app.page=app.power_return;
                app.keyboard.visible=app.power_controls.0;app.gamepad.visible=app.power_controls.1;
                app.park_current(w,h);
            }
            else{app.close_to(Page::Home,w,h);}
        },
        Action::Settings=>{app.setting_selected=0;app.settings_scroll=0;app.settings_touch_active=false;app.close_to(Page::Settings,w,h);},
        Action::Device=>{app.info_scroll=0;app.page=Page::Device;},
        Action::DateTime=>{app.clock_digits.clear();app.page=Page::DateTime;},
        Action::ClockDigit(digit)=>{if app.page==Page::DateTime&&digit<10&&app.clock_digits.len()<12{app.clock_digits.push(char::from(b'0'+digit));}},
        Action::ClockErase=>{if app.page==Page::DateTime{app.clock_digits.pop();}},
        Action::ClockSave=>{if app.page==Page::DateTime{
            if let Ok(digits)=<[u8;12]>::try_from(app.clock_digits.as_bytes()){
                if !app.preview {work.send(Work::Clock(digits)).map_err(|_|io::Error::other("system worker stopped"))?;app.busy=true;}
            }else{app.notice("Enter the complete UTC date and time.");}
        }},
        Action::Wifi=>{app.wifi.open();app.page=Page::Wifi;},
        Action::Calibrate=>{if app.session.is_none(){app.start_calibration(width,height);}else{app.notice("Close the application before touch setup.");}},
        Action::CancelCalibration=>{if app.page==Page::Calibration{app.cancel_calibration();}},
        Action::Defaults=>if BOARD.recovery!=Recovery::Unavailable {
            app.recovery_second=false;app.page=Page::Defaults;
        },
        Action::Edl=>if app.page==Page::Defaults {app.page=Page::Edl;},
        Action::RevokeDebug=>if app.page==Page::Defaults {
            app.recovery_second=false;app.page=Page::RevokeDebug;
        },
        Action::ConfirmRevoke=>if app.page==Page::RevokeDebug && !app.preview && BOARD.usb!=Usb::None {
            app.debug_usb.cancel();
            work.send(Work::RevokeDebug).map_err(|_|io::Error::other("system worker stopped"))?;
            app.busy=true;app.page=Page::Settings;
        },
        Action::ConfirmEdl|Action::PowerOff|Action::Reboot=>{
            if app.sd_prompt.busy() {
                app.notice("Wait for SD card setup to finish.");
                return Ok(());
            }
            let target=match action {
                Action::ConfirmEdl if BOARD.recovery==Recovery::Edl && app.page==Page::Edl=>Some("edl"),
                Action::PowerOff if app.page==Page::Power=>Some("poweroff"),
                Action::Reboot if app.page==Page::Power=>Some("reboot"),_=>None,
            };
            if let Some(target)=target {
                app.release_input(w,h);if let Some(session)=&mut app.session{session.stop();}
                app.stop_cards();
                app.archives.cancel("Cancelled for power transition",Instant::now());
                app.pending_launch=None;app.pending_system=Some(target);app.busy=true;
                app.notice_until=Instant::now();app.notice_pending.clear();app.notice_touch=None;
                app.power_transition=Some(PowerTransition{target,began:Instant::now(),submitted_after:None});
            }
        },
        Action::Power=>{
            if app.page!=Page::Power {
                app.power_return=app.page;app.power_controls=(app.keyboard.visible,app.gamepad.visible);
                app.release_input(w,h);
                app.hits.clear();app.notice_touch=None;app.alerts.cancel_touch();
                app.usb.cancel_touch();
                app.debug_usb.event(&Event::Touch(Touch::Cancel),w,h);
                app.sd_prompt.event(Event::Touch(Touch::Cancel),w,h);
                if app.vault.active(){app.vault.touch(true,-1,-1);}
                app.power_selected=0;app.page=Page::Power;
            }
        },
        Action::Brightness(change)=>{
            if let Some(value)=app.status.brightness {
                work.send(Work::Brightness((value as i32+change).clamp(5,100) as u32)).map_err(|_|io::Error::other("system worker stopped"))?;
                app.busy=true;
            }else{app.notice("Backlight control unavailable");}
        },
        Action::SetBrightness(value)=>{if app.page==Page::BrightnessLevel&&app.status.brightness.is_some(){work.send(Work::Brightness(value.clamp(5,100))).map_err(|_|io::Error::other("system worker stopped"))?;app.busy=true;}},
        Action::SetVolume(value)=>{if app.page==Page::VolumeLevel {
            app.volume.set_percent(value,app.status.volume,Instant::now());
        }},
        Action::Volume(_)=>{}, // Handled before gesture cancellation.
        Action::Theme=>{app.light=!app.light;if !app.preview{if let Err(error)=save_preferences(app){app.notice(format!("Theme kept in memory: {error}"));}}},
        Action::Rotate=>{
            app.auto_rotate=false;app.orientation_stability.reset();app.rotate_to(app.rotation.opposite(),w,h);
            if !app.preview{if let Err(error)=save_preferences(app){app.notice(format!("Orientation kept in memory: {error}"));}}
        },
        Action::AutoRotate=>{
            app.auto_rotate=!app.auto_rotate;app.orientation_stability.reset();
            if !app.preview{if let Err(error)=save_preferences(app){app.notice(format!("Orientation kept in memory: {error}"));}}
        },
        Action::MediaFilter(category)=>{
            if app.page==Page::Files(FileKind::Media){app.filter_media(category);}
        },
        Action::Extract(index)=>{
            let Page::Files(kind)=app.page else{return Ok(());};
            if let Some(entry)=app.files.get(index).filter(|entry|entry.archive_row(kind)==Some(view::ArchiveRow::Extract)) {
                if app.preview {app.notice("Archive extraction is disabled in preview.");}
                else {app.archives.start(&entry.path,Instant::now());}
            }
        },
        Action::File(index)=>{
            let Page::Files(kind)=app.page else{return Ok(());};
            let Some(entry)=app.files.get(index) else{return Ok(());};
            let path=entry.path.clone();
            if let Some(id)=debug_usb::installed_id(&path).filter(|_|kind==FileKind::Games) {
                if let Err(error)=debug_usb::launch_installed(app,id,width,height) {
                    app.notice(error.to_string());
                }
                return Ok(());
            }
            if kind==FileKind::Games && app.neogeo.contains_key(&path) {
                app.launch("neogeo",Some(path),width,height);
                return Ok(());
            }
            let archive=entry.archive_row(kind);
            if diamond_j36::library::private_path(&path){app.notice("File location unavailable");return Ok(());}
            if entry.directory{app.file_directory=path;app.files_scroll=0;app.refresh_files();}
            else if app.volumes.image && path.starts_with(SD_CARD){
                app.notice("Browsing the SD card is read-only.");
            }
            else if app.volumes.usb.iter().any(|(root,_)|path.starts_with(root)){app.notice("USB storage is read-only.");}
            else if path.starts_with(SD_CARD)&&archive.is_some(){app.notice("Archive extraction is unavailable on removable storage.");}
            else if archive==Some(view::ArchiveRow::Extract)&&!entry.zipped_game() {
                return dispatch(app,Action::Extract(index),width,height,work);
            }
            else{
                let app_id=match kind {
                    FileKind::Games=>{
                        let valid=Path::new(FILE_ROOT).canonicalize().and_then(|root|path.canonicalize()
                            .map(|file|device_game(&file,&root))).unwrap_or(false);
                        if !valid {app.notice("Game unavailable");return Ok(());}
                        Some("games")
                    },
                    FileKind::Media=>Some("media"),
                    FileKind::Storage=>match path.extension().and_then(|value|value.to_str()).map(str::to_ascii_lowercase).as_deref(){
                        _ if volumes::category(&path).is_some()=>Some("media"),
                        Some("nes"|"sfc"|"smc"|"gb"|"gbc"|"gba"|"gen"|"md"|"sms"|"gg"|"pce"|"cue"|"iso"|"chd"|"zip")=>Some("games"),_=>None,
                    },
                };
                if path.starts_with(SD_CARD)&&app_id!=Some("media"){app.notice("Open apps from their library. Storage plays music and videos.");}
                else if let Some(id)=app_id{app.launch(id,Some(path),width,height);}else{app.notice("Choose a supported media file or game; no application is associated with this file.");}
            }
        },
        Action::Launch(id)=>{
            if !app.supports(id) { return Ok(()); }
            if app.parked_app.is_some(){app.launch(id,None,width,height);}
            else if app.session.is_some(){
                if app.page!=Page::Application(id)||app.session.as_ref().is_some_and(|s|s.closing()){
                    app.close_to(Page::Home,w,h);app.pending_launch=Some(id);
                }
            }else{app.launch(id,None,width,height);}
        },
        Action::Keyboard=>{
            let commands=app.pointer.touch(Touch::Cancel,Instant::now());app.send(commands);
            if app.keyboard.visible {app.keyboard=Keyboard::new();}else{app.keyboard.visible=true;}
            if app.keyboard.visible{app.gamepad.visible=false;let commands=app.gamepad.update(&[],w,h);app.send(commands);}
        },
        Action::Key(key)=>{if let Some(command)=app.keyboard.apply(key){app.send(vec![command]);}},
        Action::Pad=>{
            let commands=app.pointer.touch(Touch::Cancel,Instant::now());app.send(commands);
            if app.gamepad.xbox {
                app.xbox_touch.toggle(app.gamepad.visible);
                app.keyboard.visible=false;
                app.sync_xbox_controls(Instant::now(),w,h);
            }else{
                app.gamepad.visible=!app.gamepad.visible;app.keyboard.visible=false;
                if !app.gamepad.visible{let commands=app.gamepad.update(&[],w,h);app.send(commands);}
            }
        },
    }
    Ok(())
}

fn present_frame(framebuffer:&mut Framebuffer,screen:&mut Screen,display_lock:&boot_animation::DisplayLock,
                 frame_clock:&mut FrameClock,ready:&mut bool,now:Instant,gpu_starting:bool)->io::Result<()> {
    if !screen.gpu_released()||screen.gpu_scanout_unconfirmed {
        frame_clock.invalidate();return Ok(());
    }
    let _display_guard=display_lock.acquire()?;
    // While the startup thread holds (or may acquire) DRM master, do not
    // make a competing fbdev modeset. The old framebuffer remains scanned
    // out until the first GPU page flip. Continue drawing to its mapped GEM.
    if gpu_starting {
        debug_assert!(*ready && screen.gpu.is_none());
        framebuffer.prepare_gpu_handoff(&screen.pixels)?;
        frame_clock.submitted(now);
        return Ok(());
    }
    if let Some(gpu)=&mut screen.gpu {
        framebuffer.orient_gpu(&mut gpu.vertices);
        match gpu.submit_touch() {
            Ok(true)=>frame_clock.submitted(now),
            Ok(false)=>frame_clock.invalidate(),
            Err(error)=>{
                eprintln!("Diamond: GPU submit failed: {error}");
                screen.gpu_failed=true;screen.retire_gpu();
                frame_clock.hardware_pacing(false);frame_clock.invalidate();
            },
        }
        // The first frame is always prepared on fb0. Subsequent GPU
        // completions are counted only when the worker acknowledges vblank.
        return Ok(());
    }else{framebuffer.present(&screen.pixels)?;}
    frame_clock.presented(now);
    if !*ready {
        eprintln!("Diamond: first dashboard framebuffer commit completed");
        fs::write(boot_animation::READY,"dashboard-fb-prepared\n")?;*ready=true;
    }
    Ok(())
}

fn accepts_display_input(ready:bool,splash_released:bool,requested:Rotation,displayed:Rotation,
                         retiring:bool,unconfirmed:bool)->bool {
    ready&&splash_released&&requested==displayed&&!retiring&&!unconfirmed
}

fn synchronize_landscape(app:&mut App,framebuffer:&mut Framebuffer,inputs:&mut input::Input,
                         screen:&mut Screen,assets:&Assets,display_lock:&boot_animation::DisplayLock,
                         frame_clock:&mut FrameClock,ready:&mut bool,gpu_starting:bool,splash_released:bool)->io::Result<bool> {
    if app.rotation==framebuffer.rotation{return Ok(false);}
    if app.rotation==framebuffer.rotation.opposite() && screen.gpu.is_some()
        && !gpu_starting && splash_released && !screen.gpu_scanout_unconfirmed {
        framebuffer.rotation=app.rotation;
        framebuffer.start_landscape_turn();
        inputs.set_rotation(app.rotation);
        app.cancel_gestures();
        frame_clock.invalidate();
        return Ok(true);
    }
    // A rotation is one display/input transaction. Finish the new scanout
    // before accepting events in that coordinate system; discard queued old
    // events and require any held finger to release through Input's resync.
    // Initialization may already own DRM master even though no Gpu has been
    // delivered yet. Keep polling services/keys while all old owners retire.
    screen.retire_gpu();
    if gpu_starting||!splash_released||!screen.gpu_released()||screen.gpu_scanout_unconfirmed{return Ok(false);}
    let previous_rotation=framebuffer.rotation;
    let(width,height)=app.rotation.logical_size(framebuffer.layout.width,framebuffer.layout.height);
    let gpu_failed=screen.gpu_failed;
    *screen=new_screen(framebuffer.file_clone()?,width,height);
    screen.gpu_failed=gpu_failed;frame_clock.hardware_pacing(false);
    render(screen,app,assets,0.,0.);
    framebuffer.rotation=app.rotation;
    framebuffer.start_landscape_turn();
    if let Err(error)=present_frame(framebuffer,screen,display_lock,frame_clock,ready,Instant::now(),false) {
        framebuffer.rotation=previous_rotation;return Err(error);
    }
    inputs.set_rotation(app.rotation);app.gesture=None;app.edge_gesture=None;
    Ok(true)
}

fn startup_stage(stage:&str) {
    eprintln!("Diamond startup: {stage}");
    let _=fs::write("/run/diagnostics/dashboard-startup",format!("{stage}\n"));
}

fn run_live(options: Options) -> io::Result<()> {
    // Kernel swap should work even before panel discovery on bring-up ports.
    #[cfg(target_os = "linux")]
    if let Err(error)=zram::setup(true) {eprintln!("Diamond: compressed swap unavailable: {error}");}
    startup_stage("loading-preferences");
    let display_lock=boot_animation::DisplayLock::open()?;
    let mut updates=super::updates::Updates::new();
    let show_update=|app:&App| !matches!(app.page,Page::Power|Page::Calibration) && !app.show_sd_prompt()
        && !app.alerts.visible() && !app.screen_lock.captures_input() && !app.vault.checking()
        && app.power_transition.is_none() && !app.busy;
    let mut android_session=super::AndroidSessionPublisher::new();
    let mut previous_update=None;
    let mut update_frame:Option<(u64,u64)>=None;
    let mut app=App::new(false,DEFAULT_ROTATION);load_preferences(&mut app);
    // The J13 mount check finishes before the dashboard starts. A missing
    // mount must not send the background Vault service into PIN setup.
    let vault_storage=!J13||attribute("/run/diamond-j13-vault-storage")=="actd";
    if let Some(level)=app.saved_brightness {
        if let Err(error)=set_brightness(level){eprintln!("Diamond: restoring brightness: {error}");}
    }
    let mut restore_gain=app.saved_gain;
    // Use the absolute axis ranges reported by the direct touchscreen or virtio tablet.
    if BOARD.direct_axes { app.calibrated=true; app.auto_rotate=false; }
    if VIRTUAL {
        app.status = Status::read(&mut touch_policy::BatteryDisplay::default(),&mut usb_ui::Discovery::default());
    }
    app.phone_capable = Path::new("/run/diamond-modem-present").is_file();
    if let Some(rotation)=options.rotation{app.rotation=rotation;}
    startup_stage("mapping-framebuffer-without-modeset");
    let mut framebuffer=Framebuffer::open_for_splash(app.rotation)?;
    app.rotation=app.rotation.landscape(framebuffer.layout.width,framebuffer.layout.height);
    framebuffer.rotation=app.rotation;
    let (width,height)=framebuffer.dimensions();
    let mut screen=new_screen(framebuffer.file_clone()?,width,height);
    screen.gpu_scanout_unconfirmed=Path::new(super::GPU_SCANOUT_UNCONFIRMED).is_file();
    if screen.gpu_scanout_unconfirmed {
        return Err(io::Error::other("previous GPU scanout restoration unconfirmed; restart the device before retrying"));
    }
    if options.calibrate_touch||!app.calibrated{app.start_calibration(width,height);}
    app.display=format!("{} {}: {}x{}, stride {}, {} bpp",framebuffer.path,framebuffer.id,
        framebuffer.layout.width,framebuffer.layout.height,framebuffer.layout.stride,framebuffer.layout.bytes_per_pixel*8);
    eprintln!("Diamond UI revision: {UI_REVISION}");
    eprintln!("Diamond touch input: contact-down hotspot; shared J36 keyboard geometry");
    let _=fs::write("/run/diagnostics/dashboard-ui-revision",format!("{UI_REVISION}\n"));
    eprintln!("Diamond {TABLET} UI: {}",app.display);
    eprintln!("Diamond: landscape {}; shared renderer and supervised ARM applications",app.rotation.degrees());
    let assets=Assets::new();
    let started=Instant::now();let mut ready=false;
    let mut frame_clock=FrameClock::new(started);
    startup_stage("preparing-first-frame");
    render(&mut screen,&mut app,&assets,0.,0.);
    startup_stage("waiting-for-boot-presenter-release");
    boot_animation::request_handoff()?;
    let splash_released=true;
    startup_stage("acquiring-dashboard-scanout");
    framebuffer.take_console()?;
    startup_stage("committing-first-frame");
    present_frame(&mut framebuffer,&mut screen,&display_lock,&mut frame_clock,&mut ready,Instant::now(),false)?;
    if !ready {return Err(io::Error::other("initial framebuffer was not committed"));}
    startup_stage("first-frame-committed");
    if let Err(error)=app.debug_usb.open() {eprintln!("Diamond USB Debug: {error}");}
    // Services, radio queries and input probing are not boot-display gates.
    let alert_client=phone_notifications::Client::new();
    let mut wifi_client=native_wifi::Client::new();
    let mut alert_input_blocked=false;
    let mut inputs=input::Input::new(framebuffer.layout.width,framebuffer.layout.height,app.rotation)?;
    if app.calibrated {inputs.set_calibration(app.calibration);}
    eprintln!("Diamond: touch {}; input polls between frames; hardware pages follow vblank",if app.calibrated{"calibration restored"}else{"first-use setup"});
    let (status_tx,status_rx)=mpsc::sync_channel(1);
    thread::spawn(move || {
        let mut gauge=touch_policy::BatteryDisplay::default();
        let mut discovery=usb_ui::Discovery::default();
        loop {
            if let Err(mpsc::TrySendError::Disconnected(_))=status_tx.try_send(Status::read(&mut gauge,&mut discovery)){break;}
            thread::sleep(Duration::from_secs(1));
        }
    });
    let (orientation_tx,orientation_rx)=mpsc::sync_channel(1);
    #[cfg(not(feature = "joinet-j13"))]
    thread::spawn(move || loop {
        if let Err(mpsc::TrySendError::Disconnected(_))=orientation_tx.try_send(orientation::read(Path::new("/sys/bus/iio/devices"))){break;}
        thread::sleep(Duration::from_millis(125));
    });
    #[cfg(feature = "joinet-j13")]
    thread::spawn(move || {
        let mut sensor: Option<joinet::Accelerometer> = None;
        loop {
            let reading = match &sensor {
                Some(input) => input.read(),
                None => joinet::Accelerometer::open().and_then(|input| sensor.insert(input).read()),
            };
            let sample = reading.unwrap_or_else(|error| {
                sensor = None;
                (None, format!("Auto rotation unavailable: {error}"))
            });
            if let Err(mpsc::TrySendError::Disconnected(_)) = orientation_tx.try_send(sample) { break; }
            thread::sleep(Duration::from_millis(if sensor.is_some() { 125 } else { 2000 }));
        }
    });
    let (work,volume_work,result)=action_worker();let mut previous=Instant::now();
    let mut notice_visible=false;
    let mut volume_visual=(false,None);
    let mut last_pressed_visual:Option<Action>=None;
    let mut gpu_pending:Option<(Rotation,mpsc::Receiver<io::Result<super::Gpu>>)>=None;
    let mut gpu_reported=false;
    let gpu_enabled=if BOARD.renderer==Renderer::Framebuffer {
        false
    }else if BOARD.renderer==Renderer::PowerVr {
        Path::new("/opt/diamond/bin/pvr-render").is_file()
    }else{
        !matches!(std::env::var("DIAMOND_ALCATEL_GPU").ok().as_deref(),Some("0"|"off"))
    };
    if J13 {let _=fs::write("/run/diamond-j13-renderer","CPU framebuffer");}
    let policy=if BOARD.renderer==Renderer::Framebuffer {"software-fbdev"} else if !gpu_enabled {"framebuffer-recovery"} else if J13 {"sgx540-preferred"} else {"adreno-preferred"};
    eprintln!("Diamond: renderer policy {policy}");
    let _=fs::write("/run/diagnostics/dashboard-renderer-policy",format!("{policy}\n"));
    let mut volume_poll=started;
    let mut sd_poll=started;
    let mut gpu_retry=started;
    let mut gpu_attempted=false;
    let mut gpu_start_failures=0u8;
    let mut heartbeat=started;
    let mut home_timing=frame_clock::HomeTiming::default();
    let mut sampling=app_bridge::SamplingTiming::default();
    let mut last_poll=started;
    let mut service_peak=frame_clock::ServicePeak::default();
    let (mut max_poll,mut max_service,mut max_render,mut max_submit)=(Duration::ZERO,Duration::ZERO,Duration::ZERO,Duration::ZERO);
    let mut perf_samples=0u64;let mut perf_render=0f64;let mut perf_bytes=0u64;
    let mut ownership_block_reported=false;let mut input_enabled=false;
    let mut standby_light=screen_lock::Backlight::default();
    let mut dim_attempted=false;
    let mut light_retry=started;
    let mut gpu_wait=Duration::ZERO;
    let mut polls=0u32;
    let mut idle_waits=0u32;
    loop {
        // Wake on a completed frame so the prepared frame starts immediately.
        // The wait uses only the time remaining until the next input poll.
        let completion=screen.gpu.as_mut().map(|gpu|gpu.wait_touch(gpu_wait));
        gpu_wait=Duration::ZERO;
        let polled=Instant::now();
        polls+=1;
        max_poll=max_poll.max(polled.duration_since(last_poll));
        last_poll=polled;
        home_timing.observe(polled, app.page==Page::Home && screen.gpu.is_some() &&
            app.screen_lock.view()==screen_lock::View::Awake && app.power_transition.is_none() &&
            !app.vault.active(), matches!(completion,Some(Ok(true))));
        let mut checkpoint=polled;
        if polled.duration_since(heartbeat)>=Duration::from_secs(2) {
            heartbeat=polled;
            {
                let (gaps,late,longest)=home_timing.report();
                let ms=|d:Duration|d.as_secs_f64()*1000.;
                let count=perf_samples.max(1);
                let ui_ticks=frame_clock::process_ticks(std::process::id());
                let renderer_ticks=screen.gpu.as_ref().and_then(|gpu|gpu.child.as_ref())
                    .and_then(|child|frame_clock::process_ticks(child.id()));
                #[cfg(feature = "joinet-j13")]
                let transfer=super::pvr::transfer_report();
                #[cfg(not(feature = "joinet-j13"))]
                let transfer="";
                let report=format!(concat!(
                    "{{\"ui_ticks\":{},\"renderer_ticks\":{},\"polls\":{},\"idle_waits\":{},\"samples\":{},\"mean_render_ms\":{:.2},\"mean_vertex_bytes\":{},\"home_intervals\":{},\"home_over_25ms\":{},\"max_home_gap_ms\":{:.2},",
                    "\"max_poll_ms\":{:.2},\"max_service_ms\":{:.2},\"max_render_ms\":{:.2},\"max_submit_ms\":{:.2},",
                    "\"slowest_service\":\"{}\",\"slowest_service_ms\":{:.2},\"input_scan_ms\":{:.2},",
                    "\"app_reads\":{},\"app_unchanged\":{},\"app_damage_events\":{},\"mean_read_ms\":{:.2},\"max_read_ms\":{:.2}{}}}\n"),
                    serde_json::Value::from(ui_ticks),serde_json::Value::from(renderer_ticks),
                    polls,idle_waits,perf_samples,perf_render/count as f64,perf_bytes/count,gaps,late,longest,
                    ms(max_poll),ms(max_service),ms(max_render),ms(max_submit),
                    service_peak.name,ms(service_peak.duration),ms(inputs.take_scan_duration()),sampling.reads,sampling.unchanged,sampling.damage_events,
                    ms(sampling.total)/sampling.reads.max(1) as f64,ms(sampling.peak),transfer);
                let path=Path::new("/run/diagnostics/dashboard-cpu-timing.json");
                let temporary=path.with_extension("tmp");
                if fs::write(&temporary,report).is_ok(){let _=fs::rename(&temporary,path);}
                polls=0;idle_waits=0;perf_samples=0;perf_render=0.;perf_bytes=0;
                sampling=app_bridge::SamplingTiming::default();
            }
            service_peak=frame_clock::ServicePeak::default();
            max_poll=Duration::ZERO;max_service=Duration::ZERO;max_render=Duration::ZERO;max_submit=Duration::ZERO;
            let diagnostic=Path::new("/run/diagnostics/dashboard-heartbeat");
            let temporary=diagnostic.with_extension("tmp");
            let beat=format!("pid={} uptime_ms={} frames={} submitted={} page={:?} screen={:?} gpu={} gpu_queued={} gpu_starting={} retiring={} scanout_unconfirmed={} input_enabled={}\n",
                std::process::id(),polled.duration_since(started).as_millis(),
                frame_clock.completed_frames(),frame_clock.submitted_frames(),app.page,app.screen_lock.view(),
                screen.gpu.is_some(),screen.gpu.as_ref().map_or(0,|g|g.frames_before_next_touch()),gpu_pending.is_some(),
                screen.retiring.is_some(),screen.gpu_scanout_unconfirmed,input_enabled);
            // The eMMC recorder may read concurrently; never expose a
            // half-written sample or replace the last good sample on error.
            if fs::write(&temporary,beat).is_ok(){let _=fs::rename(&temporary,diagnostic);}
        }
        service_peak.record(&mut checkpoint,"heartbeat",Instant::now());
        // Completion must be polled even on a static page, and must not
        // discard changes that arrived while the preceding frame was queued.
        match completion {
            Some(Ok(true))=>{
                if J13 && !gpu_reported {
                    gpu_reported=true;
                    let _=fs::write("/run/diamond-j13-renderer","SGX540 GLES2 frame completed");
                }
                frame_clock.completed();
            },
            Some(Err(error))=>{
                if J13 {gpu_reported=false;let _=fs::write("/run/diamond-j13-renderer",format!("CPU fallback ({error})"));}
                eprintln!("Diamond: GPU completion failed: {error}");
                screen.gpu_failed=true;screen.retire_gpu();
                frame_clock.hardware_pacing(false);frame_clock.invalidate();
            },
            _=>{},
        }
        if app.screen_lock.acknowledge(frame_clock.completed_frames())&&app.screen_lock.view()==screen_lock::View::Awake {
            inputs.discard_pending_contacts();
        }
        android_session.update(polled,super::AndroidSession {
            interactive:app.screen_lock.view()!=screen_lock::View::Dark,
            locked:app.screen_lock.view()!=screen_lock::View::Awake,
            passcode:app.passcode_lock, alerts:app.alerts.mode()==super::phone_notifications::Mode::Alert,
        });
        if app.screen_lock.tick(polled){app.vault.cancel_check();frame_clock.invalidate();}
        if updates.poll(app.status.radio.wifi_connected && !app.status.reduced_background,polled){
            app.cancel_gestures();
            frame_clock.invalidate();
        }
        if alert_client.poll(&mut app.alerts,polled){frame_clock.invalidate();}
        let arrival=app.alerts.take_arrival() || (updates.visible() && updates.lock_preview()!=previous_update);
        previous_update=updates.lock_preview();
        if arrival && app.screen_lock.captures_input() {
            app.screen_lock.activity(polled);
            frame_clock.invalidate();
        }
        if wifi_client.poll(&mut app.wifi,polled,app.page==Page::Wifi && !app.screen_lock.captures_input()){
            frame_clock.invalidate();
        }
        if app.phone_capable&&app.device_identity.poll(app.page==Page::Device,polled){frame_clock.invalidate();}
        if (app.alerts.modal() || updates.visible() && show_update(&app))&&!alert_input_blocked {
            app.gesture=None;app.edge_gesture=None;app.notice_touch=None;
            let commands=app.pointer.touch(Touch::Cancel,polled);app.send(commands);
            let commands=app.gamepad.update(&[],screen.width as i32,screen.height as i32);app.send(commands);
            let commands=app.physical.commands(false);app.send(commands);
            alert_input_blocked=true;
        }
        if screen.gpu_scanout_unconfirmed&&!ownership_block_reported {
            eprintln!("Diamond: display ownership unconfirmed; preserving input orientation and inhibiting target actions. USB diagnostics/reboot remain available.");
            ownership_block_reported=true;
        }
        // Xvfb applications are composited by the current dashboard owner.
        // Only actual display failures or orientation changes retire it.
        let was_retiring=screen.retiring.is_some();
        let _=screen.gpu_released();
        if let Some((rotation,receiver))=&gpu_pending {
            match receiver.try_recv() {
                Ok(Ok(gpu))=>{
                    if *rotation==app.rotation&&*rotation==framebuffer.rotation
                        &&splash_released&&!screen.gpu_scanout_unconfirmed&&app.power_transition.is_none() {
                        framebuffer.gpu_rotation=*rotation;
                        screen.gpu=Some(gpu);gpu_start_failures=0;frame_clock.hardware_pacing(true);frame_clock.invalidate();
                        eprintln!("Diamond dashboard: {} renderer active",if J13 {"PowerVR SGX540 GLES2"} else {"Adreno EGL/GBM/KMS"});
                    }else{screen.retiring=gpu.retire();}
                    gpu_pending=None;
                },
                Ok(Err(error))=>{
                    if J13 {let _=fs::write("/run/diamond-j13-renderer",format!("CPU fallback ({error})"));}
                    eprintln!("Diamond dashboard: GPU not ready ({error}); CPU remains available");
                    gpu_pending=None;framebuffer.invalidate();frame_clock.invalidate();gpu_start_failures=gpu_start_failures.saturating_add(1);
                    gpu_attempted=gpu_start_failures>=3;gpu_retry=polled+Duration::from_secs(5*u64::from(gpu_start_failures));
                },
                Err(mpsc::TryRecvError::Disconnected)=>{gpu_pending=None;framebuffer.invalidate();frame_clock.invalidate();gpu_start_failures=gpu_start_failures.saturating_add(1);
                    gpu_attempted=gpu_start_failures>=3;gpu_retry=polled+Duration::from_secs(5*u64::from(gpu_start_failures));},
                Err(mpsc::TryRecvError::Empty)=>{},
            }
        }
        // Re-evaluate after a stale initialization result may have entered
        // retirement. A cached true value could create two DRM owners.
        let had_retiring_owner=was_retiring||screen.retiring.is_some();
        let gpu_released=screen.gpu_released();
        if had_retiring_owner&&gpu_released&&!screen.gpu_scanout_unconfirmed {
            if screen.gpu_failed {
                // A confirmed restore permits another attempt. Keep a cooldown
                // so a failing GPU cannot starve the usable CPU dashboard.
                screen.gpu_failed=false;gpu_retry=polled+Duration::from_secs(10);
            }
            gpu_attempted=false;
        }
        if gpu_enabled&&!gpu_attempted&&ready&&splash_released&&app.rotation==framebuffer.rotation&&!framebuffer.turning()
            &&app.power_transition.is_none()
            &&screen.gpu.is_none()&&!screen.gpu_failed&&!screen.gpu_scanout_unconfirmed&&gpu_released
            &&gpu_pending.is_none()&&polled>=gpu_retry&&Path::new("/run/diamond-gpu-firmware-ready").is_file() {
            gpu_attempted=true;
            let(tx,rx)=mpsc::sync_channel(1);let rotation=app.rotation;
            let(width,height)=(screen.width,screen.height);
            thread::spawn(move||{let _=tx.send(super::Gpu::open_touch(width,height,rotation.degrees(),"dashboard"));});
            gpu_pending=Some((rotation,rx));
        }
        service_peak.record(&mut checkpoint,"display",Instant::now());
        while let Ok(mut status)=status_rx.try_recv(){
            if let Some(level)=status.volume {
                if let Some(gain)=restore_gain.take().filter(|&gain|gain!=level.gain) {
                    let _=volume_work.send(Work::Volume(gain));
                }
            }
            // An uptime tick is visible only on Device. Keep unchanged apps
            // and static pages asleep while the input loop remains responsive.
            if status.changed_on(app.page,&app.status) {
                frame_clock.invalidate();
            }
            status.orientation=app.status.orientation.clone();
            if dim_attempted {
                status.brightness=app.status.brightness;
                status.backlight=app.status.backlight.clone();
            }
            if !app.phone_capable && Path::new("/run/diamond-modem-present").is_file() {
                app.phone_capable=true;
                app.carousel=app.selected_slot() as f32;
                app.cancel_gestures();
            }
            app.status=status;
        }
        service_peak.record(&mut checkpoint,"status",Instant::now());
        let usb_before=app.usb.active();
        let use_vault=BOARD.usb!=Usb::None && app.page!=Page::Calibration && app.session.is_none() && app.power_transition.is_none()
            && (!J13 || vault_storage);
        let before=app.vault.interaction();
        if (use_vault || app.vault.checking()) && app.vault.poll(screen.width,screen.height) {
            if before!=app.vault.interaction() {
                app.cancel_gestures();
                inputs.discard_pending_contacts();
            }
            frame_clock.invalidate();
        }
        if let Some((purpose,result))=app.vault.take_result() {
            match (purpose,result) {
                (Purpose::Resume,Reply::Ok)=>app.screen_lock.unlock(polled),
                (Purpose::Disable,Reply::Ok) if !app.screen_lock.captures_input()=>app.set_passcode_lock(false),
                (Purpose::Resume,Reply::Unavailable)=>app.lock_error=true,
                (Purpose::Disable,Reply::Unavailable)=>app.notice("Passcode unavailable. Try again."),
                _=>{}
            }
            inputs.discard_pending_contacts();
            frame_clock.invalidate();
        }
        let vault_visible=app.vault.checking() || use_vault && app.vault.active();
        let can_open=!vault_visible && !matches!(app.page,Page::Power|Page::Calibration)&&app.power_transition.is_none()&&!app.busy&&!app.screen_lock.captures_input()&&!app.debug_usb.active();
        let usb_change=app.usb.poll(polled,can_open,&app.status.usb);
        if usb_change.changed {
            if app.usb.active()&&!usb_before {
                app.release_input(screen.width as i32,screen.height as i32);
                inputs.discard_pending_contacts();
            }
            if let Some(notice)=usb_change.notice{app.notice(notice);}
            volume_poll=polled;
            frame_clock.invalidate();
        }
        if polled>=sd_poll {
            sd_poll=polled+Duration::from_millis(500);
            let (changed,result)=app.sd_prompt.poll();
            if changed || result.is_some() {
                if app.show_sd_prompt(){app.cancel_gestures();}
                if let Some(message)=result {app.notice(message);}
                frame_clock.invalidate();
            }
        }
        if matches!(app.page,Page::Files(FileKind::Storage|FileKind::Media)) && polled>=volume_poll {
            volume_poll=polled+Duration::from_millis(500);
            let volumes=volumes::Volumes::read(app.usb.mode=="pc");
            if volumes!=app.volumes && !Path::new("/run/diamond-sd-switching").exists() {
                let changed_card=app.volumes.card.as_deref().and_then(|v|v.split_whitespace().next())
                    !=volumes.card.as_deref().and_then(|v|v.split_whitespace().next());
                app.volumes=volumes;
                if changed_card {app.files_scroll=0;}
                app.cancel_gestures();
                app.refresh_files();
                app.files_scroll=app.files_scroll.min(app.files.len().saturating_sub(1));
                frame_clock.invalidate();
            }
        }
        if app.page==Page::Files(FileKind::Media) {
            if let Some(scan)=&app.media_scan {
                match scan.files.try_recv() {
                    Ok(files)=>{app.media_catalog=files;app.filter_media(app.media_filter);app.media_scan=None;frame_clock.invalidate();}
                    Err(mpsc::TryRecvError::Disconnected)=>{app.media_scan=None;frame_clock.invalidate();}
                    Err(mpsc::TryRecvError::Empty)=>{}
                }
            }
        }
        if app.page==Page::Home {app.media_scan=None;app.media_catalog.clear();}
        let mut debug=std::mem::take(&mut app.debug_usb);
        let before=debug.active();
        if debug.poll(&mut app,polled,screen.width,screen.height) {
            if debug.active()&&!before {inputs.discard_pending_contacts();app.release_input(screen.width as i32,screen.height as i32);}
            frame_clock.invalidate();
        }
        app.debug_usb=debug;
        service_peak.record(&mut checkpoint,"usb_storage",Instant::now());
        while let Ok((side,description))=orientation_rx.try_recv(){
            if app.status.orientation!=description {app.status.orientation=description;if app.page==Page::Device{frame_clock.invalidate();}}
            let layout = &framebuffer.layout;
            let landscape_panel = app.rotation.landscape(layout.width,layout.height) == app.rotation;
            if app.power_transition.is_none()&&!app.screen_lock.captures_input()&&ready&&splash_released&&app.auto_rotate&&app.calibration_guide.is_none()&&landscape_panel&&!framebuffer.turning()&&app.rotation==framebuffer.rotation {
                if let Some(rotation)=app.orientation_stability.sample(side,app.rotation,Instant::now()) {
                    app.rotate_to(rotation,screen.width as i32,screen.height as i32);
                }
            }else{app.orientation_stability.reset();}
        }
        while let Ok((kind,result))=result.try_recv(){
            // Persist successful user changes only. Polling, lock-screen
            // dimming and failed mixer operations never overwrite them.
            if result.is_ok() {
                let changed=match kind {
                    Work::Brightness(value)=>app.saved_brightness.replace(value)!=Some(value),
                    Work::Volume(gain)=>app.saved_gain.replace(gain)!=Some(gain),
                    _=>false,
                };
                if changed {
                    if let Err(error)=save_preferences(&app){eprintln!("Diamond: saving levels: {error}");}
                }
            }
            if let Work::Volume(gain)=kind {
                frame_clock.invalidate();
                let success=result.is_ok();
                app.volume.complete(gain,success,Instant::now());
                app.status.volume=if success{Some(volume_control::Level{gain,muted:false})}else{None};
                if let Err(error)=result{eprintln!("Diamond: volume: {error}");}
            }else{
                frame_clock.invalidate();app.busy=false;
                if matches!(kind,Work::Target(_)) {
                    app.power_transition=None;
                    app.pending_system=None;
                    // A returned target helper is a failure, not completion.
                    // Restore navigation after the owned application is reaped.
                    if app.session.is_none() {
                        if app.page==Page::Power {
                            app.page=if matches!(app.power_return,Page::Application(_)){app.app_return}else{app.power_return};
                        }
                        app.closing_to=None;
                    }
                }
                match result {Ok(message)=>app.notice(message),Err(error)=>{eprintln!("Diamond: {error}");app.notice(error);}}
            }
        }
        let before=(app.page,app.session.as_ref().map(|s|(s.ready(),s.closing())));
        app.poll_session(screen.width,screen.height);
        // A swipe during startup can park the process before its first XWD
        // frame. Take that frame once, without polling a parked display.
        if app.parked_app.is_some() && before.1==Some((false,false))
            && app.session.as_ref().is_some_and(|s|s.ready()&&!s.closing()) {app.freeze_app();}
        if before!=(app.page,app.session.as_ref().map(|s|(s.ready(),s.closing()))){frame_clock.invalidate();}
        if app.pending_system.is_some()&&(app.session.is_some()|| !app.retiring_apps.is_empty())&&app.power_transition.as_ref().is_some_and(|p|p.began.elapsed()>=Duration::from_secs(15)) {
            app.pending_system=None;app.power_transition=None;app.busy=false;
            app.notice("Power action cancelled: foreground application has not stopped.");
            frame_clock.invalidate();
        }
        if app.session.is_none()&&app.retiring_apps.is_empty()&&app.pending_system.is_some() {
            let handoff=app.power_transition.as_ref().map_or(PowerHandoff::Ready,|transition|
                transition.handoff(polled,frame_clock.completed_frames(),screen.gpu.is_some(),
                                   screen.retiring.is_some(),gpu_pending.is_some()));
            match handoff {
                PowerHandoff::RetireRenderer=>{
                    let transition=app.power_transition.as_ref().unwrap();
                    if let Err(error)=display_lock.acquire().and_then(|_guard|
                        transition.prepare_restore(&mut screen,&mut framebuffer,Instant::now())) {
                        eprintln!("Diamond: cannot prepare power spinner for display handoff: {error}");
                    }
                    screen.retire_gpu();frame_clock.hardware_pacing(false);frame_clock.invalidate();
                },
                PowerHandoff::CancelUnreleasedRenderer=>{
                    eprintln!("Diamond: power request cancelled before kernel handoff; display worker still owns scanout");
                    app.pending_system=None;app.power_transition=None;app.busy=false;
                    app.notice("Power action cancelled: display worker has not stopped. Use the USB console to diagnose.");
                    frame_clock.invalidate();
                },
                PowerHandoff::Ready=>{
                    if let Some(target)=app.pending_system.take(){
                        eprintln!("Diamond: display worker released; dispatching {target}");
                        work.send(Work::Target(target)).map_err(|_|io::Error::other("system worker stopped"))?;
                    }
                },
                PowerHandoff::Wait=>{},
            }
        }
        inputs.set_calibration_capture(app.page==Page::Calibration);
        inputs.set_calibration(app.calibration);
        if synchronize_landscape(&mut app,&mut framebuffer,&mut inputs,&mut screen,&assets,&display_lock,&mut frame_clock,&mut ready,gpu_pending.is_some(),splash_released)? {previous=Instant::now();}
        if had_retiring_owner&&gpu_released&&splash_released&&!screen.gpu_scanout_unconfirmed
            &&app.rotation==framebuffer.rotation&&screen.gpu.is_none() {
            framebuffer.invalidate();
            // App/CPU fallback also needs its complete prepared frame visible
            // before a tap can act on the newly exposed application controls.
            render(&mut screen,&mut app,&assets,0.,0.);
            present_frame(&mut framebuffer,&mut screen,&display_lock,&mut frame_clock,&mut ready,Instant::now(),gpu_pending.is_some())?;
        }
        let accept_actions=accepts_display_input(ready,splash_released,app.rotation,framebuffer.rotation,
            screen.retiring.is_some(),screen.gpu_scanout_unconfirmed)&&!framebuffer.turning();
        if input_enabled!=accept_actions {
            inputs.discard_pending_contacts();app.cancel_gestures();
            if let Some(guide)=&mut app.calibration_guide {let _=guide.touch_raw(Touch::Cancel);}
            let commands=app.pointer.touch(Touch::Cancel,Instant::now());app.send(commands);
            let commands=app.gamepad.update(&[],screen.width as i32,screen.height as i32);app.send(commands);
            input_enabled=accept_actions;
        }
        service_peak.record(&mut checkpoint,"session",Instant::now());
        let mut calibration_transition=false;
        let mut events:std::collections::VecDeque<_>=inputs.poll().into();
        service_peak.record(&mut checkpoint,"input",Instant::now());
        let connected=inputs.controller_connected();
        if app.controller_available!=connected{
            app.controller_available=connected;app.alerts.set_controller(connected);frame_clock.invalidate();
            if connected&&app.gamepad.visible&&!app.gamepad.xbox{app.gamepad.visible=false;let commands=app.gamepad.update(&[],screen.width as i32,screen.height as i32);app.send(commands);}
        }
        let touch_available=inputs.touch_connected();
        if app.touch_available!=touch_available{
            app.touch_available=touch_available;
            frame_clock.invalidate();
        }
        if !app.screen_lock.captures_input()&&app.sync_xbox_controls(polled,screen.width as i32,screen.height as i32) {
            inputs.discard_pending_contacts();
            events.retain(|event|!matches!(event,Event::Touch(_)));
            frame_clock.invalidate();
        }
        while let Some(event)=events.pop_front(){
            if VIRTUAL && matches!(event, Event::Touch(Touch::Down(..))) && std::env::var_os("DIAMOND_SMOKE").is_some() {
                eprintln!("DIAMOND TOUCH down");
            }
            // The X server owns an active app drag. Repainting the identical
            // texture for each raw motion can queue two stale frames ahead of
            // its actual scroll. The pixel sampler invalidates on a change.
            let app_motion=J13 && screen.gpu.is_some() && matches!(event,Event::Touch(Touch::Move(..)))
                && matches!(app.page,Page::Application(_)) && app.pointer.active()
                && !app.screen_lock.captures_input() && !app.gamepad.visible
                && !app.usb.active() && !app.debug_usb.active() && !alert_input_blocked;
            if !app_motion {frame_clock.invalidate();}
            if app.screen_lock.captures_input() {
                let now=Instant::now();
                let previous=app.screen_lock.view();
                match event {
                    Event::Power(true) if app.vault.checking()=>{
                        app.vault.cancel_check();
                        app.screen_lock.lock(now);
                    }
                    Event::Power(true) if !dim_attempted || previous==screen_lock::View::Dark=>app.screen_lock.power(now),
                    Event::Touch(touch) if app.vault.checking()=>{
                        app.screen_lock.activity(now);
                        match touch {
                            Touch::Down(x,y) if accept_actions && !dim_attempted=>app.vault.touch(true,x,y),
                            Touch::Up(x,y) if accept_actions && !dim_attempted=>app.vault.touch(false,x,y),
                            Touch::Move(..)=>{},
                            _=>app.vault.touch(true,-1,-1),
                        }
                    }
                    Event::Touch(touch)=>app.screen_lock.touch(touch,screen.height as i32,accept_actions&&!dim_attempted,now),
                    Event::Key(_)=>app.screen_lock.activity(now),
                    Event::Controller(report)=>{
                        let keys=app.physical.report(report);
                        let neutral=app.physical.commands(false);
                        app.send(neutral);
                        if !keys.is_empty(){app.screen_lock.activity(now);}
                    },
                    _=>{},
                }
                inputs.take_contact_frames();
                if app.screen_lock.take_request() {
                    app.lock_error=false;
                    app.lock_private |= app.passcode_lock && native_panel::enrolled();
                    if app.lock_private {
                        app.vault.verify(Purpose::Resume,screen.width,screen.height);
                    } else {app.screen_lock.unlock(now);}
                }
                if previous!=screen_lock::View::Awake&&app.screen_lock.view()==screen_lock::View::Awake {
                    inputs.discard_pending_contacts();
                    for remaining in events.drain(..) {
                        if let Event::Controller(report)=remaining {app.physical.report(report);}
                    }
                    let neutral=app.physical.commands(false);
                    app.send(neutral);
                    break;
                }
                continue;
            }
            let pad_was_visible=app.gamepad.visible;
            if let Event::Controller(report)=event{
                let was_selecting=app.physical.selecting();
                let mut keys=app.physical.report(report);
                if was_selecting&&!app.physical.selecting(){app.release_selection();}
                let game=!app.usb.active()&&matches!(app.page,Page::Application("games"|"xbox"))&&app.session.as_ref().is_some_and(|session|session.ready()&&!session.closing());
                let commands=app.physical.commands(game&&accept_actions&&!alert_input_blocked&&!app.busy&&!keys.contains(&0x13c));app.send(commands);
                if game&&!alert_input_blocked{keys.retain(|key|*key==0x13c);}
                for key in keys.into_iter().rev(){events.push_front(Event::Key(key));}
                continue;
            }
            // System controls get first refusal over every awake surface.
            // Never forward a Power gesture to a modal or app underneath.
            if let Some(action)=app.system_input(event,screen.width as i32,screen.height as i32,accept_actions) {
                let was_power=app.page==Page::Power;
                if let Some(action)=action {dispatch(&mut app,action,screen.width,screen.height,&work)?;}
                if was_power || app.page==Page::Power || app.screen_lock.captures_input() {
                    inputs.take_contact_frames();
                    if was_power!=(app.page==Page::Power) || app.screen_lock.captures_input() {
                        inputs.discard_pending_contacts();
                        events.retain(|e|!matches!(e,Event::Touch(_)));
                    }
                }
                continue;
            }
            if !accept_actions || app.busy {continue;}
            if updates.visible() && show_update(&app) {
                match event {
                    Event::Key(key)=>updates.key(key),
                    Event::Touch(touch)=>{
                        let (phase,x,y)=match touch{Touch::Down(x,y)=>(0,x,y),Touch::Move(x,y)=>(1,x,y),Touch::Up(x,y)=>(2,x,y),Touch::Cancel=>(3,0,0)};
                        updates.touch(phase,x,y,screen.width as i32,screen.height as i32)
                    }
                    _=>{},
                }
                continue;
            }
            if !app.vault.checking()&&app.page!=Page::Calibration&&!alert_input_blocked {
                if let Event::Touch(Touch::Down(x,y))=event {
                    if app.alerts.touch(0,x,y,screen.width as i32,screen.height as i32,Instant::now()) {
                        app.cancel_gestures();
                        let commands=app.pointer.touch(Touch::Cancel,Instant::now());app.send(commands);
                        let commands=app.gamepad.update(&[],screen.width as i32,screen.height as i32);app.send(commands);
                        alert_input_blocked=true;continue;
                    }
                }
            }
            if !app.vault.checking()&&app.page!=Page::Calibration&&alert_input_blocked {
                match event {
                    Event::Touch(touch)=>{
                        let(phase,x,y)=match touch{Touch::Down(x,y)=>(0,x,y),Touch::Move(x,y)=>(1,x,y),Touch::Up(x,y)=>(2,x,y),Touch::Cancel=>(3,0,0)};
                        app.alerts.touch(phase,x,y,screen.width as i32,screen.height as i32,Instant::now());continue;
                    },
                    Event::Key(key) if !matches!(key,114|115)=>{app.alerts.key(key,Instant::now());continue;},
                    _=>{},
                }
            }
            if vault_visible {
                if let Event::Touch(touch)=event {
                    app.screen_lock.activity(Instant::now());
                    if let Some(action)=app.edge_touch(if accept_actions {touch} else {Touch::Cancel},screen.width as i32,screen.height as i32) {
                        if matches!(action,Some(Action::GestureBack)) {app.vault.back();}
                    } else {match touch {
                        Touch::Down(x,y) if accept_actions=>app.vault.touch(true,x,y),
                        Touch::Up(x,y) if accept_actions=>app.vault.touch(false,x,y),
                        Touch::Move(..) if accept_actions=>{},
                        _=>app.vault.touch(true,-1,-1),
                    }}
                    frame_clock.invalidate();
                } else if matches!(event,Event::Key(1|158|0x131)) && accept_actions {
                    app.vault.back();
                }
                continue;
            }
            if app.show_sd_prompt() {
                if app.sd_prompt.event(event,screen.width as i32,screen.height as i32) {
                    if app.sd_prompt.send().is_err() {
                        app.sd_prompt.reopen();
                        app.notice("SD card changed or unavailable. Setup cancelled.");
                    }
                }
                inputs.take_contact_frames();
                frame_clock.invalidate();
                continue;
            }
            if app.debug_usb.active()&&!matches!(event,Event::Power(_)|Event::Key(116)) {
                app.debug_usb.event(&event,screen.width as i32,screen.height as i32);
                continue;
            }
            if app.usb.active()&&app.page!=Page::Calibration{
                if let Err(error)=app.usb.event(&event,screen.width as i32,screen.height as i32){
                    app.notice(format!("USB mode request failed: {error}"));
                }
                if !app.usb.active() {
                    inputs.discard_pending_contacts();
                    events.retain(|e|!matches!(e,Event::Touch(_)));
                }
                continue;
            }
            if let Event::Touch(touch)=event {
                let now=Instant::now();
                if let Some(rect)=app.notice_touch {
                    match touch {
                        Touch::Up(x,y)=>{app.notice_touch=None;if rect.contains(x,y){app.dismiss_notice(now);}},
                        Touch::Cancel=>app.notice_touch=None,
                        _=>{},
                    }
                    continue;
                }
                if let Touch::Down(x,y)=touch {
                    if let Some(rect)=app.notice_rect(screen.width as i32,now).filter(|r|r.contains(x,y)) {
                        app.notice_touch=Some(rect);app.cancel_gestures();
                        let commands=app.pointer.touch(Touch::Cancel,now);app.send(commands);
                        let commands=app.gamepad.update(&[],screen.width as i32,screen.height as i32);app.send(commands);
                        inputs.take_contact_frames();continue;
                    }
                }
            }
            let was_calibrating=app.page==Page::Calibration;let event_rotation=app.rotation;
            let was_parked=app.parked_app.is_some();
            if let Event::Touch(touch)=event {
                if let Some(action)=app.edge_touch(touch,screen.width as i32,screen.height as i32) {
                    inputs.take_contact_frames();
                    if let Some(action)=action {
                        dispatch(&mut app,action,screen.width,screen.height,&work)?;
                        if was_parked!=app.parked_app.is_some(){
                            inputs.discard_pending_contacts();
                            break;
                        }
                    }
                    continue;
                }
                if app.app_touch(touch,screen.width as i32,screen.height as i32){continue;}
            }
            if let Some(action)=app.input(event,screen.width as i32,screen.height as i32){dispatch(&mut app,action,screen.width,screen.height,&work)?;}
            if app.screen_lock.captures_input(){inputs.discard_pending_contacts();break;}
            // Contacts used to enter or leave the dashboard belong only to the
            // old view. Do not replay them as application mouse/gamepad input.
            if was_parked!=app.parked_app.is_some()||pad_was_visible!=app.gamepad.visible{
                inputs.discard_pending_contacts();
                break;
            }
            // Events already decoded in this batch use the old transform. Do
            // not replay them into controls after calibration starts/finishes.
            if was_calibrating!=(app.page==Page::Calibration){calibration_transition=true;break;}
            if event_rotation!=app.rotation{break;}
        }
        if calibration_transition {
            // Commit the guide/dashboard transition before the next poll can
            // use its new raw/mapped event basis. No extra touch is consumed.
            inputs.set_calibration_capture(app.page==Page::Calibration);inputs.set_calibration(app.calibration);
            render(&mut screen,&mut app,&assets,0.,0.);
            present_frame(&mut framebuffer,&mut screen,&display_lock,&mut frame_clock,&mut ready,Instant::now(),gpu_pending.is_some())?;
            previous=Instant::now();
        }
        if let Some(action)=app.power_tick(Instant::now()){frame_clock.invalidate();dispatch(&mut app,action,screen.width,screen.height,&work)?;}
        if synchronize_landscape(&mut app,&mut framebuffer,&mut inputs,&mut screen,&assets,&display_lock,&mut frame_clock,&mut ready,gpu_pending.is_some(),splash_released)? {previous=Instant::now();}
        let accept_actions=accepts_display_input(ready,splash_released,app.rotation,framebuffer.rotation,
            screen.retiring.is_some(),screen.gpu_scanout_unconfirmed)&&!framebuffer.turning();
        if app.usb.active() {
            let allowed=accept_actions&&!app.screen_lock.captures_input()&&!alert_input_blocked&&!app.busy&&app.power_transition.is_none()&&app.page!=Page::Calibration&&app.page!=Page::Power;
            let frames=inputs.take_contact_frames();
            if allowed {
                for contacts in frames {if app.usb.contacts(&contacts,screen.width as i32,screen.height as i32){frame_clock.invalidate();}}
                if app.usb.contacts(&inputs.contacts(),screen.width as i32,screen.height as i32){frame_clock.invalidate();}
            }else{if app.usb.contacts(&[],screen.width as i32,screen.height as i32){frame_clock.invalidate();}}
            app.usb.publish_pad(Instant::now());
        }
        if !app.usb.active()&&accept_actions&&!app.screen_lock.captures_input()&&!alert_input_blocked&&app.notice_touch.is_none()&&app.edge_gesture.is_none()&&matches!(app.page,Page::Application(_))&&app.flow.showing_app() {
            let commands=app.pointer.tick(Instant::now());app.send(commands);
            for contacts in inputs.take_contact_frames(){
                let commands=app.gamepad.update(&contacts,screen.width as i32,screen.height as i32);app.send(commands);
            }
            let commands=app.gamepad.update(&inputs.contacts(),screen.width as i32,screen.height as i32);app.send(commands);
        }
        if !app.flow.showing_app()||app.parked_app.is_some()||app.notice_touch.is_some()||app.edge_gesture.is_some(){inputs.take_contact_frames();}
        if inputs.contacts().is_empty(){app.notice_touch=None;}
        if alert_input_blocked {
            inputs.take_contact_frames();
            if !app.alerts.modal()&&!(updates.visible()&&show_update(&app))&&inputs.contacts().is_empty(){alert_input_blocked=false;}
        }
        if !updates.visible() || !show_update(&app) || app.sd_prompt.busy() || !accept_actions {
            update_frame=None;
        }
        let presented=update_frame.is_some_and(|(revision,prior)|revision==updates.revision() && frame_clock.completed_frames()>prior);
        if updates.take_restart(Instant::now(),presented) {
            app.page=Page::Power;
            dispatch(&mut app,Action::Reboot,screen.width,screen.height,&work)?;
            frame_clock.invalidate();
        }
        service_peak.record(&mut checkpoint,"events",Instant::now());
        if app.touch!=inputs.description{app.touch=inputs.description.clone();frame_clock.invalidate();}
        let now=Instant::now();
        // Drain all input events first. At most one mixer transaction is in
        // flight, and any burst of presses becomes the latest absolute target.
        if app.power_transition.is_none(){if let Some(gain)=app.volume.next(){
            if volume_work.send(Work::Volume(gain)).is_err(){app.volume.complete(gain,false,now);}
        }}
        let volume_now=app.volume.visible(now)&&app.page!=Page::Calibration;
        let visual=(volume_now,if volume_now{app.volume.displayed(app.status.volume,now)}else{None});
        if visual!=volume_visual{volume_visual=visual;frame_clock.invalidate();}
        let archive=app.archives.poll(now);
        if archive.changed {frame_clock.invalidate();}
        if app.page==Page::Files(FileKind::Storage)&&archive.refresh_directory.as_ref()==Some(&app.file_directory){
            // A list refresh changes row indices; don't carry a pending
            // touch release across that rebuild and activate another row.
            app.cancel_gestures();
            app.refresh_files();
        }
        if app.advance_notice(now){frame_clock.invalidate();}
        let visible=app.busy||now<app.notice_until;
        if visible!=notice_visible{notice_visible=visible;frame_clock.invalidate();}
        let pressed_now=app.pressed_action();
        if pressed_now!=last_pressed_visual {last_pressed_visual=pressed_now;frame_clock.invalidate();}
        if app.screen_lock.view()==screen_lock::View::Dark {
            if !dim_attempted {
                dim_attempted=true;
                if let Err(error)=standby_light.dim(Path::new("/sys/class")){eprintln!("Diamond: screen dim unavailable: {error}");}
            }
        }else if dim_attempted&&now>=light_retry&&app.screen_lock.may_restore_light(now){
            match standby_light.restore(){
                Ok(())=>dim_attempted=false,
                Err(error)=>{
                    eprintln!("Diamond: screen light restore failed; will retry: {error}");
                    light_retry=now+Duration::from_secs(1);
                },
            }
        }
        // Status polls still run while locked. Avoid waking SGX to paint
        // the same black frame once the panel has acknowledged it.
        let can_present=(!app.screen_lock.dark_frame_visible() || app.power_transition.is_some())
            && screen.retiring.is_none()&&!screen.gpu_scanout_unconfirmed&&app.rotation==framebuffer.rotation
            &&!screen.gpu.as_ref().is_some_and(|gpu|!gpu.can_prepare_touch());
        let app_visible=!vault_visible&&!app.screen_lock.captures_input();
        let stream=app_visible&&matches!(app.page,Page::Application(_))&&app.session.is_some();
        // Keep watching Xvfb on an idle app without submitting a duplicate
        // display frame. UI invalidations and overlay animations still draw.
        let stream=if stream && can_present && app.power_transition.is_none() {
            match &mut app.session {
                Some(session) if session.fills_content(screen.width,screen.height,APP_TOP as usize) => {
                    let changed=session.monitor_app(now,&mut sampling,app.status.reduced_background).unwrap_or_else(|error| {
                        session.fail(format!("Application frame: {error}"));
                        true
                    });
                    // The reader may deliver a single update before the next
                    // software deadline. Keep it queued until presentation.
                    if changed {frame_clock.invalidate();}
                    changed
                },
                _ => stream,
            }
        } else {
            if app.parked_app.is_some() || app.screen_lock.captures_input() {
                if let Some(session)=&mut app.session {session.pause_reader();}
            }
            stream
        };
        if app_visible && matches!(app.page,Page::Application(_)) && app.power_transition.is_none() {
            if let Some(show)=app.session.as_mut().and_then(|session| session.take_keyboard_request()) {
                if show != app.keyboard.visible {
                    dispatch(&mut app,Action::Keyboard,screen.width,screen.height,&work)?;
                    frame_clock.invalidate();
                }
            }
        }
        service_peak.record(&mut checkpoint,"overlays",Instant::now());
        max_service=max_service.max(polled.elapsed());
        let animated=framebuffer.turning()||app_visible&&app.animating(now)||stream||updates.counting_down();
        if frame_clock.due_if_visible(now,animated,can_present) {
            let delta=now.duration_since(previous).as_secs_f32().min(0.2);previous=now;
            let render_started=Instant::now();
            if let Some(transition)=&mut app.power_transition {
                if transition.submitted_after.is_none(){
                    // A prepared power frame must not be confused with the
                    // acknowledgment of an earlier ordinary dashboard frame.
                    let earlier=screen.gpu.as_ref().map_or(0,|gpu|gpu.frames_before_next_touch());
                    transition.submitted_after=Some(frame_clock.completed_frames().saturating_add(earlier));
                }
            }
            let showing=updates.visible() && show_update(&app);
            let update=(showing || app.screen_lock.view()==screen_lock::View::Peek).then_some(&updates);
            render_frame(&mut screen,&mut app,&assets,started.elapsed().as_secs_f32(),delta,vault_visible,update);
            perf_samples+=1;
            let rendered=render_started.elapsed();
            perf_render+=rendered.as_secs_f64()*1000.;
            max_render=max_render.max(rendered);
            perf_bytes+=screen.gpu.as_ref().map_or(0,|gpu|gpu.vertices.len() as u64);
            let submitted=frame_clock.submitted_frames();
            let before=frame_clock.completed_frames().saturating_add(
                screen.gpu.as_ref().map_or(0,|gpu|gpu.frames_before_next_touch()));
            let submitting=Instant::now();
            present_frame(&mut framebuffer,&mut screen,&display_lock,&mut frame_clock,&mut ready,now,gpu_pending.is_some())?;
            max_submit=max_submit.max(submitting.elapsed());
            if gpu_pending.is_none()&&frame_clock.submitted_frames()!=submitted {
                app.screen_lock.submitted(before);
                if showing && update_frame.is_none_or(|(rev,_)|rev!=updates.revision()) {
                    update_frame=Some((updates.revision(),before));
                }
            }
        }
        // Input and application lifecycle checks continue while a static page
        // sleeps. A redraw never makes us wait an additional whole frame.
        // recv_timeout wakes on the actual flip. When both SGX slots are
        // full, rerunning every service at 500 Hz only steals CPU from the
        // display and app. Check sooner while a sample can fill a free slot.
        let in_flight=screen.gpu.as_ref().is_some_and(|gpu|gpu.in_flight);
        let fast_poll=screen.gpu.as_ref().is_none_or(|gpu|gpu.can_prepare_touch())
            && app_visible && matches!(app.page,Page::Application(_))
            && app.session.as_ref().is_some_and(app_bridge::Session::reading_app);
        // A quiet screen can sleep on input and XDamage. Keep the normal
        // cadence for animation, in-flight frames, HID reports and gestures.
        let dark=app.screen_lock.dark_frame_visible();
        let redraw=app.session.as_ref().and_then(app_bridge::Session::redraw_stream);
        if !in_flight && !fast_poll && !animated && !vault_visible && ready && splash_released
            && app.power_transition.is_none() && app.power_down.is_none() && !app.busy
            && !app.usb.active() && !matches!(app.usb.mode.as_str(),"hid"|"vault")
            && (dark || (can_present && !frame_clock.needs_redraw() && app_visible
                && (!matches!(app.page,Page::Application(_)) || redraw.is_some())
                && app.gesture.is_none() && app.edge_gesture.is_none() && app.notice_touch.is_none())) {
            idle_waits+=1;
            inputs.wait_for_activity(Duration::from_millis(if dark { 200 } else { 64 }),redraw);
            continue;
        }
        let interval=if fast_poll{Duration::from_millis(2)}
            else if app.screen_lock.view()==screen_lock::View::Dark{Duration::from_millis(40)}else{POLL_INTERVAL};
        if let Some(wait)=interval.checked_sub(polled.elapsed()){
            let wait=frame_clock.poll_wait(Instant::now(),wait,animated,can_present);
            if in_flight {gpu_wait=wait;}else if !wait.is_zero(){thread::sleep(wait);}
        }
    }
}

pub fn run() -> io::Result<()> {
    let args=std::env::args().skip(1).collect::<Vec<_>>();
    #[cfg(target_os="linux")]
    if args.len()==2 && args[0]=="--mount-sd-library" {
        return sd_library::mount_library(args[1].parse().map_err(|_|invalid("invalid SD capacity"))?);
    }
    #[cfg(target_os="linux")]
    if args.len()==2 {
        match args[0].as_str() {
            "--sd-offer"=>return sd_format::offer(Path::new(&args[1])),
            "--initialize-sd"=>return sd_format::initialize(Path::new(&args[1])),
            "--seed-sd-library"=>return sd_library::seed(args[1].parse().map_err(|_|invalid("invalid SD capacity"))?),
            _=>{},
        }
    }
    let Some(options)=options(&args)? else {return Ok(());};
    if let Some(path)=options.preview.clone() {preview(options,&path)}
    else if options.boot_splash {boot_animation::run(options.rotation.unwrap_or(DEFAULT_ROTATION))} else {run_live(options)}
}

#[cfg(test)]
mod tests {
    #[test]
    fn taps_wait_for_splash_release_retirement_and_committed_landscape() {
        use super::{accepts_display_input,Rotation};
        let accepted=|ready,released,shown,retiring,unconfirmed|
            accepts_display_input(ready,released,Rotation::R270,shown,retiring,unconfirmed);
        assert!(!accepted(false,true,Rotation::R270,false,false),"preparing pixels is not a displayed frame");
        assert!(!accepted(true,false,Rotation::R270,false,false),"readiness alone cannot replace release proof");
        assert!(!accepted(true,true,Rotation::R90,false,false),"new input cannot precede the new visual orientation");
        assert!(!accepted(true,true,Rotation::R270,true,false),"old GPU must finish before target taps");
        assert!(!accepted(true,true,Rotation::R270,false,true),"process exit does not imply a successful KMS restore");
        assert!(accepted(true,true,Rotation::R270,false,false));
    }
    use super::*;
    #[test]
    fn board_audio_status_and_test_action_match_the_selected_backend() {
        use serde_json::json;
        let pixi=json!({"available":true,"levels":[3,15,25],"muted":false});
        let j13=json!({"available":true,"route":"speaker","gain":42});
        let action=setting_action(view::Setting::AudioOutput,1);
        if J13 {
            assert_eq!(audio_state(&j13),Some((volume_control::Level{gain:42,muted:false},"SPEAKER / TEST")));
            assert_eq!(audio_state(&json!({"available":true,"route":"headphones","gain":0})).unwrap().1,"HEADPHONES / TEST");
            assert!(audio_state(&json!({"available":true,"route":"speaker","gain":85})).is_none());
            assert!(audio_state(&pixi).is_none());
            assert_eq!(action,Some(Action::AudioTest));
        } else {
            assert_eq!(audio_state(&pixi).unwrap().0.gain,25);
            assert!(audio_state(&j13).is_none());
            assert!(matches!(action,Some(Action::Info(_))));
        }
        assert!(audio_state(&json!({"available":false,"gain":42,"route":"speaker"})).is_none());
    }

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
            // Hardcoded R90 storage basis: native(x,y)=(599-logical_y,logical_x).
            let(raw_x,raw_y)=(((599-y) as f64/599.*calibration::SAMPLE_MAX as f64).round() as i32,
                (x as f64/1023.*calibration::SAMPLE_MAX as f64).round() as i32);
            app.input(Event::CalibrationTouch(Touch::Down(raw_x,raw_y)),1024,600);
            app.input(Event::CalibrationTouch(Touch::Up(raw_x,raw_y)),1024,600);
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
    fn selecting_gamepad_protocol_in_settings_round_trips_the_preference() {
        use view::{GamepadProtocol,Setting};
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Settings;
        let (tx,_rx)=mpsc::channel();
        dispatch(&mut app,Action::Setting(Setting::GamepadProtocol.index()),1024,600,&tx).unwrap();
        if J13 {
            assert_eq!(app.usb.protocol,GamepadProtocol::Hid);
            assert!(matches!(setting_action(Setting::GamepadProtocol,1),Some(Action::Info(_))));
            return;
        }
        assert_eq!(app.usb.protocol,GamepadProtocol::Hid);
        assert_eq!(app.usb.mode,"standard");
        let mut restored=App::new(true,Rotation::R270);
        apply_preferences(&mut restored,&preferences_text(&app));
        assert_eq!(restored.usb.protocol,GamepadProtocol::Hid);
        assert_eq!(restored.usb.mode,"standard");
    }

    #[test]
    fn cached_background_has_identical_pixels_and_invalidates_on_theme_or_geometry() {
        let assets=Assets::new();
        for (width,height,light) in [(400,320,false),(400,320,false),(400,320,true),(512,320,true)] {
            let mut actual=new_screen(File::open("/dev/null").unwrap(),width,height);actual.light=light;
            let mut expected=new_screen(File::open("/dev/null").unwrap(),width,height);expected.light=light;
            view::background(&mut expected,0.);
            assets.paint_background(&mut actual);assert_eq!(actual.pixels,expected.pixels);
        }
    }
    #[test]
    fn home_keeps_animating_after_the_selection_transition() {
        let mut app=App::new(true,Rotation::R90);let now=Instant::now();
        app.animation_until=now;app.carousel=0.;app.focus[0]=1.;
        assert!(app.animating(now+Duration::from_secs(10)));
        app.selected=1;assert!(app.animating(now+Duration::from_secs(10)));
    }

    #[cfg(feature = "joinet-j13")]
    #[test]
    fn startup_spinner_and_all_home_tiles_repaint_both_pages_before_cropping() {
        let mut screen=new_screen(File::open("/dev/null").unwrap(),1024,600);
        let (frames,_incoming)=mpsc::sync_channel(2);
        let (_done,results)=mpsc::sync_channel(1);
        screen.gpu=Some(super::super::Gpu { child:None,frames,results,in_flight:false,
            app_pixels:None,pending_touch:None,vertices:Vec::new(),app_texture:Vec::new() });
        let assets=Assets::new();
        let mut app=App::new(true,Rotation::R0);
        app.preview=false;
        app.page=Page::Application("android");
        let mut tile=super::super::pvr::Tile::default();
        let mut largest=0;
        for i in 0..180 {
            if i==90 { app.status.clock="01:42".into(); }
            render(&mut screen,&mut app,&assets,i as f32/55.,1./55.);
            let vertices=&screen.gpu.as_ref().unwrap().vertices;
            let cropped=tile.update(vertices,false);
            assert_eq!(cropped.is_some(), i%90>=2, "frame {i} ({} bytes)",vertices.len());
            if let Some(layers)=cropped {
                largest=largest.max(layers.iter().map(|layer|layer.len()).sum::<usize>());
            }
        }
        assert!(largest<100_000,"{largest} bytes per spinner update");
        app.page=Page::Home;
        for index in 0..TILE_COUNT {
            if !app.tiles().contains(&index) {continue;}
            app.selected=index;
            app.focus.fill(0.);
            app.focus[index]=1.;
            app.angles.fill(0.);
            app.carousel=app.selected_slot() as f32;
            for i in 0..6 {
                render(&mut screen,&mut app,&assets,i as f32/55.,1./55.);
                let vertices=&screen.gpu.as_ref().unwrap().vertices;
                assert_eq!(tile.update(vertices,false).is_some(),i>=2,"tile {index}, frame {i}");
            }
        }
    }
    struct SysfsFixture(PathBuf);
    impl SysfsFixture {
        fn new() -> Self {
            use std::sync::atomic::{AtomicUsize, Ordering};
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            loop {
                let id = NEXT.fetch_add(1, Ordering::Relaxed);
                let root = std::env::temp_dir().join(format!("diamond-sysfs-{}-{id}", std::process::id()));
                match fs::create_dir(&root) {
                    Ok(()) => return Self(root),
                    Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                    Err(e) => panic!("create sysfs fixture: {e}"),
                }
            }
        }
        fn write(&self, name: &str, data: &[u8]) {
            let path = self.0.join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, data).unwrap();
        }
    }
    impl Drop for SysfsFixture { fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); } }
    #[cfg(feature="joinet-j13")]
    #[test]
    fn j13_private_settings_survive_restart_without_removable_media() {
        use std::os::unix::fs::{symlink,MetadataExt};
        assert_eq!(Path::new(SETTINGS).parent(),Some(Path::new("/mnt/private/.diamond-settings")));
        let fixture=SysfsFixture::new();
        let file=fixture.0.join("j13-ui.settings");
        let other=fixture.0.join("unrelated");
        fs::write(&other,"untouched").unwrap();
        symlink(&other,file.with_extension("settings.new")).unwrap();
        let mut app=App::new(true,Rotation::R180);
        app.light=true; app.saved_gain=Some(17);app.saved_brightness=Some(64);
        write_preferences(&file,&preferences_text(&app)).unwrap();
        assert_eq!(fs::read_to_string(other).unwrap(),"untouched");
        assert_eq!(file.metadata().unwrap().mode()&0o777,0o600);
        let mut restored=App::new(true,Rotation::R0);
        apply_preferences(&mut restored,&bounded_text(file,512).unwrap());
        assert!(restored.light);
        assert_eq!(restored.saved_gain,Some(17));
        assert_eq!(restored.saved_brightness,Some(64));
        apply_preferences(&mut restored,"volume=999\nbrightness=0\n");
        assert_eq!(restored.saved_gain,None);
        assert_eq!(restored.saved_brightness,None);
    }
    #[cfg(feature = "joinet-j13")]
    #[test]
    fn j13_battery_waits_for_a_sample_and_preserves_measured_zero() {
        let sysfs = SysfsFixture::new();
        sysfs.write("atc260x-battery/type", b"Battery\n");
        sysfs.write("atc260x-battery/present", b"1\n");
        sysfs.write("atc260x-battery/status", b"Charging\n");
        sysfs.write("atc260x-battery/capacity", b"0\n");
        sysfs.write("atc260x-battery/voltage_now", b"0\n");
        let initial = battery_read(&sysfs.0).unwrap();
        assert_eq!(initial.meter(), "BAT");
        assert_eq!(initial.capacity, None);
        assert!(!initial.description.contains("0%"));
        sysfs.write("atc260x-battery/voltage_now", b"3822000\n");
        sysfs.write("atc260x-battery/capacity", b"32\n");
        assert_eq!(battery_read(&sysfs.0).unwrap().meter(), "32");
        sysfs.write("atc260x-battery/voltage_now", b"3300000\n");
        sysfs.write("atc260x-battery/capacity", b"0\n");
        assert_eq!(battery_read(&sysfs.0).unwrap().meter(), "0");
    }
    #[test]
    fn usb_meter_confirms_zero_and_recovery_in_both_views() {
        let mut gauge = touch_policy::BatteryDisplay::default();
        let mut read = |raw: u32, uv: u32, usb: bool| {
            let mut value = Battery {
                description: format!("Charging {raw}%"), capacity: Some(raw), voltage: Some(uv),
                present: Some(true), charging: true, estimated: false,
            };
            value.stabilize_meter(&mut gauge, usb);
            (value.meter(), value.description)
        };
        let five = ("5".into(), "Charging 5%".into());
        let empty = ("0".into(), "Charging 0%".into());
        for _ in 0..4 { assert_eq!(read(0, 3_299_000, true).0, "BAT"); }
        for _ in 0..5 {
            assert_eq!(read(5, 3_319_000, true), five);
            assert_eq!(read(0, 3_299_000, true), five);
        }
        for _ in 0..4 { assert_eq!(read(0, 3_310_000, true), five); }
        assert_eq!(read(0, 3_290_000, true), empty);
        assert_eq!(read(5, 3_350_000, true), empty);
        assert_eq!(read(0, 3_295_000, true), empty);
        for _ in 0..2 { assert_eq!(read(5, 3_350_000, true), empty); }
        assert_eq!(read(5, 3_350_000, true), five);
        assert_eq!(read(0, 3_299_000, false), empty);
    }
    #[cfg(feature = "joinet-j13")]
    #[test]
    fn j13_sysfs_does_not_need_a_device_tree_or_a_modem() {
        let sysfs = SysfsFixture::new();
        sysfs.write("backlight/act_pwm_backlight/max_brightness", b"255\n");
        sysfs.write("backlight/act_pwm_backlight/brightness", b"160\n");
        sysfs.write("switch/hdmi_plug/state", b"1\n");
        sysfs.write("class/udc/aotg_udc.0/state", b"configured\n");
        sysfs.write("atc260x-battery/type", b"Battery\n");
        sysfs.write("atc260x-battery/status", b"Charging\n");
        sysfs.write("atc260x-battery/capacity", b"53\n");
        assert_eq!(brightness_at(&backlight_directory(&sysfs.0).unwrap()).unwrap(), (160, 255));
        assert_eq!(joinet::hdmi(&sysfs.0), "Connected");
        assert_eq!(usb_state(&sysfs.0).unwrap(), "configured");
        assert_eq!(battery_read(&sysfs.0).unwrap().meter(), "53");
        assert!(!options(&[]).unwrap().unwrap().preview_phone);
        assert_eq!(DEFAULT_ROTATION, Rotation::R180);
    }

    #[test]
    #[cfg(feature = "joinet-j13")]
    fn mc3230_starts_polling_and_reads_board_adjusted_axes() {
        let fixture = SysfsFixture::new();
        fixture.write("sys/event3/device/name", b"mc3230\n");
        fixture.write("sys/event3/device/enable", b"0\n");
        fixture.write("sys/event3/device/value", b"60,0,1\n");
        fixture.write("dev/event3", b"");
        let sensor = joinet::Accelerometer::open_at(&fixture.0.join("sys"), &fixture.0.join("dev")).unwrap();
        assert_eq!(fs::read(fixture.0.join("sys/event3/device/enable")).unwrap(), b"1\n");
        assert_eq!(sensor.read().unwrap().0, Some(DEFAULT_ROTATION));
        fixture.write("sys/event3/device/value", b"-60,0,1\n");
        assert_eq!(sensor.read().unwrap().0, Some(DEFAULT_ROTATION.opposite()));
        fixture.write("sys/event3/device/value", b"0,-60,1\n");
        assert_eq!(sensor.read().unwrap().0, None);
        fixture.write("sys/event3/device/value", b"0,0,0\n");
        assert_eq!(sensor.read().unwrap().0, None);
        fixture.write("sys/event3/device/value", b"bad");
        assert!(sensor.read().is_err());
    }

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
    fn usb_prompt_requires_live_host_and_opens_once_per_power_session() {
        let fixture = SysfsFixture::new();
        let power = "class/power_supply/pm8916-usb/online";
        let link = if J13 {"class/android_usb/android0/state"} else {"class/udc/ci_hdrc.0/state"};
        let mut usb = usb_ui::UsbUi::new();
        usb.token = "1".into();
        if J13 {
            fixture.write(link, b"CONNECTED\n");
        } else {
            fixture.write("kernel/config/usb_gadget/diamond-9006w/UDC", b"ci_hdrc.0\n");
            fixture.write(power, b"1\n");
            fixture.write(link, b"powered\n");
        }
        assert!(!usb.prompt_host(&fixture.0));
        fixture.write(link, b"configured\n");
        if !J13 {
            fixture.write(power, b"0\n");
            assert!(!usb.prompt_host(&fixture.0));
            fixture.write(power, b"1\n");
        }
        assert!(usb.prompt_host(&fixture.0));
        usb.event(&Event::Key(1), 1024, 600).unwrap();
        assert!(!usb.prompt_host(&fixture.0));
        usb.token = "2".into();
        usb.mode = "charge".into();
        assert!(!usb.prompt_host(&fixture.0));
        usb.mode = "standard".into();
        fixture.write(link, b"suspended\n");
        assert!(usb.prompt_host(&fixture.0));
    }
    #[test]
    fn usb_status_follows_our_bound_mainline_controller_and_preserves_legacy() {
        let fixture = SysfsFixture::new();
        fixture.write("kernel/config/usb_gadget/diamond-9006w/UDC", b"ci_hdrc.0\n");
        fixture.write("class/udc/ci_hdrc.0/state", b"configured\n");
        if J13 {
            assert!(usb_state(&fixture.0).is_err());
            fixture.write("class/udc/aotg_udc.0/state", b"powered\n");
            assert_eq!(usb_state(&fixture.0).unwrap(), "powered");
            fixture.write("class/android_usb/android0/state", b"CONFIGURED\n");
            assert_eq!(usb_state(&fixture.0).unwrap(), "CONFIGURED");
            return;
        }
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
    fn unchanged_settings_do_not_redraw_for_uptime() {
        let old=Status::preview();
        let mut new=Status::preview();
        new.uptime="2 minutes".into();
        assert!(!new.changed_on(Page::Settings,&old));
        assert!(new.changed_on(Page::Device,&old));
        new.audio_output="HEADPHONES";
        assert!(new.changed_on(Page::Settings,&old));
        assert!(!new.changed_on(Page::Application("box86"),&old));
        new.battery_meter="49".into();
        assert!(new.changed_on(Page::Application("box86"),&old));
    }

    #[test]
    fn demo_status_is_opt_in_and_respects_modem_capability() {
        let clock = "2026-12-13 10:08 UTC";
        assert!(options(&["--preview-status".into(), clock.into()]).is_err());
        let parsed = options(&["--render-tile-loop".into(), "frames.ppm".into(),
            "--preview-select".into(), "11".into(), "--preview-status".into(), clock.into()])
            .unwrap().unwrap();
        let status = Status::demo(parsed.preview_status.unwrap(), true);
        assert_eq!(status.clock, clock);
        assert_eq!(status.battery_meter, "86");
        assert!(status.radio.wifi_connected && status.radio.registered);
        assert!(status.radio.wifi_dbm.is_some() && status.radio.quality.is_some());
        let wifi_only = Status::demo(clock.into(), false);
        assert!(!wifi_only.radio.available && wifi_only.radio.quality.is_none());
        assert_eq!(Status::preview().radio, radio_status::Radio::default());
    }
    #[test]
    fn carousel_loop_only_accepts_a_single_home_output() {
        let parse=|args: &[&str]| options(&args.iter().map(|s|s.to_string()).collect::<Vec<_>>());
        let parsed=parse(&["--render-carousel-loop","frames.ppm","--preview-select","5"]).unwrap().unwrap();
        assert!(parsed.preview_loop == Some(PreviewLoop::Carousel));
        let tile=parse(&["--render-tile-loop","tile.ppm","--preview-select","9","--width","1920","--height","1080"]).unwrap().unwrap();
        assert!(tile.preview_loop == Some(PreviewLoop::Tile));
        assert_eq!((tile.preview_select,tile.width,tile.height),(9,1920,1080));
        assert_eq!(parsed.preview_select,5);
        for args in [["--preview-page","settings"],["--preview-page","lock"],
                     ["--preview-notification","alice"],["--render-preview","also.ppm"]] {
            assert!(parse(&["--render-carousel-loop","frames.ppm",args[0],args[1]]).is_err());
        }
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
        assert!(matches!(app.input(Event::Touch(Touch::Up(100,410)),1024,600),Some(Action::Select(10))));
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
    fn swipe_right_is_reserved_and_never_replayed_as_a_tap() {
        let mut app=App::new(true,Rotation::R90);app.page=Page::Settings;
        assert_eq!(app.edge_touch(Touch::Down(10,180),1024,600),Some(None));
        assert_eq!(app.edge_touch(Touch::Up(170,180),1024,600),Some(Some(Action::GestureBack)));
        assert_eq!(app.edge_touch(Touch::Down(10,180),1024,600),Some(None));
        assert_eq!(app.edge_touch(Touch::Up(12,180),1024,600),Some(None));
        assert!(app.gesture.is_none());
    }
    #[test]
    fn press_feedback_is_transient_on_release_move_and_cancel() {
        let mut app=App::new(true,Rotation::R90);app.page=Page::Settings;
        app.hit(Rect{x:100,y:100,w:100,h:50},Action::Setting(1));
        app.input(Event::Touch(Touch::Down(130,120)),1024,600);
        assert_eq!(app.pressed_action(),Some(Action::Setting(1)));
        assert_eq!(app.input(Event::Touch(Touch::Up(130,120)),1024,600),Some(Action::Setting(1)));
        assert_eq!(app.pressed_action(),None);
        app.input(Event::Touch(Touch::Down(130,120)),1024,600);
        app.input(Event::Touch(Touch::Move(130,200)),1024,600);
        assert_eq!(app.pressed_action(),None);
        assert_eq!(app.input(Event::Touch(Touch::Up(130,120)),1024,600),None);
        app.input(Event::Touch(Touch::Down(130,120)),1024,600);
        app.input(Event::Touch(Touch::Cancel),1024,600);
        assert_eq!(app.pressed_action(),None);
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
        assert_eq!(app.power_transition.as_ref().unwrap().label(),"SHUTTING DOWN");
        assert!(app.animating(Instant::now()));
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
    fn power_transition_waits_for_a_completed_frame_but_not_forever() {
        let now=Instant::now();
        let mut p=PowerTransition{target:"reboot",began:now,submitted_after:None};
        assert!(!p.may_dispatch(now,10));
        p.submitted_after=Some(10);
        assert!(!p.may_dispatch(now,10));
        assert!(p.may_dispatch(now,11));
        assert!(p.may_dispatch(now+Duration::from_secs(1),10));
        assert_eq!(p.label(),"RESTARTING DIAMOND");
    }
    #[test]
    fn power_handoff_waits_for_renderer_even_after_spinner_deadline() {
        let began=Instant::now();
        for target in ["poweroff","reboot","edl"] {
            let p=PowerTransition{target,began,submitted_after:Some(10)};
            let second=began+Duration::from_secs(1);
            assert_eq!(p.handoff(began,10,true,false,false),PowerHandoff::Wait);
            assert_eq!(p.handoff(began,11,true,false,false),PowerHandoff::RetireRenderer);
            assert_eq!(p.handoff(second,10,true,false,false),PowerHandoff::RetireRenderer);
            assert_eq!(p.handoff(second,11,false,true,false),PowerHandoff::Wait);
            assert_eq!(p.handoff(second,11,false,false,true),PowerHandoff::Wait);
            assert_eq!(p.handoff(second,11,false,false,false),PowerHandoff::Ready);
            for (gpu,retiring,starting) in [(true,false,false),(false,true,false),(false,false,true)] {
                assert_eq!(p.handoff(began+Duration::from_secs(20),11,gpu,retiring,starting),
                           PowerHandoff::CancelUnreleasedRenderer);
            }
            assert_eq!(p.label_at(began+Duration::from_secs(30)),"DEVICE STILL TRANSITIONING");
        }
    }
    #[test]
    fn present_charging_battery_without_capacity_has_a_meter_and_voltage_in_details() {
        let fixture=SysfsFixture::new();
        fixture.write("pm8916-battery/type",b"Battery\n");fixture.write("pm8916-battery/present",b"1\n");
        fixture.write("pm8916-battery/status",b"Charging\n");fixture.write("pm8916-battery/voltage_now",b"3695241\n");
        let battery=battery_read(&fixture.0).unwrap();
        assert_eq!(battery.capacity,None);assert_eq!(battery.meter(),"BAT");assert!(battery.description.contains("3.70V"));
        fixture.write("pm8916-battery/status",b"Not charging\n");
        assert_eq!(battery_read(&fixture.0).unwrap().meter(),"BAT");
        fixture.write("pm8916-battery/voltage_now",b"99999999\n");
        assert_eq!(battery_read(&fixture.0).unwrap().meter(),"BAT");
        fixture.write("pm8916-battery/present",b"0\n");fixture.write("pm8916-battery/capacity",b"63\n");
        assert_eq!(battery_read(&fixture.0).unwrap().meter(),"NO BAT");
    }
    #[test]
    fn charging_voltage_estimate_details_are_labeled_and_measured_capacity_wins() {
        let f=SysfsFixture::new();
        f.write("pm8916-battery/type",b"Battery\n");f.write("pm8916-battery/present",b"1\n");
        f.write("pm8916-battery/status",b"Charging\n");f.write("pm8916-battery/voltage_now",b"3710000\n");
        f.write("pm8916-battery/temp",b"250\n");f.write("pm8916-battery/device/battery_id_ohms",b"100000\n");
        let estimate=battery_read(&f.0).unwrap();
        assert_eq!(estimate.meter(),"17");
        assert!(estimate.estimated);
        assert!(estimate.description.contains("charging voltage estimate; not measured charge"));
        f.write("pm8916-battery/voltage_ocv",b"3806000\n");
        let ocv=battery_read(&f.0).unwrap();
        assert_eq!(ocv.meter(),"50");
        assert!(ocv.description.contains("OCV estimate; not measured charge"));
        f.write("pm8916-battery/status",b"Discharging\n");
        assert_eq!(battery_read(&f.0).unwrap().meter(),"50");
        f.write("pm8916-battery/status",b"Charging\n");
        f.write("pm8916-battery/device/battery_id_ohms",b"75000\n");
        assert_eq!(battery_read(&f.0).unwrap().meter(),"BAT");
        f.write("pm8916-battery/device/battery_id_ohms",b"100000\n");
        f.write("pm8916-battery/charge_now",b"648000\n");f.write("pm8916-battery/charge_full",b"3240000\n");
        assert_eq!(battery_read(&f.0).unwrap().meter(),"20");
        f.write("pm8916-battery/capacity",b"42\n");assert_eq!(battery_read(&f.0).unwrap().meter(),"42");
    }
    #[test]
    fn all_shared_pages_keep_touch_targets_inside_both_landscapes_and_skins() {
        let assets=Assets::new();
        for(width,height)in [(640,480),(1024,600)] {for light in [false,true] {
            let mut screen=new_screen(File::open("/dev/null").unwrap(),width,height);
            for page in [Page::Home,Page::Settings,Page::Device,Page::Edl,Page::Power,Page::TouchSettings,Page::Language,Page::Files(FileKind::Media),Page::Application("xbox")] {
                let mut app=App::new(true,Rotation::R90);app.page=page;app.light=light;app.keyboard.visible=matches!(page,Page::Application(_));
                render(&mut screen,&mut app,&assets,0.4,0.);
                assert!(screen.pixels.iter().any(|byte|*byte!=0));
                for hit in &app.hits {
                    assert!(hit.rect.x>=0&&hit.rect.y>=0&&hit.rect.x+hit.rect.w<=width as i32&&hit.rect.y+hit.rect.h<=height as i32,"{page:?} {width}x{height}: {:?}",hit.rect);
                }
                assert!(!app.hits.iter().any(|hit|hit.action==Action::Power&&hit.rect.y<TITLE_HEIGHT),"no topbar Power button");
                if page==Page::Home {
                    assert_eq!(TILE_COUNT,13);
                    assert_eq!(&app.tiles()[..2], &[0,10]);
                    assert_eq!(view::HOME_LABELS,["Virtua","MEDIA","STORAGE","SETTINGS","Xbox","Alice","Phone","Android","Windows","CAMERA","NeoGeo","Books","Vault"]);
                    assert!(!app.hits.iter().any(|hit|hit.action==Action::Open));
                }else if page!=Page::Edl {assert!(!app.hits.iter().any(|hit|hit.action==Action::Back),"{page:?}: Back is a gesture");}
                if page==Page::Power {
                    assert_eq!(app.hits.len(),3);
                    assert_eq!(app.hits[2].action,Action::LockScreen);
                }
            }
        }}
    }
    #[test]
    fn real_call_indicator_is_a_titlebar_return_to_phone_action() {
        let assets=Assets::new();let mut screen=new_screen(File::open("/dev/null").unwrap(),1024,600);
        let mut app=App::new(true,Rotation::R90);app.controller_available=true;app.status.active_calls=1;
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
    fn home_entries_activate_the_matching_application_or_page(){
        let pages=[Page::Application("virtua"),Page::Files(FileKind::Media),
            Page::Files(FileKind::Storage),Page::Settings,Page::Application("xbox"),
            Page::Application("alice"),Page::Application("phone"),Page::Application("android"),Page::Application("box86"),Page::Application("camera"),Page::Application("neogeo"),Page::Application("books")];
        for (index,page) in pages.into_iter().enumerate(){
            let mut app=App::new(true,Rotation::R90);
            app.selected=index;app.activate(1024,600);
            assert_eq!(app.page,page,"catalogue index {index}");
        }
    }
    #[test]
    fn phone_is_visible_when_capable_even_while_the_modem_is_offline(){
        let assets=Assets::new();let mut screen=new_screen(File::open("/dev/null").unwrap(),640,480);
        let mut app=App::new(true,Rotation::R90);assert!(!app.status.radio.available);
        render(&mut screen,&mut app,&assets,0.,0.);
        assert!(!app.hits.iter().any(|hit|hit.action==Action::Launch("phone")));
        app.phone_capable=false;render(&mut screen,&mut app,&assets,0.,0.);
        assert!(!app.hits.iter().any(|hit|hit.action==Action::Launch("phone")));
        assert_eq!(app.tiles(), &[0,10,1,11,12,2,3,4,9]);
        assert!(!app.tiles().iter().any(|&id|matches!(id,7|8)));
        app.selected=9;app.carousel=app.selected_slot() as f32;render(&mut screen,&mut app,&assets,0.,0.);
        assert!(app.hits.iter().any(|hit|hit.action==Action::Activate(9)&&hit.rect.contains(320,220)));
        let(tx,_rx)=mpsc::channel();
        for action in [Action::Activate(5),Action::Activate(6),Action::Launch("alice"),Action::Launch("phone")] {
            dispatch(&mut app,action,640,480,&tx).unwrap();
            assert_eq!(app.page,Page::Home);
        }
        dispatch(&mut app,Action::Activate(9),640,480,&tx).unwrap();
        assert_eq!(app.page,Page::Application("camera"));
    }
    #[test]
    fn touch_dashboard_has_no_controller_footer_actions(){
        let assets=Assets::new();
        for(width,height)in [(640,480),(1024,600)]{
            let mut screen=new_screen(File::open("/dev/null").unwrap(),width,height);
            for page in [Page::Home,Page::Settings,Page::Device,Page::Language,Page::Power]{
                let mut app=App::new(true,Rotation::R90);app.page=page;
                render(&mut screen,&mut app,&assets,0.,0.);
                assert!(!app.hits.iter().any(|hit|matches!(hit.action,Action::Open|Action::Navigate(_)|Action::AdjustSetting(_)|Action::Back)),"{page:?}");
                assert_eq!(app.edge_touch(Touch::Down(width as i32/2,height as i32-3),width as i32,height as i32),Some(None));
                assert_eq!(app.edge_touch(Touch::Up(width as i32/2,height as i32-150),width as i32,height as i32),
                    Some(Some(Action::Home)));
            }
        }
    }
    #[test]
    fn device_info_scroll_reaches_imei_at_both_supported_sizes(){
        let assets=Assets::new();
        for (w,h) in [(640,480),(1024,600)] {
            let mut screen=new_screen(File::open("/dev/null").unwrap(),w,h);
            let mut app=App::new(true,Rotation::R90);app.page=Page::Device;
            let (tx,_rx)=mpsc::channel();
            render(&mut screen,&mut app,&assets,0.,0.);
            dispatch(&mut app,Action::Navigate(100),w,h,&tx).unwrap();
            let limit=DEVICE_INFO_ROWS.saturating_sub(view::info_visible(h as i32));
            assert_eq!(app.info_scroll,limit);
            render(&mut screen,&mut app,&assets,0.,0.);
            assert_eq!(app.info_scroll,limit);
            assert_eq!(app.device_identity.label(),"UNAVAILABLE");
        }
    }
    #[test]
    fn settings_scroll_is_independent_of_selection_and_only_for_overflow(){
        let assets=Assets::new();
        for (w,h) in [(640,480),(1024,600)] {
            let mut screen=new_screen(File::open("/dev/null").unwrap(),w,h);
            let mut app=App::new(true,Rotation::R90);app.page=Page::Settings;app.setting_selected=2;
            render(&mut screen,&mut app,&assets,0.,0.);
            app.input(Event::Touch(Touch::Down(300,300)),w as i32,h as i32);
            app.input(Event::Touch(Touch::Move(300,110)),w as i32,h as i32);
            assert_eq!(app.input(Event::Touch(Touch::Up(300,110)),w as i32,h as i32),None);
            let (content,viewport)=view::touch_settings_extents(view::SETTINGS_COUNT,h as i32);
            assert_eq!(app.settings_scroll,(content-viewport).max(0).min(190));
            assert_eq!(app.setting_selected,2);
            render(&mut screen,&mut app,&assets,0.,0.);
            let last=app.hits.iter().find(|hit|hit.action==Action::Setting(view::SETTINGS_COUNT-1)).unwrap();
            assert!(last.rect.y>=82&&last.rect.y+last.rect.h<=h as i32-24);
        }
    }
    #[test]
    fn private_contact_cache_cannot_be_opened_from_a_stale_file_selection(){
        let mut app=App::new(true,Rotation::R90);app.page=Page::Files(FileKind::Storage);
        app.files.push(FileEntry{name:"private".into(),path:"/storage/Device/.Diamond-contacts".into(),directory:true});
        let(tx,_rx)=mpsc::channel();dispatch(&mut app,Action::File(0),640,480,&tx).unwrap();
        assert_eq!(app.file_directory,Path::new(FILE_ROOT));assert!(app.session.is_none());
    }
    #[test]
    fn unavailable_storage_never_claims_successful_ram_or_persistent_preferences() {
        assert_eq!(storage_description(Some("unavailable"),Some("ram")),"Application data unavailable; RAM preferences");
        assert_eq!(storage_description(Some("emmc"),Some("ram")),"Application data: eMMC; RAM preferences");
        assert_eq!(storage_description(Some("emmc"),Some("emmc")),"Application data: eMMC; eMMC preferences");
    }
    // Independent card/home/power geometry oracle, updated for the shared
    // scrolling viewport. The common status bar is tested separately.
    fn original_j36_layout(screen:&mut Screen,app:&App,assets:&Assets) {
        let(w,h)=(screen.width as i32,screen.height as i32);screen.light=app.light;
        screen.rounded_gradient(0,0,w,h,0,0x191919,0x050505);
        screen.rounded_gradient(w-180,-90,300,240,100,0x252525,0x151515);
        view::status_bar(screen,view::StatusBar{clock:"DATE/TIME ?",battery:"BAT ?",charging:false,connected:false,signal:None,cellular:None});
        screen.rect(24,35,w-48,1,0x383838);
        let page=if app.page==Page::Power{app.power_return}else{app.page};
        screen.text(24,49,page_title(page),2,0xb7c4d9);
        match page {
            Page::Home=>{
                let reference=[0,10,1,11,12,2,3,4,9];
                for (slot,&i) in reference.iter().enumerate() {
                    let(x,y,width,height)=home_scene::bounds(w,h,slot,app.carousel,reference.len());
                    home_scene::tile(screen,&assets.models[i],(x,y,width,height),
                        app.angles[i],app.focus[i],ICONS[i],view::HOME_LABELS[i],if matches!(ICONS[i],Icon::Storage){"STANDARD MODE"}else{""});
                }
                super::super::button_hints(screen,24,h-45,w-48,&[("PAD","SELECT"),("A","OPEN")]);
            },
            Page::Settings=>{
                let width=(w-56)/2;let row_height=((h-154)/view::SETTINGS_COUNT.div_ceil(2) as i32).max(48);
                let visible=((h-154)/row_height).max(1) as usize;let start=(app.setting_selected/2).saturating_sub(visible-1).min(view::SETTINGS_COUNT.div_ceil(2).saturating_sub(visible))*2;
                for(i,(kind,label,value))in setting_rows(app).iter().enumerate().skip(start).take(visible*2){
                    let column=i%2;
                    let card_width=if view::SETTINGS_COUNT%2==1&&i+1==view::SETTINGS_COUNT {w-48}else if column==0{width}else{w-56-width};
                    menu_card(screen,24+column as i32*(width+8),82+((i-start)/2) as i32*row_height,card_width,row_height-8,app.setting_focus[i],*kind,label,value);
                }
                let hints:&[(&str,&str)]=if matches!(app.setting_selected,0|3) {
                    &[("PAD","SELECT"),("A","+"),("X","-"),("B","BACK")]
                } else if view::Setting::at(app.setting_selected)==Some(view::Setting::GamepadProtocol) {
                    &[("PAD","SELECT"),("A","CHANGE"),("B","BACK")]
                } else { &[("PAD","SELECT"),("A","OPEN"),("B","BACK")] };
                super::super::button_hints(screen,24,h-45,w-48,hints);
            },
            _=>panic!("reference fixture page unsupported"),
        }
        if app.page==Page::Power {
            let(x,y)=(w/2-148,h/2-106);
            screen.rounded(x,y,296,212,18,0x111e34);screen.text(x+16,y+12,"POWER",3,0xf6f5ff);
            for(i,label)in ["SHUTDOWN","REBOOT","SCREEN LOCK"].iter().enumerate(){
                let top=y+44+i as i32*42;
                screen.rounded(x+12,top,272,37,9,if app.power_selected==i{0x2469ac}else{0x243855});
                for dy in -11i32..=11{for dx in -11i32..=11{
                    let r=dx*dx+dy*dy;let on=match i{
                        0=>(64..=121).contains(&r)&&!(dy < -3&&dx.abs()<5)||dx.abs()<=1&&(-12..=0).contains(&dy),
                        1=>(64..=121).contains(&r)&&!(dy<0&&dx>2)||dx>=3&&dx<=11&&dy>=-7&&dy<=-3&&dx+dy<=7,
                        _=>r<=110&&(dx-5)*(dx-5)+(dy+5)*(dy+5)>81,
                    };
                    if on{screen.rect(x+33+dx,top+18+dy,1,1,0x9f92ff);}
                }}
                screen.text(x+56,top+10,label,2,0xf6f5ff);
            }
            screen.text(x+16,y+184,"A SELECT   B CANCEL",2,0xa3a4c8);
        }
    }
    #[test]
    fn archive_rows_preserve_games_and_decline_usb_share_or_preview_extraction() {
        let entry=|path:&str,directory|FileEntry{name:"Fixture".into(),path:path.into(),directory};
        assert_eq!(entry("/storage/Device/Downloads/files.tar.gz",false).archive_row(FileKind::Storage),Some(view::ArchiveRow::Extract));
        assert_eq!(entry("/storage/Device/Downloads/game.zip",false).archive_row(FileKind::Games),None);
        assert_eq!(entry("/storage/usb-sda1/fixture.zip",false).archive_row(FileKind::Storage),Some(view::ArchiveRow::ReadOnly));
        assert_eq!(entry("/storage/SD/fixture.zip",false).archive_row(FileKind::Storage),Some(view::ArchiveRow::ReadOnly));
        assert_eq!(entry("/storage/SD/.diamond-android/fixture.zip",false).archive_row(FileKind::Storage),None);
        assert_eq!(entry("/storage/Device/.diamond-box86/private.zip",false).archive_row(FileKind::Storage),None);
        assert_eq!(entry("/storage/Device/empty.zip",true).archive_row(FileKind::Storage),None);
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Files(FileKind::Storage);
        app.files.push(entry("/storage/Device/Downloads/fixture.zip",false));
        let(tx,_rx)=mpsc::channel();
        dispatch(&mut app,Action::Extract(0),1024,600,&tx).unwrap();
        assert!(!app.archives.active());
        assert_eq!(app.notice,"Archive extraction is disabled in preview.");
        // Existing zipped ROM launch is distinct from the Extract badge.
        dispatch(&mut app,Action::File(0),1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Application("games"));
    }

    #[test]
    fn games_swipe_and_direction_keys_open_the_same_tile_on_page_two() {
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Files(FileKind::Games);
        let mut screen=new_screen(File::open("/dev/null").unwrap(),640,480);
        let assets=Assets::new();
        let capacity=view::GameGrid::new(640,480).capacity();
        for i in 0..capacity+2 {
            let name=format!("Game {i}");
            app.files.push(FileEntry {path:app.file_directory.join(&name), name, directory:i==0});
        }
        render(&mut screen,&mut app,&assets,0.,0.);
        let tiles=|a:&App|a.hits.iter().filter_map(|hit|match hit.action {
            Action::File(i)=>Some(i), _=>None
        }).collect::<Vec<_>>();
        assert_eq!(tiles(&app),(0..capacity).collect::<Vec<_>>());
        for event in [Touch::Down(140,350),Touch::Move(140,200),Touch::Up(140,200)] {
            assert_eq!(app.input(Event::Touch(event),640,480),None);
        }
        render(&mut screen,&mut app,&assets,0.,0.);
        assert_eq!(tiles(&app),[capacity,capacity+1]);
        let hit=app.hits.iter().find(|h|h.action==Action::File(capacity+1)).unwrap().rect;
        let (x,y)=(hit.x+hit.w/2,hit.y+hit.h/2);
        assert_eq!(app.input(Event::Touch(Touch::Down(x,y)),640,480),None);
        assert_eq!(app.input(Event::Touch(Touch::Up(x,y)),640,480),Some(Action::File(capacity+1)));
        app.controller_available=true;
        app.files_scroll=1;
        let (tx,_rx)=mpsc::channel();
        for _ in 0..2 {
            let down=app.input(Event::Key(108),640,480).unwrap();
            dispatch(&mut app,down,640,480,&tx).unwrap();
        }
        assert_eq!(app.files_scroll,capacity+1);
    }

    #[test]
    fn zip_launch_and_extract_hit_targets_do_not_conflict() {
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Files(FileKind::Storage);
        app.files.push(FileEntry{name:"game.zip".into(),path:"/storage/Device/game.zip".into(),directory:false});
        let mut screen=new_screen(File::open("/dev/null").unwrap(),640,480);
        render(&mut screen,&mut app,&Assets::new(),0.,0.);
        let row=app.hits.iter().find(|hit|hit.action==Action::File(0)).unwrap().rect;
        let badge=app.hits.iter().find(|hit|hit.action==Action::Extract(0)).unwrap().rect;
        assert!(badge.x>row.x && badge.x+badge.w<=row.x+row.w);
        let mut tap=|x,y| {
            assert_eq!(app.input(Event::Touch(Touch::Down(x,y)),640,480),None);
            app.input(Event::Touch(Touch::Up(x,y)),640,480)
        };
        assert_eq!(tap(badge.x+badge.w/2,badge.y+badge.h/2),Some(Action::Extract(0)));
        assert_eq!(tap(row.x+20,row.y+row.h/2),Some(Action::File(0)));
        assert_eq!(app.input(Event::Key(0x134),640,480),Some(Action::Extract(0)));
    }

    #[test]
    fn system_notices_queue_deduplicate_and_allow_touch_dismissal() {
        let mut app=App::new(true,Rotation::R90);
        app.notice("FIRST");app.notice("SECOND");app.notice("FIRST");app.notice("SECOND");
        assert_eq!(app.notice,"FIRST");assert_eq!(app.notice_pending.len(),1);
        let now=app.notice_started+Duration::from_secs(1);
        assert_eq!(app.notice_rect(1024,now),Some(Rect{x:302,y:12,w:420,h:72}));
        app.dismiss_notice(now);assert_eq!(app.notice,"SECOND");assert!(app.notice_pending.is_empty());
        assert!(app.notice_rect(1024,now+Duration::from_secs(6)).is_none());
    }
    #[test]
    fn shared_touch_pages_match_original_j36_pixels_at_identical_state() {
        let assets=Assets::new();let mut comparisons=0;
        for(width,height)in [(640,480),(1024,600)] {for light in [false,true] {
            for page in [Page::Home,Page::Settings,Page::Power] {for &selected in view::home_tiles(false) {
                if page!=Page::Home&&selected!=0{continue;}
                let mut app=App::new(true,Rotation::R90);app.page=page;app.phone_capable=false;app.light=light;app.controller_available=true;
                app.selected=selected;app.carousel=app.selected_slot() as f32;app.focus[selected]=1.;app.setting_focus[0]=1.;
                let mut actual=new_screen(File::open("/dev/null").unwrap(),width,height);
                let mut expected=new_screen(File::open("/dev/null").unwrap(),width,height);
                original_j36_layout(&mut expected,&app,&assets);
                render(&mut actual,&mut app,&assets,0.,0.);
                let different=actual.pixels.chunks_exact(4).zip(expected.pixels.chunks_exact(4)).filter(|(a,b)|a!=b).count();
                assert_eq!(different,0,"{page:?} selected={selected} {width}x{height} light={light}");comparisons+=1;
                if selected==0 {if let Ok(directory)=std::env::var("DIAMOND_UI_PREVIEW_DIR") {
                    fs::create_dir_all(&directory).unwrap();
                    let stem=format!("{}-{width}x{height}-{}",page_title(page).to_ascii_lowercase().replace(' ',"-"),if light{"light"}else{"dark"});
                    for(name,screen)in [("alcatel",&actual),("j36-reference",&expected)] {
                        let mut output=File::create(Path::new(&directory).join(format!("{stem}-{name}.ppm"))).unwrap();write_ppm(&mut output,screen).unwrap();
                    }
                }}
            }}
        }}
        assert_eq!(comparisons,4*(view::home_tiles(false).len()+2));
    }
    #[test]
    fn charging_changes_only_the_battery_icon_even_when_the_level_is_unchanged() {
        let mut status = Status::demo("12:00".into(), false);
        let charging = status.clone();
        status.charging = false;
        assert!(status.changed_on(Page::Settings, &charging));
        assert!(charging.changed_on(Page::Home, &status));
        let width = 640;
        let left = width - 24 - 44;
        for label in ["0", "5", "52", "64%", "100", "BAT", "NO BAT"] {
            let draw = |charging| {
                let mut screen = new_screen(File::open("/dev/null").unwrap(), width, 36);
                view::status_bar(&mut screen, view::StatusBar {
                    clock: "12:00", battery: label, charging, connected: false, signal: None, cellular: None,
                });
                screen.pixels
            };
            let off = draw(false);
            let on = draw(true);
            if let Some(value) = view::battery_percent(label) {
                let mut expected = new_screen(File::open("/dev/null").unwrap(), width, 36);
                let text = format!("{value}%");
                let start = left - 6 - super::text_width(&text,2) as usize;
                expected.text_case(start as i32,10,&text,2,view::battery_color(value));
                for y in 10..24 {
                    let span = (y*width+start)*4..(y*width+left-6)*4;
                    assert_eq!(on[span.clone()], expected.pixels[span], "battery {label}");
                }
            }
            let mut white = 0;
            for (i, (a, b)) in off.chunks_exact(4).zip(on.chunks_exact(4)).enumerate() {
                if a == b { continue; }
                assert!((left+2..left+38).contains(&(i % width)) && (9..25).contains(&(i / width)),
                    "{label} pixel {},{} off {a:?} on {b:?}", i % width, i / width);
                if b == 0xffffffu32.to_le_bytes() { white += 1; }
            }
            if label == "NO BAT" { assert_eq!(on, off); } else { assert!(white >= 32); }
        }
    }
    #[test]
    fn antenna_is_immediately_before_battery_and_has_no_fabricated_strength() {
        let mut unknown=new_screen(File::open("/dev/null").unwrap(),640,480);
        let mut measured=new_screen(File::open("/dev/null").unwrap(),640,480);
        let draw=|screen:&mut Screen,quality|view::status_bar(screen,view::StatusBar{
            clock:"2026-12-09 12:00 UTC",battery:"BAT ?",charging:false,connected:false,signal:None,
            cellular:Some(view::Cellular{available:true,registered:true,quality,active_call:false}),
        }).unwrap();
        let area=draw(&mut unknown,None);let other=draw(&mut measured,Some(67));
        assert_eq!(area,other);assert!(area.x>=0&&area.y==0&&area.h<=35);
        // The chosen full clock fits this 640px layout at scale 2.
        assert_eq!(area.x+area.w+3,640-24-view::battery_width("BAT ?"));
        assert_ne!(unknown.pixels,measured.pixels);
        assert_eq!(battery_read(&SysfsFixture::new().0).err().unwrap().kind(),io::ErrorKind::NotFound);
    }
    #[test]
    fn passcode_lock_defaults_to_yes_and_round_trips() {
        let mut app=App::new(true,Rotation::R90);
        assert!(app.passcode_lock);
        apply_preferences(&mut app,"passcode_lock=nope");
        assert!(app.passcode_lock);
        app.set_passcode_lock(false);
        let mut restored=App::new(true,Rotation::R90);
        apply_preferences(&mut restored,&preferences_text(&app));
        assert!(!restored.passcode_lock);
        assert_eq!(setting_action(view::Setting::PasscodeLock,1),Some(Action::TogglePasscode));
    }

    #[test]
    fn power_menu_screen_lock_is_not_a_target_power_transition() {
        let mut app=App::new(true,Rotation::R90);
        let(tx,rx)=mpsc::channel();
        dispatch(&mut app,Action::Power,640,480,&tx).unwrap();
        dispatch(&mut app,Action::Navigate(2),640,480,&tx).unwrap();assert_eq!(app.power_selected,2);
        dispatch(&mut app,Action::Open,640,480,&tx).unwrap();
        assert!(!app.busy);
        assert!(app.pending_system.is_none()&&app.power_transition.is_none());
        assert!(rx.try_recv().is_err());
        assert_eq!(app.screen_lock.view(),screen_lock::View::Dark);
        assert_eq!(app.page,Page::Home);
        dispatch(&mut app,Action::Settings,640,480,&tx).unwrap();
        assert_eq!(app.page,Page::Home,"unseen app actions must not cross the lock");
        app.screen_lock.power(Instant::now());
        app.screen_lock.submitted(1);assert!(app.screen_lock.acknowledge(2));
        assert_eq!(app.screen_lock.view(),screen_lock::View::Peek);
        app.screen_lock.power(Instant::now());
        assert!(app.screen_lock.take_request());
        app.screen_lock.unlock(Instant::now());
        app.screen_lock.submitted(2);assert!(app.screen_lock.acknowledge(3));
        dispatch(&mut app,Action::Settings,640,480,&tx).unwrap();
        assert_eq!(app.page,Page::Settings);
        dispatch(&mut app,Action::Navigate(3),640,480,&tx).unwrap();assert_eq!(app.setting_selected,3);
        dispatch(&mut app,Action::Setting(4),640,480,&tx).unwrap();assert_eq!(app.page,Page::TouchSettings);
    }

    #[test]
    fn power_button_tap_is_distinct_from_the_hold_and_releases_preserve_the_app() {
        let mut app=App::new(true,Rotation::R90);
        let now=Instant::now();let(tx,_)=mpsc::channel();
        app.page=Page::Application("media");app.keyboard.visible=true;
        assert_eq!(app.power_event(true,now),None);
        let action=app.power_event(false,now+Duration::from_millis(120)).unwrap();
        assert_eq!(action,Action::LockScreen);
        dispatch(&mut app,action,640,480,&tx).unwrap();
        assert_eq!(app.page,Page::Application("media"));
        assert!(app.keyboard.visible);
        assert!(app.pending_system.is_none()&&app.pending_launch.is_none());
        app.screen_lock.power(now);app.screen_lock.submitted(7);assert!(app.screen_lock.acknowledge(8));
        assert_eq!(app.screen_lock.view(),screen_lock::View::Peek);
        app.screen_lock.power(now);
        assert!(app.screen_lock.take_request());
        app.screen_lock.unlock(now);
        app.screen_lock.submitted(8);assert!(app.screen_lock.acknowledge(9));
        assert_eq!(app.power_event(false,now),None);
        assert_eq!(app.power_event(true,now),None);
        assert_eq!(app.power_tick(now+Duration::from_millis(1200)),Some(Action::Power));
        assert_eq!(app.power_event(false,now+Duration::from_millis(1250)),None);
    }

    #[test]
    #[cfg(feature="joinet-j13")]
    fn joinet_standby_reports_the_actual_backlight_state_to_the_stock_driver() {
        let fixture=SysfsFixture::new();
        fixture.write("backlight/act_pwm_backlight/max_brightness",b"1020\n");
        fixture.write("backlight/act_pwm_backlight/brightness",b"0\n");
        fixture.write("backlight/act_pwm_backlight/bl_power",b"0\n");
        let panel=fixture.0.join("backlight/act_pwm_backlight");
        let mut guard=screen_lock::Backlight::default();
        guard.dim(&fixture.0).unwrap();
        guard.dim(&fixture.0).unwrap();
        assert_eq!(fs::read(panel.join("bl_power")).unwrap(),b"4\n");
        assert_eq!(brightness_at(&panel).unwrap(),(0,1020));
        guard.restore().unwrap();
        assert_eq!(fs::read(panel.join("bl_power")).unwrap(),b"0\n");
        fixture.write("backlight/act_pwm_backlight/brightness",b"160\n");
        guard.dim(&fixture.0).unwrap();
        drop(guard);
        assert_eq!(fs::read(panel.join("bl_power")).unwrap(),b"0\n");
        assert_eq!(brightness_at(&panel).unwrap(),(160,1020));
    }

    #[test]
    fn standby_dim_restores_the_exact_selected_panel_level() {
        let fixture=SysfsFixture::new();
        fixture.write("backlight/backlight/device/of_node/compatible", b"pwm-backlight\0");
        fixture.write("backlight/backlight/max_brightness",b"255\n");
        fixture.write("backlight/backlight/brightness",b"123\n");
        fixture.write("backlight/other/device/of_node/compatible",b"unrelated,light\0");
        fixture.write("backlight/other/brightness",b"77\n");
        let panel=fixture.0.join("backlight/backlight");
        let mut guard=screen_lock::Backlight::default();
        guard.dim(&fixture.0).unwrap();guard.dim(&fixture.0).unwrap();
        assert_eq!(brightness_at(&panel).unwrap(),(1,255));
        assert_eq!(fs::read(fixture.0.join("backlight/other/brightness")).unwrap(),b"77\n");
        guard.restore().unwrap();
        assert_eq!(brightness_at(&panel).unwrap(),(123,255));
        guard.dim(&fixture.0).unwrap();drop(guard);
        assert_eq!(brightness_at(&panel).unwrap(),(123,255));
    }

    #[test]
    fn locked_render_hides_dashboard_content_and_hit_regions_at_both_sizes() {
        let assets=Assets::new();
        for (w,h) in [(640,480),(1024,600)] {
            let now=Instant::now();
            let mut app=App::new(true,Rotation::R90);app.page=Page::Settings;app.touch_available=true;
            let mut screen=new_screen(File::open("/dev/null").unwrap(),w,h);
            render(&mut screen,&mut app,&assets,0.,0.);
            assert!(!app.hits.is_empty());
            app.screen_lock.lock(now);
            render(&mut screen,&mut app,&assets,0.,0.);
            assert!(app.hits.is_empty()&&screen.pixels.iter().all(|v|*v==0));
            app.screen_lock.activity(now);
            render(&mut screen,&mut app,&assets,0.,0.);
            assert!(app.hits.is_empty()&&screen.pixels.iter().any(|v|*v!=0));
        }
    }

    #[test]
    fn touch_adjustments_remain_available_with_a_paired_controller() {
        use view::Setting as S;
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Settings;app.controller_available=true;
        let (tx,_)=mpsc::channel();
        dispatch(&mut app,Action::Setting(S::Brightness.index()),640,480,&tx).unwrap();
        assert_eq!(app.page,Page::BrightnessLevel);
        dispatch(&mut app,Action::Back,640,480,&tx).unwrap();
        dispatch(&mut app,Action::Setting(S::Volume.index()),640,480,&tx).unwrap();
        assert_eq!(app.page,Page::VolumeLevel);
    }

    #[test]
    fn settings_controller_arrows_never_wrap_and_minus_never_opens_or_toggles() {
        use view::Setting as S;
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Settings;app.controller_available=true;
        let (tx,_)=mpsc::channel();
        for (key, expected) in [(105,S::Volume),(106,S::HiddenItems),(106,S::HiddenItems),
                               (108,S::Brightness),(105,S::AudioOutput)] {
            let action=app.input(Event::Key(key),640,480).unwrap();
            dispatch(&mut app,action,640,480,&tx).unwrap();
            assert_eq!(app.setting_selected,expected.index());
        }
        for setting in [S::HiddenItems,S::Wifi,S::Theme,S::Recovery,S::Notifications] {
            app.setting_selected=setting.index();
            let old_mode=app.alerts.mode();
            dispatch(&mut app,Action::AdjustSetting(-1),640,480,&tx).unwrap();
            assert_eq!(app.page,Page::Settings);
            assert!(!app.show_hidden&&!app.light);
            assert_eq!(app.alerts.mode(),old_mode);
        }
        assert_eq!(setting_action(S::Brightness,-1),Some(Action::Brightness(-5)));
        assert_eq!(setting_action(S::WarmBoot,1),Some(Action::Info("Warm boot is unavailable on this device.")));
    }

    #[test]
    fn paired_controller_and_touch_take_turns_without_losing_scroll() {
        use view::Setting as S;
        let assets=Assets::new();
        let (w,h)=(640,480);
        let mut screen=new_screen(File::open("/dev/null").unwrap(),w,h);
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Settings;app.controller_available=true;
        render(&mut screen,&mut app,&assets,0.,0.);
        app.input(Event::Touch(Touch::Down(300,300)),w as i32,h as i32);
        app.input(Event::Touch(Touch::Move(300,110)),w as i32,h as i32);
        app.input(Event::Touch(Touch::Up(300,110)),w as i32,h as i32);
        assert!(app.settings_touch_active&&app.settings_scroll>0);
        render(&mut screen,&mut app,&assets,0.,0.);
        assert!(app.hits.iter().any(|hit|hit.action==Action::Setting(S::Notifications.index())));
        let (tx,_)=mpsc::channel();
        let action=app.input(Event::Key(106),w as i32,h as i32).unwrap();
        dispatch(&mut app,action,w,h,&tx).unwrap();
        assert!(!app.settings_touch_active);
        assert_eq!(app.setting_selected,S::HiddenItems.index());
    }

    #[test]
    fn legacy_calibration_remeasures_once_and_new_raw_panel_encoding_roundtrips() {
        let mut app=App::new(true,Rotation::R90);
        apply_preferences(&mut app,"theme=light\nrotation=270\nauto_rotate=off\ntouch_calibration=v1,0,-1,1,1,0,0\n");
        assert!(!app.calibrated);assert!(app.light);assert!(!app.auto_rotate);assert_eq!(app.rotation,Rotation::R270);
        app.calibration=Calibration::default();app.calibrated=true;
        let text=preferences_text(&app);assert!(text.contains("touch_calibration=v3-kernel-native-panel,"));
        let mut restored=App::new(true,Rotation::R90);apply_preferences(&mut restored,&text);
        assert!(restored.calibrated);assert_eq!(restored.calibration,app.calibration);assert_eq!(restored.rotation,Rotation::R270);
        // A mapped touch is never mistaken for a raw calibration observation.
        restored.start_calibration(1024,600);
        restored.input(Event::Touch(Touch::Down(200,200)),1024,600);restored.input(Event::Touch(Touch::Up(200,200)),1024,600);
        assert_eq!(restored.calibration_guide.as_ref().unwrap().step(),0);
    }

}

#[cfg(test)]
mod volume_overlay_regression {
    use super::*;
    #[test]
    fn system_controls_cover_vault_usb_and_app_frames_and_consume_dismissals() {
        let assets=Assets::new();
        let (tx,_rx)=mpsc::channel();
        let (w,h)=(640,480);
        let mut screen=new_screen(File::open("/dev/null").unwrap(),w,h);
        for (vault,usb) in [(true,false),(false,true),(false,false)] {
            let mut app=App::new(true,Rotation::R0);
            app.page=if vault {Page::Home} else {Page::Application("box86")};
            let previous=app.page;
            if usb {app.usb.open_settings();}
            app.controller_available=true;
            app.status.volume=Some(volume_control::Level{gain:40,muted:false});
            let system=|app:&mut App,event| {
                let action=app.system_input(event,w as i32,h as i32,true).expect("system owns input");
                if let Some(action)=action {dispatch(app,action,w,h,&tx).unwrap();}
            };
            system(&mut app,Event::Key(115));
            render_frame(&mut screen,&mut app,&assets,0.,0.,vault,None);
            let pixel=|s:&Screen,x:usize,y:usize| {
                let at=y*s.stride+x*4;
                u32::from_le_bytes(s.pixels[at..at+4].try_into().unwrap()) & 0xffffff
            };
            assert_eq!(pixel(&screen,w-178,54),screen.surface(0x8d79ff));
            system(&mut app,Event::Power(true));
            let action=app.power_tick(Instant::now()+Duration::from_secs(2)).unwrap();
            dispatch(&mut app,action,w,h,&tx).unwrap();
            system(&mut app,Event::Power(false));
            system(&mut app,Event::Key(114));
            render_frame(&mut screen,&mut app,&assets,0.,0.,vault,None);
            assert_eq!(app.hits.len(),3);
            assert_eq!(pixel(&screen,w-178,54),screen.surface(0x8d79ff));
            let r=app.hits[0].rect;
            assert_eq!(pixel(&screen,(r.x+220) as usize,(r.y+18) as usize),screen.surface(0x2469ac));
            system(&mut app,Event::Touch(Touch::Down(r.x+10,r.y+12)));
            system(&mut app,Event::Touch(Touch::Up(r.x+140,r.y+12)));
            assert_eq!(app.page,previous);
            assert!(app.pending_system.is_none());
            assert_eq!(app.usb.active(),usb);
            system(&mut app,Event::Key(116));
            render_frame(&mut screen,&mut app,&assets,0.,0.,vault,None);
            for touch in [Touch::Up(3,3),Touch::Down(3,3),Touch::Cancel,Touch::Up(3,3)] {
                system(&mut app,Event::Touch(touch));
            }
            assert_eq!(app.page,Page::Power);
            system(&mut app,Event::Touch(Touch::Down(5,5)));
            system(&mut app,Event::Touch(Touch::Up(5,5)));
            assert_eq!(app.page,previous);
            assert_eq!(app.usb.active(),usb);
        }
    }
    #[test]
    fn power_spinner_owns_the_first_frame_over_apps_vault_and_settings() {
        let assets=Assets::new();
        let (tx,_rx)=mpsc::channel();
        for (page,vault) in [(Page::Home,true),(Page::Application("box86"),false),
                            (Page::Settings,false),(Page::Recent,false)] {
            for action in [Action::PowerOff,Action::Reboot] {
                let mut app=App::new(true,Rotation::R0);
                app.page=page;
                app.status.volume=Some(volume_control::Level{gain:35,muted:false});
                dispatch(&mut app,Action::Volume("up"),640,480,&tx).unwrap();
                dispatch(&mut app,Action::Power,640,480,&tx).unwrap();
                dispatch(&mut app,action,640,480,&tx).unwrap();
                dispatch(&mut app,Action::Home,640,480,&tx).unwrap();
                assert_eq!(app.page,Page::Power);
                assert_eq!(app.power_return,page);
                let mut screen=new_screen(File::open("/dev/null").unwrap(),640,480);
                screen.pixels.fill(0x55);
                render_frame(&mut screen,&mut app,&assets,0.,0.,vault,None);
                assert!(app.hits.is_empty());
                let mut expected=new_screen(File::open("/dev/null").unwrap(),640,480);
                let label=if action==Action::PowerOff {"SHUTTING DOWN"} else {"RESTARTING DIAMOND"};
                native_splash::draw_system_spinner(&mut expected,0.,label);
                // Compare everything around the animated facets, including the title.
                for y in 0..480 {
                    let (a,b)=diamond_j36::boot_splash::ANIMATION_RECTS.iter()
                        .find(|&&(top,bottom,_,_)| (top..bottom).contains(&y))
                        .map_or((640,640),|&(_,_,left,right)| (left,right));
                    let row=y*640*4;
                    for span in [row..row+4*a,row+4*b..row+4*640] {
                        assert!(screen.pixels[span.clone()]==expected.pixels[span]);
                    }
                }
            }
        }
    }
    #[test]
    fn volume_does_not_block_or_close_foreground_application() {
        let mut app=App::new(true,Rotation::R90);
        app.page=Page::Application("xbox");
        app.status.volume=Some(volume_control::Level{gain:40,muted:false});
        let (tx,rx)=mpsc::channel();
        dispatch(&mut app,Action::Volume("up"),1024,600,&tx).unwrap();
        assert!(rx.try_recv().is_err()); // No per-key worker queue.
        assert_eq!(app.volume.next(),Some(44));
        assert!(app.notice_pending.is_empty());
        assert!(app.notice.is_empty());
        assert!(!app.busy);
        assert_eq!(app.page,Page::Application("xbox"));
        assert!(app.closing_to.is_none());
    }
    #[test]
    fn volume_keys_still_update_while_non_audio_worker_is_busy() {
        let mut app=App::new(true,Rotation::R90);
        app.status.volume=Some(volume_control::Level{gain:40,muted:false});app.busy=true;
        let(tx,rx)=mpsc::channel();
        for _ in 0..5 {dispatch(&mut app,Action::Volume("up"),1024,600,&tx).unwrap();}
        assert_eq!(app.volume.next(),Some(60));assert!(rx.try_recv().is_err());
        assert!(app.notice_pending.is_empty());assert!(app.notice.is_empty());
    }
}

#[cfg(test)]
mod retained_app_regression {
    use super::*;

    #[test]
    fn game_library_menu_and_edge_swipe_keep_the_grid_in_recent_apps() {
        let (tx, _rx) = mpsc::channel();
        let mut app = App::new(true, Rotation::R90);
        let (w, h) = (640, 480);
        let mut screen = new_screen(File::open("/dev/null").unwrap(), w, h);
        let assets = Assets::new();
        app.launch("xbox", None, w, h);
        dispatch(&mut app, Action::Home, w, h, &tx).unwrap();
        app.page = Page::Files(FileKind::Games);
        app.file_directory = Path::new(FILE_ROOT).join("favorites");
        app.files = (0..20).map(|i| FileEntry {
            name: format!("Game {i}"), path: app.file_directory.join(i.to_string()), directory: false,
        }).collect();
        app.files_scroll = 16;
        for key in [139, 0x13c] {
            assert_eq!(app.input(Event::Key(key), 640, 480), Some(Action::AppSwitcher));
        }
        dispatch(&mut app, Action::AppSwitcher, w, h, &tx).unwrap();
        assert_eq!(app.page, Page::Recent);
        assert_eq!(app.parked_app.unwrap().id, LIBRARY_ID);
        assert_eq!(app.cards.len(), 1);
        render(&mut screen, &mut app, &assets, 0., 0.016);
        assert!(app.hits.iter().any(|hit| hit.action == Action::ResumeApp));
        app.step_card(-1);
        assert_eq!(app.parked_app.unwrap().id, "xbox");
        app.step_card(1);
        assert_eq!(app.parked_app.unwrap().id, LIBRARY_ID);
        dispatch(&mut app, Action::Home, w, h, &tx).unwrap();
        app.open_files(FileKind::Storage);
        dispatch(&mut app, Action::Home, w, h, &tx).unwrap();
        dispatch(&mut app, Action::AppSwitcher, w, h, &tx).unwrap();
        dispatch(&mut app, Action::Open, w, h, &tx).unwrap();
        assert_eq!(app.page, Page::Files(FileKind::Games));
        assert_eq!(app.file_directory, Path::new(FILE_ROOT).join("favorites"));
        assert_eq!(app.files[app.files_scroll].name, "Game 16");
        assert_eq!(app.parked_app.unwrap().id, "xbox");
        app.edge_touch(Touch::Down(300, 478), 640, 480);
        let action = app.edge_touch(Touch::Up(300, 319), 640, 480).flatten().unwrap();
        assert_eq!(action, Action::AppSwitcher);
        dispatch(&mut app, action, w, h, &tx).unwrap();
        dispatch(&mut app, Action::Home, w, h, &tx).unwrap();
        app.open_files(FileKind::Games);
        assert_eq!(app.files_scroll, 16);
        dispatch(&mut app, Action::AppSwitcher, w, h, &tx).unwrap();
        dispatch(&mut app, Action::CloseApp, w, h, &tx).unwrap();
        assert!(app.parked_library.is_none());
        assert_eq!(app.page, Page::Application("xbox"));
        assert!(!app.select_card(LIBRARY_ID, &None));
    }

    #[test]
    fn dashboard_and_resume_preserve_application_identity_and_controls() {
        let mut app=App::new(true,Rotation::R90);
        let(tx,_rx)=mpsc::channel();
        app.launch("xbox",None,1024,600);
        app.keyboard.visible=true;app.gamepad.visible=false;
        dispatch(&mut app,Action::AppSwitcher,1024,600,&tx).unwrap();
        dispatch(&mut app,Action::Home,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Home);
        assert_eq!(app.parked_app,Some(ParkedApp{id:"xbox",controls:(true,false)}));
        assert!(!app.keyboard.visible&&!app.gamepad.visible);
        assert!(app.closing_to.is_none()&&app.pending_launch.is_none());
        dispatch(&mut app,Action::Settings,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Settings);assert!(app.parked_app.is_some());
        dispatch(&mut app,Action::Back,1024,600,&tx).unwrap();
        dispatch(&mut app,Action::ResumeApp,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Application("xbox"));
        assert!(app.keyboard.visible);assert!(app.parked_app.is_none());
        dispatch(&mut app,Action::Power,1024,600,&tx).unwrap();
        dispatch(&mut app,Action::Home,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Home);assert!(app.parked_app.is_some());
    }

    #[test]
    fn pc_mode_keeps_device_apps_and_storage_available() {
        let mut app=App::new(true,Rotation::R90);
        let (tx,_rx)=mpsc::channel();
        app.usb.mode="pc".into();
        app.open_files(FileKind::Storage);
        assert_eq!(app.page,Page::Files(FileKind::Storage));
        app.launch("xbox",None,1024,600);
        assert_eq!(app.page,Page::Application("xbox"));
        dispatch(&mut app,Action::Home,1024,600,&tx).unwrap();
        app.open_files(FileKind::Storage);
        assert!(app.parked_app.is_some());
        app.launch("xbox",None,1024,600);
        assert_eq!(app.page,Page::Application("xbox"));
        assert_eq!(app.usb.mode,"pc");
    }

    #[test]
    fn revoke_debug_requires_confirmation_and_defaults_to_cancel() {
        if BOARD.recovery==Recovery::Unavailable {return;}
        let mut app=App::new(true,Rotation::R90);
        let (tx,rx)=mpsc::channel();
        let select=|app:&mut App, action|dispatch(app,action,1024,600,&tx).unwrap();
        select(&mut app,Action::Defaults);
        select(&mut app,Action::Navigate(1));
        select(&mut app,Action::Open);
        assert_eq!(app.page,Page::RevokeDebug);
        select(&mut app,Action::Open);
        assert_eq!(app.page,Page::Defaults);
        select(&mut app,Action::ConfirmRevoke);
        assert!(rx.try_recv().is_err());
        select(&mut app,Action::RevokeDebug);
        app.preview=false;
        select(&mut app,Action::Navigate(1));
        select(&mut app,Action::Open);
        assert!(matches!(rx.try_recv(),Ok(Work::RevokeDebug)));
        assert!(app.busy && rx.try_recv().is_err());
    }

    #[test]
    fn launcher_and_guests_keep_separate_cards_and_close_independently() {
        let mut app=App::new(true,Rotation::R90);
        let(tx,_rx)=mpsc::channel();
        app.launch("box86",None,1024,600);
        for path in ["/volumes/SD/windows/first.exe","/volumes/SD/windows/second.exe"] {
            app.park_current(1024,600);
            app.launch("box86",Some(path.into()),1024,600);
            assert_eq!(app.app_path.as_deref(),Some(Path::new(path)));
            app.park_current(1024,600);
            app.launch("box86",None,1024,600);
            assert_eq!(app.page,Page::Application("box86"));
            assert!(app.app_path.is_none());
        }
        assert_eq!(app.cards.len(),2);
        dispatch(&mut app,Action::AppSwitcher,1024,600,&tx).unwrap();
        app.step_card(-1);
        assert_eq!(app.app_path.as_deref(),Some(Path::new("/volumes/SD/windows/second.exe")));
        dispatch(&mut app,Action::CloseApp,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Application("box86"));
        assert_eq!(app.cards.len(),1);
        assert!(app.app_path.is_none());
        app.park_current(1024,600);
        app.launch("box86",Some("/volumes/SD/windows/first.exe".into()),1024,600);
        assert_eq!(app.cards.len(),1);
    }

    #[test]
    fn dismissal_follows_foreground_history_and_keeps_dashboard_position() {
        let mut app=App::new(true,Rotation::R90);
        let (tx,_rx)=mpsc::channel();
        let action=|app:&mut App, a|dispatch(app,a,1024,600,&tx).unwrap();
        app.selected=app.tiles()[3];
        app.carousel=3.;
        app.settings_scroll=71;
        app.files_scroll=4;
        app.launch("books",None,1024,600);
        action(&mut app,Action::Home);
        app.launch("box86",None,1024,600);
        app.park_current(1024,600);
        app.launch("box86",Some("/volumes/SD/windows/test.exe".into()),1024,600);
        action(&mut app,Action::AppSwitcher);
        // A trip through the preview carousel cannot change return order.
        app.step_card(-1);
        app.step_card(1);
        action(&mut app,Action::CloseApp);
        assert_eq!(app.page,Page::Application("box86"));
        assert!(app.app_path.is_none());
        action(&mut app,Action::Back);
        // Back is forwarded to the collection. Only the switcher closes it.
        assert_eq!(app.page,Page::Application("box86"));
        assert!(app.app_path.is_none());
        action(&mut app,Action::AppSwitcher);
        action(&mut app,Action::CloseApp);
        assert_eq!(app.page,Page::Application("books"));
        action(&mut app,Action::AppSwitcher);
        action(&mut app,Action::CloseApp);
        assert_eq!(app.page,Page::Home);
        assert_eq!((app.selected_slot(),app.carousel,app.settings_scroll,app.files_scroll),(3,3.,71,4));
    }

    #[test]
    fn closing_a_preview_leaves_the_last_active_guest_running() {
        let mut app=App::new(true,Rotation::R90);
        let(tx,_rx)=mpsc::channel();
        app.launch("android",None,1024,600);
        app.park_current(1024,600);
        app.launch("android",Some("org.example.app".into()),1024,600);
        dispatch(&mut app,Action::AppSwitcher,1024,600,&tx).unwrap();
        app.step_card(1);
        dispatch(&mut app,Action::CloseApp,1024,600,&tx).unwrap();
        assert_eq!(app.page,Page::Application("android"));
        assert_eq!(app.app_path.as_deref(),Some(Path::new("org.example.app")));
    }

    #[test]
    fn parked_application_can_be_closed_from_home_without_resuming() {
        let mut app=App::new(true,Rotation::R90);let(tx,_rx)=mpsc::channel();
        app.launch("xbox",None,1024,600);
        dispatch(&mut app,Action::Home,1024,600,&tx).unwrap();
        assert!(app.parked_app.is_some());
        dispatch(&mut app,Action::CloseApp,1024,600,&tx).unwrap();
        assert!(app.parked_app.is_none());assert_eq!(app.page,Page::Home);
    }

    #[test]
    fn gesture_flow_animates_the_frame_without_a_title_or_action_buttons() {
        let assets=Assets::new();
        let (tx,_rx)=mpsc::channel();
        for (w,h) in [(640,480),(1024,600)] {
            let mut app=App::new(true,Rotation::R90);
            let mut screen=new_screen(File::open("/dev/null").unwrap(),w,h);
            let (width,height)=(w as i32,h as i32);
            let (x,y)=(width/2,height-2);
            app.selected=9;app.carousel=app.selected_slot() as f32;
            app.launch("box86",None,w,h);
            render(&mut screen,&mut app,&assets,0.,0.);
            assert!(app.hits.is_empty());
            let rows=h-APP_TOP as usize;
            let mut pixels=vec![0;w*rows*4];
            for (i,p) in pixels.chunks_exact_mut(4).enumerate(){
                p.copy_from_slice(&(0x120000u32+i as u32).to_le_bytes());
            }
            let frame=std::sync::Arc::new(pixels);
            app.flow.freeze(Some(frame.clone()));
            assert_eq!(app.edge_touch(Touch::Down(x,y),width,height),Some(None));
            assert_eq!(app.edge_touch(Touch::Move(x,y-106),width,height),Some(None));
            let at=app.flow.draw(&mut screen);
            assert!(at.w<width && at.w>width*3/4);
            let action=app.edge_touch(Touch::Up(x,y-116),width,height).flatten().unwrap();
            dispatch(&mut app,action,w,h,&tx).unwrap();
            assert!(app.animating(Instant::now()));
            for _ in 0..20 {app.flow.advance(0.02,true);}
            render(&mut screen,&mut app,&assets,0.,0.);
            assert_eq!(app.hits.len(),1);
            assert_eq!(app.hits[0].action,Action::ResumeApp);
            let card=app.hits[0].rect;
            assert_eq!(card.w,width*3/4);
            let dest=((card.y+card.h/2) as usize*w+x as usize)*4;
            let source=((card.h/2) as usize*rows/card.h as usize*w+w/2)*4;
            assert_eq!(&screen.pixels[dest..dest+4],&frame[source..source+4]);
            // Moving the card then cancelling leaves a live, selectable app.
            app.input(Event::Touch(Touch::Down(x,height/2)),width,height);
            app.input(Event::Touch(Touch::Move(x,height/2-90)),width,height);
            assert!(app.flow.draw(&mut screen).y<card.y);
            app.input(Event::Touch(Touch::Cancel),width,height);
            for _ in 0..20 {app.flow.advance(0.02,true);}
            assert_eq!(app.flow.draw(&mut screen),card);
            // Leaving Recent Apps preserves the last dashboard tile. Only
            // a swipe on the dashboard itself scrolls to its first tile.
            for (expected,slot) in [(Page::Home,app.selected_slot()),(Page::Home,0),(Page::Recent,0)] {
                app.edge_touch(Touch::Down(x,y),width,height);
                let action=app.edge_touch(Touch::Up(x,y-132),width,height).flatten().unwrap();
                dispatch(&mut app,action,w,h,&tx).unwrap();
                assert_eq!(app.page,expected);
                assert_eq!(app.selected_slot(),slot);
                assert_eq!(app.parked_app.unwrap().id,"box86");
                for _ in 0..20 {app.flow.advance(0.02,true);}
                render(&mut screen,&mut app,&assets,0.,0.02);
                if expected==Page::Home {assert!(app.hits.iter().all(|hit|matches!(hit.action,Action::Activate(_))));}
            }
            dispatch(&mut app,Action::ResumeApp,w,h,&tx).unwrap();
            app.flow.advance(0.016,false);
            let expanding=app.flow.draw(&mut screen);
            assert!(expanding.w>card.w && expanding.w<width);
            for _ in 0..20 {app.flow.advance(0.02,false);}
            assert!(app.flow.showing_app());
            assert_eq!(std::sync::Arc::strong_count(&frame),1);
        }
    }

    #[test]
    fn dashboard_swipe_resets_navigation_and_top_swipes_keep_controls_accessible() {
        let mut app=App::new(true,Rotation::R90);
        let (tx,_rx)=mpsc::channel();
        for page in [Page::Settings,Page::Device,Page::Files(FileKind::Storage),Page::Home] {
            app.page=page;app.selected=3;app.settings_scroll=77;app.info_scroll=5;app.files_scroll=8;
            app.edge_touch(Touch::Down(500,599),1024,600);
            let action=app.edge_touch(Touch::Up(500,455),1024,600).flatten().unwrap();
            dispatch(&mut app,action,1024,600,&tx).unwrap();
            assert_eq!(app.page,Page::Home);
            assert_eq!((app.selected_slot(),app.settings_scroll,app.info_scroll,app.files_scroll),(0,0,0,0));
        }
        app.launch("xbox",None,1024,600);
        for (x,action) in [(128,Action::Keyboard),(850,Action::Pad)] {
            assert_eq!(app.edge_touch(Touch::Down(x,3),1024,600),Some(None));
            assert_eq!(app.edge_touch(Touch::Up(x,150),1024,600),Some(Some(action)));
        }
        assert_eq!(app.input(Event::Key(0x13c),1024,600),Some(Action::AppSwitcher));
    }

    #[test]
    fn bottom_edge_swipe_parks_without_closing_and_card_tap_resumes() {
        let assets=Assets::new();
        for (w,h) in [(640,480),(1024,600)] {
            let mut app=App::new(true,Rotation::R90);
            let(tx,_rx)=mpsc::channel();
            let mut screen=new_screen(File::open("/dev/null").unwrap(),w,h);
            app.launch("xbox",None,w,h);
            app.keyboard.visible=true;
            let(x,y)=(w as i32/2,h as i32-3);
            assert_eq!(app.edge_touch(Touch::Down(x,y),w as i32,h as i32),Some(None));
            let action=app.edge_touch(Touch::Up(x,y-146),w as i32,h as i32);
            assert_eq!(action,Some(Some(Action::AppSwitcher)));
            dispatch(&mut app,action.flatten().unwrap(),w,h,&tx).unwrap();
            assert_eq!(app.page,Page::Recent);
            assert_eq!(app.parked_app.map(|p|p.id),Some("xbox"));
            assert!(app.closing_to.is_none());
            render(&mut screen,&mut app,&assets,0.,0.);
            let card=app.hits.iter().find(|hit|hit.action==Action::ResumeApp).unwrap().rect;
            let(x,y)=(card.x+card.w/2,card.y+card.h/2);
            for (dx,dy) in [(98,-114),(0,114),(102,0)] {
                app.input(Event::Touch(Touch::Down(x,y)),w as i32,h as i32);
                assert_eq!(app.input(Event::Touch(Touch::Up(x+dx,y+dy)),w as i32,h as i32),None);
            }
            app.input(Event::Touch(Touch::Down(x,y)),w as i32,h as i32);
            let action=app.input(Event::Touch(Touch::Up(x,y)),w as i32,h as i32);
            assert_eq!(action,Some(Action::ResumeApp));
            dispatch(&mut app,action.unwrap(),w,h,&tx).unwrap();
            assert_eq!(app.page,Page::Application("xbox"));
            assert!(app.keyboard.visible);
            dispatch(&mut app,Action::AppSwitcher,w,h,&tx).unwrap();
            render(&mut screen,&mut app,&assets,0.,0.);
            app.input(Event::Touch(Touch::Down(x,y)),w as i32,h as i32);
            let action=app.input(Event::Touch(Touch::Up(x,y-104)),w as i32,h as i32);
            assert_eq!(action,Some(Action::CloseApp));
            dispatch(&mut app,action.unwrap(),w,h,&tx).unwrap();
            assert_eq!(app.page,Page::Home);
            assert!(app.parked_app.is_none());
            render(&mut screen,&mut app,&assets,0.,0.);
            assert!(!app.hits.iter().any(|hit|matches!(hit.action,Action::ResumeApp|Action::CloseApp)));
            assert_eq!(app.edge_touch(Touch::Down(200,h as i32-4),w as i32,h as i32),Some(None));
            assert_eq!(app.edge_touch(Touch::Up(500,h as i32-10),w as i32,h as i32),Some(None));
        }
    }
}
