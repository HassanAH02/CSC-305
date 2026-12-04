"""Desktop GUI for the Smart University Resource Optimizer.

Built only on the Python standard library (Tkinter / ttk) so it runs on any
Python 3.9+ install on Windows, macOS and Linux, and packages cleanly.

Highlights
----------
* Custom ttk theme with light and dark palettes, switchable at runtime
  (Ctrl+D) and remembered between sessions.
* Sidebar navigation with icons, a header with the active user, a status bar.
* Dashboard with key numbers and a peak-load chart.
* Visual timetable: rooms x time slots for any day. Click a free cell to book
  it, click a booked cell to see details or cancel it.
* Bookings list with search, filters and CSV export.
* AI (NL2SQL) search, hardware matcher, utilisation forecast and audit log.
* Campus map: building overview and a room finder that opens the interactive
  CCSIT wayfinding map (see ``app/campus_map.py``).

Integration points for other modules (e.g. login / admin screens):
    app.add_page(key, title, icon, builder, admin_only=False)
    app.set_current_user(user_dict)
    app.enable_sign_in_mode(on_sign_out) # name + "Sign out" instead of the profile picker
    app.register_refresh(callback)       # called by app.refresh_all()
    app.time_slots()                     # db.get_time_slots() or TIME_SLOTS
    app.palette                          # active colour dict
"""

from __future__ import annotations

import csv
import datetime
import json
import os
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import tkinter.font as tkfont

from .academics import AcademicService
from .database import TIME_SLOTS, ResourceDatabase, default_db_path
from .matcher import HardwareAndMLEngine
from .llm_sql import ClaudeSQL
from .nl2sql import NL2SQLEngine, NotUnderstoodError

APP_NAME = "Smart University Resource Optimizer"
APP_SUBTITLE = "IAU · CCSIT  ·  AI-driven lab scheduling"
SETTINGS_PATH = os.path.join(os.path.expanduser("~"), ".smart_university_optimizer", "settings.json")

# -----------------------------------------------------------------------------
# Palettes
# -----------------------------------------------------------------------------

LIGHT = {
    "name": "light",
    "bg": "#F3F5F9",
    "surface": "#FFFFFF",
    "surface_alt": "#F8FAFC",
    "border": "#E2E8F0",
    "text": "#0F172A",
    "muted": "#64748B",
    "primary": "#2563EB",
    "primary_hover": "#1D4ED8",
    "primary_soft": "#DBEAFE",
    "on_primary": "#FFFFFF",
    "success": "#16A34A",
    "success_soft": "#DCFCE7",
    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "danger_soft": "#FEE2E2",
    "warning": "#D97706",
    "warning_soft": "#FEF3C7",
    "sidebar": "#0F172A",
    "sidebar_text": "#94A3B8",
    "sidebar_active": "#1E293B",
    "sidebar_active_text": "#FFFFFF",
    "selection": "#DBEAFE",
    "selection_text": "#0F172A",
    "row_alt": "#F8FAFC",
    "grid_free": "#F0FDF4",
    "grid_free_text": "#15803D",
    "grid_booked": "#F1F5F9",
    "grid_booked_text": "#334155",
    "grid_mine": "#DBEAFE",
    "grid_mine_text": "#1E40AF",
    "grid_class": "#EDE9FE",
    "grid_class_text": "#5B21B6",
}

DARK = {
    "name": "dark",
    "bg": "#0B1120",
    "surface": "#111827",
    "surface_alt": "#1A2333",
    "border": "#243045",
    "text": "#E5E7EB",
    "muted": "#94A3B8",
    "primary": "#3B82F6",
    "primary_hover": "#2563EB",
    "primary_soft": "#1E3A8A",
    "on_primary": "#FFFFFF",
    "success": "#22C55E",
    "success_soft": "#14532D",
    "danger": "#EF4444",
    "danger_hover": "#DC2626",
    "danger_soft": "#7F1D1D",
    "warning": "#F59E0B",
    "warning_soft": "#78350F",
    "sidebar": "#020617",
    "sidebar_text": "#94A3B8",
    "sidebar_active": "#1E293B",
    "sidebar_active_text": "#FFFFFF",
    "selection": "#1E3A8A",
    "selection_text": "#FFFFFF",
    "row_alt": "#0F1726",
    "grid_free": "#0F2A1C",
    "grid_free_text": "#4ADE80",
    "grid_booked": "#1E293B",
    "grid_booked_text": "#CBD5E1",
    "grid_mine": "#1E3A8A",
    "grid_mine_text": "#BFDBFE",
    "grid_class": "#2E1065",
    "grid_class_text": "#C4B5FD",
}

PALETTES = {"light": LIGHT, "dark": DARK}

# Unicode icons from the Basic Multilingual Plane render on Tk 8.6 everywhere.
ICONS = {
    "dashboard": "▣",   # ▣
    "search": "✦",      # ✦
    "timetable": "▦",   # ▦
    "bookings": "☰",    # ☰
    "matcher": "⚙",     # ⚙
    "forecast": "↗",    # ↗
    "audit": "✑",       # ✑
    "courses": "✎",     # ✎
    "dark": "☾",        # ☾
    "light": "☀",       # ☀
    "prev": "‹",        # ‹
    "next": "›",        # ›
    "dot": "●",         # ●
}


