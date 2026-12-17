"""Decode the health data that drives report about themselves.

Pure functions on bytes, so they can be tested anywhere. The Windows calls
that fetch the bytes are in winstorage.py.

References: NVM Express Base Specification (SMART / Health Information log,
Identify Controller), ATA/ATAPI Command Set ACS-3/ACS-4 (SMART READ DATA,
Device Statistics log 04h, IDENTIFY DEVICE).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

SECTOR = 512
NVME_DATA_UNIT = 512_000   # "Data Units Read/Written" count thousands of 512-byte units


# -- NVMe --------------------------------------------------------------------------

NVME_WARNINGS = {
    0x01: "available spare space has fallen below the threshold",
    0x02: "temperature is outside the safe range",
    0x04: "reliability is degraded because of media errors or an internal error",
    0x08: "the drive has switched itself to read-only",
    0x10: "the volatile memory backup device has failed",
    0x20: "persistent memory region has become read-only",
}


@dataclass
class NvmeHealth:
    critical_warning: int
    temperature_c: int | None
    available_spare: int
    spare_threshold: int
    percentage_used: int
    data_read: int            # bytes
    data_written: int         # bytes
    host_reads: int
    host_writes: int
    busy_minutes: int
    power_cycles: int
    power_on_hours: int
    unsafe_shutdowns: int
    media_errors: int
    error_log_entries: int
    warning_temp_minutes: int
    critical_temp_minutes: int
    sensors_c: list[int] = field(default_factory=list)

    def warnings(self) -> list[str]:
        return [text for bit, text in NVME_WARNINGS.items() if self.critical_warning & bit]


def _u128(b: bytes, off: int) -> int:
    lo, hi = struct.unpack_from("<QQ", b, off)
    return lo | (hi << 64)


def kelvin_to_c(k: int) -> int | None:
    # 0 means "not reported"; anything outside -60..200 C is garbage
    if not k:
        return None
    c = k - 273
    return c if -60 <= c <= 200 else None


def parse_nvme_health(b: bytes) -> NvmeHealth:
    if len(b) < 512:
        raise ValueError(f"NVMe health log too short ({len(b)} bytes)")
    temp = struct.unpack_from("<H", b, 1)[0]
    sensors = []
    for i in range(8):
        c = kelvin_to_c(struct.unpack_from("<H", b, 200 + 2 * i)[0])
        if c is not None:
            sensors.append(c)
    return NvmeHealth(
        critical_warning=b[0],
        temperature_c=kelvin_to_c(temp),
        available_spare=b[3],
        spare_threshold=b[4],
        percentage_used=b[5],
        data_read=_u128(b, 32) * NVME_DATA_UNIT,
        data_written=_u128(b, 48) * NVME_DATA_UNIT,
        host_reads=_u128(b, 64),
        host_writes=_u128(b, 80),
        busy_minutes=_u128(b, 96),
        power_cycles=_u128(b, 112),
        power_on_hours=_u128(b, 128),
        unsafe_shutdowns=_u128(b, 144),
        media_errors=_u128(b, 160),
        error_log_entries=_u128(b, 176),
        warning_temp_minutes=struct.unpack_from("<I", b, 192)[0],
        critical_temp_minutes=struct.unpack_from("<I", b, 196)[0],
        sensors_c=sensors,
    )


@dataclass
class NvmeIdentify:
    model: str
    serial: str
    firmware: str
    warning_temp_c: int | None    # WCTEMP
    critical_temp_c: int | None   # CCTEMP
    capacity: int | None          # TNVMCAP, bytes (0 if not reported)


def _text(b: bytes) -> str:
    return b.decode("ascii", "replace").replace("\x00", " ").strip()


def parse_nvme_identify(b: bytes) -> NvmeIdentify:
    if len(b) < 512:
        raise ValueError("NVMe identify data too short")
    wc, cc = struct.unpack_from("<HH", b, 266)
    cap = _u128(b, 280) if len(b) >= 296 else 0
    return NvmeIdentify(model=_text(b[24:64]), serial=_text(b[4:24]), firmware=_text(b[64:72]),
                        warning_temp_c=kelvin_to_c(wc), critical_temp_c=kelvin_to_c(cc),
                        capacity=cap or None)


# -- ATA SMART -------------------------------------------------------------------------

# Names only; how a value is judged is in health.py. Vendors reuse some IDs for
# different things, so names marked "vendor" are the most common meaning.
ATA_NAMES = {
    1: "Read error rate",
    2: "Throughput performance",
    3: "Spin-up time",
    4: "Start/stop count",
    5: "Reallocated sectors",
    7: "Seek error rate",
    8: "Seek time performance",
    9: "Power-on hours",
    10: "Spin retry count",
    11: "Calibration retry count",
    12: "Power cycle count",
    13: "Soft read error rate",
    170: "Available reserved space (vendor)",
    171: "Program fail count (vendor)",
    172: "Erase fail count (vendor)",
    173: "Average erase count (vendor)",
    174: "Unexpected power loss (vendor)",
    175: "Program fail count, chip (vendor)",
    176: "Erase fail count, chip (vendor)",
    177: "Wear leveling count (vendor)",
    178: "Used reserved blocks, chip (vendor)",
    179: "Used reserved blocks, total (vendor)",
    180: "Unused reserved blocks (vendor)",
    181: "Program fail count, total (vendor)",
    182: "Erase fail count, total (vendor)",
    183: "SATA downshift / runtime bad blocks (vendor)",
    184: "End-to-end error",
    187: "Reported uncorrectable errors",
    188: "Command timeout",
    189: "High fly writes",
    190: "Airflow temperature",
    191: "G-sense error rate",
    192: "Unsafe shutdown count",
    193: "Load/unload cycle count",
    194: "Temperature",
    195: "Hardware ECC recovered",
    196: "Reallocation events",
    197: "Current pending sectors",
    198: "Offline uncorrectable sectors",
    199: "Interface CRC errors",
    200: "Write error rate",
    202: "Percent lifetime remaining (vendor)",
    206: "Flying height",
    210: "RAID recovery count (vendor)",
    220: "Disk shift",
    222: "Loaded hours",
    223: "Load/unload retry count",
    224: "Load friction",
    225: "Load/unload cycle count (vendor)",
    226: "Load-in time",
    230: "Drive life protection status (vendor)",
    231: "SSD life left (vendor)",
    232: "Available reserved space (vendor)",
    233: "Media wearout indicator (vendor)",
    234: "Average / max erase count (vendor)",
    235: "Good block count (vendor)",
    240: "Head flying hours",
    241: "Total host writes (vendor units)",
    242: "Total host reads (vendor units)",
    243: "Total host writes, expanded (vendor)",
    244: "Average erase count (vendor)",
    245: "Max erase count (vendor)",
    246: "Total host sectors written (vendor)",
    247: "Host program page count (vendor)",
    248: "Background program page count (vendor)",
    249: "NAND writes, GiB (vendor)",
    250: "Read error retry rate",
    254: "Free fall protection",
}


@dataclass
class AtaAttribute:
    id: int
    flags: int
    value: int        # normalized, 1..253 usually, higher is better
    worst: int
    raw: int          # 48-bit raw counter
    threshold: int | None = None

    @property
    def prefail(self) -> bool:
        return bool(self.flags & 0x01)

    @property
    def name(self) -> str:
        return ATA_NAMES.get(self.id, f"Attribute {self.id}")

    @property
    def raw16(self) -> int:
        """Low 16 bits; for temperature and some counters the upper bytes hold min/max."""
        return self.raw & 0xFFFF

    def failing(self) -> bool:
        """Normalized value at or below the maker's threshold (threshold 0 = never fails)."""
        return bool(self.threshold) and self.value <= self.threshold

    def failed_in_past(self) -> bool:
        return bool(self.threshold) and self.worst <= self.threshold


