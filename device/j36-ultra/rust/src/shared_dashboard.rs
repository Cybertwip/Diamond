// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The dashboard's presentation is shared by the J36 and touch/phone adapters.
// This module receives values and draws pixels; it never probes a device,
// starts an application, or chooses a board-specific service.
use super::{blend, fit_text, home_scene, icon, localization, menu_card, text_width, Icon, Screen};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect { pub x: i32, pub y: i32, pub w: i32, pub h: i32 }

impl Rect {
    /// Visual-only press enlargement, centered and limited by the surrounding
    /// layout gap. Never use this rectangle for input or scroll calculation.
    pub fn pressed(self, active:bool, max_x:i32, max_y:i32)->Self {
        if !active || self.w<=0 || self.h<=0 {return self;}
        let dx=((self.w+49)/50).clamp(0,max_x.max(0));
        let dy=((self.h+49)/50).clamp(0,max_y.max(0));
        Self{x:self.x-dx,y:self.y-dy,w:self.w+2*dx,h:self.h+2*dy}
    }
}

pub const HOME_COUNT: usize = home_scene::COUNT;
/// Stable semantic identity for each dashboard settings card. Board-specific
/// adapters supply values and perform side effects without their own numbering.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Setting {
    Volume, HiddenItems, AudioOutput, Brightness, Input, Usb, GamepadProtocol, Wifi, DateTime,
    DeviceInfo, Language, WarmBoot, Theme, Power, Recovery, Notifications, PasscodeLock,
    #[cfg(not(feature = "touch-dashboard"))]
    AutoLock,
}

const SETTINGS: &[Setting] = {
    use Setting::*;
    &[Volume, HiddenItems, AudioOutput, Brightness, Input, Usb, GamepadProtocol, Wifi, DateTime,
      DeviceInfo, Language, WarmBoot, Theme, Power, Recovery, Notifications, PasscodeLock,
      #[cfg(not(feature = "touch-dashboard"))]
      AutoLock]
};
pub const SETTINGS_COUNT: usize = SETTINGS.len();

impl Setting {
    pub fn at(index: usize) -> Option<Self> { SETTINGS.get(index).copied() }
    #[cfg(any(test, feature = "touch-dashboard"))]
    pub fn index(self) -> usize {
        SETTINGS.iter().position(|&entry| entry == self).expect("setting in catalog")
    }
    fn appearance(self) -> (Icon, &'static str) {
        match self {
            Self::Volume => (Icon::Volume, "VOLUME"),
            Self::HiddenItems => (Icon::Storage, "SHOW HIDDEN ITEMS"),
            Self::AudioOutput => (Icon::Headphones, "AUDIO OUTPUT"),
            Self::Brightness => (Icon::Brightness, "BRIGHTNESS"),
            Self::Input => (Icon::Joystick, "INPUT"),
            Self::Usb => (Icon::Storage, "USB"),
            Self::GamepadProtocol => (Icon::Joystick, "GAMEPAD"),
            Self::Wifi => (Icon::Wifi, "WI-FI"),
            Self::DateTime => (Icon::Clock, "DATE / TIME"),
            Self::DeviceInfo => (Icon::Settings, "DEVICE INFO"),
            Self::Language => (Icon::Settings, "LANGUAGE"),
            Self::WarmBoot => (Icon::Clock, "WARM BOOT"),
            Self::Theme => (Icon::Theme, "THEME"),
            Self::Power => (Icon::Settings, "POWER"),
            Self::Recovery => (Icon::Settings, "RESTORE / RECOVERY"),
            Self::Notifications => (Icon::Notifications, "NOTIFICATIONS"),
            Self::PasscodeLock => (Icon::Settings, "PASSCODE LOCK"),
            #[cfg(not(feature = "touch-dashboard"))]
            Self::AutoLock => (Icon::Clock, "AUTO-LOCK"),
        }
    }
    pub fn adjustable(self) -> bool {
        match self {
            Self::Volume | Self::Brightness => true,
            #[cfg(not(feature = "touch-dashboard"))]
            Self::AutoLock => true,
            _ => false,
        }
    }
}

