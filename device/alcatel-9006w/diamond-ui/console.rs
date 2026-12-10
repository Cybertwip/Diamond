// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Keep fbcon from drawing over the Alcatel framebuffer dashboard. This only
// changes the current VT's display mode; printk and the persistent console
// keep recording normally. No VT switching or device-node creation occurs.

use std::{
    fs::{self, File, OpenOptions},
    io,
    path::Path,
    os::{fd::AsRawFd, raw::{c_int, c_ulong}, unix::fs::{FileTypeExt, OpenOptionsExt}},
};

const KDSETMODE: c_ulong = 0x4b3a;
const KDGETMODE: c_ulong = 0x4b3b;
const KD_TEXT: c_int = 0;
const KD_GRAPHICS: c_int = 1;
const O_NOCTTY: c_int = 0x100;

extern "C" {
    fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int;
}

// Keep the state transition shared between the real Linux calls and the
// tests. Tests never open the host's VT or change its display mode.
pub(super) trait ConsoleOps {
    type Device;
    fn open(&mut self) -> io::Result<Self::Device>;
    fn is_character_device(&mut self, device: &Self::Device) -> io::Result<bool>;
    fn get_mode(&mut self, device: &Self::Device) -> io::Result<c_int>;
    fn set_mode(&mut self, device: &Self::Device, mode: c_int) -> io::Result<()>;
}

pub(super) struct LinuxConsole;

impl ConsoleOps for LinuxConsole {
    type Device = File;

    fn open(&mut self) -> io::Result<File> {
        // Linux resolves tty0 to the foreground VT at open. Keeping this fd
        // restores the same VT, without making it our controlling terminal.
        OpenOptions::new().read(true).write(true).custom_flags(O_NOCTTY).open("/dev/tty0")
    }

    fn is_character_device(&mut self, file: &File) -> io::Result<bool> {
        Ok(file.metadata()?.file_type().is_char_device())
    }

    fn get_mode(&mut self, file: &File) -> io::Result<c_int> {
        let mut mode = -1;
        if unsafe { ioctl(file.as_raw_fd(), KDGETMODE, &mut mode) } < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(mode)
    }

    fn set_mode(&mut self, file: &File, mode: c_int) -> io::Result<()> {
        // KDSETMODE takes an integer value, unlike KDGETMODE's int pointer.
        if unsafe { ioctl(file.as_raw_fd(), KDSETMODE, mode as c_ulong) } < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }
}

pub(super) struct GraphicsConsole<O: ConsoleOps> {
    ops: O,
    device: O::Device,
    previous_mode: c_int,
}

fn unsupported_vt(error: &io::Error) -> bool {
    // The previously working stock kernel has no CONFIG_VT. Its absent or
    // unsupported tty0 must not prevent the legacy framebuffer UI from booting.
    matches!(error.raw_os_error(), Some(2 | 19 | 25))
        || error.kind() == io::ErrorKind::NotFound
}

fn acquire<O: ConsoleOps>(mut ops: O) -> io::Result<Option<GraphicsConsole<O>>> {
    let device = match ops.open() {
        Ok(device) => device,
        Err(error) if unsupported_vt(&error) => return Ok(None),
        Err(error) => return Err(error),
    };
    if !ops.is_character_device(&device)? {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "tty0 is not a character device"));
    }
    let previous_mode = match ops.get_mode(&device) {
        Ok(mode) => mode,
        Err(error) if unsupported_vt(&error) => return Ok(None),
        Err(error) => return Err(error),
    };
    match previous_mode {
        KD_TEXT => {
            ops.set_mode(&device, KD_GRAPHICS)?;
            Ok(Some(GraphicsConsole { ops, device, previous_mode }))
        }
        // We did not take over this graphics mode, so must not restore it.
        KD_GRAPHICS => Ok(None),
        _ => Err(io::Error::new(io::ErrorKind::InvalidData, "tty0 reported an unsupported display mode")),
    }
}

