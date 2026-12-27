// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Shared, allocation-free XRGB8888 splash for LK and Linux.
use super::font::glyph;
// LK holds the Microsoft master while Linux prepares the first spinner frame.
// Keep this separate from the live Diamond renderer used by PID1/dashboard.
#[cfg(not(all(target_os = "none", feature = "display-test")))]
#[path = "../../../common/splash/j36_microsoft.rs"]
mod microsoft;

// Artwork coordinates only. The visible display is sized by Viewport; neither
// these constants nor the animated dirty rectangle limit the background clear.
pub const WIDTH: usize = 640;
pub const HEIGHT: usize = 480;
type Point = (i32, i32);
const SUBPIXEL: i32 = 16;
// Keep the gem clear separate from the ring so that the caption between
// them survives incremental animation. All right and bottom edges are exclusive.
pub const ANIMATION_TOP: usize = 80;
const GEM_BOTTOM: usize = 360;
pub const ANIMATION_LEFT: usize = 180;
pub const ANIMATION_RIGHT: usize = 460;
const RING_Y: usize = 411;
const RING_EXTENT: usize = 26;
pub const ANIMATION_BOTTOM: usize = RING_Y + RING_EXTENT;
pub const ANIMATION_RECTS: [(usize,usize,usize,usize); 2] = [
    (ANIMATION_TOP, GEM_BOTTOM, ANIMATION_LEFT, ANIMATION_RIGHT),
    (RING_Y - RING_EXTENT, ANIMATION_BOTTOM, WIDTH/2 - RING_EXTENT, WIDTH/2 + RING_EXTENT),
];

/// Present the shared artwork on a complete display without stretching it.
/// The row-matched background extends beyond the fitted artwork in both axes,
/// so wider/taller displays have no contrasting 4:3 box or transparent margins.
/// Allocation-free so every userspace splash producer can use the same mapping.
#[derive(Clone, Copy, Debug)]
pub struct Viewport {
    width: usize,
    height: usize,
    left: usize,
    top: usize,
    artwork_width: usize,
    artwork_height: usize,
}

impl Viewport {
    pub fn new(width: usize, height: usize) -> Option<Self> {
        if width == 0 || height == 0 { return None; }
        width.checked_mul(height)?.checked_mul(4)?;
        let scaled_width = height.checked_mul(WIDTH)?;
        let scaled_height = width.checked_mul(HEIGHT)?;
        let (artwork_width, artwork_height) = if scaled_height <= scaled_width {
            (width, (scaled_height / WIDTH).max(1))
        } else {
            ((scaled_width / HEIGHT).max(1), height)
        };
        Some(Self { width, height, left: (width-artwork_width)/2,
            top: (height-artwork_height)/2, artwork_width, artwork_height })
    }

    /// Keep all animation inside a centered scanout crop on retained displays.
    pub fn limit_artwork_height(mut self, height: usize) -> Self {
        if height > 0 && height < self.artwork_height {
            self.artwork_height = height;
            self.artwork_width = (height * WIDTH / HEIGHT).max(1);
            self.top = (self.height - height) / 2;
            self.left = (self.width - self.artwork_width) / 2;
        }
        self
    }

    /// Exclusive bottom/right bounds, in destination pixels.
    pub fn artwork_bounds(&self) -> (usize, usize, usize, usize) {
        (self.top, self.top+self.artwork_height, self.left, self.left+self.artwork_width)
    }

    /// Only valid after a complete frame has been successfully presented.
    /// Nearest-neighbor sampling requires ceiling at both edges of a dirty span.
    pub fn animation_bounds(&self) -> (usize, usize, usize, usize) {
        (self.top+(ANIMATION_TOP*self.artwork_height).div_ceil(HEIGHT),
         self.top+(ANIMATION_BOTTOM*self.artwork_height).div_ceil(HEIGHT),
         self.left+(ANIMATION_LEFT*self.artwork_width).div_ceil(WIDTH),
         self.left+(ANIMATION_RIGHT*self.artwork_width).div_ceil(WIDTH))
    }

