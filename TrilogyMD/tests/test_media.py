import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from trilogymd import media
from trilogymd.media import Info

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def video(duration=60.0, height=1080, acodec="aac", vcodec="h264", fps=30.0, size=50_000_000):
    return Info(Path("in.mp4"), duration, size, height * 16 // 9, height, vcodec, acodec, fps)


class Probe(unittest.TestCase):
    def test_cover_art_is_not_video(self):
        data = {"format": {"duration": "180.5", "size": "4000000"},
                "streams": [{"codec_type": "audio", "codec_name": "mp3", "bit_rate": "192000"},
                            {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}}]}
        info = media.parse_probe(Path("a.mp3"), json.dumps(data))
        self.assertFalse(info.has_video)
        self.assertEqual((info.acodec, info.audio_kbps, info.duration, info.size), ("mp3", 192, 180.5, 4000000))

    def test_video(self):
        data = {"format": {"duration": "N/A"},
                "streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080,
                             "avg_frame_rate": "30000/1001", "duration": "12.0"}]}
        info = media.parse_probe(Path("v.mp4"), json.dumps(data))
        self.assertEqual((info.vcodec, info.height, info.duration), ("h264", 1080, 12.0))
        self.assertAlmostEqual(info.fps, 29.97, places=2)
        self.assertFalse(info.has_audio)

    def test_nothing_inside(self):
        with self.assertRaises(ValueError):
            media.parse_probe(Path("x.txt"), json.dumps({"format": {}, "streams": []}))

    def test_progress(self):
        self.assertEqual(media.progress_seconds("out_time_us=2500000"), 2.5)
        self.assertEqual(media.progress_seconds("out_time_ms=1000000"), 1.0)
        self.assertIsNone(media.progress_seconds("out_time_us=N/A"))
        self.assertIsNone(media.progress_seconds("Error opening file"))
        self.assertTrue(media.is_progress_line("progress=end"))
        self.assertFalse(media.is_progress_line("Conversion failed!"))


class Budget(unittest.TestCase):
    def test_fits_the_size(self):
        b = media.budget(16, 60, True, True, 1080)
        total_bytes = (b.video_kbps + b.audio_kbps) * 1000 * 60 / 8
        self.assertLessEqual(total_bytes, 16_000_000 * media.OVERHEAD)
        self.assertGreater(total_bytes, 16_000_000 * 0.9)

    def test_long_clips_get_smaller_pictures(self):
        self.assertIsNone(media.budget(50, 20, True, True, 1080).max_height)
        self.assertEqual(media.budget(16, 60, True, True, 1080).max_height, 720)
        self.assertEqual(media.budget(10, 120, True, True, 1080).max_height, 360)
        self.assertEqual(media.budget(10, 300, True, True, 1080).max_height, 240)
        # never "downscale" to a size bigger than the source
        self.assertIsNone(media.budget(16, 60, True, True, 480).max_height)

    def test_too_long(self):
        with self.assertRaises(media.PlanError) as cm:
            media.budget(10, 3600, True, True)
        self.assertIn("Cut it to about", str(cm.exception))

    def test_audio_only(self):
        b = media.budget(10, 600, False, True)
        self.assertEqual(b.video_kbps, 0)
        self.assertLessEqual(b.audio_kbps * 1000 * 600 / 8, 10_000_000)


