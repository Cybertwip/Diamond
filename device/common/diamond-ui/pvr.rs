// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The J13 has two alternating scanout pages. After two matching full
//! frames, only the moving mesh and the layers touching it need to cross
//! the renderer socket. Any other change starts with two full frames again.

use std::sync::atomic::{AtomicU32, Ordering::Relaxed};
use std::time::Instant;

// Sample at the worker, independently of when the UI polls completions.
// ACK time includes the socket write, GL, any previous frame, and scanout.
static MAX_WRITE_US: AtomicU32 = AtomicU32::new(0);
static MAX_ACK_US: AtomicU32 = AtomicU32::new(0);
static APP_BYTES: AtomicU32 = AtomicU32::new(0);

pub(super) fn transfer_report() -> String {
    format!(",\"max_gpu_write_ms\":{:.2},\"max_gpu_ack_ms\":{:.2},\"app_upload_bytes\":{}",
        MAX_WRITE_US.swap(0, Relaxed) as f64 / 1000.,
        MAX_ACK_US.swap(0, Relaxed) as f64 / 1000., APP_BYTES.swap(0, Relaxed))
}

// Cache the stationary models and both endpoints of the emblem's pulse.
// The latter are a little smaller than the largest tile so the projected
// outline stays inside the cell, even with bilinear sampling at its edges.
const CELL: usize = 256;
const ATLAS: usize = 4 * CELL;
const FOCUS_SIZE: f32 = (1024 / 3 - 24) as f32;
const IDLE_SIZE: f32 = FOCUS_SIZE * 0.68;
const PULSE_SIZE: f32 = 300.;
const DIM: usize = 14;
const LIT: usize = 15;
const _: () = assert!(super::home_scene::COUNT <= DIM && LIT < (ATLAS / CELL) * (ATLAS / CELL));

fn cell(i: usize) -> (usize, usize) {
    (i % 4 * CELL, i / 4 * CELL)
}

pub fn resting_poses() -> std::io::Result<Vec<u8>> {
    let mut rgba = vec![0; ATLAS * ATLAS * 4];
    let mut screen = super::touch_dashboard::new_screen(std::fs::File::open("/dev/null")?, CELL, CELL);
    use super::home_scene::HomeMesh::Xbox;
    let poses = super::shared_dashboard::HOME_MESHES.into_iter().map(|mesh| (mesh, mesh as usize, IDLE_SIZE, 0.));
    for (mesh, index, size, angle) in poses.chain([
        (Xbox, DIM, PULSE_SIZE, std::f32::consts::PI / 1.4),
        (Xbox, LIT, PULSE_SIZE, 0.),
    ]) {
        let (x, y) = cell(index);
        // Screen stores packed RGB with the high byte clear. Mark empty
        // pixels with that byte set, including around black silhouettes.
        screen.pixels.fill(255);
        super::home_scene::Model::for_home(mesh).draw(&mut screen, 128., 128., size, angle);
        for (i, pixel) in screen.pixels.chunks_exact(4).enumerate() {
            if pixel[3] == 255 { continue; }
            let at = ((y + i / CELL) * ATLAS + x + i % CELL) * 4;
            rgba[at..at+4].copy_from_slice(&[pixel[2],pixel[1],pixel[0],255]);
        }
    }
    Ok(rgba)
}

