// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{collections::BTreeMap, fs::{self, File, OpenOptions}, io::{self, Write}, os::unix::fs::OpenOptionsExt, path::Path};

pub type Fields = BTreeMap<String, String>;

pub fn read(path: &Path) -> io::Result<Fields> {
    match fs::read_to_string(path) {
        Ok(text) => Ok(text.lines().filter_map(|line| line.split_once('='))
            .map(|(key, value)| (key.to_owned(), value.to_owned())).collect()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Fields::new()),
        Err(e) => Err(e),
    }
}

pub fn write(path: &Path, fields: &Fields) -> io::Result<()> {
    let temp = path.with_extension("tmp");
    match fs::remove_file(&temp) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
        _ => {}
    }
    let mut file = OpenOptions::new().write(true).create_new(true).mode(0o600).open(&temp)?;
    for (key, value) in fields { writeln!(file, "{key}={value}")?; }
    file.sync_all()?;
    fs::rename(temp, path)?;
    File::open(path.parent().unwrap())?.sync_all()
}

pub fn merge(path: &Path, defaults: &Fields, pending: &Fields) -> io::Result<Fields> {
    let mut fields = defaults.clone();
    fields.extend(read(path)?);
    if !pending.is_empty() {
        fields.extend(pending.clone());
        write(path, &fields)?;
    }
    Ok(fields)
}

pub fn request_factory_reset() -> io::Result<()> {
    use crate::layout;
    if !Path::new(layout::PREFS_READY).is_file() {
        return Err(io::Error::other("Internal settings storage is offline"));
    }
    let boot=fs::read_to_string("/proc/sys/kernel/random/boot_id")?;
    write(&Path::new(layout::PREFS).join(layout::RESET_REQUEST),
          &Fields::from([("requested_in".to_owned(), boot.trim().to_owned())]))
}

// Only user edits travel from this boot's RAM to eMMC. A late mount can bring
// back an existing settings file with different values for every other key.
pub struct Changes {
    pub previous: Fields,
    pub pending: Fields,
}
impl Changes {
    pub fn record(&mut self, current: Fields) {
        let changed = |key: &str| self.previous.get(key) != current.get(key);
        let volume = changed("volume") || changed("muted");
        let route = changed("speaker") || changed("auto_audio");
        for (key, value) in &current {
            if changed(key) || (volume && matches!(key.as_str(), "volume" | "muted"))
                || (route && matches!(key.as_str(), "speaker" | "auto_audio")) {
                self.pending.insert(key.clone(), value.clone());
            }
        }
        self.previous = current;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn late_storage_keeps_unedited_fields_after_dashboard_restart() {
        let root = std::env::temp_dir().join(format!("diamond-prefs-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let disk = root.join("userdata/settings");
        let journal = root.join("staged");
        let defaults = Fields::from([("volume".into(), "4".into()), ("muted".into(), "0".into())]);
        let mut changes = Changes { previous: defaults.clone(), pending: Fields::new() };
        let mut edited = defaults.clone();
        edited.insert("language".into(), "es".into());
        changes.record(edited.clone());
        edited.insert("clock_configured".into(), "1".into());
        changes.record(edited);
        write(&journal, &changes.pending).unwrap();
        assert!(merge(&disk, &defaults, &changes.pending).is_err());
        fs::create_dir(disk.parent().unwrap()).unwrap();
        fs::write(&disk, "volume=0\nmuted=1\nbrightness=70\nfuture_key=on\n").unwrap();
        let restored = merge(&disk, &defaults, &read(&journal).unwrap()).unwrap();
        assert_eq!(restored["volume"], "0");
        assert_eq!(restored["brightness"], "70");
        assert_eq!(restored["future_key"], "on");
        assert_eq!(restored["language"], "es");
        assert_eq!(restored["clock_configured"], "1");
        assert_eq!(read(&disk).unwrap(), restored);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn volume_and_output_edits_include_their_companion_flags() {
        let mut fields: Fields = [("volume", "4"), ("muted", "0"), ("auto_audio", "1"), ("speaker", "1")]
            .map(|(k, v)| (k.into(), v.into())).into();
        let mut changes = Changes { previous: fields.clone(), pending: Fields::new() };
        fields.insert("volume".into(), "3".into());
        fields.insert("auto_audio".into(), "0".into());
        changes.record(fields.clone());
        assert_eq!(changes.pending, fields);
    }
}
