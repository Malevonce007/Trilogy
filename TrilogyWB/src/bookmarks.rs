//! Bookmarks, and importing them from other browsers: straight from the `Bookmarks` file of
//! Chrome, Edge, Brave, Opera, Vivaldi, Yandex and Chromium, from Firefox's own bookmark backups,
//! or from the HTML file any browser exports.

use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

/// Bookmarks in this folder show on the bookmarks bar.
pub const BAR: &str = "Bookmarks bar";

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Bookmark {
    pub title: String,
    pub url: String,
    /// Folder path like `Bookmarks bar/Classes`. Empty means "Other bookmarks".
    #[serde(default)]
    pub folder: String,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Bookmarks {
    pub items: Vec<Bookmark>,
}

fn allowed_url(url: &str) -> bool {
    crate::config::is_web_url(url)
}

impl Bookmarks {
    pub fn load(path: &Path) -> Bookmarks {
        std::fs::read_to_string(path)
            .ok()
            .and_then(|t| serde_json::from_str::<Bookmarks>(&t).ok())
            .map(|mut b| {
                b.items.retain(|i| allowed_url(&i.url));
                b
            })
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        crate::paths::write_atomic(path, &serde_json::to_vec_pretty(self).expect("bookmarks serialize"))
    }

    pub fn contains(&self, url: &str) -> bool {
        self.items.iter().any(|b| b.url == url)
    }

    /// Adds a bookmark unless that address is already saved. Returns whether it was added.
    pub fn add(&mut self, title: &str, url: &str, folder: &str) -> bool {
        if !allowed_url(url) || self.contains(url) {
            return false;
        }
        let title = if title.trim().is_empty() { url } else { title.trim() };
        self.items.push(Bookmark { title: title.chars().take(200).collect(), url: url.to_string(), folder: folder.to_string() });
        true
    }

    pub fn remove(&mut self, url: &str) -> bool {
        let before = self.items.len();
        self.items.retain(|b| b.url != url);
        before != self.items.len()
    }

    /// Adds imported bookmarks, skipping addresses already saved. Returns how many were added.
    pub fn merge(&mut self, imported: Vec<Bookmark>) -> usize {
        imported.into_iter().filter(|b| self.add(&b.title, &b.url, &b.folder)).count()
    }

    /// What the bookmarks bar shows: bookmarks right in the bar folder, then its sub-folders.
    pub fn bar(&self) -> (Vec<&Bookmark>, Vec<String>) {
        let mut links = Vec::new();
        let mut folders: Vec<String> = Vec::new();
        for b in &self.items {
            if b.folder == BAR {
                links.push(b);
            } else if let Some(rest) = b.folder.strip_prefix(BAR).and_then(|r| r.strip_prefix('/')) {
                let top = rest.split('/').next().unwrap_or(rest).to_string();
                if !folders.contains(&top) {
                    folders.push(top);
                }
            }
        }
        (links, folders)
    }
}

/// Chrome's own `Bookmarks` file (JSON).
pub fn parse_chrome_json(text: &str) -> Result<Vec<Bookmark>, String> {
    let root: serde_json::Value = serde_json::from_str(text).map_err(|e| format!("not a bookmarks file: {e}"))?;
    let roots = root.get("roots").ok_or("not a bookmarks file: no roots")?;
    let mut out = Vec::new();
    for (key, name) in [("bookmark_bar", BAR), ("other", ""), ("synced", "Mobile bookmarks")] {
        if let Some(node) = roots.get(key)
            && let Some(children) = node.get("children").and_then(|c| c.as_array()) {
                for child in children {
                    walk_chrome(child, name, &mut out);
                }
            }
    }
    Ok(out)
}

fn walk_chrome(node: &serde_json::Value, folder: &str, out: &mut Vec<Bookmark>) {
    let name = node.get("name").and_then(|n| n.as_str()).unwrap_or("");
    match node.get("type").and_then(|t| t.as_str()) {
        Some("url") => {
            if let Some(url) = node.get("url").and_then(|u| u.as_str())
                && allowed_url(url) {
                    out.push(Bookmark { title: name.to_string(), url: url.to_string(), folder: folder.to_string() });
                }
        }
        Some("folder") => {
            let sub = join_folder(folder, name);
            if let Some(children) = node.get("children").and_then(|c| c.as_array()) {
                for child in children {
                    walk_chrome(child, &sub, out);
                }
            }
        }
        _ => {}
    }
}

fn join_folder(parent: &str, name: &str) -> String {
    let name = name.replace('/', "-");
    let name = name.trim();
    if parent.is_empty() { name.to_string() } else { format!("{parent}/{name}") }
}

/// The HTML file browsers export ("Netscape bookmark file").
pub fn parse_html(text: &str) -> Vec<Bookmark> {
    let mut out = Vec::new();
    let mut stack: Vec<String> = Vec::new(); // open folders
    let mut pending_folder: Option<String> = None;
    let lower = text.to_ascii_lowercase();
    let mut i = 0;
    while let Some(off) = lower[i..].find('<') {
        let start = i + off;
        let Some(end_off) = lower[start..].find('>') else { break };
        let end = start + end_off;
        let tag = &lower[start + 1..end];
        let tag_name = tag.split(|c: char| c.is_whitespace() || c == '>').next().unwrap_or("");
        match tag_name {
            "h3" => {
                let close = lower[end..].find("</h3>").map(|o| end + o).unwrap_or(end + 1);
                let name = decode_entities(&strip_tags(&text[end + 1..close]));
                let name = if tag.contains("personal_toolbar_folder=\"true\"") { BAR.to_string() } else { name };
                pending_folder = Some(name);
                i = close.max(end + 1);
                continue;
            }
            "dl" => {
                let parent = stack.last().cloned().unwrap_or_default();
                let folder = match pending_folder.take() {
                    Some(name) if parent.is_empty() && name == BAR => BAR.to_string(),
                    Some(name) => join_folder(&parent, &name),
                    None => parent,
                };
                stack.push(folder);
            }
            "/dl" => {
                stack.pop();
            }
            "a" => {
                let close = lower[end..].find("</a>").map(|o| end + o).unwrap_or(end + 1);
                let title = decode_entities(&strip_tags(&text[end + 1..close]));
                if let Some(href) = attr(&text[start + 1..end], "href") {
                    let url = decode_entities(&href);
                    if allowed_url(&url) {
                        let folder = stack.last().cloned().unwrap_or_default();
                        out.push(Bookmark { title: title.trim().to_string(), url, folder });
                    }
                }
                i = close.max(end + 1);
                continue;
            }
            _ => {}
        }
        i = end + 1;
    }
    out
}

fn attr(tag: &str, name: &str) -> Option<String> {
    let lower = tag.to_ascii_lowercase();
    let mut from = 0;
    while let Some(pos) = lower[from..].find(name) {
        let at = from + pos;
        let before_ok = at == 0 || lower.as_bytes()[at - 1].is_ascii_whitespace();
        let rest = lower[at + name.len()..].trim_start();
        if before_ok && rest.starts_with('=') {
            let value_start = tag.len() - rest.len() + 1;
            let value = tag[value_start..].trim_start();
            let quote = value.chars().next()?;
            if quote == '"' || quote == '\'' {
                let inner = &value[1..];
                return inner.find(quote).map(|e| inner[..e].to_string());
            }
            let e = value.find(char::is_whitespace).unwrap_or(value.len());
            return Some(value[..e].to_string());
        }
        from = at + name.len();
    }
    None
}

fn strip_tags(s: &str) -> String {
    let mut out = String::new();
    let mut in_tag = false;
    for c in s.chars() {
        match c {
            '<' => in_tag = true,
            '>' => in_tag = false,
            c if !in_tag => out.push(c),
            _ => {}
        }
    }
    out
}

fn decode_entities(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(pos) = rest.find('&') {
        out.push_str(&rest[..pos]);
        rest = &rest[pos..];
        let Some(semi) = rest[..rest.len().min(12)].find(';') else {
            out.push('&');
            rest = &rest[1..];
            continue;
        };
        let entity = &rest[1..semi];
        let decoded = match entity {
            "amp" => Some('&'),
            "lt" => Some('<'),
            "gt" => Some('>'),
            "quot" => Some('"'),
            "apos" | "#39" => Some('\''),
            "nbsp" => Some(' '),
            e if e.starts_with("#x") || e.starts_with("#X") => u32::from_str_radix(&e[2..], 16).ok().and_then(char::from_u32),
            e if e.starts_with('#') => e[1..].parse::<u32>().ok().and_then(char::from_u32),
            _ => None,
        };
        match decoded {
            Some(c) => {
                out.push(c);
                rest = &rest[semi + 1..];
            }
            None => {
                out.push('&');
                rest = &rest[1..];
            }
        }
    }
    out.push_str(rest);
    out
}

/// What kind of bookmarks file a browser keeps.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Format {
    /// Chrome and the browsers built on it: a JSON `Bookmarks` file.
    Chromium,
    /// Firefox's automatic bookmark backup (`.jsonlz4`).
    Firefox,
}