pub fn draw_cached(screen: &mut super::Screen, mesh: super::home_scene::HomeMesh,
                   cx: f32, cy: f32, size: f32, angle: f32) -> bool {
    if (screen.width, screen.height) != (1024, 600) ||
        cx.fract() != 0. || cy.fract() != 0. { return false; }
    let Some(gpu) = &mut screen.gpu else { return false; };
    let mut draw = |index, scale, opacity| {
        let (x, y) = cell(index);
        let side = CELL as f32 * scale;
        for (u,v) in [(0.,0.),(1.,0.),(1.,1.),(0.,0.),(1.,1.),(0.,1.)] {
            let point = (cx + (u-0.5)*side, cy + (v-0.5)*side);
            let uv = (6. + x as f32 / ATLAS as f32 + u*0.25, y as f32 / ATLAS as f32 + v*0.25);
            gpu.vertex(point, 0xffffff, uv, opacity, screen.width, screen.height);
        }
    };
    if angle == 0. && size == IDLE_SIZE {
        draw(mesh as usize, 1., 1.);
    } else if matches!(mesh, super::home_scene::HomeMesh::Xbox) {
        // The emblem stays face-on. Its only animation is a linear blend
        // of lighting states with the same coverage and depth.
        let pulse = (0.5 + 0.5 * (angle * 1.4).cos()).powi(8);
        draw(DIM, size / PULSE_SIZE, 1.);
        draw(LIT, size / PULSE_SIZE, pulse);
    } else if angle.abs() < 0.015 && (size - IDLE_SIZE).abs() < 4. {
        // A departing model can ease for dozens of frames after leaving
        // focus. Reuse its pose when it is close to rest, retaining the
        // animated size and position.
        draw(mesh as usize, size / IDLE_SIZE, 1.);
    } else { return false; }
    true
}

#[test]
fn resting_poses_fit_their_cells() {
    let data = resting_poses().unwrap();
    for mesh in super::shared_dashboard::HOME_MESHES {
        let (x,y) = cell(mesh as usize);
        let mut count = 0;
        for j in 0..CELL {
            for i in 0..CELL {
                if data[((y+j)*ATLAS+x+i)*4+3] == 0 {continue;}
                assert!(i>0 && j>0 && i+1<CELL && j+1<CELL,"{mesh:?} clipped at {i},{j}");
                count += 1;
            }
        }
        assert!(count>200,"{mesh:?} has {count} pixels");
    }
}

#[test]
fn pulse_endpoints_fit_and_interpolate_the_original_lighting() {
    let data = resting_poses().unwrap();
    let mut screen = super::touch_dashboard::new_screen(std::fs::File::open("/dev/null").unwrap(), CELL, CELL);
    screen.pixels.fill(255);
    // Choose the angle at half intensity and compare to a direct depth render.
    let angle = (2. * 0.5_f32.powf(1. / 8.) - 1.).acos() / 1.4;
    super::home_scene::Model::for_home(super::home_scene::HomeMesh::Xbox)
        .draw(&mut screen, 128., 128., PULSE_SIZE, angle);
    let mut lit_count = 0;
    for (i, reference) in screen.pixels.chunks_exact(4).enumerate() {
        let (x, y) = (i % CELL, i / CELL);
        let pixel = |index| {
            let (u, v) = cell(index);
            let start = ((v + y) * ATLAS + u + x) * 4;
            &data[start..start + 4]
        };
        let (dim, lit) = (pixel(DIM), pixel(LIT));
        assert_eq!(dim[3], lit[3]);
        assert_eq!(dim[3] == 0, reference[3] == 255);
        if dim[3] == 0 { continue; }
        assert!(x > 0 && y > 0 && x + 1 < CELL && y + 1 < CELL, "clipped at {x},{y}");
        if dim != lit { lit_count += 1; }
        for channel in 0..3 {
            let mixed = ((u16::from(dim[channel]) + u16::from(lit[channel])) / 2) as u8;
            assert!(mixed.abs_diff(reference[2-channel]) <= 2, "lighting at {x},{y}");
        }
    }
    assert!(lit_count > 10_000, "only {lit_count} pulsing pixels");
}

const VERTEX: usize = 40;
const TRIANGLE: usize = 3 * VERTEX;
// The worker clips to the central 384 x 384 of 1024 x 600, symmetric
// under 180 degree rotation. Leave a pixel of margin on each side.
const X: f32 = 192. / 512.;
const Y: f32 = 192. / 300.;
const MARGIN: f32 = 1. / 300.;
const MAX_BYTES: usize = 2 * 1024 * 1024;

fn position(v: &[u8]) -> (f32, f32, f32) {
    let f = |i| f32::from_le_bytes(v[i..i + 4].try_into().unwrap());
    (f(0), f(4), f(12))
}

// A candidate can contain a rotating model, artwork, the cached pulse or
// a translucent spinner. Only use it if the entire batch stays inside the
// crop and both surrounding layers have already been painted on both pages.
fn animated_vertex(v: &[u8]) -> bool {
    let field = |i: usize| f32::from_le_bytes(v[i..i + 4].try_into().unwrap());
    let w = field(12);
    if w == 2. { return true; }
    let u = field(28);
    w == 1. && (u >= 6. || (2.0..4.0).contains(&u) || (u == -1. && field(36) < 1.))
}

