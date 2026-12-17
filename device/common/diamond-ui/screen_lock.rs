// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Runtime screen standby. This blocks input, not access to device data; it
//! does not suspend Linux or start/stop the foreground application.
use super::{backlight_directory, brightness_at, fit_text, text_width, touch_policy, Screen, Touch};
use std::{fs, io, path::{Path, PathBuf}, time::{Duration, Instant}};

const PEEK_TIME: Duration = Duration::from_secs(15);
const GESTURE_TIME: Duration = Duration::from_secs(2);
const WAKE_FALLBACK: Duration = Duration::from_secs(1);

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum View {
    #[default]
    Awake,
    Dark,
    Peek,
}

#[derive(Default)]
pub struct Lock {
    view: View,
    until: Option<Instant>,
    touch: Option<((i32, i32), Instant)>,
    changed_at: Option<Instant>,
    after_submission: Option<u64>,
}

impl Lock {
    pub fn view(&self) -> View { self.view }
    pub fn dark_frame_visible(&self) -> bool {
        self.view == View::Dark && self.changed_at.is_none()
    }
    pub fn captures_input(&self) -> bool {
        self.view != View::Awake || self.changed_at.is_some()
    }
    fn enter(&mut self, view: View, now: Instant) {
        self.view = view;
        self.until = (view == View::Peek).then(|| now + PEEK_TIME);
        self.touch = None;
        self.changed_at = Some(now);
        self.after_submission = None;
    }
    pub fn lock(&mut self, now: Instant) { self.enter(View::Dark, now); }
    pub fn power(&mut self, now: Instant) {
        if self.view != View::Awake { self.enter(View::Awake, now); }
    }
    pub fn activity(&mut self, now: Instant) {
        match self.view {
            View::Dark => self.enter(View::Peek, now),
            View::Peek => self.until = Some(now + PEEK_TIME),
            View::Awake => {}
        }
    }
    pub fn touch(&mut self, event: Touch, height: i32, display_accepts_touch: bool, now: Instant) {
        match event {
            Touch::Down(x, y) => {
                // The wake contact itself is never an unlock; a fresh swipe
                // starts in the lower half of an acknowledged lock frame.
                let can_start = self.view == View::Peek && self.changed_at.is_none()
                    && display_accepts_touch && y >= height / 2;
                self.activity(now);
                self.touch = can_start.then_some(((x, y), now));
            },
            Touch::Move(_, _) => {}
            Touch::Cancel => self.touch = None,
            Touch::Up(x, y) => {
                if let Some((start, at)) = self.touch.take() {
                    if display_accepts_touch && now.saturating_duration_since(at) <= GESTURE_TIME
                        && touch_policy::swipe_up(start, (x, y), height) {
                        self.enter(View::Awake, now);
                    }
                }
            },
        }
    }
    pub fn tick(&mut self, now: Instant) -> bool {
        if self.until.is_some_and(|until| now >= until) {
            self.enter(View::Dark, now);
            return true;
        }
        false
    }
    pub fn submitted(&mut self, prior_frames: u64) {
        if self.changed_at.is_some() {
            // A fallback CPU submission may replace an earlier failed GPU
            // attempt with fewer frames ahead of it.
            self.after_submission = Some(self.after_submission.map_or(prior_frames, |old| old.min(prior_frames)));
        }
    }
    pub fn acknowledge(&mut self, completed: u64) -> bool {
        if self.after_submission.is_some_and(|expected| completed > expected) {
            self.changed_at = None;
            self.after_submission = None;
            return true;
        }
        false
    }
    pub fn may_restore_light(&self, now: Instant) -> bool {
        self.view != View::Dark && self.changed_at.is_none()
            // An explicit unlock may relight the panel for recovery if its
            // renderer failed. A peek may not expose the old scanout.
            || self.view == View::Awake && self.changed_at.is_some_and(
                |at| now.saturating_duration_since(at) >= WAKE_FALLBACK)
    }
}

enum Restore {
    Brightness(PathBuf, u32),
    Power(PathBuf),
}

#[derive(Default)]
pub struct Backlight(Option<Restore>);

impl Backlight {
    pub fn dim(&mut self, class_root: &Path) -> io::Result<()> {
        if self.0.is_some() { return Ok(()); }
        let directory = backlight_directory(class_root)?;
        // The stock ATC260x power driver tracks the Actions backlight's
        // bl_power state, independently of its requested PWM brightness.
        // Leave the board's USB detection and current policy to that driver.
        if super::J13 && directory == class_root.join("backlight/act_pwm_backlight") {
            let power = directory.join("bl_power");
            if fs::read_to_string(&power).is_ok_and(|s| s.trim() == "0") &&
                fs::write(&power, "4\n").is_ok() { // FB_BLANK_POWERDOWN
                self.0 = Some(Restore::Power(power));
                return Ok(());
            }
        }
        let (current, _) = brightness_at(&directory)?;
        if current <= 1 { return Ok(()); }
        // Use a black frame plus minimum nonzero PWM on Pixi. A missing
        // userspace release or unverified PMIC wake cannot strand a fully
        // disabled panel. The runtime applies no suspend-to-RAM mode.
        fs::write(directory.join("brightness"), "1\n")?;
        self.0 = Some(Restore::Brightness(directory, current));
        Ok(())
    }
    pub fn restore(&mut self) -> io::Result<()> {
        match self.0.as_ref() {
            None => return Ok(()),
            Some(Restore::Power(path)) => fs::write(path, "0\n")?,
            Some(Restore::Brightness(directory, saved)) => {
                let (_, max) = brightness_at(directory)?;
                fs::write(directory.join("brightness"), format!("{}\n", (*saved).min(max)))?;
            }
        }
        self.0 = None;
        Ok(())
    }
}
impl Drop for Backlight {
    fn drop(&mut self) { let _ = self.restore(); }
}

