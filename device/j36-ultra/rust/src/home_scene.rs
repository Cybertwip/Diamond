// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{blend, fit_text, localization, text_width, Icon, Screen};
#[path = "alice_mesh.rs"]
pub(super) mod alice_mesh;
#[path = "artwork.rs"]
pub(super) mod artwork;
#[path = "mesh_badges.rs"]
mod mesh_badges;
#[path = "mesh_game.rs"]
mod mesh_game;
#[path = "mesh_objects.rs"]
mod mesh_objects;

#[derive(Clone, Copy, Debug)]
pub enum HomeMesh {
    Games, Media, Storage, Settings, Xbox, Alice, Phone, Android, Windows, Camera, NeoGeo, Books, Vault,
}

pub const COUNT: usize = 13;
type Point = [f32; 3];

// Mesh speed follows the sustained frame rate. Preparing one frame ahead
// means adjacent CPU intervals can be short/long even on a steady display.
// Smooth just the spin, leaving gestures, focus and input on real time.
#[derive(Default)]
pub struct Spin { interval: f32 }

impl Spin {
    pub fn advance(&mut self, angles: &mut [f32; COUNT], selected: Option<usize>, elapsed: f32, easing: f32) {
        let step = if selected.is_none() || elapsed <= 0. {
            self.interval = 0.;
            0.
        } else {
            if self.interval == 0. {
                self.interval = elapsed.min(1. / 30.);
            } else {
                let sample = elapsed.clamp(self.interval * 0.5, self.interval * 1.5);
                self.interval += (sample - self.interval) * 0.125;
            }
            self.interval.min(0.08) * 1.25
        };
        use std::f32::consts::{PI, TAU};
        for (i, angle) in angles.iter_mut().enumerate() {
            if selected == Some(i) {
                *angle = (*angle + step).rem_euclid(TAU);
            } else if *angle != 0. {
                *angle = ((*angle + PI).rem_euclid(TAU) - PI) * (1. - easing);
                if angle.abs() < 0.002 { *angle = 0.; }
            }
        }
    }
}

pub fn offset(index: usize, position: f32, count: usize) -> f32 {
    let half = count as f32 / 2.;
    (index as f32 - position + half).rem_euclid(count as f32) - half
}

pub fn bounds(w: i32, h: i32, i: usize, position: f32, count: usize) -> (i32, i32, i32, i32) {
    let pitch = w / 3;
    let center = w / 2 + (offset(i, position, count) * pitch as f32).round() as i32;
    (center - pitch/2, 82, pitch, h-150)
}

#[derive(Clone, Copy)]
struct Vertex { position: Point, normal: Point, color: u32 }

struct Face { indices: [usize;4], material: u32 }
struct Projected {
    xy: (f32, f32),
    z: f32,
    normal_z: f32,
    diffuse: f32,
    highlight: f32,
    packed: std::cell::OnceCell<(u32, super::PackedVertex)>,
}
type MeshCache = std::cell::RefCell<Option<([u32; 6], Vec<u8>)>>;
pub struct Model { cached: MeshCache, mesh: HomeMesh, gloss: f32, alice: Option<alice_mesh::Relief>, vertices: Vec<Vertex>, faces: Vec<Face> }

fn unit(v: Point) -> Point {
    let length = (v[0]*v[0]+v[1]*v[1]+v[2]*v[2]).sqrt().max(0.00001);
    v.map(|x| x/length)
}

// The framebuffer fallback needs depth only within the clipped solid mesh
// rectangle, not for the whole dashboard or overlaid 2D controls.
pub(super) struct MeshDepth { left:i32, top:i32, width:usize, height:usize, values:Vec<f32> }

impl MeshDepth {
    fn bounded(points:impl Iterator<Item=(f32,f32)>,width:usize,height:usize)->Self {
        let (mut x0,mut y0,mut x1,mut y1)=(f32::INFINITY,f32::INFINITY,f32::NEG_INFINITY,f32::NEG_INFINITY);
        for (x,y) in points.filter(|(x,y)|x.is_finite() && y.is_finite()) {
            x0=x0.min(x); y0=y0.min(y); x1=x1.max(x); y1=y1.max(y);
        }
        let left=x0.floor().clamp(0.,width as f32) as i32;
        let top=y0.floor().clamp(0.,height as f32) as i32;
        let width=(x1.ceil().clamp(0.,width as f32) as i32-left).max(0) as usize;
        let height=(y1.ceil().clamp(0.,height as f32) as i32-top).max(0) as usize;
        Self{left,top,width,height,values:vec![f32::NEG_INFINITY;width*height]}
    }

