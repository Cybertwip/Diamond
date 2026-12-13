// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{attach_loop, check_power_transition, ext4_size_at, layout, mount_with_options, umount, MEDIA_MOUNT_FLAGS};
use std::{fs, io::{self, Read, Write}, os::unix::fs::{DirBuilderExt, FileExt, MetadataExt, OpenOptionsExt, PermissionsExt}, path::Path, sync::{mpsc, Mutex}, thread, time::Duration};

const MOUNT: &str = "/run/diamond-userdata";
pub const APPS_MOUNT: &str = "/run/diamond-apps";
const APPS_OFFSET: u64 = 0x05000000;
const STOCK_APPS_BYTES: u64 = 0x50000000 - APPS_OFFSET;
const EXPANDED_APPS_BYTES: u64 = 0x70000000 - APPS_OFFSET;
const START: u64 = 0x6a800000 / 512;
const RESERVED_TAIL: u64 = 0x01500000; // stock BMTPOOL, at the end of eMMC USER
const APPS_LABEL: &[u8; 16] = b"DIAMOND_APPS\0\0\0\0";
const VOLATILE: &str = "diamond-volatile";
static MOUNT_LOCK: Mutex<()> = Mutex::new(());
static DISCOVERY: Mutex<u64> = Mutex::new(0);

fn entry(file: &fs::File, sector: u64, index: usize, kind: u8) -> io::Result<(u64, u64)> {
    let mut table = [0; 512];
    file.read_exact_at(&mut table, sector * 512)?;
    let offset = 446 + 16 * index;
    if table[510..] != [0x55, 0xaa] || table[offset + 4] != kind {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "unrecognized J36 eMMC partition table"));
    }
    let word = |at| u64::from(u32::from_le_bytes(table[at..at+4].try_into().unwrap()));
    Ok((word(offset + 8), word(offset + 12)))
}

fn check_ext4(disk: &fs::File, offset: u64, limit: u64) -> io::Result<()> {
    let (blocks, bytes) = ext4_size_at(disk, offset)?;
    if blocks == 0 || blocks > limit / bytes {
        return Err(io::Error::new(io::ErrorKind::InvalidData, format!("ext4 has {blocks} blocks of {bytes} bytes in a {limit}-byte extent")));
    }
    Ok(())
}

fn stock_extents(disk: &fs::File, capacity: u64) -> io::Result<[(u64, u64); 2]> {
    let (first, _) = entry(disk, 0, 0, 5)?;
    let second = first + entry(disk, first, 3, 5)?.0;
    let (relative, sectors) = entry(disk, second, 0, 0x83)?;
    let (cache, cache_blocks) = entry(disk, first, 2, 0x83)?;
    let cache = first + cache;
    // The Diamond overlay leaves the factory table intact. Require the
    // original ANDROID, CACHE and USRDATA entries as an identity check.
    let android = (0..4).filter_map(|i| entry(disk, first, i, 0x83).ok())
        .any(|(start, len)| (first + start) * 512 == APPS_OFFSET && len * 512 == STOCK_APPS_BYTES);
    if first != 0x400 || second != 0x20600 || second + relative != START || !android ||
        cache * 512 != APPS_OFFSET + STOCK_APPS_BYTES || cache + cache_blocks != START ||
        capacity < APPS_OFFSET + STOCK_APPS_BYTES + RESERVED_TAIL {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "unrecognized J36 eMMC layout"));
    }
    // The scatter gives the size of the factory userdata allocation. Android
    // can grow ext4 beyond that size. Bound the final EBR extent by the live
    // disk and its reserved tail, even when EBR2 extends past end-of-disk.
    let offset = START * 512;
    let end = capacity.saturating_sub(RESERVED_TAIL);
    Ok([(offset, (sectors * 512).min(end.saturating_sub(offset))),
        (cache * 512, (cache_blocks * 512).min(end.saturating_sub(cache * 512)))])
}

fn sys_sectors(path: &Path) -> io::Result<u64> {
    fs::read_to_string(path)?.trim().parse().map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid block geometry"))
}

fn capacity_bytes(sys: &Path) -> io::Result<u64> {
    sys_sectors(&sys.join("size"))?.checked_mul(512).ok_or(io::ErrorKind::InvalidData.into())
}

