"""Smoke tests for the desktop GUI. Skipped when Tkinter or a display is unavailable."""
import datetime
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from tk_support import new_window, shared_root  # noqa: E402

HAVE_TK = shared_root() is not None


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class TestGui(unittest.TestCase):
    def setUp(self):
        from app import gui
        from app.database import ResourceDatabase

        self.gui = gui
        self._old_settings = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.root = new_window()
        self.db = ResourceDatabase(":memory:")
        self.app = gui.ResourceOptimizerApp(self.root, self.db, settings={})
        self.root.update_idletasks()

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        self.root.destroy()

    def test_gui_01_all_pages_render_in_both_themes(self):
        for _ in range(2):
            for key in list(self.app.pages):
                self.app.show_page(key)
                self.root.update_idletasks()
            self.app.toggle_theme()
        self.assertEqual(self.app.palette["name"], "light")

    def test_gui_02_audit_page_admin_only(self):
        student = next(u for u in self.app.users() if u["role"] == "Student")
        self.app.set_current_user(student)
        self.app.show_page("audit")
        self.assertEqual(self.app.current_page, "dashboard")
        admin = next(u for u in self.app.users() if u["role"] == "Administrator")
        self.app.set_current_user(admin)
        self.app.show_page("audit")
        self.assertEqual(self.app.current_page, "audit")

    def test_gui_03_timetable_reserve_updates_grid(self):
        page = self.app.pages["timetable"]
        self.app.show_page("timetable")
        slot = self.app.time_slots()[-1]
        page.slot_var.set(slot)
        page.reserve()
        fac_id = int(page.fac_var.get().split(":")[0])
        self.assertIn((fac_id, slot), page.cells)

    def test_gui_04_search_guardrail_does_not_crash(self):
        page = self.app.pages["search"]
        page.query_var.set("DROP TABLE bookings")
        page.run()
        self.assertEqual(page.count_var.get(), "No results")

    def test_gui_04b_search_explains_unknown_questions(self):
        page = self.app.pages["search"]
        page.query_var.set("what is the weather like")
        page.run()
        self.assertEqual(page.count_var.get(), "No results")
        self.assertIn("couldn't match", page.explain_var.get())
        self.assertTrue(page.tree.get_children())          # suggestions are listed
        page.query_var.set("Labs with PyTorch")
        page.run()
        self.assertNotEqual(page.count_var.get(), "No results")
        self.assertIn("Engine:", page.engine_var.get())

    def test_gui_05_bookings_filters(self):
        page = self.app.pages["bookings"]
        for name in page.FILTERS:
            page.set_filter(name)
        page.set_filter("Confirmed")
        self.assertEqual(len(page.tree.get_children()), 4)
        page.search_var.set("LAB-A101")
        self.assertEqual(len(page.tree.get_children()), 1)

    def test_gui_06_forecast_and_matcher(self):
        self.app.date_var.set(datetime.date.today().isoformat())
        self.app.pages["forecast"].refresh()
        self.assertEqual(len(self.app.pages["forecast"].tree.get_children()), len(self.app.time_slots()))
        self.app.pages["matcher"].refresh()
        self.assertGreaterEqual(len(self.app.pages["matcher"].tree.get_children()), 3)


if __name__ == "__main__":
    unittest.main()
