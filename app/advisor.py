"""AI academic advisor: study plans, prerequisites and automatic course registration.

* The programs come from the official CCSIT study plans in
  :mod:`app.study_plans` (CS, AI, CIS and Cybersecurity). Year 1 is shared by
  every program. Each course has its credits, its semester in the plan and its
  prerequisites, e.g. MATH 104 General Mathematics before MATH 109 Calculus.
* :func:`build_study_plan` lays out every remaining course term by term until
  graduation. A student who is on track gets the official plan. A student who
  is behind catches up: a course is never planned before its semester in the
  official plan, prerequisites always come first, and behind-plan courses and
  courses that open the longest chains go first.
* :meth:`AdvisorService.auto_register` signs a student up for the courses they
  want in a term. It checks prerequisites and searches the course sections for
  a timetable without clashes, with free seats and within the credit limit.
* :meth:`AdvisorService.ask` understands plain-English requests such as
  "sign me up for calculus and data structure", "register everything I can
  take", "what do I need for machine learning?" or "show my plan".
"""

from __future__ import annotations

import datetime
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .academics import DAY_SHORT, TEACHING_DAYS, AcademicService
from .study_plans import CODE_NOTES, IGNORED_PREREQS, PROGRAM_PLANS, full_plan, is_elective_slot

SEMESTER_NAMES = {1: "First Semester", 2: "Second Semester", 3: "Summer Semester"}
DEFAULT_PROGRAM = "CS"
DEFAULT_MAX_CREDITS = 21
MIN_CREDITS = 3
MAX_CREDITS = 24
KIND_CREDITS = {"Lecture": 3, "Lab": 1, "Seminar": 2}
SEARCH_LIMIT = 200_000          # nodes explored by the section search


@dataclass(frozen=True)
class CatalogCourse:
    code: str
    title: str
    credits: int
    terms: Tuple[int, ...]               # 1 = First, 2 = Second, 3 = Summer Semester
    year: int                            # year of the official plan (0 for electives)
    prereqs: Tuple[str, ...] = ()        # enforced prerequisites
    contact_hours: Optional[float] = None
    listed_prereqs: Tuple[str, ...] = ()  # as published, including ones that can't be enforced
    note: str = ""
    elective: bool = False               # a course from the elective list
    slot: bool = False                   # an elective slot (EL1-CS, ...)

    @property
    def offered(self) -> str:
        if self.elective:
            return "Elective"
        return " & ".join(SEMESTER_NAMES[t] for t in self.terms)

    @property
    def short_offered(self) -> str:
        if self.elective:
            return "Elective"
        return {1: "Sem 1", 2: "Sem 2", 3: "Summer"}.get(self.terms[0], "")

    @property
    def required(self) -> bool:
        return not self.elective


_TERM_ORDER = {1: 1, 2: 2, 3: 3}


class Program:
    """One study plan: its courses in order, its elective slots and elective list."""

    def __init__(self, code: str, name: str, courses: List[CatalogCourse], electives: List[CatalogCourse]):
        self.code = code
        self.name = name
        self.courses: Dict[str, CatalogCourse] = {c.code: c for c in courses}
        self.electives: Dict[str, CatalogCourse] = {c.code: c for c in electives}
        self.semesters: List[Tuple[int, int]] = sorted({(c.year, c.terms[0]) for c in courses},
                                                       key=lambda s: (s[0], _TERM_ORDER[s[1]]))
        self._index = {c.code: self.semesters.index((c.year, c.terms[0])) for c in courses}
        self._chain: Dict[str, int] = {}

    def __repr__(self) -> str:  # pragma: no cover
        return f"Program({self.code})"

    @property
    def label(self) -> str:
        return f"{self.name} ({self.code})"

    @property
    def slots(self) -> List[str]:
        return [c for c, course in self.courses.items() if course.slot]

    @property
    def total_credits(self) -> int:
        return sum(c.credits for c in self.courses.values())

    def get(self, code: str) -> Optional[CatalogCourse]:
        return self.courses.get(code) or self.electives.get(code)

    def index(self, code: str) -> int:
        """Position of the course's semester in the official plan (electives: last)."""
        return self._index.get(code, len(self.semesters) - 1)

    def semester_credits(self, i: int) -> int:
        return sum(c.credits for c in self.courses.values() if self._index[c.code] == i)

    # ----------------------------------------------------- prerequisites
    def unlocks(self, code: str) -> List[str]:
        """Courses of this program that need ``code`` (what it opens)."""
        return [c.code for c in list(self.courses.values()) + list(self.electives.values()) if code in c.prereqs]

    def all_prerequisites(self, code: str) -> List[str]:
        """Every course needed before ``code`` (prerequisites of prerequisites too), in plan order."""
        seen: Set[str] = set()
        course = self.get(code)
        stack = list(course.prereqs) if course else []
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                if self.get(p):
                    stack.extend(self.get(p).prereqs)  # type: ignore[union-attr]
        return sorted(seen, key=lambda c: (self.index(c), c))

    def longest_chain(self, code: str) -> List[str]:
        """The longest prerequisite path ending at ``code``, e.g. MATH 104 → MATH 109 → STAT 238."""
        course = self.get(code)
        if not course or not course.prereqs:
            return [code]
        return max((self.longest_chain(p) for p in course.prereqs), key=len) + [code]

    def chain_length(self, code: str) -> int:
        """Length of the longest chain of courses that ``code`` opens (1 = opens nothing)."""
        if code not in self._chain:
            self._chain[code] = 1
            self._chain[code] = 1 + max((self.chain_length(n) for n in self.unlocks(code)), default=0)
        return self._chain[code]

    def prerequisite_tree(self, code: str, done: Iterable[str] = (), in_progress: Iterable[str] = ()) -> List[str]:
        """Indented text tree of what ``code`` needs, marking passed (✓) and in-progress courses."""
        done, in_progress = set(done), set(in_progress)

        def mark(c: str) -> str:
            return " ✓" if c in done else (" … in progress" if c in in_progress else "")

        def title(c: str) -> str:
            course = self.get(c)
            return f"{c}  {course.title}" if course else c

        lines = [title(code) + mark(code)]

        def walk(c: str, prefix: str) -> None:
            course = self.get(c)
            kids = list(course.prereqs) if course else []
            for i, p in enumerate(kids):
                last = i == len(kids) - 1
                lines.append(f"{prefix}{'└─ ' if last else '├─ '}{title(p)}{mark(p)}")
                walk(p, prefix + ("   " if last else "│  "))

        walk(code, "")
        return lines

    def missing(self, code: str, satisfied: Set[str]) -> List[str]:
        course = self.get(code)
        return [p for p in course.prereqs if p not in satisfied] if course else []

    # ------------------------------------------------------------ slots
    def filled_slots(self, taken: Iterable[str]) -> Dict[str, str]:
        """{slot: course} for elective slots filled by courses outside the plan."""
        extra = sorted(c for c in set(taken) if c not in self.courses and not is_elective_slot(c))
        return dict(zip(self.slots, extra))

    def cohort_index(self, done: Set[str]) -> int:
        """First semester of the plan where the student has passed less than half the credits."""
        done = set(done) | set(self.filled_slots(done))
        for i in range(len(self.semesters)):
            passed = sum(c.credits for c in self.courses.values() if self._index[c.code] == i and c.code in done)
            if passed * 2 < self.semester_credits(i):
                return i
        return len(self.semesters)

    def year_of_study(self, done: Set[str]) -> int:
        i = self.cohort_index(done)
        return self.semesters[min(i, len(self.semesters) - 1)][0]


