// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Synchronous boot-ROM shortcut, before update/storage/application startup.
//! Only the two native J36 input devices are accepted. USB controllers and
//! keyboards cannot request this boot transition.

#[path = "boot_keys.rs"]
mod boot_keys;
use boot_keys::{Action, Chord, Keys};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    os::{fd::AsRawFd, raw::{c_int, c_long, c_ulong}, unix::fs::{FileTypeExt, MetadataExt, OpenOptionsExt}},
    path::{Path, PathBuf},
    thread,
    time::{Duration, Instant},
};

const READY: &str = "/sys/kernel/j36_brom/ready";
const READY_ABI: &str = "mt6592-boot-misc-v1\n";
const KEY_BYTES: usize = 96;
const VOL_DOWN: usize = 114;
const VOL_UP: usize = 115;
const O_NONBLOCK: i32 = 0x800;
const O_NOFOLLOW: i32 = 0x20000;
// The built-in keypad publishes its first scan asynchronously. Allow for
// debounce and several 5 ms scans, even when evdev is already registered.
const INPUT_SETTLE_MS: u32 = 100;

extern "C" { fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int; }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind { System, Gamepad }

fn native_kind(name: &[u8], phys: &[u8], id: [u16; 4]) -> Option<Kind> {
    match (name, phys, id) {
        (b"J36 Ultra system keys", b"j36/system-keys", [0x19, 0, 0, 0]) => Some(Kind::System),
        (b"J36 Ultra built-in gamepad", b"j36/input0", [0x19, 0x2454, 0x6500, 1]) => Some(Kind::Gamepad),
        _ => None,
    }
}

fn has_compatible(bytes: &[u8], expected: &[u8]) -> bool {
    bytes.split(|b| *b == 0).any(|part| part == expected)
}

fn kernel_ready() -> bool {
    fs::read("/proc/device-tree/compatible").is_ok_and(|b| has_compatible(&b, b"j36,j36-ultra"))
        && fs::read_to_string(READY).is_ok_and(|s| s == READY_ABI)
}

fn bit(keys: &[u8; KEY_BYTES], code: usize) -> bool { keys[code / 8] & (1 << (code % 8)) != 0 }

fn key_sample(system: &[u8; KEY_BYTES], gamepad: &[u8; KEY_BYTES]) -> Keys {
    let other = (0..KEY_BYTES * 8).any(|code| code != VOL_UP && code != VOL_DOWN && bit(system, code))
        || gamepad.iter().any(|byte| *byte != 0);
    Keys { volume_up: bit(system, VOL_UP), volume_down: bit(system, VOL_DOWN), other }
}

fn event_name(name: &str) -> bool {
    name.strip_prefix("event").is_some_and(|digits| !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()))
}

fn platform_input(path: &Path) -> bool {
    // The kernel-created ancestry, not a udev label, binds this to the board
    // driver. A USB/uinput node with copied visible names is still excluded.
    let Ok(device) = path.canonicalize() else { return false; };
    device.ancestors().take(8).any(|parent| {
        parent.join("driver").canonicalize().is_ok_and(|driver| driver.file_name().is_some_and(|n| n == "j36-mt6592-input"))
            && fs::read(parent.join("of_node/compatible")).is_ok_and(|b| has_compatible(&b, b"j36,j36-ultra-input"))
    })
}

fn sysfs_device_number(text: &str) -> Option<u64> {
    let (major, minor) = text.trim().split_once(':')?;
    let major: u64 = major.parse().ok()?;
    let minor: u64 = minor.parse().ok()?;
    if major != 13 || minor > 0xfffff { return None; }
    Some((major & 0xfff) << 8 | (minor & 0xff) | ((minor & !0xff) << 12))
}

struct Device { file: File, kind: Kind, held: [u8; KEY_BYTES] }

impl Device {
    fn open(path: &Path, sysfs: &Path) -> io::Result<Option<Self>> {
        if !platform_input(&sysfs.join("device")) { return Ok(None); }
        let file = OpenOptions::new().read(true).custom_flags(O_NONBLOCK | O_NOFOLLOW).open(path)?;
        let metadata = file.metadata()?;
        let sysdev = sysfs_device_number(&fs::read_to_string(sysfs.join("dev"))?);
        if !metadata.file_type().is_char_device() || sysdev != Some(metadata.rdev()) {
            return Err(io::Error::other("onboard input node/device identity mismatch"));
        }
        let mut name = [0u8; 128];
        let mut phys = [0u8; 128];
        let mut id = [0u16; 4];
        let fd = file.as_raw_fd();
        if unsafe { ioctl(fd, 0x8080_4506, name.as_mut_ptr()) } < 0
            || unsafe { ioctl(fd, 0x8080_4507, phys.as_mut_ptr()) } < 0
            || unsafe { ioctl(fd, 0x8008_4502, id.as_mut_ptr()) } < 0 {
            return Err(io::Error::last_os_error());
        }
        let name = name.split(|b| *b == 0).next().unwrap_or_default();
        let phys = phys.split(|b| *b == 0).next().unwrap_or_default();
        let Some(kind) = native_kind(name, phys, id) else { return Ok(None); };
        let mut device = Self { file, kind, held: [0; KEY_BYTES] };
        // Seed the actual current state once. EVIOCGKEY flushes this client's
        // queued EV_KEY events; doing it every poll can hide intervening edges.
        device.held = device.keys()?;
        Ok(Some(device))
    }

