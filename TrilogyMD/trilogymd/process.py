"""Run a command-line tool, read its output line by line, stop it on request."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
from collections import deque
from typing import Callable, Sequence

from trilogymd import log
from trilogymd.util import IS_WINDOWS

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


class Cancelled(Exception):
    pass


class Runner:
    """One process at a time. cancel() may be called from any thread."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.cancelled = threading.Event()

    def reset(self) -> None:
        self.cancelled.clear()

    def run(self, argv: Sequence[str], on_line: Callable[[str], None] | None = None,
            env: dict[str, str] | None = None, tail: int = 40) -> tuple[int, list[str]]:
        """Returns (exit code, last lines of output). Raises Cancelled."""
        if self.cancelled.is_set():
            raise Cancelled()
        kwargs: dict = {}
        if IS_WINDOWS:
            kwargs["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        full_env = dict(os.environ)
        if env:
            full_env.update(env)
        log.get().info("run %s", subprocess.list2cmdline(list(argv)))
        proc = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=full_env, text=True,
                                encoding="utf-8", errors="replace", bufsize=1, **kwargs)
        with self._lock:
            self._proc = proc
        last: deque[str] = deque(maxlen=tail)
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip("\r\n")
                if not line:
                    continue
                last.append(line)
                if on_line:
                    on_line(line)
            rc = proc.wait()
        finally:
            with self._lock:
                self._proc = None
        if self.cancelled.is_set():
            raise Cancelled()
        if rc:
            log.get().warning("exit code %s, last output:\n%s", rc, "\n".join(last))
        return rc, list(last)

    def cancel(self) -> None:
        self.cancelled.set()
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        kill_tree(proc)


def kill_tree(proc: subprocess.Popen) -> None:
    """yt-dlp starts ffmpeg itself, so the children have to go too."""
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           creationflags=CREATE_NO_WINDOW, timeout=10)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def check_output(argv: Sequence[str], timeout: float = 30) -> str:
    kwargs: dict = {"creationflags": CREATE_NO_WINDOW} if IS_WINDOWS else {}
    out = subprocess.run(list(argv), capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, **kwargs)
    if out.returncode:
        raise subprocess.CalledProcessError(out.returncode, argv, out.stdout, out.stderr)
    return out.stdout
