"""Campus Map page: an in-app wayfinding map of the CCSIT building.

Laid out like the IAU CCSIT wayfinding web map (https://wayfinding-map.com/map):
a side panel with search, nearest places and step-by-step directions, and a
map with zoom, pan, re-centre and a floor switcher for floors 1 to 3. Floor
plans and routing live in :mod:`app.campus_plan`.

Bookable rooms from the database are drawn on the plan by their room code
(see ``campus_plan.place_facilities``) and can be booked from the map.

The web map is still one click away ("Open web map"); its address can be
changed with the ``SURO_MAP_URL`` environment variable or the ``map_url`` key
in the settings file.
"""

from __future__ import annotations

import os
import webbrowser
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union

import tkinter as tk
from tkinter import ttk

from . import campus_plan as cp
from .gui import ICONS, Page

if TYPE_CHECKING:  # pragma: no cover
    from .gui import ResourceOptimizerApp

DEFAULT_MAP_URL = "https://wayfinding-map.com/map"
MAP_ICON = "⌖"  # ⌖

# Map colours, per app theme.
MAP_COLOURS = {
    "dark": {
        "bg": "#060B17", "floor": "#1B2A4A", "room": "#0E1729", "outline": "#3B5785",
        "wc": "#134E4A", "service": "#6B5536", "hall": "#5B4A7A", "void": "#0A1222", "food": "#7C4A1E",
        "cafe": "#7C4A1E", "prayer": "#4C3F6B", "restricted": "#060B17", "restricted_outline": "#33476B",
        "bookable": "#1D4ED8", "bookable_text": "#DBEAFE", "label": "#94A3B8", "hover": "#2B4C86",
        "selected": "#38BDF8", "route": "#38BDF8", "text": "#E2E8F0", "room_text": "#8FA6CC",
    },
    "light": {
        "bg": "#E9EEF6", "floor": "#D3DDEC", "room": "#FFFFFF", "outline": "#8DA2C3",
        "wc": "#CCFBF1", "service": "#E9D8B8", "hall": "#E3D8F5", "void": "#C5D0E2", "food": "#FED7AA",
        "cafe": "#FED7AA", "prayer": "#E0E7FF", "restricted": "#E9EEF6", "restricted_outline": "#A9B8CF",
        "bookable": "#BFDBFE", "bookable_text": "#1E3A8A", "label": "#475569", "hover": "#DBEAFE",
        "selected": "#2563EB", "route": "#2563EB", "text": "#0F172A", "room_text": "#475569",
    },
}

# Badge colours and glyphs for points of interest (glyphs stay in the BMP for Tk 8.6).
BADGES = {
    "stairs": ("#22C55E", "⇗"),
    "elevator": ("#C084FC", "⇅"),
    "wc": ("#2DD4BF", "WC"),
    "entrance": ("#10B981", "➜"),
    "food": ("#FB923C", "Ψ"),
    "cafe": ("#FBBF24", "☕"),
    "prayer": ("#F472B6", "☪"),
}

Target = Union[cp.Room, cp.Poi]


def map_url(settings: Optional[Dict[str, Any]] = None) -> str:
    """The configured web map address (env var, then settings, then default)."""
    url = os.environ.get("SURO_MAP_URL") or (settings or {}).get("map_url") or DEFAULT_MAP_URL
    return str(url).strip()


def open_map(app: "ResourceOptimizerApp", room_code: Optional[str] = None) -> bool:
    """Open the web map in the browser; with ``room_code``, copy it for the map's search."""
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
        app.toast(f"Web map opened. {room_code} is on your clipboard: paste it into the map's search.", "info")
    return opened


# -----------------------------------------------------------------------------
# Map canvas
# -----------------------------------------------------------------------------

