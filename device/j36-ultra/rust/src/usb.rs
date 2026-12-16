// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{fs, io, path::{Path, PathBuf}};
use std::time::{Duration, Instant};

/// Only the idle discovery function may yield to a powered cable. The
/// controller owner must recheck the link before actually unbinding it.
/// Wait past the adapter detector (10 s on Actions) and normal enumeration.
#[derive(Default)]
pub struct IdleCharger {
    samples: Option<(Instant, Instant)>,
}

impl IdleCharger {
    pub fn poll(&mut self, now: Instant, receiving: bool, disconnected: bool) -> bool {
        if !receiving || !disconnected {
            self.samples = None;
            return false;
        }
        let (start, previous) = self.samples.get_or_insert((now, now));
        // Time asleep, or a stalled status reader, is not an observation.
        if now.duration_since(*previous) > Duration::from_secs(3) {
            *start = now;
        }
        *previous = now;
        if now.duration_since(*start) < Duration::from_secs(15) { return false; }
        self.samples = None;
        true
    }
}

#[test]
fn idle_charging_needs_continuous_power_and_no_host() {
    let mut charger = IdleCharger::default();
    let start = Instant::now();
    let mut poll = |t, power, disconnected| {
        charger.poll(start + Duration::from_secs(t), power, disconnected)
    };
    for t in 0..15 { assert!(!poll(t, true, true)); }
    assert!(!poll(15, true, false)); // a late enumeration
    for t in 16..31 { assert!(!poll(t, true, true)); }
    assert!(!poll(31, false, true)); // unplug
    assert!(!poll(32, true, true));
    for t in 48..63 { assert!(!poll(t, true, true)); }
    assert!(poll(63, true, true));
    assert!(!poll(64, true, true));
}

pub const MUSB_DEVICE: &str = "11200000.usb";
pub const MUSB_DRIVER: &str = "/sys/bus/platform/drivers/musb-mtk";

pub const PHY_DEVICE: &str = "11210800.usb-phy";
pub const PHY_DRIVER: &str = "/sys/bus/platform/drivers/j36-mt6592-usb-phy";

pub fn ensure_bound(driver: &Path, device: &str) -> io::Result<()> {
    if driver.join(device).exists() { return Ok(()); }
    let platform = Path::new("/sys/bus/platform/devices").join(device);
    if !platform.exists() { return Err(io::Error::other(format!("{device} absent from platform bus"))); }
    let bind = driver.join("bind");
    if !bind.exists() { return Err(io::Error::other(format!("{} driver unavailable", driver.display()))); }
    match fs::write(bind, device) {
        Ok(()) if driver.join(device).exists() => Ok(()),
        Ok(()) => Err(io::Error::other(format!("{device} probe finished without binding"))),
        Err(_) if driver.join(device).exists() => Ok(()), // concurrent deferred probe succeeded
        Err(e) => {
            let detail = fs::read_to_string("/sys/kernel/debug/devices_deferred").ok()
                .and_then(|list| list.lines().find_map(|line| {
                    let (name, reason) = line.split_once(char::is_whitespace)?;
                    (name == device).then(|| reason.trim().to_owned())
                })).filter(|s| !s.is_empty());
            let message = detail.map_or_else(|| format!("Binding {device}: {e}"),
                |reason| format!("{device}: {reason} ({e})"));
            Err(io::Error::new(e.kind(), message))
        }
    }
}

pub fn is_otg_controller_path(path: &Path) -> bool {
    path.ancestors().any(|parent| parent.file_name().is_some_and(|name| name == MUSB_DEVICE))
}

pub fn otg_udc() -> io::Result<PathBuf> {
    fs::read_dir("/sys/class/udc")?.flatten().map(|entry| entry.path())
        .find(|path| path.canonicalize().is_ok_and(|path| is_otg_controller_path(&path)))
        .ok_or_else(|| io::Error::other("OTG device controller unavailable"))
}

// The MediaTek glue creates a musb-hdrc.N.auto platform child. A successful
// parent probe does not imply that Linux bound a driver to that child.
pub fn controller_child() -> io::Result<PathBuf> {
    let parent = Path::new("/sys/bus/platform/devices").join(MUSB_DEVICE);
    if !parent.exists() { return Err(io::Error::other("OTG controller absent from platform bus")); }
    if !parent.join("driver").exists() {
        return Err(io::Error::other(if !Path::new(MUSB_DRIVER).exists() { "MediaTek driver has not loaded" }
            else if !Path::new(PHY_DRIVER).join(PHY_DEVICE).exists() { "USB PHY has no driver binding" }
            else if Path::new("/sys/bus/platform/devices/usb-transceiver").exists()
                && !Path::new("/sys/bus/platform/devices/usb-transceiver/driver").exists() { "USB2 transceiver has no driver binding" }
            else { "MediaTek controller has no driver binding" }));
    }
    let entries = fs::read_dir(parent)
        .map_err(|e| io::Error::new(e.kind(), format!("MediaTek USB parent: {e}")))?;
    for entry in entries {
        let entry = entry?;
        if entry.file_name().to_string_lossy().starts_with("musb-hdrc.") && entry.file_type()?.is_dir() {
            return Ok(entry.path());
        }
    }
    Err(io::Error::other("MediaTek USB parent has no MUSB child"))
}
