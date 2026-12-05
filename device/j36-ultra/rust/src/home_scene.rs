// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{blend, fit_text, localization, text_width, Icon, Screen};

pub const FIRST_TILE: u16 = 0xf000;
pub const LAST_TILE: u16 = FIRST_TILE + 4;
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

#[derive(Clone, Copy)]
struct Vertex { position: Point, normal: Point, color: u32 }

pub struct Model { vertices: Vec<Vertex>, faces: Vec<[usize;4]> }

fn unit(v: Point) -> Point {
    let length = (v[0]*v[0]+v[1]*v[1]+v[2]*v[2]).sqrt().max(0.00001);
    v.map(|x| x/length)
}

impl Model {
    // Share vertices between adjacent faces so specular highlights travel
    // continuously around the object as it rotates.
    fn surface(&mut self, sectors: usize, bands: usize, sample: impl Fn(f32,f32)->Vertex) {
        let first=self.vertices.len();
        for j in 0..=bands {
            for i in 0..sectors {
                self.vertices.push(sample(i as f32/sectors as f32,j as f32/bands as f32));
                if j<bands {
                    let a=first+j*sectors+i;
                    let b=first+j*sectors+(i+1)%sectors;
                    self.faces.push([a,b,b+sectors,a+sectors]);
                }
            }
        }
    }

    fn shell(&mut self, center: Point, radii: Point, color: u32, squash: f32) {
        use std::f32::consts::{PI,TAU};
        let signed=|x:f32,p:f32| x.abs().powf(p)*x.signum();
        self.surface(24,12,|u,v| {
            let (s,c)=(TAU*u).sin_cos();
            let (y,r)=(PI*(v-0.5)).sin_cos();
            let sphere=[r*c,y,r*s];
            let position=std::array::from_fn(|i|center[i]+radii[i]*signed(sphere[i],squash));
            let normal=unit(std::array::from_fn(|i|signed(sphere[i],2.-squash)/radii[i]));
            Vertex{position,normal,color}
        });
    }

    // Sweep a round tube along a curved centerline. Radial and axial normals
    // also cover the tilted platter, headphone arch, and lengths of gear teeth.
    fn tube(&mut self, steps:usize, color:u32, radius:f32, center:impl Fn(f32)->Point) {
        use std::f32::consts::TAU;
        self.surface(10,steps,|around,t| {
            let p=center(t);
            let a=center((t-0.001).max(0.));
            let b=center((t+0.001).min(1.));
            let tangent=unit(std::array::from_fn(|i|b[i]-a[i]));
            let side=unit([-tangent[1],tangent[0],0.]);
            let up=[tangent[1]*side[2]-tangent[2]*side[1],
                    tangent[2]*side[0]-tangent[0]*side[2],tangent[0]*side[1]-tangent[1]*side[0]];
            let (s,c)=(TAU*around).sin_cos();
            let normal=std::array::from_fn(|i|c*side[i]+s*up[i]);
            Vertex{position:std::array::from_fn(|i|p[i]+normal[i]*radius),normal,color}
        });
    }

