// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]
mod audio;
mod controls;
mod gip;
mod lan;
#[cfg(feature = "display-test")]
mod smoke;
mod ui;
mod usb;
mod video;

use egui::{epaint, Color32, ColorImage, Rect, TextureHandle, TextureOptions, ViewportId};
use egui_wgpu::winit::Painter;
use std::{
    io::Cursor,
    net::Ipv4Addr,
    num::NonZeroU32,
    sync::Arc,
    thread,
    time::{Duration, Instant},
};
use ui::{Action, Panel};
use usb::{Result, Session, Source};
use winit::{
    application::ApplicationHandler,
    dpi::LogicalSize,
    event::{ElementState, WindowEvent},
    event_loop::{ActiveEventLoop, ControlFlow, EventLoop, EventLoopProxy},
    keyboard::{Key, ModifiersState, NamedKey, PhysicalKey},
    monitor::MonitorHandle,
    window::{Icon, Window, WindowId},
};

enum Event {
    Frame,
    Sources(Vec<Source>, Option<String>),
}

fn ordered_sources(ports: Vec<String>, peers: Vec<Ipv4Addr>, has_key: bool) -> Vec<Source> {
    let usb = ports.into_iter().map(Source::Usb);
    let wifi = peers.into_iter().map(Source::Lan);
    if has_key {
        wifi.chain(usb).collect()
    } else {
        usb.chain(wifi).collect()
    }
}

// Preserve a manual choice or the same handheld within the preferred transport.
fn source_index(sources: &[Source], previous: Option<&Source>, explicit: &mut bool) -> usize {
    if let Some(index) = sources.iter().position(|s| Some(s) == previous) {
        if *explicit
            || std::mem::discriminant(&sources[index]) == std::mem::discriminant(&sources[0])
        {
            return index;
        }
    }
    *explicit = false;
    0
}

fn output_id() -> ViewportId {
    ViewportId::from_hash_of("external")
}

fn icon() -> Result<(Icon, ColorImage)> {
    let mut reader =
        png::Decoder::new(Cursor::new(include_bytes!("../assets/diamond-128.png"))).read_info()?;
    let mut data = vec![0; 128 * 128 * 4];
    let info = reader.next_frame(&mut data)?;
    let image = ColorImage::from_rgba_unmultiplied([128, 128], &data);
    Ok((Icon::from_rgba(data, info.width, info.height)?, image))
}

struct Desktop {
    main: Arc<Window>,
    output: Option<Arc<Window>>,
    monitors: Vec<MonitorHandle>,
    ctx: egui::Context,
    input: egui_winit::State,
    painter: Painter,
    allocated: bool,
    gem: TextureHandle,
    panel: Panel,
    sources: Vec<Source>,
    session: Option<Arc<Session>>,
    proxy: EventLoopProxy<Event>,
    next_scan: Instant,
    pads: controls::Gamepads,
    wired: gip::Wired,
    next_pad: Instant,
    modifiers: ModifiersState,
    scanning: bool,
}

impl Drop for Desktop {
    fn drop(&mut self) {
        if let Some(session) = &self.session {
            session.stop();
        }
    }
}

impl Desktop {
    fn new(el: &ActiveEventLoop, proxy: EventLoopProxy<Event>) -> Result<Self> {
        let (app_icon, image) = icon()?;
        let attrs = Window::default_attributes()
            .with_title("Diamond Stream")
            .with_inner_size(LogicalSize::new(1056, 672))
            .with_min_inner_size(LogicalSize::new(816, 580))
            .with_window_icon(Some(app_icon))
            .with_visible(false);
        let main = Arc::new(el.create_window(attrs)?);
        let ctx = egui::Context::default();
        ui::theme(&ctx);
        let gem = ctx.load_texture("diamond", image, TextureOptions::LINEAR);
        let input = egui_winit::State::new(
            ctx.clone(),
            ViewportId::ROOT,
            &main,
            Some(main.scale_factor() as f32),
            None,
            None,
        );
        let config = egui_wgpu::WgpuConfiguration {
            desired_maximum_frame_latency: Some(1),
            ..Default::default()
        };
        let mut painter =
            pollster::block_on(Painter::new(ctx.clone(), config, 1, None, false, true));
        pollster::block_on(painter.set_window(ViewportId::ROOT, Some(main.clone())))?;
        let mut desktop = Self {
            main,
            output: None,
            monitors: vec![],
            ctx,
            input,
            painter,
            allocated: false,
            gem,
            panel: Panel::default(),
            sources: vec![],
            session: None,
            proxy,
            next_scan: Instant::now(),
            pads: Default::default(),
            wired: Default::default(),
            next_pad: Instant::now(),
            modifiers: Default::default(),
            scanning: false,
        };
        desktop.refresh_monitors(el);
        desktop.main.set_visible(true);
        desktop.main.request_redraw();
        Ok(desktop)
    }

