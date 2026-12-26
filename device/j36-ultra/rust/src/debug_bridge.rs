// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use std::{
    collections::VecDeque,
    fs::File,
    io::{self, Read},
    process::Child,
    sync::{Arc, Mutex},
    thread,
};

const STREAM_LIMIT: usize = 64 * 1024;
const PACKET: usize = 4096;

#[derive(Default)]
struct Stream {
    bytes: VecDeque<u8>,
    total: u64,
    closed: bool,
}
impl Stream {
    fn append(&mut self, data: &[u8]) {
        self.total += data.len() as u64;
        self.bytes.extend(data);
        self.bytes
            .drain(..self.bytes.len().saturating_sub(STREAM_LIMIT));
    }
}

#[derive(Clone, Default)]
pub struct Output {
    streams: [Arc<Mutex<Stream>>; 2],
    exit_code: Arc<Mutex<Option<i32>>>,
}
impl Output {
    fn capture(&self, index: usize, reader: impl Read + Send + 'static) {
        let stream = self.streams[index].clone();
        let writer = stream.clone();
        if thread::Builder::new()
            .name("app-log".into())
            .spawn(move || {
                let mut reader = reader;
                let mut buffer = [0; PACKET];
                loop {
                    match reader.read(&mut buffer) {
                        Ok(0) => break,
                        Ok(n) => writer.lock().unwrap().append(&buffer[..n]),
                        Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                        Err(_) => break,
                    }
                }
                writer.lock().unwrap().closed = true;
            })
            .is_err()
        {
            stream.lock().unwrap().closed = true;
        }
    }
    pub fn attach(&self, child: &mut Child) {
        if let Some(stdout) = child.stdout.take() {
            self.capture(0, stdout);
        }
        if let Some(stderr) = child.stderr.take() {
            self.capture(1, stderr);
        }
    }
    pub fn exited(&self, code: i32) {
        *self.exit_code.lock().unwrap() = Some(code);
    }
    pub fn exit_code(&self) -> Option<i32> {
        *self.exit_code.lock().unwrap()
    }
    pub fn failed(&self, error: &io::Error) {
        self.exited(127);
        self.streams[1]
            .lock()
            .unwrap()
            .append(format!("Launch failed: {error}\n").as_bytes());
        for stream in &self.streams {
            stream.lock().unwrap().closed = true;
        }
    }
    fn finished(&self) -> bool {
        self.streams.iter().all(|s| s.lock().unwrap().closed)
    }
}

