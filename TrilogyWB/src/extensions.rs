//! Chrome extensions, copied from Chrome's own folder so TrilogyWB can load them.
//!
//! WebView2's extension support is limited: extensions that change pages (content scripts)
//! usually work, but there is no toolbar button or popup, so extensions that are used
//! through their popup can't be opened.

use std::path::{Path, PathBuf};

use serde::Serialize;

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct ExtensionInfo {
    pub id: String,
    pub name: String,
    pub version: String,
    #[serde(skip)]
    pub path: PathBuf,
}

/// Chrome's extension ids are 32 letters from a to p.
pub fn valid_id(id: &str) -> bool {
    id.len() == 32 && id.bytes().all(|b| (b'a'..=b'p').contains(&b))
}

/// Reads `manifest.json` in an unpacked extension folder.
pub fn read_manifest(dir: &Path) -> Option<(String, String)> {
    let text = std::fs::read_to_string(dir.join("manifest.json")).ok()?;
    let text = text.trim_start_matches('\u{feff}');
    let manifest: serde_json::Value = serde_json::from_str(text).ok()?;
    let version = manifest.get("version").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let raw = manifest.get("name").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let name = if let Some(key) = raw.strip_prefix("__MSG_").and_then(|r| r.strip_suffix("__")) {
        let locale = manifest.get("default_locale").and_then(|v| v.as_str()).unwrap_or("en");
        localized(dir, locale, key).or_else(|| localized(dir, "en", key)).unwrap_or(raw)
    } else {
        raw
    };
    Some((name, version))
}

fn localized(dir: &Path, locale: &str, key: &str) -> Option<String> {
    let text = std::fs::read_to_string(dir.join("_locales").join(locale).join("messages.json")).ok()?;
    let messages: serde_json::Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).ok()?;
    let obj = messages.as_object()?;
    obj.iter()
        .find(|(k, _)| k.eq_ignore_ascii_case(key))
        .and_then(|(_, v)| v.get("message"))
        .and_then(|m| m.as_str())
        .map(str::to_string)
}

fn version_key(v: &str) -> Vec<u64> {
    v.split(['.', '_']).map(|p| p.parse().unwrap_or(0)).collect()
}

/// The extensions installed in Chrome (every profile), newest version of each.
pub fn scan_chrome(user_data: &Path) -> Vec<ExtensionInfo> {
    let mut out: Vec<ExtensionInfo> = Vec::new();
    let Ok(profiles) = std::fs::read_dir(user_data) else { return out };
    let mut profiles: Vec<PathBuf> = profiles
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            let n = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
            n == "Default" || n.starts_with("Profile ")
        })
        .collect();
    profiles.sort();
    for profile in profiles {
        let Ok(ids) = std::fs::read_dir(profile.join("Extensions")) else { continue };
        for id_dir in ids.flatten() {
            let id = id_dir.file_name().to_string_lossy().to_string();
            if !valid_id(&id) || out.iter().any(|e| e.id == id) {
                continue;
            }
            let Ok(versions) = std::fs::read_dir(id_dir.path()) else { continue };
            let newest = versions
                .flatten()
                .map(|v| v.path())
                .filter(|p| p.join("manifest.json").is_file())
                .max_by_key(|p| version_key(&p.file_name().unwrap_or_default().to_string_lossy()));
            if let Some(dir) = newest
                && let Some((name, version)) = read_manifest(&dir) {
                    // Chrome's built-in helpers have no real name; leave them out
                    if !name.is_empty() {
                        out.push(ExtensionInfo { id, name, version, path: dir });
                    }
                }
        }
    }
    out.sort_by_key(|a| a.name.to_lowercase());
    out
}

/// Extensions copied into TrilogyWB's own folder (one sub-folder per extension id).
pub fn installed(root: &Path) -> Vec<ExtensionInfo> {
    let mut out = Vec::new();
    let Ok(entries) = std::fs::read_dir(root) else { return out };
    for e in entries.flatten() {
        let id = e.file_name().to_string_lossy().to_string();
        if !valid_id(&id) {
            continue;
        }
        if let Some((name, version)) = read_manifest(&e.path()) {
            out.push(ExtensionInfo { id, name, version, path: e.path() });
        }
    }
    out.sort_by_key(|a| a.name.to_lowercase());
    out
}

