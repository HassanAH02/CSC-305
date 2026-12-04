"""Academic calendar, course catalogue and course timetable.

The university runs two terms a year (First and Second Semester). Courses come
from Blackboard Learn (see :mod:`app.blackboard`) and every course section is
given weekly meetings in a room, Sunday to Thursday. The scheduler spreads the
sections so every open room teaches at least one course, while keeping part of
each room's week (and most of the study rooms' week) free for study bookings.

A booking that falls on a class meeting is refused by
``ResourceDatabase.create_booking``; free cells stay bookable as before.
"""

from __future__ import annotations

import datetime
import zlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Sequence, Tuple

if TYPE_CHECKING:  # pragma: no cover
    from .blackboard import SyncReport

ADMIN_ROLE = "Administrator"

# Python weekday numbers (Monday = 0). The teaching week is Sunday to Thursday.
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DAY_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TEACHING_DAYS = (6, 0, 1, 2, 3)

COURSE_KINDS = ("Lecture", "Lab", "Seminar")
# Weekly patterns: lectures meet twice (same slot), labs and seminars once.
LECTURE_PATTERNS: Tuple[Tuple[int, ...], ...] = ((6, 1), (0, 2), (1, 3), (6, 2), (0, 3))
SINGLE_PATTERNS: Tuple[Tuple[int, ...], ...] = tuple((d,) for d in TEACHING_DAYS)

# Share of a room's weekly slots that classes may take. The rest stays open for
# study bookings. Study rooms are mostly kept for study.
CLASS_SHARE = 0.6
STUDY_ROOM_SHARE = 0.2

TERM_NAMES = {1: "First Semester", 2: "Second Semester"}

DEPARTMENTS = {
    "CS": "Computer Science",
    "CSC": "Computer Science",
    "CE": "Computer Engineering",
    "CIS": "Computer Information Systems",
    "NET": "Networks & Communications",
    "ARTI": "Artificial Intelligence",
    "CYS": "Cybersecurity",
    "MATH": "Mathematics",
    "CSE": "Computer Engineering",
    "COMP": "Computer Science",
    "STAT": "Mathematics",
    "PHYS": "Physics",
    "BIOL": "Biology",
    "ENGL": "English Language",
    "ARAB": "Arabic Language",
    "ISLM": "Islamic Studies",
    "HIST": "History",
    "BUS": "Business",
    "MGMT": "Management",
}


class AcademicError(ValueError):
    """Rejected input or action; the message is safe to show to the user."""


class AcademicPermissionError(PermissionError):
    """The acting user is not allowed to change the academic calendar."""


# ---------------------------------------------------------------------------
# Terms
# ---------------------------------------------------------------------------

def academic_year_start(day: datetime.date) -> int:
    """Calendar year in which the academic year containing ``day`` started (August)."""
    return day.year if day.month >= 8 else day.year - 1


def _first_weekday_on_or_after(day: datetime.date, weekday: int) -> datetime.date:
    return day + datetime.timedelta(days=(weekday - day.weekday()) % 7)


def default_terms(year: int) -> List[Dict[str, Any]]:
    """The two terms of the academic year that starts in August ``year``.

    First Semester: late August to the start of January. Second Semester:
    mid January to the end of May. Terms start on a Sunday. Administrators
    can change the dates on the Courses page.
    """
    first_start = _first_weekday_on_or_after(datetime.date(year, 8, 20), 6)
    second_start = _first_weekday_on_or_after(datetime.date(year + 1, 1, 15), 6)
    label = f"{year}/{year + 1}"
    return [
        {"code": f"{year}-1", "name": f"{TERM_NAMES[1]} {label}", "academic_year": label, "term_number": 1,
         "start_date": first_start.isoformat(), "end_date": datetime.date(year + 1, 1, 8).isoformat()},
        {"code": f"{year}-2", "name": f"{TERM_NAMES[2]} {label}", "academic_year": label, "term_number": 2,
         "start_date": second_start.isoformat(), "end_date": datetime.date(year + 1, 5, 28).isoformat()},
    ]


def week_of_term(term: Dict[str, Any], day: datetime.date) -> Optional[int]:
    start = datetime.date.fromisoformat(term["start_date"])
    end = datetime.date.fromisoformat(term["end_date"])
    if not start <= day <= end:
        return None
    # weeks run Sunday to Saturday
    first_sunday = start - datetime.timedelta(days=(start.weekday() + 1) % 7)
    return (day - first_sunday).days // 7 + 1


