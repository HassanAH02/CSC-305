"""Campus map page: a schematic of the CCSIT building plus links to the
interactive IAU CCSIT wayfinding map (https://wayfinding-map.com/map).

Tkinter cannot embed a web page, so the full interactive map (search,
turn-by-turn routes, floors 1-3) opens in the system browser. The page itself
draws a native overview of the building's wings that follows the app theme,
and lets you jump to any bookable room: its room code is copied to the
clipboard so it can be pasted into the map's search box.

The map address can be changed with the ``SURO_MAP_URL`` environment variable
or the ``map_url`` key in the settings file.
"""

from __future__ import annotations

import math
import os
import webbrowser
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import ttk
import tkinter.font as tkfont

from .gui import ICONS, Page, fill_tree, make_tree

if TYPE_CHECKING:  # pragma: no cover
    from .gui import ResourceOptimizerApp

DEFAULT_MAP_URL = "https://wayfinding-map.com/map"
MAP_ICON = "⌖"  # ⌖ position indicator

# Wings of the CCSIT building as laid out on the wayfinding map:
# (key, label, angle in degrees counter-clockwise from east, description)
WINGS: List[Tuple[str, str, float, str]] = [
    ("labs2", "Laboratories 2", 90, "North wing with computer laboratories."),
    ("labs1", "Laboratories 1", 145, "North-west wing with computer laboratories."),
    ("labs3", "Laboratories 3", 35, "North-east wing with computer laboratories."),
    ("admin_affairs", "Administrative Affairs", 215, "South-west wing with administrative offices."),
    ("college_admin", "College Administration", 325, "South-east wing with the dean's and college offices."),
]
FLOORS = (1, 2, 3)


def map_url(settings: Optional[Dict[str, Any]] = None) -> str:
    """The configured wayfinding map address (env var, then settings, then default)."""
    url = os.environ.get("SURO_MAP_URL") or (settings or {}).get("map_url") or DEFAULT_MAP_URL
    return str(url).strip()


def open_map(app: "ResourceOptimizerApp", room_code: Optional[str] = None) -> bool:
    """Open the interactive map in the browser. With ``room_code``, copy it to the
    clipboard first so it can be pasted into the map's search box."""
    if room_code:
        try:
            app.root.clipboard_clear()
            app.root.clipboard_append(room_code)
        except tk.TclError:
            pass
    try:
        opened = webbrowser.open(map_url(app.settings), new=2)
    except webbrowser.Error:
        opened = False
    if not opened:
        app.toast("Couldn't open a browser. The map link is " + map_url(app.settings), "error")
    elif room_code:
        app.toast(f"Map opened. {room_code} is on your clipboard: paste it into the map's search.", "info")
    else:
        app.toast("Interactive campus map opened in your browser.", "info")
    return opened


