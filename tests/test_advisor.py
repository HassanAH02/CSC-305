"""Tests for the AI advisor: prerequisites, study plan, auto-registration and the chat."""
import datetime
import os
import sys
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.academics import AcademicService  # noqa: E402
from app.advisor import (  # noqa: E402
    PROGRAM, AdvisorService, build_study_plan, longest_chain, missing_prerequisites, normalize_code,
    prerequisite_tree, program_credits, unlocks,
)
from app.database import ResourceDatabase  # noqa: E402

TODAY = datetime.date(2026, 9, 1)


class TestCatalogue(unittest.TestCase):
    def test_prerequisites_exist_and_have_no_cycles(self):
        for c in PROGRAM.values():
            for p in c.prereqs + c.coreqs:
                self.assertIn(p, PROGRAM, f"{c.code} needs unknown {p}")
        for code in PROGRAM:
            self.assertEqual(longest_chain(code)[-1], code)

    def test_math_before_calculus(self):
        self.assertEqual(PROGRAM["MATH 101"].prereqs, ("MATH 100",))
        self.assertIn("MATH 101", unlocks("MATH 100"))
        self.assertEqual(longest_chain("MATH 102"), ["MATH 100", "MATH 101", "MATH 102"])
        self.assertEqual(missing_prerequisites("MATH 101", set()), ["MATH 100"])
        self.assertEqual(missing_prerequisites("MATH 101", {"MATH 100"}), [])

    def test_prerequisite_tree_marks_passed(self):
        lines = prerequisite_tree("MATH 102", {"MATH 100"})
        self.assertTrue(lines[0].startswith("MATH 102"))
        self.assertTrue(any("MATH 100" in l and l.endswith("✓") for l in lines))

    def test_normalize_code(self):
        self.assertEqual(normalize_code("cs101l"), "CS 101L")
        self.assertEqual(normalize_code(" math-101 "), "MATH 101")


class TestStudyPlan(unittest.TestCase):
    def test_plan_respects_prerequisites_and_terms(self):
        plan = build_study_plan(set(), 2026, 1)
        self.assertFalse(plan.unplaced)
        self.assertLessEqual(len(plan.terms), 8, "a new student graduates in four years")
        when = {}
        for i, t in enumerate(plan.terms):
            self.assertLessEqual(t.credits, plan.max_credits)
            for c in t.courses:
                self.assertIn(t.term_number, c.terms, f"{c.code} planned in a term it is not offered")
                when[c.code] = i
        for code, i in when.items():
            for p in PROGRAM[code].prereqs:
                self.assertLess(when[p], i, f"{p} must come before {code}")
            for p in PROGRAM[code].coreqs:
                self.assertLessEqual(when[p], i)
        self.assertEqual(sum(t.credits for t in plan.terms), program_credits(plan.electives))
        self.assertTrue(plan.terms[0].label.startswith("Year 1 · First Semester 2026/2027"))

    def test_plan_skips_passed_courses(self):
        done = {"MATH 100", "CS 101", "CS 101L", "ENGL 101", "PHYS 101", "ISLM 101"}
        plan = build_study_plan(done, 2026, 2)
        planned = {c.code for t in plan.terms for c in t.courses}
        self.assertFalse(done & planned)
        self.assertIn("MATH 101", {c.code for c in plan.terms[0].courses})

    def test_credit_limit(self):
        plan = build_study_plan(set(), 2026, 1, max_credits=12)
        self.assertTrue(all(t.credits <= 12 for t in plan.terms))
        self.assertGreater(len(plan.terms), 8)


