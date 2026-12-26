// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Keep input/service polling independent of redraw frequency. Static pages
// have no scanout work until something visible changes.
use std::time::{Duration,Instant};

pub const POLL_INTERVAL:Duration=Duration::from_millis(8);
pub const FRAME_INTERVAL:Duration=Duration::from_nanos(16_666_667);

// Cumulative CPU ticks from the two processes we own. This lets a host
// separate display work from total CPU usage without listing applications.
fn ticks(stat: &str) -> Option<u64> {
    // comm (field 2) can contain both spaces and right parentheses.
    let mut fields = stat.rsplit_once(')')?.1.split_whitespace();
    let user: u64 = fields.nth(11)?.parse().ok()?; // utime, field 14
    user.checked_add(fields.next()?.parse().ok()?)
}

pub fn process_ticks(pid: u32) -> Option<u64> {
    ticks(&std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?)
}

pub struct FrameClock { dirty:bool, next:Instant, interval:Duration, completed:u64, submitted:u64 }
impl FrameClock {
    pub fn new(now:Instant)->Self {Self{dirty:true,next:now,interval:FRAME_INTERVAL,completed:0,submitted:0}}
    // A completed KMS flip already waits for vblank. Adding a software frame afterwards
    // halves the animation rate and adds avoidable touch latency.
    pub fn hardware_pacing(&mut self,enabled:bool){self.interval=if enabled{Duration::ZERO}else{FRAME_INTERVAL};self.dirty=true;}
    pub fn invalidate(&mut self){self.dirty=true;}
    pub fn needs_redraw(&self)->bool { self.dirty }
    pub fn due(&self,now:Instant,animated:bool)->bool {(self.dirty||animated)&&now>=self.next}
    // Dirty content stays queued until the display can accept it. Otherwise a
    // permanently unconfirmed KMS owner would spend the remaining boot painting
    // full CPU frames that cannot be presented, starving useful diagnostics.
    pub fn due_if_visible(&self,now:Instant,animated:bool,can_present:bool)->bool {
        can_present&&self.due(now,animated)
    }
    // Two 8 ms service polls leave less than a millisecond before a 60 Hz
    // software frame. A third full poll would push that frame out to 24 ms.
    // Hardware-paced displays already wake on completion of the pending flip.
    pub fn poll_wait(&self,now:Instant,budget:Duration,animated:bool,can_present:bool)->Duration {
        if can_present && !self.interval.is_zero() && (self.dirty || animated) {
            budget.min(self.next.saturating_duration_since(now))
        } else {
            budget
        }
    }
    pub fn submitted(&mut self,started:Instant){self.dirty=false;self.next=started+self.interval;self.submitted=self.submitted.saturating_add(1);}
    pub fn completed(&mut self){self.completed=self.completed.saturating_add(1);}
    pub fn presented(&mut self,started:Instant){self.submitted(started);self.completed();}
    pub fn completed_frames(&self)->u64{self.completed}
    pub fn submitted_frames(&self)->u64{self.submitted}
}

/// Longest individual piece of pre-render work since the last report.
/// The input worker can overlap several frames, so report it separately.
#[derive(Default)]
pub struct ServicePeak {
    pub name: &'static str,
    pub duration: Duration,
}
impl ServicePeak {
    pub fn record(&mut self, previous: &mut Instant, name: &'static str, now: Instant) {
        let elapsed = now.saturating_duration_since(*previous);
        *previous = now;
        if elapsed > self.duration {
            self.name = name;
            self.duration = elapsed;
        }
    }
}

