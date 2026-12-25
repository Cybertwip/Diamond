// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Private CPU frames and GPU staging pixels for the shared Diamond dashboard.
//! Only complete, immutable frames can be parked. A missing driver or a full
//! pool leaves the original Arc in place. No active DMA mapping is involved.
use std::fs::{File, OpenOptions};
use std::os::unix::fs::{FileExt, FileTypeExt, MetadataExt};
use std::sync::Arc;

struct Backing {
    file: File,
    len: usize,
    page: usize,
}

impl Backing {
    fn save(bytes: &[u8], gpu: bool) -> Option<Self> {
        extern "C" {
            fn getpagesize() -> i32;
        }
        let page = usize::try_from(unsafe { getpagesize() }).ok()?;
        if !page.is_power_of_two() || bytes.len() < page {
            return None;
        }
        let name = if gpu { "hyper64-vram" } else { "hyper64-cpu" };
        let id = std::fs::read_to_string(format!("/sys/class/misc/{name}/dev")).ok()?;
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .open(format!("/dev/{name}"))
            .ok()?;
        let meta = file.metadata().ok()?;
        let dev = meta.rdev() as u64;
        let major = (dev >> 8) & 0xfff;
        let minor = (dev & 255) | ((dev >> 12) & 0xfffff00);
        if !meta.file_type().is_char_device() || id.trim() != format!("{major}:{minor}") {
            return None;
        }
        Self::write(file, bytes, page)
    }

    fn write(file: File, bytes: &[u8], page: usize) -> Option<Self> {
        for (i, src) in bytes.chunks(page).enumerate() {
            let mut tail;
            let data = if src.len() == page {
                src
            } else {
                tail = vec![0; page];
                tail[..src.len()].copy_from_slice(src);
                &tail
            };
            file.write_all_at(data, (i * page) as u64).ok()?;
        }
        Some(Self {
            file,
            len: bytes.len(),
            page,
        })
    }

    fn load(&self) -> Option<Arc<Vec<u8>>> {
        let size = self.len.div_ceil(self.page) * self.page;
        let mut bytes = Vec::new();
        bytes.try_reserve_exact(size).ok()?;
        bytes.resize(size, 0);
        for (i, dst) in bytes.chunks_mut(self.page).enumerate() {
            self.file.read_exact_at(dst, (i * self.page) as u64).ok()?;
        }
        bytes.truncate(self.len);
        Some(Arc::new(bytes))
    }
}

pub struct Frame {
    hot: Option<Arc<Vec<u8>>>,
    cold: Option<Backing>,
}

impl Frame {
    pub fn park(pixels: Arc<Vec<u8>>, gpu: bool) -> Self {
        let cold = Backing::save(&pixels, gpu);
        Self {
            hot: cold.is_none().then_some(pixels),
            cold,
        }
    }

    pub fn pixels(&mut self) -> Option<&Arc<Vec<u8>>> {
        if self.hot.is_none() {
            self.hot = self.cold.as_ref()?.load();
        }
        self.hot.as_ref()
    }

    pub fn hide(&mut self) {
        if self.cold.is_some() {
            self.hot = None;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parked_frame_restores_partial_tail_and_can_drop_hot_copy() {
        let path = std::env::temp_dir().join(format!("hyper64-{}", std::process::id()));
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .open(&path)
            .unwrap();
        std::fs::remove_file(path).unwrap();
        let bytes: Vec<u8> = (0..8307).map(|i| (i * 13) as u8).collect();
        let cold = Backing::write(file, &bytes, 4096).unwrap();
        let mut frame = Frame {
            hot: None,
            cold: Some(cold),
        };
        assert_eq!(**frame.pixels().unwrap(), bytes);
        frame.hide();
        assert!(frame.hot.is_none());
        assert_eq!(**frame.pixels().unwrap(), bytes);
        let mut fallback = Frame::park(Arc::new(vec![42]), false);
        fallback.hide();
        assert_eq!(**fallback.pixels().unwrap(), [42]);
    }

    #[test]
    fn both_kernel_caches_restore_when_present() {
        if !std::path::Path::new("/sys/block/diamond-ram64/hyper64_stats").exists() {
            return;
        }
        let bytes = Arc::new(vec![0x55u8; 65539]);
        for gpu in [false, true] {
            let mut frame = Frame::park(bytes.clone(), gpu);
            assert!(frame.hot.is_none());
            assert_eq!(frame.pixels(), Some(&bytes));
            frame.hide();
            assert_eq!(frame.pixels(), Some(&bytes));
        }
    }
}
