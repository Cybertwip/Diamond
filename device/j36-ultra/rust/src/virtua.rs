// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Read directory entries directly from the exported FAT32 image. The computer
//! owns the writable filesystem. Each scan opens the backing file read-only.
use std::{
    collections::BTreeSet,
    fs::File,
    io::{self, Write},
    os::unix::fs::FileExt,
    path::{Component, Path, PathBuf},
};

/// Resolve a private collection request into a fixed supervisor. The
/// supervisor independently reopens and validates the item in its own mounts.
pub fn guest_runtime(item: &str) -> Option<&'static str> {
    if item.is_empty() || item.len() >= 4096 || item.chars().any(char::is_control) {
        return None;
    }
    if !item.starts_with('/') {
        return (item.len() <= 255 && item.contains('.') && item.split('.').all(|part| {
            part.starts_with(|c: char| c.is_ascii_alphabetic())
                && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
        })).then_some("android");
    }
    if item[1..].split('/').any(|s| s.is_empty() || matches!(s, "." | "..")) {
        return None;
    }
    if let Some(id) = item.strip_prefix("/volumes/Virtua/") {
        return crate::game_install::valid_app_id(id).then_some("virtua");
    }
    if ["/volumes/SD/windows/", "/volumes/DIAMOND/windows/", "/volumes/Installed/",
        "/home/diamond-app/"].iter().any(|dir| item.starts_with(dir)) {
        let suffix = Path::new(item).extension()?.to_str()?;
        return (suffix.eq_ignore_ascii_case("exe") || suffix.eq_ignore_ascii_case("msi"))
            .then_some("box86");
    }
    ["/tmp/SD/virtua/", "/tmp/SD/games/", "/tmp/DIAMOND/virtua/", "/tmp/DIAMOND/games/",
     "/tmp/diamond-box86/apps/"].iter().any(|dir| item.starts_with(dir)).then_some("virtua")
}

#[test]
fn guest_selection_is_bounded_to_the_published_libraries() {
    for (item, engine) in [("org.fdroid.fdroid","android"), ("com.aurora.store","android"),
        ("/volumes/Installed/HALO/HALO-CE.exe","box86"), ("/volumes/SD/windows/Game.MSI","box86"),
        ("/home/diamond-app/wine/prefix/drive_c/Program Files/Play.exe","box86"),
        ("/tmp/SD/virtua/Game","virtua"), ("/volumes/Virtua/ReganX","virtua")] {
        assert_eq!(guest_runtime(item), Some(engine));
    }
    for item in ["", "--debug", "bad..package", "/tmp/SD/games/../file", "/usr/bin/box86",
                 "/volumes/Installed/HALO/secret", "/volumes/Virtua/bad/name", "com.test\nrun"] {
        assert_eq!(guest_runtime(item), None);
    }
}

fn invalid() -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidData,
        "Invalid VIRTUA directory or geometry",
    )
}
fn word(b: &[u8], i: usize) -> u16 {
    u16::from_le_bytes([b[i], b[i + 1]])
}
fn dword(b: &[u8], i: usize) -> u32 {
    u32::from_le_bytes(b[i..i + 4].try_into().unwrap())
}

