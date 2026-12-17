"""Thin ctypes layer over the Win32/NT calls Trilogy needs.

Importable on any OS (the tests run on Linux), but WinApi() only works on
Windows. Everything else in the app talks to this through small duck-typed
interfaces so it can be faked in tests.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from trilogy.util import IS_WINDOWS

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100

TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SE_PRIVILEGE_ENABLED = 0x2
ERROR_NOT_ALL_ASSIGNED = 1300

# NtSetSystemInformation classes / commands (same ones RAMMap uses)
SystemMemoryListInformation = 80
SystemCombinePhysicalMemoryInformation = 130
MemoryFlushModifiedList = 3
MemoryPurgeStandbyList = 4
MemoryPurgeLowPriorityStandbyList = 5

SHERB_NOCONFIRMATION = 0x1
SHERB_NOPROGRESSUI = 0x2
SHERB_NOSOUND = 0x4
E_UNEXPECTED = 0x8000FFFF

DRIVE_FIXED = 3
SIZE_T_MAX = ctypes.c_size_t(-1).value


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


class MEMORY_COMBINE_INFORMATION_EX(ctypes.Structure):
    _fields_ = [
        ("Handle", wintypes.HANDLE),
        ("PagesCombined", ctypes.c_size_t),
        ("Flags", wintypes.ULONG),
    ]


class SYSTEM_MEMORY_LIST_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("ZeroPageCount", ctypes.c_size_t),
        ("FreePageCount", ctypes.c_size_t),
        ("ModifiedPageCount", ctypes.c_size_t),
        ("ModifiedNoWritePageCount", ctypes.c_size_t),
        ("BadPageCount", ctypes.c_size_t),
        ("PageCountByPriority", ctypes.c_size_t * 8),
        ("RepurposedPagesByPriority", ctypes.c_size_t * 8),
        ("ModifiedPageCountPageFile", ctypes.c_size_t),
    ]


PAGE_SIZE = 4096  # x64 and ARM64 Windows


class WinApi:
    def __init__(self) -> None:
        if not IS_WINDOWS:
            raise OSError("Windows only")
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.adv = ctypes.WinDLL("advapi32", use_last_error=True)
        self.sh = ctypes.WinDLL("shell32", use_last_error=True)
        self.nt = ctypes.WinDLL("ntdll")
        self._prototypes()
        self._enabled: set[str] = set()

    def _prototypes(self) -> None:
        H, D, B = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        k = self.k32
        k.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
        k.GlobalMemoryStatusEx.restype = B
        k.OpenProcess.argtypes = [D, B, D]
        k.OpenProcess.restype = H
        k.CloseHandle.argtypes = [H]
        k.CloseHandle.restype = B
        k.GetCurrentProcess.restype = H
        k.K32EnumProcesses.argtypes = [ctypes.POINTER(D), D, ctypes.POINTER(D)]
        k.K32EnumProcesses.restype = B
        k.K32EmptyWorkingSet.argtypes = [H]
        k.K32EmptyWorkingSet.restype = B
        k.SetSystemFileCacheSize.argtypes = [ctypes.c_size_t, ctypes.c_size_t, D]
        k.SetSystemFileCacheSize.restype = B
        k.GetLogicalDrives.restype = D
        k.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        k.GetDriveTypeW.restype = wintypes.UINT

        a = self.adv
        a.OpenProcessToken.argtypes = [H, D, ctypes.POINTER(H)]
        a.OpenProcessToken.restype = B
        a.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(LUID)]
        a.LookupPrivilegeValueW.restype = B
        a.AdjustTokenPrivileges.argtypes = [H, B, ctypes.POINTER(TOKEN_PRIVILEGES), D, ctypes.c_void_p, ctypes.c_void_p]
        a.AdjustTokenPrivileges.restype = B

        s = self.sh
        s.IsUserAnAdmin.restype = B
        s.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SHQUERYRBINFO)]
        s.SHQueryRecycleBinW.restype = ctypes.c_long
        s.SHEmptyRecycleBinW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, D]
        s.SHEmptyRecycleBinW.restype = ctypes.c_long
        s.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                    wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
        s.ShellExecuteW.restype = ctypes.c_void_p

        self.nt.NtSetSystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG]
        self.nt.NtSetSystemInformation.restype = ctypes.c_long
        self.nt.NtQuerySystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                                     ctypes.POINTER(wintypes.ULONG)]
        self.nt.NtQuerySystemInformation.restype = ctypes.c_long

    # -- memory ---------------------------------------------------------------

    def memory_status(self) -> tuple[int, int, int, int]:
        """(total, available, commit_total, commit_available) in bytes."""
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(st)
        if not self.k32.GlobalMemoryStatusEx(ctypes.byref(st)):
            raise ctypes.WinError(ctypes.get_last_error())
        return (int(st.ullTotalPhys), int(st.ullAvailPhys),
                int(st.ullTotalPageFile), int(st.ullAvailPageFile))

    def memory_lists(self) -> tuple[int, int, int] | None:
        """(free, standby, modified) in bytes, or None without admin rights."""
        if not self.enable_privilege("SeProfileSingleProcessPrivilege"):
            return None
        info = SYSTEM_MEMORY_LIST_INFORMATION()
        status = self.nt.NtQuerySystemInformation(SystemMemoryListInformation, ctypes.byref(info),
                                                   ctypes.sizeof(info), None)
        if status != 0:
            return None
        free = info.ZeroPageCount + info.FreePageCount
        standby = sum(info.PageCountByPriority)
        modified = info.ModifiedPageCount
        return free * PAGE_SIZE, standby * PAGE_SIZE, modified * PAGE_SIZE

    def list_pids(self) -> list[int]:
        size = 1024
        while True:
            buf = (wintypes.DWORD * size)()
            needed = wintypes.DWORD()
            if not self.k32.K32EnumProcesses(buf, ctypes.sizeof(buf), ctypes.byref(needed)):
                raise ctypes.WinError(ctypes.get_last_error())
            n = needed.value // ctypes.sizeof(wintypes.DWORD)
            if n < size:
                return list(buf[:n])
            size *= 2

    def empty_working_set(self, pid: int) -> bool:
        h = self.k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SET_QUOTA, False, pid)
        if not h:
            return False
        try:
            return bool(self.k32.K32EmptyWorkingSet(h))
        finally:
            self.k32.CloseHandle(h)

    def enable_privilege(self, name: str) -> bool:
        if name in self._enabled:
            return True
        token = wintypes.HANDLE()
        if not self.adv.OpenProcessToken(self.k32.GetCurrentProcess(),
                                         TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(token)):
            return False
        try:
            luid = LUID()
            if not self.adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                return False
            tp = TOKEN_PRIVILEGES(1)
            tp.Privileges[0].Luid = luid
            tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
            ctypes.set_last_error(0)
            ok = self.adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
            ok = bool(ok) and ctypes.get_last_error() != ERROR_NOT_ALL_ASSIGNED
        finally:
            self.k32.CloseHandle(token)
        if ok:
            self._enabled.add(name)
        return ok

    def flush_file_cache(self) -> bool:
        if not self.enable_privilege("SeIncreaseQuotaPrivilege"):
            return False
        return bool(self.k32.SetSystemFileCacheSize(SIZE_T_MAX, SIZE_T_MAX, 0))

    def memory_list_command(self, command: int) -> bool:
        if not self.enable_privilege("SeProfileSingleProcessPrivilege"):
            return False
        cmd = ctypes.c_int(command)
        status = self.nt.NtSetSystemInformation(SystemMemoryListInformation,
                                                ctypes.byref(cmd), ctypes.sizeof(cmd))
        return status == 0

    def combine_memory(self) -> int | None:
        """Merge identical pages (Windows 8.1+). Returns pages combined, None on failure."""
        if not self.enable_privilege("SeProfileSingleProcessPrivilege"):
            return None
        info = MEMORY_COMBINE_INFORMATION_EX()
        status = self.nt.NtSetSystemInformation(SystemCombinePhysicalMemoryInformation,
                                                ctypes.byref(info), ctypes.sizeof(info))
        return int(info.PagesCombined) if status == 0 else None

    # -- recycle bin ------------------------------------------------------------

    def recycle_bin_info(self) -> tuple[int, int]:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(info)
        hr = self.sh.SHQueryRecycleBinW(None, ctypes.byref(info))
        if hr != 0:
            raise OSError(f"SHQueryRecycleBinW failed: {hr & 0xFFFFFFFF:#010x}")
        return int(info.i64Size), int(info.i64NumItems)

    def empty_recycle_bin(self) -> bool:
        hr = self.sh.SHEmptyRecycleBinW(None, None, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)
        return hr == 0 or (hr & 0xFFFFFFFF) == E_UNEXPECTED  # E_UNEXPECTED: already empty

    # -- misc ---------------------------------------------------------------------

    def fixed_drives(self) -> list[str]:
        mask = self.k32.GetLogicalDrives()
        return [chr(65 + i) for i in range(26)
                if mask >> i & 1 and self.k32.GetDriveTypeW(f"{chr(65 + i)}:\\") == DRIVE_FIXED]

    def is_admin(self) -> bool:
        try:
            return bool(self.sh.IsUserAnAdmin())
        except OSError:
            return False

    def relaunch_as_admin(self) -> bool:
        # --relaunched lets the new copy wait for this one to exit
        args = [a for a in sys.argv[1:] if a not in ("--minimized", "--relaunched")] + ["--relaunched"]
        if getattr(sys, "frozen", False):
            params, cwd = subprocess.list2cmdline(args), os.getcwd()
        else:
            params = subprocess.list2cmdline(["-m", "trilogy", *args])
            cwd = str(Path(__file__).resolve().parent.parent)
        rc = self.sh.ShellExecuteW(None, "runas", sys.executable, params, cwd, 1)
        return (rc or 0) > 32


_api: WinApi | None = None


def get_api() -> WinApi:
    global _api
    if _api is None:
        _api = WinApi()
    return _api
