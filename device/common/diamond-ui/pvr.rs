// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The J13 has two alternating scanout pages. After two matching full
//! frames, only the moving mesh and the layers touching it need to cross
//! the renderer socket. Any other change starts with two full frames again.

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

fn centered(mesh: &[u8]) -> bool {
    !mesh.is_empty()
        && mesh.chunks_exact(VERTEX).all(|v| {
            let (x, y, w) = position(v);
            w == 2. && x.abs() < w * (X - MARGIN) && y.abs() < w * (Y - MARGIN)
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
        // A model is one uninterrupted run of homogeneous w=2 vertices.
        // Look only for a complete central model, never split a triangle.
        let mut triangles = data.chunks_exact(TRIANGLE).enumerate().peekable();
        while let Some((index, tri)) = triangles.next() {
            if position(tri).2 != 2. {
                continue;
            }
            let start = index * TRIANGLE;
            while triangles.peek().is_some_and(|(_, t)| position(t).2 == 2.) {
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

// Send up to one prepared frame while the SGX renders the previous one.
// A separate reader returns the allocation only after the corresponding
// page flip. Waiting to write until then leaves the GPU idle on each flip.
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
    let (sent, pending) = sync_channel::<super::GpuAcknowledgment>(2);
    std::thread::spawn(move || {
        for (write, packet) in pending {
            let result = write.and_then(|()| {
                let mut status = [0];
                replies.read_exact(&mut status)?;
                if status == [1] {
                    Ok(())
                } else {
                    Err(io::Error::other("PowerVR frame failed"))
                }
            });
            let failed = result.is_err();
            if done.send((result, packet)).is_err() || failed {
                break;
            }
        }
    });
    let mut tile = Tile::default();
    for packet in incoming {
        if packet.vertices.is_empty() {
            let _ = channel.write_all(&0u32.to_le_bytes());
            break;
        }
        let result = (|| {
            if let Some(layers) = tile.update(&packet.vertices, !packet.surface.is_empty()) {
                let vertices = layers
                    .iter()
                    .map(|layer| layer.len() / VERTEX)
                    .sum::<usize>();
                channel.write_all(&(0x4000_0000 | vertices as u32).to_le_bytes())?;
                for layer in layers {
                    channel.write_all(layer)?;
                }
            } else {
                channel.write_all(&packet.header().to_le_bytes())?;
                channel.write_all(&packet.vertices)?;
                channel.write_all(&packet.surface)?;
            }
            Ok(())
        })();
        let failed = result.is_err();
        if sent.send((result, packet)).is_err() || failed {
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
