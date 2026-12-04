"""Campus population: faculty, students, enrolments and room activity.

Turns the sample install into something that looks like a running university
system: the instructors of the Blackboard catalogue get accounts, about 180
students across the four CCSIT programs (CS, AI, CIS, CYS) and four years get
a program, a transcript of passed courses, this term's registrations, and a
few weeks of study-room and lab bookings (some cancelled), with sign-in times.

Everything is generated from a fixed seed, so the same database is produced on
every machine. ``populate_campus`` is idempotent: it does nothing when the
population is already there.
"""

import datetime
import random
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .academics import TEACHING_DAYS, AcademicService
from .study_plans import PROGRAM_PLANS, full_plan, is_elective_slot

# Marker account: present once the population has been generated.
MARKER_USERNAME = "registrar"

# Students per program and year of study (year 1 .. year 4).
COHORTS: Dict[str, Tuple[int, int, int, int]] = {
    "CS": (18, 16, 14, 12),
    "AI": (14, 12, 10, 8),
    "CIS": (12, 10, 10, 8),
    "CYS": (12, 10, 10, 8),
}
PROGRAM_DIGIT = {"CS": 1, "AI": 2, "CIS": 3, "CYS": 4}

MALE_NAMES = [
    "Abdullah", "Mohammed", "Ahmed", "Fahad", "Khalid", "Sultan", "Saud", "Faisal", "Omar", "Ali",
    "Hamad", "Nasser", "Turki", "Majed", "Yousef", "Ibrahim", "Abdulaziz", "Rakan", "Bader", "Hussain",
    "Mansour", "Saleh", "Ziyad", "Hassan", "Talal", "Mishary", "Anas", "Salman", "Waleed", "Meshal",
]
FEMALE_NAMES = [
    "Noura", "Sara", "Reem", "Lama", "Huda", "Amal", "Maha", "Hessa", "Shahad", "Jood",
    "Raghad", "Lujain", "Fatimah", "Maryam", "Dana", "Rana", "Areej", "Ghada", "Najla", "Wejdan",
    "Haya", "Layan", "Razan", "Abeer", "Dalal", "Munira", "Atheer", "Bushra", "Yara", "Asma",
]
FAMILY_NAMES = [
    "Alqahtani", "Alotaibi", "Alshammari", "Aldossary", "Alzahrani", "Alghamdi", "Almutairi", "Alanazi",
    "Alharbi", "Alsubaie", "Alshehri", "Albuainain", "Alhajri", "Alyami", "Alkhaldi", "Almarri",
    "Alnaimi", "Alsahli", "Aljaber", "Almulhim", "Alomair", "Alhashim", "Alnemer", "Alsaif",
    "Albaqshi", "Alramadhan", "Almubarak", "Alkhalifa", "Alabdulqader", "Alrashed",
]

GRADES = ["A+", "A+", "A", "A", "A", "B+", "B+", "B+", "B", "B", "B", "C+", "C+", "C", "D+"]

STUDENT_PURPOSES = [
    "{code} study group", "{code} assignment work", "{code} exam revision", "{code} lab report",
    "{code} project meeting", "Peer tutoring: {code}", "{code} quiz preparation",
]
SENIOR_PURPOSES = [
    "Graduation project sprint", "Graduation project supervisor meeting", "Capstone demo rehearsal",
    "Senior project code review", "Kaggle competition team session", "Hackathon preparation",
]
FACULTY_PURPOSES = [
    "Office hours", "{code} make-up lab", "{code} tutorial session", "Research group meeting",
    "{code} midterm review", "Thesis supervision", "Department committee meeting",
]
STAFF = [
    # (username, full name, role)
    # Staff accounts share the demo password, so none of them gets admin rights.
    (MARKER_USERNAME, "Registrar Office (CCSIT)", "Faculty"),
    ("it.helpdesk", "IT Help Desk (CCSIT)", "Faculty"),
    ("lab.supervisor", "Eng. Mohammed Alyami (Lab Supervisor)", "Faculty"),
]


def _username(given: str, family: str, taken: set) -> str:
    base = (given[0] + family).lower().replace(" ", "")[:28]
    name, n = base, 2
    while name in taken:
        name, n = f"{base}{n}", n + 1
    taken.add(name)
    return name


def is_populated(db) -> bool:
    with db._lock:
        return db.conn.execute("SELECT 1 FROM users WHERE username = ?", (MARKER_USERNAME,)).fetchone() is not None


def has_sample_rooms(db) -> bool:
    """True when the sample rooms are loaded (a demo install)."""
    with db._lock:
        rooms = db.conn.execute("SELECT COUNT(*) FROM facilities WHERE room_code IN ('LAB-A101', 'SR-D301')").fetchone()[0]
    return rooms == 2


