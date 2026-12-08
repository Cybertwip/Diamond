// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Alcatel 9006W entry point for the real Diamond dashboard renderer/artwork.
// The J36 main function and its hardware/service initialization are excluded
// by the alcatel-9006w Cargo feature.

mod fbdev;
mod input;

use super::{blend, fit_text, home_scene, icon, menu_card, text_width, Icon, Screen};
use fbdev::{Framebuffer, Rotation};
use input::{Event, Touch};
use std::{fs::{self, File, OpenOptions}, io::{self, Read, Write},
    os::unix::fs::PermissionsExt, path::{Path, PathBuf}, process::{Command, Stdio},
    sync::mpsc, thread, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};

const STATE_DIR: &str = "/run/mixos-userdata/mixos";
const SETTINGS: &str = "/run/mixos-userdata/mixos/alcatel-ui.settings";
const FILE_ROOT: &str = "/storage/Device";
const TARGET_HELPER: &str = "/sbin/mixos-target";
const FRAME_INTERVAL: Duration = Duration::from_millis(66);
const ICONS: [Icon; 6] = [Icon::Games, Icon::Media, Icon::Browser, Icon::Storage, Icon::Settings, Icon::Xbox];
const LABELS: [&str; 6] = ["Games", "Media", "Firefox", "Storage", "Settings", "Xbox"];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Page { Home, Application(usize), Storage, Settings, Device, Edl }

struct Options {
    preview: Option<PathBuf>, width: usize, height: usize, rotation: Option<Rotation>,
    preview_page: Page, preview_select: usize,
}

fn invalid(message: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidInput, message) }

