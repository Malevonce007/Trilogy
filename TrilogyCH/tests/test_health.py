import unittest

from trilogych import drives, health, samples, smart
from trilogych.drives import Drive


def nvme_drive(**kw):
    return Drive(0, media=drives.SSD, bus="NVMe", nvme=smart.parse_nvme_health(samples.nvme_log(**kw)))


def ata_drive(attrs, thr=(), media=drives.HDD, passed=True):
    return Drive(0, media=media, bus="SATA", smart_passed=passed,
                 attributes=smart.parse_ata_attributes(samples.ata_smart(attrs), samples.ata_thresholds(list(thr))))


class Verdicts(unittest.TestCase):
    def test_healthy_nvme(self):
        a = health.assess(nvme_drive(used=3, unsafe=0))
        self.assertEqual(a.verdict, health.GOOD)
        self.assertEqual(a.life_left, 97)
        self.assertEqual(a.findings, [])

    def test_nvme_warning_bits(self):
        self.assertEqual(health.assess(nvme_drive(warning=0x08)).verdict, health.BAD)
        self.assertEqual(health.assess(nvme_drive(warning=0x02)).verdict, health.CAUTION)

    def test_spare_below_threshold(self):
        self.assertEqual(health.assess(nvme_drive(spare=5, spare_thr=10)).verdict, health.BAD)

    def test_media_errors(self):
        a = health.assess(nvme_drive(media_errors=4))
        self.assertEqual(a.verdict, health.CAUTION)
        self.assertEqual(a.findings[0].title, "Data integrity errors")

    def test_wear(self):
        self.assertEqual(health.assess(nvme_drive(used=93)).verdict, health.CAUTION)
        a = health.assess(nvme_drive(used=104))
        self.assertEqual(a.verdict, health.BAD)
        self.assertEqual(a.life_left, 0)
        self.assertEqual(health.assess(nvme_drive(used=75)).verdict, health.GOOD)

    def test_hot(self):
        d = nvme_drive(temp_c=84)
        d.nvme_id = smart.parse_nvme_identify(samples.nvme_identify(wctemp_c=80, cctemp_c=85))
        self.assertEqual(health.assess(d).findings[0].title, "Running hot")

    def test_hdd_counters(self):
        self.assertEqual(health.assess(ata_drive([(5, 0x33, 200, 200, 0)])).verdict, health.GOOD)
        a = health.assess(ata_drive([(5, 0x33, 199, 199, 8), (197, 0x32, 200, 200, 2)]))
        self.assertEqual(a.verdict, health.CAUTION)
        self.assertEqual({f.title for f in a.findings}, {"Reallocated sectors", "Pending sectors"})

    def test_crc_is_only_info(self):
        self.assertEqual(health.assess(ata_drive([(199, 0x32, 200, 200, 50)])).verdict, health.GOOD)

    def test_threshold_and_status(self):
        a = health.assess(ata_drive([(5, 0x33, 30, 30, 900)], thr=[(5, 36)]))
        self.assertEqual(a.verdict, health.BAD)
        self.assertEqual(health.assess(ata_drive([(9, 0x32, 100, 100, 5)], passed=False)).verdict, health.BAD)
        old_age = health.assess(ata_drive([(190, 0x32, 30, 30, 70)], thr=[(190, 45)]))
        self.assertEqual(old_age.verdict, health.CAUTION)

    def test_no_data(self):
        a = health.assess(Drive(0, media=drives.SSD))
        self.assertEqual(a.verdict, health.UNKNOWN)
        self.assertIsNone(a.life_left)

    def test_windows_unhealthy(self):
        d = nvme_drive()
        d.windows_health = "Unhealthy"
        self.assertEqual(health.assess(d).verdict, health.BAD)


if __name__ == "__main__":
    unittest.main()
