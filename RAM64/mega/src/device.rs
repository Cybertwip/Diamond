#[cfg(any(windows, test))]
mod com;

#[cfg_attr(unix, path = "device/unix.rs")]
#[cfg_attr(windows, path = "device/windows.rs")]
mod serial;

use crate::memory::{BankLayout, Memory, Sample, MAX_CELLS};
pub use serial::ports;
use std::fs::File;
use std::io::{self, Read, Write};
use std::thread;
use std::time::{Duration, Instant};

const ID: &str = "RAM64/6 MEGA2560 RC16";
const V5_ID: &str = "RAM64/5 MEGA2560 RC16";
const V4_ID: &str = "RAM64/4 MEGA2560 RC16";
const V3_ID: &str = "RAM64/3 MEGA2560 RC16";
const LEGACY_ID: &str = "RAM64/2 MEGA2560 RC16";

fn read_error(pin: usize, raw: u16, layout: BankLayout) -> String {
    let value = layout.decode(raw);
    let center = layout.target(value);
    let reason = if value > 0 && raw.checked_mul(2) == Some(layout.target(value - 1) + center) {
        format!(
            "Midpoint / Punto medio · {} ↔ {center}",
            layout.target(value - 1)
        )
    } else {
        format!(
            "Read outside margin / Lectura fuera de margen · {center} ± {}",
            layout.margin()
        )
    };
    let mut message = format!("A{pin} · C{} · ADC {raw} · {reason}", pin + 1);
    // Suggest the widest spacing that keeps the current number of bits.
    let widest = BankLayout::MAX_STEP / (layout.levels() - 1);
    if layout.step() < widest && layout.margin() < 24 {
        message.push_str(&format!(" · Try {widest} counts / Prueba {widest} cuentas"));
    }
    message
}

fn cell_error(detail: &str, layout: BankLayout) -> String {
    let mut fields = detail.split_ascii_whitespace();
    let Some(pin) = fields
        .next()
        .and_then(|s| s.parse::<usize>().ok())
        .filter(|&i| i < MAX_CELLS)
    else {
        return "Invalid RAM64 pin error".into();
    };
    let cell = format!("A{pin} · C{}", pin + 1);
    match (fields.next(), fields.next(), fields.next()) {
        (Some("WRITE"), Some(raw), Some(goal)) => {
            format!("{cell} · Write did not settle / Escritura inestable · ADC {raw} · target / objetivo {goal}")
        }
        (Some("READ"), Some(raw), Some(goal)) => match (raw.parse::<u16>(), goal.parse::<u16>()) {
            (Ok(raw), Ok(goal)) if layout.target(layout.decode(raw)) != goal => format!(
                "{cell} · Level changed / Cambio de nivel · ADC {raw} · {goal} ± {}",
                layout.margin()
            ),
            (Ok(raw), _) => read_error(pin, raw, layout),
            _ => "Invalid RAM64 ADC reading".into(),
        },
        // Older sketches only returned the pin number.
        _ => format!("{cell} · unstable cell / celda inestable"),
    }
}

fn exchange(file: &mut File, line: &str) -> Result<String, String> {
    exchange_until(file, line, |reply| Ok(Some(reply.to_owned())))
}

// Process every line, including multiple complete blocks in one serial read.
fn exchange_until<T>(
    file: &mut File,
    line: &str,
    mut receive: impl FnMut(&str) -> Result<Option<T>, String>,
) -> Result<T, String> {
    file.write_all(format!("{line}\n").as_bytes())
        .map_err(|e| e.to_string())?;
    let deadline = Instant::now() + Duration::from_millis(1200);
    let mut reply = Vec::with_capacity(96);
    let mut buf = [0; 96];
    while Instant::now() < deadline {
        match file.read(&mut buf) {
            #[cfg(windows)]
            Ok(0) => continue,
            #[cfg(unix)]
            Ok(0) => return Err("Serial port closed".into()),
            Ok(n) => {
                for &byte in &buf[..n] {
                    if byte == b'\n' {
                        let line =
                            std::str::from_utf8(&reply).map_err(|_| "Invalid serial frame")?;
                        if let Some(done) = receive(line.trim_end_matches('\r'))? {
                            return Ok(done);
                        }
                        reply.clear();
                        continue;
                    }
                    if reply.len() >= 96 {
                        return Err("Overlong serial reply".into());
                    }
                    reply.push(byte);
                }
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(3))
            }
            Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e.to_string()),
        }
    }
    Err("No RAM64 response / Sin respuesta a 115200 baud".into())
}

