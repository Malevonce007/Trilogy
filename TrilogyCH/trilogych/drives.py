"""Gather what each drive reports into one Drive record.

collect() takes a reader (winstorage.WinReader on Windows, a fake in demo
mode and tests), so the logic here runs anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from trilogych import log, smart

SSD, HDD, UNKNOWN = "SSD", "HDD", "Unknown"


@dataclass
class Reliability:
    """Windows' own counters (MSFT_StorageReliabilityCounter). Needs admin."""
    wear: int | None = None
    temperature: int | None = None
    temperature_max: int | None = None
    power_on_hours: int | None = None
    read_errors_uncorrected: int | None = None
    write_errors_uncorrected: int | None = None
    read_errors_total: int | None = None
    write_errors_total: int | None = None
    start_stop: int | None = None
    load_unload: int | None = None


@dataclass
class Drive:
    number: int
    model: str = ""
    serial: str = ""
    firmware: str = ""
    size: int = 0
    bus: str = "Unknown"
    media: str = UNKNOWN
    letters: list[str] = field(default_factory=list)
    windows_health: str = ""            # Healthy / Warning / Unhealthy
    reliability: Reliability | None = None
    nvme: smart.NvmeHealth | None = None
    nvme_id: smart.NvmeIdentify | None = None
    ata_id: smart.AtaIdentify | None = None
    attributes: dict[int, smart.AtaAttribute] = field(default_factory=dict)
    smart_passed: bool | None = None    # ATA SMART RETURN STATUS
    stats: smart.DeviceStats | None = None
    problems: list[str] = field(default_factory=list)   # what couldn't be read, and why
    access_denied: bool = False

    @property
    def key(self) -> str:
        """Stable id for history and settings: serial if known, else model + size."""
        serial = "".join(self.serial.split())
        return serial or f"{self.model}|{self.size}"

    @property
    def is_ssd(self) -> bool:
        return self.media == SSD

    @property
    def kind(self) -> str:
        if self.media == SSD:
            return "NVMe SSD" if self.bus == "NVMe" or self.nvme else f"{self.bus} SSD".replace("Unknown ", "")
        if self.media == HDD:
            return "Hard disk"
        return f"{self.bus} drive".replace("Unknown ", "")

    @property
    def has_health_data(self) -> bool:
        return bool(self.nvme or self.attributes or self.stats or
                    (self.reliability and any(v is not None for v in vars(self.reliability).values())))

    @property
    def title(self) -> str:
        letters = ", ".join(f"{x}:" for x in self.letters)
        return f"Disk {self.number}  ·  {self.model or 'Unknown drive'}" + (f"  ({letters})" if letters else "")

    # -- values, best source first --------------------------------------------------------

    def power_on_hours(self) -> tuple[int, str] | None:
        if self.nvme:
            return self.nvme.power_on_hours, "NVMe health log"
        if self.stats and self.stats.power_on_hours is not None:
            return self.stats.power_on_hours, "Device Statistics log"
        a = self.attributes.get(9)
        if a:
            return a.raw & 0xFFFFFFFF, "SMART attribute 9"
        if self.reliability and self.reliability.power_on_hours:
            return self.reliability.power_on_hours, "Windows reliability counters"
        return None

    def temperature(self) -> tuple[int, str] | None:
        if self.nvme and self.nvme.temperature_c is not None:
            return self.nvme.temperature_c, "NVMe health log"
        if self.stats and self.stats.temperature_c is not None:
            return self.stats.temperature_c, "Device Statistics log"
        for aid in (194, 190):
            a = self.attributes.get(aid)
            if a and 0 < (a.raw & 0xFF) < 120:
                return a.raw & 0xFF, f"SMART attribute {aid}"
        if self.reliability and self.reliability.temperature:
            return self.reliability.temperature, "Windows reliability counters"
        return None

    def percentage_used(self) -> tuple[int, str] | None:
        """How much of its rated life the drive says it has used (0 = new, 100 = rated life reached)."""
        if self.nvme:
            return self.nvme.percentage_used, "NVMe health log, Percentage Used"
        if self.stats and self.stats.percentage_used is not None:
            return self.stats.percentage_used, "Device Statistics log, Percentage Used Endurance Indicator"
        left = smart.life_left_from_attributes(self.attributes) if self.is_ssd else None
        if left:
            value, aid = left
            return 100 - value, f"SMART attribute {aid}, {smart.ATA_NAMES.get(aid, '')}"
        if self.reliability and self.reliability.wear is not None and self.is_ssd and \
                (self.reliability.wear or self.bus == "NVMe"):
            return self.reliability.wear, "Windows reliability counters, Wear"
        return None

    def bytes_written(self) -> tuple[int, str] | None:
        if self.nvme:
            return self.nvme.data_written, "NVMe health log, Data Units Written"
        if self.stats and self.stats.sectors_written is not None:
            sector = self.ata_id.logical_sector if self.ata_id else smart.SECTOR
            return self.stats.sectors_written * sector, "Device Statistics log, Logical Sectors Written"
        r = smart.host_writes_from_attributes(self.attributes, self.model)
        if r:
            return r[0], f"SMART {r[1]}"
        return None

    def bytes_read(self) -> int | None:
        if self.nvme:
            return self.nvme.data_read
        if self.stats and self.stats.sectors_read is not None:
            return self.stats.sectors_read * (self.ata_id.logical_sector if self.ata_id else smart.SECTOR)
        return None


