// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The original Alice illustration sits behind glass in a sculpted 3D comms badge.
use super::{blend, Point, Screen};

pub const SIDE: usize = 128;
pub const RGBA: &[u8; SIDE * SIDE * 4] = include_bytes!("../../assets/ui/alice-icon.rgba");

#[derive(Clone, Copy)]
struct Vertex { position: Point, normal: Point, uv: [f32; 2] }
struct Face { indices: [usize; 4], color: u32, textured: bool }
pub struct Relief { vertices: Vec<Vertex>, faces: Vec<Face> }

fn texel(x: usize, y: usize) -> [u8; 4] {
    RGBA[(y.min(SIDE-1)*SIDE+x.min(SIDE-1))*4..][..4].try_into().unwrap()
}

fn sample(u: f32, v: f32) -> [f32; 4] {
    // GLES normalized-coordinate bilinear sampling at texel centres.
    let x=(u*SIDE as f32-0.5).clamp(0.,(SIDE-1) as f32);
    let y=(v*SIDE as f32-0.5).clamp(0.,(SIDE-1) as f32);
    let (ix,iy)=(x as usize,y as usize);
    let (fx,fy)=(x-ix as f32,y-iy as f32);
    let p=[texel(ix,iy),texel(ix+1,iy),texel(ix,iy+1),texel(ix+1,iy+1)];
    std::array::from_fn(|i| ((p[0][i] as f32*(1.-fx)+p[1][i] as f32*fx)*(1.-fy)
        +(p[2][i] as f32*(1.-fx)+p[3][i] as f32*fx)*fy)/255.)
}

impl Relief {
    pub fn new() -> Self {
        use std::f32::consts::TAU;

        let mut mesh = Self { vertices: Vec::new(), faces: Vec::new() };
        let sectors = if cfg!(feature = "alcatel-9006w") { 40 } else { 56 };
        // Six-band housing: collect clear silhouette highlights rather than
        // tessellating the alpha outline into thousands of little ledges.
        let profile = [
            (0., -2.7, -1., 0x161920), (12.65, -2.7, -0.86, 0x252b33),
            (13.7, -1.55, -0.52, 0x424857), (14.35, 0.3, 0., 0x646c7a),
            (14.35, 1.2, 0.26, 0xbabdc9), (13.8, 2.55, 0.72, 0xe1e1e8),
            (12.55, 3.0, 0.98, 0x9e8cb9), (11.85, 2.6, 0.77, 0x595477),
            (11.42, 1.9, 0.82, 0x23223a), (0., 1.9, 1., 0x181927),
        ];
        for (radius, z, nz, _) in profile {
            for i in 0..sectors {
                let (sin, cos) = (TAU * i as f32 / sectors as f32).sin_cos();
                let radial = (1.0f32 - nz * nz).sqrt();
                mesh.vertices.push(Vertex { position: [radius * cos, radius * sin, z],
                    normal: [radial * cos, radial * sin, nz], uv: [0.; 2] });
            }
        }
        for r in 0..profile.len() - 1 {
            for i in 0..sectors {
                let a = r * sectors + i;
                let b = r * sectors + (i + 1) % sectors;
                // Green index marks are material on the bevel, not a second
                // piece of mesh on an identical plane.
                let accent = r == 5 && (i == 0 || i == sectors / 2 || i == (3 * sectors) / 4);
                mesh.faces.push(Face { indices: [a, b, b + sectors, a + sectors],
                    color: if accent { 0x79cb79 } else { profile[r + 1].3 }, textured: false });
            }
        }

        // A single UV-mapped circular face. It is inset under the metal lip
        // but separated from the opaque well so that alpha reveals the well.
        let center = mesh.vertices.len();
        mesh.vertices.push(Vertex { position: [0., 0., 2.12], normal: [0., 0., 1.], uv: [0.5, 0.5] });
        for i in 0..sectors {
            let (sin, cos) = (TAU * i as f32 / sectors as f32).sin_cos();
            mesh.vertices.push(Vertex { position: [11.4 * cos, 11.4 * sin, 2.12],
                normal: [0., 0., 1.], uv: [0.5 + 0.58 * cos, 0.5 + 0.58 * sin] });
        }
        for i in 0..sectors {
            let a = center + 1 + i;
            let b = center + 1 + (i + 1) % sectors;
            mesh.faces.push(Face { indices: [center, a, b, center], color: 0xffffff, textured: true });
        }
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
        faces.sort_unstable_by(|a,b|a.0.total_cmp(&b.0));
        for (_,face) in faces {
            for tri in [[0,1,2],[2,3,0]] {
                let indices=tri.map(|i|face.indices[i]);
                let xy=indices.map(|i|points[i].0);
                let light=indices.map(|i|points[i].3);
                if face.textured {
                    triangle(screen,xy,indices.map(|i|points[i].4),light);
                } else {
                    screen.shaded_triangle(xy,light.map(|l|blend(0x24191a,face.color,l)));
                }
            }
        }
    }
}

