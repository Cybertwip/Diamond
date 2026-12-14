#![cfg_attr(target_os = "none", no_std)]
#![deny(warnings)]
#[cfg(feature = "logo")]
extern crate alloc;
use sha1::{Digest, Sha1};

pub const PAGE: usize = 2048;
pub const SECTOR: usize = 512;
pub const SLOT_SIZE: usize = 0x900000;
pub const KERNEL_ADDR: usize = 0x80008000;
pub const RAMDISK_ADDR: usize = 0x84000000;
pub const TAGS_ADDR: usize = 0x80000100;

// Only paired USB workers defer compute until SET_CONFIGURATION. Do not
// skip Diamond's battery policy for an older RAM64, UART or Linux image.
#[cfg(all(feature = "ram64", any(target_os = "none", test)))]
fn usb_park_worker(cmdline: &[u8], kernel: &[u8], size: usize) -> bool {
    cmdline == b"rdinit=/init ram64" && kernel.len() >= 68 &&
        (68..0x8000).contains(&size) && word(kernel, 36) == 0x016f2818 &&
        word(kernel, 44) as usize == size && &kernel[48..56] == b"RAM64v1\x01" &&
        &kernel[60..68] == b"CDC1PK01"
}

// Stock checks watchdog reasons 3/4 before Power (0) and USB (1). Only
// the one-use Linux request distinguishes Restart from a cable-powered reset.
#[cfg(any(target_os = "none", test))]
fn charge_park_requested(reason: Option<u32>, charger: Option<bool>, intent: i32) -> bool {
    if intent == 1 { return false; } // Explicit restart must not park.
    if intent == 2 || reason == Some(1) {
        // A USB wake remains a park even if the cable drops before PMIC
        // sampling. The parked detach path powers off instead of booting.
        return true;
    }
    // A physical power-key wake is intentional even with DC attached.
    reason != Some(0) && charger == Some(true)
}

#[cfg(any(target_os = "none", test))]
fn timed_park_power_sample(pressed: Option<bool>, waited: bool, elapsed_ticks: u32) -> Option<bool> {
    // The real 13 MHz counter must prove at least one 50 ms poll interval.
    // Reject resets and large observation gaps as well as a stalled counter.
    // Synthetic maintenance ticks can never count toward a Power hold.
    if waited && (650_000..=13_000_000).contains(&elapsed_ticks) { pressed } else { None }
}

#[cfg(any(target_os = "none", test))]
enum ParkPowerKey { AwaitRelease, Released, Held(u32) }

#[cfg(any(target_os = "none", test))]
impl ParkPowerKey {
    fn held_for(&mut self, pressed: Option<bool>, now: u32, duration: u32) -> bool {
        match pressed {
            Some(false) => *self = Self::Released,
            None => *self = Self::AwaitRelease,
            Some(true) => match *self {
                Self::Released => *self = Self::Held(now),
                Self::Held(start) => return now.wrapping_sub(start) >= duration,
                Self::AwaitRelease => {}
            },
        }
        false
    }
}

#[cfg(any(target_os = "none", test))]
fn park_key_can_start(percent: i32) -> bool {
    !(0..15).contains(&percent)
}

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Header,
    Bounds,
    Component,
    Digest,
    Kernel,
    Tags,
    Io,
}

