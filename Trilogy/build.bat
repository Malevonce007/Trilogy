@echo off
setlocal
rem Builds dist\Trilogy.exe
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

if not exist assets\trilogy.ico (
    echo assets\trilogy.ico is missing.
    exit /b 1
)
if not exist assets\background.png echo Note: assets\background.png not found, the window will have no picture.

%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name Trilogy --icon assets\trilogy.ico --add-data "assets;assets" main.py
if errorlevel 1 exit /b 1

echo.
echo Built dist\Trilogy.exe
endlocal
