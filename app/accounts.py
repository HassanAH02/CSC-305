"""Accounts, sign-in and admin management (rooms, users, time slots).

All write operations take the signed-in user (``actor``) as their first
argument and re-check in the database that the actor is still an active
Administrator before changing anything, so the rules hold even if the GUI
is bypassed.
"""

import datetime
import math
import re
import sqlite3
from typing import Any, Dict, List, Optional

from . import security

ROLES = ("Student", "Faculty", "Administrator")
ADMIN_ROLE = "Administrator"
FACILITY_TYPES = ("Computer Lab", "Study Room", "AI Research Lab", "Hardware Workshop")
DISPLAY_PANELS = ("IPS", "OLED", "TN", "VA")

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

ROOM_FIELDS = (
    "room_code", "facility_name", "facility_type", "building", "capacity",
    "gpu_model", "gpu_vram_gb", "display_panel", "ram_gb", "installed_software",
)
_ROOM_INT_FIELDS = {"capacity": 1, "gpu_vram_gb": 0, "ram_gb": 0}


class AuthError(Exception):
    """Sign-in failed (wrong credentials, disabled or locked account)."""


class AdminPermissionError(PermissionError):
    """The acting user is not allowed to perform an admin action."""


class ValidationError(ValueError):
    """Input was rejected; the message is safe to show to the user."""


def _now() -> datetime.datetime:
    return datetime.datetime.now().replace(microsecond=0)


def _public_user(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "must_change_password": bool(row["must_change_password"]),
        "has_password": bool(row["password_hash"]),
        "last_login": row["last_login"],
    }


