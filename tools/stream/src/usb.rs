// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The same MIXDBG connection, port lock and host identity as diamond-debug.
use crate::video::{Decoder, FrameRate, LIMIT};
use crate::{audio, controls};
pub const AV_LIMIT: usize = LIMIT + 8 + audio::MAX_BYTES;
use serialport::{ClearBuffer, SerialPortType};
use sha2::{Digest, Sha256};
use ssh_key::{rand_core::OsRng, Algorithm, HashAlg, LineEnding, PrivateKey};
use std::{
    env, fs,
    io::{self, Read, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Condvar, Mutex,
    },
    thread,
    time::{Duration, Instant},
};
pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Source {
    Usb(String),
    Lan(std::net::Ipv4Addr),
}

impl Source {
    pub fn label(&self) -> String {
        match self {
            Self::Usb(port) => format!("USB    {}", port.trim_start_matches("/dev/")),
            Self::Lan(ip) => format!("Wi-Fi    J36 Ultra   ·   {ip}"),
        }
    }
}

pub fn ports() -> Result<Vec<String>> {
    let mut ports = Vec::new();
    for port in serialport::available_ports()? {
        if cfg!(target_os = "macos") && !port.port_name.starts_with("/dev/cu.") {
            continue; // macOS lists both a dial-in and a callout node.
        }
        if let SerialPortType::UsbPort(info) = port.port_type {
            if (info.vid, info.pid) == (0x1d6b, 0x0106)
                && (cfg!(windows)
                    || matches!(
                        info.product.as_deref(),
                        Some("Diamond-Debug" | "Diamond_Debug")
                    ))
            {
                ports.push(port.port_name);
            }
        }
    }
    ports.sort();
    ports.dedup();
    Ok(ports)
}

fn config_path() -> Result<PathBuf> {
    let base = env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .or_else(|| {
            if cfg!(windows) {
                env::var_os("APPDATA").map(PathBuf::from)
            } else {
                env::var_os("HOME").map(|s| PathBuf::from(s).join(".config"))
            }
        })
        .ok_or("Cannot locate the Diamond debug configuration folder")?;
    Ok(base.join("diamond-debug"))
}

// Discovery must not create a key, probe an ACM device or take a port lease.
pub fn has_identity() -> bool {
    config_path().is_ok_and(|root| root.join("id_ed25519").is_file())
}

