// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use diamond_j36::{layout, library, virtua};
use std::{
    fs::File, io::{self, BufRead, BufReader, Read, Write}, net::{TcpListener,TcpStream,UdpSocket},
    os::{fd::AsRawFd,unix::{fs::{FileExt,MetadataExt},process::CommandExt}}, path::Path, process::Command,
    sync::{Arc,Mutex,atomic::{AtomicUsize,Ordering}}, thread, time::Duration,
};

enum Source { Shared(virtua::MediaFile), Local(File,u64) }
impl Source {
    fn open(path: &Path, shared: bool) -> io::Result<Self> {
        if shared { return virtua::MediaFile::open(Path::new(layout::share_image()),path).map(Self::Shared); }
        library::checked_local(path)?;
        let file=File::open(path)?;
        let size=file.metadata()?.len();
        Ok(Self::Local(file,size))
    }
    fn size(&self)->u64 { match self { Self::Shared(f)=>f.size(), Self::Local(_,size)=>*size } }
    fn read_at(&mut self, data:&mut [u8], pos:u64)->io::Result<usize> {
        match self { Self::Shared(f)=>f.read_at(data,pos), Self::Local(f,_)=>f.read_at(data,pos) }
    }
}

// A prepared MP4 ends in a standard free box. Compare its source length and
// three small samples before using it. A stale or incomplete copy falls back
// to the original without reading the whole movie on app startup.
fn prepared(original:&mut Source, path:&Path, shared:bool)->Option<(std::path::PathBuf,Source)> {
    if !path.extension()?.eq_ignore_ascii_case("mp4") {return None;}
    let mut name=path.file_stem()?.to_owned();
    name.push("-j36.mp4");
    let alternate=path.with_file_name(name);
    let mut source=Source::open(&alternate,shared).ok()?;
    let mut box_data=[0;40];
    if source.read_at(&mut box_data,source.size().checked_sub(40)?).ok()?!=40 ||
        box_data[..24]!=*b"\0\0\0\x28freeDiamond media v1" ||
        box_data[24..32]!=original.size().to_le_bytes() { return None; }
    let mut bytes=[0;4096];
    let n=original.size().min(bytes.len() as u64) as usize;
    let last=original.size()-n as u64;
    let mut hash=0xcbf29ce484222325u64;
    for offset in [0,last/2,last] {
        if original.read_at(&mut bytes[..n],offset).ok()? != n {return None;}
        for b in &bytes[..n] {hash=(hash^u64::from(*b)).wrapping_mul(0x100000001b3);}
    }
    (box_data[32..]==hash.to_le_bytes()).then_some((alternate,source))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn prepared_movie_must_match_the_selected_source() {
        let dir=std::env::temp_dir().canonicalize().unwrap().join(format!("diamond-preview-{}",std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        struct Cleanup(std::path::PathBuf);
        impl Drop for Cleanup {fn drop(&mut self){let _=std::fs::remove_dir_all(&self.0);}}
        let _cleanup=Cleanup(dir.clone());
        let name=dir.join("movie.mp4");
        let alternate=dir.join("movie-j36.mp4");
        std::fs::write(&name,b"abc").unwrap();
        let mut original=Source::open(&name,false).unwrap();
        let mut tag=b"\0\0\0\x28freeDiamond media v1".to_vec();
        tag.extend_from_slice(&3u64.to_le_bytes());
        let hash=b"abcabcabc".iter().fold(0xcbf29ce484222325u64,|h,b|(h^u64::from(*b)).wrapping_mul(0x100000001b3));
        tag.extend_from_slice(&hash.to_le_bytes());
        assert!(prepared(&mut original,&name,false).is_none());
        std::fs::write(&alternate,&tag[..39]).unwrap();
        assert!(prepared(&mut original,&name,false).is_none());
        std::fs::write(&alternate,&tag).unwrap();
        assert_eq!(prepared(&mut original,&name,false).unwrap().0,alternate);
        std::fs::write(&name,b"xyz").unwrap();
        assert!(prepared(&mut original,&name,false).is_none());
    }
}

fn range(value:&str, size:u64)->Option<(u64,u64)> {
    let (start,end)=value.strip_prefix("bytes=")?.split_once('-')?;
    if size==0 { return None; }
    if start.is_empty() {
        let suffix=end.parse::<u64>().ok()?;
        return (suffix>0).then(||(size.saturating_sub(suffix),size));
    }
    let start=start.parse::<u64>().ok()?;
    let end=if end.is_empty() { size } else { end.parse::<u64>().ok()?.saturating_add(1).min(size) };
    (start<end).then_some((start,end))
}
fn serve(mut peer:TcpStream, path:&str, source:&Mutex<Source>, size:u64)->io::Result<()> {
    peer.set_read_timeout(Some(Duration::from_secs(5)))?;
    let mut reader=BufReader::new((&peer).take(8192));
    let mut line=String::new();
    reader.read_line(&mut line)?;
    let mut request=line.split_ascii_whitespace();
    let head=match request.next() { Some("HEAD")=>true,Some("GET")=>false,_=>return Ok(()) };
    if request.next()!=Some(path) { return peer.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"); }
    let mut bounds=None;
    loop {
        line.clear();
        if reader.read_line(&mut line)?==0 { return Ok(()); }
        if line=="\r\n" { break; }
        if let Some((k,v))=line.split_once(':') {
            if k.eq_ignore_ascii_case("range") { bounds=Some(range(v.trim(),size)); }
        }
    }
    let (mut offset,end)=match bounds {
        Some(Some((start,end)))=>{
            write!(peer,"HTTP/1.1 206 Partial Content\r\nContent-Range: bytes {}-{}/{}\r\n",start,end-1,size)?;
            (start,end)
        }
        Some(None)=>return write!(peer,"HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */{size}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"),
        None=>{peer.write_all(b"HTTP/1.1 200 OK\r\n")?;(0,size)}
    };
    write!(peer,"Accept-Ranges: bytes\r\nContent-Type: application/octet-stream\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",end-offset)?;
    if !head {
        // The player can pause or fill its decode queue for any duration.
        // Each player owns this bounded set of connections until it exits.
        let mut buf=vec![0;128*1024];
        while offset<end {
            let len=(end-offset).min(buf.len() as u64) as usize;
            let n=source.lock().unwrap().read_at(&mut buf[..len],offset)?;
            if n==0 {return Err(io::ErrorKind::UnexpectedEof.into());}
            peer.write_all(&buf[..n])?;
            offset+=n as u64;
        }
    }
    Ok(())
}
fn loopback()->io::Result<()> {
    let socket=UdpSocket::bind(("0.0.0.0",0))?;
    let mut ifr=[0u8;40];
    ifr[..2].copy_from_slice(b"lo");
    unsafe {
        if super::ioctl(socket.as_raw_fd(),0x8913,ifr.as_mut_ptr())<0 {return Err(io::Error::last_os_error());}
        let flags=u16::from_ne_bytes([ifr[16],ifr[17]]);
        if flags&1==0 {
            ifr[16..18].copy_from_slice(&(flags|1).to_ne_bytes());
            if super::ioctl(socket.as_raw_fd(),0x8914,ifr.as_mut_ptr())<0 {return Err(io::Error::last_os_error());}
        }
    }
    Ok(())
}
pub fn play(path:&Path)->io::Result<()> {
    if !library::accepts(path,Path::new(library::MEDIA)) {return Err(io::ErrorKind::PermissionDenied.into());}
    let on_share=path.starts_with("/share");
    let shared=on_share && super::image_browsable();
    let mut input=Source::open(path,shared)?;
    let selected=if let Some((alternate,source))=prepared(&mut input,path,shared) {
        eprintln!("Media: using display-resolution copy {}",alternate.display());
        input=source;alternate
    } else {path.to_owned()};
    if on_share && !shared {
        return Err(Command::new(layout::app_runner()).arg("media").arg(selected).exec());
    }
    // A local removable volume already has a seekable file. Give the player
    // that inode directly. Independent audio/video reads share the kernel cache.
    if let Source::Local(file,_) = &input {
        if file.metadata()?.mode() & 0o004 != 0 {
            extern "C" { fn fcntl(fd:i32, cmd:i32, ...)->i32; }
            let fd=file.as_raw_fd();
            let mut cmd=Command::new(layout::app_runner());
            cmd.arg("media").arg(selected).arg(fd.to_string());
            unsafe { cmd.pre_exec(move || if fcntl(fd,2,0)<0 {Err(io::Error::last_os_error())} else {Ok(())}); }
            return Err(cmd.exec());
        }
    }
    loopback()?;
    let listen=TcpListener::bind(("127.0.0.1",0))?;
    let mut secret=[0;16]; File::open("/dev/urandom")?.read_exact(&mut secret)?;
    let name=format!("/{:032x}",u128::from_be_bytes(secret));
    let url=format!("http://{}{}",listen.local_addr()?,name);
    let size=input.size();
    let input=Arc::new(Mutex::new(input));
    let active=Arc::new(AtomicUsize::new(0));
    thread::spawn(move || {
        for peer in listen.incoming().flatten() {
            if active.load(Ordering::Relaxed)>=4 {continue;}
            active.fetch_add(1,Ordering::Relaxed);
            let (input,active,name)=(input.clone(),active.clone(),name.clone());
            thread::spawn(move || {
                let _=serve(peer,&name,&input,size);
                active.fetch_sub(1,Ordering::Relaxed);
            });
        }
    });
    let parent=std::process::id() as i32;
    let mut command=Command::new(layout::app_runner());
    command.arg("media").arg(path).arg(url);
    unsafe {command.pre_exec(move || {
        if super::prctl(1,9usize,0usize,0usize,0usize)<0 || super::getppid()!=parent {return Err(io::Error::last_os_error());}
        Ok(())
    });}
    let status=command.status()?;
    if status.success(){Ok(())} else {Err(io::Error::other(format!("Media player {status}")))}
}
