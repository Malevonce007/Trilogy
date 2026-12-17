"""Run Python's cycle collector on the Tk thread only.

Tk is single-threaded. If the collector kicks in on a worker thread (they
allocate a lot while scanning) and frees a Tk image or variable there, Tcl's
memory allocator can abort with "alloc: invalid block". So automatic
collection is switched off and the UI thread collects on a timer instead.
"""

from __future__ import annotations

import gc
from typing import Callable

INTERVAL_MS = 5000


class MainThreadGC:
    def __init__(self, schedule: Callable[[int, Callable[[], None]], object], interval_ms: int = INTERVAL_MS):
        self.schedule = schedule   # e.g. root.after
        self.interval_ms = interval_ms
        self.collections = 0

    def start(self) -> None:
        gc.disable()
        self.schedule(self.interval_ms, self._tick)

    def _tick(self) -> None:
        gc.collect()
        self.collections += 1
        self.schedule(self.interval_ms, self._tick)

    @staticmethod
    def stop() -> None:
        gc.collect()