fn internal_emmc(path: &Path) -> bool {
    let Some(digits) = path.file_name().and_then(|s| s.to_str()).and_then(|s| s.strip_prefix("mmcblk")) else { return false };
    !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) &&
        fs::read_to_string(path.join("device/type")).is_ok_and(|s| s.trim() == "MMC") &&
        path.ancestors().any(|p| p.ends_with("11230000.mmc") ||
            fs::read_link(p.join("of_node")).is_ok_and(|n| n.ends_with("mmc@11230000")))
}

struct AppsSlot {
    bytes: u64,
    version: Option<u64>,
    pending: bool,
}

impl AppsSlot {
    fn stock_settings(&self) -> bool { !self.pending && self.bytes == STOCK_APPS_BYTES }
}

// The shared image includes a root-first SHA-256 tree and whole MiB padding.
// Include both in the extent even when the ext4 prefix alone fits ANDROID.
fn sealed_bytes(mut blocks: u64) -> u64 {
    let mut total = blocks;
    while blocks > 1 {
        blocks = blocks.div_ceil(128);
        total += blocks;
    }
    (total * 4096).next_multiple_of(1 << 20)
}

// Probe before any preferences mount, including the early recovery menu.
// Pending alone never grants CTW access beyond the original ANDROID slot.
fn apps_slot(disk: &fs::File, capacity: u64) -> io::Result<AppsSlot> {
    let mut data = [0; 1024 + 136];
    disk.read_exact_at(&mut data, APPS_OFFSET)?;
    let pending = &data[512..520] == b"DMPEND03";
    let sb = &data[1024..];
    if !data.starts_with(b"DMAPP") {
        if &sb[120..] == APPS_LABEL { check_ext4(disk, APPS_OFFSET, STOCK_APPS_BYTES)?; }
        return Ok(AppsSlot { bytes: STOCK_APPS_BYTES, version: None, pending });
    }
    let version = u64::from_le_bytes(data[9..17].try_into().unwrap());
    let word = |at| u32::from_le_bytes(sb[at..at+4].try_into().unwrap());
    let blocks = u64::from(word(4));
    if !data.starts_with(b"DMAPP003") || data[8] != 32 || version == 0 ||
        &sb[120..] != APPS_LABEL || sb[56..58] != [0x53, 0xef] ||
        word(24) != 2 || word(96) & !0x42 != 0 || blocks < 2 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid shared ARM32 apps image"));
    }
    let length = sealed_bytes(blocks);
    let bytes = if length > STOCK_APPS_BYTES { EXPANDED_APPS_BYTES } else { STOCK_APPS_BYTES };
    if length > bytes || capacity < APPS_OFFSET + bytes + RESERVED_TAIL {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "J36 apps exceed the available eMMC extent"));
    }
    Ok(AppsSlot { bytes, version: Some(version), pending })
}

fn apps_disk() -> io::Result<(fs::File, AppsSlot)> {
    let sys = fs::read_dir("/sys/class/block")?.filter_map(Result::ok)
        .filter_map(|e| e.path().canonicalize().ok()).find(|p| internal_emmc(p))
        .ok_or(io::ErrorKind::NotFound)?;
    let node = Path::new("/dev").join(sys.file_name().unwrap());
    let disk = fs::OpenOptions::new().read(true).write(true).open(node)?;
    let capacity = capacity_bytes(&sys)?;
    stock_extents(&disk, capacity)?;
    let slot = apps_slot(&disk, capacity)?;
    Ok((disk, slot))
}

// Open bounded loop devices only after checking the J36's internal controller
// and stock USER partition map. Recovery runs before the apps mount exists.
pub fn update_slots() -> io::Result<[(String, fs::File); 2]> {
    if super::mounted_source("/usb").is_some() || super::mounted_source(APPS_MOUNT).is_some() {
        return Err(io::Error::other("System image in use"));
    }
    let (disk, slot) = apps_disk()?;
    Ok([attach_loop(&disk, Some((APPS_OFFSET, slot.bytes)))?,
        attach_loop(&disk, Some((0x01f40000, 0x900000)))?])
}

