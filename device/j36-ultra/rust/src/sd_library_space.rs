// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Resize only an offline Diamond FAT disk. Build a separate inode, retaining
// directory entries, attributes, timestamps, volume identity and file bytes.
use super::{check_storage_transition, share_partition, SHARE_LABEL};
use std::{
    collections::HashMap,
    fs::{self, File},
    io,
    os::unix::fs::{FileExt, OpenOptionsExt},
    path::Path,
};

fn word(b: &[u8], at: usize) -> u32 {
    u32::from_le_bytes(b[at..at + 4].try_into().unwrap())
}

fn copy_range(
    src: &File,
    dst: &File,
    mut from: u64,
    mut to: u64,
    mut len: u64,
    buf: &mut [u8],
) -> io::Result<()> {
    while len != 0 {
        check_storage_transition()?;
        let n = len.min(buf.len() as u64) as usize;
        src.read_exact_at(&mut buf[..n], from)?;
        dst.write_all_at(&buf[..n], to)?;
        from += n as u64;
        to += n as u64;
        len -= n as u64;
    }
    Ok(())
}

struct Allocation {
    links: Vec<u32>,
    moved: HashMap<u32, u32>,
    data: u64,
    cluster_bytes: u64,
}

impl Allocation {
    fn new_cluster(&self, cluster: u32) -> u32 {
        *self.moved.get(&cluster).unwrap_or(&cluster)
    }
    fn offset(&self, cluster: u32) -> u64 {
        self.data + u64::from(cluster - 2) * self.cluster_bytes
    }

    // Walk the original directory tree before publication. A dirty shutdown
    // indicator alone is harmless. A loop, lost chain, duplicate reference or
    // short file disqualifies the candidate. Only live cluster fields change.
    fn copy_directories(
        &self,
        src: &File,
        dst: &File,
        root: u32,
        allocated: u64,
    ) -> io::Result<bool> {
        const EOC: u32 = 0x0fff_fff8;
        let mut seen = vec![false; self.links.len()];
        let mut visited = 0u64;
        let mut pending = vec![(root, true, 0u32, root)];
        let mut bytes = vec![0; self.cluster_bytes as usize];
        while let Some((first, directory, size, parent)) = pending.pop() {
            let mut cluster = first;
            let mut len = 0u64;
            let mut ended = false;
            while cluster < EOC {
                check_storage_transition()?;
                if cluster < 2 || cluster as usize >= seen.len() || seen[cluster as usize] {
                    return Ok(false);
                }
                seen[cluster as usize] = true;
                visited += 1;
                len += self.cluster_bytes;
                if directory && !ended {
                    src.read_exact_at(&mut bytes, self.offset(cluster))?;
                    let mut changed = false;
                    for entry in bytes.chunks_exact_mut(32) {
                        if entry[0] == 0 {
                            ended = true;
                            break;
                        }
                        if entry[0] == 0xe5 || entry[11] & 0x08 != 0 {
                            continue;
                        }
                        let high = u16::from_le_bytes([entry[20], entry[21]]);
                        let start = (u32::from(high & 0xfff) << 16)
                            | u32::from(u16::from_le_bytes([entry[26], entry[27]]));
                        let is_dir = entry[11] & 0x10 != 0;
                        let size = word(entry, 28);
                        if &entry[..11] == b".          " {
                            if !is_dir || start != first {
                                return Ok(false);
                            }
                        } else if &entry[..11] == b"..         " {
                            if !is_dir || !(start == parent || (parent == root && start == 0)) {
                                return Ok(false);
                            }
                        } else if start == 0 {
                            if is_dir || size != 0 {
                                return Ok(false);
                            }
                        } else {
                            if start < 2 || start as usize >= seen.len() {
                                return Ok(false);
                            }
                            pending.push((start, is_dir, size, first));
                        }
                        if let Some(&new) = self.moved.get(&start) {
                            entry[20..22].copy_from_slice(
                                &((high & 0xf000) | (new >> 16) as u16).to_le_bytes(),
                            );
                            entry[26..28].copy_from_slice(&(new as u16).to_le_bytes());
                            changed = true;
                        }
                    }
                    if changed {
                        dst.write_all_at(&bytes, self.offset(self.new_cluster(cluster)))?;
                    }
                }
                cluster = self.links[cluster as usize];
            }
            if len < u64::from(size) {
                return Ok(false);
            }
        }
        Ok(visited == allocated)
    }
}

