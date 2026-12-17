from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from trilogych.util import data_dir


@dataclass
class Settings:
    show_background: bool = True
    last_drive: str = ""
    # rated endurance in TB that the user typed in, by drive key
    tbw: dict[str, float] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or default_path()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        s = cls()
        if not isinstance(raw, dict):
            return s
        if isinstance(raw.get("show_background"), bool):
            s.show_background = raw["show_background"]
        if isinstance(raw.get("last_drive"), str):
            s.last_drive = raw["last_drive"]
        tbw = raw.get("tbw")
        if isinstance(tbw, dict):
            for k, v in tbw.items():
                if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) \
                        and 0 < v <= 100_000:
                    s.tbw[k] = float(v)
        return s

    def save(self, path: Path | None = None) -> None:
        path = path or default_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        tmp.replace(path)


def default_path() -> Path:
    return data_dir() / "settings.json"
