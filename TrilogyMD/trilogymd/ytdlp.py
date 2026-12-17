"""The yt-dlp command line and what it prints back."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

VIDEO_QUALITIES = {"Best available": None, "2160p (4K)": 2160, "1440p": 1440, "1080p": 1080,
                   "720p": 720, "480p": 480, "360p": 360}
AUDIO_FORMATS = ("mp3", "m4a", "opus", "flac", "wav")

MARK = "TMD|"
PROGRESS_TEMPLATE = (MARK + "P|%(info.playlist_index)s|%(info.playlist_count)s|"
                     "%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
                     "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s")
TITLE_TEMPLATE = MARK + "T|%(playlist_index)s|%(playlist_count)s|%(title)s"
FILE_TEMPLATE = MARK + "F|%(filepath)s"
# "Title [1080p].mp4" for video and "Title.mp3" for audio, so getting both never clashes
VIDEO_NAME = "%(title).150B [%(height&{}p|video)s].%(ext)s"
AUDIO_NAME = "%(title).150B.%(ext)s"


@dataclass
class Options:
    audio_only: bool = False
    height: int | None = 1080
    compatible: bool = True          # H.264 + AAC in MP4: plays on phones, WhatsApp, old TVs
    audio_format: str = "mp3"
    playlist: bool = False
    subtitles: bool = False


def command(ytdlp: str, url: str, folder: Path, opts: Options, ffmpeg_dir: Path | None = None,
            deno: Path | None = None) -> list[str]:
    args = [ytdlp, "--ignore-config", "--newline", "--progress", "--no-colors", "--encoding", "utf-8",
            "--progress-template", PROGRESS_TEMPLATE,
            "--print", "before_dl:" + TITLE_TEMPLATE,
            "--print", "after_move:" + FILE_TEMPLATE,
            "--no-simulate", "--no-mtime", "--windows-filenames",
            "-P", str(folder), "-o", AUDIO_NAME if opts.audio_only else VIDEO_NAME,
            "--yes-playlist" if opts.playlist else "--no-playlist"]
    if ffmpeg_dir:
        args += ["--ffmpeg-location", str(ffmpeg_dir)]
    if deno:
        args += ["--js-runtimes", f"deno:{deno}"]
    if opts.audio_only:
        args += ["-f", "ba/b", "-x", "--audio-format", opts.audio_format, "--audio-quality", "0",
                 "--embed-metadata"]
        if opts.audio_format in ("mp3", "m4a", "flac"):
            args += ["--embed-thumbnail"]
    else:
        sort = []
        if opts.height:
            sort.append(f"res:{opts.height}")
        if opts.compatible:
            sort += ["vcodec:h264", "acodec:aac"]
        args += ["-f", "bv*+ba/b"]
        if sort:
            args += ["-S", ",".join(sort)]
        if opts.compatible:
            args += ["--merge-output-format", "mp4", "--remux-video", "mp4", "--embed-thumbnail"]
        args += ["--embed-metadata"]
        if opts.subtitles:
            args += ["--write-subs", "--sub-langs", "en.*,id.*", "--embed-subs"]
    args += ["--", url]
    return args


@dataclass
class Event:
    kind: str                          # progress, title, file, error, line
    index: int | None = None
    count: int | None = None
    done: int | None = None
    total: int | None = None
    speed: float | None = None
    eta: int | None = None
    text: str = ""

    @property
    def fraction(self) -> float | None:
        if self.done is not None and self.total:
            return min(self.done / self.total, 1.0)
        return None


def parse_line(line: str) -> Event:
    if line.startswith(MARK):
        kind, _, rest = line[len(MARK):].partition("|")
        if kind == "P":
            f = rest.split("|")
            f += ["NA"] * (7 - len(f))
            total = _int(f[3]) or _int(f[4])
            return Event("progress", _int(f[0]), _int(f[1]), _int(f[2]), total, _num(f[5]), _int(f[6]))
        if kind == "T":
            idx, _, rest2 = rest.partition("|")
            cnt, _, title = rest2.partition("|")
            return Event("title", _int(idx), _int(cnt), text=title)
        if kind == "F":
            return Event("file", text=rest)
    if line.startswith("ERROR:"):
        return Event("error", text=clean_error(line))
    return Event("line", text=line)


def clean_error(line: str) -> str:
    msg = line[len("ERROR:"):].strip()
    # "[youtube] abc123: Video unavailable" -> "Video unavailable"
    if msg.startswith("[") and "]" in msg:
        msg = msg.split("]", 1)[1].strip()
        head, sep, tail = msg.partition(": ")
        if sep and " " not in head:
            msg = tail
    msg = msg.split(" (caused by ")[0]
    low = msg.lower()
    if "unsupported url" in low:
        return "This website isn't supported, or the link is not a video page."
    if "sign in to confirm" in low or "confirm you" in low and "bot" in low:
        return "YouTube asks to sign in to confirm you're not a bot. Try again later."
    if "private video" in low:
        return "This video is private."
    if "requested format is not available" in low:
        return "That quality isn't available for this video. Pick another one."
    if "ffmpeg" in low and ("not found" in low or "not installed" in low):
        return "FFmpeg is needed for this. Get it on the Settings tab."
    return msg[:300]


def _int(v: str) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _num(v: str) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
