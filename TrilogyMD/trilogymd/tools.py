"""yt-dlp, FFmpeg and Deno: find them, ask their version, download them.

Downloads come from each project's own GitHub releases and are checked
against the SHA-256 sums published next to them before anything is kept.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import ssl
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from trilogymd import log, process
from trilogymd.util import IS_WINDOWS, bin_dir

EXE = ".exe" if IS_WINDOWS else ""
USER_AGENT = "TrilogyMD"


@dataclass(frozen=True)
class Tool:
    key: str
    label: str
    purpose: str
    files: tuple[str, ...]        # executables it provides
    url: str
    sums_url: str
    sums_name: str                # file name inside the sums file
    version_args: tuple[str, ...]


TOOLS: dict[str, Tool] = {
    "yt-dlp": Tool(
        "yt-dlp", "yt-dlp", "Downloads videos and music from websites",
        ("yt-dlp",),
        "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
        "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS",
        "yt-dlp.exe", ("--version",)),
    "ffmpeg": Tool(
        "ffmpeg", "FFmpeg", "Converts, cuts and compresses; also joins video and audio after a download",
        ("ffmpeg", "ffprobe"),
        "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
        "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/checksums.sha256",
        "ffmpeg-master-latest-win64-gpl.zip", ("-version",)),
    "deno": Tool(
        "deno", "Deno", "Lets yt-dlp read YouTube pages (YouTube needs it, other sites don't)",
        ("deno",),
        "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip",
        "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip.sha256sum",
        "deno-x86_64-pc-windows-msvc.zip", ("--version",)),
}


def locate(name: str, folder: Path | None = None) -> Path | None:
    """Our own copy first (it is the one the user can update), then PATH."""
    folder = folder or bin_dir()
    own = folder / (name + EXE)
    if own.is_file():
        return own
    found = shutil.which(name)
    return Path(found) if found else None


def version(tool: Tool, path: Path) -> str | None:
    try:
        out = process.check_output([str(path), *tool.version_args], timeout=20)
    except (OSError, process.subprocess.SubprocessError):
        log.get().warning("cannot run %s", path, exc_info=True)
        return None
    return parse_version(tool.key, out)


def parse_version(key: str, text: str) -> str | None:
    first = text.strip().splitlines()[0] if text.strip() else ""
    if key == "ffmpeg":
        m = re.match(r"ffmpeg version (\S+)", first)
        if not m:
            return None
        v = m.group(1)
        # nightly builds: N-118512-g1b2c3d4-20250101 -> keep it short
        nightly = re.match(r"N-(\d+)-g[0-9a-f]+-(\d{8})", v)
        return f"build {nightly.group(2)}" if nightly else v
    if key == "deno":
        m = re.match(r"deno (\S+)", first)
        return m.group(1) if m else None
    return first or None


def parse_sums(text: str, filename: str) -> str | None:
    """Accepts 'HASH  name' lines (sha256sum style) and PowerShell's
    Get-FileHash listing, which holds a single hash."""
    hashes = re.findall(r"\b[0-9a-fA-F]{64}\b", text)
    for line in text.splitlines():
        m = re.search(r"\b([0-9a-fA-F]{64})\b", line)
        if m and re.search(r"(^|[\s*/\\])" + re.escape(filename) + r"\s*$", line):
            return m.group(1).lower()
    if len(set(h.lower() for h in hashes)) == 1 and filename.lower() in text.lower():
        return hashes[0].lower()
    if len(set(h.lower() for h in hashes)) == 1 and "Hash" in text:
        return hashes[0].lower()
    return None


class DownloadError(Exception):
    pass


def _open(url: str, timeout: float = 30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context())


def fetch_text(url: str) -> str:
    with _open(url) as r:
        return r.read(1 << 20).decode("utf-8", "replace")


def download(url: str, dest: Path, progress: Callable[[int, int | None], None] | None = None,
             cancelled: Callable[[], bool] = lambda: False) -> str:
    """Saves url to dest and returns its SHA-256."""
    sha = hashlib.sha256()
    with _open(url) as r, open(dest, "wb") as f:
        total = r.headers.get("Content-Length")
        total_n = int(total) if total and total.isdigit() else None
        done = 0
        while True:
            if cancelled():
                raise process.Cancelled()
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total_n)
    return sha.hexdigest()


def install(tool: Tool, progress: Callable[[int, int | None], None] | None = None,
            cancelled: Callable[[], bool] = lambda: False, folder: Path | None = None,
            fetch=fetch_text, get=download) -> list[Path]:
    """Download, check the hash, put the executables into folder. Returns them."""
    folder = folder or bin_dir()
    expected = parse_sums(fetch(tool.sums_url), tool.sums_name)
    if not expected:
        raise DownloadError(f"Could not read the checksum for {tool.label}.")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        tmp_path = Path(tmp) / tool.sums_name
        actual = get(tool.url, tmp_path, progress, cancelled)
        if actual.lower() != expected:
            raise DownloadError(f"{tool.label} download is damaged (checksum does not match). Try again.")
        installed: list[Path] = []
        if tool.sums_name.endswith(".zip"):
            installed = _unzip(tmp_path, tool.files, folder)
        else:
            target = folder / (tool.files[0] + EXE)
            _replace(tmp_path, target)
            installed = [target]
    log.get().info("installed %s: %s", tool.key, ", ".join(map(str, installed)))
    return installed


def _unzip(archive: Path, names: tuple[str, ...], folder: Path) -> list[Path]:
    wanted = {n + EXE for n in names} | {n + ".exe" for n in names}
    out: list[Path] = []
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            base = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
            if info.is_dir() or base not in wanted:
                continue
            tmp = folder / (base + ".new")
            with z.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            target = folder / base
            _replace(tmp, target)
            out.append(target)
    got = {p.name.removesuffix(".exe") for p in out}
    missing = [n for n in names if n not in got]
    if missing:
        raise DownloadError("The download did not contain " + ", ".join(missing))
    return out


def _replace(src: Path, target: Path) -> None:
    try:
        os.replace(src, target)
    except PermissionError as e:
        raise DownloadError(f"{target.name} is in use. Wait for downloads and conversions to finish, "
                            "then try again.") from e
    if not IS_WINDOWS:
        target.chmod(0o755)