def _load_program(code: str) -> Program:
    spec = PROGRAM_PLANS[code]
    courses = []
    for (year, sem), rows in full_plan(code).items():
        for c_code, title, credits, contact, pre in rows:
            enforced = tuple(p for p in pre if (code, c_code, p) not in IGNORED_PREREQS)
            notes = [f"The published plan also lists {p} ({IGNORED_PREREQS[(code, c_code, p)]})."
                     for p in pre if (code, c_code, p) in IGNORED_PREREQS]
            if c_code in CODE_NOTES:
                notes.append(CODE_NOTES[c_code])
            courses.append(CatalogCourse(c_code, title, int(credits), (sem,), year, enforced, contact, tuple(pre),
                                         " ".join(notes), slot=is_elective_slot(c_code)))
    electives = [CatalogCourse(c, t, int(cr), (1, 2), 0, tuple(pre), contact, tuple(pre), elective=True)
                 for c, t, cr, contact, pre in spec.get("electives", [])]  # type: ignore[union-attr]
    return Program(code, str(spec["name"]), courses, electives)


PROGRAMS: Dict[str, Program] = {code: _load_program(code) for code in PROGRAM_PLANS}


def get_program(code: Optional[str]) -> Program:
    return PROGRAMS.get((code or "").upper(), PROGRAMS[DEFAULT_PROGRAM])


def lookup(code: str, program: Optional[Program] = None) -> Optional[CatalogCourse]:
    """A course from ``program`` first, else from any program."""
    if program and program.get(code):
        return program.get(code)
    for p in PROGRAMS.values():
        if p.get(code):
            return p.get(code)
    return None


def credits_of(code: str, kind: str = "Lecture") -> int:
    course = lookup(code)
    return course.credits if course else KIND_CREDITS.get(kind, 3)


def normalize_code(text: str) -> str:
    """'csc231' / 'CSC-231' / 'arti 406d' -> 'CSC 231', 'ARTI 406D'; elective slots stay as they are."""
    text = (text or "").strip()
    if is_elective_slot(text):
        return text.upper()
    m = re.match(r"^([A-Za-z]{2,5})[\s_.-]*(\d{3})\s*([A-Za-z]?)$", text)
    if not m:
        return text.upper()
    return f"{m.group(1).upper()} {m.group(2)}{m.group(3).upper()}"


# ---------------------------------------------------------------------------
# Study plan
# ---------------------------------------------------------------------------

@dataclass
class PlanTerm:
    academic_year: str
    term_number: int
    year_of_study: int
    courses: List[CatalogCourse] = field(default_factory=list)
    registered: Set[str] = field(default_factory=set)

    @property
    def credits(self) -> int:
        return sum(c.credits for c in self.courses)

    @property
    def label(self) -> str:
        return f"Year {self.year_of_study} · {SEMESTER_NAMES[self.term_number]} {self.academic_year}"


