"""Tests for the learning back end: course pages, coursework, gradebook and attendance."""
import datetime
import os
import sys
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.database import ResourceDatabase  # noqa: E402
from app.learning import (  # noqa: E402
    LearningError, LearningPermissionError, LearningService, attendance_code, letter_for, qr_payload,
)
from app.learning_seed import make_pdf, seed_learning, upgrade_learning  # noqa: E402

NOW = datetime.datetime.combine(datetime.date.today(), datetime.time(10, 0))


def ts(days: int = 0, hhmm: str = "10:00") -> str:
    """A timestamp ``days`` from today at ``hhmm``."""
    return f"{(NOW.date() + datetime.timedelta(days=days)).isoformat()} {hhmm}"


def at(days: int, hour: int, minute: int = 0) -> datetime.datetime:
    return datetime.datetime.combine(NOW.date() + datetime.timedelta(days=days), datetime.time(hour, minute))


def _in_term() -> bool:
    """True when today is at least six weeks into a term (the sample data then has marks and attendance)."""
    from app.academics import AcademicService

    academics = AcademicService(ResourceDatabase(":memory:"))
    academics.ensure_terms()
    term = academics.term_for_date(datetime.date.today())
    return bool(term) and (datetime.date.today() - datetime.date.fromisoformat(term["start_date"])).days >= 42


IN_TERM = _in_term()


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def _campus():
    db = ResourceDatabase(":memory:", seed_demo=False)
    db.seed_demo_data()
    return db


class LearningTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = _campus()

    def setUp(self):
        self.clock = Clock(NOW)
        self.svc = LearningService(self.db, clock=self.clock)
        q = self.db.execute_readonly_sql
        self.teacher = q("SELECT * FROM users WHERE username = 'nalqahtani'")[0]
        from app.academics import AcademicService

        term = AcademicService(self.db).default_term()
        self.course = q("SELECT * FROM courses WHERE course_code = 'ARTI 303' AND term_id = ?", (term["term_id"],))[0]
        self.cid = self.course["course_id"]
        roster = self.svc.roster(self.teacher, self.cid)
        self.student, self.other = roster[0], roster[1]
        self.outsider = q("SELECT * FROM users WHERE role = 'Student' AND user_id NOT IN "
                          "(SELECT user_id FROM registrations WHERE course_id = ?) LIMIT 1", (self.cid,))[0]
        self.colleague = q("SELECT * FROM users WHERE username = 'falharbi'")[0]


