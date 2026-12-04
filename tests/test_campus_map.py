"""Tests for the campus floor plans, routing and the Campus Map page."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import campus_plan as cp  # noqa: E402  (pure Python, no Tkinter)

try:
    import tkinter as tk

    # One Tk interpreter for the whole module; each test uses its own Toplevel.
    # Creating many Tk() instances in one process intermittently fails on
    # Windows runners ("Can't find a usable init.tcl").
    _ROOT = tk.Tk()
    _ROOT.withdraw()
    HAVE_TK = True
except Exception:  # no tkinter module or no display
    HAVE_TK = False

SEED = [
    {"facility_id": i + 1, "room_code": c, "facility_name": c}
    for i, c in enumerate(["LAB-A101", "LAB-A102", "LAB-B201", "LAB-B204", "LAB-C105", "SR-D301", "SR-D302", "HW-E110"])
]


class TestCampusPlan(unittest.TestCase):
    def setUp(self):
        self.floors = cp.build_floors()

    def test_plan_01_three_detailed_floors(self):
        self.assertEqual(sorted(self.floors), [1, 2, 3])
        for n, fl in self.floors.items():
            self.assertGreater(len(fl.rooms), 40, n)
            kinds = {p.kind for p in fl.pois}
            self.assertTrue({"stairs", "elevator", "wc"} <= kinds, n)
        self.assertEqual(sum(r.kind == "restricted" for r in self.floors[3].rooms), 4)
        self.assertIn("entrance", {p.kind for p in self.floors[1].pois})

    def test_plan_02_room_ids_unique(self):
        ids = [r.rid for fl in self.floors.values() for r in fl.rooms]
        self.assertEqual(len(ids), len(set(ids)))

    def test_plan_03_places_seed_rooms_by_code(self):
        placed = {r.code: r for r in cp.place_facilities(self.floors, SEED)}
        self.assertEqual(set(placed), {f["room_code"] for f in SEED})
        self.assertEqual((placed["LAB-A101"].floor, placed["LAB-A101"].wing), (1, "nw"))
        # labs go to a Laboratories wing on their floor, so their map number starts with LA
        self.assertEqual((placed["LAB-B201"].floor, placed["LAB-B201"].wing), (2, "n"))
        for code in ("LAB-A101", "LAB-A102", "LAB-B201", "LAB-B204", "LAB-C105"):
            self.assertTrue(placed[code].number.startswith("LA" + code[5]), code)
        self.assertTrue(placed["SR-D301"].number.startswith("G3"))
        # floor 3 diagonal wings are restricted, so D3xx rooms go to the north wing
        self.assertEqual((placed["SR-D301"].floor, placed["SR-D301"].wing), (3, "n"))
        self.assertIsNone(cp.placement_for("ROOM-XYZ"))
        # placing again does not duplicate
        again = cp.place_facilities(self.floors, SEED)
        codes = [r.code for fl in self.floors.values() for r in fl.rooms if r.code]
        self.assertEqual(len(codes), len(again))

    def test_plan_04_route_upstairs(self):
        room = next(r for r in cp.place_facilities(self.floors, SEED) if r.code == "LAB-B201")
        route = cp.route_to_room(self.floors, room)
        self.assertEqual(set(route.paths), {1, 2})
        texts = " | ".join(s.text for s in route.steps)
        self.assertIn("stairs", texts)
        self.assertIn("Laboratories 4", texts)
        self.assertGreater(route.meters, 20)
        lift = cp.route_to_room(self.floors, room, step_free=True)
        self.assertIn("elevator", " ".join(s.text for s in lift.steps))

    def test_plan_05a_every_room_numbered(self):
        for n, fl in self.floors.items():
            numbers = [r.number for r in fl.rooms if r.kind in cp.NUMBERED_KINDS]
            self.assertTrue(all(numbers), n)
            self.assertEqual(len(numbers), len(set(numbers)), n)
            for room in fl.rooms:
                if room.number:
                    lab = cp.is_lab_wing(n, room.wing)
                    self.assertTrue(room.number.startswith(("LA" if lab else "G") + str(n)), room.number)
        self.assertTrue(any(r.number == "LA101" for r in self.floors[1].rooms))
        self.assertTrue(any(r.number == "G101" for r in self.floors[1].rooms))
        hit = cp.search(self.floors, "LA101")[0][1]
        self.assertEqual(hit.number, "LA101")

    def test_plan_05_nearest_and_search(self):
        for kind in ("wc", "prayer", "food", "cafe"):
            item, meters = cp.nearest(self.floors, kind)
            self.assertGreater(meters, 0, kind)
        cp.place_facilities(self.floors, SEED)
        hits = cp.search(self.floors, "a101")
        self.assertTrue(hits and isinstance(hits[0][1], cp.Room) and hits[0][1].code == "LAB-A101")
        wings = [d for d, item in cp.search(self.floors, "computer science")]
        self.assertTrue(any("Floor 2" in d for d in wings))
        self.assertEqual(cp.search(self.floors, "  "), [])


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class TestCampusMapPage(unittest.TestCase):
    def setUp(self):
        from app import campus_map, gui
        from app.database import ResourceDatabase

        self.gui, self.cm = gui, campus_map
        self._old_settings = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.root = tk.Toplevel(_ROOT)
        # Keep the window unmapped and never call update(): a mapped window plus
        # update() can block forever on macOS CI runners (Tk 8.6 / Python 3.10).
        self.root.withdraw()
        self.app = gui.ResourceOptimizerApp(self.root, ResourceDatabase(":memory:"), settings={})
        self.root.withdraw()
        self.app.show_page("map")
        self.root.update_idletasks()
        self.page = self.app.pages["map"]

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old_settings
        self.root.destroy()

    def test_map_01_floor_switcher(self):
        for n in (3, 2, 1):
            self.page.set_floor(n)
            self.assertEqual(self.page.canvas.floor, n)
            self.assertEqual(str(self.page.floor_buttons[n].cget("style")), "SegActive.TButton")
            self.assertTrue(self.page.canvas.find_withtag("room"))

    def test_map_02_select_room_shows_route_and_books(self):
        self.assertTrue(self.page.select_room_code("LAB-B201"))
        self.assertEqual(self.page.canvas.floor, 2)
        self.assertTrue(self.page.sel_title.get().startswith("LA2"))
        self.assertIn("LAB-B201", self.page.sel_sub.get())
        self.assertIsNotNone(self.page.canvas.route)
        self.assertGreater(len(self.page.dir_body.winfo_children()), 3)
        self.page.book_target()
        self.assertEqual(self.app.current_page, "timetable")

    def test_map_03_search_and_choose(self):
        self.page.set_query("C105")
        self.assertTrue(self.page._results)
        self.page._choose_result(0)
        self.assertTrue(self.page.sel_title.get().startswith("LA1"))
        self.assertIn("LAB-C105", self.page.sel_sub.get())
        self.assertEqual(self.page.query(), "")

    def test_map_04_click_room_on_canvas(self):
        canvas = self.page.canvas
        canvas.fit()
        room = next(r for r in self.page.floors[1].rooms if r.code == "LAB-A101")
        x, y = canvas.to_screen(room.center)
        self.assertEqual(canvas.item_at(x, y), "r:" + room.rid)
        self.page.select_id(room.rid)
        self.assertIs(self.page.target, room)

    def test_map_05_zoom_and_nearest(self):
        canvas = self.page.canvas
        canvas.fit()
        before = canvas.scale_
        canvas.zoom(2)
        self.assertGreater(canvas.scale_, before)
        self.page.recenter()
        self.assertAlmostEqual(canvas.scale_, before, places=3)
        self.page.go_nearest("wc")
        self.assertEqual(self.page.sel_title.get(), "Restroom")

    def test_map_06_web_map_copies_code(self):
        self.page.select_room_code("LAB-A101")
        with mock.patch.object(self.cm.webbrowser, "open", return_value=True) as wopen:
            self.page.open_target_on_web()
        wopen.assert_called_once_with(self.cm.DEFAULT_MAP_URL, new=2)
        self.assertEqual(self.root.clipboard_get(), "LAB-A101")

    def test_map_07_theme_toggle(self):
        self.app.toggle_theme()
        self.root.update_idletasks()
        self.assertEqual(self.page.canvas.cget("bg"), self.cm.MAP_COLOURS[self.app.palette["name"]]["bg"])
        self.app.toggle_theme()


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
