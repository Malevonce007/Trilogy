"""Junk file scanner/cleaner.

Rules that always hold, whatever the target list says:

- only folders from build_targets() are touched, and a root that is too
  shallow or is (or contains) a system/profile folder is refused outright
- symlinks and junctions are never followed
- right before deletion every file is re-checked: still a regular file,
  still inside the root it was found under
- locked files are skipped, never forced
- everything deleted or skipped goes to the log
"""

from __future__ import annotations

import fnmatch
import os
import stat
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterable, Mapping, Protocol

from trilogy import log

FILE_ATTRIBUTE_REPARSE_POINT = 0x400

Progress = Callable[[int, int], None]


class RecycleBinApi(Protocol):
    def recycle_bin_info(self) -> tuple[int, int]: ...
    def empty_recycle_bin(self) -> bool: ...


@dataclass
class Target:
    key: str
    name: str
    group: str
    roots: list[Path] = field(default_factory=list)
    min_age_hours: float = 0
    patterns: tuple[str, ...] = ()
    recursive: bool = True
    admin: bool = False
    default: bool = True
    note: str = ""
    kind: str = "folder"  # or "recycle_bin"
    # Automatic cleanup: None = never cleaned automatically. Otherwise only
    # files at least this many hours old are removed by the scheduled run.
    auto_age_hours: float | None = None


@dataclass
class Found:
    path: Path
    size: int
    root: Path


@dataclass
class ScanResult:
    target: Target
    files: list[Found] = field(default_factory=list)
    size: int = 0
    count: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class CleanReport:
    deleted: int = 0
    freed: int = 0
    dirs_removed: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    recycle_bin: bool | None = None


# -- path safety ---------------------------------------------------------------

def _norm(p: os.PathLike | str) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(p)))


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def is_within(path: os.PathLike | str, root: os.PathLike | str) -> bool:
    """True if path is strictly inside root (after resolving links)."""
    p, r = _norm(path), _norm(root)
    if p == r:
        return False
    try:
        return os.path.commonpath([p, r]) == r
    except ValueError:  # different drives
        return False


_PROTECTED_VARS = ("USERPROFILE", "HOME", "SystemRoot", "WINDIR", "ProgramFiles",
                   "ProgramFiles(x86)", "ProgramData", "LOCALAPPDATA", "APPDATA", "PUBLIC")


def protected_paths(env: Mapping[str, str] | None = None) -> set[str]:
    env = os.environ if env is None else env
    paths = [str(Path.home())] + [env[k] for k in _PROTECTED_VARS if env.get(k)]
    if env.get("SystemDrive"):
        paths.append(env["SystemDrive"].rstrip("\\/") + os.sep)
    return {_norm(p) for p in paths}


def is_safe_root(root: os.PathLike | str, env: Mapping[str, str] | None = None) -> bool:
    path = Path(_norm(root))
    if not path.is_absolute() or len(path.parts) < 3:  # e.g. C:\Windows\Temp is the minimum
        return False
    norm = os.path.normcase(str(path))
    for p in protected_paths(env):
        if norm == p or is_within(p, norm):
            return False
    return True


def _excluded() -> set[str]:
    # PyInstaller one-file builds unpack into %TEMP%\_MEIxxxx while running
    mei = getattr(sys, "_MEIPASS", None)
    return {_norm(mei)} if mei else set()


# -- targets -------------------------------------------------------------------

CHROMIUM_CACHE = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache")


def _existing(paths: Iterable[Path]) -> list[Path]:
    return [p for p in paths if p.is_dir()]


def _chromium_roots(user_data: Path) -> list[Path]:
    """Cache folders of every profile plus the shared shader caches."""
    if not user_data.is_dir():
        return []
    roots = _existing(user_data / n for n in ("GrShaderCache", "ShaderCache", "GraphiteDawnCache"))
    for profile in sorted(user_data.iterdir()):
        if profile.is_dir() and (profile.name == "Default" or profile.name.startswith(("Profile ", "Guest"))):
            roots += _existing(profile / n for n in CHROMIUM_CACHE)
    return roots


