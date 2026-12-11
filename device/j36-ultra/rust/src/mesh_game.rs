// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Original, low-poly Xbox Series wireless controller for the Games tile.
use super::{unit, Face, Model, Point, Vertex};
use std::f32::consts::{PI, TAU};

// A mirrored silhouette, not overlapping primitives. In particular, the
// handle curves join the face above a shallow belly, with no internal seams.
const RIGHT_OUTLINE: [[f32; 2]; 18] = [
    [0.0, -8.6], [3.5, -8.75], [6.6, -9.15], [9.6, -9.30],
    [11.65, -8.65], [12.92, -7.10], [13.36, -4.65], [13.66, -1.65],
    [14.20, 1.15], [14.94, 4.90], [15.17, 8.40], [14.52, 11.40],
    [12.82, 12.42], [10.49, 12.02], [8.02, 9.53], [5.88, 6.45],
    [3.71, 5.06], [0.0, 5.00],
];

fn contour(u: f32) -> ([f32; 2], [f32; 2]) {
    let half = RIGHT_OUTLINE.len() as i32 - 1;
    let count = 2 * half;
    let at = |i: i32| {
        let i = i.rem_euclid(count);
        if i <= half { RIGHT_OUTLINE[i as usize] }
        else { let [x, y] = RIGHT_OUTLINE[(count - i) as usize]; [-x, y] }
    };
    let step = u * count as f32;
    let i = step.floor() as i32;
    let t = step - i as f32;
    let [a, b, c, d] = [at(i - 1), at(i), at(i + 1), at(i + 2)];
    let coeff = |j: usize| (c[j] - a[j],
        2. * a[j] - 5. * b[j] + 4. * c[j] - d[j],
        -a[j] + 3. * b[j] - 3. * c[j] + d[j]);
    let p = std::array::from_fn(|j| {
        let (l, q, k) = coeff(j);
        b[j] + 0.5 * t * (l + t * (q + t * k))
    });
    let tangent: [f32; 2] = std::array::from_fn(|j| {
        let (l, q, k) = coeff(j);
        l + t * (2. * q + 3. * t * k)
    });
    (p, [tangent[1], -tangent[0]])
}

fn housing(m: &mut Model) {
    // Matte rear shell, a darker injection-molded seam, and satin top case.
    // These are bands of one closed mesh. The seam never lies on the face.
    let rings: [(f32, f32, f32, u32); 8] = [
        (0.0, -3.25, -1.00, 0x30343a), (0.76, -3.56, -0.96, 0x30343a),
        (0.94, -2.34, -0.65, 0x33373d), (1.00, -0.60, -0.18, 0x3b4047),
        (1.00, 0.05, 0.10, 0x24272d), (0.98, 1.95, 0.42, 0x444b53),
        (0.89, 4.02, 0.90, 0x535961), (0.0, 4.27, 1.00, 0x535961),
    ];
    m.surface(42, rings.len() - 1, |u, v| {
        let (edge, outward) = contour(u);
        let (radius, z, axial, color) = rings[(v * 7.).round() as usize];
        let n = unit([outward[0], outward[1], 0.]);
        let radial = f32::sqrt(1. - axial * axial);
        let y = -5.2 + radius * (edge[1] + 5.2);
        // The aft grips grow deeper near the tips, while their front face
        // narrows and slopes into a genuinely separate silhouette.
        let grip = (y - 2.).max(0.) / 12.0;
        let sculpt = if axial < 0. { -grip * 1.25 } else { -grip * 0.67 };
        Vertex { position: [radius * edge[0], y, z + sculpt],
            normal: [radial * n[0], radial * n[1], axial], color }
    });
}

type SpinRing = (f32, f32, f32, u32);

