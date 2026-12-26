use super::*;
use core::{panic::PanicInfo, slice};

// USER offset from the J36 reference scatter; verify the live map before installing LK.
const BOOT_OFFSET: u64 = 0x01f40000;
const LED_RED: u32 = 0;
const LED_GREEN: u32 = 1;
const LED_OFF: u32 = 3;
extern "C" {
    fn lk_led_init();
    fn lk_read_bootarg_word(address: usize, value: *mut u32) -> i32;
    fn mt6592_prepare_secondary_rails() -> i32;
    fn lk_led_set(color: u32);
    fn mt6592_pwrap_init() -> i32;
    fn lk_rtc_complete_power_on() -> i32;
    #[cfg(feature = "ram64")]
    fn lk_rtc_ensure_power_hold() -> i32;
    fn lk_park_sample(online: i32) -> i32;
    fn lk_park_charger_service();
    fn lk_take_boot_intent() -> i32;
    fn lk_boot_charger_present() -> i32;
    fn lk_park_wait_poll() -> i32;
    fn lk_power_off_until_wake() -> i32;
    fn lk_reset_after_power_off(wake: i32) -> !;
    #[cfg(feature = "logo")]
    fn mt6592_backlight_on(percent: u32);
    fn mt6592_pwrap_read(address: u32, value: *mut u32) -> i32;
    fn mt6592_emmc_read_user(offset: u64, data: *mut u8, size: u32) -> i32;
    fn lk_verify_cache_enter(saved: *mut u32) -> u32;
    fn lk_verify_cache_leave(saved: *const u32);
    fn mt6592_uart_init();
    fn mt6592_uart_puts(text: *const u8);
    #[cfg(feature = "power-test")]
    fn mt6592_uart_put_hex32(value: u32);
    fn linux_enter(kernel: u32, tags: u32) -> !;
    #[cfg(feature = "logo")]
    fn lk_display(fb: u32, brightness: u32) -> i32;
    #[cfg(feature = "logo")]
    fn lk_display_refresh(fb: u32, bytes: u32);
    #[cfg(feature = "logo")]
    fn lk_splash_keys_init() -> i32;
    #[cfg(feature = "logo")]
    fn lk_boot_volume_sample() -> i32;
    #[cfg(feature = "logo")]
    fn lk_boot_brom_request() -> i32;
    #[cfg(feature = "logo")]
    fn lk_boot_key_wait(ms: u32) -> i32;
    #[cfg(feature = "logo")]
    fn lk_splash_axis_init();
    #[cfg(feature = "logo")]
    fn lk_splash_clock_start();
    #[cfg(feature = "logo")]
    fn lk_splash_clock_stop();
    #[cfg(feature = "logo")]
    fn lk_splash_clock_poll();
    #[cfg(feature = "logo")]
    fn lk_splash_reset();
    fn lk_splash_diamond(fb: u32, phase: u32, zoom: i32, tint: u32, stage: u32);
    #[cfg(feature = "logo")]
    fn lk_splash_zoom(zoom: i32, axis: i32, elapsed_ticks: u32) -> i32;
    #[cfg(feature = "logo")]
    fn lk_splash_axis() -> i32;
    #[cfg(feature = "logo")]
    fn lk_splash_face_button() -> u32;
    #[cfg(feature = "logo")]
    fn lk_park_key_down() -> i32;
}
fn log(s: &'static [u8]) {
    if !cfg!(feature = "display-test") {
        unsafe { mt6592_uart_puts(s.as_ptr()) }
    }
}
fn halt() -> ! {
    loop {
        if cfg!(feature = "display-test") {
            // Keep the core active to isolate idle-related power loss.
            core::hint::spin_loop();
        } else {
            unsafe { core::arch::asm!("wfi", options(nomem, nostack)) }
        }
    }
}
#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    unsafe { lk_led_set(LED_RED) };
    log(b"Diamond LK: panic\r\n\0");
    #[cfg(feature = "ram64")]
    if USB_PARK.load(core::sync::atomic::Ordering::Relaxed) {
        ram64_stop("PANIC", None);
    }
    shutdown_board()
}

#[cfg(feature = "logo")]
const FB: usize = 0x82700000;
// Reserve the first frame of the existing LK scratch arena. Both boot image
// components live outside this arena (the kernel slot ends below it).
#[cfg(feature = "logo")]
const SPLASH_BACK: usize = 0x81e80000;
#[cfg(feature = "logo")]
const SPLASH_BYTES: usize = boot_splash::WIDTH * boot_splash::HEIGHT * 4;
#[cfg(feature = "logo")]
static DISPLAY_READY: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);

#[cfg(feature = "logo")]
static SPLASH_STAGE: core::sync::atomic::AtomicUsize = core::sync::atomic::AtomicUsize::new(1);
#[cfg(feature = "logo")]
static SPLASH_START: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);
#[cfg(feature = "logo")]
static SPLASH_PHASE: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);
#[cfg(feature = "logo")]
static SPLASH_KEYS_READY: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);
#[cfg(feature = "logo")]
static SPLASH_ZOOM: core::sync::atomic::AtomicI32 = core::sync::atomic::AtomicI32::new(8500);
#[cfg(feature = "logo")]
static SPLASH_FACE: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);

// MT6592 APXGPT4 is a free-running 13 MHz counter left running by the
// preloader. Read it without changing clock or interrupt configuration.
fn splash_ticks() -> u32 {
    unsafe { core::ptr::read_volatile(0x10008048 as *const u32) }
}

// Keep an active inherited charging session alive during lengthy eMMC reads.
// The C helper checks live CHRDET and watchdog enable before any writes.
static BOOT_PMIC_READY: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);
static BOOT_CHARGER_LAST: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);
static POWERING_OFF: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);

