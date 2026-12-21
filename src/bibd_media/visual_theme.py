"""Dark studio theme and original geometric header artwork."""

import math
import tkinter as tk
from tkinter import ttk


BACKGROUND = "#171b29"
SURFACE = "#22283a"
FIELD = "#2d3549"
TEXT = "#f4f3ef"
MUTED = "#c7cfdf"
DISABLED = "#afb9ca"
ACCENT = "#8de1d6"
GOLD = "#f3ca88"
SELECTED = "#345d6b"


def apply_theme(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(background=BACKGROUND)
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECTED)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)

    style.configure(".", background=BACKGROUND, foreground=TEXT)
    style.configure("TFrame", background=BACKGROUND)
    style.configure("TLabel", background=BACKGROUND, foreground=TEXT)
    style.configure("Heading.TLabel", foreground=GOLD)
    style.configure("Subheading.TLabel", foreground=MUTED)
    style.configure("TLabelframe", background=BACKGROUND, bordercolor="#556075")
    style.configure(
        "TLabelframe.Label", background=BACKGROUND, foreground=ACCENT
    )
    style.configure(
        "TButton", background=FIELD, foreground=TEXT,
        bordercolor="#68758a", focuscolor=GOLD, padding=(7, 4),
    )
    style.map(
        "TButton",
        background=[("disabled", SURFACE), ("pressed", SELECTED), ("active", "#46536a")],
        foreground=[("disabled", DISABLED)],
    )
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(
            name, fieldbackground=FIELD, foreground=TEXT,
            insertcolor=TEXT, bordercolor="#68758a", arrowcolor=TEXT,
        )
        style.map(
            name,
            fieldbackground=[("disabled", SURFACE), ("readonly", FIELD)],
            foreground=[("disabled", DISABLED), ("readonly", TEXT)],
        )
    style.configure(
        "TCheckbutton", background=BACKGROUND, foreground=TEXT,
        indicatorcolor=FIELD, indicatorrelief="solid",
    )
    style.map(
        "TCheckbutton",
        background=[("active", BACKGROUND)],
        foreground=[("disabled", DISABLED)],
        indicatorcolor=[("selected", ACCENT), ("disabled", SURFACE)],
    )
    style.configure("TNotebook", background=BACKGROUND, bordercolor="#556075")
    style.configure(
        "TNotebook.Tab", background=SURFACE, foreground=TEXT, padding=(14, 6)
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", SELECTED), ("active", FIELD)],
        foreground=[("disabled", DISABLED), ("selected", TEXT)],
    )
    style.configure(
        "Treeview", background=SURFACE, fieldbackground=SURFACE,
        foreground=TEXT, rowheight=25, bordercolor="#556075",
    )
    style.map(
        "Treeview", background=[("selected", SELECTED)],
        foreground=[("selected", TEXT)],
    )
    style.configure(
        "Treeview.Heading", background=FIELD, foreground=TEXT,
        relief="flat", padding=(4, 4),
    )
    style.map("Treeview.Heading", background=[("active", SELECTED)])
    style.configure(
        "TScrollbar", background=FIELD, troughcolor=BACKGROUND,
        arrowcolor=TEXT, bordercolor=BACKGROUND,
    )
    style.configure(
        "Horizontal.TProgressbar", background=ACCENT,
        troughcolor=SURFACE, bordercolor=BACKGROUND,
    )
    return style


def header_art(parent):
    """Draw a decorative, text-free orbital pattern without external assets."""
    canvas = tk.Canvas(
        parent, width=260, height=72, background=BACKGROUND,
        highlightthickness=0, takefocus=False,
    )
    cx, cy = 132, 36
    for radius, color in ((25, "#5b548c"), (32, "#406b80"), (35, "#806075")):
        canvas.create_oval(
            cx - radius, cy - radius, cx + radius, cy + radius,
            outline=color,
        )
    for petal in range(12):
        angle = math.tau * petal / 12
        coordinates = []
        for step in range(73):
            phase = math.tau * step / 72
            x = 25 * math.cos(phase)
            y = 9 * math.sin(phase)
            coordinates.extend((
                cx + x * math.cos(angle) - y * math.sin(angle),
                cy + x * math.sin(angle) + y * math.cos(angle),
            ))
        canvas.create_line(
            *coordinates, fill=("#6db9bc" if petal % 2 else "#d2a975")
        )
    for x, y, radius, color in (
        (42, 17, 2, "#f3ca88"), (65, 50, 1, "#8de1d6"),
        (84, 25, 1, "#c899db"), (182, 49, 2, "#8de1d6"),
        (209, 20, 1, "#f3ca88"), (232, 48, 1, "#c899db"),
    ):
        canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                           fill=color, outline="")
    canvas.create_line(5, cy, 94, cy, fill="#344b5c")
    canvas.create_line(170, cy, 255, cy, fill="#344b5c")
    canvas.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill=GOLD, outline="")
    return canvas


def wrap_to_width(label):
    label.bind(
        "<Configure>",
        lambda event: label.configure(wraplength=max(1, event.width)),
        add="+",
    )