pub fn settings_rows(mut value: impl FnMut(Setting) -> String) -> [(Icon, &'static str, String); SETTINGS_COUNT] {
    std::array::from_fn(|i| {
        let setting = SETTINGS[i];
        let (icon, title) = setting.appearance();
        (icon, title, value(setting))
    })
}

pub fn settings_percent(value: Option<u32>) -> String {
    value.map_or_else(|| "UNAVAILABLE".into(), |p| format!("{}%", p.min(100)))
}

pub fn settings_hints(index: usize) -> &'static [(&'static str, &'static str)] {
    if Setting::at(index).is_some_and(Setting::adjustable) {
        &[("PAD","SELECT"),("A","+"),("X","-"),("B","BACK")]
    } else if Setting::at(index)==Some(Setting::GamepadProtocol) {
        &[("PAD","SELECT"),("A","CHANGE"),("B","BACK")]
    } else {
        &[("PAD","SELECT"),("A","OPEN"),("B","BACK")]
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SettingDirection { Up, Left, Right, Down }

impl SettingDirection {
    pub fn from_key(key: u16) -> Option<Self> {
        match key { 103 => Some(Self::Up), 105 => Some(Self::Left),
            106 => Some(Self::Right), 108 => Some(Self::Down), _ => None }
    }
}

/// Navigate the same two-column grid on both boards. The final full-width
/// card can be entered from either column; arrows never wrap into another row.
pub fn settings_move(index: usize, direction: SettingDirection) -> usize {
    settings_move_in(index,direction,SETTINGS_COUNT)
}

pub fn settings_move_in(index: usize, direction: SettingDirection, count: usize) -> usize {
    if count == 0 { return 0; }
    let last = count - 1;
    let index = index.min(last);
    let col = index % 2;
    match direction {
        SettingDirection::Up => if index >= 2 { index - 2 } else { index },
        SettingDirection::Down => if index / 2 < last / 2 { (index + 2).min(last) } else { index },
        SettingDirection::Left => index - col,
        SettingDirection::Right => (index + 1 - col).min(last),
    }
}

fn settings_card(width: i32, y: i32, height: i32, index: usize, count: usize) -> Rect {
    let spread = count % 2 == 1 && index + 1 == count;
    let inner = (width - 48).max(0);
    let left = (inner - 8).max(0) / 2;
    let right = (inner - left - 8).max(0);
    let (x, w) = if spread { (24, inner) } else if index % 2 == 0 { (24, left) }
        else { (24 + left + 8, right) };
    Rect { x, y, w, h: height }
}
pub const HOME_ICONS: [Icon; HOME_COUNT] = [Icon::Games, Icon::Media, Icon::Storage, Icon::Settings, Icon::Xbox, Icon::Alice, Icon::Phone, Icon::Games, Icon::Games, Icon::Camera, Icon::Games, Icon::Media, Icon::Settings];
pub const HOME_MESHES: [home_scene::HomeMesh; HOME_COUNT] = {
    use home_scene::HomeMesh::*;
    [Games, Media, Storage, Settings, Xbox, Alice, Phone, Android, Windows, Camera, NeoGeo, Books, Vault]
};
pub const HOME_LABELS: [&str; HOME_COUNT] = ["Virtua", "MEDIA", "STORAGE", "SETTINGS", "Xbox", "Alice", "Phone", "Android", "Windows", "CAMERA", "NeoGeo", "Books", "Vault"];

pub fn background(screen: &mut Screen, phase: f32) {
    let (w, h) = (screen.width as i32, screen.height as i32);
    screen.rounded_gradient(0, 0, w, h, 0, 0x191919, 0x050505);
    let drift = (phase * 0.5).sin() * 20.;
    screen.rounded_gradient(w - 180 + drift as i32, -90, 300, 240, 100, 0x252525, 0x151515);
}

pub fn divider(screen: &mut Screen) {
    screen.rect(24, 35, screen.width as i32 - 48, 1, 0x383838);
}

pub fn title(screen: &mut Screen, label: &str) {
    screen.text(24, 49, label, 2, 0xb7c4d9);
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Cellular {
    pub available: bool,
    pub registered: bool,
    pub quality: Option<u8>,
    pub active_call: bool,
}

pub struct StatusBar<'a> {
    pub clock: &'a str,
    pub battery: &'a str,
    pub charging: bool,
    pub connected: bool,
    pub signal: Option<i32>,
    // None means that this board has no phone capability. Some(unknown) draws
    // an explicit unknown antenna, and remains a useful touch target for Phone.
    pub cellular: Option<Cellular>,
}

pub fn battery_percent(label:&str)->Option<u8> {
    let digits = label.trim().trim_start_matches('+').trim_start_matches('~').trim_end_matches('%');
    digits.parse::<u8>().ok().filter(|value|*value<=100)
}
pub fn battery_color(percent:u8)->u32 {
    match percent {80..=255=>0x4eaeff,50..=79=>0x62db92,20..=49=>0xf3cb52,_=>0xf16f72}
}
pub fn battery_width(label:&str)->i32 {
    if battery_percent(label).is_some(){54+text_width("100%",2)}else{46}
}

fn battery_meter(screen:&mut Screen,right:i32,label:&str,charging:bool) {
    let percent=battery_percent(label);
    let color=percent.map(battery_color).unwrap_or(0x8995a6);
    let x=right-44;
    screen.rounded_colors(x,7,40,20,5,color,color);
    screen.rounded_colors(x+2,9,36,16,3,0x17202b,0x17202b);
    screen.rounded_colors(x+40,13,4,8,2,color,color);
    if let Some(value)=percent {
        let fill=(32*i32::from(value)+50)/100;
        if fill>0 {screen.rounded_colors(x+4,11,fill,12,2,color,color);}
        let text=format!("{value}%");
        screen.text_case(x-6-text_width(&text,2),10,&text,2,color);
    } else if label.contains("NO BAT") {
        screen.text_case(x+14,10,"X",2,color);
        return;
    } else if !charging {
        // A detected battery without a calibrated gauge stays visible. Raw
        // voltage belongs in Device Info; it cannot establish a percentage.
        for n in 0..4 {screen.rect(x+6+n*8,14,4,5,0x657184);}
        screen.text_case(x+14,9,"?",2,0xd5deea);
    }
    if charging {
        // Center the bolt inside the cell. Its dark edge keeps the same
        // silhouette over an empty, partially filled or full battery.
        let c = (x + 20) as f32;
        screen.triangle((c+5.,9.), (c-8.,19.), (c+2.,19.), 0x17202b);
        screen.triangle((c-5.,25.), (c+8.,15.), (c-2.,15.), 0x17202b);
        screen.triangle((c+4.,10.), (c-6.,18.), (c+1.,18.), 0xffffff);
        screen.triangle((c-4.,24.), (c+6.,16.), (c-1.,16.), 0xffffff);
    }
}

pub fn status_bar(s: &mut Screen, state: StatusBar<'_>) -> Option<Rect> {
    let w = s.width as i32;
    let level = state.signal.filter(|_| state.connected).map(|r| if r >= -55 {4} else if r >= -67 {3} else if r >= -78 {2} else {1}).unwrap_or(0);
    for i in 0..4 { s.rect(24+i*5,20-i*3,3,3+i*3,if i<level {0x71e6ba} else {0x55566f}); }
    let clock = localization::translate(state.clock);
    let connection = localization::translate(if state.connected {"WI-FI"} else {"OFFLINE"});
    let phone_width = if state.cellular.is_some() { 54 } else { 0 };
    let battery_space=battery_width(state.battery);
    let scale = if text_width(clock,2)+text_width(connection,2)+battery_space+96+phone_width<=w {2} else {1};
    let battery_x = w-24-battery_space;
    let center = (w/2-text_width(clock,scale)/2).max(56);
    let y = 16-7*scale/2;
    s.text_case(48,y,fit_text(connection,scale,center-56),scale,0xa3a4c8);
    s.text_case(center,y,fit_text(clock,scale,battery_x-center-8-phone_width),scale,0xf0efff);
    battery_meter(s,w-24,state.battery,state.charging);
    state.cellular.map(|cell| {
        let x = battery_x-phone_width;
        let accent = if cell.active_call {0xffce7d} else {0x71e6ba};
        let antenna = if cell.available && cell.registered {accent} else {0x85869e};
        // Registration is shown by the antenna color; RF reception can be
        // measured while searching or unregistered. Never draw stale bars.
        s.rect(x+6,12,2,11,antenna);
        for d in 0..5 { s.rect(x+2+d,8+d,1,1,antenna); s.rect(x+11-d,8+d,1,1,antenna); }
        s.rect(x+3,24,8,1,antenna);
        if let Some(quality)=cell.quality.filter(|value| *value<=100).filter(|_|cell.available) {
            let bars = (u32::from(quality)*4).div_ceil(100) as i32;
            let colors = [0xef6467,0xf4a355,0xe8cf58,0x71e6ba];
            for i in 0..4 {s.rect(x+18+i*6,22-i*4,4,3+i*4,if i<bars {colors[i as usize]} else {0x55566f});}
        } else {
            s.text_case(x+23,10,if cell.available&&!cell.registered {"-"} else {"?"},2,0x85869e);
        }
        Rect{x:x-3,y:0,w:phone_width,h:34}
    })
}

pub fn hints(s:&mut Screen,x:i32,y:i32,width:i32,hints:&[(&str,&str)])->Vec<Rect>{hints_for(s,x,y,width,hints,true)}
pub fn hints_for(s: &mut Screen, mut x: i32, y: i32, width: i32, hints: &[(&str,&str)],controller:bool) -> Vec<Rect> {
    let mut areas=Vec::with_capacity(hints.len());
    if hints.is_empty() {return areas;}
    let badge=|key:&str| if !controller||key.is_empty(){0}else if key=="MENU" {40} else {24};
    let spacing=|key:&str|if badge(key)==0{26}else{18};
    let fixed:i32=hints.iter().map(|(key,_)|badge(key)+spacing(key)).sum();
    let scale=if fixed+hints.iter().map(|(_,label)|text_width(localization::translate(label),2)).sum::<i32>()<=width {2} else {1};
    let mut room=width;
    for (i,&(key,label)) in hints.iter().enumerate() {
        let cap=badge(key);
        let label=localization::translate(label);
        let reserved:i32=hints[i+1..].iter().map(|(k,l)|badge(k)+spacing(k)+text_width(localization::translate(l),scale)).sum();
        let label=fit_text(label,scale,(room-reserved-cap-if cap==0{spacing(key)}else{12}).max(0));
        let fill=match key {"A"=>0x81e2b3,"B"=>0xffa2a0,"X"=>0x9bc6ff,"Y"=>0xf7ce7b,_=>0xc4cddd};
        if cap>0{s.rounded_colors(x,y,cap,24,if key=="PAD" {6} else {12},fill,blend(fill,0x334858,0.16));}
        if cap>0&&key=="PAD" {s.rect(x+10,y+4,4,16,0x243443);s.rect(x+4,y+10,16,4,0x243443);}
        else if cap>0 {
            let glyph=if key=="MENU" {1} else {2};
            s.text_case(x+(cap-text_width(key,glyph))/2,y+(24-7*glyph)/2,key,glyph,0x162537);
        }
        if cap==0{s.rounded(x-4,y-4,text_width(label,scale)+20,32,7,0x303941);}
        s.text_case(x+cap+6,y+(24-7*scale)/2,label,scale,0xe5edf5);
        let used=cap+spacing(key)+text_width(label,scale);
        areas.push(if cap==0{Rect{x:x-4,y:y-4,w:text_width(label,scale)+20,h:32}}else{Rect{x,y:y-4,w:(used-6).max(cap),h:32}});
        x+=used;room-=used;
    }
    areas
}

// The system notification card is identical on controller and touch dashboards.
// Only the action hint differs. Keep layout independent of screen ownership.
pub fn system_notice_bounds(width:i32,elapsed:f32)->Rect {
    let w=(width-32).min(420).max(1);
    let progress=(elapsed/0.45).clamp(0.,1.).min(((6.-elapsed)/0.35).clamp(0.,1.));
    let y=-76+(88.*progress*progress*(3.-2.*progress)).round() as i32;
    Rect{x:(width-w)/2,y,w,h:72}
}
pub fn system_notice(screen:&mut Screen,message:&str,elapsed:f32,action:Option<&str>,controller:bool) {
    let Rect{x,y,w,h}=system_notice_bounds(screen.width as i32,elapsed);
    screen.rounded_gradient(x,y,w,h,13,0x355d86,0x182c48);
    screen.rounded(x+9,y+10,4,52,2,0x79e9c4);
    let message=localization::translate(message);
    let first=fit_text(message,2,w-35);
    let second=fit_text(message[first.len()..].trim_start(),2,w-35);
    screen.text_case(x+22,y+9,first,2,0xf4f6ff);
    screen.text_case(x+22,y+27,second,2,0xf4f6ff);
    if let Some(action)=action {hints_for(screen,x+22,y+45,w-35,&[("Y",action)],controller);}
}

#[test]
fn system_notice_has_j36_geometry_and_smoothstep() {
    assert_eq!(system_notice_bounds(1024,0.),Rect{x:302,y:-76,w:420,h:72});
    assert_eq!(system_notice_bounds(1024,0.45),Rect{x:302,y:12,w:420,h:72});
    assert_eq!(system_notice_bounds(640,3.).y,12);
    assert_eq!(system_notice_bounds(640,6.).y,-76);
    assert_eq!(system_notice_bounds(320,1.).w,288);
}

// Both board adapters provide measured data to this same native Wi-Fi view.
// Supplicant ownership and credentials remain outside the renderer.
pub struct WifiNetwork<'a> {
    pub ssid:&'a str,pub secure:bool,pub supported:bool,pub signal:i32,pub connected:bool,
}
pub fn wifi_panel(s:&mut Screen,message:&str,networks:&[WifiNetwork<'_>],selection:usize)->Vec<(usize,Rect)> {
    let visible=wifi_visible(s.height as i32);
    wifi_panel_from(s,message,networks,selection.saturating_sub(visible.saturating_sub(1)),Some(selection))
}
pub fn wifi_visible(height:i32)->usize {((height-196)/42).max(1) as usize}
pub fn wifi_panel_from(s:&mut Screen,message:&str,networks:&[WifiNetwork<'_>],start:usize,selection:Option<usize>)->Vec<(usize,Rect)> {
    wifi_panel_from_pressed(s,message,networks,start,selection,None)
}
pub fn wifi_panel_from_pressed(s:&mut Screen,message:&str,networks:&[WifiNetwork<'_>],start:usize,selection:Option<usize>,pressed:Option<usize>)->Vec<(usize,Rect)> {
    let(w,h)=(s.width as i32,s.height as i32);
    s.rounded(12,86,w-24,h-100,16,0x101e34);
    s.text(24,98,"WI-FI",3,0xf0efff);
    s.text_case(24,128,fit_text(localization::translate(message),1,w-48),1,0x71e6ba);
    let row=42;let visible=wifi_visible(if selection.is_some(){h}else{h-24});
    let start=start.min(networks.len().saturating_sub(visible));
    let mut hits=Vec::new();
    for(i,net)in networks.iter().enumerate().skip(start).take(visible) {
        let y=150+(i-start) as i32*row;let selected=selection==Some(i);
        let visual=Rect{x:24,y,w:w-48,h:row-5}.pressed(pressed==Some(i),10,2);
        s.rounded_gradient(visual.x,visual.y,visual.w,visual.h,10,if selected{0x287cba}else{0x304867},if selected{0x174f91}else{0x1d2d49});
        let level=if net.signal==0{0}else if net.signal>=-55{4}else if net.signal>=-67{3}else if net.signal>=-78{2}else{1};
        for bar in 0..4{s.rounded(36+bar*5,y+26-bar*4,3,4+bar*4,1,if bar<level{0x71e6ba}else{0x596780});}
        let right=if net.secure{w-65}else{w-35};
        s.text_case(66,y+7,fit_text(net.ssid,2,(right-66).max(6)),2,if net.supported{0xffffff}else{0xaeb9c9});
        if net.connected{s.text(66,y+24,"CONNECTED",1,0x71e6ba);}
        else if !net.supported{s.text(66,y+24,"UNSUPPORTED SECURITY",1,0xffb899);}
        if net.secure {
            s.rounded(w-52,y+9,12,12,5,0xdbe8ff);s.rounded(w-49,y+12,6,9,2,0x243955);
            s.rounded(w-55,y+16,18,14,3,0xdbe8ff);s.rounded(w-48,y+20,4,6,2,0x243955);
        }
        hits.push((i,Rect{x:24,y,w:w-48,h:row-5}));
    }
    if networks.is_empty(){s.text(28,162,"NO NETWORKS FOUND",2,0xaeb9c9);}
    hits
}

/// One frozen app frame. Native scanout may include row padding. Touch
/// frames are tight XRGB and travel with the GPU batch without a CPU resize.
pub fn app_card(screen: &mut Screen, rect: Rect, frame: Option<&std::sync::Arc<Vec<u8>>>,
                rows: usize, stride: usize, focused: bool) {
    let Rect{x,y,w,h}=rect;
    let width=screen.width;
    let height=screen.height;
    if w<=0 || h<=0 || y+h<=0 || y>=height as i32 { return; }
    screen.rounded(x-5,y-1,w+10,h+13,9,0x090d18);
    screen.rounded(x-3,y-3,w+6,h+6,6,if focused {0x97b9ff}else{0x535d76});
    let Some(pixels)=frame.filter(|p| rows>0 && stride>=width*4 && stride.checked_mul(rows)==Some(p.len())) else {
        // A just-started app might not have produced its first frame yet.
        screen.rect(x,y,w,h,0x151a26);
        for i in -1..=1 { screen.rounded(x+w/2+i*14-3,y+h/2-3,6,6,3,0xa4b2c8); }
        return;
    };
    #[cfg(feature="touch-dashboard")]
    if let Some(gpu)=&mut screen.gpu {
        if gpu.app_quad(pixels.len(), (width,rows), (width,height), [x,y,x+w,y+h]).is_ok() {
            gpu.app_pixels=Some(std::sync::Arc::clone(pixels));
        }
        return;
    }
    // Clip partially dismissed cards before indexing either surface.
    let left=x.max(0);
    let right=(x+w).min(width as i32);
    if right<=left {return;}
    for sy in y.max(0)..(y+h).min(height as i32) {
        let row=(sy-y) as usize * rows / h as usize;
        let src=&pixels[row*stride..][..width*4];
        let start=sy as usize*screen.stride + left as usize*4;
        for (i,dst) in screen.pixels[start..start+(right-left) as usize*4].chunks_exact_mut(4).enumerate() {
            let offset=(i+(left-x) as usize) * width / w as usize * 4;
            dst.copy_from_slice(&src[offset..offset+4]);
        }
    }
}

/// Carousel positions are contiguous. Keep model, hit and launch IDs stable.
pub fn home_tiles(has_modem: bool) -> &'static [usize] {
    if has_modem { &[0,10,1,11,12,2,3,4,5,6,9] } else { &[0,10,1,11,12,2,3,4,9] }
}

pub struct Home<'a> {
    pub tiles: &'static [usize],
    pub models: &'a [home_scene::Model;HOME_COUNT],
    pub carousel: f32,
    pub angles: &'a [f32;HOME_COUNT],
    pub focus: &'a [f32;HOME_COUNT],
    pub phase: f32,
    pub slide: i32,
    pub storage: &'a str,
}

pub fn home(screen:&mut Screen, state:Home<'_>) -> Vec<(usize,Rect)> {
    home_pressed(screen,state,None)
}
pub fn home_pressed(screen:&mut Screen,state:Home<'_>,pressed:Option<usize>)->Vec<(usize,Rect)> {
    let(w,h)=(screen.width as i32,screen.height as i32);
    let mut areas=Vec::with_capacity(HOME_COUNT);
    for (slot, &i) in state.tiles.iter().enumerate() {
        let(x,y,width,height)=home_scene::bounds(w,h,slot,state.carousel,state.tiles.len());
        if x+width<=0||x>=w {continue;}
        let visual=Rect{x,y:y+state.slide,w:width,h:height}.pressed(pressed==Some(i),12,10);
        home_scene::tile(screen,&state.models[i],(visual.x,visual.y,visual.w,visual.h),
            if matches!(HOME_ICONS[i],Icon::Xbox) {
                if state.focus[i]==0. {0.}else{state.phase}
            } else {state.angles[i]},
            state.focus[i],HOME_ICONS[i],HOME_LABELS[i],if matches!(HOME_ICONS[i],Icon::Storage) {state.storage} else {""});
        let(left,right)=(x.max(0),(x+width).min(w));
        if right-left>=48 {areas.push((i,Rect{x:left,y:y+state.slide,w:right-left,h:height}));}
    }
    areas
}

#[cfg(feature="touch-dashboard")]
pub fn settings(screen:&mut Screen, rows:&[(Icon,&str,String)], focus:&[f32], slide:i32) -> Vec<Rect> {
    settings_page(screen,rows,focus,0,slide).into_iter().map(|(_,rect)|rect).collect()
}
pub fn settings_row_height(height:i32)->i32 {((height-154)/SETTINGS_COUNT.div_ceil(2) as i32).max(48)}
pub fn settings_visible_rows(height:i32)->usize {((height-154)/settings_row_height(height)).max(1) as usize}
pub fn settings_start(selected:usize,height:i32)->usize {(selected/2).saturating_sub(settings_visible_rows(height)-1)}
pub fn settings_page(screen:&mut Screen,rows:&[(Icon,&str,String)],focus:&[f32],start_row:usize,slide:i32)->Vec<(usize,Rect)> {
    settings_page_pressed(screen,rows,focus,start_row,slide,None)
}
pub fn settings_page_pressed(screen:&mut Screen,rows:&[(Icon,&str,String)],focus:&[f32],start_row:usize,slide:i32,pressed:Option<usize>)->Vec<(usize,Rect)> {
    let(w,h)=(screen.width as i32,screen.height as i32);
    let row_height=settings_row_height(h);let count=settings_visible_rows(h);
    let start=start_row.min(rows.len().div_ceil(2).saturating_sub(count))*2;
    let mut areas=Vec::with_capacity(rows.len().min(SETTINGS_COUNT));
    for (i,(kind,label,value)) in rows.iter().enumerate().skip(start).take(count*2) {
        let rect=settings_card(w,82+slide+((i-start)/2) as i32*row_height,row_height-8,i,rows.len());
        let focused=focus.get(i).copied().unwrap_or(0.);
        let visual=rect.pressed(pressed==Some(i),3,3);
        menu_card(screen,visual.x,visual.y,visual.w,visual.h,focused,*kind,label,value);
        let lift=(focused*4.) as i32;
        areas.push((i,Rect{x:rect.x-lift,y:rect.y-lift,w:rect.w+lift*2,h:rect.h+lift*2}));
    }
    areas
}

// The touch adapter has its own continuous content offset, independent of
// the controller focus. Fit all rows when possible and keep a bottom edge
// reserved for system gestures. The shared controller layout is unchanged.
#[cfg(feature="touch-dashboard")]
fn touch_settings_row_height(rows:usize,height:i32)->i32 {
    let viewport=(height-82-24).max(1);
    (viewport/rows.div_ceil(2).max(1) as i32).max(56)
}
#[cfg(feature="touch-dashboard")]
pub fn touch_settings_extents(rows:usize,height:i32)->(i32,i32) {
    (rows.div_ceil(2) as i32*touch_settings_row_height(rows,height),(height-82-24).max(1))
}
#[cfg(feature="touch-dashboard")]
pub fn touch_settings_offset(start_row:usize,rows:usize,height:i32)->i32 {
    let (content,viewport)=touch_settings_extents(rows,height);
    (start_row as i32*touch_settings_row_height(rows,height)).clamp(0,(content-viewport).max(0))
}
#[cfg(feature="touch-dashboard")]
pub fn touch_settings(screen:&mut Screen,rows:&[(Icon,&str,String)],scroll:i32)->Vec<(usize,Rect)> {
    touch_settings_pressed(screen,rows,scroll,None)
}
#[cfg(feature="touch-dashboard")]
pub fn touch_settings_pressed(screen:&mut Screen,rows:&[(Icon,&str,String)],scroll:i32,pressed:Option<usize>)->Vec<(usize,Rect)> {
    let(w,h)=(screen.width as i32,screen.height as i32);
    let(content,viewport)=touch_settings_extents(rows.len(),h);
    let scroll=scroll.clamp(0,(content-viewport).max(0));
    let row=touch_settings_row_height(rows.len(),h);
    let mut hits=Vec::new();
    for(i,(kind,label,value))in rows.iter().enumerate(){
        let rect=settings_card(w,82+(i/2) as i32*row-scroll,row-8,i,rows.len());
        let top=rect.y.max(82);let bottom=(rect.y+rect.h).min(h-24);
        if bottom<=top {continue;}
        let visual=rect.pressed(pressed==Some(i),3,3);
        menu_card(screen,visual.x,visual.y,visual.w,visual.h,0.,*kind,label,value);
        hits.push((i,Rect{y:top,h:bottom-top,..rect}));
    }
    // The renderer has no viewport scissor. Mask the two reserved strips
    // after drawing; hit regions use the same clipped viewport geometry.
    screen.rect(0,0,w,82,screen.surface(0x191919));
    screen.rect(0,h-24,w,24,screen.surface(0x080808));
    if content>viewport {
        let size=(viewport*viewport/content).max(12);
        let y=82+(viewport-size)*scroll/(content-viewport);
        screen.rounded(w-10,y,4,size,2,0x8999a8);
    }
    hits
}

pub fn info_visible(height:i32) -> usize {((height-150)/42).max(1) as usize}

pub fn language_rect(width:i32,height:i32,index:usize)->Rect {
    let cell=(width-64)/3;
    let row_height=((height-180)/3).max(56);
    Rect{x:24+(index%3) as i32*(cell+8),y:120+(index/3) as i32*row_height,w:cell,h:row_height-8}
}

pub fn device_info(screen:&mut Screen, rows:&[(String,String)], scroll:usize) {
    let(w,h)=(screen.width as i32,screen.height as i32);
    if rows.is_empty() {screen.text(36,96,"READING DEVICE INFORMATION",2,0xb7c4d9);}
    for (i,(label,value)) in rows.iter().skip(scroll).take(info_visible(h)).enumerate() {
        let y=82+i as i32*42;
        screen.rounded(24,y,w-48,37,9,0x263b5a);
        screen.text(36,y+5,label,1,0xb7c4d9);
        let value=localization::translate(value);
        let scale=if value.chars().count() as i32*12<=w-76 {2} else {1};
        let value:String=value.chars().take(((w-76)/(6*scale)).max(1) as usize).collect();
        screen.text_case(36,y+18,&value,scale,0xf0efff);
    }
}

#[derive(Clone,Copy)]
pub enum FileKind {Storage,Media,Games { offset: usize, total: usize }}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ArchiveRow { Extract, ReadOnly }
pub struct FileEntry<'a> {
    pub name:&'a str,pub directory:bool,pub origin:&'a str,pub archive:Option<ArchiveRow>,
    pub cover:Option<&'a [u8]>,pub installed:bool,
}
pub struct Files<'a> {
    pub kind:FileKind,pub location:&'a str,pub volume_root:bool,pub pc_mode:bool,
    pub entries:&'a [FileEntry<'a>],pub start:usize,pub selected:usize,
    pub empty_message:Option<&'a str>,pub usb_status:&'a str,
}

