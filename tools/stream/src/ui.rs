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
    pub port_selected: bool,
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
    pub controls: crate::controls::Controls,
    pub supports_pad: bool,
    pub supports_audio: bool,
    pub muted: bool,
    pub audio_failed: bool,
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
) -> bool {
    let mut chosen = false;
    ui.add_enabled_ui(enabled && !options.is_empty(), |ui| {
        egui::ComboBox::from_id_salt(id)
            .width(ui.available_width())
            .truncate()
            .selected_text(options.get(*selected).map_or(empty, String::as_str))
            .show_ui(ui, |ui| {
                for (i, label) in options.iter().enumerate() {
                    chosen |= ui.selectable_value(selected, i, label).clicked();
                }
            });
    });
    chosen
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
                self.port_selected = false;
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
                    self.port_selected |= picker(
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
        if self.controls.open {
            self.control_panel(ctx);
        }
        action
    }
}

fn gamepad_icon(p: &Painter, at: Pos2, color: C) {
    let points = [
        (-11., 4.),
        (-9., -4.),
        (-6., -7.),
        (6., -7.),
        (9., -4.),
        (11., 4.),
        (10., 7.),
        (7., 7.),
        (4., 4.),
        (-4., 4.),
        (-7., 7.),
        (-10., 7.),
    ];
    p.add(egui::Shape::closed_line(
        points.map(|(x, y)| at + vec2(x, y)).to_vec(),
        Stroke::new(1.7_f32, color),
    ));
    for (x, y) in [(2., 0.), (0., 2.)] {
        let center = at - vec2(5., 1.);
        p.line_segment(
            [center - vec2(x, y), center + vec2(x, y)],
            Stroke::new(1.6_f32, color),
        );
    }
    for offset in [vec2(3., 0.), vec2(6., -2.)] {
        p.circle_filled(at + offset, 1.3, color);
    }
}
fn speaker_icon(p: &Painter, at: Pos2, color: C, muted: bool) {
    let points = [
        (-9., -3.),
        (-5., -3.),
        (0., -7.),
        (0., 7.),
        (-5., 3.),
        (-9., 3.),
    ];
    p.add(egui::Shape::closed_line(
        points.map(|(x, y)| at + vec2(x, y)).to_vec(),
        Stroke::new(1.6_f32, color),
    ));
    if muted {
        for h in [-3., 3.] {
            p.line_segment(
                [at + vec2(4., h), at + vec2(10., -h)],
                Stroke::new(1.7_f32, color),
            );
        }
    } else {
        for r in [5., 9.] {
            p.add(egui::Shape::line(
                (0..=12)
                    .map(|i| {
                        let angle = i as f32 * 0.12 - 0.72;
                        at + vec2(angle.cos(), angle.sin()) * r
                    })
                    .collect(),
                Stroke::new(1.6_f32, color),
            ));
        }
    }
}

impl Panel {
    fn stream_buttons(&mut self, ui: &mut Ui, badge: Rect) {
        let sound = Rect::from_center_size(badge.left_center() - vec2(34., 0.), vec2(40., 34.));
        let pad = Rect::from_center_size(sound.left_center() - vec2(72., 0.), vec2(128., 34.));
        let controls = ui
            .interact(pad, ui.id().with("controls"), egui::Sense::click())
            .on_hover_cursor(egui::CursorIcon::PointingHand);
        let enabled = self.controls.keyboard || self.controls.gamepad;
        let color = if enabled { MINT } else { INK };
        let p = ui.painter();
        p.rect_filled(pad, 10, if controls.hovered() { EDGE } else { CARD });
        gamepad_icon(
            p,
            pad.left_center() + vec2(23., 0.),
            if enabled { MINT } else { BLUE },
        );
        text(
            p,
            pad.center() + vec2(15., 0.),
            Align2::CENTER_CENTER,
            "Controls",
            15.,
            color,
        );
        if controls.clicked() {
            self.controls.open = true;
            self.controls.keys = 0;
        }
        let available = !self.live || self.supports_audio;
        let button = ui.interact(
            sound,
            ui.id().with("speaker"),
            if available {
                egui::Sense::click()
            } else {
                egui::Sense::hover()
            },
        );
        let color = if self.audio_failed {
            WARN
        } else if !available || self.muted {
            SOFT
        } else {
            BLUE
        };
        p.rect_filled(
            sound,
            10,
            if button.hovered() && available {
                EDGE
            } else {
                CARD
            },
        );
        speaker_icon(
            p,
            sound.center(),
            color,
            self.muted || !available || self.audio_failed,
        );
        let tip = if !available {
            "Update the dashboard and apps for sound"
        } else if self.audio_failed {
            "Audio output unavailable. Click to mute, then unmute to retry."
        } else if self.muted {
            "Unmute audio"
        } else {
            "Mute audio"
        };
        if button.on_hover_text(tip).clicked() && available {
            self.muted = !self.muted;
        }
    }