def _int(v) -> int | None:
    try:
        return None if v is None or isinstance(v, bool) else int(v)
    except (TypeError, ValueError):
        return None


def _reliability(raw) -> Reliability | None:
    if not isinstance(raw, dict):
        return None
    r = Reliability(wear=_int(raw.get("Wear")), temperature=_int(raw.get("Temperature")),
                    temperature_max=_int(raw.get("TemperatureMax")),
                    power_on_hours=_int(raw.get("PowerOnHours")),
                    read_errors_uncorrected=_int(raw.get("ReadErrorsUncorrected")),
                    write_errors_uncorrected=_int(raw.get("WriteErrorsUncorrected")),
                    read_errors_total=_int(raw.get("ReadErrorsTotal")),
                    write_errors_total=_int(raw.get("WriteErrorsTotal")),
                    start_stop=_int(raw.get("StartStopCycleCount")),
                    load_unload=_int(raw.get("LoadUnloadCycleCount")))
    # Windows reports 0 for temperatures it doesn't know
    if not r.temperature:
        r.temperature = None
    if not r.temperature_max:
        r.temperature_max = None
    return r


def _media(text: str) -> str:
    t = (text or "").upper()
    return SSD if t in ("SSD", "SCM") else HDD if t == "HDD" else UNKNOWN


def from_listing(rec: dict) -> Drive | None:
    n = _int(rec.get("Number"))
    if n is None or n < 0:
        return None
    letters = rec.get("Letters") or []
    if isinstance(letters, str):
        letters = [letters]
    return Drive(number=n, model=str(rec.get("Name") or "").strip(), serial=str(rec.get("Serial") or "").strip(),
                 firmware=str(rec.get("Firmware") or "").strip(), size=_int(rec.get("Size")) or 0,
                 bus=str(rec.get("Bus") or "Unknown"), media=_media(str(rec.get("Media") or "")),
                 letters=sorted(str(x).upper() for x in letters if x),
                 windows_health=str(rec.get("Health") or ""), reliability=_reliability(rec.get("Reliability")))


