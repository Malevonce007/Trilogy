"""Readings saved over time, so the daily pace can be measured instead of assumed.

One snapshot per drive at most every 12 hours, kept for about two years.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from trilogych.util import data_dir

MIN_GAP_S = 12 * 3600
KEEP = 1500
DAY = 86400.0


@dataclass
class Snapshot:
    t: float                     # unix time
    hours: int | None = None     # power-on hours
    written: int | None = None   # bytes written by the host
    used: int | None = None      # percentage used


@dataclass
class Pace:
    days: float
    bytes_per_day: float | None
    hours_per_day: float | None


class History:
    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "history.json"
        self.data: dict[str, list[Snapshot]] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for key, items in raw.items():
            if not isinstance(items, list):
                continue
            snaps = []
            for it in items:
                try:
                    snaps.append(Snapshot(float(it["t"]), _opt(it.get("hours")), _opt(it.get("written")),
                                          _opt(it.get("used"))))
                except (TypeError, KeyError, ValueError):
                    continue
            self.data[str(key)] = sorted(snaps, key=lambda s: s.t)

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: [asdict(s) for s in v] for k, v in self.data.items()}), encoding="utf-8")
        tmp.replace(self.path)

    def record(self, key: str, snap: Snapshot) -> bool:
        """Add snap unless the last one is recent. Returns True if added."""
        items = self.data.setdefault(key, [])
        if items and snap.t - items[-1].t < MIN_GAP_S:
            return False
        if items and snap.written is not None and items[-1].written is not None and snap.written < items[-1].written:
            # the counter went backwards: different drive with the same id, or a reset; start over
            items.clear()
        items.append(snap)
        del items[:-KEEP]
        return True

    def get(self, key: str) -> list[Snapshot]:
        return list(self.data.get(key, []))

    def pace(self, key: str, now: Snapshot, min_days: float = 3.0) -> Pace | None:
        """Average writes and powered-on hours per calendar day, from the oldest snapshot that is
        at least min_days old (up to a year back) to now."""
        items = [s for s in self.get(key) if now.t - 366 * DAY <= s.t <= now.t - min_days * DAY]
        if not items:
            return None
        old = items[0]
        days = (now.t - old.t) / DAY
        bpd = hpd = None
        if old.written is not None and now.written is not None and now.written >= old.written:
            bpd = (now.written - old.written) / days
        if old.hours is not None and now.hours is not None and now.hours >= old.hours:
            hpd = min((now.hours - old.hours) / days, 24.0)
        if bpd is None and hpd is None:
            return None
        return Pace(days, bpd, hpd)


def _opt(v):
    return None if v is None else int(v)


def now_snapshot(drive, t: float | None = None) -> Snapshot:
    poh = drive.power_on_hours()
    w = drive.bytes_written()
    u = drive.percentage_used()
    return Snapshot(t if t is not None else time.time(), poh[0] if poh else None, w[0] if w else None,
                    u[0] if u else None)