@dataclass
class StudyPlan:
    program: Program
    terms: List[PlanTerm]
    done: Set[str]
    unplaced: Dict[str, str] = field(default_factory=dict)
    max_credits: int = DEFAULT_MAX_CREDITS
    behind: bool = False

    @property
    def remaining_credits(self) -> int:
        return sum(t.credits for t in self.terms)

    @property
    def graduation(self) -> Optional[PlanTerm]:
        return self.terms[-1] if self.terms else None

    def term_of(self, code: str) -> Optional[PlanTerm]:
        return next((t for t in self.terms if any(c.code == code for c in t.courses)), None)

    def summary(self) -> str:
        if not self.terms and not self.unplaced:
            return f"Every course of the {self.program.name} plan is done. Congratulations!"
        g = self.graduation
        text = (f"{self.remaining_credits} credits left over {len(self.terms)} terms"
                + (f"; you graduate after the {SEMESTER_NAMES[g.term_number]} {g.academic_year}" if g else ""))
        if self.behind:
            text += ". You are behind the official plan in some courses, so they are fitted in as early as possible"
        if self.unplaced:
            text += f". {len(self.unplaced)} course(s) could not be planned"
        return text + "."


def _ay(start_year: int) -> str:
    return f"{start_year}/{start_year + 1}"


def build_study_plan(program: Program, done: Iterable[str], start_year: int, start_term: int = 1,
                     max_credits: int = DEFAULT_MAX_CREDITS,
                     registered: Optional[Dict[Tuple[int, int], Iterable[str]]] = None,
                     max_terms: int = 16) -> StudyPlan:
    """Plan every remaining course of ``program`` term by term.

    ``done`` are passed courses; ``registered`` maps (academic start year, term
    number) to courses the student is signed up for, which stay in that term.
    A course goes in a term only when the plan offers it in that semester, its
    prerequisites are passed in an earlier term, and it is not ahead of the
    official plan. Behind-plan courses and courses that open the longest
    chains come first, up to ``max_credits``.
    """
    done = {normalize_code(c) for c in done}
    max_credits = max(MIN_CREDITS, min(MAX_CREDITS, int(max_credits)))
    registered = {k: [normalize_code(c) for c in v] for k, v in (registered or {}).items()}
    # Elective courses taken (or registered) fill the elective slots.
    passed = set(done) | set(program.filled_slots(done))
    reg_all = [c for codes in registered.values() for c in codes]
    slot_fill = program.filled_slots(set(done) | set(reg_all))
    todo = [c for c in program.courses if c not in passed]
    plan = StudyPlan(program, [], set(done), max_credits=max_credits)

    sems = program.semesters
    est = program.cohort_index(done)
    idx: Optional[int] = next((i for i in range(est, len(sems)) if sems[i][1] == start_term), None)
    position = idx if idx is not None else len(sems)
    plan.behind = any(program.index(c) < position for c in todo if not program.courses[c].slot)
    year, term = start_year, start_term
    level = sems[idx][0] if idx is not None else sems[-1][0] + 1
    order = {c: (program.index(c), -program.chain_length(c), c) for c in program.courses}

    for _ in range(max_terms):
        if not todo:
            break
        pt = PlanTerm(_ay(year), term, level)
        taken: Set[str] = set()
        credits = 0
        # Courses already registered in this term stay here.
        for c in registered.get((year, term), []):
            course = lookup(c, program)
            slot = next((s for s, filled in slot_fill.items() if filled == c), None)
            if course is not None and (c in program.courses or slot):
                pt.courses.append(course)
                pt.registered.add(c)
                taken.add(slot or c)
                credits += course.credits
        limit = idx if idx is not None else len(sems)
        for c in sorted((c for c in todo if c not in taken), key=lambda x: order[x]):
            course = program.courses[c]
            if term not in course.terms or program.index(c) > limit or credits + course.credits > max_credits:
                continue
            if program.missing(c, passed):
                continue
            pt.courses.append(course)
            taken.add(c)
            credits += course.credits
        pt.courses.sort(key=lambda x: (x.code not in pt.registered, order.get(x.code, (99, 0, x.code))))
        if pt.courses:
            plan.terms.append(pt)
        passed |= taken
        todo = [c for c in todo if c not in taken]
        # Next term: follow the plan's semesters, then cycle the calendar.
        if idx is not None and idx + 1 < len(sems):
            idx += 1
            nxt, level = sems[idx][1], sems[idx][0]
        else:
            idx = None
            has_summer = any(3 in program.courses[c].terms for c in todo)
            nxt = 2 if term == 1 else (3 if term == 2 and has_summer else 1)
            if nxt == 1:
                level += 1
        if nxt == 1:
            year += 1  # a new academic year starts with the First Semester
        term = nxt
    for c in todo:
        missing = program.missing(c, passed)
        plan.unplaced[c] = ("needs " + ", ".join(missing)) if missing else "does not fit in the plan"
    return plan


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

@dataclass
class RegistrationResult:
    term_name: str
    registered: List[Dict[str, Any]] = field(default_factory=list)
    skipped: List[Tuple[str, str]] = field(default_factory=list)

    @property
    def credits(self) -> int:
        return sum(r["credits"] for r in self.registered)

    def summary(self) -> str:
        parts = []
        if self.registered:
            parts.append(f"Registered {len(self.registered)} course(s), {self.credits} credits, in {self.term_name}: "
                         + ", ".join(f"{r['course_code']} sec {r['section']}" for r in self.registered) + ".")
        else:
            parts.append(f"No new courses registered in {self.term_name}.")
        by_reason: Dict[str, List[str]] = {}
        for code, why in self.skipped:
            by_reason.setdefault(why, []).append(code)
        for why, codes in by_reason.items():
            parts.append(f"Not registered, {why}: {', '.join(codes)}." if len(codes) > 1 else f"{codes[0]}: {why}.")
        return " ".join(parts)


def _slots(section: Dict[str, Any]) -> Set[Tuple[int, str]]:
    return {(m[0], m[1]) for m in section.get("meetings", [])}


