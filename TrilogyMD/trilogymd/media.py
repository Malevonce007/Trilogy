"""What a file holds (ffprobe) and the FFmpeg commands for convert, compress and trim."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from trilogymd.util import ffmpeg_time

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg",
              ".ts", ".mts", ".m2ts", ".3gp", ".ogv", ".gif"}
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif",
              ".alac", ".amr", ".mka"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS


@dataclass
class Info:
    path: Path
    duration: float | None = None
    size: int = 0
    width: int = 0
    height: int = 0
    vcodec: str | None = None
    acodec: str | None = None
    fps: float | None = None
    audio_kbps: int | None = None

    @property
    def has_video(self) -> bool:
        return self.vcodec is not None

    @property
    def has_audio(self) -> bool:
        return self.acodec is not None


def probe_args(ffprobe: str, path: Path) -> list[str]:
    return [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]


def parse_probe(path: Path, text: str) -> Info:
    data = json.loads(text or "{}")
    info = Info(path)
    fmt = data.get("format") or {}
    info.duration = _float(fmt.get("duration"))
    info.size = int(_float(fmt.get("size")) or 0)
    for st in data.get("streams") or []:
        kind = st.get("codec_type")
        if kind == "video" and info.vcodec is None:
            if (st.get("disposition") or {}).get("attached_pic"):
                continue          # cover art inside an MP3/M4A, not a video
            info.vcodec = st.get("codec_name") or "unknown"
            info.width = int(st.get("width") or 0)
            info.height = int(st.get("height") or 0)
            info.fps = _rate(st.get("avg_frame_rate")) or _rate(st.get("r_frame_rate"))
            if info.duration is None:
                info.duration = _float(st.get("duration"))
        elif kind == "audio" and info.acodec is None:
            info.acodec = st.get("codec_name") or "unknown"
            br = _float(st.get("bit_rate"))
            info.audio_kbps = int(br / 1000) if br else None
            if info.duration is None:
                info.duration = _float(st.get("duration"))
    if info.vcodec is None and info.acodec is None:
        raise ValueError("no audio or video in this file")
    return info


def _float(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f >= 0 else None


def _rate(v) -> float | None:
    if not v or v == "0/0":
        return None
    try:
        a, _, b = str(v).partition("/")
        r = float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return None
    return r if 0 < r < 1000 else None


# -- progress -------------------------------------------------------------------

def progress_seconds(line: str) -> float | None:
    """Reads FFmpeg's `-progress pipe:1` lines. Returns seconds done, or None."""
    key, sep, value = line.partition("=")
    if not sep:
        return None
    if key in ("out_time_us", "out_time_ms"):    # both are microseconds, despite the name
        try:
            us = int(value)
        except ValueError:
            return None
        return us / 1_000_000 if us >= 0 else None
    return None


PROGRESS_KEYS = {"frame", "fps", "bitrate", "total_size", "out_time_us", "out_time_ms", "out_time",
                 "dup_frames", "drop_frames", "speed", "progress", "stream_0_0_q", "stream_1_0_q"}


def is_progress_line(line: str) -> bool:
    key = line.partition("=")[0]
    return key in PROGRESS_KEYS or key.startswith("stream_")


# -- presets --------------------------------------------------------------------

@dataclass(frozen=True)
class Format:
    key: str
    label: str
    ext: str
    video: bool          # needs a video stream


FORMATS: list[Format] = [
    Format("mp4", "MP4 video (H.264, plays everywhere)", "mp4", True),
    Format("mkv", "MKV video (H.264)", "mkv", True),
    Format("webm", "WebM video (VP9, for the web)", "webm", True),
    Format("mov", "MOV video (H.264)", "mov", True),
    Format("gif", "GIF animation", "gif", True),
    Format("mp3", "MP3 audio", "mp3", False),
    Format("m4a", "M4A audio (AAC)", "m4a", False),
    Format("opus", "Opus audio", "opus", False),
    Format("ogg", "OGG audio (Vorbis)", "ogg", False),
    Format("flac", "FLAC audio (lossless)", "flac", False),
    Format("wav", "WAV audio (uncompressed)", "wav", False),
]
FORMAT_BY_KEY = {f.key: f for f in FORMATS}

