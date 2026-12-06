// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Private, opt-in Linux hibernation for SD installations.
use std::{fs, io, os::fd::AsRawFd, os::unix::fs::{FileExt, OpenOptionsExt}, path::Path};

const PAGE: usize = 4096;
const SIZE: u64 = 1280 * 1024 * 1024;
const SWAP: &str = "/usb/storage/warm-boot.swap";
const READY: &str = "/usb/storage/warm-boot.ready";
const ID: &str = "/firmware-id";
const SYSTEM_ID: &str = "/usb/system/firmware-id";

#[repr(C)]
#[derive(Default)]
struct Extent {
    logical: u64, physical: u64, length: u64, reserved: [u64; 2], flags: u32, reserved2: [u32; 3],
}
#[repr(C)]
struct Fiemap {
    start: u64, length: u64, flags: u32, mapped: u32, count: u32, reserved: u32, extent: Extent,
}
fn offset(file: &fs::File) -> io::Result<u64> {
    // FS_IOC_FIEMAP returns byte offsets relative to the filesystem block device.
    let mut map = Fiemap { start: 0, length: PAGE as u64, flags: 0, mapped: 0, count: 1, reserved: 0, extent: Extent::default() };
    if unsafe { super::ioctl(file.as_raw_fd(), 0xc020660b, &mut map) } != 0 {
        return Err(io::Error::last_os_error());
    }
    let e = map.extent;
    // The header must be a written, aligned, private physical page. The kernel
    // validates all remaining extents when activating the swapfile.
    if map.mapped != 1 || e.logical != 0 || e.physical == 0 || e.physical % PAGE as u64 != 0
        || e.length < PAGE as u64 || e.flags & !1 != 0 {
        return Err(io::Error::other("Invalid swap header extent"));
    }
    Ok(e.physical / PAGE as u64)
}

fn firmware_id() -> io::Result<String> {
    let id = fs::read_to_string(ID)?;
    if id.trim().len() != 64 || !id.trim().bytes().all(|c| c.is_ascii_hexdigit())
        || fs::read_to_string(SYSTEM_ID)? != id {
        return Err(io::Error::other("System and kernel firmware differ"));
    }
    Ok(id.trim().into())
}

fn identity(name: &str) -> io::Result<String> {
    let path = Path::new("/sys/class/block").join(name).canonicalize()?;
    let disk = if path.join("partition").exists() { path.parent().ok_or_else(|| io::Error::other("Missing SD parent"))? } else { &path };
    let cid = fs::read_to_string(disk.join("device/cid"))?;
    if cid.trim().len() != 32 || !cid.trim().bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err(io::Error::other("Invalid SD identity"));
    }
    let superblock = superblock(name)?;
    let uuid = superblock[104..120].iter().map(|byte| format!("{byte:02x}")).collect::<String>();
    Ok(format!("{} {} {}\n", firmware_id()?, cid.trim(), uuid))
}

fn superblock(name: &str) -> io::Result<[u8; 1024]> {
    let mut bytes = [0; 1024];
    fs::File::open(Path::new("/dev").join(name))?.read_exact_at(&mut bytes, 1024)?;
    if bytes[56..58] != [0x53, 0xef] {
        return Err(io::Error::other("Invalid warm boot filesystem"));
    }
    Ok(bytes)
}

fn clean_filesystem(name: &str) -> io::Result<()> {
    let bytes = superblock(name)?;
    let state = u16::from_le_bytes(bytes[58..60].try_into().unwrap());
    let incompat = u32::from_le_bytes(bytes[96..100].try_into().unwrap());
    if state != 1 || incompat & 4 != 0 {
        return Err(io::Error::other("Warm boot requires a clean ext4 filesystem"));
    }
    Ok(())
}

fn device_number(name: &str) -> io::Result<String> {
    let value = fs::read_to_string(Path::new("/sys/class/block").join(name).join("dev"))?;
    let (major, minor) = value.trim().split_once(':').ok_or_else(|| io::Error::other("Invalid resume device"))?;
    if major.parse::<u32>().is_err() || minor.parse::<u32>().is_err() { return Err(io::Error::other("Invalid resume device")); }
    Ok(value.trim().into())
}

fn enabled() -> bool {
    Path::new("/sys/power/resume_offset").exists()
        && super::layout::preferences_ready()
        && mixos_j36::preferences::read(Path::new(super::layout::settings()))
            .is_ok_and(|fields| fields.get("warm_boot").is_none_or(|value| value == "1"))
        && !super::boot_option("noresume")
}

#[cfg(target_os = "linux")]
pub fn space_to_reserve(name: &str) -> u64 {
    if requested(name) && !Path::new(SWAP).is_file() { SIZE } else { 0 }
}

pub fn requested(name: &str) -> bool { enabled() && identity(name).is_ok() }

