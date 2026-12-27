// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use crate::video::FrameRate;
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
    pub wireless: bool,
    pub manual: bool,
    pub address: String,
    pub pairing: Option<String>,
    pub message: Option<String>,
    pub fps: Option<f32>,
    pub rate: FrameRate,
    pub controls:crate::controls::Controls,
    pub supports_pad:bool,
    pub supports_audio:bool,
    pub muted:bool,
    pub audio_failed:bool,
}

#[derive(Clone, Copy)]
pub enum Action {
    Connect,
    Stop,
    Output,
    Rate(FrameRate),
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
        .corner_radius(8);
    ui.add_enabled_ui(enabled, |ui| {
        ui.add_sized([ui.available_width(), 38.], button)
    })
    .inner
    .clicked()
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

fn rate_selector(ui: &mut Ui, selected: FrameRate) -> Option<Action> {
    let mut action = None;
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 6.;
        let width = (ui.available_width() - 12.) / 3.;
        for rate in FrameRate::ALL {
            let active = selected == rate;
            let label = format!("{} FPS", rate as u32);
            let button = egui::Button::new(RichText::new(label).size(14.).color(if active {
                INK
            } else {
                SOFT
            }))
            .selected(active)
            .fill(if active {
                C::from_rgb(24, 79, 146)
            } else {
                C::from_rgb(27, 44, 67)
            })
            .stroke(Stroke::new(1_f32, if active { BLUE } else { EDGE }))
            .corner_radius(6);
            if ui.add_sized([width, 32.], button).clicked() && !active {
                action = Some(Action::Rate(rate));
            }
        }
    });
    action
}

