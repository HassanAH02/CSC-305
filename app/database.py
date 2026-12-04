"""Database & concurrency engine (Owner: Anas Almaghshi).

SQLite ACID engine with SQL triggers and row/transaction locking.
A MySQL 8 reference schema is kept in ``MYSQL_DDL_REFERENCE`` and in
``schema/schema_mysql.sql``.
"""

import datetime
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

MYSQL_DDL_REFERENCE = """
-- MySQL 8.0 Production Schema (Smart University Resource Optimizer)
CREATE TABLE IF NOT EXISTS users (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(64) NOT NULL UNIQUE,
    full_name VARCHAR(120) NOT NULL,
    role ENUM('Student', 'Faculty', 'Administrator') NOT NULL,
    password_hash VARCHAR(255) NULL,  -- pbkdf2_sha256$iterations$salt$hash
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    must_change_password TINYINT(1) NOT NULL DEFAULT 0,
    failed_attempts INT NOT NULL DEFAULT 0,
    locked_until DATETIME NULL,
    last_login DATETIME NULL,
    password_changed_at DATETIME NULL,
    totp_secret VARCHAR(64) NULL,          -- base32 TOTP key (2-step verification)
    totp_enabled TINYINT(1) NOT NULL DEFAULT 0,
    recovery_codes TEXT NULL               -- JSON list of SHA-256 hashes of one-time codes
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS facilities (
    facility_id INT AUTO_INCREMENT PRIMARY KEY,
    room_code VARCHAR(32) NOT NULL UNIQUE,
    facility_name VARCHAR(120) NOT NULL,
    facility_type ENUM('Computer Lab', 'Study Room', 'AI Research Lab', 'Hardware Workshop') NOT NULL,
    building VARCHAR(64) NOT NULL,
    capacity INT NOT NULL,
    gpu_model VARCHAR(64) NOT NULL,
    gpu_vram_gb INT NOT NULL,
    display_panel ENUM('IPS', 'OLED', 'TN', 'VA') NOT NULL,
    ram_gb INT NOT NULL,
    installed_software VARCHAR(255) NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS time_slots (
    slot_id INT AUTO_INCREMENT PRIMARY KEY,
    label VARCHAR(32) NOT NULL UNIQUE,
    start_time CHAR(5) NOT NULL,
    end_time CHAR(5) NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    CHECK (start_time < end_time)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bookings (
    booking_id INT AUTO_INCREMENT PRIMARY KEY,
    facility_id INT NOT NULL,
    user_id INT NOT NULL,
    booking_date DATE NOT NULL,
    time_slot VARCHAR(32) NOT NULL,
    purpose VARCHAR(255) NOT NULL,
    status ENUM('Confirmed', 'Cancelled') NOT NULL DEFAULT 'Confirmed',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    -- 1 while the booking is Confirmed, NULL once Cancelled. MySQL treats NULLs
    -- as distinct in a UNIQUE index, so only *active* bookings can clash and the
    -- same room/date/slot can be booked and cancelled any number of times.
    active_flag TINYINT GENERATED ALWAYS AS (IF(status = 'Confirmed', 1, NULL)) STORED,
    CONSTRAINT uq_active_facility_slot UNIQUE (facility_id, booking_date, time_slot, active_flag),
    FOREIGN KEY (facility_id) REFERENCES facilities(facility_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id)
) ENGINE=InnoDB;

-- Academic calendar: two terms a year, courses imported from Blackboard Learn
CREATE TABLE IF NOT EXISTS terms (
    term_id INT AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(16) NOT NULL UNIQUE,            -- e.g. 2026-1
    name VARCHAR(80) NOT NULL,
    academic_year VARCHAR(16) NOT NULL,
    term_number TINYINT NOT NULL CHECK (term_number IN (1, 2)),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    bb_term_id VARCHAR(64) NULL,
    CHECK (start_date < end_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS courses (
    course_id INT AUTO_INCREMENT PRIMARY KEY,
    term_id INT NOT NULL,
    course_code VARCHAR(16) NOT NULL,
    section VARCHAR(8) NOT NULL,
    title VARCHAR(160) NOT NULL,
    department VARCHAR(80) NOT NULL DEFAULT '',
    instructor VARCHAR(160) NOT NULL DEFAULT '',
    enrolled INT NOT NULL DEFAULT 0,
    kind ENUM('Lecture', 'Lab', 'Seminar') NOT NULL DEFAULT 'Lecture',
    meetings_per_week TINYINT NOT NULL DEFAULT 2,
    needs VARCHAR(16) NOT NULL DEFAULT '',
    bb_course_id VARCHAR(64) NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'Blackboard',
    UNIQUE KEY uq_course_section (term_id, course_code, section),
    FOREIGN KEY (term_id) REFERENCES terms(term_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS course_meetings (
    meeting_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    term_id INT NOT NULL,
    facility_id INT NOT NULL,
    weekday TINYINT NOT NULL CHECK (weekday BETWEEN 0 AND 6),   -- 0 = Monday
    time_slot VARCHAR(32) NOT NULL,
    UNIQUE KEY uq_room_week_slot (term_id, facility_id, weekday, time_slot),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (term_id) REFERENCES terms(term_id) ON DELETE CASCADE,
    FOREIGN KEY (facility_id) REFERENCES facilities(facility_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- AI advisor: course registrations and passed courses per student
CREATE TABLE IF NOT EXISTS registrations (
    registration_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    course_id INT NOT NULL,
    term_id INT NOT NULL,
    course_code VARCHAR(16) NOT NULL,
    registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_student_course_term (user_id, term_id, course_code),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (term_id) REFERENCES terms(term_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS student_programs (
    user_id INT PRIMARY KEY,
    program VARCHAR(8) NOT NULL DEFAULT 'CS',   -- CS, AI, CIS or CYS
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS completed_courses (
    user_id INT NOT NULL,
    course_code VARCHAR(16) NOT NULL,
    grade VARCHAR(4) NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, course_code),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id INT AUTO_INCREMENT PRIMARY KEY,
    event_type VARCHAR(32) NOT NULL,
    booking_id INT NOT NULL,
    facility_id INT NOT NULL,
    user_id INT NOT NULL,
    details VARCHAR(255) NOT NULL,
    logged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- Security Center: sign-in sessions, security events, alerts, policy, password history.
CREATE TABLE IF NOT EXISTS login_sessions (
    session_id INT AUTO_INCREMENT PRIMARY KEY,
    token VARCHAR(64) NOT NULL UNIQUE,
    user_id INT NOT NULL,
    started_at DATETIME NOT NULL,
    last_seen DATETIME NOT NULL,
    ended_at DATETIME NULL,
    end_reason VARCHAR(40) NULL,
    device VARCHAR(120) NOT NULL DEFAULT '',
    used_2fa TINYINT(1) NOT NULL DEFAULT 0,
    INDEX idx_sessions_user (user_id, started_at),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS security_events (
    event_id INT AUTO_INCREMENT PRIMARY KEY,
    occurred_at DATETIME NOT NULL,
    user_id INT NULL,
    username VARCHAR(64) NOT NULL DEFAULT '',
    event_type VARCHAR(32) NOT NULL,
    severity ENUM('info', 'warning', 'critical') NOT NULL DEFAULT 'info',
    device VARCHAR(120) NOT NULL DEFAULT '',
    details VARCHAR(255) NOT NULL DEFAULT '',
    session_id INT NULL,
    INDEX idx_secevents_time (occurred_at),
    INDEX idx_secevents_user (username, occurred_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS security_alerts (
    alert_id INT AUTO_INCREMENT PRIMARY KEY,
    created_at DATETIME NOT NULL,
    user_id INT NULL,
    username VARCHAR(64) NOT NULL DEFAULT '',
    alert_type VARCHAR(40) NOT NULL,
    severity ENUM('info', 'warning', 'critical') NOT NULL,
    message VARCHAR(255) NOT NULL,
    status ENUM('Open', 'Acknowledged') NOT NULL DEFAULT 'Open',
    acknowledged_by VARCHAR(64) NULL,
    acknowledged_at DATETIME NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS security_settings (
    `key` VARCHAR(64) PRIMARY KEY,
    value VARCHAR(255) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS password_history (
    user_id INT NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    changed_at DATETIME NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;
"""


