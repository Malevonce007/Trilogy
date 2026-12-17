//! Suggestions under the address bar while typing, like Chrome's: sites visited before,
//! bookmarks and start page shortcuts that match what was typed, and the searches the search
//! engine suggests. Matching sites happens here on the computer; only the search suggestions
//! ask the search engine, and never in a private or Tor window.

use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use serde::Serialize;

use crate::bookmarks::Bookmark;
use crate::config::Tile;

/// The most rows shown under the address bar.
pub const MAX_ITEMS: usize = 8;
/// The most matching sites (history, bookmarks, shortcuts) among them.
const MAX_SITES: usize = 4;
/// Sites shown above the search suggestions; the rest go below them.
const SITES_FIRST: usize = 2;
/// Typed text longer than this isn't sent for suggestions.
pub const MAX_QUERY: usize = 100;

const QUERY: &AsciiSet = &NON_ALPHANUMERIC.remove(b'-').remove(b'_').remove(b'.').remove(b'~');

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Item {
    /// `search` searches for `text`; `site` opens `text`, a web address.
    pub kind: &'static str,
    /// What the row says.
    pub title: String,
    /// Shown after the title in grey: the address of a site, or which engine searches.
    pub detail: String,
    /// What picking the row searches for or opens.
    pub text: String,
}

fn search(text: &str, detail: &str) -> Item {
    Item { kind: "search", title: text.to_string(), detail: detail.to_string(), text: text.to_string() }
}

fn site(title: &str, url: &str) -> Item {
    Item { kind: "site", title: title.to_string(), detail: short_address(url), text: url.to_string() }
}

/// `https://www.youtube.com/watch?v=1` → `youtube.com/watch?v=1`, at most 70 characters.
fn short_address(url: &str) -> String {
    let s = url.split_once("://").map(|(_, r)| r).unwrap_or(url);
    let s = s.strip_prefix("www.").unwrap_or(s).trim_end_matches('/');
    let mut out: String = s.chars().take(70).collect();
    if s.chars().count() > 70 {
        out.push('…');
    }
    out
}

/// What was typed, compared without case, `https://` or `www.`.
fn plain(text: &str) -> String {
    let t = text.trim().to_lowercase();
    let t = t.strip_prefix("https://").or_else(|| t.strip_prefix("http://")).unwrap_or(&t).to_string();
    t.strip_prefix("www.").unwrap_or(&t).to_string()
}

/// Does `name` (a title or an address) start with `q`, or have a word that does?
fn word_match(name: &str, q: &str) -> bool {
    let name = name.to_lowercase();
    name.starts_with(q) || name.split(|c: char| !c.is_alphanumeric()).any(|w| !w.is_empty() && w.starts_with(q))
}

/// Does the address start with `q` (`you` matches `youtube.com`, `youtube.com/feed` and
/// `m.youtube.com`)?
fn address_match(url: &str, q: &str) -> bool {
    let a = plain(url);
    a.starts_with(q) || (!q.contains('.') && a.split(['/', '?', '#']).next().unwrap_or("").split('.').any(|l| l.starts_with(q)))
}

fn host_key(url: &str) -> String {
    let a = plain(url);
    a.split(['/', '?', '#']).next().unwrap_or("").to_string()
}

