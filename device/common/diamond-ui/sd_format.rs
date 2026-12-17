// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! The card owner selects the external disk. The UI only echoes an insertion
//! token. Never accept a device path from a touch event or a request file.
use std::{
    fs::{self, File, OpenOptions},
    hash::{DefaultHasher, Hash, Hasher},
    io::{self, Read},
    os::{
        fd::AsRawFd,
        raw::{c_int, c_ulong},
        unix::fs::{FileExt, FileTypeExt, MetadataExt, OpenOptionsExt},
    },
    path::{Path, PathBuf},
    process::Command,
};

extern "C" {
    fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int;
}

const NOFOLLOW: i32 = if cfg!(target_arch = "arm") {
    0x8000
} else {
    0x20000
};
const OFFER: &str = "/run/diamond-sd-offer";
const REQUEST: &str = "/run/diamond-sd-initialize";

fn invalid() -> io::Error {
    io::Error::other("SD card changed or not eligible for initialization")
}

fn text(path: &Path) -> io::Result<String> {
    Ok(fs::read_to_string(path)?.trim().to_owned())
}

fn number(path: &Path) -> io::Result<u64> {
    text(path)?.parse().map_err(|_| invalid())
}

fn identify(path: &Path, file: &File) -> io::Result<(PathBuf, String, u64)> {
    let name = path
        .file_name()
        .and_then(|v| v.to_str())
        .ok_or_else(invalid)?;
    let index = name
        .strip_prefix("mmcblk")
        .and_then(|v| v.parse::<u8>().ok())
        .ok_or_else(invalid)?;
    let sys = Path::new("/sys/class/block").join(name);
    let device = sys.join("device").canonicalize()?;
    let cid = text(&device.join("cid"))?;
    let sectors = number(&sys.join("size"))?;
    let meta = file.metadata()?;
    let dev = meta.rdev();
    let sequence = match text(&sys.join("diskseq")) {
        Ok(seq) => seq.parse::<u64>().map_err(|_| invalid())?,
        Err(e) if e.kind() == io::ErrorKind::NotFound => 0,
        Err(e) => return Err(e),
    };
    let slot = if super::ACTIONS_USB {
        device.parent() == Some(Path::new("/sys/devices/platform/asoc-mmc0.0/mmc_host/mmc0"))
    } else {
        index == 1 && sequence != 0
    };
    if !slot
        || !matches!(
            path.parent().and_then(Path::to_str),
            Some("/dev" | "/dev/block")
        )
        || !meta.file_type().is_block_device()
        || dev >> 8 != 179
        || text(&sys.join("dev"))? != format!("179:{}", dev & 255)
        || text(&device.join("type"))? != "SD"
        || text(&sys.join("ro"))? != "0"
        || cid.len() != 32
        || !cid.bytes().all(|b| b.is_ascii_hexdigit())
        || !(262144..=0xffff_ffff).contains(&sectors)
        || sys.join("partition").exists()
    {
        return Err(invalid());
    }
    Ok((sys, format!("{name}-{cid}-{sequence}"), sectors))
}

fn ext_magic(file: &File, sector: u64) -> io::Result<bool> {
    let mut magic = [0; 2];
    file.read_exact_at(
        &mut magic,
        sector
            .checked_mul(512)
            .and_then(|v| v.checked_add(1080))
            .ok_or_else(invalid)?,
    )?;
    Ok(magic == [0x53, 0xef])
}

// A damaged or unsupported ext filesystem is a repair case. Never turn
// mount failure, a missing public image, or a pending journal into consent.
fn kind(file: &File, starts: &[u64]) -> io::Result<&'static str> {
    let mut result = "Other";
    for &start in std::iter::once(&0).chain(starts) {
        if ext_magic(file, start)? {
            return Err(invalid());
        }
        let mut boot = [0; 512];
        file.read_exact_at(&mut boot, start * 512)?;
        if &boot[3..11] == b"EXFAT   " {
            result = "exFAT";
        } else if &boot[82..90] == b"FAT32   " {
            result = "FAT32";
        } else if &boot[54..57] == b"FAT" {
            result = "FAT";
        } else if &boot[3..11] == b"NTFS    " {
            result = "NTFS";
        } else if start == 0 && starts.is_empty() && boot.iter().all(|&b| b == 0) {
            result = "Blank";
        } else if start == 0
            && starts.is_empty()
            && boot[510..] == [0x55, 0xaa]
            && boot[446..510].iter().any(|&b| b != 0)
        {
            // Avoid offering a wipe before the partition scan completes.
            return Err(invalid());
        }
    }
    Ok(result)
}

