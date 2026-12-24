use super::*;
use crate::memory::{MAX_CELLS, MIN_CELLS, MV_PER_COUNT};
use std::f32::consts::PI;

// Log travel makes the dense, low-voltage end of the dial easier to reach.
fn knob(ui: &mut Ui, step: &mut u16, es: bool) {
    let (rect, response) = ui.allocate_exact_size(vec2(84., 78.), Sense::click_and_drag());
    if response.clicked() || response.drag_started() {
        response.request_focus();
    }
    if response.double_clicked() {
        *step = BankLayout::default().step();
    } else if response.dragged() {
        let motion = response.drag_delta();
        let delta = motion.x - motion.y;
        let fine = ui.input(|i| i.modifiers.shift);
        ui.data_mut(|data| {
            let mut value = *step as f32;
            if !response.drag_started() {
                value = data.get_temp(response.id).unwrap_or(value);
            }
            let next = if fine {
                value + delta / 4.
            } else {
                value * (delta / 45.).exp2()
            };
            let next = next.clamp(BankLayout::MIN_STEP as f32, BankLayout::MAX_STEP as f32);
            data.insert_temp(response.id, next);
            *step = next.round() as u16;
        });
    } else if response.has_focus() {
        let delta = ui.input(|i| {
            i16::from(i.key_pressed(Key::ArrowUp) || i.key_pressed(Key::ArrowRight))
                - i16::from(i.key_pressed(Key::ArrowDown) || i.key_pressed(Key::ArrowLeft))
        });
        *step = step
            .saturating_add_signed(delta)
            .clamp(BankLayout::MIN_STEP, BankLayout::MAX_STEP);
    }
    let t = (*step as f32 / BankLayout::MIN_STEP as f32).ln()
        / (BankLayout::MAX_STEP as f32 / BankLayout::MIN_STEP as f32).ln();
    paint(
        ui.painter(),
        rect,
        t,
        MINT,
        response.hovered() || response.dragged() || response.has_focus(),
    );
    response.on_hover_cursor(CursorIcon::ResizeVertical).on_hover_text(if es {
        "Arrastra hacia arriba o a la derecha. Mayús para ajuste fino. Flechas para un paso. Doble clic para 61."
    }else{
        "Drag up or right to increase. Shift for fine adjustment. Arrow keys move one count. Double-click for 61."
    });
}

impl Panel {
    pub(super) fn changed(&self) -> bool {
        self.view
            .as_ref()
            .is_some_and(|v| v.sample.layout != self.layout)
    }

