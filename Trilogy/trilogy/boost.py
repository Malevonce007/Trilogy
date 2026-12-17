"""Boost: settings that make Windows feel lighter, each one undoable.

Every value is read before it is changed and kept in boost-backup.json, so
"Undo boost" puts back exactly what was there (and removes values that did
not exist). Nothing is deleted and no services are touched.

Startup apps are switched off the same way Task Manager does it (the
StartupApproved keys), so they can be switched back on in Trilogy or in
Task Manager and the program itself stays installed.
"""

from __future__ import annotations

import json
import ntpath
import os
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from trilogy import log

HKCU, HKLM = "HKCU", "HKLM"
DWORD, SZ, BINARY = 4, 1, 3    # winreg.REG_* numbers

HIGH_PERFORMANCE = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"


# -- what a tweak changes ------------------------------------------------------------

@dataclass(frozen=True)
class Reg:
    hive: str
    path: str
    name: str
    value: object
    type: int = DWORD

    @property
    def id(self) -> str:
        return f"reg:{self.hive}\\{self.path}\\{self.name}"


@dataclass(frozen=True)
class Spi:
    """A SystemParametersInfo flag. anim=True is the min/max window animation,
    which Windows stores in a struct instead of a plain flag."""
    get: int
    set: int
    value: int
    anim: bool = False

    @property
    def id(self) -> str:
        return f"spi:{self.set}"


@dataclass(frozen=True)
class Power:
    scheme: str

    @property
    def id(self) -> str:
        return "power"


@dataclass(frozen=True)
class Tweak:
    key: str
    name: str
    note: str
    changes: tuple
    default: bool = True


ADV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"

TWEAKS = (
    Tweak("visual_effects", "Turn off animations and transparency",
          "Window, menu and taskbar animations, fades, shadows under the pointer and see-through "
          "taskbar. Text smoothing and thumbnails stay on.",
          (
              Spi(0x0048, 0x0049, 0, anim=True),     # minimize / maximize animation
              Spi(0x1002, 0x1003, 0),                # menu animation
              Spi(0x1004, 0x1005, 0),                # combo box slide
              Spi(0x1006, 0x1007, 0),                # list box smooth scrolling
              Spi(0x1014, 0x1015, 0),                # selection fade
              Spi(0x1016, 0x1017, 0),                # tooltip animation
              Spi(0x101A, 0x101B, 0),                # pointer shadow
              Spi(0x1042, 0x1043, 0),                # animations inside windows
              Reg(HKCU, ADV, "TaskbarAnimations", 0),
              Reg(HKCU, r"Software\Microsoft\Windows\DWM", "EnableAeroPeek", 0),
              Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                  "EnableTransparency", 0),
              Reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects",
                  "VisualFXSetting", 3),             # 3 = "Custom" in Performance Options
          )),
    Tweak("suggestions", "Turn off tips, ads and suggested apps",
          "Stops Windows from installing suggested apps by itself and from showing tips and "
          "suggestions in Start, Settings and on the lock screen.",
          tuple(Reg(HKCU, CDM, n, 0) for n in (
              "SilentInstalledAppsEnabled", "SystemPaneSuggestionsEnabled", "SoftLandingEnabled",
              "SubscribedContent-310093Enabled", "SubscribedContent-338388Enabled",
              "SubscribedContent-338389Enabled", "SubscribedContent-338393Enabled",
              "SubscribedContent-353694Enabled", "SubscribedContent-353696Enabled"))),
    Tweak("power_plan", "Use the High performance power plan",
          "The processor doesn't slow down to save power. Uses more battery on a laptop.",
          (Power(HIGH_PERFORMANCE),)),
)


# -- the system, or a fake of it -------------------------------------------------------

class System:
    """What boost needs from Windows. WinSystem is the real one; tests use a fake."""

    def reg_get(self, hive, path, name):  # -> (value, type) or None
        raise NotImplementedError

    def reg_set(self, hive, path, name, value, type_):
        raise NotImplementedError

    def reg_delete(self, hive, path, name):
        raise NotImplementedError

    def reg_values(self, hive, path):  # -> list of (name, value, type)
        raise NotImplementedError

    def spi_get(self, get_code, anim=False) -> int:
        raise NotImplementedError

    def spi_set(self, set_code, value, anim=False) -> None:
        raise NotImplementedError

    def power_scheme(self) -> str | None:
        raise NotImplementedError

    def set_power_scheme(self, guid: str) -> bool:
        raise NotImplementedError

    def settings_changed(self) -> None:
        """Tell open windows that settings changed (transparency etc.)."""

    def has_battery(self) -> bool:
        return False

    def list_dir(self, path: str) -> list[str]:
        try:
            return sorted(os.listdir(path))
        except OSError:
            return []