fn service_boot_charger() {
    use core::sync::atomic::Ordering::Relaxed;
    if !BOOT_PMIC_READY.load(Relaxed) { return; }
    static LAST_KEY_POLL: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);
    static KEY_RELEASED: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);
    static HOLD_START: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);
    let now = splash_ticks();
    if now.wrapping_sub(LAST_KEY_POLL.load(Relaxed)) >= SECOND / 20 {
        LAST_KEY_POLL.store(now, Relaxed);
        match power_key_sample() {
            Some(false) => { KEY_RELEASED.store(true, Relaxed); HOLD_START.store(0, Relaxed); }
            Some(true) if KEY_RELEASED.load(Relaxed) => {
                let start = HOLD_START.load(Relaxed);
                if start == 0 { HOLD_START.store(now, Relaxed); }
                else if now.wrapping_sub(start) >= 3 * SECOND { shutdown_board(); }
            }
            None => { KEY_RELEASED.store(false, Relaxed); }
            _ => {},
        }
    }
    if now.wrapping_sub(BOOT_CHARGER_LAST.load(Relaxed)) >= SECOND {
        BOOT_CHARGER_LAST.store(now, Relaxed);
        unsafe { lk_park_charger_service() };
    }
}

fn shutdown_board() -> ! {
    use core::sync::atomic::Ordering::Relaxed;
    #[cfg(feature = "logo")]
    unsafe { lk_splash_clock_stop() };
    if cfg!(feature = "display-test") || POWERING_OFF.swap(true, Relaxed) { halt(); }
    if !BOOT_PMIC_READY.load(Relaxed) && unsafe { mt6592_pwrap_init() } != 0 {
        log(b"Diamond LK: PMIC unavailable for power-off\r\n\0");
        halt();
    }
    unsafe { lk_led_set(LED_OFF) };
    unsafe {
        lk_reset_after_power_off(lk_power_off_until_wake())
    }
}

#[no_mangle]
pub extern "C" fn lk_fatal_exception(vector: u32, _pc: u32) -> ! {
    log(match vector {
        1 => b"Diamond LK: undefined instruction\r\n\0",
        3 => b"Diamond LK: prefetch abort\r\n\0",
        4 => b"Diamond LK: data abort\r\n\0",
        _ => b"Diamond LK: unexpected exception\r\n\0",
    });
    #[cfg(feature = "ram64")]
    if USB_PARK.load(core::sync::atomic::Ordering::Relaxed) {
        ram64_stop(match vector {
            1 => "UNDEFINED INSTRUCTION",
            3 => "PREFETCH ABORT",
            4 => "DATA ABORT",
            _ => "UNEXPECTED EXCEPTION",
        }, Some(_pc));
    }
    shutdown_board()
}

#[cfg(feature = "logo")]
fn splash_tint() -> [u32; 3] {
    match SPLASH_FACE.load(core::sync::atomic::Ordering::Relaxed) {
        1 => [95, 255, 145], 2 => [255, 90, 105], 3 => [85, 160, 255], 4 => [255, 225, 80],
        _ => boot_splash::Style::DEFAULT.tint,
    }
}

#[cfg(feature = "logo")]
#[no_mangle]
pub extern "C" fn lk_splash_frame(now: u32, elapsed_ticks: u32) {
    use core::sync::atomic::Ordering::Relaxed;
    let elapsed = now.wrapping_sub(SPLASH_START.load(Relaxed));
    let hold = if cfg!(feature = "display-test") { 0 } else { 5 * SECOND };
    if elapsed < hold { return; }
    let angle = boot_splash::spin_phase(((elapsed - hold) / 13) as u128) as u32;
    let zoom = unsafe { lk_splash_zoom(SPLASH_ZOOM.load(Relaxed), lk_splash_axis(), elapsed_ticks) };
    SPLASH_ZOOM.store(zoom, Relaxed);
    if SPLASH_KEYS_READY.load(Relaxed) {
        let face = unsafe { lk_splash_face_button() };
        if face != 0 { SPLASH_FACE.store(face, Relaxed); }
    }
    let [r, g, b] = splash_tint();
    unsafe { lk_splash_diamond(FB as u32, angle, zoom, r << 16 | g << 8 | b, SPLASH_STAGE.load(Relaxed) as u32) };
    SPLASH_PHASE.store(angle, Relaxed);
}

#[cfg(feature = "logo")]
#[no_mangle]
pub unsafe extern "C" fn lk_splash_style(style: *mut u32) {
    use core::sync::atomic::Ordering::Relaxed;
    style.write(SPLASH_PHASE.load(Relaxed));
    style.add(1).write((SPLASH_ZOOM.load(Relaxed) as u32 + 50) / 100);
    style.add(2).write(SPLASH_FACE.load(Relaxed));
}

#[cfg(feature = "logo")]
fn paint_status(stage: usize, failed: bool) {
    use core::sync::atomic::Ordering::Relaxed;
    let style = boot_splash::Style { zoom: ((SPLASH_ZOOM.load(Relaxed) + 50) / 100) as u32, tint: splash_tint() };
    let frame = unsafe { slice::from_raw_parts_mut(SPLASH_BACK as *mut u32, SPLASH_BYTES / 4) };
    boot_splash::render_boot_brand(frame, stage, failed, "", boot_splash::message(stage, failed), SPLASH_PHASE.load(Relaxed) as usize, style);
    unsafe { core::ptr::copy_nonoverlapping(frame.as_ptr(), FB as *mut u32, frame.len()); }
}

// Called during hardware DMA waits and between completed transfers.
#[no_mangle]
pub extern "C" fn lk_storage_progress() {
    service_boot_charger();
    #[cfg(feature = "logo")]
    unsafe { lk_splash_clock_poll() };
}