    fn scan(&mut self) {
        if self.session.is_some() || self.scanning || self.panel.manual {
            return;
        }
        self.scanning = true;
        let proxy = self.proxy.clone();
        thread::spawn(move || {
            let mut error = None;
            let (wireless, ports) = thread::scope(|scope| {
                let wifi = scope.spawn(lan::discover);
                let ports = usb::ports();
                (
                    wifi.join()
                        .unwrap_or_else(|_| Err("discovery stopped".into())),
                    ports,
                )
            });
            let ports = ports.unwrap_or_else(|e| {
                error = Some(format!("USB discovery failed. {e}"));
                vec![]
            });
            let peers = wireless.unwrap_or_else(|e| {
                error = Some(format!("Wi-Fi discovery failed. {e}"));
                vec![]
            });
            let found = ordered_sources(ports, peers, usb::has_identity());
            let _ = proxy.send_event(Event::Sources(found, error));
        });
    }

    fn refresh_monitors(&mut self, el: &ActiveEventLoop) {
        let monitors: Vec<_> = el.available_monitors().collect();
        let current = self.main.current_monitor();
        let labels: Vec<_> = monitors
            .iter()
            .enumerate()
            .map(|(i, m)| {
                let size = m.size();
                let name = if Some(m) == current.as_ref() {
                    "This screen".into()
                } else {
                    m.name()
                        .filter(|s| !s.starts_with("Monitor #"))
                        .unwrap_or_else(|| format!("Display {}", i + 1))
                };
                format!("{name}   ·   {} × {}", size.width, size.height)
            })
            .collect();
        if monitors == self.monitors && labels == self.panel.displays {
            return;
        }
        let selected = self
            .monitors
            .get(self.panel.display)
            .and_then(|m| monitors.iter().position(|a| a == m));
        if self.output.is_some() && selected.is_none() {
            self.end_output();
            self.panel.message = Some("Display disconnected. Preview is still available.".into());
        }
        // If the TV arrives after launch, offer it as the initial target.
        let new_tv = self.monitors.len() == 1 && monitors.len() > 1 && !self.panel.sending;
        self.panel.display = selected
            .filter(|_| !new_tv)
            .or_else(|| monitors.iter().position(|m| Some(m) != current.as_ref()))
            .unwrap_or(0);
        self.monitors = monitors;
        self.panel.displays = labels;
        self.main.request_redraw();
    }

    fn begin_output(&mut self, el: &ActiveEventLoop) -> Result<()> {
        let monitor = self
            .monitors
            .get(self.panel.display)
            .ok_or("Display unavailable")?
            .clone();
        let attrs = Window::default_attributes()
            .with_title("Diamond Stream  ·  Output")
            .with_visible(false)
            .with_decorations(false);
        #[cfg(not(target_os = "macos"))]
        let attrs =
            attrs.with_fullscreen(Some(winit::window::Fullscreen::Borderless(Some(monitor))));
        // Stay in the same Space so the preview and controls remain on the Mac.
        #[cfg(target_os = "macos")]
        let attrs = attrs
            .with_position(monitor.position())
            .with_inner_size(monitor.size());
        self.attach_output(el, attrs, true)
    }

    fn attach_output(
        &mut self,
        el: &ActiveEventLoop,
        attrs: winit::window::WindowAttributes,
        fullscreen: bool,
    ) -> Result<()> {
        let window = Arc::new(el.create_window(attrs)?);
        pollster::block_on(self.painter.set_window(output_id(), Some(window.clone())))?;
        window.set_cursor_visible(!fullscreen);
        window.set_visible(true);
        #[cfg(target_os = "macos")]
        {
            use winit::platform::macos::WindowExtMacOS;
            if fullscreen {
                window.set_simple_fullscreen(true);
            }
        }
        window.request_redraw();
        self.output = Some(window);
        self.panel.sending = true;
        Ok(())
    }

