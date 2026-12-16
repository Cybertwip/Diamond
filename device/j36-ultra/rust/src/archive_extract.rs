// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Background extraction for both dashboards. Never launch a shell or run 7-Zip
//! against the user's actual directory tree.
use std::{
    ffi::{CString, OsStr, OsString},
    fs::{self, File, OpenOptions},
    io::{self, Read},
    os::unix::{ffi::{OsStrExt, OsStringExt}, fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt},
        io::AsRawFd, process::CommandExt},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{Arc, Mutex, atomic::{AtomicBool, AtomicU8, AtomicUsize, Ordering}},
    thread,
    time::{Duration, Instant},
};

#[cfg(feature = "touch-dashboard")]
const TOOL: &str = "/opt/diamond/runtime/usr/bin/7zz";
#[cfg(not(feature = "touch-dashboard"))]
const TOOL: &str = "/usb/system/bin/7zz";
const WORKER_GID: u32 = 65534;
const WORKER_UID: u32 = 65532; // Not the UID used by applications with access to the public volume.
const O_NOFOLLOW: i32 = 0x20000;
const O_NONBLOCK: i32 = 0x800;
const O_DIRECTORY: i32 = 0x10000;
const MAX_ENTRIES: usize = 32768;
const MAX_OUTPUT: u64 = 4 * 1024 * 1024 * 1024;
const MAX_FILE: u64 = 2 * 1024 * 1024 * 1024;
const TIME_LIMIT: Duration = Duration::from_secs(20 * 60);
const UNKNOWN: u8 = 255;
static SERIAL: AtomicUsize = AtomicUsize::new(0);

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum State { Preparing, Extracting(Option<u8>), Done(PathBuf), Failed(String) }

pub struct Job {
    phase: Arc<Phase>,
}
struct Phase {
    stop: AtomicBool,
    progress: AtomicU8,
    result: Mutex<Option<io::Result<PathBuf>>>,
    extracting: AtomicBool,
}

pub fn is_archive(path: &Path) -> bool {
    path.extension().and_then(OsStr::to_str).is_some_and(|extension| {
        ["7z","zip","rar","tar","gz","bz2","xz","zst","tgz","tbz","tbz2","txz","tzst"]
            .iter().any(|known| extension.eq_ignore_ascii_case(known))
    })
}

impl Job {
    pub fn start(path: &Path) -> io::Result<Self> {
        if !path.is_absolute() || !is_archive(path) || diamond_j36::library::private_path(path) {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "Not a supported archive"));
        }
        let path = path.to_owned();
        let phase = Arc::new(Phase { stop: AtomicBool::new(false), progress: AtomicU8::new(UNKNOWN),
            result: Mutex::new(None), extracting: AtomicBool::new(false) });
        let worker = Arc::clone(&phase);
        thread::Builder::new().name("diamond-archive".into()).spawn(move || {
            let result = extract(&path, &worker);
            *worker.result.lock().unwrap() = Some(result);
        })?;
        Ok(Self { phase })
    }

    pub fn poll(&mut self) -> State {
        match self.phase.result.lock().unwrap().as_ref() {
            Some(Ok(path)) => State::Done(path.clone()),
            Some(Err(error)) => State::Failed(error.to_string()),
            None if self.phase.extracting.load(Ordering::Acquire) => {
                let progress = self.phase.progress.load(Ordering::Relaxed);
                State::Extracting((progress != UNKNOWN).then_some(progress))
            }
            None => State::Preparing,
        }
    }
}
impl Drop for Job {
    fn drop(&mut self) { self.phase.stop.store(true, Ordering::Release); }
}

