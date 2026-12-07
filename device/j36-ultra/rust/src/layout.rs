// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::path::Path;
pub fn path(new: &'static str, legacy: &'static str) -> &'static str {
    if Path::new("/usb/system").is_dir() { new } else { legacy }
}

pub const DASHBOARD: &str = "/opt/mixos/bin/dashboard";
pub const RUNNER: &str = "/opt/mixos/bin/app-runner";
pub const PREFS: &str = "/run/mixos-userdata/mixos";
pub const PREFS_READY: &str = "/run/mixos-preferences-ready";
pub const PREFS_ERROR: &str = "/run/mixos-preferences-error";
pub const SETTINGS_PENDING: &str = "/run/mixos-settings.pending";
pub const DEVICE_FILES: &str = "/run/mixos-userdata/Files";
pub const DEVICE_CARD: &str = "/storage/Device";
pub const VOLUME_LABELS: &str = "/run/mixos-volume-labels";
pub const SD_OFFER: &str = "/run/mixos-sd-offer";
pub const SD_INITIALIZE: &str = "/run/mixos-sd-initialize";
pub const SD_ERASE_PERCENT: &str = "/run/mixos-sd-erase-percent";
pub const PUBLIC_SD: &str = "/run/mixos-public-sd";
pub const SD_ROOT: &str = "/run/mixos-library-card";
pub const SD_DEPLOY: &str = "/run/mixos-library-card/.mixos-deploy";
pub fn share_image() -> &'static str { if Path::new("/usb/mixos-apps.marker").exists() { PUBLIC_SD } else { path("/usb/storage/share.img", "/usb/mixos-share.img") } }
pub fn preferences_ready() -> bool {
    !Path::new(DASHBOARD).is_file() || Path::new(PREFS_READY).is_file()
}
pub fn dashboard() -> &'static str {
    if Path::new(DASHBOARD).is_file() { DASHBOARD } else { path("/usb/system/bin/dashboard", "/usb/dashboard") }
}
pub fn app_runner() -> &'static str {
    if Path::new(RUNNER).is_file() { RUNNER } else { "/usb/system/bin/app-runner" }
}
pub fn settings() -> &'static str {
    if Path::new(DASHBOARD).is_file() { "/run/mixos-userdata/mixos/settings" }
    else { path("/usb/config/settings", "/usb/mixos.settings") }
}
pub fn wifi_config() -> &'static str {
    if Path::new(DASHBOARD).is_file() { "/run/mixos-userdata/mixos/wifi.conf" }
    else { path("/usb/config/wifi.conf", "/usb/mixos.wifi.conf") }
}
pub fn debug_marker() -> &'static str {
    if Path::new(DASHBOARD).is_file() { "/run/mixos-userdata/mixos/usb-debug-enabled" }
    else { path("/usb/config/usb-debug-enabled","/usb/mixos.usb-debug") }
}

pub const DEBUG_SELECTED: &str = "/usb-debug-selected";
pub const DEBUG_RUNNING: &str = "/run/mixos-debug-running";
pub const DEBUG_RECONNECT: &str = "/usb-debug-reconnect";
pub const USB_ATTACHMENT: &str = "/run/mixos-otg-attachment";
pub const MODE_REQUEST: &str = "/storage-mode-request";

pub const RESET_REQUEST: &str = "factory-reset";

pub const UPDATE_OFFER: &str = "/run/mixos-update-offer";
pub const UPDATE_PENDING: &str = "pending-usb-update";