struct Fat {
    image: File,
    fat: u64,
    data: u64,
    cluster_bytes: u64,
    clusters: u32,
    root: u32,
}
struct Entry {
    name: String,
    hidden: bool,
    directory: bool,
    cluster: u32,
    size: u32,
    modified: u32,
}
impl Fat {
    fn open(image: File) -> io::Result<Self> {
        let mut block = [0; 512];
        image.read_exact_at(&mut block, 0)?;
        use std::io::{Seek, SeekFrom};
        let capacity = (&image).seek(SeekFrom::End(0))?;
        let (base, length) = if &block[82..90] == b"FAT32   " && word(&block, 11) == 512 {
            (0, capacity)
        } else {
            if word(&block, 510) != 0xaa55 || !matches!(block[450], 0x0b | 0x0c) { return Err(invalid()); }
            let base = u64::from(dword(&block, 454)) * 512;
            let length = u64::from(dword(&block, 458)) * 512;
            if base < 512 || base + length > capacity { return Err(invalid()); }
            image.read_exact_at(&mut block, base)?;
            (base, length)
        };
        let sectors = u64::from(dword(&block, 32));
        let reserved = u64::from(word(&block, 14));
        let fats = u64::from(block[16]);
        let fat_size = u64::from(dword(&block, 36));
        let step = u64::from(block[13]);
        let first = reserved + fats * fat_size;
        let flags = word(&block, 40);
        let active = if flags & 0x80 != 0 {
            u64::from(flags & 15)
        } else {
            0
        };
        if word(&block, 510) != 0xaa55
            || word(&block, 11) != 512
            || !step.is_power_of_two()
            || step > 128
            || !(1..=2).contains(&fats)
            || active >= fats
            || reserved == 0
            || fat_size == 0
            || sectors <= first
            || sectors * 512 > length
        {
            return Err(invalid());
        }
        let clusters = (sectors - first) / step;
        let root = dword(&block, 44);
        if clusters + 2 > fat_size * 128
            || clusters + 2 > 0x0fff_fff0
            || !(2..clusters + 2).contains(&u64::from(root))
        {
            return Err(invalid());
        }
        Ok(Self {
            image,
            fat: base + (reserved + active * fat_size) * 512,
            data: base + first * 512,
            cluster_bytes: step * 512,
            clusters: clusters as u32,
            root,
        })
    }

    fn entries(&self, mut cluster: u32, wanted: Option<&[u8]>) -> io::Result<Vec<Entry>> {
        let mut entries = Vec::new();
        let mut visited = BTreeSet::new();
        let mut block = vec![0; self.cluster_bytes as usize];
        let mut lfn = [0xffffu16; 260];
        let (mut next, mut checksum) = (0u8, 0u8);
        let mut long = false;
        let mut slots = 0usize;
        loop {
            if !(2..self.clusters + 2).contains(&cluster) || !visited.insert(cluster) {
                return Err(invalid());
            }
            self.image.read_exact_at(
                &mut block,
                self.data + u64::from(cluster - 2) * self.cluster_bytes,
            )?;
            for b in block.chunks_exact(32) {
                slots += 1;
                if slots > 65536 {
                    return Err(invalid());
                }
                if b[0] == 0 {
                    return Ok(entries);
                }
                if b[0] == 0xe5 {
                    long = false;
                    continue;
                }
                if b[11] == 15 {
                    let seq = b[0] & 31;
                    if b[0] & 0x40 != 0 {
                        lfn.fill(0xffff);
                        next = seq;
                        checksum = b[13];
                        long = true;
                    }
                    if !(1..=20).contains(&seq)
                        || next != seq
                        || checksum != b[13]
                        || b[12] != 0
                        || word(b, 26) != 0
                    {
                        long = false;
                    }
                    if long {
                        let start = usize::from(seq - 1) * 13;
                        for (i, at) in [1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30]
                            .iter()
                            .enumerate()
                        {
                            lfn[start + i] = word(b, *at);
                        }
                        next -= 1;
                    }
                    continue;
                }
                let valid_lfn = long
                    && next == 0
                    && checksum
                        == b[..11]
                            .iter()
                            .fold(0u8, |v, c| v.rotate_right(1).wrapping_add(*c));
                long = false;
                if b[11] & 8 != 0 || b[0] == b'.' {
                    continue;
                }
                let name = if valid_lfn {
                    String::from_utf16_lossy(
                        &lfn[..lfn
                            .iter()
                            .position(|v| *v == 0 || *v == 0xffff)
                            .unwrap_or(255)
                            .min(255)],
                    )
                } else {
                    let part = |s: &[u8], lower| {
                        let raw = String::from_utf8_lossy(s);
                        let s = raw.trim_end();
                        if lower {
                            s.to_ascii_lowercase()
                        } else {
                            s.to_string()
                        }
                    };
                    let mut n = part(&b[..8], b[12] & 8 != 0);
                    let ext = part(&b[8..11], b[12] & 16 != 0);
                    if !ext.is_empty() {
                        n.push('.');
                        n.push_str(&ext);
                    }
                    n
                };
                if name.is_empty() || name == "." || name == ".." || name.contains(['/', '\0']) {
                    continue;
                }
                if wanted.is_some_and(|key| !key.eq_ignore_ascii_case(name.as_bytes())) { continue; }
                entries.push(Entry {
                    name,
                    hidden: b[11] & 2 != 0,
                    directory: b[11] & 16 != 0,
                    size: dword(b, 28),
                    modified: dword(b,22),
                    cluster: ((u32::from(word(b, 20)) << 16) | u32::from(word(b, 26)))
                        & 0x0fff_ffff,
                });
                if wanted.is_some() { return Ok(entries); }
            }
            let mut link = [0; 4];
            self.image
                .read_exact_at(&mut link, self.fat + 4 * u64::from(cluster))?;
            cluster = dword(&link, 0) & 0x0fff_ffff;
            if cluster >= 0x0fff_fff8 {
                return Ok(entries);
            }
        }
    }
}

