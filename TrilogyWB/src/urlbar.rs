//! Turns what someone types in the address bar into a web address.
//!
//! `youtube.com` opens the site, `funny cats` searches with the default engine, and
//! `yt funny cats` searches with the quick search whose keyword is `yt`.

use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};

use crate::config::QuickSearch;

/// TrilogyWB's own pages (start page, settings, bookmarks) are served from here.
/// WebView2 only serves custom schemes as `https://<scheme>.<host>`, and `.localhost`
/// never resolves on the internet, so no real site can live at this address.
pub const INTERNAL_ORIGIN: &str = "https://twbapp.localhost";
/// The scheme people see and can type for those pages.
pub const DISPLAY_SCHEME: &str = "trilogy://";

/// Pages TrilogyWB serves itself.
pub const INTERNAL_PAGES: &[&str] = &["start", "settings", "bookmarks", "downloads", "accounts", "history"];

const QUERY: &AsciiSet = &NON_ALPHANUMERIC.remove(b'-').remove(b'_').remove(b'.').remove(b'~');

/// The address of one of TrilogyWB's own pages, e.g. `internal_url("settings")`.
pub fn internal_url(page: &str) -> String {
    format!("{INTERNAL_ORIGIN}/{page}")
}

pub fn start_url() -> String {
    internal_url("start")
}

/// `Some("settings")` for `https://twbapp.localhost/settings#ads`, `None` for any other site.
pub fn internal_page(url: &str) -> Option<&str> {
    let rest = url.strip_prefix(INTERNAL_ORIGIN)?;
    if rest.is_empty() {
        return Some("");
    }
    let rest = rest.strip_prefix('/')?; // rejects https://twbapp.localhost.evil.example
    let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    Some(&rest[..end])
}

/// What the address bar shows for a page: nothing on the start page, `trilogy://settings`
/// for the settings page, and the address itself for everything else.
pub fn display_url(url: &str) -> String {
    match internal_page(url) {
        Some("start") | Some("") => String::new(),
        Some(page) => {
            let tail = &url[INTERNAL_ORIGIN.len() + 1 + page.len()..];
            format!("{DISPLAY_SCHEME}{page}{tail}")
        }
        None if url == "about:blank" => String::new(),
        None => url.to_string(),
    }
}

/// Fills a quick search's address with the query, e.g. `...search?q={q}` with `funny cats`.
pub fn search_url(template: &str, query: &str) -> String {
    let encoded = utf8_percent_encode(query.trim(), QUERY).to_string();
    if template.contains("{q}") {
        template.replace("{q}", &encoded)
    } else {
        format!("{template}{encoded}")
    }
}

/// The address to open for what was typed, or `None` when nothing was typed.
///
/// `searches` are the quick searches, and `default_keyword` names the one used for plain text.
pub fn resolve(input: &str, searches: &[QuickSearch], default_keyword: &str) -> Option<String> {
    let text = input.trim();
    if text.is_empty() {
        return None;
    }
    let lower = text.to_ascii_lowercase();

    if let Some(page) = lower.strip_prefix(DISPLAY_SCHEME) {
        let name_end = page.find(['/', '?', '#']).unwrap_or(page.len());
        let name = &page[..name_end];
        if INTERNAL_PAGES.contains(&name) {
            let tail = &text[DISPLAY_SCHEME.len() + name_end..];
            return Some(format!("{}{}", internal_url(name), tail));
        }
        return Some(start_url());
    }
    if lower == "about:blank" {
        return Some("about:blank".into());
    }
    if let Some(path) = windows_path(text) {
        return Some(path);
    }
    if let Some(scheme_end) = lower.find("://") {
        let scheme = &lower[..scheme_end];
        if matches!(scheme, "http" | "https" | "file") && !text.contains(char::is_whitespace) {
            return Some(text.to_string());
        }
    }

    // `yt funny cats` searches YouTube.
    if let Some((first, rest)) = text.split_once(char::is_whitespace)
        && let Some(s) = searches.iter().find(|s| !s.keyword.is_empty() && s.keyword.eq_ignore_ascii_case(first))
            && !rest.trim().is_empty() {
                return Some(search_url(&s.url, rest));
            }

    if !text.contains(char::is_whitespace)
        && let Some(url) = as_web_address(text) {
            return Some(url);
        }

    let engine = searches
        .iter()
        .find(|s| s.keyword.eq_ignore_ascii_case(default_keyword))
        .or_else(|| searches.first());
    Some(match engine {
        Some(s) => search_url(&s.url, text),
        None => search_url("https://www.google.com/search?q={q}", text),
    })
}

