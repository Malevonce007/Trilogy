"""How long an SSD's flash should last at a given pace of writing.

The only honest input is the drive's own wear counter ("percentage used"),
which the drive keeps against the endurance its maker rated it for. Combined
with how much has been written so far, it tells how much writing is left.
Dividing that by a daily pace gives years.

The counter is a whole number, so a drive that says 3% has really used
somewhere around 2.5% to 4%. Every result here is a range that carries that
uncertainty, and an open range when the drive still says 0%.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from trilogych.util import format_bytes

YEAR_DAYS = 365.25
ASSUMED_HOURS_PER_DAY = 8.0
CAP_YEARS = 50.0

# Writes per day for the "what if" lines. Decimal GB, the unit makers use for TBW.
SCENARIOS = (
    ("Light", "browsing, office work, streaming", 10),
    ("Normal", "study or work plus regular app and game updates", 25),
    ("Heavy", "installing big games often, video editing, large downloads", 75),
)


@dataclass
class Estimate:
    ok: bool
    headline: str
    confidence: str = ""
    years_low: float | None = None
    years_high: float | None = None       # None = no upper bound
    remaining_low: float | None = None    # bytes of writing left
    remaining_high: float | None = None   # None = no upper bound
    pace_text: str = ""
    basis: list[str] = field(default_factory=list)
    scenarios: list[tuple[str, str, int, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def usage_bounds(used: int) -> tuple[float, float]:
    """The counter is an integer; makers round or truncate. Cover both."""
    return max(used - 0.5, 0.0), used + 1.0


def remaining_bytes(written: float, u: float) -> float:
    """Writing left if `written` bytes used up u% of the rated life."""
    if u <= 0:
        return math.inf
    return max(written * (100.0 - u) / u, 0.0)


def fmt_years(y: float) -> str:
    if y < 1 / 12:
        return "less than a month"
    if y < 1:
        months = max(1, round(y * 12))
        return f"{months} month" + ("s" if months != 1 else "")
    if y < 3:
        v = round(y, 1)
        return f"{v:g} year" + ("" if v == 1 else "s")
    return f"{round(y)} years"


def fmt_range(lo: float | None, hi: float | None) -> str:
    if lo is None:
        return "unknown"
    if lo >= CAP_YEARS:
        return f"more than {CAP_YEARS:.0f} years"
    if hi is None or math.isinf(hi):
        return f"at least {fmt_years(lo)}"
    if hi >= CAP_YEARS:
        a = fmt_years(lo)
        return f"{a[:-6] if a.endswith(' years') else a} to {CAP_YEARS:.0f}+ years"
    a, b = fmt_years(lo), fmt_years(hi)
    if a == b:
        return f"about {a}"
    # "4 years to 6 years" -> "4 to 6 years"
    if a.endswith(" years") and b.endswith(" years"):
        a = a[:-6]
    elif a.endswith(" months") and b.endswith(" months"):
        a = a[:-7]
    return f"{a} to {b}"


def _years(remaining: float | None, per_day: float) -> float | None:
    if remaining is None or math.isinf(remaining):
        return None
    if per_day <= 0:
        return math.inf
    return remaining / per_day / YEAR_DAYS


def estimate(*, is_ssd: bool, used: int | None, written: int | None, hours: int | None,
             pace=None, tbw: float | None = None, used_source: str = "", written_source: str = "") -> Estimate:
    """pace: history.Pace or None. tbw: rated endurance in TB (10^12 bytes), if the user entered it."""
    if not is_ssd:
        return Estimate(False, "Hard disks don't keep a wear counter, so their remaining years can't be "
                               "calculated. Watch the error counters instead.")

    basis: list[str] = []
    notes: list[str] = []
    rated = tbw * 1e12 if tbw and tbw > 0 else None

    if used is not None:
        u_lo, u_hi = usage_bounds(used)
        basis.append(f"Wear: the drive reports {used}% of its rated life used ({used_source}).")
        if used >= 100:
            notes.append("The drive has reached the endurance its maker rated it for. Many drives keep "
                         "working past this point, but they are out of their rating and can fail at any "
                         "time. Keep backups and plan a replacement.")
            return Estimate(True, "Rated life used up", "From the drive's own counter",
                            0.0, 0.0, 0.0, 0.0, basis=basis, notes=notes)
        if used <= 2:
            notes.append("The drive has used very little of its life, and the counter only moves in 1% "
                         "steps, so the upper end of the range is wide.")
    elif rated and written is not None:
        u_lo = u_hi = min(written / rated * 100.0, 100.0)
        basis.append(f"Wear: {format_bytes(written, si=True)} written out of the {tbw:g} TBW you entered "
                     f"({u_lo:.1f}% used).")
    else:
        why = ("This drive doesn't report a wear counter." if written is None else
               "This drive doesn't report a wear counter. Enter its TBW rating (from the maker's spec "
               "sheet) to get an estimate.")
        return Estimate(False, why)

    rem_lo = rem_hi = None
    if written is not None:
        rem_lo, rem_hi = remaining_bytes(written, u_hi), remaining_bytes(written, u_lo)
        basis.append(f"Written so far: {format_bytes(written, si=True)} ({written_source or 'from the drive'}).")
        if rem_hi is not None and not math.isinf(rem_hi):
            basis.append(f"Writing left before the rated limit: about {format_bytes(rem_lo, si=True)} to "
                         f"{format_bytes(rem_hi, si=True)}.")
        else:
            basis.append(f"Writing left before the rated limit: at least {format_bytes(rem_lo, si=True)}.")

    # pace
    lo = hi = None
    confidence = ""
    pace_text = ""
    measured_bpd = pace.bytes_per_day if pace and pace.bytes_per_day is not None else None
    measured_hpd = pace.hours_per_day if pace and pace.hours_per_day else None
    if measured_bpd is not None and written is not None:
        lo, hi = _years(rem_lo, measured_bpd), _years(rem_hi, measured_bpd)
        pace_text = (f"Your pace, measured by TrilogyCH over {pace.days:.0f} days: "
                     f"{format_bytes(measured_bpd, si=True)} written per day.")
        confidence = "Measured pace" if pace.days >= 14 else "Measured over a short time"
    elif written is not None and hours:
        hpd = measured_hpd or ASSUMED_HOURS_PER_DAY
        bpd = written / hours * hpd
        lo, hi = _years(rem_lo, bpd), _years(rem_hi, bpd)
        how = (f"{hpd:.1f} hours a day, as measured" if measured_hpd else
               f"{ASSUMED_HOURS_PER_DAY:.0f} hours of use a day")
        pace_text = (f"Your pace so far: {format_bytes(written / hours, si=True)} per hour the drive was on "
                     f"(over {hours:,} hours). At {how} that is about {format_bytes(bpd, si=True)} a day.")
        confidence = "Rough: daily use assumed" if not measured_hpd else "Rough"
        notes.append("Open TrilogyCH again over the next days; it saves each reading and will switch to "
                     "your real daily pace once it has a few days of data.")
    elif hours:
        hpd = measured_hpd or ASSUMED_HOURS_PER_DAY
        h_lo = hours * (100 - u_hi) / u_hi if u_hi > 0 else math.inf
        h_hi = hours * (100 - u_lo) / u_lo if u_lo > 0 else math.inf
        lo = h_lo / hpd / YEAR_DAYS
        hi = None if math.isinf(h_hi) else h_hi / hpd / YEAR_DAYS
        pace_text = (f"This drive doesn't report how much has been written, so the pace comes from "
                     f"power-on time ({hours:,} hours) at {hpd:.0f} hours a day.")
        confidence = "Rough: daily use assumed"

    scenarios = []
    if rem_lo is not None:
        for name, desc, gb in SCENARIOS:
            per_day = gb * 1e9
            scenarios.append((name, desc, gb, fmt_range(_years(rem_lo, per_day) or 0.0,
                                                        _years(rem_hi, per_day))))

    if rated and used is not None and written is not None:
        left = max(rated - written, 0)
        notes.append(f"By the {tbw:g} TBW you entered, {format_bytes(left, si=True)} of writing is left "
                     f"under the maker's warranty rating. The drive's own counter above is usually the "
                     f"better guide; the rating is often conservative.")

    if lo is None:
        headline = "Pace unknown"
        confidence = confidence or "No pace yet"
    elif measured_bpd == 0 or (lo is not None and math.isinf(lo)):
        headline = "Hardly written to: wear won't be what ends this drive"
    else:
        headline = fmt_range(lo, hi) + " at your current pace"

    return Estimate(True, headline, confidence, lo, hi, rem_lo, rem_hi, pace_text, basis, scenarios, notes)