def read_one(d: Drive, disk) -> None:
    """Fill d from an open disk handle (winstorage.Disk or a fake)."""
    from trilogych.winstorage import AccessDenied

    try:
        desc = disk.descriptor()
    except AccessDenied:
        desc = None
    if desc:
        d.model = d.model or " ".join(x for x in (desc.get("vendor"), desc.get("product")) if x)
        d.serial = d.serial or desc.get("serial", "")
        d.firmware = d.firmware or desc.get("revision", "")
        if d.bus in ("", "Unknown"):
            d.bus = desc.get("bus", "Unknown")
    if d.media == UNKNOWN:
        try:
            penalty = disk.seek_penalty()
        except AccessDenied:
            penalty = None
        if penalty is not None:
            d.media = HDD if penalty else SSD

    if not getattr(disk, "full", True):
        d.access_denied = True
        d.problems.append("Windows only lets administrators read a drive's health data.")
        return

    try:
        if d.bus in ("NVMe", "RAID", "Unknown", "SCSI"):
            raw = disk.nvme_health()
            if raw:
                d.nvme = smart.parse_nvme_health(raw)
                d.media = SSD
                d.bus = "NVMe" if d.bus in ("Unknown", "SCSI") else d.bus
                ident = disk.nvme_identify()
                if ident:
                    try:
                        d.nvme_id = smart.parse_nvme_identify(ident)
                    except ValueError:
                        pass
        if not d.nvme and d.bus != "NVMe":
            ident = disk.ata_identify()
            if ident:
                d.ata_id = smart.parse_ata_identify(ident)
                if d.ata_id.rotation_rpm == 0:
                    d.media = SSD
                elif d.ata_id.rotation_rpm:
                    d.media = HDD
            data = disk.ata_smart()
            if data:
                d.attributes = smart.parse_ata_attributes(data, disk.ata_thresholds())
                d.smart_passed = disk.ata_status()
                stats = disk.ata_device_stats()
                if stats:
                    d.stats = smart.parse_device_stats(stats)
            elif d.ata_id and not d.ata_id.smart_enabled:
                d.problems.append("SMART is switched off on this drive, so it keeps no health record "
                                  "that Windows can read.")
    except AccessDenied:
        d.access_denied = True
        d.problems.append("Windows refused access to the drive's health data.")
    except (OSError, ValueError) as e:
        log.get().warning("disk %d: %s", d.number, e)
        d.problems.append(f"Reading health data failed: {e}")

    if not d.nvme and not d.attributes:
        if d.bus == "NVMe":
            d.problems.append("The NVMe health log could not be read. This happens with some vendor "
                              "NVMe drivers; Windows' built-in driver (stornvme) supports it.")
        elif d.bus == "RAID":
            d.problems.append("This drive sits behind a RAID / Intel RST (VMD) controller, which usually "
                              "hides the drive's own health data from Windows.")
        elif d.bus == "USB":
            d.problems.append("Most USB adapters don't pass a drive's health data through to Windows.")
        elif d.bus in ("Virtual", "Storage Spaces", "iSCSI"):
            d.problems.append("This is a virtual disk; it has no health data of its own.")
        else:
            d.problems.append("The drive didn't answer health queries over this connection.")


def collect(reader, admin: bool) -> list[Drive]:
    try:
        listing = reader.list_disks()
    except Exception:
        log.get().warning("disk listing failed", exc_info=True)
        listing = []
    drives = [d for d in (from_listing(r) for r in listing) if d]
    if not drives:
        drives = [Drive(number=n) for n in reader.probe_numbers()]
    for d in sorted(drives, key=lambda x: x.number):
        try:
            with reader.open(d.number) as disk:
                read_one(d, disk)
        except OSError as e:
            if getattr(e, "winerror", None) == 5 or getattr(e, "errno", None) == 5:
                d.access_denied = True
                d.problems.append("Windows only lets administrators read a drive's health data.")
            else:
                d.problems.append(f"Could not open the drive: {e}")
        if not admin and not d.access_denied and not d.has_health_data:
            d.access_denied = True
    return sorted(drives, key=lambda x: x.number)
