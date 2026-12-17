import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from trilogy import util
from trilogy.util import format_bytes


class FormatBytes(unittest.TestCase):
    def test_units(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1023), "1023 B")
        self.assertEqual(format_bytes(1536), "1.5 KB")
        self.assertEqual(format_bytes(5 * 1024**3), "5.0 GB")
        self.assertEqual(format_bytes(-2048), "-2.0 KB")


class Paths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base / "local")})
        self.env.start()
        self.app = self.base / "app"
        (self.app / "assets").mkdir(parents=True)
        self.appdir = mock.patch.object(util, "app_dir", return_value=self.app)
        self.appdir.start()

    def tearDown(self):
        self.appdir.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_data_dir_is_created(self):
        d = util.data_dir()
        self.assertEqual(d, self.base / "local" / "Trilogy")
        self.assertTrue(d.is_dir())

    def test_old_settings_are_copied_once(self):
        old = self.base / "local" / "RamSweep"
        old.mkdir(parents=True)
        (old / "settings.json").write_text('{"auto_threshold": 90}')
        d = util.data_dir()
        self.assertEqual((d / "settings.json").read_text(), '{"auto_threshold": 90}')

    def test_find_asset_prefers_user_copy(self):
        self.assertIsNone(util.find_asset("background.png"))
        shipped = self.app / "assets" / "background.png"
        shipped.write_bytes(b"x")
        self.assertEqual(util.find_asset("background.png"), shipped)
        mine = util.data_dir() / "background.png"
        mine.write_bytes(b"y")
        self.assertEqual(util.find_asset("background.png"), mine)

    def test_find_asset_bundled(self):
        bundle = self.base / "meipass"
        (bundle / "assets").mkdir(parents=True)
        (bundle / "assets" / "trilogy.ico").write_bytes(b"i")
        with mock.patch.object(util.sys, "_MEIPASS", str(bundle), create=True):
            self.assertEqual(util.find_asset("trilogy.ico"), bundle / "assets" / "trilogy.ico")
