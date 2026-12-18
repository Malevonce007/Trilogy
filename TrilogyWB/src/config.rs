//! Settings, the start page's shortcut tiles and quick searches, and the open tabs saved
//! between runs. Everything is plain JSON in the data folder.

use std::path::Path;

use serde::{Deserialize, Serialize};

/// A shortcut tile on the start page.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Tile {
    pub name: String,
    pub url: String,
}

/// A one-press search: a button on the start page, and a keyword in the address bar
/// (`yt relaxing music`). `url` holds `{q}` where the search words go.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct QuickSearch {
    pub name: String,
    pub keyword: String,
    pub url: String,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    /// Keyword of the quick search used for plain words in the address bar.
    pub search_engine: String,
    pub tiles: Vec<Tile>,
    pub searches: Vec<QuickSearch>,
    /// Blocks ads and trackers.
    pub adblock: bool,
    /// Sites (host names) where ads are allowed, because blocking broke them.
    pub ads_allowed_on: Vec<String>,
    /// Reopens the tabs from last time.
    pub restore_tabs: bool,
    /// The user asked to make TrilogyWB the default browser, so it keeps Windows' record of it current.
    pub default_browser: bool,
    pub show_bookmarks_bar: bool,
    /// Lets tabs in the background use less memory.
    pub save_memory: bool,
    /// With Memory Saver on, how many minutes a background tab keeps its page before it is
    /// closed (it reloads when clicked). One of [`TAB_SLEEP_CHOICES`].
    pub tab_sleep_minutes: u32,
    /// Loads the extensions in the extensions folder (WebView2 extension support is limited).
    pub extensions: bool,
    /// Secure DNS (DNS over HTTPS). Always Cloudflare (1.1.1.1); kept so older settings files
    /// still load.
    pub dns: String,
    /// Not used any more (always empty); kept so older settings files still load.
    pub dns_custom: String,
    /// Gets past internet provider blocks: secure DNS and the first message of each connection
    /// sent in pieces (see `relay`). Always on.
    pub unblock: bool,
    /// A proxy to send everything through, like `socks5://127.0.0.1:1080` from a VPN app.
    /// Empty for none.
    pub proxy: String,
    /// Microsoft Defender SmartScreen warnings about dangerous and fake sites.
    pub safe_browsing: bool,
    /// Asks the search engine for search suggestions while typing in the address bar (never in
    /// a private or Tor window). Matching sites from history, bookmarks and shortcuts are
    /// suggested either way.
    pub live_suggestions: bool,
    /// The colours of TrilogyWB's own look (one of [`THEMES`]).
    pub theme: String,
    /// How downloads are made: `chrome` (the browser's own downloader), `fast` (several
    /// connections at once, and going on after a restart) or `idm` (Internet Download Manager).
    pub download_with: String,
}

/// The colour themes: (name used in settings, name shown).
pub const THEMES: &[(&str, &str)] = &[
    ("aurora", "Violet"),
    ("sunset", "Orange"),
    ("ocean", "Blue"),
    ("forest", "Green"),
    ("candy", "Pink"),
    ("mono", "Grey"),
];

/// How long a background tab may keep its page, in minutes: (minutes, name shown).
pub const TAB_SLEEP_CHOICES: &[(u32, &str)] = &[(2, "2 minutes"), (15, "15 minutes"), (60, "1 hour"), (240, "4 hours"), (600, "10 hours")];

/// The Memory Saver timer a new or older settings file starts with: 10 hours.
pub const DEFAULT_TAB_SLEEP_MINUTES: u32 = 600;

/// How many background tabs may keep their page at once. With the shortest timer only the 2
/// looked at last do, to save the most memory; with a longer one up to 10 do, so tabs you come
/// back to stay loaded, while dozens of open tabs still can't fill up the memory.
pub fn live_background_tabs(tab_sleep_minutes: u32) -> usize {
    if tab_sleep_minutes <= 2 { 2 } else { 10 }
}

/// The secure DNS service TrilogyWB always uses: Cloudflare (1.1.1.1), over HTTPS.
pub const CLOUDFLARE_DOH: &str = "https://cloudflare-dns.com/dns-query";

