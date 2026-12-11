// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use crate::{layout, virtua};
use std::{fs::{self, File}, io::{self, Read}, os::unix::fs::MetadataExt, path::{Component, Path, PathBuf}};

pub const GAMES: &str = "/share/games";
pub const MEDIA: &str = "/share/media";
pub const DOWNLOADS: &str = "/share/downloads";
pub type Entries = Vec<(PathBuf, bool)>;

pub fn private_path(path:&Path)->bool {
    path.components().any(|part| {
        let Component::Normal(name) = part else { return false; };
        let name = name.as_encoded_bytes();
        name.get(..b".diamond-extract-".len()).is_some_and(|prefix|prefix.eq_ignore_ascii_case(b".diamond-extract-")) ||
            [b".Diamond-contacts".as_slice(),b".diamond-android".as_slice(),b".diamond-box86".as_slice(),b".diamond-windows".as_slice()]
                .iter().any(|private|name.eq_ignore_ascii_case(private))
    })
}

pub fn disk_sequence(sysfs_node: &Path) -> Option<u64> {
    let sequence = if sysfs_node.join("partition").exists() { "../diskseq" } else { "diskseq" };
    fs::read_to_string(sysfs_node.join(sequence)).ok()?.trim().parse().ok()
}

pub fn image_available() -> bool {
    !Path::new("/storage-cancel").exists() && !Path::new("/storage-local").exists()
        && Path::new(layout::share_image()).is_file()
        && ["/storage-prepared", "/storage-exported", "/storage-ejected"].iter().any(|p| Path::new(p).exists())
}

pub fn removable_root(path: &Path) -> Option<PathBuf> {
    let mut relative = path.strip_prefix("/storage").ok()?.components();
    let Component::Normal(name) = relative.next()? else { return None };
    let volume = Path::new("/storage").join(name);
    if volume == Path::new(layout::DEVICE_CARD) || volume == Path::new("/storage/Library") { return None; }
    Some(volume)
}

fn removable(path: &Path) -> Option<PathBuf> {
    let volume = removable_root(path)?;
    let info = fs::symlink_metadata(&volume).ok()?;
    (info.is_dir() && info.dev() != fs::metadata("/storage").ok()?.dev()).then_some(volume)
}

pub fn accepts(path: &Path, root: &Path) -> bool {
    !private_path(path)&&path.components().all(|c| matches!(c, Component::RootDir | Component::Normal(_))) &&
        (path.starts_with(root) || path.starts_with(DOWNLOADS) || removable(path).is_some())
}

fn game_header(bytes: &[u8]) -> bool {
    bytes.len() >= 52 && &bytes[..7] == b"\x7fELF\x01\x01\x01"
        && matches!(u16::from_le_bytes([bytes[16],bytes[17]]), 2 | 3)
        && bytes[18..20] == [40,0] && bytes[24..28] != [0;4]
}
pub fn dynamic_game(path: &Path) -> io::Result<bool> {
    let mut bytes = vec![0;8192];
    let len = if path.starts_with("/share") && image_available() {
        virtua::prefix(Path::new(layout::share_image()),path,Path::new("/share"), &mut bytes)?
    } else {
        checked_local(path)?;
        let mut data = File::open(path)?.take(bytes.len() as u64);
        bytes.clear();
        data.read_to_end(&mut bytes)?
    };
    bytes.truncate(len);
    if !game_header(&bytes) { return Err(io::ErrorKind::InvalidData.into()); }
    let start = u32::from_le_bytes(bytes[28..32].try_into().unwrap()) as usize;
    let size = u16::from_le_bytes([bytes[42],bytes[43]]) as usize;
    let count = u16::from_le_bytes([bytes[44],bytes[45]]) as usize;
    if size != 32 { return Err(io::ErrorKind::InvalidData.into()); }
    let table = bytes.get(start..).and_then(|rest| rest.get(..count*size)).ok_or(io::ErrorKind::InvalidData)?;
    Ok(table.chunks_exact(size).any(|ph| ph[..4] == [3,0,0,0]))
}
pub fn checked_local(path: &Path) -> io::Result<()> {
    if private_path(path){return Err(io::ErrorKind::PermissionDenied.into());}
    if path.canonicalize()? != path { return Err(io::ErrorKind::PermissionDenied.into()); }
    Ok(())
}

