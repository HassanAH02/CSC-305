"""Natural language to SQL engine (Owner: Mishary Al-Khalb).

Translates conversational English into safe, schema-aware, parameterized
SQL SELECT queries.

Two engines answer questions:

* The built-in engine (always available, offline) understands rooms and
  hardware, people (students, faculty, staff), courses and sections, the
  class timetable, programs, transcripts, bookings and the audit log. It
  recognises subjects ("math", "AI", "networks"), course codes ("CS 210"),
  room codes ("LAB-A101"), people's names, weekdays and dates, and counting
  questions ("how many ...").
* Claude (optional): when an Anthropic API key is configured, questions are
  sent to Claude with the database schema, and the SQL it writes is checked by
  the same read-only guard before it runs. If Claude is unreachable the
  built-in engine answers instead.

When the built-in engine cannot tell what a question is about it raises
``NotUnderstoodError`` with suggestions, instead of listing every room.
"""

import datetime
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .database import ResourceDatabase


class NotUnderstoodError(ValueError):
    """The question did not match anything the built-in engine knows about."""

    def __init__(self, message: str, suggestions: Sequence[str] = ()):
        super().__init__(message)
        self.suggestions = list(suggestions)


SUGGESTIONS = [
    "Who teaches math?",
    "Who is in MATH 104?",
    "Students in ARTI 303",
    "How many students are in each program?",
    "When does MATH 104 meet?",
    "Classes in LAB-A101 on Sunday",
    "Cybersecurity students in year 3",
    "Bookings today",
    "Labs with PyTorch",
    "Which rooms are free at 10:00?",
]

# subject -> (departments, course-code prefixes, title words)
SUBJECTS: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]] = {
    "mathematics": (("Mathematics",), ("MATH", "STAT"), ()),
    "statistics": ((), ("STAT",), ("statistic", "probability")),
    "artificial intelligence": (("Artificial Intelligence",), ("ARTI",), ("artificial intelligence",)),
    "cybersecurity": (("Cybersecurity",), ("CYS",), ("security",)),
    "computer science": (("Computer Science",), ("CSC", "COMP"), ()),
    "information systems": (("Computer Information Systems",), ("CIS",), ()),
    "programming": ((), (), ("programming", "object oriented")),
    "databases": ((), (), ("database",)),
    "networks": ((), (), ("network", "communication")),
    "machine learning": ((), (), ("machine learning", "deep learning", "neural")),
    "data science": ((), (), ("data science", "data mining", "big data", "analytics")),
    "software engineering": ((), (), ("software",)),
    "operating systems": ((), (), ("operating system",)),
    "algorithms": ((), (), ("algorithm", "data structure")),
    "web": ((), (), ("web",)),
    "graduation project": ((), (), ("graduation project",)),
    "physics": (("Physics",), ("PHYS",), ()),
    "english": (("English Language",), ("ENGL",), ()),
    "arabic": (("Arabic Language",), ("ARAB",), ()),
    "islamic studies": (("Islamic Studies",), ("ISLM", "ISLA"), ()),
    "history": (("History",), ("HIST",), ()),
    "business": (("Business", "Management"), ("BUS", "MGT", "MGMT"), ()),
    "biology": (("Biology",), ("BIOL", "BIO"), ()),
    "computer engineering": (("Computer Engineering",), ("COE", "CEN"), ()),
}

# words in a question -> subject
SUBJECT_WORDS: List[Tuple[str, str]] = [
    (r"math(s|ematics|ematical)?|calculus|algebra|discrete", "mathematics"),
    (r"stat(s|istics?)|probability", "statistics"),
    (r"ai|a\.i\.|arti|artificial intelligence", "artificial intelligence"),
    (r"cyber ?security|cyber|cys|security", "cybersecurity"),
    (r"computer science|csc", "computer science"),
    (r"information systems?|cis", "information systems"),
    (r"programming|coding|oop", "programming"),
    (r"databases?|sql", "databases"),
    (r"network(s|ing)?", "networks"),
    (r"machine learning|ml|deep learning|neural networks?", "machine learning"),
    (r"data science|data mining|big data|analytics", "data science"),
    (r"software engineering|software", "software engineering"),
    (r"operating systems?", "operating systems"),
    (r"algorithms?|data structures?", "algorithms"),
    (r"web( development)?", "web"),
    (r"graduation projects?|capstone|senior projects?", "graduation project"),
    (r"physics", "physics"),
    (r"english", "english"),
    (r"arabic", "arabic"),
    (r"islamic( studies)?", "islamic studies"),
    (r"history", "history"),
    (r"business|management", "business"),
    (r"biology", "biology"),
    (r"computer engineering", "computer engineering"),
]

PROGRAM_WORDS: List[Tuple[str, str]] = [
    (r"\b(cs|computer science)\b", "CS"),
    (r"\b(ai|artificial intelligence)\b", "AI"),
    (r"\b(cis|information systems?)\b", "CIS"),
    (r"\b(cys|cyber ?security)\b", "CYS"),
]

WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
DAY_NAME_SQL = ("CASE m.weekday WHEN 0 THEN 'Monday' WHEN 1 THEN 'Tuesday' WHEN 2 THEN 'Wednesday' "
                "WHEN 3 THEN 'Thursday' WHEN 4 THEN 'Friday' WHEN 5 THEN 'Saturday' ELSE 'Sunday' END")

COURSE_CODE_RE = re.compile(r"\b([a-z]{2,4})[ -]?(\d{3}[a-z]?)\b")
ROOM_CODE_RE = re.compile(r"\b(lab|sr|hw)[ -]?([a-z])[ -]?(\d{3})\b")

# Words that are never names, so "who in math" does not look for a person called "In".
STOPWORDS = set("""
a an and any are at be booked bookings booking by can class classes course courses do does dr eng for from free get
give has have how in is it list me many my of on or please room rooms show students student teach teaches teaching
that the their them there this to today tomorrow what when where which who whom with year all every each people
staff faculty instructor instructors professor professors doctor doctors lecturer lecturers enrolled registered
taking takes take study studies section sections schedule timetable week next last term semester number count
""".split())

