//! Browsing history, like Chrome's: the pages visited (address, title and time) for the History
//! page, and how often each site was visited, so the address bar can finish typing it
//! (`you` → `youtube.com`). A private or Tor window keeps none.

use std::collections::HashMap;
use std::path::Path;

use serde::{Deserialize, Serialize};

const MAX_HOSTS: usize = 400;
/// The most pages kept; the oldest go first.
const MAX_PAGES: usize = 5000;
/// Opening the same page again within this many seconds (a reload, or coming back to it)
/// updates its entry instead of adding another.
const SAME_VISIT: u64 = 30 * 60;
/// The longest address and title kept.
const MAX_URL: usize = 2048;
const MAX_TITLE: usize = 300;

/// A page visited.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Visit {
    pub id: u64,
    pub url: String,
    #[serde(default)]
    pub title: String,
    /// Seconds since 1970.
    pub time: u64,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct History {
    visits: HashMap<String, u32>,
    /// When each site was last visited, in seconds since 1970 (older files don't have it).
    #[serde(default)]
    last: HashMap<String, u64>,
    /// The pages visited, oldest first (older files don't have them).
    #[serde(default)]
    pages: Vec<Visit>,
    #[serde(default)]
    next_id: u64,
    /// Changed since it was last saved.
    #[serde(skip)]
    dirty: bool,
}

/// The site of an address as the history counts it: `https://www.youtube.com/x` → `youtube.com`.
fn site_of(url: &str) -> Option<String> {
    crate::blocker::host_of(url).map(|h| h.trim_start_matches("www.").to_string())
}

fn cut(text: &str, max: usize) -> String {
    text.trim().chars().take(max).collect()
}

fn now_secs() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

impl History {
    pub fn load(path: &Path) -> History {
        std::fs::read_to_string(path).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        crate::paths::write_atomic(path, &serde_json::to_vec(self).expect("history serialize"))
    }

    /// Whether it changed since this was last asked; the caller then saves it.
    pub fn take_dirty(&mut self) -> bool {
        std::mem::take(&mut self.dirty)
    }

    /// How many pages are in the history.
    pub fn page_count(&self) -> usize {
        self.pages.len()
    }

    pub fn len(&self) -> usize {
        self.visits.len()
    }

    pub fn is_empty(&self) -> bool {
        self.visits.is_empty()
    }

    pub fn clear(&mut self) {
        self.visits.clear();
        self.last.clear();
        self.pages.clear();
        self.dirty = true;
    }

    /// Forgets the sites visited at or after `since` (seconds since 1970), like Chrome's
    /// "Clear browsing data" with a time range. Sites with no known visit time are older.
    pub fn clear_since(&mut self, since: u64) {
        let gone: Vec<String> = self.last.iter().filter(|(_, t)| **t >= since).map(|(h, _)| h.clone()).collect();
        for h in gone {
            self.visits.remove(&h);
            self.last.remove(&h);
        }
        self.pages.retain(|v| v.time < since);
        self.dirty = true;
    }

    /// Records a visit to the page at `url` (with its title when known) and counts a visit to
    /// its site. Opening the same page again soon after updates its entry instead.
    pub fn record(&mut self, url: &str, title: &str) {
        self.record_page(url, title, now_secs());
    }

    fn record_page(&mut self, url: &str, title: &str, when: u64) {
        if !crate::config::is_web_url(url) || url.len() > MAX_URL {
            return;
        }
        let Some(host) = site_of(url) else { return };
        let title = cut(title, MAX_TITLE);
        self.dirty = true;
        let recent = self.pages.iter().rev().take(50).position(|v| v.url == url && when.saturating_sub(v.time) < SAME_VISIT);
        if let Some(back) = recent {
            let i = self.pages.len() - 1 - back;
            let mut v = self.pages.remove(i);
            v.time = when.max(v.time);
            if !title.is_empty() {
                v.title = title;
            }
            self.pages.push(v);
            self.last.insert(host, when);
            return;
        }
        // a new visit to a page seen before starts with its title from then
        let title = if title.is_empty() {
            self.pages.iter().rev().take(200).find(|v| v.url == url).map(|v| v.title.clone()).unwrap_or_default()
        } else {
            title
        };
        self.next_id += 1;
        self.pages.push(Visit { id: self.next_id, url: url.to_string(), title, time: when });
        if self.pages.len() > MAX_PAGES {
            let extra = self.pages.len() - MAX_PAGES;
            self.pages.drain(..extra);
        }
        self.record_at(host, when);
    }

