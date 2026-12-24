use nix::libc;
use nix::sys::termios::{self, BaudRate, ControlFlags, FlushArg, SetArg};
use std::fs::{self, File, OpenOptions};
use std::io;
use std::os::unix::fs::OpenOptionsExt;

pub fn ports() -> Vec<String> {
    let mut found: Vec<_> = fs::read_dir("/dev")
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|entry| {
            let file = entry.file_name().into_string().ok()?;
            let usb = file.starts_with("ttyACM")
                || file.starts_with("ttyUSB")
                || (file.starts_with("cu.")
                    && file != "cu.BLTH"
                    && !file.contains("Bluetooth")
                    && !file.contains("debug-console"));
            usb.then(|| format!("/dev/{file}"))
        })
        .collect();
    found.sort();
    found
}

pub(super) fn open(port: &str) -> io::Result<File> {
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(libc::O_NOCTTY | libc::O_NONBLOCK)
        .open(port)?;
    let mut settings = termios::tcgetattr(&file)?;
    termios::cfmakeraw(&mut settings);
    settings
        .control_flags
        .remove(ControlFlags::CSTOPB | ControlFlags::CRTSCTS);
    settings
        .control_flags
        .insert(ControlFlags::CLOCAL | ControlFlags::CREAD);
    termios::cfsetspeed(&mut settings, BaudRate::B115200)?;
    termios::tcsetattr(&file, SetArg::TCSANOW, &settings)?;
    termios::tcflush(&file, FlushArg::TCIOFLUSH)?;
    Ok(file)
}

pub(super) fn clear_input(file: &File) -> io::Result<()> {
    termios::tcflush(file, FlushArg::TCIFLUSH)?;
    Ok(())
}
