// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#![deny(warnings)]
use diamond_j36::boot_splash;
#[path = "../clock.rs"]
mod clock;
use diamond_j36::layout;
use diamond_j36::usb::{ensure_bound, PHY_DEVICE, PHY_DRIVER, controller_child, is_otg_controller_path, otg_udc, MUSB_DEVICE, MUSB_DRIVER};
#[path = "../warm_boot.rs"]
mod warm_boot;
#[path = "../userdata.rs"]
mod userdata;
#[path = "../emmc_library.rs"]
mod emmc_library;
#[path = "../update.rs"]
mod update;
#[path = "../init_supervisor.rs"]
mod init_supervisor;
#[path = "../boot_download.rs"]
mod boot_download;
use std::{
    ffi::CString,
    fs, io::{self, Read},
    os::fd::AsRawFd,
    os::raw::{c_char, c_int, c_long, c_ulong, c_void},
    os::unix::{fs::{FileExt, OpenOptionsExt}, process::ExitStatusExt},
    path::Path,
    process::Command,
    thread,
    time::Duration,
};

extern "C" {
    fn mount(source: *const c_char, target: *const c_char, kind: *const c_char,
        flags: c_ulong, data: *const c_void) -> c_int;
    fn umount(target: *const c_char) -> c_int;
    fn umount2(target: *const c_char, flags: c_int) -> c_int;
    fn syscall(number: c_long, ...) -> c_long;
    fn dup2(oldfd: c_int, newfd: c_int) -> c_int;
    fn flock(fd: c_int, operation: c_int) -> c_int;
    fn waitpid(pid: c_int, status: *mut c_int, options: c_int) -> c_int;
    fn statvfs(path: *const c_char, buf: *mut c_void) -> c_int;
    fn sync();
    fn reboot(command: c_int) -> c_int;
    fn posix_fallocate(fd: c_int, offset: i64, len: i64) -> c_int;
    fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int;
    fn setpriority(which: c_int, who: c_int, prio: c_int) -> c_int;
    #[cfg(target_os = "linux")]
    fn swapon(path: *const c_char, flags: c_int) -> c_int;
    #[cfg(target_os = "linux")]
    fn swapoff(path: *const c_char) -> c_int;
}

const MEDIA_MOUNT_FLAGS: c_ulong = 2 | 4; // MS_NOSUID | MS_NODEV
const MS_RDONLY: c_ulong = 1;
const MS_BIND: c_ulong = 4096;
const BROWSER_VOLUMES: &str = "/opt/diamond/volumes";
const BROWSER_DOWNLOADS: &str = "/opt/diamond/volumes/downloads";
const MS_REMOUNT: c_ulong = 32;
fn shutting_down() -> bool { Path::new("/power-transition").exists() }

fn check_power_transition() -> io::Result<()> {
    if shutting_down() { Err(io::Error::new(io::ErrorKind::Interrupted, "Power transition")) }
    else { Ok(()) }
}

const EXT4_IOC_RESIZE_FS: c_ulong = 0x4008_6610; // _IOW('f', 16, __u64)

fn mount_fs(source: &str, target: &str, kind: &str, flags: c_ulong) -> io::Result<()> {
    mount_with_options(source, target, kind, flags, None)
}

fn mount_with_options(source: &str, target: &str, kind: &str, flags: c_ulong, options: Option<&str>) -> io::Result<()> {
    let source = CString::new(source).unwrap();
    let target = CString::new(target).unwrap();
    let kind = CString::new(kind).unwrap();
    let options = options.map(|s| CString::new(s).unwrap());
    let data = options.as_ref().map_or(std::ptr::null(), |s| s.as_ptr().cast());
    let result = unsafe { mount(source.as_ptr(), target.as_ptr(), kind.as_ptr(), flags, data) };
    if result == 0 { Ok(()) } else { Err(io::Error::last_os_error()) }
}

fn mounted_source(target: &str) -> Option<String> {
    fs::read_to_string("/proc/self/mountinfo").ok()?.lines().rev().find_map(|line| {
        let (mount, filesystem) = line.split_once(" - ")?;
        (mount.split_whitespace().nth(4)? == target).then(|| filesystem.split_whitespace().nth(1).map(String::from))?
    })
}

#[derive(PartialEq, Eq)]
struct RemovableDisk {
    path: std::path::PathBuf,
    sequence: u64,
}

impl RemovableDisk {
    fn from_sysfs(path: std::path::PathBuf) -> Option<Self> {
        let whole = if path.join("partition").exists() { path.parent()? } else { &path };
        if is_otg_controller_path(whole) && fs::read_to_string(whole.join("device/state"))
            .is_ok_and(|s| matches!(s.trim(), "offline" | "transport-offline" | "cancel" | "deleted")) {
            return None;
        }
        let sequence = diamond_j36::library::disk_sequence(&path)?;
        Some(Self { path, sequence })
    }

    fn on_otg(&self) -> bool { is_otg_controller_path(&self.path) }
}

fn removable_storage(
    boot_name: Option<String>,
    stop: std::sync::Arc<std::sync::atomic::AtomicBool>,
    recovery: bool,
) {
    use std::collections::{BTreeMap, BTreeSet};
    use std::sync::atomic::Ordering;
    let root = Path::new("/storage");
    if fs::create_dir_all(root).is_err() { return; }
    let _ = std::os::unix::fs::symlink("/share", root.join("Library"));
    // Retry transient sysfs availability while excluding the entire boot disk.
    let mut boot = None;
    if let Some(name) = boot_name {
        loop {
            if stop.load(Ordering::Acquire) || shutting_down() { return; }
            if let Ok(path) = Path::new("/sys/class/block").join(&name).canonicalize() {
                boot = if path.join("partition").exists() { path.parent().map(Path::to_owned) } else { Some(path) };
                if boot.is_some() { break; }
            }
            thread::sleep(Duration::from_millis(500));
        }
    }
    let boot_from_otg = boot.as_deref().is_some_and(is_otg_controller_path);
    let mut retry_at = std::time::Instant::now();
    let mut host_error = None;
    let mut reported_status = "";
    let mut saw_attachment = false;
    let mut mirror = None::<std::process::Child>;
    let mut mirror_retry_at = retry_at;
    let mut camera_retry_at = retry_at;
    let mut ethernet_loaded = false;
    let mut announced_update = None;
    let mut mounted = BTreeMap::<String, RemovableDisk>::new();
    let mut missing = BTreeSet::new();
    let mut rejected = BTreeMap::<String, (RemovableDisk, Option<std::time::Instant>)>::new();
    let mut grounded = false;
    let mut open_id_since = None;
    let mut cable_conflict = false;
    let mut probing_upstream = empty_pc_reader() || vault_bound();
    let mut requested_vault = vault_bound();
    let mut idle = diamond_j36::usb::IdleCharger::default();
    let mut charging = false;
    loop {
        let stopping = stop.load(Ordering::Acquire) || shutting_down();
        // Gadget teardown must finish before the host worker can change the PHY.
        // Keep scanning removable SD storage if the local Library mount fails.
        let host_ready = usb_host_ready();
        if !boot_from_otg && !stopping && host_ready {
            match fs::read_to_string(USB_HOST_ID).ok().as_deref().map(str::trim) {
                Some("1") => { grounded = true; open_id_since = None; }
                Some("0") if grounded => { open_id_since.get_or_insert_with(std::time::Instant::now); }
                _ => open_id_since = None,
            }
        } else if !host_ready { grounded = false; open_id_since = None; }
        let adapter_removed = open_id_since.is_some_and(|since| since.elapsed() >= Duration::from_millis(500));
        let usb = if stopping || adapter_removed { Default::default() } else { usb_attachments() };
        let attached = usb.device;
        let gadget = active_gadget();
        let unbound_reader = gadget.is_some() && unbound_otg_gadget().is_some();
        if !stopping && Path::new("/usb-hardware-ready").exists()
            && !Path::new("/storage-cancel").exists() && (gadget.is_none() || probing_upstream || unbound_reader) {

            let usb_mounted = mounted.values().any(RemovableDisk::on_otg);
            if !boot_from_otg && !attached && !usb_mounted && host_ready {
                let external = fs::read_to_string(USB_EXTERNAL_VBUS).unwrap_or_default();
                let id = fs::read_to_string(USB_HOST_ID).unwrap_or_default();
                match (external.trim(), id.trim()) {
                    ("1","1") => cable_conflict = true,
                    ("0",_) | ("1","0") => cable_conflict = false,
                    _ => {}
                }
            }
            // With open ID this port is a B-device. Some J36 units report
            // zero VBUS even during a verified high-speed PC connection.
            // Let the host enumerate an empty reader to provide independent
            // evidence. Never attach the public image during discovery.
            let host_id = usb_host_requested().ok();
            let discovery = !boot_from_otg && !attached && !usb_mounted && host_id == Some(false);
            let want_vault = !recovery && Path::new("/run/diamond-vault-ready").is_file();
            // Only yield an empty discovery reader. Keep the peripheral role,
            // local SD mounts and storage worker running across a wall charge.
            let eligible = discovery && !recovery && !want_vault && !vault_bound()
                && !Path::new(layout::USB_ATTACHMENT).exists();
            let powered = eligible && otg_voltage() == Some(true)
                && usb_bit("/sys/class/power_supply/usb/vbus_sourcing") == Some(false);
            let detached = powered && probing_upstream && empty_pc_reader() && gadget_link(false) == Some(false);
            if !powered { charging = false; }
            if idle.poll(std::time::Instant::now(), powered, detached)
                && empty_pc_reader() && !vault_bound() && gadget_link(false) == Some(false)
                && stop_gadget().is_ok() {
                charging = true;
                probing_upstream = false;
            }
            if discovery {
                if !charging && (!probing_upstream || (gadget.is_none() && !vault_bound()) || unbound_reader || requested_vault != want_vault)
                    && std::time::Instant::now() >= retry_at {
                    requested_vault = want_vault;
                    retry_at = std::time::Instant::now() + Duration::from_secs(1);
                    probing_upstream = true;
                    if let Err(error) = arm_discovery_reader(want_vault) {
                        eprintln!("Diamond: USB upstream discovery: {error}");
                    }
                }
            } else if probing_upstream && host_id == Some(true) {
                if stop_gadget().is_ok() { probing_upstream = false; }
            } else if !boot_from_otg && host_id == Some(true) && !usb_storage_ready() && std::time::Instant::now() >= retry_at {
                // Keep the root hub registered between hot-plug events.
                match switch_usb(UsbRole::Host) {
                    Ok(()) => {
                        retry_at = std::time::Instant::now() + Duration::from_secs(3);
                        host_error = None;
                        let _ = fs::remove_file("/usb-host-error");
                    }
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => {},
                    Err(error) => {
                        retry_at = std::time::Instant::now() + Duration::from_secs(3);
                        let message = error.to_string();
                        if host_error.as_ref() != Some(&message) {
                            eprintln!("Diamond: USB host: {message}");
                        }
                        let _ = fs::write("/usb-host-error", &message);
                        host_error = Some(message);
                    }
                }
            }
        }
        if !ethernet_loaded && host_ready && attached && !recovery && !stopping {
            let modules = "/usb/system/ethernet-modules";
            if Path::new(modules).join("load.order").is_file() {
                // The network drivers stay registered across OTG role changes.
                // No adapter may switch the PHY out of a live PC session.
                ethernet_loaded = true;
                if let Err(error) = load_modules_for_role(modules, true, false) {
                    eprintln!("Diamond: USB Ethernet modules: {error}");
                }
            }
        }
        if !stopping && host_ready && !recovery && std::time::Instant::now() >= camera_retry_at
            && !Path::new("/sys/bus/usb/drivers/uvcvideo").is_dir() {
            camera_retry_at = std::time::Instant::now() + Duration::from_secs(2);
            let modules = "/usb/system/camera-modules";
            // Only an actual UVC video-control interface on our host can
            // start the optional camera stack; no new role/power changes.
            if Path::new(modules).join("load.order").is_file() && usb_camera_attached() {
                if let Err(error) = load_modules_for_role(modules, false, false) {
                    eprintln!("Diamond: USB camera modules: {error}");
                }
            }
        }
        // Use the same hotplug snapshot as storage. A missing monitor stays
        // with the mirror, removal of the USB adapter releases the worker.
        let now = std::time::Instant::now();
        let want_display = host_ready && usb.udl && !recovery && !stopping;
        if let Some(child) = mirror.as_mut() {
            if child.try_wait().ok().flatten().is_some() {
                mirror = None;
                let _ = fs::remove_file(MIRROR_STATUS);
            } else if !want_display {
                let _ = child.kill();
            }
        }
        if !want_display {
            mirror_retry_at = now;
        } else if mirror.is_none() && now >= mirror_retry_at {
            mirror_retry_at = now + Duration::from_secs(3);
            let _ = fs::remove_file(MIRROR_STATUS);
            let start = load_modules_for_role("/usb/system/display-modules", false, false)
                .and_then(|_| check_power_transition())
                .and_then(|_| {
                    if stop.load(Ordering::Acquire) { return Err(io::ErrorKind::Interrupted.into()); }
                    Command::new("/usb/system/bin/diamond-mirror").args(["-n", "udl", "-1"]).spawn()
                });
            match start {
                Ok(child) => mirror = Some(child),
                Err(error) => eprintln!("Diamond: USB graphics: {error}"),
            }
        }
        let stopping = stopping || stop.load(Ordering::Acquire) || shutting_down();
        let devices: BTreeMap<_,_> = match fs::read_dir("/sys/class/block") {
            Ok(entries) => entries.flatten()
                .filter_map(|entry| {
                    let path = entry.path();
                    let kind = media_kind(&path)?;
                    if kind == "SD" && Path::new("/usb/diamond-apps.marker").exists() { return None; }
                    if boot.is_none() && kind != "USB" { return None; }
                    let physical = path.canonicalize().ok()?;
                    if boot.as_ref().is_some_and(|boot| physical.starts_with(boot)) { return None; }
                    if !path.join("partition").exists() &&
                        fs::read_dir(&path).ok()?.flatten().any(|p| p.path().join("partition").exists()) {
                        return None;
                    }
                    if adapter_removed && is_otg_controller_path(&physical) { return None; }
                    Some((entry.file_name().into_string().ok()?, RemovableDisk::from_sysfs(physical)?))
                }).collect(),
            Err(_) => {
                if stopping && mounted.is_empty() { break; }
                thread::sleep(Duration::from_millis(500));
                continue;
            }
        };
        mounted.retain(|name, identity| {
            let present = devices.get(name) == Some(identity);
            if present { missing.remove(name); }
            // Confirm removal across two scans. A transient sysfs lookup
            // failure must not detach a live mount during a file transfer.
            if !stopping && (present || missing.insert(name.clone())) { return true; }
            let path = root.join(name);
            let target = CString::new(path.to_string_lossy().as_bytes()).unwrap();
            let result = if present {
                unsafe { umount(target.as_ptr()) }
            } else {
                unsafe { umount2(target.as_ptr(), 2) } // MNT_DETACH after physical removal
            };
            if result != 0 {
                let error = io::Error::last_os_error();
                // EINVAL/ENOENT also cover a mount already removed externally.
                if !matches!(error.raw_os_error(), Some(2 | 22)) { return true; }
            }
            let _ = fs::remove_dir(path);
            let _ = fs::remove_file(Path::new(layout::VOLUME_LABELS).join(name));
            missing.remove(name);
            false
        });
        rejected.retain(|name, (identity, retry)| {
            devices.get(name) == Some(identity) && retry.is_none_or(|at| std::time::Instant::now() < at)
        });
        if stopping {
            if mounted.is_empty() { break; }
            thread::sleep(Duration::from_millis(100));
            continue;
        }
        if stop.load(Ordering::Acquire) { continue; }
        for (name, identity) in devices {
            if stop.load(Ordering::Acquire) || shutting_down() { break; }
            if mounted.contains_key(&name) || rejected.contains_key(&name) { continue; }
            if !Path::new("/dev").join(&name).exists() { continue; }
            let target = root.join(&name);
            if let Some(source) = mounted_source(target.to_str().unwrap_or("")) {
                if source == format!("/dev/{name}") { mounted.insert(name, identity); }
                continue;
            }
            if fs::create_dir_all(&target).is_err() { continue; }
            let source = CString::new(format!("/dev/{name}")).unwrap();
            let destination = CString::new(target.to_string_lossy().as_bytes()).unwrap();
            // ext4 must not replay its journal on an external read-only mount.
            if identity.on_otg() {
                // The request queue belongs to the whole disk rather than its partition.
                let disk=if identity.path.join("partition").exists() { identity.path.parent() } else { Some(identity.path.as_path()) };
                if let Some(disk)=disk { let _ = fs::write(disk.join("queue/read_ahead_kb"),"1024"); }
            }
            let flags = if media_kind(&identity.path) == Some("SD") {
                MEDIA_MOUNT_FLAGS
            } else {
                MEDIA_MOUNT_FLAGS | 8 // MS_NOEXEC on USB drives
            };
            let kind = ["vfat", "exfat", "ntfs3", "ext4"].into_iter().find(|kind| {
                let data = match *kind {
                    "ext4" => b"noload\0".as_ptr().cast(),
                    "vfat" => b"utf8=1\0".as_ptr().cast(),
                    _ => std::ptr::null(),
                };
                let kind = CString::new(*kind).unwrap();
                unsafe { mount(source.as_ptr(), destination.as_ptr(), kind.as_ptr(),
                    flags | MS_RDONLY, data) == 0 }
            });
            let os_media = kind.is_some() && (target.join("system/bin/dashboard").exists() || target.join("dashboard").exists() || target.join("diamond.marker").is_file());
            if let Some(kind) = kind.filter(|_| !os_media) {
                // Check for Diamond on a read-only mount first. Filesystems that
                // need repair remain available for copying files out.
                let source = format!("/dev/{name}");
                if let Err(error) = mount_fs(&source, &target.to_string_lossy(), kind, flags | MS_REMOUNT) {
                    eprintln!("Diamond: {name} remains read-only: {error}");
                }
                let label = volume_label(&source).unwrap_or_else(|| if identity.on_otg() { "USB drive" } else { "SD card" }.into());
                let labels = Path::new(layout::VOLUME_LABELS);
                let _ = fs::create_dir_all(labels).and_then(|_| fs::write(labels.join(&name), label));
                eprintln!("Diamond: mounted removable storage {name}");
                mounted.insert(name, identity);
            } else {
                if os_media { unsafe { umount2(destination.as_ptr(), 2); } }
                let _ = fs::remove_dir(target);
                // A delayed device node or temporary I/O error must not blacklist
                // a drive for its entire connection. OS media remain excluded.
                let retry = (!os_media).then(|| std::time::Instant::now() + Duration::from_secs(10));
                eprintln!("Diamond: removable storage {name}: {}", if os_media { "OS media excluded" } else { "mount failed; retrying" });
                rejected.insert(name, (identity, retry));
            }
        }
        if !recovery && !stopping && !update::split_updates() {
            let bundle = mounted.iter().filter(|(_, disk)| disk.on_otg())
                .map(|(name,_)| root.join(name).join("update.ctw"))
                .find(|p| p.symlink_metadata().is_ok_and(|m| m.is_file()));
            let identity = bundle.as_ref().and_then(|p| {
                use std::os::unix::fs::MetadataExt;
                let m = p.symlink_metadata().ok()?;
                Some((p.clone(),m.dev(),m.ino(),m.len(),m.mtime(),m.mtime_nsec()))
            });
            if identity != announced_update {
                announced_update = identity;
                let _ = fs::remove_file(layout::UPDATE_OFFER);
                if let Some(file) = bundle {
                    let offer = update::identify(&file).unwrap_or_else(|_| "INVALID".into());
                    if offer.split_once(' ').is_some_and(|(_,v)| fs::read_to_string("/firmware-version").is_ok_and(|cur|cur.trim()==v)) { continue; }
                    let _ = fs::write("/run/diamond-update.tmp", offer)
                        .and_then(|_| fs::rename("/run/diamond-update.tmp",layout::UPDATE_OFFER));
                }
            }
        }
        let storage_attached = mounted.values().any(RemovableDisk::on_otg);
        let connected = attached || storage_attached;
        saw_attachment |= connected;
        let status = if cable_conflict && !connected { "CHECK USB ADAPTER" } else if storage_attached { "USB STORAGE READY" }
            else if attached && rejected.values().any(|(disk, _)| disk.on_otg()) { "USB STORAGE UNAVAILABLE" }
            else if want_display && mirror.is_some() {
                mirror_label(&fs::read_to_string(MIRROR_STATUS).unwrap_or_default())
            }
            else if want_display { "DISPLAYLINK UNAVAILABLE" }
            else if usb.displaylink && !usb.udl { "UNSUPPORTED DISPLAYLINK" }
            else if usb.hub { "USB HUB CONNECTED" }
            else if connected { "USB CONNECTED" }
            else if saw_attachment { "USB DISCONNECTED" }
            else if host_error.is_some() { "USB HOST UNAVAILABLE" }
            else { "" };
        if status != reported_status && fs::write(diamond_j36::USB_HOST_STATUS, status).is_ok() {
            reported_status = status;
        }
        thread::sleep(Duration::from_millis(500));
    }
    let _ = fs::remove_file(layout::UPDATE_OFFER);
    let _ = fs::remove_file("/usb-host-error");
    // PC mode can insert the prepared disk into this same empty reader.
    // Keeping the UDC up also preserves physical attachment during slow SD I/O.
    if vault_bound() || probing_upstream && !fs::read_to_string("/storage-mode").is_ok_and(|s|s.trim()=="pc") {
        if let Err(error) = stop_gadget() { eprintln!("Diamond: release discovery reader: {error}"); }
    }
    let _ = fs::remove_file(diamond_j36::USB_HOST_STATUS);
    if let Some(child) = mirror.as_mut() {
        let _ = child.kill();
        let _ = child.wait();
        let _ = fs::remove_file(MIRROR_STATUS);
    }
    // The role switch or shutdown releases the controller after the mounts close.
}

fn boot_option(option: &str) -> bool {
    fs::read_to_string("/proc/cmdline").unwrap_or_default()
        .split_whitespace().any(|word| word == option)
}

fn load_modules(directory: &str, best_effort: bool) -> io::Result<()> {
    load_modules_for_role(directory, best_effort, boot_option("diamond.usb=peripheral"))
}

fn load_modules_for_role(directory: &str, best_effort: bool, peripheral: bool) -> io::Result<()> {
    load_modules_with_gadget(directory, best_effort, peripheral, None)
}

fn load_modules_with_gadget(directory: &str, best_effort: bool, peripheral: bool, gadget_args: Option<&str>) -> io::Result<()> {
    // Linux ARM EABI __NR_init_module.
    const INIT_MODULE: c_long = 128;
    let order = fs::read_to_string(Path::new(directory).join("load.order"))
        .map_err(|e| io::Error::new(e.kind(), format!("{directory}/load.order: {e}")))?;
    for line in order.lines().filter(|line| !line.is_empty()) {
        if directory.starts_with("/usb/") || matches!(directory, "/gadget-modules" | "/debug-modules" | "/modules" | "/usb-phy-modules" | "/usb-pc-modules") {
            check_power_transition()?;
        }
        let mut parts = line.splitn(2, ' ');
        let name = parts.next().unwrap();
        let args = parts.next().unwrap_or("");
        let module = name.trim_end_matches(".ko").replace('-', "_");
        if Path::new("/sys/module").join(module).exists() { continue; }
        let args = if name == "j36_mt6592_usb_phy.ko" && peripheral {
            "vbus=0 peripheral=1"
        } else if name == "j36_mt6592_usb_phy.ko" {
            "vbus=0"
        } else if name == "mediatek.ko" {
            if peripheral { "diamond_peripheral=1" } else { "diamond_peripheral=0" }
        } else if name == "j36_mt6592_pmic.ko" {
            // J36 Ultra has a dedicated DC inlet. OTG observations must
            // never select a charging current or take ownership of D+/D-.
            "dc_only=1 bc11=0 bc11_boot=0"
        } else if matches!(name, "g_mass_storage.ko" | "g_acm_ms.ko") {
            gadget_args.ok_or_else(|| io::Error::other("USB mass storage configuration is missing"))?
        } else { args };
        let args = CString::new(args).unwrap();
        let bytes = match fs::read(Path::new(directory).join(name)) {
            Ok(bytes) => bytes,
            Err(error) if best_effort => { eprintln!("Diamond: module {name}: {error}"); continue; }
            Err(e) => return Err(io::Error::new(e.kind(), format!("Reading {directory}/{name}: {e}"))),
        };
        let started = std::time::Instant::now();
        eprintln!("Diamond: loading {name}");
        let result = unsafe { syscall(INIT_MODULE, bytes.as_ptr(), bytes.len(), args.as_ptr()) };
        let error = (result != 0).then(io::Error::last_os_error);
        eprintln!("Diamond: {name} returned after {:?}", started.elapsed());
        if let Some(error) = error {
            if error.raw_os_error() == Some(17) { continue; }
            eprintln!("Diamond: module {name}: {error}");
            if !best_effort { return Err(io::Error::new(error.kind(), format!("Loading {name}: {error}"))); }
        }
    }
    Ok(())
}

