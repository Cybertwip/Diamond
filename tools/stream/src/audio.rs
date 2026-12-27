// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Playback-only stereo PCM. The network and system audio callbacks never wait
//! for one another. A stalled display cannot grow the playback delay forever.
#[cfg(not(target_os = "linux"))]
use std::time::Duration;
use std::{
    collections::VecDeque,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    thread,
};
type Stereo = [i16; 2];

pub const MAX_BYTES: usize = 32768;

pub fn split(packet: &[u8]) -> Option<(&[u8], u32, &[u8])> {
    let (header, body) = packet.split_first_chunk::<8>()?;
    let n = u32::from_le_bytes(header[..4].try_into().ok()?) as usize;
    let rate = u32::from_le_bytes(header[4..].try_into().ok()?);
    if n > crate::video::LIMIT || (n > 0 && n < 16) || n > body.len() {
        return None;
    }
    let (video, pcm) = body.split_at(n);
    if pcm.len() > MAX_BYTES
        || pcm.len() % 4 != 0
        || !(if pcm.is_empty() {
            rate == 0
        } else {
            (8000..=48000).contains(&rate)
        })
    {
        return None;
    }
    Some((video, rate, pcm))
}

struct Queue {
    frames: VecDeque<Stereo>,
    rate: u32,
    playing: bool,
    waiting: usize,
    phase: u64,
}
impl Default for Queue {
    fn default() -> Self {
        Self {
            frames: VecDeque::with_capacity(10000),
            rate: 48000,
            playing: false,
            waiting: 0,
            phase: 0,
        }
    }
}
impl Queue {
    fn clear(&mut self) {
        self.frames.clear();
        self.phase = 0;
        self.playing = false;
        self.waiting = 0;
    }
    fn push(&mut self, rate: u32, bytes: &[u8]) {
        if rate != self.rate {
            self.clear();
            self.rate = rate;
        }
        let capacity = rate as usize * 140 / 1000;
        let take = capacity.min(bytes.len() / 4);
        let skip = (self.frames.len() + take).saturating_sub(capacity);
        self.frames.drain(..skip);
        self.frames
            .extend(bytes[bytes.len() - take * 4..].chunks_exact(4).map(|p| {
                [
                    i16::from_le_bytes([p[0], p[1]]),
                    i16::from_le_bytes([p[2], p[3]]),
                ]
            }));
    }
    fn render(&mut self, frames: &mut [Stereo], output: u32) {
        // Buffer at most one 24 Hz interval at startup. Short UI effects
        // must also play when no more audio arrives.
        let threshold = self.rate as usize * 42 / 1000;
        if !self.playing
            && self.frames.len() < threshold
            && self.waiting < output as usize * 42 / 1000
        {
            if !self.frames.is_empty() {
                self.waiting += frames.len();
            }
            frames.fill([0; 2]);
            return;
        }
        self.playing = true;
        for (idx, out) in frames.iter_mut().enumerate() {
            let Some(&a) = self.frames.front() else {
                self.clear();
                frames[idx..].fill([0; 2]);
                break;
            };
            let b = self.frames.get(1).copied().unwrap_or(a);
            for k in 0..2 {
                out[k] = (a[k] as i64
                    + (b[k] as i64 - a[k] as i64) * self.phase as i64 / output as i64)
                    as i16;
            }
            self.phase += self.rate as u64;
            while self.phase >= output as u64 {
                self.phase -= output as u64;
                self.frames.pop_front();
            }
        }
    }
}

#[derive(Default)]
struct Output {
    queue: Mutex<Queue>,
    stop: AtomicBool,
    failed: AtomicBool,
}