fn output_name(name: &OsStr) -> OsString {
    let bytes = name.as_bytes();
    let lower = bytes.to_ascii_lowercase();
    let end = [b".tar.gz".as_slice(),b".tar.bz2",b".tar.xz",b".tar.zst"].iter()
        .find_map(|suffix| lower.ends_with(suffix).then_some(bytes.len().saturating_sub(suffix.len())))
        .or_else(|| bytes.iter().rposition(|value| *value == b'.')).unwrap_or(bytes.len());
    if end == 0 || &bytes[..end] == b"." || &bytes[..end] == b".." {
        "Extracted".into()
    } else {
        // FAT and ext4 cap individual components. Keep space for a collision suffix,
        // avoid splitting UTF-8 where possible, and preserve non-UTF-8 local names.
        let end = if end <= 220 { end } else {
            (217..=220).rev().find(|&i| bytes[i] & 0xc0 != 0x80).unwrap_or(217)
        };
        OsString::from_vec(bytes[..end].to_vec())
    }
}

fn has_tar_layer(path: &Path) -> bool {
    let Some(name) = path.file_name().and_then(OsStr::to_str) else { return false; };
    let name = name.to_ascii_lowercase();
    [".tar.gz",".tar.bz2",".tar.xz",".tar.zst",".tgz",".tbz",".tbz2",".txz",".tzst"]
        .iter().any(|suffix| name.ends_with(suffix))
}

fn pinned_input(path: &Path) -> io::Result<File> {
    let file = OpenOptions::new().read(true).custom_flags(O_NOFOLLOW | O_NONBLOCK).open(path)?;
    if !file.metadata()?.is_file() {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "Archive is not a regular file"));
    }
    Ok(file)
}

struct StagedInput { file: File, _copy: Option<Temp> }
fn accessible_input(mut file: File, target: &Path, phase: &Phase, group: u32) -> io::Result<StagedInput> {
    let meta = file.metadata()?;
    if meta.mode() & 4 != 0 || meta.gid() == group && meta.mode() & 0o040 != 0 ||
        meta.uid() == WORKER_UID && meta.mode() & 0o400 != 0 {
        return Ok(StagedInput {file, _copy:None});
    }
    // Some apps save an archive with 0600. Keep its original permissions;
    // place a private readable copy in the reserved destination filesystem.
    use std::io::Write;
    let private = worker_destination(target, group)?;
    let path = private.0.join("source");
    let mut copy = OpenOptions::new().read(true).write(true).create_new(true).mode(0o640).open(&path)?;
    // SAFETY: copy pins the file descriptor for the duration of the call.
    if copy.metadata()?.gid() != group {
        checked(unsafe { fchown(copy.as_raw_fd(),u32::MAX,group) })?;
    }
    if copy.metadata()?.mode() & 0o040 == 0 {
        copy.set_permissions(fs::Permissions::from_mode(0o640))?;
    }
    let mut buffer = [0;64*1024];
    let mut total = 0u64;
    loop {
        if phase.stop.load(Ordering::Acquire) {
            return Err(io::Error::new(io::ErrorKind::Interrupted, "Extraction canceled"));
        }
        let bytes = file.read(&mut buffer)?;
        if bytes == 0 { break; }
        total += bytes as u64;
        if total > MAX_FILE { return Err(io::Error::other("Restricted archive exceeds the 2 GiB staging limit")); }
        copy.write_all(&buffer[..bytes])?;
    }
    Ok(StagedInput {file:copy,_copy:Some(private)})
}

fn fd_path(file: &File) -> PathBuf { PathBuf::from(format!("/proc/self/fd/{}", file.as_raw_fd())) }

struct Temp(PathBuf);
impl Temp {
    fn in_dir(parent: &Path, mode: u32) -> io::Result<Self> {
        for _ in 0..64 {
            let path = parent.join(format!(".diamond-extract-{}-{}", std::process::id(), SERIAL.fetch_add(1,Ordering::Relaxed)));
            match fs::DirBuilder::new().mode(mode).create(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(e) if e.kind()==io::ErrorKind::AlreadyExists => {},
                Err(e) => return Err(e),
            }
        }
        Err(io::Error::new(io::ErrorKind::AlreadyExists, "Could not reserve extraction directory"))
    }
}
impl Drop for Temp {
    fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
}

