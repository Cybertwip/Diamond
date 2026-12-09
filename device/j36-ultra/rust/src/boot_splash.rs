// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Shared, allocation-free XRGB8888 splash for LK and Linux.
use super::font::glyph;
// LK holds the Microsoft master while Linux prepares the first spinner frame.
// Keep this separate from the live Diamond renderer used by PID1/dashboard.
#[cfg(not(all(target_os = "none", feature = "display-test")))]
#[path = "../../../common/splash/j36_microsoft.rs"]
mod microsoft;

pub const WIDTH: usize = 640;
pub const HEIGHT: usize = 480;
type Point = (i32, i32);
const SUBPIXEL: i32 = 16;
// Conservative bounds of every projected vertex, including the perspective tilt.
pub const ANIMATION_TOP: usize = 80;
pub const ANIMATION_BOTTOM: usize = 360;
pub const ANIMATION_LEFT: usize = 180;
pub const ANIMATION_RIGHT: usize = 460;

// Octahedron in object space. Fixed-point rotation also runs in the freestanding LK.
const VERTICES: [(i32, i32, i32); 6] = [(0,-132,0),(0,132,0),(-108,0,0),(0,0,-108),(108,0,0),(0,0,108)];
const FACES: [[usize; 3]; 8] = [[0,2,3],[0,3,4],[0,4,5],[0,5,2],[1,3,2],[1,4,3],[1,5,4],[1,2,5]];
const SIN: [i32; 64] = [0, 100, 200, 297, 392, 483, 569, 650, 724, 792, 851, 903, 946, 980, 1004, 1019, 1024, 1019, 1004, 980, 946, 903, 851, 792, 724, 650, 569, 483, 392, 297, 200, 100, 0, -100, -200, -297, -392, -483, -569, -650, -724, -792, -851, -903, -946, -980, -1004, -1019, -1024, -1019, -1004, -980, -946, -903, -851, -792, -724, -650, -569, -483, -392, -297, -200, -100];

// 1024 angular steps, one revolution in pi seconds; independent of render FPS.
pub fn spin_phase(elapsed_us: u128) -> usize {
    ((elapsed_us % 3_141_593) * 1024 / 3_141_593) as usize
}

/// Bounded scale keeps every vertex inside the splash dirty rectangle.
#[derive(Clone, Copy)]
pub struct Style {
    pub zoom: u32,
    pub tint: [u32; 3],
}
impl Style {
    pub const DEFAULT: Self = Self { zoom: 100, tint: [248, 255, 255] };
}

fn diamond(pixels: &mut [u32], stage: usize, phase: usize, style: Style) {
    // Sixteenth-step interpolation keeps the 60 Hz animation smooth without floating point.
    let sample = |p: usize| {
        let i = (p / 16) % 64;
        let fraction = (p % 16) as i32;
        (SIN[i] * (16 - fraction) + SIN[(i + 1) % 64] * fraction) / 16
    };
    let sin = sample(phase);
    let cos = sample(phase + 256);
    let zoom = style.zoom.clamp(45, 100) as i32;
    let points = VERTICES.map(|(x,y,z)| {
        let (x,y,z) = (x*zoom/100, y*zoom/100, z*zoom/100);
        let (x,z) = ((x*cos+z*sin)*SUBPIXEL/1024, (-x*sin+z*cos)*SUBPIXEL/1024);
        let y = y * SUBPIXEL;
        let (y,z) = ((y*989-z*265)/1024, (y*265+z*989)/1024);
        (320*SUBPIXEL+x*420*SUBPIXEL/(420*SUBPIXEL+z),
         218*SUBPIXEL+y*420*SUBPIXEL/(420*SUBPIXEL+z), z/SUBPIXEL)
    });
    let mut order = [0,1,2,3,4,5,6,7];
    let depth = |i: usize| FACES[i].iter().map(|&v| points[v].2).sum::<i32>();
    for i in 1..order.len() {
        let mut j=i;
        while j>0 && depth(order[j])>depth(order[j-1]) { order.swap(j,j-1); j-=1; }
    }
    for i in order {
        let [a,b,c] = FACES[i].map(|v| points[v]);
        let light = (220 - depth(i)/3 - (a.0+b.0+c.0-960*SUBPIXEL)/(10*SUBPIXEL)).clamp(112,250) as u32;
        // Every facet remains shaded during assembly, including rear faces.
        let opacity = if i < stage.min(8) { 184 } else { 156 };
        triangle(pixels,(a.0,a.1),(b.0,b.1),(c.0,c.1),light,opacity,style.tint);
    }
}