/// `127.0.0.1:1080` becomes `http://127.0.0.1:1080`; a proxy address with another kind than
/// http, https, socks4 or socks5, or with spaces or odd characters, gives `None`.
pub fn normalize_proxy(text: &str) -> Option<String> {
    let t = text.trim();
    if t.is_empty() || t.len() > 200 {
        return None;
    }
    let full = if t.contains("://") { t.to_ascii_lowercase() } else { format!("http://{}", t.to_ascii_lowercase()) };
    let (scheme, rest) = full.split_once("://")?;
    if !matches!(scheme, "http" | "https" | "socks4" | "socks5") {
        return None;
    }
    let rest = rest.trim_end_matches('/');
    let (host, port) = rest.rsplit_once(':')?;
    let port_ok = !port.is_empty() && port.len() <= 5 && port.bytes().all(|b| b.is_ascii_digit()) && port.parse::<u32>().is_ok_and(|p| (1..=65535).contains(&p));
    let host_ok = !host.is_empty() && host.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'[' | b']' | b':'));
    (port_ok && host_ok).then(|| format!("{scheme}://{host}:{port}"))
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            search_engine: "g".into(),
            tiles: default_tiles(),
            searches: default_searches(),
            adblock: true,
            ads_allowed_on: Vec::new(),
            restore_tabs: true,
            default_browser: false,
            show_bookmarks_bar: true,
            save_memory: true,
            tab_sleep_minutes: DEFAULT_TAB_SLEEP_MINUTES,
            extensions: false,
            dns: "cloudflare".into(),
            dns_custom: String::new(),
            unblock: true,
            proxy: String::new(),
            safe_browsing: false,
            live_suggestions: true,
            theme: "aurora".into(),
            download_with: "chrome".into(),
        }
    }
}

fn tile(name: &str, url: &str) -> Tile {
    Tile { name: name.into(), url: url.into() }
}

fn search(name: &str, keyword: &str, url: &str) -> QuickSearch {
    QuickSearch { name: name.into(), keyword: keyword.into(), url: url.into() }
}

/// Search engines that can be picked as the address bar's search, besides the quick searches.
/// Their keyword also works in the address bar, like `ddg cats`.
pub fn search_engines() -> Vec<QuickSearch> {
    vec![
        search("Google", "g", "https://www.google.com/search?q={q}"),
        search("Bing", "bing", "https://www.bing.com/search?q={q}"),
        search("DuckDuckGo", "ddg", "https://duckduckgo.com/?q={q}"),
        search("Yahoo", "yahoo", "https://search.yahoo.com/search?p={q}"),
        search("Brave Search", "brave", "https://search.brave.com/search?q={q}"),
        search("Yandex", "yandex", "https://yandex.com/search/?text={q}"),
        search("Ecosia", "ecosia", "https://www.ecosia.org/search?q={q}"),
        search("Startpage", "start", "https://www.startpage.com/do/search?query={q}"),
    ]
}

pub fn default_tiles() -> Vec<Tile> {
    vec![
        tile("YouTube", "https://www.youtube.com/"),
        tile("Wikipedia", "https://www.wikipedia.org/"),
        tile("Gmail", "https://mail.google.com/"),
        tile("Maps", "https://www.google.com/maps"),
        tile("Netflix", "https://www.netflix.com/"),
        tile("Spotify", "https://open.spotify.com/"),
        tile("Reddit", "https://www.reddit.com/"),
        tile("GitHub", "https://github.com/"),
    ]
}

pub fn default_searches() -> Vec<QuickSearch> {
    vec![
        search("Google", "g", "https://www.google.com/search?q={q}"),
        search("YouTube", "yt", "https://www.youtube.com/results?search_query={q}"),
        search("Images", "img", "https://www.google.com/search?tbm=isch&q={q}"),
        search("Wikipedia", "w", "https://en.wikipedia.org/w/index.php?search={q}"),
        search("Translate", "tr", "https://translate.google.com/?sl=auto&tl=en&text={q}&op=translate"),
        search("Maps", "maps", "https://www.google.com/maps/search/{q}"),
        search("Spotify", "sp", "https://open.spotify.com/search/{q}"),
        search("Netflix", "nf", "https://www.netflix.com/search?q={q}"),
    ]
}

