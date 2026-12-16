// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! Shared UI state for the two dashboards. Only the worker owns extraction.
use super::{archive_extract::{Job, State}, fit_text, localization, text_width, Screen};
use std::{path::{Path, PathBuf}, time::{Duration, Instant}};

const NOTICE_HOLD: Duration = Duration::from_secs(6);
const PULSE_MS: u128 = 80;

struct Notice {
    source: PathBuf,
    state: State,
    began: Instant,
    expires: Option<Instant>,
}

#[derive(Default)]
pub struct ArchiveUi {
    job: Option<Job>,
    notice: Option<Notice>,
    pulse: u128,
}

#[derive(Default)]
pub struct Update {
    pub changed: bool,
    /// Compare against the user's current browser before refreshing. Do not
    /// use the returned destination (it may be a canonicalized alias).
    pub refresh_directory: Option<PathBuf>,
}

impl ArchiveUi {
    #[cfg(feature="touch-dashboard")]
    pub fn preview(source:&Path,now:Instant) -> Self {
        Self {notice:Some(Notice{source:source.to_owned(),state:State::Extracting(Some(46)),began:now,expires:None}),..Self::default()}
    }

    pub fn active(&self) -> bool { self.job.is_some() }

    pub fn visible(&self, now: Instant) -> bool {
        self.notice.as_ref().is_some_and(|notice| notice.expires.is_none_or(|until| now < until))
    }

    pub fn source(&self) -> Option<&Path> {
        self.job.as_ref()?;
        self.notice.as_ref().map(|notice| notice.source.as_path())
    }

    pub fn start(&mut self, source: &Path, now: Instant) {
        if self.active() { return; }
        let (state, expires) = match Job::start(source) {
            Ok(job) => {
                self.job = Some(job);
                (State::Preparing, None)
            }
            Err(error) => (State::Failed(error.to_string()), Some(now + NOTICE_HOLD)),
        };
        self.notice = Some(Notice {source: source.to_owned(), state, began: now, expires});
        self.pulse = 0;
    }

    pub fn cancel(&mut self, reason: &str, now: Instant) -> bool {
        let was_active = self.job.take().is_some();
        if was_active { self.receive(State::Failed(reason.into()), now); }
        was_active
    }

    fn receive(&mut self, next: State, now: Instant) -> Update {
        let Some(notice) = &mut self.notice else { return Update::default(); };
        if notice.state == next { return Update::default(); }
        let done = matches!(next, State::Done(_));
        let terminal = done || matches!(next, State::Failed(_));
        if terminal {
            self.job = None;
            notice.expires = Some(now + NOTICE_HOLD);
        }
        notice.state = next;
        Update {
            changed: true,
            refresh_directory: if done { notice.source.parent().map(Path::to_owned) } else { None },
        }
    }

    pub fn poll(&mut self, now: Instant) -> Update {
        let mut update = self.job.as_mut().map(Job::poll)
            .map(|state| self.receive(state, now)).unwrap_or_default();
        if self.notice.as_ref().is_some_and(|notice| notice.expires.is_some_and(|until| now >= until)) {
            self.notice = None;
            update.changed = true;
        }
        if let Some(notice) = &self.notice {
            if matches!(notice.state, State::Preparing | State::Extracting(None)) {
                let next = now.saturating_duration_since(notice.began).as_millis() / PULSE_MS;
                if self.pulse != next {
                    self.pulse = next;
                    update.changed = true;
                }
            }
        }
        update
    }

