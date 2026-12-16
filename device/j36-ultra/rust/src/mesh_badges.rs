// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Original carousel geometry retained for Xbox and Storage.
use super::{unit, Model, Point, Vertex};
use std::f32::consts::{PI, TAU};

pub(super) fn xbox(m: &mut Model) {
    // Four raised spherical panels surround a recessed black X.
    // Each outline follows the shell at its outside edge and a
    // cubic curve at the cut. Extra rings form the polished lip.
    let (sectors,bands)=if cfg!(feature="touch-dashboard") {(40,18)}else{(64,28)};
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
        let (sectors,bands)=if cfg!(feature="touch-dashboard") {(64,12)}else{(96,16)};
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

pub(super) fn storage(m: &mut Model) {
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