    fn control_panel(&mut self, ctx: &Context) {
        let c = &mut self.controls;
        let available = !self.live || self.supports_pad;
        let frame = egui::Frame::new()
            .fill(CARD)
            .corner_radius(18)
            .stroke(Stroke::new(1_f32, EDGE))
            .inner_margin(22);
        let modal = egui::Modal::new("controls-panel".into())
            .area(egui::Modal::default_area("controls-panel".into()).fade_in(false))
            .frame(frame)
            .show(ctx, |ui| {
                ui.set_width(542.);
                ui.spacing_mut().item_spacing.y = 10.;
                ui.label(
                    RichText::new("Remote controls")
                        .size(22.)
                        .strong()
                        .color(INK),
                );
                ui.horizontal(|ui| {
                    for (on, title, device) in [
                        (
                            &mut c.gamepad,
                            "Gamepad",
                            c.name
                                .as_deref()
                                .unwrap_or("Connect a GIP or HID controller"),
                        ),
                        (&mut c.keyboard, "Keyboard", "Use physical key positions"),
                    ] {
                        let (r, response) =
                            ui.allocate_exact_size(vec2(266., 66.), egui::Sense::click());
                        if response
                            .on_hover_cursor(egui::CursorIcon::PointingHand)
                            .clicked()
                            && available
                        {
                            *on = !*on;
                        }
                        let p = ui.painter();
                        p.rect_filled(r, 11, if *on { C::from_rgb(24, 56, 85) } else { BG });
                        p.rect_stroke(
                            r,
                            11,
                            Stroke::new(1_f32, if *on { BLUE } else { EDGE }),
                            egui::StrokeKind::Inside,
                        );
                        text(
                            p,
                            r.left_top() + vec2(14., 20.),
                            Align2::LEFT_CENTER,
                            title,
                            16.,
                            INK,
                        );
                        let track =
                            Rect::from_center_size(r.right_top() + vec2(-32., 20.), vec2(36., 20.));
                        p.rect_filled(track, 10, if *on { BLUE } else { EDGE });
                        p.circle_filled(
                            track.center() + vec2(if *on { 8. } else { -8. }, 0.),
                            7.,
                            INK,
                        );
                        let clipped = p.with_clip_rect(r.shrink(10.));
                        text(
                            &clipped,
                            r.left_top() + vec2(14., 47.),
                            Align2::LEFT_CENTER,
                            device,
                            13.,
                            SOFT,
                        );
                    }
                });
                let (bounds, _) = ui.allocate_exact_size(vec2(542., 238.), egui::Sense::hover());
                let at = bounds.min;
                let p = ui.painter();
                p.rect_filled(bounds, 12, BG);
                for (x, title) in [
                    (13., "Left stick"),
                    (150., "D-pad"),
                    (287., "Buttons"),
                    (411., "Right stick"),
                ] {
                    text(p, at + vec2(x, 22.), Align2::LEFT_CENTER, title, 15., BLUE);
                }
                let cap = |idx: usize, x: f32, y: f32, w: f32, h: f32, label: bool| {
                    let (_, key, meaning) = crate::controls::BINDINGS[idx];
                    let active = c.keys & (1 << idx) != 0
                        || match idx {
                            17 => (c.physical[5] as i8) < 0,
                            18 => (c.physical[5] as i8) > 0,
                            19 => (c.physical[4] as i8) < 0,
                            20 => (c.physical[4] as i8) > 0,
                            21 => (c.physical[7] as i8) < 0,
                            22 => (c.physical[7] as i8) > 0,
                            23 => (c.physical[6] as i8) < 0,
                            24 => (c.physical[6] as i8) > 0,
                            _ => c.physical[idx / 8] & (1 << (idx % 8)) != 0,
                        };
                    let rect = Rect::from_min_size(at + vec2(x, y), vec2(w, h));
                    let tint = if active { MINT } else { EDGE };
                    p.rect_filled(
                        rect.translate(vec2(0., 3.)),
                        7,
                        if active {
                            C::from_rgb(30, 119, 112)
                        } else {
                            C::from_rgb(17, 33, 55)
                        },
                    );
                    p.rect_filled(
                        rect,
                        7,
                        if active {
                            C::from_rgb(26, 70, 78)
                        } else {
                            C::from_rgb(30, 48, 73)
                        },
                    );
                    p.rect_stroke(rect, 7, Stroke::new(1_f32, tint), egui::StrokeKind::Inside);
                    let key_pos = if label {
                        rect.center() - vec2(0., 9.)
                    } else {
                        rect.center()
                    };
                    if idx >= 21 {
                        let dir =
                            [vec2(0., -1.), vec2(0., 1.), vec2(-1., 0.), vec2(1., 0.)][idx - 21];
                        p.arrow(key_pos - dir * 7., dir * 14., Stroke::new(1.8_f32, INK));
                    } else {
                        text(p, key_pos, Align2::CENTER_CENTER, key, 16., INK);
                    }
                    if label {
                        text(
                            p,
                            rect.center() + vec2(0., 10.),
                            Align2::CENTER_CENTER,
                            meaning,
                            13.,
                            if active { MINT } else { BLUE },
                        );
                    }
                };
                for (base, x) in [(17, 13.), (0, 150.), (21, 411.)] {
                    for (i, col, row) in [(0, 1., 0.), (2, 0., 1.), (1, 1., 1.), (3, 2., 1.)] {
                        cap(base + i, x + col * 41., 40. + row * 43., 36., 36., false);
                    }
                }
                for (i, col, row) in [(6, 0., 0.), (7, 1., 0.), (4, 0., 1.), (5, 1., 1.)] {
                    cap(i, 287. + col * 56., 37. + row * 46., 49., 41., true);
                }
                p.hline(
                    (at.x + 18.)..=(bounds.max.x - 18.),
                    at.y + 138.,
                    Stroke::new(1_f32, EDGE),
                );
                for (i, idx) in [8, 9, 10, 11, 15, 16, 14, 13, 12].into_iter().enumerate() {
                    cap(
                        idx,
                        16. + i as f32 * 53.,
                        156.,
                        if i == 8 { 86. } else { 47. },
                        56.,
                        true,
                    );
                }
                let msg = if available {
                    "Input is shared only while the stream has focus and this panel is closed."
                } else {
                    "Update the dashboard and apps to enable controls."
                };
                ui.label(
                    RichText::new(msg)
                        .color(if available { SOFT } else { WARN })
                        .size(14.),
                );
                button(ui, "Done", true, true)
            });
        if modal.inner || modal.should_close() {
            c.open = false;
            c.keys = 0;
        }
    }
}
