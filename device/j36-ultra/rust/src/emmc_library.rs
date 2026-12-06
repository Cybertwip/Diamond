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
    volumes.sort();
    Ok(volumes)
}

struct Library {
    source: String,
    backing: String,
    legacy: bool,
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

impl Library {
    fn discover() -> io::Result<Self> {
        fs::create_dir_all(CARD)?;
        for source in sd_volumes()? {
            let sequence = diskseq(&source)?;
            let file = fs::File::open(&source)?;
            let mut boot = [0; 512];
            file.read_exact_at(&mut boot, 0)?;
            if boot[510..] == [0x55, 0xaa] && &boot[82..90] == b"FAT32   " && boot[11..13] == [0, 2]
            {
                return Ok(Self {
                    backing: source.clone(),
                    source,
                    diskseq: sequence,
                    legacy: false,
                });
            }
            if ext4_size(&source).is_err() {
                continue;
            }
            // Older system cards keep VIRTUA in an ext4 image. Retain its
            // MBR and existing games without copying or converting the card.
            mount_with_options(
                &source,
                CARD,
                "ext4",
                MEDIA_MOUNT_FLAGS | 8 | MS_RDONLY,
                Some("noload"),
            )?;
            let root = Path::new(CARD);
            let backing = root.join("storage/share.img");
            let valid = root
                .join("storage")
                .symlink_metadata()
                .is_ok_and(|m| m.is_dir())
                && backing.symlink_metadata().is_ok_and(|m| m.is_file())
                && fs::File::open(&backing)
                    .and_then(|f| share_partition(&f))
                    .is_ok_and(|p| p.is_some());
            release_mount(c"/run/mixos-library-card", false)?;
            if valid && mount_fs(&source, CARD, "ext4", MEDIA_MOUNT_FLAGS | 8).is_ok() {
                return Ok(Self {
                    source,
                    backing: backing.to_string_lossy().into_owned(),
                    diskseq: sequence,
                    legacy: true,
                });
            }
        }
        Err(io::ErrorKind::NotFound.into())
    }

    fn local(&self) -> io::Result<()> {
        if mounted_source("/share").is_none() {
            let device;
            let source = if self.legacy {
                let image = fs::OpenOptions::new()
                    .read(true)
                    .write(true)
                    .open(&self.backing)?;
                device = attach_loop(&image, share_partition(&image)?)?;
                &device.0
            } else {
                &self.backing
            };
            mount_with_options(
                source,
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
        "/storage-exported",
        "/storage-ejected",
    ] {
        let _ = fs::remove_file(path);
    }
    Ok(())
}

pub fn serve(session: StorageSession) {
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
                match Library::discover() {
                    Ok(card) => library = Some(card),
                    Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(()),
                    Err(error) => return Err(error),
                }
            }
            let card = library.as_ref().unwrap();
            if !active {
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
    drop(bridge);
    // The next session must acquire an unmounted card. If busy, it retries.
    if let Err(error) = release(library.is_some_and(|l| {
        diskseq(&l.source).is_ok_and(|seq| seq != l.diskseq) || !Path::new(&l.source).exists()
    })) {
        eprintln!("MixOS: releasing public SD: {error}");
    }
}
