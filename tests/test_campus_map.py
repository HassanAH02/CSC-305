"""Tests for the Campus Map page. GUI tests are skipped without Tkinter or a display."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import tkinter as tk

    _root = tk.Tk()
    _root.destroy()
    HAVE_TK = True
except Exception:  # no tkinter module or no display
    HAVE_TK = False


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class TestCampusMap(unittest.TestCase):
    def setUp(self):
        from app import campus_map, gui
        from app.database import ResourceDatabase

        self.gui, self.cm = gui, campus_map
        self._old_settings = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = gui.ResourceOptimizerApp(self.root, ResourceDatabase(":memory:"), settings={})
        self.app.show_page("map")
        self.root.update_idletasks()
        self.page = self.app.pages["map"]

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        self.root.destroy()

    def test_map_01_page_registered_and_lists_rooms(self):
        self.assertEqual(self.app.current_page, "map")
        codes = [self.page.tree.item(i, "values")[0] for i in self.page.tree.get_children()]
        self.assertEqual(codes, [f["room_code"] for f in self.app.facilities()])
        self.page.search_var.set("HW-E110")
        self.assertEqual(len(self.page.tree.get_children()), 1)

    def test_map_02_find_room_opens_map_and_copies_code(self):
        first = self.page.tree.get_children()[0]
        self.page.tree.selection_set(first)
        code = self.page.tree.item(first, "values")[0]
        with mock.patch.object(self.cm.webbrowser, "open", return_value=True) as wopen:
            self.assertEqual(self.page.find_selected(), code)
        wopen.assert_called_once_with(self.cm.DEFAULT_MAP_URL, new=2)
        self.assertEqual(self.root.clipboard_get(), code)

    def test_map_03_select_wing_updates_details(self):
        self.page.canvas.select("labs3")
        self.assertEqual(self.page.wing_title.get(), "Laboratories 3")
        self.page.canvas.select(None)
        self.assertEqual(self.page.wing_title.get(), "CCSIT Building")

    def test_map_04_wing_hit_testing(self):
        canvas = self.page.canvas
        canvas.configure(width=600, height=500)
        canvas.update_idletasks()
        canvas.redraw()
        hits = set()
        for i in canvas.find_withtag("wing"):
            if canvas.type(i) == "polygon":
                xy = canvas.coords(i)
                hits.add(canvas._wing_at(sum(xy[0::2]) / 4, sum(xy[1::2]) / 4))
        self.assertEqual(hits, {w[0] for w in self.cm.WINGS})


class TestMapUrl(unittest.TestCase):
    def test_map_url_overrides(self):
        try:
            from app import campus_map
        except ImportError:
            self.skipTest("Tkinter not available")
        with mock.patch.dict(os.environ, {"SURO_MAP_URL": ""}):
            self.assertEqual(campus_map.map_url({}), campus_map.DEFAULT_MAP_URL)
            self.assertEqual(campus_map.map_url({"map_url": "https://example.test/m"}), "https://example.test/m")
        with mock.patch.dict(os.environ, {"SURO_MAP_URL": "https://env.test/map"}):
            self.assertEqual(campus_map.map_url({"map_url": "https://example.test/m"}), "https://env.test/map")


if __name__ == "__main__":
    unittest.main()