fn lathe(m: &mut Model, center: [f32; 2], size: [f32; 2], segments: usize,
         phase: f32, rings: &[SpinRing]) {
    let bands = rings.len() - 1;
    m.surface(segments, bands, |u, v| {
        let (r, z, axial, color) = rings[(v * bands as f32).round() as usize];
        let (s, c) = (phase + TAU * u).sin_cos();
        let radial = (1. - axial * axial).sqrt();
        Vertex { position: [center[0] + size[0] * r * c, center[1] + size[1] * r * s, z],
            normal: unit([radial * c / size[0], radial * s / size[1], axial]), color }
    });
}

fn shoulder(m: &mut Model, center: Point, size: Point, side: f32, color: u32, bands: usize) {
    m.surface(10, bands, |u, v| {
        let (y, r) = (PI * (v - 0.5)).sin_cos();
        let (s, c) = (TAU * u).sin_cos();
        let sphere = [r * c, y, r * s];
        let rounded = |x: f32| x.signum() * x.abs().powf(0.68);
        Vertex {
            position: [center[0] + size[0] * rounded(sphere[0]),
                center[1] + size[1] * rounded(sphere[1]) + side * sphere[0] * 0.52,
                center[2] + size[2] * rounded(sphere[2])],
            normal: unit([sphere[0] / size[0] - side * sphere[1] * 0.09,
                sphere[1] / size[1], sphere[2] / size[2]]), color,
        }
    });
}

fn thumbstick(m: &mut Model, xy: [f32; 2]) {
    // Outer socket / recessed bellows, then the stem and knurled rubber cup.
    let profile = [
        (1.00, 3.78, 0.24, 0x25292d), (1.00, 4.32, 0.48, 0x25292d),
        (0.65, 4.78, 0.05, 0x1c2025), (0.89, 5.83, 0.14, 0x2c3136),
        (0.92, 6.30, 0.65, 0x686f77), (0.73, 6.41, 0.90, 0x555960),
        (0.00, 6.29, 1.00, 0x3c4247),
    ];
    lathe(m, xy, [2.32, 2.32], 15, 0., &profile);
}

fn d_pad(m: &mut Model, xy: [f32; 2]) {
    lathe(m, xy, [2.57, 2.57], 12, PI / 12., &[
        (0.92, 3.66, 0.05, 0x282e35), (1.00, 4.17, 0.25, 0x282e35),
        (0.93, 4.69, 0.56, 0x777c82), (0.68, 4.51, 0.90, 0x4b535b),
        (0., 4.48, 1.0, 0x3e454c),
    ]);
    let o: [[f32; 2]; 12] = [[-0.67,-2.19],[0.67,-2.19],[0.67,-0.67],[2.19,-0.67],
        [2.19,0.67],[0.67,0.67],[0.67,2.19],[-0.67,2.19],[-0.67,0.67],[-2.19,0.67],
        [-2.19,-0.67],[-0.67,-0.67]];
    m.surface(12, 3, |u, v| {
        let i = (u * 12.).floor() as usize % 12;
        let [x, y] = o[i];
        let row = (v * 3.).round() as usize;
        let (scale, z, axial, color) = [
            (1.,4.46,0.10,0x353b42), (1.,4.70,0.35,0x434950),
            (0.88,5.02,0.87,0x94989d), (0.,5.02,1.0,0x727982),
        ][row];
        let n = unit([x,y,0.]);
        let r = (1.0_f32 - axial * axial).sqrt();
        Vertex {position:[xy[0] + x * scale,xy[1] + y * scale,z],normal:[n[0]*r,n[1]*r,axial],color}
    });
}

fn stroke(m: &mut Model, center: [f32;2], z: f32, a: [f32;2], b: [f32;2], width: f32, color: u32) {
    let perpendicular = unit([b[1]-a[1], a[0]-b[0], 0.]);
    let start = m.vertices.len();
    for (p, side) in [(a,1.),(b,1.),(b,-1.),(a,-1.)] {
        m.vertices.push(Vertex {
            position:[center[0]+p[0]+side*width*perpendicular[0],
                      center[1]+p[1]+side*width*perpendicular[1],z],
            normal:[0.,0.,1.],color
        });
    }
    m.faces.push(Face {indices:[start,start+1,start+2,start+3],material:color});
}

