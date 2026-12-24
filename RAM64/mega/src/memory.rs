use crate::zram;

pub const MIN_CELLS: usize = 4;
pub const MAX_CELLS: usize = 16;
// AVcc is nominal. Code 51 to 973 leaves headroom at both supply rails.
pub const MV_PER_COUNT: f32 = 5000.0 / 1024.0;
const LOW: u16 = 51;
const HIGH: u16 = 973;
pub const WRITE_TOLERANCE: u16 = 7;
pub const MAX_BANK_BITS: usize = MAX_CELLS * 6;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BankLayout {
    step: u16,
    cells: usize,
    pub zram: bool,
}

impl Default for BankLayout {
    fn default() -> Self {
        Self {
            step: 61,
            cells: MAX_CELLS,
            zram: false,
        }
    }
}

impl BankLayout {
    pub const MAX_STEP: u16 = HIGH - LOW;
    // Widest spacing for 64 centers. At this spacing writes must settle
    // within two counts and reads must be within six. Reject midpoints.
    pub const MIN_STEP: u16 = Self::MAX_STEP / 63;
    pub const LEGACY_MIN_STEP: u16 = 20;

    pub fn new(step: u16, cells: usize) -> Option<Self> {
        ((Self::MIN_STEP..=Self::MAX_STEP).contains(&step)
            && (MIN_CELLS..=MAX_CELLS).contains(&cells))
        .then_some(Self {
            step,
            cells,
            zram: false,
        })
    }
    pub fn step(self) -> u16 {
        self.step
    }
    pub fn cells(self) -> usize {
        self.cells
    }
    pub fn bits_per_cell(self) -> usize {
        (1 + Self::MAX_STEP / self.step).ilog2() as usize
    }
    pub fn levels(self) -> u16 {
        1 << self.bits_per_cell()
    }
    pub fn total_bits(self) -> usize {
        self.cells * self.bits_per_cell()
    }
    // Direct access uses whole bytes. Tests and compression also use the
    // final partial byte, with its unused high bits set to zero.
    pub fn physical_bytes(self) -> usize {
        self.total_bits() / 8
    }
    pub fn capacity(self) -> usize {
        if self.zram {
            zram::PAGE_SIZE
        } else {
            self.physical_bytes()
        }
    }
    pub fn transfer_bytes(self) -> usize {
        if self.zram {
            zram::transfer_bytes(self.total_bits())
        } else {
            self.physical_bytes()
        }
    }
    pub fn packed_len(self) -> usize {
        self.total_bits().div_ceil(8)
    }
    pub fn target(self, value: u16) -> u16 {
        debug_assert!(value < self.levels());
        LOW + self.step * value
    }
    pub fn decode(self, raw: u16) -> u16 {
        ((raw.clamp(LOW, HIGH) - LOW + self.step / 2) / self.step).min(self.levels() - 1)
    }
    pub fn tolerance(self) -> u16 {
        (self.step / 6).min(WRITE_TOLERANCE)
    }
    pub fn margin(self) -> u16 {
        ((self.step - 1) / 2).min(24)
    }

