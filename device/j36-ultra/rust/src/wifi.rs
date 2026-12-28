// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{
    fs::{self, OpenOptions}, io::{self, Write},
    os::unix::{fs::OpenOptionsExt, net::UnixDatagram},
    path::Path, process::{Child, Command, Stdio},
    sync::{mpsc::{self, Receiver, SyncSender}, Arc, atomic::{AtomicBool, Ordering}}, thread,
    time::{Duration, Instant},
};

const ROOT: &str = "/usb/system/network";
fn conf_path() -> &'static str { super::layout::wifi_config() }
const RUN: &str = "/run/diamond-wifi";
const SERVER: &str = "/run/diamond-wifi/wlan0";
const CLIENT: &str = "/run/diamond-wifi/client";
const EVENTS: &str = "/run/diamond-wifi/events";
const LEASE: &str = "/run/diamond-wifi/lease";
const WIRED_LEASE: &str = "/run/diamond-wifi/ethernet";
const DHCP_HOOK: &str = "/usb/system/network/dhcp-hook";
const DHCP_CONFIG: &str = "/run/diamond-wifi/dhcpcd.conf";

// This directory is already mounted read-only for Android. Never expose the
// supplicant control directory, AP identifiers, saved profiles or raw replies.
const RADIO: &str = "/run/diamond-alerts/wifi";
fn radio_snapshot(status: &str, signal: &str) -> String {
    let field = |key: &str| status.lines().find_map(|line| line.strip_prefix(key)).unwrap_or("");
    let state = match field("wpa_state=") {
        "INTERFACE_DISABLED" => 0, "SCANNING" => 2, "AUTHENTICATING" | "ASSOCIATING" => 3,
        "ASSOCIATED" => 4, "4WAY_HANDSHAKE" => 5, "GROUP_HANDSHAKE" => 6, "COMPLETED" => 7,
        _ => 1,
    };
    if state != 7 { return format!("1 {state} 0 -127 0 0 -1\n"); }
    let freq = field("freq=").parse::<u32>().unwrap_or(0);
    let generation = field("wifi_generation=").parse::<u8>().unwrap_or(0);
    let rssi = signal.lines().find_map(|l| l.strip_prefix("RSSI=")?.parse::<i8>().ok())
        .filter(|v| (-126..0).contains(v)).unwrap_or(-127);
    let rate = signal.lines().find_map(|l| l.strip_prefix("LINKSPEED=")?.parse::<u16>().ok()).unwrap_or(0);
    // WifiInfo.SECURITY_TYPE_* values. Unknown modes must never look open.
    let security = match field("key_mgmt=") {
        "NONE" if matches!(field("pairwise_cipher="), "" | "NONE") => 0,
        "WPA-PSK" | "WPA2-PSK" | "WPA2-PSK-SHA256" | "FT-PSK" => 2,
        "WPA-EAP" | "WPA2-EAP" => 3, "SAE" | "FT-SAE" => 4, "OWE" => 6,
        _ => -1,
    };
    format!("1 {state} {freq} {rssi} {rate} {generation} {security}\n")
}
#[test]
fn android_radio_only_publishes_numeric_link_state() {
    let reply = "wpa_state=COMPLETED\nssid=private\nbssid=01:23:45:67:89:ab\nip_address=192.0.2.1\nkey_mgmt=WPA2-PSK\nfreq=2437\nwifi_generation=4\n";
    let signal = "RSSI=-67\nLINKSPEED=54\n";
    assert_eq!(radio_snapshot(reply, signal), "1 7 2437 -67 54 4 2\n");
    assert_eq!(radio_snapshot("wpa_state=SCANNING\nfreq=5220", signal), "1 2 0 -127 0 0 -1\n");
    assert_eq!(radio_snapshot("wpa_state=COMPLETED\nfreq=oops\nkey_mgmt=NONE\npairwise_cipher=WEP40",
        "RSSI=255\nLINKSPEED=-1"), "1 7 0 -127 0 0 -1\n");
}

