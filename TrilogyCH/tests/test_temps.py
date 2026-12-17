import unittest

from trilogych import drives, health, samples, smart, temps


def demo():
    return drives.collect(samples.demo_reader(), True)


class DriveTemps(unittest.TestCase):
    def test_device_stats_temperature_page(self):
        s = smart.parse_device_stats(samples.device_stats(temp=37, max_temp=58, min_temp=-5,
                                                          over_temp_min=12, spec_max=70))
        self.assertEqual((s.temperature_c, s.max_temperature_c, s.min_temperature_c), (37, 58, -5))
        self.assertEqual((s.over_temp_minutes, s.spec_max_temperature_c), (12, 70))

    def test_nvme_uses_drive_limits_and_sensors(self):
        t = temps.drive_temp(demo()[0])
        self.assertEqual((t.current, t.source), (41, "NVMe health log"))
        self.assertEqual((t.warn, t.crit), (82, 85))
        self.assertIn("set by the drive itself", t.limit_source)
        self.assertEqual([c for _n, c in t.sensors], [44, 39])
        self.assertEqual(t.level, temps.GOOD)

    def test_sata_ssd_uses_spec_max_and_history(self):
        t = temps.drive_temp(demo()[1])
        self.assertEqual((t.current, t.highest, t.lowest), (37, 58, 17))
        self.assertEqual((t.warn, t.crit), (65, 70))
        self.assertEqual(t.minutes_over_crit, 0)

    def test_hdd_typical_limits(self):
        t = temps.drive_temp(demo()[2])
        self.assertEqual((t.current, t.source), (39, "SMART attribute 194"))
        self.assertEqual((t.warn, t.crit), (55, 65))

    def test_levels(self):
        self.assertEqual(temps.level_for(None, 70, 80), temps.UNKNOWN)
        self.assertEqual(temps.level_for(69, 70, 80), temps.GOOD)
        self.assertEqual(temps.level_for(70, 70, 80), temps.CAUTION)
        self.assertEqual(temps.level_for(80, 70, 80), temps.BAD)

    def test_no_temperature(self):
        d = drives.Drive(number=5, model="X", media=drives.SSD, access_denied=True)
        t = temps.drive_temp(d)
        self.assertIsNone(t.current)
        self.assertEqual(t.level, temps.UNKNOWN)
        self.assertIn("administrator", t.note)

    def test_refresh_reads_new_temperature(self):
        ds = demo()
        hot = samples.demo_reader(temp_shift=20)
        for d in ds:
            with hot.open(d.number) as disk:
                self.assertTrue(temps.refresh_drive(d, disk))
        self.assertEqual([d.temperature()[0] for d in ds], [61, 57, 59])
        # the hard disk at 59 °C is past its typical 55 °C
        self.assertEqual(temps.drive_temp(ds[2]).level, temps.CAUTION)

    def test_over_temperature_time_is_a_finding(self):
        d = demo()[1]
        d.stats.over_temp_minutes = 30
        a = health.assess(d)
        self.assertEqual(a.verdict, health.CAUTION)
        self.assertTrue(any(f.title == "Ran too hot" for f in a.findings))


def lhm(sensors, hardware=None):
    return {"Running": True, "Sensors": sensors, "Hardware": hardware or []}


class RamTemps(unittest.TestCase):
    def test_not_running(self):
        r = temps.parse_lhm(None)
        self.assertFalse(r.lhm_running)
        self.assertEqual(r.sensors, [])
        self.assertEqual(r.level, temps.UNKNOWN)
        self.assertIn("no built-in way", r.note)
        self.assertEqual(temps.parse_lhm({"Running": False}).note, temps.NOT_READABLE)

    def test_running_without_memory_sensors(self):
        r = temps.parse_lhm(lhm([{"Name": "CPU Package", "Identifier": "/intelcpu/0/temperature/0",
                                  "Parent": "/intelcpu/0", "SensorType": "Temperature", "Value": 60}],
                                [{"Name": "Intel Core", "Identifier": "/intelcpu/0", "HardwareType": "Cpu"}]))
        self.assertTrue(r.lhm_running)
        self.assertEqual(r.sensors, [])
        self.assertEqual(r.note, temps.NO_SENSOR)

    def test_dimm_sensors(self):
        hw = [{"Name": "DIMM #1", "Identifier": "/memory/dimm/0", "HardwareType": "Memory"},
              {"Name": "Generic Memory", "Identifier": "/ram", "HardwareType": "Memory"}]
        r = temps.parse_lhm(lhm([
            {"Name": "Temperature", "Identifier": "/memory/dimm/0/temperature/0", "Parent": "/memory/dimm/0",
             "SensorType": "Temperature", "Value": 47.25, "Max": 51},
            {"Name": "Memory", "Identifier": "/ram/load/0", "Parent": "/ram", "SensorType": "Load", "Value": 40},
            {"Name": "Bogus", "Identifier": "/memory/dimm/1/temperature/0", "Parent": "/memory/dimm/1",
             "SensorType": "Temperature", "Value": 255},
        ], hw))
        self.assertEqual(len(r.sensors), 1)
        s = r.sensors[0]
        self.assertEqual((s.name, s.current, s.highest), ("DIMM #1", 47.25, 51.0))
        self.assertEqual(r.level, temps.GOOD)
        self.assertEqual(r.source, "LibreHardwareMonitor")

    def test_single_objects_and_hot_module(self):
        r = temps.parse_lhm({"Running": True,
                             "Sensors": {"Name": "DIMM #2", "Identifier": "/memory/dimm/1/temperature/0",
                                         "Parent": "/memory/dimm/1", "SensorType": "Temperature", "Value": 88},
                             "Hardware": {"Name": "DIMM #2", "Identifier": "/memory/dimm/1"}})
        self.assertEqual(r.hottest.name, "DIMM #2")
        self.assertEqual(r.level, temps.CAUTION)


if __name__ == "__main__":
    unittest.main()
