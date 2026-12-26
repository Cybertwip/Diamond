// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use crate::{layout, library};
use std::{
    fs::{self, File},
    io::{self, Read, Write},
    os::{fd::AsRawFd, unix::fs::MetadataExt},
    path::{Component, Path, PathBuf},
    time::Duration,
};

pub const APPS: &str = "/run/diamond-library-card/.diamond-deploy/apps";
const RECEIPTS: &str = "/run/diamond-library-card/.diamond-deploy/published-games";
const OWNER: &str = ".diamond-package-owner";

pub fn valid_app_id(id: &str) -> bool {
    (1..=64).contains(&id.len())
        && !id.starts_with('.')
        && id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
}

pub fn app_id(path: &Path) -> Option<&str> {
    let id = path.file_name()?.to_str()?;
    (path.parent()? == Path::new(APPS) && valid_app_id(id)).then_some(id)
}

fn read_record(path: &Path, bytes: &mut [u8]) -> io::Result<usize> {
    let meta = fs::symlink_metadata(path)?;
    if !meta.is_file() || meta.len() >= bytes.len() as u64 {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let n = meta.len() as usize;
    File::open(path)?.read_exact(&mut bytes[..n])?;
    Ok(n)
}

fn owns_mirror(dir: &Path, id: &str) -> io::Result<bool> {
    let marker = dir.join(OWNER);
    let mut bytes = [0; 65];
    let result = if library::image_available() {
        crate::virtua::prefix(
            Path::new(layout::share_image()),
            &marker,
            Path::new("/share"),
            &mut bytes,
        )
    } else {
        if !fs::symlink_metadata(dir)?.is_dir() {
            return Err(io::ErrorKind::InvalidData.into());
        }
        read_record(&marker, &mut bytes)
    };
    match result {
        Ok(n) => Ok(&bytes[..n] == id.as_bytes()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e),
    }
}

// A cached Games folder can outlive an update. Only the current entry of
// an owned mirror names a managed app. Never execute a stale copy on error.
pub fn launch_id(path: &Path) -> io::Result<Option<&str>> {
    if let Some(id) = app_id(path) {
        return Ok(Some(id));
    }
    mirror_launch_id(path, Path::new(library::GAMES), Path::new(APPS))
}

fn mirror_launch_id<'a>(path: &'a Path, games: &Path, apps: &Path) -> io::Result<Option<&'a str>> {
    let Ok(relative) = path.strip_prefix(games) else {
        return Ok(None);
    };
    let mut parts = relative.components();
    let Some(Component::Normal(name)) = parts.next() else {
        return Ok(None);
    };
    let Some(id) = name.to_str().filter(|id| valid_app_id(id)) else {
        return Ok(None);
    };
    let dir = games.join(id);
    if parts.as_path().as_os_str().is_empty() || !owns_mirror(&dir, id)? {
        return Ok(None);
    }
    let package = apps.join(id);
    let meta = fs::symlink_metadata(&package)?;
    let mut bytes = [0; 1024];
    let entry = if meta.is_file() {
        id
    } else if meta.is_dir() {
        let n = read_record(&package.join(".mixdbg-entry"), &mut bytes)?;
        std::str::from_utf8(&bytes[..n]).map_err(|_| io::ErrorKind::InvalidData)?
    } else {
        return Err(io::ErrorKind::InvalidData.into());
    };
    let invalid_entry = entry.split('/').enumerate().any(|(depth, part)| {
        depth >= 32
            || matches!(part, "" | "." | "..")
            || part.len() > 255
            || part.starts_with(".mixdbg-")
            || part.bytes().any(|b| b.is_ascii_control())
    });
    if invalid_entry || dir.join(entry).as_os_str() != path.as_os_str() {
        return Err(io::ErrorKind::InvalidData.into());
    }
    // app-runner pins and validates the executable inside its sandbox.
    Ok(Some(id))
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
        merge_package(entries, &path, id, Path::new(RECEIPTS));
    }
}