/// Only web addresses go on tiles and quick searches, never `javascript:` and the like.
pub fn is_web_url(url: &str) -> bool {
    let l = url.trim().to_ascii_lowercase();
    (l.starts_with("https://") || l.starts_with("http://"))
        && l.len() > "https://".len()
        && !l.contains(char::is_whitespace)
        && crate::urlbar::internal_page(url.trim()).is_none()
}

impl Settings {
    /// Reads the settings file; a missing or broken file gives the defaults.
    pub fn load(path: &Path) -> Settings {
        std::fs::read_to_string(path)
            .ok()
            .and_then(|text| serde_json::from_str::<Settings>(&text).ok())
            .map(Settings::cleaned)
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        let json = serde_json::to_vec_pretty(self).expect("settings serialize");
        crate::paths::write_atomic(path, &json)
    }

    /// Drops tiles and searches that aren't web addresses, trims names, keeps keywords unique.
    pub fn cleaned(mut self) -> Settings {
        if !matches!(self.download_with.as_str(), "chrome" | "fast" | "idm") {
            self.download_with = "chrome".into();
        }
        if !THEMES.iter().any(|(t, _)| *t == self.theme) {
            self.theme = "aurora".into();
        }
        if !TAB_SLEEP_CHOICES.iter().any(|(m, _)| *m == self.tab_sleep_minutes) {
            self.tab_sleep_minutes = DEFAULT_TAB_SLEEP_MINUTES;
        }
        self.tiles.retain(|t| is_web_url(&t.url));
        for t in &mut self.tiles {
            t.name = t.name.trim().chars().take(40).collect();
            t.url = t.url.trim().to_string();
            if t.name.is_empty() {
                t.name = crate::blocker::host_of(&t.url).unwrap_or_default();
            }
        }
        self.tiles.truncate(40);
        self.searches.retain(|s| is_web_url(&s.url.replace("{q}", "x")) && !s.name.trim().is_empty());
        let mut seen = std::collections::HashSet::new();
        for s in &mut self.searches {
            s.name = s.name.trim().chars().take(30).collect();
            s.url = s.url.trim().to_string();
            s.keyword = s.keyword.trim().to_lowercase().chars().filter(|c| !c.is_whitespace()).take(12).collect();
            if !s.keyword.is_empty() && !seen.insert(s.keyword.clone()) {
                s.keyword.clear();
            }
        }
        self.searches.truncate(20);
        let mut allowed: Vec<String> = self
            .ads_allowed_on
            .iter()
            .map(|h| h.trim().trim_start_matches("www.").to_lowercase())
            .filter(|h| !h.is_empty())
            .collect();
        allowed.sort();
        allowed.dedup();
        self.ads_allowed_on = allowed;
        // secure DNS with Cloudflare and getting past provider blocks are always on
        self.dns = "cloudflare".into();
        self.dns_custom.clear();
        self.unblock = true;
        self.proxy = normalize_proxy(&self.proxy).unwrap_or_default();
        self
    }

    /// The quick searches, then the search engines whose keyword isn't taken by one.
    pub fn all_searches(&self) -> Vec<QuickSearch> {
        let mut all = self.searches.clone();
        for e in search_engines() {
            if !all.iter().any(|s| s.keyword == e.keyword) {
                all.push(e);
            }
        }
        all
    }

    /// The DNS-over-HTTPS service TrilogyWB looks names up with: always Cloudflare.
    pub fn doh_service(&self) -> Option<String> {
        Some(CLOUDFLARE_DOH.to_string())
    }

    /// The proxy to use, if one is set and looks right.
    pub fn proxy_address(&self) -> Option<String> {
        normalize_proxy(&self.proxy)
    }