#[derive(Clone)]
struct Network { ssid: String, bssid: String, secure: bool, supported: bool, signal: i32 }
#[derive(Clone, Default)]
struct Snapshot { networks: Vec<Network>, message: String, connected: bool, signal: Option<i32>, bssid: Option<String> }
enum Request { Connect(Network, String) }
fn command(name: &str) -> Command {
    let mut cmd = Command::new(format!("{ROOT}/lib/ld-linux-armhf.so.3"));
    cmd.args(["--library-path", &format!("{ROOT}/lib"), &format!("{ROOT}/bin/{name}")])
        .env("LD_LIBRARY_PATH", format!("{ROOT}/lib"))
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    #[cfg(target_os = "linux")]
    {
        use std::os::unix::process::CommandExt;
        // Foreground applications can be stopped and resumed as a group.
        // Keep both network daemons outside any interactive job.
        cmd.process_group(0);
        let parent = std::process::id() as i32;
        unsafe { cmd.pre_exec(move || {
            if super::prctl(1, 9, 0, 0, 0) != 0 { return Err(io::Error::last_os_error()); }
            if super::getppid() != parent { return Err(io::Error::other("Dashboard exited")); }
            Ok(())
        }); }
    }
    cmd
}
fn save_config(bytes: &[u8]) -> io::Result<()> {
    let temporary = std::path::Path::new(conf_path()).with_extension("tmp");
    let temp = temporary.as_path();
    let _ = fs::remove_file(temp);
    let mut f = OpenOptions::new().write(true).create_new(true).mode(0o600).open(temp)?;
    f.write_all(bytes)?;
    f.sync_all()?;
    fs::rename(temp, conf_path())?;
    fs::File::open(std::path::Path::new(conf_path()).parent().unwrap())?.sync_all()
}
fn control(socket: &UnixDatagram, msg: &str) -> io::Result<String> {
    socket.send(msg.as_bytes())?;
    let mut reply = [0u8; 32768];
    let n = socket.recv(&mut reply)?;
    Ok(String::from_utf8_lossy(&reply[..n]).trim_end().to_owned())
}
fn ok(socket: &UnixDatagram, msg: &str) -> io::Result<()> {
    if control(socket, msg)? == "OK" { Ok(()) } else { Err(io::Error::other("Wi-Fi control rejected request")) }
}
fn scan_results(socket: &UnixDatagram) -> io::Result<Vec<Network>> {
    let reply = control(socket, "SCAN_RESULTS")?;
    if !reply.starts_with("bssid /") { return Err(io::Error::other("Invalid Wi-Fi scan results")); }
    let mut results = Vec::new();
    for line in reply.lines().skip(1) {
        let fields: Vec<_> = line.splitn(5, '\t').collect();
        if fields.len() != 5 || fields[4].is_empty() { continue; }
        let flags = fields[3];
        let secure = flags.contains("WPA") || flags.contains("WEP");
        let supported = !secure || flags.contains("PSK");
        results.push(Network { ssid: fields[4].into(), bssid: fields[0].into(), secure, supported, signal: fields[2].parse().unwrap_or(-100) });
    }
    results.sort_by_key(|n| std::cmp::Reverse(n.signal));
    Ok(results)
}

struct Scanner {
    events: UnixDatagram,
    link_changed: bool,
    last_scan: Option<Instant>,
    deadline: Option<Instant>,
    retry_at: Instant,
}

impl Scanner {
    fn attach() -> io::Result<Self> {
        let events = UnixDatagram::bind(EVENTS)?;
        events.set_read_timeout(Some(Duration::from_millis(600)))?;
        events.set_write_timeout(Some(Duration::from_millis(600)))?;
        events.connect(SERVER)?;
        ok(&events, "ATTACH")?;
        events.set_nonblocking(true)?;
        Ok(Self { events, link_changed: false, last_scan: None, deadline: None, retry_at: Instant::now() })
    }

    fn poll(&mut self, socket: &UnixDatagram, state: &mut Snapshot, can_scan: bool, panel_open: bool) -> bool {
        let now = Instant::now();
        let mut refresh = false;
        let mut buffer = [0u8; 512];
        for _ in 0..64 {
            let size = match self.events.recv(&mut buffer) {
                Ok(size) => size,
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                Err(_) => break,
            };
            let event = String::from_utf8_lossy(&buffer[..size]);
            match event.split_once('>').and_then(|(_, event)| event.split_whitespace().next()) {
                Some("CTRL-EVENT-CONNECTED" | "CTRL-EVENT-DISCONNECTED") => self.link_changed = true,
                Some("CTRL-EVENT-SCAN-RESULTS") => {
                    self.deadline = None;
                    self.last_scan = Some(now);
                    refresh = true;
                }
                Some("CTRL-EVENT-SCAN-FAILED") => {
                    self.deadline = None;
                    self.last_scan = None;
                    self.retry_at = now + Duration::from_secs(3);
                }
                Some("CTRL-EVENT-BSS-REMOVED") => refresh = true,
                _ => {},
            }
        }
        if self.deadline.is_some_and(|deadline| now >= deadline) {
            // Recover from a lost event without leaving the worker waiting forever.
            self.deadline = None;
            refresh = true;
        }
        if refresh {
            if let Ok(networks) = scan_results(socket) {
                state.networks = networks;
                if state.bssid.is_none() && matches!(state.message.as_str(), "SCANNING" | "DISCONNECTED" | "NO NETWORKS FOUND" | "SELECT NETWORK" | "SCAN UNAVAILABLE") {
                    state.message = if state.networks.is_empty() { "NO NETWORKS FOUND" } else { "SELECT NETWORK" }.into();
                }
            }
        }
        // Continue discovery on unconfigured devices after the panel closes.
        let interval = Duration::from_secs(if panel_open { 8 } else { 24 });
        if !can_scan || self.link_changed || (!panel_open && (state.connected || state.bssid.is_some())) ||
            self.deadline.is_some() || now < self.retry_at ||
            self.last_scan.is_some_and(|last| now.duration_since(last) < interval) {
            return refresh;
        }
        // An unassociated MT6592 needs the wildcard probe sweep to discover
        // nearby APs promptly. Keep established connections on passive sweeps.
        let reply = control(socket, if state.bssid.is_some() {
            "SCAN TYPE=ONLY passive=1"
        } else {
            "SCAN"
        });
        match reply.as_deref() {
            Ok("OK") => {
                self.last_scan = Some(now);
                self.deadline = Some(now + Duration::from_secs(12));
                if state.bssid.is_none() && state.networks.is_empty() { state.message = "SCANNING".into(); }
            }
            Ok("FAIL-BUSY") => self.retry_at = now + Duration::from_secs(3),
            _ => {
                self.retry_at = now + Duration::from_secs(5);
                if state.bssid.is_none() && state.networks.is_empty() { state.message = "SCAN UNAVAILABLE".into(); }
            }
        }
        true
    }
}