// Classify the whole disk behind a device or partition. MMC card type is
// authoritative independently of the slot card-detect mechanism.
fn volume_label(source: &str) -> Option<String> {
    let out = Command::new("/opt/diamond/bin/volume-label").arg(source).output().ok()?;
    if !out.status.success() { return None; }
    let label: String = String::from_utf8_lossy(&out.stdout).chars()
        .filter(|c| !c.is_control()).take(64).collect();
    let label = label.trim();
    (!label.is_empty()).then(|| label.to_owned())
}

fn media_kind(disk: &Path) -> Option<&'static str> {
    let physical = disk.canonicalize().ok()?;
    let whole = if disk.join("partition").exists() { physical.parent()? } else { &physical };
    if whole.components().any(|part| {
        let name = part.as_os_str().to_string_lossy();
        name.strip_prefix("usb").is_some_and(|suffix| {
            !suffix.is_empty() && suffix.bytes().all(|b| b.is_ascii_digit())
        })
    }) {
        return Some("USB");
    }
    if whole.components().any(|p| p.as_os_str() == "11230000.mmc") { return None; }
    if fs::read_to_string(whole.join("device/type")).ok().as_deref().map(str::trim) == Some("SD") {
        return Some("SD");
    }
    // This board describes only the removable MSDC1 controller. Use its
    // verified ancestry when the card-type attribute is missing.
    if whole.components().any(|part| part.as_os_str() == "11240000.mmc")
        && !whole.file_name()?.to_string_lossy().contains("boot")
        && !whole.file_name()?.to_string_lossy().contains("rpmb") {
        return Some("SD");
    }
    None
}

// Raw Diamond images put ext4 directly on the media. Never grow a partition
// or a disk with a partition table, even if it contains a copied dashboard.
fn expandable_media_sectors(name: &str) -> Option<u64> {
    let disk = Path::new("/sys/class/block").join(name);
    if disk.join("partition").exists() || media_kind(&disk).is_none() {
        return None;
    }
    for child in fs::read_dir(&disk).ok()? {
        if child.ok()?.path().join("partition").exists() { return None; }
    }
    fs::read_to_string(disk.join("size")).ok()?.trim().parse().ok()
}

fn ext4_size(device: &str) -> io::Result<(u64, u64)> {
    ext4_size_at(&fs::File::open(device)?, 0)
}

fn ext4_size_at(disk: &fs::File, offset: u64) -> io::Result<(u64, u64)> {
    let mut superblock = [0u8; 1024];
    disk.read_exact_at(&mut superblock, offset + 1024)?;
    let u32_at = |offset: usize| u32::from_le_bytes(superblock[offset..offset + 4].try_into().unwrap());
    let log_block_size = u32_at(24);
    if superblock[56..58] != [0x53, 0xef] || log_block_size > 6 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid ext4 superblock"));
    }
    let mut blocks = u64::from(u32_at(4));
    if u32_at(96) & 0x80 != 0 { // EXT4_FEATURE_INCOMPAT_64BIT
        blocks |= u64::from(u32_at(0x150)) << 32;
    }
    Ok((blocks, 1024u64 << log_block_size))
}

// The kernel handles metadata placement and journaling through its ext4
// online resize ioctl, avoiding a separate resize2fs binary in BOOTIMG.
fn expand_media(device: &str, target: &str, sectors: u64) -> io::Result<()> {
    let (blocks, block_size) = ext4_size(device)?;
    let capacity = sectors.checked_mul(512).ok_or_else(|| {
        io::Error::new(io::ErrorKind::InvalidData, "invalid media capacity")
    })? / block_size;
    if blocks >= capacity { return Ok(()); }

    let root = fs::File::open(target)?;

    let mut current = blocks;
    // Keep each journaled transaction bounded and report actual progress.
    // Resume from the on-disk size after an interrupted boot.
    let step = (256 * 1024 * 1024 / block_size).max(1);
    while current < capacity {
        check_storage_transition()?;
        let next = current.saturating_add(step).min(capacity);
        let message = format!("EXPANDING STORAGE {} / {} MiB",
            next * block_size / 1048576, capacity * block_size / 1048576);
        println!("Diamond: {message}");
        if unsafe { ioctl(root.as_raw_fd(), EXT4_IOC_RESIZE_FS, &next as *const u64) } != 0 {
            return Err(io::Error::last_os_error());
        }
        root.sync_all()?;
        current = ext4_size(device)?.0;
        if current < next {
            return Err(io::Error::other("ext4 resize did not reach the requested capacity"));
        }
    }
    println!("Diamond: media expansion complete");
    Ok(())
}

// Only legacy boots can load a dashboard from removable media. Retail
// firmware probes the internal apps image first, then runs the embedded
// dashboard while continuing to look for a late eMMC device.
fn embedded_dashboard_delay(boot_only: bool, legacy_media: bool) -> Duration {
    if !boot_only && legacy_media { Duration::from_secs(5) } else { Duration::ZERO }
}

// A missing executable, a signal and a failed launch are all recoverable.
// Only an explicit power request can enter the storage shutdown path.
fn dashboard_retry_delay(code: Option<i32>, power_pending: bool, retries: u8) -> Option<Duration> {
    if power_pending || matches!(code, Some(72 | 73)) { return None; }
    Some(Duration::from_millis(500 << retries.min(6)))
}

#[test]
fn repeated_dashboard_failures_never_request_power_off() {
    for code in [None, Some(0), Some(1), Some(101)] {
        assert_eq!(dashboard_retry_delay(code, false, 0), Some(Duration::from_millis(500)));
        assert_eq!(dashboard_retry_delay(code, false, 1), Some(Duration::from_secs(1)));
        assert_eq!(dashboard_retry_delay(code, false, 2), Some(Duration::from_secs(2)));
        assert_eq!(dashboard_retry_delay(code, false, u8::MAX), Some(Duration::from_secs(32)));
    }
    assert_eq!(dashboard_retry_delay(Some(72), false, 0), None);
    assert_eq!(dashboard_retry_delay(Some(73), false, 5), None);
    assert_eq!(dashboard_retry_delay(None, true, 1), None);
}

#[test]
fn only_legacy_removable_boot_waits_for_sd() {
    assert_eq!(embedded_dashboard_delay(false, false), Duration::ZERO);
    assert_eq!(embedded_dashboard_delay(true, false), Duration::ZERO);
    assert_eq!(embedded_dashboard_delay(true, true), Duration::ZERO);
    assert_eq!(embedded_dashboard_delay(false, true), Duration::from_secs(5));
}

fn find_dashboard(legacy_media: bool, peripheral: bool, recover_crash: bool, splash: Option<&Splash>) -> Result<(&'static str, String), String> {
    if let Some(source) = mounted_source(userdata::APPS_MOUNT) {
        return Ok(("eMMC", source.trim_start_matches("/dev/").to_owned()));
    }
    if mounted_source("/usb").is_none() {
        if let Ok(name) = userdata::mount_apps() { return Ok(("eMMC", name)); }
    }
    if let Some(source) = mounted_source("/usb") {
        if source.starts_with("/dev/loop") && Path::new("/usb/diamond-apps.marker").is_file() {
            return Ok(("eMMC", source[5..].to_owned()));
        }
        if let Some(name) = source.strip_prefix("/dev/").filter(|_| legacy_media) {
            if fs::read_to_string("/usb/diamond.marker").is_ok_and(|s| s.trim() == "Diamond J36 Ultra v1") {
                if let Some(kind) = media_kind(&Path::new("/sys/class/block").join(name)) {
                    return Ok((kind, name.to_owned()));
                }
            }
        }
    }
    // Retail boots trust only the internal runtime. Removable media may
    // supply signed updates, never executable fallback system files.
    if !legacy_media { return Err("INTERNAL APPS OFFLINE".into()); }
    let mut devices: Vec<_> = match fs::read_dir("/sys/class/block") {
        Ok(entries) => entries.flatten().filter_map(|entry| {
            let name = entry.file_name().into_string().ok()?;
            if !name.starts_with("sd") && !name.starts_with("mmcblk") { return None; }
            let kind = media_kind(&entry.path())?;
            let partition = entry.path().join("partition").exists();
            Some((name, kind, partition))
        }).collect(),
        Err(error) => return Err(format!("BLOCK DEVICES: {error}")),
    };
    // Keep the root volume independent of OTG role changes when SD is available.
    devices.sort_by_key(|(name, kind, partition)| (*kind != "SD", !*partition, name.clone()));
    let mut failure = None;
    for (name, kind, _) in devices {
        if peripheral && kind != "SD" { continue; }
        if kind == "SD" {
            let disk = Path::new("/sys/class/block").join(&name);
            if let Ok(physical) = disk.canonicalize() {
                let whole = if disk.join("partition").exists() {
                    physical.parent().unwrap_or(&physical)
                } else {
                    &physical
                };
                // Sequential dashboard and asset loading benefits from a
                // larger read-ahead window on removable flash.
                let _ = fs::write(whole.join("queue/read_ahead_kb"), "1024");
            }
        }
        let device = format!("/dev/{name}");
        if let Some(splash) = splash { splash.update(7, "READING STORAGE"); }
        if let Err(error) = ext4_size(&device) {
            failure = Some(format!("{name}: {error}"));
            continue;
        }
        if let Err(error) = mount_with_options(&device, "/usb", "ext4", MEDIA_MOUNT_FLAGS | MS_RDONLY, Some("noload")) {
            failure = Some(format!("{name}: {error}"));
            continue;
        }
        if fs::read_to_string("/usb/diamond.marker").ok().as_deref().map(str::trim) == Some("Diamond J36 Ultra v1")
            && (Path::new(layout::path("/usb/system/bin/dashboard", "/usb/dashboard")).is_file()
                || (Path::new(layout::DASHBOARD).is_file() && Path::new("/usb/system/apps").is_dir())) {
            // Read-only discovery must never replay the journal before resume.
            let snapshot = if kind == "SD" && !recover_crash { warm_boot::probe(&name) } else { None };
            if unsafe { umount(b"/usb\0".as_ptr().cast()) } != 0 {
                return Err(format!("{name}: cannot close discovery mount"));
            }
            if let Some((resume_device, offset)) = snapshot {
                if let Some(splash) = splash { splash.update(7, "RESTORING SYSTEM"); }
                if let Err(error) = warm_boot::resume(&resume_device, offset) { eprintln!("Diamond: resume: {error}"); }
            }
            mount_fs(&device, "/usb", "ext4", MEDIA_MOUNT_FLAGS | MS_RDONLY)
                .map_err(|error| format!("{name}: {error}"))?;
            println!("Diamond: dashboard on {kind} ({device})");
            return Ok((kind, name));
        }
        failure = Some(format!("{name}: DIAMOND FILES MISSING"));
        unsafe { umount(b"/usb\0".as_ptr().cast()); }
    }
    Err(failure.unwrap_or_else(|| {
        let hosts = fs::read_dir("/sys/class/mmc_host").map(|entries| entries.flatten().count()).unwrap_or(0);
        if hosts == 0 { "SD CONTROLLER NOT READY".into() }
        else if peripheral { "INSERT DIAMOND SD CARD".into() }
        else { "INSERT DIAMOND SD OR USB MEDIA".into() }
    }))
}

fn expand_dashboard(name: &str, retry: bool) -> io::Result<()> {
    let marker = fs::read_to_string(layout::path("/usb/storage/expand", "/usb/diamond.expand")).unwrap_or_default();
    if marker == "resize-failed-v1\n" && !retry {
        return Err(io::Error::other("Previous expansion failed"));
    }
    if !matches!(marker.as_str(), "whole-disk-v1\n" | "expanding-v1\n" | "resize-failed-v1\n") { return Ok(()); }
    let Some(sectors) = expandable_media_sectors(name) else { return Ok(()); };
    write_expansion_marker("expanding-v1\n")?;
    let result = expand_media(&format!("/dev/{name}"), "/usb", sectors);
    write_expansion_marker(if result.is_ok() { "expanded-v1\n" }
        else if check_storage_transition().is_err() { "expanding-v1\n" } else { "resize-failed-v1\n" })?;
    result
}

fn write_expansion_marker(marker: &str) -> io::Result<()> {
    fs::write(layout::path("/usb/storage/.expand.tmp", "/usb/.diamond.expand.tmp"), marker)?;
    fs::File::open(layout::path("/usb/storage/.expand.tmp", "/usb/.diamond.expand.tmp"))?.sync_all()?;
    fs::rename(layout::path("/usb/storage/.expand.tmp", "/usb/.diamond.expand.tmp"), layout::path("/usb/storage/expand", "/usb/diamond.expand"))?;
    fs::File::open(Path::new(share_path()).parent().unwrap())?.sync_all()
}

use layout::share_image as share_path;
// musl ARM statvfs has two unsigned longs followed by 64-bit counters.
#[repr(C)]
struct Space { block: c_ulong, fragment: c_ulong, blocks: u64, free: u64, available: u64, rest: [u64; 24] }
fn available_bytes(path: &std::ffi::CStr) -> io::Result<u64> {
    let mut space: Space = unsafe { std::mem::zeroed() };
    if unsafe { statvfs(path.as_ptr(), (&mut space as *mut Space).cast()) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(space.available.saturating_mul(space.fragment as u64))
}

fn share_capacity() -> io::Result<u64> {
    Ok(available_bytes(c"/usb")? / 2 / 512 * 512)
}

const SHARE_LABEL: &[u8; 11] = b"VIRTUA     ";
use diamond_j36::share_disk::{attach_loop, new_disk_signature, share_partition, MBR_DISK_SIGNATURE};

fn share_disk_signature(image: &fs::File) -> io::Result<u32> {
    let mut bytes = [0; 4];
    image.read_exact_at(&mut bytes, MBR_DISK_SIGNATURE)?;
    Ok(u32::from_le_bytes(bytes))
}

fn ensure_share_disk_signature(image: &fs::File) -> io::Result<()> {
    if share_disk_signature(image)? == 0 {
        image.write_all_at(&new_disk_signature()?.to_le_bytes(), MBR_DISK_SIGNATURE)?;
        image.sync_all()?;
    }
    Ok(())
}

#[cfg(test)]
mod share_tests {
    use super::*;

    #[cfg(target_os = "linux")]
    #[test]
    #[ignore = "requires a private mount namespace and empty ext4 loop volume mounted at /run/diamond-userdata"]
    fn private_swap_is_reusable_and_lower_priority_than_zram() -> io::Result<()> {
        assert!(mounted_source("/run/diamond-userdata").is_some_and(|s| s.starts_with("/dev/loop")));
        assert!(Path::new("/run/diamond-userdata/.swap-test-volume").is_file());
        assert!(!Path::new(RUNTIME_SWAP).exists());
        fs::create_dir_all(layout::PREFS)?;
        fs::write("/run/diamond-preferences-volume", "userdata")?;
        start_runtime_swap()?;
        assert!(runtime_swap_active()?);
        struct Release;
        impl Drop for Release {
            fn drop(&mut self) { unsafe { swapoff(c"/run/diamond-userdata/diamond/runtime.swap".as_ptr()); } }
        }
        let _release = Release;
        let before = fs::metadata(RUNTIME_SWAP)?;
        start_runtime_swap()?;
        let swaps = fs::read_to_string("/proc/swaps")?;
        let line = swaps.lines().find(|l| l.split_whitespace().next() == Some(RUNTIME_SWAP)).unwrap();
        assert_eq!(line.split_whitespace().last(), Some("10"));
        assert_eq!(unsafe { swapoff(c"/run/diamond-userdata/diamond/runtime.swap".as_ptr()) }, 0);
        start_runtime_swap()?;
        use std::os::unix::fs::MetadataExt;
        assert_eq!(fs::metadata(RUNTIME_SWAP)?.ino(), before.ino());
        Ok(())
    }

    #[test]
    fn repairing_an_existing_share_changes_only_the_missing_signature() -> io::Result<()> {
        let timestamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap();
        let path = std::env::temp_dir().join(format!("diamond-share-{}-{}", std::process::id(), timestamp.as_nanos()));
        let image = fs::OpenOptions::new().read(true).write(true).create_new(true).open(&path)?;
        fs::remove_file(path)?;
        let mut original = [0xa5; 1024];
        let signature = MBR_DISK_SIGNATURE as usize..MBR_DISK_SIGNATURE as usize + 4;
        original[signature.clone()].fill(0);
        image.write_all_at(&original, 0)?;

        ensure_share_disk_signature(&image)?;
        let written = share_disk_signature(&image)?;
        assert_ne!(written, 0);
        ensure_share_disk_signature(&image)?;
        original[signature].copy_from_slice(&written.to_le_bytes());

        let mut actual = [0; 1024];
        image.read_exact_at(&mut actual, 0)?;
        assert_eq!(actual, original);
        Ok(())
    }
}

fn format_share(file: &fs::File, bytes: u64) -> io::Result<()> {
    diamond_j36::share_disk::format_new(file, bytes, SHARE_LABEL,
        [b"GAMES      ", b"MEDIA      ", b"BOOKS      ", b"DOWNLO~1   ", b"VIRTUA     ", b"ANDROID    ", b"WINDOWS    "])
}

fn prepare_share() -> io::Result<()> {
    mount_fs("none", "/usb", "ext4", MEDIA_MOUNT_FLAGS | MS_REMOUNT)?;
    if Path::new(share_path()).exists() {
        let metadata = fs::symlink_metadata(share_path())?;
        if !metadata.is_file() { return Err(io::Error::other("Invalid share image")); }
        // Existing volumes keep their capacity and contents. Legacy 64 MiB
        // shares are retained as a backup when a new partitioned disk is made.
        let mut header = [0u8; 512];
        fs::File::open(share_path())?.read_exact_at(&mut header, 0)?;
        if matches!(header[450], 0x0b | 0x0c) && header[510..] == [0x55, 0xaa] {
            let image = fs::OpenOptions::new().read(true).write(true).open(share_path())?;
            rename_share(&image)?;
            return ensure_share_disk_signature(&image);
        }
        if metadata.len() != 64*1024*1024 || Path::new(layout::path("/usb/storage/share.legacy.img", "/usb/diamond-share.legacy.img")).exists() {
            return Err(io::Error::other("Unrecognized share; back up before replacing"));
        }
    }
    let temporary = layout::path("/usb/storage/.share.tmp", "/usb/.diamond-share.tmp");
    match fs::remove_file(temporary) {
        Ok(()) => {}, Err(error) if error.kind() == io::ErrorKind::NotFound => {}, Err(error) => return Err(error),
    }
    let bytes = share_capacity()?;
    if !(36 * 1024 * 1024..=u64::from(u32::MAX) * 512).contains(&bytes) {
        return Err(io::Error::other("Free space outside FAT32 share limits"));
    }
    let result = (|| {
        let file = fs::OpenOptions::new().write(true).create_new(true).open(temporary)?;
        // Reserve the entire backing file in ext4 unwritten extents, so host
        // writes cannot run out of space. Report progress between allocations.

        let mut reserved = 0u64;
        while reserved < bytes {
            check_storage_transition()?;
            let length = (bytes - reserved).min(16 * 1024 * 1024);
            let error = unsafe { posix_fallocate(file.as_raw_fd(), reserved as i64, length as i64) };
            if error != 0 { return Err(io::Error::from_raw_os_error(error)); }
            reserved += length;
            if reserved % (256*1024*1024) == 0 || reserved == bytes {
                eprintln!("Diamond: reserved {} / {} MiB for VIRTUA", reserved/1048576, bytes/1048576);
            }
        }
        format_share(&file, bytes)?;
        file.sync_all()?;
        if Path::new(share_path()).exists() { fs::rename(share_path(),layout::path("/usb/storage/share.legacy.img", "/usb/diamond-share.legacy.img"))?; }
        if let Err(error) = fs::rename(temporary, share_path()) {
            if Path::new(layout::path("/usb/storage/share.legacy.img", "/usb/diamond-share.legacy.img")).exists() { let _ = fs::rename(layout::path("/usb/storage/share.legacy.img", "/usb/diamond-share.legacy.img"), share_path()); }
            return Err(error);
        }
        fs::File::open(Path::new(share_path()).parent().unwrap())?.sync_all()
    })();
    if result.is_err() { let _ = fs::remove_file(temporary); }
    result
}

// Rename an existing public volume in place while no gadget or loop mount owns
// it. Follow the FAT root chain so labels survive ordinary host file activity.
fn rename_share(image: &fs::File) -> io::Result<()> {
    let (base, length) = share_partition(image)?.ok_or_else(|| io::Error::other("Expected FAT32 partition"))?;
    let mut boot = [0u8; 512];
    image.read_exact_at(&mut boot, base)?;
    let u16_at = |offset: usize| u16::from_le_bytes(boot[offset..offset+2].try_into().unwrap());
    let u32_at = |offset: usize| u32::from_le_bytes(boot[offset..offset+4].try_into().unwrap());
    let sectors = u64::from(u32_at(32));
    let reserved = u64::from(u16_at(14));
    let fat = u64::from(u32_at(36));
    let cluster_sectors = u64::from(boot[13]);
    let backup = u64::from(u16_at(50));
    let fat_count = u64::from(boot[16]);
    let data_sector = reserved + fat_count * fat;
    if u16_at(11) != 512 || !cluster_sectors.is_power_of_two() || cluster_sectors > 128
        || reserved == 0 || fat == 0 || !(1..=2).contains(&fat_count)
        || data_sector >= sectors || sectors > length / 512 {
        return Err(io::Error::other("Invalid FAT32 geometry"));
    }
    let clusters = (sectors - data_sector) / cluster_sectors;
    let mut cluster = u64::from(u32_at(44));
    let active_fat = if u16_at(40) & 0x80 != 0 { u64::from(u16_at(40) & 0xf) } else { 0 };
    if active_fat >= fat_count { return Err(io::Error::other("Invalid active FAT")); }
    let fat_base = base + (reserved + active_fat * fat) * 512;
    let mut visited = std::collections::BTreeSet::new();
    let mut entry = [0u8; 32];
    let mut free = None;
    let mut label = None;
    'root: while (2..clusters+2).contains(&cluster) && visited.insert(cluster) {
        let start = base + (data_sector + (cluster - 2) * cluster_sectors) * 512;
        for offset in (start..start + cluster_sectors * 512).step_by(32) {
            image.read_exact_at(&mut entry, offset)?;
            if entry[0] == 0 || entry[0] == 0xe5 {
                free.get_or_insert(offset);
                if entry[0] == 0 { break 'root; }
            } else if entry[11] == 8 {
                label = Some(offset);
                break 'root;
            }
        }
        let mut next = [0u8; 4];
        if cluster * 4 + 4 > fat * 512 { return Err(io::Error::other("Invalid FAT root chain")); }
        image.read_exact_at(&mut next, fat_base + cluster * 4)?;
        cluster = u64::from(u32::from_le_bytes(next) & 0x0fff_ffff);
        if cluster >= 0x0fff_fff8 { break; }
    }
    let mut changed = false;
    if let Some(offset) = label {
        if &entry[..11] != SHARE_LABEL { image.write_all_at(SHARE_LABEL, offset)?; changed = true; }
    } else if let Some(offset) = free {
        entry.fill(0);
        entry[..11].copy_from_slice(SHARE_LABEL);
        entry[11] = 8;
        entry[24..26].copy_from_slice(&0x21u16.to_le_bytes());
        image.write_all_at(&entry, offset)?;
        changed = true;
    }
    if backup > 0 && backup < reserved {
        let mut sector = [0u8; 512];
        image.read_exact_at(&mut sector, base + backup * 512)?;
        if sector[510..] == [0x55, 0xaa] && sector[82..90] == *b"FAT32   " && &sector[71..82] != SHARE_LABEL {
            image.write_all_at(SHARE_LABEL, base + backup * 512 + 71)?;
            changed = true;
        }
    }
    if &boot[71..82] != SHARE_LABEL { image.write_all_at(SHARE_LABEL, base + 71)?; changed = true; }
    if changed { image.sync_all()?; }
    Ok(())
}

// Apply browser mount restrictions before publishing the mount to every live
// application namespace. Games on the original VIRTUA mount remain executable.
fn publish_downloads() -> io::Result<()> {
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::FromRawFd;
        const OPEN_TREE: c_long = 428;
        const MOVE_MOUNT: c_long = 429;
        const MOUNT_SETATTR: c_long = 442;
        const AT_FDCWD: c_int = -100;
        let target = CString::new(BROWSER_DOWNLOADS).unwrap();
        let fd = unsafe { syscall(OPEN_TREE, AT_FDCWD, b"/share/downloads\0".as_ptr(), 0x80001u32) }; // CLOEXEC | CLONE
        if fd < 0 { return Err(io::Error::last_os_error()); }
        let tree = unsafe { fs::File::from_raw_fd(fd as c_int) };
        let attrs = [2u64 | 4 | 8, 0, 0, 0]; // NOSUID | NODEV | NOEXEC, clear, propagation, userns
        if unsafe { syscall(MOUNT_SETATTR, tree.as_raw_fd(), b"\0".as_ptr(), 0x1000u32,
                            attrs.as_ptr(), std::mem::size_of_val(&attrs)) } < 0 ||
           unsafe { syscall(MOVE_MOUNT, tree.as_raw_fd(), b"\0".as_ptr(), AT_FDCWD,
                            target.as_ptr(), 4u32) } < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }
    #[cfg(not(target_os = "linux"))]
    Err(io::Error::other("Linux mount namespace required"))
}