QUALITIES = ("High", "Balanced", "Small file")
SPEEDS = {"Faster": "veryfast", "Balanced": "medium", "Smaller and sharper (slow)": "slow"}
MAX_HEIGHTS = {"Original": None, "2160p": 2160, "1440p": 1440, "1080p": 1080, "720p": 720,
               "480p": 480, "360p": 360}

_X264_CRF = {"High": 18, "Balanced": 23, "Small file": 28}
_VP9_CRF = {"High": 28, "Balanced": 33, "Small file": 38}
_AAC = {"High": 256, "Balanced": 192, "Small file": 128}
_MP3_Q = {"High": 0, "Balanced": 2, "Small file": 5}      # LAME VBR, 0 is best
_OPUS = {"High": 160, "Balanced": 128, "Small file": 96}
_VORBIS_Q = {"High": 7, "Balanced": 5, "Small file": 3}
_GIF = {"High": (640, 15), "Balanced": (480, 12), "Small file": (360, 10)}

# what can be copied into each container as is (no quality loss, seconds instead of minutes)
_COPY_OK = {
    "mp4": ({"h264", "hevc", "av1", "mpeg4"}, {"aac", "mp3", "ac3", "eac3", "alac", "opus"}),
    "mov": ({"h264", "hevc", "prores", "mpeg4"}, {"aac", "mp3", "alac", "pcm_s16le", "pcm_s24le"}),
    "mkv": (None, None),     # anything
    "webm": ({"vp8", "vp9", "av1"}, {"opus", "vorbis"}),
    "m4a": (None, {"aac", "alac"}),
    "mp3": (None, {"mp3"}),
    "opus": (None, {"opus"}),
    "ogg": (None, {"vorbis", "opus"}),
    "flac": (None, {"flac"}),
}


@dataclass
class Plan:
    """One job: one or more FFmpeg runs, then the file it writes."""
    passes: list[list[str]]
    output: Path
    seconds: float | None                      # length of the result, for the progress bar
    note: str = ""
    cleanup: list[Path] = field(default_factory=list)


class PlanError(Exception):
    pass


def _base(ffmpeg: str) -> list[str]:
    return [ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]


def _input(info: Info, start: float | None, end: float | None) -> list[str]:
    args: list[str] = []
    if start:
        args += ["-ss", ffmpeg_time(start)]
    if end is not None:
        args += ["-to", ffmpeg_time(end)]
    return args + ["-i", str(info.path)]


def clip_length(info: Info, start: float | None, end: float | None) -> float | None:
    if info.duration is None:
        return None if end is None else end - (start or 0)
    s = min(max(start or 0, 0), info.duration)
    e = info.duration if end is None else min(max(end, 0), info.duration)
    return max(e - s, 0)


def check_range(info: Info, start: float | None, end: float | None) -> None:
    if start is not None and end is not None and end <= start:
        raise PlanError("The end time has to be after the start time.")
    if info.duration is not None and start is not None and start >= info.duration:
        raise PlanError("The start time is past the end of the file.")


def _scale(max_h: int | None) -> list[str]:
    # never upscale; -2 keeps the width even, which H.264 needs
    return [f"scale=-2:'min(ih,{max_h})'"] if max_h else []


