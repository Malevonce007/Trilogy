from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from trilogymd.util import data_dir


@dataclass
class Settings:
    # Download tab
    download_folder: str = ""             # "" = the user's Downloads folder
    audio_only: bool = False
    video_quality: str = "1080p"
    compatible: bool = True
    audio_format: str = "mp3"
    playlist: bool = False
    subtitles: bool = False
    # where Convert / Compress / Trim write: next to the original, or one folder
    save_next_to_source: bool = True
    output_folder: str = ""
    # Convert tab
    convert_format: str = "mp4"
    convert_quality: str = "Balanced"
    convert_max_height: str = "Original"
    convert_copy: bool = True
    # Compress tab
    compress_target: str = "whatsapp"
    compress_custom_mb: float = 8.0
    compress_speed: str = "Balanced"
    # Trim tab
    trim_mode: str = "fast"               # fast, exact, fit
    trim_target: str = "whatsapp"
    # first run
    tools_offered: bool = False

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or default_path()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        s = cls()
        for f in fields(cls):
            if f.name not in raw:
                continue
            value, default = raw[f.name], getattr(s, f.name)
            if isinstance(default, bool):
                ok = isinstance(value, bool)
            elif isinstance(default, float):
                ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 100_000
            else:
                ok = isinstance(value, type(default))
            if ok:
                setattr(s, f.name, float(value) if isinstance(default, float) else value)
        return s

    def save(self, path: Path | None = None) -> None:
        path = path or default_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        tmp.replace(path)


def default_path() -> Path:
    return data_dir() / "settings.json"