/// Whether the address bar would open `text` as a web address rather than search for it.
pub fn looks_like_address(text: &str) -> bool {
    let t = text.trim();
    if t.is_empty() || t.contains(char::is_whitespace) {
        return false;
    }
    let lower = t.to_ascii_lowercase();
    lower.starts_with("http://") || lower.starts_with("https://") || as_web_address(t).is_some()
}

/// `C:\Videos\film.mp4` becomes `file:///C:/Videos/film.mp4`.
fn windows_path(text: &str) -> Option<String> {
    let b = text.as_bytes();
    if b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'\\' || b[2] == b'/') {
        let path = text.replace('\\', "/");
        let encoded: String = path
            .chars()
            .map(|c| match c {
                ' ' => "%20".to_string(),
                '#' => "%23".to_string(),
                '%' => "%25".to_string(),
                c => c.to_string(),
            })
            .collect();
        return Some(format!("file:///{encoded}"));
    }
    None
}

/// `youtube.com/watch?v=1` becomes `https://youtube.com/watch?v=1`, `localhost:8080` becomes
/// `http://localhost:8080`. Anything that doesn't look like a host name gives `None`.
fn as_web_address(text: &str) -> Option<String> {
    let end = text.find(['/', '?', '#']).unwrap_or(text.len());
    let host_port = &text[..end];
    let (host, port) = match host_port.rsplit_once(':') {
        Some((h, p)) if !h.contains(']') || h.ends_with(']') => {
            if p.is_empty() || !p.bytes().all(|c| c.is_ascii_digit()) || p.len() > 5 {
                return None;
            }
            (h, Some(p))
        }
        _ => (host_port, None),
    };
    let _ = port;
    let host_l = host.to_ascii_lowercase();
    let local = host_l == "localhost" || host_l.ends_with(".localhost") || is_ipv4(&host_l) || host_l.starts_with('[');
    if local {
        if host_l.starts_with('[') && !host_l.ends_with(']') {
            return None;
        }
        return Some(format!("http://{text}"));
    }
    if !host_l.contains('.') || host_l.starts_with('.') || host_l.ends_with('.') {
        return None;
    }
    let labels: Vec<&str> = host_l.split('.').collect();
    for label in &labels {
        if label.is_empty() || label.starts_with('-') || label.ends_with('-') {
            return None;
        }
        if !label.chars().all(|c| c.is_alphanumeric() || c == '-') {
            return None;
        }
    }
    let tld = labels.last()?;
    let tld_ok = (tld.len() >= 2 && tld.chars().all(|c| c.is_alphabetic())) || tld.starts_with("xn--");
    if !tld_ok {
        return None;
    }
    Some(format!("https://{text}"))
}

