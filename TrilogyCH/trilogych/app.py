from __future__ import annotations

import copy
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from trilogych import APP_NAME, __version__, health, lifespan, log, ram, report, temps, theme
from trilogych.gcguard import MainThreadGC
from trilogych.history import now_snapshot
from trilogych.settings import Settings
from trilogych.theme import BASE, FG, FIELD, LINE, MUTED, PANEL
from trilogych.util import IS_WINDOWS, data_dir, find_asset, format_bytes, format_hours, log_dir

ART_W = 340          # width of the picture column; matches tools/make_background.py
MARGIN = 18
BACKGROUND = "background.png"
CUSTOM_BACKGROUND = "background-custom.png"   # copied into %LOCALAPPDATA%\TrilogyCH

COLORS = {health.GOOD: theme.GOOD, health.CAUTION: theme.WARN, health.BAD: theme.BAD,
          health.UNKNOWN: MUTED, health.INFO: MUTED}
MARKS = {health.GOOD: "✓", health.INFO: "•", health.CAUTION: "!", health.BAD: "✕", health.UNKNOWN: "?"}
RING_WORDS = {health.GOOD: "OK", health.CAUTION: "Watch", health.BAD: "Bad", health.UNKNOWN: "?"}

WEAR_ONLY = ("These estimates cover wear from writing only. A drive can also fail suddenly (controller, "
             "firmware, power surge, a drop for hard disks) and no counter can predict that. Keep backups "
             "of anything you can't lose.")
NO_RAM_YEARS = ("RAM doesn't wear out from use the way an SSD does and keeps no wear counter, so no number "
                "of years can be measured. Most RAM faults show up early or come from heat, power or "
                "physical damage. What can be checked is listed above.")
TEMP_COLORS = {temps.GOOD: theme.GOOD, temps.CAUTION: theme.WARN, temps.BAD: theme.BAD,
               temps.UNKNOWN: MUTED}
TEMP_EVERY_MS = 10_000          # live temperatures, while the Temperature tab is open
RAM_RETRY_S = 60                # how often to look for LibreHardwareMonitor when it isn't running
MEMTEST_TEXT = ("Windows Memory Diagnostic tests the RAM while the PC restarts. It takes about 10 to 30 "
                "minutes and the PC can't be used meanwhile. Save your work first.\n\n"
                "In the window that opens, pick when to restart. TrilogyCH shows the result here afterwards.")


class Gauge(tk.Canvas):
    def __init__(self, master, size=150, width=12):
        super().__init__(master, width=size, height=size, highlightthickness=0, bg=PANEL)
        pad = width // 2 + 2
        box = (pad, pad, size - pad, size - pad)
        self.create_oval(*box, outline=FIELD, width=width)
        self._arc = self.create_arc(*box, start=90, extent=0, style="arc", width=width, outline=MUTED)
        self._big = self.create_text(size / 2, size / 2 - 8, text="--", fill=FG, font=(theme.FAMILY, 22, "bold"))
        self._small = self.create_text(size / 2, size / 2 + 18, text="", font=(theme.FAMILY, 9), fill=MUTED)

    def show(self, fraction: float, color: str, big: str, small: str) -> None:
        f = min(max(fraction, 0.0), 0.999)
        self.itemconfigure(self._arc, extent=-360 * f, outline=color)
        self.itemconfigure(self._big, text=big)
        self.itemconfigure(self._small, text=small)


class InfoText(tk.Text):
    """Read-only text area with a few styles."""

    def __init__(self, master, scale=1.0):
        super().__init__(master, wrap="word", relief="flat", bg=FIELD, fg=FG, insertbackground=FG,
                         borderwidth=0, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE,
                         padx=10, pady=8, font=(theme.FAMILY, 10), cursor="arrow", spacing1=1, spacing3=1)
        self.tag_configure("h", font=(theme.FAMILY, 11, "bold"), spacing1=10, spacing3=3)
        self.tag_configure("b", font=(theme.FAMILY, 10, "bold"))
        self.tag_configure("muted", foreground=MUTED)
        self.tag_configure("indent", lmargin1=18, lmargin2=18)
        for level, color in COLORS.items():
            self.tag_configure("c_" + level, foreground=color, font=(theme.FAMILY, 10, "bold"))
        self.config(state="disabled")

    def clear(self):
        self.config(state="normal")
        self.delete("1.0", "end")

    def done(self):
        self.config(state="disabled")
        self.yview_moveto(0)

    def h(self, text):
        self.insert("end", text + "\n", "h")

    def p(self, text, *tags):
        self.insert("end", text + "\n", tags)

    def finding(self, level, title, text):
        self.insert("end", f"{MARKS.get(level, '•')}  ", ("c_" + level,))
        self.insert("end", title + ". ", ("b",))
        self.insert("end", text + "\n")


class TempBar(tk.Canvas):
    """0 °C on the left, a bit past the critical limit on the right; the two limits are marked."""

    def __init__(self, master, scale=1.0):
        super().__init__(master, height=int(14 * scale), highlightthickness=0, borderwidth=0, bg=PANEL)
        self._state = (None, 70, 80, MUTED)
        self.bind("<Configure>", lambda e: self._draw())

    def show(self, value, warn, crit, color):
        self._state = (value, warn, crit, color)
        self._draw()

    def _draw(self):
        value, warn, crit, color = self._state
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        top = max(crit + 15, (value or 0) + 5)

        def x(t):
            return max(0, min(w, w * t / top))
        self.create_rectangle(0, 3, w, h - 3, fill=FIELD, outline="")
        if value is not None:
            self.create_rectangle(0, 3, x(value), h - 3, fill=color, outline="")
        if warn is not None and crit is not None:
            for t, c in ((warn, theme.WARN), (crit, theme.BAD)):
                self.create_line(x(t), 0, x(t), h, fill=c, width=2)


