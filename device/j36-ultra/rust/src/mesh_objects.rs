// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later

//! Original low-poly dashboard props in the Carbon Black / Robot White family.
use super::{unit, Face, Model, Point, Vertex};
use std::f32::consts::{PI, TAU};

const CARBON: u32 = 0x262d31;
const BLACK: u32 = 0x12191c;
const GRAPHITE: u32 = 0x495258;
const STEEL: u32 = 0x87959f;
const WHITE: u32 = 0xe2e8ea;
const BRIGHT: u32 = 0xf3f5f5;
const GREEN: u32 = 0x69d735;
const GREEN_DARK: u32 = 0x2a702c;

// XY outlines are convex and clockwise in screen coordinates. Match the
// renderer's quads: build two fan triangles per cap quad without overlapping.
fn cap(m: &mut Model, first: usize, n: usize, center: Point, normal: Point, color: u32) {
    let core=m.vertices.len();
    m.vertices.push(Vertex { position: center, normal, color });
    for j in (0..n).step_by(2) {
        m.faces.push(Face {indices: [core, first+j, first+(j+1)%n, first+(j+2)%n], material: color});
    }
}

fn rounded(w: f32, h: f32, r: f32) -> Vec<[f32;2]> {
    let mut outline=Vec::with_capacity(16);
    for (i,[x,y]) in [[w-r,h-r],[-w+r,h-r],[-w+r,-h+r],[w-r,-h+r]].into_iter().enumerate() {
        for j in 0..=3 {
            let (s,c)=((i as f32+j as f32/3.)*PI/2.).sin_cos();
            outline.push([x+r*c,y+r*s]);
        }
    }
    outline
}

fn slab(m: &mut Model, outline: &[[f32;2]], center: Point, depth: f32, bevel: f32, colors: [u32;3]) {
    let n=outline.len();
    let first=m.vertices.len();
    let extent=outline.iter().fold([0_f32;2],|[x,y],p|[x.max(p[0].abs()),y.max(p[1].abs())]);
    for (row,(scale,z,nz)) in [(bevel,-depth,-0.72),(0.,-depth+bevel,0.),
                             (0.,depth-bevel,0.),(bevel,depth,0.72)].into_iter().enumerate() {
        for i in 0..n {
            let p=outline[i];
            let a=outline[(i+n-1)%n];
            let b=outline[(i+1)%n];
            let dir=unit([b[1]-a[1],a[0]-b[0],0.]);
            m.vertices.push(Vertex {
                position: [center[0]+p[0]*(1.-scale/extent[0]), center[1]+p[1]*(1.-scale/extent[1]), center[2]+z],
                normal: unit([dir[0], dir[1], nz]),
                color: if row>=2 {colors[1]} else {colors[0]},
            });
        }
    }
    for ring in 0..3 {
        for i in 0..n {
            let a=first+ring*n+i;
            let b=first+ring*n+(i+1)%n;
            m.faces.push(Face {indices: [a,b,b+n,a+n], material: colors[usize::from(ring==2)]});
        }
    }
    // Cap rim vertices differ in normals from the bevel; keep the panel flat
    // and the highlights on the curved sidewalls.
    for (front,ring) in [(false,first),(true,first+3*n)] {
        let normal=[0.,0.,if front {1.} else {-1.}];
        let edge=m.vertices.len();
        let z=m.vertices[ring].position[2];
        for i in 0..n {
            m.vertices.push(Vertex {position: m.vertices[ring+i].position, normal, color: colors[2]});
        }
        cap(m,edge,n,[center[0],center[1],z],normal,colors[2]);
    }
}

fn panel(m: &mut Model, center: Point, dims: [f32;3], fillet: f32, colors: [u32;3]) {
    let [w,h,d]=dims;
    slab(m,&rounded(w,h,fillet),center,d,(d*0.54).min(fillet*0.57),colors);
}

// One continuous surface from the lens/cup/dial sidewall into its face.
// Angles and offsets are measured in the prop's local coordinate system.
fn disc(m: &mut Model, center: Point, sectors: usize, profile: &[(f32,f32,f32,u32)]) {
    let top=profile.len()-1;
    m.surface(sectors,top,|u,v| {
        let (s,c)=(TAU*u).sin_cos();
        let (r,z,nz,color)=profile[(v*top as f32).round() as usize];
        let span=(1.-nz*nz).sqrt();
        Vertex {position:[center[0]+r*c,center[1]+r*s,center[2]+z],normal:[span*c,span*s,nz],color}
    });
}

