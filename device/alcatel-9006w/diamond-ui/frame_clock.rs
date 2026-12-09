// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Keep input/service polling independent of redraw frequency. Static pages
// have no scanout work until something visible changes.
use std::time::{Duration,Instant};

pub const POLL_INTERVAL:Duration=Duration::from_millis(8);
pub const FRAME_INTERVAL:Duration=Duration::from_millis(33);

pub struct FrameClock { dirty:bool, next:Instant }
impl FrameClock {
    pub fn new(now:Instant)->Self {Self{dirty:true,next:now}}
    pub fn invalidate(&mut self){self.dirty=true;}
    pub fn due(&self,now:Instant,animated:bool)->bool {(self.dirty||animated)&&now>=self.next}
    pub fn presented(&mut self,started:Instant){self.dirty=false;self.next=started+FRAME_INTERVAL;}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn idle_never_redraws_and_input_can_request_a_bounded_next_frame(){
        let now=Instant::now();let mut clock=FrameClock::new(now);
        assert!(clock.due(now,false));clock.presented(now);
        for ms in [8,33,100,1000,60_000]{assert!(!clock.due(now+Duration::from_millis(ms),false));}
        clock.invalidate();assert!(!clock.due(now+POLL_INTERVAL,false));
        assert!(clock.due(now+FRAME_INTERVAL,false));
        clock.presented(now+FRAME_INTERVAL);
        assert!(!clock.due(now+Duration::from_millis(65),true));
        assert!(clock.due(now+Duration::from_millis(66),true));
    }
}
