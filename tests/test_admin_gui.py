"""GUI tests for the sign-in screen and admin pages. Skipped without Tkinter or a display."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import tkinter as tk
    from tkinter import ttk

    # One Tk interpreter for the whole module; each test works in its own Toplevel.
    # Creating many Tk() instances in one process intermittently fails on Windows
    # runners ("invalid command name tcl_findLibrary").
    _ROOT = tk.Tk()
    _ROOT.withdraw()
    HAVE_TK = True
except Exception:  # no tkinter module or no display
    HAVE_TK = False


def _window():
    win = tk.Toplevel(_ROOT)
    win.withdraw()
    return win


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class TestSignInScreen(unittest.TestCase):
    def setUp(self):
        from app import admin_gui
        from app.accounts import AccountService
        from app.database import ResourceDatabase

        self.admin_gui = admin_gui
        self.db = ResourceDatabase(":memory:", seed_demo=False)
        self.accounts = AccountService(self.db)
        self.root = _window()
        self.screen = admin_gui.SignInScreen(self.root, self.db, self.accounts, admin_gui.ui.LIGHT)

    def tearDown(self):
        self.root.destroy()

    def _fill(self, *values):
        entries = [w for w in self.screen.card.winfo_children() if isinstance(w, ttk.Entry)]
        for entry, value in zip(entries, values):
            entry.delete(0, tk.END)
            entry.insert(0, value)
        self.screen._submit()

    def _error_text(self):
        labels = [w for w in self.screen.card.winfo_children()
                  if isinstance(w, ttk.Label) and str(w.cget("style")) == "CardDanger.TLabel"]
        return labels[0].cget("text") if labels else ""

    def test_setup_then_sign_in(self):
        self.screen.show_setup()
        self._fill("Owner", "owner", "Owner2026", "Different1")
        self.assertIn("match", self._error_text())
        self._fill("Owner", "owner", "Owner2026", "Owner2026")
        self.assertFalse(self.accounts.needs_setup())
        self.assertGreater(len(self.accounts.list_rooms()), 0, "sample data box is ticked by default")
        self._fill("owner", "bad-password")
        self.assertIn("Incorrect", self._error_text())
        self.assertFalse(self.screen.done.get())
        self._fill("owner", "Owner2026")
        self.assertTrue(self.screen.done.get())
        self.assertEqual(self.screen.user["role"], "Administrator")

    def test_forced_password_change(self):
        from app.database import DEMO_PASSWORD

        self.accounts.create_initial_admin("owner", "Owner", "Owner2026")
        self.db.seed_demo_data()
        self.screen.show_login()
        self._fill("salsafwan", DEMO_PASSWORD)
        self.assertFalse(self.screen.done.get())
        self._fill("NewPass2026", "NewPass2026")
        self.assertTrue(self.screen.done.get())
        self.assertFalse(self.screen.user["must_change_password"])


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class TestAdminPages(unittest.TestCase):
    def setUp(self):
        from app import gui
        from app.accounts import AccountService
        from app.database import DEMO_PASSWORD, ResourceDatabase

        self.gui = gui
        self._old_settings = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.db = ResourceDatabase(":memory:")
        self.accounts = AccountService(self.db)
        self.admin = self.accounts.authenticate("halhashim", DEMO_PASSWORD)
        self.student = self.accounts.authenticate("salsafwan", DEMO_PASSWORD)
        self.signed_out = False
        self.root = _window()

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _app(self, user):
        def sign_out():
            self.signed_out = True

        return self.gui.ResourceOptimizerApp(self.root, self.db, settings={}, accounts=self.accounts,
                                             user=user, on_sign_out=sign_out)

    def test_admin_sees_and_renders_admin_pages(self):
        app = self._app(self.admin)
        for key in ("rooms", "users", "slots", "audit"):
            app.show_page(key)
            self.root.update_idletasks()
            self.assertEqual(app.current_page, key)
        self.assertEqual(len(app.pages["users"].tree.get_children()), 7)
        self.assertEqual(len(app.pages["slots"].tree.get_children()), 5)

    def test_student_cannot_open_admin_pages(self):
        app = self._app(self.student)
        for key in ("rooms", "users", "slots", "audit"):
            app.show_page(key)
            self.assertEqual(app.current_page, "dashboard")
            self.assertFalse(app.nav_items[key]["row"].winfo_manager(), f"{key} must be hidden from the sidebar")
        self.assertFalse(hasattr(app, "user_combo") and app.user_combo.winfo_manager(),
                         "the demo profile picker must be hidden once signed in")

    def test_added_room_and_slot_reach_the_timetable(self):
        app = self._app(self.admin)
        page = app.pages["rooms"]
        page.accounts.create_room(self.admin, dict(
            room_code="LAB-F201", facility_name="Cloud Lab", facility_type="Computer Lab", building="F",
            capacity=24, gpu_model="RTX 4070", gpu_vram_gb=12, display_panel="IPS", ram_gb=32,
            installed_software="Docker"))
        self.accounts.create_time_slot(self.admin, "18:00", "20:00")
        page.changed("")
        self.assertIn("18:00 - 20:00", app.time_slots())
        self.assertIn("LAB-F201", [f["room_code"] for f in app.facilities()])
        closed = next(r for r in self.accounts.list_rooms() if r["room_code"] == "LAB-F201")
        self.accounts.set_room_active(self.admin, closed["facility_id"], False)
        self.assertNotIn("LAB-F201", [f["room_code"] for f in app.facilities()])

    def test_sign_out_button_calls_back(self):
        app = self._app(self.student)
        app.sign_out_btn.invoke()
        self.assertTrue(self.signed_out)


if __name__ == "__main__":
    unittest.main()