fn mount_local_share() -> io::Result<fs::File> {
    let image = fs::OpenOptions::new().read(true).write(true).open(share_path())?;
    let (path, device) = attach_loop(&image, share_partition(&image)?)?;
    if let Err(error) = mount_with_options(&path, "/share", "vfat", MEDIA_MOUNT_FLAGS,
        Some("gid=65534,dmask=0002,fmask=0002,utf8=1")) {
        unsafe { ioctl(device.as_raw_fd(), 0x4c01u32 as c_ulong); }
        return Err(error);
    }
    // The local mount has exclusive ownership of the backing image.
    // Preserve existing files and only create missing public directories.
    for dir in ["/share/games", "/share/media", "/share/books", "/share/downloads", "/share/android", "/share/windows", "/share/virtua"] {
        if let Err(error) = fs::create_dir_all(dir) {
            eprintln!("Diamond: share directory {dir}: {error}");
        }
    }
    if let Err(error) = publish_downloads() {
        eprintln!("Diamond: publish browser downloads: {error}");
    }
    let _ = fs::write("/storage-local", "1");
    Ok(device)
}

// The SD remains mounted while the USB controller changes ownership.
fn detach_share(local: &mut Option<fs::File>) -> io::Result<()> {
    if let Some(device) = local.as_ref() {
        if unsafe { umount(b"/opt/diamond/volumes/downloads\0".as_ptr().cast()) } != 0 {
            let error = io::Error::last_os_error();
            if !matches!(error.raw_os_error(), Some(2 | 22)) { return Err(error); }
        }
        if unsafe { umount(b"/share\0".as_ptr().cast()) } != 0 {
            let error = io::Error::last_os_error();
            if error.raw_os_error() != Some(22) { return Err(error); }
        }
        let _ = fs::remove_file("/storage-local");
        if unsafe { ioctl(device.as_raw_fd(), 0x4c01u32 as c_ulong) } < 0 {
            let error = io::Error::last_os_error();
            if error.raw_os_error() != Some(6) { return Err(error); }
        }
        *local = None;
    }
    Ok(())
}

fn active_gadget() -> Option<&'static str> {
    ["g_mass_storage","g_acm_ms"].into_iter().find(|name| Path::new("/sys/module").join(name).is_dir())
}

fn empty_pc_reader() -> bool {
    active_gadget().is_some() &&
        gadget_lun().and_then(fs::read_to_string).is_ok_and(|lun| lun.trim().is_empty())
}

const VAULT: &str = "/opt/diamond/runtime/usr/bin/diamond-vault";

fn vault_bound() -> bool {
    Path::new("/sys/kernel/config/usb_gadget/diamond-vault/UDC").is_file()
}

fn release_vault() -> io::Result<()> {
    if vault_bound() && !Command::new(VAULT).arg("--unbind").status()?.success() {
        return Err(io::Error::other("cannot release Vault HID"));
    }
    Ok(())
}

fn stop_gadget() -> io::Result<()> {
    release_vault()?;
    if let Some(name) = active_gadget() {
        let name = CString::new(name).unwrap();
        if unsafe { syscall(129 as c_long, name.as_ptr(), 0x800 as c_int) } != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    let _ = fs::remove_file("/storage-exported");
    let _ = fs::remove_file("/storage-ejected");
    Ok(())
}

const MUSB_ROLE: &str = "/sys/module/mediatek/parameters/diamond_peripheral";
const USB_PHY_PARAMS: &str = "/sys/module/j36_mt6592_usb_phy/parameters";
const USB_HOST_ID: &str = diamond_j36::usb::HOST_ID;
const USB_EXTERNAL_VBUS: &str = "/sys/bus/platform/devices/11210800.usb-phy/external_vbus";
static USB_ROLE_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[derive(Clone, Copy, PartialEq, Eq)]
enum UsbRole { Peripheral, Host }

fn usb_host_requested() -> io::Result<bool> {
    if boot_option("diamond.usb=novbus") { return Ok(true); }
    if !Path::new(USB_PHY_PARAMS).is_dir() {
        load_modules_for_role("/usb-phy-modules", false, false)?;
    }
    let id = fs::read_to_string(USB_HOST_ID)
        .map_err(|error| io::Error::other(format!("Cannot read OTG ID: {error}")))?;
    match id.trim() {
        "0" => Ok(false),
        "1" => Ok(true),
        _ => Err(io::Error::other("Invalid OTG ID state")),
    }
}

// external_vbus is sampled with the local boost off by the PHY. A grounded
// host ID belongs to a downstream accessory, even if its hub supplies power.
fn otg_voltage() -> Option<bool> {
    let mut sample = None;
    for path in [USB_EXTERNAL_VBUS, "/sys/class/power_supply/usb/otg_vbus_present"] {
        match fs::read_to_string(path).ok().as_deref().map(str::trim) {
            Some("1") => return Some(true),
            Some("0") => sample = Some(false),
            _ => {},
        }
    }
    sample
}

// OTG power can hold an existing session across a reset. CHRDET may also
// see the dedicated DC inlet, so only use it after seeing it on a data link.
fn upstream_power(host_id: Option<bool>, sourcing: Option<bool>, port: Option<bool>,
                  link: bool, correlated_charger: Option<bool>) -> Option<bool> {
    match (host_id, sourcing) {
        (Some(true), _) | (_, Some(true)) => Some(false),
        (Some(false), Some(false)) if port == Some(true) || link => Some(true),
        (Some(false), Some(false)) => correlated_charger.or(port),
        _ => None,
    }
}

fn usb_bit(path: &str) -> Option<bool> {
    match fs::read_to_string(path).ok()?.trim() {
        "0" => Some(false), "1" => Some(true), _ => None,
    }
}

struct GadgetRebind {
    deadline: std::time::Instant,
    saw_link_down: bool,
}

impl GadgetRebind {
    fn waiting(&mut self, now: std::time::Instant, link: bool) -> bool {
        self.saw_link_down |= !link;
        now < self.deadline && !(self.saw_link_down && link)
    }
}

struct PoweredCable {
    power_only: bool,
    charge_fallback: bool,
    port_power_seen: bool,
    link_seen: bool,
    stale_link: bool,
    peer_missing_since: Option<std::time::Instant>,
    supply_went_low: bool,
    host_frames: Option<u32>,
    last_traffic: Option<std::time::Instant>,
    disconnects: Option<u32>,
    attached: bool,
    candidate: Option<(bool,std::time::Instant)>,
    next: std::time::Instant,
    rebind: Option<GadgetRebind>,
    deferred_choice: Option<String>,
    boot_cable: bool,
    boot_probe_until: std::time::Instant,
    awaiting_preferences: Option<std::time::Instant>,
    save_mode: Option<Option<StorageSession>>,
}
impl PoweredCable {
    // Switching between a reader and a different USB function can briefly
    // remove the only reliable attach signal on some boards.
    fn changing_descriptors(&mut self) {
        if self.attached {
            // The original discovery link still counts if the only unplug
            // interrupt arrives while the new descriptors are settling.
            self.peer_missing_since = None;
            self.supply_went_low = false;
            self.candidate = None;
            self.rebind = Some(GadgetRebind {
                deadline: std::time::Instant::now() + Duration::from_secs(3),
                saw_link_down: false,
            });
        }
    }
    fn new() -> Self {
        let attached = Path::new(layout::USB_ATTACHMENT).is_file();
        let input = CableInput::read(attached);
        Self { disconnects:None, power_only:input.power_only(false), charge_fallback:false, port_power_seen:false, link_seen:false,
            stale_link:false, peer_missing_since:None, supply_went_low:false, host_frames:None, last_traffic:None, attached,
            candidate:None, next:std::time::Instant::now(), rebind:None, deferred_choice:None,
            boot_cable: !attached, boot_probe_until: std::time::Instant::now() + Duration::from_secs(4),
            awaiting_preferences:None, save_mode:None }
    }
    fn remember(&mut self, mode: Option<StorageSession>) {
        self.save_mode = Some(mode);
        self.flush_mode();
    }
    fn flush_mode(&mut self) {
        let Some(mode) = self.save_mode else { return };
        if !layout::preferences_ready() { return; }
        let path = Path::new(layout::settings()).with_file_name("usb-connected-mode");
        self.save_mode = None;
        if let Err(error) = StorageSession::save_mode(&path, mode) {
            eprintln!("Diamond: USB attachment preference: {error}");
        }
    }
    fn observe(&mut self, now:std::time::Instant, sample:Option<bool>) -> Option<bool> {
        let Some(sample)=sample else { self.candidate=None; return None; };
        if sample==self.attached { self.candidate=None; return None; }
        if let Some((previous,since))=self.candidate {
            if previous==sample && now.duration_since(since)>=Duration::from_millis(250) {
                self.attached=sample;
                self.candidate=None;
                return Some(sample);
            }
        }
        self.candidate.get_or_insert((sample,now));
        None
    }
    fn transition(&mut self, now: std::time::Instant, input: CableInput) -> Option<bool> {
        let CableInput { host_id, sourcing, port, charger, link, frames, disconnects } = input;
        let receiving = input.receiving();
        let new_frames = self.host_frames.zip(frames).is_some_and(|(old, new)| old != new && new != 0);
        if frames.is_some() { self.host_frames = frames; }
        if receiving && new_frames { self.last_traffic = Some(now); }
        if link == Some(false) || new_frames { self.stale_link = false; }
        let connected = link == Some(true) && !self.stale_link;
        self.power_only = input.power_only(self.stale_link);
        if receiving && (connected || (self.attached && port == Some(true))) {
            self.charge_fallback |= charger == Some(true);
            self.port_power_seen |= port == Some(true);
        }
        let disconnect_irq = self.attached && self.disconnects.zip(disconnects)
            .is_some_and(|(old, new)| new != old && new.wrapping_sub(old) < (1 << 31));
        if disconnects.is_some() { self.disconnects = disconnects; }
        // CHRDET can belong to the separate DC inlet. Rely on it only if
        // this attachment has never had a usable OTG voltage reading.
        let correlated = if self.attached && !self.port_power_seen && self.charge_fallback {
            charger
        } else { None };
        // On some J36s the UDC keeps its last configured speed after the plug is
        // out. Real SOFs distinguish that state from a host still using the bus.
        let traffic = self.last_traffic.is_some_and(|at| now.duration_since(at) < Duration::from_millis(350));
        let lost_supply = receiving && self.attached && !traffic && port != Some(true) &&
            (correlated == Some(false) || (self.port_power_seen && port == Some(false)));
        let same_role = host_id != Some(true) && sourcing != Some(true);
        let reconfiguring = self.rebind.as_mut().is_some_and(|rebind| rebind.waiting(now, connected));
        if reconfiguring && !lost_supply && same_role {
            self.candidate = None;
            return None;
        }
        self.rebind = None;
        self.link_seen |= receiving && connected;
        // An IRQ or "not attached" is a data-link observation, not proof of
        // unplugging. In particular Windows may reset a powered port while it
        // installs drivers or resumes from selective suspend. Never relinquish
        // the mode or public LUN while the actual OTG port still has VBUS.
        // Boards with a stuck-low VBUS monitor can use sustained peer loss,
        // even if an unrelated DC supply keeps the PMIC charger input high.
        if self.attached && receiving && port != Some(true) && !traffic && !connected
            && (disconnect_irq || (self.link_seen && link == Some(false))) {
            self.peer_missing_since.get_or_insert(now);
        } else {
            self.peer_missing_since = None;
        }
        let lost_peer = self.peer_missing_since.is_some_and(|since|
            now.duration_since(since) >= Duration::from_secs(2));
        // An always-low monitor cannot prove a falling edge. Otherwise a
        // transient UDC read failure would bypass the peer-loss timer and
        // retire the PC reader, debug service and user's choice after 250 ms.
        let observed_port = port.filter(|&high| high || self.port_power_seen);
        let sample = if lost_supply || lost_peer || (!self.attached && !connected) { Some(false) } else {
            upstream_power(host_id, sourcing, observed_port, connected || traffic, correlated)
        };
        // A quick unplug can end before the debounce interval. Require
        // loss of both supply and link, so one bad voltage sample on a
        // configured PC or a powered bus reset cannot retire a live reader.
        let power_returned = self.supply_went_low && receiving &&
            (port == Some(true) || (!self.port_power_seen && charger == Some(true)));
        self.supply_went_low = !reconfiguring && lost_supply && port == Some(false) && charger == Some(false)
            && (link == Some(false) || (link.is_none() && self.port_power_seen));
        let edge = if power_returned {
            self.attached = false;
            self.candidate = None;
            false
        } else {
            self.observe(now, sample)?
        };
        if !edge {
            self.deferred_choice = None;
            self.stale_link = link == Some(true);
            self.last_traffic = None;
            self.link_seen = false;
            self.peer_missing_since = None;
            self.supply_went_low = false;
            self.charge_fallback = false;
            self.port_power_seen = false;
        }
        Some(edge)
    }
    fn poll(&mut self, selected: StorageSession, debug: bool) -> Option<StorageSession> {
        let now=std::time::Instant::now();
        if now<self.next {return None;}
        self.next=now+Duration::from_millis(100);
        let previous = self.power_only;
        self.flush_mode();
        let input = CableInput::read(self.attached);
        if self.boot_cable && !self.attached && !input.possible_boot_cable(now < self.boot_probe_until) {
            self.boot_cable = false;
            self.remember(None);
        }
        let edge = self.transition(now, input);
        // Power-only discovery keeps the local library and the empty reader.
        // A manual Charge Only selection instead releases the reader.
        if previous != self.power_only && selected == StorageSession::Standard {
            let _ = selected.publish(self);
        }
        if edge == Some(false) {
            self.boot_cable = false;
            self.awaiting_preferences = None;
            let _=fs::remove_file(layout::USB_ATTACHMENT);
            let _=fs::remove_file(layout::USB_SEEN);
            self.remember(None);
            eprintln!("Diamond: upstream USB attachment ended; resuming USB detection");
            return Some(StorageSession::Standard);
        }
        if edge == Some(true) {
            self.awaiting_preferences = Some(now + Duration::from_secs(3));
        }
        if let Some(until) = self.awaiting_preferences {
            // Do not publish an unanswered prompt while userdata is mounting.
            // Only a configured data link can reach here, never DC power alone.
            if self.boot_cable && !layout::preferences_ready() && now < until { return None; }
            let restored = if self.boot_cable && layout::preferences_ready() {
                let path = Path::new(layout::settings()).with_file_name("usb-connected-mode");
                StorageSession::saved_mode(&path, debug, Path::new("/usb/system/bin/gamepad-usb").is_file())
            } else { None };
            // This is an attachment ID in tmpfs. Reading random/uuid here can
            // block the runtime supervisor until the boot RNG is initialized.
            let Ok(uptime) = fs::read_to_string("/proc/uptime") else { self.attached=false; return None; };
            let token = diamond_j36::usb::attachment_id(self.boot_cable, std::process::id(),
                uptime.split_whitespace().next()?);
            let tmp="/run/diamond-otg-attachment.new";
            // Publish the acknowledgement first. The dashboard may already
            // be drawing while the new storage worker switches functions.
            if restored.is_some() { fs::write(layout::USB_SEEN, &token).ok()?; }
            if fs::write(tmp,token).and_then(|_|fs::rename(tmp,layout::USB_ATTACHMENT)).is_err() {
                self.attached=false;
                return None;
            }
            self.awaiting_preferences = None;
            self.boot_cable = false;
            return restored;
        }
        None
    }
}

#[derive(Clone, Copy)]
struct CableInput {
    host_id: Option<bool>,
    sourcing: Option<bool>,
    port: Option<bool>,
    charger: Option<bool>,
    link: Option<bool>,
    frames: Option<u32>,
    disconnects: Option<u32>,
}

impl CableInput {
    fn possible_boot_cable(self, probing: bool) -> bool {
        // The PHY may still be probing and some boards always read low
        // on OTG VBUS. Wait for enumeration in that case, but rule out
        // host accessories, a confirmed empty port, or a later insertion.
        self.host_id != Some(true) && self.sourcing != Some(true) &&
            (self.link == Some(true) || self.port == Some(true) ||
             (probing && self.charger != Some(false)))
    }
    fn receiving(self) -> bool {
        self.host_id == Some(false) && self.sourcing == Some(false)
    }
    fn power_only(self, stale_link: bool) -> bool {
        self.receiving() && self.port == Some(true) && (self.link != Some(true) || stale_link)
    }
    fn read(attached: bool) -> Self {
        let counter = |name: &str| fs::read_to_string(Path::new("/sys/module/musb_hdrc/parameters").join(name))
            .ok().and_then(|v| v.trim().parse().ok());
        let sourcing = usb_bit("/sys/class/power_supply/usb/vbus_sourcing");
        Self { host_id: usb_bit(USB_HOST_ID), sourcing, port: otg_voltage(),
            charger: if sourcing == Some(false) { usb_bit("/sys/class/power_supply/usb/charger_present") } else { None },
            link: gadget_link(attached), frames: counter("j36_host_frames"), disconnects: counter("j36_disconnects") }
    }
}

#[cfg(test)]
#[test]
fn usb_attachment_needs_stable_known_samples_on_both_edges() {
    assert!(!usb_data_link("high-speed", "not attached"));
    assert!(usb_data_link("high-speed", "configured"));
    assert!(!usb_data_link("unknown", "suspended"));
    assert!(!usb_data_link("unknown", "configured"));
    assert!(usb_data_link("high-speed", "suspended"));
    assert_eq!(upstream_power(Some(true), Some(true), Some(true), true, Some(true)), Some(false));
    assert_eq!(upstream_power(Some(false), Some(false), Some(false), false, None), Some(false));
    assert_eq!(upstream_power(Some(false), Some(false), Some(false), false, Some(true)), Some(true));
    assert_eq!(upstream_power(Some(false), Some(false), Some(false), false, Some(false)), Some(false));
    assert_eq!(upstream_power(Some(false), Some(false), Some(true), false, None), Some(true));
    assert_eq!(upstream_power(Some(false), None, Some(true), true, None), None);
    let t=std::time::Instant::now();
    let mut rebind=GadgetRebind {deadline:t+Duration::from_secs(3),saw_link_down:false};
    assert!(rebind.waiting(t,true));
    assert!(rebind.waiting(t+Duration::from_millis(100),false));
    assert!(!rebind.waiting(t+Duration::from_millis(200),true));
    let mut cable=PoweredCable { attached:false, ..PoweredCable::new() };
    for (ms,sample,event) in [(0,Some(true),None),(400,None,None),(800,Some(true),None),
        (1400,Some(true),Some(true)),(2600,Some(true),None),(2800,Some(false),None),
        (3000,Some(true),None),(3300,Some(false),None),(3900,Some(false),Some(false)),
        (4100,Some(true),None),(4400,Some(true),Some(true))] {
        assert_eq!(cable.observe(t+Duration::from_millis(ms),sample),event);
    }
}

#[cfg(test)]
mod cable_reconnect_tests {
    use super::*;
    use std::time::Instant;

    fn pc() -> CableInput {
        CableInput { host_id:Some(false), sourcing:Some(false), port:Some(false), charger:Some(true),
            link:Some(true), frames:Some(10), disconnects:Some(0) }
    }

    #[test]
    fn mode_only_survives_a_continuous_attachment() {
        use StorageSession::*;
        let dir = std::env::temp_dir().join(format!("diamond-mode-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path = dir.join("usb-connected-mode");
        for mode in [Standard, Charge, Pc, Debug, Hid, Gip] {
            StorageSession::save_mode(&path, Some(mode)).unwrap();
            let saved = |debug, pad| StorageSession::saved_mode(&path, debug, pad);
            if mode.is_pc() {
                assert_eq!(saved(true, true), Some(Debug));
                assert_eq!(saved(false, true), Some(Pc));
            } else {
                assert_eq!(saved(false, true), Some(mode));
            }
            if matches!(mode, Hid | Gip) { assert_eq!(saved(false, false), None); }
            StorageSession::save_mode(&path, None).unwrap();
            assert_eq!(saved(true, true), None);
        }
        fs::remove_dir(dir).unwrap();
        assert!(pc().possible_boot_cable(false));
        let probing = CableInput { link:Some(false), ..pc() };
        assert!(probing.possible_boot_cable(true));
        assert!(!probing.possible_boot_cable(false));
        assert!(!CableInput { charger:Some(false), ..probing }.possible_boot_cable(true));
        assert!(!CableInput { host_id:Some(true), ..pc() }.possible_boot_cable(true));
    }

    #[test]
    fn quick_pc_replug_clears_the_choice_on_the_first_reconnection() {
        let start = Instant::now();
        for port in [true, false] {
            let input = CableInput { port: Some(port), ..pc() };
            let mut cable = attached(start, input);
            let absent = CableInput { port:Some(false), charger:Some(false), link:Some(false), ..input };
            assert_eq!(cable.transition(start + Duration::from_millis(800), absent), None);
            assert_eq!(cable.transition(start + Duration::from_millis(900), input), Some(false));
            let fresh = CableInput { frames: Some(11), ..input };
            assert_eq!(cable.transition(start + Duration::from_millis(1000), fresh), None);
            assert_eq!(cable.transition(start + Duration::from_millis(1300), fresh), Some(true));
        }
    }

    fn attached(start: Instant, input: CableInput) -> PoweredCable {
        let mut cable = PoweredCable { attached:false, ..PoweredCable::new() };
        assert_eq!(cable.transition(start, input), None);
        assert_eq!(cable.transition(start + Duration::from_millis(300), input), Some(true));
        cable
    }

    #[test]
    fn pc_choice_waits_for_the_same_host_through_a_reset() {
        let session = StorageSession::Standard;
        let mut pending = None;
        let mut input = pc();
        input.link = Some(false);
        assert_eq!(session.decode_request("mac pc", "mac", input, &mut pending), None);
        input.link = None;
        let retry = pending.take().unwrap();
        assert_eq!(session.decode_request(&retry, "mac", input, &mut pending), None);
        // Changing the debug preference doesn't cancel an accepted menu choice.
        assert_eq!(session.decode_request("debug-on", "mac", input, &mut pending), Some(("debug-on",false)));
        let retry = pending.take().unwrap();
        assert_eq!(session.decode_request(&retry, "mac", pc(), &mut pending), Some(("pc",true)));
        assert!(pending.is_none());
        assert_eq!(session.decode_request(&retry, "other", pc(), &mut pending), None);
        assert_eq!(session.decode_request(&retry, "", pc(), &mut pending), None);
        assert_eq!(session.decode_request(&retry, "mac", CableInput { sourcing:Some(true), ..pc() }, &mut pending), None);
        assert!(pending.is_none());
    }

    #[test]
    fn unplug_during_rebind_retires_the_old_choice_without_another_irq() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let mut cable = attached(start, pc());
        cable.changing_descriptors();
        cable.deferred_choice = Some("old pc".into());
        let input = CableInput { link:Some(false), disconnects:Some(1), ..pc() };
        for ms in [500, 1500, 4000, 6000] {
            assert_eq!(cable.transition(at(ms), input), None);
        }
        assert_eq!(cable.transition(at(6300), input), Some(false));
        assert!(cable.deferred_choice.is_none());
        assert_eq!(cable.transition(at(7000), pc()), None);
        assert_eq!(cable.transition(at(7300), pc()), Some(true));
    }

    #[test]
    fn wall_power_stays_quiet_until_a_host_configures_the_reader() {
        let start = Instant::now();
        let mut cable = PoweredCable { attached:false, ..PoweredCable::new() };
        let mut input = CableInput { port:Some(true), link:None, ..pc() };
        for ms in [0, 500, 5000] {
            assert_eq!(cable.transition(start + Duration::from_millis(ms), input), None);
            assert_eq!(StorageSession::Standard.mode_name(&cable), "charge");
        }
        input.link = Some(true);
        assert_eq!(cable.transition(start + Duration::from_millis(5100), input), None);
        assert_eq!(cable.transition(start + Duration::from_millis(5400), input), Some(true));
        assert_eq!(StorageSession::Standard.mode_name(&cable), "standard");
        input.sourcing = Some(true);
        assert_eq!(cable.transition(start + Duration::from_millis(6000), input), None);
        assert_eq!(cable.transition(start + Duration::from_millis(6300), input), Some(false));
        input.link = Some(false);
        for ms in [6600, 7000] {
            assert_eq!(cable.transition(start + Duration::from_millis(ms), input), None);
            assert_eq!(StorageSession::Standard.mode_name(&cable), "standard");
        }
    }

    #[test]
    fn powered_windows_reset_does_not_retire_attachment_during_or_after_rebind() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let mut input = CableInput { port:Some(true), ..pc() };
        let mut cable = attached(start, input);
        cable.changing_descriptors();
        input.link = Some(false);
        input.disconnects = Some(1);
        for ms in [500, 800, 1600, 3000, 3300, 4500] {
            assert_eq!(cable.transition(at(ms), input), None);
        }
        input.link = Some(true);
        input.frames = Some(11);
        assert_eq!(cable.transition(at(4600), input), None);
        input.link = Some(false);
        input.disconnects = Some(2);
        for ms in [5000, 5500, 7500] {
            assert_eq!(cable.transition(at(ms), input), None);
        }
        input.link = Some(true);
        assert_eq!(cable.transition(at(7600), input), None);

        // A real unplug still returns to Standard, and replug prompts again.
        input.link = Some(false);
        input.port = Some(false);
        input.charger = Some(false);
        input.disconnects = Some(3);
        assert_eq!(cable.transition(at(8000), input), None);
        assert_eq!(cable.transition(at(8300), input), Some(false));
        input.port = Some(true);
        assert_eq!(cable.transition(at(8700), input), None);
        input.link = Some(true);
        assert_eq!(cable.transition(at(8750), input), None);
        assert_eq!(cable.transition(at(9000), input), Some(true));
    }

    #[test]
    fn a_short_host_reset_with_only_correlated_charger_power_keeps_the_selection() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let mut input = pc();
        let mut cable = attached(start, input);
        input.link = Some(false);
        input.disconnects = Some(1);
        for ms in [500, 800, 2000] {
            assert_eq!(cable.transition(at(ms), input), None);
        }
        input.link = Some(true);
        input.frames = Some(11);
        assert_eq!(cable.transition(at(2100), input), None);
        assert!(cable.attached);
    }

    #[test]
    fn pc_idle_and_reset_with_stuck_low_power_inputs_keep_the_selection() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        for charger in [Some(false), None] {
            let mut input = CableInput { charger, ..pc() };
            let mut cable = attached(start, input);
            // No SOFs during host sleep, then an unreadable UDC and a
            // temporarily unconfigured reader during enumeration.
            for ms in [500, 5_000, 120_000] {
                assert_eq!(cable.transition(at(ms), input), None);
            }
            input.link = None;
            for ms in [120_100, 120_500, 123_000] {
                assert_eq!(cable.transition(at(ms), input), None);
            }
            input.link = Some(false);
            input.disconnects = Some(1);
            for ms in [123_100, 123_500, 124_800] {
                assert_eq!(cable.transition(at(ms), input), None);
            }
            input.link = Some(true);
            input.frames = Some(11);
            assert_eq!(cable.transition(at(124_900), input), None);
            assert!(cable.attached);

            // A sustained loss on a bound reader still retires the token.
            input.link = Some(false);
            input.disconnects = Some(2);
            assert_eq!(cable.transition(at(126_000), input), None);
            assert_eq!(cable.transition(at(128_000), input), None);
            assert_eq!(cable.transition(at(128_300), input), Some(false));
        }
    }

    #[test]
    fn one_low_sample_cannot_disconnect_a_configured_pc_when_power_returns() {
        let start = Instant::now();
        let mut input = CableInput { port: Some(true), ..pc() };
        let mut cable = attached(start, input);
        input.port = Some(false);
        input.charger = Some(false);
        assert_eq!(cable.transition(start + Duration::from_secs(10), input), None);
        input.port = Some(true);
        input.charger = Some(true);
        input.frames = Some(11);
        assert_eq!(cable.transition(start + Duration::from_millis(10_100), input), None);
        assert!(cable.attached);
    }

    #[test]
    fn charge_only_does_not_need_a_data_link_to_stay_selected() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let mut input = CableInput { port:Some(true), ..pc() };
        let mut cable = attached(start, input);
        cable.changing_descriptors();
        input.link = None;
        input.disconnects = Some(1);
        for ms in [500, 900, 1500, 4000, 8000] {
            assert_eq!(cable.transition(at(ms), input), None);
        }
        assert!(cable.attached);
    }

    #[test]
    fn stale_configured_mac_disconnects_and_requires_fresh_host_evidence() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let mut cable = attached(start, pc());
        let mut input = pc();
        input.charger = Some(false);
        // A live bus takes precedence over an unrelated DC-in change.
        for frame in 11..20 {
            input.frames = Some(frame);
            assert_eq!(cable.transition(at(u64::from(frame)*100), input), None);
        }
        // This controller kept both its speed and configuration after unplug.
        assert_eq!(cable.transition(at(2500), input), None);
        assert_eq!(cable.transition(at(2800), input), Some(false));
        for ms in [3100, 3500, 3900] { assert_eq!(cable.transition(at(ms), input), None); }
        input.charger = Some(true);
        assert_eq!(cable.transition(at(4200), input), None); // DC alone
        input.frames = Some(20);
        assert_eq!(cable.transition(at(4500), input), None);
        assert_eq!(cable.transition(at(4800), input), Some(true));
        assert_eq!(cable.transition(at(6500), input), None);
    }

    #[test]
    fn fast_charge_only_replug_rearms_once_without_a_disconnect_irq() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let mut input = CableInput { port:Some(true), ..pc() };
        let mut cable = attached(start, input);
        input.link = None; // explicit Charge Only unbound the discovery reader
        input.port = Some(false);
        input.charger = Some(false);
        assert_eq!(cable.transition(at(500), input), None);
        input.port = Some(true);
        input.charger = Some(true);
        assert_eq!(cable.transition(at(600), input), Some(false));
        assert_eq!(cable.transition(at(700), input), None);
        input.link = Some(true);
        assert_eq!(cable.transition(at(750), input), None);
        assert_eq!(cable.transition(at(1000), input), Some(true));
        assert_eq!(cable.transition(at(2000), input), None);
    }

    #[test]
    fn bound_peer_loss_retires_selection_even_with_dc_still_plugged() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let mut cable = attached(start, pc());
        let mut input = pc();
        cable.changing_descriptors();
        input.link = None;
        assert_eq!(cable.transition(at(500), input), None);
        input.link = Some(true);
        assert_eq!(cable.transition(at(850), input), None);
        assert_eq!(cable.transition(at(4800), input), None); // suspended, still bound
        input.link = Some(false);
        assert_eq!(cable.transition(at(5000), input), None);
        assert_eq!(cable.transition(at(5300), input), None);
        assert_eq!(cable.transition(at(7000), input), None);
        assert_eq!(cable.transition(at(7300), input), Some(false));
        input.host_id = Some(true);
        input.sourcing = Some(true);
        input.port = Some(true);
        for ms in [7600, 8000] { assert_eq!(cable.transition(at(ms), input), None); }
        input = pc();
        assert_eq!(cable.transition(at(8200), input), None);
        assert_eq!(cable.transition(at(8500), input), Some(true));
    }
}

