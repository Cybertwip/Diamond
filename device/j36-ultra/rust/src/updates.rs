// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! A signed offer can be discovered in the background. Only the explicit
//! Download action starts staging, and only the early installer writes slots.
use super::{fit_text, shared_dashboard::Rect, text_width, Screen};
use std::{
    fs,
    io::{BufRead, BufReader},
    path::Path,
    process::{Child, Command, Stdio},
    sync::mpsc::{self, Receiver},
    thread,
    time::{Duration, Instant},
};

const CLIENT: &str = "/opt/diamond/runtime/usr/bin/diamond-ota";
// Give the host time to receive DONE on USB or LAN before stopping services.
const RESTART_DELAY: Duration = Duration::from_secs(4);
const MAX_OFFER_BYTES: usize = 32 << 10; // Matches diamond-ota, including 128 component offers.
#[cfg(feature = "touch-dashboard")]
const BOARD: &str = match super::touch_dashboard::OTA_BOARD { Some(board) => board, None => "" };
#[cfg(not(feature = "touch-dashboard"))]
const BOARD: &str = "j36-ultra";

#[derive(Debug, PartialEq)]
enum State {
    Idle,
    Offer,
    Download,
    Ready,
    Failed,
}

enum Event {
    Checked(Option<String>),
    Progress(String),
    Finished(bool),
}

pub struct Updates {
    state: State,
    revision: u64,
    restart_deadline: Option<Instant>,
    next: Instant,
    worker: Option<Receiver<Event>>,
    offer: String,
    detail: String,
    confirm: bool,
    press: Option<bool>,
    arch: &'static str,
    receiver: Option<Child>,
    receiver_check: Instant,
    cleanup: Option<thread::JoinHandle<()>>,
    cleanup_check: Instant,
}

fn offer_text(data: &str) -> Option<String> {
    let value: serde_json::Value = serde_json::from_str(data).ok()?;
    let apps = value["apps"]["bytes"].as_u64().unwrap_or(0);
    let boot = value["boot"]["bytes"].as_u64().unwrap_or(0);
    if let Some(components) = value.get("components") {
        let parts = components.as_array()?;
        if !parts.is_empty() {
            if apps != 0 || parts.len() > 128 {
                return None;
            }
            let mut bytes = boot;
            let mut names = Vec::new();
            for part in parts {
                let slug = part["slug"].as_str()?;
                let size = part["bytes"].as_u64()?;
                if slug.is_empty() || size == 0 {
                    return None;
                }
                bytes = bytes.checked_add(size)?;
                if matches!(slug, "openxcloud" | "virtua" | "windows" | "android-runtime" |
                    "aurora-store" | "music" | "video" | "neogeo" | "camera" | "books" |
                    "phone" | "alice" | "wi-fi") {
                    names.push(component_name(slug));
                }
            }
            let mut label = if names.is_empty() {
                "App dependencies".to_owned()
            } else if names.len() > 3 || (names.len() > 1 && names.join(", ").len() > 32) {
                format!("{} app updates", names.len())
            } else {
                names.join(", ")
            };
            if boot > 0 {
                label.push_str(" and dashboard");
            }
            let size = if bytes < 1 << 20 {
                format!("{} KiB", bytes.div_ceil(1 << 10))
            } else {
                format!("{} MiB", bytes.div_ceil(1 << 20))
            };
            return Some(format!("{label}  ·  {size}"));
        }
    }
    let label = match (apps > 0, boot > 0) {
        (true, true) => "Apps and dashboard",
        (true, false) => "Apps",
        (false, true) => "Diamond dashboard and kernel",
        _ => return None,
    };
    Some(format!(
        "{}  ·  {} MiB image",
        label,
        apps.checked_add(boot)?.div_ceil(1 << 20)
    ))
}

fn component_name(slug: &str) -> String {
    match slug {
        "neogeo" => "NeoGeo".into(),
        "openxcloud" => "Xbox".into(),
        "android-runtime" => "Android".into(),
        "wi-fi" => "Wi-Fi".into(),
        _ => {
            let mut name = slug.replace('-', " ");
            if let Some(first) = name.get_mut(..1) {
                first.make_ascii_uppercase();
            }
            name
        }
    }
}

