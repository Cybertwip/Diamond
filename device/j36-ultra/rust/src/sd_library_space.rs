// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Older cards reserved 95% of ext4 for the PC-visible FAT disk. Split a
// clean, offline MixOS disk only when all its live clusters fit unmodified.
use super::{check_storage_transition, share_partition, SHARE_LABEL};
use std::{fs::{self, File}, io, os::unix::fs::{FileExt, OpenOptionsExt}, path::Path};

fn word(b: &[u8], n: usize) -> u32 { u32::from_le_bytes(b[n..n+4].try_into().unwrap()) }

fn copy_range(src: &File, dst: &File, mut start: u64, end: u64, buf: &mut [u8]) -> io::Result<()> {
    while start < end {
        check_storage_transition()?;
        let n = (end - start).min(buf.len() as u64) as usize;
        src.read_exact_at(&mut buf[..n], start)?;
        dst.write_all_at(&buf[..n], start)?;
        start += n as u64;
    }
    Ok(())
}

pub(super) fn reserve_native_space(path: &Path, target: u64, available: u64) -> io::Result<()> {
    let old = File::open(path)?;
    let Some((base, size)) = share_partition(&old)? else { return Ok(()) };
    if base != 2048*512 || base+size != old.metadata()?.len() || target >= base+size { return Ok(()); }
    let mut other_partitions = [0;48];
    old.read_exact_at(&mut other_partitions,462)?;
    if other_partitions != [0;48] { return Ok(()); }
    let mut boot = [0;512];
    let mut backup = [0;512];
    old.read_exact_at(&mut boot, base)?;
    old.read_exact_at(&mut backup, base+6*512)?;
    if boot != backup || &boot[3..11] != b"MIXOS   " || &boot[71..82] != SHARE_LABEL ||
        boot[11..13] != [0,2] || boot[14..17] != [32,0,2] || boot[40..44] != [0;4] ||
        boot[48..52] != [1,0,6,0] || u64::from(word(&boot,32))*512 != size { return Ok(()); }
    let fat_bytes = u64::from(word(&boot,36))*512;
    let cluster_bytes = u64::from(boot[13])*512;
    let fat = base+32*512;
    let data = fat+2*fat_bytes;
    if !cluster_bytes.is_power_of_two() || data >= target { return Ok(()); }
    let count = (base+size-data)/cluster_bytes;
    let keep = (target-data)/cluster_bytes;
    if keep < 65525 || count+2 > fat_bytes/4 { return Ok(()); }
    let mut first = vec![0u8;64*1024];
    let mut second = vec![0u8;first.len()];
    let mut transfer = vec![0u8;128*1024];
    let mut scan = |dst: Option<&File>| -> io::Result<Option<u64>> {
        let mut index = 0u64;
        let mut occupied = 0;
        let mut run = None;
        while index < count+2 {
            check_storage_transition()?;
            let n = (count+2-index).min(first.len() as u64/4) as usize*4;
            old.read_exact_at(&mut first[..n], fat+index*4)?;
            old.read_exact_at(&mut second[..n], fat+fat_bytes+index*4)?;
            if first[..n] != second[..n] || (index == 0 && word(&first,4)&0x0c00_0000 != 0x0c00_0000) { return Ok(None); }
            for i in (0..n).step_by(4) {
                let cluster = index+i as u64/4;
                if cluster < 2 { continue; }
                let link = word(&first,i)&0x0fff_ffff;
                if link != 0 {
                    if cluster >= keep+2 || (link < 0x0fff_fff8 && !(2..keep+2).contains(&u64::from(link))) {
                        return Ok(None);
                    }
                    occupied += 1;
                    run.get_or_insert(cluster);
                } else if let Some(start) = run.take() {
                    if let Some(dst) = dst {
                        copy_range(&old, dst, data+(start-2)*cluster_bytes, data+(cluster-2)*cluster_bytes, &mut transfer)?;
                    }
                }
            }
            index += n as u64/4;
        }
        Ok(Some(occupied))
    };
    // Validate both allocation tables before creating a candidate. During the
    // second pass a new inode receives only the referenced data, at the same offsets.
    let Some(occupied) = scan(None)? else { return Ok(()) };
    let parent = path.parent().unwrap();
    let next = parent.join(".mixos-sd-layout.tmp");
    match fs::remove_file(&next) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => {},
        result => result?,
    }
    if data + occupied*cluster_bytes + (1<<20) > available { return Ok(()); }
    let tmp = fs::OpenOptions::new().read(true).write(true).create_new(true).mode(0o600).open(&next)?;
    let write = (|| -> io::Result<bool> {
        tmp.set_len(target)?;
        copy_range(&old,&tmp,0,data,&mut vec![0;128*1024])?;
        if scan(Some(&tmp))? != Some(occupied) { return Ok(false); }
        let sectors = ((target-base)/512) as u32;
        for offset in [base+32, base+6*512+32, 458] {
            tmp.write_all_at(&sectors.to_le_bytes(),offset)?;
        }
        let free = (keep-occupied) as u32;
        for sector in [1,7] {
            tmp.write_all_at(&free.to_le_bytes(),base+sector*512+488)?;
            tmp.write_all_at(&u32::MAX.to_le_bytes(),base+sector*512+492)?;
        }
        tmp.sync_all()?;
        check_storage_transition()?;
        fs::rename(&next,path)?;
        File::open(parent)?.sync_all()?;
        Ok(true)
    })();
    let _ = fs::remove_file(&next);
    match write {
        Err(e) if e.raw_os_error()==Some(28) => {
            eprintln!("MixOS: keeping the original VIRTUA volume; SD staging had {} MiB free", available >> 20);
            Ok(())
        }
        result => result.map(|_| ()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::MetadataExt;

    #[test]
    fn reserve_only_free_clusters_and_preserve_files() {
        let dir=std::env::temp_dir().join(format!("j36-reserve-sd-{}",std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path=dir.join("share.img");
        let src=fs::OpenOptions::new().create_new(true).read(true).write(true).open(&path).unwrap();
        let size=128<<20;
        let target=64<<20;
        src.set_len(size).unwrap();
        super::super::super::format_share(&src,size).unwrap();
        let base=1<<20;
        let mut boot=[0;512];
        src.read_exact_at(&mut boot,base).unwrap();
        let fat=base+32*512;
        let fat_bytes=u64::from(word(&boot,36))*512;
        let data=fat+2*fat_bytes;
        let cluster_bytes=u64::from(boot[13])*512;
        let tail=(target-data)/cluster_bytes+2;
        let write_fat=|cluster:u64,value:u32| {
            for pos in [fat,fat+fat_bytes] {src.write_all_at(&value.to_le_bytes(),pos+4*cluster).unwrap();}
        };
        write_fat(6,0x0fff_ffff);
        let mut entry=[0;32];
        entry[..11].copy_from_slice(b"VERIFY  BIN");
        entry[11]=0x20; entry[26]=6; entry[28]=4;
        src.write_all_at(&entry,data+160).unwrap();
        src.write_all_at(b"test",data+4*cluster_bytes).unwrap();
        let inode=src.metadata().unwrap().ino();
        write_fat(tail,0x0fff_ffff);
        reserve_native_space(&path,target,size).unwrap();
        assert_eq!(fs::metadata(&path).unwrap().ino(),inode);
        write_fat(tail,0);
        reserve_native_space(&path,target,0).unwrap();
        assert_eq!(fs::metadata(&path).unwrap().ino(),inode);
        reserve_native_space(&path,target,size).unwrap();
        let compact=File::open(&path).unwrap();
        assert_ne!(compact.metadata().unwrap().ino(),inode);
        assert_eq!(compact.metadata().unwrap().len(),target);
        assert_eq!(share_partition(&compact).unwrap(),Some((base,target-base)));
        let mut buf=[0;4];
        assert_eq!(mixos_j36::virtua::prefix(&path,Path::new("/share/VERIFY.BIN"),Path::new("/share"),&mut buf).unwrap(),4);
        assert_eq!(&buf,b"test");
        fs::remove_dir_all(dir).unwrap();
    }
}
