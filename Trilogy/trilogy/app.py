from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import logging
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from trilogy import APP_NAME, __version__, boost, log, projects, theme
from trilogy.cleanup import ScanResult
from trilogy.gcguard import MainThreadGC
from trilogy.memory import (ADMIN_STEPS, AUTO_COOLDOWN_RANGE, AUTO_THRESHOLD_RANGE, STEP_LABELS,
                             AutoOptimizer, auto_values)
from trilogy.settings import Settings
from trilogy.theme import BASE, FG, FIELD, LINE, MUTED, PANEL
from trilogy.trim import HDD
from trilogy.util import IS_WINDOWS, data_dir, find_asset, format_bytes, log_dir

REFRESH_MS = 2000
CHECKED, UNCHECKED = "☑", "☐"
GAUGE_COLORS = ((70, theme.GOOD), (85, theme.WARN), (101, theme.BAD))

ART_W = 340          # width of the picture column; matches tools/make_background.py
MARGIN = 18
BACKGROUND = "background.png"
CUSTOM_BACKGROUND = "background-custom.png"   # copied into %LOCALAPPDATA%\Trilogy

AUTO_CLEAN_EVERY_S = 6 * 3600        # junk doesn't pile up faster than that
AUTO_CLEAN_FIRST_DELAY_S = 10 * 60   # leave the PC alone right after it starts
AUTO_CLEAN_TEXT = ("Every 6 hours Trilogy removes junk that is safe to delete: temporary files older than "
                   "a day, error reports older than a week and the old Internet Explorer cache. It never "
                   "touches the Recycle Bin, Downloads, browser or app caches, or files that are in use.")


PROJECTS_TEXT = ("Folders that your tools make again by themselves, like node_modules, build output "
                 "and caches. Your code is never touched.")


class Gauge(tk.Canvas):
    """Ring showing percent of RAM in use."""

    def __init__(self, master, size=150, width=12):
        super().__init__(master, width=size, height=size, highlightthickness=0, bg=PANEL)
        pad = width // 2 + 2
        box = (pad, pad, size - pad, size - pad)
        self.create_oval(*box, outline=FIELD, width=width)
        self._arc = self.create_arc(*box, start=90, extent=0, style="arc", width=width, outline=GAUGE_COLORS[0][1])
        self._pct = self.create_text(size / 2, size / 2 - 8, text="--", fill=FG,
                                     font=(theme.FAMILY, 22, "bold"))
        self.create_text(size / 2, size / 2 + 18, text="in use", font=(theme.FAMILY, 9), fill=MUTED)

    def set(self, percent: float) -> None:
        color = next(c for limit, c in GAUGE_COLORS if percent < limit)
        self.itemconfigure(self._arc, extent=-3.6 * min(percent, 99.9), outline=color)
        self.itemconfigure(self._pct, text=f"{percent:.0f}%")


