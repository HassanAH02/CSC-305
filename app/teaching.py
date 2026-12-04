"""Teaching portal data: a Dr./teacher's sections, class lists, weekly schedule and office hours.

``course_instructors`` links faculty accounts to the sections they teach. It is
filled automatically from the instructor names that Blackboard gives
(``courses.instructor`` matched against faculty ``full_name``), and
administrators can assign or remove a teacher on a section by hand.

Other modules (LMS, SIS) should use :meth:`TeachingService.teaches` and
:meth:`TeachingService.sections` to decide what a teacher may see or grade.
"""

import datetime
import random
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .academics import DAY_NAMES, DAY_SHORT, TEACHING_DAYS, AcademicService
from .accounts import ADMIN_ROLE, TEACHER_ROLE, AdminPermissionError, ValidationError
from .people import TITLES, display_name, ensure_schema

OFFICE_HOUR_MODES = ("In person", "Online", "In person or online")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_DAY_ORDER = {d: i for i, d in enumerate(TEACHING_DAYS)}


def _slot_bounds(label: str) -> Tuple[str, str]:
    """'08:00 - 10:00' -> ('08:00', '10:00')."""
    parts = [p.strip() for p in (label or "").split("-")]
    return (parts[0], parts[1]) if len(parts) == 2 else ("", "")


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _overlaps(a: Tuple[str, str], b: Tuple[str, str]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def day_key(weekday: int) -> int:
    """Sort key that puts the teaching week first (Sunday .. Thursday)."""
    return _DAY_ORDER.get(weekday, 7 + weekday)


class TeachingService:
    def __init__(self, db):
        self.db = db
        self.conn = db.conn
        self._lock = db._lock
        ensure_schema(db)
        self.academics = AcademicService(db)

    # ----------------------------------------------------------------- helpers
    def _user(self, user_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def _actor(self, actor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        me = self._user(int((actor or {}).get("user_id", 0)))
        if not me or not me["is_active"]:
            raise AdminPermissionError("Sign in again to continue.")
        return me

    def _require_teacher_or_admin(self, actor: Dict[str, Any], teacher_id: int) -> Dict[str, Any]:
        me = self._actor(actor)
        if me["role"] == ADMIN_ROLE:
            return me
        if me["role"] == TEACHER_ROLE and me["user_id"] == teacher_id:
            return me
        raise AdminPermissionError("Only this teacher or an administrator can do this.")

    def _audit(self, event: str, user_id: int, details: str) -> None:
        self.conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, ?, ?)",
            (event, user_id, details[:255]))

    def term(self, term_id: Optional[int] = None, day: Optional[datetime.date] = None) -> Optional[Dict[str, Any]]:
        if term_id:
            return self.academics.get_term(term_id)
        return self.academics.default_term(day)

    # ------------------------------------------------------------ who teaches
    def sync_instructors(self) -> int:
        """Link faculty accounts to the sections that name them. Returns links added."""
        with self._lock:
            faculty = {r["full_name"].strip().lower(): r["user_id"] for r in self.conn.execute(
                "SELECT user_id, full_name FROM users WHERE role = ?", (TEACHER_ROLE,))}
            if not faculty:
                return 0
            added = 0
            for c in self.conn.execute("SELECT course_id, instructor FROM courses WHERE instructor != ''").fetchall():
                for name in c["instructor"].split(","):
                    uid = faculty.get(name.strip().lower())
                    if uid:
                        cur = self.conn.execute("INSERT OR IGNORE INTO course_instructors (course_id, user_id) "
                                                "VALUES (?, ?)", (c["course_id"], uid))
                        added += cur.rowcount
            return added

    def teachers(self, include_inactive: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            sql = ("SELECT user_id, username, full_name, title, department, office, email, phone, is_active "
                   "FROM users WHERE role = ?")
            if not include_inactive:
                sql += " AND is_active = 1"
            rows = [dict(r) for r in self.conn.execute(sql + " ORDER BY full_name", (TEACHER_ROLE,))]
        for r in rows:
            r["display_name"] = display_name(r)
        return rows

    def teaches(self, user_id: int, course_id: int) -> bool:
        with self._lock:
            return self.conn.execute("SELECT 1 FROM course_instructors WHERE user_id = ? AND course_id = ?",
                                     (user_id, course_id)).fetchone() is not None

    def assign(self, actor: Dict[str, Any], course_id: int, teacher_id: int) -> None:
        """Administrator: make ``teacher_id`` an instructor of the section."""
        with self._lock:
            me = self._actor(actor)
            if me["role"] != ADMIN_ROLE:
                raise AdminPermissionError("Only an administrator can assign teachers.")
            teacher = self._user(teacher_id)
            course = self.conn.execute("SELECT * FROM courses WHERE course_id = ?", (course_id,)).fetchone()
            if not teacher or teacher["role"] != TEACHER_ROLE:
                raise ValidationError("Pick a faculty (Dr./teacher) account.")
            if not course:
                raise ValidationError("Section not found.")
            clash = self._teaching_clash(teacher_id, course_id)
            if clash:
                raise ValidationError(f"{teacher['full_name']} already teaches {clash} at the same time.")
            self.conn.execute("INSERT OR IGNORE INTO course_instructors (course_id, user_id) VALUES (?, ?)",
                              (course_id, teacher_id))
            names = [n.strip() for n in course["instructor"].split(",") if n.strip()]
            if teacher["full_name"] not in names:
                names.append(teacher["full_name"])
                self.conn.execute("UPDATE courses SET instructor = ? WHERE course_id = ?", (", ".join(names), course_id))
            self._audit("TEACHER_ASSIGNED", me["user_id"],
                        f"{teacher['username']} teaches {course['course_code']}-{course['section']}")

    def unassign(self, actor: Dict[str, Any], course_id: int, teacher_id: int) -> None:
        with self._lock:
            me = self._actor(actor)
            if me["role"] != ADMIN_ROLE:
                raise AdminPermissionError("Only an administrator can change who teaches a section.")
            teacher = self._user(teacher_id)
            course = self.conn.execute("SELECT * FROM courses WHERE course_id = ?", (course_id,)).fetchone()
            if not teacher or not course:
                raise ValidationError("Section or teacher not found.")
            self.conn.execute("DELETE FROM course_instructors WHERE course_id = ? AND user_id = ?",
                              (course_id, teacher_id))
            names = [n.strip() for n in course["instructor"].split(",")
                     if n.strip() and n.strip().lower() != teacher["full_name"].lower()]
            self.conn.execute("UPDATE courses SET instructor = ? WHERE course_id = ?", (", ".join(names), course_id))
            self._audit("TEACHER_UNASSIGNED", me["user_id"],
                        f"{teacher['username']} no longer teaches {course['course_code']}-{course['section']}")

    def _teaching_clash(self, teacher_id: int, course_id: int) -> Optional[str]:
        row = self.conn.execute(
            """SELECT c.course_code || '-' || c.section AS label
               FROM course_meetings mine
               JOIN course_meetings other ON other.term_id = mine.term_id AND other.weekday = mine.weekday
                                          AND other.time_slot = mine.time_slot AND other.course_id != mine.course_id
               JOIN course_instructors ci ON ci.course_id = other.course_id AND ci.user_id = ?
               JOIN courses c ON c.course_id = other.course_id
               WHERE mine.course_id = ? LIMIT 1""", (teacher_id, course_id)).fetchone()
        return row["label"] if row else None

    # ---------------------------------------------------------------- sections
    def sections(self, teacher_id: int, term_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """The teacher's sections in a term (default: the current term), with schedule and class size."""
        self.sync_instructors()
        term = self.term(term_id)
        if not term:
            return []
        with self._lock:
            rows = [dict(r) for r in self.conn.execute(
                """SELECT c.*, (SELECT COUNT(*) FROM registrations r WHERE r.course_id = c.course_id) AS registered
                   FROM courses c JOIN course_instructors ci ON ci.course_id = c.course_id
                   WHERE ci.user_id = ? AND c.term_id = ? ORDER BY c.course_code, c.section""",
                (teacher_id, term["term_id"]))]
            meetings: Dict[int, List[Any]] = {}
            for m in self.conn.execute(
                    """SELECT m.course_id, m.weekday, m.time_slot, f.room_code, f.building, f.capacity
                       FROM course_meetings m JOIN facilities f ON f.facility_id = m.facility_id
                       JOIN course_instructors ci ON ci.course_id = m.course_id
                       WHERE ci.user_id = ? AND m.term_id = ?""", (teacher_id, term["term_id"])):
                meetings.setdefault(m["course_id"], []).append(dict(m))
        for c in rows:
            ms = sorted(meetings.get(c["course_id"], []), key=lambda m: (day_key(m["weekday"]), m["time_slot"]))
            c["meetings"] = ms
            c["rooms"] = ", ".join(sorted({m["room_code"] for m in ms})) or "TBA"
            c["schedule"] = ", ".join(f"{DAY_SHORT[m['weekday']]} {m['time_slot']}" for m in ms) or "Not scheduled"
            c["seats"] = min((m["capacity"] for m in ms), default=0)
            c["term_name"] = term["name"]
        return rows

    def class_list(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        """Students registered in a section. Only its teachers and administrators can see it."""
        with self._lock:
            me = self._actor(actor)
            if me["role"] != ADMIN_ROLE and not (me["role"] == TEACHER_ROLE and self.teaches(me["user_id"], course_id)):
                raise AdminPermissionError("Only the section's teacher or an administrator can see its class list.")
            return [dict(r) for r in self.conn.execute(
                """SELECT u.user_id, u.username, COALESCE(u.university_id, '') AS university_id, u.full_name,
                          COALESCE(u.email, '') AS email, COALESCE(p.program, '') AS program, r.registered_at
                   FROM registrations r JOIN users u ON u.user_id = r.user_id
                   LEFT JOIN student_programs p ON p.user_id = u.user_id
                   WHERE r.course_id = ? ORDER BY u.full_name""", (course_id,))]

    def schedule(self, teacher_id: int, term_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Every class meeting and office hour of the week, sorted Sunday first."""
        items: List[Dict[str, Any]] = []
        for c in self.sections(teacher_id, term_id):
            for m in c["meetings"]:
                start, end = _slot_bounds(m["time_slot"])
                items.append({"kind": c["kind"], "weekday": m["weekday"], "start": start, "end": end,
                              "label": f"{c['course_code']}-{c['section']}", "title": c["title"],
                              "where": m["room_code"], "course_id": c["course_id"]})
        for o in self.office_hours(teacher_id):
            items.append({"kind": "Office hours", "weekday": o["weekday"], "start": o["start_time"],
                          "end": o["end_time"], "label": "Office hours", "title": o["note"] or o["mode"],
                          "where": o["location"] or o["mode"], "course_id": None})
        items.sort(key=lambda i: (day_key(i["weekday"]), i["start"]))
        return items

    def next_class(self, teacher_id: int, now: Optional[datetime.datetime] = None) -> Optional[Dict[str, Any]]:
        now = now or datetime.datetime.now()
        term = self.term(day=now.date())
        if not term:
            return None
        classes = [i for i in self.schedule(teacher_id, term["term_id"]) if i["kind"] != "Office hours"]
        if not classes:
            return None
        for offset in range(0, 8):
            day = now.date() + datetime.timedelta(days=offset)
            if day.isoformat() > term["end_date"]:
                break
            for item in sorted((i for i in classes if i["weekday"] == day.weekday()), key=lambda i: i["start"]):
                if offset or item["start"] > now.strftime("%H:%M"):
                    return dict(item, date=day.isoformat(), day_name=DAY_NAMES[day.weekday()])
        return None

    def summary(self, teacher_id: int, term_id: Optional[int] = None) -> Dict[str, Any]:
        secs = self.sections(teacher_id, term_id)
        weekly = sum(_minutes(_slot_bounds(m["time_slot"])[1]) - _minutes(_slot_bounds(m["time_slot"])[0])
                     for c in secs for m in c["meetings"] if _slot_bounds(m["time_slot"])[0])
        hours = self.office_hours(teacher_id)
        office = sum(_minutes(o["end_time"]) - _minutes(o["start_time"]) for o in hours)
        return {"sections": len(secs), "courses": len({c["course_code"] for c in secs}),
                "students": sum(c["registered"] for c in secs), "teaching_hours": round(weekly / 60, 1),
                "office_hours": round(office / 60, 1), "office_slots": len(hours)}

    # ------------------------------------------------------------ office hours
    def office_hours(self, teacher_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r in self.conn.execute(
                "SELECT * FROM office_hours WHERE user_id = ?", (teacher_id,))]
        rows.sort(key=lambda o: (day_key(o["weekday"]), o["start_time"]))
        for o in rows:
            o["day"] = DAY_NAMES[o["weekday"]]
            o["when"] = f"{DAY_SHORT[o['weekday']]} {o['start_time']}-{o['end_time']}"
        return rows

    def _clean_office_hour(self, teacher_id: int, weekday: Any, start: str, end: str, location: str, mode: str,
                           note: str, exclude_id: Optional[int] = None) -> Tuple[Any, ...]:
        if isinstance(weekday, str):
            names = [d.lower() for d in DAY_NAMES]
            short = [d.lower() for d in DAY_SHORT]
            key = weekday.strip().lower()
            if key in names:
                weekday = names.index(key)
            elif key in short:
                weekday = short.index(key)
            else:
                raise ValidationError("Pick a day of the week.")
        weekday = int(weekday)
        if not 0 <= weekday <= 6:
            raise ValidationError("Pick a day of the week.")
        start, end = (start or "").strip(), (end or "").strip()
        if not _TIME_RE.match(start) or not _TIME_RE.match(end):
            raise ValidationError("Times must look like 09:30 (24-hour).")
        if start >= end:
            raise ValidationError("The end time must be after the start time.")
        if _minutes(end) - _minutes(start) > 240:
            raise ValidationError("One office-hours block can be at most 4 hours.")
        if mode not in OFFICE_HOUR_MODES:
            raise ValidationError(f"Mode must be one of: {', '.join(OFFICE_HOUR_MODES)}.")
        location = (location or "").strip()[:120]
        if mode != "Online" and not location:
            raise ValidationError("Where are the office hours? Enter a room or office.")
        for o in self.office_hours(teacher_id):
            if o["office_hour_id"] != exclude_id and o["weekday"] == weekday and \
                    _overlaps((start, end), (o["start_time"], o["end_time"])):
                raise ValidationError(f"Overlaps your office hours on {o['when']}.")
        for c in self.sections(teacher_id):
            for m in c["meetings"]:
                bounds = _slot_bounds(m["time_slot"])
                if m["weekday"] == weekday and bounds[0] and _overlaps((start, end), bounds):
                    raise ValidationError(f"You teach {c['course_code']}-{c['section']} then "
                                          f"({DAY_SHORT[weekday]} {m['time_slot']}).")
        return weekday, start, end, location, mode, (note or "").strip()[:255]

    def add_office_hour(self, actor: Dict[str, Any], teacher_id: int, weekday: Any, start: str, end: str,
                        location: str = "", mode: str = "In person", note: str = "") -> Dict[str, Any]:
        with self._lock:
            me = self._require_teacher_or_admin(actor, teacher_id)
            teacher = self._user(teacher_id)
            if not teacher or teacher["role"] != TEACHER_ROLE:
                raise ValidationError("Office hours are for faculty accounts.")
            values = self._clean_office_hour(teacher_id, weekday, start, end, location, mode, note)
            cur = self.conn.execute(
                "INSERT INTO office_hours (user_id, weekday, start_time, end_time, location, mode, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (teacher_id, *values))
            self._audit("OFFICE_HOURS", me["user_id"],
                        f"Added office hours for {teacher['username']}: {DAY_SHORT[values[0]]} {values[1]}-{values[2]}")
            return next(o for o in self.office_hours(teacher_id) if o["office_hour_id"] == cur.lastrowid)

    def update_office_hour(self, actor: Dict[str, Any], office_hour_id: int, weekday: Any, start: str, end: str,
                           location: str = "", mode: str = "In person", note: str = "") -> Dict[str, Any]:
        with self._lock:
            row = self.conn.execute("SELECT * FROM office_hours WHERE office_hour_id = ?", (office_hour_id,)).fetchone()
            if not row:
                raise ValidationError("Office hours not found.")
            self._require_teacher_or_admin(actor, row["user_id"])
            values = self._clean_office_hour(row["user_id"], weekday, start, end, location, mode, note,
                                             exclude_id=office_hour_id)
            self.conn.execute("UPDATE office_hours SET weekday = ?, start_time = ?, end_time = ?, location = ?, "
                              "mode = ?, note = ? WHERE office_hour_id = ?", (*values, office_hour_id))
            return next(o for o in self.office_hours(row["user_id"]) if o["office_hour_id"] == office_hour_id)

    def delete_office_hour(self, actor: Dict[str, Any], office_hour_id: int) -> None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM office_hours WHERE office_hour_id = ?", (office_hour_id,)).fetchone()
            if not row:
                raise ValidationError("Office hours not found.")
            self._require_teacher_or_admin(actor, row["user_id"])
            self.conn.execute("DELETE FROM office_hours WHERE office_hour_id = ?", (office_hour_id,))

    # --------------------------------------------------------------- directory
    def directory(self, search: str = "", term_id: Optional[int] = None,
                  student_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Faculty with their department, office, courses this term and office hours.

        With ``student_id`` only that student's own teachers this term are listed.
        """
        self.sync_instructors()
        term = self.term(term_id)
        with self._lock:
            courses: Dict[int, List[str]] = {}
            if term:
                for r in self.conn.execute(
                        """SELECT ci.user_id, c.course_code FROM course_instructors ci
                           JOIN courses c ON c.course_id = ci.course_id WHERE c.term_id = ?""", (term["term_id"],)):
                    courses.setdefault(r["user_id"], []).append(r["course_code"])
            mine: Optional[set] = None
            if student_id is not None and term:
                mine = {r["user_id"] for r in self.conn.execute(
                    """SELECT ci.user_id FROM registrations r JOIN course_instructors ci ON ci.course_id = r.course_id
                       WHERE r.user_id = ? AND r.term_id = ?""", (student_id, term["term_id"]))}
        out = []
        needle = (search or "").strip().lower()
        for t in self.teachers():
            if mine is not None and t["user_id"] not in mine:
                continue
            t["courses"] = ", ".join(sorted(set(courses.get(t["user_id"], []))))
            t["office_hours"] = "; ".join(
                f"{o['when']}" + (f" ({o['location']})" if o["location"] else f" ({o['mode']})")
                for o in self.office_hours(t["user_id"]))
            if needle and needle not in " ".join(str(t.get(k) or "") for k in (
                    "display_name", "department", "office", "email", "courses")).lower():
                continue
            out.append(t)
        return out


# -------------------------------------------------------------- sample data
def seed_sample_teaching(db, seed: int = 305) -> int:
    """Give the sample faculty a title, department, office, email and office hours.

    Runs once on sample installs (when no office hours exist yet). Returns the
    number of office-hour blocks added.
    """
    service = TeachingService(db)
    service.sync_instructors()
    rng = random.Random(seed)
    with db._lock:
        if db.conn.execute("SELECT COUNT(*) FROM office_hours").fetchone()[0]:
            return 0
        teachers = [dict(r) for r in db.conn.execute(
            "SELECT * FROM users WHERE role = ? AND user_id IN (SELECT user_id FROM course_instructors) "
            "ORDER BY user_id", (TEACHER_ROLE,))]
        depts: Dict[int, str] = {}
        for r in db.conn.execute("""SELECT ci.user_id, c.department, COUNT(*) AS n FROM course_instructors ci
                                    JOIN courses c ON c.course_id = ci.course_id GROUP BY ci.user_id, c.department
                                    ORDER BY n"""):
            depts[r["user_id"]] = r["department"]
    added = 0
    for i, t in enumerate(teachers):
        first = t["full_name"].split()[0]
        title = first if first in TITLES else ("Dr." if not t["title"] else t["title"])
        with db._lock:
            db.conn.execute(
                "UPDATE OR IGNORE users SET title = CASE WHEN title = '' THEN ? ELSE title END, "
                "department = CASE WHEN department = '' THEN ? ELSE department END, "
                "office = CASE WHEN office = '' THEN ? ELSE office END, "
                "email = COALESCE(email, ?), university_id = COALESCE(university_id, ?) WHERE user_id = ?",
                (title, depts.get(t["user_id"], ""), f"Building A11, Office {101 + (i * 7) % 240}",
                 f"{t['username']}@iau.edu.sa", f"9{t['user_id']:05d}", t["user_id"]))
        actor = {"user_id": t["user_id"]}
        days = list(TEACHING_DAYS)
        rng.shuffle(days)
        blocks = 0
        for day in days:
            for start, end in (("10:00", "11:30"), ("12:00", "13:30"), ("14:00", "15:30"), ("08:30", "10:00")):
                try:
                    service.add_office_hour(actor, t["user_id"], day, start, end,
                                            location=f"Building A11, Office {101 + (i * 7) % 240}",
                                            mode=rng.choice(OFFICE_HOUR_MODES[:1] * 3 + OFFICE_HOUR_MODES[2:]))
                except (ValidationError, AdminPermissionError):
                    continue
                blocks += 1
                break
            if blocks >= 2:
                break
        added += blocks
    return added


def seed_sample_offer(db) -> bool:
    """A sample promotion offer, so the feature is visible right after installing the samples."""
    from .accounts import AccountService
    from .people import PeopleService

    with db._lock:
        admin = db.conn.execute("SELECT user_id FROM users WHERE role = ? AND is_active = 1 ORDER BY user_id LIMIT 1",
                                (ADMIN_ROLE,)).fetchone()
        target = db.conn.execute("SELECT user_id FROM users WHERE username = 'salsafwan' AND role = 'Student'"
                                 ).fetchone()
        if not admin or not target or db.conn.execute("SELECT 1 FROM role_offers").fetchone():
            return False
    try:
        PeopleService(AccountService(db)).offer_role(
            {"user_id": admin["user_id"]}, target["user_id"], TEACHER_ROLE,
            "We'd like you to join as a teaching assistant for CS lab sections this term.")
    except (ValidationError, AdminPermissionError):
        return False
    return True
