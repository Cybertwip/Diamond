// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Read-only, on-demand equipment identity via the existing UID-checked broker.
// Never place identifiers in public radio status, logs or preferences.
use std::{io::{BufRead, BufReader, Read, Write}, os::unix::net::UnixStream,
    sync::mpsc, thread, time::{Duration, Instant}};

const SOCKET: &str = "/run/diamond-services/notifications.sock";
const TIMEOUT: Duration = Duration::from_secs(2);
const REFRESH: Duration = Duration::from_secs(5);
const MAX_REPLY: u64 = 1024;

fn parse(reply: &[u8]) -> Option<String> {
    if reply.len() as u64 > MAX_REPLY || !reply.ends_with(b"\n") { return None; }
    let value: serde_json::Value = serde_json::from_slice(reply).ok()?;
    if value.get("ok")?.as_bool()? != true { return None; }
    let imei = value.get("result")?.get("imei")?.as_str()?;
    if imei.len() != 15 || !imei.bytes().all(|b| b.is_ascii_digit()) || imei == "000000000000000" {
        return None;
    }
    Some(imei.to_owned())
}

fn read_identity() -> Option<String> {
    let mut socket = UnixStream::connect(SOCKET).ok()?;
    socket.set_read_timeout(Some(TIMEOUT)).ok()?;
    socket.set_write_timeout(Some(TIMEOUT)).ok()?;
    socket.write_all(b"{\"method\":\"device.identity\",\"args\":{}}\n").ok()?;
    let mut reply = Vec::new();
    BufReader::new(socket.take(MAX_REPLY + 1)).read_until(b'\n', &mut reply).ok()?;
    parse(&reply)
}

#[derive(Default)]
pub struct Client {
    visible: bool,
    imei: Option<String>,
    last_request: Option<Instant>,
    // The boolean is false if the page was left while the request was running.
    pending: Option<(mpsc::Receiver<Option<String>>, bool)>,
}

impl Client {
    pub fn label(&self) -> &str { self.imei.as_deref().unwrap_or("UNAVAILABLE") }

    pub fn poll(&mut self, visible: bool, now: Instant) -> bool {
        let mut changed = false;
        if visible != self.visible {
            self.visible = visible;
            changed = self.imei.take().is_some();
            self.last_request = None;
            if let Some((_, valid)) = &mut self.pending { *valid = false; }
        }
        if let Some((rx, valid)) = &self.pending {
            let result = match rx.try_recv() {
                Ok(value) => Some(value),
                Err(mpsc::TryRecvError::Disconnected) => Some(None),
                Err(mpsc::TryRecvError::Empty) => None,
            };
            if let Some(value) = result {
                if visible && *valid {
                    changed |= self.imei != value;
                    self.imei = value;
                }
                self.pending = None;
            }
        }
        // At most one bounded worker. No socket or modem I/O on the render thread.
        if visible && self.pending.is_none() && self.last_request.map_or(true, |at| now.saturating_duration_since(at) >= REFRESH) {
            self.last_request = Some(now);
            let (tx, rx) = mpsc::sync_channel(1);
            if thread::Builder::new().name("diamond-device-identity".into()).spawn(move || {
                let _ = tx.send(read_identity());
            }).is_ok() {
                self.pending = Some((rx, true));
            }
        }
        changed
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_well_formed_reported_imei_is_displayed() {
        assert_eq!(parse(b"{\"ok\":true,\"result\":{\"imei\":\"123456789012345\"}}\n").as_deref(), Some("123456789012345"));
        for reply in [
            &b"{\"ok\":true,\"result\":{\"imei\":null}}\n"[..],
            b"{\"ok\":true,\"result\":{\"imei\":\"000000000000000\"}}\n",
            b"{\"ok\":true,\"result\":{\"imei\":\"12345678901234X\"}}\n",
            b"{\"ok\":true,\"result\":{\"imei\":123456789012345}}\n",
            b"{\"ok\":true,\"result\":{\"imei\":\"123456789012345\"}}",
            b"{\"ok\":false,\"error\":\"private failure\"}\n",
        ] { assert!(parse(reply).is_none()); }
    }
    #[test]
    fn leaving_device_info_drops_the_displayed_and_pending_identity() {
        let (tx, rx) = mpsc::sync_channel(1);
        let mut client = Client { visible: true, imei: Some("123456789012345".into()),
            last_request: Some(Instant::now()), pending: Some((rx, true)) };
        assert!(client.poll(false, Instant::now()));
        assert_eq!(client.label(), "UNAVAILABLE");
        tx.send(Some("123456789012345".into())).unwrap();
        assert!(!client.poll(false, Instant::now()));
        assert!(client.pending.is_none());
        assert_eq!(client.label(), "UNAVAILABLE");
    }
}