impl Panel {
    pub fn ip(&self) -> Option<std::net::Ipv4Addr> {
        self.address
            .trim()
            .parse::<std::net::Ipv4Addr>()
            .ok()
            .filter(|ip| ip.is_private())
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
        let mut glow = egui::Mesh::default();
        glow.colored_vertex(center, C::from_rgb(14, 61, 131));
        for i in 0..64 {
            let angle = i as f32 * std::f32::consts::TAU / 64.;
            glow.colored_vertex(center + Vec2::angled(angle) * 132., C::TRANSPARENT);
            glow.add_triangle(0, i + 1, (i + 1) % 64 + 1);
        }
        p.add(glow);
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
        } else if self.manual {
            (
                "Connect over Wi-Fi",
                "Enter the J36 address on your private network.",
            )
        } else if self.ports.is_empty() {
            (
                "Connect your J36 Ultra",
                "Choose PC Mode / USB Debug or join the same Wi-Fi.",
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
        let busy = self.connecting || self.live;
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
        if !output && !busy {
            let link = Rect::from_min_size(rect.right_top() + vec2(-104., 14.), vec2(84., 30.));
            let response = ui.interact(link, ui.id().with("manual"), egui::Sense::click());
            text(
                p,
                link.right_center(),
                Align2::RIGHT_CENTER,
                if self.manual {
                    "Find devices"
                } else {
                    "Enter IP"
                },
                14.,
                if response.hovered() { INK } else { BLUE },
            );
            if response
                .on_hover_cursor(egui::CursorIcon::PointingHand)
                .clicked()
            {
                self.manual = !self.manual;
                self.message = None;
            }
        }
        ui.scope_builder(egui::UiBuilder::new().max_rect(body), |ui| {
            ui.set_width(body.width());
            if output {
                if self.displays.len() > 1 {
                    picker(
                        ui,
                        "display",
                        &self.displays,
                        &mut self.display,
                        "",
                        !self.sending,
                    );
                } else {
                    self.display = 0;
                    let name = self
                        .displays
                        .first()
                        .map_or("No display found", String::as_str);
                    ui.allocate_ui_with_layout(
                        vec2(ui.available_width(), 32.),
                        egui::Layout::left_to_right(egui::Align::Center),
                        |ui| {
                            ui.add(egui::Label::new(RichText::new(name).size(14.)).truncate());
                        },
                    );
                }
                let title = if self.sending {
                    "Stop output"
                } else {
                    "Send to display"
                };
                if button(
                    ui,
                    title,
                    self.live && !self.displays.is_empty(),
                    !self.sending,
                ) {
                    action = Some(Action::Output);
                }
                ui.add_space(4.);
                let hint = if self.sending {
                    "Press Esc to close the full-screen picture and keep the preview."
                } else if self.displays.is_empty() {
                    "Connect a display to use full screen."
                } else if self.displays.len() == 1 {
                    "Full screen uses this display. Press Esc to return to the preview."
                } else {
                    "Choose the TV connected to this computer. Only the video goes full screen."
                };
                ui.label(RichText::new(hint).size(14.).color(SOFT));
                if ui.available_height() >= 62. {
                    let p = ui.painter();
                    let y = body.bottom() - 24.;
                    p.hline(body.x_range(), y - 27., Stroke::new(1_f32, EDGE));
                    let mid = body.center().x;
                    for (x, label) in [(body.left(), "Preview"), (body.right() - 51., "Display")] {
                        text(
                            p,
                            pos2(x, y),
                            Align2::LEFT_CENTER,
                            label,
                            14.,
                            if self.sending { MINT } else { SOFT },
                        );
                    }
                    let color = if self.sending { MINT } else { EDGE };
                    p.hline(mid - 36. ..=mid + 36., y, Stroke::new(1.5_f32, color));
                    for x in [mid - 36., mid + 36.] {
                        p.circle_filled(pos2(x, y), 3., color);
                    }
                }
            } else {
                let ready = if self.manual {
                    ui.add_enabled_ui(!busy, |ui| {
                        let field = egui::TextEdit::singleline(&mut self.address)
                            .hint_text("J36 IPv4 address")
                            .char_limit(15);
                        ui.add_sized([ui.available_width(), 32.], field);
                    });
                    self.ip().is_some()
                } else {
                    picker(
                        ui,
                        "port",
                        &self.ports,
                        &mut self.port,
                        "Looking for USB and Wi-Fi…",
                        !busy,
                    );
                    !self.ports.is_empty()
                };
                action = rate_selector(ui, self.rate);
                let title = if self.live {
                    "Stop stream"
                } else if busy {
                    "Cancel connection"
                } else {
                    "Start stream"
                };
                if button(ui, title, busy || ready, !busy) {
                    action = Some(if busy { Action::Stop } else { Action::Connect });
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
                } else if (self.manual && self.ip().is_none())
                    || (!self.manual && self.ports.is_empty())
                {
                    ("Disconnected", SOFT)
                } else {
                    ("Ready", MINT)
                };
                let badge =
                    Rect::from_center_size(outer.right_top() + vec2(-65., 23.), vec2(130., 30.));
                self.stream_buttons(ui, badge);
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
                if self.live {
                    p.image(VIDEO, fit(screen), UV, C::WHITE);
                } else {
                    self.idle(&p, screen, gem);
                }
                let first = Rect::from_min_size(pos2(outer.right() - side, y), vec2(side, 200.));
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
                if let Some(message) = &self.message {
                    let note = p.layout(
                        message.clone(),
                        FontId::proportional(14.),
                        WARN,
                        screen.width() - 32.,
                    );
                    let area = Rect::from_min_size(
                        screen.left_bottom() - vec2(0., note.size().y + 20.),
                        vec2(screen.width(), note.size().y + 20.),
                    );
                    let p = p.with_clip_rect(screen);
                    p.rect_filled(area, 8, BLACK);
                    p.galley(area.left_top() + vec2(16., 10.), note, WARN);
                }
                if self.live {
                    let fps = self
                        .fps
                        .map_or_else(|| "— FPS".to_owned(), |fps| format!("{fps:.1} FPS"));
                    text(
                        &p,
                        outer.left_bottom() - vec2(0., 7.),
                        Align2::LEFT_CENTER,
                        &fps,
                        14.,
                        SOFT,
                    );
                }
            });
        if self.controls.open {self.control_panel(ctx);}
        action
    }
}
