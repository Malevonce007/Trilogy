"""Made-up drives and RAM in the exact byte formats real hardware returns.

Used by demo mode (TRILOGYCH_DEMO=1) and by the tests. Nothing here is shown
when TrilogyCH runs on a real PC.
"""

from __future__ import annotations

import struct
import time


def nvme_log(*, warning=0, temp_c=41, spare=100, spare_thr=10, used=6, read_units=0, written_units=0,
             power_cycles=1500, hours=6200, unsafe=40, media_errors=0, err_entries=12,
             warn_minutes=0, crit_minutes=0) -> bytes:
    b = bytearray(512)
    b[0] = warning
    struct.pack_into("<H", b, 1, temp_c + 273 if temp_c is not None else 0)
    b[3], b[4], b[5] = spare, spare_thr, used
    for off, v in ((32, read_units), (48, written_units), (64, read_units * 3), (80, written_units * 4),
                   (96, hours * 2), (112, power_cycles), (128, hours), (144, unsafe), (160, media_errors),
                   (176, err_entries)):
        struct.pack_into("<QQ", b, off, v & (2**64 - 1), v >> 64)
    struct.pack_into("<II", b, 192, warn_minutes, crit_minutes)
    if temp_c is not None:
        struct.pack_into("<HH", b, 200, temp_c + 273 + 3, temp_c + 273 - 2)
    return bytes(b)


def nvme_identify(model="Samsung SSD 980 500GB", serial="S64DNF0R123456", fw="3B4QFXO7",
                  wctemp_c=82, cctemp_c=85) -> bytes:
    b = bytearray(4096)
    b[4:24] = serial.ljust(20).encode()
    b[24:64] = model.ljust(40).encode()
    b[64:72] = fw.ljust(8).encode()
    struct.pack_into("<HH", b, 266, wctemp_c + 273, cctemp_c + 273)
    return bytes(b)


def ata_string(text: str, length: int) -> bytes:
    raw = text.ljust(length).encode()[:length]
    out = bytearray(length)
    out[0::2], out[1::2] = raw[1::2], raw[0::2]
    return bytes(out)


def ata_identify(model="CT1000MX500SSD1", serial="2107E4A1B2C3", fw="M3CR043", rpm=1, trim=True,
                 sector_words=None) -> bytes:
    w = [0] * 256
    w[82] = 1
    w[85] = 1
    w[169] = 1 if trim else 0
    w[217] = rpm
    if sector_words:
        w[106] = 0x4000 | 0x1000
        w[117], w[118] = sector_words & 0xFFFF, sector_words >> 16
    b = bytearray(struct.pack("<256H", *w))
    b[20:40] = ata_string(serial, 20)
    b[46:54] = ata_string(fw, 8)
    b[54:94] = ata_string(model, 40)
    return bytes(b)


def ata_smart(attrs: list[tuple[int, int, int, int, int]]) -> bytes:
    """attrs: (id, flags, value, worst, raw)."""
    b = bytearray(512)
    b[0:2] = struct.pack("<H", 16)
    for i, (aid, flags, value, worst, raw) in enumerate(attrs):
        off = 2 + 12 * i
        b[off] = aid
        struct.pack_into("<H", b, off + 1, flags)
        b[off + 3], b[off + 4] = value, worst
        b[off + 5:off + 11] = raw.to_bytes(6, "little")
    return bytes(b)


def ata_thresholds(pairs: list[tuple[int, int]]) -> bytes:
    b = bytearray(512)
    b[0:2] = struct.pack("<H", 16)
    for i, (aid, thr) in enumerate(pairs):
        b[2 + 12 * i] = aid
        b[3 + 12 * i] = thr
    return bytes(b)


def _stat(value: int) -> bytes:
    return struct.pack("<Q", (1 << 63) | (1 << 62) | value)


def device_stats(*, hours=None, written=None, read=None, cycles=None, temp=None, max_temp=None,
                 used=None, min_temp=None, over_temp_min=None, spec_max=None) -> bytes:
    pages = bytearray(8 * 512)

    def page(n):
        struct.pack_into("<HBB", pages, n * 512, 1, n, 0)
        return n * 512

    p = page(0)
    if any(v is not None for v in (hours, written, read, cycles)):
        p = page(1)
        for off, v in ((0x08, cycles), (0x10, hours), (0x18, written), (0x28, read)):
            if v is not None:
                pages[p + off:p + off + 8] = _stat(v)
    temps = ((0x08, temp), (0x20, max_temp), (0x28, min_temp), (0x58, spec_max))
    if any(v is not None for _o, v in temps) or over_temp_min is not None:
        p = page(5)
        for off, v in temps:
            if v is not None:
                pages[p + off:p + off + 8] = _stat(v & 0xFF)
        if over_temp_min is not None:
            pages[p + 0x50:p + 0x58] = _stat(over_temp_min)
    if used is not None:
        p = page(7)
        pages[p + 0x08:p + 0x10] = _stat(used)
    return bytes(pages)


PRE, OLD = 0x0003, 0x0032   # flags: pre-fail / old-age


class FakeDisk:
    def __init__(self, *, desc=None, penalty=None, nvme=None, nvme_id=None, identify=None, smart=None,
                 thresholds=None, status=True, stats=None, full=True):
        self._desc, self._penalty = desc, penalty
        self._nvme, self._nvme_id = nvme, nvme_id
        self._identify, self._smart, self._thr = identify, smart, thresholds
        self._status, self._stats = status, stats
        self.full = full

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def descriptor(self):
        return self._desc

    def seek_penalty(self):
        return self._penalty

    def nvme_health(self):
        return self._nvme

    def nvme_identify(self):
        return self._nvme_id

    def ata_identify(self):
        return self._identify

    def ata_smart(self):
        return self._smart

    def ata_thresholds(self):
        return self._thr

    def ata_status(self):
        return self._status

    def ata_device_stats(self):
        return self._stats