fn triangle(screen:&mut Screen,p:[(f32,f32);3],uv:[[f32;2];3],light:[f32;3]) {
    if let Some(gpu)=&mut screen.gpu {
        for i in 0..3 {
            let gray=(light[i].clamp(0.,1.)*255.).round() as u32;
            gpu.vertex(p[i],gray*0x010101,(2.+uv[i][0],uv[i][1]),1.,screen.width,screen.height);
        }
        return;
    }
    let[a,b,c]=p;let area=(b.0-a.0)*(c.1-a.1)-(b.1-a.1)*(c.0-a.0);
    if area.abs()<0.001{return;}
    let top_left=|(a,b):((f32,f32),(f32,f32))| {
        let (a,b)=if area>0. {(a,b)}else{(b,a)};
        b.1<a.1 || (b.1==a.1 && b.0>a.0)
    };
    let inclusive=[(b,c),(c,a),(a,b)].map(top_left);
    let left=a.0.min(b.0).min(c.0).floor().max(0.) as i32;
    let right=a.0.max(b.0).max(c.0).ceil().min(screen.width as f32) as i32;
    let top=a.1.min(b.1).min(c.1).floor().max(0.) as i32;
    let bottom=a.1.max(b.1).max(c.1).ceil().min(screen.height as f32) as i32;
    for y in top..bottom {for x in left..right {
        let (dx,dy)=(x as f32+0.5-a.0,y as f32+0.5-a.1);
        let v=(dx*(c.1-a.1)-dy*(c.0-a.0))/area;
        let w=((b.0-a.0)*dy-(b.1-a.1)*dx)/area;let u=1.-v-w;
        // One owner per shared edge, matching the GLES top-left coverage rule.
        // Double blending is visible on translucent artwork along mesh seams.
        if ![u,v,w].into_iter().zip(inclusive).all(|(weight,edge)|weight>0. || (weight==0. && edge)){continue;}
        let tex=sample(uv[0][0]*u+uv[1][0]*v+uv[2][0]*w,uv[0][1]*u+uv[1][1]*v+uv[2][1]*w);
        if tex[3]<=0.{continue;}
        let shade=light[0]*u+light[1]*v+light[2]*w;
        let c=tex[..3].iter().fold(0u32,|rgb,value|(rgb<<8)|((value*shade*255.).clamp(0.,255.).round() as u32));
        screen.blend_pixel(x,y,c,tex[3]);
    }}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn texture_keeps_transparency_color_and_bounded_mesh_cost() {
        assert_eq!(RGBA.len(),SIDE*SIDE*4);
        let opaque=RGBA.chunks_exact(4).filter(|p|p[3]>240).count();
        let transparent=RGBA.chunks_exact(4).filter(|p|p[3]==0).count();
        assert!(opaque>SIDE*SIDE/3 && transparent>SIDE*SIDE/10);
        assert!(RGBA.chunks_exact(4).any(|p|p[0] as u16>p[1] as u16+p[1].min(30) as u16 && p[2]>120));
        let mesh=Relief::new();
        assert!((350..600).contains(&mesh.faces.len()));
        assert!(mesh.vertices.len()<650);
        assert!(mesh.faces.iter().any(|f|!f.textured));
        assert!(mesh.vertices.iter().all(|v|v.position.iter().all(|x|x.is_finite())));
    }
    #[test]
    fn bilinear_sampling_preserves_texel_centres_and_clamps_edges() {
        for (x,y) in [(0,0),(40,54),(127,127)] {
            let actual=sample((x as f32+0.5)/SIDE as f32,(y as f32+0.5)/SIDE as f32);
            for (a,b) in actual.into_iter().zip(texel(x,y)) {assert!((a-b as f32/255.).abs()<0.00001);}
        }
        assert_eq!(sample(-1.,-1.),sample(0.,0.));
        assert_eq!(sample(2.,2.),sample(1.,1.));
    }
}