pub fn message(stage: usize, failed: bool) -> &'static str {
    if failed {
        return match stage {
            1 => "INVALID BOOT HEADER",
            2 => "INVALID IMAGE BOUNDS",
            3 => "INVALID BOOT COMPONENT",
            4 => "IMAGE VERIFICATION FAILED",
            5 => "INVALID KERNEL",
            6 => "INVALID BOOT PARAMETERS",
            7 => "EMMC READ FAILED",
            _ => "BOOT ERROR",
        };
    }
    match stage {
        1 => "INITIALIZING DISPLAY",
        2 => "READING BOOT IMAGE",
        3 => "LOADING KERNEL",
        4 => "LOADING INITIAL RAMDISK",
        5 => "VERIFYING SYSTEM IMAGE",
        6 => "STARTING KERNEL",
        7 => "INITIALIZING DEVICES",
        _ => "OPENING DASHBOARD",
    }
}

fn edge(a: Point, b: Point, p: Point) -> i32 {
    (b.0 - a.0) * (p.1 - a.1) - (b.1 - a.1) * (p.0 - a.0)
}

fn triangle(pixels: &mut [u32], a: Point, b: Point, c: Point, light: u32, opacity: u32, tint: [u32; 3]) {
    let winding = edge(a, b, c).signum();
    if winding == 0 { return; }
    let left = a.0.min(b.0).min(c.0).div_euclid(SUBPIXEL).max(0);
    let right = a.0.max(b.0).max(c.0).div_euclid(SUBPIXEL).min(WIDTH as i32 - 1);
    let top = a.1.min(b.1).min(c.1).div_euclid(SUBPIXEL).max(0);
    let bottom = a.1.max(b.1).max(c.1).div_euclid(SUBPIXEL).min(HEIGHT as i32 - 1);
    let edges = [(a,b),(b,c),(c,a)];
    let steps = edges.map(|(a,b)| (a.1-b.1)*winding*SUBPIXEL);
    let threshold = edges.map(|(a,b)| (a.0.abs_diff(b.0)+a.1.abs_diff(b.1)) as i32*SUBPIXEL);
    let row_steps = edges.map(|(a,b)| (b.0-a.0)*winding*SUBPIXEL);
    let mut values = edges.map(|(a,b)| edge(a,b,(left*SUBPIXEL,top*SUBPIXEL))*winding);
    // Each edge is linear in x. Solve its inequality once per row,
    // then blend contiguous interior and rim spans without per-pixel edge tests.
    let span = |values: [i32; 3], limits: [i32; 3]| {
        let mut lo = 0;
        let mut hi = right - left;
        for i in 0..3 {
            let delta = values[i] - limits[i];
            let step = steps[i];
            if step > 0 {
                lo = lo.max(-delta.div_euclid(step));
            } else if step < 0 {
                hi = hi.min(delta.div_euclid(-step));
            } else if delta < 0 {
                return None;
            }
        }
        if lo <= hi { Some((lo + left, hi + left + 1)) } else { None }
    };
    for y in top..=bottom {
        let row_values = values;
        for i in 0..3 { values[i] += row_steps[i]; }
        let Some((start, end)) = span(row_values, [0; 3]) else { continue; };
        let highlight = (48 - (y - 145).abs()/2).max(0) as u32;
        let shade = (light + highlight).min(255);
        let color = ((shade*tint[0]/255)<<16)|((shade*tint[1]/255)<<8)|((shade+8).min(255)*tint[2]/255);
        let row = &mut pixels[y as usize * WIDTH..(y as usize + 1) * WIDTH];
        let rim_alpha = (opacity+62).min(240);
        if let Some((inner_start, inner_end)) = span(row_values, threshold) {
            blend_span(&mut row[start as usize..inner_start as usize], 0xeaf3ff, rim_alpha);
            blend_span(&mut row[inner_start as usize..inner_end as usize], color, opacity);
            blend_span(&mut row[inner_end as usize..end as usize], 0xeaf3ff, rim_alpha);
        } else {
            blend_span(&mut row[start as usize..end as usize], 0xeaf3ff, rim_alpha);
        }
    }

}

