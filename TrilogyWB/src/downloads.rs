//! Downloads: the list on the Downloads page and the toolbar button, and the folder they go to.
//!
//! Only a few numbers per file are kept, and the list is read from disk once, so downloads cost
//! next to nothing while nothing is downloading.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

/// The most downloads the list remembers.
pub const MAX_KEPT: usize = 200;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    InProgress,
    Done,
    Failed,
    Cancelled,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Download {
    pub id: u32,
    /// The file's name, as shown.
    pub name: String,
    /// Where the file is saved.
    pub path: String,
    /// The address it came from.
    pub url: String,
    #[serde(default)]
    pub received: u64,
    /// The size, when the site said it.
    #[serde(default)]
    pub total: Option<u64>,
    pub state: State,
    #[serde(default)]
    pub paused: bool,
    /// Why it failed, in a few words.
    #[serde(default)]
    pub error: String,
    /// When it started, in seconds since 1970.
    #[serde(default)]
    pub started: u64,
    /// Fetched by TrilogyWB itself over several connections; it can go on after a restart.
    #[serde(default)]
    pub fast: bool,
}

/// The toolbar button: how many files are downloading and how far they got together.
#[derive(Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Summary {
    /// There is something on the Downloads page.
    pub any: bool,
    pub active: usize,
    /// 0 to 100 over the files whose size is known; `None` when no size is known.
    pub pct: Option<u8>,
}

/// The downloads, newest first.
#[derive(Debug, Default)]
pub struct Downloads {
    pub items: Vec<Download>,
}

impl Downloads {
    /// Reads the list. A download still running when TrilogyWB closed can't go on, so it is
    /// shown as interrupted; a fast one is shown as paused, and goes on where it stopped.
    pub fn load(path: &Path) -> Self {
        let mut items: Vec<Download> = fs::read(path).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default();
        for d in &mut items {
            if d.state == State::InProgress && d.fast {
                d.paused = true;
            } else if d.state == State::InProgress {
                d.state = State::Failed;
                d.paused = false;
                d.error = "Interrupted when TrilogyWB closed".into();
            }
        }
        items.truncate(MAX_KEPT);
        Self { items }
    }

    pub fn save(&self, path: &Path) -> io::Result<()> {
        let json = serde_json::to_vec(&self.items).map_err(io::Error::other)?;
        let tmp = path.with_extension("tmp");
        fs::write(&tmp, json)?;
        fs::rename(tmp, path)
    }

    /// An id no download in the list has.
    pub fn next_id(&self) -> u32 {
        self.items.iter().map(|d| d.id).max().unwrap_or(0) + 1
    }

    pub fn add(&mut self, d: Download) {
        self.items.retain(|x| x.id != d.id);
        self.items.insert(0, d);
        // forget the oldest finished ones first; running downloads are always kept
        while self.items.len() > MAX_KEPT {
            match self.items.iter().rposition(|d| d.state != State::InProgress) {
                Some(i) => {
                    self.items.remove(i);
                }
                None => break,
            }
        }
    }

    pub fn get_mut(&mut self, id: u32) -> Option<&mut Download> {
        self.items.iter_mut().find(|d| d.id == id)
    }

    pub fn get(&self, id: u32) -> Option<&Download> {
        self.items.iter().find(|d| d.id == id)
    }

    /// Takes a finished download off the list (the file stays). Running ones stay.
    pub fn remove(&mut self, id: u32) -> bool {
        let before = self.items.len();
        self.items.retain(|d| d.id != id || d.state == State::InProgress);
        self.items.len() != before
    }

    /// "Clear all": every finished download leaves the list; the files stay.
    pub fn clear_finished(&mut self) {
        self.items.retain(|d| d.state == State::InProgress);
    }

