"""Regression tests for the bugs fixed during the restructure."""
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import MYSQL_DDL_REFERENCE, TIME_SLOTS, HardwareAndMLEngine, NL2SQLEngine, ResourceDatabase  # noqa: E402
from app import __main__ as cli  # noqa: E402
from app.nl2sql import render_sql  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestDisplayCheck(unittest.TestCase):
    def test_windows_and_mac_do_not_need_display(self):
        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform), mock.patch.object(cli.sys, "platform", platform), \
                    mock.patch.dict(os.environ, {}, clear=True):
                self.assertTrue(cli.has_display())

    def test_linux_needs_x11_or_wayland(self):
        with mock.patch.object(cli.sys, "platform", "linux"):
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertFalse(cli.has_display())
            with mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
                self.assertTrue(cli.has_display())
            with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=True):
                self.assertTrue(cli.has_display())

    def test_headless_linux_does_not_silently_run_self_test(self):
        with mock.patch.object(cli, "has_display", return_value=False), mock.patch("sys.stderr"):
            self.assertEqual(cli.main([]), 2)

    def test_self_test_flag(self):
        with mock.patch("sys.stdout"):
            self.assertEqual(cli.main(["--self-test"]), 0)


class TestRepeatedCancel(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")

    def test_book_cancel_cycle_many_times_same_room_and_slot(self):
        for _ in range(5):
            ok, msg = self.db.create_booking(1, 5, "2031-05-05", TIME_SLOTS[0], "cycle")
            self.assertTrue(ok, msg)
            bid = self.db.execute_readonly_sql("SELECT MAX(booking_id) AS m FROM bookings")[0]["m"]
            ok, msg = self.db.cancel_booking(bid, 5, "Student")
            self.assertTrue(ok, msg)
        rows = self.db.execute_readonly_sql(
            "SELECT COUNT(*) AS c FROM bookings WHERE booking_date = ? AND status = 'Cancelled'", ("2031-05-05",))
        self.assertEqual(rows[0]["c"], 5)

    def test_mysql_unique_key_ignores_cancelled_rows(self):
        for text in (MYSQL_DDL_REFERENCE, (ROOT / "schema" / "schema_mysql.sql").read_text()):
            m = re.search(r"UNIQUE \(([^)]*)\)", text.split("CREATE TABLE IF NOT EXISTS bookings")[1])
            self.assertIsNotNone(m)
            cols = [c.strip() for c in m.group(1).split(",")]
            self.assertNotIn("status", cols, "Two cancelled rows for one slot would collide in MySQL")
            self.assertIn("active_flag", cols)

    def test_failed_cancel_leaves_no_open_transaction(self):
        self.db.create_booking(1, 5, "2031-06-06", TIME_SLOTS[1], "x")
        bid = self.db.execute_readonly_sql("SELECT MAX(booking_id) AS m FROM bookings")[0]["m"]
        self.assertFalse(self.db.cancel_booking(bid, 6, "Student")[0])
        self.assertFalse(self.db.conn.in_transaction)
        self.assertTrue(self.db.cancel_booking(bid, 5, "Student")[0])


class TestParameterizedSQL(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.nl = NL2SQLEngine(self.db)

    def test_translated_sql_has_no_pasted_values(self):
        sql, params, _ = self.nl.translate_parameterized("available ips labs with 16gb vram for 20 students with pytorch")
        self.assertEqual(sql.count("?"), len(params))
        self.assertIn(16, params)
        self.assertIn(20, params)
        self.assertIn("%pytorch%", params)
        self.assertNotIn("pytorch", sql.lower())
        self.assertNotRegex(sql, r">=\s*\d")

    def test_vram_amount_is_not_read_as_capacity(self):
        _, params, explanation = self.nl.translate_parameterized("labs with at least 16GB VRAM")
        self.assertNotIn("Capacity", explanation)
        self.assertEqual(params, [16])

    def test_forecast_date_is_not_injectable(self):
        ml = HardwareAndMLEngine(self.db)
        evil = "2030-01-01' OR '1'='1"
        forecast = ml.forecast_peak_utilization(evil)
        self.assertTrue(all(f["active_bookings"] == 0 for f in forecast))

    def test_render_sql_quotes_strings(self):
        self.assertEqual(render_sql("a = ? AND b = ?", [3, "it's"]), "a = 3 AND b = 'it''s'")
        with self.assertRaises(ValueError):
            render_sql("a = ?", [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