fn worker_destination(parent: &Path, group: u32) -> io::Result<Temp> {
    let dir = Temp::in_dir(parent, 0o770)?;
    let meta = fs::metadata(&dir.0)?;
    if meta.gid() != group {
        let path = c_path(&dir.0)?;
        // SAFETY: the C string is NUL terminated and remains alive for this call.
        checked(unsafe { chown(path.as_ptr(), u32::MAX, group) })?;
    }
    if meta.mode() & 0o070 != 0o070 { fs::set_permissions(&dir.0, fs::Permissions::from_mode(0o770))?; }
    Ok(dir)
}

struct Sandbox<'a> {
    executable: &'a Path,
    jail_parent: &'a Path,
    group: u32,
    #[cfg(test)]
    namespace_fixture: bool,
}

fn extract(path: &Path, phase: &Arc<Phase>) -> io::Result<PathBuf> {
    if !Path::new(TOOL).is_file() {
        return Err(io::Error::new(io::ErrorKind::NotFound, "7-Zip is missing; update the apps image"));
    }
    extract_with(path, phase, &Sandbox { executable: Path::new(TOOL), jail_parent: Path::new("/run"),
        group: WORKER_GID, #[cfg(test)] namespace_fixture: false })
}

fn storage_root(path: &Path) -> io::Result<PathBuf> {
    #[cfg(feature="touch-dashboard")]
    {
        let root = Path::new("/storage/Device");
        if path.starts_with(root) { return root.canonicalize(); }
    }
    #[cfg(not(feature="touch-dashboard"))]
    {
        let library = Path::new("/storage/Library");
        if path.starts_with(library) && Path::new("/storage-local").exists() {
            return library.canonicalize();
        }
        if let Some(volume) = diamond_j36::library::removable_root(path) {
            let metadata = fs::symlink_metadata(&volume)?;
            if metadata.is_dir() && metadata.dev()!=fs::metadata("/storage")?.dev() {
                return volume.canonicalize();
            }
        }
    }
    Err(io::Error::new(io::ErrorKind::PermissionDenied, "Extract only to a mounted, writable storage volume"))
}

fn extract_with(path: &Path, phase: &Arc<Phase>, sandbox: &Sandbox<'_>) -> io::Result<PathBuf> {
    let parent = path.parent().ok_or(io::ErrorKind::InvalidInput)?;
    let name = path.file_name().ok_or(io::ErrorKind::InvalidInput)?;
    let base = output_name(name);
    let canonical_parent = parent.canonicalize()?;
    #[cfg(test)]
    let check_storage = !sandbox.namespace_fixture;
    #[cfg(not(test))]
    let check_storage = true;
    if check_storage && (!canonical_parent.starts_with(storage_root(path)?) ||
        diamond_j36::library::private_path(&canonical_parent)) {
        return Err(io::Error::new(io::ErrorKind::PermissionDenied, "Archive is outside the storage volume"));
    }
    let directory = OpenOptions::new().read(true).custom_flags(O_DIRECTORY | O_NOFOLLOW).open(&canonical_parent)?;
    let target = fd_path(&directory);
    if target.canonicalize()? != canonical_parent {
        return Err(io::Error::new(io::ErrorKind::PermissionDenied, "Archive storage changed while opening"));
    }
    let workspace = Temp::in_dir(&target,0o700)?;
    let source = accessible_input(pinned_input(&target.join(name))?,&workspace.0,phase,sandbox.group)?;
    let stage = worker_destination(&workspace.0, sandbox.group)?;
    if has_tar_layer(path) {
        let layer = worker_destination(&workspace.0, sandbox.group)?;
        run_tool(phase, sandbox, &source.file, name, &layer.0, (0,45), false)?;
        let mut entries = fs::read_dir(&layer.0)?;
        let entry = entries.next().transpose()?.ok_or_else(|| io::Error::other("Compressed TAR was empty"))?;
        if entries.next().is_some() || !entry.file_type()?.is_file() {
            return Err(io::Error::other("Compressed TAR did not produce a single archive"));
        }
        // The second pass is explicitly TAR, regardless of the outer
        // compressor's original-filename metadata.
        let inner = pinned_input(&entry.path())?;
        run_tool(phase, sandbox, &inner, OsStr::new("contents.tar"), &stage.0, (45,54), true)?;
    } else {
        run_tool(phase, sandbox, &source.file, name, &stage.0, (0,99), false)?;
    }
    inspect(&stage.0, true)?;
    if phase.stop.load(Ordering::Acquire) { return Err(io::Error::new(io::ErrorKind::Interrupted, "Extraction canceled")); }
    publish(&stage.0, &target, parent, &base)
}

fn publish(stage: &Path, target: &Path, display: &Path, base: &OsStr) -> io::Result<PathBuf> {
    let old = c_path(stage)?;
    for index in 1..=100 {
        let mut leaf = base.to_owned();
        if index > 1 { leaf.push(format!(" ({index})")); }
        let new = c_path(&target.join(&leaf))?;
        // RENAME_NOREPLACE: never replace a pre-existing folder, even
        // if another program creates it after the extraction started.
        #[cfg(target_arch="arm")]
        const RENAMEAT2: std::ffi::c_long = 382;
        #[cfg(target_arch="aarch64")]
        const RENAMEAT2: std::ffi::c_long = 276;
        #[cfg(target_arch="x86_64")]
        const RENAMEAT2: std::ffi::c_long = 316;
        // SAFETY: no raw pointers outlive their C strings; AT_FDCWD is used with absolute paths.
        let rc = unsafe { syscall(RENAMEAT2, -100i32, old.as_ptr(), -100i32, new.as_ptr(), 1u32) };
        if rc == 0 { return Ok(display.join(leaf)); }
        let error = io::Error::last_os_error();
        if error.kind()!=io::ErrorKind::AlreadyExists { return Err(error); }
    }
    Err(io::Error::new(io::ErrorKind::AlreadyExists, "No unused destination folder name"))
}

fn inspect(dir: &Path, final_pass: bool) -> io::Result<()> {
    fn walk(dir: &Path, depth: usize, size: &mut u64, count: &mut usize, final_pass: bool) -> io::Result<()> {
        if depth > 48 { return Err(io::Error::other("Archive folders are too deeply nested")); }
        let pinned = OpenOptions::new().read(true).custom_flags(O_DIRECTORY|O_NOFOLLOW).open(dir)?;
        for item in fs::read_dir(fd_path(&pinned))? {
            let entry = item?;
            *count += 1;
            if *count > MAX_ENTRIES { return Err(io::Error::other("Archive has too many entries")); }
            match entry.file_type()? {
                t if t.is_dir() => walk(&entry.path(), depth+1, size, count, final_pass)?,
                t if t.is_file() => {
                    let meta = entry.metadata()?;
                    *size = size.saturating_add(meta.len());
                    if *size > MAX_OUTPUT { return Err(io::Error::other("Archive output exceeds the size limit")); }
                    if final_pass && meta.nlink() > 1 { return Err(io::Error::other("Archive contains a hard link")); }
                    if final_pass && meta.mode() & 0o7000 != 0 {
                        return Err(io::Error::other("Archive contains privileged permission bits"));
                    }
                }
                _ if final_pass => return Err(io::Error::other("Archive contains a link or special file")),
                _ => {},
            }
        }
        Ok(())
    }
    walk(dir, 0, &mut 0, &mut 0, final_pass)
}

fn progress_value(line: &[u8]) -> Option<u8> {
    let start = line.iter().position(|value| !value.is_ascii_whitespace()).unwrap_or(line.len());
    let data = &line[start..];
    let digits = data.iter().take_while(|value| value.is_ascii_digit()).count();
    if digits == 0 || digits > 3 || data.get(digits) != Some(&b'%') { return None; }
    std::str::from_utf8(&data[..digits]).ok()?.parse::<u8>().ok().filter(|&n| n <= 100)
}

fn read_progress(mut reader: impl Read, phase: &Phase, range: (u8,u8)) {
    let mut buffer = [0;4096];
    let mut head = [0;24];
    let mut length = 0;
    while let Ok(count) = reader.read(&mut buffer) {
        if count == 0 { break; }
        for value in &buffer[..count] {
            if matches!(*value, b'\r'|b'\n'|8) { length = 0; continue; }
            if length < head.len() { head[length] = *value; length += 1; }
            if *value == b'%' {
                if let Some(percent) = progress_value(&head[..length]) {
                    let progress = range.0 + (u16::from(percent) * u16::from(range.1) / 100) as u8;
                    // Only this reader writes the meter; the next layer
                    // starts after this one has joined.
                    let previous = phase.progress.load(Ordering::Relaxed);
                    if previous == UNKNOWN || progress > previous {
                        phase.progress.store(progress, Ordering::Relaxed);
                    }
                }
            }
        }
    }
}

fn run_tool(phase: &Arc<Phase>, sandbox: &Sandbox<'_>, archive: &File, name: &OsStr, stage: &Path,
            range: (u8,u8), tar_only: bool) -> io::Result<()> {
    // Dashboard previews can run on macOS. The extraction sandbox needs Linux.
    if !cfg!(target_os = "linux") {
        return Err(io::Error::new(io::ErrorKind::Unsupported, "Archive extraction requires Linux namespaces"));
    }
    if phase.stop.load(Ordering::Acquire) { return Err(io::Error::new(io::ErrorKind::Interrupted,"Extraction canceled")); }
    let jail = Temp::in_dir(sandbox.jail_parent, 0o755)?;
    fs::set_permissions(&jail.0, fs::Permissions::from_mode(0o755))?;
    for directory in ["bin","archive","out"] {
        let path = jail.0.join(directory);
        fs::create_dir(&path)?;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o755))?;
    }
    let jail_input = jail.0.join("archive").join(name);
    File::create(&jail_input)?;
    File::create(jail.0.join("bin/7zz"))?;
    let jail_root = c_path(&jail.0)?;
    // An inherited fd's mount belongs to the original namespace. Bind its
    // resolved pathname in the new namespace, then verify the mounted inode
    // against the retained fd before executing anything.
    let source = c_path(&fs::canonicalize(fd_path(archive))?)?;
    let source_id = stat_identity(archive.as_raw_fd(), c"", 0x1000)?;
    let stage_fd = OpenOptions::new().read(true).custom_flags(O_DIRECTORY|O_NOFOLLOW).open(stage)?;
    let stage_id = stat_identity(stage_fd.as_raw_fd(), c"", 0x1000)?;
    let stage_mount = c_path(&fs::canonicalize(fd_path(&stage_fd))?)?;
    let input = c_path(&jail_input)?;
    let exe = c_path(&jail.0.join("bin/7zz"))?;
    let out = c_path(&jail.0.join("out"))?;
    let launcher = c_path(sandbox.executable)?;
    #[cfg(test)]
    let namespace_fixture = sandbox.namespace_fixture;
    let name = Path::new("/archive").join(name);
    let parent_pid = std::process::id() as i32;
    let mut command = Command::new("/bin/7zz");
    command.args(["x","-y","-bso0","-bse0","-bsp1","-mmt=1","-o/out"]);
    if tar_only { command.arg("-ttar"); }
    command.arg("--").arg(name).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null())
        .env_clear().env("PATH","/bin").env("HOME","/").env("LANG","C.UTF-8");
    // SAFETY: only async-signal-safe Linux syscalls/libc wrappers with prebuilt
    // C strings and integer arguments run between fork and exec.
    unsafe {
        command.pre_exec(move || {
            checked(unshare(0x0002_0000 | 0x4000_0000))?; // mount + network namespaces
            checked(mount(std::ptr::null(), c"/".as_ptr(), std::ptr::null(), MS_REC|MS_PRIVATE, std::ptr::null()))?;
            bind(&launcher,&exe,true,false)?;
            bind(&source,&input,true,true)?;
            bind(&stage_mount,&out,false,true)?;
            if stat_identity(-100,&input,0)? != source_id || stat_identity(-100,&out,0)? != stage_id {
                return Err(io::Error::from_raw_os_error(116)); // ESTALE
            }
            checked(chroot(jail_root.as_ptr()))?;
            checked(chdir(c"/out".as_ptr()))?;
            #[cfg(test)]
            if !namespace_fixture { drop_ids()?; }
            #[cfg(not(test))]
            drop_ids()?;
            checked(prctl(38, 1usize, 0usize, 0usize, 0usize))?; // no_new_privs
            checked(prctl(1, 9usize, 0usize, 0usize, 0usize))?; // kill on dashboard worker death
            if getppid()!=parent_pid { return Err(io::Error::from_raw_os_error(4)); }
            checked(setrlimit(1,&Limits::both(MAX_FILE)))?;
            checked(setrlimit(4,&Limits::both(0)))?;
            checked(setrlimit(7,&Limits::both(64)))?;
            checked(setrlimit(9,&Limits::both(384*1024*1024)))?;
            Ok(())
        });
    }
    let mut child = command.spawn().map_err(|error|
        io::Error::new(error.kind(),format!("Could not start isolated 7-Zip: {error}")))?;
    phase.extracting.store(true,Ordering::Release);
    let stdout = child.stdout.take().expect("7-Zip stdout pipe");
    let meter = Arc::clone(phase);
    let progress = thread::Builder::new().name("diamond-archive-meter".into()).spawn(move || read_progress(stdout,&meter,range));
    if let Err(error) = progress {
        let _ = child.kill();
        let _ = child.wait();
        return Err(error);
    }
    let now = Instant::now();
    let mut next_check = now + Duration::from_secs(2);
    let result = (|| -> io::Result<()> {
        loop {
            if phase.stop.load(Ordering::Acquire) { return Err(io::Error::new(io::ErrorKind::Interrupted,"Extraction canceled")); }
            if let Some(status) = child.try_wait()? {
                return if status.success() { Ok(()) }
                    else { Err(io::Error::other("7-Zip could not extract this archive (invalid, encrypted, unsupported, out of space, or over the size limit)")) };
            }
            let at = Instant::now();
            if at.duration_since(now) > TIME_LIMIT { return Err(io::Error::new(io::ErrorKind::TimedOut, "Archive extraction timed out")); }
            if at >= next_check {
                next_check = at + Duration::from_secs(2);
                // Output is a pinned, private sibling on the destination mount.
                // Avoid following any intermediate links during inspection.
                inspect(stage, false)?;
            }
            thread::sleep(Duration::from_millis(75));
        }
    })();
    if result.is_err() { let _ = child.kill(); let _ = child.wait(); }
    let _ = progress.unwrap().join();
    result
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Identity { inode:u64, major:u32, minor:u32 }

