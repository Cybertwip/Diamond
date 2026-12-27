// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! App alerts have no access to the phone service, files or privileged actions.
//! A response is just an index on the connection that owns the current revision.
use super::{fit_text, inside, text_width, wrap, Mode, Rect, Screen};
use diamond_j36::localization::translate as tr;
use serde_json::Value;
use std::{
    collections::VecDeque,
    fs,
    io::{self, Read, Write},
    os::unix::{
        fs::{FileTypeExt, PermissionsExt},
        net::{UnixListener, UnixStream},
    },
    path::Path,
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

const SOCKET: &str = "/run/diamond-alerts/android";
const LIMIT: usize = 8192;
const MAX_PEERS: usize = 16;
const MAX_CARDS: usize = 16;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind {
    Prompt,
    Notice,
    Error,
    Progress,
    Toast,
    Post,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Key {
    owner: u64,
    id: u64,
}
#[derive(Debug)]
struct Card {
    key: Key,
    seq: u64,
    kind: Kind,
    source: String,
    title: String,
    body: String,
    actions: Vec<String>,
    check: String,
    checked: bool,
    danger: bool,
    private: bool,
    secret: bool,
    progress: Option<i32>,
    priority: u64,
    focus: usize,
    started: Option<Instant>,
    once: bool,
}
impl Card {
    fn captures(&self) -> bool {
        self.kind == Kind::Prompt || !self.actions.is_empty() && self.progress.is_none()
    }
    fn lifetime(&self) -> Option<Duration> {
        match self.kind {
            Kind::Prompt => None,
            Kind::Toast => Some(Duration::from_millis(if self.once { 3500 } else { 2000 })),
            Kind::Error => Some(Duration::from_secs(10)),
            Kind::Post if !self.actions.is_empty() => Some(Duration::from_secs(8)),
            _ => Some(Duration::from_secs(5)),
        }
    }
}
enum Event {
    Post(Card),
    Cancel(Key),
    Closed(u64),
}
#[derive(Debug)]
struct Answer {
    key: Key,
    seq: u64,
    button: i32,
    checked: bool,
}

fn field(v: &Value, k: &str, n: usize) -> Option<String> {
    let text = match v.get(k) {
        Some(value) => value.as_str()?,
        None => "",
    };
    if text.chars().count() > n {
        return None;
    }
    Some(
        text.chars()
            .map(|c| {
                if c.is_control() || matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}') {
                    ' '
                } else {
                    c
                }
            })
            .collect::<String>()
            .trim()
            .to_owned(),
    )
}

