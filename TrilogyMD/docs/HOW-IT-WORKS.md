# How TrilogyMD works

Python 3.10+ with tkinter, in the same style as Trilogy and TrilogyCH. The only Python package it needs at
run time is `tkinterdnd2` for drag and drop, and the app still runs without it.

## Layout

| Module | Job |
| --- | --- |
| `app.py` | the window: five tabs, a queue that worker threads post to, nothing slow on the UI thread |
| `jobs.py` | the work without any window: downloads, FFmpeg runs, compress-and-check, tool installs |
| `media.py` | ffprobe parsing and every FFmpeg command line (convert, compress, trim) |
| `ytdlp.py` | the yt-dlp command line and parsing of what it prints |
| `tools.py` | finding, versioning and downloading yt-dlp, FFmpeg and Deno, with SHA-256 checks |
| `process.py` | runs a tool with no console window, streams its output, kills the whole process tree on Stop |
| `dnd.py` | optional drag and drop through tkdnd |
| `settings.py`, `log.py`, `theme.py`, `winicon.py`, `gcguard.py`, `util.py` | as in Trilogy |

## Downloads

yt-dlp runs with `--ignore-config`, a machine-readable `--progress-template` (lines starting `TMD|P|`) and
`--print` hooks for the title before each item (`TMD|T|`) and the final path after it is moved into place
(`TMD|F|`). `--ffmpeg-location` points at our FFmpeg and `--js-runtimes deno:<path>` at our Deno.

- Compatible MP4: `-f "bv*+ba/b" -S "res:<h>,vcodec:h264,acodec:aac" --merge-output-format mp4 --remux-video mp4`.
- Audio: `-f ba/b -x --audio-format <fmt> --audio-quality 0`.
- Names: video `Title [1080p].ext` (or `[video]` when the site gives no height), audio `Title.ext`.
  They must differ: with `-x`, yt-dlp deletes the downloaded source after extracting, and if a video of
  the same name were already there it would take that file for the source.
- `--no-mtime` so new files sort as new in Explorer.

## FFmpeg

Every run uses `-progress pipe:1 -nostats -loglevel error`; `out_time_us` divided by the clip length gives
the progress bar. On failure the partial output is deleted and the last non-progress line is shown.

**Convert** maps the first video and first audio stream. With "skip re-encoding", streams that the target
container can hold are copied (`_COPY_OK` in `media.py`); otherwise H.264 CRF 18/23/28 (`-preset medium`,
`yuv420p`), VP9 CRF 28/33/38 for WebM, AAC/LAME VBR/Opus/Vorbis for audio. Scaling is
`scale=-2:'min(ih,H)'`, so it never upscales. GIF uses a palettegen/paletteuse graph.

**Compress** is two-pass x264. Budget:

```
total kbps = MB × 1,000,000 × 8 × 0.96 / seconds / 1000
audio = 128 / 96 / 64 / 48 / 32 kbps depending on the total
video = total − audio  (refused below 80 kbps, with the longest length that would fit)
height cap: ≥6000 none, ≥2500 1080p, ≥1200 720p, ≥600 480p, ≥300 360p, else 240p
frame rate capped at 30 below 2500 kbps (-fpsmax)
```

MB is read as 1,000,000 bytes, the smaller reading, so a "10 MB" limit counted in MiB is met too. After
encoding the size is checked; if it's over, the bit rate is scaled down by `0.97 × limit / size` and it runs
again, at most three times. Pass logs go to the temp folder and are removed.

**Trim**: input seeking with `-ss` and `-to` before `-i`. Fast mode stream-copies with
`-avoid_negative_ts make_zero` (starts at the keyframe before the cut). Exact mode re-encodes at CRF 18;
"fit" mode runs the compress budget on the clip length.

## Tools

| Tool | Download | Checksum file |
| --- | --- | --- |
| yt-dlp | `yt-dlp/yt-dlp` latest `yt-dlp.exe` | `SHA2-256SUMS` |
| FFmpeg | `yt-dlp/FFmpeg-Builds` latest `ffmpeg-master-latest-win64-gpl.zip` (`ffmpeg.exe`, `ffprobe.exe` taken out) | `checksums.sha256` |
| Deno | `denoland/deno` latest `deno-x86_64-pc-windows-msvc.zip` | `….zip.sha256sum` (PowerShell `Get-FileHash` listing) |

The file is downloaded to a temp folder inside `bin`, hashed while it downloads, compared, and only then
moved into place. Our own copy in `%LOCALAPPDATA%\TrilogyMD\bin` wins over one on PATH.

## Tests

`python -m pytest`. `tests/test_media.py` and `tests/test_jobs.py` generate test clips and run FFmpeg for
real when it's on PATH. The GitHub workflow first downloads yt-dlp and FFmpeg with `tools.install` (which
tests the download and checksum code on Windows), puts them on PATH, runs all tests, then builds the .exe.

The window was checked by hand under Xvfb on Linux: convert, compress, trim and a download from a local
web server, end to end.