pub fn word(bytes: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap())
}
pub fn align(value: usize, boundary: usize) -> usize {
    (value + boundary - 1) & !(boundary - 1)
}
#[derive(Debug)]
pub struct Boot<'a> {
    pub kernel_size: usize,
    pub ramdisk_size: usize,
    pub ramdisk_offset: usize,
    pub cmdline: &'a [u8],
    pub digest: &'a [u8],
}
impl<'a> Boot<'a> {
    pub fn parse(header: &'a [u8]) -> Result<Self, Error> {
        if header.len() < PAGE
            || &header[..8] != b"ANDROID!"
            || word(header, 12) as usize != KERNEL_ADDR
            || word(header, 20) as usize != RAMDISK_ADDR
            || word(header, 24) != 0
            || word(header, 32) as usize != TAGS_ADDR
            || word(header, 36) as usize != PAGE
            || word(header, 40) != 0
            || word(header, 44) != 0
            || &header[48..64] != b"j36-ultra\0\0\0\0\0\0\0"
        {
            return Err(Error::Header);
        }
        let kernel_size = word(header, 8) as usize;
        let ramdisk_size = word(header, 16) as usize;
        if !(SECTOR + 1..=SLOT_SIZE).contains(&kernel_size)
            || !(SECTOR + 1..=SLOT_SIZE).contains(&ramdisk_size)
        {
            return Err(Error::Bounds);
        }
        let ramdisk_offset = PAGE + align(kernel_size, PAGE);
        if ramdisk_offset + align(ramdisk_size, PAGE) > SLOT_SIZE {
            return Err(Error::Bounds);
        }
        let cmd = &header[64..576];
        let end = cmd.iter().position(|&b| b == 0).ok_or(Error::Header)?;
        // This loader has exactly one OS entry: the Diamond removable-media init.
        let mut init_found = false;
        for arg in cmd[..end].split(|b| b.is_ascii_whitespace()) {
            if arg.starts_with(b"init=") {
                return Err(Error::Header);
            }
            if arg.starts_with(b"rdinit=") {
                if init_found || arg != b"rdinit=/init" {
                    return Err(Error::Header);
                }
                init_found = true;
            }
        }
        if !init_found {
            return Err(Error::Header);
        }
        Ok(Self {
            kernel_size,
            ramdisk_size,
            ramdisk_offset,
            cmdline: &cmd[..end],
            digest: &header[576..596],
        })
    }
}
pub fn component(header: &[u8], name: &[u8], size: usize) -> Result<(), Error> {
    if header.len() != SECTOR
        || size <= SECTOR
        || word(header, 0) != 0x58881688
        || word(header, 4) as usize != size - SECTOR
        || name.len() >= 32
        || &header[8..8 + name.len()] != name
        || header[8 + name.len()..40].iter().any(|&b| b != 0)
    {
        return Err(Error::Component);
    }
    Ok(())
}
pub fn hash_component(hash: &mut Sha1, header: &[u8], payload: &[u8]) {
    hash_component_with_progress(hash, header, payload, || {});
}
fn hash_component_with_progress(hash: &mut Sha1, header: &[u8], payload: &[u8], mut progress: impl FnMut()) {
    hash.update(header);
    for chunk in payload.chunks(16 * 1024) {
        hash.update(chunk);
        progress();
    }
    hash.update(((header.len() + payload.len()) as u32).to_le_bytes());
}
pub fn verify_digest(mut hash: Sha1, expected: &[u8]) -> Result<(), Error> {
    hash.update(0u32.to_le_bytes());
    if hash.finalize().as_slice() != expected {
        return Err(Error::Digest);
    }
    Ok(())
}
pub fn atags(out: &mut [u32], ramdisk_size: usize, cmd: &[u8]) -> Result<(), Error> {
    let words = (cmd.len() + 4) / 4;
    let end = 11 + words;
    if out.len() < end + 2 {
        return Err(Error::Tags);
    }
    out[..end + 2].fill(0);
    out[..9].copy_from_slice(&[
        5,
        0x54410001,
        1,
        4096,
        0,
        4,
        0x54420005,
        RAMDISK_ADDR as u32,
        ramdisk_size as u32,
    ]);
    out[9] = (2 + words) as u32;
    out[10] = 0x54410009;
    for (i, &b) in cmd.iter().enumerate() {
        out[11 + i / 4] |= (b as u32) << ((i % 4) * 8);
    }
    Ok(())
}
#[cfg(feature = "logo")]
pub fn decode_logo(jpeg: &[u8]) -> Option<(usize, usize, alloc::vec::Vec<u8>)> {
    use zune_core::{bytestream::ZCursor, colorspace::ColorSpace, options::DecoderOptions};
    let options = DecoderOptions::new_safe()
        .set_max_width(640)
        .set_max_height(480)
        .jpeg_set_out_colorspace(ColorSpace::RGB)
        .set_strict_mode(true);
    let mut decoder = zune_jpeg::JpegDecoder::new_with_options(ZCursor::new(jpeg), options);
    let pixels = decoder.decode().ok()?;
    let info = decoder.info()?;
    let (w, h) = (info.width as usize, info.height as usize);
    if w == 0 || h == 0 || w > 640 || h > 480 || pixels.len() != w * h * 3 {
        return None;
    }
    Some((w, h, pixels))
}
#[cfg(all(target_os = "none", feature = "logo"))]
#[path = "../../../device/j36-ultra/rust/src/font.rs"]
mod font;
#[cfg(all(target_os = "none", feature = "logo"))]
#[path = "../../../device/j36-ultra/rust/src/boot_splash.rs"]
#[allow(dead_code)]
mod boot_splash;
#[cfg(target_os = "none")]
#[path = "../../../device/j36-ultra/rust/src/localization.rs"]
#[allow(dead_code)]
mod localization;
#[cfg(target_os = "none")]
mod firmware;
#[cfg(any(target_os = "none", test))]
#[path = "../../../device/j36-ultra/rust/src/boot_keys.rs"]
#[allow(dead_code)]
mod boot_keys;

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(feature = "ram64")]
    #[test]
    fn older_usb_image_does_not_provide_charge_parking() {
        let image = std::fs::read("../../build/package/ram64/boards/j36-ultra/boot.img").unwrap();
        // LK sees only the first six sectors when it selects the park policy.
        let boot = Boot::parse(&image[..PAGE]).unwrap();
        component(&image[PAGE..PAGE + SECTOR], b"KERNEL", boot.kernel_size).unwrap();
        let mut prefix = image[PAGE + SECTOR..PAGE + 2 * SECTOR].to_vec();
        let size = boot.kernel_size - SECTOR;
        assert!(usb_park_worker(boot.cmdline, &prefix, size));
        // Pre-parking releases had CDC1 followed immediately by mov r0, #0.
        prefix[64..68].copy_from_slice(&0xe3a00000u32.to_le_bytes());
        assert!(!usb_park_worker(boot.cmdline, &prefix, size));
    }
    #[cfg(feature = "ram64")]
    #[test]
    fn only_a_paired_j36_selects_usb_parking() {
        let mut kernel = [0u8; 68];
        kernel[36..40].copy_from_slice(&0x016f2818u32.to_le_bytes());
        kernel[44..48].copy_from_slice(&1024u32.to_le_bytes());
        kernel[48..56].copy_from_slice(b"RAM64v1\x01");
        kernel[60..68].copy_from_slice(b"CDC1PK01");
        let args = b"rdinit=/init ram64";
        assert!(usb_park_worker(args, &kernel, 1024));
        assert!(!usb_park_worker(b"rdinit=/init", &kernel, 1024));
        assert!(!usb_park_worker(args, &kernel[..67], 1024));
        assert!(!usb_park_worker(args, &kernel, 1023));
        for i in [36, 48, 55, 60, 64] {
            kernel[i] ^= 1;
            assert!(!usb_park_worker(args, &kernel, 1024));
            kernel[i] ^= 1;
        }
    }
    #[test]
    fn cold_and_warm_usb_wakes_park_except_for_explicit_restart() {
        for reason in [None, Some(0), Some(1), Some(2), Some(3), Some(4), Some(5), Some(6)] {
            for charger in [None, Some(false), Some(true)] {
                assert!(!charge_park_requested(reason, charger, 1));
                assert!(charge_park_requested(reason, charger, 2));
            }
            assert_eq!(charge_park_requested(reason, Some(true), 0), reason != Some(0));
            assert_eq!(charge_park_requested(reason, Some(false), 0), reason == Some(1));
            assert_eq!(charge_park_requested(reason, None, 0), reason == Some(1));
        }
    }
    #[test]
    fn parked_boot_needs_release_then_a_continuous_power_hold() {
        use ParkPowerKey::*;
        let mut key = AwaitRelease;
        for t in [0, 20, 90] { assert!(!key.held_for(Some(true), t, 20)); }
        assert!(!key.held_for(Some(false), 100, 20));
        assert!(!key.held_for(Some(true), 105, 20));
        assert!(!key.held_for(None, 110, 20));
        assert!(!key.held_for(Some(true), 150, 20));
        assert!(!key.held_for(Some(false), u32::MAX - 15, 20));
        assert!(!key.held_for(Some(true), u32::MAX - 10, 20));
        assert!(!key.held_for(Some(true), 8, 20));
        assert!(key.held_for(Some(true), 9, 20));
    }
    #[test]
    fn park_timer_failure_requires_a_fresh_release_and_a_real_hold() {
        use ParkPowerKey::*;
        let mut key = Released;
        // First valid hold observation; then the clock stalls while the key
        // remains pressed. No amount of maintenance polling can start Linux.
        assert!(!key.held_for(timed_park_power_sample(Some(true), true, 650_000), 1_000_000, 26_000_000));
        for now in [1_000_000, 27_000_000, 53_000_000] {
            assert!(!key.held_for(timed_park_power_sample(Some(true), false, 0), now, 26_000_000));
            assert!(matches!(key, AwaitRelease));
        }
        for gap in [0, 649_999, 13_000_001, u32::MAX] {
            assert_eq!(timed_park_power_sample(Some(true), true, gap), None);
        }
        assert!(!key.held_for(timed_park_power_sample(Some(true), true, 650_000), 53_650_000, 26_000_000));
        assert!(!key.held_for(timed_park_power_sample(Some(false), true, 650_000), 54_300_000, 26_000_000));
        let start = 54_950_000;
        for step in 0..=40 {
            let observed = timed_park_power_sample(Some(true), true, 650_000);
            assert_eq!(key.held_for(observed, start + step * 650_000, 26_000_000), step == 40);
        }
    }
    #[test]
    fn requested_boot_waits_only_for_confirmed_low_charge() {
        for (capacity, allowed) in [(-1,true),(0,false),(14,false),(15,true),(100,true)] {
            assert_eq!(park_key_can_start(capacity), allowed);
        }
    }
    #[test]
    fn generated_boot_image() {
        #[cfg(feature = "ram64")]
        let path = "../../build/package/ram64/boards/j36-ultra/boot.img";
        #[cfg(not(feature = "ram64"))]
        let path = "../../build/package/arm/j36-ultra/boot.img";
        let image = std::fs::read(path).unwrap();
        let boot = Boot::parse(&image[..PAGE]).unwrap();
        #[cfg(feature = "ram64")]
        assert!(usb_park_worker(boot.cmdline, &image[PAGE + SECTOR..], boot.kernel_size - SECTOR));
        let mut hash = Sha1::new();
        for (offset, size, name) in [
            (PAGE, boot.kernel_size, &b"KERNEL"[..]),
            (boot.ramdisk_offset, boot.ramdisk_size, &b"ROOTFS"[..]),
        ] {
            let h = &image[offset..offset + SECTOR];
            component(h, name, size).unwrap();
            hash_component(&mut hash, h, &image[offset + SECTOR..offset + size]);
        }
        verify_digest(hash, boot.digest).unwrap();
        assert_eq!(word(&image[PAGE + SECTOR..], 0x24), 0x016f2818);
        let mut header = image[..PAGE].to_vec();
        header[8..12].copy_from_slice(&u32::MAX.to_le_bytes());
        assert_eq!(Boot::parse(&header).unwrap_err(), Error::Bounds);
        let mut header = image[..PAGE].to_vec();
        header[48] = b'x';
        assert_eq!(Boot::parse(&header).unwrap_err(), Error::Header);
        header[48] = b'j';
        header[64..576].fill(0);
        let invalid = b"rdinit=/init rdinit=/other";
        header[64..64 + invalid.len()].copy_from_slice(invalid);
        assert_eq!(Boot::parse(&header).unwrap_err(), Error::Header);
        let mut tags = [0u32; 160];
        atags(&mut tags, boot.ramdisk_size - SECTOR, boot.cmdline).unwrap();
        assert_eq!(tags[7], RAMDISK_ADDR as u32);
        assert_eq!(tags[9], (2 + (boot.cmdline.len() + 4) / 4) as u32);
        assert_eq!(tags[9 + tags[9] as usize], 0);
    }
    #[cfg(feature = "logo")]
    #[test]
    fn jpeg_logo() {
        let (w, h, pixels) = decode_logo(include_bytes!("../logo.jpg")).unwrap();
        assert_eq!((w, h, pixels.len()), (480, 480, 480 * 480 * 3));
        assert!(decode_logo(b"bad jpeg").is_none());
    }
}
