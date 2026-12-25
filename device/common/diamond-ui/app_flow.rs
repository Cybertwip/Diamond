// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The same app surface travels from the viewport to a card and off the top.
//! Only the app pixels are retained, in RAM, while its supervisor is alive.
use super::{Rect, Screen, APP_TOP};
use std::sync::Arc;

const OPEN: f32 = 0.;
const CARD: f32 = 1.;
const AWAY: f32 = 2.;

#[derive(Default)]
pub(super) struct Flow {
    pixels: Option<Arc<Vec<u8>>>,
    parked: Option<diamond_j36::hyper64::Frame>,
    gpu: bool,
    startup_phase: f32,
    position: f32,
    target: f32,
    dragging: bool,
    horizontal: f32,
}

impl Flow {
    pub fn draw_startup(&mut self, screen: &mut Screen, phase: f32) {
        self.startup_phase = phase;
        super::native_splash::draw_application_spinner(screen, phase);
    }

    pub fn freeze(&mut self, pixels: Option<Arc<Vec<u8>>>) {
        if pixels.is_some() { self.parked = None; self.pixels = pixels; }
    }

    pub fn park(&mut self) {
        if let Some(pixels) = self.pixels.take() {
            self.parked = Some(diamond_j36::hyper64::Frame::park(pixels, self.gpu));
        }
    }

    pub fn showing_app(&self) -> bool { self.position == OPEN && self.target == OPEN }
    pub fn moving(&self) -> bool { !self.dragging && (self.position != self.target || self.horizontal != 0.) }
    pub fn slide(&mut self,direction:i32) {
        self.position=CARD;
        self.overview();
        self.horizontal=direction.signum() as f32 * 0.72;
    }
    pub fn returning(&self) -> bool { self.target == AWAY && self.position < AWAY }
    pub fn progress_home(&self) -> f32 { (self.position - CARD).clamp(0., 1.) }

    pub fn drag_app(&mut self, rise: i32, height: i32) {
        self.dragging = true;
        self.position = (rise as f32 / (height as f32 * 0.45)).clamp(OPEN, CARD);
    }

    pub fn drag_card(&mut self, rise: i32, height: i32) {
        self.dragging = true;
        self.position = CARD + (rise as f32 / (height as f32 * 0.88)).clamp(0., 1.);
    }

    pub fn release(&mut self) { self.dragging = false; }
    pub fn select(&mut self) { self.release(); self.target = OPEN; }
    pub fn overview(&mut self) { self.release(); self.target = CARD; }
    pub fn dismiss(&mut self) { self.release(); self.target = AWAY; }

    pub fn advance(&mut self, dt: f32, retained: bool) {
        // A time-based ease out. Limit the first delta after a static screen
        // so the first frame cannot consume the entire transition.
        if self.moving() {
            self.horizontal *= (-19. * dt.min(0.04)).exp();
            if self.horizontal.abs()<0.003 {self.horizontal=0.;}
            self.position += (self.target - self.position) * (1. - (-22. * dt.min(0.04)).exp());
            if (self.position - self.target).abs() < 0.004 { self.position = self.target; }
        }
        if self.showing_app() || (!retained && self.position == AWAY) {
            self.pixels = None;
            self.parked = None;
        }
    }

    fn bounds(&self, w: i32, h: i32) -> Rect {
        let space = h - APP_TOP;
        let scale = 1. - 0.25 * self.position.min(CARD);
        let width = (w as f32 * scale).round() as i32;
        let height = (space as f32 * scale).round() as i32;
        Rect { x: (w-width)/2 + (self.horizontal*w as f32).round() as i32, y: APP_TOP + (space-height)/2
            - (h as f32 * self.progress_home()).round() as i32, w: width, h: height }
    }

    pub fn draw(&mut self, screen: &mut Screen) -> Rect {
        self.gpu = screen.gpu.is_some();
        if let Some(mut frame) = self.parked.take() {
            self.pixels = frame.pixels().cloned();
        }
        let (width, height) = (screen.width, screen.height);
        let rect = self.bounds(width as i32, height as i32);
        // Before the first guest frame the spinner is the app's surface.
        // Recreate just that layer at the displayed phase on the first swipe.
        // This works with GPU scanout and never captures system overlays.
        if self.pixels.is_none() {
            if let Ok(file) = screen.file.try_clone() {
                let mut startup = super::new_screen(file, width, height);
                startup.light = screen.light;
                super::native_splash::draw_application_spinner(&mut startup, self.startup_phase);
                startup.pixels.drain(..APP_TOP as usize * startup.stride);
                self.pixels = Some(Arc::new(startup.pixels));
            }
        }
        super::view::app_card(screen, super::view::Rect{x:rect.x,y:rect.y,w:rect.w,h:rect.h},
            self.pixels.as_ref(), height-APP_TOP as usize, width*4, true);
        rect
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn swipe_carries_startup_surface_until_first_guest_frame() {
        for (w,h) in [(1024,600),(600,1024),(640,480)] {
            let mut screen=super::super::new_screen(std::fs::File::open("/dev/null").unwrap(),w,h);
            let mut flow=Flow::default();
            flow.draw_startup(&mut screen, 0.83);
            let expected=screen.pixels[APP_TOP as usize*screen.stride..].to_vec();
            screen.pixels.fill(0x5a); // intervening overlays aren't part of the preview
            flow.drag_app(110,h as i32);
            let rect=flow.draw(&mut screen);
            assert!(rect.w<w as i32);
            let frozen=flow.pixels.clone().unwrap();
            assert_eq!(frozen.as_ref(),&expected);
            flow.overview();
            flow.advance(0.04,true);
            flow.draw(&mut screen);
            assert!(Arc::ptr_eq(flow.pixels.as_ref().unwrap(), &frozen));
            let guest=Arc::new(vec![0x12;expected.len()]);
            flow.freeze(Some(guest.clone()));
            flow.draw(&mut screen);
            assert!(Arc::ptr_eq(flow.pixels.as_ref().unwrap(), &guest));
            flow.select();
            for _ in 0..20 { flow.advance(0.04,false); }
            assert!(flow.pixels.is_none());
        }
    }
}
