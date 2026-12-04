"""Tests for the AI advisor: official study plans, prerequisites, auto-registration and the chat."""
import datetime
import os
import sys
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.academics import AcademicService  # noqa: E402
from app.advisor import PROGRAMS, AdvisorError, AdvisorService, build_study_plan, normalize_code  # noqa: E402
from app.database import ResourceDatabase  # noqa: E402
from app.study_plans import COMMON_YEAR_1  # noqa: E402

TODAY = datetime.date(2026, 9, 1)
YEAR_1_T1 = {"COMP 108", "ARAB 182", "MATH 104", "ENGL 101", "CIS 105"}
YEAR_1 = YEAR_1_T1 | {"ENGL 102", "ISLM 181", "MATH 109", "ARTI 106", "CYS 107"}
CS = PROGRAMS["CS"]


class TestStudyPlans(unittest.TestCase):
    def test_four_programs_share_year_1(self):
        self.assertEqual(set(PROGRAMS), {"CS", "AI", "CIS", "CYS"})
        for p in PROGRAMS.values():
            self.assertEqual({c for c, x in p.courses.items() if x.year == 1}, YEAR_1, p.code)
        self.assertEqual(len(COMMON_YEAR_1[(1, 1)]), 5)

    def test_titles_are_english(self):
        for p in PROGRAMS.values():
            for c in list(p.courses.values()) + list(p.electives.values()):
                self.assertTrue(c.title.isascii(), c.title)

    def test_prerequisites_are_in_the_program_and_earlier(self):
        for p in PROGRAMS.values():
            for c in p.courses.values():
                for pre in c.prereqs:
                    self.assertIn(pre, p.courses, f"{p.code} {c.code} needs {pre}")
                    self.assertLess(p.index(pre), p.index(c.code), f"{p.code}: {pre} must come before {c.code}")

    def test_math_before_calculus(self):
        self.assertEqual(CS.courses["MATH 109"].prereqs, ("MATH 104",))
        self.assertIn("MATH 109", CS.unlocks("MATH 104"))
        self.assertEqual(CS.longest_chain("MATH 232"), ["MATH 104", "MATH 109", "STAT 238", "MATH 232"])
        self.assertEqual(CS.missing("MATH 109", set()), ["MATH 104"])
        tree = CS.prerequisite_tree("STAT 238", {"MATH 104"})
        self.assertTrue(any("MATH 104" in line and line.endswith("✓") for line in tree))

    def test_new_student_gets_the_official_plan(self):
        for p in PROGRAMS.values():
            plan = build_study_plan(p, set(), 2026, 1)
            self.assertFalse(plan.unplaced, p.code)
            official = [sorted(c for c, x in p.courses.items() if (x.year, x.terms[0]) == s) for s in p.semesters]
            self.assertEqual([sorted(c.code for c in t.courses) for t in plan.terms], official, p.code)
            self.assertEqual(plan.remaining_credits, p.total_credits)
        ai = build_study_plan(PROGRAMS["AI"], set(), 2026, 1)
        self.assertEqual(ai.terms[6].label, "Year 3 · Summer Semester 2028/2029")
        self.assertEqual([c.code for c in ai.terms[6].courses], ["ARTI 333"])

    def test_behind_student_catches_up(self):
        done = YEAR_1 - {"MATH 104", "MATH 109"}
        plan = build_study_plan(CS, done, 2027, 1)
        self.assertTrue(plan.behind)
        first = {c.code for c in plan.terms[0].courses}
        self.assertIn("MATH 104", first)
        self.assertNotIn("STAT 238", first, "STAT 238 needs MATH 109")
        self.assertEqual(plan.term_of("MATH 109").term_number, 2)
        when = {c.code: i for i, t in enumerate(plan.terms) for c in t.courses}
        for code, i in when.items():
            for pre in CS.courses[code].prereqs:
                if pre in when:
                    self.assertLess(when[pre], i)
        self.assertTrue(all(t.credits <= plan.max_credits for t in plan.terms))

    def test_credit_limit(self):
        plan = build_study_plan(CS, set(), 2026, 1, max_credits=12)
        self.assertTrue(all(t.credits <= 12 for t in plan.terms))
        self.assertGreater(len(plan.terms), 8)
        self.assertFalse(plan.unplaced)

    def test_elective_fills_slot(self):
        cys = PROGRAMS["CYS"]
        self.assertEqual(cys.filled_slots({"CYS 453"}), {"EL1-CYS": "CYS 453"})

    def test_normalize_code(self):
        self.assertEqual(normalize_code("csc231"), "CSC 231")
        self.assertEqual(normalize_code(" math-109 "), "MATH 109")
        self.assertEqual(normalize_code("el1-cs"), "EL1-CS")


