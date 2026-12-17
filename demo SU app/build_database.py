#!/usr/bin/env python3
"""
build_database.py - builds smart_university.db for Smart University Resource Optimizer v2.0

Creates a full sample database with the exact v2 schema (taken from the app itself):
  users (~300) · facilities (25 + 1 under maintenance) · facility_software · time_slots (5)
  bookings (~3,000 over 8 weeks back and 3 weeks ahead) · audit_logs (written by the real triggers)
  security_events (sign-ins, failures, lockouts, rejected bookings, refused searches) · login_sessions

All people other than the six team members are fictional.

  python build_database.py                      writes smart_university.db and smart_university.sql
  python build_database.py --out other.db       another file name
Needs Smart_University_Resource_Optimizer.py in the same folder.
"""
import datetime as dt
import os
import random
import secrets
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from Smart_University_Resource_Optimizer import SCHEMA, AuthService  # noqa: E402

RNG = random.Random(2026)
TODAY = dt.date.today()
NOW = dt.datetime.now().replace(microsecond=0)
START = TODAY - dt.timedelta(weeks=8)
END = TODAY + dt.timedelta(weeks=3)
WORKDAYS = (6, 0, 1, 2, 3)                      # Sun-Thu

PASSWORDS = {"admin": "Admin2026", "team": "Team2026", "faculty": "Faculty2026", "student": "Student2026"}

EXTRA = """
CREATE TABLE IF NOT EXISTS login_sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    ended_at TEXT,
    end_reason TEXT,
    device TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON login_sessions(user_id, started_at);
CREATE TABLE IF NOT EXISTS security_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_bookings_date ON bookings(booking_date, status);
CREATE INDEX IF NOT EXISTS idx_bookings_user ON bookings(user_id, booking_date);
CREATE INDEX IF NOT EXISTS idx_secevents_time ON security_events(occurred_at);
CREATE INDEX IF NOT EXISTS idx_audit_booking ON audit_logs(booking_id);
"""

SLOTS = [("08:00 - 10:00", "08:00", "10:00"), ("10:00 - 12:00", "10:00", "12:00"), ("12:00 - 14:00", "12:00", "14:00"),
         ("14:00 - 16:00", "14:00", "16:00"), ("16:00 - 18:00", "16:00", "18:00")]

