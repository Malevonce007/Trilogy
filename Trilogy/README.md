# Trilogy

Trilogy is a small app for Windows 10 and 11 that helps your PC feel less cramped. It frees up RAM, clears out junk files, removes big leftover folders from coding projects, runs TRIM on SSDs, and turns off the things that make Windows feel heavy. It's light, and it can run quietly in the corner of the taskbar.

> To be upfront: Trilogy is covered by automated tests and a demo mode. A few parts haven't seen much use on real Windows machines yet: the tray icon, starting with Windows, automatic cleanup, Boost and the Projects tab. If anything looks off, please open an issue.

## Installing

### The easy way: download Trilogy.exe

1. Open the **Releases** page of this repo and download `Trilogy.exe` from the latest version.
2. Put the file in any folder you like, for example `Documents\Trilogy`.
3. Double-click `Trilogy.exe`. There's nothing to install.

The app isn't digitally signed yet, so Windows may show a blue "Windows protected your PC" screen. Click **More info**, then **Run anyway**. Some antivirus programs are also wary of Python apps packed into an .exe. If you'd rather be sure, use the other way below and build it yourself from code you can read.

### The other way: build it from the code

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/). During setup, tick **Add python.exe to PATH**.
2. Download this repo with **Code → Download ZIP**, then extract it.
3. Open the extracted folder, go into the `Trilogy` folder and double-click `build.bat`. Wait until it says `Built dist\Trilogy.exe`.
4. The app is in the `dist` folder.

If you want a picture on the left side of the window, save it as `assets\background.png` before running `build.bat`. You can also pick a picture later from inside the app.

## Running as administrator

Some features only work when Trilogy runs as administrator. Right-click `Trilogy.exe` and choose **Run as administrator**, or click **Restart as admin** in the bottom-left corner of the window. The current mode is shown under the logo: **Administrator** or **Standard user**.

## Using Trilogy

### Memory tab: freeing up RAM

The big ring shows how much of your RAM is in use. Press **Optimize** to free some of it. Under **Areas** you can choose what gets cleared. If you're not sure, leave the defaults as they are.

No apps are closed and no data is lost. The effect is temporary, since Windows will use the RAM again as it needs to. Optimize helps most right before you open a game or a heavy app.

Under **Automatic**, tick **Optimize when usage goes above** and fill in two numbers:
- **Percent:** for example, 85 means Trilogy cleans up on its own when RAM use goes above 85%.
- **Minutes:** for example, 5 means it runs at most once every 5 minutes.

### Cleanup tab: clearing junk files

1. Press **Scan**. Trilogy looks for junk such as temporary files, the Recycle Bin, error reports, and browser and app caches.
2. Untick anything you want to keep. Press **Details...** to see the list of files.
3. Press **Clean**.

Browser and app caches aren't ticked by default. If you write code, there's also a **Developer** group with the npm, Yarn, pip, NuGet, Go, Gradle and Cargo download caches. Those aren't ticked by default either, since your projects download them again when they need them. If you want to clear them, close the browser or app first. Browser history, logins, passwords and cookies are never touched. Deleted files don't go to the Recycle Bin.

**Automatic cleanup** is on from the start, with nothing to tick. Every 6 hours Trilogy removes junk that's safe to delete: temporary files older than a day, error reports older than a week, and old internet cache. The Recycle Bin, your Downloads folder, browser caches and files that are in use are never touched. Items that are cleaned automatically are marked **auto** in the list. To turn it off, open the **Settings** tab and untick **Clean junk files automatically**.

### Projects tab: clearing out leftovers from coding projects

This tab is for people who write code. Folders like `node_modules`, build output and caches can take up a lot of space, especially in old projects you haven't opened in a while. Your tools can make all of them again by themselves, for example with `npm install` or `cargo build`.

1. Under **Search in**, check the folders where you keep your projects. Trilogy fills in the usual ones, such as `source`, `Projects` or `Documents`. Press **Add folder...** to add one, or **Remove** to take one off the list.
2. Press **Scan**. Trilogy shows each project, when it last changed, and which folders can go, with their sizes.
3. Projects that haven't changed for 30 days or more are ticked. You can change the 30 in the **Tick projects not changed for** box. Untick anything you want to keep. Press **Open folder** to look inside first.
4. Press **Delete**, then **Yes** in the confirmation box.

Your code is never touched. A folder is only listed when Trilogy is sure it can be rebuilt: `node_modules` only when there's a `package.json` next to it, and `target` only when there's a `Cargo.toml` or `pom.xml`, for example. Python virtual environments (`.venv`) aren't ticked by default, because their packages have to be installed again. Deleted folders don't go to the Recycle Bin, and this tab never runs on its own.

### Drives tab: TRIM for SSDs

Pick a drive and press **Run TRIM**. TRIM helps an SSD stay fast. Regular hard disks are skipped, and Trilogy never defragments anything. This needs administrator rights.

### Boost tab: making Windows lighter

Tick what you want, then press **Boost**:
- **Turn off animations and transparency:** turns off window, menu and taskbar animations, fade effects and the see-through taskbar. Text stays smooth and thumbnails still show.
- **Turn off tips, ads and suggested apps:** Windows stops installing suggested apps on its own and stops showing tips and ads.
- **Use the High performance power plan:** the processor isn't slowed down to save power. On laptops this isn't ticked by default, because it uses more battery.

The **on** or **off** on the right shows the current state. Trilogy saves every original setting before changing it, so if you don't like the result, press **Undo boost** and everything goes back to how it was.

Below that is **Apps that start with Windows**, the list of apps that launch when Windows starts. The fewer apps there, the sooner Windows is ready to use. Select an app and press **Don't start**, or press **Start** to turn it back on. Nothing is uninstalled, since this works the same way as the switch in Task Manager. Changes take effect the next time you sign in to Windows. Apps marked **(admin)** can only be changed when Trilogy runs as administrator.

### Settings tab

- **Start with Windows (in the tray):** Trilogy starts with Windows and goes straight to the tray. Started this way, it runs without administrator rights.
- **Closing the window keeps Trilogy running in the tray:** the X button hides Trilogy in the tray instead of closing it, so the automatic features keep working.
- **Automatic cleanup:** turns automatic cleanup on or off, and shows the result of the last run.
- **Background:** shows or hides the picture, lets you pick your own (PNG or GIF), or go back to the default.
- **Open logs:** opens the log folder, which is handy if something goes wrong and you want to report it.

### The tray icon

When you close the window, Trilogy stays in the bottom-right corner, near the clock. Click the icon to open the window again. Right-click it for **Open Trilogy**, **Optimize now** and **Exit**. Hover over it to see current RAM use. If you can't see the icon, click the small **^** arrow on the taskbar.

## If something goes wrong

- **An error appears and Trilogy closes:** open `%LOCALAPPDATA%\Trilogy\logs` (paste that into File Explorer's address bar) and attach `crash.log` and the newest log file to an issue.
- **The old icon still shows after an update:** Windows sometimes keeps the old icon around. Delete the old shortcut and make a new one, or restart your PC.
- **You want to reset everything:** press **Undo boost** on the Boost tab, then delete the `%LOCALAPPDATA%\Trilogy` folder.

## For developers

Technical notes, how to run the tests and how the code is laid out are in [docs/DEVELOPING.md](docs/DEVELOPING.md).

## License

The code is under the MIT license, see `LICENSE`. The license doesn't cover any background picture you add yourself.
