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

// Contact pins and raised stroke marks are only a few pixels wide, so a
// single chamfer per edge is enough. This avoids tessellating thirty tiny
// rounded slabs on the processor icon.
fn micro_panel(m: &mut Model, center: Point, dims: [f32;3], colors: [u32;3]) {
    let [w,h,d]=dims;
    slab(m,&[[w,h],[-w,h],[-w,-h],[w,-h]],center,d,d*0.46,colors);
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
    // A tall glass handset, metal enclosure and shallow tactile controls.
    panel(m,[0.,0.,0.],[7.75,13.9,2.05],2.42,[BLACK,STEEL,0x879397]);
    panel(m,[0.,0.,2.18],[7.0,13.1,0.51],2.06,[GRAPHITE,STEEL,0x132522]);
    panel(m,[0.,0.,2.73],[6.62,12.1,0.20],1.77,[BLACK,0x1b3f34,0x225044]);
    panel(m,[0.,-10.25,3.01],[1.62,0.29,0.12],0.26,[BLACK,CARBON,BLACK]);
    panel(m,[0.,10.38,3.01],[2.15,0.24,0.11],0.21,[CARBON,STEEL,WHITE]);
    for (y,h) in [(-5.45,1.5),(-1.98,0.91)] {
        panel(m,[7.73,y,-0.55],[0.44,h,0.43],0.24,[CARBON,STEEL,GRAPHITE]);
    }
    // Raised call affordance, separate from the glass and slightly domed.
    disc(m,[0.,0.75,2.89],28,&[
        (4.86,-0.03,0.,0x17382a),(4.86,0.12,0.20,GREEN_DARK),
        (4.49,0.22,0.66,GREEN),(4.12,0.25,1.,0x367e33),(0.,0.25,1.,0x367e33),
    ]);
    m.tube(13,BRIGHT,0.51,|t|[-1.62+3.34*t,-0.95+3.2*t+2.15*(PI*t).sin(),3.3]);
    for (x,y,w,h) in [(-1.59,0.05,0.73,1.03),(1.65,3.01,1.02,0.67)] {
        panel(m,[x,y,3.38],[w,h,0.32],0.42,[WHITE,BRIGHT,BRIGHT]);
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

pub(super) fn storage(m: &mut Model) {
    // A short Robot White external SSD: part Xbox Series S vent, part memory
    // card. The matching dark edge is structural, not a decal.
    panel(m,[0.,0.,-0.65],[12.4,9.5,3.40],2.7,[BLACK,GRAPHITE,CARBON]);
    panel(m,[0.,-0.13,2.79],[11.91,9.02,1.44],2.59,[STEEL,WHITE,BRIGHT]);
    disc(m,[-3.7,0.0,4.14],28,&[
        (7.35,-0.06,0.20,STEEL),(7.13,0.12,0.67,STEEL),(6.85,0.22,0.96,CARBON),
        (6.31,0.23,1.,BLACK),(0.,0.23,1.,BLACK),
    ]);
    // Rounded vent punches on their own leading depth; broad enough to read on
    // a side tile but never coplanar with the vent bed.
    for iy in -2i32..=2 {
        for ix in -2i32..=2 {
            if ix*ix+iy*iy>5 {continue;}
            disc(m,[-3.7+2.36*ix as f32,2.36*iy as f32,4.39],8,&[
                (0.40,0.,0.4,GRAPHITE),(0.47,0.07,0.8,GRAPHITE),(0.,0.10,1.,0x45524f),
            ]);
        }
    }
    panel(m,[7.0,-4.8,4.31],[1.58,0.32,0.17],0.26,[CARBON,GREEN_DARK,GREEN]);
    panel(m,[7.14,4.62,4.29],[2.08,0.58,0.18],0.33,[GRAPHITE,STEEL,CARBON]);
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

pub(super) fn android_apps(m: &mut Model) {
    let package=[[8.65,11.9],[7.2,13.15],[-9.6,13.15],[-11.25,11.4],
                 [-11.25,-11.25],[-9.5,-13.1],[5.9,-13.1],[9.75,-9.6],
                 [9.75,8.7],[8.65,9.7]];
    slab(m,&package,[0.,0.,-0.65],3.,0.96,[BLACK,STEEL,CARBON]);
    panel(m,[-0.8,0.,2.49],[8.3,10.7,0.51],1.66,[BLACK,GRAPHITE,0x263f33]);
    let dome:Vec<_>=(0..=12).map(|i| {
        let (s,c)=(PI+PI*i as f32/12.).sin_cos();
        [6.22*c,4.9*s]
    }).chain([[5.85,0.82]]).collect();
    slab(m,&dome,[-0.8,0.9,3.49],0.74,0.30,[GREEN_DARK,0x91dd65,GREEN]);
    for side in [-1.,1.] {
        m.tube(6,GREEN,0.34,|t|[-0.8+side*(2.8+1.68*t),-2.88-2.69*t,3.55]);
        disc(m,[-0.8+side*2.63,-1.03,4.28],12,&[
            (0.47,-0.02,0.37,GREEN_DARK),(0.52,0.06,0.85,BLACK),(0.,0.09,1.,BLACK),
        ]);
    }
    for x in [-4.5,-2.0,0.5,3.0] {
        panel(m,[x,7.24,3.12],[0.86,0.25,0.16],0.20,[CARBON,STEEL,WHITE]);
    }
}

pub(super) fn box86_apps(m: &mut Model) {
    // A compact socketed x86 processor. Its board, heat spreader, contacts and
    // raised 86 are separately modeled and use a common Xbox green accent.
    panel(m,[0.,0.,-1.35],[10.95,10.95,1.82],1.55,[BLACK,GRAPHITE,0x315246]);
    panel(m,[0.,0.,1.35],[8.93,8.70,1.84],1.7,[CARBON,STEEL,WHITE]);
    panel(m,[0.,0.,3.32],[6.93,6.62,0.39],1.18,[GRAPHITE,STEEL,CARBON]);
    for p in [-6.8,-2.27,2.27,6.8] {
        for side in [-1.,1.] {
            micro_panel(m,[p,side*11.,-0.52],[0.52,1.69,0.3],[GRAPHITE,STEEL,0xab9866]);
            micro_panel(m,[side*11.,p,-0.52],[1.69,0.52,0.3],[GRAPHITE,STEEL,0xab9866]);
        }
    }
    for (x,right_upper) in [(-2.57,true),(2.57,false)] {
        for y in [-2.83,0.,2.83] {
            micro_panel(m,[x,y,3.81],[1.13,0.25,0.12],[GREEN_DARK,GREEN,GREEN]);
        }
        for (dx,y,show) in [(-1.12,-1.41,true),(1.12,-1.41,right_upper),(-1.12,1.41,true),(1.12,1.41,true)] {
            if show { micro_panel(m,[x+dx,y,3.81],[0.25,1.15,0.12],[GREEN_DARK,GREEN,GREEN]); }
        }
    }
}
