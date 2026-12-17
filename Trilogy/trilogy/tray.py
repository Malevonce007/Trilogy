"""Notification-area (tray) icon using plain Win32 calls.

Runs its own hidden window and message loop on a background thread.
Callbacks are invoked on that thread; the UI hands them to Tk via a queue.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable

from trilogy.util import IS_WINDOWS

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_SHOW_REQUEST = WM_APP + 2   # sent by a second instance

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_NONE = 0x0

MF_STRING, MF_SEPARATOR, MF_DEFAULT = 0x0, 0x800, 0x1000
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
SM_CXSMICON = 49
IDI_APPLICATION = 32512
MSGFLT_ALLOW = 1

WINDOW_CLASS = "TrilogyTrayWindow"

# messages that must reach the tray window from non-elevated processes:
# Explorer's icon clicks (WM_TRAY) and a second Trilogy asking to show itself
UIPI_ALLOWED = (WM_TRAY, WM_SHOW_REQUEST)

ID_OPEN, ID_OPTIMIZE, ID_EXIT = 1, 2, 3

if IS_WINDOWS:
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID), ("hBalloonIcon", wintypes.HICON),
        ]


def _libs():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    H, U, W, L, B = wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.BOOL

    user32.DefWindowProcW.argtypes = [H, U, W, L]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       H, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = H
    user32.DestroyWindow.argtypes = [H]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), H, U, U]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [H, U, W, L]
    user32.PostMessageW.restype = B
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = U
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, U, ctypes.c_int, ctypes.c_int, U]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPVOID]
    user32.LoadIconW.restype = wintypes.HICON
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [wintypes.HMENU, U, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, U, U]
    user32.TrackPopupMenu.argtypes = [wintypes.HMENU, U, ctypes.c_int, ctypes.c_int, ctypes.c_int, H, wintypes.LPVOID]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SetForegroundWindow.argtypes = [H]
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = H
    user32.ChangeWindowMessageFilterEx.argtypes = [H, U, wintypes.DWORD, wintypes.LPVOID]
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = B
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    return user32, shell32, kernel32


class Tray(threading.Thread):
    def __init__(self, icon_path: str | None, tooltip: str, on_open: Callable[[], None],
                 on_optimize: Callable[[], None], on_exit: Callable[[], None]) -> None:
        super().__init__(daemon=True, name="tray")
        self.icon_path = icon_path
        self.tooltip = tooltip
        self.on_open, self.on_optimize, self.on_exit = on_open, on_optimize, on_exit
        self.hwnd = None
        self.ready = threading.Event()
        self.ok = False

    # -- public, callable from any thread ---------------------------------------

    def set_tooltip(self, text: str) -> None:
        self.tooltip = text[:127]
        if self.hwnd:
            nid = self._nid(NIF_TIP)
            self.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def notify(self, title: str, text: str) -> None:
        if self.hwnd:
            nid = self._nid(NIF_INFO)
            nid.szInfoTitle = title[:63]
            nid.szInfo = text[:255]
            nid.dwInfoFlags = NIIF_NONE
            self.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def stop(self) -> None:
        if self.hwnd:
            self.user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout=2)  # so the icon is gone before the process exits

    # -- thread ----------------------------------------------------------------------

    def _nid(self, flags: int) -> "NOTIFYICONDATAW":
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = self.tooltip[:127]
        return nid

    def _add(self) -> bool:
        nid = self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        return bool(self.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))

    def run(self) -> None:
        try:
            self._run()
        finally:
            self.ready.set()

    def _run(self) -> None:
        self.user32, self.shell32, kernel32 = _libs()
        u = self.user32
        hinst = kernel32.GetModuleHandleW(None)
        self._proc = WNDPROC(self._wndproc)  # keep a reference
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = WINDOW_CLASS
        if not u.RegisterClassExW(ctypes.byref(wc)):
            return
        self.hwnd = u.CreateWindowExW(0, WINDOW_CLASS, "Trilogy", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self.hwnd:
            return
        self._taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")
        # When Trilogy runs as admin, Windows blocks messages from normal programs
        # (Explorer included) unless they are let through one by one.
        for m in (*UIPI_ALLOWED, self._taskbar_created):
            u.ChangeWindowMessageFilterEx(self.hwnd, m, MSGFLT_ALLOW, None)

        self.hicon = None
        if self.icon_path:
            size = u.GetSystemMetrics(SM_CXSMICON)
            self.hicon = u.LoadImageW(None, self.icon_path, IMAGE_ICON, size, size, LR_LOADFROMFILE)
        self._own_icon = bool(self.hicon)
        if not self.hicon:
            self.hicon = u.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

        self.ok = self._add()
        self.ready.set()

        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))

    def _menu(self) -> None:
        u = self.user32
        menu = u.CreatePopupMenu()
        u.AppendMenuW(menu, MF_STRING, ID_OPEN, "Open Trilogy")
        u.AppendMenuW(menu, MF_STRING, ID_OPTIMIZE, "Optimize now")
        u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        u.AppendMenuW(menu, MF_STRING, ID_EXIT, "Exit")
        u.SetMenuDefaultItem(menu, ID_OPEN, 0)
        pt = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(pt))
        u.SetForegroundWindow(self.hwnd)  # otherwise the menu won't close on outside click
        cmd = u.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd, None)
        u.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        u.DestroyMenu(menu)
        self._command(cmd)

    def _command(self, cmd: int) -> None:
        action = {ID_OPEN: self.on_open, ID_OPTIMIZE: self.on_optimize, ID_EXIT: self.on_exit}.get(cmd)
        if action:
            action()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            event = lparam & 0xFFFF
            if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self.on_open()
            elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._menu()
            return 0
        if msg == WM_SHOW_REQUEST:
            self.on_open()
            return 0
        if msg == getattr(self, "_taskbar_created", -1):  # Explorer restarted
            self._add()
            return 0
        if msg == WM_DESTROY:
            self.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
            if self._own_icon:
                self.user32.DestroyIcon(self.hicon)
            self.hwnd = None
            self.user32.PostQuitMessage(0)
            return 0
        return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def signal_running_instance() -> bool:
    """Ask an already running Trilogy to show its window. True if one was found."""
    if not IS_WINDOWS:
        return False
    user32, _, _ = _libs()
    hwnd = user32.FindWindowW(WINDOW_CLASS, None)
    if not hwnd:
        return False
    return bool(user32.PostMessageW(hwnd, WM_SHOW_REQUEST, 0, 0))