    pub(super) fn occupy(&mut self,x:i32,y:i32,depth:f32)->bool {
        let Some(x)=x.checked_sub(self.left).and_then(|v|usize::try_from(v).ok()) else{return false};
        let Some(y)=y.checked_sub(self.top).and_then(|v|usize::try_from(v).ok()) else{return false};
        if x>=self.width || y>=self.height || !depth.is_finite(){return false;}
        let old=&mut self.values[y*self.width+x];
        if depth<=*old {return false;}
        *old=depth;
        true
    }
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

    pub fn for_home(mesh: HomeMesh) -> Self {
        use HomeMesh::*;
        let mut model = Self {
            cached: Default::default(), mesh,
            gloss: if matches!(mesh, Xbox | Storage) { 0.64 } else { 0.50 }, alice: None,
            vertices: Vec::new(), faces: Vec::new(),
        };
        match mesh {
            Games => mesh_game::games(&mut model),
            Media => mesh_objects::media(&mut model),
            Storage => mesh_badges::storage(&mut model),
            Settings => mesh_objects::settings(&mut model),
            Xbox => mesh_badges::xbox(&mut model),
            Alice => model.alice = Some(alice_mesh::Relief::new()),
            Phone => mesh_objects::phone(&mut model),
            Android => mesh_objects::android(&mut model),
            Windows => mesh_objects::windows(&mut model),
            Camera => mesh_objects::camera(&mut model),
            NeoGeo => mesh_objects::neogeo(&mut model),
            Books => mesh_objects::books(&mut model),
            Vault => mesh_objects::vault(&mut model),
        }
        model
    }

    pub(super) fn draw(&self, screen: &mut Screen, cx:f32, cy:f32, size:f32, angle:f32) {
        #[cfg(feature = "joinet-j13")]
        if super::pvr::draw_cached(screen,self.mesh,cx,cy,size,angle) { return; }
        // Cache only stationary GPU meshes, not the animated selected tile. The
        // key includes viewport and exact geometry; a carousel slide invalidates it.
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
        self.draw_mesh(screen,cx,cy,size,angle,true);
    }