fn unbind_usb() -> io::Result<()> {
    let driver = Path::new(MUSB_DRIVER);
    if driver.join(MUSB_DEVICE).exists() { fs::write(driver.join("unbind"), MUSB_DEVICE)?; }
    Ok(())
}

fn park_usb_controller() -> io::Result<bool> {
    let _guard = USB_ROLE_LOCK.lock().map_err(|_| io::Error::other("USB role lock unavailable"))?;
    check_storage_transition()?;
    if usb_device_attached() { return Ok(false); }
    unbind_usb()?;
    Ok(true)
}

fn switch_usb(role: UsbRole) -> io::Result<()> {
    let _guard = USB_ROLE_LOCK.lock().map_err(|_| io::Error::other("USB role lock unavailable"))?;
    check_storage_transition()?;
    let peripheral = role == UsbRole::Peripheral;
    let mode = if peripheral { "1" } else { "0" };
    let supply = if !peripheral && !boot_option("diamond.usb=novbus") { "1" } else { "0" };
    let driver = Path::new(MUSB_DRIVER);
    let phy = Path::new(USB_PHY_PARAMS);
    load_modules_for_role("/usb-phy-modules", false, peripheral)?;
    // Loading the module only registers its driver. A previously failed probe
    // can leave the PHY device unbound, preventing the controller from probing.
    ensure_bound(Path::new(PHY_DRIVER), PHY_DEVICE)?;
    let configured = driver.join(MUSB_DEVICE).exists()
        && fs::read_to_string(MUSB_ROLE).is_ok_and(|v| v.trim() == mode)
        && fs::read_to_string(phy.join("vbus")).is_ok_and(|v| v.trim() == supply)
        && fs::read_to_string(phy.join("peripheral")).is_ok_and(|v|
            if peripheral { matches!(v.trim(), "Y" | "1") } else { matches!(v.trim(), "N" | "0") });
    if !configured {
        // power_off cancels role polling before the new supply policy is set.
        unbind_usb()?;
        check_storage_transition()?;
        fs::write(phy.join("peripheral"), mode)?;
        fs::write(phy.join("vbus"), supply)?;
        if Path::new(MUSB_ROLE).exists() { fs::write(MUSB_ROLE, mode)?; }
    }
    load_modules_for_role("/usb-pc-modules", false, peripheral)?;
    if Path::new("/sys/bus/platform/devices/usb-transceiver").is_dir() {
        ensure_bound(Path::new("/sys/bus/platform/drivers/usb_phy_generic"), "usb-transceiver")?;
    }
    ensure_bound(driver, MUSB_DEVICE)?;
    if !peripheral {
        // A missing optional HID or filesystem module must not block the root hub.
        load_modules_for_role("/modules", true, false)?;
    }
    // The glue's probe registers a child platform device. Its UDC or root
    // hub can appear later, including after deferred probe. Keep it bound.
    let deadline = std::time::Instant::now() + Duration::from_secs(4);
    loop {
        check_storage_transition()?;
        let ready = if peripheral { validate_peripheral() }
            else if usb_host_ready() { Ok(()) }
            else { Err(io::Error::other("USB host controller unavailable")) };
        if ready.is_ok() { return ready; }
        if std::time::Instant::now() >= deadline {
            if (peripheral && otg_udc().is_err()) || (!peripheral && !usb_host_ready()) {
                let child = controller_child()?;
                match fs::symlink_metadata(child.join("driver")) {
                    Err(error) if error.kind() == io::ErrorKind::NotFound => {
                        check_storage_transition()?;
                        let name = child.file_name().expect("child directory entry");
                        // Binding this specific child also returns the probe errno.
                        // A bound parent otherwise makes every retry wait on the same missing UDC.
                        fs::write("/sys/bus/platform/drivers/musb-hdrc/bind", name.as_encoded_bytes())
                            .map_err(|e| io::Error::new(e.kind(), format!("Binding {}: {e}", name.to_string_lossy())))?;
                        return if peripheral { validate_peripheral() } else if usb_host_ready() { Ok(()) } else { ready };
                    }
                    Err(error) => return Err(error),
                    Ok(_) => {}
                }
            }
            return ready;
        }
        thread::sleep(Duration::from_millis(50));
    }
}

fn usb_host_ready() -> bool {
    fs::read_to_string(MUSB_ROLE).is_ok_and(|value| value.trim() == "0") &&
        fs::read_dir("/sys/bus/usb/devices").is_ok_and(|entries| entries.flatten().any(|entry| {
            entry.file_name().to_string_lossy().starts_with("usb") &&
                entry.path().canonicalize().is_ok_and(|path| is_otg_controller_path(&path))
        }))
}

fn usb_attachments() -> diamond_j36::usb::Attachments {
    diamond_j36::usb::attachments(Path::new("/sys/bus/usb/devices"))
}

fn usb_device_attached() -> bool { usb_attachments().device }

const MIRROR_STATUS: &str = "/run/j36/mirror.status";

fn mirror_label(status: &str) -> &'static str {
    match status.lines().next() {
        Some("mirroring") => "DISPLAYLINK ACTIVE",
        Some("no-screen") => "CONNECT MONITOR",
        Some("no-mode") => "NO DISPLAY MODE",
        Some("no-drm" | "no-adapter" | "failed") => "DISPLAYLINK UNAVAILABLE",
        _ => "DISPLAYLINK CONNECTED",
    }
}

fn uvc_control_interface(class: &str, subclass: &str) -> bool {
    class.trim().eq_ignore_ascii_case("0e") && subclass.trim() == "01"
}

fn usb_camera_attached() -> bool {
    fs::read_dir("/sys/bus/usb/devices").into_iter().flatten().flatten().any(|entry| {
        let interface = entry.path();
        let (Ok(class), Ok(subclass)) = (fs::read_to_string(interface.join("bInterfaceClass")),
            fs::read_to_string(interface.join("bInterfaceSubClass"))) else {return false;};
        uvc_control_interface(&class, &subclass) &&
            interface.canonicalize().is_ok_and(|path|is_otg_controller_path(&path))
    })
}

#[test]
fn usb_camera_requires_a_uvc_video_control_interface() {
    assert!(uvc_control_interface("0e\n", "01\n"));
    assert!(uvc_control_interface("0E", "01"));
    for (class,subclass) in [("0e","02"),("01","01"),("00","00"),("","01")] {
        assert!(!uvc_control_interface(class,subclass));
    }
}

fn usb_storage_ready() -> bool {
    usb_host_ready() && Path::new("/sys/bus/usb/drivers/usb-storage").exists()
        && Path::new("/sys/bus/scsi/drivers/sd").exists()
}

fn validate_peripheral() -> io::Result<()> {
    if fs::read_to_string(MUSB_ROLE)?.trim() != "1" {
        return Err(io::Error::other("USB device controller unavailable"));
    }
    otg_udc()?;
    if fs::read_to_string("/sys/class/power_supply/usb/vbus_sourcing")?.trim() != "0" {
        return Err(io::Error::other("USB VBUS is not confirmed off"));
    }
    Ok(())
}

// Linux can keep g_mass_storage registered after its first probe fails.
// Reprobe only a positively identified, unbound gadget. The bus serializes
// the probe against driver binding and leaves an existing driver in place.
fn unbound_otg_gadget() -> Option<std::path::PathBuf> {
    let udc = otg_udc().ok()?;
    if !fs::read_to_string(udc.join("function")).ok()?.trim().is_empty() { return None; }
    // The gadget.N device is on the gadget bus. The UDC class device need
    // not have a "gadget" child or symlink once a function driver is unbound.
    fs::read_dir("/sys/bus/gadget/devices").ok()?.flatten()
        .filter_map(|entry| entry.path().canonicalize().ok())
        .find(|path| is_otg_controller_path(path)
            && fs::symlink_metadata(path.join("driver")).is_err_and(|e| e.kind() == io::ErrorKind::NotFound))
}

fn usb_data_link(speed: &str, state: &str) -> bool {
    match state.trim() {
        "not attached" => false,
        "configured" | "default" | "addressed" | "suspended" => matches!(speed.trim(), "full-speed" | "high-speed"),
        _ => false,
    }
}

fn pc_has_data_link() -> bool {
    gadget_link(true) == Some(true)
}

fn gadget_link(attached: bool) -> Option<bool> {
    let udc = otg_udc().ok()?;
    let speed = fs::read_to_string(udc.join("current_speed")).ok()?;
    let state = fs::read_to_string(udc.join("state")).ok()?;
    if usb_data_link(&speed, &state) && (attached || state.trim() == "configured") { return Some(true); }
    if state.trim() == "not attached" &&
        fs::read_to_string(udc.join("function")).is_ok_and(|f| !f.trim().is_empty()) { return Some(false); }
    None
}

fn monitor_gadget_connection() {
    thread::spawn(|| {
        let mut last_status = String::new();
        let mut link_seen = false;
        let mut reported = "";
        loop {
            if check_storage_transition().is_err() {
                thread::sleep(Duration::from_millis(500));
                continue;
            }
            let mut status = "";
            if fs::read_to_string("/storage-mode").is_ok_and(|mode| mode.trim() == "pc") {
                let exported = Path::new("/storage-exported").exists();
                let udc = otg_udc().ok();
                let state = udc.as_ref().and_then(|udc| fs::read_to_string(udc.join("state")).ok()).unwrap_or_default();
                let speed = udc.as_ref().and_then(|udc| fs::read_to_string(udc.join("current_speed")).ok()).unwrap_or_default();
                let vbus = fs::read_to_string("/sys/class/power_supply/usb/otg_vbus_present").unwrap_or_default();
                let error = fs::read_to_string("/storage-error").unwrap_or_default();
                // A bus reset can temporarily remove the USB configuration.
                // The UDC clears speed when the old data link is retired.
                let has_link = usb_data_link(&speed, &state);
                link_seen |= has_link;
                if fs::read_to_string(USB_HOST_ID).is_ok_and(|v| v.trim() == "1")
                    && fs::read_to_string(USB_EXTERNAL_VBUS).is_ok_and(|v| v.trim() == "1") {
                    status = "CHECK USB ADAPTER";
                } else if !exported && !error.trim().is_empty() {
                    status = "VIRTUA EXPORT FAILED";
                } else if state.trim() == "configured" || (has_link && reported == "USB CONNECTED") {
                    status = "USB CONNECTED";
                } else if link_seen && (udc.is_none() || state.trim() == "not attached") {
                    // A reset can make the UDC temporarily disappear without
                    // ending the powered session. Only announce removal once
                    // the attachment owner has retired its token.
                    if !Path::new(layout::USB_ATTACHMENT).is_file() {
                        status = "USB DISCONNECTED";
                    } else if reported == "USB CONNECTED" {
                        status = "USB CONNECTED";
                    }
                }
                let log_status = format!("VIRTUA exported: {exported}\nOTG VBUS: {}\nUSB state: {}\nUSB speed: {}\n{}\n", vbus.trim(), state.trim(), speed.trim(), error.trim());
                if log_status != last_status {
                    let log = layout::path("/usb/config/pc-mode.log", "/usb/diamond.pc-mode.log");
                    if fs::write(log, &log_status).is_ok() { last_status = log_status; }
                }
            } else {
                link_seen = false;
                last_status.clear();
            }
            if status != reported && fs::write(diamond_j36::USB_PC_STATUS, status).is_ok() {
                reported = status;
            }
            thread::sleep(Duration::from_millis(500));
        }
    });
}

// Linux 6.12 registers each mass-storage LUN beneath the gadget device.
// The UDC class node and gadget.N are children of the same controller.
fn gadget_lun() -> io::Result<std::path::PathBuf> {
    for udc in fs::read_dir("/sys/class/udc")?.flatten() {
        let Ok(path) = udc.path().canonicalize() else { continue; };
        if !is_otg_controller_path(&path) { continue; }
        // Depending on the UDC registration path, the gadget is exposed
        // through a symlink or a sibling device under the controller.
        for base in [udc.path(), udc.path().join("device")] {
            let file = base.join("gadget/lun0/file");
            if file.is_file() { return Ok(file); }
        }
        for parent in path.ancestors().take_while(|p| is_otg_controller_path(p)) {
            let file = parent.join("lun0/file");
            if file.is_file() { return Ok(file); }
            for entry in fs::read_dir(parent).into_iter().flatten().flatten() {
                let name = entry.file_name();
                if name == "gadget" || name.to_string_lossy().starts_with("gadget.") {
                    let file = entry.path().join("lun0/file");
                    if file.is_file() { return Ok(file); }
                }
            }
        }
    }
    Err(io::Error::other("USB mass-storage LUN unavailable"))
}

fn wait_for_stage(marker: &str) -> io::Result<()> {
    while !Path::new(marker).exists() {
        check_storage_transition()?;
        thread::sleep(Duration::from_millis(50));
    }
    check_storage_transition()
}

fn gadget_marker() -> &'static str {
    layout::path("/usb/config/storage-export-pending", "/usb/diamond.storage-export-pending")
}

fn mark_gadget_active() -> io::Result<()> {
    let marker = gadget_marker();
    fs::write(marker, "USB export active\n")?;
    fs::File::open(marker)?.sync_all()?;
    fs::File::open(Path::new(marker).parent().unwrap())?.sync_all()
}

fn clear_gadget_marker() {
    if fs::remove_file(gadget_marker()).is_ok() {
        if let Ok(dir) = fs::File::open(Path::new(gadget_marker()).parent().unwrap()) {
            let _ = dir.sync_all();
        }
    }
}

// PC mode needs the public disk image, but does not need a loop device or
// a local VFAT mount. Check for leftover loop users before modifying/exporting.
fn ensure_share_unmounted() -> io::Result<()> {
    for entry in fs::read_dir("/sys/block")?.flatten() {
        if !entry.file_name().to_string_lossy().starts_with("loop") { continue; }
        let backing = entry.path().join("loop/backing_file");
        match fs::read_to_string(backing) {
            Ok(value) if value.trim() == share_path() => {
                return Err(io::Error::new(io::ErrorKind::WouldBlock, "VIRTUA loop device still in use"));
            }
            Ok(_) => {},
            Err(error) if error.kind() == io::ErrorKind::NotFound => {},
            Err(error) => return Err(error),
        }
    }
    Ok(())
}

fn prepare_storage_image(device_name: &str, retry: bool) -> io::Result<()> {
    ensure_share_unmounted()?;
    mount_fs("none", "/usb", "ext4", MEDIA_MOUNT_FLAGS | MS_REMOUNT)?;
    let existing = fs::File::open(share_path()).ok()
        .is_some_and(|file| matches!(share_partition(&file), Ok(Some(_))));
    if !existing {

        expand_dashboard(device_name, retry)?;
    }
    check_storage_transition()?;
    prepare_share()?;
    check_storage_transition()
}

// The gadget owns the backing file until composite unregistration completes.
// Never eject or rewrite a live LUN from sysfs while host I/O is outstanding.
fn stop_share() -> io::Result<()> {
    stop_gadget()?;
    if Path::new(share_path()).exists() { fs::File::open(share_path())?.sync_all()?; }
    clear_gadget_marker();
    Ok(())
}

fn check_storage_transition() -> io::Result<()> {
    check_power_transition()?;
    if Path::new("/storage-cancel").exists() {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "Storage mode changed"));
    }
    Ok(())
}

