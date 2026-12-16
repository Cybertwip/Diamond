// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Physical controllers are identified by evdev capabilities. Touchscreens,
// power keys and our own uinput proxies never enable controller-only hints.
use std::{collections::BTreeMap,fs::File,os::{fd::AsRawFd,raw::{c_int,c_ulong}}};
extern "C" {fn ioctl(fd:c_int,request:c_ulong,...)->c_int;}
const BUTTONS:[u16;11]=[0x130,0x131,0x134,0x133,0x136,0x137,0x13a,0x13b,0x13d,0x13e,0x13c];
// Input capabilities in sysfs are hex words, most significant first.
// A 32-bit dashboard can run on a 64-bit kernel. Only rule out a pad
// if neither representation can contain a face button accepted by capable().
pub(super) fn lacks_face_buttons(keys: &str) -> bool {
    if keys.trim().is_empty() { return false; }
    for (index, word) in keys.split_ascii_whitespace().rev().enumerate() {
        let Ok(bits) = u64::from_str_radix(word, 16) else { return false; };
        for width in [32usize, 64] {
            if BUTTONS[..4].iter().any(|&code| {
                let code = code as usize;
                index == code / width && bits & (1 << (code % width)) != 0
            }) { return false; }
        }
    }
    true
}
#[derive(Clone,Copy,Debug,Default,PartialEq,Eq)]
pub struct State {pub buttons:[bool;11],pub axes:[i32;8]}
#[derive(Clone,Copy,Debug,PartialEq,Eq)]
pub struct Report {pub id:u64,pub state:State,pub connected:bool}
fn bit(bytes:&[u8],code:usize)->bool{bytes.get(code/8).is_some_and(|value|value&(1<<(code%8))!=0)}
fn capable(bus:u16,keys:&[u8],axes:&[u8],properties:&[u8])->bool {
    bus!=6&&!bit(properties,1)&&!bit(keys,330)&&
        BUTTONS[..4].iter().any(|&code|bit(keys,code as usize))&&
        ((bit(axes,0)&&bit(axes,1))||(bit(axes,16)&&bit(axes,17))||(0x220..=0x223).any(|code|bit(keys,code)))
}
#[derive(Clone,Copy)]
struct Axis {code:u16,index:usize,minimum:i32,maximum:i32,flat:i32}
impl Axis {
    fn value(self,value:i32)->i32 {
        let span=i64::from(self.maximum)-i64::from(self.minimum);
        if span<=0{return 0;}
        let value=i64::from(value.clamp(self.minimum,self.maximum));
        if self.index>=6{return (value-((i64::from(self.minimum)+i64::from(self.maximum))/2)).signum() as i32;}
        if self.index>=4{return ((value-i64::from(self.minimum))*255/span) as i32;}
        let middle=(i64::from(self.minimum)+i64::from(self.maximum))/2;
        let distance=value-middle;
        if distance.abs()<=i64::from(self.flat).max(span/12){return 0;}
        ((distance*65535/span).clamp(-32768,32767)) as i32
    }
}
pub struct Decoder {axes:Vec<Axis>,state:State,blocked:State,dpad:[bool;4],dropping:bool}
impl Decoder {
    pub fn open(file:&File)->Option<Self> {
        let fd=file.as_raw_fd();let mut id=[0u16;4];let mut keys=[0u8;96];let mut axes=[0u8;16];let mut properties=[0u8;8];
        if unsafe{ioctl(fd,0x80084502 as c_ulong,id.as_mut_ptr())}<0||
           unsafe{ioctl(fd,0x80604521 as c_ulong,keys.as_mut_ptr())}<0||
           unsafe{ioctl(fd,0x80104523 as c_ulong,axes.as_mut_ptr())}<0{return None;}
        let _=unsafe{ioctl(fd,0x80084509 as c_ulong,properties.as_mut_ptr())};
        if !capable(id[0],&keys,&axes,&properties){return None;}
        let separate_right=bit(&axes,3)&&bit(&axes,4);
        let mapping:[u16;8]=if separate_right{[0,1,3,4,2,5,16,17]}else{[0,1,2,5,9,10,16,17]};
        let mut ranges=Vec::new();
        for(index,code)in mapping.into_iter().enumerate(){
            if !bit(&axes,code as usize){continue;}
            let mut values=[0i32;6];
            if unsafe{ioctl(fd,(0x80184540u32+u32::from(code)) as c_ulong,values.as_mut_ptr())}>=0&&values[2]>values[1]{
                ranges.push(Axis{code:code as u16,index,minimum:values[1],maximum:values[2],flat:values[4].max(0)});
            }
        }
        let mut value=Self{axes:ranges,state:State::default(),blocked:State::default(),dpad:[false;4],dropping:false};
        value.resync(file);Some(value)
    }
    fn resync(&mut self,file:&File) {
        let mut held=[0u8;96];let _=unsafe{ioctl(file.as_raw_fd(),0x80604518 as c_ulong,held.as_mut_ptr())};
        for(index,&code)in BUTTONS.iter().enumerate(){self.blocked.buttons[index]=bit(&held,code as usize);}
        for axis in &self.axes {let mut values=[0i32;6];if unsafe{ioctl(file.as_raw_fd(),(0x80184540+u32::from(axis.code)) as c_ulong,values.as_mut_ptr())}>=0{self.blocked.axes[axis.index]=axis.value(values[0]);}}
        self.state=State::default();
        for index in 0..4{self.dpad[index]=bit(&held,0x220+index);}
        if self.dpad.iter().any(|&value|value){self.blocked.axes[6]=i32::from(self.dpad[3])-i32::from(self.dpad[2]);self.blocked.axes[7]=i32::from(self.dpad[1])-i32::from(self.dpad[0]);}
        for index in 4..6{if !self.axes.iter().any(|axis|axis.index==index)&&bit(&held,0x138+index-4){self.blocked.axes[index]=255;}}
    }
    pub fn feed(&mut self,file:&File,kind:u16,code:u16,value:i32)->Option<State> {
        if kind==0&&code==3{self.dropping=true;self.state=State::default();return Some(self.state);}
        if self.dropping{if kind==0&&code==0{self.dropping=false;self.resync(file);}return None;}
        let before=self.state;
        if kind==1&&matches!(value,0|1|2){
            if let Some(index)=BUTTONS.iter().position(|&button|button==code){
                if value==0{self.blocked.buttons[index]=false;}
                self.state.buttons[index]=value!=0&&!self.blocked.buttons[index];
            }else if (0x220..=0x223).contains(&code){
                self.dpad[(code-0x220) as usize]=value!=0;
                for(index,next)in [(6,i32::from(self.dpad[3])-i32::from(self.dpad[2])),(7,i32::from(self.dpad[1])-i32::from(self.dpad[0]))]{if next==0{self.blocked.axes[index]=0;}self.state.axes[index]=if self.blocked.axes[index]!=0{0}else{next};}
            }else if matches!(code,0x138|0x139){let index=if code==0x138{4}else{5};if !self.axes.iter().any(|axis|axis.index==index){if value==0{self.blocked.axes[index]=0;}self.state.axes[index]=if value==0||self.blocked.axes[index]!=0{0}else{255};}}
        }else if kind==3{if let Some(axis)=self.axes.iter().find(|axis|axis.code==code){
            let value=axis.value(value);if value==0{self.blocked.axes[axis.index]=0;}
            self.state.axes[axis.index]=if self.blocked.axes[axis.index]!=0{0}else{value};
        }}
        (before!=self.state).then_some(self.state)
    }
}