class AccountService:
    """Sign-in plus admin CRUD for users, rooms (facilities) and time slots."""

    def __init__(self, db):
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        self._lock = db._lock

    # ------------------------------------------------------------------ helpers
    def _audit(self, event: str, user_id: int, details: str, facility_id: int = 0) -> None:
        self.conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, ?, ?, ?)",
            (event, facility_id, user_id, details[:255]),
        )

    def _fetch_user(self, user_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()

    def _require_admin(self, actor: Dict[str, Any]) -> sqlite3.Row:
        row = self._fetch_user(int(actor.get("user_id", 0))) if actor else None
        if not row or not row["is_active"] or row["role"] != ADMIN_ROLE:
            raise AdminPermissionError("Only an active Administrator can do this.")
        return row

    def _active_admin_count(self, exclude_user_id: Optional[int] = None) -> int:
        sql = "SELECT COUNT(*) FROM users WHERE role = ? AND is_active = 1 AND password_hash IS NOT NULL"
        params: List[Any] = [ADMIN_ROLE]
        if exclude_user_id is not None:
            sql += " AND user_id != ?"
            params.append(exclude_user_id)
        return self.conn.execute(sql, params).fetchone()[0]

    # -------------------------------------------------------------- first run
    def needs_setup(self) -> bool:
        """True when nobody can sign in as an administrator yet (new or legacy database)."""
        with self._lock:
            return self._active_admin_count() == 0

    def create_initial_admin(self, username: str, full_name: str, password: str) -> Dict[str, Any]:
        """Create the first administrator. Only allowed while ``needs_setup()`` is true."""
        with self._lock:
            if not self.needs_setup():
                raise AdminPermissionError("An administrator account already exists.")
            username = security.normalize_username(username)
            self._validate_new_user(username, full_name, ADMIN_ROLE, password)
            existing = self.conn.execute("SELECT user_id FROM users WHERE username = ?", (username,)).fetchone()
            pw_hash = security.hash_password(password)
            if existing:
                # A legacy (password-less) account with this name: claim it as admin.
                self.conn.execute(
                    "UPDATE users SET full_name = ?, role = ?, password_hash = ?, is_active = 1, must_change_password = 0 WHERE user_id = ?",
                    (full_name.strip(), ADMIN_ROLE, pw_hash, existing["user_id"]),
                )
                user_id = existing["user_id"]
            else:
                cur = self.conn.execute(
                    "INSERT INTO users (username, full_name, role, password_hash) VALUES (?, ?, ?, ?)",
                    (username, full_name.strip(), ADMIN_ROLE, pw_hash),
                )
                user_id = cur.lastrowid
            self._audit("ADMIN_SETUP", user_id, f"Initial administrator '{username}' created")
            return _public_user(self._fetch_user(user_id))

    # ---------------------------------------------------------------- sign in
    def authenticate(self, username: str, password: str) -> Dict[str, Any]:
        """Return the user dict on success, raise ``AuthError`` otherwise."""
        username = security.normalize_username(username)
        generic = "Incorrect username or password."
        with self._lock:
            row = self.conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            if not row or not row["password_hash"]:
                security.burn_time(password or "x")
                raise AuthError(generic)
            if row["locked_until"]:
                locked_until = datetime.datetime.fromisoformat(row["locked_until"])
                if locked_until > _now():
                    mins = max(1, math.ceil((locked_until - _now()).total_seconds() / 60))
                    raise AuthError(f"Too many failed attempts. Try again in about {mins} minute(s).")
            if not security.verify_password(password or "", row["password_hash"]):
                attempts = row["failed_attempts"] + 1
                locked = None
                if attempts >= MAX_FAILED_ATTEMPTS:
                    locked = (_now() + datetime.timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
                    attempts = 0
                self.conn.execute(
                    "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE user_id = ?",
                    (attempts, locked, row["user_id"]),
                )
                self._audit("LOGIN_FAILED", row["user_id"], f"Failed sign-in for '{username}'" + (" (account locked)" if locked else ""))
                if locked:
                    raise AuthError(f"Too many failed attempts. Account locked for {LOCKOUT_MINUTES} minutes.")
                raise AuthError(generic)
            if not row["is_active"]:
                raise AuthError("This account is disabled. Contact an administrator.")
            new_hash = security.hash_password(password) if security.needs_rehash(row["password_hash"]) else row["password_hash"]
            self.conn.execute(
                "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login = ?, password_hash = ? WHERE user_id = ?",
                (_now().isoformat(sep=" "), new_hash, row["user_id"]),
            )
            self._audit("LOGIN", row["user_id"], f"'{username}' signed in")
            return _public_user(self._fetch_user(row["user_id"]))

    def change_password(self, user_id: int, current_password: str, new_password: str) -> None:
        with self._lock:
            row = self._fetch_user(user_id)
            if not row or not security.verify_password(current_password, row["password_hash"]):
                raise AuthError("Current password is incorrect.")
            problem = security.password_problems(new_password)
            if problem:
                raise ValidationError(problem)
            if current_password == new_password:
                raise ValidationError("New password must be different from the current one.")
            self.conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE user_id = ?",
                (security.hash_password(new_password), user_id),
            )
            self._audit("PASSWORD_CHANGED", user_id, f"'{row['username']}' changed their password")

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetch_user(user_id)
            return _public_user(row) if row else None

    # ------------------------------------------------------------------ users
    def _validate_new_user(self, username: str, full_name: str, role: str, password: str) -> None:
        problem = security.username_problems(username) or security.password_problems(password)
        if problem:
            raise ValidationError(problem)
        if not (full_name or "").strip():
            raise ValidationError("Full name is required.")
        if role not in ROLES:
            raise ValidationError(f"Role must be one of: {', '.join(ROLES)}.")

    def list_users(self, actor: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self._lock:
            self._require_admin(actor)
            rows = self.conn.execute("SELECT * FROM users ORDER BY is_active DESC, role, full_name").fetchall()
            return [_public_user(r) for r in rows]

    def create_user(
        self, actor: Dict[str, Any], username: str, full_name: str, role: str, password: str,
        must_change_password: bool = True,
    ) -> Dict[str, Any]:
        with self._lock:
            admin = self._require_admin(actor)
            username = security.normalize_username(username)
            self._validate_new_user(username, full_name, role, password)
            try:
                cur = self.conn.execute(
                    "INSERT INTO users (username, full_name, role, password_hash, must_change_password) VALUES (?, ?, ?, ?, ?)",
                    (username, full_name.strip(), role, security.hash_password(password), int(must_change_password)),
                )
            except sqlite3.IntegrityError:
                raise ValidationError(f"Username '{username}' is already taken.")
            self._audit("USER_CREATED", admin["user_id"], f"Created {role} account '{username}'")
            return _public_user(self._fetch_user(cur.lastrowid))

    def update_user(
        self, actor: Dict[str, Any], user_id: int, full_name: Optional[str] = None,
        role: Optional[str] = None, is_active: Optional[bool] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            admin = self._require_admin(actor)
            row = self._fetch_user(user_id)
            if not row:
                raise ValidationError(f"User #{user_id} not found.")
            new_name = row["full_name"] if full_name is None else full_name.strip()
            new_role = row["role"] if role is None else role
            new_active = bool(row["is_active"]) if is_active is None else bool(is_active)
            if not new_name:
                raise ValidationError("Full name is required.")
            if new_role not in ROLES:
                raise ValidationError(f"Role must be one of: {', '.join(ROLES)}.")
            losing_admin = row["role"] == ADMIN_ROLE and row["is_active"] and (new_role != ADMIN_ROLE or not new_active)
            if losing_admin and user_id == admin["user_id"]:
                raise ValidationError("You can't remove your own administrator access or disable your own account.")
            if losing_admin and self._active_admin_count(exclude_user_id=user_id) == 0:
                raise ValidationError("At least one active administrator must remain.")
            self.conn.execute(
                "UPDATE users SET full_name = ?, role = ?, is_active = ? WHERE user_id = ?",
                (new_name, new_role, int(new_active), user_id),
            )
            changes = []
            if new_name != row["full_name"]:
                changes.append("name")
            if new_role != row["role"]:
                changes.append(f"role {row['role']} -> {new_role}")
            if new_active != bool(row["is_active"]):
                changes.append("enabled" if new_active else "disabled")
            self._audit("USER_UPDATED", admin["user_id"], f"Updated '{row['username']}': {', '.join(changes) or 'no changes'}")
            return _public_user(self._fetch_user(user_id))

    def reset_password(self, actor: Dict[str, Any], user_id: int, new_password: str) -> None:
        """Set a temporary password; the user must change it at next sign-in."""
        with self._lock:
            admin = self._require_admin(actor)
            row = self._fetch_user(user_id)
            if not row:
                raise ValidationError(f"User #{user_id} not found.")
            problem = security.password_problems(new_password)
            if problem:
                raise ValidationError(problem)
            self.conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = ?, failed_attempts = 0, locked_until = NULL WHERE user_id = ?",
                (security.hash_password(new_password), int(user_id != admin["user_id"]), user_id),
            )
            self._audit("PASSWORD_RESET", admin["user_id"], f"Reset password for '{row['username']}'")

    # ------------------------------------------------------------------ rooms
    def list_rooms(self, include_inactive: bool = True) -> List[Dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM facilities"
            if not include_inactive:
                sql += " WHERE is_active = 1"
            return [dict(r) for r in self.conn.execute(sql + " ORDER BY is_active DESC, room_code").fetchall()]

    def _clean_room(self, data: Dict[str, Any]) -> Dict[str, Any]:
        clean: Dict[str, Any] = {}
        for field in ROOM_FIELDS:
            value = data.get(field)
            if field in _ROOM_INT_FIELDS:
                try:
                    value = int(str(value).strip())
                except (TypeError, ValueError):
                    raise ValidationError(f"{field.replace('_', ' ').title()} must be a whole number.")
                if value < _ROOM_INT_FIELDS[field]:
                    raise ValidationError(f"{field.replace('_', ' ').title()} must be at least {_ROOM_INT_FIELDS[field]}.")
            else:
                value = (str(value) if value is not None else "").strip()
                if not value:
                    raise ValidationError(f"{field.replace('_', ' ').title()} is required.")
            clean[field] = value
        clean["room_code"] = clean["room_code"].upper()
        if not re.match(r"^[A-Z0-9][A-Z0-9_-]{1,31}$", clean["room_code"]):
            raise ValidationError("Room code must be 2-32 letters, digits, '-' or '_' (e.g. LAB-A101).")
        if clean["facility_type"] not in FACILITY_TYPES:
            raise ValidationError(f"Type must be one of: {', '.join(FACILITY_TYPES)}.")
        if clean["display_panel"] not in DISPLAY_PANELS:
            raise ValidationError(f"Display panel must be one of: {', '.join(DISPLAY_PANELS)}.")
        return clean

    def create_room(self, actor: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            admin = self._require_admin(actor)
            room = self._clean_room(data)
            try:
                cur = self.conn.execute(
                    f"INSERT INTO facilities ({', '.join(ROOM_FIELDS)}) VALUES ({', '.join('?' * len(ROOM_FIELDS))})",
                    [room[f] for f in ROOM_FIELDS],
                )
            except sqlite3.IntegrityError:
                raise ValidationError(f"Room code '{room['room_code']}' already exists.")
            self._audit("ROOM_CREATED", admin["user_id"], f"Added room {room['room_code']}", facility_id=cur.lastrowid)
            return dict(self.conn.execute("SELECT * FROM facilities WHERE facility_id = ?", (cur.lastrowid,)).fetchone())

    def update_room(self, actor: Dict[str, Any], facility_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            admin = self._require_admin(actor)
            if not self.conn.execute("SELECT 1 FROM facilities WHERE facility_id = ?", (facility_id,)).fetchone():
                raise ValidationError(f"Room #{facility_id} not found.")
            room = self._clean_room(data)
            try:
                self.conn.execute(
                    f"UPDATE facilities SET {', '.join(f + ' = ?' for f in ROOM_FIELDS)} WHERE facility_id = ?",
                    [room[f] for f in ROOM_FIELDS] + [facility_id],
                )
            except sqlite3.IntegrityError:
                raise ValidationError(f"Room code '{room['room_code']}' already exists.")
            self._audit("ROOM_UPDATED", admin["user_id"], f"Edited room {room['room_code']}", facility_id=facility_id)
            return dict(self.conn.execute("SELECT * FROM facilities WHERE facility_id = ?", (facility_id,)).fetchone())

    def set_room_active(self, actor: Dict[str, Any], facility_id: int, active: bool) -> None:
        with self._lock:
            admin = self._require_admin(actor)
            row = self.conn.execute("SELECT room_code FROM facilities WHERE facility_id = ?", (facility_id,)).fetchone()
            if not row:
                raise ValidationError(f"Room #{facility_id} not found.")
            self.conn.execute("UPDATE facilities SET is_active = ? WHERE facility_id = ?", (int(active), facility_id))
            self._audit("ROOM_ENABLED" if active else "ROOM_DISABLED", admin["user_id"],
                        f"{'Re-opened' if active else 'Closed'} room {row['room_code']} for booking", facility_id=facility_id)

    def delete_room(self, actor: Dict[str, Any], facility_id: int) -> None:
        """Delete a room that has never been booked; otherwise ask to disable it instead."""
        with self._lock:
            admin = self._require_admin(actor)
            row = self.conn.execute("SELECT room_code FROM facilities WHERE facility_id = ?", (facility_id,)).fetchone()
            if not row:
                raise ValidationError(f"Room #{facility_id} not found.")
            if self.conn.execute("SELECT 1 FROM bookings WHERE facility_id = ? LIMIT 1", (facility_id,)).fetchone():
                raise ValidationError(f"{row['room_code']} has booking history, so it can't be deleted. Disable it instead.")
            if self.conn.execute("SELECT 1 FROM course_meetings WHERE facility_id = ? LIMIT 1", (facility_id,)).fetchone():
                raise ValidationError(f"{row['room_code']} has classes on its timetable, so it can't be deleted. "
                                      "Close it and rebuild the course schedule instead.")
            self.conn.execute("DELETE FROM facilities WHERE facility_id = ?", (facility_id,))
            self._audit("ROOM_DELETED", admin["user_id"], f"Deleted room {row['room_code']}", facility_id=facility_id)

    # ------------------------------------------------------------- time slots
    def list_time_slots(self, include_inactive: bool = True) -> List[Dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM time_slots"
            if not include_inactive:
                sql += " WHERE is_active = 1"
            return [dict(r) for r in self.conn.execute(sql + " ORDER BY start_time, end_time").fetchall()]

    def _clean_slot(self, start: str, end: str, exclude_slot_id: Optional[int] = None) -> str:
        start, end = (start or "").strip(), (end or "").strip()
        if not _TIME_RE.match(start) or not _TIME_RE.match(end):
            raise ValidationError("Times must use 24-hour HH:MM format, e.g. 08:00.")
        if end <= start:
            raise ValidationError("End time must be after start time.")
        overlap = self.conn.execute(
            "SELECT label FROM time_slots WHERE is_active = 1 AND slot_id != ? AND start_time < ? AND end_time > ?",
            (exclude_slot_id or 0, end, start),
        ).fetchone()
        if overlap:
            raise ValidationError(f"This overlaps the existing slot {overlap['label']}.")
        return f"{start} - {end}"

    def create_time_slot(self, actor: Dict[str, Any], start: str, end: str) -> Dict[str, Any]:
        with self._lock:
            admin = self._require_admin(actor)
            label = self._clean_slot(start, end)
            try:
                cur = self.conn.execute(
                    "INSERT INTO time_slots (label, start_time, end_time) VALUES (?, ?, ?)",
                    (label, start.strip(), end.strip()),
                )
            except sqlite3.IntegrityError:
                raise ValidationError(f"Slot {label} already exists (it may be disabled).")
            self._audit("SLOT_CREATED", admin["user_id"], f"Added time slot {label}")
            return dict(self.conn.execute("SELECT * FROM time_slots WHERE slot_id = ?", (cur.lastrowid,)).fetchone())

    def update_time_slot(self, actor: Dict[str, Any], slot_id: int, start: str, end: str) -> Dict[str, Any]:
        with self._lock:
            admin = self._require_admin(actor)
            row = self.conn.execute("SELECT * FROM time_slots WHERE slot_id = ?", (slot_id,)).fetchone()
            if not row:
                raise ValidationError(f"Time slot #{slot_id} not found.")
            label = self._clean_slot(start, end, exclude_slot_id=slot_id)
            if label != row["label"] and self._slot_in_use(row["label"]):
                raise ValidationError(
                    f"{row['label']} already has bookings or classes, so its times can't change. Disable it and add a new slot instead."
                )
            try:
                self.conn.execute(
                    "UPDATE time_slots SET label = ?, start_time = ?, end_time = ? WHERE slot_id = ?",
                    (label, start.strip(), end.strip(), slot_id),
                )
            except sqlite3.IntegrityError:
                raise ValidationError(f"Slot {label} already exists.")
            self._audit("SLOT_UPDATED", admin["user_id"], f"Changed time slot {row['label']} to {label}")
            return dict(self.conn.execute("SELECT * FROM time_slots WHERE slot_id = ?", (slot_id,)).fetchone())

    def set_time_slot_active(self, actor: Dict[str, Any], slot_id: int, active: bool) -> None:
        with self._lock:
            admin = self._require_admin(actor)
            row = self.conn.execute("SELECT * FROM time_slots WHERE slot_id = ?", (slot_id,)).fetchone()
            if not row:
                raise ValidationError(f"Time slot #{slot_id} not found.")
            if active:
                self._clean_slot(row["start_time"], row["end_time"], exclude_slot_id=slot_id)
            elif self.conn.execute("SELECT COUNT(*) FROM time_slots WHERE is_active = 1 AND slot_id != ?", (slot_id,)).fetchone()[0] == 0:
                raise ValidationError("At least one time slot must stay open for booking.")
            self.conn.execute("UPDATE time_slots SET is_active = ? WHERE slot_id = ?", (int(active), slot_id))
            self._audit("SLOT_ENABLED" if active else "SLOT_DISABLED", admin["user_id"],
                        f"{'Re-opened' if active else 'Closed'} time slot {row['label']}")

    def delete_time_slot(self, actor: Dict[str, Any], slot_id: int) -> None:
        with self._lock:
            admin = self._require_admin(actor)
            row = self.conn.execute("SELECT * FROM time_slots WHERE slot_id = ?", (slot_id,)).fetchone()
            if not row:
                raise ValidationError(f"Time slot #{slot_id} not found.")
            if self._slot_in_use(row["label"]):
                raise ValidationError(f"{row['label']} has bookings or classes, so it can't be deleted. Disable it instead.")
            if row["is_active"] and self.conn.execute(
                "SELECT COUNT(*) FROM time_slots WHERE is_active = 1 AND slot_id != ?", (slot_id,)
            ).fetchone()[0] == 0:
                raise ValidationError("At least one time slot must stay open for booking.")
            self.conn.execute("DELETE FROM time_slots WHERE slot_id = ?", (slot_id,))
            self._audit("SLOT_DELETED", admin["user_id"], f"Deleted time slot {row['label']}")

    def _slot_in_use(self, label: str) -> bool:
        return any(
            self.conn.execute(f"SELECT 1 FROM {table} WHERE time_slot = ? LIMIT 1", (label,)).fetchone()
            for table in ("bookings", "course_meetings")
        )
