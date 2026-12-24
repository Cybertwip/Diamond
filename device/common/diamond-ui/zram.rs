// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Volatile compressed swap shared by early init and memory-constrained tablets.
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

fn capacity(total: u64, app_start: bool, swaps: &str) -> Option<u64> {
    // Tablets with their own swap policy already have memory backing.
    if app_start && (total > 1024 * MIB || swaps.lines().skip(1).any(|s| !s.trim().is_empty())) {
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

pub fn setup(app_start: bool) -> io::Result<()> {
    let sys = Path::new("/sys/block/zram0");
    if !sys.exists() || unsafe { getpagesize() } != PAGE as i32 {
        return Ok(());
    }
    // Never reset an existing device, including one used as a filesystem.
    if fs::read_to_string(sys.join("disksize"))?.trim() != "0" {
        return Ok(());
    }
    let total = fs::read_to_string("/proc/meminfo")?
        .lines()
        .find_map(|line| {
            line.strip_prefix("MemTotal:")?
                .split_whitespace()
                .next()?
                .parse::<u64>()
                .ok()
        })
        .ok_or_else(|| io::Error::other("Missing MemTotal"))?
        * 1024;
    let Some(size) = capacity(total, app_start, &fs::read_to_string("/proc/swaps")?) else {
        return Ok(());
    };
    let node = fs::symlink_metadata(DEVICE)?;
    let dev = node.rdev();
    let identity = format!(
        "{}:{}",
        (dev >> 8) & 4095,
        (dev & 255) | ((dev >> 12) & 0xfffff00)
    );
    if !node.file_type().is_block_device()
        || fs::read_to_string(sys.join("dev"))?.trim() != identity
    {
        return Err(io::Error::other("Unexpected zram device"));
    }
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
        assert_eq!(capacity(431 * MIB, true, empty), Some(431 * MIB / 2));
        assert_eq!(
            capacity(512 * MIB, true, "Filename\n/dev/other partition 1 0 1\n"),
            None
        );
        assert_eq!(capacity(2 * 1024 * MIB, true, empty), None);
        assert_eq!(capacity(2 * 1024 * MIB, false, empty), Some(1024 * MIB));
        assert_eq!(capacity(96 * MIB, false, empty), None);
    }

    #[test]
    fn header_excludes_the_first_page() {
        let size = capacity(441_377 * 1024, true, "Filename\n").unwrap();
        let header = swap_header(size);
        assert_eq!(size % PAGE as u64, 0);
        assert_eq!(
            u32::from_le_bytes(header[1028..1032].try_into().unwrap()) as u64 + 1,
            size / PAGE as u64
        );
        assert_eq!(&header[PAGE - 10..], b"SWAPSPACE2");
    }
}
