// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The dashboard offers setup. Only the service that owns the slot can
//! claim the disk, consume the confirmation and prepare a library.
use super::{bounded_text, text_width, Event, Rect, Screen, Touch};
use std::{fs, io, path::Path};

const OFFER: &str = "/run/diamond-sd-offer";
const REQUEST: &str = "/run/diamond-sd-initialize";
const BUSY: &str = "/run/diamond-sd-formatting";
const RESULT: &str = "/run/diamond-sd-result";

#[derive(Default)]
pub(super) struct Prompt {
    offer: Option<String>,
    dismissed: bool,
    confirm: bool,
    yes: bool,
    pressed: Option<bool>,
    busy: bool,
}

fn details(value: &str) -> Option<(u64, &str)> {
    let mut parts = value.split_whitespace();
    let nonce = parts.next()?;
    let sectors = parts.next()?.parse::<u64>().ok()?;
    let kind = parts.next()?;
    if nonce.len() != 32
        || !nonce.bytes().all(|b| b.is_ascii_hexdigit())
        || !(262144..=0xffff_ffff).contains(&sectors)
        || !matches!(kind, "FAT32" | "exFAT" | "FAT" | "NTFS" | "Other" | "Blank")
        || !parts.next()?.starts_with("mmcblk")
        || parts.next().is_some()
    {
        return None;
    }
    Some((sectors, kind))
}

fn buttons(w: i32, h: i32) -> [Rect; 2] {
    let width = (w - 40).min(520);
    let x = (w - width) / 2;
    [
        Rect {
            x: x + 18,
            y: h / 2 + 34,
            w: width / 2 - 24,
            h: 50,
        },
        Rect {
            x: w / 2 + 6,
            y: h / 2 + 34,
            w: width / 2 - 24,
            h: 50,
        },
    ]
}

