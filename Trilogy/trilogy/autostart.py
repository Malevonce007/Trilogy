"""Start with Windows via the per-user Run key (no admin needed).

Programs started from the Run key are not elevated, so the admin-only
memory steps are skipped until you use "Restart as admin".
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "Trilogy"
MINIMIZED_ARG = "--minimized"


def launch_command(frozen: bool | None = None, executable: str | None = None,
                   project_root: Path | None = None) -> str:
    """Command line stored in the Run key."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    executable = executable or sys.executable
    if frozen:
        return subprocess.list2cmdline([executable, MINIMIZED_ARG])
    # from source: use pythonw.exe so no console window appears
    exe = Path(executable)
    if exe.name.lower() == "python.exe":
        w = exe.with_name("pythonw.exe")
        if w.exists():
            exe = w
    root = project_root or Path(__file__).resolve().parent.parent
    return subprocess.list2cmdline([str(exe), str(root / "main.py"), MINIMIZED_ARG])


def _key(write: bool):
    import winreg
    access = winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE if write else winreg.KEY_QUERY_VALUE
    return winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)


def current() -> str | None:
    try:
        import winreg
        with _key(False) as k:
            value, _ = winreg.QueryValueEx(k, VALUE)
            return value
    except (ImportError, OSError):
        return None


def is_enabled() -> bool:
    return current() is not None


def enable() -> None:
    import winreg
    with _key(True) as k:
        winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, launch_command())


def disable() -> None:
    import winreg
    try:
        with _key(True) as k:
            winreg.DeleteValue(k, VALUE)
    except FileNotFoundError:
        pass


def refresh() -> None:
    """If enabled but the exe moved, point the entry at the current location."""
    value = current()
    if value is not None and value != launch_command():
        try:
            enable()
        except OSError:
            pass
