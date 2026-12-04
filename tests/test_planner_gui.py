"""GUI tests for the Study Planner page."""
import io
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
class TestPlannerPage(unittest.TestCase):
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
        self.student = self.accounts.authenticate("salsafwan", DEMO_PASSWORD)
        # registration follows the student system's periods: keep add / drop open on the day the tests run
        import datetime

        from app.sis import SisService

        sis = SisService(self.db)
        today = datetime.date.today()
        for term in sis.academics.list_terms():
            sis._store_period(term["term_id"], "registration", today - datetime.timedelta(days=60),
                              today - datetime.timedelta(days=30))
            sis._store_period(term["term_id"], "add_drop", today - datetime.timedelta(days=1),
                              today + datetime.timedelta(days=30))
        self.root = new_window()
        self.app = gui.ResourceOptimizerApp(self.root, self.db, settings={}, accounts=self.accounts,
                                            user=self.student, on_sign_out=lambda: None)
        self.app.show_page("planner")
        self.page = self.app.pages["planner"]

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_page_shows_plan_and_courses(self):
        page = self.page
        self.assertEqual(self.app.current_page, "planner")
        self.assertGreater(len(page.opt_tree.get_children()), 10)
        terms = page.plan_tree.get_children()
        self.assertGreaterEqual(len(terms), 4)
        self.assertTrue(page.plan_tree.get_children(terms[0]))
        self.assertGreater(len(page.cat_tree.get_children()), 40)
        for view in ("plan", "catalog", "register"):
            page.set_view(view)
        self.app.toggle_theme()
        self.app.toggle_theme()

    def test_pick_and_auto_register(self):
        page = self.page
        page.pick_eligible()
        self.assertTrue(page.picked)
        page.register_picked()
        self.assertTrue(page.reg_tree.get_children())
        self.assertIn("Registered", page.answer_var.get())
        cells = [v for item in page.week_tree.get_children() for v in page.week_tree.item(item, "values")[1:] if v]
        self.assertTrue(cells)

    def test_advisor_chat(self):
        page = self.page
        page.ask_var.set("What do I need for machine learning?")
        page.ask()
        self.assertEqual(page.view, "catalog")
        self.assertIn("ARTI 308", page.course_title.get())
        page.ask_var.set("register my plan")
        page.ask()
        self.assertTrue(page.svc.registrations(page.user))

    def test_mark_passed_updates_status(self):
        page = self.page
        page.set_view("catalog")
        page._select_catalog("MATH 104")
        page.mark_passed(True)
        self.assertIn("MATH 104", page.svc.completed(page.user))
        self.assertIn("✓", page.tree_text.get("1.0", tk.END))

    def test_plan_csv(self):
        from app.planner_gui import write_plan_csv

        buf = io.StringIO()
        write_plan_csv(self.page.plan, buf)
        self.assertIn("MATH 104", buf.getvalue())

    def test_switch_program(self):
        from app.advisor import PROGRAMS

        page = self.page
        page.program_var.set(PROGRAMS["CYS"].label)
        page.change_program()
        self.assertEqual(page.svc.program(page.user).code, "CYS")
        page.set_view("catalog")
        codes = [page.cat_tree.item(i, "values")[0] for i in page.cat_tree.get_children()]
        self.assertIn("CYS 209", codes)
        self.assertIn("CYS 453", codes, "the elective list is shown")


if __name__ == "__main__":
    unittest.main()
