// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Native apps on the verified read-only runtime can use Diamond's local
//! screen and controls without a window server or a shared input socket.
use super::{text_width, Screen};
use std::{
    io::{self, BufRead, BufReader, Write},
    path::Path,
    process::{Child, Command, Stdio},
    sync::mpsc::{sync_channel, Receiver, SyncSender, TryRecvError},
    thread,
    time::{Duration, Instant},
};

const APP: &str = "/opt/diamond/runtime/usr/bin/diamond-vault";

/// The dashboard only checks for enrollment. Vault owns PIN entry and verification.
pub(super) fn enrolled() -> bool {
    let roots: &[&str] = if cfg!(feature = "joinet-j13") {
        &["/mnt/private"]
    } else {
        &["/run/diamond-userdata", "/run/diamond-data/system", "/run"]
    };
    roots.iter().any(|root| match std::fs::symlink_metadata(Path::new(root).join(".diamond-vault/vault.bin")) {
        Ok(_) => true,
        Err(err) => err.kind() != io::ErrorKind::NotFound,
    })
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) enum Purpose { Resume, Disable }

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) enum Reply { Frame, Ok, Cancel, Unavailable }

struct Check {
    id: u64,
    purpose: Purpose,
    frame: Frame,
    started: Instant,
}

enum Draw {
    Button(i32, i32, i32, i32, i32, u32),
    Text(i32, i32, i32, u32, String),
}

#[derive(Default)]
struct Frame {
    id: u64,
    items: Vec<Draw>,
    screen: Option<(u64, Reply)>,
}

impl Frame {
    // Older shared apps images use the touch protocol without a BACK
    // command. Only the exact final navigation control can be translated.
    // Never dispatch a gesture to a keypad or approval control.
    #[cfg(feature = "touch-dashboard")]
    fn footer(&self, w: i32, h: i32) -> Option<&str> {
        match &self.items[..] {
            [.., Draw::Button(x, y, 192, 42, 10, _), Draw::Text(tx, ty, 2, _, label)]
                if (*x, *y) == (w / 2 - 96, h - 54)
                    && (*tx, *ty) == (w / 2, h - 40)
                    && matches!(label.as_str(), "Back" | "Cancel") =>
            {
                Some(label)
            }
            _ => None,
        }
    }

    #[cfg(feature = "touch-dashboard")]
    fn back_command(&self, w: i32, h: i32) -> String {
        let id = self.id;
        if self.footer(w, h).is_some() {
            let (x, y) = (w / 2, h - 33);
            return format!("DOWN {id} {x} {y}\nUP {id} {x} {y}");
        }
        format!("BACK {id}")
    }

    fn read(reader: &mut impl BufRead) -> Option<Self> {
        let mut frame = Self::default();
        let mut line = String::new();
        loop {
            line.clear();
            if reader.read_line(&mut line).ok()? == 0 || line.len() > 512 || frame.items.len() > 64
            {
                return None;
            }
            let s = line.trim_end();
            match s {
                _ if s.starts_with("SCREEN ") && frame.id == 0 && frame.screen.is_none() => {
                    let (id, result) = s[7..].split_once(' ')?;
                    let reply = match result {
                        "FRAME" => Reply::Frame,
                        "OK" => Reply::Ok,
                        "CANCEL" => Reply::Cancel,
                        "UNAVAILABLE" => Reply::Unavailable,
                        _ => return None,
                    };
                    frame.screen = Some((id.parse().ok()?, reply));
                    if reply != Reply::Frame { return Some(frame); }
                }
                "H" if frame.id == 0 => return Some(frame),
                "E" if frame.id > 0 && !frame.items.is_empty() => return Some(frame),
                _ if frame.id == 0 => {
                    frame.id = s.strip_prefix("F ")?.parse().ok()?;
                    if frame.id == 0 {
                        return None;
                    }
                }
                _ => {
                    let mut args = s.splitn(6, ' ');
                    let op = args.next()?;
                    let mut number = || {
                        args.next()?
                            .parse::<i32>()
                            .ok()
                            .filter(|i| (0..=8192).contains(i))
                    };
                    let (x, y, a) = (number()?, number()?, number()?);
                    let item = match op {
                        "T" if (1..=3).contains(&a) => {
                            let color = u32::from_str_radix(args.next()?, 16).ok()?;
                            Draw::Text(x, y, a, color, args.next()?.into())
                        }
                        "R" => {
                            let h = number()?;
                            let (radius, color) = args.next()?.split_once(' ')?;
                            let radius = radius.parse::<i32>().ok()?;
                            if !(0..=a.min(h) / 2).contains(&radius) {
                                return None;
                            }
                            Draw::Button(x, y, a, h, radius, u32::from_str_radix(color, 16).ok()?)
                        }
                        _ => return None,
                    };
                    frame.items.push(item);
                }
            }
        }
    }
}

