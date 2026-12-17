import json
import tempfile
import unittest
from pathlib import Path

from trilogy.settings import Settings


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "settings.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip(self):
        s = Settings(auto_optimize=True, auto_threshold=90, cleanup_selected=["temp"])
        s.save(self.path)
        self.assertEqual(Settings.load(self.path), s)

    def test_missing_or_broken_file_gives_defaults(self):
        self.assertEqual(Settings.load(self.path), Settings())
        self.path.write_text("{not json")
        self.assertEqual(Settings.load(self.path), Settings())
        self.path.write_text("[1, 2]")
        self.assertEqual(Settings.load(self.path), Settings())

    def test_bad_values_are_fixed(self):
        self.path.write_text(json.dumps({"auto_threshold": 5, "auto_cooldown_min": "x",
                                         "standby_list": "yes", "cleanup_selected": [1],
                                         "unknown": 1}))
        s = Settings.load(self.path)
        self.assertEqual(s.auto_threshold, 50)
        self.assertEqual(s.auto_cooldown_min, 5)
        self.assertTrue(s.standby_list)
        self.assertIsNone(s.cleanup_selected)

    def test_window_options(self):
        s = Settings()
        self.assertTrue(s.close_to_tray)
        self.assertFalse(s.tray_hint_shown)
        self.assertTrue(s.show_background)
        self.path.write_text(json.dumps({"close_to_tray": "no", "show_background": False}))
        s = Settings.load(self.path)
        self.assertTrue(s.close_to_tray)
        self.assertFalse(s.show_background)

    def test_auto_clean_options(self):
        s = Settings()
        self.assertTrue(s.auto_clean)          # on without the user ticking anything
        self.assertEqual(s.last_auto_clean, 0.0)
        for bad in ("x", True, -5):
            self.path.write_text(json.dumps({"auto_clean": "no", "last_auto_clean": bad}))
            s = Settings.load(self.path)
            self.assertTrue(s.auto_clean)
            self.assertEqual(s.last_auto_clean, 0.0)
        Settings(auto_clean=False, last_auto_clean=123.5).save(self.path)
        s = Settings.load(self.path)
        self.assertFalse(s.auto_clean)
        self.assertEqual(s.last_auto_clean, 123.5)

    def test_boost_selected(self):
        self.assertIsNone(Settings().boost_selected)
        self.path.write_text(json.dumps({"boost_selected": [1, 2]}))
        self.assertIsNone(Settings.load(self.path).boost_selected)
        Settings(boost_selected=["suggestions"]).save(self.path)
        self.assertEqual(Settings.load(self.path).boost_selected, ["suggestions"])