/// Sites that match what was typed: visited sites (`hosts`, the most visited first), then start
/// page shortcuts, then bookmarks. One row for each site, at most [`MAX_SITES`].
pub fn local(query: &str, hosts: &[String], bookmarks: &[Bookmark], tiles: &[Tile]) -> Vec<Item> {
    let q = plain(query);
    if q.is_empty() || q.chars().count() > MAX_QUERY {
        return Vec::new();
    }
    let multi_word = q.contains(char::is_whitespace);
    let mut out: Vec<Item> = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    let mut add = |item: Item, key: String, out: &mut Vec<Item>| {
        if out.len() < MAX_SITES && !seen.contains(&key) {
            seen.push(key);
            out.push(item);
        }
    };
    if !multi_word {
        for h in hosts.iter().filter(|h| h.starts_with(&q)) {
            add(site(h, &format!("https://{h}")), h.clone(), &mut out);
        }
    }
    for t in tiles {
        if word_match(&t.name, &q) || (!multi_word && address_match(&t.url, &q)) {
            add(site(&t.name, &t.url), host_key(&t.url), &mut out);
        }
    }
    for b in bookmarks {
        let title = if b.title.trim().is_empty() { short_address(&b.url) } else { b.title.trim().to_string() };
        if word_match(&title, &q) || (!multi_word && address_match(&b.url, &q)) {
            add(site(&title, &b.url), plain(&b.url), &mut out);
        }
    }
    if !multi_word {
        for h in hosts.iter().filter(|h| !h.starts_with(&q) && address_match(h, &q)) {
            add(site(h, &format!("https://{h}")), h.clone(), &mut out);
        }
    }
    out
}

/// The rows under the address bar: first what was typed (open it, or search for it), then a
/// couple of matching sites, the search engine's suggestions, and the other matching sites.
pub fn merge(query: &str, looks_like_address: bool, engine: &str, sites: &[Item], searches: &[String]) -> Vec<Item> {
    let typed = query.trim();
    let mut out = Vec::new();
    if typed.is_empty() {
        return out;
    }
    let first = if looks_like_address {
        Item { kind: "site", title: typed.to_string(), detail: String::new(), text: typed.to_string() }
    } else {
        search(typed, &format!("{engine} search"))
    };
    out.push(first);
    let typed_plain = plain(typed);
    let sites: Vec<&Item> = sites.iter().filter(|s| host_key(&s.text) != typed_plain || !looks_like_address).collect();
    let (top, rest) = sites.split_at(sites.len().min(SITES_FIRST));
    out.extend(top.iter().map(|s| (*s).clone()));
    for s in searches {
        if out.len() + rest.len() >= MAX_ITEMS {
            break;
        }
        if !s.eq_ignore_ascii_case(typed) && !out.iter().any(|i| i.kind == "search" && i.text.eq_ignore_ascii_case(s)) {
            out.push(search(s, ""));
        }
    }
    out.extend(rest.iter().map(|s| (*s).clone()));
    out.truncate(MAX_ITEMS);
    out
}

/// Where the search engine with this keyword (see [`crate::config::search_engines`]) gives
/// suggestions for `query`. A quick search without suggestions of its own (Wikipedia, Maps…)
/// uses Google's; YouTube uses Google's YouTube suggestions.
pub fn endpoint(keyword: &str, query: &str) -> String {
    let q = utf8_percent_encode(query.trim(), QUERY).to_string();
    match keyword {
        "bing" => format!("https://www.bing.com/osjson.aspx?query={q}"),
        "ddg" => format!("https://duckduckgo.com/ac/?type=list&q={q}"),
        "yahoo" => format!("https://search.yahoo.com/sugg/ff?output=fxjson&appid=ffd&command={q}"),
        "brave" => format!("https://search.brave.com/api/suggest?q={q}"),
        "yandex" => format!("https://suggest.yandex.com/suggest-ff.cgi?part={q}"),
        "ecosia" => format!("https://ac.ecosia.org/autocomplete?type=list&q={q}"),
        "yt" => format!("https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&ie=utf-8&oe=utf-8&q={q}"),
        _ => format!("https://suggestqueries.google.com/complete/search?client=firefox&ie=utf-8&oe=utf-8&q={q}"),
    }
}