# Security Center tables (sessions, sign-in events, alerts, policy).
SECURITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS login_sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    ended_at TEXT,
    end_reason TEXT,
    device TEXT NOT NULL DEFAULT '',
    used_2fa INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON login_sessions(user_id, started_at);
CREATE INDEX IF NOT EXISTS idx_sessions_open ON login_sessions(ended_at);

CREATE TABLE IF NOT EXISTS security_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    user_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    device TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    session_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_secevents_time ON security_events(occurred_at);
CREATE INDEX IF NOT EXISTS idx_secevents_user ON security_events(username, occurred_at);

CREATE TABLE IF NOT EXISTS security_alerts (
    alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    user_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    alert_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Acknowledged')),
    acknowledged_by TEXT,
    acknowledged_at TEXT
);

CREATE TABLE IF NOT EXISTS security_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS password_history (
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    password_hash TEXT NOT NULL,
    changed_at TEXT NOT NULL
);
"""


def default_db_path() -> str:
    """Per-user database location, overridable with the SURO_DB_PATH env var.

    Keeps the database out of the current directory so the app works the same
    when launched from a terminal, a desktop shortcut or a bundled installer.
    """
    env = os.environ.get("SURO_DB_URL") or os.environ.get("SURO_DB_PATH")
    if env:
        return env
    data_dir = Path.home() / ".smart_university_optimizer"
    data_dir.mkdir(parents=True, exist_ok=True)
    return str(data_dir / "optimizer.db")


# Shared password of the optional demo accounts (each must change it at first sign-in).
DEMO_PASSWORD = "Demo2026!"

# Default booking slots. The live list is stored in the ``time_slots`` table
# and edited by administrators; use ``ResourceDatabase.get_time_slots()``.
TIME_SLOTS = [
    "08:00 - 10:00",
    "10:00 - 12:00",
    "12:00 - 14:00",
    "14:00 - 16:00",
    "16:00 - 18:00",
]


_DEMO_HASH: Optional[str] = None


def _demo_password_hash() -> str:
    """Hash DEMO_PASSWORD once per process (hashing is deliberately slow)."""
    global _DEMO_HASH
    if _DEMO_HASH is None:
        from .security import hash_password

        _DEMO_HASH = hash_password(DEMO_PASSWORD)
    return _DEMO_HASH


_TEST_SCHEMAS: List[Any] = []


def open_connection(target: str):
    """An autocommit connection with ``sqlite3.Row`` rows: SQLite file, ``:memory:`` or PostgreSQL URL.

    ``postgresql://user:pass@host/dbname`` (or the ``SURO_DB_URL`` environment
    variable picked up by ``default_db_path``) runs on a PostgreSQL server through
    :mod:`app.dbcompat`. Setting ``SURO_TEST_POSTGRES`` to a server URL makes every
    SQLite path use its own PostgreSQL schema instead; the test suite uses this to
    run unchanged against PostgreSQL.
    """
    from . import dbcompat

    if dbcompat.is_postgres_url(target):
        return dbcompat.PgConnection(target)
    test_url = os.environ.get("SURO_TEST_POSTGRES")
    if test_url:
        import atexit
        import hashlib

        key = f"m{len(_TEST_SCHEMAS)}" if target == ":memory:" else hashlib.sha1(str(target).encode()).hexdigest()[:12]
        conn = dbcompat.PgConnection(test_url, schema=f"t{os.getpid()}_{key}")
        if not _TEST_SCHEMAS:
            atexit.register(lambda: [c.drop_schema() for c in _TEST_SCHEMAS if not c.raw.closed])
        _TEST_SCHEMAS.append(conn)
        return conn
    conn = sqlite3.connect(target, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


class ResourceDatabase:
    """Thread-safe ACID relational database engine with concurrency locks and SQL triggers."""

    def __init__(self, db_path: str = ":memory:", seed_demo: bool = True):
        """Open (or create) the database.

        ``seed_demo`` loads the sample rooms, demo accounts and bookings into an
        empty database. The desktop app passes ``False`` and lets the first-run
        setup screen decide; tests and the self-test keep the default.
        """
        self.db_path = db_path
        self._lock = threading.RLock()
        self.conn = open_connection(db_path)
        self.is_postgres = bool(getattr(self.conn, "is_postgres", False))
        self._initialize_schema_and_triggers()
        self._migrate_schema()
        self._ensure_security_tables()
        from .people import ensure_schema as _ensure_people_schema  # sign-up, promotions, teaching tables

        _ensure_people_schema(self)
        self._seed_default_time_slots()
        if seed_demo:
            self._seed_initial_data()

    def _initialize_schema_and_triggers(self) -> None:
        with self._lock:
            cur = self.conn.cursor()
            cur.executescript(
                """
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('Student', 'Faculty', 'Administrator')),
                    password_hash TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    failed_attempts INTEGER NOT NULL DEFAULT 0,
                    locked_until TEXT,
                    last_login TEXT
                );

                CREATE TABLE IF NOT EXISTS facilities (
                    facility_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_code TEXT NOT NULL UNIQUE,
                    facility_name TEXT NOT NULL,
                    facility_type TEXT NOT NULL,
                    building TEXT NOT NULL,
                    capacity INTEGER NOT NULL,
                    gpu_model TEXT NOT NULL,
                    gpu_vram_gb INTEGER NOT NULL,
                    display_panel TEXT NOT NULL,
                    ram_gb INTEGER NOT NULL,
                    installed_software TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS time_slots (
                    slot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL UNIQUE,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    CHECK (start_time < end_time)
                );

                CREATE TABLE IF NOT EXISTS bookings (
                    booking_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    facility_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    booking_date TEXT NOT NULL,
                    time_slot TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Confirmed' CHECK(status IN ('Confirmed', 'Cancelled')),
                    created_at TEXT DEFAULT (datetime('now', 'localtime')),
                    FOREIGN KEY (facility_id) REFERENCES facilities(facility_id),
                    FOREIGN KEY (user_id) REFERENCES users(user_id)
                );

                -- Partial unique index enforces strict database-level concurrency control:
                -- Two 'Confirmed' bookings can NEVER occupy the same facility, date, and time_slot.
                CREATE UNIQUE INDEX IF NOT EXISTS idx_no_double_booking
                ON bookings(facility_id, booking_date, time_slot)
                WHERE status = 'Confirmed';

                -- Academic calendar (two terms a year) and the course timetable
                -- imported from Blackboard Learn. See app/academics.py.
                CREATE TABLE IF NOT EXISTS terms (
                    term_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    academic_year TEXT NOT NULL,
                    term_number INTEGER NOT NULL CHECK(term_number IN (1, 2)),
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    bb_term_id TEXT,
                    CHECK (start_date < end_date)
                );

                CREATE TABLE IF NOT EXISTS courses (
                    course_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    term_id INTEGER NOT NULL REFERENCES terms(term_id) ON DELETE CASCADE,
                    course_code TEXT NOT NULL,
                    section TEXT NOT NULL,
                    title TEXT NOT NULL,
                    department TEXT NOT NULL DEFAULT '',
                    instructor TEXT NOT NULL DEFAULT '',
                    enrolled INTEGER NOT NULL DEFAULT 0,
                    kind TEXT NOT NULL DEFAULT 'Lecture' CHECK(kind IN ('Lecture', 'Lab', 'Seminar')),
                    meetings_per_week INTEGER NOT NULL DEFAULT 2,
                    needs TEXT NOT NULL DEFAULT '',
                    bb_course_id TEXT,
                    source TEXT NOT NULL DEFAULT 'Blackboard',
                    UNIQUE (term_id, course_code, section)
                );

                CREATE TABLE IF NOT EXISTS course_meetings (
                    meeting_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    course_id INTEGER NOT NULL REFERENCES courses(course_id) ON DELETE CASCADE,
                    term_id INTEGER NOT NULL REFERENCES terms(term_id) ON DELETE CASCADE,
                    facility_id INTEGER NOT NULL REFERENCES facilities(facility_id) ON DELETE CASCADE,
                    weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
                    time_slot TEXT NOT NULL,
                    -- a room holds at most one class per weekday and slot in a term
                    UNIQUE (term_id, facility_id, weekday, time_slot)
                );

                -- AI advisor: a student's course registrations and passed courses
                CREATE TABLE IF NOT EXISTS registrations (
                    registration_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    course_id INTEGER NOT NULL REFERENCES courses(course_id) ON DELETE CASCADE,
                    term_id INTEGER NOT NULL REFERENCES terms(term_id) ON DELETE CASCADE,
                    course_code TEXT NOT NULL,
                    registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    -- one section of a course per student and term
                    UNIQUE (user_id, term_id, course_code)
                );

                CREATE TABLE IF NOT EXISTS student_programs (
                    user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
                    program TEXT NOT NULL DEFAULT 'CS'
                );

                CREATE TABLE IF NOT EXISTS completed_courses (
                    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    course_code TEXT NOT NULL,
                    grade TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (user_id, course_code)
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    booking_id INTEGER NOT NULL,
                    facility_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    details TEXT NOT NULL,
                    logged_at TEXT DEFAULT (datetime('now', 'localtime'))
                );

                -- Automated SQL Trigger 1: Log every new reservation
                CREATE TRIGGER IF NOT EXISTS trg_booking_insert_audit
                AFTER INSERT ON bookings
                BEGIN
                    INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details)
                    VALUES (
                        'BOOKING_CREATED',
                        NEW.booking_id,
                        NEW.facility_id,
                        NEW.user_id,
                        'Reserved slot ' || NEW.time_slot || ' on ' || NEW.booking_date || ' (' || NEW.purpose || ')'
                    );
                END;

                -- Automated SQL Trigger 2: Log every booking cancellation
                CREATE TRIGGER IF NOT EXISTS trg_booking_cancel_audit
                AFTER UPDATE OF status ON bookings
                WHEN NEW.status = 'Cancelled' AND OLD.status = 'Confirmed'
                BEGIN
                    INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details)
                    VALUES (
                        'BOOKING_CANCELLED',
                        NEW.booking_id,
                        NEW.facility_id,
                        NEW.user_id,
                        'Cancelled reservation for slot ' || NEW.time_slot || ' on ' || NEW.booking_date
                    );
                END;
                """
            )
            if self.is_postgres:
                # executescript skips the SQLite trigger blocks; install the PL/pgSQL versions.
                from .dbcompat import PG_TRIGGERS

                self.conn.run_native(PG_TRIGGERS)

    # Columns added after the original demo release, so older database files
    # are upgraded in place when they are opened.
    _MIGRATIONS = {
        "users": [
            ("password_hash", "TEXT"),
            ("is_active", "INTEGER NOT NULL DEFAULT 1"),
            ("must_change_password", "INTEGER NOT NULL DEFAULT 0"),
            ("failed_attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("locked_until", "TEXT"),
            ("last_login", "TEXT"),
            ("password_changed_at", "TEXT"),
            ("totp_secret", "TEXT"),
            ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("recovery_codes", "TEXT"),
        ],
        "facilities": [("is_active", "INTEGER NOT NULL DEFAULT 1")],
    }

    def _migrate_schema(self) -> None:
        with self._lock:
            for table, columns in self._MIGRATIONS.items():
                existing = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                for name, decl in columns:
                    if name not in existing:
                        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    def _ensure_security_tables(self) -> None:
        """Sign-in sessions, security events, alerts, policy and password history."""
        with self._lock:
            self.conn.executescript(SECURITY_SCHEMA)

    def _seed_default_time_slots(self) -> None:
        with self._lock:
            if self.conn.execute("SELECT COUNT(*) FROM time_slots").fetchone()[0] > 0:
                return
            for label in TIME_SLOTS:
                start, end = [p.strip() for p in label.split("-")]
                self.conn.execute(
                    "INSERT INTO time_slots (label, start_time, end_time) VALUES (?, ?, ?)", (label, start, end)
                )

    def get_time_slots(self, include_inactive: bool = False) -> List[str]:
        """Slot labels (e.g. '08:00 - 10:00') in time order; open slots only by default."""
        with self._lock:
            sql = "SELECT label FROM time_slots"
            if not include_inactive:
                sql += " WHERE is_active = 1"
            return [r["label"] for r in self.conn.execute(sql + " ORDER BY start_time, end_time")]

    def seed_demo_data(self) -> bool:
        """Load the sample rooms, demo accounts and bookings if the database has none."""
        with self._lock:
            if self.conn.execute("SELECT COUNT(*) FROM facilities").fetchone()[0] > 0:
                return False
            self._seed_initial_data(force=True)
        # Sample Blackboard courses for both terms, scheduled into the new rooms.
        from .academics import AcademicService

        AcademicService(self).load_sample_courses()
        # Faculty, students, registrations and a few weeks of bookings.
        from .population import populate_campus

        populate_campus(self)
        # Course pages, coursework, marks and attendance for the current term.
        from .learning_seed import seed_learning

        seed_learning(self)
        return True

    def _seed_initial_data(self, force: bool = False) -> None:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT COUNT(*) FROM users")
            if cur.fetchone()[0] > 0 and not force:
                return
            demo_hash = _demo_password_hash()

            users = [
                ("halhashim", "Hassan Adnan ALHashim (PM)", "Administrator"),
                ("aalmaghshi", "Anas Almaghshi (DB Eng)", "Administrator"),
                ("malkhalb", "Mishary Al-Khalb (AI Dev)", "Faculty"),
                ("halajmi", "Hilan Alajmi (ML Dev)", "Faculty"),
                ("talsugair", "Turki Al Sugair (UI Dev)", "Student"),
                ("salsafwan", "Salman Al Safwan (QA Lead)", "Student"),
                ("dr_advisor", "Course Instructor / Advisor", "Faculty"),
            ]
            # Demo accounts share DEMO_PASSWORD and must change it at first sign-in.
            cur.executemany(
                "INSERT OR IGNORE INTO users (username, full_name, role, password_hash, must_change_password) "
                "VALUES (?, ?, ?, ?, 1)",
                # When samples are added to a real install (force=True) no demo
                # account gets admin rights, since they all share a known password.
                [(u, n, "Faculty" if force and r == "Administrator" else r, demo_hash) for u, n, r in users],
            )

            facilities = [
                (
                    "LAB-A101",
                    "Deep Learning & Vision Lab",
                    "AI Research Lab",
                    "CCSIT Building A",
                    28,
                    "NVIDIA RTX 4090",
                    24,
                    "IPS",
                    64,
                    "Python, PyTorch, TensorFlow, CUDA 12, MySQL, VS Code",
                ),
                (
                    "LAB-A102",
                    "Data Science & NLP Studio",
                    "AI Research Lab",
                    "CCSIT Building A",
                    32,
                    "NVIDIA RTX 4080",
                    16,
                    "IPS",
                    32,
                    "Python, LangChain, Scikit-learn, Pandas, MySQL Workbench",
                ),
                (
                    "LAB-B201",
                    "Graphics, UI/UX & Media Lab",
                    "Computer Lab",
                    "CCSIT Building B",
                    25,
                    "NVIDIA RTX 4070 Ti",
                    12,
                    "OLED",
                    32,
                    "Python, PyQt5, CustomTkinter, Figma, Blender, Adobe Suite",
                ),
                (
                    "LAB-B204",
                    "Software Engineering & DB Lab",
                    "Computer Lab",
                    "CCSIT Building B",
                    40,
                    "NVIDIA RTX 3060",
                    12,
                    "IPS",
                    32,
                    "Python, MySQL 8.0, SQLAlchemy, PlantUML, Git, PyCharm",
                ),
                (
                    "LAB-C105",
                    "General Programming & Testing Lab",
                    "Computer Lab",
                    "CCSIT Building C",
                    45,
                    "Integrated / GTX 1660",
                    6,
                    "TN",
                    16,
                    "Python, Java, C++, pytest, Git, Eclipse",
                ),
                (
                    "SR-D301",
                    "Senior Project Collaborative Room 1",
                    "Study Room",
                    "CCSIT Building D",
                    10,
                    "NVIDIA RTX 3050",
                    8,
                    "IPS",
                    16,
                    "Smart Board, Python, MySQL Client, PlantUML, Office 365",
                ),
                (
                    "SR-D302",
                    "Quiet Study & Code Review Pod",
                    "Study Room",
                    "CCSIT Building D",
                    8,
                    "Integrated Graphics",
                    4,
                    "IPS",
                    16,
                    "Dual 4K IPS Monitors, Git, VS Code, Zoom Room",
                ),
                (
                    "HW-E110",
                    "Embedded & IoT Robotics Workshop",
                    "Hardware Workshop",
                    "CCSIT Building E",
                    20,
                    "NVIDIA RTX A4000",
                    16,
                    "IPS",
                    32,
                    "ROS2, Python, Arduino IDE, Oscilloscopes, MATLAB",
                ),
                (
                    "LAB-C106",
                    "Cybersecurity & Networks Lab",
                    "Computer Lab",
                    "CCSIT Building C",
                    40,
                    "NVIDIA RTX 3060",
                    12,
                    "IPS",
                    32,
                    "Kali Linux, Wireshark, Cisco Packet Tracer, VirtualBox, Python",
                ),
                (
                    "LAB-B205",
                    "Information Systems & Business Lab",
                    "Computer Lab",
                    "CCSIT Building B",
                    40,
                    "Integrated / GTX 1660",
                    6,
                    "IPS",
                    16,
                    "Python, MySQL 8.0, Power BI, SAP ERP Client, Office 365",
                ),
            ]
            cur.executemany(
                """
                INSERT INTO facilities (
                    room_code, facility_name, facility_type, building,
                    capacity, gpu_model, gpu_vram_gb, display_panel, ram_gb, installed_software
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                facilities,
            )

            today = datetime.date.today().isoformat()
            seed_bookings = [
                (1, 3, today, "08:00 - 10:00", "LLM Fine-Tuning & NL2SQL Benchmark"),
                (2, 4, today, "10:00 - 12:00", "ML Peak Utilization Model Training"),
                (4, 5, today, "10:00 - 12:00", "CSC 305 Team 6 Database & UI Sprint"),
                (6, 6, today, "12:00 - 14:00", "SPMP & Status Report Peer Review"),
            ]
            # Seed rows refer to demo users/rooms by position; map them to real ids.
            uid = {r["username"]: r["user_id"] for r in cur.execute("SELECT user_id, username FROM users")}
            fid = {r["room_code"]: r["facility_id"] for r in cur.execute("SELECT facility_id, room_code FROM facilities")}
            for fac_idx, usr_idx, b_date, slot, purpose in seed_bookings:
                user_id = uid.get(users[usr_idx - 1][0])
                fac_id = fid.get(facilities[fac_idx - 1][0])
                if user_id and fac_id:
                    self.create_booking(fac_id, user_id, b_date, slot, purpose)

    def execute_readonly_sql(self, sql_query: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        """Executes a verified read-only SELECT query and returns rows as dictionaries.

        Values must be passed through ``params`` (``?`` placeholders), never pasted
        into the SQL string.
        """
        normalized = sql_query.strip()
        if not normalized.upper().startswith("SELECT"):
            raise PermissionError("Security Guardrail Violation: Only read-only SELECT queries are permitted in NL2SQL.")
        forbidden = re.compile(r"\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE|REPLACE|ATTACH|DETACH|PRAGMA)\b", re.IGNORECASE)
        if forbidden.search(normalized):
            raise PermissionError("Security Guardrail Violation: Destructive or mutating SQL token blocked.")

        with self._lock:
            cur = self.conn.cursor()
            cur.execute(normalized, tuple(params))
            return [dict(row) for row in cur.fetchall()]

    def create_booking(
        self, facility_id: int, user_id: int, booking_date: str, time_slot: str, purpose: str
    ) -> Tuple[bool, str]:
        """Creates a reservation inside an IMMEDIATE ACID transaction to prevent double-booking."""
        with self._lock:
            cur = self.conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE")
                problem = self._booking_problem(cur, facility_id, user_id, time_slot)
                if problem:
                    cur.execute("ROLLBACK")
                    return False, problem
                cur.execute(
                    """
                    SELECT b.booking_id, u.full_name, f.room_code
                    FROM bookings b
                    JOIN users u ON b.user_id = u.user_id
                    JOIN facilities f ON b.facility_id = f.facility_id
                    WHERE b.facility_id = ? AND b.booking_date = ? AND b.time_slot = ? AND b.status = 'Confirmed'
                    """,
                    (facility_id, booking_date, time_slot),
                )
                conflict = cur.fetchone()
                lesson = None if conflict else self._class_in_session(cur, facility_id, booking_date, time_slot)
                if lesson:
                    cur.execute("ROLLBACK")
                    return (
                        False,
                        f"CLASS IN SESSION: {lesson['room_code']} hosts {lesson['course_code']} "
                        f"{lesson['title']} (section {lesson['section']}) every {lesson['day_name']} at {time_slot} "
                        f"during {lesson['term_name']}. Pick a free slot to book it for study.",
                    )
                if conflict:
                    cur.execute("ROLLBACK")
                    return (
                        False,
                        f"CONFLICT DETECTED: {conflict['room_code']} is already reserved for {time_slot} on {booking_date} by {conflict['full_name']}.",
                    )

                cur.execute(
                    """
                    INSERT INTO bookings (facility_id, user_id, booking_date, time_slot, purpose, status)
                    VALUES (?, ?, ?, ?, ?, 'Confirmed')
                    """,
                    (facility_id, user_id, booking_date, time_slot, purpose.strip() or "Academic Study / Lab Session"),
                )
                booking_id = cur.lastrowid
                cur.execute("COMMIT")
                return True, f"Booking #{booking_id} confirmed for {booking_date} ({time_slot})."
            except sqlite3.IntegrityError as exc:
                if self.conn.in_transaction:
                    cur.execute("ROLLBACK")
                return False, f"Database Concurrency Lock prevented double-booking: {exc}"
            except Exception as exc:
                if self.conn.in_transaction:
                    cur.execute("ROLLBACK")
                return False, f"Transaction error: {exc}"

    @staticmethod
    def _booking_problem(cur: sqlite3.Cursor, facility_id: int, user_id: int, time_slot: str) -> Optional[str]:
        fac = cur.execute("SELECT room_code, is_active FROM facilities WHERE facility_id = ?", (facility_id,)).fetchone()
        if not fac:
            return f"Facility #{facility_id} does not exist."
        if not fac["is_active"]:
            return f"{fac['room_code']} is closed for booking."
        usr = cur.execute("SELECT is_active FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if not usr or not usr["is_active"]:
            return "This account is disabled and cannot make bookings."
        slot = cur.execute("SELECT is_active FROM time_slots WHERE label = ?", (time_slot,)).fetchone()
        if not slot or not slot["is_active"]:
            return f"'{time_slot}' is not an open booking slot."
        return None

    @staticmethod
    def _class_in_session(cur: sqlite3.Cursor, facility_id: int, booking_date: str, time_slot: str) -> Optional[Dict[str, Any]]:
        """The course meeting that occupies this room, date and slot, if any.

        Classes repeat weekly on their weekday between the term's start and end dates.
        """
        try:
            day = datetime.date.fromisoformat(booking_date)
        except (TypeError, ValueError):
            return None
        row = cur.execute(
            """
            SELECT c.course_code, c.title, c.section, c.instructor, t.name AS term_name, f.room_code
            FROM course_meetings m
            JOIN courses c ON c.course_id = m.course_id
            JOIN terms t ON t.term_id = m.term_id
            JOIN facilities f ON f.facility_id = m.facility_id
            WHERE m.facility_id = ? AND m.weekday = ? AND m.time_slot = ?
              AND t.start_date <= ? AND t.end_date >= ?
            LIMIT 1
            """,
            (facility_id, day.weekday(), time_slot, day.isoformat(), day.isoformat()),
        ).fetchone()
        if row is None:
            return None
        return dict(row, day_name=day.strftime("%A"))

    def cancel_booking(self, booking_id: int, requesting_user_id: int, requesting_role: str) -> Tuple[bool, str]:
        """Cancels an active reservation while enforcing Role-Based Access Control (RBAC)."""
        with self._lock:
            cur = self.conn.cursor()
            try:
                # Check and update inside one IMMEDIATE transaction so the status
                # cannot change between the check and the update.
                cur.execute("BEGIN IMMEDIATE")
                cur.execute("SELECT user_id, status FROM bookings WHERE booking_id = ?", (booking_id,))
                row = cur.fetchone()
                if not row:
                    cur.execute("ROLLBACK")
                    return False, f"Booking #{booking_id} not found."
                if row["status"] == "Cancelled":
                    cur.execute("ROLLBACK")
                    return False, f"Booking #{booking_id} is already cancelled."
                if requesting_role != "Administrator" and row["user_id"] != requesting_user_id:
                    cur.execute("ROLLBACK")
                    return False, "RBAC Permission Denied: Students/Faculty can only cancel their own reservations."

                cur.execute(
                    "UPDATE bookings SET status = 'Cancelled' WHERE booking_id = ? AND status = 'Confirmed'",
                    (booking_id,),
                )
                cur.execute("COMMIT")
                return True, f"Booking #{booking_id} cancelled and logged via SQL trigger."
            except Exception as exc:
                if self.conn.in_transaction:
                    cur.execute("ROLLBACK")
                return False, f"Transaction error: {exc}"
