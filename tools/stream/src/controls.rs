// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use winit::keyboard::KeyCode;
use KeyCode::*;

pub type Report = [u8; 8];
// First 17 bits match the J36 PAD1 layout. The last two groups drive the left and right sticks.
pub const BINDINGS: [(KeyCode, &str, &str); 25] = [
    (KeyT, "T", "Up"),
    (KeyG, "G", "Down"),
    (KeyF, "F", "Left"),
    (KeyH, "H", "Right"),
    (KeyJ, "J", "A"),
    (KeyK, "K", "B"),
    (KeyU, "U", "X"),
    (KeyI, "I", "Y"),
    (KeyQ, "Q", "L1"),
    (KeyE, "E", "R1"),
    (Digit1, "1", "L2"),
    (Digit3, "3", "R2"),
    (Backspace, "Backspace", "Select"),
    (Enter, "Enter", "Start"),
    (Tab, "Tab", "Menu"),
    (KeyZ, "Z", "L3"),
    (KeyX, "X", "R3"),
    (KeyW, "W", "Up"),
    (KeyS, "S", "Down"),
    (KeyA, "A", "Left"),
    (KeyD, "D", "Right"),
    (ArrowUp, "↑", "Up"),
    (ArrowDown, "↓", "Down"),
    (ArrowLeft, "←", "Left"),
    (ArrowRight, "→", "Right"),
];

pub struct Controls {
    pub keyboard: bool,
    pub gamepad: bool,
    pub open: bool,
    pub name: Option<String>,
    pub keys: u32,
    pub physical: Report,
}

impl Default for Controls {
    fn default() -> Self {
        Self {
            keyboard: true,
            gamepad: true,
            open: false,
            name: None,
            keys: 0,
            physical: [0; 8],
        }
    }
}

impl Controls {
    pub fn key(&mut self, key: KeyCode, down: bool) -> bool {
        let Some(bit) = BINDINGS.iter().position(|&(code, _, _)| key == code) else {
            return false;
        };
        if down {
            self.keys |= 1 << bit;
        } else {
            self.keys &= !(1 << bit);
        }
        true
    }

    pub fn report(&self) -> Option<Report> {
        if self.open || (!self.keyboard && (!self.gamepad || self.name.is_none())) {
            return None;
        }
        let mut bytes = if self.gamepad { self.physical } else { [0; 8] };
        if self.keyboard {
            let bits = self.keys & 0x1ffff;
            for (out, key) in bytes.iter_mut().zip(bits.to_le_bytes()) {
                *out |= key;
            }
            let axis = |bit: usize| {
                if self.keys & (1u32 << bit) != 0 {
                    127i8
                } else {
                    0
                }
            };
            for (bit, index) in [(17, 5), (19, 4), (21, 7), (23, 6)] {
                if self.keys & (3 << bit) != 0 {
                    bytes[index] = (axis(bit + 1) - axis(bit)) as u8;
                }
            }
        }
        Some(bytes)
    }
}

// Keep a short press even when both edges arrive within a single video period.
// A focus change or disabled source clears held and queued input together.
#[derive(Default)]
pub struct Pending {
    current: Option<Report>,
    pressed: [u8; 3],
}
impl Pending {
    pub fn changed_since(&self, sent: Option<Report>) -> bool {
        self.current != sent || self.pressed != [0; 3]
    }

    pub fn current(&self) -> Option<Report> {
        self.current
    }

    pub fn set(&mut self, report: Option<Report>) {
        if let Some(next) = report {
            let old = self.current.unwrap_or_default();
            for i in 0..3 {
                self.pressed[i] |= next[i] & !old[i];
            }
        } else {
            self.pressed.fill(0);
        }
        self.current = report;
    }
    pub fn take(&mut self) -> Option<Report> {
        let mut bytes = self.current?;
        for (key, pressed) in bytes.iter_mut().zip(self.pressed.iter_mut()) {
            *key |= std::mem::take(pressed);
        }
        Some(bytes)
    }
}

