# TrilogyCH

TrilogyCH is a small app for Windows 10 and 11 that checks the health of the **SSDs, hard disks and RAM**
in your laptop or PC. It also estimates how many more years your SSD should last, and shows how warm
your drives are.

Every number comes straight from the device's own reports, not guesswork. TrilogyCH only **reads**: it
never deletes, changes or writes anything on your drives.

## Installing

1. Open the **Releases** page of this repo (on the right side of the GitHub page).
2. Download **TrilogyCH.exe** from the latest release.
3. Double-click the file. There's nothing to install, the app just starts.

Two things may pop up the first time you open it:

- **"Windows protected your PC"**: this is normal for small apps that don't have a paid certificate.
  Click **More info**, then **Run anyway**.
- **An administrator prompt**: click **Yes**. Windows only hands drive health data to apps running as
  administrator. Without it, most of the numbers can't be read.

To remove TrilogyCH, just delete the .exe. Its settings and logs live in `%LOCALAPPDATA%\TrilogyCH`, and
you can delete that folder too.

## Using TrilogyCH

The app has four tabs. The **Refresh** button reads everything again.

### Drives (SSDs and hard disks)

Pick a drive at the top. You'll see:

- **The ring**: the remaining life the SSD reports about itself. 100% means it's like new. Hard disks don't
  report this number, so for them you only see their condition.
- **Status**:
  - **Good**: no signs of trouble.
  - **Caution**: something worth keeping an eye on, such as a few bad sectors or a drive that often runs
    too hot. It's a good idea to back up important files.
  - **Bad**: the drive itself reports damage. Back up now and get a replacement ready.
  - **No health data**: the data couldn't be read. The app explains why.
- **How long it should last**: an estimate of how many more years the SSD should keep going. It's always
  a range, such as "8 to 11 years", and it's based on how much data you write each day. There are also
  three example workloads:
  - **Light** (10 GB a day): browsing, office work, streaming
  - **Normal** (25 GB a day): school or work, plus app and game updates
  - **Heavy** (75 GB a day): installing big games often, video editing, large downloads

  The estimate gets more accurate if you open the app now and then over a few days, because TrilogyCH can
  then measure how you actually use the drive.

Keep in mind that this estimate only counts wear from writing data. An SSD can also fail suddenly because
of a power problem or another faulty part, and no app can predict that. So keep backing up.

### Memory (RAM)

Shows the RAM that's installed, its speed, and whether any errors have been recorded. RAM doesn't wear out
the way an SSD does, so there's **no estimate in years** here, only its health.

Most laptops can't detect bad RAM by themselves. That's why there's a **Test memory...** button that opens
Windows Memory Diagnostic. The test runs while your laptop restarts and takes about 10 to 30 minutes, so
save your work first. The result shows up on this tab afterwards.

### Temperature

Shows the temperature of each drive, updated every 10 seconds while this tab is open. The yellow line
marks where it starts getting hot and the red line marks the danger point. If a drive reports its own
limits, those are used instead.

**RAM temperature** can only be shown while [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
(free) is running and your RAM actually has a temperature sensor. Windows itself can't read RAM
temperature, and many laptop RAM modules have no sensor. If it can't be read, TrilogyCH says so plainly
instead of showing a made-up number.

### Settings

Here you can change or hide the background picture, open the log folder, and restart the app as
administrator.

The **Save report...** button on the Drives tab saves all the results to a text file. That's handy if you
want to send them to a friend or a technician.

## What hasn't been tested yet

TrilogyCH has been tested with sample data, but it **hasn't been tried on many real Windows laptops yet**.
Some drives also don't hand their data to Windows at all, for example drives in a USB enclosure, laptops
using Intel RST/RAID, or drives using a special driver from their maker. If anything looks off, open an
issue on GitHub and attach the file from Save report.

## Building it yourself

You'll need [Python](https://www.python.org/downloads/) 3.10 or newer.

1. Download this repo (**Code**, then **Download ZIP**) and extract it.
2. Go into the **TrilogyCH** folder and double-click **build.bat**.
3. The result is in `dist\TrilogyCH.exe`.

A demo mode with sample data runs on any computer:

    set TRILOGYCH_DEMO=1
    py main.py

Tests: `py -m pip install -r requirements-dev.txt`, then `py -m pytest`.

The background picture isn't included in the repo because it's someone else's artwork. Put your own in
`assets\background.png`, or pick one from the Settings tab.

The full technical details (where every number comes from and how the estimate is worked out) are in
[docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md).

## License

MIT, see [LICENSE](LICENSE).
