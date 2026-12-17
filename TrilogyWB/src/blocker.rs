//! The built-in ad blocker. It uses Brave's filter engine (`adblock` crate) with the same
//! lists uBlock Origin and Adblock Plus use, downloaded to the data folder and refreshed
//! every few days. A small built-in list works before the first download.

use std::collections::HashSet;
use std::path::Path;
use std::time::{Duration, SystemTime};

use adblock::Engine;
use adblock::lists::{FilterSet, ParseOptions};
use adblock::request::Request;

pub const BUILTIN_LIST: &str = include_str!("../filters/builtin.txt");

/// Lists are downloaded again when they are older than this.
pub const REFRESH_AFTER: Duration = Duration::from_secs(4 * 24 * 60 * 60);

/// A filter list TrilogyWB downloads.
pub struct ListSource {
    pub name: &'static str,
    /// File name in the filters folder.
    pub file: &'static str,
    /// Official address first, then an official mirror.
    pub urls: &'static [&'static str],
}

pub const SOURCES: &[ListSource] = &[
    ListSource {
        name: "EasyList",
        file: "easylist.txt",
        urls: &["https://easylist.to/easylist/easylist.txt", "https://easylist-downloads.adblockplus.org/easylist.txt"],
    },
    ListSource {
        name: "EasyPrivacy",
        file: "easyprivacy.txt",
        urls: &["https://easylist.to/easylist/easyprivacy.txt", "https://easylist-downloads.adblockplus.org/easyprivacy.txt"],
    },
    ListSource {
        name: "uBlock filters",
        file: "ublock-filters.txt",
        urls: &[
            "https://ublockorigin.github.io/uAssets/filters/filters.txt",
            "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/filters.txt",
        ],
    },
    ListSource {
        name: "ABPindo (Indonesian sites)",
        file: "abpindo.txt",
        urls: &["https://raw.githubusercontent.com/ABPindo/indonesianadblockrules/master/subscriptions/abpindo.txt"],
    },
    ListSource {
        name: "Peter Lowe's ad server list",
        file: "peterlowe.txt",
        urls: &["https://pgl.yoyo.org/adservers/serverlist.php?hostformat=adblockplus&showintro=0&mimetype=plaintext"],
    },
];

/// Does a download look like a filter list, and not an error page?
pub fn looks_like_list(text: &str) -> bool {
    let head: String = text.chars().take(2000).collect::<String>().to_ascii_lowercase();
    text.len() > 200 && !head.contains("<html") && !head.contains("<!doctype") && (head.starts_with("[adblock") || head.contains("\n!") || head.starts_with('!') || head.contains("||"))
}

/// How many rules a list holds (comments and blank lines don't count).
pub fn count_rules(text: &str) -> usize {
    text.lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('!') && !l.starts_with('['))
        .count()
}

/// Lowercase host name of a web address, without `www.` kept or removed.
pub fn host_of(url: &str) -> Option<String> {
    let rest = url.split_once("://")?.1;
    let authority = rest.split(['/', '?', '#']).next()?;
    let authority = authority.rsplit_once('@').map(|(_, h)| h).unwrap_or(authority);
    let host = if authority.starts_with('[') {
        authority.split(']').next().map(|h| format!("{h}]"))?
    } else {
        authority.split(':').next()?.to_string()
    };
    let host = host.trim_end_matches('.').to_ascii_lowercase();
    if host.is_empty() { None } else { Some(host) }
}

pub struct Blocker {
    engine: Engine,
    rules: usize,
    enabled: bool,
    allowed: Vec<String>,
}

impl Blocker {
    /// An engine from the given list texts.
    pub fn from_lists(lists: &[&str]) -> Blocker {
        let mut set = FilterSet::new(false);
        let mut rules = 0;
        for text in lists {
            set.add_filter_list(text.to_string(), ParseOptions::default());
            rules += count_rules(text);
        }
        Blocker { engine: Engine::new_with_filter_set(set), rules, enabled: true, allowed: Vec::new() }
    }

    /// Only the built-in list.
    pub fn builtin() -> Blocker {
        Blocker::from_lists(&[BUILTIN_LIST])
    }

