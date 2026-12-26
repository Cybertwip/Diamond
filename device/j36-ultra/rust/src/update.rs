// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::*;
use std::time::Instant;

const VERIFIER: &str = "/opt/diamond/bin/usb-debug";

pub fn split_updates() -> bool {
    Path::new("/etc/diamond-ctw-version").is_file()
}

pub fn identify(file: &Path) -> io::Result<String> {
    let out = Command::new(VERIFIER)
        .arg("--ctw-identify")
        .arg(file)
        .output()?;
    if !out.status.success() {
        return Err(io::Error::other("Invalid update signature"));
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_owned())
}

fn key_down(phys: &str, key: usize, other: usize) -> bool {
    let Ok(entries) = fs::read_dir("/sys/class/input") else {
        return false;
    };
    for entry in entries.flatten() {
        if !entry.file_name().to_string_lossy().starts_with("event")
            || !fs::read_to_string(entry.path().join("device/phys")).is_ok_and(|s| s.trim() == phys)
        {
            continue;
        }
        let Ok(file) = fs::File::open(Path::new("/dev/input").join(entry.file_name())) else {
            continue;
        };
        let mut keys = [0u8; 96];
        if unsafe {
            ioctl(
                file.as_raw_fd(),
                0x80604518u32 as c_ulong,
                keys.as_mut_ptr(),
            )
        } >= 0
        {
            return [key, other]
                .iter()
                .all(|k| keys[k / 8] & (1 << (k % 8)) != 0);
        }
    }
    false
}

fn action() -> usize {
    for key in [0x130, 0x131, 0x220, 0x221] {
        if key_down("j36/input0", key, key) {
            return key;
        }
    }
    0
}

fn next_press() -> usize {
    while action() != 0 {
        thread::sleep(Duration::from_millis(40));
    }
    loop {
        let key = action();
        if key != 0 {
            return key;
        }
        thread::sleep(Duration::from_millis(40));
    }
}

fn offer(file: &Path, requested: Option<&str>) -> io::Result<String> {
    let identity = identify(file)?;
    let (id, _) = identity.split_once(' ').ok_or(io::ErrorKind::InvalidData)?;
    if requested.is_some_and(|expected| expected != id) {
        return Err(io::Error::other("Different signed update"));
    }
    Ok(id.to_owned())
}

fn install(splash: &Splash, requested: Option<&str>) -> io::Result<()> {
    let dir = "/run/diamond-recovery-usb";
    fs::create_dir_all(dir)?;
    splash.update(2, "CONNECT UPDATE DRIVE");
    let deadline = Instant::now() + Duration::from_secs(30);
    while Instant::now() < deadline {
        if usb_host_requested().unwrap_or(false) && !usb_storage_ready() {
            switch_usb(UsbRole::Host)?;
        }
        for entry in fs::read_dir("/sys/class/block")?.flatten() {
            if media_kind(&entry.path()) != Some("USB") {
                continue;
            }
            let node = format!("/dev/{}", entry.file_name().to_string_lossy());
            let flags = MEDIA_MOUNT_FLAGS | MS_RDONLY | 8 | 256;
            if !["vfat", "exfat", "ext4", "ntfs3"].iter().any(|fs| {
                mount_with_options(&node, dir, fs, flags, (*fs == "ext4").then_some("noload"))
                    .is_ok()
            }) {
                continue;
            }
            let path = Path::new(dir).join("update.ctw");
            let result = (|| {
                if !path.symlink_metadata()?.is_file() {
                    return Err(io::ErrorKind::InvalidData.into());
                }
                let id = offer(&path, requested)?;
                if requested.is_none() {
                    splash.update(3, "A INSTALL UPDATE   B CANCEL");
                    if next_press() != 0x130 {
                        return Err(io::ErrorKind::Interrupted.into());
                    }
                }
                if battery_capacity().is_some_and(|v| v < MIN_BOOT_PERCENT) {
                    return Err(io::Error::other("Charge battery before update"));
                }
                let slots = userdata::update_slots()?;
                splash.update(5, "VERIFYING AND INSTALLING");
                let status = Command::new(VERIFIER)
                    .arg("--ctw-install")
                    .arg(&path)
                    .arg(id)
                    .arg(&slots[0].0)
                    .arg(&slots[1].0)
                    .status()?;
                if status.success() {
                    Ok(())
                } else {
                    Err(io::Error::other("Update verification or write failed"))
                }
            })();
            let closed = unsafe { umount(c"/run/diamond-recovery-usb".as_ptr()) };
            if closed != 0 {
                return Err(io::Error::last_os_error());
            }
            if result
                .as_ref()
                .is_err_and(|e| e.kind() == io::ErrorKind::NotFound)
            {
                continue;
            }
            return result;
        }
        thread::sleep(Duration::from_millis(300));
    }
    Err(io::Error::other("No update.ctw on USB"))
}

