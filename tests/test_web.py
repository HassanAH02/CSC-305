"""Tests for the web version: sign-in, pages, bookings, planner, admin, security, notifications, Arabic."""
import datetime
import os
import re
import sys
import time
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")  # keep tests fast
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import flask  # noqa: F401
    HAVE_FLASK = True
except ImportError:  # pragma: no cover - the web extra is optional
    HAVE_FLASK = False

from app import security  # noqa: E402
from app.accounts import AccountService  # noqa: E402
from app.database import ResourceDatabase  # noqa: E402
from app.notifications import Mailer, NotificationService  # noqa: E402

PASSWORD = "Str0ng!Pass#1"


def csrf_of(html: bytes) -> str:
    m = re.search(rb'name="csrf-token" content="([^"]+)"', html) or re.search(rb'name="csrf_token" value="([^"]+)"', html)
    return m.group(1).decode()


@unittest.skipUnless(HAVE_FLASK, "Flask not installed (pip install -e .[web])")
class WebTestCase(unittest.TestCase):
    """A sample campus with an admin, a student with registrations and a teacher."""

    @classmethod
    def setUpClass(cls):
        from app.web import create_app

        cls.db = ResourceDatabase(":memory:", seed_demo=False)
        cls.accounts = AccountService(cls.db)
        admin = cls.accounts.create_initial_admin("admin", "Admin Person", PASSWORD)
        cls.db.seed_demo_data()
        cls.admin = cls.accounts.authenticate("admin", PASSWORD)
        row = cls.db.conn.execute(
            "SELECT u.user_id, u.username FROM users u JOIN registrations r ON r.user_id = u.user_id "
            "WHERE u.role = 'Student' GROUP BY u.user_id, u.username ORDER BY u.user_id LIMIT 1").fetchone()
        cls.student_name = row["username"]
        cls.student_id = row["user_id"]
        cls.teacher_name = cls.db.conn.execute(
            "SELECT username FROM users WHERE role = 'Faculty' AND full_name LIKE 'Dr.%' ORDER BY user_id LIMIT 1"
        ).fetchone()["username"]
        for name in (cls.student_name, cls.teacher_name):
            uid = cls.db.conn.execute("SELECT user_id FROM users WHERE username = ?", (name,)).fetchone()["user_id"]
            cls.accounts.reset_password(cls.admin, uid, PASSWORD)
            cls.db.conn.execute("UPDATE users SET must_change_password = 0 WHERE user_id = ?", (uid,))
        cls.mailer = Mailer(host="", background=False)
        cls.app = create_app(db=cls.db, config={"TESTING": True}, mailer=cls.mailer)
        cls.svc = cls.app.extensions["suro"]
        del admin

    def client(self, username=None, password=PASSWORD):
        c = self.app.test_client()
        if username:
            r = c.get("/login")
            r = c.post("/login", data={"csrf_token": csrf_of(r.data), "username": username, "password": password})
            self.assertEqual(r.status_code, 302, r.data[:400])
        return c

    def post(self, c, url, data=None, follow=False):
        page = c.get("/", follow_redirects=True)
        token = csrf_of(page.data)
        return c.post(url, data=dict(data or {}, csrf_token=token), follow_redirects=follow)


