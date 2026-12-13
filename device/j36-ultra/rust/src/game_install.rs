// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use crate::{layout, library};
use std::{
    fs::{self, File},
    io::{self, Read, Write},
    os::{fd::AsRawFd, unix::fs::MetadataExt},
    path::{Path, PathBuf},
    time::Duration,
};

pub const APPS: &str = "/run/diamond-library-card/.diamond-deploy/apps";
const RECEIPTS: &str = "/run/diamond-library-card/.diamond-deploy/published-games";
const OWNER: &str = ".diamond-package-owner";

pub fn app_id(path: &Path) -> Option<&str> {
    let id = path.file_name()?.to_str()?;
    (path.parent()? == Path::new(APPS)
        && !id.starts_with('.')
        && id.len() <= 64
        && id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c)))
    .then_some(id)
}

fn generation(path: &Path) -> io::Result<String> {
    let m = fs::symlink_metadata(path)?;
    if !(m.is_file() || m.is_dir() && path.join(".mixdbg-entry").is_file()) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(format!(
        "{} {} {} {}",
        m.dev(),
        m.ino(),
        m.ctime(),
        m.ctime_nsec()
    ))
}

pub fn append_pending(entries: &mut library::Entries) {
    for app in fs::read_dir(APPS).into_iter().flatten().flatten() {
        let path = app.path();
        let Some(id) = app_id(&path) else { continue };
        let Ok(version) = generation(&path) else {
            continue;
        };
        let published = fs::read_to_string(Path::new(RECEIPTS).join(id))
            .ok()
            .as_ref()
            == Some(&version);
        if let Some(entry) = entries
            .iter_mut()
            .find(|(p, _)| p.file_name() == path.file_name())
        {
            if published && entry.1 {
                let marker = entry.0.join(OWNER);
                let mut bytes = [0; 65];
                let n = if library::image_available() {
                    crate::virtua::prefix(
                        Path::new(layout::share_image()),
                        &marker,
                        Path::new("/share"),
                        &mut bytes,
                    )
                } else {
                    File::open(marker).and_then(|mut f| f.read(&mut bytes))
                };
                if n.is_ok_and(|n| &bytes[..n] == id.as_bytes()) {
                    *entry = (path, false);
                }
            }
        } else if !published {
            entries.push((path, false));
        }
    }
}

fn active() -> io::Result<()> {
    if Path::new("/storage-local").exists()
        && !Path::new("/storage-cancel").exists()
        && !Path::new(layout::MODE_REQUEST).exists()
        && !Path::new("/power-transition").exists()
    {
        Ok(())
    } else {
        Err(io::ErrorKind::Interrupted.into())
    }
}

// A partly written file lives inside a hidden, resumable install directory.
// Compare equal-sized files so a retry or small update only writes changed data.
fn copy_file(
    src: &Path,
    dst: &Path,
    check: &impl Fn() -> io::Result<()>,
    buffers: &mut [Vec<u8>; 2],
) -> io::Result<()> {
    let mut input = File::open(src)?;
    if let Ok(mut old) = File::open(dst) {
        if old.metadata()?.len() == input.metadata()?.len() {
            loop {
                check()?;
                let n = input.read(&mut buffers[0])?;
                if n == 0 {
                    return Ok(());
                }
                old.read_exact(&mut buffers[1][..n])?;
                if buffers[0][..n] != buffers[1][..n] {
                    break;
                }
            }
            use std::io::Seek;
            input.rewind()?;
        }
    }
    let mut output = File::create(dst)?;
    loop {
        check()?;
        let n = input.read(&mut buffers[0])?;
        if n == 0 {
            return Ok(());
        }
        output.write_all(&buffers[0][..n])?;
    }
}

fn mirror(
    src: &Path,
    dst: &Path,
    depth: usize,
    check: &impl Fn() -> io::Result<()>,
    buf: &mut [Vec<u8>; 2],
) -> io::Result<()> {
    if depth > 32 {
        return Err(io::ErrorKind::InvalidData.into());
    }
    // Validate all names before reconciling a case-insensitive FAT directory.
    let mut names = std::collections::HashSet::new();
    let files = fs::read_dir(src)?.collect::<io::Result<Vec<_>>>()?;
    for item in &files {
        let name = item
            .file_name()
            .into_string()
            .map_err(|_| io::ErrorKind::InvalidData)?;
        if name.eq_ignore_ascii_case(OWNER)
            || !names.insert(name.to_lowercase())
            || name.ends_with([' ', '.'])
            || name.contains([':', '*', '?', '"', '<', '>', '|', '\\'])
        {
            return Err(io::Error::other(
                "Package names cannot be represented on VIRTUA",
            ));
        }
    }
    for item in fs::read_dir(dst)? {
        check()?;
        let item = item?;
        if depth == 0 && item.file_name() == OWNER {
            continue;
        }
        if !names.contains(&item.file_name().to_string_lossy().to_lowercase()) {
            if item.file_type()?.is_dir() {
                fs::remove_dir_all(item.path())?;
            } else {
                fs::remove_file(item.path())?;
            }
        }
    }
    for item in files {
        check()?;
        let target = dst.join(item.file_name());
        let kind = item.file_type()?;
        if kind.is_dir() {
            if target.is_file() {
                fs::remove_file(&target)?;
            }
            fs::create_dir_all(&target)?;
            mirror(&item.path(), &target, depth + 1, check, buf)?;
        } else if kind.is_file() {
            if target.is_dir() {
                fs::remove_dir_all(&target)?;
            }
            copy_file(&item.path(), &target, check, buf)?;
        } else {
            return Err(io::ErrorKind::InvalidData.into());
        }
    }
    Ok(())
}

