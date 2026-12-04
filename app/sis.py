"""Student Information System (SIS): the registrar's side of the university.

Works like the IAU student system on top of the course timetable and the
study plans:

* **Registration periods** per term (registration, add/drop, course
  withdrawal, final exams, grade entry) with section **seat limits** and
  **waitlists** that promote the next student automatically when a seat frees.
* **Transcript** with term and cumulative GPA on the Saudi 5-point scale,
  **academic standing** (warnings, honours list) and a **degree audit**
  against the student's official study plan.
* **Fees and payments** (simulated): tuition by fee category, lab and service
  fees, card / SADAD / Apple Pay payments with receipts and financial holds.
* **Student requests** (absence excuse, course or term withdrawal, credit
  overload, change of program, grade appeal, official transcript ...) routed
  to the course instructor or the registrar, with an approval flow.
* **Final exam timetable** generated without student clashes, and **final
  grade** entry by instructors, submission and publishing by the registrar.

Final grades can come from an LMS gradebook: :func:`register_grade_source`
adds a provider ``fn(db, course_id) -> {user_id: total out of 100}``, and a
module ``app.lms`` exposing ``final_totals(db, course_id)`` is picked up
automatically.

Every rule is enforced here, not in the GUI, and every change is written to
the audit log. Methods take ``today`` so tests and the sample data can work
on fixed dates.
"""

from __future__ import annotations

import datetime
import importlib
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .academics import DAY_NAMES, TEACHING_DAYS, TERM_NAMES, AcademicService
from .advisor import (
    DEFAULT_MAX_CREDITS, PROGRAMS, AdvisorService, Program, credits_of, describe_meetings, get_program, lookup,
)
from .study_plans import is_elective_slot

ADMIN_ROLE = "Administrator"
REGISTRAR_USERNAMES = ("registrar",)

SIS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sis_periods (
    term_id INTEGER NOT NULL REFERENCES terms(term_id) ON DELETE CASCADE,
    period TEXT NOT NULL,
    opens_on TEXT NOT NULL,
    closes_on TEXT NOT NULL,
    PRIMARY KEY (term_id, period),
    CHECK (opens_on <= closes_on)
);

CREATE TABLE IF NOT EXISTS sis_seat_limits (
    course_id INTEGER PRIMARY KEY REFERENCES courses(course_id) ON DELETE CASCADE,
    seat_limit INTEGER NOT NULL CHECK (seat_limit >= 0)
);

