"""The work itself, without any window: run on a worker thread, report through emit()."""

from __future__ import annotations

import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from trilogymd import log, media, process, tools, ytdlp
from trilogymd.util import format_bytes, format_duration

# emit(status text, fraction 0..1 or None)
Emit = Callable[[str, "float | None"], None]


class JobError(Exception):
    pass


class MissingTool(JobError):
    def __init__(self, label: str):
        super().__init__(f"{label} is missing. Get it on the Settings tab.")
        self.label = label


@dataclass
class Toolbox:
    ytdlp: Path | None = None
    ffmpeg: Path | None = None
    ffprobe: Path | None = None
    deno: Path | None = None

    @classmethod
    def find(cls, folder: Path | None = None) -> "Toolbox":
        return cls(tools.locate("yt-dlp", folder), tools.locate("ffmpeg", folder),
                   tools.locate("ffprobe", folder), tools.locate("deno", folder))

    def need_ffmpeg(self) -> tuple[str, str]:
        if not self.ffmpeg or not self.ffprobe:
            raise MissingTool("FFmpeg")
        return str(self.ffmpeg), str(self.ffprobe)


def probe(box: Toolbox, path: Path) -> media.Info:
    _, ffprobe = box.need_ffmpeg()
    try:
        out = process.check_output(media.probe_args(ffprobe, path), timeout=60)
        return media.parse_probe(path, out)
    except process.subprocess.CalledProcessError as e:
        raise JobError(_last_error(e.stderr.splitlines()) or "FFmpeg can't read this file.") from e
    except (OSError, process.subprocess.TimeoutExpired, ValueError) as e:
        raise JobError("This doesn't look like a video or audio file.") from e


# -- downloads ------------------------------------------------------------------

def download(runner: process.Runner, box: Toolbox, url: str, folder: Path, opts: ytdlp.Options,
             emit: Emit) -> list[Path]:
    if not box.ytdlp:
        raise MissingTool("yt-dlp")
    if not box.ffmpeg:
        # without FFmpeg yt-dlp can still fetch single-file formats, but not join or convert
        raise MissingTool("FFmpeg")
    folder.mkdir(parents=True, exist_ok=True)
    ffmpeg_dir = box.ffmpeg.parent
    argv = ytdlp.command(str(box.ytdlp), url, folder, opts, ffmpeg_dir, box.deno)
    files: list[Path] = []
    errors: list[str] = []
    state = {"title": "", "index": None, "count": None, "stage": 0}

    def on_line(line: str) -> None:
        ev = ytdlp.parse_line(line)
        if ev.kind == "title":
            state.update(title=ev.text, index=ev.index, count=ev.count, stage=0)
            emit(_dl_label(state, "Starting"), 0.0)
        elif ev.kind == "progress":
            frac = ev.fraction
            if frac is not None and frac >= 0.999:
                state["stage"] += 1           # video done, audio next (or the other way round)
            parts = []
            if ev.done is not None:
                parts.append(format_bytes(ev.done) + (f" of {format_bytes(ev.total)}" if ev.total else ""))
            if ev.speed:
                parts.append(format_bytes(ev.speed) + "/s")
            if ev.eta is not None and frac is not None and frac < 1:
                parts.append(f"{format_duration(ev.eta)} left")
            emit(_dl_label(state, "  ·  ".join(parts) or "Downloading"), frac)
        elif ev.kind == "file":
            files.append(Path(ev.text))
            emit(_dl_label(state, "Saved"), 1.0)
        elif ev.kind == "error":
            errors.append(ev.text)
        elif "[Merger]" in line or "[ExtractAudio]" in line or "[VideoConvertor]" in line \
                or "[VideoRemuxer]" in line:
            emit(_dl_label(state, "Finishing (joining and converting)"), None)

    rc, tail = runner.run(argv, on_line, env={"PYTHONIOENCODING": "utf-8"})
    if rc and not files:
        raise JobError(errors[-1] if errors else (_last_error(tail) or f"yt-dlp stopped (code {rc})."))
    if errors and files:
        log.get().warning("some items failed: %s", errors)
    return files


def _dl_label(state: dict, text: str) -> str:
    title = state["title"]
    if state["count"] and state["index"]:
        title = f"{state['index']}/{state['count']}  {title}"
    return f"{title}  —  {text}" if title else text


# -- FFmpeg ---------------------------------------------------------------------

def run_plan(runner: process.Runner, plan: media.Plan, emit: Emit, label: str = "Working") -> Path:
    n = len(plan.passes)
    try:
        for i, argv in enumerate(plan.passes):
            stage = f"{label} (pass {i + 1} of {n})" if n > 1 else label

            def on_line(line: str, i=i, stage=stage) -> None:
                sec = media.progress_seconds(line)
                if sec is not None and plan.seconds:
                    frac = (i + min(sec / plan.seconds, 1.0)) / n
                    emit(f"{stage}  {int(frac * 100)}%", frac)

            emit(stage, i / n)
            rc, tail = runner.run(argv, on_line)
            if rc:
                raise JobError(_last_error(tail) or f"FFmpeg stopped (code {rc}).")
    except BaseException:
        _remove(plan.output)
        raise
    finally:
        for p in plan.cleanup:
            _remove(p)
    if not plan.output.is_file() or plan.output.stat().st_size == 0:
        _remove(plan.output)
        raise JobError("FFmpeg finished but wrote nothing.")
    return plan.output


def compress(runner: process.Runner, box: Toolbox, info: media.Info, megabytes: float, out: Path,
             speed: str, emit: Emit, start: float | None = None, end: float | None = None) -> Path:
    ffmpeg, _ = box.need_ffmpeg()
    limit = megabytes * 1_000_000
    squeeze = 1.0
    for attempt in range(3):
        passlog = Path(tempfile.gettempdir()) / f"trilogymd-{uuid.uuid4().hex[:8]}"
        try:
            plan = media.compress(ffmpeg, info, megabytes, out, passlog, speed, start, end, squeeze)
        except media.PlanError as e:
            raise JobError(str(e)) from e
        label = "Compressing" if attempt == 0 else "Compressing again, a bit smaller"
        run_plan(runner, plan, emit, label)
        size = out.stat().st_size
        if size <= limit:
            return out
        log.get().info("%s came out at %d bytes, over %d; retrying", out, size, limit)
        squeeze *= 0.97 * limit / size
        _remove(out)
    raise JobError(f"Could not get it under {megabytes:g} MB. Try a shorter clip.")


def _last_error(lines: list[str]) -> str:
    for line in reversed(lines):
        if media.is_progress_line(line) or line.startswith(ytdlp.MARK):
            continue
        text = line.strip()
        if text.startswith("ERROR:"):
            return ytdlp.clean_error(text)
        if text:
            return text[:300]
    return ""


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        log.get().warning("could not delete %s", path)


# -- tools ----------------------------------------------------------------------

def install_tool(key: str, emit: Emit, cancelled: Callable[[], bool]) -> list[Path]:
    tool = tools.TOOLS[key]

    def progress(done: int, total: int | None) -> None:
        if total:
            emit(f"Downloading {tool.label}  {format_bytes(done)} of {format_bytes(total)}", done / total)
        else:
            emit(f"Downloading {tool.label}  {format_bytes(done)}", None)

    emit(f"Downloading {tool.label}", 0.0)
    try:
        return tools.install(tool, progress, cancelled)
    except tools.DownloadError as e:
        raise JobError(str(e)) from e
    except OSError as e:
        raise JobError(f"Could not download {tool.label}: {e}") from e
