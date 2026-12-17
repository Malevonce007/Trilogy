import unittest

from trilogych import drives, samples
from trilogych.samples import FakeDisk, FakeReader


class Collect(unittest.TestCase):
    def test_demo_drives(self):
        ds = drives.collect(samples.demo_reader(), admin=True)
        self.assertEqual([d.number for d in ds], [0, 1, 2])
        nvme, sata, hdd = ds
        self.assertEqual(nvme.kind, "NVMe SSD")
        self.assertEqual(nvme.percentage_used()[0], 6)
        self.assertEqual(nvme.letters, ["C"])
        self.assertEqual(sata.kind, "SATA SSD")
        self.assertEqual(sata.percentage_used()[0], 1)          # Device Statistics beats attribute 202
        self.assertIn("Device Statistics", sata.percentage_used()[1])
        self.assertEqual(sata.bytes_written()[0], 4_100 * 10**9 // 512 * 512)
        self.assertEqual(hdd.media, drives.HDD)
        self.assertIsNone(hdd.percentage_used())
        self.assertEqual(hdd.power_on_hours()[0], 13240)
        self.assertEqual(hdd.temperature()[0], 39)

    def test_no_admin(self):
        reader = FakeReader([{"Number": 0, "Name": "X", "Media": "SSD", "Bus": "NVMe"}],
                            {0: FakeDisk(full=False, nvme=samples.nvme_log())})
        d = drives.collect(reader, admin=False)[0]
        self.assertTrue(d.access_denied)
        self.assertIsNone(d.nvme)
        self.assertFalse(d.has_health_data)

    def test_probe_when_listing_fails(self):
        class Broken(FakeReader):
            def list_disks(self):
                raise OSError("powershell missing")
        reader = Broken([], {3: FakeDisk(desc={"vendor": "", "product": "Disk", "serial": "S", "revision": "1",
                                               "bus": "NVMe"}, penalty=False, nvme=samples.nvme_log())})
        d = drives.collect(reader, admin=True)[0]
        self.assertEqual(d.number, 3)
        self.assertEqual(d.model, "Disk")
        self.assertTrue(d.is_ssd)
        self.assertIsNotNone(d.nvme)

    def test_reasons_when_unreadable(self):
        reader = FakeReader([{"Number": 0, "Name": "A", "Bus": "RAID", "Media": "SSD"},
                             {"Number": 1, "Name": "B", "Bus": "USB", "Media": "HDD"},
                             {"Number": 2, "Name": "C", "Bus": "NVMe", "Media": "SSD"}],
                            {0: FakeDisk(), 1: FakeDisk(), 2: FakeDisk()})
        a, b, c = drives.collect(reader, admin=True)
        self.assertIn("RAID", a.problems[-1])
        self.assertIn("USB", b.problems[-1])
        self.assertIn("NVMe", c.problems[-1])
        self.assertFalse(a.has_health_data)

    def test_listing_parsing(self):
        d = drives.from_listing({"Number": "4", "Name": " M ", "Letters": "d", "Media": "SSD",
                                 "Reliability": {"Wear": 3, "Temperature": 0, "PowerOnHours": 77}})
        self.assertEqual(d.letters, ["D"])
        self.assertIsNone(d.reliability.temperature)
        self.assertEqual(d.reliability.power_on_hours, 77)
        self.assertIsNone(drives.from_listing({"Name": "no number"}))

    def test_windows_wear_used_when_nothing_else(self):
        d = drives.from_listing({"Number": 0, "Media": "SSD", "Bus": "SATA", "Reliability": {"Wear": 0}})
        self.assertIsNone(d.percentage_used())          # 0 on SATA usually means "not reported"
        d = drives.from_listing({"Number": 0, "Media": "SSD", "Bus": "NVMe", "Reliability": {"Wear": 0}})
        self.assertEqual(d.percentage_used()[0], 0)

    def test_key_prefers_serial(self):
        self.assertEqual(drives.Drive(0, model="M", serial=" AB C ", size=5).key, "ABC")
        self.assertEqual(drives.Drive(0, model="M", size=5).key, "M|5")


if __name__ == "__main__":
    unittest.main()
