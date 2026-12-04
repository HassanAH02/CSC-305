"""Teaching portal: sections, class lists, schedule, office hours, directory, and the GUI pages."""
import os
import sys
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.accounts import AccountService, AdminPermissionError, ValidationError  # noqa: E402
from app.database import ResourceDatabase  # noqa: E402
from app.teaching import TeachingService  # noqa: E402

try:
    from tests.tk_support import new_window, shared_root  # noqa: E402
except ImportError:  # pragma: no cover
    from tk_support import new_window, shared_root  # type: ignore  # noqa: E402

PW = "Harbor77x!"
_DB = None


def sample_db():
    global _DB
    if _DB is None:
        db = ResourceDatabase(":memory:", seed_demo=False)
        AccountService(db).create_initial_admin("boss", "Boss Admin", PW)
        db.seed_demo_data()
        _DB = db
    return _DB


class TeachingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sample_db()
        cls.svc = TeachingService(cls.db)
        cls.teacher = next(t for t in cls.svc.teachers() if cls.svc.sections(t["user_id"]))
        cls.admin = dict(cls.db.conn.execute("SELECT * FROM users WHERE username = 'boss'").fetchone())

    def setUp(self):
        self.db.conn.execute("SAVEPOINT t")

    def tearDown(self):
        self.db.conn.execute("ROLLBACK TO t")
        self.db.conn.execute("RELEASE t")

    def test_sample_faculty_have_profiles_and_sections(self):
        t = self.teacher
        self.assertTrue(t["email"].endswith("@iau.edu.sa"))
        self.assertTrue(t["title"])
        secs = self.svc.sections(t["user_id"])
        self.assertTrue(all(s["meetings"] for s in secs))
        self.assertEqual(len(self.svc.office_hours(t["user_id"])), 2)
        s = self.svc.summary(t["user_id"])
        self.assertEqual(s["sections"], len(secs))
        self.assertGreater(s["teaching_hours"], 0)

    def test_class_list_permissions(self):
        sec = self.svc.sections(self.teacher["user_id"])[0]
        students = self.svc.class_list(self.teacher, sec["course_id"])
        self.assertEqual(len(students), sec["registered"])
        self.assertTrue(all(st["university_id"] for st in students))
        self.svc.class_list(self.admin, sec["course_id"])
        other = next(t for t in self.svc.teachers() if t["user_id"] != self.teacher["user_id"]
                     and not self.svc.teaches(t["user_id"], sec["course_id"]))
        with self.assertRaises(AdminPermissionError):
            self.svc.class_list(other, sec["course_id"])
        student = self.db.conn.execute("SELECT user_id FROM users WHERE role = 'Student' LIMIT 1").fetchone()
        with self.assertRaises(AdminPermissionError):
            self.svc.class_list(dict(student), sec["course_id"])

    def test_schedule_and_next_class(self):
        items = self.svc.schedule(self.teacher["user_id"])
        kinds = {i["kind"] for i in items}
        self.assertIn("Office hours", kinds)
        self.assertGreater(len(kinds), 1)

    def test_office_hours_rules(self):
        tid = self.teacher["user_id"]
        meeting = self.svc.sections(tid)[0]["meetings"][0]
        start, end = [p.strip() for p in meeting["time_slot"].split("-")]
        with self.assertRaises(ValidationError):  # clashes with a class
            self.svc.add_office_hour(self.teacher, tid, meeting["weekday"], start, end, "Office 1")
        with self.assertRaises(ValidationError):
            self.svc.add_office_hour(self.teacher, tid, "Sunday", "11:00", "10:00", "Office 1")
        with self.assertRaises(ValidationError):
            self.svc.add_office_hour(self.teacher, tid, "Sunday", "7am", "8am", "Office 1")
        with self.assertRaises(ValidationError):
            self.svc.add_office_hour(self.teacher, tid, "Sunday", "19:00", "20:00", "", "In person")
        added = self.svc.add_office_hour(self.teacher, tid, "Saturday", "19:00", "20:00", "", "Online", "Teams")
        self.assertEqual(added["day"], "Saturday")
        with self.assertRaises(ValidationError):  # overlaps itself
            self.svc.add_office_hour(self.teacher, tid, 5, "19:30", "20:30", "", "Online")
        updated = self.svc.update_office_hour(self.teacher, added["office_hour_id"], "Saturday", "18:00", "19:00",
                                              "", "Online")
        self.assertEqual(updated["start_time"], "18:00")
        other = next(t for t in self.svc.teachers() if t["user_id"] != tid)
        with self.assertRaises(AdminPermissionError):
            self.svc.delete_office_hour(other, added["office_hour_id"])
        self.svc.delete_office_hour(self.admin, added["office_hour_id"])

    def test_assign_and_unassign(self):
        tid = self.teacher["user_id"]
        term = self.svc.term()
        free = next(c for c in self.svc.academics.list_courses(term["term_id"])
                    if not self.svc.teaches(tid, c["course_id"]) and not self.svc._teaching_clash(tid, c["course_id"]))
        with self.assertRaises(AdminPermissionError):
            self.svc.assign(self.teacher, free["course_id"], tid)
        self.svc.assign(self.admin, free["course_id"], tid)
        self.assertTrue(self.svc.teaches(tid, free["course_id"]))
        text = self.db.conn.execute("SELECT instructor FROM courses WHERE course_id = ?",
                                    (free["course_id"],)).fetchone()[0]
        self.assertIn(self.teacher["full_name"], text)
        self.svc.unassign(self.admin, free["course_id"], tid)
        self.assertFalse(self.svc.teaches(tid, free["course_id"]))
        self.svc.sync_instructors()  # the name was removed, so sync doesn't add it back
        self.assertFalse(self.svc.teaches(tid, free["course_id"]))

    def test_directory(self):
        everyone = self.svc.directory()
        self.assertTrue(any(r["office_hours"] for r in everyone))
        student = self.db.conn.execute(
            "SELECT r.user_id FROM registrations r GROUP BY r.user_id ORDER BY COUNT(*) DESC LIMIT 1").fetchone()
        mine = self.svc.directory(student_id=student["user_id"])
        self.assertTrue(0 < len(mine) < len(everyone))
        self.assertTrue(self.svc.directory(self.teacher["full_name"].split()[-1]))


