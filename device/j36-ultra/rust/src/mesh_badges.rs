// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Geometric Xbox medallion: the X is a recessed channel in the face, not a decal.
use super::{unit, Model, Vertex};

pub(super) fn xbox(m: &mut Model) {
    // Each side of the groove is fitted to the same twelve-point contour.
    // Interpolating uniformly by sector keeps the corners sharp and joins
    // the bevel and the circular rim without coplanar overlay polygons.
    const CHAMFER: [[f32; 2]; 12] = [
        [-9.4, -8.8], [-7.1, -10.2], [0., -3.2], [7.1, -10.2],
        [9.4, -8.8], [2.55, 0.], [9.35, 8.65], [7.1, 10.05],
        [0., 3.35], [-7.1, 10.05], [-9.35, 8.65], [-2.55, 0.],
    ];
    const RINGS: usize = 10;
    let sectors = if cfg!(feature = "alcatel-9006w") { 48 } else { 72 };
    m.surface(sectors, RINGS - 1, |u, v| {
        let s = u * CHAMFER.len() as f32;
        let k = s.floor() as usize % CHAMFER.len();
        let t = s.fract();
        let a = CHAMFER[k];
        let b = CHAMFER[(k + 1) % CHAMFER.len()];
        let p: [f32; 2] = std::array::from_fn(|i| a[i] + (b[i] - a[i]) * t);
        let [rx, ry, _] = unit([p[0], p[1], 0.]);
        let groove: [f32; 2] = std::array::from_fn(|i| p[i] * 0.89);
        // From the center of the inset to the outside of the rim and back
        // to the center of the sealed rear face.
        let row = (v * (RINGS - 1) as f32).round() as usize;
        let (xy, depth, nz, color) = match row {
            0 => ([0., 0.], 3.15, 1., 0x101811),
            1 => (groove, 3.1, 1., 0x18261a),
            2 => (p, 4.35, 0.7, 0x4b7450),
            3 => ([rx * 13.78, ry * 13.78], 4.05, 0.95, 0x9adba0),
            4 => ([rx * 14.65, ry * 14.65], 3.0, 0.6, 0x7eb482),
            5 => ([rx * 14.95, ry * 14.95], 1.1, 0.1, 0x55b84e),
            6 => ([rx * 14.95, ry * 14.95], -0.05, 0.0, 0x315e3e),
            7 => ([rx * 14.4, ry * 14.4], -2.1, -0.6, 0x28362d),
            8 => ([rx * 13.45, ry * 13.45], -2.9, -0.9, 0x17211b),
            _ => ([0., 0.], -2.9, -1., 0x17211b),
        };
        let radial = (1.0f32 - nz * nz).sqrt();
        // An inward-facing bevel borders the inset; the chassis points out.
        let side = if row == 2 { -1. } else { 1. };
        Vertex { position: [xy[0], xy[1], depth], normal: [side * radial * rx, side * radial * ry, nz], color }
    });
}
