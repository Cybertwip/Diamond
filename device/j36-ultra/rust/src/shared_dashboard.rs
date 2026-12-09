// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The dashboard's presentation is shared by the J36 and touch/phone adapters.
// This module receives values and draws pixels; it never probes a device,
// starts an application, or chooses a board-specific service.
use super::{blend, fit_text, home_scene, icon, localization, menu_card, text_width, Icon, Screen};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect { pub x: i32, pub y: i32, pub w: i32, pub h: i32 }

pub const HOME_COUNT: usize = home_scene::COUNT;
pub const SETTINGS_COUNT: usize = 14;
pub const HOME_ICONS: [Icon; HOME_COUNT] = [Icon::Games, Icon::Media, Icon::Browser, Icon::Storage, Icon::Settings, Icon::Xbox];
pub const HOME_LABELS: [&str; HOME_COUNT] = ["GAMES", "MEDIA", "Firefox", "STORAGE", "SETTINGS", "Xbox"];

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
    pub connected: bool,
    pub signal: Option<i32>,
    // None means that this board has no phone capability. Some(unknown) draws
    // an explicit unknown antenna, and remains a useful touch target for Phone.
    pub cellular: Option<Cellular>,
}

pub fn status_bar(s: &mut Screen, state: StatusBar<'_>) -> Option<Rect> {
    let w = s.width as i32;
    let level = state.signal.filter(|_| state.connected).map(|r| if r >= -55 {4} else if r >= -67 {3} else if r >= -78 {2} else {1}).unwrap_or(0);
    for i in 0..4 { s.rect(24+i*5,20-i*3,3,3+i*3,if i<level {0x71e6ba} else {0x55566f}); }
    let clock = localization::translate(state.clock);
    let battery = localization::translate(state.battery);
    let connection = localization::translate(if state.connected {"WI-FI"} else {"OFFLINE"});
    let phone_width = if state.cellular.is_some() { 54 } else { 0 };
    let scale = if text_width(clock,2)+text_width(connection,2)+text_width(battery,2)+96+phone_width<=w {2} else {1};
    let battery_x = w-24-text_width(battery,scale);
    let center = (w/2-text_width(clock,scale)/2).max(56);
    let y = 16-7*scale/2;
    s.text_case(48,y,fit_text(connection,scale,center-56),scale,0xa3a4c8);
    s.text_case(center,y,fit_text(clock,scale,battery_x-center-8-phone_width),scale,0xf0efff);
    s.text_case(battery_x,y,battery,scale,0x71e6ba);
    state.cellular.map(|cell| {
        let x = battery_x-phone_width;
        let accent = if cell.active_call {0xffce7d} else {0x71e6ba};
        let antenna = if cell.available && cell.registered {accent} else {0x85869e};
        // Antenna mast and receiving arms. Unknown quality uses a question
        // mark; zero measured quality uses four inactive bars, never '?' bars.
        s.rect(x+6,12,2,11,antenna);
        for d in 0..5 { s.rect(x+2+d,8+d,1,1,antenna); s.rect(x+11-d,8+d,1,1,antenna); }
        s.rect(x+3,24,8,1,antenna);
        if let Some(quality)=cell.quality.filter(|value| *value<=100).filter(|_|cell.available&&cell.registered) {
            let bars = (u32::from(quality)*4).div_ceil(100) as i32;
            for i in 0..4 {s.rect(x+18+i*6,22-i*4,4,3+i*4,if i<bars {accent} else {0x55566f});}
        } else {
            s.text_case(x+23,10,if cell.available&&!cell.registered {"-"} else {"?"},2,0x85869e);
        }
        Rect{x:x-3,y:0,w:phone_width,h:34}
    })
}

