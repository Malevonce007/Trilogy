# TrilogyMD

TrilogyMD is a small Windows app for everyday video and audio jobs, without typing commands:

- **Download** videos or music from YouTube and the many other sites yt-dlp supports.
- **Convert** files between MP4, MKV, WebM, MOV, GIF, MP3, M4A, Opus, OGG, FLAC and WAV, many at once.
- **Compress** a video so it fits WhatsApp (16 MB), Discord (10 MB), an email (25 MB) or any size you type.
- **Trim** a clip: fast without re-encoding, frame-exact, or exact and shrunk to fit a size.

Drag files from Explorer, or links from your browser, straight onto the window. It is a member of the
Trilogy family and uses the same dark look.

> Honest note: TrilogyMD is tested with automated tests on Windows (GitHub Actions) and by hand on Linux.
> It has not yet been used much on real Windows PCs. If something looks wrong, please open an issue.

## Install

### Easiest: download TrilogyMD.exe

1. Open the **Releases** page of this repository and download `TrilogyMD.exe` from the latest version.
2. Put it in any folder, for example `Documents\TrilogyMD`, and double-click it. Nothing to install.
3. On first start TrilogyMD offers to download the free tools it works with (see below). Say yes.

The app has no digital signature yet, so Windows may show "Windows protected your PC". Click
**More info**, then **Run anyway**. If you'd rather not trust a downloaded .exe, build it yourself (next section).

### Build it yourself

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/) and tick **Add python.exe to PATH**.
2. Download this repository (**Code → Download ZIP**) and unzip it.
3. Double-click `build.bat` and wait for `Built dist\TrilogyMD.exe`.
4. The app is in the `dist` folder.

## The tools it uses

TrilogyMD is the window; the work is done by three free programs. It keeps its own copies in
`%LOCALAPPDATA%\TrilogyMD\bin` and checks every download against the SHA-256 checksum its makers publish.

| Tool | What for | Needed for |
| --- | --- | --- |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | reads video sites and downloads | Download |
| [FFmpeg](https://ffmpeg.org) (build by [yt-dlp/FFmpeg-Builds](https://github.com/yt-dlp/FFmpeg-Builds)) | converting, cutting, compressing, joining video and audio | everything |
| [Deno](https://deno.com) | lets yt-dlp read YouTube's pages | YouTube only |

Get or update them on the **Settings** tab. If you already have them on your PATH, TrilogyMD uses those
until you press **Update**, which puts its own copy in its folder. Sites change often; when downloads from a
site start failing, update yt-dlp first.

## How to use it

### Download

1. Paste one or more links (one per line), press **Paste**, or drag a link from your browser.
2. Pick **Video** with a quality, or **Audio only** with a format.
3. Press **Download**. Files go to your Downloads folder unless you change **Save to**.

- **MP4 that plays everywhere** picks H.264 video and AAC sound in an MP4, which phones, WhatsApp and TVs
  play. Untick it to get the very best quality, which may be VP9 or AV1 in WebM/MKV.
- **Whole playlist** downloads every video when the link is a playlist; otherwise only the one video.
- **Subtitles** embeds English and Indonesian subtitles when the video has them.
- Videos are named `Title [1080p].mp4`, audio `Title.mp3`. Double-click a finished row to show the file.

### Convert

Drop files (or a folder) on the list, pick a format and press **Convert**.

- **Quality**: High, Balanced or Small file.
- **Picture size**: shrink to 1080p, 720p and so on. It never makes a video bigger than it is.
- **Skip re-encoding when the format allows it**: if the video and sound inside already fit the new
  format, they are copied as they are. That takes seconds and loses nothing.

### Compress

Drop files, pick **WhatsApp**, **Discord**, **Email** or **Custom size**, and press **Compress**.
TrilogyMD works out the bit rate so the file lands just under the limit, using two passes for the best
picture at that size. Long videos get a smaller picture so they stay sharp instead of blocky. If a result
still comes out too big, it tries once more a little smaller. Audio files become MP3.

Files already under the size are left alone. If a clip is too long to be watchable at that size, the app
says how long it can be.

### Trim

Choose or drop one file, type **From** and **To** (like `1:30` or `0:01:30.5`), and pick how to cut:

- **Fast**: no re-encoding, same quality, done in seconds. The cut lands on the nearest keyframe, so it
  can be a second or two off.
- **Exact**: cuts on the frame you typed and saves a high-quality MP4.
- **Exact, and shrink it to fit**: the same, then compressed for WhatsApp, Discord or email. Handy for
  gameplay clips.

Results are saved as new files named like `Video (clip).mp4`. The original is never changed.

### Where results go

Converted, compressed and cut files are saved next to the original by default. On the **Settings** tab
you can choose one folder for everything instead. A file never overwrites another; a number is added.

## Good to know

- Only download what you have the right to keep, and respect each site's terms.
- Settings live in `%LOCALAPPDATA%\TrilogyMD\settings.json`, logs in `%LOCALAPPDATA%\TrilogyMD\logs`.
- To remove TrilogyMD, delete the .exe and the `%LOCALAPPDATA%\TrilogyMD` folder.

## For developers

See [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md). Run the tests with `python -m pytest`; the tests that run
FFmpeg for real are skipped when `ffmpeg` and `ffprobe` aren't on PATH.

## License

MIT, see [LICENSE](LICENSE). yt-dlp, FFmpeg and Deno are separate programs with their own licenses;
TrilogyMD downloads them from their official releases and does not ship them inside the .exe.
