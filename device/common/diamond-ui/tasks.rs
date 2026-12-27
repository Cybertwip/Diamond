// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The selected card owns the existing foreground fields. Other cards keep
//! their own supervisor, inputs, entry identity and last complete frame.
use super::{app_bridge, app_flow, App, Page, ParkedApp, PathBuf};

pub(super) struct Card {
    info: ParkedApp,
    library: Option<super::LibraryState>,
    return_page: Page,
    last_active: u64,
    session: Option<app_bridge::Session>,
    path: Option<PathBuf>,
    flow: app_flow::Flow,
}

impl App {
    // Swiping sideways rotates the card list. Only leaving a real foreground
    // app changes the return order, even for two guests of the same launcher.
    pub(super) fn record_foreground(&mut self) {
        self.last_active = 1 + self.cards.iter().map(|c| c.last_active).max().unwrap_or(0);
    }

    pub(super) fn free_slot(&self, id: &str) -> Option<u8> {
        // Xbox uses the original touch-state endpoint. USB Debug also uses
        // that slot and has its own exclusive start/stop lifecycle.
        let available = |slot| {
            !self
                .session
                .iter()
                .chain(self.cards.iter().filter_map(|c| c.session.as_ref()))
                .chain(self.retiring_apps.iter())
                .any(|s| s.slot == slot)
        };
        if id == "xbox" {
            return available(0).then_some(0);
        }
        (1..=6).find(|&s| available(s))
    }

    pub(super) fn save_card(&mut self) {
        let Some(info) = self.parked_app.take() else {
            return;
        };
        if let Some(session) = &mut self.session {
            session.pause_reader();
        }
        self.flow.park();
        self.cards.push(Card {
            info,
            library: self.parked_library.take(),
            return_page: self.app_return,
            last_active: self.last_active,
            session: self.session.take(),
            path: self.app_path.take(),
            flow: std::mem::take(&mut self.flow),
        });
    }

    pub(super) fn restore_card(&mut self, index: usize) {
        let card = self.cards.remove(index);
        self.parked_app = Some(card.info);
        self.parked_library = card.library;
        self.app_return = card.return_page;
        self.last_active = card.last_active;
        self.session = card.session;
        self.app_path = card.path;
        self.flow = card.flow;
        if self.page == Page::Recent {
            self.flow.overview();
        } else {
            self.flow.dismiss();
        }
        self.animate();
    }

    pub(super) fn select_card(&mut self, id: &str, path: &Option<PathBuf>) -> bool {
        if self.parked_app.is_some_and(|app| app.id == id) && &self.app_path == path {
            return true;
        }
        let Some(index) = self
            .cards
            .iter()
            .position(|card| card.info.id == id && &card.path == path)
        else {
            return false;
        };
        self.save_card();
        self.restore_card(index);
        true
    }

    pub(super) fn step_card(&mut self, delta: i32) {
        if self.cards.is_empty() || self.parked_app.is_none() {
            return;
        }
        self.save_card();
        let index = if delta < 0 {
            self.cards.rotate_right(1);
            self.cards.len() - 1
        } else {
            0
        };
        self.restore_card(index);
        self.flow.slide(delta);
        self.cancel_gestures();
    }

    pub(super) fn previous_card(&mut self, resume: bool) {
        if self.parked_app.is_some() || self.session.is_some() || self.pending_system.is_some() {
            return;
        }
        let previous = self.cards.iter().enumerate()
            .filter(|(_, card)| card.session.as_ref().is_none_or(|s| !s.closing()))
            .max_by_key(|(_, card)| card.last_active)
            .map(|(index, _)| index);
        if let Some(index) = previous {
            self.restore_card(index);
            if resume {
                self.resume_parked();
            }
        }
    }

    pub(super) fn dismiss_task(&mut self, resume: bool) {
        self.flow.dismiss();
        self.parked_app = None;
        self.parked_library = None;
        if let Some(mut session) = self.session.take() {
            session.stop();
            self.retiring_apps.push(session);
        }
        self.debug_run = None;
        self.app_path = None;
        self.closing_to = None;
        self.pending_launch = None;
        self.page = if resume { self.app_return } else { Page::Home };
        self.previous_card(resume);
        self.animate();
    }

    pub(super) fn poll_cards(&mut self, width: usize, height: usize) {
        self.retiring_apps
            .retain_mut(|s| !matches!(s.poll(), Ok(Some(_))));
        self.cards.retain_mut(|card| {
            let Some(session) = &mut card.session else {
                return true;
            };
            let ready = session.ready();
            match session.poll() {
                Ok(Some(_)) => false,
                Err(error) => {
                    session.fail(error);
                    true
                }
                Ok(None) => {
                    if !ready && session.ready() {
                        card.flow.freeze(session.preview_frame().ok().flatten());
                        card.flow.park();
                    }
                    true
                }
            }
        });
        if self.pending_system.is_some()
            || self.parked_app.is_some()
            || self.app_path.is_some()
            || self.usb.active()
            || self.screen_lock.captures_input()
        {
            return;
        }
        let Page::Application(id @ ("box86" | "android" | "virtua")) = self.page else {
            return;
        };
        if let Some(item) = self.session.as_ref().and_then(|s| s.take_launch(id)) {
            let Some(runtime) = item.to_str().and_then(diamond_j36::virtua::guest_runtime) else {
                return;
            };
            self.park_current(width as i32, height as i32);
            self.launch(runtime, Some(item), width, height);
            // A rejected entry or a full task list must leave the launcher
            // interactive instead of stranding it on the dashboard.
            if self.page == Page::Home && self.parked_app.is_some() {
                self.resume_parked();
            }
        }
    }

    pub(super) fn stop_cards(&mut self) {
        for card in self.cards.drain(..) {
            if let Some(mut session) = card.session {
                session.stop();
                self.retiring_apps.push(session);
            }
        }
    }
}
