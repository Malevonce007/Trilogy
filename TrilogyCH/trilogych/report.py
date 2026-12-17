"""Plain-text report of everything TrilogyCH found, for saving or sharing."""

from __future__ import annotations

import time

from trilogych import APP_NAME, __version__, health, lifespan, ram, temps
from trilogych.util import format_bytes, format_hours


def drive_lines(d, a: health.Assessment, est: lifespan.Estimate | None) -> list[str]:
    out = [d.title, "-" * len(d.title)]
    out.append(f"Type: {d.kind}   Size: {format_bytes(d.size, si=True) if d.size else '-'}   "
               f"Serial: {d.serial or '-'}   Firmware: {d.firmware or '-'}")
    out.append(f"Verdict: {a.verdict}. {a.summary}")
    if a.life_left is not None:
        out.append(f"Life left: {a.life_left}% ({a.life_source})")
    for label, val in (("Power-on time", d.power_on_hours()), ("Temperature", d.temperature()),
                       ("Written", d.bytes_written())):
        if not val:
            continue
        v = val[0]
        text = format_hours(v) if label == "Power-on time" else f"{v} °C" if label == "Temperature" \
            else format_bytes(v, si=True)
        out.append(f"{label}: {text} ({val[1]})")
    for f in a.findings:
        out.append(f"[{f.level}] {f.title}: {f.text}")
    if est:
        out.append("Lifespan: " + est.headline + (f" ({est.confidence})" if est.confidence else ""))
        out += ["  " + x for x in est.basis]
        if est.pace_text:
            out.append("  " + est.pace_text)
        for name, desc, gb, rng in est.scenarios:
            out.append(f"  {name} use, {gb} GB a day ({desc}): {rng}")
        out += ["  " + x for x in est.notes]
    for p in d.problems:
        out.append("Note: " + p)
    if d.attributes:
        out.append("SMART attributes (ID, name, value, worst, threshold, raw):")
        for x in sorted(d.attributes.values(), key=lambda x: x.id):
            out.append(f"  {x.id:3d}  {x.name:<44} {x.value:3d} {x.worst:3d} "
                       f"{x.threshold if x.threshold is not None else '-':>3}  {x.raw}")
    if d.nvme:
        n = d.nvme
        out.append("NVMe health log:")
        for k, v in vars(n).items():
            out.append(f"  {k}: {v}")
    return out


def build(drives, assessments, estimates, ram_info: ram.RamInfo | None, ram_temps=None) -> str:
    lines = [f"{APP_NAME} {__version__} report, {time.strftime('%Y-%m-%d %H:%M')}", ""]
    for d in drives:
        lines += drive_lines(d, assessments[d.number], estimates.get(d.number))
        lines.append("")
    if ram_info is not None:
        r = ram.assess(ram_info)
        lines += ["Memory (RAM)", "------------", f"Verdict: {r.verdict}. {r.headline}"]
        lines += [f"{k}: {v}" for k, v in ram.describe(ram_info)]
        for m in ram_info.modules:
            lines.append(f"  {m.slot}: {format_bytes(m.size)} {m.type} {m.form} "
                         f"{m.speed or m.rated_speed or '-'} MT/s {m.maker} {m.part}".rstrip())
        for f in r.findings:
            lines.append(f"[{f.level}] {f.title}: {f.text}")
        lines.append("RAM has no wear counter, so no lifespan in years is given.")
    lines += ["", "Temperatures", "------------"]
    for d in drives:
        t = temps.drive_temp(d)
        now = f"{t.current} °C ({t.source})" if t.current is not None else "not readable"
        extra = f", highest ever {t.highest} °C" if t.highest is not None else ""
        lines.append(f"{d.title}: {now}{extra}; comfortable below {t.warn} °C, critical at {t.crit} °C")
    if ram_temps is not None:
        for sn in ram_temps.sensors:
            lines.append(f"RAM {sn.name}: {sn.current:.0f} °C ({ram_temps.source})")
        if not ram_temps.sensors:
            lines.append("RAM: not readable. " + ram_temps.note)
    lines.append("")
    lines.append("Estimates cover wear from writing only. Sudden failures can't be predicted; keep backups.")
    return "\n".join(lines)
