// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Touch keyboard and virtual controller. All output uses the private app bridge.
use super::input::{ContactPoint,Touch};
use std::collections::BTreeMap;
use std::time::{Duration,Instant};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect { pub x: i32, pub y: i32, pub w: i32, pub h: i32 }
impl Rect {
    pub fn contains(self, x: i32, y: i32) -> bool { x >= self.x && y >= self.y && x < self.x+self.w && y < self.y+self.h }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Key { row:usize, column:usize }
pub struct KeyCap { pub rect: Rect, pub key: Key }

pub struct Keyboard { pub visible: bool, editor: super::super::keyboard::Keyboard }
impl Keyboard {
    pub fn new() -> Self { Self { visible: false, editor:super::super::keyboard::Keyboard::new(256,false) } }
    pub fn keys(&self,width:i32,height:i32)->Vec<KeyCap> {
        self.editor.key_rects(width,height).into_iter().map(|(row,column,x,y,w,h)|
            KeyCap{rect:Rect{x,y,w,h},key:Key{row,column}}).collect()
    }
    pub fn draw(&self,screen:&mut super::Screen,pressed:Option<(i32,i32)>) {
        self.editor.draw_inline_touch(screen,pressed);
    }
    pub fn apply(&mut self,key:Key)->Option<String> {
        use super::super::keyboard::Outcome;
        let (outcome,input)=self.editor.inline_select(key.row,key.column);
        if matches!(outcome,Outcome::Done|Outcome::Cancel) {
            // The generic X11 overlay retains its Enter action for app forms.
            // J36 browser-specific handling remains unchanged.
            self.visible=false;
            self.editor=super::super::keyboard::Keyboard::new(256,false);
            return matches!(outcome,Outcome::Done).then(||"S 65293\n".into());
        }
        match input.as_deref() {
            Some("D\n")=>Some("S 65288\n".into()),
            Some(line)=>line.strip_prefix('T').and_then(|v|v.strip_suffix('\n'))
                .filter(|v|v.len()==1&&v.is_ascii()).map(|v|format!("T {:02x}\n",v.as_bytes()[0])),
            None=>None,
        }
    }
}

#[derive(Clone,Copy,PartialEq,Eq)]
enum PointerMode { Pending, Scroll, Drag }
struct Press { start:(i32,i32),last:(i32,i32),at:Instant,mode:PointerMode }
/// Desktop applications receive real X input: tap clicks, swipe scrolls,
/// and holding still before moving drags. A canceled touch never clicks.
pub struct Pointer { press:Option<Press> }
impl Pointer {
    pub fn new()->Self {Self{press:None}}
    pub fn active(&self)->bool {self.press.is_some()}
    pub fn tick(&mut self,now:Instant)->Vec<String> {
        if let Some(press)=&mut self.press {
            if press.mode==PointerMode::Pending&&now.duration_since(press.at)>=Duration::from_millis(500) {
                press.mode=PointerMode::Drag;
                return vec![format!("M {} {}\n",press.last.0,press.last.1),"B 1 1\n".into()];
            }
        }
        Vec::new()
    }
    pub fn touch(&mut self,event:Touch,now:Instant)->Vec<String> {
        let mut output=Vec::new();
        match event {
            Touch::Down(x,y)=>{output=self.touch(Touch::Cancel,now);output.push(format!("M {x} {y}\n"));self.press=Some(Press{start:(x,y),last:(x,y),at:now,mode:PointerMode::Pending});},
            Touch::Move(x,y)=>{
                if let Some(press)=&mut self.press {
                    let (dx,dy)=(x-press.start.0,y-press.start.1);
                    if press.mode==PointerMode::Pending&&dx.abs().max(dy.abs())>=12 {press.mode=PointerMode::Scroll;}
                    match press.mode {
                        PointerMode::Drag=>{output.push(format!("M {x} {y}\n"));press.last=(x,y);},
                        PointerMode::Scroll=>{
                            let (dx,dy)=(x-press.last.0,y-press.last.1);
                            let vertical=dy.abs()>=dx.abs();let distance=if vertical{dy}else{dx};
                            let steps=(distance.abs()/28).min(8);
                            let button=if vertical{if distance>0{4}else{5}}else if distance>0{6}else{7};
                            if steps>0 {output.push(format!("M {} {}\n",press.start.0,press.start.1));
                                for _ in 0..steps {output.push(format!("B {button} 1\n"));output.push(format!("B {button} 0\n"));}
                                press.last=(x,y);}
                        },PointerMode::Pending=>{},
                    }
                }
            },
            Touch::Up(x,y)=>{
                if let Some(press)=self.press.take() {
                    if press.mode==PointerMode::Drag {output.push("B 1 0\n".into());}
                    else if press.mode==PointerMode::Pending&&(x-press.start.0).abs().max((y-press.start.1).abs())<12 {
                        output.extend([format!("M {} {}\n",press.start.0,press.start.1),"B 1 1\n".into(),"B 1 0\n".into()]);
                    }
                }
            },
            Touch::Cancel=>{if self.press.take().is_some_and(|press|press.mode==PointerMode::Drag){output.push("B 1 0\n".into());}},
        }
        output
    }
}

#[derive(Clone, Copy)]
enum Control { Button(usize), Axis(usize,i32), Stick(usize), Ignored }
pub struct PadCap { pub rect: Rect, pub label: &'static str, control: Control }

pub(super) struct XboxLayout {
    pub caps: Vec<PadCap>,
    pub sticks: [(i32,i32,i32);2],
    pub dpad: (i32,i32,i32),
}

impl XboxLayout {
    pub fn new(width:i32,height:i32) -> Self {
        // Work in displayed, calibrated landscape coordinates. Keep both
        // edge gestures and the stream's top row clear. The opening between
        // left and right docks is ordinary video/touchable content.
        let u=((height-170)/7).min((width-48)/10).clamp(16,56);
        let margin=28;
        let bottom=height-34;
        let cy=bottom-(7*u+1)/2-8;
        let left=margin+(3*u+1)/2;
        let right=width-left;
        let middle=width/2;
        let mut caps=Vec::with_capacity(17);
        let gap=(u/8).max(3);
        let d=u-gap;
        let mut cap=|cx,cy,w,h,label,control| caps.push(PadCap{
            rect:Rect{x:cx-w/2,y:cy-h/2,w,h},label,control});
        for (n,(dx,dy,label)) in [(0,1,"A"),(1,0,"B"),(-1,0,"X"),(0,-1,"Y")].into_iter().enumerate() {
            cap(right+dx*u,cy+dy*u,d,d,label,Control::Button(n));
        }
        for (dx,dy,label,axis,value) in [(0,-1,"UP",7,-1),(0,1,"DOWN",7,1),(-1,0,"LEFT",6,-1),(1,0,"RIGHT",6,1)] {
            cap(left+dx*u,cy+dy*u,d,d,label,Control::Axis(axis,value));
        }
        let shoulder=cy-2*u-gap;
        cap(left-u/2-gap,shoulder,u,(u*3/4).max(16),"LT",Control::Axis(4,255));
        cap(left+u/2+gap,shoulder,u,(u*3/4).max(16),"LB",Control::Button(4));
        cap(right-u/2-gap,shoulder,u,(u*3/4).max(16),"RB",Control::Button(5));
        cap(right+u/2+gap,shoulder,u,(u*3/4).max(16),"RT",Control::Axis(5,255));
        let system_width=u+u/3;
        let system_y=bottom-u/2;
        cap(middle-system_width-gap,system_y,system_width,u*3/4,"VIEW",Control::Button(6));
        cap(middle,system_y,u,u*3/4,"XBOX",Control::Button(10));
        cap(middle+system_width+gap,system_y,system_width,u*3/4,"MENU",Control::Button(7));
        cap(middle-u/2-gap,bottom-(3*u+1)/2-gap,u,u*3/4,"L3",Control::Button(8));
        cap(middle+u/2+gap,bottom-(3*u+1)/2-gap,u,u*3/4,"R3",Control::Button(9));
        Self { caps, sticks:[(left,bottom-u,u),(right,bottom-u,u)], dpad:(left,cy,u) }
    }
}

pub struct Gamepad { pub visible: bool, pub xbox: bool, owners: BTreeMap<i32,Control>, buttons: [bool;11], axes: [i32;8] }
impl Gamepad {
    pub fn new() -> Self { Self {visible:false,xbox:false,owners:BTreeMap::new(),buttons:[false;11],axes:[0;8]} }
    pub fn caps(width:i32,height:i32) -> Vec<PadCap> {
        let size = (height / 10).clamp(42,60); let y=(height-300).max(168);
        let mut caps=Vec::new();
        let mut add=|x,y,label,control|caps.push(PadCap{rect:Rect{x,y,w:size,h:size},label,control});
        let right=width-125;
        add(right,y+size,"A",Control::Button(0)); add(right+size,y,"B",Control::Button(1));
        add(right-size,y,"X",Control::Button(2)); add(right,y-size,"Y",Control::Button(3));
        add(18,92,"LB",Control::Button(4)); add(width-size-18,92,"RB",Control::Button(5));
        add(90,92,"LT",Control::Axis(4,255)); add(width-size-90,92,"RT",Control::Axis(5,255));
        add(width/2-size-12,height-size-26,"BACK",Control::Button(6));
        add(width/2+12,height-size-26,"START",Control::Button(7));
        add(205,height-size-38,"L3",Control::Button(8));
        add(width-size-205,height-size-38,"R3",Control::Button(9));
        add(width/2-size/2,92,"XBOX",Control::Button(10));
        add(90,y-size,"UP",Control::Axis(7,-1));add(90,y+size,"DOWN",Control::Axis(7,1));
        add(90-size,y,"LEFT",Control::Axis(6,-1));add(90+size,y,"RIGHT",Control::Axis(6,1));
        caps
    }
    pub fn sticks(width:i32,height:i32) -> [(i32,i32,i32);2] {
        let radius=(height/9).clamp(42,68); [(115,height-radius-24,radius),(width-115,height-radius-24,radius)]
    }
    fn layout(&self,width:i32,height:i32) -> (Vec<PadCap>,[(i32,i32,i32);2]) {
        if self.xbox {
            let layout=XboxLayout::new(width,height);
            (layout.caps,layout.sticks)
        } else { (Self::caps(width,height),Self::sticks(width,height)) }
    }
    fn hit(caps:&[PadCap],sticks:[(i32,i32,i32);2],x:i32,y:i32) -> Option<Control> {
        for cap in caps {if cap.rect.contains(x,y){return Some(cap.control);}}
        for (index,(cx,cy,r)) in sticks.into_iter().enumerate() {
            if (x-cx).pow(2)+(y-cy).pow(2)<=r*r {return Some(Control::Stick(index));}
        }
        None
    }
    pub fn cap_pressed(&self,cap:&PadCap)->bool {
        match cap.control {
            Control::Button(index)=>self.buttons[index],
            Control::Axis(index,value)=>self.axes[index].signum()==value.signum(),
            _=>false,
        }
    }
    pub fn stick_offset(&self,index:usize,radius:i32)->(i32,i32) {
        let range=(radius-12).max(0);
        ((self.axes[index*2]*range/32767).clamp(-range,range),
         (self.axes[index*2+1]*range/32767).clamp(-range,range))
    }