def upgrade_sample_install(db) -> Dict[str, int]:
    """Gives a demo database made by an earlier version its courses and population."""
    if not has_sample_rooms(db):
        return {}
    if is_populated(db):
        # Sample installs from before the Security Center get a sign-in history,
        # and ones from before the teaching portal get office hours and faculty profiles.
        from .security_seed import seed_sign_in_history
        from .teaching import seed_sample_offer, seed_sample_teaching

        counts = seed_sign_in_history(db)
        counts = dict(counts or {}, office_hours=seed_sample_teaching(db))
        seed_sample_offer(db)

        from .sis_seed import seed_sis

        counts.update(seed_sis(db))
        return counts
    with db._lock:
        courses = db.conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
    if not courses:
        AcademicService(db).load_sample_courses()
    return populate_campus(db)


def populate_campus(db, today: Optional[datetime.date] = None, seed: int = 305) -> Dict[str, int]:
    """Adds faculty, students, transcripts, registrations and bookings. Returns counts."""
    if is_populated(db):
        return {}
    from .database import _demo_password_hash

    day = today or datetime.date.today()
    rng = random.Random(seed)
    academics = AcademicService(db)
    academics.ensure_terms(day)
    term = academics.default_term(day)
    pw = _demo_password_hash()
    counts = {"faculty": 0, "students": 0, "registrations": 0, "completed": 0, "bookings": 0, "cancelled": 0}

    with db._lock:
        conn = db.conn
        taken = {r[0] for r in conn.execute("SELECT username FROM users")}
        known_names = {r[0] for r in conn.execute("SELECT full_name FROM users")}

        def add_user(username: str, full_name: str, role: str) -> int:
            taken.add(username)
            conn.execute(
                "INSERT OR IGNORE INTO users (username, full_name, role, password_hash, must_change_password) "
                "VALUES (?, ?, ?, ?, 1)", (username, full_name, role, pw))
            return conn.execute("SELECT user_id FROM users WHERE username = ?", (username,)).fetchone()[0]

        conn.execute("BEGIN")
        try:
            # --- staff and faculty: every instructor named in the course catalogue
            for username, full_name, role in STAFF:
                add_user(username, full_name, role)
            faculty_ids: Dict[str, int] = {}
            for (name,) in conn.execute(
                    "SELECT DISTINCT instructor FROM courses WHERE instructor != '' ORDER BY instructor").fetchall():
                for one in name.split(", "):
                    if one in faculty_ids:
                        continue
                    parts = one.replace("Dr. ", "").replace("Eng. ", "").split()
                    if len(parts) < 2:
                        continue
                    if one in known_names:
                        faculty_ids[one] = conn.execute("SELECT user_id FROM users WHERE full_name = ?", (one,)).fetchone()[0]
                        continue
                    faculty_ids[one] = add_user(_username(parts[0], parts[-1], taken), one, "Faculty")
                    counts["faculty"] += 1

            # --- students
            sections: Dict[str, List[Dict[str, Any]]] = {}
            meetings: Dict[int, List[Tuple[int, str]]] = {}
            if term:
                for r in conn.execute("SELECT course_id, course_code, section FROM courses WHERE term_id = ? "
                                      "ORDER BY course_code, section", (term["term_id"],)):
                    sections.setdefault(r["course_code"], []).append(dict(r))
                for r in conn.execute("SELECT course_id, weekday, time_slot FROM course_meetings WHERE term_id = ?",
                                      (term["term_id"],)):
                    meetings.setdefault(r["course_id"], []).append((r["weekday"], r["time_slot"]))
            term_no = term["term_number"] if term else 1
            this_year = int(term["academic_year"][:4]) if term else day.year

            students: List[Dict[str, Any]] = []
            for program, per_year in COHORTS.items():
                plan = full_plan(program)
                for year_idx, n in enumerate(per_year):
                    year = year_idx + 1
                    entry = this_year - year_idx
                    for i in range(n):
                        female = rng.random() < 0.45
                        given = rng.choice(FEMALE_NAMES if female else MALE_NAMES)
                        family = rng.choice(FAMILY_NAMES)
                        sid = f"{entry % 100:02d}{PROGRAM_DIGIT[program]}{year}{i + 1:03d}"
                        username = f"s{sid}"
                        if username in taken:
                            continue
                        uid = add_user(username, f"{given} {family}", "Student")
                        conn.execute("INSERT OR REPLACE INTO student_programs (user_id, program) VALUES (?, ?)",
                                     (uid, program))
                        counts["students"] += 1
                        students.append({"user_id": uid, "program": program, "year": year})

                        # Transcript: every plan course of the semesters already finished.
                        done_sems = [k for k in plan if (k[0], k[1]) < (year, term_no) and k[1] in (1, 2)]
                        for key in done_sems:
                            for code, *_rest in plan[key]:
                                if is_elective_slot(code):
                                    continue
                                conn.execute("INSERT OR IGNORE INTO completed_courses (user_id, course_code, grade) "
                                             "VALUES (?, ?, ?)", (uid, code, rng.choice(GRADES)))
                                counts["completed"] += 1

                        # This term: the semester's courses, all in one section block so they never clash.
                        taken_slots: set = set()
                        block = rng.randrange(2)
                        for code, *_rest in plan.get((year, term_no), []):
                            secs = sections.get(code)
                            if not secs:
                                continue
                            sec = secs[block % len(secs)]
                            slots = set(meetings.get(sec["course_id"], []))
                            if slots & taken_slots:
                                alt = [s for s in secs if not (set(meetings.get(s["course_id"], [])) & taken_slots)]
                                if not alt:
                                    continue
                                sec = alt[0]
                                slots = set(meetings.get(sec["course_id"], []))
                            taken_slots |= slots
                            conn.execute("INSERT OR IGNORE INTO registrations (user_id, course_id, term_id, course_code) "
                                         "VALUES (?, ?, ?, ?)", (uid, sec["course_id"], term["term_id"], code))
                            counts["registrations"] += 1

            # Recent sign-ins for most accounts.
            now = datetime.datetime.combine(day, datetime.time(9, 0))
            for (uid,) in conn.execute("SELECT user_id FROM users WHERE last_login IS NULL").fetchall():
                if rng.random() < 0.85:
                    seen = now - datetime.timedelta(days=rng.randint(0, 20), minutes=rng.randint(0, 600))
                    conn.execute("UPDATE users SET last_login = ? WHERE user_id = ?",
                                 (seen.isoformat(sep=" ", timespec="seconds"), uid))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    counts.update(_seed_bookings(db, rng, day, students, faculty_ids))
    from .security_seed import seed_sign_in_history

    counts.update(seed_sign_in_history(db, seed=seed))
    # Teaching portal: student IDs/emails, faculty titles, offices and office hours, one sample offer.
    from .people import ensure_schema
    from .teaching import seed_sample_offer, seed_sample_teaching

    ensure_schema(db)
    counts["office_hours"] = seed_sample_teaching(db, seed=seed)
    seed_sample_offer(db)

    from .sis_seed import seed_sis

    counts.update(seed_sis(db, today=day, seed=seed))
    with db._lock:
        db.conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, 0, ?)",
            ("CAMPUS_IMPORT", f"Imported {counts['students']} students, {counts['faculty']} faculty, "
                              f"{counts['registrations']} registrations from the registrar."))
    return counts


