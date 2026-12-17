from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from trilogymd import APP_NAME, __version__, dnd, jobs, log, media, process, theme, tools, ytdlp
from trilogymd.gcguard import MainThreadGC
from trilogymd.settings import Settings
from trilogymd.theme import BASE, FG
from trilogymd.util import (IS_WINDOWS, bin_dir, downloads_dir, find_asset, find_urls, format_bytes,
                            format_duration, log_dir, open_in_explorer, output_path, parse_time)

PUMP_MS = 80
FILETYPES = [("Video and audio", " ".join("*" + e for e in sorted(media.MEDIA_EXTS))), ("All files", "*.*")]


def load_picture(path: Path) -> tk.PhotoImage | None:
    try:
        return tk.PhotoImage(file=str(path))
    except tk.TclError:
        return None


@dataclass
class Row:
    path: Path
    info: media.Info | None = None
    output: Path | None = None


class FileList(ttk.Frame):
    """Files waiting for Convert or Compress."""

    def __init__(self, master, app: "App", hint: str):
        super().__init__(master)
        self.app = app
        self.rows: dict[str, Row] = {}

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Label(bar, text=hint, style="Muted.TLabel").pack(side="left")
        ttk.Button(bar, text="Clear", command=self.clear).pack(side="right")
        ttk.Button(bar, text="Remove", command=self.remove_selected).pack(side="right", padx=(0, 6))
        ttk.Button(bar, text="Add files…", command=self.browse).pack(side="right", padx=(0, 6))

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("length", "size", "status"), show="tree headings",
                                 selectmode="extended", height=6)
        self.tree.heading("#0", text="File", anchor="w")
        self.tree.heading("length", text="Length", anchor="w")
        self.tree.heading("size", text="Size", anchor="w")
        self.tree.heading("status", text="Status", anchor="w")
        s = app.scale
        self.tree.column("#0", width=int(250 * s), stretch=True)
        self.tree.column("length", width=int(64 * s), stretch=False)
        self.tree.column("size", width=int(76 * s), stretch=False)
        self.tree.column("status", width=int(250 * s), stretch=True)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Double-1>", self._open_row)
        self.empty = ttk.Label(box, text="Drop video or audio files here", style="Muted.TLabel",
                               background=theme.FIELD)
        self.empty.place(relx=0.5, rely=0.55, anchor="center")
        for w in (self, self.tree, self.empty):
            dnd.accept(w, self.add_paths, None)

    def browse(self):
        names = filedialog.askopenfilenames(parent=self, title="Add files", filetypes=FILETYPES)
        if names:
            self.add_paths(list(names))

    def add_paths(self, paths: list[str]) -> int:
        added = 0
        known = {r.path for r in self.rows.values()}
        for p in expand(paths):
            if p in known:
                continue
            known.add(p)
            try:
                size = p.stat().st_size
            except OSError:
                continue
            iid = self.tree.insert("", "end", text=p.name, values=("", format_bytes(size), "Reading…"))
            self.rows[iid] = Row(p)
            self.app.probe_later(self, iid, p)
            added += 1
        self._update_empty()
        return added

    def set_info(self, iid: str, info: media.Info | None, error: str | None = None):
        if iid not in self.rows:
            return
        self.rows[iid].info = info
        if info:
            self.tree.set(iid, "length", format_duration(info.duration))
            kind = f"{info.height}p" if info.has_video and info.height else ("audio" if not info.has_video else "")
            self.tree.set(iid, "status", "Ready" + (f"  ·  {kind}" if kind else ""))
        else:
            self.tree.set(iid, "status", error or "Ready")

    def set_status(self, iid: str, text: str):
        if iid in self.rows:
            self.tree.set(iid, "status", text)

    def remove_selected(self):
        if self.app.busy:
            return
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self.rows.pop(iid, None)
        self._update_empty()

    def clear(self):
        if self.app.busy:
            return
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        self._update_empty()

    def items(self) -> list[tuple[str, Row]]:
        return [(iid, self.rows[iid]) for iid in self.tree.get_children() if iid in self.rows]

    def _update_empty(self):
        if self.rows:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.55, anchor="center")

    def _open_row(self, event):
        iid = self.tree.identify_row(event.y)
        row = self.rows.get(iid)
        if row:
            target = row.output if row.output and row.output.exists() else row.path
            open_in_explorer(target, select=True)


def expand(paths: list[str]) -> list[Path]:
    """Files as given, plus the media files inside dropped folders."""
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            out += sorted((c for c in p.iterdir() if c.is_file() and c.suffix.lower() in media.MEDIA_EXTS),
                          key=lambda c: c.name.lower())
        elif p.is_file():
            out.append(p)
    return out