pub fn hints(s: &mut Screen, mut x: i32, y: i32, width: i32, hints: &[(&str,&str)]) -> Vec<Rect> {
    let mut areas=Vec::with_capacity(hints.len());
    if hints.is_empty() {return areas;}
    let badge=|key:&str| if key=="MENU" {40} else {24};
    let fixed:i32=hints.iter().map(|(key,_)|badge(key)+18).sum();
    let scale=if fixed+hints.iter().map(|(_,label)|text_width(localization::translate(label),2)).sum::<i32>()<=width {2} else {1};
    let mut room=width;
    for (i,&(key,label)) in hints.iter().enumerate() {
        let cap=badge(key);
        let label=localization::translate(label);
        let reserved:i32=hints[i+1..].iter().map(|(k,l)|badge(k)+18+text_width(localization::translate(l),scale)).sum();
        let label=fit_text(label,scale,(room-reserved-cap-12).max(0));
        let fill=match key {"A"=>0x81e2b3,"B"=>0xffa2a0,"X"=>0x9bc6ff,"Y"=>0xf7ce7b,_=>0xc4cddd};
        s.rounded_colors(x,y,cap,24,if key=="PAD" {6} else {12},fill,blend(fill,0x334858,0.16));
        if key=="PAD" {s.rect(x+10,y+4,4,16,0x243443);s.rect(x+4,y+10,16,4,0x243443);}
        else {
            let glyph=if key=="MENU" {1} else {2};
            s.text_case(x+(cap-text_width(key,glyph))/2,y+(24-7*glyph)/2,key,glyph,0x162537);
        }
        s.text_case(x+cap+6,y+(24-7*scale)/2,label,scale,0xe5edf5);
        let used=cap+18+text_width(label,scale);
        areas.push(Rect{x,y:y-4,w:(used-6).max(cap),h:32});
        x+=used;room-=used;
    }
    areas
}

pub struct Home<'a> {
    pub models: &'a [home_scene::Model;HOME_COUNT],
    pub carousel: f32,
    pub angles: &'a [f32;HOME_COUNT],
    pub focus: &'a [f32;HOME_COUNT],
    pub phase: f32,
    pub slide: i32,
    pub storage: &'a str,
}

pub fn home(screen:&mut Screen, state:Home<'_>) -> Vec<(usize,Rect)> {
    let(w,h)=(screen.width as i32,screen.height as i32);
    let mut areas=Vec::with_capacity(HOME_COUNT);
    for i in 0..HOME_COUNT {
        let(x,y,width,height)=home_scene::bounds(w,h,i,state.carousel);
        if x+width<=0||x>=w {continue;}
        home_scene::tile(screen,&state.models[i],(x,y+state.slide,width,height),
            if matches!(HOME_ICONS[i],Icon::Xbox) {state.phase} else {state.angles[i]},
            state.focus[i],HOME_ICONS[i],HOME_LABELS[i],if i==3 {state.storage} else {""});
        let(left,right)=(x.max(0),(x+width).min(w));
        if right-left>=48 {areas.push((i,Rect{x:left,y:y+state.slide,w:right-left,h:height}));}
    }
    areas
}

pub fn settings(screen:&mut Screen, rows:&[(Icon,&str,String)], focus:&[f32], slide:i32) -> Vec<Rect> {
    let(w,h)=(screen.width as i32,screen.height as i32);
    let width=(w-56)/2;
    let row_height=((h-154)/7).max(28);
    let mut areas=Vec::with_capacity(rows.len().min(SETTINGS_COUNT));
    for (i,(kind,label,value)) in rows.iter().take(SETTINGS_COUNT).enumerate() {
        let rect=Rect{x:24+(i%2) as i32*(width+8),y:82+slide+(i/2) as i32*row_height,w:width,h:row_height-8};
        let focused=focus.get(i).copied().unwrap_or(0.);
        menu_card(screen,rect.x,rect.y,rect.w,rect.h,focused,*kind,label,value);
        let lift=(focused*4.) as i32;
        areas.push(Rect{x:rect.x-lift,y:rect.y-lift,w:rect.w+lift*2,h:rect.h+lift*2});
    }
    areas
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
pub enum FileKind {Storage,Media,Games}
pub struct FileEntry<'a> {pub name:&'a str,pub directory:bool,pub origin:&'a str}
pub struct Files<'a> {
    pub kind:FileKind,pub location:&'a str,pub volume_root:bool,pub pc_mode:bool,
    pub entries:&'a [FileEntry<'a>],pub start:usize,pub selected:usize,
    pub empty_message:Option<&'a str>,pub usb_status:&'a str,
}

