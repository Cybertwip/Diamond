use super::*;

const PAGES: [[&[u8]; 6]; 2] = [
    [
        include_bytes!("../../docs/wiring-1.png"),
        include_bytes!("../../docs/wiring-2.png"),
        include_bytes!("../../docs/wiring-3.png"),
        include_bytes!("../../docs/wiring-4.png"),
        include_bytes!("../../docs/wiring-5.png"),
        include_bytes!("../../docs/wiring-6.png"),
    ],
    [
        include_bytes!("../../docs/wiring-es-1.png"),
        include_bytes!("../../docs/wiring-es-2.png"),
        include_bytes!("../../docs/wiring-es-3.png"),
        include_bytes!("../../docs/wiring-es-4.png"),
        include_bytes!("../../docs/wiring-es-5.png"),
        include_bytes!("../../docs/wiring-es-6.png"),
    ],
];

#[derive(Default)]
pub struct Guide {
    pub open: bool,
    page: usize,
    image: Option<(usize, TextureHandle)>,
    zoom: bool,
}

impl Guide {
    pub fn draw(&mut self, ui: &mut Ui, es: bool) {
        ui.horizontal(|ui| {
            ui.spacing_mut().button_padding.x = 7.;
            ui.spacing_mut().item_spacing.x = 5.;
            for (i, (en, spanish)) in [
                ("1   Wiring", "1   Cableado"),
                ("2   Pins & rows", "2   Pines y filas"),
                ("3   First run", "3   Primera prueba"),
                ("4   Capacity", "4   Capacidad"),
                ("5   Pulses", "5   Pulsos"),
                ("6   Scan", "6   Lectura"),
            ]
            .iter()
            .enumerate()
            {
                ui.selectable_value(&mut self.page, i, if es { *spanish } else { *en });
            }
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if ui
                    .button(if es { "Guardar PDF" } else { "Save PDF" })
                    .clicked()
                {
                    let (name, data): (_, &[u8]) = if es {
                        ("RAM64-es.pdf", include_bytes!("../../docs/wiring-es.pdf"))
                    } else {
                        ("RAM64-en.pdf", include_bytes!("../../docs/wiring.pdf"))
                    };
                    if let Some(path) = rfd::FileDialog::new()
                        .set_file_name(name)
                        .add_filter("PDF", &["pdf"])
                        .save_file()
                    {
                        if let Err(e) = std::fs::write(path, data) {
                            rfd::MessageDialog::new()
                                .set_title("RAM64")
                                .set_description(e.to_string())
                                .show();
                        }
                    }
                }
                ui.toggle_value(&mut self.zoom, "150%");
            });
        });
        let id = self.page + PAGES[0].len() * es as usize;
        if self.image.as_ref().map(|v| v.0) != Some(id) {
            let data =
                eframe::icon_data::from_png_bytes(PAGES[es as usize][self.page]).expect("guide");
            self.image = Some((
                id,
                ui.ctx().load_texture(
                    "guide",
                    ColorImage::from_rgba_unmultiplied(
                        [data.width as usize, data.height as usize],
                        &data.rgba,
                    ),
                    TextureOptions::LINEAR,
                ),
            ));
        }
        let tex = &self.image.as_ref().unwrap().1;
        let width = ui.available_width() * if self.zoom { 1.5 } else { 1.0 };
        ScrollArea::both()
            .id_salt(("guide", id, self.zoom))
            .show(ui, |ui| {
                ui.add(Image::new(tex).fit_to_exact_size(vec2(width, width * 576.0 / 912.0)));
            });
    }
}