    /// The page at `url` got its title (it often comes after the page loaded).
    pub fn set_title(&mut self, url: &str, title: &str) {
        let title = cut(title, MAX_TITLE);
        if title.is_empty() {
            return;
        }
        if let Some(v) = self.pages.iter_mut().rev().take(50).find(|v| v.url == url)
            && v.title != title {
                v.title = title;
                self.dirty = true;
            }
    }

    /// The pages whose title or address has every word of `text`, newest first: `limit` of them
    /// after skipping `offset`, and whether there are more.
    pub fn search(&self, text: &str, offset: usize, limit: usize) -> (Vec<&Visit>, bool) {
        let words: Vec<String> = text.to_lowercase().split_whitespace().map(str::to_string).collect();
        let mut found = self.pages.iter().rev().filter(|v| {
            if words.is_empty() {
                return true;
            }
            let hay = format!("{} {}", v.title, v.url).to_lowercase();
            words.iter().all(|w| hay.contains(w.as_str()))
        });
        let list: Vec<&Visit> = found.by_ref().skip(offset).take(limit).collect();
        let more = found.next().is_some();
        (list, more)
    }

    /// Takes these pages out of the history. A site with none of its pages left is forgotten
    /// by the address bar too.
    pub fn remove(&mut self, ids: &[u64]) -> usize {
        let mut sites: Vec<String> = Vec::new();
        let before = self.pages.len();
        self.pages.retain(|v| {
            let gone = ids.contains(&v.id);
            if gone && let Some(s) = site_of(&v.url) {
                sites.push(s);
            }
            !gone
        });
        for s in sites {
            if !self.pages.iter().any(|v| site_of(&v.url).as_deref() == Some(s.as_str())) {
                self.visits.remove(&s);
                self.last.remove(&s);
            }
        }
        let removed = before - self.pages.len();
        if removed > 0 {
            self.dirty = true;
        }
        removed
    }

    fn record_at(&mut self, host: String, when: u64) {
        *self.visits.entry(host.clone()).or_insert(0) += 1;
        self.last.insert(host, when);
        if self.visits.len() > MAX_HOSTS
            && let Some(least) = self.visits.iter().min_by_key(|(h, n)| (**n, (*h).clone())).map(|(h, _)| h.clone()) {
                self.visits.remove(&least);
                self.last.remove(&least);
            }
    }

    /// The most visited sites first.
    pub fn top(&self, n: usize) -> Vec<String> {
        let mut all: Vec<(&String, &u32)> = self.visits.iter().collect();
        all.sort_by(|a, b| b.1.cmp(a.1).then_with(|| a.0.cmp(b.0)));
        all.into_iter().take(n).map(|(h, _)| h.clone()).collect()
    }
}

/// The start of a "Clear browsing data" time range, in seconds since 1970, or None for all time.
/// `range` is "hour", "day", "week" or "month" (4 weeks), as in Chrome; anything else is all time.
pub fn range_start(range: &str, now: u64) -> Option<u64> {
    let back = match range {
        "hour" => 3600,
        "day" => 24 * 3600,
        "week" => 7 * 24 * 3600,
        "month" => 28 * 24 * 3600,
        _ => return None,
    };
    Some(now.saturating_sub(back))
}

