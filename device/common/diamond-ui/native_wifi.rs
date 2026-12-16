// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The same native Wi-Fi view as J36, backed by the private device service.
// Socket I/O runs on a worker; the drawing/input thread only touches a mailbox.
use super::{input::Touch,view,Screen};
use super::super::keyboard::{Keyboard,Outcome};
use serde_json::{json,Value};
use std::{collections::{BTreeSet,VecDeque},io::{self,BufRead,BufReader,Read,Write},os::unix::net::UnixStream,
    sync::{mpsc,Arc,Mutex},thread,time::{Duration,Instant,SystemTime,UNIX_EPOCH}};
const SOCKET:&str="/run/diamond-services/notifications.sock";
#[derive(Clone,Debug,PartialEq,Eq)]
struct Network{ssid:String,hex:String,security:String,signal:i32,connected:bool}
#[derive(Clone,Debug,PartialEq,Eq)]
struct Operation{id:String,state:String,message:String}
#[derive(Clone,Debug,PartialEq,Eq)]
struct Snapshot{updated:u64,available:bool,state:String,message:String,scanning:bool,networks:Vec<Network>,addresses:Vec<String>,operations:Vec<Operation>}
fn invalid()->io::Error{io::Error::new(io::ErrorKind::InvalidData,"Invalid Wi-Fi service response")}
fn text(value:&Value,key:&str,limit:usize)->io::Result<String>{
    let s=value.get(key).and_then(Value::as_str).ok_or_else(invalid)?;
    if s.len()>limit||s.chars().any(char::is_control){return Err(invalid());}Ok(s.to_owned())
}
fn parse(value:Value)->io::Result<Snapshot>{
    if value.get("version").and_then(Value::as_u64)!=Some(1){return Err(invalid());}
    let values=value.get("networks").and_then(Value::as_array).ok_or_else(invalid)?;
    let operations=value.get("operations").and_then(Value::as_array).ok_or_else(invalid)?;
    let addresses=value.get("addresses").and_then(Value::as_array).ok_or_else(invalid)?;
    if values.len()>128||operations.len()>16||addresses.len()>8{return Err(invalid());}
    let mut networks=Vec::new();let mut seen=BTreeSet::new();
    for v in values{
        let hex=text(v,"ssid_hex",64)?;let security=text(v,"security",16)?;
        if hex.is_empty()||hex.len()%2!=0||!hex.bytes().all(|c|c.is_ascii_hexdigit())
            ||!matches!(security.as_str(),"open"|"wpa-psk"|"unsupported")||!seen.insert((hex.clone(),security.clone())){return Err(invalid());}
        let signal=v.get("signal_dbm").and_then(Value::as_i64).filter(|v|(-127..=0).contains(v)).ok_or_else(invalid)? as i32;
        networks.push(Network{ssid:text(v,"ssid",256)?,hex,security,signal,connected:v.get("connected").and_then(Value::as_bool).unwrap_or(false)});
    }
    let mut ops=Vec::new();
    for v in operations{
        let state=text(v,"state",16)?;if !matches!(state.as_str(),"queued"|"running"|"succeeded"|"failed"){return Err(invalid());}
        ops.push(Operation{id:text(v,"id",64)?,state,message:text(v,"message",512)?});
    }
    let addresses=addresses.iter().map(|v|v.as_str().filter(|s|s.len()<=64&&!s.chars().any(char::is_control)).map(str::to_owned).ok_or_else(invalid)).collect::<io::Result<Vec<_>>>()?;
    Ok(Snapshot{updated:value.get("updated_boottime_ms").and_then(Value::as_u64).ok_or_else(invalid)?,available:value.get("available").and_then(Value::as_bool).ok_or_else(invalid)?,state:text(&value,"state",64)?,
        message:if value.get("message").is_some(){text(&value,"message",512)?}else{String::new()},scanning:value.get("scanning").and_then(Value::as_bool).ok_or_else(invalid)?,networks,addresses,operations:ops})
}
fn exchange(mut socket:UnixStream,method:&str,args:Value)->io::Result<Value>{
    socket.set_read_timeout(Some(Duration::from_secs(2)))?;socket.set_write_timeout(Some(Duration::from_secs(2)))?;
    let mut request=serde_json::to_vec(&json!({"method":method,"args":args})).map_err(|_|invalid())?;
    if request.len()>8191{return Err(invalid());}request.push(b'\n');socket.write_all(&request)?;
    let mut reply=Vec::new();BufReader::new(socket.take(65537)).read_until(b'\n',&mut reply)?;
    if reply.len()>65536||!reply.ends_with(b"\n"){return Err(invalid());}
    let value:Value=serde_json::from_slice(&reply).map_err(|_|invalid())?;
    match value.get("ok").and_then(Value::as_bool) {
        Some(true)=>value.get("result").cloned().ok_or_else(invalid),
        Some(false)=>Err(io::Error::new(io::ErrorKind::PermissionDenied,text(&value,"error",512)?)),
        None=>Err(invalid()),
    }
}
fn request(method:&str,args:Value)->io::Result<Value>{
    // Connect failure proves that this particular operation was not sent.
    // After writing, a transport failure remains ambiguous and is reconciled by ID.
    let socket=UnixStream::connect(SOCKET).map_err(|_|io::Error::new(io::ErrorKind::PermissionDenied,"Wi-Fi service unavailable; request was not sent"))?;
    exchange(socket,method,args)
}
struct Job{id:String,args:Value}
#[derive(Default)]
struct Mailbox{snapshot:Option<(Snapshot,Instant)>,failed:VecDeque<(String,Option<String>)>}
enum Request { Refresh, Action(Job) }
pub struct Client{send:mpsc::SyncSender<Request>,mail:Arc<Mutex<Mailbox>>,next:Option<Instant>}
impl Client{
    pub fn new()->Self{
        let(send,receive)=mpsc::sync_channel(1);let mail=Arc::new(Mutex::new(Mailbox::default()));let shared=mail.clone();
        thread::spawn(move || {
            for job in receive {
                if let Request::Action(job) = job {
                    let response = request("wifi.action",job.args);
                    let accepted = response.as_ref().ok().is_some_and(|v|
                        v.get("accepted").and_then(Value::as_bool)==Some(true)
                        && v.get("operation_id").and_then(Value::as_str)==Some(job.id.as_str()));
                    if !accepted {
                        let rejected = response.err().filter(|e|e.kind()==io::ErrorKind::PermissionDenied)
                            .map(|e|e.to_string());
                        if let Ok(mut m)=shared.lock() {
                            if m.failed.len()<8 { m.failed.push_back((job.id,rejected)); }
                        }
                    }
                }
                if let Ok(value) = request("wifi.snapshot",json!({})).and_then(parse) {
                    let uptime = std::fs::read_to_string("/proc/uptime").ok()
                        .and_then(|v|super::radio_status::uptime_ms(&v));
                    if !value.available || uptime.is_some_and(|now|value.updated<=now.saturating_add(1000)
                            && now.saturating_sub(value.updated)<=8000) {
                        if let Ok(mut m)=shared.lock() { m.snapshot=Some((value,Instant::now())); }
                    }
                }
            }
        });
        Self{send,mail,next:None}
    }
    pub fn poll(&mut self,panel:&mut Panel,now:Instant,visible:bool)->bool{
        // The status bar has its own radio reader. Only the panel and
        // outstanding user actions need the full network list.
        if !visible && panel.pending.is_none() && panel.outbox.is_empty() {
            self.next=None;
            return false;
        }
        let before=panel.revision;
        if let Ok(mut m)=self.mail.try_lock(){
            if let Some((snapshot,received))=m.snapshot.take(){panel.apply(snapshot,received);}
            while let Some((id,rejected))=m.failed.pop_front(){if panel.pending.as_deref()==Some(id.as_str()){
                if let Some(reason)=rejected{panel.message=format!("Wi-Fi action failed: {reason}");panel.pending=None;panel.pending_since=None;}
                else {panel.message="Waiting for Wi-Fi acknowledgement; checking operation status".into();}
                // Transport ambiguity is not rejection. Reconcile the original
                // request ID; never submit a second mutating action automatically.
                panel.revision+=1;
            }}
        }
        if panel.received.is_some_and(|t|now.saturating_duration_since(t)>Duration::from_secs(8)){
            panel.received=None;panel.state.available=false;panel.state.networks.clear();panel.message="Wi-Fi service unavailable".into();panel.revision+=1;
        }
        if panel.pending.is_some()&&panel.pending_since.is_some_and(|at|now.saturating_duration_since(at)>Duration::from_secs(30)){
            panel.pending=None;panel.pending_since=None;panel.message="Request not confirmed. Check Wi-Fi state before retrying.".into();panel.revision+=1;
        }
        let next=now+Duration::from_millis(750);
        if let Some(job) = panel.outbox.pop_front() {
            match self.send.try_send(Request::Action(job)) {
                Ok(()) => self.next=Some(next),
                Err(mpsc::TrySendError::Full(request)) => {
                    if let Request::Action(job)=request { panel.outbox.push_front(job); }
                }
                Err(mpsc::TrySendError::Disconnected(_)) => {
                    panel.pending=None;
                    panel.message="Wi-Fi service unavailable".into();
                    panel.revision+=1;
                }
            }
        } else if self.next.is_none_or(|due|now>=due) {
            let _=self.send.try_send(Request::Refresh);
            self.next=Some(next);
        }
        visible && panel.revision!=before
    }
}
#[derive(Clone,Copy,PartialEq,Eq)]
enum Button{Network(usize),Scan,Disconnect,Forget,ConfirmForget,CancelForget,Back,Connect,Show}
pub struct Panel{
    state:Snapshot,selected:usize,scroll:usize,message:String,received:Option<Instant>,revision:u64,sequence:u64,prefix:String,
    pending:Option<String>,pending_since:Option<Instant>,outbox:VecDeque<Job>,keyboard:Option<(Network,Keyboard)>,forget_confirm:bool,
    hits:Vec<(view::Rect,Button)>,gesture:Option<(i32,i32,i32,usize,Option<Button>)>,preview:bool,scan_when_ready:bool,
}
impl Panel{
    pub fn new(preview:bool)->Self{Self{state:Snapshot{updated:0,available:false,state:"unavailable".into(),message:String::new(),scanning:false,networks:Vec::new(),addresses:Vec::new(),operations:Vec::new()},
        selected:0,scroll:0,message:if preview{"Wi-Fi not probed in preview"}else{"Waiting for Wi-Fi service"}.into(),received:None,revision:0,sequence:0,
        prefix:format!("wifi-{}-{:x}",std::process::id(),SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_micros()),
        pending:None,pending_since:None,outbox:VecDeque::new(),keyboard:None,forget_confirm:false,hits:Vec::new(),gesture:None,preview,scan_when_ready:false}}
    fn apply(&mut self,state:Snapshot,at:Instant){
        if let Some(selected)=self.state.networks.get(self.selected){if let Some(index)=state.networks.iter().position(|n|n.hex==selected.hex&&n.security==selected.security){self.selected=index;}}
        self.selected=self.selected.min(state.networks.len().saturating_sub(1));
        if let Some(id)=&self.pending{if let Some(op)=state.operations.iter().find(|o|&o.id==id){self.message=op.message.clone();if matches!(op.state.as_str(),"succeeded"|"failed"){self.pending=None;self.pending_since=None;if op.state=="failed"{self.message=format!("Wi-Fi action failed: {}",op.message);}}}}
        if !self.state.networks.iter().map(|n|(&n.hex,&n.security)).eq(state.networks.iter().map(|n|(&n.hex,&n.security))){self.gesture=None;}
        // A newer sample timestamp alone does not change a single pixel.
        self.received=Some(at);self.state.updated=state.updated;
        if self.state!=state{self.state=state;self.revision+=1;}
        if self.scan_when_ready&&self.state.available&&self.pending.is_none(){self.scan_when_ready=false;self.queue("scan",None);}
    }
    pub fn cancel_touch(&mut self){self.gesture=None;}
    pub fn open(&mut self){self.gesture=None;self.scroll=0;self.forget_confirm=false;if !self.preview&&self.pending.is_none(){self.queue("scan",None);}}
    pub fn editing(&self)->bool{self.keyboard.is_some()}
    pub fn close(&mut self){self.keyboard=None;self.gesture=None;self.forget_confirm=false;self.scan_when_ready=false;}
    pub fn navigate(&mut self,delta:i32){self.selected=(self.selected as i32+delta).clamp(0,self.state.networks.len().saturating_sub(1) as i32) as usize;self.revision+=1;}
    fn queue(&mut self,action:&str,network:Option<(Network,String)>){
        if self.preview{self.message="Preview: no network action sent".into();return;}
        if self.pending.is_some(){self.message="Waiting for current Wi-Fi action".into();return;}
        if !self.state.available {
            if action=="scan"{self.scan_when_ready=true;}
            self.message="Waiting for Wi-Fi service to become ready".into();self.revision+=1;return;
        }
        if action=="scan"&&self.state.scanning{self.message="Scan already running".into();self.revision+=1;return;}
        self.sequence+=1;let id=format!("{}-{:x}",self.prefix,self.sequence);
        let mut args=json!({"action":action,"request_id":id});if let Some((n,password))=network{args["ssid_hex"]=json!(n.hex);args["security"]=json!(n.security);args["password"]=json!(password);}
        self.pending=Some(id.clone());self.pending_since=Some(Instant::now());self.outbox.push_back(Job{id,args});self.message="Waiting for Wi-Fi".into();self.revision+=1;
    }
    fn activate(&mut self,index:usize){
        self.selected=index;if let Some(net)=self.state.networks.get(index).cloned(){match net.security.as_str(){
            "open"=>self.queue("connect",Some((net,String::new()))),"wpa-psk"=>{self.keyboard=Some((net,Keyboard::new(64,true)));},
            _=>self.message="This network's security is not supported".into(),
        }}
    }
    fn finish_keyboard(&mut self,outcome:Outcome){match outcome{
        Outcome::Cancel=>self.keyboard=None,
        Outcome::Done=>{if let Some((n,k))=&self.keyboard{let valid=(8..=63).contains(&k.text.len())||k.text.len()==64&&k.text.bytes().all(|c|c.is_ascii_hexdigit());
            if valid{let data=(n.clone(),k.text.clone());self.queue("connect",Some(data));self.keyboard=None;}else{self.message="Use 8–63 characters or a 64-digit hexadecimal key".into();}}},Outcome::Editing=>{},
    }}
    pub fn key(&mut self,key:u16)->bool{
        if self.forget_confirm{match key{1|0x131=>self.forget_confirm=false,28|0x130=>{self.forget_confirm=false;self.queue("forget",None);},_=>{}}return false;}
        if let Some((_,keyboard))=&mut self.keyboard{let result=keyboard.key(key);self.finish_keyboard(result);return false;}
        match key{1|158|0x131=>{self.close();return true;},103|105=>self.navigate(-1),108|106=>self.navigate(1),28|0x130=>self.activate(self.selected),0x134=>self.queue("scan",None),_=>{}}false
    }
    fn button(&mut self,button:Button)->bool{match button{
        Button::Network(i)=>self.activate(i),Button::Scan=>self.queue("scan",None),Button::Disconnect=>self.queue("disconnect",None),Button::Forget=>self.forget_confirm=true,
        Button::ConfirmForget=>{self.forget_confirm=false;self.queue("forget",None);},Button::CancelForget=>self.forget_confirm=false,
        Button::Back=>return self.key(1),Button::Connect=>self.finish_keyboard(Outcome::Done),Button::Show=>{if let Some((_,k))=&mut self.keyboard{k.key(0x134);}},
    }false}
    pub fn touch(&mut self,touch:Touch,width:i32,height:i32)->bool{
        let contains=|r:&view::Rect,px,py|px>=r.x&&px<r.x+r.w&&py>=r.y&&py<r.y+r.h;
        match touch{
            Touch::Down(x,y)=>self.gesture=Some((x,y,0,self.scroll,self.hits.iter().rev().find(|(r,_)|contains(r,x,y)).map(|(_,b)|*b))),
            Touch::Move(x,y)=>{if let Some((sx,sy,max,start,_))=&mut self.gesture{
                let(dx,dy)=(x-*sx,y-*sy);*max=(*max).max(dx.abs()).max(dy.abs());
                if self.keyboard.is_none()&&!self.forget_confirm&&*sy>=150&&*sy<height-50&&dy.abs()>12&&dy.abs()>dx.abs(){
                    self.scroll=(*start as i32-dy/42).clamp(0,self.state.networks.len().saturating_sub(view::wifi_visible(height-24)) as i32) as usize;
                }
            }},
            Touch::Up(x,y)=>{if let Some((sx,sy,max,_,pressed))=self.gesture.take(){if max.max((x-sx).abs()).max((y-sy).abs())<=12{
                if let Some((_,button))=self.hits.iter().rev().find(|(r,b)|Some(*b)==pressed&&contains(r,x,y)&&contains(r,sx,sy)){return self.button(*button);}
                if let Some((_,keyboard))=&mut self.keyboard{if let Some(outcome)=keyboard.touch_release((sx,sy),(x,y),width,height){self.finish_keyboard(outcome);}}
            }}},Touch::Cancel=>self.gesture=None,
        }false
    }
    fn pressed_button(&self)->Option<Button>{
        self.gesture.filter(|(_,_,max,_,_)|*max<=12).and_then(|(_,_,_,_,button)|button)
    }
    pub fn draw(&mut self,screen:&mut Screen,controller:bool){
        self.hits.clear();let(w,h)=(screen.width as i32,screen.height as i32);
        if let Some((network,keyboard))=&self.keyboard{
            if controller{keyboard.draw(screen,&network.ssid,8);}else{
                let pressed=self.gesture.filter(|(_,_,max,_,button)|*max<=12&&button.is_none()).map(|(x,y,_,_,_)|(x,y));
                keyboard.draw_touch(screen,&network.ssid,8,pressed);
            }
            screen.rect(0,h-34,w,34,screen.surface(0x111728));
            let buttons=[("B","CANCEL",Button::Back),("","CONNECT",Button::Connect),("Y","SHOW/HIDE",Button::Show)];
            if controller{self.buttons(screen,&buttons,true);}else{
                // DONE on the keyboard also connects; avoid covering any key.
                self.buttons_at(screen,&buttons[2..],false, h-38-((h-155)/4).clamp(26,48)*4-44);
            }
            if !self.message.is_empty(){screen.text_case(24,180,super::super::fit_text(&self.message,1,w-48),1,0xffb899);}
        }else{
            let status=if !self.state.available{if self.state.message.is_empty(){"Waiting for Wi-Fi service".to_owned()}else{self.state.message.clone()}}else if self.state.scanning{"Scanning…".to_owned()}else if self.state.state=="completed"{format!("CONNECTED{}",self.state.addresses.first().map(|a|format!(" / {a}")).unwrap_or_default())}else{self.state.state.to_uppercase()};
            let message=if self.pending.is_some()||self.message.starts_with("Request not")||self.message.starts_with("This network")||self.message.starts_with("Wi-Fi action failed"){self.message.clone()}else{status};
            let networks=self.state.networks.iter().map(|n|view::WifiNetwork{ssid:&n.ssid,secure:n.security!="open",supported:n.security!="unsupported",signal:n.signal,connected:n.connected}).collect::<Vec<_>>();
            self.scroll=self.scroll.min(networks.len().saturating_sub(view::wifi_visible(if controller{h}else{h-24})));
            let pressed=match self.pressed_button(){Some(Button::Network(i))=>Some(i),_=>None};
            let areas=if controller{let visible=view::wifi_visible(h);view::wifi_panel_from_pressed(screen,&message,&networks,self.selected.saturating_sub(visible.saturating_sub(1)),Some(self.selected),pressed)}else{view::wifi_panel_from_pressed(screen,&message,&networks,self.scroll,None,pressed)};
            for(i,r)in areas{self.hits.push((r,Button::Network(i)));}
            let buttons=[("Y","SCAN",Button::Scan),("","DISCONNECT",Button::Disconnect),("","FORGET",Button::Forget),("B","BACK",Button::Back)];
            self.buttons(screen,if controller{&buttons[..]}else{&buttons[..3]},controller);
        }
        if self.forget_confirm{
            self.hits.clear();let(x,y)=(w/2-190,h/2-85);screen.rounded(x,y,380,170,16,0x111e34);
            screen.text(x+18,y+18,"FORGET SAVED NETWORK?",2,0xf0efff);
            screen.text(x+18,y+49,"You can connect again with its password.",1,0xb7c4d9);
            for(i,(label,button))in [("FORGET",Button::ConfirmForget),("CANCEL",Button::CancelForget)].iter().enumerate(){let r=view::Rect{x:x+18+i as i32*176,y:y+94,w:168,h:48};
                let visual=r.pressed(self.pressed_button()==Some(*button),3,3);
                screen.rounded(visual.x,visual.y,visual.w,visual.h,10,if i==0{0x9e414d}else{0x304867});screen.text(r.x+18,r.y+17,label,2,0xffffff);self.hits.push((r,*button));}
        }
    }
    fn buttons(&mut self,s:&mut Screen,buttons:&[(&str,&str,Button)],controller:bool){
        let y=s.height as i32-if controller{47}else{68};self.buttons_at(s,buttons,controller,y);
    }
    fn buttons_at(&mut self,s:&mut Screen,buttons:&[(&str,&str,Button)],controller:bool,y:i32){
        let w=s.width as i32;let width=(w-48)/buttons.len() as i32;
        for(i,(key,label,button))in buttons.iter().enumerate(){let r=view::Rect{x:24+i as i32*width,y,w:width-6,h:38};
            let visual=r.pressed(self.pressed_button()==Some(*button),2,3);
            s.rounded(visual.x,visual.y,visual.w,visual.h,8,0x263b5a);let label=if controller&&!key.is_empty(){format!("{key} {label}")}else{(*label).to_owned()};
            let scale=if super::super::text_width(&label,2)<=r.w-12{2}else{1};s.text_case(r.x+6,r.y+(r.h-7*scale)/2,super::super::fit_text(&label,scale,r.w-12),scale,0xe5edf5);self.hits.push((r,*button));
        }
    }
}
#[cfg(test)]
mod tests{
    use super::*;
    #[test]fn sleeping_panel_only_finishes_pending_actions(){
        let (send,rx)=mpsc::sync_channel(1);
        let mut client=Client{send,mail:Arc::default(),next:None};
        let mut panel=Panel::new(false);
        let now=Instant::now();
        assert!(!client.poll(&mut panel,now,false));
        assert!(rx.try_recv().is_err());
        client.poll(&mut panel,now,true);
        assert!(matches!(rx.try_recv(),Ok(Request::Refresh)));
        panel.apply(parse(fixture()).unwrap(),now);
        let revision=panel.revision;
        let mut fresh=parse(fixture()).unwrap();fresh.updated+=1;
        panel.apply(fresh,now);
        assert_eq!(panel.revision,revision);
        panel.open();
        assert!(!client.poll(&mut panel,now,false));
        assert!(matches!(rx.try_recv(),Ok(Request::Action(_))));
        client.poll(&mut panel,now+Duration::from_secs(1),false);
        assert!(matches!(rx.try_recv(),Ok(Request::Refresh)));
    }
    fn fixture()->Value{json!({"version":1,"updated_boottime_ms":12000,"available":true,"state":"disconnected","scanning":false,"addresses":[],"operations":[],"networks":[{"ssid":"Example","ssid_hex":"4578616d706c65","security":"wpa-psk","signal_dbm":-63}]})}
    #[test]fn opening_before_service_readiness_defers_one_scan(){
        let mut p=Panel::new(false);p.open();assert!(p.outbox.is_empty());assert!(p.scan_when_ready);
        p.apply(parse(fixture()).unwrap(),Instant::now());assert_eq!(p.outbox.len(),1);
        p.apply(parse(fixture()).unwrap(),Instant::now());assert_eq!(p.outbox.len(),1);
        p.close();assert!(!p.scan_when_ready);
    }
    #[test]fn malformed_and_unbounded_networks_never_reach_the_panel(){
        let valid=parse(fixture()).unwrap();assert_eq!(valid.networks[0].signal,-63);
        for(key,value)in [("ssid_hex",json!("odd")),("security",json!("invented")),("signal_dbm",json!(1)),("ssid",json!("bad\nname"))]{let mut v=fixture();v["networks"][0][key]=value;assert!(parse(v).is_err());}
        let mut v=fixture();v["networks"]=json!(vec![v["networks"][0].clone();129]);assert!(parse(v).is_err());
    }
    #[test]fn password_actions_require_explicit_done_and_preserve_native_identity(){
        let mut p=Panel::new(false);p.apply(parse(fixture()).unwrap(),Instant::now());p.activate(0);assert!(p.outbox.is_empty());
        p.keyboard.as_mut().unwrap().1.text="short".into();p.finish_keyboard(Outcome::Done);assert!(p.outbox.is_empty());assert!(p.editing());
        p.keyboard.as_mut().unwrap().1.text="valid password".into();p.finish_keyboard(Outcome::Done);let job=p.outbox.pop_front().unwrap();assert_eq!(job.args["ssid_hex"],"4578616d706c65");assert_eq!(job.args["password"],"valid password");assert!(!p.editing());
        p.queue("scan",None);assert!(p.outbox.is_empty(),"pending operations must not multiply");
    }
    #[test]fn cancel_forget_and_repeated_touch_release_cannot_issue_network_changes(){
        let mut p=Panel::new(false);p.button(Button::Forget);assert!(p.outbox.is_empty());p.button(Button::CancelForget);assert!(p.outbox.is_empty());
        p.apply(parse(fixture()).unwrap(),Instant::now());p.activate(0);assert!(!p.key(1));assert!(!p.editing());assert!(p.outbox.is_empty());assert!(p.key(1));
        assert!(!p.touch(Touch::Up(30,170),640,480));assert!(p.outbox.is_empty());
    }
}