/// The bookmark files of the browsers installed on this PC: name, file and kind.
/// `local` is %LOCALAPPDATA% and `roaming` is %APPDATA%.
pub fn browser_bookmark_files(local: &Path, roaming: &Path) -> Vec<(String, PathBuf, Format)> {
    let mut found = Vec::new();
    let chromium = [
        ("Chrome", local.join("Google/Chrome/User Data")),
        ("Edge", local.join("Microsoft/Edge/User Data")),
        ("Brave", local.join("BraveSoftware/Brave-Browser/User Data")),
        ("Vivaldi", local.join("Vivaldi/User Data")),
        ("Yandex", local.join("Yandex/YandexBrowser/User Data")),
        ("Chromium", local.join("Chromium/User Data")),
    ];
    for (browser, dir) in chromium {
        let Ok(entries) = std::fs::read_dir(&dir) else { continue };
        let mut profiles: Vec<PathBuf> = entries
            .flatten()
            .map(|e| e.path())
            .filter(|p| {
                let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
                (name == "Default" || name.starts_with("Profile ")) && p.join("Bookmarks").is_file()
            })
            .collect();
        profiles.sort();
        for p in profiles {
            let profile = p.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
            found.push((format!("{browser} ({profile})"), p.join("Bookmarks"), Format::Chromium));
        }
    }
    // Opera keeps its profile straight in its folder
    for (browser, dir) in [("Opera", "Opera Software/Opera Stable"), ("Opera GX", "Opera Software/Opera GX Stable")] {
        for base in [roaming.join(dir), local.join(dir)] {
            let file = base.join("Bookmarks");
            if file.is_file() {
                found.push((browser.to_string(), file, Format::Chromium));
                break;
            }
        }
    }
    // Firefox: the newest automatic backup of each profile
    if let Ok(entries) = std::fs::read_dir(roaming.join("Mozilla/Firefox/Profiles")) {
        let mut profiles: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
        profiles.sort();
        for p in profiles {
            let Ok(backups) = std::fs::read_dir(p.join("bookmarkbackups")) else { continue };
            let newest = backups
                .flatten()
                .map(|e| e.path())
                .filter(|f| f.extension().is_some_and(|x| x == "jsonlz4"))
                .max_by_key(|f| std::fs::metadata(f).and_then(|m| m.modified()).ok());
            if let Some(file) = newest {
                let profile = p.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
                found.push((format!("Firefox ({profile})"), file, Format::Firefox));
            }
        }
    }
    found
}