// Called only while the system volume is mounted read-only with noload.
// The caller unmounts it before invoking Linux's resume interface.
pub fn probe(name: &str) -> Option<(String, u64)> {
    let marker = fs::read_to_string(READY).ok()?;
    if super::boot_option("noresume") || marker != identity(name).ok()? { return None; }
    clean_filesystem(name).ok()?;
    if !fs::symlink_metadata(SWAP).ok()?.file_type().is_file() { return None; }
    let file = fs::File::open(SWAP).ok()?;
    if file.metadata().ok()?.len() != SIZE { return None; }
    let mut sig = [0; 10];
    file.read_exact_at(&mut sig, (PAGE - 10) as u64).ok()?;
    if &sig != b"S1SUSPEND\0" { return None; }
    Some((device_number(name).ok()?, offset(&file).ok()?))
}

pub fn resume(device: &str, pages: u64) -> io::Result<()> {
    fs::write("/sys/power/resume_offset", pages.to_string())?;
    fs::write("/sys/power/resume", device)
}

pub fn invalidate() -> io::Result<()> {
    match fs::remove_file(READY) {
        Ok(()) => fs::File::open("/usb/storage")?.sync_all(),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error),
    }
}

#[cfg(target_os = "linux")]
extern "C" { fn swapon(path: *const std::os::raw::c_char, flags: std::os::raw::c_int) -> std::os::raw::c_int; fn swapoff(path: *const std::os::raw::c_char) -> std::os::raw::c_int; }
fn swap_active(active: bool) -> io::Result<()> {
    #[cfg(target_os = "linux")]
    {
        let path = std::ffi::CString::new(SWAP).unwrap();
        let result = unsafe { if active { swapon(path.as_ptr(), 0) } else { swapoff(path.as_ptr()) } };
        if result == 0 { Ok(()) } else { Err(io::Error::last_os_error()) }
    }
    #[cfg(not(target_os = "linux"))]
    { let _ = active; Err(io::Error::other("Linux swap required")) }
}

fn prepare() -> io::Result<u64> {
    invalidate()?;
    let exists = match fs::symlink_metadata(SWAP) {
        Ok(meta) if meta.file_type().is_file() && meta.len() == SIZE => true,
        Ok(_) => return Err(io::Error::other("Unexpected existing warm boot file")),
        Err(e) if e.kind() == io::ErrorKind::NotFound => false,
        Err(e) => return Err(e),
    };
    if !exists && super::share_capacity()?.saturating_mul(2) < SIZE + 128 * 1024 * 1024 {
        return Err(io::Error::other("Insufficient private space for warm boot"));
    }
    let mut options = fs::OpenOptions::new();
    options.read(true).write(true).mode(0o600);
    if !exists { options.create_new(true); }
    let file = options.open(SWAP)?;
    if !exists {
        let error = unsafe { super::posix_fallocate(file.as_raw_fd(), 0, SIZE as i64) };
        if error != 0 { drop(file); let _ = fs::remove_file(SWAP); return Err(io::Error::from_raw_os_error(error)); }
    }
    // Linux swap version 1, one 4 KiB header, no bad pages.
    let mut header = [0u8; PAGE];
    header[1024..1028].copy_from_slice(&1u32.to_le_bytes());
    header[1028..1032].copy_from_slice(&((SIZE / PAGE as u64 - 1) as u32).to_le_bytes());
    header[PAGE-10..].copy_from_slice(b"SWAPSPACE2");
    file.write_all_at(&header, 0)?;
    file.sync_all()?;
    fs::File::open("/usb/storage")?.sync_all()?;
    offset(&file)
}

/// Returns only on failure or after restoring the hibernated kernel. All apps,
/// writable USB exports and removable-media workers must already be closed.
pub fn hibernate(name: &str, restart: bool) -> io::Result<()> {
    let id = identity(name)?;
    let pages = prepare()?;
    // Select the explicit SD swapfile; the header is normal swap at this point,
    // so the resume probe cannot restore an old image.
    resume(&device_number(name)?, pages)?;
    swap_active(true)?;
    let mut read_only = false;
    let result = (|| -> io::Result<()> {
        fs::write("/sys/power/disk", if restart { "reboot" } else { "shutdown" })?;
        fs::write(READY, id)?;
        fs::File::open(READY)?.sync_all()?;
        fs::File::open("/usb/storage")?.sync_all()?;
        unsafe { super::sync(); }
        // Do not save a snapshot with a dirty filesystem journal. If ext4
        // cannot remount with the active swapfile, fall back to a cold boot.
        super::mount_fs("none", "/usb", "ext4", super::MEDIA_MOUNT_FLAGS | super::MS_REMOUNT | super::MS_RDONLY)?;
        read_only = true;
        clean_filesystem(name)?;
        fs::write("/sys/power/state", "disk")
    })();
    // The kernel returns here when restored, or if it could not hibernate.
    let deactivated = swap_active(false);
    let writable = if read_only {
        super::mount_fs("none", "/usb", "ext4", super::MEDIA_MOUNT_FLAGS | super::MS_REMOUNT)
    } else { Ok(()) };
    let invalidated = writable.and_then(|()| invalidate());
    result.and(deactivated).and(invalidated)
}
