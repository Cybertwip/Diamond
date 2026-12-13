// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Public microSD ownership when the runtime lives on the stock ANDROID slot.
use super::*;
use std::os::unix::fs::{symlink, FileTypeExt, MetadataExt};
#[path = "sd_erase.rs"]
mod sd_erase;
#[path = "sd_library_space.rs"]
mod sd_library_space;

const CARD: &str = layout::SD_ROOT;
// A confirmed whole-card erase belongs to the insertion, not to the USB
// session. Its child survives a Standard/PC/Charge handoff.
static FORMAT: std::sync::Mutex<Option<std::process::Child>> = std::sync::Mutex::new(None);

fn sd_volumes() -> io::Result<Vec<String>> {
    let mut volumes = Vec::new();
    for entry in fs::read_dir("/sys/class/block")?.flatten() {
        let path = entry.path();
        if media_kind(&path) != Some("SD") {
            continue;
        }
        if !path.join("partition").exists()
            && fs::read_dir(&path)?
                .flatten()
                .any(|child| child.path().join("partition").is_file())
        {
            continue;
        }
        if let Some(name) = entry.file_name().to_str() {
            volumes.push(format!("/dev/{name}"));
        }
    }
    // Prefer the data partition over the small EFI partition on GPT cards.
    volumes.sort_by_cached_key(|source| {
        let node = Path::new(source).file_name().unwrap();
        let sectors = fs::read_to_string(Path::new("/sys/class/block").join(node).join("size"))
            .ok().and_then(|s| s.trim().parse::<u64>().ok()).unwrap_or(0);
        (std::cmp::Reverse(sectors), source.clone())
    });
    Ok(volumes)
}

struct Library {
    source: String,
    backing: String,
    diskseq: String,
}

fn diskseq(source: &str) -> io::Result<String> {
    let sys = Path::new("/sys/class/block")
        .join(Path::new(source).file_name().unwrap())
        .canonicalize()?;
    let disk = if sys.join("partition").exists() {
        sys.parent().unwrap()
    } else {
        &sys
    };
    fs::read_to_string(disk.join("diskseq"))
}

// Keep the Mac/Windows mass-storage volume separate from the SD filesystem.
// Publish a fully allocated image atomically. An interrupted allocation leaves
// no directory entry, and cannot replace an existing library.
pub(super) fn public_image() -> io::Result<String> {
    use std::os::unix::fs::MetadataExt;
    let source = mounted_source(CARD).ok_or(io::ErrorKind::NotFound)?;
    let name = Path::new(&source).file_name().ok_or(io::ErrorKind::InvalidData)?;
    if media_kind(&Path::new("/sys/class/block").join(name)) != Some("SD") {
        return Err(io::Error::other("Deployment storage must be on the physical SD card"));
    }
    let (blocks, block_size) = ext4_size(&source)?;
    let public_target = (blocks * block_size / 2 / 512) * 512;
    let dir = Path::new(CARD).join("storage");
    fs::create_dir_all(&dir)?;
    let path = dir.join("share.img");
    match path.symlink_metadata() {
        Ok(m) => {
            if !m.is_file() || m.nlink() != 1 || share_partition(&fs::File::open(&path)?)?.is_none()
            {
                return Err(io::Error::other("Invalid existing VIRTUA library"));
            }
            if m.len() > public_target + (32 << 20) {
                sd_library_space::reserve_native_space(&path, public_target, available_bytes(c"/run/diamond-library-card")?)?;
            }
            let image = fs::OpenOptions::new().read(true).write(true).open(&path)?;
            let meta = image.metadata()?;
            if meta.blocks() * 512 < meta.len() {
                allocate_image(&image, meta.len())?;
            }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            let available = available_bytes(c"/run/diamond-library-card")?;
            // Keep independent space for native games while a PC owns VIRTUA.
            let bytes = ((available / 2) / 512)
                .min(u64::from(u32::MAX))
                * 512;
            if bytes < 36 << 20 {
                return Err(io::Error::other("Insufficient SD space for VIRTUA"));
            }
            // Linux includes the architecture-specific O_DIRECTORY bit in O_TMPFILE.
            let directory_flag = if cfg!(target_arch = "arm") { 0o40000 } else { 0o200000 };
            let file = fs::OpenOptions::new()
                .read(true)
                .write(true)
                .mode(0o600)
                .custom_flags(0o20000000 | directory_flag)
                .open(&dir)?; // Linux O_TMPFILE
            allocate_image(&file, bytes)?;
            format_share(&file, bytes)?;
            file.sync_all()?;
            extern "C" {
                fn linkat(
                    a: c_int,
                    p: *const c_char,
                    b: c_int,
                    q: *const c_char,
                    flags: c_int,
                ) -> c_int;
            }
            let directory = fs::File::open(&dir)?;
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
        }
        Err(error) => return Err(error),
    }
    Ok(path.to_string_lossy().into_owned())
}