    #[inline]
    pub fn pixel(&self, source: &[u32], x: usize, y: usize) -> u32 {
        debug_assert!(source.len() >= WIDTH*HEIGHT && x < self.width && y < self.height);
        let relative_y = y.saturating_sub(self.top).min(self.artwork_height-1);
        let source_y = relative_y*HEIGHT/self.artwork_height;
        if y < self.top || y >= self.top+self.artwork_height ||
            x < self.left || x >= self.left+self.artwork_width {
            return background(source_y);
        }
        source[source_y*WIDTH+(x-self.left)*WIDTH/self.artwork_width] | 0xff000000
    }

    /// Replace every visible XRGB8888 pixel, leaving row padding and surrounding
    /// storage untouched. Validate the complete destination before any write.
    pub fn write_xrgb8888(&self, source: &[u32], target: &mut [u8], stride: usize) -> bool {
        let row_bytes = self.width*4;
        let Some(length) = (self.height-1).checked_mul(stride).and_then(|n| n.checked_add(row_bytes)) else { return false; };
        if source.len() < WIDTH*HEIGHT || stride < row_bytes || target.len() < length { return false; }
        for (y, row) in target.chunks_mut(stride).take(self.height).enumerate() {
            for (x, pixel) in row[..row_bytes].chunks_exact_mut(4).enumerate() {
                pixel.copy_from_slice(&self.pixel(source, x, y).to_le_bytes());
            }
        }
        true
    }
}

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
    pub const BOOT: Self = Self { zoom: 85, ..Self::DEFAULT };
}

/// Painter-ordered vector facets in the original design coordinate system.
/// Native renderers use these coordinates directly at their output resolution;
/// they do not enlarge a previously rasterized 640x480 image.
#[derive(Clone, Copy, Debug)]
pub struct Facet {
    pub points: [(i32, i32); 3],
    pub light: u32,
    pub opacity: u32,
}

pub const VECTOR_SUBPIXEL: i32 = SUBPIXEL;

pub fn facets(stage: usize, phase: usize, style: Style) -> [Facet; 8] {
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
    order.map(|i| {
        let [a,b,c] = FACES[i].map(|v| points[v]);
        let light = (220 - depth(i)/3 - (a.0+b.0+c.0-960*SUBPIXEL)/(10*SUBPIXEL)).clamp(112,250) as u32;
        // Every facet remains shaded during assembly, including rear faces.
        let opacity = if i < stage.min(8) { 184 } else { 156 };
        Facet {points:[(a.0,a.1),(b.0,b.1),(c.0,c.1)],light,opacity}
    })
}

fn diamond(pixels: &mut [u32], stage: usize, phase: usize, style: Style) {
    for facet in facets(stage, phase, style) {
        let [a,b,c]=facet.points;
        triangle(pixels,a,b,c,facet.light,facet.opacity,style.tint);
    }
}

#[cfg(test)]
#[test]
fn all_boot_facets_fit_the_dirty_region_through_a_full_rotation(){
    for phase in 0..1024 {
        for facet in facets(8,phase,Style::BOOT){
            for (x,y) in facet.points {
                assert!(x>=ANIMATION_LEFT as i32*SUBPIXEL&&x<ANIMATION_RIGHT as i32*SUBPIXEL);
                assert!(y>=ANIMATION_TOP as i32*SUBPIXEL&&y<GEM_BOTTOM as i32*SUBPIXEL);
            }
        }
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
/// Ordinary loading stages leave every pixel of the Microsoft artwork intact.
pub fn render_boot_brand(pixels: &mut [u32], stage: usize, failed: bool, title: &str, caption: &str, phase: usize, style: Style) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    if failed || !draw_firmware_brand(pixels) {
        render_styled(pixels, stage, failed, title, caption, phase, style);
    }
}

fn draw_firmware_brand(pixels: &mut [u32]) -> bool {
    #[cfg(not(all(target_os = "none", feature = "display-test")))]
    { microsoft::draw(pixels) }
    #[cfg(all(target_os = "none", feature = "display-test"))]
    { let _ = pixels; false }
}

/// Explicit boot-key instructions retain their established caption and marks.
/// They are requested separately from the quiet, ordinary loading screen.
pub fn render_boot_prompt(pixels: &mut [u32], caption: &str) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    if !draw_firmware_brand(pixels) {
        render_styled(pixels, 1, false, "", caption, 0, Style::DEFAULT);
        return;
    }
    for y in 365..408 { pixels[y*WIDTH..(y+1)*WIDTH].fill(0xff000000); }
    centered_text(pixels, caption, 365, 2, 0xfff1f2f4);
    draw_firmware_marks(pixels, 1);
}