fn compatible_apps() -> bool {
    if fs::read_to_string("/usb/diamond-apps.marker").as_deref().ok() != Some("Diamond eMMC apps v1\n") {
        return false;
    }
    // Existing v1 images predate the module ABI record. Check their actual
    // module version against the equivalent module in the boot ramdisk.
    let vermagic = |path: &str| -> Option<Vec<u8>> {
        let module = fs::read(path).ok()?;
        module.split(|b| *b == 0).find_map(|s| s.strip_prefix(b"vermagic=")).map(<[u8]>::to_vec)
    };
    let Some(expected) = vermagic("/power-modules/j36_mt6592_backlight.ko") else { return false };
    if vermagic("/usb/system/modules/j36_mt6592_backlight.ko").as_ref() != Some(&expected) { return false; }
    match fs::read("/usb/system/apps-module-abi") {
        Ok(actual) => fs::read("/apps-module-abi").is_ok_and(|expected| actual == expected),
        Err(e) => e.kind() == io::ErrorKind::NotFound &&
            fs::read_to_string("/usb/system/firmware-id").is_ok_and(|id|
                id.trim().len() == 64 && id.trim().bytes().all(|b| b.is_ascii_hexdigit())),
    }
}

pub fn mount_apps() -> io::Result<String> {
    let (disk, slot) = apps_disk()?;
    if slot.pending { return Err(io::Error::other("Apps update interrupted")); }
    if slot.version.is_none() {
        let mut label = [0; 16];
        disk.read_exact_at(&mut label, APPS_OFFSET + 1024 + 120)?;
        if &label != APPS_LABEL { return Err(io::ErrorKind::NotFound.into()); }
    }
    let (source, _handle) = attach_loop(&disk, Some((APPS_OFFSET, slot.bytes)))?;
    // The shared filesystem contains userland only. Leave /usb/system on
    // the ramdisk so the kernel always gets its own drivers and firmware.
    if Path::new("/usb/system/apps").is_symlink() {
        fs::create_dir_all(APPS_MOUNT)?;
        mount_with_options(&source, APPS_MOUNT, "ext4", MEDIA_MOUNT_FLAGS | super::MS_RDONLY, Some("noload"))?;
        if fs::read_to_string("/run/diamond-apps/etc/diamond-apps-board").as_deref().ok()
            == Some("diamond-tablet\narm\n") && Path::new("/usb/system/apps/usr/bin/diamond-music").is_file() {
            if let Some(version) = slot.version {
                let _ = fs::write("/run/diamond-apps-version", version.to_string());
                let _ = fs::write("/run/diamond-apps-device", &source);
            }
            return Ok(source.trim_start_matches("/dev/").to_owned());
        }
        unsafe { umount(c"/run/diamond-apps".as_ptr()); }
        return Err(io::Error::other("Expected the shared ARM32 apps image"));
    }
    if slot.version.is_some() { return Err(io::Error::other("Shared apps require a compatible boot image")); }
    mount_with_options(&source, "/usb", "ext4", MEDIA_MOUNT_FLAGS | super::MS_RDONLY, None)?;
    if compatible_apps() {
        return Ok(source.trim_start_matches("/dev/").to_owned());
    }
    unsafe { umount(c"/usb".as_ptr()); }
    Err(io::Error::other("Apps image does not match this firmware"))
}

