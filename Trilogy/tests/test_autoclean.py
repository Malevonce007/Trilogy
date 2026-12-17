import os
import tempfile
import time
import unittest
from pathlib import Path

from trilogy import cleanup
from trilogy.cleanup import Target

DAY = 86400


def put(path: Path, age_s: float, size=100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


class AutoTargetsTest(unittest.TestCase):
    def test_only_targets_with_an_auto_age(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "temp").mkdir()
            targets = cleanup.build_targets({"TEMP": str(Path(d) / "temp"), "LOCALAPPDATA": str(Path(d) / "la")})
            keys = {t.key for t in cleanup.auto_targets(targets, admin=True)}
        self.assertEqual(keys, {"temp"})
        self.assertIn("recycle_bin", {t.key for t in targets})  # present, but never automatic

    def test_admin_targets_need_admin(self):
        t = Target("win_temp", "Windows temp", "System", roots=[], admin=True, auto_age_hours=24)
        self.assertEqual(cleanup.auto_targets([t], admin=False), [])
        self.assertEqual(len(cleanup.auto_targets([t], admin=True)), 1)

    def test_auto_age_wins_when_longer(self):
        t = Target("x", "X", "G", roots=[], min_age_hours=1, auto_age_hours=72)
        self.assertEqual(cleanup.auto_targets([t], admin=True)[0].min_age_hours, 72)
        t = Target("x", "X", "G", roots=[], min_age_hours=96, auto_age_hours=72)
        self.assertEqual(cleanup.auto_targets([t], admin=True)[0].min_age_hours, 96)

    def test_no_auto_age_means_never(self):
        t = Target("x", "X", "G", roots=[])
        self.assertEqual(cleanup.auto_targets([t], admin=True), [])


class AutoCleanTest(unittest.TestCase):
    def test_deletes_only_old_files_in_auto_targets(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            temp, keep = root / "temp", root / "keep"
            old = put(temp / "old.tmp", 2 * DAY)
            new = put(temp / "new.tmp", 3600)
            other = put(keep / "old.bin", 30 * DAY)
            targets = [
                Target("temp", "Temp", "System", roots=[temp], auto_age_hours=24),
                Target("keep", "Keep", "System", roots=[keep]),
            ]
            rep = cleanup.auto_clean(targets, admin=False)
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
            self.assertTrue(other.exists())
            self.assertEqual(rep.deleted, 1)
            self.assertEqual(rep.freed, 100)

    def test_nothing_to_do(self):
        rep = cleanup.auto_clean([], admin=True)
        self.assertEqual(rep.deleted, 0)


if __name__ == "__main__":
    unittest.main()