class ScrollFrame(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.canvas = tk.Canvas(self, bg=PANEL, highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window(0, 0, anchor="nw", window=self.inner)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self._wheel(True))
        self.canvas.bind("<Leave>", lambda e: self._wheel(False))

    def _wheel(self, on):
        if on:
            self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(-int(e.delta / 120), "units"))
            self.canvas.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
            self.canvas.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))
        else:
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.canvas.unbind_all(seq)


class TempRow(ttk.Frame):
    def __init__(self, master, scale=1.0):
        super().__init__(master, padding=(0, 6, 4, 10))
        top = ttk.Frame(self)
        top.pack(fill="x")
        self.name = ttk.Label(top, text="", font=(theme.FAMILY, 10, "bold"))
        self.name.pack(side="left")
        self.value = ttk.Label(top, text="-", font=(theme.FAMILY, 15, "bold"))
        self.value.pack(side="right")
        self.bar = TempBar(self, scale)
        self.bar.pack(fill="x", pady=(3, 3))
        self.detail = _wrapping_label(self, "")
        self.detail.pack(fill="x")

    def show(self, name, value, level, warn, crit, detail):
        color = TEMP_COLORS.get(level, MUTED)
        self.name.config(text=name)
        self.value.config(text=f"{value:.0f} °C" if value is not None else "not readable",
                          foreground=color if value is not None else MUTED,
                          font=(theme.FAMILY, 15 if value is not None else 10, "bold"))
        self.bar.show(value, warn, crit, color)
        self.detail.config(text=detail)


