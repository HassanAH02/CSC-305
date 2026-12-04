"""Tests for sign-in, roles and admin management of rooms, users and time slots."""
import os
import sqlite3
import sys
import tempfile
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")  # keep tests fast
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import security  # noqa: E402
from app.accounts import (  # noqa: E402
    AccountService, AdminPermissionError, AuthError, ValidationError, MAX_FAILED_ATTEMPTS,
)
from app.database import DEMO_PASSWORD, ResourceDatabase  # noqa: E402

ROOM = dict(
    room_code="lab-z9", facility_name="Test Lab", facility_type="Computer Lab", building="Building Z",
    capacity="20", gpu_model="RTX 4060", gpu_vram_gb="8", display_panel="IPS", ram_gb="16",
    installed_software="Python, Git",
)


class SecurityTests(unittest.TestCase):
    def test_hash_is_salted_and_verifies(self):
        h1, h2 = security.hash_password("Secret123"), security.hash_password("Secret123")
        self.assertNotEqual(h1, h2)
        self.assertTrue(h1.startswith("pbkdf2_sha256$"))
        self.assertNotIn("Secret123", h1)
        self.assertTrue(security.verify_password("Secret123", h1))
        self.assertFalse(security.verify_password("secret123", h1))

    def test_verify_rejects_garbage(self):
        for bad in (None, "", "plain", "md5$1$a$b", "pbkdf2_sha256$x$y$z"):
            self.assertFalse(security.verify_password("x", bad))

    def test_password_policy(self):
        self.assertIsNotNone(security.password_problems("short1"))
        self.assertIsNotNone(security.password_problems("lettersonly"))
        self.assertIsNotNone(security.password_problems("12345678"))
        self.assertIsNone(security.password_problems("GoodPass1"))


