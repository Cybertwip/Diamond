// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{fs, io, os::{fd::AsRawFd, raw::{c_int, c_ulong}}, time::{SystemTime, UNIX_EPOCH}};

extern "C" { fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int; }
const MIN_VALID: u64 = 1_577_836_800;

pub fn leap(year: u64) -> bool { year % 4 == 0 && (year % 100 != 0 || year % 400 == 0) }
pub fn days_in_month(year: u64, month: u64) -> u64 {
    [31, if leap(year) { 29 } else { 28 }, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month as usize - 1]
}
pub fn fields(seconds: u64) -> [u64; 5] {
    let mut days = seconds / 86400;
    let mut year = 1970;
    while days >= if leap(year) { 366 } else { 365 } {
        days -= if leap(year) { 366 } else { 365 };
        year += 1;
    }
    let mut month = 1;
    while days >= days_in_month(year, month) { days -= days_in_month(year, month); month += 1; }
    [year, month, days+1, seconds/3600%24, seconds/60%60]
}
pub fn now() -> Option<[u64; 5]> {
    let seconds = SystemTime::now().duration_since(UNIX_EPOCH).ok()?.as_secs();
    (seconds >= MIN_VALID && seconds < 3_976_214_400).then(|| fields(seconds))
}
#[allow(dead_code)]
pub fn label() -> String {
    match now() {
        Some([y,m,d,h,min]) => format!("{y:04}-{m:02}-{d:02} {h:02}:{min:02} UTC"),
        None => "DATE/TIME ?".into(),
    }
}
fn set_system(seconds: u64) -> io::Result<()> {
    #[cfg(target_arch = "arm")]
    {
        // ARM EABI clock_settime64 uses two signed 64-bit fields.
        extern "C" { fn syscall(number: std::os::raw::c_long, ...) -> std::os::raw::c_long; }
        let time = [seconds as i64, 0i64];
        if unsafe { syscall(404, 0i32, time.as_ptr()) } == 0 { Ok(()) }
        else { Err(io::Error::last_os_error()) }
    }
    #[cfg(not(target_arch = "arm"))]
    { let _ = seconds; Err(io::Error::other("Clock changes require ARM target")) }
}
fn rtc_path() -> io::Result<String> {
    for entry in fs::read_dir("/sys/class/rtc")?.flatten() {
        let name = fs::read_to_string(entry.path().join("name")).unwrap_or_default();
        if name.contains("j36") { return Ok(entry.file_name().to_string_lossy().into_owned()); }
    }
    Err(io::Error::other("J36 RTC unavailable"))
}
#[allow(dead_code)]
pub fn restore() -> io::Result<()> {
    if now().is_some() { return Ok(()); }
    let rtc = rtc_path()?;
    let seconds: u64 = fs::read_to_string(format!("/sys/class/rtc/{rtc}/since_epoch"))?.trim().parse()
        .map_err(|_| io::Error::other("RTC calendar invalid"))?;
    if seconds < MIN_VALID || seconds >= 3_976_214_400 { return Err(io::Error::other("Set date/time in Settings")); }
    set_system(seconds)
}
#[allow(dead_code)]
pub fn set(value: [u64; 5]) -> io::Result<Option<String>> {
    let [year,month,day,hour,minute] = value;
    if !(2020..=2095).contains(&year) || !(1..=12).contains(&month) || day == 0 || day > days_in_month(year,month) || hour > 23 || minute > 59 {
        return Err(io::Error::other("Invalid UTC date/time"));
    }
    let days = (1970..year).map(|y| if leap(y) {366} else {365}).sum::<u64>()
        + (1..month).map(|m| days_in_month(year,m)).sum::<u64>() + day-1;
    let seconds = days*86400 + hour*3600 + minute*60;
    set_system(seconds)?;
    let rtc_result = (|| -> io::Result<()> {
        let rtc = fs::OpenOptions::new().read(true).write(true).open(format!("/dev/{}",rtc_path()?))?;
        let tm = [0,minute as i32,hour as i32,day as i32,month as i32-1,year as i32-1900,0,0,0];
        // Linux RTC_SET_TIME = _IOW('p', 0x0a, struct rtc_time), 9 x i32.
        if unsafe { ioctl(rtc.as_raw_fd(), 0x4024_700a, tm.as_ptr()) } != 0 { return Err(io::Error::last_os_error()); }
        Ok(())
    })();
    Ok(rtc_result.err().map(|error| { eprintln!("Diamond: RTC save: {error}"); "CLOCK SET / RTC SAVE FAILED".into() }))
}