fn partition_starts(sys: &Path, sectors: u64) -> io::Result<Vec<u64>> {
    let mut offsets = Vec::new();
    for entry in fs::read_dir(sys)? {
        let entry = entry?;
        if !entry.file_type()?.is_dir() {
            continue;
        }
        let p = entry.path();
        if p.join("partition").try_exists()? {
            let start = number(&p.join("start"))?;
            if start == 0 || start >= sectors - 3 {
                return Err(invalid());
            }
            offsets.push(start);
        }
    }
    offsets.sort_unstable();
    Ok(offsets)
}

#[derive(PartialEq)]
struct Candidate {
    description: String,
    partitioned: bool,
}

fn candidate(path: &Path, file: &File) -> io::Result<Candidate> {
    let (sys, id, sectors) = identify(path, file)?;
    let offsets = partition_starts(&sys, sectors)?;
    let format = kind(file, &offsets)?;
    if identify(path, file)? != (sys, id.clone(), sectors) {
        return Err(invalid());
    }
    let mut layout = DefaultHasher::new();
    offsets.hash(&mut layout);
    Ok(Candidate {
        description: format!("{sectors} {format} {id}-{:016x}", layout.finish()),
        partitioned: !offsets.is_empty(),
    })
}

fn tools() -> &'static str {
    if super::ACTIONS_USB {
        "/opt/diamond/bin/sd"
    } else {
        "/opt/diamond/drivers/usr/bin/sd"
    }
}

fn formatter() -> Command {
    let dir = tools();
    let mut cmd = Command::new(format!("{dir}/ld-linux-armhf.so.3"));
    cmd.args(["--library-path", dir, &format!("{dir}/mke2fs")])
        .env("MKE2FS_CONFIG", format!("{dir}/mke2fs.conf"));
    cmd
}

pub(super) fn offer(path: &Path) -> io::Result<()> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(NOFOLLOW)
        .open(path)?;
    let description = candidate(path, &file)?.description;
    let mut nonce = [0u8; 16];
    File::open("/dev/urandom")?.read_exact(&mut nonce)?;
    println!("{:032x} {description}", u128::from_le_bytes(nonce));
    Ok(())
}

// LOOP_SET_FD is supported on both the legacy and mainline kernels. Use a
// free loop above loop0 so mke2fs only sees the disk we already hold open.
struct Claim {
    file: File,
    path: PathBuf,
}
impl Drop for Claim {
    fn drop(&mut self) {
        unsafe {
            ioctl(self.file.as_raw_fd(), 0x4c01, 0);
        }
    }
}
fn attach(card: &File) -> io::Result<Claim> {
    for i in 1..32 {
        for dir in ["/dev", "/dev/block"] {
            let path = Path::new(dir).join(format!("loop{i}"));
            let Ok(file) = OpenOptions::new()
                .read(true)
                .write(true)
                .custom_flags(NOFOLLOW)
                .open(&path)
            else {
                continue;
            };
            let meta = file.metadata()?;
            if !meta.file_type().is_block_device() || meta.rdev() != 7 * 256 + i {
                continue;
            }
            if unsafe { ioctl(file.as_raw_fd(), 0x4c00, card.as_raw_fd()) } == 0 {
                return Ok(Claim { file, path });
            }
        }
    }
    Err(io::Error::other("No available SD setup loop"))
}

fn confirmed(offer: &str, request: &str, description: &str) -> bool {
    offer == request
        && offer.split_once(' ').is_some_and(|(nonce, details)| {
            nonce.len() == 32
                && nonce.bytes().all(|b| b.is_ascii_hexdigit())
                && details == description
        })
}

