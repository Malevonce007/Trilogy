import json
import tempfile
import unittest
from pathlib import Path

from trilogymd.settings import Settings


class SettingsFile(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            s = Settings(audio_only=True, compress_custom_mb=12.5, convert_format="mp3")
            s.save(p)
            self.assertEqual(Settings.load(p), s)

    def test_bad_values_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"audio_only": "yes", "compress_custom_mb": -3, "playlist": True,
                                     "video_quality": 720, "unknown": 1}))
            s = Settings.load(p)
            self.assertFalse(s.audio_only)
            self.assertEqual(s.compress_custom_mb, 8.0)
            self.assertTrue(s.playlist)
            self.assertEqual(s.video_quality, "1080p")

    def test_missing_or_broken(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            self.assertEqual(Settings.load(p), Settings())
            p.write_text("[1, 2")
            self.assertEqual(Settings.load(p), Settings())