/// One page of the library. Both input paths and the renderer use these cells.
#[derive(Clone, Copy)]
pub struct GameGrid {
    columns: usize,
    rows: usize,
    width: i32,
    height: i32,
}

impl GameGrid {
    pub fn new(width: i32, height: i32) -> Self {
        let width = (width - 48).max(1);
        let height = (height - 106 - 58).max(1);
        let columns = ((width + 12) / 168).clamp(if width >= 260 { 2 } else { 1 }, 8) as usize;
        let rows = ((height + 12) / 138).clamp(1, 6) as usize;
        Self { columns, rows, width, height }
    }

    pub fn capacity(self) -> usize { self.columns * self.rows }
    pub fn start(self, index: usize) -> usize { index / self.capacity() * self.capacity() }

    pub fn navigate(self, index: usize, count: usize, key: u16) -> usize {
        let last = count.saturating_sub(1);
        let i = index.min(last);
        let cols = self.columns;
        match key {
            105 if i % cols != 0 => i - 1,
            106 if i % cols + 1 < cols => (i + 1).min(last),
            103 if i >= cols => i - cols,
            108 if i / cols < last / cols => (i + cols).min(last),
            _ => i,
        }
    }

    fn cell(self, slot: usize) -> Rect {
        let column = (slot % self.columns) as i32;
        let row = (slot / self.columns) as i32;
        let x = |col| col * (self.width + 12) / self.columns as i32;
        let y = |row| row * (self.height + 12) / self.rows as i32;
        Rect { x: 24 + x(column), y: 106 + y(row),
            w: x(column + 1) - x(column) - 12, h: y(row + 1) - y(row) - 12 }
    }
}

