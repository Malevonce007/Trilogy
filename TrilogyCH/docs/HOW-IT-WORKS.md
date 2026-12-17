# How TrilogyCH works (technical notes)

Health checker for the SSDs, hard drives and memory (RAM) in a Windows 10/11 PC or laptop. It reads the
drives' own SMART / NVMe health data, gives a plain verdict, and for SSDs estimates how many years of
writing are left at a few levels of use. It has the same dark look as Trilogy. Pure Python + tkinter, no
third-party packages at runtime.

TrilogyCH only reads. It never writes to a drive, never runs a drive self-test and never changes a setting.

## Drives

Pick a drive at the top. The ring shows the life left that the drive itself reports (100% = new), or a
word when the drive has no wear counter (hard drives, some SSDs).

### Where the numbers come from

| Drive | Read with | What TrilogyCH uses |
|---|---|---|
| NVMe SSD | NVMe SMART / Health log (page 02h) and Identify Controller, through `IOCTL_STORAGE_QUERY_PROPERTY` | Critical Warning bits, Available Spare vs. its threshold, Percentage Used, Data Units Written/Read, Power-On Hours, Unsafe Shutdowns, Media and Data Integrity Errors, time over the warning and critical temperature, temperature vs. the drive's own WCTEMP/CCTEMP |
| SATA SSD / HDD | ATA SMART through `IOCTL_ATA_PASS_THROUGH` (falls back to `SMART_RCV_DRIVE_DATA`) | SMART RETURN STATUS, every attribute against the maker's threshold, Device Statistics log (Percentage Used Endurance Indicator, written sectors, power-on hours, temperature), raw counts of reallocated, pending and uncorrectable sectors, CRC errors |
| Any | `Get-PhysicalDisk` and `Get-StorageReliabilityCounter` (PowerShell) | Windows' own health status, wear, read/write errors; used when the drive answers nothing else |

Every figure in the app says which of these it came from (for example *NVMe health log, Percentage Used*).

### Verdicts

- **Good:** nothing in the health data points to a problem.
- **Caution:** something worth watching, for example a few reallocated or pending sectors, spare blocks
  getting low, wear past 90%, or the drive running hot. Back up and keep an eye on it.
- **Bad:** the drive itself reports a failure (SMART status failing, an attribute below its threshold, an
  NVMe critical warning, no spare left, rated life used up). Back up now and plan to replace it.
- **Unknown:** the health data couldn't be read; the app says why (not admin, USB enclosure, Intel RST/VMD
  RAID, vendor driver, virtual disk).

TrilogyCH never invents a "health %" from a formula of its own. The ring shows only what the drive reports.

### How long an SSD will last

SSD wear comes from writing. NVMe drives and many SATA SSDs report **Percentage Used**, the share of their
rated write endurance already used. With the total written so far, that gives the writing left:

    left = written x (100 - used) / used

`used` is a whole number, so a drive showing 6% can really be anywhere from 5.5% to just under 7%;
TrilogyCH carries that through and always gives a range, never one number.

Years = writing left / how much you write a day. The pace comes from, in order:

1. **Your own pace**, measured from TrilogyCH's history once it has readings at least 3 days apart
   (saved in `%LOCALAPPDATA%\TrilogyCH\history.json`, at most one reading every 12 hours).
2. **An assumed pace**: written so far / power-on hours x 8 hours a day.

It also shows three fixed scenarios so anyone can see what changes with their use:

| Scenario | Writes a day | Typical use |
|---|---|---|
| Light | 10 GB | browsing, office work, streaming |
| Normal | 25 GB | study or work plus regular app and game updates |
| Heavy | 75 GB | installing big games often, video editing, large downloads |

Results over 50 years show as *50+ years*. A drive at 0% shows *at least ...* because there's nothing yet to
measure from. When a drive has no wear counter you can type its **TBW** rating from the spec sheet and the
estimate uses that instead.

Limits, said plainly: the estimate covers **wear from writing only**. SSDs can also fail suddenly from a
controller, firmware or power fault, and no tool can predict that. Treat the years as "the flash won't wear
out before then", not as a guarantee, and keep backups. Hard drives wear mechanically and have no such
counter, so TrilogyCH gives them a condition, not a number of years.