fn check_error(line: &str, layout: BankLayout) -> Result<(), String> {
    if let Some(detail) = line.strip_prefix("ERR A") {
        return Err(cell_error(detail, layout));
    }
    if line.starts_with("ERR") {
        return Err(format!("Mega · {line}"));
    }
    Ok(())
}

fn pulses(field: &str) -> Result<u32, String> {
    field
        .strip_prefix('P')
        .filter(|s| s.bytes().all(|b| b.is_ascii_digit()))
        .and_then(|s| s.parse().ok())
        .ok_or_else(|| "Invalid RAM64 pulse count".into())
}

fn parse(line: &str, layout: BankLayout) -> Result<Sample, String> {
    check_error(line, layout)?;
    let mut fields = line.split_ascii_whitespace();
    if fields.next() != Some("ADC") {
        return Err("Expected RAM64 ADC readings".into());
    }
    if fields.next().and_then(|s| s.parse::<u16>().ok()) != Some(layout.step()) {
        return Err("ADC step mismatch / Paso ADC incorrecto".into());
    }
    let mut counts = vec![0u16; layout.cells()];
    for (i, raw) in counts.iter_mut().enumerate() {
        *raw = fields
            .next()
            .and_then(|s| s.parse().ok())
            .ok_or("Invalid ADC data")?;
        if raw.abs_diff(layout.target(layout.decode(*raw))) > layout.margin() {
            return Err(read_error(i, *raw, layout));
        }
    }
    let charge_pulses = fields.next().map(pulses).transpose()?;
    if fields.next().is_some() {
        return Err("Extra ADC data".into());
    }
    Ok(Sample {
        eighths: counts.into_iter().map(|c| c * 8).collect(),
        scan_id: None,
        layout,
        charge_pulses,
    })
}

fn scan(file: &mut File, id: u16, layout: BankLayout) -> Result<Sample, String> {
    let mut eighths = Vec::with_capacity(layout.cells());
    exchange_until(file, &format!("SCAN {id}"), |line| {
        check_error(line, layout)?;
        let first = eighths.len();
        if first == layout.cells() {
            let end = line
                .strip_prefix(&format!("END {id} "))
                .ok_or("Invalid scan end")?;
            return Ok(Some(Sample {
                layout,
                eighths: std::mem::take(&mut eighths),
                scan_id: Some(id),
                charge_pulses: Some(pulses(end)?),
            }));
        }
        let prefix = format!("BLOCK {id} {} A{first} ", layout.step());
        let mut data = line
            .strip_prefix(&prefix)
            .ok_or("Unexpected scan block / Bloque de lectura inesperado")?
            .split_ascii_whitespace();
        for pin in first..(first + 2).min(layout.cells()) {
            let q = data
                .next()
                .and_then(|f| f.parse::<u16>().ok())
                .filter(|&v| v <= 1023 * 8)
                .ok_or("Invalid ADC block")?;
            let code = (q + 4) / 8;
            if q.abs_diff(layout.target(layout.decode(code)) * 8) > layout.margin() * 8 {
                return Err(format!(
                    "A{pin} · ADC {} · outside margin / fuera de margen",
                    q as f32 / 8.
                ));
            }
            eighths.push(q);
        }
        if data.next().is_some() {
            return Err("Extra ADC block data".into());
        }
        Ok(None)
    })
}