    /// Paint a system notification above both dashboard renderers. The card
    /// has no action target, so progress never traps pointer or controller input.
    pub fn draw(&self, screen: &mut Screen, now: Instant) -> bool {
        let Some(notice) = self.notice.as_ref().filter(|_| self.visible(now)) else { return false; };
        let w = (screen.width as i32 - 32).clamp(1, 420);
        let x = (screen.width as i32 - w) / 2;
        let y = 12;
        let source = || file_label(&notice.source);
        let (title, detail, color, progress) = match &notice.state {
            State::Preparing => ("PREPARING ARCHIVE", source(), 0x79e9c4, Some(None)),
            State::Extracting(percent) => ("EXTRACTING ARCHIVE", source(), 0x79e9c4, Some(*percent)),
            State::Done(path) => ("ARCHIVE EXTRACTED", file_label(path), 0x79e9c4, Some(Some(100))),
            State::Failed(error) => ("EXTRACTION FAILED", label(error), 0xffbd9c, None),
        };
        screen.rounded_gradient(x,y,w,72,13,0x355d86,0x182c48);
        screen.rounded(x+9,y+10,4,52,2,color);
        let title = localization::translate(title);
        let room = if matches!(progress, Some(Some(_))) { w-94 } else { w-36 };
        screen.text_case(x+22,y+10,fit_text(title,2,room),2,0xf4f6ff);
        let first = fit_text(&detail,1,w-37);
        screen.text_case(x+22,y+31,first,1,0xc7def1);
        let track = (w-38).max(0);
        if let Some(progress) = progress {
            screen.rounded(x+22,y+51,track,8,4,0x102033);
            if let Some(percent) = progress {
                let percent = percent.min(100);
                let text = format!("{percent}%");
                screen.text_case(x+w-16-text_width(&text,2),y+10,&text,2,color);
                let fill = track * i32::from(percent) / 100;
                if fill > 0 { screen.rounded(x+22,y+51,fill,8,4,color); }
            } else {
                let slug = track.min(48);
                let cycle = (self.pulse % 28) as i32;
                let progress = cycle.min(28-cycle);
                let offset = (track - slug) * progress / 14;
                if slug > 0 { screen.rounded(x+22+offset,y+51,slug,8,4,color); }
            }
        } else {
            let second = fit_text(detail[first.len()..].trim_start(),1,w-37);
            screen.text_case(x+22,y+47,second,1,0xc7def1);
        }
        true
    }
}

fn file_label(path: &Path) -> String { label(&path.file_name().unwrap_or_default().to_string_lossy()) }
fn label(text: &str) -> String { text.chars().filter(|c| !c.is_control()).take(128).collect() }

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture(now: Instant) -> ArchiveUi {
        ArchiveUi { notice: Some(Notice {
            source: "/storage/test/letters.zip".into(), state: State::Preparing, began: now, expires: None
        }), ..Default::default() }
    }

    #[test]
    fn progress_is_nonterminal_and_completion_refreshes_only_the_source_parent_once() {
        let now = Instant::now();
        let mut archive = fixture(now);
        assert!(archive.visible(now));
        assert!(archive.poll(now + Duration::from_millis(80)).changed);
        let progress = archive.receive(State::Extracting(Some(24)), now);
        assert!(progress.changed);
        assert!(progress.refresh_directory.is_none());
        assert!(!archive.poll(now + Duration::from_millis(160)).changed);
        let output = State::Done("/mounted/physical/archive-dir".into());
        let complete = archive.receive(output.clone(), now);
        assert_eq!(complete.refresh_directory.as_deref(), Some(Path::new("/storage/test")));
        assert!(!archive.receive(output, now).changed);
        assert!(archive.visible(now));
        assert!(archive.poll(now + NOTICE_HOLD).changed);
        assert!(!archive.visible(now + NOTICE_HOLD));
    }

    #[test]
    fn failure_never_invalidates_a_browser_and_labels_discard_control_bytes() {
        let now = Instant::now();
        let mut archive = fixture(now);
        let failure = archive.receive(State::Failed("Not enough space".into()), now);
        assert!(failure.changed);
        assert!(failure.refresh_directory.is_none());
        assert_eq!(file_label(Path::new("/safe/odd\nname\u{1b}.zip")), "oddname.zip");
        assert_eq!(label(&"x".repeat(1000)).len(), 128);
    }
}