def describe_meetings(meetings: Sequence[Tuple[int, str]]) -> str:
    order = {d: i for i, d in enumerate(TEACHING_DAYS)}
    ms = sorted(meetings, key=lambda m: (order.get(m[0], 9), m[1]))
    if ms and len({m[1] for m in ms}) == 1:
        return "/".join(DAY_SHORT[m[0]] for m in ms) + " " + ms[0][1]
    return ", ".join(f"{DAY_SHORT[d]} {s}" for d, s in ms)


class AdvisorError(ValueError):
    """Rejected input; the message is safe to show to the user."""


# Plain words students use for a course -> words of its official title.
ALIASES = {
    "math": "General Mathematics", "general math": "General Mathematics", "calc": "Calculus",
    "programming": "Programming Fundamentals", "intro to programming": "Programming Fundamentals",
    "english": "General English I", "english 1": "General English I", "english 2": "General English II",
    "arabic": "Arabic Language Skills", "islamic": "Islamic Creed and Family", "ai": "Artificial Intelligence Principles",
    "cyber": "Fundamentals of Cybersecurity", "cybersecurity": "Fundamentals of Cybersecurity",
    "information systems": "Fundamentals of Information Systems",
    "stats": "Introduction to Statistics", "statistics": "Introduction to Statistics",
    "probability": "Introduction to Statistics",
    "oop": "Object Oriented Programming 1", "oop 1": "Object Oriented Programming 1",
    "oop 2": "Object Oriented Programming 2", "data structures": "Data Structure", "discrete": "Discrete Mathematics",
    "database": "Database Concepts", "databases": "Database Concepts", "networks": "Fundamentals of Communications",
    "networking": "Fundamentals of Communications", "digital logic": "Digital Logic Design", "os": "Operating Systems",
    "algorithms": "Algorithm Analysis", "ml": "Machine Learning", "hci": "Human Computer Interaction",
    "web": "Web Based Systems", "security": "Computer Data Security", "architecture": "Computer Organization",
    "graduation project": "Graduation Project Proposal", "senior project": "Graduation Project Proposal",
    "project": "Graduation Project Proposal", "coop": "Co op", "co op": "Co op", "training": "Training",
    "nlp": "Natural Language Processing", "vision": "Image Processing", "robotics": "Robotics",
    "cryptography": "Applied Cryptography", "crypto": "Applied Cryptography", "hacking": "Ethical Hacking",
    "forensics": "Digital Forensics Techniques", "mobile": "Mobile Application Programming",
    "automata": "Formal Languages", "history": "History and Civilization",
    "management": "Principles of Management", "business": "Fundamentals of Business",
}


def _clean(s: str) -> str:
    return " " + re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s.lower())).strip() + " "


