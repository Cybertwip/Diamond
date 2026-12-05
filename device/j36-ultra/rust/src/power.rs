// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{fs, io, process::Command, time::{Duration, Instant}};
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
    let choices = if game { ["schedutil", "ondemand", "conservative"] }
        else { ["schedutil", "conservative", "ondemand"] };
    for policy in policies.flatten().filter(|p| p.file_name().to_string_lossy().starts_with("policy")) {
        let path = policy.path();
        let available = fs::read_to_string(path.join("scaling_available_governors")).unwrap_or_default();
        for name in choices {
            if available.split_whitespace().any(|v| v == name) && fs::write(path.join("scaling_governor"), name).is_ok() { break; }
        }
    }
}

fn usage(mask: CpuMask) -> Option<(u64, u64)> {
    let stat = fs::read_to_string("/proc/stat").ok()?;
    let (mut total, mut idle) = (0, 0);
    for line in stat.lines() {
        let mut fields = line.split_whitespace();
        let Some(cpu) = fields.next().and_then(|s| s.strip_prefix("cpu")).and_then(|s| s.parse::<usize>().ok()) else { continue; };
        if !mask.contains(cpu) { continue; }
        let values: Vec<u64> = fields.take(8).filter_map(|s| s.parse().ok()).collect();
        if values.len() < 4 { continue; }
        total += values.iter().sum::<u64>();
        idle += values[3] + values.get(4).copied().unwrap_or(0);
    }
    Some((total, idle))
}

pub struct Policy {
    available: Option<CpuMask>,
    active: usize,
    game: bool,
    standby: bool,
    booting: bool,
    next: Instant,
    previous: Option<(u64, u64)>,
    quiet: u8,
}

impl Policy {
    pub fn new() -> Self {
        let available = CpuMask::from_sysfs("online").or_else(|_| CpuMask::available()).ok();
        let active = available.map_or(1, |m| m.count());
        // Keep all cores available while startup workers initialize. The
        // normal governor raises frequency under load without forcing idle
        // cores to their highest clock before power telemetry is available.
        governor(false);
        if !std::path::Path::new("/sys/devices/system/cpu/cpufreq/policy0").exists() {
            eprintln!("MixOS: CPUFreq unavailable; using scheduler affinity and kernel idle");
        }
        Self { available, active, game: false, standby: false, booting: true, next: Instant::now(), previous: None, quiet: 0 }
    }
    pub fn prepare_game(&self, command: &mut Command) {
        #[cfg(target_os = "linux")]
        if let Some(mask) = CpuMask::from_sysfs("possible").ok().or(self.available) {
            unsafe { command.pre_exec(move || mask.apply(0)); }
        }
        #[cfg(not(target_os = "linux"))]
        let _ = command;
    }
    pub fn update(&mut self, game: bool, standby: bool, booting: bool, app_group: Option<u32>) {
        let now = Instant::now();
        let changed = self.game != game || self.standby != standby || self.booting != booting;
        if self.game != game { governor(game); }
        self.booting = booting;
        self.game = game;
        self.standby = standby;
        if !changed && now < self.next { return; }
        self.next = now + Duration::from_secs(1);
        let previous_mask = self.available;
        self.available = CpuMask::from_sysfs("online").ok().or(previous_mask);
        let Some(mask) = self.available else { return; };
        let cores_changed = previous_mask != self.available;
        if cores_changed || (game && changed) {
            self.previous = None;
            governor(game);
            if let Some(group) = app_group { mask.apply_group(group); }
        }
        let minimum = mask.count().min(if standby || game { 1 } else { 2 });
        let maximum = mask.count();
        let mut count = self.active.clamp(minimum, maximum);
        if booting || game {
            count = maximum;
            self.quiet = 0;
        } else if changed || standby {
            count = minimum;
            self.quiet = 0;
        } else if let (Some((total, idle)), Some((old_total, old_idle))) = (usage(mask.first(count)), self.previous) {
            let elapsed = total.saturating_sub(old_total);
            let busy = elapsed.saturating_sub(idle.saturating_sub(old_idle));
            if elapsed > 0 && busy * 100 >= elapsed * 70 {
                count = (count + 1).min(maximum);
                self.quiet = 0;
            } else if elapsed > 0 && busy * 100 <= elapsed * 25 {
                self.quiet = self.quiet.saturating_add(1);
                if self.quiet >= 5 { count = count.saturating_sub(1).max(minimum); self.quiet = 0; }
            } else { self.quiet = 0; }
        }
        if count != self.active || cores_changed { mask.first(count).apply_threads(); self.active = count; }
        self.previous = usage(mask.first(count));
    }
}
