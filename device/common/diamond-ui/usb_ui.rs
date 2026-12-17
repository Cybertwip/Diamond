// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The modal shares the original J36 renderer. Only the input adapter differs.
use super::{bounded_text,view,Screen,Gamepad,Rect,Touch,Event,text_width,touch_policy};
use super::input::ContactPoint;
use view::{GamepadProtocol,UsbMode};
const PAD_AVAILABLE:&str="/run/diamond-usb-pad-available";
const PC_AVAILABLE:&str="/run/diamond-usb-pc-available";
use std::{fs,io,path::Path,time::{Duration,Instant}};
const REQUEST:&str="/run/diamond-usb-mode-request";
const PAD:&str="/run/diamond-usb-touch-pad";
const STATE:&str="/run/diamond-usb-mode-state";
const ATTACH:&str="/run/diamond-usb-attachment";
const DEBUG_AVAILABLE:&str="/run/diamond-usb-debug-available";
const ERROR:&str="/run/diamond-usb-mode-error";
const IDLE:&str="/run/diamond-usb-idle";

// Called on the background status reader. Keep this separate from the
// user's mode request so an idle observation can never overwrite a tap.
// Configfs reports "charge" while probing without an attachment token.
fn idle_probe(mode:&str, token:&str, link:&str)->Option<String> {
    if mode=="standard" && !token.is_empty() && link.eq_ignore_ascii_case("disconnected") {
        Some(token.to_owned())
    } else if mode=="charge" && token.is_empty() && link=="not attached" {
        Some("unattached".into())
    } else { None }
}