class AdvisorService:
    """Program, passed courses, registrations, the study plan and the advisor chat for one database."""

    def __init__(self, db, academics: Optional[AcademicService] = None):
        self.db = db
        self.conn = db.conn
        self._lock = db._lock
        self.academics = academics or AcademicService(db)
        # Optional app.sis.SisService: registration periods, holds, credit limits, fees and waitlists.
        self.sis: Optional[Any] = None

    # ------------------------------------------------------------- helpers
    def _audit(self, event: str, user_id: int, details: str) -> None:
        self.conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, ?, ?)",
            (event, user_id, details[:255]),
        )

    @staticmethod
    def _uid(user: Dict[str, Any]) -> int:
        try:
            return int((user or {})["user_id"])
        except (KeyError, TypeError, ValueError):
            raise AdvisorError("Sign in first.")

    def _term(self, term_id: int) -> Dict[str, Any]:
        term = self.academics.get_term(term_id)
        if not term:
            raise AdvisorError(f"Term #{term_id} not found.")
        return term

    # ------------------------------------------------------------ program
    def program(self, user: Dict[str, Any]) -> Program:
        with self._lock:
            row = self.conn.execute("SELECT program FROM student_programs WHERE user_id = ?",
                                    (self._uid(user),)).fetchone()
        return get_program(row["program"] if row else None)

    def set_program(self, user: Dict[str, Any], code: str) -> Program:
        code = (code or "").upper()
        if code not in PROGRAMS:
            raise AdvisorError(f"Unknown program '{code}'. Choose one of {', '.join(PROGRAMS)}.")
        uid = self._uid(user)
        with self._lock:
            self.conn.execute("INSERT OR REPLACE INTO student_programs (user_id, program) VALUES (?, ?)", (uid, code))
            self._audit("PROGRAM_CHANGED", uid, PROGRAMS[code].name)
        return PROGRAMS[code]

    # ------------------------------------------------------ passed courses
    def completed(self, user: Dict[str, Any]) -> Set[str]:
        with self._lock:
            return {r["course_code"] for r in self.conn.execute(
                "SELECT course_code FROM completed_courses WHERE user_id = ?", (self._uid(user),))}

    def set_completed(self, user: Dict[str, Any], code: str, done: bool = True, grade: str = "") -> None:
        uid, code = self._uid(user), normalize_code(code)
        if is_elective_slot(code):
            raise AdvisorError("Mark the elective course you passed, not the elective slot.")
        if lookup(code) is None and not re.match(r"^[A-Z]{2,5} \d{3}[A-Z]?$", code):
            raise AdvisorError(f"'{code}' is not a course code like MATH 104.")
        with self._lock:
            if done:
                self.conn.execute("INSERT OR REPLACE INTO completed_courses (user_id, course_code, grade) "
                                  "VALUES (?, ?, ?)", (uid, code, (grade or "")[:4]))
            else:
                self.conn.execute("DELETE FROM completed_courses WHERE user_id = ? AND course_code = ?", (uid, code))
            self._audit("COURSE_PASSED" if done else "COURSE_UNPASSED", uid, code)

    def passed_credits(self, user: Dict[str, Any]) -> int:
        return sum(credits_of(c) for c in self.completed(user))

    # ------------------------------------------------------- registrations
    def registrations(self, user: Dict[str, Any], term_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """The student's registered sections, with meetings and rooms."""
        sql = ("""SELECT r.registration_id, r.term_id, r.course_id, r.course_code, c.section, c.title, c.kind,
                         c.instructor, t.name AS term_name, t.start_date, t.code AS term_code, t.term_number
                  FROM registrations r JOIN courses c ON c.course_id = r.course_id JOIN terms t ON t.term_id = r.term_id
                  WHERE r.user_id = ?""")
        params: List[Any] = [self._uid(user)]
        if term_id is not None:
            sql += " AND r.term_id = ?"
            params.append(term_id)
        with self._lock:
            rows = [dict(r) for r in self.conn.execute(sql + " ORDER BY t.start_date, r.course_code", params)]
            for r in rows:
                ms = self.conn.execute(
                    """SELECT m.weekday, m.time_slot, f.room_code FROM course_meetings m
                       JOIN facilities f ON f.facility_id = m.facility_id WHERE m.course_id = ?""",
                    (r["course_id"],)).fetchall()
                r["meetings"] = [(m["weekday"], m["time_slot"]) for m in ms]
                r["rooms"] = sorted({m["room_code"] for m in ms})
                r["schedule"] = describe_meetings(r["meetings"]) if ms else "-"
                r["credits"] = credits_of(r["course_code"], r["kind"])
        return rows

    def drop(self, user: Dict[str, Any], registration_id: int) -> str:
        uid = self._uid(user)
        if self.sis is not None:
            with self._lock:
                row = self.conn.execute("SELECT term_id FROM registrations WHERE registration_id = ? AND user_id = ?",
                                        (registration_id, uid)).fetchone()
            if not row:
                raise AdvisorError("That registration was not found.")
            state, _text = self.sis.registration_window(row["term_id"])
            if state not in ("registration", "add_drop") and not self.sis.is_registrar(user):
                raise AdvisorError("Add / drop is closed for this term. Withdraw from the course (W) on the "
                                   "Student Records page instead.")
            return self.sis.drop(user, registration_id)["course_code"]
        with self._lock:
            row = self.conn.execute("SELECT course_code FROM registrations WHERE registration_id = ? AND user_id = ?",
                                    (registration_id, uid)).fetchone()
            if not row:
                raise AdvisorError("That registration was not found.")
            self.conn.execute("DELETE FROM registrations WHERE registration_id = ?", (registration_id,))
            self._audit("COURSE_DROPPED", uid, row["course_code"])
        return row["course_code"]

    def sections(self, term_id: int) -> Dict[str, List[Dict[str, Any]]]:
        """{course code: [section with meetings, seats, seats_left]} for a term."""
        with self._lock:
            courses = [dict(r) for r in self.conn.execute("SELECT * FROM courses WHERE term_id = ?", (term_id,))]
            meetings = self.conn.execute(
                """SELECT m.course_id, m.weekday, m.time_slot, f.room_code, f.capacity
                   FROM course_meetings m JOIN facilities f ON f.facility_id = m.facility_id WHERE m.term_id = ?""",
                (term_id,)).fetchall()
            taken = {r["course_id"]: r["n"] for r in self.conn.execute(
                "SELECT course_id, COUNT(*) AS n FROM registrations WHERE term_id = ? GROUP BY course_id", (term_id,))}
            try:  # seat limits set by the registrar (app/sis.py)
                limits = {r[0]: r[1] for r in self.conn.execute(
                    "SELECT l.course_id, l.seat_limit FROM sis_seat_limits l JOIN courses c ON c.course_id = l.course_id"
                    " WHERE c.term_id = ?", (term_id,))}
            except sqlite3.OperationalError:
                limits = {}
        by_course: Dict[int, List[Any]] = {}
        for m in meetings:
            by_course.setdefault(m["course_id"], []).append(m)
        result: Dict[str, List[Dict[str, Any]]] = {}
        for c in courses:
            ms = by_course.get(c["course_id"], [])
            if not ms:
                continue  # a section without a room/time can't be registered
            seats = limits.get(c["course_id"], max([m["capacity"] for m in ms] + [c["enrolled"]]))
            c["meetings"] = [(m["weekday"], m["time_slot"]) for m in ms]
            c["rooms"] = sorted({m["room_code"] for m in ms})
            c["schedule"] = describe_meetings(c["meetings"])
            c["seats"] = seats
            c["seats_left"] = seats - taken.get(c["course_id"], 0)
            result.setdefault(c["course_code"], []).append(c)
        for secs in result.values():
            secs.sort(key=lambda s: s["section"])
        return result

    def _status(self, user: Dict[str, Any], term: Dict[str, Any]) -> Tuple[Set[str], Set[str], Set[str]]:
        """(passed, passed + registered in earlier terms, registered in this term)."""
        done = self.completed(user)
        regs = self.registrations(user)
        earlier = {r["course_code"] for r in regs if r["start_date"] < term["start_date"]}
        now = {r["course_code"] for r in regs if r["term_id"] == term["term_id"]}
        return done, done | earlier, now

    @staticmethod
    def _elective_hint(program: Program, secs: Dict[str, Any]) -> str:
        offered = [c for c in program.electives if c in secs]
        if offered:
            return "an elective slot, pick an elective course such as " + ", ".join(offered[:4])
        return "an elective slot, pick a course from the department's elective list"

    def course_options(self, user: Dict[str, Any], term_id: int) -> List[Dict[str, Any]]:
        """Every course of the student's program (and every other course offered this term) with its status."""
        term = self._term(term_id)
        program = self.program(user)
        done, satisfied, now = self._status(user, term)
        filled = program.filled_slots(satisfied | now)
        secs = self.sections(term_id)
        # where the student is in the plan this term: later-year courses are not suggested
        sems = program.semesters
        cohort = program.cohort_index(satisfied)
        position = next((i for i in range(cohort, len(sems)) if sems[i][1] == term["term_number"]), len(sems))
        codes = list(program.courses) + [c for c in program.electives if c not in program.courses]
        codes += sorted(c for c in secs if c not in codes)
        rows = []
        for code in codes:
            course = lookup(code, program)
            sections = secs.get(code, [])
            title = course.title if course else sections[0]["title"]
            kind = sections[0]["kind"] if sections else "Lecture"
            in_plan = code in program.courses
            missing = [p for p in course.prereqs if p not in satisfied] if course else []
            if course and course.slot:
                status = f"Filled by {filled[code]}" if code in filled else "Elective: pick a course"
            elif code in done:
                status = "Passed"
            elif code in now:
                status = "Registered"
            elif code in satisfied:
                status = "In progress"
            elif course and in_plan and term["term_number"] not in course.terms:
                status = f"{course.short_offered} only"
            elif not sections:
                status = "No open section"
            elif missing:
                status = "Needs " + ", ".join(missing)
            elif all(s["seats_left"] <= 0 for s in sections):
                status = "Full"
            elif in_plan and program.index(code) > position:
                status = f"Later in plan (Year {course.year})"
            else:
                status = "Can register"
            rows.append({
                "course_code": code, "title": title, "credits": credits_of(code, kind),
                "status": status, "eligible": status == "Can register",
                "prereqs": list(course.prereqs) if course else [], "opens": program.unlocks(code),
                "sections": len(sections), "in_program": in_plan, "elective": bool(course and course.elective),
                "slot": bool(course and course.slot), "year": course.year if course and in_plan else 0,
                "index": program.index(code) if in_plan else 99,
                "offered": course.offered if course else "This term",
            })
        return rows

    def eligible(self, user: Dict[str, Any], term_id: int) -> List[str]:
        """Plan courses the student can register this term, in plan order."""
        return [r["course_code"] for r in self.course_options(user, term_id) if r["eligible"] and r["in_program"]]

    def auto_register(self, user: Dict[str, Any], term_id: int, wanted: Iterable[str],
                      max_credits: int = DEFAULT_MAX_CREDITS) -> RegistrationResult:
        """Sign the student up for as many wanted courses as possible in one term.

        Prerequisites must be passed (or registered in an earlier term), and the
        section search picks a timetable with no clashes (including courses
        already registered), free seats and at most ``max_credits`` credits.
        Earlier courses in ``wanted`` win when not everything fits.
        """
        uid = self._uid(user)
        term = self._term(term_id)
        program = self.program(user)
        max_credits = max(MIN_CREDITS, min(MAX_CREDITS, int(max_credits)))
        result = RegistrationResult(term["name"])
        if self.sis is not None:
            block = self.sis.registration_block(user, term_id)
            if block:
                result.skipped = [(normalize_code(c), block) for c in wanted if normalize_code(c)]
                return result
            max_credits = min(max_credits, self.sis.max_credits(user, term_id))
        done, satisfied, now = self._status(user, term)
        current = self.registrations(user, term_id)
        busy: Set[Tuple[int, str]] = set()
        for r in current:
            busy |= set(r["meetings"])
        used_credits = sum(r["credits"] for r in current)
        secs = self.sections(term_id)

        codes: List[str] = []
        for raw in wanted:
            code = normalize_code(raw)
            if code and code not in codes:
                codes.append(code)

        candidates: List[str] = []
        for code in codes:
            course = lookup(code, program)
            if course and course.slot:
                result.skipped.append((code, self._elective_hint(program, secs)))
            elif code in done:
                result.skipped.append((code, "already passed"))
            elif code in now:
                result.skipped.append((code, "already registered this term"))
            elif code in satisfied:
                result.skipped.append((code, "already registered in an earlier term"))
            elif course is None and code not in secs:
                result.skipped.append((code, "not a course in the catalogue"))
            elif course and code in program.courses and term["term_number"] not in course.terms:
                result.skipped.append((code, f"only offered in the {course.offered}"))
            elif code not in secs:
                result.skipped.append((code, "no section with a room and time this term"))
            else:
                missing = [p for p in (course.prereqs if course else ()) if p not in satisfied]
                if missing:
                    result.skipped.append((code, "needs " + ", ".join(missing) + " first"))
                elif all(s["seats_left"] <= 0 for s in secs[code]):
                    result.skipped.append((code, "every section is full"))
                else:
                    candidates.append(code)

        options = [(c, sorted((s for s in secs[c] if s["seats_left"] > 0), key=lambda s: -s["seats_left"]),
                    credits_of(c, secs[c][0]["kind"])) for c in candidates]
        # Best = most courses, then most credits, then the earliest-wanted courses.
        best: Dict[str, Any] = {"score": (-1, -1, ()), "pick": []}
        nodes = [0]

        def search(i: int, slots: Set[Tuple[int, str]], credits: int, pick: List[Dict[str, Any]]) -> None:
            nodes[0] += 1
            if nodes[0] > SEARCH_LIMIT:
                return
            score = (len(pick), credits, tuple(sorted(-codes.index(s["course_code"]) for s in pick)))
            if score > best["score"]:
                best["score"], best["pick"] = score, list(pick)
            if i == len(options) or len(pick) + len(options) - i < best["score"][0]:
                return
            _code, opts, cr = options[i]
            if credits + cr <= max_credits:
                for s in opts:
                    if not (_slots(s) & slots):
                        pick.append(s)
                        search(i + 1, slots | _slots(s), credits + cr, pick)
                        pick.pop()
            search(i + 1, slots, credits, pick)

        search(0, set(busy), used_credits, [])
        chosen = {s["course_code"]: s for s in best["pick"]}
        final_credits = best["score"][1] if best["pick"] else used_credits
        final_slots = set(busy) | {m for s in chosen.values() for m in _slots(s)}
        for code, opts, cr in options:
            if code in chosen:
                continue
            if all(_slots(s) & busy for s in opts):
                why = "clashes with courses you were already registered for"
            elif final_credits + cr > max_credits:
                why = f"would go over your {max_credits}-credit limit"
            elif all(_slots(s) & final_slots for s in opts):
                why = "every section clashes with your new timetable"
            else:
                why = "no section fits with the rest of your timetable"
            result.skipped.append((code, why))

        with self._lock:
            for code, s in chosen.items():
                try:
                    self.conn.execute(
                        "INSERT INTO registrations (user_id, course_id, term_id, course_code) VALUES (?, ?, ?, ?)",
                        (uid, s["course_id"], term_id, code))
                except Exception as exc:  # pragma: no cover - unique race
                    result.skipped.append((code, str(exc)))
                    continue
                result.registered.append({
                    "course_code": code, "section": s["section"], "title": s["title"], "schedule": s["schedule"],
                    "rooms": s["rooms"], "instructor": s["instructor"], "credits": credits_of(code, s["kind"])})
            if result.registered and self.sis is not None:
                self.sis.assess_term(user, term_id)
            if result.registered:
                self._audit("COURSE_REGISTERED", uid, f"{term['name']}: " + ", ".join(
                    f"{r['course_code']}-{r['section']}" for r in result.registered))
        result.registered.sort(key=lambda r: r["course_code"])
        return result

    # ----------------------------------------------------------- the plan
    def study_plan(self, user: Dict[str, Any], start_term_id: Optional[int] = None,
                   max_credits: int = DEFAULT_MAX_CREDITS) -> StudyPlan:
        """Plan from ``start_term_id`` (default: the current or next term) to graduation."""
        term = self.academics.get_term(start_term_id) if start_term_id else self.academics.default_term()
        if term is None:
            today = datetime.date.today()
            start = ((today.year if today.month >= 8 else today.year - 1), 1)
        else:
            start = (int(term["code"].split("-")[0]), int(term["term_number"]))
        done = self.completed(user)
        registered: Dict[Tuple[int, int], List[str]] = {}
        for r in self.registrations(user):
            key = (int(r["term_code"].split("-")[0]), int(r["term_number"]))
            if key >= start:
                registered.setdefault(key, []).append(r["course_code"])
            else:
                done.add(r["course_code"])  # registered before the plan starts: counts as passed
        return build_study_plan(self.program(user), done, start[0], start[1], max_credits, registered)

    def register_plan_term(self, user: Dict[str, Any], term_id: int,
                           max_credits: int = DEFAULT_MAX_CREDITS) -> RegistrationResult:
        """Auto-register the courses the study plan puts in ``term_id``."""
        plan = self.study_plan(user, term_id, max_credits)
        first = plan.terms[0] if plan.terms else None
        term = self._term(term_id)
        codes = [c.code for c in first.courses] if first and first.term_number == term["term_number"] else []
        return self.auto_register(user, term_id, codes, max_credits)

    # ------------------------------------------------------ advisor chat
    def find_courses(self, text: str, program: Optional[Program] = None, extra_codes: Iterable[str] = ()) -> List[str]:
        """Course codes mentioned in ``text`` by code ('csc231', 'MATH 109') or by name ('calculus')."""
        program = program or PROGRAMS[DEFAULT_PROGRAM]
        known: Set[str] = set(extra_codes)
        for p in PROGRAMS.values():
            known |= set(p.courses) | set(p.electives)
        hits: Dict[str, int] = {}      # code -> position in the text, to keep the student's order
        low = " " + re.sub(r"[^a-z0-9 ]", " ", text.lower()) + " "   # same length as the text, plus 2
        for m in re.finditer(r"\b([a-z]{2,5}) ?(\d{3})([a-z]?)\b", low):
            code = f"{m.group(1).upper()} {m.group(2)}{m.group(3).upper()}"
            if code not in known:
                code = f"{m.group(1).upper()} {m.group(2)}"
            if code in known:
                hits.setdefault(code, m.start())
                low = low[:m.start()] + " " * (m.end() - m.start()) + low[m.end():]
        # Titles of the student's program first, then the rest; longest titles first.
        ordered: List[CatalogCourse] = list(program.courses.values()) + list(program.electives.values())
        for p in PROGRAMS.values():
            ordered += [c for c in list(p.courses.values()) + list(p.electives.values()) if c not in ordered]
        titles: List[Tuple[str, str]] = []
        for c in ordered:
            if not c.slot and c.code not in {t[0] for t in titles}:
                titles.append((c.code, _clean(c.title)))
        def take(phrase: str) -> Optional[int]:
            nonlocal low
            squeezed = re.sub(r" +", " ", low)
            if phrase not in squeezed:
                return None
            # find the phrase in the un-squeezed text, allowing several spaces between words
            pattern = r" +".join(re.escape(w) for w in phrase.split())
            m = re.search(r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])", low)
            if not m:
                return None
            low = low[:m.start()] + " " * (m.end() - m.start()) + low[m.end():]
            return m.start()

        for code, t in sorted(titles, key=lambda kv: -len(kv[1])):
            pos = take(t)
            if pos is not None:
                hits.setdefault(code, pos)
        for alias, fragment in sorted(ALIASES.items(), key=lambda kv: -len(kv[0])):
            pos = take(f" {alias} ")
            if pos is not None:
                frag = _clean(fragment)
                hit = next((code for code, t in titles if frag in t), None)
                if hit:
                    hits.setdefault(hit, pos)
        return sorted(hits, key=lambda c: hits[c])

    def ask(self, user: Dict[str, Any], term_id: int, text: str,
            max_credits: int = DEFAULT_MAX_CREDITS) -> Dict[str, Any]:
        """Answer a plain-English request. Returns {"answer": str, "action": str, "result": RegistrationResult?}."""
        q = (text or "").strip()
        low = q.lower()
        if not q:
            return {"answer": "Ask me to register courses, explain prerequisites or show your plan.", "action": "help"}
        term = self._term(term_id)
        program = self.program(user)
        codes = self.find_courses(q, program, self.sections(term_id))
        # "sing" is a common typo of "sign"
        strong = re.search(r"\b(sign|sing|signup|register|enrol+|put me|add me|auto)\b", low)
        weak = re.search(r"\b(add|take|join|get me)\b", low)
        question = q.endswith("?") or re.match(r"^(what|which|can i|could i|how|do i|am i)\b", low)
        wants_drop = re.search(r"\b(drop|withdraw|remove|unregister)\b", low)
        wants_prereq = re.search(r"\b(need|needs|prereq\w*|pre-?requisite\w*|require\w*|before|unlock\w*|open\w*|chain)\b",
                                 low)
        wants_plan = re.search(r"\b(plan|roadmap|graduat\w*|year by year|every year|each year|semester by)\b", low)
        everything = re.search(r"\b(all|every|everything|eligible|can take|full load|max\w*)\b", low)

        if wants_drop and codes:
            regs = {r["course_code"]: r for r in self.registrations(user, term_id)}
            dropped = [self.drop(user, regs[c]["registration_id"]) for c in codes if c in regs]
            missing = [c for c in codes if c not in regs]
            answer = ("Dropped " + ", ".join(dropped) + "." if dropped else "Nothing dropped.")
            if missing:
                answer += " Not registered this term: " + ", ".join(missing) + "."
            return {"answer": answer, "action": "drop"}

        if wants_prereq and codes and not strong:
            done, satisfied, _now = self._status(user, term)
            lines = []
            for code in codes[:3]:
                course = lookup(code, program)
                if not course:
                    lines.append(f"{code} has no prerequisites on record.")
                    continue
                source = program if program.get(code) else next(p for p in PROGRAMS.values() if p.get(code))
                todo = [c for c in source.all_prerequisites(code) if c not in satisfied]
                text_ = f"{code} {course.title} needs {', '.join(course.prereqs) or 'no prerequisite'}."
                path = source.longest_chain(code)
                if len(path) > 2:
                    text_ += " Chain: " + " → ".join(path) + "."
                if code in done:
                    text_ += " You have passed it."
                elif todo:
                    text_ += f" You still need {len(todo)} course(s): " + ", ".join(todo) + "."
                else:
                    text_ += " You have everything you need for it."
                opens = program.unlocks(code)
                if opens:
                    text_ += " It opens " + ", ".join(opens) + "."
                lines.append(text_)
            return {"answer": " ".join(lines), "action": "prereq", "codes": codes}

        if wants_plan and not strong:
            plan = self.study_plan(user, term_id, max_credits)
            first = "; ".join(f"{t.label}: " + ", ".join(c.code for c in t.courses) for t in plan.terms[:2])
            return {"answer": plan.summary() + (" Next: " + first + "." if first else ""), "action": "plan"}

        if question and not strong and (everything or weak):
            ok = self.eligible(user, term_id)
            answer = (f"In {term['name']} you can register: " + ", ".join(ok) + ". Say 'register everything I "
                      "can take' to sign up for them." if ok else f"Nothing is open for you in {term['name']}.")
            return {"answer": answer, "action": "eligible", "codes": ok}

        if strong or weak or (codes and not wants_prereq):
            if not codes and re.search(r"\bplan\b", low):
                result = self.register_plan_term(user, term_id, max_credits)
            elif not codes and everything:
                result = self.auto_register(user, term_id, self.eligible(user, term_id), max_credits)
            elif not codes:
                return {"answer": "Which courses? Name them (e.g. 'CSC 231 and Calculus'), say 'everything I can "
                                  "take', or 'register my plan'.", "action": "help"}
            else:
                result = self.auto_register(user, term_id, codes, max_credits)
            return {"answer": result.summary(), "action": "register", "result": result}

        return {"answer": ("I can register you for courses ('sign me up for CSC 231 and calculus', 'register "
                           "everything I can take', 'register my plan'), drop one ('drop MATH 232'), explain "
                           "prerequisites ('what do I need for machine learning?') or show your plan ('plan my years')."),
                "action": "help"}