#[cfg(test)]
#[test]
fn scan_results_refresh_in_place_and_use_passive_probes_when_associated() {
    let (commands, supplicant) = UnixDatagram::pair().unwrap();
    commands.set_read_timeout(Some(Duration::from_secs(1))).unwrap();
    let (events, monitor) = UnixDatagram::pair().unwrap();
    events.set_nonblocking(true).unwrap();
    let worker = thread::spawn(move || {
        let mut command = [0u8; 64];
        for (expected, result) in [
            ("SCAN", "bssid / frequency / signal level / flags / ssid\n00:11:22:33:44:55\t2412\t-33\t[ESS]\tNearby\n"),
            ("SCAN TYPE=ONLY passive=1", "bssid / frequency / signal level / flags / ssid\n"),
        ] {
            let len = supplicant.recv(&mut command).unwrap();
            assert_eq!(&command[..len], expected.as_bytes());
            supplicant.send(b"OK\n").unwrap();
            monitor.send(b"<3>CTRL-EVENT-SCAN-RESULTS ").unwrap();
            let len = supplicant.recv(&mut command).unwrap();
            assert_eq!(&command[..len], b"SCAN_RESULTS");
            supplicant.send(result.as_bytes()).unwrap();
        }
    });
    let mut scanner = Scanner { events, link_changed: false, last_scan: None, deadline: None, retry_at: Instant::now() };
    let mut state = Snapshot::default();
    for associated in [false, true] {
        let panel_open = true;
        state.bssid = associated.then(|| "00:11:22:33:44:55".into());
        // Advance the completed scan past its refresh interval without waiting.
        scanner.last_scan = Some(Instant::now() - Duration::from_secs(25));
        scanner.poll(&commands, &mut state, true, panel_open);
        assert!(scanner.deadline.is_some());
        let deadline = Instant::now() + Duration::from_secs(1);
        while scanner.deadline.is_some() {
            assert!(Instant::now() < deadline, "No scan completion received");
            scanner.poll(&commands, &mut state, true, panel_open);
            thread::sleep(Duration::from_millis(1));
        }
        assert_eq!(state.networks.first().map(|n| n.ssid.as_str()), (!associated).then_some("Nearby"));
    }
    worker.join().unwrap();
}

