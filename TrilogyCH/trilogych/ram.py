"""What Windows knows about the installed RAM and the errors it has logged.

RAM has no wear counter, so there is no "years left" figure. Its health is
judged from errors: ones the memory controller corrected or caught (only on
machines with ECC memory), the result of Windows Memory Diagnostic, and
crashes whose codes often point at memory.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from trilogych.util import format_bytes

GOOD, INFO, CAUTION, BAD, UNKNOWN = "Good", "Info", "Caution", "Bad", "Unknown"
ORDER = {INFO: 0, GOOD: 0, UNKNOWN: 1, CAUTION: 2, BAD: 3}
WINDOW_DAYS = 90

SMBIOS_TYPES = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 27: "LPDDR", 28: "LPDDR2", 29: "LPDDR3",
                30: "LPDDR4", 34: "DDR5", 35: "LPDDR5"}
FORM_FACTORS = {8: "DIMM", 12: "SO-DIMM", 13: "SO-DIMM"}
# Win32_PhysicalMemoryArray.MemoryErrorCorrection
ECC_TYPES = {3: False, 4: True, 5: True, 6: True, 7: True}

# Stop codes that are often (not always) caused by faulty RAM
MEMORY_STOP_CODES = {
    0x1A: "MEMORY_MANAGEMENT",
    0x4E: "PFN_LIST_CORRUPT",
    0x50: "PAGE_FAULT_IN_NONPAGED_AREA",
    0x124: "WHEA_UNCORRECTABLE_ERROR",
    0x12B: "FAULTY_HARDWARE_CORRUPTED_PAGE",
}

MEMDIAG_PASS_IDS = {1101, 1201}
MEMDIAG_FAIL_IDS = {1102, 1202}


@dataclass
class Module:
    slot: str
    size: int
    type: str
    rated_speed: int | None
    speed: int | None          # configured / running speed
    maker: str
    part: str
    form: str
    ecc: bool


@dataclass
class Event:
    id: int
    level: int                 # 1 critical, 2 error, 3 warning, 4 information
    time: float
    message: str


@dataclass
class RamInfo:
    modules: list[Module] = field(default_factory=list)
    usable: int | None = None
    slots: int | None = None
    ecc: bool | None = None
    whea: list[Event] = field(default_factory=list)
    memdiag: list[Event] = field(default_factory=list)
    unexpected_restarts: list[Event] = field(default_factory=list)   # Kernel-Power 41
    bugchecks: list[Event] = field(default_factory=list)             # BugCheck 1001
    problems: list[str] = field(default_factory=list)

    @property
    def installed(self) -> int:
        return sum(m.size for m in self.modules)


@dataclass
class Finding:
    level: str
    title: str
    text: str


@dataclass
class RamAssessment:
    verdict: str
    headline: str
    findings: list[Finding]
    tested: bool


def _int(v) -> int | None:
    try:
        return None if v is None or isinstance(v, bool) else int(v)
    except (TypeError, ValueError):
        return None


def _clean(s) -> str:
    s = str(s or "").strip()
    return "" if s.lower() in ("unknown", "undefined", "none", "0000", "00000000") else s


def parse_modules(rows: list[dict]) -> list[Module]:
    out = []
    for r in rows:
        size = _int(r.get("Capacity")) or 0
        if not size:
            continue
        kind = SMBIOS_TYPES.get(_int(r.get("SMBIOSMemoryType")) or 0) or \
            SMBIOS_TYPES.get(_int(r.get("MemoryType")) or 0) or "Unknown"
        dw, tw = _int(r.get("DataWidth")), _int(r.get("TotalWidth"))
        slot = _clean(r.get("DeviceLocator")) or _clean(r.get("BankLabel")) or f"Slot {len(out) + 1}"
        out.append(Module(slot=slot, size=size, type=kind,
                          rated_speed=_int(r.get("Speed")) or None,
                          speed=_int(r.get("ConfiguredClockSpeed")) or None,
                          maker=_clean(r.get("Manufacturer")), part=_clean(r.get("PartNumber")),
                          form=FORM_FACTORS.get(_int(r.get("FormFactor")) or 0, ""),
                          ecc=bool(dw and tw and tw > dw)))
    return out


def parse_events(rows: list[dict]) -> list[Event]:
    out = []
    for r in rows:
        eid, t = _int(r.get("Id")), _int(r.get("Time"))
        if eid is None or t is None:
            continue
        out.append(Event(eid, _int(r.get("Level")) or 4, float(t), str(r.get("Message") or "").strip()))
    return sorted(out, key=lambda e: e.time, reverse=True)


def is_memory_whea(e: Event) -> bool:
    # 47 = corrected memory error; other WHEA events name the component in the message
    return e.id == 47 or bool(re.search(r"\bmemory\b|\bmemori\b|\bspeicher\b", e.message, re.I))


def stop_code(e: Event) -> int | None:
    m = re.search(r"0x([0-9a-fA-F]{8})\b", e.message)
    return int(m.group(1), 16) if m else None


def _when(t: float) -> str:
    return time.strftime("%d %b %Y", time.localtime(t))


def memdiag_result(info: RamInfo) -> tuple[bool, Event] | None:
    """(errors found, event) for the last Windows Memory Diagnostic run."""
    for e in info.memdiag:
        if e.id in MEMDIAG_FAIL_IDS or (e.id not in MEMDIAG_PASS_IDS and e.level in (1, 2, 3)):
            return True, e
        if e.id in MEMDIAG_PASS_IDS or e.level == 4:
            return False, e
    return None


def assess(info: RamInfo, now: float | None = None) -> RamAssessment:
    now = now or time.time()
    f: list[Finding] = []
    add = lambda level, title, text: f.append(Finding(level, title, text))  # noqa: E731

    diag = memdiag_result(info)
    tested = diag is not None
    if diag:
        failed, e = diag
        if failed:
            add(BAD, "Memory test found errors",
                f"Windows Memory Diagnostic found hardware errors on {_when(e.time)}. Faulty RAM corrupts "
                "files and causes crashes. Test one module at a time to find the bad one, then replace it.")
        else:
            add(GOOD, "Memory test passed", f"Windows Memory Diagnostic found no errors on {_when(e.time)}.")

    mem_whea = [e for e in info.whea if is_memory_whea(e)]
    fatal = [e for e in mem_whea if e.level in (1, 2)]
    corrected = [e for e in mem_whea if e.level not in (1, 2)]
    if fatal:
        add(BAD, "Uncorrectable memory errors",
            f"Windows logged {len(fatal)} memory error(s) that could not be corrected in the last "
            f"{WINDOW_DAYS} days, the latest on {_when(fatal[0].time)}.")
    if corrected:
        add(CAUTION, "Corrected memory errors",
            f"The memory controller fixed {len(corrected)} error(s) in the last {WINDOW_DAYS} days "
            f"(latest {_when(corrected[0].time)}). ECC caught them, but a module that keeps producing them "
            "is wearing out.")

    mem_bsod = [(e, stop_code(e)) for e in info.bugchecks]
    mem_bsod = [(e, c) for e, c in mem_bsod if c in MEMORY_STOP_CODES]
    if mem_bsod:
        names = sorted({MEMORY_STOP_CODES[c] for _, c in mem_bsod})
        level = CAUTION if len(mem_bsod) >= 2 or not tested else INFO
        add(level, "Crashes that often point at RAM",
            f"{len(mem_bsod)} blue screen(s) in the last {WINDOW_DAYS} days with codes often caused by "
            f"faulty memory ({', '.join(names)}). Drivers can cause them too; a memory test tells the "
            "difference.")
    other_bsod = len(info.bugchecks) - len(mem_bsod)
    if other_bsod:
        add(INFO, "Other crashes", f"{other_bsod} other blue screen(s) in the last {WINDOW_DAYS} days.")
    if info.unexpected_restarts:
        add(INFO, "Unexpected restarts",
            f"Windows didn't shut down cleanly {len(info.unexpected_restarts)} time(s) in the last "
            f"{WINDOW_DAYS} days (power loss, freezes, holding the power button). Not a RAM sign by itself.")

    slow = [m for m in info.modules if m.rated_speed and m.speed and m.speed < m.rated_speed]
    if slow:
        m = slow[0]
        add(INFO, "Running below rated speed",
            f"{m.slot} is rated {m.rated_speed} MT/s and runs at {m.speed} MT/s. That is often a limit of "
            "the laptop or of mixing modules, not a fault.")
    if len({m.size for m in info.modules}) > 1 or len({m.part for m in info.modules if m.part}) > 1:
        add(INFO, "Mixed modules", "The modules differ in size or model. That works, but can limit speed "
                                   "or dual-channel mode.")

    ecc = info.ecc if info.ecc is not None else any(m.ecc for m in info.modules) if info.modules else None
    if ecc is False:
        add(INFO, "No ECC",
            "This RAM has no error correction (normal for laptops), so Windows can't see or log memory "
            "errors as they happen. Bad RAM shows up as crashes or damaged files; only a memory test finds it.")

    worst = max((x.level for x in f), key=lambda lvl: ORDER[lvl], default=GOOD)
    if worst == BAD:
        verdict, headline = BAD, "Errors found. Back up your files and test or replace the RAM."
    elif worst == CAUTION:
        verdict, headline = CAUTION, "Some warning signs. Run Windows Memory Diagnostic to check."
    elif tested:
        verdict, headline = GOOD, "No memory errors found."
    else:
        verdict, headline = GOOD, ("No memory errors logged. For a real check, run Windows Memory "
                                   "Diagnostic once.")
    f.sort(key=lambda x: -ORDER[x.level])
    return RamAssessment(verdict, headline, f, tested)


def describe(info: RamInfo) -> list[tuple[str, str]]:
    """(label, value) rows for the summary."""
    rows = [("Installed", format_bytes(info.installed) if info.modules else "-")]
    if info.usable:
        rows.append(("Usable by Windows", format_bytes(info.usable)))
    types = sorted({m.type for m in info.modules if m.type != "Unknown"})
    rows.append(("Type", ", ".join(types) or "-"))
    sp = [m for m in info.modules if m.speed or m.rated_speed]
    if sp:
        m = sp[0]
        txt = f"{m.speed or m.rated_speed} MT/s"
        if m.rated_speed and m.speed and m.speed != m.rated_speed:
            txt += f" (rated {m.rated_speed})"
        rows.append(("Speed", txt))
    used = len(info.modules)
    rows.append(("Modules", f"{used} of {info.slots} slots" if info.slots and info.slots >= used else str(used)))
    return rows


RAM_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$since = (Get-Date).AddDays(-%(days)d)
$epoch = [datetime]'1970-01-01'
function Ev($f, $max) {
  @(Get-WinEvent -FilterHashtable $f -MaxEvents $max | ForEach-Object {
    [pscustomobject]@{ Id = $_.Id; Level = [int]$_.Level;
      Time = [int64](($_.TimeCreated.ToUniversalTime() - $epoch).TotalSeconds);
      Message = (($_.Message -split "`n" | Select-Object -First 12) -join "`n") } })
}
$mods = @(Get-CimInstance Win32_PhysicalMemory | Select-Object DeviceLocator, BankLabel, Capacity, Speed,
  ConfiguredClockSpeed, Manufacturer, PartNumber, SMBIOSMemoryType, MemoryType, FormFactor, DataWidth, TotalWidth)
$arr = @(Get-CimInstance Win32_PhysicalMemoryArray | Where-Object { $_.Use -eq 3 -or $_.Use -eq $null })
$cs = Get-CimInstance Win32_ComputerSystem
$r = [pscustomobject]@{
  Modules = $mods
  Slots = ($arr | Measure-Object -Property MemoryDevices -Sum).Sum
  Ecc = @($arr | ForEach-Object { $_.MemoryErrorCorrection })
  Usable = $cs.TotalPhysicalMemory
  Whea = Ev @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WHEA-Logger'; StartTime = $since } 300
  MemDiag = Ev @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-MemoryDiagnostics-Results' } 5
  Restarts = Ev @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-Power'; Id = 41; StartTime = $since } 300
  BugChecks = Ev @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WER-SystemErrorReporting'; Id = 1001; StartTime = $since } 100
}
ConvertTo-Json -InputObject $r -Depth 4 -Compress
""" % {"days": WINDOW_DAYS}


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def from_json(data: dict) -> RamInfo:
    info = RamInfo()
    info.modules = parse_modules([x for x in _as_list(data.get("Modules")) if isinstance(x, dict)])
    info.usable = _int(data.get("Usable"))
    info.slots = _int(data.get("Slots")) or None
    ecc = [ECC_TYPES.get(_int(x) or 0) for x in _as_list(data.get("Ecc"))]
    ecc = [x for x in ecc if x is not None]
    info.ecc = any(ecc) if ecc else None
    for key, attr in (("Whea", "whea"), ("MemDiag", "memdiag"), ("Restarts", "unexpected_restarts"),
                      ("BugChecks", "bugchecks")):
        setattr(info, attr, parse_events([x for x in _as_list(data.get(key)) if isinstance(x, dict)]))
    return info


def read_windows() -> RamInfo:
    import json

    from trilogych.winstorage import run_ps
    text = run_ps(RAM_PS, timeout=120)
    start = text.find("{")
    if start < 0:
        info = RamInfo()
        info.problems.append("Windows didn't return any memory information.")
        return info
    return from_json(json.loads(text[start:]))
