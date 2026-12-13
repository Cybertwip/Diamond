// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Whole-card erase on the exclusively claimed removable SD file descriptor.
use super::*;

const SECTOR: u64 = 512;
const BATCH: u64 = 32 << 20;

// linux/uapi/linux/mmc/ioctl.h. The explicit pad keeps the data pointer in
// the same position in the armhf and 64-bit Linux ABIs.
#[repr(C)]
#[derive(Default)]
struct MmcCommand {
    write_flag: i32,
    is_acmd: i32,
    opcode: u32,
    arg: u32,
    response: [u32; 4],
    flags: u32,
    blksz: u32,
    blocks: u32,
    postsleep_min_us: u32,
    postsleep_max_us: u32,
    data_timeout_ns: u32,
    cmd_timeout_ms: u32,
    pad: u32,
    data_ptr: u64,
}
const _: () = assert!(std::mem::size_of::<MmcCommand>() == 72);

struct NativeErase {
    block_addressed: bool,
    erase_group: u64,
    batch: u64,
    erased_byte: u8,
}

impl NativeErase {
    fn from_card(disk: &Path) -> Option<Self> {
        let device = disk.join("device");
        let csd = fs::read_to_string(device.join("csd")).ok()?;
        let scr = fs::read_to_string(device.join("scr")).ok()?;
        let csd = u128::from_str_radix(csd.trim(), 16).ok()?;
        let scr = u64::from_str_radix(scr.trim(), 16).ok()?;
        if (csd >> 84) & (1 << 5) == 0 { return None; } // CCC_ERASE
        let block_addressed = match csd >> 126 {
            0 => false, // SDSC takes byte addresses
            1 => true,  // SDHC and SDXC take sector addresses
            _ => return None,
        };
        let read_size = |key| fs::read_to_string(device.join(key)).ok()?.trim().parse::<u64>().ok();
        let erase_group = read_size("erase_size")?;
        if erase_group == 0 || erase_group % SECTOR != 0 { return None; }
        let preferred = read_size("preferred_erase_size").unwrap_or(erase_group);
        let unit = if preferred > 0 && preferred % erase_group == 0 { preferred } else { erase_group };
        Some(Self { block_addressed, erase_group, batch: (BATCH / unit).max(1) * unit,
            erased_byte: if scr & (1 << 55) == 0 { 0 } else { 0xff } })
    }

    fn range(&self, file: &fs::File, start: u64, len: u64) -> io::Result<()> {
        let address = |offset| u32::try_from(if self.block_addressed { offset / SECTOR } else { offset })
            .map_err(|_| io::Error::other("SD erase address out of range"));
        let first = address(start)?;
        let last = address(start + len - SECTOR)?;
        // Check each R1 response before sending the next command. CMD38 with
        // argument zero is ERASE. DISCARD would leave future reads unspecified.
        for (opcode, arg) in [(32, first), (33, last), (38, 0)] {
            let mut cmd = MmcCommand { opcode, arg, flags: if opcode == 38 { 0x1d } else { 0x15 },
                cmd_timeout_ms: 120_000, ..Default::default() };
            // MMC_IOC_CMD. Linux handles the R1b busy wait for CMD38.
            if unsafe { ioctl(file.as_raw_fd(), 0xc048b300u32 as c_ulong, &mut cmd) } != 0 {
                return Err(io::Error::last_os_error());
            }
            if cmd.response[0] & 0xfff9a008 != 0 {
                return Err(io::Error::other("Card rejected SD erase command"));
            }
        }
        // Raw commands bypass the block cache. Drop old pages before reading
        // check sectors or allowing the formatter to observe the new contents.
        flush_block_cache(file)?;
        let mut sector = [0; SECTOR as usize];
        for offset in [start, start + len - SECTOR] {
            file.read_exact_at(&mut sector, offset)?;
            if sector.iter().any(|&byte| byte != self.erased_byte) {
                return Err(io::Error::other("Card erase readback mismatch"));
            }
        }
        Ok(())
    }
}

fn flush_block_cache(file: &fs::File) -> io::Result<()> {
    if unsafe { ioctl(file.as_raw_fd(), 0x1261 as c_ulong, 0) } != 0 { // BLKFLSBUF
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

pub(super) fn erase(file: &fs::File, disk: &Path, bytes: u64) -> io::Result<()> {
    let mut native = NativeErase::from_card(disk);
    if native.is_some() { flush_block_cache(file)?; }
    let mut offset = 0u64;
    let mut last_percent = None;
    while offset < bytes {
        check_power_transition()?;
        let percent = offset * 100 / bytes;
        if last_percent != Some(percent) {
            let _ = fs::write(layout::SD_ERASE_PERCENT, percent.to_string());
            last_percent = Some(percent);
        }
        let remaining = bytes - offset;
        if let Some(card) = &native {
            let length = remaining.min(card.batch) / card.erase_group * card.erase_group;
            if length > 0 {
                match card.range(file, offset, length) {
                    Ok(()) => { offset += length; continue; }
                    Err(error) => eprintln!("Diamond: SD erase at {offset}: {error}; using block zero-fill"),
                }
            }
            native = None;
        }
        let range = [offset, remaining.min(BATCH)];
        // BLKZEROOUT can offload to the device. Otherwise Linux submits bios
        // backed by its zero page, avoiding userspace copies and dirty cache.
        if unsafe { ioctl(file.as_raw_fd(), 0x127f as c_ulong, range.as_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        offset += range[1];
    }
    file.sync_all()
}
