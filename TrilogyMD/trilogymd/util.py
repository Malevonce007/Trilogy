from __future__ import annotations

import os
import re
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

_UNITS = ("B", "KB", "MB", "GB", "TB")


def format_bytes(num: float | None) -> str:
    if num is None:
        return ""
    if num < 0:
        return "-" + format_bytes(-num)
    value = float(num)
    for unit in _UNITS:
        if value < 1024 or unit == _UNITS[-1]:
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def format_duration(seconds: float | None) -> str:
    """83.4 -> '1:23', 3725 -> '1:02:05'."""
    if seconds is None or seconds < 0:
        return ""
    total = int(round(seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


_TIME = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:[.,]\d*)?)$")


def parse_time(text: str) -> float | None:
    """'' -> None, '90' -> 90, '1:30' -> 90, '1:02:03.5' -> 3723.5.
    Raises ValueError for anything else."""
    text = (text or "").strip()
    if not text:
        return None
    m = _TIME.match(text)
    if not m:
        raise ValueError(f"not a time: {text!r}")
    a, b, sec = m.groups()
    if b is not None:          # h:m:s
        hours, minutes = int(a), int(b)
    elif a is not None:        # m:s
        hours, minutes = 0, int(a)
    else:
        hours, minutes = 0, 0
    seconds = float(sec.replace(",", "."))
    if (a is not None and seconds >= 60) or (b is not None and minutes >= 60):
        raise ValueError(f"not a time: {text!r}")
    return hours * 3600 + minutes * 60 + seconds


def ffmpeg_time(seconds: float) -> str:
    return f"{seconds:.3f}"


def unique_path(path: Path) -> Path:
    """path, or 'name (2).ext', 'name (3).ext' ... whichever doesn't exist yet."""
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def output_path(src: Path, ext: str, tag: str | None, folder: Path | None = None) -> Path:
    """Where a result goes: next to src (or in folder), never over an existing file
    and never over src itself."""
    folder = folder or src.parent
    ext = ext if ext.startswith(".") else "." + ext
    name = f"{src.stem} ({tag}){ext}" if tag else f"{src.stem}{ext}"
    target = folder / name
    try:
        same = target.resolve() == src.resolve()
    except OSError:
        same = False
    if same:
        target = folder / f"{src.stem} (converted){ext}"
    return unique_path(target)


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    path = Path(base) / "TrilogyMD" if base else Path.home() / ".trilogymd"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def bin_dir() -> Path:
    """Where downloaded yt-dlp, FFmpeg and Deno live."""
    path = data_dir() / "bin"
    path.mkdir(parents=True, exist_ok=True)
    return path


def downloads_dir() -> Path:
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            # FOLDERID_Downloads: follows the folder if the user moved it
            guid = (ctypes.c_byte * 16)(*bytes.fromhex("90e24d373f126545916439c4925e467b"))
            buf = wintypes.LPWSTR()
            if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(buf)) == 0:
                path = Path(buf.value)
                ctypes.windll.ole32.CoTaskMemFree(buf)
                return path
        except (AttributeError, OSError):
            pass
    return Path.home() / "Downloads"


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def find_asset(name: str) -> Path | None:
    candidates = [app_dir() / "assets" / name]
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        candidates.append(Path(bundled) / "assets" / name)
    return next((p for p in candidates if p.is_file()), None)


def open_in_explorer(path: Path, select: bool = False) -> None:
    import subprocess
    if IS_WINDOWS:
        if select and path.exists():
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path if path.is_dir() else path.parent))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])


_URL = re.compile(r"https?://\S+", re.I)


def find_urls(text: str) -> list[str]:
    """Links in pasted or dropped text, in order, without duplicates."""
    seen: list[str] = []
    for m in _URL.finditer(text or ""):
        url = m.group(0).rstrip(".,;)]}>\"'")
        if url not in seen:
            seen.append(url)
    return seen