fn parse(owner: u64, bytes: &[u8]) -> Option<Event> {
    let v: Value = serde_json::from_slice(bytes).ok()?;
    let key = Key {
        owner,
        id: v.get("id")?.as_u64()?,
    };
    let kind = match v.get("kind")?.as_str()? {
        "cancel" => return Some(Event::Cancel(key)),
        "prompt" => Kind::Prompt,
        "notice" => Kind::Notice,
        "error" => Kind::Error,
        "progress" => Kind::Progress,
        "toast" => Kind::Toast,
        "post" => Kind::Post,
        _ => return None,
    };
    let seq = v.get("seq")?.as_u64()?;
    let flag = |k: &str| v.get(k).and_then(Value::as_bool) == Some(true);
    let starter = matches!(
        kind,
        Kind::Prompt | Kind::Notice | Kind::Error | Kind::Progress
    );
    let label = |s: &str| {
        if starter {
            tr(s).to_string()
        } else {
            s.to_string()
        }
    };
    let mut source = field(&v, "source", 96)?;
    if source.is_empty() {
        source = "Android".into();
    }
    let mut title = label(&field(&v, "title", 256)?);
    let mut body = label(&field(&v, "body", 2048)?);
    if starter {
        if v.get("app").is_some() {
            title = title.replacen("{}", &field(&v, "app", 200)?, 1);
        }
        if v.get("detail").is_some() {
            body = body.replacen("{}", &field(&v, "detail", 256)?, 1);
        }
    }
    if title.is_empty() && body.is_empty() {
        return None;
    }
    let mut actions = Vec::new();
    if let Some(values) = v.get("actions") {
        for val in values.as_array()? {
            let name = val.as_str()?.trim();
            if name.is_empty()
                || name.chars().count() > 64
                || name.chars().any(char::is_control)
                || actions.len() >= 4
            {
                return None;
            }
            let open =
                kind == Kind::Post && actions.is_empty() && flag("content") && name == "Open";
            actions.push(if open {
                tr("Open").to_owned()
            } else {
                label(name)
            });
        }
    }
    if kind == Kind::Prompt {
        if actions.is_empty() || actions.len() > 3 {
            return None;
        }
    } else if kind != Kind::Post && !actions.is_empty() {
        return None;
    }
    let check = label(&field(&v, "check", 100)?);
    if !check.is_empty() && kind != Kind::Prompt {
        return None;
    }
    let progress = match v.get("progress") {
        Some(value) => Some(
            i32::try_from(value.as_i64()?)
                .ok()
                .filter(|i| (-1..=100).contains(i))?,
        ),
        None => None,
    };
    let priority = if kind == Kind::Prompt {
        5
    } else if kind == Kind::Error {
        4
    } else {
        v.get("priority")
            .and_then(Value::as_u64)
            .unwrap_or(1)
            .min(3)
    };
    Some(Event::Post(Card {
        key,
        seq,
        kind,
        source,
        title,
        body,
        actions,
        check,
        checked: flag("checked"),
        danger: flag("danger"),
        private: !flag("public"),
        secret: flag("secret"),
        progress,
        priority,
        focus: 0,
        started: None,
        once: flag("once"),
    }))
}

struct Peer {
    id: u64,
    stream: UnixStream,
    buffer: Vec<u8>,
}
impl Peer {
    fn read(&mut self, tx: &mpsc::SyncSender<Event>) -> bool {
        let mut buf = [0; 4096];
        // Limit the work per client per turn, including malformed senders.
        for _ in 0..2 {
            match self.stream.read(&mut buf) {
                Ok(0) => return false,
                Ok(n) => {
                    for chunk in buf[..n].split_inclusive(|b| *b == b'\n') {
                        if self.buffer.len() + chunk.len() > LIMIT {
                            return false;
                        }
                        self.buffer.extend_from_slice(chunk);
                        if self.buffer.last() == Some(&b'\n') {
                            let Some(event) = parse(self.id, &self.buffer) else {
                                return false;
                            };
                            if tx.try_send(event).is_err() {
                                return false;
                            }
                            self.buffer.clear();
                        }
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(_) => return false,
            }
        }
        true
    }
}
pub(super) struct Bridge {
    events: mpsc::Receiver<Event>,
    answers: mpsc::SyncSender<Answer>,
}
impl Bridge {
    pub(super) fn open() -> io::Result<Self> {
        let path = Path::new(SOCKET);
        fs::create_dir_all(path.parent().unwrap())?;
        fs::set_permissions(path.parent().unwrap(), fs::Permissions::from_mode(0o711))?;
        if let Ok(info) = fs::symlink_metadata(path) {
            if !info.file_type().is_socket() || UnixStream::connect(path).is_ok() {
                return Err(io::ErrorKind::AddrInUse.into());
            }
            fs::remove_file(path)?;
        }
        let listener = UnixListener::bind(path)?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o666))?;
        Self::start(listener)
    }
    fn start(listener: UnixListener) -> io::Result<Self> {
        let (tx, events) = mpsc::sync_channel(64);
        let (answers, rx) = mpsc::sync_channel::<Answer>(32);
        thread::Builder::new()
            .name("app-notices".into())
            .spawn(move || {
                let mut peers = Vec::<Peer>::new();
                let mut serial = 0;
                loop {
                    // Sleep in accept when no apps are posting. No IPC on the frame thread.
                    if listener.set_nonblocking(!peers.is_empty()).is_err() {
                        return;
                    }
                    for _ in 0..MAX_PEERS {
                        let Ok((stream, _)) = listener.accept() else {
                            break;
                        };
                        if peers.len() < MAX_PEERS && stream.set_nonblocking(true).is_ok() {
                            serial += 1;
                            peers.push(Peer {
                                id: serial,
                                stream,
                                buffer: Vec::new(),
                            });
                        }
                        if peers.len() == 1 {
                            break;
                        }
                    }
                    peers.retain_mut(|p| {
                        if p.read(&tx) {
                            return true;
                        }
                        let _ = tx.send(Event::Closed(p.id));
                        false
                    });
                    if peers.is_empty() {
                        continue;
                    }
                    match rx.recv_timeout(Duration::from_millis(32)) {
                        Ok(a) => {
                            if let Some(peer) = peers.iter_mut().find(|p| p.id == a.key.owner) {
                                let reply = format!(
                                    "{} {} {} {}\n",
                                    a.key.id,
                                    a.seq,
                                    a.button,
                                    u8::from(a.checked)
                                );
                                if peer.stream.write_all(reply.as_bytes()).is_err() {
                                    let _ = peer.stream.shutdown(std::net::Shutdown::Both);
                                }
                            }
                        }
                        Err(mpsc::RecvTimeoutError::Disconnected) => break,
                        Err(mpsc::RecvTimeoutError::Timeout) => {}
                    }
                }
            })?;
        Ok(Self { events, answers })
    }
}