fn status(stage: usize, failed: bool) {
    #[cfg(feature = "logo")]
    if DISPLAY_READY.load(core::sync::atomic::Ordering::Relaxed) {
        SPLASH_STAGE.store(stage, core::sync::atomic::Ordering::Relaxed);
        if failed {
            unsafe { lk_splash_clock_stop() };
            paint_status(stage, true);
        } else if cfg!(feature = "display-test") {
            let frame = unsafe { slice::from_raw_parts_mut(SPLASH_BACK as *mut u32, SPLASH_BYTES / 4) };
            boot_splash::update_boot_caption(frame, stage);
            let offset = 365 * boot_splash::WIDTH;
            unsafe { core::ptr::copy_nonoverlapping(frame.as_ptr().add(offset), (FB as *mut u32).add(offset), (408 - 365) * boot_splash::WIDTH); }
        }
    }
    #[cfg(not(feature = "logo"))]
    let _ = (stage, failed);
}

fn phase(stage: usize, message: &'static [u8]) {
    service_boot_charger();
    status(stage, false);
    log(message);
}

#[cfg(feature = "logo")]
mod heap {
    use core::alloc::{GlobalAlloc, Layout};
    use core::sync::atomic::{AtomicUsize, Ordering};
    struct Arena;
    static NEXT: AtomicUsize = AtomicUsize::new(super::SPLASH_BACK + super::SPLASH_BYTES);
    unsafe impl GlobalAlloc for Arena {
        unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
            let mut old = NEXT.load(Ordering::Relaxed);
            loop {
                let Some(start) = old
                    .checked_add(layout.align() - 1)
                    .map(|v| v & !(layout.align() - 1))
                else {
                    return core::ptr::null_mut();
                };
                let Some(end) = start.checked_add(layout.size()) else {
                    return core::ptr::null_mut();
                };
                if end > 0x82600000 {
                    return core::ptr::null_mut();
                }
                match NEXT.compare_exchange_weak(old, end, Ordering::Relaxed, Ordering::Relaxed) {
                    Ok(_) => return start as *mut u8,
                    Err(next) => old = next,
                }
            }
        }
        unsafe fn dealloc(&self, _: *mut u8, _: Layout) {}
    }
    #[global_allocator]
    static ALLOC: Arena = Arena;
}
#[derive(Default)]
struct LoadTime { read: u32, verify: u32 }

#[cfg(feature="logo")]
fn append_time(command: &mut [u8], offset: usize, name: &[u8], ticks: u32) -> Result<usize, Error> {
    let field=command.get_mut(offset..offset+name.len()+6).ok_or(Error::Tags)?;
    let (prefix,digits)=field.split_at_mut(name.len());
    prefix.copy_from_slice(name);
    let mut value=ticks / (SECOND/1000);
    for digit in digits.iter_mut().rev() { *digit = b'0' + (value%10) as u8; value/=10; }
    Ok(offset+field.len())
}

fn read(offset: usize, bytes: &mut [u8], timing: &mut LoadTime) -> Result<(), Error> {
    let start=splash_ticks();
    for (i, chunk) in bytes.chunks_mut(127 * 512).enumerate() {
        if unsafe {
            mt6592_emmc_read_user(
                BOOT_OFFSET + offset as u64 + (i * 127 * 512) as u64,
                chunk.as_mut_ptr(),
                chunk.len() as u32,
            )
        } != 0
        {
            return Err(Error::Io);
        }
        #[cfg(feature = "logo")]
        unsafe { lk_splash_clock_poll() };
    }
    timing.read=timing.read.wrapping_add(splash_ticks().wrapping_sub(start));
    Ok(())
}
fn load(
    offset: usize,
    size: usize,
    name: &[u8],
    address: usize,
    hash: &mut Sha1,
    timing: &mut LoadTime,
) -> Result<(), Error> {
    let mut header = [0u32; SECTOR / 4];
    let header = unsafe { slice::from_raw_parts_mut(header.as_mut_ptr().cast::<u8>(), SECTOR) };
    read(offset, header, timing)?;
    component(header, name, size)?;
    let payload_size = size - SECTOR;
    let payload =
        unsafe { slice::from_raw_parts_mut(address as *mut u8, align(payload_size, SECTOR)) };
    read(offset + SECTOR, payload, timing)?;
    let start=splash_ticks();
    // MSDC has stopped. Cache the loaded image and the verifier's working
    // set only while the CPU owns them. The next read can DMA into the stack.
    let mut saved = [0u32; 4];
    let cached = unsafe { lk_verify_cache_enter(saved.as_mut_ptr()) != 0 };
    hash_component_with_progress(hash, header, &payload[..payload_size], || {
        lk_storage_progress();
    });
    if cached { unsafe { lk_verify_cache_leave(saved.as_ptr()) }; }
    timing.verify=timing.verify.wrapping_add(splash_ticks().wrapping_sub(start));
    Ok(())
}
// MT6323 live CHRDET and active-low PWRKEY, also used by the Linux PMIC driver.
fn charger_present() -> Option<bool> {
    let mut charger = 0;
    if unsafe { mt6592_pwrap_read(0x0000, &mut charger) } != 0 { return None; }
    Some(charger & (1 << 5) != 0)
}

// The stock LK accepts the legacy PLPL structure or word-counted preloader
// tags. Read only aligned addresses within the board's DRAM window, before
// the boot image or Linux ATAGS can overwrite them.
fn preloader_boot_reason(address: usize) -> Option<u32> {
    const MAX_BYTES: usize = 4096;
    if address & 3 != 0 || !(0x80000000..=0xc0000000 - MAX_BYTES).contains(&address) {
        return None;
    }
    let read = |offset: usize| {
        let mut word = 0;
        if unsafe { lk_read_bootarg_word(address + offset, &mut word) } == 1 {
            Some(word)
        } else {
            None
        }
    };
    if read(0)? == 0x504c504c {
        return read(0x100);
    }
    let mut offset = 0;
    while offset <= MAX_BYTES - 12 {
        let words = read(offset)? as usize;
        if !(2..=(MAX_BYTES - offset) / 4).contains(&words) { break; }
        let tag = read(offset + 4)?;
        if !(0x88610001..=0x88610014).contains(&tag) { break; }
        if tag == 0x88610001 && words >= 3 { return read(offset + 8); }
        offset += words * 4;
    }
    None
}