/// Now, in seconds since 1970.
pub fn now() -> u64 {
    now_secs()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counts_and_orders_sites() {
        let mut h = History::default();
        h.record("https://www.youtube.com/watch?v=1", "");
        h.record("https://youtube.com/", "");
        h.record("https://www.example.com/home", "");
        h.record("https://twbapp.localhost/start", "");
        h.record("javascript:alert(1)", "");
        assert_eq!(h.top(5), vec!["youtube.com".to_string(), "example.com".to_string()]);
        h.clear();
        assert!(h.is_empty());
    }

    #[test]
    fn keeps_a_bounded_list() {
        let mut h = History::default();
        h.record("https://keep.example/a", "");
        h.record("https://keep.example/b", "");
        for i in 0..(MAX_HOSTS + 20) {
            h.record(&format!("https://site{i}.example/"), "");
        }
        assert_eq!(h.len(), MAX_HOSTS);
        assert_eq!(h.top(1), vec!["keep.example".to_string()]);
    }

    #[test]
    fn clears_only_the_recent_sites() {
        let mut h = History::default();
        h.record_at("old.example".into(), 1_000);
        h.record_at("new.example".into(), 5_000);
        h.visits.insert("ancient.example".into(), 3); // from a file without visit times
        h.clear_since(4_000);
        assert_eq!(h.len(), 2);
        assert!(!h.top(5).contains(&"new.example".to_string()));
        h.clear_since(0);
        assert_eq!(h.top(5), vec!["ancient.example".to_string()]);
    }

    #[test]
    fn keeps_pages_like_chrome() {
        let mut h = History::default();
        h.record_page("https://www.youtube.com/watch?v=1", "", 1_000);
        h.set_title("https://www.youtube.com/watch?v=1", "  Relaxing music - YouTube ");
        h.record_page("https://news.example/a", "News A", 2_000);
        // the same page again soon after: one entry, moved to the top
        h.record_page("https://www.youtube.com/watch?v=1", "", 2_100);
        h.record_page("https://twbapp.localhost/settings", "Settings", 2_200);
        h.record_page("javascript:alert(1)", "x", 2_300);
        assert_eq!(h.page_count(), 2);
        let (all, more) = h.search("", 0, 10);
        assert!(!more);
        assert_eq!(all[0].title, "Relaxing music - YouTube");
        assert_eq!(all[0].time, 2_100);
        assert_eq!(all[1].url, "https://news.example/a");
        // much later it's a new visit
        h.record_page("https://www.youtube.com/watch?v=1", "", 2_100 + SAME_VISIT);
        assert_eq!(h.page_count(), 3);
        assert_eq!(h.top(1), vec!["youtube.com".to_string()]);
        // search by words in the title or address, newest first, in pages
        assert_eq!(h.search("relaxing youtube", 0, 10).0.len(), 2);
        assert_eq!(h.search("NEWS", 0, 10).0[0].title, "News A");
        assert!(h.search("nothing", 0, 10).0.is_empty());
        let (first, more) = h.search("", 0, 2);
        assert_eq!((first.len(), more), (2, true));
        assert_eq!(h.search("", 2, 2).0.len(), 1);
    }

    #[test]
    fn removes_pages_and_forgets_empty_sites() {
        let mut h = History::default();
        h.record_page("https://a.example/1", "A1", 100);
        h.record_page("https://a.example/2", "A2", 200);
        h.record_page("https://b.example/", "B", 300);
        let ids: Vec<u64> = h.search("a.example", 0, 10).0.iter().map(|v| v.id).collect();
        assert!(h.take_dirty());
        assert_eq!(h.remove(&ids[..1]), 1);
        assert!(h.take_dirty());
        assert!(h.top(5).contains(&"a.example".to_string()));
        assert_eq!(h.remove(&ids[1..]), 1);
        assert_eq!(h.top(5), vec!["b.example".to_string()]);
        assert!(h.take_dirty());
        assert_eq!(h.remove(&[999]), 0);
        assert!(!h.take_dirty());
        h.clear_since(250);
        assert_eq!(h.page_count(), 0);
        assert!(h.is_empty());
    }

    #[test]
    fn keeps_a_bounded_page_list() {
        let mut h = History::default();
        for i in 0..(MAX_PAGES + 10) {
            h.record_page(&format!("https://s.example/{i}"), "", i as u64);
        }
        assert_eq!(h.page_count(), MAX_PAGES);
        assert_eq!(h.search("", 0, 1).0[0].url, format!("https://s.example/{}", MAX_PAGES + 9));
        let long = format!("https://s.example/{}", "x".repeat(MAX_URL));
        h.record_page(&long, "", 1);
        assert_eq!(h.page_count(), MAX_PAGES);
    }

    #[test]
    fn time_ranges() {
        assert_eq!(range_start("hour", 10_000), Some(6_400));
        assert_eq!(range_start("month", 100), Some(0));
        assert_eq!(range_start("all", 10_000), None);
    }

    #[test]
    fn reads_files_without_visit_times() {
        let h: History = serde_json::from_str(r#"{"visits":{"a.example":2}}"#).unwrap();
        assert_eq!(h.top(1), vec!["a.example".to_string()]);
    }

    #[test]
    fn save_and_load() {
        let dir = std::env::temp_dir().join(format!("twb-hist-{}", std::process::id()));
        let file = dir.join("history.json");
        let mut h = History::default();
        h.record("https://x.example/", "");
        h.save(&file).unwrap();
        assert_eq!(History::load(&file).top(1), vec!["x.example".to_string()]);
        std::fs::remove_dir_all(dir).unwrap();
    }
}
