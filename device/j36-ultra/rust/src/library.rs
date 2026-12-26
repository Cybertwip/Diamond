// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use crate::{game_install, layout, virtua};
use std::{fs::{self, File}, io, os::unix::fs::{FileExt, MetadataExt}, path::{Component, Path, PathBuf}};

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

#[derive(Debug, PartialEq, Eq)]
pub enum GameLaunch<'a> {
    Managed(&'a str),
    Dynamic,
    Static,
}

// Read only the ELF header for unrelated files. For a candidate require the
// complete program table within the same 8 KiB budget at scan and launch time.
pub(crate) fn native_game(mut prefix: impl FnMut(&mut [u8]) -> io::Result<usize>) -> io::Result<GameLaunch<'static>> {
    let mut bytes = [0; 8192];
    if prefix(&mut bytes[..52])? != 52 || &bytes[..7] != b"\x7fELF\x01\x01\x01"
        || !matches!(u16::from_le_bytes([bytes[16],bytes[17]]), 2 | 3)
        || bytes[18..20] != [40,0] || bytes[24..28] == [0;4] {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let start = u32::from_le_bytes(bytes[28..32].try_into().unwrap()) as usize;
    let size = u16::from_le_bytes([bytes[42],bytes[43]]) as usize;
    let count = u16::from_le_bytes([bytes[44],bytes[45]]) as usize;
    if start < 52 || size != 32 || count == 0 { return Err(io::ErrorKind::InvalidData.into()); }
    let end = start.checked_add(count * size).filter(|&n| n <= bytes.len()).ok_or(io::ErrorKind::InvalidData)?;
    let header: [u8; 52] = bytes[..52].try_into().unwrap();
    if prefix(&mut bytes[..end])? != end || bytes[..52] != header {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let mut table = bytes[start..end].chunks_exact(size);
    if !table.clone().any(|ph| ph[..4] == [1,0,0,0]) { return Err(io::ErrorKind::InvalidData.into()); }
    Ok(if table.any(|ph| ph[..4] == [3,0,0,0]) { GameLaunch::Dynamic } else { GameLaunch::Static })
}

pub fn local_game(path: &Path) -> io::Result<GameLaunch<'static>> {
    checked_local(path)?;
    if !fs::symlink_metadata(path)?.is_file() { return Err(io::ErrorKind::InvalidData.into()); }
    let file = File::open(path)?;
    native_game(|bytes| file.read_exact_at(bytes, 0).map(|()| bytes.len()))
}

pub fn game_launch(path: &Path) -> io::Result<GameLaunch<'_>> {
    if let Some(id) = game_install::launch_id(path)? {
        return Ok(GameLaunch::Managed(id));
    }
    if !accepts(path, Path::new(GAMES)) { return Err(io::ErrorKind::PermissionDenied.into()); }
    if path.starts_with("/share") && image_available() {
        virtua::native_game(Path::new(layout::share_image()), path, Path::new("/share"))
    } else {
        local_game(path)
    }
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

#[cfg(test)]
mod game_tests {
    use super::*;

    #[test]
    fn native_candidates_require_a_complete_arm_program_table() {
        let path = std::env::temp_dir().canonicalize().unwrap().join(format!("diamond-elf-{}", std::process::id()));
        let mut elf = [0; 116];
        elf[..7].copy_from_slice(b"\x7fELF\x01\x01\x01");
        elf[16] = 2;
        elf[18] = 40;
        elf[24] = 1;
        elf[28] = 52;
        elf[42] = 32;
        elf[44] = 2;
        elf[52] = 1;
        let check = |data: &[u8]| {
            fs::write(&path, data).unwrap();
            local_game(&path)
        };
        assert_eq!(check(&elf).unwrap(), GameLaunch::Static);
        elf[16] = 3;
        elf[84] = 3;
        assert_eq!(check(&elf).unwrap(), GameLaunch::Dynamic);
        assert!(check(&elf[..115]).is_err());
        for (offset, value) in [(18, 62), (24, 0), (28, 0), (42, 31), (44, 0), (52, 0)] {
            let mut invalid = elf;
            invalid[offset] = value;
            assert!(check(&invalid).is_err());
        }
        elf[28..32].copy_from_slice(&u32::MAX.to_le_bytes());
        assert!(check(&elf).is_err());
        fs::remove_file(path).unwrap();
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
    if games && game_install::in_owned_mirror(path)? {
        // A folder selected during publication now resolves to a package at
        // the Games root. Let the browser return there and reselect it.
        return Err(io::ErrorKind::NotFound.into());
    }
    let mut image_scan = None;
    let mut entries = if path.starts_with("/share") && image_available() {
        let image = Path::new(layout::share_image());
        if games {
            virtua::Directory::open(image,path,Path::new("/share")).map(|scan| {
                let entries = scan.games(path,show_hidden);
                image_scan = Some(scan);
                entries
            })
        } else {
            virtua::library_entries(image,path,Path::new("/share"),Some(show_hidden))
        }
    } else {
        checked_local(path).and_then(|_| fs::read_dir(path)).map(|dir| dir.flatten().filter_map(|e| {
            if !visible(&e, show_hidden) { return None; }
            let kind = e.file_type().ok()?;
            if kind.is_dir() { return Some((e.path(), true)); }
            if !kind.is_file() || games && local_game(&e.path()).is_err() { return None; }
            Some((e.path(),false))
        }).collect())
    };
    if path == root {
        let mut list = entries.unwrap_or_default();
        if games { game_install::append_pending(&mut list, image_scan.as_ref()); }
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