def load_settings() -> Dict[str, Any]:
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(settings: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as fh:
            json.dump(settings, fh, indent=2)
    except OSError:
        pass


def pick_font(root: tk.Misc, candidates: Sequence[str], fallback: str) -> str:
    available = {f.lower(): f for f in tkfont.families(root)}
    for name in candidates:
        if name.lower() in available:
            return available[name.lower()]
    return fallback


def valid_iso_date(value: str) -> bool:
    try:
        datetime.date.fromisoformat(value.strip())
        return True
    except ValueError:
        return False


def score_bar(score: float, width: int = 10) -> str:
    filled = max(0, min(width, int(round(score / 100.0 * width))))
    return "▰" * filled + "▱" * (width - filled) + f"  {score:.1f}"


def greeting() -> str:
    hour = datetime.datetime.now().hour
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def build_fonts(root: tk.Misc) -> Dict[str, Any]:
    """Platform-native UI fonts; also sets Tk's default fonts to match."""
    if sys.platform == "darwin":
        ui = pick_font(root, ["SF Pro Text", "Helvetica Neue", "Helvetica"], "TkDefaultFont")
        mono = pick_font(root, ["SF Mono", "Menlo", "Monaco"], "TkFixedFont")
        base = 13
    elif sys.platform.startswith("win"):
        ui = pick_font(root, ["Segoe UI Variable Text", "Segoe UI"], "TkDefaultFont")
        mono = pick_font(root, ["Cascadia Mono", "Consolas"], "TkFixedFont")
        base = 10
    else:
        ui = pick_font(root, ["Inter", "Cantarell", "Ubuntu", "Noto Sans", "DejaVu Sans"], "TkDefaultFont")
        mono = pick_font(root, ["JetBrains Mono", "Ubuntu Mono", "DejaVu Sans Mono"], "TkFixedFont")
        base = 10
    fonts = {
        "small": (ui, base - 1),
        "small_bold": (ui, base - 1, "bold"),
        "body": (ui, base),
        "body_bold": (ui, base, "bold"),
        "body_lg": (ui, base + 2),
        "h3": (ui, base + 3, "bold"),
        "h2": (ui, base + 5, "bold"),
        "h1": (ui, base + 10, "bold"),
        "stat": (ui, base + 16, "bold"),
        "brand": (ui, base + 3, "bold"),
        "nav": (ui, base + 1),
        "icon": (ui, base + 4),
        "mono": (mono, base),
    }
    default = tkfont.nametofont("TkDefaultFont")
    default.configure(family=ui, size=base)
    for name in ("TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=ui, size=base)
        except tk.TclError:
            pass
    return fonts


def configure_styles(root: tk.Misc, s: ttk.Style, p: Dict[str, str], f: Dict[str, Any]) -> None:
    """Apply the palette to every shared ttk style (used by the app and the sign-in screen)."""
    root.configure(bg=p["bg"])
    s.configure(".", background=p["bg"], foreground=p["text"], fieldbackground=p["surface"],
                bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"],
                troughcolor=p["surface_alt"], selectbackground=p["primary"], selectforeground=p["on_primary"],
                insertcolor=p["text"], focuscolor=p["primary"], font=f["body"], arrowcolor=p["muted"])
    s.configure("TFrame", background=p["bg"])
    s.configure("Page.TFrame", background=p["bg"])
    s.configure("Card.TFrame", background=p["surface"], bordercolor=p["border"], relief="solid", borderwidth=1)
    s.configure("CardBody.TFrame", background=p["surface"], borderwidth=0, relief="flat")
    s.configure("Header.TFrame", background=p["surface"])
    s.configure("Status.TFrame", background=p["surface"])
    s.configure("TLabel", background=p["bg"], foreground=p["text"])
    s.configure("H1.TLabel", background=p["bg"], foreground=p["text"], font=f["h1"])
    s.configure("PageMuted.TLabel", background=p["bg"], foreground=p["muted"], font=f["body"])
    s.configure("Card.TLabel", background=p["surface"], foreground=p["text"], font=f["body"])
    s.configure("CardTitle.TLabel", background=p["surface"], foreground=p["text"], font=f["h3"])
    s.configure("CardTitleSmall.TLabel", background=p["surface"], foreground=p["primary"], font=f["body_bold"])
    s.configure("CardDanger.TLabel", background=p["surface"], foreground=p["danger"], font=f["body_bold"])
    s.configure("CardMuted.TLabel", background=p["surface"], foreground=p["muted"], font=f["small"])
    s.configure("CardCaption.TLabel", background=p["surface"], foreground=p["muted"], font=f["small_bold"])
    s.configure("Stat.TLabel", background=p["surface"], foreground=p["text"], font=f["stat"])
    s.configure("Field.TLabel", background=p["surface"], foreground=p["muted"], font=f["small_bold"])
    s.configure("Header.TLabel", background=p["surface"], foreground=p["text"], font=f["body"])
    s.configure("HeaderMuted.TLabel", background=p["surface"], foreground=p["muted"], font=f["small"])
    s.configure("Status.TLabel", background=p["surface"], foreground=p["muted"], font=f["small"])
    s.configure("StatusOk.TLabel", background=p["surface"], foreground=p["success"], font=f["small"])

    def button(name: str, bg: str, fg: str, hover: str, border: str, pad: Any = (16, 8), font: Any = None) -> None:
        s.configure(name, background=bg, foreground=fg, bordercolor=border, lightcolor=bg, darkcolor=bg,
                    focuscolor=bg, padding=pad, relief="flat", font=font or f["body_bold"])
        s.map(name, background=[("pressed", hover), ("active", hover)],
              lightcolor=[("active", hover)], darkcolor=[("active", hover)],
              foreground=[("disabled", p["muted"])])

    button("TButton", p["surface"], p["text"], p["surface_alt"], p["border"])
    button("Accent.TButton", p["primary"], p["on_primary"], p["primary_hover"], p["primary"])
    button("Danger.TButton", p["danger"], p["on_primary"], p["danger_hover"], p["danger"])
    button("Ghost.TButton", p["surface"], p["text"], p["surface_alt"], p["border"], pad=(12, 6), font=f["body"])
    button("Chip.TButton", p["surface_alt"], p["muted"], p["primary_soft"], p["border"], pad=(10, 4), font=f["small"])
    button("Seg.TButton", p["surface"], p["muted"], p["surface_alt"], p["border"], pad=(10, 5), font=f["small_bold"])
    button("SegActive.TButton", p["primary_soft"], p["primary"] if p["name"] == "light" else p["text"],
           p["primary_soft"], p["primary"], pad=(10, 5), font=f["small_bold"])
    s.configure("Card.TCheckbutton", background=p["surface"], foreground=p["text"], font=f["body"])
    s.map("Card.TCheckbutton", background=[("active", p["surface"])])
    button("Header.TButton", p["surface"], p["text"], p["surface_alt"], p["border"], pad=(12, 6), font=f["body"])

    s.configure("TEntry", fieldbackground=p["surface"], foreground=p["text"], bordercolor=p["border"],
                lightcolor=p["border"], darkcolor=p["border"], padding=(8, 4), insertcolor=p["text"])
    s.map("TEntry", bordercolor=[("focus", p["primary"])], lightcolor=[("focus", p["primary"])])
    s.configure("Search.TEntry", padding=(12, 6))
    s.map("Search.TEntry", bordercolor=[("focus", p["primary"])], lightcolor=[("focus", p["primary"])])
    for name in ("TCombobox", "TSpinbox"):
        s.configure(name, fieldbackground=p["surface"], foreground=p["text"], background=p["surface"],
                    bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"],
                    arrowcolor=p["muted"], padding=(8, 4), selectbackground=p["surface"], selectforeground=p["text"])
        s.map(name, fieldbackground=[("readonly", p["surface"])], foreground=[("readonly", p["text"])],
              bordercolor=[("focus", p["primary"])], background=[("active", p["surface_alt"])],
              selectbackground=[("readonly", p["surface"])], selectforeground=[("readonly", p["text"])])
    root.option_add("*TCombobox*Listbox.background", p["surface"])
    root.option_add("*TCombobox*Listbox.foreground", p["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["primary"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["on_primary"])
    root.option_add("*TCombobox*Listbox.font", f["body"])
    s.configure("Treeview", background=p["surface"], fieldbackground=p["surface"], foreground=p["text"],
                rowheight=int(f["body"][1] * 3.2), borderwidth=0, relief="flat", font=f["body"])
    s.map("Treeview", background=[("selected", p["selection"])], foreground=[("selected", p["selection_text"])])
    s.configure("Treeview.Heading", background=p["surface_alt"], foreground=p["muted"], font=f["small_bold"],
                relief="flat", borderwidth=0, padding=(8, 8), bordercolor=p["border"],
                lightcolor=p["surface_alt"], darkcolor=p["surface_alt"])
    s.map("Treeview.Heading", background=[("active", p["border"])])
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    s.configure("Vertical.TScrollbar", background=p["surface_alt"], troughcolor=p["surface"],
                bordercolor=p["surface"], lightcolor=p["surface_alt"], darkcolor=p["surface_alt"],
                arrowcolor=p["muted"], gripcount=0)
    s.map("Vertical.TScrollbar", background=[("active", p["border"])])
    s.configure("Horizontal.TScrollbar", background=p["surface_alt"], troughcolor=p["surface"],
                bordercolor=p["surface"], lightcolor=p["surface_alt"], darkcolor=p["surface_alt"],
                arrowcolor=p["muted"], gripcount=0)
    s.map("Horizontal.TScrollbar", background=[("active", p["border"])])


# -----------------------------------------------------------------------------
# Reusable widgets
# -----------------------------------------------------------------------------

class BarChart(tk.Canvas):
    """Simple vertical bar chart drawn on a Canvas; re-themes itself."""

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp", height: int = 220):
        super().__init__(master, height=height, highlightthickness=0, bd=0)
        self.app = app
        self.data: List[Tuple[str, float]] = []
        self.bind("<Configure>", lambda _e: self.redraw())
        app.on_theme_change(self.redraw)

    def set_data(self, data: List[Tuple[str, float]]) -> None:
        self.data = data
        self.redraw()

    def _bar_colour(self, pct: float) -> str:
        p = self.app.palette
        if pct >= 75:
            return p["danger"]
        if pct >= 55:
            return p["warning"]
        return p["success"]

    def redraw(self) -> None:
        p = self.app.palette
        f = self.app.fonts
        self.delete("all")
        self.configure(bg=p["surface"])
        w = max(self.winfo_width(), 200)
        h = max(self.winfo_height(), 120)
        left, right, top, bottom = 44, 12, 14, 34
        plot_h = h - top - bottom
        plot_w = w - left - right
        for pct in (0, 25, 50, 75, 100):
            y = top + plot_h - plot_h * pct / 100.0
            self.create_line(left, y, w - right, y, fill=p["border"], dash=(2, 4) if pct else ())
            self.create_text(left - 8, y, text=f"{pct}%", anchor="e", fill=p["muted"], font=f["small"])
        if not self.data:
            self.create_text(w / 2, h / 2, text="No data", fill=p["muted"], font=f["body"])
            return
        n = len(self.data)
        slot_w = plot_w / n
        bar_w = min(64, slot_w * 0.56)
        for i, (label, value) in enumerate(self.data):
            cx = left + slot_w * (i + 0.5)
            y = top + plot_h - plot_h * min(value, 100) / 100.0
            colour = self._bar_colour(value)
            self.create_rectangle(cx - bar_w / 2, y, cx + bar_w / 2, top + plot_h, fill=colour, outline="")
            self.create_text(cx, y - 9, text=f"{value:.0f}%", fill=p["text"], font=f["small_bold"])
            self.create_text(cx, top + plot_h + 16, text=label, fill=p["muted"], font=f["small"])


class Toast:
    """Short-lived notification shown in the bottom-right corner."""

    def __init__(self, app: "ResourceOptimizerApp", message: str, kind: str = "success", ms: int = 3200):
        p = app.palette
        colours = {
            "success": (p["success"], "✔"),
            "error": (p["danger"], "✖"),
            "info": (p["primary"], "ℹ"),
            "warning": (p["warning"], "!"),
        }
        accent, icon = colours.get(kind, colours["info"])
        self.frame = tk.Frame(app.root, bg=p["surface"], highlightthickness=1, highlightbackground=p["border"])
        tk.Frame(self.frame, bg=accent, width=4).pack(side=tk.LEFT, fill=tk.Y)
        tk.Label(self.frame, text=icon, bg=p["surface"], fg=accent, font=app.fonts["h3"], padx=10).pack(side=tk.LEFT)
        tk.Label(
            self.frame, text=message, bg=p["surface"], fg=p["text"], font=app.fonts["body"],
            wraplength=360, justify=tk.LEFT, pady=12, padx=(0)
        ).pack(side=tk.LEFT, padx=(0, 16))
        app._toast_offset += 1
        offset = app._toast_offset
        self.frame.place(relx=1.0, rely=1.0, anchor="se", x=-22, y=-(40 + (offset - 1) * 70))
        self.frame.lift()
        app.root.after(ms, lambda: self._close(app))

    def _close(self, app: "ResourceOptimizerApp") -> None:
        app._toast_offset = max(0, app._toast_offset - 1)
        try:
            self.frame.destroy()
        except tk.TclError:
            pass


class Page(ttk.Frame):
    """Base class for content pages."""

    title = ""
    subtitle = ""

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, style="Page.TFrame", padding=(28, 22, 28, 22))
        self.app = app
        head = ttk.Frame(self, style="Page.TFrame")
        head.pack(fill=tk.X, pady=(0, 16))
        self.heading = ttk.Label(head, text=self.title, style="H1.TLabel")
        self.heading.pack(anchor=tk.W)
        if self.subtitle:
            ttk.Label(head, text=self.subtitle, style="PageMuted.TLabel").pack(anchor=tk.W, pady=(2, 0))
        self.head = head

    def card(self, parent: Optional[tk.Misc] = None, padding: Any = 18) -> ttk.Frame:
        return ttk.Frame(parent or self, style="Card.TFrame", padding=padding)

    def refresh(self) -> None:  # pragma: no cover - overridden
        pass


def make_tree(app: "ResourceOptimizerApp", parent: tk.Misc, columns: Sequence[Tuple[str, int]],
              height: int = 10, stretch_col: Optional[str] = None) -> ttk.Treeview:
    """Treeview with vertical scrollbar, zebra rows and themed status tags."""
    wrap = ttk.Frame(parent, style="CardBody.TFrame")
    wrap.pack(fill=tk.BOTH, expand=True)
    tree = ttk.Treeview(wrap, columns=[c for c, _ in columns], show="headings", height=height)
    for col, width in columns:
        tree.heading(col, text=col, anchor=tk.W)
        tree.column(col, width=width, minwidth=40, anchor=tk.W, stretch=(col == stretch_col))
    vsb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=tree.yview)
    hsb = ttk.Scrollbar(wrap, orient=tk.HORIZONTAL, command=tree.xview)
    tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
    tree.grid(row=0, column=0, sticky="nsew")
    vsb.grid(row=0, column=1, sticky="ns")
    hsb.grid(row=1, column=0, sticky="ew")
    wrap.rowconfigure(0, weight=1)
    wrap.columnconfigure(0, weight=1)
    app.register_tree(tree)
    return tree


def fill_tree(tree: ttk.Treeview, rows: Sequence[Sequence[Any]], tags_for: Optional[Callable[[int, Sequence[Any]], Tuple[str, ...]]] = None) -> None:
    tree.delete(*tree.get_children())
    for i, values in enumerate(rows):
        tags = ["odd" if i % 2 else "even"]
        if tags_for:
            tags.extend(tags_for(i, values))
        tree.insert("", tk.END, values=list(values), tags=tuple(tags))


def export_tree_csv(app: "ResourceOptimizerApp", tree: ttk.Treeview, default_name: str) -> None:
    path = filedialog.asksaveasfilename(
        parent=app.root, title="Export to CSV", defaultextension=".csv",
        initialfile=default_name, filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
    )
    if not path:
        return
    cols = list(tree["columns"])
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([tree.heading(c, "text") for c in cols])
        for item in tree.get_children():
            writer.writerow(tree.item(item, "values"))
    app.toast(f"Exported {len(tree.get_children())} rows to {os.path.basename(path)}")


# -----------------------------------------------------------------------------
# Pages
# -----------------------------------------------------------------------------

class DashboardPage(Page):
    title = "Dashboard"
    subtitle = "Today's activity across all CCSIT facilities"

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        self.stats = ttk.Frame(self, style="Page.TFrame")
        self.stats.pack(fill=tk.X)
        self.stat_vars: Dict[str, Tuple[tk.StringVar, tk.StringVar]] = {}
        specs = [
            ("facilities", "Facilities", "rooms and labs"),
            ("today", "Bookings today", "confirmed reservations"),
            ("free", "Free slots today", "open room-slots"),
            ("mine", "Your upcoming", "bookings from today"),
        ]
        for i, (key, label, hint) in enumerate(specs):
            c = self.card(self.stats, padding=(18, 14))
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 14, 0))
            self.stats.columnconfigure(i, weight=1, uniform="stat")
            value = tk.StringVar(value="0")
            sub = tk.StringVar(value=hint)
            ttk.Label(c, text=label.upper(), style="CardCaption.TLabel").pack(anchor=tk.W)
            ttk.Label(c, textvariable=value, style="Stat.TLabel").pack(anchor=tk.W, pady=(4, 0))
            ttk.Label(c, textvariable=sub, style="CardMuted.TLabel").pack(anchor=tk.W)
            self.stat_vars[key] = (value, sub)

        body = ttk.Frame(self, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True, pady=(16, 0))
        body.columnconfigure(0, weight=5, uniform="dash")
        body.columnconfigure(1, weight=6, uniform="dash")
        body.rowconfigure(0, weight=1)

        chart_card = self.card(body)
        chart_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        ttk.Label(chart_card, text="Predicted load today", style="CardTitle.TLabel").pack(anchor=tk.W)
        self.best_var = tk.StringVar()
        ttk.Label(chart_card, textvariable=self.best_var, style="CardMuted.TLabel").pack(anchor=tk.W, pady=(2, 8))
        self.chart = BarChart(chart_card, app, height=240)
        self.chart.pack(fill=tk.BOTH, expand=True)

        sched_card = self.card(body)
        sched_card.grid(row=0, column=1, sticky="nsew")
        top = ttk.Frame(sched_card, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(top, text="Today's schedule", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Open timetable " + ICONS["next"], style="Ghost.TButton",
                   command=lambda: app.show_page("timetable")).pack(side=tk.RIGHT)
        self.tree = make_tree(app, sched_card, [("Time", 110), ("Room", 90), ("Booked by", 190), ("Purpose", 260)],
                              height=9, stretch_col="Purpose")

    def refresh(self) -> None:
        app = self.app
        today = datetime.date.today().isoformat()
        facilities = app.facilities()
        slots = app.time_slots()
        todays = app.query(
            """SELECT b.time_slot, f.room_code, u.full_name, b.purpose
               FROM bookings b JOIN facilities f ON b.facility_id = f.facility_id
               JOIN users u ON b.user_id = u.user_id
               WHERE b.booking_date = ? AND b.status = 'Confirmed'
               ORDER BY b.time_slot, f.room_code""",
            (today,),
        )
        user = app.current_user or {}
        mine = app.query(
            "SELECT COUNT(*) AS c FROM bookings WHERE user_id = ? AND status = 'Confirmed' AND booking_date >= ?",
            (user.get("user_id", -1), today),
        )[0]["c"]
        classes = app.classes_on(datetime.date.today())
        free = max(0, len(facilities) * len(slots) - len(todays) - len(classes))
        self.stat_vars["facilities"][0].set(str(len(facilities)))
        buildings = len({f["building"] for f in facilities})
        self.stat_vars["facilities"][1].set(f"across {buildings} buildings")
        self.stat_vars["today"][0].set(str(len(todays)))
        self.stat_vars["free"][0].set(str(free))
        self.stat_vars["free"][1].set(f"of {len(facilities) * len(slots)} room-slots · {len(classes)} classes")
        self.stat_vars["mine"][0].set(str(mine))
        fc = app.ml.forecast_peak_utilization(today)
        self.chart.set_data([(f["time_slot"].split(" - ")[0], f["predicted_utilization_pct"]) for f in fc])
        if fc:
            best = min(fc, key=lambda f: f["predicted_utilization_pct"])
            self.best_var.set(f"Quietest slot: {best['time_slot']} ({best['predicted_utilization_pct']:.0f}% predicted load)")
        rows = [(r["time_slot"], r["room_code"], r["full_name"], r["purpose"]) for r in todays]
        rows += [(c["time_slot"], c["room_code"], c["instructor"] or "Instructor",
                  f"Class: {c['course_code']}-{c['section']} {c['title']}") for c in classes.values()]
        fill_tree(self.tree, sorted(rows, key=lambda r: (r[0], r[1])))
        name = (user.get("full_name") or "").split(" (")[0]
        self.heading.configure(text=f"{greeting()}, {name.split(' ')[0]}" if name else "Dashboard")


class SearchPage(Page):
    title = "AI Search"
    subtitle = "Ask about rooms, people, courses, schedules and bookings in plain English. Answers come from safe, read-only SQL."

    EXAMPLES = [
        "Who is in MATH 104?",
        "Who teaches math?",
        "Students in ARTI 303",
        "How many students are in each program?",
        "When does MATH 104 meet?",
        "Classes in LAB-A101 on Sunday",
        "Bookings today",
        "Busiest rooms",
        "Which rooms are free at 10:00?",
        "Labs with at least 16GB VRAM and IPS displays",
        "My classes",
        "Show audit history",
    ]

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        box = self.card()
        box.pack(fill=tk.X)
        row = ttk.Frame(box, style="CardBody.TFrame")
        row.pack(fill=tk.X)
        self.query_var = tk.StringVar(value=self.EXAMPLES[0])
        self.entry = ttk.Entry(row, textvariable=self.query_var, style="Search.TEntry", font=app.fonts["body_lg"])
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6)
        self.entry.bind("<Return>", lambda _e: self.run())
        ttk.Button(row, text=ICONS["search"] + "  Ask", style="Accent.TButton", command=self.run).pack(side=tk.LEFT, padx=(10, 0))

        rest = self.EXAMPLES[1:]
        for i, group in enumerate(rest[k:k + 4] for k in range(0, len(rest), 4)):
            chips = ttk.Frame(box, style="CardBody.TFrame")
            chips.pack(fill=tk.X, pady=(12 if i == 0 else 6, 0))
            ttk.Label(chips, text="Try:" if i == 0 else "", width=4, style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
            for ex in group:
                ttk.Button(chips, text=ex, style="Chip.TButton",
                           command=lambda q=ex: (self.query_var.set(q), self.run())).pack(side=tk.LEFT, padx=(0, 6))

        engine_row = ttk.Frame(box, style="CardBody.TFrame")
        engine_row.pack(fill=tk.X, pady=(12, 0))
        self.engine_var = tk.StringVar()
        ttk.Label(engine_row, textvariable=self.engine_var, style="CardMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(engine_row, text="AI engine settings", style="Ghost.TButton",
                   command=self.engine_settings).pack(side=tk.RIGHT)
        self._show_engine()

        sql_card = self.card(padding=(18, 12))
        sql_card.pack(fill=tk.X, pady=(14, 14))
        self.explain_var = tk.StringVar(value="Press Enter or click Ask to run the query.")
        self.explain_label = ttk.Label(sql_card, textvariable=self.explain_var, style="CardTitleSmall.TLabel")
        self.explain_label.pack(anchor=tk.W)
        self.sql_text = tk.Text(sql_card, height=3, wrap=tk.WORD, bd=0, highlightthickness=0, padx=10, pady=8)
        self.sql_text.pack(fill=tk.X, pady=(8, 0))
        self.sql_text.configure(state=tk.DISABLED)
        app.on_theme_change(self._theme_text)

        res = self.card()
        res.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(res, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 10))
        self.count_var = tk.StringVar(value="Results")
        ttk.Label(top, textvariable=self.count_var, style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Export CSV", style="Ghost.TButton",
                   command=lambda: export_tree_csv(app, self.tree, "search_results.csv")).pack(side=tk.RIGHT)
        self.tree = make_tree(app, res, [("Result", 400)], height=12)
        self.tree.bind("<Double-1>", self._run_suggestion)
        self._suggesting = False
        self._ran = False

    def _run_suggestion(self, _event: Any = None) -> None:
        if not self._suggesting:
            return
        sel = self.tree.selection()
        if sel:
            self.query_var.set(self.tree.item(sel[0], "values")[0])
            self.run()

    def _theme_text(self) -> None:
        p = self.app.palette
        self.sql_text.configure(bg=p["surface_alt"], fg=p["text"], font=self.app.fonts["mono"], insertbackground=p["text"])

    def _set_sql(self, text: str) -> None:
        self.sql_text.configure(state=tk.NORMAL)
        self.sql_text.delete("1.0", tk.END)
        self.sql_text.insert("1.0", text)
        self.sql_text.configure(state=tk.DISABLED)

    def _llm(self) -> Optional[ClaudeSQL]:
        llm = getattr(self.app.nl2sql, "llm", None)
        return llm if isinstance(llm, ClaudeSQL) else None

    def _show_engine(self) -> None:
        llm = self._llm()
        self.engine_var.set("Engine: " + (llm.status() if llm else "Built-in engine (offline)"))

    def engine_settings(self) -> None:
        from .admin_gui import FormDialog

        llm = self._llm()
        if llm is None:
            return
        settings = self.app.settings
        values = {"key": settings.get("anthropic_api_key", ""), "remember": bool(settings.get("anthropic_api_key"))}

        def submit(v: Dict[str, Any]) -> None:
            key = (v["key"] or "").strip()
            if key and not key.startswith("sk-ant-"):
                raise ValueError("That does not look like an Anthropic API key (they start with sk-ant-).")
            llm.set_api_key(key or None)
            if key and v["remember"]:
                settings["anthropic_api_key"] = key
            else:
                settings.pop("anthropic_api_key", None)
            save_settings(settings)

        dialog = FormDialog(self.app.root, "AI engine", [
            ("key", "Anthropic API key (leave empty for the offline engine)", "password", ()),
            ("remember", "Remember the key on this computer", "check", ())],
            values, on_submit=submit, submit_text="Save",
            intro=("The built-in engine answers offline. With an Anthropic API key, questions go to Claude, "
                   "which writes the SQL; it is still checked as read-only before it runs. The key can also come "
                   "from the ANTHROPIC_API_KEY environment variable. Needs: pip install anthropic."),
            palette=self.app.palette)
        dialog.wait_window()
        self._show_engine()
        if dialog.result is not None:
            self.app.toast("AI engine: " + llm.status(), "success")

    def run(self) -> None:
        query = self.query_var.get().strip()
        if not query:
            return
        self._ran = True
        self.app.nl2sql.set_user(self.app.current_user)
        try:
            sql, explanation, rows = self.app.nl2sql.query(query)
        except NotUnderstoodError as exc:
            self.explain_label.configure(style="CardTitleSmall.TLabel")
            self.explain_var.set(str(exc))
            self._set_sql("Try one of these:  " + "   ·   ".join(exc.suggestions[:6]))
            self.tree["columns"] = ("Result",)
            self.tree.heading("Result", text="Double-click a suggestion to ask it", anchor=tk.W)
            self.tree.column("Result", width=520, stretch=True)
            fill_tree(self.tree, [(s,) for s in exc.suggestions])
            self.count_var.set("No results")
            self._suggesting = True
            return
        except Exception as exc:  # guardrail or SQL error
            self.explain_label.configure(style="CardDanger.TLabel")
            self.explain_var.set("Blocked by safety guardrail" if isinstance(exc, PermissionError) else "Query failed")
            self._set_sql(str(exc))
            fill_tree(self.tree, [])
            self.count_var.set("No results")
            self.app.toast(str(exc), "error")
            return
        self._suggesting = False
        self.explain_label.configure(style="CardTitleSmall.TLabel")
        self.explain_var.set(explanation)
        self._set_sql(" ".join(sql.split()))
        if not rows:
            self.tree["columns"] = ("Result",)
            self.tree.heading("Result", text="Result", anchor=tk.W)
            fill_tree(self.tree, [("No matching records found.",)])
            self.count_var.set("No results")
            return
        cols = list(rows[0].keys())
        self.tree["columns"] = cols
        for c in cols:
            self.tree.heading(c, text=c.replace("_", " ").title(), anchor=tk.W)
            wide = c in ("installed_software", "purpose", "details", "facility_name", "title", "courses", "departments")
            medium = c in ("name", "student", "instructor", "full_name", "booked_by", "room", "sections", "by_user")
            self.tree.column(c, width=260 if wide else 170 if medium else 110, minwidth=60, anchor=tk.W, stretch=wide)
        fill_tree(self.tree, [[r[c] for c in cols] for r in rows])
        self.count_var.set(f"{len(rows)} result{'s' if len(rows) != 1 else ''}")

    def refresh(self) -> None:
        if not self._ran:
            self.run()


