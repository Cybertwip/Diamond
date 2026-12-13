// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later

use std::{fs::OpenOptions, io::Read, os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::Path, time::{Duration,Instant}};
use super::{Screen, touch_controls::{Gamepad,Rect,XboxLayout}};
use super::super::{fit_text,text_width};

const PLAYING:&str="/run/diamond-app/session/tmp/user-runtime/xbox-touch-state";
// O_NONBLOCK | O_NOFOLLOW for the desktop preview host and Linux targets.
const NONBLOCK_NOFOLLOW:i32=if cfg!(target_os="macos"){0x104}else{0x20800};
const APP_UID:u32=65534;

#[derive(Default)]
enum Choice { #[default] Auto, Shown, Hidden }

pub(super) struct Controls {
    choice:Choice,
    playing:bool,
    next:Instant,
}
impl Controls {
    pub fn new()->Self {Self{choice:Choice::Auto,playing:false,next:Instant::now()}}
    pub fn poll(&mut self,now:Instant,ready:bool) {
        if !ready {self.playing=false;return;}
        if now<self.next{return;}
        self.next=now+Duration::from_millis(200);
        self.playing=playing_at(Path::new(PLAYING),APP_UID);
    }
    pub fn toggle(&mut self,visible:bool) {self.choice=if visible {Choice::Hidden}else{Choice::Shown};}
    pub fn visible(&self,touch:bool,physical:bool,blocked:bool)->bool {
        touch&&!physical&&!blocked&&match self.choice {
            Choice::Auto=>self.playing,
            Choice::Shown=>true,
            Choice::Hidden=>false,
        }
    }
}
fn playing_at(path:&Path,uid:u32)->bool {
    // This unprivileged app hint is not an input command or authorization.
    // The supervisor creates a fresh private session; only accept a tiny
    // regular marker, without following a symlink or opening a blocking FIFO.
    let Ok(file)=OpenOptions::new().read(true).custom_flags(NONBLOCK_NOFOLLOW).open(path) else{return false;};
    let Ok(meta)=file.metadata() else{return false;};
    if !meta.is_file()||meta.uid()!=uid||meta.mode()&0o022!=0||meta.len()!=8{return false;}
    let mut bytes=Vec::with_capacity(9);
    file.take(9).read_to_end(&mut bytes).is_ok()&&bytes==b"playing\n"
}

fn centered(s:&mut Screen,rect:Rect,text:&str,scale:i32,color:u32) {
    let text=fit_text(text,scale,(rect.w-6).max(1));
    s.text_case(rect.x+(rect.w-text_width(text,scale))/2,rect.y+(rect.h-7*scale)/2,text,scale,color);
}
fn bezel(s:&mut Screen, r:Rect, radius:i32, accent:u32, down:bool) {
    s.rounded_colors(r.x,r.y+3,r.w,r.h,radius,0x080c0a,0x080c0a);
    s.rounded_colors(r.x,r.y,r.w,r.h,radius,if down {0xb7f5a8}else{accent},0x36443b);
    s.rounded_colors(r.x+2,r.y+2,r.w-4,r.h-4,(radius-2).max(2),
        if down {0x315e37}else{0x26342c},if down {0x1e3923}else{0x151c19});
}
pub(super) fn draw(screen:&mut Screen,pad:&Gamepad) {
    let layout=XboxLayout::new(screen.width as i32,screen.height as i32);
    let (cx,cy,u)=layout.dpad;
    for (x,y,w,h) in [(cx-3*u/2,cy-u/2,3*u,u),(cx-u/2,cy-3*u/2,u,3*u)] {
        screen.rounded_colors(x,y,w,h,u/4,0x304639,0x141e18);
    }
    screen.rounded_colors(cx-u/4,cy-u/4,u/2,u/2,u/8,0x3c5d48,0x172a1c);
    for(i,(x,y,r))in layout.sticks.into_iter().enumerate(){
        let (dx,dy)=pad.stick_offset(i,r);
        bezel(screen,Rect{x:x-r,y:y-r,w:r*2,h:r*2},r,0x567064,dx!=0||dy!=0);
        screen.rounded_colors(x-r+8,y-r+8,(r-8)*2,(r-8)*2,r-8,0x0c1711,0x263c2d);
        screen.rect(x-r/2,y,r,1,0x476251);
        screen.rect(x,y-r/2,1,r,0x476251);
        let thumb=(r/2).max(9);
        let (dx,dy)=(dx*(r-thumb)/r,dy*(r-thumb)/r);
        bezel(screen,Rect{x:x+dx-thumb,y:y+dy-thumb,w:thumb*2,h:thumb*2},thumb,0x7ba98a,dx!=0||dy!=0);
    }
    for cap in &layout.caps {
        let r=cap.rect;
        let (accent,label,round)=match cap.label {
            "A"=>(0x85df73,"A",true),"B"=>(0xff8983,"B",true),
            "X"=>(0x80c0ff,"X",true),"Y"=>(0xffd56d,"Y",true),
            "UP"=>(0xa8bfb1,"^",false),"DOWN"=>(0xa8bfb1,"v",false),
            "LEFT"=>(0xa8bfb1,"<",false),"RIGHT"=>(0xa8bfb1,">",false),
            "XBOX"=>(0xa8ed9d,"XBOX",false),
            label=>(0xacc1b2,label,false),
        };
        let down=pad.cap_pressed(cap);
        bezel(screen,r,if round{r.w/2}else{(r.h/3).min(14)},accent,down);
        let scale=if text_width(label,2)<=r.w-8&&r.h>=20{2}else{1};
        centered(screen,r,label,scale,if down {0xf3fff3}else{accent});
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs,os::unix::fs::{PermissionsExt,symlink}};
    #[test]
    fn stream_hint_sets_visibility_but_touch_controller_and_modals_take_priority() {
        let mut controls=Controls::new();
        assert!(!controls.visible(true,false,false));
        controls.playing=true;
        assert!(controls.visible(true,false,false));
        assert!(!controls.visible(false,false,false));
        assert!(!controls.visible(true,true,false));
        assert!(!controls.visible(true,false,true));
        controls.toggle(true);
        assert!(!controls.visible(true,false,false));
        controls.toggle(false);
        assert!(controls.visible(true,false,false));
    }
    #[test]
    fn only_the_exact_private_stream_marker_activates_controls() {
        let dir=std::env::temp_dir().join(format!("diamond-xbox-marker-{}",std::process::id()));
        fs::create_dir(&dir).unwrap();
        let file=dir.join("state");
        fs::write(&file,b"playing\n").unwrap();
        fs::set_permissions(&file,fs::Permissions::from_mode(0o600)).unwrap();
        let uid=fs::metadata(&file).unwrap().uid();
        assert!(playing_at(&file,uid));
        assert!(!playing_at(&file,uid.wrapping_add(1)));
        symlink(&file,dir.join("link")).unwrap();
        assert!(!playing_at(&dir.join("link"),uid));
        fs::write(&file,b"playing!").unwrap();
        assert!(!playing_at(&file,uid));
        fs::remove_dir_all(dir).unwrap();
    }
}