const SECOND: u32 = 13_000_000;

#[cfg(feature = "power-test")]
fn trace_value(label: &'static [u8], value: Option<u32>) {
    log(label);
    match value {
        Some(value) => unsafe { mt6592_uart_put_hex32(value) },
        None => log(b"unavailable\0"),
    }
    log(b"\n\0");
}

#[cfg(feature = "power-test")]
fn power_probe(reason: Option<u32>, usbdl: u32, reset_control: u32, watchdog_mode: u32) {
    log(b"Diamond LK: battery power diagnostic; Linux not started\n\0");
    trace_value(b"Preloader boot reason: \0", reason);
    trace_value(b"USBDL at entry: \0", Some(usbdl));
    trace_value(b"RESET_CTL at entry: \0", Some(reset_control));
    trace_value(b"Watchdog mode at entry: \0", Some(watchdog_mode));
    trace_value(b"USBDL after clear: \0", Some(unsafe { core::ptr::read_volatile(0x10002030 as *const u32) }));
    trace_value(b"RESET_CTL after clear: \0", Some(unsafe { core::ptr::read_volatile(0x10002058 as *const u32) }));

    let mut previous = splash_ticks().wrapping_sub(SECOND);
    loop {
        let now = splash_ticks();
        if now.wrapping_sub(previous) < SECOND {
            core::hint::spin_loop();
            continue;
        }
        previous = now;
        // Keep the inherited charger watchdog alive as in a normal LK boot.
        // The helper only services an enabled watchdog with a live charger.
        unsafe { lk_park_charger_service() };
        let cable = charger_present();
        unsafe { lk_led_set(match cable { Some(true) => LED_RED, Some(false) => LED_GREEN, None => 2 }) };
        trace_value(b"Tick: \0", Some(now));
        trace_value(b"USBDL: \0", Some(unsafe { core::ptr::read_volatile(0x10002030 as *const u32) }));
        trace_value(b"RESET_CTL: \0", Some(unsafe { core::ptr::read_volatile(0x10002058 as *const u32) }));
        for (register, label) in [
            (0x0000, &b"CHR_CON0: \0"[..]),
            (0x000e, &b"CHR_CON7: \0"[..]),
            (0x001a, &b"CHR_CON13: \0"[..]),
            (0x001e, &b"CHR_CON15: \0"[..]),
            (0x0020, &b"CHR_CON16: \0"[..]),
            (0x0142, &b"CHRSTATUS: \0"[..]),
            (0x0724, &b"Wake OCV raw: \0"[..]),
            (0x8000, &b"RTC BBPU: \0"[..]),
            (0x801c, &b"Retained SOC register: \0"[..]),
        ] {
            let mut value = 0;
            let result = unsafe { mt6592_pwrap_read(register, &mut value) };
            trace_value(label, if result == 0 { Some(value) } else { None });
        }
    }
}

fn power_key_sample() -> Option<bool> {
    let mut value = 0;
    (unsafe { mt6592_pwrap_read(0x0142, &mut value) } == 0).then_some(value & 2 == 0)
}

fn park_sample() -> i32 {
    unsafe { lk_park_sample(match charger_present() { Some(true) => 1, Some(false) => 0, None => -1 }) }
}

#[cfg(feature = "logo")]
fn paint_park(percent: i32, requested: bool) {
    let frame = unsafe { slice::from_raw_parts_mut(SPLASH_BACK as *mut u32, SPLASH_BYTES / 4) };
    boot_splash::render_charge_park(frame, percent, if requested { "NOT ENOUGH CHARGE TO START" } else { "HOLD POWER TO START" });
    unsafe {
        core::ptr::copy_nonoverlapping(frame.as_ptr(), FB as *mut u32, frame.len());
        if DISPLAY_READY.load(core::sync::atomic::Ordering::Relaxed) {
            lk_display_refresh(FB as u32, SPLASH_BYTES as u32);
        } else if lk_display(FB as u32, 25) == 0 {
            DISPLAY_READY.store(true, core::sync::atomic::Ordering::Relaxed);
        }
    }
}

static DEVICE_LANGUAGE: core::sync::atomic::AtomicUsize = core::sync::atomic::AtomicUsize::new(0);

fn prepare_boot_pmic() -> bool {
    if unsafe { mt6592_pwrap_init() } != 0 { return false; }
    BOOT_PMIC_READY.store(true, core::sync::atomic::Ordering::Relaxed);
    match unsafe { lk_rtc_complete_power_on() } {
        0 => {},
        1 => log(b"Diamond LK: restored RTC power hold\r\n\0"),
        _ => log(b"Diamond LK: RTC handoff incomplete\r\n\0"),
    }
    unsafe { lk_park_charger_service() };
    BOOT_CHARGER_LAST.store(splash_ticks(), core::sync::atomic::Ordering::Relaxed);
    let mut locale = 0;
    if unsafe { mt6592_pwrap_read(0x801e, &mut locale) } == 0 {
        if let Some(language) = localization::decode_rtc_language(locale) {
            localization::set(language);
            DEVICE_LANGUAGE.store(language + 1, core::sync::atomic::Ordering::Relaxed);
        }
    }
    true
}