def parse_ata_attributes(data: bytes, thresholds: bytes | None = None) -> dict[int, AtaAttribute]:
    if len(data) < 362:
        raise ValueError("SMART data too short")
    thr: dict[int, int] = {}
    if thresholds and len(thresholds) >= 362:
        for i in range(30):
            off = 2 + 12 * i
            if thresholds[off]:
                thr[thresholds[off]] = thresholds[off + 1]
    out: dict[int, AtaAttribute] = {}
    for i in range(30):
        off = 2 + 12 * i
        aid = data[off]
        if not aid:
            continue
        flags = struct.unpack_from("<H", data, off + 1)[0]
        raw = int.from_bytes(data[off + 5:off + 11], "little")
        out[aid] = AtaAttribute(aid, flags, data[off + 3], data[off + 4], raw, thr.get(aid))
    return out


@dataclass
class AtaIdentify:
    model: str
    serial: str
    firmware: str
    rotation_rpm: int | None     # None = not reported, 0 = SSD (word 217 == 1)
    trim: bool
    smart_supported: bool
    smart_enabled: bool
    logical_sector: int


def _ata_string(words: bytes) -> str:
    # ATA strings have their bytes swapped in each 16-bit word
    swapped = bytearray(len(words))
    swapped[0::2], swapped[1::2] = words[1::2], words[0::2]
    return _text(bytes(swapped))