    fn draw_mesh(&self, screen: &mut Screen, cx:f32, cy:f32, size:f32, angle:f32, reuse_vertices: bool) {
        if let Some(alice)=&self.alice {alice.draw(screen,cx,cy,size,angle);return;}
        let xbox = matches!(self.mesh, HomeMesh::Xbox);
        let neogeo = matches!(self.mesh, HomeMesh::NeoGeo);
        // Keep the original badge face visible through the entire turn.
        let (s,c) = match self.mesh {
            HomeMesh::Xbox => (0., 1.),
            HomeMesh::NeoGeo => (0.85 * angle.sin()).sin_cos(),
            _ => (angle - 0.28).sin_cos(),
        };
        let pulse = if xbox { (0.5+0.5*(angle*1.4).cos()).powi(8)*0.32 } else { 0. };
        let rotate=|[x,y,z]:Point| {
            if xbox { return [x,y,z]; }
            let (x,z)=(c*x+s*z,c*z-s*x);
            if neogeo { return [x,y,z]; }
            [x,0.975*y+0.222*z,0.975*z-0.222*y]
        };
        let shade=|material:u32,diffuse:f32,highlight:f32| {
            let gloss=if xbox && material==0x0d110d {0.08} else {self.gloss};
            let rgb=blend(blend(0x111b2a,material,0.43+0.57*diffuse),0xfff7e8,gloss*highlight);
            if xbox && (material>>8 & 255)>90 { blend(rgb,0xadff57,pulse) } else { rgb }
        };
        let points:Vec<_>=self.vertices.iter().map(|vertex| {
            let [x,y,z]=rotate(vertex.position);
            let n=rotate(vertex.normal);
            let diffuse=(-0.42*n[0]-0.48*n[1]+0.76*n[2]).max(0.);
            let highlight=(-0.23*n[0]-0.28*n[1]+0.932*n[2]).clamp(0.,1.).powi(18);
            let projection=if neogeo {size / 32.} else {size/(32.-z*0.15)};
            Projected { xy:(cx+x*projection,cy+y*projection), z, normal_z:n[2], diffuse, highlight,
                        packed:Default::default() }
        }).collect();
        // Sort-free depth test on the GPU and on framebuffer fallback.
        // Face-centre sorting was wrong where cup/gear surfaces intersected.
        let mut depth=screen.gpu.is_none().then(||MeshDepth::bounded(points.iter().map(|p|p.xy),screen.width,screen.height));
        for face in self.faces.iter().filter(|face|face.indices.iter().any(|&i|points[i].normal_z>0.)) {
            let corners=face.indices.map(|i|&points[i]);
            let color=|p:&Projected| shade(face.material,p.diffuse,p.highlight);
            // Adjacent faces share up to six copies of a projected vertex.
            // Shade and encode only visible corners, once per material. A
            // different material at a seam must keep its own lighting.
            if let Some(gpu)=screen.gpu.as_mut().filter(|_|reuse_vertices) {
                for tri in [[0,1,2],[2,3,0]] {
                    let [a,b,c]=tri.map(|k|corners[k].xy);
                    let area=(b.0-a.0)*(c.1-a.1)-(b.1-a.1)*(c.0-a.0);
                    if !area.is_finite() || area.abs()<0.001 { continue; }
                    for k in tri {
                        let p=corners[k];
                        let pack=||super::Gpu::pack_model_vertex(p.xy,p.z,color(p),screen.width,screen.height);
                        let (material,bytes)=p.packed.get_or_init(||(face.material,pack()));
                        if *material==face.material {
                            gpu.vertices.extend_from_slice(bytes.as_flattened());
                        } else {
                            gpu.vertices.extend_from_slice(pack().as_flattened());
                        }
                    }
                }
                continue;
            }
            let xy=corners.map(|p|p.xy);
            let z=corners.map(|p|p.z);
            let lighting=corners.map(color);
            for tri in [[0,1,2],[2,3,0]] {
                screen.shaded_model_triangle(tri.map(|k|xy[k]),tri.map(|k|z[k]),
                    tri.map(|k|lighting[k]),depth.as_mut());
            }
        }
        if neogeo {
            // Project the complete transparent launcher artwork onto the front
            // of the beveled disc. Keep the logo itself out of the lighting pass.
            let uv = [[0.,0.],[1.,0.],[1.,1.],[0.,1.]];
            let points = uv.map(|[u,v]| {
                let [x,y,_] = rotate([(u-0.5)*25.6, (v-0.5)*25.6, 1.2]);
                (cx + x * size / 32., cy + y * size / 32.)
            });
            for tri in [[0,1,2],[2,3,0]] {
                artwork::NEOGEO.triangle(screen, tri.map(|i| points[i]), tri.map(|i| uv[i]));
            }
        }
    }
}