fn face_button(m: &mut Model, xy: [f32;2], glyph: &[[[f32;2];2]], color: u32) {
    lathe(m, xy,[1.30,1.30],12,0.,&[
        (0.92,3.70,0.15,0x252a30), (1.,4.46,0.44,0x333940),
        (0.82,5.23,0.86,0x4f555d), (0.,5.27,1.,0x3a3f45),
    ]);
    for &[a,b] in glyph { stroke(m,xy,5.31,a,b,0.090,color); }
}

pub(super) fn games(m: &mut Model) {
    let first_vertex = m.vertices.len();
    housing(m);
    for side in [-1.,1.] {
        shoulder(m,[side*8.7,-8.87,-1.0],[3.23,1.87,2.94],side,0x353b43,4);
        shoulder(m,[side*8.6,-8.79,1.61],[3.65,1.05,1.63],side,0x5d646d,3);
    }
    thumbstick(m,[-7.08,-3.13]);
    thumbstick(m,[3.65,0.74]);
    d_pad(m,[-3.80,1.05]);

    let a = [[[-0.42,0.50],[0.,-0.55]], [[0.,-0.55],[0.42,0.50]], [[-0.21,0.10],[0.21,0.10]]];
    let b = [[[-0.35,-0.53],[-0.35,0.52]], [[-0.35,-0.53],[0.17,-0.53]],
        [[0.17,-0.53],[0.38,-0.30]], [[0.38,-0.30],[0.12,-0.03]], [[0.12,-0.03],[-0.35,-0.03]],
        [[0.12,-0.03],[0.39,0.24]], [[0.39,0.24],[0.18,0.52]], [[0.18,0.52],[-0.35,0.52]]];
    let x = [[[-0.38,-0.52],[0.38,0.52]], [[0.38,-0.52],[-0.38,0.52]]];
    let y = [[[-0.40,-0.53],[0.,-0.04]], [[0.40,-0.53],[0.,-0.04]], [[0.,-0.04],[0.,0.55]]];
    // Controller convention (seen from its face): Y up; X left, B right; A down.
    face_button(m,[7.61,-6.18],&y,0xfedf47);
    face_button(m,[4.95,-3.37],&x,0x61b4fe);
    face_button(m,[10.33,-3.37],&b,0xfe646b);
    face_button(m,[7.61,-0.56],&a,0x83e358);

    // Xbox Guide, View, Menu, and vertical Share buttons.
    lathe(m,[0.,-6.35],[1.40,1.40],12,0.,&[
        (0.97,3.88,0.1,0x292f35),(1.0,4.62,0.43,0x4a535b),
        (0.80,5.31,0.80,0xc6d0d1),(0.,5.40,1.,0x7f8b92),
    ]);
    let guide = [0.,-6.35];
    for (a,b) in [([-0.64,-0.56],[-0.29,-0.35]),([-0.29,-0.35],[0.56,0.63]),
                    ([0.64,-0.56],[0.29,-0.35]),([0.29,-0.35],[-0.56,0.63])] {
        stroke(m,guide,5.44,a,b,0.105,0x202722);
    }
    for (xy,size) in [([-2.73,-3.45],[0.81,0.69]),([2.67,-3.45],[0.81,0.69]),
                      ([0.,-1.11],[0.59,1.03])] {
        lathe(m,xy,size,8,0.,&[
            (1.,3.94,0.08,0x2d353a),(1.,4.58,0.47,0x30383e),(0.,4.76,1.,0x737a7d),
        ]);
    }
    // Match the wide, low proportions of the Series housing.
    for v in &mut m.vertices[first_vertex..] {
        v.position[1] *= 0.90;
        v.normal[1] /= 0.90;
        v.normal = unit(v.normal);
    }
}