pub fn render_styled(pixels: &mut [u32], stage: usize, failed: bool, _title: &str, caption: &str, phase: usize, style: Style) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    for (y, row) in pixels[..WIDTH * HEIGHT].chunks_exact_mut(WIDTH).enumerate() {
        row.fill(background(y));
    }
    diamond(pixels, stage, phase, style);
    centered_text(pixels, caption, 365, 2, if failed { 0xffef9191 } else { 0xfff1f2f4 });
    if !failed {
        #[cfg(target_os = "none")]
        draw_firmware_marks(pixels, stage);
        #[cfg(not(target_os = "none"))]
        draw_spinner(pixels, phase);
    }
}

pub fn update_boot_caption(pixels: &mut [u32], stage: usize) {
    // Normal LK preserves the complete brand between loading stages. Keep
    // the old live caption only in the explicit diagnostic display build.
    if !cfg!(all(target_os = "none", feature = "display-test")) { return; }
    if pixels.len() < WIDTH * HEIGHT { return; }
    for y in 365..408 {
        pixels[y*WIDTH..(y+1)*WIDTH].fill(background(y));
    }
    centered_text(pixels, message(stage, false), 365, 2, 0xfff1f2f4);
    draw_firmware_marks(pixels, stage);
}

fn draw_firmware_marks(pixels: &mut [u32], stage: usize) {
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

/// The live spinner uses the gem's clock, with three clockwise orbits per
/// revolution. Evaluate the same shaded arc on the framebuffer and GPU.
#[cfg(not(target_os = "none"))]
pub struct Spinner {
    pub center: (f32, f32),
    pub scale: f32,
    head: (f32, f32),
}

#[cfg(not(target_os = "none"))]
impl Spinner {
    pub const RADIUS: f32 = 15.5;

    pub fn new(viewport: Viewport, phase: usize) -> Self {
        let (top, bottom, left, right) = viewport.artwork_bounds();
        let scale = (bottom - top) as f32 / HEIGHT as f32;
        let (sin, cos) = ((phase & 1023) as f32 * (3. * core::f32::consts::TAU / 1024.)).sin_cos();
        Self {
            center: ((left + right) as f32 * 0.5, top as f32 + RING_Y as f32 * scale),
            scale,
            head: (sin, -cos),
        }
    }

    /// Coordinates relative to the ring center in artwork pixels. The dot
    /// and cross products give a continuous sweep without per-pixel trig.
    pub fn color(&self, x: f32, y: f32) -> u32 {
        let base = background((RING_Y as f32 + y) as usize);
        let radius = (x*x + y*y).sqrt();
        let d = (radius - Self::RADIUS).abs();
        if d >= 10. { return base; }
        let along = x*self.head.0 + y*self.head.1;
        let side = y*self.head.0 - x*self.head.1;
        let u = along / (along.abs() + side.abs());
        let turn = if side > 0. { (1. - u)*0.25 } else { (3. + u)*0.25 };
        let trail = ((turn - 0.14) / 0.86).max(0.);
        let tip = ((along - Self::RADIUS).powi(2) + side*side).sqrt();
        let edge = |distance: f32| (0.5 - distance*self.scale).clamp(0., 1.);
        let bloom = |distance: f32| (1. - distance*0.1).max(0.).powi(3);
        let glow = (bloom(d)*(0.09 + 0.91*trail)).max(bloom(tip));
        let stroke = edge(d - (0.85 + trail)).max(edge(tip - 1.85));
        let light = (trail * stroke).max(edge(tip - 1.85));
        let shine = light.powi(6) * (1. - d*0.36).max(0.);
        let channel = |shift: u32, halo: f32, track: f32, arc: f32, highlight: f32| -> u32 {
            let bg = ((base >> shift) & 255u32) as f32;
            ((bg + halo*glow + track*stroke + arc*light + highlight*shine).min(255.) as u32) << shift
        };
        0xff000000 | channel(16, 0., 0., 9., 134.)
            | channel(8, 69., 17., 72., 70.) | channel(0, 165., 42., 260., 0.)
    }

    pub fn rasterize(&self, mut put: impl FnMut(usize, usize, u32)) {
        let (cx, cy) = self.center;
        let extent = RING_EXTENT as f32 * self.scale;
        let inverse = 1. / self.scale;
        for y in (cy-extent) as usize..(cy+extent).ceil() as usize {
            for x in (cx-extent) as usize..(cx+extent).ceil() as usize {
                put(x, y, self.color((x as f32 + 0.5 - cx)*inverse, (y as f32 + 0.5 - cy)*inverse));
            }
        }
    }
}

#[cfg(not(target_os = "none"))]
fn draw_spinner(pixels: &mut [u32], phase: usize) {
    Spinner::new(Viewport::new(WIDTH, HEIGHT).unwrap(), phase)
        .rasterize(|x,y,color| pixels[y*WIDTH+x] = color);
}

/// Redraw only the animated portion of an already rendered frame.
pub fn animate(pixels: &mut [u32], stage: usize, phase: usize) {
    animate_styled(pixels, stage, phase, Style::DEFAULT);
}

pub fn animate_styled(pixels: &mut [u32], stage: usize, phase: usize, style: Style) {
    if pixels.len() < WIDTH * HEIGHT { return; }
    for y in ANIMATION_TOP..GEM_BOTTOM {
        pixels[y * WIDTH + ANIMATION_LEFT..y * WIDTH + ANIMATION_RIGHT].fill(background(y));
    }
    diamond(pixels, stage, phase, style);
    #[cfg(not(target_os = "none"))]
    draw_spinner(pixels, phase);
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn viewport_fits_artwork_without_limiting_the_display_background() {
        for (width,height,expected) in [
            (640,480,(0,480,0,640)),
            (1024,600,(0,600,112,912)),
            (1280,720,(0,720,160,1120)),
            (600,1024,(287,737,0,600)),
            (1001,601,(0,601,100,901)),
        ] {
            let viewport=Viewport::new(width,height).unwrap();
            assert_eq!(viewport.artwork_bounds(),expected);
            let (top,bottom,left,right)=expected;
            // Integer rounding may differ by less than one source coordinate.
            assert!(((right-left)*HEIGHT).abs_diff((bottom-top)*WIDTH)<WIDTH);
            let source=std::vec![0xff123456;WIDTH*HEIGHT];
            assert_eq!(viewport.pixel(&source,left,top),0xff123456);
            assert_eq!(viewport.pixel(&source,right-1,bottom-1),0xff123456);
            if left>0 {
                assert_eq!(viewport.pixel(&source,0,top),background(0));
                assert_eq!(viewport.pixel(&source,width-1,top),background(0));
                assert_ne!(viewport.pixel(&source,0,height/2),0xff000000);
            }
            if top>0 {
                assert_eq!(viewport.pixel(&source,0,0),background(0));
                assert_eq!(viewport.pixel(&source,width-1,height-1),background(HEIGHT-1));
            }
        }
        for (width,height) in [(0,480),(640,0),(usize::MAX,1),(1,usize::MAX)] {
            assert!(Viewport::new(width,height).is_none());
        }
    }

    #[test]
    fn viewport_replaces_every_visible_pixel_and_preserves_padding_and_guards() {
        let mut source=std::vec![0;WIDTH*HEIGHT];
        render_frame(&mut source,8,false,"STARTING DIAMOND",128);
        for (width,height) in [(640,480),(1024,600),(1280,720),(600,1024),(1001,601),(320,240),(1,1)] {
            let viewport=Viewport::new(width,height).unwrap();
            let stride=width*4+28;
            let mut target=std::vec![0xa5;stride*height+16];
            assert!(viewport.write_xrgb8888(&source,&mut target[8..8+stride*height],stride));
            assert!(target[..8].iter().chain(target[8+stride*height..].iter()).all(|v|*v==0xa5));
            for (y,row) in target[8..8+stride*height].chunks_exact(stride).enumerate() {
                assert!(row[width*4..].iter().all(|v|*v==0xa5));
                for (x,pixel) in row[..width*4].chunks_exact(4).enumerate() {
                    assert_eq!(pixel[3],255,"opaque at {width}x{height}: {x},{y}");
                    assert_ne!(pixel,&[0xa5;4],"inherited visible pixel at {x},{y}");
                    if width==WIDTH && height==HEIGHT {
                        assert_eq!(pixel,source[y*WIDTH+x].to_le_bytes(),"native appearance unchanged");
                    }
                }
            }
        }
    }

    #[test]
    fn viewport_validates_storage_before_writing() {
        let viewport=Viewport::new(1024,600).unwrap();
        let source=std::vec![0;WIDTH*HEIGHT];
        for (source,stride,length) in [
            (&source[..],4096,4096*600-1),
            (&source[..],4095,4096*600),
            (&source[..WIDTH*HEIGHT-1],4096,4096*600),
            (&source[..],usize::MAX,4096*600),
        ] {
            let mut target=std::vec![0xa5;length];
            assert!(!viewport.write_xrgb8888(source,&mut target,stride));
            assert!(target.iter().all(|v|*v==0xa5),"invalid input partially cleared a frame");
        }
    }

    #[test]
    fn viewport_incremental_frames_equal_complete_full_screen_frames() {
        for (width,height) in [(640,480),(1024,600),(1280,720),(600,1024),(1001,601),(1,1)] {
            let viewport=Viewport::new(width,height).unwrap();
            let mut source=std::vec![0;WIDTH*HEIGHT];
            render_frame(&mut source,8,false,"STARTING DIAMOND",0);
            let mut partial=std::vec![0xa5;width*height*4];
            assert!(viewport.write_xrgb8888(&source,&mut partial,width*4));
            let mut full=partial.clone();
            let (top,bottom,left,right)=viewport.animation_bounds();
            for phase in [17,128,311,519,901] {
                animate(&mut source,8,phase);
                for y in top..bottom { for x in left..right {
                    let at=(y*width+x)*4;
                    partial[at..at+4].copy_from_slice(&viewport.pixel(&source,x,y).to_le_bytes());
                } }
                assert!(viewport.write_xrgb8888(&source,&mut full,width*4));
                assert_eq!(partial,full,"dirty bounds missed a visible pixel at {width}x{height}, phase {phase}");
            }
        }
    }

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
    fn ordinary_loading_stages_leave_the_complete_master_unchanged() {
        let mut partial = std::vec![0; WIDTH * HEIGHT];
        let mut full = partial.clone();
        render_boot_brand(&mut partial, 1, false, "", message(1, false), 0, Style::DEFAULT);
        let first = partial.clone();
        for stage in 0..=8 {
            update_boot_caption(&mut partial, stage);
            render_boot_brand(&mut full, stage, false, "", message(stage, false), 0, Style::DEFAULT);
            assert_eq!(partial, first);
            assert_eq!(full, first);
        }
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