pub struct Device {
    file: File,
    pub firmware: &'static str,
    active: bool,
    scan_id: u16,
    layout: BankLayout,
}

impl Device {
    pub fn connect(port: &str) -> Result<Self, String> {
        let file = serial::open(port).map_err(|e| format!("{port} · {e}"))?;
        // DTR can reset the board. Let the Mega bootloader finish first.
        thread::sleep(Duration::from_millis(2200));
        serial::clear_input(&file).map_err(|e| e.to_string())?;
        Self::identify(file)
    }

    fn identify(mut file: File) -> Result<Self, String> {
        let firmware = match exchange(&mut file, "HELLO")?.as_str() {
            ID => ID,
            V5_ID => V5_ID,
            V4_ID => V4_ID,
            V3_ID => V3_ID,
            LEGACY_ID => LEGACY_ID,
            _ => return Err("Upload RAM64/6 firmware / Sube el firmware RAM64/6".into()),
        };
        Ok(Self {
            file,
            firmware,
            active: false,
            scan_id: 0,
            layout: BankLayout::default(),
        })
    }

    fn request(&mut self, command: &str, layout: BankLayout) -> Result<Sample, String> {
        let sample = parse(&exchange(&mut self.file, command)?, layout)?;
        if sample.charge_pulses.is_some() != matches!(self.firmware, ID | V5_ID) {
            return Err("Pulse counter mismatch / Contador de pulsos incompatible".into());
        }
        Ok(sample)
    }
}

impl Memory for Device {
    fn layout(&self) -> BankLayout {
        self.layout
    }

    fn configure(&mut self, layout: BankLayout) -> Result<(), String> {
        if matches!(self.firmware, LEGACY_ID | V3_ID) && layout.step() < BankLayout::LEGACY_MIN_STEP
        {
            return Err(
                "Upload RAM64/6 for steps below 20 / Sube RAM64/6 para pasos menores de 20".into(),
            );
        }
        let init = if self.firmware == LEGACY_ID {
            if layout.cells() != MAX_CELLS {
                return Err("Upload RAM64/6 for fewer than 16 cells / Sube RAM64/6 para usar menos de 16 celdas".into());
            }
            format!("INIT {}", layout.step())
        } else {
            format!("INIT {} {}", layout.step(), layout.cells())
        };
        self.active = true;
        self.request(&init, layout)?
            .check(0, &vec![0; layout.packed_len()])?;
        self.layout = layout;
        Ok(())
    }

    fn sample(&mut self) -> Result<Sample, String> {
        if self.firmware != ID {
            return self.request("READ", self.layout);
        }
        self.scan_id = self.scan_id.wrapping_add(1);
        scan(&mut self.file, self.scan_id, self.layout)
    }

    fn read_raw(&mut self, start: usize, len: usize) -> Result<u64, String> {
        // Fetch a new measurement even if the last write returned a sample.
        let bytes = self.sample()?.bytes();
        let mut value = [0; 8];
        value[..len].copy_from_slice(&bytes[start..start + len]);
        Ok(u64::from_le_bytes(value))
    }

    fn write_raw(&mut self, start: usize, len: usize, value: u64) -> Result<(), String> {
        let bytes = &value.to_le_bytes()[..len];
        let hex: String = bytes.iter().map(|b| format!("{b:02X}")).collect();
        self.request(&format!("WRITE {start} {hex}"), self.layout)?
            .check(start, bytes)
    }

    fn write_tail(&mut self, value: u8) -> Result<(), String> {
        self.request(&format!("TAIL {value:02X}"), self.layout)?
            .check(self.layout.physical_bytes(), &[value])
    }

    fn off(&mut self) -> Result<(), String> {
        if self.active {
            self.active = false;
            if exchange(&mut self.file, "OFF")? != "OK" {
                return Err("OFF unconfirmed / Sin confirmación de apagado".into());
            }
        }
        Ok(())
    }
}

impl Drop for Device {
    fn drop(&mut self) {
        let _ = self.off();
    }
}

#[cfg(test)]
mod tests;
