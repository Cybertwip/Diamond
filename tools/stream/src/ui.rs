// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use egui::{
    pos2, vec2, Align2, Color32 as C, Context, FontId, Painter, Pos2, Rect, RichText, Stroke,
    TextureId, Ui, Vec2,
};

pub const VIDEO: TextureId = TextureId::User(0);
const BG: C = C::from_rgb(9, 16, 28);
const CARD: C = C::from_rgb(18, 30, 48);
const EDGE: C = C::from_rgb(40, 60, 86);
const INK: C = C::from_rgb(234, 243, 255);
const SOFT: C = C::from_rgb(149, 172, 200);
const BLUE: C = C::from_rgb(87, 191, 255);
const MINT: C = C::from_rgb(88, 228, 192);
const WARN: C = C::from_rgb(255, 164, 136);
const BLACK: C = C::from_rgb(4, 9, 17);
const UV: Rect = Rect {
    min: Pos2::ZERO,
    max: pos2(1., 1.),
};

#[derive(Default)]
pub struct Panel {
    pub ports: Vec<String>,
    pub port: usize,
    pub displays: Vec<String>,
    pub display: usize,
    pub sending: bool,
    pub live: bool,
    pub connecting: bool,
    pub demo: bool,
    pub wireless: bool,
    pub pairing: Option<String>,
    pub message: Option<String>,
    pub stats: String,
}

#[derive(Clone, Copy)]
pub enum Action {
    Connect,
    Stop,
    Pattern,
    Output,
}

pub fn fit(area: Rect) -> Rect {
    let width = area.width().min(area.height() * 4. / 3.);
    Rect::from_center_size(area.center(), vec2(width, width * 0.75))
}

pub fn theme(ctx: &Context) {
    let mut style = egui::Style::default();
    let v = &mut style.visuals;
    v.dark_mode = true;
    v.override_text_color = Some(INK);
    v.panel_fill = BG;
    v.window_fill = CARD;
    v.extreme_bg_color = BLACK;
    v.selection.bg_fill = C::from_rgb(24, 91, 172);
    v.widgets.inactive.weak_bg_fill = C::from_rgb(27, 44, 67);
    v.widgets.hovered.weak_bg_fill = C::from_rgb(36, 66, 100);
    v.widgets.hovered.bg_stroke = Stroke::new(1_f32, BLUE);
    style.spacing.button_padding = vec2(10., 7.);
    style.spacing.interact_size.y = 32.;
    style.spacing.item_spacing = vec2(8., 8.);
    ctx.set_style(style);
}

fn text(p: &Painter, at: Pos2, anchor: Align2, s: &str, size: f32, color: C) {
    p.text(at, anchor, s, FontId::proportional(size), color);
}

fn panel(p: &Painter, r: Rect) {
    p.rect_filled(r, 16, EDGE);
    p.rect_filled(r.shrink(1.), 15, CARD);
}

fn icon(p: &Painter, origin: Pos2, monitor: bool) {
    let stroke = Stroke::new(1.7_f32, BLUE);
    let line = |a: (f32, f32), b: (f32, f32)| {
        p.line_segment([origin + vec2(a.0, a.1), origin + vec2(b.0, b.1)], stroke);
    };
    if monitor {
        p.rect_stroke(
            Rect::from_min_size(origin + vec2(0., 1.), vec2(20., 14.)),
            3,
            stroke,
            egui::StrokeKind::Middle,
        );
        line((10., 15.), (10., 19.));
        line((5., 19.), (15., 19.));
    } else {
        line((6., 1.), (6., 6.));
        line((14., 1.), (14., 6.));
        p.rect_stroke(
            Rect::from_min_size(origin + vec2(3., 6.), vec2(14., 9.)),
            3,
            stroke,
            egui::StrokeKind::Middle,
        );
        line((10., 15.), (10., 20.));
    }
}

fn button(ui: &mut Ui, title: &str, enabled: bool, primary: bool) -> bool {
    let fill = if primary {
        C::from_rgb(32, 103, 231)
    } else {
        C::from_rgb(35, 54, 79)
    };
    let button = egui::Button::new(RichText::new(title).size(15.).color(INK).strong())
        .fill(fill)
        .corner_radius(8)
        .min_size(vec2(ui.available_width(), 38.));
    ui.add_enabled(enabled, button).clicked()
}

