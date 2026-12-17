# Changelog

## 1.0.0
- First version
- Download: videos or audio from yt-dlp's sites, several links at once, quality choice, MP4 that plays
  everywhere, whole playlists, embedded subtitles, progress and speed per link
- Convert: MP4, MKV, WebM, MOV, GIF, MP3, M4A, Opus, OGG, FLAC, WAV in batch; copies streams instead of
  re-encoding when the target format allows it
- Compress: fit WhatsApp (16 MB), Discord (10 MB / 50 MB), email (25 MB) or a custom size with two-pass
  encoding; smaller picture for long clips; checks the result and retries if it's over
- Trim: fast (no re-encoding), exact, or exact and shrunk to fit a size
- Drag and drop of files and links
- Settings tab downloads yt-dlp, FFmpeg and Deno from their official releases and checks their SHA-256