def load_picture(path: Path, max_w: int = 2400) -> tk.PhotoImage | None:
    """PNG/GIF through Tk itself, so the app needs no image library."""
    try:
        img = tk.PhotoImage(file=str(path))
    except tk.TclError:
        log.get().warning("cannot load image %s", path)
        return None
    factor = -(-img.width() // max_w)  # ceil
    return img.subsample(factor) if factor > 1 else img


class App:
    def __init__(self, root: tk.Tk, backend, settings: Settings, scale: float = 1.0,
                 start_hidden: bool = False) -> None:
        self.root = root
        self.be = backend
        self.cfg = settings
        self.scale = scale
        self.admin = backend.admin
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.hidden = False
        self.auto = AutoOptimizer(settings.auto_threshold, settings.auto_cooldown_min * 60)
        self.tray = None
        self._images: dict[str, tk.PhotoImage | None] = {}
        self._auto_clean_job = None
        self._next_auto_clean = 0.0

        root.title(APP_NAME + (" [demo]" if backend.demo else ""))
        self._set_icon()
        w, h = ART_W + int(700 * scale), int(640 * scale)
        root.geometry(f"{min(w, root.winfo_screenwidth() - 40)}x{min(h, root.winfo_screenheight() - 80)}")
        root.minsize(ART_W + int(560 * scale), int(560 * scale))
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.cv = tk.Canvas(root, bg=BASE, highlightthickness=0, borderwidth=0)
        self.cv.pack(fill="both", expand=True)
        self._bg_item = self.cv.create_image(0, 0, anchor="nw")
        self._brand()

        panel = ttk.Frame(self.cv, padding=(14, 10, 14, 12))
        self._panel = self.cv.create_window(ART_W + MARGIN, MARGIN, anchor="nw", window=panel)
        self.cv.bind("<Configure>", self._layout)

        tabs = ttk.Notebook(panel)
        tabs.pack(fill="both", expand=True)
        self.mem_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.clean_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.proj_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.drive_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.boost_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        self.set_tab = ttk.Frame(tabs, padding=(4, 14, 4, 4))
        tabs.add(self.mem_tab, text="Memory")
        tabs.add(self.clean_tab, text="Cleanup")
        tabs.add(self.proj_tab, text="Projects")
        tabs.add(self.drive_tab, text="Drives")
        tabs.add(self.boost_tab, text="Boost")
        tabs.add(self.set_tab, text="Settings")
        self.tabs = tabs

        self._memory_tab()
        self._cleanup_tab()
        self._projects_tab()
        self._drives_tab()
        self._boost_tab()
        self._start_tray()
        self._settings_tab()
        self.load_background()

        if start_hidden:
            if self.tray:
                self.root.withdraw()
                self.hidden = True
            else:
                self.root.iconify()

        root.after(100, self._pump)
        self._tick()
        self._schedule_auto_clean(first=True)

    # -- window chrome ------------------------------------------------------------

    def _set_icon(self, window=None):
        window = window or self.root
        ico = find_asset("trilogy.ico")
        if IS_WINDOWS and ico:
            # Win32 instead of Tk's iconbitmap, whose .ico reader is fragile
            try:
                from trilogy.winicon import set_window_icon
                if set_window_icon(window, str(ico)):
                    return
            except (OSError, ValueError, tk.TclError):
                log.get().warning("could not set the window icon", exc_info=True)
        if window is not self.root:
            return  # iconphoto(True, ...) on the root covers new windows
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
        self._title = [cv.create_text(0, 0, anchor="sw", text="T R I L O G Y", font=title_font, fill=c)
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
        for i, item in enumerate(self._sub):          # shadow first, then text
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

    # -- background work --------------------------------------------------------

    def run(self, work, done, widgets=(), quiet=False):
        """Run work() on a thread, then done(result) on the UI thread.
        quiet: errors only go to the log, and done(None) is called."""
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
            self.q.put(lambda: self._done(done, res, err, widgets, quiet))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _done(self, done, res, err, widgets, quiet=False):
        self.busy = False
        for w in widgets:
            w.state(["!disabled"])
        if err is not None and quiet:
            done(None)
        elif err is not None:
            text = str(err) or err.__class__.__name__
            if self.hidden and self.tray:
                self.tray.notify(APP_NAME, text)
            else:
                messagebox.showerror(APP_NAME, text)
        else:
            done(res)

    def _pump(self):
        while True:
            try:
                self.q.get_nowait()()
            except queue.Empty:
                break
        self.root.after(80, self._pump)

    # -- memory -----------------------------------------------------------------------

    def _memory_tab(self):
        f = self.mem_tab
        top = ttk.Frame(f)
        top.pack(fill="x")
        self.gauge = Gauge(top, size=int(150 * self.scale), width=int(12 * self.scale))
        self.gauge.pack(side="left", padx=(0, 22))

        stats = ttk.Frame(top)
        stats.pack(side="left", fill="y", pady=4)
        rows = [("used", "Used"), ("avail", "Available"), ("total", "Total"), ("commit", "Commit")]
        if self.admin:
            rows += [("free", "Free"), ("standby", "Standby"), ("modified", "Modified")]
        self.stat = {}
        for i, (key, label) in enumerate(rows):
            ttk.Label(stats, text=label, style="Muted.TLabel").grid(row=i, column=0, sticky="w", padx=(0, 16), pady=1)
            self.stat[key] = ttk.Label(stats, text="-")
            self.stat[key].grid(row=i, column=1, sticky="w", pady=1)

        act = ttk.Frame(f)
        act.pack(fill="x", pady=(12, 8))
        self.opt_btn = ttk.Button(act, text="Optimize", style="Accent.TButton", command=self.optimize)
        self.opt_btn.pack(side="left")
        self.opt_msg = ttk.Label(act, text="", style="Muted.TLabel")
        self.opt_msg.pack(side="left", padx=12)

        areas = ttk.LabelFrame(f, text=" Areas ", padding=(10, 6))
        areas.pack(fill="x", pady=(4, 8))
        self.area_vars = {}
        for i, (key, label) in enumerate(STEP_LABELS.items()):
            var = tk.BooleanVar(value=getattr(self.cfg, key))
            needs = key in ADMIN_STEPS
            cb = ttk.Checkbutton(areas, text=label + (" (admin)" if needs and not self.admin else ""),
                                 variable=var, command=self._save_areas)
            cb.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 24), pady=2)
            if needs and not self.admin:
                cb.state(["disabled"])
            self.area_vars[key] = var

        auto = ttk.LabelFrame(f, text=" Automatic ", padding=(10, 6))
        auto.pack(fill="x")
        self.auto_on = tk.BooleanVar(value=self.cfg.auto_optimize)
        # StringVars: the boxes can hold half-typed text, which an IntVar can't read
        self.auto_pct = tk.StringVar(value=str(self.cfg.auto_threshold))
        self.auto_min = tk.StringVar(value=str(self.cfg.auto_cooldown_min))
        ttk.Checkbutton(auto, text="Optimize when usage goes above", variable=self.auto_on,
                        command=lambda: self._save_auto(tidy=True)).pack(side="left")
        boxes = []
        for var, (lo, hi), label in ((self.auto_pct, AUTO_THRESHOLD_RANGE, "%, at most every"),
                                     (self.auto_min, AUTO_COOLDOWN_RANGE, "min")):
            box = ttk.Spinbox(auto, from_=lo, to=hi, width=4, textvariable=var, command=self._save_auto)
            box.pack(side="left", padx=4)
            # typed values count too, not only the arrows
            box.bind("<FocusOut>", lambda e: self._save_auto(tidy=True), add="+")
            box.bind("<Return>", lambda e: self._save_auto(tidy=True), add="+")
            boxes.append(box)
            ttk.Label(auto, text=label).pack(side="left")
        self.auto_boxes = boxes
        for var in (self.auto_pct, self.auto_min):
            var.trace_add("write", lambda *_: self._save_auto())

    def _areas(self) -> dict[str, bool]:
        return {k: v.get() and (self.admin or k not in ADMIN_STEPS) for k, v in self.area_vars.items()}

    def _save_areas(self):
        for k, v in self.area_vars.items():
            setattr(self.cfg, k, v.get())
        self._save()

    def _save_auto(self, tidy=False):
        vals = auto_values(self.auto_pct.get(), self.auto_min.get())
        if vals is None:
            if tidy:  # left the box empty or with junk: show what is really in use
                self.auto_pct.set(str(self.cfg.auto_threshold))
                self.auto_min.set(str(self.cfg.auto_cooldown_min))
            return
        pct, mins = vals
        if not tidy and (self.auto_pct.get().strip(), self.auto_min.get().strip()) != (str(pct), str(mins)):
            return  # still typing (say the "9" of "90"); applied once it's in range or on Enter
        if tidy:
            if self.auto_pct.get().strip() != str(pct):
                self.auto_pct.set(str(pct))
            if self.auto_min.get().strip() != str(mins):
                self.auto_min.set(str(mins))
        changed = (self.cfg.auto_optimize, self.cfg.auto_threshold, self.cfg.auto_cooldown_min) != \
            (self.auto_on.get(), pct, mins)
        self.auto.threshold, self.auto.cooldown_s = pct, mins * 60
        if changed:
            self.cfg.auto_optimize = self.auto_on.get()
            self.cfg.auto_threshold, self.cfg.auto_cooldown_min = pct, mins
            log.get().info("automatic optimize: %s, above %d%%, every %d min", self.cfg.auto_optimize, pct, mins)
            self._save()

    def _save(self):
        try:
            self.cfg.save()
        except OSError:
            log.get().warning("could not save settings")

    def _tick(self):
        try:
            s = self.be.status()
        except Exception as e:
            self.opt_msg.config(text=f"Cannot read memory status: {e}")
        else:
            if not self.hidden:
                self.gauge.set(s.percent)
                self.stat["used"].config(text=format_bytes(s.used))
                self.stat["avail"].config(text=format_bytes(s.available))
                self.stat["total"].config(text=format_bytes(s.total))
                self.stat["commit"].config(text=f"{format_bytes(s.commit_used)} / {format_bytes(s.commit_total)}")
                for key in ("free", "standby", "modified"):
                    if key in self.stat:
                        val = getattr(s, key)
                        self.stat[key].config(text=format_bytes(val) if val is not None else "-")
            if self.tray:
                self.tray.set_tooltip(f"{APP_NAME}  ·  RAM {s.percent:.0f}% in use")
            if self.auto_on.get() and not self.busy and self.auto.should_run(s):
                self.auto.mark_run()
                self.optimize(auto=True)
        self.root.after(REFRESH_MS, self._tick)

    def optimize(self, auto=False, from_tray=False):
        areas = self._areas()
        if not any(areas.values()):
            self.opt_msg.config(text="Nothing selected under Areas.")
            return

        def done(r):
            msg = f"Freed {format_bytes(r.freed)} in {r.seconds:.1f} s"
            bad = r.failed()
            if bad:
                msg += f"  ({len(bad)} step{'s' if len(bad) > 1 else ''} failed, see log)"
            self.opt_msg.config(text=("Auto: " if auto else "") + msg)
            if from_tray and self.hidden and self.tray:
                self.tray.notify(APP_NAME, msg)

        if self.run(lambda: self.be.optimize(areas), done, [self.opt_btn]):
            self.opt_msg.config(text="Optimizing...")

    # -- cleanup -------------------------------------------------------------------------

    def _cleanup_tab(self):
        f = self.clean_tab
        self.targets = {t.key: t for t in self.be.targets()}
        chosen = set(self.cfg.cleanup_selected) if self.cfg.cleanup_selected is not None else \
            {k for k, t in self.targets.items() if t.default}
        self.checked = {k for k in self.targets if k in chosen}
        self.results: dict[str, ScanResult] = {}

        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        tv = ttk.Treeview(box, columns=("files", "size"), selectmode="browse", height=10)
        tv.heading("#0", text="Item", anchor="w")
        tv.heading("files", text="Files", anchor="e")
        tv.heading("size", text="Size", anchor="e")
        tv.column("#0", width=int(280 * self.scale))
        tv.column("files", width=int(70 * self.scale), anchor="e", stretch=False)
        tv.column("size", width=int(90 * self.scale), anchor="e", stretch=False)
        sb = ttk.Scrollbar(box, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tv = tv

        for group in dict.fromkeys(t.group for t in self.targets.values()):
            tv.insert("", "end", iid="g:" + group, text=group, open=True)
        for key, t in self.targets.items():
            tv.insert("g:" + t.group, "end", iid=key, text=self._label(t), values=("", ""))
        self._paint_checks()
        tv.bind("<Button-1>", self._toggle)
        tv.bind("<space>", lambda e: self._toggle_item(tv.focus()))
        tv.bind("<<TreeviewSelect>>", self._show_note)

        self.note = ttk.Label(f, text="", style="Muted.TLabel")
        self.note.pack(fill="x", pady=(6, 0))

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(8, 0))
        self.scan_btn = ttk.Button(bar, text="Scan", command=self.scan)
        self.details_btn = ttk.Button(bar, text="Details...", command=self.details)
        self.clean_btn = ttk.Button(bar, text="Clean", style="Accent.TButton", command=self.clean)
        self.scan_btn.pack(side="left")
        self.details_btn.pack(side="left", padx=6)
        self.clean_btn.pack(side="right")
        self.details_btn.state(["disabled"])
        self.clean_btn.state(["disabled"])
        self.progress = ttk.Progressbar(f, maximum=100)
        self.progress.pack(fill="x", pady=(8, 4))
        self.clean_msg = ttk.Label(f, text="")
        self.clean_msg.pack(fill="x")
        self.auto_msg = ttk.Label(f, text="", style="Muted.TLabel")
        self.auto_msg.pack(fill="x", pady=(2, 0))

    def _label(self, t) -> str:
        name = t.name + (" (admin)" if t.admin and not self.admin else "")
        return name + ("  · auto" if t.auto_age_hours is not None and self.cfg.auto_clean else "")

    def _paint_checks(self):
        for key, t in self.targets.items():
            mark = CHECKED if key in self.checked else UNCHECKED
            self.tv.item(key, text=f"{mark}  {self._label(t)}")
        for gid in self.tv.get_children(""):
            kids = self.tv.get_children(gid)
            n = sum(k in self.checked for k in kids)
            mark = CHECKED if n == len(kids) else UNCHECKED
            self.tv.item(gid, text=f"{mark}  {gid[2:]}" + (f"  ({n}/{len(kids)})" if 0 < n < len(kids) else ""))
        self._update_totals()

    def _toggle(self, event):
        if self.tv.identify_region(event.x, event.y) != "tree":
            return
        item = self.tv.identify_row(event.y)
        if not item:
            return
        # leave the expand/collapse arrow alone
        if self.tv.identify_element(event.x, event.y).endswith("indicator"):
            return
        self._toggle_item(item)

    def _toggle_item(self, item):
        if not item:
            return
        if item.startswith("g:"):
            kids = set(self.tv.get_children(item))
            if kids <= self.checked:
                self.checked -= kids
            else:
                self.checked |= kids
        else:
            self.checked ^= {item}
        self.cfg.cleanup_selected = sorted(self.checked)
        self._save()
        self._paint_checks()

    def _show_note(self, _event=None):
        sel = self.tv.focus()
        t = self.targets.get(sel)
        r = self.results.get(sel)
        text = t.note if t else ""
        if r and r.errors:
            text = (text + "  |  " if text else "") + r.errors[0]
        self.note.config(text=text)

    def _update_totals(self):
        if not self.results:
            return
        size = sum(self.results[k].size for k in self.checked if k in self.results)
        self.clean_msg.config(text=f"{format_bytes(size)} selected")

    def scan(self):
        self.clean_msg.config(text="Scanning...")
        self.progress.config(mode="indeterminate")
        self.progress.start(10)
        targets = list(self.targets.values())

        def done(results):
            self.progress.stop()
            self.progress.config(mode="determinate", value=0)
            self.results = {r.target.key: r for r in results}
            for r in results:
                files = f"{r.count:,}" if r.count else ("" if r.size else "0")
                self.tv.item(r.target.key, values=(files, format_bytes(r.size) if r.size else "-"))
            for gid in self.tv.get_children(""):
                size = sum(self.results[k].size for k in self.tv.get_children(gid) if k in self.results)
                self.tv.item(gid, values=("", format_bytes(size)))
            total = sum(r.size for r in results)
            self._update_totals()
            self.clean_msg.config(text=f"Found {format_bytes(total)}. " + self.clean_msg.cget("text"))

        self.run(lambda: self.be.scan(targets), done, [self.scan_btn, self.details_btn, self.clean_btn])

    def _selected_results(self):
        return [self.results[k] for k in self.targets if k in self.checked and k in self.results]

    def details(self):
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Files to delete")
        self._set_icon(win)
        win.geometry(f"{int(820 * self.scale)}x{int(440 * self.scale)}")
        tv = ttk.Treeview(win, columns=("size", "path"), show="tree headings")
        tv.heading("#0", text="Item")
        tv.heading("size", text="Size")
        tv.heading("path", text="Path")
        tv.column("#0", width=170, stretch=False)
        tv.column("size", width=80, anchor="e", stretch=False)
        tv.column("path", width=540)
        sb = ttk.Scrollbar(win, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        limit = 2000
        for r in self._selected_results():
            if not r.size and not r.count:
                continue
            parent = tv.insert("", "end", text=r.target.name, values=(format_bytes(r.size), ""))
            if r.target.kind == "recycle_bin":
                tv.item(parent, values=(format_bytes(r.size), f"{r.count} items"))
                continue
            for item in sorted(r.files, key=lambda x: -x.size)[:limit]:
                tv.insert(parent, "end", text="", values=(format_bytes(item.size), str(item.path)))
            if r.count > limit:
                tv.insert(parent, "end", text="", values=("", f"... {r.count - limit:,} more"))

    def clean(self):
        picked = self._selected_results()
        files = sum(r.count for r in picked if r.target.kind == "folder")
        size = sum(r.size for r in picked)
        has_bin = any(r.target.kind == "recycle_bin" and r.count for r in picked)
        if not files and not has_bin:
            self.clean_msg.config(text="Nothing to clean in the selected items.")
            return
        msg = f"Delete {files:,} files ({format_bytes(size)})?"
        if has_bin:
            msg += "\nThe Recycle Bin will be emptied."
        msg += "\n\nDeleted files can't be restored. Files in use are skipped."
        if not messagebox.askyesno(APP_NAME, msg, icon="warning"):
            return

        last = [-1]

        def progress(i, n):
            pct = i * 100 // n
            if pct != last[0]:
                last[0] = pct
                self.q.put(lambda: self.progress.config(value=pct))

        def done(rep):
            self.progress.config(value=100)
            text = f"Deleted {rep.deleted:,} files, freed {format_bytes(rep.freed)}."
            if rep.recycle_bin is False:
                text += " Recycle Bin could not be emptied."
            if rep.skipped:
                text += f" {len(rep.skipped):,} skipped (in use)."
            self.clean_msg.config(text=text)
            self.results = {}
            for key in self.targets:
                self.tv.item(key, values=("", ""))
            for gid in self.tv.get_children(""):
                self.tv.item(gid, values=("", ""))
            self.details_btn.state(["disabled"])
            self.clean_btn.state(["disabled"])

        self.clean_msg.config(text="Cleaning...")
        self.progress.config(value=0)
        self.run(lambda: self.be.clean(picked, progress), done, [self.scan_btn, self.details_btn, self.clean_btn])

    # -- projects --------------------------------------------------------------------------

    def _projects_tab(self):
        f = self.proj_tab
        self.proj_scan: projects.ProjectScan | None = None
        self.proj_items: dict[str, object] = {}      # tree iid -> Project or JunkFolder
        self.proj_checked: set[str] = set()          # iids of ticked junk folders

        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Search in").pack(anchor="w")
        row = ttk.Frame(top)
        row.pack(fill="x", pady=(2, 0))
        self.root_list = tk.Listbox(row, height=3, activestyle="none", relief="flat", bg=FIELD, fg=FG,
                                    selectbackground=theme.SELECT, selectforeground=FG, borderwidth=0,
                                    highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE,
                                    font=(theme.FAMILY, 9))
        self.root_list.pack(side="left", fill="x", expand=True)
        btns = ttk.Frame(row)
        btns.pack(side="right", padx=(6, 0))
        self.root_add = ttk.Button(btns, text="Add folder...", command=self.add_project_root)
        self.root_add.pack(fill="x")
        self.root_del = ttk.Button(btns, text="Remove", command=self.remove_project_root)
        self.root_del.pack(fill="x", pady=(4, 0))
        self._fill_roots()

        row = ttk.Frame(f)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Tick projects not changed for").pack(side="left")
        self.idle_var = tk.StringVar(value=str(self.cfg.project_idle_days))
        sp = ttk.Spinbox(row, from_=0, to=3650, increment=7, width=5, textvariable=self.idle_var,
                         command=self._idle_changed)
        sp.pack(side="left", padx=6)
        sp.bind("<Return>", lambda e: self._idle_changed())
        sp.bind("<FocusOut>", lambda e: self._idle_changed())
        ttk.Label(row, text="days or more").pack(side="left")

        box = ttk.Frame(f)
        box.pack(fill="both", expand=True, pady=(8, 0))
        tv = ttk.Treeview(box, columns=("age", "size"), selectmode="browse", height=8)
        tv.heading("#0", text="Project", anchor="w")
        tv.heading("age", text="Last change", anchor="w")
        tv.heading("size", text="Size", anchor="e")
        tv.column("#0", width=int(280 * self.scale))
        tv.column("age", width=int(120 * self.scale), stretch=False)
        tv.column("size", width=int(80 * self.scale), anchor="e", stretch=False)
        sb = ttk.Scrollbar(box, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tv.bind("<Button-1>", self._proj_click)
        tv.bind("<space>", lambda e: self._proj_toggle(tv.focus()))
        tv.bind("<<TreeviewSelect>>", self._proj_note)
        self.proj_tv = tv

        self.proj_note = _wrapping_label(f, PROJECTS_TEXT)
        self.proj_note.pack(fill="x", pady=(6, 0))

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(8, 0))
        self.proj_scan_btn = ttk.Button(bar, text="Scan", command=self.scan_projects)
        self.proj_open_btn = ttk.Button(bar, text="Open folder", command=self.open_project)
        self.proj_clean_btn = ttk.Button(bar, text="Delete", style="Accent.TButton", command=self.clean_projects)
        self.proj_scan_btn.pack(side="left")
        self.proj_open_btn.pack(side="left", padx=6)
        self.proj_clean_btn.pack(side="right")
        self.proj_open_btn.state(["disabled"])
        self.proj_clean_btn.state(["disabled"])
        self.proj_progress = ttk.Progressbar(f, maximum=100)
        self.proj_progress.pack(fill="x", pady=(8, 4))
        self.proj_msg = ttk.Label(f, text="")
        self.proj_msg.pack(fill="x")

    def _project_roots(self) -> list[str]:
        if self.cfg.project_roots is not None:
            return list(self.cfg.project_roots)
        try:
            return [str(p) for p in self.be.project_default_roots()]
        except OSError:
            return []

    def _fill_roots(self):
        self.root_list.delete(0, "end")
        for r in self._project_roots():
            self.root_list.insert("end", r)

    def add_project_root(self):
        path = filedialog.askdirectory(parent=self.root, title="Folder with your projects", mustexist=True)
        if not path:
            return
        path = os.path.normpath(path)
        why = self.be.project_check_root(path)
        if why:
            messagebox.showinfo(APP_NAME, why)
            return
        roots = self._project_roots()
        if os.path.normcase(path) not in {os.path.normcase(r) for r in roots}:
            roots.append(path)
        self.cfg.project_roots = roots
        self._save()
        self._fill_roots()

    def remove_project_root(self):
        sel = self.root_list.curselection()
        if not sel:
            self.proj_msg.config(text="Pick a folder in the list first.")
            return
        roots = self._project_roots()
        del roots[sel[0]]
        self.cfg.project_roots = roots
        self._save()
        self._fill_roots()

    def _idle_days(self) -> int:
        try:
            return min(max(int(self.idle_var.get()), 0), 3650)
        except ValueError:
            return self.cfg.project_idle_days

    def _idle_changed(self):
        days = self._idle_days()
        self.idle_var.set(str(days))
        if days == self.cfg.project_idle_days:
            return
        self.cfg.project_idle_days = days
        self._save()
        if self.proj_scan:
            self._pick_defaults()
            self._paint_projects()

    def _pick_defaults(self):
        picked = projects.default_pick(self.proj_scan, self.cfg.project_idle_days)
        self.proj_checked = {iid for iid, item in self.proj_items.items()
                             if isinstance(item, projects.JunkFolder) and str(item.path) in picked}

    def _junk_label(self, j) -> str:
        return f"{j.path.name}  ·  {j.kind.name}"

    def _project_label(self, p) -> str:
        try:
            rel = p.path.relative_to(p.root)
            name = str(Path(p.root.name) / rel) if str(rel) != "." else p.root.name
        except ValueError:
            name = p.path.name
        return name

    def _paint_projects(self):
        tv = self.proj_tv
        for pid in tv.get_children(""):
            kids = tv.get_children(pid)
            for k in kids:
                mark = CHECKED if k in self.proj_checked else UNCHECKED
                tv.item(k, text=f"{mark}  {self._junk_label(self.proj_items[k])}")
            n = sum(k in self.proj_checked for k in kids)
            mark = CHECKED if kids and n == len(kids) else UNCHECKED
            tv.item(pid, text=f"{mark}  {self._project_label(self.proj_items[pid])}"
                    + (f"  ({n}/{len(kids)})" if 0 < n < len(kids) else ""))
        picked = self._picked_junk()
        size = sum(j.size for j in picked)
        total = self.proj_scan.size if self.proj_scan else 0
        if self.proj_scan:
            self.proj_msg.config(text=f"Found {format_bytes(total)} in {len(self.proj_scan.projects)} "
                                      f"project{'s' if len(self.proj_scan.projects) != 1 else ''}. "
                                      f"{format_bytes(size)} selected.")
        if picked:
            self.proj_clean_btn.state(["!disabled"])
        else:
            self.proj_clean_btn.state(["disabled"])

    def _picked_junk(self):
        return [self.proj_items[i] for i in sorted(self.proj_checked) if i in self.proj_items]

    def _proj_click(self, event):
        if self.proj_tv.identify_region(event.x, event.y) != "tree":
            return
        item = self.proj_tv.identify_row(event.y)
        if not item or self.proj_tv.identify_element(event.x, event.y).endswith("indicator"):
            return
        self._proj_toggle(item)

    def _proj_toggle(self, item):
        if not item or item not in self.proj_items:
            return
        if item.startswith("p"):
            kids = set(self.proj_tv.get_children(item))
            if kids <= self.proj_checked:
                self.proj_checked -= kids
            else:
                self.proj_checked |= kids
        else:
            self.proj_checked ^= {item}
        self._paint_projects()

    def _proj_note(self, _event=None):
        item = self.proj_items.get(self.proj_tv.focus())
        if isinstance(item, projects.JunkFolder):
            text = str(item.path) + (f"  ·  {item.kind.note}" if item.kind.note else "")
        elif item is not None:
            text = str(item.path)
        else:
            text = ""
        self.proj_note.config(text=text)
        self.proj_open_btn.state(["!disabled"] if item is not None else ["disabled"])

    def _throttled(self, fn, every_s=0.15):
        last = [0.0]

        def call(*args):
            now = time.monotonic()
            if now - last[0] >= every_s:
                last[0] = now
                self.q.put(lambda: fn(*args))
        return call

    def scan_projects(self):
        self._idle_changed()
        roots = self._project_roots()
        if not roots:
            self.proj_msg.config(text="Add a folder to search first.")
            return
        widgets = [self.proj_scan_btn, self.proj_clean_btn, self.root_add, self.root_del]

        def show(folder):
            if self.busy:
                self.proj_msg.config(text="Searching " + _short(folder, 70))

        progress = self._throttled(show)

        def done(res):
            self.proj_progress.stop()
            self.proj_progress.config(mode="determinate", value=0)
            self.proj_scan = res
            tv = self.proj_tv
            tv.delete(*tv.get_children(""))
            self.proj_items = {}
            for i, p in enumerate(res.projects):
                pid = f"p{i}"
                self.proj_items[pid] = p
                tv.insert("", "end", iid=pid, open=True,
                          values=(projects.describe_age(p.idle_days()), format_bytes(p.size)))
                for n, j in enumerate(p.junk):
                    jid = f"j{i}.{n}"
                    self.proj_items[jid] = j
                    tv.insert(pid, "end", iid=jid, values=("", format_bytes(j.size)))
            self._pick_defaults()
            self._paint_projects()
            if not res.projects:
                self.proj_msg.config(text="Nothing found. Add the folder where you keep your projects.")
            if res.errors:
                self.proj_note.config(text=res.errors[0])
            self.proj_open_btn.state(["disabled"])

        self.proj_msg.config(text="Searching...")
        self.proj_progress.config(mode="indeterminate")
        self.proj_progress.start(10)
        if not self.run(lambda: self.be.project_scan(roots, progress), done, widgets):
            self.proj_progress.stop()
            self.proj_progress.config(mode="determinate", value=0)
            self.proj_msg.config(text="Wait for the current task to finish first.")

    def open_project(self):
        item = self.proj_items.get(self.proj_tv.focus())
        if item is None:
            return
        path = item.path if isinstance(item, projects.Project) else item.path.parent
        _open_folder(str(path))

    def clean_projects(self):
        picked = self._picked_junk()
        if not picked:
            return
        size = sum(j.size for j in picked)
        owners = {str(j.path.parent) for j in picked}
        msg = (f"Delete {len(picked):,} folder{'s' if len(picked) != 1 else ''} "
               f"({format_bytes(size)}) from {len(owners)} project{'s' if len(owners) != 1 else ''}?\n\n"
               "Your code is not touched. These folders come back when you install or build again "
               "(npm install, cargo build and so on), which can take a while and may download packages.\n\n"
               "Deleted files can't be restored. Files in use are skipped.")
        if not messagebox.askyesno(APP_NAME, msg, icon="warning"):
            return
        widgets = [self.proj_scan_btn, self.proj_clean_btn, self.root_add, self.root_del]
        last = [-1]

        def progress(i, n):
            pct = i * 100 // n
            if pct != last[0]:
                last[0] = pct
                self.q.put(lambda: self.proj_progress.config(value=pct))

        def done(rep):
            self.proj_progress.config(value=100)
            text = (f"Deleted {rep.folders:,} folder{'s' if rep.folders != 1 else ''}, "
                    f"freed {format_bytes(rep.freed)}.")
            if rep.skipped:
                text += f" {len(rep.skipped):,} skipped (in use or changed), see the log."
            self.proj_scan = None
            self.proj_items = {}
            self.proj_checked = set()
            self.proj_tv.delete(*self.proj_tv.get_children(""))
            self.proj_msg.config(text=text)
            self.proj_open_btn.state(["disabled"])
            self.proj_clean_btn.state(["disabled"])

        if self.run(lambda: self.be.project_clean(picked, progress), done, widgets):
            self.proj_msg.config(text="Deleting...")
            self.proj_progress.config(value=0)
        else:
            self.proj_msg.config(text="Wait for the current task to finish first.")

    # -- drives ---------------------------------------------------------------------------

    def _drives_tab(self):
        f = self.drive_tab
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Drive").pack(side="left")
        try:
            drives = self.be.drives()
        except Exception:
            drives = []
        self.drive = tk.StringVar(value=drives[0] if drives else "")
        ttk.Combobox(row, textvariable=self.drive, values=drives, width=4, state="readonly").pack(side="left", padx=6)
        self.type_btn = ttk.Button(row, text="Check type", command=self.check_type)
        self.type_btn.pack(side="left")
        self.trim_btn = ttk.Button(row, text="Run TRIM", command=self.retrim)
        self.trim_btn.pack(side="left", padx=6)
        self.media = ttk.Label(row, text="")
        self.media.pack(side="left", padx=6)
        if not self.admin:
            self.trim_btn.state(["disabled"])

        self.trim_note = _wrapping_label(
            f, "Runs Optimize-Volume -ReTrim on SSDs. Hard disks are skipped; nothing is ever defragmented."
            + ("" if self.admin else " Requires administrator."))
        self.trim_note.pack(fill="x", pady=(10, 8))
        out = ttk.Frame(f)
        out.pack(fill="both", expand=True)
        self.out = tk.Text(out, height=10, wrap="word", font=(theme.MONO, 9), relief="flat", bg=FIELD, fg=FG,
                           insertbackground=FG, borderwidth=0, highlightthickness=1, highlightbackground=LINE,
                           highlightcolor=LINE, padx=8, pady=6)
        osb = ttk.Scrollbar(out, orient="vertical", command=self.out.yview)
        self.out.configure(yscrollcommand=osb.set)
        self.out.pack(side="left", fill="both", expand=True)
        osb.pack(side="right", fill="y")

    def _drive_widgets(self):
        return [self.type_btn] + ([self.trim_btn] if self.admin else [])

    def check_type(self):
        d = self.drive.get()
        if d:
            self.media.config(text="...")
            self.run(lambda: self.be.media_type(d), lambda m: self.media.config(text=f"{d}: {m}"),
                     self._drive_widgets())

    def retrim(self):
        d = self.drive.get()
        if not d:
            return

        def done(r):
            self.media.config(text=f"{d}: {r.media}")
            self.out.insert("end", r.output + "\n")
            if r.media != HDD:
                self.out.insert("end", "Done.\n" if r.ok else "Failed (exit code != 0).\n")
            self.out.see("end")

        self.out.delete("1.0", "end")
        self.out.insert("end", f"> Optimize-Volume -DriveLetter {d} -ReTrim\n")
        self.run(lambda: self.be.retrim(d), done, self._drive_widgets())

    # -- boost -------------------------------------------------------------------------------

    def _boost_tab(self):
        f = self.boost_tab
        box = ttk.LabelFrame(f, text=" Make Windows lighter ", padding=(10, 6))
        box.pack(fill="x")
        chosen = set(self.cfg.boost_selected) if self.cfg.boost_selected is not None \
            else self.be.boost_defaults()
        self.boost_vars: dict[str, tk.BooleanVar] = {}
        self.boost_state: dict[str, ttk.Label] = {}
        for t in boost.TWEAKS:
            row = ttk.Frame(box)
            row.pack(fill="x", pady=(4, 0))
            var = tk.BooleanVar(value=t.key in chosen)
            ttk.Checkbutton(row, text=t.name, variable=var, command=self._save_boost_choice).pack(side="left")
            state = ttk.Label(row, text="", style="Muted.TLabel")
            state.pack(side="right")
            self.boost_vars[t.key], self.boost_state[t.key] = var, state
            _wrapping_label(box, t.note).pack(fill="x", padx=(22, 0))
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(10, 2))
        self.boost_btn = ttk.Button(row, text="Boost", style="Accent.TButton", command=self.boost)
        self.boost_btn.pack(side="left")
        self.undo_btn = ttk.Button(row, text="Undo boost", command=self.undo_boost)
        self.undo_btn.pack(side="left", padx=6)
        self.boost_msg = ttk.Label(row, text="", style="Muted.TLabel")
        self.boost_msg.pack(side="left", padx=6)

        sbox = ttk.LabelFrame(f, text=" Apps that start with Windows ", padding=(10, 6))
        sbox.pack(fill="both", expand=True, pady=(10, 0))
        _wrapping_label(sbox, "Fewer apps here means a faster start and more free memory. The apps stay "
                              "installed; it's the same switch as in Task Manager and counts from the "
                              "next sign-in.").pack(fill="x", pady=(0, 6))
        row = ttk.Frame(sbox)
        row.pack(side="bottom", fill="x", pady=(6, 0))   # packed first so it never gets cut off
        self.st_off = ttk.Button(row, text="Don't start", command=lambda: self.switch_startup(False))
        self.st_off.pack(side="left")
        self.st_on = ttk.Button(row, text="Start", command=lambda: self.switch_startup(True))
        self.st_on.pack(side="left", padx=6)
        self.startup_msg = ttk.Label(row, text="", style="Muted.TLabel")
        self.startup_msg.pack(side="left", padx=6)
        lst = ttk.Frame(sbox)
        lst.pack(fill="both", expand=True)
        tv = ttk.Treeview(lst, columns=("state", "src"), selectmode="extended", height=3)
        tv.heading("#0", text="App", anchor="w")
        tv.heading("state", text="Starts", anchor="w")
        tv.heading("src", text="For", anchor="w")
        tv.column("#0", width=int(260 * self.scale))
        tv.column("state", width=int(72 * self.scale), stretch=False)
        tv.column("src", width=int(110 * self.scale), stretch=False)
        ssb = ttk.Scrollbar(lst, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=ssb.set)
        tv.pack(side="left", fill="both", expand=True)
        ssb.pack(side="right", fill="y")
        tv.bind("<<TreeviewSelect>>", lambda e: self._startup_buttons())
        self.startup_tv = tv
        self.startup: dict[str, object] = {}
        self._refresh_boost()

    def _save_boost_choice(self):
        self.cfg.boost_selected = [k for k, v in self.boost_vars.items() if v.get()]
        self._save()

    def _refresh_boost(self):
        try:
            states = self.be.boost_states()
            can_undo = self.be.boost_can_undo()
        except Exception:
            log.get().exception("cannot read boost state")
            states, can_undo = {}, False
        for key, label in self.boost_state.items():
            on = states.get(key, False)
            label.config(text="on" if on else "off", style="Good.TLabel" if on else "Muted.TLabel")
        self.undo_btn.state(["!disabled"] if can_undo else ["disabled"])
        self._refresh_startup()

    def _refresh_startup(self):
        tv = self.startup_tv
        keep = set(tv.selection())
        tv.delete(*tv.get_children())
        try:
            items = self.be.startup_items()
        except Exception:
            log.get().exception("cannot list startup apps")
            items = []
        self.startup = {i.key: i for i in items}
        for i in items:
            who = i.source.replace(" folder", "")
            if i.needs_admin and not self.admin:
                who += " (admin)"
            tv.insert("", "end", iid=i.key, text=i.name, values=("yes" if i.enabled else "no", who))
        tv.selection_set([k for k in keep if k in self.startup])
        if not items:
            self.startup_msg.config(text="No startup apps found.")
        self._startup_buttons()

    def _startup_selected(self):
        return [self.startup[k] for k in self.startup_tv.selection() if k in self.startup]

    def _startup_buttons(self):
        sel = [i for i in self._startup_selected() if self.admin or not i.needs_admin]
        self.st_off.state(["!disabled"] if any(i.enabled for i in sel) else ["disabled"])
        self.st_on.state(["!disabled"] if any(not i.enabled for i in sel) else ["disabled"])

    def switch_startup(self, enabled: bool):
        picked = [i for i in self._startup_selected() if i.enabled != enabled]
        skipped = [i for i in picked if i.needs_admin and not self.admin]
        done = 0
        for i in picked:
            if i in skipped:
                continue
            try:
                self.be.set_startup(i, enabled)
                done += 1
            except OSError as e:
                log.get().warning("startup %s: %s", i.name, e)
                skipped.append(i)
        verb = "will start" if enabled else "won't start"
        msg = f"{done} app{'s' if done != 1 else ''} {verb} with Windows."
        if skipped:
            msg += f" {len(skipped)} need{'s' if len(skipped) == 1 else ''} Restart as admin."
        self.startup_msg.config(text=msg)
        self._refresh_startup()

    def boost(self):
        keys = [k for k, v in self.boost_vars.items() if v.get()]
        if not keys:
            self.boost_msg.config(text="Nothing ticked.")
            return
        names = {t.key: t.name for t in boost.TWEAKS}

        def done(rep):
            parts = []
            if rep.applied or rep.already:
                parts.append("Done." if not rep.failed else "Partly done.")
            for key, why in rep.failed:
                parts.append(f"{names[key]}: {why}.")
            self.boost_msg.config(text=" ".join(parts))
            self._refresh_boost()

        if self.run(lambda: self.be.boost_apply(keys), done, [self.boost_btn, self.undo_btn]):
            self.boost_msg.config(text="Applying...")

    def undo_boost(self):
        def done(n):
            self.boost_msg.config(text=f"Put back {n} setting{'s' if n != 1 else ''} as they were.")
            self._refresh_boost()

        if self.run(self.be.boost_undo, done, [self.boost_btn, self.undo_btn]):
            self.boost_msg.config(text="Undoing...")

    # -- settings -----------------------------------------------------------------------------

    def _settings_tab(self):
        f = self.set_tab

        start = ttk.LabelFrame(f, text=" Startup and tray ", padding=(10, 6))
        start.pack(fill="x")
        try:
            on = self.be.autostart_enabled()
        except OSError:
            on = False
        self.autostart_var = tk.BooleanVar(value=on)
        ttk.Checkbutton(start, text="Start with Windows (in the tray)", variable=self.autostart_var,
                        command=self._toggle_autostart).pack(anchor="w", pady=2)
        self.tray_var = tk.BooleanVar(value=self.cfg.close_to_tray)
        cb = ttk.Checkbutton(start, text="Closing the window keeps Trilogy running in the tray",
                             variable=self.tray_var, command=self._toggle_tray)
        cb.pack(anchor="w", pady=2)
        if self.tray:
            note = ("Windows starts it without admin rights, so the admin-only memory areas are skipped "
                    "until you use Restart as admin.")
        else:
            cb.state(["disabled"])
            note = "Tray icon is Windows only (demo)." if self.be.demo else "Tray icon could not be created."
        _wrapping_label(start, note).pack(fill="x", pady=(4, 2))

        ac = ttk.LabelFrame(f, text=" Automatic cleanup ", padding=(10, 6))
        ac.pack(fill="x", pady=(10, 0))
        self.auto_clean_var = tk.BooleanVar(value=self.cfg.auto_clean)
        ttk.Checkbutton(ac, text="Clean junk files automatically", variable=self.auto_clean_var,
                        command=self._toggle_auto_clean).pack(anchor="w", pady=2)
        _wrapping_label(ac, AUTO_CLEAN_TEXT).pack(fill="x", pady=(2, 2))
        self.auto_info = ttk.Label(ac, text="", style="Muted.TLabel")
        self.auto_info.pack(fill="x")

        look = ttk.LabelFrame(f, text=" Background ", padding=(10, 6))
        look.pack(fill="x", pady=(10, 0))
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
                              "(see docs\\DEVELOPING.md).").pack(fill="x")

        misc = ttk.Frame(f)
        misc.pack(fill="x", pady=(12, 0))
        ttk.Button(misc, text="Open logs", command=self.open_logs).pack(side="left")
        if not self.admin:
            ttk.Button(misc, text="Restart as admin", command=self.elevate).pack(side="left", padx=6)
        ttk.Label(misc, text=f"{APP_NAME} {__version__}", style="Muted.TLabel").pack(side="right")

    def _toggle_autostart(self):
        want = self.autostart_var.get()
        try:
            self.be.set_autostart(want)
        except OSError as e:
            self.autostart_var.set(not want)
            messagebox.showerror(APP_NAME, f"Could not change the startup entry: {e}")
            return
        log.get().info("start with Windows: %s", want)

    # -- automatic cleanup ------------------------------------------------------------------

    def _schedule_auto_clean(self, first=False):
        if self._auto_clean_job:
            self.root.after_cancel(self._auto_clean_job)
            self._auto_clean_job = None
        if not self.cfg.auto_clean:
            self._next_auto_clean = 0.0
            self._show_auto_clean()
            return
        now = time.time()
        due = self.cfg.last_auto_clean + AUTO_CLEAN_EVERY_S
        delay = max(due - now, AUTO_CLEAN_FIRST_DELAY_S if first else 0, 1)
        self._next_auto_clean = now + delay
        self._auto_clean_job = self.root.after(int(delay * 1000), self._auto_clean_now)
        self._show_auto_clean()

    def _auto_clean_now(self):
        self._auto_clean_job = None
        if self.busy:  # a scan, clean or optimize is running; try again shortly
            self._auto_clean_job = self.root.after(60_000, self._auto_clean_now)
            return

        def done(rep):
            self.cfg.last_auto_clean = time.time()
            self._save()
            if rep is None:
                self._last_auto_text = "Last automatic cleanup failed (see log)."
            else:
                self._last_auto_text = (f"Last automatic cleanup {time.strftime('%H:%M')}: "
                                        f"{rep.deleted:,} files, {format_bytes(rep.freed)} freed.")
            self._schedule_auto_clean()

        self.run(self.be.auto_clean, done, quiet=True)

    def _show_auto_clean(self):
        if not self.cfg.auto_clean:
            text = "Automatic cleanup is off."
        else:
            text = getattr(self, "_last_auto_text", "") or "Automatic cleanup is on."
            text += f" Next run around {time.strftime('%H:%M', time.localtime(self._next_auto_clean))}."
        for name in ("auto_msg", "auto_info"):
            if hasattr(self, name):
                getattr(self, name).config(text=text)

    def _toggle_auto_clean(self):
        self.cfg.auto_clean = self.auto_clean_var.get()
        self._save()
        log.get().info("automatic cleanup: %s", self.cfg.auto_clean)
        self._schedule_auto_clean(first=True)
        self._paint_checks()

    def _toggle_tray(self):
        self.cfg.close_to_tray = self.tray_var.get()
        self._save()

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

    # -- tray --------------------------------------------------------------------------------------

    def _start_tray(self):
        if not getattr(self.be, "tray", False):
            return
        from trilogy.tray import Tray
        ico = find_asset("trilogy.ico")
        t = Tray(str(ico) if ico else None, APP_NAME,
                 on_open=lambda: self.q.put(self.show),
                 on_optimize=lambda: self.q.put(lambda: self.optimize(from_tray=True)),
                 on_exit=lambda: self.q.put(self.quit))
        t.start()
        t.ready.wait(3)
        if t.ok:
            self.tray = t
        else:
            log.get().warning("tray icon could not be created")
            t.stop()

    def show(self):
        self.hidden = False
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def hide(self):
        self.root.withdraw()
        self.hidden = True
        if not self.cfg.tray_hint_shown and self.tray:
            self.tray.notify(APP_NAME, "Still running in the tray. Right-click the icon for Optimize now or Exit.")
            self.cfg.tray_hint_shown = True
            self._save()

    # -- misc ----------------------------------------------------------------------------------------

    def open_logs(self):
        _open_folder(str(log_dir()))

    def elevate(self):
        if self.busy:
            messagebox.showinfo(APP_NAME, "Wait for the current task to finish first.")
            return
        if self.be.relaunch_as_admin():
            self.quit()

    def close(self):
        if self.tray and self.cfg.close_to_tray:
            self.hide()
        else:
            self.quit()

    def quit(self):
        self._save()
        if self.tray:
            self.tray.stop()
        # free Tk images here, on the UI thread, while Tk is still running
        self.cv.itemconfigure(self._bg_item, image="")
        if self._emblem:
            self.cv.itemconfigure(self._emblem, image="")
        self._images.clear()
        self.root.destroy()


