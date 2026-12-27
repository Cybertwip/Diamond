// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Touch front end for the existing root-only Diamond USB Debug application IPC.
use super::{fit_text, text_width, App, Event, Gamepad, Keyboard, Page, Pointer, Rect, Screen, Touch, APP_TOP};
use super::super::debug_bridge::Launches;
use std::{
    fs::{self, DirBuilder},
    io,
    os::unix::{fs::{DirBuilderExt, FileTypeExt, MetadataExt}, net::UnixDatagram},
    path::{Path, PathBuf},
    time::{Duration, Instant},
};

const ROOT: &str = "/run/diamond-usb-debug";
const SOCKET: &str = "/run/diamond-usb-debug/launch";
const PACKAGES: &str = "/run/diamond-data/system/usb-debug/apps";

fn app_id(id: &str) -> bool {
    diamond_j36::game_install::valid_app_id(id)
}

// The board publishes this marker only after verifying its private store.
// Never interpret a path from Device, an SD card or Downloads as a package ID.
pub(super) fn installed_id(path:&Path)->Option<&str> {
    if path.parent()?!=Path::new(PACKAGES) { return None; }
    path.file_name()?.to_str().filter(|id|app_id(id))
}

fn packages_at(root:&Path)->Vec<super::FileEntry> {
    if !fs::symlink_metadata(root).is_ok_and(|m|m.is_dir()) {return Vec::new();}
    fs::read_dir(root).into_iter().flatten().flatten().take(2048).filter_map(|item|{
        let path=item.path();
        let name=path.file_name()?.to_str().filter(|id|app_id(id))?.to_owned();
        diamond_j36::game_install::installed_entry(&path,&name).ok()?;
        let name=diamond_j36::game_install::installed_title(&path).unwrap_or(name);
        Some(super::FileEntry{name,path,directory:false})
    }).collect()
}

pub(super) fn installed_games()->Vec<super::FileEntry> {
    if !Path::new(ROOT).join("persistent").is_file() {return Vec::new();}
    packages_at(Path::new(PACKAGES))
}

// USB and the local Games page use the same supervisor, log and session.
// The supervisor revalidates the package and pins its executable at launch.
fn launch(app:&mut App,logs:&mut Launches,id:&str,args:&[String],w:usize,h:usize)->io::Result<String> {
    if !app_id(id) || app.session.is_some() || app.pending_system.is_some() || app.busy {
        return Err(io::Error::other("Close the current application or system dialog first"));
    }
    let (token,out)=logs.begin(id)?;
    let session=super::app_bridge::Session::spawn_debug(id,args,w,h-APP_TOP as usize,out.clone())
        .inspect_err(|error|out.failed(error))?;
    // A parked game grid has no external session. Retain its card when the
    // debug runner takes the foreground slot.
    app.save_card();
    app.flow=Default::default();
    app.session=Some(session);app.debug_run=Some(id.into());
    app.app_return=app.page;
    app.page=Page::Application("usb-debug");app.closing_to=None;app.app_path=None;
    app.keyboard=Keyboard::new();app.gamepad=Gamepad::new();app.pointer=Pointer::new();
    app.cancel_gestures();app.animate();
    Ok(token)
}

pub(super) fn launch_installed(app:&mut App,id:&str,w:usize,h:usize)->io::Result<()> {
    if app.preview || app.debug_usb.active() || !Path::new(ROOT).join("persistent").is_file() {
        return Err(io::Error::other("Installed game storage unavailable"));
    }
    diamond_j36::game_install::installed_entry(&Path::new(PACKAGES).join(id),id)?;
    let mut logs=std::mem::take(&mut app.debug_usb.logs);
    let result=launch(app,&mut logs,id,&[],w,h);
    app.debug_usb.logs=logs;
    result.map(|_|())
}

fn command_args(message: &str) -> Option<(&str, Vec<String>, bool)> {
    let (body, encoded, legacy) = if let Some(args)=message.strip_prefix("STARTV ") {
        (args,true,false)
    } else if let Some(id)=message.strip_prefix("START ") {
        (id,false,false)
    } else { (message,false,true) };
    let mut fields=body.split(' ');
    let id=fields.next().filter(|id|app_id(id))?;
    let mut args=Vec::new();
    for word in fields {
        if !encoded || args.len()>=32 || word.len()%2!=0 || !word.bytes().all(|b|b.is_ascii_hexdigit()) {return None;}
        let bytes=(0..word.len()).step_by(2)
            .map(|i|u8::from_str_radix(&word[i..i+2],16).ok()).collect::<Option<Vec<_>>>()?;
        if bytes.contains(&0) {return None;}
        args.push(String::from_utf8(bytes).ok()?);
    }
    Some((id,args,legacy))
}

