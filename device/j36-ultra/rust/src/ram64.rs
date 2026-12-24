// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The driver owns the logical limit. Disk swap and other compressors must
//! never inflate the physical memory or be mistaken for an active RAM64 disk.
use std::{fs, path::Path};

pub const SYS: &str = "/sys/block/diamond-ram64";
pub const DEVICE: &str = "/dev/diamond-ram64";
pub const FACTOR: u64 = 16;
const MIB: u64 = 1024 * 1024;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Memory {
    pub physical_bytes: Option<u64>,
    pub hyperram_bytes: Option<u64>,
    pub active: bool,
}

pub fn physical(meminfo: &str) -> Option<u64> {
    let mut fields = meminfo
        .lines()
        .find_map(|line| line.strip_prefix("MemTotal:"))?
        .split_whitespace();
    let kib = fields.next()?.parse::<u64>().ok()?;
    if kib == 0 || fields.next()? != "kB" {
        return None;
    }
    kib.checked_mul(1024)
}

pub fn active(swaps: &str) -> bool {
    swaps
        .lines()
        .any(|line| line.split_whitespace().next() == Some(DEVICE))
}

pub fn capacity(sys: &Path) -> Option<(u64, u64)> {
    let read = |name: &str| {
        fs::read_to_string(sys.join(name))
            .ok()?
            .trim()
            .parse::<u64>()
            .ok()
    };
    let physical = read("physical_bytes")?;
    let logical = read("hyperram_bytes")?;
    (physical != 0
        && physical.checked_mul(FACTOR)? == logical
        && read("size")?.checked_mul(512)? == logical)
        .then_some((physical, logical))
}

impl Memory {
    pub fn read() -> Self {
        if let Some((physical, logical)) = capacity(Path::new(SYS)) {
            return Self {
                physical_bytes: Some(physical),
                hyperram_bytes: Some(logical),
                active: fs::read_to_string("/proc/swaps").is_ok_and(|text| active(&text)),
            };
        }
        Self {
            physical_bytes: fs::read_to_string("/proc/meminfo")
                .ok()
                .and_then(|s| physical(&s)),
            ..Self::default()
        }
    }

    pub fn rows(self) -> [(String, String); 2] {
        let gib = |bytes: u64| bytes as f64 / (1024 * MIB) as f64;
        let hyper = match (self.hyperram_bytes, self.active) {
            (Some(bytes), true) => format!("{:.2} GiB max ({FACTOR}x)", gib(bytes)),
            (Some(bytes), false) => format!("{:.2} GiB max ({FACTOR}x, offline)", gib(bytes)),
            // Keep the target distinct from kernel-backed capacity on stock images.
            (None, _) => self
                .physical_bytes
                .and_then(|b| b.checked_mul(FACTOR))
                .map_or_else(
                    || "Unavailable".into(),
                    |bytes| format!("{:.2} GiB target ({FACTOR}x, offline)", gib(bytes)),
                ),
        };
        let ram = self.physical_bytes.map_or_else(
            || "Unavailable".into(),
            |bytes| format!("{} MiB", bytes / MIB),
        );
        [("Hyper RAM".into(), hyper), ("Physical RAM".into(), ram)]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn physical_memory_excludes_disk_swap_and_rejects_overflow() {
        assert_eq!(
            physical("SwapTotal: 9999 kB\nMemTotal: 524288 kB\n"),
            Some(512 * MIB)
        );
        assert_eq!(physical("MemTotal: 18446744073709551615 kB"), None);
        assert_eq!(physical("MemTotal: 0 kB"), None);
        assert_eq!(physical("MemTotal: 512 MB"), None);
        assert!(!active(
            "/dev/zram0 partition 100 0 100\n/dev/diamond-ram640 partition 200 0 10"
        ));
        assert!(active("/dev/diamond-ram64\tpartition 8388604 0 100"));
    }

    #[test]
    fn distinguish_the_16x_target_from_verified_active_capacity() {
        let dir = std::env::temp_dir().join(format!("diamond-ram64-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let physical = 1024 * MIB;
        let logical = 16 * physical;
        for (name, value) in [
            ("physical_bytes", physical),
            ("hyperram_bytes", logical),
            ("size", logical / 512),
        ] {
            fs::write(dir.join(name), value.to_string()).unwrap();
        }
        assert_eq!(capacity(&dir), Some((physical, logical)));
        fs::write(dir.join("size"), "1024").unwrap();
        assert_eq!(capacity(&dir), None);
        fs::remove_dir_all(&dir).unwrap();

        let mut memory = Memory {
            physical_bytes: Some(physical),
            ..Memory::default()
        };
        assert_eq!(Memory::default().rows()[0].1, "Unavailable");
        assert_eq!(memory.rows()[0].1, "16.00 GiB target (16x, offline)");
        memory.hyperram_bytes = Some(logical);
        assert!(memory.rows()[0].1.contains("offline"));
        memory.active = true;
        assert_eq!(memory.rows()[0].1, "16.00 GiB max (16x)");
        assert_eq!(memory.rows()[1].1, "1024 MiB");
    }
}
