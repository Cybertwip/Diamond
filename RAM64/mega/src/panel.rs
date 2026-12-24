mod bank;
mod compression;
mod guide;
mod spacing;
use crate::memory::BankLayout;
use crate::{
    cpu::{Arch, Cpu, Mode},
    demo, device, hello, host, loader,
    worker::{Reply, Task, View, Worker},
};
use eframe::egui::*;

use std::sync::{Arc, LazyLock};
use std::time::{Duration, Instant};

static ICON: LazyLock<Arc<IconData>> = LazyLock::new(|| {
    Arc::new(
        eframe::icon_data::from_png_bytes(include_bytes!("../assets/ram64.png"))
            .expect("invalid embedded ram64 icon"),
    )
});

const BACK: Color32 = Color32::from_rgb(14, 21, 30);
const CARD: Color32 = Color32::from_rgb(23, 33, 46);
const LINE: Color32 = Color32::from_rgb(48, 64, 81);
const INK: Color32 = Color32::from_rgb(231, 240, 247);
const GRAY: Color32 = Color32::from_rgb(161, 180, 199);
const MINT: Color32 = Color32::from_rgb(97, 231, 190);
const BLUE: Color32 = Color32::from_rgb(135, 193, 255);
const PEACH: Color32 = Color32::from_rgb(255, 161, 126);

fn card(ui: &mut Ui, body: impl FnOnce(&mut Ui)) {
    Frame::new()
        .fill(CARD)
        .stroke(Stroke::new(1.0_f32, LINE))
        .corner_radius(12)
        .inner_margin(15)
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            body(ui);
        });
}

fn button(label: &str, color: Color32, width: f32) -> Button<'static> {
    let foreground = if color == LINE { INK } else { BACK };
    Button::new(
        RichText::new(label.to_owned())
            .size(15.0)
            .strong()
            .color(foreground),
    )
    .min_size(vec2(width, 36.0))
    .fill(color)
    .corner_radius(7)
}

fn label(ui: &mut Ui, title: &str) {
    ui.label(RichText::new(title).monospace().color(GRAY).size(12.0));
}

fn style(ctx: &Context) {
    let mut style = (*ctx.style()).clone();
    style.visuals = Visuals::dark();
    style.visuals.override_text_color = Some(INK);
    style.visuals.panel_fill = BACK;
    style.visuals.window_fill = CARD;
    style.visuals.extreme_bg_color = BACK;
    style.visuals.widgets.inactive.bg_fill = LINE;
    style.visuals.widgets.inactive.weak_bg_fill = LINE;
    style.visuals.widgets.hovered.bg_stroke = Stroke::new(1.0_f32, BLUE);
    style.visuals.selection.bg_fill = Color32::from_rgb(35, 86, 126);
    style.spacing.item_spacing = vec2(10.0, 8.0);
    style.spacing.button_padding = vec2(12.0, 7.0);
    style.spacing.interact_size.y = 30.0;
    style
        .text_styles
        .insert(TextStyle::Body, FontId::proportional(15.0));
    style
        .text_styles
        .insert(TextStyle::Button, FontId::proportional(15.0));
    ctx.set_style(style);
}

mod program;
use program::Program;

#[derive(Clone, Copy, PartialEq)]
enum Action {
    Read,
    Step,
    Switch,
    Connect,
    Configure,
    Check,
    Upload,
    Sweep,
    Store,
}

#[derive(Clone, Copy, PartialEq)]
enum Confirm {
    Upload,
    Sweep,
}

struct Panel {
    worker: Worker,
    logo: TextureHandle,
    guide: guide::Guide,
    es: bool,
    hardware: bool,
    layout: BankLayout,
    tested: bool,
    ports: Vec<String>,
    port: String,
    pending: Option<Action>,
    confirm: Option<Confirm>,
    editor: Option<String>,
    view: Option<View>,
    program: Program,
    running: bool,
    next: Instant,
    message: String,
    error: bool,
}

impl Panel {
    fn new(ctx: &Context, layout: BankLayout) -> Self {
        style(ctx);
        let logo = ctx.load_texture(
            "ram64",
            ColorImage::from_rgba_unmultiplied(
                [ICON.width as usize, ICON.height as usize],
                &ICON.rgba,
            ),
            TextureOptions::LINEAR.with_mipmap_mode(Some(TextureFilter::Linear)),
        );
        let mut panel = Self {
            worker: Worker::new(ctx.clone()),
            logo,
            guide: Default::default(),
            es: false,
            hardware: false,
            layout,
            tested: false,
            ports: Vec::new(),
            port: String::new(),
            pending: None,
            confirm: None,
            editor: None,
            view: None,
            program: Program::preset("Hola mundo", host()),
            running: false,
            next: Instant::now(),
            message: String::new(),
            error: false,
        };
        panel.dispatch(Task::Simulator(panel.layout), Action::Switch);
        panel
    }

