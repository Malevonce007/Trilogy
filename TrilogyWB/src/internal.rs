//! TrilogyWB's own pages (start page, settings, bookmarks, and the tab strip and toolbar),
//! built into the program and served at `https://twbapp.localhost/...`.

/// Security policy for every internal page: only TrilogyWB's own scripts run, nothing is
/// framed, and pictures (site icons) may come from the web.
pub const CSP: &str = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: http: data:; connect-src 'none'; frame-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'";

/// The script put in every web page: ad-box hiding and YouTube ad skipping.
pub const PAGE_SCRIPT: &str = include_str!("../ui/page.js");

/// The script put in every web page of a normal window: goes back to where a video and the page
/// were after a refresh, a sleeping tab waking up, or a restart.
pub const RESUME_SCRIPT: &str = include_str!("../ui/resume.js");

/// The page shown in the strip at the top of the window.
pub const CHROME_PAGE: &str = "chrome";

struct Asset {
    path: &'static str,
    mime: &'static str,
    body: &'static [u8],
}

macro_rules! asset {
    ($path:literal, $mime:expr, $file:literal) => {
        Asset { path: $path, mime: $mime, body: include_bytes!($file) }
    };
}

const HTML: &str = "text/html; charset=utf-8";
const JS: &str = "text/javascript; charset=utf-8";
const CSS: &str = "text/css; charset=utf-8";

static ASSETS: &[Asset] = &[
    asset!("chrome", HTML, "../ui/chrome.html"),
    asset!("start", HTML, "../ui/start.html"),
    asset!("settings", HTML, "../ui/settings.html"),
    asset!("bookmarks", HTML, "../ui/bookmarks.html"),
    asset!("downloads", HTML, "../ui/downloads.html"),
    asset!("accounts", HTML, "../ui/accounts.html"),
    asset!("history", HTML, "../ui/history.html"),
    asset!("suggest", HTML, "../ui/suggest.html"),
    asset!("ui/common.css", CSS, "../ui/common.css"),
    asset!("ui/chrome.css", CSS, "../ui/chrome.css"),
    asset!("ui/pages.css", CSS, "../ui/pages.css"),
    asset!("ui/suggest.css", CSS, "../ui/suggest.css"),
    asset!("ui/chrome.js", JS, "../ui/chrome.js"),
    asset!("ui/page-common.js", JS, "../ui/page-common.js"),
    asset!("ui/start.js", JS, "../ui/start.js"),
    asset!("ui/settings.js", JS, "../ui/settings.js"),
    asset!("ui/bookmarks.js", JS, "../ui/bookmarks.js"),
    asset!("ui/downloads.js", JS, "../ui/downloads.js"),
    asset!("ui/accounts.js", JS, "../ui/accounts.js"),
    asset!("ui/history.js", JS, "../ui/history.js"),
    asset!("ui/suggest.js", JS, "../ui/suggest.js"),
    asset!("ui/emblem.png", "image/png", "../assets/emblem.png"),
    asset!("favicon.ico", "image/png", "../assets/icon.png"),
];

/// The file for a request path like `/settings?x#y`, with its content type.
pub fn serve(path: &str) -> Option<(&'static str, &'static [u8])> {
    let path = path.split(['?', '#']).next().unwrap_or("");
    let path = path.trim_start_matches('/');
    let path = if path.is_empty() { "start" } else { path };
    ASSETS.iter().find(|a| a.path == path).map(|a| (a.mime, a.body))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn serves_pages_and_files() {
        assert_eq!(serve("/").unwrap().0, HTML);
        assert_eq!(serve("/settings#ads").unwrap().0, HTML);
        assert_eq!(serve("/ui/chrome.js?v=1").unwrap().0, JS);
        assert!(serve("/../Cargo.toml").is_none());
        assert!(serve("/nope").is_none());
    }

    #[test]
    fn pages_only_use_their_own_scripts() {
        for page in ["chrome", "start", "settings", "bookmarks", "downloads", "accounts", "suggest", "history"] {
            let html = std::str::from_utf8(serve(page).unwrap().1).unwrap();
            assert!(!html.contains("<script>"), "{page} has an inline script, which the policy blocks");
            assert!(!html.contains("onclick="), "{page} has an inline handler, which the policy blocks");
            for src in html.split("src=\"").skip(1) {
                let src = src.split('"').next().unwrap();
                assert!(serve(src).is_some(), "{page} loads {src}, which isn't served");
            }
            for href in html.split("href=\"").skip(1) {
                let href = href.split('"').next().unwrap();
                if href.ends_with(".css") {
                    assert!(serve(href).is_some(), "{page} loads {href}, which isn't served");
                }
            }
        }
    }
}