#[derive(Default)]
struct Device {state:State,blocked:State}
#[derive(Default)]
pub struct Broker {devices:BTreeMap<u64,Device>,forwarded:State}
fn direction(state:State,axis:usize)->i32 {
    let hat=state.axes[6+axis];if hat!=0{hat.signum()}else if state.axes[axis].abs()>16000{state.axes[axis].signum()}else{0}
}
impl Broker {
    pub fn selecting(&self)->bool {
        self.devices.values().any(|d|d.state.buttons[0]||d.state.buttons[7])
    }
    pub fn report(&mut self,report:Report)->Vec<u16> {
        let previous=self.devices.get(&report.id).map(|device|device.state).unwrap_or_default();
        if !report.connected{self.devices.remove(&report.id);return Vec::new();}
        self.devices.entry(report.id).or_default().state=report.state;
        let mut keys=Vec::new();
        const UI_KEYS:[u16;11]=[0x130,0x131,0x133,0x134,0x136,0x137,0x13a,0x13b,0x13d,0x13e,0x13c];
        for(index,&key)in UI_KEYS.iter().enumerate(){if report.state.buttons[index]&&!previous.buttons[index]{keys.push(key);}}
        for axis in 0..2{let next=direction(report.state,axis);if next!=0&&next!=direction(previous,axis){keys.push(match(axis,next){(0,-1)=>105,(0,_)=>106,(1,-1)=>103,_=>108});}}
        keys
    }
    pub fn commands(&mut self,enabled:bool)->Vec<String> {
        let mut target=State::default();
        for device in self.devices.values_mut(){
            for index in 0..11{
                if !device.state.buttons[index]{device.blocked.buttons[index]=false;}
                if !enabled{device.blocked.buttons[index]=device.state.buttons[index];}
                target.buttons[index]|=enabled&&device.state.buttons[index]&&!device.blocked.buttons[index];
            }
            for index in 0..8{
                if device.state.axes[index]==0{device.blocked.axes[index]=0;}
                if !enabled{device.blocked.axes[index]=device.state.axes[index];}
                let value=if enabled&&device.blocked.axes[index]==0{device.state.axes[index]}else{0};
                if value.abs()>target.axes[index].abs(){target.axes[index]=value;}
            }
        }
        let mut commands=Vec::new();
        for index in 0..11{if target.buttons[index]!=self.forwarded.buttons[index]{commands.push(format!("P {index} {}\n",u8::from(target.buttons[index])));}}
        for index in 0..8{if target.axes[index]!=self.forwarded.axes[index]{commands.push(format!("A {index} {}\n",target.axes[index]));}}
        self.forwarded=target;commands
    }
}

