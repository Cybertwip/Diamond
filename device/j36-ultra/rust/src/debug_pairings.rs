// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Local-only operation shared by the touch and handheld recovery menus.
use std::{
    fs::{self, File, DirBuilder},
    io,
    os::{fd::AsRawFd, unix::fs::{DirBuilderExt, MetadataExt}},
    path::Path,
};

fn private(path: &Path, owner: u32) -> io::Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(m) if m.is_dir() && m.uid() == owner && m.mode() & 0o077 == 0 => Ok(true),
        Ok(_) => Err(io::Error::other("Invalid pairing directory")),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e),
    }
}

// Pairing filenames are lower-case hex Ed25519 public keys. Never recursively
// delete the store or traverse a link supplied by a previous installation.
fn clear(path: &Path, owner: u32) -> io::Result<()> {
    if !private(path, owner)? { return Ok(()); }
    for row in fs::read_dir(path)? {
        let entry = row?;
        let name = entry.file_name();
        if name.len() != 64 || !name.as_encoded_bytes().iter().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            continue;
        }
        if !entry.file_type()?.is_file() { return Err(io::Error::other("Invalid pairing record")); }
        fs::remove_file(entry.path())?;
    }
    File::open(path)?.sync_all()
}

fn revoke(temp: &Path, settings: Option<&Path>, owner: u32) -> io::Result<bool> {
    match DirBuilder::new().mode(0o700).create(temp) {
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
        result => result?,
    }
    if !private(temp, owner)? { return Err(io::ErrorKind::NotFound.into()); }
    let guard = File::open(temp)?;
    // Both transports pin this directory before asking for consent. Retire
    // it under the same lock used for saving an approval, including when
    // there are no boot-only pairings. Delayed replies then fail closed.
    if unsafe { super::flock(guard.as_raw_fd(), 2) } != 0 { return Err(io::Error::last_os_error()); }
    clear(temp, owner)?;
    fs::remove_dir(temp)?;
    if let Some(root) = settings {
        if private(root, owner)? { clear(&root.join("paired-hosts"), owner)?; }
    }
    Ok(settings.is_some())
}

pub fn revoke_all() -> io::Result<bool> {
    let marker = fs::read_to_string("/run/diamond-preferences-ready").unwrap_or_default();
    let (temp, settings) = if !cfg!(feature = "touch-dashboard") {
        ("/run/j36/paired-hosts", (marker.trim()=="1").then_some("/run/diamond-userdata/diamond"))
    } else if cfg!(feature = "joinet-j13") {
        ("/run/diamond-usb-debug/paired-hosts", (marker.trim()=="actd").then_some("/mnt/private/.diamond-settings"))
    } else if cfg!(feature = "alcatel-9006w") {
        // The gadget's persistent marker disappears when Debug is switched off.
        let root = Path::new("/run/diamond-data/system");
        let ready = marker.trim()=="emmc" && private(root,0)?;
        ("/run/diamond-usb-debug/paired-hosts", ready.then_some("/run/diamond-data/system/usb-debug"))
    } else {
        return Err(io::ErrorKind::Unsupported.into());
    };
    revoke(Path::new(temp), settings.map(Path::new), 0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;
    #[test]
    fn revoke_all_removes_only_pairings_and_invalidates_queued_consent() {
        let base = std::env::temp_dir().join(format!("revoke-pairings-{}", std::process::id()));
        DirBuilder::new().mode(0o700).create(&base).unwrap();
        let owner = fs::metadata(&base).unwrap().uid();
        let store=base.join("paired-hosts");
        let temp=base.join("temporary");
        for path in [&store,&temp] {
            DirBuilder::new().mode(0o700).create(path).unwrap();
            for key in ["ab","12"] { fs::write(path.join(key.repeat(32)), "Laptop").unwrap(); }
        }
        fs::write(store.join("unrelated"),"keep").unwrap();
        fs::write(base.join("settings"),"keep").unwrap();
        let pending=File::open(&temp).unwrap();
        assert!(revoke(&temp,Some(&base),owner).unwrap());
        assert_eq!(fs::read_dir(&store).unwrap().count(),1);
        assert!(store.join("unrelated").is_file() && base.join("settings").is_file());
        assert!(!temp.exists());
        assert_eq!(pending.metadata().unwrap().nlink(),0);
        assert!(revoke(&temp,Some(&base),owner).unwrap());
        assert!(!revoke(&temp,None,owner).unwrap());
        let alias=base.join("linked");
        symlink(&base,&alias).unwrap();
        assert!(revoke(&temp,Some(&alias),owner).is_err());
        assert!(revoke(&alias,Some(&base),owner).is_err());
        fs::remove_dir_all(base).unwrap();
    }
}