impl Prompt {
    pub fn visible(&self) -> bool {
        self.busy || self.offer.is_some() && !self.dismissed
    }
    pub fn pending(&self) -> bool {
        self.offer.is_some()
    }
    pub fn busy(&self) -> bool {
        self.busy
    }
    pub fn reopen(&mut self) {
        self.dismissed = false;
        self.reset();
    }
    fn reset(&mut self) {
        self.confirm = false;
        self.yes = false;
        self.pressed = None;
    }
    fn update(&mut self, offer: Option<String>, busy: bool) -> bool {
        if self.offer == offer && self.busy == busy {
            return false;
        }
        self.dismissed = self.offer == offer && self.busy;
        self.offer = offer;
        self.busy = busy;
        self.reset();
        true
    }
    pub fn poll(&mut self) -> (bool, Option<String>) {
        let offer = bounded_text(OFFER, 192)
            .ok()
            .filter(|s| details(s).is_some());
        let busy = Path::new(BUSY).exists() || Path::new(REQUEST).exists();
        let changed = self.update(offer, busy);
        let result = if busy {
            None
        } else {
            bounded_text(RESULT, 192).ok()
        };
        if result.is_some() {
            let _ = fs::remove_file(RESULT);
        }
        (changed, result)
    }
    pub fn send(&mut self) -> io::Result<()> {
        let offer = self.offer.as_deref().ok_or(io::ErrorKind::NotConnected)?;
        if !self.confirm || self.busy || self.dismissed || bounded_text(OFFER, 192)? != offer {
            return Err(io::ErrorKind::NotConnected.into());
        }
        fs::write("/run/diamond-sd-initialize.tmp", offer)?;
        fs::rename("/run/diamond-sd-initialize.tmp", REQUEST)?;
        self.busy = true;
        self.reset();
        Ok(())
    }
    // Return true only on a separate activation of the erase confirmation.
    pub fn event(&mut self, event: Event, w: i32, h: i32) -> bool {
        if !self.visible() || self.busy {
            return false;
        }
        // Put Erase on the other side so a double tap cannot confirm.
        let affirmative = usize::from(!self.confirm);
        let hit = |x, y| {
            buttons(w, h)
                .iter()
                .position(|r| r.contains(x, y))
                .map(|i| i == affirmative)
        };
        let choice = match event {
            Event::Touch(Touch::Down(x, y)) => {
                self.pressed = hit(x, y);
                None
            }
            Event::Touch(Touch::Move(x, y)) => {
                if self.pressed != hit(x, y) {
                    self.pressed = None;
                }
                None
            }
            Event::Touch(Touch::Cancel) => {
                self.pressed = None;
                None
            }
            Event::Touch(Touch::Up(x, y)) => self.pressed.take().filter(|v| Some(*v) == hit(x, y)),
            Event::Key(105 | 103) => {
                self.yes = affirmative == 0;
                None
            }
            Event::Key(106 | 108) => {
                self.yes = affirmative == 1;
                None
            }
            Event::Key(1 | 158 | 0x131 | 0x13a) => Some(false),
            Event::Key(28 | 96 | 0x130 | 0x13b) => Some(self.yes),
            _ => None,
        };
        match choice {
            Some(false) => {
                self.dismissed = true;
                self.reset();
            }
            Some(true) if self.confirm => return true,
            Some(true) => {
                self.confirm = true;
                self.yes = false;
                self.pressed = None;
            }
            None => {}
        }
        false
    }
    pub fn draw(&self, s: &mut Screen, pad: bool) {
        let (w, h) = (s.width as i32, s.height as i32);
        let width = (w - 40).min(520);
        let x = (w - width) / 2;
        let y = h / 2 - 104;
        s.rounded(x + 2, y + 7, width, 208, 18, 0x090c12);
        s.rounded_gradient(x, y, width, 208, 18, 0x33445c, 0x131c2b);
        let (title, line, detail) = if self.busy {
            (
                "Initializing SD card",
                "Setting up ext4 and the public library.".to_owned(),
                "Keep the card inserted and power connected.",
            )
        } else {
            let Some((sectors, kind)) = self.offer.as_deref().and_then(details) else {
                return;
            };
            let info = format!("{kind} SD card   /   {:.2} GB", sectors as f64 * 512. / 1e9);
            if self.confirm {
                (
                    "Erase the entire SD card?",
                    info,
                    "All files and partitions will be lost.",
                )
            } else {
                (
                    "Initialize SD card?",
                    info,
                    "Diamond apps need ext4. Setup erases this card.",
                )
            }
        };
        for (dy, text, color) in [
            (23, title, 0xffffff),
            (62, &line, 0xd2e1ef),
            (94, detail, 0xffdbad),
        ] {
            let scale = if text_width(text, 2) <= width - 36 {
                2
            } else {
                1
            };
            s.text_case(x + 18, y + dy, text, scale, color);
        }
        if self.busy {
            return;
        }
        for (i, r) in buttons(w, h).into_iter().enumerate() {
            let affirmative = i == usize::from(!self.confirm);
            let label = if !affirmative {
                "Cancel"
            } else if self.confirm {
                "Erase and initialize"
            } else {
                "Initialize"
            };
            let selected = self.pressed == Some(affirmative) || pad && self.yes == affirmative;
            if selected {
                s.rounded(r.x - 2, r.y - 2, r.w + 4, r.h + 4, 10, 0xffffff);
            }
            s.rounded(
                r.x,
                r.y,
                r.w,
                r.h,
                8,
                if !affirmative {
                    0x465165
                } else if self.confirm {
                    0xa5373e
                } else {
                    0x176b61
                },
            );
            let scale = if text_width(label, 2) < r.w - 12 {
                2
            } else {
                1
            };
            s.text_case(
                r.x + (r.w - text_width(label, scale)) / 2,
                r.y + (r.h - 7 * scale) / 2,
                label,
                scale,
                0xffffff,
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn erase_needs_two_activations_on_the_same_insertion() {
        let offer = format!("{} 8000000 FAT32 mmcblk0-test-0", "a".repeat(32));
        assert_eq!(details(&offer), Some((8000000, "FAT32")));
        assert!(details(&offer.replace("FAT32", "ext4")).is_none());
        let mut prompt = Prompt::default();
        prompt.update(Some(offer.clone()), false);
        let hit = buttons(1024, 600)[1];
        let tap = |p: &mut Prompt| {
            assert!(!p.event(Event::Touch(Touch::Down(hit.x + 5, hit.y + 5)), 1024, 600));
            p.event(Event::Touch(Touch::Up(hit.x + 5, hit.y + 5)), 1024, 600)
        };
        assert!(!tap(&mut prompt));
        assert!(prompt.confirm);
        assert!(!prompt.event(Event::Key(28), 1024, 600));
        assert!(!prompt.visible());
        assert!(!prompt.update(Some(offer.clone()), false));
        prompt.reopen();
        assert!(!tap(&mut prompt));
        prompt.update(None, false);
        assert!(!prompt.visible());
        prompt.update(Some(offer), false);
        assert!(!tap(&mut prompt));
        assert!(!tap(&mut prompt));
        assert!(!prompt.visible());
        prompt.reopen();
        assert!(!tap(&mut prompt));
        let erase = buttons(1024, 600)[0];
        assert!(!prompt.event(
            Event::Touch(Touch::Down(erase.x + 5, erase.y + 5)),
            1024,
            600
        ));
        assert!(prompt.event(Event::Touch(Touch::Up(erase.x + 5, erase.y + 5)), 1024, 600));
        prompt.update(None, true);
        assert!(!tap(&mut prompt));
    }
}
