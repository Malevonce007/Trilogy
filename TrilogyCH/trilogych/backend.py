"""Glue between the UI and the real (or made-up) hardware readings.

Set TRILOGYCH_DEMO=1 to run the UI on Linux/macOS with sample drives.
"""

from __future__ import annotations

import os
import random
import subprocess
import tempfile
import time
from pathlib import Path

from trilogych import drives, elevate, ram, samples, temps
from trilogych.history import History, Snapshot, now_snapshot
from trilogych.util import IS_WINDOWS


class WindowsBackend:
    demo = False

    def __init__(self) -> None:
        self.admin = elevate.is_admin()
        self.history = History()

    def relaunch_as_admin(self) -> bool:
        return elevate.relaunch_as_admin()

    def read_drives(self) -> list[drives.Drive]:
        from trilogych.winstorage import WinReader
        return drives.collect(WinReader(), self.admin)

    def read_ram(self) -> ram.RamInfo:
        return ram.read_windows()

    def read_temps(self, ds: list[drives.Drive]) -> None:
        """Update the temperature readings of drives read earlier, in place."""
        from trilogych.winstorage import WinReader
        reader = WinReader()
        for d in ds:
            if d.access_denied or not d.has_health_data:
                continue
            try:
                with reader.open(d.number) as disk:
                    temps.refresh_drive(d, disk)
            except OSError:
                pass

    def read_ram_temps(self) -> temps.RamTemps:
        return temps.read_ram_windows()

    def start_memory_test(self) -> None:
        # Windows Memory Diagnostic asks the user whether to restart now or at the next start
        windir = os.environ.get("SystemRoot", r"C:\Windows")
        subprocess.Popen([str(Path(windir) / "System32" / "mdsched.exe")])


class DemoBackend:
    demo = True
    admin = True

    def __init__(self) -> None:
        path = Path(tempfile.gettempdir()) / "trilogych-demo-history.json"
        self.history = History(path)
        self._seed_history()

    def _seed_history(self):
        # 30 days of readings for the NVMe drive, about 22 GB written a day, so the
        # demo shows a measured pace
        d = drives.collect(samples.demo_reader(), True)[0]
        now = now_snapshot(d)
        if not self.history.get(d.key):
            self.history.record(d.key, Snapshot(time.time() - 30 * 86400, (now.hours or 0) - 150,
                                                (now.written or 0) - 30 * 22 * 10**9, now.used))

    def relaunch_as_admin(self) -> bool:
        return False

    def read_drives(self):
        time.sleep(0.5)
        return drives.collect(samples.demo_reader(), True)

    def read_ram(self):
        time.sleep(0.3)
        return ram.from_json(samples.demo_ram_json())

    def read_temps(self, ds):
        reader = samples.demo_reader(temp_shift=random.randint(-1, 2))
        for d in ds:
            with reader.open(d.number) as disk:
                temps.refresh_drive(d, disk)

    def read_ram_temps(self):
        # what LibreHardwareMonitor publishes for two DDR4 modules with a sensor each
        base = 44 + random.randint(-1, 1)
        return temps.parse_lhm({"Running": True, "Hardware": [
            {"Name": "DIMM #1", "Identifier": "/memory/dimm/0", "HardwareType": "Memory"},
            {"Name": "DIMM #2", "Identifier": "/memory/dimm/1", "HardwareType": "Memory"}],
            "Sensors": [
            {"Name": "DIMM #1", "Identifier": "/memory/dimm/0/temperature/0", "Parent": "/memory/dimm/0",
             "SensorType": "Temperature", "Value": base, "Max": 52.5},
            {"Name": "DIMM #2", "Identifier": "/memory/dimm/1/temperature/0", "Parent": "/memory/dimm/1",
             "SensorType": "Temperature", "Value": base + 2.25, "Max": 55.0}]})

    def start_memory_test(self) -> None:
        pass


def create():
    if os.environ.get("TRILOGYCH_DEMO") == "1":
        return DemoBackend()
    if not IS_WINDOWS:
        raise OSError("TrilogyCH runs on Windows. Set TRILOGYCH_DEMO=1 to preview the UI elsewhere.")
    return WindowsBackend()