// The verified mainline image has fbcon disabled. A dummy-only VT plus a
// lit backlight means there is no console writer to retire. Skip BOTH the
// KD_GRAPHICS switch (which can blank) and redundant FBIOBLANK in this case.
// Any missing/unknown sysfs evidence falls back to the existing guarded path.
pub(super) fn can_keep_scanout(id: &str, sys: &Path) -> bool {
    fn checked(id: &str, sys: &Path) -> io::Result<bool> {
        if id != "msmdrmfb" { return Ok(false); }
        let compatible = fs::read(sys.join("firmware/devicetree/base/compatible"))?;
        if !compatible.split(|b| *b == 0).any(|v| v == b"alcatel,9006w") {
            return Ok(false);
        }
        let mut dummy = false;
        for entry in fs::read_dir(sys.join("class/vtconsole"))? {
            let entry = entry?;
            if !entry.file_name().to_string_lossy().starts_with("vtcon") { continue; }
            let name = fs::read_to_string(entry.path().join("name"))?;
            if !matches!(name.trim(), "(S) dummy device" | "(M) dummy device" | "dummy device") {
                return Ok(false);
            }
            dummy = true;
        }
        let backlight = sys.join("class/backlight/backlight");
        let power = fs::read_to_string(backlight.join("bl_power"))?;
        let brightness = fs::read_to_string(backlight.join("actual_brightness"))?;
        Ok(dummy && power.trim() == "0" && brightness.trim().parse::<u32>().map_or(false, |v| v > 0))
    }
    checked(id, sys).unwrap_or(false)
}

pub(super) fn acquire_and_unblank<O: ConsoleOps>(
    ops: O, unblank: impl FnOnce() -> io::Result<()>,
) -> io::Result<Option<GraphicsConsole<O>>> {
    let console = acquire(ops)?;
    // Entering graphics invokes the VT's blank callback. Explicitly unblank
    // the framebuffer after takeover, before the first dashboard presentation.
    // An unblank error drops this local guard and restores the previous mode.
    unblank()?;
    Ok(console)
}

impl<O: ConsoleOps> Drop for GraphicsConsole<O> {
    fn drop(&mut self) {
        if let Err(error) = self.ops.set_mode(&self.device, self.previous_mode) {
            eprintln!("Diamond: could not restore the previous VT display mode: {error}");
        }
    }
}

// Drop restores mode on ordinary return/error paths. This release uses
// panic=abort, and no signal handler is installed here: SIGTERM, a fatal signal,
// panic abort or SIGKILL do not guarantee restoration. The guard does not claim
// crash recovery or change the independent USB console/persistent logger.

#[cfg(test)]
mod tests {
    use super::*;
    use std::{cell::RefCell, rc::Rc};

    #[test]
    fn retain_only_known_lit_alcatel_scanout_with_dummy_console() {
        let root = std::env::temp_dir().join(format!("diamond-console-{}", std::process::id()));
        let vt = root.join("class/vtconsole/vtcon0");
        let light = root.join("class/backlight/backlight");
        let dt = root.join("firmware/devicetree/base");
        fs::create_dir_all(&vt).unwrap(); fs::create_dir_all(&light).unwrap(); fs::create_dir_all(&dt).unwrap();
        fs::write(dt.join("compatible"), b"alcatel,9006w\0qcom,msm8916\0").unwrap();
        fs::write(vt.join("name"), "(S) dummy device\n").unwrap();
        fs::write(light.join("bl_power"), "0\n").unwrap();
        fs::write(light.join("actual_brightness"), "8\n").unwrap();
        assert!(can_keep_scanout("msmdrmfb", &root));
        assert!(!can_keep_scanout("unknown", &root));
        fs::write(vt.join("name"), "(M) frame buffer device\n").unwrap();
        assert!(!can_keep_scanout("msmdrmfb", &root));
        fs::write(vt.join("name"), "(S) dummy device\n").unwrap();
        fs::write(light.join("actual_brightness"), "0\n").unwrap();
        assert!(!can_keep_scanout("msmdrmfb", &root));
        fs::remove_file(light.join("bl_power")).unwrap();
        assert!(!can_keep_scanout("msmdrmfb", &root));
        fs::remove_dir_all(root).unwrap();
    }

    type Trace = Rc<RefCell<Vec<String>>>;

    struct Device(Trace);
    impl Drop for Device {
        fn drop(&mut self) { self.0.borrow_mut().push("close".into()); }
    }

    struct FakeConsole {
        trace: Trace,
        character: bool,
        mode: c_int,
        open_errno: Option<c_int>,
        get_errno: Option<c_int>,
        set_errno: Option<c_int>,
    }

    impl FakeConsole {
        fn new(mode: c_int) -> (Self, Trace) {
            let trace = Rc::new(RefCell::new(Vec::new()));
            (Self { trace: trace.clone(), character: true, mode,
                open_errno: None, get_errno: None, set_errno: None }, trace)
        }
    }

