@echo off
setlocal
rem Builds TrilogyWB.exe
cd /d "%~dp0"

where cargo >nul 2>&1
if errorlevel 1 (
    echo Rust was not found. Install it from https://rustup.rs, then run this again.
    exit /b 1
)
cargo --version

cargo test --lib
if errorlevel 1 exit /b 1

cargo build --release
if errorlevel 1 exit /b 1

copy /y target\release\TrilogyWB.exe TrilogyWB.exe >nul
echo.
echo Built TrilogyWB.exe
endlocal
