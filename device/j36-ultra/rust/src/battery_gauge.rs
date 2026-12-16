// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Common power_supply gauge reader. Never infer stored charge from charger
//! current limits or from elapsed time. All counter pairs come from one device.
use std::{fs::{self,File}, io::Read, path::Path, time::{Duration,Instant}};

fn number(path: &Path) -> Option<u64> {
    let mut bytes = Vec::new();
    File::open(path).ok()?.take(65).read_to_end(&mut bytes).ok()?;
    if bytes.len() > 64 { return None; }
    std::str::from_utf8(&bytes).ok()?.trim().parse().ok()
}

fn percentage(now: u64, full: u64) -> Option<u8> {
    // Same-unit charge or energy counters; reject missing or inconsistent
    // samples instead of saturating a bogus report to 100%.
    if full == 0 || now > full { return None; }
    Some(((u128::from(now) * 100 + u128::from(full) / 2) / u128::from(full)) as u8)
}

pub fn reported_capacity(path: &Path) -> Option<u8> {
    if number(&path.join("present")) == Some(0) { return None; }
    number(&path.join("capacity")).filter(|v| *v <= 100).map(|v| v as u8)
        .or_else(|| percentage(number(&path.join("charge_now"))?, number(&path.join("charge_full"))?))
        .or_else(|| percentage(number(&path.join("energy_now"))?, number(&path.join("energy_full"))?))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn counter_ratio_is_bounded_and_overflow_free() {
        assert_eq!(percentage(0, 1000), Some(0));
        assert_eq!(percentage(160, 1000), Some(16));
        assert_eq!(percentage(600, 1000), Some(60));
        assert_eq!(percentage(u64::MAX, u64::MAX), Some(100));
        assert_eq!(percentage(1, 0), None);
        assert_eq!(percentage(1001, 1000), None);
    }

    #[test]
    fn charging_summary_settles_without_changing_capacity_or_hiding_low_charge() {
        let mut meter = Meter::default();
        let uv = Some(3_790_000);
        for _ in 0..60 { meter.capacity(Some(68), uv, true); }
        for _ in 0..30 { assert_eq!(meter.capacity(Some(60), uv, true), Some(60)); }
        assert_eq!(meter.charging_summary().as_deref(), Some("64"));
        for _ in 0..30 { meter.capacity(Some(60), uv, true); }
        assert_eq!(meter.charging_summary(), None);
        for (pct, voltage, online) in [(62,uv,false),(10,uv,true),(55,None,true),
            (52,Some(3_280_000),true),(0,uv,true),(3,uv,true)] {
            for _ in 0..60 { meter.capacity(Some(60), uv, true); }
            meter.capacity(Some(pct), voltage, online);
            assert_eq!(meter.charging_summary(), None);
        }
    }

    #[test]
    fn power_loss_must_persist_and_unplugging_cancels_reduction() {
        let mut budget = BackgroundBudget::default();
        let start = Instant::now();
        let mut sample = |s, online, pct| budget.observe(start + Duration::from_secs(s), online, pct);
        assert!(!sample(0, true, Some(5)));
        assert!(!sample(1, true, Some(0)));
        assert!(!sample(2, true, Some(5)));
        assert!(!sample(20, true, Some(4)));
        assert!(!sample(34, true, Some(3)));
        assert!(sample(35, true, Some(3)));
        assert!(sample(36, true, Some(4)));
        assert!(sample(65, true, Some(4)));
        assert!(!sample(66, true, Some(4)));
        assert!(!sample(70, true, Some(2)));
        assert!(sample(86, true, Some(2)));
        assert!(!sample(87, false, Some(2)));
        assert!(!sample(90, true, None));
    }

    #[test]
    fn input_detection_uses_supply_type_and_online_state() {
        let class = std::env::temp_dir().join(format!("diamond-supply-{}", std::process::id()));
        fs::create_dir(&class).unwrap();
        let port = class.join("unfamiliar-port-name");
        fs::create_dir(&port).unwrap();
        fs::write(port.join("online"), "1\n").unwrap();
        fs::write(port.join("type"), "Battery\n").unwrap();
        assert!(!external_power(&class));
        for kind in ["USB", "USB_PD", "Mains", "Wireless"] {
            fs::write(port.join("type"), kind).unwrap();
            assert!(external_power(&class));
        }
        fs::write(port.join("online"), "0").unwrap();
        assert!(!external_power(&class));
        fs::remove_dir_all(class).unwrap();
    }
}


