// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::{FileEntry, SD_CARD, SD_READY};
use std::os::unix::fs::MetadataExt;
use std::{
    fs,
    path::{Path, PathBuf},
    sync::{mpsc, Arc},
    thread,
};

const EXPORTED: &str = "/run/diamond-sd-browsing";
const STATUS: &str = "/run/diamond-sd-status";

// Only display known service states. Raw tool diagnostics may name files.
fn check_message(status: &str) -> Option<&'static str> {
    match status {
        "checking SD filesystem" => {
            Some("Checking SD card. Keep it inserted and try again shortly.")
        }
        "SD journal needs recovery" => Some("The SD card needs journal recovery on Linux."),
        "SD filesystem needs repair" => Some("The SD card needs filesystem repair on Linux."),
        "SD filesystem check could not finish" => {
            Some("SD check incomplete. Reinsert the card to retry.")
        }
        "SD card requires a filesystem check" => Some("The SD card needs a filesystem check."),
        _ => None,
    }
}

pub(super) fn sd_message() -> Option<&'static str> {
    check_message(&super::bounded_text(STATUS, 128).ok()?)
}

const IMAGE: &str = if super::ACTIONS_USB {
    "/run/diamond-sd-image"
} else {
    "/storage/.diamond-card/storage/share.img"
};

pub(super) fn exported_entries(dir: &Path, hidden: bool) -> std::io::Result<Vec<(PathBuf, bool)>> {
    if !Path::new(EXPORTED).is_file() {
        return Err(std::io::ErrorKind::NotConnected.into());
    }
    diamond_j36::virtua::library_entries(
        Path::new(IMAGE),
        dir,
        Path::new(SD_CARD),
        Some(hidden),
        None,
    )
}

#[derive(Clone, Default, PartialEq, Eq)]
pub(super) struct Volumes {
    pub card: Option<String>,
    pub image: bool,
    pub unavailable: Option<&'static str>,
    pub usb: Vec<(PathBuf, String)>,
}

