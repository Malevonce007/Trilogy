import struct
import tempfile
import unittest
from pathlib import Path

from trilogy import boost
from trilogy.boost import HKCU, HKLM, Backup, FakeSystem


def tweak(key):
    return next(t for t in boost.TWEAKS if t.key == key)


class BoostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "boost-backup.json"
        self.sys = FakeSystem()

    def tearDown(self):
        self.tmp.cleanup()

    def backup(self):
        return Backup(self.path)

    def test_apply_then_undo_puts_everything_back(self):
        cdm = boost.CDM
        self.sys.reg_set(HKCU, cdm, "SilentInstalledAppsEnabled", 1, boost.DWORD)   # existed before
        before = (dict(self.sys.reg), self.sys.scheme)

        rep = boost.apply(self.sys, self.backup(), {t.key for t in boost.TWEAKS})
        self.assertEqual(sorted(rep.applied), sorted(t.key for t in boost.TWEAKS))
        for t in boost.TWEAKS:
            self.assertTrue(boost.tweak_state(self.sys, t), t.key)
        self.assertEqual(self.sys.scheme, boost.HIGH_PERFORMANCE)
        self.assertTrue(self.path.exists())

        n = boost.undo(self.sys, self.backup())
        self.assertGreater(n, 10)
        self.assertEqual((self.sys.reg, self.sys.scheme), before)
        self.assertTrue(all(v == 1 for v in self.sys.spi.values()))   # animations back on
        self.assertFalse(self.path.exists())          # nothing left to undo

    def test_second_boost_keeps_the_real_original(self):
        boost.apply(self.sys, self.backup(), {"suggestions"})
        boost.apply(self.sys, self.backup(), {"suggestions"})     # already on: no new backup
        boost.undo(self.sys, self.backup())
        self.assertIsNone(self.sys.reg_get(HKCU, boost.CDM, "SilentInstalledAppsEnabled"))

    def test_only_ticked_tweaks_change(self):
        rep = boost.apply(self.sys, self.backup(), {"suggestions"})
        self.assertEqual(rep.applied, ["suggestions"])
        self.assertFalse(boost.tweak_state(self.sys, tweak("visual_effects")))
        self.assertNotEqual(self.sys.scheme, boost.HIGH_PERFORMANCE)

    def test_missing_power_plan_is_reported_and_not_backed_up(self):
        self.sys.schemes.discard(boost.HIGH_PERFORMANCE)
        rep = boost.apply(self.sys, self.backup(), {"power_plan"})
        self.assertEqual(rep.failed[0][0], "power_plan")
        self.assertNotIn("power", self.backup())

    def test_already_on_is_left_alone(self):
        boost.apply(self.sys, self.backup(), {"visual_effects"})
        rep = boost.apply(self.sys, self.backup(), {"visual_effects"})
        self.assertEqual(rep.already, ["visual_effects"])

    def test_broken_backup_file_is_ignored(self):
        self.path.write_text("{oops")
        self.assertEqual(self.backup().data, {})


class StartupTest(unittest.TestCase):
    def test_approved_data(self):
        self.assertTrue(boost.approved_enabled(None))
        self.assertTrue(boost.approved_enabled(boost.approved_data(True)))
        off = boost.approved_data(False, now=0)
        self.assertFalse(boost.approved_enabled(off))
        self.assertEqual(len(off), 12)
        self.assertEqual(struct.unpack("<Q", off[4:])[0], 11644473600 * 10_000_000)
        self.assertTrue(boost.approved_enabled(b"\x06\x00\x00\x00"))
        self.assertFalse(boost.approved_enabled(b"\x07\x00\x00\x00"))

    def test_list_and_switch(self):
        folder = r"C:\Users\x\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup"
        sys_ = FakeSystem({folder: ["Thing.lnk", "desktop.ini"]})
        sys_.reg_set(HKCU, boost.RUN, "Discord", "discord.exe", boost.SZ)
        sys_.reg_set(HKCU, boost.RUN, "Trilogy", "trilogy.exe", boost.SZ)     # ours: hidden
        sys_.reg_set(HKLM, boost.RUN32, "Steam", "steam.exe", boost.SZ)
        items = boost.list_startup(sys_, {"APPDATA": r"C:\Users\x\AppData\Roaming"})
        self.assertEqual([i.name for i in items], ["Discord", "Steam", "Thing.lnk"])
        self.assertTrue(all(i.enabled for i in items))
        steam = items[1]
        self.assertTrue(steam.needs_admin)
        self.assertTrue(steam.approved_path.endswith("Run32"))

        boost.set_startup(sys_, items[0], False)
        boost.set_startup(sys_, items[2], False)
        again = {i.name: i for i in boost.list_startup(sys_, {"APPDATA": r"C:\Users\x\AppData\Roaming"})}
        self.assertFalse(again["Discord"].enabled)
        self.assertFalse(again["Thing.lnk"].enabled)
        self.assertTrue(again["Steam"].enabled)
        # the Run value itself is untouched, so nothing is uninstalled or lost
        self.assertEqual(sys_.reg_get(HKCU, boost.RUN, "Discord")[0], "discord.exe")
        boost.set_startup(sys_, again["Discord"], True)
        self.assertTrue({i.name: i for i in boost.list_startup(sys_, {})}["Discord"].enabled)


if __name__ == "__main__":
    unittest.main()
