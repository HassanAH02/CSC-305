"""GUI tests for the Student Records page (student, instructor and registrar)."""
import datetime
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from tk_support import new_window, shared_root  # noqa: E402

HAVE_TK = shared_root() is not None
if HAVE_TK:
    import tkinter as tk

D = datetime.timedelta


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class TestStudentRecordsPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.database import ResourceDatabase

        cls.db = ResourceDatabase(":memory:", seed_demo=False)
        cls.db.seed_demo_data()

    def setUp(self):
        from app import gui
        from app.accounts import AccountService
        from app.sis import SisService

        self.gui = gui
        self._old_settings = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.accounts = AccountService(self.db)
        self.sis = SisService(self.db)
        self.root = new_window()
        self.app = None

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def user(self, username):
        return dict(self.db.conn.execute("SELECT user_id, username, full_name, role FROM users WHERE username = ?",
                                         (username,)).fetchone())

    def open_as(self, username):
        self.app = self.gui.ResourceOptimizerApp(self.root, self.db, settings={}, accounts=self.accounts,
                                                 user=self.user(username), on_sign_out=lambda: None)
        self.app.show_page("records")
        return self.app.pages["records"]

    def open_registration(self, term_id):
        today = datetime.date.today()
        self.sis._store_period(term_id, "registration", today - D(days=1), today + D(days=5))

    def test_student_views(self):
        student = self.db.conn.execute(
            "SELECT u.username FROM users u WHERE u.username LIKE 's25%' AND NOT EXISTS (SELECT 1 FROM sis_charges c "
            "WHERE c.user_id = u.user_id AND c.category = 'Fine') ORDER BY u.username LIMIT 1").fetchone()[0]
        page = self.open_as(student)
        self.assertEqual(page.role(), "student")
        self.assertEqual(page.views(), ["overview", "register", "transcript", "audit", "fees", "requests", "exams"])
        for view in page.views():
            page.set_view(view, user=True)
            self.assertEqual(page.view, view)
        page.set_view("transcript")
        self.assertGreaterEqual(len(page.tr_tree.get_children()), 2)
        page.set_view("audit")
        self.assertTrue(page.au_tree.get_children())
        self.assertGreater(float(page.au_bar["value"]), 0)

        # registration: add a course with seats, then drop it
        term = self.sis.academics.list_terms()[-1]
        self.open_registration(term["term_id"])
        page.term_id = term["term_id"]
        page.set_view("register")
        options = [r for r in self.sis.sections(term["term_id"]) if r["seats_left"] > 0]
        added = None
        for r in options:
            res = page.add_section(r["course_id"])
            if res and res["status"] == "registered":
                added = r
                break
        self.assertIsNotNone(added)
        mine = [r for r in self.sis.schedule(page.subject, term["term_id"]) if r["course_id"] == added["course_id"]]
        self.assertTrue(mine)
        self.assertTrue(page.my_tree.get_children())
        self.assertEqual(page.drop_registration(mine[0]["registration_id"])["status"], "dropped")

        # fees: pay part of the balance with the test card
        self.sis.add_charge(self.user("registrar"), page.subject["user_id"], "Fine", "Library fine", 30)
        page.set_view("fees")
        res = page.pay(10, "Mada card", "4111 1111 1111 1111", "12/39", "123")
        self.assertTrue(res["receipt"])
        self.assertTrue(page.fee_tree.get_children())

        # requests
        page.set_view("requests")
        rid = page.new_request("Official transcript", "For a scholarship application.")
        self.assertIn(rid, [r["request_id"] for r in page.request_rows.values()])
        self.app.toggle_theme()
        self.app.toggle_theme()

    def test_instructor_grades(self):
        term = self.sis.academics.default_term()
        name = self.db.conn.execute(
            "SELECT c.instructor FROM courses c WHERE c.term_id = ? AND c.instructor LIKE 'Dr. %' AND EXISTS "
            "(SELECT 1 FROM registrations r WHERE r.course_id = c.course_id) AND NOT EXISTS (SELECT 1 FROM sis_grades g"
            " WHERE g.course_id = c.course_id) ORDER BY c.course_id LIMIT 1", (term["term_id"],)).fetchone()[0]
        username = self.db.conn.execute("SELECT username FROM users WHERE full_name = ?", (name,)).fetchone()[0]
        page = self.open_as(username)
        self.assertEqual(page.role(), "teacher")
        self.assertEqual(page.views(), ["teaching", "inbox", "exams"])
        page.term_id = term["term_id"]
        page.set_view("teaching")
        items = page.tg_tree.get_children()
        self.assertTrue(items)
        target = next(i for i in items if page.teach_rows[i]["grade_status"] == "Not started")
        page.tg_tree.selection_set(target)
        page._fill_roster()
        students = page.ro_tree.get_children()
        self.assertTrue(students)
        page.ro_tree.selection_set(students[0])
        page.total_var.set("88")
        page.save_grade()
        roster = self.sis.roster(page.user, page.teach_rows[page.tg_tree.selection()[0]]["course_id"])
        self.assertIn("B+", [r["grade"] for r in roster])
        for view in ("inbox", "exams"):
            page.set_view(view)

    def test_registrar_tools(self):
        page = self.open_as("registrar")
        self.assertEqual(page.role(), "registrar")
        self.assertIn("periods", page.views())
        for view in page.views():
            page.set_view(view, user=True)
        page.set_view("periods")
        self.assertEqual(len(page.per_tree.get_children()), 5)
        page.set_view("teaching", user=True)
        before = sum(1 for r in page.teach_rows.values() if r["grade_status"] == "Published")
        page.publish_all()
        after = sum(1 for r in page.teach_rows.values() if r["grade_status"] == "Published")
        self.assertGreater(after, before)
        page.set_view("inbox")
        waiting = [r for r in page.inbox_rows.values() if r["status"] == "Submitted" and r["kind"] in
                   ("Official transcript", "Credit overload", "Absence excuse", "Make-up exam", "Exam conflict")]
        self.assertTrue(waiting)
        self.assertTrue(page.decide(waiting[0]["request_id"], True, "Done."))
        page.set_view("exams", user=True)
        page.generate_exams()
        self.assertTrue(page.ex_tree.get_children())
        student = self.sis.students()[5]
        page.select_student(student["user_id"])
        page.set_view("fees")
        self.assertTrue(page.bal_tree.get_children())
        page.set_view("transcript")
        self.assertEqual(page.subject["user_id"], student["user_id"])


if __name__ == "__main__":
    unittest.main()
