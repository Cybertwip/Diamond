// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// White folded paper and a raised Alice artwork seal for the shared home carousel.
use super::{blend, Point, Screen};

use super::artwork::ALICE;

#[derive(Clone, Copy)]
struct Vertex { position: Point, normal: Point, uv: [f32; 2] }
struct Face { indices: [usize; 4], color: u32, textured: bool, layer: u8 }
pub struct Relief { vertices: Vec<Vertex>, faces: Vec<Face> }

const PAPER: u8 = 0;
const FOLDS: u8 = 1;
const SEAL: u8 = 2;
const ARTWORK: u8 = 3;
const SEAL_CENTRE: f32 = 1.2;
const ART_HALF: f32 = 4.65;

fn normalized([x, y, z]: Point) -> Point {
    let length = (x*x + y*y + z*z).sqrt();
    [x/length, y/length, z/length]
}

fn panel_normal([a, b, c]: [Point; 3]) -> Point {
    let [x, y, z] = std::array::from_fn(|i| b[i] - a[i]);
    let [u, v, w] = std::array::from_fn(|i| c[i] - a[i]);
    normalized([y*w - z*v, z*u - x*w, x*v - y*u])
}

fn paper_outline(w: f32, h: f32, corner: f32, z: f32) -> [Point; 8] {
    [[-w+corner, -h, z], [w-corner, -h, z], [w, -h+corner, z], [w, h-corner, z],
     [w-corner, h, z], [-w+corner, h, z], [-w, h-corner, z], [-w, -h+corner, z]]
}

impl Relief {
    fn flat_face(&mut self, points: [Point; 4], normal: Point, color: u32, layer: u8) {
        let first = self.vertices.len();
        self.vertices.extend(points.map(|position| Vertex { position, normal, uv: [0.; 2] }));
        self.faces.push(Face { indices: [first, first+1, first+2, first+3],
                               color, textured: false, layer });
    }

    fn paper(&mut self) {
        let back = paper_outline(14.7, 9.3, 1.2, -1.45);
        let rim = paper_outline(15.45, 10.05, 1.55, -0.55);
        let lip = paper_outline(15.45, 10.05, 1.55, 0.62);
        let front = paper_outline(14.68, 9.28, 1.15, 1.37);
        let hub = [0., SEAL_CENTRE, 1.63];
        // Darker card stock on the edge, bright paper catching light at the bevel.
        for (lower, upper, color) in [(back, rim, 0xc6cad4), (rim, lip, 0xdce1eb),
                                      (lip, front, 0xffffff)] {
            for i in 0..front.len() {
                let j = (i+1) % front.len();
                let points = [lower[i], lower[j], upper[j], upper[i]];
                let normal = panel_normal([points[0], points[1], points[2]]);
                self.flat_face(points, normal, color, PAPER);
            }
        }
        let back_centre = [0., 0., back[0][2]];
        for i in 0..back.len() {
            let j = (i+1) % back.len();
            self.flat_face([back_centre, back[j], back[i], back_centre],
                           [0.,0.,-1.], 0xe4e7ef, PAPER);
        }
        // These facets share their edges: there is no second copy of the
        // envelope front under the folded top and pocket.
        let tones = [0xfffefa, 0xf0f2f7, 0xe6eaf2, 0xeaeef5, 0xf9faff, 0xf1f3f7, 0xeff1f7, 0xf6f7fc];
        for i in 0..front.len() {
            let j = (i+1) % front.len();
            let normal = panel_normal([hub, front[i], front[j]]);
            self.flat_face([hub, front[i], front[j], hub], normal, tones[i], PAPER);
        }
        // Slightly raised pressed creases trace the flap's V and the pocket's
        // diagonals. They end beneath the seal and short of the outer bevel.
        for (i, width, color) in [(0, 0.34, 0xcacdd7), (1, 0.34, 0xcacdd7),
                                   (4, 0.22, 0xd5dae6), (5, 0.22, 0xd5dae6)] {
            let outer = front[i];
            let inner = std::array::from_fn(|n| hub[n] + (outer[n]-hub[n])*0.23);
            let outer = std::array::from_fn(|n| hub[n] + (outer[n]-hub[n])*0.96);
            let [dx,dy,_] = normalized([outer[0]-hub[0], outer[1]-hub[1], 0.]);
            let offset = |p: Point, side| [p[0] - dy*width*side, p[1] + dx*width*side, p[2] + 0.09];
            self.flat_face([offset(inner, -1.), offset(outer, -0.48), offset(outer, 0.48),
                            offset(inner, 1.)], [0.,0.,1.], color, FOLDS);
        }
    }

