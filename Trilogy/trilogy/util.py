from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

_UNITS = ("B", "KB", "MB", "GB", "TB")


def format_bytes(num: float) -> str:
    if num < 0:
        return "-" + format_bytes(-num)
    value = float(num)
    for unit in _UNITS:
        if value < 1024 or unit == _UNITS[-1]:
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    path = Path(base) / "Trilogy" if base else Path.home() / ".trilogy"
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
        _migrate_old_settings(path)
    return path


def _migrate_old_settings(new: Path) -> None:
    # 1.1 was called RamSweep; carry its settings over once
    old = new.parent / ("RamSweep" if os.environ.get("LOCALAPPDATA") else ".ramsweep") / "settings.json"
    if old.is_file():
        try:
            shutil.copyfile(old, new / "settings.json")
        except OSError:
            pass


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
    """User copy in %LOCALAPPDATA%\\Trilogy, then next to the exe/project, then bundled."""
    candidates = [data_dir() / name, app_dir() / "assets" / name]
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        candidates.append(Path(bundled) / "assets" / name)
    return next((p for p in candidates if p.is_file()), None)
