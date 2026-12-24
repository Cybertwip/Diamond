#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]

mod cpu;
mod device;
mod loader;
mod memory;
mod panel;
mod programmer;
mod ram;
mod worker;
mod zram;

use cpu::{Arch, Cpu, Mode};
use memory::{BankLayout, Memory};
use ram::{Config, Ram};
use std::{
    env,
    io::{Read, Write},
};

const ARM_HELLO: &[u8] = include_bytes!("../programs/arm64_hola_mundo.bin");
const X_HELLO: &[u8] = include_bytes!("../programs/x86_64_hola_mundo.bin");
fn hello(a: Arch) -> &'static [u8] {
    match a {
        Arch::Arm64 => ARM_HELLO,
        Arch::X64 => X_HELLO,
    }
}
const ARM_SMALL: &[u8] = include_bytes!("../programs/arm64_return42.bin");
const X_SMALL: &[u8] = include_bytes!("../programs/x86_64_return42.bin");
const ARM_LONG: &[u8] = include_bytes!("../programs/arm64_arithmetic.bin");
const X_LONG: &[u8] = include_bytes!("../programs/x86_64_arithmetic.bin");
const ARM_DATA: &[u8] = include_bytes!("../programs/arm64_data.bin");
const X_DATA: &[u8] = include_bytes!("../programs/x86_64_data.bin");
fn host() -> Arch {
    if cfg!(target_arch = "aarch64") {
        Arch::Arm64
    } else {
        Arch::X64
    }
}
fn demo(a: Arch, kind: &str) -> &'static [u8] {
    match (a, kind) {
        (Arch::Arm64, "small") => ARM_SMALL,
        (Arch::X64, "small") => X_SMALL,
        (Arch::Arm64, "long") => ARM_LONG,
        (Arch::X64, "long") => X_LONG,
        (Arch::Arm64, _) => ARM_DATA,
        (Arch::X64, _) => X_DATA,
    }
}
fn hello_test() -> Result<(), String> {
    for a in [Arch::Arm64, Arch::X64] {
        let mut r = Ram::new(Config::default());
        let mut c = Cpu::new(a, Mode::Stream, hello(a).to_vec())?;
        for _ in 0..100 {
            c.tick(&mut r)?;
            r.idle(0.18);
            if c.halted {
                break;
            }
        }
        if !c.halted || c.output.as_slice() != b"Hola mundo\n" {
            return Err(format!("{}: salida {:?}", a.name(), c.output));
        }
        println!(
            "PASS {} · {} bytes de código · {} capacitores · {:?}",
            a.name(),
            hello(a).len(),
            r.volts.len(),
            String::from_utf8_lossy(&c.output)
        );
        // Change a byte of the capacitors after the write, before the ADC output read.
        let mut r = Ram::new(Config::default());
        let mut c = Cpu::new(a, Mode::Stream, hello(a).to_vec())?;
        let mut changed = false;
        for _ in 0..100 {
            c.tick(&mut r)?;
            if !changed && c.last.contains("OUTPUT:") {
                r.write_mem(0, 1, b'X' as u64)?;
                changed = true;
            }
            if c.halted {
                break;
            }
        }
        if !changed || c.output.as_slice() != b"Xola mundo\n" {
            return Err("La salida no refleja los cambios de RAM".into());
        }
    }
    Ok(())
}
fn selftest() -> Result<(), String> {
    hello_test()?;
    for a in [Arch::Arm64, Arch::X64] {
        for (kind, m, want) in [
            ("small", Mode::Resident, 42),
            ("long", Mode::Stream, 12),
            ("data", Mode::Data, 12),
        ] {
            let mut r = Ram::new(Config::default());
            let mut c = Cpu::new(a, m, demo(a, kind).to_vec())?;
            for _ in 0..100 {
                c.tick(&mut r)?;
                if c.halted {
                    break;
                }
            }
            if !c.halted || c.r[0] != want {
                return Err(format!("{} {}: resultado {}", a.name(), kind, c.r[0]));
            }
            if m == Mode::Data && (r.read(0, 64)? != 12 || c.r[2] != 12) {
                return Err("RAM LOAD/STORE incorrecto".into());
            }
            println!(
                "PASS {} {}: result={} RAM={:016X}",
                a.name(),
                m.name(),
                c.r[0],
                r.peek()
            )
        }
    }
    Ok(())
}

fn pipe(layout: BankLayout, mut input: impl Read, mut output: impl Write) -> std::io::Result<()> {
    if layout.transfer_bytes() == 0 {
        return Err(std::io::Error::other(
            "Bank too small for one arbitrary byte",
        ));
    }
    let mut ram = Ram::new(Config {
        layout,
        ..Config::default()
    });
    let mut buf = [0; zram::PAGE_SIZE];
    loop {
        let n = input.read(&mut buf[..layout.capacity()])?;
        if n == 0 {
            break;
        }
        let mut remaining = &buf[..n];
        while !remaining.is_empty() {
            let mut take = remaining.len();
            let result = match ram.write_image(remaining) {
                Err(e) if e == zram::FULL => {
                    // Incompressible input still round-trips in smaller chunks.
                    take = layout.transfer_bytes();
                    ram.write_image(&remaining[..take])
                }
                result => result,
            };
            result.map_err(std::io::Error::other)?;
            for start in (0..take).step_by(8) {
                let len = (take - start).min(8);
                let out = ram
                    .read_mem(start as u64, len)
                    .map_err(std::io::Error::other)?;
                output.write_all(&out.to_le_bytes()[..len])?;
            }
            remaining = &remaining[take..];
        }
    }
    output.flush()
}