pub fn tile(screen: &mut Screen, model: &Model, bounds: (i32,i32,i32,i32), angle: f32,
            focus: f32, kind: Icon, label: &str, value: &str) {
    let (x,y,w,h)=bounds;
    let tint=match kind {
        Icon::Xbox => 0x65d923, Icon::Storage => 0xe99a50,
        Icon::Games | Icon::Phone => 0x81cf75,
        Icon::Media | Icon::Settings => 0xc6cbd0,
        Icon::Alice => 0xba9cf3, Icon::Camera => 0x84c8c3, _ => 0xbac0c5,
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
    #[test]
    fn mesh_rotation_smooths_uneven_submission_and_does_not_catch_up_after_sleep() {
        let mut spin = Spin::default();
        let mut angles = [0.; COUNT];
        let mut total = 0.;
        for i in 0..240 {
            let before = angles[0];
            spin.advance(&mut angles, Some(0), if i % 2 == 0 { 0.027 } else { 0.045 }, 0.3);
            let step = (angles[0] - before).rem_euclid(std::f32::consts::TAU);
            if i >= 40 {
                assert!((step - 0.045).abs() < 0.001);
                total += step;
            }
        }
        assert!((total - 9.0_f32).abs() < 0.01);
        let before = angles[0];
        spin.advance(&mut angles, Some(0), 5., 1.);
        assert!((angles[0] - before).abs() < 0.05);
        spin.advance(&mut angles, None, 0.01, 1.);
        assert_eq!(angles, [0.; COUNT]);
    }

    use super::*;
    #[test]
    fn shared_corners_preserve_exact_triangle_bytes_at_material_seams() {
        use super::super::{Gpu, shared_dashboard::HOME_MESHES};
        use std::{fs::File, sync::mpsc, time::Instant};
        let (frames, _incoming) = mpsc::sync_channel(1);
        let (_done, results) = mpsc::sync_channel(1);
        let gpu = Gpu { child:None, frames, results, in_flight:false, vertices:Vec::new(),
            #[cfg(feature="touch-dashboard")] app_pixels:None,
            #[cfg(feature="touch-dashboard")] pending_touch:None,
            #[cfg(feature="touch-dashboard")] app_texture:Vec::new() };
        let mut screen = Screen { file:File::open("/dev/null").unwrap(), mapped:None,
            width:1024, height:600, stride:4096, pixels:Vec::new(), gpu:Some(gpu), retiring:None,
            #[cfg(feature="touch-dashboard")] gpu_scanout_unconfirmed:false,
            gpu_failed:false, framebuffer_retry:Instant::now(), dashboard_ready:true,splash_valid:false,presented:false, light:false };
        for kind in HOME_MESHES {
            let model = Model::for_home(kind);
            for angle in [0., 0.28, 1.57, 3.7, 5.2] {
                let mut draw = |reuse| {
                    model.draw_mesh(&mut screen, 512., 281., 317., angle, reuse);
                    std::mem::take(&mut screen.gpu.as_mut().unwrap().vertices)
                };
                let reference = draw(false);
                assert!(!reference.is_empty(), "{kind:?}");
                assert!(reference == draw(true), "{kind:?}, angle {angle}");
            }
        }
    }

    #[test]
    fn intersecting_faces_choose_nearest_per_pixel_independent_of_submission_order() {
        use std::{fs::File,time::Instant};
        let mut screen=Screen{file:File::open("/dev/null").unwrap(),mapped:None,width:24,height:24,stride:96,
            pixels:vec![0;24*96],gpu:None,retiring:None,
            #[cfg(feature="touch-dashboard")] gpu_scanout_unconfirmed:false,
            gpu_failed:false,framebuffer_retry:Instant::now(),dashboard_ready:true,splash_valid:false,presented:false,light:false};
        let shape=[(1.,1.),(21.,1.),(1.,21.)];
        let draw=|screen:&mut Screen, order:[usize;2]| {
            let mut depth=MeshDepth::bounded(shape.into_iter(),screen.width,screen.height);
            for i in order {
                let (z,color)=[([-2.,4.,-2.],0xffffff),([0.,0.,0.],0x303840)][i];
                screen.shaded_model_triangle(shape,z,[color;3],Some(&mut depth));
            }
        };
        draw(&mut screen,[0,1]);
        let first=screen.pixels.clone();
        screen.pixels.fill(0);
        draw(&mut screen,[1,0]);
        assert_eq!(screen.pixels,first);
        let rgb=|x:usize,y:usize|u32::from_le_bytes(first[y*96+x*4..][..4].try_into().unwrap());
        assert_eq!(rgb(3,3),0x303840);
        assert_eq!(rgb(13,3),0xffffff);
        // Normal 2D UI layers can still paint over solid meshes.
        screen.rect(13,3,1,1,0x0098aa);
        assert_eq!(u32::from_le_bytes(screen.pixels[3*96+13*4..][..4].try_into().unwrap()),0x0098aa);
    }

    #[test]
    fn headset_uses_only_neutral_materials_and_bounded_mesh() {
        let headset=Model::for_home(HomeMesh::Media);
        assert!(headset.vertices.len()<1400);
        let materials=headset.faces.iter().map(|face|face.material).collect::<std::collections::HashSet<_>>();
        assert!(materials.iter().any(|&c| c >= 0xe0e0e0) && materials.iter().any(|&c| c <= 0x505050));
        for rgb in materials {
            let c=[rgb>>16,(rgb>>8)&255,rgb&255];
            assert!(c.iter().max().unwrap()-c.iter().min().unwrap()<=28);
        }
        assert!(headset.vertices.iter().all(|v|v.position.into_iter().chain(v.normal).all(f32::is_finite)));
    }

    #[test]
    fn carousel_models_fit_the_arm32_mesh_budget() {
        for kind in super::super::shared_dashboard::HOME_MESHES {
            let model = Model::for_home(kind);
            if matches!(kind, HomeMesh::Alice) { assert!(model.alice.is_some()); continue; }
            if matches!(kind, HomeMesh::Xbox) {
                // The original Xbox emblem has a denser spherical shell.
                assert_eq!(model.faces.len(), if cfg!(feature="touch-dashboard") {3792} else {7936});
            } else {
                assert!((120..=1200).contains(&model.faces.len()), "{kind:?}: {} faces", model.faces.len());
                assert!(model.vertices.len() <= 1700, "{kind:?}: {} vertices", model.vertices.len());
            }
            assert!(model.faces.iter().all(|face| face.indices.iter().all(|&i| i < model.vertices.len())));
            assert!(model.vertices.iter().all(|v| v.position.into_iter().chain(v.normal).all(f32::is_finite)));
            assert!(model.vertices.iter().all(|v| v.position[0].abs() < 17. && v.position[1].abs() < 16.5));
        }
    }

    #[test]
    fn each_home_object_has_a_shaded_and_distinct_rotating_silhouette() {
        use std::{collections::HashSet, fs::File, time::Instant};
        let mut screen=Screen{file:File::open("/dev/null").unwrap(),mapped:None,width:96,height:96,stride:384,
            pixels:vec![0;96*384],gpu:None,retiring:None,
            #[cfg(feature="touch-dashboard")] gpu_scanout_unconfirmed:false,
            gpu_failed:false,framebuffer_retry:Instant::now(),
            dashboard_ready:true,splash_valid:false,presented:false,light:false};
        let mut shapes=HashSet::new();
        let xbox=Model::for_home(HomeMesh::Xbox);
        xbox.draw(&mut screen,48.,48.,88.,0.);
        let lit=screen.pixels.clone();
        screen.pixels.fill(0);
        xbox.draw(&mut screen,48.,48.,88.,2.2);
        let mask=|pixels:&[u8]|pixels.chunks_exact(4).map(|p|p!=[0,0,0,0]).collect::<Vec<_>>();
        assert_eq!(mask(&lit),mask(&screen.pixels));
        assert_ne!(lit,screen.pixels);
        assert_eq!(offset(COUNT-1,0.,COUNT),-1.);
        assert_eq!(offset(0,(COUNT-1) as f32,COUNT),1.);
        for mesh in [HomeMesh::Games,HomeMesh::Media,HomeMesh::Storage,HomeMesh::Settings,HomeMesh::Alice,
                     HomeMesh::Phone,HomeMesh::Android,HomeMesh::Windows,HomeMesh::Camera,HomeMesh::NeoGeo,HomeMesh::Books,HomeMesh::Vault] {
            let model=Model::for_home(mesh);
            screen.pixels.fill(0);
            model.draw(&mut screen,48.,48.,88.,0.);
            let front=screen.pixels.clone();
            // The four Windows panes are intentionally flat-coloured; the
            // bevel still has shading, but has fewer unique colours.
            let shades=front.chunks_exact(4).collect::<HashSet<_>>().len();
            assert!(shades > if matches!(mesh, HomeMesh::Windows) { 24 } else { 90 }, "{mesh:?}: {shades} shades");
            assert!(shapes.insert(front.chunks_exact(4).map(|p|p!=[0,0,0,0]).collect::<Vec<_>>()));
            screen.pixels.fill(0);
            model.draw(&mut screen,48.,48.,88.,0.9);
            assert_ne!(screen.pixels,front);
        }
    }
}