    fn end_output(&mut self) {
        if let Some(window) = self.output.take() {
            #[cfg(target_os = "macos")]
            {
                use winit::platform::macos::WindowExtMacOS;
                window.set_simple_fullscreen(false);
            }
            window.set_visible(false);
            self.painter
                .gc_viewports(&[ViewportId::ROOT].into_iter().collect());
            self.main.request_redraw();
        }
        self.panel.sending = false;
    }

    fn stop(&mut self) {
        if let Some(worker) = self.session.take() {
            worker.stop();
        }
        self.end_output();
        self.panel.connecting = false;
        self.panel.live = false;
        self.panel.pairing = None;
        self.panel.fps = None;
        self.panel.controls.keys = 0;
        self.panel.audio_failed = false;
        self.panel.supports_audio = false;
        self.panel.supports_pad = false;
        self.next_scan = Instant::now();
        self.main.request_redraw();
    }

    fn focused(&self) -> bool {
        self.main.has_focus() || self.output.as_ref().is_some_and(|w| w.has_focus())
    }

    fn share(&self) {
        let Some(session) = &self.session else {
            return;
        };
        let input = if self.panel.live && self.panel.supports_pad && self.focused() {
            self.panel.controls.report()
        } else {
            None
        };
        session.share(input, self.panel.muted);
    }

    fn poll_pad(&mut self, now: Instant) {
        let active = self.focused()
            && (self.panel.controls.open
                || (self.panel.controls.gamepad && (!self.panel.live || self.panel.supports_pad)));
        if !active {
            let c = &mut self.panel.controls;
            self.wired.pause(c.open || c.gamepad);
            c.physical = [0; 8];
            self.next_pad = now;
            return;
        }
        if now >= self.next_pad {
            let (name, report) = match self.wired.sample(!self.panel.controls.open) {
                Some((name, report)) => (Some(name), report),
                None => self.pads.sample(),
            };
            let c = &mut self.panel.controls;
            if c.open && (c.name != name || c.physical != report) {
                self.main.request_redraw();
            }
            c.name = name;
            c.physical = report;
            self.next_pad = now + Duration::from_millis(if c.name.is_some() { 4 } else { 400 });
        }
    }

    fn action(&mut self, el: &ActiveEventLoop, action: Action) {
        self.panel.message = None;
        match action {
            Action::Stop => self.stop(),
            Action::Rate(rate) => {
                self.panel.rate = rate;
                if let Some(session) = &self.session {
                    session.set_rate(rate);
                }
            }
            Action::Connect => {
                let selected = if self.panel.manual {
                    self.panel.ip().map(Source::Lan)
                } else {
                    self.sources.get(self.panel.port).cloned()
                };
                if let Some(source) = selected {
                    self.panel.connecting = true;
                    let proxy = self.proxy.clone();
                    self.session = Some(Session::start(source, self.panel.rate, move || {
                        let _ = proxy.send_event(Event::Frame);
                    }));
                }
            }
            Action::Output if self.panel.sending => self.end_output(),
            Action::Output => {
                if let Err(e) = self.begin_output(el) {
                    self.panel.message = Some(e.to_string());
                }
            }
        }
        self.main.request_redraw();
    }

    fn event(&mut self, event: Event) {
        match event {
            Event::Sources(sources, error) => {
                self.scanning = false;
                if self.session.is_some() {
                    return;
                }
                if sources.is_empty() && error.is_some() {
                    self.panel.message = error;
                }
                let prev = self.sources.get(self.panel.port);
                self.panel.port = source_index(&sources, prev, &mut self.panel.port_selected);
                self.panel.ports = sources.iter().map(Source::label).collect();
                self.sources = sources;
            }
            Event::Frame => {
                let Some(session) = &self.session else {
                    return;
                };
                let mut update = session.latest.lock().unwrap();
                if let Some(error) = update.error.take() {
                    drop(update);
                    self.stop();
                    self.panel.message = Some(error);
                    return;
                }
                self.panel.pairing.clone_from(&update.pairing);
                self.panel.supports_audio = update.supports_audio;
                self.panel.supports_pad = update.supports_pad;
                self.panel.audio_failed = update.audio_failed;
                let frame = update.image.take();
                let origin = update.origin;
                self.panel.fps = update.fps;
                drop(update);
                if let Some(image) = frame {
                    self.panel.live = true;
                    self.panel.connecting = false;
                    self.upload(origin, image);
                }
            }
        }
        self.main.request_redraw();
    }

