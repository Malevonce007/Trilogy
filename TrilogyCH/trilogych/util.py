from __future__ import annotations

import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")


def format_bytes(num: float, si: bool = False) -> str:
    """1024-based by default (how Windows shows sizes). si=True uses 1000, which is
    how drive makers state capacity and TBW."""
    if num < 0:
        return "-" + format_bytes(-num, si)
    step = 1000 if si else 1024
    value = float(num)
    for unit in _UNITS:
        if value < step or unit == _UNITS[-1]:
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= step
    raise AssertionError("unreachable")


def format_hours(hours: float) -> str:
    hours = max(0, int(hours))
    days, years = hours / 24, hours / 8766
    if years >= 1:
        return f"{hours:,} h ({years:.1f} years)"
    if days >= 2:
        return f"{hours:,} h ({days:.0f} days)"
    return f"{hours:,} h"


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    path = Path(base) / "TrilogyCH" if base else Path.home() / ".trilogych"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def app_dir() -> Path:
    """Folder of the .exe (frozen) or of the project (from source)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def find_asset(name: str) -> Path | None:
    """User copy in %LOCALAPPDATA%\\TrilogyCH, then next to the exe/project, then bundled."""
    candidates = [data_dir() / name, app_dir() / "assets" / name]
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        candidates.append(Path(bundled) / "assets" / name)
    return next((p for p in candidates if p.is_file()), None)
