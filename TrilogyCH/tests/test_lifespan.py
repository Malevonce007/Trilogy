import math
import unittest

from trilogych import lifespan
from trilogych.history import Pace

TB = 10**12


class Math(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(lifespan.usage_bounds(0), (0.0, 1.0))
        self.assertEqual(lifespan.usage_bounds(6), (5.5, 7.0))

    def test_remaining(self):
        self.assertAlmostEqual(lifespan.remaining_bytes(10 * TB, 10), 90 * TB)
        self.assertTrue(math.isinf(lifespan.remaining_bytes(1, 0)))

    def test_format(self):
        self.assertEqual(lifespan.fmt_range(4.2, 6.4), "4 to 6 years")
        self.assertEqual(lifespan.fmt_range(5.1, 5.3), "about 5 years")
        self.assertEqual(lifespan.fmt_range(0.5, 0.75), "6 to 9 months")
        self.assertEqual(lifespan.fmt_range(1.5, 2.4), "1.5 to 2.4 years")
        self.assertEqual(lifespan.fmt_range(12, None), "at least 12 years")
        self.assertEqual(lifespan.fmt_range(30, 80), "30 to 50+ years")
        self.assertEqual(lifespan.fmt_range(60, 90), "more than 50 years")
        self.assertEqual(lifespan.fmt_years(0.01), "less than a month")


class Estimates(unittest.TestCase):
    def test_measured_pace(self):
        # 10% used after 30 TB: 270 TB left at 7.0%..9.5% bounds -> range around 270 TB
        e = lifespan.estimate(is_ssd=True, used=10, written=30 * TB, hours=5000,
                              pace=Pace(days=60, bytes_per_day=50e9, hours_per_day=6))
        self.assertTrue(e.ok)
        lo_rem = 30 * TB * (100 - 11) / 11
        hi_rem = 30 * TB * (100 - 9.5) / 9.5
        self.assertAlmostEqual(e.remaining_low, lo_rem)
        self.assertAlmostEqual(e.remaining_high, hi_rem)
        self.assertAlmostEqual(e.years_low, lo_rem / 50e9 / 365.25)
        self.assertAlmostEqual(e.years_high, hi_rem / 50e9 / 365.25)
        self.assertEqual(e.confidence, "Measured pace")
        self.assertIn("at your current pace", e.headline)
        self.assertEqual(len(e.scenarios), 3)

    def test_assumed_hours(self):
        e = lifespan.estimate(is_ssd=True, used=5, written=10 * TB, hours=2000)
        per_day = 10 * TB / 2000 * 8
        self.assertAlmostEqual(e.years_low, 10 * TB * 94 / 6 / per_day / 365.25)
        self.assertIn("assumed", e.confidence)

    def test_new_drive_has_open_range(self):
        e = lifespan.estimate(is_ssd=True, used=0, written=TB, hours=100)
        self.assertIsNone(e.years_high)
        self.assertTrue(e.headline.startswith("at least") or e.headline.startswith("more than"))

    def test_worn_out(self):
        e = lifespan.estimate(is_ssd=True, used=100, written=600 * TB, hours=30000)
        self.assertEqual(e.headline, "Rated life used up")
        self.assertEqual(e.years_low, 0)

    def test_tbw_when_no_counter(self):
        e = lifespan.estimate(is_ssd=True, used=None, written=60 * TB, hours=10000, tbw=600)
        self.assertTrue(e.ok)
        self.assertAlmostEqual(e.remaining_low, 540 * TB)
        self.assertAlmostEqual(e.remaining_high, 540 * TB)

    def test_no_counter_no_tbw(self):
        e = lifespan.estimate(is_ssd=True, used=None, written=60 * TB, hours=10000)
        self.assertFalse(e.ok)
        self.assertIn("TBW", e.headline)

    def test_hdd(self):
        self.assertFalse(lifespan.estimate(is_ssd=False, used=None, written=None, hours=100).ok)

    def test_hours_only(self):
        e = lifespan.estimate(is_ssd=True, used=20, written=None, hours=8766)
        self.assertTrue(e.ok)
        self.assertEqual(e.scenarios, [])
        # 8766 h for ~20%: about 4x that left, at 8 h a day
        self.assertAlmostEqual(e.years_low, 8766 * 79 / 21 / 8 / 365.25)

    def test_no_writes_measured(self):
        e = lifespan.estimate(is_ssd=True, used=4, written=5 * TB, hours=900,
                              pace=Pace(days=20, bytes_per_day=0.0, hours_per_day=0.0))
        self.assertIn("wear won't", e.headline)


if __name__ == "__main__":
    unittest.main()
