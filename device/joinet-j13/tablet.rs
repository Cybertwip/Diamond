// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Actions GS702C input adapters for the shared touch dashboard.

use super::fbdev::Rotation;
use std::{
    fs::{self, File},
    os::{fd::AsRawFd, raw::{c_int, c_ulong}},
    io,
    path::{Path, PathBuf},
};

extern "C" {
    fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int;
}

pub(super) fn is_touch(name: &str, sys_name: &Path) -> bool {
    // Some BSPs use a generic input name and expose the I²C device as
    // its parent. Input::scan still validates the reported touch axes.
    name.to_ascii_lowercase().contains("gslx680")
        || sys_name.canonicalize().is_ok_and(|path| {
            path.ancestors().any(|part| part.file_name().is_some_and(|s| s == "1-0040"))
        })
}

pub(super) fn is_keypad(name: &str) -> bool {
    // The stock headset-detect node also advertises KEY_POWER. Only the
    // ATC260x keypad and on/off switch should route hardware power events.
    matches!(name, "atc260x-adckeypad" | "atc260x_onoff")
}

pub(super) fn hdmi(class_root: &Path) -> String {
    let state = fs::read_to_string(class_root.join("switch/hdmi_plug/state")).unwrap_or_default();
    match state.trim() {
        "1" => "Connected",
        "0" => "Disconnected",
        _ => "Unavailable",
    }.into()
}

pub(super) fn apps_state() -> String {
    fs::read_to_string("/run/diamond-apps-state").unwrap_or_default().trim().to_owned()
}

pub(super) fn apps_message(id: &str, state: &str) -> Option<&'static str> {
    match state {
        "mounting" | "checking" => return Some("Checking the J13 apps image. Try again shortly."),
        "missing" => return Some("No apps image is installed. Run ./flash joinet-j13 apps in recovery."),
        "failed" => return Some("J13 apps unavailable. See /run/diagnostics/apps.log."),
        "ready" => {}
        _ => return Some("The J13 apps service is unavailable."),
    }
    match id {
        "phone" | "alice" => Some("No phone service is available on this J13."),
        "network" => Some("Wi-Fi controls are unavailable in this J13 session."),
        "android" | "box86" => Some("This app requires writable ext4 SD storage, unavailable in this session."),
        "xbox" | "games" if !Path::new("/dev/uinput").exists() =>
            Some("This app requires a gamepad input device that is unavailable."),
        _ => None,
    }
}

// The BSP already applies gsensor.position. In normal landscape the
// MC3230 reports about +60 on ABS_X. Keep that side aligned with startup.
fn landscape_side([x, y, z]: [i32; 3]) -> Option<Rotation> {
    if [x, y, z].iter().any(|v| !(-128..=127).contains(v)) {
        return None;
    }
    // Ignore free fall, impacts, flat surfaces, portrait and ambiguous diagonals.
    // Compare components relative to the measured gravity vector.
    let length = ((x * x + y * y + z * z) as f32).sqrt();
    let vertical = x.abs() as f32;
    if !(32.0..=115.0).contains(&length)
        || vertical < 0.4 * length
        || vertical < y.abs() as f32 + 0.15 * length
    {
        return None;
    }
    Some(if x > 0 { super::DEFAULT_ROTATION } else { super::DEFAULT_ROTATION.opposite() })
}

pub(super) struct Accelerometer {
    input: File,
    device: PathBuf,
}

impl Accelerometer {
    pub(super) fn open() -> io::Result<Self> {
        Self::open_at(Path::new("/sys/class/input"), Path::new("/dev/input"))
    }

    pub(super) fn open_at(sys: &Path, dev: &Path) -> io::Result<Self> {
        for entry in fs::read_dir(sys)?.take(128) {
            let entry = entry?;
            let filename = entry.file_name();
            if !filename.to_string_lossy().starts_with("event") {
                continue;
            }
            let device = entry.path().join("device");
            let name = fs::read_to_string(device.join("name")).unwrap_or_default();
            if !name.trim().eq_ignore_ascii_case("mc3230") {
                continue;
            }
            let input = File::open(dev.join(filename))?;
            // Opening evdev alone doesn't start the MC3230 polling worker.
            let enable = device.join("enable");
            if fs::read_to_string(&enable)?.trim() != "1" {
                fs::write(&enable, b"1\n")?;
            }
            return Ok(Self { input, device });
        }
        Err(io::Error::other("MC3230 input missing"))
    }

    fn read_axes(&self) -> io::Result<[i32; 3]> {
        let mut sample = [0; 3];
        for (axis, value) in sample.iter_mut().enumerate() {
            // EVIOCGABS returns six signed 32-bit fields, starting with value.
            let mut info = [0i32; 6];
            let request = 0x8018_4540 as c_ulong + axis as c_ulong;
            if unsafe { ioctl(self.input.as_raw_fd(), request, info.as_mut_ptr()) } < 0 {
                return Err(io::Error::last_os_error());
            }
            *value = info[0];
        }
        Ok(sample)
    }

    pub(super) fn read(&self) -> io::Result<(Option<Rotation>, String)> {
        let sample = match self.read_axes() {
            Ok(sample) if sample != [0; 3] => sample,
            _ => {
                // The first evdev report can lag behind power-up. The driver's
                // value attribute also reads all three board-adjusted axes.
                let raw = fs::read_to_string(self.device.join("value"))?;
                raw.trim().split(',').map(|s| s.trim().parse::<i32>())
                    .collect::<Result<Vec<_>, _>>().ok()
                    .and_then(|v| v.try_into().ok())
                    .ok_or_else(|| io::Error::other("invalid MC3230 reading"))?
            }
        };
        let side = landscape_side(sample);
        Ok((side, format!("MC3230 raw {sample:?}")))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_dominant_landscape_gravity_flips_the_dashboard() {
        assert_eq!(landscape_side([60, 3, 2]), Some(Rotation::R180));
        assert_eq!(landscape_side([-60, -1, 0]), Some(Rotation::R0));
        assert_eq!(landscape_side([40, 0, 70]), Some(Rotation::R180));
        for sample in [[0; 3], [3, 60, 0], [-1, -60, 0], [4, 5, -60], [60, -61, 0], [127, 0, 4]] {
            assert_eq!(landscape_side(sample), None);
        }
    }

    #[test]
    fn accepts_silead_and_rejects_unrelated_input() {
        let missing = Path::new("/no-such-sysfs-entry");
        for name in ["gslX680", "GSLX680 Touchscreen"] {
            assert!(is_touch(name, missing));
        }
        for name in ["mc3230", "gpio-keys", "Goodix Capacitive TouchScreen", ""] {
            assert!(!is_touch(name, missing));
        }
    }

    #[test]
    fn headset_button_is_not_the_tablet_power_key() {
        assert!(is_keypad("atc260x_onoff"));
        assert!(is_keypad("atc260x-adckeypad"));
        assert!(!is_keypad("headset-detect"));
    }

    #[test]
    fn j13_apps_need_a_verified_image_and_supported_features() {
        for state in ["", "mounting", "checking", "missing", "failed", "unknown"] {
            let message = apps_message("media", state).unwrap();
            assert_eq!(apps_message("vault", state), Some(message));
            assert_eq!(message.contains("No apps image"), state == "missing");
        }
        assert_eq!(apps_message("vault", "mounting"), apps_message("vault", "checking"));
        for id in ["media", "camera", "neogeo", "books", "vault"] {
            assert!(apps_message(id, "ready").is_none());
        }
        for id in ["phone", "alice", "network", "android", "box86"] {
            assert!(apps_message(id, "ready").is_some());
        }
    }
}