pub fn file_visible(height:i32,volume_root:bool,usb_status:bool)->usize {
    (((if usb_status {height-91} else {height-57})-106)/if volume_root {62} else {44}).max(1) as usize
}

pub fn files(screen:&mut Screen,state:Files<'_>)->Vec<(usize,Rect)> {
    let(w,h)=(screen.width as i32,screen.height as i32);
    if !state.location.is_empty(){screen.text_case(26,80,fit_text(state.location,2,w-52),2,0xb8d5eb);}
    if state.volume_root {screen.text(26,80,if state.pc_mode {"PC MODE"} else {"STANDARD MODE"},2,0xb8d5eb);}
    let kind=match state.kind {FileKind::Storage=>Icon::Storage,FileKind::Media=>Icon::Media,FileKind::Games=>Icon::Games};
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
            let accent=if state.volume_root {0x6fd6bd} else if entry.directory {0xffce7d} else {0x9ec9ff};
            let accent=if screen.light {blend(accent,0x153959,0.55)} else {accent};
            screen.rounded(24,y,w-48,row-5,10,if active {0x8397ad} else {0x263846});
            screen.rounded_gradient(25,y+1,w-50,row-7,9,if active {0x344c61} else {0x1e2b39},if active {0x253b4d} else {0x17232f});
            if active {screen.rounded_colors(26,y+10,3,row-25,2,accent,accent);}
            if state.volume_root {icon(screen,38,y+10,35,Icon::Storage,accent);screen.text(86,y+33,entry.origin,1,0xb4c6d3);}
            else if entry.directory {
                screen.rounded_colors(39,y+8,13,8,3,accent,accent);
                screen.rounded_colors(38,y+13,28,17,4,accent,blend(accent,0x704c23,0.2));
            } else if matches!(state.kind,FileKind::Media|FileKind::Games) {icon(screen,39,y+5,27,kind,accent);}
            else {
                screen.rounded_colors(42,y+6,19,26,3,accent,blend(accent,0x546e93,0.2));
                screen.rect(46,y+14,11,2,0x385578);screen.rect(46,y+20,8,2,0x385578);
            }
            let tx=if state.volume_root {86} else {80};
            screen.text_case(tx,y+12,fit_text(entry.name,2,w-tx-58),2,0xf2f6fc);
            if entry.directory {let(mx,my)=(w-46,y+(row-5)/2);screen.triangle((mx as f32,(my-4) as f32),((mx+5) as f32,my as f32),(mx as f32,(my+4) as f32),accent);}
            areas.push((i,Rect{x:24,y,w:w-48,h:row-5}));
        }
    }
    if !state.usb_status.is_empty(){screen.text(26,h-82,state.usb_status,2,0xb7c4d9);}
    areas
}

pub struct PowerLayout {
    pub panel:Rect,pub rows:[Rect;3],
    // A physical B button serves this target on the J36 adapter.
    #[cfg_attr(not(feature="alcatel-9006w"),allow(dead_code))]
    pub cancel:Rect,
}
pub fn power_layout(width:i32,height:i32)->PowerLayout {
    let(x,y)=(width/2-148,height/2-106);
    PowerLayout{panel:Rect{x,y,w:296,h:212},rows:std::array::from_fn(|i|Rect{x:x+12,y:y+44+i as i32*42,w:272,h:37}),cancel:Rect{x:x+138,y:y+176,w:146,h:32}}
}

pub fn power(screen:&mut Screen,selected:usize) {
    let layout=power_layout(screen.width as i32,screen.height as i32);
    let(x,y)=(layout.panel.x,layout.panel.y);
    screen.rounded(x,y,296,212,18,0x111e34);
    screen.text(x+16,y+12,"POWER",3,0xf6f5ff);
    for(i,label)in ["SHUTDOWN","REBOOT","SUSPEND"].iter().enumerate() {
        let top=layout.rows[i].y;
        screen.rounded(x+12,top,272,37,9,if selected==i {0x2469ac} else {0x243855});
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
    screen.text(x+16,y+184,"A SELECT   B CANCEL",2,0xa3a4c8);
}