class BuildingCanvas(tk.Canvas):
    """Native, theme-aware overview of the CCSIT building's wings."""

    def __init__(self, master: tk.Misc, page: "CampusMapPage"):
        super().__init__(master, highlightthickness=0, bd=0, height=420)
        self.page = page
        self.hover: Optional[str] = None
        self.selected: Optional[str] = None
        self.bind("<Configure>", lambda _e: self.redraw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self._set_hover(None))
        self.bind("<Button-1>", self._on_click)

    # geometry -------------------------------------------------------------
    def _wing_polygon(self, cx: float, cy: float, angle: float, inner: float, length: float, half_w: float) -> List[float]:
        a = math.radians(angle)
        dx, dy = math.cos(a), -math.sin(a)
        nx, ny = -dy, dx
        pts = []
        for along, side in ((inner, -half_w), (inner + length, -half_w), (inner + length, half_w), (inner, half_w)):
            pts += [cx + dx * along + nx * side, cy + dy * along + ny * side]
        return pts

    def _layout(self) -> Tuple[float, float, float]:
        w, h = max(self.winfo_width(), 200), max(self.winfo_height(), 200)
        return w / 2, h / 2 + 18, min(w, h) / 2

    def redraw(self) -> None:
        p, f = self.page.app.palette, self.page.app.fonts
        self.delete("all")
        self.configure(bg=p["surface"])
        cx, cy, r = self._layout()
        hub = r * 0.24
        length, half_w = r * 0.56, r * 0.13
        accent_soft = p["primary_soft"]
        for key, label, angle, _desc in WINGS:
            active = key in (self.hover, self.selected)
            fill = accent_soft if active else p["surface_alt"]
            outline = p["primary"] if active else p["border"]
            pts = self._wing_polygon(cx, cy, angle, hub * 0.6, length, half_w)
            self.create_polygon(pts, fill=fill, outline=outline, width=2 if active else 1, tags=("wing", key))
            # room grid lines along the wing for a floor-plan feel
            for i in range(1, 6):
                along = hub * 0.6 + length * i / 6
                a = math.radians(angle)
                dx, dy = math.cos(a), -math.sin(a)
                nx, ny = -dy, dx
                x0, y0 = cx + dx * along + nx * half_w, cy + dy * along + ny * half_w
                x1, y1 = cx + dx * along + nx * half_w * 0.35, cy + dy * along + ny * half_w * 0.35
                self.create_line(x0, y0, x1, y1, fill=outline, tags=("wing", key))
                x0, y0 = cx + dx * along - nx * half_w, cy + dy * along - ny * half_w
                x1, y1 = cx + dx * along - nx * half_w * 0.35, cy + dy * along - ny * half_w * 0.35
                self.create_line(x0, y0, x1, y1, fill=outline, tags=("wing", key))
            a = math.radians(angle)
            lx = cx + math.cos(a) * (hub * 0.6 + length + r * 0.2)
            ly = cy - math.sin(a) * (hub * 0.6 + length + r * 0.2)
            half_text = tkfont.Font(font=f["small_bold"]).measure(label.upper()) / 2 + 10
            lx = min(max(lx, half_text), max(self.winfo_width(), 200) - half_text)
            self.create_text(lx, ly, text=label.upper(), font=f["small_bold"],
                             fill=p["primary"] if active else p["muted"], tags=("wing", key))
        # central atrium
        self.create_oval(cx - hub, cy - hub, cx + hub, cy + hub, fill=p["surface"], outline=p["border"], width=2)
        self.create_text(cx, cy - 8, text="CCSIT", font=f["h3"], fill=p["text"])
        self.create_text(cx, cy + 12, text="Atrium", font=f["small"], fill=p["muted"])
        # legend
        self.create_text(14, 14, anchor="nw", text="Click a wing for details  ·  floors 1 to 3",
                         font=f["small"], fill=p["muted"])

    # interaction ----------------------------------------------------------
    def _wing_at(self, x: float, y: float) -> Optional[str]:
        items = [i for i in self.find_overlapping(x - 1, y - 1, x + 1, y + 1) if "wing" in self.gettags(i)]
        # prefer the wing shape itself over a neighbouring wing's label
        items.sort(key=lambda i: self.type(i) == "polygon")
        for item in reversed(items):
            return next((t for t in self.gettags(item) if t not in ("wing", "current")), None)
        return None

    def _set_hover(self, key: Optional[str]) -> None:
        if key != self.hover:
            self.hover = key
            self.configure(cursor="hand2" if key else "")
            self.redraw()

    def _on_motion(self, event: tk.Event) -> None:
        self._set_hover(self._wing_at(event.x, event.y))

    def _on_click(self, event: tk.Event) -> None:
        key = self._wing_at(event.x, event.y)
        if key:
            self.select(key)

    def select(self, key: Optional[str]) -> None:
        self.selected = key
        self.redraw()
        self.page.show_wing(key)