    // The two surfaces sample one GPU texture. Upload independently of the
    // main window's redraws so minimizing it does not freeze the TV.
    fn upload(&mut self, origin: [usize; 2], image: ColorImage) {
        let render = self.painter.render_state().unwrap();
        let delta = if self.allocated {
            epaint::ImageDelta::partial(origin, image, TextureOptions::LINEAR)
        } else {
            self.allocated = true;
            epaint::ImageDelta::full(image, TextureOptions::LINEAR)
        };
        render
            .renderer
            .write()
            .update_texture(&render.device, &render.queue, ui::VIDEO, &delta);
        if let Some(window) = &self.output {
            window.request_redraw();
        }
        self.main.request_redraw();
    }

    fn draw_output(&mut self, capture: Vec<egui::UserData>) {
        let Some(output) = &self.output else {
            return;
        };
        let size = output.inner_size();
        if size.width == 0 || size.height == 0 {
            return;
        }
        let bounds = Rect::from_min_size(
            egui::Pos2::ZERO,
            egui::vec2(size.width as f32, size.height as f32),
        );
        let mut mesh = egui::Mesh::with_texture(ui::VIDEO);
        mesh.add_rect_with_uv(
            ui::fit(bounds),
            Rect::from_min_max(egui::Pos2::ZERO, egui::pos2(1., 1.)),
            Color32::WHITE,
        );
        let frame = egui::ClippedPrimitive {
            clip_rect: bounds,
            primitive: epaint::Primitive::Mesh(mesh),
        };
        self.painter.paint_and_update_textures(
            output_id(),
            1.,
            [0., 0., 0., 1.],
            &[frame],
            &Default::default(),
            capture,
        );
    }

    fn draw(&mut self, el: &ActiveEventLoop, capture: Vec<egui::UserData>) {
        let input = self.input.take_egui_input(&self.main);
        let controls_were_open = self.panel.controls.open;
        let mut action = None;
        self.panel.wireless =
            self.panel.manual || matches!(self.sources.get(self.panel.port), Some(Source::Lan(_)));
        let output = self.ctx.run(input, |ctx| {
            if let Some(a) = self.panel.show(ctx, self.gem.id()) {
                action = Some(a);
            }
        });
        if controls_were_open != self.panel.controls.open {
            self.panel.controls.physical = [0; 8];
            self.next_pad = Instant::now();
        }
        self.input
            .handle_platform_output(&self.main, output.platform_output);
        let shapes = self.ctx.tessellate(output.shapes, output.pixels_per_point);
        self.painter.paint_and_update_textures(
            ViewportId::ROOT,
            output.pixels_per_point,
            [0., 0., 0., 1.],
            &shapes,
            &output.textures_delta,
            capture,
        );
        if let Some(a) = action {
            self.action(el, a);
        }
        if output.viewport_output[&ViewportId::ROOT].repaint_delay < Duration::from_millis(100) {
            self.main.request_redraw();
        }
    }
}

struct App {
    desktop: Option<Desktop>,
    proxy: EventLoopProxy<Event>,
    #[cfg(feature = "display-test")]
    smoke: Option<std::path::PathBuf>,
    error: Option<String>,
}

impl ApplicationHandler<Event> for App {
    fn resumed(&mut self, el: &ActiveEventLoop) {
        if self.desktop.is_some() {
            return;
        }
        match Desktop::new(el, self.proxy.clone()) {
            Ok(d) => self.desktop = Some(d),
            Err(error) => {
                self.error = Some(error.to_string());
                el.exit();
            }
        }
    }

    fn user_event(&mut self, _: &ActiveEventLoop, event: Event) {
        if let Some(d) = &mut self.desktop {
            d.event(event);
        }
    }