    fn seal(&mut self) {
        use std::f32::consts::TAU;
        const STEPS: usize = 40;
        // A modest irregular wax rim, well inside the envelope silhouette.
        // All rings have a real change in depth or radius; no coplanar decals.
        let profile = [(5.82, 1.58, 0.0, 0x92779b), (6.01, 2.02, 0.50, 0xa886ae),
                       (5.76, 2.52, 0.80, 0xd6b4d7), (5.46, 2.66, 0.97, 0xe5c9e4),
                       (5.22, 2.57, 0.94, 0xb695be)];
        let first = self.vertices.len();
        for (radius, z, nz, _) in profile {
            for i in 0..STEPS {
                let t = TAU*i as f32/STEPS as f32;
                let (sn, cs) = t.sin_cos();
                let radius = radius*(1. + 0.022*(5.*t).cos() + 0.014*(7.*t+0.3).sin());
                let radial = (1.0f32 - nz*nz).sqrt();
                self.vertices.push(Vertex { position: [radius*cs, SEAL_CENTRE+radius*sn, z],
                    normal: [radial*cs, radial*sn, nz], uv: [0.;2] });
            }
        }
        for row in 0..profile.len()-1 {
            for i in 0..STEPS {
                let a = first + row*STEPS + i;
                let b = first + row*STEPS + (i+1)%STEPS;
                self.faces.push(Face { indices: [a,b,b+STEPS,a+STEPS], color: profile[row].3,
                                       textured: false, layer: SEAL });
            }
        }
        let centre = self.vertices.len();
        self.vertices.push(Vertex { position: [0.,SEAL_CENTRE,2.57],
                                    normal: [0.,0.,1.], uv: [0.;2] });
        let well = first + (profile.len()-1)*STEPS;
        for i in 0..STEPS {
            self.faces.push(Face { indices: [centre,well+i,well+(i+1)%STEPS,centre],
                                   color: 0xc4aac9, textured: false, layer: SEAL });
        }

        // Keep the complete source image, including its alpha. The square is a
        // separated artwork plane; transparent corners reveal wax or paper.
        let art = self.vertices.len();
        for uv in [[0.,0.],[1.,0.],[1.,1.],[0.,1.]] {
            self.vertices.push(Vertex { position: [(uv[0]*2.-1.)*ART_HALF,
                SEAL_CENTRE+(uv[1]*2.-1.)*ART_HALF, 2.71], normal: [0.,0.,1.], uv });
        }
        self.faces.push(Face { indices: [art,art+1,art+2,art+3], color: 0xffffff,
                               textured: true, layer: ARTWORK });
    }

    pub fn new() -> Self {
        let mut mesh = Self { vertices: Vec::new(), faces: Vec::new() };
        mesh.paper();
        mesh.seal();
        mesh
    }

    pub fn draw(&self,screen:&mut Screen,cx:f32,cy:f32,size:f32,phase:f32) {
        let (s,c)=(0.15*phase.sin()).sin_cos();
        let rotate=|[x,y,z]:Point| {
            let(x,z)=(c*x+s*z,c*z-s*x);
            [x,0.995*y+0.1*z,0.995*z-0.1*y]
        };
        let points:Vec<_>=self.vertices.iter().map(|v| {
            let p=rotate(v.position);let n=rotate(v.normal);
            let light=(0.78+0.22*(-0.23*n[0]-0.28*n[1]+0.932*n[2]).max(0.)).min(1.);
            let projection=size/(32.-p[2]*0.15);
            ((cx+p[0]*projection,cy+p[1]*projection),p[2],n[2],light,v.uv)
        }).collect();
        let mut faces:Vec<_>=self.faces.iter().filter(|f|f.indices.iter().any(|&i|points[i].2>0.))
            .map(|f|(f.indices.iter().map(|&i|points[i].1).sum::<f32>(),f)).collect();
        // Folds, wax and artwork must stay above the paper even when the
        // tilt pushes a nearby envelope corner toward the camera.
        faces.sort_unstable_by(|a,b|a.1.layer.cmp(&b.1.layer).then_with(||a.0.total_cmp(&b.0)));
        for (_,face) in faces {
            for tri in [[0,1,2],[2,3,0]] {
                let indices=tri.map(|i|face.indices[i]);
                let xy=indices.map(|i|points[i].0);
                let light=indices.map(|i|points[i].3);
                if face.textured {
                    ALICE.triangle(screen,xy,indices.map(|i|points[i].4));
                } else {
                    screen.shaded_triangle(xy,light.map(|l|blend(0x24191a,face.color,l)));
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn texture_keeps_transparency_color_and_bounded_mesh_cost() {
        let rgba = ALICE.rgba;
        let side = ALICE.side;
        let opaque=rgba.chunks_exact(4).filter(|p|p[3]>240).count();
        let transparent=rgba.chunks_exact(4).filter(|p|p[3]==0).count();
        assert!(opaque>side*side/3 && transparent>side*side/10);
        assert!(rgba.chunks_exact(4).any(|p|p[0] as u16>p[1] as u16+p[1].min(30) as u16 && p[2]>120));
        let mesh=Relief::new();
        assert!(mesh.faces.len()<=280);
        assert!(mesh.vertices.len()<400);
        assert_eq!(mesh.faces.iter().filter(|f|f.textured).count(), 1);
        assert_eq!(mesh.faces.iter().filter(|f|f.layer == FOLDS).count(), 4);
        let artwork=mesh.faces.iter().find(|f|f.textured).unwrap();
        assert_eq!(artwork.layer, ARTWORK);
        assert_eq!(artwork.indices.map(|i|mesh.vertices[i].uv),[[0.,0.],[1.,0.],[1.,1.],[0.,1.]]);
        let half_width=mesh.vertices.iter().map(|v|v.position[0].abs()).fold(0.,f32::max);
        let artwork_half_width=artwork.indices.iter().map(|&i|mesh.vertices[i].position[0].abs()).fold(0.,f32::max);
        assert!(artwork_half_width < half_width*0.35);
        assert!(mesh.vertices.iter().all(|v|v.position.iter().all(|x|x.is_finite())));
    }
    #[test]
    fn envelope_front_bevels_all_face_outward_and_toward_the_viewer() {
        let mesh=Relief::new();
        let bevels: Vec<_> = mesh.faces.iter().filter(|f|f.layer == PAPER && f.color == 0xffffff).collect();
        assert_eq!(bevels.len(),8);
        for bevel in bevels {
            let v=mesh.vertices[bevel.indices[0]];
            assert!(v.normal[2]>0.);
            assert!(v.position[0]*v.normal[0]+v.position[1]*v.normal[1]>0.);
        }
    }
}