pub fn draw(screen: &mut Screen, view: View, clock: &str, battery: &str, touch: bool) {
    let (w, h) = (screen.width as i32, screen.height as i32);
    screen.light = false;
    if view == View::Dark {
        screen.rect(0, 0, w, h, 0x000000);
        return;
    }
    screen.rounded_gradient(0, 0, w, h, 0, 0x1b2431, 0x090c12);
    let cx = w / 2;
    let icon_y = h / 4 - 12;
    screen.rounded(cx - 11, icon_y, 22, 24, 8, 0xacc5e4);
    screen.rounded(cx - 7, icon_y + 4, 14, 17, 5, 0x202b3d);
    screen.rounded(cx - 17, icon_y + 12, 34, 26, 5, 0xd8e8f9);
    screen.rounded(cx - 2, icon_y + 21, 4, 9, 2, 0x24334a);
    centered(screen, h / 2 - 48, clock, 4, 0xecf5ff);
    let percent = super::view::battery_percent(battery).map(|level| format!("{level}%"));
    centered(screen, h / 2, percent.as_deref().unwrap_or(battery), 2, 0xa9bdd8);
    centered(screen, h - 96, "SCREEN LOCKED", 2, 0xebf0f6);
    centered(screen, h - 63, if touch { "SWIPE UP OR PRESS POWER" } else { "PRESS POWER TO RESUME" }, 1, 0xa9bdd8);
    if touch { screen.rounded(cx - 36, h - 29, 72, 4, 2, 0x9eacc0); }
}
fn centered(screen: &mut Screen, y: i32, text: &str, scale: i32, color: u32) {
    let text = fit_text(text, scale, screen.width as i32 - 48);
    let x = (screen.width as i32 - text_width(&text, scale)) / 2;
    screen.text_case(x, y, &text, scale, color);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dark_frame_stops_redraws_only_after_its_own_flip() {
        let mut lock = Lock::default();
        let now = Instant::now();
        lock.lock(now);
        assert!(!lock.dark_frame_visible());
        lock.submitted(5);
        assert!(!lock.acknowledge(5));
        assert!(!lock.dark_frame_visible());
        assert!(lock.acknowledge(6));
        assert!(lock.dark_frame_visible());
        lock.activity(now);
        assert!(!lock.dark_frame_visible());
        assert!(lock.tick(now + PEEK_TIME));
        assert!(!lock.dark_frame_visible());
        lock.submitted(7);
        assert!(lock.acknowledge(8));
        assert!(lock.dark_frame_visible());
        lock.power(now + PEEK_TIME);
        assert!(!lock.dark_frame_visible());
    }

    #[test]
    fn preview_times_out_and_power_wakes_from_either_locked_state() {
        let now = Instant::now();
        let mut lock = Lock::default();
        lock.lock(now);
        assert_eq!(lock.view(), View::Dark);
        assert!(lock.captures_input());
        lock.activity(now);
        assert_eq!(lock.view(), View::Peek);
        assert!(!lock.tick(now + PEEK_TIME - Duration::from_millis(1)));
        assert!(lock.tick(now + PEEK_TIME));
        assert_eq!(lock.view(), View::Dark);
        lock.power(now + PEEK_TIME);
        assert_eq!(lock.view(), View::Awake);
        assert!(lock.captures_input(), "require a fresh displayed frame before app input");
        lock.submitted(8);
        assert!(!lock.acknowledge(8));
        assert!(lock.acknowledge(9));
        assert!(!lock.captures_input());
    }

    #[test]
    fn wake_touch_is_consumed_and_fresh_visible_swipe_unlocks() {
        let now = Instant::now();
        let mut lock = Lock::default();
        lock.lock(now);
        lock.touch(Touch::Down(160, 430), 480, true, now);
        lock.submitted(4);
        assert!(lock.acknowledge(5));
        lock.touch(Touch::Up(160, 260), 480, true, now);
        assert_eq!(lock.view(), View::Peek, "wake touch must not double as unlock");
        lock.touch(Touch::Down(160, 430), 480, true, now);
        lock.touch(Touch::Cancel, 480, true, now);
        lock.touch(Touch::Up(160, 260), 480, true, now);
        assert_eq!(lock.view(), View::Peek);
        lock.touch(Touch::Down(160, 430), 480, true, now);
        lock.touch(Touch::Up(163, 250), 480, true, now + Duration::from_millis(100));
        assert_eq!(lock.view(), View::Awake);
        assert!(lock.captures_input());
    }

    #[test]
    fn backlight_stays_dim_until_a_real_frame_or_explicit_recovery_unlock() {
        let now = Instant::now();
        let mut lock = Lock::default();
        lock.lock(now);
        lock.activity(now);
        lock.submitted(14);
        assert!(!lock.acknowledge(14));
        assert!(!lock.may_restore_light(now + WAKE_FALLBACK));
        assert!(lock.acknowledge(15));
        assert!(lock.may_restore_light(now));
        lock.lock(now);
        lock.power(now);
        assert!(!lock.may_restore_light(now));
        assert!(lock.may_restore_light(now + WAKE_FALLBACK));
        assert!(lock.captures_input(), "fallback illumination does not bypass the input gate");
    }
}