PEOPLE_WORDS = r"\b(who|whom|people|person|members?|anyone|everyone|users?|names?|list of)\b"
FACULTY_WORDS = r"\b(teach(es|ing|ers?)?|taught|instructors?|professors?|prof|faculty|doctors?|dr|lecturers?|staff)\b"
STUDENT_WORDS = (r"\b(students?|enroll?ed|enrolments?|enrollments?|registered|registrations?|tak(e|es|ing)|"
                 r"classmates|attend(s|ing)?|studying|freshm[ae]n|sophomores?|juniors?|seniors?)\b")
COURSE_WORDS = r"\b(courses?|subjects?|sections?|offered|offerings?|catalog(ue)?|curriculum)\b"
SCHEDULE_WORDS = r"\b(when|schedule|timetable|meets?|meeting|times?|classes|lectures?|what time)\b"
BOOKING_WORDS = r"\b(bookings?|booked|reservations?|reserved|reserve)\b"
ROOM_WORDS = (r"\b(rooms?|labs?|laborator(y|ies)|facilit(y|ies)|spaces?|gpu|vram|ips|oled|software|"
              r"free|available|capacity|seats|workshop|study rooms?|pods?|hardware|pytorch|tensorflow)\b")
COUNT_WORDS = r"\b(how many|number of|count|total)\b"
GRADE_WORDS = r"\b(grades?|gpa|transcripts?|passed|completed|marks?)\b"
BUSY_WORDS = r"\b(busiest|most booked|most used|popular|top)\b"


def _rx(pattern: str, text: str) -> bool:
    return re.search(pattern, text) is not None


