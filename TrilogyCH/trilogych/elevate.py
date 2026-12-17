"""Administrator check and "Restart as admin"."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from trilogych.util import IS_WINDOWS


def is_admin() -> bool:
    if not IS_WINDOWS:
        return False
    import ctypes
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def relaunch_as_admin() -> bool:
    if not IS_WINDOWS:
        return False
    import ctypes
    args = [a for a in sys.argv[1:] if a != "--relaunched"] + ["--relaunched"]
    if getattr(sys, "frozen", False):
        params, cwd = subprocess.list2cmdline(args), os.getcwd()
    else:
        params = subprocess.list2cmdline(["-m", "trilogych", *args])
        cwd = str(Path(__file__).resolve().parent.parent)
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, cwd, 1)
    return (rc or 0) > 32
