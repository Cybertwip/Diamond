// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Boot-only volume chord policy shared by the J36 LK and early Linux init.
//! The caller supplies fresh onboard-key samples and a monotonic millisecond
//! clock. No storage access, reset or device discovery happens in this module.

pub const START_WINDOW_MS: u32 = 6_000;
pub const HOLD_MS: u32 = 2_000;
pub const RELEASE_WINDOW_MS: u32 = 8_000;
pub const RELEASE_STABLE_MS: u32 = 100;
pub const MAX_SAMPLE_GAP_MS: u32 = 250;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Keys {
    pub volume_up: bool,
    pub volume_down: bool,
    pub other: bool,
}

impl Keys {
    fn both(self) -> bool { self.volume_up && self.volume_down }
    fn released(self) -> bool { !self.volume_up && !self.volume_down }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action { Wait, Hold, Release, Request, Done }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum State {
    Waiting,
    Holding(u32),
    Release { armed: u32, since: Option<u32> },
    Done,
}

pub struct Chord {
    start: u32,
    last: Option<u32>,
    state: State,
}

impl Chord {
    pub const fn new(now: u32) -> Self {
        Self { start: now, last: None, state: State::Waiting }
    }

    /// An intervening edge breaks the continuous hold or release interval,
    /// even when a second edge restores the previous level before the next poll.
    pub fn interrupt_keys(&mut self) {
        self.state = match self.state {
            State::Holding(_) => State::Waiting,
            State::Release { armed, .. } => State::Release { armed, since: None },
            state => state,
        };
    }

    /// Lost input, SYN_DROPPED, removal or unreadable state disables this boot's
    /// attempt. Starting a new runtime must not silently re-arm it.
    pub fn cancel(&mut self) { self.state = State::Done; }

