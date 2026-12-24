use crate::memory::Memory;
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Arch {
    Arm64,
    X64,
}
impl Arch {
    pub fn name(self) -> &'static str {
        match self {
            Self::Arm64 => "arm64",
            Self::X64 => "x86_64",
        }
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Resident,
    Stream,
    Data,
}
impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Self::Resident => "resident",
            Self::Stream => "stream",
            Self::Data => "data",
        }
    }
}
pub struct Cpu {
    pub arch: Arch,
    pub mode: Mode,
    pub rom: Vec<u8>,
    pub pc: usize,
    pub r: [u64; 32],
    pub halted: bool,
    // Instruction bytes already read from the bank during this fetch.
    fetched: usize,
    instruction: [u8; 8],
    staged: usize,
    pub executed: u64,
    pub last: String,
    pub loaded: bool,
    pub trace: Vec<String>,
    pub output: Vec<u8>,
    pending_output: Option<(usize, usize)>,
}
impl Cpu {
    pub fn new(arch: Arch, mode: Mode, rom: Vec<u8>) -> Result<Self, String> {
        if rom.is_empty() {
            return Err("Programa vacío".into());
        }
        if arch == Arch::Arm64 && !rom.len().is_multiple_of(4) {
            return Err("ARM64 requiere instrucciones de 4 bytes".into());
        }
        Ok(Self {
            arch,
            mode,
            rom,
            pc: 0,
            r: [0; 32],
            halted: false,
            fetched: 0,
            instruction: [0; 8],
            staged: 0,
            executed: 0,
            last: "Preparado".into(),
            loaded: false,
            trace: vec![],
            output: vec![],
            pending_output: None,
        })
    }
    pub fn log(&mut self, s: String) {
        self.last = s.clone();
        self.trace.push(s);
        if self.trace.len() > 48 {
            self.trace.remove(0);
        }
    }
    pub fn init(&mut self, ram: &mut dyn Memory) -> Result<(), String> {
        let capacity = ram.layout().capacity();
        if capacity == 0 || (self.mode == Mode::Stream && ram.layout().transfer_bytes() == 0) {
            return Err("Programs need at least 1 B / Se requiere al menos 1 B".into());
        }
        if self.mode == Mode::Resident {
            if self.rom.len() > capacity {
                return Err(format!("ROM {} B > RAM {capacity} B", self.rom.len()));
            }
            ram.write_image(&self.rom)?;
        }
        self.loaded = true;
        self.log(format!(
            "LOAD {} bytes · {}",
            self.rom.len(),
            self.mode.name()
        ));
        Ok(())
    }
    pub fn tick(&mut self, ram: &mut dyn Memory) -> Result<(), String> {
        if self.halted {
            return Ok(());
        }
        if let Some((offset, total)) = self.pending_output.take() {
            let n = (total - offset).min(ram.layout().transfer_bytes());
            let data = ram.read_mem(0, n)?.to_le_bytes();
            self.output.extend_from_slice(&data[..n]);
            if offset + n < total {
                self.stage_output(ram, offset + n, total)?;
            }
            self.log(format!("OUTPUT · ADC → {} B", n));
            return Ok(());
        }
        if !self.loaded {
            self.init(ram)?;
            return Ok(());
        }
        if self.executed >= 100000 {
            return Err("Límite de 100000 instrucciones".into());
        }
        if self.pc >= self.rom.len() {
            return Err(format!("PC 0x{:X} fuera de código", self.pc));
        }
        let len = match self.arch {
            Arch::Arm64 => 4,
            Arch::X64 => 8,
        }
        .min(self.rom.len() - self.pc);
        let bytes = match self.mode {
            Mode::Resident => ram.read_mem(self.pc as u64, len)?.to_le_bytes(),
            Mode::Stream => {
                if self.staged > 0 {
                    let data = ram.read_mem(0, self.staged)?.to_le_bytes();
                    self.instruction[self.fetched..self.fetched + self.staged]
                        .copy_from_slice(&data[..self.staged]);
                    self.fetched += self.staged;
                    self.staged = 0;
                }
                if self.fetched < len {
                    let start = self.pc + self.fetched;
                    let n = (len - self.fetched).min(ram.layout().transfer_bytes());
                    let mut b = [0; 8];
                    b[..n].copy_from_slice(&self.rom[start..start + n]);
                    ram.write_mem(
                        0,
                        ram.layout().transfer_bytes().min(8),
                        u64::from_le_bytes(b),
                    )?;
                    self.staged = n;
                    self.log(format!("STAGE PC=0x{start:04X} · {n} B → RAM"));
                    return Ok(());
                }
                self.fetched = 0;
                std::mem::take(&mut self.instruction)
            }
            Mode::Data => {
                let mut b = [0; 8];
                b[..len].copy_from_slice(&self.rom[self.pc..self.pc + len]);
                b
            }
        };
        let pc = self.pc;
        let text = match self.arch {
            Arch::Arm64 => {
                if len < 4 {
                    return Err("Instrucción ARM64 incompleta".into());
                }
                let op = u32::from_le_bytes(bytes[..4].try_into().unwrap());
                self.arm(op, ram)?
            }
            Arch::X64 => self.x64(&bytes[..len], ram)?,
        };
        self.executed += 1;
        self.log(format!(
            "EXEC {:04X} · {} · r0/rax=0x{:016X}",
            pc, text, self.r[0]
        ));
        Ok(())
    }
    // Virtual console ABI: r0=low32, r2=high32, r1=length (1..8).
    // The trap stages data in physical RAM. A separate tick reads it back through ADC.
    fn console(&mut self, ram: &mut dyn Memory) -> Result<String, String> {
        let n = usize::try_from(self.r[1]).map_err(|_| "Longitud de salida inválida")?;
        if !(1..=8).contains(&n) {
            return Err("Salida: longitud debe ser 1..8 bytes".into());
        }
        if self.output.len() + n > 65536 {
            return Err("Límite de salida: 64 KiB".into());
        }
        self.stage_output(ram, 0, n)?;
        Ok(format!(
            "OUTPUT: {} B → RAM",
            n.min(ram.layout().transfer_bytes())
        ))
    }
    fn stage_output(
        &mut self,
        ram: &mut dyn Memory,
        offset: usize,
        total: usize,
    ) -> Result<(), String> {
        let word = (self.r[0] & 0xffffffff) | ((self.r[2] & 0xffffffff) << 32);
        ram.write_mem(
            0,
            ram.layout().transfer_bytes().min(8),
            word >> (8 * offset),
        )?;
        self.pending_output = Some((offset, total));
        Ok(())
    }
    fn aget(&self, r: usize, sp: bool) -> u64 {
        if r == 31 && !sp {
            0
        } else {
            self.r[r]
        }
    }
    fn aset(&mut self, r: usize, v: u64, sp: bool, sf: bool) {
        if r != 31 || sp {
            self.r[r] = if sf { v } else { v as u32 as u64 }
        }
    }
    fn branch(&mut self, delta: i64) -> Result<(), String> {
        let p = self.pc as i128 + delta as i128;
        if p < 0 || p >= self.rom.len() as i128 || p % 4 != 0 {
            return Err("Salto ARM64 fuera del programa".into());
        }
        self.pc = p as usize;
        Ok(())
    }
    fn arm(&mut self, w: u32, ram: &mut dyn Memory) -> Result<String, String> {
        let sf = w >> 31 != 0;
        let rd = (w & 31) as usize;
        let rn = ((w >> 5) & 31) as usize;
        let rm = ((w >> 16) & 31) as usize;
        let mut next = true;
        let text = if w == 0xd65f03c0 {
            self.halted = true;
            "RET".into()
        } else if w == 0xd4000c81 {
            self.console(ram)?
        } else if w == 0xd503201f {
            "NOP".into()
        } else if w & 0x7f800000 == 0x52800000 || w & 0x7f800000 == 0x72800000 {
            let sh = ((w >> 21) & 3) * 16;
            if !sf && sh >= 32 {
                return Err("MOV inválido".into());
            }
            let imm = ((w >> 5) & 0xffff) as u64;
            let keep = w & 0x7f800000 == 0x72800000;
            let v = if keep {
                (self.aget(rd, false) & !(0xffffu64 << sh)) | (imm << sh)
            } else {
                imm << sh
            };
            self.aset(rd, v, false, sf);
            format!(
                "{} x{}, #{:#x}, LSL {}",
                if keep { "MOVK" } else { "MOVZ" },
                rd,
                imm,
                sh
            )
        } else if w & 0x3f800000 == 0x11000000 {
            let sub = w & (1 << 30) != 0;
            let imm = (((w >> 10) & 0xfff) as u64) << if w & (1 << 22) != 0 { 12 } else { 0 };
            let a = self.aget(rn, true);
            self.aset(
                rd,
                if sub {
                    a.wrapping_sub(imm)
                } else {
                    a.wrapping_add(imm)
                },
                true,
                sf,
            );
            format!(
                "{} x{}, x{}, #{}",
                if sub { "SUB" } else { "ADD" },
                rd,
                rn,
                imm
            )
        } else if w & 0x3fe0fc00 == 0x0b000000 {
            let sub = w & (1 << 30) != 0;
            let a = self.aget(rn, false);
            let b = self.aget(rm, false);
            self.aset(
                rd,
                if sub {
                    a.wrapping_sub(b)
                } else {
                    a.wrapping_add(b)
                },
                false,
                sf,
            );
            format!(
                "{} x{}, x{}, x{}",
                if sub { "SUB" } else { "ADD" },
                rd,
                rn,
                rm
            )
        } else if w & 0x7fe0ffe0 == 0x2a0003e0 {
            let v = self.aget(rm, false);
            self.aset(rd, v, false, sf);
            format!("MOV x{}, x{}", rd, rm)
        } else if w & 0xffc00000 == 0xf9000000
            || w & 0xffc00000 == 0xf9400000
            || w & 0xffc00000 == 0xb9000000
            || w & 0xffc00000 == 0xb9400000
        {
            let n = if w >> 30 == 3 { 8 } else { 4 };
            let addr = self
                .aget(rn, true)
                .checked_add((((w >> 10) & 0xfff) as u64) * n as u64)
                .ok_or("Dirección desbordada")?;
            let load = w & (1 << 22) != 0;
            if load {
                let v = ram.read_mem(addr, n)?;
                self.aset(rd, v, false, n == 8)
            } else {
                ram.write_mem(addr, n, self.aget(rd, false))?
            }
            format!(
                "{} {}, [0x{:X}] ({} bytes)",
                if load { "LDR" } else { "STR" },
                rd,
                addr,
                n
            )
        } else if w & 0xfc000000 == 0x14000000 {
            let d = (((w & 0x03ffffff) as i32) << 6 >> 4) as i64;
            self.branch(d)?;
            next = false;
            format!("B 0x{:X}", self.pc)
        } else if w & 0x7e000000 == 0x34000000 {
            let nonzero = w & (1 << 24) != 0;
            let a = self.aget(rd, false);
            let a = if sf { a } else { a as u32 as u64 };
            let take = (a != 0) == nonzero;
            if take {
                let d = ((((w >> 5) & 0x7ffff) as i32) << 13 >> 11) as i64;
                self.branch(d)?;
                next = false;
            }
            format!(
                "CB{} x{} · {}",
                if nonzero { "NZ" } else { "Z" },
                rd,
                if take { "taken" } else { "not taken" }
            )
        } else {
            return Err(format!(
                "ARM64 opcode no implementado: {:08X} @ {:X}",
                w, self.pc
            ));
        };
        if next && !self.halted {
            self.pc += 4
        }
        Ok(text)
    }
    fn x64(&mut self, b: &[u8], ram: &mut dyn Memory) -> Result<String, String> {
        let mut i = 0;
        let mut rex = 0u8;
        if b.first().is_some_and(|x| *x & 0xf0 == 0x40) {
            rex = b[0];
            i += 1
        }
        let op = *b.get(i).ok_or("Opcode incompleto")?;
        i += 1;
        let wide = rex & 8 != 0;
        let n = if wide { 8 } else { 4 };
        let regext = if rex & 4 != 0 { 8 } else { 0 };
        let rmext = if rex & 1 != 0 { 8 } else { 0 };
        let mut jump: Option<i64> = None;
        let text;
        if op == 0xc3 && rex == 0 {
            self.halted = true;
            text = "RET".into()
        } else if op == 0x0f && rex == 0 && take(b, &mut i, 1)?[0] == 0x05 {
            text = self.console(ram)?
        } else if op == 0x90 && rex == 0 {
            text = "NOP".into()
        } else if (0xb8..=0xbf).contains(&op) && !wide {
            let r = (op - 0xb8) as usize + rmext;
            let v = u32::from_le_bytes(take(b, &mut i, 4)?.try_into().unwrap()) as u64;
            self.r[r] = v;
            text = format!("MOV r{}, #{}", r, v)
        } else if op == 0x05 || op == 0x2d || op == 0x35 {
            let imm = u32::from_le_bytes(take(b, &mut i, 4)?.try_into().unwrap());
            let v = if wide {
                imm as i32 as i64 as u64
            } else {
                imm as u64
            };
            let a = self.r[0];
            let z = match op {
                0x05 => a.wrapping_add(v),
                0x2d => a.wrapping_sub(v),
                _ => a ^ v,
            };
            self.r[0] = if wide { z } else { z as u32 as u64 };
            text = format!(
                "{} rax, #{}",
                if op == 5 {
                    "ADD"
                } else if op == 0x2d {
                    "SUB"
                } else {
                    "XOR"
                },
                v
            )
        } else if [
            0x83, 0x81, 0xc7, 0x89, 0x8b, 0x01, 0x03, 0x29, 0x2b, 0x31, 0x33,
        ]
        .contains(&op)
        {
            let m = take(b, &mut i, 1)?[0];
            let mode = m >> 6;
            let group = (m >> 3) & 7;
            let rr = group as usize + regext;
            let rm = (m & 7) as usize + rmext;
            let mut addr = 0u64;
            if mode != 3 {
                if m & 7 == 4 || mode == 0 && m & 7 == 5 {
                    return Err("SIB/RIP-relative no implementado".into());
                }
                addr = self.r[rm];
                if mode == 1 {
                    addr = addr.wrapping_add(take(b, &mut i, 1)?[0] as i8 as i64 as u64)
                } else if mode == 2 {
                    addr = addr
                        .wrapping_add(i32::from_le_bytes(take(b, &mut i, 4)?.try_into().unwrap())
                            as i64 as u64)
                }
            }
            if op == 0x89 || op == 0x8b {
                if op == 0x89 {
                    let v = self.r[rr];
                    if mode == 3 {
                        self.r[rm] = trunc(v, wide)
                    } else {
                        ram.write_mem(addr, n, v)?
                    }
                } else {
                    let v = if mode == 3 {
                        self.r[rm]
                    } else {
                        ram.read_mem(addr, n)?
                    };
                    self.r[rr] = trunc(v, wide)
                }
                text = format!(
                    "MOV {}{}",
                    if mode == 3 {
                        "reg-reg"
                    } else if op == 0x89 {
                        "STORE "
                    } else {
                        "LOAD "
                    },
                    if mode == 3 {
                        String::new()
                    } else {
                        format!("[0x{:X}]", addr)
                    }
                )
            } else if op == 0xc7 {
                if group != 0 {
                    return Err("C7 inválido".into());
                }
                let v = i32::from_le_bytes(take(b, &mut i, 4)?.try_into().unwrap()) as i64 as u64;
                if mode == 3 {
                    self.r[rm] = trunc(v, wide)
                } else {
                    ram.write_mem(addr, n, v)?
                }
                text = format!("MOV imm 0x{:X}", v)
            } else if op == 0x83 || op == 0x81 {
                if mode != 3 {
                    return Err("ALU sobre memoria no implementada".into());
                }
                let v = if op == 0x83 {
                    take(b, &mut i, 1)?[0] as i8 as i64 as u64
                } else {
                    i32::from_le_bytes(take(b, &mut i, 4)?.try_into().unwrap()) as i64 as u64
                };
                let a = self.r[rm];
                let z = match group {
                    0 => a.wrapping_add(v),
                    5 => a.wrapping_sub(v),
                    6 => a ^ v,
                    _ => return Err("Grupo ALU no soportado".into()),
                };
                self.r[rm] = trunc(z, wide);
                text = format!(
                    "{} r{}, #{}",
                    match group {
                        0 => "ADD",
                        5 => "SUB",
                        _ => "XOR",
                    },
                    rm,
                    v
                )
            } else {
                if mode != 3 {
                    return Err("ALU sobre memoria no implementada".into());
                }
                let (dst, src) = if [0x01, 0x29, 0x31].contains(&op) {
                    (rm, rr)
                } else {
                    (rr, rm)
                };
                let a = self.r[dst];
                let z = self.r[src];
                self.r[dst] = trunc(
                    if op == 0x01 || op == 0x03 {
                        a.wrapping_add(z)
                    } else if op == 0x29 || op == 0x2b {
                        a.wrapping_sub(z)
                    } else {
                        a ^ z
                    },
                    wide,
                );
                text = format!(
                    "{} r{}, r{}",
                    if op == 0x01 || op == 0x03 {
                        "ADD"
                    } else if op == 0x29 || op == 0x2b {
                        "SUB"
                    } else {
                        "XOR"
                    },
                    dst,
                    src
                )
            }
        } else if op == 0xeb || op == 0xe9 {
            let d = if op == 0xeb {
                take(b, &mut i, 1)?[0] as i8 as i64
            } else {
                i32::from_le_bytes(take(b, &mut i, 4)?.try_into().unwrap()) as i64
            };
            jump = Some(d);
            text = format!("JMP {:+}", d)
        } else {
            return Err(format!(
                "x86-64 opcode no implementado: {:02X} @ {:X}",
                op, self.pc
            ));
        };
        if !self.halted {
            let p = self.pc as i128 + i as i128 + jump.unwrap_or(0) as i128;
            if p < 0 || p > self.rom.len() as i128 {
                return Err("PC x86-64 fuera de programa".into());
            }
            self.pc = p as usize;
        }
        Ok(text)
    }
}
fn trunc(x: u64, wide: bool) -> u64 {
    if wide {
        x
    } else {
        x as u32 as u64
    }
}
fn take<'a>(b: &'a [u8], i: &mut usize, n: usize) -> Result<&'a [u8], String> {
    let s = b.get(*i..*i + n).ok_or("Instrucción truncada o >8 bytes")?;
    *i += n;
    Ok(s)
}
