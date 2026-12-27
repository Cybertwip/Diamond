// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Exercise both real window surfaces with synthetic data. No device access.
use super::*;
use std::path::Path;

fn bars() -> ColorImage {
    use crate::video::{HEIGHT, WIDTH};
    let colors = [0xffff, 0xffe0, 0x07ff, 0x07e0, 0xf81f, 0xf800, 0x001f, 0].map(|v: u16| {
        Color32::from_rgb(
            if v & 0xf800 != 0 { 255 } else { 0 },
            if v & 0x07e0 != 0 { 255 } else { 0 },
            if v & 31 != 0 { 255 } else { 0 },
        )
    });
    let mut image = ColorImage::new([WIDTH, HEIGHT], Color32::BLACK);
    for (row, line) in image.pixels.chunks_exact_mut(WIDTH).enumerate() {
        for (x, pixel) in line.iter_mut().enumerate() {
            *pixel = match row {
                0..360 => colors[x / 80],
                360..400 => colors[7 - x / 80],
                _ => Color32::from_gray((x * 255 / (WIDTH - 1)) as u8),
            };
        }
    }
    image
}

fn capture(d: &Desktop, path: &Path) -> Result<Arc<ColorImage>> {
    let _ = d
        .painter
        .render_state()
        .unwrap()
        .device
        .poll(wgpu::Maintain::Wait);
    let mut events = vec![];
    d.painter.handle_screenshots(&mut events);
    let Some(egui::Event::Screenshot { image, .. }) = events.pop() else {
        return Err("GPU capture unavailable".into());
    };
    let [width, height] = image.size;
    let mut encoder = png::Encoder::new(std::fs::File::create(path)?, width as u32, height as u32);
    encoder.set_color(png::ColorType::Rgba);
    let pixels: Vec<_> = image.pixels.iter().flat_map(|p| p.to_array()).collect();
    encoder.write_header()?.write_image_data(&pixels)?;
    Ok(image)
}

pub fn check(d: &mut Desktop, el: &ActiveEventLoop, dir: &Path) -> Result<()> {
    std::fs::create_dir_all(dir)?;
    d.draw(el, vec![]);
    d.draw(el, vec![egui::UserData::default()]);
    capture(d, &dir.join("idle.png"))?;
    d.panel.live = true;
    d.panel.supports_pad = true;
    d.panel.supports_audio = true;
    d.panel.fps = Some(29.6);
    d.upload([0, 0], bars());
    d.draw(el, vec![egui::UserData::default()]);
    let preview = capture(d, &dir.join("preview.png"))?;
    d.panel.controls.open = true;
    d.panel.controls.keyboard = true;
    d.panel.controls.keys = 1 << 4;
    for _ in 0..3 {
        d.draw(el, vec![]);
    }
    d.draw(el, vec![egui::UserData::default()]);
    capture(d, &dir.join("controls.png"))?;
    d.panel.controls = Default::default();
    let attrs = Window::default_attributes()
        .with_title("Diamond Stream display test")
        .with_inner_size(LogicalSize::new(800, 450));
    d.attach_output(el, attrs, false)?;
    d.upload([300, 120], ColorImage::new([32, 16], Color32::RED)); // exercise texture reuse
    d.draw_output(vec![egui::UserData::default()]);
    let output = capture(d, &dir.join("output.png"))?;
    d.end_output();
    d.draw(el, vec![]);
    let [w, h] = output.size;
    let cyan = |c: Color32| c.r() < 5 && c.g() > 250 && c.b() > 250;
    if output[(1, h / 2)] != Color32::BLACK
        || !cyan(output[(w * 36 / 100, h / 2)])
        || !preview.pixels.iter().copied().any(cyan)
    {
        return Err("Missing color bars or wrong external display aspect ratio".into());
    }
    println!("Preview and video output passed");
    Ok(())
}