fn picker(
    ui: &mut Ui,
    id: &str,
    options: &[String],
    selected: &mut usize,
    empty: &str,
    enabled: bool,
) {
    ui.add_enabled_ui(enabled && !options.is_empty(), |ui| {
        egui::ComboBox::from_id_salt(id)
            .width(ui.available_width())
            .truncate()
            .selected_text(options.get(*selected).map_or(empty, String::as_str))
            .show_ui(ui, |ui| {
                for (i, label) in options.iter().enumerate() {
                    ui.selectable_value(selected, i, label);
                }
            });
    });
}

impl Panel {
    pub fn video(&self) -> bool {
        self.live || self.demo
    }

    fn idle(&self, p: &Painter, area: Rect, gem: TextureId) {
        let c = area.center();
        let p = &p.with_clip_rect(area);
        for i in -16..=16 {
            let d = i as f32 * 32.;
            let color = C::from_rgb(10, 20, 35);
            p.vline(c.x + d, area.y_range(), Stroke::new(1_f32, color));
            p.hline(area.x_range(), c.y + d, Stroke::new(1_f32, color));
        }
        let center = c - vec2(0., 44.);
        for r in (1..=40).rev() {
            p.circle_filled(
                center,
                r as f32 * 4.,
                C::from_rgba_unmultiplied(29, 104, 243, 3),
            );
        }
        for (x, y, s) in [
            (-69., -18., 4.),
            (70., -37., 6.),
            (-50., -60., 2.),
            (53., 37., 3.),
        ] {
            let a = center + vec2(x, y);
            p.line_segment([a - vec2(s, 0.), a + vec2(s, 0.)], Stroke::new(1_f32, BLUE));
            p.line_segment([a - vec2(0., s), a + vec2(0., s)], Stroke::new(1_f32, BLUE));
        }
        p.image(
            gem,
            Rect::from_center_size(center, Vec2::splat(92.)),
            UV,
            C::WHITE,
        );
        let (title, hint) = if self.pairing.is_some() {
            (
                "Approve Diamond Stream",
                "Match this key on your handheld before pairing.",
            )
        } else if self.connecting {
            ("Connecting to J36 Ultra", "Waiting for the first frame…")
        } else if self.ports.is_empty() {
            (
                "Connect your J36 Ultra",
                "Choose PC Mode → USB Debug or join the same Wi-Fi.",
            )
        } else if self.wireless {
            (
                "J36 Ultra on Wi-Fi",
                "Pair once over USB Debug, then stream wirelessly.",
            )
        } else {
            (
                "Ready to stream",
                "Start the stream and approve pairing on your handheld.",
            )
        };
        text(p, c + vec2(0., 35.), Align2::CENTER_CENTER, title, 22., INK);
        text(p, c + vec2(0., 66.), Align2::CENTER_CENTER, hint, 14., SOFT);
        if let Some(key) = &self.pairing {
            p.text(
                c + vec2(0., 103.),
                Align2::CENTER_CENTER,
                key,
                FontId::monospace(18.),
                BLUE,
            );
        }
    }

    fn controls(&mut self, ui: &mut Ui, rect: Rect, output: bool) -> Option<Action> {
        let p = ui.painter();
        panel(p, rect);
        let at = rect.left_top() + vec2(20., 20.);
        icon(p, at, output);
        text(
            p,
            at + vec2(32., 10.),
            Align2::LEFT_CENTER,
            if output { "Display output" } else { "Handheld" },
            17.,
            INK,
        );
        let body = Rect::from_min_max(at + vec2(0., 36.), rect.right_bottom() - vec2(20., 12.));
        let mut action = None;
        ui.scope_builder(egui::UiBuilder::new().max_rect(body), |ui| {
            ui.set_width(body.width());
            let busy = self.connecting || self.live;
            if output {
                picker(ui,"display",&self.displays,&mut self.display,"No display found",!self.sending);
                if button(ui,if self.sending {"Stop output"} else {"Send to display"},self.video() && !self.displays.is_empty(),!self.sending) {
                    action = Some(Action::Output);
                }
                ui.add_space(4.);
                let hint = if self.sending {
                    "Press Esc to close the full-screen picture and keep the preview."
                } else if self.displays.len() < 2 {
                    "Only one display detected. Extend your desktop to the TV for a separate preview."
                } else {
                    "Choose the TV connected to this computer. Only the video goes full screen."
                };
                ui.label(RichText::new(hint).size(14.).color(SOFT));
            } else {
                picker(ui,"port",&self.ports,&mut self.port,"Looking for USB and Wi-Fi…",!busy);
                if button(ui,if self.live {"Stop stream"} else if busy {"Cancel connection"} else {"Start stream"},busy || !self.ports.is_empty(),!busy) {
                    action = Some(if busy {Action::Stop} else {Action::Connect});
                }
                if button(ui,if self.demo {"Hide test pattern"} else {"Show test pattern"},!busy,false) {
                    action = Some(Action::Pattern);
                }
            }
        });
        action
    }

