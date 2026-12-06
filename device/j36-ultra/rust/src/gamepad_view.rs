// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{button_hints, home_scene::Model, ioctl, text_width, InputDevice, Screen};
use std::{fs, os::fd::AsRawFd, path::{Path,PathBuf}, time::{Duration,Instant}};

const EXIT_HOLD: Duration = Duration::from_secs(5);
const MENU: u16 = 139;
const BUTTONS: [(u16,&str);16] = [
    (0x130,"A"), (0x131,"B"), (0x133,"X"), (0x134,"Y"),
    (0x136,"L1"), (0x137,"R1"), (0x138,"L2"), (0x139,"R2"),
    (0x13d,"L3"), (0x13e,"R3"), (0x13a,"SELECT"), (0x13b,"START"),
    (0x220,"UP"), (0x221,"DOWN"), (0x222,"LEFT"), (0x223,"RIGHT"),
];

#[derive(Default)]
pub struct View {
    menu: Option<PathBuf>,
    pad: Option<PathBuf>,
    scanned: Option<Instant>,
    pressed: Option<Instant>,
    exit: bool,
    requested: bool,
    testing: bool,
    buttons: [bool;16],
    axes: [f32;4],
}

impl View {
    pub fn discover(&mut self, now:Instant, devices:&[InputDevice]) {
        if self.scanned.is_some_and(|scan| now.duration_since(scan)<Duration::from_secs(1)) { return; }
        self.scanned=Some(now);
        let previous=self.menu.take();
        self.pad=None;
        for device in devices {
            let path=&device.path;
            if let Some(event)=path.file_name() {
                let name=Path::new("/sys/class/input").join(event).join("device/name");
                match fs::read_to_string(name).as_deref().map(str::trim) {
                    Ok("J36 Ultra system keys") => self.menu=Some(path.clone()),
                    Ok("J36 Ultra built-in gamepad") => self.pad=Some(path.clone()),
                    _ => {}
                }
            }
        }
        if previous!=self.menu {self.pressed=None;}
    }

    fn menu_event(&mut self, value:i32, now:Instant) {
        if self.exit {return;}
        match value {
            1 => {self.pressed.get_or_insert(now);}
            0 => if let Some(start)=self.pressed.take() {
                if now.duration_since(start)>=EXIT_HOLD { self.exit=true; }
                else { self.testing=!self.testing; }
            },
            _ => {}
        }
    }

    pub fn event(&mut self, path:&Path, kind:u16, code:u16, value:i32, now:Instant) {
        if self.menu.as_deref()!=Some(path) {return;}
        if kind==1 && code==MENU {self.menu_event(value,now);}
        if kind==0 && code==3 {self.cancel_hold();} // SYN_DROPPED
    }

    pub fn cancel_hold(&mut self) {self.pressed=None;}

    pub fn update(&mut self, now:Instant, devices:&[InputDevice]) -> bool {
        if let Some(start)=self.pressed {
            let mut keys=[0u8;96];
            let held=self.menu.as_ref().and_then(|m| devices.iter().find(|d| &d.path==m))
                .is_some_and(|d| unsafe {ioctl(d.file.as_raw_fd(),0x8060_4518,keys.as_mut_ptr())} >= 0
                                      && keys[usize::from(MENU)/8] & (1<<(MENU%8))!=0);
            if !held { self.cancel_hold(); }
            else if now.duration_since(start)>=EXIT_HOLD { self.exit=true; }
        }
        if self.testing {
            self.buttons.fill(false);
            self.axes.fill(0.);
            if let Some(d)=devices.iter().find(|d| self.pad.as_ref()==Some(&d.path)) {
                let f=&d.file;
                let mut keys=[0u8;96];
                if unsafe {ioctl(f.as_raw_fd(),0x8060_4518,keys.as_mut_ptr())}>=0 {
                    for (slot,(code,_)) in self.buttons.iter_mut().zip(BUTTONS) {
                        *slot=keys[usize::from(code)/8] & (1<<(code%8))!=0;
                    }
                }
                for (slot,code) in self.axes.iter_mut().zip([0,1,3,4]) {
                    let mut abs=[0i32;6]; // EVIOCGABS
                    if unsafe {ioctl(f.as_raw_fd(),0x8018_4540+code,abs.as_mut_ptr())}>=0 && abs[2]>abs[1] {
                        *slot=(2.*(abs[0] as f32-abs[1] as f32)/(abs[2] as f32-abs[1] as f32)-1.).clamp(-1.,1.);
                    }
                }
            }
        }
        if self.exit && !self.requested {
            self.requested=true;
            return true;
        }
        false
    }