fn mount_userdata(block: &Path, dev: &Path, target: &str) -> io::Result<&'static str> {
    let disk_path = fs::read_dir(block)?.filter_map(Result::ok)
        .filter_map(|d| d.path().canonicalize().ok()).find(|p| internal_emmc(p))
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "internal eMMC has not enumerated"))?;
    let node = dev.join(disk_path.file_name().unwrap());
    let disk = fs::File::open(&node)?;
    let capacity = capacity_bytes(&disk_path)?;
    let extents = stock_extents(&disk, capacity)?;
    let stock_settings = match apps_slot(&disk, capacity) {
        Ok(slot) => slot.stock_settings(),
        Err(e) if e.kind() == io::ErrorKind::InvalidData => {
            eprintln!("Diamond: {e}. Keeping internal settings storage offline.");
            false
        }
        Err(e) => return Err(e),
    };
    // CACHE and USRDATA both overlap the expanded slot. Decide before
    // looking at any partition node, including named Android partitions.
    if !stock_settings {
        mount_with_options(VOLATILE, target, "tmpfs", MEDIA_MOUNT_FLAGS | 8, Some("size=16m,mode=0700"))?;
        return Ok(VOLATILE);
    }
    let mount = |device: &str| mount_with_options(device, target, "ext4", MEDIA_MOUNT_FLAGS | 8, Some("errors=remount-ro"));
    let mut partitions = Vec::new();
    for child in fs::read_dir(&disk_path)?.filter_map(Result::ok) {
        let part = child.path();
        if !part.join("partition").is_file() { continue; }
        let path = dev.join(child.file_name());
        let offset = sys_sectors(&part.join("start"))?.saturating_mul(512);
        let bytes = sys_sectors(&part.join("size"))?.saturating_mul(512).min(capacity.saturating_sub(offset));
        partitions.push((offset, bytes, path));
    }
    let mut failures = Vec::new();
    for ((offset, mut length), name) in extents.into_iter().zip(["userdata", "cache"]) {
        for (start, _, _) in &partitions {
            if *start > offset { length = length.min(*start - offset); }
        }
        let result = (|| {
            if let Some((_, bytes, part)) = partitions.iter().find(|(start, _, p)| *start == offset && p.exists()) {
                check_ext4(&fs::File::open(part)?, 0, length.min(*bytes))?;
                return mount(part.to_str().unwrap());
            }
            check_ext4(&disk, offset, length)?;
            let writable = fs::OpenOptions::new().read(true).write(true).open(&node)?;
            let (path, _loop_fd) = attach_loop(&writable, Some((offset, length)))?;
            mount(&path)
        })();
        match result {
            Ok(()) => return Ok(name),
            Err(e) => failures.push(format!("{name}: {e}")),
        }
    }
    Err(io::Error::other(failures.join(", ")))
}

fn mounted() -> bool {
    fs::metadata(MOUNT).ok().zip(fs::metadata("/run").ok()).is_some_and(|(a,b)| a.dev() != b.dev())
}

fn remove_reset_entry(path: &Path) -> io::Result<()> {
    match path.symlink_metadata() {
        Ok(m) if m.is_dir() => fs::remove_dir_all(path),
        Ok(_) => fs::remove_file(path),
        Err(e) if e.kind()==io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
    }
}
// PID 1 can recover preferences before the internal apps partition is mounted.
// Record that second cleanup on userdata. Removable volumes are never reset.
fn apply_factory_reset(dir:&Path, files:&Path, internal_apps:Option<&Path>, boot:&str,
                       reset_locale: impl FnOnce() -> io::Result<()>) -> io::Result<()> {
    let marker=dir.join(layout::RESET_REQUEST);
    let pending=dir.join("reset-internal-apps");
    if marker.try_exists()? {
        let request=diamond_j36::preferences::read(&marker)?;
        if request.get("requested_in").is_none_or(|id| id.is_empty() || id==boot) {return Ok(());}
        for entry in fs::read_dir(dir)? {
            let p=entry?.path();
            if p != marker && p != pending { remove_reset_entry(&p)?; }
        }
        remove_reset_entry(files)?;
        fs::File::open(files.parent().unwrap())?.sync_all()?;
        reset_locale()?;
        // Prevent legacy SD preferences from being imported again.
        for marker in [dir.join("migrated"), pending.clone()] {fs::File::create(marker)?.sync_all()?;}
        fs::File::open(dir)?.sync_all()?;
        fs::remove_file(marker)?;
        fs::File::open(dir)?.sync_all()?;
    }
    if let Some(root)=internal_apps.filter(|_| pending.is_file() || dir.join("reset-card-profiles").is_file()) {
        // These are the writable areas used by earlier eMMC releases. Retain
        // the empty package mountpoint required by the isolated app runner.
        let packages=root.join("system/apps/opt/diamond-debug");
        if packages.symlink_metadata().is_ok_and(|m| m.is_dir()) {
            for entry in fs::read_dir(&packages)? { remove_reset_entry(&entry?.path())?; }
            fs::File::open(packages)?.sync_all()?;
        }
        for path in ["config/debug-files","config/game-sessions","config/published-games",
                     "storage/firefox-profile","storage/browser-cache"] {
            remove_reset_entry(&root.join(path))?;
        }
        for name in ["config","storage"] {
            if let Ok(parent)=fs::File::open(root.join(name)) { parent.sync_all()?; }
        }
        remove_reset_entry(&dir.join("reset-card-profiles"))?;
        remove_reset_entry(&pending)?;
        fs::File::open(dir)?.sync_all()?;
    }
    Ok(())
}

