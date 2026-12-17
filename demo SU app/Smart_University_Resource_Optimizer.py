#!/usr/bin/env python3
"""
Smart University Resource Optimizer  v2.0  -  Group 5MA2, Team 6, CCSIT, IAU
============================================================================
Based on SDD v1.0 (IEEE 1016), with its design problems fixed (see README "Changes from SDD v1.0"):

  1. Authentication       sign-in against users.password_hash (pbkdf2_sha256), lockout after 5 failures,
                          forced password change, idle sign-out. Replaces the click-to-become-Admin switcher.
  2. Role-based views     each role only sees the views it may use (RBAC_VIEWS).
  3. Normalisation        facility_software(facility_id, software) replaces the comma list in
                          facilities.installed_software (1NF / 3NF). Filled automatically on first run.
  4. Valid time slots     trigger trg_bookings_valid_slot: bookings.time_slot must exist in time_slots.
  5. Clean audit log      audit_logs holds only real booking events (the two SDD triggers);
                          sign-ins, rejected bookings and blocked queries go to security_events.
  6. Real query safety    NL2SQL runs on a separate READ-ONLY connection (mode=ro + query_only), with
                          parameterised SQL. Harmless words such as "updated" are no longer blocked.
  7. Trained forecast     slot priors and weekday multipliers are learned from the booking history and
                          checked on the most recent week (backtest error shown in the GUI).

Modules (three tiers, as in the SDD):
  Data        ResourceDatabase       BEGIN IMMEDIATE writes, threading.RLock, idx_no_double_booking, triggers
  Security    AuthService            sign-in, lockout, password change, sessions, security_events
  Service     NL2SQLEngine           rule-based parser -> parameterised SELECT on a read-only connection
              HardwareAndMLEngine    Score = VRAM 40 + Panel 25 + RAM 20 + Capacity 15
                                     Load  = 0.65*(slot_prior*day_mult) + 0.35*live_ratio + 0.08 (trained priors)
  GUI         DesktopGUI             sign-in window, then role views
  Tests       VerificationSuite      the 29 SDD test cases + 10 new ones (test_optimizer.py imports them)

Python 3.9+ standard library only (sqlite3, tkinter, threading, re, hashlib, unittest).

  python Smart_University_Resource_Optimizer.py                     open the app (smart_university.db next to this file)
  python Smart_University_Resource_Optimizer.py --db other.db       use another database
  python Smart_University_Resource_Optimizer.py --self-test         run all tests on temporary databases (exit 0 = pass)
  python Smart_University_Resource_Optimizer.py --set-password admin  set a password from the console
"""
from __future__ import annotations

import base64
import csv
import datetime as dt
import getpass
import hashlib
import hmac
import os
import pathlib
import platform
import queue
import random
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from typing import Dict, List, Optional, Tuple

APP_TITLE = "Smart University Resource Optimizer"
VERSION = "2.0"
DB_NAME = "smart_university.db"
ROLES = ["Student", "Faculty", "Administrator"]
DEFAULT_SLOTS = [("08:00 - 10:00", "08:00", "10:00"), ("10:00 - 12:00", "10:00", "12:00"), ("12:00 - 14:00", "12:00", "14:00"),
                 ("14:00 - 16:00", "14:00", "16:00"), ("16:00 - 18:00", "16:00", "18:00")]
PRIOR_FALLBACK = [0.55, 0.90, 0.75, 0.60, 0.35]
DAY_FALLBACK = {6: 1.00, 0: 1.05, 1: 1.10, 2: 1.05, 3: 0.90, 4: 0.25, 5: 0.30}      # Mon=0 .. Sun=6
MAX_FAILED, LOCK_MINUTES, IDLE_MINUTES, PBKDF2_ITER = 5, 15, 15, 600_000


def now_s() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def device_name() -> str:
    s = platform.system()
    return f"{platform.node() or 'PC'} · " + (f"Windows {platform.release()}" if s == "Windows" else "macOS" if s == "Darwin" else s)


def clean_name(n: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", n or "").strip()


# =============================================================================
#  DATA  -  ResourceDatabase
# =============================================================================
SCHEMA = """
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
    last_login TEXT,
    password_changed_at TEXT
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
CREATE TABLE IF NOT EXISTS audit_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    booking_id INTEGER NOT NULL,
    facility_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    details TEXT NOT NULL,
    logged_at TEXT DEFAULT (datetime('now', 'localtime'))
);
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
-- v2: 1NF/3NF fix - one row per installed software package
CREATE TABLE IF NOT EXISTS facility_software (
    facility_id INTEGER NOT NULL REFERENCES facilities(facility_id) ON DELETE CASCADE,
    software TEXT NOT NULL,
    PRIMARY KEY (facility_id, software)
);
CREATE INDEX IF NOT EXISTS ix_facility_software_name ON facility_software(software COLLATE NOCASE);
CREATE UNIQUE INDEX IF NOT EXISTS idx_no_double_booking
    ON bookings(facility_id, booking_date, time_slot) WHERE status = 'Confirmed';
CREATE TRIGGER IF NOT EXISTS trg_booking_insert_audit
AFTER INSERT ON bookings
BEGIN
    INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details)
    VALUES ('BOOKING_CREATED', NEW.booking_id, NEW.facility_id, NEW.user_id,
            'Reserved slot ' || NEW.time_slot || ' on ' || NEW.booking_date || ' (' || NEW.purpose || ')');
END;
CREATE TRIGGER IF NOT EXISTS trg_booking_cancel_audit
AFTER UPDATE OF status ON bookings
WHEN NEW.status = 'Cancelled' AND OLD.status = 'Confirmed'
BEGIN
    INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details)
    VALUES ('BOOKING_CANCELLED', NEW.booking_id, NEW.facility_id, NEW.user_id,
            'Cancelled reservation for slot ' || NEW.time_slot || ' on ' || NEW.booking_date);
END;
-- v2: a booking's time_slot must be an active row of time_slots
CREATE TRIGGER IF NOT EXISTS trg_bookings_valid_slot
BEFORE INSERT ON bookings
WHEN NOT EXISTS (SELECT 1 FROM time_slots WHERE label = NEW.time_slot AND is_active = 1)
BEGIN
    SELECT RAISE(ABORT, 'invalid time slot');
END;
"""

DEMO_FACILITIES = [
    ("LAB-A101", "Deep Learning & Vision Lab", "AI Research Lab", "CCSIT Building A", 28, "NVIDIA RTX 4090", 24, "IPS", 64, "Python, PyTorch, TensorFlow, CUDA 12, MySQL, VS Code"),
    ("LAB-A102", "Data Science & NLP Studio", "AI Research Lab", "CCSIT Building A", 32, "NVIDIA RTX 4080", 16, "IPS", 32, "Python, LangChain, Scikit-learn, Pandas, MySQL Workbench"),
    ("LAB-B201", "Graphics, UI/UX & Media Lab", "Computer Lab", "CCSIT Building B", 25, "NVIDIA RTX 4070 Ti", 12, "OLED", 32, "Python, PyQt5, Figma, Blender, Adobe Suite"),
    ("LAB-B204", "Software Engineering & DB Lab", "Computer Lab", "CCSIT Building B", 40, "NVIDIA RTX 3060", 12, "IPS", 32, "Python, MySQL 8.0, SQLAlchemy, PlantUML, Git, PyCharm"),
    ("LAB-C105", "General Programming & Testing Lab", "Computer Lab", "CCSIT Building C", 45, "Integrated / GTX 1660", 6, "TN", 16, "Python, Java, C++, pytest, Git, Eclipse"),
    ("SR-D301", "Senior Project Collaborative Room 1", "Study Room", "CCSIT Building D", 10, "NVIDIA RTX 3050", 8, "IPS", 16, "Smart Board, Python, MySQL Client, Office 365"),
    ("LAB-X900", "Reference Workstation Lab", "Computer Lab", "CCSIT Building X", 40, "NVIDIA RTX 4090", 24, "OLED", 64, "Python, PyTorch, Blender"),
]
DEMO_USERS = [("student1", "Student One", "Student"), ("student2", "Student Two", "Student"),
              ("faculty1", "Faculty One", "Faculty"), ("admin", "Administrator", "Administrator")]
DEMO_PASSWORD = "Demo1234"
_demo_hash_cache: Dict[str, str] = {}


class ResourceDatabase:
    def __init__(self, path: str, seed_if_empty: bool = True):
        self.path = path
        self.lock = threading.RLock()
        self.conn = self.connect()
        with self.lock:
            self.conn.executescript(SCHEMA)          # IF NOT EXISTS: existing tables are kept as they are
        if not self.query("SELECT 1 FROM time_slots LIMIT 1"):
            self.write_many("INSERT INTO time_slots (label, start_time, end_time) VALUES (?,?,?)", DEFAULT_SLOTS)
        if seed_if_empty and not self.query("SELECT 1 FROM facilities LIMIT 1"):
            self.seed_demo()
        self.sync_software()
        self._ro: Optional[sqlite3.Connection] = None

    def connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=15, isolation_level=None, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("PRAGMA busy_timeout = 15000")
        return c

    def readonly(self) -> sqlite3.Connection:
        """Separate connection that cannot change the database (used by NL2SQL)."""
        if self._ro is None:
            uri = pathlib.Path(self.path).resolve().as_uri() + "?mode=ro"
            self._ro = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=15)
            self._ro.row_factory = sqlite3.Row
            self._ro.execute("PRAGMA query_only = ON")
        return self._ro

    # ---- helpers --------------------------------------------------------------
    def query(self, sql: str, p: tuple = ()) -> List[Dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, p).fetchall()]

    def one(self, sql: str, p: tuple = ()) -> Optional[Dict]:
        r = self.query(sql, p)
        return r[0] if r else None

    def write(self, sql: str, p: tuple = ()) -> int:
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self.conn.execute(sql, p)
                self.conn.execute("COMMIT")
                return cur.lastrowid
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def write_many(self, sql: str, rows) -> None:
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.executemany(sql, rows)
            self.conn.execute("COMMIT")

    def event(self, event_type: str, details: str, user_id: Optional[int] = None, username: str = "",
              severity: str = "info", session_id: Optional[int] = None, conn: Optional[sqlite3.Connection] = None) -> None:
        """Non-booking events (sign-ins, rejected bookings, blocked queries) -> security_events."""
        sql = ("INSERT INTO security_events (occurred_at, user_id, username, event_type, severity, device, details, session_id) "
               "VALUES (?,?,?,?,?,?,?,?)")
        args = (now_s(), user_id, username, event_type, severity, device_name(), details, session_id)
        if conn:
            conn.execute(sql, args)
        else:
            with self.lock:
                self.conn.execute(sql, args)

    # ---- set-up -----------------------------------------------------------------
    def seed_demo(self, rng_seed: int = 42) -> None:
        if DEMO_PASSWORD not in _demo_hash_cache:
            _demo_hash_cache[DEMO_PASSWORD] = AuthService.hash_password(DEMO_PASSWORD, "b64")
        h = _demo_hash_cache[DEMO_PASSWORD]
        with self.lock:
            c = self.conn
            c.execute("BEGIN IMMEDIATE")
            c.executemany("INSERT INTO users (username, full_name, role, password_hash) VALUES (?,?,?,?)", [u + (h,) for u in DEMO_USERS])
            c.executemany("INSERT INTO facilities (room_code, facility_name, facility_type, building, capacity, gpu_model, gpu_vram_gb, "
                          "display_panel, ram_gb, installed_software) VALUES (?,?,?,?,?,?,?,?,?,?)", DEMO_FACILITIES)
            rng = random.Random(rng_seed)
            fids = [r[0] for r in c.execute("SELECT facility_id FROM facilities")]
            uids = [r[0] for r in c.execute("SELECT user_id FROM users WHERE role != 'Administrator'")]
            labels = [r[0] for r in c.execute("SELECT label FROM time_slots ORDER BY start_time")]
            for i in range(-28, 7):
                d = dt.date.today() + dt.timedelta(days=i)
                for fid in fids:
                    for s, lab in enumerate(labels):
                        if rng.random() < PRIOR_FALLBACK[s % 5] * DAY_FALLBACK[d.weekday()] * 0.45:
                            c.execute("INSERT INTO bookings (facility_id, user_id, booking_date, time_slot, purpose) VALUES (?,?,?,?,?)",
                                      (fid, rng.choice(uids), d.isoformat(), lab, "Lab session"))
            c.execute("COMMIT")

    def sync_software(self) -> None:
        """One-time migration: split facilities.installed_software into facility_software rows."""
        have = {r["facility_id"] for r in self.query("SELECT DISTINCT facility_id FROM facility_software")}
        rows = []
        for f in self.query("SELECT facility_id, installed_software FROM facilities"):
            if f["facility_id"] not in have:
                rows += [(f["facility_id"], s.strip()) for s in f["installed_software"].split(",") if s.strip()]
        if rows:
            self.write_many("INSERT OR IGNORE INTO facility_software (facility_id, software) VALUES (?,?)", rows)

    # ---- reads ------------------------------------------------------------------
    def slots(self) -> List[Dict]:
        return self.query("SELECT label, start_time, end_time FROM time_slots WHERE is_active = 1 ORDER BY start_time")

    def slot_labels(self) -> List[str]:
        return [s["label"] for s in self.slots()]

    def facilities(self) -> List[Dict]:
        rows = self.query("SELECT f.*, (SELECT group_concat(fs.software, ', ') FROM facility_software fs "
                          "WHERE fs.facility_id = f.facility_id) AS software FROM facilities f WHERE f.is_active = 1 ORDER BY f.facility_id")
        for r in rows:
            r["software"] = r["software"] or ""
        return rows

    def software_names(self) -> List[str]:
        return [r["software"] for r in self.query("SELECT DISTINCT software FROM facility_software ORDER BY software COLLATE NOCASE")]

    def bookings_on(self, date: str) -> List[Dict]:
        return self.query("SELECT b.*, u.full_name, u.username FROM bookings b JOIN users u USING(user_id) "
                          "WHERE b.booking_date = ? AND b.status = 'Confirmed'", (date,))

    def booking(self, bid: int) -> Optional[Dict]:
        return self.one("SELECT b.*, u.full_name, f.room_code, f.facility_name FROM bookings b JOIN users u USING(user_id) "
                        "JOIN facilities f USING(facility_id) WHERE b.booking_id = ?", (bid,))

    def double_bookings(self) -> int:
        return self.one("SELECT COUNT(*) AS n FROM (SELECT 1 FROM bookings WHERE status = 'Confirmed' "
                        "GROUP BY facility_id, booking_date, time_slot HAVING COUNT(*) > 1)")["n"]

    # ---- writes -----------------------------------------------------------------
    def create_booking(self, facility_id: int, user_id: int, date: str, slot: str, purpose: str,
                       conn: Optional[sqlite3.Connection] = None) -> Tuple[bool, str]:
        """BEGIN IMMEDIATE -> INSERT -> COMMIT. The database itself refuses double bookings and unknown slots."""
        purpose = (purpose or "").strip()[:120] or "Booking"
        c = conn or self.conn
        lock = threading.RLock() if conn else self.lock
        with lock:
            try:
                c.execute("BEGIN IMMEDIATE")
                cur = c.execute("INSERT INTO bookings (facility_id, user_id, booking_date, time_slot, purpose) VALUES (?,?,?,?,?)",
                                (facility_id, user_id, date, slot, purpose))
                c.execute("COMMIT")
                return True, f"Booking #{cur.lastrowid} confirmed"
            except sqlite3.IntegrityError as e:
                c.execute("ROLLBACK")
                if "UNIQUE" in str(e).upper():
                    self.event("BOOKING_REJECTED", f"idx_no_double_booking: facility {facility_id}, {slot} on {date}", user_id, conn=c)
                    return False, "That slot is already booked."
                if "invalid time slot" in str(e):
                    return False, f"'{slot}' is not a valid time slot."
                return False, f"Invalid booking: {e}"
            except sqlite3.Error as e:
                try:
                    c.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                return False, f"Database error: {e}"

    def cancel_booking(self, booking_id: int, actor_id: int, actor_role: str) -> Tuple[bool, str]:
        b = self.booking(booking_id)
        if not b or b["status"] != "Confirmed":
            return False, "Booking not found or already cancelled."
        if not can(actor_role, "cancel_any") and b["user_id"] != actor_id:
            return False, "You can only cancel your own bookings."
        self.write("UPDATE bookings SET status = 'Cancelled' WHERE booking_id = ?", (booking_id,))
        return True, f"Booking #{booking_id} cancelled"


