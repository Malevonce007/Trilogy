import tempfile
import unittest
from pathlib import Path

from trilogych.history import DAY, History, Snapshot


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "history.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_gap_and_save(self):
        h = History(self.path)
        t = 1_000_000_000.0
        self.assertTrue(h.record("A", Snapshot(t, 10, 1000, 1)))
        self.assertFalse(h.record("A", Snapshot(t + 3600, 11, 1100, 1)))
        self.assertTrue(h.record("A", Snapshot(t + DAY, 20, 2000, 1)))
        h.save()
        again = History(self.path)
        self.assertEqual(len(again.get("A")), 2)

    def test_counter_going_back_starts_over(self):
        h = History(self.path)
        h.record("A", Snapshot(0, 10, 5000))
        h.record("A", Snapshot(DAY, 10, 100))
        self.assertEqual([s.written for s in h.get("A")], [100])

    def test_pace(self):
        h = History(self.path)
        h.record("A", Snapshot(0, 100, 0))
        h.record("A", Snapshot(5 * DAY, 130, 50))
        p = h.pace("A", Snapshot(10 * DAY, 160, 100 * 10**9))
        self.assertAlmostEqual(p.days, 10)
        self.assertAlmostEqual(p.bytes_per_day, 10 * 10**9)
        self.assertAlmostEqual(p.hours_per_day, 6)
        self.assertIsNone(h.pace("A", Snapshot(2 * DAY, 1, 1)))   # nothing old enough

    def test_bad_file(self):
        self.path.write_text("{not json")
        self.assertEqual(History(self.path).get("A"), [])
        self.path.write_text('{"A": [{"t": "x"}, {"t": 5, "written": 7}]}')
        self.assertEqual([s.written for s in History(self.path).get("A")], [7])


if __name__ == "__main__":
    unittest.main()
