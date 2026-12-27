// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{fs, io, process::Command};
#[cfg(target_os = "linux")]
use std::os::unix::process::CommandExt;

#[derive(Clone, Copy, PartialEq, Eq)]
struct CpuMask([u8; 128]);

impl CpuMask {
    fn available() -> io::Result<Self> {
        let mut mask = Self([0; 128]);
        #[cfg(target_os = "linux")]
        if unsafe { sched_getaffinity(0, mask.0.len(), mask.0.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        #[cfg(not(target_os = "linux"))]
        { mask.0[0] = 1; }
        Ok(mask)
    }
    fn from_sysfs(name: &str) -> io::Result<Self> {
        let list = fs::read_to_string(format!("/sys/devices/system/cpu/{name}"))?;
        let mut mask = Self([0; 128]);
        for range in list.trim().split(',') {
            let (first, last) = range.split_once('-').unwrap_or((range, range));
            let (Ok(first), Ok(last)) = (first.parse::<usize>(), last.parse::<usize>()) else { continue; };
            for cpu in first..=last.min(mask.0.len() * 8 - 1) {
                mask.0[cpu / 8] |= 1 << (cpu % 8);
            }
        }
        if mask.count() == 0 { return Err(io::Error::other("Empty CPU mask")); }
        Ok(mask)
    }
    fn apply_group(&self, group: u32) {
        // The app runner and its descendants share the application's process group.
        for entry in fs::read_dir("/proc").into_iter().flatten().flatten() {
            let Ok(pid) = entry.file_name().to_string_lossy().parse::<u32>() else { continue; };
            let Ok(stat) = fs::read_to_string(entry.path().join("stat")) else { continue; };
            let Some((_, fields)) = stat.rsplit_once(')') else { continue; };
            if fields.split_whitespace().nth(2).and_then(|v| v.parse::<u32>().ok()) != Some(group) { continue; }
            for task in fs::read_dir(format!("/proc/{pid}/task")).into_iter().flatten().flatten() {
                if let Ok(tid) = task.file_name().to_string_lossy().parse() { let _ = self.apply(tid); }
            }
        }
    }
    fn contains(&self, cpu: usize) -> bool {
        cpu < self.0.len() * 8 && self.0[cpu / 8] & (1 << (cpu % 8)) != 0
    }
    fn count(&self) -> usize { self.0.iter().map(|b| b.count_ones() as usize).sum() }
    fn first(&self, count: usize) -> Self {
        let mut result = Self([0; 128]);
        for cpu in (0..self.0.len()*8).filter(|&cpu| self.contains(cpu)).take(count) {
            result.0[cpu / 8] |= 1 << (cpu % 8);
        }
        result
    }
    fn apply(&self, pid: i32) -> io::Result<()> {
        #[cfg(target_os = "linux")]
        if unsafe { sched_setaffinity(pid, self.0.len(), self.0.as_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        #[cfg(not(target_os = "linux"))]
        let _ = pid;
        Ok(())
    }
    fn apply_threads(&self) {
        if let Ok(tasks) = fs::read_dir("/proc/self/task") {
            for task in tasks.flatten() {
                if let Ok(pid) = task.file_name().to_string_lossy().parse() {
                    let _ = self.apply(pid);
                }
            }
        }
    }
}

#[cfg(target_os = "linux")]
extern "C" {
    fn sched_getaffinity(pid: i32, size: usize, mask: *mut u8) -> i32;
    fn sched_setaffinity(pid: i32, size: usize, mask: *const u8) -> i32;
}

fn governor(game: bool) {
    let Ok(policies) = fs::read_dir("/sys/devices/system/cpu/cpufreq") else { return; };
    let choices = if game { ["performance", "schedutil", "ondemand"] }
        else { ["schedutil", "conservative", "ondemand"] };
    for policy in policies.flatten().filter(|p| p.file_name().to_string_lossy().starts_with("policy")) {
        let path = policy.path();
        let available = fs::read_to_string(path.join("scaling_available_governors")).unwrap_or_default();
        for name in choices {
            if available.split_whitespace().any(|v| v == name) && fs::write(path.join("scaling_governor"), name).is_ok() { break; }
        }
    }
}

pub fn prepare_game(command: &mut Command) {
    #[cfg(target_os = "linux")]
    if let Ok(mask) = CpuMask::from_sysfs("possible") {
        unsafe { command.pre_exec(move || mask.apply(0)); }
    }
    #[cfg(not(target_os = "linux"))]
    let _ = command;
}

pub struct Policy {
    available: Option<CpuMask>,
    game: bool,
    standby: bool,
    group: Option<u32>,
}

impl Policy {
    pub fn new() -> Self {
        Self { available: None, game: false, standby: false, group: None }
    }
    pub fn update(&mut self, game: bool, standby: bool, app_group: Option<u32>) {
        let online = CpuMask::from_sysfs("online").ok().or(self.available).or_else(|| CpuMask::available().ok());
        let Some(mask) = online else { return; };
        let cores_changed = self.available != online;
        if cores_changed || game != self.game {
            governor(game);
        }
        if cores_changed || game != self.game || app_group != self.group {
            self.group = app_group;
            if let Some(group) = app_group { mask.apply_group(group); }
        }
        if cores_changed || standby != self.standby {
            // Keep the awake dashboard schedulable away from USB and MMC IRQs.
            let dashboard = if standby { mask.first(1) } else { mask };
            dashboard.apply_threads();
        }
        self.available = online;
        self.game = game;
        self.standby = standby;
    }
}