# code, name, type, building, capacity, gpu, vram, panel, ram, software, popularity, active
FACILITIES = [
    ("LAB-A101", "Deep Learning & Vision Lab", "AI Research Lab", "CCSIT Building A", 28, "NVIDIA RTX 4090", 24, "IPS", 64, "Python, PyTorch, TensorFlow, CUDA 12, OpenCV, Jupyter, VS Code", 1.35, 1),
    ("LAB-A102", "Data Science & NLP Studio", "AI Research Lab", "CCSIT Building A", 32, "NVIDIA RTX 4080", 16, "IPS", 32, "Python, LangChain, Scikit-learn, Pandas, Jupyter, MySQL Workbench", 1.25, 1),
    ("LAB-A103", "Robotics Perception Lab", "AI Research Lab", "CCSIT Building A", 20, "NVIDIA RTX A5000", 24, "IPS", 64, "Python, ROS2, PyTorch, OpenCV, Gazebo, MATLAB", 0.9, 1),
    ("LAB-A104", "HPC & Parallel Computing Lab", "AI Research Lab", "CCSIT Building A", 24, "NVIDIA RTX 4090", 24, "IPS", 128, "Python, CUDA 12, OpenMP, MPI, C++, Docker", 0.85, 1),
    ("LAB-A105", "AI Research Studio", "AI Research Lab", "CCSIT Building A", 16, "NVIDIA RTX A6000", 48, "OLED", 128, "Python, PyTorch, TensorFlow, JAX, CUDA 12, Jupyter", 1.1, 1),
    ("LAB-B201", "Graphics, UI/UX & Media Lab", "Computer Lab", "CCSIT Building B", 25, "NVIDIA RTX 4070 Ti", 12, "OLED", 32, "Figma, Blender, Adobe Suite, Python, PyQt5, Unity", 1.0, 1),
    ("LAB-B202", "Game Development Lab", "Computer Lab", "CCSIT Building B", 30, "NVIDIA RTX 4080", 16, "OLED", 32, "Unity, Unreal Engine, Blender, C#, Visual Studio", 0.95, 1),
    ("LAB-B204", "Software Engineering & DB Lab", "Computer Lab", "CCSIT Building B", 40, "NVIDIA RTX 3060", 12, "IPS", 32, "Python, MySQL 8.0, SQLAlchemy, PlantUML, Git, PyCharm, VS Code", 1.15, 1),
    ("LAB-B205", "Information Systems & Business Lab", "Computer Lab", "CCSIT Building B", 40, "NVIDIA GTX 1660", 6, "IPS", 16, "Python, MySQL 8.0, Power BI, SAP ERP Client, Office 365", 0.8, 1),
    ("LAB-B206", "Mobile App Development Lab", "Computer Lab", "CCSIT Building B", 35, "NVIDIA RTX 3060", 12, "IPS", 32, "Android Studio, Flutter, Kotlin, Swift, Firebase, VS Code", 0.9, 1),
    ("LAB-C105", "General Programming & Testing Lab", "Computer Lab", "CCSIT Building C", 45, "NVIDIA GTX 1660", 6, "TN", 16, "Python, Java, C++, pytest, Git, Eclipse", 1.05, 1),
    ("LAB-C106", "Cybersecurity & Networks Lab", "Computer Lab", "CCSIT Building C", 40, "NVIDIA RTX 3060", 12, "IPS", 32, "Kali Linux, Wireshark, Cisco Packet Tracer, VirtualBox, Python", 1.0, 1),
    ("LAB-C107", "Cloud & DevOps Lab", "Computer Lab", "CCSIT Building C", 36, "NVIDIA RTX 3070", 8, "IPS", 32, "Docker, Kubernetes, Terraform, AWS CLI, Git, Python", 0.75, 1),
    ("LAB-C108", "Operating Systems Lab", "Computer Lab", "CCSIT Building C", 40, "NVIDIA RTX 3050", 8, "TN", 16, "Ubuntu, GCC, C, pthreads, VirtualBox, GDB", 0.85, 1),
    ("LAB-C110", "Programming Lab 2", "Computer Lab", "CCSIT Building C", 48, "NVIDIA GTX 1660", 6, "TN", 16, "Python, Java, C++, Git, VS Code", 0.9, 1),
    ("SR-D301", "Senior Project Room 1", "Study Room", "CCSIT Building D", 10, "NVIDIA RTX 3050", 8, "IPS", 16, "Smart Board, Python, MySQL Client, PlantUML, Office 365", 1.3, 1),
    ("SR-D302", "Quiet Study & Code Review Pod", "Study Room", "CCSIT Building D", 8, "Integrated Graphics", 4, "IPS", 16, "Dual 4K Monitors, Git, VS Code, Zoom Rooms", 1.2, 1),
    ("SR-D303", "Senior Project Room 2", "Study Room", "CCSIT Building D", 12, "NVIDIA RTX 3060", 12, "IPS", 32, "Smart Board, Python, PyTorch, Git, Office 365", 1.25, 1),
    ("SR-D304", "Group Study Room", "Study Room", "CCSIT Building D", 6, "Integrated Graphics", 4, "IPS", 16, "Smart Board, Office 365, Zoom Rooms", 1.1, 1),
    ("SR-D305", "Thesis Writing Room", "Study Room", "CCSIT Building D", 8, "Integrated Graphics", 4, "OLED", 16, "LaTeX, Zotero, Office 365, Grammarly", 0.8, 1),
    ("HW-E110", "Embedded & IoT Robotics Workshop", "Hardware Workshop", "CCSIT Building E", 20, "NVIDIA RTX A4000", 16, "IPS", 32, "ROS2, Python, Arduino IDE, Oscilloscopes, MATLAB", 0.85, 1),
    ("HW-E111", "Digital Logic & Electronics Lab", "Hardware Workshop", "CCSIT Building E", 30, "Integrated Graphics", 4, "TN", 16, "Logisim, Multisim, Quartus Prime, Oscilloscopes", 0.7, 1),
    ("HW-E112", "Computer Architecture Lab", "Hardware Workshop", "CCSIT Building E", 30, "NVIDIA RTX 3050", 8, "IPS", 16, "MARS MIPS, Logisim, Verilog, GCC, Python", 0.7, 1),
    ("LH-F001", "Lecture Hall F1", "Lecture Hall", "CCSIT Building F", 120, "Integrated Graphics", 4, "IPS", 16, "Projector, Lecture Capture, Office 365, Zoom Rooms", 0.9, 1),
    ("LH-F002", "Lecture Hall F2", "Lecture Hall", "CCSIT Building F", 90, "Integrated Graphics", 4, "IPS", 16, "Projector, Lecture Capture, Office 365, Zoom Rooms", 0.85, 1),
    ("LAB-C109", "Legacy Programming Lab (renovation)", "Computer Lab", "CCSIT Building C", 30, "NVIDIA GTX 1050", 2, "TN", 8, "Python, Java", 0.0, 0),
]

