import tempfile
import unittest
from pathlib import Path

from trilogymd.util import find_urls, format_bytes, format_duration, output_path, parse_time, unique_path


class Times(unittest.TestCase):
    def test_parse(self):
        self.assertIsNone(parse_time(""))
        self.assertIsNone(parse_time("  "))
        self.assertEqual(parse_time("90"), 90)
        self.assertEqual(parse_time("1:30"), 90)
        self.assertEqual(parse_time("0:01:30.5"), 90.5)
        self.assertEqual(parse_time("1:02:03"), 3723)
        self.assertEqual(parse_time("12,5"), 12.5)

    def test_bad(self):
        for bad in ("abc", "1:75", "1:61:00", "-5", "1::2"):
            with self.assertRaises(ValueError, msg=bad):
                parse_time(bad)

    def test_format(self):
        self.assertEqual(format_duration(83.4), "1:23")
        self.assertEqual(format_duration(3725), "1:02:05")
        self.assertEqual(format_duration(None), "")
        self.assertEqual(format_bytes(1536), "1.5 KB")
        self.assertEqual(format_bytes(None), "")


class Paths(unittest.TestCase):
    def test_unique_and_output(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "clip.mp4"
            src.write_bytes(b"x")
            self.assertEqual(output_path(src, "mp3", None).name, "clip.mp3")
            # never the source itself
            self.assertEqual(output_path(src, ".mp4", None).name, "clip (converted).mp4")
            self.assertEqual(output_path(src, ".mp4", "whatsapp").name, "clip (whatsapp).mp4")
            (Path(d) / "clip (whatsapp).mp4").write_bytes(b"x")
            self.assertEqual(output_path(src, ".mp4", "whatsapp").name, "clip (whatsapp) (2).mp4")
            other = Path(d) / "out"
            other.mkdir()
            self.assertEqual(output_path(src, ".mp4", None, other), other / "clip.mp4")
            self.assertEqual(unique_path(src).name, "clip (2).mp4")


class Links(unittest.TestCase):
    def test_find_urls(self):
        text = "watch https://youtu.be/abc, and (https://example.com/v?id=1) https://youtu.be/abc\nnope"
        self.assertEqual(find_urls(text), ["https://youtu.be/abc", "https://example.com/v?id=1"])
        self.assertEqual(find_urls("C:/Videos/a.mp4"), [])
