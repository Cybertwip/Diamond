// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use core::sync::atomic::{AtomicUsize, Ordering};

static LANGUAGE: AtomicUsize = AtomicUsize::new(0);
const TABLE: &str = include_str!("localization.tsv");
pub const CODES: [&str; 9] = ["en", "es", "fr", "it", "pt", "de", "ja", "ko", "zh"];
pub const NAMES: [&str; 9] = ["English", "Español", "Français", "Italiano", "Português", "Deutsch", "日本語", "한국어", "中文"];

pub fn set(index: usize) { LANGUAGE.store(index.min(CODES.len()-1), Ordering::Relaxed); }
pub fn current() -> usize { LANGUAGE.load(Ordering::Relaxed) }
pub fn parse(code: &str) -> Option<usize> { CODES.iter().position(|&value| value == code) }
/// Decode the MT6323 RTC_NEW_SPARE1 locale record; zero/unrecognized tags
/// are unconfigured. The low alarm byte is unrelated.
pub fn decode_rtc_language(register: u32) -> Option<usize> {
    let value = ((register >> 8) & 0xff) as usize;
    value.checked_sub(0xa1).filter(|&index| index < CODES.len())
}

#[cfg(not(target_os = "none"))]
const DEVICE_LANGUAGE: &str = "/sys/class/power_supply/usb/device_language";

#[cfg(not(target_os = "none"))]
pub fn device_language() -> std::io::Result<Option<usize>> {
    let value = std::fs::read_to_string(DEVICE_LANGUAGE)?;
    Ok(value.trim().parse::<usize>().ok().filter(|&index| index < CODES.len()))
}

#[cfg(not(target_os = "none"))]
pub fn save_device_language(index: usize) -> std::io::Result<()> {
    if index >= CODES.len() {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidInput, "Invalid language"));
    }
    if device_language()? != Some(index) {
        std::fs::write(DEVICE_LANGUAGE, index.to_string())?;
    }
    Ok(())
}

#[cfg(not(target_os = "none"))]
pub fn boot_language() -> Option<usize> {
    std::fs::read_to_string("/proc/cmdline").ok()?.split_whitespace()
        .find_map(|arg| arg.strip_prefix("diamond.lang=").and_then(parse))
}

pub fn translate(text: &str) -> &str {
    let index = current();
    if index == 0 { return text; }
    for line in TABLE.lines() {
        let mut fields = line.split('\t');
        if fields.next().is_some_and(|key| key.eq_ignore_ascii_case(text)) {
            return fields.nth(index-1).filter(|value| !value.is_empty()).unwrap_or(text);
        }
    }
    text
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn catalog_is_complete_per_row() {
        let mut keys = std::collections::HashSet::new();
        for line in TABLE.lines() {
            assert_eq!(line.split('\t').count(), CODES.len(), "{line}");
            let placeholders = line.split('\t').next().unwrap().matches("{}").count();
            for field in line.split('\t') {
                assert!(!field.is_empty(), "{line}");
                assert_eq!(field.matches("{}").count(), placeholders, "{field}");
                for c in field.chars().filter(|c| !c.is_ascii()) {
                    assert!(crate::font::glyph_index(c).is_some(), "missing {c} in {field}");
                }
            }
            assert!(keys.insert(line.split('\t').next().unwrap().to_ascii_uppercase()), "{line}");
        }
        for index in 0..CODES.len() {
            assert_eq!(decode_rtc_language(((0xa1 + index as u32) << 8) | 31), Some(index));
        }
        for invalid in [0, 0xa000, 0xaa00, 0xff00] { assert_eq!(decode_rtc_language(invalid), None); }
        for (i, code) in CODES.iter().enumerate() { assert_eq!(parse(code), Some(i)); }
        set(7); assert_eq!(translate("Language"), "언어");
        set(0); assert_eq!(translate("Language"), "Language");
    }
}