pub(super) fn vault(m: &mut Model) {
    // Brushed shackle, beveled enamel body and a recessed touch target.
    m.tube(34, 0xc7d5df, 1.55, |t| {
        let a=(t-0.2)/0.6;
        if a<0. {[-6.,-6.-a*12.,0.]}
        else if a>1. {[6.,-6.+(a-1.)*12.,0.]}
        else {[-6.*(PI*a).cos(),-6.-6.*(PI*a).sin(),0.]}
    });
    panel(m,[0.,4.,0.],[10.6,8.,3.6],2.5,[0x10302d,0x53d6ad,0x097359]);
    panel(m,[0.,4.,3.58],[9.7,7.1,0.34],1.86,[0x12423c,0x29937a,0x105348]);
    disc(m,[0.,3.9,3.9],32,&[
        (4.9,0.,0.,CARBON),(4.7,0.56,0.7,0x79efce),(4.2,0.72,1.,0xb6ffe2),
        (3.8,0.46,0.65,0x176053),(3.6,0.28,1.,BLACK),(0.,0.28,1.,CARBON)]);
    disc(m,[0.,3.1,4.24],24,&[(1.5,0.,0.,GREEN_DARK),(1.35,0.16,1.,0x99ffdb),(0.,0.16,1.,0x99ffdb)]);
    panel(m,[0.,5.1,4.31],[0.56,1.45,0.12],0.33,[GREEN_DARK,0x78ddbc,0x99ffdb]);
}

pub(super) fn books(m: &mut Model) {
    let leather=[0x3b211c,0xb76845,0x8b432d];
    let gilt=[0x926638,0xffdb90,0xe7ad56];
    panel(m,[0.,0.,-2.9],[9.,11.35,0.65],1.1,leather);
    panel(m,[0.,0.,0.],[8.45,10.9,2.42],0.74,[0xac9279,0xe1cdad,0xffebc5]);
    panel(m,[0.,0.,2.8],[9.,11.35,0.65],1.1,leather);
    panel(m,[-7.9,0.,0.],[1.4,11.35,3.6],1.04,leather);
    for y in [-8.,-6.5,6.5,8.] {
        panel(m,[-7.9,y,0.],[1.5,0.3,3.78],0.2,gilt);
    }
    for y in [-7.8,7.8] {
        panel(m,[1.,y,3.48],[5.2,0.18,0.15],0.12,gilt);
    }
    slab(m,&[[0.,4.8],[-4.5,0.],[0.,-4.8],[4.5,0.]],[1.,0.,3.55],0.25,0.17,gilt);
    panel(m,[4.1,10.4,0.5],[1.4,2.5,0.28],0.18,[0x113632,0x40978a,0x28796f]);
}

pub(super) fn neogeo(m: &mut Model) {
    // Only the rim needs geometry. The face uses the app's launcher texture.
    disc(m, [0.,0.,0.], 64, &[
        (0.,-1.2,-1.,BLACK),(11.3,-1.2,-1.,GRAPHITE),(11.65,-0.85,-0.3,STEEL),
        (11.65,0.85,0.3,CARBON),(11.4,1.2,1.,BLACK),(0.,1.2,1.,BLACK),
    ]);
}

pub(super) fn camera(m: &mut Model) {
    // The asymmetric top plate and right grip read as an action camera before
    // details appear. The glass and bezel form a single spun lens assembly.
    let body=[[12.9,6.7],[11.,8.3],[-10.5,8.3],[-13.,6.2],
              [-13.,-5.6],[-11.4,-7.5],[10.7,-7.5],[12.9,-5.7]];
    slab(m,&body,[0.,0.1,-0.6],3.85,1.25,[BLACK,STEEL,CARBON]);
    let housing=[[12.65,6.0],[10.5,7.4],[-10.4,7.4],[-12.,5.8],
                 [-12.,-5.2],[-10.7,-6.7],[10.2,-6.7],[12.65,-5.2]];
    slab(m,&housing,[0.,0.1,3.15],0.7,0.41,[GRAPHITE,STEEL,0xadb5b8]);
    panel(m,[6.8,-7.2,-0.2],[3.4,1.65,2.6],0.75,[CARBON,STEEL,GRAPHITE]);
    panel(m,[8.1,0.55,4.15],[3.5,5.45,0.72],0.92,[BLACK,GRAPHITE,CARBON]);
    panel(m,[8.1,-2.8,4.91],[1.5,0.53,0.13],0.43,[CARBON,GREEN,GREEN]);
    let lens=[
        (5.45,-0.3,-0.6,BLACK),(6.2,0.3,0.0,CARBON),(6.3,1.16,0.22,STEEL),
        (5.83,1.66,0.95,STEEL),(5.25,1.72,1.,WHITE),(5.03,1.89,0.65,BLACK),
        (4.62,2.24,0.78,GRAPHITE),(4.13,2.05,0.58,0x244c4e),
        (3.61,2.40,0.46,0x406f67),(2.95,2.56,0.78,0x21423e),
        (2.54,2.65,0.94,0x102624),(1.1,2.80,0.99,0x315a49),(0.,2.84,1.,0x294335),
    ];
    disc(m,[-4.,0.65,3.65],36,&lens);
}