# =============================================================================
#  SECURITY  -  AuthService and RBAC
# =============================================================================
RBAC_VIEWS = {
    "Student": ["home", "search", "book", "mine", "matcher"],
    "Faculty": ["home", "search", "book", "mine", "matcher"],
    "Administrator": ["home", "search", "book", "allbook", "matcher", "users", "audit"],
}
RBAC_ACTIONS = {
    "Student": {"book", "cancel_own"},
    "Faculty": {"book", "cancel_own", "see_booker"},
    "Administrator": {"book", "cancel_own", "see_booker", "cancel_any", "view_audit", "manage_users", "stress_test"},
}


def can(role: str, action: str) -> bool:
    return action in RBAC_ACTIONS.get(role, set())


def booking_label(viewer_role: str, viewer_id: int, b: Dict) -> Tuple[str, str]:
    if b["user_id"] == viewer_id:
        return b["purpose"], "You"
    if can(viewer_role, "see_booker"):
        return b["purpose"], clean_name(b.get("full_name", ""))
    return "Booked", ""


class AuthService:
    def __init__(self, db: ResourceDatabase):
        self.db = db
        self.user: Optional[Dict] = None
        self.session_id: Optional[int] = None
        self.has_sessions = bool(db.query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='login_sessions'"))
        self.has_settings = bool(db.query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='security_settings'"))

    @staticmethod
    def hash_password(pw: str, mode: str = "b64") -> str:
        raw = os.urandom(16)
        salt_txt = base64.b64encode(raw).decode()
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), raw if mode == "b64" else salt_txt.encode(), PBKDF2_ITER)
        return f"pbkdf2_sha256${PBKDF2_ITER}${salt_txt}${base64.b64encode(dk).decode()}"

    @staticmethod
    def verify(pw: str, stored: Optional[str]) -> Tuple[bool, Optional[str]]:
        try:
            algo, it, salt, h = (stored or "").split("$")
            target = base64.b64decode(h)
            it = int(it)
        except Exception:
            return False, None
        if algo != "pbkdf2_sha256":
            return False, None
        try:
            b64salt = base64.b64decode(salt, validate=True)
        except Exception:
            b64salt = None
        for mode, s in (("b64", b64salt), ("raw", salt.encode())):
            if s is not None and hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), s, it, dklen=len(target)), target):
                return True, mode
        return False, None

    @staticmethod
    def policy_error(pw: str) -> Optional[str]:
        if len(pw) < 8:
            return "Use at least 8 characters."
        if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
            return "Use both letters and numbers."
        return None

    def salt_mode(self) -> str:
        if self.has_settings:
            r = self.db.one("SELECT value FROM security_settings WHERE key = 'pbkdf2_salt_mode'")
            if r:
                return r["value"]
        return "b64"

    def login(self, username: str, password: str) -> Tuple[Optional[Dict], str]:
        name = username.strip().lower()
        u = self.db.one("SELECT * FROM users WHERE lower(username) = ?", (name,))
        if not u:
            self.db.event("SIGN_IN_FAILED", "Unknown username", None, name, "warning")
            return None, "Wrong username or password."
        if not u["is_active"]:
            self.db.event("SIGN_IN_FAILED", "Account disabled", u["user_id"], u["username"], "warning")
            return None, "This account is disabled. Contact the IT help desk."
        if u["locked_until"] and u["locked_until"] > now_s():
            mins = int((dt.datetime.fromisoformat(u["locked_until"]) - dt.datetime.now()).total_seconds() // 60) + 1
            return None, f"Too many failed attempts. Try again in {mins} minute(s)."
        ok, mode = self.verify(password, u["password_hash"])
        if not ok:
            n = (u["failed_attempts"] or 0) + 1
            if n >= MAX_FAILED:
                until = (dt.datetime.now() + dt.timedelta(minutes=LOCK_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
                self.db.write("UPDATE users SET failed_attempts = ?, locked_until = ? WHERE user_id = ?", (n, until, u["user_id"]))
                self.db.event("ACCOUNT_LOCKED", f"Locked after {n} failed attempts", u["user_id"], u["username"], "critical")
                return None, f"Too many failed attempts. The account is locked for {LOCK_MINUTES} minutes."
            self.db.write("UPDATE users SET failed_attempts = ? WHERE user_id = ?", (n, u["user_id"]))
            self.db.event("SIGN_IN_FAILED", "Wrong password", u["user_id"], u["username"], "warning")
            left = MAX_FAILED - n
            return None, "Wrong username or password." + (f" {left} attempt(s) left before the account locks." if left <= 2 else "")
        if self.has_settings and mode:
            self.db.write("INSERT OR REPLACE INTO security_settings (key, value) VALUES ('pbkdf2_salt_mode', ?)", (mode,))
        self.db.write("UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login = ? WHERE user_id = ?", (now_s(), u["user_id"]))
        if self.has_sessions:
            self.session_id = self.db.write("INSERT INTO login_sessions (token, user_id, started_at, last_seen, device) VALUES (?,?,?,?,?)",
                                            (secrets.token_urlsafe(24), u["user_id"], now_s(), now_s(), device_name()))
        self.db.event("SIGN_IN", "Password", u["user_id"], u["username"], "info", self.session_id)
        self.user = self.db.one("SELECT * FROM users WHERE user_id = ?", (u["user_id"],))
        return self.user, "ok"

    def change_password(self, new: str) -> Optional[str]:
        err = self.policy_error(new)
        if err:
            return err
        if self.verify(new, self.user["password_hash"])[0]:
            return "Choose a password different from the current one."
        self.db.write("UPDATE users SET password_hash = ?, must_change_password = 0, password_changed_at = ? WHERE user_id = ?",
                      (self.hash_password(new, self.salt_mode()), now_s(), self.user["user_id"]))
        self.db.event("PASSWORD_CHANGED", "Changed by user", self.user["user_id"], self.user["username"])
        self.user = self.db.one("SELECT * FROM users WHERE user_id = ?", (self.user["user_id"],))
        return None

    def logout(self, reason: str = "Signed out", event: str = "SIGN_OUT") -> None:
        if not self.user:
            return
        if self.has_sessions and self.session_id:
            self.db.write("UPDATE login_sessions SET ended_at = ?, last_seen = ?, end_reason = ? WHERE session_id = ?",
                          (now_s(), now_s(), reason, self.session_id))
        self.db.event(event, reason, self.user["user_id"], self.user["username"], "info", self.session_id)
        self.user, self.session_id = None, None


# =============================================================================
#  SERVICE  -  NL2SQLEngine (rule-based parser, read-only execution)
# =============================================================================
class NL2SQLEngine:
    # Only input that is shaped like a SQL command is refused (and logged). Words such as "updated" or
    # "create a booking" are fine. Even if something slipped through, the read-only connection cannot write.
    SQL_COMMAND = re.compile(r"\b(drop|truncate|alter)\s+(table|database|index|view)\b|\bdelete\s+from\b|\binsert\s+into\b|"
                             r"\bupdate\s+\w+\s+set\b|\battach\s+database\b|\bpragma\b|;|--", re.I)

    def __init__(self, db: ResourceDatabase):
        self.db = db

    def translate(self, text: str) -> Tuple[str, tuple, List[str]]:
        s = text.lower()
        w, p, e = [], [], []
        if "study room" in s:
            w.append("f.facility_type = ?"); p.append("Study Room"); e.append("Type: Study room")
        elif "workshop" in s:
            w.append("f.facility_type = ?"); p.append("Hardware Workshop"); e.append("Type: Hardware workshop")
        elif re.search(r"\blabs?\b|laborator", s):
            w.append("f.facility_type LIKE ?"); p.append("%Lab%"); e.append("Type: Lab")
        m = re.search(r"building\s+([a-z])\b", s)
        if m:
            w.append("f.building LIKE ?"); p.append(f"%Building {m.group(1).upper()}"); e.append(f"Building {m.group(1).upper()}")
        m = re.search(r"(\d+)\s*gb\s*(?:of\s*)?(?:vram|gpu|graphics|video)", s) or re.search(r"(?:vram|gpu|graphics)\D{0,14}?(\d+)\s*gb", s)
        if m:
            w.append("f.gpu_vram_gb >= ?"); p.append(int(m.group(1))); e.append(f"GPU VRAM ≥ {m.group(1)} GB")
        m = re.search(r"(\d+)\s*gb\s*(?:of\s*)?(?:ram|memory|system)", s) or re.search(r"\bram\D{0,12}?(\d+)\s*gb", s)
        if m:
            w.append("f.ram_gb >= ?"); p.append(int(m.group(1))); e.append(f"RAM ≥ {m.group(1)} GB")
        m = re.search(r"\b(?:rtx|gtx)\s*(a?\d{4})", s)
        if m:
            w.append("f.gpu_model LIKE ?"); p.append(f"%{m.group(1).upper()}%"); e.append(f"GPU: {m.group(1).upper()}")
        m = re.search(r"\b(oled|ips|tn)\b", s)
        if m:
            w.append("f.display_panel = ?"); p.append(m.group(1).upper()); e.append(f"Panel: {m.group(1).upper()}")
        m = re.search(r"(\d+)\s*(?:students|seats|people|persons|attendees)", s) or re.search(r"(?:capacity|seats?)\D{0,10}?(\d+)\b", s)
        if m:
            w.append("f.capacity >= ?"); p.append(int(m.group(1))); e.append(f"Seats ≥ {m.group(1)}")
        rest = s
        for sw in sorted(self.db.software_names(), key=lambda x: -len(x)):
            k = sw.lower()
            if len(k) >= 3 and re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", rest):
                w.append("f.facility_id IN (SELECT fs.facility_id FROM facility_software fs WHERE fs.software = ? COLLATE NOCASE)")
                p.append(sw); e.append(f"Software: {sw}")
                rest = rest.replace(k, " ")
        labels = self.db.slot_labels()
        date = None
        if re.search(r"\btomorrow\b", s):
            date = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        elif re.search(r"\btoday\b|\bnow\b", s):
            date = dt.date.today().isoformat()
        else:
            for i in range(7):
                d = dt.date.today() + dt.timedelta(days=i)
                if d.strftime("%A").lower() in s:
                    date = d.isoformat()
                    break
        chosen = None
        m = re.search(r"\b(\d{1,2})(?::00)?\s*(am|pm)\b|\b(\d{1,2}):00\b", s)
        if m:
            h = int(m.group(1) or m.group(3))
            if m.group(2) == "pm" and h < 12:
                h += 12
            chosen = [l for l in labels if int(l[:2]) <= h < int(l.split("-")[1].strip()[:2])]
        elif "morning" in s:
            chosen = [l for l in labels if int(l[:2]) < 12]
        elif "afternoon" in s:
            chosen = [l for l in labels if int(l[:2]) >= 12]
        if (re.search(r"\bfree\b|available|empty", s) or chosen) and not date:
            date = dt.date.today().isoformat()
        if date:
            nice = dt.date.fromisoformat(date).strftime("%a %d %b")
            if chosen:
                w.append(f"f.facility_id NOT IN (SELECT b.facility_id FROM bookings b WHERE b.booking_date = ? "
                         f"AND b.time_slot IN ({','.join('?' * len(chosen))}) AND b.status = 'Confirmed')")
                p += [date] + chosen
                e.append(f"Free on {nice}: {', '.join(chosen)}")
            else:
                w.append(f"(SELECT COUNT(*) FROM bookings b WHERE b.facility_id = f.facility_id AND b.booking_date = ? "
                         f"AND b.status = 'Confirmed') < {len(labels)}")
                p.append(date)
                e.append(f"Has a free slot on {nice}")
        sql = ("SELECT f.facility_id, f.room_code, f.facility_name, f.facility_type, f.capacity, f.gpu_model, f.gpu_vram_gb, "
               "f.display_panel, f.ram_gb FROM facilities f WHERE f.is_active = 1" + "".join(" AND " + x for x in w)
               + " ORDER BY f.gpu_vram_gb DESC, f.capacity DESC")
        return sql, tuple(p), e

    @staticmethod
    def pretty(sql: str, params: tuple) -> str:
        out, it = "", iter(params)
        for ch in sql:
            if ch == "?":
                v = next(it)
                out += str(v) if isinstance(v, int) else "'" + str(v).replace("'", "''") + "'"
            else:
                out += ch
        out = out.replace("SELECT f.facility_id, ", "SELECT ").replace("f.facility_type, f.capacity,", "f.facility_type,\n       f.capacity,")
        out = out.replace(" FROM facilities f WHERE", "\nFROM facilities f\nWHERE").replace(" ORDER BY f.gpu", "\nORDER BY f.gpu")
        return re.sub(r" AND (f\.|\(SELECT)", r"\n  AND \1", out)

    def execute(self, text: str) -> Tuple[str, List[str], List[Dict]]:
        m = self.SQL_COMMAND.search(text)
        if m:
            raise PermissionError(m.group(0).strip())
        sql, params, expl = self.translate(text)
        ro = self.db.readonly()
        with self.db.lock:
            rows = [dict(r) for r in ro.execute(sql, params).fetchall()]
        soft = {}
        for r in self.db.query("SELECT facility_id, group_concat(software, ', ') AS s FROM facility_software GROUP BY facility_id"):
            soft[r["facility_id"]] = r["s"]
        for r in rows:
            r["software"] = soft.get(r["facility_id"], "")
        return self.pretty(sql, params), expl, rows


# =============================================================================
#  SERVICE  -  HardwareAndMLEngine (scoring + trained forecast)
# =============================================================================
class HardwareAndMLEngine:
    PANEL_W = {"OLED": 1.0, "IPS": 0.85, "TN": 0.40}

    def __init__(self, db: ResourceDatabase):
        self.db = db
        self._model = None

    def score_labs(self, min_vram=0, panel="Any", software="Any", min_cap=0) -> List[Dict]:
        out = []
        for f in self.db.facilities():
            sw = {x.strip().lower() for x in f["software"].split(",")}
            if f["gpu_vram_gb"] < min_vram or f["capacity"] < min_cap or (panel != "Any" and f["display_panel"] != panel):
                continue
            if software != "Any" and software.lower() not in sw:
                continue
            parts = [40 * min(1.0, f["gpu_vram_gb"] / 24), 25 * (1.0 if panel != "Any" else self.PANEL_W.get(f["display_panel"], 0.4)),
                     20 * min(1.0, f["ram_gb"] / 64), 15 * min(1.0, f["capacity"] / 40)]
            out.append({**f, "parts": parts, "score": round(sum(parts))})
        return sorted(out, key=lambda x: -x["score"])

    @staticmethod
    def predict(slot_prior: float, day_mult: float, live_ratio: float) -> float:
        return max(0.0, min(1.0, 0.65 * (slot_prior * day_mult) + 0.35 * live_ratio + 0.08))

    def occupancy(self, start: dt.date, end: dt.date) -> Dict[str, List[float]]:
        labels = self.db.slot_labels()
        n = len(self.db.facilities()) or 1
        occ = {}
        d = start
        while d <= end:
            occ[d.isoformat()] = [0.0] * len(labels)
            d += dt.timedelta(days=1)
        for r in self.db.query("SELECT booking_date, time_slot, COUNT(*) AS c FROM bookings WHERE status = 'Confirmed' "
                               "AND booking_date BETWEEN ? AND ? GROUP BY booking_date, time_slot", (start.isoformat(), end.isoformat())):
            if r["time_slot"] in labels and r["booking_date"] in occ:
                occ[r["booking_date"]][labels.index(r["time_slot"])] = r["c"] / n
        return occ

    @staticmethod
    def fit(occ: Dict[str, List[float]]) -> Tuple[List[float], Dict[int, float]]:
        k = len(next(iter(occ.values())))
        work = {d: v for d, v in occ.items() if dt.date.fromisoformat(d).weekday() not in (4, 5)}
        prior = [sum(v[s] for v in work.values()) / max(1, len(work)) for s in range(k)]
        mean = sum(prior) / k or 1e-9
        by_wd: Dict[int, List[float]] = {}
        for d, v in occ.items():
            by_wd.setdefault(dt.date.fromisoformat(d).weekday(), []).append(sum(v) / k)
        mult = {wd: (sum(x) / len(x)) / mean for wd, x in by_wd.items()}
        return prior, mult

    def train(self, weeks: int = 4) -> Dict:
        """Learn slot_prior and day_mult from the last `weeks` weeks; backtest on the most recent week."""
        if self._model:
            return self._model
        today = dt.date.today()
        start = today - dt.timedelta(days=7 * weeks)
        occ = self.occupancy(start, today - dt.timedelta(days=1))
        k = len(self.db.slot_labels())
        booked_days = sum(1 for v in occ.values() if sum(v) > 0)
        if booked_days < 8:
            self._model = {"prior": (PRIOR_FALLBACK + [0.4] * k)[:k], "mult": dict(DAY_FALLBACK), "trained": False,
                           "days": booked_days, "mae": None}
            return self._model
        split = (today - dt.timedelta(days=7)).isoformat()
        tr = {d: v for d, v in occ.items() if d < split}
        te = {d: v for d, v in occ.items() if d >= split}
        p_tr, m_tr = self.fit(tr)
        errs = [abs(p_tr[s] * m_tr.get(dt.date.fromisoformat(d).weekday(), 1.0) - v[s]) for d, v in te.items() for s in range(k)]
        prior, mult = self.fit(occ)
        self._model = {"prior": prior, "mult": mult, "trained": True, "days": booked_days, "mae": sum(errs) / max(1, len(errs))}
        return self._model

    def forecast(self, date: str) -> List[Dict]:
        m = self.train()
        labels = self.db.slot_labels()
        n = len(self.db.facilities()) or 1
        live = [0.0] * len(labels)
        for b in self.db.bookings_on(date):
            if b["time_slot"] in labels:
                live[labels.index(b["time_slot"])] += 1 / n
        dm = m["mult"].get(dt.date.fromisoformat(date).weekday(), 1.0)
        return [{"slot": labels[i], "prior": m["prior"][i], "mult": dm, "live": live[i], "load": self.predict(m["prior"][i], dm, live[i])}
                for i in range(len(labels))]


# =============================================================================
#  Concurrency test helper
# =============================================================================
def free_slot(db: ResourceDatabase, start_offset: int = 1) -> Optional[Tuple[int, str, str]]:
    for i in range(start_offset, start_offset + 21):
        d = (dt.date.today() + dt.timedelta(days=i)).isoformat()
        taken = {(b["facility_id"], b["time_slot"]) for b in db.bookings_on(d)}
        for f in db.facilities():
            for s in db.slot_labels():
                if (f["facility_id"], s) not in taken:
                    return f["facility_id"], d, s
    return None


def stress_test(db: ResourceDatabase, fid: int, date: str, slot: str, user_id: int, threads: int = 8, on_event=None):
    barrier, results, winner = threading.Barrier(threads), [], []

    def worker(i):
        c = db.connect()
        barrier.wait()
        ok, msg = db.create_booking(fid, user_id, date, slot, f"Concurrency test tc_db_08 (T{i})", conn=c)
        results.append(ok)
        if ok:
            winner.append(int(re.search(r"#(\d+)", msg).group(1)))
        if on_event:
            on_event(i, ok, msg)
        c.close()

    ts = [threading.Thread(target=worker, args=(i + 1,), daemon=True) for i in range(threads)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return results.count(True), results.count(False), (winner[0] if winner else None)


# =============================================================================
#  VERIFICATION  -  29 SDD test cases + 10 new (tc_auth, tc_sec, tc_norm, tc_ml_04)
# =============================================================================
def _bid(msg: str) -> int:
    return int(re.search(r"#(\d+)", msg).group(1))


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="suro_")
        self.db = ResourceDatabase(os.path.join(self.dir, "t.db"))
        self.nl, self.hw, self.auth = NL2SQLEngine(self.db), HardwareAndMLEngine(self.db), AuthService(self.db)
        self.stu, self.stu2 = self.db.query("SELECT * FROM users WHERE role='Student' ORDER BY user_id")[:2]
        self.fac = self.db.one("SELECT * FROM users WHERE role='Faculty'")
        self.adm = self.db.one("SELECT * FROM users WHERE role='Administrator'")
        self.slots = self.db.slot_labels()
        self.tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()

    def tearDown(self):
        self.db.conn.close()
        if self.db._ro:
            self.db._ro.close()


class TestDatabase(_Fixture):
    def test_tc_db_01_schema(self):
        names = {r["name"] for r in self.db.query("SELECT name FROM sqlite_master")}
        self.assertTrue({"users", "facilities", "bookings", "audit_logs", "idx_no_double_booking", "trg_booking_insert_audit",
                         "trg_booking_cancel_audit", "facility_software", "time_slots", "trg_bookings_valid_slot"} <= names)

    def test_tc_db_02_create_booking(self):
        fid, d, s = free_slot(self.db)
        ok, msg = self.db.create_booking(fid, self.stu["user_id"], d, s, "Study")
        self.assertTrue(ok and "confirmed" in msg)

    def test_tc_db_03_double_booking_rejected(self):
        fid, d, s = free_slot(self.db)
        self.db.create_booking(fid, self.stu["user_id"], d, s, "a")
        self.assertFalse(self.db.create_booking(fid, self.fac["user_id"], d, s, "b")[0])

    def test_tc_db_04_other_slot_same_room(self):
        fid, d, s = free_slot(self.db)
        self.db.create_booking(fid, self.stu["user_id"], d, s, "a")
        taken = {b["time_slot"] for b in self.db.bookings_on(d) if b["facility_id"] == fid}
        other = next(x for x in self.slots if x not in taken)
        self.assertTrue(self.db.create_booking(fid, self.stu["user_id"], d, other, "b")[0])

    def test_tc_db_05_same_slot_other_room(self):
        fid, d, s = free_slot(self.db)
        self.db.create_booking(fid, self.stu["user_id"], d, s, "a")
        taken = {b["facility_id"] for b in self.db.bookings_on(d) if b["time_slot"] == s}
        other = next(f["facility_id"] for f in self.db.facilities() if f["facility_id"] not in taken)
        self.assertTrue(self.db.create_booking(other, self.stu["user_id"], d, s, "b")[0])

    def test_tc_db_06_rebook_after_cancel(self):
        fid, d, s = free_slot(self.db)
        _, msg = self.db.create_booking(fid, self.stu["user_id"], d, s, "a")
        self.db.cancel_booking(_bid(msg), self.stu["user_id"], "Student")
        self.assertTrue(self.db.create_booking(fid, self.fac["user_id"], d, s, "b")[0])

    def test_tc_db_07_insert_trigger(self):
        fid, d, s = free_slot(self.db)
        _, msg = self.db.create_booking(fid, self.stu["user_id"], d, s, "a")
        self.assertEqual(len(self.db.query("SELECT 1 FROM audit_logs WHERE booking_id=? AND event_type='BOOKING_CREATED'", (_bid(msg),))), 1)

    def test_tc_db_08_eight_thread_race(self):
        fid, d, s = free_slot(self.db)
        ok, rej, _ = stress_test(self.db, fid, d, s, self.adm["user_id"])
        self.assertEqual((ok, rej), (1, 7))
        self.assertEqual(self.db.double_bookings(), 0)

    def test_tc_db_09_cancel_trigger(self):
        fid, d, s = free_slot(self.db)
        _, msg = self.db.create_booking(fid, self.stu["user_id"], d, s, "a")
        self.db.cancel_booking(_bid(msg), self.stu["user_id"], "Student")
        self.assertEqual(len(self.db.query("SELECT 1 FROM audit_logs WHERE booking_id=? AND event_type='BOOKING_CANCELLED'", (_bid(msg),))), 1)

    def test_tc_db_10_invalid_facility(self):
        self.assertFalse(self.db.create_booking(999999, self.stu["user_id"], self.tomorrow, self.slots[0], "x")[0])


class TestNL2SQL(_Fixture):
    def test_tc_nl_01_vram(self):
        rows = self.nl.execute("labs with at least 16GB VRAM")[2]
        self.assertTrue(rows and all(r["gpu_vram_gb"] >= 16 for r in rows))

    def test_tc_nl_02_panel(self):
        rows = self.nl.execute("OLED screens")[2]
        self.assertTrue(rows and all(r["display_panel"] == "OLED" for r in rows))

    def test_tc_nl_03_capacity(self):
        rows = self.nl.execute("room for 40 students")[2]
        self.assertTrue(rows and all(r["capacity"] >= 40 for r in rows))

    def test_tc_nl_04_software(self):
        rows = self.nl.execute("labs with PyTorch")[2]
        self.assertTrue(rows and all("PyTorch" in r["software"] for r in rows))

    def test_tc_nl_05_free_slot(self):
        fid = self.db.facilities()[0]["facility_id"]
        with self.db.lock:
            self.db.conn.execute("UPDATE bookings SET status='Cancelled' WHERE booking_date=? AND time_slot=?", (self.tomorrow, self.slots[1]))
        self.db.create_booking(fid, self.stu["user_id"], self.tomorrow, self.slots[1], "taken")
        sql, expl, rows = self.nl.execute("free rooms tomorrow at 10am")
        self.assertNotIn(fid, [r["facility_id"] for r in rows])

    def test_tc_nl_06_ram_vs_vram(self):
        sql = self.nl.execute("labs with 64GB RAM")[0]
        self.assertIn("f.ram_gb >= 64", sql)
        self.assertNotIn("gpu_vram_gb >=", sql)

    def test_tc_nl_07_drop_blocked(self):
        with self.assertRaises(PermissionError):
            self.nl.execute("DROP TABLE bookings")

    def test_tc_nl_08_chained_injection_blocked(self):
        for a in ["labs; DELETE FROM users", "x' OR 1=1 --", "update facilities set capacity=0", "insert into users values (1)"]:
            with self.assertRaises(PermissionError):
                self.nl.execute(a)

    def test_tc_nl_09_shape_latency(self):
        t0 = time.perf_counter()
        sql, expl, rows = self.nl.execute("lab with 12GB GPU and IPS for 25 students free tomorrow at 2pm")
        self.assertLess((time.perf_counter() - t0) * 1000, 200)
        self.assertTrue(sql.startswith("SELECT") and isinstance(expl, list) and isinstance(rows, list))


class TestHardware(_Fixture):
    def test_tc_hw_01_range_and_order(self):
        r = self.hw.score_labs()
        self.assertTrue(r and all(0 <= x["score"] <= 100 for x in r))
        self.assertEqual([x["score"] for x in r], sorted((x["score"] for x in r), reverse=True))

    def test_tc_hw_02_weights(self):
        top = next(x for x in self.hw.score_labs() if x["room_code"] == "LAB-X900")
        self.assertEqual(top["score"], 100)
        self.assertEqual([round(p) for p in top["parts"]], [40, 25, 20, 15])

    def test_tc_hw_03_filters(self):
        r = self.hw.score_labs(16, "IPS", "PyTorch")
        self.assertTrue(r and all(x["gpu_vram_gb"] >= 16 and x["display_panel"] == "IPS" and "PyTorch" in x["software"] for x in r))


class TestML(_Fixture):
    def test_tc_ml_01_bounds(self):
        for i in range(7):
            fc = self.hw.forecast((dt.date.today() + dt.timedelta(days=i)).isoformat())
            self.assertEqual(len(fc), len(self.slots))
            self.assertTrue(all(0 <= x["load"] <= 1 for x in fc))

    def test_tc_ml_02_formula(self):
        self.assertAlmostEqual(HardwareAndMLEngine.predict(0.8, 1.1, 0.5), 0.65 * 0.88 + 0.35 * 0.5 + 0.08)

    def test_tc_ml_03_monotonic(self):
        fid, d, s = free_slot(self.db)
        before = next(x["load"] for x in self.hw.forecast(d) if x["slot"] == s)
        self.db.create_booking(fid, self.stu["user_id"], d, s, "x")
        self.assertGreater(next(x["load"] for x in self.hw.forecast(d) if x["slot"] == s), before)

    def test_tc_ml_04_trained_from_history(self):
        m = self.hw.train()
        self.assertTrue(m["trained"])
        self.assertIsNotNone(m["mae"])
        self.assertLess(m["mae"], 0.5)
        self.assertGreater(m["prior"][1], m["prior"][4])      # seeded history: 10:00 busier than 16:00


class TestRBAC(_Fixture):
    def test_tc_rbac_01_audit_view_admin_only(self):
        self.assertIn("audit", RBAC_VIEWS["Administrator"])
        self.assertNotIn("audit", RBAC_VIEWS["Student"])
        self.assertNotIn("audit", RBAC_VIEWS["Faculty"])

    def test_tc_rbac_02_student_cannot_cancel_others(self):
        fid, d, s = free_slot(self.db)
        _, msg = self.db.create_booking(fid, self.stu2["user_id"], d, s, "theirs")
        self.assertFalse(self.db.cancel_booking(_bid(msg), self.stu["user_id"], "Student")[0])

    def test_tc_rbac_03_admin_cancels_any(self):
        fid, d, s = free_slot(self.db)
        _, msg = self.db.create_booking(fid, self.stu["user_id"], d, s, "x")
        self.assertTrue(self.db.cancel_booking(_bid(msg), self.adm["user_id"], "Administrator")[0])

    def test_tc_rbac_04_booker_visibility(self):
        b = {"user_id": self.stu2["user_id"], "purpose": "Group study", "full_name": "Student Two"}
        self.assertEqual(booking_label("Student", self.stu["user_id"], b), ("Booked", ""))
        self.assertEqual(booking_label("Faculty", self.fac["user_id"], b), ("Group study", "Student Two"))


class TestAuth(_Fixture):
    def test_tc_auth_01_valid_login(self):
        u, msg = self.auth.login("student1", DEMO_PASSWORD)
        self.assertEqual(u["username"], "student1")
        self.assertTrue(self.db.query("SELECT 1 FROM security_events WHERE event_type='SIGN_IN' AND username='student1'"))

    def test_tc_auth_02_lockout_after_5_failures(self):
        for _ in range(MAX_FAILED):
            u, msg = self.auth.login("student1", "wrong-pass1")
        self.assertIn("locked", msg)
        self.assertIsNone(self.auth.login("student1", DEMO_PASSWORD)[0])

    def test_tc_auth_03_password_policy_and_change(self):
        self.auth.login("student2", DEMO_PASSWORD)
        self.assertIsNotNone(self.auth.change_password("short"))
        self.assertIsNone(self.auth.change_password("NewPass123"))
        self.auth.logout()
        self.assertIsNotNone(self.auth.login("student2", "NewPass123")[0])


class TestSecurityAndData(_Fixture):
    def test_tc_sec_01_readonly_connection(self):
        with self.assertRaises(sqlite3.Error):
            self.db.readonly().execute("DELETE FROM bookings")

    def test_tc_sec_02_harmless_words_not_blocked(self):
        self.nl.execute("show updated labs where I can create a project")      # must not raise

    def test_tc_sec_03_invalid_slot_rejected_by_trigger(self):
        ok, msg = self.db.create_booking(self.db.facilities()[0]["facility_id"], self.stu["user_id"], self.tomorrow, "25:00 - 26:00", "x")
        self.assertFalse(ok)
        self.assertIn("not a valid time slot", msg)

    def test_tc_sec_04_audit_logs_only_real_bookings(self):
        fid, d, s = free_slot(self.db)
        self.db.create_booking(fid, self.stu["user_id"], d, s, "a")
        self.db.create_booking(fid, self.fac["user_id"], d, s, "b")           # rejected -> security_events
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM audit_logs WHERE booking_id = 0")["n"], 0)
        self.assertTrue(self.db.query("SELECT 1 FROM security_events WHERE event_type='BOOKING_REJECTED'"))

    def test_tc_norm_01_facility_software_normalised(self):
        f = self.db.one("SELECT * FROM facilities WHERE room_code='LAB-A101'")
        rows = {r["software"] for r in self.db.query("SELECT software FROM facility_software WHERE facility_id=?", (f["facility_id"],))}
        self.assertEqual(rows, {s.strip() for s in f["installed_software"].split(",")})


SUITES = [("ResourceDatabase (SDD tc_db)", TestDatabase), ("NL2SQLEngine (SDD tc_nl)", TestNL2SQL), ("Hardware scoring (SDD tc_hw)", TestHardware),
          ("ML forecast (SDD tc_ml + tc_ml_04)", TestML), ("RBAC (SDD tc_rbac)", TestRBAC), ("Authentication (new)", TestAuth),
          ("Security & data fixes (new)", TestSecurityAndData)]


class VerificationSuite:
    @staticmethod
    def run() -> int:
        print(f"\n{APP_TITLE} v{VERSION} - verification suite\n" + "=" * 66)
        total = passed = 0
        for name, cls in SUITES:
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(cls)
            ids = [t.id().split(".")[-1] for t in suite]
            res = unittest.TestResult()
            suite.run(res)
            bad = {t.id().split(".")[-1] for t, _ in res.failures + res.errors}
            total += len(ids)
            passed += len(ids) - len(bad)
            print(f"\n{name}  ({len(ids) - len(bad)}/{len(ids)})")
            for tid in ids:
                parts = tid.replace("test_", "").split("_")
                print(f"  [{'FAIL' if tid in bad else 'PASS'}] {'_'.join(parts[:3])}  {' '.join(parts[3:])}")
            for t, tb in res.failures + res.errors:
                print("     " + tb.strip().splitlines()[-1])
        print("\n" + "=" * 66 + f"\n{passed}/{total} tests passed" + ("  -  ALL PASS" if passed == total else "") + "\n")
        return 0 if passed == total else 1


def cli_set_password(path: str, username: str) -> int:
    db = ResourceDatabase(path, seed_if_empty=False)
    u = db.one("SELECT * FROM users WHERE lower(username) = ?", (username.lower(),))
    if not u:
        print(f"No user called {username!r}.")
        return 1
    pw = getpass.getpass(f"New password for {u['username']} ({u['full_name']}): ")
    if AuthService.policy_error(pw):
        print(AuthService.policy_error(pw))
        return 1
    if getpass.getpass("Repeat it: ") != pw:
        print("The passwords don't match.")
        return 1
    db.write("UPDATE users SET password_hash = ?, must_change_password = 0, failed_attempts = 0, locked_until = NULL, password_changed_at = ? "
             "WHERE user_id = ?", (AuthService.hash_password(pw, AuthService(db).salt_mode()), now_s(), u["user_id"]))
    db.event("PASSWORD_RESET", "Set from console", u["user_id"], u["username"], "warning")
    print("Password updated.")
    return 0


# =============================================================================
#  GUI  -  DesktopGUI
# =============================================================================
def launch_gui(db_path: Optional[str], _hook=None) -> None:
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog, font as tkfont

    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    THEMES = {
        "dark": dict(bg="#070d18", panel="#0e1627", panel2="#132039", side="#0a1222", line="#1f2d48", ink="#e7eef8", mut="#8fa0ba",
                     acc="#38bdf8", accink="#04121d", accbg="#0c2c42", ok="#34d399", warn="#fbbf24", warnbg="#2e230b", bad="#fb7185",
                     badbg="#341320", c=["#38bdf8", "#a78bfa", "#34d399", "#fbbf24"], code="#050a13", codeink="#d7e3f4"),
        "light": dict(bg="#f2f5fa", panel="#ffffff", panel2="#eaf0f8", side="#ffffff", line="#d7e0ec", ink="#0b1322", mut="#56677f",
                      acc="#0477b5", accink="#ffffff", accbg="#dff0fb", ok="#0e8a5f", warn="#b45309", warnbg="#fdf0d9", bad="#c81e47",
                      badbg="#fde4ea", c=["#0477b5", "#7c3aed", "#0e8a5f", "#c26a0a"], code="#0b1322", codeink="#d7e3f4"),
    }
    TITLES = {"home": "Home", "search": "Find a room (NL2SQL)", "book": "Timetable & booking", "mine": "My bookings",
              "matcher": "Lab matcher & forecast", "allbook": "All bookings", "users": "Users", "audit": "Audit & security log"}

    class DesktopGUI:
        def __init__(self, root: tk.Tk, db: ResourceDatabase):
            self.root, self.db = root, db
            self.auth, self.nl, self.hw = AuthService(db), NL2SQLEngine(db), HardwareAndMLEngine(db)
            self.days = [(dt.date.today() + dt.timedelta(days=i)).isoformat() for i in range(14)]
            self.theme = "dark"
            self.T = THEMES[self.theme]
            self.events: "queue.Queue" = queue.Queue()
            self.last_activity = time.time()
            self.container = None
            self.page = None
            root.title(f"{APP_TITLE} v{VERSION}")
            root.geometry("1180x760")
            root.minsize(1040, 680)
            fams = set(tkfont.families())
            ui = next((f for f in ["Segoe UI", "Inter", "Helvetica Neue", "SF Pro Text", "Ubuntu", "DejaVu Sans"] if f in fams), "TkDefaultFont")
            mono = next((f for f in ["Cascadia Mono", "Consolas", "JetBrains Mono", "Menlo", "DejaVu Sans Mono"] if f in fams), "TkFixedFont")
            self.F = dict(base=(ui, 10), small=(ui, 9), bold=(ui, 10, "bold"), h1=(ui, 17, "bold"), h2=(ui, 12, "bold"), kpi=(ui, 19, "bold"),
                          big=(ui, 22, "bold"), nav=(ui, 11), navb=(ui, 11, "bold"), mono=(mono, 10), title=(ui, 22, "bold"))
            self.style = ttk.Style(root)
            self.style.theme_use("clam")
            self.styles()
            self.show_login()
            root.protocol("WM_DELETE_WINDOW", self.on_close)
            for seq in ("<Any-KeyPress>", "<Any-Button>", "<Motion>"):
                root.bind_all(seq, lambda e: setattr(self, "last_activity", time.time()), add="+")
            root.after(80, self.pump)
            root.after(30_000, self.idle_check)

        # ---------------------------------------------------------------- basics
        @property
        def user(self):
            return self.auth.user

        @property
        def role(self):
            return self.auth.user["role"] if self.auth.user else ""

        def pump(self):
            try:
                while True:
                    self.events.get_nowait()()
            except queue.Empty:
                pass
            self.root.after(80, self.pump)

        def idle_check(self):
            if self.user and time.time() - self.last_activity > IDLE_MINUTES * 60:
                self.auth.logout("Timed out", "TIMED_OUT")
                self.show_login("You were signed out after 15 minutes without activity.")
            self.root.after(30_000, self.idle_check)

        def on_close(self):
            if self.user:
                self.auth.logout("App closed", "APP_CLOSED")
            self.root.destroy()

        def nice(self, d: str) -> str:
            x = dt.date.fromisoformat(d)
            return x.strftime("%a %d %b") + ("  (today)" if x == dt.date.today() else "")

        def day_of(self, label: str) -> str:
            return next(d for d in self.days if self.nice(d) == label)

        def clear(self):
            if self.container is not None:
                self.container.destroy()
            self.container = ttk.Frame(self.root)
            self.container.pack(fill="both", expand=True)

        def card(self, parent, pad=(16, 12), **grid):
            f = ttk.Frame(parent, style="Card.TFrame", padding=pad)
            if grid:
                f.grid(**grid)
            return f

        def canvas(self, parent, bg=None, **kw):
            return tk.Canvas(parent, highlightthickness=0, bd=0, bg=bg or self.T["panel"], **kw)

        def code(self, parent, **kw):
            t = tk.Text(parent, relief="flat", font=self.F["mono"], bg=self.T["code"], fg=self.T["codeink"], insertbackground=self.T["codeink"], **kw)
            for tag, col in (("kw", "#7dd3fc"), ("st", "#86efac"), ("nu", "#fbbf24"), ("bad", "#fb7185"), ("ok", "#34d399"), ("mut", "#8fa0ba")):
                t.tag_configure(tag, foreground=col)
            return t

        @staticmethod
        def rrect(c, x1, y1, x2, y2, r=8, **kw):
            pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
            return c.create_polygon(pts, smooth=True, **kw)

        def tree(self, parent, cols, heads, widths, height=8, right=(), stretch=()):
            fr = ttk.Frame(parent, style="In.TFrame")
            tv = ttk.Treeview(fr, columns=cols, show="headings", height=height)
            for c, h, w in zip(cols, heads, widths):
                tv.heading(c, text=h, anchor="e" if c in right else "w")
                tv.column(c, width=w, minwidth=40, anchor="e" if c in right else "w", stretch=c in stretch)
            sb = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
            tv.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            tv.pack(side="left", fill="both", expand=True)
            for tag, col in (("bad", self.T["bad"]), ("warn", self.T["warn"]), ("mut", self.T["mut"]), ("ok", self.T["ok"])):
                tv.tag_configure(tag, foreground=col)
            return fr, tv

        def say(self, msg, ok=True):
            try:
                self.status_lbl.configure(text=msg, foreground=self.T["ok"] if ok else self.T["bad"])
            except (tk.TclError, AttributeError):
                pass

        def center(self, d):
            d.update_idletasks()
            x = self.root.winfo_rootx() + (self.root.winfo_width() - d.winfo_width()) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - d.winfo_height()) // 3
            d.geometry(f"+{max(0, x)}+{max(0, y)}")
            d.grab_set()

        def dialog(self, title):
            d = tk.Toplevel(self.root)
            d.title(title)
            d.configure(bg=self.T["panel"])
            d.resizable(False, False)
            d.transient(self.root)
            f = ttk.Frame(d, style="Card.TFrame", padding=24)
            f.pack(fill="both", expand=True)
            return d, f

        # ---------------------------------------------------------------- sign-in
        def show_login(self, notice: str = ""):
            self.clear()
            T = self.T
            w = ttk.Frame(self.container)
            w.pack(fill="both", expand=True)
            w.columnconfigure(0, weight=5)
            w.columnconfigure(1, weight=4, minsize=430)
            w.rowconfigure(0, weight=1)
            art = self.canvas(w, bg=T["side"])
            art.grid(row=0, column=0, sticky="nsew")
            art.bind("<Configure>", lambda e: self.draw_art(art))
            right = ttk.Frame(w, style="Top.TFrame", padding=(56, 40))
            right.grid(row=0, column=1, sticky="nsew")
            box = ttk.Frame(right, style="Top.TFrame")
            box.place(relx=0.5, rely=0.5, anchor="center", relwidth=1)
            ttk.Label(box, text="Sign in", style="Title.Top.TLabel").pack(anchor="w")
            ttk.Label(box, text="Use your university username.", style="Mut.Top.TLabel").pack(anchor="w", pady=(4, 22))
            self.l_user, self.l_pass, self.l_show = tk.StringVar(), tk.StringVar(), tk.BooleanVar()
            ttk.Label(box, text="Username", style="Lab.Top.TLabel").pack(anchor="w")
            eu = ttk.Entry(box, textvariable=self.l_user, font=self.F["h2"])
            eu.pack(fill="x", ipady=6, pady=(4, 14))
            ttk.Label(box, text="Password", style="Lab.Top.TLabel").pack(anchor="w")
            ep = ttk.Entry(box, textvariable=self.l_pass, show="•", font=self.F["h2"])
            ep.pack(fill="x", ipady=6, pady=(4, 8))
            ttk.Checkbutton(box, text="Show password", variable=self.l_show, style="Top.TCheckbutton",
                            command=lambda: ep.configure(show="" if self.l_show.get() else "•")).pack(anchor="w")
            self.l_btn = ttk.Button(box, text="Sign in", style="Accent.TButton", command=self.do_login)
            self.l_btn.pack(fill="x", pady=(20, 10), ipady=4)
            self.l_msg = ttk.Label(box, text=notice, style="Bad.Top.TLabel" if notice else "Mut.Top.TLabel", wraplength=320, justify="left")
            self.l_msg.pack(anchor="w")
            ttk.Label(box, text=f"Forgot your password? Ask an administrator to reset it.\n\n{os.path.basename(self.db.path)} · v{VERSION}",
                      style="Mut.Top.TLabel", justify="left", wraplength=320).pack(anchor="w", pady=(26, 0))
            ttk.Button(box, text="Light / dark", style="Link.Top.TButton", command=self.toggle_theme).pack(anchor="w", pady=(8, 0))
            eu.bind("<Return>", lambda e: ep.focus_set())
            ep.bind("<Return>", lambda e: self.do_login())
            eu.focus_set()

        def draw_art(self, c):
            T = self.T
            c.delete("all")
            W, H = c.winfo_width(), c.winfo_height()
            gx, gy, gw, gh = W * .12, H * .40, W * .76, H * .44
            cw, rh = gw / 5, gh / 8
            booked = {(0, 1), (0, 3), (1, 0), (1, 2), (2, 4), (3, 1), (3, 2), (4, 0), (5, 3), (6, 1), (6, 4), (7, 2)}
            for r in range(8):
                for k in range(5):
                    x1, y1, x2, y2 = gx + k * cw + 4, gy + r * rh + 4, gx + (k + 1) * cw - 4, gy + (r + 1) * rh - 4
                    if (r, k) == (4, 3):
                        self.rrect(c, x1, y1, x2, y2, r=6, fill=T["acc"], outline="")
                    elif (r, k) in booked:
                        self.rrect(c, x1, y1, x2, y2, r=6, fill=T["panel2"], outline="")
                    else:
                        self.rrect(c, x1, y1, x2, y2, r=6, fill="", outline=T["line"], dash=(3, 3))
            c.create_text(gx, H * .12, anchor="nw", text="Smart University", fill=T["ink"], font=self.F["title"])
            c.create_text(gx, H * .12 + 36, anchor="nw", text="Resource Optimizer", fill=T["acc"], font=self.F["title"])
            c.create_text(gx, H * .12 + 84, anchor="nw", width=gw, fill=T["mut"], font=self.F["nav"],
                          text="Find the right lab, book it without clashes, and come when it's quiet.\nCCSIT · Imam Abdulrahman Bin Faisal University")
            c.create_text(gx, H - 30, anchor="sw", fill=T["mut"], font=self.F["small"], text=f"Group 5MA2 · Team 6 · v{VERSION}")

        def do_login(self):
            u, p = self.l_user.get(), self.l_pass.get()
            if not u.strip() or not p:
                self.l_msg.configure(text="Enter your username and password.", style="Bad.Top.TLabel")
                return
            self.l_btn.configure(state="disabled", text="Signing in…")

            def work():
                try:
                    res = self.auth.login(u, p)
                except sqlite3.Error as e:
                    res = (None, f"Database error: {e}")
                self.events.put(lambda: self.after_login(*res))
            threading.Thread(target=work, daemon=True).start()

        def after_login(self, user, msg):
            if not user:
                self.l_btn.configure(state="normal", text="Sign in")
                self.l_msg.configure(text=msg, style="Bad.Top.TLabel")
                self.l_pass.set("")
                return
            if user["must_change_password"]:
                self.password_dialog(first=True)
            else:
                self.show_shell()

        def password_dialog(self, first=False):
            d, f = self.dialog("Change password")
            ttk.Label(f, text="Choose a new password" if first else "Change password", style="H1.Card.TLabel").pack(anchor="w")
            ttk.Label(f, text=("First sign-in, or your password was reset.\n" if first else "") + "At least 8 characters, letters and numbers.",
                      style="Mut.Card.TLabel", justify="left").pack(anchor="w", pady=(4, 14))
            p1, p2 = tk.StringVar(), tk.StringVar()
            msg = ttk.Label(f, text="", style="Bad.Card.TLabel")

            def save(_e=None):
                if p1.get() != p2.get():
                    msg.configure(text="The two passwords don't match.")
                    return
                err = self.auth.change_password(p1.get())
                if err:
                    msg.configure(text=err)
                    return
                d.destroy()
                if first:
                    self.show_shell()
                self.say("Password changed.")

            def cancel():
                d.destroy()
                if first:
                    self.auth.logout("Password change skipped")
                    self.show_login("You need to set a new password before continuing.")

            for lab, var in (("New password", p1), ("Repeat new password", p2)):
                ttk.Label(f, text=lab, style="Mut.Card.TLabel").pack(anchor="w")
                e = ttk.Entry(f, textvariable=var, show="•", width=36, font=self.F["base"])
                e.pack(fill="x", ipady=4, pady=(3, 10))
                e.bind("<Return>", save)
            msg.pack(anchor="w")
            row = ttk.Frame(f, style="In.TFrame")
            row.pack(fill="x", pady=(12, 0))
            ttk.Button(row, text="Save password", style="Accent.TButton", command=save).pack(side="right")
            ttk.Button(row, text="Sign out" if first else "Cancel", style="Ghost.TButton", command=cancel).pack(side="right", padx=8)
            d.protocol("WM_DELETE_WINDOW", cancel)
            self.center(d)

        # ---------------------------------------------------------------- shell
        def show_shell(self, page=None):
            self.clear()
            T, u = self.T, self.user
            side = ttk.Frame(self.container, style="Side.TFrame", padding=(14, 18), width=230)
            side.pack(side="left", fill="y")
            side.pack_propagate(False)
            logo = self.canvas(side, bg=T["side"], width=36, height=36)
            logo.pack(anchor="w")
            self.rrect(logo, 1, 1, 35, 35, r=9, fill=T["acc"], outline="")
            for y, wd in ((10, 17), (18, 11), (26, 7)):
                logo.create_line(8, y, 8 + wd, y, fill=T["side"], width=3, capstyle="round")
            logo.create_oval(20, 19, 29, 28, outline=T["side"], width=3)
            ttk.Label(side, text="Resource Optimizer", style="Bold.Side.TLabel").pack(anchor="w", pady=(10, 0))
            ttk.Label(side, text=f"CCSIT · IAU · v{VERSION}", style="Mut.Side.TLabel").pack(anchor="w", pady=(0, 18))
            self.nav = {}
            for key in RBAC_VIEWS[self.role]:
                b = ttk.Button(side, text=TITLES[key], style="Nav.TButton", command=lambda k=key: self.go(k))
                b.pack(fill="x", pady=1)
                self.nav[key] = b
            bot = ttk.Frame(side, style="Side.TFrame")
            bot.pack(side="bottom", fill="x")
            ttk.Label(bot, text=clean_name(u["full_name"]), style="Bold.Side.TLabel", wraplength=190).pack(anchor="w")
            badge = {"Student": "Ok", "Faculty": "Warn", "Administrator": "Bad"}[self.role]
            ttk.Label(bot, text=f"{u['role']} · {u['username']}", style=f"{badge}.Side.TLabel").pack(anchor="w", pady=(2, 10))
            for txt, fn in (("Change password", self.password_dialog), ("Light / dark", self.toggle_theme), ("Sign out", self.sign_out)):
                ttk.Button(bot, text=txt, style="SideGhost.TButton", command=fn).pack(fill="x", pady=1)
            main = ttk.Frame(self.container)
            main.pack(side="left", fill="both", expand=True)
            head = ttk.Frame(main, padding=(26, 18, 26, 6))
            head.pack(fill="x")
            self.title_lbl = ttk.Label(head, text="", style="H1.TLabel")
            self.title_lbl.pack(side="left")
            self.status_lbl = ttk.Label(head, text="", style="Mut.TLabel")
            self.status_lbl.pack(side="right")
            self.body = ttk.Frame(main, padding=(26, 6, 26, 18))
            self.body.pack(fill="both", expand=True)
            self.go(page or "home")

        def go(self, key, **kw):
            if key not in RBAC_VIEWS[self.role]:
                key = "home"
            self.page = key
            for k, b in self.nav.items():
                b.configure(style="NavOn.TButton" if k == key else "Nav.TButton")
            for w in self.body.winfo_children():
                w.destroy()
            title = TITLES[key]
            if key == "home":
                h = dt.datetime.now().hour
                title = ("Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening") + f", {clean_name(self.user['full_name']).split()[0]}"
            self.title_lbl.configure(text=title)
            self.status_lbl.configure(text=dt.date.today().strftime("%A %d %B %Y"), foreground=self.T["mut"])
            getattr(self, "page_" + key)(self.body, **kw)

        def sign_out(self):
            self.auth.logout()
            self.show_login("You have signed out.")
            self.l_msg.configure(style="Mut.Top.TLabel")

        def toggle_theme(self):
            self.theme = "light" if self.theme == "dark" else "dark"
            self.T = THEMES[self.theme]
            self.styles()
            self.show_shell(self.page) if self.user else self.show_login()

        # ================================================================ views
        def kpis(self, parent, items):
            row = ttk.Frame(parent)
            row.pack(fill="x", pady=(0, 14))
            for i, (lab, val, sub, good) in enumerate(items):
                row.columnconfigure(i, weight=1, uniform="k")
                c = self.card(row, row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 12, 0))
                ttk.Label(c, text=lab, style="Mut.Card.TLabel").pack(anchor="w")
                ttk.Label(c, text=val, style="KpiOk.Card.TLabel" if good else "Kpi.Card.TLabel").pack(anchor="w")
                ttk.Label(c, text=sub, style="Mut.Card.TLabel").pack(anchor="w")

        def page_home(self, b):
            d0 = dt.date.today().isoformat()
            fc = self.hw.forecast(self.days[0])
            q = min(fc, key=lambda x: x["load"])
            hm = dt.datetime.now().strftime("%H:%M")
            cur = next((s["label"] for s in self.db.slots() if s["start_time"] <= hm < s["end_time"]), None)
            taken = {(x["facility_id"], x["time_slot"]) for x in self.db.bookings_on(d0)}
            free_now = sum(1 for f in self.db.facilities() if cur and (f["facility_id"], cur) not in taken)
            if self.role == "Administrator":
                week = self.db.one("SELECT COUNT(*) n FROM bookings WHERE status='Confirmed' AND booking_date BETWEEN ? AND ?",
                                   (d0, (dt.date.today() + dt.timedelta(days=6)).isoformat()))["n"]
                fails = self.db.one("SELECT COUNT(*) n FROM security_events WHERE event_type IN ('SIGN_IN_FAILED','ACCOUNT_LOCKED') AND occurred_at >= ?",
                                    ((dt.datetime.now() - dt.timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),))["n"]
                dup = self.db.double_bookings()
                self.kpis(b, [("Bookings, next 7 days", str(week), "confirmed", False), ("Rooms free right now", str(free_now) if cur else "-", cur or "outside teaching hours", False),
                              ("Failed sign-ins, 24 h", str(fails), "see Audit & security log", fails == 0), ("Double-bookings", str(dup), "the database blocks them", dup == 0)])
            else:
                mine = self.db.one("SELECT COUNT(*) n FROM bookings WHERE user_id=? AND status='Confirmed' AND booking_date>=?", (self.user["user_id"], d0))["n"]
                self.kpis(b, [("Your upcoming bookings", str(mine), "see My bookings", False), ("Rooms free right now", str(free_now) if cur else "-", cur or "outside teaching hours", False),
                              ("Quietest slot today", q["slot"][:5], f"{round(q['load'] * 100)}% predicted load", True),
                              ("Labs available", str(len(self.db.facilities())), "with GPU and software details", False)])
            ask = self.card(b)
            ask.pack(fill="x", pady=(0, 14))
            ask.columnconfigure(0, weight=1)
            ttk.Label(ask, text="What do you need?", style="H2.Card.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
            qv = tk.StringVar()
            e = ttk.Entry(ask, textvariable=qv, font=self.F["h2"])
            e.grid(row=1, column=0, sticky="ew", ipady=5)
            go = lambda *_: self.go("search", query=qv.get())
            e.bind("<Return>", go)
            ttk.Button(ask, text="Search", style="Accent.TButton", command=go).grid(row=1, column=1, padx=(10, 0))
            ttk.Label(ask, text="Try “lab with PyTorch free tomorrow at 10am” or “study room for 6 people”", style="Mut.Card.TLabel").grid(row=2, column=0, sticky="w", pady=(6, 0))
            c = self.card(b)
            c.pack(fill="both", expand=True)
            hdr = ttk.Frame(c, style="In.TFrame")
            hdr.pack(fill="x", pady=(0, 8))
            if self.role == "Administrator":
                ttk.Label(hdr, text="Recent booking activity", style="H2.Card.TLabel").pack(side="left")
                fr, tv = self.tree(c, ("t", "e", "u", "d"), ("Time", "Event", "User", "Details"), (145, 160, 110, 380), stretch=("d",))
                for a in self.db.query("SELECT a.*, u.username FROM audit_logs a LEFT JOIN users u USING(user_id) "
                                       "WHERE a.event_type LIKE 'BOOKING_%' ORDER BY log_id DESC LIMIT 50"):
                    tv.insert("", "end", values=(a["logged_at"], a["event_type"], a["username"] or "-", a["details"]),
                              tags=("warn",) if "CANCEL" in a["event_type"] else ())
            else:
                ttk.Label(hdr, text="Your upcoming bookings", style="H2.Card.TLabel").pack(side="left")
                ttk.Button(hdr, text="Book a room", style="Ghost.TButton", command=lambda: self.go("book")).pack(side="right")
                fr, tv = self.tree(c, ("d", "s", "r", "p"), ("Date", "Time", "Room", "Purpose"), (130, 120, 220, 300), stretch=("p",))
                rows = self.db.query("SELECT b.*, f.room_code, f.facility_name FROM bookings b JOIN facilities f USING(facility_id) "
                                     "WHERE b.user_id=? AND b.status='Confirmed' AND b.booking_date>=? ORDER BY b.booking_date, b.time_slot", (self.user["user_id"], d0))
                for r in rows:
                    tv.insert("", "end", values=(self.nice(r["booking_date"]), r["time_slot"], f"{r['room_code']} · {r['facility_name']}", r["purpose"]))
                if not rows:
                    tv.insert("", "end", values=("", "", "", "No upcoming bookings. Use Timetable & booking."), tags=("mut",))
            fr.pack(fill="both", expand=True)

        # ---- NL2SQL ---------------------------------------------------------
        def page_search(self, b, query=""):
            b.columnconfigure(0, weight=3)
            b.columnconfigure(1, weight=2)
            b.rowconfigure(2, weight=1)
            ask = self.card(b, row=0, column=0, columnspan=2, sticky="ew")
            ask.columnconfigure(0, weight=1)
            self.q = tk.StringVar(value=query or "labs with at least 16GB VRAM and IPS screens")
            e = ttk.Entry(ask, textvariable=self.q, font=self.F["h2"])
            e.grid(row=0, column=0, sticky="ew", ipady=6)
            e.bind("<Return>", lambda ev: self.run_search())
            ttk.Button(ask, text="Search", style="Accent.TButton", command=self.run_search).grid(row=0, column=1, padx=(10, 0))
            ex = ttk.Frame(ask, style="In.TFrame")
            ex.grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))
            chips = ["room for 30 students free tomorrow at 10am", "labs with PyTorch and 64GB RAM", "OLED screens", "study room"]
            if self.role == "Administrator":
                chips.append("DROP TABLE bookings; --")
            for t in chips:
                ttk.Button(ex, text=t, style="ChipBad.TButton" if "DROP" in t else "Chip.TButton", command=lambda s=t: (self.q.set(s), self.run_search())).pack(side="left", padx=(0, 6))
            c = self.card(b, row=1, column=0, sticky="nsew", pady=12)
            hdr = ttk.Frame(c, style="In.TFrame")
            hdr.pack(fill="x")
            ttk.Label(hdr, text="Generated SQL", style="H2.Card.TLabel").pack(side="left")
            self.gate = ttk.Label(hdr, text="", style="Ok.Card.TLabel")
            self.gate.pack(side="right")
            self.sql = self.code(c, height=10, wrap="none", padx=12, pady=10)
            self.sql.pack(fill="x", pady=(8, 6))
            self.sql_stats = ttk.Label(c, text="", style="Mut.Card.TLabel")
            self.sql_stats.pack(anchor="w")
            c2 = self.card(b, row=1, column=1, sticky="nsew", pady=12, padx=(12, 0))
            ttk.Label(c2, text="Understood", style="H2.Card.TLabel").pack(anchor="w")
            self.expl = ttk.Frame(c2, style="In.TFrame")
            self.expl.pack(fill="both", expand=True, pady=(8, 0))
            r = self.card(b, row=2, column=0, columnspan=2, sticky="nsew")
            hdr = ttk.Frame(r, style="In.TFrame")
            hdr.pack(fill="x", pady=(0, 8))
            ttk.Label(hdr, text="Rooms", style="H2.Card.TLabel").pack(side="left")
            self.rcount = ttk.Label(hdr, text="", style="Mut.Card.TLabel")
            self.rcount.pack(side="left", padx=10)
            ttk.Label(hdr, text="Double-click a room to book it", style="Mut.Card.TLabel").pack(side="right")
            fr, self.res_tv = self.tree(r, ("c", "n", "t", "s", "g", "v", "p", "m", "sw"), ("Room", "Name", "Type", "Seats", "GPU", "VRAM", "Panel", "RAM", "Software"),
                                        (75, 190, 110, 50, 120, 55, 50, 55, 200), height=5, right=("s", "v", "m"), stretch=("n", "sw"))
            fr.pack(fill="both", expand=True)
            self.res_tv.bind("<Double-1>", lambda e: self.res_tv.focus() and self.go("book", fid=int(self.res_tv.focus())))
            self.run_search()

        def run_search(self):
            text = self.q.get().strip()
            if not text:
                return
            for w in self.expl.winfo_children():
                w.destroy()
            self.sql.configure(state="normal")
            self.sql.delete("1.0", "end")
            self.res_tv.delete(*self.res_tv.get_children())
            t0 = time.perf_counter()
            try:
                sql, expl, rows = self.nl.execute(text)
            except PermissionError as e:
                self.db.event("QUERY_BLOCKED", f"SQL command in search box ({e}): {text[:150]}", self.user["user_id"], self.user["username"], "warning")
                self.gate.configure(text="Refused: looks like a SQL command", style="Bad.Card.TLabel")
                self.sql.insert("end", f"-- Refused: the search box takes plain English, not SQL ({e}).\n"
                                       "-- Searches also run on a read-only connection, so nothing could be changed anyway.\n"
                                       "-- The attempt was written to security_events.", "bad")
                self.sql.configure(state="disabled")
                self.sql_stats.configure(text="")
                ttk.Label(self.expl, text="SQL command detected", style="BadPill.TLabel").pack(anchor="w")
                self.rcount.configure(text="")
                self.say("Search refused and logged", False)
                return
            ms = (time.perf_counter() - t0) * 1000
            self.gate.configure(text="Read-only connection · parameterised", style="Ok.Card.TLabel")
            self.sql.insert("end", sql)
            for tag, rx in (("kw", r"\b(SELECT|FROM|WHERE|AND|NOT|IN|LIKE|ORDER|BY|DESC|COUNT|COLLATE|NOCASE)\b"), ("st", r"'[^']*'"), ("nu", r"(?<![\w'.:-])\d+(?![\w'.:-])")):
                for m in re.finditer(rx, sql):
                    self.sql.tag_add(tag, f"1.0+{m.start()}c", f"1.0+{m.end()}c")
            self.sql.configure(state="disabled")
            self.sql_stats.configure(text=f"Translated and run in {ms:.1f} ms  ·  target under 200 ms  ·  {len(rows)} row(s)")
            for x in expl:
                ttk.Label(self.expl, text=x, style="Pill.TLabel", wraplength=300).pack(anchor="w", pady=2)
            if not expl:
                ttk.Label(self.expl, text="No filters recognised, so every room is listed", style="WarnPill.TLabel").pack(anchor="w")
            for f in rows:
                self.res_tv.insert("", "end", iid=str(f["facility_id"]), values=(f["room_code"], f["facility_name"], f["facility_type"], f["capacity"],
                                   f["gpu_model"].replace("NVIDIA ", ""), f"{f['gpu_vram_gb']} GB", f["display_panel"], f"{f['ram_gb']} GB", f["software"]))
            self.rcount.configure(text=f"{len(rows)} of {len(self.db.facilities())}")
            self.say(f"Found {len(rows)} room(s) in {ms:.1f} ms")

        # ---- timetable ------------------------------------------------------
        def page_book(self, b, fid=None):
            b.columnconfigure(0, weight=1)
            b.rowconfigure(1, weight=1)
            bar = ttk.Frame(b)
            bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
            work = next((d for d in self.days if dt.date.fromisoformat(d).weekday() not in (4, 5)), self.days[0])
            self.tt_date = tk.StringVar(value=self.nice(work))
            ttk.Label(bar, text="Day").pack(side="left")
            dc = ttk.Combobox(bar, textvariable=self.tt_date, state="readonly", width=20, values=[self.nice(d) for d in self.days])
            dc.pack(side="left", padx=(6, 16))
            dc.bind("<<ComboboxSelected>>", lambda e: self.draw_tt())
            self.tt_type = tk.StringVar(value="All types")
            ttk.Label(bar, text="Type").pack(side="left")
            tc = ttk.Combobox(bar, textvariable=self.tt_type, state="readonly", width=18, values=["All types"] + sorted({f["facility_type"] for f in self.db.facilities()}))
            tc.pack(side="left", padx=6)
            tc.bind("<<ComboboxSelected>>", lambda e: self.draw_tt())
            leg = self.canvas(bar, bg=self.T["bg"], width=260, height=22)
            leg.pack(side="right")
            for i, (lab, fill, out) in enumerate([("Yours", self.T["accbg"], self.T["acc"]), ("Booked", self.T["panel2"], ""), ("Free", self.T["panel"], self.T["mut"])]):
                leg.create_rectangle(10 + i * 85, 6, 22 + i * 85, 18, fill=fill, outline=out)
                leg.create_text(28 + i * 85, 12, text=lab, anchor="w", fill=self.T["mut"], font=self.F["small"])
            wrap = self.card(b, pad=0, row=1, column=0, sticky="nsew")
            self.tt = self.canvas(wrap)
            vs = ttk.Scrollbar(wrap, orient="vertical", command=self.tt.yview)
            self.tt.configure(yscrollcommand=vs.set)
            vs.pack(side="right", fill="y")
            self.tt.pack(side="left", fill="both", expand=True)
            self.tt.bind("<Configure>", lambda e: self.draw_tt())
            self.tt.bind("<MouseWheel>", lambda e: self.tt.yview_scroll(int(-e.delta / 120), "units"))
            self.tt.bind("<Button-4>", lambda e: self.tt.yview_scroll(-2, "units"))
            self.tt.bind("<Button-5>", lambda e: self.tt.yview_scroll(2, "units"))
            self.tt.bind("<Button-1>", self.tt_click)
            self.flash = fid
            hint = "Click a free slot to book it. Click one of yours to cancel it." + (" As administrator you can cancel any booking." if can(self.role, "cancel_any") else "")
            ttk.Label(b, text=hint, style="Mut.TLabel").grid(row=2, column=0, sticky="w", pady=(8, 0))

        def draw_tt(self):
            c, T = self.tt, self.T
            c.delete("all")
            W = max(c.winfo_width(), 700)
            date = self.day_of(self.tt_date.get())
            slots = self.db.slots()
            facs = [f for f in self.db.facilities() if self.tt_type.get() in ("All types", f["facility_type"])]
            booked = {(x["facility_id"], x["time_slot"]): x for x in self.db.bookings_on(date)}
            hm = dt.datetime.now().strftime("%H:%M")
            left, head, rh, pad = 250, 34, 54, 5
            cw = (W - left - 10) / max(1, len(slots))
            c.create_text(14, head / 2, text="Room", anchor="w", fill=T["mut"], font=self.F["bold"])
            for i, s in enumerate(slots):
                c.create_text(left + i * cw + 8, head / 2, text=s["label"], anchor="w", fill=T["ink"], font=self.F["bold"])
            c.create_line(0, head, W, head, fill=T["line"])
            for r, f in enumerate(facs):
                y = head + r * rh
                if f["facility_id"] == self.flash:
                    c.create_rectangle(0, y, W, y + rh, fill=T["accbg"], outline="")
                c.create_text(14, y + 18, text=f"{f['room_code']}  ·  {f['facility_name']}"[:34], anchor="w", fill=T["ink"], font=self.F["bold"])
                c.create_text(14, y + 37, text=f"{f['facility_type']} · {f['capacity']} seats · {f['gpu_vram_gb']} GB GPU", anchor="w", fill=T["mut"], font=self.F["small"])
                for i, s in enumerate(slots):
                    x1, y1, x2, y2 = left + i * cw + pad, y + pad, left + (i + 1) * cw - pad, y + rh - pad
                    bk = booked.get((f["facility_id"], s["label"]))
                    maxc = max(8, int((cw - 20) / 7.6))
                    if not bk:
                        past = date == dt.date.today().isoformat() and s["end_time"] <= hm
                        tag = f"free:{f['facility_id']}:{i}"
                        self.rrect(c, x1, y1, x2, y2, fill=T["panel"], outline=T["line"], dash=() if past else (3, 3), tags=(tag,))
                        c.create_text(x1 + 10, (y1 + y2) / 2, text="Past" if past else "+  Book", anchor="w", fill=T["line"] if past else T["mut"], font=self.F["base"], tags=(tag,))
                    else:
                        mine = bk["user_id"] == self.user["user_id"]
                        tag = f"bk:{bk['booking_id']}"
                        fill, ink = (T["accbg"], T["acc"]) if mine else (T["panel2"], T["ink"])
                        self.rrect(c, x1, y1, x2, y2, fill=fill, outline="", tags=(tag,))
                        title, who = booking_label(self.role, self.user["user_id"], bk)
                        if who:
                            c.create_text(x1 + 10, y1 + 13, text=title[:maxc], anchor="w", fill=ink, font=self.F["base"], tags=(tag,))
                            c.create_text(x1 + 10, y2 - 12, text=who[:maxc], anchor="w", fill=T["mut"], font=self.F["small"], tags=(tag,))
                        else:
                            c.create_text(x1 + 10, (y1 + y2) / 2, text=title, anchor="w", fill=ink, font=self.F["base"], tags=(tag,))
                c.create_line(0, y + rh, W, y + rh, fill=T["line"])
            c.configure(scrollregion=(0, 0, W, head + len(facs) * rh + 4))
            if self.flash:
                idx = next((i for i, f in enumerate(facs) if f["facility_id"] == self.flash), 0)
                c.yview_moveto(max(0, (head + idx * rh - 60) / (head + len(facs) * rh)))
                self.flash = None

        def tt_click(self, e):
            c = self.tt
            x, y = c.canvasx(e.x), c.canvasy(e.y)
            tag = next((t for i in c.find_overlapping(x, y, x, y) for t in c.gettags(i) if t.startswith(("free:", "bk:"))), None)
            if not tag:
                return
            date = self.day_of(self.tt_date.get())
            if tag.startswith("free:"):
                _, fid, i = tag.split(":")
                s = self.db.slots()[int(i)]
                if date == dt.date.today().isoformat() and s["end_time"] <= dt.datetime.now().strftime("%H:%M"):
                    self.say("That time has already passed.", False)
                    return
                self.book_dialog(next(f for f in self.db.facilities() if f["facility_id"] == int(fid)), date, s["label"])
                return
            bk = self.db.booking(int(tag.split(":")[1]))
            if bk["user_id"] != self.user["user_id"] and not can(self.role, "cancel_any"):
                self.say("That slot is already booked.", False)
                return
            self.cancel_dialog(bk, self.draw_tt)

        def book_dialog(self, fac, date, slot):
            d, f = self.dialog("Book a room")
            ttk.Label(f, text=f"Book {fac['room_code']}", style="H1.Card.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
            ttk.Label(f, text=fac["facility_name"], style="Mut.Card.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 12))
            for i, (k, v) in enumerate([("Date", self.nice(date)), ("Time", slot), ("Booked by", clean_name(self.user["full_name"]))]):
                ttk.Label(f, text=k, style="Mut.Card.TLabel").grid(row=2 + i, column=0, sticky="w", padx=(0, 18), pady=2)
                ttk.Label(f, text=v, style="Bold.Card.TLabel").grid(row=2 + i, column=1, sticky="w", pady=2)
            ttk.Label(f, text="Purpose", style="Mut.Card.TLabel").grid(row=5, column=0, columnspan=2, sticky="w", pady=(14, 4))
            pv = tk.StringVar()
            e = ttk.Entry(f, textvariable=pv, width=40, font=self.F["base"])
            e.grid(row=6, column=0, columnspan=2, sticky="ew", ipady=4)
            msg = ttk.Label(f, text="", style="Bad.Card.TLabel")
            msg.grid(row=7, column=0, columnspan=2, sticky="w", pady=(6, 0))
            row = ttk.Frame(f, style="In.TFrame")
            row.grid(row=8, column=0, columnspan=2, sticky="e", pady=(12, 0))

            def ok(_e=None):
                if not pv.get().strip():
                    msg.configure(text="Please say what the booking is for.")
                    return
                good, m = self.db.create_booking(fac["facility_id"], self.user["user_id"], date, slot, pv.get())
                d.destroy()
                self.say(m, good)
                if not good:
                    messagebox.showwarning("Not booked", m, parent=self.root)
                self.draw_tt()

            ttk.Button(row, text="Cancel", style="Ghost.TButton", command=d.destroy).pack(side="left", padx=(0, 8))
            ttk.Button(row, text="Confirm booking", style="Accent.TButton", command=ok).pack(side="left")
            e.bind("<Return>", ok)
            d.bind("<Escape>", lambda ev: d.destroy())
            self.center(d)
            e.focus_set()

        def cancel_dialog(self, bk, after):
            owner = clean_name(bk["full_name"])
            txt = (f"Cancel booking #{bk['booking_id']}?\n\n{bk['room_code']} · {bk['facility_name']}\n{self.nice(bk['booking_date'])} · {bk['time_slot']}\n"
                   f"Purpose: {bk['purpose']}\nBooked by: {owner}")
            if bk["user_id"] != self.user["user_id"]:
                txt += "\n\nYou are cancelling another person's booking as administrator. The cancel trigger records it in audit_logs."
            if messagebox.askyesno("Cancel booking", txt, parent=self.root):
                good, m = self.db.cancel_booking(bk["booking_id"], self.user["user_id"], self.role)
                self.say(m, good)
                after()

        # ---- my bookings ----------------------------------------------------
        def page_mine(self, b):
            bar = ttk.Frame(b)
            bar.pack(fill="x", pady=(0, 10))
            self.past = tk.BooleanVar()
            ttk.Checkbutton(bar, text="Show past and cancelled", variable=self.past, command=self.fill_mine).pack(side="left")
            ttk.Button(bar, text="Cancel selected booking", style="Ghost.TButton", command=self.cancel_mine).pack(side="right")
            c = self.card(b)
            c.pack(fill="both", expand=True)
            fr, self.mine_tv = self.tree(c, ("id", "d", "s", "r", "p", "st"), ("#", "Date", "Time", "Room", "Purpose", "Status"), (55, 140, 110, 260, 260, 90), right=("id",), stretch=("p", "r"))
            fr.pack(fill="both", expand=True)
            self.fill_mine()

        def fill_mine(self):
            tv = self.mine_tv
            tv.delete(*tv.get_children())
            d0 = dt.date.today().isoformat()
            cond = "" if self.past.get() else " AND b.status='Confirmed' AND b.booking_date>=?"
            rows = self.db.query("SELECT b.*, f.room_code, f.facility_name FROM bookings b JOIN facilities f USING(facility_id) WHERE b.user_id=?" + cond +
                                 " ORDER BY b.booking_date DESC, b.time_slot", (self.user["user_id"],) + (() if self.past.get() else (d0,)))
            for r in rows:
                past = r["booking_date"] < d0
                tv.insert("", "end", iid=str(r["booking_id"]), values=(r["booking_id"], self.nice(r["booking_date"]), r["time_slot"], f"{r['room_code']} · {r['facility_name']}",
                                                                        r["purpose"], "Past" if past and r["status"] == "Confirmed" else r["status"]),
                          tags=("mut",) if past or r["status"] == "Cancelled" else ())
            if not rows:
                tv.insert("", "end", values=("", "", "", "", "You have no bookings yet.", ""), tags=("mut",))

        def cancel_mine(self):
            s = self.mine_tv.focus()
            if not s:
                self.say("Select a booking first.", False)
                return
            bk = self.db.booking(int(s))
            if bk["status"] != "Confirmed" or bk["booking_date"] < dt.date.today().isoformat():
                self.say("Only upcoming bookings can be cancelled.", False)
                return
            self.cancel_dialog(bk, self.fill_mine)

        # ---- matcher + forecast --------------------------------------------
        def page_matcher(self, b):
            b.columnconfigure(1, weight=1)
            b.rowconfigure(0, weight=3)
            b.rowconfigure(1, weight=2)
            form = self.card(b, row=0, column=0, rowspan=2, sticky="nsew", padx=(0, 12))
            ttk.Label(form, text="Requirements", style="H2.Card.TLabel").pack(anchor="w", pady=(0, 6))
            work = next((d for d in self.days if dt.date.fromisoformat(d).weekday() not in (4, 5)), self.days[0])
            self.hv = {k: tk.StringVar(value=v) for k, v in dict(vram="Any", panel="Any", sw="Any", cap="0", date=self.nice(work)).items()}
            for lab, key, vals in [("Minimum GPU VRAM", "vram", ["Any", "8 GB", "12 GB", "16 GB", "24 GB"]), ("Display panel", "panel", ["Any", "OLED", "IPS", "TN"]),
                                   ("Software", "sw", ["Any"] + self.db.software_names()), ("Forecast day", "date", [self.nice(d) for d in self.days])]:
                ttk.Label(form, text=lab, style="Mut.Card.TLabel").pack(anchor="w", pady=(8, 3))
                cb = ttk.Combobox(form, textvariable=self.hv[key], values=vals, state="readonly", width=20)
                cb.pack(fill="x")
                cb.bind("<<ComboboxSelected>>", lambda e: self.draw_rank())
            ttk.Label(form, text="Minimum seats", style="Mut.Card.TLabel").pack(anchor="w", pady=(8, 3))
            sp = ttk.Spinbox(form, from_=0, to=200, increment=5, textvariable=self.hv["cap"], command=self.draw_rank)
            sp.pack(fill="x")
            sp.bind("<KeyRelease>", lambda e: self.draw_rank())
            m = self.hw.train()
            info = (f"Forecast trained on {m['days']} days of bookings.\nBacktest error on last week: ±{m['mae'] * 100:.1f} points."
                    if m["trained"] else "Not enough booking history yet:\nusing the calibrated default weights.")
            ttk.Label(form, text="\nScore: VRAM 40 · Panel 25\nRAM 20 · Seats 15\n\n" + info + "\n\nDouble-click a lab to book it.", style="Mut.Card.TLabel", justify="left", wraplength=200).pack(anchor="w")
            rk = self.card(b, pad=0, row=0, column=1, sticky="nsew")
            self.rank_cv = self.canvas(rk)
            rs = ttk.Scrollbar(rk, orient="vertical", command=self.rank_cv.yview)
            self.rank_cv.configure(yscrollcommand=rs.set)
            rs.pack(side="right", fill="y")
            self.rank_cv.pack(fill="both", expand=True)
            self.rank_cv.bind("<Configure>", lambda e: self.draw_rank())
            self.rank_cv.bind("<Double-1>", self.rank_click)
            self.rank_cv.bind("<MouseWheel>", lambda e: self.rank_cv.yview_scroll(int(-e.delta / 120), "units"))
            fc = self.card(b, row=1, column=1, sticky="nsew", pady=(12, 0))
            self.fc_cv = self.canvas(fc)
            self.fc_cv.pack(fill="both", expand=True)
            self.fc_cv.bind("<Configure>", lambda e: self.draw_fc())

        def draw_rank(self):
            T, c = self.T, self.rank_cv
            c.delete("all")
            W = max(c.winfo_width(), 500)
            v = self.hv
            try:
                cap = int(v["cap"].get() or 0)
            except ValueError:
                cap = 0
            ranked = self.hw.score_labs(0 if v["vram"].get() == "Any" else int(v["vram"].get().split()[0]), v["panel"].get(), v["sw"].get(), cap)
            for i, lab in enumerate(["VRAM /40", "Panel /25", "RAM /20", "Seats /15"]):
                c.create_rectangle(16 + i * 104, 14, 26 + i * 104, 24, fill=T["c"][i], outline="")
                c.create_text(32 + i * 104, 19, text=lab, anchor="w", fill=T["mut"], font=self.F["small"])
            c.create_line(0, 36, W, 36, fill=T["line"])
            self.rank_rows = []
            if not ranked:
                c.create_text(W / 2, 90, text="No room meets every requirement. Loosen one filter.", fill=T["mut"], font=self.F["base"])
            rh = 58
            for i, x in enumerate(ranked):
                y = 40 + i * rh
                self.rank_rows.append((y, y + rh, x["facility_id"]))
                c.create_text(44, y + rh / 2 - 6, text=str(x["score"]), fill=T["acc"] if i == 0 else T["ink"], font=self.F["big"])
                c.create_text(44, y + rh / 2 + 17, text="Best fit" if i == 0 else f"#{i + 1}", fill=T["mut"], font=self.F["small"])
                c.create_text(92, y + 14, text=f"{x['room_code']}  ·  {x['facility_name']}", anchor="w", fill=T["ink"], font=self.F["bold"])
                c.create_text(92, y + 32, anchor="w", fill=T["mut"], font=self.F["small"],
                              text=f"{x['gpu_model'].replace('NVIDIA ', '')} {x['gpu_vram_gb']} GB · {x['display_panel']} · {x['ram_gb']} GB RAM · {x['capacity']} seats")
                bx, bw = 92, W - 112
                c.create_rectangle(bx, y + 44, bx + bw, y + 51, fill=T["panel2"], outline="")
                xx = bx
                for j, p in enumerate(x["parts"]):
                    c.create_rectangle(xx, y + 44, xx + bw * p / 100, y + 51, fill=T["c"][j], outline="")
                    xx += bw * p / 100
                c.create_line(16, y + rh, W - 16, y + rh, fill=T["line"])
            c.configure(scrollregion=(0, 0, W, 44 + len(ranked) * rh))
            self.draw_fc()

        def rank_click(self, e):
            y = self.rank_cv.canvasy(e.y)
            for y1, y2, fid in getattr(self, "rank_rows", []):
                if y1 <= y <= y2:
                    self.go("book", fid=fid)
                    return

        def draw_fc(self):
            if not hasattr(self, "fc_cv"):
                return
            T, c = self.T, self.fc_cv
            try:
                c.delete("all")
            except tk.TclError:
                return
            W, H = max(c.winfo_width(), 500), max(c.winfo_height(), 200)
            date = self.day_of(self.hv["date"].get())
            fc = self.hw.forecast(date)
            best = min(fc, key=lambda x: x["load"])
            c.create_text(0, 10, anchor="w", text=f"Forecast · {self.nice(date).split('  ')[0]}", fill=T["ink"], font=self.F["h2"])
            c.create_text(W, 10, anchor="e", fill=T["ok"], font=self.F["bold"], text=f"Quietest: {best['slot']} ({round(best['load'] * 100)}%)")
            c.create_text(0, 30, anchor="w", fill=T["mut"], font=self.F["small"], text="0.65 × (slot_prior × day_mult) + 0.35 × live_ratio + 0.08  ·  priors learned from history")
            top, bottom = 52, H - 44
            cw = W / max(1, len(fc))
            for i, x in enumerate(fc):
                col = T["ok"] if x["load"] < .4 else T["warn"] if x["load"] < .7 else T["bad"]
                h = max(4, (bottom - top - 22) * x["load"])
                x1, x2 = i * cw + 18, (i + 1) * cw - 18
                self.rrect(c, x1, bottom - h, x2, bottom, r=6, fill=col, outline="")
                c.create_text((x1 + x2) / 2, bottom - h - 12, text=f"{round(x['load'] * 100)}%", fill=T["ink"], font=self.F["h2"])
                c.create_text((x1 + x2) / 2, bottom + 13, text=x["slot"], fill=T["ink"], font=self.F["bold"])
                c.create_text((x1 + x2) / 2, bottom + 30, text="Low" if x["load"] < .4 else "Moderate" if x["load"] < .7 else "Peak", fill=T["mut"], font=self.F["small"])

        # ---- admin: all bookings + race ------------------------------------
        def page_allbook(self, b):
            top = ttk.Frame(b)
            top.pack(fill="x", pady=(0, 10))
            self.ab_q, self.ab_scope = tk.StringVar(), tk.StringVar(value="Upcoming")
            ttk.Label(top, text="Search").pack(side="left")
            e = ttk.Entry(top, textvariable=self.ab_q, width=26)
            e.pack(side="left", padx=(6, 12))
            e.bind("<KeyRelease>", lambda ev: self.fill_all())
            cb = ttk.Combobox(top, textvariable=self.ab_scope, values=["Upcoming", "Past", "Cancelled", "All"], state="readonly", width=12)
            cb.pack(side="left")
            cb.bind("<<ComboboxSelected>>", lambda ev: self.fill_all())
            ttk.Button(top, text="Cancel selected", style="Ghost.TButton", command=self.cancel_all).pack(side="right")
            ttk.Button(top, text="Export CSV", style="Ghost.TButton", command=lambda: self.export(self.ab_rows, "bookings.csv")).pack(side="right", padx=8)
            c = self.card(b)
            c.pack(fill="both", expand=True)
            fr, self.ab_tv = self.tree(c, ("id", "d", "s", "r", "u", "ro", "p", "st"), ("#", "Date", "Time", "Room", "Booked by", "Role", "Purpose", "Status"),
                                       (50, 90, 100, 80, 170, 80, 220, 80), right=("id",), stretch=("p",))
            fr.pack(fill="both", expand=True)
            st = self.card(b)
            st.pack(fill="x", pady=(12, 0))
            st.columnconfigure(1, weight=1)
            l = ttk.Frame(st, style="In.TFrame")
            l.grid(row=0, column=0, sticky="nw", padx=(0, 16))
            ttk.Label(l, text="Concurrency test (tc_db_08)", style="H2.Card.TLabel").pack(anchor="w")
            ttk.Label(l, text="8 connections race for one free slot.\nThe winning test booking is cancelled after.", style="Mut.Card.TLabel", justify="left").pack(anchor="w", pady=(2, 8))
            self.race_btn = ttk.Button(l, text="Race 8 threads", style="Accent.TButton", command=self.race)
            self.race_btn.pack(anchor="w")
            self.race_sum = ttk.Label(l, text="", style="H2.Card.TLabel")
            self.race_sum.pack(anchor="w", pady=(8, 0))
            self.race_log = self.code(st, height=7, padx=10, pady=6, wrap="none")
            self.race_log.grid(row=0, column=1, sticky="nsew")
            self.fill_all()

        def fill_all(self):
            q, sc, d0 = f"%{self.ab_q.get().strip()}%", self.ab_scope.get(), dt.date.today().isoformat()
            cond = {"Upcoming": " AND b.status='Confirmed' AND b.booking_date>=?", "Past": " AND b.booking_date<?", "Cancelled": " AND b.status='Cancelled'", "All": ""}[sc]
            self.ab_rows = self.db.query("SELECT b.booking_id, b.booking_date, b.time_slot, f.room_code, u.full_name, u.username, u.role, b.purpose, b.status "
                                         "FROM bookings b JOIN users u USING(user_id) JOIN facilities f USING(facility_id) "
                                         "WHERE (u.full_name LIKE ? OR u.username LIKE ? OR f.room_code LIKE ? OR b.purpose LIKE ?)" + cond +
                                         " ORDER BY b.booking_date" + ("" if sc == "Upcoming" else " DESC") + ", b.time_slot LIMIT 1000",
                                         (q, q, q, q) + ((d0,) if sc in ("Upcoming", "Past") else ()))
            tv = self.ab_tv
            tv.delete(*tv.get_children())
            for r in self.ab_rows:
                tv.insert("", "end", iid=str(r["booking_id"]), values=(r["booking_id"], r["booking_date"], r["time_slot"], r["room_code"], clean_name(r["full_name"]),
                                                                        r["role"], r["purpose"], r["status"]), tags=("mut",) if r["status"] == "Cancelled" else ())

        def cancel_all(self):
            s = self.ab_tv.focus()
            if not s:
                self.say("Select a booking first.", False)
                return
            bk = self.db.booking(int(s))
            if bk["status"] != "Confirmed":
                self.say("Already cancelled.", False)
                return
            self.cancel_dialog(bk, self.fill_all)

        def race(self):
            t = free_slot(self.db)
            if not t:
                self.say("No free slot found.", False)
                return
            fid, d, slot = t
            room = next(f["room_code"] for f in self.db.facilities() if f["facility_id"] == fid)
            uid = self.user["user_id"]
            self.race_btn.configure(state="disabled")
            self.race_log.configure(state="normal")
            self.race_log.delete("1.0", "end")
            self.race_log.insert("end", f"Target: {room} · {self.nice(d)} · {slot}\n", "mut")
            self.race_sum.configure(text="Running…", style="H2.Card.TLabel")

            def ev(i, ok, msg):
                line = f"BEGIN IMMEDIATE · INSERT · COMMIT → {msg}" if ok else "BEGIN IMMEDIATE · IntegrityError → ROLLBACK"
                self.events.put(lambda: (self.race_log.insert("end", f"T{i}  ", "mut"), self.race_log.insert("end", line + "\n", "ok" if ok else "bad")))

            def work():
                a, r, win = stress_test(self.db, fid, d, slot, uid, on_event=ev)
                if win:
                    self.db.cancel_booking(win, uid, "Administrator")

                def done():
                    dup = self.db.double_bookings()
                    self.race_sum.configure(text=f"{a} confirmed · {r} rejected · {dup} double-bookings", style="OkH2.Card.TLabel" if a == 1 and dup == 0 else "BadH2.Card.TLabel")
                    self.race_log.insert("end", f"Test booking #{win} cancelled again, so the slot stays free.\n", "mut")
                    self.race_btn.configure(state="normal")
                    self.say(f"tc_db_08: {a} confirmed, {r} rejected")
                    try:
                        self.fill_all()
                    except tk.TclError:
                        pass
                self.events.put(done)
            threading.Thread(target=work, daemon=True).start()

        # ---- admin: users ---------------------------------------------------
        def page_users(self, b):
            top = ttk.Frame(b)
            top.pack(fill="x", pady=(0, 10))
            self.us_q, self.us_role = tk.StringVar(), tk.StringVar(value="All roles")
            ttk.Label(top, text="Search").pack(side="left")
            e = ttk.Entry(top, textvariable=self.us_q, width=24)
            e.pack(side="left", padx=(6, 12))
            e.bind("<KeyRelease>", lambda ev: self.fill_users())
            cb = ttk.Combobox(top, textvariable=self.us_role, values=["All roles"] + ROLES, state="readonly", width=14)
            cb.pack(side="left")
            cb.bind("<<ComboboxSelected>>", lambda ev: self.fill_users())
            for txt, fn in (("Enable / disable", self.toggle_user), ("Reset password", self.reset_user), ("Unlock", self.unlock_user)):
                ttk.Button(top, text=txt, style="Ghost.TButton", command=fn).pack(side="right", padx=(8, 0))
            c = self.card(b)
            c.pack(fill="both", expand=True)
            fr, self.us_tv = self.tree(c, ("u", "n", "r", "a", "l", "s"), ("Username", "Full name", "Role", "Active", "Last sign-in", "Status"),
                                       (110, 250, 100, 60, 150, 190), stretch=("n", "s"))
            fr.pack(fill="both", expand=True)
            self.fill_users()

        def fill_users(self):
            q, role = f"%{self.us_q.get().strip()}%", self.us_role.get()
            rows = self.db.query("SELECT * FROM users WHERE (username LIKE ? OR full_name LIKE ?)" + ("" if role == "All roles" else " AND role=?") +
                                 " ORDER BY role, username", (q, q) + (() if role == "All roles" else (role,)))
            tv = self.us_tv
            tv.delete(*tv.get_children())
            for r in rows:
                locked = r["locked_until"] and r["locked_until"] > now_s()
                st = "Locked" if locked else "Must set a new password" if r["must_change_password"] else "OK"
                tv.insert("", "end", iid=str(r["user_id"]), values=(r["username"], r["full_name"], r["role"], "Yes" if r["is_active"] else "No", r["last_login"] or "never", st),
                          tags=("bad",) if locked else ("mut",) if not r["is_active"] else ())

        def sel_user(self):
            s = self.us_tv.focus()
            if not s:
                self.say("Select a user first.", False)
                return None
            return self.db.one("SELECT * FROM users WHERE user_id=?", (int(s),))

        def unlock_user(self):
            u = self.sel_user()
            if u:
                self.db.write("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE user_id=?", (u["user_id"],))
                self.db.event("ACCOUNT_UNLOCKED", f"By {self.user['username']}", u["user_id"], u["username"])
                self.say(f"{u['username']} unlocked")
                self.fill_users()

        def toggle_user(self):
            u = self.sel_user()
            if not u:
                return
            if u["user_id"] == self.user["user_id"]:
                self.say("You can't disable your own account.", False)
                return
            new = 0 if u["is_active"] else 1
            if messagebox.askyesno("Change account", f"{'Enable' if new else 'Disable'} {u['username']}?", parent=self.root):
                self.db.write("UPDATE users SET is_active=? WHERE user_id=?", (new, u["user_id"]))
                self.db.event("ACCOUNT_ENABLED" if new else "ACCOUNT_DISABLED", f"By {self.user['username']}", u["user_id"], u["username"], "warning")
                self.fill_users()

        def reset_user(self):
            u = self.sel_user()
            if not u or not messagebox.askyesno("Reset password", f"Give {u['username']} a temporary password?\nThey must choose a new one at next sign-in.", parent=self.root):
                return
            temp = "Tmp" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789") for _ in range(7)) + str(secrets.randbelow(10))
            self.db.write("UPDATE users SET password_hash=?, must_change_password=1, failed_attempts=0, locked_until=NULL WHERE user_id=?",
                          (AuthService.hash_password(temp, self.auth.salt_mode()), u["user_id"]))
            self.db.event("PASSWORD_RESET", f"By {self.user['username']}", u["user_id"], u["username"], "warning")
            self.fill_users()
            d, f = self.dialog("Temporary password")
            ttk.Label(f, text=f"Temporary password for {u['username']}", style="H2.Card.TLabel").pack(anchor="w")
            ttk.Label(f, text="Give it to the user privately. It is shown only once.", style="Mut.Card.TLabel").pack(anchor="w", pady=(2, 10))
            e = ttk.Entry(f, font=self.F["h2"], width=22)
            e.insert(0, temp)
            e.configure(state="readonly")
            e.pack(anchor="w", ipady=4)
            row = ttk.Frame(f, style="In.TFrame")
            row.pack(fill="x", pady=(14, 0))
            ttk.Button(row, text="Copy", style="Ghost.TButton", command=lambda: (self.root.clipboard_clear(), self.root.clipboard_append(temp))).pack(side="left")
            ttk.Button(row, text="Done", style="Accent.TButton", command=d.destroy).pack(side="right")
            self.center(d)

        # ---- admin: audit & security ---------------------------------------
        def page_audit(self, b):
            b.columnconfigure(0, weight=1)
            b.rowconfigure(1, weight=1)
            b.rowconfigure(2, weight=1)
            stats = ttk.Frame(b)
            stats.grid(row=0, column=0, sticky="ew", pady=(0, 12))
            for i, (lab, sql) in enumerate([("Bookings (insert trigger)", "SELECT COUNT(*) n FROM audit_logs WHERE event_type='BOOKING_CREATED'"),
                                            ("Cancellations (cancel trigger)", "SELECT COUNT(*) n FROM audit_logs WHERE event_type='BOOKING_CANCELLED'"),
                                            ("Double-bookings rejected", "SELECT COUNT(*) n FROM security_events WHERE event_type='BOOKING_REJECTED'"),
                                            ("Failed sign-ins", "SELECT COUNT(*) n FROM security_events WHERE event_type='SIGN_IN_FAILED'")]):
                stats.columnconfigure(i, weight=1, uniform="a")
                c = self.card(stats, pad=(14, 8), row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
                ttk.Label(c, text=lab, style="Mut.Card.TLabel").pack(anchor="w")
                ttk.Label(c, text=str(self.db.one(sql)["n"]), style="Kpi.Card.TLabel").pack(anchor="w")
            c1 = self.card(b, row=1, column=0, sticky="nsew", pady=(0, 12))
            hdr = ttk.Frame(c1, style="In.TFrame")
            hdr.pack(fill="x", pady=(0, 6))
            ttk.Label(hdr, text="audit_logs  ·  booking events written by the triggers", style="H2.Card.TLabel").pack(side="left")
            ttk.Button(hdr, text="Export CSV", style="Ghost.TButton", command=lambda: self.export(self.au_rows, "audit_logs.csv")).pack(side="right")
            fr, tv = self.tree(c1, ("id", "t", "e", "src", "bk", "u", "r", "d"), ("#", "Logged at", "Event", "Trigger", "Booking", "User", "Room", "Details"),
                               (45, 135, 150, 175, 65, 90, 75, 260), height=5, right=("id",), stretch=("d",))
            fr.pack(fill="both", expand=True)
            self.au_rows = self.db.query("SELECT a.*, u.username, f.room_code FROM audit_logs a LEFT JOIN users u USING(user_id) LEFT JOIN facilities f ON f.facility_id=a.facility_id "
                                         "WHERE a.event_type IN ('BOOKING_CREATED','BOOKING_CANCELLED') ORDER BY a.log_id DESC LIMIT 1000")
            src = {"BOOKING_CREATED": "trg_booking_insert_audit", "BOOKING_CANCELLED": "trg_booking_cancel_audit"}
            for a in self.au_rows:
                tv.insert("", "end", values=(a["log_id"], a["logged_at"], a["event_type"], src[a["event_type"]], f"#{a['booking_id']}", a["username"] or "-", a["room_code"] or "-", a["details"]),
                          tags=("warn",) if a["event_type"] == "BOOKING_CANCELLED" else ())
            c2 = self.card(b, row=2, column=0, sticky="nsew")
            hdr = ttk.Frame(c2, style="In.TFrame")
            hdr.pack(fill="x", pady=(0, 6))
            ttk.Label(hdr, text="security_events  ·  sign-ins, rejected bookings, refused searches", style="H2.Card.TLabel").pack(side="left")
            fr, tv = self.tree(c2, ("t", "u", "e", "sv", "d"), ("Time", "User", "Event", "Severity", "Details"), (135, 110, 150, 70, 400), height=5, stretch=("d",))
            fr.pack(fill="both", expand=True)
            for e in self.db.query("SELECT e.*, COALESCE(NULLIF(e.username, ''), u.username) AS username FROM security_events e "
                                   "LEFT JOIN users u ON u.user_id = e.user_id ORDER BY e.event_id DESC LIMIT 500"):
                tv.insert("", "end", values=(e["occurred_at"], e["username"] or "-", e["event_type"], e["severity"], e["details"]),
                          tags=("bad",) if e["severity"] == "critical" or e["event_type"] in ("BOOKING_REJECTED", "QUERY_BLOCKED") else ("warn",) if e["severity"] == "warning" else ())

        def export(self, rows, name):
            if not rows:
                return
            p = filedialog.asksaveasfilename(parent=self.root, defaultextension=".csv", initialfile=name, filetypes=[("CSV", "*.csv")])
            if p:
                with open(p, "w", newline="", encoding="utf-8-sig") as fh:
                    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
                    w.writeheader()
                    w.writerows(rows)
                self.say(f"Saved {len(rows)} rows to {os.path.basename(p)}")

        # ---------------------------------------------------------------- styles
        def styles(self):
            T, F, s, r = self.T, self.F, self.style, self.root
            r.configure(bg=T["bg"])
            s.configure(".", background=T["bg"], foreground=T["ink"], font=F["base"], bordercolor=T["line"], lightcolor=T["line"], darkcolor=T["line"],
                        troughcolor=T["panel2"], focuscolor=T["acc"], fieldbackground=T["panel2"], insertcolor=T["ink"], selectbackground=T["accbg"], selectforeground=T["ink"])
            s.configure("TFrame", background=T["bg"])
            s.configure("TLabel", background=T["bg"], foreground=T["ink"])
            s.configure("H1.TLabel", background=T["bg"], foreground=T["ink"], font=F["h1"])
            s.configure("Mut.TLabel", background=T["bg"], foreground=T["mut"], font=F["small"])
            for st, bg in (("TCheckbutton", T["bg"]), ("Top.TCheckbutton", T["panel"])):
                s.configure(st, background=bg, foreground=T["mut"])
                s.map(st, background=[("active", bg)], indicatorcolor=[("selected", T["acc"]), ("!selected", T["panel2"])])
            s.configure("Top.TFrame", background=T["panel"])
            for n, fg, font in [("Top", T["ink"], F["base"]), ("Mut.Top", T["mut"], F["small"]), ("Lab.Top", T["mut"], F["bold"]), ("Title.Top", T["ink"], F["title"]), ("Bad.Top", T["bad"], F["base"])]:
                s.configure(f"{n}.TLabel", background=T["panel"], foreground=fg, font=font)
            s.configure("Link.Top.TButton", background=T["panel"], foreground=T["mut"], padding=(0, 4), borderwidth=0)
            s.map("Link.Top.TButton", background=[("active", T["panel"])], foreground=[("active", T["acc"])])
            s.configure("Side.TFrame", background=T["side"])
            for n, fg, font in [("Bold.Side", T["ink"], F["bold"]), ("Mut.Side", T["mut"], F["small"]), ("Ok.Side", T["ok"], F["small"]), ("Warn.Side", T["warn"], F["small"]), ("Bad.Side", T["bad"], F["small"])]:
                s.configure(f"{n}.TLabel", background=T["side"], foreground=fg, font=font)
            s.configure("Nav.TButton", background=T["side"], foreground=T["mut"], font=F["nav"], anchor="w", padding=(12, 9), borderwidth=0, relief="flat")
            s.map("Nav.TButton", background=[("active", T["panel2"])], foreground=[("active", T["ink"])])
            s.configure("NavOn.TButton", background=T["accbg"], foreground=T["acc"], font=F["navb"], anchor="w", padding=(12, 9), borderwidth=0, relief="flat")
            s.map("NavOn.TButton", background=[("active", T["accbg"])])
            s.configure("SideGhost.TButton", background=T["side"], foreground=T["mut"], anchor="w", padding=(12, 6), borderwidth=0, relief="flat", font=F["small"])
            s.map("SideGhost.TButton", background=[("active", T["panel2"])], foreground=[("active", T["ink"])])
            s.configure("Card.TFrame", background=T["panel"], relief="solid", borderwidth=1, bordercolor=T["line"])
            s.configure("In.TFrame", background=T["panel"], borderwidth=0, relief="flat")
            for n, fg, font in [("Card", T["ink"], F["base"]), ("Mut.Card", T["mut"], F["small"]), ("Bold.Card", T["ink"], F["bold"]), ("H1.Card", T["ink"], F["h1"]), ("H2.Card", T["ink"], F["h2"]),
                                ("Kpi.Card", T["ink"], F["kpi"]), ("KpiOk.Card", T["ok"], F["kpi"]), ("Ok.Card", T["ok"], F["bold"]), ("Bad.Card", T["bad"], F["bold"]),
                                ("OkH2.Card", T["ok"], F["h2"]), ("BadH2.Card", T["bad"], F["h2"])]:
                s.configure(f"{n}.TLabel", background=T["panel"], foreground=fg, font=font)
            s.configure("Pill.TLabel", background=T["accbg"], foreground=T["acc"], padding=(10, 4))
            s.configure("BadPill.TLabel", background=T["badbg"], foreground=T["bad"], padding=(10, 4))
            s.configure("WarnPill.TLabel", background=T["warnbg"], foreground=T["warn"], padding=(10, 4))
            s.configure("TButton", background=T["panel2"], foreground=T["ink"], padding=(14, 7), borderwidth=1, relief="flat")
            s.map("TButton", background=[("active", T["line"])])
            s.configure("Accent.TButton", background=T["acc"], foreground=T["accink"], font=F["bold"], padding=(16, 8), bordercolor=T["acc"], lightcolor=T["acc"], darkcolor=T["acc"])
            s.map("Accent.TButton", background=[("disabled", T["line"]), ("active", T["acc"])], foreground=[("disabled", T["mut"])])
            s.configure("Ghost.TButton", background=T["panel"], foreground=T["ink"], padding=(12, 6))
            s.map("Ghost.TButton", background=[("active", T["panel2"])])
            s.configure("Chip.TButton", background=T["panel"], foreground=T["mut"], padding=(10, 4), font=F["small"])
            s.map("Chip.TButton", foreground=[("active", T["acc"])], background=[("active", T["accbg"])])
            s.configure("ChipBad.TButton", background=T["panel"], foreground=T["bad"], padding=(10, 4), font=F["small"])
            s.map("ChipBad.TButton", background=[("active", T["badbg"])])
            s.configure("TEntry", fieldbackground=T["panel2"], foreground=T["ink"], padding=6, bordercolor=T["line"])
            s.map("TEntry", bordercolor=[("focus", T["acc"])], lightcolor=[("focus", T["acc"])], fieldbackground=[("readonly", T["panel2"])])
            s.configure("TCombobox", fieldbackground=T["panel2"], background=T["panel2"], foreground=T["ink"], arrowcolor=T["ink"], padding=5)
            s.map("TCombobox", fieldbackground=[("readonly", T["panel2"])], foreground=[("readonly", T["ink"])], selectbackground=[("readonly", T["panel2"])], selectforeground=[("readonly", T["ink"])])
            s.configure("TSpinbox", fieldbackground=T["panel2"], foreground=T["ink"], arrowcolor=T["ink"], padding=5)
            for k, v in (("background", T["panel"]), ("foreground", T["ink"]), ("selectBackground", T["acc"]), ("selectForeground", T["accink"])):
                r.option_add(f"*TCombobox*Listbox.{k}", v)
            s.configure("Treeview", background=T["panel"], fieldbackground=T["panel"], foreground=T["ink"], rowheight=28, borderwidth=0)
            s.configure("Treeview.Heading", background=T["panel2"], foreground=T["mut"], font=F["bold"], relief="flat", padding=(6, 6))
            s.map("Treeview", background=[("selected", T["accbg"])], foreground=[("selected", T["ink"])])
            s.map("Treeview.Heading", background=[("active", T["line"])])
            s.configure("Vertical.TScrollbar", background=T["panel2"], troughcolor=T["panel"], arrowcolor=T["mut"], borderwidth=0, bordercolor=T["panel"],
                        lightcolor=T["panel2"], darkcolor=T["panel2"], gripcount=0, arrowsize=12)

    root = tk.Tk()
    root.withdraw()
    path = db_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), DB_NAME)
    if not os.path.exists(path):
        if messagebox.askyesno(APP_TITLE, f"{DB_NAME} was not found next to the program.\n\nYes: find the team database\nNo: create a new database with demo data "
                                          f"(users student1, faculty1, admin; password {DEMO_PASSWORD})", parent=root):
            path = filedialog.askopenfilename(parent=root, title="Open database", filetypes=[("SQLite database", "*.db *.sqlite *.sqlite3"), ("All files", "*.*")])
            if not path:
                root.destroy()
                return
    try:
        db = ResourceDatabase(path)
    except Exception as e:
        messagebox.showerror(APP_TITLE, f"Could not open the database:\n{e}", parent=root)
        root.destroy()
        return
    root.deiconify()
    gui = DesktopGUI(root, db)
    if _hook:
        _hook(root, gui)
    root.mainloop()


if __name__ == "__main__":
    a = sys.argv[1:]
    dbp = a[a.index("--db") + 1] if "--db" in a else None
    if "--self-test" in a:
        sys.exit(VerificationSuite.run())
    if "--set-password" in a:
        sys.exit(cli_set_password(dbp or os.path.join(os.path.dirname(os.path.abspath(__file__)), DB_NAME), a[a.index("--set-password") + 1]))
    launch_gui(dbp)