class Base(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.acc = AccountService(self.db)
        self.admin = self.acc.authenticate("halhashim", DEMO_PASSWORD)
        self.student = self.acc.authenticate("salsafwan", DEMO_PASSWORD)


class AuthTests(Base):
    def test_demo_passwords_are_hashed_and_must_change(self):
        rows = self.db.conn.execute("SELECT password_hash, must_change_password FROM users").fetchall()
        self.assertTrue(all(r["password_hash"].startswith("pbkdf2_sha256$") for r in rows))
        self.assertTrue(self.admin["must_change_password"])

    def test_wrong_password_and_unknown_user_same_message(self):
        with self.assertRaises(AuthError) as a:
            self.acc.authenticate("halhashim", "nope")
        with self.assertRaises(AuthError) as b:
            self.acc.authenticate("ghost", "nope")
        self.assertEqual(str(a.exception), str(b.exception))

    def test_username_is_case_insensitive(self):
        self.assertEqual(self.acc.authenticate("  HALHASHIM ", DEMO_PASSWORD)["user_id"], self.admin["user_id"])

    def test_lockout_after_repeated_failures(self):
        for _ in range(MAX_FAILED_ATTEMPTS):
            with self.assertRaises(AuthError):
                self.acc.authenticate("talsugair", "wrong-pass")
        with self.assertRaises(AuthError) as ctx:
            self.acc.authenticate("talsugair", DEMO_PASSWORD)
        self.assertIn("too many failed attempts", str(ctx.exception).lower())

    def test_disabled_user_cannot_sign_in(self):
        self.acc.update_user(self.admin, self.student["user_id"], is_active=False)
        with self.assertRaises(AuthError):
            self.acc.authenticate("salsafwan", DEMO_PASSWORD)

    def test_change_password(self):
        self.acc.change_password(self.student["user_id"], DEMO_PASSWORD, "NewPass99")
        user = self.acc.authenticate("salsafwan", "NewPass99")
        self.assertFalse(user["must_change_password"])
        with self.assertRaises(AuthError):
            self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        with self.assertRaises(ValidationError):
            self.acc.change_password(self.student["user_id"], "NewPass99", "weak")

    def test_logins_are_audited(self):
        events = {r["event_type"] for r in self.db.execute_readonly_sql("SELECT event_type FROM audit_logs")}
        self.assertIn("LOGIN", events)


class FirstRunTests(unittest.TestCase):
    def test_fresh_database_needs_setup_and_has_no_demo_data(self):
        db = ResourceDatabase(":memory:", seed_demo=False)
        acc = AccountService(db)
        self.assertTrue(acc.needs_setup())
        self.assertEqual(db.execute_readonly_sql("SELECT COUNT(*) AS c FROM facilities")[0]["c"], 0)
        self.assertEqual(len(db.get_time_slots()), 5)
        admin = acc.create_initial_admin("Owner", "Lab Owner", "Lantern2026")
        self.assertEqual(admin["role"], "Administrator")
        self.assertFalse(acc.needs_setup())
        with self.assertRaises(AdminPermissionError):
            acc.create_initial_admin("other", "Other", "Other2026")
        self.assertTrue(db.seed_demo_data())
        demo_admins = db.execute_readonly_sql(
            "SELECT COUNT(*) AS c FROM users WHERE role = 'Administrator' AND username != 'owner'")[0]["c"]
        self.assertEqual(demo_admins, 0, "sample accounts must not get admin rights on a real install")
        self.assertGreater(db.execute_readonly_sql("SELECT COUNT(*) AS c FROM bookings")[0]["c"], 0)

    def test_legacy_database_is_migrated(self):
        path = os.path.join(tempfile.mkdtemp(), "legacy.db")
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE users (user_id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL, role TEXT NOT NULL);
            CREATE TABLE facilities (facility_id INTEGER PRIMARY KEY AUTOINCREMENT, room_code TEXT NOT NULL UNIQUE,
                facility_name TEXT NOT NULL, facility_type TEXT NOT NULL, building TEXT NOT NULL,
                capacity INTEGER NOT NULL, gpu_model TEXT NOT NULL, gpu_vram_gb INTEGER NOT NULL,
                display_panel TEXT NOT NULL, ram_gb INTEGER NOT NULL, installed_software TEXT NOT NULL);
            INSERT INTO users (username, full_name, role) VALUES ('halhashim', 'Hassan', 'Administrator');
        """)
        conn.commit()
        conn.close()
        db = ResourceDatabase(path, seed_demo=False)
        acc = AccountService(db)
        self.assertTrue(acc.needs_setup(), "legacy users have no passwords, so setup must run")
        admin = acc.create_initial_admin("halhashim", "Hassan", "Claimed2026")
        self.assertEqual(admin["user_id"], 1)
        self.assertEqual(acc.authenticate("halhashim", "Claimed2026")["role"], "Administrator")


class UserAdminTests(Base):
    def test_non_admin_is_refused_everywhere(self):
        calls = [
            lambda: self.acc.list_users(self.student),
            lambda: self.acc.create_user(self.student, "newbie", "New", "Student", "Passw0rd!"),
            lambda: self.acc.update_user(self.student, self.student["user_id"], role="Administrator"),
            lambda: self.acc.reset_password(self.student, self.admin["user_id"], "Hijack123"),
            lambda: self.acc.create_room(self.student, ROOM),
            lambda: self.acc.create_time_slot(self.student, "18:00", "20:00"),
        ]
        for call in calls:
            with self.assertRaises(AdminPermissionError):
                call()

    def test_create_user_and_duplicate(self):
        user = self.acc.create_user(self.admin, "New.User", "New User", "Faculty", "Harbor77x")
        self.assertEqual(user["username"], "new.user")
        self.assertTrue(user["must_change_password"])
        self.assertEqual(self.acc.authenticate("new.user", "Harbor77x")["role"], "Faculty")
        with self.assertRaises(ValidationError):
            self.acc.create_user(self.admin, "new.user", "Dup", "Student", "Harbor77x")
        with self.assertRaises(ValidationError):
            self.acc.create_user(self.admin, "x", "Bad", "Student", "Harbor77x")
        with self.assertRaises(ValidationError):
            self.acc.create_user(self.admin, "badrole", "Bad", "Dean", "Harbor77x")

    def test_cannot_lock_out_yourself_or_last_admin(self):
        with self.assertRaises(ValidationError):
            self.acc.update_user(self.admin, self.admin["user_id"], role="Student")
        with self.assertRaises(ValidationError):
            self.acc.update_user(self.admin, self.admin["user_id"], is_active=False)
        other_admin = self.acc.authenticate("aalmaghshi", DEMO_PASSWORD)
        self.acc.update_user(self.admin, other_admin["user_id"], role="Faculty")  # one admin left: allowed for others
        users = {u["username"]: u for u in self.acc.list_users(self.admin)}
        self.assertEqual(users["aalmaghshi"]["role"], "Faculty")

    def test_demoted_admin_loses_rights_immediately(self):
        other_admin = self.acc.authenticate("aalmaghshi", DEMO_PASSWORD)
        self.acc.update_user(self.admin, other_admin["user_id"], role="Student")
        with self.assertRaises(AdminPermissionError):
            self.acc.list_users(other_admin)  # stale session dict still says Administrator

    def test_reset_password_forces_change(self):
        self.acc.reset_password(self.admin, self.student["user_id"], "TempPass1")
        user = self.acc.authenticate("salsafwan", "TempPass1")
        self.assertTrue(user["must_change_password"])


class RoomAdminTests(Base):
    def test_create_edit_room(self):
        room = self.acc.create_room(self.admin, ROOM)
        self.assertEqual(room["room_code"], "LAB-Z9")
        self.assertEqual(room["capacity"], 20)
        room = self.acc.update_room(self.admin, room["facility_id"], {**ROOM, "capacity": 30})
        self.assertEqual(room["capacity"], 30)
        with self.assertRaises(ValidationError):
            self.acc.create_room(self.admin, ROOM)  # duplicate code
        for bad in ({"capacity": "0"}, {"capacity": "many"}, {"facility_type": "Gym"}, {"room_code": "!"},
                    {"facility_name": " "}):
            with self.assertRaises(ValidationError):
                self.acc.create_room(self.admin, {**ROOM, "room_code": "LAB-NEW", **bad})

    def test_disabled_room_cannot_be_booked_and_is_hidden_from_search(self):
        room = self.acc.create_room(self.admin, ROOM)
        self.acc.set_room_active(self.admin, room["facility_id"], False)
        ok, msg = self.db.create_booking(room["facility_id"], self.student["user_id"], "2030-02-02", "08:00 - 10:00", "x")
        self.assertFalse(ok)
        self.assertIn("closed", msg)
        open_codes = {r["room_code"] for r in self.acc.list_rooms(include_inactive=False)}
        self.assertNotIn("LAB-Z9", open_codes)

    def test_delete_only_unbooked_rooms(self):
        room = self.acc.create_room(self.admin, ROOM)
        self.acc.delete_room(self.admin, room["facility_id"])
        with self.assertRaises(ValidationError):
            self.acc.delete_room(self.admin, 1)  # LAB-A101 has a seeded booking


class TimeSlotAdminTests(Base):
    def test_add_slot_and_book_it(self):
        self.acc.create_time_slot(self.admin, "18:00", "20:00")
        self.assertIn("18:00 - 20:00", self.db.get_time_slots())
        ok, _ = self.db.create_booking(1, self.student["user_id"], "2030-03-03", "18:00 - 20:00", "Evening")
        self.assertTrue(ok)

    def test_slot_validation(self):
        for start, end in (("8:00", "10:00"), ("10:00", "09:00"), ("25:00", "26:00"), ("09:00", "11:00")):
            with self.assertRaises(ValidationError):
                self.acc.create_time_slot(self.admin, start, end)  # last one overlaps 08-10 / 10-12

    def test_unknown_or_closed_slot_rejected_for_booking(self):
        ok, _ = self.db.create_booking(1, self.student["user_id"], "2030-03-03", "03:00 - 04:00", "x")
        self.assertFalse(ok)
        slot = next(s for s in self.acc.list_time_slots() if s["label"] == "16:00 - 18:00")
        self.acc.set_time_slot_active(self.admin, slot["slot_id"], False)
        self.assertNotIn("16:00 - 18:00", self.db.get_time_slots())
        ok, msg = self.db.create_booking(1, self.student["user_id"], "2030-03-03", "16:00 - 18:00", "x")
        self.assertFalse(ok)
        self.assertIn("not an open booking slot", msg)

    def test_used_slot_cannot_be_renamed_or_deleted(self):
        slot = next(s for s in self.acc.list_time_slots() if s["label"] == "08:00 - 10:00")  # has a seed booking
        with self.assertRaises(ValidationError):
            self.acc.update_time_slot(self.admin, slot["slot_id"], "07:30", "09:30")
        with self.assertRaises(ValidationError):
            self.acc.delete_time_slot(self.admin, slot["slot_id"])
        new = self.acc.create_time_slot(self.admin, "19:00", "20:00")
        new = self.acc.update_time_slot(self.admin, new["slot_id"], "19:00", "21:00")
        self.assertEqual(new["label"], "19:00 - 21:00")
        self.acc.delete_time_slot(self.admin, new["slot_id"])

    def test_cannot_close_every_slot(self):
        slots = self.acc.list_time_slots()
        for s in slots[:-1]:
            self.acc.set_time_slot_active(self.admin, s["slot_id"], False)
        with self.assertRaises(ValidationError):
            self.acc.set_time_slot_active(self.admin, slots[-1]["slot_id"], False)


if __name__ == "__main__":
    unittest.main()