fn stat_identity(fd: i32, path: &std::ffi::CStr, flags: i32) -> io::Result<Identity> {
    #[cfg(target_arch="arm")]
    const STATX:c_long = 397;
    #[cfg(target_arch="aarch64")]
    const STATX:c_long = 291;
    #[cfg(target_arch="x86_64")]
    const STATX:c_long = 332;
    // Linux's struct statx uses the same layout on ARMhf and 64-bit hosts.
    #[repr(C,align(8))]
    struct Statx([u8;256]);
    let mut result = Statx([0;256]);
    // SAFETY: statx writes one aligned 256-byte struct to the supplied buffer.
    checked(unsafe { syscall(STATX,fd,path.as_ptr(),flags,0x100u32,&mut result) } as i32)?;
    let storage = result.0;
    if u32::from_ne_bytes(storage[..4].try_into().unwrap()) & 0x100 == 0 {
        return Err(io::Error::from_raw_os_error(95));
    }
    Ok(Identity{inode:u64::from_ne_bytes(storage[32..40].try_into().unwrap()),
        major:u32::from_ne_bytes(storage[136..140].try_into().unwrap()),
        minor:u32::from_ne_bytes(storage[140..144].try_into().unwrap())})
}

fn c_path(path: &Path) -> io::Result<CString> {
    CString::new(path.as_os_str().as_bytes()).map_err(|_| io::ErrorKind::InvalidInput.into())
}
fn checked(rc: i32) -> io::Result<()> {
    if rc<0 { Err(io::Error::last_os_error()) } else { Ok(()) }
}