pub(super) fn reserve_native_space(path: &Path, target: u64, available: u64) -> io::Result<()> {
    let old = File::open(path)?;
    let Some((base, size)) = share_partition(&old)? else {
        return Ok(());
    };
    if base != 2048 * 512 || base + size != old.metadata()?.len() || target >= base + size {
        return Ok(());
    }
    let mut other = [0; 48];
    old.read_exact_at(&mut other, 462)?;
    if other != [0; 48] {
        return Ok(());
    }
    let mut boot = [0; 512];
    let mut backup = [0; 512];
    old.read_exact_at(&mut boot, base)?;
    old.read_exact_at(&mut backup, base + 6 * 512)?;
    // Linux sets this byte on the primary boot sector of a mounted FAT disk.
    // Windows can update the volume label on just the primary sector too.
    backup[65] = (backup[65] & !1) | (boot[65] & 1);
    backup[71..82].copy_from_slice(&boot[71..82]);
    if boot != backup
        || &boot[3..11] != b"DIAMOND "
        || &boot[71..82] != SHARE_LABEL
        || boot[11..13] != [0, 2]
        || boot[14..17] != [32, 0, 2]
        || boot[40..44] != [0; 4]
        || boot[48..52] != [1, 0, 6, 0]
        || u64::from(word(&boot, 32)) * 512 != size
    {
        return Ok(());
    }
    let fat_size = u64::from(word(&boot, 36)) * 512;
    let cluster_bytes = u64::from(boot[13]) * 512;
    let fat = base + 32 * 512;
    let data = fat + 2 * fat_size;
    if !cluster_bytes.is_power_of_two() || cluster_bytes > 65536 || data >= target {
        return Ok(());
    }
    let count = (base + size - data) / cluster_bytes;
    let keep = (target - data) / cluster_bytes;
    if keep < 65525 || count + 2 > fat_size / 4 || count > 16 << 20 {
        return Ok(());
    }
    let mut layout = Allocation {
        links: Vec::new(),
        moved: HashMap::new(),
        data,
        cluster_bytes,
    };
    layout
        .links
        .try_reserve_exact((count + 2) as usize)
        .map_err(io::Error::other)?;
    let mut buf = vec![0; 128 << 10];
    let mut backup = vec![0; buf.len()];
    let mut allocated = 0u64;
    while (layout.links.len() as u64) < count + 2 {
        check_storage_transition()?;
        let index = layout.links.len() as u64;
        let len = (count + 2 - index).min(buf.len() as u64 / 4) as usize * 4;
        old.read_exact_at(&mut buf[..len], fat + index * 4)?;
        old.read_exact_at(&mut backup[..len], fat + fat_size + index * 4)?;
        if index == 0 {
            if word(&buf, 4) & 0x0400_0000 == 0 || word(&backup, 4) & 0x0400_0000 == 0 {
                return Ok(());
            }
            // Clean-unmount bits can differ after a lost connection. Verify
            // the allocation graph before marking either candidate FAT clean.
            buf[7] |= 8;
            backup[7] |= 8;
        }
        if buf[..len] != backup[..len] {
            return Ok(());
        }
        for off in (0..len).step_by(4) {
            let link = word(&buf, off) & 0x0fff_ffff;
            if layout.links.len() >= 2 && link != 0 {
                if link < 0x0fff_fff8 && !(2..count + 2).contains(&u64::from(link)) {
                    return Ok(());
                }
                allocated += 1;
            }
            layout.links.push(link);
        }
    }
    let next = path.with_file_name(".diamond-sd-layout.tmp");
    match fs::remove_file(&next) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        result => result?,
    }
    if allocated > keep || data + allocated * cluster_bytes + (1 << 20) > available {
        return Ok(());
    }
    let mut free = (2..keep as usize + 2).filter(|&i| layout.links[i] == 0);
    for i in keep as usize + 2..layout.links.len() {
        if layout.links[i] != 0 {
            let Some(hole) = free.next() else {
                return Ok(());
            };
            layout.moved.insert(i as u32, hole as u32);
        }
    }
    let tmp = fs::OpenOptions::new()
        .read(true)
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&next)?;
    let write = (|| -> io::Result<()> {
        tmp.set_len(target)?;
        copy_range(&old, &tmp, 0, 0, data, &mut buf)?;
        let mut first = 2;
        while first < layout.links.len() as u32 {
            if layout.links[first as usize] == 0 {
                first += 1;
                continue;
            }
            let mapped = layout.new_cluster(first);
            let mut end = first + 1;
            while (end as usize) < layout.links.len()
                && layout.links[end as usize] != 0
                && layout.new_cluster(end) == mapped + (end - first)
            {
                end += 1;
            }
            copy_range(
                &old,
                &tmp,
                layout.offset(first),
                layout.offset(mapped),
                u64::from(end - first) * cluster_bytes,
                &mut buf,
            )?;
            first = end;
        }
        let root = word(&boot, 44);
        if !(2..count + 2).contains(&u64::from(root))
            || !layout.copy_directories(&old, &tmp, root, allocated)?
        {
            return Ok(());
        }
        // Rewrite the retained FAT and clear entries beyond the new end.
        // Preserve the two reserved entries, including the media descriptor.
        for (&from, &to) in &layout.moved {
            layout.links[to as usize] = layout.links[from as usize];
        }
        for (chunk, entries) in layout.links.chunks(buf.len() / 4).enumerate() {
            check_storage_transition()?;
            let start = chunk * buf.len() / 4;
            let len = entries.len() * 4;
            for (i, &value) in entries.iter().enumerate() {
                let link = match start + i {
                    0 => value,
                    1 => value | 0x0800_0000,
                    n if n as u64 >= keep + 2 => 0,
                    _ => layout.new_cluster(value),
                };
                buf[4 * i..4 * i + 4].copy_from_slice(&link.to_le_bytes());
            }
            for pos in [fat, fat + fat_size] {
                tmp.write_all_at(&buf[..len], pos + start as u64 * 4)?;
            }
        }
        let sectors = ((target - base) / 512) as u32;
        boot[32..36].copy_from_slice(&sectors.to_le_bytes());
        boot[44..48].copy_from_slice(&layout.new_cluster(root).to_le_bytes());
        boot[65] &= !1;
        for pos in [base, base + 6 * 512] {
            tmp.write_all_at(&boot, pos)?;
        }
        tmp.write_all_at(&sectors.to_le_bytes(), 458)?;
        for sector in [1, 7] {
            tmp.write_all_at(
                &((keep - allocated) as u32).to_le_bytes(),
                base + sector * 512 + 488,
            )?;
            tmp.write_all_at(&u32::MAX.to_le_bytes(), base + sector * 512 + 492)?;
        }
        tmp.sync_all()?;
        check_storage_transition()?;
        fs::rename(&next, path)?;
        File::open(path.parent().unwrap())?.sync_all()
    })();
    let _ = fs::remove_file(&next);
    match write {
        Err(e) if e.raw_os_error() == Some(28) => Ok(()),
        result => result,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::MetadataExt;

    #[test]
    fn reserve_only_free_clusters_and_preserve_files() {
        let dir = std::env::temp_dir().join(format!("j36-reserve-sd-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path = dir.join("share.img");
        let src = fs::OpenOptions::new()
            .create_new(true)
            .read(true)
            .write(true)
            .open(&path)
            .unwrap();
        let size = 128 << 20;
        let target = 64 << 20;
        src.set_len(size).unwrap();
        super::super::super::format_share(&src, size).unwrap();
        let base = 1 << 20;
        let mut boot = [0; 512];
        src.read_exact_at(&mut boot, base).unwrap();
        let fat = base + 32 * 512;
        let fat_bytes = u64::from(word(&boot, 36)) * 512;
        let data = fat + 2 * fat_bytes;
        let cluster_bytes = u64::from(boot[13]) * 512;
        let tail = (target - data) / cluster_bytes + 2;
        let write_fat = |cluster: u64, value: u32| {
            for pos in [fat, fat + fat_bytes] {
                src.write_all_at(&value.to_le_bytes(), pos + 4 * cluster)
                    .unwrap();
            }
        };
        // Use the formatter's first available cluster and directory slot.
        // Downloads has a long-name slot before the new launcher folders.
        let mut info = [0; 512];
        src.read_exact_at(&mut info, base + 512).unwrap();
        let first = word(&info, 492);
        let mut entries = [0; 512];
        src.read_exact_at(&mut entries, data).unwrap();
        let slot = entries.chunks_exact(32).position(|e| e[0] == 0).unwrap();
        let offset = data + slot as u64 * 32;
        assert_eq!(first, 10);
        assert_eq!(slot, 9);
        let root = Path::new("/share");
        let files = diamond_j36::virtua::list(&path, root, root).unwrap();
        for name in ["downloads", "games", "virtua", "android", "windows"] {
            assert!(files.contains(&(root.join(name), true)), "missing {name}");
        }
        write_fat(u64::from(first), 0x0fff_ffff);
        let mut entry = [0; 32];
        entry[..11].copy_from_slice(b"VERIFY  BIN");
        entry[11] = 0x20;
        entry[26..28].copy_from_slice(&(first as u16).to_le_bytes());
        entry[28] = 4;
        src.write_all_at(&entry, offset).unwrap();
        src.write_all_at(b"test", data + u64::from(first - 2) * cluster_bytes).unwrap();
        let inode = src.metadata().unwrap().ino();
        write_fat(tail, 0x0fff_ffff);
        reserve_native_space(&path, target, size).unwrap();
        assert_eq!(fs::metadata(&path).unwrap().ino(), inode);
        write_fat(tail, 0);
        reserve_native_space(&path, target, 0).unwrap();
        assert_eq!(fs::metadata(&path).unwrap().ino(), inode);
        // Move the file and its parent directory above the proposed cutoff.
        // The directory retains its name, and both dot entries stay valid.
        let dir_cluster = tail + 2;
        let file_cluster = tail + 3;
        let mut folder = [0; 512];
        src.read_exact_at(&mut folder, data + 2 * cluster_bytes)
            .unwrap(); // media
        folder[26..28].copy_from_slice(&(dir_cluster as u16).to_le_bytes());
        folder[20..22].copy_from_slice(&((dir_cluster >> 16) as u16).to_le_bytes());
        entry[26..28].copy_from_slice(&(file_cluster as u16).to_le_bytes());
        entry[20..22].copy_from_slice(&((file_cluster >> 16) as u16).to_le_bytes());
        folder[64..96].copy_from_slice(&entry);
        src.write_all_at(&folder, data + (dir_cluster - 2) * cluster_bytes)
            .unwrap();
        src.write_all_at(b"test", data + (file_cluster - 2) * cluster_bytes)
            .unwrap();
        src.write_all_at(&[0; 32], offset).unwrap();
        src.write_all_at(&(dir_cluster as u16).to_le_bytes(), data + 64 + 26)
            .unwrap();
        src.write_all_at(&((dir_cluster >> 16) as u16).to_le_bytes(), data + 64 + 20)
            .unwrap();
        write_fat(4, 0);
        write_fat(u64::from(first), 0);
        write_fat(dir_cluster, 0x0fff_ffff);
        write_fat(file_cluster, 0x0fff_ffff);
        src.write_all_at(&[1], base + 65).unwrap();
        // FAT1 still reports an unclean unplug. The allocation graph is valid.
        src.write_all_at(&0xf7ff_ffffu32.to_le_bytes(), fat + 4)
            .unwrap();
        reserve_native_space(&path, target, size).unwrap();
        let compact = File::open(&path).unwrap();
        assert_ne!(compact.metadata().unwrap().ino(), inode);
        assert_eq!(compact.metadata().unwrap().len(), target);
        assert_eq!(
            share_partition(&compact).unwrap(),
            Some((base, target - base))
        );
        let mut buf = [0; 4];
        assert_eq!(
            diamond_j36::virtua::prefix(
                &path,
                Path::new("/share/media/VERIFY.BIN"),
                Path::new("/share"),
                &mut buf
            )
            .unwrap(),
            4
        );
        assert_eq!(&buf, b"test");
        fs::remove_dir_all(dir).unwrap();
    }
}
