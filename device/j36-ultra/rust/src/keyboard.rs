// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::Screen;
use diamond_j36::localization::translate;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Page { Letters, Numbers, Symbols }
#[derive(Clone, Copy)]
enum Action { Character(char), Shift, Delete, Page, Space, Done }
struct Key { label: String, action: Action, units: i32 }
impl Key {
    fn new(label: &str, action: Action, units: i32) -> Self { Self { label: label.into(), action, units } }
    fn character(c: char) -> Self { Self::new(&c.to_string(), Action::Character(c), 2) }
}
pub const HELD_SELECT: u16 = 0x8000;
pub const HELD_SHIFT: u16 = 0x8001;
pub enum Outcome { Editing, Cancel, Done }
pub struct Keyboard { page: Page, shifted: bool, caps_lock: bool, row: usize, column: usize, pub text: String, limit: usize, secret: bool, reveal: bool }
impl Keyboard {
    pub fn new(limit: usize, secret: bool) -> Self {
        Self { page: Page::Letters, shifted: false, caps_lock: false, row: 0, column: 0, text: String::new(), limit, secret, reveal: false }
    }
    fn rows(&self) -> Vec<Vec<Key>> {
        let letters = match self.page {
            Page::Letters => ["qwertyuiop", "asdfghjkl", "zxcvbnm"],
            Page::Numbers => ["1234567890", "-/:;()$&@", ".,?!'\"%"],
            Page::Symbols => ["[]{}#^*+=_", "\\|~<>`$&@", ".,?!'\"%"],
        };
        let mut rows: Vec<Vec<Key>> = letters.iter().map(|row| row.chars().map(|c| {
            Key::character(if self.shifted && self.page == Page::Letters { c.to_ascii_uppercase() } else { c })
        }).collect()).collect();
        rows[2].insert(0, Key::new(match self.page { Page::Letters => "", Page::Numbers => "#+=", Page::Symbols => "123" }, Action::Shift, 3));
        rows[2].push(Key::new("DEL", Action::Delete, 3));
        rows.push(vec![Key::new(if self.page == Page::Letters { "123" } else { "ABC" }, Action::Page, 4), Key::new("SPACE", Action::Space, 11), Key::new("DONE", Action::Done, 5)]);
        rows
    }
    fn center(row: &[Key], index: usize) -> i32 {
        let width: i32 = row.iter().map(|k| k.units).sum();
        20 - width + 2 * row[..index].iter().map(|k| k.units).sum::<i32>() + row[index].units
    }
    pub fn key(&mut self, key: u16) -> Outcome {
        let rows = self.rows();
        match key {
            105 => self.column = (self.column+rows[self.row].len()-1)%rows[self.row].len(),
            106 => self.column = (self.column+1)%rows[self.row].len(),
            103|108 => {
                let center = Self::center(&rows[self.row], self.column);
                self.row = if key == 103 { (self.row+3)%4 } else { (self.row+1)%4 };
                self.column = (0..rows[self.row].len()).min_by_key(|&i| (Self::center(&rows[self.row], i)-center).abs()).unwrap();
            }
            1|0x131 => return Outcome::Cancel,
            14|0x133 => { self.text.pop(); },
            0x134 if self.secret => self.reveal = !self.reveal,
            HELD_SELECT if self.page == Page::Letters && matches!(rows[self.row][self.column].action,Action::Shift) => { self.shifted = true; self.caps_lock = true; },
            HELD_SHIFT if self.page == Page::Letters => { self.shifted = true; self.caps_lock = true; },
            0x13b => return Outcome::Done,
            28|0x130|0x13a => match if key == 0x13a { Action::Shift } else { rows[self.row][self.column].action } {
                Action::Character(c) => { if self.text.len() < self.limit { self.text.push(c); self.shifted = self.caps_lock; } },
                Action::Space => { if self.text.len() < self.limit { self.text.push(' '); } },
                Action::Shift => match self.page { Page::Letters => { self.shifted = !self.shifted; self.caps_lock = false; }, Page::Numbers => self.page = Page::Symbols, Page::Symbols => self.page = Page::Numbers },
                Action::Delete => { self.text.pop(); },
                Action::Page => { self.page = if self.page == Page::Letters { Page::Numbers } else { Page::Letters }; self.shifted = self.caps_lock; },
                Action::Done => return Outcome::Done,
            },
            _ => {}
        }
        Outcome::Editing
    }
    pub fn inline_key(&mut self, key: u16) -> (Outcome, Option<String>) {
        let delete = matches!(key, 14|0x133) || (matches!(key, 28|0x130) && matches!(self.rows()[self.row][self.column].action, Action::Delete));
        let outcome = self.key(key);
        let text = std::mem::take(&mut self.text);
        let input = if delete { Some("D\n".into()) } else if !text.is_empty() { Some(format!("T{text}\n")) } else { None };
        (outcome, input)
    }
    // Same unpressed rectangles for controller rendering and touch hit testing.
    pub fn key_rects(&self,width:i32,height:i32)->Vec<(usize,usize,i32,i32,i32,i32)> {
        let row_height=((height-155)/4).clamp(26,48);
        let top=height-row_height*4-38;
        let unit=(width-32)/20;
        let mut result=Vec::new();
        if unit<3 {return result;}
        for (r,row) in self.rows().iter().enumerate() {
            let mut left=(width-row.iter().map(|key|key.units).sum::<i32>()*unit)/2;
            for (c,key) in row.iter().enumerate() {
                result.push((r,c,left,top+r as i32*row_height,key.units*unit-5,row_height-7));
                left+=key.units*unit;
            }
        }
        result
    }
    fn hit_key(&self,x:i32,y:i32,width:i32,height:i32)->Option<(usize,usize)> {
        self.key_rects(width,height).into_iter().find(|&(_,_,left,top,w,h)|
            x>=left&&x<left+w&&y>=top&&y<top+h).map(|(r,c,_,_,_,_)|(r,c))
    }
    pub fn touch(&mut self,x:i32,y:i32,width:i32,height:i32)->Option<Outcome> {
        let (r,c)=self.hit_key(x,y,width,height)?;
        self.row=r;self.column=c;Some(self.key(28))
    }
    #[cfg(feature="touch-dashboard")]
    pub fn touch_release(&mut self,start:(i32,i32),end:(i32,i32),width:i32,height:i32)->Option<Outcome> {
        let key=self.hit_key(start.0,start.1,width,height)?;
        if self.hit_key(end.0,end.1,width,height)!=Some(key){return None;}
        self.row=key.0;self.column=key.1;Some(self.key(28))
    }
    #[cfg(feature="touch-dashboard")]
    pub fn inline_select(&mut self,r:usize,c:usize)->(Outcome,Option<String>) {
        if self.rows().get(r).and_then(|row|row.get(c)).is_none(){return (Outcome::Editing,None);}
        self.row=r;self.column=c;self.inline_key(28)
    }
    #[cfg(feature="touch-dashboard")]
    pub fn draw_inline_touch(&self,s:&mut Screen,pressed:Option<(i32,i32)>)->i32 {
        self.draw_panel_mode(s,0,false,pressed)
    }
    pub fn draw(&self, s: &mut Screen, title: &str, min: usize) {
        self.draw_mode(s,title,min,true,None);
    }
    #[cfg(feature="touch-dashboard")]
    pub fn draw_touch(&self,s:&mut Screen,title:&str,min:usize,pressed:Option<(i32,i32)>) {
        self.draw_mode(s,title,min,false,pressed);
    }
    fn draw_mode(&self,s:&mut Screen,title:&str,min:usize,controller:bool,pressed:Option<(i32,i32)>) {
        let (w,h) = (s.width as i32,s.height as i32);
        s.rect(0,40,w,h-40,s.surface(0x111728));
        s.text(24,54,if self.secret { "ENTER PASSWORD" } else { "ENTER TEXT" },3,0xf4f6ff);
        s.text_case(24,85,&title.chars().take(((w-48)/12) as usize).collect::<String>(),2,0xaebdd6);
        s.rounded(20,110,w-40,38,10,0x29354b);
        let shown = if self.reveal || !self.secret { self.text.clone() } else { "*".repeat(self.text.len()) };
        let count = ((w-64)/12).max(1) as usize;
        let tail: String = shown.chars().skip(shown.chars().count().saturating_sub(count)).collect();
        s.text_case(30,121,&tail,2,0xf4f6ff);
        s.text(24,155,&format!("{} / {} {}   {} {}",self.text.len(),self.limit,translate("CHARACTERS"),translate("MIN"),min),1,0xaebdd6);
        self.draw_panel_mode(s,min,controller,pressed);
        if controller{s.text(20,h-24,if self.secret { "A TYPE  B CANCEL  X DELETE  Y SHOW/HIDE" } else { "A TYPE  B CANCEL  X DELETE" },1,0xbcc8df);}
    }
    pub fn draw_panel(&self, s: &mut Screen, min: usize) -> i32 {
        self.draw_panel_mode(s,min,true,None)
    }
    fn draw_panel_mode(&self,s:&mut Screen,min:usize,controller:bool,pressed:Option<(i32,i32)>)->i32 {
        let (w,h) = (s.width as i32,s.height as i32);
        let row_height = ((h-155)/4).clamp(26,48);
        let top = h-row_height*4-38;
        s.rounded_gradient(0,top-8,w,h-top+8,0,0x27344e,0x111728);
        s.rounded(8,top-6,w-16,h-top+6,18,0x17263d);
        let rows=self.rows();
        for (r,c,x,y,key_width,_) in self.key_rects(w,h) {
                let k=&rows[r][c];
                let selected=controller&&self.row==r&&self.column==c;
                let touched=!controller&&pressed.is_some_and(|(px,py)|px>=x&&px<x+key_width&&py>=y&&py<y+row_height-7);
                let visual=super::shared_dashboard::Rect{x,y,w:key_width,h:row_height-7}.pressed(touched,2,2);
                let color = if selected {0x257ee2} else if matches!(k.action, Action::Done) && self.text.len()>=min {0x128666} else if matches!(k.action, Action::Character(_)|Action::Space) {0x424b60} else {0x30394d};
                s.rounded(visual.x,visual.y+3,visual.w,visual.h+1,9,0x0c1120);
                s.rounded_gradient(visual.x,visual.y,visual.w,visual.h,9,super::blend(color,0xffffff,0.22),color);
                if self.page == Page::Letters && matches!(k.action, Action::Shift) {
                    let size = if self.shifted { 10 } else { 6 };
                    let cx = x+key_width/2-if self.caps_lock { 6 } else { 0 };
                    let cy = y+(row_height-7)/2;
                    for offset in 0..size { s.rect(cx-offset,cy-size+offset,offset*2+1,1,s.foreground(0xffffff)); }
                    s.rect(cx-size/3,cy-1,size/3*2+1,size,s.foreground(0xffffff));
                    if self.caps_lock {
                        s.rounded(cx+10,cy-8,9,10,3,0xffffff);
                        s.rounded(cx+12,cy-6,5,7,2,color);
                        s.rounded(cx+8,cy-2,13,10,2,0xffffff);
                    }
                    continue;
                }
                let cap_height=row_height-7;
                if let Action::Character(ch) = k.action {
                    let scale=((key_width-6)/8).min((cap_height-4)/16).clamp(1,2);
                    s.atlas_glyph(x+(key_width-8*scale)/2,y+(cap_height-16*scale)/2,
                        8*scale,16*scale,(ch as usize-32)*10+1,904,8,16,s.foreground(0xffffff));
                } else {
                    let label = translate(&k.label);
                    let scale = if super::text_width(label,2)<=key_width-8 && cap_height>=18 {2} else {1};
                    let label = super::fit_text(label,scale,key_width-4);
                    s.text_case(x+(key_width-super::text_width(label,scale))/2,y+(cap_height-7*scale)/2,label,scale,0xffffff);
                }
        }
        if controller{s.text(20,h-24,"A TYPE  B CANCEL  X DELETE",1,0xbcc8df);}
        top-8
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn shift_lock_lasts_until_the_keyboard_closes() {
        let mut keyboard=Keyboard::new(32,false);
        keyboard.row=2;
        keyboard.key(HELD_SELECT);
        keyboard.row=3;
        keyboard.key(28);
        keyboard.key(28);
        assert!(keyboard.shifted && keyboard.caps_lock);
        keyboard.row=0;
        assert_eq!(keyboard.inline_key(28).1.as_deref(),Some("TQ\n"));
        assert!(matches!(keyboard.key(1),Outcome::Cancel));
        let mut reopened=Keyboard::new(32,true);
        assert_eq!(reopened.inline_key(28).1.as_deref(),Some("Tq\n"));
        reopened.row=2;
        reopened.key(28);
        reopened.row=0;
        assert_eq!(reopened.inline_key(28).1.as_deref(),Some("TQ\n"));
        assert_eq!(reopened.inline_key(28).1.as_deref(),Some("Tq\n"));
    }
    #[test]
    fn select_shifts_and_holds_from_any_key_and_start_only_finishes() {
        let mut k=Keyboard::new(20,false);
        k.key(0x13a);
        assert_eq!(k.inline_key(28).1.as_deref(),Some("TQ\n"));
        assert_eq!(k.inline_key(28).1.as_deref(),Some("Tq\n"));
        k.key(0x13a);
        k.key(HELD_SHIFT);
        k.key(HELD_SHIFT);
        assert!(k.caps_lock);
        assert!(matches!(k.inline_key(0x13b),(Outcome::Done,None)));
    }
    #[test]
    fn inline_keyboard_emits_edits_without_accumulating_text() {
        let mut keyboard = Keyboard::new(256, false);
        assert_eq!(keyboard.inline_key(28).1.as_deref(), Some("Tq\n"));
        assert!(keyboard.text.is_empty());
        assert_eq!(keyboard.inline_key(0x133).1.as_deref(), Some("D\n"));
        assert!(keyboard.inline_key(106).1.is_none());
        assert_eq!(keyboard.inline_key(28).1.as_deref(), Some("Tw\n"));
    }
    #[test]
    fn keyboard_covers_printable_ascii() {
        let mut keyboard = Keyboard::new(63, true);
        let mut chars = std::collections::BTreeSet::new();
        for (page, shifted) in [(Page::Letters,false),(Page::Letters,true),(Page::Numbers,false),(Page::Symbols,false)] {
            keyboard.page = page;
            keyboard.shifted = shifted;
            for key in keyboard.rows().into_iter().flatten() {
                match key.action { Action::Character(c) => { chars.insert(c); }, Action::Space => { chars.insert(' '); }, _ => {} }
            }
        }
        assert_eq!(chars, (32u8..=126).map(char::from).collect());
    }
    #[test]
    fn controller_navigation_editing_and_limits() {
        let mut keyboard = Keyboard::new(2, true);
        keyboard.key(28); // q
        keyboard.key(106); keyboard.key(28); // w
        keyboard.key(28); // at limit
        assert_eq!(keyboard.text, "qw");
        keyboard.key(0x133);
        assert_eq!(keyboard.text, "q");
        keyboard.row = 2; keyboard.column = 0;
        keyboard.key(28); // shift
        keyboard.row = 0; keyboard.column = 0;
        keyboard.key(28);
        assert_eq!(keyboard.text, "qQ");
        assert!(!keyboard.shifted);
        keyboard.row = 3; keyboard.column = 2;
        assert!(matches!(keyboard.key(28), Outcome::Done));
        assert!(matches!(keyboard.key(1), Outcome::Cancel));
    }
}