    pub(super) fn spacing_controls(&mut self, ui: &mut Ui) {
        let ready = !self.running && self.pending.is_none();
        card(ui, |ui| {
            ui.horizontal(|ui| {
                let mut step = self.layout.step();
                ui.add_enabled_ui(ready, |ui| knob(ui, &mut step, self.es));
                ui.vertical(|ui| {
                    ui.set_width(150.);
                    if step < BankLayout::LEGACY_MIN_STEP {
                        ui.label(RichText::new("EXPERIMENTAL").monospace().size(12.).color(PEACH))
                            .on_hover_text(self.tr(
                                "Requires RAM64/4 or later on the Mega. Test all cells. If unstable, try 29 or 61 ADC counts.",
                                "Requiere RAM64/4 o posterior en la Mega. Prueba todas las celdas. Si falla, usa 29 o 61 cuentas ADC."));
                    } else {
                        label(ui, self.tr("VOLTAGE STEP", "PASO DE VOLTAJE"));
                    }
                    ui.label(
                        RichText::new(format!("{:.2} mV", step as f32 * MV_PER_COUNT))
                            .color(MINT)
                            .size(21.),
                    );
                    ui.horizontal(|ui| {
                        ui.spacing_mut().interact_size.y = 21.;
                        ui.add_enabled(
                            ready,
                            DragValue::new(&mut step)
                                .range(BankLayout::MIN_STEP..=BankLayout::MAX_STEP)
                                .speed(0.5)
                                .update_while_editing(false),
                        );
                        label(ui, self.tr("ADC counts", "cuentas ADC"));
                    });
                });
                ui.separator();
                let mut cells = self.layout.cells();
                let zram = self.layout.zram;
                ui.vertical(|ui| {
                    ui.set_width(150.);
                    label(ui, self.tr("CAPACITORS", "CAPACITORES"));
                    ui.add_enabled_ui(ready, |ui| {
                        let pins = |n: usize| format!("{n}    A0–A{}", n - 1);
                        ComboBox::from_id_salt("capacitors")
                            .width(138.)
                            .height(470.)
                            .selected_text(pins(cells))
                            .show_ui(ui, |ui| {
                                for n in MIN_CELLS..=MAX_CELLS {
                                    ui.selectable_value(&mut cells, n, pins(n));
                                }
                            });
                    });
                    self.layout = BankLayout::new(step, cells).unwrap();
                    self.layout.zram = zram;
                    let bits = self.layout.bits_per_cell();
                    label(ui, &format!("{} {} · {bits} bit{}", self.layout.levels(), self.tr("levels", "niveles"), if bits == 1 { "" } else { "s" }));
                });
                ui.separator();
                let s = self.layout;
                let dirty = self.changed();
                ui.vertical(|ui| {
                    ui.set_width(150.);
                    label(
                        ui,
                        if dirty || self.view.is_none() {
                            self.tr("RAM PREVIEW", "RAM PREVISTA")
                        } else if s.zram {
                            self.tr("PHYSICAL RAM", "RAM FÍSICA")
                        } else {
                            self.tr("TOTAL RAM", "RAM TOTAL")
                        },
                    );
                    let extra = s.total_bits() % 8;
                    let size = if extra == 0 {
                        format!("{} B  ·  {} bits", s.physical_bytes(), s.total_bits())
                    } else {
                        format!("{} B + {extra} bit{}", s.physical_bytes(), if extra == 1 { "" } else { "s" })
                    };
                    ui.label(
                        RichText::new(size)
                            .size(21.)
                            .color(if dirty { PEACH } else { BLUE }),
                    ).on_hover_text(self.tr("Direct access uses whole bytes. Test cells and zRAM use every bit.",
                        "El acceso directo usa bytes completos. Probar celdas y zRAM usan cada bit."));
                    ui.spacing_mut().interact_size.y = 21.;
                    ui.add_enabled(ready, Checkbox::new(&mut self.layout.zram, "zRAM"))
                        .on_hover_text(self.tr("Compress 32 logical bytes into the active cells. Data must fit after compression.",
                            "Comprime 32 bytes lógicos en las celdas activas. Los datos comprimidos deben caber."));
                });
                ui.with_layout(Layout::left_to_right(Align::Center), |ui| {
                    if ui.available_width() >= 287. {
                        ui.separator();
                        ui.vertical(|ui| {
                            ui.set_width(115.);
                            label(ui, self.tr("READ MARGIN", "MARGEN LECTURA"));
                            ui.label(RichText::new(format!("±{} ADC", s.margin())).size(21.)
                                .color(if s.step() < BankLayout::LEGACY_MIN_STEP { PEACH } else { INK }));
                            label(ui, &format!("±{:.2} mV", s.margin() as f32 * MV_PER_COUNT));
                        });
                    }
                    if self.changed() {
                        ui.vertical(|ui| {
                            ui.set_width(144.);
                            if ui
                                .add_enabled(
                                    ready,
                                    button(
                                        self.tr("Apply & clear", "Aplicar y borrar"),
                                        PEACH,
                                        144.,
                                    ),
                                )
                                .clicked()
                            {
                                self.dispatch(Task::Configure(self.layout), Action::Configure);
                            }
                            if ui
                                .add_enabled(
                                    ready,
                                    Button::new(self.tr("Cancel", "Cancelar")).small(),
                                )
                                .clicked()
                            {
                                self.layout = self.view.as_ref().unwrap().sample.layout;
                            }
                        });
                    } else {
                        let note = if !self.hardware {
                            self.tr("Simulation", "Simulación")
                        } else if self.view.is_none() {
                            self.tr("Offline", "Sin conexión")
                        } else if self.tested {
                            self.tr("Test passed", "Verificada")
                        } else {
                            self.tr("Untested", "Sin probar")
                        };
                        ui.vertical(|ui| {
                            ui.set_width(144.);
                            ui.colored_label(
                                if self.hardware && !self.tested { PEACH } else { MINT },
                                note,
                            );
                            let (name, preset, tip) = if s.step() == BankLayout::MIN_STEP {
                                (self.tr("Use 29 ADC", "Usar 29 ADC"), BankLayout::MAX_STEP / 31, self.tr(
                                    "Try 5 bits per capacitor with a wider read margin.",
                                    "Prueba 5 bits por capacitor con un margen de lectura mayor."))
                            } else {
                                (self.tr("Max RAM", "RAM máxima"), BankLayout::MIN_STEP, self.tr(
                                    "Preview 6 bits per capacitor at 14 ADC counts. Experimental. Test all levels after applying.",
                                    "Vista previa de 6 bits por capacitor con 14 cuentas ADC. Experimental. Prueba todos los niveles al aplicar."))
                            };
                            if ui.add_enabled(ready, button(name, LINE, 144.))
                                .on_hover_text(tip)
                                .clicked() {
                                self.layout = BankLayout::new(preset, s.cells()).unwrap();
                                self.layout.zram = s.zram;
                            }
                        });
                    }
                });
            });
        });
    }
}

fn paint(p: &Painter, rect: Rect, t: f32, accent: Color32, highlight: bool) {
    let center = rect.min + vec2(42.0, 41.0);
    let direction = |fraction: f32| Vec2::angled(PI * (0.75 + 1.5 * fraction));
    for n in 0..=20 {
        let mark = n as f32 / 20.0;
        let dir = direction(mark);
        let major = n % 5 == 0;
        p.line_segment(
            [
                center + dir * 36.0,
                center + dir * if major { 41.0 } else { 38.0 },
            ],
            Stroke::new(1.0_f32, if mark <= t { accent } else { GRAY }),
        );
    }
    let arc = |end: f32, color| {
        let points = (0..=64)
            .map(|n| center + direction(end * n as f32 / 64.0) * 31.0)
            .collect();
        p.add(Shape::line(points, Stroke::new(3.5_f32, color)));
    };
    arc(1.0, LINE);
    if t > 0.0 {
        arc(t, accent);
    }
    p.circle(
        center,
        25.0,
        BACK,
        Stroke::new(1.5_f32, if highlight { accent } else { LINE }),
    );
    p.circle_filled(center, 21.0, LINE);
    let dir = direction(t);
    p.line_segment(
        [center + dir * 9.0, center + dir * 22.0],
        Stroke::new(3.0_f32, INK),
    );
    p.circle_filled(center + dir * 31.0, 3.0, accent);
}
