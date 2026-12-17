//! Profiles, like Chrome's: each has its own sign-ins (so its own Google account), bookmarks,
//! settings and tabs, in its own folder. Each profile opens in its own window.

use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::paths::{DEFAULT_PROFILE, profile_slug};

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Profiles {
    /// The profiles besides the default one, in the order they were added.
    pub names: Vec<String>,
}

impl Profiles {
    pub fn load(path: &Path) -> Profiles {
        let mut p: Profiles = std::fs::read_to_string(path).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
        let mut seen = std::collections::HashSet::new();
        seen.insert(profile_slug(DEFAULT_PROFILE));
        p.names.retain(|n| valid_name(n) && seen.insert(profile_slug(n)));
        p
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        crate::paths::write_atomic(path, &serde_json::to_vec_pretty(self).expect("profiles serialize"))
    }

    /// Every profile, the default one first.
    pub fn all(&self) -> Vec<String> {
        std::iter::once(DEFAULT_PROFILE.to_string()).chain(self.names.iter().cloned()).collect()
    }

    pub fn contains(&self, name: &str) -> bool {
        name == DEFAULT_PROFILE || self.names.iter().any(|n| n == name)
    }

    /// Adds a profile and gives its cleaned name, or says why it can't be added.
    pub fn add(&mut self, name: &str) -> Result<String, String> {
        let name = name.trim().to_string();
        if !valid_name(&name) {
            return Err("Give the profile a name of up to 30 letters".into());
        }
        if self.all().iter().any(|n| profile_slug(n) == profile_slug(&name)) {
            return Err("There is already a profile with that name".into());
        }
        if self.names.len() >= 20 {
            return Err("There can be at most 20 profiles".into());
        }
        self.names.push(name.clone());
        Ok(name)
    }

    pub fn remove(&mut self, name: &str) -> bool {
        let before = self.names.len();
        self.names.retain(|n| n != name);
        self.names.len() != before
    }
}

fn valid_name(name: &str) -> bool {
    let n = name.trim();
    !n.is_empty() && n.chars().count() <= 30 && !n.chars().any(|c| c.is_control() || matches!(c, '"' | '\\' | '/' | '<' | '>'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn adding_and_removing() {
        let mut p = Profiles::default();
        assert_eq!(p.all(), ["Default"]);
        assert_eq!(p.add("  Work ").unwrap(), "Work");
        assert!(p.add("work").is_err(), "same folder");
        assert!(p.add("default").is_err());
        assert!(p.add("").is_err());
        assert!(p.add("a/b").is_err());
        assert!(p.add(&"x".repeat(31)).is_err());
        p.add("Second Account").unwrap();
        assert_eq!(p.all(), ["Default", "Work", "Second Account"]);
        assert!(p.contains("Work") && p.contains("Default") && !p.contains("Other"));
        assert!(p.remove("Work"));
        assert!(!p.remove("Default"));
        assert_eq!(profile_slug("Second Account"), "second-account");
        assert_eq!(profile_slug("../.."), "profile");
    }
}