def build_targets(env: Mapping[str, str] | None = None) -> list[Target]:
    env = os.environ if env is None else env

    def path(var: str, *parts: str) -> Path | None:
        base = env.get(var)
        return Path(base, *parts) if base else None

    def paths(*items: Path | None) -> list[Path]:
        return [p for p in items if p is not None]

    local, roaming = env.get("LOCALAPPDATA"), env.get("APPDATA")
    win = env.get("SystemRoot") or env.get("WINDIR")
    temp = env.get("TEMP") or env.get("TMP")

    t: list[Target] = [
        Target("temp", "Temporary files", "System", paths(Path(temp) if temp else None),
               min_age_hours=24, note="Files older than 24 hours", auto_age_hours=24),
        Target("win_temp", "Windows temporary files", "System",
               paths(Path(win, "Temp") if win else None), min_age_hours=24, admin=True,
               note="Files older than 24 hours", auto_age_hours=24),
        Target("recycle_bin", "Recycle Bin", "System", kind="recycle_bin"),
        Target("error_reports", "Error reports", "System", paths(
            path("LOCALAPPDATA", "Microsoft", "Windows", "WER", "ReportArchive"),
            path("LOCALAPPDATA", "Microsoft", "Windows", "WER", "ReportQueue"),
            path("ProgramData", "Microsoft", "Windows", "WER", "ReportArchive"),
            path("ProgramData", "Microsoft", "Windows", "WER", "ReportQueue"),
            path("ProgramData", "Microsoft", "Windows", "WER", "Temp")), auto_age_hours=7 * 24),
        Target("crash_dumps", "Crash dumps", "System", paths(
            path("LOCALAPPDATA", "CrashDumps"),
            Path(win, "Minidump") if win else None,
            Path(win, "LiveKernelReports") if win else None), admin=True),
        Target("inet_cache", "Internet cache (legacy)", "System",
               paths(path("LOCALAPPDATA", "Microsoft", "Windows", "INetCache")), auto_age_hours=72),
        Target("thumbnails", "Thumbnail cache", "System",
               paths(path("LOCALAPPDATA", "Microsoft", "Windows", "Explorer")),
               patterns=("thumbcache_*.db",), recursive=False, default=False,
               note="Rebuilt by Explorer; files in use are skipped"),
        Target("shader_cache", "GPU shader cache", "System", paths(
            path("LOCALAPPDATA", "D3DSCache"),
            path("LOCALAPPDATA", "NVIDIA", "DXCache"),
            path("LOCALAPPDATA", "NVIDIA", "GLCache"),
            path("LOCALAPPDATA", "AMD", "DxCache"),
            path("LOCALAPPDATA", "AMD", "DxcCache"),
            path("LOCALAPPDATA", "AMD", "VkCache"),
            path("LOCALAPPDATA", "Intel", "ShaderCache")), default=False,
               note="Games may stutter once while shaders rebuild"),
        Target("update_cache", "Windows Update downloads", "System",
               paths(Path(win, "SoftwareDistribution", "Download") if win else None),
               min_age_hours=24, admin=True, default=False,
               note="Already installed update packages"),
        Target("delivery_opt", "Delivery Optimization cache", "System",
               paths(Path(win, "ServiceProfiles", "NetworkService", "AppData", "Local", "Microsoft",
                          "Windows", "DeliveryOptimization", "Cache") if win else None),
               admin=True, default=False),
    ]

    if local:
        L = Path(local)
        for key, name, user_data in (
            ("chrome", "Google Chrome", L / "Google" / "Chrome" / "User Data"),
            ("edge", "Microsoft Edge", L / "Microsoft" / "Edge" / "User Data"),
            ("brave", "Brave", L / "BraveSoftware" / "Brave-Browser" / "User Data"),
            ("vivaldi", "Vivaldi", L / "Vivaldi" / "User Data"),
        ):
            t.append(Target(key, name, "Browsers", _chromium_roots(user_data), default=False,
                            note="Cache only; history, cookies and logins are kept"))
        opera = _existing([L / "Opera Software" / "Opera Stable" / "Cache"])
        if roaming:
            opera += _existing(Path(roaming, "Opera Software", "Opera Stable", n) for n in CHROMIUM_CACHE)
        t.append(Target("opera", "Opera", "Browsers", opera, default=False,
                        note="Cache only; history, cookies and logins are kept"))
        ff = L / "Mozilla" / "Firefox" / "Profiles"
        ff_roots = _existing(p / "cache2" for p in sorted(ff.iterdir())) if ff.is_dir() else []
        t.append(Target("firefox", "Mozilla Firefox", "Browsers", ff_roots, default=False,
                        note="Cache only; history, cookies and logins are kept"))

        t.append(Target("steam", "Steam web cache", "Apps", _existing([L / "Steam" / "htmlcache"]),
                        default=False))
        t.append(Target("spotify", "Spotify cache", "Apps",
                        _existing([L / "Spotify" / "Storage", L / "Spotify" / "Data"]), default=False,
                        note="Downloaded songs are not stored here"))
    t += developer_targets(env)
    if roaming:
        t.append(Target("discord", "Discord cache", "Apps",
                        _existing(Path(roaming, "discord", n) for n in ("Cache", "Code Cache", "GPUCache")),
                        default=False))

    # hide targets that don't exist on this machine (the recycle bin always does)
    return [x for x in t if x.kind == "recycle_bin" or _existing(x.roots)]