fn blend_span(pixels: &mut [u32], color: u32, alpha: u32) {
    let inv = 256-alpha;
    let rb = (color & 0xff00ff)*alpha;
    let g = (color & 0xff00)*alpha;
    for pixel in pixels {
        let rb = (((*pixel & 0xff00ff)*inv + rb)>>8)&0xff00ff;
        let g = (((*pixel & 0xff00)*inv + g)>>8)&0xff00;
        *pixel = 0xff000000 | rb | g;
    }
}

pub fn centered_text(pixels: &mut [u32], text: &str, y: usize, scale: usize, color: u32) {
    let text = super::localization::translate(text);
    let scale = scale.min((WIDTH / (6 * text.chars().count().max(1))).max(1));
    let count = text.chars().count().min(WIDTH / (6 * scale));
    let start = (WIDTH - count * 6 * scale) / 2;
    for (i, ch) in text.chars().take(count).enumerate() {
        if let Some(rows) = super::font::unicode_glyph(ch) {
            for dy in 0..7*scale {
                for dx in 0..6*scale {
                    if rows[dy*16/(7*scale)] & (1 << (15-dx*16/(6*scale))) != 0 && y+dy < HEIGHT {
                        pixels[(y+dy)*WIDTH+start+i*6*scale+dx] = color;
                    }
                }
            }
            continue;
        }
        for (row, bits) in glyph(ch).iter().enumerate() {
            for col in 0..5 {
                if bits & (1 << (4 - col)) == 0 { continue; }
                for dy in 0..scale {
                    let at = (y + row * scale + dy) * WIDTH + start + (i * 6 + col) * scale;
                    pixels[at..at + scale].fill(color);
                }
            }
        }
    }
}

/// Pre-kernel charge display. Numeric telemetry is limited to battery percentage.
pub fn render_charge_park(pixels: &mut [u32], percent: i32, caption: &str) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    for (y, row) in pixels[..WIDTH * HEIGHT].chunks_exact_mut(WIDTH).enumerate() {
        row.fill(background(y));
    }
    let mut rect = |x: usize, y: usize, w: usize, h: usize, color: u32| {
        for row in y..y+h { pixels[row*WIDTH+x..row*WIDTH+x+w].fill(color); }
    };
    for (i, color) in [0xfff25022, 0xff7fba00, 0xff00a4ef, 0xffffb900].into_iter().enumerate() {
        rect(280 + i%2*42, 58+i/2*42, 38, 38, color);
    }
    rect(210, 190, 210, 92, 0xffe0e2e6);
    rect(216, 196, 198, 80, 0xff17171a);
    rect(420, 219, 10, 34, 0xffe0e2e6);
    if (0..=100).contains(&percent) {
        rect(222, 202, 186*percent as usize/100, 68, 0xffa6d6b2);
    }
    let mut text = [b'0'; 4];
    let label = if (0..=100).contains(&percent) {
        text[0] = b'0'+(percent/100) as u8;
        text[1] = b'0'+(percent/10%10) as u8;
        text[2] = b'0'+(percent%10) as u8;
        text[3] = b'%';
        core::str::from_utf8(&text[if percent >= 100 { 0 } else if percent >= 10 { 1 } else { 2 }..]).unwrap_or("?")
    } else { "?" };
    centered_text(pixels, label, 310, 5, 0xfff1f2f4);
    centered_text(pixels, caption, 390, 2, 0xffe0e2e6);
}