struct Process {
    child: Child,
    frames: Receiver<Frame>,
    input: SyncSender<String>,
    size: (usize, usize),
}

#[derive(Default)]
pub(super) struct Panel {
    process: Option<Process>,
    frame: Frame,
    probe: Option<Instant>,
    next: u64,
    check: Option<Check>,
    result: Option<(Purpose, Reply)>,
}

impl Panel {
    pub(super) fn active(&self) -> bool {
        self.frame.id != 0 || self.checking()
    }

    pub(super) fn checking(&self) -> bool {
        self.check.is_some()
    }

    pub(super) fn verify(&mut self, purpose: Purpose, w: usize, h: usize) {
        self.cancel_check();
        self.probe = None;
        self.poll(w, h);
        self.next += 1;
        let id = self.next;
        let command = match purpose { Purpose::Resume => "RESUME", Purpose::Disable => "DISABLE" };
        if self.send(format!("SCREEN {id} {command}")) {
            self.check = Some(Check { id, purpose, frame: Frame::default(), started: Instant::now() });
        } else {
            self.result = Some((purpose, Reply::Unavailable));
        }
    }

    pub(super) fn cancel_check(&mut self) {
        self.result = None;
        if let Some(check) = self.check.take() {
            self.send(format!("SCREEN {} CANCEL", check.id));
        }
    }

    pub(super) fn take_result(&mut self) -> Option<(Purpose, Reply)> {
        self.result.take()
    }

    fn receive(&mut self, frame: Frame) {
        if let Some((id, reply)) = frame.screen {
            if let Some(check) = self.check.as_mut().filter(|c| c.id == id) {
                if reply == Reply::Frame {
                    check.frame = frame;
                } else {
                    self.result = Some((check.purpose, reply));
                    self.check = None;
                }
            }
        } else {
            self.frame = frame;
        }
    }

    fn current(&self) -> &Frame {
        self.check.as_ref().map_or(&self.frame, |c| &c.frame)
    }

    fn control(&self, command: String) {
        if let Some(check) = &self.check {
            if check.frame.id != 0 {
                let prefix = format!("SCREEN {} ", check.id);
                let commands = command.lines().map(|line| format!("{prefix}{line}")).collect::<Vec<_>>();
                self.send(commands.join("\n"));
            }
        } else {
            self.send(command);
        }
    }

    fn launch(&mut self, w: usize, h: usize) -> io::Result<()> {
        let mut child = Command::new(APP)
            .arg("--panel")
            .arg(w.to_string())
            .arg(h.to_string())
            .arg(if cfg!(feature = "touch-dashboard") {
                "touch"
            } else {
                "pad"
            })
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .env_clear()
            .spawn()?;
        let mut stdin = child.stdin.take().unwrap();
        let mut stdout = BufReader::new(child.stdout.take().unwrap());
        let (input, keys) = sync_channel::<String>(32);
        #[cfg(feature = "touch-dashboard")]
        let _ = input.try_send("NAV swipe".into());
        let (send, frames) = sync_channel(4);
        thread::spawn(move || {
            while let Ok(line) = keys.recv() {
                if writeln!(stdin, "{line}").is_err() {
                    break;
                }
            }
        });
        thread::spawn(move || {
            while let Some(frame) = Frame::read(&mut stdout) {
                if send.send(frame).is_err() {
                    break;
                }
            }
        });
        self.process = Some(Process {
            child,
            frames,
            input,
            size: (w, h),
        });
        Ok(())
    }

