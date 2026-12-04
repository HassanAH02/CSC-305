"""Campus map: floor plans as SVG, room search, nearest places and step-by-step directions."""

from __future__ import annotations

import html
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, request

from ... import campus_plan as cp
from ..core import NavItem, int_arg, login_required, register_nav, render, services, t

bp = Blueprint("campus", __name__)

POI_GLYPHS = {"stairs": "⇗", "elevator": "⇅", "wc": "WC", "entrance": "➜", "food": "Ψ", "cafe": "☕", "prayer": "☪"}
NEAREST = (("wc", "Restroom"), ("prayer", "Prayer room"), ("cafe", "Cafe"), ("food", "Food court"),
           ("elevator", "Elevator"), ("stairs", "Stairs"))


def _floors() -> Dict[int, cp.Floor]:
    floors = cp.build_floors()
    cp.place_facilities(floors, services().accounts.list_rooms(include_inactive=False))
    return floors


def _find(floors: Dict[int, cp.Floor], ident: str) -> Optional[Any]:
    for fl in floors.values():
        for r in fl.rooms:
            if r.rid == ident:
                return r
        for p in fl.pois:
            if p.pid == ident:
                return p
    return None


def _pts(points: List[Tuple[float, float]]) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in points)


def floor_svg(fl: cp.Floor, selected: Optional[Any], route: Optional[cp.Route], floor_no: int) -> str:
    x0, y0, x1, y1 = cp.bounds(fl)
    pad = 30
    out = [f'<svg class="floorplan" xmlns="http://www.w3.org/2000/svg" viewBox="{x0 - pad:.0f} {y0 - pad:.0f} '
           f'{x1 - x0 + 2 * pad:.0f} {y1 - y0 + 2 * pad:.0f}" role="img" aria-label="{html.escape(cp.FLOOR_NAMES[floor_no])}">']
    for poly in fl.outlines:
        out.append(f'<polygon class="fp-floor" points="{_pts(poly)}"/>')
    for r in fl.rooms:
        cls = ["fp-room", f"fp-{r.kind}"]
        if r.code:
            cls.append("fp-bookable")
        if selected is not None and getattr(selected, "rid", None) == r.rid:
            cls.append("fp-selected")
        title = html.escape(f"{r.label} {r.facility_name}".strip())
        link = r.code or r.number or r.name or r.kind in ("wc", "food", "cafe", "prayer")
        shape = f'<polygon class="{" ".join(cls)}" points="{_pts(r.poly)}"><title>{title}</title></polygon>'
        if link:
            shape = f'<a href="?floor={floor_no}&amp;sel={html.escape(r.rid)}">{shape}</a>'
        out.append(shape)
        text = r.code or r.number
        if text:
            cx, cy = r.center
            out.append(f'<text class="fp-label{" fp-code" if r.code else ""}" x="{cx:.1f}" y="{cy:.1f}">'
                       f'{html.escape(text)}</text>')
    for text, (x, y), angle in fl.labels:
        out.append(f'<text class="fp-wing" x="{x:.1f}" y="{y:.1f}" transform="rotate({-angle:.1f} {x:.1f} {y:.1f})">'
                   f'{html.escape(text)}</text>')
    if route and floor_no in route.paths:
        out.append(f'<polyline class="fp-route" points="{_pts(route.paths[floor_no])}"/>')
    for p in fl.pois:
        x, y = p.pos
        sel = " fp-selected" if selected is not None and getattr(selected, "pid", None) == p.pid else ""
        out.append(f'<a href="?floor={floor_no}&amp;sel={html.escape(p.pid)}"><g class="fp-poi fp-poi-{p.kind}{sel}">'
                   f'<circle cx="{x:.1f}" cy="{y:.1f}" r="11"/><text x="{x:.1f}" y="{y:.1f}">'
                   f'{html.escape(POI_GLYPHS.get(p.kind, "•"))}</text><title>{html.escape(p.label)}</title></g></a>')
    out.append("</svg>")
    return "".join(out)


@bp.get("/map")
@login_required
def index() -> Any:
    floors = _floors()
    floor_no = int_arg("floor", 1) or 1
    floor_no = floor_no if floor_no in cp.FLOORS else 1
    step_free = request.args.get("stepfree") == "1"
    selected = None
    sel = request.args.get("sel", "")
    room_code = request.args.get("room", "").strip().upper()
    if room_code:
        selected = next((r for fl in floors.values() for r in fl.rooms if (r.code or "").upper() == room_code), None)
    elif sel:
        selected = _find(floors, sel)
    near = request.args.get("near", "")
    if near:
        hit = cp.nearest(floors, near, floor_no)
        if hit:
            selected = hit[0]
    route = None
    if selected is not None:
        route = (cp.route_to_room(floors, selected, step_free) if isinstance(selected, cp.Room)
                 else cp.route_to_poi(floors, selected, step_free))
        floor_no = selected.floor if not request.args.get("floor") or room_code or near else floor_no
        sel = selected.rid if isinstance(selected, cp.Room) else selected.pid
    q = request.args.get("q", "").strip()
    results = []
    for desc, item in cp.search(floors, q) if q else []:
        if isinstance(item, (cp.Room, cp.Poi)):
            ident = item.rid if isinstance(item, cp.Room) else item.pid
            results.append({"label": desc, "floor": item.floor, "id": ident})
    details = None
    if isinstance(selected, cp.Room):
        details = {"title": selected.label, "subtitle": selected.facility_name or cp.kind_label(selected.kind),
                   "wing": cp.wing_title(selected.floor, selected.wing), "code": selected.code,
                   "facility_id": selected.facility_id}
    elif isinstance(selected, cp.Poi):
        details = {"title": selected.label, "subtitle": "", "wing": "", "code": None, "facility_id": None}
    return render("campus/map.html", title=t("Campus map"), floors=cp.FLOORS, floor_no=floor_no,
                  floor_names=cp.FLOOR_NAMES, svg=floor_svg(floors[floor_no], selected, route, floor_no),
                  selected=selected, details=details, route=route, step_free=step_free, q=q, results=results,
                  nearest=NEAREST, sel=sel)


def register(app: Any) -> None:
    app.register_blueprint(bp)
    register_nav(NavItem("map", "campus.index", "Campus map", "map", "Campus", order=12))