class FakeReader:
    def __init__(self, listing: list[dict], disks: dict[int, FakeDisk]):
        self.listing, self.disks = listing, disks

    def list_disks(self):
        return self.listing

    def open(self, n):
        if n not in self.disks:
            raise OSError(2, "no such disk")
        return self.disks[n]

    def probe_numbers(self, limit=32):
        return sorted(self.disks)


GB = 10**9


def demo_reader(written_extra: int = 0, temp_shift: int = 0) -> FakeReader:
    """Three drives: a worn-in NVMe SSD, a fresh SATA SSD, and a hard disk with a few bad sectors."""
    listing = [
        {"Number": 0, "Name": "Samsung SSD 980 500GB", "Serial": "S64DNF0R123456", "Firmware": "3B4QFXO7",
         "Size": 500107862016, "Media": "SSD", "Bus": "NVMe", "Health": "Healthy", "Letters": ["C"],
         "Reliability": {"Wear": 6, "Temperature": 41, "TemperatureMax": 0, "PowerOnHours": 6200}},
        {"Number": 1, "Name": "CT1000MX500SSD1", "Serial": "2107E4A1B2C3", "Firmware": "M3CR043",
         "Size": 1000204886016, "Media": "SSD", "Bus": "SATA", "Health": "Healthy", "Letters": ["D"]},
        {"Number": 2, "Name": "WDC WD10SPZX-21Z10T0", "Serial": "WD-WX81A12B3C4D", "Firmware": "02.01A02",
         "Size": 1000204886016, "Media": "HDD", "Bus": "SATA", "Health": "Healthy", "Letters": ["E"]},
    ]
    written_units = (21_400 * GB + written_extra) // 512_000
    disks = {
        0: FakeDisk(nvme=nvme_log(used=6, temp_c=41 + temp_shift, written_units=written_units, read_units=58_000 * GB // 512_000),
                    nvme_id=nvme_identify()),
        1: FakeDisk(identify=ata_identify(),
                    smart=ata_smart([(1, PRE, 100, 100, 0), (5, OLD, 100, 100, 0), (9, OLD, 100, 100, 3120),
                                     (12, OLD, 100, 100, 640), (171, OLD, 100, 100, 0), (173, OLD, 99, 99, 12),
                                     (174, OLD, 100, 100, 31), (180, PRE, 0, 0, 98), (194, OLD, 63, 51, 37 + temp_shift),
                                     (196, OLD, 100, 100, 0), (197, OLD, 100, 100, 0), (198, OLD, 100, 100, 0),
                                     (199, OLD, 100, 100, 0), (202, OLD, 99, 99, 1),
                                     (246, OLD, 100, 100, 4_100 * GB // 512)]),
                    thresholds=ata_thresholds([(1, 0), (5, 10), (180, 0), (202, 1)]),
                    stats=device_stats(hours=3120, written=4_100 * GB // 512, read=9_800 * GB // 512,
                                       cycles=640, temp=37 + temp_shift, max_temp=58, used=1,
                                       min_temp=17, over_temp_min=0, spec_max=70)),
        2: FakeDisk(identify=ata_identify(model="WDC WD10SPZX-21Z10T0", serial="WD-WX81A12B3C4D", rpm=5400,
                                          trim=False),
                    smart=ata_smart([(1, PRE, 200, 200, 0), (3, PRE, 186, 185, 1683), (4, OLD, 97, 97, 3104),
                                     (5, PRE, 199, 199, 8), (7, PRE, 100, 253, 0), (9, OLD, 82, 82, 13240),
                                     (10, PRE, 100, 100, 0), (12, OLD, 98, 98, 2210), (191, OLD, 1, 1, 482),
                                     (192, OLD, 200, 200, 151), (193, OLD, 120, 120, 241_560),
                                     (194, OLD, 108, 92, 39 + temp_shift), (196, OLD, 199, 199, 8), (197, OLD, 200, 200, 0),
                                     (198, OLD, 100, 253, 0), (199, OLD, 200, 200, 2)]),
                    thresholds=ata_thresholds([(1, 51), (3, 21), (5, 140), (7, 0), (10, 0), (196, 0), (197, 0)])),
    }
    return FakeReader(listing, disks)


def demo_ram_json(now: float | None = None) -> dict:
    now = now or time.time()
    day = 86400
    mod = {"Capacity": 8 * 1024**3, "Speed": 3200, "ConfiguredClockSpeed": 2666, "Manufacturer": "Samsung",
           "SMBIOSMemoryType": 26, "FormFactor": 12, "DataWidth": 64, "TotalWidth": 64}
    return {
        "Modules": [dict(mod, DeviceLocator="DIMM A", PartNumber="M471A1K43DB1-CWE"),
                    dict(mod, DeviceLocator="DIMM B", PartNumber="M471A1K43DB1-CWE")],
        "Slots": 2, "Ecc": [3], "Usable": 16 * 1024**3 - 410 * 1024**2,
        "Whea": [],
        "MemDiag": [{"Id": 1201, "Level": 4, "Time": int(now - 74 * day),
                     "Message": "The Windows Memory Diagnostic tested the computer's memory and detected no errors."}],
        "Restarts": [{"Id": 41, "Level": 1, "Time": int(now - 9 * day), "Message": "The system has rebooted "
                      "without cleanly shutting down first."}],
        "BugChecks": [],
    }
