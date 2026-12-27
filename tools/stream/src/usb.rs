// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The same MIXDBG connection, port lock and host identity as diamond-debug.
use crate::video::{Decoder, LIMIT};
use serialport::{ClearBuffer, SerialPortType};
use sha2::{Digest, Sha256};
use ssh_key::{rand_core::OsRng, Algorithm, HashAlg, LineEnding, PrivateKey};
use std::{
    env, fs,
    io::{self, Read, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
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

fn config() -> Result<PathBuf> {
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
    let root = base.join("diamond-debug");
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
    pub pairing: Option<String>,
    pub error: Option<String>,
    pub fps: f32,
    pub mib: f32,
    pub target: u32,
}

#[derive(Default)]
pub struct Session {
    pub latest: Mutex<Update>,
    stop: AtomicBool,
}

impl Session {
    pub fn start(source: Source, wake: impl Fn() + Send + 'static) -> Arc<Self> {
        let session = Arc::new(Self::default());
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
    }

    fn cancelled(&self) -> bool {
        self.stop.load(Ordering::Relaxed)
    }

    fn run(&self, source: Source, wake: &impl Fn()) -> Result<()> {
        let root = config()?;
        let port = match &source {
            Source::Lan(ip) => {
                if !root.join("id_ed25519").is_file() {
                    return Err("Pair once over USB Debug before connecting over Wi-Fi.".into());
                }
                let mut stream =
                    crate::lan::connect((*ip, crate::lan::PORT).into(), &identity(&root)?)?;
                return self.frames(wake, |_, packet| crate::lan::next(&mut stream, packet));
            }
            Source::Usb(port) => port,
        };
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
            .map_err(|_| "USB Debug is busy. Stop any transfer or other viewer first.")?;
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
        self.stream(&mut serial, &root, wake)
    }

    fn stream(
        &self,
        serial: &mut (impl Read + Write),
        root: &Path,
        wake: &impl Fn(),
    ) -> Result<()> {
        let mut link = Link {
            serial,
            session: self,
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

        self.frames(wake, |first, packet| {
            link.exchange(2, if first { "VIDEO" } else { "VIDEO-NEXT" }, LIMIT, packet)
        })
    }

    fn frames(
        &self,
        wake: &impl Fn(),
        mut pull: impl FnMut(bool, &mut Vec<u8>) -> Result<()>,
    ) -> Result<()> {
        let mut decoder = Decoder::new();
        let mut first = true;
        let mut packet = Vec::with_capacity(LIMIT);
        let (mut fps, mut slow, mut fast) = (30, 0, 0);
        let (mut since, mut frames, mut bytes) = (Instant::now(), 0u64, 0u64);
        while !self.cancelled() {
            let start = Instant::now();
            pull(first, &mut packet)?;
            let changed = first || !packet.is_empty();
            if changed {
                let image = decoder
                    .decode(&packet)
                    .ok_or("Damaged or missing video frame. Start the stream again.")?;
                // Retain exactly one pending frame. Slow displays never queue
                // a backlog, while every USB delta still reaches the decoder.
                self.latest.lock().unwrap().image = Some(image.clone());
                first = false;
                frames += 1;
                bytes += packet.len() as u64;
                slow = if start.elapsed().as_secs_f32() > 1.0 / 30.0 {
                    slow + 1
                } else {
                    0
                };
                fast = if start.elapsed().as_millis() < 28 {
                    fast + 1
                } else {
                    0
                };
                if slow >= 4 {
                    fps = 24;
                } else if fast >= 48 {
                    fps = 30;
                }
            }
            let dt = since.elapsed().as_secs_f32();
            if dt >= 1.0 {
                let mut status = self.latest.lock().unwrap();
                status.fps = frames as f32 / dt;
                status.mib = bytes as f32 / dt / 1048576.0;
                status.target = fps;
                since = Instant::now();
                frames = 0;
                bytes = 0;
            }
            if changed || dt >= 1.0 {
                wake();
            }
            thread::sleep(
                Duration::from_secs_f64(1.0 / fps as f64).saturating_sub(start.elapsed()),
            );
        }
        Ok(())
    }
}

struct Link<'a, S> {
    serial: &'a mut S,
    session: &'a Session,
}

impl<S: Read + Write> Link<'_, S> {
    fn read(&mut self, mut buf: &mut [u8]) -> Result<()> {
        let mut last = Instant::now();
        while !buf.is_empty() {
            match self.serial.read(buf) {
                Ok(0) => return Err("USB disconnected".into()),
                Ok(n) => {
                    buf = &mut buf[n..];
                    last = Instant::now();
                }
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
        Ok(())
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
        let mut header = [0u8; 64];
        for i in 0..header.len() {
            self.read(&mut header[i..=i])?;
            if header[i] != b'\n' {
                continue;
            }
            let mut fields = std::str::from_utf8(&header[..i])?.split(' ');
            if fields.next() != Some(&prefix) {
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
            body.resize(len, 0);
            self.read(body)?;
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