#[cfg(feature = "logo")]
fn paint_boot_key_prompt(message: &str) {
    let frame = unsafe { slice::from_raw_parts_mut(SPLASH_BACK as *mut u32, SPLASH_BYTES / 4) };
    boot_splash::render_boot_prompt(frame, message);
    unsafe {
        core::ptr::copy_nonoverlapping(frame.as_ptr(), FB as *mut u32, frame.len());
        if DISPLAY_READY.load(core::sync::atomic::Ordering::Relaxed) {
            lk_display_refresh(FB as u32, SPLASH_BYTES as u32);
        } else if lk_display(FB as u32, 25) == 0 {
            DISPLAY_READY.store(true, core::sync::atomic::Ordering::Relaxed);
        }
    }
}

#[cfg(feature = "logo")]
fn boot_key_shortcut() {
    use boot_keys::{Action, Chord, Keys};
    if unsafe { lk_splash_keys_init() } == 0 || unsafe { lk_boot_key_wait(60) } != 0 { return; }
    // No six-second delay in LK's ordinary boot/charging paths. The user must
    // already hold the two volume switches when LK first samples them. Linux
    // has the separate bounded startup window for an older installed LK.
    if unsafe { lk_boot_volume_sample() } != 3 { return; }
    log(b"Diamond LK: hold both volume keys for two seconds\r\n\0");
    paint_boot_key_prompt("HOLD BOTH VOLUME KEYS FOR BROM");
    let started = splash_ticks();
    let mut chord = Chord::new(0);
    let mut previous = Action::Done;
    let mut charger_at = started;
    loop {
        let ticks = splash_ticks();
        let now = ticks.wrapping_sub(started) / (SECOND / 1000);
        let value = unsafe { lk_boot_volume_sample() };
        if value < 0 { return; }
        let action = chord.sample(now, Keys {
            volume_up: value & 1 != 0,
            volume_down: value & 2 != 0,
            other: value & 4 != 0,
        });
        if action == Action::Release && previous != action {
            unsafe { lk_led_set(LED_GREEN) };
            log(b"Diamond LK: release both volume keys to enter BROM\r\n\0");
            paint_boot_key_prompt("RELEASE BOTH VOLUME KEYS FOR BROM");
        }
        previous = action;
        if action == Action::Request {
            log(b"Diamond LK: requesting verified MT6592 BROM restart\r\n\0");
            paint_boot_key_prompt("ENTERING BROM DOWNLOAD MODE");
            let result = unsafe { lk_boot_brom_request() };
            if result == -1 {
                log(b"Diamond LK: BROM latch rejected; original state restored\r\n\0");
            } else if result == -2 {
                log(b"Diamond LK: BROM reset did not complete; original state restored\r\n\0");
            } else {
                log(b"Diamond LK: BROM request state unverified; normal boot stopped\r\n\0");
                paint_boot_key_prompt("BROM REQUEST ERROR - POWER CYCLE");
                loop {
                    unsafe { lk_park_charger_service(); lk_boot_key_wait(100); }
                }
            }
            return;
        }
        if action == Action::Done {
            log(b"Diamond LK: boot-key window ended without a request\r\n\0");
            return;
        }
        if ticks.wrapping_sub(charger_at) >= SECOND {
            unsafe { lk_park_charger_service() };
            charger_at = ticks;
        }
        if unsafe { lk_boot_key_wait(20) } != 0 {
            log(b"Diamond LK: boot-key timer unavailable; request canceled\r\n\0");
            return;
        }
    }
}

// Inspect the bounded boot prefix only to choose a park policy. boot() still
// verifies both MTK components and the full digest before transferring control.
#[cfg(feature = "ram64")]
static USB_PARK: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);

// The worker retains LK's exception vectors. A failed boot or an early
// worker fault must leave a readable diagnosis, even on a batteryless
// board that wakes again as soon as the PMIC sees the same powered cable.
#[cfg(feature = "ram64")]
fn ram64_stop(reason: &str, pc: Option<u32>) -> ! {
    use core::sync::atomic::{AtomicBool, Ordering::Relaxed};
    static STOPPED: AtomicBool = AtomicBool::new(false);
    if STOPPED.swap(true, Relaxed) { halt(); }
    unsafe {
        lk_splash_clock_stop();
        lk_led_set(LED_RED);
    }
    // Use only the active scanout and a small stack buffer on the abort
    // stack. Never reinitialize display hardware or reload the image.
    if DISPLAY_READY.load(Relaxed) {
        let fb = unsafe { slice::from_raw_parts_mut(FB as *mut u32, SPLASH_BYTES / 4) };
        fb[330 * boot_splash::WIDTH..].fill(0xff0b1918);
        boot_splash::centered_text(fb, "RAM64 STOPPED", 350, 3, 0xffef9191);
        boot_splash::centered_text(fb, reason, 391, 2, 0xfff1f2f4);
        if let Some(pc) = pc {
            let mut code = *b"PC 00000000";
            for (i, digit) in code[3..].iter_mut().enumerate() {
                *digit = b"0123456789ABCDEF"[((pc >> (28 - 4 * i)) & 15) as usize];
            }
            boot_splash::centered_text(fb, core::str::from_utf8(&code).unwrap_or("PC"), 425, 2, 0xfff1f2f4);
        }
    }
    let mut key = ParkPowerKey::AwaitRelease;
    let mut previous = splash_ticks();
    let mut polls = 0u32;
    loop {
        if polls == 0 {
            unsafe { lk_rtc_ensure_power_hold(); lk_park_charger_service(); }
        }
        polls = (polls + 1) % 10;
        let waited = unsafe { lk_park_wait_poll() } == 0;
        let now = splash_ticks();
        let sample = timed_park_power_sample(power_key_sample(), waited, now.wrapping_sub(previous));
        previous = now;
        if key.held_for(sample, now, 3 * SECOND) { shutdown_board(); }
    }
}

