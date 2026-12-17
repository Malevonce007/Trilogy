//! Sites visited, so the address bar can finish typing them (`you` → `youtube.com`).
//! Only host names, a visit count and the time of the last visit are kept, never full addresses.

use std::collections::HashMap;
use std::path::Path;

use serde::{Deserialize, Serialize};

const MAX_HOSTS: usize = 400;

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct History {
    visits: HashMap<String, u32>,
    /// When each site was last visited, in seconds since 1970 (older files don't have it).
    #[serde(default)]
    last: HashMap<String, u64>,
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

    pub fn len(&self) -> usize {
        self.visits.len()
    }

    pub fn is_empty(&self) -> bool {
        self.visits.is_empty()
    }

    pub fn clear(&mut self) {
        self.visits.clear();
        self.last.clear();
    }

    /// Forgets the sites visited at or after `since` (seconds since 1970), like Chrome's
    /// "Clear browsing data" with a time range. Sites with no known visit time are older.
    pub fn clear_since(&mut self, since: u64) {
        let gone: Vec<String> = self.last.iter().filter(|(_, t)| **t >= since).map(|(h, _)| h.clone()).collect();
        for h in gone {
            self.visits.remove(&h);
            self.last.remove(&h);
        }
    }

    /// Counts a visit to the site of `url`.
    pub fn record(&mut self, url: &str) {
        if !crate::config::is_web_url(url) {
            return;
        }
        let Some(host) = crate::blocker::host_of(url) else { return };
        let host = host.trim_start_matches("www.").to_string();
        self.record_at(host, now_secs());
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
        h.record("https://www.youtube.com/watch?v=1");
        h.record("https://youtube.com/");
        h.record("https://www.example.com/home");
        h.record("https://twbapp.localhost/start");
        h.record("javascript:alert(1)");
        assert_eq!(h.top(5), vec!["youtube.com".to_string(), "example.com".to_string()]);
        h.clear();
        assert!(h.is_empty());
    }

    #[test]
    fn keeps_a_bounded_list() {
        let mut h = History::default();
        h.record("https://keep.example/");
        h.record("https://keep.example/");
        for i in 0..(MAX_HOSTS + 20) {
            h.record(&format!("https://site{i}.example/"));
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
        h.record("https://x.example/");
        h.save(&file).unwrap();
        assert_eq!(History::load(&file).top(1), vec!["x.example".to_string()]);
        std::fs::remove_dir_all(dir).unwrap();
    }
}
