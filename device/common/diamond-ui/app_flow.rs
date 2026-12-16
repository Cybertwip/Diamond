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
    position: f32,
    target: f32,
    dragging: bool,
}

impl Flow {
    pub fn freeze(&mut self, pixels: Option<Arc<Vec<u8>>>) {
        if pixels.is_some() { self.pixels = pixels; }
    }

    pub fn showing_app(&self) -> bool { self.position == OPEN && self.target == OPEN }
    pub fn moving(&self) -> bool { !self.dragging && self.position != self.target }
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
            self.position += (self.target - self.position) * (1. - (-22. * dt.min(0.04)).exp());
            if (self.position - self.target).abs() < 0.004 { self.position = self.target; }
        }
        if self.showing_app() || (!retained && self.position == AWAY) {
            self.pixels = None;
        }
    }

    fn bounds(&self, w: i32, h: i32) -> Rect {
        let space = h - APP_TOP;
        let scale = 1. - 0.25 * self.position.min(CARD);
        let width = (w as f32 * scale).round() as i32;
        let height = (space as f32 * scale).round() as i32;
        Rect { x: (w-width)/2, y: APP_TOP + (space-height)/2
            - (h as f32 * self.progress_home()).round() as i32, w: width, h: height }
    }

    pub fn draw(&self, screen: &mut Screen) -> Rect {
        let (width, height) = (screen.width, screen.height);
        let rect = self.bounds(width as i32, height as i32);
        super::view::app_card(screen, super::view::Rect{x:rect.x,y:rect.y,w:rect.w,h:rect.h},
            self.pixels.as_ref(), height-APP_TOP as usize, width*4, true);
        rect
    }
}