// Keep the original package ID for dispatch. Only shorten the generated
// PowerEngine suffix in the caption. The selected ID remains in the header.
fn game_caption<'a>(entry: &FileEntry<'a>) -> &'a str {
    if entry.installed && entry.name.starts_with("power-") {
        if let Some((name, suffix)) = entry.name.rsplit_once('-') {
            if name.len() > 6 && suffix.len() == 12 && suffix.bytes().all(|c| c.is_ascii_hexdigit()) {
                return name;
            }
        }
    }
    entry.name
}

fn game_tile(screen: &mut Screen, rect: Rect, entry: &FileEntry<'_>, selected: bool) {
    let Rect { x, y, w, h } = rect;
    let color = if entry.directory { 0xffce7d } else if entry.installed { 0x6ee5c7 } else { 0x91c9ff };
    let accent = if screen.light { blend(color, 0x153959, 0.60) } else { color };
    let border = if selected { 3 } else { 1 };
    if selected {
        screen.rounded_colors(x, y, w, h, 15, accent, accent);
    } else {
        screen.rounded(x, y, w, h, 15, 0x475363);
    }
    let top = if selected { 0x3a5063 } else { 0x253442 };
    let bottom = if selected { 0x263e50 } else { 0x131d28 };
    screen.rounded_gradient(x + border, y + border, w - 2*border, h - 2*border, 15 - border, top, bottom);
    let cx = x + w/2;
    let cy = y + (h-35)/2;
    let size = (h-62).clamp(18, 52).min(w-20);
    if entry.directory {
        let left = cx - size/2;
        screen.rounded_colors(left, cy - size*2/5, size/2, size/3, 5, accent, accent);
        screen.rounded_colors(left, cy - size/4, size, size*3/5, 5, accent, blend(accent,0x704c23,0.24));
    } else if let Some(tile) = entry.cover.filter(|tile| tile.len() == 40*40*3) {
        let side = size.min(40);
        for dy in 0..side {
            for dx in 0..side {
                let i = ((dy*40/side)*40 + dx*40/side) as usize * 3;
                let rgb = u32::from_be_bytes([0, tile[i], tile[i+1], tile[i+2]]);
                screen.rect(cx - side/2 + dx, cy - side/2 + dy, 1, 1, rgb);
            }
        }
    } else {
        icon(screen, cx - size/2, cy - size/2, size, if entry.installed {Icon::Joystick} else {Icon::Games}, accent);
    }
    let name = game_caption(entry);
    let scale = if text_width(name, 2) <= w - 20 { 2 } else { 1 };
    let label = fit_text(name, scale, w - 20);
    let ty = y + h - 29;
    screen.text_case(cx - text_width(label, scale)/2, ty, label, scale, 0xf2f6fc);
    if selected {
        screen.rounded_colors(cx - 16, y + 8, 32, 4, 2, accent, accent);
    }
}

