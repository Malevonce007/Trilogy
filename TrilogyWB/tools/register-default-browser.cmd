@echo off
rem Tells Windows that TrilogyWB is a browser, for this Windows user only, then opens the page to pick it.
rem Keep this file next to TrilogyWB.exe.
setlocal
set "EXE=%~dp0TrilogyWB.exe"
if not exist "%EXE%" (
  echo TrilogyWB.exe is not in this folder. Put this file next to TrilogyWB.exe and run it again.
  pause
  exit /b 1
)
set "C=HKCU\Software\Clients\StartMenuInternet\TrilogyWB"
set "P=HKCU\Software\Classes\TrilogyWBHTML"
set FAIL=0
reg add "%P%" /ve /d "TrilogyWB HTML Document" /f >nul || set FAIL=1
reg add "%P%\Application" /v ApplicationName /d "TrilogyWB" /f >nul || set FAIL=1
reg add "%P%\Application" /v ApplicationIcon /d "\"%EXE%\",0" /f >nul || set FAIL=1
reg add "%P%\DefaultIcon" /ve /d "\"%EXE%\",0" /f >nul || set FAIL=1
reg add "%P%\shell\open\command" /ve /d "\"%EXE%\" \"%%1\"" /f >nul || set FAIL=1
for %%E in (.htm .html .shtml .xht .xhtml) do reg add "HKCU\Software\Classes\%%E\OpenWithProgids" /v TrilogyWBHTML /d "" /f >nul
reg add "%C%" /ve /d "TrilogyWB" /f >nul || set FAIL=1
reg add "%C%\DefaultIcon" /ve /d "\"%EXE%\",0" /f >nul || set FAIL=1
reg add "%C%\shell\open\command" /ve /d "\"%EXE%\"" /f >nul || set FAIL=1
reg add "%C%\Capabilities" /v ApplicationName /d "TrilogyWB" /f >nul || set FAIL=1
reg add "%C%\Capabilities" /v ApplicationDescription /d "A light web browser for watching and browsing" /f >nul || set FAIL=1
reg add "%C%\Capabilities" /v ApplicationIcon /d "\"%EXE%\",0" /f >nul || set FAIL=1
reg add "%C%\Capabilities\StartMenu" /v StartMenuInternet /d "TrilogyWB" /f >nul || set FAIL=1
for %%E in (.htm .html .shtml .xht .xhtml) do reg add "%C%\Capabilities\FileAssociations" /v %%E /d TrilogyWBHTML /f >nul
for %%L in (http https microsoft-edge) do reg add "%C%\Capabilities\URLAssociations" /v %%L /d TrilogyWBHTML /f >nul
reg add "HKCU\Software\RegisteredApplications" /v TrilogyWB /d "Software\Clients\StartMenuInternet\TrilogyWB\Capabilities" /f >nul || set FAIL=1
if "%FAIL%"=="1" (
  echo Windows did not save all of it. Take a screenshot of this window to report the problem.
  pause
  exit /b 1
)
echo Done. Windows knows TrilogyWB now. In the window that opens, pick TrilogyWB as the web browser.
start "" "ms-settings:defaultapps?registeredAppUser=TrilogyWB"
pause