impl Volumes {
    pub fn read(pc: bool) -> Self {
        let mut result = Self::default();
        result.unavailable = sd_message().or_else(|| {
            Path::new("/run/diamond-sd-library-error")
                .is_file()
                .then_some("DIAMOND UNAVAILABLE - CHECK SD SPACE AND LIBRARY")
        });
        // Only the card service publishes these markers. A leftover mount
        // directory, internal media and USB gadget endpoints are not drives.
        if pc || super::ACTIONS_USB {
            if let (Ok(key), Ok(meta)) = (super::bounded_text(EXPORTED, 1024), fs::metadata(IMAGE))
            {
                result.image = true;
                result.card = Some(format!("{key} {} {}", meta.mtime(), meta.mtime_nsec()));
            }
        } else if !Path::new("/run/diamond-sd-export").exists() {
            result.card = super::bounded_text(SD_READY, 128)
                .ok()
                .filter(|_| Path::new(SD_CARD).is_dir());
        }
        if let Ok(list) = super::bounded_text("/run/diamond-usb-volumes", 4096) {
            for line in list.lines() {
                let Some((name, seq)) = line.split_once(' ') else {
                    continue;
                };
                if !name.starts_with("sd") || !name.bytes().all(|b| b.is_ascii_alphanumeric()) {
                    continue;
                }
                let path = Path::new("/storage").join(format!("usb-{name}"));
                if path.is_dir() {
                    result.usb.push((path, seq.to_owned()));
                }
            }
        }
        if super::VIRTUAL
            && fs::metadata("/storage/USB")
                .ok()
                .zip(fs::metadata("/storage").ok())
                .is_some_and(|(usb, storage)| usb.dev() != storage.dev())
        {
            result.usb.push(("/storage/USB".into(), "virtual".into()));
        }
        result
    }
    pub fn root(&self, path: &Path) -> Option<PathBuf> {
        if self.card.is_some() && path.starts_with(SD_CARD) {
            return Some(SD_CARD.into());
        }
        self.usb
            .iter()
            .find(|(root, _)| path.starts_with(root))
            .map(|(root, _)| root.clone())
    }
    pub fn entries(&self) -> Vec<FileEntry> {
        let mut entries = Vec::new();
        if self.card.is_some() {
            entries.push(FileEntry {
                name: "DIAMOND".into(),
                path: SD_CARD.into(),
                directory: true,
            });
        }
        for (path, _) in &self.usb {
            let id = path.file_name().unwrap_or_default().to_string_lossy();
            entries.push(FileEntry {
                name: format!("USB Drive ({})", id.trim_start_matches("usb-")),
                path: path.clone(),
                directory: true,
            });
        }
        entries
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Category {
    All,
    Music,
    Videos,
}

pub(super) fn category(path: &Path) -> Option<Category> {
    match path.extension()?.to_str()?.to_ascii_lowercase().as_str() {
        "mp3" | "flac" | "wav" | "ogg" | "opus" | "m4a" | "aac" => Some(Category::Music),
        "mp4" | "mkv" | "avi" | "webm" | "mov" | "m4v" | "mpeg" | "mpg" => Some(Category::Videos),
        _ => None,
    }
}

// Dropping the scan releases its lifetime token, including while
// walking a single large directory on an old card.
pub(super) struct Scan {
    pub files: mpsc::Receiver<Vec<FileEntry>>,
    _lifetime: Arc<()>,
}

pub(super) fn scan(exported: bool) -> Scan {
    let (tx, rx) = mpsc::channel();
    let lifetime = Arc::new(());
    let live = Arc::downgrade(&lifetime);
    thread::spawn(move || {
        let mut files = Vec::new();
        let root = Path::new(SD_CARD);
        let Ok(metadata) = fs::metadata(root) else {
            return;
        };
        let mut pending = vec![root.to_owned()];
        let mut budget = 100_000;
        'scan: while let Some(dir) = pending.pop() {
            if live.strong_count() == 0 {
                return;
            }
            let entries: Box<dyn Iterator<Item = (PathBuf, bool)>> = if exported {
                let Ok(rows) = exported_entries(&dir, false) else {
                    continue;
                };
                Box::new(rows.into_iter())
            } else {
                if !Path::new(SD_READY).is_file() {
                    return;
                }
                let Ok(rows) = fs::read_dir(dir) else {
                    continue;
                };
                Box::new(rows.flatten().filter_map(|entry| {
                    let info = entry.metadata().ok()?;
                    (info.dev() == metadata.dev() && (info.is_dir() || info.is_file()))
                        .then(|| (entry.path(), info.is_dir()))
                }))
            };
            for (path, directory) in entries {
                if live.strong_count() == 0 {
                    return;
                }
                if budget == 0 || files.len() >= 10000 {
                    break 'scan;
                }
                budget -= 1;
                if path
                    .file_name()
                    .is_none_or(|n| n.as_encoded_bytes().starts_with(b"."))
                    || diamond_j36::library::private_path(&path)
                {
                    continue;
                }
                if directory && path.components().count() < 24 {
                    pending.push(path);
                } else if !directory && category(&path).is_some() {
                    let name = path
                        .file_stem()
                        .unwrap_or_default()
                        .to_string_lossy()
                        .chars()
                        .filter(|c| !c.is_control())
                        .take(128)
                        .collect();
                    files.push(FileEntry {
                        name,
                        path,
                        directory: false,
                    });
                }
            }
        }
        files.sort_by_cached_key(|e| e.name.to_lowercase());
        let _ = tx.send(files);
    });
    Scan {
        files: rx,
        _lifetime: lifetime,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn card_check_messages_distinguish_waiting_from_repair() {
        assert!(check_message("checking SD filesystem")
            .unwrap()
            .contains("Keep it inserted"));
        assert!(check_message("SD journal needs recovery")
            .unwrap()
            .contains("journal"));
        assert!(check_message("SD filesystem needs repair")
            .unwrap()
            .contains("repair"));
        assert!(check_message("SD filesystem check could not finish")
            .unwrap()
            .contains("retry"));
        assert_eq!(check_message("public FAT32 ready"), None);
        assert_eq!(check_message("unknown diagnostic"), None);
    }
    #[test]
    fn card_and_usb_only() {
        let mut volumes = Volumes::default();
        assert!(volumes.entries().is_empty());
        volumes.card = Some("mmcblk1p1 ext4 1".into());
        volumes.usb.push(("/storage/usb-sda1".into(), "4".into()));
        let rows = volumes.entries();
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0].name, "DIAMOND");
        assert_eq!(rows[0].path, Path::new(SD_CARD));
        assert_eq!(
            volumes.root(Path::new("/storage/usb-sda1/video")),
            Some(rows[1].path.clone())
        );
        assert_eq!(volumes.root(Path::new("/storage/Device/Downloads")), None);
        assert_eq!(volumes.root(Path::new("/storage/usb-sda10")), None);
    }
    #[test]
    fn media_categories() {
        assert_eq!(
            category(Path::new("album/song.FLAC")),
            Some(Category::Music)
        );
        assert_eq!(category(Path::new("film.mkv")), Some(Category::Videos));
        assert_eq!(category(Path::new("film.mp4.exe")), None);
    }
}