    // The shared GIP/HID encoder consumes buttons, triggers and sticks in
    // little-endian order. Guide is not part of the J36 report.
    pub fn usb_report(&self)->[u8;14] {
        let mut buttons=0u16;
        for (i,bit) in [4u32,5,7,6,12,13,3,2,14,15].into_iter().enumerate() {
            if self.buttons[i]{buttons|=1u16<<bit;}
        }
        if self.axes[7]<0{buttons|=1<<8;}if self.axes[7]>0{buttons|=1<<9;}
        if self.axes[6]<0{buttons|=1<<10;}if self.axes[6]>0{buttons|=1<<11;}
        let mut report=[0u8;14];
        report[..2].copy_from_slice(&buttons.to_le_bytes());
        for i in 0..2 {
            let value=(self.axes[4+i].clamp(0,255)*1023/255) as u16;
            report[2+i*2..4+i*2].copy_from_slice(&value.to_le_bytes());
        }
        for i in 0..4 {
            report[6+i*2..8+i*2].copy_from_slice(&(self.axes[i].clamp(-32768,32767) as i16).to_le_bytes());
        }
        report
    }
    pub fn captures(&self,width:i32,height:i32,x:i32,y:i32)->bool {
        if !self.visible{return false;}
        let (caps,sticks)=self.layout(width,height);
        Self::hit(&caps,sticks,x,y).is_some()
    }
    pub fn update(&mut self, points:&[ContactPoint], width:i32,height:i32)->Vec<String> {
        let mut buttons=[false;11];let mut axes=[0;8];
        if !self.visible {self.owners.clear();} else {
            let (caps,sticks)=self.layout(width,height);
            self.owners.retain(|id,_|points.iter().any(|point|point.id==*id));
            for point in points {
                if !self.owners.contains_key(&point.id) {
                    // A finger starting in application content cannot become a
                    // held gamepad control merely by scrolling into its area.
                    self.owners.insert(point.id,Self::hit(&caps,sticks,point.x,point.y).unwrap_or(Control::Ignored));
                }
                match self.owners.get(&point.id).copied() {
                    Some(Control::Button(index)) => {
                        if caps.iter().any(|cap|matches!(cap.control,Control::Button(n) if n==index)&&cap.rect.contains(point.x,point.y)){buttons[index]=true;}
                    },
                    Some(Control::Axis(index,value)) => {
                        if caps.iter().any(|cap|matches!(cap.control,Control::Axis(n,v) if n==index&&v==value)&&cap.rect.contains(point.x,point.y)){axes[index]+=value;}
                    },
                    Some(Control::Stick(index)) => {
                        let (cx,cy,r)=sticks[index];
                        axes[index*2]=((point.x-cx)*32767/r).clamp(-32768,32767);
                        axes[index*2+1]=((point.y-cy)*32767/r).clamp(-32768,32767);
                    },Some(Control::Ignored)|None=>{},
                }
            }
        }
        for value in &mut axes[4..6]{*value=(*value).clamp(0,255);}
        for value in &mut axes[6..]{*value=(*value).clamp(-1,1);}
        let mut commands=Vec::new();
        for n in 0..11 {if buttons[n]!=self.buttons[n]{commands.push(format!("P {n} {}\n",u8::from(buttons[n])));}}
        for n in 0..8 {if axes[n]!=self.axes[n]{commands.push(format!("A {n} {}\n",axes[n]));}}
        self.buttons=buttons;self.axes=axes;commands
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn xbox_skin_retains_distinct_targets_and_keeps_video_and_system_edges_open() {
        let overlap=|a:Rect,b:Rect| a.x<b.x+b.w&&b.x<a.x+a.w&&a.y<b.y+b.h&&b.y<a.y+a.h;
        for (w,h) in [(640,480),(1024,600),(1280,720),(320,320),(600,1024)] {
            let layout=XboxLayout::new(w,h);
            let mut pad=Gamepad::new();pad.xbox=true;pad.visible=true;
            assert_eq!(layout.caps.len(),17);
            assert!(!pad.captures(w,h,w/2,h/2),"video center captured at {w}x{h}");
            assert!(!pad.captures(w,h,w/2,h-10));
            for (i,cap) in layout.caps.iter().enumerate() {
                let r=cap.rect;
                assert!(r.x>=24&&r.y>=132&&r.x+r.w<=w-24&&r.y+r.h<=h-24,"{w}x{h} {}: {r:?}",cap.label);
                assert!(layout.caps.iter().skip(i+1).all(|b|!overlap(r,b.rect)),"{w}x{h} {} overlaps a cap",cap.label);
                for (x,y,radius) in layout.sticks{
                    assert!(!overlap(r,Rect{x:x-radius,y:y-radius,w:radius*2,h:radius*2}),
                            "{w}x{h} {} overlaps a stick",cap.label);
                }
                assert!(pad.captures(w,h,r.x+r.w/2,r.y+r.h/2),"{} was drawn but not interactive",cap.label);
            }
        }
    }
    #[test]
    fn xbox_skin_preserves_gamepad_reports_for_multiple_fingers_and_controller_takeover() {
        let mut pad=Gamepad::new();pad.xbox=true;pad.visible=true;
        let (w,h)=(1024,600);
        let layout=XboxLayout::new(w,h);
        let a=layout.caps.iter().find(|cap|cap.label=="A").unwrap().rect;
        let (x,y,r)=layout.sticks[0];
        let cmds=pad.update(&[
            ContactPoint{id:4,x:x+r/2,y},
            ContactPoint{id:1,x:a.x+a.w/2,y:a.y+a.h/2},
        ],w,h);
        assert_eq!(cmds,["P 0 1\n","A 0 16383\n"]);
        pad.visible=false;
        assert_eq!(pad.update(&[],w,h),["P 0 0\n","A 0 0\n"]);
    }
    #[test]
    fn touch_overlay_uses_the_same_geometry_and_actions_as_j36() {
        let mut keyboard=Keyboard::new();
        for (w,h) in [(1024,600),(640,480),(600,1024)] {
            let native=keyboard.editor.key_rects(w,h);
            let overlay=keyboard.keys(w,h);
            assert_eq!(native.len(),overlay.len());
            for ((r,c,x,y,w,h),cap) in native.into_iter().zip(overlay) {
                assert_eq!(cap.key,Key{row:r,column:c});assert_eq!(cap.rect,Rect{x,y,w,h});
            }
        }
        assert_eq!(keyboard.apply(Key{row:0,column:0}).as_deref(),Some("T 71\n"));
        assert!(keyboard.apply(Key{row:2,column:0}).is_none());
        assert_eq!(keyboard.apply(Key{row:0,column:0}).as_deref(),Some("T 51\n"));
        assert_eq!(keyboard.apply(Key{row:2,column:8}).as_deref(),Some("S 65288\n"));
        keyboard.visible=true;assert_eq!(keyboard.apply(Key{row:3,column:2}).as_deref(),Some("S 65293\n"));
        assert!(!keyboard.visible);
    }
    #[test]
    fn pointer_tap_keeps_contact_hotspot_even_with_release_drift() {
        let mut pointer=Pointer::new();let now=Instant::now();
        assert_eq!(pointer.touch(Touch::Down(100,200),now),vec!["M 100 200\n"]);
        assert_eq!(pointer.touch(Touch::Up(107,208),now),vec!["M 100 200\n","B 1 1\n","B 1 0\n"]);
    }
    #[test]
    fn app_pointer_distinguishes_click_scroll_hold_drag_and_cancel() {
        let mut pointer=Pointer::new();let now=Instant::now();
        assert_eq!(pointer.touch(Touch::Down(50,50),now),vec!["M 50 50\n"]);
        assert_eq!(pointer.touch(Touch::Up(50,50),now),vec!["M 50 50\n","B 1 1\n","B 1 0\n"]);
        pointer.touch(Touch::Down(50,50),now);
        let scroll=pointer.touch(Touch::Move(50,120),now+Duration::from_millis(70));
        assert!(scroll.contains(&"B 4 1\n".into()));
        assert!(!scroll.contains(&"B 1 1\n".into()));
        assert!(pointer.touch(Touch::Up(50,120),now).is_empty());
        pointer.touch(Touch::Down(30,40),now);
        assert_eq!(pointer.tick(now+Duration::from_millis(500)),vec!["M 30 40\n","B 1 1\n"]);
        assert_eq!(pointer.touch(Touch::Move(100,40),now),vec!["M 100 40\n"]);
        assert_eq!(pointer.touch(Touch::Cancel,now),vec!["B 1 0\n"]);
        assert!(pointer.touch(Touch::Up(100,40),now).is_empty());
    }
    #[test]
    fn independent_contacts_drive_stick_and_button_and_all_release() {
        let mut pad=Gamepad::new();pad.visible=true;
        let caps=Gamepad::caps(1024,600);let a=caps.iter().find(|cap|cap.label=="A").unwrap().rect;
        let (x,y,r)=Gamepad::sticks(1024,600)[0];
        let points=[ContactPoint{id:3,x:x+r/2,y},ContactPoint{id:8,x:a.x+5,y:a.y+5}];
        let commands=pad.update(&points,1024,600);
        assert!(commands.iter().any(|line|line.starts_with("A 0 ")));
        assert!(commands.contains(&"P 0 1\n".into()));
        let commands=pad.update(&[],1024,600);
        assert!(commands.contains(&"A 0 0\n".into()));assert!(commands.contains(&"P 0 0\n".into()));
        assert!(pad.update(&[],1024,600).is_empty());
    }
    #[test]
    fn a_held_button_cannot_slide_into_a_different_control_and_hide_releases_it() {
        let mut pad=Gamepad::new();pad.visible=true;
        let caps=Gamepad::caps(1024,600);let a=caps.iter().find(|cap|cap.label=="A").unwrap().rect;
        let b=caps.iter().find(|cap|cap.label=="B").unwrap().rect;
        pad.update(&[ContactPoint{id:1,x:a.x+5,y:a.y+5}],1024,600);
        let moved=pad.update(&[ContactPoint{id:1,x:b.x+5,y:b.y+5}],1024,600);
        assert_eq!(moved,vec!["P 0 0\n"]);
        pad.update(&[],1024,600);pad.update(&[ContactPoint{id:2,x:b.x+5,y:b.y+5}],1024,600);
        pad.visible=false;assert_eq!(pad.update(&[],1024,600),vec!["P 1 0\n"]);
    }
    #[test]
    fn content_swipe_cannot_turn_into_a_gamepad_press() {
        let mut pad=Gamepad::new();pad.visible=true;
        assert!(pad.update(&[ContactPoint{id:7,x:512,y:240}],1024,600).is_empty());
        let caps=Gamepad::caps(1024,600);let a=caps.iter().find(|cap|cap.label=="A").unwrap().rect;
        assert!(pad.update(&[ContactPoint{id:7,x:a.x+4,y:a.y+4}],1024,600).is_empty());
    }
}

#[cfg(test)]
mod usb_reports {
    use super::*;
    #[test]
    fn touch_report_matches_shared_encoder() {
        let mut pad=Gamepad::new();
        assert_eq!(pad.usb_report(),[0;14]);
        pad.buttons[0]=true;pad.buttons[2]=true;pad.axes[7]=-1;
        pad.axes[4]=255;pad.axes[0]=-32768;pad.axes[3]=32767;
        let report=pad.usb_report();
        assert_eq!(u16::from_le_bytes([report[0],report[1]]),(1<<4)|(1<<7)|(1<<8));
        assert_eq!(&report[2..4],&1023u16.to_le_bytes());
        assert_eq!(&report[6..8],&(-32768i16).to_le_bytes());
        assert_eq!(&report[12..14],&32767i16.to_le_bytes());
    }
}
