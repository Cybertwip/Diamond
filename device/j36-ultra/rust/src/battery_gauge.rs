// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Common power_supply gauge reader. Never infer stored charge from charger
//! current limits or from elapsed time. All counter pairs come from one device.
use std::{fs::File, io::Read, path::Path};

fn number(path: &Path) -> Option<u64> {
    let mut bytes = Vec::new();
    File::open(path).ok()?.take(65).read_to_end(&mut bytes).ok()?;
    if bytes.len() > 64 { return None; }
    std::str::from_utf8(&bytes).ok()?.trim().parse().ok()
}

fn percentage(now: u64, full: u64) -> Option<u8> {
    // Same-unit charge or energy counters; reject missing or inconsistent
    // samples instead of saturating a bogus report to 100%.
    if full == 0 || now > full { return None; }
    Some(((u128::from(now) * 100 + u128::from(full) / 2) / u128::from(full)) as u8)
}

pub fn reported_capacity(path: &Path) -> Option<u8> {
    if number(&path.join("present")) == Some(0) { return None; }
    number(&path.join("capacity")).filter(|v| *v <= 100).map(|v| v as u8)
        .or_else(|| percentage(number(&path.join("charge_now"))?, number(&path.join("charge_full"))?))
        .or_else(|| percentage(number(&path.join("energy_now"))?, number(&path.join("energy_full"))?))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn counter_ratio_is_bounded_and_overflow_free() {
        assert_eq!(percentage(0, 1000), Some(0));
        assert_eq!(percentage(160, 1000), Some(16));
        assert_eq!(percentage(600, 1000), Some(60));
        assert_eq!(percentage(u64::MAX, u64::MAX), Some(100));
        assert_eq!(percentage(1, 0), None);
        assert_eq!(percentage(1001, 1000), None);
    }
}
