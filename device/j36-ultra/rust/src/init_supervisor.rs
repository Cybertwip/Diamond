// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{
    fs, io,
    os::unix::process::{CommandExt, ExitStatusExt},
    process::{Command, ExitStatus},
    thread,
    time::{Duration, Instant},
};

extern "C" {
    fn kill(pid: i32, sig: i32) -> i32;
}

pub const FAULT: &str = "/run/mixos-runtime-fault";

fn adopted_children() -> Vec<i32> {
    fs::read_dir("/proc")
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|entry| {
            let pid = entry.file_name().to_str()?.parse::<i32>().ok()?;
            let stat = fs::read_to_string(entry.path().join("stat")).ok()?;
            let (_, fields) = stat.rsplit_once(") ")?;
            (pid > 1 && fields.split_whitespace().nth(1) == Some("1")).then_some(pid)
        })
        .collect()
}

fn retire_runtime(group: i32) {
    for signal in [15, 9] {
        unsafe {
            kill(-group, signal);
        }
        for _ in 0..12 {
            while unsafe { super::waitpid(-1, std::ptr::null_mut(), 1) } > 0 {}
            let children = adopted_children();
            if children.is_empty() {
                return;
            }
            for child in children {
                unsafe {
                    kill(child, signal);
                }
            }
            thread::sleep(Duration::from_millis(40));
        }
    }
}

pub fn supervise() -> ! {
    let mut recovery = false;
    loop {
        let started = Instant::now();
        let child = Command::new("/init")
            .arg(if recovery {
                "--recover-runtime"
            } else {
                "--runtime"
            })
            .process_group(0)
            .spawn();
        if let Ok(runtime) = child {
            let pid = runtime.id() as i32;
            let mut status = 0;
            loop {
                let ended = unsafe { super::waitpid(-1, &mut status, 0) };
                if ended == pid {
                    break;
                }
                if ended < 0 && io::Error::last_os_error().kind() != io::ErrorKind::Interrupted {
                    break;
                }
            }
            let uptime = fs::read_to_string("/proc/uptime").unwrap_or_default();
            let message = format!(
                "MixOS runtime {pid} exited with {} at uptime {}\n",
                ExitStatus::from_raw(status),
                uptime.trim()
            );
            let _ = fs::write(FAULT, &message);
            let _ = fs::write("/dev/kmsg", format!("<2>{message}"));
            retire_runtime(pid);
            if super::shutting_down() || (recovery && started.elapsed() < Duration::from_secs(60)) {
                let _ = fs::write("/power-transition", "1");
                // The card may be the component that failed. Give the record a
                // chance to reach persistent storage without blocking PID 1.
                let (tx, rx) = std::sync::mpsc::channel();
                thread::spawn(move || {
                    let path = super::layout::path("/usb/config/init-crash.log", "/usb/init-crash.log");
                    let _ = tx.send(super::persist_log(path, message.as_bytes()));
                });
                let _ = rx.recv_timeout(Duration::from_secs(2));
                super::request_power_transition(false, false, None);
            }
        }
        recovery = true;
        thread::sleep(Duration::from_millis(300));
    }
}
