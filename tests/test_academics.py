"""Two-term calendar, Blackboard connector and course timetable."""
import datetime
import json
import os
import sys
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.academics import (  # noqa: E402
    TEACHING_DAYS, AcademicError, AcademicPermissionError, AcademicService, CourseRecord, academic_year_start,
    classify_course, default_terms, describe_day,
)
from app.blackboard import (  # noqa: E402
    COURSES_PATH, TOKEN_PATH, BlackboardClient, BlackboardConfig, BlackboardError, clean_title, link_terms,
    parse_course_code, sample_transport,
)
from app.database import DEMO_PASSWORD, ResourceDatabase  # noqa: E402

TODAY = datetime.date(2026, 12, 4)          # a Friday in the First Semester 2026/2027


def next_weekday(start: datetime.date, weekday: int) -> datetime.date:
    return start + datetime.timedelta(days=(weekday - start.weekday()) % 7)


class TestTerms(unittest.TestCase):
    def test_two_terms_per_academic_year(self):
        self.assertEqual(academic_year_start(datetime.date(2026, 12, 4)), 2026)
        self.assertEqual(academic_year_start(datetime.date(2027, 3, 1)), 2026)
        self.assertEqual(academic_year_start(datetime.date(2027, 8, 30)), 2027)
        first, second = default_terms(2026)
        self.assertEqual((first["term_number"], second["term_number"]), (1, 2))
        self.assertLess(first["end_date"], second["start_date"])
        for t in (first, second):
            self.assertEqual(datetime.date.fromisoformat(t["start_date"]).weekday(), 6, "terms start on Sunday")

    def test_ensure_terms_and_lookup(self):
        svc = AcademicService(ResourceDatabase(":memory:"))
        terms = svc.ensure_terms(TODAY)
        svc.ensure_terms(TODAY)
        self.assertEqual(len(terms), 2)
        self.assertEqual(len(svc.list_terms()), 2, "calling twice must not duplicate terms")
        self.assertEqual(svc.term_for_date(TODAY)["term_number"], 1)
        self.assertEqual(svc.term_for_date(datetime.date(2027, 3, 1))["term_number"], 2)
        self.assertIsNone(svc.term_for_date(datetime.date(2027, 7, 1)), "summer is between terms")
        self.assertIn("Week", describe_day(svc.term_for_date(TODAY), TODAY))
        self.assertIn("no classes", describe_day(svc.term_for_date(TODAY), TODAY))   # Friday
        self.assertIn("Between terms", describe_day(None, datetime.date(2027, 7, 1)))

    def test_admin_edits_term_dates(self):
        db = ResourceDatabase(":memory:")
        svc = AcademicService(db)
        first, second = svc.ensure_terms(TODAY)
        admin = {"user_id": db.conn.execute("SELECT user_id FROM users WHERE role = 'Administrator'").fetchone()[0]}
        student = {"user_id": db.conn.execute("SELECT user_id FROM users WHERE role = 'Student'").fetchone()[0]}
        with self.assertRaises(AcademicPermissionError):
            svc.update_term(student, first["term_id"], "X", "2026-08-30", "2027-01-05")
        with self.assertRaises(AcademicError):
            svc.update_term(admin, first["term_id"], "X", "2026-08-30", "2027-02-01")   # overlaps term 2
        with self.assertRaises(AcademicError):
            svc.update_term(admin, first["term_id"], "X", "2026-09-30", "2026-09-01")
        updated = svc.update_term(admin, first["term_id"], "Fall 2026", "2026-08-30", "2027-01-05")
        self.assertEqual((updated["name"], updated["start_date"]), ("Fall 2026", "2026-08-30"))