fn config() -> Result<PathBuf> {
    let root = config_path()?;
    let mut builder = fs::DirBuilder::new();
    builder.recursive(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder.create(root.join("ports"))?;
    Ok(root)
}

fn identity(root: &Path) -> Result<PrivateKey> {
    let path = root.join("id_ed25519");
    if !path.try_exists()? {
        let key = PrivateKey::random(&mut OsRng, Algorithm::Ed25519)?;
        let mut tmp = tempfile::NamedTempFile::new_in(root)?;
        tmp.write_all(key.to_openssh(LineEnding::LF)?.as_bytes())?;
        tmp.flush()?;
        if let Err(e) = tmp.persist_noclobber(&path) {
            if e.error.kind() != io::ErrorKind::AlreadyExists {
                return Err(e.error.into());
            }
        }
    }
    let key = PrivateKey::read_openssh_file(&path)?;
    if key.is_encrypted() || key.algorithm() != Algorithm::Ed25519 {
        return Err("Diamond requires an unencrypted Ed25519 debug key".into());
    }
    Ok(key)
}

#[derive(Default)]
pub struct Update {
    pub image: Option<egui::ColorImage>,
    pub origin: [usize; 2],
    pub pairing: Option<String>,
    pub error: Option<String>,
    pub fps: Option<f32>,
    pub supports_pad: bool,
    pub supports_audio: bool,
    pub audio_failed: bool,
    pub muted: bool,
    input: controls::Pending,
    duplex: bool,
    rate: FrameRate,
}

#[derive(Default)]
pub struct Session {
    pub latest: Mutex<Update>,
    stop: AtomicBool,
    outgoing: Condvar,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Request {
    Frame { first: bool },
    Input(Option<controls::Report>),
}

impl Session {
    pub fn start(source: Source, rate: FrameRate, wake: impl Fn() + Send + 'static) -> Arc<Self> {
        let session = Arc::new(Self::default());
        session.set_rate(rate);
        let worker = session.clone();
        thread::spawn(move || {
            if let Err(error) = worker.run(source, &wake) {
                worker.latest.lock().unwrap().error = Some(error.to_string());
                wake();
            }
        });
        session
    }

    pub fn stop(&self) {
        self.stop.store(true, Ordering::Relaxed);
        self.outgoing.notify_one();
    }

    pub fn share(&self, input: Option<controls::Report>, muted: bool) {
        let mut status = self.latest.lock().unwrap();
        status.muted = muted;
        if input != status.input.current() {
            status.input.set(input);
            self.outgoing.notify_one();
        }
    }

    pub fn set_rate(&self, rate: FrameRate) {
        self.latest.lock().unwrap().rate = rate;
    }

    fn cancelled(&self) -> bool {
        self.stop.load(Ordering::Relaxed)
    }

    fn run_lan(&self, root: &Path, addr: std::net::SocketAddr, wake: &impl Fn()) -> Result<()> {
        if !root.join("id_ed25519").is_file() {
            return Err("Pair once over USB Debug before connecting over Wi-Fi.".into());
        }
        let mut stream = crate::lan::connect(addr, &identity(root)?)?;
        if crate::lan::duplex(&stream) {
            return crate::lan::live(stream, self, wake);
        }
        let (audio, pad) = crate::lan::capabilities(&stream);
        self.frames(wake, audio, pad, |_, state, packet| {
            crate::lan::next(&mut stream, state, packet)
        })
    }

    fn run(&self, source: Source, wake: &impl Fn()) -> Result<()> {
        let port = match &source {
            Source::Lan(ip) => {
                return self.run_lan(&config_path()?, (*ip, crate::lan::PORT).into(), wake);
            }
            Source::Usb(port) => port,
        };
        let root = config()?;
        let device = fs::canonicalize(port).unwrap_or_else(|_| PathBuf::from(port));
        let hash = hex::encode(Sha256::digest(device.to_string_lossy().as_bytes()));
        let record = root.join("ports").join(&hash[..24]);
        let lock = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(record.with_extension("lock"))?;
        lock.try_lock()
            .map_err(|_| "USB Debug is busy. Choose Wi-Fi or wait for USB to become available.")?;
        let interrupted = record.with_extension("transfer");
        if interrupted.try_exists()? {
            // A half-finished upload can interpret even a greeting as binary
            // data until the device's ten-second receive timeout expires.
            for _ in 0..110 {
                if self.cancelled() {
                    return Ok(());
                }
                thread::sleep(Duration::from_millis(100));
            }
            fs::remove_file(interrupted)?;
        }
        if self.cancelled() {
            return Ok(());
        }
        let mut serial = serialport::new(port, 115200)
            .timeout(Duration::from_millis(200))
            .open()?;
        serial.clear(ClearBuffer::Input)?;
        let writer = serial.try_clone().ok();
        self.stream(
            &mut serial,
            writer.map(|w| w as Box<dyn Write + Send>),
            &root,
            wake,
        )
    }

    fn stream(
        &self,
        serial: &mut (impl Read + Write),
        writer: Option<Box<dyn Write + Send>>,
        root: &Path,
        wake: &impl Fn(),
    ) -> Result<()> {
        let mut link = Link {
            serial,
            session: self,
            pending: Vec::new(),
        };
        if link.command("hello")? != "Diamond J36 debug 1\n" {
            return Err("Select a J36 Ultra running Diamond".into());
        }
        let caps = link.command("capabilities")?;
        if !["pair-v1", "video-dvf1"]
            .iter()
            .all(|c| caps.split_whitespace().any(|s| s == *c))
        {
            return Err(
                "USB video unavailable. Check the apps drive and update the J36 dashboard.".into(),
            );
        }
        let key = identity(root)?;
        let nonce = link.command("challenge")?;
        let mut challenge = [0u8; 32];
        hex::decode_to_slice(nonce, &mut challenge).map_err(|_| "Invalid pairing challenge")?;
        let public = key
            .public_key()
            .key_data()
            .ed25519()
            .ok_or("Invalid debug key")?
            .0;
        let proof = key.sign("diamond-usb", HashAlg::Sha512, &challenge)?;
        drop(key);
        let prove = format!(
            "prove {} {}",
            hex::encode(public),
            hex::encode(proof.signature_bytes())
        );
        match link.command(&prove)?.trim() {
            "trusted" => (),
            "unpaired" => {
                if link.command("pair Diamond Stream")?.trim() != "pending" {
                    return Err("The handheld could not open the pairing request".into());
                }
                let digest = Sha256::digest(public);
                let fingerprint = digest[..12]
                    .chunks_exact(2)
                    .map(hex::encode_upper)
                    .collect::<Vec<_>>()
                    .join(" ");
                self.latest.lock().unwrap().pairing = Some(fingerprint);
                wake();
                let deadline = Instant::now() + Duration::from_secs(70);
                loop {
                    if self.cancelled() {
                        return Ok(());
                    }
                    match link.command("pair-result")?.trim() {
                        "paired" | "paired for this boot" => break,
                        "pending" if Instant::now() < deadline => {
                            thread::sleep(Duration::from_millis(250))
                        }
                        _ => return Err("Pairing expired or was declined".into()),
                    }
                }
                self.latest.lock().unwrap().pairing = None;
                wake();
            }
            _ => return Err("Handheld authentication failed".into()),
        }

        let audio = caps.split_whitespace().any(|s| s == "video-av1");
        let pad = caps.split_whitespace().any(|s| s == "video-pad1");
        if audio && pad && caps.split_whitespace().any(|s| s == "video-pad2") {
            if let Some(mut writer) = writer {
                return self.duplex(
                    wake,
                    |request| {
                        let command: &[u8] = match request {
                            Request::Frame { first: true } => b"MIXDBG/2 VIDEO-AV\n",
                            Request::Frame { first: false } => b"MIXDBG/2 VIDEO-AV-PULL\n",
                            Request::Input(None) => b"MIXDBG/2 VIDEO-INPUT\n",
                            Request::Input(Some(state)) => {
                                let mut line = *b"MIXDBG/2 VIDEO-INPUT 0000000000000000\n";
                                hex::encode_to_slice(state, &mut line[21..37])?;
                                writer.write_all(&line)?;
                                return Ok(());
                            }
                        };
                        writer.write_all(command)?;
                        Ok(())
                    },
                    |packet| link.receive("MIXDBG/2", AV_LIMIT, packet),
                );
            }
        }
        let (open, next, limit) = if audio {
            ("VIDEO-AV", "VIDEO-AV-NEXT", AV_LIMIT)
        } else {
            ("VIDEO", "VIDEO-NEXT", LIMIT)
        };
        self.frames(wake, audio, pad, |first, state, packet| {
            if first {
                link.exchange(2, open, limit, packet)
            } else if let Some(report) = state {
                link.exchange(2, &format!("{next} {}", hex::encode(report)), limit, packet)
            } else {
                link.exchange(2, next, limit, packet)
            }
        })
    }

    // Only the short command writes serialize. A slow read, decode, GPU upload or frame
    // deadline cannot hold up keyboard/gamepad changes. Coalesce motion to
    // 250 Hz and retain short button taps until their release can follow.
    fn requests(&self, mut send: impl FnMut(Request) -> Result<()>) -> Result<()> {
        let mut sent = None;
        let mut next = Instant::now();
        loop {
            let mut status = self.latest.lock().unwrap();
            loop {
                if self.cancelled() || !status.duplex {
                    drop(status);
                    if sent.is_some() {
                        send(Request::Input(None))?;
                    }
                    return Ok(());
                }
                let changed = status.input.changed_since(sent);
                if changed && (Instant::now() >= next || status.input.current().is_none()) {
                    break;
                }
                status = if changed {
                    self.outgoing
                        .wait_timeout(status, next.saturating_duration_since(Instant::now()))
                        .unwrap()
                        .0
                } else {
                    self.outgoing.wait(status).unwrap()
                };
            }
            let report = status.input.take();
            drop(status);
            if report != sent {
                send(Request::Input(report))?;
                sent = report;
                next = Instant::now() + Duration::from_millis(4);
            }
        }
    }

    pub fn duplex(
        &self,
        wake: &impl Fn(),
        mut send: impl FnMut(Request) -> Result<()> + Send,
        mut receive: impl FnMut(&mut Vec<u8>) -> Result<()>,
    ) -> Result<()> {
        send(Request::Frame { first: true })?;
        let output = Mutex::new(send);
        self.latest.lock().unwrap().duplex = true;
        thread::scope(|scope| {
            let writer = scope.spawn(|| {
                let result = self.requests(|request| output.lock().unwrap()(request));
                if result.is_err() {
                    self.stop();
                }
                result
            });
            let read = self.frames(wake, true, true, |first, _, packet| {
                // Write the request before entering a blocking COM-port read.
                if !first {
                    output.lock().unwrap()(Request::Frame { first })?;
                }
                receive(packet)
            });
            self.latest.lock().unwrap().duplex = false;
            self.outgoing.notify_one();
            writer.join().unwrap()?;
            read
        })
    }

    fn frames(
        &self,
        wake: &impl Fn(),
        av: bool,
        pad: bool,
        mut pull: impl FnMut(bool, Option<controls::Report>, &mut Vec<u8>) -> Result<()>,
    ) -> Result<()> {
        let mut decoder = Decoder::new();
        let mut first = true;
        let mut packet = Vec::with_capacity(AV_LIMIT);
        let mut audio = audio::Player::default();
        let mut deadline = Instant::now();
        {
            let mut status = self.latest.lock().unwrap();
            status.supports_audio = av;
            status.supports_pad = pad;
        }
        let (mut since, mut frames) = (Instant::now(), 0u32);
        while !self.cancelled() {
            let (state, muted) = {
                let mut status = self.latest.lock().unwrap();
                (
                    if pad && !first && !status.duplex {
                        status.input.take()
                    } else {
                        None
                    },
                    status.muted,
                )
            };
            pull(first, state, &mut packet)?;
            let video = if av {
                let (video, rate, pcm) =
                    audio::split(&packet).ok_or("Invalid handheld audio/video packet")?;
                if muted {
                    audio.stop()
                } else {
                    audio.push(rate, pcm)
                }
                video
            } else {
                packet.as_slice()
            };
            let changed = first || !video.is_empty();
            if changed {
                decoder
                    .decode(video)
                    .ok_or("Damaged or missing video frame. Start the stream again.")?;
                first = false;
            }
            let mut status = self.latest.lock().unwrap();
            status.audio_failed = audio.failed();
            // Decode every delta but keep one pending frame. A replacement
            // coalesced before the UI reads it is not another preview frame.
            let mut published = false;
            if changed {
                let pending = status.image.take();
                if pending.is_none() {
                    frames += 1;
                    published = true;
                }
                status.image = Some(decoder.upload(&mut status.origin, pending));
            }
            let dt = since.elapsed().as_secs_f32();
            if dt >= 1.0 {
                status.fps = Some(frames as f32 / dt);
                since = Instant::now();
                frames = 0;
            }
            let period = status.rate.period();
            drop(status);
            if published || dt >= 1.0 {
                wake();
            }
            // Anchor to an absolute clock. A delayed wake shouldn't cost the
            // same scheduler overhead on every subsequent frame.
            deadline += period;
            let now = Instant::now();
            if deadline < now {
                deadline = now;
            } else {
                thread::sleep(deadline - now);
            }
        }
        Ok(())
    }
}

struct Link<'a, S> {
    serial: &'a mut S,
    session: &'a Session,
    pending: Vec<u8>,
}

impl<S: Read + Write> Link<'_, S> {
    fn read_some(&mut self, buf: &mut [u8]) -> Result<usize> {
        let last = Instant::now();
        loop {
            match self.serial.read(buf) {
                Ok(0) => return Err("USB disconnected".into()),
                Ok(n) => return Ok(n),
                Err(e)
                    if matches!(
                        e.kind(),
                        io::ErrorKind::TimedOut | io::ErrorKind::Interrupted
                    ) =>
                {
                    if self.session.cancelled() || last.elapsed() >= Duration::from_secs(3) {
                        return Err("USB timed out. Check the cable and USB Debug mode.".into());
                    }
                }
                Err(e) => return Err(e.into()),
            }
        }
    }

    fn command(&mut self, cmd: &str) -> Result<String> {
        let mut reply = Vec::new();
        self.exchange(1, cmd, 65536, &mut reply)?;
        Ok(String::from_utf8(reply)?)
    }

    fn exchange(&mut self, version: u8, cmd: &str, limit: usize, body: &mut Vec<u8>) -> Result<()> {
        if self.session.cancelled() {
            return Err("Stopped".into());
        }
        let prefix = format!("MIXDBG/{version}");
        self.serial
            .write_all(format!("{prefix} {cmd}\n").as_bytes())?;
        self.receive(&prefix, limit, body)
    }

    fn receive(&mut self, prefix: &str, limit: usize, body: &mut Vec<u8>) -> Result<()> {
        let mut header = [0u8; 64];
        // Read the short line and first payload bytes in a single USB read.
        // The peer sends exactly one reply per command, with no pipelining.
        let mut used = self.pending.len();
        header[..used].copy_from_slice(&self.pending);
        self.pending.clear();
        loop {
            if !header[..used].contains(&b'\n') {
                if used == header.len() {
                    break;
                }
                let n = self.read_some(&mut header[used..])?;
                used += n;
            }
            let Some(i) = header[..used].iter().position(|&b| b == b'\n') else {
                continue;
            };
            let mut fields = std::str::from_utf8(&header[..i])?.split(' ');
            if fields.next() != Some(prefix) {
                break;
            }
            let status = fields.next();
            let len = fields
                .next()
                .ok_or("Missing USB reply length")?
                .parse::<usize>()?;
            if fields.next().is_some()
                || !matches!(status, Some("OK" | "ERR"))
                || len > limit
                || (status == Some("ERR") && len > 4096)
            {
                break;
            }
            let tail = used.min(i + 1 + len);
            let payload = &header[i + 1..tail];
            self.pending.extend_from_slice(&header[tail..used]);
            body.resize(len, 0);
            body[..payload.len()].copy_from_slice(payload);
            let mut offset = payload.len();
            while offset < len {
                offset += self.read_some(&mut body[offset..])?;
            }
            if status == Some("ERR") {
                return Err(String::from_utf8_lossy(body).trim().to_string().into());
            }
            return Ok(());
        }
        Err("Invalid USB Debug response".into())
    }
}

#[cfg(test)]
#[path = "tests.rs"]
mod tests;