class FloorPlanCanvas(tk.Canvas):
    """Zoomable, pannable floor plan with hover, selection and route drawing."""

    MIN_SCALE, MAX_SCALE = 0.25, 4.0
    ROOM_LABEL_SCALE = 1.05   # room numbers appear once zoomed in this far

    def __init__(self, master: tk.Misc, page: "CampusMapPage"):
        super().__init__(master, highlightthickness=0, bd=0)
        self.page = page
        self.floor = 1
        self.scale_ = 0.5
        self.ox = self.oy = 0.0
        self._fitted = False
        self.hover: Optional[str] = None
        self.selected: Optional[str] = None
        self.route: Optional[cp.Route] = None
        self._drag: Optional[Tuple[int, int, float, float]] = None
        self._moved = False
        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self._set_hover(None))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda e: self.zoom(1.15, e.x, e.y))
        self.bind("<Button-5>", lambda e: self.zoom(1 / 1.15, e.x, e.y))

    # transform --------------------------------------------------------------
    def to_screen(self, p: cp.Point) -> Tuple[float, float]:
        return p[0] * self.scale_ + self.ox, p[1] * self.scale_ + self.oy

    def to_model(self, x: float, y: float) -> cp.Point:
        return (x - self.ox) / self.scale_, (y - self.oy) / self.scale_

    def _flat(self, pts: List[cp.Point]) -> List[float]:
        out: List[float] = []
        for p in pts:
            out.extend(self.to_screen(p))
        return out

    def fit(self) -> None:
        w, h = max(self.winfo_width(), 300), max(self.winfo_height(), 300)
        x0, y0, x1, y1 = cp.bounds(self.page.floors[1])
        x0, x1 = x0 - 120, x1 + 120   # room for the wing labels
        y0, y1 = y0 - 110, y1 + 30
        self.scale_ = min(w / (x1 - x0), h / (y1 - y0))
        self.ox = w / 2 - (x0 + x1) / 2 * self.scale_
        self.oy = h / 2 - (y0 + y1) / 2 * self.scale_
        self.redraw()

    def zoom(self, factor: float, x: Optional[float] = None, y: Optional[float] = None) -> None:
        if x is None or y is None:
            x, y = self.winfo_width() / 2, self.winfo_height() / 2
        new = min(self.MAX_SCALE, max(self.MIN_SCALE, self.scale_ * factor))
        factor = new / self.scale_
        self.ox = x - (x - self.ox) * factor
        self.oy = y - (y - self.oy) * factor
        self.scale_ = new
        self.redraw()

    def center_on(self, p: cp.Point, min_scale: float = 0.0) -> None:
        if min_scale and self.scale_ < min_scale:
            self.scale_ = min(self.MAX_SCALE, min_scale)
        w, h = max(self.winfo_width(), 300), max(self.winfo_height(), 300)
        self.ox = w / 2 - p[0] * self.scale_
        self.oy = h / 2 - p[1] * self.scale_
        self.redraw()

    # drawing ----------------------------------------------------------------
    def colours(self) -> Dict[str, str]:
        return MAP_COLOURS[self.page.app.palette["name"]]

    def redraw(self) -> None:
        c, f = self.colours(), self.page.app.fonts
        self.delete("all")
        self.configure(bg=c["bg"])
        fl = self.page.floors[self.floor]
        s = self.scale_
        for poly in fl.outlines:
            self.create_polygon(self._flat(poly), fill=c["floor"], outline=c["outline"], width=1)
        for room in fl.rooms:
            self._draw_room(room, c)
        if self.route and self.floor in self.route.paths:
            pts = self._flat(self.route.paths[self.floor])
            self.create_line(pts, fill=c["bg"], width=max(4, 9 * s), capstyle=tk.ROUND, joinstyle=tk.ROUND)
            self.create_line(pts, fill=c["route"], width=max(3, 6 * s), capstyle=tk.ROUND, joinstyle=tk.ROUND)
            r = max(5, 9 * s)
            x, y = pts[0], pts[1]
            self.create_oval(x - r, y - r, x + r, y + r, fill=c["route"], outline=c["bg"], width=2)
            x, y = pts[-2], pts[-1]
            self.create_oval(x - r, y - r, x + r, y + r, fill=c["bg"], outline=c["route"], width=3)
        badge = max(10.0, min(22.0, 26 * s))
        for poi in fl.pois:
            self._draw_badge(poi, badge, c, f)
        for text, pos, angle in fl.labels:
            x, y = self.to_screen(pos)
            restricted = text == "Restricted Access"
            size = max(8, int(f["body"][1] * (0.95 if restricted else 1.15)))
            self.create_text(x, y, text=text if restricted else " ".join(text), angle=angle,
                             font=(f["small"][0], size), fill=c["label"])

    def _draw_room(self, room: cp.Room, c: Dict[str, str]) -> None:
        kind = room.kind
        fill = c.get(kind, c["room"])
        outline = c["restricted_outline"] if kind == "restricted" else c["outline"]
        if room.code:
            fill = c["bookable"]
        if room.rid == self.hover and kind not in ("void", "restricted"):
            fill = c["hover"]
        width = 1
        if room.rid == self.selected:
            outline, width = c["selected"], 3
        tags = ("room", "r:" + room.rid)
        item = self.create_polygon(self._flat(room.poly), fill=fill, outline=outline, width=width, tags=tags)
        if kind == "void":
            self.itemconfigure(item, stipple="gray25", fill=c["outline"])
        f = self.page.app.fonts
        x, y = self.to_screen(room.center)
        if kind == "hall" and self.scale_ >= 0.9 and room.name:
            self.create_text(x, y, text=room.name, fill=c["text"], font=f["small"], tags=tags)
        elif room.code and self.scale_ >= 0.45:
            self.create_text(x, y, text=room.number, fill=c["bookable_text"], font=f["small_bold"], tags=tags)
        elif room.number and self.scale_ >= self.ROOM_LABEL_SCALE:
            size = max(7, min(f["small"][1], int(7 * self.scale_)))
            self.create_text(x, y, text=room.number, fill=c["room_text"], font=(f["small"][0], size), tags=tags)

    def _draw_badge(self, poi: cp.Poi, size: float, c: Dict[str, str], f: Dict[str, Any]) -> None:
        colour, glyph = BADGES.get(poi.kind, ("#94A3B8", "•"))
        x, y = self.to_screen(poi.pos)
        h = size / 2
        sel = poi.pid == self.selected
        tags = ("poi", "p:" + poi.pid)
        self.create_rectangle(x - h - 2, y - h - 2, x + h + 2, y + h + 2, fill=c["bg"],
                              outline=c["selected"] if sel else c["bg"], width=2, tags=tags)
        self.create_rectangle(x - h, y - h, x + h, y + h, fill=colour, outline=colour, tags=tags)
        fsize = max(6, int(size * (0.42 if len(glyph) > 1 else 0.6)))
        self.create_text(x, y, text=glyph, fill="#06121F", font=(f["small_bold"][0], fsize, "bold"), tags=tags)

    # interaction ------------------------------------------------------------
    def item_at(self, x: float, y: float) -> Optional[str]:
        """'p:<id>' for a place badge, 'r:<id>' for a room, else None."""
        best: Optional[str] = None
        for item in self.find_overlapping(x - 1, y - 1, x + 1, y + 1):
            for tag in self.gettags(item):
                if tag.startswith("p:"):
                    best = tag
                elif tag.startswith("r:") and (best is None or best.startswith("r:")):
                    best = tag
        return best

    def _on_configure(self, _e: Any) -> None:
        if not self._fitted and self.winfo_width() > 50:
            self._fitted = True
            self.fit()
        else:
            self.redraw()

    def _set_hover(self, ident: Optional[str]) -> None:
        if ident != self.hover:
            self.hover = ident
            self.configure(cursor="hand2" if ident else "")
            self.redraw()
            self.page.show_hover(ident)

    def _on_motion(self, e: tk.Event) -> None:
        if self._drag:
            return
        tag = self.item_at(e.x, e.y)
        if tag and tag.startswith("r:"):
            room = self.page.room_by_id(tag[2:])
            self._set_hover(tag[2:] if room and room.kind != "void" else None)
        else:
            self._set_hover(tag[2:] if tag else None)

    def _on_press(self, e: tk.Event) -> None:
        self._drag = (e.x, e.y, self.ox, self.oy)
        self._moved = False

    def _on_drag(self, e: tk.Event) -> None:
        if not self._drag:
            return
        x0, y0, ox, oy = self._drag
        if abs(e.x - x0) + abs(e.y - y0) > 4:
            self._moved = True
            self.configure(cursor="fleur")
        if self._moved:
            self.ox, self.oy = ox + e.x - x0, oy + e.y - y0
            self.redraw()

    def _on_release(self, e: tk.Event) -> None:
        moved, self._drag = self._moved, None
        self.configure(cursor="")
        if moved:
            return
        tag = self.item_at(e.x, e.y)
        if tag:
            self.page.select_id(tag[2:])

    def _on_wheel(self, e: tk.Event) -> None:
        self.zoom(1.15 if e.delta > 0 else 1 / 1.15, e.x, e.y)