class NL2SQLEngine:
    """Conversational Natural Language to SQL (NL2SQL) translator with safety guardrails."""

    def __init__(self, db: ResourceDatabase, llm: Any = None):
        self.db = db
        self.llm = llm                       # optional ClaudeSQL (app/llm_sql.py)
        self.user: Optional[Dict[str, Any]] = None
        self.today_override: Optional[datetime.date] = None
        self._all_terms = False              # set while re-asking a question across both terms

    # ----------------------------------------------------------- public API
    def set_user(self, user: Optional[Dict[str, Any]]) -> None:
        """The signed-in user, so "my bookings" and "my classes" work."""
        self.user = user

    def translate(self, natural_query: str) -> Tuple[str, str]:
        """Returns (sql_for_display, explanation) from the built-in engine."""
        sql, params, explanation = self.translate_parameterized(natural_query)
        return render_sql(sql, params), explanation

    def query(self, natural_query: str) -> Tuple[str, str, List[Dict[str, Any]]]:
        """Translates and runs a question. Returns (display_sql, explanation, rows).

        Uses Claude when it is configured, and the built-in engine otherwise
        (or when Claude fails).
        """
        _block_destructive(natural_query)
        llm_error = ""
        if self.llm is not None and getattr(self.llm, "available", lambda: False)():
            try:
                sql, explanation = self.llm.translate(natural_query, self._llm_context())
                from .llm_sql import scrub_rows

                rows = scrub_rows(self.db.execute_readonly_sql(sql))
                return sql, "Claude: " + explanation, rows
            except Exception as exc:  # network, quota, bad SQL: fall back to the built-in engine
                llm_error = f" (Claude was unavailable: {_friendly_error(exc)}; answered by the built-in engine.)"
        sql, params, explanation = self.translate_parameterized(natural_query)
        rows = self.db.execute_readonly_sql(sql, params)
        if not rows and "term.id = ?" not in sql and ".term_id = ?" in sql:
            # Nothing this term: the course may run in the other term, so look in both.
            self._all_terms = True
            try:
                sql2, params2, explanation2 = self.translate_parameterized(natural_query)
                rows2 = self.db.execute_readonly_sql(sql2, params2)
            finally:
                self._all_terms = False
            if rows2:
                sql, params, rows = sql2, params2, rows2
                explanation = explanation2 + " Nothing matched this term, so both terms are shown."
        return render_sql(sql, params), explanation + llm_error, rows

    # ---------------------------------------------------------- the engine
    def translate_parameterized(self, natural_query: str) -> Tuple[str, List[Any], str]:
        """Translates a question into (sql_with_placeholders, params, explanation).

        User-derived values only ever travel in ``params``, never inside the SQL text.
        """
        q = " ".join(natural_query.strip().split())
        _block_destructive(q)
        low = q.lower().replace("’", "'")
        low = re.sub(r"[?!.,;:]+(\s|$)", r" ", low).strip()
        if not low:
            raise NotUnderstoodError("Type a question first.", SUGGESTIONS)

        # Audit log first: "history" here means the log, not the History course.
        if _rx(r"\b(audit|logs?|triggers?)\b", low) or low in ("history", "show history") or "audit history" in low:
            return self._audit(low)

        ctx = self._context(low)
        mine = _rx(r"\b(my|mine|me|i)\b", low) and self.user is not None

        if _rx(COUNT_WORDS, low):
            result = self._count(low, ctx)
            if result:
                return result
        if _rx(BUSY_WORDS, low) and _rx(r"\b(rooms?|labs?|facilit|booked|bookings?)\b", low):
            return self._busiest_rooms()
        if _rx(BOOKING_WORDS, low) or (mine and _rx(r"\breservations?\b", low)):
            return self._bookings(low, ctx, mine)
        if _rx(GRADE_WORDS, low) and (ctx["people"] or mine):
            return self._transcript(ctx, mine)
        if mine and _rx(r"\b(classes|courses|schedule|timetable|registered|registrations?|lectures?)\b", low):
            return self._my_classes()
        if ctx["people"] and not ctx["courses"] and not ctx["subjects"]:
            return self._person(ctx)
        if ctx["room"] and _rx(r"\b(classes|class|lectures?|schedule|timetable|courses?|taught|used|meets?)\b", low):
            return self._room_schedule(ctx)
        if (ctx["courses"] or ctx["subjects"]) and _rx(SCHEDULE_WORDS, low) and not _rx(PEOPLE_WORDS, low):
            return self._course_schedule(ctx)
        if ctx["programs"] and not ctx["courses"] and self._only_program_subjects(ctx) and \
                _rx(r"\b(students?|majors?|program|freshm[ae]n|seniors?|juniors?|sophomores?)\b", low) and \
                not _rx(r"\b(courses?|classes|class|taking|takes|enrolled|registered|sections?)\b", low):
            return self._students_by_program(ctx, low)
        if ctx["courses"] or ctx["subjects"]:
            wants_faculty = _rx(FACULTY_WORDS, low)
            wants_students = _rx(STUDENT_WORDS, low)
            wants_people = _rx(PEOPLE_WORDS, low)
            if wants_faculty and not wants_students:
                return self._instructors(ctx)
            if wants_students and not wants_faculty:
                return self._students_in_courses(ctx)
            if wants_people or (wants_faculty and wants_students):
                return self._people_in_courses(ctx)
            if ctx["subjects"] and ctx["programs"] and _rx(r"\b(students?|majors?|program)\b", low):
                return self._students_by_program(ctx, low)
            return self._courses(ctx)
        if ctx["programs"] and _rx(r"\b(students?|majors?|program|who|people|freshm[ae]n|seniors?|juniors?|sophomores?)\b", low):
            return self._students_by_program(ctx, low)
        if _rx(FACULTY_WORDS, low) and not _rx(ROOM_WORDS, low):
            return self._all_faculty()
        if _rx(r"\b(students?)\b", low) and not _rx(ROOM_WORDS, low):
            return self._students_by_program(ctx, low)
        if _rx(r"\b(users?|accounts?|admins?|administrators?)\b", low):
            return self._users(low)
        if ctx["weekday"] is not None and _rx(r"\b(classes|class|lectures?|schedule|timetable)\b", low):
            return self._room_schedule(ctx)
        if _rx(SCHEDULE_WORDS, low) and _rx(r"\b(today|tomorrow)\b", low):
            return self._room_schedule(ctx)
        if ctx["room"] or _rx(ROOM_WORDS, low) or self._facility_filters_present(low):
            return self._facilities(low, ctx)
        raise NotUnderstoodError(
            f"I couldn't match \"{q}\" to rooms, people, courses, schedules or bookings.", SUGGESTIONS)

    # ------------------------------------------------------------- context
    def _today(self) -> datetime.date:
        return self.today_override or datetime.date.today()

    def _current_term(self) -> Optional[Dict[str, Any]]:
        today = self._today().isoformat()
        rows = self.db.execute_readonly_sql(
            "SELECT term_id, name, term_number, start_date, end_date FROM terms "
            "WHERE start_date <= ? AND end_date >= ? ORDER BY start_date LIMIT 1", [today, today])
        if not rows:
            rows = self.db.execute_readonly_sql(
                "SELECT term_id, name, term_number, start_date, end_date FROM terms "
                "WHERE end_date >= ? ORDER BY start_date LIMIT 1", [today])
        if not rows:
            rows = self.db.execute_readonly_sql(
                "SELECT term_id, name, term_number, start_date, end_date FROM terms ORDER BY start_date DESC LIMIT 1")
        return rows[0] if rows else None

    def _context(self, low: str) -> Dict[str, Any]:
        ctx: Dict[str, Any] = {"subjects": [], "courses": [], "programs": [], "people": [], "room": None,
                               "weekday": None, "date": None, "term": None, "year": None}
        # Course codes like "CS 210", "math104", "ARTI-303"
        codes = self._known_codes()
        prefixes = {c.split(" ")[0] for c in codes}
        aliases = {"CS": ("CS", "CSC", "CSE", "COMP"), "AI": ("ARTI",), "CYB": ("CYS",), "IS": ("CIS",)}
        unknown: List[str] = []
        for m in COURSE_CODE_RE.finditer(low):
            prefix, num = m.group(1).upper(), m.group(2).upper()
            if m.group(1) in ("lab", "sr", "hw") or (prefix not in prefixes and prefix not in aliases):
                continue
            found = [f"{p} {num}" for p in (prefix,) + aliases.get(prefix, ()) if f"{p} {num}" in codes]
            if found:
                ctx["courses"].append(found[0])
            else:
                unknown.append(f"{prefix} {num}")
        if unknown and not ctx["courses"]:
            raise NotUnderstoodError(
                f"{', '.join(unknown)} is not in the course catalogue. Try \"courses in computer science\" to see what is offered.",
                SUGGESTIONS)
        stripped = COURSE_CODE_RE.sub(" ", low)
        # Room code
        m = ROOM_CODE_RE.search(low)
        if m:
            ctx["room"] = f"{m.group(1).upper()}-{m.group(2).upper()}{m.group(3)}"
            stripped = ROOM_CODE_RE.sub(" ", stripped)
        # Subjects ("lab" alone is a room, never a subject)
        for pattern, subject in SUBJECT_WORDS:
            if re.search(rf"\b({pattern})\b", stripped) and subject not in ctx["subjects"]:
                ctx["subjects"].append(subject)
        if "machine learning" in ctx["subjects"] and "networks" in ctx["subjects"] and "neural" in stripped:
            ctx["subjects"].remove("networks")
        # Programs
        for pattern, program in PROGRAM_WORDS:
            if re.search(pattern, stripped):
                ctx["programs"].append(program)
        # Year of study
        m = re.search(r"\b(?:year|level)\s*([1-4])\b|\b(first|second|third|fourth|1st|2nd|3rd|4th)[ -]year\b", low)
        if m:
            word = m.group(1) or m.group(2)
            ctx["year"] = {"first": 1, "second": 2, "third": 3, "fourth": 4, "1st": 1, "2nd": 2, "3rd": 3,
                           "4th": 4}.get(word, int(word) if word.isdigit() else None)
        for word, year in (("freshm", 1), ("sophomore", 2), ("junior", 3), ("senior", 4)):
            if word in low and not _rx(r"senior projects?", low):
                ctx["year"] = year
        # Day and date
        for name, idx in WEEKDAYS.items():
            if re.search(rf"\b{name[:3]}({name[3:]})?\b", low):
                ctx["weekday"] = idx
        today = self._today()
        if _rx(r"\btomorrow\b", low):
            ctx["date"] = today + datetime.timedelta(days=1)
        elif _rx(r"\b(today|now|right now)\b", low):
            ctx["date"] = today
        m = re.search(r"\b(20\d\d-\d\d-\d\d)\b", low)
        if m:
            try:
                ctx["date"] = datetime.date.fromisoformat(m.group(1))
            except ValueError:
                pass
        if ctx["date"] is not None and ctx["weekday"] is None:
            ctx["weekday"] = ctx["date"].weekday()
        # Term
        if _rx(r"\b(next|second|spring|2nd) (term|semester)\b", low):
            ctx["term"] = "next"
        elif _rx(r"\b(all|both|every) (terms|semesters)\b", low):
            ctx["term"] = "all"
        # People named in the question
        ctx["people"] = self._find_people(stripped, ctx)
        return ctx

    @staticmethod
    def _only_program_subjects(ctx: Dict[str, Any]) -> bool:
        same = {"artificial intelligence", "cybersecurity", "computer science", "information systems"}
        return all(s in same for s in ctx["subjects"])

    def _known_codes(self) -> set:
        rows = self.db.execute_readonly_sql("SELECT DISTINCT course_code FROM courses")
        return {r["course_code"] for r in rows}

    def _find_people(self, low: str, ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
        subject_words = set()
        for pattern, _s in SUBJECT_WORDS:
            subject_words.update(w for w in re.findall(r"[a-z]+", pattern) if len(w) > 2)
        tokens = [t for t in re.findall(r"[a-z][a-z'\-]+", low)
                  if len(t) >= 3 and t not in STOPWORDS and t not in subject_words]
        if not tokens:
            return []
        users = self.db.execute_readonly_sql(
            "SELECT u.user_id, u.username, u.full_name, u.role, sp.program FROM users u "
            "LEFT JOIN student_programs sp ON sp.user_id = u.user_id WHERE u.is_active = 1")
        best: List[Dict[str, Any]] = []
        best_score = 0
        for u in users:
            name = re.sub(r"\(.*?\)", " ", u["full_name"].lower())
            parts = set(re.findall(r"[a-z][a-z'\-]+", name)) - {"dr", "eng"}
            score = sum(1 for t in tokens if t in parts or t == u["username"].lower())
            if score > best_score:
                best, best_score = [u], score
            elif score and score == best_score:
                best.append(u)
        return best if best_score else []

    def _term_filter(self, ctx: Dict[str, Any], alias: str = "c") -> Tuple[str, List[Any], str]:
        if ctx.get("term") == "all" or (self._all_terms and ctx.get("term") is None):
            return "", [], "both terms"
        term = self._current_term()
        if term is None:
            return "", [], "all terms"
        if ctx.get("term") == "next":
            rows = self.db.execute_readonly_sql(
                "SELECT term_id, name FROM terms WHERE start_date > ? ORDER BY start_date LIMIT 1", [term["start_date"]])
            if rows:
                return f" AND {alias}.term_id = ?", [rows[0]["term_id"]], rows[0]["name"]
        return f" AND {alias}.term_id = ?", [term["term_id"]], term["name"]

    @staticmethod
    def _course_filter(ctx: Dict[str, Any], alias: str = "c") -> Tuple[str, List[Any], str]:
        """SQL condition matching the courses or subjects in the question."""
        parts: List[str] = []
        params: List[Any] = []
        labels: List[str] = []
        if ctx["courses"]:
            parts.append(f"{alias}.course_code IN ({', '.join('?' * len(ctx['courses']))})")
            params.extend(ctx["courses"])
            labels.extend(ctx["courses"])
        for subject in ctx["subjects"] if not ctx["courses"] else []:
            depts, prefixes, words = SUBJECTS[subject]
            for d in depts:
                parts.append(f"{alias}.department = ?")
                params.append(d)
            for p in prefixes:
                parts.append(f"{alias}.course_code LIKE ?")
                params.append(p + " %")
            for w in words:
                parts.append(f"LOWER({alias}.title) LIKE ?")
                params.append(f"%{w}%")
            labels.append(subject)
        return ("(" + " OR ".join(parts) + ")" if parts else "1 = 1"), params, ", ".join(labels)

    # ------------------------------------------------------------- answers
    def _audit(self, low: str) -> Tuple[str, List[Any], str]:
        return ("""SELECT l.log_id, l.event_type, l.details, COALESCE(u.full_name, 'System') AS by_user, l.logged_at
                   FROM audit_logs l LEFT JOIN users u ON u.user_id = l.user_id
                   ORDER BY l.log_id DESC LIMIT 50""",
                [], "The 50 latest entries of the audit log, newest first.")

    def _people_in_courses(self, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        cond, params, label = self._course_filter(ctx)
        tsql, tparams, tname = self._term_filter(ctx)
        sql = f"""SELECT name, role, program, course, title FROM (
                    SELECT DISTINCT c.instructor AS name, 'Instructor' AS role, c.department AS program,
                           c.course_code || '-' || c.section AS course, c.title AS title, 0 AS rank_order
                    FROM courses c
                    WHERE {cond}{tsql} AND c.instructor != ''
                    UNION ALL
                    SELECT u.full_name, 'Student', COALESCE(sp.program, ''),
                           c.course_code || '-' || c.section, c.title, 1
                    FROM registrations r
                    JOIN users u ON u.user_id = r.user_id
                    JOIN courses c ON c.course_id = r.course_id
                    LEFT JOIN student_programs sp ON sp.user_id = u.user_id
                    WHERE {cond}{tsql}
                  ) ORDER BY rank_order, course, name LIMIT 500"""
        return sql, params + tparams + params + tparams, (
            f"People in {label} courses ({tname}): instructors first, then registered students.")

    def _instructors(self, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        cond, params, label = self._course_filter(ctx)
        tsql, tparams, tname = self._term_filter(ctx)
        sql = f"""SELECT c.instructor, GROUP_CONCAT(c.course_code || '-' || c.section, ', ') AS sections,
                         GROUP_CONCAT(DISTINCT c.title) AS courses, SUM(c.enrolled) AS students,
                         MAX(COALESCE(u.username, '')) AS username
                  FROM courses c LEFT JOIN users u ON u.full_name = c.instructor
                  WHERE {cond}{tsql} AND c.instructor != ''
                  GROUP BY c.instructor ORDER BY c.instructor"""
        return sql, params + tparams, f"Instructors teaching {label} ({tname})."

    def _students_in_courses(self, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        cond, params, label = self._course_filter(ctx)
        tsql, tparams, tname = self._term_filter(ctx)
        extra, eparams = self._program_year_filter(ctx, "u")
        sql = f"""SELECT u.full_name AS student, u.username AS student_id, COALESCE(sp.program, '') AS program,
                         c.course_code || '-' || c.section AS course, c.title, c.instructor
                  FROM registrations r
                  JOIN users u ON u.user_id = r.user_id
                  JOIN courses c ON c.course_id = r.course_id
                  LEFT JOIN student_programs sp ON sp.user_id = u.user_id
                  WHERE {cond}{tsql}{extra}
                  ORDER BY c.course_code, c.section, u.full_name LIMIT 500"""
        return sql, params + tparams + eparams, f"Students registered in {label} ({tname})."

    def _courses(self, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        cond, params, label = self._course_filter(ctx)
        tsql, tparams, tname = self._term_filter(ctx)
        sql = f"""SELECT c.course_code, c.section, c.title, c.department, c.instructor, c.kind,
                         (SELECT COUNT(*) FROM registrations r WHERE r.course_id = c.course_id) AS registered,
                         c.enrolled AS roster,
                         (SELECT GROUP_CONCAT(f.room_code, ', ') FROM (SELECT DISTINCT m.facility_id FROM course_meetings m
                                 WHERE m.course_id = c.course_id) x JOIN facilities f ON f.facility_id = x.facility_id) AS rooms
                  FROM courses c
                  WHERE {cond}{tsql}
                  ORDER BY c.course_code, c.section"""
        what = label if ctx["courses"] else label.title()
        return sql, params + tparams, f"{what} course sections offered in {tname}."

    def _course_schedule(self, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        cond, params, label = self._course_filter(ctx)
        tsql, tparams, tname = self._term_filter(ctx)
        day_sql, dparams = ("", [])
        if ctx["weekday"] is not None:
            day_sql, dparams = " AND m.weekday = ?", [ctx["weekday"]]
        sql = f"""SELECT c.course_code || '-' || c.section AS course, c.title, {DAY_NAME_SQL} AS day,
                         m.time_slot, f.room_code, f.facility_name AS room, c.instructor
                  FROM course_meetings m
                  JOIN courses c ON c.course_id = m.course_id
                  JOIN facilities f ON f.facility_id = m.facility_id
                  WHERE {cond}{tsql}{day_sql}
                  ORDER BY c.course_code, c.section, (m.weekday + 1) % 7, m.time_slot"""
        return sql, params + tparams + dparams, f"Weekly class times for {label} ({tname})."

    def _room_schedule(self, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        tsql, tparams, tname = self._term_filter(ctx)
        conds, params, notes = [], [], []
        if ctx["room"]:
            conds.append("f.room_code = ?")
            params.append(ctx["room"])
            notes.append(ctx["room"])
        if ctx["weekday"] is not None:
            conds.append("m.weekday = ?")
            params.append(ctx["weekday"])
            notes.append(["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"][ctx["weekday"]])
        where = " AND ".join(conds) or "1 = 1"
        sql = f"""SELECT {DAY_NAME_SQL} AS day, m.time_slot, f.room_code, c.course_code || '-' || c.section AS course,
                         c.title, c.instructor, c.enrolled AS students
                  FROM course_meetings m
                  JOIN courses c ON c.course_id = m.course_id
                  JOIN facilities f ON f.facility_id = m.facility_id
                  WHERE {where}{tsql}
                  ORDER BY (m.weekday + 1) % 7, m.time_slot, f.room_code"""
        if ctx["room"] and ctx["weekday"] is not None:
            what = f"in {notes[0]} on {notes[1]}"
        elif ctx["room"]:
            what = f"in {notes[0]}"
        elif notes:
            what = f"on {notes[0]}"
        else:
            what = "in every room"
        return sql, params + tparams, f"Classes {what} ({tname})."

    def _person(self, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        people = ctx["people"]
        if len(people) == 1 and people[0]["role"] == "Faculty":
            p = people[0]
            tsql, tparams, tname = self._term_filter(ctx)
            sql = f"""SELECT c.course_code || '-' || c.section AS course, c.title, {DAY_NAME_SQL} AS day, m.time_slot,
                             f.room_code, c.enrolled AS students
                      FROM courses c
                      LEFT JOIN course_meetings m ON m.course_id = c.course_id
                      LEFT JOIN facilities f ON f.facility_id = m.facility_id
                      WHERE c.instructor = ?{tsql}
                      ORDER BY c.course_code, c.section, (m.weekday + 1) % 7, m.time_slot"""
            return sql, [p["full_name"]] + tparams, f"What {p['full_name']} teaches and when ({tname})."
        if len(people) == 1 and people[0]["role"] == "Student":
            p = people[0]
            tsql, tparams, tname = self._term_filter(ctx)
            return self._student_schedule(p["user_id"], tsql, tparams,
                                          f"{p['full_name']} ({p.get('program') or 'no program'}): classes in {tname}.")
        ids = [p["user_id"] for p in people[:100]]
        sql = f"""SELECT u.full_name, u.role, u.username, COALESCE(sp.program, '') AS program,
                         (SELECT COUNT(*) FROM registrations r WHERE r.user_id = u.user_id) AS courses_registered,
                         (SELECT COUNT(*) FROM courses c WHERE c.instructor = u.full_name) AS sections_taught,
                         u.last_login
                  FROM users u LEFT JOIN student_programs sp ON sp.user_id = u.user_id
                  WHERE u.user_id IN ({', '.join('?' * len(ids))})
                  ORDER BY u.role, u.full_name"""
        return sql, ids, f"{len(people)} people match that name."

    @staticmethod
    def _student_schedule(user_id: int, tsql: str, tparams: List[Any], explanation: str) -> Tuple[str, List[Any], str]:
        sql = f"""SELECT c.course_code || '-' || c.section AS course, c.title, {DAY_NAME_SQL} AS day, m.time_slot,
                         f.room_code, c.instructor
                  FROM registrations r
                  JOIN courses c ON c.course_id = r.course_id
                  LEFT JOIN course_meetings m ON m.course_id = c.course_id
                  LEFT JOIN facilities f ON f.facility_id = m.facility_id
                  WHERE r.user_id = ?{tsql}
                  ORDER BY (m.weekday + 1) % 7, m.time_slot"""
        return sql, [user_id] + tparams, explanation

    def _my_classes(self) -> Tuple[str, List[Any], str]:
        user = self.user or {}
        tsql, tparams, tname = self._term_filter({"term": None})
        if user.get("role") == "Faculty":
            return self._person({"people": [user], "term": None})
        return self._student_schedule(int(user.get("user_id", 0)), tsql, tparams, f"Your classes in {tname}.")

    def _transcript(self, ctx: Dict[str, Any], mine: bool) -> Tuple[str, List[Any], str]:
        who = self.user if mine and not ctx["people"] else (ctx["people"] or [None])[0]
        if not who:
            raise NotUnderstoodError("Whose grades? Name a student, e.g. \"grades of Sara Alzahrani\".", SUGGESTIONS)
        sql = """SELECT cc.course_code, cc.grade FROM completed_courses cc WHERE cc.user_id = ?
                 ORDER BY cc.course_code"""
        return sql, [who["user_id"]], f"Passed courses and grades of {who.get('full_name', 'you')}."

    def _program_year_filter(self, ctx: Dict[str, Any], alias: str) -> Tuple[str, List[Any]]:
        sql, params = "", []
        if ctx["programs"]:
            sql += f" AND sp.program IN ({', '.join('?' * len(ctx['programs']))})"
            params.extend(ctx["programs"])
        if ctx["year"]:
            # Student IDs are sYY P Y nnn: the 5th character is the year of study at import.
            sql += f" AND SUBSTR({alias}.username, 5, 1) = ?"
            params.append(str(ctx["year"]))
        return sql, params

    def _students_by_program(self, ctx: Dict[str, Any], low: str) -> Tuple[str, List[Any], str]:
        extra, params = self._program_year_filter(ctx, "u")
        progs = ", ".join(ctx["programs"]) or "all programs"
        year = f", year {ctx['year']}" if ctx["year"] else ""
        sql = f"""SELECT u.full_name AS student, u.username AS student_id, sp.program,
                         (SELECT COUNT(*) FROM completed_courses cc WHERE cc.user_id = u.user_id) AS courses_passed,
                         (SELECT COUNT(*) FROM registrations r WHERE r.user_id = u.user_id) AS registered_now,
                         u.last_login
                  FROM users u JOIN student_programs sp ON sp.user_id = u.user_id
                  WHERE u.role = 'Student' AND u.is_active = 1{extra}
                  ORDER BY sp.program, u.username LIMIT 500"""
        return sql, params, f"Students in {progs}{year}."

    def _all_faculty(self) -> Tuple[str, List[Any], str]:
        tsql, tparams, tname = self._term_filter({"term": None})
        sql = f"""SELECT u.full_name, u.username,
                         (SELECT COUNT(*) FROM courses c WHERE c.instructor = u.full_name{tsql}) AS sections_this_term,
                         (SELECT GROUP_CONCAT(DISTINCT c.department) FROM courses c WHERE c.instructor = u.full_name) AS departments,
                         u.last_login
                  FROM users u WHERE u.role = 'Faculty' AND u.is_active = 1
                  ORDER BY sections_this_term DESC, u.full_name"""
        return sql, tparams, f"Faculty and staff, with the sections they teach in {tname}."

    def _users(self, low: str) -> Tuple[str, List[Any], str]:
        where, params, label = "1 = 1", [], "All accounts"
        if _rx(r"\badmin", low):
            where, params, label = "u.role = ?", ["Administrator"], "Administrators"
        sql = f"""SELECT u.full_name, u.username, u.role, COALESCE(sp.program, '') AS program,
                         CASE u.is_active WHEN 1 THEN 'Active' ELSE 'Disabled' END AS status, u.last_login
                  FROM users u LEFT JOIN student_programs sp ON sp.user_id = u.user_id
                  WHERE {where} ORDER BY u.role, u.full_name LIMIT 500"""
        return sql, params, label + "."

    def _bookings(self, low: str, ctx: Dict[str, Any], mine: bool) -> Tuple[str, List[Any], str]:
        conds, params, notes = [], [], []
        if _rx(r"\bcancel", low):
            conds.append("b.status = 'Cancelled'")
            notes.append("cancelled")
        elif not _rx(r"\b(all|history|past)\b", low):
            conds.append("b.status = 'Confirmed'")
        if mine:
            conds.append("b.user_id = ?")
            params.append(self.user["user_id"])  # type: ignore[index]
            notes.append("yours")
        elif ctx["people"]:
            ids = [p["user_id"] for p in ctx["people"][:50]]
            conds.append(f"b.user_id IN ({', '.join('?' * len(ids))})")
            params.extend(ids)
            notes.append("by " + ", ".join(p["full_name"] for p in ctx["people"][:3]))
        if ctx["room"]:
            conds.append("f.room_code = ?")
            params.append(ctx["room"])
            notes.append("in " + ctx["room"])
        elif _rx(r"\bstudy rooms?\b", low):
            conds.append("f.facility_type = 'Study Room'")
            notes.append("study rooms")
        today = self._today()
        if ctx["date"] is not None:
            conds.append("b.booking_date = ?")
            params.append(ctx["date"].isoformat())
            notes.append("on " + ctx["date"].isoformat())
        elif _rx(r"\bthis week\b", low):
            start = today - datetime.timedelta(days=(today.weekday() + 1) % 7)
            conds.append("b.booking_date BETWEEN ? AND ?")
            params.extend([start.isoformat(), (start + datetime.timedelta(days=6)).isoformat()])
            notes.append("this week")
        elif _rx(r"\b(upcoming|future|coming|next)\b", low) or not _rx(r"\b(all|history|past)\b", low):
            conds.append("b.booking_date >= ?")
            params.append(today.isoformat())
            notes.append("from today on")
        if _rx(r"\bfacult|instructors?|professors?\b", low):
            conds.append("u.role = 'Faculty'")
            notes.append("made by faculty")
        elif _rx(r"\bstudents?\b", low):
            conds.append("u.role = 'Student'")
            notes.append("made by students")
        sql = f"""SELECT b.booking_id, b.booking_date, b.time_slot, f.room_code, f.facility_name,
                         u.full_name AS booked_by, u.role, b.purpose, b.status
                  FROM bookings b
                  JOIN facilities f ON b.facility_id = f.facility_id
                  JOIN users u ON b.user_id = u.user_id
                  WHERE {' AND '.join(conds) or '1 = 1'}
                  ORDER BY b.booking_date, b.time_slot, f.room_code LIMIT 500"""
        return sql, params, "Bookings" + (" (" + ", ".join(notes) + ")" if notes else "") + "."

    def _busiest_rooms(self) -> Tuple[str, List[Any], str]:
        sql = """SELECT f.room_code, f.facility_name, f.facility_type,
                        SUM(CASE WHEN b.status = 'Confirmed' THEN 1 ELSE 0 END) AS bookings,
                        SUM(CASE WHEN b.status = 'Cancelled' THEN 1 ELSE 0 END) AS cancelled,
                        (SELECT COUNT(*) FROM course_meetings m WHERE m.facility_id = f.facility_id) AS weekly_classes
                 FROM facilities f LEFT JOIN bookings b ON b.facility_id = f.facility_id
                 GROUP BY f.facility_id ORDER BY bookings DESC, weekly_classes DESC"""
        return sql, [], "Rooms ranked by how often they are booked."

    def _count(self, low: str, ctx: Dict[str, Any]) -> Optional[Tuple[str, List[Any], str]]:
        if _rx(r"\bstudents?\b", low):
            by_program = ctx["programs"] and not ctx["courses"] and self._only_program_subjects(ctx) and \
                not _rx(r"\b(courses?|classes|class|taking|takes|enrolled|registered|sections?)\b", low)
            if (ctx["courses"] or ctx["subjects"]) and not by_program:
                cond, params, label = self._course_filter(ctx)
                tsql, tparams, tname = self._term_filter(ctx)
                sql = f"""SELECT c.course_code, c.title, COUNT(DISTINCT r.user_id) AS students,
                                 COUNT(DISTINCT c.course_id) AS sections
                          FROM courses c LEFT JOIN registrations r ON r.course_id = c.course_id
                          WHERE {cond}{tsql}
                          GROUP BY c.course_code, c.title ORDER BY students DESC"""
                return sql, params + tparams, f"Number of students registered in {label} ({tname})."
            extra, params = self._program_year_filter(ctx, "u")
            sql = f"""SELECT sp.program, SUBSTR(u.username, 5, 1) AS year_of_study, COUNT(*) AS students
                      FROM users u JOIN student_programs sp ON sp.user_id = u.user_id
                      WHERE u.role = 'Student'{extra}
                      GROUP BY sp.program, year_of_study ORDER BY sp.program, year_of_study"""
            return sql, params, "Number of students by program and year of study."
        if _rx(FACULTY_WORDS, low):
            return ("""SELECT role, COUNT(*) AS accounts FROM users GROUP BY role ORDER BY role""", [],
                    "Number of accounts by role.")
        if _rx(r"\b(users?|accounts?|people)\b", low):
            return ("""SELECT role, COUNT(*) AS accounts FROM users GROUP BY role ORDER BY role""", [],
                    "Number of accounts by role.")
        if _rx(BOOKING_WORDS, low):
            return ("""SELECT f.room_code, f.facility_name, COUNT(*) AS bookings
                       FROM bookings b JOIN facilities f ON f.facility_id = b.facility_id
                       WHERE b.status = 'Confirmed' GROUP BY f.room_code ORDER BY bookings DESC""", [],
                    "Number of confirmed bookings per room.")
        if _rx(r"\b(courses?|sections?|classes)\b", low):
            tsql, tparams, tname = self._term_filter(ctx)
            return (f"""SELECT c.department, COUNT(DISTINCT c.course_code) AS courses, COUNT(*) AS sections,
                               SUM(c.enrolled) AS seats
                        FROM courses c WHERE 1 = 1{tsql} GROUP BY c.department ORDER BY sections DESC""",
                    tparams, f"Courses and sections per department ({tname}).")
        if _rx(r"\b(rooms?|labs?|facilit(y|ies))\b", low):
            return ("""SELECT facility_type, COUNT(*) AS rooms, SUM(capacity) AS seats
                       FROM facilities WHERE is_active = 1 GROUP BY facility_type ORDER BY rooms DESC""", [],
                    "Number of open rooms by type.")
        return None

    # ------------------------------------------------- rooms and hardware
    @staticmethod
    def _facility_filters_present(low: str) -> bool:
        return bool(re.search(r"\d+\s*gb|\d+\s*(students|seats|people)|\b\d{1,2}:\d\d\b", low))

    def _facilities(self, low: str, ctx: Dict[str, Any]) -> Tuple[str, List[Any], str]:
        conditions: List[str] = []
        params: List[Any] = []
        notes: List[str] = []

        if ctx["room"]:
            conditions.append("f.room_code = ?")
            params.append(ctx["room"])
            notes.append(f"Room = {ctx['room']}")

        # VRAM (e.g. "24gb", "at least 16 gb vram")
        vram_match = re.search(r"(\d+)\s*gb\s*(?:vram|gpu)?", low)
        if vram_match and ("ram" not in low or "vram" in low or int(vram_match.group(1)) in (6, 8, 12, 16, 24)):
            vram_val = int(vram_match.group(1))
            conditions.append("f.gpu_vram_gb >= ?")
            params.append(vram_val)
            notes.append(f"GPU VRAM >= {vram_val} GB")
        elif "high vram" in low or "high-vram" in low or "deep learning" in low or "rtx 4090" in low:
            conditions.append("f.gpu_vram_gb >= 16")
            notes.append("High-VRAM GPU (>= 16 GB)")

        if re.search(r"\bips\b", low):
            conditions.append("UPPER(f.display_panel) = 'IPS'")
            notes.append("Display Panel = IPS")
        elif "oled" in low:
            conditions.append("UPPER(f.display_panel) = 'OLED'")
            notes.append("Display Panel = OLED")

        if "study room" in low or "study pod" in low or "quiet" in low:
            conditions.append("f.facility_type = 'Study Room'")
            notes.append("Type = Study Room")
        elif re.search(r"\bai\b", low) and "lab" in low:
            conditions.append("f.facility_type = 'AI Research Lab'")
            notes.append("Type = AI Research Lab")
        elif "workshop" in low or "robotics" in low or ("hardware" in low and "lab" not in low):
            conditions.append("f.facility_type = 'Hardware Workshop'")
            notes.append("Type = Hardware Workshop")
        elif "computer lab" in low:
            conditions.append("f.facility_type = 'Computer Lab'")
            notes.append("Type = Computer Lab")

        cap_match = re.search(r"(?:for|capacity|at least|seats|students)\s*(\d+)(?!\d)(?!\s*gb)", low)
        if not cap_match:
            cap_match = re.search(r"(\d+)\s*(?:students|seats|people)", low)
        if cap_match:
            cap_val = int(cap_match.group(1))
            conditions.append("f.capacity >= ?")
            params.append(cap_val)
            notes.append(f"Capacity >= {cap_val}")

        for sw in ["pytorch", "tensorflow", "langchain", "mysql", "pyqt", "blender", "ros2", "matlab", "plantuml",
                   "kali", "wireshark", "packet tracer", "power bi", "sap", "java", "c++", "figma", "arduino"]:
            if re.search(rf"(?<![a-z]){re.escape(sw)}(?![a-z])", low):
                conditions.append("LOWER(f.installed_software) LIKE ?")
                params.append(f"%{sw}%")
                notes.append(f"Software includes '{sw}'")

        slot_filter = None
        open_slots = self.db.get_time_slots()
        for slot in open_slots:
            start_hr = slot.split(" - ")[0]
            if start_hr in low or start_hr.replace(":00", "") + "am" in low.replace(" ", ""):
                slot_filter = slot
                break

        if "available" in low or "free" in low or slot_filter:
            day = ctx["date"] or self._today()
            default_slot = "10:00 - 12:00" if "10:00 - 12:00" in open_slots else (open_slots or ["10:00 - 12:00"])[0]
            target_slot = slot_filter or default_slot
            # Free means: no confirmed booking and no class in session at that time.
            conditions.append(
                """f.facility_id NOT IN (
                    SELECT b.facility_id FROM bookings b
                    WHERE b.booking_date = ? AND b.time_slot = ? AND b.status = 'Confirmed'
                ) AND f.facility_id NOT IN (
                    SELECT m.facility_id FROM course_meetings m JOIN terms t ON t.term_id = m.term_id
                    WHERE m.weekday = ? AND m.time_slot = ? AND t.start_date <= ? AND t.end_date >= ?
                )"""
            )
            params.extend([day.isoformat(), target_slot, day.weekday(), target_slot, day.isoformat(), day.isoformat()])
            notes.append(f"Free on {day.isoformat()} ({target_slot})")

        # Rooms closed by an administrator never show up in search results.
        where_sql = "WHERE " + " AND ".join(["f.is_active = 1"] + conditions)
        sql = f"""SELECT f.room_code, f.facility_name, f.facility_type, f.building,
                         f.capacity, f.gpu_model, f.gpu_vram_gb, f.display_panel, f.ram_gb, f.installed_software
                  FROM facilities f
                  {where_sql}
                  ORDER BY f.gpu_vram_gb DESC, f.capacity DESC"""
        explanation = ("Applied filters: " + ", ".join(notes)) if notes else \
            "All open rooms, ordered by GPU VRAM and seating capacity."
        return sql, params, explanation

    # ------------------------------------------------------------ for Claude
    def _llm_context(self) -> Dict[str, Any]:
        term = self._current_term()
        return {"today": self._today().isoformat(), "term": term,
                "user": {k: (self.user or {}).get(k) for k in ("user_id", "full_name", "role")} if self.user else None}


def _friendly_error(exc: Exception) -> str:
    text = str(exc)
    status = getattr(exc, "status_code", None)
    if status == 401 or "invalid x-api-key" in text:
        return "the API key was rejected"
    if status == 429:
        return "rate limit reached, try again in a minute"
    if "Connection" in type(exc).__name__ or "Timeout" in type(exc).__name__:
        return "no connection to the Claude API"
    return text.splitlines()[0][:120] if text else type(exc).__name__


def _block_destructive(text: str) -> None:
    if re.search(r"\b(drop|delete|truncate|update|alter|destroy|wipe|insert|attach|detach|pragma)\b", text.lower()):
        raise PermissionError("Blocked destructive command in natural language prompt. Only read-only queries are allowed.")


def render_sql(sql: str, params: Sequence[Any]) -> str:
    """Fills ``?`` placeholders with quoted literals, for showing the query to a user only.

    The rendered text is never executed; execution always uses the parameters.
    """
    parts = sql.split("?")
    if len(parts) - 1 != len(params):
        raise ValueError("Placeholder count does not match parameter count.")
    out = [parts[0]]
    for value, tail in zip(params, parts[1:]):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out.append(str(value))
        else:
            out.append("'" + str(value).replace("'", "''") + "'")
        out.append(tail)
    return "".join(out)


def iter_examples() -> Iterable[str]:
    return iter(SUGGESTIONS)
