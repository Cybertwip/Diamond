// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The Alice artwork is texture-mapped onto a shallow, bevelled 3D relief.
// A small fixed mesh retains detail without generating a quad per texel.
use super::{blend, unit, Point, Screen};

pub const SIDE: usize = 128;
pub const RGBA: &[u8; SIDE * SIDE * 4] = include_bytes!("../../assets/ui/alice-icon.rgba");
const GRID: usize = 24;
const EXTENT: f32 = 26.;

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

fn point(uv: [f32; 2]) -> Vertex {
    let (px,py)=(uv[0]*2.-1.,uv[1]*2.-1.);
    Vertex {position:[px*EXTENT/2.,py*EXTENT/2.,1.1+1.1*(1.-0.48*(px*px+py*py))],
        normal:unit([px*0.082,py*0.082,1.]),uv}
}

impl Relief {
    pub fn new() -> Self {
        let mut mesh=Self{vertices:Vec::new(),faces:Vec::new()};
        for y in 0..=GRID {for x in 0..=GRID {mesh.vertices.push(point([x as f32/GRID as f32,y as f32/GRID as f32]));}}
        let occupied=|x:usize,y:usize| {
            let (x0,x1)=(x*SIDE/GRID,((x+1)*SIDE/GRID).min(SIDE-1));
            let (y0,y1)=(y*SIDE/GRID,((y+1)*SIDE/GRID).min(SIDE-1));
            (y0..=y1).any(|yy|(x0..=x1).any(|xx|texel(xx,yy)[3]>20))
        };
        for y in 0..GRID {for x in 0..GRID {
            if !occupied(x,y) {continue;}
            let a=y*(GRID+1)+x;
            let indices=[a,a+1,a+GRID+2,a+GRID+1];
            mesh.faces.push(Face{indices,color:0xffffff,textured:true});
        }}
        // Follow the actual alpha contour, not the coarse front mesh cells.
        // Otherwise gold grid bars protrude into the transparent background.
        const OUTLINE: usize = 64;
        for y in 0..OUTLINE {for x in 0..OUTLINE {
            let uv=[(x,y),(x+1,y),(x+1,y+1),(x,y+1)]
                .map(|(x,y)|[x as f32/OUTLINE as f32,y as f32/OUTLINE as f32]);
            let alpha=uv.map(|p|sample(p[0],p[1])[3]);
            let mut crossings=Vec::with_capacity(4);
            for (a,b) in [(0,1),(1,2),(2,3),(3,0)] {
                if (alpha[a]>=0.6)==(alpha[b]>=0.6) {continue;}
                let t=(0.6-alpha[a])/(alpha[b]-alpha[a]);
                crossings.push(std::array::from_fn(|i|uv[a][i]+t*(uv[b][i]-uv[a][i])));
            }
            for edge in crossings.chunks_exact(2) {
                let edge: &[[f32;2]] = edge;
                let midpoint=[(edge[0][0]+edge[1][0])*0.5,(edge[0][1]+edge[1][1])*0.5];
                let gradient=[sample(midpoint[0]-0.005,midpoint[1])[3]-sample(midpoint[0]+0.005,midpoint[1])[3],
                    sample(midpoint[0],midpoint[1]-0.005)[3]-sample(midpoint[0],midpoint[1]+0.005)[3],0.04];
                let first=mesh.vertices.len();
                for (index,back) in [(0,true),(1,true),(1,false),(0,false)] {
                    let mut vertex=point(edge[index]);
                    vertex.position[0]*=0.995;vertex.position[1]*=0.995;
                    vertex.position[2]=if back {0.45}else{vertex.position[2]-0.12};
                    vertex.normal=unit(gradient);
                    mesh.vertices.push(vertex);
                }
                mesh.faces.push(Face{indices:[first,first+1,first+2,first+3],color:0x6d5127,textured:false});
            }
        }}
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
        assert!(mesh.faces.len()>200 && mesh.faces.len()<2000);
        assert!(mesh.vertices.len()<6500);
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