def load_picture(path: Path, max_w: int = 2400) -> tk.PhotoImage | None:
    try:
        img = tk.PhotoImage(file=str(path))
    except tk.TclError:
        log.get().warning("cannot load image %s", path)
        return None
    factor = -(-img.width() // max_w)
    return img.subsample(factor) if factor > 1 else img


def _wrapping_label(master, text: str, style="Muted.TLabel") -> ttk.Label:
    label = ttk.Label(master, text=text, style=style, justify="left")
    label.bind("<Configure>", lambda e: label.config(wraplength=max(e.width - 8, 200)))
    return label


def _temp_detail(t: temps.DriveTemp) -> str:
    parts = []
    if t.warn is not None:
        parts.append(f"Comfortable below {t.warn} °C, critical at {t.crit} °C: {t.limit_source}.")
    if t.sensors:
        parts.append("Other sensors: " + ", ".join(f"{c} °C" for _n, c in t.sensors) + ".")
    if t.highest is not None:
        low = f", lowest {t.lowest} °C" if t.lowest is not None else ""
        parts.append(f"Highest ever {t.highest} °C{low} (Device Statistics log).")
    if t.minutes_over_warn:
        parts.append(f"{t.minutes_over_warn:,} minutes above the warning temperature so far.")
    if t.minutes_over_crit:
        parts.append(f"{t.minutes_over_crit:,} minutes above the critical temperature so far.")
    return " ".join(parts)


class App:
    def __init__(self, root: tk.Tk, backend, settings: Settings, scale: float = 1.0) -> None:
        self.root = root
        self.be = backend
        self.cfg = settings
        self.scale = scale
        self.admin = backend.admin
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self._images: dict[str, tk.PhotoImage | None] = {}
        self.drives = []
        self.assess: dict[int, health.Assessment] = {}
        self.estimates: dict[int, lifespan.Estimate] = {}
        self.ram_info: ram.RamInfo | None = None
        self.drive_temps: list[temps.DriveTemp] = []
        self.ram_temps: temps.RamTemps | None = None
        self._ram_temps_at = 0.0
        self._temp_busy = False

        root.title(APP_NAME + (" [demo]" if backend.demo else ""))
        self._set_icon()
        w, h = ART_W + int(720 * scale), int(680 * scale)
        root.geometry(f"{min(w, root.winfo_screenwidth() - 40)}x{min(h, root.winfo_screenheight() - 80)}")
        root.minsize(ART_W + int(580 * scale), int(580 * scale))
        root.protocol("WM_DELETE_WINDOW", self.quit)

        self.cv = tk.Canvas(root, bg=BASE, highlightthickness=0, borderwidth=0)
        self.cv.pack(fill="both", expand=True)
        self._bg_item = self.cv.create_image(0, 0, anchor="nw")
        self._brand()

        panel = ttk.Frame(self.cv, padding=(14, 10, 14, 12))
        self._panel = self.cv.create_window(ART_W + MARGIN, MARGIN, anchor="nw", window=panel)
        self.cv.bind("<Configure>", self._layout)

        tabs = ttk.Notebook(panel)
        tabs.pack(fill="both", expand=True)
        self.drive_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.ram_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.temp_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.set_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        tabs.add(self.drive_tab, text="Drives")
        tabs.add(self.ram_tab, text="Memory")
        tabs.add(self.temp_tab, text="Temperature")
        tabs.add(self.set_tab, text="Settings")
        self.tabs = tabs
        tabs.bind("<<NotebookTabChanged>>", lambda e: self._temp_tick(now=True))

        self._drives_ui()
        self._ram_ui()
        self._temp_ui()
        self._settings_ui()
        self.load_background()

        root.after(100, self._pump)
        root.after(200, self.refresh)
        root.after(TEMP_EVERY_MS, self._temp_tick)

    # -- window chrome ---------------------------------------------------------------------------

    def _set_icon(self, window=None):
        window = window or self.root
        ico = find_asset("trilogych.ico")
        if IS_WINDOWS and ico:
            try:
                from trilogych.winicon import set_window_icon
                if set_window_icon(window, str(ico)):
                    return
            except (OSError, ValueError, tk.TclError):
                log.get().warning("could not set the window icon", exc_info=True)
        if window is not self.root:
            return
        png = find_asset("icon.png")
        img = load_picture(png) if png else None
        if img:
            self._images["icon"] = img
            self.root.iconphoto(True, img)

    def _brand(self):
        cv = self.cv
        png = find_asset("emblem.png")
        img = load_picture(png) if png else None
        if img and self.scale < 1.4:
            img = img.subsample(2)
        self._images["emblem"] = img
        self._emblem = cv.create_image(0, 0, anchor="sw", image=img) if img else None
        title_font = (theme.FAMILY, 20, "bold")
        self._title = [cv.create_text(0, 0, anchor="sw", text="T R I L O G Y   C H", font=title_font, fill=c)
                       for c in ("#000000", FG)]
        sub = f"{__version__}  ·  " + ("Administrator" if self.admin else "Standard user")
        self._sub = [cv.create_text(0, 0, anchor="sw", text=sub, font=(theme.FAMILY, 9), fill=c)
                     for c in ("#000000", "#b9b9c2")]
        self._elevate = None
        if not self.admin:
            self._elevate = cv.create_text(0, 0, anchor="sw", text="Restart as admin  ›",
                                           font=(theme.FAMILY, 9, "underline"), fill=FG)
            cv.tag_bind(self._elevate, "<Button-1>", lambda e: self.elevate())
            cv.tag_bind(self._elevate, "<Enter>", lambda e: cv.config(cursor="hand2"))
            cv.tag_bind(self._elevate, "<Leave>", lambda e: cv.config(cursor=""))

    def _layout(self, event=None):
        w, h = self.cv.winfo_width(), self.cv.winfo_height()
        self.cv.itemconfigure(self._panel, width=max(w - ART_W - 2 * MARGIN, 200),
                              height=max(h - 2 * MARGIN, 200))
        x, y = 28, h - 28
        if self._elevate:
            self.cv.coords(self._elevate, x, y)
            y -= int(26 * self.scale)
        for i, item in enumerate(self._sub):
            self.cv.coords(item, x + (1 - i), y + (1 - i))
        y -= int(22 * self.scale)
        for i, item in enumerate(self._title):
            self.cv.coords(item, x + 2 * (1 - i), y + 2 * (1 - i))
        y -= int(40 * self.scale)
        if self._emblem:
            self.cv.coords(self._emblem, x, y)

    def load_background(self):
        img = None
        if self.cfg.show_background:
            path = find_asset(CUSTOM_BACKGROUND) or find_asset(BACKGROUND)
            img = load_picture(path) if path else None
        self._images["bg"] = img
        self.cv.itemconfigure(self._bg_item, image=img or "")
        if hasattr(self, "bg_info"):
            self.bg_info.config(text=self._background_text())

    def _background_text(self) -> str:
        if not self.cfg.show_background:
            return "Picture is hidden."
        if find_asset(CUSTOM_BACKGROUND):
            return "Using the picture you chose."
        if find_asset(BACKGROUND):
            return "Using assets\\background.png."
        return "No picture found. Put one in assets\\background.png or choose one."

    # -- background work ----------------------------------------------------------------------------

    def run(self, work, done, widgets=()):
        if self.busy:
            return False
        self.busy = True
        for w in widgets:
            w.state(["disabled"])

        def worker():
            try:
                res, err = work(), None
            except Exception as e:  # shown to the user below
                log.get().exception("task failed")
                res, err = None, e
            self.q.put(lambda: self._done(done, res, err, widgets))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _done(self, done, res, err, widgets):
        self.busy = False
        for w in widgets:
            w.state(["!disabled"])
        if err is not None:
            messagebox.showerror(APP_NAME, str(err) or err.__class__.__name__)
        else:
            done(res)

    def _pump(self):
        while True:
            try:
                self.q.get_nowait()()
            except queue.Empty:
                break
        self.root.after(80, self._pump)

    # -- reading ---------------------------------------------------------------------------------------

    def refresh(self):
        def work():
            out = {}
            for name, fn in (("drives", self.be.read_drives), ("ram", self.be.read_ram),
                             ("ram_temps", self.be.read_ram_temps)):
                try:
                    out[name] = fn()
                except Exception as e:
                    log.get().exception("reading %s failed", name)
                    out[name] = e
            return out

        def done(res):
            self._show_drives(res["drives"])
            rt = res["ram_temps"]
            self.ram_temps = rt if isinstance(rt, temps.RamTemps) else temps.parse_lhm(None)
            self._ram_temps_at = time.monotonic()
            self._show_ram(res["ram"])
            self.drive_temps = [temps.drive_temp(d) for d in self.drives]
            self._show_temps()
            self.status.config(text=f"Read at {time.strftime('%H:%M')}.")

        if self.run(work, done, [self.refresh_btn, self.ram_refresh_btn]):
            self.status.config(text="Reading drives and memory...")

    # -- drives tab ---------------------------------------------------------------------------------------

    def _drives_ui(self):
        f = self.drive_tab
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.drive_var = tk.StringVar()
        self.drive_box = ttk.Combobox(row, textvariable=self.drive_var, state="readonly")
        self.drive_box.pack(side="left", fill="x", expand=True)
        self.drive_box.bind("<<ComboboxSelected>>", lambda e: self._select_drive())
        self.refresh_btn = ttk.Button(row, text="Refresh", command=self.refresh)
        self.refresh_btn.pack(side="left", padx=(6, 0))
        ttk.Button(row, text="Save report...", command=self.save_report).pack(side="left", padx=(6, 0))

        top = ttk.Frame(f)
        top.pack(fill="x", pady=(12, 8))
        self.gauge = Gauge(top, size=int(140 * self.scale), width=int(12 * self.scale))
        self.gauge.pack(side="left", padx=(0, 20))
        facts = ttk.Frame(top)
        facts.pack(side="left", fill="both", expand=True)
        self.verdict = ttk.Label(facts, text="", font=(theme.FAMILY, 13, "bold"))
        self.verdict.grid(row=0, column=0, columnspan=2, sticky="w")
        self.verdict_text = ttk.Label(facts, text="", style="Muted.TLabel")
        self.verdict_text.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.fact = {}
        for i, (key, label) in enumerate((("type", "Type"), ("size", "Size"), ("temp", "Temperature"),
                                          ("hours", "Powered on"), ("written", "Data written"))):
            ttk.Label(facts, text=label, style="Muted.TLabel").grid(row=i + 2, column=0, sticky="w",
                                                                   padx=(0, 16), pady=1)
            self.fact[key] = ttk.Label(facts, text="-")
            self.fact[key].grid(row=i + 2, column=1, sticky="w", pady=1)

        sub = ttk.Notebook(f)
        sub.pack(fill="both", expand=True)
        summary = ttk.Frame(sub, padding=(0, 8, 0, 0))
        data = ttk.Frame(sub, padding=(0, 8, 0, 0))
        sub.add(summary, text="Health and lifespan")
        sub.add(data, text="Raw data")

        box = ttk.Frame(summary)
        box.pack(fill="both", expand=True)
        self._info_box = box
        self.info = InfoText(box, self.scale)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.info.yview)
        self.info.configure(yscrollcommand=sb.set)
        self.info.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self.tbw_row = ttk.Frame(summary)
        ttk.Label(self.tbw_row, text="Rated endurance (optional)").pack(side="left")
        self.tbw_var = tk.StringVar()
        ttk.Entry(self.tbw_row, textvariable=self.tbw_var, width=8).pack(side="left", padx=6)
        ttk.Label(self.tbw_row, text="TBW").pack(side="left")
        ttk.Button(self.tbw_row, text="Use", command=self._save_tbw).pack(side="left", padx=6)
        ttk.Label(self.tbw_row, text="on the spec sheet", style="Muted.TLabel").pack(side="left")

        tbox = ttk.Frame(data)
        tbox.pack(fill="both", expand=True)
        cols = ("id", "name", "value", "worst", "thr", "raw")
        tv = ttk.Treeview(tbox, columns=cols, show="headings", selectmode="browse")
        for c, text, w, anchor, stretch in (("id", "ID", 44, "e", False), ("name", "Name", 220, "w", True),
                                            ("value", "Value", 60, "e", False), ("worst", "Worst", 64, "e", False),
                                            ("thr", "Thresh.", 72, "e", False), ("raw", "Raw", 130, "e", False)):
            tv.heading(c, text=text, anchor=anchor)
            tv.column(c, width=int(w * self.scale), anchor=anchor, stretch=stretch)
        tsb = ttk.Scrollbar(tbox, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=tsb.set)
        tv.pack(side="left", fill="both", expand=True)
        tsb.pack(side="right", fill="y")
        tv.tag_configure("bad", foreground=theme.BAD)
        self.raw_tv = tv

        self.status = ttk.Label(f, text="", style="Muted.TLabel")
        self.status.pack(fill="x", pady=(6, 0))

    def _show_drives(self, result):
        if isinstance(result, Exception):
            self.drives = []
            self.drive_box.config(values=[])
            self.info.clear()
            self.info.p(f"Could not read the drives: {result}")
            self.info.done()
            return
        self.drives = result
        self.assess.clear()
        self.estimates.clear()
        changed = False
        for d in result:
            self.assess[d.number] = health.assess(d)
            snap = now_snapshot(d)
            if d.has_health_data and (snap.written is not None or snap.hours is not None):
                changed |= self.be.history.record(d.key, snap)
            pace = self.be.history.pace(d.key, snap)
            used, written, hours = d.percentage_used(), d.bytes_written(), d.power_on_hours()
            self.estimates[d.number] = lifespan.estimate(
                is_ssd=d.is_ssd, used=used[0] if used else None, written=written[0] if written else None,
                hours=hours[0] if hours else None, pace=pace, tbw=self.cfg.tbw.get(d.key),
                used_source=used[1] if used else "", written_source=written[1] if written else "")
        if changed:
            try:
                self.be.history.save()
            except OSError:
                log.get().warning("could not save history", exc_info=True)
        names = [d.title for d in result]
        self.drive_box.config(values=names)
        if not names:
            self.drive_var.set("")
            self.info.clear()
            self.info.p("No drives found.")
            self.info.done()
            return
        keep = next((d.title for d in result if d.key == self.cfg.last_drive), names[0])
        self.drive_var.set(keep)
        self._select_drive()

    def _current(self):
        title = self.drive_var.get()
        return next((d for d in self.drives if d.title == title), None)

    def _select_drive(self):
        d = self._current()
        if not d:
            return
        if self.cfg.last_drive != d.key:
            self.cfg.last_drive = d.key
            self._save()
        a = self.assess[d.number]
        est = self.estimates.get(d.number)
        color = COLORS[a.verdict]

        if a.life_left is not None:
            self.gauge.show(a.life_left / 100, color, f"{a.life_left}%", "life left")
        else:
            self.gauge.show(1.0 if a.verdict != health.UNKNOWN else 0.0, color,
                            RING_WORDS[a.verdict], "condition")
        self.verdict.config(text=a.verdict if a.verdict != health.UNKNOWN else "No health data",
                            foreground=color)
        self.verdict_text.config(text=a.summary)
        self.fact["type"].config(text=d.kind + (f"  ·  {d.bus}" if d.bus not in d.kind else ""))
        self.fact["size"].config(text=format_bytes(d.size, si=True) if d.size else "-")
        t, poh, w = d.temperature(), d.power_on_hours(), d.bytes_written()
        self.fact["temp"].config(text=f"{t[0]} °C" if t else "-")
        self.fact["hours"].config(text=format_hours(poh[0]) if poh else "-")
        self.fact["written"].config(text=format_bytes(w[0], si=True) if w else "-")

        x = self.info
        x.clear()
        if d.access_denied and not self.admin:
            x.finding(health.CAUTION, "Administrator needed",
                      "Windows only lets administrators read a drive's health data. Use Restart as admin "
                      "(bottom left).")
        if a.findings:
            x.h("What was found")
            for fd in a.findings:
                x.finding(fd.level, fd.title, fd.text)
        elif d.has_health_data:
            x.h("What was found")
            x.finding(health.GOOD, "No warnings", "None of the drive's error counters show a problem.")
        if a.life_left is not None:
            x.p(f"Life left {a.life_left}% comes from {a.life_source}.", "muted")

        tt = temps.drive_temp(d)
        if tt.current is not None:
            x.h("Temperature")
            x.insert("end", f"{tt.current} °C now", ("b",))
            x.insert("end", f"  ({tt.source})\n", ("muted",))
            x.p(_temp_detail(tt))

        x.h("How long it should last")
        if est and est.ok:
            x.p(est.headline[:1].upper() + est.headline[1:], "b")
            if est.confidence:
                x.p(est.confidence, "muted")
            if est.pace_text:
                x.p(est.pace_text)
            if est.scenarios:
                x.p("")
                x.p("If your daily writing changes:", "b")
                for name, desc, gb, rng in est.scenarios:
                    x.insert("end", f"{name}, {gb} GB a day: ", ("b", "indent"))
                    x.insert("end", f"{rng}\n", ("indent",))
                    x.insert("end", f"{desc}\n", ("muted", "indent"))
            if est.basis:
                x.p("")
                x.p("Based on:", "b")
                for line in est.basis:
                    x.p("•  " + line, "indent")
            for n in est.notes:
                x.p("")
                x.p(n, "muted")
            x.p("")
            x.p(WEAR_ONLY, "muted")
        elif est:
            x.p(est.headline)
            if d.media == "HDD":
                x.p("")
                x.p("In large studies of drives in data centers, failure rates climb as hard disks get past "
                    "about five years of use. A rising count of reallocated or pending sectors is the "
                    "clearest sign that one is on its way out.", "muted")
        notes = [p for p in dict.fromkeys(d.problems)
                 if not (d.access_denied and not self.admin and p.startswith("Windows only lets administrators"))]
        if notes:
            x.h("Notes")
            for p in notes:
                x.p("•  " + p, "indent")
        x.done()

        if d.is_ssd:
            tbw = self.cfg.tbw.get(d.key)
            self.tbw_var.set(f"{tbw:g}" if tbw else "")
            self.tbw_row.pack(side="bottom", fill="x", pady=(6, 0), before=self._info_box)
        else:
            self.tbw_row.pack_forget()
        self._fill_raw(d)

    def _fill_raw(self, d):
        tv = self.raw_tv
        tv.delete(*tv.get_children())
        if d.attributes:
            for a in sorted(d.attributes.values(), key=lambda a: a.id):
                tags = ("bad",) if a.failing() else ()
                tv.insert("", "end", values=(a.id, a.name, a.value, a.worst,
                                             "-" if a.threshold is None else a.threshold, f"{a.raw:,}"), tags=tags)
        if d.nvme:
            n = d.nvme
            rows = [("Critical warning", f"0x{n.critical_warning:02X}"),
                    ("Temperature", f"{n.temperature_c} °C" if n.temperature_c is not None else "-"),
                    ("Available spare", f"{n.available_spare}%"), ("Spare threshold", f"{n.spare_threshold}%"),
                    ("Percentage used", f"{n.percentage_used}%"),
                    ("Data read", format_bytes(n.data_read, si=True)),
                    ("Data written", format_bytes(n.data_written, si=True)),
                    ("Host read commands", f"{n.host_reads:,}"), ("Host write commands", f"{n.host_writes:,}"),
                    ("Controller busy time", f"{n.busy_minutes:,} min"), ("Power cycles", f"{n.power_cycles:,}"),
                    ("Power-on hours", f"{n.power_on_hours:,}"), ("Unsafe shutdowns", f"{n.unsafe_shutdowns:,}"),
                    ("Media and data integrity errors", f"{n.media_errors:,}"),
                    ("Error log entries", f"{n.error_log_entries:,}"),
                    ("Warning temperature time", f"{n.warning_temp_minutes:,} min"),
                    ("Critical temperature time", f"{n.critical_temp_minutes:,} min")]
            rows += [(f"Temperature sensor {i + 1}", f"{c} °C") for i, c in enumerate(n.sensors_c)]
            if d.nvme_id and d.nvme_id.warning_temp_c:
                rows.append(("Warning temperature limit", f"{d.nvme_id.warning_temp_c} °C"))
            if d.nvme_id and d.nvme_id.critical_temp_c:
                rows.append(("Critical temperature limit", f"{d.nvme_id.critical_temp_c} °C"))
            for name, value in rows:
                tags = ("bad",) if name == "Media and data integrity errors" and n.media_errors else ()
                tv.insert("", "end", values=("", name, value, "", "", ""), tags=tags)
        if d.stats:
            s = d.stats
            for name, value in (("Device statistics: power-on hours", s.power_on_hours),
                                ("Device statistics: sectors written", s.sectors_written),
                                ("Device statistics: sectors read", s.sectors_read),
                                ("Device statistics: temperature", s.temperature_c),
                                ("Device statistics: highest temperature", s.max_temperature_c),
                                ("Device statistics: percentage used", s.percentage_used)):
                if value is not None:
                    tv.insert("", "end", values=("", name, f"{value:,}", "", "", ""))
        r = d.reliability
        if r:
            for name, value in vars(r).items():
                if value is not None:
                    tv.insert("", "end", values=("", "Windows: " + name.replace("_", " "), f"{value:,}", "", "", ""))
        if d.windows_health:
            tv.insert("", "end", values=("", "Windows: health status", d.windows_health, "", "", ""))
        if d.firmware or d.serial:
            tv.insert("", "end", values=("", "Serial / firmware", f"{d.serial} / {d.firmware}", "", "", ""))

    def _save_tbw(self):
        d = self._current()
        if not d:
            return
        text = self.tbw_var.get().strip().replace(",", ".")
        if not text:
            self.cfg.tbw.pop(d.key, None)
        else:
            try:
                v = float(text)
                if not 0 < v <= 100_000:
                    raise ValueError
            except ValueError:
                messagebox.showerror(APP_NAME, "Type the TBW as a number of terabytes, for example 300.")
                return
            self.cfg.tbw[d.key] = v
        self._save()
        used, written, hours = d.percentage_used(), d.bytes_written(), d.power_on_hours()
        snap = now_snapshot(d)
        self.estimates[d.number] = lifespan.estimate(
            is_ssd=d.is_ssd, used=used[0] if used else None, written=written[0] if written else None,
            hours=hours[0] if hours else None, pace=self.be.history.pace(d.key, snap),
            tbw=self.cfg.tbw.get(d.key), used_source=used[1] if used else "",
            written_source=written[1] if written else "")
        self._select_drive()

    def save_report(self):
        if not self.drives and self.ram_info is None:
            return
        path = filedialog.asksaveasfilename(parent=self.root, title="Save report", defaultextension=".txt",
                                            initialfile=f"TrilogyCH report {time.strftime('%Y-%m-%d')}.txt",
                                            filetypes=[("Text", "*.txt")])
        if not path:
            return
        try:
            Path(path).write_text(report.build(self.drives, self.assess, self.estimates, self.ram_info,
                                               self.ram_temps), encoding="utf-8")
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not save the report: {e}")

    # -- memory tab ------------------------------------------------------------------------------------------

    def _ram_ui(self):
        f = self.ram_tab
        top = ttk.Frame(f)
        top.pack(fill="x")
        self.ram_gauge = Gauge(top, size=int(140 * self.scale), width=int(12 * self.scale))
        self.ram_gauge.pack(side="left", padx=(0, 20))
        facts = ttk.Frame(top)
        facts.pack(side="left", fill="both", expand=True)
        self.ram_verdict = ttk.Label(facts, text="", font=(theme.FAMILY, 13, "bold"))
        self.ram_verdict.grid(row=0, column=0, columnspan=2, sticky="w")
        self.ram_headline = _wrapping_label(facts, "")
        self.ram_headline.grid(row=1, column=0, columnspan=2, sticky="we", pady=(0, 6))
        facts.columnconfigure(1, weight=1)
        self.ram_facts = facts

        mbox = ttk.Frame(f)
        mbox.pack(fill="x", pady=(10, 8))
        cols = ("slot", "size", "type", "speed", "maker", "part")
        tv = ttk.Treeview(mbox, columns=cols, show="headings", height=3, selectmode="none")
        for c, text, w in (("slot", "Slot", 80), ("size", "Size", 64), ("type", "Type", 116),
                           ("speed", "Speed", 84), ("maker", "Maker", 96), ("part", "Part number", 150)):
            tv.heading(c, text=text, anchor="w")
            tv.column(c, width=int(w * self.scale), anchor="w", stretch=c == "part")
        tv.pack(fill="x")
        self.mod_tv = tv

        # the button bar is packed first from the bottom so the text can't push it out of the window
        bar = ttk.Frame(f)
        bar.pack(side="bottom", fill="x", pady=(8, 0))
        self.ram_refresh_btn = ttk.Button(bar, text="Refresh", command=self.refresh)
        self.ram_refresh_btn.pack(side="left")
        ttk.Button(bar, text="Test memory...", style="Accent.TButton", command=self.memory_test).pack(side="right")

        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.ram_text = InfoText(box, self.scale)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.ram_text.yview)
        self.ram_text.configure(yscrollcommand=sb.set)
        self.ram_text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def _show_ram(self, info):
        x = self.ram_text
        x.clear()
        if isinstance(info, Exception):
            self.ram_info = None
            x.p(f"Could not read the memory information: {info}")
            x.done()
            return
        self.ram_info = info
        a = ram.assess(info)
        color = COLORS.get(a.verdict, MUTED)
        word = {ram.GOOD: "OK", ram.CAUTION: "Watch", ram.BAD: "Bad"}.get(a.verdict, "?")
        self.ram_gauge.show(1.0, color, word, format_bytes(info.installed) if info.modules else "RAM")
        self.ram_verdict.config(text=a.verdict + ("" if a.tested else ", not tested yet"), foreground=color)
        self.ram_headline.config(text=a.headline)

        for w in self.ram_facts.grid_slaves():
            if int(w.grid_info()["row"]) >= 2:
                w.destroy()
        rows = ram.describe(info)
        for i, (label, value) in enumerate(rows):
            ttk.Label(self.ram_facts, text=label, style="Muted.TLabel").grid(row=i + 2, column=0, sticky="w",
                                                                            padx=(0, 16), pady=1)
            ttk.Label(self.ram_facts, text=value).grid(row=i + 2, column=1, sticky="w", pady=1)
        ttk.Label(self.ram_facts, text="Temperature", style="Muted.TLabel").grid(
            row=len(rows) + 2, column=0, sticky="w", padx=(0, 16), pady=1)
        self.ram_temp_fact = ttk.Label(self.ram_facts, text="-")
        self.ram_temp_fact.grid(row=len(rows) + 2, column=1, sticky="w", pady=1)
        self._ram_temp_fact()

        self.mod_tv.delete(*self.mod_tv.get_children())
        for m in info.modules:
            speed = f"{m.speed or m.rated_speed or '-'} MT/s"
            self.mod_tv.insert("", "end", values=(m.slot, format_bytes(m.size), f"{m.type} {m.form}".strip(),
                                                  speed, m.maker or "-", m.part or "-"))
        self.mod_tv.config(height=max(2, min(len(info.modules), 4)))

        x.h("What was checked")
        for fd in a.findings:
            x.finding(fd.level, fd.title, fd.text)
        if not a.tested:
            x.finding(ram.INFO, "Never tested",
                      "No Windows Memory Diagnostic result was found. Test memory... runs it; it is the only "
                      "way to find faulty RAM on a PC without ECC.")
        for p in info.problems:
            x.p(p, "muted")
        x.h("How long it should last")
        x.p(NO_RAM_YEARS)
        x.done()

    def memory_test(self):
        if not messagebox.askokcancel(APP_NAME, MEMTEST_TEXT, icon="info"):
            return
        try:
            self.be.start_memory_test()
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not start Windows Memory Diagnostic: {e}")

    # -- temperature tab ---------------------------------------------------------------------------------

    def _temp_ui(self):
        f = self.temp_tab
        top = ttk.Frame(f)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="Read live every 10 seconds while this tab is open.",
                  style="Muted.TLabel").pack(side="left")
        self.temp_status = ttk.Label(top, text="", style="Muted.TLabel")
        self.temp_status.pack(side="right")
        sf = ScrollFrame(f)
        sf.pack(fill="both", expand=True)
        inner = sf.inner
        ttk.Label(inner, text="Drives", font=(theme.FAMILY, 11, "bold")).pack(anchor="w", pady=(0, 2))
        self.drive_temp_box = ttk.Frame(inner)
        self.drive_temp_box.pack(fill="x")
        ttk.Label(inner, text="Memory (RAM)", font=(theme.FAMILY, 11, "bold")).pack(anchor="w", pady=(10, 2))
        self.ram_temp_box = ttk.Frame(inner)
        self.ram_temp_box.pack(fill="x")
        self.ram_temp_note = _wrapping_label(inner, "")
        self.ram_temp_note.pack(fill="x", pady=(2, 0))
        self._drive_rows: list[TempRow] = []
        self._ram_rows: list[TempRow] = []

    @staticmethod
    def _rows(box, rows, n, scale):
        while len(rows) < n:
            r = TempRow(box, scale)
            r.pack(fill="x")
            rows.append(r)
        while len(rows) > n:
            rows.pop().destroy()
        return rows

    def _show_temps(self):
        rows = self._rows(self.drive_temp_box, self._drive_rows, len(self.drive_temps), self.scale)
        for row, t in zip(rows, self.drive_temps):
            detail = (f"{t.source}. " if t.current is not None else t.note + " ") + _temp_detail(t)
            row.show(t.title, t.current, t.level, t.warn, t.crit, detail.strip())
        rt = self.ram_temps
        sensors = rt.sensors if rt else []
        rows = self._rows(self.ram_temp_box, self._ram_rows, len(sensors), self.scale)
        for row, s in zip(rows, sensors):
            detail = (f"From {rt.source}. Comfortable below {temps.RAM_WARN} °C: {temps.RAM_LIMIT_SOURCE}."
                      + (f" Highest since {rt.source} started: {s.highest:.0f} °C." if s.highest is not None
                         else ""))
            row.show(s.name, s.current, temps.level_for(round(s.current), temps.RAM_WARN, temps.RAM_CRIT),
                     temps.RAM_WARN, temps.RAM_CRIT, detail)
        self.ram_temp_note.config(text=(rt.note if rt else "Reading..."))
        if self.drive_temps or rt:
            self.temp_status.config(text=f"Updated {time.strftime('%H:%M:%S')}")
        self._ram_temp_fact()

    def _ram_temp_fact(self):
        label = getattr(self, "ram_temp_fact", None)
        if label is None or not label.winfo_exists():
            return
        rt = self.ram_temps
        hot = rt.hottest if rt else None
        if hot:
            label.config(text=f"{hot.current:.0f} °C ({hot.name}, from {rt.source})",
                         foreground=TEMP_COLORS.get(rt.level, FG))
        else:
            label.config(text="Not readable, see the Temperature tab" if rt else "-", foreground=MUTED)

    def _temp_tick(self, now=False):
        if not now:
            self.root.after(TEMP_EVERY_MS, self._temp_tick)
        try:
            visible = self.tabs.select() == str(self.temp_tab)
        except tk.TclError:
            return
        if not visible or self.busy or self._temp_busy or not self.drives:
            return
        self._temp_busy = True
        ds = copy.deepcopy(self.drives)
        want_ram = (self.ram_temps is None or self.ram_temps.lhm_running
                    or time.monotonic() - self._ram_temps_at > RAM_RETRY_S)

        def worker():
            dt, rt = None, None
            try:
                self.be.read_temps(ds)
                dt = [temps.drive_temp(d) for d in ds]
            except Exception:
                log.get().warning("reading drive temperatures failed", exc_info=True)
            if want_ram:
                try:
                    rt = self.be.read_ram_temps()
                except Exception:
                    log.get().warning("reading memory temperatures failed", exc_info=True)
            self.q.put(lambda: self._temps_done(dt, rt))

        threading.Thread(target=worker, daemon=True).start()

    def _temps_done(self, dt, rt):
        self._temp_busy = False
        if dt is not None and [t.number for t in dt] == [t.number for t in self.drive_temps]:
            self.drive_temps = dt
            cur = self._current()
            hit = next((t for t in dt if cur and t.number == cur.number), None)
            if hit and hit.current is not None:
                self.fact["temp"].config(text=f"{hit.current} °C")
        if rt is not None:
            self.ram_temps = rt
            self._ram_temps_at = time.monotonic()
        self._show_temps()

    # -- settings ------------------------------------------------------------------------------------------

    def _settings_ui(self):
        f = self.set_tab
        look = ttk.LabelFrame(f, text=" Background ", padding=(10, 6))
        look.pack(fill="x")
        self.bg_var = tk.BooleanVar(value=self.cfg.show_background)
        ttk.Checkbutton(look, text="Show background picture", variable=self.bg_var,
                        command=self._toggle_background).pack(anchor="w", pady=2)
        row = ttk.Frame(look)
        row.pack(fill="x", pady=(4, 2))
        ttk.Button(row, text="Choose picture...", command=self.choose_background).pack(side="left")
        ttk.Button(row, text="Use default", command=self.reset_background).pack(side="left", padx=6)
        self.bg_info = ttk.Label(look, text=self._background_text(), style="Muted.TLabel")
        self.bg_info.pack(fill="x", pady=(4, 0))
        _wrapping_label(look, "PNG or GIF. For the best fit, prepare it with tools\\make_background.py "
                              "(see README).").pack(fill="x")

        about = ttk.LabelFrame(f, text=" How TrilogyCH reads health ", padding=(10, 6))
        about.pack(fill="x", pady=(10, 0))
        _wrapping_label(about, (
            "Everything shown comes from the drives and from Windows itself: the NVMe health log, ATA SMART "
            "attributes and Device Statistics, Windows' storage reliability counters and its event log. "
            "TrilogyCH only reads; it never writes to a drive or changes a setting. Readings are saved in "
            "%LOCALAPPDATA%\\TrilogyCH\\history.json so the daily pace can be measured over time.")).pack(fill="x")

        misc = ttk.Frame(f)
        misc.pack(fill="x", pady=(12, 0))
        ttk.Button(misc, text="Open logs", command=lambda: self._open(log_dir())).pack(side="left")
        ttk.Button(misc, text="Open data folder", command=lambda: self._open(data_dir())).pack(side="left", padx=6)
        if not self.admin:
            ttk.Button(misc, text="Restart as admin", command=self.elevate).pack(side="left")
        ttk.Label(misc, text=f"{APP_NAME} {__version__}", style="Muted.TLabel").pack(side="right")

    def _toggle_background(self):
        self.cfg.show_background = self.bg_var.get()
        self._save()
        self.load_background()

    def choose_background(self):
        path = filedialog.askopenfilename(parent=self.root, title="Background picture",
                                          filetypes=[("Pictures", "*.png *.gif"), ("All files", "*.*")])
        if not path:
            return
        try:
            tk.PhotoImage(file=path)
        except tk.TclError:
            messagebox.showerror(APP_NAME, "That file can't be shown. Use a PNG or GIF picture.")
            return
        try:
            shutil.copyfile(path, data_dir() / CUSTOM_BACKGROUND)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not copy the picture: {e}")
            return
        self.bg_var.set(True)
        self._toggle_background()

    def reset_background(self):
        try:
            (data_dir() / CUSTOM_BACKGROUND).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            messagebox.showerror(APP_NAME, str(e))
        self.load_background()

    # -- misc ---------------------------------------------------------------------------------------------------

    def _save(self):
        try:
            self.cfg.save()
        except OSError:
            log.get().warning("could not save settings")

    def _open(self, path):
        path = str(path)
        if IS_WINDOWS:
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            try:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
            except OSError:
                messagebox.showinfo(APP_NAME, path)

    def elevate(self):
        if self.busy:
            messagebox.showinfo(APP_NAME, "Wait for the current reading to finish first.")
            return
        if self.be.relaunch_as_admin():
            self.quit()

    def quit(self):
        self._save()
        self.cv.itemconfigure(self._bg_item, image="")
        if self._emblem:
            self.cv.itemconfigure(self._emblem, image="")
        self._images.clear()
        self.root.destroy()


