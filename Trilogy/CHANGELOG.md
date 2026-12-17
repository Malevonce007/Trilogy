# Changelog

## 1.5.0
- New Projects tab: finds big folders that programming tools make again by themselves, inside the folders you choose, and deletes the ones you tick
  - node_modules, Next.js, Nuxt, SvelteKit, Parcel, Turborepo and Angular caches, Rust and Maven `target`, Gradle `build`, .NET `bin` and `obj`, Dart and Flutter build folders, `__pycache__`, pytest, mypy and Ruff caches, tox and Python virtual environments
  - a folder is only listed when the file that proves what it is sits next to it (node_modules needs package.json, `target` needs Cargo.toml or pom.xml, and so on)
  - shows when each project last changed; projects untouched for 30 days or more (you can change this) are ticked, virtual environments never are
  - links inside a folder are removed as links, what they point to is never touched; every rule is checked again right before deleting
- Cleanup: new Developer group with the npm, Yarn, pip, NuGet, Go, Gradle and Cargo download caches (never ticked by default, never cleaned automatically)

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