# -- backup ------------------------------------------------------------------------------

def _encode(v):
    return {"hex": v.hex()} if isinstance(v, (bytes, bytearray)) else v


def _decode(v):
    return bytes.fromhex(v["hex"]) if isinstance(v, dict) and "hex" in v else v


class Backup:
    """Original values, kept until Undo. The first original wins, so pressing
    Boost twice never replaces the real original with Trilogy's own value."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, object] = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.data = raw
        except (OSError, ValueError):
            pass

    def __contains__(self, key) -> bool:
        return key in self.data

    def keep(self, key: str, original) -> None:
        if key not in self.data:
            self.data[key] = original

    def pop(self, key: str):
        return self.data.pop(key)

    def save(self) -> None:
        if self.data:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        else:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass


# -- tweaks ------------------------------------------------------------------------------

def _read(sys_: System, c):
    if isinstance(c, Reg):
        got = sys_.reg_get(c.hive, c.path, c.name)
        return None if got is None else {"value": _encode(got[0]), "type": got[1]}
    if isinstance(c, Spi):
        return int(sys_.spi_get(c.get, c.anim))
    return sys_.power_scheme()


def _is_target(sys_: System, c) -> bool:
    if isinstance(c, Reg):
        got = sys_.reg_get(c.hive, c.path, c.name)
        return got is not None and got[0] == c.value
    if isinstance(c, Spi):
        return int(bool(sys_.spi_get(c.get, c.anim))) == int(bool(c.value))
    cur = sys_.power_scheme()
    return cur is not None and cur.lower() == c.scheme.lower()


def tweak_state(sys_: System, tweak: Tweak) -> bool:
    """True when every change of the tweak is already in place."""
    try:
        return all(_is_target(sys_, c) for c in tweak.changes)
    except OSError:
        return False


@dataclass
class BoostReport:
    applied: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)


def apply(sys_: System, backup: Backup, keys) -> BoostReport:
    rep = BoostReport()
    for t in TWEAKS:
        if t.key not in keys:
            continue
        if tweak_state(sys_, t):
            rep.already.append(t.key)
            continue
        try:
            for c in t.changes:
                if _is_target(sys_, c):
                    continue
                backup.keep(c.id, _read(sys_, c))
                backup.save()   # saved before each change, so a crash can still be undone
                if isinstance(c, Reg):
                    sys_.reg_set(c.hive, c.path, c.name, c.value, c.type)
                elif isinstance(c, Spi):
                    sys_.spi_set(c.set, c.value, c.anim)
                elif not sys_.set_power_scheme(c.scheme):
                    backup.pop(c.id)
                    raise OSError("this PC has no High performance plan")
            rep.applied.append(t.key)
        except OSError as e:
            rep.failed.append((t.key, str(e) or e.__class__.__name__))
    backup.save()
    sys_.settings_changed()
    log.get().info("boost: applied %s, already %s, failed %s", rep.applied, rep.already, rep.failed)
    return rep


def _all_changes():
    for t in TWEAKS:
        yield from t.changes


def undo(sys_: System, backup: Backup) -> int:
    """Put every changed value back. Returns how many were restored."""
    n = 0
    for c in _all_changes():
        if c.id not in backup:
            continue
        original = backup.data[c.id]
        try:
            if isinstance(c, Reg):
                if original is None:
                    sys_.reg_delete(c.hive, c.path, c.name)
                else:
                    sys_.reg_set(c.hive, c.path, c.name, _decode(original["value"]), original["type"])
            elif isinstance(c, Spi):
                sys_.spi_set(c.set, int(original), c.anim)
            elif original:
                sys_.set_power_scheme(original)
        except OSError as e:
            log.get().warning("undo %s failed: %s", c.id, e)
            continue
        backup.pop(c.id)
        n += 1
    backup.save()
    sys_.settings_changed()
    log.get().info("boost undone: %d values restored", n)
    return n


# -- startup apps ------------------------------------------------------------------------

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
OWN_VALUE = "Trilogy"   # our own entry is switched in Settings


@dataclass(frozen=True)
class StartupItem:
    name: str
    command: str
    source: str            # "user", "all users", "user folder", "all users folder"
    approved_hive: str
    approved_path: str
    enabled: bool

    @property
    def needs_admin(self) -> bool:
        return self.approved_hive == HKLM

    @property
    def key(self) -> str:
        return f"{self.source}|{self.name}"


def approved_enabled(data) -> bool:
    """StartupApproved data: missing, or an even first byte, means on."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        return True
    return data[0] & 1 == 0