class CampusMapPage(Page):
    """Sidebar page: building overview, wing details and room finder."""

    title = "Campus Map"
    subtitle = "Find your way around the CCSIT building. The interactive map gives turn-by-turn directions on all three floors."

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        actions = ttk.Frame(self.head, style="Page.TFrame")
        actions.place(relx=1.0, rely=0.0, anchor="ne")
        ttk.Button(actions, text="Copy link", style="Ghost.TButton", command=self.copy_link).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(actions, text=MAP_ICON + "  Open interactive map", style="Accent.TButton",
                   command=lambda: open_map(app)).pack(side=tk.LEFT)

        body = ttk.Frame(self, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=7, uniform="map")
        body.columnconfigure(1, weight=5, uniform="map")
        body.rowconfigure(0, weight=1)

        map_card = ttk.Frame(body, style="Card.TFrame", padding=12)
        map_card.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.canvas = BuildingCanvas(map_card, self)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        side = ttk.Frame(body, style="Page.TFrame")
        side.grid(row=0, column=1, sticky="nsew")
        side.rowconfigure(1, weight=1)
        side.columnconfigure(0, weight=1)

        info = ttk.Frame(side, style="Card.TFrame", padding=18)
        info.grid(row=0, column=0, sticky="ew")
        self.wing_title = tk.StringVar()
        self.wing_desc = tk.StringVar()
        ttk.Label(info, text="SELECTED AREA", style="CardCaption.TLabel").pack(anchor=tk.W)
        ttk.Label(info, textvariable=self.wing_title, style="CardTitle.TLabel").pack(anchor=tk.W, pady=(4, 2))
        ttk.Label(info, textvariable=self.wing_desc, style="CardMuted.TLabel", wraplength=360,
                  justify=tk.LEFT).pack(anchor=tk.W)
        chips = ttk.Frame(info, style="CardBody.TFrame")
        chips.pack(anchor=tk.W, pady=(10, 0))
        ttk.Label(chips, text="Floors", style="Field.TLabel").pack(side=tk.LEFT, padx=(0, 8))
        for n in FLOORS:
            ttk.Label(chips, text=f" {n} ", style="CardTitleSmall.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(info, text="Get directions " + ICONS["next"], style="Ghost.TButton",
                   command=lambda: open_map(app)).pack(anchor=tk.W, pady=(12, 0))

        rooms = ttk.Frame(side, style="Card.TFrame", padding=18)
        rooms.grid(row=1, column=0, sticky="nsew", pady=(14, 0))
        top = ttk.Frame(rooms, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Find a bookable room", style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.find_btn = ttk.Button(top, text=MAP_ICON + "  Find on map", style="Ghost.TButton", command=self.find_selected)
        self.find_btn.pack(side=tk.RIGHT)
        self.search_var = tk.StringVar(master=app.root)
        self.search_var.trace_add("write", lambda *_: self.refresh())
        ttk.Label(rooms, text="Search by room code or name", style="Field.TLabel").pack(anchor=tk.W)
        ttk.Entry(rooms, textvariable=self.search_var).pack(fill=tk.X, pady=(2, 8), ipady=2)
        self.tree = make_tree(app, rooms, [("Room", 90), ("Name", 220), ("Building", 140)], height=8, stretch_col="Name")
        self.tree.bind("<Double-1>", lambda _e: self.find_selected())
        ttk.Label(rooms, text="Double-click a room: the map opens and the room code is copied so you can paste it "
                              "into the map's search.", style="CardMuted.TLabel", wraplength=360,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))

        app.on_theme_change(self.canvas.redraw)
        self.show_wing(None)

    # -- behaviour ----------------------------------------------------------
    def show_wing(self, key: Optional[str]) -> None:
        wing = next((w for w in WINGS if w[0] == key), None)
        if wing is None:
            self.wing_title.set("CCSIT Building")
            self.wing_desc.set("Five wings around a central atrium: three laboratory wings, Administrative Affairs "
                               "and College Administration. Click a wing on the plan to learn more.")
        else:
            self.wing_title.set(wing[1])
            self.wing_desc.set(wing[3] + " Open the interactive map for room-level detail and directions.")

    def refresh(self) -> None:
        needle = self.search_var.get().strip().lower()
        rows = [(f["room_code"], f["facility_name"], f.get("building", ""))
                for f in self.app.facilities()]
        if needle:
            rows = [r for r in rows if needle in " ".join(str(v) for v in r).lower()]
        fill_tree(self.tree, rows)
        self.canvas.redraw()

    def find_selected(self) -> Optional[str]:
        sel = self.tree.selection()
        if not sel:
            self.app.toast("Select a room first.", "info")
            return None
        code = str(self.tree.item(sel[0], "values")[0])
        open_map(self.app, code)
        return code

    def copy_link(self) -> None:
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(map_url(self.app.settings))
        self.app.toast("Map link copied to the clipboard.")
