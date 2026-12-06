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
const RUN: &str = "/run/mixos-wifi";
const SERVER: &str = "/run/mixos-wifi/wlan0";
const CLIENT: &str = "/run/mixos-wifi/client";
const EVENTS: &str = "/run/mixos-wifi/events";
const LEASE: &str = "/run/mixos-wifi/lease";
const DHCP_CONFIG: &str = "/run/mixos-wifi/dhcpcd.conf";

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
        Ok(Self { events, last_scan: None, deadline: None, retry_at: Instant::now() })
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
        // Continue after the panel closes, with longer gaps between off-channel sweeps.
        let interval = Duration::from_secs(if panel_open { 8 } else { 24 });
        if !can_scan || self.deadline.is_some() || now < self.retry_at ||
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
fn scan_results_refresh_in_place_and_continue_in_background() {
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
    let mut scanner = Scanner { events, last_scan: None, deadline: None, retry_at: Instant::now() };
    let mut state = Snapshot::default();
    for panel_open in [true, false] {
        state.bssid = (!panel_open).then(|| "00:11:22:33:44:55".into());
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
        assert_eq!(state.networks.first().map(|n| n.ssid.as_str()), panel_open.then_some("Nearby"));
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
    let mut child = command("mixos-psk").stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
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
fn clear_lease() {
    let _ = fs::remove_file(LEASE);
    let _ = fs::remove_file("/etc/resolv.conf");
}
fn stop_dhcp(child: &mut Option<Child>) {
    if let Some(mut process) = child.take() {
        if matches!(process.try_wait(), Ok(Some(_))) { clear_lease(); return; }
        // SIGTERM gives dhcpcd time to remove its addresses and routes.
        unsafe { super::kill(process.id() as i32, 15); }
        for _ in 0..20 {
            if matches!(process.try_wait(), Ok(Some(_))) { clear_lease(); return; }
            thread::sleep(Duration::from_millis(50));
        }
        let _ = process.kill();
        let _ = process.wait();
    }
    clear_lease();
}
fn prepare_runtime() -> io::Result<()> {
    for path in [RUN, "/etc", "/run/dhcpcd", "/var/lib/dhcpcd"] {
        fs::create_dir_all(path)?;
    }
    fs::write("/etc/nsswitch.conf", "hosts: files dns\n")?;
    fs::write("/etc/hosts", "127.0.0.1 localhost\n")?;
    // No distribution configuration or shell is present in the initramfs.
    fs::write(DHCP_CONFIG, "clientid\nnoipv6\nnoipv4ll\noption routers\noption domain_name_servers\noption classless_static_routes\nrequire dhcp_server_identifier\n")?;
    clear_lease();
    Ok(())
}
fn worker(rx: Receiver<Request>, tx: SyncSender<Snapshot>, stopping: Arc<AtomicBool>, panel_open: Arc<AtomicBool>) {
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
    while !stopping.load(Ordering::Acquire) {
        match rx.recv_timeout(Duration::from_millis(150)) {
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Ok(Request::Connect(net, pass)) => requested_network = Some((net, pass)),
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
        let preferences_ready = super::layout::preferences_ready();
        if awaiting_preferences && preferences_ready {
            awaiting_preferences = false;
            if Path::new(conf_path()).is_file() {
                // Reload the saved networks before processing a new selection.
                socket = None;
                stop_child(&mut supplicant);
                next_start = Instant::now();
            }
        }
        if preferences_ready || Path::new(super::layout::PREFS_ERROR).exists() {
            if let Some((sock, scanner)) = &mut socket {
                if let Some((net, pass)) = requested_network.take() {
                    stop_dhcp(&mut dhcp);
                    associated_network = None;
                    scanner.deadline = None;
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
            next_start = Instant::now() + Duration::from_secs(5);
            let result = (|| -> io::Result<()> {
                prepare_runtime()?;
                let _ = fs::remove_file(CLIENT);
                let _ = fs::remove_file(EVENTS);
                let _ = fs::remove_file(SERVER);
                awaiting_preferences = !preferences_ready;
                let cfg = preferences_ready.then(|| fs::read(conf_path()).ok()).flatten()
                    .or_else(|| fs::read("/opt/mixos/etc/wifi.conf").ok())
                    .unwrap_or_else(|| b"ctrl_interface=/run/mixos-wifi\nupdate_config=1\n".to_vec());
                let mut f = OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(format!("{RUN}/wpa.conf"))?;
                f.write_all(&cfg)?;
                supplicant = Some(command("wpa_supplicant").args(["-i", "wlan0", "-D", "nl80211", "-c", &format!("{RUN}/wpa.conf")]).stderr(Stdio::inherit()).spawn()?);
                let sock = UnixDatagram::bind(CLIENT)?;
                sock.set_read_timeout(Some(Duration::from_secs(2)))?;
                sock.set_write_timeout(Some(Duration::from_millis(600)))?;
                let deadline = Instant::now()+Duration::from_secs(20);
                while Instant::now()<deadline {
                    if let Some(status) = supplicant.as_mut().unwrap().try_wait()? {
                        return Err(io::Error::other(format!("wpa_supplicant exited {status}")));
                    }
                    if stopping.load(Ordering::Acquire) { return Err(io::Error::other("Wi-Fi stopping")); }
                    if sock.connect(SERVER).is_ok() && matches!(control(&sock, "PING").as_deref(), Ok("PONG")) {
                        let profiles = control(&sock, "LIST_NETWORKS")?;
                        saved_networks = profiles.lines().skip(1).any(|row|
                            row.split('\t').next().is_some_and(|id| id.parse::<u32>().is_ok()) && !row.ends_with("[DISABLED]"));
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
                eprintln!("MixOS: starting Wi-Fi: {error}");
                stop_child(&mut supplicant);
                state.message = "WI-FI RECONNECTING".into();
            }
            else { state.message = "DISCONNECTED".into(); }
            let _ = tx.try_send(state.clone());
        }
        if let Some((sock, _)) = &mut socket {
            if Instant::now() >= next_status {
                next_status = Instant::now() + Duration::from_secs(2);
                match control(sock, "STATUS") {
                    Ok(reply) => {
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
                            stop_dhcp(&mut dhcp);
                            associated_network = network;
                            next_dhcp = Instant::now();
                        }
                        state.signal = if connected { control(sock, "SIGNAL_POLL").ok().and_then(|s| s.lines().find_map(|l| l.strip_prefix("RSSI=")?.parse().ok())) } else { None };
                        if connected {
                            if dhcp.as_mut().is_some_and(|c| !matches!(c.try_wait(), Ok(None))) {
                                dhcp = None;
                                clear_lease();
                            }
                            if dhcp.is_none() && Instant::now() >= next_dhcp {
                                next_dhcp = Instant::now() + Duration::from_secs(5);
                                clear_lease();
                                dhcp = command("dhcpcd").args(["-B", "-4", "-t", "0", "-f", DHCP_CONFIG, "-c", "/usb/system/network/dhcp-hook", "wlan0"])
                                    .stderr(Stdio::inherit()).spawn().map_err(|e| eprintln!("MixOS: DHCP: {e}")).ok();
                            }
                        } else if dhcp.is_some() { stop_dhcp(&mut dhcp); }
                        let ip = dhcp.is_some() && fs::read_to_string(LEASE).ok().is_some_and(|lease| {
                            let ip = lease.trim();
                            ip.parse::<std::net::Ipv4Addr>().is_ok() && reply.lines().any(|line| line.strip_prefix("ip_address=") == Some(ip))
                        });
                        state.connected = connected && ip;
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
                                        eprintln!("MixOS: saving Wi-Fi configuration: {error}");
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
                    Err(_) => {
                        socket = None; stop_dhcp(&mut dhcp); stop_child(&mut supplicant); associated_network = None;
                        pending = None; state.networks.clear();
                        state.connected = false; state.signal = None; state.bssid = None; state.message = "WI-FI RECONNECTING".into();
                    }
                }
                let _ = tx.try_send(state.clone());
            }
        }
        if let Some((sock, scanner)) = &mut socket {
            let open = panel_open.load(Ordering::Acquire);
            let can_scan = ready && pending.is_none() && !joining && (open || !saved_networks || state.connected);
            if scanner.poll(sock, &mut state, can_scan, open) { let _ = tx.try_send(state.clone()); }
        }
    }
    stop_dhcp(&mut dhcp);
    if let Some((sock, _)) = &socket { let _ = control(sock, "TERMINATE"); }
    stop_child(&mut supplicant);
    let _ = fs::remove_file(CLIENT);
    let _ = fs::remove_file(EVENTS);
}

pub struct Wifi {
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
        let enabled = std::env::var("MIXOS_WIFI_ENABLED").as_deref() != Ok("0");
        let worker = enabled.then(|| thread::spawn(move || worker(requests, updates, stop, scan)));
        let state = Snapshot { message: if enabled { "WAITING FOR WI-FI" } else { "WI-FI DISABLED FOR THIS BOOT" }.into(), ..Default::default() };
        Self { active: false, selection: 0, keyboard: None, tx, rx, state, worker, stopping, panel_open }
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
    pub fn label(&self) -> String { if self.state.connected { "CONNECTED" } else { "CONFIGURE" }.into() }
    pub fn stop(&mut self) { self.stopping.store(true, Ordering::Release); }
    pub fn stopped(&mut self) -> bool {
        if self.worker.as_ref().is_some_and(|w| w.is_finished()) {
            let _ = self.worker.take().unwrap().join();
        }
        self.worker.is_none()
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
        let w = s.width as i32; let h = s.height as i32;
        if let Some((net, keyboard)) = &self.keyboard {
            keyboard.draw(s, &net.ssid, 8);
            if self.state.message == "WI-FI BUSY / RETRY" { s.text(24,170,&self.state.message,1,0xffad99); }
        } else {
            s.rounded(12,86,w-24,h-100,16,0x101e34);
            s.text(24,98,"WI-FI",3,0xf0efff);
            s.text_case(24,128,super::fit_text(super::localization::translate(&self.state.message),1,w-48),1,0x71e6ba);
            let row = 42;
            let visible = ((h-196)/row).max(1) as usize;
            let start = self.selection.saturating_sub(visible.saturating_sub(1));
            for (i, net) in self.state.networks.iter().enumerate().skip(start).take(visible) {
                let y = 150+(i-start) as i32*row;
                let selected = self.selection == i;
                let connected = self.state.bssid.as_deref() == Some(net.bssid.as_str());
                s.rounded_gradient(24,y,w-48,row-5,10,if selected {0x287cba} else {0x304867},if selected {0x174f91} else {0x1d2d49});
                let level = if net.signal >= -55 {4} else if net.signal >= -67 {3} else if net.signal >= -78 {2} else {1};
                for bar in 0..4 { s.rounded(36+bar*5,y+26-bar*4,3,4+bar*4,1,if bar<level {0x71e6ba} else {0x596780}); }
                let right = if net.secure {w-65} else {w-35};
                s.text_case(66,y+7,super::fit_text(&net.ssid,2,(right-66).max(6)),2,0xffffff);
                if connected { s.text(66,y+24,"CONNECTED",1,0x71e6ba); }
                if net.secure {
                    s.rounded(w-52,y+9,12,12,5,0xdbe8ff);
                    s.rounded(w-49,y+12,6,9,2,0x243955);
                    s.rounded(w-55,y+16,18,14,3,0xdbe8ff);
                    s.rounded(w-48,y+20,4,6,2,0x243955);
                }
            }
            s.text(24,h-35,"A SELECT  B BACK",2,0xa3a4c8);
        }
    }
}
#[derive(Default)]
pub struct Status { signal: Option<i32>, connected: bool, battery: String, pub capacity: Option<u8>, clock: String }
impl Status {
    pub fn read() -> Self {
        let read = |path: &str| fs::read_to_string(path).unwrap_or_default().trim().to_owned();
        let capacity = read("/sys/class/power_supply/battery/capacity");
        let charging = read("/sys/class/power_supply/battery/status") == "Charging";
        let capacity = capacity.parse::<u8>().ok().filter(|v| *v <= 100);
        let battery = capacity.map(|v| format!("{}{}%",if charging {"+"} else {""},v)).unwrap_or_else(|| "BAT ?".into());
        Self { battery, capacity, ..Self::default() }
    }
    pub fn update_clock(&mut self) { self.clock = super::clock::label(); }
    pub fn update_wifi(&mut self, wifi: &Wifi) {
        self.signal = wifi.state.signal; self.connected = wifi.state.connected;
    }
    pub fn draw(&self, s: &mut super::Screen) {
        let w = s.width as i32;
        let level = self.signal.map(|r| if r >= -55 {4} else if r >= -67 {3} else if r >= -78 {2} else {1}).unwrap_or(0);
        for i in 0..4 { s.rect(24+i*5,20-i*3,3,3+i*3,if i<level {0x71e6ba} else {0x55566f}); }
        let clock = super::localization::translate(&self.clock);
        let battery = super::localization::translate(&self.battery);
        let connection = super::localization::translate(if self.connected {"WI-FI"} else {"OFFLINE"});
        let scale = if super::text_width(clock, 2) + super::text_width(connection, 2) + super::text_width(battery, 2) + 96 <= w { 2 } else { 1 };
        let battery_x = w - 24 - super::text_width(battery, scale);
        let center = (w / 2 - super::text_width(clock, scale) / 2).max(56);
        let y = 16 - 7 * scale / 2;
        s.text_case(48,y,super::fit_text(connection,scale,center-56),scale,0xa3a4c8);
        s.text_case(center,y,super::fit_text(clock,scale,battery_x-center-8),scale,0xf0efff);
        s.text_case(battery_x,y,battery,scale,0x71e6ba);
    }
}