/// Reads a browser's bookmarks file of the given kind.
pub fn read_browser_file(file: &Path, format: Format) -> Result<Vec<Bookmark>, String> {
    let bytes = std::fs::read(file).map_err(|e| e.to_string())?;
    match format {
        Format::Chromium => parse_chrome_json(&String::from_utf8_lossy(&bytes)),
        Format::Firefox => parse_firefox_json(&String::from_utf8_lossy(&mozlz4(&bytes)?)),
    }
}

/// Unpacks Firefox's `mozLz40` files: a header, the unpacked size, then one LZ4 block.
pub fn mozlz4(data: &[u8]) -> Result<Vec<u8>, String> {
    let body = data.strip_prefix(b"mozLz40\0").ok_or("not a Firefox backup")?;
    if body.len() < 4 {
        return Err("Firefox backup is cut short".into());
    }
    let size = u32::from_le_bytes([body[0], body[1], body[2], body[3]]) as usize;
    if size > 64 * 1024 * 1024 {
        return Err("Firefox backup is too big".into());
    }
    lz4_block(&body[4..], size)
}

fn lz4_block(src: &[u8], size: usize) -> Result<Vec<u8>, String> {
    let bad = || "Firefox backup is damaged".to_string();
    let mut out = Vec::with_capacity(size);
    let mut i = 0;
    let read_len = |i: &mut usize, mut len: usize| -> Result<usize, String> {
        if len == 15 {
            loop {
                let b = *src.get(*i).ok_or_else(bad)?;
                *i += 1;
                len += b as usize;
                if b != 255 {
                    break;
                }
            }
        }
        Ok(len)
    };
    while i < src.len() {
        let token = src[i];
        i += 1;
        let lit = read_len(&mut i, (token >> 4) as usize)?;
        let lit_end = i.checked_add(lit).filter(|&e| e <= src.len()).ok_or_else(bad)?;
        out.extend_from_slice(&src[i..lit_end]);
        i = lit_end;
        if i >= src.len() {
            break; // the last sequence has only literals
        }
        let offset = u16::from_le_bytes([src[i], *src.get(i + 1).ok_or_else(bad)?]) as usize;
        i += 2;
        if offset == 0 || offset > out.len() {
            return Err(bad());
        }
        let len = read_len(&mut i, (token & 15) as usize)? + 4;
        if out.len() + len > size {
            return Err(bad());
        }
        let start = out.len() - offset;
        for k in 0..len {
            let b = out[start + k];
            out.push(b);
        }
    }
    Ok(out)
}