class SignInTests(WebTestCase):
    def test_pages_need_sign_in(self):
        c = self.client()
        for url in ("/", "/bookings/", "/admin/users", "/security/"):
            r = c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login", r.headers["Location"])

    def test_wrong_password_and_csrf(self):
        c = self.client()
        r = c.get("/login")
        r = c.post("/login", data={"csrf_token": csrf_of(r.data), "username": "admin", "password": "nope"})
        self.assertIn(b"Incorrect username or password", r.data)
        r = c.post("/login", data={"username": "admin", "password": PASSWORD})
        self.assertEqual(r.status_code, 400)  # no CSRF token

    def test_sign_in_records_a_web_session_and_sign_out_ends_it(self):
        c = self.client("admin")
        r = c.get("/", headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Security Center", r.data)
        open_before = self.db.conn.execute("SELECT COUNT(*) FROM login_sessions WHERE ended_at IS NULL").fetchone()[0]
        self.post(c, "/logout")
        open_after = self.db.conn.execute("SELECT COUNT(*) FROM login_sessions WHERE ended_at IS NULL").fetchone()[0]
        self.assertEqual(open_after, open_before - 1)
        self.assertEqual(c.get("/").status_code, 302)

    def test_admin_can_sign_a_web_user_out(self):
        c = self.client(self.student_name)
        sid = self.db.conn.execute(
            "SELECT s.session_id FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
            "WHERE u.username = ? AND s.ended_at IS NULL ORDER BY s.session_id DESC", (self.student_name,)
        ).fetchone()[0]
        self.svc.security.revoke_session(self.admin, sid)
        r = c.get("/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("signed out", c.get("/login").data.decode().lower())

    def test_idle_timeout(self):
        c = self.client(self.student_name)
        with c.session_transaction() as s:
            s["active_at"] = time.time() - 3600
        r = c.get("/")
        self.assertEqual(r.status_code, 302)
        last = self.db.conn.execute(
            "SELECT end_reason FROM login_sessions s JOIN users u ON u.user_id = s.user_id WHERE u.username = ? "
            "ORDER BY session_id DESC LIMIT 1", (self.student_name,)).fetchone()[0]
        self.assertIn("Timed out", last)

    def test_ping_keeps_alive_and_reports_unread(self):
        c = self.client(self.student_name)
        token = csrf_of(c.get("/").data)
        r = c.post("/api/ping", json={"active": True}, headers={"X-CSRF-Token": token})
        self.assertFalse(r.get_json()["signed_out"])
        self.assertIn("unread", r.get_json())

    def test_two_step_sign_in(self):
        uid = self.accounts.create_user(self.admin, "twostep", "Two Step", "Faculty", PASSWORD, False)["user_id"]
        setup = self.accounts.begin_two_step_setup(uid)
        self.accounts.enable_two_step(uid, setup["secret"], security.totp_code(setup["secret"]), PASSWORD)
        c = self.client()
        r = c.get("/login")
        r = c.post("/login", data={"csrf_token": csrf_of(r.data), "username": "twostep", "password": PASSWORD})
        self.assertIn("/login/verify", r.headers["Location"])
        r = c.get("/login/verify")
        r = c.post("/login/verify", data={"csrf_token": csrf_of(r.data), "code": "000000"})
        self.assertIn(b"didn", r.data)
        r = c.post("/login/verify", data={"csrf_token": csrf_of(r.data), "code": security.totp_code(setup["secret"])})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c.get("/").status_code, 200)

    def test_forced_password_change(self):
        uid = self.accounts.create_user(self.admin, "newbie", "New Person", "Student", PASSWORD, True)["user_id"]
        c = self.client("newbie")
        r = c.get("/bookings/")
        self.assertIn("/account/password", r.headers["Location"])
        self.post(c, "/account/password", {"current": PASSWORD, "new": "An0ther!Pass#2", "confirm": "An0ther!Pass#2"})
        self.assertEqual(c.get("/bookings/").status_code, 200)
        self.assertFalse(self.accounts.get_user(uid)["must_change_password"])


class PageTests(WebTestCase):
    def test_every_page_renders_for_admin(self):
        c = self.client("admin")
        for url in ("/", "/bookings/", "/bookings/?vram=12&panel=IPS", "/bookings/timetable", "/bookings/all",
                    "/courses", "/search", "/search?q=Who+teaches+math%3F", "/map", "/map?floor=2",
                    "/map?room=LAB-A101", "/map?near=wc&stepfree=1", "/map?q=lab", "/admin/users",
                    "/admin/users?role=Faculty", "/admin/rooms", "/admin/rooms?edit=1", "/admin/slots",
                    "/admin/audit", "/security/", "/security/sessions", "/security/history", "/security/events",
                    "/security/alerts", "/security/policy", "/notifications", "/account", "/account/two-step"):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, f"{url}: {r.data[:300]}")

    def test_csv_exports(self):
        c = self.client("admin")
        for url in ("/bookings/all?format=csv", "/admin/audit?format=csv", "/security/history?format=csv",
                    "/security/events?format=csv", "/bookings/mine.csv"):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(r.mimetype, "text/csv")

    def test_roles_are_enforced(self):
        c = self.client(self.student_name)
        for url in ("/admin/users", "/admin/rooms", "/security/", "/bookings/all"):
            self.assertEqual(c.get(url).status_code, 403, url)
        page = c.get("/").data
        self.assertNotIn(b'href="/admin/users"', page)
        self.assertIn(b'href="/planner"', page)
        t = self.client(self.teacher_name)
        self.assertEqual(t.get("/planner").status_code, 403)
        self.assertEqual(t.get("/courses?mine=1").status_code, 200)

    def test_security_headers(self):
        r = self.client().get("/login")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])

    def test_arabic_is_right_to_left(self):
        c = self.client(self.student_name)
        c.get("/lang/ar")
        r = c.get("/")
        self.assertIn(b'dir="rtl"', r.data)
        self.assertIn("لوحة التحكم".encode(), r.data)
        self.assertEqual(self.svc.notifications.preferences(self.student_id)["language"], "ar")
        c.get("/lang/en")
        self.assertIn(b'dir="ltr"', c.get("/").data)

    def test_browser_language_picks_arabic_on_the_sign_in_page(self):
        r = self.client().get("/login", headers={"Accept-Language": "ar-SA,ar;q=0.9,en;q=0.5"})
        self.assertIn(b'dir="rtl"', r.data)