class TestBlackboardClient(unittest.TestCase):
    def test_parse_course_ids(self):
        self.assertEqual(parse_course_code("CS101-02-2026-1"), ("CS 101", "02"))
        self.assertEqual(parse_course_code("CSC305_5MA2_2026"), ("CSC 305", "5MA2"))
        self.assertEqual(parse_course_code("ARTI303L-01-2026-1"), ("ARTI 303L", "01"))
        self.assertEqual(parse_course_code("CS101-2026"), ("CS 101", "01"))
        self.assertEqual(parse_course_code("XYZ", "CE 201 - Digital Logic"), ("CE 201", "01"))
        self.assertEqual(clean_title("CS 101 - Introduction to Programming", "CS 101"), "Introduction to Programming")
        self.assertEqual(clean_title("CS101 Data (Section 2)", "CS 101"), "Data")
        self.assertEqual(classify_course("Data Structures Lab"), ("Lab", ""))
        self.assertEqual(classify_course("Deep Learning"), ("Lecture", "gpu"))
        self.assertEqual(classify_course("Embedded Systems"), ("Lecture", "hardware"))
        self.assertEqual(classify_course("Senior Project Seminar")[0], "Seminar")

    def test_live_config_is_validated(self):
        with self.assertRaises(BlackboardError):
            BlackboardClient(BlackboardConfig("http://insecure.example.edu", "k", "s"))
        with self.assertRaises(BlackboardError):
            BlackboardClient(BlackboardConfig("https://bb.example.edu", "k", ""))
        cfg = BlackboardConfig.from_settings({"blackboard_url": "https://bb.example.edu", "blackboard_app_key": "k"},
                                             secret="s")
        self.assertEqual((cfg.base_url, cfg.app_key, cfg.app_secret), ("https://bb.example.edu", "k", "s"))

    def test_token_paging_and_rosters(self):
        calls = []
        inner = sample_transport(2026, page_size=7)

        def spy(method, url, headers, body):
            calls.append((method, url))
            return inner(method, url, headers, body)

        client = BlackboardClient(BlackboardConfig.sample(), transport=spy)
        courses = client.courses()
        self.assertGreater(len(courses), 7, "several pages must be followed")
        self.assertEqual(calls[0], ("POST", "sample://blackboard" + TOKEN_PATH))
        self.assertEqual(sum(1 for m, _ in calls if m == "POST"), 1, "the token is reused")
        self.assertTrue(any("offset=7" in u for _, u in calls if COURSES_PATH in u))
        self.assertEqual(len(client.terms()), 2)
        first = next(c for c in courses if not c["organization"])
        self.assertEqual(len(client.instructors(first["id"])), 1)
        self.assertGreater(client.student_count(first["id"]), 7)

    def test_errors_are_readable(self):
        def denied(method, url, headers, body):
            return 401, json.dumps({"status": 401, "message": "Invalid client"}).encode()

        client = BlackboardClient(BlackboardConfig("https://bb.example.edu", "k", "s"), transport=denied)
        with self.assertRaises(BlackboardError) as ctx:
            client.terms()
        self.assertIn("application key or secret", str(ctx.exception))

    def test_link_terms_by_dates_and_names(self):
        terms = [dict(t, term_id=i + 1) for i, t in enumerate(default_terms(2026))]
        bb = [
            {"id": "_a", "name": "Whatever", "availability": {"duration": {
                "type": "DateRange", "start": "2026-08-25T00:00:00Z", "end": "2026-12-30T00:00:00Z"}}},
            {"id": "_b", "name": "Spring 2027", "availability": {"duration": {"type": "Continuous"}}},
            {"id": "_c", "name": "Summer 2025", "availability": {"duration": {
                "type": "DateRange", "start": "2025-06-01T00:00:00Z", "end": "2025-07-30T00:00:00Z"}}},
        ]
        links = link_terms(bb, terms)
        self.assertEqual(links.get("_a"), 1)
        self.assertNotIn("_c", links)