class TestRolesAndContent(LearningTestBase):
    def test_roles(self):
        self.assertEqual(self.svc.course_role(self.teacher, self.cid), "instructor")
        self.assertEqual(self.svc.course_role(self.student, self.cid), "student")
        self.assertIsNone(self.svc.course_role(self.outsider, self.cid))
        self.assertIsNone(self.svc.course_role(self.colleague, self.cid))
        self.assertIn(self.cid, {c["course_id"] for c in self.svc.courses_for(self.teacher)})
        self.assertIn(self.cid, {c["course_id"] for c in self.svc.courses_for(self.student)})

    def test_admin_can_assign_staff(self):
        self.db.conn.execute("UPDATE users SET role = 'Administrator' WHERE username = 'registrar'")
        admin = self.db.execute_readonly_sql("SELECT * FROM users WHERE username = 'registrar'")[0]
        with self.assertRaises(LearningPermissionError):
            self.svc.assign_staff(self.teacher, self.cid, self.colleague["user_id"])
        self.svc.assign_staff(admin, self.cid, self.colleague["user_id"])
        self.assertEqual(self.svc.course_role(self.colleague, self.cid), "instructor")
        with self.assertRaises(LearningError):
            self.svc.assign_staff(admin, self.cid, self.student["user_id"])
        self.db.conn.execute("DELETE FROM course_staff")

    def test_content_files_and_hidden_items(self):
        fid = self.svc.store_file(self.teacher, "slides.pdf", b"%PDF-1.4 test")
        cid = self.svc.add_content(self.teacher, self.cid, "Extra slides", "File", 3, file_id=fid, visible=False)
        self.assertNotIn(cid, [c["content_id"] for c in self.svc.list_content(self.student, self.cid)])
        self.svc.set_content_visible(self.teacher, cid, True)
        self.assertIn(cid, [c["content_id"] for c in self.svc.list_content(self.student, self.cid)])
        self.assertEqual(self.svc.read_file(self.student, fid), ("slides.pdf", b"%PDF-1.4 test"))
        with self.assertRaises(LearningPermissionError):
            self.svc.read_file(self.outsider, fid)
        with self.assertRaises(LearningPermissionError):
            self.svc.add_content(self.student, self.cid, "Nope", "Note")
        with self.assertRaises(LearningError):
            self.svc.add_content(self.teacher, self.cid, "Bad link", "Link", url="ftp://x")

    def test_announcements_and_discussions(self):
        aid = self.svc.post_announcement(self.teacher, self.cid, "Room change", "We meet in LAB-A102.", pinned=True)
        self.assertEqual(self.svc.list_announcements(self.student, self.cid)[0]["announcement_id"], aid)
        with self.assertRaises(LearningPermissionError):
            self.svc.post_announcement(self.student, self.cid, "Hi", "x")
        tid = self.svc.start_thread(self.student, self.cid, "Question", "What about lab 2?")
        self.svc.reply(self.other, tid, "Same question here.")
        self.svc.moderate_thread(self.teacher, tid, locked=True)
        with self.assertRaises(LearningError):
            self.svc.reply(self.student, tid, "Hello?")
        self.svc.reply(self.teacher, tid, "Answered in class.")
        self.assertEqual(len(self.svc.thread(self.student, tid)["posts"]), 2)
        with self.assertRaises(LearningPermissionError):
            self.svc.thread(self.outsider, tid)


class TestAssignments(LearningTestBase):
    def test_submit_late_and_grade(self):
        a = self.svc.create_assignment(self.teacher, self.cid, "Mini project", ts(1, "23:59"), 40,
                                       late_days=2, late_penalty=10)
        with self.assertRaises(LearningError):
            self.svc.submit_assignment(self.student, a)  # nothing attached
        sub = self.svc.submit_assignment(self.student, a, text="Draft")
        self.assertEqual(sub["days_late"], 0)
        self.clock.now = at(2, 9)  # 1 day late
        sub = self.svc.submit_assignment(self.student, a, text="Final")
        self.assertEqual((sub["days_late"], sub["penalty"], sub["attempt"]), (1, 10.0, 2))
        with self.assertRaises(LearningPermissionError):
            self.svc.submit_assignment(self.outsider, a, text="x")
        with self.assertRaises(LearningPermissionError):
            self.svc.grade_submission(self.student, a, self.student["user_id"], 40)
        with self.assertRaises(LearningError):
            self.svc.grade_submission(self.teacher, a, self.student["user_id"], 41)
        self.svc.grade_submission(self.teacher, a, self.student["user_id"], 30, "Good")
        row = [r for r in self.svc.submissions(self.teacher, a) if r["student_id"] == self.student["user_id"]][0]
        self.assertEqual((row["status"], row["final"]), ("Graded", 27.0))
        with self.assertRaises(LearningError):
            self.svc.submit_assignment(self.student, a, text="again")  # already graded
        self.clock.now = at(5, 9)  # past the late window
        with self.assertRaises(LearningError):
            self.svc.submit_assignment(self.other, a, text="too late")
        statuses = {r["student_id"]: r["status"] for r in self.svc.submissions(self.teacher, a)}
        self.assertEqual(statuses[self.other["user_id"]], "Missing")

    def test_student_files_are_private(self):
        a = self.svc.create_assignment(self.teacher, self.cid, "Essay", ts(14, "23:59"), 10)
        fid = self.svc.store_file(self.student, "essay.pdf", b"mine")
        self.svc.submit_assignment(self.student, a, file_id=fid)
        self.assertEqual(self.svc.read_file(self.teacher, fid)[1], b"mine")
        with self.assertRaises(LearningPermissionError):
            self.svc.read_file(self.other, fid)