#[derive(Default)]
pub(super) struct Discovery {
    charger: diamond_j36::usb::IdleCharger,
    probe: Option<String>,
}
impl Discovery {
    pub fn observe(&mut self, now:Instant, powered:bool, link:&str) {
        let mode=bounded_text(STATE,32).unwrap_or_default();
        let token=bounded_text(ATTACH,128).unwrap_or_default();
        let probe=idle_probe(&mode,&token,link);
        if self.probe!=probe {
            self.charger=Default::default();
            self.probe=probe;
        }
        if self.charger.poll(now,powered,self.probe.is_some()) {
            if let Some(token)=&self.probe { let _=atomic(IDLE,token.as_bytes()); }
        }
    }
}
#[derive(Clone,Copy,Debug,PartialEq,Eq)]
enum Hit{Mode(usize),Outside,Standard}
pub struct Change{pub changed:bool,pub notice:Option<String>}
pub struct UsbUi {
    pub available:bool,debug_available:bool,pub pad_available:bool,pub mode:String,pub token:String,
    pub protocol:GamepadProtocol,
    selected:Option<usize>,pressed:Option<Hit>,start:Option<(i32,i32)>,settings:bool,
    pad:Gamepad,last_poll:Option<Instant>,last_report:Option<Instant>,
    last_error:String,prompted:String,await_release:bool,
    pc_available:bool,vault_start:Option<Instant>,vault_error:String,
    vault_activity:Option<&'static str>,
}
// SET_CONFIGURATION alone doesn't mean a browser has reached the key.
// Keep the existing caption for drivers without the activity attribute.
fn vault_activity(value:&str)->Option<&'static str> {
    match value {
        "0"=>Some("USB connected. Waiting for a request"),
        "1"=>Some("USB request received"),
        "2"=>Some("USB key responding"),
        "3"=>Some("USB transfer failed. Reconnect the cable"),
        _=>None,
    }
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
    pub fn new()->Self{Self{available:false,debug_available:false,pad_available:false,mode:"standard".into(),token:String::new(),selected:None,
        protocol:if super::ACTIONS_USB {GamepadProtocol::Hid} else {GamepadProtocol::default()},pressed:None,start:None,settings:false,pad:Gamepad::new(),last_poll:None,last_report:None,
        last_error:String::new(),prompted:String::new(),await_release:true,
        pc_available:!super::ACTIONS_USB,vault_start:None,vault_error:String::new(),vault_activity:None}}
    // Only an explicit launch should take over USB. The native app also
    // runs in the background for enrollment and subsequent touch prompts.
    pub fn open_vault(&mut self,now:Instant) {
        if super::ACTIONS_USB {
            self.vault_error.clear();
            self.vault_start=Some(now+Duration::from_secs(3));
            self.last_poll=None;
        }
    }
    fn take_vault_request(&mut self,now:Instant,ready:bool)->bool {
        let Some(deadline)=self.vault_start else {return false;};
        if now>=deadline {
            self.vault_start=None;
            self.vault_error=if self.token.is_empty() {"USB service unavailable"} else {"Vault is not ready. Open Vault again."}.into();
            return false;
        }
        if self.token.is_empty() || !ready {return false;}
        self.vault_start=None;
        true
    }
    pub fn vault_status(&self)->Option<&str> {
        if !super::ACTIONS_USB {return None;}
        if self.mode=="vault" {return self.vault_activity;}
        if self.vault_start.is_some() {return Some("Starting USB key");}
        if !self.available || self.token.is_empty() {return Some("USB service unavailable");}
        if !self.vault_error.is_empty() {return Some(&self.vault_error);}
        if !self.last_error.is_empty() {return Some(&self.last_error);}
        None
    }
    pub fn active(&self)->bool{self.selected.is_some()||self.pad.visible}
    fn show_debug(&self)->bool{self.debug_available&&(self.settings||super::ACTIONS_USB)}
    fn modes(&self)->&'static [UsbMode] {
        match (self.pc_available, self.pad_available || !super::ACTIONS_USB) {
            (false,false)=>&[UsbMode::Charge],
            (false,true)=>&[UsbMode::Charge,UsbMode::Gamepad],
            (true,false)=>&[UsbMode::Pc,UsbMode::Charge],
            (true,true)=>&view::USB_MODES,
        }
    }
    fn mode_count(&self)->usize{self.modes().len()+usize::from(self.show_debug())}
    fn mode_request(&self,index:usize)->Option<&'static str>{
        if index==self.modes().len()&&self.show_debug(){Some("debug")}
        else {self.modes().get(index).map(|mode|mode.request(self.protocol))}
    }
    pub fn cancel_touch(&mut self){self.start=None;self.pressed=None;self.await_release=true;}
    fn dismiss(&mut self){self.selected=None;self.cancel_touch();}
    pub fn open(&mut self){self.settings=false;self.selected=Some(0);self.cancel_touch();}
    pub fn open_settings(&mut self){self.open();self.settings=true;}
    // The screen may have been locked since the supervisor first saw a PC.
    // Recheck the live discovery gadget before opening a deferred prompt.
    pub(super) fn prompt_host(&mut self,sysfs:&Path)->bool {
        if self.token.is_empty()||self.token==self.prompted||self.mode!="standard" {return false;}
        let charger=sysfs.join("class/power_supply/pm8916-usb");
        if (!super::ACTIONS_USB && !bounded_text(charger.join("present"),16).or_else(|_|bounded_text(charger.join("online"),16)).is_ok_and(|s|s=="1"))
            || !super::usb_state(sysfs).is_ok_and(|s|s.eq_ignore_ascii_case("configured")||s.eq_ignore_ascii_case("suspended")) {return false;}
        self.offer_prompt()
    }
    fn offer_prompt(&mut self)->bool {
        if self.token.is_empty()||self.token==self.prompted||self.mode!="standard" {return false;}
        self.prompted.clone_from(&self.token);
        self.open();
        true
    }
    pub fn poll(&mut self,now:Instant,can_open:bool,host_state:&str)->Change {
        let mut change=Change{changed:false,notice:None};
        if self.last_poll.is_some_and(|last|now.duration_since(last)<Duration::from_millis(200)){return change;}
        self.last_poll=Some(now);
        let state=bounded_text(STATE,32);
        let available=state.is_ok();
        if available!=self.available{self.available=available;change.changed=true;}
        let debug=available&&bounded_text(DEBUG_AVAILABLE,16).is_ok_and(|mark|mark=="enabled");
        let pad=super::ACTIONS_USB&&available&&bounded_text(PAD_AVAILABLE,16).is_ok_and(|mark|mark=="enabled");
        let token=if available{bounded_text(ATTACH,128).unwrap_or_default()}else{String::new()};
        let pc=!super::ACTIONS_USB || !token.is_empty() && bounded_text(PC_AVAILABLE,128).is_ok_and(|mark|mark==token);
        if self.debug_available!=debug||self.pad_available!=pad||self.pc_available!=pc {
            self.pc_available=pc;
            self.pad_available=pad;
            self.cancel_touch();
            self.debug_available=debug;
            if self.selected.is_some() {self.selected=Some(0);}
            change.changed=true;
        }
        let mode=state.unwrap_or_else(|_|"standard".into());
        let mode=if mode=="pc" && !pc {"charge".into()}
            else if super::ACTIONS_USB&&matches!(mode.as_str(),"vault"|"error")||matches!(mode.as_str(),"standard"|"charge"|"pc"|"gip"|"hid"|"debug"){mode}else{"standard".into()};
        let activity=if super::ACTIONS_USB && mode=="vault" {
            bounded_text("/sys/kernel/j13_fido/activity",4).ok().as_deref().and_then(vault_activity)
        } else {None};
        if self.vault_activity!=activity {
            self.vault_activity=activity;
            change.changed=true;
        }
        let was_connected=!self.token.is_empty();
        if token!=self.token {
            self.token=token;self.dismiss();
            if self.token.is_empty(){self.prompted.clear();self.pad=Gamepad::new();}
            change.changed=true;
        }
        if mode!=self.mode||was_connected!=!self.token.is_empty(){
            self.mode=mode;
            self.pad=Gamepad::new();
            self.pad.visible=!self.token.is_empty()&&matches!(self.mode.as_str(),"gip"|"hid");
            self.await_release=true;self.last_report=None;
            change.changed=true;
            if was_connected {change.notice=Some(view::usb_label(&self.mode).into());}
        }
        if self.vault_start.is_some() {
            let ready=bounded_text("/run/diamond-usb-vault-ready",16).is_ok_and(|v|v=="1")
                && bounded_text("/run/diamond-usb-vault-available",16).is_ok_and(|v|v=="enabled");
            if self.take_vault_request(now,ready) {
                if let Err(error)=self.request("vault"){
                    self.vault_error=error.to_string();
                    change.notice=Some(self.vault_error.clone());
                }
                change.changed=true;
            }else if self.vault_start.is_none(){change.changed=true;}
        }else if can_open && !self.active() {
            // The J13 gadget can be unregistered during a profile change.
            // Only the background status reader should enter its sysfs locks.
            change.changed |= if super::ACTIONS_USB {
                (host_state.eq_ignore_ascii_case("configured") || host_state.eq_ignore_ascii_case("suspended"))
                    && self.offer_prompt()
            } else {self.prompt_host(Path::new("/sys"))};
        }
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
            let rect=view::usb_prompt_layout_rows(w,h,self.mode_count());
            if !contains(rect,x,y){return Some(Hit::Outside);}
            for i in 0..self.mode_count() {
                if contains(view::usb_prompt_row(rect,i),x,y){return Some(Hit::Mode(i));}
            }
            let footer=view::usb_prompt_footer(rect);
            if contains(footer,x,y) && x<rect.x+rect.w/2 {
                if self.settings&&(matches!(self.mode.as_str(),"debug"|"pc")||super::ACTIONS_USB&&matches!(self.mode.as_str(),"charge"|"vault")){return Some(Hit::Standard);}
            }
        }else if self.pad.visible&&standard_button(w).contains(x,y){return Some(Hit::Standard);}
        None
    }
    fn request(&mut self,mode:&str)->io::Result<()>{
        self.request_to(mode,REQUEST)
    }
    fn request_to(&mut self,mode:&str,path:&str)->io::Result<()>{
        self.vault_start=None;
        self.vault_error.clear();
        if mode=="pc" && !self.pc_available {
            return Err(io::Error::new(io::ErrorKind::NotFound,"SD card unavailable"));
        }
        if self.token.is_empty()||!self.token.bytes().all(|b|b.is_ascii_digit()) {
            return Err(io::Error::new(io::ErrorKind::NotConnected,"USB cable is no longer connected"));
        }
        atomic(path,format!("{} {mode}\n",self.token).as_bytes())?;
        if super::ACTIONS_USB {
            // A manual choice supersedes any deferred auto-prompt on this cable.
            self.prompted.clone_from(&self.token);
            self.last_error.clear();
        }
        self.dismiss();
        Ok(())
    }
    fn activate(&mut self,hit:Hit)->io::Result<()>{
        match hit {
            Hit::Mode(i)=>if let Some(mode)=self.mode_request(i){self.request(mode)?;},
            Hit::Outside=>self.dismiss(),
            Hit::Standard=>self.request("standard")?,
        }
        Ok(())
    }
    pub fn event(&mut self,event:&Event,w:i32,h:i32)->io::Result<()>{
        match *event {
            Event::Touch(Touch::Down(x,y))=>{
                self.start=Some((x,y));self.pressed=self.hit(w,h,x,y);
                if let Some(Hit::Mode(i))=self.pressed{self.selected=Some(i);}
            },
            Event::Touch(Touch::Move(x,y))=>{
                if self.start.is_some_and(|(sx,sy)|(x-sx).abs().max((y-sy).abs())>touch_policy::SLOP) {
                    self.pressed=None;
                }
            },
            Event::Touch(Touch::Up(x,y))=>{
                let Some(start)=self.start.take() else{return Ok(());};
                let pressed=self.pressed.take();
                if self.selected.is_some() && touch_policy::swipe_right(start,(x,y),w) {
                    self.dismiss();
                } else if (x-start.0).abs().max((y-start.1).abs())<=touch_policy::SLOP {
                    if let Some(hit)=pressed.filter(|p|Some(*p)==self.hit(w,h,x,y)){self.activate(hit)?;}
                }
            },
            Event::Touch(Touch::Cancel)=>self.cancel_touch(),
            Event::Key(103|105) if self.selected.is_some()=>{self.selected=Some((self.selected.unwrap()+self.mode_count()-1)%self.mode_count());},
            Event::Key(108|106) if self.selected.is_some()=>{self.selected=Some((self.selected.unwrap()+1)%self.mode_count());},
            Event::Key(28|0x130) if self.selected.is_some()=>self.activate(Hit::Mode(self.selected.unwrap()))?,
            Event::Key(1|158|0x131|0x13a)=>if self.selected.is_some(){self.dismiss();}else{self.activate(Hit::Standard)?;},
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
            screen.text(rect.x+12,rect.y+12,"EXIT GAMEPAD",1,0xffffff);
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
            let hint=if super::ACTIONS_USB&&self.mode=="vault" {"EXIT SECURITY KEY"}
                else if super::ACTIONS_USB&&self.mode=="charge" {"EXIT CHARGE MODE"}
                else if self.settings&&self.mode=="pc" {"EXIT PC MODE"}
                else if self.settings&&self.mode=="debug" {"EXIT DEBUG"}else{"TAP MODE"};
            let title=if self.settings {"USB SETTINGS"}else{"USB CONNECTED"};
            view::usb_mode_prompt_for(screen,selected,hint,title,self.modes(),self.show_debug());
        }
    }
}
#[cfg(test)]
mod tests{
    use super::*;
    #[test]
    fn only_idle_discovery_can_yield_to_charging() {
        assert_eq!(idle_probe("standard","123","DISCONNECTED").as_deref(),Some("123"));
        assert_eq!(idle_probe("charge","","not attached").as_deref(),Some("unattached"));
        for link in ["CONNECTED","CONFIGURED","SUSPENDED","addressed","powered","Unavailable",""] {
            assert_eq!(idle_probe("standard","123",link),None);
        }
        for mode in ["charge","pc","debug","hid","gip","vault","error"] {
            assert_eq!(idle_probe(mode,"123","DISCONNECTED"),None);
        }
    }
    #[cfg(feature="joinet-j13")]
    #[test]
    fn vault_reports_a_missing_supervisor_and_driver_errors() {
        let mut ui=UsbUi::new();
        assert_eq!(ui.vault_status(),Some("USB service unavailable"));
        ui.available=true;
        ui.token="4".into();
        ui.mode="charge".into();
        ui.last_error="j13_fido: No such device".into();
        assert_eq!(ui.vault_status(),Some("j13_fido: No such device"));
        ui.mode="vault".into();
        assert!(ui.vault_status().is_none());
        for (value,caption) in [("0","USB connected. Waiting for a request"),("1","USB request received"),
                                ("2","USB key responding"),("3","USB transfer failed. Reconnect the cable")] {
            ui.vault_activity=vault_activity(value);
            assert_eq!(ui.vault_status(),Some(caption));
        }
        assert_eq!(vault_activity("unknown"),None);
        ui.mode="charge".into();
        assert_eq!(ui.vault_status(),Some("j13_fido: No such device"));
    }
    #[cfg(feature="joinet-j13")]
    #[test]
    fn explicit_vault_launch_requests_one_handoff_after_enrollment() {
        let now=Instant::now();
        for mode in ["pc","debug","charge","standard","hid"] {
            let mut ui=UsbUi::new();
            ui.mode=mode.into();
            assert!(!ui.take_vault_request(now,true));
            ui.open_vault(now);
            assert!(!ui.take_vault_request(now,true));
            ui.token="123".into();
            assert!(!ui.take_vault_request(now,false));
            assert!(ui.take_vault_request(now,true));
            assert!(!ui.take_vault_request(now,true));
            ui.open_vault(now);
            assert!(!ui.take_vault_request(now+Duration::from_secs(4),true));
        }
    }
    #[test]
    fn pc_mode_requests_once_and_exit_restores_standard(){
        let mut ui=UsbUi::new();
        ui.token="4".into();
        if super::super::ACTIONS_USB {
            assert!(ui.request("pc").is_err());
            ui.pc_available=true;
        }
        ui.open();
        let path=std::env::temp_dir().join(format!("diamond-pc-mode-{}",std::process::id()));
        assert_eq!(ui.mode_request(0),Some("pc"));
        ui.request_to("pc",path.to_str().unwrap()).unwrap();
        assert!(!ui.active());
        assert_eq!(fs::read_to_string(&path).unwrap(),"4 pc\n");
        fs::remove_file(path).unwrap();
        ui.mode="pc".into();
        ui.open_settings();
        let footer=view::usb_prompt_footer(view::usb_prompt_layout_rows(640,480,ui.mode_count()));
        assert_eq!(ui.hit(640,480,footer.x+8,footer.y+8),Some(Hit::Standard));
    }
    #[test]
    fn attachment_offers_only_supported_functions_and_settings_can_enable_debug(){
        let mut ui=UsbUi::new();ui.debug_available=true;ui.open();
        let modes:Vec<_>=(0..ui.mode_count()).filter_map(|i|ui.mode_request(i)).collect();
        if super::super::ACTIONS_USB {assert_eq!(modes,["charge","debug"]);
            ui.pad_available=true;
            assert_eq!(ui.mode_request(1),Some("hid"));
            assert_eq!(ui.mode_request(2),Some("debug"));
            ui.pc_available=true;
            assert_eq!(ui.mode_request(0),Some("pc"));
            assert_eq!(ui.mode_request(2),Some("hid"));
            assert_eq!(ui.mode_request(3),Some("debug"));}
        else {assert_eq!(modes,["pc","charge","gip"]);}
        ui.open_settings();
        let rect=view::usb_prompt_layout_rows(640,480,ui.mode_count());
        let row=view::usb_prompt_row(rect,ui.modes().len());
        assert_eq!(ui.hit(640,480,row.x+2,row.y+2),Some(Hit::Mode(ui.modes().len())));
        assert_eq!(ui.mode_request(ui.modes().len()),Some("debug"));
        ui.debug_available=false;
        assert_eq!(ui.mode_request(ui.modes().len()),None);
    }
    #[test]
    fn both_usb_pickers_dismiss_without_requesting_a_mode() {
        for settings in [false,true] {
            for (w,h) in [(640,480),(1024,600)] {
                let mut ui=UsbUi::new();
                let open=|ui:&mut UsbUi|if settings {ui.open_settings()} else {ui.open()};
                let touch=|ui:&mut UsbUi,t|ui.event(&Event::Touch(t),w,h).unwrap();
                ui.mode="debug".into();
                open(&mut ui);
                let panel=view::usb_prompt_layout_rows(w,h,ui.mode_count());
                let row=view::usb_prompt_row(panel,0);
                let (x,y)=(row.x+12,row.y+12);
                // A swipe can begin and end on a single wide mode row.
                touch(&mut ui,Touch::Down(x,y));
                touch(&mut ui,Touch::Up(x+145,y));
                assert!(!ui.active());
                open(&mut ui);
                touch(&mut ui,Touch::Up(3,3));
                touch(&mut ui,Touch::Down(x,y));
                touch(&mut ui,Touch::Move(x,y+60));
                touch(&mut ui,Touch::Up(x,y));
                touch(&mut ui,Touch::Down(x,y));
                touch(&mut ui,Touch::Cancel);
                touch(&mut ui,Touch::Up(x+145,y));
                assert!(ui.active());
                touch(&mut ui,Touch::Down(3,3));
                touch(&mut ui,Touch::Up(4,4));
                assert!(!ui.active());
                assert_eq!(ui.mode,"debug");
            }
        }
    }
    #[test]
    fn touch_prompt_uses_shared_j36_rows(){
        let mut ui=UsbUi::new();ui.open();
        let rect=view::usb_prompt_layout_rows(640,480,ui.mode_count());
        for i in 0..ui.modes().len(){
            let row=view::usb_prompt_row(rect,i);
            assert_eq!(ui.hit(640,480,row.x+10,row.y+10),Some(Hit::Mode(i)));
        }
        let footer=view::usb_prompt_footer(rect);
        assert_eq!(ui.hit(640,480,footer.x+4,footer.y+9),None);
        assert_eq!(ui.hit(640,480,rect.x+rect.w-24,footer.y+9),None);
        ui.event(&Event::Key(0x133),640,480).unwrap();
        assert_eq!(ui.protocol,if super::super::ACTIONS_USB {GamepadProtocol::Hid} else {GamepadProtocol::Gip});
    }
}
