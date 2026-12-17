import time
import unittest

from trilogych import ram, samples

NOW = 1_800_000_000


def info_with(**kw):
    data = samples.demo_ram_json(NOW)
    data.update(kw)
    return ram.from_json(data)


class Parse(unittest.TestCase):
    def test_demo(self):
        info = ram.from_json(samples.demo_ram_json(NOW))
        self.assertEqual(len(info.modules), 2)
        m = info.modules[0]
        self.assertEqual((m.type, m.form, m.speed, m.rated_speed), ("DDR4", "SO-DIMM", 2666, 3200))
        self.assertFalse(info.ecc)
        self.assertEqual(info.installed, 16 * 1024**3)
        self.assertEqual(info.slots, 2)

    def test_single_objects_from_powershell(self):
        info = ram.from_json({"Modules": {"Capacity": 4 * 1024**3, "SMBIOSMemoryType": 34,
                                          "DataWidth": 64, "TotalWidth": 72},
                              "MemDiag": {"Id": 1202, "Level": 2, "Time": NOW, "Message": "errors"}})
        self.assertEqual(info.modules[0].type, "DDR5")
        self.assertTrue(info.modules[0].ecc)
        self.assertEqual(len(info.memdiag), 1)

    def test_placeholders_dropped(self):
        mods = ram.parse_modules([{"Capacity": 1, "Manufacturer": "Unknown", "PartNumber": "0000",
                                   "DeviceLocator": ""}])
        self.assertEqual((mods[0].maker, mods[0].part, mods[0].slot), ("", "", "Slot 1"))


class Assess(unittest.TestCase):
    def test_good_and_tested(self):
        a = ram.assess(ram.from_json(samples.demo_ram_json(NOW)), now=NOW)
        self.assertEqual(a.verdict, ram.GOOD)
        self.assertTrue(a.tested)

    def test_untested(self):
        a = ram.assess(info_with(MemDiag=[]), now=NOW)
        self.assertEqual(a.verdict, ram.GOOD)
        self.assertFalse(a.tested)
        self.assertIn("Memory Diagnostic", a.headline)

    def test_memdiag_failed(self):
        a = ram.assess(info_with(MemDiag=[{"Id": 1202, "Level": 2, "Time": NOW, "Message": "x"},
                                          {"Id": 1201, "Level": 4, "Time": NOW - 999, "Message": "y"}]), now=NOW)
        self.assertEqual(a.verdict, ram.BAD)

    def test_newest_memdiag_wins(self):
        a = ram.assess(info_with(MemDiag=[{"Id": 1202, "Level": 2, "Time": NOW - 999, "Message": "x"},
                                          {"Id": 1201, "Level": 4, "Time": NOW, "Message": "y"}]), now=NOW)
        self.assertEqual(a.verdict, ram.GOOD)

    def test_whea(self):
        corrected = {"Id": 47, "Level": 3, "Time": NOW, "Message": "A corrected hardware error has occurred."}
        fatal = {"Id": 18, "Level": 2, "Time": NOW, "Message": "Component: Memory"}
        cpu = {"Id": 19, "Level": 3, "Time": NOW, "Message": "Component: Processor Core"}
        self.assertEqual(ram.assess(info_with(Whea=[cpu]), now=NOW).verdict, ram.GOOD)
        self.assertEqual(ram.assess(info_with(Whea=[corrected]), now=NOW).verdict, ram.CAUTION)
        self.assertEqual(ram.assess(info_with(Whea=[fatal]), now=NOW).verdict, ram.BAD)

    def test_bugchecks(self):
        bc = {"Id": 1001, "Level": 2, "Time": NOW,
              "Message": "The computer has rebooted from a bugcheck. The bugcheck was: 0x0000001a (0x...)."}
        other = dict(bc, Message="The bugcheck was: 0x000000d1 (0x1)")
        a = ram.assess(info_with(BugChecks=[bc, bc]), now=NOW)
        self.assertEqual(a.verdict, ram.CAUTION)
        self.assertIn("MEMORY_MANAGEMENT", a.findings[0].text)
        self.assertEqual(ram.assess(info_with(BugChecks=[other]), now=NOW).verdict, ram.GOOD)

    def test_describe(self):
        rows = dict(ram.describe(ram.from_json(samples.demo_ram_json(time.time()))))
        self.assertEqual(rows["Type"], "DDR4")
        self.assertEqual(rows["Modules"], "2 of 2 slots")
        self.assertIn("rated 3200", rows["Speed"])


if __name__ == "__main__":
    unittest.main()
