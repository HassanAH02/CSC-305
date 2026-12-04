import datetime
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.database import ResourceDatabase  # noqa: E402
from app.llm_sql import ClaudeSQL, check_sql, parse_reply  # noqa: E402
from app.nl2sql import NL2SQLEngine, NotUnderstoodError  # noqa: E402
from app.population import is_populated, populate_campus, upgrade_sample_install  # noqa: E402

DAY = datetime.date(2026, 12, 6)   # a Sunday in the first term


def _campus() -> ResourceDatabase:
    db = ResourceDatabase(":memory:", seed_demo=False)
    db.seed_demo_data()
    return db


class TestPopulation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = _campus()

    def count(self, sql: str) -> int:
        return self.db.execute_readonly_sql(sql)[0]["n"]

    def test_students_in_all_four_programs(self):
        rows = self.db.execute_readonly_sql("SELECT program, COUNT(*) AS n FROM student_programs GROUP BY program")
        by_program = {r["program"]: r["n"] for r in rows}
        self.assertEqual(set(by_program), {"CS", "AI", "CIS", "CYS"})
        self.assertGreaterEqual(sum(by_program.values()), 150)

    def test_every_instructor_has_an_account(self):
        missing = self.count("SELECT COUNT(DISTINCT c.instructor) AS n FROM courses c "
                             "LEFT JOIN users u ON u.full_name = c.instructor WHERE u.user_id IS NULL")
        self.assertEqual(missing, 0)

    def test_registrations_transcripts_and_bookings(self):
        self.assertGreater(self.count("SELECT COUNT(*) AS n FROM registrations"), 500)
        self.assertGreater(self.count("SELECT COUNT(*) AS n FROM completed_courses"), 1000)
        self.assertGreater(self.count("SELECT COUNT(*) AS n FROM bookings WHERE status = 'Confirmed'"), 100)
        self.assertGreater(self.count("SELECT COUNT(*) AS n FROM bookings WHERE status = 'Cancelled'"), 0)

    def test_first_years_have_no_transcript(self):
        n = self.count("SELECT COUNT(*) AS n FROM completed_courses cc JOIN users u ON u.user_id = cc.user_id "
                       "WHERE u.username GLOB 's[0-9][0-9][1-4]1[0-9][0-9][0-9]'")
        self.assertEqual(n, 0)

    def test_no_student_has_two_classes_at_once(self):
        clashes = self.count("""
            SELECT COUNT(*) AS n FROM (
              SELECT r.user_id, r.term_id, m.weekday, m.time_slot, COUNT(*) AS k
              FROM registrations r JOIN course_meetings m ON m.course_id = r.course_id
              GROUP BY r.user_id, r.term_id, m.weekday, m.time_slot HAVING COUNT(*) > 1)""")
        self.assertEqual(clashes, 0)

    def test_no_new_admin_accounts(self):
        self.assertEqual(self.count("SELECT COUNT(*) AS n FROM users WHERE role = 'Administrator'"), 0)

    def test_populate_is_idempotent(self):
        before = self.count("SELECT COUNT(*) AS n FROM users")
        self.assertTrue(is_populated(self.db))
        self.assertEqual(populate_campus(self.db), {})
        self.assertEqual(self.count("SELECT COUNT(*) AS n FROM users"), before)

    def test_older_sample_install_is_upgraded(self):
        db = ResourceDatabase(":memory:")          # rooms + demo accounts only, like an old version
        self.assertFalse(is_populated(db))
        counts = upgrade_sample_install(db)
        self.assertGreater(counts["students"], 100)
        self.assertTrue(is_populated(db))

    def test_real_install_is_left_alone(self):
        db = ResourceDatabase(":memory:", seed_demo=False)
        self.assertEqual(upgrade_sample_install(db), {})
        self.assertFalse(is_populated(db))


class TestSmartSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = _campus()
        cls.nl = NL2SQLEngine(cls.db)
        cls.nl.today_override = DAY

    def ask(self, q):
        sql, explanation, rows = self.nl.query(q)
        return explanation, rows

    def test_who_in_math_lists_people_not_rooms(self):
        explanation, rows = self.ask("who in math")
        self.assertIn("mathematics", explanation)
        self.assertNotIn("room_code", rows[0])
        roles = {r["role"] for r in rows}
        self.assertEqual(roles, {"Instructor", "Student"})
        self.assertTrue(all(r["course"].startswith(("MATH", "STAT")) or "Math" in r["title"] for r in rows))

    def test_who_teaches(self):
        _, rows = self.ask("Who teaches math?")
        self.assertTrue(rows)
        self.assertTrue(all(r["instructor"].startswith(("Dr.", "Eng.")) for r in rows))

    def test_students_in_course_code(self):
        _, rows = self.ask("students in ARTI 303")
        self.assertTrue(rows)
        self.assertTrue(all(r["course"].startswith("ARTI 303") for r in rows))
        _, rows = self.ask("students in AI 303")          # "AI" is read as ARTI
        self.assertTrue(rows)

    def test_unknown_course_code(self):
        with self.assertRaises(NotUnderstoodError):
            self.nl.query("students in MATH 999")

    def test_counts_by_program(self):
        _, rows = self.ask("How many students are in each program?")
        self.assertEqual({r["program"] for r in rows}, {"CS", "AI", "CIS", "CYS"})

    def test_program_and_year(self):
        explanation, rows = self.ask("AI students year 2")
        self.assertIn("year 2", explanation)
        self.assertTrue(rows)
        self.assertTrue(all(r["program"] == "AI" for r in rows))

    def test_course_schedule(self):
        _, rows = self.ask("When does MATH 104 meet?")
        self.assertTrue(rows)
        self.assertIn("day", rows[0])

    def test_named_instructor(self):
        explanation, rows = self.ask("what does Omar Aldossary teach")
        self.assertIn("Omar Aldossary", explanation)
        self.assertTrue(rows)

    def test_falls_back_to_both_terms(self):
        explanation, rows = self.ask("who teaches databases")
        self.assertTrue(rows)
        self.assertIn("both terms", explanation)

    def test_my_classes(self):
        user = self.db.execute_readonly_sql("SELECT * FROM users WHERE username LIKE 's2512%' LIMIT 1")[0]
        self.nl.set_user(user)
        try:
            _, rows = self.ask("my classes")
        finally:
            self.nl.set_user(None)
        self.assertTrue(rows)

    def test_room_questions_still_work(self):
        _, rows = self.ask("Labs with at least 16GB VRAM and IPS displays")
        self.assertTrue(rows)
        self.assertTrue(all(r["gpu_vram_gb"] >= 16 for r in rows))
        _, rows = self.ask("Which rooms are free at 10:00?")
        self.assertIn("room_code", rows[0])

    def test_nonsense_is_not_answered_with_every_room(self):
        with self.assertRaises(NotUnderstoodError) as cm:
            self.nl.query("what is the weather like")
        self.assertTrue(cm.exception.suggestions)

    def test_destructive_still_blocked(self):
        with self.assertRaises(PermissionError):
            self.nl.query("delete all students")


class _FakeClient:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.reply)])


class TestClaudeEngine(unittest.TestCase):
    def setUp(self):
        self.db = _campus()

    def _engine(self, reply):
        fake = _FakeClient(reply)
        llm = ClaudeSQL(self.db, api_key="sk-ant-test", client_factory=lambda key: fake)
        return NL2SQLEngine(self.db, llm=llm), fake

    def test_claude_sql_is_used(self):
        nl, fake = self._engine('{"sql": "SELECT full_name FROM users WHERE role = \'Faculty\'", '
                                '"explanation": "All faculty."}')
        sql, explanation, rows = nl.query("list every lecturer")
        self.assertTrue(explanation.startswith("Claude:"))
        self.assertTrue(rows)
        self.assertEqual(fake.calls[0]["model"], "claude-opus-5-5")
        self.assertIn("CREATE TABLE", fake.calls[0]["messages"][0]["content"])

    def test_unsafe_claude_sql_falls_back(self):
        nl, _ = self._engine('{"sql": "DELETE FROM users", "explanation": "oops"}')
        sql, explanation, rows = nl.query("who teaches math")
        self.assertFalse(explanation.startswith("Claude:"))
        self.assertIn("Claude was unavailable", explanation)
        self.assertTrue(rows)

    def test_no_key_means_offline(self):
        llm = ClaudeSQL(self.db, api_key=None, client_factory=lambda key: None)
        old = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            self.assertFalse(llm.available())
            self.assertIn("offline", llm.status())
        finally:
            if old is not None:
                os.environ["ANTHROPIC_API_KEY"] = old

    def test_guards(self):
        self.assertEqual(parse_reply('```json\n{"sql": "SELECT 1;", "explanation": "x"}\n```'), ("SELECT 1", "x"))
        for bad in ("SELECT 1; DROP TABLE users", "UPDATE users SET role = 'x'", "SELECT password_hash FROM users"):
            with self.assertRaises(PermissionError):
                check_sql(bad)


if __name__ == "__main__":
    unittest.main()
