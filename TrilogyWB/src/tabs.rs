//! The list of tabs: their order, which one is shown, and what the tab strip displays.
//! The web views themselves live in the app; this part has no window so it can be tested.

use serde::Serialize;

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TabInfo {
    pub id: u32,
    pub title: String,
    pub url: String,
    pub favicon: String,
    pub loading: bool,
    pub can_back: bool,
    pub can_forward: bool,
    pub audio: bool,
    pub muted: bool,
    /// Ads and trackers blocked on the current page.
    pub blocked: u32,
    /// The page was closed to save memory; it loads again when the tab is shown.
    pub asleep: bool,
}

#[derive(Debug, Default)]
pub struct TabList {
    tabs: Vec<TabInfo>,
    active: Option<u32>,
    next_id: u32,
    closed: Vec<String>,
}

const MAX_CLOSED: usize = 25;

impl TabList {
    pub fn new() -> TabList {
        TabList { next_id: 1, ..Default::default() }
    }

    pub fn len(&self) -> usize {
        self.tabs.len()
    }

    pub fn is_empty(&self) -> bool {
        self.tabs.is_empty()
    }

    pub fn active(&self) -> Option<u32> {
        self.active
    }

    pub fn iter(&self) -> impl Iterator<Item = &TabInfo> {
        self.tabs.iter()
    }

    pub fn ids(&self) -> Vec<u32> {
        self.tabs.iter().map(|t| t.id).collect()
    }

    pub fn get(&self, id: u32) -> Option<&TabInfo> {
        self.tabs.iter().find(|t| t.id == id)
    }

    pub fn get_mut(&mut self, id: u32) -> Option<&mut TabInfo> {
        self.tabs.iter_mut().find(|t| t.id == id)
    }

    fn index(&self, id: u32) -> Option<usize> {
        self.tabs.iter().position(|t| t.id == id)
    }

    /// Adds a tab. With `after` it goes right after that tab (links opened from a page),
    /// otherwise at the end (the + button). Returns its id.
    pub fn add(&mut self, url: &str, after: Option<u32>, select: bool) -> u32 {
        let id = self.next_id;
        self.next_id += 1;
        let tab = TabInfo { id, url: url.to_string(), loading: true, ..Default::default() };
        match after.and_then(|a| self.index(a)) {
            Some(i) => {
                // after the opener and any tabs it already opened next to it
                self.tabs.insert(i + 1, tab);
            }
            None => self.tabs.push(tab),
        }
        if select || self.active.is_none() {
            self.active = Some(id);
        }
        id
    }

    /// Closes a tab and returns the tab shown now: the one to its right, or else to its left.
    pub fn close(&mut self, id: u32) -> Option<u32> {
        let Some(i) = self.index(id) else { return self.active };
        let tab = self.tabs.remove(i);
        if crate::config::is_web_url(&tab.url) {
            self.closed.push(tab.url);
            if self.closed.len() > MAX_CLOSED {
                self.closed.remove(0);
            }
        }
        if self.active == Some(id) {
            self.active = self.tabs.get(i).or_else(|| i.checked_sub(1).and_then(|j| self.tabs.get(j))).map(|t| t.id);
        }
        self.active
    }

    /// The address of the most recently closed tab, for Ctrl+Shift+T.
    pub fn reopen_closed(&mut self) -> Option<String> {
        self.closed.pop()
    }

    pub fn select(&mut self, id: u32) -> bool {
        if self.index(id).is_some() {
            self.active = Some(id);
            true
        } else {
            false
        }
    }

    /// The next (or with `back`, the previous) tab, wrapping around.
    pub fn neighbour(&self, back: bool) -> Option<u32> {
        let i = self.index(self.active?)?;
        let n = self.tabs.len();
        let j = if back { (i + n - 1) % n } else { (i + 1) % n };
        Some(self.tabs[j].id)
    }

    /// Ctrl+1..8 picks that tab, Ctrl+9 the last one.
    pub fn by_number(&self, number: usize) -> Option<u32> {
        if number == 9 {
            return self.tabs.last().map(|t| t.id);
        }
        self.tabs.get(number.checked_sub(1)?).map(|t| t.id)
    }

    /// Moves a tab to a new place in the strip.
    pub fn move_to(&mut self, id: u32, to: usize) {
        if let Some(i) = self.index(id) {
            let tab = self.tabs.remove(i);
            let to = to.min(self.tabs.len());
            self.tabs.insert(to, tab);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn order(list: &TabList) -> Vec<u32> {
        list.ids()
    }

    #[test]
    fn adding_and_selecting() {
        let mut t = TabList::new();
        let a = t.add("https://a.example/", None, false);
        assert_eq!(t.active(), Some(a), "the first tab is shown even if not asked");
        let b = t.add("https://b.example/", None, true);
        let c = t.add("https://c.example/", Some(a), false);
        assert_eq!(order(&t), vec![a, c, b], "a link opens right of its page");
        assert_eq!(t.active(), Some(b));
        assert!(t.select(c));
        assert!(!t.select(99));
        assert_eq!(t.get(c).unwrap().url, "https://c.example/");
    }

    #[test]
    fn closing_picks_the_right_neighbour_then_left() {
        let mut t = TabList::new();
        let a = t.add("https://a.example/", None, true);
        let b = t.add("https://b.example/", None, true);
        let c = t.add("https://c.example/", None, true);
        t.select(b);
        assert_eq!(t.close(b), Some(c));
        assert_eq!(t.close(c), Some(a));
        t.add("https://d.example/", None, false);
        assert_eq!(t.close(99), Some(a), "closing an unknown tab changes nothing");
        assert_eq!(t.len(), 2);
    }

    #[test]
    fn closing_a_background_tab_keeps_the_shown_one() {
        let mut t = TabList::new();
        let a = t.add("https://a.example/", None, true);
        let b = t.add("https://b.example/", None, false);
        assert_eq!(t.close(b), Some(a));
        assert_eq!(t.close(a), None);
        assert!(t.is_empty());
    }

    #[test]
    fn reopening_closed_tabs() {
        let mut t = TabList::new();
        let a = t.add("https://a.example/", None, true);
        let s = t.add("https://twbapp.localhost/start", None, true);
        t.close(a);
        t.close(s);
        assert_eq!(t.reopen_closed().as_deref(), Some("https://a.example/"), "start pages aren't remembered");
        assert_eq!(t.reopen_closed(), None);
    }

    #[test]
    fn cycling_numbers_and_moving() {
        let mut t = TabList::new();
        let a = t.add("https://a.example/", None, true);
        let b = t.add("https://b.example/", None, false);
        let c = t.add("https://c.example/", None, false);
        assert_eq!(t.neighbour(false), Some(b));
        assert_eq!(t.neighbour(true), Some(c), "wraps to the end");
        assert_eq!(t.by_number(2), Some(b));
        assert_eq!(t.by_number(9), Some(c));
        assert_eq!(t.by_number(0), None);
        assert_eq!(t.by_number(7), None);
        t.move_to(a, 10);
        assert_eq!(order(&t), vec![b, c, a]);
    }
}