fn mount_preferences(import: bool, internal_apps: bool, generation: u64) -> io::Result<()> {
    let _guard = MOUNT_LOCK.lock().unwrap();
    check_power_transition()?;
    if generation != *DISCOVERY.lock().unwrap() { return Err(io::ErrorKind::Interrupted.into()); }
    if !mounted() {
        fs::create_dir_all(MOUNT)?;
        let volume = mount_userdata(Path::new("/sys/class/block"), Path::new("/dev"), MOUNT)?;
        let _ = fs::write("/run/diamond-preferences-volume", volume);
        eprintln!("Diamond: settings mounted on {volume}");
    }
    let dir = Path::new(layout::PREFS);
    match fs::DirBuilder::new().mode(0o700).create(dir) {
        Ok(()) => {},
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {},
        Err(e) => return Err(e),
    }
    let metadata = dir.symlink_metadata()?;
    if !metadata.is_dir() || metadata.uid() != 0 {
        unmount();
        return Err(io::Error::other("invalid preferences directory"));
    }
    fs::set_permissions(dir, fs::Permissions::from_mode(0o700))?;
    let files = Path::new(layout::DEVICE_FILES);
    if dir.join(layout::RESET_REQUEST).try_exists()? || dir.join("reset-internal-apps").try_exists()? || dir.join("reset-card-profiles").try_exists()? {
        let boot=fs::read_to_string("/proc/sys/kernel/random/boot_id")?;
        apply_factory_reset(dir, files, internal_apps.then_some(Path::new("/usb")), boot.trim(), || {
            diamond_j36::localization::save_device_language(0)?;
            diamond_j36::localization::set(0);
            Ok(())
        })?;
    }
    if import && super::mounted_source(MOUNT).is_some_and(|source| source.starts_with("/dev/"))
        && Path::new("/usb/diamond.marker").is_file() && !dir.join("migrated").try_exists()? {
        migrate(dir)?;
    }
    let current = DISCOVERY.lock().unwrap();
    if generation != *current { return Err(io::ErrorKind::Interrupted.into()); }
    fs::write(layout::PREFS_READY, "1")?;
    let _ = fs::remove_file(layout::PREFS_ERROR);
    Ok(())
}

fn migrate(dir: &Path) -> io::Result<()> {
    for (name, legacy) in [("settings", "diamond.settings"), ("wifi.conf", "diamond.wifi.conf"), ("usb-debug-enabled", "diamond.usb-debug")] {
        let target = dir.join(name);
        if target.try_exists()? { continue; }
        let source = if Path::new("/usb/system").is_dir() { Path::new("/usb/config").join(name) } else { Path::new("/usb").join(legacy) };
        let nofollow = if cfg!(target_arch = "arm") { 0x8000 } else { 0x20000 };
        let file = match fs::OpenOptions::new().read(true).custom_flags(nofollow | 0x800).open(source) {
            Ok(file) => file,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e),
        };
        if !file.metadata()?.is_file() { return Err(io::Error::other("invalid saved preferences")); }
        let mut data = Vec::new();
        file.take(65537).read_to_end(&mut data)?;
        if data.len() > 65536 { return Err(io::Error::other("oversized saved preferences")); }
        let tmp = dir.join(".migration-tmp");
        if tmp.try_exists()? { fs::remove_file(&tmp)?; }
        let mut out = fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp)?;
        out.write_all(&data)?;
        out.sync_all()?;
        fs::rename(tmp, target)?;
    }
    fs::File::create(dir.join("migrated"))?.sync_all()?;
    fs::File::open(dir)?.sync_all()
}

pub struct Retry { _stop: mpsc::Sender<()> }

