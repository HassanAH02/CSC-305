"""GUI tests for the My Courses page."""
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
class TestLearningPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.database import ResourceDatabase

        cls.db = ResourceDatabase(":memory:", seed_demo=False)
        cls.db.seed_demo_data()

    def setUp(self):
        from app import gui
        from app.accounts import AccountService

        self.gui = gui
        self._old_settings = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.accounts = AccountService(self.db)
        q = self.db.execute_readonly_sql
        self.teacher = q("SELECT * FROM users WHERE username = 'nalqahtani'")[0]
        self.student = q("SELECT u.* FROM users u JOIN registrations r ON r.user_id = u.user_id "
                         "WHERE u.role = 'Student' LIMIT 1")[0]
        self.root = new_window()

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        for w in list(self.root.master.winfo_children()):
            if isinstance(w, tk.Toplevel) and w is not self.root:
                w.destroy()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _app(self, user):
        app = self.gui.ResourceOptimizerApp(self.root, self.db, settings={}, accounts=self.accounts, user=user,
                                            on_sign_out=lambda: None)
        app.show_page("learning")
        self.root.update_idletasks()
        return app, app.pages["learning"]

    def test_student_sees_every_tab(self):
        _app, page = self._app(self.student)
        self.assertIsNotNone(page.course_id)
        self.assertEqual(page.role, "student")
        for key in ("announcements", "content", "discussions", "assignments", "quizzes", "grades", "attendance"):
            page.show_tab(key)
            self.root.update_idletasks()
        page.show_tab("content")
        self.assertGreater(len(page.content_tree.get_children()), 3)
        page.show_tab("grades")
        self.assertGreater(len(page.grade_tree.get_children()), 3)
        self.assertFalse(page.staff_bars[0].winfo_manager())

    def test_instructor_grade_centre_and_dialogs(self):
        from app import learning_gui as lg

        _app, page = self._app(self.teacher)
        self.assertEqual(page.role, "instructor")
        page.show_tab("grades")
        self.assertEqual(len(page.grade_tree.get_children()),
                         len(page.svc.roster(self.teacher, page.course_id)))
        page.show_tab("assignments")
        page.assign_tree.selection_set(page.assign_tree.get_children()[0])
        dlg = lg.GradeDialog(page, page._selected(page.assign_tree, "assignments"))
        self.assertGreater(len(dlg.tree.get_children()), 0)
        dlg.destroy()
        page.show_tab("attendance")
        before = len(page.att_tree.get_children())
        page.start_check_in()
        self.assertEqual(len(page.att_tree.get_children()), before + 1)
        page.show_tab("quizzes")
        page.quiz_tree.selection_set(page.quiz_tree.get_children()[0])
        lg.QuestionsDialog(page, page._selected(page.quiz_tree, "quizzes")).destroy()
        lg.AttemptsDialog(page, page._selected(page.quiz_tree, "quizzes")).destroy()
        # theme switch after dialogs are gone must not fail
        _app.toggle_theme()
        _app.toggle_theme()


if __name__ == "__main__":
    unittest.main()