    fn keys(&self) -> io::Result<[u8; KEY_BYTES]> {
        let mut keys = [0u8; KEY_BYTES];
        if unsafe { ioctl(self.file.as_raw_fd(), 0x8060_4518, keys.as_mut_ptr()) } < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(keys)
    }

    fn drain(&mut self) -> io::Result<bool> {
        let mut bytes = [0u8; 16 * std::mem::size_of::<InputEvent>()];
        let mut changed = false;
        for _ in 0..16 {
            match self.file.read(&mut bytes) {
                Ok(0) => return Err(io::Error::other("onboard input disappeared")),
                Ok(count) => changed |= inspect_events(&bytes[..count], self.kind, &mut self.held)?,
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => return Ok(changed),
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                Err(error) => return Err(error),
            }
        }
        Err(io::Error::other("onboard input queue did not settle"))
    }
}

#[derive(Clone, Copy)]
#[repr(C)]
struct InputEvent { seconds: c_long, micros: c_long, kind: u16, code: u16, value: i32 }

fn inspect_events(bytes: &[u8], kind: Kind, held: &mut [u8; KEY_BYTES]) -> io::Result<bool> {
    if bytes.len() % std::mem::size_of::<InputEvent>() != 0 {
        return Err(io::Error::other("partial onboard input event"));
    }
    let mut changed = false;
    for bytes in bytes.chunks_exact(std::mem::size_of::<InputEvent>()) {
        let event = unsafe { std::ptr::read_unaligned(bytes.as_ptr().cast::<InputEvent>()) };
        if event.kind == 0 && event.code == 3 {
            return Err(io::Error::other("onboard input lost events (SYN_DROPPED)"));
        }
        if event.kind == 1 {
            if !(0..=2).contains(&event.value) { return Err(io::Error::other("invalid onboard key state")); }
            let code = usize::from(event.code);
            if code >= KEY_BYTES * 8 { return Err(io::Error::other("onboard key code exceeds state bitmap")); }
            if event.value == 2 { continue; } // Auto-repeat is not a physical edge.
            let volume = kind == Kind::System && matches!(code, VOL_UP | VOL_DOWN);
            if !volume && event.value == 1 {
                return Err(io::Error::other("another onboard key interrupted the boot shortcut"));
            }
            if event.value == 1 { held[code / 8] |= 1 << (code % 8); }
            else { held[code / 8] &= !(1 << (code % 8)); }
            changed |= volume;
        }
    }
    Ok(changed)
}

struct Inputs { system: Device, gamepad: Device }

impl Inputs {
    fn discover() -> io::Result<Option<Self>> {
        let mut system = None;
        let mut gamepad = None;
        let entries = match fs::read_dir("/dev/input") {
            Ok(entries) => entries,
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(error),
        };
        let mut paths = Vec::<PathBuf>::new();
        for entry in entries.take(256) {
            let entry = entry?;
            if entry.file_name().to_str().is_some_and(event_name) { paths.push(entry.path()); }
        }
        paths.sort();
        for path in paths {
            let sysfs = Path::new("/sys/class/input").join(path.file_name().unwrap());
            let Some(device) = Device::open(&path, &sysfs)? else { continue; };
            let slot = match device.kind { Kind::System => &mut system, Kind::Gamepad => &mut gamepad };
            if slot.replace(device).is_some() { return Err(io::Error::other("ambiguous onboard input devices")); }
        }
        Ok(match (system, gamepad) { (Some(system), Some(gamepad)) => Some(Self { system, gamepad }), _ => None })
    }

    fn sample(&mut self, chord: &mut Chord) -> io::Result<Keys> {
        if self.system.drain()? { chord.interrupt_keys(); }
        self.gamepad.drain()?;
        Ok(key_sample(&self.system.held, &self.gamepad.held))
    }
}