// Restrict candidates to mounted physical SD and USB volumes. The client
// checks the mount identity again before creating any staging files.
fn destinations(mounts: &str) -> impl Iterator<Item = (u8, &str)> {
    mounts
        .lines()
        .filter_map(|line| {
            let mut fields = line.split_whitespace();
            let dev = fields.next()?;
            let path = fields.next()?;
            let kind = fields.next()?;
            let flags = fields.next()?;
            if !matches!(kind, "ext4" | "exfat" | "vfat" | "ntfs3")
                || !flags.split(',').any(|v| v == "rw")
                || !(path.starts_with("/storage/") || path == "/run/diamond-library-card")
            {
                return None;
            }
            let rank = if dev.starts_with("/dev/mmcblk") {
                0
            } else if dev.starts_with("/dev/sd") {
                1
            } else {
                return None;
            };
            Some((rank, path))
        })
}

fn destination(mounts: &str) -> Option<String> {
    destinations(mounts).min()
        .map(|(_, path)| path.replace("\\040", " "))
}

// The boot installer scans read-only. Once the installed versions are
// available, let the updater verify its own receipt on each writable drive.
// No network, pairing, or new update check is required.
fn cleanup_installed(arch: &str) {
    if !Path::new("/run/diamond-apps-version").is_file() || !Path::new(CLIENT).is_file() {
        return;
    }
    let Ok(mounts) = fs::read_to_string("/proc/mounts") else { return };
    for (_, path) in destinations(&mounts) {
        let path = path.replace("\\040", " ");
        if !Path::new(&path).join("update/.diamond-ota").is_file() { continue; }
        let _ = Command::new(CLIENT).args(["cleanup", BOARD, arch, &path])
            .stdin(Stdio::null()).stdout(Stdio::null()).status();
    }
}

