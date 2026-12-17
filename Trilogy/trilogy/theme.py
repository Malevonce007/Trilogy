"""Dark ttk style built on the 'clam' theme."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from trilogy.util import IS_WINDOWS

BASE = "#0b0b0e"       # window / behind the panel
PANEL = "#141418"      # content panel
FIELD = "#1d1d23"      # inputs, lists
LINE = "#2c2c34"
FG = "#e8e8ec"
MUTED = "#8c8c97"
ACCENT = "#ececf0"     # primary button (white, like the emblem)
ACCENT_FG = "#0b0b0e"
SELECT = "#34343e"
GOOD, WARN, BAD = "#4caf74", "#d9a23c", "#d65a4c"

FAMILY = "Segoe UI" if IS_WINDOWS else "DejaVu Sans"
MONO = "Consolas" if IS_WINDOWS else "DejaVu Sans Mono"


def apply(root: tk.Tk, scale: float = 1.0) -> None:
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=FAMILY, size=10)
        except tk.TclError:
            pass
    root.configure(bg=BASE)
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECT)
    root.option_add("*TCombobox*Listbox.selectForeground", FG)

    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=PANEL, foreground=FG, fieldbackground=FIELD, bordercolor=LINE,
                darkcolor=PANEL, lightcolor=PANEL, troughcolor=FIELD, focuscolor=MUTED,
                selectbackground=SELECT, selectforeground=FG, insertcolor=FG, arrowcolor=FG,
                font=(FAMILY, 10))
    s.map(".", foreground=[("disabled", "#5c5c66")])

    s.configure("TFrame", background=PANEL)
    s.configure("TLabel", background=PANEL, foreground=FG)
    s.configure("Muted.TLabel", foreground=MUTED)
    s.configure("Good.TLabel", foreground=GOOD)
    s.configure("Title.TLabel", font=(FAMILY, 13, "bold"))
    s.configure("Value.TLabel", font=(FAMILY, 10, "bold"))
    s.configure("TLabelframe", background=PANEL, bordercolor=LINE, relief="solid")
    s.configure("TLabelframe.Label", background=PANEL, foreground=MUTED)

    s.configure("TButton", background=FIELD, foreground=FG, bordercolor=LINE, padding=(12, 5),
                lightcolor=FIELD, darkcolor=FIELD, focusthickness=0)
    s.map("TButton", background=[("disabled", PANEL), ("pressed", SELECT), ("active", "#26262e")],
          bordercolor=[("active", "#44444e")])
    s.configure("Accent.TButton", background=ACCENT, foreground=ACCENT_FG, bordercolor=ACCENT,
                lightcolor=ACCENT, darkcolor=ACCENT, padding=(20, 7), font=(FAMILY, 10, "bold"))
    s.map("Accent.TButton", background=[("disabled", "#3a3a42"), ("pressed", "#c8c8ce"), ("active", "#ffffff")],
          foreground=[("disabled", "#77777f")])

    for w in ("TCheckbutton", "TRadiobutton"):
        s.configure(w, background=PANEL, foreground=FG, indicatorbackground=FIELD,
                    indicatorforeground=FG, indicatormargin=(0, 0, 6, 0), focuscolor=PANEL)
        s.map(w, background=[("active", PANEL)],
              indicatorbackground=[("disabled", PANEL), ("selected", "#3d3d47"), ("pressed", SELECT)])

    s.configure("TEntry", fieldbackground=FIELD, foreground=FG, bordercolor=LINE,
                lightcolor=FIELD, darkcolor=FIELD)
    s.configure("TSpinbox", fieldbackground=FIELD, foreground=FG, bordercolor=LINE, background=FIELD,
                lightcolor=FIELD, darkcolor=FIELD, arrowsize=10)
    s.configure("TCombobox", fieldbackground=FIELD, foreground=FG, background=FIELD, bordercolor=LINE,
                lightcolor=FIELD, darkcolor=FIELD)
    s.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", FG)],
          selectbackground=[("readonly", FIELD)])

    s.configure("TNotebook", background=PANEL, bordercolor=LINE, tabmargins=(0, 0, 0, 0))
    s.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, bordercolor=PANEL,
                lightcolor=PANEL, padding=(16, 7))
    s.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", FG), ("active", FG)],
          lightcolor=[("selected", ACCENT)], bordercolor=[("selected", LINE)])

    s.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG, bordercolor=LINE,
                lightcolor=FIELD, darkcolor=FIELD, rowheight=int(24 * scale))
    s.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", FG)])
    s.configure("Treeview.Heading", background=PANEL, foreground=MUTED, bordercolor=LINE,
                lightcolor=PANEL, darkcolor=PANEL, relief="flat", padding=(6, 4))
    s.map("Treeview.Heading", background=[("active", PANEL)])

    for sb in ("TScrollbar", "Vertical.TScrollbar"):
        s.configure(sb, background="#2e2e36", troughcolor=FIELD, bordercolor=FIELD,
                    lightcolor="#2e2e36", darkcolor="#2e2e36", arrowcolor=MUTED, gripcount=0)
        s.map(sb, background=[("active", "#3c3c46"), ("pressed", "#46464f")])
    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=FIELD, bordercolor=LINE,
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=int(6 * scale))
