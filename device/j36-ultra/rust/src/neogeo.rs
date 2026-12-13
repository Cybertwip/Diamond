// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Games has no CTI file handler. Only the NeoGeo launcher supplies shortcuts.
use std::{collections::BTreeMap, path::PathBuf, process::Command};

pub struct Shortcut {
    pub title: String,
    pub cover: Vec<u8>,
}

pub type Library = BTreeMap<PathBuf, Shortcut>;

pub fn library(launcher: &str) -> Library {
    match Command::new(launcher).arg("neogeo-library").output() {
        Ok(output) if output.status.success() => parse(&output.stdout),
        _ => Library::new(),
    }
}

fn parse(mut bytes: &[u8]) -> Library {
    let mut result = Library::new();
    while let [id, name, rest @ ..] = bytes {
        let (id, name) = (*id as usize, *name as usize);
        let end = id + name + 40 * 40 * 3;
        if !(1..=63).contains(&id) || !(1..=128).contains(&name) || end > rest.len() {
            break;
        }
        let (row, tail) = rest.split_at(end);
        bytes = tail;
        let (Ok(slug), Ok(title)) = (
            std::str::from_utf8(&row[..id]),
            std::str::from_utf8(&row[id..id + name]),
        ) else {
            continue;
        };
        if slug == "neogeo"
            || slug.starts_with('-')
            || !slug
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
            || title.chars().any(char::is_control)
        {
            continue;
        }
        result.insert(
            PathBuf::from("/neogeo").join(slug),
            Shortcut {
                title: title.to_owned(),
                cover: row[id + name..].to_vec(),
            },
        );
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn shortcuts_keep_art_and_reject_paths_or_partial_records() {
        let mut data = b"\x04\x04kartKart".to_vec();
        data.extend([19; 4800]);
        let index = parse(&data);
        let item = &index[&PathBuf::from("/neogeo/kart")];
        assert_eq!(item.title, "Kart");
        assert_eq!(item.cover, [19; 4800]);
        assert!(parse(&data[..data.len() - 1]).is_empty());
        data[2..6].copy_from_slice(b"../x");
        assert!(parse(&data).is_empty());
    }
}