    pub fn summary(&self) -> Summary {
        let running: Vec<&Download> = self.items.iter().filter(|d| d.state == State::InProgress).collect();
        let (mut got, mut of) = (0u64, 0u64);
        for d in &running {
            if let Some(t) = d.total.filter(|t| *t > 0) {
                got += d.received.min(t);
                of += t;
            }
        }
        Summary {
            any: !self.items.is_empty(),
            active: running.len(),
            pct: (of > 0).then(|| ((got as u128 * 100 / of as u128) as u8).min(100)),
        }
    }
}

/// The file name at the end of a Windows or other path.
pub fn file_name(path: &str) -> String {
    path.rsplit(['\\', '/']).next().unwrap_or(path).to_string()
}

/// `dir\name`, or `dir\name (1).ext`, `(2)` and so on when a file of that name is there, as
/// Chrome does.
pub fn unique_path(dir: &Path, name: &str, exists: impl Fn(&Path) -> bool) -> PathBuf {
    let first = dir.join(name);
    if !exists(&first) {
        return first;
    }
    let (stem, ext) = match name.rfind('.') {
        Some(i) if i > 0 => (&name[..i], &name[i..]),
        _ => (name, ""),
    };
    for n in 1..10_000 {
        let p = dir.join(format!("{stem} ({n}){ext}"));
        if !exists(&p) {
            return p;
        }
    }
    first
}