fn options(args: &[String]) -> io::Result<Option<Options>> {
    let mut value = Options { preview: None, width: 600, height: 1024,
        rotation: None, preview_page: Page::Home, preview_select: 0 };
    let mut at = 0;
    while at < args.len() {
        let option = args[at].as_str();
        if option == "--help" || option == "-h" {
            if args.len() != 1 { return Err(invalid("--help must be used alone")); }
            println!("Diamond dashboard — Alcatel 9006W\n\n\
                dashboard [--rotation 0|90|180|270]\n\
                dashboard --render-preview FILE.ppm [--width 600 --height 1024]\n\
                          [--preview-page home|settings|device|edl] [--preview-select 0..5]\n\n\
                Normal mode opens fb0 and Goodix evdev, queries their actual layout/ranges,\n\
                and keeps the existing USB console independent. Preview renders the same\n\
                Diamond artwork without opening devices, reading sysfs, or running services.");
            return Ok(None);
        }
        at += 1;
        let argument = args.get(at).ok_or_else(|| invalid("missing option value"))?;
        match option {
            "--render-preview" => value.preview = Some(PathBuf::from(argument)),
            "--width" => value.width = argument.parse().map_err(|_| invalid("invalid preview width"))?,
            "--height" => value.height = argument.parse().map_err(|_| invalid("invalid preview height"))?,
            "--rotation" => value.rotation = Some(Rotation::parse(argument)?),
            "--preview-select" => value.preview_select = argument.parse().map_err(|_| invalid("invalid preview selection"))?,
            "--preview-page" => value.preview_page = match argument.as_str() {
                "home" => Page::Home, "settings" => Page::Settings,
                "device" => Page::Device, "edl" => Page::Edl,
                _ => return Err(invalid("unknown preview page")),
            },
            _ => return Err(invalid("unknown dashboard option; use --help")),
        }
        at += 1;
    }
    if !(320..=2048).contains(&value.width) || !(320..=2048).contains(&value.height)
        || value.width * value.height > 4 * 1024 * 1024 || value.preview_select >= home_scene::COUNT {
        return Err(invalid("preview dimensions or selected tile are outside their bounded range"));
    }
    if value.preview.is_none() && (value.width != 600 || value.height != 1024
        || value.preview_page != Page::Home || value.preview_select != 0) {
        return Err(invalid("preview settings require --render-preview"));
    }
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

#[derive(Clone)]
struct Status {
    kernel: String, battery: String, usb: String, uptime: String,
    brightness: Option<u32>, backlight: String,
}

impl Status {
    fn preview() -> Self {
        Self { kernel: "Preview: no kernel probed".into(), battery: "Preview".into(),
            usb: "Not probed in preview".into(), uptime: "Not probed".into(),
            brightness: None, backlight: "Not probed in preview".into() }
    }
    fn read() -> Self {
        let light = brightness();
        let battery = attribute("/sys/class/power_supply/battery/status");
        let capacity = attribute("/sys/class/power_supply/battery/capacity");
        Self {
            kernel: attribute("/proc/sys/kernel/osrelease"),
            battery: if capacity.parse::<u32>().is_ok_and(|n| n <= 100) { format!("{battery} {capacity}%") } else { battery },
            usb: usb_state(Path::new("/sys")).unwrap_or_else(|_| "Unavailable".into()),
            uptime: attribute("/proc/uptime").split_whitespace().next().unwrap_or("Unavailable").to_owned(),
            brightness: light.as_ref().ok().map(|(current, maximum)| current * 100 / maximum),
            backlight: light.map(|(current, maximum)| format!("{current} / {maximum}"))
                .unwrap_or_else(|e| format!("Unavailable: {e}")),
        }
    }
}

struct Assets { models: [home_scene::Model; 6] }
impl Assets { fn new() -> Self { Self { models: ICONS.map(home_scene::Model::new) } } }

#[derive(Clone, Copy)]
struct Rect { x: i32, y: i32, w: i32, h: i32 }
impl Rect { fn contains(self, x: i32, y: i32) -> bool { x >= self.x && y >= self.y && x < self.x+self.w && y < self.y+self.h } }

#[derive(Clone, Copy)]
enum Action { Select(usize), Open, Back, Home, Settings, Device, Brightness(i32), Theme, Rotate, Edl, ConfirmEdl, FilesBack }

struct Hit { rect: Rect, action: Action }

struct App {
    page: Page,
    selected: usize,
    carousel: f32,
    angles: [f32; 6],
    focus: [f32; 6],
    light: bool,
    rotation: Rotation,
    status: Status,
    display: String,
    touch: String,
    notice: String,
    notice_until: Instant,
    gesture: Option<(i32, i32, i32, i32, Instant)>,
    hits: Vec<Hit>,
    busy: bool,
    preview: bool,
    files: Vec<(String, String)>,
}

impl App {
    fn new(preview: bool, rotation: Rotation) -> Self {
        Self { page: Page::Home, selected: 0, carousel: 0., angles: [0.; 6], focus: [0.; 6],
            light: false, rotation, status: Status::preview(), display: String::new(),
            touch: if preview { "Not probed in preview".into() } else { "Waiting for Goodix evdev".into() },
            notice: String::new(), notice_until: Instant::now(), gesture: None, hits: Vec::new(),
            busy: false, preview, files: Vec::new() }
    }
    fn notice(&mut self, text: impl Into<String>) { self.notice = text.into(); self.notice_until = Instant::now() + Duration::from_secs(5); }
    fn hit(&mut self, rect: Rect, action: Action) { self.hits.push(Hit { rect, action }); }
    fn activate(&mut self) {
        self.page = match self.selected { 3 => Page::Storage, 4 => Page::Settings, n => Page::Application(n) };
        if self.page == Page::Storage { self.refresh_files(); }
    }
    fn refresh_files(&mut self) {
        self.files.clear();
        match fs::read_dir(FILE_ROOT) {
            Ok(entries) => {
                for entry in entries.take(64).filter_map(Result::ok) {
                    let Ok(kind) = entry.file_type() else { continue; };
                    let label = entry.file_name().to_string_lossy().chars()
                        .filter(|c| !c.is_control()).take(128).collect::<String>();
                    let detail = if kind.is_symlink() { "Link".into() }
                        else if kind.is_dir() { "Folder".into() }
                        else { entry.metadata().map(|m| format!("{} bytes", m.len())).unwrap_or_else(|_| "File".into()) };
                    self.files.push((label, detail));
                }
                self.files.sort();
            }
            Err(e) => self.notice(format!("Device files unavailable: {e}")),
        }
    }
    fn input(&mut self, event: Event, width: i32) -> Option<Action> {
        match event {
            Event::Key(code) => match code {
                103 | 105 | 115 => Some(Action::Select((self.selected + 5) % 6)),
                106 | 108 | 114 => Some(Action::Select((self.selected + 1) % 6)),
                28 => Some(if self.page == Page::Home { Action::Open } else { Action::Home }),
                1 | 116 | 158 => Some(Action::Back), 139 => Some(Action::Settings),
                172 => Some(Action::Home), _ => None,
            },
            Event::Touch(Touch::Cancel) => { self.gesture = None; None }
            Event::Touch(Touch::Down(x,y)) => { self.gesture = Some((x,y,0,0,Instant::now())); None }
            Event::Touch(Touch::Move(x,y)) => {
                if let Some((start_x,start_y,dx,dy,_)) = &mut self.gesture {
                    *dx = (*dx).max((x - *start_x).abs()); *dy = (*dy).max((y - *start_y).abs());
                }
                None
            }
            Event::Touch(Touch::Up(x,y)) => {
                let Some((start_x,start_y,max_dx,max_dy,started)) = self.gesture.take() else { return None; };
                let dx = x - start_x; let dy = y - start_y;
                if self.page == Page::Home && dx.abs() > (width / 10).max(35) && dx.abs() > dy.abs() {
                    return Some(Action::Select((self.selected + if dx < 0 { 1 } else { 5 }) % 6));
                }
                if dx.abs().max(max_dx) > 30 || dy.abs().max(max_dy) > 30 || started.elapsed() > Duration::from_secs(2) { return None; }
                self.hits.iter().rev().find(|hit| hit.rect.contains(start_x,start_y) && hit.rect.contains(x,y)).map(|hit| hit.action)
            }
        }
    }
}

fn save_preferences(app: &App) -> io::Result<()> {
    // This location is created on the RAM-backed /run filesystem by init.
    // It intentionally does not mount or update Android userdata.
    fs::create_dir_all(STATE_DIR)?;
    let temp = format!("{SETTINGS}.new");
    let mut file = OpenOptions::new().write(true).create(true).truncate(true).open(&temp)?;
    file.set_permissions(fs::Permissions::from_mode(0o600))?;
    writeln!(file, "theme={}\nrotation={}", if app.light { "light" } else { "dark" }, app.rotation.degrees())?;
    drop(file);
    fs::rename(temp, SETTINGS)
}

fn load_preferences(app: &mut App) {
    let Ok(text) = bounded_text(SETTINGS, 256) else { return; };
    for line in text.lines() {
        if line == "theme=light" { app.light = true; }
        if let Some(value) = line.strip_prefix("rotation=") {
            if let Ok(rotation) = Rotation::parse(value) { app.rotation = rotation; }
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

fn render(screen: &mut Screen, app: &mut App, assets: &Assets, phase: f32, delta: f32) {
    app.hits.clear();
    screen.light = app.light;
    let (w,h) = (screen.width as i32, screen.height as i32);
    screen.rounded_gradient(0,0,w,h,0,0x191919,0x050505);
    let drift = (phase * 0.5).sin() * 20.;
    screen.rounded_gradient(w-180+drift as i32,-90,300,240,100,0x252525,0x151515);
    // The Diamond mark, neutral background, atlas typography, shaded objects
    // and menu-card primitives are shared with the original Rust dashboard.
    let diamond = [(25.,22.),(38.,35.),(25.,48.),(12.,35.)];
    screen.triangle(diamond[0],diamond[1],diamond[2],0x65d8d0);
    screen.triangle(diamond[0],diamond[2],diamond[3],0xb0f3e7);
    screen.text_case(48,27,"DIAMOND",3,0xffffff);
    screen.text_case(50,57,"ALCATEL 9006W",1,0xaeb8c1);
    let battery = fit_text(&app.status.battery,1,(w-260).max(60));
    screen.text_case(w-18-text_width(battery,1),28,battery,1,0xc3d2d5);
    let clock = if app.preview { "PREVIEW".to_owned() } else {
        let seconds = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs();
        if seconds < 1577836800 { "TIME NOT SET".to_owned() }
        else { format!("{:02}:{:02} UTC",seconds/3600%24,seconds/60%60) }
    };
    screen.text_case(w-18-text_width(&clock,1),49,&clock,1,0x9aa7ae);
    if app.page != Page::Home {
        button(screen,app,Rect{x:20,y:91,w:92,h:42},"BACK",Action::Back,false);
        button(screen,app,Rect{x:w-112,y:91,w:92,h:42},"HOME",Action::Home,false);
    }
    let easing = (delta * 10.).clamp(0.,1.);
    app.carousel = (app.carousel + home_scene::offset(app.selected,app.carousel)*easing).rem_euclid(6.);
    for n in 0..6 {
        app.focus[n] += (if app.page == Page::Home && app.selected == n { 1. } else { 0. } - app.focus[n]) * easing;
        if n == app.selected { app.angles[n] = (app.angles[n] + delta * 1.25).rem_euclid(std::f32::consts::TAU); }
        else { app.angles[n] *= 1. - easing; }
    }
    match app.page {
        Page::Home => {
            for n in 0..6 {
                let (x,y,width,height) = home_scene::bounds(w,h-85,n,app.carousel);
                let value = match n { 3 => "Device files", 4 => "Display and system", _ => "Runtime not installed" };
                home_scene::tile(screen,&assets.models[n],(x,y+15,width,height),
                    if n == 5 { phase } else { app.angles[n] },app.focus[n],ICONS[n],LABELS[n],value);
                app.hit(Rect{x,y:y+15,w:width,h:height},if n == app.selected {Action::Open} else {Action::Select(n)});
            }
            button(screen,app,Rect{x:22,y:h-130,w:70,h:54},"<",Action::Select((app.selected+5)%6),false);
            button(screen,app,Rect{x:w/2-90,y:h-130,w:180,h:54},"OPEN",Action::Open,true);
            button(screen,app,Rect{x:w-92,y:h-130,w:70,h:54},">",Action::Select((app.selected+1)%6),false);
            screen.text_case((w-text_width("SWIPE TO SELECT  /  TAP TO OPEN",1))/2,h-48,
                "SWIPE TO SELECT  /  TAP TO OPEN",1,0xaab9bf);
        }
        Page::Settings => {
            screen.text_case(24,160,"SETTINGS",3,0xffffff);
            let margin=24; let gap=16; let cw=(w-2*margin-gap)/2;
            let card_h=((h-290)/4).clamp(76,132);
            let bright = app.status.brightness.map(|n| format!("{n}%")).unwrap_or_else(|| "Unavailable".into());
            card(screen,app,Rect{x:margin,y:216,w:cw,h:card_h},Icon::Brightness,"Brightness -",&bright,Action::Brightness(-10));
            card(screen,app,Rect{x:margin+cw+gap,y:216,w:cw,h:card_h},Icon::Brightness,"Brightness +",&bright,Action::Brightness(10));
            card(screen,app,Rect{x:margin,y:232+card_h,w:cw,h:card_h},Icon::Theme,"Theme",if app.light {"Light"} else {"Dark"},Action::Theme);
            card(screen,app,Rect{x:margin+cw+gap,y:232+card_h,w:cw,h:card_h},Icon::Joystick,"Orientation",&format!("{} degrees",app.rotation.degrees()),Action::Rotate);
            card(screen,app,Rect{x:margin,y:248+2*card_h,w:cw,h:card_h},Icon::Settings,"Device info","Live hardware",Action::Device);
            card(screen,app,Rect{x:margin+cw+gap,y:248+2*card_h,w:cw,h:card_h},Icon::Storage,"Enter EDL","Confirm to restart",Action::Edl);
            let y=280+3*card_h;
            wrapped(screen,24,y,"Display preferences are kept in RAM for this boot. The USB shell remains available.",1,w-48,0xa5b4bc);
        }
        Page::Device => {
            screen.text_case(24,160,"DEVICE INFO",3,0xffffff);
            let rows = [("Kernel",app.status.kernel.as_str()),("Framebuffer",app.display.as_str()),
                ("Touch",app.touch.as_str()),("USB console",app.status.usb.as_str()),
                ("Battery",app.status.battery.as_str()),("Backlight",app.status.backlight.as_str()),
                ("Uptime seconds",app.status.uptime.as_str())];
            let mut y=218;
            for (title,value) in rows {
                screen.text_case(24,y,title,2,0x86c7bf);
                y=wrapped(screen,24,y+24,value,1,w-48,0xe1e8e9)+24;
            }
            screen.text_case(24,h-52,"Software rendering through the Linux framebuffer.",1,0x9caeb4);
        }
        Page::Edl => {
            let y=(h/2-170).max(185);
            screen.rounded(22,y,w-44,320,22,0x292929);
            icon(screen,w/2-35,y+28,70,Icon::Storage,0xf0b16c);
            screen.text_case((w-text_width("ENTER QUALCOMM EDL?",2))/2,y+125,"ENTER QUALCOMM EDL?",2,0xffffff);
            wrapped(screen,48,y+166,"This restarts the tablet into its USB flashing mode. The display and console disconnect. Nothing is flashed by this action.",1,w-96,0xd1dadd);
            button(screen,app,Rect{x:42,y:y+255,w:(w-100)/2,h:45},"CANCEL",Action::Back,false);
            button(screen,app,Rect{x:w/2+8,y:y+255,w:(w-100)/2,h:45},"ENTER EDL",Action::ConfirmEdl,true);
        }
        Page::Storage => {
            screen.text_case(24,160,"DEVICE FILES",3,0xffffff);
            wrapped(screen,24,206,"RAM-backed files available to this boot. Internal Android partitions are not mounted by the dashboard.",1,w-48,0xaebdc4);
            let mut y=280;
            if app.files.is_empty() {
                icon(screen,w/2-60,y+35,120,Icon::Storage,0xd4a07a);
                screen.text_case((w-text_width("NO FILES",2))/2,y+190,"NO FILES",2,0xf0f0f0);
                screen.text_case((w-text_width(FILE_ROOT,1))/2,y+223,FILE_ROOT,1,0x9aaeb5);
            } else {
                for (name,detail) in app.files.iter().take(((h-350)/60).max(1) as usize) {
                    screen.rounded(24,y,w-48,48,10,0x292929);
                    screen.text_case(36,y+10,fit_text(name,1,w-72),1,0xffffff);
                    screen.text_case(36,y+27,detail,1,0xa1b8bf); y+=60;
                }
            }
        }
        Page::Application(n) => {
            let cx=w/2; let cy=(h/3).max(220);
            assets.models[n].draw(screen,cx as f32,cy as f32,190.,phase*0.6);
            let title=LABELS[n];
            screen.text_case(cx-text_width(title,3)/2,cy+125,title,3,0xffffff);
            let message=match n {
                0 => "The Diamond game launcher needs an installed ARM Linux game runtime and a prepared game library. This boot image does not contain either.",
                1 => "The Diamond media player runtime is not installed in this boot image. Audio and video playback are not enabled yet.",
                2 => "Firefox is not installed in this boot image. A compatible userspace, network connection and browser runtime are required before it can launch.",
                _ => "The Xbox application runtime is not installed in this boot image. This tile preserves Diamond's original launcher artwork; it does not emulate a console.",
            };
            wrapped(screen,38,cy+184,message,2,w-76,0xb9c9cf);
            button(screen,app,Rect{x:w/2-110,y:h-118,w:220,h:52},"BACK TO HOME",Action::Home,false);
        }
    }
    if app.busy || Instant::now() < app.notice_until {
        let text = if app.busy { "Applying system action..." } else { app.notice.as_str() };
        let y=h-77;
        screen.rounded(18,y,w-36,43,10,0x36413f);
        screen.text_case(30,y+16,fit_text(text,1,w-60),1,0xffffff);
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
    let mut app=App::new(true,options.rotation.unwrap_or(Rotation::R0));
    app.page=options.preview_page; app.selected=options.preview_select;
    app.carousel=app.selected as f32; app.focus[app.selected]=1.;
    app.display=format!("{}x{} preview canvas; no fbdev opened",options.width,options.height);
    render(&mut screen,&mut app,&Assets::new(),0.65,0.);
    write_ppm(&mut output,&screen)
}

enum Work { Brightness(u32), Edl }

fn action_worker() -> (mpsc::Sender<Work>,mpsc::Receiver<Result<String,String>>) {
    let (send,work)=mpsc::channel();
    let (done,receive)=mpsc::channel();
    thread::spawn(move || while let Ok(action)=work.recv() {
        let result=match action {
            Work::Brightness(value) => set_brightness(value).map(|_|format!("Brightness set to {value}%")).map_err(|e|e.to_string()),
            Work::Edl => {
                // No shell, BusyBox reboot flags, register pokes or alternate
                // fallback: the packaged target helper owns identity+sync+EDL.
                match Command::new(TARGET_HELPER).arg("edl").stdin(Stdio::null()).output() {
                    Ok(output) => {
                        let text=String::from_utf8_lossy(&output.stderr).trim().to_owned();
                        if output.status.success() { Err("Restart helper returned; EDL entry is not confirmed".into()) }
                        else { Err(if text.is_empty() {format!("EDL helper exited {}",output.status)} else {text}) }
                    }
                    Err(e) => Err(format!("Cannot start EDL helper: {e}")),
                }
            }
        };
        if done.send(result).is_err() { break; }
    });
    (send,receive)
}

fn run_live(options: Options) -> io::Result<()> {
    let mut app=App::new(false,Rotation::R0);
    load_preferences(&mut app);
    if let Some(rotation)=options.rotation {app.rotation=rotation;}
    let mut framebuffer=Framebuffer::open(app.rotation)?;
    let (width,height)=framebuffer.dimensions();
    let mut screen=new_screen(framebuffer.file_clone()?,width,height);
    let mut inputs=input::Input::new(framebuffer.layout.width,framebuffer.layout.height,app.rotation);
    app.display=format!("{} {}: visible {}x{}, stride {}, {} bpp; R{}:{} G{}:{} B{}:{} A{}:{}",
        framebuffer.path,framebuffer.id,framebuffer.layout.width,framebuffer.layout.height,
        framebuffer.layout.stride,framebuffer.layout.bytes_per_pixel*8,
        framebuffer.layout.red.offset,framebuffer.layout.red.length,
        framebuffer.layout.green.offset,framebuffer.layout.green.length,
        framebuffer.layout.blue.offset,framebuffer.layout.blue.length,
        framebuffer.layout.alpha.offset,framebuffer.layout.alpha.length);
    eprintln!("Diamond Alcatel UI: {}",app.display);
    eprintln!("Diamond: rotation {}; CPU renderer; J36 services disabled",app.rotation.degrees());
    let assets=Assets::new();
    let (status_tx,status_rx)=mpsc::sync_channel(1);
    thread::spawn(move || loop {
        if let Err(mpsc::TrySendError::Disconnected(_))=status_tx.try_send(Status::read()) {break;}
        thread::sleep(Duration::from_secs(1));
    });
    let (work,result)=action_worker();
    let started=Instant::now();
    let mut previous=Instant::now();
    let mut ready=false;
    loop {
        let frame_started=Instant::now();
        let delta=frame_started.duration_since(previous).as_secs_f32().min(0.2);
        previous=frame_started;
        while let Ok(status)=status_rx.try_recv() {app.status=status;}
        while let Ok(result)=result.try_recv() {
            app.busy=false;
            match result {Ok(message)=>app.notice(message),Err(error)=>{eprintln!("Diamond: {error}");app.notice(error);}}
        }
        for event in inputs.poll() {
            if let Some(action)=app.input(event,screen.width as i32) {
                match action {
                    Action::Select(index) => {if app.page==Page::Home {app.selected=index;}},
                    Action::Open => app.activate(),
                    Action::Back => app.page=if app.page==Page::Edl || app.page==Page::Device {Page::Settings} else {Page::Home},
                    Action::Home => app.page=Page::Home,
                    Action::Settings => app.page=Page::Settings,
                    Action::Device => app.page=Page::Device,
                    Action::Edl => {if !app.busy {app.page=Page::Edl;}},
                    Action::ConfirmEdl => {
                        if app.page==Page::Edl && !app.busy {
                            work.send(Work::Edl).map_err(|_|io::Error::other("system worker stopped"))?;
                            app.busy=true;
                        }
                    }
                    Action::Brightness(change) => {
                        if !app.busy {
                            if let Some(value)=app.status.brightness {
                                let value=(value as i32+change).clamp(5,100) as u32;
                                work.send(Work::Brightness(value)).map_err(|_|io::Error::other("system worker stopped"))?;
                                app.busy=true;
                            } else {app.notice("Backlight control unavailable");}
                        }
                    }
                    Action::Theme => {
                        app.light=!app.light;
                        if let Err(error)=save_preferences(&app) {app.notice(format!("Theme kept in memory: {error}"));}
                    }
                    Action::Rotate => {
                        app.rotation=match app.rotation {Rotation::R0=>Rotation::R90,Rotation::R90=>Rotation::R180,
                            Rotation::R180=>Rotation::R270,Rotation::R270=>Rotation::R0};
                        framebuffer.rotation=app.rotation;
                        inputs.set_rotation(app.rotation);
                        let (width,height)=framebuffer.dimensions();
                        screen=new_screen(framebuffer.file_clone()?,width,height);
                        app.gesture=None;
                        if let Err(error)=save_preferences(&app) {app.notice(format!("Orientation kept in memory: {error}"));}
                    }
                    Action::FilesBack => app.page=Page::Home,
                }
            }
        }
        app.touch=inputs.description.clone();
        render(&mut screen,&mut app,&assets,started.elapsed().as_secs_f32(),delta);
        framebuffer.present(&screen.pixels)?;
        if !ready {
            // This means one fbdev commit returned successfully, not a claim
            // that a human has verified the panel or touch hardware.
            eprintln!("Diamond: first framebuffer commit completed; home UI running");
            let _=fs::write("/run/mixos-ui-ready","fbdev-commit-completed\n");
            ready=true;
        }
        if let Some(wait)=FRAME_INTERVAL.checked_sub(frame_started.elapsed()) {thread::sleep(wait);}
    }
}

pub fn run() -> io::Result<()> {
    let args=std::env::args().skip(1).collect::<Vec<_>>();
    let Some(options)=options(&args)? else {return Ok(());};
    if let Some(path)=options.preview.clone() {preview(options,&path)} else {run_live(options)}
}

#[cfg(test)]
mod tests {
    use super::*;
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
        assert!(app.input(Event::Touch(Touch::Up(350,520)),600).is_none());
        app.input(Event::Touch(Touch::Down(350,520)),600);
        app.input(Event::Touch(Touch::Cancel),600);
        assert!(app.input(Event::Touch(Touch::Up(350,520)),600).is_none());
        app.input(Event::Touch(Touch::Down(350,520)),600);
        app.input(Event::Touch(Touch::Move(450,520)),600);
        assert!(app.input(Event::Touch(Touch::Up(350,520)),600).is_none());
        app.input(Event::Touch(Touch::Down(350,520)),600);
        assert!(matches!(app.input(Event::Touch(Touch::Up(350,520)),600),Some(Action::ConfirmEdl)));
    }
    #[test]
    fn a_swipe_navigates_without_launching_an_application() {
        let mut app=App::new(true,Rotation::R0);
        app.input(Event::Touch(Touch::Down(400,400)),600);
        assert!(matches!(app.input(Event::Touch(Touch::Up(100,410)),600),Some(Action::Select(1))));
        assert_eq!(app.page,Page::Home);
    }
}
