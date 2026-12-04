"""SQLite-to-PostgreSQL translation (no server needed) and an optional live PostgreSQL check.

The whole test suite also runs against PostgreSQL when ``SURO_TEST_POSTGRES``
points at a server, e.g. ``postgresql://postgres:pg@localhost/suro_test``.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.dbcompat import Translator, is_postgres_url, split_script  # noqa: E402


class TranslatorTests(unittest.TestCase):
    def setUp(self):
        self.t = Translator()
        self.t.serial_pk = {"bookings": "booking_id"}
        self.t.primary_keys = {"student_programs": ["user_id"], "completed_courses": ["user_id", "course_code"]}

    def sql(self, text, named=False):
        return self.t.translate(text, params=True, named=named)

    def test_placeholders_and_percent(self):
        out, _ = self.sql("SELECT * FROM t WHERE a = ? AND b LIKE '%x%' AND c = '?'")
        self.assertEqual(out, "SELECT * FROM t WHERE a = %s AND b ILIKE '%%x%%' AND c = '?'")
        out, _ = self.sql("INSERT INTO terms (code) VALUES (:code)", named=True)
        self.assertIn("%(code)s", out)

    def test_insert_or_ignore_and_replace(self):
        out, _ = self.sql("INSERT OR IGNORE INTO users (username) VALUES (?)")
        self.assertTrue(out.startswith("INSERT INTO users") and out.endswith("ON CONFLICT DO NOTHING"))
        out, _ = self.sql("INSERT OR REPLACE INTO completed_courses (user_id, course_code, grade) VALUES (?, ?, ?)")
        self.assertIn("ON CONFLICT (user_id, course_code) DO UPDATE SET grade = EXCLUDED.grade", out)

    def test_lastrowid_uses_returning(self):
        out, ret = self.sql("INSERT INTO bookings (facility_id) VALUES (?)")
        self.assertTrue(out.endswith("RETURNING booking_id"))
        self.assertEqual(ret, "booking_id")

    def test_functions(self):
        out, _ = self.sql("SELECT GROUP_CONCAT(DISTINCT c.title), GROUP_CONCAT(a || '-' || b, ', ') FROM c")
        self.assertIn("STRING_AGG(DISTINCT CAST(c.title AS TEXT), ',')", out)
        self.assertIn("STRING_AGG(CAST(a || '-' || b AS TEXT), ', ')", out)
        out, _ = self.sql("SELECT CAST(strftime('%H', occurred_at) AS INTEGER), julianday(x) - julianday(y) FROM e")
        self.assertIn("TO_CHAR(CAST(occurred_at AS TIMESTAMP), 'HH24')", out)
        self.assertIn("EXTRACT(EPOCH FROM CAST(x AS TIMESTAMP))", out)
        out, _ = self.sql("SELECT MAX(a, b), MAX(c) FROM t")
        self.assertIn("GREATEST(a, b)", out)
        self.assertIn("MAX(c)", out)

    def test_ddl_and_pragmas(self):
        out, _ = self.t.translate("CREATE TABLE x (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT DEFAULT "
                                  "(datetime('now', 'localtime')))", params=False)
        self.assertIn("SERIAL PRIMARY KEY", out)
        self.assertIn("LOCALTIMESTAMP", out)
        self.assertEqual(self.sql("PRAGMA foreign_keys = ON")[0], "")
        self.assertIn("information_schema.columns", self.sql("PRAGMA table_info(users)")[0])
        self.assertEqual(self.sql("BEGIN IMMEDIATE")[0], "BEGIN")

    def test_script_split_skips_sqlite_triggers_and_comments(self):
        parts = split_script("""
            -- a comment; with a semicolon and an apostrophe '
            CREATE TABLE a (x TEXT DEFAULT 'a;b');
            CREATE TRIGGER t AFTER INSERT ON a BEGIN INSERT INTO b VALUES (1); END;
            CREATE TABLE b (y INTEGER);""")
        self.assertEqual(len(parts), 2)
        self.assertIn("'a;b'", parts[0])

    def test_url_detection(self):
        self.assertTrue(is_postgres_url("postgresql://u:p@h/db"))
        self.assertFalse(is_postgres_url("/tmp/x.db"))
        self.assertFalse(is_postgres_url(":memory:"))


@unittest.skipUnless(os.environ.get("SURO_TEST_POSTGRES"), "set SURO_TEST_POSTGRES to a PostgreSQL URL")
class LivePostgresTests(unittest.TestCase):
    def test_booking_trigger_and_conflict(self):
        os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
        from app.database import ResourceDatabase

        db = ResourceDatabase(":memory:")
        self.assertTrue(db.is_postgres)
        ok, msg = db.create_booking(1, 3, "2031-01-05", "14:00 - 16:00", "pg test")
        self.assertTrue(ok, msg)
        ok2, msg2 = db.create_booking(1, 4, "2031-01-05", "14:00 - 16:00", "pg clash")
        self.assertFalse(ok2)
        self.assertIn("CONFLICT", msg2)
        logs = db.execute_readonly_sql("SELECT event_type FROM audit_logs WHERE details LIKE ?", ["%pg test%"])
        self.assertEqual(logs[0]["event_type"], "BOOKING_CREATED")


if __name__ == "__main__":
    unittest.main()
