"""Sample student-system data for the demo campus.

Gives the sample students (see :mod:`app.population`) a real academic record:

* a transcript term by term from their passed courses, with a few failed and
  repeated courses, withdrawals, and three students on academic warning;
* a fee category, charges and payments for every term, and a few students
  with an overdue balance (a financial hold);
* early registration for next term, with some full sections and waitlists;
* draft and submitted final grades in some sections of this term;
* student requests waiting for instructors and the registrar, and decided ones;
* this term's final exam timetable.

Generated from a fixed seed, so every machine gets the same data. Runs once.
"""

from __future__ import annotations

import datetime
import random
import re
from typing import Any, Dict, List, Optional, Set

from .academics import AcademicService, default_terms
from .advisor import AdvisorService, credits_of, get_program, lookup
from .sis import (
    FEE_CATEGORIES, GRADE_SCALE, LAB_FEE, SERVICE_FEE, SisService, ensure_sis_tables, money, term_name_for,
)
from .study_plans import full_plan

LOW_GRADES = ["D", "D", "D+", "D", "D", "C"]
REQUEST_SAMPLES = [
    ("Absence excuse", True, "I was admitted to King Fahd Hospital for two days with a fever and missed two lectures.",
     "medical_report.pdf"),
    ("Absence excuse", True, "I represented the university at the national programming contest in Riyadh.",
     "participation_letter.pdf"),
    ("Make-up exam", True, "I missed the midterm because of a car accident on the way to campus.", "police_report.pdf"),
    ("Course withdrawal", True, "I am working part time this term and can't keep up with the lab load.", ""),
    ("Credit overload", False, "I need 24 credits to graduate on time; my GPA is above 4.5.", ""),
    ("Official transcript", False, "Needed for a summer internship application at Aramco.", ""),
    ("Exam conflict", True, "Two of my final exams are on the same day back to back.", ""),
    ("Change of program", False, "I would like to move to Artificial Intelligence after taking ARTI 106.", ""),
    ("Term withdrawal", False, "Family circumstances; I need to postpone this semester.", "family_letter.pdf"),
]
DECISION_NOTES = {
    True: ["Approved. Please keep the original document.", "Approved.", "Approved; the make-up is on Thursday 10:00.",
           "Approved by the registrar."],
    False: ["The document does not cover the dates of the absences.", "Rejected: the deadline has passed.",
            "Your GPA does not allow an overload this term."],
}


def is_seeded(db) -> bool:
    ensure_sis_tables(db)
    with db._lock:
        return db.conn.execute("SELECT 1 FROM sis_fee_profiles LIMIT 1").fetchone() is not None


def _entry_year(username: str, this_year: int, year_of_study: int) -> int:
    m = re.match(r"^s(\d{2})\d{2}\d{3}$", username)
    if m:
        return 2000 + int(m.group(1))
    return this_year - (year_of_study - 1)


def _total_for(letter: str, rng: random.Random) -> float:
    bounds = [(g, lo) for g, lo, _p in GRADE_SCALE]
    for i, (g, lo) in enumerate(bounds):
        if g == letter:
            hi = 100 if i == 0 else bounds[i - 1][1] - 0.5
            return round(rng.uniform(lo, hi) if letter != "F" else rng.uniform(38, 59), 1)
    return 0.0


def _term_dates(code: str) -> Dict[str, Any]:
    year, n = (int(x) for x in code.split("-"))
    if n == 3:
        start = datetime.date(year + 1, 6, 15)
        return {"start": start, "due": start + datetime.timedelta(days=6)}
    term = default_terms(year)[n - 1]
    start = datetime.date.fromisoformat(term["start_date"])
    return {"start": start, "due": start + datetime.timedelta(days=6)}


