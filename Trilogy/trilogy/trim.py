"""SSD TRIM via Optimize-Volume -ReTrim.

Never runs a classic defrag. Drives that report MediaType HDD are refused.
Needs administrator rights.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Callable

from trilogy import log
from trilogy.util import IS_WINDOWS

CREATE_NO_WINDOW = 0x08000000

SSD, HDD, UNKNOWN = "SSD", "HDD", "Unknown"

Runner = Callable[[list[str], int], tuple[int, str]]  # (cmd, timeout) -> (exit code, output)


@dataclass
class TrimResult:
    ok: bool
    media: str
    output: str


def drive_letter(value: str) -> str:
    v = (value or "").strip().rstrip("\\/").rstrip(":")
    if not re.fullmatch(r"[A-Za-z]", v):
        raise ValueError(f"bad drive letter: {value!r}")
    return v.upper()


def _ps(script: str) -> list[str]:
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script]


def media_type_cmd(letter: str) -> list[str]:
    d = drive_letter(letter)
    return _ps("$ErrorActionPreference='Stop'; "
               f"$n = (Get-Partition -DriveLetter {d}).DiskNumber; "
               "$m = (Get-PhysicalDisk | Where-Object DeviceId -eq \"$n\").MediaType; "
               "if ($m) { \"$m\" } else { 'Unspecified' }")


def retrim_cmd(letter: str) -> list[str]:
    return _ps(f"Optimize-Volume -DriveLetter {drive_letter(letter)} -ReTrim -Verbose 4>&1")


def parse_media(output: str) -> str:
    lines = [x.strip() for x in (output or "").splitlines() if x.strip()]
    v = lines[-1].upper() if lines else ""
    return SSD if v in ("SSD", "SCM") else HDD if v == "HDD" else UNKNOWN


def _run(cmd: list[str], timeout: int) -> tuple[int, str]:
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=CREATE_NO_WINDOW if IS_WINDOWS else 0)
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


def media_type(letter: str, runner: Runner | None = None) -> str:
    try:
        code, out = (runner or _run)(media_type_cmd(letter), 60)
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    return parse_media(out) if code == 0 else UNKNOWN


def retrim(letter: str, runner: Runner | None = None) -> TrimResult:
    d = drive_letter(letter)
    runner = runner or _run
    media = media_type(d, runner)
    if media == HDD:
        log.get().info("trim %s: skipped, drive is HDD", d)
        return TrimResult(False, media, f"{d}: is a hard disk. TRIM is for SSDs only, nothing was changed.")
    try:
        code, out = runner(retrim_cmd(d), 1800)
    except (OSError, subprocess.SubprocessError) as e:
        return TrimResult(False, media, f"could not start Optimize-Volume: {e}")
    log.get().info("trim %s: (%s) exit code %d", d, media, code)
    return TrimResult(code == 0, media, out or ("done" if code == 0 else "failed"))
