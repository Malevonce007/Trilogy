import os
import tempfile
import unittest
from unittest import mock

from trilogy.memory import AutoOptimizer, MemoryStatus, auto_values


class AutoValuesTest(unittest.TestCase):
    def test_typed_text_is_read(self):
        self.assertEqual(auto_values("50", " 5 "), (50, 5))
        self.assertEqual(auto_values(70, 10), (70, 10))

    def test_out_of_range_is_pulled_in(self):
        self.assertEqual(auto_values("5", "0"), (50, 1))
        self.assertEqual(auto_values("120", "999"), (98, 120))

    def test_junk_gives_none(self):
        for pct, mins in (("", "5"), ("abc", "5"), ("50", ""), ("5.5", "5")):
            self.assertIsNone(auto_values(pct, mins))


def _status(pct):
    return mock.Mock(spec=MemoryStatus, percent=pct)


class AutoOptimizerTest(unittest.TestCase):
    def test_fires_above_threshold_then_waits(self):
        a = AutoOptimizer(50, 300)
        self.assertFalse(a.should_run(_status(49), now=0))
        self.assertTrue(a.should_run(_status(69), now=0))
        a.mark_run(now=0)
        self.assertFalse(a.should_run(_status(69), now=299))
        self.assertTrue(a.should_run(_status(69), now=300))


try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    HAVE_TK = True
except Exception:  # no tkinter or no display
    HAVE_TK = False


@unittest.skipUnless(HAVE_TK, "needs tkinter and a display")
class TypedValuesTest(unittest.TestCase):
    """The bug in 1.3.0: a value typed into the box was ignored until an arrow was clicked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"TRILOGY_DEMO": "1", "LOCALAPPDATA": self.tmp.name, "HOME": self.tmp.name}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        from trilogy import app, backend, theme
        from trilogy.settings import Settings
        self.Settings = Settings
        self.root = tk.Tk()
        self.root.withdraw()
        theme.apply(self.root)
        self.app = app.App(self.root, backend.create(), Settings(auto_optimize=True, auto_threshold=98))

    def tearDown(self):
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(job)
        self.root.destroy()
        self.env.stop()
        self.tmp.cleanup()

    def type_into(self, box, text):
        box.delete(0, "end")
        for ch in text:
            box.insert("end", ch)
            self.root.update()

    def test_typed_threshold_applies(self):
        pct_box, min_box = self.app.auto_boxes
        self.type_into(pct_box, "50")
        self.assertEqual(self.app.auto.threshold, 50)
        self.assertEqual(self.app.cfg.auto_threshold, 50)
        self.type_into(min_box, "5")
        self.assertEqual(self.app.auto.cooldown_s, 300)
        self.assertEqual(self.Settings.load().auto_threshold, 50)   # saved to disk too

    def test_half_typed_value_waits(self):
        pct_box, _ = self.app.auto_boxes
        self.type_into(pct_box, "9")       # on the way to 90
        self.assertEqual(self.app.auto.threshold, 98)
        self.type_into(pct_box, "90")
        self.assertEqual(self.app.auto.threshold, 90)

    def test_out_of_range_fixed_on_enter(self):
        pct_box, _ = self.app.auto_boxes
        self.type_into(pct_box, "30")
        self.app._save_auto(tidy=True)
        self.assertEqual(self.app.auto.threshold, 50)
        self.assertEqual(self.app.auto_pct.get(), "50")
        self.type_into(pct_box, "")
        self.app._save_auto(tidy=True)
        self.assertEqual(self.app.auto_pct.get(), "50")


if __name__ == "__main__":
    unittest.main()
