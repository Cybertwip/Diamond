use super::*;
use std::io::Read;

pub struct Program {
    pub name: String,
    pub arch: Arch,
    pub mode: Mode,
    pub bytes: Vec<u8>,
}

impl Program {
    pub fn preset(name: &str, arch: Arch) -> Self {
        let (mode, bytes) = match name {
            "Return 42" => (Mode::Resident, demo(arch, "small")),
            "5 + 7" => (Mode::Stream, demo(arch, "long")),
            "Load / Store" => (Mode::Data, demo(arch, "data")),
            _ => (Mode::Stream, hello(arch)),
        };
        Self {
            name: name.into(),
            arch,
            mode,
            bytes: bytes.to_vec(),
        }
    }

    pub fn from_path(path: &std::path::Path) -> Result<Self, String> {
        let name = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .into_owned();
        let raw = if name.starts_with("arm64") {
            Arch::Arm64
        } else if name.starts_with("x86_64") {
            Arch::X64
        } else {
            host()
        };
        let mut data = Vec::new();
        let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
        if !file.metadata().map_err(|e| e.to_string())?.is_file() {
            return Err("Select a file".into());
        }
        file.take(1_048_577)
            .read_to_end(&mut data)
            .map_err(|e| e.to_string())?;
        if data.len() > 1_048_576 {
            return Err("File > 1 MiB".into());
        }
        let (arch, bytes) = loader::load(&data, raw)?;
        if bytes.len() > 65536 {
            return Err("ROM > 64 KiB".into());
        }
        let program = Self {
            name,
            arch,
            mode: Mode::Stream,
            bytes,
        };
        program.cpu()?;
        Ok(program)
    }

    pub fn required_bytes(&self) -> usize {
        match self.mode {
            Mode::Resident => self.bytes.len(),
            Mode::Data => 8, // the built-in demo stores a 64-bit register
            Mode::Stream => 1,
        }
    }

    pub fn fits(&self, layout: BankLayout) -> bool {
        if self.required_bytes() > layout.capacity() {
            return false;
        }
        if layout.zram && self.mode == Mode::Resident {
            let mut page = [0; crate::zram::PAGE_SIZE];
            page[..self.bytes.len()].copy_from_slice(&self.bytes);
            return crate::zram::encode(&page, layout.total_bits()).is_ok();
        }
        layout.transfer_bytes() > 0
    }

    pub fn cpu(&self) -> Result<Box<Cpu>, String> {
        Cpu::new(self.arch, self.mode, self.bytes.clone()).map(Box::new)
    }
}
