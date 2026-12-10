// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{blend, fit_text, localization, text_width, Icon, Screen};
#[path = "alice_mesh.rs"]
pub(super) mod alice_mesh;

pub const COUNT: usize = 8;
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

#[derive(Clone, Copy)]
struct Vertex { position: Point, normal: Point, color: u32 }

struct Face { indices: [usize;4], material: u32 }
#[cfg(feature="alcatel-9006w")]
type MeshCache = std::cell::RefCell<Option<([u32; 6], Vec<u8>)>>;
pub struct Model { #[cfg(feature="alcatel-9006w")] cached: MeshCache, firefox: bool, xbox: bool, alice: Option<alice_mesh::Relief>, vertices: Vec<Vertex>, faces: Vec<Face> }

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
            }
        }
        for j in 0..bands {
            for i in 0..sectors {
                let a=first+j*sectors+i;
                let b=first+j*sectors+(i+1)%sectors;
                let indices=[a,b,b+sectors,a+sectors];
                let mut material=self.vertices[a].color;
                if indices.iter().any(|&k| self.vertices[k].color!=material) {
                    material=sample((i as f32+0.5)/sectors as f32,(j as f32+0.5)/bands as f32).color;
                }
                self.faces.push(Face { indices, material });
            }
        }
    }

    fn shell(&mut self, center: Point, radii: Point, color: u32, squash: f32) {
        use std::f32::consts::{PI,TAU};
        let signed=|x:f32,p:f32| x.abs().powf(p)*x.signum();
        let (sectors,bands)=if cfg!(feature="alcatel-9006w") {
            if radii.iter().copied().fold(0.0f32,f32::max)<3.0 {(12,6)} else {(18,9)}
        } else {(24,12)};
        self.surface(sectors,bands,|u,v| {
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
        let mut m=Self{#[cfg(feature="alcatel-9006w")] cached:Default::default(),firefox:matches!(icon,Icon::Browser),xbox:matches!(icon,Icon::Xbox),alice:None,vertices:Vec::new(),faces:Vec::new()};
        match icon {
            Icon::Alice => { m.alice=Some(alice_mesh::Relief::new()); }
            Icon::Phone => {
                // Classic rotary desk telephone: sculpted base, dial and cradle receiver.
                m.shell([0.,4.,0.],[12.7,7.2,5.2],0x266c61,0.55);
                m.shell([0.,3.5,4.4],[7.1,5.7,1.45],0x8fd8c5,0.88);
                m.shell([0.,3.5,5.55],[5.75,4.75,0.7],0x234d47,1.0);
                m.shell([0.,3.5,6.05],[1.95,1.65,0.55],0xe9ddbd,0.9);
                for i in 0..10 {
                    let (s,c)=(TAU*i as f32/10.).sin_cos();
                    m.shell([c*4.25,3.5+s*3.45,6.05],[0.88,0.74,0.45],0xb9e9d8,0.9);
                }
                m.tube(24,0x32ac86,2.4,|t| {let (s,c)=(PI*t).sin_cos();[-10.*c,-6.8-2.8*s,1.6]});
                for x in [-10.,10.] {
                    m.shell([x,-5.8,1.9],[4.3,3.2,3.4],0x73e2bc,0.65);
                    m.shell([x,-4.3,4.35],[2.65,1.9,0.75],0x194c42,0.8);
                }
            }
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
                // Four raised spherical panels surround a recessed black X.
                // Each outline follows the shell at its outside edge and a
                // cubic curve at the cut. Extra rings form the polished lip.
                let (sectors,bands)=if cfg!(feature="alcatel-9006w") {(40,18)}else{(64,28)};
                m.surface(sectors,bands,|u,v| {
                    let (y,r)=(PI*(v-0.5)).sin_cos();
                    let (s,c)=(TAU*u).sin_cos();
                    let normal=[r*c,y,r*s];
                    Vertex{position:normal.map(|n|12.0*n),normal,color:0x0d110d}
                });
                for panel in 0..4 {
                    let (start, end, center, tip, outer_handle, tip_handle) = match panel {
                        0 => (-121.5, -58.5, [0.,-0.86], [0.,-0.69], [0.32,-0.86], [0.14,-0.76]),
                        1|2 => (-48., 37., [0.78,-0.12], [0.27,-0.44], [0.77,0.31], [0.43,-0.16]),
                        _ => (47., 133., [0.,0.54], [0.,-0.19], [-0.77,0.57], [-0.40,0.19]),
                    };
                    let circle=|angle:f32| { let (s,c)=angle.to_radians().sin_cos(); [0.994*c,0.994*s] };
                    let curve=|a:[f32;2], b:[f32;2], c:[f32;2], d:[f32;2], t:f32| {
                        let f=1.-t;
                        std::array::from_fn(|i| f*f*f*a[i]+3.*f*f*t*b[i]+3.*f*t*t*c[i]+t*t*t*d[i])
                    };
                    let outline=|u:f32| {
                        if u<0.5 { circle(start+(end-start)*2.*u) }
                        else if u<0.75 { curve(circle(end),outer_handle,tip_handle,tip,(u-0.5)*4.) }
                        else {
                            let (a,b)=if panel==1 || panel==2 {([0.39,-0.57],[0.61,-0.76])}
                                      else {([-tip_handle[0],tip_handle[1]],[-outer_handle[0],outer_handle[1]])};
                            curve(tip,a,b,circle(start),(u-0.75)*4.)
                        }
                    };
                    let position=|u:f32,v:f32| {
                        let edge=outline(u.rem_euclid(1.));
                        let (r,height)=if v<=0.75 {(v/0.75*0.92,13.)}
                            else {
                                let t=(v-0.75)*4.;
                                let a=t*PI*0.5;
                                (0.92+0.08*a.sin(),13.-0.74*(1.-a.cos()))
                            };
                        let mut x=center[0]+r*(edge[0]-center[0]);
                        let y=center[1]+r*(edge[1]-center[1]);
                        if panel==2 {x= -x;}
                        [height*x,height*y,height*(1.-x*x-y*y).max(0.).sqrt()]
                    };
                    let (sectors,bands)=if cfg!(feature="alcatel-9006w") {(64,12)}else{(96,16)};
                    m.surface(sectors,bands,|u,v| {
                        let p=position(u,v);
                        let e=0.0001;
                        let a=position(u+e,v); let b=position(u-e,v);
                        let c=position(u,(v+e).min(1.)); let d=position(u,(v-e).max(0.));
                        let du:Point=std::array::from_fn(|i|a[i]-b[i]);
                        let dv:Point=std::array::from_fn(|i|c[i]-d[i]);
                        let normal=if v<=0.75 {unit(p)} else {
                            let n=unit([du[1]*dv[2]-du[2]*dv[1],du[2]*dv[0]-du[0]*dv[2],du[0]*dv[1]-du[1]*dv[0]]);
                            if panel==2 {n} else {n.map(|x| -x)}
                        };
                        let color=if v>0.97 {0x56960b} else if v>0.78 {0xbaf627} else {0x376506};
                        Vertex{position:p,normal,color}
                    });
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
                // Sample the supplied fox silhouette over a convex globe. The warm
                // fur sits above the blue glass, with a bevel at exposed edges.
                let pixels=include_bytes!("../../assets/ui/firefox-relief.rgba");
                let sample=|x:usize,y:usize| &pixels[(y*64+x)*4..][..4];
                for y in 0..64 {
                    for x in 0..64 {
                        let rgba=sample(x,y);
                        if rgba[3]<128 {continue}
                        let material=u32::from_be_bytes([0,rgba[0],rgba[1],rgba[2]]);
                        let warm=rgba[0] as f32/(rgba[0] as f32+rgba[2] as f32+1.);
                        let first=m.vertices.len();
                        for (dx,dy) in [(0,0),(1,0),(1,1),(0,1)] {
                            let px=(x+dx) as f32/32.-1.;
                            let py=(y+dy) as f32/32.-1.;
                            let z=(1.-px*px-py*py).max(0.02).sqrt();
                            m.vertices.push(Vertex {position:[13.*px,13.*py,6.*z+warm*1.3],
                                normal:unit([px*0.45,py*0.45,z]),color:material});
                        }
                        m.faces.push(Face {indices:[first,first+1,first+2,first+3],material});
                        for (a,b,nx,ny) in [(0,1,0,-1),(1,2,1,0),(2,3,0,1),(3,0,-1,0)] {
                            let (xx,yy)=(x as i32+nx,y as i32+ny);
                            if (0..64).contains(&xx) && (0..64).contains(&yy) && sample(xx as usize,yy as usize)[3]>=128 {continue}
                            let side=m.vertices.len();
                            for i in [a,b] {
                                let mut v=m.vertices[first+i];
                                v.position[2]=-1.5;
                                v.normal=unit([nx as f32,ny as f32,0.08]);
                                m.vertices.push(v);
                            }
                            m.faces.push(Face{indices:[first+a,first+b,side+1,side],material});
                        }
                    }
                }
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
        // Cache only stationary GPU meshes, not the animated selected tile. The
        // key includes viewport and exact geometry; a carousel slide invalidates it.
        #[cfg(feature="alcatel-9006w")]
        if angle==0. && screen.gpu.is_some() {
            let key=[cx.to_bits(),cy.to_bits(),size.to_bits(),angle.to_bits(),screen.width as u32,screen.height as u32];
            if let Some((old,bytes))=self.cached.borrow().as_ref() {
                if *old==key {
                    if let Some(gpu)=screen.gpu.as_mut(){gpu.vertices.extend_from_slice(bytes);}
                    return;
                }
            }
            let first=screen.gpu.as_ref().map_or(0,|gpu|gpu.vertices.len());
            self.draw_uncached(screen,cx,cy,size,angle);
            if let Some(gpu)=screen.gpu.as_ref(){
                *self.cached.borrow_mut()=Some((key,gpu.vertices[first..].to_vec()));
            }
            return;
        }
        self.draw_uncached(screen,cx,cy,size,angle);
    }

    fn draw_uncached(&self, screen: &mut Screen, cx:f32, cy:f32, size:f32, angle:f32) {
        if let Some(alice)=&self.alice {alice.draw(screen,cx,cy,size,angle);return;}
        let (s,c)=if self.xbox {(0.,1.)} else if self.firefox {(0.16*angle.sin()).sin_cos()} else {(angle-0.28).sin_cos()};
        let pulse = if self.xbox { (0.5+0.5*(angle*1.4).cos()).powi(8)*0.32 } else { 0. };
        let rotate=|[x,y,z]:Point| {
            if self.xbox { return [x,y,z]; }
            let (x,z)=(c*x+s*z,c*z-s*x);
            [x,0.975*y+0.222*z,0.975*z-0.222*y]
        };
        let shade=|material:u32,diffuse:f32,highlight:f32| {
            let gloss=if self.xbox && material==0x0d110d {0.08} else {0.64};
            let rgb=blend(blend(0x111b2a,material,0.43+0.57*diffuse),0xfff7e8,gloss*highlight);
            if self.xbox && (material>>8 & 255)>90 { blend(rgb,0xadff57,pulse) } else { rgb }
        };
        let points:Vec<_>=self.vertices.iter().map(|vertex| {
            let [x,y,z]=rotate(vertex.position);
            let n=rotate(vertex.normal);
            let diffuse=(-0.42*n[0]-0.48*n[1]+0.76*n[2]).max(0.);
            let highlight=(-0.23*n[0]-0.28*n[1]+0.932*n[2]).clamp(0.,1.).powi(18);
            let projection=size/(32.-z*0.15);
            ((cx+x*projection,cy+y*projection),z,n[2],shade(vertex.color,diffuse,highlight),diffuse,highlight)
        }).collect();
        let mut visible:Vec<_>=self.faces.iter().filter(|face|face.indices.iter().any(|&i|points[i].2>0.))
            .map(|face|(face.indices.iter().map(|&i|points[i].1).sum::<f32>(),face)).collect();
        visible.sort_unstable_by(|a,b|a.0.total_cmp(&b.0));
        for (_, face) in visible {
            let xy=face.indices.map(|i|points[i].0);
            let lighting=face.indices.map(|i| {
                if self.vertices[i].color==face.material { points[i].3 }
                else { shade(face.material,points[i].4,points[i].5) }
            });
            for tri in [[0,1,2],[2,3,0]] {
                screen.shaded_triangle(tri.map(|k|xy[k]),tri.map(|k|lighting[k]));
            }
        }
    }
}

pub fn tile(screen: &mut Screen, model: &Model, bounds: (i32,i32,i32,i32), angle: f32,
            focus: f32, kind: Icon, label: &str, value: &str) {
    let (x,y,w,h)=bounds;
    let tint=match kind {
        Icon::Xbox => 0x65d923, Icon::Games => 0x19c991, Icon::Media => 0xeb629c, Icon::Browser => 0x47aafa,
        Icon::Storage => 0xe99a50, Icon::Alice => 0xc98de9, Icon::Phone => 0x73e2bc, _ => 0xbac0c5,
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
        let mut screen=Screen{file:File::open("/dev/null").unwrap(),mapped:None,width:96,height:96,stride:384,
            pixels:vec![0;96*384],gpu:None,retiring:None,
            #[cfg(feature="alcatel-9006w")] gpu_scanout_unconfirmed:false,
            gpu_failed:false,framebuffer_retry:Instant::now(),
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
        for icon in [Icon::Games,Icon::Media,Icon::Browser,Icon::Storage,Icon::Settings,Icon::Alice,Icon::Phone] {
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
