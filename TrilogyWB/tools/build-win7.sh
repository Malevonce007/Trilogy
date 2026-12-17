#!/bin/sh
# Builds TrilogyWB-win7.exe for Windows 7 and 8.1 (MinGW, nightly Rust). Windows 10 and 11 use
# the normal build (cargo build --release).
# Needs: rustup toolchain install nightly --component rust-src, and x86_64-w64-mingw32-gcc.
set -e
CROSS_COMPILE="${CROSS_COMPILE:-x86_64-w64-mingw32-}" cargo +nightly build --release -Z build-std=std,panic_unwind --target x86_64-win7-windows-gnu
exe=target/x86_64-win7-windows-gnu/release/TrilogyWB.exe
mkdir -p dist && cp "$exe" dist/TrilogyWB-win7.exe
# The windows crate imports three COM memory functions from combase.dll, which Windows 7 lacks;
# ole32.dll has them on every Windows version.
python3 - <<'PY'
p = 'dist/TrilogyWB-win7.exe'
b = bytearray(open(p, 'rb').read())
needle = b'combase.dll\x00'
i = bytes(b).find(needle)
if i >= 0:
    b[i:i + len(needle)] = b'ole32.dll\x00\x00\x00'
    open(p, 'wb').write(b)
PY
echo "dist/TrilogyWB-win7.exe is ready"