impl Drop for Updates {
    fn drop(&mut self) {
        if let Some(mut child) = self.receiver.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Updates {
    pub fn new() -> Self {
        let arch = if fs::read_to_string("/etc/diamond-ctw-arch").is_ok_and(|v| v.trim() == "arm64")
        {
            "arm64"
        } else {
            "arm"
        };
        Self {
            state: State::Idle,
            revision: 0,
            restart_deadline: None,
            next: Instant::now(),
            worker: None,
            offer: String::new(),
            detail: String::new(),
            confirm: false,
            press: None,
            arch,
            receiver: None,
            receiver_check: Instant::now(),
            cleanup: None,
            cleanup_check: Instant::now(),
        }
    }
    pub fn visible(&self) -> bool {
        self.state != State::Idle
    }

    pub fn lock_preview(&self) -> Option<&'static str> {
        match self.state {
            State::Idle => None,
            State::Offer => Some("An update is available"),
            State::Download => Some("Downloading update"),
            State::Ready => Some("Update ready. Unlock for restart options."),
            State::Failed => Some("Update paused"),
        }
    }

    pub fn revision(&self) -> u64 {
        self.revision
    }

    fn show(&mut self, state: State, detail: String) {
        self.revision = self.revision.wrapping_add(1);
        self.restart_deadline = None;
        self.state = state;
        self.detail = detail;
        self.confirm = false;
        self.press = None;
    }

    fn staged(&mut self) {
        self.show(State::Ready, "Keep the update drive attached.".into());
    }

    /// Start timing only once the current prompt has reached the display. An
    /// intervening modal, lock or display handoff must leave time to respond.
    pub fn take_restart(&mut self, now: Instant, presented: bool) -> bool {
        if !presented { self.press = None; }
        if !presented || self.state != State::Ready || self.press.is_some() {
            self.restart_deadline = None;
            return false;
        }
        let deadline = self.restart_deadline.get_or_insert(now + RESTART_DELAY);
        if now < *deadline {
            return false;
        }
        self.next = now + Duration::from_secs(300);
        self.show(State::Idle, String::new());
        true
    }

    fn restart_later(&mut self) {
        // The verified update and the installer's receipt stay on the drive.
        // A new local transfer can still supersede it and post a fresh prompt.
        self.next = Instant::now() + Duration::from_secs(6 * 3600);
        self.show(State::Idle, String::new());
    }

    pub fn poll(&mut self, connected: bool, now: Instant) -> bool {
        let mut changed = false;
        if !BOARD.is_empty() && now >= self.cleanup_check && self.worker.is_none() && self.state != State::Ready {
            self.cleanup_check = now + Duration::from_secs(30);
            if self.cleanup.as_ref().is_none_or(|task| task.is_finished()) {
                let arch = self.arch;
                self.cleanup = Some(thread::spawn(move || cleanup_installed(arch)));
            }
        }
        // Keep local discovery independent of the Internet feed and its
        // backoff. Never poll the child or the filesystem on every frame.
        if !BOARD.is_empty() && now >= self.receiver_check {
            self.receiver_check = now + Duration::from_secs(5);
            if self.worker.is_none() && fs::remove_dir("/run/diamond-local-update-ready").is_ok() {
                self.staged();
                changed = true;
            }
            if let Some(child) = self.receiver.as_mut() {
                if matches!(child.try_wait(), Ok(Some(_))) {
                    self.receiver = None;
                    self.receiver_check = now + Duration::from_secs(60);
                }
            } else if connected && Path::new("/etc/diamond-ctw-components").is_file()
                && Path::new("/run/diamond-apps-version").is_file() && Path::new(CLIENT).is_file()
            {
                self.receiver = Command::new(CLIENT)
                    .args(["serve", BOARD, self.arch])
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .spawn()
                    .ok();
            }
        }
        while let Some(channel) = &self.worker {
            let event = match channel.try_recv() {
                Ok(event) => event,
                Err(mpsc::TryRecvError::Empty) => break,
                Err(_) => {
                    self.worker = None;
                    if self.state == State::Download {
                        self.show(State::Failed, "Download interrupted".into());
                        changed = true;
                    }
                    break;
                }
            };
            match event {
                Event::Checked(result) => {
                    self.worker = None;
                    self.next =
                        now + Duration::from_secs(if result.is_some() { 6 * 3600 } else { 300 });
                    if let Some(data) = result {
                        if let Some(detail) = offer_text(&data) {
                            self.offer = data;
                            self.show(State::Offer, detail);
                            changed = true;
                        }
                    }
                }
                Event::Progress(text) => {
                    self.detail = text;
                    self.revision = self.revision.wrapping_add(1);
                    changed = true;
                }
                Event::Finished(ok) => {
                    self.worker = None;
                    if ok {
                        self.staged();
                    } else {
                        self.show(
                            State::Failed,
                            "Check Wi-Fi and free space on the drive.".into(),
                        );
                    }
                    changed = true;
                }
            }
        }
        if connected && self.state == State::Idle && self.worker.is_none() && now >= self.next {
            self.next = now + Duration::from_secs(60);
            if BOARD.is_empty() || !Path::new(CLIENT).exists() || !Path::new("/run/diamond-apps-version").is_file() {
                return changed;
            }
            let (tx, rx) = mpsc::channel();
            self.worker = Some(rx);
            let arch = self.arch;
            thread::spawn(move || {
                let response = Command::new(CLIENT)
                    .args(["check", BOARD, arch])
                    .output()
                    .ok()
                    .filter(|p| p.status.success() && p.stdout.len() <= MAX_OFFER_BYTES)
                    .and_then(|p| String::from_utf8(p.stdout).ok());
                let _ = tx.send(Event::Checked(response));
            });
        }
        changed
    }

    fn choose(&mut self, yes: bool) {
        if matches!(self.state, State::Download | State::Ready) {
            return;
        }
        if !yes {
            self.next = Instant::now() + Duration::from_secs(6 * 3600);
            self.show(State::Idle, String::new());
            return;
        }
        if !matches!(self.state, State::Offer | State::Failed) {
            return;
        }
        let Some(path) = fs::read_to_string("/proc/mounts")
            .ok()
            .and_then(|m| destination(&m))
        else {
            self.show(
                State::Failed,
                "Insert a writable SD card or USB drive.".into(),
            );
            return;
        };
        let (tx, rx) = mpsc::channel();
        self.worker = Some(rx);
        let (offer, arch) = (self.offer.clone(), self.arch);
        self.show(State::Download, "Preparing the update drive…".into());
        thread::spawn(move || {
            let mut command = Command::new(CLIENT);
            command
                .args(["stage", BOARD, arch, &path, offer.trim()])
                .stdout(Stdio::piped());
            let success = command.spawn().is_ok_and(|mut child| {
                if let Some(pipe) = child.stdout.take() {
                    for line in BufReader::new(pipe).lines().map_while(Result::ok) {
                        let _ = tx.send(Event::Progress(line));
                    }
                }
                child.wait().is_ok_and(|s| s.success())
            });
            let _ = tx.send(Event::Finished(success));
        });
    }

    pub fn key(&mut self, key: u16) {
        if self.state == State::Ready {
            // BTN_WEST is labelled Y on the J36. KEY_Y also works on USB keyboards.
            if matches!(key, 0x134 | 21) {
                self.restart_later();
            }
            return;
        }
        let previous = self.confirm;
        match key {
            103 | 105 => self.confirm = false,
            106 | 108 => self.confirm = true,
            28 | 0x130 | 0x13b => self.choose(self.confirm),
            1 | 158 | 0x131 => self.choose(false),
            _ => {}
        }
        if self.confirm != previous {
            self.revision = self.revision.wrapping_add(1);
        }
    }
    #[cfg(feature = "touch-dashboard")]
    pub fn touch(&mut self, phase: u8, x: i32, y: i32, w: i32, h: i32) {
        let (left, top, width) = bounds(w, h);
        let ready = self.state == State::Ready;
        let hit = (x >= left + 14 && x < left + width - 14 && y >= top + 98 && y < top + 150)
            .then_some(ready || x >= w / 2);
        match phase {
            0 => {
                self.press = hit;
                if !ready { self.confirm = hit == Some(true); }
            }
            1 if self.press == hit => {}
            2 => {
                if let Some(yes) = self.press.take().filter(|v| Some(*v) == hit) {
                    if ready { self.restart_later(); } else { self.choose(yes); }
                }
            }
            _ => self.press = None,
        }
    }

    pub fn bounds(&self, w: i32, h: i32) -> Option<Rect> {
        let (x, y, width) = bounds(w, h);
        self.visible().then_some(Rect {
            x, y, w: width, h: if self.state == State::Download { 110 } else { 166 },
        })
    }

    pub fn draw(&self, screen: &mut Screen) {
        let (title, action) = match self.state {
            State::Idle => return,
            State::Offer => ("An update is available", "Download"),
            State::Download => ("Downloading update", ""),
            State::Ready => ("Restarting to install", "Restart Later"),
            State::Failed => ("Update paused", "Try again"),
        };
        let Some(Rect { x, y, w, h }) = self.bounds(screen.width as i32, screen.height as i32) else { return };
        screen.rounded_gradient(x, y, w, h, 16, 0x243950, 0x122030);
        screen.rounded(x + 18, y + 18, 5, 24, 2, 0x63e0c1);
        let scale = if text_width(title, 2) <= w - 44 { 2 } else { 1 };
        screen.text_case(x + 34, y + 20, title, scale, 0xf0f6ff);
        screen.text_case(
            x + 20,
            y + 54,
            fit_text(&self.detail, 1, w - 40),
            1,
            0xc6d7e6,
        );
        let hint = match self.state {
            State::Download => "Keep Wi-Fi and storage connected.",
            State::Ready => "Automatic restart after 4 seconds.",
            _ => "Download to SD or USB. Install on next start.",
        };
        screen.text_case(x + 20, y + 75, fit_text(hint, 1, w - 40), 1, 0xa8bed2);
        if self.state == State::Ready {
            let label = if cfg!(feature = "touch-dashboard") { action } else { "Y   Restart Later" };
            screen.rounded(x + 14, y + 98, w - 28, 52, 10,
                if self.press.is_some() { 0x43bca3 } else { 0x67e0c2 });
            screen.text_case(x + (w - text_width(label, 2)) / 2, y + 116, label, 2, 0x0d2730);
            return;
        }
        if action.is_empty() {
            return;
        }
        for (index, label) in ["Later", action].iter().enumerate() {
            let left = x + 14 + index as i32 * (w / 2 - 8);
            let active = self.confirm == (index == 1);
            screen.rounded(
                left,
                y + 98,
                w / 2 - 20,
                52,
                10,
                if active { 0x67e0c2 } else { 0x33475f },
            );
            screen.text_case(
                left + 14,
                y + 116,
                label,
                2,
                if active { 0x0d2730 } else { 0xe8f2ff },
            );
        }
    }
}
fn bounds(w: i32, h: i32) -> (i32, i32, i32) {
    let width = (w - 24).min(540);
    ((w - width) / 2, (h - 166) / 2, width)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sd_precedes_usb_and_read_only_paths_are_excluded() {
        let usb = "/dev/sda1 /storage/sda1 vfat rw,nodev 0 0\n";
        assert_eq!(
            destination(&format!(
                "{usb}/dev/mmcblk1p1 /storage/SD ext4 rw,nodev 0 0"
            ))
            .as_deref(),
            Some("/storage/SD")
        );
        assert_eq!(
            destination(&format!(
                "{usb}/dev/mmcblk1p1 /storage/SD vfat ro,nodev 0 0"
            ))
            .as_deref(),
            Some("/storage/sda1")
        );
        assert!(destination("/dev/mmcblk0p25 /run/diamond-apps ext4 ro 0 0").is_none());
    }
    #[test]
    fn only_a_verified_update_schedules_one_restart() {
        assert!(offer_text(r#"{"apps":null,"boot":null}"#).is_none());
        assert!(offer_text(r#"{"apps":{"bytes":42},"boot":null}"#)
            .unwrap()
            .starts_with("Apps"));
        let mut u = Updates::new();
        u.show(State::Offer, String::new());
        u.key(28);
        assert!(!u.visible() && u.worker.is_none());
        let now = Instant::now();
        for state in [State::Idle, State::Offer, State::Download, State::Failed] {
            u.show(state, String::new());
            assert!(!u.take_restart(now + RESTART_DELAY, true));
        }
        u.staged();
        u.key(1);
        u.key(28);
        assert!(u.visible());
        assert!(!u.take_restart(now, true));
        assert!(u.take_restart(now + RESTART_DELAY, true));
        assert!(!u.take_restart(now + RESTART_DELAY, true));
        assert!(!u.visible());
    }
    #[test]
    fn restart_requires_continuous_visibility_and_y_defers_only_this_transfer() {
        let mut u = Updates::new();
        let now = Instant::now();
        u.staged();
        let first = u.revision();
        assert!(!u.take_restart(now, true));
        assert!(!u.take_restart(now + RESTART_DELAY, false));
        assert!(!u.take_restart(now + RESTART_DELAY * 3, true));
        u.key(0x134);
        assert!(!u.visible());
        assert!(!u.take_restart(now + RESTART_DELAY * 4, true));
        u.staged();
        assert_ne!(u.revision(), first);
        assert!(!u.take_restart(now, true));
        assert!(u.take_restart(now + RESTART_DELAY, true));
    }

    #[cfg(feature = "touch-dashboard")]
    #[test]
    fn restart_later_requires_one_complete_tap() {
        let mut u = Updates::new();
        let now = Instant::now();
        u.staged();
        let (_, top, _) = bounds(320, 480);
        let y = top + 120;
        u.touch(2, 160, y, 320, 480);
        assert!(u.visible());
        u.touch(0, 160, y, 320, 480);
        u.touch(1, 0, 0, 320, 480);
        u.touch(2, 160, y, 320, 480);
        assert!(u.visible());
        assert!(!u.take_restart(now, true));
        u.touch(0, 160, y, 320, 480);
        assert!(!u.take_restart(now + RESTART_DELAY, true));
        u.touch(2, 160, y, 320, 480);
        assert!(!u.visible());
        assert!(!u.take_restart(now + RESTART_DELAY * 3, true));
    }

    #[test]
    fn component_offers_show_selected_names_and_combined_size() {
        assert_eq!(
            offer_text(r#"{"components":[{"slug":"system-runtime","bytes":512},{"slug":"launcher-runtime","bytes":256},{"slug":"android-runtime","bytes":256}]}"#).as_deref(),
            Some("Android  ·  1 KiB")
        );
        assert_eq!(
            offer_text(r#"{"components":[{"slug":"system-runtime","bytes":1024}]}"#).as_deref(),
            Some("App dependencies  ·  1 KiB")
        );
        assert_eq!(
            offer_text(r#"{"apps":null,"boot":null,"components":[{"slug":"books","bytes":1025},{"slug":"neogeo","bytes":1024}]}"#).as_deref(),
            Some("Books, NeoGeo  ·  3 KiB")
        );
        assert_eq!(
            offer_text(r#"{"apps":null,"boot":{"bytes":1048576},"components":[{"slug":"wi-fi","bytes":17}]}"#).as_deref(),
            Some("Wi-Fi and dashboard  ·  2 MiB")
        );
        assert!(offer_text(r#"{"apps":null,"boot":null,"components":[]}"#).is_none());
        assert!(
            offer_text(r#"{"apps":{"bytes":42},"components":[{"slug":"books","bytes":44}]}"#)
                .is_none()
        );
        let offer = serde_json::json!({
            "components": (0..45).map(|i| serde_json::json!({
                "slug": format!("app-{i}"), "bytes": 1024, "version":"2", "sha256": "0".repeat(64)
            })).collect::<Vec<_>>()
        })
        .to_string();
        assert!(offer.len() > 4096 && offer.len() <= MAX_OFFER_BYTES);
        assert_eq!(
            offer_text(&offer).as_deref(),
            Some("App dependencies  ·  45 KiB")
        );
    }
}