pub fn render_frame(pixels: &mut [u32], stage: usize, failed: bool, caption: &str, phase: usize) {
    render_titled(pixels, stage, failed, "", caption, phase);
}

pub fn render_titled(pixels: &mut [u32], stage: usize, failed: bool, title: &str, caption: &str, phase: usize) {
    render_styled(pixels, stage, failed, title, caption, phase, Style::DEFAULT);
}

/// Static firmware screen. Only the LK producer calls this entry point; normal
/// userspace deliberately uses render_styled(), which animates the Diamond.
pub fn render_boot_brand(pixels: &mut [u32], stage: usize, failed: bool, title: &str, caption: &str, phase: usize, style: Style) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    #[cfg(not(all(target_os = "none", feature = "display-test")))]
    let branded = !failed && microsoft::draw(pixels);
    #[cfg(all(target_os = "none", feature = "display-test"))]
    let branded = false;
    if !branded {
        render_styled(pixels, stage, failed, title, caption, phase, style);
        return;
    }
    for y in 365..408 { pixels[y*WIDTH..(y+1)*WIDTH].fill(0xff000000); }
    centered_text(pixels, caption, 365, 2, 0xfff1f2f4);
    draw_progress(pixels, stage);
}

pub fn render_styled(pixels: &mut [u32], stage: usize, failed: bool, _title: &str, caption: &str, phase: usize, style: Style) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    for (y, row) in pixels[..WIDTH * HEIGHT].chunks_exact_mut(WIDTH).enumerate() {
        row.fill(background(y));
    }
    diamond(pixels, stage, phase, style);
    centered_text(pixels, caption, 365, 2, if failed { 0xffef9191 } else { 0xfff1f2f4 });
    if !failed { draw_progress(pixels, stage); }
}

pub fn update_boot_caption(pixels: &mut [u32], stage: usize) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    for y in 365..408 {
        let color = if cfg!(all(target_os = "none", feature = "display-test")) { background(y) } else { 0xff000000 };
        pixels[y*WIDTH..(y+1)*WIDTH].fill(color);
    }
    centered_text(pixels, message(stage, false), 365, 2, 0xfff1f2f4);
    draw_progress(pixels, stage);
}

fn draw_progress(pixels: &mut [u32], stage: usize) {
        for i in 0..FACES.len() {
            let x = 269 + i * 14;
            let color = if i < stage { 0xffe2e5eb } else { 0xff41454e };
            for y in 404..408 { pixels[y * WIDTH + x..y * WIDTH + x + 8].fill(color); }
        }
}

fn background(y: usize) -> u32 {
    let shade = 14 + (240usize.saturating_sub(y.abs_diff(240)) / 30) as u32;
    0xff000000 | (shade << 16) | (shade << 8) | (shade + 3)
}

/// Redraw only the animated portion of an already rendered frame.
pub fn animate(pixels: &mut [u32], stage: usize, phase: usize) {
    animate_styled(pixels, stage, phase, Style::DEFAULT);
}