class TestScheduling(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.svc = AcademicService(self.db)
        self.report = self.svc.load_sample_courses(TODAY)
        self.terms = self.svc.list_terms()

    def test_import_both_terms(self):
        self.assertEqual(len(self.report.courses_by_term), 2)
        self.assertEqual(self.report.skipped, 2, "the organization and the unavailable course are skipped")
        self.assertTrue(all(t["bb_term_id"] for t in self.terms))
        first = self.svc.list_courses(self.terms[0]["term_id"])
        se = [c for c in first if c["course_code"] == "CSC 305"]
        self.assertTrue(se and se[0]["instructor"] and se[0]["enrolled"] > 0)
        # a second sync updates instead of duplicating
        again = self.svc.load_sample_courses(TODAY)
        self.assertEqual(again.added, 0)
        self.assertEqual(len(self.svc.list_courses(self.terms[0]["term_id"])), len(first))

    def test_every_room_teaches_and_keeps_study_time(self):
        for term in self.terms:
            usage = self.svc.room_usage(term["term_id"])
            self.assertTrue(usage)
            for room in usage:
                self.assertGreater(room["class_slots"], 0, f"{room['room_code']} has no course in {term['name']}")
                self.assertGreater(room["study_slots"], 0)
                if room["facility_type"] == "Study Room":
                    self.assertGreaterEqual(room["study_slots"], 0.75 * room["total_slots"],
                                            "study rooms stay mostly open for study")
                else:
                    self.assertGreaterEqual(room["study_slots"], 0.4 * room["total_slots"])
            courses = self.svc.list_courses(term["term_id"])
            self.assertTrue(all(c["scheduled"] for c in courses), [c["course_code"] for c in courses if not c["scheduled"]])

    def test_no_clashes_and_teaching_days_only(self):
        rows = self.db.conn.execute(
            """SELECT m.term_id, m.weekday, m.time_slot, c.instructor FROM course_meetings m
               JOIN courses c ON c.course_id = m.course_id""").fetchall()
        self.assertTrue(rows)
        self.assertTrue(all(r["weekday"] in TEACHING_DAYS for r in rows))
        seen = set()
        for r in rows:
            key = (r["term_id"], r["instructor"], r["weekday"], r["time_slot"])
            # the same section meets once per weekday; different sections never overlap for one instructor
            self.assertNotIn(key, seen, f"instructor double-booked: {key}")
            seen.add(key)

    def test_class_blocks_booking_but_free_slot_books(self):
        term = self.terms[0]
        start = max(TODAY, datetime.date.fromisoformat(term["start_date"]))
        sunday = next_weekday(start, 6)
        classes = self.svc.classes_on(sunday)
        self.assertTrue(classes)
        slots = self.db.get_time_slots()
        # a room that has a class on Sunday and also a free slot that day
        (fid, slot), lesson = next((k, v) for k, v in classes.items()
                                   if any((k[0], s) not in classes for s in slots))
        ok, msg = self.db.create_booking(fid, 5, sunday.isoformat(), slot, "Study")
        self.assertFalse(ok)
        self.assertIn("CLASS IN SESSION", msg)
        self.assertIn(lesson["course_code"], msg)
        free = next(s for s in self.db.get_time_slots() if (fid, s) not in classes)
        ok, msg = self.db.create_booking(fid, 5, sunday.isoformat(), free, "Study")
        self.assertTrue(ok, msg)
        # Fridays and dates between terms have no classes
        self.assertEqual(self.svc.classes_on(TODAY), {})
        self.assertEqual(self.svc.classes_on(datetime.date(2027, 7, 4)), {})
        ok, msg = self.db.create_booking(fid, 5, "2027-07-04", slot, "Summer study")
        self.assertTrue(ok, msg)

    def test_rebuild_keeps_existing_study_bookings(self):
        term = self.terms[1]
        monday = next_weekday(datetime.date.fromisoformat(term["start_date"]), 0)
        self.db.conn.execute("DELETE FROM course_meetings WHERE term_id = ?", (term["term_id"],))
        fid = self.db.conn.execute("SELECT facility_id FROM facilities WHERE room_code = 'LAB-B204'").fetchone()[0]
        slots = self.db.get_time_slots()
        for slot in slots:
            ok, msg = self.db.create_booking(fid, 5, monday.isoformat(), slot, "Study group")
            self.assertTrue(ok, msg)
        self.svc.schedule_term(term["term_id"])
        week = self.svc.room_week(term["term_id"], fid)
        self.assertFalse([k for k in week if k[0] == 0], "booked Monday slots must stay free of classes")

    def test_room_with_classes_cannot_be_deleted(self):
        from app.accounts import AccountService, ValidationError

        accounts = AccountService(self.db)
        admin = accounts.authenticate("halhashim", DEMO_PASSWORD)
        fid = self.db.conn.execute(
            "SELECT facility_id FROM facilities f WHERE NOT EXISTS (SELECT 1 FROM bookings b WHERE b.facility_id = f.facility_id) "
            "LIMIT 1").fetchone()[0]
        with self.assertRaises(ValidationError):
            accounts.delete_room(admin, fid)

    def test_closed_room_gets_no_classes_after_rebuild(self):
        term = self.terms[0]
        fid = self.db.conn.execute("SELECT facility_id FROM facilities WHERE room_code = 'SR-D302'").fetchone()[0]
        self.db.conn.execute("UPDATE facilities SET is_active = 0 WHERE facility_id = ?", (fid,))
        open_rooms = self.db.conn.execute("SELECT COUNT(*) FROM facilities WHERE is_active = 1").fetchone()[0]
        report = self.svc.schedule_term(term["term_id"])
        self.assertEqual(self.svc.room_week(term["term_id"], fid), {})
        self.assertEqual(report.rooms_total, open_rooms)

    def test_manual_records(self):
        term = self.terms[0]
        added, updated = self.svc.upsert_courses(term["term_id"], [CourseRecord("CS 777", "01", "Special Topics Lab",
                                                                                kind="Lab", enrolled=12)])
        self.assertEqual((added, updated), (1, 0))
        rec = CourseRecord("CS 777", "01", "Special Topics")
        self.assertEqual((rec.kind, rec.meetings_per_week, rec.department), ("Lecture", 2, "Computer Science"))


class TestSeedDemoData(unittest.TestCase):
    def test_first_run_samples_include_courses(self):
        db = ResourceDatabase(":memory:", seed_demo=False)
        self.assertTrue(db.seed_demo_data())
        n = db.conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
        self.assertGreater(n, 40)
        self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM terms").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
