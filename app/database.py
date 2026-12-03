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
from typing import Any, Dict, List, Sequence, Tuple

MYSQL_DDL_REFERENCE = """
-- MySQL 8.0 Production Schema (Smart University Resource Optimizer)
CREATE TABLE IF NOT EXISTS users (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(64) NOT NULL UNIQUE,
    full_name VARCHAR(120) NOT NULL,
    role ENUM('Student', 'Faculty', 'Administrator') NOT NULL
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
    installed_software VARCHAR(255) NOT NULL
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

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id INT AUTO_INCREMENT PRIMARY KEY,
    event_type VARCHAR(32) NOT NULL,
    booking_id INT NOT NULL,
    facility_id INT NOT NULL,
    user_id INT NOT NULL,
    details VARCHAR(255) NOT NULL,
    logged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;
"""

def default_db_path() -> str:
    """Per-user database location, overridable with the SURO_DB_PATH env var.

    Keeps the database out of the current directory so the app works the same
    when launched from a terminal, a desktop shortcut or a bundled installer.
    """
    env = os.environ.get("SURO_DB_PATH")
    if env:
        return env
    data_dir = Path.home() / ".smart_university_optimizer"
    data_dir.mkdir(parents=True, exist_ok=True)
    return str(data_dir / "optimizer.db")


TIME_SLOTS = [
    "08:00 - 10:00",
    "10:00 - 12:00",
    "12:00 - 14:00",
    "14:00 - 16:00",
    "16:00 - 18:00",
]


class ResourceDatabase:
    """Thread-safe ACID relational database engine with concurrency locks and SQL triggers."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self._initialize_schema_and_triggers()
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
                    role TEXT NOT NULL CHECK(role IN ('Student', 'Faculty', 'Administrator'))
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
                    installed_software TEXT NOT NULL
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

    def _seed_initial_data(self) -> None:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT COUNT(*) FROM users")
            if cur.fetchone()[0] > 0:
                return

            users = [
                ("halhashim", "Hassan Adnan ALHashim (PM)", "Administrator"),
                ("aalmaghshi", "Anas Almaghshi (DB Eng)", "Administrator"),
                ("malkhalb", "Mishary Al-Khalb (AI Dev)", "Faculty"),
                ("halajmi", "Hilan Alajmi (ML Dev)", "Faculty"),
                ("talsugair", "Turki Al Sugair (UI Dev)", "Student"),
                ("salsafwan", "Salman Al Safwan (QA Lead)", "Student"),
                ("dr_advisor", "Course Instructor / Advisor", "Faculty"),
            ]
            cur.executemany(
                "INSERT INTO users (username, full_name, role) VALUES (?, ?, ?)",
                users,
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
            for fac_id, usr_id, b_date, slot, purpose in seed_bookings:
                self.create_booking(fac_id, usr_id, b_date, slot, purpose)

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
