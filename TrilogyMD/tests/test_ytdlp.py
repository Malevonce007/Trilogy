import unittest
from pathlib import Path

from trilogymd import ytdlp


class Command(unittest.TestCase):
    def test_video_compatible(self):
        a = ytdlp.command("yt-dlp", "https://x/v", Path("out"), ytdlp.Options(height=720),
                          Path("bin"), Path("bin/deno.exe"))
        self.assertEqual(a[-2:], ["--", "https://x/v"])
        self.assertIn("res:720,vcodec:h264,acodec:aac", a)
        self.assertEqual(a[a.index("--merge-output-format") + 1], "mp4")
        self.assertEqual(a[a.index("--ffmpeg-location") + 1], "bin")
        self.assertEqual(a[a.index("--js-runtimes") + 1], "deno:" + str(Path("bin/deno.exe")))
        self.assertIn("--no-playlist", a)
        self.assertEqual(a[a.index("-o") + 1], ytdlp.VIDEO_NAME)

    def test_best_quality(self):
        a = ytdlp.command("yt-dlp", "u", Path("o"), ytdlp.Options(height=None, compatible=False, playlist=True))
        self.assertNotIn("-S", a)
        self.assertNotIn("--merge-output-format", a)
        self.assertIn("--yes-playlist", a)

    def test_audio(self):
        a = ytdlp.command("yt-dlp", "u", Path("o"), ytdlp.Options(audio_only=True, audio_format="opus"))
        self.assertIn("-x", a)
        self.assertEqual(a[a.index("--audio-format") + 1], "opus")
        self.assertNotIn("--embed-thumbnail", a)
        self.assertEqual(a[a.index("-o") + 1], ytdlp.AUDIO_NAME)
        self.assertNotEqual(ytdlp.AUDIO_NAME, ytdlp.VIDEO_NAME)


class Output(unittest.TestCase):
    def test_progress(self):
        ev = ytdlp.parse_line("TMD|P|2|5|1000|4000|NA|250000.5|12")
        self.assertEqual((ev.kind, ev.index, ev.count, ev.done, ev.total, ev.eta), ("progress", 2, 5, 1000, 4000, 12))
        self.assertAlmostEqual(ev.fraction, 0.25)
        est = ytdlp.parse_line("TMD|P|NA|NA|500|NA|1000.0|NA|NA")
        self.assertEqual(est.total, 1000)
        self.assertIsNone(ytdlp.parse_line("TMD|P|NA|NA|NA|NA|NA|NA|NA").fraction)

    def test_title_and_file(self):
        t = ytdlp.parse_line("TMD|T|NA|NA|A | B title")
        self.assertEqual((t.kind, t.index, t.text), ("title", None, "A | B title"))
        f = ytdlp.parse_line("TMD|F|C:\\Users\\me\\Downloads\\a [1080p].mp4")
        self.assertEqual(f.text, "C:\\Users\\me\\Downloads\\a [1080p].mp4")

    def test_errors(self):
        self.assertEqual(ytdlp.parse_line("ERROR: [youtube] abc123: Video unavailable").text, "Video unavailable")
        self.assertIn("isn't supported", ytdlp.parse_line("ERROR: Unsupported URL: https://x").text)
        self.assertIn("bot", ytdlp.parse_line(
            "ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies").text)
        self.assertEqual(ytdlp.parse_line("[download] 5%").kind, "line")
