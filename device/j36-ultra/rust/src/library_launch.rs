// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use diamond_j36::{layout, library, virtua};
use std::{fs::{self,File}, io::{self,Write}, os::{fd::{AsRawFd,BorrowedFd},unix::{fs::{DirBuilderExt,PermissionsExt},process::CommandExt}},
    path::{Path,PathBuf}, process::{Command,ExitStatus}, time::{Duration,Instant}};

extern "C" { fn flock(fd:i32, mode:i32)->i32; fn fcntl(fd:i32, cmd:i32, ...)->i32; }
struct Generation { dir: PathBuf, _lock: File }
impl Drop for Generation { fn drop(&mut self) { let _ = fs::remove_dir_all(&self.dir); } }
impl Generation {
    fn new() -> io::Result<Self> {
        let backing=Path::new(layout::SD_DEPLOY);
        let base=if backing.is_dir() { backing.join("game-sessions") }
            else { PathBuf::from("/run/diamond-game-sessions") };
        match fs::DirBuilder::new().mode(0o700).create(&base) {
            Err(e) if e.kind()!=io::ErrorKind::AlreadyExists => return Err(e),
            _ => {}
        }
        let store=File::open(&base)?;
        if unsafe { flock(store.as_raw_fd(),2) } != 0 { return Err(io::Error::last_os_error()); }
        for entry in fs::read_dir(&base)?.flatten() {
            if entry.file_type()?.is_dir() && entry.file_name().as_encoded_bytes().iter().all(u8::is_ascii_digit) {
                let stale=File::open(entry.path())?;
                if unsafe { flock(stale.as_raw_fd(),2|4) } == 0 { fs::remove_dir_all(entry.path())?; }
            }
        }
        let dir=base.join(std::process::id().to_string());
        fs::create_dir(&dir)?;
        let lock=File::open(&dir)?;
        if unsafe { flock(lock.as_raw_fd(),2) } != 0 { return Err(io::Error::last_os_error()); }
        Ok(Self { dir,_lock:lock })
    }
}
fn copy_folder(source: &Path, destination: &Path, image: Option<&Path>, depth: usize, progress: &mut impl FnMut()->io::Result<()>) -> io::Result<()> {
    if depth>32 { return Err(io::ErrorKind::InvalidData.into()); }
    let entries = match image {
        Some(image) => virtua::list(image,source,Path::new("/share"))?,
        None => fs::read_dir(source)?.filter_map(|item| match item.and_then(|e| Ok((e.path(),e.file_type()?))) {
            Ok((p,t)) if t.is_file() || t.is_dir() => Some(Ok((p,t.is_dir()))),
            Ok(_) => None,
            Err(e) => Some(Err(e)),
        }).collect::<io::Result<Vec<_>>>()?,
    };
    for (path,dir) in entries {
        let name=path.file_name().ok_or(io::ErrorKind::InvalidData)?;
        if name.as_encoded_bytes().starts_with(b"._") || name==".Trashes" || name==".Spotlight-V100" || name==".fseventsd" { continue; }
        let target=destination.join(name);
        if dir { fs::create_dir(&target)?; copy_folder(&path,&target,image,depth+1,progress)?; }
        else if let Some(image)=image {
            virtua::copy_file(image,&path,Path::new("/share"), File::create_new(target)?,&mut *progress)?;
        } else {
            library::checked_local(&path)?;
            fs::copy(&path,&target)?;
        }
        progress()?;
    }
    Ok(())
}
pub fn run(path: &Path, dynamic: bool) -> io::Result<ExitStatus> {
    if !library::accepts(path,Path::new(library::GAMES)) { return Err(io::ErrorKind::PermissionDenied.into()); }
    let shared=path.starts_with("/share") && library::image_available();
    if !shared { library::checked_local(path)?; }
    let parent=path.parent().ok_or(io::ErrorKind::InvalidInput)?;
    let root=if path.starts_with(library::GAMES) { Path::new(library::GAMES) }
        else if path.starts_with(library::DOWNLOADS) { Path::new(library::DOWNLOADS) }
        else { path.ancestors().find(|p| p.parent()==Some(Path::new("/storage"))).ok_or(io::ErrorKind::InvalidInput)? };
    let base=parent.strip_prefix(root).ok().and_then(|p| p.components().next())
        .map(|p| root.join(p)).unwrap_or_else(|| parent.to_owned());
    let relative=path.strip_prefix(&base).map_err(|_| io::ErrorKind::InvalidInput)?;
    let staging;
    let folder = if shared || (!dynamic && path.starts_with("/storage")) {
        staging=Generation::new()?;
        let mut last=Instant::now();
        let mut control=if dynamic { Some(File::from(unsafe { BorrowedFd::borrow_raw(0) }.try_clone_to_owned()?)) } else { None };
        copy_folder(&base,&staging.dir,shared.then(|| Path::new(layout::share_image())),0,&mut || {
            if last.elapsed()>=Duration::from_secs(1) {
                if let Some(c)=control.as_mut() { c.write_all(b"L\n")?; }
                last=Instant::now();
            }
            Ok(())
        })?;
        fs::set_permissions(staging.dir.join(relative),fs::Permissions::from_mode(0o755))?;
        &staging.dir
    } else { &base };
    let program=folder.join(relative);
    let mut cmd;
    let handle;
    if dynamic {
        handle = File::open(folder)?;
        let fd=handle.as_raw_fd();
        cmd=Command::new(layout::app_runner());
        cmd.arg("library-game").arg(relative).arg(fd.to_string());
        unsafe { cmd.pre_exec(move || if fcntl(fd,2,0)<0 { Err(io::Error::last_os_error()) } else { Ok(()) }); }
    } else {
        cmd=Command::new(&program);
        cmd.current_dir(program.parent().unwrap_or(folder));
    }
    if !shared && (dynamic || !path.starts_with("/storage")) { return Err(cmd.exec()); }
    let parent_pid=std::process::id() as i32;
    unsafe { cmd.pre_exec(move || {
        extern "C" { fn prctl(option:i32, ...)->i32; fn getppid()->i32; }
        if prctl(1,9usize,0usize,0usize,0usize)!=0 || getppid()!=parent_pid { return Err(io::Error::last_os_error()); }
        Ok(())
    }); }
    cmd.status()
}