struct DebugBridge(std::process::Child, bool);
impl DebugBridge {
    fn selected(service: &mut Option<Self>, diagnostics_only: bool) {
        let result = if Path::new(layout::DEBUG_SELECTED).is_file() {
            if Path::new("/dev/ttyGS0").exists() {
                Self::maintain(service, diagnostics_only)
            } else {
                drop(service.take());
                Err(io::Error::other("USB debug serial port unavailable"))
            }
        } else {
            drop(service.take());
            Ok(())
        };
        if let Err(error) = result {
            let _ = fs::write("/run/diamond-debug-error", error.to_string());
        } else if Path::new("/run/diamond-debug-error").exists() {
            let _ = fs::remove_file("/run/diamond-debug-error");
        }
    }
    fn maintain(service: &mut Option<Self>, flash: bool) -> io::Result<()> {
        if let Some(bridge) = service {
            if bridge.1 == flash && bridge.0.try_wait()?.is_none() { return Ok(()); }
            *service = None;
        }
        let mut command = Command::new("/opt/diamond/bin/usb-debug");
        if flash { command.arg("--flash"); }
        let child = match command.spawn() {
            Err(e) if !flash && e.kind() == io::ErrorKind::NotFound => Command::new("/usb/system/bin/usb-debug").spawn()?,
            result => result?,
        };
        *service = Some(Self(child, flash));
        let _ = fs::write(layout::DEBUG_RUNNING, "1");
        Ok(())
    }
}
impl Drop for DebugBridge {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
        let _ = fs::remove_file(layout::DEBUG_RUNNING);
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum StorageSession { Standard, Charge, Pc, Debug, Hid, Gip }

impl StorageSession {
    fn save_mode(path: &Path, mode: Option<Self>) -> io::Result<()> {
        let Some(mode) = mode else {
            return match fs::remove_file(path) {
                Ok(()) => fs::File::open(path.parent().unwrap())?.sync_all(),
                Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
                Err(e) => Err(e),
            };
        };
        // Debug permission is an independent preference, never inferred
        // from a previous connection to a computer.
        let value = match mode {
            Self::Standard => "standard", Self::Charge => "charge", Self::Pc | Self::Debug => "pc",
            Self::Hid => "hid", Self::Gip => "gip",
        };
        diamond_j36::preferences::write(path, &[("mode".to_owned(), value.to_owned())].into())
    }

    fn saved_mode(path: &Path, debug: bool, gamepad: bool) -> Option<Self> {
        match diamond_j36::preferences::read(path).ok()?.get("mode")?.as_str() {
            "pc" => Some(Self::select(true, debug)),
            "charge" => Some(Self::Charge),
            "standard" => Some(Self::Standard),
            "hid" if gamepad => Some(Self::Hid),
            "gip" if gamepad => Some(Self::Gip),
            _ => None,
        }
    }

    fn is_pc(self) -> bool { matches!(self, Self::Pc | Self::Debug) }

    fn select(pc: bool, debug: bool) -> Self {
        if !pc { Self::Standard } else if debug { Self::Debug } else { Self::Pc }
    }

    fn publish(self, cable: &PoweredCable) -> io::Result<()> {
        if self == Self::Debug {
            fs::write(layout::DEBUG_SELECTED, "1")?;
        } else if Path::new(layout::DEBUG_SELECTED).exists() {
            fs::remove_file(layout::DEBUG_SELECTED)?;
        }
        fs::write("/storage-mode", self.mode_name(cable))
    }

    fn mode_name(self, cable: &PoweredCable) -> &'static str {
        match self {
            Self::Standard if cable.power_only => "charge",
            Self::Standard => "standard", Self::Charge => "charge", Self::Hid => "hid", Self::Gip => "gip", Self::Pc | Self::Debug => "pc"
        }
    }

    // The menu is offered only after initial configuration. Keep a choice
    // across a bus reset, scoped to that exact attachment. A suspended host
    // already owns an established link and can accept the choice immediately.
    fn decode_request<'a>(self, value: &'a str, attachment: &str, input: CableInput,
                          deferred: &mut Option<String>) -> Option<(&'a str, bool)> {
        let available = !attachment.is_empty() && (self != Self::Standard ||
            (input.receiving() && input.link == Some(true)));
        let Some((token, command)) = value.trim().split_once(' ') else {
            if !matches!(value.trim(), "debug-on" | "debug-off") { *deferred = None; }
            return Some((value.trim(), available));
        };
        if token != attachment.trim() { return None; }
        *deferred = None;
        if input.host_id == Some(true) || input.sourcing == Some(true) { return None; }
        if !available {
            *deferred = Some(value.to_owned());
            return None;
        }
        Some((command, true))
    }

    fn request(self, debug: &mut bool, cable: &mut PoweredCable) -> Option<Self> {
        let value = if fs::rename(layout::MODE_REQUEST, "/storage-mode-processing").is_ok() {
            let value = fs::read_to_string("/storage-mode-processing").unwrap_or_default();
            let _ = fs::remove_file("/storage-mode-processing");
            value
        } else {
            cable.deferred_choice.take()?
        };
        let attachment = if cable.attached {
            fs::read_to_string(layout::USB_ATTACHMENT).unwrap_or_default()
        } else { String::new() };
        let (command, host_available) = self.decode_request(&value, &attachment,
            CableInput::read(cable.attached), &mut cable.deferred_choice)?;
        let target=match command {
            "debug-on" | "debug-off" => {
                *debug=command=="debug-on";
                let _=fs::write(DEBUG_PREFERENCE_PENDING, if *debug {"pc"} else {"off"});
                if !host_available { Self::Standard }
                else if matches!(self,Self::Pc|Self::Debug) { Self::select(true,*debug) }
                else { self }
            }
            _ if !host_available => Self::Standard,
            "pc" => Self::select(true,*debug),
            "charge" => Self::Charge,
            "gip" if Path::new("/usb/system/bin/gamepad-usb").exists() => Self::Gip,
            "hid" if Path::new("/usb/system/bin/gamepad-usb").exists() => Self::Hid,
            "standard" => Self::Standard,
            _ => return None,
        };
        if host_available && !matches!(command, "debug-on" | "debug-off") {
            cable.remember(Some(target));
        }
        Some(target)
    }
}

const DEBUG_PREFERENCE_PENDING: &str = "/run/diamond-debug.pending";

fn save_debug_preference() -> io::Result<()> {
    if !layout::preferences_ready() || !Path::new(DEBUG_PREFERENCE_PENDING).exists() { return Ok(()); }
    let marker = Path::new(layout::debug_marker());
    let preference = fs::read_to_string(DEBUG_PREFERENCE_PENDING)?;
    if preference == "off" {
        if marker.try_exists()? { fs::remove_file(marker)?; }
    } else {
        let tmp = marker.with_extension("new");
        fs::write(&tmp, preference)?;
        fs::File::open(&tmp)?.sync_all()?;
        fs::rename(tmp, marker)?;
    }
    fs::File::open(marker.parent().unwrap())?.sync_all()?;
    fs::remove_file(DEBUG_PREFERENCE_PENDING)
}

fn reprobe_otg_gadget() -> io::Result<()> {
    if let Some(gadget) = unbound_otg_gadget() {
        if let Some(name) = gadget.file_name() {
            fs::write("/sys/bus/gadget/drivers_probe", name.as_encoded_bytes())?;
        }
    }
    Ok(())
}

fn board_usb_serial() -> Option<String> {
    for entry in fs::read_dir("/sys/class/block").ok()?.flatten() {
        let device = entry.path().join("device");
        if !fs::read_to_string(device.join("type")).is_ok_and(|kind| kind.trim() == "MMC") { continue; }
        if let Ok(cid) = fs::read_to_string(device.join("cid")) {
            let cid = cid.trim();
            if cid.len()==32 && cid.bytes().all(|b| b.is_ascii_hexdigit()) {
                // Manufacturer and product serial from the soldered eMMC CID.
                return Some(format!("VJ36{}{}", &cid[..2], &cid[20..28]).to_ascii_uppercase());
            }
        }
    }
    None
}

fn reader_options() -> String {
    // Existing Power Engine clients match this product name and the ACM/MS
    // VID/PID. The public filesystem has its own volume label, VIRTUA.
    let mut args = String::from("removable=1 luns=1 ro=0 stall=0 iProduct=Diamond-Debug");
    let serial = board_usb_serial();
    if let Some(id) = serial.as_ref() {
        let _ = fs::create_dir_all("/run/j36").and_then(|_| fs::write("/run/j36/usb-serial",id));
    }
    if let Some(id) = serial { args.push_str(" iSerialNumber="); args.push_str(&id); }
    args
}

fn arm_pc_reader() -> io::Result<()> {
    check_storage_transition()?;
    release_vault()?;
    validate_peripheral().or_else(|_| switch_usb(UsbRole::Peripheral))?;
    if active_gadget().is_none() {
        // Enumerate one stable USB configuration. Debug permission controls
        // the service on ttyGS0 while the host holds the mass-storage LUN.
        let options = reader_options();
        if let Err(error) = load_modules_with_gadget("/debug-modules", false, true, Some(&options)) {
            check_storage_transition()?;
            eprintln!("Diamond: composite USB reader unavailable: {error}");
            load_modules_with_gadget("/gadget-modules", false, true, Some(&options))?;
        }
    }
    reprobe_otg_gadget()
}

fn arm_discovery_reader(want_vault: bool) -> io::Result<()> {
    check_storage_transition()?;
    if usb_host_requested()? { return Err(io::Error::other("OTG host adapter attached")); }
    validate_peripheral().or_else(|_| switch_usb(UsbRole::Peripheral))?;
    if usb_host_requested()? { return Err(io::Error::other("OTG role changed during discovery")); }
    // Only the standard discovery owner may replace its own empty LUN.
    // No Vault descriptor is attached to a PC, debug or gamepad session.
    if want_vault && (active_gadget().is_none() || empty_pc_reader()) {
        if vault_bound() {return Ok(());}
        if load_modules("/usb/system/gamepad-modules", false).is_ok() {
            let udc = otg_udc()?;
            let name = udc.file_name().ok_or(io::ErrorKind::NotFound)?;
            stop_gadget()?;
            check_storage_transition()?;
            if Command::new(VAULT).arg("--bind").arg(name).status().is_ok_and(|s|s.success()) {
                return Ok(());
            }
            eprintln!("Diamond: Vault HID unavailable, restoring USB discovery");
        }
    }
    arm_pc_reader()
}

// The flash Dashboard can serve diagnostics while PID 1 looks for the app
// card. Only the SD-backed session may open a public disk image.
fn flash_usb_session(stop: std::sync::Arc<std::sync::atomic::AtomicBool>) -> (PoweredCable, Option<(StorageSession, bool)>) {
    use std::sync::{Arc, atomic::{AtomicBool, Ordering}};
    let mut cable=PoweredCable::new();
    let mut selected = StorageSession::Standard;
    let mut debug = false;
    let mut chosen = false;
    let mut restore = true;
    let mut bridge = None;
    let host_stop = Arc::new(AtomicBool::new(false));
    let mut host: Option<thread::JoinHandle<()>> = None;
    let _ = fs::write("/usb-hardware-ready", "1");
    let _ = selected.publish(&cable);
    while !stop.load(Ordering::Acquire) && !shutting_down() {
        if let Some(target) = cable.poll(selected, debug) {
            if cable.attached && target != selected { cable.changing_descriptors(); }
            selected=target; chosen=cable.attached; let _=selected.publish(&cable);
        }
        if let Some(target) = selected.request(&mut debug, &mut cable) {
            if target != selected && !(selected.is_pc() && target.is_pc()) { cable.changing_descriptors(); }
            selected = target;
            let _ = selected.publish(&cable);
            chosen = true;
        }
        if Path::new(DEBUG_PREFERENCE_PENDING).exists() { restore = false; }
        if restore && layout::preferences_ready() {
            restore = false;
            debug=Path::new(layout::debug_marker()).exists();
            if matches!(selected, StorageSession::Pc | StorageSession::Debug) {
                selected = StorageSession::select(true, debug);
                let _ = selected.publish(&cable);
            }
        }
        let _ = save_debug_preference();
        if selected != StorageSession::Standard { host_stop.store(true, Ordering::Release); }
        if host.as_ref().is_some_and(|worker| worker.is_finished()) {
            let _=host.take().unwrap().join();
        }
        if host.is_none() {
            let result = (|| -> io::Result<()> {
                match selected {
                    StorageSession::Standard => {
                        drop(bridge.take());
                        if !empty_pc_reader() { stop_gadget()?; }
                        host_stop.store(false, Ordering::Release);
                        let cancel = host_stop.clone();
                        host = Some(thread::spawn(move || removable_storage(None, cancel, false)));
                    }
                    StorageSession::Charge => {
                        drop(bridge.take());
                        stop_gadget()?;
                        validate_peripheral().or_else(|_|switch_usb(UsbRole::Peripheral))?;
                    }
                    StorageSession::Hid | StorageSession::Gip => return Err(io::Error::other("Controller mode needs SD runtime")),
                    StorageSession::Pc | StorageSession::Debug => {
                        arm_pc_reader()?;
                        DebugBridge::selected(&mut bridge, true);
                    }
                }
                Ok(())
            })();
            match result {
                Ok(()) => { let _ = fs::remove_file("/storage-error"); }
                Err(error) => { let _ = fs::write("/storage-error", error.to_string()); }
            }
        }
        thread::sleep(Duration::from_millis(250));
    }
    host_stop.store(true, Ordering::Release);
    if let Some(worker) = host { let _ = worker.join(); }
    drop(bridge);
    (cable, chosen.then_some((selected, debug)))
}

fn start_share() -> io::Result<()> {
    check_storage_transition()?;
    validate_peripheral()?;
    ensure_share_unmounted()?;
    if active_gadget().is_some() {
        if gadget_lun().is_err() { reprobe_otg_gadget()?; }
    } else {
        // Keep the USB passthrough IDs and identify each public disk across
        // reconnects using its existing MBR signature.
        let image = fs::File::open(share_path())?;
        let signature = share_disk_signature(&image)?;
        // Hosts probe with SCSI commands that can produce a short data phase.
        // Finish those replies without a bulk halt/recovery cycle on MUSB.
        let args = format!("file={} removable=0 ro=0 luns=1 stall=0 iSerialNumber=0000{signature:08X}", share_path());
        mark_gadget_active()?;
        load_modules_with_gadget("/gadget-modules", false, true, Some(&args))?;
    }
    let mut lun = None;
    for _ in 0..50 {
        check_storage_transition()?;
        if let Ok(file) = gadget_lun() { lun = Some(file); break; }
        thread::sleep(Duration::from_millis(100));
    }
    let lun = lun.ok_or_else(|| io::Error::other("USB mass storage has not bound to a UDC/LUN"))?;
    if fs::read_to_string(&lun)?.trim().is_empty() {
        mark_gadget_active()?;
        fs::write(&lun, share_path())?;
    }
    if fs::read_to_string(&lun)?.trim() != share_path() {
        return Err(io::Error::other("USB LUN did not open public storage"));
    }
    let _=fs::remove_file("/storage-ejected");
    fs::write("/storage-exported", "1")
}

const GAMEPAD_STATUS: &str = "/run/j36/gamepad-status";

fn maintain_gamepad(session: StorageSession) {
    let transport = if session == StorageSession::Gip { "gip" } else { "hid" };
    let _ = fs::create_dir_all("/run/j36");
    while check_storage_transition().is_ok() {
        let result = (|| -> io::Result<()> {
            // The storage worker owns the old mass-storage gadget until the LUN is released.
            if active_gadget().is_some() { return Ok(()); }
            if validate_peripheral().is_err() { switch_usb(UsbRole::Peripheral)?; }
            load_modules("/usb/system/gamepad-modules", false)?;
            let udc = otg_udc()?;
            let name = udc.file_name().ok_or(io::ErrorKind::NotFound)?;
            let serial = board_usb_serial().unwrap_or_else(|| "VirtuaJ36".into());
            let mut child = Command::new("/usb/system/bin/gamepad-usb")
                .arg(transport).arg(name).arg(serial).spawn()?;
            let mut last = String::new();
            while check_storage_transition().is_ok() {
                if let Some(status) = child.try_wait()? {
                    return Err(io::Error::other(format!("USB gamepad exited {status}")));
                }
                let link = fs::read_to_string(udc.join("state")).unwrap_or_default();
                let status = if link.trim()=="configured" { "CONNECTED" } else { "WAITING FOR COMPUTER" };
                if status != last {
                    fs::write(GAMEPAD_STATUS,status).ok();
                    last = status.to_owned();
                }
                thread::sleep(Duration::from_millis(150));
            }
            let _ = child.kill();
            let _ = child.wait();
            Ok(())
        })();
        if let Err(error) = result {
            eprintln!("Diamond: gamepad: {error}");
            let _ = fs::write(GAMEPAD_STATUS,"CONTROLLER UNAVAILABLE");
        }
        for _ in 0..5 {
            if check_storage_transition().is_err() { break; }
            thread::sleep(Duration::from_millis(100));
        }
    }
    let _ = Command::new("/usb/system/bin/gamepad-usb").arg("--clean").status();
    let _ = fs::remove_file(GAMEPAD_STATUS);
}

fn storage_worker(device_name: String, session: StorageSession, initial_local: Option<fs::File>, warm_recovery: bool) -> thread::JoinHandle<Option<fs::File>> {
    thread::spawn(move || thread::scope(|scope| {
        if matches!(session, StorageSession::Hid | StorageSession::Gip) {
            scope.spawn(move || maintain_gamepad(session));
        }
        let _ = fs::remove_file("/storage-done");

        if Path::new("/usb/diamond-apps.marker").is_file() {
            emmc_library::serve(Some(session));
            return None;
        }
        let mut local = initial_local;
        let peripheral = matches!(session, StorageSession::Pc | StorageSession::Debug);
        let mut bridge = None;
        if wait_for_stage("/dashboard-ready").is_err() { return local; }
        let mut prepared = false;
        while !prepared && check_storage_transition().is_ok() {
            let result = (|| {
                // A cancelled transition may have left the correct LUN bound.
                // Never open or modify the backing file while a gadget owns it.
                if warm_recovery {
                    if !peripheral && active_gadget().is_some() { stop_gadget()?; }
                    return Err(io::Error::other("Could not invalidate warm boot snapshot"));
                }
                if peripheral && active_gadget().is_some() {
                    if gadget_lun().and_then(fs::read_to_string).is_ok_and(|s| s.trim() == share_path()) {
                        return Ok(());
                    }
                }
                if !peripheral && (active_gadget().is_some() || Path::new(gadget_marker()).exists()) {
                    stop_share()?;
                }
                // A reversal can return the still-mounted local handle while
                // an empty debug gadget remains registered. Retire it above.
                if session == StorageSession::Charge { validate_peripheral().or_else(|_|switch_usb(UsbRole::Peripheral))?; }
                if local.is_some() {
                    if peripheral { detach_share(&mut local)?; }
                    return Ok(());
                }
                // The local Library only needs the LUN released. Leave the
                // idle peripheral controller in place until an OTG host adapter
                // requests a real role change.
                prepare_storage_image(&device_name, true)?;
                Ok::<(), io::Error>(())
            })();
            match result {
                Ok(()) => prepared = true,
                Err(error) => {
                    eprintln!("Diamond: storage preparation: {error}");
                    let _ = fs::write("/storage-error", format!("Preparing VIRTUA: {error}"));

                    let retry = Duration::from_secs(2);
                    let until = std::time::Instant::now() + retry;
                    while std::time::Instant::now() < until && check_storage_transition().is_ok() {
                        thread::sleep(Duration::from_millis(100));
                    }
                }
            }
        }
        if check_storage_transition().is_err() { return local; }
        let _ = fs::write("/storage-prepared", "1");
        if !peripheral {
            while local.is_none() && check_storage_transition().is_ok() {
                match mount_local_share() {
                    Ok(file) => local = Some(file),
                    Err(error) => {
                        let _ = fs::write("/storage-error", format!("Mounting VIRTUA: {error}"));
                        thread::sleep(Duration::from_millis(500));
                    }
                }
            }
            if check_storage_transition().is_err() { return local; }
            let _ = fs::remove_file("/storage-error");
            let _ = fs::write("/storage-done", "1");
            let _ = fs::write("/storage-notice", "STORAGE READY");
            return local;
        }

        // The backing image has been checked and the local mount is released
        // before binding. Cable insertion needs no additional idle interval.
        let mut delay = Duration::from_secs(1);
        while check_storage_transition().is_ok() {
            let result = (|| {
                detach_share(&mut local)?;
                ensure_share_unmounted()?;
                if validate_peripheral().is_err() {
                    switch_usb(UsbRole::Peripheral)?;
                }
                arm_pc_reader()?;
                DebugBridge::selected(&mut bridge, false);
                start_share()
            })();
            match result {
                Ok(()) => {
                    let _ = fs::remove_file("/storage-error");
                    let _ = fs::write("/storage-done", "1");
                    // Keep the LUN armed across hot-plug cycles. The UDC
                    // connection monitor reports host enumeration separately.
                    // Only a mode change or shutdown retires the gadget.
                    let mut ejected = false;
                    let mut disconnected = false;
                    while check_storage_transition().is_ok() {
                        let Ok(udc)=otg_udc() else { break };
                        if active_gadget().is_none() { break; }
                        let file = match gadget_lun().and_then(fs::read_to_string) {
                            Ok(value) => value,
                            Err(_) if unbound_otg_gadget().is_some() => break,
                            Err(_) => { thread::sleep(Duration::from_millis(250)); continue; }
                        };
                        if file.trim().is_empty() {
                            if !ejected {
                                let _=fs::remove_file("/storage-exported");
                                let _=fs::write("/storage-ejected","1");
                                ejected=true;
                            }
                            let state=fs::read_to_string(udc.join("state")).unwrap_or_default();
                            if state.trim()=="not attached" { disconnected=true; }
                            // Respect the host's eject until the next physical connection.
                            if disconnected && pc_has_data_link() { break; }
                        }
                        DebugBridge::selected(&mut bridge, false);
                        thread::sleep(Duration::from_millis(250));
                    }
                    if check_storage_transition().is_err() { break; }
                    let _ = fs::remove_file("/storage-exported");
                    let _ = fs::remove_file("/storage-done");
                    delay = Duration::from_secs(5);
                    continue;
                }
                Err(error) if error.kind() == io::ErrorKind::WouldBlock || error.raw_os_error() == Some(16) => {
                    let _ = fs::write("/storage-error", format!("Exporting VIRTUA: {error}"));
                    thread::sleep(Duration::from_millis(500));
                    continue;
                }
                Err(error) => {
                    eprintln!("Diamond: automatic storage connection: {error}");
                    let _ = fs::write("/storage-error", format!("Exporting VIRTUA: {error}"));
                    // PC mode retains exclusive ownership across retries.
                    // Do not remount the image while preparing another bind.
                    // Retain the registered module across observation failures.
                    // Explicit role changes and shutdown retire the gadget.
                }
            }
            let until = std::time::Instant::now() + delay;
            while std::time::Instant::now() < until && check_storage_transition().is_ok() {
                thread::sleep(Duration::from_millis(100));
            }
            delay = (delay * 2).min(Duration::from_secs(30));
        }
        drop(bridge);
        local
    }))
}

