"""Temperatures of the drives and the memory modules.

Only temperatures the hardware itself reports are shown. Nothing is estimated.

Drives report their own temperature in the NVMe health log, the ATA Device
Statistics log or SMART attribute 194/190. Memory modules are different:
Windows has no built-in way to read them. A module's sensor (on DDR4 a
thermal sensor on the module, on DDR5 the SPD hub) sits on the SMBus, which
only a kernel driver can reach, and many laptop modules have no sensor at all.
TrilogyCH ships no kernel driver, so it reads memory temperatures only when
LibreHardwareMonitor is running and publishing its sensors over WMI.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from trilogych import log, smart

GOOD, CAUTION, BAD, UNKNOWN = "good", "caution", "bad", "unknown"


# -- drives -------------------------------------------------------------------------------------

@dataclass
class DriveTemp:
    number: int
    title: str
    kind: str
    current: int | None = None
    source: str = ""
    sensors: list[tuple[str, int]] = field(default_factory=list)
    highest: int | None = None           # highest since manufacture (ATA Device Statistics)
    lowest: int | None = None
    warn: int | None = None
    crit: int | None = None
    limit_source: str = ""
    minutes_over_warn: int | None = None
    minutes_over_crit: int | None = None
    level: str = UNKNOWN
    note: str = ""


def limits(d) -> tuple[int, int, str]:
    """(caution, bad, where the limits come from) in C."""
    if d.nvme_id and d.nvme_id.warning_temp_c:
        warn = d.nvme_id.warning_temp_c
        crit = d.nvme_id.critical_temp_c or warn + 5
        return warn, crit, "limits set by the drive itself"
    if d.stats and d.stats.spec_max_temperature_c and 40 <= d.stats.spec_max_temperature_c <= 100:
        m = d.stats.spec_max_temperature_c
        return m - 5, m, "the drive's own maximum operating temperature"
    if d.media == "HDD":
        return 55, 65, "typical for hard disks, most are rated up to 60 °C"
    return 70, 80, "typical for SSDs, most are rated up to 70 °C"


def level_for(t: int | None, warn: int, crit: int) -> str:
    if t is None:
        return UNKNOWN
    if t >= crit:
        return BAD
    if t >= warn:
        return CAUTION
    return GOOD


def drive_temp(d) -> DriveTemp:
    t = DriveTemp(number=d.number, title=d.title, kind=d.kind)
    cur = d.temperature()
    if cur:
        t.current, t.source = cur
    if d.nvme:
        # sensor 1..8 of the NVMe health log; the composite above is the one the drive judges itself by
        t.sensors = [(f"Sensor {i + 1}", c) for i, c in enumerate(d.nvme.sensors_c)]
        t.minutes_over_warn = d.nvme.warning_temp_minutes
        t.minutes_over_crit = d.nvme.critical_temp_minutes
    if d.stats:
        t.highest, t.lowest = d.stats.max_temperature_c, d.stats.min_temperature_c
        if d.stats.over_temp_minutes is not None:
            t.minutes_over_crit = d.stats.over_temp_minutes
    t.warn, t.crit, t.limit_source = limits(d)
    t.level = level_for(t.current, t.warn, t.crit)
    if t.current is None:
        if d.access_denied:
            t.note = "Needs administrator rights."
        elif d.problems:
            t.note = d.problems[-1]
        else:
            t.note = "This drive doesn't report a temperature."
    return t


def refresh_drive(d, disk) -> bool:
    """Re-read only what holds the temperature, for the live view. False if nothing could be read."""
    from trilogych.winstorage import AccessDenied

    try:
        if d.nvme:
            raw = disk.nvme_health()
            if raw:
                d.nvme = smart.parse_nvme_health(raw)
                return True
        elif d.attributes:
            data = disk.ata_smart()
            if data:
                d.attributes = smart.parse_ata_attributes(data, disk.ata_thresholds())
                stats = disk.ata_device_stats()
                if stats:
                    d.stats = smart.parse_device_stats(stats)
                return True
    except (AccessDenied, OSError, ValueError) as e:
        log.get().info("temperature of disk %d: %s", d.number, e)
    return False


# -- memory -------------------------------------------------------------------------------------

# JEDEC DDR4/DDR5: the normal operating range ends at 85 °C (above it the RAM must refresh twice as
# often), the extended range at 95 °C.
RAM_WARN, RAM_CRIT = 85, 95
RAM_LIMIT_SOURCE = "JEDEC memory standard, normal range up to 85 °C, extended up to 95 °C"


@dataclass
class RamSensor:
    name: str
    current: float
    highest: float | None = None     # highest since LibreHardwareMonitor started


@dataclass
class RamTemps:
    sensors: list[RamSensor] = field(default_factory=list)
    source: str = ""
    lhm_running: bool = False
    note: str = ""

    @property
    def level(self) -> str:
        if not self.sensors:
            return UNKNOWN
        return level_for(round(max(s.current for s in self.sensors)), RAM_WARN, RAM_CRIT)

    @property
    def hottest(self) -> RamSensor | None:
        return max(self.sensors, key=lambda s: s.current) if self.sensors else None


NOT_READABLE = ("Windows has no built-in way to read the temperature of memory modules. The sensor sits on a "
                "bus that only a kernel driver can reach, and many laptop modules have no sensor at all. "
                "TrilogyCH installs no driver. If your modules have a sensor, run LibreHardwareMonitor "
                "(free, open source) next to TrilogyCH and the temperatures show up here.")
NO_SENSOR = ("LibreHardwareMonitor is running but reports no memory temperature, so these modules most "
             "likely have no sensor it can read.")


def _float(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None   # drop NaN


def _is_memory(sensor: dict, hardware: dict[str, dict]) -> bool:
    ident = str(sensor.get("Identifier") or "").lower()
    parent = str(sensor.get("Parent") or "")
    hw = hardware.get(parent) or {}
    hw_type = str(hw.get("HardwareType") or "").lower()
    if hw_type == "memory" or ident.startswith("/memory/") or ident.startswith("/ram/"):
        return True
    return "dimm" in ident or "dimm" in str(hw.get("Identifier") or "").lower()


def parse_lhm(data: dict | None) -> RamTemps:
    """data = {"Running": bool, "Sensors": [...], "Hardware": [...]} from LHM_PS."""
    r = RamTemps()
    if not isinstance(data, dict) or not data.get("Running"):
        r.note = NOT_READABLE
        return r
    r.lhm_running = True
    r.source = "LibreHardwareMonitor"
    sensors = data.get("Sensors") or []
    hardware_list = data.get("Hardware") or []
    if isinstance(sensors, dict):
        sensors = [sensors]
    if isinstance(hardware_list, dict):
        hardware_list = [hardware_list]
    hardware = {str(h.get("Identifier") or ""): h for h in hardware_list if isinstance(h, dict)}
    for s in sensors:
        if not isinstance(s, dict) or str(s.get("SensorType") or "") != "Temperature":
            continue
        if not _is_memory(s, hardware):
            continue
        value = _float(s.get("Value"))
        if value is None or not -20 <= value <= 125:
            continue
        hw = hardware.get(str(s.get("Parent") or "")) or {}
        name = str(s.get("Name") or "").strip()
        hw_name = str(hw.get("Name") or "").strip()
        if hw_name and (not name or name.lower() in ("temperature", "dimm temperature")):
            name = hw_name
        highest = _float(s.get("Max"))
        r.sensors.append(RamSensor(name or "Module", value,
                                   highest if highest is not None and -20 <= highest <= 125 else None))
    r.sensors.sort(key=lambda x: x.name)
    if not r.sensors:
        r.note = NO_SENSOR
    return r


LHM_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$ns = 'root/LibreHardwareMonitor'
$out = [ordered]@{ Running = $false; Sensors = @(); Hardware = @() }
$s = Get-CimInstance -Namespace $ns -ClassName Sensor -Filter "SensorType='Temperature'" -ErrorAction SilentlyContinue
if ($?) {
    $out.Running = $true
    $out.Sensors = @($s | Select-Object Name, Identifier, Parent, SensorType, Value, Max)
    $out.Hardware = @(Get-CimInstance -Namespace $ns -ClassName Hardware |
        Select-Object Name, Identifier, HardwareType)
}
$out | ConvertTo-Json -Depth 4 -Compress
"""


def read_ram_windows() -> RamTemps:
    import json

    from trilogych.winstorage import run_ps
    try:
        text = run_ps(LHM_PS, timeout=20)
        return parse_lhm(json.loads(text) if text.strip() else None)
    except Exception as e:   # PowerShell missing, timed out, bad JSON
        log.get().info("memory temperature: %s", e)
        return parse_lhm(None)