    #[cfg(feature = "touch-dashboard")]
    pub(super) fn interaction(&self) -> u64 {
        self.current().id
    }

    pub(super) fn poll(&mut self, w: usize, h: usize) -> bool {
        if let Some(check) = self.check.as_ref().filter(|c| {
            c.frame.id == 0 && c.started.elapsed() >= Duration::from_secs(5)
                || c.started.elapsed() >= Duration::from_secs(65)
        }) {
            let purpose = check.purpose;
            self.cancel_check();
            self.result = Some((purpose, Reply::Unavailable));
            return true;
        }
        if self.process.is_none() {
            if self.probe.is_some_and(|t| Instant::now() < t) {
                return false;
            }
            self.probe = Some(Instant::now() + Duration::from_secs(2));
            if !Path::new("/run/diamond-preferences-ready").is_file()
                || (cfg!(feature = "joinet-j13") && !Path::new("/run/diamond-apps-ready").is_file())
                || !Path::new(APP).is_file()
                || self.launch(w, h).is_err()
            {
                return false;
            }
        }
        let p = self.process.as_mut().unwrap();
        if p.size != (w, h) && p.input.try_send(format!("SIZE {w} {h}")).is_ok() {
            if let Some(c) = &self.check {
                let _ = p.input.try_send(format!("SCREEN {} SIZE {w} {h}", c.id));
            }
            p.size = (w, h)
        }
        let mut changed = false;
        loop {
            match self.process.as_ref().unwrap().frames.try_recv() {
                Ok(frame) => {
                    self.receive(frame);
                    changed = true;
                }
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => {
                    self.stop();
                    self.probe = Some(Instant::now() + Duration::from_secs(3));
                    return true;
                }
            }
        }
        changed
    }

    pub(super) fn open(&mut self, w: usize, h: usize) -> bool {
        self.probe = None;
        self.poll(w, h);
        self.send("OPEN".into())
    }

    fn send(&self, msg: String) -> bool {
        self.process
            .as_ref()
            .is_some_and(|p| p.input.try_send(msg).is_ok())
    }

    #[cfg(not(feature = "touch-dashboard"))]
    pub(super) fn key(&self, key: u16) {
        self.control(format!("KEY {} {key}", self.current().id));
    }

    #[cfg(feature = "touch-dashboard")]
    pub(super) fn back(&self) {
        if let Some(p) = &self.process {
            self.control(self.current().back_command(p.size.0 as i32, p.size.1 as i32));
        }
    }

    #[cfg(feature = "touch-dashboard")]
    pub(super) fn touch(&self, down: bool, x: i32, y: i32) {
        if let Some(p) = &self.process {
            let (w, h) = (p.size.0 as i32, p.size.1 as i32);
            if self.current().footer(w, h) == Some("Back")
                && (w / 2 - 96..w / 2 + 96).contains(&x)
                && (h - 54..h - 12).contains(&y)
            {
                self.control(format!("DOWN {} -1 -1", self.current().id));
                return;
            }
        }
        self.control(format!(
            "{} {} {x} {y}",
            if down { "DOWN" } else { "UP" },
            self.current().id
        ));
    }

    #[cfg(not(feature = "touch-dashboard"))]
    pub(super) fn draw(&self, s: &mut Screen) {
        self.draw_with_usb_status(s, None);
    }

    pub(super) fn draw_with_usb_status(&self, s: &mut Screen, status: Option<&str>) {
        s.rect(0, 0, s.width as i32, s.height as i32, 0x0c1918);
        let items = &self.current().items[..];
        if self.checking() && items.is_empty() {
            s.text_case(28, 42, "Opening keypad...", 2, 0xeffbf8);
            return;
        }
        #[cfg(feature = "touch-dashboard")]
        let items = if self.current().footer(s.width as i32, s.height as i32) == Some("Back") {
            &items[..items.len() - 2]
        } else {
            items
        };
        for item in items {
            match *item {
                Draw::Button(x, y, w, h, r, c) => s.rounded(x, y, w, h, r, c),
                Draw::Text(x, y, size, c, ref text) => {
                    // Installed apps images predate the automatic handoff.
                    // Only replace USB status lines, never approval text.
                    let mut caption = text.as_str();
                    let mut size = size;
                    if cfg!(feature = "joinet-j13") {
                        caption = match caption {
                            "Exit PC or Debug mode to start Vault" | "Waiting for the USB key driver" =>
                                status.unwrap_or("Switching USB mode"),
                            "USB key unavailable. Check USB mode." | "USB security key is off"
                            | "Security key connected over USB" =>
                                status.unwrap_or(caption),
                            _ => caption,
                        };
                        if text_width(caption, size) > s.width as i32 - 24 {
                            size = 1;
                        }
                    }
                    s.text_case(x - text_width(caption, size) / 2, y, caption, size, c)
                }
            }
        }
    }