use std::ffi::{c_char, c_int, c_long, c_ulong, c_void};
const MS_RDONLY:c_ulong = 1;
const MS_NOSUID:c_ulong = 2;
const MS_NODEV:c_ulong = 4;
const MS_NOEXEC:c_ulong = 8;
const MS_REMOUNT:c_ulong = 32;
const MS_BIND:c_ulong = 4096;
const MS_REC:c_ulong = 16384;
const MS_PRIVATE:c_ulong = 1 << 18;
#[repr(C)]
struct Limits { current: u64, maximum: u64 }
impl Limits { fn both(value: u64) -> Self { Self { current:value, maximum:value } } }

unsafe fn drop_ids() -> io::Result<()> {
    checked(setgroups(0,std::ptr::null()))?;
    checked(setgid(WORKER_GID))?;
    checked(setuid(WORKER_UID))
}

unsafe fn bind(from: &CString, to: &CString, readonly: bool, noexec: bool) -> io::Result<()> {
    checked(mount(from.as_ptr(),to.as_ptr(),std::ptr::null(),MS_BIND,std::ptr::null()))?;
    let flags = MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV |
        if readonly {MS_RDONLY} else {0} | if noexec {MS_NOEXEC} else {0};
    checked(mount(std::ptr::null(),to.as_ptr(),std::ptr::null(),flags,std::ptr::null()))
}

