// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{ffi::c_void, fs::File, io, os::fd::AsRawFd, ptr};

#[cfg(all(target_os = "linux", target_env = "gnu", target_pointer_width = "32"))]
type FileOffset = i32;
#[cfg(not(all(target_os = "linux", target_env = "gnu", target_pointer_width = "32")))]
type FileOffset = i64;

extern "C" {
    fn mmap(addr: *mut c_void, len: usize, prot: i32, flags: i32, fd: i32, offset: FileOffset) -> *mut c_void;
    fn munmap(addr: *mut c_void, len: usize) -> i32;
}

/// Stop the kernel's static Microsoft producer only after the caller has a
/// complete replacement frame and owns the framebuffer lock. A kernel without
/// this optional producer needs no handoff; a rejected handoff must not be
/// followed by competing userspace writes.
pub fn release_kernel_splash() -> io::Result<()> {
    match std::fs::write("/sys/kernel/diamond_splash/handoff", "1") {
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        result => result,
    }
}

pub struct Scanout {
    address: *mut u8,
    len: usize,
}

impl Scanout {
    pub fn map(file: &File, len: usize, video_memory: usize) -> Option<Self> {
        if len == 0 || len > video_memory { return None; }
        // The J36 framebuffer exposes its native scanout as a shared, write-combined mapping.
        let address = unsafe { mmap(ptr::null_mut(), len, 2, 1, file.as_raw_fd(), 0) };
        if address as isize == -1 { return None; }
        if address.is_null() {
            unsafe { munmap(address, len); }
            return None;
        }
        Some(Self { address: address.cast(), len })
    }

    pub fn write(&mut self, offset: usize, pixels: &[u8]) -> io::Result<()> {
        if offset > self.len || pixels.len() > self.len - offset {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        unsafe { ptr::copy_nonoverlapping(pixels.as_ptr(), self.address.add(offset), pixels.len()); }
        Ok(())
    }
}

impl Drop for Scanout {
    fn drop(&mut self) { unsafe { munmap(self.address.cast(), self.len); } }
}