class TestRegistration(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.academics = AcademicService(self.db)
        self.academics.load_sample_courses(TODAY)
        self.svc = AdvisorService(self.db, self.academics)
        self.t1, self.t2 = self.academics.academic_year_terms(TODAY)
        self.student = dict(self.db.conn.execute("SELECT * FROM users WHERE role = 'Student'").fetchone())

    def _clash_free(self, regs):
        seen = set()
        for r in regs:
            for m in r["meetings"]:
                self.assertNotIn(m, seen, f"{r['course_code']} clashes")
                seen.add(m)

    def test_default_program_and_switch(self):
        self.assertEqual(self.svc.program(self.student).code, "CS")
        self.assertEqual(self.svc.set_program(self.student, "cys").code, "CYS")
        self.assertEqual(self.svc.program(self.student).code, "CYS")
        with self.assertRaises(AdvisorError):
            self.svc.set_program(self.student, "LAW")

    def test_blocks_calculus_without_math(self):
        res = self.svc.auto_register(self.student, self.t2["term_id"], ["MATH 109"])
        self.assertFalse(res.registered)
        self.assertIn("MATH 104", dict(res.skipped)["MATH 109"])
        self.svc.set_completed(self.student, "MATH 104")
        res = self.svc.auto_register(self.student, self.t2["term_id"], ["MATH 109"])
        self.assertEqual([r["course_code"] for r in res.registered], ["MATH 109"])

    def test_auto_register_first_semester_without_clashes(self):
        wanted = self.svc.eligible(self.student, self.t1["term_id"])
        self.assertEqual(set(wanted), YEAR_1_T1)
        res = self.svc.auto_register(self.student, self.t1["term_id"], wanted)
        regs = self.svc.registrations(self.student, self.t1["term_id"])
        self.assertEqual({r["course_code"] for r in regs}, YEAR_1_T1, res.summary())
        self.assertEqual(sum(r["credits"] for r in regs), 16)
        self._clash_free(regs)

    def test_earlier_term_registration_counts_for_next_term(self):
        self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 104", "ENGL 101"])
        res = self.svc.auto_register(self.student, self.t2["term_id"], ["MATH 109", "ENGL 102"])
        self.assertEqual({r["course_code"] for r in res.registered}, {"MATH 109", "ENGL 102"})

    def test_not_offered_already_registered_and_slot(self):
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 109", "MATH 104", "EL1-CS"])
        skipped = dict(res.skipped)
        self.assertIn("Second Semester", skipped["MATH 109"])
        self.assertIn("elective", skipped["EL1-CS"])
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 104"])
        self.assertIn("already registered", dict(res.skipped)["MATH 104"])

    def test_credit_limit(self):
        res = self.svc.auto_register(self.student, self.t1["term_id"], sorted(YEAR_1_T1), max_credits=8)
        self.assertLessEqual(res.credits, 8)
        self.assertIn("credit limit", res.summary())

    def test_full_section_is_skipped(self):
        sections = self.svc.sections(self.t1["term_id"])["CYS 209"]
        self.assertEqual(len(sections), 1)
        self.svc.set_program(self.student, "CYS")
        self.svc.set_completed(self.student, "CIS 105")
        seats = sections[0]["seats"]
        for i in range(seats):
            self.db.conn.execute("INSERT INTO users (username, full_name, role) VALUES (?, ?, 'Student')",
                                 (f"filler{i}", "Filler"))
            uid = self.db.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            self.db.conn.execute("INSERT INTO registrations (user_id, course_id, term_id, course_code) "
                                 "VALUES (?, ?, ?, ?)", (uid, sections[0]["course_id"], self.t1["term_id"], "CYS 209"))
        res = self.svc.auto_register(self.student, self.t1["term_id"], ["CYS 209"])
        self.assertIn("full", dict(res.skipped)["CYS 209"])

    def test_study_plan_keeps_registrations_and_register_plan(self):
        self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 104"])
        plan = self.svc.study_plan(self.student, self.t1["term_id"])
        self.assertEqual(plan.terms[0].registered, {"MATH 104"})
        self.svc.register_plan_term(self.student, self.t1["term_id"])
        regs = {r["course_code"] for r in self.svc.registrations(self.student, self.t1["term_id"])}
        self.assertEqual(regs, YEAR_1_T1)

    def test_every_plan_semester_registers_without_clashes(self):
        """A student on track can register every course of their semester, in every program."""
        terms = {1: self.t1["term_id"], 2: self.t2["term_id"]}
        n = 0
        for code, program in PROGRAMS.items():
            for i, (_year, sem) in enumerate(program.semesters):
                if sem == 3:
                    continue  # summer co-op is not in the two-term calendar
                n += 1
                self.db.conn.execute("INSERT INTO users (username, full_name, role) VALUES (?, 'T', 'Student')",
                                     (f"cohort{n}",))
                user = {"user_id": self.db.conn.execute("SELECT last_insert_rowid()").fetchone()[0]}
                self.svc.set_program(user, code)
                for c, course in program.courses.items():
                    if program.index(c) < i and not course.slot:
                        self.svc.set_completed(user, c)
                res = self.svc.register_plan_term(user, terms[sem])
                want = {c for c, x in program.courses.items() if program.index(c) == i and not x.slot}
                self.assertEqual({r["course_code"] for r in res.registered}, want, f"{code} {program.semesters[i]}")
                self._clash_free(self.svc.registrations(user, terms[sem]))

    def test_drop_and_audit(self):
        self.svc.auto_register(self.student, self.t1["term_id"], ["MATH 104"])
        row = self.db.conn.execute("SELECT * FROM audit_logs WHERE event_type = 'COURSE_REGISTERED'").fetchone()
        self.assertIn("MATH 104", row["details"])
        reg = self.svc.registrations(self.student)[0]
        self.assertEqual(self.svc.drop(self.student, reg["registration_id"]), "MATH 104")
        self.assertEqual(self.svc.registrations(self.student), [])


class TestAdvisorChat(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        academics = AcademicService(self.db)
        academics.load_sample_courses(TODAY)
        self.svc = AdvisorService(self.db, academics)
        self.t1, self.t2 = [t["term_id"] for t in academics.academic_year_terms(TODAY)]
        self.user = dict(self.db.conn.execute("SELECT * FROM users WHERE role = 'Student'").fetchone())

    def test_find_courses_by_code_and_name(self):
        self.assertEqual(self.svc.find_courses("sign me up for csc231 and Calculus"), ["CSC 231", "MATH 109"])
        self.assertEqual(self.svc.find_courses("general math and data structures please"), ["MATH 104", "CSC 237"])
        self.assertEqual(self.svc.find_courses("machine learning"), ["ARTI 308"])
        self.assertEqual(self.svc.find_courses("graduation project", PROGRAMS["CYS"]), ["CYS 401"])

    def test_register_everything(self):
        reply = self.svc.ask(self.user, self.t1, "Sing me up for all courses I can take")
        self.assertEqual(reply["action"], "register")
        self.assertEqual({r["course_code"] for r in reply["result"].registered}, YEAR_1_T1)

    def test_prerequisite_question(self):
        reply = self.svc.ask(self.user, self.t1, "What do I need for discrete math?")
        self.assertEqual(reply["action"], "prereq")
        self.assertIn("MATH 104 → MATH 109 → STAT 238 → MATH 232", reply["answer"])

    def test_calculus_needs_math(self):
        reply = self.svc.ask(self.user, self.t2, "register me for calculus")
        self.assertIn("needs MATH 104", reply["answer"])

    def test_plan_and_drop(self):
        self.assertEqual(self.svc.ask(self.user, self.t1, "plan my years until graduation")["action"], "plan")
        self.svc.ask(self.user, self.t1, "register my plan")
        self.assertIn("Dropped MATH 104", self.svc.ask(self.user, self.t1, "drop MATH 104")["answer"])

    def test_question_lists_without_registering(self):
        reply = self.svc.ask(self.user, self.t1, "What can I take?")
        self.assertEqual(reply["action"], "eligible")
        self.assertIn("COMP 108", reply["codes"])
        self.assertEqual(self.svc.registrations(self.user), [])


if __name__ == "__main__":
    unittest.main()