    fn stop(&mut self) {
        if let Some(check) = self.check.take() {
            self.result = Some((check.purpose, Reply::Unavailable));
        }
        self.frame = Frame::default();
        if let Some(mut process) = self.process.take() {
            thread::spawn(move || {
                drop(process.input);
                let _ = process.child.wait();
            });
        }
    }
}

impl Drop for Panel {
    fn drop(&mut self) {
        self.stop()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(feature = "touch-dashboard")]
    #[test]
    fn swipe_only_translates_the_legacy_navigation_footer() {
        for (label, y, ty, legacy) in [
            ("Back", 546, 560, true),
            ("Cancel", 546, 560, true),
            ("Touch to approve", 546, 560, false),
            ("Back", 300, 314, false),
        ] {
            let msg = format!("F 12\nR 416 {y} 192 42 10 203634\nT 512 {ty} 2 effbf8 {label}\nE\n");
            let frame = Frame::read(&mut msg.as_bytes()).unwrap();
            assert_eq!(
                frame.back_command(1024, 600),
                if legacy {
                    "DOWN 12 512 567\nUP 12 512 567"
                } else {
                    "BACK 12"
                }
            );
            assert_eq!(frame.back_command(640, 480), "BACK 12");
        }
    }
    #[test]
    fn screen_responses_cannot_authorize_a_different_request() {
        let mut panel = Panel::default();
        panel.check = Some(Check { id: 12, purpose: Purpose::Resume, frame: Frame::default(), started: Instant::now() });
        let mut bytes = &b"SCREEN 12 FRAME\nF 1\nT 1 2 1 ffffff Unlock\nE\nF 7\nT 1 2 1 ffffff Site request\nE\nSCREEN 11 OK\nSCREEN 12 OK\n"[..];
        for _ in 0..3 {
            panel.receive(Frame::read(&mut bytes).unwrap());
            assert_eq!(panel.current().id,1);
            assert!(panel.take_result().is_none());
        }
        panel.receive(Frame::read(&mut bytes).unwrap());
        assert_eq!(panel.take_result(), Some((Purpose::Resume,Reply::Ok)));
        assert_eq!(panel.current().id,7);
        assert!(!panel.checking());
        panel.check = Some(Check { id: 13, purpose: Purpose::Disable, frame: Frame::default(), started: Instant::now() });
        panel.cancel_check();
        panel.receive(Frame::read(&mut &b"SCREEN 13 OK\n"[..]).unwrap());
        assert!(panel.take_result().is_none());
    }

    #[test]
    fn native_frame_is_atomic_and_bounded() {
        let mut bytes =
            &b"F 17\nR 6 10 72 40 10 203634\nT 42 21 2 effbf8 Touch to approve\nE\nH\n"[..];
        let frame = Frame::read(&mut bytes).unwrap();
        assert_eq!(frame.id, 17);
        assert_eq!(frame.items.len(), 2);
        assert!(matches!(frame.items.last(),Some(Draw::Text(_,_,_,_,t)) if t=="Touch to approve"));
        assert_eq!(Frame::read(&mut bytes).unwrap().id, 0);
        for s in [
            "F 0\n",
            "F 1\nT 3 3 2 ffffff cut\n",
            "F 1\nR 0 0 8 4 32 000000\nE\n",
        ] {
            assert!(Frame::read(&mut s.as_bytes()).is_none());
        }
    }
}
