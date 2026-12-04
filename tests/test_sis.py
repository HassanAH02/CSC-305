"""Student information system: registration periods, seats and waitlists, transcript and GPA, degree audit,
fees, requests, final exams and grade publishing."""
import datetime
import os
import sys
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import sis as sis_mod  # noqa: E402
from app.academics import AcademicService  # noqa: E402
from app.advisor import AdvisorService  # noqa: E402
from app.database import ResourceDatabase  # noqa: E402
from app.sis import (  # noqa: E402
    SisError, SisPermissionError, SisService, letter_for, luhn_ok, register_grade_source, standing_for,
)

D = datetime.timedelta
VISA = "4111 1111 1111 1111"


class SisCase(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.academics = AcademicService(self.db)
        self.academics.load_sample_courses()
        self.sis = SisService(self.db, self.academics)
        self.term = self.academics.list_terms()[0]
        self.start = datetime.date.fromisoformat(self.term["start_date"])
        self.reg_day = self.start - D(days=10)          # registration is open
        self.add_drop_day = self.start + D(days=2)       # add / drop
        self.withdraw_day = self.start + D(days=30)      # course withdrawal
        self.late_day = datetime.date.fromisoformat(self.term["end_date"]) - D(days=2)
        self.admin = self.user("halhashim")
        self.student = self.new_user("s2611999", "Test Student", "Student", program="CS")

    # helpers
    def user(self, username):
        row = self.db.conn.execute("SELECT user_id, username, full_name, role FROM users WHERE username = ?",
                                   (username,)).fetchone()
        return dict(row)

    def new_user(self, username, name, role, program=None):
        self.db.conn.execute("INSERT INTO users (username, full_name, role, password_hash) VALUES (?, ?, ?, 'x')",
                             (username, name, role))
        u = self.user(username)
        if program:
            self.db.conn.execute("INSERT INTO student_programs (user_id, program) VALUES (?, ?)", (u["user_id"], program))
        return u

    def section(self, code, sec="01", term_id=None):
        return dict(self.db.conn.execute(
            "SELECT * FROM courses WHERE term_id = ? AND course_code = ? AND section = ?",
            (term_id or self.term["term_id"], code, sec)).fetchone())

    def codes(self, user, term_id=None):
        return sorted(r["course_code"] for r in self.sis.schedule(user, term_id or self.term["term_id"]))


class TestGradingRules(unittest.TestCase):
    def test_letters_and_standing(self):
        self.assertEqual(letter_for(95), "A+")
        self.assertEqual(letter_for(94.9), "A")
        self.assertEqual(letter_for(60), "D")
        self.assertEqual(letter_for(59.9), "F")
        with self.assertRaises(SisError):
            letter_for(101)
        self.assertEqual(standing_for(4.6), "Excellent")
        self.assertEqual(standing_for(3.8), "Very good")
        self.assertEqual(standing_for(2.0), "Pass")
        self.assertEqual(standing_for(1.99), "Academic warning")
        self.assertEqual(standing_for(None), "New student")

    def test_luhn(self):
        self.assertTrue(luhn_ok("4111111111111111"))
        self.assertFalse(luhn_ok("4111111111111112"))


class TestRegistration(SisCase):
    def test_periods_follow_the_term(self):
        tid = self.term["term_id"]
        self.assertEqual(self.sis.registration_window(tid, self.reg_day)[0], "registration")
        self.assertEqual(self.sis.registration_window(tid, self.add_drop_day)[0], "add_drop")
        self.assertEqual(self.sis.registration_window(tid, self.withdraw_day)[0], "withdrawal")
        self.assertEqual(self.sis.registration_window(tid, self.late_day)[0], "closed")
        self.assertEqual(self.sis.registration_window(tid, self.start - D(days=90))[0], "upcoming")
        # the registrar moves add / drop; students can't
        with self.assertRaises(SisPermissionError):
            self.sis.set_period(self.student, tid, "add_drop", self.late_day, self.late_day + D(days=1))
        self.sis.set_period(self.admin, tid, "add_drop", self.late_day, self.late_day + D(days=1))
        self.assertEqual(self.sis.registration_window(tid, self.late_day)[0], "add_drop")
        with self.assertRaises(SisError):
            self.sis.set_period(self.admin, tid, "add_drop", "2027-01-02", "2027-01-01")

    def test_register_checks_period_prerequisites_and_clashes(self):
        comp = self.section("COMP 108")
        with self.assertRaisesRegex(SisError, "closed"):
            self.sis.register(self.student, comp["course_id"], self.late_day)
        res = self.sis.register(self.student, comp["course_id"], self.reg_day)
        self.assertEqual(res["status"], "registered")
        self.assertEqual(self.codes(self.student), ["COMP 108"])
        with self.assertRaisesRegex(SisError, "already registered"):
            self.sis.register(self.student, self.section("COMP 108", "02")["course_id"], self.reg_day)
        with self.assertRaisesRegex(SisError, "needs"):
            self.sis.register(self.student, self.section("CSC 231")["course_id"], self.reg_day)
        # a section without prerequisites that meets at the same time as COMP 108-01
        from app.advisor import lookup

        comp_slots = set(next(r for r in self.sis.sections(self.term["term_id"])
                              if r["course_id"] == comp["course_id"])["meetings"])
        clash = next((r for r in self.sis.sections(self.term["term_id"])
                      if r["course_code"] != "COMP 108" and set(r["meetings"]) & comp_slots
                      and not (lookup(r["course_code"]) and lookup(r["course_code"]).prereqs)), None)
        if clash is not None:
            with self.assertRaisesRegex(SisError, "clashes"):
                self.sis.register(self.student, clash["course_id"], self.reg_day)

    def test_credit_limit(self):
        self.db.conn.execute("INSERT INTO sis_credit_overrides (user_id, term_id, max_credits) VALUES (?, ?, 3)",
                             (self.student["user_id"], self.term["term_id"]))
        self.sis.register(self.student, self.section("COMP 108")["course_id"], self.reg_day)
        with self.assertRaisesRegex(SisError, "limit"):
            self.sis.register(self.student, self.section("CIS 105")["course_id"], self.reg_day)

    def test_full_section_waitlist_and_promotion(self):
        sec = self.section("MATH 104")
        other = self.new_user("s2611998", "Second Student", "Student", program="CS")
        third = self.new_user("s2611997", "Third Student", "Student", program="AI")
        self.sis.set_seat_limit(self.admin, sec["course_id"], 1, self.reg_day)
        self.assertEqual(self.sis.register(self.student, sec["course_id"], self.reg_day)["status"], "registered")
        res = self.sis.register(other, sec["course_id"], self.reg_day)
        self.assertEqual(res["status"], "waitlisted")
        self.assertIn("number 1", res["message"])
        self.assertEqual(self.sis.register(third, sec["course_id"], self.reg_day)["status"], "waitlisted")
        self.assertEqual(self.sis.waitlist_position(third["user_id"], sec["course_id"]), 2)
        with self.assertRaisesRegex(SisError, "already on this waitlist"):
            self.sis.join_waitlist(other, sec["course_id"], self.reg_day)
        # the advisor sees the seat limit too
        secs = AdvisorService(self.db).sections(self.term["term_id"])["MATH 104"]
        self.assertEqual(next(s for s in secs if s["course_id"] == sec["course_id"])["seats_left"], 0)
        # dropping frees the seat: the first on the waitlist gets it and is told
        reg = self.sis.schedule(self.student, self.term["term_id"])[0]
        self.assertEqual(self.sis.drop(self.student, reg["registration_id"], self.reg_day)["status"], "dropped")
        self.assertEqual(self.codes(other), ["MATH 104"])
        self.assertIn("now registered", self.sis.notifications(other)[0]["message"])
        self.assertEqual(self.sis.waitlist_position(third["user_id"], sec["course_id"]), 1)
        # raising the limit promotes the next one
        self.assertEqual(self.sis.set_seat_limit(self.admin, sec["course_id"], 2, self.reg_day), ["Third Student"])
        self.assertEqual(self.sis.my_waitlists(third), [])

    def test_withdrawal_gives_w(self):
        sec = self.section("COMP 108")
        self.sis.register(self.student, sec["course_id"], self.reg_day)
        reg = self.sis.schedule(self.student, self.term["term_id"])[0]
        res = self.sis.drop(self.student, reg["registration_id"], self.withdraw_day)
        self.assertEqual(res["status"], "withdrawn")
        t = self.sis.transcript(self.student)
        course = t["terms"][-1]["courses"][0]
        self.assertEqual((course["course_code"], course["grade"]), ("COMP 108", "W"))
        self.assertIsNone(t["gpa"])
        # after the withdrawal deadline nothing can be dropped any more
        self.db.conn.execute("INSERT INTO registrations (user_id, course_id, term_id, course_code) "
                             "VALUES (?, ?, ?, 'CIS 105')", (self.student["user_id"], self.section("CIS 105")["course_id"],
                                                             self.term["term_id"]))
        reg = self.sis.schedule(self.student, self.term["term_id"])[0]
        with self.assertRaisesRegex(SisError, "withdrawal request"):
            self.sis.drop(self.student, reg["registration_id"], self.late_day)

    def test_study_planner_follows_the_rules(self):
        adv = AdvisorService(self.db, self.academics)
        adv.sis = self.sis
        # outside registration the planner registers nothing and says why
        self.sis._store_period(self.term["term_id"], "registration", "2000-01-01", "2000-01-02")
        self.sis._store_period(self.term["term_id"], "add_drop", "2000-01-03", "2000-01-04")
        self.sis._store_period(self.term["term_id"], "withdrawal", "2000-01-05", "2000-01-06")
        res = adv.auto_register(self.student, self.term["term_id"], ["COMP 108"])
        self.assertFalse(res.registered)
        self.assertIn("closed", res.skipped[0][1])
        today = datetime.date.today()
        self.sis._store_period(self.term["term_id"], "add_drop", today - D(days=1), today + D(days=1))
        res = adv.auto_register(self.student, self.term["term_id"], ["COMP 108", "MATH 104"])
        self.assertEqual(len(res.registered), 2)
        self.assertGreater(self.sis.statement(self.student)["balance"], 0)  # fees were assessed


class TestTranscript(SisCase):
    def grade(self, term_code, code, grade, credits=3):
        self.db.conn.execute(
            "INSERT INTO sis_grades (user_id, term_code, term_name, course_code, title, credits, grade, status, "
            "source, updated_at) VALUES (?, ?, ?, ?, '', ?, ?, 'Published', 'History', '2025-01-01')",
            (self.student["user_id"], term_code, sis_mod.term_name_for(term_code), code, credits, grade))

    def test_gpa_repeat_and_standing(self):
        self.grade("2024-1", "COMP 108", "A+")     # 5.0
        self.grade("2024-1", "MATH 104", "F", 4)   # 1.0
        self.grade("2024-2", "MATH 104", "B", 4)   # repeat: 4.0 replaces the F
        t = self.sis.transcript(self.student)
        first, second = t["terms"]
        self.assertAlmostEqual(first["term_gpa"], round((15 + 4) / 7, 2))
        self.assertAlmostEqual(second["term_gpa"], 4.0)
        self.assertAlmostEqual(t["gpa"], round((15 + 16) / 7, 2))
        self.assertEqual(t["earned"], 7)
        self.assertEqual(second["term_name"], "Second Semester 2024/2025")
        html = self.sis.transcript_html(self.student)
        self.assertIn("COMP 108", html)
        self.assertIn("Second Semester 2024/2025", html)

    def test_three_warnings_in_a_row_put_an_academic_hold(self):
        for i, code in enumerate(("2023-1", "2023-2", "2024-1")):
            self.grade(code, f"ZZZ 10{i}", "F")
        st = self.sis.standing(self.student)
        self.assertEqual(st["standing"], "Academic warning")
        self.assertTrue(st["dismissed"])
        self.assertEqual(self.sis.max_credits(self.student, self.term["term_id"]), sis_mod.WARNING_MAX_CREDITS)
        self.assertIn("Academic hold", [h[0] for h in self.sis.holds(self.student)])
        with self.assertRaisesRegex(SisError, "Academic hold"):
            self.sis.register(self.student, self.section("COMP 108")["course_id"], self.reg_day)

    def test_degree_audit(self):
        for code in ("COMP 108", "ARAB 182", "MATH 104", "ENGL 101", "CIS 105"):
            self.grade("2025-1", code, "A")
        a = self.sis.degree_audit(self.student)
        self.assertEqual(a["required"], 128)
        self.assertEqual(a["done"], 3 + 2 + 4 + 4 + 3)
        names = [g["name"] for g in a["groups"]]
        self.assertIn("Major requirements", names)
        uni = next(g for g in a["groups"] if g["name"] == "University requirements")
        self.assertIn("ARAB 182", [c["course_code"] for c in uni["courses"] if c["status"] == "Done"])
        self.assertFalse(a["can_graduate"])


class TestFees(SisCase):
    def test_tuition_payment_and_financial_hold(self):
        self.sis.set_fee_category(self.admin, self.student["user_id"], "Self-funded (parallel program)")
        self.sis.register(self.student, self.section("COMP 108")["course_id"], self.reg_day)
        st = self.sis.statement(self.student, self.reg_day)
        self.assertAlmostEqual(st["balance"], 3 * 1100 + sis_mod.SERVICE_FEE)
        # after the due date the unpaid balance is a hold that blocks adding courses
        later = self.start + D(days=8)
        self.assertGreater(self.sis.overdue(self.student, later), 0)
        self.sis._store_period(self.term["term_id"], "add_drop", later, later + D(days=3))
        with self.assertRaisesRegex(SisError, "Financial hold"):
            self.sis.register(self.student, self.section("CIS 105")["course_id"], later)
        with self.assertRaisesRegex(SisError, "card number"):
            self.sis.pay(self.student, 100, "Mada card", "4111 1111 1111 1112", "12/39", "123", later)
        with self.assertRaisesRegex(SisError, "expired"):
            self.sis.pay(self.student, 100, "Mada card", VISA, "01/20", "123", later)
        with self.assertRaisesRegex(SisError, "at most"):
            self.sis.pay(self.student, 99999, "SADAD bill", today=later)
        res = self.sis.pay(self.student, st["balance"], "Visa / Mastercard", VISA, "12/39", "123", later)
        self.assertTrue(res["receipt"].startswith("RC"))
        self.assertEqual(res["balance"], 0)
        stored = self.db.conn.execute("SELECT reference FROM sis_payments").fetchone()[0]
        self.assertEqual(stored, "card ending 1111")
        self.assertEqual(self.sis.holds(self.student, later), [])
        self.sis.register(self.student, self.section("CIS 105")["course_id"], later)
        # dropping in add / drop recalculates the tuition: the balance becomes a credit
        reg = next(r for r in self.sis.schedule(self.student, self.term["term_id"]) if r["course_code"] == "CIS 105")
        self.sis.drop(self.student, reg["registration_id"], later)
        self.assertAlmostEqual(self.sis.statement(self.student, later)["balance"], 0)

    def test_scholarship_and_manual_charges(self):
        self.sis.set_fee_category(self.admin, self.student["user_id"], "International scholarship")
        self.sis.register(self.student, self.section("COMP 108")["course_id"], self.reg_day)
        self.assertAlmostEqual(self.sis.statement(self.student, self.reg_day)["balance"], sis_mod.SERVICE_FEE)
        with self.assertRaises(SisPermissionError):
            self.sis.add_charge(self.student, self.student["user_id"], "Fine", "Library", 30)
        self.sis.add_charge(self.admin, self.student["user_id"], "Waiver", "Service fee waived", -sis_mod.SERVICE_FEE)
        self.assertAlmostEqual(self.sis.statement(self.student, self.reg_day)["balance"], 0)
        self.assertFalse(any(r["user_id"] == self.student["user_id"] for r in self.sis.accounts_summary(self.reg_day)))
        self.sis.add_charge(self.admin, self.student["user_id"], "Fine", "Library: overdue book", 30)
        self.assertTrue(any(r["user_id"] == self.student["user_id"] and r["balance"] == 30
                            for r in self.sis.accounts_summary(self.reg_day)))


class TestRequestsGradesExams(SisCase):
    def setUp(self):
        super().setUp()
        self.math = self.section("MATH 104")
        self.teacher = self.new_user("kalotaibi", self.math["instructor"], "Faculty")
        self.other_teacher = self.new_user("someone", "Dr. Somebody Else", "Faculty")
        self.sis.register(self.student, self.math["course_id"], self.reg_day)
        self.sis.register(self.student, self.section("COMP 108")["course_id"], self.reg_day)

    def test_requests_route_and_take_effect(self):
        rid = self.sis.submit_request(self.student, "Absence excuse", "I was in hospital on Monday.",
                                      self.term["term_id"], "MATH 104", attachment="report.pdf")
        req = self.sis.my_requests(self.student)[0]
        self.assertEqual(req["route"], "Instructor")
        self.assertEqual([r["request_id"] for r in self.sis.inbox(self.teacher)], [rid])
        self.assertEqual(self.sis.inbox(self.other_teacher), [])
        with self.assertRaises(SisPermissionError):
            self.sis.decide(self.other_teacher, rid, True)
        with self.assertRaisesRegex(SisError, "same request"):
            self.sis.submit_request(self.student, "Absence excuse", "Again please.", self.term["term_id"], "MATH 104")
        self.sis.decide(self.teacher, rid, True, "Get well soon.")
        self.assertIn("approved", self.sis.notifications(self.student)[0]["message"])
        with self.assertRaisesRegex(SisError, "already"):
            self.sis.decide(self.admin, rid, False)

        rid = self.sis.submit_request(self.student, "Course withdrawal", "Too much work this term.",
                                      self.term["term_id"], "COMP 108")
        self.assertEqual(self.sis.inbox(self.teacher), [])        # goes to the registrar
        self.sis.decide(self.admin, rid, True, today=self.late_day)
        self.assertEqual(self.codes(self.student), ["MATH 104"])
        grades = {c["course_code"]: c["grade"] for c in self.sis.transcript(self.student)["terms"][-1]["courses"]}
        self.assertEqual(grades["COMP 108"], "W")

        rid = self.sis.submit_request(self.student, "Credit overload", "Graduating this year.", self.term["term_id"])
        self.sis.decide(self.admin, rid, True)
        self.assertEqual(self.sis.max_credits(self.student, self.term["term_id"]), 24)
        with self.assertRaisesRegex(SisError, "program"):
            self.sis.submit_request(self.student, "Change of program", "I like AI.", details="XYZ")
        rid = self.sis.submit_request(self.student, "Change of program", "I like AI.", details="ai")
        self.sis.decide(self.admin, rid, True)
        self.assertEqual(self.sis.program(self.student).code, "AI")
        rid = self.sis.submit_request(self.student, "Official transcript", "For an internship.")
        self.sis.cancel_request(self.student, rid)
        with self.assertRaises(SisError):
            self.sis.cancel_request(self.student, rid)

    def test_grade_entry_submission_and_publishing(self):
        cid = self.math["course_id"]
        with self.assertRaises(SisPermissionError):
            self.sis.enter_grade(self.other_teacher, cid, self.student["user_id"], 90)
        self.assertIn("MATH 104", [s["course_code"] for s in self.sis.teaching(self.teacher, self.term["term_id"])])
        other = self.new_user("s2611996", "Other Student", "Student", program="CS")
        self.sis.register(other, cid, self.reg_day)
        self.assertEqual(self.sis.enter_grade(self.teacher, cid, self.student["user_id"], 91.5), "A")
        with self.assertRaisesRegex(SisError, "still need a grade"):
            self.sis.submit_grades(self.teacher, cid)
        # an LMS gradebook can supply the totals
        register_grade_source("Test gradebook", lambda db, course_id: {other["user_id"]: 55})
        try:
            self.assertEqual(self.sis.import_grades(self.teacher, cid, "Test gradebook"), 1)
        finally:
            sis_mod._GRADE_SOURCES.pop("Test gradebook")
        self.assertEqual(self.sis.submit_grades(self.teacher, cid), 2)
        # not published yet: the student still sees IP
        course = next(c for c in self.sis.transcript(self.student)["terms"][-1]["courses"]
                      if c["course_code"] == "MATH 104")
        self.assertEqual(course["grade"], "IP")
        with self.assertRaises(SisPermissionError):
            self.sis.publish_grades(self.teacher, [cid])
        self.assertEqual(self.sis.publish_grades(self.admin, [cid]), 2)
        course = next(c for c in self.sis.transcript(self.student)["terms"][-1]["courses"]
                      if c["course_code"] == "MATH 104")
        self.assertEqual(course["grade"], "A")
        passed = {r[0] for r in self.db.conn.execute("SELECT course_code FROM completed_courses WHERE user_id = ?",
                                                      (self.student["user_id"],))}
        self.assertIn("MATH 104", passed)
        self.assertNotIn("MATH 104", {r[0] for r in self.db.conn.execute(
            "SELECT course_code FROM completed_courses WHERE user_id = ?", (other["user_id"],))})
        self.assertIn("published", self.sis.notifications(self.student)[0]["message"])
        with self.assertRaisesRegex(SisError, "published"):
            self.sis.enter_grade(self.teacher, cid, self.student["user_id"], 50)
        self.sis.submit_request(self.student, "Grade appeal", "Please check question 4.", self.term["term_id"],
                                "MATH 104")
        self.assertEqual(self.sis.enter_grade(self.admin, cid, self.student["user_id"], 96), "A+")

    def test_exam_timetable(self):
        tid = self.term["term_id"]
        for i in range(12):
            u = self.new_user(f"s26119{i:02d}", f"Student {i}", "Student", program="CS")
            for code in ("COMP 108", "MATH 104", "CIS 105"):
                self.db.conn.execute("INSERT INTO registrations (user_id, course_id, term_id, course_code) "
                                     "VALUES (?, ?, ?, ?)", (u["user_id"], self.section(code, "01")["course_id"],
                                                             tid, code))
        rep = self.sis.generate_exams(self.admin, tid)
        self.assertEqual(rep.placed, 3)
        self.assertEqual(self.sis.exam_clashes(tid), [])
        self.assertEqual(rep.students_with_two_a_day, 0)
        exams = self.sis.exams(tid)
        days = self.sis.exam_days(tid)
        self.assertTrue(all(datetime.date.fromisoformat(e["exam_date"]) in days for e in exams))
        self.assertEqual(self.sis.my_exams(self.student, tid), [])    # not published yet
        self.sis.publish_exams(self.admin, tid)
        self.assertEqual(sorted(e["course_code"] for e in self.sis.my_exams(self.student, tid)),
                         ["COMP 108", "MATH 104"])
        self.assertEqual([e["course_code"] for e in self.sis.my_exams(self.teacher, tid)], ["MATH 104"])
        a, b = exams[0], exams[1]
        warnings = self.sis.move_exam(self.admin, b["exam_id"], a["exam_date"], a["time_slot"])
        self.assertTrue(warnings)
        self.assertTrue(self.sis.exam_clashes(tid))
        with self.assertRaises(SisPermissionError):
            self.sis.generate_exams(self.student, tid)


class TestSampleData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = ResourceDatabase(":memory:", seed_demo=False)
        cls.db.seed_demo_data()
        cls.sis = SisService(cls.db)

    def count(self, sql, *args):
        return self.db.conn.execute(sql, args).fetchone()[0]

    def test_records_fees_requests_and_exams(self):
        term = self.sis.academics.default_term()
        self.assertGreater(self.count("SELECT COUNT(*) FROM sis_grades WHERE source = 'History'"), 1000)
        self.assertEqual(self.count("SELECT COUNT(*) FROM sis_grades WHERE source = 'History' AND term_code >= ?",
                                    term["code"]), 0)
        self.assertGreater(self.count("SELECT COUNT(*) FROM sis_payments"), 300)
        self.assertGreater(self.count("SELECT COUNT(*) FROM sis_requests WHERE status = 'Submitted'"), 5)
        self.assertGreater(self.count("SELECT COUNT(*) FROM sis_requests WHERE status IN ('Approved', 'Rejected')"), 3)
        if any(t["start_date"] > term["start_date"] for t in self.sis.academics.list_terms()):
            # early registration for next term filled some sections
            self.assertGreater(self.count("SELECT COUNT(*) FROM sis_waitlist WHERE status = 'Waiting'"), 3)
        self.assertGreater(self.count("SELECT COUNT(*) FROM sis_exams WHERE published = 1"), 20)
        self.assertEqual(self.sis.exam_clashes(term["term_id"]), [])
        students = [dict(r) for r in self.db.conn.execute(
            "SELECT user_id, username, full_name, role FROM users WHERE role = 'Student' AND username LIKE 's%'")]
        standings = [self.sis.standing(s)["standing"] for s in students]
        self.assertEqual(standings.count("Academic warning"), 3)
        self.assertGreater(standings.count("Good"), 5)
        holds = sum(1 for s in students if self.sis.holds(s))
        self.assertLess(holds, len(students) / 4)  # overdue only once the add / drop week is over

    def test_registrar_sees_requests_and_grades(self):
        registrar = dict(self.db.conn.execute(
            "SELECT user_id, username, full_name, role FROM users WHERE username = 'registrar'").fetchone())
        self.assertTrue(self.sis.is_registrar(registrar))
        self.assertTrue(self.sis.inbox(registrar))
        term = self.sis.academics.default_term()
        statuses = {s["grade_status"] for s in self.sis.teaching(registrar, term["term_id"])}
        self.assertIn("Submitted", statuses)


if __name__ == "__main__":
    unittest.main()