// The first eMMC probe can take as long as the controller's I/O timeout.
// Let the Dashboard render and stage edits while the same worker retries.
pub fn prepare(import: bool, internal_apps: bool) -> Option<Retry> {
    if !Path::new(layout::DASHBOARD).is_file() { return None; }
    // A flash-only probe may still hold the mount while the microSD appears.
    // Only the current probe may publish readiness after settings migration.
    let generation = {
        let mut current = DISCOVERY.lock().unwrap();
        *current += 1;
        let _ = fs::remove_file(layout::PREFS_READY);
        *current
    };
    let (stop, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut last = String::new();
        loop {
            if rx.try_recv() != Err(mpsc::TryRecvError::Empty) { break; }
            match mount_preferences(import, internal_apps, generation) {
                Ok(()) => break,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => break,
                Err(e) => {
                    let current = DISCOVERY.lock().unwrap();
                    if generation != *current { break; }
                    let message = e.to_string();
                    if message != last {
                        eprintln!("Diamond: internal preferences: {message}");
                        let _ = fs::write(layout::PREFS_ERROR, &message);
                        last = message;
                    }
                }
            }
            if rx.recv_timeout(Duration::from_secs(3)) != Err(mpsc::RecvTimeoutError::Timeout) { break; }
        }
    });
    Some(Retry { _stop: stop })
}

fn unmount() -> bool {
    let _ = fs::remove_file(layout::PREFS_READY);
    !mounted() || unsafe { umount(b"/run/diamond-userdata\0".as_ptr().cast()) == 0 }
}

pub fn close() -> bool {
    let _guard = MOUNT_LOCK.lock().unwrap();
    *DISCOVERY.lock().unwrap() += 1;
    unmount()
}

#[cfg(test)]
#[test]
fn factory_reset_defers_until_reboot_and_preserves_the_public_library() {
    let base = std::env::temp_dir().join(format!("diamond-reset-{}", std::process::id()));
    fs::create_dir(&base).unwrap();
    let settings = base.join("diamond");
    let files = base.join("Files");
    let private = base.join("storage");
    let public = base.join("VIRTUA");
    for d in [&settings,&files,&private,&public] { fs::create_dir(d).unwrap(); }
    let packages=base.join("system/apps/opt/diamond-debug");
    fs::create_dir_all(packages.join(".mixdbg-pkg-interrupted")).unwrap();
    fs::write(packages.join("old-game"), "payload").unwrap();
    fs::create_dir_all(base.join("config/game-sessions/1")).unwrap();
    fs::create_dir(public.join("firefox-profile")).unwrap();
    for name in ["settings","wifi.conf","usb-debug-enabled","paired-hosts"] {
        fs::write(settings.join(name), "old").unwrap();
    }
    for name in ["games","media"] { fs::write(public.join(name), "keep").unwrap(); }
    fs::write(files.join("private"), "old").unwrap();
    std::os::unix::fs::symlink(&public, files.join("library")).unwrap();
    fs::create_dir(private.join("firefox-profile")).unwrap();
    std::os::unix::fs::symlink(&public, private.join("browser-cache")).unwrap();
    fs::write(private.join("share.img"), "public disk").unwrap();
    fs::write(settings.join(layout::RESET_REQUEST), "requested_in=first\n").unwrap();
    apply_factory_reset(&settings, &files, Some(&base), "first", || panic!()).unwrap();
    assert!(files.join("private").exists());
    apply_factory_reset(&settings, &files, None, "second", || Ok(())).unwrap();
    assert!(!files.exists());
    for name in ["settings","wifi.conf","usb-debug-enabled","paired-hosts",layout::RESET_REQUEST] {
        assert!(!settings.join(name).exists());
    }
    assert!(settings.join("migrated").exists());
    assert!(settings.join("reset-internal-apps").exists());
    assert!(private.join("firefox-profile").exists());
    apply_factory_reset(&settings, &files, Some(&base), "second", || panic!()).unwrap();
    assert!(!settings.join("reset-internal-apps").exists());
    assert_eq!(fs::read_dir(&packages).unwrap().count(), 0);
    assert!(!base.join("config/game-sessions").exists());
    assert!(public.join("firefox-profile").is_dir());
    assert!(!private.join("firefox-profile").exists());
    assert!(!private.join("browser-cache").exists());
    for name in ["games","media"] { assert_eq!(fs::read(public.join(name)).unwrap(), b"keep"); }
    assert_eq!(fs::read(private.join("share.img")).unwrap(), b"public disk");
    fs::remove_dir_all(base).unwrap();
}