def parse_ata_identify(b: bytes) -> AtaIdentify:
    if len(b) < 512:
        raise ValueError("IDENTIFY data too short")
    w = struct.unpack_from("<256H", b)
    rate = w[217]
    rpm = 0 if rate == 1 else (rate if 0x0401 <= rate <= 0xFFFE else None)
    sector = SECTOR
    if (w[106] & 0xC000) == 0x4000 and w[106] & 0x1000:
        words = w[117] | (w[118] << 16)
        if words:
            sector = words * 2
    return AtaIdentify(model=_ata_string(b[54:94]), serial=_ata_string(b[20:40]),
                       firmware=_ata_string(b[46:54]), rotation_rpm=rpm, trim=bool(w[169] & 1),
                       smart_supported=bool(w[82] & 1), smart_enabled=bool(w[85] & 1),
                       logical_sector=sector)


# -- ATA Device Statistics log (04h) --------------------------------------------------------

@dataclass
class DeviceStats:
    power_on_hours: int | None = None
    sectors_written: int | None = None
    sectors_read: int | None = None
    power_cycles: int | None = None
    temperature_c: int | None = None
    max_temperature_c: int | None = None      # highest since manufacture
    min_temperature_c: int | None = None      # lowest since manufacture
    over_temp_minutes: int | None = None      # time spent above the specified maximum
    spec_max_temperature_c: int | None = None  # specified maximum operating temperature
    percentage_used: int | None = None   # SSD endurance indicator, page 07h


def _stat(page: bytes, off: int, bits: int = 48) -> int | None:
    q = struct.unpack_from("<Q", page, off)[0]
    supported, valid = q >> 63 & 1, q >> 62 & 1
    if not (supported and valid):
        return None
    return q & ((1 << bits) - 1)


def _signed8(v: int | None) -> int | None:
    if v is None:
        return None
    v &= 0xFF
    if v == 0x80:            # "not available"
        return None
    return v - 256 if v > 127 else v


def parse_device_stats(log: bytes) -> DeviceStats:
    """log = pages 0..7 of log 04h (8 x 512 bytes). Missing pages are skipped."""
    s = DeviceStats()
    for n in range(min(len(log) // 512, 8)):
        page = log[n * 512:(n + 1) * 512]
        rev, num = struct.unpack_from("<HB", page, 0)
        if num != n or rev == 0:
            continue
        if n == 1:
            s.power_cycles = _stat(page, 0x08, 32)
            s.power_on_hours = _stat(page, 0x10, 32)
            s.sectors_written = _stat(page, 0x18)
            s.sectors_read = _stat(page, 0x28)
        elif n == 5:
            s.temperature_c = _signed8(_stat(page, 0x08, 8))
            s.max_temperature_c = _signed8(_stat(page, 0x20, 8))   # highest since manufacture
            s.min_temperature_c = _signed8(_stat(page, 0x28, 8))
            s.over_temp_minutes = _stat(page, 0x50, 32)
            s.spec_max_temperature_c = _signed8(_stat(page, 0x58, 8))
        elif n == 7:
            s.percentage_used = _stat(page, 0x08, 8)
    return s


# -- SATA SSD wear from vendor attributes -----------------------------------------------------

# Attributes whose *normalized* value is the percentage of life left (100 = new).
# Checked in this order; the first one present with a sane value wins.
LIFE_LEFT_ATTRS = (
    (231, "SSD life left"),
    (233, "Media wearout indicator"),
    (202, "Percent lifetime remaining"),
    (169, "Remaining life"),
    (177, "Wear leveling count"),
)


def life_left_from_attributes(attrs: dict[int, AtaAttribute]) -> tuple[int, int] | None:
    """(percent left, attribute id). Only trusted when the normalized value looks like
    a percentage (1..100) and has never been above 100."""
    for aid, _name in LIFE_LEFT_ATTRS:
        a = attrs.get(aid)
        if a and 0 < a.value <= 100 and a.worst <= 100:
            return a.value, aid
    return None


def host_writes_from_attributes(attrs: dict[int, AtaAttribute], model: str) -> tuple[int, str] | None:
    """Bytes written by the host, only where the unit of the vendor counter is known
    for that maker. Unknown units return None instead of a guess."""
    m = model.upper()
    a241, a246 = attrs.get(241), attrs.get(246)
    if a246 and ("CRUCIAL" in m or "MICRON" in m or m.startswith("CT")):
        return a246.raw * SECTOR, "attribute 246 (sectors)"
    if a241 is None:
        return None
    if "SAMSUNG" in m:
        return a241.raw * SECTOR, "attribute 241 (sectors)"
    if m.startswith("INTEL"):
        return a241.raw * 32 * 1024**2, "attribute 241 (32 MiB units)"
    if "KINGSTON" in m:
        return a241.raw * 1024**3, "attribute 241 (GiB)"
    return None