## Temperature

The **Temperature** tab shows every drive and memory module with a sensor, read again every 10 seconds
while the tab is open. Only temperatures the hardware reports are shown; nothing is estimated.

**Drives** report their own temperature: the NVMe health log (the main reading plus up to 8 extra
sensors), the ATA Device Statistics log, or SMART attribute 194/190. Each drive's bar is marked with two
limits:

- NVMe: the warning and critical temperatures the drive itself states (WCTEMP / CCTEMP)
- SATA with Device Statistics: the drive's own maximum operating temperature (caution 5 °C below it)
- otherwise typical ratings: SSDs 70 / 80 °C, hard disks 55 / 65 °C

Where the drive keeps them it also shows the highest and lowest temperature since it was made and the
minutes it has spent above its limits. Running hot or having spent time above the maximum shows up as
Caution in the drive's verdict.

**Memory modules** are harder. Windows has no built-in way to read their temperature: the sensor (a
thermal sensor on DDR4 modules, the SPD hub on DDR5) sits on the SMBus, which only a kernel driver can
reach, and many laptop modules have no sensor at all. TrilogyCH ships no kernel driver. If
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) is running, TrilogyCH
reads the module temperatures it publishes over WMI (`root\LibreHardwareMonitor`) and judges them by the
JEDEC range: normal up to 85 °C, extended up to 95 °C. Without it the app says plainly that the memory
temperature can't be read.

## Memory (RAM)

RAM has no wear counter and doesn't wear out from normal use, so TrilogyCH gives its **health only, no
years**. It looks at:

- the installed modules (`Win32_PhysicalMemory`): size, type, maker, part number, running vs. rated speed
- the newest **Windows Memory Diagnostic** result (event log, MemoryDiagnostics-Results)
- **WHEA** hardware error events about memory in the last 90 days (corrected = Caution, uncorrectable = Bad)
- blue screens in the last 90 days with memory-related stop codes (0x1A, 0x4E, 0x50, 0x124, 0x12B)
- unexpected restarts (Kernel-Power 41), shown as information only

Most laptops have no ECC memory, so the RAM can't report its own errors. That's why **Test memory...**
offers to open Windows Memory Diagnostic (`mdsched.exe`), which tests the RAM on the next restart; the result
shows in TrilogyCH afterwards. It asks first and does nothing until you confirm.

## Administrator rights

Windows only lets administrators read most SMART data, so the built `TrilogyCH.exe` asks for admin when it
starts. Run from source without admin and the app still opens, shows what it can, marks the rest
*Unknown* and offers **Restart as admin**.

## Running from source

Python 3.10 or newer with tkinter (the python.org installer includes it).

    py main.py

Demo mode, with made-up drives and RAM so you can look around on any OS:

    set TRILOGYCH_DEMO=1
    py main.py

## Building the .exe

Double-click `build.bat`. It uses the `py` launcher (or `python`), installs PyInstaller and writes
`dist\TrilogyCH.exe`.

## Tests

    py -m pip install -r requirements-dev.txt
    py -m pytest

The tests feed recorded byte layouts of NVMe and ATA health data through the parsers and check the verdicts
and lifespan math. Reading real hardware is only checked by the GitHub workflow's smoke test on a Windows
runner, which reads whatever virtual disk it has.

## Background picture

The background picture isn't part of the repository because it's someone else's artwork. Put your own
picture at `assets/background.png` (any size; it's cropped to fit), or turn it off under Settings.
`tools/make_background.py` and `tools/make_icons.py` rebuild the assets.

## Files

- Settings: `%LOCALAPPDATA%\TrilogyCH\settings.json`
- History for the lifespan pace: `%LOCALAPPDATA%\TrilogyCH\history.json`
- Logs: `%LOCALAPPDATA%\TrilogyCH\logs\`
- **Save report...** writes everything shown for all drives and the RAM to a text file you choose.

## License

MIT, see [LICENSE](../LICENSE).