def _open_folder(path: str) -> None:
    try:
        if IS_WINDOWS:
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
    except OSError:
        messagebox.showinfo(APP_NAME, path)


def _short(path: str, limit: int) -> str:
    return path if len(path) <= limit else "..." + path[-(limit - 3):]


def _wrapping_label(master, text: str) -> ttk.Label:
    label = ttk.Label(master, text=text, style="Muted.TLabel", justify="left")
    label.bind("<Configure>", lambda e: label.config(wraplength=max(e.width - 8, 200)))
    return label


def _dpi_aware():
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


def main(argv: list[str] | None = None):
    argv = sys.argv[1:] if argv is None else argv
    logfile = log.setup()
    log.enable_crash_log()
    sys.excepthook = log.log_uncaught
    log.get().info("start %s %s %s", APP_NAME, __version__, " ".join(argv))
    from trilogy import backend, instance
    if not instance.acquire(wait_s=8 if "--relaunched" in argv else 0):
        from trilogy.tray import signal_running_instance
        signal_running_instance()
        log.get().info("already running, asked the other copy to show itself")
        return
    try:
        be = backend.create()
    except OSError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    try:
        be.refresh_autostart()
    except OSError:
        pass

    _dpi_aware()
    root = tk.Tk()
    root.report_callback_exception = _report_callback_exception
    gc_guard = MainThreadGC(root.after)
    gc_guard.start()
    scale = max(1.0, root.winfo_fpixels("1i") / 96)
    theme.apply(root, scale)
    app = App(root, be, Settings.load(), scale=scale, start_hidden="--minimized" in argv)
    log.get().debug("log file %s", logfile)
    root.mainloop()

    del app, root
    gc_guard.stop()
    log.get().info("exit")
    logging.shutdown()
    if IS_WINDOWS:
        # Skip interpreter teardown: Tcl doesn't always survive being torn down
        # after its windows are gone, and there is nothing left to clean up.
        os._exit(0)


def _report_callback_exception(exc_type, exc, tb):
    log.get().error("error in UI callback", exc_info=(exc_type, exc, tb))
    messagebox.showerror(APP_NAME, f"{exc_type.__name__}: {exc}\n\nDetails are in the log.")


if __name__ == "__main__":
    main()