fn game_tiles(screen: &mut Screen, state: &Files<'_>, offset: usize, total: usize,
              pressed: Option<usize>) -> Vec<(usize, Rect)> {
    let width = screen.width as i32;
    let grid = GameGrid::new(width, screen.height as i32);
    let pages = total.div_ceil(grid.capacity());
    let mut available = width - 52;
    if pages > 1 {
        let label = format!("{} / {}", offset / grid.capacity() + 1, pages);
        let span = text_width(&label, 2);
        screen.text_case(width - 26 - span, 80, &label, 2, 0xb8d5eb);
        available -= span + 16;
    }
    let caption = state.selected.checked_sub(offset).and_then(|i| state.entries.get(i))
        .map_or(state.location, |entry| entry.name);
    let scale = if text_width(caption, 2) <= available { 2 } else { 1 };
    screen.text_case(26, 80, fit_text(caption, scale, available), scale, 0xb8d5eb);
    state.entries.iter().take(grid.capacity()).enumerate().map(|(slot, entry)| {
        let index = slot + offset;
        let cell = grid.cell(slot);
        game_tile(screen, cell.pressed(pressed == Some(index), 4, 4), entry, state.selected == index);
        (index, cell)
    }).collect()
}

pub fn file_visible(height:i32,volume_root:bool,usb_status:bool)->usize {
    (((if usb_status {height-91} else {height-57})-106)/if volume_root {62} else {44}).max(1) as usize
}

