"""Memory status and the optimize pass.

The pass runs these steps, in this order, each one optional:

  working_sets          EmptyWorkingSet on every process we can open
  file_cache            shrink the system file cache working set   (admin)
  modified_list         write modified pages out to disk            (admin)
  standby_list          drop the standby (cached) page list         (admin)
  low_priority_standby  drop only low-priority standby pages        (admin)
  combine_pages         merge identical physical pages, Win 8.1+    (admin)

None of these close a program or lose data. Pages that get trimmed are
just loaded back in when a program touches them again.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

from trilogy import log
from trilogy.winapi import (MemoryFlushModifiedList, MemoryPurgeLowPriorityStandbyList,
                             MemoryPurgeStandbyList)

SKIP_PIDS = {0, 4}  # Idle, System


class MemoryApi(Protocol):
    def memory_status(self) -> tuple[int, int, int, int]: ...
    def memory_lists(self) -> tuple[int, int, int] | None: ...
    def list_pids(self) -> list[int]: ...
    def empty_working_set(self, pid: int) -> bool: ...
    def enable_privilege(self, name: str) -> bool: ...
    def flush_file_cache(self) -> bool: ...
    def memory_list_command(self, command: int) -> bool: ...
    def combine_memory(self) -> int | None: ...


@dataclass(frozen=True)
class MemoryStatus:
    total: int
    available: int
    commit_total: int = 0
    commit_available: int = 0
    # only filled in when running elevated
    free: int | None = None
    standby: int | None = None
    modified: int | None = None

    @property
    def used(self) -> int:
        return max(self.total - self.available, 0)

    @property
    def percent(self) -> float:
        return self.used * 100 / self.total if self.total else 0.0

    @property
    def commit_used(self) -> int:
        return max(self.commit_total - self.commit_available, 0)


@dataclass
class Step:
    key: str
    ok: bool
    detail: str = ""


@dataclass
class OptimizeResult:
    before: MemoryStatus
    after: MemoryStatus
    steps: list[Step] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def freed(self) -> int:
        # "available" already counts standby pages, so after a standby purge the
        # real gain only shows up in the free list. Report whichever moved more.
        gain = self.after.available - self.before.available
        if self.before.free is not None and self.after.free is not None:
            gain = max(gain, self.after.free - self.before.free)
        return max(gain, 0)

    def failed(self) -> list[Step]:
        return [s for s in self.steps if not s.ok]


STEP_LABELS = {
    "working_sets": "Process working sets",
    "file_cache": "System file cache",
    "modified_list": "Modified page list",
    "standby_list": "Standby list",
    "low_priority_standby": "Low-priority standby list",
    "combine_pages": "Combine memory pages",
}
ADMIN_STEPS = set(STEP_LABELS) - {"working_sets"}


def read_status(api: MemoryApi, lists: bool = True) -> MemoryStatus:
    total, avail, ctotal, cavail = api.memory_status()
    free = standby = modified = None
    if lists:
        try:
            got = api.memory_lists()
        except OSError:
            got = None
        if got:
            free, standby, modified = got
    return MemoryStatus(total, avail, ctotal, cavail, free, standby, modified)


def _trim_all(api: MemoryApi) -> Step:
    api.enable_privilege("SeDebugPrivilege")  # lets an elevated run reach more processes
    done = skipped = 0
    for pid in api.list_pids():
        if pid in SKIP_PIDS:
            continue
        try:
            ok = api.empty_working_set(pid)
        except OSError:
            ok = False
        if ok:
            done += 1
        else:
            skipped += 1
    return Step("working_sets", done > 0, f"{done} processes trimmed, {skipped} skipped")


def optimize(api: MemoryApi, areas: dict[str, bool]) -> OptimizeResult:
    t0 = time.perf_counter()
    before = read_status(api)
    steps: list[Step] = []

    def run(key: str, fn) -> None:
        try:
            ok = bool(fn())
        except OSError as e:
            steps.append(Step(key, False, str(e)))
            return
        steps.append(Step(key, ok, "" if ok else "needs administrator rights"))

    if areas.get("working_sets"):
        steps.append(_trim_all(api))
    if areas.get("file_cache"):
        run("file_cache", api.flush_file_cache)
    if areas.get("modified_list"):
        run("modified_list", lambda: api.memory_list_command(MemoryFlushModifiedList))
    if areas.get("standby_list"):
        run("standby_list", lambda: api.memory_list_command(MemoryPurgeStandbyList))
    elif areas.get("low_priority_standby"):
        # a full standby purge already covers the low-priority part
        run("low_priority_standby", lambda: api.memory_list_command(MemoryPurgeLowPriorityStandbyList))
    if areas.get("combine_pages"):
        pages = None
        try:
            pages = api.combine_memory()
        except OSError:
            pass
        steps.append(Step("combine_pages", pages is not None,
                          f"{pages} pages combined" if pages is not None else "not supported or no rights"))

    after = read_status(api)
    result = OptimizeResult(before, after, steps, time.perf_counter() - t0)
    log.get().info("optimize: +%d bytes available in %.2fs; %s", result.freed, result.seconds,
                   "; ".join(f"{s.key}={'ok' if s.ok else 'fail'} {s.detail}".strip() for s in steps))
    return result


AUTO_THRESHOLD_RANGE = (50, 98)
AUTO_COOLDOWN_RANGE = (1, 120)


def auto_values(threshold, cooldown_min) -> tuple[int, int] | None:
    """Turn what's in the two boxes (typed text or numbers) into valid values.
    Out-of-range numbers are pulled into range; empty or non-numbers give None."""
    try:
        pct, mins = int(str(threshold).strip()), int(str(cooldown_min).strip())
    except ValueError:
        return None
    lo, hi = AUTO_THRESHOLD_RANGE
    pct = min(max(pct, lo), hi)
    lo, hi = AUTO_COOLDOWN_RANGE
    return pct, min(max(mins, lo), hi)


class AutoOptimizer:
    """Decides when the background auto-optimize should fire."""

    def __init__(self, threshold: int, cooldown_s: float) -> None:
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self._last = float("-inf")

    def should_run(self, status: MemoryStatus, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if status.percent < self.threshold:
            return False
        return now - self._last >= self.cooldown_s

    def mark_run(self, now: float | None = None) -> None:
        self._last = time.monotonic() if now is None else now
