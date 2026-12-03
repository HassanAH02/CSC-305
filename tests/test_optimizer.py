"""Automated test suite (WBS 5.1) - Smart University Resource Optimizer, Group 5MA2 Team 6.

Uses only the standard library (unittest), so it runs with:
    python -m unittest discover -s tests -v
and also under pytest:
    pytest
"""
import datetime
import os
import sqlite3
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import (  # noqa: E402
    TIME_SLOTS, HardwareAndMLEngine, NL2SQLEngine, ResourceDatabase,
)

TODAY = datetime.date.today().isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.nl = NL2SQLEngine(self.db)
        self.ml = HardwareAndMLEngine(self.db)

    def last_booking_id(self):
        return self.db.execute_readonly_sql("SELECT MAX(booking_id) AS m FROM bookings")[0]["m"]


class TestDatabase(Base):
    def test_tc_db_01_schema_tables_exist(self):
        names = {r["name"] for r in self.db.execute_readonly_sql("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"users", "facilities", "bookings", "audit_logs"} <= names)

    def test_tc_db_02_seed_data_loaded(self):
        self.assertGreaterEqual(self.db.execute_readonly_sql("SELECT COUNT(*) AS c FROM users")[0]["c"], 7)
        self.assertGreaterEqual(self.db.execute_readonly_sql("SELECT COUNT(*) AS c FROM facilities")[0]["c"], 5)

    def test_tc_db_03_booking_success(self):
        ok, msg = self.db.create_booking(1, 5, "2030-01-01", TIME_SLOTS[0], "Study")
        self.assertTrue(ok)
        self.assertIn("confirmed", msg.lower())

    def test_tc_db_04_double_booking_blocked(self):
        self.assertTrue(self.db.create_booking(1, 5, "2030-01-01", TIME_SLOTS[1], "A")[0])
        ok, msg = self.db.create_booking(1, 6, "2030-01-01", TIME_SLOTS[1], "B")
        self.assertFalse(ok)
        self.assertIn("CONFLICT DETECTED", msg)

    def test_tc_db_05_same_slot_other_room_allowed(self):
        self.assertTrue(self.db.create_booking(1, 5, "2030-01-01", TIME_SLOTS[2], "A")[0])
        self.assertTrue(self.db.create_booking(2, 6, "2030-01-01", TIME_SLOTS[2], "B")[0])

    def test_tc_db_06_partial_unique_index_blocks_raw_insert(self):
        self.db.create_booking(1, 5, "2030-01-02", TIME_SLOTS[0], "A")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.conn.execute(
                "INSERT INTO bookings (facility_id,user_id,booking_date,time_slot,purpose,status) "
                "VALUES (1,6,'2030-01-02',?, 'raw','Confirmed')", (TIME_SLOTS[0],))

    def test_tc_db_07_rebook_after_cancel(self):
        self.db.create_booking(1, 5, "2030-01-03", TIME_SLOTS[3], "A")
        self.assertTrue(self.db.cancel_booking(self.last_booking_id(), 1, "Administrator")[0])
        self.assertTrue(self.db.create_booking(1, 6, "2030-01-03", TIME_SLOTS[3], "B")[0])

    def test_tc_db_08_concurrent_threads_single_winner(self):
        results = []

        def worker(uid):
            results.append(self.db.create_booking(3, uid, "2030-02-01", TIME_SLOTS[4], f"t{uid}")[0])

        threads = [threading.Thread(target=worker, args=(u,)) for u in range(1, 8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(True), 1)
        cnt = self.db.execute_readonly_sql(
            "SELECT COUNT(*) AS c FROM bookings WHERE facility_id=3 AND booking_date='2030-02-01' "
            "AND time_slot=? AND status='Confirmed'", (TIME_SLOTS[4],))[0]["c"]
        self.assertEqual(cnt, 1)

    def test_tc_db_09_insert_trigger_logs(self):
        before = self.db.execute_readonly_sql("SELECT COUNT(*) AS c FROM audit_logs")[0]["c"]
        self.db.create_booking(2, 5, "2030-03-01", TIME_SLOTS[0], "Audit me")
        rows = self.db.execute_readonly_sql("SELECT * FROM audit_logs ORDER BY log_id DESC")
        self.assertEqual(len(rows), before + 1)
        self.assertEqual(rows[0]["event_type"], "BOOKING_CREATED")

    def test_tc_db_10_cancel_trigger_logs(self):
        self.db.create_booking(2, 5, "2030-03-02", TIME_SLOTS[0], "x")
        self.db.cancel_booking(self.last_booking_id(), 5, "Student")
        rows = self.db.execute_readonly_sql("SELECT event_type FROM audit_logs ORDER BY log_id DESC")
        self.assertEqual(rows[0]["event_type"], "BOOKING_CANCELLED")


class TestRBAC(Base):
    def test_tc_rbac_01_student_cannot_cancel_others(self):
        self.db.create_booking(2, 5, "2030-04-01", TIME_SLOTS[0], "x")
        ok, msg = self.db.cancel_booking(self.last_booking_id(), 6, "Student")
        self.assertFalse(ok)
        self.assertIn("RBAC", msg)

    def test_tc_rbac_02_owner_can_cancel_own(self):
        self.db.create_booking(2, 5, "2030-04-02", TIME_SLOTS[0], "x")
        self.assertTrue(self.db.cancel_booking(self.last_booking_id(), 5, "Student")[0])

    def test_tc_rbac_03_admin_can_cancel_any(self):
        self.db.create_booking(2, 5, "2030-04-03", TIME_SLOTS[0], "x")
        self.assertTrue(self.db.cancel_booking(self.last_booking_id(), 1, "Administrator")[0])

    def test_tc_rbac_04_cancel_missing_or_twice(self):
        self.assertFalse(self.db.cancel_booking(99999, 1, "Administrator")[0])
        self.db.create_booking(2, 5, "2030-04-04", TIME_SLOTS[0], "x")
        bid = self.last_booking_id()
        self.db.cancel_booking(bid, 1, "Administrator")
        self.assertFalse(self.db.cancel_booking(bid, 1, "Administrator")[0])


class TestNL2SQL(Base):
    def test_tc_nl_01_vram_and_ips(self):
        _, _, rows = self.nl.query("Show me labs with at least 16GB VRAM and IPS displays")
        self.assertGreaterEqual(len(rows), 3)
        self.assertTrue(all(r["gpu_vram_gb"] >= 16 and r["display_panel"] == "IPS" for r in rows))

    def test_tc_nl_02_capacity(self):
        _, _, rows = self.nl.query("labs for 30 students")
        self.assertTrue(rows and all(r["capacity"] >= 30 for r in rows))

    def test_tc_nl_03_software_filter(self):
        _, _, rows = self.nl.query("which room has pytorch")
        self.assertTrue(rows and all("pytorch" in r["installed_software"].lower() for r in rows))

    def test_tc_nl_04_bookings_query(self):
        sql, _, rows = self.nl.query("show all current bookings")
        self.assertIn("JOIN", sql.upper())
        self.assertIsInstance(rows, list)

    def test_tc_nl_05_audit_query(self):
        _, _, rows = self.nl.query("show audit logs")
        self.assertTrue(rows)
        self.assertIn("event_type", rows[0])

    def test_tc_nl_06_vram_not_system_ram(self):
        sql, _, _ = self.nl.query("labs with 16GB VRAM")
        self.assertIn("gpu_vram_gb >= 16", sql)

    def test_tc_nl_07_destructive_prompts_blocked(self):
        for prompt in ["DROP TABLE bookings; --", "delete all bookings", "please update users",
                       "truncate the facilities table", "wipe the database"]:
            with self.subTest(prompt=prompt):
                with self.assertRaises(PermissionError):
                    self.nl.query(prompt)

    def test_tc_nl_08_sql_filter_blocks_mutation(self):
        for sql in ["DROP TABLE users", "DELETE FROM bookings", "UPDATE users SET role='Administrator'",
                    "SELECT 1; DROP TABLE users", "INSERT INTO users VALUES (1)", "PRAGMA table_info(users)"]:
            with self.subTest(sql=sql):
                with self.assertRaises(PermissionError):
                    self.db.execute_readonly_sql(sql)

    def test_tc_nl_09_study_room_type(self):
        _, _, rows = self.nl.query("quiet study room")
        self.assertTrue(all(r["facility_type"] == "Study Room" for r in rows))


class TestHardwareAndML(Base):
    def test_tc_hw_01_match_sorted_and_filtered(self):
        res = self.ml.match_hardware(min_vram_gb=12, preferred_panel="IPS", min_capacity=20, required_software="Python")
        self.assertGreaterEqual(len(res), 3)
        scores = [r["match_score"] for r in res]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(r["gpu_vram_gb"] >= 12 and r["display_panel"] == "IPS" and r["capacity"] >= 20 for r in res))

    def test_tc_hw_02_score_in_range(self):
        self.assertTrue(all(0 <= r["match_score"] <= 100 for r in self.ml.match_hardware(min_vram_gb=0)))

    def test_tc_hw_03_impossible_request_empty(self):
        self.assertEqual(self.ml.match_hardware(min_vram_gb=999), [])

    def test_tc_ml_01_forecast_covers_all_slots(self):
        f = self.ml.forecast_peak_utilization(TODAY)
        self.assertEqual([x["time_slot"] for x in f], TIME_SLOTS)
        self.assertTrue(all(0 <= x["predicted_utilization_pct"] <= 98 for x in f))

    def test_tc_ml_02_peak_is_late_morning(self):
        f = self.ml.forecast_peak_utilization("2030-01-02")
        peak = max(f, key=lambda x: x["predicted_utilization_pct"])
        self.assertEqual(peak["time_slot"], "10:00 - 12:00")

    def test_tc_ml_03_bad_date_does_not_crash(self):
        self.assertEqual(len(self.ml.forecast_peak_utilization("not-a-date")), len(TIME_SLOTS))


if __name__ == "__main__":
    unittest.main(verbosity=2)