    /// Whether TrilogyWB's own relay should carry the connections (secure DNS or unblocking,
    /// and no proxy of the user's).
    pub fn needs_relay(&self) -> bool {
        self.proxy_address().is_none() && self.doh_service().is_some()
    }

    /// The browser arguments for the network settings: the user's proxy, or the relay on
    /// `relay_ports` (one port, or several spread out by a proxy script).
    pub fn proxy_args(&self, relay_ports: &[u16]) -> String {
        match (self.proxy_address(), relay_ports) {
            (Some(p), _) => format!(" --proxy-server={p}"),
            (None, [port]) if self.needs_relay() => format!(" --proxy-server=socks5://127.0.0.1:{port}"),
            (None, [_, _, ..]) if self.needs_relay() => {
                format!(" --proxy-pac-url=data:application/x-ns-proxy-autoconfig;base64,{}", base64(relay_pac(relay_ports).as_bytes()))
            }
            _ => String::new(),
        }
    }

    /// Changes to these settings only apply after a restart.
    pub fn restart_key(&self) -> String {
        format!("{:?}|{:?}|{}|{}", self.proxy_address(), self.doh_service(), self.unblock, self.safe_browsing)
    }

    /// Allows or blocks ads on a site; returns whether ads are now allowed there.
    pub fn toggle_ads_allowed(&mut self, host: &str) -> bool {
        let host = host.trim_start_matches("www.").to_lowercase();
        if let Some(i) = self.ads_allowed_on.iter().position(|h| *h == host) {
            self.ads_allowed_on.remove(i);
            false
        } else {
            self.ads_allowed_on.push(host);
            self.ads_allowed_on.sort();
            true
        }
    }
}

/// A proxy script that spreads sites over the relay's ports. The browser keeps at most 32
/// connections open to one proxy, which many tabs use up quickly; with a port for each group of
/// sites the browser can keep several times as many. A site always gets the same port, so its
/// connections are reused.
pub fn relay_pac(ports: &[u16]) -> String {
    let list = ports.iter().map(|p| format!("\"SOCKS5 127.0.0.1:{p}\"")).collect::<Vec<_>>().join(",");
    format!(
        "function FindProxyForURL(u,h){{var p=[{list}];var x=0;for(var i=0;i<h.length;i++){{x=(x*31+h.charCodeAt(i))%1000003;}}return p[x%p.length];}}"
    )
}

