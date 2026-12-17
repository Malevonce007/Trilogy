"""Glue between the UI and the real (or fake) system calls.

Set TRILOGY_DEMO=1 to run the UI on Linux/macOS with made-up numbers.
Demo mode only ever deletes the sample files it creates itself.
"""

from __future__ import annotations

import os
import random
import tempfile
import time
from pathlib import Path

from trilogy import autostart, boost, cleanup, memory, projects, trim
from trilogy.util import IS_WINDOWS, data_dir


class _BoostMixin:
    """Boost tab. Needs self.sys (a boost.System)."""

    def _backup(self) -> boost.Backup:
        return boost.Backup(data_dir() / "boost-backup.json")

    def boost_states(self) -> dict[str, bool]:
        return {t.key: boost.tweak_state(self.sys, t) for t in boost.TWEAKS}

    def boost_defaults(self) -> set[str]:
        keys = {t.key for t in boost.TWEAKS if t.default}
        if self.sys.has_battery():
            keys.discard("power_plan")
        return keys

    def boost_apply(self, keys) -> boost.BoostReport:
        return boost.apply(self.sys, self._backup(), set(keys))

    def boost_undo(self) -> int:
        return boost.undo(self.sys, self._backup())

    def boost_can_undo(self) -> bool:
        return bool(self._backup().data)

    def startup_items(self) -> list[boost.StartupItem]:
        return boost.list_startup(self.sys, getattr(self.sys, "list_startup_env", None))

    def set_startup(self, item: boost.StartupItem, enabled: bool) -> None:
        boost.set_startup(self.sys, item, enabled)


class _ProjectsMixin:
    """Projects tab."""

    def project_default_roots(self) -> list[Path]:
        return projects.default_roots()

    def project_check_root(self, path) -> str | None:
        return projects.check_root(path)

    def project_scan(self, roots, progress=None) -> projects.ProjectScan:
        return projects.scan(roots, progress=progress)

    def project_clean(self, folders, progress=None) -> projects.ProjectReport:
        return projects.clean(folders, progress=progress)


class WindowsBackend(_BoostMixin, _ProjectsMixin):
    demo = False
    tray = True

    def __init__(self) -> None:
        from trilogy.winapi import get_api
        self.api = get_api()
        self.admin = self.api.is_admin()
        self.sys = boost.WinSystem()

    def relaunch_as_admin(self) -> bool:
        return self.api.relaunch_as_admin()

    def status(self) -> memory.MemoryStatus:
        return memory.read_status(self.api, lists=self.admin)

    def optimize(self, areas: dict[str, bool]) -> memory.OptimizeResult:
        return memory.optimize(self.api, areas)

    def targets(self) -> list[cleanup.Target]:
        return cleanup.build_targets()

    def scan(self, targets):
        return cleanup.scan(targets, recycle_api=self.api)

    def clean(self, results, progress=None):
        return cleanup.clean(results, recycle_api=self.api, progress=progress)

    def auto_clean(self) -> cleanup.CleanReport:
        return cleanup.auto_clean(cleanup.build_targets(), self.admin)

    def drives(self) -> list[str]:
        return self.api.fixed_drives()

    def media_type(self, letter: str) -> str:
        return trim.media_type(letter)

    def retrim(self, letter: str) -> trim.TrimResult:
        return trim.retrim(letter)

    def autostart_enabled(self) -> bool:
        return autostart.is_enabled()

    def set_autostart(self, on: bool) -> None:
        autostart.enable() if on else autostart.disable()

    def refresh_autostart(self) -> None:
        autostart.refresh()


class _FakeMemory:
    GB = 1024**3

    def __init__(self) -> None:
        self.total = 16 * self.GB
        self.avail = 5 * self.GB
        self.standby = 3 * self.GB
        self.free = 2 * self.GB

    def memory_status(self):
        j = random.randint(-20, 20) * 1024**2
        return self.total, self.avail + j, 24 * self.GB, 11 * self.GB

    def memory_lists(self):
        return self.free, self.standby, 140 * 1024**2

    def list_pids(self):
        return list(range(0, 600, 4))

    def empty_working_set(self, pid):
        if pid % 50 == 0:
            return False
        self.avail += 8 * 1024**2
        return True

    def enable_privilege(self, name):
        return True

    def flush_file_cache(self):
        return True

    def memory_list_command(self, command):
        if command == 4:
            self.free += self.standby
            self.standby = 200 * 1024**2
        return True

    def combine_memory(self):
        return 5120


class _FakeBin:
    def __init__(self):
        self.size, self.count = 412 * 1024**2, 23

    def recycle_bin_info(self):
        return self.size, self.count

    def empty_recycle_bin(self):
        self.size = self.count = 0
        return True