#[derive(Default)]
pub struct Player(Option<Arc<Output>>);
impl Player {
    pub fn push(&mut self, rate: u32, pcm: &[u8]) {
        if pcm.is_empty() {
            return;
        }
        let output = self.0.get_or_insert_with(|| {
            let shared = Arc::new(Output::default());
            let worker = shared.clone();
            thread::spawn(move || {
                if let Err(error) = play(worker.clone()) {
                    worker.failed.store(true, Ordering::Relaxed);
                    eprintln!("Audio output: {error}");
                }
            });
            shared
        });
        output.queue.lock().unwrap().push(rate, pcm);
    }
    pub fn failed(&self) -> bool {
        self.0
            .as_ref()
            .is_some_and(|o| o.failed.load(Ordering::Relaxed))
    }
    pub fn stop(&mut self) {
        if let Some(out) = self.0.take() {
            out.stop.store(true, Ordering::Relaxed);
        }
    }
}
impl Drop for Player {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(not(target_os = "linux"))]
fn play(output: Arc<Output>) -> crate::usb::Result<()> {
    use cpal::{
        traits::{DeviceTrait, HostTrait, StreamTrait},
        FromSample, SampleFormat, SizedSample,
    };
    fn start<T: SizedSample + FromSample<f32>>(
        device: &cpal::Device,
        config: &cpal::StreamConfig,
        output: &Arc<Output>,
    ) -> crate::usb::Result<cpal::Stream> {
        let audio = output.clone();
        let errors = output.clone();
        let channels = config.channels as usize;
        let rate = config.sample_rate;
        let mut tmp = [[0i16; 2]; 1024];
        let stream = device.build_output_stream(
            config,
            move |buffer: &mut [T], _: &cpal::OutputCallbackInfo| {
                let Ok(mut q) = audio.queue.try_lock() else {
                    buffer.fill(T::EQUILIBRIUM);
                    return;
                };
                for block in buffer.chunks_mut(1024 * channels) {
                    let count = block.len() / channels;
                    q.render(&mut tmp[..count], rate);
                    for (frame, pair) in block.chunks_exact_mut(channels).zip(&tmp[..count]) {
                        let left = pair[0] as f32 / 32768.;
                        let right = pair[1] as f32 / 32768.;
                        if channels == 1 {
                            frame[0] = T::from_sample((left + right) * 0.5);
                        } else {
                            frame[0] = T::from_sample(left);
                            frame[1] = T::from_sample(right);
                            frame[2..].fill(T::EQUILIBRIUM);
                        }
                    }
                }
            },
            move |_| errors.failed.store(true, Ordering::Relaxed),
            None,
        )?;
        stream.play()?;
        Ok(stream)
    }
    let device = cpal::default_host()
        .default_output_device()
        .ok_or("No default output")?;
    let info = device.default_output_config()?;
    let config = info.config();
    let _stream = match info.sample_format() {
        SampleFormat::F32 => start::<f32>(&device, &config, &output)?,
        SampleFormat::I16 => start::<i16>(&device, &config, &output)?,
        SampleFormat::I32 => start::<i32>(&device, &config, &output)?,
        SampleFormat::U16 => start::<u16>(&device, &config, &output)?,
        _ => return Err("Unsupported audio output format".into()),
    };
    while !output.stop.load(Ordering::Relaxed) && !output.failed.load(Ordering::Relaxed) {
        thread::sleep(Duration::from_millis(12));
    }
    Ok(())
}

#[cfg(target_os = "linux")]
fn play(output: Arc<Output>) -> crate::usb::Result<()> {
    use std::ffi::c_void;
    extern "C" {
        fn stream_sound_open() -> *mut c_void;
        fn stream_sound_write(pcm: *mut c_void, buf: *const i16, frames: usize) -> i32;
        fn stream_sound_close(pcm: *mut c_void);
    }
    // The handle stays on this worker until its final write has completed.
    let pcm = unsafe { stream_sound_open() };
    if pcm.is_null() {
        return Err("ALSA playback unavailable".into());
    }
    let mut buf = [[0; 2]; 480];
    let mut result = Ok(());
    while !output.stop.load(Ordering::Relaxed) {
        output.queue.lock().unwrap().render(&mut buf, 48000);
        if unsafe { stream_sound_write(pcm, buf.as_ptr().cast(), buf.len()) } < 0 {
            result = Err("ALSA playback stopped".into());
            break;
        }
    }
    unsafe { stream_sound_close(pcm) };
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn boundaries_silence_and_latency() {
        assert!(split(&[0; 8]).is_some());
        let mut buf = vec![0; 8 + MAX_BYTES];
        buf[4..8].copy_from_slice(&48000u32.to_le_bytes());
        assert_eq!(split(&buf).unwrap().2.len(), MAX_BYTES);
        buf.push(1);
        assert!(split(&buf).is_none());
        let mut q = Queue::default();
        q.push(24000, &[1, 0, 255, 255].repeat(8192));
        assert_eq!(q.frames.len(), 3360);
        let mut samples = [[0; 2]; 120];
        q.render(&mut samples, 48000);
        assert_eq!(q.frames.len(), 3300);
        assert!(samples.iter().all(|p| p == &[1, -1]));
        q.push(44100, &[1, 0, 0, 0]);
        assert_eq!(q.frames.len(), 1);
        q.render(&mut samples, 48000);
        assert!(samples.iter().all(|p| p == &[0, 0]));
        let mut heard = false;
        for _ in 0..20 {
            q.render(&mut samples, 48000);
            heard |= samples[0] == [1, 0];
        }
        assert!(heard && q.frames.is_empty());
    }
}
