// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Public SD disk geometry shared by the handheld and tablet.
use std::{fs,io::{self,Read},os::{fd::AsRawFd,raw::{c_int,c_ulong},unix::fs::FileExt}};

extern "C" { fn ioctl(fd:c_int,request:c_ulong,...) -> c_int; }

pub const MBR_DISK_SIGNATURE: u64 = 440;

pub fn new_disk_signature() -> io::Result<u32> {
    let mut random = fs::File::open("/dev/urandom")?;
    loop {
        let mut bytes = [0; 4];
        random.read_exact(&mut bytes)?;
        let signature = u32::from_le_bytes(bytes);
        if signature != 0 { return Ok(signature); }
    }
}

// One VFAT slot suffices for these names. Spell out windows even on hosts
// that don't preserve the lowercase hint on the short directory entry.
fn long_folder_name(name: &[u8;11]) -> Option<&'static str> {
    match name {
        b"DOWNLO~1   " => Some("downloads"),
        b"WINDOWS    " => Some("windows"),
        _ => None,
    }
}

// A partitioned FAT32 disk, with a 1 MiB aligned partition, mirrored FATs,
// backup boot sector and FSInfo. The file is newly allocated and zeroed.
pub fn format_new<const N: usize>(file: &fs::File, bytes: u64, label: &[u8;11], folders: [&[u8;11];N]) -> io::Result<()> {
    // The first 512 bytes contain the label, folders and any long-name slots.
    let slots=1+N+folders.iter().filter(|&&name| long_folder_name(name).is_some()).count();
    if slots>16 {return Err(io::Error::other("Too many initial FAT32 folders"));}
    const START: u32 = 2048;
    const RESERVED: u32 = 32;
    let total = u32::try_from(bytes / 512).map_err(|_| io::Error::other("FAT32 share exceeds 2 TiB"))?;
    let sectors = total.checked_sub(START).ok_or_else(|| io::Error::other("Insufficient share space"))?;
    let cluster = if sectors >= 67_108_864 { 64u32 } else if sectors >= 16_777_216 { 32 } else if sectors >= 1_048_576 { 8 } else { 1 };
    let fat = ((u64::from(sectors.checked_sub(RESERVED).ok_or_else(|| io::Error::other("Insufficient share space"))?) / u64::from(cluster) + 2) * 4).div_ceil(512) as u32;
    let clusters = sectors.checked_sub(RESERVED + 2 * fat).unwrap_or(0) / cluster;
    if !(65525..0x0fff_fff5).contains(&clusters) { return Err(io::Error::other("Insufficient space for FAT32 share")); }
    fn put16(b: &mut [u8], at: usize, v: u16) { b[at..at+2].copy_from_slice(&v.to_le_bytes()); }
    fn put32(b: &mut [u8], at: usize, v: u32) { b[at..at+4].copy_from_slice(&v.to_le_bytes()); }
    let signature = new_disk_signature()?;
    let mut mbr = [0u8; 512];
    put32(&mut mbr, MBR_DISK_SIGNATURE as usize, signature);
    mbr[446..454].copy_from_slice(&[0,32,33,0,0x0c,0xfe,0xff,0xff]);
    put32(&mut mbr,454,START); put32(&mut mbr,458,sectors);
    mbr[510..].copy_from_slice(&[0x55,0xaa]);
    file.write_all_at(&mbr,0)?;
    let mut boot = [0u8;512];
    boot[..11].copy_from_slice(b"\xeb\x58\x90DIAMOND ");
    put16(&mut boot,11,512); boot[13]=cluster as u8; put16(&mut boot,14,RESERVED as u16);
    boot[16]=2; boot[21]=0xf8; put16(&mut boot,24,63); put16(&mut boot,26,255);
    put32(&mut boot,28,START); put32(&mut boot,32,sectors); put32(&mut boot,36,fat);
    put32(&mut boot,44,2); put16(&mut boot,48,1); put16(&mut boot,50,6);
    boot[64]=0x80; boot[66]=0x29; put32(&mut boot,67,signature);
    boot[71..82].copy_from_slice(label); boot[82..90].copy_from_slice(b"FAT32   ");
    boot[510..].copy_from_slice(&[0x55,0xaa]);
    let base = u64::from(START)*512;
    file.write_all_at(&boot,base)?; file.write_all_at(&boot,base+6*512)?;
    let mut info=[0u8;512]; put32(&mut info,0,0x41615252); put32(&mut info,484,0x61417272);
    put32(&mut info,488,clusters-1-N as u32); put32(&mut info,492,3+N as u32); put32(&mut info,508,0xaa550000);
    file.write_all_at(&info,base+512)?; file.write_all_at(&info,base+7*512)?;
    let mut first=[0u8;512]; put32(&mut first,0,0x0ffffff8); put32(&mut first,4,0xffffffff);
    for cluster in 2..=2+N { put32(&mut first,cluster*4,0x0fffffff); }
    for start in [RESERVED,RESERVED+fat] { file.write_all_at(&first,base+u64::from(start)*512)?; }
    let mut root=[0u8;512]; root[..11].copy_from_slice(label); root[11]=8; put16(&mut root,24,0x21);
    let data = base+u64::from(RESERVED+fat*2)*512;
    let mut offset=32;
    for (i,name) in folders.iter().enumerate() {
        if let Some(long) = long_folder_name(name) {
            let entry = &mut root[offset..offset+32];
            entry[0] = 0x41;
            entry[11] = 0x0f;
            entry[13] = name.iter().fold(0u8, |sum, &byte| sum.rotate_right(1).wrapping_add(byte));
            for (pos, unit) in [1,3,5,7,9,14,16,18,20,22,24,28,30].into_iter().zip(
                long.encode_utf16().chain([0]).chain(std::iter::repeat(0xffff))) {
                put16(entry, pos, unit);
            }
            offset += 32;
        }
        root[offset..offset+11].copy_from_slice(*name);
        root[offset+11] = 0x10;
        if *name != b"DOWNLO~1   " { root[offset+12] = 0x08; }
        put16(&mut root,offset+16,0x21); put16(&mut root,offset+18,0x21); put16(&mut root,offset+24,0x21);
        put16(&mut root,offset+26,(i+3) as u16);
        offset += 32;
        let mut directory = vec![0u8; cluster as usize*512];
        directory[..11].copy_from_slice(b".          ");
        directory[11] = 0x10;
        put16(&mut directory,16,0x21); put16(&mut directory,18,0x21); put16(&mut directory,24,0x21);
        put16(&mut directory,26,(i+3) as u16);
        directory[32..43].copy_from_slice(b"..         ");
        directory[43] = 0x10;
        put16(&mut directory,48,0x21); put16(&mut directory,50,0x21); put16(&mut directory,56,0x21);
        file.write_all_at(&directory,data+u64::from(cluster)*512*(i+1) as u64)?;
    }
    file.write_all_at(&root,data)?;
    Ok(())
}