pub(super) fn phone(m: &mut Model) {
    // A blank lit screen and one Diamond mark. The thin glass sits above
    // the frame; the colored facets share edges without overlapping.
    panel(m,[0.,0.,0.],[7.7,14.0,1.47],2.18,[BLACK,STEEL,GRAPHITE]);
    panel(m,[0.,0.,1.59],[7.05,13.33,0.23],1.93,[GRAPHITE,0x82ac9f,0xddfff4]);
    const POINTS: [[f32;2]; 5] = [[0.,-4.0],[3.55,0.],[0.,4.0],[-3.55,0.],[0.,0.]];
    for (a,b,color) in [(0,1,0x43a950),(1,2,0x176943),(2,3,0x267e4a),(3,0,0x69ce60)] {
        let first=m.vertices.len();
        for p in [POINTS[4],POINTS[a],POINTS[b]] {
            m.vertices.push(Vertex {position:[p[0],p[1],1.85],normal:[0.,0.,1.],color});
        }
        m.faces.push(Face {indices:[first,first+1,first+2,first],material:color});
    }
}

pub(super) fn media(m: &mut Model) {
    // Robot White Xbox-style headset. The one-piece band has a shaded liner
    // in the same topology; each earcap has a captive metal dial.
    m.surface(14,25,|u,v| {
        let (s,c)=(PI*v).sin_cos();
        let (rv,ru)=(TAU*u).sin_cos();
        let shape=1.0+0.31*s;
        let normal=unit([c*ru/shape,-s*ru/shape,rv/1.55]);
        let color=if ru< -0.42 {GRAPHITE} else if ru<0.18 {STEEL} else {BRIGHT};
        Vertex {position:[10.35*c+c*ru*shape,1.2-14.3*s-s*ru*shape,0.35+1.55*rv],
                normal,color}
    });
    let profile=[
        (0.,-2.55,-1.,CARBON),(0.68,-2.53,-0.83,CARBON),(0.89,-2.25,-0.54,GRAPHITE),
        (1.,-1.57,-0.26,GRAPHITE),(1.,-0.49,0.,BLACK),(1.01,0.22,0.14,STEEL),
        (1.02,0.84,0.24,WHITE),(0.97,1.68,0.48,BRIGHT),(0.89,2.22,0.72,WHITE),
        (0.77,2.48,0.94,STEEL),(0.64,2.58,0.86,WHITE),(0.50,2.70,0.97,BRIGHT),
        (0.,2.72,1.,WHITE),
    ];
    for side in [-1.,1.] {
        m.surface(24,profile.len()-1,|u,v| {
            let i=(v*(profile.len()-1) as f32).round() as usize;
            let (r,z,nz,color):(f32,f32,f32,u32)=profile[i];
            let (s,c)=(TAU*u).sin_cos();
            let rnorm=(1.-nz*nz).sqrt();
            let axis=[side*0.80,0.,0.60];
            let tangent=[side* -0.60,0.,0.80];
            let normal=unit([axis[0]*nz+tangent[0]*rnorm*c/0.73,rnorm*s,
                             axis[2]*nz+tangent[2]*rnorm*c/0.73]);
            Vertex {position:[side*8.85+axis[0]*z+tangent[0]*r*3.86*c,4.87+5.87*r*s,
                              0.46+axis[2]*z+tangent[2]*r*3.86*c],normal,color}
        });
    }
    // Front-facing, compact mic boom on the left cup and rounded white capsule.
    m.tube(13,GRAPHITE,0.48,|t|[-8.6+7.15*t,7.2+5.43*t-0.53*(PI*t).sin(),2.6+2.2*t]);
    panel(m,[-0.92,12.65,4.82],[1.22,0.65,0.59],0.5,[GRAPHITE,STEEL,WHITE]);
}

