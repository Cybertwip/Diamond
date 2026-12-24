use super::com::{com_names, device_path};
use std::fs::{File, OpenOptions};
use std::io;
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::AsRawHandle;
use windows_sys::Win32::Devices::Communication::{
    GetCommState, PurgeComm, SetCommState, SetCommTimeouts, COMMTIMEOUTS, DCB, NOPARITY,
    ONESTOPBIT, PURGE_RXCLEAR, PURGE_TXCLEAR,
};
use windows_sys::Win32::Foundation::ERROR_INSUFFICIENT_BUFFER;
use windows_sys::Win32::Storage::FileSystem::QueryDosDeviceW;

pub fn ports() -> Vec<String> {
    // Enumerate names without opening ports, which would reset attached Megas.
    let mut names = vec![0u16; 4096];
    loop {
        // SAFETY: names has space for the supplied number of UTF-16 code units.
        let len =
            unsafe { QueryDosDeviceW(std::ptr::null(), names.as_mut_ptr(), names.len() as u32) };
        if len > 0 {
            return com_names(&names[..len as usize]);
        }
        if io::Error::last_os_error().raw_os_error() != Some(ERROR_INSUFFICIENT_BUFFER as i32)
            || names.len() >= 1 << 20
        {
            return Vec::new();
        }
        names.resize(names.len() * 2, 0);
    }
}

fn check(ok: i32) -> io::Result<()> {
    if ok == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

pub(super) fn open(port: &str) -> io::Result<File> {
    let path = device_path(port)
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "Expected a port like COM3"))?;
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .share_mode(0)
        .open(path)?;
    let handle = file.as_raw_handle();
    let mut dcb = DCB {
        DCBlength: size_of::<DCB>() as u32,
        ..Default::default()
    };
    // SAFETY: file owns the exclusive handle throughout these synchronous calls.
    // Both Win32 structs are initialized and remain live for the calls.
    unsafe {
        check(GetCommState(handle, &mut dcb))?;
        dcb.BaudRate = 115200;
        dcb.ByteSize = 8;
        dcb.Parity = NOPARITY;
        dcb.StopBits = ONESTOPBIT;
        // DCB flags: fBinary, DTR_CONTROL_ENABLE and RTS_CONTROL_ENABLE.
        // Disable software and hardware flow control inherited from prior users.
        dcb._bitfield = 1 | (1 << 4) | (1 << 12);
        check(SetCommState(handle, &dcb))?;
        // Return immediately on the first byte, or after 25 ms of silence.
        // The shared exchange loop enforces the deadline for a complete reply.
        let timeouts = COMMTIMEOUTS {
            ReadIntervalTimeout: u32::MAX,
            ReadTotalTimeoutMultiplier: u32::MAX,
            ReadTotalTimeoutConstant: 25,
            WriteTotalTimeoutMultiplier: 0,
            WriteTotalTimeoutConstant: 400,
        };
        check(SetCommTimeouts(handle, &timeouts))?;
        check(PurgeComm(handle, PURGE_RXCLEAR | PURGE_TXCLEAR))?;
    }
    Ok(file)
}

pub(super) fn clear_input(file: &File) -> io::Result<()> {
    // SAFETY: the borrowed file keeps this COM handle open during the purge.
    check(unsafe { PurgeComm(file.as_raw_handle(), PURGE_RXCLEAR) })
}