class TestQuizzes(LearningTestBase):
    def _quiz(self, **kw):
        qid = self.svc.create_quiz(self.teacher, self.cid, kw.get("title", "Pop quiz"), ts(0, "08:00"),
                                   ts(0, "18:00"), kw.get("limit", 15))
        q1 = self.svc.add_question(self.teacher, qid, "MCQ", "2 + 2 = ?", ["3", "4", "5"], "4", 2)
        q2 = self.svc.add_question(self.teacher, qid, "TF", "Python is compiled to bytecode.", None, "true", 1)
        q3 = self.svc.add_question(self.teacher, qid, "Short", "Explain overfitting.", None, "", 2)
        return qid, q1, q2, q3

    def test_take_quiz_auto_and_manual_marking(self):
        qid, q1, q2, q3 = self._quiz()
        attempt = self.svc.start_attempt(self.student, qid)
        self.assertNotIn("answer", attempt["questions"][0])  # answers are never sent to students
        res = self.svc.submit_attempt(self.student, attempt["attempt_id"],
                                      {q1: "1", q2: "True", q3: "When a model memorises the training data."})
        self.assertEqual(res["auto_score"], 3.0)
        self.assertIsNone(res["score"])
        self.assertEqual(res["needs_review"], 1)
        with self.assertRaises(LearningError):
            self.svc.start_attempt(self.student, qid)  # one attempt only
        self.svc.mark_attempt(self.teacher, attempt["attempt_id"], 5, "Nice explanation")
        quiz = [q for q in self.svc.list_quizzes(self.student, self.cid) if q["quiz_id"] == qid][0]
        self.assertEqual((quiz["best"], quiz["status"]), (5.0, "Completed"))

    def test_quiz_window_and_time_limit(self):
        qid, q1, _q2, _q3 = self._quiz(limit=10)
        self.clock.now = at(0, 7)
        with self.assertRaises(LearningError):
            self.svc.start_attempt(self.student, qid)  # not open yet
        self.clock.now = at(0, 9)
        attempt = self.svc.start_attempt(self.other, qid)
        self.clock.now = at(0, 9, 30)  # 30 min on a 10 min quiz
        res = self.svc.submit_attempt(self.other, attempt["attempt_id"], {q1: "1"})
        self.assertEqual(res["auto_score"], 0.0)
        with self.assertRaises(LearningPermissionError):
            self.svc.start_attempt(self.outsider, qid)

    def test_question_validation(self):
        qid = self.svc.create_quiz(self.teacher, self.cid, "Q", ts(0, "08:00"), ts(0, "18:00"))
        with self.assertRaises(LearningError):
            self.svc.add_question(self.teacher, qid, "MCQ", "Pick", ["only one"], "0")
        with self.assertRaises(LearningError):
            self.svc.add_question(self.teacher, qid, "MCQ", "Pick", ["a", "b"], "c")
        with self.assertRaises(LearningError):
            self.svc.create_quiz(self.teacher, self.cid, "Bad", ts(1, "08:00"), ts(0, "08:00"))


