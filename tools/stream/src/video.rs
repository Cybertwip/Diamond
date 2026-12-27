// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Diamond DVF1, as defined in device/common/usb-video/stream.h.
use egui::{Color32, ColorImage};

pub const WIDTH: usize = 640;
pub const HEIGHT: usize = 480;
const TW: usize = 32;
const TH: usize = 16;
const TILE: usize = TW * TH;
const COUNT: usize = WIDTH * HEIGHT / TILE;
pub const LIMIT: usize = 16 + COUNT * (4 + 2 * TILE);

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum FrameRate {
    Fps24 = 24,
    #[default]
    Fps30 = 30,
    Fps60 = 60,
}

impl FrameRate {
    pub const ALL: [Self; 3] = [Self::Fps24, Self::Fps30, Self::Fps60];

    pub fn period(self) -> std::time::Duration {
        std::time::Duration::from_secs_f64(1.0 / self as u32 as f64)
    }
}

pub struct Decoder {
    image: ColorImage,
    last: Option<u16>,
    damage: [usize; 4],
}

fn rgb(value: u16) -> Color32 {
    let r = (value >> 11) as u8;
    let g = ((value >> 5) & 63) as u8;
    let b = (value & 31) as u8;
    Color32::from_rgb(r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)
}

fn word(data: &mut &[u8]) -> Option<u16> {
    let (bytes, rest) = data.split_first_chunk::<2>()?;
    *data = rest;
    Some(u16::from_le_bytes(*bytes))
}

fn checksum(packet: &[u8]) -> u32 {
    let mut sum = adler2::Adler32::new();
    sum.write_slice(&packet[..12]);
    sum.write_slice(&packet[16..]);
    sum.checksum()
}

impl Decoder {
    pub fn new() -> Self {
        Self {
            image: ColorImage::new([WIDTH, HEIGHT], Color32::BLACK),
            last: None,
            damage: [0, 0, WIDTH, HEIGHT],
        }
    }

    // A small animation can touch just one 32x16 tile. Feed the GPU only
    // the enclosing changed rectangle, including every unpresented delta.
    // For near-full updates one contiguous copy costs less than row packing.
    pub fn upload(&self, origin: &mut [usize; 2], pending: Option<ColorImage>) -> ColorImage {
        let [mut x, mut y, mut right, mut bottom] = self.damage;
        if let Some(image) = &pending {
            x = x.min(origin[0]);
            y = y.min(origin[1]);
            right = right.max(origin[0] + image.size[0]);
            bottom = bottom.max(origin[1] + image.size[1]);
        }
        let mut pixels = pending.map(|image| image.pixels).unwrap_or_default();
        pixels.clear();
        if (right - x) * (bottom - y) >= WIDTH * HEIGHT * 3 / 4 {
            *origin = [0, 0];
            pixels.extend_from_slice(&self.image.pixels);
            return ColorImage {
                size: [WIDTH, HEIGHT],
                pixels,
            };
        }
        *origin = [x, y];
        pixels.reserve((right - x) * (bottom - y));
        for row in y..bottom {
            pixels.extend_from_slice(&self.image.pixels[row * WIDTH + x..row * WIDTH + right]);
        }
        ColorImage {
            size: [right - x, bottom - y],
            pixels,
        }
    }