fn connect(socket: &UnixDatagram, network: &Network, password: &str) -> io::Result<String> {
    if !network.supported || (network.secure && !(8..=63).contains(&password.len())) {
        return Err(io::Error::other("Unsupported network or password length"));
    }
    let id = control(socket, "ADD_NETWORK")?;
    if id.parse::<u32>().is_err() { return Err(io::Error::other("Cannot add network")); }
    let result = (|| {
        // The BSSID and escaped SSID originate in the supplicant scan response.
        if network.bssid.len() != 17 || !network.bssid.bytes().all(|b| b.is_ascii_hexdigit() || b == b':') {
            return Err(io::Error::other("Invalid BSSID"));
        }
        let ssid = decode_ssid(&network.ssid)?;
        let hex: String = ssid.iter().map(|b| format!("{b:02x}")).collect();
        ok(socket, &format!("SET_NETWORK {id} ssid {hex}"))?;
        if network.secure {
            // wpa_supplicant's quoted passphrase format does not support literal quotes.
            // Use its raw PSK format, derived without placing passwords in argv.
            let psk = psk_hex(password.as_bytes(), &ssid)?;
            ok(socket, &format!("SET_NETWORK {id} psk {psk}"))?;
        } else {
            ok(socket, &format!("SET_NETWORK {id} key_mgmt NONE"))?;
        }
        ok(socket, &format!("SELECT_NETWORK {id}"))
    })();
    if result.is_err() { let _ = ok(socket, &format!("REMOVE_NETWORK {id}")); }
    result.map(|_| id)
}
fn decode_ssid(s: &str) -> io::Result<Vec<u8>> {
    let mut out = Vec::new();
    let mut bytes = s.bytes();
    while let Some(b) = bytes.next() {
        if b != b'\\' { out.push(b); continue; }
        match bytes.next() {
            Some(b'x') => {
                let h = bytes.next().and_then(|v| (v as char).to_digit(16));
                let l = bytes.next().and_then(|v| (v as char).to_digit(16));
                match (h,l) { (Some(h),Some(l)) => out.push((h*16+l) as u8), _ => return Err(io::Error::other("Invalid SSID")) }
            }
            Some(b'n') => out.push(b'\n'), Some(b'r') => out.push(b'\r'), Some(b't') => out.push(b'\t'),
            Some(b'e') => out.push(27), Some(b'\\') => out.push(b'\\'), Some(b'"') => out.push(b'"'),
            _ => return Err(io::Error::other("Invalid SSID escape")),
        }
    }
    if out.is_empty() || out.len() > 32 { return Err(io::Error::other("Invalid SSID length")); }
    Ok(out)
}
// The bundled helper reads length-prefixed binary input on stdin and returns
// the WPA2 PBKDF2-HMAC-SHA1 result. No credential is passed on the command line.
fn psk_hex(password: &[u8], ssid: &[u8]) -> io::Result<String> {
    let mut child = command("diamond-psk").stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
    if let Some(mut input) = child.stdin.take() {
        input.write_all(&[password.len() as u8, ssid.len() as u8])?;
        input.write_all(password)?;
        input.write_all(ssid)?;
    }
    let output = child.wait_with_output()?;
    let psk = String::from_utf8_lossy(&output.stdout).trim().to_owned();
    if output.status.success() && psk.len() == 64 && psk.bytes().all(|b| b.is_ascii_hexdigit()) { Ok(psk) }
    else { Err(io::Error::other("PSK derivation failed")) }
}
fn stop_child(child: &mut Option<Child>) {
    if let Some(mut child) = child.take() { let _ = child.kill(); let _ = child.wait(); }
}
fn clear_lease(interface: &str) {
    let lease = if interface == "eth0" { WIRED_LEASE } else { LEASE };
    if !Path::new(lease).exists() && !Path::new(&format!("{RUN}/{interface}.dns")).exists() { return; }
    // Route forced shutdown through the same locked resolver update as an
    // ordinary loss of carrier. The other interface may still have a lease.
    if !Command::new(DHCP_HOOK).env("interface", interface).env("reason", "STOP")
        .status().is_ok_and(|s| s.success()) {
        let _ = fs::remove_file(lease);
        let _ = fs::remove_file(format!("{RUN}/{interface}.dns"));
    }
}
fn stop_dhcp(child: &mut Option<Child>, interface: &str) {
    if let Some(mut process) = child.take() {
        if !matches!(process.try_wait(), Ok(Some(_))) {
            // SIGTERM gives dhcpcd time to remove its addresses and routes.
            unsafe { super::kill(process.id() as i32, 15); }
            for _ in 0..20 {
                if matches!(process.try_wait(), Ok(Some(_))) { break; }
                thread::sleep(Duration::from_millis(50));
            }
            let _ = process.kill();
            let _ = process.wait();
        }
    }
    clear_lease(interface);
}
fn prepare_runtime() -> io::Result<()> {
    static READY: std::sync::Mutex<bool> = std::sync::Mutex::new(false);
    let mut ready = READY.lock().unwrap();
    if *ready { return Ok(()); }
    for path in [RUN, "/etc", "/run/dhcpcd", "/var/lib/dhcpcd"] {
        fs::create_dir_all(path)?;
    }
    fs::write("/etc/nsswitch.conf", "hosts: files dns\n")?;
    fs::write("/etc/hosts", "127.0.0.1 localhost\n")?;
    // No distribution configuration or shell is present in the initramfs.
    fs::write(DHCP_CONFIG, "clientid\nnoipv6\nnoipv4ll\noption routers\noption domain_name_servers\noption classless_static_routes\nrequire dhcp_server_identifier\n")?;
    *ready = true;
    Ok(())
}
fn start_dhcp(interface: &str) -> io::Result<Child> {
    prepare_runtime()?;
    clear_lease(interface);
    let metric = if interface == "eth0" { "100" } else { "600" };
    command("dhcpcd").args(["-B", "-4", "-t", "0", "-m", metric, "-f", DHCP_CONFIG,
        "-c", DHCP_HOOK, interface]).stderr(Stdio::inherit()).spawn()
}

// A USB adapter can arrive while the supplicant is starting, disabled or
// waiting on a scan. Let dhcpcd bring the link up and follow carrier changes.
fn ethernet(stopping: Arc<AtomicBool>, online: Arc<AtomicBool>) {
    let mut dhcp: Option<Child> = None;
    let mut next_start = Instant::now();
    clear_lease("eth0");
    while !stopping.load(Ordering::Acquire) {
        let attached = fs::canonicalize("/sys/class/net/eth0/device")
            .is_ok_and(|path| diamond_j36::usb::is_otg_controller_path(&path))
            && !Path::new("/power-transition").exists();
        if dhcp.is_some() && (!attached || dhcp.as_mut().is_some_and(|c| matches!(c.try_wait(), Ok(Some(_))))) {
            online.store(false, Ordering::Release);
            stop_dhcp(&mut dhcp, "eth0");
            if !attached { next_start = Instant::now(); }
        }
        if attached && dhcp.is_none() && Instant::now() >= next_start {
            next_start = Instant::now() + Duration::from_secs(3);
            dhcp = start_dhcp("eth0").map_err(|e| eprintln!("Diamond: Ethernet DHCP: {e}")).ok();
        }
        online.store(dhcp.is_some() && Path::new(WIRED_LEASE).is_file(), Ordering::Release);
        thread::park_timeout(Duration::from_millis(500));
    }
    stop_dhcp(&mut dhcp, "eth0");
}
fn write_runtime_config(cfg: &[u8]) -> io::Result<()> {
    let mut f = OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(format!("{RUN}/wpa.conf"))?;
    f.write_all(cfg)
}

fn has_saved_networks(sock: &UnixDatagram) -> io::Result<bool> {
    let profiles = control(sock, "LIST_NETWORKS")?;
    Ok(profiles.lines().skip(1).any(|row|
        row.split('\t').next().is_some_and(|id| id.parse::<u32>().is_ok()) && !row.ends_with("[DISABLED]")))
}