fn file_archive_label(state:ArchiveRow)->&'static str {
    localization::translate(match state{ArchiveRow::Extract=>"EXTRACT",ArchiveRow::ReadOnly=>"ARCHIVE"})
}
pub fn file_archive_badge(width:i32,y:i32,state:ArchiveRow)->Rect {
    let span=text_width(file_archive_label(state),1)+16;
    Rect{x:width-38-span,y:y+9,w:span,h:20}
}
pub fn files(screen:&mut Screen,state:Files<'_>)->Vec<(usize,Rect)> {
    files_pressed(screen,state,None)
}
pub fn files_pressed(screen:&mut Screen,state:Files<'_>,pressed:Option<usize>)->Vec<(usize,Rect)> {
    let(w,h)=(screen.width as i32,screen.height as i32);
    if let FileKind::Games { offset, total } = state.kind {
        if !state.entries.is_empty() { return game_tiles(screen, &state, offset, total, pressed); }
    }
    if !state.location.is_empty(){screen.text_case(26,80,fit_text(state.location,2,w-52),2,0xb8d5eb);}
    if state.volume_root {screen.text(26,80,if state.pc_mode {"PC MODE"} else {"STANDARD MODE"},2,0xb8d5eb);}
    let kind=match state.kind {FileKind::Storage=>Icon::Storage,FileKind::Media=>Icon::Media,FileKind::Games{..}=>Icon::Games};
    let mut areas=Vec::new();
    if let Some(message)=state.empty_message {
        icon(screen,(w-52)/2,h/2-59,52,kind,if screen.light {0x486582} else {0x98b2ce});
        let caption=localization::translate(message);
        let scale=if text_width(caption,2)<=w-48 {2} else {1};
        screen.text_case((w-text_width(caption,scale))/2,h/2+8,caption,scale,0xd1dfeb);
    } else {
        let row=if state.volume_root {62} else {44};
        let count=file_visible(h,state.volume_root,!state.usb_status.is_empty());
        for(i,entry)in state.entries.iter().enumerate().skip(state.start).take(count) {
            let y=106+(i-state.start) as i32*row;
            let active=i==state.selected;
            let accent=if state.volume_root {0x6fd6bd} else if entry.directory {0xffce7d}
                else if entry.archive.is_some(){0xb6a5f5}else{0x9ec9ff};
            let accent=if screen.light {blend(accent,0x153959,0.55)} else {accent};
            let visual=Rect{x:24,y,w:w-48,h:row-5}.pressed(pressed==Some(i),10,2);
            screen.rounded(visual.x,visual.y,visual.w,visual.h,10,if active {0x8397ad} else {0x263846});
            screen.rounded_gradient(visual.x+1,visual.y+1,visual.w-2,visual.h-2,9,if active {0x344c61} else {0x1e2b39},if active {0x253b4d} else {0x17232f});
            if active {screen.rounded_colors(26,y+10,3,row-25,2,accent,accent);}
            if state.volume_root {icon(screen,38,y+10,35,Icon::Storage,accent);screen.text(86,y+33,entry.origin,1,0xb4c6d3);}
            else if entry.directory {
                screen.rounded_colors(39,y+8,13,8,3,accent,accent);
                screen.rounded_colors(38,y+13,28,17,4,accent,blend(accent,0x704c23,0.2));
            } else if entry.archive.is_some() {
                // A zip fastener distinguishes archives without adding
                // another selectable element or changing the list geometry.
                screen.rounded_colors(41,y+6,21,26,4,accent,blend(accent,0x464773,0.26));
                for (i,dx) in [0,3,0,3,0].into_iter().enumerate() {
                    screen.rect(48+dx,y+8+i as i32*3,3,2,0x454663);
                }
                screen.rounded(49,y+24,5,5,2,0x454663);
            } else if matches!(state.kind,FileKind::Media) {icon(screen,39,y+5,27,kind,accent);}
            else {
                screen.rounded_colors(42,y+6,19,26,3,accent,blend(accent,0x546e93,0.2));
                screen.rect(46,y+14,11,2,0x385578);screen.rect(46,y+20,8,2,0x385578);
            }
            let tx=if state.volume_root {86} else {80};
            let extra=if let Some(archive)=entry.archive {
                let badge=file_archive_label(archive);
                let r=file_archive_badge(w,y,archive);
                screen.rounded(r.x,r.y,r.w,r.h,6,if archive==ArchiveRow::Extract{0x4c426e}else{0x374454});
                screen.text_case(r.x+8,r.y+6,badge,1,if archive==ArchiveRow::Extract{0xf2e9ff}else{0xcedae7});
                r.w+6
            }else{0};
            screen.text_case(tx,y+12,fit_text(entry.name,2,w-tx-58-extra),2,0xf2f6fc);
            if entry.directory {let(mx,my)=(w-46,y+(row-5)/2);screen.triangle((mx as f32,(my-4) as f32),((mx+5) as f32,my as f32),(mx as f32,(my+4) as f32),accent);}
            areas.push((i,Rect{x:24,y,w:w-48,h:row-5}));
        }
    }
    if !state.usb_status.is_empty(){screen.text(26,h-82,state.usb_status,2,0xb7c4d9);}
    areas
}

pub struct PowerLayout {
    pub panel:Rect,pub rows:[Rect;3],
}
pub fn power_layout(width:i32,height:i32)->PowerLayout {
    let(x,y)=(width/2-148,height/2-106);
    PowerLayout{panel:Rect{x,y,w:296,h:212},rows:std::array::from_fn(|i|Rect{x:x+12,y:y+44+i as i32*42,w:272,h:37})}
}