// Keep the recovery chord and factory reset UI available before applying updates.
pub fn removable(splash: Option<&Splash>) -> io::Result<()> {
    if !split_updates()
        || battery_capacity().is_some_and(|v| v < MIN_BOOT_PERCENT) { return Ok(()); }
    if usb_host_requested().unwrap_or(false) && !usb_storage_ready() {
        if let Err(error) = switch_usb(UsbRole::Host) {
            eprintln!("Diamond: update drive unavailable: {error}");
        } else {
            let deadline = Instant::now() + Duration::from_secs(4);
            while Instant::now() < deadline {
                if fs::read_dir("/sys/class/block")?.flatten().any(|e|
                    media_kind(&e.path()) == Some("USB") && e.path().join("partition").exists()) { break; }
                thread::sleep(Duration::from_millis(100));
            }
        }
    }
    if !fs::read_dir("/sys/class/block")?.flatten().any(|e| media_kind(&e.path()).is_some()) {
        return Ok(());
    }
    if let Some(s) = splash { s.update(7, "CHECKING UPDATES"); }
    let slots = userdata::update_slots()?;
    let status = Command::new(VERIFIER).arg("--ctw-scan").arg(&slots[0].0).arg(&slots[1].0).status()?;
    drop(slots);
    match status.code() {
        Some(0 | 10) => Ok(()),
        Some(11) => request_power_transition(true, true, splash),
        Some(20) | None => {
            if let Some(s) = splash { s.update(7, "UPDATE INTERRUPTED - REINSERT MEDIA AND RESTART"); }
            loop { thread::sleep(Duration::from_secs(1)); }
        }
        _ => Err(io::Error::other("Update media could not be scanned")),
    }
}

pub fn boot(animation: &mut Option<Splash>) {
    let split = split_updates();
    // Split updates scan removable media directly. Only the recovery menu
    // needs settings here. Normal startup prepares them after the scan.
    let recovery_held = || key_down("j36/system-keys", 114, 115);
    if split && !recovery_held() { return; }

    let prefs = userdata::prepare(false, false);
    let marker = Path::new(layout::PREFS).join(layout::UPDATE_PENDING);
    let pending = if split {
        None
    } else {
        // Legacy USB update requests live on the preferences volume.
        let start = Instant::now();
        let mut chord = false;
        while start.elapsed() < Duration::from_secs(3) {
            chord = recovery_held();
            if chord || (start.elapsed() >= Duration::from_millis(300)
                && Path::new(layout::PREFS_READY).exists()) {
                break;
            }
            thread::sleep(Duration::from_millis(50));
        }
        let pending = fs::read_to_string(&marker).ok();
        if !chord && pending.is_none() { return; }
        pending
    };
    drop(animation.take());
    let splash = Splash::titled("RECOVERY");
    let mut choice = 0;
    let mut automatic = pending.as_deref().map(str::trim);
    loop {
        let select = if automatic.is_some() {
            true
        } else {
            splash.update(
                3,
                [
                    if split { "CHECK SD AND USB FOR UPDATES" } else { "PENDRIVE UPDATE" },
                    "RESTORE SETTINGS",
                    "FACTORY RESET DEVICE",
                    "RESTART DEVICE",
                ][choice],
            );
            match next_press() {
                0x220 => {
                    choice = (choice + 3) % 4;
                    false
                }
                0x221 => {
                    choice = (choice + 1) % 4;
                    false
                }
                0x131 => {
                    choice = 3;
                    true
                }
                _ => true,
            }
        };
        if !select {
            continue;
        }
        let result = match choice {
            // Normal startup scans both drives immediately after recovery.
            0 if split => return,
            0 => install(&splash, automatic.take()),
            1 | 2 => {
                if !Path::new(layout::PREFS_READY).is_file() {
                    Err(io::Error::other("Settings offline"))
                } else {
                    splash.update(
                        4,
                        if choice == 1 {
                            "RESET PREFERENCES? A YES B NO"
                        } else {
                            "ERASE INTERNAL FILES? A YES B NO"
                        },
                    );
                    if next_press() != 0x130 {
                        continue;
                    }
                    splash.update(5, "CONFIRM RESET: A YES  B NO");
                    if next_press() != 0x130 {
                        continue;
                    }
                    if choice == 2 {
                        diamond_j36::preferences::request_factory_reset()
                    } else {
                        reset_settings()
                    }
                }
            }
            _ => Ok(()),
        };
        if let Err(e) = result {
            eprintln!("Diamond recovery: {e}");
            splash.update(1, &format!("{e} / B BACK"));
            next_press();
            continue;
        }
        if marker.exists()
            && fs::remove_file(&marker)
                .and_then(|_| fs::File::open(layout::PREFS)?.sync_all())
                .is_err()
        {
            splash.update(1, "CANNOT CLEAR UPDATE REQUEST");
            next_press();
            continue;
        }
        drop(prefs);
        request_power_transition(true, userdata::close(), Some(&splash));
    }
}

fn reset_settings() -> io::Result<()> {
    use diamond_j36::preferences;
    let path = Path::new(layout::settings());
    let old = preferences::read(path)?;
    let mut defaults = preferences::read(Path::new("/opt/diamond/etc/settings"))?;
    if let Some(clock) = old.get("clock_configured") {
        defaults.insert("clock_configured".into(), clock.clone());
    }
    defaults.insert("language".into(), "en".into());
    preferences::write(path, &defaults)?;
    diamond_j36::localization::save_device_language(0)
}
