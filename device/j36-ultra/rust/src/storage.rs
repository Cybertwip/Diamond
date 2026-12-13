// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{
    ffi::CString,
    fs::{self, File, Metadata, OpenOptions},
    io::{self, Read, Write},
    os::unix::{ffi::OsStrExt, fs::MetadataExt},
    path::{Path, PathBuf},
    sync::{Arc, atomic::{AtomicU64, Ordering}},
};

#[derive(Clone)]
pub struct Selection {
    pub path: PathBuf,
    file: Arc<File>,
}

impl Selection {
    pub fn new(path: PathBuf) -> io::Result<Self> {
        let metadata = fs::symlink_metadata(&path)?;
        if !metadata.is_file() && !metadata.is_dir() {
            return Err(io::Error::other("Unsupported file type"));
        }
        // FAT inode numbers can change as soon as the dentry is evicted.
        // Pin this inode across navigation, then verify the current path on use.
        let file = Arc::new(File::open(&path)?);
        let opened = file.metadata()?;
        if (metadata.dev(), metadata.ino()) != (opened.dev(), opened.ino()) {
            return Err(io::Error::other("Storage selection changed"));
        }
        Ok(Self { path, file })
    }

    fn verify(&self, path: &Path) -> io::Result<Metadata> {
        let metadata = fs::symlink_metadata(path)?;
        let selected = self.file.metadata()?;
        if (metadata.dev(), metadata.ino()) != (selected.dev(), selected.ino()) {
            return Err(io::Error::other("Storage selection changed"));
        }
        Ok(metadata)
    }
}

// Open directory handles keep a transfer on its original mount if the device
// is unplugged and another volume appears at the same mount point.
struct Directory {
    file: File,
    path: PathBuf,
}

impl Directory {
    fn open(path: &Path) -> io::Result<Self> {
        let file = File::open(path)?;
        let metadata = file.metadata()?;
        if !metadata.is_dir() || (path.starts_with("/storage") && metadata.dev() == fs::metadata("/storage")?.dev()) {
            return Err(io::Error::other("Storage directory unavailable"));
        }
        #[cfg(target_os = "linux")]
        let path = {
            use std::os::fd::AsRawFd;
            PathBuf::from(format!("/proc/self/fd/{}", file.as_raw_fd()))
        };
        #[cfg(not(target_os = "linux"))]
        let path = path.to_owned();
        Ok(Self { file, path })
    }
}

fn rename_new(source: &Path, target: &Path) -> io::Result<()> {
    use std::os::raw::{c_char, c_int, c_uint};
    let source = CString::new(source.as_os_str().as_bytes())?;
    let target = CString::new(target.as_os_str().as_bytes())?;
    #[cfg(target_os = "linux")]
    const AT_FDCWD: c_int = -100;
    #[cfg(target_os = "linux")]
    const RENAME_NOREPLACE: c_uint = 1;
    #[cfg(all(target_os = "linux", target_arch = "arm"))]
    let result = {
        use std::os::raw::c_long;
        extern "C" { fn syscall(number: c_long, ...) -> c_long; }
        let (source, target): (*const c_char, *const c_char) = (source.as_ptr(), target.as_ptr());
        // ARM EABI __NR_renameat2. The static musl runtime has no wrapper.
        unsafe { syscall(382, AT_FDCWD, source, AT_FDCWD, target, RENAME_NOREPLACE) }
    };
    #[cfg(all(target_os = "linux", not(target_arch = "arm")))]
    let result = {
        extern "C" {
            fn renameat2(old_dir: c_int, old: *const c_char, new_dir: c_int, new: *const c_char, flags: c_uint) -> c_int;
        }
        unsafe { renameat2(AT_FDCWD, source.as_ptr(), AT_FDCWD, target.as_ptr(), RENAME_NOREPLACE) }
    };
    #[cfg(target_os = "macos")]
    let result = {
        extern "C" { fn renamex_np(old: *const c_char, new: *const c_char, flags: c_uint) -> c_int; }
        unsafe { renamex_np(source.as_ptr(), target.as_ptr(), 4) } // RENAME_EXCL
    };
    if result == 0 { Ok(()) } else { Err(io::Error::last_os_error()) }
}

fn remove(path: &Path, metadata: &Metadata) -> io::Result<()> {
    if metadata.is_dir() { fs::remove_dir_all(path) } else { fs::remove_file(path) }
}

fn source_parts(selection: &Selection) -> io::Result<(Directory, PathBuf)> {
    let parent = selection.path.parent().ok_or_else(|| io::Error::other("Invalid storage selection"))?;
    let name = selection.path.file_name().ok_or_else(|| io::Error::other("Invalid storage name"))?;
    let parent = Directory::open(parent)?;
    let source = parent.path.join(name);
    Ok((parent, source))
}

pub fn delete(selection: &Selection) -> io::Result<()> {
    check_transfer_state()?;
    let (parent, source) = source_parts(selection)?;
    remove(&source, &selection.verify(&source)?)?;
    parent.file.sync_all()
}

#[derive(Default)]
pub struct CopyProgress {
    // Store total + 1 so a zero-byte job is distinct from directory discovery.
    total: AtomicU64,
    written: AtomicU64,
}

impl CopyProgress {
    pub fn percent(&self) -> Option<u32> {
        let total = self.total.load(Ordering::Acquire).checked_sub(1)?;
        let written = self.written.load(Ordering::Relaxed);
        // The worker still has to sync and publish the destination.
        Some(((u128::from(written) * 100 / u128::from(total.max(1))).min(99)) as u32)
    }
}