pub fn power(screen:&mut Screen,selected:usize) {
    power_for(screen,selected,true)
}
pub fn power_for(screen:&mut Screen,selected:usize,controller:bool) {
    power_for_pressed(screen,selected,controller,None)
}
pub fn power_for_pressed(screen:&mut Screen,selected:usize,controller:bool,pressed:Option<usize>) {
    let layout=power_layout(screen.width as i32,screen.height as i32);
    let(x,y)=(layout.panel.x,layout.panel.y);
    screen.rounded(x,y,296,212,18,0x111e34);
    screen.text(x+16,y+12,"POWER",3,0xf6f5ff);
    let standby=if cfg!(feature="touch-dashboard") {"SCREEN LOCK"} else {"SUSPEND"};
    for(i,label)in ["SHUTDOWN","REBOOT",standby].iter().enumerate() {
        let top=layout.rows[i].y;
        let visual=layout.rows[i].pressed(pressed==Some(i),5,2);
        screen.rounded(visual.x,visual.y,visual.w,visual.h,9,if selected==i {0x2469ac} else {0x243855});
        let(cx,cy)=(x+33,top+18);
        for dy in -11i32..=11 {for dx in -11i32..=11 {
            let r=dx*dx+dy*dy;
            let on=match i {
                0=>(64..=121).contains(&r)&&!(dy < -3&&dx.abs()<5)||dx.abs()<=1&&(-12..=0).contains(&dy),
                1=>(64..=121).contains(&r)&&!(dy<0&&dx>2)||dx>=3&&dx<=11&&dy>=-7&&dy<=-3&&dx+dy<=7,
                _=>r<=110&&(dx-5)*(dx-5)+(dy+5)*(dy+5)>81,
            };
            if on {screen.rect(cx+dx,cy+dy,1,1,0x9f92ff);}
        }}
        screen.text(x+56,top+10,label,2,0xf6f5ff);
    }
    if controller{screen.text(x+16,y+184,"A SELECT   B CANCEL",2,0xa3a4c8);}
}

#[cfg(test)]
mod game_grid_tests {
    use super::*;
    #[test]
    fn directions_follow_cells_and_reach_the_incomplete_last_page() {
        let grid = GameGrid::new(640,480);
        assert_eq!((grid.columns,grid.rows), (3,2));
        assert_eq!(grid.navigate(0,8,105),0);
        assert_eq!(grid.navigate(2,8,106),2);
        assert_eq!(grid.navigate(2,8,108),5);
        assert_eq!(grid.navigate(5,8,108),7);
        assert_eq!(grid.start(7),6);
        assert_eq!(grid.navigate(7,8,108),7);
        assert_eq!(grid.navigate(7,8,103),4);
        assert_eq!(grid.navigate(7,8,105),6);
        assert_eq!(grid.navigate(6,8,106),7);
        assert_eq!(grid.navigate(0,0,108),0);
    }
    #[test]
    fn tiles_fit_between_the_title_and_controls() {
        for (w,h) in [(320,240),(480,320),(640,480),(720,1280),(1280,720)] {
            let grid = GameGrid::new(w,h);
            for index in 0..grid.capacity() {
                let r = grid.cell(index);
                assert!(r.x >= 24 && r.y >= 106 && r.w > 0 && r.h > 0);
                assert!(r.x+r.w <= w-24 && r.y+r.h <= h-58);
                if index % grid.columns > 0 {
                    let previous = grid.cell(index-1);
                    assert_eq!(previous.x+previous.w+12,r.x);
                }
            }
        }
    }
    #[test]
    fn only_installed_package_captions_omit_generated_suffixes() {
        let mut entry = FileEntry { name:"power-Example-38807e023a24", installed:true,
            directory:false, origin:"", cover:None, archive:None };
        assert_eq!(game_caption(&entry),"power-Example");
        entry.installed=false;
        assert_eq!(game_caption(&entry),entry.name);
        entry.installed=true;
        entry.name="power-Example-abcdefghijkl";
        assert_eq!(game_caption(&entry),entry.name);
    }
}

#[cfg(test)]
mod meter_tests {
    use super::*;
    #[test]
    fn battery_bands_change_at_the_requested_boundaries() {
        for(level,color)in [(0,0xf16f72),(19,0xf16f72),(20,0xf3cb52),(49,0xf3cb52),(50,0x62db92),(79,0x62db92),(80,0x4eaeff),(100,0x4eaeff)] {
            assert_eq!(battery_color(level),color,"battery percentage {level}");
        }
    }
    #[test]
    fn raw_voltage_or_unknown_capacity_never_becomes_a_charge_percentage() {
        assert_eq!(battery_percent("+100%"),Some(100));assert_eq!(battery_percent("0%"),Some(0));
        for(value,width)in [("+3.71V",46),("+BAT",46),("BAT ?",46),("101%",46),("NO BAT",46),("100%",102),("64",102)] {
            assert_eq!(battery_width(value),width);if width==46{assert_eq!(battery_percent(value),None);}
        }
    }
}

#[cfg(test)]
mod touch_press_geometry_tests {
    use super::Rect;
    #[test]
    fn press_enlarges_around_center_and_release_restores_exact_bounds(){
        for r in [Rect{x:24,y:82,w:480,h:48},Rect{x:10,y:10,w:48,h:38},Rect{x:22,y:100,w:300,h:400}] {
            let p=r.pressed(true,3,3);
            assert!(p.w>r.w&&p.h>r.h);
            assert_eq!(p.x*2+p.w,r.x*2+r.w);
            assert_eq!(p.y*2+p.h,r.y*2+r.h);
            assert!(p.x>=r.x-3&&p.y>=r.y-3);
            assert_eq!(r.pressed(false,3,3),r);
        }
    }
}