fn check_peer(peer: &Path) -> bool {
    if peer.parent()!=Some(Path::new(ROOT)) {return false;}
    let Some((pid,serial))=peer.file_name().and_then(|f|f.to_str())
        .and_then(|f|f.strip_prefix("launch.")).and_then(|f|f.split_once('.')) else{return false;};
    if pid.is_empty()||serial.is_empty()||!pid.bytes().chain(serial.bytes()).all(|b|b.is_ascii_digit()) {return false;}
    fs::symlink_metadata(peer).is_ok_and(|m| m.file_type().is_socket()&&m.uid()==0&&m.mode()&0o777==0o600)
}

struct Consent {
    peer: PathBuf, name: String, fingerprint: String, expires: Instant, pressed: Option<bool>,
}
impl Consent {
    fn new(peer: &Path, request: &str, now: Instant) -> Option<Self> {
        let (fingerprint,name)=request.split_once(' ')?;
        if fingerprint.len()!=24 || !fingerprint.bytes().all(|b|b.is_ascii_hexdigit()) ||
            name.is_empty()||name.len()>63||name.chars().any(char::is_control) {return None;}
        let fingerprint=(0..24).step_by(4).map(|i|fingerprint[i..i+4].to_ascii_uppercase())
            .collect::<Vec<_>>().join(" ");
        Some(Self{peer:peer.into(),name:name.into(),fingerprint,expires:now+Duration::from_secs(60),pressed:None})
    }
    fn layout(w:i32,h:i32)->(Rect,Rect,Rect) {
        let width=(w-32).min(544).max(234);
        let panel=Rect{x:(w-width)/2,y:(h-196)/2,w:width,h:196};
        let half=(width-44)/2;
        (panel,Rect{x:panel.x+16,y:panel.y+137,w:half,h:44},
            Rect{x:panel.x+28+half,y:panel.y+137,w:half,h:44})
    }
    fn event(&mut self,event:&Event,w:i32,h:i32)->Option<bool> {
        let (_,allow,deny)=Self::layout(w,h);
        let hit=|x,y|if allow.contains(x,y){Some(true)}else if deny.contains(x,y){Some(false)}else{None};
        match *event {
            Event::Touch(Touch::Down(x,y))=>self.pressed=hit(x,y),
            Event::Touch(Touch::Up(x,y))=>return self.pressed.take().filter(|answer|Some(*answer)==hit(x,y)),
            Event::Touch(Touch::Cancel)=>self.pressed=None,
            Event::Key(1|0x131)=>return Some(false),
            Event::Key(21|0x134)=>return Some(true),
            _=>{},
        }
        None
    }
    fn draw(&self, screen:&mut Screen) {
        let (box_,allow,deny)=Self::layout(screen.width as i32,screen.height as i32);
        screen.rounded_gradient(box_.x,box_.y,box_.w,box_.h,16,0x253e52,0x142431);
        screen.text(box_.x+16,box_.y+14,"PAIR USB COMPUTER",2,0xf1f5fc);
        let name=fit_text(&self.name,2,box_.w-32);
        screen.text_case(box_.x+16,box_.y+44,name,2,0xffdfab);
        screen.text_case(box_.x+16,box_.y+64,fit_text(&self.name[name.len()..],2,box_.w-32),2,0xffdfab);
        screen.text(box_.x+16,box_.y+89,"VERIFY THE COMPUTER KEY",1,0xb4cbe1);
        let scale=if text_width(&self.fingerprint,2)<=box_.w-32{2}else{1};
        screen.text_case(box_.x+16,box_.y+106,&self.fingerprint,scale,0xf1f5fc);
        for (rect,label,color) in [(allow,"TRUST",0x24584c),(deny,"DENY",0x394b5b)] {
            screen.rounded(rect.x,rect.y,rect.w,rect.h,8,color);
            screen.text(rect.x+(rect.w-text_width(label,2))/2,rect.y+15,label,2,0xffffff);
        }
    }
}