#[cfg(test)]
mod slot_tests {
    use super::*;

    const MIN_CAPACITY: u64 = (1792 + 21) << 20;

    pub(super) fn stock_table(disk: &fs::File) {
        for (sector, entries) in [(0, vec![(0,5,0x400,0xffffffffu32)]),
            (0x400, vec![(1,0x83,0x27c00,0x258000),(2,0x83,0x27fc00,0xd4000),(3,5,0x20200,0xffffffff)]),
            (0x20600, vec![(0,0x83,0x333a00,0xffcac3ff)])] {
            let mut table = [0u8; 512];
            for (index, kind, start, count) in entries {
                let at = 446 + index*16;
                table[at+4] = kind;
                table[at+8..at+12].copy_from_slice(&(start as u32).to_le_bytes());
                table[at+12..at+16].copy_from_slice(&count.to_le_bytes());
            }
            table[510..].copy_from_slice(&[0x55,0xaa]);
            disk.write_all_at(&table, sector*512).unwrap();
        }
    }

    fn disk() -> fs::File {
        let name = format!("j36-slot-{}-{:?}", std::process::id(), thread::current().id());
        let path = std::env::temp_dir().join(name);
        let disk = fs::File::create_new(&path).unwrap();
        fs::remove_file(path).unwrap();
        disk.set_len(APPS_OFFSET + 2048).unwrap();
        disk
    }

    pub(super) fn install_header(disk: &fs::File, blocks: u32) {
        let mut data = [0u8; 2048];
        data[..8].copy_from_slice(b"DMAPP003");
        data[8] = 32;
        data[9..17].copy_from_slice(&123u64.to_le_bytes());
        let sb = &mut data[1024..];
        sb[4..8].copy_from_slice(&blocks.to_le_bytes());
        sb[24] = 2;
        sb[56..58].copy_from_slice(&[0x53, 0xef]);
        sb[96] = 0x42;
        sb[120..136].copy_from_slice(APPS_LABEL);
        disk.write_all_at(&data, APPS_OFFSET).unwrap();
    }

    #[test]
    fn original_partition_table_remains_required() {
        let disk = disk();
        stock_table(&disk);
        let [(userdata, length), (cache, _)] = stock_extents(&disk, MIN_CAPACITY).unwrap();
        assert_eq!(cache, 1280 << 20);
        assert_eq!(userdata, 1704 << 20);
        assert_eq!(userdata + length, 1792 << 20);
        disk.write_all_at(&[0], 0x400 * 512 + 446 + 16 + 4).unwrap();
        assert!(stock_extents(&disk, MIN_CAPACITY).is_err());
    }

    #[test]
    fn volume_selection_counts_tree_and_reserved_tail() {
        let disk = disk();
        assert_eq!(APPS_OFFSET, 80 << 20);
        assert_eq!(sealed_bytes(426240), 1679 << 20);
        for (blocks, size) in [(304798, 1200), (304799, 1712), (426240, 1712), (434846, 1712)] {
            install_header(&disk, blocks);
            let slot = apps_slot(&disk, MIN_CAPACITY).unwrap();
            assert_eq!(slot.bytes, size << 20);
            assert_eq!(slot.version, Some(123));
            assert_eq!(slot.stock_settings(), size == 1200);
            assert_eq!(apps_slot(&disk, MIN_CAPACITY - 512).is_ok(), size == 1200);
        }
        install_header(&disk, 434847);
        assert!(apps_slot(&disk, 4096 << 20).is_err());
    }

    #[test]
    fn interrupted_updates_never_mount_settings_or_promote_a_stock_slot() {
        let disk = disk();
        for (blocks, size) in [(0, 1200), (100, 1200), (426240, 1712)] {
            if blocks > 0 { install_header(&disk, blocks); }
            disk.write_all_at(b"DMPEND03", APPS_OFFSET + 512).unwrap();
            let slot = apps_slot(&disk, MIN_CAPACITY).unwrap();
            assert!(slot.pending && !slot.stock_settings());
            assert_eq!(slot.bytes, size << 20);
        }
    }

