// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use mixos_j36::{layout, library, virtua};
use std::{
    fs::File, io::{self, BufRead, BufReader, Read, Write}, net::{TcpListener,TcpStream,UdpSocket},
    os::{fd::AsRawFd,unix::{fs::FileExt,process::CommandExt}}, path::Path, process::Command,
    sync::{Arc,Mutex,atomic::{AtomicUsize,Ordering}}, thread, time::Duration,
};

enum Source { Shared(virtua::MediaFile), Local(File,u64) }
impl Source {
    fn size(&self)->u64 { match self { Self::Shared(f)=>f.size(), Self::Local(_,size)=>*size } }
    fn read_at(&mut self, data:&mut [u8], pos:u64)->io::Result<usize> {
        match self { Self::Shared(f)=>f.read_at(data,pos), Self::Local(f,_)=>f.read_at(data,pos) }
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
    peer.set_write_timeout(Some(Duration::from_secs(5)))?;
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
    let input=if path.starts_with("/share") {
        if !super::image_browsable() {return Err(io::ErrorKind::NotFound.into());}
        Source::Shared(virtua::MediaFile::open(Path::new(layout::share_image()),path)?)
    } else {
        library::checked_local(path)?;
        let file=File::open(path)?;
        let size=file.metadata()?.len();
        Source::Local(file,size)
    };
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
