// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! A signed offer can be discovered in the background. Only the explicit
//! Download action starts staging, and only the early installer writes slots.
use diamond_j36::localization::translate as tr;
use super::{fit_text, shared_dashboard::{hints, Rect}, text_width, Screen};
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
const RESTART_TITLE: &str = "Restarting to install";
const RESTART_ACTION: &str = "Restart Later";
const HINT_PREFIX: i32 = 24 + 6; // Dashboard button badge and label gap.
// Count only time with the verified prompt visible and able to accept input.
const RESTART_DELAY: Duration = Duration::from_secs(10);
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
                tr("App dependencies").to_owned()
            } else if names.len() > 3 || (names.len() > 1 && names.join(", ").len() > 32) {
                tr("{} app updates").replace("{}", &names.len().to_string())
            } else {
                names.join(", ")
            };
            if boot > 0 {
                label = tr("{} and dashboard").replace("{}", &label);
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
        "{}  ·  {} MiB",
        tr(label),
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
            tr(&name).to_owned()
        }
    }
}

fn progress_label(text: String) -> String {
    // The updater emits either a status or a component and a block count.
    if let Some((component, count)) = text.rsplit_once(' ') {
        if count.split_once('/').is_some_and(|(n, total)| n.parse::<u64>().is_ok() && total.parse::<u64>().is_ok()) {
            let label = match component {
                "Apps" | "Boot" => tr(component).to_owned(),
                "system-runtime" | "launcher-runtime" => tr("App dependencies").to_owned(),
                "aurora-store" => "Aurora Store".to_owned(),
                _ => component_name(component),
            };
            return format!("{label} {count}");
        }
    }
    tr(&text).to_owned()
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
        }.map(tr)
    }

    pub fn revision(&self) -> u64 {
        self.revision
    }

    pub fn restart_prompt(&self) -> bool {
        self.state == State::Ready
    }

    #[cfg(any(test, feature = "touch-dashboard"))]
    pub fn counting_down(&self) -> bool {
        self.restart_deadline.is_some()
    }

    fn countdown(&self, now: Instant, width: i32) -> (i32, u128) {
        let remaining = self.restart_deadline
            .map_or(RESTART_DELAY, |end| end.saturating_duration_since(now).min(RESTART_DELAY));
        let elapsed = (RESTART_DELAY - remaining).as_millis();
        let fill = width.max(0) as u128 * elapsed / RESTART_DELAY.as_millis();
        (fill as i32, remaining.as_nanos().div_ceil(1_000_000_000))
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
                    self.detail = progress_label(text);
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
                            "Check the network and free space.".into(),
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

    // Leave the full tap target on touch dashboards. On a controller the
    // standard Y hint fits beside the title, or below the bar on narrow screens.
    fn restart_title_room(&self, width: i32) -> Option<i32> {
        if self.state != State::Ready || cfg!(feature = "touch-dashboard") {
            return None;
        }
        let hint = HINT_PREFIX + text_width(tr(RESTART_ACTION), 1);
        let room = width - 34 - 16 - hint - 20;
        (text_width(tr(RESTART_TITLE), 1) <= room).then_some(room)
    }

    pub fn bounds(&self, w: i32, h: i32) -> Option<Rect> {
        let (x, y, width) = bounds(w, h);
        if self.restart_title_room(width).is_some() {
            let height = 104;
            return Some(Rect { x, y: (h - height) / 2, w: width, h: height });
        }
        self.visible().then_some(Rect {
            x, y, w: width, h: if self.state == State::Download { 110 } else { 166 },
        })
    }

    pub fn draw(&self, screen: &mut Screen) {
        let (title, action) = match self.state {
            State::Idle => return,
            State::Offer => ("An update is available", "Download"),
            State::Download => ("Downloading update", ""),
            State::Ready => (RESTART_TITLE, RESTART_ACTION),
            State::Failed => ("Update paused", "Try again"),
        };
        let (title, action) = (tr(title), tr(action));
        let Some(Rect { x, y, w, h }) = self.bounds(screen.width as i32, screen.height as i32) else { return };
        let (top, bottom) = if screen.light { (0xf5f9ff, 0xe0ecfb) } else { (0x243950, 0x122030) };
        screen.rounded_colors(x, y, w, h, 16, top, bottom);
        screen.rounded_colors(x + 18, y + 18, 5, 24, 2, 0x53b9ff, 0x297df8);
        let title_room = self.restart_title_room(w);
        let inline = title_room.is_some();
        let scale = if text_width(title, 2) <= title_room.unwrap_or(w - 44) { 2 } else { 1 };
        let title_y = if inline { y + 18 + (24 - 7 * scale) / 2 } else { y + 20 };
        screen.text_case(x + 34, title_y, title, scale, 0xf0f6ff);
        screen.text_case(
            x + 20,
            y + 54,
            fit_text(tr(&self.detail), 1, w - if self.state == State::Ready { 76 } else { 40 }),
            1,
            0xc6d7e6,
        );
        if self.state == State::Ready {
            let (fill, seconds) = self.countdown(Instant::now(), w - 40);
            let timer = tr("{}s").replace("{}", &seconds.to_string());
            screen.text_case(x + w - 20 - text_width(&timer, 1), y + 54, &timer, 1, 0x90cfff);
            // Keep the blue fill in both themes. Ordinary dashboard surfaces
            // are converted to grayscale in the dark theme.
            let track = if screen.light { 0xbecfe5 } else { 0x0c1d31 };
            screen.rounded_colors(x + 20, y + 76, w - 40, 8, 4, track, track);
            screen.rounded_colors(x + 20, y + 76, fill, 8, 4, 0x54bdff, 0x2076f5);
            if !cfg!(feature = "touch-dashboard") {
                let left = if inline { 34 + text_width(title, scale) + 16 } else { 20 };
                let room = w - left - 20;
                let hint_scale = if HINT_PREFIX + text_width(action, 2) <= room { 2 } else { 1 };
                let width = (HINT_PREFIX + text_width(action, hint_scale)).min(room);
                let top = if inline { y + 18 } else { y + 112 };
                // hints() includes 12 pixels of trailing spacing in its layout.
                hints(screen, x + w - 20 - width, top, width + 12, &[("Y", RESTART_ACTION)]);
                return;
            }
            let scale = if text_width(action, 2) <= w - 44 { 2 } else { 1 };
            let button = if self.press.is_some() { 0x5da8ef } else { 0x93caff };
            screen.rounded_colors(x + 14, y + 98, w - 28, 52, 10, button, button);
            screen.text_case(x + (w - text_width(action, scale)) / 2, y + 124 - 4 * scale, action, scale, 0x0d2730);
            return;
        }
        let hint = match self.state {
            State::Download => "Keep the network and storage connected.",
            _ => "Save to SD or USB. Install on restart.",
        };
        screen.text_case(x + 20, y + 75, fit_text(tr(hint), 1, w - 40), 1, 0xa8bed2);
        if action.is_empty() {
            return;
        }
        for (index, label) in [tr("Later"), action].iter().enumerate() {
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
            let scale = if text_width(label, 2) <= w / 2 - 36 { 2 } else { 1 };
            screen.text_case(
                left + (w / 2 - 20 - text_width(label, scale)) / 2,
                y + 124 - 4 * scale,
                label,
                scale,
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
    fn localized_update_labels_fit_the_compact_popup() {
        let (_, _, width) = bounds(320, 480);
        for (key, available) in [
            ("Restarting to install", width-44), ("Restart Later", width-44),
            ("Keep the update drive attached.", width-76), ("{}s", 36),
            ("An update is available", width-44), ("Downloading update", width-44),
            ("Update paused", width-44), ("Download", width/2-36),
            ("Later", width/2-36), ("Try again", width/2-36),
            ("Check the network and free space.", width-40),
            ("Insert a writable SD card or USB drive.", width-40),
            ("Keep the network and storage connected.", width-40),
            ("Save to SD or USB. Install on restart.", width-40),
            ("UPDATING SYSTEM", 640),
        ] {
            let row = include_str!("localization.tsv").lines()
                .find(|line| line.split('\t').next() == Some(key)).expect(key);
            for value in row.split('\t') {
                let label = value.replace("{}", "10");
                assert!(text_width(&label, 1) <= available, "{key}: {value}");
            }
        }
        assert_eq!(progress_label("aurora-store 1/2".into()), "Aurora Store 1/2");
        assert_eq!(progress_label("android-runtime 4/8".into()), "Android 4/8");
    }

    #[cfg(feature = "touch-dashboard")]
    #[test]
    fn progress_is_blue_and_inside_the_restart_card() {
        let mut u = Updates::new();
        u.staged();
        let mut screen = super::super::touch_dashboard::new_screen(
            fs::File::open("/dev/null").unwrap(), 320, 480);
        let rect = u.bounds(320, 480).unwrap();
        u.take_restart(Instant::now() - Duration::from_secs(5), true);
        for (light, track) in [(false, 0x0c1d31), (true, 0xbecfe5)] {
            screen.light = light;
            u.draw(&mut screen);
            let pixel = |offset: i32| {
                let i = ((rect.y + 80) * 320 + rect.x + offset) as usize * 4;
                u32::from_le_bytes(screen.pixels[i..i+4].try_into().unwrap()) & 0xffffff
            };
            let blue = pixel(60);
            assert!((blue & 255) > 230 && (blue >> 16) < 100, "{blue:x}");
            assert_eq!(pixel(rect.w-60), track);
            assert_eq!(pixel(-1), 0);
            assert_eq!(pixel(rect.w), 0);
        }
    }

    #[test]
    fn blue_bar_and_restart_share_ten_visible_seconds() {
        let mut u = Updates::new();
        u.staged();
        let now = Instant::now();
        assert_eq!(u.countdown(now, 256), (0, 10));
        assert!(!u.take_restart(now, true));
        assert!(u.counting_down());
        assert_eq!(u.countdown(now + Duration::from_secs(5), 256), (128, 5));
        assert!(!u.take_restart(now + Duration::from_secs(6), false));
        assert!(!u.counting_down());
        let resumed = now + Duration::from_secs(12);
        assert!(!u.take_restart(resumed, true));
        assert_eq!(u.countdown(resumed, 256), (0, 10));
        assert!(!u.take_restart(resumed + Duration::from_millis(9999), true));
        assert_eq!(u.countdown(resumed + Duration::from_secs(10), 256), (256, 0));
        u.key(0x134);
        assert!(!u.take_restart(resumed + Duration::from_secs(10), true));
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