struct SplashFramebuffer {
    fb: fs::File, var: [u32; 40], stride: usize, pixels: Vec<u32>, frame: Vec<u8>,
    mapped: Option<diamond_j36::framebuffer::Scanout>,
    previous: Option<(usize, String, String, usize)>,
    kernel_handed_off: bool,
    full_frame_presented: bool,
}
impl SplashFramebuffer {
fn open() -> io::Result<Self> {
    let fb = fs::OpenOptions::new().read(true).write(true).open("/dev/fb0")?;
    let mut var = [0u32; 40];
    let mut fix = [0u32; 20];
    if unsafe { ioctl(fb.as_raw_fd(), 0x4600 as c_ulong, var.as_mut_ptr()) } != 0
        || unsafe { ioctl(fb.as_raw_fd(), 0x4602 as c_ulong, fix.as_mut_ptr()) } != 0 {
        return Err(io::Error::last_os_error());
    }
    let (width, height, stride) = (var[0] as usize, var[1] as usize, fix[11] as usize);
    let bytes = (var[6] / 8) as usize;
    if width == 0 || height == 0 || width > 4096 || height > 4096 ||
        !matches!(var[6], 16 | 24 | 32) || stride < (width + var[4] as usize) * bytes ||
        stride > 32768 || [8, 11, 14].iter().any(|&i| var[i+1] == 0 || var[i+1] > 8 || var[i]+var[i+1] > var[6]) {
        return Err(io::Error::other("Unsupported splash framebuffer"));
    }
    let frame_len = stride * height;
    // fb_fix_screeninfo.smem_len (32-bit Linux). Map only the native scanout.
    // Keep a RAM render buffer and a shadow of the last presented frame.
    let mapped = if var[5] == 0 {
        diamond_j36::framebuffer::Scanout::map(&fb, frame_len, fix[5] as usize)
    } else { None };
    Ok(Self { fb, var, stride, pixels: vec![0; boot_splash::WIDTH * boot_splash::HEIGHT], frame: vec![0; frame_len], mapped, previous: None, kernel_handed_off: false, full_frame_presented: false })
}
fn draw_title(&mut self, stage: usize, title: &str, caption: &str, phase: usize, style: boot_splash::Style) -> io::Result<()> {
    let language = diamond_j36::localization::current();
    let animated = self.full_frame_presented && self.previous.as_ref().is_some_and(|(old_stage, old_title, old_caption, old_language)|
        *old_stage == stage && old_title == title && old_caption == caption && *old_language == language);
    if animated {
        boot_splash::animate_styled(&mut self.pixels, stage, phase, style);
    } else {
        boot_splash::render_styled(&mut self.pixels, stage, false, title, caption, phase, style);
    }
    self.present(animated)?;
    if !animated { self.previous = Some((stage, title.into(), caption.into(), language)); }
    Ok(())
}
fn present(&mut self, animated: bool) -> io::Result<()> {
    self.present_with_handoff(animated, diamond_j36::framebuffer::release_kernel_splash)
}
fn present_with_handoff(&mut self, animated: bool, claim: impl FnOnce() -> io::Result<()>) -> io::Result<()> {
    // A failed claim or partial write must never let a retry paint only the
    // diamond over an inherited screen. Dirty updates require a completed frame.
    let result = self.present_frame(animated && self.full_frame_presented, claim);
    self.full_frame_presented = result.is_ok();
    result
}
fn present_frame(&mut self, animated: bool, claim: impl FnOnce() -> io::Result<()>) -> io::Result<()> {
    let var = &self.var;
    let (width, height, stride) = (var[0] as usize, var[1] as usize, self.stride);
    let bytes = (var[6] / 8) as usize;
    let offset = (var[5] as usize * stride) as u64;
    if width == boot_splash::WIDTH && height == boot_splash::HEIGHT && bytes == 4 &&
       var[4] == 0 && stride == width * 4 && var[8..10] == [16,8] && var[11..13] == [8,8] && var[14..16] == [0,8] {
        let data = unsafe { std::slice::from_raw_parts(self.pixels.as_ptr().cast::<u8>(), self.pixels.len()*4) };
        // A full first Diamond frame exists in RAM and the caller holds flock.
        // Opening/mapping/rendering failures have left the Microsoft scanout
        // and its kernel producer untouched up to this point.
        if !self.kernel_handed_off {
            claim()?;
            self.kernel_handed_off = true;
        }
        if let Some(mapped) = &mut self.mapped {
            // Present completed rows only. A static background is never erased
            // in scanout while the next diamond is being rasterized.
            let full = [(0, height, 0, width)];
            let regions = if animated { &boot_splash::ANIMATION_RECTS[..] } else { &full[..] };
            for &(top, bottom, left, right) in regions {
                for y in top..bottom {
                    let offset = y * stride + left * 4;
                    let row = &data[offset..y * stride + right * 4];
                    let previous = &mut self.frame[offset..y * stride + right * 4];
                    if !animated || row != previous {
                        mapped.write(offset, row)?;
                        previous.copy_from_slice(row);
                    }
                }
            }
            return Ok(());
        }
        if animated {
            let start = boot_splash::ANIMATION_TOP * stride;
            let end = boot_splash::ANIMATION_BOTTOM * stride;
            return self.fb.write_all_at(&data[start..end], offset + start as u64);
        }
        return self.fb.write_all_at(data, offset);
    }
    let viewport = boot_splash::Viewport::new(width, height)
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "Invalid splash dimensions"))?;
    let pixels = &self.pixels;
    let frame = &mut self.frame;
    // Fill the complete visible screen on first presentation. Later frames
    // convert the area covering the uniformly scaled diamond and ring.
    let (top, bottom, left, right) = if animated {
        viewport.animation_bounds()
    } else { (0, height, 0, width) };
    for y in top..bottom {
        let offset = y * stride + (var[4] as usize + left) * bytes;
        let row = &mut frame[offset..offset+(right-left)*bytes];
        for (x, destination) in row.chunks_exact_mut(bytes).enumerate() {
            let color = viewport.pixel(pixels, x + left, y);
            let mut packed = 0u32;
            for (shift, index) in [(16, 8), (8, 11), (0, 14)] {
                let channel = (color >> shift) & 255;
                packed |= (channel >> (8-var[index+1])) << var[index];
            }
            if var[18] > 0 && var[18] <= 8 && var[17]+var[18] <= var[6] {
                packed |= ((1u32 << var[18])-1) << var[17];
            }
            destination.copy_from_slice(&packed.to_le_bytes()[..bytes]);
        }
    }
    // Convert the whole replacement in RAM before retiring the old producer.
    // Never expose an erased background while conversion is still in flight.
    if !self.kernel_handed_off {
        claim()?;
        self.kernel_handed_off = true;
    }
    if let Some(mapped) = &mut self.mapped {
        for y in top..bottom {
            let offset = y * stride + (var[4] as usize + left) * bytes;
            mapped.write(offset, &frame[offset..offset+(right-left)*bytes])?;
        }
    } else {
        // Preserve row padding and pixels outside the driver's visible window,
        // including nonzero x/y offsets and neighbouring virtual pages.
        for y in top..bottom {
            let start = y * stride + (var[4] as usize + left) * bytes;
            self.fb.write_all_at(&frame[start..start+(right-left)*bytes], offset + start as u64)?;
        }
    }
    Ok(())
}

}

#[cfg(test)]
mod splash_handoff_tests {
    use super::*;
    use std::os::unix::fs::FileExt;

    fn fixture(bits: u32) -> (SplashFramebuffer, std::path::PathBuf) {
        static SERIAL: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
        let serial = SERIAL.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let path = std::env::temp_dir().join(format!("diamond-splash-{}-{serial}", std::process::id()));
        let mut var = [0; 40];
        var[0] = 640; var[1] = 480; var[6] = bits;
        if bits == 32 {
            var[8..10].copy_from_slice(&[16, 8]);
            var[11..13].copy_from_slice(&[8, 8]);
            var[14..16].copy_from_slice(&[0, 8]);
        } else {
            var[8..10].copy_from_slice(&[11, 5]);
            var[11..13].copy_from_slice(&[5, 6]);
            var[14..16].copy_from_slice(&[0, 5]);
        }
        let stride = 640 * (bits as usize / 8);
        let length = stride * 480;
        fs::write(&path, vec![0x5a; length]).unwrap();
        let fb = fs::OpenOptions::new().read(true).write(true).open(&path).unwrap();
        (SplashFramebuffer { fb, var, stride, pixels: vec![0; 640*480], frame: vec![0; length],
            mapped: None, previous: None, kernel_handed_off: false, full_frame_presented: false }, path)
    }