fn client_socket(path: &str) -> io::Result<UnixDatagram> {
    let _ = fs::remove_file(path);
    let sock = UnixDatagram::bind(path)?;
    sock.set_read_timeout(Some(Duration::from_secs(2)))?;
    sock.set_write_timeout(Some(Duration::from_millis(600)))?;
    Ok(sock)
}

fn link_status(sock: &UnixDatagram) -> io::Result<String> {
    let reply = control(sock, "STATUS")?;
    if reply.lines().any(|line| line.starts_with("wpa_state=")) {
        Ok(reply)
    } else {
        Err(io::Error::new(io::ErrorKind::InvalidData, "Unexpected Wi-Fi status"))
    }
}

fn retry_status(error: &io::Error, misses: u8) -> bool {
    misses < 2 && matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut |
        io::ErrorKind::Interrupted | io::ErrorKind::InvalidData)
}

#[test]
fn background_link_change_prompts_status_without_disruptive_scans() {
    let (commands, supplicant) = UnixDatagram::pair().unwrap();
    commands.set_read_timeout(Some(Duration::from_millis(50))).unwrap();
    let (events, monitor) = UnixDatagram::pair().unwrap();
    events.set_nonblocking(true).unwrap();
    let mut scanner = Scanner { events, link_changed: false, last_scan: None, deadline: None, retry_at: Instant::now() };
    let mut state = Snapshot { connected: true, ..Default::default() };
    assert!(!scanner.poll(&commands, &mut state, true, false));
    monitor.send(b"<3>CTRL-EVENT-DISCONNECTED").unwrap();
    assert!(!scanner.poll(&commands, &mut state, false, false));
    assert!(std::mem::take(&mut scanner.link_changed));
    monitor.send(b"<3>CTRL-EVENT-CONNECTED").unwrap();
    assert!(!scanner.poll(&commands, &mut state, false, false));
    assert!(scanner.link_changed);
    let err = link_status(&commands).unwrap_err();
    assert!(retry_status(&err, 0) && retry_status(&err, 1));
    assert!(!retry_status(&err, 2));
    assert!(!retry_status(&io::ErrorKind::ConnectionRefused.into(), 0));
    supplicant.send(b"OK").unwrap();
    assert!(retry_status(&link_status(&commands).unwrap_err(), 0));
    supplicant.send(b"wpa_state=COMPLETED\n").unwrap();
    assert_eq!(link_status(&commands).unwrap(), "wpa_state=COMPLETED");
}