#[cfg(test)]mod tests{
    use super::*;
    fn set(bytes:&mut[u8],code:usize){bytes[code/8]|=1<<(code%8);}
    #[test]fn capability_requires_real_controller_and_excludes_touch_and_proxies(){
        let mut keys=[0u8;96];let mut axes=[0u8;16];let mut props=[0u8;8];
        set(&mut keys,116);assert!(!capable(0,&keys,&axes,&props));set(&mut axes,0);set(&mut axes,1);
        set(&mut keys,0x130);assert!(capable(3,&keys,&axes,&props));assert!(!capable(6,&keys,&axes,&props));
        set(&mut props,1);assert!(!capable(3,&keys,&axes,&props));props[0]=0;set(&mut keys,330);assert!(!capable(3,&keys,&axes,&props));
    }
    #[test]fn menus_use_edges_and_app_controls_release_and_quarantine(){
        let mut broker=Broker::default();let mut state=State::default();state.buttons[0]=true;state.axes[0]=22000;
        assert_eq!(broker.report(Report{id:1,state,connected:true}),vec![0x130,106]);
        assert!(broker.report(Report{id:1,state,connected:true}).is_empty());
        assert_eq!(broker.commands(true),vec!["P 0 1\n","A 0 22000\n"]);
        assert_eq!(broker.commands(false),vec!["P 0 0\n","A 0 0\n"]);assert!(broker.commands(true).is_empty());
        broker.report(Report{id:1,state:State::default(),connected:true});assert!(broker.commands(true).is_empty());
        broker.report(Report{id:1,state,connected:true});assert_eq!(broker.commands(true),vec!["P 0 1\n","A 0 22000\n"]);
        broker.report(Report{id:1,state:State::default(),connected:false});assert_eq!(broker.commands(true),vec!["P 0 0\n","A 0 0\n"]);
    }
    #[test]fn trigger_and_signed_stick_ranges_have_correct_neutral(){
        let mut axis=Axis{code:0,index:0,minimum:0,maximum:255,flat:0};assert_eq!(axis.value(127),0);assert!(axis.value(0)< -32000);assert!(axis.value(255)>32000);
        axis.index=4;assert_eq!(axis.value(0),0);assert_eq!(axis.value(255),255);
    }
}