class DemoBackend(_BoostMixin, _ProjectsMixin):
    demo = True
    admin = True
    tray = False

    def __init__(self) -> None:
        self._autostart = False
        self.mem = _FakeMemory()
        self.bin = _FakeBin()
        self.root = Path(tempfile.gettempdir()) / "trilogy-demo"
        self.sys = _demo_system()

    def _samples(self) -> None:
        old = time.time() - 3 * 86400
        for sub, n in (("temp", 30), ("chrome", 60), ("discord", 15)):
            d = self.root / sub / "data"
            d.mkdir(parents=True, exist_ok=True)
            for i in range(n):
                f = d / f"f{i:03}.bin"
                if not f.exists():
                    f.write_bytes(os.urandom(1024 * random.randint(4, 200)))
                    os.utime(f, (old, old))

    def relaunch_as_admin(self) -> bool:
        return False

    def project_default_roots(self):
        base = self.root / "projects"
        days = 86400
        now = time.time()
        for name, marker, age, junk in (
                ("shop-website", "package.json", 120, ("node_modules", ".next")),
                ("old-game", "Cargo.toml", 300, ("target",)),
                ("notes-app", "package.json", 2, ("node_modules",)),
                ("scripts", "pyproject.toml", 45, ("__pycache__", ".venv"))):
            proj = base / name
            if proj.is_dir():
                continue
            for folder in junk:
                d = proj / folder / ("lib" if folder in ("node_modules", "target", ".next") else "")
                d.mkdir(parents=True, exist_ok=True)
                if folder == ".venv":
                    (proj / folder / "pyvenv.cfg").write_text("home = demo\n")
                for i in range(random.randint(8, 25)):
                    ext = ".pyc" if folder == "__pycache__" else ".bin"
                    (d / f"f{i:03}{ext}").write_bytes(os.urandom(1024 * random.randint(20, 400)))
            (proj / marker).write_text("{}\n")
            (proj / "README.md").write_text("demo\n")
            old = now - age * days
            for child in proj.iterdir():
                os.utime(child, (old, old))
        return [base]

    def status(self):
        return memory.read_status(self.mem)

    def optimize(self, areas):
        time.sleep(0.6)
        return memory.optimize(self.mem, areas)

    def targets(self):
        self._samples()
        T = cleanup.Target
        return [
            T("temp", "Temporary files", "System", [self.root / "temp"], min_age_hours=24,
              note="Files older than 24 hours", auto_age_hours=24),
            T("recycle_bin", "Recycle Bin", "System", kind="recycle_bin"),
            T("chrome", "Google Chrome", "Browsers", [self.root / "chrome"], default=False,
              note="Cache only; history, cookies and logins are kept"),
            T("discord", "Discord cache", "Apps", [self.root / "discord"], default=False),
        ]

    def scan(self, targets):
        time.sleep(0.4)
        return cleanup.scan(targets, recycle_api=self.bin)

    def clean(self, results, progress=None):
        return cleanup.clean(results, recycle_api=self.bin, progress=progress)

    def auto_clean(self):
        time.sleep(0.3)
        return cleanup.auto_clean(self.targets(), self.admin)

    def drives(self):
        return ["C", "D"]

    def media_type(self, letter):
        return trim.SSD if letter == "C" else trim.HDD

    def retrim(self, letter):
        def runner(cmd, timeout):
            if "Get-PhysicalDisk" in cmd[-1]:
                return 0, self.media_type(letter)
            time.sleep(0.8)
            return 0, f"VERBOSE: Invoking retrim on ({letter}:)...\nVERBOSE: Retrim:  100% complete."
        return trim.retrim(letter, runner)

    def autostart_enabled(self):
        return self._autostart

    def set_autostart(self, on):
        self._autostart = on

    def refresh_autostart(self):
        pass


def _demo_system() -> boost.FakeSystem:
    folder = r"C:\Users\you\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup"
    sys_ = boost.FakeSystem({folder: ["Send to OneNote.lnk"]})
    sys_.list_startup_env = {"APPDATA": r"C:\Users\you\AppData\Roaming"}
    for hive, path, name, cmd in (
            (boost.HKCU, boost.RUN, "Discord", r"C:\Users\you\AppData\Local\Discord\Update.exe --processStart Discord.exe"),
            (boost.HKCU, boost.RUN, "Spotify", r"C:\Users\you\AppData\Roaming\Spotify\Spotify.exe /minimized"),
            (boost.HKCU, boost.RUN, "OneDrive", r"C:\Program Files\Microsoft OneDrive\OneDrive.exe /background"),
            (boost.HKLM, boost.RUN, "SecurityHealth", r"%windir%\system32\SecurityHealthSystray.exe"),
            (boost.HKLM, boost.RUN32, "Steam", r"C:\Program Files (x86)\Steam\steam.exe -silent")):
        sys_.reg_set(hive, path, name, cmd, boost.SZ)
    sys_.reg_set(boost.HKCU, boost.APPROVED + r"\Run", "Spotify", boost.approved_data(False), boost.BINARY)
    return sys_


def create():
    if os.environ.get("TRILOGY_DEMO") == "1":
        return DemoBackend()
    if not IS_WINDOWS:
        raise OSError("Trilogy runs on Windows. Set TRILOGY_DEMO=1 to preview the UI elsewhere.")
    return WindowsBackend()
