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

fn owns_mirror(dir: &Path, id: &str, scan: Option<&crate::virtua::Directory>) -> io::Result<bool> {
    let marker = dir.join(OWNER);
    let mut bytes = [0; 65];
    let result = if let Some(scan) = scan {
        scan.child_record(id, OWNER, &mut bytes)
    } else if library::image_available() {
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

pub(crate) fn in_owned_mirror(path: &Path) -> io::Result<bool> {
    let games = Path::new(library::GAMES);
    let Some(id) = path.strip_prefix(games).ok().and_then(|p| p.iter().next())
        .and_then(|name| name.to_str()).filter(|id| valid_app_id(id)) else {
        return Ok(false);
    };
    owns_mirror(&games.join(id), id, None)
}

// A cached Games folder can outlive an update. Only the current entry of
// an owned mirror names a managed app. Never execute a stale copy on error.
pub fn launch_id(path: &Path) -> io::Result<Option<&str>> {
    if let Some(id) = app_id(path) {
        installed_entry(path, id)?;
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
    if parts.as_path().as_os_str().is_empty() || !owns_mirror(&dir, id, None)? {
        return Ok(None);
    }
    let entry = installed_entry(&apps.join(id), id)?;
    if dir.join(entry).as_os_str() != path.as_os_str() {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(Some(id))
}

// The Windows deployment contains the original USB entry (often a setup
// program). Its writable output lives in the separate Wine view. Virtua
// indexes both there. Never publish the original again as a native game.
fn check_game_kind(package: &Path) -> io::Result<()> {
    let mut kind = [0; 16];
    match read_record(&package.join(".mixdbg-kind"), &mut kind) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
        Ok(n) if &kind[..n] == b"apk\n" => Ok(()),
        Ok(_) => Err(io::ErrorKind::InvalidData.into()),
    }
}

// Validate both the tile and cached library launch requests. Direct debug
// launches still use the supervisor's own typed package validation.
pub fn installed_entry(package: &Path, id: &str) -> io::Result<String> {
    if !valid_app_id(id) || package.file_name().and_then(|n|n.to_str()) != Some(id) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let meta = fs::symlink_metadata(package)?;
    if meta.is_file() {
        return Ok(id.to_owned());
    }
    if !meta.is_dir() {
        return Err(io::ErrorKind::InvalidData.into());
    }
    check_game_kind(package)?;
    let mut bytes = [0; 1024];
    let n = read_record(&package.join(".mixdbg-entry"), &mut bytes)?;
    let entry = std::str::from_utf8(&bytes[..n]).map_err(|_| io::ErrorKind::InvalidData)?;
    let mut target = package.to_owned();
    let mut parts = entry.split('/').enumerate().peekable();
    while let Some((depth, part)) = parts.next() {
        if depth >= 32
            || matches!(part, "" | "." | "..")
            || part.len() > 255
            || part.starts_with(".mixdbg-")
            || part.bytes().any(|b| b.is_ascii_control())
        {
            return Err(io::ErrorKind::InvalidData.into());
        }
        target.push(part);
        let item = fs::symlink_metadata(&target)?;
        let valid = if parts.peek().is_some() { item.is_dir() } else { item.is_file() };
        if !valid {
            return Err(io::ErrorKind::InvalidData.into());
        }
    }
    Ok(entry.to_owned())
}

/// Display metadata belongs to the installed generation. It never changes
/// which package gets launched, even when two games have the same name.
pub fn installed_title(package: &Path) -> Option<String> {
    if !fs::symlink_metadata(package).ok()?.is_dir()
        || fs::symlink_metadata(package.join(".mixdbg-kind")).is_ok()
    {
        return None;
    }
    for (dir, name, field) in [
        ("", "manifest.json", "title"),
        ("Content", "game.settings", "gameName"),
        ("", "game.settings", "gameName"),
    ] {
        let base = package.join(dir);
        if !dir.is_empty() && !fs::symlink_metadata(&base).is_ok_and(|m| m.is_dir()) {
            continue;
        }
        let path = base.join(name);
        if !fs::symlink_metadata(&path).is_ok_and(|m| m.is_file() && m.len() <= 65536) {
            continue;
        }
        let Ok(file) = File::open(path) else { continue };
        let Ok(data) = serde_json::from_reader::<_, serde_json::Value>(file.take(65537)) else {
            continue;
        };
        if let Some(title) = data[field].as_str().map(str::trim)
            .filter(|s| !s.is_empty() && !s.chars().any(char::is_control))
        {
            return Some(title.chars().take(128).collect());
        }
    }
    None
}

fn generation(path: &Path) -> io::Result<String> {
    let m = fs::symlink_metadata(path)?;
    if m.is_dir() {
        check_game_kind(path)?;
    }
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

pub(crate) fn append_pending(entries: &mut library::Entries, scan: Option<&crate::virtua::Directory>) {
    merge_packages(entries, Path::new(APPS), Path::new(RECEIPTS), scan);
}

fn receipt_matches(receipt: &Path, version: &str) -> bool {
    let mut bytes = [0; 128];
    read_record(receipt, &mut bytes).is_ok_and(|n| &bytes[..n] == version.as_bytes())
}

fn merge_packages(entries: &mut library::Entries, apps: &Path, receipts: &Path, scan: Option<&crate::virtua::Directory>) {
    let mut pending = std::collections::BTreeSet::new();
    for app in fs::read_dir(apps).into_iter().flatten().flatten() {
        if let Some(id) = app.file_name().to_str().filter(|id| valid_app_id(id)) {
            pending.insert(id.to_owned());
        }
    }
    entries.retain_mut(|(path, directory)| {
        let Some(id) = path.file_name().and_then(|s| s.to_str()).filter(|id| valid_app_id(id)) else {
            return true;
        };
        // Avoid walking unrelated folders on an exported card.
        let installed = pending.remove(id);
        if !*directory || (!installed && !receipts.join(id).is_file()) || !owns_mirror(path, id, scan).unwrap_or(false) {
            return true;
        }
        // A deployed update can precede the VIRTUA copy by an entire PC
        // session. Always launch the current package for its own mirror.
        let package = apps.join(id);
        if installed_entry(&package, id).is_err() { return false; }
        *path = package;
        *directory = false;
        true
    });
    for id in pending {
        let path = apps.join(&id);
        let Ok(version) = generation(&path) else { continue; };
        // Respect a user's deletion of an already published game.
        if !receipt_matches(&receipts.join(&id), &version) && installed_entry(&path, &id).is_ok() {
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
            if receipt_matches(&receipt, &version) {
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
    fn deployment_title_is_independent_of_the_package_id_and_executable() {
        let root = std::env::temp_dir().join(format!("diamond-game-title-{}", std::process::id()));
        let id = "power-ReganX-123456789abc";
        let game = root.join(id);
        fs::create_dir_all(game.join("Content")).unwrap();
        fs::write(game.join("Power Game"), "game").unwrap();
        fs::write(game.join(".mixdbg-entry"), "Power Game").unwrap();
        let settings = game.join("Content/game.settings");
        fs::write(&settings, r#"{"gameName":" ReganX "}"#).unwrap();
        assert_eq!(installed_title(&game).as_deref(), Some("ReganX"));
        let manifest = game.join("manifest.json");
        fs::write(&manifest, r#"{"title":"ReganX Demo","slug":"regan-x"}"#).unwrap();
        assert_eq!(installed_title(&game).as_deref(), Some("ReganX Demo"));
        assert_eq!(installed_entry(&game, id).unwrap(), "Power Game");
        fs::write(manifest, r#"{"title":"x\nx"}"#).unwrap();
        fs::write(settings, vec![b' '; 65537]).unwrap();
        assert_eq!(installed_title(&game), None);
        fs::remove_dir_all(root).unwrap();
    }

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
    fn package_entries_and_kind_match_the_runner() {
        let tmp = std::env::temp_dir().join(format!("diamond-game-entry-{}", std::process::id()));
        let src = tmp.join("apps/game");
        let kind = src.join(".mixdbg-kind");
        let entry = src.join(".mixdbg-entry");
        fs::create_dir_all(src.join("bin")).unwrap();
        fs::write(src.join("bin/run"), "program").unwrap();
        fs::write(&entry, "bin/run").unwrap();
        let menu = || {
            let mut entries = Vec::new();
            merge_packages(&mut entries, &tmp.join("apps"), &tmp, None);
            entries
        };
        fs::write(&kind, "apk\n").unwrap();
        assert_eq!(menu(), [(src.clone(), false)]);
        fs::write(&kind, "windows\n").unwrap();
        assert!(menu().is_empty());
        assert!(generation(&src).is_err());
        let mirror = tmp.join("games/game");
        fs::create_dir_all(&mirror).unwrap();
        fs::write(mirror.join(OWNER), "game").unwrap();
        let mut entries = vec![(mirror.clone(), true)];
        merge_packages(&mut entries, &tmp.join("apps"), &tmp, None);
        assert!(entries.is_empty());
        assert!(mirror_launch_id(&mirror.join("bin/run"), &tmp.join("games"), &tmp.join("apps")).is_err());
        assert!(mirror.join(OWNER).exists());
        fs::remove_file(mirror.join(OWNER)).unwrap();
        let mut entries = vec![(mirror.clone(), true)];
        merge_packages(&mut entries, &tmp.join("apps"), &tmp, None);
        assert_eq!(entries, [(mirror, true)]);
        fs::write(&kind, "apk").unwrap();
        assert!(menu().is_empty());
        fs::remove_file(&kind).unwrap();
        std::os::unix::fs::symlink("bin",src.join("link")).unwrap();
        std::os::unix::fs::symlink("bin/run",src.join("alias")).unwrap();
        for value in ["bin", "bin/missing", "link/run", "alias", "bin/../bin/run", ".mixdbg-entry"] {
            fs::write(&entry, value).unwrap();
            assert!(menu().is_empty());
        }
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
            merge_packages(&mut entries, &tmp.join("apps"), &receipts, None);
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
        assert!(menu(folder.clone()).is_empty());
        fs::remove_dir_all(&src).unwrap();
        assert!(menu(folder.clone()).is_empty());
        fs::remove_file(&marker).unwrap();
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
