"""Floor plans of the CCSIT building and a small wayfinding engine.

Pure Python (no Tkinter) so it can be tested headless. The plan is a
schematic drawn after the public IAU CCSIT wayfinding map
(https://wayfinding-map.com/map): an X-shaped building with four diagonal
wings, a north wing and a central atrium, on three floors. Room outlines are
illustrative; use the web map for exact room-level positions.

Coordinates are model units with the atrium centre at (0, 0) and y pointing
down (screen convention). ``METERS_PER_UNIT`` converts to metres.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Point = Tuple[float, float]

METERS_PER_UNIT = 0.1
FLOOR_NAMES = {1: "First Floor", 2: "Second Floor", 3: "Third Floor"}
FLOORS = (1, 2, 3)

S2 = math.sqrt(0.5)
DIRS: Dict[str, Point] = {
    "nw": (-S2, -S2),
    "ne": (S2, -S2),
    "sw": (-S2, S2),
    "se": (S2, S2),
    "n": (0.0, -1.0),
}

WING_NAMES: Dict[int, Dict[str, str]] = {
    1: {"nw": "Laboratories 1", "n": "Laboratories 2", "ne": "Laboratories 3",
        "sw": "Administrative Affairs", "se": "College Administration"},
    2: {"nw": "Computer Information Systems", "n": "Laboratories 4", "ne": "Computer Science",
        "sw": "Computer Engineering", "se": "Networks & Communications"},
    3: {"nw": "North-west Wing", "n": "North Wing", "ne": "North-east Wing",
        "sw": "South-west Wing", "se": "South-east Wing"},
}
RESTRICTED = {(3, "nw"), (3, "ne"), (3, "sw"), (3, "se")}

# Wing geometry: start distance from the centre, length, width.
DIAG = (235.0, 540.0, 150.0)
NORTH = (215.0, 320.0, 150.0)
CORRIDOR = 13.0           # half-width of the wing corridors
ATRIUM_R = 210.0          # atrium octagon "radius"

# Bookable rooms (from the database) are placed by their room code:
# LETTER + FLOOR DIGIT + NUMBER, e.g. LAB-A101 -> wing A on floor 1.
CODE_WINGS = {"A": "nw", "B": "ne", "C": "sw", "D": "se", "E": "n"}

POI_LABELS = {
    "wc": "Restroom", "stairs": "Stairs", "elevator": "Elevator", "entrance": "Entrance",
    "food": "Food court", "cafe": "Cafe", "prayer": "Prayer room",
}


@dataclass
class Room:
    rid: str
    floor: int
    wing: str              # wing key or "atrium"
    kind: str              # room, wc, service, hall, void, food, cafe, prayer, restricted
    poly: List[Point]
    door: Point            # point on the corridor in front of the room
    name: str = ""
    code: Optional[str] = None          # bookable room code (LAB-A101), when placed
    facility_id: Optional[int] = None
    facility_name: str = ""
    number: str = ""                    # map room number, e.g. LA105 (lab) or G212

    @property
    def center(self) -> Point:
        xs, ys = zip(*self.poly)
        return (sum(xs) / len(xs), sum(ys) / len(ys))

    @property
    def label(self) -> str:
        if self.number and self.code:
            return f"{self.number} ({self.code})"
        return self.number or self.name or kind_label(self.kind)


@dataclass
class Poi:
    pid: str
    floor: int
    kind: str
    pos: Point
    name: str = ""

    @property
    def label(self) -> str:
        return self.name or POI_LABELS.get(self.kind, self.kind.title())


@dataclass
class Floor:
    number: int
    outlines: List[List[Point]] = field(default_factory=list)     # walkable floor (corridors, atrium)
    rooms: List[Room] = field(default_factory=list)
    pois: List[Poi] = field(default_factory=list)
    labels: List[Tuple[str, Point, float]] = field(default_factory=list)  # text, pos, angle (deg, ccw)


def kind_label(kind: str) -> str:
    return {"room": "Room", "wc": "Restroom", "service": "Service room", "hall": "Hall",
            "void": "Open to below", "food": "Food court", "cafe": "Cafe", "prayer": "Prayer room",
            "restricted": "Restricted area"}.get(kind, kind.title())


# -----------------------------------------------------------------------------
# Geometry helpers
# -----------------------------------------------------------------------------

def wing_point(wing: str, u: float, v: float) -> Point:
    dx, dy = DIRS[wing]
    nx, ny = -dy, dx
    return (dx * u + nx * v, dy * u + ny * v)


def wing_rect(wing: str, u0: float, u1: float, v0: float, v1: float) -> List[Point]:
    return [wing_point(wing, u0, v0), wing_point(wing, u1, v0), wing_point(wing, u1, v1), wing_point(wing, u0, v1)]


def octagon(cx: float, cy: float, rx: float, ry: float, cut: float = 0.42) -> List[Point]:
    return [(cx - rx * cut, cy - ry), (cx + rx * cut, cy - ry), (cx + rx, cy - ry * cut), (cx + rx, cy + ry * cut),
            (cx + rx * cut, cy + ry), (cx - rx * cut, cy + ry), (cx - rx, cy + ry * cut), (cx - rx, cy - ry * cut)]


def rect(x0: float, y0: float, x1: float, y1: float) -> List[Point]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def polyline_length(points: Sequence[Point]) -> float:
    return sum(dist(points[i], points[i + 1]) for i in range(len(points) - 1))


def point_in_poly(p: Point, poly: Sequence[Point]) -> bool:
    x, y = p
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi:
            inside = not inside
        j = i
    return inside


# Room widths along each wing, cycled. Different per wing so wings don't look cloned.
PATTERNS = {
    "nw": [46, 34, 34, 70, 34, 52, 34, 34, 64, 40],
    "ne": [52, 34, 64, 34, 34, 46, 70, 34, 40, 34],
    "sw": [40, 64, 34, 34, 52, 34, 70, 34, 46, 34],
    "se": [34, 46, 34, 70, 40, 34, 64, 34, 34, 52],
    "n": [44, 36, 60, 36, 44, 52, 36],
}
SPLIT_EVERY = 3            # every third narrow cell is split into two small offices


def _diag_wing(fl: Floor, wing: str, n_service: Iterable[int] = ()) -> None:
    s0, length, width = DIAG
    half = width / 2
    restricted = (fl.number, wing) in RESTRICTED
    open_len = 150.0 if restricted else length
    # walkable corridor and stair tower at the far end
    fl.outlines.append(wing_rect(wing, s0 - 40, s0 + open_len, -CORRIDOR, CORRIDOR))
    end = s0 + length
    if restricted:
        fl.rooms.append(Room(f"{fl.number}-{wing}-restricted", fl.number, wing, "restricted",
                             wing_rect(wing, s0 + open_len, end, -half - 45, half + 45),
                             wing_point(wing, s0 + open_len, 0), name="Restricted Access"))
    else:
        fl.outlines.append(wing_rect(wing, end, end + 45, -16, 16))
        fl.pois.append(Poi(f"{fl.number}-{wing}-stairs", fl.number, "stairs", wing_point(wing, end + 52, 0)))
    pattern = PATTERNS[wing]
    service = set(n_service)
    for side, sgn in (("L", -1), ("R", 1)):
        u, i, k = s0, 0, 0
        stop = s0 + open_len
        while u < stop - 20:
            w = min(pattern[(i + (0 if side == "L" else 4)) % len(pattern)], stop - u)
            v0, v1 = sgn * CORRIDOR, sgn * half
            door = wing_point(wing, u + w / 2, 0)
            if i == 1 and side == ("L" if wing in ("nw", "sw") else "R"):
                kind = "wc"
            elif (i + (0 if side == "L" else 1)) in service:
                kind = "service"
            else:
                kind = "room"
            if kind == "room" and w <= 36 and i % SPLIT_EVERY == 0:
                mid = sgn * (CORRIDOR + (half - CORRIDOR) * 0.5)
                for j, (a, b) in enumerate(((v0, mid), (mid, v1))):
                    fl.rooms.append(Room(f"{fl.number}-{wing}-{side}{k}", fl.number, wing, "room",
                                         wing_rect(wing, u, u + w, a, b), door))
                    k += 1
            else:
                fl.rooms.append(Room(f"{fl.number}-{wing}-{side}{k}", fl.number, wing, kind,
                                     wing_rect(wing, u, u + w, v0, v1), door))
                k += 1
            u += w
            i += 1
        if not restricted:
            # outer annex blocks: large labs jutting out of the wing
            for a0, a1 in ((s0 + 150, s0 + 260), (s0 + 340, s0 + 470)):
                lo, hi = (sgn * half, sgn * (half + 62))
                fl.rooms.append(Room(f"{fl.number}-{wing}-{side}{k}", fl.number, wing, "room",
                                     wing_rect(wing, a0, a1, lo, hi), wing_point(wing, (a0 + a1) / 2, 0)))
                k += 1
    if not restricted:
        name = WING_NAMES[fl.number][wing]
        su, sv = s0 + length * 0.55, half + 150
        sign = 1 if wing in ("ne", "sw") else -1
        pos = wing_point(wing, su, sv * sign)
        angle = 45 if wing in ("ne", "sw") else -45
        fl.labels.append((name.upper(), pos, angle))
    else:
        fl.labels.append(("Restricted Access", wing_point(wing, s0 + length * 0.62, 0), 0))


def _north_wing(fl: Floor) -> None:
    s0, length, width = NORTH
    half = width / 2
    fl.outlines.append(wing_rect("n", s0 - 40, s0 + length, -CORRIDOR, CORRIDOR))
    end = s0 + length
    fl.outlines.append(wing_rect("n", end, end + 40, -16, 16))
    fl.pois.append(Poi(f"{fl.number}-n-stairs", fl.number, "stairs", wing_point("n", end + 48, 0)))
    pattern = PATTERNS["n"]
    for side, sgn in (("L", -1), ("R", 1)):
        u, i, k = s0, 0, 0
        while u < end - 10:
            w = min(pattern[(i + (0 if side == "L" else 3)) % len(pattern)], end - u)
            depth = half if i % 2 == 0 else half * 0.7
            fl.rooms.append(Room(f"{fl.number}-n-{side}{k}", fl.number, "n", "room",
                                 wing_rect("n", u, u + w, sgn * CORRIDOR, sgn * depth), wing_point("n", u + w / 2, 0)))
            u += w
            i += 1
            k += 1
    fl.labels.append((WING_NAMES[fl.number]["n"].upper(), wing_point("n", end + 105, 0), 0))


def _atrium(fl: Floor) -> None:
    r = ATRIUM_R
    fl.outlines.append(octagon(0, 0, r * 1.05, r, cut=0.55))
    n = fl.number
    # vertical circulation shared by every floor
    fl.pois += [
        Poi(f"{n}-elev-w", n, "elevator", (-r * 0.78, -r * 0.2), "Elevator (west)"),
        Poi(f"{n}-elev-c", n, "elevator", (0, -r * 0.62), "Elevator (centre)"),
        Poi(f"{n}-elev-e", n, "elevator", (r * 0.78, -r * 0.2), "Elevator (east)"),
        Poi(f"{n}-stairs-w", n, "stairs", (-r * 0.78, r * 0.3), "Main stairs (west)"),
        Poi(f"{n}-stairs-e", n, "stairs", (r * 0.78, r * 0.3), "Main stairs (east)"),
    ]
    if n == 1:
        fl.rooms.append(Room("1-hall", 1, "atrium", "hall", rect(-70, -r * 0.95, 70, -r * 0.5),
                             (0, -r * 0.45), name="Main hall"))
        fl.rooms.append(Room("1-food", 1, "atrium", "food",
                             [(-r * 1.05 * 0.55, -r), (-r * 0.25, -r), (-r * 0.25, -r * 0.72), (-r * 0.75, -r * 0.72)],
                             (-r * 0.45, -r * 0.6), name="Food court"))
        fl.rooms.append(Room("1-prayer", 1, "atrium", "prayer", rect(r * 0.25, -r, r * 0.55, -r * 0.72),
                             (r * 0.4, -r * 0.6), name="Prayer room"))
        fl.pois += [
            Poi("1-entrance-s", 1, "entrance", (0, r + 22), "Main entrance"),
            Poi("1-entrance-w", 1, "entrance", (-r * 1.05 - 18, 0), "West entrance"),
            Poi("1-entrance-e", 1, "entrance", (r * 1.05 + 18, 0), "East entrance"),
            Poi("1-cafe", 1, "cafe", (-r * 0.55, r * 0.78), "Cafe"),
        ]
        fl.outlines.append(rect(-60, r - 5, 60, r + 30))
    elif n == 2:
        fl.rooms.append(Room("2-void", 2, "atrium", "void", octagon(0, 0, r * 0.42, r * 0.5, cut=0.5),
                             (0, r * 0.6), name="Open to below"))
        for side, sx in (("w", -1), ("e", 1)):
            fl.rooms.append(Room(f"2-hall-{side}", 2, "atrium", "hall",
                                 [(sx * r * 0.45, -r * 0.5), (sx * r * 0.62, -r * 0.5), (sx * r * 0.7, -r * 0.3),
                                  (sx * r * 0.7, r * 0.3), (sx * r * 0.62, r * 0.5), (sx * r * 0.45, r * 0.5)],
                                 (sx * r * 0.58, r * 0.62), name="Lecture hall " + ("A" if sx < 0 else "B")))
        fl.rooms.append(Room("2-south", 2, "atrium", "room", rect(-60, r * 0.75, 60, r * 1.25), (0, r * 0.7),
                             name="Seminar room"))
        for sx in (-1, 1):
            fl.rooms.append(Room(f"2-svc-{sx}", 2, "atrium", "service",
                                 rect(min(sx * 62, sx * 150), r * 0.75, max(sx * 62, sx * 150), r * 1.0),
                                 (sx * 100, r * 0.7)))
    else:
        fl.rooms.append(Room("3-void", 3, "atrium", "void", octagon(0, 0, r * 0.42, r * 0.5, cut=0.5),
                             (0, r * 0.6), name="Open to below"))
        for sx in (-1, 1):
            fl.rooms.append(Room(f"3-c{sx}", 3, "atrium", "room",
                                 rect(min(sx * r * 0.45, sx * r * 0.68), -r * 0.5, max(sx * r * 0.45, sx * r * 0.68), r * 0.5),
                                 (sx * r * 0.56, r * 0.6)))
        for i, x0 in enumerate((-150, -95, -40, 40, 95)):
            fl.rooms.append(Room(f"3-s{i}", 3, "atrium", "service" if i == 0 else "room",
                                 rect(x0, r * 0.75, x0 + 55, r * 1.05), (x0 + 27, r * 0.7)))


LAB_PREFIX, ROOM_PREFIX = "LA", "G"
NUMBERED_KINDS = ("room", "service", "hall")
WING_ORDER = ("nw", "n", "ne", "se", "sw", "atrium")   # clockwise from the north-west


def is_lab_wing(floor: int, wing: str) -> bool:
    return wing != "atrium" and WING_NAMES[floor][wing].startswith("Laboratories")


def assign_numbers(fl: Floor) -> None:
    """Give every room a number: LA + floor + nn for labs, G + floor + nn otherwise.

    Rooms are numbered wing by wing (clockwise from the north-west, then the
    atrium), from the atrium outwards.
    """
    counters = {LAB_PREFIX: 0, ROOM_PREFIX: 0}
    for wing in WING_ORDER:
        rooms = [r for r in fl.rooms if r.wing == wing and r.kind in NUMBERED_KINDS]
        if wing == "atrium":
            rooms.sort(key=lambda r: (r.center[1], r.center[0]))
        else:
            dx, dy = DIRS[wing]
            rooms.sort(key=lambda r: (round(r.center[0] * dx + r.center[1] * dy), r.rid))
        prefix = LAB_PREFIX if is_lab_wing(fl.number, wing) else ROOM_PREFIX
        for room in rooms:
            counters[prefix] += 1
            room.number = f"{prefix}{fl.number}{counters[prefix]:02d}"


def build_floors() -> Dict[int, Floor]:
    floors: Dict[int, Floor] = {}
    services = {1: {"sw": (5, 8, 11), "se": (4, 7, 10, 13)}, 2: {"nw": (0,), "ne": (0,)}}
    for n in FLOORS:
        fl = Floor(n)
        _atrium(fl)
        for wing in ("nw", "ne", "sw", "se"):
            _diag_wing(fl, wing, services.get(n, {}).get(wing, ()))
        _north_wing(fl)
        # restrooms get a badge too
        for room in fl.rooms:
            if room.kind in ("wc", "food", "prayer"):
                fl.pois.append(Poi(f"{room.rid}-{room.kind}", n, room.kind, room.center,
                                   room.name or POI_LABELS[room.kind]))
        assign_numbers(fl)
        floors[n] = fl
    return floors


# -----------------------------------------------------------------------------
# Placing bookable rooms
# -----------------------------------------------------------------------------

CODE_RE = re.compile(r"([A-Z])(\d)(\d+)\s*$", re.IGNORECASE)


def is_lab_facility(code: str, facility_type: str = "") -> bool:
    return code.upper().startswith("LAB") or "lab" in facility_type.lower()


def placement_for(code: str, is_lab: Optional[bool] = None) -> Optional[Tuple[int, str, int]]:
    """(floor, wing, number) for a room code like LAB-A101, or None.

    The digit after the letter is the floor. Labs go to a Laboratories wing
    on that floor (when it has one) so their map number starts with LA;
    other rooms go to the wing their letter names.
    """
    m = CODE_RE.search(code.strip())
    if not m:
        return None
    letter, floor, num = m.group(1).upper(), int(m.group(2)), int(m.group(3))
    wing = CODE_WINGS.get(letter)
    if wing is None or floor not in FLOORS:
        return None
    if is_lab if is_lab is not None else is_lab_facility(code):
        lab_wings = [w for w in WING_ORDER[:-1] if is_lab_wing(floor, w) and (floor, w) not in RESTRICTED]
        if lab_wings:
            wing = lab_wings["ABCDE".index(letter) % len(lab_wings)]
    if (floor, wing) in RESTRICTED:
        wing = "n"
    return floor, wing, num


def place_facilities(floors: Dict[int, Floor], facilities: Iterable[Dict[str, object]]) -> List[Room]:
    """Attach database rooms to plan rooms; returns the rooms that were placed."""
    placed: List[Room] = []
    for fl in floors.values():
        for room in fl.rooms:
            room.code = None
            room.facility_id = None
            room.facility_name = ""
    for fac in facilities:
        code = str(fac.get("room_code", ""))
        where = placement_for(code, is_lab_facility(code, str(fac.get("facility_type", ""))))
        if where is None:
            continue
        floor, wing, num = where
        candidates = [r for r in floors[floor].rooms if r.wing == wing and r.kind == "room" and r.code is None]
        if not candidates:
            continue
        # spread rooms out along the wing: larger numbers sit further from the atrium
        candidates.sort(key=lambda r: dist(r.door, (0, 0)))
        room = candidates[(num * 3) % len(candidates)]
        room.code = code
        room.facility_id = int(fac["facility_id"]) if fac.get("facility_id") is not None else None
        room.facility_name = str(fac.get("facility_name", ""))
        placed.append(room)
    return placed


# -----------------------------------------------------------------------------
# Directions
# -----------------------------------------------------------------------------

@dataclass
class Step:
    text: str
    meters: float
    floor: int


@dataclass
class Route:
    target: str
    floor: int
    paths: Dict[int, List[Point]]       # polyline per floor
    steps: List[Step]

    @property
    def meters(self) -> float:
        return sum(s.meters for s in self.steps)


MAIN_ENTRANCE: Point = (0.0, ATRIUM_R + 22)


def _m(units: float) -> float:
    return units * METERS_PER_UNIT


def _side(a: Point, b: Point, p: Point) -> str:
    """'left' or 'right' of p when walking a->b (y-down coordinates)."""
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    return "right" if cross > 0 else "left"


def _wing_base(wing: str) -> Point:
    s0 = NORTH[0] if wing == "n" else DIAG[0]
    return wing_point(wing, s0 - 30, 0)


def plan_route(floors: Dict[int, Floor], target_floor: int, target: Point, target_wing: str, label: str,
               step_free: bool = False) -> Route:
    """Route from the main entrance (floor 1) to ``target`` on ``target_floor``."""
    paths: Dict[int, List[Point]] = {}
    steps: List[Step] = []
    path1 = [MAIN_ENTRANCE, (0.0, ATRIUM_R * 0.55)]
    pos = path1[-1]
    steps.append(Step("Enter through the main entrance into the atrium", _m(dist(MAIN_ENTRANCE, pos)), 1))
    if target_floor != 1:
        kind = "elevator" if step_free else "stairs"
        cores = [p for p in floors[1].pois if p.kind == kind and p.pid.startswith("1-" + ("elev" if step_free else "stairs"))]
        core = min(cores, key=lambda c: dist(c.pos, target) + dist(c.pos, pos))
        path1.append(core.pos)
        steps.append(Step(f"Walk to the {core.label.lower()}", _m(dist(pos, core.pos)), 1))
        verb = "Take the elevator" if step_free else "Take the stairs"
        steps.append(Step(f"{verb} up to the {FLOOR_NAMES[target_floor].lower()}", 0.0, target_floor))
        paths[1] = path1
        pos = core.pos
        cur: List[Point] = [pos]
    else:
        cur = path1
    if target_wing == "atrium":
        cur.append(target)
        steps.append(Step(f"Cross the atrium to {label}", _m(dist(pos, target)), target_floor))
    else:
        base = _wing_base(target_wing)
        if target_floor != 1:
            # walk around the open atrium centre instead of across it
            corner = (pos[0], base[1])
            if abs(pos[0]) > 120 and abs(corner[0] - base[0]) > 1:
                cur.append(corner)
                pos_len = dist(pos, corner) + dist(corner, base)
            else:
                pos_len = dist(pos, base)
        else:
            pos_len = dist(pos, base)
        cur.append(base)
        wing_name = WING_NAMES[target_floor][target_wing]
        wing_text = wing_name if wing_name.lower().endswith("wing") else f"{wing_name} wing"
        steps.append(Step(f"Head into the {wing_text}", _m(pos_len), target_floor))
        # walk along the corridor to the door
        door = _project_on_axis(target_wing, target)
        cur.append(door)
        side = _side(base, door, target) if dist(base, door) > 1 else "ahead"
        steps.append(Step(f"Follow the corridor; {label} is on your {side}", _m(dist(base, door)), target_floor))
    paths[target_floor] = cur
    steps.append(Step(f"Arrive at {label}", 0.0, target_floor))
    return Route(label, target_floor, paths, steps)


def _project_on_axis(wing: str, p: Point) -> Point:
    dx, dy = DIRS[wing]
    u = p[0] * dx + p[1] * dy
    return (dx * u, dy * u)


def route_to_room(floors: Dict[int, Floor], room: Room, step_free: bool = False) -> Route:
    target = room.center if room.wing != "atrium" else room.door
    return plan_route(floors, room.floor, target, room.wing, room.label, step_free)


def route_to_poi(floors: Dict[int, Floor], poi: Poi, step_free: bool = False) -> Route:
    wing = "atrium"
    for key in DIRS:
        if poi.pid.startswith(f"{poi.floor}-{key}-"):
            wing = key
    return plan_route(floors, poi.floor, poi.pos, wing, poi.label.lower() if poi.kind != "entrance" else poi.label, step_free)


def nearest(floors: Dict[int, Floor], kind: str, floor: int = 1) -> Optional[Tuple[object, float]]:
    """Nearest place of ``kind`` from the main entrance, by walking distance."""
    best: Optional[Tuple[object, float]] = None
    items: List[object] = [p for p in floors[floor].pois if p.kind == kind]
    items += [r for r in floors[floor].rooms if r.kind == kind]
    for item in items:
        route = route_to_poi(floors, item) if isinstance(item, Poi) else route_to_room(floors, item)  # type: ignore[arg-type]
        if best is None or route.meters < best[1]:
            best = (item, route.meters)
    return best


def search(floors: Dict[int, Floor], text: str, limit: int = 30) -> List[Tuple[str, object]]:
    """Search bookable rooms, named places and wings. Returns (description, item) pairs."""
    needle = text.strip().lower()
    if not needle:
        return []
    out: List[Tuple[str, object]] = []
    seen = set()
    for n in FLOORS:
        fl = floors[n]
        for room in fl.rooms:
            hay = " ".join(filter(None, [room.number, room.code, room.facility_name, room.name,
                                         kind_label(room.kind)])).lower()
            searchable = room.number or room.code or room.name or room.kind in ("wc", "food", "cafe", "prayer")
            if searchable and needle in hay:
                key = (room.number or room.code or room.name or room.rid, n)
                if key in seen:
                    continue
                seen.add(key)
                what = f"{room.code} {room.facility_name}" if room.code else (room.name or wing_title(n, room.wing))
                desc = f"{room.number or room.label}  ·  {what}  ·  Floor {n}"
                out.append((desc, room))
        for poi in fl.pois:
            if needle in poi.label.lower() or needle in poi.kind:
                key = (poi.label, n)
                if key in seen:
                    continue
                seen.add(key)
                out.append((f"{poi.label}  ·  Floor {n}", poi))
        for wing, name in WING_NAMES[n].items():
            if needle in name.lower() and (n, wing) not in RESTRICTED:
                out.append((f"{name} wing  ·  Floor {n}", ("wing", n, wing)))
    def rank(entry: Tuple[str, object]) -> int:
        item = entry[1]
        if isinstance(item, Room):
            if needle in ((item.number or "").lower(), (item.code or "").lower()):
                return 0
            if item.code:
                return 1
        return 2

    out.sort(key=rank)
    return out[:limit]


def wing_title(floor: int, wing: str) -> str:
    return "Atrium" if wing == "atrium" else WING_NAMES[floor][wing]


def bounds(floor: Floor) -> Tuple[float, float, float, float]:
    xs: List[float] = []
    ys: List[float] = []
    for poly in floor.outlines + [r.poly for r in floor.rooms]:
        for x, y in poly:
            xs.append(x)
            ys.append(y)
    return min(xs), min(ys), max(xs), max(ys)