    pub fn draw(&self, screen:&mut Screen, model:&Model, now:Instant) {
        let (w,h)=(screen.width as i32,screen.height as i32);
        let top=75;
        let bottom=h-85;
        if self.testing {
            let cell_w=(w-48)/4;
            let row_h=((bottom-top)*2/3/4).clamp(16,40);
            let scale=if row_h>=26 {2} else {1};
            for (i,(_,label)) in BUTTONS.iter().enumerate() {
                let x=24+(i%4) as i32*cell_w;
                let y=top+(i/4) as i32*row_h;
                screen.rounded(x,y,cell_w-4,row_h-3,6,if self.buttons[i] {0x159780} else {0x2c3542});
                screen.text(x+(cell_w-4-text_width(label,scale))/2,y+(row_h-3-10*scale)/2,label,scale,0xffffff);
            }
            let axis_top=top+row_h*4+2;
            let r=((bottom-axis_top)/2-1).clamp(9,43);
            for (i,label) in ["L","R"].iter().enumerate() {
                let cx=w/4+i as i32*w/2;
                let cy=axis_top+r;
                screen.rounded(cx-r,cy-r,2*r,2*r,r,0x2c3542);
                screen.rect(cx-r+3,cy,2*r-6,1,0x82909c);
                screen.rect(cx,cy-r+3,1,2*r-6,0x82909c);
                let x=cx+(self.axes[2*i]*(r-6) as f32) as i32;
                let y=cy+(self.axes[2*i+1]*(r-6) as f32) as i32;
                screen.rounded(x-4,y-4,9,9,4,0x81ebc5);
                screen.text(cx-r-18,cy-6,label,2,0xffffff);
            }
        } else {
            let size=((bottom-top) as f32*1.48).min((w-64) as f32);
            model.draw(screen,w as f32/2.,(top+bottom) as f32/2.,size,0.28);
        }
        if let Ok(state)=fs::read_to_string("/run/j36/gamepad-status") {
            screen.text(24,h-76,state.trim(),1,0xb7c4d9);
        }
        if let Some(start)=self.pressed {
            let progress=(now.duration_since(start).as_secs_f32()/EXIT_HOLD.as_secs_f32()).min(1.);
            screen.rect(24,h-60,w-48,4,0x414b55);
            screen.rect(24,h-60,((w-48) as f32*progress) as i32,4,0x81ebc5);
        }
        button_hints(screen,24,h-45,w-48,&[("MENU",if self.testing {"CONTROLLER"} else {"TEST INPUT"}),("MENU","HOLD 5S FOR PC MODE")]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn menu_release_switches_views_and_only_five_seconds_exits() {
        let now=Instant::now();
        let mut view=View::default();
        view.menu_event(1,now);
        view.menu_event(2,now+Duration::from_secs(2));
        view.menu_event(0,now+Duration::from_millis(4999));
        assert!(view.testing && !view.exit);
        view.menu_event(1,now+EXIT_HOLD);
        view.menu_event(0,now+EXIT_HOLD);
        assert!(!view.testing && !view.exit);
        view.menu_event(1,now+EXIT_HOLD);
        view.cancel_hold();
        view.menu_event(0,now+2*EXIT_HOLD);
        assert!(!view.testing && !view.exit);
        view.menu_event(1,now+2*EXIT_HOLD);
        view.menu_event(0,now+3*EXIT_HOLD);
        assert!(view.exit && !view.testing);
    }
}
