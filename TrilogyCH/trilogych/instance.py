"""Keep a single copy of TrilogyCH running."""

from __future__ import annotations

import time

from trilogych.util import IS_WINDOWS

MUTEX_NAME = "Local\\TrilogyCHSingleInstance"
ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5

_handle = None


def acquire(wait_s: float = 0.0) -> bool:
    """True if this process is the only TrilogyCH. With wait_s, retry while the
    previous copy shuts down (used right after "Restart as admin")."""
    global _handle
    if not IS_WINDOWS:
        return True
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    deadline = time.monotonic() + wait_s
    while True:
        h = k32.CreateMutexW(None, False, MUTEX_NAME)
        err = ctypes.get_last_error()
        if h and err != ERROR_ALREADY_EXISTS:
            _handle = h
            return True
        if h:
            k32.CloseHandle(h)
        # ACCESS_DENIED: an elevated copy owns it
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)