    pub fn rules(&self) -> usize {
        self.rules
    }

    pub fn enabled(&self) -> bool {
        self.enabled
    }

    /// Turns blocking on or off, and sets the sites where ads are allowed.
    pub fn set_policy(&mut self, enabled: bool, allowed_sites: &[String]) {
        self.enabled = enabled;
        self.allowed = allowed_sites.iter().map(|h| h.trim_start_matches("www.").to_ascii_lowercase()).collect();
    }

    /// Takes over the policy of the blocker this one replaces.
    pub fn with_policy_of(mut self, other: &Blocker) -> Blocker {
        self.enabled = other.enabled;
        self.allowed = other.allowed.clone();
        self
    }

    /// Are ads allowed on this page, because blocking is off or the site is on the allow list?
    pub fn page_allowed(&self, page_url: &str) -> bool {
        if !self.enabled {
            return true;
        }
        let Some(host) = host_of(page_url) else { return false };
        self.allowed.iter().any(|a| host == *a || host.ends_with(&format!(".{a}")))
    }

    /// Should a request from `page_url` for `url` be blocked?
    /// `request_type` is a filter list type: `script`, `image`, `xhr`, `subdocument`, `media`, ...
    pub fn should_block(&self, url: &str, page_url: &str, request_type: &str) -> bool {
        if !(url.starts_with("http://") || url.starts_with("https://") || url.starts_with("ws://") || url.starts_with("wss://")) {
            return false;
        }
        if url.starts_with(crate::urlbar::INTERNAL_ORIGIN) {
            return false;
        }
        let source = if page_url.starts_with("http") { page_url } else { url };
        if self.page_allowed(source) {
            return false;
        }
        match Request::new(url, source, request_type, "GET") {
            Ok(req) => self.engine.check_network_request(&req).should_block(),
            Err(_) => false,
        }
    }

    /// CSS that hides ad boxes on a page. `classes` and `ids` are the ones found on the page
    /// so far; `with_site_rules` adds the rules written for this site (send them once per page).
    pub fn cosmetic_css(&self, page_url: &str, classes: &[String], ids: &[String], with_site_rules: bool) -> String {
        if self.page_allowed(page_url) || !page_url.starts_with("http") || page_url.starts_with(crate::urlbar::INTERNAL_ORIGIN) {
            return String::new();
        }
        let res = self.engine.url_cosmetic_resources(page_url);
        let mut selectors: Vec<String> = Vec::new();
        if with_site_rules {
            selectors.extend(res.hide_selectors);
        }
        if !res.generichide && (!classes.is_empty() || !ids.is_empty()) {
            let classes: Vec<&str> = classes.iter().map(String::as_str).take(5000).collect();
            let ids: Vec<&str> = ids.iter().map(String::as_str).take(5000).collect();
            selectors.extend(self.engine.hidden_class_id_selectors(classes, ids, &res.exceptions));
        }
        let mut seen = HashSet::new();
        let mut css = String::new();
        for sel in selectors {
            // a selector can't close the rule or the style element it lands in
            if sel.contains(['{', '}']) || sel.contains("</") || sel.len() > 2000 || !seen.insert(sel.clone()) {
                continue;
            }
            css.push_str(&sel);
            css.push_str("{display:none!important}\n");
        }
        css
    }
}

/// The lists saved in the filters folder, read back. Files that aren't filter lists are skipped.
pub fn cached_lists(dir: &Path) -> Vec<String> {
    SOURCES
        .iter()
        .filter_map(|s| std::fs::read_to_string(dir.join(s.file)).ok())
        .filter(|text| looks_like_list(text))
        .collect()
}

/// When the lists were last downloaded: the oldest saved list, or `None` if one is missing.
pub fn lists_updated(dir: &Path) -> Option<SystemTime> {
    SOURCES
        .iter()
        .map(|s| std::fs::metadata(dir.join(s.file)).and_then(|m| m.modified()).ok())
        .collect::<Option<Vec<_>>>()?
        .into_iter()
        .min()
}