fn centered(mesh: &[u8]) -> bool {
    if mesh.is_empty() { return false; }
    mesh.chunks_exact(VERTEX).all(|v| {
        let (x, y, w) = position(v);
        (w == 1. || w == 2.) && x.abs() < w * (X - MARGIN) && y.abs() < w * (Y - MARGIN)
    })
}

// Keep foreground and background in draw order. Skip only triangles
// wholly beyond one clip plane. Require a single depth-tested mesh in
// the crop so removing offscreen geometry cannot merge depth passes.
fn layers(data: &[u8], output: &mut Vec<u8>) -> bool {
    for tri in data.chunks_exact(TRIANGLE) {
        let points = [
            position(tri),
            position(&tri[VERTEX..]),
            position(&tri[VERTEX * 2..]),
        ];
        if points.iter().any(|&(_, _, w)| w <= 0.) {
            return false;
        }
        if points.iter().all(|&(x, _, w)| x < -w * (X + MARGIN))
            || points.iter().all(|&(x, _, w)| x > w * (X + MARGIN))
            || points.iter().all(|&(_, y, w)| y < -w * (Y + MARGIN))
            || points.iter().all(|&(_, y, w)| y > w * (Y + MARGIN))
        {
            continue;
        }
        if points.iter().any(|&(_, _, w)| w != 1.) {
            return false;
        }
        output.extend_from_slice(tri);
    }
    true
}

#[derive(Default)]
pub struct Tile {
    before: Vec<u8>,
    after: Vec<u8>,
    backdrop: Vec<u8>,
    overlay: Vec<u8>,
    primed: bool,
}

impl Tile {
    fn remember(&mut self, data: &[u8]) -> bool {
        // Look only for a complete central batch, never split a triangle.
        let mut triangles = data.chunks_exact(TRIANGLE).enumerate().peekable();
        while let Some((index, tri)) = triangles.next() {
            if !animated_vertex(tri) {
                continue;
            }
            let mut start = index * TRIANGLE;
            let u = f32::from_le_bytes(tri[28..32].try_into().unwrap());
            // The envelope and its seal rotate together. The opaque paper
            // triangles precede the textured decal, with no depth pass.
            if (2.0..4.0).contains(&u) {
                while start >= TRIANGLE {
                    let paper = &data[start-TRIANGLE..start];
                    if position(paper).2 != 1. || f32::from_le_bytes(paper[28..32].try_into().unwrap()) >= 0.
                        || !centered(paper) { break; }
                    start -= TRIANGLE;
                }
            }
            while triangles.peek().is_some_and(|(_, t)| animated_vertex(t)) {
                triangles.next();
            }
            let end = triangles.peek().map_or(data.len(), |(i, _)| i * TRIANGLE);
            if !centered(&data[start..end]) {
                continue;
            }
            self.backdrop.clear();
            self.overlay.clear();
            if !layers(&data[..start], &mut self.backdrop)
                || !layers(&data[end..], &mut self.overlay)
            {
                return false;
            }
            self.before.extend_from_slice(&data[..start]);
            self.after.extend_from_slice(&data[end..]);
            return true;
        }
        false
    }

    pub fn update<'a>(&'a mut self, data: &'a [u8], has_surface: bool) -> Option<[&'a [u8]; 3]> {
        let eligible = !has_surface
            && !data.is_empty()
            && data.len() <= MAX_BYTES
            && data.len() % TRIANGLE == 0;
        if eligible && (!self.before.is_empty() || !self.after.is_empty()) {
            if let Some(mesh) = data
                .strip_prefix(self.before.as_slice())
                .and_then(|rest| rest.strip_suffix(self.after.as_slice()))
                .filter(|mesh| centered(mesh))
            {
                if self.primed {
                    return Some([&self.backdrop, mesh, &self.overlay]);
                }
                self.primed = true;
                return None;
            }
        }
        self.before.clear();
        self.after.clear();
        self.primed = false;
        if eligible {
            self.remember(data);
        }
        None
    }
}

