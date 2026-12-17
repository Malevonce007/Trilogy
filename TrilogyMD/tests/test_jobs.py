import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from trilogymd import jobs, media, process

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


class LastError(unittest.TestCase):
    def test_skips_progress(self):
        lines = ["Something broke", "progress=end", "out_time_us=5"]
        self.assertEqual(jobs._last_error(lines), "Something broke")
        self.assertEqual(jobs._last_error(["ERROR: [x] id1: Private video"]), "This video is private.")

    def test_missing_tools(self):
        with self.assertRaises(jobs.MissingTool):
            jobs.Toolbox().need_ffmpeg()
        with self.assertRaises(jobs.MissingTool):
            jobs.download(process.Runner(), jobs.Toolbox(), "https://x", Path("."), None, lambda *a: None)


@unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg and ffprobe on PATH")
class Real(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.box = jobs.Toolbox(None, Path(FFMPEG), Path(FFPROBE))
        self.src = self.dir / "clip.mkv"
        subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60",
                        "-f", "lavfi", "-i", "sine", "-t", "12", "-c:v", "libx264", "-preset", "ultrafast",
                        "-crf", "10", "-c:a", "aac", "-shortest", str(self.src)], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_compress_with_progress(self):
        info = jobs.probe(self.box, self.src)
        seen = []
        out = jobs.compress(process.Runner(), self.box, info, 0.8, self.dir / "out.mp4", "veryfast",
                            lambda t, f: seen.append(f), start=2, end=10)
        self.assertLessEqual(out.stat().st_size, 800_000)
        fractions = [f for f in seen if f is not None]
        self.assertTrue(fractions and max(fractions) > 0.9)
        self.assertEqual(fractions, sorted(fractions))

    def test_failure_removes_output(self):
        info = jobs.probe(self.box, self.src)
        out = self.dir / "bad.mp4"
        plan = media.convert(str(FFMPEG), info, media.FORMAT_BY_KEY["mp4"], out, copy_when_possible=False)
        plan.passes[0][plan.passes[0].index("libx264")] = "no-such-encoder"
        with self.assertRaises(jobs.JobError) as cm:
            jobs.run_plan(process.Runner(), plan, lambda *a: None)
        self.assertIn("encoder", str(cm.exception).lower())
        self.assertFalse(out.exists())

    def test_probe_rejects_non_media(self):
        txt = self.dir / "notes.txt"
        txt.write_text("hello")
        with self.assertRaises(jobs.JobError):
            jobs.probe(self.box, txt)