// Standard mode mounts the share locally for file management and downloads.
// The gadget exclusively owns the FAT filesystem while it is exported.
pub fn share_partition(image: &fs::File) -> io::Result<Option<(u64, u64)>> {
    let mut header = [0u8;512];
    image.read_exact_at(&mut header,0)?;
    if header[510..] != [0x55,0xaa] {
        return Err(io::Error::other("Invalid share signature"));
    }
    if !matches!(header[450], 0x0b | 0x0c) { return Ok(None); }
    let offset = u64::from(u32::from_le_bytes(header[454..458].try_into().unwrap())) * 512;
    let length = u64::from(u32::from_le_bytes(header[458..462].try_into().unwrap())) * 512;
    if offset < 512 || length < 512 || offset + length > image.metadata()?.len() {
        return Err(io::Error::other("Invalid FAT32 partition bounds"));
    }
    image.read_exact_at(&mut header, offset)?;
    if header[510..] != [0x55,0xaa] || header[82..90] != *b"FAT32   " {
        return Err(io::Error::other("Invalid FAT32 boot sector"));
    }
    Ok(Some((offset,length)))
}

// Configure the extent and AUTOCLEAR atomically. Storage hotplug and internal
// settings can both ask for a loop device during the same boot.
pub fn attach_loop(image: &fs::File, partition: Option<(u64, u64)>) -> io::Result<(String, fs::File)> {
    #[repr(C)]
    struct LoopConfig { fd: u32, block_size: u32, info: [u64; 29], reserved: [u64; 8] }
    let mut config = LoopConfig { fd: image.as_raw_fd() as u32, block_size: 0, info: [0; 29], reserved: [0; 8] };
    if let Some((offset, length)) = partition { config.info[3] = offset; config.info[4] = length; }
    config.info[6] = 4u64 << 32; // lo_flags at byte 52 on little-endian ARM
    let control = fs::OpenOptions::new().read(true).write(true).open("/dev/loop-control")?;
    for _ in 0..8 {
        let number = unsafe { ioctl(control.as_raw_fd(), 0x4c82u32 as c_ulong) };
        if number < 0 { return Err(io::Error::last_os_error()); }
        let path = format!("/dev/loop{number}");
        let device = fs::OpenOptions::new().read(true).write(true).open(&path)?;
        if unsafe { ioctl(device.as_raw_fd(), 0x4c0au32 as c_ulong, &config) } == 0 { return Ok((path, device)); }
        let error = io::Error::last_os_error();
        if error.raw_os_error() != Some(16) { return Err(error); } // EBUSY
    }
    Err(io::Error::new(io::ErrorKind::WouldBlock, "loop devices busy"))
}