MALE = ["Abdullah", "Mohammed", "Fahad", "Faisal", "Khalid", "Omar", "Saud", "Sultan", "Nawaf", "Turki", "Yousef", "Ali", "Hamad", "Majed",
        "Rakan", "Meshal", "Bandar", "Ziyad", "Saad", "Abdulaziz", "Ibrahim", "Hussain", "Waleed", "Nasser", "Ahmed", "Talal", "Mansour", "Raed"]
FEMALE = ["Noura", "Sara", "Reem", "Lama", "Dana", "Hessa", "Maha", "Amal", "Ghada", "Shahad", "Razan", "Joud", "Layan", "Lujain", "Haya",
          "Dalal", "Ruba", "Nada", "Wejdan", "Asma", "Fatimah", "Maryam", "Rawan", "Alanoud", "Arwa", "Bayan", "Deema", "Hind"]
FAMILY = ["Alqahtani", "Alotaibi", "Alharbi", "Alghamdi", "Alzahrani", "Aldossary", "Alshehri", "Almutairi", "Alanazi", "Alshammari",
          "Alsubaie", "Albuainain", "Alrashed", "Alyami", "Alajmi", "Alhajri", "Almarri", "Albaqshi", "Alkhalifa", "Alsaif", "Alnaim",
          "Almulla", "Alturki", "Aljaber", "Alhassan", "Alnasser", "Alkhaldi", "Alsalem", "Alamri", "Alhussain"]
DEPTS = ["CS", "CIS", "CYS", "AI", "CE"]
COURSES = ["CS 210", "CS 310", "CS 412", "CSC 331", "CSC 305", "ARTI 303", "ARTI 401", "AI 420", "CIS 235", "CIS 320", "CYS 302", "CYS 403",
           "CE 318", "SE 322", "SE 410", "DB 340", "NET 330", "MATH 251", "STAT 238"]
TEAM = [("halhashim", "Hassan Adnan ALHashim"), ("talsugair", "Turki Al Sugair"), ("aalmaghshi", "Anas Almaghshi"),
        ("salsafwan", "Salman Al Safwan"), ("halajmi", "Hilan Alajmi"), ("malkhalb", "Mishary Al-Khalb")]
DEVICES = ["DESKTOP-{} · Windows 11", "LAPTOP-{} · Windows 11", "CCSIT-LAB-{} · Windows 11", "MacBook-Air-{} · macOS", "MacBook-Pro-{} · macOS", "ubuntu-{} · Linux"]
SLOT_PRIOR = [0.42, 0.62, 0.55, 0.47, 0.30]
DAY_FACTOR = {6: 1.0, 0: 1.08, 1: 1.12, 2: 1.05, 3: 0.82, 4: 0.0, 5: 0.06}


