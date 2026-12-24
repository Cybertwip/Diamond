use super::*;
use crate::zram::{self, Page, PAGE_SIZE};

fn hex(page: &Page) -> String {
    page.chunks(16)
        .map(|row| {
            row.iter()
                .map(|b| format!("{b:02X}"))
                .collect::<Vec<_>>()
                .join(" ")
        })
        .collect::<Vec<_>>()
        .join("\n")
}

fn parse(text: &str) -> Option<Page> {
    let mut page = [0; PAGE_SIZE];
    let mut digits = text.chars().filter(|c| !c.is_whitespace());
    let mut bytes = page.iter_mut();
    while let Some(high) = digits.next() {
        *bytes.next()? = (high.to_digit(16)? * 16 + digits.next()?.to_digit(16)?) as u8;
    }
    Some(page)
}

fn example(bits: usize) -> Page {
    if bits >= 57 {
        // Four eight-byte runs.
        std::array::from_fn(|i| 0x11 * (1 + (i / 8) as u8))
    } else if bits >= 15 {
        std::array::from_fn(|i| 1 + (i % 3) as u8)
    } else {
        [1; PAGE_SIZE]
    }
}

impl Panel {
    pub(super) fn compression_panel(&mut self, ui: &mut Ui) {
        let Some(view) = &self.view else { return };
        if !view.sample.layout.zram {
            return;
        }
        ui.separator();
        let total = view.sample.layout.total_bits();
        let (page, bits) = match view.sample.decompress() {
            Ok(decoded) => decoded,
            Err(e) => {
                ui.colored_label(PEACH, e);
                return;
            }
        };
        ui.horizontal(|ui| {
            ui.heading("zRAM");
            ui.colored_label(BLUE, self.tr("32 logical bytes", "32 bytes lógicos"));
            ui.add(
                ProgressBar::new(bits as f32 / total as f32)
                    .desired_width(120.)
                    .fill(MINT),
            );
            label(
                ui,
                &format!("{bits} / {total} {}", self.tr("bits used", "bits usados")),
            );
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if ui
                    .add_enabled(
                        !self.changed() && !self.running && self.pending.is_none(),
                        button(self.tr("Edit data…", "Editar datos…"), LINE, 122.),
                    )
                    .clicked()
                {
                    self.editor = Some(hex(&page));
                }
            });
        });
        for (i, row) in hex(&page).lines().enumerate() {
            ui.horizontal(|ui| {
                label(ui, &format!("0x{:02X}", i * 16));
                ui.label(RichText::new(row).monospace().size(15.));
            });
        }
    }

    pub(super) fn edit_page(&mut self, ctx: &Context) {
        let total = self.layout.total_bits();
        Modal::new(Id::new("edit-zram")).show(ctx, |ui| {
            ui.set_width(490.);
            ui.heading(self.tr("Edit zRAM", "Editar zRAM"));
            ui.label(self.tr(
                "Enter up to 32 hex byte pairs. Missing bytes become 00. Writing stops the program and replaces the entire page.",
                "Escribe hasta 32 pares hexadecimales. Los bytes que faltan serán 00. Escribir detiene el programa y reemplaza toda la página."));
            ui.add(TextEdit::multiline(self.editor.as_mut().unwrap())
                .font(TextStyle::Monospace).desired_width(f32::INFINITY).desired_rows(3).char_limit(256));
            ui.horizontal(|ui| {
                if ui.button(self.tr("Example", "Ejemplo")).clicked() {
                    self.editor = Some(hex(&example(total)));
                }
                if ui.button(self.tr("Clear", "Borrar")).clicked() {
                    self.editor.as_mut().unwrap().clear();
                }
            });
            let page = parse(self.editor.as_deref().unwrap());
            let fits = match page {
                Some(page) => match zram::encode(&page, total) {
                    Ok(encoded) => {
                        ui.colored_label(MINT, format!("{} / {total} {}", encoded.bits, self.tr("bits used", "bits usados")));
                        true
                    }
                    Err(needed) => {
                        ui.colored_label(PEACH, format!("{} {needed} bits · {total} {}", self.tr("Needs", "Necesita"), self.tr("available", "disponibles")));
                        false
                    }
                },
                None => {
                    ui.colored_label(PEACH, self.tr("Use at most 32 hex pairs, 00–FF.", "Usa hasta 32 pares hexadecimales, 00–FF."));
                    false
                }
            };
            ui.horizontal(|ui| {
                if ui.button(self.tr("Cancel", "Cancelar")).clicked() {
                    self.editor = None;
                }
                if ui.add_enabled(fits, button(self.tr("Write & verify", "Escribir y verificar"), MINT, 150.)).clicked() {
                    self.editor = None;
                    self.dispatch(Task::Store(page.unwrap()), Action::Store);
                }
            });
        });
        if ctx.input(|i| i.key_pressed(Key::Escape)) {
            self.editor = None;
        }
    }
}