impl Fat {
    fn child(&self, cluster: u32, name: &[u8]) -> io::Result<Entry> {
        self.entries(cluster, Some(name))?.pop().ok_or(io::ErrorKind::NotFound.into())
    }

    fn lookup(&self, path: &Path, root: &Path) -> io::Result<Entry> {
        let mut entry = Entry { name: String::new(), hidden: false, directory: true, cluster: self.root, size: 0, modified:0 };
        for part in path.strip_prefix(root).map_err(|_| invalid())?.components() {
            let Component::Normal(name) = part else { return Err(invalid()); };
            if !entry.directory { return Err(invalid()); }
            entry = self.child(entry.cluster, name.as_encoded_bytes())?;
        }
        Ok(entry)
    }
}

pub fn list(image: &Path, directory: &Path, root: &Path) -> io::Result<Vec<(PathBuf, bool)>> {
    library_entries(image, directory, root, None)
}

// Cache FAT links, never the media payload. A seek into an MP4 index at EOF
// walks only FAT metadata. Consecutive physical clusters share a single pread.
pub struct MediaFile {
    fat: Fat,
    entry: Entry,
    path: PathBuf,
    image_time: std::time::SystemTime,
    clusters: Vec<u32>,
    sector: u32,
    links: [u8;4096],
}
impl MediaFile {
    pub fn open(image: &Path, path: &Path) -> io::Result<Self> {
        let fat=Fat::open(File::open(image)?)?;
        let image_time=fat.image.metadata()?.modified()?;
        let entry=fat.lookup(path,Path::new("/share"))?;
        if entry.directory || entry.size==0 || !(2..fat.clusters+2).contains(&entry.cluster) { return Err(invalid()); }
        Ok(Self { clusters:vec![entry.cluster], fat, entry, path:path.to_owned(), image_time, sector:u32::MAX, links:[0;4096] })
    }
    pub fn size(&self) -> u64 { u64::from(self.entry.size) }
    pub fn read_at(&mut self, output: &mut [u8], mut pos:u64) -> io::Result<usize> {
        let count=self.size().saturating_sub(pos).min(output.len() as u64) as usize;
        if count==0 { return Ok(0); }
        let modified=self.fat.image.metadata()?.modified()?;
        if modified!=self.image_time {
            let entry=self.fat.lookup(&self.path,Path::new("/share"))?;
            if entry.directory || (entry.cluster,entry.size,entry.modified)!=(self.entry.cluster,self.entry.size,self.entry.modified) {
                return Err(io::Error::other("Media changed during playback"));
            }
            self.image_time=modified;
            self.clusters.truncate(1);
            self.sector=u32::MAX;
        }
        let span=self.fat.cluster_bytes;
        let last=((pos+count as u64-1)/span) as usize;
        if last>=self.fat.clusters as usize { return Err(invalid()); }
        while self.clusters.len()<=last {
            let prev=*self.clusters.last().unwrap();
            let sector=prev/1024;
            if self.sector!=sector {
                self.fat.image.read_exact_at(&mut self.links,self.fat.fat+u64::from(sector)*4096)?;
                self.sector=sector;
            }
            let next=dword(&self.links,(prev%1024) as usize*4)&0x0fff_ffff;
            if !(2..self.fat.clusters+2).contains(&next) || next==prev { return Err(invalid()); }
            self.clusters.push(next);
        }
        let mut written=0;
        while written<count {
            let index=(pos/span) as usize;
            let mut end=index;
            while end<last && self.clusters[end+1]==self.clusters[end]+1 {end+=1;}
            let len=((end-index+1) as u64*span-pos%span).min((count-written) as u64) as usize;
            let offset=self.fat.data+u64::from(self.clusters[index]-2)*span+pos%span;
            self.fat.image.read_exact_at(&mut output[written..written+len],offset)?;
            pos+=len as u64;
            written+=len;
        }
        Ok(count)
    }
}