def ts(d: dt.datetime) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S")


def rand_time(day: dt.date, h0=7, h1=22) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(RNG.randint(h0, h1 - 1), RNG.randint(0, 59), RNG.randint(0, 59)))


def purpose_for(role: str, ftype: str) -> str:
    c = RNG.choice(COURSES)
    if ftype == "Study Room":
        return RNG.choice([f"{c} study group", "Senior project meeting", f"{c} assignment work", "Graduation project review",
                           "Peer tutoring", "Thesis writing", "Group presentation rehearsal", "Code review session"])
    if ftype == "Lecture Hall":
        return RNG.choice([f"{c} make-up lecture", "Department seminar", f"{c} midterm review", "Guest talk", "Club event", "Senior project showcase"])
    if role == "Faculty":
        return RNG.choice([f"{c} lab session", f"{c} tutorial", f"{c} practical exam", f"{c} make-up lab", "Research group meeting", "Office hours (lab)"])
    return RNG.choice([f"{c} lab report", f"{c} project work", f"{c} assignment", "Model training run", "Senior project development",
                       "Hackathon practice", f"{c} quiz preparation", "Kaggle competition work"])


def build(out: str):
    for p in (out, out + "-wal", out + "-shm"):
        if os.path.exists(p):
            os.remove(p)
    con = sqlite3.connect(out, isolation_level=None)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    con.executescript(EXTRA)
    con.execute("BEGIN")
    con.executemany("INSERT INTO time_slots (label, start_time, end_time) VALUES (?,?,?)", SLOTS)

    # ---- facilities + normalised software ------------------------------------------------
    pop = {}
    for f in FACILITIES:
        cur = con.execute("INSERT INTO facilities (room_code, facility_name, facility_type, building, capacity, gpu_model, gpu_vram_gb, "
                          "display_panel, ram_gb, installed_software, is_active) VALUES (?,?,?,?,?,?,?,?,?,?,?)", f[:10] + (f[11],))
        fid = cur.lastrowid
        con.executemany("INSERT INTO facility_software (facility_id, software) VALUES (?,?)", [(fid, s.strip()) for s in f[9].split(",")])
        if f[11]:
            pop[fid] = (f[10], f[2])

    # ---- users ------------------------------------------------------------------------------
    users = [("admin", "System Administrator", "Administrator", "admin"), ("it.helpdesk", "IT Help Desk (CCSIT)", "Administrator", "admin"),
             ("lab.supervisor", "Eng. Mohammed Alyami (Lab Supervisor)", "Administrator", "admin")]
    users += [(u, n, "Student", "team") for u, n in TEAM]
    used = set()
    for i in range(30):
        g = RNG.random() < 0.45
        first = RNG.choice(FEMALE if g else MALE)
        last = RNG.choice(FAMILY)
        uname = (first[0] + last).lower()
        while uname in used:
            uname += str(RNG.randint(1, 9))
        used.add(uname)
        users.append((uname, f"{'Dr.' if RNG.random() < 0.8 else 'Eng.'} {first} {last}", "Faculty", "faculty"))
    sid = set()
    for i in range(260):
        g = RNG.random() < 0.5
        first = RNG.choice(FEMALE if g else MALE)
        year = RNG.choice([22, 23, 24, 25, 26])
        num = f"s{year}{RNG.randint(1, 4)}{RNG.randint(1, 4)}{RNG.randint(0, 9)}{RNG.randint(0, 9)}{RNG.randint(0, 9)}"
        while num in sid:
            num = num[:-1] + str(RNG.randint(0, 9))
        sid.add(num)
        users.append((num, f"{first} {RNG.choice(FAMILY)}", "Student", "student"))

    def mk(u):
        return AuthService.hash_password(PASSWORDS[u[3]], "b64")
    print(f"Hashing {len(users)} passwords (pbkdf2_sha256, 600,000 iterations)...")
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        hashes = list(ex.map(mk, users))
    uid_role = {}
    newcomers = set(RNG.sample(range(len(users) - 260, len(users)), 12))   # 12 new students must set a password
    for i, (u, h) in enumerate(zip(users, hashes)):
        cur = con.execute("INSERT INTO users (username, full_name, role, password_hash, must_change_password, password_changed_at) VALUES (?,?,?,?,?,?)",
                          (u[0], u[1], u[2], h, 1 if i in newcomers else 0, None if i in newcomers else ts(rand_time(START - dt.timedelta(days=30)))))
        uid_role[cur.lastrowid] = (u[2], u[0], i in newcomers)
    con.execute("INSERT INTO security_settings (key, value) VALUES ('pbkdf2_salt_mode', 'b64')")

    students = [u for u, (r, n, new) in uid_role.items() if r == "Student" and not new]
    faculty = [u for u, (r, _, _) in uid_role.items() if r == "Faculty"]
    team_ids = [u for u, (r, n, _) in uid_role.items() if n in dict(TEAM)]
    heavy = RNG.sample(students, 60) + team_ids * 3          # some students book a lot

    # ---- bookings: generate, then replay in time order so the triggers log chronologically ---
    events = []          # (time, kind, record)
    d = START
    while d <= END:
        df = DAY_FACTOR[d.weekday()]
        ahead = (d - TODAY).days
        decay = 1.0 if ahead <= 0 else max(0.15, 1 - ahead / 24)
        week_trend = 0.85 + 0.3 * ((d - START).days / max(1, (TODAY - START).days)) if ahead <= 0 else 1.15
        for fid, (p, ftype) in pop.items():
            for s, (label, start, _) in enumerate(SLOTS):
                prob = SLOT_PRIOR[s] * df * p * decay * week_trend * (0.55 if ftype == "Lecture Hall" else 1)
                if RNG.random() >= min(0.95, prob):
                    continue
                fac_book = ftype in ("Lecture Hall",) or (ftype != "Study Room" and RNG.random() < 0.38)
                uid = RNG.choice(faculty) if fac_book else RNG.choice(heavy if RNG.random() < 0.5 else students)
                slot_start = dt.datetime.combine(d, dt.time(int(start[:2]), 0))
                lead = dt.timedelta(days=RNG.choice([0, 1, 1, 2, 2, 3, 4, 5, 7, 10, 14]), hours=RNG.randint(1, 12))
                created = slot_start - lead
                if created >= NOW:                                  # future slot booked recently: spread over the last week
                    created = NOW - dt.timedelta(minutes=RNG.randint(20, 7 * 24 * 60))
                if created >= slot_start:
                    continue
                rec = {"fid": fid, "uid": uid, "date": d.isoformat(), "slot": label, "purpose": purpose_for(uid_role[uid][0], ftype), "created": created}
                events.append((created, "create", rec))
                if RNG.random() < 0.075:
                    cancel = created + (min(slot_start, NOW) - created) * RNG.uniform(0.2, 0.95)
                    if cancel < NOW:
                        rec["cancel"] = cancel
                        events.append((cancel, "cancel", rec))
                        if ahead < 0 and RNG.random() < 0.35:
                            re_uid = RNG.choice(students)
                            rb = {"fid": fid, "uid": re_uid, "date": d.isoformat(), "slot": label,
                                  "purpose": purpose_for("Student", ftype), "created": cancel + (slot_start - cancel) * RNG.uniform(0.1, 0.8)}
                            if rb["created"] < NOW:
                                events.append((rb["created"], "create", rb))
        d += dt.timedelta(days=1)
    events.sort(key=lambda e: (e[0], 0 if e[1] == "cancel" else 1))
    create_times, cancel_times = [], []
    for t, kind, rec in events:
        if kind == "create":
            try:
                cur = con.execute("INSERT INTO bookings (facility_id, user_id, booking_date, time_slot, purpose, created_at) VALUES (?,?,?,?,?,?)",
                                  (rec["fid"], rec["uid"], rec["date"], rec["slot"], rec["purpose"], ts(rec["created"])))
                rec["id"] = cur.lastrowid
                create_times.append((ts(rec["created"]), rec["id"]))
            except sqlite3.IntegrityError:
                rec["id"] = None
        elif rec.get("id"):
            con.execute("UPDATE bookings SET status = 'Cancelled' WHERE booking_id = ?", (rec["id"],))
            cancel_times.append((ts(rec["cancel"]), rec["id"]))
    con.executemany("UPDATE audit_logs SET logged_at = ? WHERE booking_id = ? AND event_type = 'BOOKING_CREATED'", create_times)
    con.executemany("UPDATE audit_logs SET logged_at = ? WHERE booking_id = ? AND event_type = 'BOOKING_CANCELLED'", cancel_times)

    # ---- sessions + security events ---------------------------------------------------------
    sec, sessions = [], []
    devices = {u: RNG.choice(DEVICES).format(secrets.token_hex(2).upper()) for u in uid_role}
    for uid, (role, uname, new) in uid_role.items():
        if new:
            continue
        rate = {"Administrator": 0.85, "Faculty": 0.55, "Student": 0.35}[role] * (1.6 if uid in team_ids else 1)
        d = START
        while d < TODAY or (d == TODAY and NOW.hour > 9):
            if d.weekday() in WORKDAYS and RNG.random() < rate:
                dev = devices[uid] if RNG.random() < 0.85 else RNG.choice(DEVICES).format(secrets.token_hex(2).upper())
                start = rand_time(d, 7, 21)
                if start >= NOW:
                    break
                if RNG.random() < 0.06:
                    for k in range(RNG.choice([1, 1, 2])):
                        sec.append((start - dt.timedelta(seconds=40 * (k + 1)), uid, uname, "SIGN_IN_FAILED", "warning", dev, "Wrong password"))
                dur = dt.timedelta(minutes=RNG.choice([4, 8, 12, 20, 25, 35, 45, 60, 90, 120]))
                end = min(start + dur, NOW)
                reason = RNG.choices(["Signed out", "Timed out", "App closed"], [0.55, 0.25, 0.2])[0]
                ev = {"Signed out": "SIGN_OUT", "Timed out": "TIMED_OUT", "App closed": "APP_CLOSED"}[reason]
                sessions.append([secrets.token_urlsafe(24), uid, ts(start), ts(end), ts(end), reason, dev, start, end, ev, uname])
            d += dt.timedelta(days=1)
    for _ in range(40):                                       # unknown-username attempts
        t = rand_time(START + dt.timedelta(days=RNG.randint(0, 55)), 0, 23)
        if t < NOW:
            sec.append((t, None, RNG.choice(["administrator", "root", "test", "s9999999", "admin1", "guest"]), "SIGN_IN_FAILED", "warning", "unknown", "Unknown username"))
    lock_targets = RNG.sample(students, 5)
    for i, uid in enumerate(lock_targets):                    # lockouts (+ admin unlocks), last one still locked now
        base = rand_time(TODAY - dt.timedelta(days=RNG.randint(2, 40)), 8, 22) if i < 4 else NOW - dt.timedelta(minutes=4)
        uname = uid_role[uid][1]
        for k in range(5):
            sec.append((base + dt.timedelta(seconds=25 * k), uid, uname, "SIGN_IN_FAILED", "warning", devices[uid], "Wrong password"))
        sec.append((base + dt.timedelta(seconds=130), uid, uname, "ACCOUNT_LOCKED", "critical", devices[uid], "Locked after 5 failed attempts"))
        if i < 4:
            sec.append((base + dt.timedelta(hours=2), uid, uname, "ACCOUNT_UNLOCKED", "info", devices[1], "By admin"))
        else:
            con.execute("UPDATE users SET failed_attempts = 5, locked_until = ? WHERE user_id = ?", (ts(NOW + dt.timedelta(days=3)), uid))
    for uid in RNG.sample(students, 25):
        t = rand_time(START + dt.timedelta(days=RNG.randint(0, 55)))
        if t < NOW:
            sec.append((t, uid, uid_role[uid][1], "PASSWORD_CHANGED", "info", devices[uid], "Changed by user"))
    for uid in RNG.sample(students, 6):
        t = rand_time(START + dt.timedelta(days=RNG.randint(0, 55)))
        if t < NOW:
            sec.append((t, uid, uid_role[uid][1], "PASSWORD_RESET", "warning", devices[1], "Reset by it.helpdesk"))
    hot = con.execute("SELECT facility_id, booking_date, time_slot, created_at FROM bookings WHERE status='Confirmed' ORDER BY RANDOM() LIMIT 70").fetchall()
    for fid, bd, sl, cr in hot:                               # someone tried to book an already-taken slot
        t = dt.datetime.fromisoformat(cr) + dt.timedelta(minutes=RNG.randint(1, 600))
        if t < NOW:
            uid = RNG.choice(students)
            sec.append((t, uid, uid_role[uid][1], "BOOKING_REJECTED", "info", devices[uid], f"idx_no_double_booking: facility {fid}, {sl} on {bd}"))
    for txt in ["DROP TABLE bookings; --", "labs; DELETE FROM users", "update bookings set status='Cancelled'", "x' OR 1=1 --"]:
        uid = RNG.choice(students)
        sec.append((rand_time(TODAY - dt.timedelta(days=RNG.randint(1, 30))), uid, uid_role[uid][1], "QUERY_BLOCKED", "warning", devices[uid], f"SQL command in search box: {txt}"))
    con.execute("UPDATE users SET is_active = 0 WHERE user_id = ?", (RNG.choice(students),))   # a graduated student

    sessions.sort(key=lambda s: s[7])
    for s in sessions:
        cur = con.execute("INSERT INTO login_sessions (token, user_id, started_at, last_seen, ended_at, end_reason, device) VALUES (?,?,?,?,?,?,?)", tuple(s[:7]))
        sec.append((s[7], s[1], s[10], "SIGN_IN", "info", s[6], "Password", cur.lastrowid))
        sec.append((s[8], s[1], s[10], s[9], "info", s[6], s[5], cur.lastrowid))
    sec.sort(key=lambda e: e[0])
    con.executemany("INSERT INTO security_events (occurred_at, user_id, username, event_type, severity, device, details, session_id) VALUES (?,?,?,?,?,?,?,?)",
                    [(ts(e[0]),) + tuple(e[1:7]) + ((e[7],) if len(e) > 7 else (None,)) for e in sec])
    last = dict(con.execute("SELECT user_id, MAX(started_at) FROM login_sessions GROUP BY user_id").fetchall())
    con.executemany("UPDATE users SET last_login = ? WHERE user_id = ?", [(v, k) for k, v in last.items()])
    con.execute("COMMIT")
    con.execute("ANALYZE")
    con.execute("VACUUM")
    return con


def main():
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else os.path.join(os.path.dirname(os.path.abspath(__file__)), "smart_university.db")
    con = build(out)
    with open(os.path.splitext(out)[0] + ".sql", "w", encoding="utf-8") as fh:
        fh.write("-- Smart University Resource Optimizer v2.0 - full sample database (SQLite)\n")
        fh.write(f"-- Generated {NOW:%Y-%m-%d %H:%M}. Load with:  sqlite3 smart_university.db < smart_university.sql\n")
        for line in con.iterdump():
            fh.write(line + "\n")
    print("\nRows per table:")
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        print(f"  {t:<20} {con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:>7,}")
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