    fn tr(&self, en: &'static str, es: &'static str) -> &'static str {
        if self.es {
            es
        } else {
            en
        }
    }

    fn rescan(&mut self) {
        self.ports = device::ports();
        if !self.ports.contains(&self.port) {
            self.port = if self.ports.len() == 1 {
                self.ports[0].clone()
            } else {
                String::new()
            };
        }
    }

    fn dispatch(&mut self, task: Task, kind: Action) {
        if self.pending.is_some() {
            return;
        }
        if kind != Action::Read {
            self.message.clear();
            self.error = false;
        }
        if matches!(
            kind,
            Action::Connect | Action::Configure | Action::Switch | Action::Sweep
        ) {
            self.tested = false;
        }
        self.pending = Some(kind);
        if self.worker.jobs.send(task).is_err() {
            self.failure("Worker stopped".into());
        }
    }

    fn failure(&mut self, error: String) {
        self.pending = None;
        self.view = None;
        self.running = false;
        self.error = true;
        self.message = error;
    }

    fn poll(&mut self) {
        if self.pending.is_none() {
            return;
        }
        let reply = match self.worker.replies.try_recv() {
            Ok(r) => r,
            Err(std::sync::mpsc::TryRecvError::Empty) => return,
            Err(_) => Err("Worker stopped".into()),
        };
        let kind = self.pending.take().unwrap();
        match reply {
            Ok(Reply::State(view)) => {
                if view.halted {
                    self.running = false;
                }
                if kind == Action::Sweep {
                    self.tested = true;
                    self.message = format!(
                        "{} · {} {} × {} {}",
                        self.tr("Passed", "Prueba correcta"),
                        view.sample.layout.cells(),
                        self.tr("pins", "pines"),
                        view.sample.layout.levels(),
                        self.tr("levels", "niveles")
                    );
                } else if kind == Action::Store {
                    self.message = self
                        .tr("zRAM written and verified", "zRAM escrita y verificada")
                        .into();
                }
                self.view = Some(view);
            }
            Ok(Reply::Full(view)) => {
                self.running = false;
                self.message = crate::zram::FULL.into();
                self.error = true;
                self.view = Some(view);
            }
            Ok(Reply::Disconnected) => {
                self.view = None;
            }
            Ok(Reply::Programmed(log)) => {
                self.message = if kind == Action::Upload {
                    self.tr(
                        "Upload verified. Unplug USB before wiring.",
                        "Carga verificada. Desconecta el USB antes de cablear.",
                    )
                    .into()
                } else {
                    format!(
                        "{}  {}",
                        self.tr("Build passed.", "Compilación correcta."),
                        log.lines().next().unwrap_or("")
                    )
                };
            }
            Err(e) => {
                self.failure(e);
                if !self.hardware {
                    // A bad program should leave the simulator ready to load another file.
                    let message = std::mem::take(&mut self.message);
                    self.dispatch(Task::Simulator(self.layout), Action::Switch);
                    self.message = message;
                    self.error = true;
                }
            }
        }
        self.next = Instant::now() + Duration::from_millis(if self.running { 145 } else { 800 });
    }

    fn schedule(&mut self, ctx: &Context) {
        if self.pending.is_some()
            || self.view.is_none()
            || self.confirm.is_some()
            || self.editor.is_some()
        {
            return;
        }
        if self.next <= Instant::now() {
            if self.running {
                self.dispatch(Task::Tick, Action::Step);
            } else {
                self.dispatch(Task::Read, Action::Read);
            }
        } else {
            ctx.request_repaint_after(self.next.saturating_duration_since(Instant::now()));
        }
    }

    fn reset(&mut self, step: bool) {
        match self.program.cpu() {
            Ok(cpu) => self.dispatch(Task::Reset(cpu, step), Action::Step),
            Err(e) => {
                self.message = e;
                self.error = true;
                self.running = false;
            }
        }
    }

    fn advance(&mut self, run: bool) {
        if self.running {
            self.running = false;
            return;
        }
        if self.pending.is_some() {
            return;
        }
        self.running = run;
        if self
            .view
            .as_ref()
            .is_some_and(|v| v.last.is_empty() || v.halted)
        {
            self.reset(true);
        } else {
            self.dispatch(Task::Tick, Action::Step);
        }
    }

    fn switch(&mut self, hardware: bool) {
        self.running = false;
        self.view = None;
        self.hardware = hardware;
        if hardware {
            self.rescan();
            self.dispatch(Task::Disconnect, Action::Switch);
        } else {
            self.dispatch(Task::Simulator(self.layout), Action::Switch);
        }
    }

    fn header(&mut self, ui: &mut Ui) {
        ui.horizontal(|ui| {
            ui.image((self.logo.id(), vec2(44., 44.)));
            ui.label(RichText::new("RAM64").size(26.).strong());
            ui.add_space(18.);
            ui.add_enabled_ui(self.pending.is_none() && !self.running, |ui| {
                if ui
                    .selectable_label(!self.hardware, self.tr("Simulator", "Simulador"))
                    .clicked()
                    && self.hardware
                {
                    self.switch(false);
                }
                if ui.selectable_label(self.hardware, "Mega 2560").clicked() && !self.hardware {
                    self.switch(true);
                }
            });
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                ui.selectable_value(&mut self.es, true, "ES");
                ui.selectable_value(&mut self.es, false, "EN");
                ui.separator();
                let name = if self.guide.open {
                    self.tr("Back to panel", "Volver al panel")
                } else {
                    self.tr("Wiring guide", "Cableado")
                };
                if ui
                    .add(button(
                        name,
                        if self.guide.open { BLUE } else { LINE },
                        132.,
                    ))
                    .clicked()
                {
                    self.guide.open = !self.guide.open;
                }
            });
        });
        ui.separator();
    }

    fn hardware_controls(&mut self, ui: &mut Ui) {
        let connected = self.view.is_some();
        let ready = self.pending.is_none() && !self.running;
        ui.horizontal_wrapped(|ui| {
            ui.add_enabled_ui(ready && !connected, |ui| {
                let selected = if self.port.is_empty() {
                    self.tr("Select USB port", "Elige puerto USB")
                } else {
                    &self.port
                };
                ComboBox::from_id_salt("port")
                    .width(228.)
                    .selected_text(selected)
                    .truncate()
                    .show_ui(ui, |ui| {
                        for port in &self.ports {
                            ui.selectable_value(&mut self.port, port.clone(), port);
                        }
                    });
                if ui.button(self.tr("Rescan", "Buscar")).clicked() {
                    self.rescan();
                }
            });
            if connected {
                if ui
                    .add_enabled(
                        ready,
                        button(self.tr("Disconnect", "Desconectar"), PEACH, 116.),
                    )
                    .clicked()
                {
                    self.dispatch(Task::Disconnect, Action::Switch);
                }
                ui.colored_label(MINT, "Mega 2560   ·   USB 115200");
            } else {
                if ui
                    .add_enabled(
                        ready && !self.port.is_empty(),
                        button(self.tr("Connect", "Conectar"), MINT, 100.),
                    )
                    .clicked()
                {
                    self.dispatch(
                        Task::Connect(self.port.clone(), self.layout),
                        Action::Connect,
                    );
                }
                if ui
                    .add_enabled(
                        ready,
                        button(self.tr("Check build", "Compilar"), LINE, 110.),
                    )
                    .clicked()
                {
                    self.dispatch(Task::Program(None), Action::Check);
                }
                if ui
                    .add_enabled(
                        ready && !self.port.is_empty(),
                        button(self.tr("Upload", "Subir"), PEACH, 90.),
                    )
                    .clicked()
                {
                    self.confirm = Some(Confirm::Upload);
                }
            }
        });
        if !connected {
            ui.colored_label(GRAY, self.tr(
                "USB only. Connect clears RAM. Use 1 kΩ or two 470 Ω resistors in series per capacitor.",
                "Solo USB. Conectar borra la RAM. Usa 1 kΩ o dos resistencias de 470 Ω en serie por capacitor."));
        }
    }

    fn program_controls(&mut self, ui: &mut Ui) {
        let ready = self.pending.is_none() && !self.running && !self.changed();
        let connected = self.view.is_some();
        let halted = self.view.as_ref().is_some_and(|v| v.halted);
        card(ui, |ui| {
            ui.horizontal_wrapped(|ui| {
                ui.add_enabled_ui(ready, |ui| {
                    ComboBox::from_id_salt("program")
                        .width(178.)
                        .selected_text(&self.program.name)
                        .truncate()
                        .show_ui(ui, |ui| {
                            for a in [
                                host(),
                                if host() == Arch::X64 {
                                    Arch::Arm64
                                } else {
                                    Arch::X64
                                },
                            ] {
                                label(ui, a.name());
                                for name in ["Hola mundo", "Return 42", "5 + 7", "Load / Store"] {
                                    if ui
                                        .selectable_label(
                                            self.program.arch == a && self.program.name == name,
                                            name,
                                        )
                                        .clicked()
                                    {
                                        self.program = Program::preset(name, a);
                                        if connected && self.program.fits(self.layout) {
                                            self.reset(false);
                                        }
                                    }
                                }
                            }
                        });
                    if ui.button(self.tr("Open…", "Abrir…")).clicked() {
                        if let Some(path) = rfd::FileDialog::new()
                            .add_filter("RAM64", &["bin", "elf", "o"])
                            .pick_file()
                        {
                            match Program::from_path(&path) {
                                Ok(program) => {
                                    self.program = program;
                                    self.message.clear();
                                    self.error = false;
                                    if connected && self.program.fits(self.layout) {
                                        self.reset(false);
                                    }
                                }
                                Err(e) => {
                                    self.error = true;
                                    self.message = e;
                                }
                            }
                        }
                    }
                });
                label(
                    ui,
                    &format!(
                        "{}  ·  {} B",
                        self.program.arch.name(),
                        self.program.bytes.len()
                    ),
                );
                let fits = self.program.fits(self.layout);
                let connected = connected && fits;
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if ui
                        .add_enabled(
                            connected && ready,
                            button(self.tr("Reset", "Reiniciar"), LINE, 85.),
                        )
                        .clicked()
                    {
                        self.reset(false);
                    }
                    if ui
                        .add_enabled(
                            connected && ready,
                            button(self.tr("Step", "Paso"), LINE, 74.),
                        )
                        .clicked()
                    {
                        self.advance(false);
                    }
                    let run = if self.running {
                        self.tr("Pause", "Pausa")
                    } else if halted {
                        self.tr("Replay", "Repetir")
                    } else {
                        self.tr("Run", "Ejecutar")
                    };
                    if ui
                        .add_enabled(
                            connected && (ready || self.running),
                            button(run, if self.running { PEACH } else { MINT }, 105.),
                        )
                        .clicked()
                    {
                        self.advance(true);
                    }
                });
                if !fits {
                    ui.end_row();
                    let reason = if self.layout.zram {
                        self.tr(
                            "This program does not fit after compression.",
                            "El programa no cabe tras la compresión.",
                        )
                        .into()
                    } else {
                        format!(
                            "{} {} B.",
                            self.tr("This program needs", "Este programa requiere"),
                            self.program.required_bytes()
                        )
                    };
                    ui.colored_label(
                        PEACH,
                        format!(
                            "{} {}",
                            reason,
                            self.tr(
                                "Add capacitors or reduce the voltage step.",
                                "Añade capacitores o reduce el paso de voltaje."
                            )
                        ),
                    );
                }
            });
        });
    }

    fn status(&self, ui: &mut Ui) {
        let progress = match self.pending {
            Some(Action::Connect) => self.tr(
                "Identifying Mega and initializing cells…",
                "Identificando la Mega e iniciando celdas…",
            ),
            Some(Action::Sweep) => self.tr(
                "Testing every level on each pin…",
                "Probando todos los niveles de cada pin…",
            ),
            Some(Action::Configure) => self.tr("Configuring bank…", "Configurando banco…"),
            Some(Action::Check) => self.tr("Compiling…", "Compilando…"),
            Some(Action::Upload) => self.tr(
                "Uploading and verifying. Keep USB connected.",
                "Cargando y verificando. Mantén el USB conectado.",
            ),
            _ => "",
        };
        if !progress.is_empty() {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(progress);
            });
        } else if !self.message.is_empty() {
            ScrollArea::vertical()
                .id_salt("status")
                .max_height(92.)
                .show(ui, |ui| {
                    ui.colored_label(if self.error { PEACH } else { MINT }, &self.message);
                });
        }
    }

    fn dashboard(&mut self, ui: &mut Ui) {
        if self.hardware {
            self.hardware_controls(ui);
        }
        self.status(ui);
        self.spacing_controls(ui);
        self.program_controls(ui);
        card(ui, |ui| {
            ui.horizontal(|ui| {
                ui.heading(self.tr("Capacitor bank", "Banco de capacitores"));
                if let Some(view) = &self.view {
                    let active = view.sample.layout;
                    label(
                        ui,
                        &format!("{} bits  ·  {} ADC", active.total_bits(), active.step()),
                    );
                }
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if ui
                        .add_enabled(
                            self.view.is_some()
                                && !self.changed()
                                && !self.running
                                && self.pending.is_none(),
                            button(self.tr("Test cells", "Probar celdas"), LINE, 122.),
                        )
                        .clicked()
                    {
                        self.confirm = Some(Confirm::Sweep);
                    }
                    let caption = if !self.hardware {
                        self.tr("Simulated · V", "Simulación · V")
                    } else if self.view.is_none() {
                        self.tr("Disconnected", "Sin conexión")
                    } else {
                        self.tr("ADC · V at 5 V nominal", "ADC · V a 5 V nominales")
                    };
                    ui.colored_label(if self.hardware { BLUE } else { MINT }, caption);
                });
            });
            let extra = (ui.ctx().screen_rect().height() - if self.hardware { 843. } else { 774. })
                .clamp(0., 72.);
            bank::plot(
                ui,
                self.view.as_ref().map(|v| &v.sample),
                self.layout,
                extra,
            );
            ui.allocate_ui_with_layout(vec2(ui.available_width(), 15.), Layout::left_to_right(Align::Center), |ui| {
                let legend = self.tr(
                    "Cell / pin / V / hex   ·   Bytes (B) + spare bits (b), low bits first",
                    "Celda / pin / V / hex   ·   Bytes (B) + bits (b), bits bajos primero");
                if let Some((id, count)) = self.view.as_ref().and_then(|v|
                    v.sample.scan_id.map(|id| (id, v.sample.layout.cells().div_ceil(2)))) {
                    let scan = self.tr("Scan", "Lectura");
                    let blocks = self.tr("blocks", "bloques");
                    let per_pin = self.tr("samples/pin", "muestras/pin");
                    let summary = format!("{scan} #{id}  ·  {count} {blocks}  ·  8 × 8 {per_pin}");
                    ui.label(RichText::new(summary).monospace().color(GRAY).size(12.))
                        .on_hover_text(format!("{legend}\n{}", self.tr(
                            "Each block covers up to two pins. Averages are rounded to 1/8 ADC count. Extra resolution depends on signal stability and noise.",
                            "Cada bloque abarca hasta dos pines. Las medias se redondean a 1/8 de cuenta ADC. La resolución depende de la estabilidad y el ruido.")));
                } else {
                    label(ui, legend);
                }
                if let Some(view) = &self.view {
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if let Some(n) = view.sample.charge_pulses {
                            let units = self.tr("pulses", "pulsos");
                            ui.label(RichText::new(format!("750 kHz  ·  {n} {units}"))
                                .color(MINT).monospace().size(12.))
                                .on_hover_text(self.tr(
                                    "Average within each burst. D54–D69 share A0–A15. The counter tracks pull-up pulses since initialization. Voltage readings still use the 10-bit ADC.",
                                    "Frecuencia media de cada ráfaga. D54–D69 comparten A0–A15. El contador registra pulsos de carga desde el inicio. El ADC sigue midiendo a 10 bits."));
                        } else {
                            label(ui, self.tr("Upgrade to RAM64/6", "Actualiza a RAM64/6"));
                        }
                    });
                }
            });
            self.compression_panel(ui);
        });
        card(ui, |ui| {
            ui.horizontal(|ui| {
                ui.heading(self.tr("Output", "Salida"));
                if let Some(view) = &self.view {
                    let status = if view.halted {
                        self.tr("Finished", "Finalizado")
                    } else if self.running {
                        self.tr("Running", "Ejecutando")
                    } else if view.last.is_empty() || view.last.starts_with("LOAD ") {
                        self.tr("Ready", "Listo")
                    } else {
                        self.tr("Paused", "En pausa")
                    };
                    ui.colored_label(MINT, status);
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        label(
                            ui,
                            &format!(
                                "PC  {:04X}     {}  {}",
                                view.pc,
                                if self.program.arch == Arch::X64 {
                                    "RAX"
                                } else {
                                    "X0"
                                },
                                view.result
                            ),
                        );
                    });
                }
            });
            Frame::new()
                .fill(BACK)
                .corner_radius(7)
                .inner_margin(10)
                .show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ScrollArea::vertical()
                        .id_salt("output")
                        .max_height(105.)
                        .stick_to_bottom(true)
                        .show(ui, |ui| {
                            ui.set_min_height(42.);
                            if let Some(v) = &self.view {
                                let out = String::from_utf8_lossy(&v.output);
                                if out.is_empty() {
                                    let hint = if v.halted {
                                        self.tr(
                                            "See the result in the register above.",
                                            "Consulta el resultado en el registro de arriba.",
                                        )
                                    } else if v.last.is_empty() || v.last.starts_with("LOAD ") {
                                        self.tr(
                                            "Press Run to start the selected program.",
                                            "Pulsa Ejecutar para iniciar el programa seleccionado.",
                                        )
                                    } else {
                                        "_"
                                    };
                                    ui.colored_label(GRAY, hint);
                                } else {
                                    ui.label(
                                        RichText::new(out.as_ref())
                                            .monospace()
                                            .size(18.)
                                            .color(MINT),
                                    );
                                }
                            }
                        });
                });
            let last = self.view.as_ref().map(|v| v.last.as_str()).unwrap_or("");
            label(
                ui,
                if last.is_empty() {
                    self.tr("Volatile memory", "Memoria volátil")
                } else {
                    last
                },
            );
        });
    }

    fn confirm(&mut self, ctx: &Context, action: Confirm) {
        let upload = action == Confirm::Upload;
        let modal = Modal::new(Id::new("confirm"));
        modal.show(ctx,|ui|{
            ui.set_width(400.);
            if upload{
                ui.heading(self.tr("Replace the sketch?","¿Sustituir el programa?"));
                ui.colored_label(BLUE,&self.port);
                ui.label(self.tr("Check the port. Connect a bare Mega 2560 via USB. Upload erases the current sketch.",
                    "Revisa el puerto. Conecta solo la Mega 2560 por USB. Subir borra el programa actual."));
            }else{
                let n = self.layout.cells();
                ui.heading(if self.es {format!("¿Probar las {n} celdas?")} else {format!("Test all {n} cells?")});
                ui.label(self.tr("This stops the program and overwrites the entire bank.","Se detendrá el programa y se sobrescribirá toda la RAM."));
            }
            ui.horizontal(|ui|{
                if ui.button(self.tr("Cancel","Cancelar")).clicked(){self.confirm=None;}
                let name=if upload{self.tr("Upload","Subir")}else{self.tr("Test cells","Probar celdas")};
                if ui.add(button(name,if upload{PEACH}else{MINT},120.)).clicked(){
                    self.confirm=None;
                    if upload{self.dispatch(Task::Program(Some(self.port.clone())),Action::Upload);}
                    else{self.dispatch(Task::Sweep,Action::Sweep);}
                }
            });
        });
        if ctx.input(|i| i.key_pressed(Key::Escape)) {
            self.confirm = None;
        }
    }

    fn render(&mut self, ctx: &Context) {
        self.poll();
        CentralPanel::default()
            .frame(Frame::new().fill(BACK).inner_margin(20))
            .show(ctx, |ui| {
                self.header(ui);
                if self.guide.open {
                    self.guide.draw(ui, self.es);
                } else {
                    ScrollArea::vertical().show(ui, |ui| self.dashboard(ui));
                }
            });
        if let Some(action) = self.confirm {
            self.confirm(ctx, action);
        }
        if self.editor.is_some() {
            self.edit_page(ctx);
        }
        self.schedule(ctx);
    }
}

impl eframe::App for Panel {
    fn update(&mut self, ctx: &Context, _: &mut eframe::Frame) {
        self.render(ctx);
    }
}

pub fn open(layout: BankLayout) -> eframe::Result {
    eframe::run_native(
        "RAM64",
        eframe::NativeOptions {
            viewport: ViewportBuilder::default()
                .with_icon(Arc::clone(&ICON))
                .with_inner_size([980., 774.])
                .with_min_inner_size([850., 565.]),
            ..Default::default()
        },
        Box::new(move |cc| Ok(Box::new(Panel::new(&cc.egui_ctx, layout)))),
    )
}

#[cfg(test)]
mod tests;
