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

pub struct Decoder {
    image: ColorImage,
    last: Option<u16>,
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
            let start = index / (WIDTH / TW) * TH * WIDTH + index % (WIDTH / TW) * TW;
            for (y, line) in tile.chunks_exact(TW).enumerate() {
                let offset = start + y * WIDTH;
                self.image.pixels[offset..offset + TW].copy_from_slice(line);
            }
        }
        if !data.is_empty() {
            return None;
        }
        self.last = Some(seq);
        Some(&self.image)
    }
}

pub fn bars() -> ColorImage {
    let colors = [0xffff, 0xffe0, 0x07ff, 0x07e0, 0xf81f, 0xf800, 0x001f, 0].map(rgb);
    let mut image = ColorImage::new([WIDTH, HEIGHT], Color32::BLACK);
    for (row, line) in image.pixels.chunks_exact_mut(WIDTH).enumerate() {
        for (x, pixel) in line.iter_mut().enumerate() {
            *pixel = match row {
                0..360 => colors[x / 80],
                360..400 => colors[7 - x / 80],
                _ => Color32::from_gray((x * 255 / (WIDTH - 1)) as u8),
            };
        }
    }
    image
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