fn allocate_image(file: &fs::File, bytes: u64) -> io::Result<()> {
    let mut offset = 0;
    while offset < bytes {
        check_storage_transition()?;
        let length = (bytes - offset).min(64 << 20);
        let rc = unsafe { posix_fallocate(file.as_raw_fd(), offset as i64, length as i64) };
        if rc != 0 { return Err(io::Error::from_raw_os_error(rc)); }
        offset += length;
    }
    Ok(())
}

fn clear_offer() {
    let _ = fs::remove_file(layout::SD_OFFER);
}

fn prepare_public_image() -> io::Result<String> {
    // Preallocation and FAT construction can span gigabytes. Keep failures
    // in this operation outside the process supervising the dashboard.
    let status = Command::new("/proc/self/exe").arg("--prepare-sd-library").status()?;
    if !status.success() { return Err(io::Error::other(format!("VIRTUA preparation exited with {status}"))); }
    Ok(format!("{CARD}/storage/share.img"))
}

fn removable_slot(disk: &Path) -> bool {
    !disk.join("partition").exists() && disk.ancestors().any(|p| {
        p.ends_with("11240000.mmc")
            || fs::read_link(p.join("of_node")).is_ok_and(|n| n.ends_with("mmc@11240000"))
    }) && fs::read_to_string(disk.join("device/type")).is_ok_and(|s| s.trim() == "SD")
}

fn offer_initialization(source: &str, sequence: &str) -> io::Result<()> {
    let name = Path::new(source).file_name().unwrap();
    let sys = Path::new("/sys/class/block").join(name).canonicalize()?;
    let disk = if sys.join("partition").exists() {
        sys.parent().unwrap()
    } else {
        &sys
    };
    if !removable_slot(disk) {
        clear_offer();
        return Ok(());
    }
    let card_sectors = fs::read_to_string(disk.join("size"))?.trim().parse::<u64>()
        .map_err(|_| io::Error::other("Invalid card size"))?;
    let disk_name = disk.file_name().ok_or_else(|| io::Error::other("Missing SD card name"))?;
    let identity = format!("erase-card-v1 {} {} {card_sectors}", disk_name.to_string_lossy(), sequence.trim());
    let token = match fs::read_to_string(layout::SD_OFFER) {
        Ok(saved) if saved.lines().next() == Some(&identity) => saved,
        _ => {
            let label = volume_label(source)
                .or_else(|| fs::read_to_string(disk.join("device/name")).ok()
                    .map(|s| s.trim().to_owned()).filter(|s| !s.is_empty()))
                .unwrap_or_else(|| "Unnamed SD card".into());
            let token = format!("{identity}\n{label}");
            fs::write("/run/diamond-sd-offer.tmp", &token)?;
            fs::rename("/run/diamond-sd-offer.tmp", layout::SD_OFFER)?;
            token
        }
    };
    let Ok(request) = fs::read_to_string(layout::SD_INITIALIZE) else {
        return Ok(());
    };
    fs::remove_file(layout::SD_INITIALIZE)?;
    if request != token {
        return Ok(());
    }
    check_storage_transition()?;
    let mut slot = FORMAT.lock().unwrap();
    if slot.is_none() {
        *slot = Some(Command::new("/proc/self/exe").arg("--format-sd").arg(disk_name)
            .arg(sequence.trim()).arg(card_sectors.to_string()).spawn()?);
    }
    Ok(())
}