def approved_data(enabled: bool, now: float | None = None) -> bytes:
    """What Task Manager writes: 02 for on; 03 and the time switched off for off."""
    if enabled:
        return b"\x02" + b"\x00" * 11
    now = time.time() if now is None else now
    filetime = int((now + 11644473600) * 10_000_000)
    return b"\x03\x00\x00\x00" + struct.pack("<Q", filetime)


def _folders(env):
    appdata, programdata = env.get("APPDATA"), env.get("PROGRAMDATA")
    tail = ("Microsoft", "Windows", "Start Menu", "Programs", "Startup")
    if appdata:
        yield "user folder", ntpath.join(appdata, *tail), HKCU
    if programdata:
        yield "all users folder", ntpath.join(programdata, *tail), HKLM


def list_startup(sys_: System, env=None) -> list[StartupItem]:
    env = os.environ if env is None else env
    out = []

    def approved(hive, sub, name):
        try:
            got = sys_.reg_get(hive, f"{APPROVED}\\{sub}", name)
        except OSError:
            got = None
        return approved_enabled(got[0] if got else None)

    for source, hive, path, sub in (("user", HKCU, RUN, "Run"),
                                    ("all users", HKLM, RUN, "Run"),
                                    ("all users", HKLM, RUN32, "Run32")):
        try:
            values = sys_.reg_values(hive, path)
        except OSError:
            values = []
        for name, value, _ in values:
            if hive == HKCU and name == OWN_VALUE:
                continue
            out.append(StartupItem(name, str(value), source, hive, f"{APPROVED}\\{sub}",
                                   approved(hive, sub, name)))
    for source, folder, hive in _folders(env):
        for name in sys_.list_dir(folder):
            if name.lower() == "desktop.ini":
                continue
            out.append(StartupItem(name, ntpath.join(folder, name), source, hive,
                                   f"{APPROVED}\\StartupFolder", approved(hive, "StartupFolder", name)))
    out.sort(key=lambda i: i.name.lower())
    return out


def set_startup(sys_: System, item: StartupItem, enabled: bool) -> None:
    sys_.reg_set(item.approved_hive, item.approved_path, item.name, approved_data(enabled), BINARY)
    log.get().info("startup %s (%s): %s", item.name, item.source, "on" if enabled else "off")


# -- the real thing ----------------------------------------------------------------------

