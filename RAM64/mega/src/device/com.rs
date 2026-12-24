fn port_number(name: &str) -> Option<u32> {
    let digits = name.strip_prefix("COM")?;
    if digits.starts_with('0') || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    digits.parse().ok()
}

pub(super) fn com_names(devices: &[u16]) -> Vec<String> {
    let mut numbers: Vec<_> = devices
        .split(|&ch| ch == 0)
        .filter_map(|name| port_number(&String::from_utf16_lossy(name)))
        .collect();
    numbers.sort_unstable();
    numbers.dedup();
    numbers.into_iter().map(|n| format!("COM{n}")).collect()
}

pub(super) fn device_path(name: &str) -> Option<String> {
    port_number(&name.to_ascii_uppercase()).map(|n| format!(r"\\.\COM{n}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lists_only_numbered_ports_in_numeric_order() {
        let devices: Vec<_> = "COM12\0COM2\0C:\0COM2\0COM0\0COMx\0COM+3\0COM1\0\0"
            .encode_utf16()
            .collect();
        assert_eq!(com_names(&devices), ["COM1", "COM2", "COM12"]);
        assert_eq!(device_path("com12").as_deref(), Some(r"\\.\COM12"));
        assert!(device_path(r"COM1\anything").is_none());
    }
}