DEV_NOTE = "Downloaded again when a project needs it"


def developer_targets(env: Mapping[str, str]) -> list[Target]:
    """Download caches of programming tools. Never automatic and never ticked
    by default: they're safe to delete but the next build downloads again.
    Folders inside projects (node_modules and the like) are on the Projects tab."""
    local, home = env.get("LOCALAPPDATA"), env.get("USERPROFILE")
    out: list[Target] = []

    def add(key, name, *roots: Path | None):
        found = _existing(p for p in roots if p is not None)
        if found:
            out.append(Target(key, name, "Developer", found, default=False, note=DEV_NOTE))

    L = Path(local) if local else None
    H = Path(home) if home else None
    add("npm_cache", "npm cache", L and L / "npm-cache")
    add("yarn_cache", "Yarn cache", L and L / "Yarn" / "Cache")
    add("pip_cache", "pip cache", L and L / "pip" / "Cache")
    add("nuget_cache", "NuGet HTTP cache", L and L / "NuGet" / "v3-cache")
    add("go_cache", "Go build cache", L and L / "go-build")
    add("gradle_caches", "Gradle caches", H and H / ".gradle" / "caches")
    add("cargo_cache", "Cargo download cache", H and H / ".cargo" / "registry" / "cache")
    return out


# -- automatic cleanup -------------------------------------------------------------
#
# The scheduled run decides on its own, without the ticks from the Cleanup tab.
# It only takes targets marked with auto_age_hours: leftovers nobody needs once
# they're old (temp files, old error reports, the legacy internet cache).
# Never automatic: the Recycle Bin (you may want something back), crash dumps
# (used to find faults), thumbnails and shader caches (rebuilding them is
# noticeable), Windows Update files, and browser and app caches (the program
# is usually open, and clearing them slows it down for a while).

def auto_targets(targets: Iterable[Target], admin: bool) -> list[Target]:
    out = []
    for t in targets:
        if t.kind != "folder" or t.auto_age_hours is None or (t.admin and not admin):
            continue
        out.append(replace(t, min_age_hours=max(t.min_age_hours, t.auto_age_hours)))
    return out


def auto_clean(targets: Iterable[Target], admin: bool, now: float | None = None,
               env: Mapping[str, str] | None = None) -> CleanReport:
    picked = auto_targets(targets, admin)
    log.get().info("auto clean: %s", ", ".join(t.key for t in picked) or "nothing to do")
    results = [scan_folder(t, now, env) for t in picked]
    return clean(results)


# -- scan ------------------------------------------------------------------------

def _match(name: str, patterns: tuple[str, ...]) -> bool:
    return not patterns or any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)


