//! TrilogyWB: a light web browser for Windows.
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

#[cfg(windows)]
mod app;

#[cfg(windows)]
fn main() {
    app::main();
}

#[cfg(not(windows))]
fn main() {
    eprintln!("{} {} runs on Windows only (it uses Microsoft Edge WebView2).", trilogywb::APP_NAME, trilogywb::VERSION);
    std::process::exit(1);
}
