"""Learning back end: course pages, assignments, quizzes, gradebook and attendance.

This is the Blackboard-style part of the app. Every course section in the
``courses`` table gets a course page with:

* **Content**: lecture files, links and notes, organised by week.
* **Announcements** from the instructor.
* **Discussions**: threads with replies; instructors can pin and lock them.
* **Assignments** with a due date, a late window with a penalty per day,
  file upload (stored in the database), grading and written feedback.
* **Quizzes and exams** with multiple-choice, true/false and short-answer
  questions, a time limit and an opening window. Multiple-choice and
  true/false questions are marked automatically; short answers wait for the
  instructor.
* **Gradebook**: weighted categories (assignments, labs, project, quizzes,
  midterm, final) give a running total and a letter grade on the IAU scale.
* **Attendance**: the instructor opens a check-in for a class and shows a QR
  code whose 6-digit code changes every 30 seconds; students type the code
  (or paste the QR text) to check in. Absence above 25 % means the student is
  denied the final exam (DN), as in the university regulations.

Who can do what:

* Administrators can manage every course.
* Teaching staff (role ``Faculty`` or any role in ``TEACHING_ROLES``) manage the
  sections whose instructor field names them, or that an administrator
  assigned to them in ``course_staff``.
* Students see and take part in the sections they are registered in.

Every permission check is here; the GUI only hides what a user can't use.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

ADMIN_ROLE = "Administrator"
STUDENT_ROLE = "Student"
# "Faculty" is the existing teaching role; the others are accepted so a
# Dr./teacher role added later works without changes here.
TEACHING_ROLES = ("Faculty", "Instructor", "Teacher", "Doctor", "Lecturer", "Teaching Assistant")

CONTENT_KINDS = ("File", "Link", "Note")
CATEGORIES = ("Assignment", "Lab", "Project", "Quiz", "Midterm", "Final")
ASSIGNMENT_CATEGORIES = ("Assignment", "Lab", "Project")
QUIZ_CATEGORIES = ("Quiz", "Midterm", "Final")
DEFAULT_WEIGHTS = {"Assignment": 15.0, "Lab": 10.0, "Project": 15.0, "Quiz": 10.0, "Midterm": 20.0, "Final": 30.0}
QUESTION_KINDS = ("MCQ", "TF", "Short")
ATTENDANCE_STATUSES = ("Present", "Late", "Absent", "Excused")

MAX_FILE_BYTES = 25 * 1024 * 1024
CODE_WINDOW_SECONDS = 30          # the attendance code changes this often
CHECK_IN_MINUTES = 15             # how long a check-in stays open by default
LATE_AFTER_MINUTES = 10           # a check-in after this is marked Late
QUIZ_GRACE_SECONDS = 90           # network/clock slack after a quiz time limit
ABSENCE_WARNING = 15.0            # % absence that shows a warning
ABSENCE_DENIED = 25.0             # % absence that denies the final exam (DN)

# IAU letter grades: (minimum %, letter, grade points out of 5).
LETTER_SCALE: Tuple[Tuple[float, str, float], ...] = (
    (95, "A+", 5.0), (90, "A", 4.75), (85, "B+", 4.5), (80, "B", 4.0), (75, "C+", 3.5),
    (70, "C", 3.0), (65, "D+", 2.5), (60, "D", 2.0), (0, "F", 1.0),
)

TS_FORMAT = "%Y-%m-%d %H:%M:%S"
QR_PREFIX = "SURO-ATTEND"

LEARNING_SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_files (
    file_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    data BLOB NOT NULL,
    uploaded_by INTEGER,
    uploaded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS course_staff (
    course_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    staff_role TEXT NOT NULL DEFAULT 'Instructor',
    PRIMARY KEY (course_id, user_id),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS course_content (
    content_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL,
    week INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'File' CHECK (kind IN ('File', 'Link', 'Note')),
    body TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    file_id INTEGER,
    visible INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_content_course ON course_content (course_id, week);
CREATE TABLE IF NOT EXISTS announcements (
    announcement_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL,
    author_id INTEGER,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    posted_at TEXT NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_announce_course ON announcements (course_id, posted_at);
CREATE TABLE IF NOT EXISTS discussion_threads (
    thread_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL,
    author_id INTEGER,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_activity TEXT NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS discussion_posts (
    post_id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id INTEGER NOT NULL,
    author_id INTEGER,
    body TEXT NOT NULL,
    posted_at TEXT NOT NULL,
    FOREIGN KEY (thread_id) REFERENCES discussion_threads(thread_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS assignments (
    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Assignment',
    points REAL NOT NULL DEFAULT 10 CHECK (points > 0),
    due_at TEXT NOT NULL,
    late_days INTEGER NOT NULL DEFAULT 3 CHECK (late_days >= 0),
    late_penalty REAL NOT NULL DEFAULT 10 CHECK (late_penalty >= 0 AND late_penalty <= 100),
    file_id INTEGER,
    published INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS submissions (
    submission_id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    file_id INTEGER,
    submitted_at TEXT,
    attempt INTEGER NOT NULL DEFAULT 1,
    score REAL,
    feedback TEXT NOT NULL DEFAULT '',
    graded_by INTEGER,
    graded_at TEXT,
    UNIQUE (assignment_id, student_id),
    FOREIGN KEY (assignment_id) REFERENCES assignments(assignment_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS quizzes (
    quiz_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Quiz',
    opens_at TEXT NOT NULL,
    closes_at TEXT NOT NULL,
    time_limit INTEGER NOT NULL DEFAULT 20 CHECK (time_limit > 0),
    max_attempts INTEGER NOT NULL DEFAULT 1 CHECK (max_attempts > 0),
    show_answers INTEGER NOT NULL DEFAULT 1,
    published INTEGER NOT NULL DEFAULT 1,
    location TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TEXT NOT NULL,
    CHECK (opens_at < closes_at),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS quiz_questions (
    question_id INTEGER PRIMARY KEY AUTOINCREMENT,
    quiz_id INTEGER NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL CHECK (kind IN ('MCQ', 'TF', 'Short')),
    prompt TEXT NOT NULL,
    choices TEXT NOT NULL DEFAULT '[]',
    answer TEXT NOT NULL DEFAULT '',
    points REAL NOT NULL DEFAULT 1 CHECK (points > 0),
    FOREIGN KEY (quiz_id) REFERENCES quizzes(quiz_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS quiz_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    quiz_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    submitted_at TEXT,
    answers TEXT NOT NULL DEFAULT '{}',
    auto_score REAL,
    manual_score REAL,
    score REAL,
    needs_review INTEGER NOT NULL DEFAULT 0,
    feedback TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (quiz_id) REFERENCES quizzes(quiz_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_attempts ON quiz_attempts (quiz_id, student_id);
CREATE TABLE IF NOT EXISTS grade_weights (
    course_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    weight REAL NOT NULL CHECK (weight >= 0),
    PRIMARY KEY (course_id, category),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS attendance_sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL,
    class_date TEXT NOT NULL,
    time_slot TEXT NOT NULL DEFAULT '',
    opened_at TEXT NOT NULL,
    closes_at TEXT NOT NULL,
    secret TEXT NOT NULL,
    created_by INTEGER,
    UNIQUE (course_id, class_date, time_slot),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS attendance_records (
    session_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Present', 'Late', 'Absent', 'Excused')),
    method TEXT NOT NULL DEFAULT 'Manual',
    checked_at TEXT,
    PRIMARY KEY (session_id, student_id),
    FOREIGN KEY (session_id) REFERENCES attendance_sessions(session_id) ON DELETE CASCADE
);
"""


class LearningError(ValueError):
    """Rejected input or action; the message is safe to show to the user."""