impl Fat {
    fn prefix(&self, entry: &Entry, bytes: &mut [u8]) -> io::Result<usize> {
        if entry.directory || !(2..self.clusters+2).contains(&entry.cluster) { return Err(invalid()); }
        let count = bytes.len().min(entry.size as usize);
        let mut cluster = entry.cluster;
        let mut offset = 0;
        while offset < count {
            if !(2..self.clusters+2).contains(&cluster) { return Err(invalid()); }
            let end = (offset + self.cluster_bytes as usize).min(count);
            self.image.read_exact_at(&mut bytes[offset..end], self.data + u64::from(cluster-2)*self.cluster_bytes)?;
            if end < count {
                let mut link = [0;4];
                self.image.read_exact_at(&mut link, self.fat + 4*u64::from(cluster))?;
                cluster = dword(&link,0) & 0x0fff_ffff;
            }
            offset=end;
        }
        Ok(count)
    }
}

pub fn prefix(image: &Path, path: &Path, root: &Path, bytes: &mut [u8]) -> io::Result<usize> {
    let fat = Fat::open(File::open(image)?)?;
    fat.prefix(&fat.lookup(path,root)?, bytes)
}
pub(crate) fn native_game(image: &Path, path: &Path, root: &Path) -> io::Result<crate::library::GameLaunch<'static>> {
    let fat = Fat::open(File::open(image)?)?;
    let entry = fat.lookup(path,root)?;
    crate::library::native_game(|bytes| fat.prefix(&entry, bytes))
}

// Hold the directory index for one scan. Looking up a game's owner or testing
// its program headers must not reopen the image and rescan every sibling.
pub(crate) struct Directory {
    fat: Fat,
    items: Vec<Entry>,
}
impl Directory {
    pub(crate) fn open(image: &Path, directory: &Path, root: &Path) -> io::Result<Self> {
        let fat = Fat::open(File::open(image)?)?;
        let entry = fat.lookup(directory, root)?;
        if !entry.directory { return Err(invalid()); }
        let items = fat.entries(entry.cluster, None)?;
        Ok(Self { fat, items })
    }

    fn visible(&self, directory: &Path, show_hidden: Option<bool>, keep: impl Fn(&Entry) -> bool) -> crate::library::Entries {
        let mut entries = Vec::new();
        for item in &self.items {
            if show_hidden.is_some_and(|show| !crate::library::explorer_name(item.name.as_bytes()) || (item.hidden && !show)) { continue; }
            if item.directory || keep(item) { entries.push((directory.join(&item.name), item.directory)); }
        }
        entries
    }

    pub(crate) fn games(&self, directory: &Path, show_hidden: bool) -> crate::library::Entries {
        self.visible(directory, Some(show_hidden), |item| {
            item.size >= 52 && crate::library::native_game(|bytes| self.fat.prefix(item, bytes)).is_ok()
        })
    }

    pub(crate) fn child_record(&self, id: &str, name: &str, bytes: &mut [u8]) -> io::Result<usize> {
        let child = self.items.iter().find(|e| e.directory && e.name == id).ok_or(io::ErrorKind::NotFound)?;
        let marker = self.fat.child(child.cluster, name.as_bytes())?;
        self.fat.prefix(&marker, bytes)
    }
}

