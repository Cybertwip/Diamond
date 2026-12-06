// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Public microSD ownership when the runtime lives on the stock ANDROID slot.
use super::*;
use std::os::unix::fs::symlink;

const CARD: &str = "/run/mixos-library-card";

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
fn public_image() -> io::Result<String> {
    use std::os::unix::fs::MetadataExt;
    let dir = Path::new(CARD).join("storage");
    fs::create_dir_all(&dir)?;
    let path = dir.join("share.img");
    match path.symlink_metadata() {
        Ok(m) => {
            if !m.is_file() || m.nlink() != 1 || share_partition(&fs::File::open(&path)?)?.is_none()
            {
                return Err(io::Error::other("Invalid existing VIRTUA library"));
            }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            let available = available_bytes(c"/run/mixos-library-card")?;
            let bytes = (available.saturating_sub((available / 20).max(4 << 20)) / 512)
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
            let mut offset = 0;
            while offset < bytes {
                check_storage_transition()?;
                let length = (bytes - offset).min(64 << 20);
                let rc = unsafe { posix_fallocate(file.as_raw_fd(), offset as i64, length as i64) };
                if rc != 0 {
                    return Err(io::Error::from_raw_os_error(rc));
                }
                offset += length;
            }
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

fn clear_offer() {
    let _ = fs::remove_file(layout::SD_OFFER);
}

fn offer_initialization(source: &str, sequence: &str) -> io::Result<()> {
    let name = Path::new(source).file_name().unwrap();
    let sys = Path::new("/sys/class/block").join(name).canonicalize()?;
    let disk = if sys.join("partition").exists() {
        sys.parent().unwrap()
    } else {
        &sys
    };
    if !disk.ancestors().any(|p| {
        p.ends_with("11240000.mmc")
            || fs::read_link(p.join("of_node")).is_ok_and(|n| n.ends_with("mmc@11240000"))
    }) || fs::read_to_string(disk.join("device/type"))?.trim() != "SD"
    {
        clear_offer();
        return Ok(());
    }
    let sectors: u64 = fs::read_to_string(sys.join("size"))?
        .trim()
        .parse()
        .map_err(|_| io::Error::other("Invalid SD size"))?;
    let card_sectors = fs::read_to_string(disk.join("size"))?.trim().parse::<u64>()
        .map_err(|_| io::Error::other("Invalid card size"))?;
    let identity = format!("{} {} {sectors} {card_sectors}", name.to_string_lossy(), sequence.trim());
    let token = match fs::read_to_string(layout::SD_OFFER) {
        Ok(saved) if saved.lines().next() == Some(&identity) => saved,
        _ => {
            let label = volume_label(source).unwrap_or_else(|| "Unnamed SD volume".into());
            let token = format!("{identity}\n{label}");
            fs::write("/run/mixos-sd-offer.tmp", &token)?;
            fs::rename("/run/mixos-sd-offer.tmp", layout::SD_OFFER)?;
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
    // Claim the volume exclusively, then verify the open file description's
    // kernel insertion sequence. A replacement card can reuse the same name.
    let file = fs::OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(0o200)
        .open(source)?;
    let mut actual = 0u64;
    if unsafe { ioctl(file.as_raw_fd(), 0x80081280u32 as c_ulong, &mut actual) } != 0
        || actual.to_string() != sequence.trim()
        || !sd_volumes()?.iter().any(|p| p == source)
    {
        return Err(io::Error::other("SD card changed"));
    }
    match ext4_size_at(&file, 0) {
        Err(e) if e.kind() == io::ErrorKind::InvalidData => {}
        Err(e) => return Err(e),
        Ok(_) => return Err(io::Error::other("SD already initialized")),
    }
    // The loop pins the exact confirmed volume throughout formatting, even
    // on unplug. No host-selected path is ever passed to the formatter.
    let (device, _handle) = attach_loop(&file, None)?;
    let status = Command::new("/usb/system/apps/lib/ld-linux-armhf.so.3")
        .args([
            "--library-path",
            "/usb/system/apps/lib/arm-linux-gnueabihf",
            "/usb/system/apps/usr/sbin/mke2fs",
            "-q",
            "-F",
            "-t",
            "ext4",
            "-m",
            "0",
            "-E",
            "nodiscard",
            "-L",
            "MIXOS_SD",
            &device,
        ])
        .env("MKE2FS_CONFIG", "/usb/system/apps/etc/mke2fs.conf")
        .status()?;
    if !status.success() {
        return Err(io::Error::other("SD format failed"));
    }
    file.sync_all()?;
    clear_offer();
    Ok(())
}

impl Library {
    fn discover() -> io::Result<Option<Self>> {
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
            let backing = match public_image() {
                Ok(path) => path,
                Err(error) => {
                    release_mount(c"/run/mixos-library-card", false)?;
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
        for dir in ["games", "media", "downloads"] {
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

fn release(removed: bool) -> io::Result<()> {
    stop_gadget()?;
    release_mount(c"/opt/mixos/volumes/downloads", removed)?;
    release_mount(c"/share", removed)?;
    release_mount(c"/run/mixos-library-card", removed)?;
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
    let pc = matches!(session, StorageSession::Pc | StorageSession::Debug);
    let mut bridge = None;
    let mut library: Option<Library> = None;
    let mut active = false;
    let mut last_error = String::new();
    // Retire the old session before accepting a new owner.
    while check_storage_transition().is_ok() && release(false).is_err() {
        thread::sleep(Duration::from_millis(150));
    }
    let _ = fs::write("/storage-prepared", "1");
    while check_storage_transition().is_ok() {
        let step = (|| -> io::Result<()> {
            if library.as_ref().is_some_and(|l| {
                diskseq(&l.source).is_ok_and(|seq| seq != l.diskseq)
                    || !Path::new(&l.source).exists()
            }) {
                release(true)?;
                library = None;
                active = false;
            }
            if session == StorageSession::Charge {
                validate_peripheral().or_else(|_| switch_usb(UsbRole::Peripheral))?;
            }
            if pc {
                if session == StorageSession::Debug {
                    arm_debug_gadget()?;
                    DebugBridge::maintain(&mut bridge, false)?;
                } else {
                    arm_pc_reader()?;
                }
            }
            if library.is_none() {
                library = Library::discover()?;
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
    // The next session must acquire an unmounted card. If busy, it retries.
    if let Err(error) = release(library.is_some_and(|l| {
        diskseq(&l.source).is_ok_and(|seq| seq != l.diskseq) || !Path::new(&l.source).exists()
    })) {
        eprintln!("MixOS: releasing public SD: {error}");
    }
}
