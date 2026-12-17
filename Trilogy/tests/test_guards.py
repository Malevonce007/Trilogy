import faulthandler
import gc
import tempfile
import unittest
from pathlib import Path

from trilogy import log, tray
from trilogy.gcguard import MainThreadGC


class GcGuard(unittest.TestCase):
    def tearDown(self):
        gc.enable()

    def test_collects_only_from_the_scheduler(self):
        calls = []
        guard = MainThreadGC(lambda ms, fn: calls.append((ms, fn)), interval_ms=10)
        guard.start()
        self.assertFalse(gc.isenabled())
        self.assertEqual(len(calls), 1)
        calls.pop()[1]()          # what root.after would run on the UI thread
        self.assertEqual(guard.collections, 1)
        self.assertEqual(len(calls), 1)  # rescheduled


class CrashLog(unittest.TestCase):
    def test_faulthandler_writes_to_crash_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = log.enable_crash_log(Path(tmp))
            self.assertEqual(path.name, "crash.log")
            self.assertTrue(faulthandler.is_enabled())
            faulthandler.disable()
            log._crash_file.close()
            log._crash_file = None


class TrayMessages(unittest.TestCase):
    def test_icon_clicks_pass_the_admin_filter(self):
        self.assertIn(tray.WM_TRAY, tray.UIPI_ALLOWED)
        self.assertIn(tray.WM_SHOW_REQUEST, tray.UIPI_ALLOWED)
