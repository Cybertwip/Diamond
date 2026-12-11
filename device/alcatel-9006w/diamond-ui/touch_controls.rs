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
pub enum Key { Text(char), Shift, Page, Symbols, Backspace, Return, Hide }
pub struct KeyCap { pub rect: Rect, pub label: String, pub key: Key }

pub struct Keyboard { pub visible: bool, shifted: bool, page: u8 }
impl Keyboard {
    pub fn new() -> Self { Self { visible: false, shifted: false, page: 0 } }
    pub fn keys(&self, width: i32, height: i32) -> Vec<KeyCap> {
        let row_height = (height / 11).clamp(32, 52);
        let top = height - row_height * 4 - 24;
        let rows = match self.page {
            0 => ["qwertyuiop", "asdfghjkl", "zxcvbnm"],
            1 => ["1234567890", "-/:;()$&@", ".,?!'\"%"],
            _ => ["[]{}#^*+=_", "\\|~<>`$&@", ".,?!'\"%"],
        };
        let mut result = Vec::new();
        for (row, letters) in rows.into_iter().enumerate() {
            let count = if row == 2 { 9 } else { letters.len() };
            let unit = (width - 24) / 10;
            let mut x = (width - count as i32 * unit) / 2;
            if row == 2 {
                result.push(KeyCap { rect: Rect{x,y:top+row as i32*row_height,w:unit-5,h:row_height-6},
                    label: if self.page == 0 { "SHIFT" } else { "#+=" }.into(), key: if self.page == 0 {Key::Shift} else {Key::Symbols} });
                x += unit;
            }
            for mut letter in letters.chars() {
                if self.shifted && self.page == 0 { letter = letter.to_ascii_uppercase(); }
                result.push(KeyCap {rect:Rect{x,y:top+row as i32*row_height,w:unit-5,h:row_height-6},label:letter.to_string(),key:Key::Text(letter)});
                x += unit;
            }
            if row == 2 { result.push(KeyCap {rect:Rect{x,y:top+row as i32*row_height,w:unit-5,h:row_height-6},label:"DEL".into(),key:Key::Backspace}); }
        }
        let widths = [2, 5, 2, 1]; let unit = (width - 24) / 10; let mut x = 12;
        for ((units,key),label) in widths.into_iter().zip([Key::Page,Key::Text(' '),Key::Return,Key::Hide])
            .zip([if self.page == 0 {"123"} else {"ABC"},"SPACE","ENTER","HIDE"]) {
            result.push(KeyCap {rect:Rect{x,y:top+3*row_height,w:unit*units-5,h:row_height-6},label:label.into(),key});
            x += unit * units;
        }
        result
    }
    pub fn apply(&mut self, key: Key) -> Option<String> {
        match key {
            Key::Text(character) => { self.shifted = false; Some(format!("T {:02x}\n", character as u32)) },
            Key::Backspace => Some("S 65288\n".into()), Key::Return => Some("S 65293\n".into()),
            Key::Shift => {self.shifted = !self.shifted; None},
            Key::Page => {self.page = if self.page == 0 {1} else {0}; None},
            Key::Symbols => {self.page = if self.page == 2 {1} else {2}; None},
            Key::Hide => {self.visible = false; None},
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
            Touch::Down(x,y)=>{output=self.touch(Touch::Cancel,now);self.press=Some(Press{start:(x,y),last:(x,y),at:now,mode:PointerMode::Pending});},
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
                        output.extend([format!("M {x} {y}\n"),"B 1 1\n".into(),"B 1 0\n".into()]);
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

pub struct Gamepad { pub visible: bool, owners: BTreeMap<i32,Control>, buttons: [bool;11], axes: [i32;8] }
impl Gamepad {
    pub fn new() -> Self { Self {visible:false,owners:BTreeMap::new(),buttons:[false;11],axes:[0;8]} }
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
    fn hit(width:i32,height:i32,x:i32,y:i32) -> Option<Control> {
        for cap in Self::caps(width,height) {if cap.rect.contains(x,y){return Some(cap.control);}}
        for (index,(cx,cy,r)) in Self::sticks(width,height).into_iter().enumerate() {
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
    pub fn captures(&self,width:i32,height:i32,x:i32,y:i32)->bool {self.visible&&Self::hit(width,height,x,y).is_some()}
    pub fn update(&mut self, points:&[ContactPoint], width:i32,height:i32)->Vec<String> {
        let mut buttons=[false;11];let mut axes=[0;8];
        if !self.visible {self.owners.clear();} else {
            self.owners.retain(|id,_|points.iter().any(|point|point.id==*id));
            for point in points {
                if !self.owners.contains_key(&point.id) {
                    // A finger starting in application content cannot become a
                    // held gamepad control merely by scrolling into its area.
                    self.owners.insert(point.id,Self::hit(width,height,point.x,point.y).unwrap_or(Control::Ignored));
                }
                match self.owners.get(&point.id).copied() {
                    Some(Control::Button(index)) => {
                        if Self::caps(width,height).iter().any(|cap|matches!(cap.control,Control::Button(n) if n==index)&&cap.rect.contains(point.x,point.y)){buttons[index]=true;}
                    },
                    Some(Control::Axis(index,value)) => {
                        if Self::caps(width,height).iter().any(|cap|matches!(cap.control,Control::Axis(n,v) if n==index&&v==value)&&cap.rect.contains(point.x,point.y)){axes[index]+=value;}
                    },
                    Some(Control::Stick(index)) => {
                        let (cx,cy,r)=Self::sticks(width,height)[index];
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
    fn touch_keyboard_covers_printable_ascii_and_stays_within_landscape() {
        let mut keyboard=Keyboard::new();let mut letters=std::collections::BTreeSet::new();
        for page in 0..3 {for shifted in [false,true] {
            keyboard.page=page;keyboard.shifted=shifted;
            for cap in keyboard.keys(1024,600) {
                assert!(cap.rect.x>=0&&cap.rect.y>=78&&cap.rect.x+cap.rect.w<=1024&&cap.rect.y+cap.rect.h<=600);
                if let Key::Text(letter)=cap.key {letters.insert(letter);}
            }
        }}
        assert_eq!(letters,(32u8..=126).map(char::from).collect());
        assert_eq!(keyboard.apply(Key::Text('$')).as_deref(),Some("T 24\n"));
        assert_eq!(keyboard.apply(Key::Backspace).as_deref(),Some("S 65288\n"));
    }
    #[test]
    fn app_pointer_distinguishes_click_scroll_hold_drag_and_cancel() {
        let mut pointer=Pointer::new();let now=Instant::now();
        assert!(pointer.touch(Touch::Down(50,50),now).is_empty());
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