    fn window_event(&mut self, el: &ActiveEventLoop, id: WindowId, event: WindowEvent) {
        let Some(d) = &mut self.desktop else {
            return;
        };
        let main = id == d.main.id();
        if !main && d.output.as_ref().map(|w| w.id()) != Some(id) {
            return;
        }
        match &event {
            WindowEvent::Focused(focus) => {
                d.panel.controls.keys = 0;
                d.panel.controls.physical = [0; 8];
                d.wired.pause(true);
                d.modifiers = ModifiersState::default();
                d.next_pad = Instant::now();
                if !focus {
                    if let Some(session) = &d.session {
                        session.share(None, d.panel.muted);
                    }
                }
            }
            WindowEvent::ModifiersChanged(m) => {
                d.modifiers = m.state();
                if d.modifiers.control_key() || d.modifiers.super_key() || d.modifiers.alt_key() {
                    d.panel.controls.keys = 0;
                    d.share();
                }
            }
            WindowEvent::KeyboardInput {
                event,
                is_synthetic: false,
                ..
            } if d.focused()
                && (d.panel.controls.open
                    || (d.panel.live && d.panel.supports_pad && d.panel.controls.keyboard))
                && !d.modifiers.control_key()
                && !d.modifiers.super_key()
                && !d.modifiers.alt_key() =>
            {
                if let PhysicalKey::Code(key) = event.physical_key {
                    if !event.repeat
                        && d.panel
                            .controls
                            .key(key, event.state == ElementState::Pressed)
                    {
                        if d.panel.controls.open {
                            d.main.request_redraw();
                        }
                        d.share();
                        return;
                    }
                    if event.repeat && controls::BINDINGS.iter().any(|&(k, _, _)| k == key) {
                        return;
                    }
                }
            }
            _ => {}
        }
        if main && d.input.on_window_event(&d.main, &event).repaint {
            d.main.request_redraw();
        }
        match event {
            WindowEvent::CloseRequested if main => {
                d.stop();
                el.exit();
            }
            WindowEvent::CloseRequested => d.end_output(),
            WindowEvent::KeyboardInput { event, .. }
                if !d.panel.controls.open
                    && event.state == ElementState::Pressed
                    && event.logical_key == Key::Named(NamedKey::Escape) =>
            {
                d.end_output()
            }
            WindowEvent::Resized(s) => {
                if let (Some(w), Some(h)) = (NonZeroU32::new(s.width), NonZeroU32::new(s.height)) {
                    let view = if main { ViewportId::ROOT } else { output_id() };
                    d.painter.on_window_resized(view, w, h);
                    if main {
                        d.main.request_redraw();
                    } else if let Some(output) = &d.output {
                        output.request_redraw();
                    }
                }
            }
            WindowEvent::RedrawRequested if main => d.draw(el, vec![]),
            WindowEvent::RedrawRequested => d.draw_output(vec![]),
            _ => (),
        }
    }

    fn about_to_wait(&mut self, el: &ActiveEventLoop) {
        if let Some(d) = &mut self.desktop {
            #[cfg(feature = "display-test")]
            if let Some(dir) = self.smoke.take() {
                self.error = smoke::check(d, el, &dir).err().map(|e| e.to_string());
                el.exit();
                return;
            }
            let now = Instant::now();
            d.poll_pad(now);
            d.share();
            if now >= d.next_scan {
                d.refresh_monitors(el);
                d.scan();
                d.next_scan = now + Duration::from_secs(3);
            }
            el.set_control_flow(ControlFlow::WaitUntil(if d.next_pad > now {
                d.next_pad.min(d.next_scan)
            } else {
                d.next_scan
            }));
        }
    }
}

fn main() -> Result<()> {
    #[cfg(not(feature = "display-test"))]
    match std::env::args().nth(1).as_deref() {
        Some("--help" | "-h") => {
            println!("Diamond Stream\nPreview a J36 over USB Debug or Wi-Fi and send video to a connected display.");
            return Ok(());
        }
        Some(_) => return Err("Use --help for available options".into()),
        None => (),
    }
    let el = EventLoop::<Event>::with_user_event().build()?;
    let mut app = App {
        desktop: None,
        proxy: el.create_proxy(),
        #[cfg(feature = "display-test")]
        smoke: Some(
            std::env::args_os()
                .nth(1)
                .ok_or("Choose a test output folder")?
                .into(),
        ),
        error: None,
    };
    el.run_app(&mut app)?;
    if let Some(error) = app.error {
        return Err(error.into());
    }
    Ok(())
}