    #[test]
    fn legacy_apps_keep_stock_settings_and_corrupt_shared_apps_fail_closed() {
        let disk = disk();
        install_header(&disk, 1200 * 256);
        disk.write_all_at(&[0; 17], APPS_OFFSET).unwrap();
        let legacy = apps_slot(&disk, MIN_CAPACITY).unwrap();
        assert_eq!(legacy.version, None);
        assert!(legacy.stock_settings());
        for (offset, value) in [(7, b'4'), (8, 64), (9, 0), (1048, 1), (1080, 0), (1120, 0xc2), (1144, 0)] {
            install_header(&disk, 426240);
            disk.write_all_at(&[value], APPS_OFFSET + offset).unwrap();
            assert!(apps_slot(&disk, MIN_CAPACITY).is_err(), "accepted damage at {offset}");
        }
    }
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::*;
    use std::{ffi::CString, os::unix::fs::symlink, process::Command};

    // Run under unshare -m as root in the build VM. All writes go to a newly
    // created sparse regular file; only its bounded, autoclear loop is mounted.
    #[test]
    #[ignore = "requires a private Linux mount namespace and loop devices"]
    fn expanded_userdata_and_cache_survive_remount() {
        let root = std::env::temp_dir().join(format!("diamond-emmc-test-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let block = root.join("sys");
        let dev = root.join("dev");
        let dest = root.join("mounted");
        let platform = root.join("platform/controller");
        let disk = platform.join("mmc/card/block/mmcblk1");
        for path in [&block, &dev, &dest, &disk.join("device")] { fs::create_dir_all(path).unwrap(); }
        symlink("/sys/firmware/devicetree/base/mmc@11230000", platform.join("of_node")).unwrap();
        symlink(&disk, block.join("mmcblk1")).unwrap();
        fs::write(disk.join("device/type"), "MMC\n").unwrap();
        let size = 0xe9000000u64;
        fs::write(disk.join("size"), format!("{}", size/512)).unwrap();
        let path = dev.join("mmcblk1");
        let image = fs::File::create_new(&path).unwrap();
        image.set_len(size).unwrap();
        for (offset, blocks) in [(START*512, "425984"), (0x50000000, "8192")] {
            assert!(Command::new("mke2fs").args(["-q","-F","-t","ext4","-b","4096","-E"])
                .arg(format!("offset={offset},nodiscard")).arg(&path).arg(blocks).status().unwrap().success());
        }
        slot_tests::stock_table(&image);
        let target = dest.to_str().unwrap();
        let c_target = CString::new(target).unwrap();
        for volume in ["expanded-userdata","internal-cache"] {
            mount_userdata(&block, &dev, target).unwrap();
            let pref = dest.join("diamond/settings");
            assert!(!pref.exists(), "expected a different filesystem");
            fs::create_dir(dest.join("diamond")).unwrap();
            fs::write(&pref, volume).unwrap();
            assert_eq!(unsafe { umount(c_target.as_ptr()) }, 0);
            mount_userdata(&block, &dev, target).unwrap();
            assert_eq!(fs::read_to_string(&pref).unwrap(), volume);
            assert_eq!(unsafe { umount(c_target.as_ptr()) }, 0);
            // An impossible block count must never result in a userdata mount.
            image.write_all_at(&u32::MAX.to_le_bytes(), START*512 + 1024 + 4).unwrap();
        }
        // Even if a named userdata partition exists, expanded apps and an
        // interrupted update must keep it offline and use private RAM.
        let part = disk.join("mmcblk1p1");
        fs::create_dir(&part).unwrap();
        fs::write(part.join("partition"), "1").unwrap();
        fs::write(part.join("uevent"), "PARTNAME=userdata").unwrap();
        for blocks in [426240, 100] {
            slot_tests::install_header(&image, blocks);
            if blocks == 100 { image.write_all_at(b"DMPEND03", APPS_OFFSET + 512).unwrap(); }
            assert_eq!(mount_userdata(&block, &dev, target).unwrap(), VOLATILE);
            assert_eq!(super::super::mounted_source(target).as_deref(), Some(VOLATILE));
            assert_eq!(fs::metadata(&dest).unwrap().mode() & 0o777, 0o700);
            assert_eq!(unsafe { umount(c_target.as_ptr()) }, 0);
        }
        fs::write(disk.join("device/type"), "SD").unwrap();
        assert!(mount_userdata(&block, &dev, target).is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
