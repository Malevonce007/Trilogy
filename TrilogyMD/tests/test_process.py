import sys
import threading
import time
import unittest

from trilogymd import process


class RunnerTest(unittest.TestCase):
    def test_lines_and_exit_code(self):
        r = process.Runner()
        seen = []
        rc, tail = r.run([sys.executable, "-c", "print('a'); print('b\\u00e9'); raise SystemExit(3)"], seen.append,
                      env={"PYTHONIOENCODING": "utf-8"})   # what jobs.py sets for yt-dlp
        self.assertEqual(rc, 3)
        self.assertEqual(seen, ["a", "bé"])
        self.assertEqual(tail, ["a", "bé"])

    def test_cancel(self):
        r = process.Runner()
        threading.Timer(0.5, r.cancel).start()
        t = time.monotonic()
        with self.assertRaises(process.Cancelled):
            r.run([sys.executable, "-c", "import time\nwhile True: print('x', flush=True); time.sleep(0.05)"])
        self.assertLess(time.monotonic() - t, 5)
        with self.assertRaises(process.Cancelled):   # stays cancelled until reset
            r.run([sys.executable, "-c", "pass"])
        r.reset()
        self.assertEqual(r.run([sys.executable, "-c", "pass"])[0], 0)