/// Only online input supplies count. USB enumeration alone is insufficient.
pub fn external_power(class: &Path) -> bool {
    fs::read_dir(class).into_iter().flatten().flatten().any(|entry| {
        let path = entry.path();
        let Ok(kind) = fs::read_to_string(path.join("type")) else {return false};
        let kind = kind.trim();
        (matches!(kind, "Mains" | "Wireless" | "USB") || kind.starts_with("USB_"))
            && number(&path.join("online")) == Some(1)
    })
}

/// Display only. Both dashboards feed this once per second. Never use
/// a filtered percentage to make hardware or shutdown decisions.
#[derive(Default)]
pub struct Meter {
    last: Option<u32>,
    zeroes: u8,
    recovery: u8,
    charging_samples: std::collections::VecDeque<u8>,
}
impl Meter {
    pub fn capacity(&mut self, capacity: Option<u32>, uv: Option<u32>, charging_online: bool) -> Option<u32> {
        let sample = capacity.filter(|v| *v <= 100);
        // A voltage-based gauge can dip when the screen wakes and rebound
        // when it sleeps. Smooth only the compact charging indicator. Keep
        // the actual reading for Device Info and background power policy.
        if let Some(pct) = sample.filter(|&p| charging_online && p > 20
            && uv.is_some_and(|v| v > 3_300_000)) {
            if self.charging_samples.len() == 60 { self.charging_samples.pop_front(); }
            self.charging_samples.push_back(pct as u8);
        } else {
            self.charging_samples.clear();
        }
        if sample == Some(0) {
            self.recovery = 0;
            self.zeroes = self.zeroes.saturating_add(1);
            let low = uv.is_none_or(|v| v <= 3_300_000);
            let confirm = if charging_online { 6 } else if low { 1 } else { 3 };
            if self.zeroes < confirm {
                // Don't carry a high percentage into a low-voltage dip.
                if low && self.last.is_some_and(|v| v > 5) { self.last = None; }
                return self.last;
            }
        } else {
            self.zeroes = 0;
            if charging_online && self.last == Some(0) && sample.is_some() {
                self.recovery += 1;
                if self.recovery < 3 { return Some(0); }
            }
            self.recovery = 0;
        }
        self.last = sample;
        sample
    }

    pub fn charging_summary(&self) -> Option<String> {
        let latest = u32::from(*self.charging_samples.back()?);
        let count = self.charging_samples.len() as u32;
        let total: u32 = self.charging_samples.iter().copied().map(u32::from).sum();
        let mean = (total + count / 2) / count;
        (mean != latest).then(|| mean.to_string())
    }
}

/// A charging label can persist while the battery loses charge. Ignore
/// short dips and require a sustained recovery before resuming background jobs.
#[derive(Default)]
pub struct BackgroundBudget {
    baseline: Option<u32>,
    since: Option<Instant>,
    reduced: bool,
}
impl BackgroundBudget {
    pub fn observe(&mut self, now: Instant, online: bool, measured: Option<u32>) -> bool {
        let Some(pct) = measured.filter(|v| online && *v <= 100) else {
            *self = Self::default();
            return false;
        };
        let baseline = *self.baseline.get_or_insert(pct);
        let change = if self.reduced { pct > baseline } else { pct < baseline };
        if !change {
            self.baseline = Some(pct);
            self.since = None;
        } else {
            let since = *self.since.get_or_insert(now);
            let hold = Duration::from_secs(if self.reduced { 30 } else { 15 });
            if now.saturating_duration_since(since) >= hold {
                self.reduced = !self.reduced;
                self.baseline = Some(pct);
                self.since = None;
            }
        }
        self.reduced
    }
}
