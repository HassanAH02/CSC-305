"""AI academic advisor: prerequisites, a year-by-year study plan and automatic registration.

* :data:`PROGRAM` is the degree catalogue (BSc in Computer Science, CCSIT): every
  course with its credits, the terms it is offered in, its prerequisites
  ("you need MATH 100 before MATH 101 Calculus I") and its co-requisites (a lab
  goes with its lecture).
* :func:`build_study_plan` lays out every remaining course term by term until
  graduation. It respects prerequisites and term offerings and schedules the
  longest prerequisite chains first, so no chain delays graduation.
* :meth:`AdvisorService.auto_register` signs a student up for the courses they
  want in a term. It checks prerequisites, adds the lab that goes with a
  lecture, and searches the course sections for a timetable without clashes,
  with free seats and within the credit limit.
* :meth:`AdvisorService.ask` understands plain-English requests such as
  "sign me up for calculus and data structures", "register everything I can
  take", "what do I need for deep learning?" or "show my plan".
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .academics import DAY_SHORT, TEACHING_DAYS, TERM_NAMES, AcademicService

PROGRAM_NAME = "BSc in Computer Science (CCSIT)"
ELECTIVES_REQUIRED = 4
DEFAULT_MAX_CREDITS = 18
MIN_CREDITS = 3
MAX_CREDITS = 21
CREDITS_PER_YEAR = 32           # used to estimate the year of study
KIND_CREDITS = {"Lecture": 3, "Lab": 1, "Seminar": 2}
SEARCH_LIMIT = 200_000          # nodes explored by the section search


@dataclass(frozen=True)
class CatalogCourse:
    code: str
    title: str
    credits: int
    terms: Tuple[int, ...]               # 1 = First Semester, 2 = Second Semester
    year: int                            # recommended year of study
    prereqs: Tuple[str, ...] = ()        # passed before
    coreqs: Tuple[str, ...] = ()         # passed before or taken in the same term
    required: bool = True

    @property
    def offered(self) -> str:
        if set(self.terms) == {1, 2}:
            return "Both terms"
        return " & ".join(TERM_NAMES[t] for t in self.terms)

    @property
    def department(self) -> str:
        return self.code.split(" ")[0]


def _c(code: str, title: str, credits: int, terms: Sequence[int], year: int, prereqs: Sequence[str] = (),
       coreqs: Sequence[str] = (), required: bool = True) -> CatalogCourse:
    return CatalogCourse(code, title, credits, tuple(terms), year, tuple(prereqs), tuple(coreqs), required)


PROGRAM: Dict[str, CatalogCourse] = {c.code: c for c in [
    # ---- Year 1
    _c("MATH 100", "Pre-Calculus Mathematics", 3, (1,), 1),
    _c("CS 101", "Introduction to Programming", 3, (1,), 1),
    _c("CS 101L", "Introduction to Programming Lab", 1, (1,), 1, coreqs=["CS 101"]),
    _c("MATH 101", "Calculus I", 3, (1, 2), 1, ["MATH 100"]),
    _c("CS 102", "Object-Oriented Programming", 3, (2,), 1, ["CS 101"]),
    _c("CS 102L", "Object-Oriented Programming Lab", 1, (2,), 1, ["CS 101L"], ["CS 102"]),
    _c("ENGL 101", "English Language I", 3, (1, 2), 1),
    _c("ENGL 102", "English Language II", 3, (2,), 1, ["ENGL 101"]),
    _c("PHYS 101", "General Physics I", 3, (1,), 1, coreqs=["MATH 100"]),
    _c("PHYS 102", "General Physics II", 3, (2,), 1, ["PHYS 101"], ["MATH 101"]),
    _c("ISLM 101", "Islamic Culture I", 2, (1,), 1),
    _c("COMM 101", "Communication Skills", 2, (2,), 1, ["ENGL 101"]),
    # ---- Year 2
    _c("MATH 241", "Discrete Mathematics", 3, (1,), 2, ["MATH 100"]),
    _c("MATH 210", "Linear Algebra", 3, (1,), 2, ["MATH 101"]),
    _c("MATH 102", "Calculus II", 3, (2,), 2, ["MATH 101"]),
    _c("MATH 250", "Probability and Statistics", 3, (2,), 2, ["MATH 101"]),
    _c("CS 210", "Data Structures", 3, (1,), 2, ["CS 102"]),
    _c("CS 210L", "Data Structures Lab", 1, (1,), 2, ["CS 102L"], ["CS 210"]),
    _c("CS 220", "Algorithms", 3, (2,), 2, ["CS 210", "MATH 241"]),
    _c("CE 201", "Digital Logic Design", 3, (1,), 2, ["CS 101"]),
    _c("CE 201L", "Digital Logic Design Lab", 1, (1,), 2, coreqs=["CE 201"]),
    _c("CE 310", "Computer Architecture", 3, (2,), 2, ["CE 201"]),
    _c("CIS 220", "Systems Analysis and Design", 3, (1,), 2, ["CS 101"]),
    _c("NET 230", "Computer Networks", 3, (1,), 2, ["CS 101"]),
    _c("NET 230L", "Computer Networks Lab", 1, (1,), 2, coreqs=["NET 230"]),
    # ---- Year 3
    _c("CSC 305", "Software Engineering", 3, (1,), 3, ["CS 210"]),
    _c("CSC 306", "Software Project Management", 3, (2,), 3, ["CSC 305"]),
    _c("CS 311", "Database Systems", 3, (1,), 3, ["CS 210"]),
    _c("CS 311L", "Database Systems Lab", 1, (1,), 3, ["CS 210L"], ["CS 311"]),
    _c("CS 330", "Operating Systems", 3, (1,), 3, ["CS 210", "CE 310"]),
    _c("CS 320", "Software Testing and Quality", 3, (2,), 3, ["CSC 305"]),
    _c("CS 320L", "Software Testing Lab", 1, (2,), 3, coreqs=["CS 320"]),
    _c("ARTI 303", "Programming for AI", 3, (1,), 3, ["CS 102", "MATH 101"]),
    _c("ARTI 303L", "Programming for AI Lab", 1, (1,), 3, coreqs=["ARTI 303"]),
    _c("ARTI 304", "Machine Learning", 3, (2,), 3, ["ARTI 303", "MATH 250", "MATH 210"]),
    _c("ARTI 304L", "Machine Learning Lab", 1, (2,), 3, ["ARTI 303L"], ["ARTI 304"]),
    _c("CIS 330", "Data Science and Analytics", 3, (2,), 3, ["CS 102", "MATH 250"]),
    _c("CYS 301", "Information Security", 3, (1,), 3, ["NET 230"]),
    # ---- Year 4
    _c("ARTI 410", "Deep Learning", 3, (1,), 4, ["ARTI 304", "MATH 102"]),
    _c("CS 499", "Senior Project Seminar", 3, (1, 2), 4, ["CSC 306", "CS 311"]),
    # ---- Electives (ELECTIVES_REQUIRED of these)
    _c("ARTI 420", "Natural Language Processing", 3, (2,), 4, ["ARTI 304"], required=False),
    _c("ARTI 430", "Computer Vision", 3, (2,), 4, ["ARTI 304", "MATH 210"], required=False),
    _c("ARTI 495", "AI Research Seminar", 2, (2,), 4, ["ARTI 304"], required=False),
    _c("CS 340", "Human-Computer Interaction and Graphics", 3, (2,), 3, ["CS 210", "MATH 210"], required=False),
    _c("CIS 340", "Web Development Lab", 3, (1,), 3, ["CS 102"], required=False),
    _c("CIS 350", "Enterprise Systems", 3, (2,), 3, ["CIS 220"], required=False),
    _c("CIS 495", "Capstone Tutorial", 2, (1,), 4, ["CIS 350"], required=False),
    _c("CE 350", "Embedded Systems", 3, (1,), 3, ["CE 310"], required=False),
    _c("CE 420", "IoT and Robotics Lab", 3, (2,), 4, ["CE 350"], required=False),
    _c("NET 340", "Wireless Networks", 3, (2,), 3, ["NET 230"], required=False),
    _c("CYS 320", "Ethical Hacking Lab", 3, (2,), 4, ["CYS 301"], required=False),
]}

DEFAULT_ELECTIVES = ("ARTI 420", "ARTI 430", "CS 340", "CIS 340")


def required_courses() -> List[str]:
    return [c.code for c in PROGRAM.values() if c.required]


def elective_courses() -> List[str]:
    return [c.code for c in PROGRAM.values() if not c.required]


def program_credits(electives: Sequence[str] = DEFAULT_ELECTIVES) -> int:
    return sum(PROGRAM[c].credits for c in required_courses()) + sum(
        PROGRAM[c].credits for c in electives[:ELECTIVES_REQUIRED] if c in PROGRAM)


def credits_of(code: str, kind: str = "Lecture") -> int:
    course = PROGRAM.get(code)
    return course.credits if course else KIND_CREDITS.get(kind, 3)


def normalize_code(text: str) -> str:
    """'cs210l' / 'CS-210L' / 'cs 210 l' -> 'CS 210L'."""
    m = re.match(r"^\s*([A-Za-z]{2,5})[\s_.-]*(\d{3})\s*([A-Za-z]?)\s*$", text or "")
    if not m:
        return (text or "").strip().upper()
    return f"{m.group(1).upper()} {m.group(2)}{m.group(3).upper()}"


# ---------------------------------------------------------------------------
# Prerequisite graph
# ---------------------------------------------------------------------------

def unlocks(code: str) -> List[str]:
    """Courses that list ``code`` as a prerequisite or co-requisite (what it opens)."""
    return sorted(c.code for c in PROGRAM.values() if code in c.prereqs or code in c.coreqs)


def all_prerequisites(code: str) -> List[str]:
    """Every course needed before ``code`` (prerequisites of prerequisites too), in study order."""
    seen: Dict[str, int] = {}

    def visit(c: str, depth: int) -> None:
        course = PROGRAM.get(c)
        if not course:
            return
        for p in course.prereqs + course.coreqs:
            if seen.get(p, -1) < depth:
                seen[p] = depth
                visit(p, depth + 1)

    visit(code, 0)
    return sorted(seen, key=lambda c: (-seen[c], PROGRAM[c].year if c in PROGRAM else 9, c))


def longest_chain(code: str) -> List[str]:
    """The longest prerequisite path ending at ``code``, e.g. MATH 100 → MATH 101 → MATH 102."""
    course = PROGRAM.get(code)
    if not course or not course.prereqs:
        return [code]
    best = max((longest_chain(p) for p in course.prereqs), key=len)
    return best + [code]


def chain_length(code: str, _memo: Optional[Dict[str, int]] = None) -> int:
    """Length of the longest prerequisite chain that starts at ``code`` (1 = opens nothing)."""
    memo = _memo if _memo is not None else {}
    if code not in memo:
        memo[code] = 1  # guard against cycles
        memo[code] = 1 + max((chain_length(n, memo) for n in unlocks(code) if code in PROGRAM[n].prereqs), default=0)
    return memo[code]


def prerequisite_tree(code: str, done: Iterable[str] = (), in_progress: Iterable[str] = ()) -> List[str]:
    """Indented text tree of what ``code`` needs, marking passed (✓) and in-progress (…) courses."""
    done, in_progress = set(done), set(in_progress)

    def mark(c: str) -> str:
        return " ✓" if c in done else (" … in progress" if c in in_progress else "")

    def title(c: str) -> str:
        return f"{c}  {PROGRAM[c].title}" if c in PROGRAM else c

    lines = [title(code) + mark(code)]

    def walk(c: str, prefix: str) -> None:
        course = PROGRAM.get(c)
        if not course:
            return
        kids = [(p, "") for p in course.prereqs] + [(p, " (same term or before)") for p in course.coreqs]
        for i, (p, note) in enumerate(kids):
            last = i == len(kids) - 1
            lines.append(f"{prefix}{'└─ ' if last else '├─ '}{title(p)}{note}{mark(p)}")
            walk(p, prefix + ("   " if last else "│  "))

    walk(code, "")
    return lines


def missing_prerequisites(code: str, satisfied: Set[str], same_term: Set[str] = frozenset()) -> List[str]:
    course = PROGRAM.get(code)
    if not course:
        return []
    missing = [p for p in course.prereqs if p not in satisfied]
    missing += [p for p in course.coreqs if p not in satisfied and p not in same_term]
    return missing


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
        return f"Year {self.year_of_study} · {TERM_NAMES[self.term_number]} {self.academic_year}"


@dataclass
class StudyPlan:
    terms: List[PlanTerm]
    done: Set[str]
    electives: List[str]
    unplaced: Dict[str, str] = field(default_factory=dict)
    max_credits: int = DEFAULT_MAX_CREDITS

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
            return "Every course of the program is done. Congratulations!"
        text = (f"{self.remaining_credits} credits left over {len(self.terms)} terms"
                + (f"; you graduate after {TERM_NAMES[self.graduation.term_number]} {self.graduation.academic_year}"
                   if self.graduation else ""))
        if self.unplaced:
            text += f". {len(self.unplaced)} course(s) could not be planned"
        return text + "."


def _year_label(start_year: int) -> str:
    return f"{start_year}/{start_year + 1}"


def year_of_study(passed_credits: int) -> int:
    return max(1, min(4, 1 + passed_credits // CREDITS_PER_YEAR))


def build_study_plan(done: Iterable[str], start_year: int, start_term: int = 1,
                     electives: Optional[Sequence[str]] = None, max_credits: int = DEFAULT_MAX_CREDITS,
                     registered: Optional[Dict[Tuple[int, int], Iterable[str]]] = None,
                     max_terms: int = 14) -> StudyPlan:
    """Plan every remaining program course term by term.

    ``done`` are passed courses; ``registered`` maps (academic start year, term
    number) to course codes the student is already signed up for, which stay in
    that term. Each term gets courses whose prerequisites are passed in an
    earlier term and whose co-requisites are passed or taken in the same term,
    offered that term, up to ``max_credits``. Courses that open the longest
    chains go first.
    """
    done = {normalize_code(c) for c in done}
    max_credits = max(MIN_CREDITS, min(MAX_CREDITS, int(max_credits)))
    chosen = [e for e in (electives if electives is not None else DEFAULT_ELECTIVES) if e in PROGRAM]
    chosen = [e for e in chosen if not PROGRAM[e].required]
    target = set(required_courses()) | set(chosen)
    # Passed electives count towards the elective requirement.
    target |= {c for c in done if c in PROGRAM}
    todo = {c for c in target if c not in done}
    registered = {k: {normalize_code(c) for c in v} for k, v in (registered or {}).items()}
    for codes in registered.values():
        todo |= {c for c in codes if c in PROGRAM and c not in done}

    memo: Dict[str, int] = {}
    priority = {c: (-chain_length(c, memo), PROGRAM[c].year, PROGRAM[c].credits == 1, c) for c in PROGRAM}
    plan = StudyPlan(terms=[], done=set(done), electives=chosen, max_credits=max_credits)
    passed = set(done)
    year, term = start_year, start_term
    level = year_of_study(sum(PROGRAM[c].credits for c in done if c in PROGRAM))
    for _ in range(max_terms):
        if not todo:
            break
        pt = PlanTerm(_year_label(year), term, level)
        fixed = [c for c in sorted(registered.get((year, term), ())) if c in todo]
        taken: Set[str] = set()
        credits = 0
        for c in fixed:
            pt.courses.append(PROGRAM[c])
            pt.registered.add(c)
            taken.add(c)
            credits += PROGRAM[c].credits
        # Greedy fill: lecture first, then its labs as soon as their co-requisite is in.
        progress = True
        while progress:
            progress = False
            for c in sorted(todo - taken, key=lambda x: priority[x]):
                course = PROGRAM[c]
                if term not in course.terms or credits + course.credits > max_credits:
                    continue
                if missing_prerequisites(c, passed, taken):
                    continue
                labs = [l for l in sorted(todo - taken) if c in PROGRAM[l].coreqs and term in PROGRAM[l].terms
                        and not [p for p in PROGRAM[l].prereqs if p not in passed]]
                lab_credits = sum(PROGRAM[l].credits for l in labs)
                if credits + course.credits + lab_credits > max_credits:
                    labs = []
                for x in [c] + labs:
                    pt.courses.append(PROGRAM[x])
                    taken.add(x)
                    credits += PROGRAM[x].credits
                progress = True
                break
        pt.courses.sort(key=lambda c: (c.code not in pt.registered, priority[c.code]))
        if pt.courses:
            plan.terms.append(pt)
        passed |= taken
        todo -= taken
        if term == 2:
            year += 1
            level = min(level + 1, 6)
        term = 2 if term == 1 else 1
    for c in sorted(todo):
        missing = [p for p in PROGRAM[c].prereqs if p not in passed]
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
    added_labs: List[str] = field(default_factory=list)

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
        if self.added_labs:
            parts.append("Added the lab that goes with its lecture: " + ", ".join(self.added_labs) + ".")
        by_reason: Dict[str, List[str]] = {}
        for code, why in self.skipped:
            by_reason.setdefault(why, []).append(code)
        for why, codes in by_reason.items():
            parts.append(f"Not registered, {why}: {', '.join(codes)}." if len(codes) > 1 or "," in codes[0]
                         else f"{codes[0]}: {why}.")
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


class AdvisorService:
    """Passed courses, registrations, the study plan and the advisor chat for one database."""

    def __init__(self, db, academics: Optional[AcademicService] = None):
        self.db = db
        self.conn = db.conn
        self._lock = db._lock
        self.academics = academics or AcademicService(db)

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

    # ------------------------------------------------------ passed courses
    def completed(self, user: Dict[str, Any]) -> Set[str]:
        with self._lock:
            return {r["course_code"] for r in self.conn.execute(
                "SELECT course_code FROM completed_courses WHERE user_id = ?", (self._uid(user),))}

    def set_completed(self, user: Dict[str, Any], code: str, done: bool = True, grade: str = "") -> None:
        uid, code = self._uid(user), normalize_code(code)
        if not re.match(r"^[A-Z]{2,5} \d{3}[A-Z]?$", code):
            raise AdvisorError(f"'{code}' is not a course code like CS 101.")
        with self._lock:
            if done:
                self.conn.execute("INSERT OR REPLACE INTO completed_courses (user_id, course_code, grade) VALUES (?, ?, ?)",
                                  (uid, code, (grade or "")[:4]))
            else:
                self.conn.execute("DELETE FROM completed_courses WHERE user_id = ? AND course_code = ?", (uid, code))
            self._audit("COURSE_PASSED" if done else "COURSE_UNPASSED", uid, code)

    def passed_credits(self, user: Dict[str, Any]) -> int:
        return sum(credits_of(c) for c in self.completed(user))

    # ------------------------------------------------------- registrations
    def registrations(self, user: Dict[str, Any], term_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """The student's registered sections, with meetings and rooms."""
        sql = ("""SELECT r.registration_id, r.term_id, r.course_id, r.course_code, c.section, c.title, c.kind,
                         c.instructor, t.name AS term_name, t.start_date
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
        with self._lock:
            row = self.conn.execute("SELECT course_code FROM registrations WHERE registration_id = ? AND user_id = ?",
                                    (registration_id, uid)).fetchone()
            if not row:
                raise AdvisorError("That registration was not found.")
            code = row["course_code"]
            # Dropping a lecture also drops a lab that depends on it in the same term.
            term_id = self.conn.execute("SELECT term_id FROM registrations WHERE registration_id = ?",
                                        (registration_id,)).fetchone()["term_id"]
            labs = [c for c in unlocks(code) if code in PROGRAM[c].coreqs and c not in self.completed(user)]
            self.conn.execute("DELETE FROM registrations WHERE registration_id = ?", (registration_id,))
            dropped = [code]
            for lab in labs:
                if self.conn.execute("DELETE FROM registrations WHERE user_id = ? AND term_id = ? AND course_code = ?",
                                     (uid, term_id, lab)).rowcount:
                    dropped.append(lab)
            self._audit("COURSE_DROPPED", uid, ", ".join(dropped))
        return ", ".join(dropped)

    def _seats_taken(self, course_id: int) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM registrations WHERE course_id = ?", (course_id,)).fetchone()[0]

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
        by_course: Dict[int, List[Any]] = {}
        for m in meetings:
            by_course.setdefault(m["course_id"], []).append(m)
        result: Dict[str, List[Dict[str, Any]]] = {}
        for c in courses:
            ms = by_course.get(c["course_id"], [])
            if not ms:
                continue  # a section without a room/time can't be registered
            seats = max([m["capacity"] for m in ms] + [c["enrolled"]])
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

    def course_options(self, user: Dict[str, Any], term_id: int) -> List[Dict[str, Any]]:
        """Every program course (and every other course offered this term) with its status for the student."""
        term = self._term(term_id)
        done, satisfied, now = self._status(user, term)
        secs = self.sections(term_id)
        codes = list(PROGRAM) + sorted(c for c in secs if c not in PROGRAM)
        rows = []
        for code in codes:
            course = PROGRAM.get(code)
            sections = secs.get(code, [])
            title = course.title if course else sections[0]["title"]
            kind = sections[0]["kind"] if sections else "Lecture"
            missing = missing_prerequisites(code, satisfied, now)
            if code in done:
                status = "Passed"
            elif code in now:
                status = "Registered"
            elif code in satisfied:
                status = "In progress"
            elif course and term["term_number"] not in course.terms:
                status = "Not offered this term"
            elif not sections:
                status = "No open section"
            elif missing:
                status = "Needs " + ", ".join(missing)
            elif all(s["seats_left"] <= 0 for s in sections):
                status = "Full"
            else:
                status = "Can register"
            rows.append({
                "course_code": code, "title": title, "credits": credits_of(code, kind),
                "status": status, "eligible": status == "Can register",
                "prereqs": list(course.prereqs) if course else [],
                "coreqs": list(course.coreqs) if course else [],
                "opens": unlocks(code), "sections": len(sections),
                "required": course.required if course else False, "in_program": bool(course),
                "year": course.year if course else 0, "offered": course.offered if course else "This term",
            })
        return rows

    def eligible(self, user: Dict[str, Any], term_id: int, program_only: bool = True) -> List[str]:
        return [r["course_code"] for r in self.course_options(user, term_id)
                if r["eligible"] and (r["in_program"] or not program_only)]

    def auto_register(self, user: Dict[str, Any], term_id: int, wanted: Iterable[str],
                      max_credits: int = DEFAULT_MAX_CREDITS, add_labs: bool = True) -> RegistrationResult:
        """Sign the student up for as many wanted courses as possible in one term.

        Prerequisites must be passed (or registered in an earlier term), labs
        are added with their lecture, and the section search picks a timetable
        with no clashes (including courses already registered), free seats and
        at most ``max_credits`` credits in the term.
        """
        uid = self._uid(user)
        term = self._term(term_id)
        max_credits = max(MIN_CREDITS, min(MAX_CREDITS, int(max_credits)))
        result = RegistrationResult(term["name"])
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
        if add_labs:
            for code in list(codes):
                for lab in unlocks(code):
                    if (code in PROGRAM[lab].coreqs and lab.endswith("L") and lab not in codes and lab not in done and lab not in now
                            and lab in secs and not [p for p in PROGRAM[lab].prereqs if p not in satisfied]):
                        codes.append(lab)
                        result.added_labs.append(lab)

        candidates: List[str] = []
        for code in codes:
            course = PROGRAM.get(code)
            if code in done:
                result.skipped.append((code, "already passed"))
            elif code in now:
                result.skipped.append((code, "already registered this term"))
            elif code in satisfied:
                result.skipped.append((code, "already registered in an earlier term"))
            elif course is None and code not in secs:
                result.skipped.append((code, "not a course in the catalogue"))
            elif course and term["term_number"] not in course.terms:
                result.skipped.append((code, f"only offered in {course.offered}"))
            elif code not in secs:
                result.skipped.append((code, "no section with a room and time this term"))
            else:
                missing = [p for p in (course.prereqs if course else ()) if p not in satisfied]
                if missing:
                    result.skipped.append((code, "needs " + ", ".join(missing) + " first"))
                else:
                    candidates.append(code)
        # Co-requisites must be passed, registered, or taken together now.
        changed = True
        while changed:
            changed = False
            for code in list(candidates):
                course = PROGRAM.get(code)
                need = [p for p in (course.coreqs if course else ()) if p not in satisfied and p not in now
                        and p not in candidates]
                if need:
                    candidates.remove(code)
                    result.skipped.append((code, "take it together with " + ", ".join(need)))
                    changed = True
        full = [c for c in candidates if all(s["seats_left"] <= 0 for s in secs[c])]
        for c in full:
            candidates.remove(c)
            result.skipped.append((c, "every section is full"))

        # Group a lecture with its labs so they are kept or dropped together.
        groups: List[List[str]] = []
        for code in candidates:
            course = PROGRAM.get(code)
            lead = next((p for p in (course.coreqs if course else ()) if p in candidates), None)
            if lead:
                continue
            group = [code] + [l for l in candidates if PROGRAM.get(l) and code in PROGRAM[l].coreqs]
            groups.append(group)

        def options(group: List[str]) -> List[Tuple[Tuple[Dict[str, Any], ...], Set[Tuple[int, str]]]]:
            combos: List[Tuple[Tuple[Dict[str, Any], ...], Set[Tuple[int, str]]]] = [((), set())]
            for code in group:
                nxt = []
                for picked, slots in combos:
                    for s in secs[code]:
                        if s["seats_left"] > 0 and not (_slots(s) & slots):
                            nxt.append((picked + (s,), slots | _slots(s)))
                combos = nxt
            # roomiest sections first
            combos.sort(key=lambda o: -min(s["seats_left"] for s in o[0]))
            return combos

        group_opts = [(g, options(g), sum(credits_of(c, secs[c][0]["kind"]) for c in g)) for g in groups]
        for g, opts, _cr in group_opts:
            if not opts:
                result.skipped.append((", ".join(g), "its sections clash with each other"))
        group_opts = [x for x in group_opts if x[1]]
        # Priority: wanted order (earlier = more important); fewer options first helps pruning.
        best: Dict[str, Any] = {"score": (-1, -1), "pick": []}
        nodes = [0]

        def search(i: int, slots: Set[Tuple[int, str]], credits: int, pick: List[Any], count: int) -> None:
            nodes[0] += 1
            if nodes[0] > SEARCH_LIMIT:
                return
            score = (count, credits)
            if score > best["score"]:
                best["score"], best["pick"] = score, list(pick)
            if i == len(group_opts):
                return
            remaining = sum(len(g) for g, _o, _c in group_opts[i:])
            if count + remaining < best["score"][0]:
                return
            group, opts, cr = group_opts[i]
            if credits + cr <= max_credits:
                for sections, sl in opts:
                    if not (sl & slots):
                        pick.append(sections)
                        search(i + 1, slots | sl, credits + cr, pick, count + len(group))
                        pick.pop()
            search(i + 1, slots, credits, pick, count)

        search(0, set(busy), used_credits, [], 0)
        chosen = {s["course_code"]: s for sections in best["pick"] for s in sections}
        final_credits = best["score"][1]
        final_slots = set(busy) | {m for s in chosen.values() for m in _slots(s)}
        for g, opts, cr in group_opts:
            if g[0] in chosen:
                continue
            if all(sl & busy for _s, sl in opts):
                why = "clashes with courses you were already registered for"
            elif final_credits + cr > max_credits:
                why = f"would go over your {max_credits}-credit limit"
            elif all(sl & final_slots for _s, sl in opts):
                why = "every section clashes with your new timetable"
            else:
                why = "no section fits with the rest of your timetable"
            for code in g:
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
            if result.registered:
                self._audit("COURSE_REGISTERED", uid, f"{term['name']}: " + ", ".join(
                    f"{r['course_code']}-{r['section']}" for r in result.registered))
        result.registered.sort(key=lambda r: r["course_code"])
        result.added_labs = [l for l in result.added_labs if l in chosen]
        return result

    # ----------------------------------------------------------- the plan
    def study_plan(self, user: Dict[str, Any], start_term_id: Optional[int] = None,
                   electives: Optional[Sequence[str]] = None,
                   max_credits: int = DEFAULT_MAX_CREDITS) -> StudyPlan:
        """Plan from ``start_term_id`` (default: the current or next term) to graduation."""
        term = self.academics.get_term(start_term_id) if start_term_id else self.academics.default_term()
        if term is None:
            today = datetime.date.today()
            start_year, start_no = (today.year if today.month >= 8 else today.year - 1), 1
        else:
            start_year, start_no = int(term["code"].split("-")[0]), int(term["term_number"])
        registered: Dict[Tuple[int, int], List[str]] = {}
        for r in self.registrations(user):
            t = self.academics.get_term(r["term_id"])
            if t:
                key = (int(t["code"].split("-")[0]), int(t["term_number"]))
                if key >= (start_year, start_no):
                    registered.setdefault(key, []).append(r["course_code"])
        done = self.completed(user)
        # Courses registered before the plan starts count as passed for planning.
        for r in self.registrations(user):
            t = self.academics.get_term(r["term_id"])
            if t and (int(t["code"].split("-")[0]), int(t["term_number"])) < (start_year, start_no):
                done.add(r["course_code"])
        return build_study_plan(done, start_year, start_no, electives, max_credits, registered)

    def register_plan_term(self, user: Dict[str, Any], term_id: int, electives: Optional[Sequence[str]] = None,
                           max_credits: int = DEFAULT_MAX_CREDITS) -> RegistrationResult:
        """Auto-register the courses the study plan puts in ``term_id``."""
        plan = self.study_plan(user, term_id, electives, max_credits)
        first = plan.terms[0] if plan.terms else None
        term = self._term(term_id)
        codes = [c.code for c in first.courses] if first and first.term_number == term["term_number"] else []
        return self.auto_register(user, term_id, codes, max_credits)

    # ------------------------------------------------------ advisor chat
    def find_courses(self, text: str, term_id: Optional[int] = None, done: Iterable[str] = ()) -> List[str]:
        """Course codes mentioned in ``text`` by code ('cs210', 'MATH 101') or by name ('calculus')."""
        found: List[str] = []
        known = set(PROGRAM)
        if term_id is not None:
            known |= set(self.sections(term_id))
        for m in re.finditer(r"\b([A-Za-z]{2,5})[\s_-]?(\d{3})\s?([Ll](?:ab)?\b)?", text):
            code = f"{m.group(1).upper()} {m.group(2)}" + ("L" if m.group(3) else "")
            if code in known and code not in found:
                found.append(code)
        low = " " + re.sub(r"[^a-z0-9 ]+", " ", text.lower()) + " "
        titles = {c.code: c.title for c in PROGRAM.values()}
        # Longest titles first so "calculus ii" wins over "calculus i".
        for code, title in sorted(titles.items(), key=lambda kv: -len(kv[1])):
            t = re.sub(r"[^a-z0-9 ]+", " ", title.lower())
            if f" {t} " in low and code not in found:
                found.append(code)
                low = low.replace(f" {t} ", " ")
        aliases = {"calculus 1": "MATH 101", "calculus 2": "MATH 102", "calc 1": "MATH 101", "calc 2": "MATH 102",
                   "precalculus": "MATH 100", "pre calc": "MATH 100", "math": "MATH 100", "stats": "MATH 250",
                   "statistics": "MATH 250", "probability": "MATH 250", "discrete": "MATH 241",
                   "linear algebra": "MATH 210", "programming": "CS 101", "oop": "CS 102", "ml": "ARTI 304",
                   "machine learning": "ARTI 304", "ai": "ARTI 303", "deep learning": "ARTI 410", "nlp": "ARTI 420",
                   "vision": "ARTI 430", "databases": "CS 311", "database": "CS 311", "networks": "NET 230",
                   "security": "CYS 301", "algorithms": "CS 220", "data structures": "CS 210",
                   "operating systems": "CS 330", "os": "CS 330", "software engineering": "CSC 305",
                   "web": "CIS 340", "senior project": "CS 499", "graduation project": "CS 499",
                   "digital logic": "CE 201", "architecture": "CE 310", "embedded": "CE 350", "iot": "CE 420"}
        for alias, code in sorted(aliases.items(), key=lambda kv: -len(kv[0])):
            if f" {alias} " in low and code not in found:
                found.append(code)
                low = low.replace(f" {alias} ", " ")
        if " calculus " in low and not {"MATH 101", "MATH 102"} & set(found):
            found.append("MATH 102" if "MATH 101" in set(done) else "MATH 101")
        return found

    def ask(self, user: Dict[str, Any], term_id: int, text: str,
            max_credits: int = DEFAULT_MAX_CREDITS, electives: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """Answer a plain-English request. Returns {"answer": str, "action": str, "result": RegistrationResult?}."""
        q = (text or "").strip()
        low = q.lower()
        if not q:
            return {"answer": "Ask me to register courses, explain prerequisites or show your plan.", "action": "help"}
        term = self._term(term_id)
        codes = self.find_courses(q, term_id, self.completed(user))
        # "sing" is a common typo of "sign"
        strong = re.search(r"\b(sign|sing|signup|register|enrol+|put me|add me|auto)\b", low)
        weak = re.search(r"\b(add|take|join|get me)\b", low)
        question = q.endswith("?") or re.match(r"^(what|which|can i|could i|how|do i|am i)\b", low)
        wants_drop = re.search(r"\b(drop|withdraw|remove|unregister)\b", low)
        wants_prereq = re.search(r"\b(need|needs|prereq\w*|require\w*|before|unlock\w*|open\w*|chain)\b", low)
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
            done, satisfied, now = self._status(user, term)
            lines = []
            for code in codes[:3]:
                course = PROGRAM.get(code)
                if not course:
                    lines.append(f"{code} has no prerequisites on record.")
                    continue
                chain = all_prerequisites(code)
                todo = [c for c in chain if c not in satisfied]
                direct = ", ".join(course.prereqs + course.coreqs) or "nothing"
                text_ = f"{code} {course.title} needs {direct}."
                path = longest_chain(code)
                if len(path) > 2:
                    text_ += " Longest chain: " + " → ".join(path) + "."
                if code in done:
                    text_ += " You have passed it."
                elif todo:
                    text_ += f" You still need {len(todo)} course(s): " + ", ".join(todo) + "."
                else:
                    text_ += " You have everything you need for it."
                opens = unlocks(code)
                if opens:
                    text_ += " It opens " + ", ".join(opens) + "."
                lines.append(text_)
            return {"answer": " ".join(lines), "action": "prereq", "codes": codes}

        if wants_plan and not strong:
            plan = self.study_plan(user, term_id, electives, max_credits)
            first = "; ".join(f"{t.label}: " + ", ".join(c.code for c in t.courses) for t in plan.terms[:2])
            return {"answer": plan.summary() + (" Next: " + first + "." if first else ""), "action": "plan"}

        if question and not strong and (everything or weak):
            ok = self.eligible(user, term_id)
            answer = (f"In {term['name']} you can register: " + ", ".join(ok) + ". Say 'register everything I "
                      "can take' to sign up for them." if ok else f"Nothing is open for you in {term['name']}.")
            return {"answer": answer, "action": "eligible", "codes": ok}

        if strong or weak or (codes and not wants_prereq):
            if not codes and re.search(r"\bplan\b", low):
                result = self.register_plan_term(user, term_id, electives, max_credits)
            elif not codes and everything:
                result = self.auto_register(user, term_id, self.eligible(user, term_id), max_credits)
            elif not codes:
                return {"answer": "Which courses? Name them (e.g. 'CS 210 and Calculus I'), say 'everything I can "
                                  "take', or 'register my plan'.", "action": "help"}
            else:
                result = self.auto_register(user, term_id, codes, max_credits)
            return {"answer": result.summary(), "action": "register", "result": result}

        return {"answer": ("I can register you for courses ('sign me up for CS 210 and calculus', 'register "
                           "everything I can take', 'register my plan'), drop one ('drop MATH 241'), explain "
                           "prerequisites ('what do I need for deep learning?') or show your plan ('plan my years')."),
                "action": "help"}
