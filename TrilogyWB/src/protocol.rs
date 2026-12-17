//! Messages between the pages and the program.
//!
//! Every page can post a message, including any website, so who sent it decides what it may
//! ask for: the tab strip may drive tabs, TrilogyWB's own pages may change settings, and
//! websites may only ask which ad boxes to hide.

use serde::Deserialize;

use crate::config::Settings;
use crate::urlbar::{INTERNAL_ORIGIN, internal_page};

/// Who posted a message, judged by the address of the page that sent it.
#[derive(Debug, PartialEq, Eq)]
pub enum Sender {
    /// The tab strip and toolbar.
    Chrome,
    /// One of TrilogyWB's own pages: start, settings, bookmarks or downloads.
    Internal(&'static str),
    /// Any website.
    Web,
}

pub fn sender(source_url: &str) -> Sender {
    match internal_page(source_url) {
        Some("chrome") | Some("suggest") => Sender::Chrome,
        Some("start") | Some("") => Sender::Internal("start"),
        Some("settings") => Sender::Internal("settings"),
        Some("bookmarks") => Sender::Internal("bookmarks"),
        Some("downloads") => Sender::Internal("downloads"),
        Some("accounts") => Sender::Internal("accounts"),
        Some("history") => Sender::Internal("history"),
        Some(_) => Sender::Web,
        None => {
            debug_assert!(!source_url.starts_with(&format!("{INTERNAL_ORIGIN}/")));
            Sender::Web
        }
    }
}

/// From the tab strip and toolbar.
#[derive(Debug, Deserialize, PartialEq)]
#[serde(tag = "cmd", rename_all = "camelCase")]
pub enum ChromeMsg {
    Ready,
    NewTab,
    Close { id: u32 },
    Select { id: u32 },
    Mute { id: u32 },
    Move { id: u32, to: usize },
    Navigate { text: String },
    Back,
    Forward,
    Reload,
    Stop,
    Home,
    ToggleBookmark,
    ToggleAds,
    OpenSettings,
    OpenBookmarks,
    /// The downloads button: opens the Downloads page.
    OpenDownloads,
    /// The profile button: opens the Google accounts page.
    OpenProfiles,
    /// The history button: opens the History page.
    OpenHistory,
    /// The Tor button: opens a Tor window (in a Tor window: a new Tor identity).
    OpenTor,
    /// The private window button: opens a private window.
    OpenPrivate,
    /// A bookmark on the bar; `tab` opens it in a new tab (middle or Ctrl click).
    Open { url: String, #[serde(default)] tab: bool },
    /// Typing in the address box: `text` is what was typed, `full` the box's text (with a site
    /// name finished for it), `seq` counts the typing; `x`, `y` and `w` place the suggestions.
    Suggest {
        text: String,
        #[serde(default)]
        full: String,
        seq: u32,
        #[serde(default)]
        x: f64,
        #[serde(default)]
        y: f64,
        #[serde(default)]
        w: f64,
    },
    /// The arrow keys marked a suggestion (-1: none).
    SuggestSelect { index: i32 },
    /// The address box lost focus or was cleared.
    SuggestHide,
    /// A suggestion was clicked, or Enter pressed on a marked one.
    SuggestPick { index: usize },
    /// The suggestions page has loaded.
    SuggestReady,
}

/// From TrilogyWB's own pages.
#[derive(Debug, Deserialize)]
#[serde(tag = "cmd", rename_all = "camelCase")]
pub enum PageMsg {
    Hello,
    Open { url: String, #[serde(default)] tab: bool },
    Search { keyword: String, query: String },
    SaveSettings { settings: Settings },
    ImportBrowsers,
    ImportFile,
    RemoveBookmark { url: String },
    AddBookmark { title: String, url: String, #[serde(default)] folder: String },
    UpdateFilters,
    ClearHistory,
    ClearCache,
    /// "Clear browsing data", like Chrome's: a time range and what to clear.
    ClearData {
        #[serde(default)]
        range: String,
        #[serde(default)]
        history: bool,
        #[serde(default)]
        cookies: bool,
        #[serde(default)]
        cache: bool,
        #[serde(default)]
        passwords: bool,
        #[serde(default)]
        autofill: bool,
    },
    ScanExtensions,
    AddExtensions { ids: Vec<String> },
    RemoveExtension { id: String },
    Restart,
    TestDns,
    OpenProfile { name: String },
    AddProfile { name: String },
    RemoveProfile { name: String },
    /// Start page buttons: a Tor window, the official Tor Browser, a new Tor identity, bridges.
    OpenTor,
    OpenPrivate,
    /// Settings: tell Windows TrilogyWB is a browser and open the page to pick it as the default.
    MakeDefault,
    /// Settings: is TrilogyWB the default browser now?
    CheckDefault,
    OpenTorBrowser,
    NewTorIdentity,
    TorBridge { kind: String },
    /// Downloads page: open, show, pause, resume, cancel, retry or remove one download.
    DownloadAction { id: u32, action: String },
    /// Downloads page: take every finished download off the list.
    ClearDownloads,
    /// Downloads page: open the folder downloads go to.
    OpenDownloadsFolder,
    /// History page: the pages matching `text`, newest first, `limit` of them after `offset`.
    HistoryQuery {
        #[serde(default)]
        text: String,
        #[serde(default)]
        offset: usize,
        #[serde(default)]
        limit: usize,
    },
    /// History page: delete these pages from the history.
    RemoveVisits { ids: Vec<u64> },
}

/// From any website (the script TrilogyWB puts in pages).
#[derive(Debug, Deserialize, PartialEq)]
#[serde(tag = "cmd", rename_all = "camelCase")]
pub enum WebMsg {
    Cosmetic {
        #[serde(default)]
        classes: Vec<String>,
        #[serde(default)]
        ids: Vec<String>,
        #[serde(default)]
        first: bool,
    },
}

pub fn parse_chrome(body: &str) -> Option<ChromeMsg> {
    serde_json::from_str(body).ok()
}

pub fn parse_page(body: &str) -> Option<PageMsg> {
    serde_json::from_str(body).ok()
}

pub fn parse_web(body: &str) -> Option<WebMsg> {
    if body.len() > 512 * 1024 {
        return None;
    }
    serde_json::from_str(body).ok()
}

/// Wraps data for `window.twbReceive(...)` in a page. JSON is valid JavaScript, and
/// `serde_json` escapes everything that could end the script early.
pub fn to_page_call(func: &str, value: &serde_json::Value) -> String {
    let json = serde_json::to_string(value).unwrap_or_else(|_| "null".into());
    let json = json.replace('\u{2028}', "\\u2028").replace('\u{2029}', "\\u2029");
    format!("window.{func} && window.{func}({json});")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn senders_are_judged_by_exact_origin() {
        assert_eq!(sender("https://twbapp.localhost/chrome"), Sender::Chrome);
        assert_eq!(sender("https://twbapp.localhost/suggest"), Sender::Chrome);
        assert_eq!(sender("https://twbapp.localhost/settings#ads"), Sender::Internal("settings"));
        assert_eq!(sender("https://twbapp.localhost/"), Sender::Internal("start"));
        assert_eq!(sender("https://twbapp.localhost/downloads"), Sender::Internal("downloads"));
        assert_eq!(sender("https://twbapp.localhost/history"), Sender::Internal("history"));
        assert_eq!(sender("https://twbapp.localhost/ui/start.js"), Sender::Web);
        assert_eq!(sender("https://twbapp.localhost.evil.example/settings"), Sender::Web);
        assert_eq!(sender("http://twbapp.localhost/settings"), Sender::Web);
        assert_eq!(sender("https://www.youtube.com/"), Sender::Web);
    }

    #[test]
    fn chrome_messages() {
        assert_eq!(parse_chrome(r#"{"cmd":"close","id":3}"#), Some(ChromeMsg::Close { id: 3 }));
        assert_eq!(parse_chrome(r#"{"cmd":"navigate","text":"yt music"}"#), Some(ChromeMsg::Navigate { text: "yt music".into() }));
        assert_eq!(parse_chrome(r#"{"cmd":"open","url":"https://x.example/"}"#), Some(ChromeMsg::Open { url: "https://x.example/".into(), tab: false }));
        assert_eq!(parse_chrome(r#"{"cmd":"toggleAds"}"#), Some(ChromeMsg::ToggleAds));
        assert_eq!(parse_chrome(r#"{"cmd":"openTor"}"#), Some(ChromeMsg::OpenTor));
        assert_eq!(parse_chrome(r#"{"cmd":"openHistory"}"#), Some(ChromeMsg::OpenHistory));
        assert!(matches!(parse_page(r#"{"cmd":"historyQuery","text":"yt","offset":150}"#), Some(PageMsg::HistoryQuery { offset: 150, limit: 0, .. })));
        assert!(matches!(parse_page(r#"{"cmd":"removeVisits","ids":[3,4]}"#), Some(PageMsg::RemoveVisits { ref ids }) if ids == &[3, 4]));
        assert_eq!(
            parse_chrome(r#"{"cmd":"suggest","text":"y","full":"youtube.com","seq":4,"x":120,"y":80,"w":600}"#),
            Some(ChromeMsg::Suggest { text: "y".into(), full: "youtube.com".into(), seq: 4, x: 120.0, y: 80.0, w: 600.0 })
        );
        assert_eq!(parse_chrome(r#"{"cmd":"suggestPick","index":2}"#), Some(ChromeMsg::SuggestPick { index: 2 }));
        assert_eq!(parse_chrome(r#"{"cmd":"suggestSelect","index":-1}"#), Some(ChromeMsg::SuggestSelect { index: -1 }));
        assert!(matches!(parse_page(r#"{"cmd":"torBridge","kind":"obfs4"}"#), Some(PageMsg::TorBridge { .. })));
        assert_eq!(parse_chrome(r#"{"cmd":"rm -rf"}"#), None);
        assert_eq!(parse_chrome("not json"), None);
    }

    #[test]
    fn page_messages() {
        let s = serde_json::to_string(&serde_json::json!({"cmd": "saveSettings", "settings": {"adblock": false}})).unwrap();
        match parse_page(&s) {
            Some(PageMsg::SaveSettings { settings }) => {
                assert!(!settings.adblock);
                assert!(!settings.tiles.is_empty(), "missing fields take defaults");
            }
            other => panic!("{other:?}"),
        }
        assert!(matches!(parse_page(r#"{"cmd":"search","keyword":"yt","query":"x"}"#), Some(PageMsg::Search { .. })));
        assert!(matches!(parse_page(r#"{"cmd":"addExtensions","ids":["a"]}"#), Some(PageMsg::AddExtensions { .. })));
        assert!(matches!(parse_page(r#"{"cmd":"downloadAction","id":4,"action":"open"}"#), Some(PageMsg::DownloadAction { id: 4, .. })));
        assert_eq!(parse_chrome(r#"{"cmd":"openDownloads"}"#), Some(ChromeMsg::OpenDownloads));
    }

    #[test]
    fn web_messages_are_limited() {
        assert_eq!(
            parse_web(r#"{"cmd":"cosmetic","classes":["ad"],"first":true}"#),
            Some(WebMsg::Cosmetic { classes: vec!["ad".into()], ids: vec![], first: true })
        );
        assert_eq!(parse_web(r#"{"cmd":"saveSettings","settings":{}}"#), None, "websites can't change settings");
        assert_eq!(parse_web(&format!(r#"{{"cmd":"cosmetic","classes":["{}"]}}"#, "a".repeat(600_000))), None);
    }

    #[test]
    fn page_calls_are_safe_javascript() {
        let call = to_page_call("twbReceive", &serde_json::json!({"title": "</script><script>alert(1)</script>\u{2028}"}));
        assert!(call.starts_with("window.twbReceive && window.twbReceive({"));
        assert!(!call.contains('\u{2028}'));
        assert!(call.contains("</script>"), "inside a JS string this is harmless; it is never put in HTML");
    }
}