#[derive(Default)]
pub struct DebugUsb {
    socket: Option<UnixDatagram>,
    prompt: Option<Consent>,
    pub(super) logs: Launches,
}
impl DebugUsb {
    pub fn open(&mut self) -> io::Result<()> {
        match DirBuilder::new().mode(0o700).create(ROOT) {
            Ok(())=>{},
            Err(error) if error.kind()==io::ErrorKind::AlreadyExists=>{},
            Err(error)=>return Err(error),
        }
        let meta=fs::symlink_metadata(ROOT)?;
        if !meta.is_dir()||meta.uid()!=0||meta.mode()&0o777!=0o700 {
            return Err(io::Error::other("Untrusted USB Debug IPC directory"));
        }
        if let Ok(meta)=fs::symlink_metadata(SOCKET) {
            if !meta.file_type().is_socket()||meta.uid()!=0 {return Err(io::Error::other("Untrusted USB Debug IPC socket"));}
            fs::remove_file(SOCKET)?;
        }
        let socket=UnixDatagram::bind(SOCKET)?;
        socket.set_nonblocking(true)?;
        self.socket=Some(socket);
        Ok(())
    }
    pub fn active(&self)->bool {self.prompt.is_some()}
    fn answer(&mut self,allow:bool) {
        if let (Some(socket),Some(prompt))=(&self.socket,self.prompt.take()) {
            if check_peer(&prompt.peer) {let _=socket.send_to(if allow{&b"allow"[..]}else{&b"deny"[..]},prompt.peer);}
        }
    }
    pub fn event(&mut self,event:&Event,w:i32,h:i32) {
        if let Some(answer)=self.prompt.as_mut().and_then(|p|p.event(event,w,h)) {self.answer(answer);}
    }
    pub fn cancel(&mut self) {self.answer(false);}
    pub fn draw(&self, screen:&mut Screen) {if let Some(prompt)=&self.prompt {prompt.draw(screen);}}
    pub fn poll(&mut self, app:&mut App, now:Instant,w:usize,h:usize)->bool {
        let was_active=self.active();
        let enabled=app.usb.mode=="debug" && !app.usb.token.is_empty() &&
            !Path::new("/run/diamond-shutdown").exists();
        let clear=!enabled||app.screen_lock.captures_input()||
            matches!(app.page,Page::Power|Page::Calibration|Page::RevokeDebug|Page::Defaults)||app.busy||app.pending_system.is_some();
        if self.prompt.as_ref().is_some_and(|p| clear||p.expires<=now||!check_peer(&p.peer)) {self.cancel();}
        let Some(socket)=&self.socket else {return false;};
        let mut packet=[0;1024];
        let mut changed=was_active!=self.active();
        // Bound work per dashboard update, including queued duplicate requests.
        for _ in 0..4 {
            let Ok((n,peer))=socket.recv_from(&mut packet) else {break;};
            let Some(peer)=peer.as_pathname().filter(|p|check_peer(p)) else {continue;};
            let message=std::str::from_utf8(&packet[..n]).unwrap_or("");
            let idle=!clear&&!app.usb.active()&&!app.alerts.modal()&&app.session.is_none();
            let answer=if !enabled {Some(b"USB Debug is off".to_vec())}
            else if let Some(request)=message.strip_prefix("PAIR ") {
                if !idle||self.prompt.is_some() {Some(b"Return to the idle dashboard to pair".to_vec())}
                else if let Some(prompt)=Consent::new(peer,request,now) {
                    self.prompt=Some(prompt);
                    changed=true;
                    None
                } else {Some(b"Invalid pairing request".to_vec())}
            } else if let Some(request)=message.strip_prefix("LOG ") {Some(self.logs.reply(request))}
            else if let Some(request)=message.strip_prefix("RUNSTATUS ") {
                Some(match request.split_once(' ') {
                    Some((id,token)) if app_id(id)&&token.len()==16&&token.bytes().all(|b|b.is_ascii_hexdigit())=>self.logs.status(id,token),
                    _=>b"Invalid launch status request".to_vec(),
                })
            } else if let Some((action,id))=message.split_once(' ').filter(|(a,_)|matches!(*a,"APPSTATUS"|"STOP")) {
                if !app_id(id) {Some(b"Invalid application ID".to_vec())}
                else {
                    let active=app.debug_run.as_deref()==Some(id);
                    if action=="STOP" {
                        if active {
                            if let Some(session)=&mut app.session {session.stop();}
                            app.closing_to=Some(Page::Home);
                            changed=true;
                        }
                        Some(b"OK ".to_vec())
                    } else {
                        let running=active&&app.session.is_some();
                        let pid=app.session.as_ref().filter(|_|active).and_then(|s|s.debug_pid());
                        let code=self.logs.latest(id).and_then(|log|log.exit_code());
                        Some(format!("OK {{\"running\":{running},\"pid\":{},\"exit_code\":{}}}",
                            pid.map_or_else(||"null".into(),|n|n.to_string()),
                            code.map_or_else(||"null".into(),|n|n.to_string())).into_bytes())
                    }
                }
            } else if let Some((id,args,legacy))=command_args(message) {
                if !idle||self.prompt.is_some() {Some(b"Close the current application or system dialog first".to_vec())}
                else {
                    match launch(app,&mut self.logs,id,&args,w,h) {
                        Ok(token)=>{
                            changed=true;
                            Some(if legacy{b"queued".to_vec()}else{format!("OK {token}").into_bytes()})
                        },
                        Err(error)=>Some(error.to_string().into_bytes())
                    }
                }
            } else {Some(b"Invalid application or command".to_vec())};
            if let Some(answer)=answer {let _=socket.send_to(&answer,peer);}
        }
        changed
    }
}
impl Drop for DebugUsb {
    fn drop(&mut self) {if self.socket.is_some(){let _=fs::remove_file(SOCKET);}}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn installed_games_are_launchable_entries_only_in_the_private_store() {
        use std::os::unix::fs::symlink;
        let root=std::env::temp_dir().join(format!("diamond-tablet-games-{}",std::process::id()));
        fs::create_dir(&root).unwrap();
        for dir in ["bundle","empty","invalid name",".mixdbg-pkg-old","linked","missing"] {
            fs::create_dir(root.join(dir)).unwrap();
        }
        fs::create_dir(root.join("bundle/bin")).unwrap();
        fs::write(root.join("bundle/bin/start"),"game").unwrap();
        fs::write(root.join("missing/.mixdbg-entry"),"no-entry").unwrap();
        fs::write(root.join("bundle/.mixdbg-entry"),"bin/start").unwrap();
        fs::create_dir(root.join("bundle/Content")).unwrap();
        fs::write(root.join("bundle/Content/game.settings"),r#"{"gameName":"ReganX"}"#).unwrap();
        fs::write(root.join("single"),"game").unwrap();
        fs::write(root.join(".mixdbg-pkg-old/.mixdbg-entry"),"old").unwrap();
        symlink(root.join("single"),root.join("linked/.mixdbg-entry")).unwrap();
        symlink(root.join("single"),root.join("alias")).unwrap();
        let mut entries=packages_at(&root);
        entries.sort_by_key(|e|e.name.clone());
        assert_eq!(entries.iter().map(|e|e.name.as_str()).collect::<Vec<_>>(),["ReganX","single"]);
        assert_eq!(entries[0].path,root.join("bundle"));
        assert!(entries.iter().all(|e|!e.directory && installed_id(&e.path).is_none()));
        assert_eq!(installed_id(&Path::new(PACKAGES).join("bundle")),Some("bundle"));
        assert_eq!(installed_id(&Path::new(PACKAGES).join("bundle/start")),None);
        assert_eq!(installed_id(Path::new("/storage/Device/bundle")),None);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn launch_arguments_are_literal_bounded_and_package_scoped() {
        assert_eq!(command_args("STARTV test 2428484929 612062 "),Some(("test",vec!["$(HI)".into(),"a b".into(),"".into()],false)));
        for invalid in ["START ../escape","STARTV .app 61","STARTV app ff","STARTV app 00","START app extra","STARTV app xyz"] {
            assert_eq!(command_args(invalid),None);
        }
    }
    #[test]
    fn touch_consent_needs_a_fresh_tap_on_the_same_button() {
        let mut consent=Consent::new(Path::new("/unused"),"0123456789abcdef01234567 Dev Machine",Instant::now()).unwrap();
        let (_,trust,deny)=Consent::layout(640,480);
        let (x,y)=(trust.x+2,trust.y+2);
        assert_eq!(consent.event(&Event::Touch(Touch::Up(x,y)),640,480),None);
        assert_eq!(consent.event(&Event::Touch(Touch::Down(x,y)),640,480),None);
        assert_eq!(consent.event(&Event::Touch(Touch::Up(deny.x+2,y)),640,480),None);
        consent.event(&Event::Touch(Touch::Down(x,y)),640,480);
        assert_eq!(consent.event(&Event::Touch(Touch::Up(x,y)),640,480),Some(true));
        assert!(Consent::new(Path::new("/unused"),"invalid untrusted",Instant::now()).is_none());
    }
}