/// Time between received GPU completions during continuous Home animation.
/// Page transitions, static screens and renderer restarts end the sample.
#[derive(Default)]
pub struct HomeTiming {
    previous: Option<Instant>,
    samples: u32,
    over_25ms: u32,
    longest: Duration,
}
impl HomeTiming {
    pub fn observe(&mut self, now: Instant, active: bool, completed: bool) {
        if !active {
            self.previous = None;
        } else if completed {
            if let Some(previous) = self.previous.replace(now) {
                let gap = now.duration_since(previous);
                self.samples += 1;
                self.over_25ms += u32::from(gap > Duration::from_millis(25));
                self.longest = self.longest.max(gap);
            }
        }
    }
    pub fn report(&mut self) -> (u32, u32, f64) {
        let report = (self.samples, self.over_25ms, self.longest.as_secs_f64() * 1000.);
        self.samples = 0;
        self.over_25ms = 0;
        self.longest = Duration::ZERO;
        report
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn cpu_ticks_exclude_children_and_tolerate_spaces_in_comm() {
        assert_eq!(ticks("12 (a ) name) R 1 2 3 4 5 6 7 8 9 10 41 7 100 200"),Some(48));
        assert_eq!(ticks("12 (a) R 1"),None);
    }
    #[test]
    fn service_peak_attributes_a_pause_to_its_own_stage() {
        let mut peak = ServicePeak::default();
        let start = Instant::now();
        let mut last = start;
        for (name,ms) in [("heartbeat",1), ("input",94), ("events",96)] {
            peak.record(&mut last,name,start+Duration::from_millis(ms));
        }
        assert_eq!((peak.name,peak.duration),("input",Duration::from_millis(93)));
    }

    #[test]
    fn home_gaps_exclude_static_pages_and_span_report_boundaries() {
        let start = Instant::now();
        let mut timing = HomeTiming::default();
        let at = |ms| start + Duration::from_millis(ms);
        timing.observe(start, true, true);
        timing.observe(at(2), true, false);
        timing.observe(at(18), true, true);
        let (samples, late, max) = timing.report();
        assert_eq!((samples, late, max.round() as u32), (1, 0, 18));
        timing.observe(at(54), true, true);
        timing.observe(at(57), false, false);
        timing.observe(at(6000), true, true);
        let (samples, late, max) = timing.report();
        assert_eq!((samples, late, max.round() as u32), (1, 1, 36));
    }
    #[test]
    fn idle_never_redraws_and_input_can_request_a_bounded_next_frame(){
        let now=Instant::now();let mut clock=FrameClock::new(now);
        assert!(clock.due(now,false));clock.presented(now);
        for ms in [8,33,100,1000,60_000]{assert!(!clock.due(now+Duration::from_millis(ms),false));}
        clock.invalidate();assert!(!clock.due(now+POLL_INTERVAL,false));
        assert!(clock.due(now+FRAME_INTERVAL,false));
        clock.presented(now+FRAME_INTERVAL);
        assert!(!clock.due(now+FRAME_INTERVAL+FRAME_INTERVAL-Duration::from_nanos(1),true));
        assert!(clock.due(now+FRAME_INTERVAL+FRAME_INTERVAL,true));
    }
    #[test]
    fn animated_software_frames_wake_at_the_deadline_between_service_polls(){
        let start=Instant::now();
        let mut clock=FrameClock::new(start);
        let mut now=start;
        for frame in 1..=60 {
            clock.presented(now);
            for expected in [POLL_INTERVAL,POLL_INTERVAL,Duration::from_nanos(666_667)] {
                assert!(!clock.due(now,true));
                let wait=clock.poll_wait(now,POLL_INTERVAL,true,true);
                assert_eq!(wait,expected);
                now+=wait;
            }
            assert_eq!(now,start+FRAME_INTERVAL*frame);
            assert!(clock.due(now,true));
        }
    }
    #[test]
    fn redraw_shortens_only_a_visible_software_wait(){
        let start=Instant::now();
        let mut clock=FrameClock::new(start);
        clock.presented(start);
        let budget=Duration::from_millis(3);
        let remaining=Duration::from_micros(400);
        let now=start+FRAME_INTERVAL-remaining;
        assert_eq!(clock.poll_wait(now,budget,false,true),budget);
        clock.invalidate();
        assert_eq!(clock.poll_wait(now,budget,false,true),remaining);
        assert_eq!(clock.poll_wait(now,budget,true,false),budget);
        assert_eq!(clock.poll_wait(now+budget,budget,false,true),Duration::ZERO);
        clock.hardware_pacing(true);
        assert_eq!(clock.poll_wait(now+budget,budget,true,true),budget);
    }
    #[test]
    fn blocked_scanout_does_not_paint_and_keeps_invalidation_until_released(){
        let now=Instant::now();
        let mut clock=FrameClock::new(now);
        clock.presented(now);
        clock.invalidate();
        for sec in [1, 60, 600, 3_600, 10_800] {
            assert!(!clock.due_if_visible(now+Duration::from_secs(sec),true,false));
        }
        let recovered=now+Duration::from_secs(10_800);
        assert!(clock.due_if_visible(recovered,false,true));
        clock.presented(recovered);
        assert!(!clock.due_if_visible(recovered+FRAME_INTERVAL,false,true));
    }
    #[test]
    fn async_submit_does_not_count_as_present_and_completion_preserves_new_dirty_state(){
        let now=Instant::now();let mut clock=FrameClock::new(now);
        clock.hardware_pacing(true);clock.submitted(now);
        assert_eq!(clock.completed_frames(),0);assert!(!clock.due(now,false));
        clock.invalidate();clock.completed();
        assert_eq!(clock.completed_frames(),1);assert!(clock.due(now,false));
    }
    #[test]
    fn completed_gpu_flip_does_not_wait_an_extra_software_frame(){
        let now=Instant::now();let mut clock=FrameClock::new(now);clock.hardware_pacing(true);clock.presented(now);
        assert!(!clock.due(now,false));assert!(clock.due(now,true));
        clock.hardware_pacing(false);clock.presented(now);
        assert!(!clock.due(now+POLL_INTERVAL,true));assert!(clock.due(now+FRAME_INTERVAL,true));
    }
}