class WinSystem(System):
    def __init__(self) -> None:
        import ctypes
        import winreg
        from ctypes import wintypes
        self.ct, self.wr, self.wt = ctypes, winreg, wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.powrprof = ctypes.WinDLL("powrprof")
        self.kernel32 = ctypes.WinDLL("kernel32")
        self.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        self.user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                                      wintypes.UINT]

    def _hive(self, hive):
        return self.wr.HKEY_CURRENT_USER if hive == HKCU else self.wr.HKEY_LOCAL_MACHINE

    def _open(self, hive, path, write=False, create=False):
        wr = self.wr
        access = (wr.KEY_SET_VALUE | wr.KEY_QUERY_VALUE) if write else wr.KEY_READ
        access |= wr.KEY_WOW64_64KEY
        if create:
            return wr.CreateKeyEx(self._hive(hive), path, 0, access)
        return wr.OpenKey(self._hive(hive), path, 0, access)

    def reg_get(self, hive, path, name):
        try:
            with self._open(hive, path) as k:
                return self.wr.QueryValueEx(k, name)
        except FileNotFoundError:
            return None

    def reg_set(self, hive, path, name, value, type_):
        with self._open(hive, path, write=True, create=True) as k:
            self.wr.SetValueEx(k, name, 0, type_, value)

    def reg_delete(self, hive, path, name):
        try:
            with self._open(hive, path, write=True) as k:
                self.wr.DeleteValue(k, name)
        except FileNotFoundError:
            pass

    def reg_values(self, hive, path):
        out = []
        try:
            with self._open(hive, path) as k:
                i = 0
                while True:
                    try:
                        out.append(self.wr.EnumValue(k, i))
                    except OSError:
                        break
                    i += 1
        except FileNotFoundError:
            pass
        return out

    SPIF = 0x01 | 0x02   # update the user profile and tell running programs

    def _animinfo(self):
        class ANIMATIONINFO(self.ct.Structure):
            _fields_ = [("cbSize", self.wt.UINT), ("iMinAnimate", self.ct.c_int)]
        a = ANIMATIONINFO()
        a.cbSize = self.ct.sizeof(a)
        return a

    def spi_get(self, get_code, anim=False):
        if anim:
            a = self._animinfo()
            ok = self.user32.SystemParametersInfoW(get_code, a.cbSize, self.ct.byref(a), 0)
            value = a.iMinAnimate
        else:
            b = self.wt.BOOL()
            ok = self.user32.SystemParametersInfoW(get_code, 0, self.ct.byref(b), 0)
            value = b.value
        if not ok:
            raise self.ct.WinError(self.ct.get_last_error())
        return int(bool(value))

    def spi_set(self, set_code, value, anim=False):
        if anim:
            a = self._animinfo()
            a.iMinAnimate = int(bool(value))
            ok = self.user32.SystemParametersInfoW(set_code, a.cbSize, self.ct.byref(a), self.SPIF)
        else:
            ok = self.user32.SystemParametersInfoW(set_code, 0, self.ct.c_void_p(int(bool(value))), self.SPIF)
        if not ok:
            raise self.ct.WinError(self.ct.get_last_error())

    def power_scheme(self):
        import uuid
        p = self.ct.c_void_p()
        if self.powrprof.PowerGetActiveScheme(None, self.ct.byref(p)) != 0 or not p.value:
            return None
        try:
            return str(uuid.UUID(bytes_le=self.ct.string_at(p.value, 16)))
        finally:
            self.kernel32.LocalFree(p)

    def set_power_scheme(self, guid):
        import uuid
        buf = (self.ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
        return self.powrprof.PowerSetActiveScheme(None, self.ct.byref(buf)) == 0

    def has_battery(self):
        class SYSTEM_POWER_STATUS(self.ct.Structure):
            _fields_ = [("ACLineStatus", self.ct.c_ubyte), ("BatteryFlag", self.ct.c_ubyte),
                        ("BatteryLifePercent", self.ct.c_ubyte), ("SystemStatusFlag", self.ct.c_ubyte),
                        ("BatteryLifeTime", self.wt.DWORD), ("BatteryFullLifeTime", self.wt.DWORD)]
        st = SYSTEM_POWER_STATUS()
        if not self.kernel32.GetSystemPowerStatus(self.ct.byref(st)):
            return False
        return st.BatteryFlag not in (128, 255)   # 128 = no battery, 255 = unknown

    def settings_changed(self):
        # WM_SETTINGCHANGE so the taskbar picks up the transparency change
        res = self.wt.DWORD()
        for area in ("ImmersiveColorSet", "WindowMetrics"):
            self.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, self.ct.c_wchar_p(area),
                                            0x0002, 2000, self.ct.byref(res))


class FakeSystem(System):
    """In-memory Windows for tests and demo mode."""

    def __init__(self, startup_dirs: dict[str, list[str]] | None = None) -> None:
        self.reg: dict[tuple[str, str, str], tuple[object, int]] = {}
        self.spi: dict[int, int] = {}
        self.scheme = "381b4222-f694-41f0-9685-ff5bb260df2e"   # Balanced
        self.schemes = {self.scheme, HIGH_PERFORMANCE}
        self.dirs = startup_dirs or {}

    def reg_get(self, hive, path, name):
        return self.reg.get((hive, path.lower(), name))

    def reg_set(self, hive, path, name, value, type_):
        self.reg[(hive, path.lower(), name)] = (value, type_)

    def reg_delete(self, hive, path, name):
        self.reg.pop((hive, path.lower(), name), None)

    def reg_values(self, hive, path):
        return [(n, v, t) for (h, p, n), (v, t) in self.reg.items() if h == hive and p == path.lower()]

    def spi_get(self, get_code, anim=False):
        return self.spi.get(get_code + 1, 1)   # everything starts switched on

    def spi_set(self, set_code, value, anim=False):
        self.spi[set_code] = int(bool(value))

    def power_scheme(self):
        return self.scheme

    def set_power_scheme(self, guid):
        if guid not in self.schemes:
            return False
        self.scheme = guid
        return True

    def list_dir(self, path):
        return sorted(self.dirs.get(path, []))
