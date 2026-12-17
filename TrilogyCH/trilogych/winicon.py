"""Set a window's icon with plain Win32 calls.

Tk's own .ico reader (wm iconbitmap) is skipped on purpose: it only knows
the old BMP icon format, and feeding it anything else can upset Tk.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

WM_SETICON = 0x0080
ICON_SMALL, ICON_BIG = 0, 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
SM_CXICON, SM_CXSMICON = 11, 49

_handles: list[int] = []   # icons stay alive for the life of the process


def set_window_icon(window, path: str) -> bool:
    """window is a Tk or Toplevel. Returns True if an icon was set."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]

    window.update_idletasks()
    hwnd = int(window.wm_frame(), 16)
    done = False
    for metric, which in ((SM_CXICON, ICON_BIG), (SM_CXSMICON, ICON_SMALL)):
        size = user32.GetSystemMetrics(metric)
        h = user32.LoadImageW(None, path, IMAGE_ICON, size, size, LR_LOADFROMFILE)
        if h:
            _handles.append(h)
            user32.SendMessageW(hwnd, WM_SETICON, which, h)
            done = True
    return done
