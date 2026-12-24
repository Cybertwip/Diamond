// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Activate the kernel's preformatted RAM64 disk on boot. Vendor kernels
//! without the driver can still use their existing zram implementation.
use diamond_j36::ram64;
use std::fs;
use std::io;
use std::os::unix::fs::{FileExt, FileTypeExt, MetadataExt};
use std::path::Path;

const PAGE: usize = 4096;
const MIB: u64 = 1024 * 1024;
const DEVICE: &str = "/dev/zram0";

unsafe extern "C" {
    fn swapon(path: *const std::ffi::c_char, flags: i32) -> i32;
    fn getpagesize() -> i32;
}

pub fn swap_header(size: u64) -> [u8; PAGE] {
    let mut header = [0; PAGE];
    header[1024..1028].copy_from_slice(&1u32.to_le_bytes());
    header[1028..1032].copy_from_slice(&((size / PAGE as u64 - 1) as u32).to_le_bytes());
    header[PAGE - 10..].copy_from_slice(b"SWAPSPACE2");
    header
}

fn fallback_capacity(total: u64, tablet: bool, swaps: &str) -> Option<u64> {
    // Tablets with their own swap policy already have memory backing.
    if tablet && (total > 1024 * MIB || swaps.lines().skip(1).any(|s| !s.trim().is_empty())) {
        return None;
    }
    let size = total / 2 / PAGE as u64 * PAGE as u64;
    (size >= 64 * MIB).then_some(size)
}

// Only negotiate on an unused device. The default remains usable on
// vendor kernels and on builds without the Diamond zcomp backend.
fn select_hyperram(sys: &Path) -> bool {
    let path = sys.join("comp_algorithm");
    let Ok(list) = fs::read_to_string(&path) else {
        return false;
    };
    if list.split_whitespace().any(|name| name == "[hyperram]") {
        return true;
    }
    list.split_whitespace().any(|name| name == "hyperram") && fs::write(path, "hyperram").is_ok()
}

fn check_device(sys: &Path, device: &str) -> io::Result<u64> {
    let node = fs::symlink_metadata(device)?;
    let dev = node.rdev();
    let identity = format!(
        "{}:{}",
        (dev >> 8) & 4095,
        (dev & 255) | ((dev >> 12) & 0xfffff00)
    );
    if !node.file_type().is_block_device()
        || fs::read_to_string(sys.join("dev"))?.trim() != identity
    {
        return Err(io::Error::other("Unexpected compressed swap device"));
    }
    Ok(dev)
}

pub fn setup(tablet: bool) -> io::Result<()> {
    let sys = Path::new(ram64::SYS);
    if sys.exists() {
        let swaps = fs::read_to_string("/proc/swaps")?;
        if ram64::active(&swaps) {
            return Ok(());
        }
        let (physical, logical) =
            ram64::capacity(sys).ok_or_else(|| io::Error::other("Invalid RAM64 capacity"))?;
        check_device(sys, ram64::DEVICE)?;
        if unsafe { swapon(c"/dev/diamond-ram64".as_ptr(), 0x8000 | 100) } != 0 {
            return Err(io::Error::last_os_error());
        }
        eprintln!("Diamond RAM64: Hyper RAM {logical} bytes max, physical RAM {physical} bytes");
        return Ok(());
    }
    setup_zram(tablet)
}

fn setup_zram(tablet: bool) -> io::Result<()> {
    let sys = Path::new("/sys/block/zram0");
    if !sys.exists() || unsafe { getpagesize() } != PAGE as i32 {
        return Ok(());
    }
    // Never reset an existing device, including one used as a filesystem.
    if fs::read_to_string(sys.join("disksize"))?.trim() != "0" {
        return Ok(());
    }
    let total = ram64::physical(&fs::read_to_string("/proc/meminfo")?)
        .ok_or_else(|| io::Error::other("Missing MemTotal"))?;
    let Some(size) = fallback_capacity(total, tablet, &fs::read_to_string("/proc/swaps")?) else {
        return Ok(());
    };
    let dev = check_device(sys, DEVICE)?;
    let hyper = select_hyperram(sys);
    fs::write(sys.join("disksize"), size.to_string())?;
    let result = (|| {
        // Old kernels have disksize but no separate physical memory cap.
        if sys.join("mem_limit").exists() {
            fs::write(sys.join("mem_limit"), (total / 4).to_string())?;
        }
        let file = fs::OpenOptions::new().write(true).open(DEVICE)?;
        if file.metadata()?.rdev() != dev {
            return Err(io::Error::other("zram device changed"));
        }
        file.write_all_at(&swap_header(size), 0)?;
        drop(file);
        if unsafe { swapon(c"/dev/zram0".as_ptr(), 0x8000 | 100) } != 0 {
            return Err(io::Error::last_os_error());
        }
        let codec = if hyper { "Hyper RAM" } else { "kernel default" };
        eprintln!(
            "Diamond: compressed RAM swap online ({} MiB, {codec})",
            size / MIB
        );
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::write(sys.join("reset"), "1");
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hyperram_negotiates_only_an_advertised_backend() {
        let dir = std::env::temp_dir().join(format!("diamond-zram-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path = dir.join("comp_algorithm");
        assert!(!select_hyperram(&dir));
        fs::write(&path, "[lz4] hyperram2").unwrap();
        assert!(!select_hyperram(&dir));
        assert_eq!(fs::read_to_string(&path).unwrap(), "[lz4] hyperram2");
        fs::write(&path, "[lz4] hyperram zstd").unwrap();
        assert!(select_hyperram(&dir));
        assert_eq!(fs::read_to_string(&path).unwrap(), "hyperram");
        fs::remove_file(path).unwrap();
        fs::remove_dir(dir).unwrap();
    }

    #[test]
    fn tablet_swap_is_only_for_small_devices_without_swap() {
        let empty = "Filename Type Size Used Priority\n";
        assert_eq!(
            fallback_capacity(431 * MIB, true, empty),
            Some(431 * MIB / 2)
        );
        assert_eq!(
            fallback_capacity(512 * MIB, true, "Filename\n/dev/other partition 1 0 1\n"),
            None
        );
        assert_eq!(fallback_capacity(2 * 1024 * MIB, true, empty), None);
        assert_eq!(
            fallback_capacity(2 * 1024 * MIB, false, empty),
            Some(1024 * MIB)
        );
        assert_eq!(fallback_capacity(96 * MIB, false, empty), None);
    }

    #[test]
    fn header_excludes_the_first_page() {
        let size = fallback_capacity(441_377 * 1024, true, "Filename\n").unwrap();
        let header = swap_header(size);
        assert_eq!(size % PAGE as u64, 0);
        assert_eq!(
            u32::from_le_bytes(header[1028..1032].try_into().unwrap()) as u64 + 1,
            size / PAGE as u64
        );
        assert_eq!(&header[PAGE - 10..], b"SWAPSPACE2");
    }
}