    pub fn show(&mut self, ctx: &Context, gem: TextureId) -> Option<Action> {
        let mut action = None;
        egui::CentralPanel::default()
            .frame(egui::Frame::new().fill(BG))
            .show(ctx, |ui| {
                let outer = ui.max_rect().shrink2(vec2(24., 16.));
                let p = ui.painter().clone();
                let top = outer.left_top();
                p.image(
                    gem,
                    Rect::from_min_size(top, Vec2::splat(46.)),
                    UV,
                    C::WHITE,
                );
                text(
                    &p,
                    top + vec2(57., 22.),
                    Align2::LEFT_CENTER,
                    "Diamond Stream",
                    24.,
                    INK,
                );
                let (status, color) = if self.live {
                    ("Live", MINT)
                } else if self.connecting {
                    ("Connecting", BLUE)
                } else if self.demo {
                    ("Test pattern", BLUE)
                } else if self.ports.is_empty() {
                    ("Disconnected", SOFT)
                } else {
                    ("Ready", MINT)
                };
                let badge =
                    Rect::from_center_size(outer.right_top() + vec2(-65., 23.), vec2(130., 30.));
                p.rect_filled(badge, 15, CARD);
                p.circle_filled(badge.left_center() + vec2(16., 0.), 4., color);
                text(
                    &p,
                    badge.center() + vec2(7., 0.),
                    Align2::CENTER_CENTER,
                    status,
                    14.,
                    color,
                );
                let side = (outer.width() * 0.29).clamp(272., 336.);
                let y = top.y + 64.;
                let bottom = outer.bottom() - 35.;
                let card =
                    Rect::from_min_max(pos2(top.x, y), pos2(outer.right() - side - 16., bottom));
                panel(&p, card);
                text(
                    &p,
                    card.left_top() + vec2(18., 23.),
                    Align2::LEFT_CENTER,
                    "Preview",
                    16.,
                    INK,
                );
                text(
                    &p,
                    card.right_top() + vec2(-18., 23.),
                    Align2::RIGHT_CENTER,
                    "640 × 480    /    4:3",
                    14.,
                    SOFT,
                );
                let screen = Rect::from_min_max(
                    card.left_top() + vec2(10., 46.),
                    card.right_bottom() - Vec2::splat(10.),
                );
                p.rect_filled(screen, 8, BLACK);
                if self.video() {
                    p.image(VIDEO, fit(screen), UV, C::WHITE);
                } else {
                    self.idle(&p, screen, gem);
                }
                let first = Rect::from_min_size(pos2(outer.right() - side, y), vec2(side, 206.));
                let second = Rect::from_min_max(
                    first.left_bottom() + vec2(0., 16.),
                    pos2(outer.right(), bottom),
                );
                if let Some(a) = self.controls(ui, first, false) {
                    action = Some(a);
                }
                if let Some(a) = self.controls(ui, second, true) {
                    action = Some(a);
                }
                let footer = outer.left_bottom() - vec2(0., 7.);
                let (s, col) = if let Some(msg) = &self.message {
                    (msg.as_str(), WARN)
                } else if self.demo {
                    ("Color bars   /   Local display test", BLUE)
                } else if self.live {
                    (self.stats.as_str(), SOFT)
                } else {
                    ("J36 Ultra    /    USB Debug  +  Wi-Fi", SOFT)
                };
                text(&p, footer, Align2::LEFT_CENTER, s, 14., col);
                if self.sending {
                    text(
                        &p,
                        outer.right_bottom() - vec2(0., 7.),
                        Align2::RIGHT_CENTER,
                        "Output active",
                        14.,
                        MINT,
                    );
                }
            });
        action
    }
}
