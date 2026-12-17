import unittest

from trilogy import trim


class Trim(unittest.TestCase):
    def test_drive_letter(self):
        for v in ("c", "C:", "C:\\", " c: "):
            self.assertEqual(trim.drive_letter(v), "C")
        for bad in ("", "CD", "1", "C; Remove-Item x", "C:\\Windows"):
            with self.assertRaises(ValueError):
                trim.drive_letter(bad)

    def test_command_is_retrim_only(self):
        script = trim.retrim_cmd("d")[-1]
        self.assertIn("Optimize-Volume -DriveLetter D -ReTrim", script)
        self.assertNotIn("-Defrag", script)
        self.assertNotIn("defrag", script.lower().replace("optimize-volume", ""))

    def test_parse_media(self):
        self.assertEqual(trim.parse_media("SSD\r\n"), trim.SSD)
        self.assertEqual(trim.parse_media("HDD"), trim.HDD)
        self.assertEqual(trim.parse_media("Unspecified"), trim.UNKNOWN)
        self.assertEqual(trim.parse_media(""), trim.UNKNOWN)

    def test_hdd_refused(self):
        calls = []

        def run(cmd, timeout):
            calls.append(cmd[-1])
            return 0, "HDD"

        r = trim.retrim("C", run)
        self.assertFalse(r.ok)
        self.assertEqual(len(calls), 1)

    def test_ssd(self):
        def run(cmd, timeout):
            return (0, "SSD") if "Get-PhysicalDisk" in cmd[-1] else (0, "VERBOSE: done")

        r = trim.retrim("C", run)
        self.assertTrue(r.ok)
        self.assertEqual(r.media, trim.SSD)

    def test_unknown_media_still_retrims(self):
        def run(cmd, timeout):
            return (1, "err") if "Get-PhysicalDisk" in cmd[-1] else (0, "ok")

        self.assertTrue(trim.retrim("E", run).ok)