    #[test]
    fn rejected_handoff_preserves_firmware_pixels_and_can_retry() {
        let (mut framebuffer, path) = fixture(32);
        boot_splash::render_frame(&mut framebuffer.pixels, 7, false, "INITIALIZING DEVICES", 0);
        let before = fs::read(&path).unwrap();
        let error = framebuffer.present_with_handoff(false, || {
            assert_eq!(fs::read(&path).unwrap(), before);
            Err(io::ErrorKind::PermissionDenied.into())
        }).unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::PermissionDenied);
        assert!(!framebuffer.kernel_handed_off);
        assert_eq!(fs::read(&path).unwrap(), before);
        // Even a caller requesting a dirty update must complete the first frame
        // after failure; otherwise the previous boot screen survives around it.
        framebuffer.present_with_handoff(true, || Ok(())).unwrap();
        assert!(framebuffer.kernel_handed_off);
        assert!(framebuffer.full_frame_presented);
        let expected: Vec<u8> = framebuffer.pixels.iter().flat_map(|pixel| pixel.to_le_bytes()).collect();
        assert_eq!(fs::read(&path).unwrap(), expected);
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn native_first_frame_claims_before_write_and_later_frames_do_not_reclaim() {
        let (mut framebuffer, path) = fixture(32);
        boot_splash::render_frame(&mut framebuffer.pixels, 7, false, "INITIALIZING DEVICES", 0);
        framebuffer.present_with_handoff(false, || {
            assert!(fs::read(&path).unwrap().iter().all(|byte| *byte == 0x5a));
            Ok(())
        }).unwrap();
        let first = fs::read(&path).unwrap();
        let expected: Vec<u8> = framebuffer.pixels.iter().flat_map(|pixel| pixel.to_le_bytes()).collect();
        assert_eq!(first, expected);
        boot_splash::animate(&mut framebuffer.pixels, 7, 256);
        framebuffer.present_with_handoff(true, || panic!("already owned")).unwrap();
        let second = fs::read(&path).unwrap();
        assert_ne!(first, second);
        assert_eq!(&first[..80*640*4], &second[..80*640*4]);
        let (top, bottom, _, _) = boot_splash::ANIMATION_RECTS[1];
        assert_eq!(&first[360*640*4..top*640*4], &second[360*640*4..top*640*4]);
        assert_ne!(&first[top*640*4..bottom*640*4], &second[top*640*4..bottom*640*4]);
        assert_eq!(&first[bottom*640*4..], &second[bottom*640*4..]);
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn converted_first_frame_is_complete_when_firmware_is_released() {
        let (mut framebuffer, path) = fixture(16);
        framebuffer.pixels.fill(0xffff0000);
        framebuffer.present_with_handoff(false, || {
            assert!(fs::read(&path).unwrap().iter().all(|byte| *byte == 0x5a));
            Ok(())
        }).unwrap();
        assert!(fs::read(&path).unwrap().chunks_exact(2).all(|pixel| pixel == [0x00, 0xf8]));
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn mapped_commit_keeps_firmware_until_claim_succeeds() {
        let (mut framebuffer, path) = fixture(32);
        let length = framebuffer.frame.len();
        framebuffer.mapped = diamond_j36::framebuffer::Scanout::map(&framebuffer.fb, length, length);
        assert!(framebuffer.mapped.is_some());
        framebuffer.pixels.fill(0xff00ff00);
        framebuffer.present_with_handoff(false, || {
            let mut first = [0; 4];
            fs::File::open(&path).unwrap().read_exact_at(&mut first, 0).unwrap();
            assert_eq!(first, [0x5a; 4]);
            Ok(())
        }).unwrap();
        assert!(fs::read(&path).unwrap().chunks_exact(4).all(|pixel| pixel == [0, 255, 0, 255]));
        fs::remove_file(path).unwrap();
    }

    fn geometry_fixture(bits: u32, width: usize, height: usize, yoffset: usize, mapped: bool)
        -> (SplashFramebuffer, std::path::PathBuf, Vec<u8>) {
        let (mut framebuffer, path) = fixture(bits);
        let bytes = bits as usize / 8;
        let xoffset = 3;
        let stride = (width+xoffset+2)*bytes+7;
        framebuffer.var[0] = width as u32;
        framebuffer.var[1] = height as u32;
        framebuffer.var[2] = (width+xoffset+2) as u32;
        framebuffer.var[3] = (height+yoffset+2) as u32;
        framebuffer.var[4] = xoffset as u32;
        framebuffer.var[5] = yoffset as u32;
        if bits != 16 {
            framebuffer.var[8..10].copy_from_slice(&[16,8]);
            framebuffer.var[11..13].copy_from_slice(&[8,8]);
            framebuffer.var[14..16].copy_from_slice(&[0,8]);
        }
        if bits == 32 { framebuffer.var[17..19].copy_from_slice(&[24,8]); }
        framebuffer.stride = stride;
        framebuffer.frame = vec![0; stride*height];
        let before = vec![0x5a; stride*(height+yoffset+2)+17];
        fs::write(&path, &before).unwrap();
        if mapped {
            assert_eq!(yoffset, 0, "production maps only the first visible page");
            framebuffer.mapped = diamond_j36::framebuffer::Scanout::map(
                &framebuffer.fb, stride*height, before.len());
            assert!(framebuffer.mapped.is_some());
        }
        (framebuffer, path, before)
    }

    fn expected_scanout(framebuffer: &SplashFramebuffer, before: &[u8]) -> Vec<u8> {
        let var = &framebuffer.var;
        let (width,height,bytes) = (var[0] as usize,var[1] as usize,(var[6]/8) as usize);
        let viewport = boot_splash::Viewport::new(width,height).unwrap();
        let mut expected = before.to_vec();
        for y in 0..height { for x in 0..width {
            let rgb = viewport.pixel(&framebuffer.pixels,x,y);
            let packed = if bytes == 2 {
                ((rgb>>19)&31)<<11 | ((rgb>>10)&63)<<5 | ((rgb>>3)&31)
            } else { rgb };
            let at = (y+var[5] as usize)*framebuffer.stride+(x+var[4] as usize)*bytes;
            expected[at..at+bytes].copy_from_slice(&packed.to_le_bytes()[..bytes]);
        }}
        expected
    }

    #[test]
    fn fullscreen_and_dirty_commits_preserve_padding_offsets_and_virtual_pages() {
        for (width,height) in [(640,480),(1024,600),(721,987)] {
            for bits in [16,24,32] { for mapped in [false,true] {
                let (mut framebuffer,path,before) = geometry_fixture(bits,width,height,if mapped { 0 } else { 2 },mapped);
                boot_splash::render_frame(&mut framebuffer.pixels,7,false,"INITIALIZING DEVICES",0);
                framebuffer.present_with_handoff(false,|| Ok(())).unwrap();
                assert_eq!(fs::read(&path).unwrap(),expected_scanout(&framebuffer,&before),
                    "first {width}x{height} {bits}bpp mapped={mapped}");
                for phase in [128,257,513] {
                    boot_splash::animate(&mut framebuffer.pixels,7,phase);
                    framebuffer.present_with_handoff(true,|| panic!("already handed off")).unwrap();
                    assert_eq!(fs::read(&path).unwrap(),expected_scanout(&framebuffer,&before),
                        "dirty {width}x{height} {bits}bpp mapped={mapped} phase={phase}");
                }
                fs::remove_file(path).unwrap();
            }}
        }
    }

    #[test]
    fn failed_first_write_after_handoff_still_requires_full_retry() {
        let (mut framebuffer,path,before) = geometry_fixture(32,1024,600,2,false);
        framebuffer.fb = fs::File::open(&path).unwrap();
        boot_splash::render_frame(&mut framebuffer.pixels,7,false,"INITIALIZING DEVICES",0);
        assert!(framebuffer.present_with_handoff(false,|| Ok(())).is_err());
        assert!(framebuffer.kernel_handed_off);
        assert!(!framebuffer.full_frame_presented);
        assert_eq!(fs::read(&path).unwrap(),before);
        framebuffer.fb = fs::OpenOptions::new().read(true).write(true).open(&path).unwrap();
        boot_splash::animate(&mut framebuffer.pixels,7,128);
        framebuffer.present_with_handoff(true,|| panic!("already handed off")).unwrap();
        assert!(framebuffer.full_frame_presented);
        assert_eq!(fs::read(&path).unwrap(),expected_scanout(&framebuffer,&before));
        fs::remove_file(path).unwrap();
    }
}

const BOOT_SPLASH_STYLE: boot_splash::Style = boot_splash::Style::BOOT;

fn kernel_splash_state() -> Option<(boot_splash::Style, usize)> {
    let path = Path::new("/sys/kernel/diamond_splash");
    if !path.exists() { return None; }
    // Observe style without stopping the producer. The worker releases it only
    // after preparing its first complete framebuffer replacement.
    let state = fs::read_to_string(path.join("style")).ok()?;
    let (zoom, tint) = state.trim().split_once(' ')?;
    let zoom = zoom.parse::<u32>().ok()?.clamp(45, 100);
    let tint = u32::from_str_radix(tint, 16).ok()?.to_be_bytes();
    let phase = fs::read_to_string(path.join("phase")).ok().and_then(|s| s.trim().parse().ok()).unwrap_or(0);
    Some((boot_splash::Style { zoom, tint: [tint[1], tint[2], tint[3]].map(u32::from) }, phase & 1023))
}

// The splash owns a separate evdev reader and never grabs the controller.
struct SplashControls {
    input: Option<fs::File>,
    next_scan: std::time::Instant,
    axes: [i32; 2],
    zoom: f32,
    tint: [u32; 3],
}
impl SplashControls {
    fn new(style: boot_splash::Style) -> Self {
        Self { input: None, next_scan: std::time::Instant::now(), axes: [0; 2],
            zoom: style.zoom as f32, tint: style.tint }
    }
    fn poll(&mut self, now: std::time::Instant, elapsed: Duration) -> boot_splash::Style {
        if self.input.is_none() && now >= self.next_scan {
            self.input = open_boot_controller();
            if let Some(file) = &self.input {
                for (slot, code) in self.axes.iter_mut().zip([1, 4]) { // ABS_Y, ABS_RY
                    let mut info = [0i32; 6]; // struct input_absinfo
                    if unsafe { ioctl(file.as_raw_fd(), 0x80184540 + code, info.as_mut_ptr()) } >= 0 {
                        *slot = info[0].clamp(-4096, 4096);
                    }
                }
            }
            self.next_scan = now + Duration::from_millis(250);
        }
        if let Some(file) = self.input.as_mut() {
            const TIME_BYTES: usize = 2 * std::mem::size_of::<c_long>();
            let mut event = [0u8; TIME_BYTES + 8];
            for _ in 0..64 {
                match file.read(&mut event) {
                    Ok(n) if n == event.len() => {
                        let kind = u16::from_ne_bytes(event[TIME_BYTES..TIME_BYTES+2].try_into().unwrap());
                        let code = u16::from_ne_bytes(event[TIME_BYTES+2..TIME_BYTES+4].try_into().unwrap());
                        let value = i32::from_ne_bytes(event[TIME_BYTES+4..].try_into().unwrap());
                        match (kind, code, value) {
                            (1, 0x130, 1) => self.tint = [95, 255, 145],
                            (1, 0x131, 1) => self.tint = [255, 90, 105],
                            (1, 0x133, 1) => self.tint = [85, 160, 255],
                            (1, 0x134, 1) => self.tint = [255, 225, 80],
                            (3, 1, _) => self.axes[0] = value.clamp(-4096, 4096),
                            (3, 4, _) => self.axes[1] = value.clamp(-4096, 4096),
                            (0, 3, _) => self.axes = [0; 2], // SYN_DROPPED
                            _ => {}
                        }
                    }
                    Err(error) if error.kind() == io::ErrorKind::WouldBlock => break,
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                    _ => { self.input = None; self.axes = [0; 2]; break; }
                }
            }
        }
        let axis = *self.axes.iter().max_by_key(|axis| axis.abs()).unwrap();
        let amount = (axis.abs() - 500).max(0) as f32 / 3596.0;
        self.zoom = (self.zoom - axis.signum() as f32 * amount * 45.0 * elapsed.as_secs_f32().min(0.1)).clamp(45.0, 100.0);
        boot_splash::Style { zoom: self.zoom.round() as u32, tint: self.tint }
    }
}

// PID 1 continues to show progress while a storage operation waits on hardware.
// The first completed dashboard frame claims the scanout under the same lock.
struct Splash {
    state: std::sync::Arc<std::sync::Mutex<(usize, String)>>,
    stop: std::sync::Arc<std::sync::atomic::AtomicBool>,
    worker: Option<thread::JoinHandle<()>>,
}
impl Splash {
    fn start() -> Self { Self::boot((BOOT_SPLASH_STYLE, 0)) }
    fn boot((style, phase): (boot_splash::Style, usize)) -> Self { Self::with_style("", Some(style), phase) }
    fn titled(title: &'static str) -> Self { Self::with_style(title, None, 0) }
    fn with_style(title: &'static str, style: Option<boot_splash::Style>, initial_phase: usize) -> Self {
        use std::sync::{Arc, Mutex, atomic::{AtomicBool, Ordering}};
        let state = Arc::new(Mutex::new((7, "INITIALIZING DEVICES".to_string())));
        let stop = Arc::new(AtomicBool::new(false));
        let (shared, done) = (state.clone(), stop.clone());
        let worker = thread::spawn(move || {
            // Avoid competing with early power initialization; boost shutdown only.
            if !title.is_empty() { unsafe { setpriority(0, 0, -5); } }
            const FRAME_PERIOD: Duration = Duration::from_nanos(16_666_667);
            let started = std::time::Instant::now();
            let mut deadline = started;
            let mut framebuffer = None;
            let mut reported = false;
            let mut frames = 0u64;
            let mut controls = style.map(SplashControls::new);
            let mut previous_tick = started;
            let mut next_key_check = started;
            let mut key_released = false;
            let mut held_since = None;
            while !done.load(Ordering::Relaxed) {
                let (stage, caption) = shared.lock().unwrap().clone();
                let now = std::time::Instant::now();
                if controls.is_some() && now >= next_key_check {
                    next_key_check = now + Duration::from_millis(50);
                    match power_key_pressed() {
                        Some(false) => { key_released = true; held_since = None; }
                        Some(true) if key_released => {
                            if now.duration_since(*held_since.get_or_insert(now)) >= Duration::from_secs(3) {
                                let _ = fs::write("/power-transition", "1");
                                request_power_transition(false, false, None);
                            }
                        }
                        _ => { held_since = None; key_released = false; }
                    }
                }
                let phase = (initial_phase + boot_splash::spin_phase(now.duration_since(started).as_micros())) & 1023;
                let style = controls.as_mut().map(|controls| controls.poll(now, now.duration_since(previous_tick))).unwrap_or(boot_splash::Style::DEFAULT);
                previous_tick = now;
                let result = (|| -> io::Result<()> {
                    if framebuffer.is_none() { framebuffer = Some(SplashFramebuffer::open()?); }
                    let fb = framebuffer.as_mut().unwrap();
                    let fd = fb.fb.as_raw_fd();
                    if unsafe { flock(fd, 2 | 4) } != 0 { return Ok(()); }
                    let result = if title.is_empty() && Path::new("/dashboard-ready").exists() {
                        Ok(())
                    } else { fb.draw_title(stage, title, &caption, phase, style) };
                    unsafe { flock(fd, 8); }
                    result
                })();
                if let Err(error) = result {
                    framebuffer = None;
                    if !reported { eprintln!("Diamond: splash: {error}"); reported = true; }
                } else {
                    frames += 1;
                }
                deadline += FRAME_PERIOD;
                let now = std::time::Instant::now();
                if deadline <= now {
                    let missed = now.duration_since(deadline).as_nanos() / FRAME_PERIOD.as_nanos() + 1;
                    deadline += FRAME_PERIOD * missed.min(u32::MAX as u128) as u32;
                }
                thread::sleep(deadline.saturating_duration_since(now));
            }
            eprintln!("Diamond: splash presented {frames} frames in {:.2}s ({:.1} FPS)",
                started.elapsed().as_secs_f64(), frames as f64 / started.elapsed().as_secs_f64().max(0.001));
        });
        Self { state, stop, worker: Some(worker) }
    }
    fn update(&self, stage: usize, caption: &str) {
        *self.state.lock().unwrap() = (stage, caption.to_ascii_uppercase());
    }
}
impl Drop for Splash {
    fn drop(&mut self) {
        self.stop.store(true, std::sync::atomic::Ordering::Relaxed);
        if let Some(worker) = self.worker.take() { let _ = worker.join(); }
    }
}

fn battery_capacity() -> Option<u32> {
    fs::read_to_string("/sys/class/power_supply/battery/capacity")
        .ok()?.trim().parse::<u32>().ok().filter(|v| *v <= 100)
}

const MIN_BOOT_PERCENT: u32 = 15;

fn charger_boot_ready(capacity: Option<u32>) -> bool {
    capacity.is_some_and(|v| (MIN_BOOT_PERCENT..=100).contains(&v))
}

fn battery_voltage() -> Option<u32> {
    fs::read_to_string("/sys/class/power_supply/battery/voltage_now")
        .ok()?.trim().parse::<u32>().ok().filter(|v| (2_500_000..=4_500_000).contains(v))
}

fn power_telemetry_ready() -> bool {
    battery_voltage().is_some()
}

// The published gauge is the same capacity used by the dashboard. A low
// reading limits optional compute load, never requests a system shutdown.
fn compute_power_ready() -> bool {
    charger_boot_ready(battery_capacity()) && power_telemetry_ready()
}

// maxcpus=1 delays secondary startup without shrinking the possible CPU set.
// The PMIC driver exposes a one-way online operation for this platform.
fn activate_boot_cpus(recovery: bool) -> bool {
    let command = fs::read_to_string("/proc/cmdline").unwrap_or_default();
    let options: Vec<_> = command.split_whitespace().collect();
    let app_mode = options.contains(&"diamond.smp=apps") && !recovery;
    let defer_mp1 = app_mode && !Path::new("/app-cpu-request").exists();
    let mp0_only = options.contains(&"diamond.smp=mp0") || recovery || defer_mp1;
    if (!mp0_only && !app_mode && !options.contains(&"diamond.smp=staged"))
        || options.iter().filter(|arg| arg.starts_with("maxcpus=")).copied().collect::<Vec<_>>() != ["maxcpus=1"]
        || options.iter().any(|arg| *arg == "nosmp" || arg.starts_with("nr_cpus=")) {
        return false;
    }
    let control = Path::new("/sys/class/power_supply/usb/activate_cpu");
    if !control.exists() { return true; }
    // Wait for a real PMIC sample, without gating normal boot on battery voltage.
    for _ in 0..40 {
        if power_telemetry_ready() { break; }
        thread::sleep(Duration::from_millis(100));
    }
    if !power_telemetry_ready() {
        eprintln!("Diamond: PMIC telemetry unavailable; postponing secondary CPU startup");
        return true;
    }
    let present = fs::read_to_string("/sys/devices/system/cpu/present").unwrap_or_default();
    if present.trim().is_empty() { return true; }
    for range in present.trim().split(',') {
        let (first, last) = range.split_once('-').unwrap_or((range, range));
        let (Ok(first), Ok(last)) = (first.parse::<u32>(), last.parse::<u32>()) else { continue; };
        // Bring CPUs up in order so that the kernel can establish MP1 coherency first.
        for cpu in first..=if mp0_only { last.min(3) } else { last } {
            if cpu == 0 || fs::read_to_string(format!("/sys/devices/system/cpu/cpu{cpu}/online")).is_ok_and(|value| value.trim() == "1") { continue; }
            if shutting_down() || !compute_power_ready() { return true; }
            eprintln!("Diamond: activating CPU {cpu}; battery {:?}% ({:?} uV)", battery_capacity(), battery_voltage());
            if let Err(error) = fs::write(control, cpu.to_string()) {
                eprintln!("Diamond: CPU {cpu} activation failed: {error}; retrying after the power check");
                thread::sleep(Duration::from_secs(5));
                return true;
            }
            thread::sleep(Duration::from_secs(2));
        }
    }
    let online = fs::read_to_string("/sys/devices/system/cpu/online").unwrap_or_default();
    if !mp0_only && online.trim() != "0-7" {
        // A partial present mask during device discovery is not the release target.
        return true;
    }
    if !defer_mp1 {
        eprintln!("Diamond: staged CPUs online: {}", online.trim());
    }
    defer_mp1
}

// Bring up the radio alongside scanout. Neither a missing WLAN module nor a
// slow firmware load should delay the dashboard, sound, or the GPU.
fn wifi_hardware() {
    let mut retry = std::time::Instant::now();
    while !shutting_down() {
        if std::time::Instant::now() >= retry && !Path::new("/sys/class/net/wlan0").exists()
            && Path::new("/usb/system/wifi-modules").is_dir() {
            if let Err(error) = load_modules("/usb/system/wifi-modules", false) {
                eprintln!("Diamond: Wi-Fi modules: {error}");
            }
            retry = std::time::Instant::now() + Duration::from_secs(2);
        }
        thread::sleep(Duration::from_millis(250));
    }
}

fn dashboard_gpu_allowed(recovery: bool, cmdline: &str) -> bool {
    !recovery && !cmdline.split_whitespace().any(|word| word == "diamond.gpu=off")
}

#[test]
fn normal_boot_requests_mali_without_an_opt_in() {
    assert!(dashboard_gpu_allowed(false, "diamond.usb=peripheral"));
    assert!(!dashboard_gpu_allowed(false, "diamond.gpu=on diamond.gpu=off"));
    assert!(!dashboard_gpu_allowed(true, "diamond.gpu=on"));
}

fn optional_hardware(gpu_requested: bool) {
    use std::time::Instant;
    let mut gpu_pending = gpu_requested && !Path::new("/sys/module/lima").is_dir();
    let mut retry_at = Instant::now();
    let app_gpu_allowed = !boot_option("diamond.gpu=off") && Path::new("/usb/system/gpu/mfgpower").is_file();
    while !shutting_down() && (gpu_pending || app_gpu_allowed) {
        let app_gpu = app_gpu_allowed && Path::new("/app-gpu-request").exists();
        if (app_gpu || (gpu_pending && Instant::now() >= retry_at)) && power_telemetry_ready() && check_storage_transition().is_ok() {
            let loaded=Path::new("/sys/module/lima").is_dir();
            if !loaded && Command::new(layout::path("/usb/system/gpu/mfgpower", "/usb/gpu/mfgpower")).status().is_ok_and(|s| s.success()) {
                if let Err(error) = load_modules(layout::path("/usb/system/gpu/modules","/usb/gpu/modules"),false) {
                    eprintln!("Diamond: GPU modules: {error}");
                }
            }
            // A cold apps mount can temporarily leave the power helper's
            // dynamic loader unavailable. Keep requesting hardware on boot.
            gpu_pending=gpu_requested && !Path::new("/sys/module/lima").is_dir();
            retry_at=Instant::now()+Duration::from_secs(2);
            if app_gpu { let _=fs::remove_file("/app-gpu-request"); }
        }
        thread::sleep(Duration::from_millis(250));
    }
}

// Keep the charger watchdog and ADC running while parked. Save and restore
// the policy of each existing CPU frequency domain on wake.
fn open_boot_controller() -> Option<fs::File> {
        if let Ok(entries) = fs::read_dir("/sys/class/input") {
            for entry in entries.flatten() {
                let name = entry.file_name();
                if !name.to_string_lossy().starts_with("event") { continue; }
                if fs::read_to_string(entry.path().join("device/phys"))
                    .is_ok_and(|phys| phys.trim() == "j36/input0") {
                    if let Ok(file) = fs::OpenOptions::new().read(true).custom_flags(0x800)
                        .open(Path::new("/dev/input").join(name)) { return Some(file); }
                }
            }
        }
    None
}

fn power_key_pressed() -> Option<bool> {
    match fs::read_to_string("/sys/class/power_supply/usb/power_key_pressed").ok()?.trim() {
        "1" => Some(true),
        "0" => Some(false),
        _ => None,
    }
}

fn reboot_marker() -> &'static str {
    layout::path("/usb/config/reboot-requested", "/usb/diamond.reboot-requested")
}

fn persist_reboot_request() -> io::Result<()> {
    let marker = reboot_marker();
    fs::write(marker, "restart\n")?;
    fs::File::open(marker)?.sync_all()?;
    fs::File::open(Path::new(marker).parent().unwrap())?.sync_all()
}

fn persist_log(path: &str, contents: &[u8]) -> io::Result<()> {
    fs::write(path, contents)?;
    fs::File::open(path)?.sync_all()?;
    fs::File::open(Path::new(path).parent().unwrap())?.sync_all()
}

#[derive(Default)]
struct KernelCrashLog {
    log: Vec<u8>,
    records: Vec<std::path::PathBuf>,
    fatal: bool,
}

impl KernelCrashLog {
    fn read() -> Self {
        let mut crash = Self::default();
        let Ok(records) = fs::read_dir("/sys/fs/pstore") else { return crash; };
        for entry in records.flatten() {
            let name = entry.file_name();
            let name = name.to_string_lossy();
            let panic_record = name.starts_with("dmesg-ramoops");
            if !panic_record && !name.starts_with("console-ramoops") { continue; }
            if let Ok(bytes) = fs::read(entry.path()) {
                crash.fatal |= panic_record && bytes.starts_with(b"Panic#");
                crash.log.extend_from_slice(format!("\n--- {name} ---\n").as_bytes());
                crash.log.extend_from_slice(&bytes);
                crash.records.push(entry.path());
            }
        }
        crash
    }

    fn archive(&mut self) {
        if self.records.is_empty() { return; }
        let path = layout::path("/usb/config/last-kernel.log", "/usb/diamond.last-kernel.log");
        // Preserve the last failure across ordinary console-only reboots.
        let crash = self.records.iter().any(|p| p.file_name().is_some_and(|n| n.to_string_lossy().starts_with("dmesg-ramoops")));
        let runtime_fault = String::from_utf8_lossy(&self.log).lines()
            .any(|line| line.contains("Diamond runtime ") && line.contains("exited with signal"));
        if crash || runtime_fault || !Path::new(path).exists() {
            if let Err(error) = persist_log(path, &self.log) {
                eprintln!("Diamond: archive kernel log: {error}");
                return;
            }
        }
        for record in self.records.drain(..) { let _ = fs::remove_file(record); }
    }
}

fn close_system_storage() -> bool {
    unsafe { sync(); }
    if mounted_source(userdata::APPS_MOUNT).is_some() {
        // This mount is always read-only, even if a process still holds it.
        unsafe { umount(c"/run/diamond-apps".as_ptr()); }
        return true;
    }
    if unsafe { umount(b"/usb\0".as_ptr().cast()) } == 0 { return true; }
    let error = io::Error::last_os_error();
    if error.raw_os_error() == Some(22) { return true; }
    eprintln!("Diamond: close system storage: {error}");
    mount_fs("none", "/usb", "ext4", MEDIA_MOUNT_FLAGS | MS_REMOUNT | MS_RDONLY).is_ok()
}

fn request_power_transition(restart: bool, clean: bool, splash: Option<&Splash>) -> ! {
    if !clean {
        // Give the kernel a bounded chance to sync and remount if a service
        // could not finish or a filesystem was still busy.
        for trigger in ["s", "u"] {
            thread::spawn(move || { let _ = fs::write("/proc/sysrq-trigger", trigger); });
            thread::sleep(Duration::from_secs(3));
        }
    }
    if restart {
        // If a kernel device shutdown callback hangs, use an emergency restart.
        thread::spawn(move || {
            thread::sleep(Duration::from_secs(if clean { 8 } else { 20 }));
            eprintln!("Diamond: kernel restart stalled; emergency restart (clean={clean})");
            let _ = fs::write("/proc/sysrq-trigger", "b");
        });
    }
    if let Some(splash) = splash {
        if !restart && power_key_pressed() == Some(true) {
            splash.update(8, "RELEASE POWER BUTTON");
        }
    }
    unsafe { reboot(if restart { 0x01234567 } else { 0x4321fedc }); }
    eprintln!("Diamond: power transition syscall: {}", io::Error::last_os_error());
    loop { thread::sleep(Duration::from_secs(1)); }
}

#[cfg(target_os = "linux")]
const RUNTIME_SWAP: &str = "/run/diamond-userdata/diamond/runtime.swap";

#[cfg(target_os = "linux")]
#[path = "../../../../common/diamond-ui/zram.rs"]
mod zram;
#[cfg(target_os = "linux")]
use zram::swap_header;

#[cfg(target_os = "linux")]
fn runtime_swap_active() -> io::Result<bool> {
    Ok(fs::read_to_string("/proc/swaps")?.lines().any(|l| l.split_whitespace().next() == Some(RUNTIME_SWAP)))
}

#[cfg(target_os = "linux")]
fn start_runtime_swap() -> io::Result<()> {
    const MIB: u64 = 1024 * 1024;
    if runtime_swap_active()? { return Ok(()); }
    let path = Path::new(RUNTIME_SWAP);
    let dir = path.parent().unwrap();
    if !dir.is_dir() || mounted_source("/run/diamond-userdata").is_none() ||
        !fs::read_to_string("/run/diamond-preferences-volume").is_ok_and(|s| s.trim()=="userdata") {
        return Err(io::Error::other("Internal userdata is unavailable"));
    }
    if !path.try_exists()? {
        let free = available_bytes(c"/run/diamond-userdata")?;
        let mib = (free.saturating_sub(256 * MIB) / MIB).min(3072);
        if mib < 64 { return Ok(()); }
        let size = mib * MIB;
        let tmp = dir.join(".runtime.swap.tmp");
        // The private build file can be left over after a power cut.
        if let Err(e) = fs::remove_file(&tmp) {
            if e.kind() != io::ErrorKind::NotFound { return Err(e); }
        }
        let f = fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp)?;
        let build = (|| {
            let mut offset = 0;
            while offset < size {
                check_power_transition()?;
                let len = (size - offset).min(16 * MIB);
                let err = unsafe { posix_fallocate(f.as_raw_fd(), offset as i64, len as i64) };
                if err != 0 { return Err(io::Error::from_raw_os_error(err)); }
                offset += len;
            }
            f.write_all_at(&swap_header(size), 0)?;
            f.sync_all()?;
            // Publish only a complete file. Never replace an existing allocation.
            fs::hard_link(&tmp, path)
        })();
        fs::remove_file(tmp)?;
        build?;
        fs::File::open(dir)?.sync_all()?;
    }
    let meta = fs::symlink_metadata(path)?;
    use std::os::unix::fs::MetadataExt;
    if !meta.is_file() || meta.uid()!=0 || meta.mode() & 0o077 != 0 || meta.len() < 64*MIB || meta.len() > 3072*MIB {
        return Err(io::Error::other("Invalid private runtime swap file"));
    }
    check_power_transition()?;
    if unsafe { swapon(c"/run/diamond-userdata/diamond/runtime.swap".as_ptr(), 0x8000 | 10) } != 0 {
        return Err(io::Error::last_os_error());
    }
    eprintln!("Diamond: internal userdata swap online ({} MiB)", meta.len()/MIB);
    Ok(())
}

fn main() {
    if std::process::id() == 1 { init_supervisor::supervise(); }
    let task = std::env::args_os().nth(1);
    let media_result = match task.as_ref().and_then(|arg| arg.to_str()) {
        Some("--format-sd") => Some(emmc_library::format_from_args()),
        Some("--prepare-sd-library") => Some(emmc_library::public_image().map(|_| ())),
        _ => None,
    };
    if let Some(result) = media_result {
        if let Err(error) = result {
            eprintln!("Diamond SD: {error}");
            std::process::exit(1);
        }
        return;
    }
    let recovering_runtime = std::env::args_os().nth(1).is_some_and(|arg| arg == "--recover-runtime");
    let started = std::time::Instant::now();
    for (source, target, kind) in [("devtmpfs", "/dev", "devtmpfs"), ("proc", "/proc", "proc"), ("sysfs", "/sys", "sysfs")] {
        if recovering_runtime && mounted_source(target).is_some() { continue; }
        if let Err(error) = mount_fs(source, target, kind, 0) { eprintln!("Diamond: mount {target}: {error}"); }
    }
    let _ = fs::write("/proc/sys/kernel/print-fatal-signals", "1");
    // The kernel may have entered the initramfs before /dev/console existed.
    if let Ok(console) = fs::OpenOptions::new().read(true).write(true).open("/dev/ttyS0")
        .or_else(|_| fs::OpenOptions::new().read(true).write(true).open("/dev/null")) {
        for fd in 0..=2 { unsafe { dup2(console.as_raw_fd(), fd); } }
        // Preserve standard descriptors if open() itself allocated one of them.
        if console.as_raw_fd() <= 2 { std::mem::forget(console); }
    }
    std::panic::set_hook(Box::new(|info| {
        let message = format!("Diamond init panic: {info}\n");
        eprint!("{message}");
        let _ = fs::write("/dev/kmsg", format!("<2>{message}"));
        let _ = persist_log(layout::path("/usb/config/init-crash.log", "/usb/init-crash.log"), message.as_bytes());
        std::process::exit(101);
    }));
    // Only this subtree propagates into the browser. The root-owned empty
    // downloads directory becomes writable when the real FAT volume mounts.
    if !recovering_runtime || mounted_source(BROWSER_VOLUMES).is_none() {
    if let Err(error) = fs::create_dir_all(BROWSER_DOWNLOADS)
        .and_then(|_| mount_fs(BROWSER_VOLUMES, BROWSER_VOLUMES, "none", MS_BIND))
        .and_then(|_| mount_fs("none", BROWSER_VOLUMES, "none", 1 << 20)) { // MS_SHARED
        eprintln!("Diamond: browser volume propagation: {error}");
    }
    }
    if mounted_source("/sys/fs/pstore").is_none() { let _ = mount_fs("pstore", "/sys/fs/pstore", "pstore", 0); }
    // The supervisor only receives the terminating signal. Have the kernel
    // also log ARM PC/LR and registers while the faulting task still exists.
    let _ = fs::write("/proc/sys/kernel/print-fatal-signals", "1");
    if mounted_source("/sys/kernel/debug").is_none() { let _ = mount_fs("debugfs", "/sys/kernel/debug", "debugfs", MEDIA_MOUNT_FLAGS | 8); }
    let mut kernel_crash = KernelCrashLog::read();
    if let Some(language) = diamond_j36::localization::boot_language() {
        diamond_j36::localization::set(language);
    }
    let mut splash = Some(Splash::boot(kernel_splash_state().unwrap_or((BOOT_SPLASH_STYLE, 0))));
    // Preserve PMIC as the first hardware probe. The framebuffer worker only
    // accesses the existing scanout and runs concurrently with module loading.
    eprintln!("Diamond: initializing power");
    if let Err(error) = load_modules("/boot-power-modules", true) {
        eprintln!("Diamond: early power module: {error}");
    }
    let all_boot_cpus = boot_option("diamond.smp=staged");
    if all_boot_cpus {
        thread::spawn(|| {
            // A restarted runtime can inherit a transient power-transition marker.
            while shutting_down() || activate_boot_cpus(false) {
                thread::sleep(Duration::from_secs(2));
            }
        });
    }
    if let Err(error) = clock::restore() { eprintln!("Diamond: RTC: {error}"); }
    if let Some(language) = diamond_j36::localization::device_language().ok().flatten()
        .or_else(diamond_j36::localization::boot_language) {
        diamond_j36::localization::set(language);
    }
    if let Err(error) = load_modules("/boot-input-modules", true) {
        eprintln!("Diamond: early input modules: {error}");
    }
    // Boot-key recovery is synchronous and finishes before updates, writable
    // userdata, removable media, gadget workers or applications can start.
    match boot_download::check(recovering_runtime, |text| {
        eprintln!("Diamond: {text}");
        if let Some(animation) = &splash { animation.update(7, text); }
    }) {
        Ok(true) => if let Err(error) = boot_download::request_brom() {
            eprintln!("Diamond: BROM boot shortcut: {error}");
        },
        Ok(false) => {},
        Err(error) => eprintln!("Diamond: boot-key check unavailable: {error}"),
    }
    if let Some(animation) = &splash { animation.update(7, "CHECKING STORAGE"); }
    for field in ["possible", "present", "online"] {
        let path = format!("/sys/devices/system/cpu/{field}");
        eprintln!("Diamond: CPUs {field}: {}", fs::read_to_string(path).unwrap_or_else(|_| "unknown".into()).trim());
    }
    if !recovering_runtime {
        update::boot(&mut splash);
        if let Err(error) = update::removable(splash.as_ref()) {
            eprintln!("Diamond: removable update unavailable: {error}");
        }
    }
    // The embedded dashboard can run without ever mounting apps media.
    // Activate RAM64 before either dashboard starts, including on recovery.
    #[cfg(target_os = "linux")]
    if let Err(error) = zram::setup(false) {
        eprintln!("Diamond: compressed swap unavailable: {error}");
    }
    monitor_gadget_connection();
    if let Some(animation) = &splash { animation.update(7, "CHECKING STORAGE"); }
    eprintln!("Diamond: base modules ready after {:?}; CPUs online: {}", started.elapsed(),
        fs::read_to_string("/sys/devices/system/cpu/online").unwrap_or_else(|_| "unknown".into()).trim());

    let mut peripheral = boot_option("diamond.usb=peripheral");
    let boot_only = boot_option("diamond.boot_only=1");
    let legacy_media = boot_option("diamond.legacy_media=on");
    if !boot_only && legacy_media { println!("Diamond: insert the J36 dashboard media"); }
    loop {
        let mut animation = Some(splash.take().unwrap_or_else(Splash::start));
        let mut flash_dashboard: Option<std::process::Child> = None;
        let mut next_flash_attempt = std::time::Instant::now()
            + embedded_dashboard_delay(boot_only, legacy_media);
        let mut flash_started = false;
        let mut flash_preferences = None;
        let flash_stop = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let mut flash_usb = None;
        let mut flash_sd: Option<thread::JoinHandle<()>> = None;
        let mut previous = String::new();
        let mut next_boot_host_attempt = std::time::Instant::now() + Duration::from_secs(5);
        let scan_started = std::time::Instant::now();
        let (media, device_name) = loop {
            if let Some(child) = flash_dashboard.as_mut() {
                if animation.is_some() && Path::new("/dashboard-ready").exists() { drop(animation.take()); }
                if let Ok(Some(status)) = child.try_wait() {
                    if matches!(status.code(), Some(72 | 73)) {
                        let _ = fs::write("/power-transition", "1");
                        flash_stop.store(true, std::sync::atomic::Ordering::Release);
                        if let Some(worker) = flash_sd.take() { let _ = worker.join(); }
                        request_power_transition(status.code() == Some(73), false, None);
                    }
                    eprintln!("Diamond: embedded dashboard exited {status}; retrying");
                    flash_dashboard = None;
                    let _ = fs::remove_file("/dashboard-ready");
                }
            }
            if shutting_down() && flash_dashboard.is_some() {
                thread::sleep(Duration::from_millis(50));
                continue;
            }
            let pc = if flash_started {
                fs::read_to_string("/storage-mode").map_or(peripheral, |m| m.trim() == "pc")
            } else { peripheral };
            if !boot_only {
                match find_dashboard(legacy_media, pc, kernel_crash.fatal || flash_started, animation.as_ref()) {
                    Ok(media) => break media,
                    Err(error) if error != previous => { eprintln!("Diamond: storage: {error}"); previous = error; }
                    Err(_) => {},
                }
            }
            if flash_dashboard.is_none() && Path::new(layout::DASHBOARD).is_file() &&
                std::time::Instant::now() >= next_flash_attempt {
                if !flash_started && flash_preferences.is_none() { flash_preferences = userdata::prepare(false, false); }
                match Command::new(layout::DASHBOARD).current_dir("/")
                    .env("DIAMOND_START_LOCKED", if flash_started || recovering_runtime { "1" } else { "0" })
                    .env("DIAMOND_MEDIA", "FLASH").env("DIAMOND_WIFI_ENABLED", "0").spawn() {
                    Ok(child) => {
                        eprintln!("Diamond: embedded dashboard launch after {:?}", started.elapsed());
                        flash_dashboard = Some(child);
                        flash_started = true;
                        // Flash diagnostics own USB. Give the local SD library
                        // its own worker even when no apps volume is available.
                        // Legacy boot still needs exclusive access to its SD.
                        if flash_sd.is_none() && !legacy_media {
                            flash_sd = Some(thread::spawn(|| emmc_library::serve(None)));
                        }
                        if flash_usb.is_none() {
                            let stop = flash_stop.clone();
                            flash_usb = Some(thread::spawn(move || flash_usb_session(stop)));
                        }
                    }
                    Err(error) => eprintln!("Diamond: flash dashboard: {error}"),
                }
                next_flash_attempt = std::time::Instant::now() + Duration::from_secs(2);
            }
            // Prefer the built-in SD controller. USB is needed here only when
            // no usable SD installation has appeared.
            // The SD host can enumerate slowly on a freshly flashed card.
            // Do not power up the OTG controller while the preferred boot
            // medium is still coming online. USB-only boots retain a fallback.
            let sd_grace = if peripheral { 30 } else { 5 };
            if !flash_started && scan_started.elapsed() >= Duration::from_secs(sd_grace)
                && std::time::Instant::now() >= next_boot_host_attempt {
                next_boot_host_attempt = std::time::Instant::now() + Duration::from_secs(3);
                match usb_host_requested() {
                    Ok(true) if !usb_storage_ready() => {
                        if let Some(a) = &animation { a.update(7, "INITIALIZING USB"); }
                        match switch_usb(UsbRole::Host) {
                            Ok(()) => { peripheral = false; if let Some(a) = &animation { a.update(7, "CHECKING EXTERNAL STORAGE"); } }
                            Err(error) if error.kind() == io::ErrorKind::WouldBlock => {},
                            Err(error) => eprintln!("Diamond: USB boot modules: {error}"),
                        }
                    }
                    Ok(false) if usb_host_ready() => { let _ = park_usb_controller(); }
                    Ok(_) => {},
                    Err(error) => eprintln!("Diamond: USB cable detection: {error}"),
                }
            }
            thread::sleep(Duration::from_millis(if flash_started { 500 } else if scan_started.elapsed() < Duration::from_secs(30) { 50 } else { 250 }));
        };
        flash_stop.store(true, std::sync::atomic::Ordering::Release);
        if let Some(worker) = flash_sd {
            let _ = fs::write("/storage-cancel", "1");
            let _ = worker.join();
            let _ = fs::remove_file("/storage-cancel");
        }
        if let Some(mut child) = flash_dashboard {
            if shutting_down() {
                let restart = child.wait().is_ok_and(|s| s.code() == Some(73));
                request_power_transition(restart, userdata::close(), None);
            }
            let _ = child.kill();
            let _ = child.wait();
            let _ = fs::remove_file("/dashboard-ready");
            if animation.is_none() { animation = Some(Splash::start()); }
        }
        let flash_cable = flash_usb.and_then(|worker| {
            let _ = fs::write("/storage-cancel", "1");
            let selected = worker.join().ok();
            let _ = fs::remove_file("/storage-cancel");
            selected
        });
        drop(flash_preferences);
        if diamond_j36::localization::device_language().ok().flatten().is_none()
            && diamond_j36::localization::boot_language().is_none() {
        if let Ok(settings) = fs::read_to_string(layout::settings()) {
            if let Some(language) = settings.lines().find_map(|line| line.strip_prefix("language=").and_then(diamond_j36::localization::parse)) {
                diamond_j36::localization::set(language);
                if let Err(error) = diamond_j36::localization::save_device_language(language) {
                    eprintln!("Diamond: migrate device language: {error}");
                }
            }
        }
        }
        if let Some(a) = &animation { a.update(8, "OPENING DASHBOARD"); }
        eprintln!("Diamond: opening system volume after {:?}", started.elapsed());
        let mut writable = mounted_source(userdata::APPS_MOUNT).is_none()
            && mount_fs("none", "/usb", "ext4", MEDIA_MOUNT_FLAGS | MS_REMOUNT)
            .map_err(|error| eprintln!("Diamond: settings storage: {error}")).is_ok();
        let mut warm_recovery = false;
        if writable {
            if let Err(error) = warm_boot::invalidate() {
                eprintln!("Diamond: invalidate warm boot: {error}; starting storage recovery");
                if let Err(error) = mount_fs("none", "/usb", "ext4", MEDIA_MOUNT_FLAGS | MS_REMOUNT | MS_RDONLY) {
                    eprintln!("Diamond: remount recovery media read-only: {error}");
                }
                writable = false;
                warm_recovery = true;
            }
        }
        if writable {
            kernel_crash.archive();
            let _ = fs::remove_file(reboot_marker());
            if media == "SD" && mounted_source(layout::SD_ROOT).is_none() {
                let store=fs::create_dir_all(layout::SD_ROOT)
                    .and_then(|_| mount_fs("/usb", layout::SD_ROOT, "none", MS_BIND))
                    .and_then(|_| emmc_library::prepare_deploy_store());
                if let Err(e)=store { eprintln!("Diamond: SD deployment store: {e}"); }
            }
        }
        let mut preferences_retry = userdata::prepare(true, media == "eMMC" && writable);
        let _ = fs::write("/sys/module/firmware_class/parameters/path", "/usb/system/firmware");
        let mut local_share = if recovering_runtime {
            mounted_source("/share").filter(|p| p.starts_with("/dev/loop"))
                .and_then(|p| fs::OpenOptions::new().read(true).write(true).open(p).ok())
        } else { None };
        let live_export = recovering_runtime && matches!(media, "SD" | "eMMC") && active_gadget().is_some()
            && gadget_lun().and_then(fs::read_to_string).is_ok_and(|s| s.trim() == share_path());
        let live_debug = live_export && Path::new(layout::DEBUG_SELECTED).exists();
        if local_share.is_some() { let _ = fs::write("/storage-local", "1"); }
        let boot_pending = layout::path("/usb/config/boot-pending", "/usb/diamond.boot-pending");
        let recovered_panic = std::mem::take(&mut kernel_crash.fatal);
        let interrupted_startup = (recovering_runtime || Path::new(boot_pending).exists())
            && !Path::new("/first-media-dashboard-frame").exists();
        let recovery = warm_recovery || ((recovered_panic || interrupted_startup) && !boot_option("diamond.recovery=retry"));
        if recovering_runtime {
            if let Ok(fault) = fs::read(init_supervisor::FAULT) {
                let _ = persist_log(layout::path("/usb/config/init-crash.log", "/usb/init-crash.log"), &fault);
            }
        }
        if recovery {
            let reason = if recovered_panic { "Previous kernel panic" } else if warm_recovery { "Warm boot invalidation failed" } else { "Previous Dashboard startup interrupted" };
            let _ = fs::write("/run/diamond-recovery-reason", reason);
        } else {
            let _ = fs::remove_file("/run/diamond-recovery-reason");
        }
        // Consume an interrupted-boot marker once. Recovery is a single boot.
        if recovery && writable {
            let _ = fs::remove_file(boot_pending);
            if let Ok(dir) = fs::File::open(Path::new(boot_pending).parent().unwrap()) {
                let _ = dir.sync_all();
            }
        }
        let tracked_boot = writable && !recovery && (|| -> io::Result<()> {
            fs::write(boot_pending, "boot initialization pending\n")?;
            fs::File::open(boot_pending)?.sync_all()?;
            fs::File::open(Path::new(boot_pending).parent().unwrap())?.sync_all()
        })().map_err(|error| eprintln!("Diamond: boot recovery marker: {error}")).is_ok();
        if recovery { eprintln!("Diamond: interrupted boot; recovery mode enabled"); }
        // Normal boots request Lima, including the first boot after an update.
        let gpu_requested = dashboard_gpu_allowed(recovery, &fs::read_to_string("/proc/cmdline").unwrap_or_default());
        let wifi_enabled = !recovery && !boot_option("diamond.wifi=off");
        for marker in ["/dashboard-ready", "/setup-complete", "/audio-ready", "/usb-hardware-ready", "/storage-notice", "/storage-notice-seen", "/storage-error", "/storage-done", "/storage-prepared", "/storage-local", "/storage-exported", "/storage-cancel", layout::MODE_REQUEST, layout::DEBUG_SELECTED, "/storage-mode", "/power-transition", "/app-cpu-request", diamond_j36::USB_HOST_STATUS, diamond_j36::USB_PC_STATUS] {
            if marker == layout::MODE_REQUEST && flash_started && matches!(media, "SD" | "eMMC") { continue; }
            if (marker == "/storage-exported" && live_export) || (marker == "/storage-local" && local_share.is_some()) { continue; }
            let _ = fs::remove_file(marker);
        }
        let (mut cable, flash_selection) = flash_cable.unwrap_or_else(|| (PoweredCable::new(), None));
        cable.changing_descriptors();
        let flash_selection=flash_selection.filter(|_| matches!(media, "SD" | "eMMC") && cable.attached);
        let mut restore_debug=matches!(media, "SD" | "eMMC");
        let mut debug_enabled=flash_selection.map_or_else(||Path::new(layout::debug_marker()).exists() || live_debug,|(_,d)|d);
        let mut session=if matches!(media, "SD" | "eMMC") && cable.attached {
            flash_selection.map_or_else(||if live_export {StorageSession::select(true,debug_enabled)} else {StorageSession::Standard},|(s,_)|s)
        } else if live_export { StorageSession::select(true,debug_enabled) } else { StorageSession::Standard };
        peripheral=session!=StorageSession::Standard;
        #[cfg(target_os = "linux")]
        let disk_swap = matches!(media, "SD" | "eMMC") && !warm_recovery;
        let mut peripherals = Some(thread::spawn(move || thread::scope(|scope| {
            if wifi_enabled { scope.spawn(wifi_hardware); }
            let _ = fs::write("/usb-hardware-ready", "1");
            // Leave audio, backlight, and GPU initialization after first paint.
            while !Path::new("/dashboard-ready").exists() {
                if shutting_down() { return; }
                thread::sleep(Duration::from_millis(100));
            }
            if shutting_down() { return; }
            if let Err(error) = load_modules("/usb/system/modules", true) {
                eprintln!("Diamond: dashboard audio and backlight modules: {error}");
            }
            if Path::new("/dev/snd/controlC0").exists() || Path::new("/sys/class/backlight/j36-backlight").exists() {
                let _ = fs::write("/audio-ready", "1");
            }
            eprintln!("Diamond: dashboard audio and backlight stage after {:?}", started.elapsed());
            #[cfg(target_os = "linux")]
            if disk_swap {
                scope.spawn(move || {
                    while !Path::new(layout::PREFS_READY).exists() {
                        if shutting_down() { return; }
                        thread::sleep(Duration::from_millis(200));
                    }
                    if let Err(error) = start_runtime_swap() {
                        eprintln!("Diamond: internal userdata swap unavailable: {error}");
                    }
                });
            }
            optional_hardware(gpu_requested);
        })));
        if !all_boot_cpus {
            thread::spawn(move || {
                while !shutting_down() {
                    if Path::new("/dashboard-ready").exists() && !activate_boot_cpus(recovery) { break; }
                    thread::sleep(Duration::from_secs(2));
                }
            });
        }
        let mut storage = Some(storage_worker(device_name.clone(), session, local_share.take(), warm_recovery));
        let removable_stop = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let _ = fs::create_dir_all("/storage");
        let _ = std::os::unix::fs::symlink("/share", "/storage/Library");
        let mut removable_worker = None;
        eprintln!("Diamond: dashboard launch after {:?}", started.elapsed());
        let mut dashboard_retries = 0u8;
        let _ = session.publish(&cable);
        let mut requested_mode = None;
        let mut next_debug_save = std::time::Instant::now();
        loop {
            let _ = fs::remove_file("/dashboard-ready");
            let launched = std::time::Instant::now();
            let notice = if recovery { "BOOT RECOVERY" } else if dashboard_retries > 0 { "DASHBOARD RESTARTED" } else { "" };
            let launched_dashboard = Command::new(layout::dashboard()).current_dir("/usb")
                .env("DIAMOND_MEDIA", media)
                .env("DIAMOND_USB_MODE", session.mode_name(&cable))
                // Older dashboards on an independently updated app card
                // accept this legacy hint; it only means a real PC session.
                .env("DIAMOND_PC_MODE", if session.is_pc() { "1" } else { "0" })
                .env("DIAMOND_NOTICE", notice)
                .env("DIAMOND_START_LOCKED", if dashboard_retries > 0 || recovering_runtime { "1" } else { "0" })
                .env("DIAMOND_WIFI_ENABLED", if wifi_enabled { "1" } else { "0" })
                .env("DIAMOND_GPU", if gpu_requested && dashboard_retries == 0 { "1" } else { "0" })
                .env("DIAMOND_BOOT_PENDING", if tracked_boot { boot_pending } else { "" }).spawn();
            let result = match launched_dashboard {
                Ok(mut dashboard) => loop {
                    if animation.is_some() && Path::new("/dashboard-ready").exists() { drop(animation.take()); }
                    // Mode requests are serviced while the dashboard keeps rendering.
                    let mut mode_request = None;
                    let mut retry_export = false;
                    if !shutting_down() && matches!(media, "SD" | "eMMC") {
                        let selected = requested_mode.map_or(session, |(target, _)| target);
                        mode_request=cable.poll(selected, debug_enabled);
                        if let Some(target) = selected.request(&mut debug_enabled, &mut cable) {
                            retry_export = target.is_pc() && target == selected && !Path::new(DEBUG_PREFERENCE_PENDING).exists()
                                && requested_mode.is_none() && !Path::new("/storage-exported").exists();
                            mode_request = Some(target);
                        }
                        if Path::new(DEBUG_PREFERENCE_PENDING).exists() { restore_debug = false; }
                        if Path::new(DEBUG_PREFERENCE_PENDING).exists() && std::time::Instant::now() >= next_debug_save {
                            next_debug_save = std::time::Instant::now() + Duration::from_secs(1);
                            if let Err(error) = save_debug_preference() {
                                eprintln!("Diamond: saving USB debug preference: {error}");
                            }
                        }
                    }
                    if restore_debug && Path::new(layout::PREFS_READY).is_file() && !shutting_down() {
                        restore_debug = false;
                        debug_enabled=Path::new(layout::debug_marker()).exists();
                        let selected = mode_request.or(requested_mode.map(|(target,_)| target)).unwrap_or(session);
                        if matches!(selected, StorageSession::Pc | StorageSession::Debug) {
                            mode_request = Some(StorageSession::select(true, debug_enabled));
                        }
                    }
                    if storage.as_ref().is_some_and(|worker| worker.is_finished()) {
                        local_share = storage.take().unwrap().join().ok().flatten();
                    }
                    if removable_worker.as_ref().is_some_and(|worker: &thread::JoinHandle<()>|worker.is_finished()) {
                        let _=removable_worker.take().unwrap().join();
                    }
                    if let Some(target) = mode_request.filter(|_| !shutting_down()) {
                        let selected = requested_mode.map_or(session, |(target, _)| target);
                        if target.is_pc() && selected.is_pc() && !retry_export {
                            if let Some((pending, _)) = requested_mode.as_mut() { *pending = target; }
                            else { session = target; }
                            let _ = target.publish(&cable);
                        } else if target != selected || retry_export {
                            cable.changing_descriptors();
                            let _ = fs::write("/storage-cancel", "1");
                            removable_stop.store(true, std::sync::atomic::Ordering::Release);
                            let _ = target.publish(&cable);
                            requested_mode = Some((target, Some(std::time::Instant::now() + Duration::from_secs(12))));
                        }
                    }
                    if let Some((target, report_at)) = requested_mode.filter(|_| !shutting_down()) {
                        if storage.is_none() && removable_worker.is_none() {
                            for status in ["/storage-done", "/storage-prepared", "/storage-notice", diamond_j36::USB_HOST_STATUS] {
                                let _ = fs::remove_file(status);
                            }
                            session = target;
                            cable.changing_descriptors();
                            peripheral = session != StorageSession::Standard;
                            eprintln!("Diamond: applying USB mode {}", session.mode_name(&cable));
                            let _ = session.publish(&cable);
                            let _ = fs::remove_file("/storage-cancel");
                            let _ = fs::remove_file("/storage-error");
                            storage = Some(storage_worker(device_name.clone(), session, local_share.take(), warm_recovery));
                            requested_mode = None;
                        } else if report_at.is_some_and(|at| std::time::Instant::now() >= at) {
                            eprintln!("Diamond: USB mode selected; previous storage operations are still closing");
                            requested_mode = Some((target, None));
                        }
                    }
                    if !shutting_down() && !peripheral && requested_mode.is_none() && removable_worker.is_none()
                        && (media == "eMMC" || !Path::new(gadget_marker()).exists())
                        && Path::new("/storage-prepared").exists() && Path::new("/dashboard-ready").exists() {
                        removable_stop.store(false, std::sync::atomic::Ordering::Release);
                        let stop = removable_stop.clone();
                        let boot = device_name.clone();
                        removable_worker = Some(thread::spawn(move || removable_storage(Some(boot), stop, recovery)));
                    }
                    match dashboard.try_wait() {
                        Ok(Some(status)) => break Ok(status),
                        Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                        // Confirm exit before starting a replacement dashboard.
                        Err(_) => break dashboard.wait(),
                        Ok(None) => thread::sleep(Duration::from_millis(50)),
                    }
                },
                Err(error) => Err(error),
            };
            let code = result.as_ref().ok().and_then(|status| status.code());
            match &result {
                Ok(status) => eprintln!("Diamond: dashboard exit {status}; signal {:?}", status.signal()),
                Err(error) => eprintln!("Diamond: dashboard launch failed: {error}"),
            }
            if peripherals.as_ref().is_some_and(|worker| worker.is_finished()) {
                let _ = peripherals.take().unwrap().join();
            }
            if storage.as_ref().is_some_and(|worker| worker.is_finished()) {
                local_share = storage.take().unwrap().join().ok().flatten();
            }
            // Older dashboard builds requested a mode using an exit status.
            if !shutting_down() && matches!(media, "SD" | "eMMC") && matches!(code, Some(70 | 71)) {
                let _ = fs::write("/storage-mode-request", if code == Some(70) { "pc" } else { "standard" });
                continue;
            }
            let crashing = !matches!(code, Some(72 | 73));
            if crashing {
                let crash = format!("Dashboard exit: {result:?}; uptime: {:?}; first frame: {}; storage: prepared={}, ready={}\n",
                    launched.elapsed(), Path::new("/dashboard-ready").exists(),
                    Path::new("/storage-prepared").exists(), Path::new("/storage-done").exists());
                eprint!("{crash}");
                let _ = fs::write("/dev/kmsg", format!("<2>{crash}"));
                if let Err(error) = persist_log(layout::path("/usb/config/dashboard-crash.log", "/usb/dashboard-crash.log"), crash.as_bytes()) {
                    eprintln!("Diamond: archive Dashboard crash: {error}");
                }
                if launched.elapsed() >= Duration::from_secs(60) { dashboard_retries = 0; }
            }
            if let Some(delay) = dashboard_retry_delay(code, shutting_down(), dashboard_retries) {
                dashboard_retries = dashboard_retries.saturating_add(1);
                let _ = fs::remove_file("/app-cpu-request");
                eprintln!("Diamond: relaunching Dashboard on the framebuffer (retry {dashboard_retries})");
                thread::sleep(delay);
                continue;
            }
            let restarting = code == Some(73);
            {
                if let Ok(Some(language)) = diamond_j36::localization::device_language() {
                    diamond_j36::localization::set(language);
                }
                let power_splash = Splash::titled(if restarting { "RESTARTING" } else { "SHUTTING DOWN" });
                power_splash.update(5, "STOPPING SERVICES");
                let _ = fs::write("/power-transition", "1");
                drop(preferences_retry.take());
                removable_stop.store(true, std::sync::atomic::Ordering::Release);
                // Workers finish the current journaled step, then observe cancellation.
                let deadline = std::time::Instant::now() + Duration::from_secs(15);
                while storage.as_ref().is_some_and(|w| !w.is_finished())
                    || peripherals.as_ref().is_some_and(|w| !w.is_finished())
                    || removable_worker.as_ref().is_some_and(|worker| !worker.is_finished()) {
                    if std::time::Instant::now() >= deadline { break; }
                    thread::sleep(Duration::from_millis(50));
                }
                if storage.as_ref().is_some_and(|w| !w.is_finished())
                    || peripherals.as_ref().is_some_and(|w| !w.is_finished())
                    || removable_worker.as_ref().is_some_and(|worker| !worker.is_finished()) {
                    // Do not unmount a filesystem under a live worker. Request
                    // normal kernel shutdown/restart with a timed emergency fallback.
                    eprintln!("Diamond: service shutdown timed out");
                    power_splash.update(8, "REQUESTING KERNEL POWER TRANSITION");
                    request_power_transition(restarting, false, Some(&power_splash));
                }
                if let Some(worker) = storage.take() { local_share = worker.join().ok().flatten(); }
                if let Some(worker) = peripherals.take() { let _ = worker.join(); }
                if let Some(worker) = removable_worker.take() { let _ = worker.join(); }
                if Path::new("/storage-exported").exists() {
                    power_splash.update(6, "DISCONNECTING STORAGE");
                }
                let (tx, rx) = std::sync::mpsc::channel();
                let mut share = local_share.take();
                let warm = !Path::new(layout::PREFS).join(layout::RESET_REQUEST).exists() && !crashing && media == "SD" && !recovery && warm_boot::requested(&device_name);
                let boot_from_usb = media == "USB";
                let progress = power_splash.state.clone();
                let shutdown_worker = thread::spawn(move || {
                    // Normal power requests clear the boot-recovery marker.
                    // The separate export journal still guards host writes.
                    if !crashing && fs::remove_file(boot_pending).is_ok() {
                        let _ = fs::File::open(Path::new(boot_pending).parent().unwrap()).and_then(|dir| dir.sync_all());
                    }
                    let mut clean = true;
                    if active_gadget().is_some() || Path::new(gadget_marker()).exists() {
                        if let Err(error) = stop_share() {
                            eprintln!("Diamond: gadget shutdown: {error}");
                            clean = false;
                        }
                    }
                    if let Err(error) = detach_share(&mut share) {
                        eprintln!("Diamond: share shutdown: {error}");
                        clean = false;
                    }
                    if !clean {
                        let _ = tx.send(false);
                        return;
                    }
                    if restarting {
                        if let Err(error) = persist_reboot_request() { eprintln!("Diamond: restart marker: {error}"); }
                    }
                    *progress.lock().unwrap() = (7, "SAVING STORAGE".into());
                    #[cfg(target_os = "linux")]
                    if runtime_swap_active().unwrap_or(false) && unsafe { swapoff(c"/run/diamond-userdata/diamond/runtime.swap".as_ptr()) } != 0 {
                        eprintln!("Diamond: internal userdata swap shutdown: {}", io::Error::last_os_error());
                        let _ = tx.send(false);
                        return;
                    }
                    if !userdata::close() { let _ = tx.send(false); return; }
                    if warm { unsafe { sync(); } }
                    else { clean = close_system_storage(); }
                    if clean && !boot_from_usb {
                        *progress.lock().unwrap() = (8, "DISCONNECTING STORAGE".into());
                        if let Err(error) = unbind_usb() {
                            eprintln!("Diamond: USB controller shutdown: {error}");
                            clean = false;
                        }
                    }
                    let _ = tx.send(clean);
                });
                let clean = match rx.recv_timeout(Duration::from_secs(15)) {
                    Ok(clean) => clean,
                    Err(error) => {
                        eprintln!("Diamond: storage shutdown: {error}");
                        power_splash.update(8, "REQUESTING KERNEL POWER TRANSITION");
                        request_power_transition(restarting, false, Some(&power_splash));
                    }
                };
                let mut clean = clean && shutdown_worker.join().is_ok();
                if warm && clean {
                    power_splash.update(7, "SAVING SYSTEM");
                    match warm_boot::hibernate(&device_name, restarting) {
                        Ok(()) => {
                            drop(power_splash);
                            emmc_library::reset_card_baseline();
                            // Recheck the actual cable before restoring a saved
                            // mode. Never replay a pending request from the snapshot.
                            for marker in [layout::USB_ATTACHMENT, layout::USB_SEEN, layout::MODE_REQUEST] {
                                let _ = fs::remove_file(marker);
                            }
                            let _ = fs::remove_file("/power-transition");
                            break;
                        }
                        Err(error) => eprintln!("Diamond: warm boot unavailable: {error}"),
                    }
                    clean = close_system_storage();
                }
                power_splash.update(8, "REQUESTING KERNEL POWER TRANSITION");
                request_power_transition(restarting, clean, Some(&power_splash));
            }
        }
        removable_stop.store(true, std::sync::atomic::Ordering::Release);
        if let Some(worker) = removable_worker.take() { let _ = worker.join(); }
        if let Some(worker) = peripherals.take() { let _ = worker.join(); }
        if let Some(worker) = storage.take() { local_share = worker.join().ok().flatten(); }
        let _ = detach_share(&mut local_share);
        unsafe {
            while waitpid(-1, std::ptr::null_mut(), 1) > 0 {}
            umount(b"/usb\0".as_ptr().cast());
        }
        thread::sleep(Duration::from_secs(2));
    }
}
