"""Drag and drop from Explorer and browsers, through tkinterdnd2 (tkdnd).

Everything here is optional: without the package the app still works with
the Add buttons and Paste, it just doesn't take drops.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from trilogymd import log

try:
    from tkinterdnd2 import DND_FILES, DND_TEXT, TkinterDnD
except Exception:  # noqa: BLE001 - any failure just means no drag and drop
    TkinterDnD = None
    DND_FILES = DND_TEXT = None

available = False


def make_root() -> tk.Tk:
    global available
    if TkinterDnD is not None:
        try:
            root = TkinterDnD.Tk()
            available = True
            return root
        except Exception:  # noqa: BLE001 - tkdnd library didn't load
            log.get().warning("drag and drop unavailable", exc_info=True)
    return tk.Tk()


def split_drop(root: tk.Misc, data: str) -> list[str]:
    """tkdnd hands over a Tcl list: '{C:/My Videos/a.mp4} C:/b.mp4'."""
    try:
        return [str(x) for x in root.tk.splitlist(data)]
    except tk.TclError:
        return [data]


def accept(widget: tk.Misc, on_files: Callable[[list[str]], None] | None,
           on_text: Callable[[str], None] | None) -> None:
    """Make widget take dropped files and/or text."""
    if not available:
        return
    types = [t for t, cb in ((DND_FILES, on_files), (DND_TEXT, on_text)) if cb]
    try:
        widget.drop_target_register(*types)
    except (tk.TclError, AttributeError):
        log.get().warning("cannot register drop target", exc_info=True)
        return

    def handler(kind: str):
        def on_drop(event):
            data = event.data or ""
            if kind == "files" or (kind == "any" and on_files and looks_like_paths(widget, data)):
                if on_files:
                    on_files(split_drop(widget, data))
            elif on_text:
                on_text(data)
            return getattr(event, "action", "copy")
        return on_drop

    if on_files:
        widget.dnd_bind("<<Drop:DND_Files>>", handler("files"))
    if on_text:
        widget.dnd_bind("<<Drop:DND_Text>>", handler("text"))
    widget.dnd_bind("<<Drop>>", handler("any"))


def looks_like_paths(widget: tk.Misc, data: str) -> bool:
    import os
    items = split_drop(widget, data)
    return bool(items) and all(os.path.exists(x) for x in items)