fn formatting() -> io::Result<bool> {
    let mut slot = FORMAT.lock().unwrap();
    let Some(child) = slot.as_mut() else { return Ok(false) };
    let Some(status) = child.try_wait()? else { return Ok(true) };
    *slot = None;
    let _ = fs::remove_file(layout::SD_ERASE_PERCENT);
    let notice = if status.success() { "SD CARD FORMATTED" } else { "SD INITIALIZATION FAILED / REINSERT CARD TO RETRY" };
    let _ = fs::write("/storage-notice", notice);
    if !status.success() { return Err(io::Error::other(format!("SD formatter exited with {status}"))); }
    Ok(false)
}

pub(super) fn format_from_args() -> io::Result<()> {
    let mut args = std::env::args().skip(2);
    let name = args.next().filter(|s| Path::new(s).file_name().is_some_and(|n| n == s.as_str()))
        .ok_or_else(|| io::Error::other("Missing SD name"))?;
    let sequence = args.next().ok_or_else(|| io::Error::other("Missing SD sequence"))?;
    let sectors = args.next().and_then(|s| s.parse().ok()).ok_or_else(|| io::Error::other("Missing SD size"))?;
    let disk = Path::new("/sys/class/block").join(name).canonicalize()?;
    if !removable_slot(&disk) { return Err(io::Error::other("Card is outside the removable SD slot")); }
    initialize_card(&disk, &sequence, sectors)
}

fn initialize_card(disk: &Path, sequence: &str, sectors: u64) -> io::Result<()> {
    // O_EXCL on the parent also rejects mounted partitions. Keep this same
    // open description throughout the erase and format, including on unplug.
    let node = disk.file_name().ok_or_else(|| io::Error::other("Missing SD card name"))?;
    let file = fs::OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(0o200)
        .open(Path::new("/dev").join(node))?;
    let meta = file.metadata()?;
    let rdev = meta.rdev() as u64;
    let major = ((rdev >> 8) & 0xfff) | ((rdev >> 32) & 0xfffff000);
    let minor = (rdev & 0xff) | ((rdev >> 12) & 0xffffff00);
    let mut actual = 0u64;
    let mut bytes = 0u64;
    let blkgetsize64 = 0x80001272 | ((std::mem::size_of::<usize>() as c_ulong) << 16);
    if !meta.file_type().is_block_device()
        || fs::read_to_string(disk.join("dev"))?.trim() != format!("{major}:{minor}")
        || unsafe { ioctl(file.as_raw_fd(), 0x80081280u32 as c_ulong, &mut actual) } != 0
        || actual.to_string() != sequence.trim()
        || unsafe { ioctl(file.as_raw_fd(), blkgetsize64, &mut bytes) } != 0
        || bytes == 0 || Some(bytes) != sectors.checked_mul(512)
    {
        return Err(io::Error::other("SD card identity or capacity changed"));
    }
    let mut has_partitions = false;
    for entry in fs::read_dir(disk)? {
        let entry = entry?;
        if entry.path().join("partition").is_file() {
            has_partitions = true;
            // Check all partitions again under the exclusive claim. Discovery
            // normally mounts an existing ext4 library without offering a wipe.
            let path = Path::new("/dev").join(entry.file_name());
            require_unformatted(&fs::File::open(path)?)?;
        }
    }
    require_unformatted(&file)?;
    let (device, _handle) = attach_loop(&file, None)?;
    let formatter = || {
        let mut cmd = Command::new("/usb/system/apps/lib/ld-linux-armhf.so.3");
        cmd.args(["--library-path", "/usb/system/apps/lib/arm-linux-gnueabihf",
                  "/usb/system/apps/usr/sbin/mke2fs"])
            .env("MKE2FS_CONFIG", "/usb/system/apps/etc/mke2fs.conf");
        cmd
    };
    if !formatter().arg("-V").output()?.status.success() {
        return Err(io::Error::other("SD formatter unavailable"));
    }
    check_power_transition()?;
    sd_erase::erase(&file, disk, bytes)?;
    if has_partitions && unsafe { ioctl(file.as_raw_fd(), 0x125f as c_ulong, 0) } != 0 { // BLKRRPART
        return Err(io::Error::last_os_error());
    }
    let _ = fs::write(layout::SD_ERASE_PERCENT, "100");
    let status = formatter().args([
            "-q",
            "-F",
            "-t",
            "ext4",
            "-m",
            "0",
            "-E",
            "nodiscard",
            "-L",
            "DIAMOND_SD",
            &device,
        ])
        .status()?;
    if !status.success() {
        return Err(io::Error::other("SD format failed"));
    }
    file.sync_all()?;
    let (blocks, block_size) = ext4_size_at(&file, 0)?;
    if blocks != bytes / block_size {
        return Err(io::Error::other("Formatted SD filesystem does not span the card"));
    }
    Ok(())
}

