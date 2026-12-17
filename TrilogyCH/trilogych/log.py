from __future__ import annotations

import faulthandler
import logging
import sys
from datetime import datetime
from pathlib import Path

from trilogych.util import log_dir

_NAME = "trilogych"


def setup(directory: Path | None = None) -> Path:
    directory = directory or log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"trilogych-{datetime.now():%Y-%m}.log"

    logger = logging.getLogger(_NAME)
    logger.setLevel(logging.INFO)
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    logger.addHandler(handler)
    return path


def get() -> logging.Logger:
    return logging.getLogger(_NAME)


_crash_file = None


def enable_crash_log(directory: Path | None = None) -> Path:
    """On a hard crash (e.g. Tcl's "Fatal Error"), write every thread's Python
    stack to crash.log so the cause can be found."""
    global _crash_file
    directory = directory or log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "crash.log"
    if _crash_file is None:
        _crash_file = open(path, "a", encoding="utf-8")
        faulthandler.enable(file=_crash_file, all_threads=True)
    return path


def log_uncaught(exc_type, exc, tb) -> None:
    get().error("uncaught error", exc_info=(exc_type, exc, tb))
    sys.__excepthook__(exc_type, exc, tb)