    pub fn bounds(self, addr: u64, len: usize) -> Result<usize, String> {
        let size = self.capacity();
        if addr >= size as u64 || !(1..=8).contains(&len) || addr as usize + len > size {
            return Err(format!("RAM · 0x{addr:X} + {len} B > {size} B"));
        }
        Ok(addr as usize)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Sample {
    pub layout: BankLayout,
    // Always in eighths of a native ADC count, even on legacy boards.
    pub eighths: Vec<u16>,
    pub scan_id: Option<u16>,
    // Number of weak pull-up gates issued since INIT. Older boards omit it.
    pub charge_pulses: Option<u32>,
}

// Pin order is the bit order, with A0 holding the least significant bits.
// The 96-bit maximum bank fits in a u128. This value is a single observation.
fn pack(layout: BankLayout, values: impl Iterator<Item = u16>) -> u128 {
    let mut word = 0u128;
    for (i, value) in values.enumerate() {
        word |= u128::from(value) << (i * layout.bits_per_cell());
    }
    word
}

impl Sample {
    pub fn adc(&self, pin: usize) -> f32 {
        self.eighths[pin] as f32 / 8.0
    }

    pub fn level(&self, pin: usize) -> u16 {
        self.layout.decode((self.eighths[pin] + 4) / 8)
    }

    fn word(&self) -> u128 {
        pack(self.layout, (0..self.eighths.len()).map(|i| self.level(i)))
    }

    pub fn packed(&self) -> Vec<u8> {
        self.word().to_le_bytes()[..self.layout.packed_len()].to_vec()
    }

    pub fn bytes(&self) -> Vec<u8> {
        self.word().to_le_bytes()[..self.layout.physical_bytes()].to_vec()
    }

    pub fn decompress(&self) -> Result<(zram::Page, usize), String> {
        zram::decode(self.word(), self.layout.total_bits())
    }

    pub fn check(&self, start: usize, data: &[u8]) -> Result<(), String> {
        let bytes = self.packed();
        for (offset, &want) in data.iter().enumerate() {
            let got = bytes[start + offset];
            if got != want {
                let bit = 8 * (start + offset) + (got ^ want).trailing_zeros() as usize;
                let pin = bit / self.layout.bits_per_cell();
                return Err(format!(
                    "A{pin} · byte {} · {want:02X} ≠ {got:02X} (ADC {})",
                    start + offset,
                    self.adc(pin)
                ));
            }
        }
        Ok(())
    }
}

pub trait Memory {
    fn layout(&self) -> BankLayout;
    fn configure(&mut self, layout: BankLayout) -> Result<(), String>;
    fn read_raw(&mut self, start: usize, len: usize) -> Result<u64, String>;
    fn write_raw(&mut self, start: usize, len: usize, value: u64) -> Result<(), String>;
    fn write_tail(&mut self, value: u8) -> Result<(), String>;
    fn sample(&mut self) -> Result<Sample, String>;
    fn idle(&mut self, _seconds: f64) {}
    fn off(&mut self) -> Result<(), String> {
        Ok(())
    }

    fn read_page(&mut self) -> Result<zram::Page, String> {
        self.sample()?.decompress().map(|(page, _)| page)
    }

    fn read_mem(&mut self, addr: u64, len: usize) -> Result<u64, String> {
        let start = self.layout().bounds(addr, len)?;
        if !self.layout().zram {
            return self.read_raw(start, len);
        }
        let page = self.read_page()?;
        let mut bytes = [0; 8];
        bytes[..len].copy_from_slice(&page[start..start + len]);
        Ok(u64::from_le_bytes(bytes))
    }

    fn write_mem(&mut self, addr: u64, len: usize, value: u64) -> Result<(), String> {
        let start = self.layout().bounds(addr, len)?;
        if !self.layout().zram {
            return self.write_raw(start, len, value);
        }
        let mut page = self.read_page()?;
        page[start..start + len].copy_from_slice(&value.to_le_bytes()[..len]);
        self.write_image(&page)
    }

    // Replace the full logical contents, zero-filling any unused addresses.
    fn write_image(&mut self, data: &[u8]) -> Result<(), String> {
        let layout = self.layout();
        if data.len() > layout.capacity() {
            return Err("Invalid image size".into());
        }
        if layout.zram {
            let mut page = [0; zram::PAGE_SIZE];
            page[..data.len()].copy_from_slice(data);
            let encoded = zram::encode(&page, layout.total_bits()).map_err(|_| zram::FULL)?;
            self.write_bank(&encoded.word.to_le_bytes()[..layout.packed_len()])
        } else {
            let mut bytes = vec![0; layout.packed_len()];
            bytes[..data.len()].copy_from_slice(data);
            self.write_bank(&bytes)
        }
    }

    // Physical path, also used for uncompressed level tests in zRAM mode.
    fn write_bank(&mut self, bytes: &[u8]) -> Result<(), String> {
        let layout = self.layout();
        if bytes.len() != layout.packed_len() {
            return Err("Invalid bank size".into());
        }
        let (whole, tail) = bytes.split_at(layout.physical_bytes());
        if let [value] = tail {
            if *value >> (layout.total_bits() % 8) != 0 {
                return Err("Invalid partial byte".into());
            }
        }
        for (i, part) in whole.chunks(8).enumerate() {
            let mut value = [0; 8];
            value[..part.len()].copy_from_slice(part);
            self.write_raw(8 * i, part.len(), u64::from_le_bytes(value))?;
        }
        if let [value] = tail {
            self.write_tail(*value)?;
        }
        Ok(())
    }
}

// Each pin visits all its binary levels and is read after a refresh opportunity.
pub fn sweep(memory: &mut dyn Memory, hardware: bool) -> Result<(), String> {
    let layout = memory.layout();
    for step in 0..layout.levels() {
        let word = pack(
            layout,
            (0..layout.cells()).map(|i| (i as u16 + step) % layout.levels()),
        );
        let bytes = &word.to_le_bytes()[..layout.packed_len()];
        memory.write_bank(bytes)?;
        if hardware {
            std::thread::sleep(std::time::Duration::from_millis(80));
        }
        memory.idle(0.08);
        memory.sample()?.check(0, bytes)?;
    }
    if layout.zram {
        memory.write_image(&[])?;
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::{hello, Arch, Config, Cpu, Mode, Ram};

    #[test]
    fn all_steps_have_separate_read_windows_and_fit_the_adc() {
        assert!(BankLayout::new(13, 16).is_none());
        assert!(BankLayout::new(923, 16).is_none());
        assert!(BankLayout::new(61, 3).is_none());
        assert!(BankLayout::new(61, 17).is_none());
        for step in 14..=922 {
            let s = BankLayout::new(step, 16).unwrap();
            let bits = match step {
                14 => 6,
                15..=29 => 5,
                30..=61 => 4,
                62..=131 => 3,
                132..=307 => 2,
                _ => 1,
            };
            assert_eq!(s.bits_per_cell(), bits);
            assert_eq!(s.capacity(), 2 * bits);
            for cells in 4..=16 {
                let layout = BankLayout::new(step, cells).unwrap();
                assert_eq!(layout.total_bits(), cells * bits);
                assert_eq!(layout.capacity(), cells * bits / 8);
            }
            assert!(s.tolerance() + 2 <= s.margin());
            for v in 0..s.levels() {
                let center = s.target(v);
                assert!((51..=973).contains(&center));
                for code in center - s.margin()..=center + s.margin() {
                    assert_eq!(s.decode(code), v);
                }
            }
        }
    }

    pub fn exercise_bank(bank: &mut dyn Memory) {
        let full = [14, 15, 19, 20, 29, 30, 61, 62, 131, 132, 307, 308, 922].map(|step| (step, 16));
        for (step, cells) in full.into_iter().chain([
            (61, 4),
            (14, 4),
            (14, 15),
            (20, 4),
            (29, 4),
            (20, 5),
            (62, 9),
            (132, 4),
            (922, 4),
            (29, 15),
        ]) {
            let s = BankLayout::new(step, cells).unwrap();
            let n = s.capacity();
            bank.configure(s).unwrap();
            let sample = bank.sample().unwrap();
            assert_eq!(sample.eighths.len(), cells);
            assert_eq!(sample.packed(), vec![0; s.packed_len()]);
            assert!(bank.read_mem(n as u64, 1).is_err());
            assert!(bank.write_mem(n.saturating_sub(1) as u64, 2, 0).is_err());
            sweep(bank, false).unwrap_or_else(|e| panic!("{step} counts: {e}"));
            if n == 0 {
                let mut cpu =
                    Cpu::new(Arch::Arm64, Mode::Stream, hello(Arch::Arm64).to_vec()).unwrap();
                assert!(cpu.init(bank).is_err());
                continue;
            }
            let mut packed = vec![0xff; n];
            if !s.total_bits().is_multiple_of(8) {
                packed.push((1 << (s.total_bits() % 8)) - 1);
            }
            bank.write_bank(&packed).unwrap();
            for i in 0..n {
                packed[i] = i as u8 * 23;
                bank.write_mem(i as u64, 1, packed[i] as u64).unwrap();
                assert_eq!(
                    bank.sample().unwrap().packed(),
                    packed,
                    "step {step} address {i}"
                );
            }
            for arch in [Arch::Arm64, Arch::X64] {
                let mut cpu = Cpu::new(arch, Mode::Stream, hello(arch).to_vec()).unwrap();
                for _ in 0..120 {
                    cpu.tick(bank).unwrap();
                    bank.idle(0.15);
                    if cpu.halted {
                        break;
                    }
                }
                assert!(cpu.halted);
                assert_eq!(cpu.output, b"Hola mundo\n");
            }
        }
    }

    #[test]
    fn simulator_capacity_and_sub_byte_boundaries() {
        exercise_bank(&mut Ram::new(Config::default()));
    }

    pub fn exercise_compression(bank: &mut dyn Memory) {
        // Four-cell 23-count setup. The mock Mega has a 940 ohm / 0.47 uF
        // branch on A2, which stores bits 10 through 14 of this page.
        let mut fast = BankLayout::new(23, 4).unwrap();
        fast.zram = true;
        bank.configure(fast).unwrap();
        sweep(bank, false).unwrap();
        let pattern: zram::Page = std::array::from_fn(|i| (i % 3 + 1) as u8);
        bank.write_image(&pattern).unwrap();
        bank.idle(0.15);
        assert_eq!(bank.read_page().unwrap(), pattern);

        let mut smallest = BankLayout::new(922, 4).unwrap();
        smallest.zram = true;
        bank.configure(smallest).unwrap();
        bank.write_image(&[1; 32]).unwrap();
        assert_eq!(bank.read_page().unwrap(), [1; 32]);

        let mut largest = BankLayout::new(14, 16).unwrap();
        largest.zram = true;
        bank.configure(largest).unwrap();
        bank.write_image(b"abcdefghij\xff").unwrap();
        assert_eq!(bank.read_mem(10, 1).unwrap(), 0xff);
        assert_eq!(bank.sample().unwrap().decompress().unwrap().1, 94);

        let layout = BankLayout {
            zram: true,
            ..BankLayout::default()
        };
        bank.configure(layout).unwrap();
        assert_eq!(bank.read_mem(24, 8).unwrap(), 0);
        assert!(bank.read_mem(25, 8).is_err());
        assert!(bank.write_mem(32, 1, 0).is_err());
        for i in 0..4 {
            bank.write_mem(8 * i, 8, i + 12).unwrap();
        }
        bank.idle(0.2);
        for i in 0..4 {
            assert_eq!(bank.read_mem(8 * i, 8).unwrap(), i + 12);
        }
        let sample = bank.sample().unwrap();
        assert_eq!(sample.decompress().unwrap().1, 47);
        assert_eq!(
            bank.write_mem(1, 8, 0xfedcba9876543210).unwrap_err(),
            zram::FULL
        );
        assert_eq!(bank.sample().unwrap().packed(), sample.packed());
        assert_eq!(bank.read_mem(24, 8).unwrap(), 15);

        // The last bit of this 25-bit sparse page is held by the fifth cell.
        let mut layout = BankLayout::new(20, 5).unwrap();
        layout.zram = true;
        bank.configure(layout).unwrap();
        bank.write_mem(8, 1, 1).unwrap();
        bank.write_mem(31, 1, 2).unwrap();
        let sample = bank.sample().unwrap();
        assert_eq!(sample.decompress().unwrap().1, 25);
        assert_eq!(sample.packed().last(), Some(&1));
        assert_eq!(bank.read_mem(31, 1).unwrap(), 2);

        let mut layout = BankLayout::new(61, 4).unwrap();
        layout.zram = true;
        bank.configure(layout).unwrap();
        let page = std::array::from_fn::<_, 32, _>(|i| (i % 3 + 1) as u8);
        bank.write_image(&page).unwrap();
        assert_eq!(bank.sample().unwrap().decompress().unwrap(), (page, 15));
        sweep(bank, false).unwrap();
        assert_eq!(bank.read_mem(0, 8).unwrap(), 0);
        for arch in [Arch::Arm64, Arch::X64] {
            for (code, mode) in [
                (crate::demo(arch, "data"), Mode::Data),
                (hello(arch), Mode::Stream),
            ] {
                bank.write_image(&[]).unwrap();
                let mut cpu = Cpu::new(arch, mode, code.to_vec()).unwrap();
                for _ in 0..150 {
                    cpu.tick(bank).unwrap();
                    if cpu.halted {
                        break;
                    }
                }
                assert!(cpu.halted);
                if mode == Mode::Data {
                    assert_eq!(cpu.r[2], 12);
                    assert_eq!(bank.read_mem(0, 8).unwrap(), 12);
                } else {
                    assert_eq!(cpu.output, b"Hola mundo\n");
                }
            }
        }
    }

    #[test]
    fn compressed_data_lives_in_the_capacitors() {
        let mut ram = Ram::new(Config::default());
        exercise_compression(&mut ram);
        ram.write_image(&[0xab; 32]).unwrap();
        let reads = ram.reads;
        assert_eq!(ram.read_mem(0, 1).unwrap(), 0xab);
        assert!(ram.reads >= reads + 4);
        ram.volts
            .fill(ram.cfg.layout.target(0) as f64 * 5.0 / 1024.);
        assert_eq!(ram.read_mem(0, 1).unwrap(), 0);
    }

    #[test]
    fn small_film_capacitors_settle_at_five_bits_per_cell() {
        let mut ram = Ram::new(Config {
            layout: BankLayout::new(23, 4).unwrap(),
            cap_uf: 0.47,
            ..Config::default()
        });
        sweep(&mut ram, false).unwrap();
    }
}