fn require_unformatted(file: &fs::File) -> io::Result<()> {
    match ext4_size_at(file, 0) {
        Err(e) if e.kind() == io::ErrorKind::InvalidData => Ok(()),
        Err(e) => Err(e),
        Ok(_) => Err(io::Error::other("SD already contains an ext4 filesystem")),
    }
}

impl Library {
    fn discover() -> io::Result<Option<Self>> {
        if formatting()? { return Ok(None); }
        fs::create_dir_all(CARD)?;
        let mut unsupported = None;
        for source in sd_volumes()? {
            let sequence = diskseq(&source)?;
            match ext4_size(&source) {
                Ok(_) => {}
                Err(e) if e.kind() == io::ErrorKind::InvalidData => {
                    unsupported.get_or_insert((source, sequence));
                    continue;
                }
                Err(e) => return Err(e),
            }
            clear_offer();
            mount_fs(&source, CARD, "ext4", MEDIA_MOUNT_FLAGS | 8 | 256)?; // NOEXEC | NOSYMFOLLOW
            let backing = match prepare_public_image().and_then(|path| { prepare_deploy_store()?; Ok(path) }) {
                Ok(path) => path,
                Err(error) => {
                    release_mount(c"/run/diamond-library-card", false)?;
                    return Err(error);
                }
            };
            return Ok(Some(Self {
                source,
                backing,
                diskseq: sequence,
            }));
        }
        if let Some((source, sequence)) = unsupported {
            offer_initialization(&source, &sequence)?;
        } else {
            clear_offer();
        }
        Ok(None)
    }

    fn local(&self) -> io::Result<()> {
        if mounted_source("/share").is_none() {
            let image = fs::OpenOptions::new()
                .read(true)
                .write(true)
                .open(&self.backing)?;
            let (device, _handle) = attach_loop(&image, share_partition(&image)?)?;
            mount_with_options(
                &device,
                "/share",
                "vfat",
                MEDIA_MOUNT_FLAGS,
                Some("gid=65534,dmask=0002,fmask=0002,utf8=1"),
            )?;
        }
        for dir in ["games", "media", "books", "downloads"] {
            fs::create_dir_all(Path::new("/share").join(dir))?;
        }
        if mounted_source(BROWSER_DOWNLOADS).is_none() {
            publish_downloads()?;
        }
        fs::write("/storage-local", "1")
    }

    fn export(&self) -> io::Result<()> {
        if mounted_source("/share").is_some() || mounted_source(BROWSER_DOWNLOADS).is_some() {
            return Err(io::Error::other("Public library is mounted locally"));
        }
        let lun = gadget_lun()?;
        if !fs::read_to_string(&lun)?.trim().is_empty() {
            return Err(io::Error::other("USB reader already contains media"));
        }
        fs::write(lun, &self.backing)?;
        fs::write("/storage-exported", "1")
    }
}

pub(super) fn prepare_deploy_store() -> io::Result<()> {
    let store = Path::new(layout::SD_DEPLOY);
    for dir in [store.to_owned(), store.join("apps"), store.join("files")] {
        match fs::create_dir(&dir) {
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {},
            result => result?,
        }
        let info=fs::symlink_metadata(&dir)?;
        if !info.is_dir() || info.uid()!=0 || (dir != store.join("files") && info.mode() & 0o022 != 0) {
            return Err(io::Error::other("Invalid SD deployment directory"));
        }
    }
    Ok(())
}

fn release_mount(target: &std::ffi::CStr, removed: bool) -> io::Result<()> {
    if unsafe { umount2(target.as_ptr(), if removed { 2 } else { 0 }) } == 0 {
        return Ok(());
    }
    let err = io::Error::last_os_error();
    if matches!(err.raw_os_error(), Some(2 | 22)) {
        Ok(())
    } else {
        Err(err)
    }
}

