# Trilogy: technical notes

The user guide is README.md in this folder. This file is for people who build or change the code.

Small memory optimizer and junk cleaner for Windows 10/11. It sits in the tray, frees RAM on demand or
automatically, cleans known junk folders and runs TRIM on SSDs. Pure Python + tkinter, no third-party
packages at runtime.

## Memory

The ring shows physical memory in use. **Optimize** runs whichever of these are ticked under *Areas*:

| Area | What it does | Admin |
|---|---|---|
| Process working sets | `EmptyWorkingSet` on every process that can be opened | no |
| System file cache | shrinks the file cache (`SetSystemFileCacheSize`) | yes |
| Modified page list | writes modified pages to disk so they can be reused | yes |
| Standby list | drops cached pages (same as RAMMap's *Empty Standby List*) | yes |
| Low-priority standby list | only the low-priority part of the standby list | yes |
| Combine memory pages | merges identical pages (Windows 8.1+) | yes |

No process is closed and nothing is lost; trimmed pages are read back in when they're needed. Windows manages memory well on its own, so the gain is temporary. It's most useful right before starting something heavy.

When running as admin the panel also shows the free, standby and modified lists.

*Automatic* runs Optimize when usage goes above a threshold, at most once every N minutes.

## Cleanup

Scan, untick what you want to keep, check **Details...** if you like, then **Clean**.

- **System:** temp files (older than 24 h), Windows temp (admin), Recycle Bin, error reports, crash dumps, legacy internet cache, thumbnail cache, GPU shader caches, Windows Update downloads (admin), Delivery Optimization cache (admin)
- **Browsers:** Chrome, Edge, Brave, Vivaldi, Opera, Firefox. Cache folders only; history, cookies, passwords and sessions are not touched
- **Apps:** Steam web cache, Spotify cache, Discord cache
- **Developer:** npm, Yarn, pip, NuGet HTTP, Go build, Gradle and Cargo download caches

Only items found on the machine are listed. Browser and app caches are unticked by default; close the program first or most of its files will be skipped as in use.

### Automatic cleanup

On by default, nothing to tick. Every 6 hours (first run 10 minutes after Trilogy starts) it removes only junk that is always safe to delete:

- temporary files older than a day, plus Windows temp when running as admin
- error reports older than a week
- legacy internet cache older than 3 days

It never touches the Recycle Bin, Downloads, browser or app caches, crash dumps, thumbnail and shader caches, Windows Update files, or files that are in use. Those stay manual. Items cleaned automatically are marked "auto" in the list. The last run is shown under the list and in **Settings**; untick **Clean junk files automatically** in **Settings** to turn it off. It runs while Trilogy is open or in the tray.

How deletion is kept safe:

- only the folders above are scanned, and a folder that is a drive root, a profile folder, `Windows`, `Program Files`, `AppData` etc. (or contains one) is refused even if it somehow ended up in the list
- symlinks and junctions are never followed
- every file is re-checked right before deletion (still a regular file, still inside its folder)
- files in use are skipped, never forced
- each deleted or skipped file is logged to `%LOCALAPPDATA%\Trilogy\logs`

Deleted files do not go to the Recycle Bin.

## Projects

Finds big folders that programming tools rebuild by themselves, inside the folders listed under *Search in*
(by default the usual code folders in the profile: `source`, `Projects`, `dev`, `code`, `repos`, `Documents`,
`Desktop` and a few more that exist). **Scan**, untick what you want to keep, **Delete**.

| Folder | Listed only when next to it there is |
|---|---|
| `node_modules`, `.next`, `.nuxt`, `.svelte-kit`, `.parcel-cache`, `.turbo` | `package.json` |
| `.angular` | `angular.json` |
| `target` | `Cargo.toml` (Rust) or `pom.xml` (Maven) |
| `build`, `.gradle` | `build.gradle(.kts)` or `settings.gradle(.kts)` |
| `bin`, `obj` | a `.csproj`, `.fsproj` or `.vbproj` |
| `.dart_tool`, `build` | `pubspec.yaml` |
| `.tox` | `pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt` or `tox.ini` |
| `__pycache__` | nothing, but it must hold only `.pyc` files |
| `.pytest_cache`, `.mypy_cache`, `.ruff_cache` | nothing |
| `.venv`, `venv` | `pyvenv.cfg` inside; never ticked by default |

Junk found below a project folder (one with `package.json`, `Cargo.toml`, `.git` and so on) is listed under
that project. *Last change* is the newest change to the project's own top-level files, so running
`npm install` doesn't make an old project look new. Projects untouched for at least the number of days in
*Tick projects not changed for* (30 by default) are ticked.

How deletion is kept safe:

- the search never goes into `.git`, `AppData`, system or program folders, links or junctions, and stops
  8 levels below a chosen folder; a drive root, `C:\Users` or a system folder can't be chosen
- right before deleting, each folder is checked again: still a plain folder, still inside the chosen folder,
  not a protected folder, and the file next to it that proves what it is still there
- links inside a folder (pnpm and npm workspaces use them) are removed as links; what they point to is
  never touched
- files in use are skipped, never forced; everything is logged

Nothing on this tab runs automatically. The download caches of the tools themselves (npm, Yarn, pip, NuGet,
Go, Gradle, Cargo) are in the *Developer* group of **Cleanup**, unticked by default and never automatic.

## Drives

Runs `Optimize-Volume -ReTrim` on the selected drive. Drives reported as HDD are skipped. Trilogy never defragments anything. Needs admin.

## Boost

Makes Windows lighter. Tick what you want and press **Boost**:

- **Turn off animations and transparency:** window, menu and taskbar animations, fades, the pointer shadow and the see-through taskbar. Text smoothing and thumbnails stay on.
- **Turn off tips, ads and suggested apps:** Windows stops installing suggested apps by itself and stops showing tips in Start, Settings and on the lock screen.
- **High performance power plan:** the processor doesn't slow down to save power. Unticked by default on laptops because it uses more battery. Some PCs don't have this plan; Trilogy says so and changes nothing.

Every value is read before it is changed and kept in `%LOCALAPPDATA%\Trilogy\boost-backup.json`. **Undo boost** puts back exactly what was there. Only per-user settings and the power plan are touched: no services, no deletions, no admin needed.

**Apps that start with Windows** lists programs from the Run keys and Startup folders. **Don't start** switches one off the same way Task Manager does, so the app stays installed and can be switched back on here or in Task Manager. Apps set up for all users need Restart as admin. Changes count from the next sign-in.

## Tray and startup

Closing the window keeps Trilogy running in the notification area (next to the clock), so *Automatic*
keeps working. Click the icon to open the window; right-click it for **Open Trilogy**, **Optimize now**
and **Exit**. Hovering shows the current RAM usage. If you'd rather have the close button quit, untick
*Closing the window keeps Trilogy running in the tray* under **Settings**.

**Settings → Start with Windows** adds a `Trilogy` entry to
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (your account only, off by default). Trilogy then
starts hidden in the tray. Windows starts programs from that key without admin rights, so the admin-only
memory areas are skipped until you pick **Restart as admin**. Unticking the option removes the entry.

Only one copy runs at a time; starting it again brings the open window to the front.

## Icon and background

The icon is `assets/trilogy.ico` (16 to 256 px): the white wings logo on a black background. To use another
logo, run `py tools/make_icons.py logo.png` (needs Pillow). A dark logo on a light background is turned white,
and the icon always gets a black background.

The window shows a picture in the left column and a dark, blurred copy of it behind the panels. Trilogy
looks for it in this order:

1. a picture you picked under **Settings → Choose picture...** (copied to `%LOCALAPPDATA%\Trilogy`)
2. `assets\background.png` next to `Trilogy.exe` or `main.py`
3. the copy built into the .exe

Without one the window is plain dark. Tk only reads PNG and GIF. For a picture that fits the layout,
prepare it once:

```bat
py -m pip install Pillow
py tools\make_background.py path\to\picture.jpg --focus-x 0.5
```

`--focus-x` (0 to 1) is the horizontal position of the part to keep in view, usually a face.

**`assets/background.png` is ignored by git.** Background art usually belongs to someone else, so it
stays out of the repository unless you have the right to share it. Each person who clones the repo puts
their own picture there. Note that `build.bat` packs whatever is in `assets\` into the .exe, so don't
publish a build that contains art you can't share.

## Running from source

```bat
py main.py
```

Python 3.10+ from python.org (it includes Tcl/Tk and the `py` launcher). If `python` opens the Microsoft
Store, use `py` as shown here. Some areas need admin; use **Restart as admin** in the left column or under
**Settings**. `py main.py --minimized` starts straight into the tray.

Settings are stored in `%LOCALAPPDATA%\Trilogy\settings.json`. Settings from RamSweep 1.1 are copied over
on the first run.

## Building the .exe

```bat
cd path\to\trilogy
build.bat
```

`build.bat` uses `py -3` when it works and falls back to `python`. It installs PyInstaller and builds
`dist\Trilogy.exe` with the icon and the `assets` folder inside. The same steps by hand:

```bat
py -m pip install -r requirements.txt
py -m PyInstaller --noconfirm --clean --onefile --windowed --name Trilogy --icon assets\trilogy.ico --add-data "assets;assets" main.py
```

If an antivirus complains about the one-file build, replace `--onefile` with `--onedir` in `build.bat`.

The GitHub Actions workflow runs the tests on Windows and uploads the .exe as an artifact on every push.
That build has no background picture, because the picture isn't in the repository.

## Tests

```bat
py -m pip install -r requirements-dev.txt
py -m pytest
```

The tests use temp folders and fake Win32 APIs, so they also run on Linux/macOS. To look at the UI without Windows:

```bash
TRILOGY_DEMO=1 python3 main.py
```

The demo has no tray icon and only deletes sample files it creates itself.

## Layout

```
main.py
build.bat
assets/
  trilogy.ico, icon.png, emblem.png
  background.png      your picture (not in git)
tools/
  make_icons.py       emblem -> icons
  make_background.py  picture -> background.png
trilogy/
  app.py        window
  theme.py      dark style
  tray.py       notification-area icon
  autostart.py  Run key entry
  instance.py   single copy
  backend.py    real and demo backends
  memory.py     status and optimize pass
  cleanup.py    junk targets, scan, delete
  projects.py   project junk folders (node_modules, build output), scan, delete
  boost.py      Boost tweaks with backup and undo, startup apps
  trim.py       Optimize-Volume wrapper
  winapi.py     ctypes bindings
  settings.py   settings.json
  log.py, util.py
tests/
```

## License

Code: MIT, see `LICENSE`. The license does not cover a background picture you add.
