use super::*;
use crate::memory::{Sample, MV_PER_COUNT};

pub fn plot(ui: &mut Ui, sample: Option<&Sample>, preview: BankLayout, extra: f32) {
    let (r, _) = ui.allocate_exact_size(vec2(ui.available_width(), 209. + extra), Sense::hover());
    let p = ui.painter();
    let cells = sample.map_or(preview, |s| s.layout).cells();
    let pitch = r.width() / cells as f32;
    let y = r.top();
    for i in 0..cells {
        let x = r.left() + pitch * (i as f32 + 0.5);
        let color = if i < 8 { MINT } else { BLUE };
        let section =
            Rect::from_min_size(pos2(x - pitch / 2. + 2., y), vec2(pitch - 4., 165. + extra));
        p.rect_filled(section, 7, BACK);
        let pin = format!("A{i}");
        let raw = sample.map(|s| s.adc(i));
        let voltage = raw.map_or("–".to_string(), |v| {
            format!("{:.3}", v * MV_PER_COUNT / 1000.)
        });
        let digit = sample.map_or("–".to_string(), |s| format!("{:X}", s.level(i)));
        let bar = Rect::from_min_size(pos2(x - 9., y + 47.), vec2(18., 64. + extra));
        p.rect_filled(bar, 4, LINE);
        if let Some(raw) = raw {
            let mut fill = bar;
            fill.set_top(bar.bottom() - bar.height() * raw / 1024.);
            p.rect_filled(fill, 3, color);
        }
        for (offset, text, size, ink) in [
            (14., format!("C{}", i + 1), 14., INK),
            (32., pin.clone(), 12., GRAY),
            (127. + extra, voltage, 12., INK),
            (149. + extra, digit, 16., color),
        ] {
            p.text(
                pos2(x, y + offset),
                Align2::CENTER_CENTER,
                text,
                FontId::monospace(size),
                ink,
            );
        }
        let mut tooltip = format!("{pin} / D{} · R{} · C{}", i + 54, i + 1, i + 1);
        if let Some(s) = sample {
            let bits = s.layout.bits_per_cell();
            tooltip.push_str(&format!(
                "\nBits {}–{}\nADC {} / 1023",
                i * bits,
                (i + 1) * bits - 1,
                s.adc(i)
            ));
            if let Some(id) = s.scan_id {
                let first = 2 * (i / 2);
                let range = if first + 1 < cells {
                    format!("A{first}–A{}", first + 1)
                } else {
                    format!("A{first}")
                };
                tooltip.push_str(&format!(
                    "\n#{id} · {range} · 8 × 8 ADC\n≈ {:.2} mV",
                    s.adc(i) * MV_PER_COUNT
                ));
            }
        }
        ui.interact(section, ui.id().with(i), Sense::hover())
            .on_hover_text(tooltip);
    }
    if let Some(s) = sample {
        let bytes = s.packed();
        let width = r.width() / bytes.len() as f32;
        for (i, byte) in bytes.iter().enumerate() {
            let x = r.left() + i as f32 * width;
            let row = Rect::from_min_size(pos2(x + 2., y + 171. + extra), vec2(width - 4., 38.));
            p.rect_filled(row, 6, BACK);
            p.text(
                row.center() - vec2(16., 0.),
                Align2::CENTER_CENTER,
                if i == s.layout.physical_bytes() {
                    format!("{}b", s.layout.total_bits() % 8)
                } else {
                    format!("B{i}")
                },
                FontId::monospace(12.),
                GRAY,
            );
            p.text(
                row.center() + vec2(10., 0.),
                Align2::CENTER_CENTER,
                format!("{byte:02X}"),
                FontId::monospace(18.),
                INK,
            );
        }
    }
}