fn release(removed: bool, keep_reader: bool) -> io::Result<()> {
    if !keep_reader || !empty_pc_reader() { stop_gadget()?; }
    release_mount(c"/opt/diamond/volumes/downloads", removed)?;
    release_mount(c"/share", removed)?;
    if let Err(error) = release_mount(c"/run/diamond-library-card", removed) {
        if error.raw_os_error() != Some(16) || shutting_down() { return Err(error); }
        // Native SD games can hold the outer ext4 mount across a cable change.
        // The exported FAT and its downloads bind have already been released.
        release_mount(c"/run/diamond-library-card", true)?;
    }
    for path in [
        layout::PUBLIC_SD,
        "/storage-local",
        "/storage-done",
        "/storage-exported",
        "/storage-ejected",
    ] {
        let _ = fs::remove_file(path);
    }
    Ok(())
}

pub fn serve(session: StorageSession) {
    clear_offer();
    let _ = fs::remove_file(layout::SD_INITIALIZE);
    let pc = session.is_pc();
    let mut bridge = None;
    let mut library: Option<Library> = None;
    let mut active = false;
    let mut last_error = String::new();
    // Retire the old session before accepting a new owner.
    while check_storage_transition().is_ok() && release(false, pc || session == StorageSession::Standard).is_err() {
        thread::sleep(Duration::from_millis(150));
    }
    let _ = fs::write("/storage-prepared", "1");
    while check_storage_transition().is_ok() {
        let step = (|| -> io::Result<()> {
            if library.as_ref().is_some_and(|l| {
                diskseq(&l.source).is_ok_and(|seq| seq != l.diskseq)
                    || !Path::new(&l.source).exists()
            }) {
                drop(bridge.take());
                release(true, pc)?;
                library = None;
                active = false;
            }
            if session == StorageSession::Charge {
                validate_peripheral().or_else(|_| switch_usb(UsbRole::Peripheral))?;
            }
            if pc {
                arm_pc_reader()?;
                DebugBridge::selected(&mut bridge, library.is_none());
            }
            if library.is_none() {
                library = Library::discover()?;
                if pc && library.is_some() {
                    DebugBridge::selected(&mut bridge, false);
                }
            }
            let Some(card) = &library else {
                // The internal runtime is ready even when both removable ports are empty.
                if !Path::new("/storage-done").exists() {
                    fs::write("/storage-done", "1")?;
                }
                return Ok(());
            };
            if !active {
                let _ = fs::remove_file("/storage-done");
                let _ = fs::remove_file(layout::PUBLIC_SD);
                symlink(&card.backing, layout::PUBLIC_SD)?;
                if pc {
                    card.export()?;
                } else {
                    card.local()?;
                }
                active = true;
                let _ = fs::write("/storage-done", "1");
            } else if pc && gadget_lun().and_then(fs::read_to_string)?.trim().is_empty() {
                let _ = fs::remove_file("/storage-exported");
                let _ = fs::write("/storage-ejected", "1");
            }
            Ok(())
        })();
        match step {
            Err(e) if last_error != e.to_string() => {
                last_error = e.to_string();
                let _ = fs::write("/storage-error", &last_error);
            }
            Ok(()) if !last_error.is_empty() => {
                last_error.clear();
                let _ = fs::remove_file("/storage-error");
            }
            _ => {}
        }
        thread::sleep(Duration::from_millis(250));
    }
    clear_offer();
    drop(bridge);
    if shutting_down() {
        while formatting().unwrap_or(false) { thread::sleep(Duration::from_millis(100)); }
    }
    // The next session must acquire an unmounted card. If busy, it retries.
    let keep_reader = !shutting_down() && fs::read_to_string("/storage-mode").is_ok_and(|mode| mode.trim() == "pc");
    if let Err(error) = release(library.is_some_and(|l| {
        diskseq(&l.source).is_ok_and(|seq| seq != l.diskseq) || !Path::new(&l.source).exists()
    }), keep_reader) {
        eprintln!("Diamond: releasing public SD: {error}");
    }
}