extern "C" {
    fn unshare(flags: c_int) -> c_int;
    fn mount(source:*const c_char,target:*const c_char,kind:*const c_char,flags:c_ulong,data:*const c_void) -> c_int;
    fn chroot(path:*const c_char) -> c_int;
    fn chdir(path:*const c_char) -> c_int;
    fn chown(path:*const c_char,owner:u32,group:u32) -> c_int;
    fn fchown(fd:c_int,owner:u32,group:u32) -> c_int;
    fn setgroups(count:usize,groups:*const u32) -> c_int;
    fn setgid(group:u32) -> c_int;
    fn setuid(user:u32) -> c_int;
    fn setrlimit(resource:c_int,limits:*const Limits) -> c_int;
    fn getppid() -> c_int;
    fn prctl(option:c_int, ...) -> c_int;
    fn syscall(number:c_long, ...) -> c_long;
}

#[cfg(test)]
mod tests {
    use super::*;

    fn phase() -> Arc<Phase> {
        Arc::new(Phase{stop:AtomicBool::new(false),progress:AtomicU8::new(UNKNOWN),
            result:Mutex::new(None),extracting:AtomicBool::new(false)})
    }

    #[test]
    fn recognized_types_and_names_do_not_require_content_reads() {
        for path in ["report.ZIP","photos.7z","film.RAR","doc.tar.gz","small.txz","bytes.bz2"] {
            assert!(is_archive(Path::new(path)), "{path}");
        }
        assert!(!is_archive(Path::new("not.zip.exe")));
        assert_eq!(output_name(OsStr::new("photos.TAR.GZ")), "photos");
        assert_eq!(output_name(OsStr::new(".zip")), "Extracted");
        assert_eq!(output_name(OsStr::new("..zip")), "Extracted");
        assert!(output_name(OsStr::new(&format!("{}.zip","界".repeat(100)))).to_str().is_some());
    }