#[cfg(not(target_os = "windows"))]
#[derive(Default)]
pub struct Gamepads;
#[cfg(not(target_os = "windows"))]
impl Gamepads {
    pub fn sample(&mut self) -> (Option<String>, Report) {
        extern "C" {
            fn stream_pad_sample(report: *mut u8, name: *mut u8, capacity: usize) -> i32;
        }
        let mut report = [0; 8];
        let mut name = [0; 128];
        // Native adapters write at most eight bytes and a bounded device label.
        let connected =
            unsafe { stream_pad_sample(report.as_mut_ptr(), name.as_mut_ptr(), name.len()) } != 0;
        let len = name.iter().position(|&v| v == 0).unwrap_or(name.len());
        (
            connected.then(|| String::from_utf8_lossy(&name[..len]).into_owned()),
            report,
        )
    }
}

#[cfg(target_os = "windows")]
pub struct Gamepads(Option<gilrs::Gilrs>);
#[cfg(target_os = "windows")]
impl Default for Gamepads {
    fn default() -> Self {
        Self(gilrs::Gilrs::new().ok())
    }
}
#[cfg(target_os = "windows")]
impl Gamepads {
    pub fn sample(&mut self) -> (Option<String>, Report) {
        use gilrs::{Axis::*, Button::*};
        let mut report = [0; 8];
        let Some(pads) = self.0.as_mut() else {
            return (None, report);
        };
        while pads.next_event().is_some() {}
        let Some((_, pad)) = pads.gamepads().find(|(_, p)| p.is_connected()) else {
            return (None, report);
        };
        for (i, button) in [
            DPadUp,
            DPadDown,
            DPadLeft,
            DPadRight,
            South,
            East,
            West,
            North,
            LeftTrigger,
            RightTrigger,
            LeftTrigger2,
            RightTrigger2,
            Select,
            Start,
            Mode,
            LeftThumb,
            RightThumb,
        ]
        .into_iter()
        .enumerate()
        {
            if pad.is_pressed(button) {
                report[i / 8] |= 1 << (i % 8);
            }
        }
        for (i, axis) in [LeftStickX, LeftStickY, RightStickX, RightStickY]
            .into_iter()
            .enumerate()
        {
            let v = pad.value(axis).clamp(-1., 1.);
            if v.abs() >= 0.15 {
                report[4 + i] = (v * if i % 2 == 0 { 127. } else { -127. }).round() as i8 as u8;
            }
        }
        (Some(pad.name().into()), report)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn default_keyboard_controls_both_sticks_and_dpad() {
        let mut c = Controls::default();
        assert!(c.gamepad && c.keyboard);
        for &(key, code, value) in &[
            (KeyW, 5, 129),
            (KeyS, 5, 127),
            (KeyA, 4, 129),
            (KeyD, 4, 127),
            (ArrowUp, 7, 129),
            (ArrowDown, 7, 127),
            (ArrowLeft, 6, 129),
            (ArrowRight, 6, 127),
            (KeyT, 0, 1),
            (KeyG, 0, 2),
            (KeyF, 0, 4),
            (KeyH, 0, 8),
        ] {
            let mut expected = [0; 8];
            expected[code] = value;
            assert!(c.key(key, true));
            assert_eq!(c.report(), Some(expected));
            c.key(key, false);
            assert_eq!(c.report(), Some([0; 8]));
        }
        for key in [KeyW, KeyA, KeyD, KeyF, ArrowRight, ArrowDown] {
            c.key(key, true);
        }
        assert_eq!(c.report(), Some([4, 0, 0, 0, 0, 129, 127, 127]));
    }

    #[test]
    fn combine_and_release() {
        let mut c = Controls {
            keyboard: true,
            gamepad: true,
            name: Some("Pad".into()),
            ..Default::default()
        };
        c.physical[0] = 32;
        c.key(KeyJ, true);
        c.key(KeyA, true);
        c.key(KeyT, true);
        assert_eq!(c.report(), Some([49, 0, 0, 0, 129, 0, 0, 0]));
        let mut p = Pending::default();
        p.set(c.report());
        c.keys = 0;
        p.set(c.report());
        assert_eq!(p.take().unwrap()[0], 49);
        assert_eq!(p.take().unwrap()[0], 32);
        c.open = true;
        p.set(c.report());
        assert!(p.take().is_none());
    }
}
