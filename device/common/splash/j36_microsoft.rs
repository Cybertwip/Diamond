// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Allocation-free decoder for the lossless, bounded DMSPL001 board asset.
const WIDTH: usize = 640;
const HEIGHT: usize = 480;
#[cfg(any(target_os = "none", test))]
const ASSET_BYTES: usize = include_bytes!("j36-microsoft.bin").len();

#[cfg(target_os = "none")]
extern "C" {
    // The C splash renderer owns this one copy in bare-metal LK. Linux
    // userspace embeds its own immutable bytes; it cannot access LK memory.
    static j36_microsoft_asset: [u8; ASSET_BYTES];
}

fn asset() -> &'static [u8] {
    #[cfg(target_os = "none")]
    unsafe { &j36_microsoft_asset }
    #[cfg(not(target_os = "none"))]
    { include_bytes!("j36-microsoft.bin") }
}

fn u16le(data: &[u8], offset: usize) -> usize {
    u16::from_le_bytes([data[offset], data[offset + 1]]) as usize
}

fn u32le(data: &[u8], offset: usize) -> usize {
    u32::from_le_bytes([data[offset], data[offset + 1], data[offset + 2], data[offset + 3]]) as usize
}

fn color(data: &[u8], cursor: &mut usize, end: usize, count: usize) -> Option<u32> {
    if *cursor >= end { return None; }
    let mut index = data[*cursor] as usize;
    *cursor += 1;
    if index & 128 != 0 {
        if *cursor >= end || data[*cursor] & 128 != 0 { return None; }
        index = (index & 127) | ((data[*cursor] as usize) << 7);
        *cursor += 1;
    }
    if index >= count { return None; }
    let at = 20 + index * 3;
    Some(0xff000000 | ((data[at] as u32) << 16) | ((data[at + 1] as u32) << 8) | data[at + 2] as u32)
}

pub fn draw(pixels: &mut [u32]) -> bool {
    draw_from(asset(), pixels)
}

fn draw_from(data: &[u8], pixels: &mut [u32]) -> bool {
    if pixels.len() < WIDTH * HEIGHT || data.len() < 20 || &data[..8] != b"DMSPL001" ||
        u16le(data, 8) != WIDTH || u16le(data, 10) != HEIGHT || u16le(data, 14) != 0 {
        return false;
    }
    let count = u16le(data, 12);
    if count == 0 || count > 16384 { return false; }
    let table = 20 + count * 3;
    let stream = table + (HEIGHT + 1) * 4;
    let length = u32le(data, 16);
    if stream > data.len() || length != data.len() - stream ||
        u32le(data, table) != 0 || u32le(data, table + HEIGHT * 4) != length {
        return false;
    }
    for y in 0..HEIGHT {
        let start = u32le(data, table + y * 4);
        let stop = u32le(data, table + (y + 1) * 4);
        if start >= stop || stop > length { return false; }
        let mut cursor = stream + start;
        let end = stream + stop;
        let mut x = 0;
        while cursor < end {
            let packet = data[cursor];
            cursor += 1;
            let run = (packet as usize & 127) + 1;
            if x + run > WIDTH { return false; }
            if packet & 128 != 0 {
                let Some(pixel) = color(data, &mut cursor, end, count) else { return false; };
                pixels[y * WIDTH + x..y * WIDTH + x + run].fill(pixel);
            } else {
                for offset in 0..run {
                    let Some(pixel) = color(data, &mut cursor, end, count) else { return false; };
                    pixels[y * WIDTH + x + offset] = pixel;
                }
            }
            x += run;
        }
        if x != WIDTH { return false; }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounded_asset_draw_keeps_sentinel() {
        assert_eq!(asset().len(), ASSET_BYTES);
        let mut pixels = std::vec![0x12345678; WIDTH * HEIGHT + 1];
        assert!(draw(&mut pixels));
        assert_eq!(pixels[WIDTH * HEIGHT], 0x12345678);
        assert!(pixels[..WIDTH * HEIGHT].iter().all(|p| p >> 24 == 255));
        assert!(!draw(&mut []));
        assert!(!draw_from(&asset()[..ASSET_BYTES - 1], &mut pixels));
    }
    #[test]
    fn malformed_rows_and_palette_indices_are_bounded() {
        let mut pixels = std::vec![0; WIDTH * HEIGHT + 1];
        let mut bad = asset().to_vec();
        let table = 20 + u16le(&bad, 12) * 3;
        bad[table + 4..table + 8].copy_from_slice(&u32::MAX.to_le_bytes());
        assert!(!draw_from(&bad, &mut pixels));
        assert_eq!(pixels[WIDTH * HEIGHT], 0);
        let mut bad = asset().to_vec();
        let stream = table + (HEIGHT + 1) * 4;
        bad[stream + 1] = 255;
        bad[stream + 2] = 255;
        assert!(!draw_from(&bad, &mut pixels));
        assert_eq!(pixels[WIDTH * HEIGHT], 0);
    }
}