#[derive(Default)]
pub(super) struct Alerts {
    cards: VecDeque<Card>,
    hidden: VecDeque<Key>,
    answers: Option<mpsc::SyncSender<Answer>>,
    hits: Vec<(Rect, usize)>,
    touch: Option<(Key, u64, usize, i32, i32)>,
    arrival: bool,
    phase: u32,
}
impl Alerts {
    pub(super) fn visible(&self) -> bool {
        !self.cards.is_empty()
    }
    #[cfg(feature = "touch-dashboard")]
    pub(super) fn prompt(&self) -> bool {
        self.cards.front().is_some_and(|c| c.kind == Kind::Prompt)
    }
    pub(super) fn captures(&self) -> bool {
        self.cards.front().is_some_and(Card::captures)
    }
    pub(super) fn take_arrival(&mut self) -> bool {
        std::mem::take(&mut self.arrival)
    }
    pub(super) fn cancel_touch(&mut self) {
        self.hits.clear();
        self.touch = None;
    }
    pub(super) fn lock_card(&self, private: bool) -> Option<(&str, &str, &str)> {
        let c = self.cards.front()?;
        if c.secret {
            return None;
        }
        if private || c.private {
            Some(("Android", tr("New notification"), tr("Unlock to view")))
        } else {
            Some((&c.source, &c.title, &c.body))
        }
    }
    fn respond(&self, card: &Card, button: i32) {
        if let Some(tx) = &self.answers {
            let answer = Answer {
                key: card.key,
                seq: card.seq,
                button,
                checked: card.checked,
            };
            if let Err(mpsc::TrySendError::Full(answer)) = tx.try_send(answer) {
                // Never strand the caller of an interactive install request.
                if card.kind == Kind::Prompt {
                    let tx = tx.clone();
                    thread::spawn(move || {
                        let _ = tx.send(answer);
                    });
                }
            }
        }
    }
    fn remove(&mut self, hide: bool) {
        if let Some(c) = self.cards.pop_front() {
            if hide && c.kind == Kind::Post {
                if self.hidden.len() == 64 {
                    self.hidden.pop_front();
                }
                self.hidden.push_back(c.key);
            }
        }
        self.cancel_touch();
    }
    fn event(&mut self, event: Event, mode: Mode) -> bool {
        let before = self.cards.front().map(|c| (c.key, c.seq));
        match event {
            Event::Closed(owner) => {
                // One-shot messages outlive their sender. Never keep a prompt
                // or an action targeting a dead process.
                self.cards.retain(|c| {
                    c.key.owner != owner || matches!(c.kind, Kind::Notice | Kind::Error)
                });
                self.hidden.retain(|k| k.owner != owner);
            }
            Event::Cancel(key) => {
                self.cards.retain(|c| c.key != key);
                self.hidden.retain(|k| *k != key);
            }
            Event::Post(mut card) => {
                if mode == Mode::None && card.kind != Kind::Prompt {
                    return false;
                }
                if let Some(i) = self.cards.iter().position(|c| c.key == card.key) {
                    let old = &self.cards[i];
                    if old.seq >= card.seq || old.kind == Kind::Prompt {
                        return false;
                    }
                    if old.kind == card.kind
                        && old.actions == card.actions
                        && old.progress.is_some() == card.progress.is_some()
                    {
                        card.focus = old.focus;
                        card.started = old.started;
                        self.cards[i] = card;
                        if i == 0 {
                            self.cancel_touch();
                        }
                        return i == 0;
                    }
                    self.cards.remove(i);
                }
                if let Some(i) = self.hidden.iter().position(|k| *k == card.key) {
                    if card.once || card.progress.is_some() {
                        return false;
                    }
                    self.hidden.remove(i);
                }
                if self.cards.len() >= MAX_CARDS {
                    if self.cards.back().is_some_and(|c| c.kind == Kind::Prompt) {
                        self.respond(&card, -1);
                        return false;
                    }
                    self.cards.pop_back();
                }
                let pos = self
                    .cards
                    .iter()
                    .position(|c| c.priority < card.priority && !c.captures())
                    .unwrap_or(self.cards.len());
                let pos = if card.kind == Kind::Prompt {
                    self.cards
                        .iter()
                        .take_while(|c| c.kind == Kind::Prompt)
                        .count()
                } else {
                    pos
                };
                self.cards.insert(pos, card);
                if pos == 0 {
                    self.arrival = true;
                }
            }
        }
        let changed = before != self.cards.front().map(|c| (c.key, c.seq));
        if changed {
            self.cancel_touch();
        }
        changed
    }
    pub(super) fn poll(&mut self, bridge: Option<&Bridge>, mode: Mode, now: Instant) -> bool {
        let mut changed = false;
        if let Some(b) = bridge {
            if self.answers.is_none() {
                self.answers = Some(b.answers.clone());
            }
            for event in b.events.try_iter().take(32) {
                changed |= self.event(event, mode);
            }
        }
        if mode == Mode::None {
            let before = self.cards.len();
            self.cards.retain(|c| c.kind == Kind::Prompt);
            changed |= before != self.cards.len();
        }
        if self.cards.front().is_some_and(|c| {
            c.started
                .zip(c.lifetime())
                .is_some_and(|(t, d)| now.saturating_duration_since(t) >= d)
        }) {
            self.remove(true);
            changed = true;
        }
        if let Some(start) = self
            .cards
            .front()
            .filter(|c| c.progress == Some(-1))
            .and_then(|c| c.started)
        {
            let phase = (now.saturating_duration_since(start).as_millis() / 100 % 20) as u32;
            changed |= phase != self.phase;
            self.phase = phase;
        }
        changed
    }
    fn choose(&mut self, index: usize) {
        let Some(c) = self.cards.front_mut() else {
            return;
        };
        if index == c.actions.len() && !c.check.is_empty() {
            c.checked = !c.checked;
            return;
        }
        let answer = if index < c.actions.len() {
            index as i32
        } else {
            -1
        };
        if c.captures() || c.kind == Kind::Post {
            self.respond(self.cards.front().unwrap(), answer);
        }
        self.remove(true);
    }
    pub(super) fn key(&mut self, key: u16) -> bool {
        let Some(c) = self.cards.front_mut().filter(|c| c.captures()) else {
            return false;
        };
        let count = c.actions.len() + usize::from(!c.check.is_empty());
        match key {
            105 | 103 => c.focus = (c.focus + count - 1) % count,
            106 | 108 | 15 => c.focus = (c.focus + 1) % count,
            1 | 0x131 => self.choose(usize::MAX),
            28 | 0x130 => {
                let focus = c.focus;
                self.choose(focus);
            }
            _ => {}
        }
        true
    }
    pub(super) fn touch(&mut self, phase: u8, x: i32, y: i32, w: i32, h: i32) -> bool {
        let Some(c) = self.cards.front() else {
            return false;
        };
        if phase != 0 && self.touch.is_none() {
            return c.kind == Kind::Prompt;
        }
        if phase == 0 {
            if !self.bounds(w, h).is_some_and(|rect| inside(rect, x, y)) {
                return c.kind == Kind::Prompt;
            }
            let hit = self
                .hits
                .iter()
                .find(|(rect, _)| inside(*rect, x, y))
                .map(|(_, i)| *i);
            self.touch = Some((c.key, c.seq, hit.unwrap_or(usize::MAX - 1), x, y));
        } else if phase == 2 {
            if let Some((id, seq, index, sx, sy)) = self.touch.take() {
                if c.key == id
                    && c.seq == seq
                    && (sx - x).abs() <= 18
                    && (sy - y).abs() <= 18
                    && (self
                        .hits
                        .iter()
                        .any(|(r, i)| *i == index && inside(*r, x, y))
                        || !c.captures())
                {
                    self.choose(index);
                }
            }
        } else if phase != 1 {
            self.touch = None;
        }
        true
    }
    pub(super) fn bounds(&self, width: i32, height: i32) -> Option<Rect> {
        let c = self.cards.front()?;
        let w = (width - 24).min(530);
        let h = if c.kind == Kind::Toast {
            78
        } else {
            112 + if c.progress.is_some() { 16 } else { 0 }
                + if !c.check.is_empty() { 38 } else { 0 }
                + if c.captures() { 48 } else { 0 }
                + if c.actions.len() > 2 && w < 420 {
                    46
                } else {
                    0
                }
        };
        Some(Rect {
            x: (width - w) / 2,
            y: 12,
            w,
            h: h.min(height - 24),
        })
    }
    pub(super) fn draw(&mut self, s: &mut Screen, controller: bool) {
        let Some(r) = self.bounds(s.width as i32, s.height as i32) else {
            return;
        };
        self.hits.clear();
        let c = self.cards.front_mut().unwrap();
        c.started.get_or_insert_with(Instant::now);
        let (x, y, w, h) = (r.x, r.y, r.w, r.h);
        let (edge, top, bottom) = if s.light {
            (0xa2bbd7, 0xf6faff, 0xe4effb)
        } else {
            (0x365472, 0x1c344f, 0x0e1e33)
        };
        let accent = if c.kind == Kind::Error {
            0xff776e
        } else {
            0x55baff
        };
        s.rounded_colors(x, y, w, h, 17, edge, edge);
        s.rounded_colors(x + 1, y + 1, w - 2, h - 2, 16, top, bottom);
        s.rounded_colors(x + 16, y + 13, 9, 9, 4, accent, accent);
        let badge = if c.source == "Android" {
            "Android".into()
        } else {
            format!("Android  /  {}", c.source)
        };
        s.text_case(x + 32, y + 12, fit_text(&badge, 1, w - 102), 1, 0xa7d9ff);
        if c.kind == Kind::Post && c.captures() {
            // Touch users may dismiss an actionable alert without launching the app.
            let close = Rect {
                x: x + w - 44,
                y,
                w: 44,
                h: 38,
            };
            s.text_case(x + w - 29, y + 12, "X", 2, 0xa7d9ff);
            self.hits.push((close, usize::MAX));
        }
        let toast = c.kind == Kind::Toast;
        let title = if toast { &c.body } else { &c.title };
        let scale = if text_width(title, 2) <= w - 36 { 2 } else { 1 };
        wrap(
            s,
            x + 17,
            y + 33,
            title,
            w - 34,
            scale,
            0xf6fbff,
            if toast { 2 } else { 1 },
        );
        if !toast {
            let lines = if c
                .body
                .chars()
                .any(|ch| super::super::glyph_scale(ch, 1) > 1)
            {
                2
            } else {
                4
            };
            let scale = if text_width(&c.body, 2) <= (w - 34) * 2 {
                2
            } else {
                1
            };
            wrap(
                s,
                x + 17,
                y + 57,
                &c.body,
                w - 34,
                scale,
                0xd5e3f4,
                if scale == 2 { 2 } else { lines },
            );
        }
        if let Some(p) = c.progress {
            let len = w - 34;
            s.rounded_colors(x + 17, y + 101, len, 7, 3, edge, edge);
            let (offset, fill) = if p < 0 {
                (
                    (len - len / 4) * (10 - (self.phase as i32 - 10).abs()) / 10,
                    len / 4,
                )
            } else {
                (0, len * p / 100)
            };
            s.rounded_colors(x + 17 + offset, y + 101, fill, 7, 3, 0x65ceff, 0x1575fa);
            if p >= 0 {
                let label = format!("{p}%");
                s.text_case(
                    x + w - 17 - text_width(&label, 1),
                    y + 13,
                    &label,
                    1,
                    0xb3dfff,
                );
            }
        }
        if !c.captures() {
            return;
        }
        let count = c.actions.len() as i32;
        let cols = if count > 2 && w < 420 { 2 } else { count };
        let top = y + h - 54 - if count > cols { 46 } else { 0 };
        if !c.check.is_empty() {
            let rect = Rect {
                x: x + 13,
                y: top - 41,
                w: w - 26,
                h: 35,
            };
            let focus = controller && c.focus == count as usize;
            let mark = if c.checked { "[X]" } else { "[ ]" };
            let label = format!("{mark}  {}", c.check);
            if focus {
                s.rounded_colors(rect.x, rect.y, rect.w, rect.h, 8, 0x2279c1, 0x185ca3);
            }
            s.text_case(
                x + 22,
                rect.y + 12,
                fit_text(&label, 1, rect.w - 16),
                1,
                0xe1ebff,
            );
            self.hits.push((rect, count as usize));
        }
        let width = (w - 24 - (cols - 1) * 6) / cols;
        for (i, label) in c.actions.iter().enumerate() {
            let rect = Rect {
                x: x + 12 + i as i32 % cols * (width + 6),
                y: top + i as i32 / cols * 46,
                w: width,
                h: 40,
            };
            let focus = controller && c.focus == i;
            let destructive = c.danger && i + 1 == c.actions.len();
            let (a, b) = if destructive {
                (0xef515d, 0xbf263c)
            } else if focus || (!controller && i + 1 == c.actions.len()) {
                (0x288cef, 0x165ac4)
            } else if s.light {
                (0xc8d9ed, 0xb9cee5)
            } else {
                (0x304c6c, 0x243a55)
            };
            if focus {
                s.rounded_colors(rect.x - 2, rect.y - 2, width + 4, 44, 11, accent, 0xc8efff);
            }
            s.rounded_colors(rect.x, rect.y, width, 40, 9, a, b);
            let scale = if text_width(label, 2) <= width - 10 {
                2
            } else {
                1
            };
            let text = fit_text(label, scale, width - 10);
            s.text_case(
                rect.x + (width - text_width(text, scale)) / 2,
                rect.y + 20 - 4 * scale,
                text,
                scale,
                0xf4f9ff,
            );
            self.hits.push((rect, i));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn event(owner: u64, value: Value) -> Event {
        parse(owner, &serde_json::to_vec(&value).unwrap()).unwrap()
    }

    #[test]
    fn prompts_preempt_passive_activity_and_fail_closed() {
        let mut alerts = Alerts::default();
        let (tx, rx) = mpsc::sync_channel(8);
        alerts.answers = Some(tx);
        let activity = json!({"kind":"post","id":7,"seq":1,"title":"Store","progress":54,"actions":["Open"],"content":true});
        assert!(alerts.event(event(1, activity.clone()), Mode::Alert));
        assert!(!alerts.captures());
        assert!(!alerts.key(28));
        let consent = json!({"kind":"prompt","id":7,"seq":1,"title":"Install {}?","app":"Sample","actions":["Cancel","Install"],"check":"Data"});
        assert!(alerts.event(event(2, consent.clone()), Mode::None));
        assert!(alerts.captures());
        assert!(alerts.cards[0].title.contains("Sample"));
        assert!(!alerts.event(event(2, consent.clone()), Mode::Alert));
        for key in [105, 28, 105, 28] {
            assert!(alerts.key(key));
        }
        let reply = rx.try_recv().unwrap();
        assert_eq!(
            (
                reply.key.owner,
                reply.key.id,
                reply.seq,
                reply.button,
                reply.checked
            ),
            (2, 7, 1, 1, true)
        );
        assert!(!alerts.captures());
        alerts.event(event(2, consent), Mode::Alert);
        alerts.event(Event::Closed(2), Mode::Alert);
        assert!(!alerts.captures());
        assert!(rx.try_recv().is_err());
        assert!(alerts.event(event(1, json!({"kind":"cancel","id":7})), Mode::Alert));
        assert!(!alerts.visible());
        assert!(!alerts.event(event(1, activity), Mode::None));
    }

    #[test]
    fn lock_privacy_replacement_expiry_and_limits() {
        let mut a = Alerts::default();
        let mut notice =
            json!({"id":1,"kind":"post","title":"private message","seq":1,"secret":true});
        a.event(event(1, notice.clone()), Mode::Alert);
        assert!(a.lock_card(false).is_none());
        notice["seq"] = json!(2);
        notice["secret"] = json!(false);
        a.event(event(1, notice.clone()), Mode::Alert);
        assert_ne!(a.lock_card(false).unwrap().1, "private message");
        notice["public"] = json!(true);
        notice["seq"] = json!(3);
        a.event(event(1, notice.clone()), Mode::Alert);
        assert_eq!(a.lock_card(false).unwrap().1, "private message");
        assert_ne!(a.lock_card(true).unwrap().1, "private message");
        let now = Instant::now();
        a.cards[0].started = Some(now);
        a.poll(None, Mode::Alert, now + Duration::from_secs(6));
        assert!(!a.visible());
        notice["once"] = json!(true);
        notice["seq"] = json!(4);
        assert!(!a.event(event(1, notice.clone()), Mode::Alert));
        for owner in 2..30 {
            a.event(event(owner, notice.clone()), Mode::Alert);
        }
        assert_eq!(a.cards.len(), MAX_CARDS);
        assert!(parse(
            1,
            br#"{"kind":"prompt","title":"Go","id":1,"seq":1,"actions":[]}"#
        )
        .is_none());
        assert!(parse(
            1,
            br#"{"kind":"post","title":"Go","id":1,"seq":1,"progress":110}"#
        )
        .is_none());
    }

    #[test]
    fn socket_round_trip_and_stale_touch_cannot_authorize_new_prompt() {
        let path = std::env::temp_dir().join(format!("app-alert-{}", std::process::id()));
        let bridge = Bridge::start(UnixListener::bind(&path).unwrap()).unwrap();
        let mut client = UnixStream::connect(&path).unwrap();
        fs::remove_file(path).unwrap();
        client
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        client
            .write_all(br#"{"id":1,"seq":3,"kind":"prompt","title":"Confirm","#)
            .unwrap();
        client
            .write_all(b"\"actions\":[\"Cancel\",\"OK\"]}\n")
            .unwrap();
        let mut a = Alerts::default();
        a.answers = Some(bridge.answers.clone());
        let e = bridge.events.recv_timeout(Duration::from_secs(2)).unwrap();
        assert!(a.event(e, Mode::Alert));
        a.hits.push((
            Rect {
                x: 300,
                y: 110,
                w: 110,
                h: 40,
            },
            1,
        ));
        assert!(a.touch(0, 350, 124, 640, 480));
        assert!(a.touch(2, 350, 124, 640, 480));
        let mut reply = [0; 8];
        client.read_exact(&mut reply).unwrap();
        assert_eq!(&reply, b"1 3 1 0\n");
        let consent =
            json!({"kind":"prompt","id":9,"seq":1,"title":"Test","actions":["Cancel","OK"]});
        a.event(event(2, consent.clone()), Mode::Alert);
        a.hits.push((
            Rect {
                x: 300,
                y: 110,
                w: 110,
                h: 40,
            },
            1,
        ));
        a.touch(0, 350, 124, 640, 480);
        a.event(Event::Closed(2), Mode::Alert);
        a.event(event(3, consent), Mode::Alert);
        a.touch(2, 350, 124, 640, 480);
        assert!(a.captures());
    }
}