CREATE TABLE IF NOT EXISTS sis_waitlist (
    waitlist_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL REFERENCES courses(course_id) ON DELETE CASCADE,
    term_id INTEGER NOT NULL REFERENCES terms(term_id) ON DELETE CASCADE,
    course_code TEXT NOT NULL,
    added_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Waiting' CHECK (status IN ('Waiting', 'Enrolled', 'Removed', 'Skipped')),
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sis_waitlist_course ON sis_waitlist (course_id, status, waitlist_id);

-- One row per attempt of a course in a term: history, entered grades and published grades.
CREATE TABLE IF NOT EXISTS sis_grades (
    grade_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    term_code TEXT NOT NULL,
    term_name TEXT NOT NULL,
    course_code TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    credits INTEGER NOT NULL DEFAULT 3,
    course_id INTEGER,
    total REAL,
    grade TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Draft' CHECK (status IN ('Draft', 'Submitted', 'Published')),
    source TEXT NOT NULL DEFAULT 'Instructor',
    entered_by INTEGER,
    updated_at TEXT NOT NULL,
    published_at TEXT,
    UNIQUE (user_id, term_code, course_code)
);

CREATE TABLE IF NOT EXISTS sis_fee_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    category TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sis_charges (
    charge_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    term_code TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    amount REAL NOT NULL,
    due_date TEXT NOT NULL,
    auto INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    created_by INTEGER
);

CREATE TABLE IF NOT EXISTS sis_payments (
    payment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    amount REAL NOT NULL CHECK (amount > 0),
    method TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    receipt_no TEXT NOT NULL DEFAULT '',
    paid_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sis_requests (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    term_id INTEGER REFERENCES terms(term_id) ON DELETE SET NULL,
    course_code TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    attachment TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'Submitted'
        CHECK (status IN ('Submitted', 'Approved', 'Rejected', 'Cancelled')),
    route TEXT NOT NULL DEFAULT 'Registrar',
    submitted_at TEXT NOT NULL,
    decided_by INTEGER,
    decided_at TEXT,
    decision_note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS sis_credit_overrides (
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    term_id INTEGER NOT NULL REFERENCES terms(term_id) ON DELETE CASCADE,
    max_credits INTEGER NOT NULL,
    PRIMARY KEY (user_id, term_id)
);

CREATE TABLE IF NOT EXISTS sis_exams (
    exam_id INTEGER PRIMARY KEY AUTOINCREMENT,
    term_id INTEGER NOT NULL REFERENCES terms(term_id) ON DELETE CASCADE,
    course_code TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    exam_date TEXT NOT NULL,
    time_slot TEXT NOT NULL,
    rooms TEXT NOT NULL DEFAULT '',
    students INTEGER NOT NULL DEFAULT 0,
    published INTEGER NOT NULL DEFAULT 0,
    UNIQUE (term_id, course_code)
);

CREATE TABLE IF NOT EXISTS sis_notifications (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0
);
"""

# ---------------------------------------------------------------------------
# Grading: the Saudi 5-point scale used at IAU
# ---------------------------------------------------------------------------

# (letter, lowest total out of 100, grade points)
GRADE_SCALE: Tuple[Tuple[str, float, float], ...] = (
    ("A+", 95, 5.0), ("A", 90, 4.75), ("B+", 85, 4.5), ("B", 80, 4.0), ("C+", 75, 3.5),
    ("C", 70, 3.0), ("D+", 65, 2.5), ("D", 60, 2.0), ("F", 0, 1.0),
)
GRADE_POINTS: Dict[str, float] = {g: p for g, _lo, p in GRADE_SCALE}
GRADE_POINTS["DN"] = 1.0           # denied the final exam for absence: counts as F
FAILING = {"F", "DN"}
# Grades that carry no points and do not count in the GPA.
NON_GPA = {"W": "Withdrawn", "IP": "In progress", "IC": "Incomplete", "TR": "Transfer credit", "P": "Pass"}
ALL_GRADES = tuple(GRADE_POINTS) + tuple(NON_GPA)
PASS_GPA = 2.0                     # minimum cumulative GPA for good standing and graduation


def letter_for(total: float) -> str:
    """Letter grade for a total out of 100 (95+ A+, 90 A, 85 B+ ... below 60 F)."""
    t = float(total)
    if not 0 <= t <= 100:
        raise SisError("A total must be between 0 and 100.")
    for letter, low, _pts in GRADE_SCALE:
        if t >= low:
            return letter
    return "F"  # pragma: no cover


def standing_for(gpa: Optional[float]) -> str:
    """Academic standing for a cumulative GPA out of 5."""
    if gpa is None:
        return "New student"
    if gpa >= 4.5:
        return "Excellent"
    if gpa >= 3.75:
        return "Very good"
    if gpa >= 2.75:
        return "Good"
    if gpa >= PASS_GPA:
        return "Pass"
    return "Academic warning"


# Registration periods, opened relative to the term dates (days).
PERIODS: Tuple[Tuple[str, str], ...] = (
    ("registration", "Registration"),
    ("add_drop", "Add / drop"),
    ("withdrawal", "Course withdrawal (W)"),
    ("exams", "Final exams"),
    ("grade_entry", "Final grades due"),
)
PERIOD_NAMES = dict(PERIODS)

EXAM_SLOTS = ("08:00 - 10:00", "11:00 - 13:00", "14:00 - 16:00")

# ---------------------------------------------------------------------------
# Fees (simulated)
# ---------------------------------------------------------------------------

FEE_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "Government sponsored": {"tuition": 0.0, "scholarship": 0.0,
                             "note": "Saudi regular student: no tuition, only service and lab fees."},
    "Self-funded (parallel program)": {"tuition": 1100.0, "scholarship": 0.0,
                                       "note": "Tuition of SAR 1,100 per credit hour."},
    "International scholarship": {"tuition": 1100.0, "scholarship": 1.0,
                                  "note": "Tuition covered in full by a university scholarship."},
}
DEFAULT_FEE_CATEGORY = "Government sponsored"
SERVICE_FEE = 150.0               # per term: student services, ID card, e-services
LAB_FEE = 75.0                    # per lab course
PAYMENT_METHODS = ("Mada card", "Visa / Mastercard", "Apple Pay", "SADAD bill", "Bank transfer")
CARD_METHODS = ("Mada card", "Visa / Mastercard")
FINANCIAL_HOLD_MIN = 1.0          # overdue amount that blocks registration (SAR)

# ---------------------------------------------------------------------------
# Student requests (forms)
# ---------------------------------------------------------------------------

# kind -> (needs a course, routed to, description)
REQUEST_KINDS: Dict[str, Tuple[bool, str, str]] = {
    "Absence excuse": (True, "Instructor", "Excuse an absence from class (medical or official leave)."),
    "Make-up exam": (True, "Instructor", "Ask for a make-up of a missed midterm or quiz."),
    "Grade appeal": (True, "Instructor", "Ask the instructor to review a published final grade."),
    "Course withdrawal": (True, "Registrar", "Withdraw from one course with a W after the add/drop week."),
    "Exam conflict": (True, "Registrar", "Two final exams at the same time or three on one day."),
    "Term withdrawal": (False, "Registrar", "Withdraw from every course of the term (W on all courses)."),
    "Credit overload": (False, "Registrar", "Register up to 24 credits this term."),
    "Change of program": (False, "Registrar", "Move to another CCSIT program (write the program code)."),
    "Official transcript": (False, "Registrar", "A stamped transcript for a job, scholarship or university."),
}
OVERLOAD_CREDITS = 24
WARNING_MAX_CREDITS = 14          # most a student on academic warning may register


class SisError(ValueError):
    """Rejected input or action; the message is safe to show to the user."""


class SisPermissionError(PermissionError):
    """The acting user may not do this."""


_GRADE_SOURCES: Dict[str, Callable[[Any, int], Dict[int, float]]] = {}


def register_grade_source(name: str, fn: Callable[[Any, int], Dict[int, float]]) -> None:
    """Adds a provider of final totals, e.g. the LMS gradebook: ``fn(db, course_id) -> {user_id: total}``."""
    _GRADE_SOURCES[name] = fn


def grade_sources() -> Dict[str, Callable[[Any, int], Dict[int, float]]]:
    sources = dict(_GRADE_SOURCES)
    try:
        lms = importlib.import_module(f"{__package__}.lms")
        fn = getattr(lms, "final_totals", None)
        if callable(fn):
            sources.setdefault("LMS gradebook", fn)
    except ImportError:
        pass
    return sources


def term_name_for(code: str) -> str:
    """'2025-2' -> 'Second Semester 2025/2026'."""
    try:
        year, n = (int(x) for x in code.split("-"))
    except ValueError:
        return code
    if year == 0:
        return "Earlier studies"
    name = {1: TERM_NAMES[1], 2: TERM_NAMES[2], 3: "Summer Semester"}.get(n, f"Term {n}")
    return f"{name} {year}/{year + 1}"


def luhn_ok(number: str) -> bool:
    digits = [int(d) for d in number]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def money(amount: float) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}SAR {abs(amount):,.2f}"


@dataclass
class ExamReport:
    term_id: int
    placed: int = 0
    unplaced: List[str] = field(default_factory=list)
    days: int = 0
    students_with_two_a_day: int = 0

    def summary(self) -> str:
        text = f"{self.placed} final exams scheduled over {self.days} days with no student clashes"
        if self.students_with_two_a_day:
            text += f"; {self.students_with_two_a_day} students have two exams on one day"
        if self.unplaced:
            text += f"; {len(self.unplaced)} could not be placed ({', '.join(self.unplaced[:5])})"
        return text + "."


def _now() -> str:
    return datetime.datetime.now().isoformat(sep=" ", timespec="seconds")


def _d(value: Any) -> datetime.date:
    return value if isinstance(value, datetime.date) else datetime.date.fromisoformat(str(value)[:10])


class SisService:
    """The student information system for one database."""

    def __init__(self, db, academics: Optional[AcademicService] = None):
        self.db = db
        self.conn = db.conn
        self._lock = db._lock
        self.academics = academics or AcademicService(db)
        ensure_sis_tables(db)

    # ------------------------------------------------------------- helpers
    def _audit(self, event: str, user_id: int, details: str) -> None:
        self.conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, ?, ?)",
            (event, user_id, details[:255]))

    def notify(self, user_id: int, message: str) -> None:
        with self._lock:
            self.conn.execute("INSERT INTO sis_notifications (user_id, message, created_at) VALUES (?, ?, ?)",
                              (user_id, message[:400], _now()))

    @staticmethod
    def _uid(user: Dict[str, Any]) -> int:
        try:
            return int((user or {})["user_id"])
        except (KeyError, TypeError, ValueError):
            raise SisError("Sign in first.")

    def _user_row(self, user_id: int) -> Dict[str, Any]:
        with self._lock:
            row = self.conn.execute("SELECT user_id, username, full_name, role FROM users WHERE user_id = ?",
                                    (user_id,)).fetchone()
        if not row:
            raise SisError(f"User #{user_id} not found.")
        return dict(row)

    def _fresh(self, user: Dict[str, Any]) -> Dict[str, Any]:
        """The user as stored now (role changes take effect at once)."""
        return self._user_row(self._uid(user))

    def is_registrar(self, user: Optional[Dict[str, Any]]) -> bool:
        if not user:
            return False
        try:
            u = self._fresh(user)
        except SisError:
            return False
        return u["role"] == ADMIN_ROLE or u["username"] in REGISTRAR_USERNAMES

    def is_instructor(self, user: Optional[Dict[str, Any]]) -> bool:
        if not user:
            return False
        try:
            return self._fresh(user)["role"] in ("Faculty", ADMIN_ROLE)
        except SisError:
            return False

    def _require_registrar(self, actor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not self.is_registrar(actor):
            raise SisPermissionError("Only the registrar or an administrator can do this.")
        return self._fresh(actor)

    def _term(self, term_id: int) -> Dict[str, Any]:
        term = self.academics.get_term(term_id)
        if not term:
            raise SisError(f"Term #{term_id} not found.")
        return term

    def _term_by_code(self, code: str) -> Optional[Dict[str, Any]]:
        return next((t for t in self.academics.list_terms() if t["code"] == code), None)

    def _advisor(self) -> AdvisorService:
        return AdvisorService(self.db, self.academics)

    def program(self, user: Dict[str, Any]) -> Program:
        with self._lock:
            row = self.conn.execute("SELECT program FROM student_programs WHERE user_id = ?",
                                    (self._uid(user),)).fetchone()
        return get_program(row["program"] if row else None)

    def students(self, search: str = "") -> List[Dict[str, Any]]:
        """Every student account with program, for the registrar's student lookup."""
        sql = ("SELECT u.user_id, u.username, u.full_name, COALESCE(p.program, '') AS program FROM users u "
               "LEFT JOIN student_programs p ON p.user_id = u.user_id WHERE u.role = 'Student'")
        params: List[Any] = []
        if search.strip():
            sql += " AND (u.username LIKE ? OR u.full_name LIKE ?)"
            params += [f"%{search.strip()}%"] * 2
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql + " ORDER BY u.full_name", params)]

    # ------------------------------------------------------------- periods
    @staticmethod
    def default_periods(term: Dict[str, Any]) -> Dict[str, Tuple[datetime.date, datetime.date]]:
        start, end = _d(term["start_date"]), _d(term["end_date"])
        exams_start = end - datetime.timedelta(days=13)
        return {
            "registration": (start - datetime.timedelta(days=45), start - datetime.timedelta(days=4)),
            "add_drop": (start, start + datetime.timedelta(days=6)),
            "withdrawal": (start + datetime.timedelta(days=7), exams_start - datetime.timedelta(days=8)),
            "exams": (exams_start, end),
            "grade_entry": (exams_start, end + datetime.timedelta(days=7)),
        }

    def periods(self, term_id: int) -> Dict[str, Tuple[datetime.date, datetime.date]]:
        """{period: (opens, closes)} for a term; defaults from the term dates unless the registrar changed them."""
        term = self._term(term_id)
        result = self.default_periods(term)
        with self._lock:
            for r in self.conn.execute("SELECT period, opens_on, closes_on FROM sis_periods WHERE term_id = ?",
                                       (term_id,)):
                result[r["period"]] = (_d(r["opens_on"]), _d(r["closes_on"]))
        return result

    def set_period(self, actor: Dict[str, Any], term_id: int, period: str, opens: Any, closes: Any) -> None:
        admin = self._require_registrar(actor)
        self._store_period(term_id, period, opens, closes)
        with self._lock:
            self._audit("SIS_PERIOD_CHANGED", admin["user_id"],
                        f"{self._term(term_id)['name']}: {PERIOD_NAMES[period]} {opens} to {closes}")

    def _store_period(self, term_id: int, period: str, opens: Any, closes: Any) -> None:
        if period not in PERIOD_NAMES:
            raise SisError(f"Unknown period '{period}'.")
        try:
            o, c = _d(opens), _d(closes)
        except ValueError:
            raise SisError("Dates must look like 2026-12-31.")
        if o > c:
            raise SisError("A period can't close before it opens.")
        self._term(term_id)
        with self._lock:
            self.conn.execute("INSERT OR REPLACE INTO sis_periods (term_id, period, opens_on, closes_on) "
                              "VALUES (?, ?, ?, ?)", (term_id, period, o.isoformat(), c.isoformat()))

    def period_open(self, term_id: int, period: str, today: Optional[datetime.date] = None) -> bool:
        o, c = self.periods(term_id)[period]
        return o <= (today or datetime.date.today()) <= c

    def registration_window(self, term_id: int, today: Optional[datetime.date] = None) -> Tuple[str, str]:
        """(state, sentence) where state is 'registration', 'add_drop', 'withdrawal', 'upcoming' or 'closed'."""
        day = today or datetime.date.today()
        p = self.periods(term_id)
        fmt = "%a %d %b %Y"
        for key in ("registration", "add_drop"):
            o, c = p[key]
            if o <= day <= c:
                return key, f"{PERIOD_NAMES[key]} is open until {c:{fmt}}."
        o, c = p["withdrawal"]
        if o <= day <= c:
            return "withdrawal", (f"Add and drop closed on {p['add_drop'][1]:{fmt}}. You can still withdraw from a "
                                  f"course with a W until {c:{fmt}}.")
        if day < p["registration"][0]:
            return "upcoming", f"Registration opens on {p['registration'][0]:{fmt}}."
        if day < p["add_drop"][0]:
            return "upcoming", f"Registration closed. Add / drop opens on {p['add_drop'][0]:{fmt}}."
        return "closed", "Registration, add / drop and withdrawal are closed for this term."

    # -------------------------------------------------------------- holds
    def max_credits(self, user: Dict[str, Any], term_id: int) -> int:
        uid = self._uid(user)
        with self._lock:
            row = self.conn.execute("SELECT max_credits FROM sis_credit_overrides WHERE user_id = ? AND term_id = ?",
                                    (uid, term_id)).fetchone()
        if row:
            return int(row["max_credits"])
        if self.standing(user)["standing"] == "Academic warning":
            return WARNING_MAX_CREDITS
        return DEFAULT_MAX_CREDITS

    def holds(self, user: Dict[str, Any], today: Optional[datetime.date] = None) -> List[Tuple[str, str]]:
        """[(kind, explanation)] of holds that block registration."""
        out: List[Tuple[str, str]] = []
        overdue = self.overdue(user, today)
        if overdue >= FINANCIAL_HOLD_MIN:
            out.append(("Financial hold", f"{money(overdue)} is overdue. Pay it under Fees to register."))
        st = self.standing(user)
        if st["dismissed"]:
            out.append(("Academic hold", "Three academic warnings in a row. See the registrar before registering."))
        return out

    def registration_block(self, user: Dict[str, Any], term_id: int,
                           today: Optional[datetime.date] = None) -> Optional[str]:
        """Why this student can't add courses in ``term_id`` now, or None. Used by the Study Planner too."""
        if self.is_registrar(user):
            return None
        state, text = self.registration_window(term_id, today)
        if state not in ("registration", "add_drop"):
            return text
        hold = self.holds(user, today)
        if hold:
            return f"{hold[0][0]}: {hold[0][1]}"
        return None

    # -------------------------------------------------------------- seats
    def seat_limit(self, course_id: int) -> int:
        with self._lock:
            row = self.conn.execute("SELECT seat_limit FROM sis_seat_limits WHERE course_id = ?", (course_id,)).fetchone()
            if row:
                return int(row["seat_limit"])
            c = self.conn.execute(
                """SELECT c.enrolled, MAX(f.capacity) AS cap FROM courses c
                   LEFT JOIN course_meetings m ON m.course_id = c.course_id
                   LEFT JOIN facilities f ON f.facility_id = m.facility_id WHERE c.course_id = ?
                   GROUP BY c.course_id, c.enrolled""",
                (course_id,)).fetchone()
        return int(max(c["cap"] or 0, c["enrolled"] or 0)) if c else 0

    def set_seat_limit(self, actor: Dict[str, Any], course_id: int, limit: int,
                       today: Optional[datetime.date] = None) -> List[str]:
        """Change a section's seats; returns the names of waitlisted students who got a seat."""
        admin = self._require_registrar(actor)
        limit = int(limit)
        if not 0 <= limit <= 500:
            raise SisError("Seats must be between 0 and 500.")
        with self._lock:
            c = self.conn.execute("SELECT course_code, section FROM courses WHERE course_id = ?", (course_id,)).fetchone()
            if not c:
                raise SisError("Section not found.")
            self.conn.execute("INSERT OR REPLACE INTO sis_seat_limits (course_id, seat_limit) VALUES (?, ?)",
                              (course_id, limit))
            self._audit("SIS_SEATS_CHANGED", admin["user_id"], f"{c['course_code']}-{c['section']}: {limit} seats")
        return self.promote_waitlist(course_id, today)

    def taken(self, course_id: int) -> int:
        with self._lock:
            return self.conn.execute("SELECT COUNT(*) FROM registrations WHERE course_id = ?", (course_id,)).fetchone()[0]

    def sections(self, term_id: int, search: str = "") -> List[Dict[str, Any]]:
        """Every section of a term with schedule, rooms, seats, seats left and waitlist length."""
        secs = self._advisor().sections(term_id)
        with self._lock:
            waiting = {r["course_id"]: r["n"] for r in self.conn.execute(
                "SELECT course_id, COUNT(*) AS n FROM sis_waitlist WHERE term_id = ? AND status = 'Waiting' "
                "GROUP BY course_id", (term_id,))}
        needle = search.strip().lower()
        rows = []
        for code in sorted(secs):
            for s in secs[code]:
                if needle and needle not in f"{code} {s['title']} {s['instructor']}".lower() \
                        and needle.replace(" ", "") not in code.lower().replace(" ", ""):
                    continue
                s = dict(s)
                s["waitlist"] = waiting.get(s["course_id"], 0)
                s["credits"] = credits_of(code, s["kind"])
                rows.append(s)
        return rows

    # -------------------------------------------------------- registration
    def _section(self, course_id: int) -> Dict[str, Any]:
        with self._lock:
            row = self.conn.execute("SELECT * FROM courses WHERE course_id = ?", (course_id,)).fetchone()
        if not row:
            raise SisError("Section not found.")
        return dict(row)

    def _check_add(self, user: Dict[str, Any], course_id: int, today: Optional[datetime.date],
                   ignore_seats: bool = False) -> Dict[str, Any]:
        """Every rule for adding a section except seats; returns the section."""
        self._uid(user)
        sec = self._section(course_id)
        term = self._term(sec["term_id"])
        code = sec["course_code"]
        block = self.registration_block(user, term["term_id"], today)
        if block:
            raise SisError(block)
        adv = self._advisor()
        program = adv.program(user)
        done, satisfied, now = adv._status(user, term)
        if code in now:
            raise SisError(f"You are already registered for {code} this term.")
        if code in done:
            raise SisError(f"You have already passed {code}.")
        course = lookup(code, program)
        if course and course.slot:
            raise SisError("That is an elective slot; register an elective course instead.")
        missing = [p for p in (course.prereqs if course else ()) if p not in satisfied]
        if missing and not self.is_registrar(user):
            raise SisError(f"{code} needs {', '.join(missing)} first.")
        sections = adv.sections(term["term_id"])
        mine = next((s for s in sections.get(code, []) if s["course_id"] == course_id), None)
        if mine is None:
            raise SisError(f"{code}-{sec['section']} has no room and time yet.")
        busy = {}
        for r in adv.registrations(user, term["term_id"]):
            for m in r["meetings"]:
                busy[m] = r["course_code"]
        clash = sorted({busy[m] for m in mine["meetings"] if m in busy})
        if clash:
            raise SisError(f"{code}-{sec['section']} clashes with {', '.join(clash)}.")
        used = sum(r["credits"] for r in adv.registrations(user, term["term_id"]))
        cr = credits_of(code, sec["kind"])
        limit = self.max_credits(user, term["term_id"])
        if used + cr > limit:
            raise SisError(f"Adding {code} would make {used + cr} credits; your limit this term is {limit}.")
        mine["credits"] = cr
        mine["term"] = term
        return mine

    def register(self, user: Dict[str, Any], course_id: int, today: Optional[datetime.date] = None,
                 waitlist_if_full: bool = True) -> Dict[str, Any]:
        """Add a section. Returns {"status": "registered" | "waitlisted", "message": ...}."""
        uid = self._uid(user)
        sec = self._check_add(user, course_id, today)
        code, term = sec["course_code"], sec["term"]
        with self._lock:
            if self.taken(course_id) >= self.seat_limit(course_id):
                if not waitlist_if_full:
                    raise SisError(f"{code}-{sec['section']} is full.")
                return self.join_waitlist(user, course_id, today, _checked=True)
            self.conn.execute("INSERT INTO registrations (user_id, course_id, term_id, course_code) VALUES (?, ?, ?, ?)",
                              (uid, course_id, term["term_id"], code))
            self.conn.execute("UPDATE sis_waitlist SET status = 'Removed', note = 'Registered in another section' "
                              "WHERE user_id = ? AND term_id = ? AND course_code = ? AND status = 'Waiting'",
                              (uid, term["term_id"], code))
            self._audit("SIS_REGISTERED", uid, f"{term['name']}: {code}-{sec['section']}")
        self.assess_term(user, term["term_id"])
        return {"status": "registered", "message": f"Registered for {code}-{sec['section']} ({sec['schedule']})."}

    def join_waitlist(self, user: Dict[str, Any], course_id: int, today: Optional[datetime.date] = None,
                      _checked: bool = False) -> Dict[str, Any]:
        uid = self._uid(user)
        sec = self._section(course_id) if _checked else self._check_add(user, course_id, today)
        term_id = sec["term_id"]
        with self._lock:
            row = self.conn.execute("SELECT waitlist_id FROM sis_waitlist WHERE user_id = ? AND course_id = ? "
                                    "AND status = 'Waiting'", (uid, course_id)).fetchone()
            if row:
                raise SisError("You are already on this waitlist.")
            self.conn.execute("INSERT INTO sis_waitlist (user_id, course_id, term_id, course_code, added_at) "
                              "VALUES (?, ?, ?, ?, ?)", (uid, course_id, term_id, sec["course_code"], _now()))
            pos = self.waitlist_position(uid, course_id)
            self._audit("SIS_WAITLISTED", uid, f"{sec['course_code']}-{sec['section']} position {pos}")
        return {"status": "waitlisted",
                "message": f"{sec['course_code']}-{sec['section']} is full. You are number {pos} on the waitlist; "
                           "you will be registered automatically when a seat frees up."}

    def waitlist_position(self, user_id: int, course_id: int) -> int:
        with self._lock:
            ids = [r[0] for r in self.conn.execute(
                "SELECT user_id FROM sis_waitlist WHERE course_id = ? AND status = 'Waiting' ORDER BY waitlist_id",
                (course_id,))]
        return ids.index(user_id) + 1 if user_id in ids else 0

    def my_waitlists(self, user: Dict[str, Any], term_id: Optional[int] = None) -> List[Dict[str, Any]]:
        uid = self._uid(user)
        sql = ("SELECT w.*, c.section, c.title FROM sis_waitlist w JOIN courses c ON c.course_id = w.course_id "
               "WHERE w.user_id = ? AND w.status = 'Waiting'")
        params: List[Any] = [uid]
        if term_id is not None:
            sql += " AND w.term_id = ?"
            params.append(term_id)
        with self._lock:
            rows = [dict(r) for r in self.conn.execute(sql + " ORDER BY w.added_at", params)]
        for r in rows:
            r["position"] = self.waitlist_position(uid, r["course_id"])
        return rows

    def leave_waitlist(self, user: Dict[str, Any], waitlist_id: int) -> None:
        uid = self._uid(user)
        with self._lock:
            cur = self.conn.execute("UPDATE sis_waitlist SET status = 'Removed', note = 'Left the waitlist' "
                                    "WHERE waitlist_id = ? AND user_id = ? AND status = 'Waiting'", (waitlist_id, uid))
            if not cur.rowcount:
                raise SisError("That waitlist entry was not found.")
            self._audit("SIS_WAITLIST_LEFT", uid, f"waitlist #{waitlist_id}")

    def waitlist(self, course_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT w.*, u.full_name, u.username FROM sis_waitlist w JOIN users u ON u.user_id = w.user_id "
                "WHERE w.course_id = ? AND w.status = 'Waiting' ORDER BY w.waitlist_id", (course_id,))]

    def promote_waitlist(self, course_id: int, today: Optional[datetime.date] = None) -> List[str]:
        """Fill free seats from the waitlist, in order. Students who no longer fit are skipped."""
        promoted: List[str] = []
        sec = self._section(course_id)
        for w in self.waitlist(course_id):
            if self.taken(course_id) >= self.seat_limit(course_id):
                break
            student = self._user_row(w["user_id"])
            try:
                # the period was open when they joined; seats are what we wait for, the rest must still hold
                checked = self._check_add(student, course_id, today) if not self.is_registrar(student) else None
            except SisError as exc:
                if "closed" in str(exc).lower() or "opens" in str(exc).lower():
                    break  # outside registration: keep the queue as it is
                with self._lock:
                    self.conn.execute("UPDATE sis_waitlist SET status = 'Skipped', note = ? WHERE waitlist_id = ?",
                                      (str(exc)[:200], w["waitlist_id"]))
                self.notify(w["user_id"], f"A seat opened in {sec['course_code']}-{sec['section']} but you were "
                                          f"skipped: {exc}")
                continue
            with self._lock:
                self.conn.execute("INSERT INTO registrations (user_id, course_id, term_id, course_code) "
                                  "VALUES (?, ?, ?, ?)", (w["user_id"], course_id, sec["term_id"], sec["course_code"]))
                self.conn.execute("UPDATE sis_waitlist SET status = 'Enrolled', note = ? WHERE waitlist_id = ?",
                                  (f"Registered {_now()[:16]}", w["waitlist_id"]))
                self._audit("SIS_WAITLIST_PROMOTED", w["user_id"], f"{sec['course_code']}-{sec['section']}")
            self.notify(w["user_id"], f"Good news: a seat opened and you are now registered for "
                                      f"{sec['course_code']}-{sec['section']} {sec['title']}.")
            self.assess_term(student, sec["term_id"])
            promoted.append(student["full_name"])
            del checked
        return promoted

    def drop(self, user: Dict[str, Any], registration_id: int, today: Optional[datetime.date] = None,
             force: bool = False) -> Dict[str, Any]:
        """Drop a course during registration or add/drop; after that, withdraw with a W until the deadline."""
        uid = self._uid(user)
        with self._lock:
            row = self.conn.execute(
                "SELECT r.*, c.section, c.title, c.kind FROM registrations r JOIN courses c ON c.course_id = r.course_id "
                "WHERE r.registration_id = ? AND r.user_id = ?", (registration_id, uid)).fetchone()
        if not row:
            raise SisError("That registration was not found.")
        row = dict(row)
        term = self._term(row["term_id"])
        state, text = self.registration_window(term["term_id"], today)
        staff = self.is_registrar(user)
        if state in ("registration", "add_drop") or (staff and not force):
            with self._lock:
                self.conn.execute("DELETE FROM registrations WHERE registration_id = ?", (registration_id,))
                self._audit("SIS_DROPPED", uid, f"{term['name']}: {row['course_code']}-{row['section']}")
            self.assess_term(user, term["term_id"])
            self.promote_waitlist(row["course_id"], today)
            return {"status": "dropped", "course_code": row["course_code"],
                    "message": f"Dropped {row['course_code']}. Your fees were updated."}
        if state == "withdrawal" or force:
            self._withdraw(uid, row, term, "Withdrawn by the student" if not force else "Withdrawal approved")
            self.promote_waitlist(row["course_id"], today)
            return {"status": "withdrawn", "course_code": row["course_code"],
                    "message": f"Withdrew from {row['course_code']}. It shows as W on your transcript and does not "
                               "count in your GPA."}
        raise SisError(text + " Ask the registrar with a Course withdrawal request.")

    def _withdraw(self, uid: int, reg: Dict[str, Any], term: Dict[str, Any], note: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM registrations WHERE registration_id = ?", (reg["registration_id"],))
            self.conn.execute(
                "INSERT OR REPLACE INTO sis_grades (user_id, term_code, term_name, course_code, title, credits, "
                "course_id, grade, status, source, updated_at, published_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'W', 'Published', 'Registrar', ?, ?)",
                (uid, term["code"], term["name"], reg["course_code"], reg["title"],
                 credits_of(reg["course_code"], reg.get("kind") or "Lecture"), reg["course_id"], _now(), _now()))
            self._audit("SIS_WITHDRAWN", uid, f"{term['name']}: {reg['course_code']} ({note})")

    def schedule(self, user: Dict[str, Any], term_id: int) -> List[Dict[str, Any]]:
        return self._advisor().registrations(user, term_id)

    # --------------------------------------------------------- transcript
    def _attempts(self, uid: int) -> List[Dict[str, Any]]:
        """Every course attempt: SIS grade rows, older passed courses, and current registrations (IP)."""
        with self._lock:
            rows = [dict(r) for r in self.conn.execute(
                "SELECT * FROM sis_grades WHERE user_id = ? ORDER BY term_code, course_code", (uid,))]
            known = {r["course_code"] for r in rows}
            older = self.conn.execute("SELECT course_code, grade FROM completed_courses WHERE user_id = ?",
                                      (uid,)).fetchall()
            regs = self.conn.execute(
                """SELECT r.course_code, r.course_id, c.title, c.kind, t.code, t.name FROM registrations r
                   JOIN courses c ON c.course_id = r.course_id JOIN terms t ON t.term_id = r.term_id
                   WHERE r.user_id = ?""", (uid,)).fetchall()
        for o in older:
            if o["course_code"] in known:
                continue
            course = lookup(o["course_code"])
            grade = o["grade"] if o["grade"] in GRADE_POINTS or o["grade"] in NON_GPA else "P"
            rows.append({"term_code": "0000-0", "term_name": "Earlier studies", "course_code": o["course_code"],
                         "title": course.title if course else "", "credits": credits_of(o["course_code"]),
                         "grade": grade, "status": "Published", "source": "Study Planner", "total": None})
        graded = {(r["term_code"], r["course_code"]) for r in rows}
        for r in regs:
            if (r["code"], r["course_code"]) in graded:
                # a grade exists; show it only once it is published
                continue
            rows.append({"term_code": r["code"], "term_name": r["name"], "course_code": r["course_code"],
                         "title": r["title"], "credits": credits_of(r["course_code"], r["kind"]),
                         "grade": "IP", "status": "Registered", "source": "", "total": None,
                         "course_id": r["course_id"]})
        # grades that are not published yet show as in progress
        for r in rows:
            if r["status"] in ("Draft", "Submitted"):
                r["grade_hidden"] = r["grade"]
                r["grade"] = "IP"
        rows.sort(key=lambda r: (r["term_code"], r["course_code"]))
        return rows

    @staticmethod
    def _gpa(attempts: Iterable[Dict[str, Any]]) -> Tuple[Optional[float], int, float]:
        """(gpa, attempted credits, points) of graded attempts."""
        cr, pts = 0, 0.0
        for a in attempts:
            if a["grade"] in GRADE_POINTS:
                cr += int(a["credits"])
                pts += GRADE_POINTS[a["grade"]] * int(a["credits"])
        return (round(pts / cr, 2) if cr else None), cr, pts

    def transcript(self, user: Dict[str, Any]) -> Dict[str, Any]:
        """Terms with courses, term GPA, cumulative GPA and standing; the latest attempt of a course counts."""
        uid = self._uid(user)
        attempts = self._attempts(uid)
        terms: List[Dict[str, Any]] = []
        latest: Dict[str, Dict[str, Any]] = {}
        warnings_in_row = 0
        for code in sorted({a["term_code"] for a in attempts}):
            rows = [a for a in attempts if a["term_code"] == code]
            term_gpa, term_att, _ = self._gpa(rows)
            for a in rows:
                if a["grade"] in GRADE_POINTS:
                    latest[a["course_code"]] = a
            cum, cum_att, cum_pts = self._gpa(latest.values())
            earned_term = sum(int(a["credits"]) for a in rows if a["grade"] in GRADE_POINTS and a["grade"] not in FAILING
                              or a["grade"] in ("TR", "P"))
            in_progress = any(a["grade"] == "IP" for a in rows)
            standing = standing_for(cum) if term_gpa is not None else ""
            if term_gpa is not None and code != "0000-0":
                warnings_in_row = warnings_in_row + 1 if standing == "Academic warning" else 0
            honours = bool(term_gpa is not None and term_gpa >= 4.5 and term_att >= 12)
            terms.append({"term_code": code, "term_name": rows[0]["term_name"], "courses": rows,
                          "term_gpa": term_gpa, "term_credits": term_att, "earned": earned_term,
                          "cum_gpa": cum, "cum_credits": cum_att, "standing": standing,
                          "honours": honours, "in_progress": in_progress, "warnings_in_row": warnings_in_row})
        cum, cum_att, cum_pts = self._gpa(latest.values())
        earned = sum(int(a["credits"]) for a in latest.values() if a["grade"] not in FAILING)
        earned += sum(int(a["credits"]) for a in attempts if a["grade"] in ("TR", "P"))
        registered = sum(int(a["credits"]) for a in attempts if a["grade"] == "IP")
        return {"terms": terms, "gpa": cum, "attempted": cum_att, "points": round(cum_pts, 2), "earned": earned,
                "in_progress": registered, "standing": standing_for(cum),
                "warnings_in_row": warnings_in_row, "dismissed": warnings_in_row >= 3}

    def standing(self, user: Dict[str, Any]) -> Dict[str, Any]:
        t = self.transcript(user)
        return {"gpa": t["gpa"], "standing": t["standing"], "earned": t["earned"],
                "warnings_in_row": t["warnings_in_row"], "dismissed": t["dismissed"]}

    def transcript_html(self, user: Dict[str, Any], official: bool = False) -> str:
        """A printable transcript (open it in a browser and print to PDF)."""
        import html

        u = self._fresh(user)
        t = self.transcript(user)
        prog = self.program(user)
        esc = html.escape
        parts = [
            "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Transcript</title><style>",
            "body{font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#0f172a;margin:32px;font-size:13px}",
            "h1{font-size:20px;margin:0}h2{font-size:14px;margin:22px 0 6px;color:#1d4ed8}",
            "table{border-collapse:collapse;width:100%}td,th{padding:5px 8px;border-bottom:1px solid #e2e8f0;"
            "text-align:left}th{background:#f1f5f9;font-size:12px;color:#475569}.r{text-align:right}",
            ".muted{color:#64748b}.box{display:flex;gap:28px;margin:14px 0}.box div b{display:block;font-size:18px}",
            "</style></head><body>",
            "<h1>Imam Abdulrahman Bin Faisal University</h1>",
            "<div class='muted'>College of Computer Science and Information Technology · Deanship of Admission and "
            f"Registration</div><h2>{'Official' if official else 'Unofficial'} academic transcript</h2>",
            f"<p><b>{esc(u['full_name'])}</b> · Student ID {esc(u['username'])} · {esc(prog.label)}</p>",
            "<div class='box'>",
            f"<div>Cumulative GPA<b>{t['gpa'] if t['gpa'] is not None else '-'} / 5</b></div>",
            f"<div>Credits earned<b>{t['earned']}</b></div>",
            f"<div>In progress<b>{t['in_progress']}</b></div>",
            f"<div>Standing<b>{esc(t['standing'])}</b></div></div>",
        ]
        for term in t["terms"]:
            parts.append(f"<h2>{esc(term['term_name'])}</h2><table><tr><th>Course</th><th>Title</th>"
                         "<th class='r'>Credits</th><th>Grade</th><th class='r'>Points</th></tr>")
            for c in term["courses"]:
                pts = GRADE_POINTS.get(c["grade"])
                parts.append(f"<tr><td>{esc(c['course_code'])}</td><td>{esc(c['title'] or '')}</td>"
                             f"<td class='r'>{c['credits']}</td><td>{esc(c['grade'])}</td>"
                             f"<td class='r'>{'' if pts is None else format(pts * int(c['credits']), '.2f')}</td></tr>")
            gpa = "-" if term["term_gpa"] is None else term["term_gpa"]
            cum = "-" if term["cum_gpa"] is None else term["cum_gpa"]
            parts.append(f"</table><div class='muted'>Term GPA {gpa} · Cumulative GPA {cum} · "
                         f"{esc(term['standing'])}{' · Honours list' if term['honours'] else ''}</div>")
        parts.append("<p class='muted'>Grade points: A+ 5.0, A 4.75, B+ 4.5, B 4.0, C+ 3.5, C 3.0, D+ 2.5, D 2.0, "
                     "F 1.0. W = withdrawn, IP = in progress. Generated "
                     f"{datetime.date.today():%d %B %Y}.</p></body></html>")
        return "".join(parts)

    # -------------------------------------------------------- degree audit
    @staticmethod
    def _category(code: str, title: str, year: int) -> str:
        prefix = code.split(" ")[0]
        low = title.lower()
        if is_elective_slot(code):
            return "Major electives"
        if "cooperative" in low or "co-op" in low or "graduation project" in low or "training" in low:
            return "Co-op and graduation project"
        if prefix in ("ARAB", "ISLM", "ENGL", "HIST", "BUS", "BIOL"):
            return "University requirements"
        if prefix in ("MATH", "STAT", "PHYS"):
            return "Mathematics and science"
        if year == 1:
            return "College requirements"
        return "Major requirements"

    def degree_audit(self, user: Dict[str, Any]) -> Dict[str, Any]:
        """Requirement groups of the student's plan with what is done, in progress and left."""
        program = self.program(user)
        t = self.transcript(user)
        best: Dict[str, Dict[str, Any]] = {}
        for term in t["terms"]:
            for c in term["courses"]:
                if c["grade"] in GRADE_POINTS and c["grade"] not in FAILING or c["grade"] in ("TR", "P"):
                    best[c["course_code"]] = c
                elif c["grade"] == "IP" and c["course_code"] not in best:
                    best[c["course_code"]] = c
        passed = {k for k, v in best.items() if v["grade"] != "IP"}
        filled = program.filled_slots(set(best))
        groups: Dict[str, Dict[str, Any]] = {}
        for code, course in program.courses.items():
            cat = self._category(code, course.title, course.year)
            g = groups.setdefault(cat, {"name": cat, "required": 0, "done": 0, "in_progress": 0, "courses": []})
            g["required"] += course.credits
            by = filled.get(code) if course.slot else code
            row = best.get(by) if by else None
            if row and row["grade"] != "IP":
                status, grade = "Done", row["grade"]
                g["done"] += course.credits
            elif row:
                status, grade = "In progress", "IP"
                g["in_progress"] += course.credits
            else:
                status, grade = "Remaining", ""
            g["courses"].append({"course_code": code, "title": course.title, "credits": course.credits,
                                 "year": course.year, "status": status, "grade": grade,
                                 "filled_by": by if course.slot and by else ""})
        order = ["University requirements", "Mathematics and science", "College requirements",
                 "Major requirements", "Major electives", "Co-op and graduation project"]
        out = [groups[k] for k in order if k in groups]
        required = program.total_credits
        done = sum(g["done"] for g in out)
        ip = sum(g["in_progress"] for g in out)
        remaining = [c["course_code"] for g in out for c in g["courses"] if c["status"] == "Remaining"]
        gpa_ok = t["gpa"] is None or t["gpa"] >= PASS_GPA
        try:
            plan = self._advisor().study_plan(user)
            grad = plan.graduation.label if plan.graduation else ""
        except Exception:  # pragma: no cover - planning is best effort here
            grad = ""
        return {"program": program.label, "required": required, "done": done, "in_progress": ip,
                "percent": round(100 * done / required) if required else 0, "groups": out,
                "remaining": remaining, "gpa": t["gpa"], "gpa_ok": gpa_ok,
                "can_graduate": not remaining and gpa_ok and ip == 0, "expected_graduation": grad,
                "outside_plan": sorted(c for c in passed if c not in program.courses and c not in filled.values())}

    # ------------------------------------------------------------- fees
    def fee_category(self, user: Dict[str, Any]) -> str:
        with self._lock:
            row = self.conn.execute("SELECT category FROM sis_fee_profiles WHERE user_id = ?",
                                    (self._uid(user),)).fetchone()
        return row["category"] if row else DEFAULT_FEE_CATEGORY

    def set_fee_category(self, actor: Dict[str, Any], user_id: int, category: str) -> None:
        admin = self._require_registrar(actor)
        if category not in FEE_CATEGORIES:
            raise SisError(f"Unknown fee category '{category}'.")
        with self._lock:
            self.conn.execute("INSERT OR REPLACE INTO sis_fee_profiles (user_id, category) VALUES (?, ?)",
                              (user_id, category))
            self._audit("SIS_FEE_CATEGORY", admin["user_id"], f"user #{user_id}: {category}")
        for term in self.academics.list_terms():
            self.assess_term({"user_id": user_id}, term["term_id"])

    def assess_term(self, user: Dict[str, Any], term_id: int) -> float:
        """(Re)compute the automatic charges of a term from the registered and withdrawn courses."""
        uid = self._uid(user)
        term = self._term(term_id)
        with self._lock:
            role = self.conn.execute("SELECT role FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not role or role["role"] != "Student":
                return 0.0
            regs = self.conn.execute(
                "SELECT r.course_code, c.kind FROM registrations r JOIN courses c ON c.course_id = r.course_id "
                "WHERE r.user_id = ? AND r.term_id = ?", (uid, term_id)).fetchall()
            withdrawn = self.conn.execute(
                "SELECT g.course_code, COALESCE(c.kind, 'Lecture') AS kind FROM sis_grades g "
                "LEFT JOIN courses c ON c.course_id = g.course_id WHERE g.user_id = ? AND g.term_code = ? "
                "AND g.grade = 'W'", (uid, term["code"])).fetchall()
            courses = list(regs) + list(withdrawn)
            cat = FEE_CATEGORIES[self.fee_category(user)]
            due = self.periods(term_id)["add_drop"][1].isoformat()
            self.conn.execute("DELETE FROM sis_charges WHERE user_id = ? AND term_code = ? AND auto = 1",
                              (uid, term["code"]))
            if not courses:
                return 0.0
            credits = sum(credits_of(c["course_code"], c["kind"]) for c in courses)
            labs = sum(1 for c in courses if c["kind"] == "Lab")
            lines: List[Tuple[str, str, float]] = []
            if cat["tuition"]:
                lines.append(("Tuition", f"Tuition, {credits} credit hours x {money(cat['tuition'])}",
                              credits * cat["tuition"]))
                if cat["scholarship"]:
                    lines.append(("Scholarship", "University scholarship",
                                  -credits * cat["tuition"] * cat["scholarship"]))
            lines.append(("Fees", "Student services and e-services fee", SERVICE_FEE))
            if labs:
                lines.append(("Fees", f"Lab and materials fee, {labs} lab course{'s' * (labs != 1)}", labs * LAB_FEE))
            for category, text, amount in lines:
                self.conn.execute(
                    "INSERT INTO sis_charges (user_id, term_code, category, description, amount, due_date, auto, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                    (uid, term["code"], category, f"{term['name']}: {text}", round(amount, 2), due, _now()))
            return round(sum(a for _c, _t, a in lines), 2)

    def add_charge(self, actor: Dict[str, Any], user_id: int, category: str, description: str, amount: float,
                   due_date: Optional[str] = None, term_code: str = "") -> int:
        """A manual charge (fine, housing, parking ...) or, with a negative amount, a waiver or refund."""
        admin = self._require_registrar(actor)
        description = (description or "").strip()
        if not description:
            raise SisError("Describe the charge.")
        try:
            amount = round(float(amount), 2)
        except (TypeError, ValueError):
            raise SisError("The amount must be a number.")
        if amount == 0 or abs(amount) > 100000:
            raise SisError("The amount must be between SAR -100,000 and 100,000 and not zero.")
        due = _d(due_date or datetime.date.today() + datetime.timedelta(days=14)).isoformat()
        self._user_row(user_id)
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO sis_charges (user_id, term_code, category, description, amount, due_date, auto, "
                "created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (user_id, term_code, category or "Other", description[:160], amount, due, _now(), admin["user_id"]))
            self._audit("SIS_CHARGE", admin["user_id"], f"user #{user_id}: {description[:80]} {money(amount)}")
        self.notify(user_id, f"{'A charge' if amount > 0 else 'A credit'} of {money(abs(amount))} was added to your "
                             f"account: {description}.")
        return int(cur.lastrowid)

    def statement(self, user: Dict[str, Any], today: Optional[datetime.date] = None) -> Dict[str, Any]:
        """Charges and payments in date order with a running balance, plus balance, overdue amount and next due date."""
        uid = self._uid(user)
        day = today or datetime.date.today()
        with self._lock:
            charges = [dict(r) for r in self.conn.execute(
                "SELECT * FROM sis_charges WHERE user_id = ? ORDER BY due_date, charge_id", (uid,))]
            payments = [dict(r) for r in self.conn.execute(
                "SELECT * FROM sis_payments WHERE user_id = ? ORDER BY paid_at, payment_id", (uid,))]
        lines = [{"date": c["created_at"][:10], "due": c["due_date"], "kind": c["category"],
                  "description": c["description"], "amount": c["amount"], "ref": f"C{c['charge_id']}"}
                 for c in charges]
        lines += [{"date": p["paid_at"][:10], "due": "", "kind": "Payment",
                   "description": f"Payment by {p['method']}" + (f" ({p['reference']})" if p["reference"] else ""),
                   "amount": -p["amount"], "ref": p["receipt_no"]} for p in payments]
        lines.sort(key=lambda r: (r["date"], r["ref"]))
        running = 0.0
        for line in lines:
            running = round(running + line["amount"], 2)
            line["balance"] = running
        balance = round(sum(c["amount"] for c in charges) - sum(p["amount"] for p in payments), 2)
        overdue = self.overdue(user, day)
        upcoming = sorted({c["due_date"] for c in charges if c["due_date"] >= day.isoformat() and c["amount"] > 0})
        return {"lines": lines, "balance": balance, "overdue": overdue, "category": self.fee_category(user),
                "next_due": upcoming[0] if upcoming and balance > 0 else "",
                "paid": round(sum(p["amount"] for p in payments), 2), "payments": payments}

    def overdue(self, user: Dict[str, Any], today: Optional[datetime.date] = None) -> float:
        """Charges already due minus everything paid (credits count first)."""
        uid = self._uid(user)
        day = (today or datetime.date.today()).isoformat()
        with self._lock:
            due = self.conn.execute("SELECT COALESCE(SUM(amount), 0) FROM sis_charges WHERE user_id = ? AND "
                                    "(due_date < ? OR amount < 0)", (uid, day)).fetchone()[0]
            paid = self.conn.execute("SELECT COALESCE(SUM(amount), 0) FROM sis_payments WHERE user_id = ?",
                                     (uid,)).fetchone()[0]
        return round(max(0.0, due - paid), 2)

    def pay(self, user: Dict[str, Any], amount: float, method: str, card_number: str = "", expiry: str = "",
            cvv: str = "", today: Optional[datetime.date] = None) -> Dict[str, Any]:
        """Simulated payment. Cards are checked (Luhn, expiry, CVV) and only the last 4 digits are kept."""
        uid = self._uid(user)
        day = today or datetime.date.today()
        if method not in PAYMENT_METHODS:
            raise SisError(f"Choose a payment method: {', '.join(PAYMENT_METHODS)}.")
        try:
            amount = round(float(amount), 2)
        except (TypeError, ValueError):
            raise SisError("The amount must be a number.")
        balance = self.statement(user, day)["balance"]
        if amount <= 0:
            raise SisError("The amount must be more than zero.")
        if amount > max(balance, 0) + 0.001:
            raise SisError(f"You can pay at most your balance of {money(max(balance, 0))}.")
        reference = ""
        if method in CARD_METHODS:
            number = re.sub(r"[\s-]", "", card_number or "")
            if not number.isdigit() or not 13 <= len(number) <= 19 or not luhn_ok(number):
                raise SisError("That card number is not valid.")
            m = re.match(r"^(\d{1,2})\s*/\s*(\d{2}|\d{4})$", (expiry or "").strip())
            if not m or not 1 <= int(m.group(1)) <= 12:
                raise SisError("Enter the expiry date as MM/YY.")
            year = int(m.group(2)) + (2000 if len(m.group(2)) == 2 else 0)
            if (year, int(m.group(1))) < (day.year, day.month):
                raise SisError("That card has expired.")
            if not re.match(r"^\d{3,4}$", (cvv or "").strip()):
                raise SisError("Enter the 3-digit security code from the back of the card.")
            reference = f"card ending {number[-4:]}"
        elif method == "SADAD bill":
            reference = f"SADAD bill {900000000 + uid * 7 % 99999999:010d}"
        elif method == "Bank transfer":
            reference = "IBAN SA03 8000 0000 6080 1016 7519"
        with self._lock:
            cur = self.conn.execute("INSERT INTO sis_payments (user_id, amount, method, reference, paid_at) "
                                    "VALUES (?, ?, ?, ?, ?)", (uid, amount, method, reference, _now()))
            pid = int(cur.lastrowid)
            receipt = f"RC{day:%y}{pid:06d}"
            self.conn.execute("UPDATE sis_payments SET receipt_no = ? WHERE payment_id = ?", (receipt, pid))
            self._audit("SIS_PAYMENT", uid, f"{money(amount)} by {method} receipt {receipt}")
        self.notify(uid, f"Payment of {money(amount)} received. Receipt {receipt}.")
        return {"receipt": receipt, "amount": amount, "method": method, "reference": reference,
                "balance": round(balance - amount, 2)}

    def accounts_summary(self, today: Optional[datetime.date] = None) -> List[Dict[str, Any]]:
        """Registrar view: every student with a non-zero balance."""
        day = (today or datetime.date.today()).isoformat()
        with self._lock:
            rows = self.conn.execute(
                """SELECT u.user_id, u.username, u.full_name, COALESCE(fp.category, ?) AS category,
                          COALESCE((SELECT SUM(amount) FROM sis_charges c WHERE c.user_id = u.user_id), 0) AS charged,
                          COALESCE((SELECT SUM(amount) FROM sis_charges c WHERE c.user_id = u.user_id
                                    AND (c.due_date < ? OR c.amount < 0)), 0) AS due,
                          COALESCE((SELECT SUM(amount) FROM sis_payments p WHERE p.user_id = u.user_id), 0) AS paid
                   FROM users u LEFT JOIN sis_fee_profiles fp ON fp.user_id = u.user_id
                   WHERE u.role = 'Student' ORDER BY u.full_name""", (DEFAULT_FEE_CATEGORY, day)).fetchall()
        out = []
        for r in rows:
            balance = round(r["charged"] - r["paid"], 2)
            if abs(balance) < 0.005 and not r["charged"]:
                continue
            out.append({"user_id": r["user_id"], "username": r["username"], "full_name": r["full_name"],
                        "category": r["category"], "balance": balance,
                        "overdue": round(max(0.0, r["due"] - r["paid"]), 2)})
        return out

    # ----------------------------------------------------------- requests
    def instructor_of(self, term_id: Optional[int], course_code: str) -> List[int]:
        """User ids of the instructors teaching ``course_code`` in the term (matched by full name)."""
        if not term_id or not course_code:
            return []
        with self._lock:
            names = [r[0] for r in self.conn.execute(
                "SELECT DISTINCT instructor FROM courses WHERE term_id = ? AND course_code = ?", (term_id, course_code))]
            ids: List[int] = []
            for name in names:
                for one in (name or "").split(", "):
                    row = self.conn.execute("SELECT user_id FROM users WHERE full_name = ?", (one,)).fetchone()
                    if row and row[0] not in ids:
                        ids.append(int(row[0]))
        return ids

    def submit_request(self, user: Dict[str, Any], kind: str, reason: str, term_id: Optional[int] = None,
                       course_code: str = "", details: str = "", attachment: str = "",
                       today: Optional[datetime.date] = None) -> int:
        uid = self._uid(user)
        if kind not in REQUEST_KINDS:
            raise SisError(f"Unknown request type '{kind}'.")
        needs_course, route, _desc = REQUEST_KINDS[kind]
        reason = (reason or "").strip()
        if len(reason) < 5:
            raise SisError("Write the reason for your request (at least a few words).")
        course_code = (course_code or "").strip().upper()
        if needs_course and not course_code:
            raise SisError(f"A {kind.lower()} needs a course.")
        if term_id is None:
            term = self.academics.default_term(today)
            term_id = term["term_id"] if term else None
        with self._lock:
            open_same = self.conn.execute(
                "SELECT 1 FROM sis_requests WHERE user_id = ? AND kind = ? AND course_code = ? AND status = 'Submitted'"
                " AND COALESCE(term_id, 0) = COALESCE(?, 0)", (uid, kind, course_code, term_id)).fetchone()
            if open_same:
                raise SisError("You already have the same request waiting for a decision.")
        if kind in ("Course withdrawal",) and term_id:
            regs = {r["course_code"] for r in self.schedule(user, term_id)}
            if course_code not in regs:
                raise SisError(f"You are not registered for {course_code} this term.")
        if kind == "Grade appeal":
            with self._lock:
                g = self.conn.execute("SELECT 1 FROM sis_grades WHERE user_id = ? AND course_code = ? AND "
                                      "status = 'Published' AND grade != 'W'", (uid, course_code)).fetchone()
            if not g:
                raise SisError(f"There is no published grade for {course_code} to appeal.")
        if kind == "Change of program":
            wanted = (details or "").strip().upper()
            if wanted not in PROGRAMS:
                raise SisError(f"Write the program you want in the details: {', '.join(PROGRAMS)}.")
            details = wanted
        if route == "Instructor" and not self.instructor_of(term_id, course_code):
            route = "Registrar"
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO sis_requests (user_id, kind, term_id, course_code, reason, details, attachment, route, "
                "submitted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (uid, kind, term_id, course_code, reason[:1000], (details or "")[:1000], (attachment or "")[:260],
                 route, _now()))
            rid = int(cur.lastrowid)
            self._audit("SIS_REQUEST", uid, f"#{rid} {kind} {course_code}".strip())
        return rid

    def cancel_request(self, user: Dict[str, Any], request_id: int) -> None:
        uid = self._uid(user)
        with self._lock:
            cur = self.conn.execute("UPDATE sis_requests SET status = 'Cancelled', decided_at = ? WHERE request_id = ? "
                                    "AND user_id = ? AND status = 'Submitted'", (_now(), request_id, uid))
            if not cur.rowcount:
                raise SisError("Only a request still waiting for a decision can be cancelled.")
            self._audit("SIS_REQUEST_CANCELLED", uid, f"#{request_id}")

    _REQ_SQL = ("SELECT q.*, u.full_name, u.username, t.name AS term_name, d.full_name AS decided_by_name "
                "FROM sis_requests q JOIN users u ON u.user_id = q.user_id LEFT JOIN terms t ON t.term_id = q.term_id "
                "LEFT JOIN users d ON d.user_id = q.decided_by")

    def my_requests(self, user: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(self._REQ_SQL + " WHERE q.user_id = ? ORDER BY q.request_id DESC",
                                                       (self._uid(user),))]

    def can_decide(self, actor: Dict[str, Any], req: Dict[str, Any]) -> bool:
        if self.is_registrar(actor):
            return True
        if req["route"] != "Instructor" or not self.is_instructor(actor):
            return False
        return self._uid(actor) in self.instructor_of(req["term_id"], req["course_code"])

    def inbox(self, actor: Dict[str, Any], include_decided: bool = False) -> List[Dict[str, Any]]:
        """Requests this user can decide (the registrar sees all)."""
        sql = self._REQ_SQL + ("" if include_decided else " WHERE q.status = 'Submitted'")
        with self._lock:
            rows = [dict(r) for r in self.conn.execute(sql + " ORDER BY q.request_id DESC")]
        return [r for r in rows if self.can_decide(actor, r)]

    def decide(self, actor: Dict[str, Any], request_id: int, approve: bool, note: str = "",
               today: Optional[datetime.date] = None) -> str:
        """Approve or reject a request; approved withdrawals, overloads and program changes take effect at once."""
        with self._lock:
            row = self.conn.execute(self._REQ_SQL + " WHERE q.request_id = ?", (request_id,)).fetchone()
        if not row:
            raise SisError("Request not found.")
        req = dict(row)
        if not self.can_decide(actor, req):
            raise SisPermissionError("This request is not routed to you.")
        if req["status"] != "Submitted":
            raise SisError(f"This request is already {req['status'].lower()}.")
        decider = self._fresh(actor)
        student = self._user_row(req["user_id"])
        effect = ""
        if approve:
            effect = self._apply_request(req, student, today)
        status = "Approved" if approve else "Rejected"
        with self._lock:
            self.conn.execute("UPDATE sis_requests SET status = ?, decided_by = ?, decided_at = ?, decision_note = ? "
                              "WHERE request_id = ?", (status, decider["user_id"], _now(), (note or "")[:500], request_id))
            self._audit("SIS_REQUEST_" + status.upper(), decider["user_id"],
                        f"#{request_id} {req['kind']} for {student['username']}")
        msg = f"Your {req['kind'].lower()}{' for ' + req['course_code'] if req['course_code'] else ''} was " \
              f"{status.lower()}"
        msg += f": {note}" if note else "."
        if effect:
            msg += f" {effect}"
        self.notify(student["user_id"], msg)
        return f"{status}. {effect}".strip()

    def _apply_request(self, req: Dict[str, Any], student: Dict[str, Any], today: Optional[datetime.date]) -> str:
        kind = req["kind"]
        if kind == "Course withdrawal" and req["term_id"]:
            regs = [r for r in self.schedule(student, req["term_id"]) if r["course_code"] == req["course_code"]]
            if not regs:
                return "The student is no longer registered for the course."
            self.drop(student, regs[0]["registration_id"], today, force=True)
            return f"{req['course_code']} now shows W."
        if kind == "Term withdrawal" and req["term_id"]:
            regs = self.schedule(student, req["term_id"])
            for r in regs:
                self.drop(student, r["registration_id"], today, force=True)
            return f"{len(regs)} course{'s' * (len(regs) != 1)} now show W."
        if kind == "Credit overload" and req["term_id"]:
            with self._lock:
                self.conn.execute("INSERT OR REPLACE INTO sis_credit_overrides (user_id, term_id, max_credits) "
                                  "VALUES (?, ?, ?)", (student["user_id"], req["term_id"], OVERLOAD_CREDITS))
            return f"You may now register up to {OVERLOAD_CREDITS} credits."
        if kind == "Change of program" and req["details"] in PROGRAMS:
            self._advisor().set_program(student, req["details"])
            return f"Your program is now {PROGRAMS[req['details']].name}."
        if kind == "Official transcript":
            return "Collect it from the Deanship of Admission and Registration or download it under Transcript."
        return ""

    # -------------------------------------------------------------- exams
    def exam_days(self, term_id: int) -> List[datetime.date]:
        o, c = self.periods(term_id)["exams"]
        days, d = [], o
        while d <= c:
            if d.weekday() in TEACHING_DAYS:
                days.append(d)
            d += datetime.timedelta(days=1)
        return days

    def generate_exams(self, actor: Optional[Dict[str, Any]], term_id: int, publish: bool = False) -> ExamReport:
        """Build the final exam timetable: no student sits two exams at once, at most two a day where possible,
        biggest and most-connected courses first, enough room seats for everyone."""
        if actor is not None:
            self._require_registrar(actor)
        term = self._term(term_id)
        report = ExamReport(term_id)
        days = self.exam_days(term_id)
        report.days = len(days)
        with self._lock:
            regs = self.conn.execute("SELECT user_id, course_code FROM registrations WHERE term_id = ?",
                                     (term_id,)).fetchall()
            titles = {r["course_code"]: r["title"] for r in self.conn.execute(
                "SELECT course_code, title FROM courses WHERE term_id = ?", (term_id,))}
            rooms = [dict(r) for r in self.conn.execute(
                "SELECT room_code, capacity FROM facilities WHERE is_active = 1 ORDER BY capacity DESC, room_code")]
        students: Dict[str, Set[int]] = {}
        for r in regs:
            students.setdefault(r["course_code"], set()).add(r["user_id"])
        conflicts = {c: {d for d in students if d != c and students[c] & students[d]} for c in students}
        order = sorted(students, key=lambda c: (-len(conflicts[c]), -len(students[c]), c))
        slots = [(d, s) for d in days for s in EXAM_SLOTS]
        busy: Dict[Tuple[datetime.date, str], Set[int]] = {}
        per_day: Dict[Tuple[int, datetime.date], int] = {}
        room_use: Dict[Tuple[datetime.date, str], Set[str]] = {}
        placed: Dict[str, Tuple[datetime.date, str, List[str]]] = {}
        total_cap = sum(r["capacity"] for r in rooms)
        for code in order:
            group = students[code]
            need = len(group)
            best = None
            for i, (d, s) in enumerate(slots):
                if busy.get((d, s), set()) & group:
                    continue
                free = [r for r in rooms if r["room_code"] not in room_use.get((d, s), set())]
                if sum(r["capacity"] for r in free) < min(need, total_cap):
                    continue
                # avoid two exams a day for anyone, then three, then take the earliest slot
                heavy = sum(1 for u in group if per_day.get((u, d), 0) >= 2)
                busy_day = sum(1 for u in group if per_day.get((u, d), 0) >= 1)
                score = (heavy, busy_day, i)
                if best is None or score < best[0]:
                    best = (score, d, s, free)
                    if heavy == 0 and busy_day == 0:
                        break
            if best is None:
                report.unplaced.append(code)
                continue
            _score, d, s, free = best
            chosen, seats = [], 0
            # smallest single room that fits, else the biggest rooms until everyone has a seat
            fit = [r for r in free if r["capacity"] >= need]
            if fit:
                chosen = [min(fit, key=lambda r: r["capacity"])["room_code"]]
            else:
                for r in free:
                    chosen.append(r["room_code"])
                    seats += r["capacity"]
                    if seats >= need:
                        break
            busy.setdefault((d, s), set()).update(group)
            room_use.setdefault((d, s), set()).update(chosen)
            for u in group:
                per_day[(u, d)] = per_day.get((u, d), 0) + 1
            placed[code] = (d, s, chosen)
        report.placed = len(placed)
        report.students_with_two_a_day = len({u for (u, _d), n in per_day.items() if n >= 2})
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.execute("DELETE FROM sis_exams WHERE term_id = ?", (term_id,))
                for code, (d, s, chosen) in placed.items():
                    self.conn.execute(
                        "INSERT INTO sis_exams (term_id, course_code, title, exam_date, time_slot, rooms, students, "
                        "published) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (term_id, code, titles.get(code, ""), d.isoformat(), s, ", ".join(chosen),
                         len(students[code]), int(publish)))
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
            if actor is not None:
                self._audit("SIS_EXAMS_GENERATED", self._uid(actor), f"{term['name']}: {report.summary()}")
        return report

    def exams(self, term_id: int, published_only: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM sis_exams WHERE term_id = ?" + (" AND published = 1" if published_only else "")
        with self._lock:
            rows = [dict(r) for r in self.conn.execute(sql + " ORDER BY exam_date, time_slot, course_code", (term_id,))]
        for r in rows:
            d = _d(r["exam_date"])
            r["day"] = DAY_NAMES[d.weekday()]
        return rows

    def publish_exams(self, actor: Dict[str, Any], term_id: int, published: bool = True) -> int:
        admin = self._require_registrar(actor)
        with self._lock:
            n = self.conn.execute("UPDATE sis_exams SET published = ? WHERE term_id = ?",
                                  (int(published), term_id)).rowcount
            self._audit("SIS_EXAMS_PUBLISHED" if published else "SIS_EXAMS_HIDDEN", admin["user_id"],
                        f"{self._term(term_id)['name']}: {n} exams")
            users = [r[0] for r in self.conn.execute("SELECT DISTINCT user_id FROM registrations WHERE term_id = ?",
                                                     (term_id,))]
        if published:
            for uid in users:
                self.notify(uid, f"The final exam timetable for {self._term(term_id)['name']} is published.")
        return n

    def move_exam(self, actor: Dict[str, Any], exam_id: int, exam_date: str, time_slot: str) -> List[str]:
        """Move one exam; returns warnings (students with a clash) but refuses nothing but bad input."""
        admin = self._require_registrar(actor)
        if time_slot not in EXAM_SLOTS:
            raise SisError(f"Pick one of the exam times: {', '.join(EXAM_SLOTS)}.")
        day = _d(exam_date)
        with self._lock:
            ex = self.conn.execute("SELECT * FROM sis_exams WHERE exam_id = ?", (exam_id,)).fetchone()
            if not ex:
                raise SisError("Exam not found.")
            self.conn.execute("UPDATE sis_exams SET exam_date = ?, time_slot = ? WHERE exam_id = ?",
                              (day.isoformat(), time_slot, exam_id))
            self._audit("SIS_EXAM_MOVED", admin["user_id"], f"{ex['course_code']} to {day} {time_slot}")
        return [f"{c['student']}: {c['courses']}" for c in self.exam_clashes(ex["term_id"])
                if ex["course_code"] in c["courses"]]

    def exam_clashes(self, term_id: int) -> List[Dict[str, Any]]:
        """Students with two exams at the same time."""
        with self._lock:
            rows = self.conn.execute(
                """SELECT u.full_name AS student, e.exam_date, e.time_slot, GROUP_CONCAT(e.course_code, ', ') AS courses,
                          COUNT(*) AS n
                   FROM registrations r JOIN sis_exams e ON e.term_id = r.term_id AND e.course_code = r.course_code
                   JOIN users u ON u.user_id = r.user_id WHERE r.term_id = ?
                   GROUP BY r.user_id, u.full_name, e.exam_date, e.time_slot HAVING COUNT(*) > 1""", (term_id,)).fetchall()
        return [dict(r) for r in rows]

    def my_exams(self, user: Dict[str, Any], term_id: int) -> List[Dict[str, Any]]:
        uid = self._uid(user)
        staff = self.is_registrar(user)
        with self._lock:
            name = self._fresh(user)["full_name"]
            codes = {r[0] for r in self.conn.execute(
                "SELECT course_code FROM registrations WHERE user_id = ? AND term_id = ?", (uid, term_id))}
            codes |= {r[0] for r in self.conn.execute(
                "SELECT course_code FROM courses WHERE term_id = ? AND (instructor = ? OR instructor LIKE ? OR "
                "instructor LIKE ?)", (term_id, name, f"{name}, %", f"%, {name}"))}
        return [e for e in self.exams(term_id, published_only=not staff) if e["course_code"] in codes]

    # ------------------------------------------------------------- grades
    def teaching(self, user: Dict[str, Any], term_id: int) -> List[Dict[str, Any]]:
        """Sections the user teaches in a term (the registrar sees every section), with grade progress."""
        u = self._fresh(user)
        with self._lock:
            if self.is_registrar(u):
                rows = self.conn.execute("SELECT * FROM courses WHERE term_id = ? ORDER BY course_code, section",
                                         (term_id,)).fetchall()
            else:
                name = u["full_name"]
                rows = self.conn.execute(
                    "SELECT * FROM courses WHERE term_id = ? AND (instructor = ? OR instructor LIKE ? OR instructor "
                    "LIKE ?) ORDER BY course_code, section", (term_id, name, f"{name}, %", f"%, {name}")).fetchall()
            out = []
            for r in rows:
                r = dict(r)
                r["students"] = self.taken(r["course_id"])
                counts = {s: n for s, n in self.conn.execute(
                    "SELECT g.status, COUNT(*) FROM sis_grades g JOIN registrations x ON x.user_id = g.user_id AND "
                    "x.course_id = g.course_id WHERE g.course_id = ? GROUP BY g.status", (r["course_id"],))}
                r["draft"], r["submitted"], r["published"] = (counts.get("Draft", 0), counts.get("Submitted", 0),
                                                              counts.get("Published", 0))
                if r["students"] == 0:
                    r["grade_status"] = "No students"
                elif r["published"] >= r["students"]:
                    r["grade_status"] = "Published"
                elif r["submitted"] + r["published"] >= r["students"]:
                    r["grade_status"] = "Submitted"
                elif r["draft"] + r["submitted"] + r["published"]:
                    r["grade_status"] = f"{r['draft'] + r['submitted'] + r['published']}/{r['students']} entered"
                else:
                    r["grade_status"] = "Not started"
                out.append(r)
        return out

    def _can_grade(self, actor: Dict[str, Any], course_id: int) -> Dict[str, Any]:
        sec = self._section(course_id)
        if self.is_registrar(actor):
            return sec
        name = self._fresh(actor)["full_name"]
        if not self.is_instructor(actor) or name not in (sec["instructor"] or "").split(", "):
            raise SisPermissionError("Only the course instructor or the registrar can enter these grades.")
        return sec

    def roster(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        """Students of a section with their entered grade."""
        sec = self._can_grade(actor, course_id)
        term = self._term(sec["term_id"])
        with self._lock:
            rows = self.conn.execute(
                """SELECT u.user_id, u.username, u.full_name, COALESCE(p.program, '') AS program,
                          g.total, g.grade, g.status, g.source
                   FROM registrations r JOIN users u ON u.user_id = r.user_id
                   LEFT JOIN student_programs p ON p.user_id = u.user_id
                   LEFT JOIN sis_grades g ON g.user_id = r.user_id AND g.term_code = ? AND g.course_code = r.course_code
                   WHERE r.course_id = ? ORDER BY u.full_name""", (term["code"], course_id)).fetchall()
        return [dict(r) for r in rows]

    def enter_grade(self, actor: Dict[str, Any], course_id: int, user_id: int, total: Optional[float] = None,
                    grade: str = "", source: str = "Instructor") -> str:
        """Save a draft final grade from a total out of 100 (or a letter such as DN or IC)."""
        sec = self._can_grade(actor, course_id)
        term = self._term(sec["term_id"])
        grade = (grade or "").strip().upper()
        if total is not None and str(total).strip() != "":
            try:
                total = round(float(total), 1)
            except (TypeError, ValueError):
                raise SisError("A total must be a number out of 100.")
            letter = letter_for(total)
            if grade and grade != letter and grade not in ("DN", "IC"):
                raise SisError(f"A total of {total} is {letter}, not {grade}.")
            letter = grade if grade in ("DN", "IC") else letter
        else:
            total = None
            if grade not in GRADE_POINTS and grade not in ("IC",):
                raise SisError("Enter a total out of 100 or a grade such as A, B+, DN or IC.")
            letter = grade
        with self._lock:
            reg = self.conn.execute("SELECT 1 FROM registrations WHERE course_id = ? AND user_id = ?",
                                    (course_id, user_id)).fetchone()
            if not reg:
                raise SisError("That student is not in this section.")
            old = self.conn.execute("SELECT status FROM sis_grades WHERE user_id = ? AND term_code = ? AND "
                                    "course_code = ?", (user_id, term["code"], sec["course_code"])).fetchone()
            if old and old["status"] == "Published" and not self.is_registrar(actor):
                raise SisError("This grade is published. Ask the registrar to change it (grade appeal).")
            status = "Published" if old and old["status"] == "Published" else "Draft"
            self.conn.execute(
                "INSERT INTO sis_grades (user_id, term_code, term_name, course_code, title, credits, course_id, total, "
                "grade, status, source, entered_by, updated_at, published_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, term_code, course_code) DO UPDATE SET total = excluded.total, "
                "grade = excluded.grade, status = excluded.status, source = excluded.source, "
                "entered_by = excluded.entered_by, updated_at = excluded.updated_at",
                (user_id, term["code"], term["name"], sec["course_code"], sec["title"],
                 credits_of(sec["course_code"], sec["kind"]), course_id, total, letter, status, source,
                 self._uid(actor), _now(), _now() if status == "Published" else None))
            if status == "Published":
                self._sync_completed(user_id, sec["course_code"], letter)
                self._audit("SIS_GRADE_CHANGED", self._uid(actor), f"{sec['course_code']} user #{user_id}: {letter}")
        if status == "Published":
            self.notify(user_id, f"Your final grade in {sec['course_code']} was changed to {letter}.")
        return letter

    def import_grades(self, actor: Dict[str, Any], course_id: int, source: Optional[str] = None) -> int:
        """Pull final totals from a registered grade source (e.g. the LMS gradebook) as draft grades."""
        self._can_grade(actor, course_id)
        sources = grade_sources()
        if not sources:
            raise SisError("No gradebook is connected yet. Enter the totals here instead.")
        name = source or next(iter(sources))
        if name not in sources:
            raise SisError(f"Unknown grade source '{name}'.")
        totals = sources[name](self.db, course_id) or {}
        roster = {r["user_id"]: r for r in self.roster(actor, course_id)}
        n = 0
        for uid, total in totals.items():
            if uid in roster and roster[uid]["status"] != "Published" and total is not None:
                self.enter_grade(actor, course_id, uid, total, source=name)
                n += 1
        return n

    def submit_grades(self, actor: Dict[str, Any], course_id: int) -> int:
        """Send a section's drafts to the registrar; every student must have a grade."""
        sec = self._can_grade(actor, course_id)
        roster = self.roster(actor, course_id)
        missing = [r["full_name"] for r in roster if not r["grade"]]
        if missing:
            raise SisError(f"{len(missing)} student{'s' * (len(missing) != 1)} still need a grade "
                           f"({', '.join(missing[:3])}{'...' if len(missing) > 3 else ''}).")
        term = self._term(sec["term_id"])
        with self._lock:
            n = self.conn.execute("UPDATE sis_grades SET status = 'Submitted', updated_at = ? WHERE course_id = ? AND "
                                  "term_code = ? AND status = 'Draft'", (_now(), course_id, term["code"])).rowcount
            self._audit("SIS_GRADES_SUBMITTED", self._uid(actor), f"{sec['course_code']}-{sec['section']}: {n} grades")
        return n

    def publish_grades(self, actor: Dict[str, Any], course_ids: Sequence[int]) -> int:
        """Publish submitted grades: students see them, passed courses count for prerequisites, GPA updates."""
        admin = self._require_registrar(actor)
        n = 0
        for cid in course_ids:
            sec = self._section(cid)
            term = self._term(sec["term_id"])
            with self._lock:
                rows = self.conn.execute("SELECT user_id, grade FROM sis_grades WHERE course_id = ? AND term_code = ? "
                                         "AND status = 'Submitted'", (cid, term["code"])).fetchall()
                for r in rows:
                    self.conn.execute("UPDATE sis_grades SET status = 'Published', published_at = ? WHERE user_id = ? "
                                      "AND term_code = ? AND course_code = ?",
                                      (_now(), r["user_id"], term["code"], sec["course_code"]))
                    self._sync_completed(r["user_id"], sec["course_code"], r["grade"])
                if rows:
                    self._audit("SIS_GRADES_PUBLISHED", admin["user_id"],
                                f"{sec['course_code']}-{sec['section']}: {len(rows)} grades")
            for r in rows:
                self.notify(r["user_id"], f"Your final grade in {sec['course_code']} {sec['title']} is published.")
            n += len(rows)
        return n

    def _sync_completed(self, user_id: int, code: str, grade: str) -> None:
        """Passed courses feed the Study Planner's prerequisites."""
        if grade in GRADE_POINTS and grade not in FAILING:
            self.conn.execute("INSERT OR REPLACE INTO completed_courses (user_id, course_code, grade) VALUES (?, ?, ?)",
                              (user_id, code, grade))
        elif grade in FAILING:
            others = self.conn.execute("SELECT 1 FROM sis_grades WHERE user_id = ? AND course_code = ? AND status = "
                                       "'Published' AND grade NOT IN ('F', 'DN', 'W', 'IC')",
                                       (user_id, code)).fetchone()
            if not others:
                self.conn.execute("DELETE FROM completed_courses WHERE user_id = ? AND course_code = ?",
                                  (user_id, code))

    def grade_progress(self, term_id: int) -> Dict[str, int]:
        secs = [s for s in self.teaching({"user_id": self._any_registrar_id()}, term_id)] if self._any_registrar_id() \
            else []
        out = {"sections": 0, "Not started": 0, "entered": 0, "Submitted": 0, "Published": 0}
        for s in secs:
            if s["students"] == 0:
                continue
            out["sections"] += 1
            key = s["grade_status"] if s["grade_status"] in out else "entered"
            out[key] += 1
        return out

    def _any_registrar_id(self) -> Optional[int]:
        with self._lock:
            row = self.conn.execute("SELECT user_id FROM users WHERE role = ? OR username IN ('registrar') "
                                    "ORDER BY user_id LIMIT 1", (ADMIN_ROLE,)).fetchone()
        return int(row[0]) if row else None

    # ------------------------------------------------------ notifications
    def notifications(self, user: Dict[str, Any], limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM sis_notifications WHERE user_id = ? ORDER BY note_id DESC LIMIT ?",
                (self._uid(user), limit))]

    def unread(self, user: Dict[str, Any]) -> int:
        with self._lock:
            return self.conn.execute("SELECT COUNT(*) FROM sis_notifications WHERE user_id = ? AND is_read = 0",
                                     (self._uid(user),)).fetchone()[0]

    def mark_read(self, user: Dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute("UPDATE sis_notifications SET is_read = 1 WHERE user_id = ?", (self._uid(user),))

    # ------------------------------------------------------------ overview
    def overview(self, user: Dict[str, Any], term_id: Optional[int] = None,
                 today: Optional[datetime.date] = None) -> Dict[str, Any]:
        day = today or datetime.date.today()
        term = self._term(term_id) if term_id else self.academics.default_term(day)
        t = self.transcript(user)
        regs = self.schedule(user, term["term_id"]) if term else []
        exams = [e for e in self.my_exams(user, term["term_id"]) if _d(e["exam_date"]) >= day] if term else []
        st = self.statement(user, day)
        return {
            "term": term, "gpa": t["gpa"], "standing": t["standing"], "earned": t["earned"],
            "credits_now": sum(r["credits"] for r in regs), "courses_now": len(regs),
            "max_credits": self.max_credits(user, term["term_id"]) if term else DEFAULT_MAX_CREDITS,
            "balance": st["balance"], "overdue": st["overdue"], "next_due": st["next_due"],
            "holds": self.holds(user, day), "next_exam": exams[0] if exams else None,
            "window": self.registration_window(term["term_id"], day) if term else ("closed", ""),
            "open_requests": sum(1 for r in self.my_requests(user) if r["status"] == "Submitted"),
            "unread": self.unread(user), "warnings_in_row": t["warnings_in_row"],
            "program": self.program(user).label,
        }

    def schedule_text(self, reg: Dict[str, Any]) -> str:  # pragma: no cover - convenience for the GUI
        return describe_meetings(reg.get("meetings") or [])


def ensure_sis_tables(db) -> None:
    with db._lock:
        db.conn.executescript(SIS_SCHEMA)