class BookingTests(WebTestCase):
    def test_book_cancel_and_notify(self):
        c = self.client(self.student_name)
        day = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
        room = self.db.conn.execute("SELECT facility_id, room_code FROM facilities WHERE is_active = 1 "
                                    "ORDER BY facility_id LIMIT 1").fetchone()
        slot = self.db.get_time_slots()[-1]
        # find a slot without a class that day
        for slot in self.db.get_time_slots():
            if (room["facility_id"], slot) not in self.svc.academics.classes_on(datetime.date.fromisoformat(day)):
                break
        before = self.svc.notifications.unread_count(self.student_id)
        r = self.post(c, "/bookings/new", {"facility_id": room["facility_id"], "date": day, "slot": slot,
                                           "purpose": "Web test"}, follow=True)
        self.assertIn(b"confirmed", r.data)
        self.assertEqual(self.svc.notifications.unread_count(self.student_id), before + 1)
        bid = self.db.conn.execute("SELECT booking_id FROM bookings WHERE purpose = 'Web test' AND status = 'Confirmed'"
                                   ).fetchone()[0]
        # second booking of the same slot is refused
        r = self.post(c, "/bookings/new", {"facility_id": room["facility_id"], "date": day, "slot": slot}, follow=True)
        self.assertIn(b"CONFLICT", r.data)
        # the admin cancels it and the student is told
        a = self.client("admin")
        self.post(a, f"/bookings/{bid}/cancel")
        notes = self.svc.notifications.list(self.student_id, 5)
        self.assertEqual(notes[0]["title"], "Your booking was cancelled")
        self.assertEqual(self.db.conn.execute("SELECT status FROM bookings WHERE booking_id = ?", (bid,)).fetchone()[0],
                         "Cancelled")

    def test_students_cannot_cancel_others_or_book_the_past(self):
        c = self.client(self.student_name)
        other = self.db.conn.execute("SELECT booking_id FROM bookings WHERE status = 'Confirmed' AND user_id != ? "
                                     "LIMIT 1", (self.student_id,)).fetchone()[0]
        r = self.post(c, f"/bookings/{other}/cancel", follow=True)
        self.assertIn(b"Permission Denied", r.data)
        r = self.post(c, "/bookings/new", {"facility_id": 1, "date": "2020-01-01", "slot": self.db.get_time_slots()[0]},
                      follow=True)
        self.assertIn(b"past", r.data)