/// Saved separately from the USB role. Existing installations keep GIP.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum GamepadProtocol { #[default] Gip, Hid }
impl GamepadProtocol {
    pub fn parse(value: &str) -> Self { if value == "hid" { Self::Hid } else { Self::Gip } }
    pub fn wire(self) -> &'static str { match self { Self::Gip=>"gip",Self::Hid=>"hid" } }
    pub fn label(self) -> &'static str { match self { Self::Gip=>"Input Protocol",Self::Hid=>"Human Interface" } }
    pub fn next(self) -> Self { match self { Self::Gip=>Self::Hid,Self::Hid=>Self::Gip } }
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UsbMode { Standard, Pc, Charge, Gamepad }
// Standard is the board's automatic resting mode, not an attachment choice.
pub const USB_MODES: [UsbMode;3] = [UsbMode::Pc,UsbMode::Charge,UsbMode::Gamepad];
impl UsbMode {
    pub fn label(self)->&'static str { match self {
        Self::Standard=>"STANDARD MODE",Self::Pc=>"PC MODE",Self::Charge=>"CHARGE ONLY",Self::Gamepad=>"GAMEPAD",
    }}
    pub fn request(self,protocol:GamepadProtocol)->&'static str { match self {
        Self::Standard=>"standard",Self::Pc=>"pc",Self::Charge=>"charge",Self::Gamepad=>protocol.wire(),
    }}
}
pub fn usb_label(mode:&str)->&'static str {
    if mode=="error" { return "USB DRIVER ERROR"; }
    if mode=="debug" { return "USB DEBUG"; }
    if mode=="vault" { return "USB SECURITY KEY"; }
    match mode {"charge"=>UsbMode::Charge,"pc"=>UsbMode::Pc,"gip"|"hid"=>UsbMode::Gamepad,_=>UsbMode::Standard}.label()
}
pub fn usb_prompt_layout_rows(width:i32,height:i32,rows:usize)->Rect {
    let w=(width-24).min(380);
    let h=212+42*(rows.saturating_sub(USB_MODES.len())) as i32;
    Rect{x:(width-w)/2,y:(height-h)/2,w,h}
}
pub fn usb_prompt_row(panel: Rect, i: usize)->Rect {
    Rect{x:panel.x+12,y:panel.y+46+i as i32*42,w:panel.w-24,h:38}
}
pub fn usb_prompt_footer(panel: Rect)->Rect {
    Rect{x:panel.x+12,y:panel.y+panel.h-38,w:panel.w-24,h:34}
}
pub fn usb_mode_prompt(screen:&mut Screen,selected:usize,hint:&str) {
    usb_mode_prompt_rows(screen,selected,hint,"USB CONNECTED",false);
}
pub fn usb_mode_prompt_rows(screen:&mut Screen,selected:usize,hint:&str,title:&str,debug:bool) {
    usb_mode_prompt_for(screen,selected,hint,title,&USB_MODES,debug)
}
pub fn usb_mode_prompt_for(screen:&mut Screen,selected:usize,hint:&str,title:&str,modes:&[UsbMode],debug:bool) {
    let (width,height)=(screen.width as i32,screen.height as i32);
    let panel=usb_prompt_layout_rows(width,height,modes.len()+usize::from(debug));
    screen.rounded_gradient(panel.x,panel.y,panel.w,panel.h,16,0x33383c,0x171a1c);
    screen.text(panel.x+18,panel.y+16,title,2,0xffffff);
    for (i,label) in modes.iter().map(|mode|mode.label()).chain(debug.then_some("USB DEBUG")).enumerate() {
        let row=usb_prompt_row(panel,i);
        if i==selected {screen.rounded(row.x,row.y,row.w,row.h,8,0x465750);}
        screen.text(row.x+12,row.y+9,label,2,0xf2f5f3);
    }
    let footer=usb_prompt_footer(panel);
    screen.text(footer.x+8,footer.y+9,hint,1,0xd9e0df);
}

#[test]
fn usb_popup_labels_never_disclose_protocol_and_only_gamepad_uses_it() {
    use GamepadProtocol::*;
    assert_eq!(USB_MODES.map(UsbMode::label),["PC MODE","CHARGE ONLY","GAMEPAD"]);
    assert_eq!(USB_MODES.map(|mode|mode.request(Gip)),["pc","charge","gip"]);
    assert_eq!(USB_MODES.map(|mode|mode.request(Hid)),["pc","charge","hid"]);
    assert_eq!(usb_label("gip"),usb_label("hid"));
    assert_eq!(usb_label("standard"),"STANDARD MODE");
    assert_eq!(GamepadProtocol::parse("unknown"),Gip);
    assert_eq!(Setting::GamepadProtocol.appearance().1,"GAMEPAD");
    assert_eq!([Gip.label(),Hid.label()],["Input Protocol","Human Interface"]);
    assert_eq!(Gip.next().next(),Gip);
}

#[cfg(test)]
mod settings_contract_tests {
    use super::*;
    use SettingDirection::*;

    #[test]
    fn controller_moves_in_grid_without_skipping_either_final_card() {
        assert_eq!(settings_move(0, Left), 0);
        assert_eq!(settings_move(1, Right), 1);
        assert_eq!(settings_move(1, Up), 1);
        assert_eq!(settings_move(12, Down), 14);
        assert_eq!(settings_move(13, Down), 15);
        assert_eq!(settings_move(14, Down), 16);
        assert_eq!(settings_move(15, Down), SETTINGS_COUNT - 1);
        assert_eq!(settings_move(16, Up), 14);
        assert_eq!(settings_move(14, Right), 15);
        assert_eq!(settings_move(14, Up), 12);
    }

    #[test]
    fn catalog_has_one_semantic_setting_per_slot_and_step_controls_show_both_keys() {
        let rows = settings_rows(|setting| setting.index().to_string());
        for (index, row) in rows.iter().enumerate() {
            let setting = Setting::at(index).unwrap();
            assert_eq!(row.2, index.to_string());
            assert_eq!(setting.index(), index);
            let hints = settings_hints(index);
            assert_eq!(hints.contains(&("A", "+")), setting.adjustable());
            assert_eq!(hints.contains(&("X", "-")), setting.adjustable());
        }
        assert!(Setting::at(SETTINGS_COUNT).is_none());
        assert_eq!(settings_percent(None), "UNAVAILABLE");
        assert_eq!(settings_percent(Some(61)), "61%");
    }

    #[cfg(not(feature = "touch-dashboard"))]
    #[test]
    fn auto_lock_card_is_reachable_and_localized_on_the_handheld() {
        let index = Setting::AutoLock.index();
        assert_eq!(settings_move(Setting::PasscodeLock.index(), Right), index);
        assert_eq!(settings_move(index, Left), Setting::PasscodeLock.index());
        assert_eq!(settings_move(Setting::Notifications.index(), Down), index);
        assert_eq!(settings_move(index, Up), Setting::Notifications.index());
        assert_eq!(settings_hints(index), &[("PAD","SELECT"),("A","+"),("X","-"),("B","BACK")]);

        let h = settings_row_height(480) - 8;
        let card = settings_card(640, 0, h, index, SETTINGS_COUNT);
        let available = card.w - 24 - (h - 20).clamp(20, 72) - 8;
        for (key, scale) in [(Setting::AutoLock.appearance().1, 2), ("{} MIN", 1), ("NEVER", 1)] {
            let row = include_str!("localization.tsv").lines()
                .find(|line| line.split('\t').next() == Some(key)).expect(key);
            for label in row.split('\t') {
                let text = label.replace("{}", "20").to_uppercase();
                assert!(text_width(&text, scale) <= available, "{text}");
                for c in text.chars().filter(|c| !c.is_whitespace()) {
                    assert!(diamond_j36::font::unicode_glyph(c).is_some_and(|g| g != [0; 16]), "{c}");
                }
            }
        }
    }

    #[test]
    fn cards_keep_balanced_edges_at_odd_widths_and_fill_the_final_row() {
        for width in [639, 640, 1024] {
            let left = settings_card(width, 82, 44, 0, SETTINGS_COUNT);
            let right = settings_card(width, 82, 44, 1, SETTINGS_COUNT);
            let final_card = settings_card(width, 90, 44, 17, 18);
            let odd_final = settings_card(width, 90, 44, 16, 17);
            assert_eq!(left.x, 24);
            assert_eq!(right.x - left.x - left.w, 8);
            assert_eq!(right.x + right.w + 24, width);
            assert_eq!(final_card.x, right.x);
            assert_eq!(final_card.w, right.w);
            assert_eq!(odd_final.x, left.x);
            assert_eq!(odd_final.x + odd_final.w, right.x + right.w);
        }
    }
}