pub fn animate_styled(pixels: &mut [u32], stage: usize, phase: usize, style: Style) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    for y in ANIMATION_TOP..ANIMATION_BOTTOM {
        pixels[y * WIDTH + ANIMATION_LEFT..y * WIDTH + ANIMATION_RIGHT].fill(background(y));
    }
    diamond(pixels, stage, phase, style);
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn spin_tracks_elapsed_time() {
        assert_eq!(spin_phase(0), 0);
        assert_eq!(spin_phase(785_399), 256);
        assert_eq!(spin_phase(1_570_797), 512);
        assert_eq!(spin_phase(3_141_592), 1023);
        assert_eq!(spin_phase(3_141_593), 0);
    }
    #[test]
    fn live_spinner_partial_frames_equal_complete_frames() {
        let mut partial = std::vec![0; WIDTH * HEIGHT];
        let mut full = partial.clone();
        render_titled(&mut partial, 8, false, "STARTING UP", "INITIALIZING DEVICES", 0);
        let first = partial.clone();
        for phase in (0..1024).step_by(17) {
            animate(&mut partial, 8, phase);
            render_titled(&mut full, 8, false, "STARTING UP", "INITIALIZING DEVICES", phase);
            assert_eq!(partial, full, "phase {phase}");
        }
        assert_ne!(partial, first, "normal userspace must advance the spinner");
    }
    #[test]
    fn live_spinner_partial_frames_preserve_caption_across_style_inputs() {
        let mut partial = std::vec![0; WIDTH * HEIGHT];
        let mut full = partial.clone();
        render_titled(&mut partial, 7, false, "", "STARTING KERNEL", 0);
        for zoom in [45, 85, 100] {
            for tint in [[95,255,145], [255,90,105], [85,160,255], [255,225,80]] {
                for phase in (0..1024).step_by(127) {
                    let style = Style { zoom, tint };
                    animate_styled(&mut partial, 7, phase, style);
                    render_styled(&mut full, 7, false, "", "STARTING KERNEL", phase, style);
                    assert_eq!(partial, full, "zoom {zoom}, phase {phase}");
                }
            }
        }
    }
    #[test]
    fn progress_errors_and_charge_display_remain_available() {
        let mut pixels = std::vec![0; WIDTH * HEIGHT + 1];
        render_frame(&mut pixels, 1, false, message(1, false), 12);
        let first = pixels.clone();
        render_frame(&mut pixels, 8, false, message(8, false), 20);
        assert_ne!(first, pixels);
        let first = pixels.clone();
        render_frame(&mut pixels, 8, false, message(8, false), 48);
        assert_ne!(first, pixels, "normal userspace animates across phases");
        assert_eq!(pixels[WIDTH * HEIGHT], 0);
        render_frame(&mut pixels, 4, true, message(4, true), 48);
        assert_ne!(first, pixels, "failure has its established diagnostic frame");
        assert!(pixels.iter().any(|p| *p == 0xffef9191), "error caption remains visible");
        render_charge_park(&mut pixels, 50, "HOLD POWER TO START");
        assert_eq!(pixels[205 * WIDTH + 222], 0xffa6d6b2);
        assert_eq!(pixels[WIDTH * HEIGHT], 0);
        render_frame(&mut [], 8, false, "", 96);
    }
    #[test]
    fn caption_update_keeps_the_master_pixels_and_progress() {
        let mut partial = std::vec![0; WIDTH * HEIGHT];
        let mut full = partial.clone();
        render_boot_brand(&mut partial, 1, false, "", message(1, false), 0, Style::DEFAULT);
        update_boot_caption(&mut partial, 6);
        render_boot_brand(&mut full, 6, false, "", message(6, false), 0, Style::DEFAULT);
        assert_eq!(partial, full);
        update_boot_caption(&mut [], 6);
    }
    #[test]
    fn firmware_brand_is_static_until_explicit_spinner_render() {
        let mut pixels = std::vec![0; WIDTH * HEIGHT];
        render_boot_brand(&mut pixels, 6, false, "", "STARTING KERNEL", 0, Style::DEFAULT);
        let brand = pixels.clone();
        for phase in (0..1024).step_by(63) {
            render_boot_brand(&mut pixels, 6, false, "", "STARTING KERNEL", phase, Style::DEFAULT);
            assert_eq!(pixels, brand);
        }
        render_frame(&mut pixels, 6, false, "STARTING KERNEL", 0);
        assert_ne!(pixels, brand, "the ready userspace frame replaces the brand");
        let first = pixels.clone();
        animate(&mut pixels, 6, 256);
        assert_ne!(pixels, first, "the replacement is a live spinner");
    }
}