/// The suggestions in a search engine's answer: `["query", ["one", "two", ...], ...]`
/// (the OpenSearch format every engine above answers in). Anything else gives none.
pub fn parse(body: &str) -> Vec<String> {
    let Ok(serde_json::Value::Array(parts)) = serde_json::from_str::<serde_json::Value>(body.trim()) else {
        return Vec::new();
    };
    let Some(serde_json::Value::Array(list)) = parts.get(1) else { return Vec::new() };
    list.iter()
        .filter_map(|v| v.as_str())
        .map(|s| s.trim().chars().take(MAX_QUERY).collect::<String>())
        .filter(|s| !s.is_empty())
        .take(10)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bm(title: &str, url: &str) -> Bookmark {
        Bookmark { title: title.into(), url: url.into(), folder: String::new() }
    }

    fn tile(name: &str, url: &str) -> Tile {
        Tile { name: name.into(), url: url.into() }
    }

    #[test]
    fn finds_visited_sites_shortcuts_and_bookmarks() {
        let hosts = vec!["youtube.com".to_string(), "yahoo.com".to_string(), "music.youtube.com".to_string(), "github.com".to_string()];
        let tiles = vec![tile("YouTube", "https://www.youtube.com/"), tile("Netflix", "https://www.netflix.com/")];
        let bms = vec![bm("Your account", "https://myaccount.google.com/"), bm("News", "https://news.example.org/")];
        let found = local("y", &hosts, &bms, &tiles);
        let titles: Vec<&str> = found.iter().map(|i| i.title.as_str()).collect();
        // the YouTube shortcut is the same site as youtube.com, so it shows once
        assert_eq!(titles, ["youtube.com", "yahoo.com", "Your account", "music.youtube.com"]);
        assert_eq!(found[0].text, "https://youtube.com");
        assert!(found.iter().all(|i| i.kind == "site"));
        assert_eq!(local("net", &hosts, &bms, &tiles)[0].title, "Netflix");
        assert_eq!(local("NEWS", &hosts, &bms, &tiles)[0].detail, "news.example.org");
        assert!(local("  ", &hosts, &bms, &tiles).is_empty());
        assert!(local("https://www.git", &hosts, &bms, &tiles).iter().any(|i| i.title == "github.com"));
    }

    #[test]
    fn typed_text_first_then_sites_and_searches() {
        let sites = vec![site("youtube.com", "https://youtube.com"), site("yahoo.com", "https://yahoo.com"), site("Your account", "https://myaccount.google.com/")];
        let searches = vec!["y".to_string(), "youtube".to_string(), "yahoo mail".to_string()];
        let rows = merge("y", false, "Google", &sites, &searches);
        let titles: Vec<&str> = rows.iter().map(|i| i.title.as_str()).collect();
        assert_eq!(titles, ["y", "youtube.com", "yahoo.com", "youtube", "yahoo mail", "Your account"]);
        assert_eq!(rows[0].kind, "search");
        assert_eq!(rows[0].detail, "Google search");
        // an address typed in full opens first
        let rows = merge("youtube.com", true, "Google", &sites, &[]);
        assert_eq!((rows[0].kind, rows[0].text.as_str()), ("site", "youtube.com"));
        assert!(!rows.iter().skip(1).any(|r| r.title == "youtube.com"));
        let many: Vec<String> = (0..20).map(|i| format!("s{i}")).collect();
        assert_eq!(merge("s", false, "Google", &sites, &many).len(), MAX_ITEMS);
        assert!(merge(" ", false, "Google", &sites, &many).is_empty());
    }

    #[test]
    fn asks_the_chosen_engine() {
        assert!(endpoint("g", "iced coffee").starts_with("https://suggestqueries.google.com/complete/search?client=firefox"));
        assert!(endpoint("g", "iced coffee").ends_with("q=iced%20coffee"));
        assert!(endpoint("yt", "a").contains("ds=yt"));
        assert!(endpoint("ddg", "a&b").ends_with("q=a%26b"));
        assert!(endpoint("bing", "a").starts_with("https://www.bing.com/"));
        assert!(endpoint("w", "a").starts_with("https://suggestqueries.google.com/"));
    }

    #[test]
    fn reads_opensearch_answers() {
        assert_eq!(parse(r#"["y",["youtube","yahoo"," ",""],[],{}]"#), ["youtube", "yahoo"]);
        assert_eq!(parse(r#"["y",["youtube",1,null]]"#), ["youtube"]);
        assert!(parse("<html>blocked</html>").is_empty());
        assert!(parse(r#"{"q":"y"}"#).is_empty());
        assert!(parse(r#"["y"]"#).is_empty());
    }
}
