// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{blend, fit_text, localization, text_width, Icon, Screen};

pub const FIRST_TILE: u16 = 0xf000;
pub const COUNT: usize = 6;
pub const LAST_TILE: u16 = FIRST_TILE + COUNT as u16 - 1;
type Point = [f32; 3];

pub fn offset(index: usize, position: f32) -> f32 {
    let half = COUNT as f32 / 2.;
    (index as f32 - position + half).rem_euclid(COUNT as f32) - half
}

pub fn bounds(w: i32, h: i32, i: usize, position: f32) -> (i32, i32, i32, i32) {
    let pitch = w / 3;
    let center = w / 2 + (offset(i, position) * pitch as f32).round() as i32;
    (center - pitch/2, 82, pitch, h-150)
}

pub struct Pointer { width: i32, height: i32, x: i32, y: i32, moved: bool, pub position: f32 }
impl Pointer {
    pub fn new(width: usize, height: usize) -> Self {
        Self {width:width as i32,height:height as i32,x:width as i32/2,y:height as i32/2,moved:false,position:0.}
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
        for i in 0..COUNT {
            let (x,y,w,h)=bounds(self.width,self.height,i,self.position);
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

pub struct Model { xbox: bool, vertices: Vec<Vertex>, faces: Vec<[usize;4]> }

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
        let mut m=Self{xbox:matches!(icon,Icon::Xbox),vertices:Vec::new(),faces:Vec::new()};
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
            Icon::Xbox => {
                m.surface(64,36,|u,v| {
                    let (s,c)=(TAU*u).sin_cos();
                    let (y,r)=(PI*(v-0.5)).sin_cos();
                    let n=[r*c,y,r*s];
                    let center=(y+0.17).abs()*(0.72-0.20*y);
                    let width=0.16-0.085*y;
                    let edge=((width-(n[0].abs()-center).abs())*16.).clamp(0.,1.);
                    let channel=if n[2]>0. {edge} else {0.};
                    Vertex { position:n.map(|p|p*(13.-0.30*channel)), normal:n,
                        color:blend(0x202327,0x65d923,channel) }
                });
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
                // One continuous profile, from the metal connector to the rounded end cap.
                let rings = [
                    (-15.,0.,0.,-1.),(-15.,5.4,1.7,-0.8),(-14.6,5.8,2.1,-0.3),
                    (-10.5,5.8,2.1,0.),(-8.8,5.8,2.1,0.),(-6.,5.8,2.1,0.),
                    (-5.9,7.8,3.0,-0.8),(-5.1,8.8,3.8,-0.5),(-4.,9.,4.,0.),
                    (9.8,9.,4.,0.),(11.8,8.6,3.8,0.35),(13.2,7.4,3.4,0.7),
                    (14.,5.2,2.7,0.9),(14.3,0.,0.,1.)
                ];
                m.surface(48,rings.len()-1,|u,v| {
                    let (sin,cos)=(TAU*u).sin_cos();
                    let row=(v*(rings.len()-1) as f32).round() as usize;
                    let (y,width,depth,ny): (f32,f32,f32,f32)=rings[row];
                    let x=cos.signum()*cos.abs().powf(0.42);
                    let z=sin.signum()*sin.abs().powf(0.42);
                    let side=(1.-ny*ny).sqrt();
                    let radial=unit([cos.signum()*cos.abs().powf(1.58)/width.max(0.1),0.,
                                     sin.signum()*sin.abs().powf(1.58)/depth.max(0.1)]);
                    let color=match row {
                        3|4 if (0.38..0.74).contains(&x.abs()) && z.abs()>0.9 => 0x48535f,
                        0..=5 => 0xcbd5dc,
                        6|7 => 0x814d32,
                        _ => 0xd59257,
                    };
                    Vertex{position:[width*x,y,depth*z],normal:[side*radial[0],ny,side*radial[2]],color}
                });
            }
            _ => {
                // Revolve the beveled cross section around a ten-tooth rim.
                // Each ring stores its radial and axial normal for smooth lighting.
                let rings = [
                    (4.4, -2.0, -1., 0.), (5.1, -2.8, -0.60, -0.80),
                    (10.0,-2.8, 0.,-1.), (11.0,-2.1,0.71,-0.71),
                    (11.0, 2.1,0.71,0.71), (10.0,2.8,0.,1.),
                    (5.1,2.8,-0.60,0.80), (4.4,2.0,-1.,0.), (4.4,-2.0,-1.,0.),
                ];
                m.surface(120, rings.len()-1, |t,v| {
                    let a=TAU*t;
                    let (s,c)=a.sin_cos();
                    let (mut radius,z,nr,nz)=rings[(v*(rings.len()-1) as f32).round() as usize];
                    let wave=(10.*a).cos()*1.65;
                    let mut slope=0.;
                    if radius>=10. {
                        radius+=1.65*(1.+wave.clamp(-1.,1.));
                        if wave.abs()<1. { slope=-27.225*(10.*a).sin()/radius; }
                    }
                    Vertex { position:[radius*c,radius*s,z], normal:unit([nr*(c+s*slope),nr*(s-c*slope),nz]),
                        color:if radius<5. {0x898e93} else {0xbac0c5} }
                });
            }
        }
        m
    }

    pub(super) fn draw(&self, screen: &mut Screen, cx:f32, cy:f32, size:f32, angle:f32) {
        let (s,c)=if self.xbox {(0.,1.)} else {(angle-0.28).sin_cos()};
        let pulse = if self.xbox { (0.5+0.5*(angle*1.4).cos()).powi(8)*0.32 } else { 0. };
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
            let rgb=if self.xbox && (vertex.color>>8 & 255)>90 { blend(rgb,0xadff57,pulse) } else { rgb };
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
        Icon::Xbox => 0x65d923, Icon::Games => 0x19c991, Icon::Media => 0xeb629c, Icon::Browser => 0x47aafa,
        Icon::Storage => 0xe99a50, _ => 0xbac0c5,
    };
    if x+w <= 0 || x >= screen.width as i32 { return; }
    let cx=x+w/2;
    let size=(w-24).min(h-65).max(24) as f32;
    let cy=y+(h-52)/2;
    model.draw(screen,cx as f32,cy as f32,size*(0.68+0.32*focus),angle);
    let label=localization::translate(label);
    let scale=if text_width(label,2)<=w-12 {2} else {1};
    let label=fit_text(label,scale,w-12);
    let width=text_width(label,scale);
    let top=cy+(size*0.51) as i32+5;
    screen.text_case(cx-width/2,top,label,scale,blend(0xa6acb2,0xffffff,focus));
    if focus>0.05 {
        let line=(width as f32*focus) as i32;
        screen.rect(cx-line/2,top+20,line,2,tint);
    }
    if !value.is_empty() && focus>0.7 {
        let text=fit_text(value,1,w-10);
        screen.text_case(cx-text_width(text,1)/2,top+31,text,1,0xb4c6d3);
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
        let xbox=Model::new(Icon::Xbox);
        xbox.draw(&mut screen,48.,48.,88.,0.);
        let lit=screen.pixels.clone();
        screen.pixels.fill(0);
        xbox.draw(&mut screen,48.,48.,88.,2.2);
        let mask=|pixels:&[u8]|pixels.chunks_exact(4).map(|p|p!=[0,0,0,0]).collect::<Vec<_>>();
        assert_eq!(mask(&lit),mask(&screen.pixels));
        assert_ne!(lit,screen.pixels);
        assert_eq!(offset(COUNT-1,0.),-1.);
        assert_eq!(offset(0,(COUNT-1) as f32),1.);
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