def convert(ffmpeg: str, info: Info, fmt: Format, out: Path, quality: str = "Balanced",
            max_height: int | None = None, copy_when_possible: bool = True,
            start: float | None = None, end: float | None = None) -> Plan:
    check_range(info, start, end)
    if fmt.video and not info.has_video:
        raise PlanError("This file has no video. Pick an audio format.")
    if not info.has_audio and not fmt.video:
        raise PlanError("This file has no sound to convert.")
    seconds = clip_length(info, start, end)
    args = _base(ffmpeg) + _input(info, start, end)
    vcopy, acopy = _COPY_OK.get(fmt.key, (set(), set()))
    note = ""

    if fmt.key == "gif":
        width, fps = _GIF[quality]
        if max_height:
            width = min(width, max_height * 16 // 9)
        graph = (f"fps={fps},scale='min({width},iw)':-2:flags=lanczos,split[a][b];"
                 "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4")
        args += ["-map", "0:v:0", "-vf", graph, "-loop", "0", "-an"]
    elif fmt.video:
        args += ["-map", "0:v:0", "-map", "0:a:0?", "-dn", "-sn"]
        can_copy_v = copy_when_possible and not max_height and not start and end is None and (
            vcopy is None or info.vcodec in vcopy)
        can_copy_a = copy_when_possible and not start and end is None and (
            not info.has_audio or acopy is None or info.acodec in acopy)
        if can_copy_v:
            args += ["-c:v", "copy"]
            note = "copied without re-encoding"
        elif fmt.key == "webm":
            args += ["-c:v", "libvpx-vp9", "-crf", str(_VP9_CRF[quality]), "-b:v", "0",
                     "-row-mt", "1", "-deadline", "good", "-cpu-used", "2", "-pix_fmt", "yuv420p"]
        else:
            args += ["-c:v", "libx264", "-preset", "medium", "-crf", str(_X264_CRF[quality]),
                     "-pix_fmt", "yuv420p"]
        if not can_copy_v and max_height:
            args += ["-vf", ",".join(_scale(max_height))]
        if info.has_audio:
            if can_copy_a:
                args += ["-c:a", "copy"]
            elif fmt.key == "webm":
                args += ["-c:a", "libopus", "-b:a", f"{_OPUS[quality]}k"]
            else:
                args += ["-c:a", "aac", "-b:a", f"{_AAC[quality]}k"]
        if fmt.key in ("mp4", "mov"):
            args += ["-movflags", "+faststart"]
    else:
        args += ["-map", "0:a:0", "-vn", "-sn", "-dn"]
        can_copy_a = (copy_when_possible and not start and end is None and acopy is not None
                      and info.acodec in acopy)
        if can_copy_a:
            args += ["-c:a", "copy"]
            note = "copied without re-encoding"
        elif fmt.key == "mp3":
            args += ["-c:a", "libmp3lame", "-q:a", str(_MP3_Q[quality])]
        elif fmt.key == "m4a":
            args += ["-c:a", "aac", "-b:a", f"{_AAC[quality]}k"]
        elif fmt.key == "opus":
            args += ["-c:a", "libopus", "-b:a", f"{_OPUS[quality]}k"]
        elif fmt.key == "ogg":
            args += ["-c:a", "libvorbis", "-q:a", str(_VORBIS_Q[quality])]
        elif fmt.key == "flac":
            args += ["-c:a", "flac"]
        elif fmt.key == "wav":
            args += ["-c:a", "pcm_s16le"]
        if fmt.key == "m4a":
            args += ["-movflags", "+faststart"]
    args.append(str(out))
    return Plan([args], out, seconds, note)


# -- compress to a size ---------------------------------------------------------

@dataclass(frozen=True)
class Target:
    key: str
    label: str
    megabytes: float | None


TARGETS: list[Target] = [
    Target("whatsapp", "WhatsApp (16 MB)", 16),
    Target("discord", "Discord (10 MB)", 10),
    Target("discord50", "Discord Nitro Basic (50 MB)", 50),
    Target("email", "Email attachment (25 MB)", 25),
    Target("custom", "Custom size", None),
]
TARGET_BY_KEY = {t.key: t for t in TARGETS}

# MB as 1,000,000 bytes is the smaller reading, so the result fits either way;
# the margin leaves room for the container's own overhead
OVERHEAD = 0.96
MIN_VIDEO_KBPS = 80


@dataclass
class Budget:
    total_kbps: int
    video_kbps: int
    audio_kbps: int
    max_height: int | None
    max_fps: int | None


def budget(megabytes: float, seconds: float, has_video: bool, has_audio: bool,
           source_height: int = 0, squeeze: float = 1.0) -> Budget:
    if seconds <= 0:
        raise PlanError("The clip has no length.")
    total = int(megabytes * 1_000_000 * 8 * OVERHEAD * squeeze / seconds / 1000)
    if not has_video:
        audio = max(32, min(total, 320))
        if total < 32:
            raise PlanError(_too_long(megabytes, seconds, 32))
        return Budget(total, 0, audio, None, None)
    audio = 0
    if has_audio:
        audio = 128 if total >= 1500 else 96 if total >= 600 else 64 if total >= 250 else 48 if total >= 160 else 32
    video = total - audio
    if video < MIN_VIDEO_KBPS:
        raise PlanError(_too_long(megabytes, seconds, MIN_VIDEO_KBPS + audio))
    # fewer pixels look better than a smeared big picture
    if video >= 6000:
        cap = None
    elif video >= 2500:
        cap = 1080
    elif video >= 1200:
        cap = 720
    elif video >= 600:
        cap = 480
    elif video >= 300:
        cap = 360
    else:
        cap = 240
    if cap and source_height and source_height <= cap:
        cap = None
    fps = 30 if video < 2500 else None
    return Budget(total, video, audio, cap, fps)


def _too_long(megabytes: float, seconds: float, min_kbps: int) -> str:
    longest = megabytes * 1_000_000 * 8 * OVERHEAD / (min_kbps * 1000)
    from trilogymd.util import format_duration
    return (f"This clip is too long to fit in {megabytes:g} MB and still be watchable. "
            f"Cut it to about {format_duration(longest)} or less, or pick a bigger size.")


def compress(ffmpeg: str, info: Info, megabytes: float, out: Path, passlog: Path,
             speed: str = "medium", start: float | None = None, end: float | None = None,
             squeeze: float = 1.0) -> Plan:
    check_range(info, start, end)
    seconds = clip_length(info, start, end)
    if not seconds:
        raise PlanError("Could not read how long this file is.")
    b = budget(megabytes, seconds, info.has_video, info.has_audio, info.height, squeeze)
    src = _input(info, start, end)

    if not info.has_video:
        args = _base(ffmpeg) + src + ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame",
                                       "-b:a", f"{b.audio_kbps}k", str(out)]
        return Plan([args], out, seconds, f"{b.audio_kbps} kb/s")

    video = ["-map", "0:v:0", "-c:v", "libx264", "-preset", speed, "-b:v", f"{b.video_kbps}k",
             "-maxrate", f"{int(b.video_kbps * 1.5)}k", "-bufsize", f"{b.video_kbps * 2}k",
             "-pix_fmt", "yuv420p", "-passlogfile:v", str(passlog)]
    filters = _scale(b.max_height)
    if filters:
        video += ["-vf", ",".join(filters)]
    if b.max_fps and (info.fps or 0) > b.max_fps + 0.5:
        video += ["-fpsmax", str(b.max_fps)]
    null = "NUL" if _windows() else "/dev/null"
    first = _base(ffmpeg) + src + video + ["-pass:v", "1", "-an", "-f", "null", null]
    audio = ["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{b.audio_kbps}k"] if info.has_audio else ["-an"]
    second = _base(ffmpeg) + src + video + ["-pass:v", "2"] + audio + ["-movflags", "+faststart", str(out)]
    shape = f"{b.max_height}p, " if b.max_height else ""
    cleanup = [passlog.with_name(passlog.name + s) for s in ("-0.log", "-0.log.mbtree", "-0.log.temp",
                                                             "-0.log.mbtree.temp")]
    return Plan([first, second], out, seconds, f"{shape}{b.video_kbps} kb/s", cleanup)


