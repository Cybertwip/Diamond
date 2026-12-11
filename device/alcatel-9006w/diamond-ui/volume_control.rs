// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// UI-only state. Exactly one mixer action may be outstanding; newer input
// replaces the pending absolute level, never queues a relative mixer command.
use std::time::{Duration, Instant};

pub(super) const MAX_GAIN: u32 = 84; // Existing verified 0 dB limit.
const STEP: u32 = 4;
const DISPLAY_TIME: Duration = Duration::from_secs(2);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) struct Level {
    pub gain: u32,
    pub muted: bool,
}
impl Level {
    pub fn percent(self) -> u32 {
        if self.muted { 0 } else { (self.gain.min(MAX_GAIN)*100 + MAX_GAIN/2)/MAX_GAIN }
    }
}

#[derive(Default)]
pub(super) struct Control {
    desired: Option<u32>,
    in_flight: Option<u32>,
    shown: Option<Level>,
    until: Option<Instant>,
}
impl Control {
    pub fn visible(&self, now: Instant) -> bool {
        self.until.is_some_and(|until| now < until)
    }
    pub fn displayed(&self, observed: Option<Level>, now: Instant) -> Option<Level> {
        if self.visible(now) || self.in_flight.is_some() || self.desired.is_some() { self.shown } else { observed }
    }
    fn request(&mut self, gain: u32, current: Level, now: Instant) {
        let gain = gain.min(MAX_GAIN);
        // Always renew the bar, even when already at an endpoint. An in-flight
        // request for the same level satisfies the latest input on completion.
        if self.in_flight == Some(gain) {
            self.desired = None;
        } else if self.in_flight.is_some() || self.desired.is_some() || current.gain != gain || current.muted {
            self.desired = Some(gain);
        }
        self.shown = Some(Level { gain, muted: false });
        self.until = Some(now + DISPLAY_TIME);
    }
    fn unavailable(&mut self, now: Instant) {
        self.shown = None;
        self.until = Some(now + DISPLAY_TIME);
    }
    pub fn step(&mut self, up: bool, observed: Option<Level>, now: Instant) {
        let Some(current) = self.displayed(observed, now).or(observed) else { self.unavailable(now); return; };
        let gain = if up { current.gain.saturating_add(STEP).min(MAX_GAIN) } else { current.gain.saturating_sub(STEP) };
        self.request(gain, current, now);
    }
    pub fn set_percent(&mut self, percent: u32, observed: Option<Level>, now: Instant) {
        let Some(current) = self.displayed(observed, now).or(observed) else { self.unavailable(now); return; };
        self.request((percent.min(100)*MAX_GAIN + 50)/100, current, now);
    }
    pub fn next(&mut self) -> Option<u32> {
        if self.in_flight.is_some() { return None; }
        let gain = self.desired.take()?;
        self.in_flight = Some(gain);
        Some(gain)
    }
    pub fn complete(&mut self, gain: u32, success: bool, now: Instant) {
        if self.in_flight != Some(gain) { return; }
        self.in_flight = None;
        if !success {
            // Do not keep sending gain commands to a failed or missing card.
            self.desired = None;
            self.unavailable(now);
        } else if self.desired.is_none() {
            self.shown = Some(Level { gain, muted: false });
            // Visibility is timed from input, not from mixer completion.
            // Slow I/O never keeps the overlay open indefinitely.
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn level(gain: u32) -> Option<Level> { Some(Level { gain, muted: false }) }
    #[test]
    fn rapid_presses_coalesce_to_latest_absolute_level() {
        let now = Instant::now(); let mut c = Control::default();
        c.step(true, level(20), now); assert_eq!(c.next(), Some(24));
        for _ in 0..8 { c.step(true, level(20), now); }
        assert_eq!(c.displayed(level(20), now), level(56));
        assert_eq!(c.next(), None);
        c.complete(24, true, now); assert_eq!(c.displayed(level(24), now), level(56));
        assert_eq!(c.next(), Some(56)); c.complete(56, true, now);
        assert_eq!(c.next(), None); assert!(!c.visible(now + DISPLAY_TIME));
    }
    #[test]
    fn reversal_and_endpoints_do_not_leave_stale_work() {
        let now = Instant::now(); let mut c = Control::default();
        c.step(true, level(80), now); assert_eq!(c.next(), Some(84));
        c.step(false, level(80), now); c.step(true, level(80), now);
        c.complete(84, true, now); assert_eq!(c.next(), None);
        c.step(true, level(84), now); assert_eq!(c.next(), None);
        assert_eq!(c.displayed(None, now).unwrap().percent(), 100);
    }
    #[test]
    fn touch_targets_are_absolute_and_clamped() {
        let now = Instant::now(); let mut c = Control::default();
        c.set_percent(50, level(12), now); assert_eq!(c.next(), Some(42));
        c.set_percent(400, level(12), now); c.complete(42, true, now);
        assert_eq!(c.next(), Some(MAX_GAIN)); c.complete(MAX_GAIN, true, now);
        c.set_percent(0, level(MAX_GAIN), now); assert_eq!(c.next(), Some(0));
    }
    #[test]
    fn failure_drops_pending_work_and_shows_unavailable() {
        let now = Instant::now(); let mut c = Control::default();
        c.step(true, level(20), now); assert_eq!(c.next(), Some(24));
        c.step(true, level(20), now); c.complete(24, false, now);
        assert_eq!(c.next(), None); assert_eq!(c.displayed(level(20), now), None);
        assert!(c.visible(now)); assert!(!c.visible(now + DISPLAY_TIME));
    }
    #[test]
    fn visibility_expires_even_during_slow_mixer_and_new_press_keeps_latest_target() {
        let now=Instant::now();let mut c=Control::default();
        c.step(true,level(20),now);assert_eq!(c.next(),Some(24));
        let later=now+Duration::from_secs(3);assert!(!c.visible(later));
        c.step(true,level(20),later);assert_eq!(c.displayed(level(20),later),level(28));
        c.complete(24,true,later);assert_eq!(c.next(),Some(28));
        c.complete(28,true,later+Duration::from_secs(3));
        assert!(!c.visible(later+Duration::from_secs(3)));
    }
    #[test]
    fn mute_preserves_existing_gain_step_semantics() {
        let now = Instant::now(); let mut c = Control::default();
        c.step(true, Some(Level { gain: 40, muted: true }), now);
        assert_eq!(c.next(), Some(44));
    }
}