pub fn library_entries(image: &Path, directory: &Path, root: &Path, show_hidden: Option<bool>) -> io::Result<Vec<(PathBuf, bool)>> {
    let scan = Directory::open(image, directory, root)?;
    Ok(scan.visible(directory, show_hidden, |_| true))
}

// Read through the image without creating a second filesystem mount. Keep
// only a sector of FAT links and one data cluster in memory. The exact file
// length bounds the walk, including a corrupt or changing chain.
pub fn copy_file(image: &Path, path: &Path, root: &Path, mut output: impl Write,
                 mut progress: impl FnMut() -> io::Result<()>) -> io::Result<()> {
    let fat = Fat::open(File::open(image)?)?;
    let modified = fat.image.metadata()?.modified()?;
    let entry = fat.lookup(path, root)?;
    if entry.directory { return Err(invalid()); }
    let mut remaining = u64::from(entry.size);
    let mut cluster = entry.cluster;
    let mut data = vec![0; fat.cluster_bytes as usize];
    let mut links = [0; 512];
    let mut sector = u32::MAX;
    while remaining > 0 {
        if !(2..fat.clusters + 2).contains(&cluster) { return Err(invalid()); }
        let count = remaining.min(fat.cluster_bytes) as usize;
        let offset = fat.data + u64::from(cluster - 2) * fat.cluster_bytes;
        fat.image.read_exact_at(&mut data[..count], offset)?;
        output.write_all(&data[..count])?;
        progress()?;
        if sector != cluster / 128 {
            sector = cluster / 128;
            fat.image.read_exact_at(&mut links, fat.fat + u64::from(sector) * 512)?;
        }
        cluster = dword(&links, (cluster % 128) as usize * 4) & 0x0fff_ffff;
        remaining -= count as u64;
    }
    if entry.size != 0 && cluster < 0x0fff_fff8 { return Err(invalid()); }
    if fat.image.metadata()?.modified()? != modified {
        return Err(io::Error::other("VIRTUA changed during read; retry playback"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::OpenOptions;

    #[test]
    fn reads_long_names_and_changes_without_mounting_the_image() {
        let path = std::env::temp_dir().join(format!("diamond-fat-view-{}", std::process::id()));
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .open(&path)
            .unwrap();
        struct Cleanup(PathBuf);
        impl Drop for Cleanup {
            fn drop(&mut self) {
                let _ = std::fs::remove_file(&self.0);
            }
        }
        let _cleanup = Cleanup(path.clone());
        file.set_len(33 * 512).unwrap();
        let mut b = [0u8; 512];
        b[450] = 12;
        b[454..458].copy_from_slice(&1u32.to_le_bytes());
        b[458..462].copy_from_slice(&32u32.to_le_bytes());
        b[510..].copy_from_slice(&[0x55, 0xaa]);
        file.write_all_at(&b, 0).unwrap();
        b = [0; 512];
        b[11..13].copy_from_slice(&512u16.to_le_bytes());
        b[13] = 1;
        b[14] = 1;
        b[16] = 1;
        b[32] = 32;
        b[36] = 1;
        b[44] = 2;
        b[510..].copy_from_slice(&[0x55, 0xaa]);
        file.write_all_at(&b, 512).unwrap();
        b = [0; 512];
        b[..11].copy_from_slice(b"MEDIA      ");
        b[11] = 16;
        b[12] = 8;
        b[26] = 3;
        file.write_all_at(&b, 3 * 512).unwrap();
        let base = Path::new("/storage/Library");
        let media = base.join("media");
        assert_eq!(list(&path, base, base).unwrap(), [(media.clone(), true)]);
        let short = b"SONG~1  MP3";
        b = [0; 512];
        b[0] = 0x41;
        b[11] = 15;
        b[13] = short
            .iter()
            .fold(0u8, |v, c| v.rotate_right(1).wrapping_add(*c));
        let name = "Noche 夜.mp3";
        let mut chars = name
            .encode_utf16()
            .chain([0])
            .chain(std::iter::repeat(0xffff));
        for i in [1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30] {
            b[i..i + 2].copy_from_slice(&chars.next().unwrap().to_le_bytes());
        }
        b[32..43].copy_from_slice(short);
        b[43] = 32;
        b[58] = 4;
        b[60..64].copy_from_slice(&515u32.to_le_bytes());
        file.write_all_at(&b, 4 * 512).unwrap();
        assert_eq!(
            list(&path, &media, base).unwrap(),
            [(media.join(name), false)]
        );
        b[43] |= 2;
        file.write_all_at(&b, 4 * 512).unwrap();
        assert!(library_entries(&path,&media,base,Some(false)).unwrap().is_empty());
        assert_eq!(library_entries(&path,&media,base,Some(true)).unwrap(),[(media.join(name),false)]);
        b[1..3].copy_from_slice(&u16::from(b'.').to_le_bytes());
        file.write_all_at(&b, 4 * 512).unwrap();
        assert!(library_entries(&path,&media,base,Some(true)).unwrap().is_empty());
        assert_eq!(list(&path,&media,base).unwrap().len(),1);
        b[1..3].copy_from_slice(&u16::from(b'N').to_le_bytes());
        file.write_all_at(&b, 4 * 512).unwrap();
        file.write_all_at(b"end", 9 * 512).unwrap();
        file.write_all_at(&8u32.to_le_bytes(), 2 * 512 + 4 * 4).unwrap();
        file.write_all_at(&0x0fff_ffffu32.to_le_bytes(), 2 * 512 + 8 * 4).unwrap();

        // A table crossing a fragmented cluster boundary must produce the
        // same result as launch, regardless of the file extension.
        let mut elf = [0; 512];
        elf[..7].copy_from_slice(b"\x7fELF\x01\x01\x01");
        elf[16] = 2;
        elf[18] = 40;
        elf[24] = 1;
        elf[28..32].copy_from_slice(&451u32.to_le_bytes());
        elf[42] = 32;
        elf[44] = 2;
        elf[451] = 1;
        elf[483] = 3;
        file.write_all_at(&elf, 5 * 512).unwrap();
        let root = Directory::open(&path,base,base).unwrap();
        assert_eq!(root.games(base,false), [(media.clone(),true)]);
        let mut marker = [0; 7];
        assert_eq!(root.child_record("media", name, &mut marker).unwrap(), 7);
        assert_eq!(marker, elf[..7]);
        let scan = Directory::open(&path,&media,base).unwrap();
        assert!(scan.games(&media,false).is_empty());
        assert_eq!(scan.games(&media,true), [(media.join(name),false)]);
        assert_eq!(native_game(&path,&media.join(name),base).unwrap(), crate::library::GameLaunch::Dynamic);
        file.write_all_at(&452u32.to_le_bytes(), 5 * 512 + 28).unwrap();
        assert!(scan.games(&media,true).is_empty());
        assert!(native_game(&path,&media.join(name),base).is_err());

        file.write_all_at(&[0x5a; 512], 5 * 512).unwrap();
        let mut stream = MediaFile::open(&path,&Path::new("/share/media").join(name)).unwrap();
        let mut across = [0;6];
        assert_eq!(stream.read_at(&mut across,510).unwrap(),5);
        assert_eq!(&across[..5],b"\x5a\x5aend");
        assert_eq!(stream.read_at(&mut across,515).unwrap(),0);
        let mut content = Vec::new();
        copy_file(&path, &media.join(name), base, &mut content, || Ok(())).unwrap();
        assert_eq!(&content[..512], &[0x5a; 512]);
        assert_eq!(&content[512..], b"end");
        file.write_all_at(&4u32.to_le_bytes(), 2 * 512 + 4 * 4).unwrap();
        assert!(copy_file(&path, &media.join(name), base, io::sink(), || Ok(())).is_err());
        b[0] = 0xe5;
        b[32] = 0xe5;
        file.write_all_at(&b, 4 * 512).unwrap();
        assert!(list(&path, &media, base).unwrap().is_empty());
        b = [0xe5; 512];
        file.write_all_at(&b, 4 * 512).unwrap();
        file.write_all_at(&3u32.to_le_bytes(), 2 * 512 + 12)
            .unwrap();
        assert!(list(&path, &media, base).is_err());
    }
}