/// Firefox's bookmark backup (JSON, after unpacking).
pub fn parse_firefox_json(text: &str) -> Result<Vec<Bookmark>, String> {
    let root: serde_json::Value = serde_json::from_str(text).map_err(|e| format!("not a Firefox backup: {e}"))?;
    let mut out = Vec::new();
    for top in root.get("children").and_then(|c| c.as_array()).ok_or("not a Firefox backup")? {
        let folder = match top.get("root").and_then(|r| r.as_str()) {
            Some("toolbarFolder") => BAR,
            Some("mobileFolder") => "Mobile bookmarks",
            _ => "",
        };
        if let Some(children) = top.get("children").and_then(|c| c.as_array()) {
            for child in children {
                walk_firefox(child, folder, &mut out);
            }
        }
    }
    Ok(out)
}

fn walk_firefox(node: &serde_json::Value, folder: &str, out: &mut Vec<Bookmark>) {
    let title = node.get("title").and_then(|n| n.as_str()).unwrap_or("");
    match node.get("type").and_then(|t| t.as_str()) {
        Some("text/x-moz-place") => {
            if let Some(url) = node.get("uri").and_then(|u| u.as_str())
                && allowed_url(url) {
                    out.push(Bookmark { title: title.to_string(), url: url.to_string(), folder: folder.to_string() });
                }
        }
        Some("text/x-moz-place-container") => {
            let sub = join_folder(folder, title);
            if let Some(children) = node.get("children").and_then(|c| c.as_array()) {
                for child in children {
                    walk_firefox(child, &sub, out);
                }
            }
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Packs `data` as one LZ4 block of literals only, in a mozLz40 file.
    fn mozlz4_literals(data: &[u8]) -> Vec<u8> {
        let mut out = b"mozLz40\0".to_vec();
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        let n = data.len();
        if n < 15 {
            out.push((n as u8) << 4);
        } else {
            out.push(0xF0);
            let mut rest = n - 15;
            while rest >= 255 {
                out.push(255);
                rest -= 255;
            }
            out.push(rest as u8);
        }
        out.extend_from_slice(data);
        out
    }

    #[test]
    fn unpacks_lz4_with_copies() {
        // "abcabcabcabcX": 3 literals, then copy 9 bytes from 3 back, then "X"
        let mut f = b"mozLz40\0".to_vec();
        f.extend_from_slice(&13u32.to_le_bytes());
        f.extend_from_slice(&[0x35, b'a', b'b', b'c', 3, 0, 0x10, b'X']);
        assert_eq!(mozlz4(&f).unwrap(), b"abcabcabcabcX");
        assert!(mozlz4(b"mozLz40\0\x05\0\0\0\x00\x09\x00").is_err(), "copy before any data");
        assert!(mozlz4(b"plain").is_err());
    }

    #[test]
    fn reads_firefox_backups() {
        let json = r#"{"title":"","type":"text/x-moz-place-container","root":"placesRoot","children":[
          {"title":"menu","type":"text/x-moz-place-container","root":"bookmarksMenuFolder","children":[
            {"title":"Classes","type":"text/x-moz-place-container","children":[
              {"title":"Portal","type":"text/x-moz-place","uri":"https://portal.example.edu/"}]},
            {"title":"bad","type":"text/x-moz-place","uri":"javascript:alert(1)"}]},
          {"title":"toolbar","type":"text/x-moz-place-container","root":"toolbarFolder","children":[
            {"title":"YouTube","type":"text/x-moz-place","uri":"https://www.youtube.com/"}]}]}"#;
        let packed = mozlz4_literals(json.as_bytes());
        let list = parse_firefox_json(&String::from_utf8(mozlz4(&packed).unwrap()).unwrap()).unwrap();
        assert_eq!(list.len(), 2);
        assert_eq!(list[0], Bookmark { title: "Portal".into(), url: "https://portal.example.edu/".into(), folder: "Classes".into() });
        assert_eq!(list[1].folder, BAR);
    }

    const CHROME_JSON: &str = r#"{
      "checksum": "x",
      "roots": {
        "bookmark_bar": { "children": [
            { "type": "url", "name": "YT", "url": "https://www.youtube.com/" },
            { "type": "folder", "name": "Classes", "children": [
                { "type": "url", "name": "Sistem Akademik", "url": "https://portal.example.edu/" },
                { "type": "url", "name": "bookmarklet", "url": "javascript:void(0)" }
            ]}
        ], "name": "Bookmarks bar", "type": "folder" },
        "other": { "children": [ { "type": "url", "name": "Sejda", "url": "https://www.sejda.com/" } ], "type": "folder" },
        "synced": { "children": [], "type": "folder" }
      },
      "version": 1
    }"#;

    #[test]
    fn reads_chrome_json() {
        let b = parse_chrome_json(CHROME_JSON).unwrap();
        assert_eq!(b.len(), 3, "the javascript: bookmarklet is skipped");
        assert_eq!(b[0], Bookmark { title: "YT".into(), url: "https://www.youtube.com/".into(), folder: BAR.into() });
        assert_eq!(b[1].folder, "Bookmarks bar/Classes");
        assert_eq!(b[2].folder, "");
        assert!(parse_chrome_json("{}").is_err());
        assert!(parse_chrome_json("nope").is_err());
    }

    const CHROME_HTML: &str = r#"<!DOCTYPE NETSCAPE-Bookmark-file-1>