fn transfer_size(source: &Path, metadata: Metadata) -> io::Result<u64> {
    check_transfer_state()?;
    if metadata.is_file() { return Ok(metadata.len()); }
    if !metadata.is_dir() { return Err(io::Error::other("Copies support files and directories")); }
    let mut size = 0u64;
    for entry in fs::read_dir(source)? {
        let entry = entry?;
        size = size.saturating_add(transfer_size(&entry.path(), entry.metadata()?)?);
    }
    Ok(size)
}

fn copy_entry(source: &Path, target: &Path, buffer: &mut [u8], progress: &CopyProgress) -> io::Result<()> {
    check_transfer_state()?;
    let kind = fs::symlink_metadata(source)?.file_type();
    if kind.is_dir() {
        fs::create_dir(target)?;
        for entry in fs::read_dir(source)? {
            let entry = entry?;
            copy_entry(&entry.path(), &target.join(entry.file_name()), buffer, progress)?;
        }
        #[cfg(not(target_os = "linux"))]
        File::open(target)?.sync_all()?;
    } else if kind.is_file() {
        let mut source = File::open(source)?;
        let mut target = OpenOptions::new().write(true).create_new(true).open(target)?;
        loop {
            check_transfer_state()?;
            let size = source.read(buffer)?;
            if size == 0 { break; }
            target.write_all(&buffer[..size])?;
            progress.written.fetch_add(size as u64, Ordering::Relaxed);
        }
        #[cfg(not(target_os = "linux"))]
        target.sync_all()?;
    } else {
        return Err(io::Error::other("Copies support files and directories"));
    }
    Ok(())
}

fn check_transfer_state() -> io::Result<()> {
    if Path::new("/power-transition").exists() {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "Power transition"));
    }
    if Path::new("/storage-cancel").exists() {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "Storage mode changed"));
    }
    Ok(())
}

pub enum Transfer {
    Complete,
    SourceCleanupFailed(io::Error),
}

pub fn paste(selection: &Selection, destination: &Path, cut: bool, progress: &CopyProgress) -> io::Result<Transfer> {
    check_transfer_state()?;
    let (parent, source) = source_parts(selection)?;
    let metadata = selection.verify(&source)?;
    let destination_path = destination;
    let destination = Directory::open(destination_path)?;
    let verify_destination = || {
        let current = fs::metadata(destination_path)?;
        let original = destination.file.metadata()?;
        if (current.dev(), current.ino()) != (original.dev(), original.ino()) {
            return Err(io::Error::other("Destination volume changed"));
        }
        Ok(())
    };
    if metadata.is_dir() && destination.path.canonicalize()?.starts_with(source.canonicalize()?) {
        return Err(io::Error::other("Cannot paste a directory inside itself"));
    }
    let target = destination.path.join(source.file_name().unwrap());
    if fs::symlink_metadata(&target).is_ok() {
        return Err(io::Error::new(io::ErrorKind::AlreadyExists, "Destination already exists"));
    }
    if cut && metadata.dev() == destination.file.metadata()?.dev() {
        rename_new(&source, &target)?;
        destination.file.sync_all()?;
        parent.file.sync_all()?;
        return Ok(Transfer::Complete);
    }

    let total = transfer_size(&source, metadata)?;
    progress.total.store(total.saturating_add(1), Ordering::Release);
    // Prepare the complete copy on the destination filesystem before showing
    // it under its final name or removing the original after a cross-volume cut.
    static NEXT_COPY: AtomicU64 = AtomicU64::new(0);
    let scratch = loop {
        let sequence = NEXT_COPY.fetch_add(1, Ordering::Relaxed);
        let path = destination.path.join(format!(".diamond-copy-{}-{sequence}", std::process::id()));
        match fs::create_dir(&path) {
            Ok(()) => break path,
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error),
        }
    };
    let pending = scratch.join("entry");
    let result = copy_entry(&source, &pending, &mut vec![0; 128 * 1024], progress)
        .and_then(|()| {
            // Flush the staged tree in one pass. This directory fd was open
            // before copying, so syncfs also reports intervening writeback errors.
            #[cfg(target_os = "linux")]
            {
                use std::os::fd::AsRawFd;
                extern "C" { fn syncfs(fd: std::os::raw::c_int) -> std::os::raw::c_int; }
                if unsafe { syncfs(destination.file.as_raw_fd()) } < 0 { return Err(io::Error::last_os_error()); }
            }
            check_transfer_state()
        })
        .and_then(|()| { selection.verify(&selection.path)?; verify_destination() })
        .and_then(|()| rename_new(&pending, &target));
    let cleanup = fs::remove_dir_all(&scratch);
    result?;
    if let Err(error) = cleanup { eprintln!("Diamond: copy staging cleanup: {error}"); }
    destination.file.sync_all()?;
    if cut {
        if let Err(error) = verify_destination().and_then(|()| check_transfer_state())
            .and_then(|()| selection.verify(&selection.path))
            .and_then(|_| selection.verify(&source)).and_then(|metadata| remove(&source, &metadata))
            .and_then(|()| parent.file.sync_all()) {
            return Ok(Transfer::SourceCleanupFailed(error));
        }
    }
    Ok(Transfer::Complete)
}