class TestGradebookAndAttendance(LearningTestBase):
    def test_letters(self):
        self.assertEqual(letter_for(95)[0], "A+")
        self.assertEqual(letter_for(84.99)[0], "B")
        self.assertEqual(letter_for(59.9)[0], "F")
        self.assertEqual(letter_for(None)[0], "")

    def test_weights_and_totals(self):
        with self.assertRaises(LearningError):
            self.svc.set_weights(self.teacher, self.cid, {"Assignment": 50})
        with self.assertRaises(LearningPermissionError):
            self.svc.set_weights(self.student, self.cid, {"Assignment": 100})
        g = self.svc.student_grades(self.student, self.cid)
        if IN_TERM:
            self.assertIsNotNone(g["total"])
            self.assertTrue(0 <= g["total"] <= 100)
        with self.assertRaises(LearningPermissionError):
            self.svc.student_grades(self.student, self.cid, student_id=self.other["user_id"])
        book = self.svc.gradebook(self.teacher, self.cid)
        self.assertEqual(len(book["students"]), len(self.svc.roster(self.teacher, self.cid)))
        mine = [s for s in book["students"] if s["user_id"] == self.student["user_id"]][0]
        self.assertAlmostEqual(mine["total"], g["total"], places=2)
        with self.assertRaises(LearningPermissionError):
            self.svc.gradebook(self.student, self.cid)

    def test_qr_check_in(self):
        info = self.svc.open_check_in(self.teacher, self.cid, time_slot="10:00 - 12:00")
        self.assertTrue(info["is_open"])
        code = info["code"]
        self.assertEqual(len(code), 6)
        with self.assertRaises(LearningError):
            self.svc.check_in(self.student, "000000" if code != "000000" else "111111")
        res = self.svc.check_in(self.student, qr_payload(info["session_id"], code))
        self.assertEqual(res["status"], "Present")
        with self.assertRaises(LearningPermissionError):
            self.svc.check_in(self.outsider, qr_payload(info["session_id"], code))
        # 12 minutes later: a new code, and the student is late
        self.clock.now = NOW + datetime.timedelta(minutes=12)
        secret = self.db.conn.execute("SELECT secret FROM attendance_sessions WHERE session_id = ?",
                                      (info["session_id"],)).fetchone()[0]
        self.assertEqual(self.svc.check_in(self.other, attendance_code(secret, self.clock.now))["status"], "Late")
        # old code no longer works
        with self.assertRaises(LearningError):
            self.svc.check_in(self.other, code)
        self.svc.close_check_in(self.teacher, info["session_id"])
        with self.assertRaises(LearningError):
            self.svc.check_in(self.student, qr_payload(info["session_id"], attendance_code(secret, self.clock.now)))
        self.svc.set_attendance(self.teacher, info["session_id"], self.other["user_id"], "Excused")
        roster = {r["user_id"]: r["status"] for r in self.svc.session_roster(self.teacher, info["session_id"])}
        self.assertEqual((roster[self.student["user_id"]], roster[self.other["user_id"]]), ("Present", "Excused"))

    def test_absence_and_todo(self):
        summary = self.svc.my_attendance(self.student, self.cid)
        if IN_TERM:
            self.assertGreater(summary["held"], 10)
        self.assertIn(summary["standing"], ("Good", "Warning", "Denied (DN)"))
        todo = self.svc.todo(self.student)
        self.assertTrue(all(t["note"] in ("Due", "Overdue", "Open now", "Opens") for t in todo))
        if IN_TERM:
            self.assertTrue(any(t["kind"] in ("quiz", "assignment") for t in todo))


class TestSeed(unittest.TestCase):
    def test_seed_is_idempotent_and_realistic(self):
        db = _campus()
        counts = db.execute_readonly_sql("SELECT COUNT(*) AS n FROM course_content")[0]["n"]
        self.assertGreater(counts, 100)  # seeded by seed_demo_data
        self.assertEqual(seed_learning(db), {})
        self.assertEqual(upgrade_learning(db), {})
        q = db.execute_readonly_sql
        if not IN_TERM:
            return
        self.assertGreater(q("SELECT COUNT(*) AS n FROM submissions WHERE score IS NOT NULL")[0]["n"], 500)
        self.assertGreater(q("SELECT COUNT(*) AS n FROM attendance_records")[0]["n"], 1000)
        self.assertGreater(q("SELECT COUNT(*) AS n FROM quiz_attempts")[0]["n"], 500)

    def test_upgrade_adds_content_to_old_sample_install(self):
        db = ResourceDatabase(":memory:", seed_demo=False)
        with db._lock:
            db.conn.execute("SELECT 1")
        from app.academics import AcademicService
        from app.population import populate_campus

        db._seed_initial_data(force=True)
        AcademicService(db).load_sample_courses()
        populate_campus(db)
        self.assertGreater(upgrade_learning(db).get("courses", 0), 10)

    def test_pdf_is_valid(self):
        pdf = make_pdf("Title (1)", ["Line one", "Line two"])
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertIn(b"startxref", pdf)
        xref = int(pdf.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
        self.assertTrue(pdf[xref:].startswith(b"xref"))


if __name__ == "__main__":
    unittest.main()