/// The folder Chrome saves downloads to, when the user picked one in Chrome
/// (`download.default_directory` in Chrome's settings). `None` means Chrome uses the usual
/// Downloads folder, which is also where TrilogyWB saves by itself.
/// `local_app_data` is `%LOCALAPPDATA%`.
pub fn chrome_download_dir(local_app_data: &Path) -> Option<PathBuf> {
    let user_data = local_app_data.join("Google").join("Chrome").join("User Data");
    let last_used = fs::read(user_data.join("Local State"))
        .ok()
        .and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok())
        .and_then(|v| v.pointer("/profile/last_used").and_then(|s| s.as_str()).map(str::to_string))
        .filter(|s| !s.is_empty() && !s.contains(['/', '\\', '.']));
    for profile in last_used.iter().map(String::as_str).chain(["Default"]) {
        let Ok(bytes) = fs::read(user_data.join(profile).join("Preferences")) else { continue };
        let Ok(prefs) = serde_json::from_slice::<serde_json::Value>(&bytes) else { continue };
        let dir = prefs.pointer("/download/default_directory").and_then(|s| s.as_str()).unwrap_or("");
        return (!dir.is_empty()).then(|| PathBuf::from(dir));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(id: u32, state: State) -> Download {
        Download {
            id,
            name: format!("f{id}.zip"),
            path: format!("C:\\Downloads\\f{id}.zip"),
            url: "https://example.com/f.zip".into(),
            received: 0,
            total: None,
            state,
            paused: false,
            error: String::new(),
            started: 0,
            fast: false,
        }
    }

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("twb-dl-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn saves_and_marks_unfinished_as_interrupted() {
        let dir = temp("save");
        let file = dir.join("downloads.json");
        let mut list = Downloads::default();
        list.add(item(1, State::Done));
        list.add(item(2, State::InProgress));
        list.save(&file).unwrap();
        let back = Downloads::load(&file);
        assert_eq!(back.items.len(), 2);
        assert_eq!(back.items[0].id, 2, "newest first");
        assert_eq!(back.items[0].state, State::Failed);
        assert!(!back.items[0].error.is_empty());
        assert_eq!(back.items[1].state, State::Done);
        assert_eq!(back.next_id(), 3);
        assert!(Downloads::load(&dir.join("missing.json")).items.is_empty());
    }

    #[test]
    fn fast_downloads_wait_paused_after_a_restart() {
        let dir = temp("fast");
        let file = dir.join("downloads.json");
        let mut list = Downloads::default();
        let mut d = item(1, State::InProgress);
        d.fast = true;
        list.add(d);
        list.save(&file).unwrap();
        let back = Downloads::load(&file);
        assert_eq!(back.items[0].state, State::InProgress);
        assert!(back.items[0].paused);
        assert!(back.items[0].error.is_empty());
    }

    #[test]
    fn keeps_running_ones_when_full() {
        let mut list = Downloads::default();
        list.add(item(1, State::InProgress));
        for id in 2..=(MAX_KEPT as u32 + 5) {
            list.add(item(id, State::Done));
        }
        assert_eq!(list.items.len(), MAX_KEPT);
        assert!(list.get(1).is_some(), "the running download stays");
        assert!(list.get(2).is_none(), "the oldest finished one goes");
    }

    #[test]
    fn remove_and_clear_leave_running_downloads() {
        let mut list = Downloads::default();
        list.add(item(1, State::Done));
        list.add(item(2, State::InProgress));
        list.add(item(3, State::Failed));
        assert!(!list.remove(2));
        assert!(list.remove(1));
        list.clear_finished();
        assert_eq!(list.items.iter().map(|d| d.id).collect::<Vec<_>>(), vec![2]);
    }

    #[test]
    fn summary_counts_running_files() {
        let mut list = Downloads::default();
        assert_eq!(list.summary(), Summary::default());
        list.add(item(1, State::Done));
        assert_eq!(list.summary(), Summary { any: true, active: 0, pct: None });
        let mut a = item(2, State::InProgress);
        a.received = 50;
        a.total = Some(100);
        let mut b = item(3, State::InProgress);
        b.received = 150;
        b.total = Some(300);
        list.add(a);
        list.add(b);
        list.add(item(4, State::InProgress)); // size unknown
        assert_eq!(list.summary(), Summary { any: true, active: 3, pct: Some(50) });
    }

    #[test]
    fn names_like_chrome() {
        assert_eq!(file_name("C:\\Users\\User\\Downloads\\a b.pdf"), "a b.pdf");
        assert_eq!(file_name("/tmp/x.zip"), "x.zip");
        let dir = Path::new("D");
        let taken = [dir.join("a.zip"), dir.join("a (1).zip"), dir.join("README")];
        let exists = |p: &Path| taken.iter().any(|t| t == p);
        assert_eq!(unique_path(dir, "b.zip", exists), dir.join("b.zip"));
        assert_eq!(unique_path(dir, "a.zip", exists), dir.join("a (2).zip"));
        assert_eq!(unique_path(dir, "README", exists), dir.join("README (1)"));
    }

    #[test]
    fn reads_chrome_download_folder() {
        let local = temp("chrome");
        assert_eq!(chrome_download_dir(&local), None, "no Chrome");
        let user_data = local.join("Google").join("Chrome").join("User Data");
        fs::create_dir_all(user_data.join("Default")).unwrap();
        fs::write(user_data.join("Default").join("Preferences"), r#"{"download":{"prompt_for_download":false}}"#).unwrap();
        assert_eq!(chrome_download_dir(&local), None, "Chrome uses the usual folder");
        fs::write(user_data.join("Default").join("Preferences"), r#"{"download":{"default_directory":"D:\\Unduhan"}}"#).unwrap();
        assert_eq!(chrome_download_dir(&local), Some(PathBuf::from("D:\\Unduhan")));
        // the profile Chrome used last wins
        fs::create_dir_all(user_data.join("Profile 1")).unwrap();
        fs::write(user_data.join("Profile 1").join("Preferences"), r#"{"download":{"default_directory":"E:\\Files"}}"#).unwrap();
        fs::write(user_data.join("Local State"), r#"{"profile":{"last_used":"Profile 1"}}"#).unwrap();
        assert_eq!(chrome_download_dir(&local), Some(PathBuf::from("E:\\Files")));
        // a strange profile name is ignored
        fs::write(user_data.join("Local State"), r#"{"profile":{"last_used":"..\\x"}}"#).unwrap();
        assert_eq!(chrome_download_dir(&local), Some(PathBuf::from("D:\\Unduhan")));
    }
}