class TestRegistration(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.academics = AcademicService(self.db)
        self.academics.load_sample_courses(TODAY)
        self.svc = AdvisorService(self.db, self.academics)
        self.t1, self.t2 = self.academics.academic_year_terms(TODAY)
        self.student = dict(self.db.conn.execute("SELECT * FROM users WHERE role = 'Student'").fetchone())
        self.other = dict(self.db.conn.execute(
            "SELECT * FROM users WHERE role = 'Student' AND user_id != ?", (self.student["user_id"],)).fetchone()
            or self.db.conn.execute("SELECT * FROM users WHERE role = 'Faculty'").fetchone())

    def _clash_free(self, regs):
        seen = set()
        for r in regs:
            for m in r["meetings"]:
                self.assertNotIn(m, seen, f"{r['course_code']} clashes")
                seen.add(m)

    def test_blocks_calculus_without_math(self):
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 101"])
        self.assertFalse(res.registered)
        self.assertIn("MATH 100", dict(res.skipped)["MATH 101"])
        self.svc.set_completed(self.student, "MATH 100")
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 101"])
        self.assertEqual([r["course_code"] for r in res.registered], ["MATH 101"])

    def test_auto_register_all_eligible_without_clashes(self):
        wanted = self.svc.eligible(self.student, self.t1["term_id"])
        self.assertIn("CS 101", wanted)
        self.assertIn("MATH 100", wanted)
        self.assertNotIn("CS 210", wanted)
        res = self.svc.auto_register(self.student, self.t1["term_id"], wanted, max_credits=18)
        regs = self.svc.registrations(self.student, self.t1["term_id"])
        self.assertEqual(len(regs), len(res.registered))
        self.assertGreaterEqual(len(regs), 5)
        self.assertLessEqual(sum(r["credits"] for r in regs), 18)
        self._clash_free(regs)

    def test_lab_added_with_lecture_and_dropped_with_it(self):
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["CS 101"])
        codes = {r["course_code"] for r in res.registered}
        self.assertEqual(codes, {"CS 101", "CS 101L"})
        self.assertEqual(res.added_labs, ["CS 101L"])
        lecture = next(r for r in self.svc.registrations(self.student) if r["course_code"] == "CS 101")
        self.assertEqual(self.svc.drop(self.student, lecture["registration_id"]), "CS 101, CS 101L")
        self.assertEqual(self.svc.registrations(self.student), [])

    def test_lab_alone_needs_lecture(self):
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["CS 101L"])
        self.assertFalse(res.registered)
        self.assertIn("together with CS 101", dict(res.skipped)["CS 101L"])

    def test_earlier_term_registration_counts_for_next_term(self):
        self.svc.auto_register(self.student, self.t1["term_id"], ["CS 101", "MATH 100"])
        res = self.svc.auto_register(self.student, self.t2["term_id"], ["CS 102", "MATH 101"])
        self.assertEqual({r["course_code"] for r in res.registered}, {"CS 102", "CS 102L", "MATH 101"})

    def test_not_offered_and_already_registered(self):
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 250", "CS 101"])
        self.assertIn("Second Semester", dict(res.skipped)["MATH 250"])
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["CS 101"])
        self.assertIn("already registered", dict(res.skipped)["CS 101"])

    def test_credit_limit_and_existing_timetable(self):
        res = self.svc.auto_register(self.student, self.t1["term_id"],
                                     ["CS 101", "MATH 100", "ENGL 101", "PHYS 101"], max_credits=7)
        self.assertLessEqual(res.credits, 7)
        self.assertTrue(res.skipped)
        regs = self.svc.registrations(self.student, self.t1["term_id"])
        self._clash_free(regs)

    def test_full_section_is_skipped(self):
        sections = self.svc.sections(self.t1["term_id"])["ISLM 101"]
        self.assertEqual(len(sections), 1)
        self.db.conn.execute("UPDATE courses SET enrolled = 0 WHERE course_id = ?", (sections[0]["course_id"],))
        seats = self.svc.sections(self.t1["term_id"])["ISLM 101"][0]["seats"]
        for i in range(seats):
            self.db.conn.execute(
                "INSERT INTO users (username, full_name, role) VALUES (?, ?, 'Student')", (f"filler{i}", "Filler"))
            uid = self.db.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            self.db.conn.execute("INSERT INTO registrations (user_id, course_id, term_id, course_code) VALUES (?, ?, ?, ?)",
                                 (uid, sections[0]["course_id"], self.t1["term_id"], "ISLM 101"))
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["ISLM 101"])
        self.assertIn("full", dict(res.skipped)["ISLM 101"])

    def test_study_plan_keeps_registrations(self):
        self.svc.auto_register(self.student, self.t1["term_id"], ["CS 101"])
        plan = self.svc.study_plan(self.student, self.t1["term_id"])
        self.assertEqual(plan.terms[0].registered, {"CS 101", "CS 101L"})
        res = self.svc.register_plan_term(self.student, self.t1["term_id"])
        regs = {r["course_code"] for r in self.svc.registrations(self.student, self.t1["term_id"])}
        self.assertTrue({"MATH 100", "CS 101"} <= regs, res.summary())

    def test_registration_is_audited(self):
        self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 100"])
        row = self.db.conn.execute("SELECT * FROM audit_logs WHERE event_type = 'COURSE_REGISTERED'").fetchone()
        self.assertIn("MATH 100", row["details"])


class TestAdvisorChat(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        academics = AcademicService(self.db)
        academics.load_sample_courses(TODAY)
        self.svc = AdvisorService(self.db, academics)
        self.term = academics.academic_year_terms(TODAY)[0]["term_id"]
        self.user = dict(self.db.conn.execute("SELECT * FROM users WHERE role = 'Student'").fetchone())

    def ask(self, text):
        return self.svc.ask(self.user, self.term, text)

    def test_find_courses_by_code_and_name(self):
        self.assertEqual(self.svc.find_courses("sign me up for cs210 and Calculus I"), ["CS 210", "MATH 101"])
        self.assertEqual(self.svc.find_courses("calculus ii please"), ["MATH 102"])
        self.assertEqual(self.svc.find_courses("CS 101 lab"), ["CS 101L"])
        self.assertEqual(self.svc.find_courses("calculus", done={"MATH 101"}), ["MATH 102"])

    def test_register_everything(self):
        reply = self.ask("Sing me up for all courses I can take")
        self.assertEqual(reply["action"], "register")
        self.assertGreaterEqual(len(reply["result"].registered), 5)

    def test_prerequisite_question(self):
        reply = self.ask("What do I need for calculus 2?")
        self.assertEqual(reply["action"], "prereq")
        self.assertIn("MATH 100 → MATH 101 → MATH 102", reply["answer"])

    def test_register_blocked_course_explains(self):
        reply = self.ask("register me for calculus")
        self.assertIn("needs MATH 100", reply["answer"])

    def test_plan_and_drop(self):
        self.assertEqual(self.ask("plan my years until graduation")["action"], "plan")
        self.ask("register my plan")
        self.assertIn("Dropped MATH 100", self.ask("drop MATH 100")["answer"])

    def test_question_lists_without_registering(self):
        reply = self.ask("What can I take?")
        self.assertEqual(reply["action"], "eligible")
        self.assertIn("CS 101", reply["codes"])
        self.assertEqual(self.svc.registrations(self.user), [])


if __name__ == "__main__":
    unittest.main()