#[cfg(feature = "ram64")]
fn paired_worker() -> Result<bool, Error> {
    const LEN: usize = PAGE + 2 * SECTOR;
    let mut prefix = [0u32; LEN / 4];
    let bytes = unsafe { slice::from_raw_parts_mut(prefix.as_mut_ptr().cast::<u8>(), LEN) };
    read(0, bytes, &mut LoadTime::default())?;
    let image = Boot::parse(&bytes[..PAGE])?;
    component(&bytes[PAGE..PAGE + SECTOR], b"KERNEL", image.kernel_size)?;
    Ok(usb_park_worker(image.cmdline, &bytes[PAGE + SECTOR..], image.kernel_size - SECTOR))
}

fn charge_park(reason: Option<u32>, intent: i32) {
    let mut pmic_ready = prepare_boot_pmic();
    #[cfg(feature = "logo")]
    if pmic_ready && !cfg!(feature = "display-test") { boot_key_shortcut(); }
    let cable = if pmic_ready && intent != 1 {
        match unsafe { lk_boot_charger_present() } { 1 => Some(true), 0 => Some(false), _ => None }
    } else { None };
    #[cfg(feature = "ram64")]
    if pmic_ready && paired_worker() == Ok(true) {
        // A batteryless board has no meaningful charge percentage. The
        // paired worker reads its own link preference and owns EP0.
        USB_PARK.store(true, core::sync::atomic::Ordering::Relaxed);
        log(b"RAM64 LK: handing link selection to worker\r\n\0");
        unsafe { lk_park_charger_service() };
        return;
    }
    if !charge_park_requested(reason, cable, intent) { return; }
    log(b"Diamond LK: entering charge park\r\n\0");
    let mut key = if pmic_ready && power_key_sample() == Some(false) {
        ParkPowerKey::Released
    } else { ParkPowerKey::AwaitRelease };
    let mut previous_tick = splash_ticks();
    let mut now = 0u32;
    let mut last_sample = now;
    let mut requested = false;
    let mut unplug_samples = 0;
    #[cfg(feature = "logo")]
    let mut last_activity = last_sample;
    #[cfg(feature = "logo")]
    let mut brightness = 25;
    #[cfg(feature = "logo")]
    let mut keys_ready = pmic_ready && unsafe { lk_splash_keys_init() } != 0;
    #[cfg(feature = "logo")]
    let mut display_percent = if pmic_ready { park_sample() } else { -1 };
    #[cfg(feature = "logo")]
    {
        paint_park(display_percent, false);
        if DISPLAY_READY.load(core::sync::atomic::Ordering::Relaxed) {
            unsafe { mt6592_backlight_on(brightness) };
        } else {
            log(b"Diamond LK: retrying charge park display\r\n\0");
        }
    }
    loop {
        // The poll delay is bounded even if GPT stops. Continue servicing
        // the charger and keys while a display or timer is unavailable.
        let waited = unsafe { lk_park_wait_poll() } == 0;
        let tick = splash_ticks();
        let elapsed = tick.wrapping_sub(previous_tick);
        // Best-effort maintenance may use synthetic time; Power never does.
        now = now.wrapping_add(elapsed.clamp(SECOND / 20, SECOND));
        previous_tick = tick;
        let pressed = if pmic_ready { power_key_sample() } else { None };
        #[cfg(feature = "logo")]
        if pressed == Some(true) { last_activity = now; }
        let held = key.held_for(timed_park_power_sample(pressed, waited, elapsed), tick, 2 * SECOND);
        if held && !requested {
            let percent = park_sample();
            if park_key_can_start(percent) { return; }
            #[cfg(feature = "logo")]
            paint_park(percent, true);
        }
        requested = held;
        if now.wrapping_sub(last_sample) >= SECOND {
            last_sample = now;
            if !pmic_ready {
                pmic_ready = prepare_boot_pmic();
                #[cfg(feature = "logo")]
                if pmic_ready { keys_ready = unsafe { lk_splash_keys_init() } != 0; }
            }
            if pmic_ready {
                unsafe { lk_park_charger_service() };
                let percent = park_sample();
                if charger_present() == Some(false) {
                    unplug_samples += 1;
                    if unplug_samples >= 3 { shutdown_board(); }
                } else {
                    unplug_samples = 0;
                }
                if requested && park_key_can_start(percent) { return; }
                #[cfg(feature = "logo")]
                { display_percent = percent; }
            }
            #[cfg(feature = "logo")]
            if brightness != 0 { paint_park(display_percent, requested); }
        }
        #[cfg(feature = "logo")]
        if DISPLAY_READY.load(core::sync::atomic::Ordering::Relaxed) {
            if keys_ready && unsafe { lk_park_key_down() } != 0 { last_activity = now; }
            let idle = now.wrapping_sub(last_activity);
            let next = if idle >= 15 * SECOND { 0 } else if idle >= 5 * SECOND { 15 } else { 25 };
            if next != brightness {
                brightness = next;
                if next != 0 { paint_park(display_percent, requested); }
                unsafe { mt6592_backlight_on(next) };
            }
        }
    }
}

fn update_boot_led() {
    if let Some(plugged) = charger_present() {
        unsafe { lk_led_set(if plugged { LED_RED } else { LED_GREEN }) };
    }
}