// While swiping the mesh is no longer centered. The full-width strip
// includes labels and focus effects. Compare the actual triangles touching
// the top and bottom bars, so a clock, banner or page change repaints both.
#[derive(Default)]
struct Strip {
    outside: Vec<u8>,
    scratch: Vec<u8>,
    matching: u8,
}

impl Strip {
    fn update(&mut self, vertices: &[u8], surface: bool) -> bool {
        self.scratch.clear();
        let mut carousel = false;
        if !surface && vertices.len() <= MAX_BYTES && vertices.len() % TRIANGLE == 0 {
            for tri in vertices.chunks_exact(TRIANGLE) {
                carousel |= f32::from_le_bytes(tri[28..32].try_into().unwrap()) >= 6.;
                if tri.chunks_exact(VERTEX).any(|p| {
                    let (_, y, w) = position(p);
                    // Keep a pixel of margin inside the 384-row swipe target.
                    !(w > 0. && y.abs() < w * (Y - MARGIN))
                }) {
                    self.scratch.extend_from_slice(tri);
                }
            }
        }
        if !carousel {
            self.matching = 0;
            return false;
        }
        if self.outside != self.scratch {
            std::mem::swap(&mut self.outside, &mut self.scratch);
            self.matching = 0;
        }
        self.matching = (self.matching + 1).min(3);
        self.matching == 3
    }
}

// Primed swipe pages already contain the status bar. Drop only a suffix
// so omitting offscreen separators never merges two depth-tested groups.
fn visible_strip(vertices: &[u8]) -> &[u8] {
    let count = vertices.chunks_exact(TRIANGLE).rposition(|triangle| {
        let mut above = true;
        let mut below = true;
        for vertex in triangle.chunks_exact(VERTEX) {
            let (_, y, w) = position(vertex);
            above &= w > 0. && y > w * (Y + MARGIN);
            below &= w > 0. && y < -w * (Y + MARGIN);
        }
        !above && !below
    });
    match count {
        Some(i) => &vertices[..(i + 1) * TRIANGLE],
        None => vertices,
    }
}

// Track exactly what this connection sent, independently of what the UI
// sampled. A dropped preparation or GPU restart cannot become the base of
// a partial update. Holding the Arc also keeps that buffer immutable.
struct SentSurface {
    width: usize,
    height: usize,
    pixels: std::sync::Arc<Vec<u8>>,
}

const APP_ROWS: u32 = 0x1000_0000;

fn write_surface(
    out: &mut impl std::io::Write,
    previous: &mut Option<SentSurface>,
    packet: &super::GpuPacket,
    pixels: &std::sync::Arc<Vec<u8>>,
) -> std::io::Result<()> {
    use std::{io, sync::Arc};
    let invalid = || io::Error::new(io::ErrorKind::InvalidData, "invalid SGX application surface");
    let dimensions: &[u8; 8] = packet.surface.as_slice().try_into().map_err(|_| invalid())?;
    let width = u32::from_le_bytes(dimensions[..4].try_into().unwrap()) as usize;
    let height = u32::from_le_bytes(dimensions[4..].try_into().unwrap()) as usize;
    if !(1..=1024).contains(&width) || !(1..=600).contains(&height)
        || pixels.len() != width * height * 4 {
        return Err(invalid());
    }
    let stride = width * 4;
    let rows = match previous.as_ref() {
        Some(old) if old.width == width && old.height == height => {
            if Arc::ptr_eq(&old.pixels, pixels) {
                0..0
            } else {
                let compare = || old.pixels.chunks_exact(stride).zip(pixels.chunks_exact(stride));
                match compare().position(|(a, b)| a != b) {
                    Some(first) => first..compare().rposition(|(a, b)| a != b).unwrap() + 1,
                    None => 0..0,
                }
            }
        },
        _ => 0..height,
    };
    let partial = rows.len() < height;
    let header = packet.header() | if partial { APP_ROWS } else { 0 };
    out.write_all(&header.to_le_bytes())?;
    out.write_all(&packet.vertices)?;
    if partial {
        // A zero-length range explicitly reuses the current texture for
        // title bar, keyboard or other dashboard-only changes.
        let mut span = [0u8; 8];
        span[..4].copy_from_slice(&(rows.start as u32).to_le_bytes());
        span[4..].copy_from_slice(&(rows.len() as u32).to_le_bytes());
        out.write_all(&span)?;
    } else {
        out.write_all(dimensions)?;
    }
    out.write_all(&pixels[rows.start * stride..rows.end * stride])?;
    APP_BYTES.fetch_add((rows.len() * stride) as u32, Relaxed);
    *previous = Some(SentSurface { width, height, pixels: Arc::clone(pixels) });
    Ok(())
}