/// Whether the lists should be downloaded again.
pub fn needs_refresh(dir: &Path, now: SystemTime) -> bool {
    match lists_updated(dir) {
        Some(t) => now.duration_since(t).map(|age| age > REFRESH_AFTER).unwrap_or(false),
        None => true,
    }
}

/// Downloads every list with `download(url, file)`, trying each address in turn. A list is
/// only replaced when the new file really is a filter list. Returns how many lists worked.
pub fn refresh_lists(dir: &Path, download: impl Fn(&str, &Path) -> bool) -> usize {
    let _ = std::fs::create_dir_all(dir);
    let mut ok = 0;
    for source in SOURCES {
        let tmp = dir.join(format!("{}.download", source.file));
        let got = source.urls.iter().any(|url| {
            let _ = std::fs::remove_file(&tmp);
            download(url, &tmp)
                && std::fs::read_to_string(&tmp).map(|t| looks_like_list(&t)).unwrap_or(false)
        });
        if got && std::fs::rename(&tmp, dir.join(source.file)).is_ok() {
            ok += 1;
        } else {
            let _ = std::fs::remove_file(&tmp);
        }
    }
    ok
}


#[cfg(test)]
mod tests {
    use super::*;

    const PAGE: &str = "https://news.example.com/article";

    #[test]
    fn builtin_list_blocks_ad_networks_but_not_pages() {
        let b = Blocker::builtin();
        assert!(b.rules() > 50);
        assert!(b.should_block("https://securepubads.g.doubleclick.net/tag/js/gpt.js", PAGE, "script"));
        assert!(b.should_block("https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js", PAGE, "script"));
        assert!(b.should_block("https://www.youtube.com/api/stats/ads?ver=2", "https://www.youtube.com/watch?v=1", "xhr"));
        assert!(!b.should_block("https://www.youtube.com/watch?v=1", "https://www.youtube.com/", "document"));
        assert!(!b.should_block("https://rr1---sn-abc.googlevideo.com/videoplayback?id=1", "https://www.youtube.com/watch?v=1", "media"));
        assert!(!b.should_block("https://news.example.com/style.css", PAGE, "stylesheet"));
        // analytics only counts when another site loads it
        assert!(b.should_block("https://www.google-analytics.com/analytics.js", PAGE, "script"));
    }

    #[test]
    fn non_web_and_internal_addresses_pass() {
        let b = Blocker::builtin();
        assert!(!b.should_block("data:image/png;base64,AAAA", PAGE, "image"));
        assert!(!b.should_block("https://twbapp.localhost/start", "https://twbapp.localhost/start", "document"));
        assert!(!b.should_block("blob:https://x/1", PAGE, "media"));
    }

    #[test]
    fn allow_list_and_switch() {
        let mut b = Blocker::builtin();
        let ad = "https://securepubads.g.doubleclick.net/tag/js/gpt.js";
        b.set_policy(true, &["www.Example.com".into()]);
        assert!(!b.should_block(ad, PAGE, "script"), "sub-domains of an allowed site are allowed too");
        assert!(b.should_block(ad, "https://notexample.com/", "script"));
        b.set_policy(false, &[]);
        assert!(!b.should_block(ad, PAGE, "script"));
        assert!(b.page_allowed(PAGE));
        let fresh = Blocker::builtin().with_policy_of(&b);
        assert!(!fresh.enabled());
    }

    #[test]
    fn exceptions_in_lists_win() {
        let b = Blocker::from_lists(&["||ads.example.net^\n@@||ads.example.net/allowed.js$script"]);
        assert!(b.should_block("https://ads.example.net/x.js", PAGE, "script"));
        assert!(!b.should_block("https://ads.example.net/allowed.js", PAGE, "script"));
        assert_eq!(b.rules(), 2);
    }

