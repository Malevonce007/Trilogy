@echo off
setlocal
rem Builds dist\TrilogyMD.exe
cd /d "%~dp0"

rem "python" can be the Microsoft Store shortcut, so try the py launcher first.
set "PY="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo Python was not found. Install it from python.org, then run this again.
    exit /b 1
)
echo Using: %PY%
%PY% --version

%PY% -m pip install -q -r requirements.txt
if errorlevel 1 exit /b 1

if not exist assets\trilogymd.ico (
    echo assets\trilogymd.ico is missing.
    exit /b 1
)

%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name TrilogyMD --icon assets\trilogymd.ico --add-data "assets;assets" main.py
if errorlevel 1 exit /b 1

echo.
echo Built dist\TrilogyMD.exe
echo yt-dlp, FFmpeg and Deno are not inside the .exe: TrilogyMD offers to download them on first start.
endlocal