class PlannerAndSearchTests(WebTestCase):
    def test_planner_tabs_and_drop(self):
        c = self.client(self.student_name)
        for tab in ("register", "plan", "passed", "ask"):
            self.assertEqual(c.get(f"/planner?tab={tab}").status_code, 200, tab)
        reg = self.svc.advisor.registrations({"user_id": self.student_id})[0]
        r = self.post(c, "/planner", {"action": "drop", "registration_id": reg["registration_id"]}, follow=True)
        self.assertIn(f"Dropped {reg['course_code']}".encode(), r.data)
        r = self.post(c, "/planner", {"action": "register", "code": reg["course_code"]}, follow=True)
        self.assertEqual(r.status_code, 200)
        r = self.post(c, "/planner", {"action": "ask", "question": "What can I take this term?"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"bubble ai", r.data)

    def test_ai_search_shows_rows_and_sql(self):
        c = self.client(self.student_name)
        r = c.get("/search?q=Labs+with+PyTorch")
        self.assertIn(b"LAB-A101", r.data)
        self.assertIn(b"SELECT", r.data)
        r = c.get("/search?q=drop+table+users")
        self.assertEqual(r.status_code, 200)


class AdminTests(WebTestCase):
    def test_create_change_role_reset_and_notify(self):
        a = self.client("admin")
        r = self.post(a, "/admin/users", {"action": "create", "full_name": "Dr. Web Teacher", "username": "drweb",
                                          "role": "Faculty", "email": "drweb@example.com"}, follow=True)
        self.assertIn(b"Temporary password", r.data)
        uid = self.db.conn.execute("SELECT user_id FROM users WHERE username = 'drweb'").fetchone()[0]
        self.assertEqual(self.svc.notifications.preferences(uid)["email"], "drweb@example.com")
        self.post(a, "/admin/users", {"action": "update", "user_id": uid, "full_name": "Dr. Web Teacher",
                                      "role": "Student", "is_active": "1"})
        self.assertEqual(self.accounts.get_user(uid)["role"], "Student")
        titles = [n["title"] for n in self.svc.notifications.list(uid)]
        self.assertIn("Your role changed", titles)
        self.assertTrue(any(m["to"] == "drweb@example.com" for m in self.mailer.outbox))
        r = self.post(a, "/admin/users", {"action": "reset", "user_id": uid}, follow=True)
        self.assertIn(b"Temporary password", r.data)

    def test_rooms_and_slots(self):
        a = self.client("admin")
        data = {"action": "create", "room_code": "LAB-Z999", "facility_name": "Web Lab", "facility_type": "Computer Lab",
                "building": "CCSIT Building A", "capacity": "20", "gpu_model": "RTX", "gpu_vram_gb": "8",
                "display_panel": "IPS", "ram_gb": "16", "installed_software": "Python"}
        r = self.post(a, "/admin/rooms", data, follow=True)
        self.assertIn(b"LAB-Z999", r.data)
        fid = self.db.conn.execute("SELECT facility_id FROM facilities WHERE room_code = 'LAB-Z999'").fetchone()[0]
        self.post(a, "/admin/rooms", {"action": "close", "facility_id": fid})
        self.assertEqual(self.db.conn.execute("SELECT is_active FROM facilities WHERE facility_id = ?", (fid,)
                                              ).fetchone()[0], 0)
        self.post(a, "/admin/rooms", {"action": "delete", "facility_id": fid})
        self.assertIsNone(self.db.conn.execute("SELECT 1 FROM facilities WHERE facility_id = ?", (fid,)).fetchone())
        r = self.post(a, "/admin/slots", {"action": "create", "start": "18:00", "end": "20:00"}, follow=True)
        self.assertIn(b"18:00 - 20:00", r.data)

    def test_security_policy_and_alerts(self):
        a = self.client("admin")
        values = dict(self.svc.security.policy())
        values["idle_timeout_minutes"] = "30"
        values.pop("require_symbol")
        self.post(a, "/security/policy", values)
        self.assertEqual(self.svc.security.policy()["idle_timeout_minutes"], 30)
        self.post(a, "/security/alerts", {"action": "all"})
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM security_alerts WHERE status = 'Open'"
                                              ).fetchone()[0], 0)


class NotificationServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.mailer = Mailer(host="", background=False)
        self.notes = NotificationService(self.db, self.mailer)
        self.uid = self.db.conn.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1").fetchone()[0]

    def test_inbox_and_read(self):
        self.notes.notify(self.uid, "Hello", "Body", "/x", "booking")
        self.notes.notify(self.uid, "Second")
        self.assertEqual(self.notes.unread_count(self.uid), 2)
        first = self.notes.list(self.uid)[-1]
        self.assertEqual(self.notes.mark_read(self.uid, [first["notification_id"]]), 1)
        self.assertEqual(self.notes.unread_count(self.uid), 1)
        self.notes.mark_read(self.uid)
        self.assertEqual(self.notes.unread_count(self.uid), 0)

    def test_email_only_when_turned_on(self):
        self.notes.notify(self.uid, "No mail")
        self.assertEqual(self.mailer.outbox, [])
        with self.assertRaises(ValueError):
            self.notes.set_preferences(self.uid, email="not-an-email")
        self.notes.set_preferences(self.uid, email="me@example.com", email_notifications=True)
        self.notes.notify(self.uid, "Mail me", "Text")
        self.assertEqual(self.mailer.outbox[-1]["to"], "me@example.com")
        self.assertFalse(self.mailer.configured)

    def test_security_alerts_reach_admins_once(self):
        admins = [r[0] for r in self.db.conn.execute("SELECT user_id FROM users WHERE role = 'Administrator'")]
        self.notes.sync_security_alerts()  # first run only remembers where it is
        from app.sessions import SecurityService

        SecurityService(self.db).raise_alert("TEST", "warning", "Something odd")
        self.assertEqual(self.notes.sync_security_alerts(), 1)
        self.assertEqual(self.notes.sync_security_alerts(), 0)
        self.assertEqual(self.notes.list(admins[0])[0]["category"], "security")


if __name__ == "__main__":
    unittest.main()