    // On failure, even a partially unpacked frame is never published or reused
    // as a delta base. A full frame overwrites every pixel.
    pub fn decode(&mut self, packet: &[u8]) -> Option<&ColorImage> {
        let previous = self.last.take();
        if !(16..=LIMIT).contains(&packet.len()) || &packet[..4] != b"DVF1" {
            return None;
        }
        let mut data = &packet[4..];
        let seq = word(&mut data)?;
        let count = word(&mut data)? as usize;
        let length = u32::from_le_bytes(packet[8..12].try_into().ok()?) as usize;
        let expected = u32::from_le_bytes(packet[12..16].try_into().ok()?);
        if count == 0
            || count > COUNT
            || length != packet.len() - 16
            || (count != COUNT && previous != Some(seq.wrapping_sub(1)))
            || checksum(packet) != expected
        {
            return None;
        }
        data = &packet[16..];
        let mut next = 0;
        let mut damage = [WIDTH, HEIGHT, 0, 0];
        let mut tile = [Color32::BLACK; TILE];
        for _ in 0..count {
            let index = word(&mut data)? as usize;
            let runs = word(&mut data)? as usize;
            if index < next || index >= COUNT || runs >= TILE / 2 {
                return None;
            }
            next = index + 1;
            if runs == 0 {
                for pixel in &mut tile {
                    *pixel = rgb(word(&mut data)?);
                }
            } else {
                let mut pos = 0;
                for _ in 0..runs {
                    let n = word(&mut data)? as usize;
                    if n == 0 || n > TILE - pos {
                        return None;
                    }
                    tile[pos..pos + n].fill(rgb(word(&mut data)?));
                    pos += n;
                }
                if pos != TILE {
                    return None;
                }
            }
            let x = index % (WIDTH / TW) * TW;
            let y = index / (WIDTH / TW) * TH;
            damage[0] = damage[0].min(x);
            damage[1] = damage[1].min(y);
            damage[2] = damage[2].max(x + TW);
            damage[3] = damage[3].max(y + TH);
            let start = y * WIDTH + x;
            for (y, line) in tile.chunks_exact(TW).enumerate() {
                let offset = start + y * WIDTH;
                self.image.pixels[offset..offset + TW].copy_from_slice(line);
            }
        }
        if !data.is_empty() {
            return None;
        }
        self.damage = damage;
        self.last = Some(seq);
        Some(&self.image)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    pub fn frame(seq: u16, count: u16, body: Vec<u8>) -> Vec<u8> {
        let mut packet = b"DVF1".to_vec();
        packet.extend(seq.to_le_bytes());
        packet.extend(count.to_le_bytes());
        packet.extend((body.len() as u32).to_le_bytes());
        packet.extend([0; 4]);
        packet.extend(body);
        let sum = checksum(&packet);
        packet[12..16].copy_from_slice(&sum.to_le_bytes());
        packet
    }

    #[test]
    fn pending_upload_includes_all_dirty_tiles_and_their_background() {
        let mut rx = Decoder::new();
        let key = (0..COUNT as u16)
            .flat_map(|i| [i, 1, 512, 0xf800])
            .flat_map(u16::to_le_bytes)
            .collect();
        rx.decode(&frame(0, 600, key)).unwrap();
        let mut origin = [0; 2];
        let full = rx.upload(&mut origin, None);
        assert_eq!(full.size, [WIDTH, HEIGHT]);
        let update = |seq, index, color| {
            frame(
                seq,
                1,
                [index, 1, 512, color]
                    .into_iter()
                    .flat_map(u16::to_le_bytes)
                    .collect(),
            )
        };
        rx.decode(&update(1, 21, 0x07e0)).unwrap();
        let patch = rx.upload(&mut origin, None);
        assert_eq!(origin, [32, 16]);
        assert_eq!(patch.size, [32, 16]);
        assert!(patch.pixels.iter().all(|p| *p == Color32::GREEN));
        rx.decode(&update(2, 63, 0xffff)).unwrap();
        let both = rx.upload(&mut origin, Some(patch));
        assert_eq!(origin, [32, 16]);
        assert_eq!(both.size, [96, 48]);
        assert_eq!(both[(0, 0)], Color32::GREEN);
        assert_eq!(both[(32, 16)], Color32::RED);
        assert_eq!(both[(95, 47)], Color32::WHITE);
        let last = rx.upload(&mut origin, None);
        assert_eq!(origin, [96, 48]);
        assert_eq!(last.size, [32, 16]);
    }

    #[test]
    fn wraps_raw_and_compressed_and_requires_a_valid_base() {
        let mut rx = Decoder::new();
        let keys = (0..COUNT as u16)
            .flat_map(|i| [i, 1, 512, 0xf800])
            .flat_map(u16::to_le_bytes)
            .collect();
        let key = frame(65535, 600, keys);
        let mut raw = vec![0x57, 2, 0, 0]; // tile 599
        raw.extend([0xff; 1024]);
        let delta = frame(0, 1, raw);
        assert!(rx.decode(&delta).is_none());
        assert_eq!(rx.decode(&key).unwrap()[(639, 479)], Color32::RED);
        let image = rx.decode(&delta).unwrap();
        assert_eq!(image[(607, 479)], Color32::RED);
        assert_eq!(image[(639, 479)], Color32::WHITE);
        assert!(rx.decode(&delta).is_none());
        for bad in [
            vec![0, 0, 1, 0, 0, 0, 0, 0],
            vec![0, 0, 1, 0, 0, 2, 0, 0, 0],
            vec![0, 0, 1, 0, 1, 2, 0, 0],
            vec![0, 0, 1, 0, 255, 1, 0, 0],
        ] {
            assert!(rx.decode(&key).is_some());
            assert!(rx.decode(&frame(0, 1, bad)).is_none());
            assert!(rx.decode(&delta).is_none());
        }
        let mut corrupt = key;
        corrupt[22] ^= 1;
        assert!(rx.decode(&corrupt).is_none());
        for n in 0..16 {
            assert!(rx.decode(&corrupt[..n]).is_none());
        }
    }
}
