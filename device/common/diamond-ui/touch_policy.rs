// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Display-only gauge filtering and gesture geometry. No PMIC or device writes.
use std::collections::VecDeque;

#[derive(Default)]
pub struct BatteryDisplay {
    history: VecDeque<u32>,
    shown: Option<u32>,
    joinet_last: Option<u32>,
    joinet_zeroes: u8,
    joinet_recovery: u8,
}
impl BatteryDisplay {
    /// Samples arrive once per second. The J13 can cross its stock 3300 mV
    /// empty threshold under load even with USB online. Confirm both edges
    /// of a charging zero without converting voltage to a charge percentage.
    pub fn joinet_capacity(&mut self, capacity: Option<u32>, uv: Option<u32>, usb_charging: bool) -> Option<u32> {
        let sample = capacity.filter(|v| *v <= 100);
        if sample == Some(0) {
            self.joinet_recovery = 0;
            self.joinet_zeroes = self.joinet_zeroes.saturating_add(1);
            let low = uv.is_none_or(|v| v <= 3_300_000);
            let confirm = if usb_charging { 6 } else if low { 1 } else { 3 };
            if self.joinet_zeroes < confirm {
                // Don't carry a high percentage into a low-voltage dip.
                if low && self.joinet_last.is_some_and(|v| v > 5) { self.joinet_last = None; }
                return self.joinet_last;
            }
        } else {
            self.joinet_zeroes = 0;
            if usb_charging && self.joinet_last == Some(0) && sample.is_some() {
                self.joinet_recovery += 1;
                if self.joinet_recovery < 3 { return Some(0); }
            }
            self.joinet_recovery = 0;
        }
        self.joinet_last = sample;
        sample
    }

    pub fn sample(&mut self, estimate: Option<u32>) -> Option<u32> {
        let Some(value) = estimate.filter(|v| *v <= 100) else {
            self.history.clear(); self.shown = None; return None;
        };
        if self.history.len() == 8 { self.history.pop_front(); }
        self.history.push_back(value);
        let total: u32 = self.history.iter().sum();
        let count = self.history.len() as u32;
        let average = total as f32 / count as f32;
        // Hysteresis wider than half a displayed step prevents 21/22 jitter;
        // a sustained one-point change still crosses the 0.75-point threshold.
        if self.shown.is_none_or(|old| (average - old as f32).abs() >= 0.75) {
            self.shown = Some((total + count/2)/count);
        }
        self.shown
    }
}

pub const EDGE: i32 = 24;
pub const SLOP: i32 = 18;
pub fn swipe_up(start: (i32,i32), end: (i32,i32), height: i32) -> bool {
    let rise = start.1 - end.1;
    rise >= 64.max(height/8) && rise > (end.0-start.0).abs()*2
}
pub fn swipe_right(start: (i32,i32), end: (i32,i32), width: i32) -> bool {
    let run = end.0-start.0;
    run >= 72.max(width/10) && run > (end.1-start.1).abs()*2
}
pub fn scroll_offset(start: i32, dy: i32, content: i32, viewport: i32) -> i32 {
    (start - dy).clamp(0, (content - viewport).max(0))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn joinet_confirms_transient_zeroes_but_reports_empty_without_delay() {
        let mut display = BatteryDisplay::default();
        let high = Some(3_822_000);
        assert_eq!(display.joinet_capacity(Some(0),high,false),None);
        for _ in 0..10 {
            assert_eq!(display.joinet_capacity(Some(32),high,false),Some(32));
            assert_eq!(display.joinet_capacity(Some(0),high,false),Some(32));
        }
        assert_eq!(display.joinet_capacity(Some(0),high,false),Some(32));
        assert_eq!(display.joinet_capacity(Some(0),high,false),Some(0));
        for uv in [3_300_000, 3_267_000] {
            assert_eq!(display.joinet_capacity(Some(5),high,false),Some(5));
            assert_eq!(display.joinet_capacity(Some(0),Some(uv),false),Some(0));
        }
        assert_eq!(display.joinet_capacity(Some(30),high,false),Some(30));
        assert_eq!(display.joinet_capacity(None,None,false),None);
        assert_eq!(display.joinet_capacity(Some(0),high,false),None);
    }
    #[test]
    fn estimate_holds_on_alternation_but_follows_a_sustained_change() {
        for first in [21,22] {
            let mut s=BatteryDisplay::default();assert_eq!(s.sample(Some(first)),Some(first));
            for i in 0..80 {assert_eq!(s.sample(Some(if i%2==0 {43-first}else{first})),Some(first));}
            for _ in 0..8 {s.sample(Some(28));}assert_eq!(s.sample(Some(28)),Some(28));
            assert_eq!(s.sample(None),None);assert_eq!(s.sample(Some(5)),Some(5));
            assert_eq!(s.sample(Some(101)),None);
        }
    }
    #[test]
    fn scrolling_is_continuous_bounded_and_only_for_overflow() {
        assert_eq!(scroll_offset(0,-100,448,494),0);
        assert_eq!(scroll_offset(0,-17,448,374),17);
        assert_eq!(scroll_offset(17,-500,448,374),74);
        assert_eq!(scroll_offset(74,100,448,374),0);
    }
    #[test]
    fn edge_directions_require_distance_and_axis_dominance() {
        assert!(swipe_up((512,599),(500,475),600));
        assert!(!swipe_up((512,599),(400,480),600));
        assert!(swipe_right((10,300),(140,310),1024));
        assert!(!swipe_right((10,300),(140,470),1024));
        assert!(!swipe_right((10,300),(30,300),1024));
    }
}