# -----------------------------------------------------------------------------
# Page
# -----------------------------------------------------------------------------

class CampusMapPage(Page):
    """Wayfinding page: side panel (search, nearest, directions) + floor plan."""

    title = ""

    def __init__(self, master: tk.Misc, app: "ResourceOptimizerApp"):
        super().__init__(master, app)
        self.head.destroy()
        self.configure(padding=0)
        self.floors = cp.build_floors()
        self.step_free = tk.BooleanVar(master=app.root, value=False)
        self.search_var = tk.StringVar(master=app.root)
        self.target: Optional[Target] = None
        self._results: List[Tuple[str, Any]] = []
        self._themed: List[Tuple[tk.Widget, Dict[str, str]]] = []
        self._placeholder_on = False

        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_panel()
        self._build_map()
        app.on_theme_change(self.apply_theme)
        self.apply_theme()
        self.set_floor(1)

    # -- construction -------------------------------------------------------
    def _tw(self, widget: Any, **roles: str) -> Any:
        """Remember which palette colours a plain tk widget uses (re-applied on theme change)."""
        self._themed.append((widget, roles))
        return widget

    def _build_panel(self) -> None:
        f = self.app.fonts
        panel = self._tw(tk.Frame(self, width=370), bg="surface")
        panel.grid(row=0, column=0, sticky="ns")
        panel.pack_propagate(False)
        self.panel = panel

        head = self._tw(tk.Frame(panel), bg="surface")
        head.pack(fill=tk.X, padx=20, pady=(18, 4))
        self._tw(tk.Label(head, text=MAP_ICON, font=f["h2"]), bg="surface", fg="primary").pack(side=tk.LEFT, padx=(0, 10))
        titles = self._tw(tk.Frame(head), bg="surface")
        titles.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._tw(tk.Label(titles, text="CCSIT Directory", font=f["h3"], anchor="w"), bg="surface", fg="text").pack(fill=tk.X)
        self.floor_title = tk.StringVar(master=self.app.root)
        self._tw(tk.Label(titles, textvariable=self.floor_title, font=f["small"], anchor="w"),
                bg="surface", fg="muted").pack(fill=tk.X)

        search = ttk.Entry(panel, textvariable=self.search_var, style="Search.TEntry", font=f["body_lg"])
        search.pack(fill=tk.X, padx=20, pady=(12, 0))
        self.search_entry = search
        self._placeholder = "Search rooms, labs, places"
        search.bind("<FocusIn>", self._clear_placeholder)
        search.bind("<FocusOut>", lambda _e: self._show_placeholder())
        search.bind("<Return>", lambda _e: self._choose_result(0))
        self.search_var.trace_add("write", lambda *_: self._on_search())

        # results list (shown while searching)
        self.results_frame = self._tw(tk.Frame(panel), bg="surface")
        self.results = self._tw(tk.Listbox(self.results_frame, activestyle="none", bd=0, highlightthickness=0,
                                          font=f["body"], height=14),
                               bg="surface", fg="text", selectbackground="primary_soft", selectforeground="text")
        self.results.pack(fill=tk.BOTH, expand=True)
        self.results.bind("<<ListboxSelect>>", lambda _e: self._choose_result(None))

        # idle content: nearest, selection, directions
        self.idle = self._tw(tk.Frame(panel), bg="surface")
        self.idle.pack(fill=tk.BOTH, expand=True)
        self._caption(self.idle, "NEAREST", "from the main entrance")
        chips = self._tw(tk.Frame(self.idle), bg="surface")
        chips.pack(fill=tk.X, padx=20)
        self.chip_buttons: Dict[str, ttk.Button] = {}
        for i, (kind, title) in enumerate((("wc", "Restrooms"), ("prayer", "Prayer room"), ("food", "Food"), ("cafe", "Cafe"))):
            item = cp.nearest(self.floors, kind)
            meters = f"  ·  {item[1]:.0f} m" if item else ""
            b = ttk.Button(chips, text=f"{title}{meters}", style="Chip.TButton",
                           command=lambda k=kind: self.go_nearest(k))
            b.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, 6), pady=(0, 6))
            chips.columnconfigure(i % 2, weight=1, uniform="chip")
            self.chip_buttons[kind] = b

        self._caption(self.idle, "SELECTED", "")
        self.sel_card = ttk.Frame(self.idle, style="Card.TFrame", padding=14)
        self.sel_card.pack(fill=tk.X, padx=20)
        self.sel_title = tk.StringVar(master=self.app.root)
        self.sel_sub = tk.StringVar(master=self.app.root)
        ttk.Label(self.sel_card, textvariable=self.sel_title, style="CardTitle.TLabel").pack(anchor=tk.W)
        ttk.Label(self.sel_card, textvariable=self.sel_sub, style="CardMuted.TLabel", wraplength=290,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(2, 0))
        self.sel_actions = ttk.Frame(self.sel_card, style="CardBody.TFrame")
        self.sel_actions.pack(anchor=tk.W, pady=(8, 0))
        self.book_btn = ttk.Button(self.sel_actions, text="Book this room", style="Accent.TButton", command=self.book_target)
        self.web_btn = ttk.Button(self.sel_actions, text="Web map", style="Ghost.TButton",
                                  command=self.open_target_on_web)

        top = self._tw(tk.Frame(self.idle), bg="surface")
        top.pack(fill=tk.X, padx=20, pady=(16, 6))
        self._tw(tk.Label(top, text="DIRECTIONS", font=f["small_bold"]), bg="surface", fg="muted").pack(side=tk.LEFT)
        ttk.Checkbutton(top, text="Step-free", variable=self.step_free, style="Card.TCheckbutton",
                        command=self._reroute).pack(side=tk.RIGHT)
        self.dir_card = ttk.Frame(self.idle, style="Card.TFrame", padding=14)
        self.dir_card.pack(fill=tk.X, padx=20)
        self.dir_body = ttk.Frame(self.dir_card, style="CardBody.TFrame")
        self.dir_body.pack(fill=tk.BOTH, expand=True)

        foot = self._tw(tk.Frame(panel), bg="surface")
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=20, pady=14)
        ttk.Button(foot, text="Open web map " + ICONS["next"], style="Ghost.TButton",
                   command=lambda: open_map(self.app)).pack(side=tk.LEFT)
        ttk.Button(foot, text="Clear", style="Ghost.TButton", command=self.clear).pack(side=tk.RIGHT)
        self._render_selection()
        self._render_directions(None)
        self._show_placeholder()

    def _caption(self, parent: tk.Misc, title: str, sub: str) -> None:
        f = self.app.fonts
        row = self._tw(tk.Frame(parent), bg="surface")
        row.pack(fill=tk.X, padx=20, pady=(16, 6))
        self._tw(tk.Label(row, text=title, font=f["small_bold"]), bg="surface", fg="muted").pack(side=tk.LEFT)
        if sub:
            self._tw(tk.Label(row, text="  " + sub, font=f["small"]), bg="surface", fg="muted").pack(side=tk.LEFT)

    def _build_map(self) -> None:
        holder = tk.Frame(self)
        holder.grid(row=0, column=1, sticky="nsew")
        self.canvas = FloorPlanCanvas(holder, self)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._tw(tk.Frame(holder, width=1), bg="border").place(x=0, y=0, relheight=1)

        tools = ttk.Frame(holder, style="Card.TFrame", padding=4)
        tools.place(x=16, y=16)
        for text, cmd in (("+", lambda: self.canvas.zoom(1.25)), ("−", lambda: self.canvas.zoom(0.8)),
                          (MAP_ICON, self.recenter)):
            ttk.Button(tools, text=text, width=3, style="Ghost.TButton", command=cmd).pack(pady=1)

        floors = ttk.Frame(holder, style="Card.TFrame", padding=4)
        floors.place(relx=1.0, x=-16, y=16, anchor="ne")
        self.floor_buttons: Dict[int, ttk.Button] = {}
        for n in sorted(cp.FLOORS, reverse=True):
            b = ttk.Button(floors, text=f"{n}", width=4, command=lambda k=n: self.set_floor(k))
            b.pack(pady=1)
            self.floor_buttons[n] = b

        self.hover_card = ttk.Frame(holder, style="Card.TFrame", padding=(12, 8))
        self.hover_var = tk.StringVar(master=self.app.root)
        ttk.Label(self.hover_card, textvariable=self.hover_var, style="Card.TLabel").pack()

        legend = ttk.Frame(holder, style="Card.TFrame", padding=(6, 6))
        legend.place(relx=1.0, rely=1.0, x=-16, y=-16, anchor="se")
        self._legend_swatches: List[Tuple[tk.Label, str]] = []
        for key, text in (("bookable", "Bookable room"), ("hall", "Hall"), ("service", "Service"), ("wc", "Restroom")):
            sw = tk.Label(legend, width=2, bd=0)
            sw.pack(side=tk.LEFT, padx=(8, 4))
            self._legend_swatches.append((sw, key))
            ttk.Label(legend, text=text, style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(0, 4))

    # -- theme ---------------------------------------------------------------
    def apply_theme(self) -> None:
        p = self.app.palette
        for widget, roles in self._themed:
            try:
                widget.configure(**{k: p[v] for k, v in roles.items()})
            except tk.TclError:
                pass
        colours = MAP_COLOURS[p["name"]]
        for sw, key in self._legend_swatches:
            sw.configure(bg=colours[key])
        self.search_entry.configure(foreground=p["muted"] if self._placeholder_on else p["text"])
        self._style_floor_buttons()
        self.canvas.redraw()

    def _style_floor_buttons(self) -> None:
        for n, b in self.floor_buttons.items():
            b.configure(style="SegActive.TButton" if n == self.canvas.floor else "Seg.TButton")

    # -- search --------------------------------------------------------------
    def _show_placeholder(self) -> None:
        if not self.search_var.get():
            self._placeholder_on = True
            self.search_entry.configure(foreground=self.app.palette["muted"])
            self.search_var.set(self._placeholder)

    def _clear_placeholder(self, _e: Any = None) -> None:
        if self._placeholder_on:
            self._placeholder_on = False
            self.search_var.set("")
            self.search_entry.configure(foreground=self.app.palette["text"])

    def query(self) -> str:
        return "" if self._placeholder_on else self.search_var.get()

    def set_query(self, text: str) -> None:
        self._clear_placeholder()
        self.search_var.set(text)

    def _on_search(self) -> None:
        text = self.query().strip()
        self._results = cp.search(self.floors, text) if text else []
        if not text:
            self.results_frame.pack_forget()
            if not self.idle.winfo_manager():
                self.idle.pack(fill=tk.BOTH, expand=True)
            return
        self.idle.pack_forget()
        if not self.results_frame.winfo_manager():
            self.results_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=(10, 0))
        self.results.delete(0, tk.END)
        for desc, _item in self._results:
            self.results.insert(tk.END, "  " + desc)
        if not self._results:
            self.results.insert(tk.END, "  No matches. Try a room code like LAB-A101.")

    def _choose_result(self, index: Optional[int]) -> None:
        if index is None:
            sel = self.results.curselection()
            if not sel:
                return
            index = sel[0]
        if not (0 <= index < len(self._results)):
            return
        item = self._results[index][1]
        self.search_var.set("")
        self.app.root.focus_set()
        self._show_placeholder()
        if isinstance(item, tuple) and item[0] == "wing":
            _tag, floor, wing = item
            self.set_floor(floor)
            s0, length, _w = cp.NORTH if wing == "n" else cp.DIAG
            self.canvas.center_on(cp.wing_point(wing, s0 + length / 2, 0), min_scale=0.8)
            return
        self.select(item)

    # -- selection & directions ------------------------------------------------
    def room_by_id(self, rid: str) -> Optional[cp.Room]:
        for fl in self.floors.values():
            for room in fl.rooms:
                if room.rid == rid:
                    return room
        return None

    def poi_by_id(self, pid: str) -> Optional[cp.Poi]:
        for fl in self.floors.values():
            for poi in fl.pois:
                if poi.pid == pid:
                    return poi
        return None

    def select_id(self, ident: str) -> None:
        item: Optional[Target] = self.poi_by_id(ident) or self.room_by_id(ident)
        if item is not None and not (isinstance(item, cp.Room) and item.kind == "void"):
            self.select(item, recenter=False)

    def select(self, item: Target, recenter: bool = True) -> None:
        self.target = item
        self.canvas.selected = item.pid if isinstance(item, cp.Poi) else item.rid
        if self.canvas.floor != item.floor:
            self.set_floor(item.floor)
        self._reroute()
        if recenter:
            pos = item.pos if isinstance(item, cp.Poi) else item.center
            self.canvas.center_on(pos, min_scale=0.9)
        self._render_selection()

    def select_room_code(self, code: str) -> bool:
        """Select a bookable room on the map by its code (used by other pages)."""
        cp.place_facilities(self.floors, self.app.facilities())
        for fl in self.floors.values():
            for room in fl.rooms:
                if room.code and room.code.lower() == code.lower():
                    self.select(room)
                    return True
        return False

    def _reroute(self) -> None:
        t = self.target
        if t is None or (isinstance(t, cp.Room) and t.kind == "restricted"):
            self.canvas.route = None
        elif isinstance(t, cp.Poi):
            self.canvas.route = cp.route_to_poi(self.floors, t, self.step_free.get())
        else:
            self.canvas.route = cp.route_to_room(self.floors, t, self.step_free.get())
        self._render_directions(self.canvas.route)
        self.canvas.redraw()

    def _render_selection(self) -> None:
        t = self.target
        for w in (self.book_btn, self.web_btn):
            w.pack_forget()
        if t is None:
            self.sel_title.set("Nothing selected")
            self.sel_sub.set("Click a room or place on the map, or search for it.")
            return
        if isinstance(t, cp.Poi):
            self.sel_title.set(t.label)
            self.sel_sub.set(cp.FLOOR_NAMES[t.floor])
            return
        wing = cp.wing_title(t.floor, t.wing)
        if t.code:
            fac = next((x for x in self.app.facilities() if x["facility_id"] == t.facility_id), None)
            self.sel_title.set(t.number or t.code)
            extra = f"\n{fac['capacity']} seats  ·  {fac['gpu_model']}" if fac else ""
            self.sel_sub.set(f"{t.facility_name}  ·  booked as {t.code}\n{wing}  ·  {cp.FLOOR_NAMES[t.floor]}{extra}")
            self.book_btn.pack(side=tk.LEFT)
            self.web_btn.pack(side=tk.LEFT, padx=(8, 0))
        else:
            self.sel_title.set(t.number or t.name or cp.kind_label(t.kind))
            kind = "Lab" if t.number.startswith(cp.LAB_PREFIX) else (t.name or cp.kind_label(t.kind))
            self.sel_sub.set(f"{kind}  ·  {wing}  ·  {cp.FLOOR_NAMES[t.floor]}")

    def _render_directions(self, route: Optional[cp.Route]) -> None:
        for child in self.dir_body.winfo_children():
            child.destroy()
        if route is None:
            ttk.Label(self.dir_body, text="Pick a destination to see step-by-step directions.",
                      style="CardMuted.TLabel", wraplength=290, justify=tk.LEFT).pack(anchor=tk.W)
            return
        minutes = max(1, round(route.meters / 70))
        ttk.Label(self.dir_body, text=f"{route.meters:.0f} m  ·  about {minutes} min walk",
                  style="CardTitleSmall.TLabel").pack(anchor=tk.W, pady=(0, 8))
        for i, step in enumerate(route.steps, start=1):
            row = ttk.Frame(self.dir_body, style="CardBody.TFrame")
            row.pack(fill=tk.X, pady=2)
            ttk.Label(row, text=str(i), style="CardCaption.TLabel", width=3).pack(side=tk.LEFT, anchor=tk.N)
            meters = f"  ({step.meters:.0f} m)" if step.meters >= 1 else ""
            ttk.Label(row, text=step.text + meters, style="Card.TLabel", wraplength=255,
                      justify=tk.LEFT).pack(side=tk.LEFT, anchor=tk.W)

    def describe(self, item: Target) -> str:
        if isinstance(item, cp.Poi):
            return f"{item.label}  ·  {cp.FLOOR_NAMES[item.floor]}"
        parts = [item.number or item.name or cp.kind_label(item.kind)]
        if item.code:
            parts.append(f"{item.code} {item.facility_name}")
        elif item.name and item.number:
            parts.append(item.name)
        elif item.kind != "room":
            parts.append(cp.kind_label(item.kind))
        parts.append(cp.wing_title(item.floor, item.wing))
        parts.append(cp.FLOOR_NAMES[item.floor])
        return "  ·  ".join(parts)

    def show_hover(self, ident: Optional[str]) -> None:
        item: Optional[Target] = (self.poi_by_id(ident) or self.room_by_id(ident)) if ident else None
        if item is None or (isinstance(item, cp.Room) and item.kind == "void"):
            self.hover_card.place_forget()
            return
        self.hover_var.set(self.describe(item))
        self.hover_card.place(x=16, rely=1.0, y=-16, anchor="sw")

    def go_nearest(self, kind: str) -> None:
        found = cp.nearest(self.floors, kind)
        if found:
            self.select(found[0])  # type: ignore[arg-type]

    def book_target(self) -> None:
        t = self.target
        if isinstance(t, cp.Room) and t.facility_id is not None:
            page = self.app.pages["timetable"]
            self.app.show_page("timetable")
            page.select_facility(t.facility_id)  # type: ignore[attr-defined]
            self.app.toast(f"{t.code} selected. Pick a free slot to book it.", "info")

    def open_target_on_web(self) -> None:
        t = self.target
        open_map(self.app, t.code if isinstance(t, cp.Room) else None)

    def clear(self) -> None:
        self.target = None
        self.canvas.selected = None
        self.canvas.route = None
        self._render_selection()
        self._render_directions(None)
        self.canvas.redraw()

    def set_floor(self, n: int) -> None:
        self.canvas.floor = n
        self.floor_title.set(cp.FLOOR_NAMES[n])
        self._style_floor_buttons()
        self.canvas.redraw()

    def recenter(self) -> None:
        self.canvas.fit()

    def refresh(self) -> None:
        cp.place_facilities(self.floors, self.app.facilities())
        if isinstance(self.target, cp.Room) and self.target.kind == "room" and self.target.code is None \
                and self.target.facility_id is None and self.book_btn.winfo_manager():
            self.clear()
        self._render_selection()
        self.canvas.redraw()
