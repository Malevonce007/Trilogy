import unittest

from trilogych import samples, smart


class Nvme(unittest.TestCase):
    def test_health_log_fields(self):
        b = samples.nvme_log(warning=0x05, temp_c=45, spare=80, spare_thr=10, used=12,
                             written_units=40_000_000, read_units=10, hours=1234, media_errors=3,
                             unsafe=7, crit_minutes=2)
        h = smart.parse_nvme_health(b)
        self.assertEqual(h.temperature_c, 45)
        self.assertEqual((h.available_spare, h.spare_threshold, h.percentage_used), (80, 10, 12))
        self.assertEqual(h.data_written, 40_000_000 * 512_000)
        self.assertEqual(h.data_read, 10 * 512_000)
        self.assertEqual(h.power_on_hours, 1234)
        self.assertEqual(h.media_errors, 3)
        self.assertEqual(h.unsafe_shutdowns, 7)
        self.assertEqual(h.critical_temp_minutes, 2)
        self.assertEqual(h.sensors_c, [48, 43])
        w = h.warnings()
        self.assertEqual(len(w), 2)
        self.assertIn("spare", w[0])
        self.assertIn("reliability", w[1])

    def test_128_bit_counters(self):
        h = smart.parse_nvme_health(samples.nvme_log(written_units=(1 << 70) + 5))
        self.assertEqual(h.data_written, ((1 << 70) + 5) * 512_000)

    def test_missing_temperature(self):
        self.assertIsNone(smart.parse_nvme_health(samples.nvme_log(temp_c=None)).temperature_c)

    def test_short_log_rejected(self):
        with self.assertRaises(ValueError):
            smart.parse_nvme_health(b"\x00" * 100)

    def test_identify(self):
        i = smart.parse_nvme_identify(samples.nvme_identify(model="WD Blue SN570", serial="ABC", wctemp_c=80,
                                                            cctemp_c=86))
        self.assertEqual((i.model, i.serial), ("WD Blue SN570", "ABC"))
        self.assertEqual((i.warning_temp_c, i.critical_temp_c), (80, 86))


class Ata(unittest.TestCase):
    def test_attributes_and_thresholds(self):
        data = samples.ata_smart([(5, 0x33, 100, 100, 12), (9, 0x32, 95, 95, 0x0102_0000_1F40),
                                  (197, 0x32, 10, 10, 3)])
        thr = samples.ata_thresholds([(5, 36), (197, 10)])
        a = smart.parse_ata_attributes(data, thr)
        self.assertEqual(set(a), {5, 9, 197})
        self.assertEqual(a[5].raw, 12)
        self.assertTrue(a[5].prefail)
        self.assertFalse(a[5].failing())
        self.assertEqual(a[9].raw & 0xFFFFFFFF, 0x1F40)
        self.assertIsNone(a[9].threshold)
        self.assertTrue(a[197].failing())
        self.assertFalse(a[197].prefail)

    def test_zero_threshold_never_fails(self):
        a = smart.parse_ata_attributes(samples.ata_smart([(180, 0x33, 0, 0, 5)]),
                                       samples.ata_thresholds([(180, 0)]))
        self.assertFalse(a[180].failing())

    def test_identify(self):
        i = smart.parse_ata_identify(samples.ata_identify(model="Samsung SSD 870 EVO 1TB", serial="S6P",
                                                          fw="SVT02B6Q", rpm=1))
        self.assertEqual(i.model, "Samsung SSD 870 EVO 1TB")
        self.assertEqual(i.serial, "S6P")
        self.assertEqual(i.firmware, "SVT02B6Q")
        self.assertEqual(i.rotation_rpm, 0)
        self.assertTrue(i.trim and i.smart_enabled)
        self.assertEqual(i.logical_sector, 512)
        hdd = smart.parse_ata_identify(samples.ata_identify(rpm=7200, sector_words=2048))
        self.assertEqual(hdd.rotation_rpm, 7200)
        self.assertEqual(hdd.logical_sector, 4096)
        self.assertIsNone(smart.parse_ata_identify(samples.ata_identify(rpm=0)).rotation_rpm)

    def test_device_statistics(self):
        s = smart.parse_device_stats(samples.device_stats(hours=5000, written=123456, read=99, cycles=40,
                                                          temp=-5, max_temp=61, used=7))
        self.assertEqual((s.power_on_hours, s.sectors_written, s.sectors_read, s.power_cycles),
                         (5000, 123456, 99, 40))
        self.assertEqual((s.temperature_c, s.max_temperature_c, s.percentage_used), (-5, 61, 7))

    def test_device_statistics_skip_invalid(self):
        log = bytearray(samples.device_stats(hours=10, used=3))
        log[7 * 512 + 0x08 + 7] &= 0xBF        # clear "valid" bit of percentage used
        log[1 * 512 + 2] = 9                    # wrong page number: whole page ignored
        s = smart.parse_device_stats(bytes(log))
        self.assertIsNone(s.percentage_used)
        self.assertIsNone(s.power_on_hours)

    def test_life_left(self):
        a = smart.parse_ata_attributes(samples.ata_smart([(177, 0x13, 93, 93, 210)]))
        self.assertEqual(smart.life_left_from_attributes(a), (93, 177))
        # normalized values above 100 aren't percentages
        a = smart.parse_ata_attributes(samples.ata_smart([(231, 0x13, 120, 120, 0)]))
        self.assertIsNone(smart.life_left_from_attributes(a))
        a = smart.parse_ata_attributes(samples.ata_smart([(202, 0x30, 97, 97, 3), (177, 0x13, 50, 50, 0)]))
        self.assertEqual(smart.life_left_from_attributes(a), (97, 202))

    def test_host_writes_only_with_known_units(self):
        a = smart.parse_ata_attributes(samples.ata_smart([(241, 0x32, 99, 99, 1000)]))
        self.assertEqual(smart.host_writes_from_attributes(a, "Samsung SSD 860 EVO")[0], 512_000)
        self.assertEqual(smart.host_writes_from_attributes(a, "INTEL SSDSC2BW240")[0], 1000 * 32 * 1024**2)
        self.assertEqual(smart.host_writes_from_attributes(a, "KINGSTON SA400S37")[0], 1000 * 1024**3)
        self.assertIsNone(smart.host_writes_from_attributes(a, "Some Brand SSD"))
        b = smart.parse_ata_attributes(samples.ata_smart([(246, 0x32, 100, 100, 2000)]))
        self.assertEqual(smart.host_writes_from_attributes(b, "CT500MX500SSD1")[0], 2000 * 512)


if __name__ == "__main__":
    unittest.main()