class Commands(unittest.TestCase):
    def test_copy_when_possible(self):
        p = media.convert("ffmpeg", video(), media.FORMAT_BY_KEY["mkv"], Path("o.mkv"))
        self.assertIn("copy", p.passes[0])
        self.assertEqual(p.note, "copied without re-encoding")
        p = media.convert("ffmpeg", video(vcodec="vp9"), media.FORMAT_BY_KEY["mp4"], Path("o.mp4"))
        self.assertIn("libx264", p.passes[0])
        p = media.convert("ffmpeg", video(), media.FORMAT_BY_KEY["mp4"], Path("o.mp4"), max_height=720)
        a = p.passes[0]
        self.assertIn("libx264", a)
        self.assertEqual(a[a.index("-vf") + 1], "scale=-2:'min(ih,720)'")

    def test_audio_needs_audio(self):
        with self.assertRaises(media.PlanError):
            media.convert("ffmpeg", video(acodec=None), media.FORMAT_BY_KEY["mp3"], Path("o.mp3"))
        with self.assertRaises(media.PlanError):
            media.convert("ffmpeg", Info(Path("a.mp3"), 10, 1, acodec="mp3"), media.FORMAT_BY_KEY["mp4"], Path("o"))

    def test_trim_range(self):
        with self.assertRaises(media.PlanError):
            media.trim_fast("ffmpeg", video(60), 30, 10, Path("o.mp4"))
        with self.assertRaises(media.PlanError):
            media.trim_fast("ffmpeg", video(60), 70, None, Path("o.mp4"))
        p = media.trim_fast("ffmpeg", video(60), 10, 25, Path("o.mp4"))
        a = p.passes[0]
        self.assertLess(a.index("-ss"), a.index("-i"))
        self.assertEqual(p.seconds, 15)

    def test_compress_two_passes(self):
        p = media.compress("ffmpeg", video(60, fps=60), 16, Path("o.mp4"), Path("/tmp/log"))
        self.assertEqual(len(p.passes), 2)
        self.assertIn("-an", p.passes[0])
        self.assertIn("-fpsmax", p.passes[0])
        self.assertTrue(all(str(c).startswith(str(Path("/tmp/log"))) for c in p.cleanup))


@unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg and ffprobe on PATH")
class RealFFmpeg(unittest.TestCase):
    """Runs the commands for real on a generated test clip."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.src = cls.dir / "test clip.mp4"
        subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=1280x720:rate=30", "-f", "lavfi", "-i", "sine=frequency=330",
                        "-t", "20", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-g", "30",
                        "-c:a", "aac", "-b:a", "192k", "-shortest", str(cls.src)], check=True)
        cls.info = cls.probe(cls.src)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def probe(path):
        out = subprocess.run(media.probe_args(FFPROBE, path), capture_output=True, text=True, check=True).stdout
        return media.parse_probe(path, out)

    def run_plan(self, plan):
        for argv in plan.passes:
            subprocess.run(argv, check=True, capture_output=True)
        for p in plan.cleanup:
            p.unlink(missing_ok=True)
        return self.probe(plan.output)

    def test_every_format(self):
        for fmt in media.FORMATS:
            with self.subTest(fmt.key):
                out = self.dir / f"out.{fmt.ext}"
                plan = media.convert(FFMPEG, self.info, fmt, out, "Small file",
                                     480 if fmt.video else None, start=0 if fmt.key != "gif" else 2,
                                     end=None if fmt.key != "gif" else 4)
                info = self.run_plan(plan)
                self.assertEqual(info.has_video, fmt.video)
                if fmt.video and fmt.key != "gif":
                    self.assertEqual(info.height, 480)
                out.unlink()

    def test_compress_fits(self):
        out = self.dir / "small.mp4"
        info = self.run_plan(media.compress(FFMPEG, self.info, 1, out, self.dir / "pass", "veryfast"))
        self.assertLessEqual(out.stat().st_size, 1_000_000)
        self.assertTrue(info.has_audio)
        self.assertLessEqual(info.height, 480)
        self.assertFalse(list(self.dir.glob("pass*")))

    def test_trims(self):
        fast = self.run_plan(media.trim_fast(FFMPEG, self.info, 5, 12, self.dir / "fast.mp4"))
        self.assertAlmostEqual(fast.duration, 7, delta=1.2)   # keyframe every second
        exact = self.run_plan(media.trim_exact(FFMPEG, self.info, 5, 12, self.dir / "exact.mp4"))
        self.assertAlmostEqual(exact.duration, 7, delta=0.15)