    #[test]
    fn progress_is_bounded_monotone_and_not_confused_by_entry_names() {
        let phase = phase();
        read_progress(b"  4%\r 31% photos/100% done\r 12%\r 103%\r".as_slice(), &phase, (0,45));
        assert_eq!(phase.progress.load(Ordering::Relaxed),13);
        read_progress(b" 88%\x08\x08\x08 100%\r".as_slice(), &phase, (45,54));
        assert_eq!(phase.progress.load(Ordering::Relaxed),99);
        assert_eq!(progress_value(b"name with 100%"), None);
    }

    #[test]
    fn rejects_links_and_never_replaces_destination() {
        let root = Temp::in_dir(&std::env::temp_dir(),0o700).unwrap();
        let stage = Temp::in_dir(&root.0,0o700).unwrap();
        let file = stage.0.join("regular");
        fs::write(&file, b"content").unwrap();
        std::os::unix::fs::symlink(Path::new("regular"), stage.0.join("link")).unwrap();
        assert!(inspect(&stage.0, true).is_err());
        fs::remove_file(stage.0.join("link")).unwrap();
        fs::hard_link(&file,stage.0.join("hard-link")).unwrap();
        assert!(inspect(&stage.0,true).is_err());
        fs::remove_file(stage.0.join("hard-link")).unwrap();
        inspect(&stage.0,true).unwrap();
        let existing = root.0.join("archive");
        fs::create_dir(&existing).unwrap();
        fs::write(existing.join("existing"),b"original").unwrap();
        let published = publish(&stage.0,&root.0,&root.0,OsStr::new("archive")).unwrap();
        assert_eq!(published,root.0.join("archive (2)"));
        assert_eq!(fs::read(existing.join("existing")).unwrap(),b"original");
        assert_eq!(fs::read(published.join("regular")).unwrap(),b"content");
    }

