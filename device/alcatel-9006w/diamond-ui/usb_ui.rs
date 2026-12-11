// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The modal shares the original J36 renderer. Only the input adapter differs.
use super::{bounded_text,view,Screen,Gamepad,Rect,Touch,Event,text_width};
use super::input::ContactPoint;
use std::{fs,io,time::{Duration,Instant}};
const REQUEST:&str="/run/mixos-usb-mode-request";
const PAD:&str="/run/mixos-usb-touch-pad";
const STATE:&str="/run/mixos-usb-mode-state";
const ATTACH:&str="/run/mixos-usb-attachment";
const ERROR:&str="/run/mixos-usb-mode-error";
#[derive(Clone,Copy,Debug,PartialEq,Eq)]
enum Hit{Mode(usize),Protocol,Close,Standard}
pub struct Change{pub changed:bool,pub notice:Option<String>}
pub struct UsbUi {
    pub available:bool,pub mode:String,pub token:String,
    selected:Option<usize>,protocol:&'static str,pressed:Option<Hit>,
    pad:Gamepad,last_poll:Option<Instant>,last_report:Option<Instant>,
    last_error:String,pending_prompt:bool,await_release:bool,
}
fn atomic(path:&str,bytes:&[u8])->io::Result<()> {
    let tmp=format!("{path}.dashboard-{}",std::process::id());
    fs::write(&tmp,bytes)?;
    if let Err(error)=fs::rename(&tmp,path){let _=fs::remove_file(&tmp);return Err(error);}
    Ok(())
}
fn contains(rect:view::Rect,x:i32,y:i32)->bool {
    x>=rect.x&&y>=rect.y&&x<rect.x+rect.w&&y<rect.y+rect.h
}
fn standard_button(w:i32)->Rect{Rect{x:w-168,y:42,w:148,h:40}}
impl UsbUi {
    pub fn new()->Self{Self{available:false,mode:"standard".into(),token:String::new(),selected:None,
        protocol:"gip",pressed:None,pad:Gamepad::new(),last_poll:None,last_report:None,
        last_error:String::new(),pending_prompt:false,await_release:true}}
    pub fn active(&self)->bool{self.selected.is_some()||self.pad.visible}
    pub fn open(&mut self){self.selected=Some(1);self.pressed=None;self.await_release=true;}
    pub fn poll(&mut self,now:Instant,can_open:bool)->Change {
        let mut change=Change{changed:false,notice:None};
        if self.last_poll.is_some_and(|last|now.duration_since(last)<Duration::from_millis(200)){return change;}
        self.last_poll=Some(now);
        let state=bounded_text(STATE,32);
        let available=state.is_ok();
        if available!=self.available{self.available=available;change.changed=true;}
        let mode=state.unwrap_or_else(|_|"standard".into());
        let mode=if matches!(mode.as_str(),"standard"|"charge"|"pc"|"gip"|"hid"){mode}else{"standard".into()};
        let token=if available{bounded_text(ATTACH,128).unwrap_or_default()}else{String::new()};
        if token!=self.token {
            self.token=token;self.selected=None;self.pressed=None;self.await_release=true;
            self.pending_prompt=!self.token.is_empty();
            if self.token.is_empty(){self.pad=Gamepad::new();}
            change.changed=true;
        }
        if mode!=self.mode{
            self.mode=mode;
            self.pad=Gamepad::new();
            self.pad.visible=!self.token.is_empty()&&matches!(self.mode.as_str(),"gip"|"hid");
            self.await_release=true;self.last_report=None;
            change.changed=true;
            change.notice=Some(view::usb_label(&self.mode).into());
        }
        if self.pending_prompt&&can_open{self.pending_prompt=false;self.open();change.changed=true;}
        let error=bounded_text(ERROR,512).unwrap_or_default();
        if error!=self.last_error {
            self.last_error=error;
            change.changed=true;
            if !self.last_error.is_empty(){change.notice=Some(self.last_error.clone());}
        }
        change
    }
    fn hit(&self,w:i32,h:i32,x:i32,y:i32)->Option<Hit>{
        if self.selected.is_some() {
            let rect=view::usb_prompt_layout(w,h);
            for i in 0..3 {
                if contains(view::Rect{x:rect.x+12,y:rect.y+46+i as i32*42,w:rect.w-24,h:38},x,y){return Some(Hit::Mode(i));}
            }
            if contains(view::Rect{x:rect.x+12,y:rect.y+174,w:rect.w-24,h:38},x,y){
                return Some(if x<rect.x+rect.w*2/3{Hit::Protocol}else{Hit::Close});
            }
        }else if self.pad.visible&&standard_button(w).contains(x,y){return Some(Hit::Standard);}
        None
    }
    fn request(&mut self,mode:&str)->io::Result<()>{
        if self.token.is_empty()||!self.token.bytes().all(|b|b.is_ascii_digit()) {
            return Err(io::Error::new(io::ErrorKind::NotConnected,"USB cable is no longer connected"));
        }
        atomic(REQUEST,format!("{} {mode}\n",self.token).as_bytes())?;
        self.selected=None;self.pressed=None;self.await_release=true;
        Ok(())
    }
    fn activate(&mut self,hit:Hit)->io::Result<()>{
        match hit {
            Hit::Mode(i)=>{let mode=["charge","pc",self.protocol][i];self.request(mode)?;},
            Hit::Protocol=>{self.protocol=if self.protocol=="gip"{"hid"}else{"gip"};self.selected=Some(2);},
            Hit::Close=>{self.selected=None;self.pressed=None;self.await_release=true;},
            Hit::Standard=>self.request("standard")?,
        }
        Ok(())
    }
    pub fn event(&mut self,event:&Event,w:i32,h:i32)->io::Result<()>{
        match *event {
            Event::Touch(Touch::Down(x,y))=>{self.pressed=self.hit(w,h,x,y);if let Some(Hit::Mode(i))=self.pressed{self.selected=Some(i);}},
            Event::Touch(Touch::Up(x,y))=>{let hit=self.hit(w,h,x,y);if hit.is_some()&&hit==self.pressed{self.activate(hit.unwrap())?;}self.pressed=None;},
            Event::Touch(Touch::Cancel)=>{self.pressed=None;self.await_release=true;},
            Event::Key(103|105) if self.selected.is_some()=>{self.selected=Some((self.selected.unwrap()+2)%3);},
            Event::Key(108|106) if self.selected.is_some()=>{self.selected=Some((self.selected.unwrap()+1)%3);},
            Event::Key(28|0x130) if self.selected.is_some()=>self.activate(Hit::Mode(self.selected.unwrap()))?,
            Event::Key(0x133) if self.selected.is_some()=>self.activate(Hit::Protocol)?,
            Event::Key(1|0x131)=>self.activate(if self.selected.is_some(){Hit::Close}else{Hit::Standard})?,
            _=>{},
        }
        Ok(())
    }
    pub fn contacts(&mut self,points:&[ContactPoint],w:i32,h:i32)->bool{
        if points.is_empty(){self.await_release=false;}
        let points=if self.await_release||self.selected.is_some(){&[][..]}else{points};
        !self.pad.update(points,w,h).is_empty()
    }
    pub fn publish_pad(&mut self,now:Instant){
        if !self.pad.visible{return;}
        if self.last_report.is_some_and(|last|now.duration_since(last)<Duration::from_millis(16)){return;}
        self.last_report=Some(now);
        let _=atomic(PAD,&self.pad.usb_report());
    }
    pub fn draw(&self,screen:&mut Screen,phase:f32){
        let(w,h)=(screen.width as i32,screen.height as i32);
        if self.pad.visible {
            view::background(screen,phase);
            screen.text(24,49,view::usb_label(&self.mode),2,0xb7c4d9);
            let rect=standard_button(w);
            screen.rounded(rect.x,rect.y,rect.w,rect.h,8,0x465750);
            screen.text(rect.x+12,rect.y+12,"STANDARD MODE",1,0xffffff);
            for (i,(cx,cy,r)) in Gamepad::sticks(w,h).into_iter().enumerate(){
                let(dx,dy)=self.pad.stick_offset(i,r);
                screen.rounded(cx-r,cy-r,r*2,r*2,r,0x22483f);
                screen.rounded(cx+dx-12,cy+dy-12,24,24,12,0x8bb4a8);
            }
            for cap in Gamepad::caps(w,h){
                let rect=cap.rect;let color=if self.pad.cap_pressed(&cap){0x568778}else{0x284c42};
                screen.rounded(rect.x,rect.y,rect.w,rect.h,12,color);
                let scale=if text_width(cap.label,2)<rect.w-8{2}else{1};
                screen.text_case(rect.x+(rect.w-text_width(cap.label,scale))/2,rect.y+(rect.h-7*scale)/2,cap.label,scale,0xffffff);
            }
        }
        if let Some(selected)=self.selected {
            view::usb_mode_prompt(screen,selected,self.protocol,"");
            let rect=view::usb_prompt_layout(w,h);
            screen.text(rect.x+20,rect.y+183,"TAP MODE",1,0xd9e0df);
            screen.text(rect.x+rect.w/3,rect.y+183,"PROTOCOL",1,0xd9e0df);
            screen.text(rect.x+rect.w*2/3+12,rect.y+183,"CLOSE",1,0xd9e0df);
        }
    }
}
#[cfg(test)]
mod tests{
    use super::*;
    #[test]
    fn touch_prompt_uses_shared_j36_rows(){
        let mut ui=UsbUi::new();ui.open();
        let rect=view::usb_prompt_layout(640,480);
        for i in 0..3{assert_eq!(ui.hit(640,480,rect.x+30,rect.y+55+i as i32*42),Some(Hit::Mode(i)));}
        assert_eq!(ui.hit(640,480,rect.x+rect.w/2,rect.y+183),Some(Hit::Protocol));
        assert_eq!(ui.hit(640,480,rect.x+rect.w-24,rect.y+183),Some(Hit::Close));
    }
}