class LearningPermissionError(PermissionError):
    """The acting user may not do this in this course."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def fmt_ts(when: datetime.datetime) -> str:
    return when.strftime(TS_FORMAT)


def parse_ts(value: Optional[str]) -> Optional[datetime.datetime]:
    """Parse 'YYYY-MM-DD HH:MM[:SS]' or 'YYYY-MM-DD' (end of day is not assumed)."""
    if not value:
        return None
    value = str(value).strip().replace("T", " ")
    for fmt in (TS_FORMAT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def require_ts(value: Any, label: str) -> str:
    when = parse_ts(value)
    if when is None:
        raise LearningError(f"{label} must look like 2026-12-20 23:59.")
    return fmt_ts(when)


def letter_for(percent: Optional[float]) -> Tuple[str, float]:
    """IAU letter grade and grade points (out of 5) for a course percentage."""
    if percent is None:
        return "", 0.0
    for minimum, letter, points in LETTER_SCALE:
        if percent + 1e-9 >= minimum:
            return letter, points
    return "F", 1.0


def attendance_code(secret: str, when: datetime.datetime) -> str:
    """The 6-digit check-in code for the 30-second window containing ``when``."""
    window = int(when.timestamp()) // CODE_WINDOW_SECONDS
    digest = hmac.new(secret.encode(), struct.pack(">Q", window), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def qr_payload(session_id: int, code: str) -> str:
    return f"{QR_PREFIX}:{session_id}:{code}"


def seconds_left_in_window(when: datetime.datetime) -> int:
    return CODE_WINDOW_SECONDS - int(when.timestamp()) % CODE_WINDOW_SECONDS


def _clean(text: Any, label: str, limit: int, required: bool = True) -> str:
    value = str(text or "").strip()
    if required and not value:
        raise LearningError(f"{label} is required.")
    if len(value) > limit:
        raise LearningError(f"{label} is too long (at most {limit} characters).")
    return value


def _number(value: Any, label: str, minimum: float = 0.0, maximum: Optional[float] = None) -> float:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        raise LearningError(f"{label} must be a number.") from None
    if number < minimum or (maximum is not None and number > maximum):
        top = f" and {maximum:g}" if maximum is not None else ""
        raise LearningError(f"{label} must be between {minimum:g}{top}." if top else f"{label} must be at least {minimum:g}.")
    return number


def normalise_answer(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class LearningService:
    """All learning features, stored in the app's SQLite database."""

    def __init__(self, db, clock: Optional[Callable[[], datetime.datetime]] = None):
        self.db = db
        self.conn = db.conn
        self._lock = db._lock
        self.clock = clock or datetime.datetime.now
        self.ensure_schema()

    # ------------------------------------------------------------- basics
    def ensure_schema(self) -> None:
        with self._lock:
            self.conn.executescript(LEARNING_SCHEMA)

    def now(self) -> datetime.datetime:
        return self.clock().replace(microsecond=0)

    def _rows(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, tuple(params))]

    def _one(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self.conn.execute(sql, tuple(params)).fetchone()
            return dict(row) if row else None

    def _write(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, tuple(params))
            return int(cur.lastrowid or 0)

    def _audit(self, event: str, user_id: int, details: str) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, ?, ?)",
                (event, user_id, details[:255]))

    def user(self, actor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """The acting user, re-read so a role change or disabled account applies at once."""
        row = None
        if actor:
            row = self._one("SELECT user_id, username, full_name, role, is_active FROM users WHERE user_id = ?",
                            (int(actor.get("user_id", 0)),))
        if not row or not row.get("is_active", 1):
            raise LearningPermissionError("Your account is not active.")
        return row

    def course(self, course_id: int) -> Dict[str, Any]:
        row = self._one("SELECT c.*, t.name AS term_name, t.start_date, t.end_date FROM courses c "
                        "JOIN terms t ON t.term_id = c.term_id WHERE c.course_id = ?", (course_id,))
        if not row:
            raise LearningError("That course no longer exists.")
        return row

    @staticmethod
    def is_teaching_role(role: str) -> bool:
        return role in TEACHING_ROLES

    def course_role(self, actor: Optional[Dict[str, Any]], course_id: int) -> Optional[str]:
        """'admin', 'instructor', 'student' or None for this user in this course."""
        try:
            user = self.user(actor)
        except LearningPermissionError:
            return None
        if user["role"] == ADMIN_ROLE:
            return "admin"
        course = self._one("SELECT instructor FROM courses WHERE course_id = ?", (course_id,))
        if not course:
            return None
        if self.is_teaching_role(user["role"]):
            names = [n.strip() for n in (course["instructor"] or "").split(",")]
            if user["full_name"] in names or course_id in self._staff_course_ids(user["user_id"]):
                return "instructor"
        if self._one("SELECT 1 AS x FROM registrations WHERE course_id = ? AND user_id = ?",
                     (course_id, user["user_id"])):
            return "student"
        return None

    def _staff_course_ids(self, user_id: int) -> set:
        """Sections the user was assigned to: ``course_staff`` here, plus ``course_instructors``
        when the teacher portal (app.teaching) is installed."""
        ids = {r["course_id"] for r in self._rows("SELECT course_id FROM course_staff WHERE user_id = ?", (user_id,))}
        if self._one("SELECT 1 AS x FROM sqlite_master WHERE type = 'table' AND name = 'course_instructors'"):
            ids |= {r["course_id"] for r in self._rows("SELECT course_id FROM course_instructors WHERE user_id = ?",
                                                        (user_id,))}
        return ids

    def can_manage(self, actor: Optional[Dict[str, Any]], course_id: int) -> bool:
        return self.course_role(actor, course_id) in ("admin", "instructor")

    def _require_member(self, actor: Optional[Dict[str, Any]], course_id: int) -> str:
        role = self.course_role(actor, course_id)
        if role is None:
            raise LearningPermissionError("You are not a member of this course.")
        return role

    def _require_manager(self, actor: Optional[Dict[str, Any]], course_id: int) -> Dict[str, Any]:
        if not self.can_manage(actor, course_id):
            raise LearningPermissionError("Only the course instructor or an administrator can do this.")
        return self.user(actor)

    def _require_student(self, actor: Optional[Dict[str, Any]], course_id: int) -> Dict[str, Any]:
        if self.course_role(actor, course_id) != "student":
            raise LearningPermissionError("Only students registered in this course can do this.")
        return self.user(actor)

    # --------------------------------------------------------------- courses
    def courses_for(self, actor: Dict[str, Any], term_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Sections the user teaches or is registered in (every section for administrators)."""
        user = self.user(actor)
        where, params = "", []  # type: Tuple[str, List[Any]]
        if term_id is not None:
            where, params = " AND c.term_id = ?", [term_id]
        base = ("SELECT c.course_id, c.term_id, c.course_code, c.section, c.title, c.instructor, c.kind, "
                "c.department, t.name AS term_name FROM courses c JOIN terms t ON t.term_id = c.term_id WHERE 1=1")
        order = " ORDER BY c.course_code, c.section"
        if user["role"] == ADMIN_ROLE:
            rows = self._rows(base + where + order, params)
            role = "admin"
        elif self.is_teaching_role(user["role"]):
            rows = [r for r in self._rows(base + where + order, params)
                    if user["full_name"] in [n.strip() for n in (r["instructor"] or "").split(",")]]
            assigned = self._staff_course_ids(user["user_id"])
            seen = {r["course_id"] for r in rows}
            rows += [r for r in self._rows(base + where + order, params)
                     if r["course_id"] in assigned and r["course_id"] not in seen]
            rows.sort(key=lambda r: (r["course_code"], r["section"]))
            role = "instructor"
        else:
            rows = self._rows(base + where + " AND c.course_id IN (SELECT course_id FROM registrations WHERE user_id = ?)"
                              + order, params + [user["user_id"]])
            role = "student"
        for r in rows:
            r["my_role"] = role
        return rows

    def roster(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        self._require_member(actor, course_id)
        return self._rows(
            "SELECT u.user_id, u.username, u.full_name FROM registrations r JOIN users u ON u.user_id = r.user_id "
            "WHERE r.course_id = ? ORDER BY u.full_name", (course_id,))

    def _student_ids(self, course_id: int) -> List[int]:
        return [r["user_id"] for r in self._rows("SELECT user_id FROM registrations WHERE course_id = ?", (course_id,))]

    def assign_staff(self, actor: Dict[str, Any], course_id: int, user_id: int, staff_role: str = "Instructor") -> None:
        admin = self.user(actor)
        if admin["role"] != ADMIN_ROLE:
            raise LearningPermissionError("Only an administrator can assign course staff.")
        target = self._one("SELECT role FROM users WHERE user_id = ?", (user_id,))
        if not target or not self.is_teaching_role(target["role"]):
            raise LearningError("Only teaching staff can be assigned to a course.")
        self._write("INSERT OR REPLACE INTO course_staff (course_id, user_id, staff_role) VALUES (?, ?, ?)",
                    (course_id, user_id, staff_role))
        self._audit("COURSE_STAFF", admin["user_id"], f"Assigned user {user_id} to course {course_id} as {staff_role}")

    # ----------------------------------------------------------------- files
    def store_file(self, actor: Dict[str, Any], file_name: str, data: bytes) -> int:
        user = self.user(actor)
        name = os.path.basename(str(file_name or "").replace("\\", "/")).strip()
        if not name:
            raise LearningError("The file needs a name.")
        if len(data) > MAX_FILE_BYTES:
            raise LearningError(f"Files can be at most {MAX_FILE_BYTES // (1024 * 1024)} MB.")
        return self._write("INSERT INTO learning_files (file_name, size_bytes, data, uploaded_by, uploaded_at) "
                           "VALUES (?, ?, ?, ?, ?)", (name[:200], len(data), data, user["user_id"], fmt_ts(self.now())))

    def store_path(self, actor: Dict[str, Any], path: str) -> int:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            raise LearningError(f"Files can be at most {MAX_FILE_BYTES // (1024 * 1024)} MB.")
        with open(path, "rb") as fh:
            return self.store_file(actor, os.path.basename(path), fh.read())

    def file_info(self, file_id: Optional[int]) -> Optional[Dict[str, Any]]:
        if not file_id:
            return None
        return self._one("SELECT file_id, file_name, size_bytes, uploaded_at FROM learning_files WHERE file_id = ?",
                         (file_id,))

    def _file_course(self, file_id: int) -> List[Tuple[int, Optional[int]]]:
        """(course_id, owner student or None) for every place the file is used."""
        uses: List[Tuple[int, Optional[int]]] = []
        for r in self._rows("SELECT course_id FROM course_content WHERE file_id = ?", (file_id,)):
            uses.append((r["course_id"], None))
        for r in self._rows("SELECT course_id FROM assignments WHERE file_id = ?", (file_id,)):
            uses.append((r["course_id"], None))
        for r in self._rows("SELECT a.course_id, s.student_id FROM submissions s JOIN assignments a "
                            "ON a.assignment_id = s.assignment_id WHERE s.file_id = ?", (file_id,)):
            uses.append((r["course_id"], r["student_id"]))
        return uses

    def read_file(self, actor: Dict[str, Any], file_id: int) -> Tuple[str, bytes]:
        """Name and bytes of a file the user may open."""
        user = self.user(actor)
        row = self._one("SELECT file_name, data, uploaded_by FROM learning_files WHERE file_id = ?", (file_id,))
        if not row:
            raise LearningError("That file no longer exists.")
        allowed = row["uploaded_by"] == user["user_id"] or user["role"] == ADMIN_ROLE
        for course_id, owner in self._file_course(file_id):
            if allowed:
                break
            role = self.course_role(actor, course_id)
            if role in ("admin", "instructor") or (role == "student" and owner in (None, user["user_id"])):
                allowed = True
        if not allowed:
            raise LearningPermissionError("You can't open this file.")
        return row["file_name"], bytes(row["data"])

    # --------------------------------------------------------------- content
    def list_content(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        role = self._require_member(actor, course_id)
        hidden = "" if role in ("admin", "instructor") else " AND cc.visible = 1"
        return self._rows(
            "SELECT cc.*, f.file_name, f.size_bytes FROM course_content cc LEFT JOIN learning_files f "
            "ON f.file_id = cc.file_id WHERE cc.course_id = ?" + hidden + " ORDER BY cc.week, cc.content_id",
            (course_id,))

    def add_content(self, actor: Dict[str, Any], course_id: int, title: str, kind: str = "File", week: Any = 0,
                    body: str = "", url: str = "", file_id: Optional[int] = None, visible: bool = True) -> int:
        user = self._require_manager(actor, course_id)
        title = _clean(title, "Title", 160)
        if kind not in CONTENT_KINDS:
            raise LearningError("Pick File, Link or Note.")
        week_no = int(_number(week or 0, "Week", 0, 20))
        if kind == "File" and not file_id:
            raise LearningError("Choose a file to upload.")
        if kind == "Link":
            url = _clean(url, "Link", 500)
            if not re.match(r"^https?://", url):
                raise LearningError("The link must start with http:// or https://.")
        content_id = self._write(
            "INSERT INTO course_content (course_id, week, title, kind, body, url, file_id, visible, created_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (course_id, week_no, title, kind, _clean(body, "Description", 4000, False), url, file_id,
             1 if visible else 0, user["user_id"], fmt_ts(self.now())))
        return content_id

    def set_content_visible(self, actor: Dict[str, Any], content_id: int, visible: bool) -> None:
        row = self._one("SELECT course_id FROM course_content WHERE content_id = ?", (content_id,))
        if not row:
            raise LearningError("That item no longer exists.")
        self._require_manager(actor, row["course_id"])
        self._write("UPDATE course_content SET visible = ? WHERE content_id = ?", (1 if visible else 0, content_id))

    def delete_content(self, actor: Dict[str, Any], content_id: int) -> None:
        row = self._one("SELECT course_id FROM course_content WHERE content_id = ?", (content_id,))
        if not row:
            return
        self._require_manager(actor, row["course_id"])
        self._write("DELETE FROM course_content WHERE content_id = ?", (content_id,))

    # --------------------------------------------------------- announcements
    def list_announcements(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        self._require_member(actor, course_id)
        return self._rows(
            "SELECT a.*, COALESCE(u.full_name, '') AS author FROM announcements a LEFT JOIN users u "
            "ON u.user_id = a.author_id WHERE a.course_id = ? ORDER BY a.pinned DESC, a.posted_at DESC", (course_id,))

    def post_announcement(self, actor: Dict[str, Any], course_id: int, title: str, body: str,
                          pinned: bool = False) -> int:
        user = self._require_manager(actor, course_id)
        return self._write(
            "INSERT INTO announcements (course_id, author_id, title, body, pinned, posted_at) VALUES (?, ?, ?, ?, ?, ?)",
            (course_id, user["user_id"], _clean(title, "Title", 160), _clean(body, "Message", 6000),
             1 if pinned else 0, fmt_ts(self.now())))

    def delete_announcement(self, actor: Dict[str, Any], announcement_id: int) -> None:
        row = self._one("SELECT course_id FROM announcements WHERE announcement_id = ?", (announcement_id,))
        if row:
            self._require_manager(actor, row["course_id"])
            self._write("DELETE FROM announcements WHERE announcement_id = ?", (announcement_id,))

    # ----------------------------------------------------------- discussions
    def list_threads(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        self._require_member(actor, course_id)
        return self._rows(
            "SELECT t.*, COALESCE(u.full_name, '') AS author, "
            "(SELECT COUNT(*) FROM discussion_posts p WHERE p.thread_id = t.thread_id) AS replies "
            "FROM discussion_threads t LEFT JOIN users u ON u.user_id = t.author_id WHERE t.course_id = ? "
            "ORDER BY t.pinned DESC, t.last_activity DESC", (course_id,))

    def thread(self, actor: Dict[str, Any], thread_id: int) -> Dict[str, Any]:
        row = self._one("SELECT t.*, COALESCE(u.full_name, '') AS author, COALESCE(u.role, '') AS author_role "
                        "FROM discussion_threads t LEFT JOIN users u ON u.user_id = t.author_id WHERE t.thread_id = ?",
                        (thread_id,))
        if not row:
            raise LearningError("That discussion no longer exists.")
        self._require_member(actor, row["course_id"])
        row["posts"] = self._rows(
            "SELECT p.*, COALESCE(u.full_name, '') AS author, COALESCE(u.role, '') AS author_role "
            "FROM discussion_posts p LEFT JOIN users u ON u.user_id = p.author_id WHERE p.thread_id = ? "
            "ORDER BY p.posted_at, p.post_id", (thread_id,))
        return row

    def start_thread(self, actor: Dict[str, Any], course_id: int, title: str, body: str) -> int:
        self._require_member(actor, course_id)
        user = self.user(actor)
        now = fmt_ts(self.now())
        return self._write(
            "INSERT INTO discussion_threads (course_id, author_id, title, body, created_at, last_activity) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (course_id, user["user_id"], _clean(title, "Title", 160), _clean(body, "Message", 6000), now, now))

    def reply(self, actor: Dict[str, Any], thread_id: int, body: str) -> int:
        row = self._one("SELECT course_id, locked FROM discussion_threads WHERE thread_id = ?", (thread_id,))
        if not row:
            raise LearningError("That discussion no longer exists.")
        role = self._require_member(actor, row["course_id"])
        if row["locked"] and role not in ("admin", "instructor"):
            raise LearningError("This discussion is locked by the instructor.")
        user = self.user(actor)
        now = fmt_ts(self.now())
        post_id = self._write("INSERT INTO discussion_posts (thread_id, author_id, body, posted_at) VALUES (?, ?, ?, ?)",
                              (thread_id, user["user_id"], _clean(body, "Reply", 6000), now))
        self._write("UPDATE discussion_threads SET last_activity = ? WHERE thread_id = ?", (now, thread_id))
        return post_id

    def moderate_thread(self, actor: Dict[str, Any], thread_id: int, pinned: Optional[bool] = None,
                        locked: Optional[bool] = None, delete: bool = False) -> None:
        row = self._one("SELECT course_id FROM discussion_threads WHERE thread_id = ?", (thread_id,))
        if not row:
            raise LearningError("That discussion no longer exists.")
        self._require_manager(actor, row["course_id"])
        if delete:
            self._write("DELETE FROM discussion_threads WHERE thread_id = ?", (thread_id,))
            return
        if pinned is not None:
            self._write("UPDATE discussion_threads SET pinned = ? WHERE thread_id = ?", (1 if pinned else 0, thread_id))
        if locked is not None:
            self._write("UPDATE discussion_threads SET locked = ? WHERE thread_id = ?", (1 if locked else 0, thread_id))

    # ----------------------------------------------------------- assignments
    def assignment(self, assignment_id: int) -> Dict[str, Any]:
        row = self._one("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,))
        if not row:
            raise LearningError("That assignment no longer exists.")
        return row

    def create_assignment(self, actor: Dict[str, Any], course_id: int, title: str, due_at: str, points: Any = 10,
                          instructions: str = "", category: str = "Assignment", late_days: Any = 3,
                          late_penalty: Any = 10, file_id: Optional[int] = None, published: bool = True) -> int:
        user = self._require_manager(actor, course_id)
        if category not in ASSIGNMENT_CATEGORIES:
            raise LearningError("Category must be Assignment, Lab or Project.")
        assignment_id = self._write(
            "INSERT INTO assignments (course_id, title, instructions, category, points, due_at, late_days, late_penalty, "
            "file_id, published, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (course_id, _clean(title, "Title", 160), _clean(instructions, "Instructions", 8000, False), category,
             _number(points, "Points", 0.5, 1000), require_ts(due_at, "Due date"),
             int(_number(late_days, "Late days", 0, 30)), _number(late_penalty, "Late penalty", 0, 100), file_id,
             1 if published else 0, user["user_id"], fmt_ts(self.now())))
        return assignment_id

    def update_assignment(self, actor: Dict[str, Any], assignment_id: int, **changes: Any) -> None:
        a = self.assignment(assignment_id)
        self._require_manager(actor, a["course_id"])
        checks = {
            "title": lambda v: _clean(v, "Title", 160),
            "instructions": lambda v: _clean(v, "Instructions", 8000, False),
            "points": lambda v: _number(v, "Points", 0.5, 1000),
            "due_at": lambda v: require_ts(v, "Due date"),
            "late_days": lambda v: int(_number(v, "Late days", 0, 30)),
            "late_penalty": lambda v: _number(v, "Late penalty", 0, 100),
            "published": lambda v: 1 if v else 0,
            "category": lambda v: v if v in ASSIGNMENT_CATEGORIES else (_ for _ in ()).throw(
                LearningError("Category must be Assignment, Lab or Project.")),
        }
        for key, value in changes.items():
            if key not in checks:
                raise LearningError(f"Unknown field {key}.")
            self._write(f"UPDATE assignments SET {key} = ? WHERE assignment_id = ?", (checks[key](value), assignment_id))

    def delete_assignment(self, actor: Dict[str, Any], assignment_id: int) -> None:
        a = self.assignment(assignment_id)
        self._require_manager(actor, a["course_id"])
        self._write("DELETE FROM assignments WHERE assignment_id = ?", (assignment_id,))

    @staticmethod
    def late_info(assignment: Dict[str, Any], submitted_at: Optional[str]) -> Tuple[int, float]:
        """(days late, penalty %) for a submission time."""
        due, sent = parse_ts(assignment["due_at"]), parse_ts(submitted_at)
        if not due or not sent or sent <= due:
            return 0, 0.0
        days = int((sent - due).total_seconds() // 86400) + 1
        return days, min(100.0, days * float(assignment["late_penalty"]))

    def assignment_state(self, assignment: Dict[str, Any], now: Optional[datetime.datetime] = None) -> str:
        """'open', 'late' (inside the late window) or 'closed'."""
        now = now or self.now()
        due = parse_ts(assignment["due_at"])
        if due is None or now <= due:
            return "open"
        if now <= due + datetime.timedelta(days=int(assignment["late_days"])):
            return "late"
        return "closed"

    def list_assignments(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        """Assignments with, for students, their own submission and, for staff, counts."""
        role = self._require_member(actor, course_id)
        user = self.user(actor)
        now = self.now()
        hidden = "" if role in ("admin", "instructor") else " AND published = 1"
        rows = self._rows("SELECT * FROM assignments WHERE course_id = ?" + hidden + " ORDER BY due_at, assignment_id",
                          (course_id,))
        students = len(self._student_ids(course_id))
        for a in rows:
            a["state"] = self.assignment_state(a, now)
            if role == "student":
                sub = self._one("SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ?",
                                (a["assignment_id"], user["user_id"]))
                a["submission"] = sub
                a["status"] = self._student_status(a, sub)
            else:
                counts = self._one(
                    "SELECT COUNT(submitted_at) AS submitted, COUNT(score) AS graded FROM submissions "
                    "WHERE assignment_id = ?", (a["assignment_id"],)) or {}
                a["submitted"] = counts.get("submitted", 0)
                a["graded"] = counts.get("graded", 0)
                a["students"] = students
                a["status"] = f"{a['submitted']}/{students} in · {a['submitted'] - a['graded'] if a['submitted'] >= a['graded'] else 0} to grade"
        return rows

    def _student_status(self, a: Dict[str, Any], sub: Optional[Dict[str, Any]]) -> str:
        if sub and sub.get("score") is not None:
            return "Graded"
        if sub and sub.get("submitted_at"):
            days, _pen = self.late_info(a, sub["submitted_at"])
            return f"Submitted late ({days}d)" if days else "Submitted"
        state = a.get("state") or self.assignment_state(a)
        return {"open": "Not submitted", "late": "Overdue (late window)", "closed": "Missing"}[state]

    def submit_assignment(self, actor: Dict[str, Any], assignment_id: int, text: str = "",
                          file_id: Optional[int] = None) -> Dict[str, Any]:
        a = self.assignment(assignment_id)
        user = self._require_student(actor, a["course_id"])
        if not a["published"]:
            raise LearningError("This assignment is not open yet.")
        text = _clean(text, "Answer", 20000, False)
        if not text and not file_id:
            raise LearningError("Attach a file or write an answer before submitting.")
        now = self.now()
        if self.assignment_state(a, now) == "closed":
            raise LearningError("The due date and late window have passed. Contact your instructor.")
        existing = self._one("SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ?",
                             (assignment_id, user["user_id"]))
        if existing and existing.get("score") is not None:
            raise LearningError("This assignment is already graded, so it can't be resubmitted.")
        if existing:
            self._write("UPDATE submissions SET text = ?, file_id = ?, submitted_at = ?, attempt = attempt + 1 "
                        "WHERE submission_id = ?", (text, file_id, fmt_ts(now), existing["submission_id"]))
        else:
            self._write("INSERT INTO submissions (assignment_id, student_id, text, file_id, submitted_at) "
                        "VALUES (?, ?, ?, ?, ?)", (assignment_id, user["user_id"], text, file_id, fmt_ts(now)))
        sub = self._one("SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ?",
                        (assignment_id, user["user_id"]))
        assert sub is not None
        sub["days_late"], sub["penalty"] = self.late_info(a, sub["submitted_at"])
        return sub

    def submissions(self, actor: Dict[str, Any], assignment_id: int) -> List[Dict[str, Any]]:
        """One row per registered student (submitted or not), for grading."""
        a = self.assignment(assignment_id)
        self._require_manager(actor, a["course_id"])
        rows = self._rows(
            "SELECT u.user_id AS student_id, u.username, u.full_name, s.submission_id, s.text, s.file_id, "
            "s.submitted_at, s.attempt, s.score, s.feedback, s.graded_at, f.file_name "
            "FROM registrations r JOIN users u ON u.user_id = r.user_id "
            "LEFT JOIN submissions s ON s.assignment_id = ? AND s.student_id = r.user_id "
            "LEFT JOIN learning_files f ON f.file_id = s.file_id "
            "WHERE r.course_id = ? ORDER BY u.full_name", (assignment_id, a["course_id"]))
        state = self.assignment_state(a)
        for r in rows:
            r["days_late"], r["penalty"] = self.late_info(a, r["submitted_at"])
            r["final"] = None if r["score"] is None else round(r["score"] * (1 - r["penalty"] / 100), 2)
            if r["score"] is not None:
                r["status"] = "Graded"
            elif r["submitted_at"]:
                r["status"] = "Needs grading"
            else:
                r["status"] = "Missing" if state == "closed" else "Not submitted"
        return rows

    def grade_submission(self, actor: Dict[str, Any], assignment_id: int, student_id: int, score: Any,
                         feedback: str = "") -> None:
        a = self.assignment(assignment_id)
        grader = self._require_manager(actor, a["course_id"])
        if student_id not in self._student_ids(a["course_id"]):
            raise LearningError("That student is not registered in this course.")
        value = _number(score, "Score", 0, float(a["points"]))
        feedback = _clean(feedback, "Feedback", 6000, False)
        now = fmt_ts(self.now())
        with self._lock:
            existing = self.conn.execute("SELECT submission_id FROM submissions WHERE assignment_id = ? AND student_id = ?",
                                         (assignment_id, student_id)).fetchone()
            if existing:
                self.conn.execute("UPDATE submissions SET score = ?, feedback = ?, graded_by = ?, graded_at = ? "
                                  "WHERE submission_id = ?", (value, feedback, grader["user_id"], now, existing[0]))
            else:  # grading a paper hand-in or giving zero for a missing one
                self.conn.execute("INSERT INTO submissions (assignment_id, student_id, score, feedback, graded_by, graded_at) "
                                  "VALUES (?, ?, ?, ?, ?, ?)",
                                  (assignment_id, student_id, value, feedback, grader["user_id"], now))

    # ---------------------------------------------------------------- quizzes
    def quiz(self, quiz_id: int) -> Dict[str, Any]:
        row = self._one("SELECT * FROM quizzes WHERE quiz_id = ?", (quiz_id,))
        if not row:
            raise LearningError("That quiz no longer exists.")
        return row

    def create_quiz(self, actor: Dict[str, Any], course_id: int, title: str, opens_at: str, closes_at: str,
                    time_limit: Any = 20, category: str = "Quiz", description: str = "", max_attempts: Any = 1,
                    show_answers: bool = True, published: bool = True, location: str = "") -> int:
        user = self._require_manager(actor, course_id)
        if category not in QUIZ_CATEGORIES:
            raise LearningError("Category must be Quiz, Midterm or Final.")
        opens, closes = require_ts(opens_at, "Opens"), require_ts(closes_at, "Closes")
        if opens >= closes:
            raise LearningError("The quiz must close after it opens.")
        return self._write(
            "INSERT INTO quizzes (course_id, title, description, category, opens_at, closes_at, time_limit, max_attempts, "
            "show_answers, published, location, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (course_id, _clean(title, "Title", 160), _clean(description, "Description", 4000, False), category, opens,
             closes, int(_number(time_limit, "Time limit", 1, 600)), int(_number(max_attempts, "Attempts", 1, 10)),
             1 if show_answers else 0, 1 if published else 0, _clean(location, "Location", 120, False),
             user["user_id"], fmt_ts(self.now())))

    def delete_quiz(self, actor: Dict[str, Any], quiz_id: int) -> None:
        q = self.quiz(quiz_id)
        self._require_manager(actor, q["course_id"])
        self._write("DELETE FROM quizzes WHERE quiz_id = ?", (quiz_id,))

    def add_question(self, actor: Dict[str, Any], quiz_id: int, kind: str, prompt: str,
                     choices: Optional[Sequence[str]] = None, answer: Any = "", points: Any = 1) -> int:
        q = self.quiz(quiz_id)
        self._require_manager(actor, q["course_id"])
        if kind not in QUESTION_KINDS:
            raise LearningError("Question type must be MCQ, TF or Short.")
        prompt = _clean(prompt, "Question", 2000)
        opts: List[str] = []
        if kind == "MCQ":
            opts = [str(c).strip() for c in (choices or []) if str(c).strip()]
            if len(opts) < 2:
                raise LearningError("A multiple-choice question needs at least two choices.")
            ans = str(answer).strip()
            if ans.isdigit() and 0 <= int(ans) < len(opts):
                ans = str(int(ans))
            elif ans in opts:
                ans = str(opts.index(ans))
            else:
                raise LearningError("The answer must be one of the choices.")
        elif kind == "TF":
            ans = {"true": "True", "t": "True", "1": "True", "false": "False", "f": "False", "0": "False"}.get(
                str(answer).strip().lower(), "")
            if not ans:
                raise LearningError("The answer must be True or False.")
            opts = ["True", "False"]
        else:
            ans = _clean(answer, "Model answer", 500, False)
        position = (self._one("SELECT COALESCE(MAX(position), 0) AS p FROM quiz_questions WHERE quiz_id = ?",
                              (quiz_id,)) or {"p": 0})["p"] + 1
        return self._write("INSERT INTO quiz_questions (quiz_id, position, kind, prompt, choices, answer, points) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (quiz_id, position, kind, prompt, json.dumps(opts), ans, _number(points, "Points", 0.5, 100)))

    def delete_question(self, actor: Dict[str, Any], question_id: int) -> None:
        row = self._one("SELECT q.course_id FROM quiz_questions qq JOIN quizzes q ON q.quiz_id = qq.quiz_id "
                        "WHERE qq.question_id = ?", (question_id,))
        if row:
            self._require_manager(actor, row["course_id"])
            self._write("DELETE FROM quiz_questions WHERE question_id = ?", (question_id,))

    def questions(self, actor: Dict[str, Any], quiz_id: int, with_answers: bool = False) -> List[Dict[str, Any]]:
        q = self.quiz(quiz_id)
        role = self._require_member(actor, q["course_id"])
        rows = self._rows("SELECT * FROM quiz_questions WHERE quiz_id = ? ORDER BY position, question_id", (quiz_id,))
        for r in rows:
            r["choices"] = json.loads(r["choices"] or "[]")
            if not (with_answers and role in ("admin", "instructor")):
                r.pop("answer", None)
        return rows

    def quiz_total(self, quiz_id: int) -> float:
        return float((self._one("SELECT COALESCE(SUM(points), 0) AS t FROM quiz_questions WHERE quiz_id = ?",
                                (quiz_id,)) or {"t": 0})["t"])

    def quiz_state(self, quiz: Dict[str, Any], now: Optional[datetime.datetime] = None) -> str:
        """'upcoming', 'open' or 'closed'."""
        now = now or self.now()
        if now < parse_ts(quiz["opens_at"]):  # type: ignore[operator]
            return "upcoming"
        if now > parse_ts(quiz["closes_at"]):  # type: ignore[operator]
            return "closed"
        return "open"

    def list_quizzes(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        role = self._require_member(actor, course_id)
        user = self.user(actor)
        hidden = "" if role in ("admin", "instructor") else " AND published = 1"
        rows = self._rows("SELECT * FROM quizzes WHERE course_id = ?" + hidden + " ORDER BY opens_at, quiz_id",
                          (course_id,))
        now = self.now()
        for q in rows:
            q["state"] = self.quiz_state(q, now)
            q["total"] = self.quiz_total(q["quiz_id"])
            q["questions"] = (self._one("SELECT COUNT(*) AS n FROM quiz_questions WHERE quiz_id = ?",
                                        (q["quiz_id"],)) or {"n": 0})["n"]
            if role == "student":
                attempts = self._rows("SELECT * FROM quiz_attempts WHERE quiz_id = ? AND student_id = ? "
                                      "ORDER BY attempt_id", (q["quiz_id"], user["user_id"]))
                q["attempts"] = attempts
                done = [a for a in attempts if a["submitted_at"]]
                best = max((a["score"] for a in done if a["score"] is not None), default=None)
                q["best"] = best
                if any(a["needs_review"] for a in done) and best is None:
                    q["status"] = "Submitted · awaiting marking"
                elif done:
                    q["status"] = "Completed" if best is not None else "Submitted · awaiting marking"
                elif any(not a["submitted_at"] for a in attempts):
                    q["status"] = "In progress"
                else:
                    q["status"] = {"upcoming": "Not open yet", "open": "Open now", "closed": "Missed"}[q["state"]]
            else:
                counts = self._one("SELECT COUNT(DISTINCT student_id) AS took, SUM(needs_review) AS review "
                                   "FROM quiz_attempts WHERE quiz_id = ? AND submitted_at IS NOT NULL",
                                   (q["quiz_id"],)) or {}
                q["took"] = counts.get("took") or 0
                q["to_review"] = counts.get("review") or 0
                q["status"] = f"{q['took']} took it" + (f" · {q['to_review']} to mark" if q["to_review"] else "")
        return rows

    def start_attempt(self, actor: Dict[str, Any], quiz_id: int) -> Dict[str, Any]:
        """Start (or resume) an attempt. Returns the attempt with its questions and deadline."""
        q = self.quiz(quiz_id)
        user = self._require_student(actor, q["course_id"])
        if not q["published"]:
            raise LearningError("This quiz is not available.")
        now = self.now()
        state = self.quiz_state(q, now)
        if state == "upcoming":
            raise LearningError(f"This {q['category'].lower()} opens at {q['opens_at'][:16]}.")
        if state == "closed":
            raise LearningError(f"This {q['category'].lower()} closed at {q['closes_at'][:16]}.")
        attempts = self._rows("SELECT * FROM quiz_attempts WHERE quiz_id = ? AND student_id = ? ORDER BY attempt_id",
                              (quiz_id, user["user_id"]))
        open_attempt = next((a for a in attempts if not a["submitted_at"]), None)
        if open_attempt is None:
            if len(attempts) >= int(q["max_attempts"]):
                raise LearningError("You have used all your attempts.")
            attempt_id = self._write("INSERT INTO quiz_attempts (quiz_id, student_id, started_at) VALUES (?, ?, ?)",
                                     (quiz_id, user["user_id"], fmt_ts(now)))
            open_attempt = self._one("SELECT * FROM quiz_attempts WHERE attempt_id = ?", (attempt_id,))
        assert open_attempt is not None
        started = parse_ts(open_attempt["started_at"]) or now
        deadline = min(started + datetime.timedelta(minutes=int(q["time_limit"])), parse_ts(q["closes_at"]) or now)
        open_attempt["deadline"] = fmt_ts(deadline)
        open_attempt["quiz"] = q
        open_attempt["questions"] = self.questions(actor, quiz_id)
        return open_attempt

    def _grade_answers(self, quiz_id: int, answers: Dict[str, Any]) -> Tuple[float, bool, List[Dict[str, Any]]]:
        """(automatic score, needs manual marking, per-question detail)."""
        score, review, detail = 0.0, False, []
        for q in self._rows("SELECT * FROM quiz_questions WHERE quiz_id = ? ORDER BY position", (quiz_id,)):
            given = answers.get(str(q["question_id"]), "")
            right: Optional[bool]
            if q["kind"] in ("MCQ", "TF"):
                right = str(given).strip() == str(q["answer"]).strip() and str(given).strip() != ""
                if right:
                    score += float(q["points"])
            else:
                model = normalise_answer(q["answer"])
                if model and normalise_answer(given) == model:
                    right = True
                    score += float(q["points"])
                elif not str(given).strip():
                    right = False
                else:
                    right = None
                    review = True
            detail.append({"question_id": q["question_id"], "right": right, "points": q["points"]})
        return round(score, 2), review, detail

    def submit_attempt(self, actor: Dict[str, Any], attempt_id: int, answers: Dict[Any, Any]) -> Dict[str, Any]:
        attempt = self._one("SELECT * FROM quiz_attempts WHERE attempt_id = ?", (attempt_id,))
        if not attempt:
            raise LearningError("That attempt no longer exists.")
        user = self.user(actor)
        if attempt["student_id"] != user["user_id"]:
            raise LearningPermissionError("This is not your attempt.")
        if attempt["submitted_at"]:
            raise LearningError("This attempt was already submitted.")
        q = self.quiz(attempt["quiz_id"])
        now = self.now()
        started = parse_ts(attempt["started_at"]) or now
        limit = min(started + datetime.timedelta(minutes=int(q["time_limit"])), parse_ts(q["closes_at"]) or now)
        if now > limit + datetime.timedelta(seconds=QUIZ_GRACE_SECONDS):
            # Too late: keep the attempt but record it as submitted with no answers.
            answers = {}
        clean = {str(k): str(v) for k, v in (answers or {}).items()}
        score, review, _detail = self._grade_answers(q["quiz_id"], clean)
        self._write("UPDATE quiz_attempts SET submitted_at = ?, answers = ?, auto_score = ?, score = ?, needs_review = ? "
                    "WHERE attempt_id = ?", (fmt_ts(now), json.dumps(clean), score, None if review else score,
                                             1 if review else 0, attempt_id))
        return self.attempt_result(actor, attempt_id)

    def attempt_result(self, actor: Dict[str, Any], attempt_id: int) -> Dict[str, Any]:
        attempt = self._one("SELECT a.*, u.full_name FROM quiz_attempts a JOIN users u ON u.user_id = a.student_id "
                            "WHERE a.attempt_id = ?", (attempt_id,))
        if not attempt:
            raise LearningError("That attempt no longer exists.")
        q = self.quiz(attempt["quiz_id"])
        user = self.user(actor)
        staff = self.can_manage(actor, q["course_id"])
        if attempt["student_id"] != user["user_id"] and not staff:
            raise LearningPermissionError("You can't see this attempt.")
        answers = json.loads(attempt["answers"] or "{}")
        reveal = staff or (q["show_answers"] and self.quiz_state(q) == "closed") or (
            q["show_answers"] and int(q["max_attempts"]) == 1)
        items = []
        _s, _r, detail = self._grade_answers(q["quiz_id"], answers)
        right_by_q = {d["question_id"]: d["right"] for d in detail}
        for qq in self._rows("SELECT * FROM quiz_questions WHERE quiz_id = ? ORDER BY position", (q["quiz_id"],)):
            choices = json.loads(qq["choices"] or "[]")
            given = answers.get(str(qq["question_id"]), "")
            shown = choices[int(given)] if qq["kind"] == "MCQ" and str(given).isdigit() and int(given) < len(choices) else given
            correct = qq["answer"]
            if qq["kind"] == "MCQ" and str(correct).isdigit() and int(correct) < len(choices):
                correct = choices[int(correct)]
            items.append({"prompt": qq["prompt"], "kind": qq["kind"], "given": shown, "points": qq["points"],
                          "right": right_by_q.get(qq["question_id"]), "correct": correct if reveal else None})
        attempt["items"] = items
        attempt["total"] = self.quiz_total(q["quiz_id"])
        attempt["quiz"] = q
        return attempt

    def quiz_attempts(self, actor: Dict[str, Any], quiz_id: int) -> List[Dict[str, Any]]:
        q = self.quiz(quiz_id)
        self._require_manager(actor, q["course_id"])
        return self._rows(
            "SELECT a.*, u.full_name, u.username FROM quiz_attempts a JOIN users u ON u.user_id = a.student_id "
            "WHERE a.quiz_id = ? ORDER BY u.full_name, a.attempt_id", (quiz_id,))

    def mark_attempt(self, actor: Dict[str, Any], attempt_id: int, score: Any, feedback: str = "") -> None:
        attempt = self._one("SELECT * FROM quiz_attempts WHERE attempt_id = ?", (attempt_id,))
        if not attempt:
            raise LearningError("That attempt no longer exists.")
        q = self.quiz(attempt["quiz_id"])
        self._require_manager(actor, q["course_id"])
        if not attempt["submitted_at"]:
            raise LearningError("The student has not submitted this attempt yet.")
        value = _number(score, "Score", 0, self.quiz_total(q["quiz_id"]))
        self._write("UPDATE quiz_attempts SET manual_score = ?, score = ?, needs_review = 0, feedback = ? "
                    "WHERE attempt_id = ?", (value, value, _clean(feedback, "Feedback", 4000, False), attempt_id))

    # -------------------------------------------------------------- gradebook
    def weights(self, course_id: int) -> Dict[str, float]:
        stored = {r["category"]: float(r["weight"]) for r in
                  self._rows("SELECT category, weight FROM grade_weights WHERE course_id = ?", (course_id,))}
        return {c: stored.get(c, DEFAULT_WEIGHTS[c]) for c in CATEGORIES}

    def set_weights(self, actor: Dict[str, Any], course_id: int, weights: Dict[str, Any]) -> Dict[str, float]:
        self._require_manager(actor, course_id)
        clean = {c: _number(weights.get(c, 0), f"{c} weight", 0, 100) for c in CATEGORIES}
        if abs(sum(clean.values()) - 100) > 0.01:
            raise LearningError(f"The weights must add up to 100 (now {sum(clean.values()):g}).")
        with self._lock:
            for c, w in clean.items():
                self.conn.execute("INSERT OR REPLACE INTO grade_weights (course_id, category, weight) VALUES (?, ?, ?)",
                                  (course_id, c, w))
        return clean

    def _grade_items(self, course_id: int) -> List[Dict[str, Any]]:
        items = []
        for a in self._rows("SELECT * FROM assignments WHERE course_id = ? AND published = 1 ORDER BY due_at",
                            (course_id,)):
            items.append({"key": f"a{a['assignment_id']}", "kind": "assignment", "id": a["assignment_id"],
                          "title": a["title"], "category": a["category"], "points": float(a["points"]),
                          "due": a["due_at"], "row": a})
        for q in self._rows("SELECT * FROM quizzes WHERE course_id = ? AND published = 1 ORDER BY opens_at",
                            (course_id,)):
            total = self.quiz_total(q["quiz_id"])
            if total <= 0:
                continue
            items.append({"key": f"q{q['quiz_id']}", "kind": "quiz", "id": q["quiz_id"], "title": q["title"],
                          "category": q["category"], "points": total, "due": q["closes_at"], "row": q})
        items.sort(key=lambda i: i["due"])
        return items

    def _scores(self, course_id: int, items: List[Dict[str, Any]], student_ids: Iterable[int]
                ) -> Dict[int, Dict[str, Dict[str, Any]]]:
        """student -> item key -> {score, status} (score already net of late penalty)."""
        ids = list(student_ids)
        out: Dict[int, Dict[str, Dict[str, Any]]] = {sid: {} for sid in ids}
        now = self.now()
        for item in items:
            if item["kind"] == "assignment":
                a = item["row"]
                subs = {r["student_id"]: r for r in self._rows(
                    "SELECT student_id, score, submitted_at FROM submissions WHERE assignment_id = ?", (item["id"],))}
                state = self.assignment_state(a, now)
                for sid in ids:
                    s = subs.get(sid)
                    if s and s["score"] is not None:
                        _d, pen = self.late_info(a, s["submitted_at"])
                        out[sid][item["key"]] = {"score": round(s["score"] * (1 - pen / 100), 2),
                                                 "status": "Graded" + (f" (-{pen:g}% late)" if pen else "")}
                    elif s and s["submitted_at"]:
                        out[sid][item["key"]] = {"score": None, "status": "Needs grading"}
                    elif state == "closed":
                        out[sid][item["key"]] = {"score": 0.0, "status": "Missing"}
                    else:
                        out[sid][item["key"]] = {"score": None, "status": "Not due yet" if state == "open" else "Overdue"}
            else:
                q = item["row"]
                best: Dict[int, Dict[str, Any]] = {}
                for r in self._rows("SELECT student_id, score, needs_review FROM quiz_attempts WHERE quiz_id = ? "
                                    "AND submitted_at IS NOT NULL", (item["id"],)):
                    cur = best.setdefault(r["student_id"], {"score": None, "review": False})
                    if r["score"] is not None and (cur["score"] is None or r["score"] > cur["score"]):
                        cur["score"] = r["score"]
                    cur["review"] = cur["review"] or bool(r["needs_review"])
                state = self.quiz_state(q, now)
                for sid in ids:
                    b = best.get(sid)
                    if b and b["score"] is not None:
                        out[sid][item["key"]] = {"score": float(b["score"]), "status": "Graded"}
                    elif b:
                        out[sid][item["key"]] = {"score": None, "status": "Needs marking"}
                    elif state == "closed":
                        out[sid][item["key"]] = {"score": 0.0, "status": "Missed"}
                    else:
                        out[sid][item["key"]] = {"score": None,
                                                 "status": "Upcoming" if state == "upcoming" else "Open now"}
        return out

    @staticmethod
    def _total(items: List[Dict[str, Any]], scores: Dict[str, Dict[str, Any]], weights: Dict[str, float]
               ) -> Tuple[Optional[float], Dict[str, Optional[float]]]:
        """Weighted % over the categories that have graded work so far."""
        earned: Dict[str, float] = {}
        possible: Dict[str, float] = {}
        for item in items:
            s = scores.get(item["key"], {})
            if s.get("score") is None:
                continue
            earned[item["category"]] = earned.get(item["category"], 0.0) + float(s["score"])
            possible[item["category"]] = possible.get(item["category"], 0.0) + item["points"]
        per_cat = {c: (earned[c] / possible[c] * 100 if possible.get(c) else None) for c in CATEGORIES if c in possible}
        used = {c: weights.get(c, 0.0) for c in per_cat if weights.get(c, 0.0) > 0}
        if not used:
            return None, per_cat
        total = sum(per_cat[c] * w for c, w in used.items() if per_cat[c] is not None) / sum(used.values())
        return round(total, 2), per_cat

    def student_grades(self, actor: Dict[str, Any], course_id: int, student_id: Optional[int] = None) -> Dict[str, Any]:
        """A student's gradebook for one course: items, category %, total and letter."""
        role = self._require_member(actor, course_id)
        user = self.user(actor)
        sid = user["user_id"] if role == "student" else int(student_id or 0)
        if role == "student" and student_id not in (None, user["user_id"]):
            raise LearningPermissionError("You can only see your own grades.")
        items = self._grade_items(course_id)
        scores = self._scores(course_id, items, [sid])[sid]
        weights = self.weights(course_id)
        total, per_cat = self._total(items, scores, weights)
        letter, points = letter_for(total)
        rows = []
        for item in items:
            s = scores.get(item["key"], {})
            rows.append({"title": item["title"], "category": item["category"], "due": item["due"],
                         "points": item["points"], "score": s.get("score"), "status": s.get("status", ""),
                         "kind": item["kind"], "id": item["id"],
                         "feedback": self._feedback(item, sid)})
        att = self.attendance_summary(course_id, sid)
        return {"items": rows, "total": total, "letter": letter, "grade_points": points, "weights": weights,
                "categories": per_cat, "attendance": att}

    def _feedback(self, item: Dict[str, Any], student_id: int) -> str:
        if item["kind"] == "assignment":
            row = self._one("SELECT feedback FROM submissions WHERE assignment_id = ? AND student_id = ?",
                            (item["id"], student_id))
        else:
            row = self._one("SELECT feedback FROM quiz_attempts WHERE quiz_id = ? AND student_id = ? AND feedback != '' "
                            "ORDER BY attempt_id DESC LIMIT 1", (item["id"], student_id))
        return (row or {}).get("feedback") or ""

    def gradebook(self, actor: Dict[str, Any], course_id: int) -> Dict[str, Any]:
        """The instructor's grade centre: every student against every item."""
        self._require_manager(actor, course_id)
        items = self._grade_items(course_id)
        students = self._rows("SELECT u.user_id, u.username, u.full_name FROM registrations r JOIN users u "
                              "ON u.user_id = r.user_id WHERE r.course_id = ? ORDER BY u.full_name", (course_id,))
        scores = self._scores(course_id, items, [s["user_id"] for s in students])
        weights = self.weights(course_id)
        absence = self.attendance_by_student(course_id)
        rows = []
        for s in students:
            total, _per = self._total(items, scores[s["user_id"]], weights)
            letter, _gp = letter_for(total)
            att = absence.get(s["user_id"], {"absence_pct": 0.0, "held": 0})
            rows.append({**s, "scores": scores[s["user_id"]], "total": total,
                         "letter": "DN" if att["absence_pct"] >= ABSENCE_DENIED else letter,
                         "absence_pct": att["absence_pct"]})
        totals = [r["total"] for r in rows if r["total"] is not None]
        return {"items": items, "students": rows, "weights": weights,
                "average": round(sum(totals) / len(totals), 2) if totals else None}

    # ------------------------------------------------------------- attendance
    def open_check_in(self, actor: Dict[str, Any], course_id: int, minutes: int = CHECK_IN_MINUTES,
                      time_slot: str = "", class_date: Optional[str] = None) -> Dict[str, Any]:
        """Open (or reopen) today's check-in for this class."""
        user = self._require_manager(actor, course_id)
        now = self.now()
        day = class_date or now.date().isoformat()
        slot = time_slot or self.current_slot(course_id, now) or now.strftime("%H:00")
        closes = fmt_ts(now + datetime.timedelta(minutes=max(1, int(minutes))))
        existing = self._one("SELECT * FROM attendance_sessions WHERE course_id = ? AND class_date = ? AND time_slot = ?",
                             (course_id, day, slot))
        if existing:
            self._write("UPDATE attendance_sessions SET opened_at = ?, closes_at = ? WHERE session_id = ?",
                        (fmt_ts(now), closes, existing["session_id"]))
            session_id = existing["session_id"]
        else:
            session_id = self._write(
                "INSERT INTO attendance_sessions (course_id, class_date, time_slot, opened_at, closes_at, secret, created_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (course_id, day, slot, fmt_ts(now), closes, secrets.token_hex(16), user["user_id"]))
            with self._lock:  # everyone starts absent; checking in changes it
                self.conn.executemany(
                    "INSERT OR IGNORE INTO attendance_records (session_id, student_id, status, method) "
                    "VALUES (?, ?, 'Absent', 'Auto')", [(session_id, sid) for sid in self._student_ids(course_id)])
        return self.session_info(session_id)

    def current_slot(self, course_id: int, now: datetime.datetime) -> str:
        """The course's meeting slot today that is nearest to now, if it meets today."""
        rows = self._rows("SELECT time_slot FROM course_meetings WHERE course_id = ? AND weekday = ?",
                          (course_id, now.weekday()))
        best, best_gap = "", None
        for r in rows:
            start = r["time_slot"].split("-")[0].strip()
            try:
                hh, mm = (int(x) for x in start.split(":"))
            except ValueError:
                continue
            gap = abs((now.hour * 60 + now.minute) - (hh * 60 + mm))
            if best_gap is None or gap < best_gap:
                best, best_gap = r["time_slot"], gap
        return best

    def session_info(self, session_id: int) -> Dict[str, Any]:
        s = self._one("SELECT * FROM attendance_sessions WHERE session_id = ?", (session_id,))
        if not s:
            raise LearningError("That class session no longer exists.")
        now = self.now()
        s["is_open"] = parse_ts(s["opened_at"]) <= now <= parse_ts(s["closes_at"])  # type: ignore[operator]
        s["code"] = attendance_code(s["secret"], now) if s["is_open"] else ""
        s["qr"] = qr_payload(session_id, s["code"]) if s["is_open"] else ""
        s["seconds_left"] = seconds_left_in_window(now)
        counts = {r["status"]: r["n"] for r in self._rows(
            "SELECT status, COUNT(*) AS n FROM attendance_records WHERE session_id = ? GROUP BY status", (session_id,))}
        s["counts"] = counts
        return s

    def live_code(self, actor: Dict[str, Any], session_id: int) -> Dict[str, Any]:
        """Current code for the instructor's screen (secret stripped)."""
        s = self.session_info(session_id)
        self._require_manager(actor, s["course_id"])
        s.pop("secret", None)
        return s

    def close_check_in(self, actor: Dict[str, Any], session_id: int) -> None:
        s = self.session_info(session_id)
        self._require_manager(actor, s["course_id"])
        self._write("UPDATE attendance_sessions SET closes_at = ? WHERE session_id = ?",
                    (fmt_ts(self.now() - datetime.timedelta(seconds=1)), session_id))

    def check_in(self, actor: Dict[str, Any], code_or_qr: str) -> Dict[str, Any]:
        """Student check-in with the 6-digit code or the scanned QR text."""
        user = self.user(actor)
        text = str(code_or_qr or "").strip()
        session_ids: List[int] = []
        code = text
        m = re.match(rf"^{QR_PREFIX}:(\d+):(\d{{6}})$", text)
        if m:
            session_ids, code = [int(m.group(1))], m.group(2)
        elif re.fullmatch(r"\d{6}", text.replace(" ", "")):
            code = text.replace(" ", "")
            now = fmt_ts(self.now())
            session_ids = [r["session_id"] for r in self._rows(
                "SELECT s.session_id FROM attendance_sessions s JOIN registrations r ON r.course_id = s.course_id "
                "WHERE r.user_id = ? AND s.opened_at <= ? AND s.closes_at >= ?", (user["user_id"], now, now))]
        else:
            raise LearningError("Type the 6-digit code shown in class, or paste the QR text.")
        now_dt = self.now()
        for sid in session_ids:
            s = self._one("SELECT * FROM attendance_sessions WHERE session_id = ?", (sid,))
            if not s:
                continue
            if not (parse_ts(s["opened_at"]) <= now_dt <= parse_ts(s["closes_at"])):  # type: ignore[operator]
                if m:
                    raise LearningError("Check-in for this class is closed.")
                continue
            valid = {attendance_code(s["secret"], now_dt),
                     attendance_code(s["secret"], now_dt - datetime.timedelta(seconds=CODE_WINDOW_SECONDS))}
            if code not in valid:
                continue
            if self.course_role(actor, s["course_id"]) != "student":
                raise LearningPermissionError("You are not registered in this class.")
            late = now_dt > parse_ts(s["opened_at"]) + datetime.timedelta(minutes=LATE_AFTER_MINUTES)  # type: ignore[operator]
            status = "Late" if late else "Present"
            current = self._one("SELECT status FROM attendance_records WHERE session_id = ? AND student_id = ?",
                                (sid, user["user_id"]))
            if current and current["status"] in ("Present", "Late", "Excused"):
                status = current["status"]
            else:
                self._write("INSERT OR REPLACE INTO attendance_records (session_id, student_id, status, method, checked_at) "
                            "VALUES (?, ?, ?, ?, ?)", (sid, user["user_id"], status, "QR" if m else "Code", fmt_ts(now_dt)))
            course = self.course(s["course_id"])
            return {"session_id": sid, "status": status, "course": f"{course['course_code']} - {course['title']}"}
        raise LearningError("That code is wrong or has expired. Codes change every 30 seconds.")

    def set_attendance(self, actor: Dict[str, Any], session_id: int, student_id: int, status: str) -> None:
        s = self._one("SELECT course_id FROM attendance_sessions WHERE session_id = ?", (session_id,))
        if not s:
            raise LearningError("That class session no longer exists.")
        self._require_manager(actor, s["course_id"])
        if status not in ATTENDANCE_STATUSES:
            raise LearningError("Status must be Present, Late, Absent or Excused.")
        if student_id not in self._student_ids(s["course_id"]):
            raise LearningError("That student is not registered in this course.")
        self._write("INSERT OR REPLACE INTO attendance_records (session_id, student_id, status, method, checked_at) "
                    "VALUES (?, ?, ?, 'Manual', ?)", (session_id, student_id, status, fmt_ts(self.now())))

    def list_sessions(self, actor: Dict[str, Any], course_id: int) -> List[Dict[str, Any]]:
        self._require_manager(actor, course_id)
        rows = self._rows(
            "SELECT s.session_id, s.class_date, s.time_slot, s.opened_at, s.closes_at, "
            "SUM(CASE WHEN r.status = 'Present' THEN 1 ELSE 0 END) AS present, SUM(CASE WHEN r.status = 'Late' THEN 1 ELSE 0 END) AS late, "
            "SUM(CASE WHEN r.status = 'Absent' THEN 1 ELSE 0 END) AS absent, SUM(CASE WHEN r.status = 'Excused' THEN 1 ELSE 0 END) AS excused "
            "FROM attendance_sessions s LEFT JOIN attendance_records r ON r.session_id = s.session_id "
            "WHERE s.course_id = ? GROUP BY s.session_id ORDER BY s.class_date DESC, s.time_slot DESC", (course_id,))
        now = fmt_ts(self.now())
        for r in rows:
            r["is_open"] = r["opened_at"] <= now <= r["closes_at"]
        return rows

    def session_roster(self, actor: Dict[str, Any], session_id: int) -> List[Dict[str, Any]]:
        s = self._one("SELECT course_id FROM attendance_sessions WHERE session_id = ?", (session_id,))
        if not s:
            raise LearningError("That class session no longer exists.")
        self._require_manager(actor, s["course_id"])
        return self._rows(
            "SELECT u.user_id, u.username, u.full_name, COALESCE(a.status, 'Absent') AS status, "
            "COALESCE(a.method, '') AS method, a.checked_at FROM registrations r JOIN users u ON u.user_id = r.user_id "
            "LEFT JOIN attendance_records a ON a.session_id = ? AND a.student_id = r.user_id "
            "WHERE r.course_id = ? ORDER BY u.full_name", (session_id, s["course_id"]))

    def attendance_summary(self, course_id: int, student_id: int) -> Dict[str, Any]:
        """Counts and absence % for one student (Late counts as attended, Excused is left out)."""
        rows = self._rows(
            "SELECT s.class_date, s.time_slot, COALESCE(a.status, 'Absent') AS status, a.method, a.checked_at "
            "FROM attendance_sessions s LEFT JOIN attendance_records a ON a.session_id = s.session_id "
            "AND a.student_id = ? WHERE s.course_id = ? AND s.opened_at <= ? ORDER BY s.class_date, s.time_slot",
            (student_id, course_id, fmt_ts(self.now())))
        counts = {k: 0 for k in ATTENDANCE_STATUSES}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        held = len(rows) - counts["Excused"]
        pct = round(counts["Absent"] / held * 100, 1) if held else 0.0
        return {"records": rows, "counts": counts, "held": held, "absence_pct": pct,
                "standing": "Denied (DN)" if pct >= ABSENCE_DENIED else ("Warning" if pct >= ABSENCE_WARNING else "Good")}

    def attendance_by_student(self, course_id: int) -> Dict[int, Dict[str, Any]]:
        now = fmt_ts(self.now())
        out: Dict[int, Dict[str, Any]] = {}
        held_total = (self._one("SELECT COUNT(*) AS n FROM attendance_sessions WHERE course_id = ? AND opened_at <= ?",
                                (course_id, now)) or {"n": 0})["n"]
        rows = self._rows(
            "SELECT r.user_id, SUM(CASE WHEN a.status = 'Absent' THEN 1 ELSE 0 END) AS absent, SUM(CASE WHEN a.status = 'Excused' THEN 1 ELSE 0 END) AS excused, "
            "COUNT(a.session_id) AS recorded FROM registrations r LEFT JOIN attendance_records a "
            "ON a.student_id = r.user_id AND a.session_id IN (SELECT session_id FROM attendance_sessions "
            "WHERE course_id = ? AND opened_at <= ?) WHERE r.course_id = ? GROUP BY r.user_id", (course_id, now, course_id))
        for r in rows:
            absent = (r["absent"] or 0) + (held_total - (r["recorded"] or 0))
            held = held_total - (r["excused"] or 0)
            out[r["user_id"]] = {"absent": absent, "held": held,
                                 "absence_pct": round(absent / held * 100, 1) if held else 0.0}
        return out

    def my_attendance(self, actor: Dict[str, Any], course_id: int) -> Dict[str, Any]:
        user = self._require_student(actor, course_id)
        return self.attendance_summary(course_id, user["user_id"])

    # ---------------------------------------------------------------- to-do
    def todo(self, actor: Dict[str, Any], days: int = 14) -> List[Dict[str, Any]]:
        """What needs doing soon across all the user's courses (newest deadline first)."""
        user = self.user(actor)
        now = self.now()
        horizon = fmt_ts(now + datetime.timedelta(days=days))
        out: List[Dict[str, Any]] = []
        courses = {c["course_id"]: c for c in self.courses_for(actor)}
        if not courses:
            return out
        marks = ",".join("?" * len(courses))
        ids = list(courses)
        if user["role"] == STUDENT_ROLE or (user["role"] not in TEACHING_ROLES and user["role"] != ADMIN_ROLE):
            for a in self._rows(f"SELECT * FROM assignments WHERE published = 1 AND course_id IN ({marks}) "
                                "AND due_at <= ? ORDER BY due_at", ids + [horizon]):
                if self.assignment_state(a, now) == "closed":
                    continue
                sub = self._one("SELECT submitted_at FROM submissions WHERE assignment_id = ? AND student_id = ?",
                                (a["assignment_id"], user["user_id"]))
                if sub and sub["submitted_at"]:
                    continue
                c = courses[a["course_id"]]
                out.append({"when": a["due_at"], "course_id": a["course_id"], "course": c["course_code"],
                            "what": f"{a['category']}: {a['title']}", "kind": "assignment", "id": a["assignment_id"],
                            "note": "Overdue" if a["due_at"] < fmt_ts(now) else "Due"})
            for q in self._rows(f"SELECT * FROM quizzes WHERE published = 1 AND course_id IN ({marks}) "
                                "AND closes_at >= ? AND opens_at <= ? ORDER BY opens_at", ids + [fmt_ts(now), horizon]):
                if self._one("SELECT 1 AS x FROM quiz_attempts WHERE quiz_id = ? AND student_id = ? "
                             "AND submitted_at IS NOT NULL", (q["quiz_id"], user["user_id"])):
                    continue
                c = courses[q["course_id"]]
                state = self.quiz_state(q, now)
                out.append({"when": q["closes_at"] if state == "open" else q["opens_at"], "course_id": q["course_id"],
                            "course": c["course_code"], "what": f"{q['category']}: {q['title']}", "kind": "quiz",
                            "id": q["quiz_id"], "note": "Open now" if state == "open" else "Opens"})
        else:
            for r in self._rows(
                    f"SELECT a.assignment_id, a.course_id, a.title, a.category, COUNT(*) AS n, MIN(s.submitted_at) AS first "
                    f"FROM submissions s JOIN assignments a ON a.assignment_id = s.assignment_id "
                    f"WHERE a.course_id IN ({marks}) AND s.submitted_at IS NOT NULL AND s.score IS NULL "
                    f"GROUP BY a.assignment_id ORDER BY first", ids):
                out.append({"when": r["first"], "course_id": r["course_id"], "course": courses[r["course_id"]]["course_code"],
                            "what": f"Grade {r['n']} submission(s): {r['title']}", "kind": "assignment",
                            "id": r["assignment_id"], "note": "To grade"})
            for r in self._rows(
                    f"SELECT q.quiz_id, q.course_id, q.title, COUNT(*) AS n, MIN(a.submitted_at) AS first "
                    f"FROM quiz_attempts a JOIN quizzes q ON q.quiz_id = a.quiz_id WHERE q.course_id IN ({marks}) "
                    f"AND a.needs_review = 1 GROUP BY q.quiz_id ORDER BY first", ids):
                out.append({"when": r["first"], "course_id": r["course_id"], "course": courses[r["course_id"]]["course_code"],
                            "what": f"Mark {r['n']} attempt(s): {r['title']}", "kind": "quiz", "id": r["quiz_id"],
                            "note": "To mark"})
            for q in self._rows(f"SELECT * FROM quizzes WHERE course_id IN ({marks}) AND opens_at >= ? AND opens_at <= ? "
                                "ORDER BY opens_at", ids + [fmt_ts(now), horizon]):
                out.append({"when": q["opens_at"], "course_id": q["course_id"],
                            "course": courses[q["course_id"]]["course_code"],
                            "what": f"{q['category']}: {q['title']} opens", "kind": "quiz", "id": q["quiz_id"],
                            "note": "Scheduled"})
        out.sort(key=lambda r: r["when"] or "")
        return out

    def recent_announcements(self, actor: Dict[str, Any], limit: int = 8) -> List[Dict[str, Any]]:
        courses = {c["course_id"]: c for c in self.courses_for(actor)}
        if not courses:
            return []
        marks = ",".join("?" * len(courses))
        rows = self._rows(f"SELECT a.*, COALESCE(u.full_name, '') AS author FROM announcements a LEFT JOIN users u "
                          f"ON u.user_id = a.author_id WHERE a.course_id IN ({marks}) ORDER BY a.posted_at DESC LIMIT ?",
                          list(courses) + [limit])
        for r in rows:
            r["course"] = courses[r["course_id"]]["course_code"]
        return rows

    def course_overview(self, actor: Dict[str, Any], course_id: int) -> Dict[str, Any]:
        """Numbers for the course home tab."""
        role = self._require_member(actor, course_id)
        c = self.course(course_id)
        out: Dict[str, Any] = {"course": c, "role": role,
                               "students": len(self._student_ids(course_id)),
                               "content": (self._one("SELECT COUNT(*) AS n FROM course_content WHERE course_id = ?"
                                                     + ("" if role != "student" else " AND visible = 1"),
                                                     (course_id,)) or {"n": 0})["n"],
                               "threads": (self._one("SELECT COUNT(*) AS n FROM discussion_threads WHERE course_id = ?",
                                                     (course_id,)) or {"n": 0})["n"]}
        meetings = self._rows("SELECT m.weekday, m.time_slot, f.room_code FROM course_meetings m JOIN facilities f "
                              "ON f.facility_id = m.facility_id WHERE m.course_id = ? ORDER BY m.weekday", (course_id,))
        out["meetings"] = meetings
        if role == "student":
            grades = self.student_grades(actor, course_id)
            out["total"], out["letter"] = grades["total"], grades["letter"]
            out["absence_pct"] = grades["attendance"]["absence_pct"]
            out["standing"] = grades["attendance"]["standing"]
        else:
            book = self.gradebook(actor, course_id)
            out["average"] = book["average"]
            out["at_risk"] = sum(1 for s in book["students"]
                                 if (s["total"] is not None and s["total"] < 60) or s["absence_pct"] >= ABSENCE_DENIED)
        return out