#[derive(Default)]
pub struct Launches {
    runs: VecDeque<(String, String, Output)>,
}
impl Launches {
    pub fn begin(&mut self, app: &str) -> io::Result<(String, Output)> {
        if self.runs.len() == 8 {
            let index = self
                .runs
                .iter()
                .position(|(_, _, out)| out.finished())
                .ok_or_else(|| io::Error::other("Launch log capacity reached"))?;
            self.runs.remove(index);
        }
        let mut nonce = [0; 8];
        File::open("/dev/urandom")?.read_exact(&mut nonce)?;
        let token = format!("{:016x}", u64::from_le_bytes(nonce));
        let output = Output::default();
        self.runs.push_back((app.to_owned(), token.clone(), output.clone()));
        Ok((token, output))
    }
    pub fn latest(&self, id: &str) -> Option<Output> {
        self.runs
            .iter()
            .rev()
            .find(|(app, _, _)| app == id)
            .map(|(_, _, out)| out.clone())
    }
    pub fn status(&self, id: &str, token: &str) -> Vec<u8> {
        let Some((_, _, output)) = self.runs.iter().find(|(app, run, _)| app==id && run==token)
            else {return b"Launch status expired or unknown".to_vec();};
        let code=output.exit_code().map_or_else(|| "null".into(),|code|code.to_string());
        format!("OK {{\"exit_code\":{code}}}").into_bytes()
    }
    pub fn reply(&self, request: &str) -> Vec<u8> {
        let mut parts = request.split(' ');
        let (Some(app), Some(want), Some(stream), Some(offset), None) = (
            parts.next(),
            parts.next(),
            parts.next(),
            parts.next(),
            parts.next(),
        ) else {
            return b"Invalid log request".to_vec();
        };
        let Some((_, token, out)) = self
            .runs
            .iter()
            .rev()
            .find(|(id, token, _)| id == app && (want == "latest" || want == token))
        else {
            return b"Launch log expired or unknown".to_vec();
        };
        let index = match stream {
            "stdout" => 0,
            "stderr" => 1,
            _ => return b"Unknown stream".to_vec(),
        };
        let data = out.streams[index].lock().unwrap();
        let Ok(offset) = offset.parse::<u64>() else {
            return b"Invalid log offset".to_vec();
        };
        if offset > data.total {
            return b"Offset outside this launch".to_vec();
        }
        let first = data.total - data.bytes.len() as u64;
        let start = offset.max(first);
        let count = (data.total - start).min(PACKET as u64) as usize;
        let closed = data.closed && start + count as u64 == data.total;
        let mut reply = format!(
            "OK {token} {start} {}\n",
            if closed { "closed" } else { "open" }
        )
        .into_bytes();
        reply.extend(data.bytes.iter().skip((start - first) as usize).take(count));
        reply
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::{Command, Stdio};
    #[test]
    fn local_run_gets_its_own_status_and_streams_after_usb_run() {
        let mut runs = Launches::default();
        let (token, usb) = runs.begin("game").unwrap();
        usb.streams[1].lock().unwrap().append(b"USB");
        usb.exited(0);
        let (local, menu) = runs.begin("game").unwrap();
        assert_eq!(runs.latest("game").unwrap().exit_code(), None);
        menu.streams[1].lock().unwrap().append(b"renderer");
        menu.exited(1);
        assert_eq!(runs.status("game", &token), br#"OK {"exit_code":0}"#);
        assert_eq!(runs.status("game", &local), br#"OK {"exit_code":1}"#);
        assert_eq!(runs.reply("game latest stderr 0"), format!("OK {local} 0 open\nrenderer").as_bytes());
        assert_eq!(runs.reply(&format!("game {token} stderr 0")), format!("OK {token} 0 open\nUSB").as_bytes());
    }
    #[test]
    fn install_status_identifies_the_exact_superseded_run() {
        let mut runs=Launches::default();
        let (first, _)=runs.begin("apk").unwrap();
        let output=runs.latest("apk").unwrap();
        assert_eq!(runs.status("apk",&first),b"OK {\"exit_code\":null}");
        output.exited(38);
        let (next, _)=runs.begin("apk").unwrap();
        assert_eq!(runs.status("apk",&first),b"OK {\"exit_code\":38}");
        assert_eq!(runs.status("apk",&next),b"OK {\"exit_code\":null}");
        assert_eq!(runs.status("another",&first),b"Launch status expired or unknown");
    }

    #[test]
    fn capture_separate_streams_and_preserve_generation_cursors() {
        let mut runs = Launches::default();
        let (token, _) = runs.begin("app").unwrap();
        let out = runs.latest("app").unwrap();
        let mut proc = Command::new("sh")
            .args(["-c", "printf music; printf video >&2"])
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        out.attach(&mut proc);
        assert!(proc.wait().unwrap().success());
        for _ in 0..100 {
            if out.finished() {
                break;
            }
            thread::sleep(std::time::Duration::from_millis(5));
        }
        assert!(out.finished());
        assert_eq!(
            runs.reply("app latest stdout 1"),
            format!("OK {token} 1 closed\nusic").as_bytes()
        );
        assert!(runs
            .reply(&format!("app {token} stderr 0"))
            .ends_with(b"closed\nvideo"));
        let (new, _) = runs.begin("app").unwrap();
        assert_ne!(token, new);
        let bytes = vec![b'x'; STREAM_LIMIT + 9];
        runs.latest("app").unwrap().streams[0]
            .lock()
            .unwrap()
            .append(&bytes);
        assert!(runs
            .reply("app latest stdout 0")
            .starts_with(format!("OK {new} 9 open\n").as_bytes()));
        assert!(runs
            .reply(&format!("app {token} stdout 0"))
            .ends_with(b"music"));
    }
}