def describe_day(term: Optional[Dict[str, Any]], day: datetime.date) -> str:
    """Short calendar note for a date, e.g. 'First Semester 2026/2027 · Week 15'."""
    if term is None:
        return "Between terms · rooms open for study"
    week = week_of_term(term, day)
    text = f"{term['name']} · Week {week}"
    if day.weekday() not in TEACHING_DAYS:
        text += " · weekend, no classes"
    return text


# ---------------------------------------------------------------------------
# Courses
# ---------------------------------------------------------------------------

@dataclass
class CourseRecord:
    """One course section, as imported from Blackboard."""

    course_code: str
    section: str
    title: str
    instructor: str = ""
    enrolled: int = 0
    kind: str = "Lecture"
    department: str = ""
    needs: str = ""                     # "gpu", "hardware" or ""
    bb_course_id: Optional[str] = None
    meetings_per_week: int = 0          # 0 = default for the kind

    def __post_init__(self) -> None:
        if self.kind not in COURSE_KINDS:
            self.kind = "Lecture"
        if not self.meetings_per_week:
            self.meetings_per_week = 2 if self.kind == "Lecture" else 1
        if not self.department:
            prefix = self.course_code.split(" ")[0].upper()
            self.department = DEPARTMENTS.get(prefix, prefix)


_GPU_WORDS = ("artificial intelligence", "machine learning", "deep learning", "vision", "neural", "graphics",
              "data mining", "natural language", "for ai", "data science", "big data")
_HARDWARE_WORDS = ("embedded", "iot", "internet of things", "robot", "digital logic", "microprocessor",
                   "computer architecture", "network", "wireless", "signals", "circuits")


def classify_course(title: str) -> Tuple[str, str]:
    """(kind, needs) guessed from a course title."""
    t = title.lower()
    if " lab" in f" {t}" or "laboratory" in t or "practicum" in t:
        kind = "Lab"
    elif any(w in t for w in ("seminar", "senior project", "capstone", "tutorial", "graduation project", "workshop")):
        kind = "Seminar"
    else:
        kind = "Lecture"
    if any(w in t for w in _HARDWARE_WORDS):
        needs = "hardware"
    elif any(w in t for w in _GPU_WORDS):
        needs = "gpu"
    else:
        needs = ""
    return kind, needs


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------

@dataclass
class ScheduleReport:
    term_id: int
    placed: int = 0
    meetings: int = 0
    unplaced: List[str] = field(default_factory=list)
    rooms_with_classes: int = 0
    rooms_total: int = 0
    study_cells: int = 0                # weekly room-slots left free for study

    def summary(self) -> str:
        text = (f"{self.placed} sections scheduled ({self.meetings} weekly classes) in "
                f"{self.rooms_with_classes} of {self.rooms_total} rooms; "
                f"{self.study_cells} weekly room-slots stay open for study")
        if self.unplaced:
            text += f"; {len(self.unplaced)} could not be placed"
        return text + "."


def _stable(text: str) -> int:
    return zlib.crc32(text.encode("utf-8"))


def _room_fit(course: Dict[str, Any], room: Dict[str, Any]) -> float:
    """Higher is better. Matches course kind/needs to the room type and seats."""
    rtype = room["facility_type"]
    kind, needs = course["kind"], course["needs"]
    score = 0.0
    if rtype == "Study Room":
        score += 30 if kind == "Seminar" else -40
    elif kind == "Seminar":
        score -= 5
    if needs == "gpu":
        score += 25 if rtype == "AI Research Lab" else min(room["gpu_vram_gb"], 16)
    elif needs == "hardware":
        score += 30 if rtype == "Hardware Workshop" else 0
    elif rtype in ("AI Research Lab", "Hardware Workshop"):
        score -= 3                       # keep specialist rooms for courses that need them
    if kind == "Lab" and rtype in ("Computer Lab", "AI Research Lab", "Hardware Workshop"):
        score += 10
    seats, enrolled = room["capacity"], max(course["enrolled"], 1)
    if seats >= enrolled:
        score += 10 - min(10, (seats - enrolled) / 5)   # snug fit is best
    else:
        score -= 3 * (enrolled - seats)
    return score