<!-- This is an automatically generated file. -->
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><H3 ADD_DATE="1" LAST_MODIFIED="2" PERSONAL_TOOLBAR_FOLDER="true">Bookmarks bar</H3>
    <DL><p>
        <DT><A HREF="https://www.example.com/" ADD_DATE="1" ICON="data:image/png;base64,AAA">Example</A>
        <DT><A HREF="https://tools.example.org/?a=1&amp;b=2">I &lt;3 tools &amp; more</A>
        <DT><H3 ADD_DATE="1">Work &amp; School</H3>
        <DL><p>
            <DT><A HREF="https://reports.example.com/">Reports</A>
            <DT><A HREF='https://chat.example.com/'>Team &#8211; chat</A>
        </DL><p>
        <DT><A HREF="https://messages.example.net/">Messages</A>
    </DL><p>
    <DT><A HREF="https://x.com/">x</A>
    <DT><A HREF="javascript:alert(1)">bad</A>
</DL><p>
"#;

    #[test]
    fn reads_exported_html() {
        let b = parse_html(CHROME_HTML);
        let titles: Vec<&str> = b.iter().map(|x| x.title.as_str()).collect();
        assert_eq!(titles, ["Example", "I <3 tools & more", "Reports", "Team – chat", "Messages", "x"]);
        assert_eq!(b[0].folder, BAR);
        assert_eq!(b[1].url, "https://tools.example.org/?a=1&b=2");
        assert_eq!(b[2].folder, "Bookmarks bar/Work & School");
        assert_eq!(b[4].folder, BAR, "back in the bar after the sub-folder closes");
        assert_eq!(b[5].folder, "", "outside the bar is Other bookmarks");
    }

    #[test]
    fn html_without_toolbar_flag_and_odd_markup() {
        let html = "<dl><dt><h3>Fun</h3><dl><dt><a href=https://a.example/>A</a></dl><dt><a href=\"https://b.example/\"><b>B</b></a></dl>";
        let b = parse_html(html);
        assert_eq!(b.len(), 2);
        assert_eq!(b[0].folder, "Fun");
        assert_eq!(b[1].title, "B");
        assert!(parse_html("").is_empty());
        assert!(parse_html("<a href=").is_empty());
    }

    #[test]
    fn add_merge_remove_and_bar() {
        let mut list = Bookmarks::default();
        assert!(list.add("YT", "https://www.youtube.com/", BAR));
        assert!(!list.add("YT again", "https://www.youtube.com/", ""), "no duplicates");
        assert!(!list.add("bad", "javascript:alert(1)", ""));
        let added = list.merge(parse_chrome_json(CHROME_JSON).unwrap());
        assert_eq!(added, 2);
        let (links, folders) = list.bar();
        assert_eq!(links.len(), 1);
        assert_eq!(folders, vec!["Classes".to_string()]);
        assert!(list.remove("https://www.youtube.com/"));
        assert!(!list.contains("https://www.youtube.com/"));
    }

    #[test]
    fn save_and_load() {
        let dir = std::env::temp_dir().join(format!("twb-bm-{}", std::process::id()));
        let file = dir.join("bookmarks.json");
        let mut list = Bookmarks::default();
        list.add("Ünïcode 🎬", "https://example.com/", BAR);
        list.save(&file).unwrap();
        assert_eq!(Bookmarks::load(&file), list);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn finds_browser_profiles() {
        let dir = std::env::temp_dir().join(format!("twb-bmfiles-{}", std::process::id()));
        let chrome = dir.join("Google/Chrome/User Data");
        for p in ["Default", "Profile 2", "System Profile"] {
            std::fs::create_dir_all(chrome.join(p)).unwrap();
            std::fs::write(chrome.join(p).join("Bookmarks"), CHROME_JSON).unwrap();
        }
        let brave = dir.join("BraveSoftware/Brave-Browser/User Data/Default");
        std::fs::create_dir_all(&brave).unwrap();
        std::fs::write(brave.join("Bookmarks"), CHROME_JSON).unwrap();
        let roaming = dir.join("Roaming");
        let opera = roaming.join("Opera Software/Opera Stable");
        std::fs::create_dir_all(&opera).unwrap();
        std::fs::write(opera.join("Bookmarks"), CHROME_JSON).unwrap();
        let ff = roaming.join("Mozilla/Firefox/Profiles/abc.default-release/bookmarkbackups");
        std::fs::create_dir_all(&ff).unwrap();
        let backup = r#"{"children":[{"root":"toolbarFolder","type":"text/x-moz-place-container","children":[{"type":"text/x-moz-place","title":"A","uri":"https://a.example/"}]}]}"#;
        std::fs::write(ff.join("bookmarks-2026-12-17.jsonlz4"), mozlz4_literals(backup.as_bytes())).unwrap();
        let found = browser_bookmark_files(&dir, &roaming);
        let names: Vec<&str> = found.iter().map(|f| f.0.as_str()).collect();
        assert_eq!(names, ["Chrome (Default)", "Chrome (Profile 2)", "Brave (Default)", "Opera", "Firefox (abc.default-release)"]);
        for (_, file, format) in &found {
            assert!(!read_browser_file(file, *format).unwrap().is_empty());
        }
        std::fs::remove_dir_all(dir).unwrap();
    }
}
