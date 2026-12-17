import gc
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from trilogych import drives, health, lifespan, ram, report, samples, temps, util
from trilogych.gcguard import MainThreadGC
from trilogych.settings import Settings


class SettingsTest(unittest.TestCase):
    def test_roundtrip_and_bad_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "s.json"
            s = Settings(show_background=False, last_drive="X", tbw={"X": 300.0})
            s.save(p)
            self.assertEqual(Settings.load(p), s)
            p.write_text(json.dumps({"show_background": "no", "tbw": {"A": -1, "B": True, "C": 600}}))
            s = Settings.load(p)
            self.assertTrue(s.show_background)
            self.assertEqual(s.tbw, {"C": 600.0})
            p.write_text("[]")
            self.assertEqual(Settings.load(p), Settings())


class UtilTest(unittest.TestCase):
    def test_format(self):
        self.assertEqual(util.format_bytes(1536), "1.5 KB")
        self.assertEqual(util.format_bytes(21_400 * 10**9, si=True), "21.4 TB")
        self.assertEqual(util.format_hours(6200), "6,200 h (258 days)")
        self.assertEqual(util.format_hours(20000), "20,000 h (2.3 years)")

    def test_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
            self.assertEqual(util.data_dir(), Path(tmp) / "TrilogyCH")


class ReportTest(unittest.TestCase):
    def test_report(self):
        ds = drives.collect(samples.demo_reader(), True)
        a = {d.number: health.assess(d) for d in ds}
        e = {}
        for d in ds:
            u, w, h = d.percentage_used(), d.bytes_written(), d.power_on_hours()
            e[d.number] = lifespan.estimate(is_ssd=d.is_ssd, used=u and u[0], written=w and w[0],
                                            hours=h and h[0])
        text = report.build(ds, a, e, ram.from_json(samples.demo_ram_json()), temps.parse_lhm(None))
        self.assertIn("Samsung SSD 980", text)
        self.assertIn("Reallocated sectors", text)
        self.assertIn("Memory (RAM)", text)
        self.assertIn("no lifespan in years", text)
        self.assertIn("Temperatures", text)
        self.assertIn("41 °C (NVMe health log)", text)
        self.assertIn("RAM: not readable", text)


class GcGuardTest(unittest.TestCase):
    def tearDown(self):
        gc.enable()

    def test_collects_only_from_the_scheduler(self):
        calls = []
        guard = MainThreadGC(lambda ms, fn: calls.append((ms, fn)), interval_ms=10)
        guard.start()
        self.assertFalse(gc.isenabled())
        calls.pop()[1]()
        self.assertEqual(guard.collections, 1)


if __name__ == "__main__":
    unittest.main()
