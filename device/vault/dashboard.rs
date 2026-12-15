// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Local-only input. The service never receives a passcode from the USB host.
use super::{text_width, Screen};
use std::{
    io::{BufRead, BufReader, Write},
    path::Path,
    process::{Child, Command, Stdio},
    sync::mpsc::{sync_channel, Receiver, TryRecvError},
    thread,
};

const SERVICE: &str = "/opt/diamond/bin/diamond-vault";
const KEYS: [&str; 12] = [
    "1", "2", "3", "4", "5", "6", "7", "8", "9", "DEL", "0", "OK",
];
#[derive(PartialEq, Eq, Default)]
enum Mode {
    #[default]
    Start,
    Waiting,
    Create,
    Repeat,
    Approve,
    Idle,
    Error,
}

#[derive(Default)]
pub(super) struct Panel {
    mode: Mode,
    process: Option<(Child, Receiver<String>)>,
    tag: String,
    action: String,
    site: String,
    digits: Vec<u8>,
    first: Vec<u8>,
    session: bool,
    selected: usize,
    touch: Option<usize>,
    hint: &'static str,
}
impl Drop for Panel {
    fn drop(&mut self) {
        self.reset();
        if let Some((mut child, _)) = self.process.take() {
            drop(child.stdin.take());
            let _ = child.wait();
        }
    }
}
impl Panel {
    pub(super) fn active(&self) -> bool {
        self.mode != Mode::Idle
    }
    fn reset(&mut self) {
        self.digits.fill(0);
        self.first.fill(0);
        self.digits.clear();
        self.first.clear();
        self.tag.clear();
        self.action.clear();
        self.site.clear();
        self.selected = 0;
        self.touch = None;
        self.hint = "";
    }
    fn launch(&mut self) -> std::io::Result<()> {
        let mut child = Command::new(SERVICE)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .env_clear()
            .spawn()?;
        let stdout = child.stdout.take().unwrap();
        let (send, recv) = sync_channel(4);
        thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if line.len() > 320 || send.send(line).is_err() {
                    break;
                }
            }
        });
        self.process = Some((child, recv));
        self.mode = Mode::Waiting;
        Ok(())
    }
    pub(super) fn poll(&mut self) -> bool {
        if self.mode == Mode::Start {
            if !Path::new(SERVICE).is_file() {
                self.mode = Mode::Idle;
                return true;
            }
            if !Path::new("/run/diamond-preferences-ready").is_file() {
                return false;
            }
            if self.launch().is_err() {
                self.mode = Mode::Error
            }
            return true;
        }
        let Some((_, rx)) = &self.process else {
            return false;
        };
        let line = match rx.try_recv() {
            Ok(line) => line,
            Err(TryRecvError::Empty) => return false,
            Err(TryRecvError::Disconnected) => {
                self.reset();
                if let Some((mut child, _)) = self.process.take() {
                    let _ = child.wait();
                }
                self.mode = Mode::Error;
                return true;
            }
        };
        self.reset();
        self.mode = match line.as_str() {
            "SETUP" | "SESSION" => {
                self.session = line == "SESSION";
                Mode::Create
            }
            "READY" => Mode::Idle,
            _ => {
                let parts: Vec<_> = line.split(' ').collect();
                match parts.as_slice() {
                    ["ASK", tag, action, site]
                        if tag.len() == 16
                            && tag.bytes().all(|c| c.is_ascii_hexdigit())
                            && matches!(*action, "CREATE" | "SIGN" | "HMAC")
                            && !site.is_empty()
                            && site.len() <= 253
                            && site
                                .bytes()
                                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'.')) =>
                    {
                        self.tag.push_str(tag);
                        self.action.push_str(action);
                        self.site.push_str(site);
                        Mode::Approve
                    }
                    _ => Mode::Error,
                }
            }
        };
        true
    }
    fn submit(&mut self, cancel: bool) {
        let mut line = match (cancel, self.mode == Mode::Approve) {
            (true, true) => format!("CANCEL {}", self.tag).into_bytes(),
            (false, true) => format!("PIN {} ", self.tag).into_bytes(),
            (false, false) => b"SET ".to_vec(),
            _ => return,
        };
        if !cancel {
            line.extend_from_slice(&self.digits);
        }
        line.push(b'\n');
        let sent = self
            .process
            .as_mut()
            .and_then(|(child, _)| child.stdin.as_mut())
            .is_some_and(|out| out.write_all(&line).is_ok());
        line.fill(0);
        self.reset();
        self.mode = if sent { Mode::Waiting } else { Mode::Error };
    }
    fn press(&mut self, i: usize) {
        if !matches!(self.mode, Mode::Create | Mode::Repeat | Mode::Approve) {
            return;
        }
        self.hint = "";
        match i {
            12 => self.submit(true),
            9 => {
                if let Some(v) = self.digits.last_mut() {
                    *v = 0;
                }
                self.digits.pop();
            }
            11 if self.digits.len() < 6 => self.hint = "ENTER 6 TO 12 DIGITS",
            11 if self.mode == Mode::Create => {
                std::mem::swap(&mut self.digits, &mut self.first);
                self.mode = Mode::Repeat;
                self.selected = 0;
            }
            11 if self.mode == Mode::Repeat && self.digits != self.first => {
                self.reset();
                self.mode = Mode::Create;
                self.hint = "PINS DID NOT MATCH. TRY AGAIN.";
            }
            11 => self.submit(false),
            0..=10 if self.digits.len() < 12 => {
                if self.digits.is_empty() {
                    self.digits.reserve(12)
                }
                self.digits.push(KEYS[i].as_bytes()[0])
            }
            _ => {}
        }
    }
    #[cfg(not(feature = "alcatel-9006w"))]
    pub(super) fn key(&mut self, key: u16) {
        match key {
            103 => self.selected = (self.selected + 9) % 12,
            108 => self.selected = (self.selected + 3) % 12,
            105 => self.selected = (self.selected + 11) % 12,
            106 => self.selected = (self.selected + 1) % 12,
            28 | 0x130 => self.press(self.selected),
            1 | 0x131 => self.press(if self.mode == Mode::Approve { 12 } else { 9 }),
            _ => {}
        }
    }
    fn position(i: usize, w: i32, h: i32) -> (i32, i32, i32, i32) {
        let cw = (w / 4).min(142);
        let ch = ((h - 188) / 4).clamp(32, 76);
        if i == 12 {
            return (w / 2 - 80, h - 46, 160, 40);
        }
        (
            (w - cw * 3) / 2 + (i as i32 % 3) * cw,
            134 + (i as i32 / 3) * ch,
            cw - 6,
            ch - 6,
        )
    }
    #[cfg(feature = "alcatel-9006w")]
    pub(super) fn touch(&mut self, down: bool, x: i32, y: i32, w: i32, h: i32) {
        let hit = (0..if self.mode == Mode::Approve { 13 } else { 12 }).find(|&i| {
            let (l, t, b, d) = Self::position(i, w, h);
            x >= l && x < l + b && y >= t && y < t + d
        });
        if down {
            self.touch = hit
        } else if self.touch.take() == hit {
            if let Some(i) = hit {
                self.press(i)
            }
        }
    }
    pub(super) fn draw(&self, s: &mut Screen) {
        let (w, h) = (s.width as i32, s.height as i32);
        let title = match self.mode {
            Mode::Create => "CREATE YOUR VAULT PIN",
            Mode::Repeat => "CONFIRM YOUR VAULT PIN",
            Mode::Approve => match self.action.as_str() {
                "CREATE" => "CREATE PASSKEY",
                "SIGN" => "SIGN IN WITH PASSKEY",
                _ => "USB HMAC CHALLENGE",
            },
            Mode::Error => "VAULT UNAVAILABLE",
            _ => "OPENING VAULT",
        };
        s.rect(0, 0, w, h, 0x0c1918);
        let center = |s: &mut Screen, y, text: &str, size, color| {
            s.text_case((w - text_width(text, size)) / 2, y, text, size, color)
        };
        center(s, 14, title, 2, 0x6fedc0);
        let label = if self.mode == Mode::Error {
            "CHECK DEVICE STORAGE AND RESTART"
        } else if self.mode == Mode::Approve {
            &self.site
        } else if self.mode == Mode::Waiting || self.mode == Mode::Start {
            "PLEASE WAIT"
        } else if self.session {
            "SESSION PIN ONLY - NO PERMANENT STORAGE"
        } else if Path::new("/run/diamond-j13-vault-storage").is_file() {
            "LOCAL PIN ONLY - USB SECURITY KEY UNAVAILABLE ON J13"
        } else {
            "USE 6 TO 12 DIGITS. KEEP YOUR PIN PRIVATE."
        };
        let scale = if text_width(label, 2) <= w - 32 { 2 } else { 1 };
        // RP IDs are ASCII only and never ellipsized.
        for (row, chunk) in label
            .as_bytes()
            .chunks(((w - 24) / (6 * scale)).max(1) as usize)
            .enumerate()
        {
            center(
                s,
                44 + row as i32 * 12,
                std::str::from_utf8(chunk).unwrap(),
                scale,
                0xe2f5f0,
            );
        }
        if !matches!(self.mode, Mode::Create | Mode::Repeat | Mode::Approve) {
            return;
        }
        center(s, 96, &"* ".repeat(self.digits.len()), 2, 0xe2f5f0);
        center(s, 116, self.hint, 1, 0xffc08a);
        for (i, label) in KEYS.iter().enumerate() {
            let (x, y, width, height) = Self::position(i, w, h);
            let focus = if cfg!(feature = "alcatel-9006w") {
                self.touch == Some(i)
            } else {
                i == self.selected
            };
            s.rounded(
                x,
                y,
                width,
                height,
                9,
                if focus { 0x08785e } else { 0x1f3533 },
            );
            s.text_case(
                x + (width - text_width(label, 2)) / 2,
                y + height / 2 - 8,
                label,
                2,
                0xf4fffc,
            );
        }
        if self.mode == Mode::Approve {
            center(
                s,
                h - 34,
                if cfg!(feature = "alcatel-9006w") {
                    "CANCEL"
                } else {
                    "B  CANCEL"
                },
                2,
                0xffc08a,
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn vault_requires_pin_and_confirmation() {
        let mut p = Panel::default();
        p.mode = Mode::Create;
        p.press(12);
        p.press(11);
        assert!(p.mode == Mode::Create);
        for _ in 0..6 {
            p.press(0);
        }
        p.press(11);
        assert!(p.mode == Mode::Repeat && p.digits.is_empty());
        for _ in 0..6 {
            p.press(1);
        }
        p.press(11);
        assert!(p.mode == Mode::Create && p.first.is_empty() && p.digits.is_empty());
    }
}