def scan_folder(target: Target, now: float | None = None,
                env: Mapping[str, str] | None = None) -> ScanResult:
    res = ScanResult(target)
    now = time.time() if now is None else now
    cutoff = now - target.min_age_hours * 3600 if target.min_age_hours else None
    excluded = _excluded()
    seen: set[str] = set()

    for root in target.roots:
        if not os.path.isdir(root):
            continue
        real_root = Path(_norm(root))
        if not is_safe_root(real_root, env):
            res.errors.append(f"refused unsafe folder: {root}")
            continue

        for dirpath, dirnames, filenames in os.walk(real_root, followlinks=False):
            keep = []
            for d in dirnames:
                full = os.path.join(dirpath, d)
                try:
                    if _is_link(os.lstat(full)):
                        continue
                except OSError:
                    continue
                if excluded and _norm(full) in excluded:
                    continue
                keep.append(d)
            dirnames[:] = keep if target.recursive else []

            for name in filenames:
                if not _match(name, target.patterns):
                    continue
                full = os.path.join(dirpath, name)
                try:
                    st = os.lstat(full)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or _is_link(st):
                    continue
                if cutoff is not None and st.st_mtime > cutoff:
                    continue
                key = os.path.normcase(full)
                if key in seen:
                    continue
                seen.add(key)
                res.files.append(Found(Path(full), st.st_size, real_root))
                res.size += st.st_size

    res.count = len(res.files)
    return res


def scan(targets: Iterable[Target], recycle_api: RecycleBinApi | None = None,
         now: float | None = None, env: Mapping[str, str] | None = None) -> list[ScanResult]:
    out = []
    for t in targets:
        if t.kind == "recycle_bin":
            r = ScanResult(t)
            try:
                r.size, r.count = (recycle_api or _recycle_api()).recycle_bin_info()
            except OSError as e:
                r.errors.append(str(e))
            out.append(r)
        else:
            out.append(scan_folder(t, now, env))
    return out


def _recycle_api() -> RecycleBinApi:
    from trilogy.winapi import get_api
    return get_api()


# -- clean -------------------------------------------------------------------------

def _unlink(path: Path) -> None:
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)  # clear read-only and retry once
        os.remove(path)


def _prune_empty(start: Path, root: Path) -> int:
    n = 0
    while is_within(start, root):
        try:
            os.rmdir(start)
        except OSError:
            break
        n += 1
        start = start.parent
    return n


def clean(results: Iterable[ScanResult], recycle_api: RecycleBinApi | None = None,
          progress: Progress | None = None) -> CleanReport:
    lg = log.get()
    rep = CleanReport()
    results = list(results)
    total = sum(len(r.files) for r in results) or 1
    done = 0
    handled: set[str] = set()

    for r in results:
        if r.target.kind == "recycle_bin":
            if not (r.count or r.size):
                continue
            try:
                ok = (recycle_api or _recycle_api()).empty_recycle_bin()
            except OSError as e:
                ok = False
                rep.skipped.append(("Recycle Bin", str(e)))
            rep.recycle_bin = ok
            if ok:
                rep.freed += r.size
            lg.info("recycle bin: %s (%d items, %d bytes)", "emptied" if ok else "FAILED", r.count, r.size)
            continue

        dirs: dict[str, tuple[Path, Path]] = {}
        for f in r.files:
            done += 1
            if progress:
                progress(done, total)
            key = os.path.normcase(str(f.path))
            if key in handled:
                continue
            handled.add(key)

            if not is_within(f.path, f.root):
                rep.skipped.append((str(f.path), "outside allowed folder"))
                lg.warning("skip (outside root): %s", f.path)
                continue
            try:
                st = os.lstat(f.path)
            except FileNotFoundError:
                continue
            except OSError as e:
                rep.skipped.append((str(f.path), str(e)))
                continue
            if not stat.S_ISREG(st.st_mode) or _is_link(st):
                rep.skipped.append((str(f.path), "not a regular file"))
                continue
            try:
                _unlink(f.path)
            except FileNotFoundError:
                continue
            except OSError as e:
                reason = "in use or access denied" if isinstance(e, PermissionError) else str(e)
                rep.skipped.append((str(f.path), reason))
                lg.info("skip (%s): %s", reason, f.path)
                continue
            rep.deleted += 1
            rep.freed += st.st_size
            lg.info("deleted %s (%d bytes)", f.path, st.st_size)
            dirs[os.path.normcase(str(f.path.parent))] = (f.path.parent, f.root)

        for parent, root in sorted(dirs.values(), key=lambda x: len(x[0].parts), reverse=True):
            rep.dirs_removed += _prune_empty(parent, root)

    lg.info("cleanup done: %d files, %d bytes, %d empty folders, %d skipped",
            rep.deleted, rep.freed, rep.dirs_removed, len(rep.skipped))
    return rep