fn boot() -> Result<(), Error> {
    phase(2, b"Diamond LK: reading Linux boot container\r\n\0");
    let mut header = [0u32; PAGE / 4];
    let header = unsafe { slice::from_raw_parts_mut(header.as_mut_ptr().cast::<u8>(), PAGE) };
    let mut timing=LoadTime::default();
    read(0, header, &mut timing)?;
    let image = Boot::parse(header)?;
    let mut hash = Sha1::new();
    phase(3, b"Diamond LK: loading kernel\r\n\0");
    load(PAGE, image.kernel_size, b"KERNEL", KERNEL_ADDR, &mut hash, &mut timing)?;
    phase(4, b"Diamond LK: loading ramdisk\r\n\0");
    load(
        image.ramdisk_offset,
        image.ramdisk_size,
        b"ROOTFS",
        RAMDISK_ADDR,
        &mut hash,
        &mut timing,
    )?;
    phase(5, b"Diamond LK: verifying image\r\n\0");
    verify_digest(hash, image.digest)?;
    #[cfg(feature = "ram64")]
    if USB_PARK.load(core::sync::atomic::Ordering::Relaxed) {
        let kernel = unsafe { slice::from_raw_parts(KERNEL_ADDR as *const u8, image.kernel_size - SECTOR) };
        if !usb_park_worker(image.cmdline, kernel, kernel.len()) {
            return Err(Error::Kernel);
        }
    }
    if image.kernel_size - SECTOR < 0x28
        || unsafe { core::ptr::read_volatile((KERNEL_ADDR + 0x24) as *const u32) } != 0x016f2818
    {
        return Err(Error::Kernel);
    }
    // The MT6592 preloader has powered MP0. Prepare MP1 while the ROM still
    // owns its holding pen. Linux releases the secondary cores into its own
    // entry point; never branch them into the single-core zImage decompressor.
    // Leave speculative pre-powering opt-in until tested on the physical board.
    // Linux still brings up every detected CPU through its SMP entry point.
    if image.cmdline.split(|b| b.is_ascii_whitespace()).any(|arg| arg == b"diamond.lk_smp=prepare")
        && !image.cmdline.split(|b| b.is_ascii_whitespace()).any(|arg|
        arg == b"nosmp" || arg.starts_with(b"maxcpus=") || arg.starts_with(b"nr_cpus=")) {
        log(b"Diamond LK: preparing secondary CPU domains\r\n\0");
        if unsafe { mt6592_prepare_secondary_rails() } == 1 {
            log(b"Diamond LK: both CPU clusters prepared\r\n\0");
        } else {
            log(b"Diamond LK: secondary preparation deferred to Linux\r\n\0");
        }
    }
    // Keep the PMIC wrapper ready for Linux's RTC/battery driver. The
    // inherited ready path does not reset a working link.
    if unsafe { mt6592_pwrap_init() } != 0 {
        log(b"Diamond LK: PMIC wrapper unavailable at handoff\r\n\0");
    } else {
        unsafe { lk_park_charger_service() };
    }
    update_boot_led();
    phase(6, b"Diamond LK: verified boot image; entering payload\r\n\0");
    let tags = unsafe { slice::from_raw_parts_mut(TAGS_ADDR as *mut u32, 176) };
    let mut command = [0u8; 640];
    let language = DEVICE_LANGUAGE.load(core::sync::atomic::Ordering::Relaxed);
    let locale = language.checked_sub(1).map(|index| localization::CODES[index].as_bytes());
    let locale_prefix = b" diamond.lang=";
    let base_length = image.cmdline.len();
    let locale_end = base_length + locale.map_or(0, |code| locale_prefix.len() + code.len());
    #[cfg(feature = "logo")]
    let splash_option: &[u8] = match SPLASH_FACE.load(core::sync::atomic::Ordering::Relaxed) {
        1 => b" diamond.splash=1",
        2 => b" diamond.splash=2",
        3 => b" diamond.splash=3",
        4 => b" diamond.splash=4",
        _ => b" diamond.splash=0",
    };
    #[cfg(not(feature = "logo"))]
    let splash_option: &[u8] = b"";
    let length = locale_end + splash_option.len();
    if length > command.len() { return Err(Error::Tags); }
    command[..image.cmdline.len()].copy_from_slice(image.cmdline);
    if let Some(code) = locale {
        command[base_length..base_length + locale_prefix.len()].copy_from_slice(locale_prefix);
        command[base_length + locale_prefix.len()..locale_end].copy_from_slice(code);
    }
    command[locale_end..length].copy_from_slice(splash_option);
    #[cfg(feature = "logo")]
    let length = {
        let length = if DISPLAY_READY.load(core::sync::atomic::Ordering::Relaxed) {
            let token=b" diamond.frameirq=1";
            command.get_mut(length..length+token.len()).ok_or(Error::Tags)?.copy_from_slice(token);
            length+token.len()
        } else { length };
        let zoom = (SPLASH_ZOOM.load(core::sync::atomic::Ordering::Relaxed) as usize + 50) / 100;
        let mut option = *b" diamond.zoom=000";
        let n = option.len();
        option[n-3] += (zoom/100) as u8;
        option[n-2] += (zoom/10%10) as u8;
        option[n-1] += (zoom%10) as u8;
        command.get_mut(length..length+n).ok_or(Error::Tags)?.copy_from_slice(&option);
        let phase = SPLASH_PHASE.load(core::sync::atomic::Ordering::Relaxed);
        let mut phase_arg = *b" diamond.phase=0000";
        let mut value = phase;
        for digit in phase_arg.iter_mut().rev().take(4) {
            *digit += (value % 10) as u8;
            value /= 10;
        }
        let end = length + n + phase_arg.len();
        command.get_mut(length+n..end).ok_or(Error::Tags)?.copy_from_slice(&phase_arg);
        let elapsed=splash_ticks().wrapping_sub(SPLASH_START.load(core::sync::atomic::Ordering::Relaxed));
        let end=append_time(&mut command,end,b" diamond.lk_ms=",elapsed)?;
        let end=append_time(&mut command,end,b" diamond.lk_read_ms=",timing.read)?;
        append_time(&mut command,end,b" diamond.lk_verify_ms=",timing.verify)?
    };
    atags(tags, image.ramdisk_size - SECTOR, &command[..length])?;
    #[cfg(feature = "logo")]
    unsafe { lk_splash_clock_stop() };
    unsafe { linux_enter(KERNEL_ADDR as u32, TAGS_ADDR as u32) }
}
#[cfg(feature = "logo")]
fn show_logo() {
    // Limit the startup load until Linux has initialized the power driver and
    // the dashboard can restore the user's saved brightness.
    let brightness = 35;
    #[cfg(feature = "ram64")]
    let brightness = if USB_PARK.load(core::sync::atomic::Ordering::Relaxed) { 12 } else { brightness };
    log(b"Diamond LK: drawing boot splash\r\n\0");
    if BOOT_PMIC_READY.load(core::sync::atomic::Ordering::Relaxed) {
        let ready = unsafe { lk_splash_keys_init() } != 0;
        SPLASH_KEYS_READY.store(ready, core::sync::atomic::Ordering::Relaxed);
    }
    unsafe { lk_splash_axis_init() };
    SPLASH_START.store(splash_ticks(), core::sync::atomic::Ordering::Relaxed);
    unsafe { lk_splash_reset() };
    paint_status(1, false);
    if DISPLAY_READY.load(core::sync::atomic::Ordering::Relaxed) {
        unsafe { lk_display_refresh(FB as u32, SPLASH_BYTES as u32); mt6592_backlight_on(brightness); lk_splash_clock_start(); }
        return;
    }
    let result = unsafe { lk_display(FB as u32, brightness) };
    if result != 0 {
        log(match result {
            -3 => b"Diamond LK: display clocks failed\r\n\0",
            -4 => b"Diamond LK: DSI panel initialization failed\r\n\0",
            _ => b"Diamond LK: scanout failed\r\n\0",
        });
        return;
    }
    DISPLAY_READY.store(true, core::sync::atomic::Ordering::Relaxed);
    unsafe { lk_splash_clock_start() };
}
#[no_mangle]
pub extern "C" fn lk_main(bootarg: usize) -> ! {
    #[cfg(feature = "power-test")]
    let (usbdl, reset_control, watchdog_mode) = unsafe {
        (core::ptr::read_volatile(0x10002030 as *const u32),
         core::ptr::read_volatile(0x10002058 as *const u32),
         core::ptr::read_volatile(0x10007000 as *const u32))
    };
    unsafe {
        // Preserve unrelated mode bits using the MT6592 board watchdog sequence.
        let wdt = 0x10007000 as *mut u32;
        let top = 0x10000500 as *mut u32;
        core::ptr::write_volatile(wdt, (core::ptr::read_volatile(wdt) & !0x4f) | 0x22000000);
        core::ptr::write_volatile(top, (core::ptr::read_volatile(top) & !1) | 0x22000000);
        core::ptr::write_volatile(0x10007008 as *mut u32, 0x1971);
        // Microsoft mt6592_reset_clear_brom_download_flag, normal LK entry.
        core::ptr::write_volatile(0x10002050 as *mut u32, 0xad98);
        let reset_control = 0x10002058 as *mut u32;
        core::ptr::write_volatile(reset_control, core::ptr::read_volatile(reset_control) & !1);
        core::ptr::write_volatile(0x10002050 as *mut u32, 0);
        core::ptr::write_volatile(0x10002030 as *mut u32, 0);
        core::arch::asm!("dsb sy", "isb", options(nostack));
        lk_led_init();
        lk_led_set(LED_RED);
        if !cfg!(feature = "display-test") {
            mt6592_uart_init();
        }
    }
    log(b"Diamond LK: starting\r\n\0");
    let intent = unsafe { lk_take_boot_intent() };
    let boot_reason = preloader_boot_reason(bootarg);
    if unsafe { core::ptr::read_volatile(0x10002030 as *const u32) & 1 != 0 || core::ptr::read_volatile(0x10002058 as *const u32) & 1 != 0 } {
        log(b"Diamond LK: BROM download flag clear failed\r\n\0");
    }
    #[cfg(feature = "power-test")]
    power_probe(boot_reason, usbdl, reset_control, watchdog_mode);
    #[cfg(feature = "logo")]
    if cfg!(feature = "display-test") {
        let result = unsafe { lk_display(FB as u32, 100) };
        unsafe { lk_led_set(if result == 0 { LED_GREEN } else { LED_RED }) };
        halt();
    }
    charge_park(boot_reason, intent);
    #[cfg(feature = "logo")]
    show_logo();
    update_boot_led();
    if let Err(error) = boot() {
        unsafe { lk_led_set(LED_RED) };
        let stage = match error {
            Error::Header => 1,
            Error::Bounds => 2,
            Error::Component => 3,
            Error::Digest => 4,
            Error::Kernel => 5,
            Error::Tags => 6,
            Error::Io => 7,
        };
        status(stage, true);
        log(match error {
            Error::Header => b"Diamond LK: invalid Diamond boot container\r\n\0",
            Error::Bounds => b"Diamond LK: image exceeds slot\r\n\0",
            Error::Component => b"Diamond LK: invalid MTK component\r\n\0",
            Error::Digest => b"Diamond LK: boot image hash mismatch\r\n\0",
            Error::Kernel => b"Diamond LK: invalid ARM zImage\r\n\0",
            Error::Tags => b"Diamond LK: ATAGS overflow\r\n\0",
            Error::Io => b"Diamond LK: eMMC read failed\r\n\0",
        });
        #[cfg(feature = "ram64")]
        if USB_PARK.load(core::sync::atomic::Ordering::Relaxed) {
            ram64_stop(boot_splash::message(stage, true), None);
        }
    }
    shutdown_board()
}
