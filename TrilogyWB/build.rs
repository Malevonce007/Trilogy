// Puts the TrilogyWB icon and version details into TrilogyWB.exe. On other systems (or if the
// Windows resource tools are missing) the program still builds, just without the icon.
//
// For a MinGW (windows-gnu) build it also finds the WebView2Loader.dll that ships with
// webview2-com-sys, so the program can carry it inside TrilogyWB.exe (see src/app/loader.rs).
// MSVC builds link the loader statically and need none of this.
use std::path::PathBuf;

fn main() {
    println!("cargo:rerun-if-changed=assets/trilogywb.ico");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo::rustc-check-cfg=cfg(twb_embed_loader)");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let mut res = winresource::WindowsResource::new();
    res.set_icon_with_id("assets/trilogywb.ico", "1");
    res.set("ProductName", "TrilogyWB");
    res.set("FileDescription", "TrilogyWB web browser");
    res.set("LegalCopyright", "Copyright (c) 2026 Malevonce007");
    if let Err(e) = res.compile() {
        println!("cargo:warning=could not add the icon: {e}");
    }

    if std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("gnu") {
        match find_loader_dll() {
            Some(dll) => {
                println!("cargo:rustc-cfg=twb_embed_loader");
                println!("cargo:rustc-env=TWB_LOADER_DLL={}", dll.display());
            }
            None => println!(
                "cargo:warning=WebView2Loader.dll not found; TrilogyWB.exe will need it beside it"
            ),
        }
    }
}

fn find_loader_dll() -> Option<PathBuf> {
    let arch = match std::env::var("CARGO_CFG_TARGET_ARCH").ok()?.as_str() {
        "x86_64" => "x64",
        "x86" => "x86",
        "aarch64" => "arm64",
        _ => return None,
    };
    let cargo_home = std::env::var_os("CARGO_HOME").map(PathBuf::from).or_else(|| {
        std::env::var_os("HOME")
            .or_else(|| std::env::var_os("USERPROFILE"))
            .map(|h| PathBuf::from(h).join(".cargo"))
    })?;
    let mut found: Vec<PathBuf> = Vec::new();
    for registry in std::fs::read_dir(cargo_home.join("registry").join("src")).ok()?.flatten() {
        for krate in std::fs::read_dir(registry.path()).into_iter().flatten().flatten() {
            let name = krate.file_name().to_string_lossy().into_owned();
            if name.starts_with("webview2-com-sys-0.39") {
                let dll = krate.path().join(arch).join("WebView2Loader.dll");
                if dll.is_file() {
                    found.push(dll);
                }
            }
        }
    }
    found.sort();
    found.pop()
}