/// Copies an extension into TrilogyWB's folder, replacing an older copy.
pub fn install(ext: &ExtensionInfo, root: &Path) -> std::io::Result<PathBuf> {
    if !valid_id(&ext.id) {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidInput, "bad extension id"));
    }
    let dest = root.join(&ext.id);
    if dest.exists() {
        std::fs::remove_dir_all(&dest)?;
    }
    copy_dir(&ext.path, &dest)?;
    Ok(dest)
}

/// Removes an extension's copy. Only folders named like an extension id are touched.
pub fn uninstall(id: &str, root: &Path) -> std::io::Result<()> {
    if !valid_id(id) {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidInput, "bad extension id"));
    }
    let dir = root.join(id);
    if dir.exists() { std::fs::remove_dir_all(dir) } else { Ok(()) }
}

fn copy_dir(from: &Path, to: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(to)?;
    for entry in std::fs::read_dir(from)? {
        let entry = entry?;
        let kind = entry.file_type()?;
        let target = to.join(entry.file_name());
        if kind.is_dir() {
            copy_dir(&entry.path(), &target)?;
        } else if kind.is_file() {
            std::fs::copy(entry.path(), target)?;
        }
        // links are skipped on purpose
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const ID_A: &str = "abcdefghijklmnopabcdefghijklmnop";
    const ID_B: &str = "ppppppppppppppppaaaaaaaaaaaaaaaa";

    fn fake_chrome(root: &Path) {
        let v1 = root.join("Default/Extensions").join(ID_A).join("1.2.0_0");
        let v2 = root.join("Default/Extensions").join(ID_A).join("1.10.0_0");
        for v in [&v1, &v2] {
            std::fs::create_dir_all(v.join("js")).unwrap();
            std::fs::write(v.join("js/content.js"), "console.log(1)").unwrap();
        }
        std::fs::write(v1.join("manifest.json"), r#"{"name":"Old","version":"1.2.0"}"#).unwrap();
        std::fs::write(v2.join("manifest.json"), "\u{feff}{\"name\":\"__MSG_appName__\",\"version\":\"1.10.0\",\"default_locale\":\"fr\"}").unwrap();
        std::fs::create_dir_all(v2.join("_locales/fr")).unwrap();
        std::fs::write(v2.join("_locales/fr/messages.json"), r#"{"APPNAME":{"message":"Return YouTube Dislike"}}"#).unwrap();
        let b = root.join("Profile 1/Extensions").join(ID_B).join("3.7.1_0");
        std::fs::create_dir_all(&b).unwrap();
        std::fs::write(b.join("manifest.json"), r#"{"name":"Dark Reader","version":"3.7.1"}"#).unwrap();
        // not an extension id
        std::fs::create_dir_all(root.join("Default/Extensions/Temp")).unwrap();
    }

    #[test]
    fn scans_installs_and_removes() {
        let dir = std::env::temp_dir().join(format!("twb-ext-{}", std::process::id()));
        let chrome = dir.join("chrome");
        let ours = dir.join("ours");
        fake_chrome(&chrome);

        let found = scan_chrome(&chrome);
        let names: Vec<(&str, &str)> = found.iter().map(|e| (e.name.as_str(), e.version.as_str())).collect();
        assert_eq!(names, [("Dark Reader", "3.7.1"), ("Return YouTube Dislike", "1.10.0")]);

        for e in &found {
            install(e, &ours).unwrap();
        }
        install(&found[0], &ours).unwrap(); // again, replaces
        assert!(ours.join(ID_A).join("js/content.js").is_file());
        assert_eq!(installed(&ours).len(), 2);

        uninstall(ID_B, &ours).unwrap();
        assert_eq!(installed(&ours).len(), 1);
        assert!(uninstall("../../etc", &ours).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn ids() {
        assert!(valid_id(ID_A));
        assert!(!valid_id("abc"));
        assert!(!valid_id("ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"));
        assert!(!valid_id("zbcdefghijklmnopabcdefghijklmnop"));
    }
}