def _seed_bookings(db, rng: random.Random, day: datetime.date, students: Sequence[Dict[str, Any]],
                   faculty_ids: Dict[str, int]) -> Dict[str, int]:
    """Three weeks of history and ten days ahead of study-room and lab bookings."""
    conn = db.conn
    with db._lock:
        rooms = [dict(r) for r in conn.execute(
            "SELECT facility_id, room_code, facility_type FROM facilities WHERE is_active = 1")]
        regs: Dict[int, List[str]] = {}
        for r in conn.execute("SELECT user_id, course_code FROM registrations"):
            regs.setdefault(r["user_id"], []).append(r["course_code"])
        teaches: Dict[int, List[str]] = {}
        for r in conn.execute("SELECT instructor, course_code FROM courses"):
            uid = faculty_ids.get(r["instructor"])
            if uid:
                teaches.setdefault(uid, []).append(r["course_code"])
    slots = db.get_time_slots()
    if not rooms or not slots or not students:
        return {"bookings": 0, "cancelled": 0}

    made: List[Tuple[int, int]] = []
    busy: set = set()           # (user, date, slot): nobody is in two rooms at once
    for offset in range(-21, 11):
        d = day + datetime.timedelta(days=offset)
        if d.weekday() not in TEACHING_DAYS:
            continue
        for room in rooms:
            share = 0.55 if room["facility_type"] == "Study Room" else 0.3
            for slot in slots:
                if rng.random() > share:
                    continue
                if rng.random() < 0.2 and teaches:
                    uid = rng.choice(list(teaches))
                    code = rng.choice(teaches[uid])
                    purpose = rng.choice(FACULTY_PURPOSES).format(code=code)
                else:
                    st = rng.choice(students)
                    uid = st["user_id"]
                    if st["year"] == 4 and rng.random() < 0.4:
                        purpose = rng.choice(SENIOR_PURPOSES)
                    else:
                        code = rng.choice(regs.get(uid) or ["CS"])
                        purpose = rng.choice(STUDENT_PURPOSES).format(code=code)
                key = (uid, d, slot)
                if key in busy:
                    continue
                ok, msg = db.create_booking(room["facility_id"], uid, d.isoformat(), slot, purpose)
                if ok:
                    busy.add(key)
                    made.append((int(msg.split("#")[1].split()[0]), uid))
    cancelled = 0
    for booking_id, uid in made:
        if rng.random() < 0.08:
            ok, _ = db.cancel_booking(booking_id, uid, "Student")
            cancelled += ok
    return {"bookings": len(made), "cancelled": cancelled}
