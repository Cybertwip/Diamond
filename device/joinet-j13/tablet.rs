// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Actions GS702C input adapters for the shared touch dashboard.

use std::{
    fs::{self, File},
    os::{fd::AsRawFd, raw::{c_int, c_ulong}},
    path::Path,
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

pub(super) fn accelerometer() -> String {
    // The MC3230 uses the input ABI. Do not interpret it using the Pixi
    // IIO scale or mounting matrix. EVIOCGABS returns the last raw sample.
    let Ok(entries) = fs::read_dir("/sys/class/input") else {
        return "Input devices unavailable".into();
    };
    for entry in entries.flatten().take(128) {
        let filename = entry.file_name();
        if !filename.to_string_lossy().starts_with("event") {
            continue;
        }
        let name = fs::read_to_string(entry.path().join("device/name")).unwrap_or_default();
        if !name.trim().eq_ignore_ascii_case("mc3230") {
            continue;
        }
        let Ok(file) = File::open(Path::new("/dev/input").join(filename)) else {
            return "MC3230 unavailable".into();
        };
        let mut sample = [0; 3];
        for (axis, value) in sample.iter_mut().enumerate() {
            let mut info = [0i32; 6];
            let request = 0x8018_4540 as c_ulong + axis as c_ulong;
            if unsafe { ioctl(file.as_raw_fd(), request, info.as_mut_ptr()) } < 0 {
                return "MC3230 raw axes unavailable".into();
            }
            *value = info[0];
        }
        return format!("MC3230 raw {:?} (manual rotation)", sample);
    }
    "MC3230 unavailable".into()
}

#[cfg(test)]
mod tests {
    use super::*;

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
}