class App:
    def __init__(self, root: tk.Tk, settings: Settings, scale: float = 1.0):
        self.root = root
        self.cfg = settings
        self.scale = scale
        self.q: queue.Queue = queue.Queue()
        self.runner = process.Runner()
        self.busy: str | None = None          # key of the tab whose job is running
        self.box = jobs.Toolbox.find()
        self._images: dict[str, tk.PhotoImage | None] = {}
        self._probe_q: queue.Queue = queue.Queue()
        self.last_output: dict[str, Path] = {}

        root.title(APP_NAME)
        self._set_icon()
        w, h = int(900 * scale), int(660 * scale)
        root.geometry(f"{min(w, root.winfo_screenwidth() - 40)}x{min(h, root.winfo_screenheight() - 80)}")
        root.minsize(int(720 * scale), int(560 * scale))
        root.protocol("WM_DELETE_WINDOW", self.close)

        self._header()
        panel = ttk.Frame(root, padding=(14, 10, 14, 12))
        panel.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.tabs = ttk.Notebook(panel)
        self.tabs.pack(fill="both", expand=True)
        self.pages: dict[str, ttk.Frame] = {}
        for key, title in (("download", "Download"), ("convert", "Convert"), ("compress", "Compress"),
                           ("trim", "Trim"), ("settings", "Settings")):
            page = ttk.Frame(self.tabs, padding=(6, 14, 6, 6))
            self.tabs.add(page, text=title)
            self.pages[key] = page
        self.controls: dict[str, dict[str, ttk.Widget]] = {}
        self._download_tab()
        self._convert_tab()
        self._compress_tab()
        self._trim_tab()
        self._settings_tab()
        dnd.accept(root, self._dropped_files, self._dropped_text)

        threading.Thread(target=self._prober, name="probe", daemon=True).start()
        root.after(PUMP_MS, self._pump)
        root.after(400, self._first_run)

    # -- window -------------------------------------------------------------------

    def _set_icon(self):
        ico = find_asset("trilogymd.ico")
        if IS_WINDOWS and ico:
            try:
                from trilogymd.winicon import set_window_icon
                if set_window_icon(self.root, str(ico)):
                    return
            except (OSError, ValueError, tk.TclError):
                log.get().warning("could not set the window icon", exc_info=True)
        png = find_asset("icon.png")
        img = load_picture(png) if png else None
        if img:
            self._images["icon"] = img
            self.root.iconphoto(True, img)

    def _header(self):
        bar = tk.Frame(self.root, bg=BASE)
        bar.pack(fill="x", padx=18, pady=(14, 10))
        png = find_asset("emblem.png")
        img = load_picture(png) if png else None
        if img:
            factor = max(1, round(img.height() / (40 * self.scale)))
            img = img.subsample(factor) if factor > 1 else img
            self._images["emblem"] = img
            tk.Label(bar, image=img, bg=BASE).pack(side="left", padx=(0, 12))
        text = tk.Frame(bar, bg=BASE)
        text.pack(side="left")
        tk.Label(text, text="T R I L O G Y   M D", bg=BASE, fg=FG,
                 font=(theme.FAMILY, 15, "bold")).pack(anchor="w")
        tk.Label(text, text=f"Download  ·  Convert  ·  Compress  ·  Trim        {__version__}", bg=BASE,
                 fg="#9a9aa4", font=(theme.FAMILY, 9)).pack(anchor="w")

    def close(self):
        if self.busy and not messagebox.askyesno(APP_NAME, "Something is still running. Stop it and quit?",
                                                 parent=self.root):
            return
        self.runner.cancel()
        self.save_settings()
        for name in list(self._images):
            self._images[name] = None
        self.root.destroy()

    def save_settings(self):
        try:
            self.cfg.save()
        except OSError:
            log.get().warning("could not save settings", exc_info=True)

    # -- shared pieces --------------------------------------------------------------

    def _run_row(self, page, key: str, start_text: str, start):
        row = ttk.Frame(page)
        row.pack(fill="x", side="bottom", pady=(10, 0))
        go = ttk.Button(row, text=start_text, style="Accent.TButton", command=start)
        go.pack(side="right")
        stop = ttk.Button(row, text="Stop", command=self.stop, state="disabled")
        stop.pack(side="right", padx=(0, 8))
        opened = ttk.Button(row, text="Open folder", command=lambda: self._open_last(key), state="disabled")
        opened.pack(side="right", padx=(0, 8))
        status = ttk.Label(row, text="", style="Muted.TLabel")
        status.pack(side="left", fill="x", expand=True)
        bar = ttk.Progressbar(page, mode="determinate", maximum=1000)
        bar.pack(fill="x", side="bottom", pady=(8, 0))
        self.controls[key] = {"go": go, "stop": stop, "open": opened, "status": status, "bar": bar}

    def _open_last(self, key: str):
        path = self.last_output.get(key)
        if path:
            open_in_explorer(path, select=True)

    def _begin(self, key: str) -> bool:
        if self.busy:
            messagebox.showinfo(APP_NAME, "Wait for the current job to finish, or stop it first.",
                                parent=self.root)
            return False
        self.busy = key
        self.runner.reset()
        c = self.controls[key]
        c["stop"].configure(state="normal")
        c["open"].configure(state="disabled")
        c["bar"].configure(value=0)
        for k, other in self.controls.items():
            other["go"].configure(state="disabled")
        self.save_settings()
        return True

    def _spawn(self, key: str, work, *args):
        def target():
            try:
                work(*args)
            except Exception as e:  # noqa: BLE001 - shown to the user, full trace in the log
                log.get().error("job failed", exc_info=True)
                self.q.put(("status", key, f"Something went wrong: {e}"))
            finally:
                self.q.put(("finished", key))
        threading.Thread(target=target, name=key, daemon=True).start()

    def stop(self):
        if self.busy:
            self.controls[self.busy]["status"].configure(text="Stopping…")
            self.runner.cancel()

    def _emit(self, key: str, tree: str | None = None, iid: str | None = None):
        def emit(text: str, fraction: float | None):
            self.q.put(("progress", key, tree, iid, text, fraction))
        return emit

    def output_folder(self) -> Path | None:
        if self.cfg.save_next_to_source or not self.cfg.output_folder:
            return None
        folder = Path(self.cfg.output_folder)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _need_ffmpeg(self) -> bool:
        if self.box.ffmpeg and self.box.ffprobe:
            return True
        if messagebox.askyesno(APP_NAME, "This needs FFmpeg, which isn't on this PC yet.\n\n"
                               "Download it now? It's about 210 MB and goes into TrilogyMD's own folder.",
                               parent=self.root):
            self.install_tools(["ffmpeg"])
        return False

    # -- queue from worker threads -----------------------------------------------------

    def _pump(self):
        try:
            while True:
                self._handle(self.q.get_nowait())
        except queue.Empty:
            pass
        self.root.after(PUMP_MS, self._pump)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "progress":
            _, key, tree, iid, text, fraction = msg
            c = self.controls[key]
            c["status"].configure(text=text)
            if fraction is None:
                if str(c["bar"].cget("mode")) != "indeterminate":
                    c["bar"].configure(mode="indeterminate")
                    c["bar"].start(12)
            else:
                if str(c["bar"].cget("mode")) != "determinate":
                    c["bar"].stop()
                    c["bar"].configure(mode="determinate")
                c["bar"].configure(value=int(fraction * 1000))
            if tree and iid:
                self._tree(tree).set_status(iid, text if len(text) < 90 else text[:87] + "…")
        elif kind == "row":
            _, tree, iid, text = msg
            self._tree(tree).set_status(iid, text)
        elif kind == "output":
            _, key, tree, iid, path = msg
            self.last_output[key] = path
            if tree in ("convert", "compress"):
                row = self._tree(tree).rows.get(iid)
                if row:
                    row.output = path
            elif tree == "download":
                self.dl_outputs[iid] = path
        elif kind == "status":
            _, key, text = msg
            self.controls[key]["status"].configure(text=text)
        elif kind == "finished":
            _, key = msg
            self.busy = None
            c = self.controls[key]
            if str(c["bar"].cget("mode")) == "indeterminate":
                c["bar"].stop()           # stop() also empties the bar, so only when it was spinning
                c["bar"].configure(mode="determinate", value=0)
            c["stop"].configure(state="disabled")
            if key in self.last_output:
                c["open"].configure(state="normal")
            for other in self.controls.values():
                other["go"].configure(state="normal")
            if key == "tools":
                self.refresh_tools()
        elif kind == "probed":
            _, tree, iid, info, error = msg
            if tree == "trim":
                if self.trim_path and str(self.trim_path) == iid:
                    self._trim_info(info, error)
            else:
                self._tree(tree).set_info(iid, info, error)
        elif kind == "tool_versions":
            self._show_tool_versions(msg[1])

    def _tree(self, key: str) -> FileList:
        return {"convert": self.convert_list, "compress": self.compress_list}.get(key) or self._dl_proxy

    # -- probing files in the background -----------------------------------------------

    def probe_later(self, tree, iid: str, path: Path):
        key = "convert" if tree is getattr(self, "convert_list", None) else (
            "compress" if tree is getattr(self, "compress_list", None) else "trim")
        self._probe_q.put((key, iid, path))

    def _prober(self):
        while True:
            key, iid, path = self._probe_q.get()
            box = self.box
            if not box.ffprobe:
                self.q.put(("probed", key, iid, None, "Ready"))
                continue
            try:
                info = jobs.probe(box, path)
                self.q.put(("probed", key, iid, info, None))
            except jobs.JobError as e:
                self.q.put(("probed", key, iid, None, str(e)))

    # -- drops on the window ------------------------------------------------------------

    def _current(self) -> str:
        return list(self.pages)[self.tabs.index(self.tabs.select())]

    def _dropped_files(self, paths: list[str]):
        tab = self._current()
        if tab == "trim":
            files = expand(paths)
            if files:
                self.set_trim_file(files[0])
            return
        if tab == "download":
            urls = find_urls(" ".join(paths))
            if urls:
                self._add_urls(urls)
                return
            tab = "convert"
        if tab in ("convert", "compress"):
            target = self.convert_list if tab == "convert" else self.compress_list
            if target.add_paths(paths):
                self.tabs.select(self.pages[tab])
        else:
            if self.convert_list.add_paths(paths):
                self.tabs.select(self.pages["convert"])

    def _dropped_text(self, text: str):
        urls = find_urls(text)
        if urls:
            self._add_urls(urls)
            self.tabs.select(self.pages["download"])

    # -- Download tab -------------------------------------------------------------------

    def _download_tab(self):
        page = self.pages["download"]
        self.dl_outputs: dict[str, Path] = {}
        self._run_row(page, "download", "Download", self.start_download)

        self.dl_banner = ttk.Frame(page)
        self.dl_banner_text = ttk.Label(self.dl_banner, text="", foreground=theme.WARN, wraplength=560)
        self.dl_banner_text.pack(side="left", fill="x", expand=True)
        ttk.Button(self.dl_banner, text="Get them now", command=lambda: self.install_tools(self.missing_tools()))\
            .pack(side="right")

        self.dl_first = ttk.Label(page, text="Paste links here, one per line, or drag them in from your browser.",
                                  style="Muted.TLabel")
        self.dl_first.pack(anchor="w")
        box = ttk.Frame(page)
        box.pack(fill="x", pady=(6, 10))
        self.urls = tk.Text(box, height=4, wrap="none", bg=theme.FIELD, fg=FG, insertbackground=FG,
                            relief="flat", highlightthickness=1, highlightbackground=theme.LINE,
                            highlightcolor="#55555f", font=(theme.FAMILY, 10), padx=8, pady=6, undo=True)
        self.urls.pack(side="left", fill="x", expand=True)
        side = ttk.Frame(box)
        side.pack(side="right", fill="y", padx=(8, 0))
        ttk.Button(side, text="Paste", command=self._paste_urls).pack(fill="x")
        ttk.Button(side, text="Clear", command=lambda: self.urls.delete("1.0", "end")).pack(fill="x", pady=(6, 0))
        dnd.accept(self.urls, lambda p: self._add_urls(find_urls(" ".join(p))), lambda t: self._add_urls(find_urls(t)))

        opts = ttk.Frame(page)
        opts.pack(fill="x")
        self.dl_kind = tk.StringVar(value="audio" if self.cfg.audio_only else "video")
        ttk.Radiobutton(opts, text="Video", value="video", variable=self.dl_kind,
                        command=self._dl_kind_changed).grid(row=0, column=0, sticky="w")
        self.dl_quality = ttk.Combobox(opts, state="readonly", width=16, values=list(ytdlp.VIDEO_QUALITIES))
        self.dl_quality.set(self.cfg.video_quality if self.cfg.video_quality in ytdlp.VIDEO_QUALITIES else "1080p")
        self.dl_quality.grid(row=0, column=1, sticky="w", padx=(8, 18))
        self.dl_compat = tk.BooleanVar(value=self.cfg.compatible)
        self.dl_compat_cb = ttk.Checkbutton(opts, text="MP4 that plays everywhere (phones, WhatsApp, TVs)",
                                            variable=self.dl_compat)
        self.dl_compat_cb.grid(row=0, column=2, sticky="w")
        ttk.Radiobutton(opts, text="Audio only", value="audio", variable=self.dl_kind,
                        command=self._dl_kind_changed).grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.dl_audio = ttk.Combobox(opts, state="readonly", width=16, values=[f.upper() for f in ytdlp.AUDIO_FORMATS])
        self.dl_audio.set(self.cfg.audio_format.upper() if self.cfg.audio_format in ytdlp.AUDIO_FORMATS else "MP3")
        self.dl_audio.grid(row=1, column=1, sticky="w", padx=(8, 18), pady=(6, 0))
        more = ttk.Frame(opts)
        more.grid(row=1, column=2, sticky="w", pady=(6, 0))
        self.dl_playlist = tk.BooleanVar(value=self.cfg.playlist)
        ttk.Checkbutton(more, text="Whole playlist", variable=self.dl_playlist).pack(side="left")
        self.dl_subs = tk.BooleanVar(value=self.cfg.subtitles)
        self.dl_subs_cb = ttk.Checkbutton(more, text="Subtitles", variable=self.dl_subs)
        self.dl_subs_cb.pack(side="left", padx=(14, 0))

        where = ttk.Frame(page)
        where.pack(fill="x", pady=(10, 8))
        ttk.Label(where, text="Save to", style="Muted.TLabel").pack(side="left")
        self.dl_folder = tk.StringVar(value=self.cfg.download_folder or str(downloads_dir()))
        ttk.Entry(where, textvariable=self.dl_folder, state="readonly").pack(side="left", fill="x",
                                                                            expand=True, padx=8)
        ttk.Button(where, text="Change…", command=self._pick_download_folder).pack(side="left")
        ttk.Button(where, text="Open", command=lambda: open_in_explorer(Path(self.dl_folder.get())))\
            .pack(side="left", padx=(6, 0))

        listbox = ttk.Frame(page)
        listbox.pack(fill="both", expand=True)
        self.dl_tree = ttk.Treeview(listbox, columns=("status",), show="tree headings", height=5)
        self.dl_tree.heading("#0", text="Link", anchor="w")
        self.dl_tree.heading("status", text="Status", anchor="w")
        self.dl_tree.column("#0", width=int(260 * self.scale))
        self.dl_tree.column("status", width=int(380 * self.scale))
        sb = ttk.Scrollbar(listbox, orient="vertical", command=self.dl_tree.yview)
        self.dl_tree.configure(yscrollcommand=sb.set)
        self.dl_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.dl_tree.bind("<Double-1>", self._open_download_row)
        self._dl_proxy = _TreeStatus(self.dl_tree)
        self._dl_kind_changed()

    def _dl_kind_changed(self):
        video = self.dl_kind.get() == "video"
        self.dl_quality.configure(state="readonly" if video else "disabled")
        self.dl_audio.configure(state="disabled" if video else "readonly")
        for w in (self.dl_compat_cb, self.dl_subs_cb):
            w.configure(state="normal" if video else "disabled")

    def _paste_urls(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            return
        urls = find_urls(text)
        if urls:
            self._add_urls(urls)
        else:
            self.controls["download"]["status"].configure(text="The clipboard has no link in it.")

    def _add_urls(self, urls: list[str]):
        current = set(find_urls(self.urls.get("1.0", "end")))
        new = [u for u in urls if u not in current]
        if not new:
            return
        text = self.urls.get("1.0", "end").rstrip("\n")
        self.urls.delete("1.0", "end")
        self.urls.insert("1.0", (text + "\n" if text else "") + "\n".join(new))

    def _pick_download_folder(self):
        folder = filedialog.askdirectory(parent=self.root, initialdir=self.dl_folder.get(), title="Save downloads to")
        if folder:
            self.dl_folder.set(folder)
            self.cfg.download_folder = folder

    def _open_download_row(self, event):
        iid = self.dl_tree.identify_row(event.y)
        path = self.dl_outputs.get(iid)
        if path and path.exists():
            open_in_explorer(path, select=True)

    def _dl_options(self) -> ytdlp.Options:
        c = self.cfg
        c.audio_only = self.dl_kind.get() == "audio"
        c.video_quality = self.dl_quality.get()
        c.compatible = self.dl_compat.get()
        c.audio_format = self.dl_audio.get().lower()
        c.playlist = self.dl_playlist.get()
        c.subtitles = self.dl_subs.get()
        return ytdlp.Options(c.audio_only, ytdlp.VIDEO_QUALITIES.get(c.video_quality), c.compatible,
                             c.audio_format, c.playlist, c.subtitles)

    def start_download(self):
        urls = find_urls(self.urls.get("1.0", "end"))
        if not urls:
            self.controls["download"]["status"].configure(text="Paste a link first.")
            return
        missing = [t for t in ("yt-dlp", "ffmpeg") if t in self.missing_tools()]
        if missing:
            names = " and ".join(tools.TOOLS[t].label for t in missing)
            if messagebox.askyesno(APP_NAME, f"Downloading needs {names}, which isn't on this PC yet.\n\n"
                                   "Get it now? It goes into TrilogyMD's own folder.", parent=self.root):
                self.install_tools(missing)
            return
        opts = self._dl_options()
        folder = Path(self.dl_folder.get())
        if not self._begin("download"):
            return
        self.dl_tree.delete(*self.dl_tree.get_children())
        self.dl_outputs.clear()
        rows = [(self.dl_tree.insert("", "end", text=u, values=("Waiting",)), u) for u in urls]
        self._spawn("download", self._download_worker, rows, folder, opts, self.box)

    def _download_worker(self, rows, folder: Path, opts: ytdlp.Options, box: jobs.Toolbox):
        ok = failed = 0
        saved: list[Path] = []
        for n, (iid, url) in enumerate(rows):
            emit = self._emit("download", "download", iid)
            try:
                files = jobs.download(self.runner, box, url, folder, opts, emit)
            except process.Cancelled:
                for later, _ in rows[n:]:
                    self.q.put(("row", "download", later, "Stopped"))
                self.q.put(("status", "download", "Stopped."))
                return
            except jobs.JobError as e:
                failed += 1
                self.q.put(("row", "download", iid, f"Failed: {e}"))
                continue
            ok += 1
            saved += files
            if files:
                self.q.put(("output", "download", "download", iid, files[-1]))
                label = files[-1].name if len(files) == 1 else f"{len(files)} files"
                self.q.put(("row", "download", iid, f"Done  ·  {label}"))
            else:
                self.q.put(("row", "download", iid, "Done (already downloaded)"))
        total = format_bytes(sum(p.stat().st_size for p in saved if p.exists()))
        summary = f"{len(saved)} file{'s' if len(saved) != 1 else ''} saved ({total})"
        if failed:
            summary += f", {failed} link{'s' if failed != 1 else ''} failed"
        self.q.put(("progress", "download", None, None, summary + ".", 1.0 if ok else 0.0))

    # -- Convert tab ------------------------------------------------------------------

    def _convert_tab(self):
        page = self.pages["convert"]
        self._run_row(page, "convert", "Convert", self.start_convert)
        opts = ttk.Frame(page)
        opts.pack(fill="x", side="bottom", pady=(10, 0))
        ttk.Label(opts, text="Convert to", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.cv_format = ttk.Combobox(opts, state="readonly", width=34, values=[f.label for f in media.FORMATS])
        fmt = media.FORMAT_BY_KEY.get(self.cfg.convert_format, media.FORMATS[0])
        self.cv_format.set(fmt.label)
        self.cv_format.grid(row=0, column=1, sticky="w", padx=(8, 18))
        self.cv_format.bind("<<ComboboxSelected>>", lambda e: self._cv_format_changed())
        ttk.Label(opts, text="Quality", style="Muted.TLabel").grid(row=0, column=2, sticky="w")
        self.cv_quality = ttk.Combobox(opts, state="readonly", width=11, values=list(media.QUALITIES))
        self.cv_quality.set(self.cfg.convert_quality if self.cfg.convert_quality in media.QUALITIES else "Balanced")
        self.cv_quality.grid(row=0, column=3, sticky="w", padx=(8, 0))
        ttk.Label(opts, text="Picture size", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.cv_height = ttk.Combobox(opts, state="readonly", width=12, values=list(media.MAX_HEIGHTS))
        self.cv_height.set(self.cfg.convert_max_height if self.cfg.convert_max_height in media.MAX_HEIGHTS
                           else "Original")
        self.cv_height.grid(row=1, column=1, sticky="w", padx=(8, 18), pady=(8, 0))
        self.cv_copy = tk.BooleanVar(value=self.cfg.convert_copy)
        self.cv_copy_cb = ttk.Checkbutton(opts, text="Skip re-encoding when the format allows it (fast, no quality loss)",
                                          variable=self.cv_copy)
        self.cv_copy_cb.grid(row=2, column=0, columnspan=4, sticky="w", pady=(8, 0))
        self.convert_list = FileList(page, self, "Many files at once are fine. Where results go is set on the Settings tab.")
        self.convert_list.pack(fill="both", expand=True)
        self._cv_format_changed()

    def _cv_format(self) -> media.Format:
        label = self.cv_format.get()
        return next((f for f in media.FORMATS if f.label == label), media.FORMATS[0])

    def _cv_format_changed(self):
        fmt = self._cv_format()
        self.cv_height.configure(state="readonly" if fmt.video and fmt.key != "gif" else "disabled")
        lossless = fmt.key in ("wav", "flac")
        self.cv_quality.configure(state="disabled" if lossless else "readonly")
        self.cv_copy_cb.configure(state="disabled" if fmt.key == "gif" else "normal")

    def start_convert(self):
        items = self.convert_list.items()
        if not items:
            self.controls["convert"]["status"].configure(text="Add some files first.")
            return
        if not self._need_ffmpeg():
            return
        fmt = self._cv_format()
        c = self.cfg
        c.convert_format, c.convert_quality = fmt.key, self.cv_quality.get()
        c.convert_max_height, c.convert_copy = self.cv_height.get(), self.cv_copy.get()
        params = (fmt, c.convert_quality, media.MAX_HEIGHTS.get(c.convert_max_height) if fmt.video else None,
                  c.convert_copy, self.output_folder())
        if not self._begin("convert"):
            return
        self._spawn("convert", self._file_worker, "convert", items, params)

    # -- Compress tab -----------------------------------------------------------------

    def _compress_tab(self):
        page = self.pages["compress"]
        self._run_row(page, "compress", "Compress", self.start_compress)
        opts = ttk.Frame(page)
        opts.pack(fill="x", side="bottom", pady=(10, 0))
        ttk.Label(opts, text="Make it fit", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.cp_target = ttk.Combobox(opts, state="readonly", width=28, values=[t.label for t in media.TARGETS])
        self.cp_target.set(media.TARGET_BY_KEY.get(self.cfg.compress_target, media.TARGETS[0]).label)
        self.cp_target.grid(row=0, column=1, sticky="w", padx=(8, 8))
        self.cp_target.bind("<<ComboboxSelected>>", lambda e: self._cp_target_changed())
        self.cp_mb = tk.StringVar(value=f"{self.cfg.compress_custom_mb:g}")
        self.cp_mb_box = ttk.Spinbox(opts, from_=1, to=4000, increment=1, width=7, textvariable=self.cp_mb)
        self.cp_mb_box.grid(row=0, column=2, sticky="w")
        ttk.Label(opts, text="MB", style="Muted.TLabel").grid(row=0, column=3, sticky="w", padx=(4, 18))
        ttk.Label(opts, text="Speed", style="Muted.TLabel").grid(row=0, column=4, sticky="w")
        self.cp_speed = ttk.Combobox(opts, state="readonly", width=24, values=list(media.SPEEDS))
        self.cp_speed.set(self.cfg.compress_speed if self.cfg.compress_speed in media.SPEEDS else "Balanced")
        self.cp_speed.grid(row=0, column=5, sticky="w", padx=(8, 0))
        ttk.Label(opts, style="Muted.TLabel", wraplength=int(640 * self.scale), justify="left",
                  text="Each file is made to fit under the size you pick. Long videos get a smaller picture "
                       "so they stay sharp instead of blocky. Audio files become MP3.")\
            .grid(row=1, column=0, columnspan=6, sticky="w", pady=(8, 0))
        self.compress_list = FileList(page, self, "Results are saved as new files; the originals stay.")
        self.compress_list.pack(fill="both", expand=True)
        self._cp_target_changed()

    def _target_from(self, combo: ttk.Combobox) -> media.Target:
        label = combo.get()
        return next((t for t in media.TARGETS if t.label == label), media.TARGETS[0])

    def _cp_target_changed(self):
        custom = self._target_from(self.cp_target).key == "custom"
        self.cp_mb_box.configure(state="normal" if custom else "disabled")

    def _megabytes(self, target: media.Target) -> float | None:
        if target.megabytes:
            return target.megabytes
        try:
            mb = float(self.cp_mb.get().replace(",", "."))
        except ValueError:
            mb = 0
        if not 0.5 <= mb <= 100_000:
            messagebox.showwarning(APP_NAME, "Type a size in MB, for example 8.", parent=self.root)
            return None
        self.cfg.compress_custom_mb = mb
        return mb

    def start_compress(self):
        items = self.compress_list.items()
        if not items:
            self.controls["compress"]["status"].configure(text="Add some files first.")
            return
        if not self._need_ffmpeg():
            return
        target = self._target_from(self.cp_target)
        mb = self._megabytes(target)
        if mb is None:
            return
        self.cfg.compress_target, self.cfg.compress_speed = target.key, self.cp_speed.get()
        tag = target.key.replace("discord50", "discord") if target.key != "custom" else f"{mb:g} MB"
        params = (mb, media.SPEEDS[self.cfg.compress_speed], tag, self.output_folder())
        if not self._begin("compress"):
            return
        self._spawn("compress", self._file_worker, "compress", items, params)

    # -- the worker for Convert and Compress --------------------------------------------

    def _file_worker(self, key: str, items: list[tuple[str, Row]], params):
        box = self.box
        done = failed = 0
        ffmpeg, _ = box.need_ffmpeg()
        for n, (iid, row) in enumerate(items):
            emit = self._emit(key, key, iid)
            try:
                info = row.info or jobs.probe(box, row.path)
                if key == "convert":
                    fmt, quality, max_h, copy, folder = params
                    out = output_path(row.path, fmt.ext, None, folder)
                    try:
                        plan = media.convert(ffmpeg, info, fmt, out, quality, max_h, copy)
                    except media.PlanError as e:
                        raise jobs.JobError(str(e)) from e
                    result = jobs.run_plan(self.runner, plan, emit, "Converting")
                    note = f"  ({plan.note})" if plan.note else ""
                else:
                    mb, speed, tag, folder = params
                    if info.size and info.size <= mb * 1_000_000 * media.OVERHEAD:
                        self.q.put(("row", key, iid, f"Already under {mb:g} MB, nothing to do"))
                        done += 1
                        continue
                    out = output_path(row.path, ".mp4" if info.has_video else ".mp3", tag, folder)
                    result = jobs.compress(self.runner, box, info, mb, out, speed, emit)
                    note = ""
            except process.Cancelled:
                for later, _ in items[n:]:
                    self.q.put(("row", key, later, "Stopped"))
                self.q.put(("status", key, "Stopped."))
                return
            except jobs.JobError as e:
                failed += 1
                self.q.put(("row", key, iid, f"Failed: {e}"))
                continue
            done += 1
            self.q.put(("output", key, key, iid, result))
            self.q.put(("row", key, iid, f"Done  ·  {format_bytes(result.stat().st_size)}  ·  {result.name}{note}"))
        summary = f"{done} of {len(items)} done"
        if failed:
            summary += f", {failed} failed (see the list)"
        self.q.put(("progress", key, None, None, summary + ".", 1.0 if done else 0.0))

    # -- Trim tab ---------------------------------------------------------------------

    def _trim_tab(self):
        page = self.pages["trim"]
        self.trim_path: Path | None = None
        self.trim_media: media.Info | None = None
        self._run_row(page, "trim", "Cut", self.start_trim)

        pick = ttk.Frame(page)
        pick.pack(fill="x")
        ttk.Label(pick, text="File", style="Muted.TLabel").pack(side="left")
        self.trim_name = tk.StringVar(value="Drop a video or audio file here, or choose one")
        ttk.Entry(pick, textvariable=self.trim_name, state="readonly").pack(side="left", fill="x", expand=True,
                                                                           padx=8)
        ttk.Button(pick, text="Choose…", command=self._pick_trim_file).pack(side="left")
        self.trim_about = ttk.Label(page, text="", style="Muted.TLabel")
        self.trim_about.pack(anchor="w", pady=(6, 14))

        times = ttk.Frame(page)
        times.pack(fill="x")
        ttk.Label(times, text="From").grid(row=0, column=0, sticky="w")
        self.trim_from = tk.StringVar()
        ttk.Entry(times, textvariable=self.trim_from, width=12).grid(row=0, column=1, sticky="w", padx=(8, 22))
        ttk.Label(times, text="To").grid(row=0, column=2, sticky="w")
        self.trim_to = tk.StringVar()
        ttk.Entry(times, textvariable=self.trim_to, width=12).grid(row=0, column=3, sticky="w", padx=(8, 22))
        ttk.Label(times, style="Muted.TLabel",
                  text="Times like 1:30 or 0:01:30.5. Leave From empty to start at the beginning, "
                       "To empty to go to the end.").grid(row=1, column=0, columnspan=6, sticky="w", pady=(6, 0))

        modes = ttk.Labelframe(page, text="  How to cut  ", padding=(12, 8))
        modes.pack(fill="x", pady=(16, 0))
        self.trim_mode = tk.StringVar(value=self.cfg.trim_mode if self.cfg.trim_mode in ("fast", "exact", "fit")
                                      else "fast")
        ttk.Radiobutton(modes, value="fast", variable=self.trim_mode,
                        text="Fast: no re-encoding, same quality, done in seconds. The cut lands on the nearest "
                             "keyframe, so it can be a second or two off.").pack(anchor="w")
        ttk.Radiobutton(modes, value="exact", variable=self.trim_mode,
                        text="Exact: cuts on the frame you typed. Re-encodes at high quality as MP4.")\
            .pack(anchor="w", pady=(6, 0))
        fit = ttk.Frame(modes)
        fit.pack(anchor="w", pady=(6, 0))
        ttk.Radiobutton(fit, value="fit", variable=self.trim_mode, text="Exact, and shrink it to fit").pack(side="left")
        self.trim_target = ttk.Combobox(fit, state="readonly", width=28,
                                        values=[t.label for t in media.TARGETS if t.megabytes])
        self.trim_target.set(media.TARGET_BY_KEY.get(self.cfg.trim_target, media.TARGETS[0]).label)
        self.trim_target.pack(side="left", padx=(8, 0))
        dnd.accept(page, lambda p: self._dropped_files(p), None)

    def _pick_trim_file(self):
        name = filedialog.askopenfilename(parent=self.root, title="Choose a file", filetypes=FILETYPES)
        if name:
            self.set_trim_file(Path(name))

    def set_trim_file(self, path: Path):
        if self.busy == "trim":
            return
        self.trim_path, self.trim_media = path, None
        self.trim_name.set(str(path))
        self.trim_about.configure(text="Reading…")
        self.tabs.select(self.pages["trim"])
        self.probe_later(None, str(path), path)

    def _trim_info(self, info: media.Info | None, error: str | None):
        self.trim_media = info
        if not info:
            self.trim_about.configure(text=error or "")
            return
        parts = [f"Length {format_duration(info.duration)}"]
        if info.has_video:
            parts.append(f"{info.width}×{info.height}")
        parts.append(format_bytes(info.size))
        self.trim_about.configure(text="  ·  ".join(parts))

    def start_trim(self):
        if not self.trim_path:
            self.controls["trim"]["status"].configure(text="Choose a file first.")
            return
        if not self._need_ffmpeg():
            return
        try:
            start, end = parse_time(self.trim_from.get()), parse_time(self.trim_to.get())
        except ValueError:
            messagebox.showwarning(APP_NAME, "Type times like 1:30 or 0:01:30.5.", parent=self.root)
            return
        if start is None and end is None and self.trim_mode.get() != "fit":
            messagebox.showinfo(APP_NAME, "Type where the clip starts or ends (or both).", parent=self.root)
            return
        mode = self.trim_mode.get()
        target = self._target_from(self.trim_target)
        self.cfg.trim_mode, self.cfg.trim_target = mode, target.key
        if not self._begin("trim"):
            return
        self._spawn("trim", self._trim_worker, self.trim_path, self.trim_media, start, end, mode, target,
                    self.output_folder())

    def _trim_worker(self, path: Path, info: media.Info | None, start, end, mode: str, target: media.Target,
                     folder: Path | None):
        emit = self._emit("trim")
        box = self.box
        try:
            ffmpeg, _ = box.need_ffmpeg()
            info = info or jobs.probe(box, path)
            if mode == "fit":
                out = output_path(path, ".mp4" if info.has_video else ".mp3", "clip", folder)
                result = jobs.compress(self.runner, box, info, target.megabytes or 16, out,
                                       media.SPEEDS["Balanced"], emit, start, end)
            else:
                out = output_path(path, media.trim_ext(info, mode), "clip", folder)
                try:
                    plan = (media.trim_fast if mode == "fast" else media.trim_exact)(ffmpeg, info, start, end, out)
                except media.PlanError as e:
                    raise jobs.JobError(str(e)) from e
                result = jobs.run_plan(self.runner, plan, emit, "Cutting")
        except process.Cancelled:
            self.q.put(("status", "trim", "Stopped."))
            return
        except jobs.JobError as e:
            self.q.put(("progress", "trim", None, None, f"Failed: {e}", 0.0))
            return
        self.q.put(("output", "trim", "trim", None, result))
        self.q.put(("progress", "trim", None, None,
                    f"Saved {result.name}  ({format_bytes(result.stat().st_size)})", 1.0))

    # -- Settings tab -------------------------------------------------------------------

    def _settings_tab(self):
        page = self.pages["settings"]
        self._run_row(page, "tools", "Get missing tools", lambda: self.install_tools(self.missing_tools()))
        self.controls["tools"]["open"].pack_forget()

        box = ttk.Labelframe(page, text="  Tools  ", padding=(12, 8))
        box.pack(fill="x")
        ttk.Label(box, style="Muted.TLabel", wraplength=int(660 * self.scale), justify="left",
                  text="TrilogyMD does the work with these free programs. It keeps its own copies in its "
                       "folder and checks every download against the checksum its makers publish.")\
            .grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        self.tool_rows: dict[str, tuple[ttk.Label, ttk.Button]] = {}
        for i, tool in enumerate(tools.TOOLS.values(), start=1):
            ttk.Label(box, text=tool.label, style="Value.TLabel").grid(row=i, column=0, sticky="nw", pady=4)
            ttk.Label(box, text=tool.purpose, style="Muted.TLabel", wraplength=int(300 * self.scale),
                      justify="left").grid(row=i, column=1, sticky="nw", padx=(12, 12), pady=4)
            state = ttk.Label(box, text="…", wraplength=int(200 * self.scale), justify="left")
            state.grid(row=i, column=2, sticky="nw", pady=4)
            btn = ttk.Button(box, text="Get", command=lambda k=tool.key: self.install_tools([k]))
            btn.grid(row=i, column=3, sticky="ne", padx=(12, 0), pady=2)
            self.tool_rows[tool.key] = (state, btn)
        box.columnconfigure(1, weight=1)
        box.columnconfigure(2, weight=1)

        out = ttk.Labelframe(page, text="  Converted, compressed and cut files  ", padding=(12, 8))
        out.pack(fill="x", pady=(12, 0))
        self.next_to = tk.BooleanVar(value=self.cfg.save_next_to_source or not self.cfg.output_folder)
        ttk.Radiobutton(out, text="Save next to the original", value=True, variable=self.next_to,
                        command=self._output_mode_changed).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Radiobutton(out, text="Save everything in", value=False, variable=self.next_to,
                        command=self._output_mode_changed).grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.out_folder = tk.StringVar(value=self.cfg.output_folder or str(downloads_dir()))
        ttk.Entry(out, textvariable=self.out_folder, state="readonly").grid(row=1, column=1, sticky="ew",
                                                                            padx=8, pady=(6, 0))
        ttk.Button(out, text="Change…", command=self._pick_output_folder).grid(row=1, column=2, pady=(6, 0))
        out.columnconfigure(1, weight=1)

        links = ttk.Frame(page)
        links.pack(fill="x", pady=(12, 0))
        ttk.Button(links, text="Open tools folder", command=lambda: open_in_explorer(bin_dir())).pack(side="left")
        ttk.Button(links, text="Open logs", command=lambda: open_in_explorer(log_dir())).pack(side="left", padx=(8, 0))
        ttk.Label(page, style="Muted.TLabel", wraplength=int(660 * self.scale), justify="left",
                  text="Only download what you have the right to keep, and respect each site's terms.")\
            .pack(anchor="w", pady=(14, 0))
        self.refresh_tools()

    def _output_mode_changed(self):
        self.cfg.save_next_to_source = bool(self.next_to.get())
        if not self.cfg.save_next_to_source and not self.cfg.output_folder:
            self.cfg.output_folder = self.out_folder.get()

    def _pick_output_folder(self):
        folder = filedialog.askdirectory(parent=self.root, initialdir=self.out_folder.get(), title="Save files to")
        if folder:
            self.out_folder.set(folder)
            self.cfg.output_folder = folder
            self.next_to.set(False)
            self.cfg.save_next_to_source = False

    def missing_tools(self) -> list[str]:
        box = self.box
        missing = []
        if not box.ytdlp:
            missing.append("yt-dlp")
        if not box.ffmpeg or not box.ffprobe:
            missing.append("ffmpeg")
        if not box.deno:
            missing.append("deno")
        return missing

    def refresh_tools(self):
        self.box = jobs.Toolbox.find()
        box = self.box
        paths = {"yt-dlp": box.ytdlp, "ffmpeg": box.ffmpeg if box.ffprobe else None, "deno": box.deno}
        for key, (label, btn) in self.tool_rows.items():
            label.configure(text="Checking…" if paths[key] else "Not on this PC",
                            foreground=FG if paths[key] else theme.WARN)
            btn.configure(text="Update" if paths[key] else "Get")
        missing = [m for m in self.missing_tools() if m != "deno"]
        if missing:
            names = " and ".join(tools.TOOLS[m].label for m in missing)
            self.dl_banner_text.configure(text=f"{names} {'is' if len(missing) == 1 else 'are'} not on this PC "
                                               "yet. TrilogyMD needs them to download.")
            self.dl_banner.pack(fill="x", pady=(0, 10), before=self.dl_first)
        else:
            self.dl_banner.pack_forget()
        threading.Thread(target=self._read_versions, args=(paths,), daemon=True).start()

    def _read_versions(self, paths: dict[str, Path | None]):
        result = {}
        for key, path in paths.items():
            if path:
                v = tools.version(tools.TOOLS[key], path)
                own = path.parent == bin_dir()
                result[key] = (v or "found, but it didn't answer") + ("" if own else f"\n{path}")
        self.q.put(("tool_versions", result))

    def _show_tool_versions(self, result: dict[str, str]):
        for key, text in result.items():
            if key in self.tool_rows:
                self.tool_rows[key][0].configure(text=text, foreground=theme.GOOD)

    def install_tools(self, keys: list[str]):
        if not keys:
            self.controls["tools"]["status"].configure(text="Everything is here.")
            return
        if not self._begin("tools"):
            return
        self.tabs.select(self.pages["settings"])
        self._spawn("tools", self._tools_worker, keys)

    def _tools_worker(self, keys: list[str]):
        emit = self._emit("tools")
        got = []
        for key in keys:
            try:
                jobs.install_tool(key, emit, self.runner.cancelled.is_set)
                got.append(tools.TOOLS[key].label)
            except process.Cancelled:
                self.q.put(("status", "tools", "Stopped."))
                return
            except jobs.JobError as e:
                self.q.put(("progress", "tools", None, None, str(e), 0.0))
                return
        self.q.put(("progress", "tools", None, None, "Ready: " + ", ".join(got) + ".", 1.0))

    def _first_run(self):
        missing = self.missing_tools()
        if self.cfg.tools_offered or not missing:
            return
        self.cfg.tools_offered = True
        self.save_settings()
        names = ", ".join(tools.TOOLS[m].label for m in missing)
        if messagebox.askyesno(APP_NAME, f"Welcome to TrilogyMD.\n\nIt needs a few free tools to work: {names}. "
                               "Together they are about 280 MB to download and go into TrilogyMD's own folder.\n\n"
                               "Download them now? (You can also do it later on the Settings tab.)",
                               parent=self.root):
            self.install_tools(missing)


class _TreeStatus:
    """Lets the download list take the same status updates as FileList."""

    def __init__(self, tree: ttk.Treeview):
        self.tree = tree
        self.rows: dict = {}

    def set_status(self, iid: str, text: str):
        if self.tree.exists(iid):
            self.tree.set(iid, "status", text)

    def set_info(self, iid, info, error=None):
        pass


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
    log.get().info("start %s %s", APP_NAME, __version__)
    _dpi_aware()
    root = dnd.make_root()
    root.report_callback_exception = _report_callback_exception
    gc_guard = MainThreadGC(root.after)
    gc_guard.start()
    scale = max(1.0, root.winfo_fpixels("1i") / 96)
    theme.apply(root, scale)
    app = App(root, Settings.load(), scale=scale)
    for arg in argv:                       # files dropped onto the .exe or passed by "Open with"
        if Path(arg).exists():
            app.convert_list.add_paths([arg])
    root.mainloop()
    del app, root
    gc_guard.stop()
    log.get().info("exit")
    logging.shutdown()
    if IS_WINDOWS:
        os._exit(0)


if __name__ == "__main__":
    main()