fn worker(rx: Receiver<Request>, tx: SyncSender<Snapshot>, stopping: Arc<AtomicBool>, panel_open: Arc<AtomicBool>) {
    let _ = fs::remove_file(RADIO);
    let mut state = Snapshot { message: "WAITING FOR WI-FI".into(), ..Default::default() };
    let mut supplicant = None;
    let mut dhcp: Option<Child> = None;
    let mut socket = None::<(UnixDatagram, Scanner)>;
    let mut pending = None::<(String, Instant)>;
    let mut next_status = Instant::now();
    let mut next_start = Instant::now();
    let mut next_dhcp = Instant::now();
    let mut next_reconnect = Instant::now();
    let mut saved_networks = false;
    let mut joining = false;
    let mut associated_network = None::<String>;
    let mut awaiting_preferences = false;
    let mut requested_network = None;
    let mut status_misses = 0;
    let mut generation = 0u64;
    let mut endpoint = CLIENT.to_owned();
    let mut delay = Duration::ZERO;
    while !stopping.load(Ordering::Acquire) {
        match rx.recv_timeout(delay) {
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Ok(Request::Connect(net, pass)) => requested_network = Some((net, pass)),
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
        delay = Duration::from_millis(if state.connected { 150 } else { 80 });
        let preferences_ready = super::layout::preferences_ready();
        if awaiting_preferences && preferences_ready {
            awaiting_preferences = false;
            if Path::new(conf_path()).is_file() {
                // Userdata can mount after the radio. Reuse the running driver
                // and control sockets instead of repeating firmware startup.
                let reload = socket.as_ref().is_some_and(|(sock, _)| {
                    fs::read(conf_path()).and_then(|cfg| write_runtime_config(&cfg))
                        .and_then(|_| ok(sock, "RECONFIGURE"))
                        .and_then(|_| has_saved_networks(sock))
                        .map(|saved| saved_networks = saved).is_ok()
                });
                if !reload {
                    socket = None;
                    stop_dhcp(&mut dhcp, "wlan0");
                    stop_child(&mut supplicant);
                    associated_network = None;
                    state.connected = false;
                    next_start = Instant::now();
                }
                next_status = Instant::now();
                next_reconnect = Instant::now();
            }
        }
        if preferences_ready || Path::new(super::layout::PREFS_ERROR).exists() {
            if let Some((sock, scanner)) = &mut socket {
                if let Some((net, pass)) = requested_network.take() {
                    stop_dhcp(&mut dhcp, "wlan0");
                    associated_network = None;
                    scanner.deadline = None;
                    next_status = Instant::now();
                    state.connected = false;
                    state.bssid = None;
                    state.signal = None;
                    match connect(sock, &net, &pass) {
                        Ok(id) => { pending = Some((id, Instant::now())); state.message = "CONNECTING".into(); }
                        Err(_) => state.message = "CONNECTION FAILED".into(),
                    }
                    let _ = tx.try_send(state.clone());
                }
            }
        }
        let ready = Path::new("/sys/class/net/wlan0").exists()
            && Path::new(ROOT).is_dir() && !Path::new("/power-transition").exists();
        if socket.is_none() && ready && Instant::now() >= next_start {
            next_start = Instant::now() + Duration::from_secs(2);
            let result = (|| -> io::Result<()> {
                prepare_runtime()?;
                clear_lease("wlan0");
                let _ = fs::remove_file(EVENTS);
                let _ = fs::remove_file(SERVER);
                awaiting_preferences = !preferences_ready;
                let cfg = preferences_ready.then(|| fs::read(conf_path()).ok()).flatten()
                    .or_else(|| fs::read("/opt/diamond/etc/wifi.conf").ok())
                    .unwrap_or_else(|| b"ctrl_interface=/run/diamond-wifi\nupdate_config=1\n".to_vec());
                write_runtime_config(&cfg)?;
                supplicant = Some(command("wpa_supplicant").args(["-i", "wlan0", "-D", "nl80211", "-c", &format!("{RUN}/wpa.conf")]).stderr(Stdio::inherit()).spawn()?);
                let sock = client_socket(&endpoint)?;
                let deadline = Instant::now()+Duration::from_secs(20);
                while Instant::now()<deadline {
                    if let Some(status) = supplicant.as_mut().unwrap().try_wait()? {
                        return Err(io::Error::other(format!("wpa_supplicant exited {status}")));
                    }
                    if stopping.load(Ordering::Acquire) { return Err(io::Error::other("Wi-Fi stopping")); }
                    if sock.connect(SERVER).is_ok() && matches!(control(&sock, "PING").as_deref(), Ok("PONG")) {
                        saved_networks = has_saved_networks(&sock)?;
                        status_misses = 0;
                        next_reconnect = Instant::now();
                        next_status = Instant::now();
                        joining = false;
                        socket = Some((sock, Scanner::attach()?));
                        return Ok(());
                    }
                    thread::sleep(Duration::from_millis(100));
                }
                Err(io::Error::other("Supplicant not ready"))
            })();
            if let Err(error)=result {
                eprintln!("Diamond: starting Wi-Fi: {error}");
                stop_child(&mut supplicant);
                state.message = "WI-FI RECONNECTING".into();
            }
            else { state.message = "DISCONNECTED".into(); }
            let _ = tx.try_send(state.clone());
        }
        if let Some((sock, _)) = &mut socket {
            if Instant::now() >= next_status {
                match link_status(sock) {
                    Ok(reply) => {
                        status_misses = 0;
                        let phase = reply.lines().find_map(|line| line.strip_prefix("wpa_state=")).unwrap_or("");
                        let connected = phase == "COMPLETED";
                        joining = matches!(phase, "SCANNING" | "AUTHENTICATING" | "ASSOCIATING" |
                            "ASSOCIATED" | "4WAY_HANDSHAKE" | "GROUP_HANDSHAKE");
                        if ready && saved_networks && pending.is_none() && matches!(phase, "DISCONNECTED" | "INACTIVE")
                            && Instant::now() >= next_reconnect {
                            // Let the supplicant select by the saved priorities, including after AP loss.
                            let _ = ok(sock, "REASSOCIATE");
                            next_reconnect = Instant::now() + Duration::from_secs(20);
                        }
                        let network = reply.lines().find_map(|line| line.strip_prefix("id=")).filter(|_| connected).map(str::to_owned);
                        if network != associated_network {
                            stop_dhcp(&mut dhcp, "wlan0");
                            associated_network = network;
                            next_dhcp = Instant::now();
                        }
                        if connected {
                            if dhcp.as_mut().is_some_and(|c| !matches!(c.try_wait(), Ok(None))) {
                                dhcp = None;
                                clear_lease("wlan0");
                            }
                            if dhcp.is_none() && Instant::now() >= next_dhcp {
                                next_dhcp = Instant::now() + Duration::from_secs(5);
                                dhcp = start_dhcp("wlan0").map_err(|e| eprintln!("Diamond: Wi-Fi DHCP: {e}")).ok();
                            }
                        } else if dhcp.is_some() { stop_dhcp(&mut dhcp, "wlan0"); }
                        let ip = dhcp.is_some() && fs::read_to_string(LEASE).ok().is_some_and(|lease| {
                            let ip = lease.trim();
                            ip.parse::<std::net::Ipv4Addr>().is_ok() && reply.lines().any(|line| line.strip_prefix("ip_address=") == Some(ip))
                        });
                        state.connected = connected && ip;
                        // Start DHCP before asking the radio for signal statistics.
                        let signal = if state.connected { control(sock, "SIGNAL_POLL").ok() } else { None };
                        state.signal = signal.as_ref().and_then(|s| s.lines().find_map(|l| l.strip_prefix("RSSI=")?.parse().ok()));
                        // Reuse STATUS and SIGNAL_POLL. Consumers expire this
                        // tmpfs record if the worker stops responding.
                        let _ = super::publish_android_state(Path::new(RADIO), radio_snapshot(&reply, signal.as_deref().unwrap_or("")).as_bytes());
                        let acquiring = (connected && !ip) || joining || pending.is_some();
                        next_status = Instant::now() + Duration::from_millis(if acquiring { 250 } else { 2000 });
                        state.bssid = reply.lines().find_map(|line| line.strip_prefix("bssid=")).filter(|_| connected).map(str::to_owned);
                        if let Some((id, since)) = &pending {
                            if connected && reply.lines().any(|line| line == format!("id={id}")) {
                                if let Ok(networks) = control(sock, "LIST_NETWORKS") {
                                    for row in networks.lines().skip(1) {
                                        if let Some(n) = row.split_whitespace().next().and_then(|n| n.parse::<u32>().ok()) {
                                            let priority = u8::from(n.to_string() == *id);
                                            let _ = ok(sock, &format!("SET_NETWORK {n} priority {priority}"));
                                        }
                                    }
                                }
                                let _ = ok(sock, "ENABLE_NETWORK all");
                                if ok(sock, "SAVE_CONFIG").is_ok() {
                                    if let Err(error) = fs::read(format!("{RUN}/wpa.conf")).and_then(|bytes| save_config(&bytes)) {
                                        eprintln!("Diamond: saving Wi-Fi configuration: {error}");
                                    }
                                }
                                saved_networks = true;
                                pending = None;
                            } else if since.elapsed() > Duration::from_secs(35) {
                                let _ = ok(sock, &format!("REMOVE_NETWORK {id}"));
                                let _ = ok(sock, "ENABLE_NETWORK all");
                                pending = None;
                                state.message = "AUTHENTICATION FAILED".into();
                            }
                        }
                        if connected { state.message = if ip { "CONNECTED" } else { "GETTING IP" }.into(); }
                        else if pending.is_none() && matches!(state.message.as_str(), "CONNECTED" | "GETTING IP") { state.message = "DISCONNECTED".into(); }
                    }
                    Err(error) => {
                        // A slow control reply during app startup must not drop a
                        // working DHCP lease. A fresh endpoint fences late replies.
                        if retry_status(&error, status_misses) && ready {
                            status_misses += 1;
                            generation += 1;
                            let path = format!("{CLIENT}-{generation}");
                            if let Ok(replacement) = client_socket(&path).and_then(|s| { s.connect(SERVER)?; Ok(s) }) {
                                let _ = fs::remove_file(&endpoint);
                                endpoint = path;
                                *sock = replacement;
                                next_status = Instant::now() + Duration::from_millis(100);
                                continue;
                            }
                            let _ = fs::remove_file(path);
                        }
                        let _ = fs::remove_file(RADIO);
                        socket = None; stop_dhcp(&mut dhcp, "wlan0"); stop_child(&mut supplicant); associated_network = None;
                        pending = None; state.networks.clear();
                        state.connected = false; state.signal = None; state.bssid = None; state.message = "WI-FI RECONNECTING".into();
                    }
                }
                let _ = tx.try_send(state.clone());
            }
        }
        if let Some((sock, scanner)) = &mut socket {
            let open = panel_open.load(Ordering::Acquire);
            let can_scan = ready && pending.is_none() && !joining && (open || !saved_networks);
            if scanner.poll(sock, &mut state, can_scan, open) { let _ = tx.try_send(state.clone()); }
            if std::mem::take(&mut scanner.link_changed) {
                next_status = Instant::now();
                delay = Duration::ZERO;
            }
        }
    }
    let _ = fs::remove_file(RADIO);
    stop_dhcp(&mut dhcp, "wlan0");
    if let Some((sock, _)) = &socket { let _ = control(sock, "TERMINATE"); }
    stop_child(&mut supplicant);
    let _ = fs::remove_file(endpoint);
    let _ = fs::remove_file(EVENTS);
}

pub struct Wifi {
    wired: Option<thread::JoinHandle<()>>, wired_online: Arc<AtomicBool>,
    active: bool, selection: usize, keyboard: Option<(Network, super::keyboard::Keyboard)>,
    tx: SyncSender<Request>, rx: Receiver<Snapshot>, state: Snapshot, worker: Option<thread::JoinHandle<()>>, stopping: Arc<AtomicBool>, panel_open: Arc<AtomicBool>,
}
impl Wifi {
    pub fn new() -> Self {
        let (tx, requests) = mpsc::sync_channel(4);
        let (updates, rx) = mpsc::sync_channel(4);
        let stopping = Arc::new(AtomicBool::new(false));
        let stop = Arc::clone(&stopping);
        let panel_open = Arc::new(AtomicBool::new(false));
        let scan = Arc::clone(&panel_open);
        let enabled = std::env::var("DIAMOND_WIFI_ENABLED").as_deref() != Ok("0");
        let worker = enabled.then(|| thread::spawn(move || worker(requests, updates, stop, scan)));
        let state = Snapshot { message: if enabled { "WAITING FOR WI-FI" } else { "WI-FI DISABLED FOR THIS BOOT" }.into(), ..Default::default() };
        let wired_online = Arc::new(AtomicBool::new(false));
        let wired = Path::new("/usb/system/ethernet-modules/load.order").is_file().then(|| {
            let stop = Arc::clone(&stopping);
            let online = Arc::clone(&wired_online);
            thread::spawn(move || ethernet(stop, online))
        });
        Self { active: false, selection: 0, keyboard: None, tx, rx, state, worker, stopping, panel_open,
            wired, wired_online }
    }
    pub fn active(&self) -> bool { self.active }
    pub fn editing_password(&self) -> bool { self.keyboard.is_some() }
    pub fn poll(&mut self) {
        let selected = self.state.networks.get(self.selection).map(|net| net.bssid.clone());
        while let Ok(state) = self.rx.try_recv() { self.state = state; }
        self.selection = selected.and_then(|id| self.state.networks.iter().position(|net| net.bssid == id))
            .unwrap_or_else(|| self.selection.min(self.state.networks.len().saturating_sub(1)));
    }
    pub fn open(&mut self) {
        self.active = true;
        self.selection = 0;
        self.panel_open.store(true, Ordering::Release);
    }
    pub fn network_online(&self) -> bool { self.state.connected || self.wired_online.load(Ordering::Acquire) }
    pub fn label(&self) -> String { if self.state.connected { "CONNECTED" } else { "CONFIGURE" }.into() }
    pub fn stop(&mut self) {
        self.stopping.store(true, Ordering::Release);
        if let Some(wired) = &self.wired { wired.thread().unpark(); }
    }
    pub fn stopped(&mut self) -> bool {
        if self.worker.as_ref().is_some_and(|w| w.is_finished()) {
            let _ = self.worker.take().unwrap().join();
        }
        if self.wired.as_ref().is_some_and(|w| w.is_finished()) {
            let _ = self.wired.take().unwrap().join();
        }
        self.worker.is_none() && self.wired.is_none()
    }
    pub fn key(&mut self, key: u16) {
        if let Some((network, keyboard)) = &mut self.keyboard {
            use super::keyboard::Outcome;
            match keyboard.key(key) {
                Outcome::Cancel => self.keyboard = None,
                Outcome::Done if keyboard.text.len() >= 8 => {
                    match self.tx.try_send(Request::Connect(network.clone(), keyboard.text.clone())) {
                        Ok(()) => self.keyboard = None,
                        Err(_) => self.state.message = "WI-FI BUSY / RETRY".into(),
                    }
                }
                _ => {}
            }
            return;
        }
        match key {
            103 => self.selection = self.selection.saturating_sub(1),
            108 => self.selection = (self.selection+1).min(self.state.networks.len().saturating_sub(1)),
            1|0x131 => { self.active = false; self.panel_open.store(false, Ordering::Release); },
            28|0x130 => {
                if let Some(net) = self.state.networks.get(self.selection).cloned() {
                    if !net.supported { self.state.message = "UNSUPPORTED SECURITY".into(); }
                    else if net.secure { self.keyboard = Some((net, super::keyboard::Keyboard::new(63, true))); }
                    else { let _ = self.tx.try_send(Request::Connect(net, String::new())); }
                }
            }
            _ => {}
        }
    }
    pub fn draw(&self, s: &mut super::Screen) {
        let h = s.height as i32;
        if let Some((net, keyboard)) = &self.keyboard {
            keyboard.draw(s, &net.ssid, 8);
            if self.state.message == "WI-FI BUSY / RETRY" { s.text(24,170,&self.state.message,1,0xffad99); }
        } else {
            let networks:Vec<_>=self.state.networks.iter().map(|net|super::shared_dashboard::WifiNetwork{
                ssid:&net.ssid,secure:net.secure,supported:net.supported,signal:net.signal,
                connected:self.state.bssid.as_deref()==Some(net.bssid.as_str()),
            }).collect();
            super::shared_dashboard::wifi_panel(s,&self.state.message,&networks,self.selection);
            s.text(24,h-35,"A SELECT  B BACK",2,0xa3a4c8);
        }
    }
}
#[derive(Default)]
pub struct Status { signal: Option<i32>, connected: bool, battery: String, charging: bool, pub capacity: Option<u8>, pub reduced_background: bool, clock: String }
impl Status {
    pub fn read(meter: &mut diamond_j36::battery_gauge::Meter,
                budget: &mut diamond_j36::battery_gauge::BackgroundBudget) -> Self {
        let read = |path: &str| fs::read_to_string(path).unwrap_or_default().trim().to_owned();
        let capacity = diamond_j36::battery_gauge::reported_capacity(std::path::Path::new("/sys/class/power_supply/battery"));
        let charging = read("/sys/class/power_supply/battery/status") == "Charging";
        let online = diamond_j36::battery_gauge::external_power(std::path::Path::new("/sys/class/power_supply"));
        let voltage = read("/sys/class/power_supply/battery/voltage_now").parse().ok();
        let reduced_background = budget.observe(std::time::Instant::now(), online, capacity.map(u32::from));
        let capacity = meter.capacity(capacity.map(u32::from),voltage,online && charging).map(|n| n as u8);
        let battery = meter.charging_summary()
            .or_else(|| capacity.map(|v| v.to_string()))
            .unwrap_or_else(|| "BAT ?".into());
        Self { battery, charging, capacity, reduced_background, ..Self::default() }
    }
    pub fn update_clock(&mut self) { self.clock = super::clock::label(); }
    pub fn update_wifi(&mut self, wifi: &Wifi) {
        self.signal = wifi.state.signal; self.connected = wifi.state.connected;
    }
    pub fn draw(&self,s:&mut super::Screen) {
        super::shared_dashboard::status_bar(s,super::shared_dashboard::StatusBar{
            clock:&self.clock,battery:&self.battery,charging:self.charging,connected:self.connected,signal:self.signal,cellular:None,
        });
    }
}