    pub fn new(icon: Icon) -> Self {
        use std::f32::consts::{PI,TAU};
        let mut m=Self{vertices:Vec::new(),faces:Vec::new()};
        match icon {
            Icon::Games => {
                m.shell([0.,-1.,0.],[14.,7.2,4.5],0x259c91,0.78);
                for sign in [-1.,1.] {
                    m.shell([sign*9.,4.,-0.8],[5.3,7.4,4.4],0x237e7d,0.83);
                }
                m.shell([-7.,-2.,4.1],[1.2,3.3,0.9],0x233748,0.38);
                m.shell([-7.,-2.,4.2],[3.2,1.1,0.9],0x233748,0.38);
                for (x,y,color) in [(7.,-4.,0xffcf68),(9.2,-1.6,0xe87988),(4.8,-1.6,0x91dced),(7.,0.8,0x9de8b5)] {
                    m.shell([x,y,4.1],[1.1,1.1,0.8],color,1.);
                }
            }
            Icon::Media => {
                m.tube(32,0xe077a3,2.1,|t| {let (s,c)=(PI*t).sin_cos();[11.3*c,-12.5*s+1.,0.]});
                for sign in [-1.,1.] {
                    m.shell([sign*11.,4.,0.],[3.9,7.8,5.8],0xb95b84,0.78);
                    m.shell([sign*8.,4.,0.],[2.5,6.4,4.8],0x433955,0.76);
                    m.shell([sign*11.,3.2,4.7],[2.,3.3,1.2],0xf5c0bc,1.);
                }
            }
            Icon::Browser => {
                m.shell([0.,0.,0.],[10.6,10.6,10.6],0x337bad,1.);
                let coil=|t:f32| {
                    let (s,c)=(TAU*(t*1.35+0.11)).sin_cos();
                    let y=9.-17.*t;
                    let radius=(130.-y*y).sqrt();
                    [radius*c,y,radius*s]
                };
                m.tube(52,0x32b095,1.65,coil);
                let end=coil(1.);
                m.shell(end,[3.8,2.4,2.6],0x68c99d,0.83);
                m.shell([end[0]+1.,end[1]-0.7,end[2]+2.2],[0.7,0.7,0.55],0xf5d982,1.);
            }
            Icon::Storage => {
                m.shell([0.,1.,-1.],[11.2,13.,3.8],0x9f6843,0.36);
                m.shell([0.,-2.,2.6],[8.7,8.7,1.2],0xe9b48a,1.);
                m.tube(36,0xb77d62,0.48,|t| {let(s,c)=(TAU*t).sin_cos();[6.2*c,-2.+6.2*s,3.7]});
                m.shell([0.,-2.,3.8],[2.8,2.8,1.2],0xf4d7a8,0.8);
                m.tube(8,0x536776,1.05,|t| [6.6-7.*t,8.5-9.*t,4.4+0.2*t]);
                m.shell([6.6,8.5,4.],[2.1,2.1,1.3],0xd1d8d8,1.);
            }
            _ => {
                m.tube(96,0x9884d6,3.0,|t| {
                    let(s,c)=(TAU*t).sin_cos();
                    let radius=10.3+1.65*(TAU*9.*t).cos();
                    [radius*c,radius*s,0.]
                });
                for i in 0..5 {
                    let(s,c)=(TAU*i as f32/5.).sin_cos();
                    m.tube(5,0x796cba,1.6,|t| [(3.+6.*t)*c,(3.+6.*t)*s,0.4]);
                }
                m.tube(30,0xc4b7e8,1.8,|t| {let(s,c)=(TAU*t).sin_cos();[3.8*c,3.8*s,0.8]});
            }
        }
        m
    }

    fn draw(&self, screen: &mut Screen, cx:f32, cy:f32, size:f32, angle:f32) {
        let (s,c)=(angle-0.28).sin_cos();
        let rotate=|[x,y,z]:Point| {
            let (x,z)=(c*x+s*z,c*z-s*x);
            [x,0.975*y+0.222*z,0.975*z-0.222*y]
        };
        let points:Vec<_>=self.vertices.iter().map(|vertex| {
            let [x,y,z]=rotate(vertex.position);
            let n=rotate(vertex.normal);
            let diffuse=(-0.42*n[0]-0.48*n[1]+0.76*n[2]).max(0.);
            let highlight=(-0.23*n[0]-0.28*n[1]+0.932*n[2]).clamp(0.,1.).powi(18);
            let rgb=blend(blend(0x111b2a,vertex.color,0.43+0.57*diffuse),0xfff7e8,0.64*highlight);
            let projection=size/(32.-z*0.15);
            ((cx+x*projection,cy+y*projection),z,n[2],rgb)
        }).collect();
        let mut visible:Vec<_>=self.faces.iter().filter(|face|face.iter().any(|&i|points[i].2>0.))
            .map(|face|(face.iter().map(|&i|points[i].1).sum::<f32>(),face)).collect();
        visible.sort_unstable_by(|a,b|a.0.total_cmp(&b.0));
        for (_, &[a,b,c,d]) in visible {
            for tri in [[a,b,c],[c,d,a]] {
                screen.shaded_triangle(tri.map(|i|points[i].0),tri.map(|i|points[i].3));
            }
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
    model.draw(screen,cx as f32,cy as f32-3.*focus,size*(0.90+0.10*focus),angle);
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

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn each_home_object_has_a_shaded_and_distinct_rotating_silhouette() {
        use std::{collections::HashSet, fs::File, time::Instant};
        let mut screen=Screen{file:File::open("/dev/null").unwrap(),width:96,height:96,stride:384,
            pixels:vec![0;96*384],gpu:None,retiring:None,gpu_failed:false,framebuffer_retry:Instant::now(),
            dashboard_ready:true,light:false};
        let mut shapes=HashSet::new();
        for icon in [Icon::Games,Icon::Media,Icon::Browser,Icon::Storage,Icon::Settings] {
            let model=Model::new(icon);
            screen.pixels.fill(0);
            model.draw(&mut screen,48.,48.,88.,0.);
            let front=screen.pixels.clone();
            assert!(front.chunks_exact(4).collect::<HashSet<_>>().len()>90);
            assert!(shapes.insert(front.chunks_exact(4).map(|p|p!=[0,0,0,0]).collect::<Vec<_>>()));
            screen.pixels.fill(0);
            model.draw(&mut screen,48.,48.,88.,0.9);
            assert_ne!(screen.pixels,front);
        }
    }
}