class TimetablePage(Page):
    title = "Timetable"
    subtitle = "Classes come from Blackboard. Click a free cell to book it for study, or a booked cell to view or cancel it."

    ROW_H = 58
    HEAD_H = 40
    LABEL_W = 250

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        # Date navigation in the page header
        nav = ttk.Frame(self.head, style="Page.TFrame")
        nav.place(relx=1.0, rely=0.0, anchor="ne")
        ttk.Button(nav, text=ICONS["prev"], width=3, style="Ghost.TButton", command=lambda: self.shift(-1)).pack(side=tk.LEFT)
        self.date_var = app.date_var
        date_entry = ttk.Entry(nav, textvariable=self.date_var, width=12, justify=tk.CENTER)
        date_entry.pack(side=tk.LEFT, padx=6, ipady=3)
        date_entry.bind("<Return>", lambda _e: self.refresh())
        date_entry.bind("<FocusOut>", lambda _e: self.refresh())
        ttk.Button(nav, text=ICONS["next"], width=3, style="Ghost.TButton", command=lambda: self.shift(1)).pack(side=tk.LEFT)
        ttk.Button(nav, text="Today", style="Ghost.TButton", command=self.go_today).pack(side=tk.LEFT, padx=(8, 0))
        self.day_var = tk.StringVar()
        ttk.Label(nav, textvariable=self.day_var, style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(12, 0))

        body = ttk.Frame(self, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        grid_card = self.card(body, padding=0)
        grid_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.canvas = tk.Canvas(grid_card, highlightthickness=0, bd=0)
        vsb = ttk.Scrollbar(grid_card, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=2, pady=2)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.bind("<Configure>", lambda _e: self.draw())
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Leave>", lambda _e: self._hover(None))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.bind(seq, self._on_wheel)
        legend = ttk.Frame(grid_card, style="CardBody.TFrame")
        self.legend = legend

        side = ttk.Frame(body, style="Page.TFrame", width=330)
        side.grid(row=0, column=1, sticky="ns")
        side.grid_propagate(False)
        side.pack_propagate(False)

        form = self.card(side)
        form.pack(fill=tk.X)
        ttk.Label(form, text="New reservation", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(0, 10))
        self.fac_var = tk.StringVar()
        self.slot_var = tk.StringVar()
        self.purpose_var = tk.StringVar(value="Group study session")
        ttk.Label(form, text="Facility", style="Field.TLabel").pack(anchor=tk.W)
        self.fac_combo = ttk.Combobox(form, textvariable=self.fac_var, state="readonly")
        self.fac_combo.pack(fill=tk.X, pady=(2, 10))
        app.register_combo(self.fac_combo)
        ttk.Label(form, text="Date (YYYY-MM-DD)", style="Field.TLabel").pack(anchor=tk.W)
        ttk.Entry(form, textvariable=self.date_var).pack(fill=tk.X, pady=(2, 10), ipady=2)
        ttk.Label(form, text="Time slot", style="Field.TLabel").pack(anchor=tk.W)
        self.slot_combo = ttk.Combobox(form, textvariable=self.slot_var, state="readonly")
        self.slot_combo.pack(fill=tk.X, pady=(2, 10))
        app.register_combo(self.slot_combo)
        ttk.Label(form, text="Course / purpose", style="Field.TLabel").pack(anchor=tk.W)
        self.purpose_entry = ttk.Entry(form, textvariable=self.purpose_var)
        self.purpose_entry.pack(fill=tk.X, pady=(2, 14), ipady=2)
        self.purpose_entry.bind("<Return>", lambda _e: self.reserve())
        ttk.Button(form, text="Reserve slot", style="Accent.TButton", command=self.reserve).pack(fill=tk.X)

        detail = self.card(side)
        detail.pack(fill=tk.BOTH, expand=True, pady=(14, 0))
        ttk.Label(detail, text="Selected booking", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(0, 8))
        self.detail_var = tk.StringVar(value="Click a booked cell in the grid to see its details.")
        ttk.Label(detail, textvariable=self.detail_var, style="Card.TLabel", wraplength=280, justify=tk.LEFT).pack(anchor=tk.W, fill=tk.X)
        self.cancel_btn = ttk.Button(detail, text="Cancel booking", style="Danger.TButton", command=self.cancel_selected)
        self.selected_booking: Optional[Dict[str, Any]] = None
        self.selected_class: Optional[Dict[str, Any]] = None

        self.facilities: List[Dict[str, Any]] = []
        self.slots: List[str] = []
        self.cells: Dict[Tuple[int, str], Dict[str, Any]] = {}
        self.classes: Dict[Tuple[int, str], Dict[str, Any]] = {}
        self.hover_key: Optional[Tuple[int, str]] = None
        app.on_theme_change(self.draw)

    # -- data ---------------------------------------------------------------
    def shift(self, days: int) -> None:
        d = self._date() or datetime.date.today()
        self.date_var.set((d + datetime.timedelta(days=days)).isoformat())
        self.refresh()

    def go_today(self) -> None:
        self.date_var.set(datetime.date.today().isoformat())
        self.refresh()

    def _date(self) -> Optional[datetime.date]:
        try:
            return datetime.date.fromisoformat(self.date_var.get().strip())
        except ValueError:
            return None

    def refresh(self) -> None:
        app = self.app
        self.facilities = app.facilities()
        self.slots = app.time_slots()
        self.fac_combo["values"] = [app.facility_label(f) for f in self.facilities]
        if self.fac_var.get() not in self.fac_combo["values"] and self.facilities:
            self.fac_var.set(self.fac_combo["values"][0])
        self.slot_combo["values"] = self.slots
        if self.slot_var.get() not in self.slots and self.slots:
            self.slot_var.set(self.slots[1] if len(self.slots) > 1 else self.slots[0])
        d = self._date()
        self.cells = {}
        self.classes = {}
        if d is None:
            self.day_var.set("Invalid date")
        else:
            self.classes = app.classes_on(d)
            note = app.term_note(d)
            self.day_var.set(d.strftime("%A, %d %B %Y") + (f"   ·   {note}" if note else ""))
            rows = app.query(
                """SELECT b.booking_id, b.facility_id, b.user_id, b.time_slot, b.purpose, b.booking_date,
                          u.full_name, u.role, f.room_code, f.facility_name
                   FROM bookings b JOIN users u ON b.user_id = u.user_id
                   JOIN facilities f ON b.facility_id = f.facility_id
                   WHERE b.booking_date = ? AND b.status = 'Confirmed'""",
                (d.isoformat(),),
            )
            for r in rows:
                self.cells[(r["facility_id"], r["time_slot"])] = r
        if self.selected_booking and (self.selected_booking["facility_id"], self.selected_booking["time_slot"]) not in self.cells:
            self._select_booking(None)
        self.draw()

    # -- drawing ------------------------------------------------------------
    def _geometry(self) -> Tuple[float, float]:
        w = max(self.canvas.winfo_width(), 500)
        col_w = (w - self.LABEL_W - 8) / max(1, len(self.slots))
        return w, col_w

    def draw(self) -> None:
        p = self.app.palette
        f = self.app.fonts
        c = self.canvas
        c.delete("all")
        c.configure(bg=p["surface"])
        w, col_w = self._geometry()
        me = (self.app.current_user or {}).get("user_id")
        # header
        c.create_rectangle(0, 0, w, self.HEAD_H, fill=p["surface_alt"], outline="")
        c.create_text(16, self.HEAD_H / 2, text="ROOM", anchor="w", fill=p["muted"], font=f["small_bold"])
        for j, slot in enumerate(self.slots):
            x = self.LABEL_W + j * col_w
            c.create_text(x + col_w / 2, self.HEAD_H / 2, text=slot, fill=p["muted"], font=f["small_bold"])
        c.create_line(0, self.HEAD_H, w, self.HEAD_H, fill=p["border"])
        for i, fac in enumerate(self.facilities):
            y = self.HEAD_H + i * self.ROW_H
            c.create_text(16, y + 20, text=fac["room_code"], anchor="w", fill=p["text"], font=f["body_bold"])
            name = fac["facility_name"]
            if len(name) > 30:
                name = name[:29] + "…"
            c.create_text(16, y + 39, text=name, anchor="w", fill=p["muted"], font=f["small"])
            for j, slot in enumerate(self.slots):
                x0 = self.LABEL_W + j * col_w + 4
                y0 = y + 5
                x1 = x0 + col_w - 8
                y1 = y + self.ROW_H - 5
                key = (fac["facility_id"], slot)
                b = self.cells.get(key)
                lesson = self.classes.get(key)
                hovered = key == self.hover_key
                selected = self.selected_booking is not None and b is not None and b["booking_id"] == self.selected_booking["booking_id"]
                if lesson is not None and b is None:
                    sc = self.selected_class
                    selected = sc is not None and (sc["facility_id"], sc["time_slot"]) == key
                    fill, fg = p["grid_class"], p["grid_class_text"]
                    line1, line2 = f"{lesson['course_code']}-{lesson['section']}", lesson["title"]
                elif b is None:
                    fill, fg = p["grid_free"], p["grid_free_text"]
                    line1, line2 = "Free", ("+ Book for study" if hovered else "for study")
                elif b["user_id"] == me:
                    fill, fg = p["grid_mine"], p["grid_mine_text"]
                    line1, line2 = "You", b["purpose"]
                else:
                    fill, fg = p["grid_booked"], p["grid_booked_text"]
                    line1, line2 = b["full_name"].split(" (")[0], b["purpose"]
                outline = p["primary"] if (hovered or selected) else ""
                self._round_rect(x0, y0, x1, y1, 7, fill=fill, outline=outline, width=2 if selected else 1)
                max_chars = max(6, int((x1 - x0 - 16) / 7))
                if len(line1) > max_chars:
                    line1 = line1[: max_chars - 1] + "…"
                if len(line2) > max_chars:
                    line2 = line2[: max_chars - 1] + "…"
                c.create_text(x0 + 10, y0 + 15, text=line1, anchor="w", fill=fg, font=f["small_bold"])
                if line2:
                    c.create_text(x0 + 10, y0 + 32, text=line2, anchor="w", fill=fg, font=f["small"])
            c.create_line(0, y + self.ROW_H, w, y + self.ROW_H, fill=p["border"])
        total_h = self.HEAD_H + len(self.facilities) * self.ROW_H + 50
        # legend
        ly = self.HEAD_H + len(self.facilities) * self.ROW_H + 24
        lx = 16
        for label, fill in (("Free for study", p["grid_free"]), ("Class (Blackboard)", p["grid_class"]),
                            ("Booked", p["grid_booked"]), ("Your booking", p["grid_mine"])):
            self._round_rect(lx, ly - 7, lx + 14, ly + 7, 3, fill=fill, outline=p["border"])
            c.create_text(lx + 20, ly, text=label, anchor="w", fill=p["muted"], font=f["small"])
            lx += 150
        c.configure(scrollregion=(0, 0, w, total_h))

    def _round_rect(self, x0: float, y0: float, x1: float, y1: float, r: float, **kw: Any) -> int:
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
               x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def _cell_at(self, event: tk.Event) -> Optional[Tuple[int, str]]:
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        _, col_w = self._geometry()
        if x < self.LABEL_W or y < self.HEAD_H:
            return None
        i = int((y - self.HEAD_H) // self.ROW_H)
        j = int((x - self.LABEL_W) // col_w)
        if 0 <= i < len(self.facilities) and 0 <= j < len(self.slots):
            return (self.facilities[i]["facility_id"], self.slots[j])
        return None

    def _hover(self, key: Optional[Tuple[int, str]]) -> None:
        if key != self.hover_key:
            self.hover_key = key
            self.canvas.configure(cursor="hand2" if key else "")
            self.draw()

    def on_motion(self, event: tk.Event) -> None:
        self._hover(self._cell_at(event))

    def _on_wheel(self, event: tk.Event) -> None:
        if getattr(event, "num", None) == 4:
            delta = -1
        elif getattr(event, "num", None) == 5:
            delta = 1
        else:
            delta = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(delta, "units")

    def on_click(self, event: tk.Event) -> None:
        key = self._cell_at(event)
        if not key:
            return
        fac_id, slot = key
        booking = self.cells.get(key)
        lesson = self.classes.get(key)
        if booking is None and lesson is not None:
            self._select_booking(None)
            self._select_class(lesson)
        elif booking is None:
            self.select_facility(fac_id)
            self.slot_var.set(slot)
            self._select_booking(None)
            self.purpose_entry.focus_set()
            self.purpose_entry.select_range(0, tk.END)
        else:
            self._select_booking(booking)
        self.draw()

    def select_facility(self, fac_id: int) -> None:
        for fac in self.facilities:
            if fac["facility_id"] == fac_id:
                self.fac_var.set(self.app.facility_label(fac))

    def _select_class(self, lesson: Dict[str, Any]) -> None:
        self.selected_class = lesson
        self.detail_var.set(
            f"{lesson['course_code']} · section {lesson['section']}\n"
            f"{lesson['title']} ({lesson['kind']})\n"
            f"{lesson['room_code']} · {lesson['time_slot']}\n\n"
            f"Instructor: {lesson['instructor'] or 'to be announced'}\n"
            f"Students: {lesson['enrolled']}\n"
            f"{lesson['term_name']} (from Blackboard)\n\n"
            "This slot is taught every week, so it can't be booked. Pick a green cell to book the room for study."
        )

    def _select_booking(self, booking: Optional[Dict[str, Any]]) -> None:
        self.selected_booking = booking
        self.selected_class = None
        if booking is None:
            self.detail_var.set("Click a booked cell in the grid to see its details.")
            self.cancel_btn.pack_forget()
            return
        self.detail_var.set(
            f"Booking #{booking['booking_id']}\n"
            f"{booking['room_code']} · {booking['facility_name']}\n"
            f"{booking['booking_date']}  ·  {booking['time_slot']}\n\n"
            f"Booked by {booking['full_name']} ({booking['role']})\n"
            f"Purpose: {booking['purpose']}"
        )
        self.cancel_btn.pack(fill=tk.X, pady=(14, 0))

    # -- actions ------------------------------------------------------------
    def reserve(self) -> None:
        app = self.app
        date = self.date_var.get().strip()
        if not valid_iso_date(date):
            messagebox.showerror("Invalid date", "Please enter the date as YYYY-MM-DD.", parent=app.root)
            return
        if not self.fac_var.get() or not self.slot_var.get():
            return
        user = app.acting_user()
        if not user:
            messagebox.showerror("Not signed in", "No active user. Please sign in again.", parent=app.root)
            return
        fac_id = int(self.fac_var.get().split(":")[0])
        ok, msg = app.db.create_booking(fac_id, user["user_id"], date, self.slot_var.get(), self.purpose_var.get())
        app.refresh_all()
        if ok:
            app.toast(msg, "success")
        else:
            title = "Class in session" if msg.startswith("CLASS IN SESSION") else "Double booking prevented"
            messagebox.showerror(title, msg, parent=app.root)

    def cancel_selected(self) -> None:
        if self.selected_booking:
            if self.app.cancel_booking(self.selected_booking["booking_id"]):
                self._select_booking(None)


class BookingsPage(Page):
    title = "Bookings"
    subtitle = "Every reservation, with search, filters and export."

    FILTERS = ["All", "Mine", "Upcoming", "Confirmed", "Cancelled"]

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        bar = ttk.Frame(self, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 12))
        ttk.Button(bar, text="Cancel selected", style="Danger.TButton", command=self.cancel_selected).pack(side=tk.RIGHT)
        ttk.Button(bar, text="Export CSV", style="Ghost.TButton",
                   command=lambda: export_tree_csv(app, self.tree, "bookings.csv")).pack(side=tk.RIGHT, padx=(0, 8))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.refresh())
        ttk.Label(bar, text=ICONS["search"], style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(bar, textvariable=self.search_var, width=26).pack(side=tk.LEFT, ipady=3)
        self.filter_var = tk.StringVar(value="All")
        self.seg_buttons: Dict[str, ttk.Button] = {}
        seg = ttk.Frame(bar, style="Page.TFrame")
        seg.pack(side=tk.LEFT, padx=(14, 0))
        for name in self.FILTERS:
            b = ttk.Button(seg, text=name, style="Seg.TButton", command=lambda n=name: self.set_filter(n))
            b.pack(side=tk.LEFT, padx=(0, 4))
            self.seg_buttons[name] = b

        card = self.card()
        card.pack(fill=tk.BOTH, expand=True)
        self.count_var = tk.StringVar()
        ttk.Label(card, textvariable=self.count_var, style="CardMuted.TLabel").pack(anchor=tk.W, pady=(0, 8))
        self.tree = make_tree(app, card, [
            ("ID", 44), ("Status", 90), ("Date", 96), ("Time slot", 110), ("Room", 84), ("Facility", 190),
            ("Booked by", 170), ("Role", 96), ("Purpose", 220),
        ], height=16, stretch_col="Purpose")
        self.tree.bind("<Delete>", lambda _e: self.cancel_selected())
        self._update_seg()

    def set_filter(self, name: str) -> None:
        self.filter_var.set(name)
        self._update_seg()
        self.refresh()

    def _update_seg(self) -> None:
        for name, b in self.seg_buttons.items():
            b.configure(style="SegActive.TButton" if name == self.filter_var.get() else "Seg.TButton")

    def refresh(self) -> None:
        app = self.app
        rows = app.query(
            """SELECT b.booking_id, f.room_code, f.facility_name, u.full_name, u.role, u.user_id,
                      b.booking_date, b.time_slot, b.purpose, b.status
               FROM bookings b JOIN facilities f ON b.facility_id = f.facility_id
               JOIN users u ON b.user_id = u.user_id
               ORDER BY b.booking_date DESC, b.time_slot, b.booking_id DESC"""
        )
        flt = self.filter_var.get()
        me = (app.current_user or {}).get("user_id")
        today = datetime.date.today().isoformat()
        if flt == "Mine":
            rows = [r for r in rows if r["user_id"] == me]
        elif flt == "Upcoming":
            rows = [r for r in rows if r["booking_date"] >= today and r["status"] == "Confirmed"]
        elif flt in ("Confirmed", "Cancelled"):
            rows = [r for r in rows if r["status"] == flt]
        needle = self.search_var.get().strip().lower()
        if needle:
            rows = [r for r in rows if needle in " ".join(str(v) for v in r.values()).lower()]
        fill_tree(
            self.tree,
            [(r["booking_id"], r["status"], r["booking_date"], r["time_slot"], r["room_code"], r["facility_name"],
              r["full_name"], r["role"], r["purpose"]) for r in rows],
            lambda _i, v: ("cancelled",) if v[1] == "Cancelled" else ("confirmed",),
        )
        self.count_var.set(f"{len(rows)} booking{'s' if len(rows) != 1 else ''}")

    def cancel_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            self.app.toast("Select a booking row to cancel.", "info")
            return
        self.app.cancel_booking(int(self.tree.item(sel[0], "values")[0]))


class MatcherPage(Page):
    title = "Hardware Matcher"
    subtitle = "Rank rooms by GPU, display, memory and seating against your needs. Double-click a result to book it."

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        filt = self.card()
        filt.pack(fill=tk.X)
        self.vram_var = tk.StringVar(value="12")
        self.panel_var = tk.StringVar(value="IPS")
        self.cap_var = tk.StringVar(value="1")
        self.sw_var = tk.StringVar(value="Python")
        fields = [
            ("Min GPU VRAM (GB)", lambda p: ttk.Combobox(p, textvariable=self.vram_var, values=["0", "4", "6", "8", "12", "16", "24"], state="readonly", width=10)),
            ("Display panel", lambda p: ttk.Combobox(p, textvariable=self.panel_var, values=["Any", "IPS", "OLED", "TN"], state="readonly", width=10)),
            ("Min seats", lambda p: ttk.Spinbox(p, textvariable=self.cap_var, from_=1, to=200, width=8)),
            ("Required software (comma separated)", lambda p: ttk.Entry(p, textvariable=self.sw_var, width=34)),
        ]
        for i, (label, factory) in enumerate(fields):
            col = ttk.Frame(filt, style="CardBody.TFrame")
            col.grid(row=0, column=i, sticky="w", padx=(0, 18))
            ttk.Label(col, text=label, style="Field.TLabel").pack(anchor=tk.W)
            w = factory(col)
            w.pack(anchor=tk.W, pady=(2, 0), ipady=2)
            if isinstance(w, ttk.Combobox):
                app.register_combo(w)
                w.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
            else:
                w.bind("<Return>", lambda _e: self.refresh())
        ttk.Button(filt, text=ICONS["matcher"] + "  Match", style="Accent.TButton", command=self.refresh).grid(row=0, column=len(fields), sticky="s")
        filt.columnconfigure(len(fields) - 1, weight=1)

        res = self.card()
        res.pack(fill=tk.BOTH, expand=True, pady=(14, 0))
        self.count_var = tk.StringVar()
        ttk.Label(res, textvariable=self.count_var, style="CardTitle.TLabel").pack(anchor=tk.W, pady=(0, 10))
        self.tree = make_tree(app, res, [
            ("Score", 175), ("Room", 90), ("Name", 210), ("GPU", 150), ("VRAM", 70),
            ("Panel", 70), ("RAM", 70), ("Seats", 60), ("Software", 300),
        ], height=12, stretch_col="Software")
        self.tree.bind("<Double-1>", self.book_selected)
        self._ids: Dict[str, int] = {}

    def refresh(self) -> None:
        try:
            cap = max(1, int(self.cap_var.get()))
        except ValueError:
            cap = 1
        results = self.app.ml.match_hardware(
            min_vram_gb=int(self.vram_var.get() or 0),
            preferred_panel=self.panel_var.get(),
            min_capacity=cap,
            required_software=self.sw_var.get(),
        )
        fill_tree(self.tree, [
            (score_bar(r["match_score"]), r["room_code"], r["facility_name"], r["gpu_model"],
             f"{r['gpu_vram_gb']} GB", r["display_panel"], f"{r['ram_gb']} GB", r["capacity"], r["installed_software"])
            for r in results
        ], lambda i, _v: ("top",) if i == 0 else ())
        self._ids = {r["room_code"]: r["facility_id"] for r in results}
        self.count_var.set(f"{len(results)} matching room{'s' if len(results) != 1 else ''}" if results else "No rooms match these requirements")

    def book_selected(self, _event: Any = None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        room = self.tree.item(sel[0], "values")[1]
        fac_id = self._ids.get(room)
        if fac_id is not None:
            page: TimetablePage = self.app.pages["timetable"]  # type: ignore[assignment]
            self.app.show_page("timetable")
            page.select_facility(fac_id)
            self.app.toast(f"{room} selected. Pick a free slot to book it.", "info")


class ForecastPage(Page):
    title = "Utilisation Forecast"
    subtitle = "Predicted peak load per time slot, combining historical patterns with live bookings."

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        nav = ttk.Frame(self.head, style="Page.TFrame")
        nav.place(relx=1.0, rely=0.0, anchor="ne")
        ttk.Label(nav, text="Date", style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        e = ttk.Entry(nav, textvariable=app.date_var, width=12, justify=tk.CENTER)
        e.pack(side=tk.LEFT, ipady=3)
        e.bind("<Return>", lambda _e: self.refresh())
        ttk.Button(nav, text="Update", style="Ghost.TButton", command=self.refresh).pack(side=tk.LEFT, padx=(8, 0))

        chart_card = self.card()
        chart_card.pack(fill=tk.X)
        self.summary_var = tk.StringVar()
        ttk.Label(chart_card, textvariable=self.summary_var, style="CardTitle.TLabel").pack(anchor=tk.W, pady=(0, 6))
        self.chart = BarChart(chart_card, app, height=230)
        self.chart.pack(fill=tk.X)

        table_card = self.card()
        table_card.pack(fill=tk.BOTH, expand=True, pady=(14, 0))
        self.tree = make_tree(app, table_card, [
            ("Time slot", 140), ("Active bookings", 130), ("Predicted load", 130), ("Recommendation", 420),
        ], height=6, stretch_col="Recommendation")

    def refresh(self) -> None:
        date = self.app.date_var.get().strip()
        if not valid_iso_date(date):
            self.summary_var.set("Enter a valid date (YYYY-MM-DD)")
            return
        fc = self.app.ml.forecast_peak_utilization(date)
        self.chart.set_data([(f["time_slot"].split(" - ")[0], f["predicted_utilization_pct"]) for f in fc])

        def tag(_i: int, v: Sequence[Any]) -> Tuple[str, ...]:
            text = str(v[3])
            if text.startswith("High"):
                return ("high",)
            if text.startswith("Moderate"):
                return ("moderate",)
            return ("optimal",)

        fill_tree(self.tree, [(f["time_slot"], f["active_bookings"], f"{f['predicted_utilization_pct']}%",
                               f["status_recommendation"]) for f in fc], tag)
        if fc:
            peak = max(fc, key=lambda f: f["predicted_utilization_pct"])
            best = min(fc, key=lambda f: f["predicted_utilization_pct"])
            self.summary_var.set(f"Peak {peak['time_slot']} ({peak['predicted_utilization_pct']:.0f}%)  ·  "
                                 f"Best time to study {best['time_slot']} ({best['predicted_utilization_pct']:.0f}%)")


class AuditPage(Page):
    title = "Audit Log"
    subtitle = "Every booking and cancellation, recorded automatically by database triggers."

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        bar = ttk.Frame(self, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 12))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.refresh())
        ttk.Label(bar, text=ICONS["search"], style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(bar, textvariable=self.search_var, width=34).pack(side=tk.LEFT, ipady=3)
        ttk.Button(bar, text="Export CSV", style="Ghost.TButton",
                   command=lambda: export_tree_csv(app, self.tree, "audit_log.csv")).pack(side=tk.RIGHT)
        card = self.card()
        card.pack(fill=tk.BOTH, expand=True)
        self.tree = make_tree(app, card, [
            ("Log", 60), ("Event", 170), ("Booking", 80), ("Facility", 80), ("User", 70),
            ("Details", 440), ("Timestamp", 160),
        ], height=18, stretch_col="Details")

    def refresh(self) -> None:
        rows = self.app.query("SELECT * FROM audit_logs ORDER BY log_id DESC")
        needle = self.search_var.get().strip().lower()
        if needle:
            rows = [r for r in rows if needle in " ".join(str(v) for v in r.values()).lower()]
        fill_tree(self.tree, [(r["log_id"], r["event_type"], r["booking_id"], r["facility_id"], r["user_id"],
                               r["details"], r["logged_at"]) for r in rows],
                  lambda _i, v: ("cancelled",) if "CANCEL" in str(v[1]) else ("created",))


# -----------------------------------------------------------------------------
# Main application window
# -----------------------------------------------------------------------------

class ResourceOptimizerApp:
    def __init__(self, root: tk.Tk, db: ResourceDatabase, nl2sql: Optional[NL2SQLEngine] = None,
                 ml: Optional[HardwareAndMLEngine] = None, settings: Optional[Dict[str, Any]] = None,
                 accounts: Optional[Any] = None, user: Optional[Dict[str, Any]] = None,
                 on_sign_out: Optional[Callable[[], None]] = None, session: Optional[Dict[str, Any]] = None,
                 on_session_end: Optional[Callable[[str, str], None]] = None):
        """``accounts`` (an :class:`app.accounts.AccountService`) adds the admin pages and
        password change; ``user`` + ``on_sign_out`` run the app for a signed-in user
        instead of showing the demo profile picker. ``session`` (from
        ``accounts.security.start_session``) turns on the heartbeat and idle
        sign-out; ``on_session_end(event, message)`` is called when it ends."""
        self.root = root
        self.db = db
        self.settings = settings if settings is not None else load_settings()
        self.nl2sql = nl2sql or NL2SQLEngine(db, llm=ClaudeSQL(db, api_key=self.settings.get("anthropic_api_key")))
        self.academics = AcademicService(db)
        self.academics.ensure_terms()
        self.ml = ml or HardwareAndMLEngine(db)
        self.palette: Dict[str, str] = PALETTES.get(self.settings.get("theme", "light"), LIGHT)
        self.current_user: Optional[Dict[str, Any]] = None
        self.accounts = accounts
        self.on_sign_out: Optional[Callable[[], None]] = None
        self.session = session
        self.session_guard: Optional[Any] = None
        self.pages: Dict[str, Page] = {}
        self.nav_items: Dict[str, Dict[str, Any]] = {}
        self.current_page: Optional[str] = None
        self._theme_hooks: List[Callable[[], None]] = []
        self._refresh_hooks: List[Callable[[], None]] = []
        self._trees: List[ttk.Treeview] = []
        self._combos: List[ttk.Combobox] = []
        self._toast_offset = 0
        self.date_var = tk.StringVar(master=root, value=datetime.date.today().isoformat())

        self._init_fonts()
        self.style = ttk.Style(root)
        self.style.theme_use("clam")

        root.title(APP_NAME)
        root.geometry(self.settings.get("geometry", "1360x840"))
        root.minsize(1100, 680)

        self._build_shell()
        self._build_pages()
        if accounts is not None:
            from .admin_gui import add_admin_pages

            add_admin_pages(self, accounts)
        self.apply_theme()
        if on_sign_out is not None:
            self.enable_sign_in_mode(on_sign_out)
        if user is not None:
            self.set_current_user(user)
            if on_sign_out is not None and accounts is not None:
                from .people_gui import install_offer_button

                install_offer_button(self)
        else:
            users = self.users()
            start_id = self.settings.get("last_user_id")
            start = next((u for u in users if u["user_id"] == start_id), users[0] if users else None)
            if start:
                self.set_current_user(start)
        self.show_page(self.settings.get("last_page", "dashboard"))
        self._bind_keys()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._tick()
        if session is not None and accounts is not None:
            from .security_gui import SessionGuard

            self.session_guard = SessionGuard(self, accounts.security, session,
                                              on_session_end or (lambda _e, _m: self._sign_out()))
            if user is not None:
                root.after(600, lambda: self._welcome(user))

    # -- fonts & theme ------------------------------------------------------
    def _init_fonts(self) -> None:
        self.fonts = build_fonts(self.root)

    def on_theme_change(self, callback: Callable[[], None]) -> None:
        self._theme_hooks.append(callback)

    def register_tree(self, tree: ttk.Treeview) -> None:
        self._trees.append(tree)

    def register_combo(self, combo: ttk.Combobox) -> None:
        self._combos.append(combo)

    def register_refresh(self, callback: Callable[[], None]) -> None:
        self._refresh_hooks.append(callback)

    def toggle_theme(self) -> None:
        self.palette = DARK if self.palette["name"] == "light" else LIGHT
        self.settings["theme"] = self.palette["name"]
        save_settings(self.settings)
        self.apply_theme()

    def apply_theme(self) -> None:
        p, f, s = self.palette, self.fonts, self.style
        configure_styles(self.root, s, p, f)
        for combo in self._combos:
            try:
                popdown = combo.tk.eval(f"ttk::combobox::PopdownWindow {combo}")
                combo.tk.call(f"{popdown}.f.l", "configure", "-background", p["surface"], "-foreground", p["text"],
                              "-selectbackground", p["primary"], "-selectforeground", p["on_primary"])
            except tk.TclError:
                pass

        for tree in self._trees:
            tree.tag_configure("odd", background=p["row_alt"])
            tree.tag_configure("even", background=p["surface"])
            tree.tag_configure("cancelled", foreground=p["muted"])
            tree.tag_configure("confirmed", foreground=p["text"])
            tree.tag_configure("created", foreground=p["text"])
            tree.tag_configure("top", foreground=p["primary"])
            tree.tag_configure("high", foreground=p["danger"])
            tree.tag_configure("moderate", foreground=p["warning"])
            tree.tag_configure("optimal", foreground=p["success"])

        # Plain tk widgets in the shell
        self.sidebar.configure(bg=p["sidebar"])
        for w in self._sidebar_widgets:
            w.configure(bg=p["sidebar"])
        self.brand_mark.configure(bg=p["primary"], fg=p["on_primary"])
        self.brand_title.configure(fg=p["sidebar_active_text"])
        self.brand_sub.configure(fg=p["sidebar_text"])
        self.nav_caption.configure(fg=p["sidebar_text"])
        self.footer_label.configure(fg=p["sidebar_text"])
        self.header_border.configure(bg=p["border"])
        self.status_border.configure(bg=p["border"])
        self.avatar.configure(bg=p["primary_soft"], fg=p["primary"] if p["name"] == "light" else p["text"])
        self.theme_btn.configure(text=(ICONS["light"] + "  Light") if p["name"] == "dark" else (ICONS["dark"] + "  Dark"))
        self._style_nav()
        for hook in self._theme_hooks:
            try:
                hook()
            except tk.TclError:
                pass

    # -- shell --------------------------------------------------------------
    def _build_shell(self) -> None:
        root = self.root
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)

        self.sidebar = tk.Frame(root, width=236)
        self.sidebar.grid(row=0, column=0, rowspan=3, sticky="ns")
        self.sidebar.grid_propagate(False)
        self.sidebar.pack_propagate(False)
        brand = tk.Frame(self.sidebar)
        brand.pack(fill=tk.X, padx=18, pady=(18, 16))
        self.brand_mark = tk.Label(brand, text="SU", font=self.fonts["brand"], width=3, pady=6)
        self.brand_mark.pack(side=tk.LEFT)
        txt = tk.Frame(brand)
        txt.pack(side=tk.LEFT, padx=(10, 0))
        self.brand_title = tk.Label(txt, text="Resource Optimizer", font=self.fonts["body_bold"], anchor="w")
        self.brand_title.pack(anchor=tk.W)
        self.brand_sub = tk.Label(txt, text="IAU · CCSIT", font=self.fonts["small"], anchor="w")
        self.brand_sub.pack(anchor=tk.W)
        self.nav_caption = tk.Label(self.sidebar, text="MENU", font=self.fonts["small_bold"], anchor="w")
        self.nav_caption.pack(fill=tk.X, padx=22, pady=(0, 6))
        self.nav_frame = tk.Frame(self.sidebar)
        self.nav_frame.pack(fill=tk.X)
        self.footer_label = tk.Label(self.sidebar, text="CSC 305 · 5MA2 · Team 6\nCtrl+D: dark / light mode",
                                     font=self.fonts["small"], justify=tk.LEFT, anchor="w")
        self.footer_label.pack(side=tk.BOTTOM, fill=tk.X, padx=22, pady=12)
        self._sidebar_widgets = [brand, txt, self.brand_title, self.brand_sub, self.nav_caption, self.nav_frame, self.footer_label]

        # header
        header = ttk.Frame(root, style="Header.TFrame", padding=(28, 12))
        header.grid(row=0, column=1, sticky="ew")
        # The right-hand controls are packed first so a narrow window shortens the title, not the buttons.
        right = ttk.Frame(header, style="Header.TFrame")
        right.pack(side=tk.RIGHT)
        self.header_title = ttk.Label(header, text=APP_NAME, style="Header.TLabel", font=self.fonts["h3"])
        self.header_title.pack(side=tk.LEFT)
        self.header_subtitle = ttk.Label(header, text="   " + APP_SUBTITLE, style="HeaderMuted.TLabel")
        self.header_subtitle.pack(side=tk.LEFT)
        self.theme_btn = ttk.Button(right, style="Header.TButton", command=self.toggle_theme)
        self.theme_btn.pack(side=tk.RIGHT, padx=(12, 0))
        self.sign_out_btn = ttk.Button(right, text="Sign out", style="Header.TButton", command=self._sign_out)
        self.user_box = ttk.Frame(right, style="Header.TFrame")
        self.user_box.pack(side=tk.RIGHT)
        self.avatar = tk.Label(self.user_box, text="?", font=self.fonts["body_bold"], width=3, pady=4)
        self.avatar.pack(side=tk.LEFT, padx=(0, 10))
        who = ttk.Frame(self.user_box, style="Header.TFrame")
        who.pack(side=tk.LEFT)
        self.user_name_var = tk.StringVar(master=root)
        self.user_role_var = tk.StringVar(master=root)
        # Profile switcher (kept until a login screen replaces it).
        self.user_var = tk.StringVar(master=root)
        self.user_combo = ttk.Combobox(who, textvariable=self.user_var, state="readonly", width=34)
        self.user_combo.pack(anchor=tk.W)
        self.user_combo.bind("<<ComboboxSelected>>", self._on_user_combo)
        self.register_combo(self.user_combo)
        self.user_name_label = ttk.Label(who, textvariable=self.user_name_var, style="Header.TLabel", font=self.fonts["body_bold"])
        ttk.Label(who, textvariable=self.user_role_var, style="HeaderMuted.TLabel").pack(anchor=tk.W)
        self.header_border = tk.Frame(root, height=1)
        self.header_border.grid(row=0, column=1, sticky="sew")

        self.content = ttk.Frame(root, style="Page.TFrame")
        self.content.grid(row=1, column=1, sticky="nsew")
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1)

        status = ttk.Frame(root, style="Status.TFrame", padding=(28, 6))
        status.grid(row=2, column=1, sticky="ew")
        self.status_border = tk.Frame(root, height=1)
        self.status_border.grid(row=2, column=1, sticky="new")
        db_name = os.path.basename(getattr(self.db, "db_path", "") or "") or "in-memory"
        ttk.Label(status, text=ICONS["dot"] + " Database connected", style="StatusOk.TLabel").pack(side=tk.LEFT)
        ttk.Label(status, text=f"   ·   {db_name}   ·   double-booking protection on", style="Status.TLabel").pack(side=tk.LEFT)
        today = datetime.date.today()
        term = self.academics.term_for_date(today)
        ttk.Label(status, text=f"   ·   {term['name'] if term else 'Between terms'}   ·   Blackboard courses",
                  style="Status.TLabel").pack(side=tk.LEFT)
        self.clock_var = tk.StringVar(master=root)
        ttk.Label(status, textvariable=self.clock_var, style="Status.TLabel").pack(side=tk.RIGHT)

    def add_nav(self, key: str, title: str, icon: str, admin_only: bool = False,
                roles: Optional[Sequence[str]] = None) -> None:
        row = tk.Frame(self.nav_frame, cursor="hand2")
        bar = tk.Frame(row, width=3)
        bar.pack(side=tk.LEFT, fill=tk.Y)
        icon_lbl = tk.Label(row, text=icon, font=self.fonts["icon"], width=2, anchor="center")
        icon_lbl.pack(side=tk.LEFT, padx=(14, 6), pady=5)
        text_lbl = tk.Label(row, text=title, font=self.fonts["nav"], anchor="w")
        text_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
        row.pack(fill=tk.X, padx=10, pady=1)
        item = {"row": row, "bar": bar, "icon": icon_lbl, "text": text_lbl, "admin_only": admin_only,
                "roles": tuple(roles) if roles else None, "hover": False}
        self.nav_items[key] = item
        for w in (row, icon_lbl, text_lbl):
            w.bind("<Button-1>", lambda _e, k=key: self.show_page(k))
            w.bind("<Enter>", lambda _e, k=key: self._nav_hover(k, True))
            w.bind("<Leave>", lambda _e, k=key: self._nav_hover(k, False))

    def _nav_hover(self, key: str, on: bool) -> None:
        self.nav_items[key]["hover"] = on
        self._style_nav()

    def _style_nav(self) -> None:
        p = self.palette
        for key, item in self.nav_items.items():
            active = key == self.current_page
            bg = p["sidebar_active"] if (active or item["hover"]) else p["sidebar"]
            fg = p["sidebar_active_text"] if active else p["sidebar_text"]
            item["row"].configure(bg=bg)
            item["bar"].configure(bg=p["primary"] if active else bg)
            item["icon"].configure(bg=bg, fg=p["primary"] if active else fg)
            item["text"].configure(bg=bg, fg=fg, font=self.fonts["body_bold"] if active else self.fonts["nav"])

    def add_page(self, key: str, title: str, icon: str, builder: Callable[[tk.Misc], Any], admin_only: bool = False,
                 roles: Optional[Sequence[str]] = None) -> Any:
        """Register a page. ``builder(parent)`` must return a widget; if it has a
        ``refresh()`` method it is called whenever the page is shown."""
        page = builder(self.content)
        page.grid(row=0, column=0, sticky="nsew")
        self.pages[key] = page
        self.add_nav(key, title, icon, admin_only, roles)
        self._update_nav_visibility()
        return page

    def _build_pages(self) -> None:
        self.add_page("dashboard", "Dashboard", ICONS["dashboard"], lambda m: DashboardPage(m, self))
        self.add_page("search", "AI Search", ICONS["search"], lambda m: SearchPage(m, self))
        self.add_page("timetable", "Timetable", ICONS["timetable"], lambda m: TimetablePage(m, self))
        from .courses_gui import CoursesPage  # imported here: courses_gui imports this module

        self.add_page("courses", "Courses & Terms", ICONS["courses"], lambda m: CoursesPage(m, self))
        from .learning_gui import add_learning_page  # imported here: learning_gui imports this module

        add_learning_page(self)
        from .planner_gui import PLANNER_ICON, PlannerPage  # imported here: planner_gui imports this module

        self.add_page("planner", "Study Planner", PLANNER_ICON, lambda m: PlannerPage(m, self))
        from .teaching_gui import TEACHING_ICON, TeachingPage  # imported here: teaching_gui imports this module

        self.add_page("teaching", "Faculty", TEACHING_ICON, lambda m: TeachingPage(m, self))
        from .sis_gui import add_sis_page  # imported here: sis_gui imports this module

        add_sis_page(self)
        self.add_page("bookings", "Bookings", ICONS["bookings"], lambda m: BookingsPage(m, self))
        self.add_page("matcher", "Hardware Matcher", ICONS["matcher"], lambda m: MatcherPage(m, self))
        self.add_page("forecast", "Forecast", ICONS["forecast"], lambda m: ForecastPage(m, self))
        from .campus_map import MAP_ICON, CampusMapPage  # imported here: campus_map imports this module

        self.add_page("map", "Campus Map", MAP_ICON, lambda m: CampusMapPage(m, self))
        self.add_page("audit", "Audit Log", ICONS["audit"], lambda m: AuditPage(m, self), admin_only=True)

    def _is_admin(self) -> bool:
        return (self.current_user or {}).get("role") == "Administrator"

    def _nav_allowed(self, key: str) -> bool:
        item = self.nav_items.get(key, {})
        if item.get("admin_only") and not self._is_admin():
            return False
        roles = item.get("roles")
        return not roles or (self.current_user or {}).get("role") in roles

    def _update_nav_visibility(self) -> None:
        for key, item in self.nav_items.items():
            visible = self._nav_allowed(key)
            if visible:
                item["row"].pack(fill=tk.X, padx=10, pady=1)
            else:
                item["row"].pack_forget()
        # keep sidebar order stable
        for key, item in self.nav_items.items():
            if item["row"].winfo_manager():
                item["row"].pack_forget()
                item["row"].pack(fill=tk.X, padx=10, pady=1)

    def show_page(self, key: str) -> None:
        if key not in self.pages:
            key = "dashboard"
        if not self._nav_allowed(key):
            key = "dashboard"
        self.current_page = key
        page = self.pages[key]
        page.tkraise()
        if hasattr(page, "refresh"):
            page.refresh()
        self._style_nav()
        self.settings["last_page"] = key

    def refresh_all(self) -> None:
        for page in self.pages.values():
            if hasattr(page, "refresh"):
                page.refresh()
        for hook in self._refresh_hooks:
            hook()

    # -- users --------------------------------------------------------------
    def users(self) -> List[Dict[str, Any]]:
        return self.query("SELECT user_id, username, full_name, role FROM users ORDER BY user_id")

    def _user_label(self, u: Dict[str, Any]) -> str:
        return f"{u['user_id']}: {u['full_name']} [{u['role']}]"

    def _on_user_combo(self, _e: Any = None) -> None:
        uid = int(self.user_var.get().split(":")[0])
        user = next((u for u in self.users() if u["user_id"] == uid), None)
        if user:
            self.set_current_user(user)
            self.toast(f"Now acting as {user['full_name']}", "info")

    def set_current_user(self, user: Dict[str, Any]) -> None:
        self.current_user = dict(user)
        name = user.get("full_name", "")
        initials = "".join(part[0] for part in name.split(" (")[0].split()[:2]).upper() or "?"
        self.avatar.configure(text=initials)
        self.user_name_var.set(name)
        from .people import role_label

        self.user_role_var.set(role_label(user.get("role", "")))
        if self.on_sign_out is None:
            self.user_combo["values"] = [self._user_label(u) for u in self.users()]
            self.user_var.set(self._user_label(user))
        self.settings["last_user_id"] = user.get("user_id")
        self._update_nav_visibility()
        if self.current_page:
            self.show_page(self.current_page)
            for key, page in self.pages.items():
                if key != self.current_page and hasattr(page, "refresh"):
                    page.refresh()

    def enable_sign_in_mode(self, on_sign_out: Callable[[], None]) -> None:
        """Switch the header from the profile dropdown to "Signed in as X · Sign out"."""
        self.on_sign_out = on_sign_out
        self.user_combo.pack_forget()
        self.header_subtitle.pack_forget()  # the sidebar already shows it; make room for the account buttons
        self.user_name_label.pack(anchor=tk.W, before=self.user_combo.master.winfo_children()[-1])
        self.sign_out_btn.pack(side=tk.RIGHT, padx=(12, 0))
        if self.accounts is not None:
            self.security_btn = ttk.Button(self.sign_out_btn.master, text="⛨  My account",
                                           style="Header.TButton", command=self.open_account_security)
            self.security_btn.pack(side=tk.RIGHT, padx=(12, 0))

    def open_account_security(self) -> None:
        from .security_gui import AccountSecurityDialog

        if self.current_user and self.accounts is not None:
            AccountSecurityDialog(self, self.accounts).wait_window()

    def _welcome(self, user: Dict[str, Any]) -> None:
        """After sign-in: when and where you last signed in, and any failed attempts since."""
        from .sessions import parse

        try:
            previous = parse(user.get("previous_sign_in"))
            if previous:
                self.toast(f"Welcome back. Last sign-in {previous:%a %d %b at %H:%M} on "
                           f"{user.get('previous_device') or 'another device'}.", "info")
            failed = int(user.get("failed_since_last") or 0)
            if failed:
                self.toast(f"{failed} failed sign-in attempt{'s' * (failed != 1)} on your account since your last "
                           "visit. If that wasn't you, open My account.", "warning")
            if (self.accounts is not None and user.get("role") == "Administrator"
                    and not user.get("totp_enabled")):
                self.toast("Tip: protect your administrator account with 2-step verification "
                           "(My account).", "info")
        except tk.TclError:
            pass

    def _change_password(self) -> None:
        from .admin_gui import ChangePasswordDialog

        if self.current_user and self.accounts is not None:
            dialog = ChangePasswordDialog(self.root, self.accounts, self.current_user)
            dialog.wait_window()
            if dialog.result is not None:
                self.toast("Password changed", "success")

    def acting_user(self) -> Optional[Dict[str, Any]]:
        """The current user, re-read from the database when signed in, so a role
        change or a disabled account takes effect immediately."""
        if self.current_user and self.accounts is not None:
            fresh = self.accounts.get_user(self.current_user["user_id"])
            if fresh is None or not fresh["is_active"]:
                return None
            return fresh
        return self.current_user

    def _sign_out(self) -> None:
        if self.on_sign_out:
            self.on_sign_out()

    # -- data helpers -------------------------------------------------------
    def query(self, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        """Parameterised read-only query."""
        return self.db.execute_readonly_sql(sql, params)

    def facilities(self) -> List[Dict[str, Any]]:
        """Rooms open for booking (administrators can close rooms)."""
        return self.query("SELECT * FROM facilities WHERE is_active = 1 ORDER BY room_code")

    @staticmethod
    def facility_label(f: Dict[str, Any]) -> str:
        return f"{f['facility_id']}: {f['room_code']} - {f['facility_name']}"

    def classes_on(self, day: datetime.date) -> Dict[Tuple[int, str], Dict[str, Any]]:
        """Blackboard class meetings on ``day``, keyed by (facility_id, slot)."""
        return self.academics.classes_on(day)

    def term_note(self, day: datetime.date) -> str:
        from .academics import describe_day

        return describe_day(self.academics.term_for_date(day), day)

    def time_slots(self) -> List[str]:
        getter = getattr(self.db, "get_time_slots", None)
        if callable(getter):
            try:
                slots = list(getter())
                if slots:
                    return slots
            except Exception:
                pass
        return list(TIME_SLOTS)

    def cancel_booking(self, booking_id: int) -> bool:
        user = self.acting_user()
        if not user:
            return False
        if not messagebox.askyesno("Cancel booking", f"Cancel booking #{booking_id}?", parent=self.root):
            return False
        ok, msg = self.db.cancel_booking(booking_id, user["user_id"], user["role"])
        self.refresh_all()
        if ok:
            self.toast(msg, "success")
        else:
            messagebox.showwarning("Cannot cancel", msg, parent=self.root)
        return ok

    # -- misc ---------------------------------------------------------------
    def toast(self, message: str, kind: str = "success") -> None:
        Toast(self, message, kind)

    def _bind_keys(self) -> None:
        mod = "Command" if sys.platform == "darwin" else "Control"
        self.root.bind_all(f"<{mod}-d>", lambda _e: self.toggle_theme())
        self.root.bind_all("<F5>", lambda _e: self.refresh_all())
        keys = list(self.pages.keys())
        for i, key in enumerate(keys[:9], start=1):
            self.root.bind_all(f"<{mod}-Key-{i}>", lambda _e, k=key: self.show_page(k))

    def _tick(self) -> None:
        self.clock_var.set(datetime.datetime.now().strftime("%a %d %b %Y   %H:%M"))
        self.root.after(15000, self._tick)

    def close(self) -> None:
        if self.session_guard is not None:
            self.session_guard.stop()
        try:
            self.settings["geometry"] = self.root.geometry()
        except tk.TclError:
            pass
        save_settings(self.settings)
        # Drop pending timers (clock, toasts) so nothing fires after the window is gone,
        # e.g. when signing out returns to the sign-in screen.
        try:
            for after_id in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                self.root.after_cancel(after_id)
        except tk.TclError:
            pass
        self.root.destroy()


def _enable_hidpi() -> None:
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:
            pass


def launch_desktop_gui(db_path: Optional[str] = None) -> None:
    """Open the desktop application (blocks until it is closed).

    Shows first-run setup or the sign-in screen first, and comes back to the
    sign-in screen when the user signs out.
    """
    from .accounts import AccountService
    from .admin_gui import run_sign_in

    _enable_hidpi()
    # A real install starts empty: the first-run screen offers the sample data.
    db = ResourceDatabase(db_path or default_db_path(), seed_demo=False)
    # Sample installs made by an earlier version get the campus population too.
    from .population import upgrade_sample_install

    upgrade_sample_install(db)
    from .learning_seed import upgrade_learning

    upgrade_learning(db)
    accounts = AccountService(db)
    settings = load_settings()
    notice = ""
    while True:
        root = tk.Tk()
        user = run_sign_in(root, db, accounts, PALETTES.get(settings.get("theme", "light"), LIGHT), notice)
        notice = ""
        if user is None:
            root.destroy()
            return
        session = accounts.security.start_session(user, used_2fa=bool(user.get("used_2fa")))
        state: Dict[str, Any] = {"signed_out": False, "notice": ""}

        def sign_out(st: Dict[str, Any] = state, sess: Dict[str, Any] = session) -> None:
            st["signed_out"] = True
            accounts.security.end_session(sess["token"], "SIGN_OUT")
            app.close()

        def session_ended(_event: str, message: str, st: Dict[str, Any] = state) -> None:
            # Idle timeout, or ended by an administrator / account disabled (already recorded).
            st["signed_out"] = True
            st["notice"] = message
            app.close()

        app = ResourceOptimizerApp(root, db, settings=settings, accounts=accounts, user=user, on_sign_out=sign_out,
                                   session=session, on_session_end=session_ended)
        try:
            root.mainloop()
        finally:
            if not state["signed_out"]:
                accounts.security.end_session(session["token"], "APP_CLOSED")
        if not state["signed_out"]:
            return
        notice = state["notice"]
