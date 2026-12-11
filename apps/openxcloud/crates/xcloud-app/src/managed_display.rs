//! Diamond's managed X11 viewport. Ordinary desktop windows do not opt in.
use std::{env, fs, path::{Path, PathBuf}};

const ENABLE: &str = "OPENXCLOUD_DIAMOND_TOUCH_STATE";
const MARKER: &str = "/tmp/user-runtime/xbox-touch-state";

pub fn managed_session() -> bool {
    env::var(ENABLE).as_deref() == Ok("1")
}

pub fn session_size() -> Option<[f32; 2]> {
    if !managed_session() {
        return None;
    }
    parse_size(&env::var("DIAMOND_APP_WIDTH").ok()?, &env::var("DIAMOND_APP_HEIGHT").ok()?)
}

fn parse_size(w: &str, h: &str) -> Option<[f32; 2]> {
    let (w, h) = (w.parse::<u32>().ok()?, h.parse::<u32>().ok()?);
    if !(320..=4096).contains(&w) || !(160..=4096).contains(&h) || w*h > 4*1024*1024 {
        return None;
    }
    Some([w as f32, h as f32])
}

/// Only a visibility signal. A slow update or old runtime keeps the catalog
/// clear; the dashboard's explicit Controls button remains available.
pub(crate) struct TouchState {
    path: Option<PathBuf>,
    playing: bool,
}
impl TouchState {
    pub(crate) fn from_session() -> Self {
        Self { path: managed_session().then(|| PathBuf::from(MARKER)), playing: false }
    }
    pub(crate) fn update(&mut self, playing: bool) {
        if self.playing == playing { return; }
        let Some(path) = self.path.as_deref() else { return; };
        if transition(path, playing).is_ok() { self.playing = playing; }
    }
}
impl Drop for TouchState {
    fn drop(&mut self) {
        self.update(false);
    }
}

fn transition(path:&Path, playing:bool) -> std::io::Result<()> {
    if playing {
        let temporary = path.with_extension(format!("{}.tmp",std::process::id()));
        // The supervisor created the parent as a private, session-specific
        // runtime directory. Rename means the reader cannot see partial text.
        fs::write(&temporary, b"playing\n")?;
        fs::rename(temporary,path)
    } else {
        match fs::remove_file(path) {
            Err(e) if e.kind()==std::io::ErrorKind::NotFound => Ok(()),
            result => result,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn managed_geometry_is_bounded_and_uses_the_detected_surface() {
        assert_eq!(parse_size("1024","522"),Some([1024.,522.]));
        assert_eq!(parse_size("640","402"),Some([640.,402.]));
        for (w,h) in [("0","210"),("640","78"),("4096","4096"),("NaN","600")] {
            assert!(parse_size(w,h).is_none());
        }
    }
    #[test]
    fn visibility_marker_follows_stream_lifecycle_and_cleans_up() {
        let dir=env::temp_dir().join(format!("openxcloud-diamond-marker-{}",std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path=dir.join("state");
        let mut state=TouchState{path:Some(path.clone()),playing:false};
        state.update(false);
        assert!(!path.exists());
        state.update(true);
        assert_eq!(fs::read(&path).unwrap(),b"playing\n");
        state.update(false);
        assert!(!path.exists());
        state.update(true);
        drop(state);
        assert!(!path.exists());
        fs::remove_dir(&dir).unwrap();
    }
}