pub(super) fn initialize(path: &Path) -> io::Result<()> {
    let offer = text(Path::new(OFFER))?;
    let request = text(Path::new(REQUEST))?;
    fs::remove_file(REQUEST)?;
    // Exclusive claim on the entire disk rejects mounted child partitions.
    let card = OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(NOFOLLOW | 0o200)
        .open(path)?;
    let candidate_before = candidate(path, &card)?;
    if !confirmed(&offer, &request, &candidate_before.description)
        || !formatter().arg("-V").output()?.status.success()
    {
        return Err(invalid());
    }
    let mut bytes = 0u64;
    // BLKGETSIZE64 encodes sizeof(size_t) in its request number.
    let get_size = 0x80001272 | (std::mem::size_of::<usize>() as c_ulong) << 16;
    if unsafe { ioctl(card.as_raw_fd(), get_size, &mut bytes) } != 0
        || bytes != identify(path, &card)?.2 * 512
    {
        return Err(invalid());
    }
    let claim = attach(&card)?;
    if candidate(path, &card)? != candidate_before
        || text(Path::new(OFFER))? != offer
        || Path::new("/run/diamond-sd-export").exists()
        || Path::new("/run/diamond-usb-shutdown").exists()
    {
        return Err(invalid());
    }
    let status = formatter()
        .args([
            "-q",
            "-F",
            "-t",
            "ext4",
            "-m",
            "0",
            "-b",
            "4096",
            "-E",
            "nodiscard",
            "-L",
            "DIAMOND_SD",
        ])
        .arg(&claim.path)
        .status()?;
    if !status.success() {
        return Err(io::Error::other("SD formatter failed"));
    }
    claim.file.sync_all()?;
    drop(claim);
    card.sync_all()?;
    // BLKRRPART only has work to do when the kernel had partitions.
    // Disks without partition scanning can reject this ioctl with EINVAL.
    if candidate_before.partitioned && unsafe { ioctl(card.as_raw_fd(), 0x125f, 0) } != 0 {
        return Err(io::Error::last_os_error());
    }
    let mut sb = [0u8; 1024];
    card.read_exact_at(&mut sb, 1024)?;
    let blocks = u32::from_le_bytes(sb[4..8].try_into().unwrap()) as u64;
    if sb[56..60] != [0x53, 0xef, 1, 0]
        || sb[24..28] != 2u32.to_le_bytes()
        || blocks != bytes / 4096
    {
        return Err(io::Error::other("SD filesystem verification failed"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::FileExt;
    #[test]
    fn partition_probe_skips_sysfs_attributes_and_checks_offsets() {
        let sys = std::env::temp_dir().join(format!("diamond-sd-slot-{}", std::process::id()));
        fs::create_dir(&sys).unwrap();
        fs::write(sys.join("size"), "8000000\n").unwrap();
        assert!(partition_starts(&sys, 8000000).unwrap().is_empty());
        let part = sys.join("mmcblk0p1");
        fs::create_dir(&part).unwrap();
        fs::write(part.join("partition"), "1\n").unwrap();
        fs::write(part.join("start"), "2048\n").unwrap();
        assert_eq!(partition_starts(&sys, 8000000).unwrap(), [2048]);
        fs::write(part.join("start"), "8000000\n").unwrap();
        assert!(partition_starts(&sys, 8000000).is_err());
        fs::remove_dir_all(sys).unwrap();
    }
    #[test]
    fn fresh_cards_and_dirty_ext_are_distinct() {
        let path = std::env::temp_dir().join(format!("diamond-sd-format-{}", std::process::id()));
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .open(&path)
            .unwrap();
        fs::remove_file(path).unwrap();
        file.set_len(2 << 20).unwrap();
        assert_eq!(kind(&file, &[]).unwrap(), "Blank");
        file.write_all_at(b"FAT32   ", 82).unwrap();
        assert_eq!(kind(&file, &[]).unwrap(), "FAT32");
        file.write_all_at(b"EXFAT   ", (1 << 20) + 3).unwrap();
        assert_eq!(kind(&file, &[2048]).unwrap(), "exFAT");
        file.write_all_at(&[0x53, 0xef], (1 << 20) + 1080).unwrap();
        assert!(kind(&file, &[2048]).is_err());
        file.write_all_at(&[0x53, 0xef], 1080).unwrap();
        assert!(kind(&file, &[]).is_err());
    }
    #[test]
    fn card_swap_and_reinsertion_invalidate_consent() {
        let description = "4000000 FAT32 mmcblk1-a-10";
        let offer = format!("{} {description}", "a".repeat(32));
        assert!(confirmed(&offer, &offer, description));
        assert!(!confirmed(&offer, &offer, "4000000 FAT32 mmcblk1-b-11"));
        assert!(!confirmed(&offer, &offer.replace('a', "b"), description));
        assert!(!confirmed(&offer, "", description));
    }
}