fn merge_package(entries: &mut library::Entries, path: &Path, id: &str, receipts: &Path) {
    let Ok(version) = generation(path) else {
        return;
    };
    if let Some(entry) = entries
        .iter_mut()
        .find(|(p, _)| p.file_name() == path.file_name())
    {
        // A deployed update can precede the VIRTUA copy by an entire PC
        // session. Always launch the current package for its own mirror.
        if entry.1 && owns_mirror(&entry.0, id).unwrap_or(false) {
            *entry = (path.to_owned(), false);
        }
    } else if fs::read_to_string(receipts.join(id)).ok().as_ref() != Some(&version) {
        // Respect a user's deletion of an already published game.
        entries.push((path.to_owned(), false));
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
    fn cached_game_paths_select_only_the_owned_installed_entry() {
        let tmp = std::env::temp_dir().join(format!("diamond-game-launch-{}", std::process::id()));
        let games = tmp.join("games");
        let apps = tmp.join("apps");
        let public = games.join("game");
        let src = apps.join("game");
        let entry = src.join(".mixdbg-entry");
        let marker = public.join(OWNER);
        fs::create_dir_all(public.join("bin")).unwrap();
        fs::create_dir_all(src.join("bin")).unwrap();
        fs::write(src.join("bin/run"), "new").unwrap();
        fs::write(public.join("bin/run"), "old").unwrap();
        fs::write(&entry, "bin/run").unwrap();
        let resolve = |path: &str| {
            mirror_launch_id(&games.join(path), &games, &apps).map(|id| id.map(str::to_owned))
        };
        assert_eq!(resolve("game/bin/run").unwrap(), None);
        fs::write(&marker, "another").unwrap();
        assert_eq!(resolve("game/bin/run").unwrap(), None);
        fs::write(&marker, "game").unwrap();
        assert_eq!(resolve("game/bin/run").unwrap().as_deref(), Some("game"));
        assert_eq!(resolve("other").unwrap(), None);
        for path in ["game/run", "game/bin/Run", "game/bin/./run", "game/other"] {
            assert!(resolve(path).is_err());
        }
        for invalid in ["bin/run\n", "../escape", "/absolute", "bin//run", ""] {
            fs::write(&entry, invalid).unwrap();
            assert!(resolve("game/bin/run").is_err());
        }
        fs::remove_file(&entry).unwrap();
        assert!(resolve("game/bin/run").is_err());
        std::os::unix::fs::symlink(&marker, &entry).unwrap();
        assert!(resolve("game/game").is_err());
        fs::remove_dir_all(&src).unwrap();
        assert!(resolve("game/bin/run").is_err());
        fs::write(&src, "single executable").unwrap();
        assert_eq!(resolve("game/game").unwrap().as_deref(), Some("game"));
        assert!(resolve("game/bin/run").is_err());
        fs::remove_dir_all(tmp).unwrap();
    }

    #[test]
    fn owned_mirror_launches_the_latest_package_while_publication_is_pending() {
        let tmp = std::env::temp_dir().join(format!("diamond-game-menu-{}", std::process::id()));
        let src = tmp.join("apps/game");
        let public = tmp.join("games/game");
        let receipts = tmp.join("receipts");
        for dir in [&src, &public, &receipts] {
            fs::create_dir_all(dir).unwrap();
        }
        fs::write(src.join(".mixdbg-entry"), "run").unwrap();
        fs::write(src.join("run"), "new").unwrap();
        fs::write(public.join("run"), "old").unwrap();
        let marker = public.join(OWNER);
        let receipt = receipts.join("game");
        let menu = |mut entries: library::Entries| {
            merge_package(&mut entries, &src, "game", &receipts);
            entries
        };
        let folder = vec![(public.clone(), true)];
        let package = vec![(src.clone(), false)];
        fs::write(&marker, "game").unwrap();
        assert_eq!(menu(folder.clone()), package);
        fs::write(&receipt, "old generation").unwrap();
        assert_eq!(menu(folder.clone()), package);
        assert_eq!(menu(Vec::new()), package);
        fs::write(&receipt, generation(&src).unwrap()).unwrap();
        assert_eq!(menu(folder.clone()), package);
        assert!(menu(Vec::new()).is_empty());
        assert_eq!(fs::read(public.join("run")).unwrap(), b"old");

        fs::write(&receipt, "old generation").unwrap();
        let file = vec![(public.clone(), false)];
        assert_eq!(menu(file.clone()), file);
        for value in ["Game", "game\n", "other"] {
            fs::write(&marker, value).unwrap();
            assert_eq!(menu(folder.clone()), folder);
        }
        fs::remove_file(&marker).unwrap();
        assert_eq!(menu(folder.clone()), folder);
        fs::write(&marker, "game").unwrap();
        fs::remove_file(src.join(".mixdbg-entry")).unwrap();
        assert_eq!(menu(folder.clone()), folder);
        fs::remove_dir_all(tmp).unwrap();
    }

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