    impl ConsoleOps for FakeConsole {
        type Device = Device;
        fn open(&mut self) -> io::Result<Device> {
            self.trace.borrow_mut().push("open".into());
            if let Some(errno) = self.open_errno { return Err(io::Error::from_raw_os_error(errno)); }
            Ok(Device(self.trace.clone()))
        }
        fn is_character_device(&mut self, _: &Device) -> io::Result<bool> {
            self.trace.borrow_mut().push("character".into());
            Ok(self.character)
        }
        fn get_mode(&mut self, _: &Device) -> io::Result<c_int> {
            self.trace.borrow_mut().push("get".into());
            if let Some(errno) = self.get_errno { return Err(io::Error::from_raw_os_error(errno)); }
            Ok(self.mode)
        }
        fn set_mode(&mut self, _: &Device, mode: c_int) -> io::Result<()> {
            self.trace.borrow_mut().push(format!("set:{mode}"));
            if let Some(errno) = self.set_errno { return Err(io::Error::from_raw_os_error(errno)); }
            self.mode = mode;
            Ok(())
        }
    }

    fn unblank(trace: &Trace, errno: Option<c_int>) -> io::Result<()> {
        trace.borrow_mut().push("unblank".into());
        if let Some(errno) = errno { return Err(io::Error::from_raw_os_error(errno)); }
        Ok(())
    }

    #[test]
    fn text_takeover_precedes_unblank_and_restore_precedes_close() {
        let (ops, trace) = FakeConsole::new(KD_TEXT);
        let guard = acquire_and_unblank(ops, || unblank(&trace, None)).unwrap();
        assert!(guard.is_some());
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "set:1", "unblank"]);
        drop(guard);
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "set:1", "unblank", "set:0", "close"]);
    }

    #[test]
    fn preexisting_graphics_is_neither_changed_nor_restored() {
        let (ops, trace) = FakeConsole::new(KD_GRAPHICS);
        let guard = acquire_and_unblank(ops, || unblank(&trace, None)).unwrap();
        assert!(guard.is_none());
        drop(guard);
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "close", "unblank"]);
    }

    #[test]
    fn absent_or_unsupported_stock_vt_still_unblanks_framebuffer() {
        for errno in [2, 19, 25] {
            let (mut ops, trace) = FakeConsole::new(KD_TEXT);
            ops.open_errno = Some(errno);
            assert!(acquire_and_unblank(ops, || unblank(&trace, None)).unwrap().is_none());
            assert_eq!(&*trace.borrow(), &["open", "unblank"]);
        }
        let (mut ops, trace) = FakeConsole::new(KD_TEXT);
        ops.get_errno = Some(25);
        assert!(acquire_and_unblank(ops, || unblank(&trace, None)).unwrap().is_none());
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "close", "unblank"]);
    }

    #[test]
    fn invalid_node_or_mode_is_rejected_before_takeover_or_unblank() {
        let (mut ops, trace) = FakeConsole::new(KD_TEXT);
        ops.character = false;
        assert!(acquire_and_unblank(ops, || unblank(&trace, None)).is_err());
        assert_eq!(&*trace.borrow(), &["open", "character", "close"]);

        let (ops, trace) = FakeConsole::new(99);
        assert!(acquire_and_unblank(ops, || unblank(&trace, None)).is_err());
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "close"]);
    }

    #[test]
    fn permission_or_mode_read_errors_do_not_silently_skip_takeover() {
        let (mut ops, trace) = FakeConsole::new(KD_TEXT);
        ops.open_errno = Some(13);
        assert!(acquire_and_unblank(ops, || unblank(&trace, None)).is_err());
        assert_eq!(&*trace.borrow(), &["open"]);

        let (mut ops, trace) = FakeConsole::new(KD_TEXT);
        ops.get_errno = Some(5);
        assert!(acquire_and_unblank(ops, || unblank(&trace, None)).is_err());
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "close"]);
    }

    #[test]
    fn failed_takeover_does_not_unblank_or_restore_unowned_mode() {
        let (mut ops, trace) = FakeConsole::new(KD_TEXT);
        ops.set_errno = Some(1);
        assert!(acquire_and_unblank(ops, || unblank(&trace, None)).is_err());
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "set:1", "close"]);
    }

    #[test]
    fn failed_unblank_restores_mode_and_preserves_original_error() {
        let (ops, trace) = FakeConsole::new(KD_TEXT);
        let result = acquire_and_unblank(ops, || unblank(&trace, Some(5)));
        assert_eq!(result.err().unwrap().raw_os_error(), Some(5));
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "set:1", "unblank", "set:0", "close"]);
    }

    #[test]
    fn later_render_error_restores_mode_before_device_close() {
        fn render(ops: FakeConsole, trace: &Trace) -> io::Result<()> {
            let _guard = acquire_and_unblank(ops, || unblank(trace, None))?;
            trace.borrow_mut().push("present-error".into());
            Err(io::Error::from_raw_os_error(5))
        }
        let (ops, trace) = FakeConsole::new(KD_TEXT);
        assert!(render(ops, &trace).is_err());
        assert_eq!(&*trace.borrow(), &["open", "character", "get", "set:1", "unblank", "present-error", "set:0", "close"]);
    }
}
