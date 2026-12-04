"""GUI tests for the Courses & Terms page and class cells on the timetable."""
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


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class TestCoursesPage(unittest.TestCase):
    def setUp(self):
        from app import gui
        from app.academics import AcademicService
        from app.accounts import AccountService
        from app.database import DEMO_PASSWORD, ResourceDatabase

        self.gui = gui
        self._old_settings = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.db = ResourceDatabase(":memory:")
        AcademicService(self.db).load_sample_courses()
        self.accounts = AccountService(self.db)
        self.admin = self.accounts.authenticate("halhashim", DEMO_PASSWORD)
        self.student = self.accounts.authenticate("salsafwan", DEMO_PASSWORD)
        self.root = new_window()

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _app(self, user):
        return self.gui.ResourceOptimizerApp(self.root, self.db, settings={}, accounts=self.accounts,
                                             user=user, on_sign_out=lambda: None)

    def test_courses_page_lists_both_terms(self):
        app = self._app(self.admin)
        app.show_page("courses")
        page = app.pages["courses"]
        self.root.update_idletasks()
        self.assertEqual(len(page.term_buttons), 2)
        first = len(page.tree.get_children())
        self.assertGreater(first, 20)
        self.assertEqual(len(page.week.get_children()), len(app.time_slots()))
        other = [tid for tid in page.term_buttons if tid != page.term_id][0]
        page.set_term(other)
        self.assertGreater(len(page.tree.get_children()), 20)
        page.search_var.set("CSC 30")
        self.assertGreaterEqual(len(page.tree.get_children()), 1)
        self.assertTrue(page.admin_bar.winfo_manager(), "admins see the sync buttons")

    def test_student_sees_courses_without_admin_buttons(self):
        app = self._app(self.student)
        app.show_page("courses")
        self.assertEqual(app.current_page, "courses")
        self.assertFalse(app.pages["courses"].admin_bar.winfo_manager())

    def test_timetable_shows_classes(self):
        app = self._app(self.admin)
        term = app.academics.default_term()
        start = max(datetime.date.today(), datetime.date.fromisoformat(term["start_date"]))
        sunday = start + datetime.timedelta(days=(6 - start.weekday()) % 7)
        if sunday.isoformat() > term["end_date"]:
            self.skipTest("no Sunday left in the term")
        app.date_var.set(sunday.isoformat())
        app.show_page("timetable")
        page = app.pages["timetable"]
        self.assertTrue(page.classes)
        self.assertIn("Week", page.day_var.get())
        key, lesson = next(iter(page.classes.items()))
        page._select_class(lesson)
        self.assertIn(lesson["course_code"], page.detail_var.get())
        page.draw()


if __name__ == "__main__":
    unittest.main()