    #[test]
    fn cosmetic_css_for_generic_and_site_rules() {
        let b = Blocker::from_lists(&["##.ad-banner\n##div#sponsor\nnews.example.com##.paid-box\n||x.example^"]);
        let css = b.cosmetic_css(PAGE, &["ad-banner".into(), "content".into()], &["sponsor".into()], true);
        assert!(css.contains(".ad-banner{display:none!important}"), "{css}");
        assert!(css.contains("div#sponsor{display:none!important}"), "{css}");
        assert!(css.contains(".paid-box{display:none!important}"), "{css}");
        assert!(!css.contains("content"));
        let later = b.cosmetic_css(PAGE, &["ad-banner".into()], &[], false);
        assert!(!later.contains("paid-box"), "site rules are sent once");
        assert!(b.cosmetic_css("https://twbapp.localhost/start", &["ad-banner".into()], &[], true).is_empty());
        let mut off = Blocker::from_lists(&["##.ad-banner"]);
        off.set_policy(false, &[]);
        assert!(off.cosmetic_css(PAGE, &["ad-banner".into()], &[], true).is_empty());
    }

    #[test]
    fn hostile_selectors_are_dropped() {
        let b = Blocker::from_lists(&["example.com##div}body{display:none"]);
        let css = b.cosmetic_css("https://example.com/", &[], &[], true);
        assert!(!css.contains("body{"), "{css}");
    }

    #[test]
    fn host_names() {
        assert_eq!(host_of("https://www.YouTube.com/watch?v=1").as_deref(), Some("www.youtube.com"));
        assert_eq!(host_of("http://user:pw@example.com:8080/x").as_deref(), Some("example.com"));
        assert_eq!(host_of("http://[::1]:3000/").as_deref(), Some("[::1]"));
        assert_eq!(host_of("about:blank"), None);
        assert_eq!(host_of("https:///nohost"), None);
    }

    #[test]
    fn list_checks() {
        assert!(looks_like_list(&format!("[Adblock Plus 2.0]\n! Title: EasyList\n{}", "||ads.example^\n".repeat(30))));
        assert!(!looks_like_list("<!DOCTYPE html><html><body>Rate limited</body></html>"));
        assert!(!looks_like_list("short"));
        assert_eq!(count_rules("[Adblock]\n! c\n\n||a^\n##.b\n"), 2);
    }

    /// Run with `TWB_REAL_LIST=path/to/list.txt cargo test --release -- --ignored real_list`
    /// to check a full downloaded list parses and how long building takes.
    #[test]
    #[ignore]
    fn real_list() {
        let path = std::env::var("TWB_REAL_LIST").expect("set TWB_REAL_LIST");
        let texts: Vec<String> = path.split(',').map(|p| std::fs::read_to_string(p).unwrap()).collect();
        let refs: Vec<&str> = texts.iter().map(String::as_str).collect();
        let t = std::time::Instant::now();
        let b = Blocker::from_lists(&refs);
        eprintln!("{} rules in {:?}", b.rules(), t.elapsed());
        let t = std::time::Instant::now();
        for _ in 0..10_000 {
            b.should_block("https://cdn.example.org/assets/app.js?v=12345", "https://www.example.org/", "script");
        }
        eprintln!("10k checks in {:?}", t.elapsed());
        assert!(b.rules() > 1000);
    }

    #[test]
    fn refreshes_only_with_real_lists() {
        let dir = std::env::temp_dir().join(format!("twb-filters-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        assert!(needs_refresh(&dir, SystemTime::now()));
        // a server that answers with a web page instead of a list changes nothing
        let ok = refresh_lists(&dir, |_, file| std::fs::write(file, "<!doctype html><html>blocked</html>".repeat(20)).is_ok());
        assert_eq!(ok, 0);
        assert!(cached_lists(&dir).is_empty());
        // the second address works for every list
        let ok = refresh_lists(&dir, |url, file| {
            !url.contains("easylist.to") && std::fs::write(file, format!("[Adblock Plus 2.0]\n! {url}\n||ads.example^\n{}", "||x.example^\n".repeat(30))).is_ok()
        });
        assert_eq!(ok, SOURCES.len());
        assert_eq!(cached_lists(&dir).len(), SOURCES.len());
        assert!(!needs_refresh(&dir, SystemTime::now()));
        assert!(needs_refresh(&dir, SystemTime::now() + REFRESH_AFTER + Duration::from_secs(60)));
        let blocker = Blocker::from_lists(&cached_lists(&dir).iter().map(String::as_str).collect::<Vec<_>>());
        assert!(blocker.should_block("https://ads.example/a.js", "https://news.example/", "script"));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
