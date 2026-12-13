// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The framebuffer samples the same RGBA pixels as the GLES artwork atlas.
use super::Screen;

const WIDTH: usize = 256;
const HEIGHT: usize = 384;

pub struct Texture {
    pub side: usize,
    row: usize,
    pub rgba: &'static [u8],
}

// The 256px launcher PNG inside the original NeoGeo icon, decoded without scaling.
// ffmpeg -i apps/neogeo/art/logo.ico -frames:v 1 -pix_fmt rgba -f rawvideo neogeo-icon.rgba
pub const NEOGEO: Texture = Texture {
    side: 256,
    row: 0,
    rgba: include_bytes!("../../assets/ui/neogeo-icon.rgba"),
};
pub const ALICE: Texture = Texture {
    side: 128,
    row: 256,
    rgba: include_bytes!("../../assets/ui/alice-icon.rgba"),
};

// Upload once per worker. Both illustrations have transparent borders, so
// linear filtering cannot bleed one logo into the other.
pub fn atlas() -> Vec<u8> {
    let mut pixels = vec![0; WIDTH * HEIGHT * 4];
    for texture in [&NEOGEO, &ALICE] {
        for (y, line) in texture.rgba.chunks_exact(texture.side * 4).enumerate() {
            let start = (texture.row + y) * WIDTH * 4;
            pixels[start..start + line.len()].copy_from_slice(line);
        }
    }
    pixels
}

impl Texture {
    fn texel(&self, x: usize, y: usize) -> [u8; 4] {
        self.rgba[(y.min(self.side - 1) * self.side + x.min(self.side - 1)) * 4..][..4]
            .try_into()
            .unwrap()
    }

    pub fn sample(&self, u: f32, v: f32) -> [f32; 4] {
        // GLES normalized-coordinate bilinear sampling at texel centres.
        let x = (u * self.side as f32 - 0.5).clamp(0., (self.side - 1) as f32);
        let y = (v * self.side as f32 - 0.5).clamp(0., (self.side - 1) as f32);
        let (ix, iy) = (x as usize, y as usize);
        let (fx, fy) = (x - ix as f32, y - iy as f32);
        let p = [
            self.texel(ix, iy),
            self.texel(ix + 1, iy),
            self.texel(ix, iy + 1),
            self.texel(ix + 1, iy + 1),
        ];
        std::array::from_fn(|i| {
            ((p[0][i] as f32 * (1. - fx) + p[1][i] as f32 * fx) * (1. - fy)
                + (p[2][i] as f32 * (1. - fx) + p[3][i] as f32 * fx) * fy)
                / 255.
        })
    }

    pub fn triangle(&self, screen: &mut Screen, p: [(f32, f32); 3], uv: [[f32; 2]; 3]) {
        if let Some(gpu) = &mut screen.gpu {
            for i in 0..3 {
                let u = uv[i][0] * self.side as f32 / WIDTH as f32;
                let v = (self.row as f32 + uv[i][1] * self.side as f32) / HEIGHT as f32;
                gpu.vertex(p[i], 0xffffff, (2. + u, v), 1., screen.width, screen.height);
            }
            return;
        }
        let [a, b, c] = p;
        let area = (b.0 - a.0) * (c.1 - a.1) - (b.1 - a.1) * (c.0 - a.0);
        if area.abs() < 0.001 {
            return;
        }
        let top_left = |(a, b): ((f32, f32), (f32, f32))| {
            let (a, b) = if area > 0. { (a, b) } else { (b, a) };
            b.1 < a.1 || (b.1 == a.1 && b.0 > a.0)
        };
        let edges = [(b, c), (c, a), (a, b)];
        let inclusive = edges.map(top_left);
        let inverse_area = area.recip();
        let left = a.0.min(b.0).min(c.0).floor().max(0.) as i32;
        let right = a.0.max(b.0).max(c.0).ceil().min(screen.width as f32) as i32;
        let top = a.1.min(b.1).min(c.1).floor().max(0.) as i32;
        let bottom = a.1.max(b.1).max(c.1).ceil().min(screen.height as f32) as i32;
        for y in top..bottom {
            for x in left..right {
                // Reversing a shared edge must negate the same calculation.
                // Deriving a weight as 1-v-w can leave a diagonal gap.
                let (px, py) = (x as f32 + 0.5, y as f32 + 0.5);
                let [u, v, w] = edges.map(|(from, to)| {
                    ((from.0 - px) * (to.1 - py) - (from.1 - py) * (to.0 - px)) * inverse_area
                });
                // One owner per shared edge, matching the GLES top-left coverage rule.
                // Double blending is visible on translucent artwork along mesh seams.
                if ![u, v, w]
                    .into_iter()
                    .zip(inclusive)
                    .all(|(weight, edge)| weight > 0. || (weight == 0. && edge))
                {
                    continue;
                }
                let tex = self.sample(
                    uv[0][0] * u + uv[1][0] * v + uv[2][0] * w,
                    uv[0][1] * u + uv[1][1] * v + uv[2][1] * w,
                );
                if tex[3] <= 0. {
                    continue;
                }
                let c = tex[..3].iter().fold(0u32, |rgb, value| {
                    (rgb << 8) | ((value * 255.).clamp(0., 255.).round() as u32)
                });
                screen.blend_pixel(x, y, c, tex[3]);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn atlas_and_framebuffer_preserve_each_source_pixel() {
        let pixels = atlas();
        assert_eq!(pixels.len(), 256 * 384 * 4);
        for texture in [&ALICE, &NEOGEO] {
            let side = texture.side;
            assert_eq!(texture.rgba.len(), side * side * 4);
            for y in 0..side {
                let start = ((texture.row + y) * WIDTH) * 4;
                assert_eq!(
                    &pixels[start..start + side * 4],
                    &texture.rgba[y * side * 4..(y + 1) * side * 4]
                );
            }
            for (x, y) in [(0, 0), (40, 54), (side - 1, side - 1)] {
                let actual = texture.sample(
                    (x as f32 + 0.5) / side as f32,
                    (y as f32 + 0.5) / side as f32,
                );
                for (a, b) in actual.into_iter().zip(texture.texel(x, y)) {
                    assert!((a - b as f32 / 255.).abs() < 0.00001);
                }
            }
            assert_eq!(texture.sample(-1., -1.), texture.sample(0., 0.));
            assert_eq!(texture.sample(2., 2.), texture.sample(1., 1.));
        }
    }
}
