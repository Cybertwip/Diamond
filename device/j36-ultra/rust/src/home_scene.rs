// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{blend, fit_text, localization, text_width, Icon, Screen, ATLAS_SIDE, FONT_ATLAS};

pub const FIRST_TILE: u16 = 0xf000;
pub const LAST_TILE: u16 = FIRST_TILE + 4;
const CELLS: i32 = 32;
type Point = [f32; 3];

pub fn bounds(w: i32, h: i32, i: usize) -> (i32, i32, i32, i32) {
    let width = (w-60)/2;
    let height = (h-170)/3;
    (24+(i%2) as i32*(width+12),84+(i/2) as i32*(height+8),
     if i==4 {w-48} else {width},height)
}

pub struct Pointer { width: i32, height: i32, x: i32, y: i32, moved: bool }
impl Pointer {
    pub fn new(width: usize, height: usize) -> Self {
        Self {width:width as i32,height:height as i32,x:width as i32/2,y:height as i32/2,moved:false}
    }
    pub fn event(&mut self, kind: u16, code: u16, value: i32, keys: &mut Vec<u16>) {
        match (kind,code) {
            (2,0) => { self.x=self.x.saturating_add(value).clamp(0,self.width-1); self.moved=true; }
            (2,1) => { self.y=self.y.saturating_add(value).clamp(0,self.height-1); self.moved=true; }
            (0,0) if self.moved => self.moved=false,
            (1,0x110) if value==1 => {},
            _ => return,
        }
        if kind==2 { return; }
        for i in 0..5 {
            let (x,y,w,h)=bounds(self.width,self.height,i);
            if (x..x+w).contains(&self.x) && (y..y+h).contains(&self.y) {
                keys.push(FIRST_TILE+i as u16);
                if kind==1 { keys.push(28); }
                break;
            }
        }
    }
}

struct Face { corners: [Point;4], normal: Point }
pub struct Model { faces: Vec<Face> }

impl Model {
    pub fn new(icon: Icon) -> Self {
        let sx=icon as usize*84+2;
        let filled = |x:i32,y:i32| {
            if !(0..CELLS).contains(&x) || !(0..CELLS).contains(&y) {return false;}
            let u=((2*x+1)*80/(2*CELLS)) as usize;
            let v=((2*y+1)*80/(2*CELLS)) as usize;
            FONT_ATLAS[(802+v)*ATLAS_SIDE+sx+u]>=92
        };
        let mut faces=Vec::new();
        let depth=2.6;
        let mut face=|corners:[Point;4],normal| {
            let corners=corners.map(|[x,y,z]|[x-CELLS as f32/2.,y-CELLS as f32/2.,z]);
            faces.push(Face{corners,normal});
        };
        // Consecutive filled cells share one front and one back quad. Merge
        // the silhouette edges into strips so the CPU renderer also fits.
        for line in 0..CELLS {
            for side in 0..5 {
                let belongs=|n| match side {
                    0 => filled(n,line),
                    1 => filled(n,line) && !filled(n,line-1),
                    2 => filled(n,line) && !filled(n,line+1),
                    3 => filled(line,n) && !filled(line-1,n),
                    _ => filled(line,n) && !filled(line+1,n),
                };
                let mut n=0;
                while n<CELLS {
                    if !belongs(n) {n+=1;continue;}
                    let start=n as f32;
                    while n<CELLS && belongs(n) {n+=1;}
                    let end=n as f32;
                    let p=line as f32;
                    if side==0 {
                        for sign in [-1.,1.] {
                            let z=sign*depth;
                            face([[start,p,z],[end,p,z],[end,p+1.,z],[start,p+1.,z]],[0.,0.,sign]);
                        }
                    } else {
                        let (a,b,normal)=match side {
                            1 => ([start,p],[end,p],[0.,-1.,0.]),
                            2 => ([start,p+1.],[end,p+1.],[0.,1.,0.]),
                            3 => ([p,start],[p,end],[-1.,0.,0.]),
                            _ => ([p+1.,start],[p+1.,end],[1.,0.,0.]),
                        };
                        face([[a[0],a[1],-depth],[b[0],b[1],-depth],
                              [b[0],b[1],depth],[a[0],a[1],depth]],normal);
                    }
                }
            }
        }
        Self {faces}
    }

    fn draw(&self, screen: &mut Screen, cx: f32, cy: f32, size: f32, angle: f32, tint: u32) {
        let (s,c)=(angle-0.32).sin_cos();
        let rotate=|[x,y,z]:Point| {
            let (x,z)=(c*x+s*z,c*z-s*x);
            [x,0.985*y+0.174*z,0.985*z-0.174*y]
        };
        let mut visible=Vec::with_capacity(self.faces.len()/2);
        for face in &self.faces {
            let [nx,ny,nz]=rotate(face.normal);
            if nz <= 0.001 { continue; }
            let points=face.corners.map(rotate);
            let depth=points.iter().map(|p| p[2]).sum::<f32>();
            let light=(-0.35*nx-0.48*ny+0.75*nz).clamp(-1.,1.);
            let color=blend(blend(tint,0x09131f,0.45),blend(tint,0xffffff,0.38),(light+1.)*0.5);
            let points=points.map(|[x,y,_]| (cx+x*size/CELLS as f32,cy+y*size/CELLS as f32));
            visible.push((depth,points,color));
        }
        visible.sort_unstable_by(|a,b| a.0.total_cmp(&b.0));
        for (_, [a,b,c,d], color) in visible {
            screen.triangle(a,b,c,color);
            screen.triangle(a,c,d,color);
        }
    }
}

pub fn tile(screen: &mut Screen, model: &Model, bounds: (i32,i32,i32,i32), angle: f32,
            focus: f32, kind: Icon, label: &str, value: &str) {
    let (x,y,w,h)=bounds;
    let tint=match kind {
        Icon::Games => 0x19c991, Icon::Media => 0xeb629c, Icon::Browser => 0x47aafa,
        Icon::Storage => 0xe99a50, _ => 0x9882ee,
    };
    let size=(h-19).clamp(24,90) as f32;
    let cx=x+12+size as i32/2;
    let cy=y+h/2;
    model.draw(screen,cx as f32,cy as f32-3.*focus,size*(0.90+0.10*focus),angle,tint);
    let left=x+24+size as i32;
    let available=(x+w-left-8).max(6);
    let label=localization::translate(label);
    let scale=if text_width(label,2)<=available {2} else {1};
    let top=if value.is_empty() {cy-7} else {cy-15};
    screen.text_case(left,top,fit_text(label,scale,available),scale,0xffffff);
    if !value.is_empty() { screen.text_case(left,cy+7,fit_text(value,1,available),1,0xb4c6d3); }
    if focus>0.02 {
        screen.rect(left,top+scale*10,(text_width(label,scale).min(available) as f32*focus) as i32,2,tint);
    }
}