// Like LK, look for keys held at startup. Only a real chord needs the longer
// hold/release timers. Missing devices must not stall a normal boot either.
fn startup_action(chord: &mut Chord, now: u32, keys: Option<Keys>) -> Action {
    let action = keys.map_or(Action::Wait, |keys| chord.sample(now, keys));
    if action == Action::Wait && now >= INPUT_SETTLE_MS {
        chord.cancel();
        return Action::Done;
    }
    action
}

/// Called once before update::boot, gadget workers and userdata preparation.
/// Returns true only after the complete held/released sequence. Callers must
/// not defer the reset to an asynchronous worker after runtime startup.
pub fn check(recovering_runtime: bool, mut status: impl FnMut(&'static str)) -> io::Result<bool> {
    if recovering_runtime { return Ok(false); }
    if !kernel_ready() {
        eprintln!("Diamond: BROM boot shortcut unavailable: J36 board/reset readiness ABI is absent");
        return Ok(false);
    }
    fs::create_dir_all("/run")?;
    let mut marker = match OpenOptions::new().write(true).create_new(true).mode(0o600).open("/run/j36-boot-keys.attempted") {
        Ok(file) => file,
        Err(error) if error.kind() == io::ErrorKind::AlreadyExists => return Ok(false),
        Err(error) => return Err(error),
    };
    marker.write_all(b"startup\n")?;
    let start = Instant::now();
    let mut chord = Chord::new(0);
    let mut inputs = None;
    let mut previous = Action::Done;
    loop {
        if inputs.is_none() {
            inputs = Inputs::discover()?;
        }
        let keys = inputs.as_mut().map(|inputs| inputs.sample(&mut chord)).transpose()?;
        let now = start.elapsed().as_millis().min(u128::from(u32::MAX)) as u32;
        let action = startup_action(&mut chord, now, keys);
        if action != previous {
            match action {
                Action::Hold => status("HOLD BOTH VOLUME KEYS FOR BROM"),
                Action::Release => status("RELEASE BOTH VOLUME KEYS FOR BROM"),
                Action::Request => status("ENTERING BROM DOWNLOAD MODE"),
                _ => {},
            }
            previous = action;
        }
        if action == Action::Request { marker.write_all(b"released\n")?; return Ok(true); }
        if action == Action::Done { marker.write_all(b"finished\n")?; return Ok(false); }
        thread::sleep(Duration::from_millis(20));
    }
}

pub fn request_brom() -> io::Result<()> {
    if !kernel_ready() { return Err(io::Error::other("J36 BROM reset handler is not ready")); }
    #[cfg(target_arch = "arm")]
    {
        extern "C" { fn syscall(number: c_long, ...) -> c_long; fn sync(); }
        unsafe {
            sync();
            if syscall(88, 0xfee1deadu32 as c_ulong, 0x28121969u32 as c_ulong,
                0xa1b2c3d4u32 as c_ulong, c"brom".as_ptr()) != 0 {
                return Err(io::Error::last_os_error());
            }
        }
        Err(io::Error::other("BROM restart returned without resetting"))
    }
    #[cfg(not(target_arch = "arm"))]
    Err(io::Error::new(io::ErrorKind::Unsupported, "J36 BROM requires its ARM32 kernel"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn idle_missing_or_single_keys_finish_within_100_ms() {
        for keys in [None, Some(Keys::default()),
            Some(Keys { volume_up: true, ..Keys::default() }),
            Some(Keys { volume_down: true, ..Keys::default() })] {
            let mut chord = Chord::new(0);
            let done = (0..=100).step_by(20).find(|&ms| {
                match startup_action(&mut chord, ms, keys) {
                    Action::Wait => false,
                    Action::Done => true,
                    action => panic!("unexpected action: {action:?}"),
                }
            });
            assert!(done.is_some());
        }
    }

    #[test]
    fn delayed_first_scan_still_requires_full_hold_and_stable_release() {
        let mut chord = Chord::new(0);
        let both = Some(Keys { volume_up: true, volume_down: true, other: false });
        let idle = Some(Keys::default());
        assert_eq!(startup_action(&mut chord, 0, None), Action::Wait);
        assert_eq!(startup_action(&mut chord, 20, idle), Action::Wait);
        for ms in (40..2040).step_by(20) {
            assert_eq!(startup_action(&mut chord, ms, both), Action::Hold);
        }
        assert_eq!(startup_action(&mut chord, 2040, both), Action::Release);
        for ms in (2060..2160).step_by(20) {
            assert_eq!(startup_action(&mut chord, ms, idle), Action::Release);
        }
        assert_eq!(startup_action(&mut chord, 2160, idle), Action::Request);
    }

    fn event(kind: u16, code: u16, value: i32) -> Vec<u8> {
        let event = InputEvent { seconds: 0, micros: 0, kind, code, value };
        unsafe { std::slice::from_raw_parts((&event as *const InputEvent).cast(), std::mem::size_of::<InputEvent>()).to_vec() }
    }

    #[test]
    fn only_native_identities_are_accepted() {
        assert_eq!(native_kind(b"J36 Ultra system keys", b"j36/system-keys", [0x19, 0, 0, 0]), Some(Kind::System));
        assert_eq!(native_kind(b"J36 Ultra built-in gamepad", b"j36/input0", [0x19, 0x2454, 0x6500, 1]), Some(Kind::Gamepad));
        for id in [[3, 0, 0, 0], [6, 0, 0, 0], [0x19, 1, 0, 0], [0x19, 0, 1, 0]] {
            assert_eq!(native_kind(b"J36 Ultra system keys", b"j36/system-keys", id), None);
        }
        assert_eq!(native_kind(b"J36 Ultra system keys", b"usb/input0", [0x19, 0, 0, 0]), None);
    }

    #[test]
    fn only_both_volume_bits_without_other_keys_count() {
        let mut system = [0; KEY_BYTES]; let mut gamepad = [0; KEY_BYTES];
        system[VOL_UP / 8] |= 1 << (VOL_UP % 8);
        system[VOL_DOWN / 8] |= 1 << (VOL_DOWN % 8);
        assert_eq!(key_sample(&system, &gamepad), Keys { volume_up: true, volume_down: true, other: false });
        gamepad[0x13b / 8] |= 1 << (0x13b % 8); // START, excluding matrix ghost combinations.
        assert!(key_sample(&system, &gamepad).other);
        gamepad = [0; KEY_BYTES]; system[139 / 8] |= 1 << (139 % 8); // MENU
        assert!(key_sample(&system, &gamepad).other);
    }

    #[test]
    fn release_followed_by_press_still_breaks_the_hold() {
        let mut bytes = event(1, VOL_UP as u16, 0);
        bytes.extend(event(1, VOL_UP as u16, 1));
        let mut held = [0; KEY_BYTES];
        assert!(inspect_events(&bytes, Kind::System, &mut held).unwrap());
        assert!(bit(&held, VOL_UP));
        assert!(!inspect_events(&event(1, VOL_UP as u16, 2), Kind::System, &mut held).unwrap());
        assert!(bit(&held, VOL_UP));
        assert!(inspect_events(&bytes, Kind::Gamepad, &mut held).is_err());
    }

    #[test]
    fn dropped_partial_or_invalid_events_fail_closed() {
        let mut held = [0; KEY_BYTES];
        assert!(inspect_events(&event(0, 3, 0), Kind::System, &mut held).is_err());
        assert!(inspect_events(&[0; 3], Kind::System, &mut held).is_err());
        assert!(inspect_events(&event(1, VOL_UP as u16, -1), Kind::System, &mut held).is_err());
        assert!(inspect_events(&event(1, 768, 1), Kind::System, &mut held).is_err());
    }

    #[test]
    fn quick_other_key_press_cannot_hide_between_samples() {
        for kind in [Kind::System, Kind::Gamepad] {
            let mut held = [0; KEY_BYTES];
            let mut bytes = event(1, 139, 1);
            bytes.extend(event(1, 139, 0));
            assert!(inspect_events(&bytes, kind, &mut held).is_err());
        }
    }

    #[test]
    fn quick_volume_press_release_preserves_release_bounce() {
        let mut held = [0; KEY_BYTES];
        let mut bytes = event(1, VOL_DOWN as u16, 1);
        bytes.extend(event(1, VOL_DOWN as u16, 0));
        assert!(inspect_events(&bytes, Kind::System, &mut held).unwrap());
        assert!(!bit(&held, VOL_DOWN));
    }

    #[test]
    fn device_names_and_numbers_are_bounded() {
        for name in ["event0", "event20", "event123"] { assert!(event_name(name)); }
        for name in ["event", "event../../x", "mouse0", "event-1"] { assert!(!event_name(name)); }
        assert_eq!(sysfs_device_number("13:64\n"), Some(0x0d40));
        assert_eq!(sysfs_device_number("1:64"), None);
        assert_eq!(sysfs_device_number("13:999999999"), None);
    }

    #[test]
    fn compatibility_requires_a_complete_board_token() {
        assert!(has_compatible(b"j36,j36-ultra\0mediatek,mt6592\0", b"j36,j36-ultra"));
        assert!(!has_compatible(b"other-j36,j36-ultra\0", b"j36,j36-ultra"));
    }

    #[test]
    fn recovering_runtime_skips_without_opening_input_or_reset() {
        assert!(!check(true, |_| panic!("no recovery status changes")).unwrap());
    }
}
