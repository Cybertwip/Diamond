// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::path::Path;
pub fn path(new: &'static str, legacy: &'static str) -> &'static str {
    if Path::new("/usb/system").is_dir() { new } else { legacy }
}

pub const DASHBOARD: &str = "/opt/diamond/bin/dashboard";
pub const RUNNER: &str = "/opt/diamond/bin/app-runner";
pub const PREFS: &str = "/run/diamond-userdata/diamond";
pub const PREFS_READY: &str = "/run/diamond-preferences-ready";
pub const PREFS_ERROR: &str = "/run/diamond-preferences-error";
pub const SETTINGS_PENDING: &str = "/run/diamond-settings.pending";
pub const DEVICE_FILES: &str = "/run/diamond-userdata/Files";
pub const DEVICE_CARD: &str = "/storage/Device";
pub const VOLUME_LABELS: &str = "/run/diamond-volume-labels";
pub const SD_OFFER: &str = "/run/diamond-sd-offer";
pub const SD_INITIALIZE: &str = "/run/diamond-sd-initialize";
// Unlike /storage-done, this specifically means the physical SD profile
// and the deployment store are ready, including in USB export mode.
pub const SD_READY: &str = "/run/diamond-sd-ready";
pub const SD_ERASE_PERCENT: &str = "/run/diamond-sd-erase-percent";
pub const PUBLIC_SD: &str = "/run/diamond-public-sd";
pub const SD_ROOT: &str = "/run/diamond-library-card";
pub const SD_DEPLOY: &str = "/run/diamond-library-card/.diamond-deploy";
pub fn share_image() -> &'static str { if Path::new("/usb/diamond-apps.marker").exists() { PUBLIC_SD } else { path("/usb/storage/share.img", "/usb/diamond-share.img") } }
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
    if Path::new(DASHBOARD).is_file() { "/run/diamond-userdata/diamond/settings" }
    else { path("/usb/config/settings", "/usb/diamond.settings") }
}
pub fn wifi_config() -> &'static str {
    if Path::new(DASHBOARD).is_file() { "/run/diamond-userdata/diamond/wifi.conf" }
    else { path("/usb/config/wifi.conf", "/usb/diamond.wifi.conf") }
}
pub fn debug_marker() -> &'static str {
    if Path::new(DASHBOARD).is_file() { "/run/diamond-userdata/diamond/usb-debug-enabled" }
    else { path("/usb/config/usb-debug-enabled","/usb/diamond.usb-debug") }
}

pub const DEBUG_SELECTED: &str = "/usb-debug-selected";
pub const DEBUG_RUNNING: &str = "/run/diamond-debug-running";
pub const USB_ATTACHMENT: &str = "/run/diamond-otg-attachment";
pub const USB_SEEN: &str = "/run/diamond-otg-seen";
pub const MODE_REQUEST: &str = "/storage-mode-request";

pub const RESET_REQUEST: &str = "factory-reset";

pub const UPDATE_OFFER: &str = "/run/diamond-update-offer";
pub const UPDATE_PENDING: &str = "pending-usb-update";
