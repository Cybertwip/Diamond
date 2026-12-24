//! One small compressed page. The tags, lengths and data all live in the
//! measured word. A page exists on the host only while servicing an access.
pub const PAGE_SIZE: usize = 32;
pub type Page = [u8; PAGE_SIZE];
pub const FULL: &str = "zRAM full. Data unchanged. / zRAM llena. Datos sin cambios.";
const INVALID: &str = "Invalid zRAM data / Datos de zRAM inválidos";

// Low two bits select the format. Packed and sparse share a header.
const LITERAL: u128 = 0;
const PACKED: u128 = 1;
const RUNS: u128 = 2;
const PERIODIC: u128 = 3;
const LITERAL_HEADER: usize = 6;

pub struct Encoding {
    pub word: u128,
    pub bits: usize,
}

// A literal prefix always fits this many arbitrary bytes, even when other
// formats cannot compress them. Used for instruction and console transfers.
pub fn transfer_bytes(bits: usize) -> usize {
    bits.saturating_sub(LITERAL_HEADER) / 8
}

// Return the required bit count on overflow, before writing any cells.
pub fn encode(page: &Page, available: usize) -> Result<Encoding, usize> {
    let Some(last) = page.iter().rposition(|&v| v != 0) else {
        return Ok(Encoding { word: 0, bits: 0 });
    };
    let data = &page[..=last];
    let width = (8 - data.iter().max().unwrap().leading_zeros()) as usize;
    let nonzero = data.iter().filter(|&&v| v != 0).count();
    let period = (1..=8)
        .find(|&n| page[n..] == page[..PAGE_SIZE - n])
        .unwrap_or(0);
    let periodic_bits = match period {
        0 => usize::MAX,
        1 => 3 + width, // A single repeated value can use even a four-bit bank.
        _ => 9 + period * width,
    };
    let runs = data.chunk_by(|a, b| a == b);
    let sparse = nonzero * (width + 5) < data.len() * width;
    let count = if sparse { nonzero } else { data.len() };
    let choices = [
        (LITERAL_HEADER + 8 * data.len(), LITERAL),
        (11 + count * (width + 5 * usize::from(sparse)), PACKED),
        (5 + 13 * runs.clone().count(), RUNS),
        (periodic_bits, PERIODIC),
    ];
    let (bits, format) = choices.into_iter().min().unwrap();
    // At most 96 physical bits. The longest literal is 11 bytes and at
    // most seven runs fit, both within the stored length fields.
    if bits > available.min(crate::memory::MAX_BANK_BITS) {
        return Err(bits);
    }
    let mut word = format;
    let mut pos = 2;
    let mut put = |value: usize, n: usize| {
        debug_assert!(value < 1 << n);
        word |= (value as u128) << pos;
        pos += n;
    };
    match format {
        LITERAL => {
            put(data.len(), 4);
            for &byte in data {
                put(byte.into(), 8);
            }
        }
        PACKED => {
            put(sparse.into(), 1);
            put(width - 1, 3);
            put(count - 1, 5);
            for (i, &byte) in data.iter().enumerate() {
                if sparse {
                    if byte == 0 {
                        continue;
                    }
                    put(i, 5);
                }
                put(byte.into(), width);
            }
        }
        RUNS => {
            put(runs.clone().count() - 1, 3);
            for run in runs {
                put(run.len() - 1, 5);
                put(run[0].into(), 8);
            }
        }
        PERIODIC => {
            put(usize::from(period > 1), 1);
            if period > 1 {
                put(period - 1, 3);
                put(width - 1, 3);
            }
            for &byte in &page[..period] {
                put(byte.into(), width);
            }
        }
        _ => unreachable!(),
    }
    debug_assert_eq!(bits, pos);
    Ok(Encoding { word, bits })
}

pub fn decode(word: u128, available: usize) -> Result<(Page, usize), String> {
    let mut page = [0; PAGE_SIZE];
    if word == 0 {
        return Ok((page, 0));
    }
    let mut rest = word >> 2;
    let mut get = |n: usize| {
        let value = rest & ((1 << n) - 1);
        rest >>= n;
        value as usize
    };
    match word & 3 {
        LITERAL => {
            for byte in &mut page[..get(4)] {
                *byte = get(8) as u8;
            }
        }
        PACKED => {
            let sparse = get(1) != 0;
            let width = get(3) + 1;
            for i in 0..=get(5) {
                let index = if sparse { get(5) } else { i };
                page[index] = get(width) as u8;
            }
        }
        RUNS => {
            let mut start = 0;
            for _ in 0..=get(3) {
                let end = start + get(5) + 1;
                page.get_mut(start..end).ok_or(INVALID)?.fill(get(8) as u8);
                start = end;
            }
        }
        PERIODIC => {
            let (period, width) = if get(1) == 0 {
                (1, 8)
            } else {
                (get(3) + 1, get(3) + 1)
            };
            for i in 0..PAGE_SIZE {
                page[i] = if i < period {
                    get(width) as u8
                } else {
                    page[i - period]
                };
            }
        }
        _ => unreachable!(),
    }
    // Reject missing fields, invalid padding and noncanonical encodings.
    let encoded = encode(&page, available).map_err(|_| INVALID)?;
    if word != encoded.word {
        return Err(INVALID.into());
    }
    Ok((page, encoded.bits))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lossless_pages_charge_every_header_bit() {
        let mut literal = [0; PAGE_SIZE];
        literal[..9].copy_from_slice(b"abcDefGh\xff");
        let mut sparse = [0; PAGE_SIZE];
        sparse[8] = 2;
        sparse[31] = 1;
        let mut packed = [0; PAGE_SIZE];
        packed[..10].copy_from_slice(&[1, 3, 2, 0, 1, 1, 2, 0, 2, 3]);
        for (page, bits) in [
            ([0; PAGE_SIZE], 0),
            ([1; PAGE_SIZE], 4),
            ([0xff; PAGE_SIZE], 11),
            (std::array::from_fn(|i| 1 + (i % 3) as u8), 15),
            (std::array::from_fn(|i| 0x11 * (1 + (i / 8) as u8)), 57),
            (literal, 78),
            (sparse, 25),
            (packed, 31),
        ] {
            let encoded = encode(&page, bits).unwrap();
            assert_eq!(encoded.bits, bits);
            assert!(encoded.word < 1 << bits);
            assert_eq!(decode(encoded.word, bits).unwrap(), (page, bits));
            if bits > 0 {
                assert_eq!(encode(&page, bits - 1).err(), Some(bits));
                assert!(decode(encoded.word, bits - 1).is_err());
            }
        }
    }

    #[test]
    fn rejects_invalid_or_overlong_pages() {
        assert!(encode(&std::array::from_fn(|i| i as u8), 80).is_err());
        assert!(decode(1 << 50, 64).is_err());
        assert!(decode(u128::MAX, 80).is_err());
        assert!(decode(RUNS | (1 << 2) | (31 << 5), 64).is_err());
        // Every possible four-capacitor reading at the default step.
        for word in 0..=u16::MAX {
            if let Ok((page, _)) = decode(word.into(), 16) {
                assert_eq!(encode(&page, 16).unwrap().word, u128::from(word));
            }
        }
    }
}