def seed_sis(db, today: Optional[datetime.date] = None, seed: int = 305) -> Dict[str, int]:
    """Adds the sample academic records, fees, requests, grades and exams. Returns counts."""
    if is_seeded(db):
        return {}
    day = today or datetime.date.today()
    rng = random.Random(seed + 7)
    academics = AcademicService(db)
    academics.ensure_terms(day)
    term = academics.default_term(day)
    if term is None:
        return {}
    sis = SisService(db, academics)
    advisor = AdvisorService(db, academics)
    terms = academics.list_terms()
    next_term = next((t for t in terms if t["start_date"] > term["start_date"]), None)
    counts = {"history": 0, "warnings": 0, "charges": 0, "payments": 0, "holds": 0, "next_term": 0, "waitlisted": 0,
              "requests": 0, "draft_grades": 0, "submitted_grades": 0, "exams": 0}
    this_year = int(term["code"].split("-")[0])
    conn = db.conn

    with db._lock:
        students = [dict(r) for r in conn.execute(
            "SELECT u.user_id, u.username, u.full_name, u.role, p.program FROM users u "
            "JOIN student_programs p ON p.user_id = u.user_id WHERE u.role = 'Student' ORDER BY u.user_id")]
        regs_now: Dict[int, List[Dict[str, Any]]] = {}
        for r in conn.execute("SELECT r.*, c.kind, c.title FROM registrations r JOIN courses c ON "
                              "c.course_id = r.course_id WHERE r.term_id = ?", (term["term_id"],)):
            regs_now.setdefault(r["user_id"], []).append(dict(r))
    now_txt = datetime.datetime.combine(day, datetime.time(8, 0)).isoformat(sep=" ", timespec="seconds")

    # ---------------------------------------------------------------- history
    struggling = set(rng.sample([s["user_id"] for s in students if not s["username"].startswith("s" + str(this_year % 100))],
                                k=min(3, len(students))))
    history_terms: Dict[int, Set[str]] = {}
    with db._lock:
        conn.execute("BEGIN")
        try:
            for st in students:
                uid = st["user_id"]
                program = get_program(st["program"])
                plan = full_plan(program.code)
                where = {c[0]: key for key, rows in plan.items() for c in rows}
                done = {r["course_code"]: r["grade"] for r in conn.execute(
                    "SELECT course_code, grade FROM completed_courses WHERE user_id = ?", (uid,))}
                if not done:
                    continue
                entry = _entry_year(st["username"], this_year, program.year_of_study(set(done)))
                current_code = term["code"]
                rows = []
                for code, grade in done.items():
                    key = where.get(code)
                    if key:
                        tcode = f"{entry + key[0] - 1}-{key[1]}"
                    else:
                        tcode = ""
                    if not tcode or tcode >= current_code:
                        tcode = ""
                    rows.append([code, grade, tcode])
                finished = sorted({r[2] for r in rows if r[2]})
                last = finished[-1] if finished else f"{this_year - 1}-2"
                for r in rows:
                    r[2] = r[2] or last
                if uid in struggling:
                    blocked = set()
                    for reg in regs_now.get(uid, []):
                        c = lookup(reg["course_code"], program)
                        blocked |= set(c.prereqs if c else ())
                    for r in rows:
                        # failed the courses nothing else depends on; scraped through the rest
                        fail = r[0] not in blocked and not program.unlocks(r[0])
                        r[1] = "F" if fail else rng.choice(LOW_GRADES)
                    for r in rows:
                        if r[1] == "F":
                            conn.execute("DELETE FROM completed_courses WHERE user_id = ? AND course_code = ?",
                                         (uid, r[0]))
                        else:
                            conn.execute("UPDATE completed_courses SET grade = ? WHERE user_id = ? AND course_code = ?",
                                         (r[1], uid, r[0]))
                    counts["warnings"] += 1
                elif rng.random() < 0.35:
                    # not everyone is a straight-A student
                    order = [g for g, _lo, _p in GRADE_SCALE]
                    for r in rows:
                        if r[1] in order and rng.random() < 0.6:
                            r[1] = order[min(order.index(r[1]) + rng.choice((1, 2, 3)), len(order) - 2)]
                            conn.execute("UPDATE completed_courses SET grade = ? WHERE user_id = ? AND course_code = ?",
                                         (r[1], uid, r[0]))
                for code, grade, tcode in rows:
                    course = lookup(code, program)
                    cr = course.credits if course else credits_of(code)
                    title = course.title if course else ""
                    conn.execute(
                        "INSERT OR IGNORE INTO sis_grades (user_id, term_code, term_name, course_code, title, credits, "
                        "total, grade, status, source, updated_at, published_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Published', 'History', ?, ?)",
                        (uid, tcode, term_name_for(tcode), code, title, cr, _total_for(grade, rng), grade,
                         now_txt, now_txt))
                    counts["history"] += 1
                    history_terms.setdefault(uid, set()).add(tcode)
                # a repeated course: failed once, passed the next regular term
                if uid not in struggling and rng.random() < 0.08 and len(finished) >= 2:
                    first = [r for r in rows if r[2] == finished[0] and r[2] != last]
                    if first:
                        code, grade, tcode = rng.choice(first)
                        y, n = (int(x) for x in tcode.split("-"))
                        retake = f"{y}-2" if n == 1 else f"{y + 1}-1"
                        if retake < current_code:
                            conn.execute("UPDATE sis_grades SET term_code = ?, term_name = ? WHERE user_id = ? AND "
                                         "term_code = ? AND course_code = ?",
                                         (retake, term_name_for(retake), uid, tcode, code))
                            course = lookup(code, program)
                            conn.execute(
                                "INSERT OR IGNORE INTO sis_grades (user_id, term_code, term_name, course_code, title, "
                                "credits, total, grade, status, source, updated_at, published_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, 'F', 'Published', 'History', ?, ?)",
                                (uid, tcode, term_name_for(tcode), code, course.title if course else "",
                                 course.credits if course else 3, _total_for("F", rng), now_txt, now_txt))
                            history_terms[uid].add(retake)
                # an old withdrawal
                if rng.random() < 0.05 and finished:
                    tcode = rng.choice(finished)
                    conn.execute(
                        "INSERT OR IGNORE INTO sis_grades (user_id, term_code, term_name, course_code, title, credits, "
                        "grade, status, source, updated_at, published_at) "
                        "VALUES (?, ?, ?, 'BUS 381', 'Entrepreneurship', 2, 'W', 'Published', 'History', ?, ?)",
                        (uid, tcode, term_name_for(tcode), now_txt, now_txt))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    # ------------------------------------------------------------ fees
    cats = list(FEE_CATEGORIES)
    with db._lock:
        for st in students:
            roll = rng.random()
            cat = cats[0] if roll < 0.75 else cats[1] if roll < 0.95 else cats[2]
            conn.execute("INSERT OR REPLACE INTO sis_fee_profiles (user_id, category) VALUES (?, ?)",
                         (st["user_id"], cat))
            st["category"] = cat
        # past terms: charged and paid in full before the due date
        for st in students:
            uid = st["user_id"]
            rate = FEE_CATEGORIES[st["category"]]
            for tcode in sorted(history_terms.get(uid, ())):
                credits = conn.execute("SELECT COALESCE(SUM(credits), 0) FROM sis_grades WHERE user_id = ? AND "
                                       "term_code = ?", (uid, tcode)).fetchone()[0]
                dates = _term_dates(tcode)
                due = dates["due"].isoformat()
                made = (dates["start"] - datetime.timedelta(days=20)).isoformat() + " 09:00:00"
                lines = [("Fees", "Student services and e-services fee", SERVICE_FEE)]
                if rate["tuition"]:
                    lines.append(("Tuition", f"Tuition, {credits} credit hours x {money(rate['tuition'])}",
                                  credits * rate["tuition"]))
                    if rate["scholarship"]:
                        lines.append(("Scholarship", "University scholarship", -credits * rate["tuition"]))
                if rng.random() < 0.3:
                    lines.append(("Fees", "Lab and materials fee, 1 lab course", LAB_FEE))
                total = 0.0
                for cat, text, amount in lines:
                    conn.execute("INSERT INTO sis_charges (user_id, term_code, category, description, amount, due_date, "
                                 "auto, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                                 (uid, tcode, cat, f"{term_name_for(tcode)}: {text}", round(amount, 2), due, made))
                    total += amount
                    counts["charges"] += 1
                if total > 0:
                    paid_on = dates["start"] - datetime.timedelta(days=rng.randint(0, 15))
                    method = rng.choice(["Mada card", "Mada card", "Apple Pay", "SADAD bill", "Visa / Mastercard"])
                    ref = f"card ending {rng.randint(1000, 9999)}" if "card" in method.lower() else (
                        f"SADAD bill {rng.randint(10 ** 9, 10 ** 10 - 1)}" if method == "SADAD bill" else "")
                    cur = conn.execute("INSERT INTO sis_payments (user_id, amount, method, reference, paid_at) "
                                       "VALUES (?, ?, ?, ?, ?)", (uid, round(total, 2), method, ref,
                                                                  f"{paid_on.isoformat()} {rng.randint(8, 22):02d}:"
                                                                  f"{rng.randint(0, 59):02d}:00"))
                    conn.execute("UPDATE sis_payments SET receipt_no = ? WHERE payment_id = ?",
                                 (f"RC{paid_on:%y}{cur.lastrowid:06d}", cur.lastrowid))
                    counts["payments"] += 1
    # this term: assessed from registrations; most paid, some partly, a few not at all
    due_now = sis.periods(term["term_id"])["add_drop"][1]
    for st in students:
        uid = st["user_id"]
        if not regs_now.get(uid):
            continue
        total = sis.assess_term(st, term["term_id"])
        roll = rng.random()
        with db._lock:
            if total <= 0:
                continue
            if roll < 0.92:
                amount = total
            elif roll < 0.97:
                amount = round(total * rng.choice([0.25, 0.5]), 2)
            else:
                amount = 0
            if amount:
                paid_on = due_now - datetime.timedelta(days=rng.randint(0, 20))
                cur = conn.execute("INSERT INTO sis_payments (user_id, amount, method, reference, paid_at) "
                                   "VALUES (?, ?, ?, ?, ?)", (uid, amount, "Mada card", f"card ending "
                                                              f"{rng.randint(1000, 9999)}",
                                                              f"{paid_on.isoformat()} 10:15:00"))
                conn.execute("UPDATE sis_payments SET receipt_no = ? WHERE payment_id = ?",
                             (f"RC{paid_on:%y}{cur.lastrowid:06d}", cur.lastrowid))
                counts["payments"] += 1
            if amount < total and day > due_now:
                conn.execute("INSERT INTO sis_charges (user_id, term_code, category, description, amount, due_date, "
                             "auto, created_at) VALUES (?, ?, 'Fine', ?, 100, ?, 0, ?)",
                             (uid, term["code"], f"{term['name']}: Late payment fee",
                              (due_now + datetime.timedelta(days=14)).isoformat(),
                              (due_now + datetime.timedelta(days=1)).isoformat() + " 00:05:00"))
                counts["holds"] += 1
    # a few library fines and parking permits
    for st in rng.sample(students, k=min(12, len(students))):
        with db._lock:
            text, amount = rng.choice([("Library: overdue book fine", 30), ("Parking permit, Zone C", 300),
                                       ("Student ID card replacement", 50)])
            conn.execute("INSERT INTO sis_charges (user_id, term_code, category, description, amount, due_date, auto, "
                         "created_at) VALUES (?, ?, 'Other', ?, ?, ?, 0, ?)",
                         (st["user_id"], term["code"], text, amount,
                          (day + datetime.timedelta(days=rng.randint(5, 25))).isoformat(),
                          (day - datetime.timedelta(days=rng.randint(1, 20))).isoformat() + " 11:00:00"))
            counts["charges"] += 1

    # ------------------------------------------------- next term registration
    if next_term:
        early = [s for s in students if regs_now.get(s["user_id"]) and not sis.holds(s, day) and rng.random() < 0.45]
        for st in early:
            res = advisor.register_plan_term(st, next_term["term_id"], 18)
            counts["next_term"] += len(res.registered)
            if res.registered:
                sis.assess_term(st, next_term["term_id"])
        # the busiest sections fill up and get a waitlist
        with db._lock:
            busiest = conn.execute(
                "SELECT course_id, course_code, COUNT(*) AS n FROM registrations WHERE term_id = ? "
                "GROUP BY course_id, course_code ORDER BY n DESC, course_id LIMIT 6", (next_term["term_id"],)).fetchall()
        registered_next = {s["user_id"] for s in early}
        for b in busiest:
            wanting = [s for s in students if s["user_id"] not in registered_next and regs_now.get(s["user_id"])
                       and b["course_code"] in advisor.eligible(s, next_term["term_id"])]
            with db._lock:
                conn.execute("INSERT OR REPLACE INTO sis_seat_limits (course_id, seat_limit) VALUES (?, ?)",
                             (b["course_id"], b["n"]))
            for st in wanting[: rng.randint(2, 5)]:
                with db._lock:
                    conn.execute("INSERT INTO sis_waitlist (user_id, course_id, term_id, course_code, added_at) "
                                 "VALUES (?, ?, ?, ?, ?)", (st["user_id"], b["course_id"], next_term["term_id"],
                                                            b["course_code"],
                                                            (datetime.datetime.combine(day, datetime.time(7, 0))
                                                             - datetime.timedelta(hours=rng.randint(1, 30)))
                                                            .isoformat(sep=" ", timespec="seconds")))
                counts["waitlisted"] += 1

    # ------------------------------------------------- this term's grades
    with db._lock:
        sections = [dict(r) for r in conn.execute(
            "SELECT c.course_id, c.course_code, c.instructor FROM courses c WHERE c.term_id = ? AND "
            "EXISTS (SELECT 1 FROM registrations r WHERE r.course_id = c.course_id) ORDER BY c.course_id",
            (term["term_id"],))]
    registrar = {"user_id": sis._any_registrar_id()} if sis._any_registrar_id() else None
    for sec in sections:
        roll = rng.random()
        if roll > 0.3 or registrar is None:
            continue
        for row in sis.roster(registrar, sec["course_id"]):
            total = max(35.0, min(100.0, rng.gauss(79, 10)))
            sis.enter_grade(registrar, sec["course_id"], row["user_id"], round(total, 1))
        if roll < 0.1:
            counts["submitted_grades"] += sis.submit_grades(registrar, sec["course_id"])
        else:
            counts["draft_grades"] += 1
    with db._lock:
        # instructors entered them, not the registrar
        for sec in sections:
            uid = sis.instructor_of(term["term_id"], sec["course_code"])
            if uid:
                conn.execute("UPDATE sis_grades SET entered_by = ? WHERE course_id = ?", (uid[0], sec["course_id"]))

    # ------------------------------------------------------------- requests
    with_courses = [s for s in students if regs_now.get(s["user_id"])]
    for i, (kind, needs_course, reason, attachment) in enumerate(REQUEST_SAMPLES * 3):
        st = rng.choice(with_courses)
        course = rng.choice(regs_now[st["user_id"]])["course_code"] if needs_course else ""
        details = ""
        if kind == "Change of program":
            details = rng.choice([p for p in ("AI", "CS", "CYS", "CIS") if p != st["program"]])
        try:
            rid = sis.submit_request(st, kind, reason, term["term_id"], course, details, attachment, day)
        except Exception:
            continue
        counts["requests"] += 1
        submitted = datetime.datetime.combine(day - datetime.timedelta(days=rng.randint(1, 25)),
                                              datetime.time(rng.randint(8, 21), rng.randint(0, 59)))
        with db._lock:
            conn.execute("UPDATE sis_requests SET submitted_at = ? WHERE request_id = ?",
                         (submitted.isoformat(sep=" ", timespec="seconds"), rid))
        # about half are decided already (but keep withdrawals and program changes open for the demo)
        if i % 2 == 0 and kind not in ("Course withdrawal", "Term withdrawal", "Change of program") and registrar:
            approve = rng.random() < 0.75
            req = {"request_id": rid}
            sis.decide(registrar, req["request_id"], approve, rng.choice(DECISION_NOTES[approve]), day)
            with db._lock:
                decided = submitted + datetime.timedelta(days=rng.randint(1, 4), hours=rng.randint(1, 6))
                route = conn.execute("SELECT route, course_code FROM sis_requests WHERE request_id = ?",
                                     (rid,)).fetchone()
                by = sis.instructor_of(term["term_id"], route["course_code"]) if route["route"] == "Instructor" else []
                registrar_row = conn.execute("SELECT user_id FROM users WHERE username = 'registrar'").fetchone()
                decider = by[0] if by else (registrar_row[0] if registrar_row else registrar["user_id"])
                stamp = min(decided, datetime.datetime.combine(day, datetime.time(7, 0)))
                conn.execute("UPDATE sis_requests SET decided_at = ?, decided_by = ? WHERE request_id = ?",
                             (stamp.isoformat(sep=" ", timespec="seconds"), decider, rid))

    # ---------------------------------------------------------------- exams
    report = sis.generate_exams(None, term["term_id"], publish=True)
    counts["exams"] = report.placed
    with db._lock:
        conn.execute("UPDATE sis_notifications SET is_read = 1 WHERE created_at < ?", (now_txt,))
        conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, 0, ?)",
            ("SIS_IMPORT", f"Student records: {counts['history']} past grades, {counts['charges']} charges, "
                           f"{counts['requests']} requests, {counts['exams']} final exams."))
    return counts