class AcademicService:
    """Terms, courses and the course timetable stored in the app database."""

    def __init__(self, db):
        self.db = db
        self.conn = db.conn
        self._lock = db._lock

    # ------------------------------------------------------------- helpers
    def _require_admin(self, actor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        row = None
        if actor:
            row = self.conn.execute("SELECT * FROM users WHERE user_id = ?", (int(actor.get("user_id", 0)),)).fetchone()
        if not row or not row["is_active"] or row["role"] != ADMIN_ROLE:
            raise AcademicPermissionError("Only an active Administrator can do this.")
        return dict(row)

    def _audit(self, event: str, user_id: int, details: str) -> None:
        self.conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, ?, ?)",
            (event, user_id, details[:255]),
        )

    # ---------------------------------------------------------------- terms
    def ensure_terms(self, today: Optional[datetime.date] = None) -> List[Dict[str, Any]]:
        """Create the two terms of the current academic year if they are missing."""
        today = today or datetime.date.today()
        with self._lock:
            for term in default_terms(academic_year_start(today)):
                self.conn.execute(
                    "INSERT OR IGNORE INTO terms (code, name, academic_year, term_number, start_date, end_date) "
                    "VALUES (:code, :name, :academic_year, :term_number, :start_date, :end_date)",
                    term,
                )
        return self.list_terms()

    def list_terms(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute("SELECT * FROM terms ORDER BY start_date")]

    def get_term(self, term_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self.conn.execute("SELECT * FROM terms WHERE term_id = ?", (term_id,)).fetchone()
            return dict(row) if row else None

    def term_for_date(self, day: datetime.date) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM terms WHERE start_date <= ? AND end_date >= ? ORDER BY start_date LIMIT 1",
                (day.isoformat(), day.isoformat()),
            ).fetchone()
            return dict(row) if row else None

    def academic_year_terms(self, day: Optional[datetime.date] = None) -> List[Dict[str, Any]]:
        """The two terms of the academic year containing ``day`` (created if needed)."""
        day = day or datetime.date.today()
        self.ensure_terms(day)
        label = default_terms(academic_year_start(day))[0]["academic_year"]
        return [t for t in self.list_terms() if t["academic_year"] == label]

    def default_term(self, day: Optional[datetime.date] = None) -> Optional[Dict[str, Any]]:
        """The term running on ``day``, else the next one this academic year, else the last."""
        day = day or datetime.date.today()
        terms = self.academic_year_terms(day)
        current = self.term_for_date(day)
        if current:
            return current
        upcoming = [t for t in terms if t["start_date"] > day.isoformat()]
        return upcoming[0] if upcoming else (terms[-1] if terms else None)

    def update_term(self, actor: Dict[str, Any], term_id: int, name: str, start_date: str, end_date: str) -> Dict[str, Any]:
        with self._lock:
            admin = self._require_admin(actor)
            term = self.get_term(term_id)
            if not term:
                raise AcademicError(f"Term #{term_id} not found.")
            name = (name or "").strip()
            if not name:
                raise AcademicError("Please give the term a name.")
            try:
                start = datetime.date.fromisoformat((start_date or "").strip())
                end = datetime.date.fromisoformat((end_date or "").strip())
            except ValueError:
                raise AcademicError("Dates must use YYYY-MM-DD, e.g. 2026-08-23.")
            if end <= start:
                raise AcademicError("The term must end after it starts.")
            if (end - start).days > 200:
                raise AcademicError("A term can't be longer than 200 days.")
            overlap = self.conn.execute(
                "SELECT name FROM terms WHERE term_id != ? AND start_date <= ? AND end_date >= ?",
                (term_id, end.isoformat(), start.isoformat()),
            ).fetchone()
            if overlap:
                raise AcademicError(f"These dates overlap {overlap['name']}.")
            self.conn.execute("UPDATE terms SET name = ?, start_date = ?, end_date = ? WHERE term_id = ?",
                              (name, start.isoformat(), end.isoformat(), term_id))
            self._audit("TERM_UPDATED", admin["user_id"], f"{name}: {start.isoformat()} to {end.isoformat()}")
            return self.get_term(term_id) or {}

    # -------------------------------------------------------------- courses
    def upsert_courses(self, term_id: int, records: Iterable[CourseRecord], source: str = "Blackboard") -> Tuple[int, int]:
        """Add or update course sections of a term; returns (added, updated)."""
        added = updated = 0
        with self._lock:
            for r in records:
                existing = self.conn.execute(
                    "SELECT course_id FROM courses WHERE term_id = ? AND course_code = ? AND section = ?",
                    (term_id, r.course_code, r.section),
                ).fetchone()
                values = (r.title, r.department, r.instructor, int(r.enrolled), r.kind, int(r.meetings_per_week),
                          r.needs, r.bb_course_id, source)
                if existing:
                    self.conn.execute(
                        "UPDATE courses SET title = ?, department = ?, instructor = ?, enrolled = ?, kind = ?, "
                        "meetings_per_week = ?, needs = ?, bb_course_id = ?, source = ? WHERE course_id = ?",
                        values + (existing["course_id"],),
                    )
                    updated += 1
                else:
                    self.conn.execute(
                        "INSERT INTO courses (title, department, instructor, enrolled, kind, meetings_per_week, needs, "
                        "bb_course_id, source, term_id, course_code, section) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        values + (term_id, r.course_code, r.section),
                    )
                    added += 1
        return added, updated

    def list_courses(self, term_id: int) -> List[Dict[str, Any]]:
        """Course sections of a term with their room and meeting times."""
        with self._lock:
            courses = [dict(r) for r in self.conn.execute(
                "SELECT * FROM courses WHERE term_id = ? ORDER BY course_code, section", (term_id,))]
            meetings = self.conn.execute(
                """SELECT m.course_id, m.weekday, m.time_slot, f.room_code, f.facility_id
                   FROM course_meetings m JOIN facilities f ON f.facility_id = m.facility_id
                   WHERE m.term_id = ?""",
                (term_id,),
            ).fetchall()
        by_course: Dict[int, List[Any]] = {}
        for m in meetings:
            by_course.setdefault(m["course_id"], []).append(m)
        order = {d: i for i, d in enumerate(TEACHING_DAYS)}
        for c in courses:
            ms = sorted(by_course.get(c["course_id"], []), key=lambda m: (order.get(m["weekday"], 9), m["time_slot"]))
            c["rooms"] = sorted({m["room_code"] for m in ms})
            c["facility_ids"] = sorted({m["facility_id"] for m in ms})
            c["schedule"] = (
                "/".join(DAY_SHORT[m["weekday"]] for m in ms) + " " + ms[0]["time_slot"]
                if ms and len({m["time_slot"] for m in ms}) == 1
                else ", ".join(f"{DAY_SHORT[m['weekday']]} {m['time_slot']}" for m in ms)
            )
            c["scheduled"] = bool(ms)
        return courses

    def room_week(self, term_id: int, facility_id: int) -> Dict[Tuple[int, str], Dict[str, Any]]:
        """{(weekday, slot): course} for one room in one term."""
        with self._lock:
            rows = self.conn.execute(
                """SELECT m.weekday, m.time_slot, c.course_code, c.section, c.title, c.instructor, c.kind
                   FROM course_meetings m JOIN courses c ON c.course_id = m.course_id
                   WHERE m.term_id = ? AND m.facility_id = ?""",
                (term_id, facility_id),
            ).fetchall()
        return {(r["weekday"], r["time_slot"]): dict(r) for r in rows}

    def classes_on(self, day: datetime.date) -> Dict[Tuple[int, str], Dict[str, Any]]:
        """{(facility_id, slot): class} for every class meeting on ``day``."""
        with self._lock:
            rows = self.conn.execute(
                """SELECT m.facility_id, m.time_slot, c.course_code, c.section, c.title, c.instructor, c.kind,
                          c.enrolled, t.name AS term_name, f.room_code, f.facility_name
                   FROM course_meetings m
                   JOIN courses c ON c.course_id = m.course_id
                   JOIN terms t ON t.term_id = m.term_id
                   JOIN facilities f ON f.facility_id = m.facility_id
                   WHERE m.weekday = ? AND t.start_date <= ? AND t.end_date >= ?""",
                (day.weekday(), day.isoformat(), day.isoformat()),
            ).fetchall()
        return {(r["facility_id"], r["time_slot"]): dict(r) for r in rows}

    def room_usage(self, term_id: int) -> List[Dict[str, Any]]:
        """Per open room: weekly class slots and slots left for study."""
        slots = self.db.get_time_slots()
        cells = len(slots) * len(TEACHING_DAYS)
        with self._lock:
            rows = self.conn.execute(
                """SELECT f.facility_id, f.room_code, f.facility_name, f.facility_type,
                          COUNT(DISTINCT m.course_id) AS courses,
                          SUM(CASE WHEN m.meeting_id IS NOT NULL THEN 1 ELSE 0 END) AS class_slots
                   FROM facilities f
                   LEFT JOIN course_meetings m ON m.facility_id = f.facility_id AND m.term_id = ?
                   WHERE f.is_active = 1
                   GROUP BY f.facility_id ORDER BY f.room_code""",
                (term_id,),
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["class_slots"] = d["class_slots"] or 0
            d["study_slots"] = max(0, cells - d["class_slots"])
            d["total_slots"] = cells
            result.append(d)
        return result

    # ------------------------------------------------------------ scheduler
    def schedule_term(self, term_id: int, class_share: float = CLASS_SHARE,
                      study_room_share: float = STUDY_ROOM_SHARE) -> ScheduleReport:
        """(Re)build the weekly class timetable of a term.

        Every open room gets at least one course section when any section can
        go there; after that sections go to the best-fitting room with spare
        capacity. Each room keeps at least ``1 - class_share`` of its week
        (``1 - study_room_share`` for study rooms) open for study bookings.
        Room/day/slot combinations that already have study bookings in the term
        are left alone, and an instructor never teaches two classes at once.
        """
        with self._lock:
            term = self.get_term(term_id)
            if not term:
                raise AcademicError(f"Term #{term_id} not found.")
            report = ScheduleReport(term_id)
            rooms = [dict(r) for r in self.conn.execute(
                "SELECT * FROM facilities WHERE is_active = 1 ORDER BY room_code")]
            slots = self.db.get_time_slots()
            courses = [dict(r) for r in self.conn.execute(
                "SELECT * FROM courses WHERE term_id = ? ORDER BY course_code, section", (term_id,))]
            report.rooms_total = len(rooms)
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute("DELETE FROM course_meetings WHERE term_id = ?", (term_id,))
                placements = self._plan(term, rooms, slots, courses, class_share, study_room_share, report)
                self.conn.executemany(
                    "INSERT INTO course_meetings (course_id, term_id, facility_id, weekday, time_slot) VALUES (?, ?, ?, ?, ?)",
                    [(cid, term_id, fid, wd, slot) for cid, fid, wd, slot in placements],
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
            report.meetings = len(placements)
            report.rooms_with_classes = len({fid for _c, fid, _w, _s in placements})
            report.study_cells = len(rooms) * len(slots) * len(TEACHING_DAYS) - report.meetings
            return report

    def _plan(self, term: Dict[str, Any], rooms: List[Dict[str, Any]], slots: Sequence[str],
              courses: List[Dict[str, Any]], class_share: float, study_room_share: float,
              report: ScheduleReport) -> List[Tuple[int, int, int, str]]:
        if not rooms or not slots:
            report.unplaced = [f"{c['course_code']}-{c['section']}" for c in courses]
            return []
        cells_per_room = len(slots) * len(TEACHING_DAYS)
        cap = {r["facility_id"]: max(1, int(cells_per_room * (study_room_share if r["facility_type"] == "Study Room"
                                                                 else class_share)))
               for r in rooms}
        load = {r["facility_id"]: 0 for r in rooms}
        taken = set()               # (facility_id, weekday, slot)
        teaching = set()            # (instructor, weekday, slot)
        # Courses of the same study-plan semester are taken together: no overlaps.
        from .study_plans import cohort_keys

        sections_of: Dict[str, int] = {}
        for c in courses:
            sections_of[c["course_code"]] = sections_of.get(c["course_code"], 0) + 1
        cohorts = {c["course_id"]: cohort_keys(c["course_code"], c["section"], sections_of[c["course_code"]] > 1)
                   for c in courses}
        cohort_busy: Dict[Tuple[Any, int, str], set] = {}   # (cohort, weekday, slot) -> sections there

        def cohort_clash(group: Tuple[Any, ...], d: int, slot: str) -> bool:
            # A single-section course ("") must miss every section of its cohort;
            # section k of a multi-section course must miss single-section courses and other section k's.
            used = cohort_busy.get((group[:3], d, slot), set())
            return bool(used) if group[3] == "" else ("" in used or group[3] in used)
        # Study bookings already made inside the term keep their weekly slot.
        for b in self.conn.execute(
            "SELECT facility_id, booking_date, time_slot FROM bookings WHERE status = 'Confirmed' "
            "AND booking_date BETWEEN ? AND ?", (term["start_date"], term["end_date"])):
            try:
                taken.add((b["facility_id"], datetime.date.fromisoformat(b["booking_date"]).weekday(), b["time_slot"]))
            except ValueError:
                continue
        placements: List[Tuple[int, int, int, str]] = []

        def try_place(course: Dict[str, Any], room: Dict[str, Any]) -> bool:
            fid = room["facility_id"]
            n = max(1, min(course["meetings_per_week"], 3))
            if load[fid] + n > cap[fid]:
                return False
            if n == 1:
                patterns: Sequence[Tuple[int, ...]] = SINGLE_PATTERNS
            elif n == 2:
                patterns = LECTURE_PATTERNS
            else:
                patterns = ((6, 1, 3), (0, 2, 6), (1, 3, 0))
            key = _stable(f"{course['course_code']}-{course['section']}")
            p_off, s_off = key % len(patterns), (key // 7) % len(slots)
            who = course["instructor"].strip().lower()
            for i in range(len(patterns)):
                days = patterns[(p_off + i) % len(patterns)]
                for j in range(len(slots)):
                    slot = slots[(s_off + j) % len(slots)]
                    if any((fid, d, slot) in taken for d in days):
                        continue
                    if who and any((who, d, slot) in teaching for d in days):
                        continue
                    groups = cohorts.get(course["course_id"], [])
                    if any(cohort_clash(g, d, slot) for g in groups for d in days):
                        continue
                    for d in days:
                        taken.add((fid, d, slot))
                        if who:
                            teaching.add((who, d, slot))
                        for g in groups:
                            cohort_busy.setdefault((g[:3], d, slot), set()).add(g[3])
                        placements.append((course["course_id"], fid, d, slot))
                    load[fid] += len(days)
                    return True
            return False

        remaining = sorted(courses, key=lambda c: ({"Lab": 0, "Lecture": 1, "Seminar": 2}.get(c["kind"], 1),
                                                  -c["enrolled"], c["course_code"], c["section"]))
        # 1) Anchor pass: every room gets the best-fitting section still waiting.
        #    Specialist and study rooms pick first, since fewer courses suit them.
        order = {"Study Room": 0, "Hardware Workshop": 1, "AI Research Lab": 2}
        for room in sorted(rooms, key=lambda r: (order.get(r["facility_type"], 3), r["room_code"])):
            ranked = sorted(remaining, key=lambda c: -_room_fit(c, room))
            for course in ranked:
                if try_place(course, room):
                    remaining.remove(course)
                    break
        # 2) Fill pass: remaining sections go to the best room with space.
        for course in list(remaining):
            # best fit first, nudged towards emptier rooms so the load is spread
            ranked_rooms = sorted(rooms, key=lambda r: -(_room_fit(course, r)
                                                         - 30 * load[r["facility_id"]] / cap[r["facility_id"]]))
            for room in ranked_rooms:
                if _room_fit(course, room) < -30:   # e.g. a big lecture in a 8-seat pod
                    continue
                if try_place(course, room):
                    remaining.remove(course)
                    break
        report.placed = len(courses) - len(remaining)
        report.unplaced = [f"{c['course_code']}-{c['section']}" for c in remaining]
        return placements

    # ------------------------------------------------------------ importing
    def sync_from_blackboard(self, client: Any, actor: Optional[Dict[str, Any]] = None,
                             schedule: bool = True, today: Optional[datetime.date] = None) -> "SyncReport":
        """Import terms and courses from a Blackboard client and rebuild the timetable.

        ``actor`` must be an Administrator; ``None`` is only used internally
        when loading the sample data at first run.
        """
        from .blackboard import import_catalog

        admin = self._require_admin(actor) if actor is not None else None
        terms = self.academic_year_terms(today)
        report = import_catalog(client, terms)
        with self._lock:
            for term_id, bb_term_id in report.term_links.items():
                self.conn.execute("UPDATE terms SET bb_term_id = ? WHERE term_id = ?", (bb_term_id, term_id))
            for term_id, records in report.courses_by_term.items():
                added, updated = self.upsert_courses(term_id, records)
                report.added += added
                report.updated += updated
            if schedule:
                for term in terms:
                    report.schedules.append(self.schedule_term(term["term_id"]))
            if admin is not None:
                self._audit("BLACKBOARD_SYNC", admin["user_id"], report.summary())
        return report

    def load_sample_courses(self, today: Optional[datetime.date] = None) -> "SyncReport":
        """Import the built-in sample Blackboard catalogue (both terms) and schedule it."""
        from .blackboard import BlackboardClient, BlackboardConfig, sample_transport

        day = today or datetime.date.today()
        client = BlackboardClient(BlackboardConfig.sample(), transport=sample_transport(academic_year_start(day)))
        return self.sync_from_blackboard(client, None, today=day)

