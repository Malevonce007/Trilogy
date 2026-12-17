"""Project cleaner: finds big folders that programming tools rebuild by
themselves (node_modules, build output, Python and framework caches) inside
the folders you choose, and deletes the ones you pick.

A folder is only listed when it is certain to be rebuildable:

- its name is one of KINDS, and the file that proves what it is sits next to
  it (node_modules needs package.json, a Rust target folder needs Cargo.toml,
  .NET bin and obj need a project file, and so on)
- it is not a link or junction, and nothing is ever followed through one
- __pycache__ is only listed when it holds nothing but .pyc files

Every rule is checked again right before deletion. Links inside a folder
(pnpm and npm workspaces use them) are removed as links: what they point to
is never touched. Files in use are skipped, never forced, and everything
deleted or skipped is logged.
"""

from __future__ import annotations

import fnmatch
import os
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping

from trilogy import log
from trilogy.cleanup import _is_link, _norm, _unlink, is_safe_root, is_within, protected_paths

Progress = Callable[[int, int], None]

MAX_DEPTH = 8          # folder levels below a chosen folder
DAY = 86400


@dataclass(frozen=True)
class Kind:
    key: str
    folder: str                    # folder name, compared case-insensitively
    name: str                      # what the list shows
    markers: tuple[str, ...] = ()  # one of these must sit next to the folder (globs allowed)
    inside: tuple[str, ...] = ()   # one of these must be inside the folder
    default: bool = True           # ticked when the project is old enough
    note: str = ""


NODE = ("package.json",)
DOTNET = ("*.csproj", "*.fsproj", "*.vbproj")
GRADLE = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
PY_PROJECT = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "tox.ini")

KINDS: tuple[Kind, ...] = (
    Kind("node_modules", "node_modules", "Node.js packages", NODE, note="npm install brings them back"),
    Kind("next", ".next", "Next.js build cache", NODE),
    Kind("nuxt", ".nuxt", "Nuxt build cache", NODE),
    Kind("svelte", ".svelte-kit", "SvelteKit build cache", NODE),
    Kind("parcel", ".parcel-cache", "Parcel cache", NODE),
    Kind("turbo", ".turbo", "Turborepo cache", NODE),
    Kind("angular", ".angular", "Angular cache", ("angular.json",)),
    Kind("rust", "target", "Rust build output", ("Cargo.toml",), note="cargo build brings it back"),
    Kind("maven", "target", "Maven build output", ("pom.xml",)),
    Kind("gradle_build", "build", "Gradle build output", GRADLE),
    Kind("gradle_cache", ".gradle", "Gradle project cache", GRADLE),
    Kind("dotnet_bin", "bin", ".NET build output (bin)", DOTNET),
    Kind("dotnet_obj", "obj", ".NET build output (obj)", DOTNET),
    Kind("dart_tool", ".dart_tool", "Dart and Flutter cache", ("pubspec.yaml",)),
    Kind("flutter_build", "build", "Flutter build output", ("pubspec.yaml",)),
    Kind("pycache", "__pycache__", "Python bytecode"),
    Kind("pytest", ".pytest_cache", "pytest cache"),
    Kind("mypy", ".mypy_cache", "mypy cache"),
    Kind("ruff", ".ruff_cache", "Ruff cache"),
    Kind("tox", ".tox", "tox environments", PY_PROJECT),
    Kind("venv", ".venv", "Python virtual environment", inside=("pyvenv.cfg",), default=False,
         note="Not ticked by default: packages have to be installed again"),
    Kind("venv2", "venv", "Python virtual environment", inside=("pyvenv.cfg",), default=False,
         note="Not ticked by default: packages have to be installed again"),
)

KIND_BY_KEY = {k.key: k for k in KINDS}
_NAMES = {k.folder.lower() for k in KINDS}

