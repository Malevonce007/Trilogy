from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from trilogy.util import data_dir


@dataclass
class Settings:
    # memory areas
    working_sets: bool = True
    file_cache: bool = True
    modified_list: bool = True
    standby_list: bool = True
    low_priority_standby: bool = False
    combine_pages: bool = False
    # auto optimize
    auto_optimize: bool = False
    auto_threshold: int = 85      # percent used
    auto_cooldown_min: int = 5
    # cleanup: keys of the targets the user ticked last time
    cleanup_selected: list[str] | None = None
    # window
    close_to_tray: bool = True
    tray_hint_shown: bool = False
    show_background: bool = True
    # automatic junk cleanup (on unless turned off in Settings)
    auto_clean: bool = True
    last_auto_clean: float = 0.0   # unix time
    # boost: keys of the tweaks ticked last time (None = the defaults)
    boost_selected: list[str] | None = None
    # projects tab: folders to search (None = the usual code folders) and
    # how many days a project must be untouched before its junk is ticked
    project_roots: list[str] | None = None
    project_idle_days: int = 30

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
            if f.name in raw:
                setattr(s, f.name, raw[f.name])
        d = cls()
        for name in ("working_sets", "file_cache", "modified_list", "standby_list",
                     "low_priority_standby", "combine_pages", "auto_optimize",
                     "close_to_tray", "tray_hint_shown", "show_background", "auto_clean"):
            if not isinstance(getattr(s, name), bool):
                setattr(s, name, getattr(d, name))
        s.auto_threshold = _clamp(s.auto_threshold, 50, 98, d.auto_threshold)
        if not isinstance(s.last_auto_clean, (int, float)) or isinstance(s.last_auto_clean, bool) \
                or s.last_auto_clean < 0:
            s.last_auto_clean = 0.0
        s.auto_cooldown_min = _clamp(s.auto_cooldown_min, 1, 120, d.auto_cooldown_min)
        if s.cleanup_selected is not None and not (
                isinstance(s.cleanup_selected, list) and all(isinstance(x, str) for x in s.cleanup_selected)):
            s.cleanup_selected = None
        if s.boost_selected is not None and not (
                isinstance(s.boost_selected, list) and all(isinstance(x, str) for x in s.boost_selected)):
            s.boost_selected = None
        if s.project_roots is not None and not (
                isinstance(s.project_roots, list) and all(isinstance(x, str) for x in s.project_roots)):
            s.project_roots = None
        s.project_idle_days = _clamp(s.project_idle_days, 0, 3650, d.project_idle_days)
        return s

    def save(self, path: Path | None = None) -> None:
        path = path or default_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        tmp.replace(path)


def _clamp(value, lo: int, hi: int, default: int) -> int:
    try:
        return min(max(int(value), lo), hi)
    except (TypeError, ValueError):
        return default


def default_path() -> Path:
    return data_dir() / "settings.json"