def _dpi_aware():
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


def _report_callback_exception(exc_type, exc, tb):
    log.get().error("error in UI callback", exc_info=(exc_type, exc, tb))
    messagebox.showerror(APP_NAME, f"{exc_type.__name__}: {exc}\n\nDetails are in the log.")


def main(argv: list[str] | None = None):
    argv = sys.argv[1:] if argv is None else argv
    log.setup()
    log.enable_crash_log()
    sys.excepthook = log.log_uncaught
    log.get().info("start %s %s %s", APP_NAME, __version__, " ".join(argv))
    from trilogych import backend, instance
    if not instance.acquire(wait_s=8 if "--relaunched" in argv else 0):
        log.get().info("already running")
        if IS_WINDOWS:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "TrilogyCH is already open.", APP_NAME, 0x40)
        return
    try:
        be = backend.create()
    except OSError as e:
        print(e, file=sys.stderr)
        sys.exit(1)

    _dpi_aware()
    root = tk.Tk()
    root.report_callback_exception = _report_callback_exception
    gc_guard = MainThreadGC(root.after)
    gc_guard.start()
    scale = max(1.0, root.winfo_fpixels("1i") / 96)
    theme.apply(root, scale)
    app = App(root, be, Settings.load(), scale=scale)
    root.mainloop()

    del app, root
    gc_guard.stop()
    log.get().info("exit")
    logging.shutdown()
    if IS_WINDOWS:
        os._exit(0)


if __name__ == "__main__":
    main()