    /// Explicitly run in a mapped private mount/network namespace:
    /// unshare -Urnm env DIAMOND_TEST_STATIC_7ZZ=/abs/7zz cargo test … -- --ignored real_7zip
    #[test]
    #[ignore = "needs static host 7-Zip and a private Linux user/mount/network namespace"]
    fn real_7zip_extracts_zip_7z_tar_gzip_and_keeps_the_source() {
        let executable = std::env::var_os("DIAMOND_TEST_STATIC_7ZZ").map(PathBuf::from)
            .expect("set DIAMOND_TEST_STATIC_7ZZ to a static 7-Zip binary");
        let root = Temp::in_dir(&std::env::temp_dir(),0o755).unwrap();
        let input = root.0.join("input");
        fs::create_dir(&input).unwrap();
        fs::write(input.join("notes.txt"),b"Native archive contents.\n").unwrap();
        let sandbox = Sandbox { executable:&executable, jail_parent:&root.0, group:0, namespace_fixture:true };
        for (suffix,kind) in [("zip","zip"),("7z","7z"),("tar.gz","tar")] {
            let archive = root.0.join(format!("example.{suffix}"));
            let mut create = if kind == "tar" {
                let mut command = Command::new("/bin/tar");
                command.arg("-czf").arg(&archive).arg("notes.txt");
                command
            } else {
                let mut command = Command::new(&executable);
                command.args(["a",&format!("-t{kind}")]).arg(&archive).arg("notes.txt");
                command
            };
            assert!(create.current_dir(&input).stdout(Stdio::null()).status().unwrap().success());
            let original = fs::read(&archive).unwrap();
            if kind == "zip" { fs::set_permissions(&archive,fs::Permissions::from_mode(0o600)).unwrap(); }
            let output = extract_with(&archive,&phase(),&sandbox).unwrap();
            assert_eq!(fs::read(output.join("notes.txt")).unwrap(),b"Native archive contents.\n");
            assert_eq!(fs::read(&archive).unwrap(),original);
        }
        let invalid = root.0.join("bad.zip");
        fs::write(&invalid,b"not an archive").unwrap();
        assert!(extract_with(&invalid,&phase(),&sandbox).is_err());
        assert!(!root.0.join("bad").exists());
        assert!(fs::read_dir(&root.0).unwrap().all(|item|
            !item.unwrap().file_name().as_bytes().starts_with(b".diamond-extract-")));
    }
}