def _windows() -> bool:
    from trilogymd.util import IS_WINDOWS
    return IS_WINDOWS


# -- trim -----------------------------------------------------------------------

def trim_fast(ffmpeg: str, info: Info, start: float | None, end: float | None, out: Path) -> Plan:
    """Stream copy: instant and lossless, but the cut snaps to the nearest keyframe."""
    check_range(info, start, end)
    args = _base(ffmpeg) + _input(info, start, end) + [
        "-map", "0:v:0?", "-map", "0:a?", "-dn", "-sn", "-c", "copy", "-avoid_negative_ts", "make_zero"]
    if out.suffix.lower() in (".mp4", ".mov", ".m4a"):
        args += ["-movflags", "+faststart"]
    args.append(str(out))
    return Plan([args], out, clip_length(info, start, end), "cut at keyframes, no re-encoding")


def trim_exact(ffmpeg: str, info: Info, start: float | None, end: float | None, out: Path) -> Plan:
    fmt = FORMAT_BY_KEY["mp4"] if info.has_video else FORMAT_BY_KEY["m4a"]
    return convert(ffmpeg, info, fmt, out, "High", None, False, start, end)


def trim_ext(info: Info, mode: str) -> str:
    """Extension of a trim result."""
    if mode == "fast":
        ext = info.path.suffix.lower()
        return ext if ext in MEDIA_EXTS and ext != ".gif" else ".mkv"
    return ".mp4" if info.has_video else ".m4a"