@unittest.skipIf(shared_root() is None, "Tkinter display not available")
class TeachingGuiTests(unittest.TestCase):
    def setUp(self):
        from app.gui import ResourceOptimizerApp

        self.db = sample_db()
        self.accounts = AccountService(self.db)
        self.win = new_window()
        self.teacher_id = next(t["user_id"] for t in TeachingService(self.db).teachers()
                               if TeachingService(self.db).sections(t["user_id"]))
        self.app = ResourceOptimizerApp(self.win, self.db, settings={}, accounts=self.accounts)

    def tearDown(self):
        self.win.destroy()

    def _as(self, user_id):
        user = dict(self.db.conn.execute("SELECT user_id, username, full_name, role FROM users WHERE user_id = ?",
                                         (user_id,)).fetchone())
        self.app.set_current_user(user)
        return user

    def test_teacher_sees_my_teaching(self):
        self._as(self.teacher_id)
        self.assertTrue(self.app._nav_allowed("teaching"))
        self.app.show_page("teaching")
        page = self.app.pages["teaching"]
        self.assertEqual(page.heading.cget("text"), "My teaching")
        for tab in ("overview", "sections", "schedule", "office", "directory"):
            page.show_tab(tab)
        page.show_tab("sections")
        self.assertTrue(page.sec_tree.get_children())
        self.assertTrue(page.class_tree.get_children())

    def test_student_sees_directory_only(self):
        sid = self.db.conn.execute("SELECT user_id FROM registrations LIMIT 1").fetchone()[0]
        self._as(sid)
        self.app.show_page("teaching")
        page = self.app.pages["teaching"]
        self.assertEqual(page.tab, "directory")
        self.assertTrue(page.dir_tree.get_children())
        self.assertFalse(self.app._nav_allowed("accounts"))

    def test_admin_pages(self):
        admin = self.db.conn.execute("SELECT user_id FROM users WHERE username = 'boss'").fetchone()[0]
        self._as(admin)
        self.app.show_page("teaching")
        page = self.app.pages["teaching"]
        self.assertTrue(page.picker["values"])
        self.app.show_page("accounts")
        acc = self.app.pages["accounts"]
        for tab in ("signups", "offers", "settings"):
            acc.show_tab(tab)
        self.assertTrue(acc.offer_tree.get_children())  # the sample offer
        self.app.show_page("users")


if __name__ == "__main__":
    unittest.main()
