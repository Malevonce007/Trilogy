//! Where TrilogyWB keeps its files: `%LOCALAPPDATA%\TrilogyWB`.

use std::path::PathBuf;
use std::sync::OnceLock;

/// The profile everyone starts with; its files sit straight in the base folder.
pub const DEFAULT_PROFILE: &str = "Default";

static PROFILE: OnceLock<String> = OnceLock::new();

/// Chooses the profile this window uses (once, at start).
pub fn set_profile(name: &str) {
    let _ = PROFILE.set(name.to_string());
}

/// The profile this window uses ("Tor" in a Tor window).
pub fn profile_name() -> String {
    if is_private() {
        return PRIVATE_PROFILE.into();
    }
    if is_tor() {
        return TOR_PROFILE.into();
    }
    PROFILE.get().cloned().unwrap_or_else(|| DEFAULT_PROFILE.into())
}

/// The name shown for a Tor window.
pub const TOR_PROFILE: &str = "Tor";

/// The name shown for a private window.
pub const PRIVATE_PROFILE: &str = "Private";

static TOR: OnceLock<u32> = OnceLock::new();
static PRIVATE: OnceLock<()> = OnceLock::new();

/// Makes this window a private window: like a Tor window it keeps everything in a fresh folder
/// that is thrown away when it closes, but it connects like the main window, without Tor.
pub fn set_private() {
    let _ = PRIVATE.set(());
    set_tor();
}

/// True in a private window (not in a Tor window).
pub fn is_private() -> bool {
    PRIVATE.get().is_some()
}

/// Makes this window a Tor window: everything it keeps goes into a fresh folder that is thrown
/// away, named after this process so several Tor windows don't share anything.
pub fn set_tor() {
    let _ = TOR.set(std::process::id());
}

/// True when this window keeps nothing: a Tor window or a private window.
pub fn is_tor() -> bool {
    TOR.get().is_some()
}

/// Where Tor windows keep their throw-away folders.
pub fn tor_sessions_dir() -> PathBuf {
    base_dir().join("tor-session")
}

/// The folder name for a profile: letters and digits, the rest as `-`.
pub fn profile_slug(name: &str) -> String {
    let slug: String = name
        .trim()
        .to_lowercase()
        .chars()
        .map(|c| if c.is_alphanumeric() { c } else { '-' })
        .take(40)
        .collect();
    let slug = slug.trim_matches('-').to_string();
    if slug.is_empty() { "profile".into() } else { slug }
}

/// The folder of another profile than the default one.
pub fn profile_root(name: &str) -> PathBuf {
    if name == DEFAULT_PROFILE { base_dir() } else { base_dir().join("profiles").join(profile_slug(name)) }
}

/// The folder that holds settings, bookmarks, filter lists and the browser profile of the
/// profile in use: the base folder for the default profile, `profiles\<name>` for the others.
pub fn data_dir() -> PathBuf {
    match TOR.get() {
        Some(pid) => tor_sessions_dir().join(pid.to_string()),
        None => profile_root(&profile_name()),
    }
}

/// The list of profiles.
pub fn profiles_file() -> PathBuf {
    base_dir().join("profiles.json")
}

/// `%LOCALAPPDATA%\TrilogyWB`. `TRILOGYWB_HOME` overrides it, which the tests and portable
/// use rely on.
pub fn base_dir() -> PathBuf {
    if let Some(home) = std::env::var_os("TRILOGYWB_HOME") {
        return PathBuf::from(home);
    }
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        return PathBuf::from(local).join("TrilogyWB");
    }
    if let Some(home) = std::env::var_os("HOME") {
        return PathBuf::from(home).join(".trilogywb");
    }
    PathBuf::from("TrilogyWB-data")
}

/// The WebView2 user data folder: cookies, logins, saved passwords, cache.
pub fn profile_dir() -> PathBuf {
    data_dir().join("profile")
}

/// The filter lists, shared by all profiles.
pub fn filters_dir() -> PathBuf {
    base_dir().join("filters")
}

pub fn extensions_dir() -> PathBuf {
    data_dir().join("extensions")
}

/// Where an open window leaves its address, so links opened later reach it (see `launch`).
pub fn running_file() -> PathBuf {
    data_dir().join("running")
}

pub fn settings_file() -> PathBuf {
    data_dir().join("settings.json")
}

pub fn bookmarks_file() -> PathBuf {
    data_dir().join("bookmarks.json")
}

pub fn session_file() -> PathBuf {
    data_dir().join("session.json")
}

pub fn history_file() -> PathBuf {
    data_dir().join("history.json")
}

pub fn downloads_file() -> PathBuf {
    data_dir().join("downloads.json")
}

/// Writes a file so that a crash halfway never leaves it half written.
pub fn write_atomic(path: &std::path::Path, data: &[u8]) -> std::io::Result<()> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, data)?;
    std::fs::rename(&tmp, path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn write_atomic_creates_folders_and_replaces() {
        let dir = std::env::temp_dir().join(format!("twb-paths-{}", std::process::id()));
        let file = dir.join("a").join("b.json");
        write_atomic(&file, b"one").unwrap();
        write_atomic(&file, b"two").unwrap();
        assert_eq!(std::fs::read_to_string(&file).unwrap(), "two");
        assert!(!file.with_extension("tmp").exists());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
