# Changelog

## 1.4.1
- New logo: white geometric wings on a black background, used for the app, window, taskbar and tray icon
- tools/make_icons.py also accepts a dark logo on a light background and turns it white

## 1.4.0
- New Boost tab to make Windows lighter. Tick what you want and press Boost:
  - turn off animations and transparency (text smoothing and thumbnails stay on)
  - turn off tips, ads and suggested apps that Windows installs by itself
  - High performance power plan (unticked by default on laptops)
- Every value is read before it is changed and saved in boost-backup.json; Undo boost puts it all back
- Apps that start with Windows: switch them off or on with the same switch Task Manager uses; nothing is uninstalled

## 1.3.1
- Fix: a threshold or gap typed into the Automatic boxes on the Memory tab was ignored until an arrow was clicked. Typed values now apply as soon as they're valid; out-of-range values are corrected on Enter or when leaving the box

## 1.3.0
- Automatic cleanup, on by default: every 6 hours it removes old temp files, old error reports and the legacy internet cache. Recycle Bin, Downloads, browser and app caches stay manual
- Settings tab: switch for automatic cleanup and the result of the last run

## 1.2.1
- Fix a possible "Fatal Error: alloc: invalid block" crash: Python's garbage collector now only runs on the UI thread, Tk images are freed before the window closes, and the app exits without tearing Tcl down
- Window icon is set through Windows itself instead of Tk's .ico reader; the .ico now uses BMP entries
- Tray icon clicks work when Trilogy runs as administrator
- A hard crash writes every thread's stack to logs\crash.log

## 1.2.0
- Renamed from RamSweep to Trilogy; old settings are copied over on first run
- Tray icon: closing the window keeps it running (and Automatic working); menu with Open, Optimize now, Exit
- Start with Windows option (per-user Run key, off by default), starts hidden in the tray
- Only one copy runs at a time
- New dark look with an emblem icon and an optional background picture
- Settings tab: startup, tray, background picture, logs
- build.bat uses the `py` launcher when `python` isn't available, and packs the icon and assets

## 1.1.0
- Memory: file cache, modified list, standby list (full or low-priority) and page combining, on top of working set trimming
- Memory: free / standby / modified breakdown when running as admin
- Memory: optional auto-optimize above a usage threshold
- Cleanup: crash dumps, legacy internet cache, GPU shader caches, Windows Update downloads, Delivery Optimization cache
- Cleanup: Vivaldi, Opera, Steam, Spotify and Discord caches
- Settings are remembered between runs
- English UI, smaller window

## 1.0.0
- First version
