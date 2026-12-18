//! TrilogyWB: a light web browser for Windows.
//!
//! The parts that don't need a window (settings, the address bar, bookmarks, the ad blocker,
//! tabs, extensions) live in this library so they can be tested on any system. The window
//! itself is in `src/app`, which only builds on Windows.

pub mod blocker;
pub mod bookmarks;
pub mod config;
pub mod dns;
pub mod downloads;
pub mod extensions;
pub mod fastdl;
pub mod history;
pub mod internal;
pub mod launch;
pub mod paths;
pub mod profiles;
pub mod protocol;
pub mod relay;
pub mod suggest;
pub mod tabs;
pub mod tor;
pub mod urlbar;

/// Shown in the window title and the About section.
pub const APP_NAME: &str = "TrilogyWB";
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