#[cfg(test)]
#[test]
fn windows_has_an_explicit_lowercase_vfat_name() -> io::Result<()> {
    let path = std::env::temp_dir().join(format!("diamond-lfn-{}.img", std::process::id()));
    let file = fs::OpenOptions::new().create_new(true).read(true).write(true).open(&path)?;
    fs::remove_file(path)?;
    let bytes = 64 << 20;
    file.set_len(bytes)?;
    format_new(&file, bytes, b"DIAMOND    ", [b"DOWNLO~1   ", b"WINDOWS    ", b"ANDROID    "])?;
    let mut boot = [0; 512];
    file.read_exact_at(&mut boot, 1 << 20)?;
    let reserved = u16::from_le_bytes(boot[14..16].try_into().unwrap());
    let fat = u32::from_le_bytes(boot[36..40].try_into().unwrap());
    let mut directory = [0; 512];
    file.read_exact_at(&mut directory, (1 << 20) + 512 *
        (u64::from(reserved) + u64::from(boot[16]) * u64::from(fat)))?;
    let alias = directory.chunks_exact(32).position(|e| &e[..11] == b"WINDOWS    ").unwrap();
    let long = &directory[(alias - 1)*32..alias*32];
    assert_eq!((long[0], long[11]), (0x41, 0x0f));
    assert_eq!(long[13], b"WINDOWS    ".iter().fold(0u8, |sum, b| sum.rotate_right(1).wrapping_add(*b)));
    let units: Vec<_> = [1,3,5,7,9,14,16,18].iter().map(|&i|
        u16::from_le_bytes([long[i], long[i+1]])).collect();
    assert_eq!(String::from_utf16(&units).unwrap(), "windows\0");
    assert_eq!(alias, 4);
    assert_eq!(&directory[5*32..5*32+11], b"ANDROID    ");
    assert_eq!(directory[5*32+12], 0x08);
    assert!(format_new(&file, bytes, b"DIAMOND    ", [b"WINDOWS    "; 8]).is_err());
    Ok(())
}