    pub fn sample(&mut self, now: u32, keys: Keys) -> Action {
        if self.state == State::Done { return Action::Done; }
        if keys.other || self.last.is_some_and(|last| now.wrapping_sub(last) > MAX_SAMPLE_GAP_MS) {
            self.cancel();
            return Action::Done;
        }
        self.last = Some(now);
        match self.state {
            State::Waiting => {
                if now.wrapping_sub(self.start) >= START_WINDOW_MS {
                    self.cancel();
                    Action::Done
                } else if keys.both() {
                    self.state = State::Holding(now);
                    Action::Hold
                } else { Action::Wait }
            }
            State::Holding(since) => {
                if now.wrapping_sub(self.start) > START_WINDOW_MS {
                    self.cancel();
                    Action::Done
                } else if !keys.both() {
                    self.state = State::Waiting;
                    Action::Wait
                } else if now.wrapping_sub(since) >= HOLD_MS {
                    self.state = State::Release { armed: now, since: None };
                    Action::Release
                } else { Action::Hold }
            }
            State::Release { armed, since } => {
                if now.wrapping_sub(armed) >= RELEASE_WINDOW_MS {
                    self.cancel();
                    Action::Done
                } else if !keys.released() {
                    self.state = State::Release { armed, since: None };
                    Action::Release
                } else if since.is_some_and(|time| now.wrapping_sub(time) >= RELEASE_STABLE_MS) {
                    self.cancel();
                    Action::Request
                } else {
                    self.state = State::Release { armed, since: since.or(Some(now)) };
                    Action::Release
                }
            }
            State::Done => Action::Done,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const BOTH: Keys = Keys { volume_up: true, volume_down: true, other: false };
    const NONE: Keys = Keys { volume_up: false, volume_down: false, other: false };

    fn hold(chord: &mut Chord, start: u32, duration: u32, keys: Keys) -> Action {
        let mut result = Action::Wait;
        for elapsed in (0..=duration).step_by(20) {
            result = chord.sample(start.wrapping_add(elapsed), keys);
        }
        result
    }

    #[test]
    fn keys_held_before_observer_starts_need_no_press_event() {
        let mut c = Chord::new(0);
        assert_eq!(hold(&mut c, 0, HOLD_MS - 20, BOTH), Action::Hold);
        assert_eq!(c.sample(HOLD_MS, BOTH), Action::Release);
        assert_eq!(hold(&mut c, HOLD_MS + 20, RELEASE_STABLE_MS, NONE), Action::Request);
        assert_eq!(c.sample(HOLD_MS + 140, NONE), Action::Done);
        assert_eq!(c.sample(HOLD_MS + 160, BOTH), Action::Done);
    }

    #[test]
    fn either_volume_key_alone_does_not_request() {
        for keys in [Keys { volume_up: true, ..NONE }, Keys { volume_down: true, ..NONE }, NONE] {
            let mut c = Chord::new(0);
            assert_eq!(hold(&mut c, 0, START_WINDOW_MS, keys), Action::Done);
        }
    }

    #[test]
    fn a_release_breaks_the_continuous_hold() {
        let mut c = Chord::new(0);
        hold(&mut c, 0, 1_000, BOTH);
        assert_eq!(c.sample(1_020, Keys { volume_up: false, ..BOTH }), Action::Wait);
        assert_eq!(hold(&mut c, 1_040, 1_980, BOTH), Action::Hold);
        assert_eq!(c.sample(3_040, BOTH), Action::Release);
    }

    #[test]
    fn queued_release_then_press_cannot_hide_a_hold_break() {
        let mut c = Chord::new(0);
        hold(&mut c, 0, 1_980, BOTH);
        c.interrupt_keys();
        assert_eq!(c.sample(2_000, BOTH), Action::Hold);
        assert_eq!(hold(&mut c, 2_020, 1_960, BOTH), Action::Hold);
        assert_eq!(c.sample(4_000, BOTH), Action::Release);
    }

    #[test]
    fn simultaneous_other_button_rejects_ghost_combinations() {
        let mut c = Chord::new(0);
        assert_eq!(c.sample(0, Keys { other: true, ..BOTH }), Action::Done);
        assert_eq!(c.sample(20, BOTH), Action::Done);
    }

    #[test]
    fn stuck_keys_do_not_reset_or_wait_forever() {
        let mut c = Chord::new(0);
        hold(&mut c, 0, HOLD_MS, BOTH);
        assert_eq!(hold(&mut c, HOLD_MS + 20, RELEASE_WINDOW_MS - 20, BOTH), Action::Done);
        assert_eq!(c.sample(HOLD_MS + RELEASE_WINDOW_MS + 20, NONE), Action::Done);
    }

    #[test]
    fn releasing_only_one_key_is_not_enough() {
        let mut c = Chord::new(0);
        hold(&mut c, 0, HOLD_MS, BOTH);
        assert_eq!(hold(&mut c, 2_020, 500, Keys { volume_up: false, ..BOTH }), Action::Release);
        assert_eq!(hold(&mut c, 2_540, RELEASE_STABLE_MS, NONE), Action::Request);
    }

    #[test]
    fn release_bounce_restarts_release_debounce() {
        let mut c = Chord::new(0);
        hold(&mut c, 0, HOLD_MS, BOTH);
        hold(&mut c, 2_020, 60, NONE);
        assert_eq!(c.sample(2_100, BOTH), Action::Release);
        assert_eq!(hold(&mut c, 2_120, 80, NONE), Action::Release);
        assert_eq!(c.sample(2_220, NONE), Action::Request);
    }

    #[test]
    fn queued_press_release_restarts_armed_release_debounce() {
        let mut c = Chord::new(0);
        hold(&mut c, 0, HOLD_MS, BOTH);
        hold(&mut c, 2_020, 80, NONE);
        c.interrupt_keys();
        assert_eq!(c.sample(2_120, NONE), Action::Release);
        assert_eq!(c.sample(2_200, NONE), Action::Release);
        assert_eq!(c.sample(2_220, NONE), Action::Request);
    }

    #[test]
    fn timer_wrap_is_supported() {
        let start = u32::MAX - 1_000;
        let mut c = Chord::new(start);
        assert_eq!(hold(&mut c, start, HOLD_MS, BOTH), Action::Release);
        assert_eq!(hold(&mut c, start.wrapping_add(HOLD_MS + 20), RELEASE_STABLE_MS, NONE), Action::Request);
    }

    #[test]
    fn missing_time_or_input_cannot_count_towards_hold() {
        let mut c = Chord::new(0);
        c.sample(0, BOTH);
        assert_eq!(c.sample(MAX_SAMPLE_GAP_MS + 1, BOTH), Action::Done);
        let mut c = Chord::new(0);
        c.sample(10, BOTH);
        assert_eq!(c.sample(9, BOTH), Action::Done);
        let mut c = Chord::new(0);
        c.sample(0, BOTH);
        c.cancel();
        assert_eq!(c.sample(20, BOTH), Action::Done);
    }

    #[test]
    fn starting_too_late_cannot_extend_the_startup_window() {
        let mut c = Chord::new(0);
        hold(&mut c, 0, 5_000, NONE);
        assert_eq!(hold(&mut c, 5_020, 1_000, BOTH), Action::Done);
    }
}
