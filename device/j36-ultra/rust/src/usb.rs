// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{fs, io, path::{Path, PathBuf}};
use std::time::{Duration, Instant};

pub const HOST_ID: &str = "/sys/bus/platform/devices/11210800.usb-phy/otg_host";
const BOOT_ATTACHMENT: &str = "otg-boot-";

// Include the origin in the existing atomic attachment record. The mode
// chooser consumes USB_SEEN, but a mode switch can enumerate the same cable
// several times and must not turn an acknowledgement into a new connection.
pub fn attachment_id(boot: bool, pid: u32, uptime: &str) -> String {
    let prefix = if boot { BOOT_ATTACHMENT } else { "otg-" };
    format!("{prefix}{pid}-{uptime}")
}

#[derive(Default)]
pub struct ConnectionNotices {
    last_pc: String,
    host_ready: bool,
}

impl ConnectionNotices {
    // Run on the storage monitor, independently of the link text used by
    // Home and Files. A USB reset can briefly clear that text.
    pub fn announce(&mut self, pc: bool, token: &str, status: &str, port_open: impl FnOnce() -> bool) -> bool {
        if !self.host_ready && (pc || status == "USB DISCONNECTED" || port_open()) {
            self.host_ready = true;
        }
        if pc {
            if status != "USB CONNECTED" || token.is_empty() || token.starts_with(BOOT_ATTACHMENT)
                || token == self.last_pc {
                return false;
            }
            self.last_pc = token.to_owned();
            true
        } else {
            self.host_ready
        }
    }
}

#[test]
fn only_new_usb_attachments_announce_connection() {
    let mut events = ConnectionNotices::default();
    let boot = attachment_id(true, 1, "1.55");
    let first = attachment_id(false, 1, "12.45");
    let second = attachment_id(false, 1, "15.20");
    let mut pc = |token: &str, status: &str| events.announce(true, token, status, || false);
    assert!(!pc("", "USB CONNECTED")); // status before attachment
    assert!(!pc(&boot, "USB CONNECTED"));
    assert!(!pc(&boot, ""));
    assert!(!pc(&boot, "USB CONNECTED")); // restored debug reader
    assert!(pc(&first, "USB CONNECTED"));
    assert!(!pc(&first, ""));
    assert!(!pc(&first, "USB CONNECTED")); // same cable after a bus reset
    assert!(pc(&second, "USB CONNECTED")); // rapid unplug and reconnect
    let mut host = ConnectionNotices::default();
    assert!(!host.announce(false, "", "USB STORAGE READY", || false));
    host.announce(false, "", "USB DISCONNECTED", || false);
    assert!(host.announce(false, "", "USB STORAGE READY", || false));
    let mut empty = ConnectionNotices::default();
    empty.announce(false, "", "", || true);
    assert!(empty.announce(false, "", "USB CONNECTED", || false));
}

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

#[derive(Default)]
pub struct Attachments {
    pub device: bool,
    pub hub: bool,
    pub displaylink: bool,
    pub udl: bool,
}

// Match Linux 6.12 udl's USB ID table on a single interface. A composite
// dock can present a hub, Ethernet, audio and graphics in any probe order.
fn udl_interface(device: &Path) -> bool {
    fs::read_dir(device).into_iter().flatten().flatten().any(|entry| {
        if !entry.file_name().as_encoded_bytes().contains(&b':') { return false; }
        let interface = entry.path();
        [("bInterfaceClass", "ff"), ("bInterfaceSubClass", "00"), ("bInterfaceProtocol", "00")]
            .iter().all(|(field, expected)| {
                fs::read_to_string(interface.join(field)).is_ok_and(|v| v.trim().eq_ignore_ascii_case(expected))
            })
    })
}

pub fn attachments(bus: &Path) -> Attachments {
    let mut found = Attachments::default();
    for entry in fs::read_dir(bus).into_iter().flatten().flatten() {
        let name = entry.file_name();
        let name = name.as_encoded_bytes();
        if name.starts_with(b"usb") || name.contains(&b':') { continue; }
        let Ok(device) = entry.path().canonicalize() else { continue; };
        if !is_otg_controller_path(&device) { continue; }
        let Ok(vendor) = fs::read_to_string(device.join("idVendor")) else { continue; };
        found.device = true;
        found.hub |= fs::read_to_string(device.join("bDeviceClass")).is_ok_and(|v| v.trim() == "09");
        if vendor.trim().eq_ignore_ascii_case("17e9") {
            found.displaylink = true;
            found.udl |= udl_interface(&device);
        }
    }
    found
}

#[test]
fn displaylink_requires_otg_and_the_graphics_interface_even_behind_a_hub() {
    use std::os::unix::fs::symlink;
    let root = std::env::temp_dir().join(format!("diamond-usb-display-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let bus = root.join("bus");
    fs::create_dir(&bus).unwrap();
    let add = |parent: &Path, name: &str, vendor: &str, class: &str| {
        let dev = parent.join(name);
        fs::create_dir_all(&dev).unwrap();
        fs::write(dev.join("idVendor"), vendor).unwrap();
        fs::write(dev.join("bDeviceClass"), class).unwrap();
        symlink(&dev, bus.join(name)).unwrap();
        dev
    };
    let otg = root.join(MUSB_DEVICE);
    add(&otg, "usb1", "1d6b", "09");
    assert!(!attachments(&bus).device);
    let hub = add(&otg, "1-1", "1a40", "09\n");
    add(&hub, "1-1.4", "0bda", "00");
    add(&root, "2-1", "17e9", "00");
    let seen = attachments(&bus);
    assert!(seen.device && seen.hub && !seen.displaylink && !seen.udl);
    let adapter = add(&hub, "1-1.2", "17E9\n", "00");
    let interface = adapter.join("1-1.2:1.0");
    fs::create_dir(&interface).unwrap();
    fs::write(interface.join("bInterfaceClass"), "ff\n").unwrap();
    fs::write(interface.join("bInterfaceSubClass"), "00").unwrap();
    fs::write(interface.join("bInterfaceProtocol"), "01").unwrap();
    let seen = attachments(&bus);
    assert!(seen.displaylink && !seen.udl);
    fs::write(interface.join("bInterfaceProtocol"), "00\n").unwrap();
    let seen = attachments(&bus);
    assert!(seen.hub && seen.udl);
    fs::remove_dir_all(adapter).unwrap();
    let seen = attachments(&bus);
    assert!(seen.hub && !seen.udl);
    fs::remove_dir_all(root).unwrap();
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
