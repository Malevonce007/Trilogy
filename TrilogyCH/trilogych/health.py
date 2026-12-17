"""Turn a drive's readings into a verdict a person can act on.

Every finding names the value it comes from. There is no made-up "health
percentage": the big number in the app is the drive's own life-left counter,
and the verdict is the worst of the findings below.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from trilogych import temps
from trilogych.drives import HDD, Drive
from trilogych.util import format_bytes

GOOD, INFO, CAUTION, BAD, UNKNOWN = "Good", "Info", "Caution", "Bad", "Unknown"
ORDER = {INFO: 0, GOOD: 0, UNKNOWN: 1, CAUTION: 2, BAD: 3}

VERDICT_TEXT = {
    GOOD: "No problems found.",
    CAUTION: "Something needs watching. Back up anything important.",
    BAD: "This drive shows signs of failing. Copy your files somewhere else now.",
    UNKNOWN: "Not enough data to judge this drive.",
}


@dataclass
class Finding:
    level: str
    title: str
    text: str


@dataclass
class Assessment:
    verdict: str
    life_left: int | None            # percent, from the drive's own counter
    life_source: str = ""
    findings: list[Finding] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return VERDICT_TEXT.get(self.verdict, "")


def assess(d: Drive) -> Assessment:
    f: list[Finding] = []
    add = lambda level, title, text: f.append(Finding(level, title, text))  # noqa: E731

    used = d.percentage_used()
    life_left = max(0, 100 - used[0]) if used else None

    # -- NVMe ------------------------------------------------------------------------------
    n = d.nvme
    if n:
        for bit_text in n.warnings():
            level = CAUTION if "temperature" in bit_text else BAD
            add(level, "Drive warning", f"The drive itself reports that {bit_text}.")
        if n.spare_threshold and n.available_spare <= n.spare_threshold:
            add(BAD, "Spare space used up",
                f"Available spare is {n.available_spare}% (the drive's limit is {n.spare_threshold}%). "
                "The drive is running out of reserve cells to replace worn ones.")
        elif n.available_spare < 100:
            add(INFO, "Spare space", f"{n.available_spare}% of the reserve cells are still available "
                                     f"(limit {n.spare_threshold}%).")
        if n.media_errors:
            add(CAUTION, "Data integrity errors",
                f"The drive has met {n.media_errors:,} errors it could not correct (Media and Data "
                "Integrity Errors). Some data may already be damaged. Back up and keep an eye on this number.")
        if n.critical_temp_minutes:
            add(CAUTION, "Ran critically hot",
                f"The drive has spent {n.critical_temp_minutes:,} minutes above its critical temperature.")
        if n.unsafe_shutdowns:
            add(INFO, "Unsafe shutdowns",
                f"Power was cut {n.unsafe_shutdowns:,} times without a proper shutdown (battery running "
                "flat, holding the power button). That alone isn't damage, but it risks open files.")

    # -- ATA SMART ------------------------------------------------------------------------
    a = d.attributes
    if d.smart_passed is False:
        add(BAD, "SMART check failed",
            "The drive's own overall SMART check says it has passed a failure threshold.")
    for attr in a.values():
        if attr.failing():
            add(BAD if attr.prefail else CAUTION, f"{attr.name} below threshold",
                f"Attribute {attr.id} is at {attr.value}, at or below the maker's limit of {attr.threshold}.")
        elif attr.failed_in_past():
            add(CAUTION, f"{attr.name} fell below threshold before",
                f"Attribute {attr.id}'s worst value was {attr.worst}, at or below the limit of {attr.threshold}.")

    def raw(aid: int) -> int:
        x = a.get(aid)
        return (x.raw & 0xFFFFFFFF) if x else 0

    hdd = d.media == HDD
    if raw(5):
        add(CAUTION, "Reallocated sectors" if hdd else "Retired blocks",
            f"{raw(5):,} {'sectors were' if hdd else 'blocks were'} found bad and replaced with spares "
            "(attribute 5). "
            + ("On a hard disk any non-zero count is linked to higher failure risk; check whether it grows."
               if hdd else "A few can be normal on an SSD; a growing count is a warning sign."))
    if raw(197):
        add(CAUTION, "Pending sectors",
            f"{raw(197):,} sectors couldn't be read and are waiting to be remapped (attribute 197). "
            "Files on them may be unreadable.")
    if raw(198):
        add(CAUTION, "Uncorrectable sectors",
            f"{raw(198):,} sectors failed the drive's offline scan (attribute 198).")
    if raw(187):
        add(CAUTION, "Uncorrectable errors",
            f"{raw(187):,} read errors could not be fixed by error correction (attribute 187).")
    if raw(184):
        add(CAUTION, "End-to-end errors", f"Data was corrupted inside the drive {raw(184):,} times (attribute 184).")
    if hdd and raw(10):
        add(CAUTION, "Spin retries", f"The motor needed {raw(10):,} retries to spin up (attribute 10).")
    if raw(199):
        add(INFO, "Connection errors",
            f"{raw(199):,} transfer errors on the cable or connector (attribute 199). This points at the "
            "connection, not the drive itself.")

    # -- Windows' view ---------------------------------------------------------------------
    h = d.windows_health.lower()
    if h == "unhealthy":
        add(BAD, "Windows says unhealthy", "Windows Storage reports this drive as Unhealthy.")
    elif h == "warning":
        add(CAUTION, "Windows warning", "Windows Storage reports a warning for this drive.")
    r = d.reliability
    if r and not n and not a:
        unc = (r.read_errors_uncorrected or 0) + (r.write_errors_uncorrected or 0)
        if unc:
            add(CAUTION, "Uncorrected errors", f"Windows counted {unc:,} read/write errors that couldn't be "
                                                "corrected.")

    # -- wear --------------------------------------------------------------------------------
    if used:
        if used[0] >= 100:
            add(BAD, "Rated life used up",
                f"The drive reports {used[0]}% of its rated endurance used. It may keep working, "
                "but it is past what its maker designed it for.")
        elif used[0] >= 90:
            add(CAUTION, "Nearly worn out", f"The drive reports {used[0]}% of its rated endurance used.")
        elif used[0] >= 70:
            add(INFO, "Getting worn", f"The drive reports {used[0]}% of its rated endurance used.")

    # -- temperature ---------------------------------------------------------------------------
    t = d.temperature()
    if t:
        warn, crit, _src = temps.limits(d)
        if t[0] >= crit:
            add(CAUTION, "Very hot", f"{t[0]} °C right now (limit about {crit} °C). Check the cooling.")
        elif t[0] >= warn:
            add(CAUTION, "Running hot", f"{t[0]} °C right now (comfortable up to about {warn} °C).")

    if d.stats and d.stats.over_temp_minutes:
        add(CAUTION, "Ran too hot",
            f"The drive has spent {d.stats.over_temp_minutes:,} minutes above its maximum operating "
            "temperature (Device Statistics log).")

    if not d.has_health_data:
        verdict = UNKNOWN
    else:
        verdict = max((x.level for x in f), key=lambda lvl: ORDER[lvl], default=GOOD)
        if ORDER[verdict] < ORDER[CAUTION]:
            verdict = GOOD
    f.sort(key=lambda x: -ORDER[x.level])
    return Assessment(verdict, life_left, used[1] if used else "", f)


def describe_writes(d: Drive) -> str:
    w = d.bytes_written()
    return format_bytes(w[0], si=True) if w else "-"