#[cfg(test)]mod privacy_tests {
    use super::*;
    #[test]fn contact_cache_is_never_a_browser_location(){
        for path in ["/share/.Diamond-contacts","/storage/Device/.Diamond-contacts/cache","/storage/Card/.diamond-contacts/sim","/storage/sda1/.diamond-windows/guest"]{
            assert!(private_path(Path::new(path)));assert!(!accepts(Path::new(path),Path::new("/")));
            assert_eq!(checked_local(Path::new(path)).unwrap_err().kind(),io::ErrorKind::PermissionDenied);
        }
        assert!(!private_path(Path::new("/storage/Device/contacts.txt")));
        assert!(!explorer_name(b".Diamond-contacts"));
    }
}

pub fn explorer_name(name: &[u8]) -> bool {
    !name.starts_with(b".") && name != b"__MACOSX" && name != b"Icon\r"
}

pub fn visible(entry: &fs::DirEntry, show_hidden: bool) -> bool {
    if !explorer_name(entry.file_name().as_encoded_bytes()) { return false; }
    if show_hidden { return true; }
    #[cfg(target_os = "linux")]
    {
        use std::{ffi::{c_int, c_ulong}, os::{fd::AsRawFd, unix::fs::OpenOptionsExt}};
        unsafe extern "C" {
            fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int;
            fn fgetxattr(fd: c_int, name: *const std::ffi::c_char, value: *mut u8, size: usize) -> isize;
        }
        if entry.file_type().is_ok_and(|t| t.is_dir() || t.is_file()) {
            let nofollow = if cfg!(any(target_arch="arm",target_arch="aarch64")) { 0x8000 } else { 0x20000 };
            if let Ok(file) = fs::OpenOptions::new().read(true).custom_flags(0x800 | nofollow).open(entry.path()) {
                let mut attr = 0u32;
                let fd = file.as_raw_fd();
                if unsafe { ioctl(fd, 0x80047210, &mut attr) } == 0 { return attr & 2 == 0; }
                let mut bytes = [0;4];
                if unsafe { fgetxattr(fd, c"system.ntfs_attrib_be".as_ptr(), bytes.as_mut_ptr(), bytes.len()) } == 4 {
                    return u32::from_be_bytes(bytes) & 2 == 0;
                }
            }
        }
    }
    true
}

pub fn entries(path: &Path, root: &Path, show_hidden: bool) -> io::Result<Entries> {
    if !accepts(path,root) { return Err(io::ErrorKind::NotFound.into()); }
    let games = root == Path::new(GAMES);
    let mut entries = if path.starts_with("/share") && image_available() {
        virtua::library_entries(Path::new(layout::share_image()),path,Path::new("/share"),Some(show_hidden),games.then_some(game_header))
    } else {
        checked_local(path).and_then(|_| fs::read_dir(path)).map(|dir| dir.flatten().filter_map(|e| {
            if !visible(&e, show_hidden) { return None; }
            let kind = e.file_type().ok()?;
            if kind.is_dir() { return Some((e.path(), true)); }
            if !kind.is_file() { return None; }
            if games {
                let mut header = [0;52];
                if File::open(e.path()).and_then(|mut f| f.read_exact(&mut header)).is_err() || !game_header(&header) { return None; }
            }
            Some((e.path(),false))
        }).collect())
    };
    if path == root {
        let mut list = entries.unwrap_or_default();
        if games { crate::game_install::append_pending(&mut list); }
        if Path::new("/storage-local").exists() || image_available() {
            list.push((PathBuf::from(DOWNLOADS), true));
        }
        for e in fs::read_dir("/storage").into_iter().flatten().flatten() {
            if !visible(&e, show_hidden) { continue; }
            if let Some(volume) = removable(&e.path()) { list.push((volume,true)); }
        }
        entries = Ok(list);
    }
    entries.map(|mut list| {
        list.sort_by(|a,b| (!a.1,a.0.file_name(),&a.0).cmp(&(!b.1,b.0.file_name(),&b.0)));
        list
    })
}