fn is_ipv4(s: &str) -> bool {
    let parts: Vec<&str> = s.split('.').collect();
    parts.len() == 4
        && parts
            .iter()
            .all(|p| !p.is_empty() && p.len() <= 3 && p.bytes().all(|c| c.is_ascii_digit()) && p.parse::<u16>().is_ok_and(|n| n <= 255))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tells_addresses_from_searches() {
        assert!(looks_like_address("youtube.com"));
        assert!(looks_like_address("https://x.example/a"));
        assert!(looks_like_address("localhost:8080"));
        assert!(!looks_like_address("y"));
        assert!(!looks_like_address("relaxing music"));
        assert!(!looks_like_address("youtube.com music"));
    }
    use crate::config::Settings;

    fn go(input: &str) -> String {
        let s = Settings::default();
        resolve(input, &s.searches, &s.search_engine).unwrap()
    }

    #[test]
    fn empty_input_goes_nowhere() {
        let s = Settings::default();
        assert_eq!(resolve("   ", &s.searches, "g"), None);
    }

    #[test]
    fn host_names_open_over_https() {
        assert_eq!(go("youtube.com"), "https://youtube.com");
        assert_eq!(go("www.example.com/home"), "https://www.example.com/home");
        assert_eq!(go("en.wikipedia.org/wiki/Rust?x=1#y"), "https://en.wikipedia.org/wiki/Rust?x=1#y");
        assert_eq!(go("contoh.co.id"), "https://contoh.co.id");
        assert_eq!(go("xn--80ak6aa92e.com"), "https://xn--80ak6aa92e.com");
    }

    #[test]
    fn full_addresses_are_kept() {
        assert_eq!(go("http://example.com/a b"), search_url("https://www.google.com/search?q={q}", "http://example.com/a b"));
        assert_eq!(go("HTTPS://Example.com/Path"), "HTTPS://Example.com/Path");
        assert_eq!(go("file:///C:/video.mp4"), "file:///C:/video.mp4");
    }

    #[test]
    fn local_addresses_use_http() {
        assert_eq!(go("localhost:3000"), "http://localhost:3000");
        assert_eq!(go("192.168.1.1"), "http://192.168.1.1");
        assert_eq!(go("127.0.0.1:8080/admin"), "http://127.0.0.1:8080/admin");
    }

    #[test]
    fn plain_words_are_searched() {
        assert_eq!(go("funny cats"), "https://www.google.com/search?q=funny%20cats");
        assert_eq!(go("example"), "https://www.google.com/search?q=example");
        assert_eq!(go("1.5"), "https://www.google.com/search?q=1.5");
        assert_eq!(go("c++ & rust?"), "https://www.google.com/search?q=c%2B%2B%20%26%20rust%3F");
        assert_eq!(go("javascript:alert(1)"), "https://www.google.com/search?q=javascript%3Aalert%281%29");
        assert_eq!(go("bad..name"), "https://www.google.com/search?q=bad..name");
    }

    #[test]
    fn keywords_pick_the_quick_search() {
        assert_eq!(go("yt relaxing music"), "https://www.youtube.com/results?search_query=relaxing%20music");
        assert_eq!(go("YT music"), "https://www.youtube.com/results?search_query=music");
        assert_eq!(go("w Rust"), "https://en.wikipedia.org/w/index.php?search=Rust");
        // a keyword alone is just a word
        assert_eq!(go("yt"), "https://www.google.com/search?q=yt");
    }

    #[test]
    fn default_engine_can_change() {
        let s = Settings::default();
        assert_eq!(
            resolve("cats", &s.searches, "yt").unwrap(),
            "https://www.youtube.com/results?search_query=cats"
        );
        // an unknown keyword falls back to the first engine
        assert_eq!(resolve("cats", &s.searches, "nope").unwrap(), "https://www.google.com/search?q=cats");
        assert_eq!(resolve("cats", &[], "g").unwrap(), "https://www.google.com/search?q=cats");
    }

    #[test]
    fn windows_paths_become_file_addresses() {
        assert_eq!(go(r"C:\Users\User\Videos\my film.mp4"), "file:///C:/Users/User/Videos/my%20film.mp4");
    }

    #[test]
    fn internal_pages_round_trip() {
        assert_eq!(go("trilogy://settings"), "https://twbapp.localhost/settings");
        assert_eq!(go("trilogy://settings#ads"), "https://twbapp.localhost/settings#ads");
        assert_eq!(go("TRILOGY://bookmarks"), "https://twbapp.localhost/bookmarks");
        assert_eq!(go("trilogy://whatever"), "https://twbapp.localhost/start");
        assert_eq!(display_url("https://twbapp.localhost/start"), "");
        assert_eq!(display_url("https://twbapp.localhost/settings#ads"), "trilogy://settings#ads");
        assert_eq!(display_url("https://www.youtube.com/"), "https://www.youtube.com/");
        assert_eq!(display_url("about:blank"), "");
    }

    #[test]
    fn internal_page_needs_the_exact_origin() {
        assert_eq!(internal_page("https://twbapp.localhost/settings?x"), Some("settings"));
        assert_eq!(internal_page("https://twbapp.localhost"), Some(""));
        assert_eq!(internal_page("https://twbapp.localhost.evil.example/settings"), None);
        assert_eq!(internal_page("https://twbapp.localhostx/settings"), None);
        assert_eq!(internal_page("http://twbapp.localhost/settings"), None);
        assert_eq!(internal_page("https://youtube.com/"), None);
    }
}