fn publish(
    src: &Path,
    games: &Path,
    id: &str,
    version: &str,
    check: &impl Fn() -> io::Result<()>,
) -> io::Result<()> {
    let stage = games.join(format!(".diamond-install-{id}"));
    let target = games.join(id);
    let owned = |dir: &Path| fs::read(dir.join(OWNER)).is_ok_and(|s| s == id.as_bytes());
    check()?;
    if target.exists() {
        if !owned(&target) || stage.exists() {
            return Err(io::ErrorKind::AlreadyExists.into());
        }
        fs::rename(&target, &stage)?;
    } else if stage.exists() {
        if !owned(&stage) {
            return Err(io::ErrorKind::AlreadyExists.into());
        }
    } else {
        fs::create_dir(&stage)?;
        fs::write(stage.join(OWNER), id)?;
    }
    let mut buf = [vec![0; 128 * 1024], vec![0; 128 * 1024]];
    if src.is_dir() {
        mirror(src, &stage, 0, check, &mut buf)?;
    } else {
        copy_file(src, &stage.join(id), check, &mut buf)?;
    }
    if generation(src)? != version {
        return Err(io::ErrorKind::Interrupted.into());
    }
    check()?;
    // Flush file data before making the completed tree visible.
    #[cfg(target_os = "linux")]
    {
        extern "C" {
            fn syncfs(fd: i32) -> i32;
        }
        if unsafe { syncfs(File::open(&stage)?.as_raw_fd()) } != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    fs::rename(&stage, target)?;
    File::open(games)?.sync_all()
}

pub fn start() {
    std::thread::spawn(|| loop {
        std::thread::sleep(Duration::from_secs(5));
        if active().is_err() {
            continue;
        }
        let Ok(apps) = fs::read_dir(APPS) else {
            continue;
        };
        for app in apps.flatten() {
            let src = app.path();
            let Some(id) = app_id(&src) else { continue };
            let Ok(version) = generation(&src) else {
                continue;
            };
            let receipt = Path::new(RECEIPTS).join(id);
            if fs::read_to_string(&receipt).ok().as_ref() == Some(&version) {
                continue;
            }
            if active().is_err() {
                break;
            }
            let Ok(dir) = File::open(library::GAMES) else {
                break;
            };
            if fs::metadata("/").ok().map(|m| m.dev()) == dir.metadata().ok().map(|m| m.dev()) {
                break;
            }
            let pinned = PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()));
            match publish(&src, &pinned, id, &version, &active) {
                Ok(()) => {
                    if fs::create_dir_all(RECEIPTS).is_ok() {
                        let _ = fs::write(receipt, &version);
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::Interrupted => break,
                Err(e) => {
                    drop(dir);
                    eprintln!("Publish game {id}: {e}");
                    std::thread::sleep(Duration::from_secs(30));
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn interrupted_update_resumes_and_preserves_unmanaged_games() {
        let tmp = std::env::temp_dir().join(format!("diamond-game-publish-{}", std::process::id()));
        let src = tmp.join("apps/game");
        let games = tmp.join("games");
        fs::create_dir_all(&src).unwrap();
        fs::create_dir_all(&games).unwrap();
        fs::write(src.join(".mixdbg-entry"), "game").unwrap();
        fs::write(src.join("game"), "first").unwrap();
        fs::write(src.join("old"), "remove").unwrap();
        fs::create_dir(games.join("hand-installed")).unwrap();
        let v = generation(&src).unwrap();
        assert!(publish(&src, &games, "hand-installed", &v, &|| Ok(())).is_err());
        publish(&src, &games, "game", &v, &|| Ok(())).unwrap();
        let game = games.join("game/game");
        let time = fs::metadata(&game).unwrap().modified().unwrap();
        fs::remove_file(src.join("old")).unwrap();
        fs::write(src.join("another"), "second").unwrap();
        let v = generation(&src).unwrap();
        let count = std::cell::Cell::new(0);
        let err = publish(&src, &games, "game", &v, &|| {
            count.set(count.get() + 1);
            if count.get() > 2 {
                Err(io::ErrorKind::Interrupted.into())
            } else {
                Ok(())
            }
        });
        assert!(err.is_err());
        publish(&src, &games, "game", &v, &|| Ok(())).unwrap();
        assert_eq!(fs::metadata(&game).unwrap().modified().unwrap(), time);
        assert!(!games.join("game/old").exists());
        assert_eq!(fs::read(games.join("game/another")).unwrap(), b"second");
        assert!(games.join("hand-installed").is_dir());
        fs::remove_dir_all(tmp).unwrap();
    }
}