/// Standard base64 with padding.
pub fn base64(data: &[u8]) -> String {
    const ABC: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let n = (chunk[0] as u32) << 16 | (*chunk.get(1).unwrap_or(&0) as u32) << 8 | *chunk.get(2).unwrap_or(&0) as u32;
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(ABC[(n >> (18 - 6 * i) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

/// The tabs open when TrilogyWB closed.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Session {
    pub tabs: Vec<String>,
    pub active: usize,
}

impl Session {
    pub fn load(path: &Path) -> Session {
        std::fs::read_to_string(path)
            .ok()
            .and_then(|t| serde_json::from_str::<Session>(&t).ok())
            .map(|mut s| {
                s.tabs.retain(|u| is_web_url(u) || u.starts_with(crate::urlbar::INTERNAL_ORIGIN) || u.starts_with("file:///"));
                s.tabs.truncate(50);
                if s.active >= s.tabs.len() {
                    s.active = 0;
                }
                s
            })
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        crate::paths::write_atomic(path, &serde_json::to_vec(self).expect("session serialize"))
    }
}

#[cfg(test)]
#[allow(clippy::field_reassign_with_default)]
mod tests {
    use super::*;

    fn temp(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("twb-config-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn themes_fall_back_to_aurora() {
        let s: Settings = serde_json::from_str(r#"{"theme":"neon-nope"}"#).unwrap();
        assert_eq!(s.cleaned().theme, "aurora");
        let s: Settings = serde_json::from_str(r#"{"theme":"ocean"}"#).unwrap();
        assert_eq!(s.cleaned().theme, "ocean");
        let old: Settings = serde_json::from_str("{}").unwrap();
        assert_eq!(old.theme, "aurora");
    }

    #[test]
    fn cloudflare_and_unblocking_always_on() {
        let s = Settings::default();
        assert!(s.unblock);
        assert_eq!(s.doh_service().as_deref(), Some("https://cloudflare-dns.com/dns-query"));
        assert!(s.needs_relay());
        assert_eq!(s.proxy_args(&[5000]), " --proxy-server=socks5://127.0.0.1:5000");
        let pac = s.proxy_args(&[5000, 5001]);
        assert!(pac.starts_with(" --proxy-pac-url=data:application/x-ns-proxy-autoconfig;base64,"));
        assert!(!pac.trim().contains(' '));
        assert_eq!(base64(b"Man"), "TWFu");
        assert_eq!(base64(b"Ma"), "TWE=");
        assert_eq!(base64(b"M"), "TQ==");
        assert!(relay_pac(&[5000, 5001]).contains("\"SOCKS5 127.0.0.1:5001\""));
        assert_eq!(s.proxy_args(&[]), "");
        // an older settings file that turned them off, or chose another service, can't
        let old: Settings = serde_json::from_str(r#"{"dns":"custom","dns_custom":"https://dns.example.com/q","unblock":false}"#).unwrap();
        let old = old.cleaned();
        assert!(old.unblock && old.dns == "cloudflare" && old.dns_custom.is_empty());
        assert!(old.needs_relay());
    }

    #[test]
    fn search_engines_join_the_quick_searches() {
        let s = Settings::default();
        let all = s.all_searches();
        assert_eq!(all.iter().filter(|q| q.keyword == "g").count(), 1, "Google isn't listed twice");
        assert!(all.iter().any(|q| q.keyword == "ddg"));
        assert!(search_engines().iter().all(|e| e.url.contains("{q}") && is_web_url(&e.url)));
        let url = crate::urlbar::resolve("funny cats", &all, "bing").unwrap();
        assert_eq!(url, "https://www.bing.com/search?q=funny%20cats");
        let url = crate::urlbar::resolve("ddg cats", &all, "g").unwrap();
        assert!(url.starts_with("https://duckduckgo.com/?q=cats"));
    }

    #[test]
    fn proxy_takes_over() {
        let mut s = Settings::default();
        s.proxy = "127.0.0.1:1080".into();
        let s = s.cleaned();
        assert_eq!(s.proxy, "http://127.0.0.1:1080");
        assert!(!s.needs_relay(), "the user's proxy takes over");
        assert_eq!(s.proxy_args(&[5000, 5001]), " --proxy-server=http://127.0.0.1:1080");
        assert_eq!(normalize_proxy("SOCKS5://localhost:9050/").as_deref(), Some("socks5://localhost:9050"));
        for bad in ["ftp://x:1", "127.0.0.1", "x:99999", "a b:1", "socks5://h:1 --no-sandbox", "h:1;q:2", "\"h\":1"] {
            assert_eq!(normalize_proxy(bad), None, "{bad:?}");
        }
        let mut k = Settings::default();
        let before = k.restart_key();
        k.safe_browsing = true;
        assert_ne!(k.restart_key(), before);
    }

    #[test]
    fn tab_sleep_timer_defaults_to_ten_hours_and_keeps_only_known_choices() {
        assert_eq!(Settings::default().tab_sleep_minutes, 600);
        // a settings file from before the timer existed gets 10 hours
        let old: Settings = serde_json::from_str(r#"{"save_memory": true}"#).unwrap();
        assert_eq!(old.cleaned().tab_sleep_minutes, 600);
        let mut s = Settings::default();
        s.tab_sleep_minutes = 15;
        assert_eq!(s.cleaned().tab_sleep_minutes, 15);
        let mut s = Settings::default();
        s.tab_sleep_minutes = 7;
        assert_eq!(s.cleaned().tab_sleep_minutes, 600);
        assert_eq!(live_background_tabs(2), 2);
        assert_eq!(live_background_tabs(600), 10);
    }

    #[test]
    fn defaults_have_tiles_and_searches() {
        let s = Settings::default();
        assert!(s.adblock && s.restore_tabs);
        assert!(s.tiles.iter().any(|t| t.name == "YouTube"));
        assert!(s.searches.iter().all(|q| q.url.contains("{q}")));
        assert_eq!(s.clone().cleaned(), s, "defaults must survive cleaning unchanged");
    }

    #[test]
    fn missing_or_broken_file_gives_defaults() {
        let dir = temp("broken");
        assert_eq!(Settings::load(&dir.join("nope.json")), Settings::default());
        std::fs::write(dir.join("bad.json"), "{not json").unwrap();
        assert_eq!(Settings::load(&dir.join("bad.json")), Settings::default());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn save_and_load_round_trip_and_fill_new_fields() {
        let dir = temp("roundtrip");
        let file = dir.join("settings.json");
        let mut s = Settings::default();
        s.search_engine = "yt".into();
        s.tiles.push(Tile { name: "School".into(), url: "https://school.example/".into() });
        s.save(&file).unwrap();
        assert_eq!(Settings::load(&file), s);

        // an older file without some fields still loads, with defaults for the rest
        std::fs::write(&file, r#"{"adblock": false}"#).unwrap();
        let old = Settings::load(&file);
        assert!(!old.adblock);
        assert_eq!(old.tiles, default_tiles());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn cleaning_removes_unsafe_entries() {
        let mut s = Settings::default();
        s.tiles = vec![
            Tile { name: " Bad ".into(), url: "javascript:alert(1)".into() },
            Tile { name: "".into(), url: "https://www.example.com/home".into() },
        ];
        s.searches = vec![
            QuickSearch { name: "A".into(), keyword: " YT ".into(), url: "https://a.example/?q={q}".into() },
            QuickSearch { name: "B".into(), keyword: "yt".into(), url: "https://b.example/?q={q}".into() },
            QuickSearch { name: "C".into(), keyword: "c".into(), url: "data:text/html,{q}".into() },
        ];
        s.ads_allowed_on = vec!["www.Example.com".into(), "example.com".into(), " ".into()];
        let c = s.cleaned();
        assert_eq!(c.tiles, vec![Tile { name: "www.example.com".into(), url: "https://www.example.com/home".into() }]);
        assert_eq!(c.searches.len(), 2);
        assert_eq!(c.searches[0].keyword, "yt");
        assert_eq!(c.searches[1].keyword, "", "a repeated keyword is dropped");
        assert_eq!(c.ads_allowed_on, vec!["example.com".to_string()]);
    }

    #[test]
    fn toggling_ads_on_a_site() {
        let mut s = Settings::default();
        assert!(s.toggle_ads_allowed("www.Example.com"));
        assert_eq!(s.ads_allowed_on, vec!["example.com".to_string()]);
        assert!(!s.toggle_ads_allowed("example.com"));
        assert!(s.ads_allowed_on.is_empty());
    }

    #[test]
    fn session_keeps_only_real_pages() {
        let dir = temp("session");
        let file = dir.join("session.json");
        Session {
            tabs: vec![
                "https://www.youtube.com/watch?v=1".into(),
                "javascript:alert(1)".into(),
                "https://twbapp.localhost/start".into(),
            ],
            active: 7,
        }
        .save(&file)
        .unwrap();
        let s = Session::load(&file);
        assert_eq!(s.tabs.len(), 2);
        assert_eq!(s.active, 0);
        std::fs::remove_dir_all(dir).unwrap();
    }
}

#[cfg(test)]
mod download_with_tests {
    use super::*;

    #[test]
    fn download_with_is_one_of_three() {
        assert_eq!(Settings::default().download_with, "chrome");
        let old: Settings = serde_json::from_str(r#"{"save_memory": true}"#).unwrap();
        assert_eq!(old.download_with, "chrome");
        for (given, kept) in [("fast", "fast"), ("idm", "idm"), ("chrome", "chrome"), ("x", "chrome"), ("", "chrome")] {
            let s = Settings { download_with: given.into(), ..Settings::default() }.cleaned();
            assert_eq!(s.download_with, kept);
        }
    }
}
