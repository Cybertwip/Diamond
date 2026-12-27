// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Shared, non-blocking phone and application alerts. The service owns message storage and modem
// actions; this module owns only transient presentation and explicit user input.
use super::{fit_text, keyboard, shared_dashboard::Rect, text_width, Screen};
use serde_json::{json, Value};
use std::{collections::{BTreeSet, VecDeque}, io::{self, Read, Write},
    os::unix::net::UnixStream, sync::{mpsc, Arc, Mutex}, thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH}};

#[path = "app_notifications.rs"]
mod apps;

const SOCKET: &str = "/run/diamond-services/notifications.sock";
const MAX_REPLY: usize = 65536;
const MAX_TEXT: usize = 4096;
const CALL_STALE: Duration = Duration::from_secs(5);

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Mode { #[default] Alert, None }
impl Mode {
    pub fn parse(value: &str) -> Option<Self> { match value {"alert"=>Some(Self::Alert),"none"=>Some(Self::None),_=>None} }
    pub fn value(self) -> &'static str {if self==Self::Alert{"alert"}else{"none"}}
    pub fn title(self) -> &'static str {if self==Self::Alert{"ALERT"}else{"NONE"}}
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Kind { Call, Sms }
#[derive(Clone, Debug, PartialEq, Eq)]
struct Item { id:String, kind:Kind, number:String, display_name:String, text:String, state:String,
    can_reply:bool, can_answer:bool, can_decline:bool }
#[derive(Clone, Debug, PartialEq, Eq)]
struct Operation {id:String,state:String,message:String}
#[derive(Clone, Debug, PartialEq, Eq)]
struct Snapshot {epoch:String,revision:u64,mode:Mode,available:bool,unread:u64,items:Vec<Item>,operations:Vec<Operation>}

fn invalid() -> io::Error {io::Error::new(io::ErrorKind::InvalidData,"Invalid notification service response")}
fn string(value:&Value,key:&str,limit:usize)->io::Result<String> {
    let text=value.get(key).and_then(Value::as_str).ok_or_else(invalid)?;
    if text.chars().count()>limit||text.chars().any(|c|c=='\0'||c=='\u{1b}') {return Err(invalid());}
    Ok(text.to_owned())
}
fn item(value:&Value,inbox:bool)->io::Result<Item> {
    let id=string(value,"id",256)?;
    if id.is_empty(){return Err(invalid());}
    let kind=if inbox{Kind::Sms}else{match value.get("kind").and_then(Value::as_str){Some("call")=>Kind::Call,Some("sms")=>Kind::Sms,_=>return Err(invalid())}};
    let state=string(value,"state",24)?;
    let is_call=kind==Kind::Call;
    if is_call&&!matches!(state.as_str(),"incoming"|"waiting"|"active"|"held"|"dialing"|"ringing_out"){return Err(invalid());}
    let incoming=matches!(state.as_str(),"incoming"|"waiting");
    Ok(Item{id,kind,number:string(value,"number",128)?,display_name:if value.get("display_name").is_some(){string(value,"display_name",64)?}else{String::new()},text:string(value,"text",MAX_TEXT)?,state,
        can_reply:if inbox {value.get("direction").and_then(Value::as_str)==Some("incoming")}else{value.get("can_reply").and_then(Value::as_bool)==Some(true)},
        can_answer:incoming&&value.get("can_answer").and_then(Value::as_bool)==Some(true),
        can_decline:is_call&&value.get("can_decline").and_then(Value::as_bool)==Some(true)})
}
fn snapshot(value:Value)->io::Result<Snapshot> {
    if value.get("version").and_then(Value::as_u64)!=Some(1){return Err(invalid());}
    let items=value.get("items").and_then(Value::as_array).ok_or_else(invalid)?;
    let operations=value.get("operations").and_then(Value::as_array).ok_or_else(invalid)?;
    if items.len()>8||operations.len()>16{return Err(invalid());}
    let items=items.iter().map(|v|item(v,false)).collect::<io::Result<Vec<_>>>()?;
    if items.iter().filter(|v|v.kind==Kind::Call).count()>4||items.iter().filter(|v|v.kind==Kind::Sms).count()>4{return Err(invalid());}
    let mut ids=BTreeSet::new();
    if items.iter().any(|v|!ids.insert(v.id.clone())){return Err(invalid());}
    let mut ops=Vec::new();
    for value in operations {
        let state=string(value,"state",16)?;
        if !matches!(state.as_str(),"queued"|"running"|"succeeded"|"failed"|"unknown"){return Err(invalid());}
        ops.push(Operation{id:string(value,"id",64)?,state,message:string(value,"message",512)?});
    }
    Ok(Snapshot{epoch:string(&value,"epoch",128)?,revision:value.get("revision").and_then(Value::as_u64).ok_or_else(invalid)?,
        mode:Mode::parse(value.get("mode").and_then(Value::as_str).unwrap_or("")).ok_or_else(invalid)?,
        available:value.get("available").and_then(Value::as_bool).ok_or_else(invalid)?,
        unread:value.get("unread").and_then(Value::as_u64).ok_or_else(invalid)?,items,operations:ops})
}

#[derive(Clone)]
struct Command {method:&'static str,args:Value,operation:Option<String>}
enum Reply {ActionUnknown(String),Operation(Operation),ModeFailed,Inbox(Vec<Item>),InboxFailed}
#[derive(Default)]
struct Mailbox {snapshot:Option<(Snapshot,Instant)>,replies:VecDeque<Reply>}
pub struct Client {apps:Option<apps::Bridge>,send:mpsc::SyncSender<Command>,mailbox:Arc<Mutex<Mailbox>>}
fn request(path:&str,method:&str,args:Value)->io::Result<Value> {
    exchange(UnixStream::connect(path)?,method,args)
}
fn exchange(mut socket:UnixStream,method:&str,args:Value)->io::Result<Value> {
    let mut bytes=serde_json::to_vec(&json!({"method":method,"args":args})).map_err(|_|invalid())?;
    if bytes.len()>=8192{return Err(invalid());}
    bytes.push(b'\n');
    socket.set_read_timeout(Some(Duration::from_millis(350)))?;
    socket.set_write_timeout(Some(Duration::from_millis(350)))?;
    socket.write_all(&bytes)?;
    let mut reply=Vec::new();socket.take((MAX_REPLY+1) as u64).read_to_end(&mut reply)?;
    if reply.len()>MAX_REPLY||!reply.ends_with(b"\n"){return Err(invalid());}
    let envelope:Value=serde_json::from_slice(&reply).map_err(|_|invalid())?;
    if envelope.get("ok").and_then(Value::as_bool)!=Some(true){return Err(invalid());}
    envelope.get("result").cloned().ok_or_else(invalid)
}
impl Client {
    pub fn new()->Self {
        let mut client=Self::at(SOCKET.into());
        client.apps=apps::Bridge::open().map_err(|e|eprintln!("Diamond app notifications: {e}")).ok();
        client
    }
    fn at(path:String)->Self {
        let(send,receive)=mpsc::sync_channel::<Command>(16);
        let mailbox=Arc::new(Mutex::new(Mailbox::default()));let worker=mailbox.clone();
        thread::spawn(move||{
            let mut poll=Instant::now();
            loop {
                match receive.recv_timeout(poll.saturating_duration_since(Instant::now())) {
                    Ok(command)=>{
                        let response=request(&path,command.method,command.args);
                        let reply=match command.method {
                            "inbox.list"=>Some(match response.and_then(|value|{
                                let entries=value.get("messages").and_then(Value::as_array).ok_or_else(invalid)?;
                                if entries.len()>32{return Err(invalid());}
                                entries.iter().map(|v|item(v,true)).collect::<io::Result<Vec<_>>>()
                            }){Ok(items)=>Reply::Inbox(items),Err(_)=>Reply::InboxFailed}),
                            "notifications.mode" if response.is_err()=>Some(Reply::ModeFailed),
                            "notifications.operation"=>Some(match response.and_then(|value|Ok(Operation{id:string(&value,"id",64)?,state:string(&value,"state",16)?,message:string(&value,"message",512)?})) {
                                Ok(operation)=>Reply::Operation(operation),Err(_)=>Reply::ActionUnknown(command.operation.unwrap_or_default()),
                            }),
                            _ if response.is_err()=>command.operation.map(Reply::ActionUnknown),
                            _=>None,
                        };
                        if let Some(reply)=reply {if let Ok(mut mail)=worker.lock(){
                            if mail.replies.len()==32{mail.replies.pop_front();}mail.replies.push_back(reply);
                        }}
                        poll=Instant::now();
                    },
                    Err(mpsc::RecvTimeoutError::Disconnected)=>break,
                    Err(mpsc::RecvTimeoutError::Timeout)=>{},
                }
                if Instant::now()>=poll {
                    if let Ok(value)=request(&path,"notifications.snapshot",json!({})).and_then(snapshot) {
                        if let Ok(mut mail)=worker.lock(){mail.snapshot=Some((value,Instant::now()));}
                    }
                    poll=Instant::now()+Duration::from_millis(600);
                }
            }
        });
        Self{apps:None,send,mailbox}
    }
    // Called from the event loop; never waits for a socket, modem, or filesystem.
    pub fn poll(&self,overlay:&mut Overlay,now:Instant)->bool {
        let before=overlay.generation;
        if let Ok(mut mail)=self.mailbox.try_lock(){
            if let Some((value,received))=mail.snapshot.take(){overlay.apply(value,received);}
            while let Some(reply)=mail.replies.pop_front(){overlay.reply(reply);}
        }
        overlay.tick(now);
        if overlay.apps.poll(self.apps.as_ref(),overlay.mode,now) {overlay.generation+=1;}
        if !overlay.show_app() {overlay.apps.cancel_touch();}
        while let Some(command)=overlay.outbox.pop_front(){
            match self.send.try_send(command) {
                Ok(())=>{},
                Err(mpsc::TrySendError::Full(command))=>{overlay.outbox.push_front(command);break;},
                Err(mpsc::TrySendError::Disconnected(command))=>{
                    if let Some(id)=command.operation{overlay.reply(Reply::ActionUnknown(id));}
                    break;
                },
            }
        }
        overlay.generation!=before
    }
}

#[derive(Clone,Copy,Debug,PartialEq,Eq)]
enum Button { Reply,Answer,Decline,Dismiss,Send,Cancel,Back,Inbox(usize) }
struct Active {item:Item,until:Instant,presented:bool,started:Instant,editor:Option<keyboard::Keyboard>,buttons:bool,focus:usize,
    operation:Option<String>,status:String,uncertain:bool}
pub struct Overlay {
    apps:apps::Alerts,
    mode:Mode,pending_mode:bool,latest:Option<Snapshot>,received:Option<Instant>,
    active:Option<Active>,interrupted:Option<Active>,parked:Vec<Active>,waiting:VecDeque<Item>,seen:BTreeSet<String>,seen_order:VecDeque<String>,
    suppressed_calls:BTreeSet<String>,outbox:VecDeque<Command>,arrival:bool,generation:u64,sequence:u64,prefix:String,
    hits:Vec<(Rect,Button)>,touch:Option<(i32,i32,Option<Button>)>,
    phone_open:bool,inbox_open:bool,inbox:Vec<Item>,inbox_selected:usize,inbox_status:String,next_operation_check:Instant,next_mode_retry:Instant,controller:bool,
}
impl Overlay {
    pub fn new(mode:Mode)->Self {
        let stamp=SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos();
        Self{apps:apps::Alerts::default(),mode,pending_mode:false,latest:None,received:None,active:None,interrupted:None,parked:Vec::new(),waiting:VecDeque::new(),seen:BTreeSet::new(),seen_order:VecDeque::new(),
            suppressed_calls:BTreeSet::new(),outbox:VecDeque::new(),arrival:false,generation:1,sequence:0,prefix:format!("ui-{}-{stamp:x}",std::process::id()),
            hits:Vec::new(),touch:None,phone_open:false,inbox_open:false,inbox:Vec::new(),inbox_selected:0,inbox_status:String::new(),next_operation_check:Instant::now(),next_mode_retry:Instant::now()+Duration::from_secs(5),controller:!cfg!(feature="touch-dashboard")}
    }
    pub fn take_arrival(&mut self)->bool {
        let arrival=self.apps.take_arrival();
        (std::mem::take(&mut self.arrival) && self.active.is_some() && self.mode==Mode::Alert) || (arrival&&self.show_app())
    }

    // Lock cards never mark the banner as presented, install hit targets,
    // or expose a partially typed reply.
    fn lock_card<'a>(&'a self, private:bool, update:Option<&'a str>)->Option<(&'a str,&'a str,&'a str)> {
        if let Some(item)=self.active.as_ref().filter(|_| self.mode==Mode::Alert).map(|a| &a.item) {
            let sender=if item.display_name.is_empty(){&item.number}else{&item.display_name};
            return Some(match (&item.kind,private) {
                (Kind::Sms,true)=>("Messages","New message","Unlock to view"),
                (Kind::Call,true)=>("Phone","Incoming call","Unlock to view"),
                (Kind::Sms,false)=>("Messages",sender,&item.text),
                (Kind::Call,false)=>("Phone",sender,"Incoming call"),
            });
        }
        if self.show_app() { if let Some(card)=self.apps.lock_card(private) {return Some(card);} }
        update.map(|text| ("Diamond",diamond_j36::localization::translate("Software update"),text))
    }

    pub fn draw_locked(&self, screen:&mut Screen, clock:&str, battery:&str, touch:bool,
                       private:bool, update:Option<&str>, unavailable:bool) {
        let (w,h)=(screen.width as i32,screen.height as i32);
        let cx=w/2;
        screen.light=false;
        screen.rounded_colors(0,0,w,h,0,0x162f53,0x070f20);
        let center=|s:&mut Screen,y,text:&str,scale,color| {
            let text=fit_text(text,scale,w-36);
            s.text_case(cx-text_width(&text,scale)/2,y,&text,scale,color);
        };
        let y=(h/10).min(90);
        screen.rounded(cx-9,y,18,21,8,0xcfe6ff);
        screen.rounded(cx-6,y+3,12,16,6,0x172e53);
        screen.rounded(cx-13,y+10,26,20,5,0xe2f2ff);
        screen.rounded(cx-2,y+17,4,7,2,0x264364);
        let time=clock.split_whitespace().find(|s|s.contains(':')).unwrap_or("--:--");
        let scale=(w/66).min(h/62).clamp(3,6);
        center(screen,y+46,time,scale,0xf3f8ff);
        let date=clock.split_whitespace().next().filter(|s|s.contains('-')).unwrap_or("");
        let info=if date.is_empty(){battery.to_owned()}else{format!("{date}    {battery}")};
        center(screen,y+52+8*scale,&info,if w>=420 && h>=350 {2}else{1},0xb9d2f1);
        if let Some((source,title,body))=self.lock_card(private,update) {
            let width=(w-32).min(530);
            let x=cx-width/2;
            let large=h>=350;
            let height=if large {116}else{74};
            let top=(h/2).min(h-height-44);
            screen.rounded_colors(x,top,width,height,18,0x436084,0x2d496c);
            screen.rounded_colors(x+1,top+1,width-2,height-2,17,0x243f61,0x192d49);
            let scale=if large {2}else{1};
            let badge=if large {30}else{20};
            let (bx,by)=(x+16,top+12);
            screen.rounded_colors(bx,by,badge,badge,badge/3,0x5bceff,0x1461df);
            if source=="Messages" {
                let pad=badge/5;
                screen.rounded_colors(bx+pad,by+pad,badge-2*pad,badge/2,pad,0xffffff,0xe2f5ff);
                screen.triangle(((bx+pad+2) as f32,(by+badge/2) as f32),
                    ((bx+pad+2) as f32,(by+badge-pad) as f32),
                    ((bx+badge/2) as f32,(by+badge/2) as f32),0xe2f5ff);
            } else {
                let initial=source.chars().next().unwrap_or('A').to_string();
                screen.text_case(bx+(badge-text_width(&initial,scale))/2,by+(badge-7*scale)/2,&initial,scale,0xffffff);
            }
            screen.text_case(bx+badge+10,by+(badge-7*scale)/2,source,scale,0xc3e3ff);
            let header=top+if large {51}else{37};
            let title_scale=if text_width(title,scale)>width-32 {1}else{scale};
            screen.text_case(x+16,header,fit_text(title,title_scale,width-32),title_scale,0xffffff);
            let text=body.split_whitespace().collect::<Vec<_>>().join(" ");
            let lines=if large {2}else{1};
            let body_scale=if source=="Diamond" && text_width(&text,scale)>(width-32)*lines {1}else{scale};
            wrap(screen,x+16,header+scale*11,&text,width-32,body_scale,0xd5e4f6,lines as usize);
        }
        let hint=if unavailable {"Passcode unavailable. Try again."}
            else if touch {"Swipe up or press power to unlock"} else {"Press power to unlock"};
        center(screen,h-if h>=350 {55}else{31},hint,if w>=530 {2}else{1},0xcfe3fa);
        if touch {screen.rounded(cx-38,h-15,76,4,2,0xe3efff);}
    }

    pub fn mode(&self)->Mode {self.mode}
    pub fn revision(&self)->u64 {self.generation}
    #[cfg(feature="touch-dashboard")]
    pub fn set_controller(&mut self,available:bool){if self.controller!=available{self.controller=available;self.generation+=1;}}
    fn show_app(&self)->bool {self.active.is_none()&&!self.inbox_open&&!self.phone_open&&self.apps.visible()}
    pub fn visible(&self)->bool {self.active.is_some()||self.inbox_open||self.phone_open||self.apps.visible()}
    pub fn captures(&self)->bool {self.active.is_some()||self.inbox_open||self.phone_open||self.apps.captures()}
    pub fn editing(&self)->bool {self.active.as_ref().is_some_and(|v|v.editor.is_some())}
    #[cfg(feature="touch-dashboard")]
    pub fn modal(&self)->bool {self.editing()||self.inbox_open||self.phone_open||self.controller&&self.captures()||self.show_app()&&self.apps.prompt()}
    #[cfg(feature="touch-dashboard")]
    pub fn cancel_touch(&mut self) {self.apps.cancel_touch();self.touch=None;self.hits.clear();}
    #[cfg(feature="touch-dashboard")]
    pub fn animating(&self,now:Instant)->bool {
        self.active.as_ref().is_some_and(|a|a.editor.is_none()&&
            (now.saturating_duration_since(a.started)<Duration::from_millis(450)||
             a.item.kind==Kind::Sms&&a.operation.is_none()&&a.presented&&a.until.saturating_duration_since(now)<Duration::from_millis(350)))
    }
    pub fn toggle_mode(&mut self) {
        self.mode=if self.mode==Mode::Alert{Mode::None}else{Mode::Alert};self.pending_mode=true;
        self.next_mode_retry=Instant::now()+Duration::from_secs(5);
        self.waiting.clear();
        if !self.editing(){self.active=None;}
        self.outbox.push_back(Command{method:"notifications.mode",args:json!({"mode":self.mode.value()}),operation:None});
        self.generation+=1;
    }
    #[cfg(test)]
    pub fn open_inbox(&mut self) {
        self.inbox_open=true;self.inbox_status="Loading messages...".into();self.inbox_selected=0;
        self.outbox.push_back(Command{method:"inbox.list",args:json!({"limit":32}),operation:None});self.generation+=1;
    }
    #[cfg(feature="touch-dashboard")]
    pub fn preview(&mut self,fixture:&str)->Result<(),&'static str> {
        // Explicit offline preview fixtures never enqueue a modem action.
        let now=Instant::now();
        let mut entry=Item{id:"preview-only".into(),kind:Kind::Sms,number:"555 0100".into(),display_name:"Alex".into(),text:"Are you free after this game?".into(),state:"received".into(),can_reply:true,can_answer:false,can_decline:false};
        match fixture {
            "sms"=>self.activate(entry,now),
            "call"=>{entry.kind=Kind::Call;entry.state="incoming".into();entry.text=String::new();entry.can_answer=true;entry.can_decline=true;self.activate(entry,now);},
            "reply"=>{self.activate(entry,now);self.button(Button::Reply,now);self.active.as_mut().unwrap().editor.as_mut().unwrap().text="Yes, in a few minutes.".into();},
            "alice"=>{self.inbox_open=true;self.inbox=vec![entry];},
            _=>return Err("notification preview must be call, sms, reply or alice"),
        }
        if let Some(active)=&mut self.active {active.started=now-Duration::from_secs(1);}
        self.outbox.clear();Ok(())
    }
    fn remember(&mut self,id:&str)->bool {
        if !self.seen.insert(id.to_owned()){return false;}
        self.seen_order.push_back(id.to_owned());
        while self.seen_order.len()>256 {if let Some(old)=self.seen_order.pop_front(){self.seen.remove(&old);}}
        true
    }
    fn activate(&mut self,item:Item,now:Instant) {
        self.arrival=true;
        self.active=if let Some(index)=self.parked.iter().position(|v|v.item.id==item.id){Some(self.parked.remove(index))}
            else {Some(Active{item,until:now+Duration::from_secs(12),presented:false,started:now,editor:None,buttons:true,focus:0,operation:None,status:String::new(),uncertain:false})};
        self.touch=None;self.generation+=1;
    }
    fn apply(&mut self,value:Snapshot,now:Instant) {
        let changed=self.latest.as_ref()!=Some(&value)||self.received.is_none_or(|at|now.saturating_duration_since(at)>=CALL_STALE);
        let new_epoch=self.latest.as_ref().is_some_and(|old|old.epoch!=value.epoch);
        if new_epoch {
            self.suppressed_calls.clear();
            for active in self.active.iter_mut().chain(self.interrupted.iter_mut()).chain(self.parked.iter_mut()).filter(|v|v.operation.is_some()) {
                active.uncertain=true;active.status="Service restarted; delivery is unknown. Draft kept.".into();
            }
        }
        if !self.pending_mode||value.mode==self.mode {self.mode=value.mode;self.pending_mode=false;}
        for active in self.active.iter_mut().chain(self.interrupted.iter_mut()).chain(self.parked.iter_mut()) {
            if let Some(id)=&active.operation {
                if let Some(op)=value.operations.iter().find(|op|&op.id==id) {
                    update_operation(active,op,now);
                }
            }
        }
        self.parked.retain(|v|v.editor.is_some()||v.operation.is_some());
        if let Some(active)=&mut self.active {
            if active.item.kind==Kind::Call {
                if let Some(item)=value.items.iter().find(|v|v.kind==Kind::Call&&v.id==active.item.id){active.item=item.clone();}
                else {self.active=None;}
            }
        }
        for entry in value.items.iter().filter(|entry|entry.kind==Kind::Sms) {
            if self.remember(&entry.id)&&self.mode==Mode::Alert {
                if self.waiting.len()==4{self.waiting.pop_front();}self.waiting.push_back(entry.clone());
            }
        }
        if self.mode==Mode::None {self.waiting.clear();if !self.editing(){self.active=None;}}
        else {
            let call=value.items.iter().find(|v|v.kind==Kind::Call&&matches!(v.state.as_str(),"incoming"|"waiting")&&!self.suppressed_calls.contains(&v.id));
            if let Some(call)=call {
                if self.active.as_ref().is_some_and(|v|v.item.kind==Kind::Sms)&&self.interrupted.is_none(){self.interrupted=self.active.take();}
                if self.active.is_none(){self.activate(call.clone(),now);}
            }
        }
        self.received=Some(now);self.latest=Some(value);
        if changed{self.generation+=1;}
        self.tick(now);
    }
    fn reply(&mut self,reply:Reply) {
        match reply {
            Reply::ActionUnknown(id)=>for active in self.active.iter_mut().chain(self.interrupted.iter_mut()).chain(self.parked.iter_mut()).filter(|v|v.operation.as_deref()==Some(&id)) {
                active.uncertain=true;active.status="No confirmation; delivery is unknown. Draft kept.".into();
            },
            Reply::Operation(operation)=>for active in self.active.iter_mut().chain(self.interrupted.iter_mut()).chain(self.parked.iter_mut()).filter(|v|v.operation.as_deref()==Some(&operation.id)) {
                update_operation(active,&operation,Instant::now());
            },
            Reply::ModeFailed=>{self.next_mode_retry=Instant::now()+Duration::from_secs(5);self.inbox_status="Alert preference is pending until the service reconnects.".into();},
            Reply::Inbox(items)=>{self.inbox=items;self.inbox_selected=self.inbox_selected.min(self.inbox.len().saturating_sub(1));self.inbox_status=if self.inbox.is_empty(){"No messages".into()}else{String::new()};},
            Reply::InboxFailed=>{self.inbox_status="SMS is unavailable on this device. The message service is not connected.".into();},
        }
        self.generation+=1;
    }
    fn tick(&mut self,now:Instant) {
        let expire=self.active.as_ref().is_some_and(|v|{
            if v.item.kind==Kind::Call {self.received.is_none_or(|last|now.saturating_duration_since(last)>=CALL_STALE)}
            else {v.presented&&v.editor.is_none()&&v.operation.is_none()&&now>=v.until}
        });
        if expire {self.active=None;self.generation+=1;}
        if self.active.is_none() {if let Some(active)=self.interrupted.take(){self.active=Some(active);self.generation+=1;}}
        if self.active.is_none()&&self.mode==Mode::Alert&&!self.inbox_open {
            if let Some(next)=self.waiting.pop_front(){self.activate(next,now);}
        }
        if now>=self.next_operation_check&&self.outbox.len()<8 {
            self.next_operation_check=now+Duration::from_secs(2);
            let ids:Vec<_>=self.active.iter().chain(self.interrupted.iter()).chain(self.parked.iter()).filter_map(|v|v.operation.clone()).take(6).collect();
            for id in ids{self.outbox.push_back(Command{method:"notifications.operation",args:json!({"request_id":id}),operation:Some(id)});}
        }
        // Reapplying a preference is idempotent; sending a message never is.
        if self.pending_mode&&now>=self.next_mode_retry&&self.outbox.len()<8 {
            self.next_mode_retry=now+Duration::from_secs(5);
            if !self.outbox.iter().any(|v|v.method=="notifications.mode") {
                self.outbox.push_back(Command{method:"notifications.mode",args:json!({"mode":self.mode.value()}),operation:None});
            }
        }
    }
    fn action(&mut self,action:&str,text:Option<String>) {
        if self.outbox.len()>=16 {return;}
        let Some(active)=&mut self.active else{return;};
        if active.operation.is_some() {return;}
        self.sequence+=1;let id=format!("{}-{:x}",self.prefix,self.sequence);
        let mut args=json!({"action":action,"id":active.item.id,"request_id":id});
        if let Some(text)=text {args["text"]=json!(text);}
        active.operation=Some(id.clone());active.status="Queued...".into();active.uncertain=false;
        self.outbox.push_back(Command{method:"notifications.action",args,operation:Some(id)});
        self.generation+=1;
    }
    fn button(&mut self,button:Button,now:Instant) {
        match button {
            Button::Back=>{self.inbox_open=false;self.phone_open=false;self.generation+=1;},
            Button::Inbox(index)=>if let Some(entry)=self.inbox.get(index).cloned(){self.activate(entry,now);},
            Button::Reply=>if let Some(active)=&mut self.active {
                if active.item.can_reply&&active.operation.is_none(){active.editor=Some(keyboard::Keyboard::new(1024,false));active.buttons=false;active.status.clear();self.generation+=1;}
            },
            Button::Answer=>if self.active.as_ref().is_some_and(|v|v.item.can_answer){self.action("answer",None);},
            Button::Decline=>if self.active.as_ref().is_some_and(|v|v.item.can_decline){self.action("decline",None);},
            Button::Send=>{
                let text=self.active.as_ref().filter(|v|v.item.can_reply&&!v.uncertain).and_then(|v|v.editor.as_ref()).map(|v|v.text.trim().to_owned());
                if let Some(text)=text.filter(|v|!v.is_empty()){self.action("reply",Some(text));}
            },
            Button::Cancel|Button::Dismiss=>{
                if let Some(active)=&self.active {
                    // Closing the editor resumes the game; an unconfirmed send
                    // keeps its draft and operation privately, without resending.
                    if active.operation.is_some()&&active.editor.is_some(){
                        if self.parked.len()<4{self.parked.push(self.active.take().unwrap());self.touch=None;self.generation+=1;}
                        return;
                    }
                    if active.item.kind==Kind::Call {self.suppressed_calls.insert(active.item.id.clone());}
                }
                if self.active.as_ref().is_some_and(|v|v.item.kind==Kind::Sms){self.action("dismiss",None);}
                self.active=None;self.touch=None;self.generation+=1;
            },
        }
    }
    fn buttons(&self)->Vec<(Button,&'static str)> {
        let Some(active)=&self.active else{return vec![];};
        if active.editor.is_some(){return vec![(Button::Send,"Send"),(Button::Cancel,if active.operation.is_some(){"Close"}else{"Cancel"})];}
        if active.item.kind==Kind::Sms {
            if active.item.can_reply {vec![(Button::Reply,"Reply"),(Button::Dismiss,"Dismiss")]}
            else {vec![(Button::Dismiss,"Dismiss")]}
        } else {
            let mut buttons=Vec::new();
            if active.item.can_answer{buttons.push((Button::Answer,"Answer"));}
            if active.item.can_decline{buttons.push((Button::Decline,if matches!(active.item.state.as_str(),"incoming"|"waiting"){"Decline"}else{"End call"}));}
            buttons.push((Button::Dismiss,"Hide"));buttons
        }
    }
    // A visible overlay consumes the complete input sequence, even if a finger
    // starts outside its buttons or is released after the overlay disappears.
    #[cfg_attr(not(feature="touch-dashboard"),allow(dead_code))]
    pub fn touch(&mut self,phase:u8,x:i32,y:i32,width:i32,height:i32,now:Instant)->bool {
        if self.show_app(){
            let handled=self.apps.touch(phase,x,y,width,height);
            if handled {self.generation+=1;}
            return handled;
        }
        if !self.visible()&&self.touch.is_none(){return false;}
        #[cfg(feature="touch-dashboard")]
        if !self.modal()&&self.touch.is_none()&&(phase!=0||!self.bounds(width,height).is_some_and(|r|inside(r,x,y))){return false;}
        if phase==0 {let hit=self.hits.iter().rev().find(|(r,_)|inside(*r,x,y)).map(|(_,b)|*b);self.touch=Some((x,y,hit));}
        else if phase==1 {if let Some((sx,sy,_))=self.touch {if (sx-x).abs()>18||(sy-y).abs()>18 {self.touch=Some((sx,sy,None));}}}
        else if phase==2 {
            if let Some((sx,sy,button))=self.touch.take() {
                if (sx-x).abs()<=18&&(sy-y).abs()<=18 {
                    if let Some(button)=button {if self.hits.iter().any(|(rect,b)|*b==button&&inside(*rect,x,y)){self.button(button,now);}}
                    else if let Some(active)=&mut self.active {
                        if active.operation.is_none(){if let Some(editor)=&mut active.editor {
                            if let Some(outcome)=editor.touch(x,y,width,height){active.buttons=matches!(outcome,keyboard::Outcome::Done);self.generation+=1;}
                        }}
                    }
                }
            }
        } else {self.touch=None;}
        true
    }
    pub fn key(&mut self,key:u16,now:Instant)->bool {
        if !self.visible(){return false;}
        self.generation+=1;
        if self.show_app(){return self.apps.key(key);}
        if self.active.is_none()&&self.phone_open {
            if matches!(key,1|0x131|28|0x130){self.phone_open=false;}
            return true;
        }
        if self.active.is_none()&&self.inbox_open {
            match key {1|0x131=>self.inbox_open=false,103=>self.inbox_selected=self.inbox_selected.saturating_sub(1),108=>self.inbox_selected=(self.inbox_selected+1).min(self.inbox.len().saturating_sub(1)),28|0x130=>self.button(Button::Inbox(self.inbox_selected),now),_=>{}}
            return true;
        }
        let Some(active)=&mut self.active else{return true;};
        if active.editor.is_some()&&!active.buttons {
            if active.operation.is_some(){return true;}
            if key==15 {active.buttons=true;active.focus=0;return true;}
            let editor=active.editor.as_mut().unwrap();
            if let Some(ch)=physical_character(key) {if editor.text.len()<1024{editor.text.push(ch);}return true;}
            match editor.key(key) {keyboard::Outcome::Done=>{active.buttons=true;active.focus=0;},keyboard::Outcome::Cancel=>self.button(Button::Cancel,now),keyboard::Outcome::Editing=>{}}
            return true;
        }
        let buttons=self.buttons();
        if buttons.is_empty(){return true;}
        let active=self.active.as_mut().unwrap();
        match key {
            105|103=>active.focus=(active.focus+buttons.len()-1)%buttons.len(),
            106|108=>active.focus=(active.focus+1)%buttons.len(),
            15 if active.editor.is_some()=>active.buttons=false,
            1|0x131=>self.button(Button::Cancel,now),
            28|0x130=>{let button=buttons[active.focus.min(buttons.len()-1)].0;self.button(button,now);},
            _=>{},
        }
        true
    }
    pub fn bounds(&self,width:i32,height:i32)->Option<Rect> {
        if self.show_app(){return self.apps.bounds(width,height);}
        if self.editing(){let y=(height-380).max(40);Some(Rect{x:0,y,w:width,h:height-y})}
        else if let Some(active)=&self.active{
            let w=(width-32).min(540);let h=146.min(height-24);
            // Match the existing J36 system notification's top-entry smoothstep.
            // Its separate app-runner transport requires nonnegative copy bounds.
            #[cfg(feature="touch-dashboard")]
            let y={let now=Instant::now();let enter=(now.saturating_duration_since(active.started).as_secs_f32()/0.45).clamp(0.,1.);
                let exit=if active.item.kind==Kind::Sms&&active.operation.is_none()&&active.presented{(active.until.saturating_duration_since(now).as_secs_f32()/0.35).clamp(0.,1.)}else{1.};
                let t=enter.min(exit);-h+((h+12) as f32*t*t*(3.-2.*t)).round() as i32};
            #[cfg(not(feature="touch-dashboard"))]
            let y={let _=active.started;12};
            Some(Rect{x:(width-w)/2,y,w,h})
        }else if self.inbox_open||self.phone_open{Some(Rect{x:0,y:40,w:width,h:height-40})}else{None}
    }
    pub fn draw(&mut self,screen:&mut Screen) {
        if self.show_app(){self.apps.draw(screen,self.controller);return;}
        self.hits.clear();let(w,h)=(screen.width as i32,screen.height as i32);
        if let Some(active)=self.active.as_mut().filter(|v|!v.presented){active.presented=true;active.until=Instant::now()+Duration::from_secs(12);}
        let Some(rect)=self.bounds(w,h)else{return;};
        if self.active.is_some()&&!self.editing() {
            screen.rounded_gradient(rect.x,rect.y,rect.w,rect.h,13,0x355d86,0x182c48);
            screen.rounded(rect.x+9,rect.y+10,4,rect.h-20,2,0x79e9c4);
        }else{screen.rect(rect.x,rect.y,rect.w,rect.h,screen.surface(0x18283c));}
        if self.phone_open&&self.active.is_none() {
            screen.text_case(24,54,"Phone",3,0xd9f4ff);
            self.draw_button(screen,Rect{x:w-110,y:48,w:90,h:34},Button::Back,"Back",false);
            wrap(screen,24,110,"No cellular modem is available on this device. Calling and SIM contacts require a supported service.",w-48,2,0xb6c8d8,5);
            return;
        }
        if self.inbox_open&&self.active.is_none() {
            screen.text_case(24,54,"Alice",3,0xd9f4ff);
            let back=Rect{x:w-110,y:48,w:90,h:34};self.draw_button(screen,back,Button::Back,"Back",false);
            if !self.inbox_status.is_empty(){wrap(screen,24,104,&self.inbox_status,w-48,2,0xb6c8d8,3);}
            let start=self.inbox_selected.saturating_sub(((h-160)/66).max(1) as usize-1);
            let entries:Vec<_>=self.inbox.iter().enumerate().skip(start).take(((h-120)/66).max(1) as usize).map(|(i,v)|(i,if v.display_name.is_empty(){v.number.clone()}else{v.display_name.clone()},v.text.clone())).collect();
            for (row,(index,number,text)) in entries.into_iter().enumerate() {
                let y=108+row as i32*66;let r=Rect{x:24,y,w:w-48,h:58};
                screen.rounded(r.x,r.y,r.w,r.h,9,if index==self.inbox_selected{0x315879}else{0x243346});
                screen.text_case(36,y+8,fit_text(&number,2,w-76),2,0xffffff);
                screen.text_case(36,y+32,fit_text(&text.replace(['\n','\r']," "),1,w-76),1,0xbcd0df);
                self.hits.push((r,Button::Inbox(index)));
            }
            return;
        }
        let Some(active)=&self.active else{return;};
        let title=if active.item.kind==Kind::Call{match active.item.state.as_str(){"incoming"=>"Incoming call","waiting"=>"Call waiting","active"=>"Call in progress","held"=>"Call on hold",_=>"Call"}}else{"Alice / Message"};
        let editor=active.editor.is_some();let compact=editor&&h<400;
        let x=rect.x+if editor{16}else{24};let y=rect.y+if compact{6}else{12};
        let sender=if active.item.display_name.is_empty(){&active.item.number}else{&active.item.display_name};
        if editor{let title=format!("Reply to {sender}");screen.text_case(x,y,fit_text(&title,if compact{1}else{2},rect.w-32),if compact{1}else{2},0x8de4ef);}
        else {
            screen.text_case(x,y,title,2,0x8de4ef);
            screen.text_case(x,y+23,fit_text(sender,2,rect.w-32),2,0xffffff);
            wrap(screen,x,y+46,&active.item.text,rect.w-32,1,0xccd9e5,2);
        }
        let button_y=if editor{rect.y+if compact{44}else{80}}else{rect.y+rect.h-46};
        let status=active.status.clone();let focus=active.focus;let buttons_focused=active.buttons;
        if let Some(keyboard)=&active.editor {
            let scale=if compact{1}else{2};let field=rect.y+if compact{20}else{36};
            screen.rounded(16,field,w-32,if compact{22}else{35},7,0x314256);
            let count=((w-56)/(6*scale)).max(1) as usize;
            let tail:String=keyboard.text.chars().skip(keyboard.text.chars().count().saturating_sub(count)).collect();
            screen.text_case(26,field+if compact{7}else{11},&tail,scale,0xffffff);
            keyboard.draw_panel(screen,1);
        }
        let buttons=self.buttons();let bw=((rect.w-44)/buttons.len().max(1) as i32).min(180);
        for(index,(button,label))in buttons.into_iter().enumerate(){
            let r=Rect{x:x+index as i32*(bw+8),y:button_y,w:bw,h:if compact{26}else{34}};
            self.draw_button(screen,r,button,label,buttons_focused&&index==focus);
        }
        if !status.is_empty()&&!compact{screen.text_case(x,if editor{button_y+42}else{y+80},fit_text(&status,1,rect.w-32),1,0xffd59a);}
        if editor {
            screen.rect(0,h-30,w,30,screen.surface(0x18283c));
            let hint=if compact&&!status.is_empty(){fit_text(&status,1,w-32)}else if self.controller{"A TYPE   START: SEND/CANCEL BUTTONS   TAB: BUTTONS / KEYS"}else{"Tap keys to type. Tap Send to reply."};
            screen.text_case(16,h-18,fit_text(hint,1,w-32),1,0xb7c7dc);
        }
    }
    fn draw_button(&mut self,screen:&mut Screen,rect:Rect,button:Button,label:&str,focused:bool) {
        let enabled=button!=Button::Send||self.active.as_ref().is_some_and(|v|v.operation.is_none()&&!v.uncertain&&v.editor.as_ref().is_some_and(|e|!e.text.trim().is_empty()));
        screen.rounded(rect.x,rect.y,rect.w,rect.h,7,if !enabled{0x2b3340}else if focused{0x237eba}else{0x3d4a5f});
        let scale=if text_width(label,2)<=rect.w-12{2}else{1};let label=fit_text(label,scale,rect.w-8);
        screen.text_case(rect.x+(rect.w-text_width(label,scale))/2,rect.y+(rect.h-7*scale)/2,label,scale,if enabled{0xffffff}else{0x7d8a9b});self.hits.push((rect,button));
    }
}
fn update_operation(active:&mut Active,op:&Operation,now:Instant) {
    active.status=match op.state.as_str(){"queued"=>"Queued...".into(),"running"=>"Sending...".into(),"succeeded"=>"Done".into(),"failed"=>format!("Failed. {}",op.message),_=>"Delivery unknown. Draft kept; check Alice before retrying.".into()};
    if op.state=="succeeded" {active.editor=None;active.operation=None;active.uncertain=false;active.until=now+Duration::from_secs(2);}
    else if op.state=="failed" {active.operation=None;active.uncertain=false;}
    else if op.state=="unknown" {active.uncertain=true;}
}
fn inside(r:Rect,x:i32,y:i32)->bool{x>=r.x&&x<r.x+r.w&&y>=r.y&&y<r.y+r.h}
fn wrap(s:&mut Screen,x:i32,y:i32,text:&str,width:i32,scale:i32,color:u32,lines:usize) {
    let clean=text.replace(['\r','\n']," ");
    let mut rest=clean.as_str();
    let mut top=y;
    for _ in 0..lines {
        let line=fit_text(rest,scale,width);
        if line.is_empty() {break;}
        s.text_case(x,top,line,scale,color);
        top+=9*line.chars().map(|c|super::glyph_scale(c,scale)).max().unwrap_or(scale);
        rest=rest[line.len()..].trim_start();
    }
}
fn physical_character(key:u16)->Option<char> {
    const ROWS:&[(u16,&str)]=&[(2,"1234567890-="),(16,"qwertyuiop[]"),(30,"asdfghjkl;'"),(44,"zxcvbnm,./")];
    for &(start,text)in ROWS{if let Some(index)=key.checked_sub(start){if let Some(ch)=text.chars().nth(index as usize){return Some(ch);}}}
    (key==57).then_some(' ')
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sms(id:&str)->Item {Item{id:id.into(),kind:Kind::Sms,number:"123".into(),display_name:String::new(),text:"hello".into(),state:"received".into(),can_reply:true,can_answer:false,can_decline:false}}
    fn state(items:Vec<Item>)->Snapshot {Snapshot{epoch:"one".into(),revision:1,mode:Mode::Alert,available:true,unread:1,items,operations:Vec::new()}}
    #[test]fn lock_card_is_read_only_redacted_and_wakes_once() {
        let now=Instant::now();
        let mut o=Overlay::new(Mode::Alert);
        o.activate(sms("a"),now);
        assert!(o.take_arrival());
        assert!(!o.take_arrival());
        assert_eq!(o.lock_card(false,None),Some(("Messages","123","hello")));
        assert_eq!(o.lock_card(true,None),Some(("Messages","New message","Unlock to view")));
        assert!(!o.active.as_ref().unwrap().presented);
        o.toggle_mode();
        assert_eq!(o.lock_card(false,Some("Ready")),Some(("Diamond","Software update","Ready")));
    }
    #[test]fn repeated_snapshots_do_not_repeat_and_none_does_not_replay() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("1")]),now);
        o.button(Button::Dismiss,now);o.apply(state(vec![sms("1")]),now);assert!(!o.visible());
        o.toggle_mode();let mut muted=state(vec![sms("2")]);muted.mode=Mode::None;o.apply(muted,now);assert!(!o.visible());
        o.toggle_mode();o.apply(state(vec![sms("2")]),now);assert!(!o.visible());
    }
    #[test]fn call_actions_follow_live_state_and_stale_calls_disappear() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);let mut call=sms("call");call.kind=Kind::Call;call.state="incoming".into();call.can_answer=true;call.can_decline=true;
        o.apply(state(vec![call.clone()]),now);assert!(o.buttons().iter().any(|v|v.0==Button::Answer));
        call.state="active".into();call.can_answer=false;o.apply(state(vec![call]),now);assert!(!o.buttons().iter().any(|v|v.0==Button::Answer));
        o.tick(now+CALL_STALE);assert!(!o.visible());
    }
    #[test]fn waiting_call_offers_decline_without_an_unsupported_answer() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);let mut call=sms("waiting");
        call.kind=Kind::Call;call.state="waiting".into();call.can_answer=false;call.can_decline=true;
        o.apply(state(vec![call]),now);
        assert_eq!(o.buttons(),vec![(Button::Decline,"Decline"),(Button::Dismiss,"Hide")]);
        o.button(Button::Answer,now);assert!(o.outbox.is_empty());
        o.button(Button::Decline,now);assert_eq!(o.outbox.front().unwrap().args["action"],"decline");
    }
    #[test]fn reply_requires_send_and_unknown_keeps_draft_without_retry() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("1")]),now);o.button(Button::Reply,now);
        o.key(30,now);assert_eq!(o.active.as_ref().unwrap().editor.as_ref().unwrap().text,"a");
        o.key(0x13b,now);assert!(o.outbox.is_empty()); // keyboard Done only focuses Send
        o.key(28,now);assert_eq!(o.outbox.len(),1);let command=o.outbox.front().unwrap();assert_eq!(command.args["text"],"a");
        let id=command.operation.clone().unwrap();o.reply(Reply::ActionUnknown(id));o.key(28,now);o.button(Button::Cancel,now);
        assert_eq!(o.outbox.len(),1);assert!(!o.visible());assert_eq!(o.parked[0].editor.as_ref().unwrap().text,"a");
    }
    #[test]fn completed_reply_clears_draft_only_after_service_success() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("1")]),now);o.button(Button::Reply,now);o.key(30,now);o.button(Button::Send,now);
        let id=o.active.as_ref().unwrap().operation.clone().unwrap();let mut s=state(vec![sms("1")]);s.operations.push(Operation{id,state:"succeeded".into(),message:String::new()});o.apply(s,now);
        assert!(o.active.as_ref().unwrap().editor.is_none());
    }
    #[test]fn notification_touch_routing_and_drag_never_activates() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("1")]),now);
        o.active.as_mut().unwrap().started=now-Duration::from_secs(1);
        let bounds=o.bounds(640,480).unwrap();
        let hit=Rect{x:bounds.x+25,y:bounds.y+30,w:100,h:40};o.hits.push((hit,Button::Reply));
        let outside=o.touch(0,0,400,640,480,now);
        assert_eq!(outside,!cfg!(feature="touch-dashboard"));
        assert_eq!(o.touch(2,0,400,640,480,now),outside);assert!(!o.editing());
        let (x,y)=(hit.x+10,hit.y+10);
        assert!(o.touch(0,x,y,640,480,now));o.touch(1,x+120,y+120,640,480,now);o.touch(2,x,y,640,480,now);assert!(!o.editing());
    }
    #[test]fn malformed_or_oversized_snapshot_rejected() {
        let value=json!({"version":1,"epoch":"e","revision":1,"mode":"alert","available":true,"unread":0,"items":[],"operations":[]});
        assert!(snapshot(value.clone()).is_ok());let mut bad=value.clone();bad["version"]=json!(2);assert!(snapshot(bad).is_err());
        let mut bad=value;bad["items"]=json!([{}, {}, {}, {}, {}, {}, {}, {}, {}]);assert!(snapshot(bad).is_err());
    }
    #[test]fn alice_is_available_as_a_view_without_claiming_a_modem() {
        let mut o=Overlay::new(Mode::Alert);o.open_inbox();o.reply(Reply::InboxFailed);assert!(o.visible());assert!(o.inbox_status.contains("unavailable"));assert_eq!(o.outbox.len(),1);
    }
    #[test]fn incoming_call_interrupts_and_restores_sms_draft() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("message")]),now);o.button(Button::Reply,now);o.key(30,now);
        let mut call=sms("call");call.kind=Kind::Call;call.state="incoming".into();call.can_answer=true;call.can_decline=true;
        o.apply(state(vec![sms("message"),call]),now);assert_eq!(o.active.as_ref().unwrap().item.kind,Kind::Call);
        o.apply(state(vec![sms("message")]),now);assert!(o.editing());assert_eq!(o.active.as_ref().unwrap().editor.as_ref().unwrap().text,"a");
    }
    #[test]fn hidden_unmanaged_owner_does_not_consume_sms_display_time() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("1")]),now);o.tick(now+Duration::from_secs(60));assert!(o.visible());
    }
    #[test]fn private_operation_lookup_completes_a_closed_pending_draft() {
        let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("1")]),now);o.button(Button::Reply,now);o.key(30,now);o.button(Button::Send,now);
        let id=o.active.as_ref().unwrap().operation.clone().unwrap();o.button(Button::Cancel,now);assert!(!o.visible());assert_eq!(o.parked.len(),1);
        o.reply(Reply::Operation(Operation{id,state:"succeeded".into(),message:String::new()}));
        assert!(o.parked[0].editor.is_none());assert!(!o.visible());
    }
    #[test]fn inline_reply_actions_and_keyboard_are_separate_at_target_sizes() {
        for(width,height)in [(640usize,480usize),(1024,600),(480,320)] {
            let mut screen=Screen{file:std::fs::OpenOptions::new().read(true).write(true).open("/dev/null").unwrap(),
                mapped:None,width,height,stride:width*4,pixels:vec![0;width*height*4],gpu:None,retiring:None,
                #[cfg(feature="touch-dashboard")] gpu_scanout_unconfirmed:false,
                gpu_failed:false,framebuffer_retry:Instant::now(),dashboard_ready:true,splash_valid:false,presented:false,light:false};
            let now=Instant::now();let mut o=Overlay::new(Mode::Alert);o.apply(state(vec![sms("1")]),now);o.button(Button::Reply,now);o.draw(&mut screen);
            let keyboard_top=height as i32-((height as i32-155)/4).clamp(26,48)*4-38;
            assert_eq!(o.hits.len(),2);
            for(rect,_)in &o.hits {
                assert!(rect.x>=0&&rect.x+rect.w<=width as i32);
                assert!(rect.y>=40&&rect.y+rect.h<=keyboard_top-8,"reply actions must not overlap the keyboard at {width}x{height}");
            }
            let key_x=(width as i32-(width as i32-32)/20*20)/2+4;
            assert!(o.touch(0,key_x,keyboard_top+4,width as i32,height as i32,now));
            assert!(o.touch(2,key_x,keyboard_top+4,width as i32,height as i32,now));
            assert_eq!(o.active.as_ref().unwrap().editor.as_ref().unwrap().text,"q");assert!(o.outbox.is_empty());
            let send=o.hits.iter().find(|(_,button)|*button==Button::Send).unwrap().0;
            assert!(o.touch(0,send.x+send.w/2,send.y+send.h/2,width as i32,height as i32,now));
            assert!(o.touch(2,send.x+send.w/2,send.y+send.h/2,width as i32,height as i32,now));
            assert_eq!(o.outbox.len(),1);assert_eq!(o.outbox.front().unwrap().args["text"],"q");
        }
    }
    #[test]fn production_json_exchange_uses_bounded_lines_and_service_envelope() {
        for reply in [b"{\"ok\":true,\"result\":{\"version\":1}}\n".as_slice(),b"{\"ok\":false,\"error\":\"unavailable\"}\n",b"{\"ok\":true,\"result\":{}}"] {
            let(client,mut service)=UnixStream::pair().unwrap();let reply=reply.to_vec();let expected=reply.starts_with(b"{\"ok\":true")&&reply.ends_with(b"\n");
            let server=thread::spawn(move||{
                let mut bytes=Vec::new();let mut byte=[0];
                while service.read(&mut byte).unwrap()==1{bytes.push(byte[0]);if byte[0]==b'\n'{break;}}
                let request:Value=serde_json::from_slice(&bytes).unwrap();assert_eq!(request["method"],"notifications.snapshot");assert_eq!(request["args"],json!({}));
                service.write_all(&reply).unwrap();
            });
            assert_eq!(exchange(client,"notifications.snapshot",json!({})).is_ok(),expected);server.join().unwrap();
        }
    }
    #[test]
    #[ignore = "Requires a host allowing AF_UNIX listeners; run explicitly with --ignored"]
    fn actual_unix_transport_collects_off_the_render_thread() {
        use std::os::unix::net::UnixListener;
        let path=std::env::temp_dir().join(format!("diamond-notify-{}-{}.sock",std::process::id(),SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()));
        let listener=UnixListener::bind(&path).unwrap();
        let server=thread::spawn(move||{
            let(mut stream,_)=listener.accept().unwrap();stream.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
            let mut bytes=Vec::new();let mut byte=[0];
            while stream.read(&mut byte).unwrap()==1 {bytes.push(byte[0]);if byte[0]==b'\n'{break;}}
            let command:Value=serde_json::from_slice(&bytes).unwrap();assert_eq!(command["method"],"notifications.snapshot");
            let reply=json!({"ok":true,"result":{"version":1,"epoch":"fixture","revision":4,"mode":"alert","available":true,"unread":1,
                "items":[{"id":"safe-id","kind":"sms","number":"123","text":"fixture","state":"received","can_reply":true,"can_answer":false,"can_decline":false}],"operations":[]}});
            let mut bytes=serde_json::to_vec(&reply).unwrap();bytes.push(b'\n');stream.write_all(&bytes).unwrap();
        });
        let client=Client::at(path.to_str().unwrap().into());let mut overlay=Overlay::new(Mode::Alert);
        let deadline=Instant::now()+Duration::from_secs(2);
        while !overlay.visible()&&Instant::now()<deadline {client.poll(&mut overlay,Instant::now());thread::sleep(Duration::from_millis(5));}
        assert!(overlay.visible());drop(client);server.join().unwrap();std::fs::remove_file(path).unwrap();
    }
}