// Send up to one prepared frame while the SGX renders the previous one.
// The separate reader returns each allocation after its own page flip.
pub(super) fn run(
    mut channel: std::os::unix::net::UnixStream,
    incoming: std::sync::mpsc::Receiver<super::GpuPacket>,
    done: std::sync::mpsc::SyncSender<super::GpuAcknowledgment>,
) {
    use std::io::{self, Read, Write};
    use std::sync::mpsc::sync_channel;

    let Ok(mut replies) = channel.try_clone() else {
        return;
    };
    let (sent, pending) = sync_channel::<(Instant, super::GpuAcknowledgment)>(2);
    std::thread::spawn(move || {
        for (start, (write, packet)) in pending {
            let result = write.and_then(|()| {
                let mut status = [0];
                replies.read_exact(&mut status)?;
                if status == [1] {
                    Ok(())
                } else {
                    Err(io::Error::other("PowerVR frame failed"))
                }
            });
            MAX_ACK_US.fetch_max(start.elapsed().as_micros() as u32, Relaxed);
            let failed = result.is_err();
            if done.send((result, packet)).is_err() || failed {
                break;
            }
        }
    });
    let mut tile = Tile::default();
    let mut strip = Strip::default();
    let mut previous = None;
    for packet in incoming {
        if packet.vertices.is_empty() {
            let _ = channel.write_all(&0u32.to_le_bytes());
            break;
        }
        if packet.app_pixels.is_none() { previous = None; }
        let app = packet.app_pixels.is_some() || !packet.surface.is_empty();
        let start = Instant::now();
        let result = (|| {
            if let Some(layers) = tile.update(&packet.vertices, app) {
                let vertices = layers
                    .iter()
                    .map(|layer| layer.len() / VERTEX)
                    .sum::<usize>();
                channel.write_all(&(0x4000_0000 | vertices as u32).to_le_bytes())?;
                for layer in layers {
                    channel.write_all(layer)?;
                }
            } else if strip.update(&packet.vertices, app) {
                let visible = visible_strip(&packet.vertices);
                let header = 0x2000_0000 | (visible.len() / VERTEX) as u32;
                channel.write_all(&header.to_le_bytes())?;
                channel.write_all(visible)?;
            } else if let Some(pixels) = &packet.app_pixels {
                write_surface(&mut channel, &mut previous, &packet, pixels)?;
            } else {
                channel.write_all(&packet.header().to_le_bytes())?;
                channel.write_all(&packet.vertices)?;
                channel.write_all(&packet.surface)?;
            }
            Ok(())
        })();
        MAX_WRITE_US.fetch_max(start.elapsed().as_micros() as u32, Relaxed);
        let failed = result.is_err();
        if sent.send((start, (result, packet))).is_err() || failed {
            break;
        }
    }
    let _ = channel.shutdown(std::net::Shutdown::Write);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn triangle(x: f32, w: f32) -> Vec<u8> {
        let mut vertex = [0; VERTEX];
        vertex[..4].copy_from_slice(&x.to_le_bytes());
        vertex[12..16].copy_from_slice(&w.to_le_bytes());
        vertex.repeat(3)
    }

    #[test]
    fn strip_tail_keeps_depth_separators_and_edge_crossings() {
        let at = |y: f32| {
            let mut tri = triangle(0., 1.);
            for v in tri.chunks_exact_mut(VERTEX) {
                v[4..8].copy_from_slice(&y.to_le_bytes());
            }
            tri
        };
        let mut crossing = at(0.9);
        crossing[4..8].copy_from_slice(&0f32.to_le_bytes());
        let visible = [triangle(0., 2.), at(0.9), triangle(0., 2.), crossing].concat();
        let frame = [visible.clone(), at(0.9), at(-0.9)].concat();
        assert_eq!(visible_strip(&frame), visible);
        for y in [Y, -Y, f32::NAN] {
            let frame = [visible.clone(), at(y)].concat();
            assert_eq!(visible_strip(&frame), frame);
        }
        let offscreen = at(-0.9);
        assert_eq!(visible_strip(&offscreen), offscreen);
    }

    #[test]
    fn swipes_prime_both_pages_after_a_bar_change_or_an_app_frame() {
        let mut strip = Strip::default();
        let frame = |x, edge: f32| {
            let mut moving = triangle(x, 1.);
            for vertex in moving.chunks_exact_mut(VERTEX) {
                vertex[28..32].copy_from_slice(&6f32.to_le_bytes());
            }
            let mut bar = triangle(0., 1.);
            // One vertex outside the strip is enough to require both pages.
            bar[2 * VERTEX + 4..2 * VERTEX + 8].copy_from_slice(&edge.to_le_bytes());
            [moving, bar].concat()
        };
        for edge in [0.9, -0.9, Y - MARGIN] {
            assert!(!strip.update(&frame(0., edge), false));
            assert!(!strip.update(&frame(0.1, edge), false));
            assert!(strip.update(&frame(0.2, edge), false));
        }
        let same = frame(0.3, Y - MARGIN);
        assert!(!strip.update(&same, true));
        assert!(!strip.update(&same, false));
        assert!(!strip.update(&same, false));
        assert!(strip.update(&same, false));
        assert!(!strip.update(&same[..same.len() - 1], false));
        assert!(!strip.update(&same, false));
    }

    #[test]
    fn primes_both_pages_and_keeps_the_static_layers_in_order() {
        let mut tile = Tile::default();
        let frame = |x| {
            [
                triangle(0., 1.),
                triangle(x, 2.),
                triangle(1.5, 2.),
                triangle(0.2, 1.),
            ]
            .concat()
        };
        // A separate adjacent mesh uses the same depth pass, so play safe.
        assert!(tile.update(&frame(0.), false).is_none());
        assert!(tile.update(&frame(0.1), false).is_none());
        assert!(tile.update(&frame(0.2), false).is_none());
        let frame = |x| {
            [
                triangle(0., 1.),
                triangle(x, 2.),
                triangle(0.2, 1.),
                triangle(1.5, 2.),
            ]
            .concat()
        };
        assert!(tile.update(&frame(0.), false).is_none());
        assert!(tile.update(&frame(0.1), false).is_none());
        let moving = frame(0.2);
        let cropped = tile.update(&moving, false).unwrap();
        assert_eq!(cropped.concat(), moving[..TRIANGLE * 3]);
        let extra_face = [
            triangle(0., 1.),
            triangle(0.3, 2.),
            triangle(0.4, 2.),
            triangle(0.2, 1.),
            triangle(1.5, 2.),
        ]
        .concat();
        assert_eq!(
            tile.update(&extra_face, false).unwrap().concat(),
            extra_face[..4 * TRIANGLE]
        );
    }

    #[test]
    fn changes_outside_the_mesh_and_app_textures_require_full_frames() {
        let mut tile = Tile::default();
        let frame = |bg, x| [triangle(bg, 1.), triangle(x, 2.), triangle(0., 1.)].concat();
        let a = frame(0., 0.1);
        let b = frame(0.1, 0.1);
        assert!(tile.update(&a, false).is_none());
        assert!(tile.update(&a, false).is_none());
        assert!(tile.update(&a, false).is_some());
        assert!(tile.update(&b, false).is_none());
        assert!(tile.update(&b, false).is_none());
        assert!(tile.update(&b, false).is_some());
        assert!(tile.update(&b, true).is_none());
        assert!(tile.update(&b, false).is_none());
        assert!(tile.update(&b, false).is_none());
        assert!(tile.update(&b, false).is_some());
        assert!(tile.update(&frame(0.1, 0.75), false).is_none());
        assert!(tile.update(&frame(0.1, f32::NAN), false).is_none());
        assert!(tile.update(&[], false).is_none());
    }
}
