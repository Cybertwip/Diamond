// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#![deny(warnings)]

pub mod battery_gauge;
pub mod boot_splash;
pub mod font;
pub mod framebuffer;

pub mod localization;
pub mod layout;
pub mod preferences;
pub mod ram64;
pub mod hyper64;
pub mod library;
pub mod neogeo;
pub mod game_install;
pub mod usb;
pub mod virtua;
pub mod share_disk;

pub const USB_HOST_STATUS: &str = "/usb-host-status";
pub const USB_PC_STATUS: &str = "/usb-pc-status";
