// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Shared touch defaults. A board adds its own hardware here without owning
//! a second event loop. Only opt in to the recovery mode and USB protocol
//! implemented by the corresponding firmware.
use super::fbdev::Rotation;
use std::{fs, path::Path};

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Renderer { Framebuffer, Adreno, PowerVr }
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Recovery { Unavailable, Edl, AdfuInfo }
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Usb { None, ConfigFs, Actions }
#[derive(Clone, Copy)]
pub struct Board {
    pub name: &'static str,
    pub rotation: Rotation,
    pub settings: &'static str,
    pub touch_hint: &'static str,
    pub accepts_touch: fn(&str, &Path) -> bool,
    pub extra_keys: fn(&str) -> bool,
    pub keymap: &'static [(u16, u16)],
    pub renderer: Renderer,
    pub recovery: Recovery,
    pub usb: Usb,
    pub direct_axes: bool,
    pub backlight: Option<&'static str>,
    pub software_volume: bool,
    pub ota: Option<&'static str>,
}

fn direct_touch(_: &str, name: &Path) -> bool {
    // INPUT_PROP_DIRECT excludes touchpads. Input::scan also requires valid axes.
    fs::read_to_string(name.with_file_name("properties")).ok()
        .and_then(|s| u32::from_str_radix(s.split_whitespace().last()?, 16).ok())
        .is_some_and(|props| props & (1 << 1) != 0)
}

impl Board {
    pub fn keypad(&self, name: &str) -> bool {
        name == "gpio-keys" || name.to_ascii_lowercase().contains("keyboard") || (self.extra_keys)(name)
    }
    pub fn key(&self, code: u16) -> u16 {
        self.keymap.iter().find(|(raw, _)| *raw == code).map_or(code, |&(_, key)| key)
    }
}

const GENERIC: Board = Board {
    name: "Touch device",
    rotation: Rotation::R90,
    settings: "/run/diamond-userdata/diamond/touch-ui.settings",
    touch_hint: "Waiting for direct evdev touch",
    accepts_touch: direct_touch,
    extra_keys: |_| false,
    keymap: &[],
    renderer: Renderer::Framebuffer,
    recovery: Recovery::Unavailable,
    usb: Usb::None,
    direct_axes: true,
    backlight: None,
    software_volume: false,
    ota: None,
};

#[cfg(feature = "joinet-j13")]
const JOINET: Board = Board {
    name: "Joinet J13",
    rotation: Rotation::R180,
    settings: "/mnt/private/.diamond-settings/j13-ui.settings",
    touch_hint: "Waiting for GSLX680 evdev",
    accepts_touch: super::joinet::is_touch,
    extra_keys: super::joinet::is_keypad,
    renderer: Renderer::PowerVr,
    usb: Usb::Actions,
    recovery: Recovery::AdfuInfo,
    direct_axes: false,
    software_volume: true,
    backlight: Some("backlight/act_pwm_backlight"),
    ota: Some("joinet-j13"),
    ..GENERIC
};

pub(super) const PIXI: Board = Board {
    name: "Alcatel 9006W",
    settings: "/run/diamond-userdata/diamond/alcatel-ui.settings",
    touch_hint: "Waiting for Goodix evdev",
    accepts_touch: |name, _| name.to_ascii_lowercase().contains("goodix"),
    extra_keys: |name| matches!(name, "Diamond Pixi7 volume keys" | "qpnp_pon" | "pm8941_pwrkey" | "pm8941_resin"),
    renderer: Renderer::Adreno,
    recovery: Recovery::Edl,
    usb: Usb::ConfigFs,
    direct_axes: false,
    ota: Some("alcatel-pixi7"),
    ..GENERIC
};

#[cfg(feature = "joinet-j13")]
pub const BOARD: Board = JOINET;
#[cfg(not(feature = "joinet-j13"))]
pub const BOARD: Board = if cfg!(feature = "diamond-virtual") {
    Board {
        name: "Emulator",
        rotation: Rotation::R0,
        settings: "/run/diamond-userdata/diamond/virtual-ui.settings",
        touch_hint: "Waiting for virtio tablet",
        accepts_touch: |name, _| name.eq_ignore_ascii_case("QEMU Virtio Tablet"),
        ..GENERIC
    }
} else if cfg!(feature = "samsung-galaxy") {
    Board { name: "Galaxy", settings: "/run/diamond-userdata/diamond/galaxy-ui.settings", ..GENERIC }
} else if cfg!(feature = "alcatel-9006w") {
    PIXI
} else {
    GENERIC
};

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn extension_keeps_normal_inputs_and_does_not_enable_other_board_services() {
        let board = Board { extra_keys: |n| n == "test keypad", keymap: &[(301, 28)], ..GENERIC };
        assert!(board.keypad("test keypad") && board.keypad("gpio-keys") && board.keypad("USB Keyboard"));
        assert!(!board.keypad("qpnp_pon") && !board.keypad("atc260x-adckeypad"));
        assert_eq!((board.key(301), board.key(115)), (28, 115));
        assert!(board.usb == Usb::None && board.recovery == Recovery::Unavailable && board.ota.is_none());
        assert!(PIXI.keypad("qpnp_pon") && !PIXI.keypad("atc260x-adckeypad"));
        #[cfg(feature = "joinet-j13")]
        assert!(BOARD.keypad("atc260x-adckeypad") && !BOARD.keypad("qpnp_pon"));
    }
}