fn layout_options(args: &[String]) -> Result<BankLayout, String> {
    let mut cells = memory::MAX_CELLS;
    let mut step = BankLayout::default().step();
    let mut zram = false;
    let mut options = args.iter();
    let invalid = "Choose 4–16 capacitors with --cells N";
    while let Some(flag) = options.next() {
        match flag.as_str() {
            "--cells" => cells = options.next().and_then(|n| n.parse().ok()).ok_or(invalid)?,
            "--max" => step = BankLayout::MIN_STEP,
            "--zram" => zram = true,
            _ => return Err(format!("Unknown option {flag}")),
        }
    }
    let mut layout = BankLayout::new(step, cells).ok_or(invalid)?;
    layout.zram = zram;
    Ok(layout)
}

fn command_line(args: &[String]) -> Result<(), String> {
    const USAGE: &str = "ram64-lab [pipe] [--cells 4..16] [--max] [--zram]\nram64-lab [test | --ports | --check | --probe PORT]";
    match args {
        [flag] if flag == "test" => selftest()?,
        [flag, options @ ..] if flag == "pipe" => {
            pipe(
                layout_options(options)?,
                std::io::stdin().lock(),
                std::io::stdout().lock(),
            )
            .map_err(|e| e.to_string())?;
        }
        [flag, ..] if matches!(flag.as_str(), "--cells" | "--zram" | "--max") => {
            panel::open(layout_options(args)?).map_err(|e| e.to_string())?;
        }
        [flag] if flag == "--ports" => {
            for port in device::ports() {
                println!("{port}")
            }
        }
        [flag] if flag == "--check" => println!("{}", programmer::program(None)?),
        [flag, port] if flag == "--probe" => {
            if !device::ports().contains(port) {
                return Err("Select a port from --ports".into());
            }
            let device = device::Device::connect(port)?;
            println!("{} on {port}", device.firmware);
        }
        [flag] if flag == "--help" => println!("{USAGE}"),
        _ => return Err(USAGE.into()),
    }
    Ok(())
}

fn main() {
    let args: Vec<_> = env::args()
        .skip(1)
        .filter(|a| !a.starts_with("-psn_"))
        .collect();
    #[cfg(windows)]
    if !args.is_empty() {
        use windows_sys::Win32::System::Console::{AttachConsole, ATTACH_PARENT_PROCESS};
        // A double-click opens only the GUI. CLI mode can reuse a parent's console.
        unsafe { AttachConsole(ATTACH_PARENT_PROCESS) };
    }
    let result = if args.is_empty() {
        panel::open(BankLayout::default()).map_err(|e| e.to_string())
    } else {
        command_line(&args)
    };
    if let Err(e) = result {
        #[cfg(windows)]
        if args.is_empty() {
            use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, MB_OK};
            let text: Vec<_> = format!("Could not open RAM64.\n\n{e}\0")
                .encode_utf16()
                .collect();
            // SAFETY: the UTF-16 strings are terminated and valid until the dialog closes.
            unsafe {
                MessageBoxW(
                    std::ptr::null_mut(),
                    text.as_ptr(),
                    windows_sys::w!("RAM64"),
                    MB_OK | MB_ICONERROR,
                );
            }
        }
        eprintln!("{e}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn all_demos() {
        selftest().unwrap()
    }
    #[test]
    fn pipe_handles_small_banks_and_incompressible_data() {
        for cells in ["3", "17", "invalid"] {
            assert!(layout_options(&["--cells".into(), cells.into()]).is_err());
        }
        let mut data = vec![0x11; 32];
        data.extend(0..=255);
        for cells in 4..=16 {
            for flags in ["", "--zram", "--max", "--max --zram"] {
                let mut args = vec!["--cells".to_owned(), cells.to_string()];
                args.extend(flags.split_whitespace().map(str::to_owned));
                let layout = layout_options(&args).unwrap();
                assert_eq!(
                    layout.total_bits(),
                    cells * if flags.contains("--max") { 6 } else { 4 }
                );
                let mut out = Vec::new();
                pipe(layout, data.as_slice(), &mut out).unwrap();
                assert_eq!(out, data);
            }
        }
    }
    #[test]
    fn physical_limit() {
        let mut r = Ram::new(Config::default());
        assert!(r.write_mem(1, 8, 0).is_err());
        assert!(r.read_mem(8, 1).is_err());
        assert_eq!(r.volts.len(), 16)
    }
    #[test]
    fn remap() {
        let mut r = Ram::new(Config::default());
        r.write(0, 64, 0x123456789abcdef0).unwrap();
        r.remap(4, 15, 3).unwrap();
        assert_eq!(r.read(0, 64).unwrap(), 0x123456789abcdef0)
    }
    #[test]
    fn resident_limit() {
        let mut cpu = Cpu::new(Arch::X64, Mode::Resident, vec![0; 9]).unwrap();
        let mut ram = Ram::new(Config::default());
        assert!(cpu.init(&mut ram).is_err());
        ram.configure(memory::BankLayout::new(29, 16).unwrap())
            .unwrap();
        cpu.init(&mut ram).unwrap()
    }
    #[test]
    fn loader_objects() {
        for a in [Arch::Arm64, Arch::X64] {
            let b = if a == Arch::Arm64 {
                include_bytes!("../programs/arm64_return42.o").as_slice()
            } else {
                include_bytes!("../programs/x86_64_return42.o").as_slice()
            };
            let (arch, code) = loader::load(b, host()).unwrap();
            assert_eq!(arch, a);
            assert_eq!(code, demo(a, "small"));
        }
    }
}