pub(super) fn settings(m: &mut Model) {
    // Eight chamfered lugs, an open inner bevel and a stepped center. The
    // outside contour has real tooth flats instead of a sinusoidal edge.
    let profile=[(0.46,-3.0,-1.,BLACK),(0.94,-3.0,-1.,CARBON),(1.,-2.33,-0.75,GRAPHITE),
                 (1.,2.15,0.20,GRAPHITE),(0.95,3.04,0.86,STEEL),(0.59,3.04,1.,WHITE),
                 (0.51,3.57,0.70,STEEL),(0.42,3.31,0.84,CARBON),(0.42,-2.68,-0.34,BLACK),
                 (0.46,-3.0,-1.,BLACK)];
    m.surface(64,profile.len()-1,|u,v| {
        let a=TAU*u+PI/16.;
        let (s,c)=a.sin_cos();
        let k=(u*64.).round() as usize;
        let l=[0.,0.,1.45,2.18,2.18,1.45,0.,0.][k%8];
        let (r,z,nz,mut color):(f32,f32,f32,u32)=profile[(v*(profile.len()-1) as f32).round() as usize];
        if (4.35..4.85).contains(&a) && z>2.8 && r>0.8 {color=GREEN;}
        let radius=12.0*r+(r-0.52).max(0.)*2.1*l;
        let radial=(1.-nz*nz).sqrt();
        Vertex {position:[radius*c,radius*s,z],normal:[radial*c,radial*s,nz],color}
    });
    disc(m,[0.,0.,0.],28,&[
        (3.90,-1.05,-0.65,BLACK),(4.48,0.24,0.,CARBON),(4.52,1.59,0.49,GRAPHITE),
        (4.02,2.43,0.93,STEEL),(3.66,2.54,1.,CARBON),(0.,2.54,1.,CARBON),
    ]);
    panel(m,[0.,-1.28,2.66],[0.54,1.91,0.37],0.38,[GREEN_DARK,GREEN,GREEN]);
}

pub(super) fn android(m: &mut Model) {
    // Standing Android robot: domed head, two antennae, and four distinct limbs.
    const ANDROID: [u32; 3] = [0x2c6c30, 0x83cb48, 0x83c74a];
    for side in [-1., 1.] {
        panel(m,[side*3.0,9.0,-0.45],[1.78,4.3,1.75],1.70,ANDROID);
        panel(m,[side*8.7,1.38,-0.15],[1.65,4.85,1.65],1.61,ANDROID);
        let (sin,cos)=(side * -0.40f32).sin_cos();
        let antenna: Vec<_> = rounded(0.56,2.65,0.55).into_iter().map(|[x,y]|
            [x*cos+y*sin,-x*sin+y*cos]).collect();
        slab(m,&antenna,[side*4.54,-10.8,-0.20],0.54,0.20,ANDROID);
    }
    panel(m,[0.,2.25,0.0],[6.75,5.52,2.6],1.03,ANDROID);
    let dome: Vec<_> = (0..=15).map(|i| {
        let (sin,cos)=(PI+PI*i as f32/15.).sin_cos();
        [6.75*cos,5.6*sin]
    }).chain([[6.68,0.18],[-6.68,0.18]]).collect();
    slab(m,&dome,[0.,-4.36,0.20],2.46,0.43,ANDROID);
    for x in [-2.7,2.7] {
        disc(m,[x,-6.63,2.66],12,&[
            (0.57,-0.04,0.,0x66a33b),(0.64,0.04,0.72,0x273a26),(0.,0.05,1.,0x172920),
        ]);
    }
}

pub(super) fn windows(m: &mut Model) {
    // Four separated bevelled panes. No enclosing card, legend or socket.
    for (y, front) in [(-6.63, 0x209cf0), (6.63, 0x168ce1)] {
        for x in [-6.63,6.63] {
            panel(m,[x,y,0.], [6.13,6.13,1.53],0.24,[0x104c85,0x2188ca,front]);
        }
    }
}
