// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Invoked by the card service only while the gadget is detached.
use diamond_j36::share_disk::{attach_loop, format_new, share_partition};
use std::{
    ffi::CString,
    fs::{self, DirBuilder, File, OpenOptions},
    io,
    os::{
        fd::AsRawFd,
        raw::{c_char, c_int, c_ulong, c_void},
        unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt},
    },
    path::Path,
};

extern "C" {
    fn posix_fallocate(fd: c_int, offset: i64, bytes: i64) -> c_int;
    fn linkat(old: c_int, a: *const c_char, new: c_int, b: *const c_char, flags: c_int) -> c_int;
    fn mount(
        source: *const c_char,
        target: *const c_char,
        kind: *const c_char,
        flags: c_ulong,
        data: *const c_void,
    ) -> c_int;
}

const CARD: &str = "/storage/.diamond-card";
const STORE: &str = "/storage/.diamond-card/storage";
const IMAGE: &str = "/storage/.diamond-card/storage/share.img";

fn format_library(file: &File, bytes: u64) -> io::Result<()> {
    format_new(
        file,
        bytes,
        b"DIAMOND    ",
        [
            b"MEDIA      ",
            b"ANDROID    ",
            b"WINDOWS    ",
            b"BOOKS      ",
            b"VIRTUA     ",
            b"GAMES      ",
            b"DOWNLO~1   ",
        ],
    )
}

// fuse2fs on older kernels has neither O_TMPFILE nor fallocate. This path
// runs only on the newly formatted, private mount before it is published.
pub(super) fn seed(bytes: u64) -> io::Result<()> {
    if !super::ACTIONS_USB
        || !(36 << 20..=u64::from(u32::MAX) * 512).contains(&bytes)
        || bytes % 512 != 0
        || !fs::read_to_string("/proc/self/mountinfo")?
            .lines()
            .any(|line| {
                let fields: Vec<_> = line.split_ascii_whitespace().collect();
                fields.get(4) == Some(&CARD)
                    && line.contains(" - fuse")
                    && fields
                        .get(5)
                        .is_some_and(|s| s.split(',').any(|v| v == "rw"))
            })
    {
        return Err(io::Error::other("Expected a new writable SD mount"));
    }
    DirBuilder::new().mode(0o700).create(STORE)?;
    let file = OpenOptions::new()
        .create_new(true)
        .read(true)
        .write(true)
        .mode(0o600)
        .open(IMAGE)?;
    file.set_len(bytes)?;
    format_library(&file, bytes)?;
    file.sync_all()?;
    if share_partition(&file)?.is_none() {
        return Err(io::Error::other("Incomplete SD library"));
    }
    Ok(())
}

// Create only an unnamed, fully allocated file. A crash before publication
// releases all its blocks. Never replace, resize or format an existing image.
fn create(bytes: u64) -> io::Result<File> {
    if !(36 << 20..=u64::from(u32::MAX) * 512).contains(&bytes) || bytes % 512 != 0 {
        return Err(io::Error::other("Insufficient space for DIAMOND"));
    }
    let directory = File::open(STORE)?;
    let directory_flag = if cfg!(target_arch = "arm") {
        0o40000
    } else {
        0o200000
    };
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .mode(0o600)
        .custom_flags(0o20000000 | directory_flag)
        .open(STORE)?; // O_TMPFILE
    let rc = unsafe { posix_fallocate(file.as_raw_fd(), 0, bytes as i64) };
    if rc != 0 {
        return Err(io::Error::from_raw_os_error(rc));
    }
    format_library(&file, bytes)?;
    file.sync_all()?;
    if unsafe {
        linkat(
            file.as_raw_fd(),
            c"".as_ptr(),
            directory.as_raw_fd(),
            c"share.img".as_ptr(),
            0x1000,
        )
    } != 0
    {
        return Err(io::Error::last_os_error());
    }
    directory.sync_all()?;
    Ok(file)
}

pub(super) fn mount_library(bytes: u64) -> io::Result<()> {
    // A second invocation must never mount another loop over a live share.
    let mounts = fs::read_to_string("/proc/self/mountinfo")?;
    let mounted = mounts.lines().any(|line| {
        let fields: Vec<_> = line.split_ascii_whitespace().collect();
        fields.get(3) == Some(&"/")
            && fields.get(4) == Some(&CARD)
            && line.contains(" - ext4 /dev/mmcblk1")
    });
    if !mounted
        || mounts
            .lines()
            .any(|l| l.split_ascii_whitespace().nth(4) == Some(super::SD_CARD))
        || Path::new("/sys/kernel/config/usb_gadget/diamond-pc/functions/mass_storage.share")
            .exists()
    {
        return Err(io::Error::other(
            "SD library is not available for local mount",
        ));
    }
    match DirBuilder::new().mode(0o700).create(STORE) {
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
        result => result?,
    }
    let dir = fs::symlink_metadata(STORE)?;
    if !dir.is_dir() || dir.dev() != fs::metadata(CARD)?.dev() {
        return Err(io::Error::other("Invalid SD storage directory"));
    }
    let file = match fs::symlink_metadata(IMAGE) {
        Ok(m)
            if m.is_file()
                && m.nlink() == 1
                && m.dev() == dir.dev()
                && m.blocks() * 512 >= m.len() =>
        {
            OpenOptions::new().read(true).write(true).open(IMAGE)?
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => create(bytes)?,
        _ => {
            return Err(io::Error::other(
                "Invalid existing SD library. Left untouched.",
            ))
        }
    };
    let partition = share_partition(&file)?
        .ok_or_else(|| io::Error::other("Missing public FAT32 partition"))?;
    let (device, _handle) = attach_loop(&file, Some(partition))?;
    let source = CString::new(device).unwrap();
    // Local consumers read the public FAT volume. Their writable profiles
    // remain on the private ext4 mount, outside the exported disk.
    // Keep the base mount noexec. A read-only Virtua inbox bind needs
    // executable file modes for native Linux programs on FAT.
    if unsafe {
        mount(
            source.as_ptr(),
            c"/storage/SD".as_ptr(),
            c"vfat".as_ptr(),
            1 | 2 | 4 | 8,
            c"utf8=1,dmask=0022,fmask=0022".as_ptr().cast(),
        )
    } != 0
    {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(test)]
#[test]
fn finder_disk_matches_tablet_browser() -> io::Result<()> {
    use std::os::unix::fs::FileExt;
    let path = std::env::temp_dir().join(format!("diamond-tablet-{}.img", std::process::id()));
    let file = OpenOptions::new()
        .create_new(true)
        .read(true)
        .write(true)
        .open(&path)?;
    fs::remove_file(&path)?;
    let bytes = 64 << 20;
    file.set_len(bytes)?;
    format_library(&file, bytes)?;
    assert_eq!(share_partition(&file)?, Some((1 << 20, bytes - (1 << 20))));
    let mut label = [0; 11];
    file.read_exact_at(&mut label, (1 << 20) + 71)?;
    assert_eq!(&label, b"DIAMOND    ");
    let image = format!("/proc/self/fd/{}", file.as_raw_fd());
    let root = Path::new(super::SD_CARD);
    let entries = diamond_j36::virtua::list(Path::new(&image), root, root)?;
    assert_eq!(entries.len(), 7);
    for folder in [
        "android",
        "windows",
        "media",
        "books",
        "virtua",
        "games",
        "downloads",
    ] {
        assert!(entries.contains(&(root.join(folder), true)));
    }
    Ok(())
}