# A folder holding one of these is a project; junk below it is listed under it.
PROJECT_MARKERS = ("package.json", "Cargo.toml", "pom.xml", "pyproject.toml", "setup.py",
                   "requirements.txt", "pubspec.yaml", "angular.json", "go.mod", "composer.json",
                   *GRADLE, *DOTNET, "*.sln", ".git")

# never walked into while searching
SKIP_DIRS = {".git", ".hg", ".svn", "$recycle.bin", "system volume information", "appdata",
             "windows", "program files", "program files (x86)", "programdata",
             # caches that never hold a project, even when they aren't listed themselves
             "node_modules", "__pycache__", ".tox", ".gradle", ".dart_tool", ".next", ".nuxt",
             ".svelte-kit", ".parcel-cache", ".turbo", ".angular", ".pytest_cache", ".mypy_cache",
             ".ruff_cache"}


@dataclass
class JunkFolder:
    path: Path
    kind: Kind
    root: Path             # the chosen folder it was found under
    size: int = 0
    files: int = 0


@dataclass
class Project:
    path: Path
    root: Path
    last_change: float     # newest change to the project's own files (unix time)
    junk: list[JunkFolder] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(j.size for j in self.junk)

    def idle_days(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        return max(int((now - self.last_change) // DAY), 0)


@dataclass
class ProjectScan:
    projects: list[Project] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(p.size for p in self.projects)


@dataclass
class ProjectReport:
    folders: int = 0       # junk folders removed completely
    deleted: int = 0       # files
    freed: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)


# -- folders to look in ---------------------------------------------------------------

_DEFAULT_SUBDIRS = ("source", "Projects", "projects", "Project", "dev", "Dev", "code", "Code",
                    "repos", "git", "GitHub", "workspace", "Documents", "Desktop")


def default_roots(env: Mapping[str, str] | None = None) -> list[Path]:
    """Usual places for code inside the user's profile that exist on this PC."""
    env = os.environ if env is None else env
    home = Path(env.get("USERPROFILE") or env.get("HOME") or Path.home())
    out, seen = [], set()
    for name in _DEFAULT_SUBDIRS:
        p = home / name
        key = _norm(p)
        if p.is_dir() and key not in seen:
            seen.add(key)
            out.append(p)
    return out


_SYSTEM_VARS = ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData",
                "LOCALAPPDATA", "APPDATA")


def _homes(env: Mapping[str, str]) -> set[str]:
    return {_norm(env[k]) for k in ("USERPROFILE", "HOME") if env.get(k)} | {_norm(Path.home())}


def check_root(root: os.PathLike | str, env: Mapping[str, str] | None = None) -> str | None:
    """Why a folder can't be searched, or None if it can. The profile folder
    itself is fine (AppData is skipped), a drive root or Windows is not."""
    env = os.environ if env is None else env
    path = Path(_norm(root))
    if not path.is_absolute() or path.parent == path:
        return "Pick a folder, not a whole drive."
    if not path.is_dir():
        return "That folder doesn't exist."
    norm = os.path.normcase(str(path))
    homes = _homes(env)
    if norm in homes:
        return None
    for var in _SYSTEM_VARS:
        if not env.get(var):
            continue
        p = _norm(env[var])
        if norm == p or is_within(norm, p) or is_within(p, norm):
            return "System and program folders can't be searched."
    if any(is_within(h, norm) for h in homes):   # e.g. C:\Users
        return "Pick your own folder, or one inside it."
    return None


# -- scan -------------------------------------------------------------------------------

def _has(folder: str, patterns: tuple[str, ...], names: list[str] | None = None) -> bool:
    """True if folder holds a file matching one of patterns (.git may be a folder)."""
    if not patterns:
        return True
    if names is None:
        try:
            names = os.listdir(folder)
        except OSError:
            return False
    pats = [p.lower() for p in patterns]
    for n in names:
        low = n.lower()
        hit = [p for p in pats if fnmatch.fnmatchcase(low, p)]
        if not hit:
            continue
        if low == ".git":
            return True
        try:
            st = os.lstat(os.path.join(folder, n))
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and not _is_link(st):
            return True
    return False


def match_kind(path: os.PathLike | str, parent_names: list[str] | None = None) -> Kind | None:
    """The kind of rebuildable folder this is, or None."""
    path = os.fspath(path)
    name = os.path.basename(path).lower()
    if name not in _NAMES:
        return None
    parent = os.path.dirname(path)
    for k in KINDS:
        if k.folder.lower() != name:
            continue
        if not _has(parent, k.markers, parent_names):
            continue
        if k.inside and not _has(path, k.inside):
            continue
        if k.key == "pycache" and not _only_pyc(path):
            continue
        return k
    return None


def _only_pyc(path: str) -> bool:
    try:
        with os.scandir(path) as it:
            for e in it:
                st = e.stat(follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode) or _is_link(st) or \
                        not e.name.lower().endswith((".pyc", ".pyo")):
                    return False
    except OSError:
        return False
    return True


def folder_size(path: os.PathLike | str) -> tuple[int, int]:
    """Bytes and file count, without following links."""
    size = files = 0
    stack = [os.fspath(path)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_link(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                stack.append(e.path)
            elif stat.S_ISREG(st.st_mode):
                size += st.st_size
                files += 1
    return size, files


def _last_change(project: str, names: list[str]) -> float:
    """Newest change to the project's own top-level files and folders."""
    newest = 0.0
    for n in names:
        if n.lower() in _NAMES:
            continue
        try:
            st = os.lstat(os.path.join(project, n))
        except OSError:
            continue
        newest = max(newest, st.st_mtime)
    if not newest:
        try:
            newest = os.lstat(project).st_mtime
        except OSError:
            newest = time.time()
    return newest


def _is_project(names: list[str], folder: str) -> bool:
    return _has(folder, PROJECT_MARKERS, names)


def scan(roots: Iterable[os.PathLike | str], env: Mapping[str, str] | None = None,
         progress: Callable[[str], None] | None = None, max_depth: int = MAX_DEPTH) -> ProjectScan:
    res = ProjectScan()
    env = os.environ if env is None else env
    skip = protected_paths(env) - _homes(env)
    projects: dict[str, Project] = {}
    seen: set[str] = set()

    for root in roots:
        why = check_root(root, env)
        if why:
            res.errors.append(f"{root}: {why}")
            continue
        real_root = Path(os.path.realpath(root))   # keeps the case for display
        # (folder, depth, project it belongs to)
        stack: list[tuple[str, int, str | None]] = [(str(real_root), 0, None)]
        while stack:
            folder, depth, owner = stack.pop()
            key = os.path.normcase(folder)
            if key in seen:
                continue
            seen.add(key)
            if progress:
                progress(folder)
            try:
                with os.scandir(folder) as it:
                    entries = list(it)
            except OSError:
                continue
            names = [e.name for e in entries]
            if owner is None and _is_project(names, folder):
                owner = folder
                projects.setdefault(os.path.normcase(folder), Project(
                    Path(folder), real_root, _last_change(folder, names)))

            for e in entries:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _is_link(st) or not stat.S_ISDIR(st.st_mode):
                    continue
                low = e.name.lower()
                if low in _NAMES:
                    kind = match_kind(e.path, names)
                    if kind and is_safe_root(e.path, env):
                        size, files = folder_size(e.path)
                        if size or files:
                            pkey = os.path.normcase(owner or folder)
                            if pkey not in projects:
                                projects[pkey] = Project(Path(owner or folder), real_root,
                                                         _last_change(owner or folder, names))
                            projects[pkey].junk.append(JunkFolder(Path(e.path), kind, real_root, size, files))
                        continue
                    if kind:
                        continue
                if low in SKIP_DIRS or depth >= max_depth or _norm(e.path) in skip:
                    continue
                stack.append((e.path, depth + 1, owner))

    res.projects = sorted((p for p in projects.values() if p.junk), key=lambda p: -p.size)
    for p in res.projects:
        p.junk.sort(key=lambda j: -j.size)
    return res


def default_pick(scan_result: ProjectScan, idle_days: int, now: float | None = None) -> set[str]:
    """Junk folders to tick: from projects untouched for idle_days or more."""
    picked = set()
    for p in scan_result.projects:
        if p.idle_days(now) >= idle_days:
            picked |= {str(j.path) for j in p.junk if j.kind.default}
    return picked


# -- delete ------------------------------------------------------------------------------

def still_valid(j: JunkFolder, env: Mapping[str, str] | None = None) -> str | None:
    """Why this folder must not be deleted now, or None."""
    try:
        st = os.lstat(j.path)
    except FileNotFoundError:
        return "gone"
    except OSError as e:
        return str(e)
    if _is_link(st) or not stat.S_ISDIR(st.st_mode):
        return "no longer a plain folder"
    if not is_within(j.path, j.root):
        return "outside the chosen folder"
    if not is_safe_root(j.path, env):
        return "protected folder"
    kind = match_kind(j.path)
    if kind is None or kind.folder.lower() != j.kind.folder.lower():
        return "no longer looks rebuildable"
    return None


def _remove_link(path: str) -> None:
    try:
        os.unlink(path)
    except (IsADirectoryError, PermissionError):
        os.rmdir(path)  # directory junction or symlink on Windows


def delete_folder(path: os.PathLike | str, rep: ProjectReport, tick: Callable[[], None] | None = None) -> bool:
    """Deletes everything inside path, then path. Links are removed, never
    followed. Returns True if the folder is gone."""
    lg = log.get()
    top = os.fspath(path)
    order: list[str] = []          # folders, parents before children
    stack = [top]
    while stack:
        d = stack.pop()
        order.append(d)
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError as e:
            rep.skipped.append((d, str(e)))
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError as err:
                rep.skipped.append((e.path, str(err)))
                continue
            if _is_link(st):
                try:
                    _remove_link(e.path)
                except OSError as err:
                    rep.skipped.append((e.path, str(err)))
                continue
            if stat.S_ISDIR(st.st_mode):
                stack.append(e.path)
                continue
            try:
                _unlink(Path(e.path))
            except FileNotFoundError:
                continue
            except OSError as err:
                reason = "in use or access denied" if isinstance(err, PermissionError) else str(err)
                rep.skipped.append((e.path, reason))
                lg.info("skip (%s): %s", reason, e.path)
                continue
            rep.deleted += 1
            rep.freed += st.st_size
            if tick:
                tick()
    gone = True
    for d in reversed(order):
        try:
            os.rmdir(d)
        except FileNotFoundError:
            pass
        except OSError:
            if d == top:
                gone = False
    return gone


def clean(folders: Iterable[JunkFolder], progress: Progress | None = None,
          env: Mapping[str, str] | None = None) -> ProjectReport:
    lg = log.get()
    rep = ProjectReport()
    folders = list(folders)
    total = sum(j.files for j in folders) or 1
    done = [0]

    def tick():
        done[0] += 1
        if progress:
            progress(min(done[0], total), total)

    for j in folders:
        why = still_valid(j, env)
        if why == "gone":
            continue
        if why:
            rep.skipped.append((str(j.path), why))
            lg.warning("skip folder (%s): %s", why, j.path)
            continue
        before = rep.freed
        if delete_folder(j.path, rep, tick):
            rep.folders += 1
        lg.info("project junk %s (%s): %d bytes freed", j.path, j.kind.key, rep.freed - before)
    if progress:
        progress(total, total)
    lg.info("project clean done: %d folders, %d files, %d bytes, %d skipped",
            rep.folders, rep.deleted, rep.freed, len(rep.skipped))
    return rep


def describe_age(days: int) -> str:
    """'today', '3 days ago', '5 months ago'..."""
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    for limit, unit, size in ((14, "day", 1), (60, "week", 7), (730, "month", 30), (10**9, "year", 365)):
        if days < limit:
            n = days // size
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    raise AssertionError("unreachable")
