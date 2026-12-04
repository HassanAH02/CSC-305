"""Accounts, sign-in and admin management (rooms, users, time slots).

All write operations take the signed-in user (``actor``) as their first
argument and re-check in the database that the actor is still an active
Administrator before changing anything, so the rules hold even if the GUI
is bypassed.
"""

import datetime
import json
import math
import re
import secrets
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from . import security
from . import sessions as sec

ROLES = ("Student", "Faculty", "Administrator")
ADMIN_ROLE = "Administrator"
TEACHER_ROLE = "Faculty"  # the Dr./teacher role (see app/people.py)
# Higher roles are only given with the person's consent (app/people.py role offers).
ROLE_RANK = {"Student": 0, "Faculty": 1, "Administrator": 2}
FACILITY_TYPES = ("Computer Lab", "Study Room", "AI Research Lab", "Hardware Workshop")
DISPLAY_PANELS = ("IPS", "OLED", "TN", "VA")

# Defaults; administrators can change both in the Security Center policy.
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5
# How long a user has to type their 2-step code after the password was accepted.
TWO_STEP_TICKET_MINUTES = 5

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
    keys = row.keys()
    locked_until = row["locked_until"]
    locked = False
    if locked_until:
        try:
            locked = datetime.datetime.fromisoformat(locked_until) > _now()
        except ValueError:
            locked = False
    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "must_change_password": bool(row["must_change_password"]),
        "has_password": bool(row["password_hash"]),
        "last_login": row["last_login"],
        "locked": locked,
        "locked_until": locked_until if locked else None,
        "totp_enabled": bool(row["totp_enabled"]) if "totp_enabled" in keys else False,
        "password_changed_at": row["password_changed_at"] if "password_changed_at" in keys else None,
    }


class AccountService:
    """Sign-in plus admin CRUD for users, rooms (facilities) and time slots."""

    def __init__(self, db):
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        self._lock = db._lock
        self.security = sec.SecurityService(db)
        # Password accepted, waiting for the 2-step code: ticket -> (user_id, expires).
        self._pending_two_step: Dict[str, Tuple[int, datetime.datetime]] = {}

    # ------------------------------------------------------------------ helpers
    def _audit(self, event: str, user_id: int, details: str, facility_id: int = 0) -> None:
        self.conn.execute(
            "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, ?, ?, ?)",
            (event, facility_id, user_id, details[:255]),
        )

    def check_password_rules(self, password: str, username: str = "", full_name: str = "") -> None:
        """Raise ``ValidationError`` if ``password`` breaks the administrator's password policy."""
        problem = security.password_problems_for(password, self.security.password_policy(), username, full_name)
        if problem:
            raise ValidationError(problem)

    def password_rules_text(self) -> str:
        return self.security.policy_summary()

    def _check_history(self, user_id: int, password: str) -> None:
        keep = self.security.policy()["password_history"]
        if not keep:
            return
        rows = self.conn.execute(
            "SELECT password_hash FROM password_history WHERE user_id = ? ORDER BY changed_at DESC, rowid DESC LIMIT ?",
            (user_id, keep)).fetchall()
        current = self._fetch_user(user_id)
        hashes = [r["password_hash"] for r in rows] + ([current["password_hash"]] if current else [])
        if any(security.verify_password(password, h) for h in hashes if h):
            raise ValidationError(f"You used this password recently. Choose one you haven't used in your last {keep}.")

    def _store_password(self, user_id: int, pw_hash: str, must_change: int) -> None:
        stamp = _now().isoformat(sep=" ")
        self.conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = ?, password_changed_at = ? WHERE user_id = ?",
            (pw_hash, must_change, stamp, user_id))
        self.conn.execute("INSERT INTO password_history (user_id, password_hash, changed_at) VALUES (?, ?, ?)",
                          (user_id, pw_hash, stamp))
        keep = max(self.security.policy()["password_history"], 1)
        self.conn.execute(
            "DELETE FROM password_history WHERE user_id = ? AND rowid NOT IN ("
            "SELECT rowid FROM password_history WHERE user_id = ? ORDER BY changed_at DESC, rowid DESC LIMIT ?)",
            (user_id, user_id, keep))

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
                    "UPDATE users SET full_name = ?, role = ?, password_hash = ?, is_active = 1, must_change_password = 0, "
                    "password_changed_at = ? WHERE user_id = ?",
                    (full_name.strip(), ADMIN_ROLE, pw_hash, _now().isoformat(sep=" "), existing["user_id"]),
                )
                user_id = existing["user_id"]
            else:
                cur = self.conn.execute(
                    "INSERT INTO users (username, full_name, role, password_hash, password_changed_at) VALUES (?, ?, ?, ?, ?)",
                    (username, full_name.strip(), ADMIN_ROLE, pw_hash, _now().isoformat(sep=" ")),
                )
                user_id = cur.lastrowid
            self._audit("ADMIN_SETUP", user_id, f"Initial administrator '{username}' created")
            return _public_user(self._fetch_user(user_id))

    # ---------------------------------------------------------------- sign in
    def authenticate(self, username: str, password: str) -> Dict[str, Any]:
        """Check the password. Returns the user dict on success, raises ``AuthError`` otherwise.

        When the account has 2-step verification turned on, the returned dict has
        ``two_step_required = True`` and a ``two_step_ticket``; finish with
        :meth:`verify_two_step`. Otherwise the sign-in is complete.
        """
        username = security.normalize_username(username)
        generic = "Incorrect username or password."
        with self._lock:
            row = self.conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            if not row or not row["password_hash"]:
                security.burn_time(password or "x")
                self.security.on_failed_sign_in(username, None, "Unknown username" if not row else "No password set")
                raise AuthError(generic)
            self._check_locked(row)
            if not security.verify_password(password or "", row["password_hash"]):
                self._register_failure(row, f"Failed sign-in for '{username}'", "Wrong password")
                raise AuthError(generic)
            if "signup_status" in row.keys() and row["signup_status"] == "pending":
                raise AuthError("Your faculty account is waiting for an administrator to approve it. "
                                "You'll be able to sign in once it's approved.")
            if not row["is_active"]:
                self.security.on_disabled_sign_in(username, row["user_id"])
                raise AuthError("This account is disabled. Contact an administrator.")
            if security.needs_rehash(row["password_hash"]):
                self.conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?",
                                  (security.hash_password(password), row["user_id"]))
            if row["totp_enabled"] and row["totp_secret"]:
                ticket = secrets.token_urlsafe(16)
                self._pending_two_step = {t: v for t, v in self._pending_two_step.items() if v[1] > _now()}
                self._pending_two_step[ticket] = (
                    row["user_id"], _now() + datetime.timedelta(minutes=TWO_STEP_TICKET_MINUTES))
                user = _public_user(row)
                user.update(two_step_required=True, two_step_ticket=ticket)
                return user
            return self._complete_sign_in(row)

    def _check_locked(self, row: sqlite3.Row) -> None:
        if row["locked_until"]:
            locked_until = datetime.datetime.fromisoformat(row["locked_until"])
            if locked_until > _now():
                mins = max(1, math.ceil((locked_until - _now()).total_seconds() / 60))
                self.security.record_event(sec.SIGN_IN_FAILED, row["username"], row["user_id"], "warning",
                                           "Tried while the account was locked")
                raise AuthError(f"Too many failed attempts. Try again in about {mins} minute(s).")

    def _register_failure(self, row: sqlite3.Row, audit_text: str, reason: str, two_step: bool = False) -> None:
        policy = self.security.policy()
        attempts = row["failed_attempts"] + 1
        locked = None
        if attempts >= policy["max_failed_attempts"]:
            locked = (_now() + datetime.timedelta(minutes=policy["lockout_minutes"])).isoformat()
            attempts = 0
        self.conn.execute(
            "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE user_id = ?",
            (attempts, locked, row["user_id"]),
        )
        self._audit("LOGIN_FAILED", row["user_id"], audit_text + (" (account locked)" if locked else ""))
        self.security.on_failed_sign_in(row["username"], row["user_id"], reason, locked=bool(locked), two_step=two_step)
        if locked:
            raise AuthError(f"Too many failed attempts. Account locked for {policy['lockout_minutes']} minutes.")

    def _complete_sign_in(self, row: sqlite3.Row, used_2fa: bool = False) -> Dict[str, Any]:
        summary = self.security.sign_in_summary(row["user_id"], row["username"])
        must_change = row["must_change_password"]
        max_age = self.security.policy()["password_max_age_days"]
        changed = sec.parse(row["password_changed_at"])
        if max_age and changed and _now() - changed > datetime.timedelta(days=max_age) and not must_change:
            must_change = 1
            self.security.record_event(sec.PASSWORD_EXPIRED, row["username"], row["user_id"], "info",
                                       f"Password older than {max_age} days")
        self.conn.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login = ?, must_change_password = ? "
            "WHERE user_id = ?",
            (_now().isoformat(sep=" "), must_change, row["user_id"]),
        )
        self._audit("LOGIN", row["user_id"], f"'{row['username']}' signed in")
        user = _public_user(self._fetch_user(row["user_id"]))
        user.update(summary)
        user["used_2fa"] = used_2fa
        user["two_step_required"] = False
        return user

    def verify_two_step(self, ticket: str, code: str) -> Dict[str, Any]:
        """Second sign-in step: a 6-digit authenticator code or a one-time recovery code."""
        with self._lock:
            pending = self._pending_two_step.get(ticket or "")
            if not pending or pending[1] < _now():
                self._pending_two_step.pop(ticket or "", None)
                raise AuthError("This sign-in took too long. Enter your password again.")
            row = self._fetch_user(pending[0])
            if row is None or not row["is_active"]:
                self._pending_two_step.pop(ticket, None)
                raise AuthError("This account is disabled. Contact an administrator.")
            try:
                self._check_locked(row)
            except AuthError:
                self._pending_two_step.pop(ticket, None)
                raise
            code = (code or "").strip()
            if security.verify_totp(row["totp_secret"], code):
                self._pending_two_step.pop(ticket, None)
                return self._complete_sign_in(row, used_2fa=True)
            if self._use_recovery_code(row, code):
                self._pending_two_step.pop(ticket, None)
                return self._complete_sign_in(row, used_2fa=True)
            try:
                self._register_failure(row, f"Wrong 2-step code for '{row['username']}'", "Wrong 2-step code",
                                       two_step=True)
            except AuthError:
                self._pending_two_step.pop(ticket, None)
                raise
            raise AuthError("That code didn't work. Check your authenticator app and try again.")

    def _use_recovery_code(self, row: sqlite3.Row, code: str) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}", code or ""):
            return False
        stored = json.loads(row["recovery_codes"] or "[]")
        digest = security.hash_recovery_code(code)
        if digest not in stored:
            return False
        stored.remove(digest)
        self.conn.execute("UPDATE users SET recovery_codes = ? WHERE user_id = ?", (json.dumps(stored), row["user_id"]))
        self.security.record_event(sec.RECOVERY_CODE_USED, row["username"], row["user_id"], "warning",
                                   f"{len(stored)} recovery codes left")
        self.security.raise_alert("RECOVERY_CODE_USED", "info",
                                  f"'{row['username']}' signed in with a recovery code ({len(stored)} left).",
                                  row["user_id"], row["username"])
        return True

    # ------------------------------------------------------- 2-step settings
    def _confirm_password(self, row: Optional[sqlite3.Row], password: str) -> sqlite3.Row:
        if not row or not security.verify_password(password or "", row["password_hash"]):
            raise AuthError("Current password is incorrect.")
        return row

    def begin_two_step_setup(self, user_id: int) -> Dict[str, str]:
        """A new secret to show the user; nothing is saved until they confirm a code."""
        with self._lock:
            row = self._fetch_user(user_id)
            if not row:
                raise ValidationError("User not found.")
            secret = security.generate_totp_secret()
            return {"secret": secret, "formatted": security.format_secret(secret),
                    "uri": security.provisioning_uri(secret, row["username"])}

    def enable_two_step(self, user_id: int, secret: str, code: str, current_password: str) -> List[str]:
        """Turn on 2-step verification after checking one code. Returns the recovery codes (shown once)."""
        with self._lock:
            row = self._confirm_password(self._fetch_user(user_id), current_password)
            if not security.verify_totp(secret, code):
                raise ValidationError("That code doesn't match. Make sure the key was entered correctly and "
                                      "your device's clock is right, then try the newest code.")
            codes = security.generate_recovery_codes()
            self.conn.execute(
                "UPDATE users SET totp_secret = ?, totp_enabled = 1, recovery_codes = ? WHERE user_id = ?",
                (secret, json.dumps([security.hash_recovery_code(c) for c in codes]), user_id))
            self._audit("TWO_STEP_ENABLED", user_id, f"'{row['username']}' turned on 2-step verification")
            self.security.record_event(sec.TWO_STEP_ENABLED, row["username"], user_id)
            return codes

    def disable_two_step(self, user_id: int, current_password: str) -> None:
        with self._lock:
            row = self._confirm_password(self._fetch_user(user_id), current_password)
            self._clear_two_step(row, f"'{row['username']}' turned off 2-step verification")

    def new_recovery_codes(self, user_id: int, current_password: str) -> List[str]:
        with self._lock:
            row = self._confirm_password(self._fetch_user(user_id), current_password)
            if not row["totp_enabled"]:
                raise ValidationError("Turn on 2-step verification first.")
            codes = security.generate_recovery_codes()
            self.conn.execute("UPDATE users SET recovery_codes = ? WHERE user_id = ?",
                              (json.dumps([security.hash_recovery_code(c) for c in codes]), user_id))
            self.security.record_event(sec.TWO_STEP_ENABLED, row["username"], user_id, "info", "New recovery codes")
            return codes

    def recovery_codes_left(self, user_id: int) -> int:
        with self._lock:
            row = self._fetch_user(user_id)
            return len(json.loads(row["recovery_codes"] or "[]")) if row else 0

    def _clear_two_step(self, row: sqlite3.Row, text: str, by_admin: str = "") -> None:
        self.conn.execute("UPDATE users SET totp_secret = NULL, totp_enabled = 0, recovery_codes = NULL "
                          "WHERE user_id = ?", (row["user_id"],))
        self._audit("TWO_STEP_DISABLED", row["user_id"], text)
        self.security.record_event(sec.TWO_STEP_DISABLED, row["username"], row["user_id"],
                                   "warning" if by_admin else "info", f"Reset by {by_admin}" if by_admin else "")

    def reset_two_step(self, actor: Dict[str, Any], user_id: int) -> None:
        """Administrator: turn off 2-step for someone who lost their phone."""
        with self._lock:
            admin = self._require_admin(actor)
            row = self._fetch_user(user_id)
            if not row:
                raise ValidationError(f"User #{user_id} not found.")
            if not row["totp_enabled"]:
                raise ValidationError(f"'{row['username']}' doesn't use 2-step verification.")
            self._clear_two_step(row, f"{admin['username']} reset 2-step verification for '{row['username']}'",
                                 by_admin=admin["username"])

    def unlock_user(self, actor: Dict[str, Any], user_id: int) -> None:
        with self._lock:
            admin = self._require_admin(actor)
            row = self._fetch_user(user_id)
            if not row:
                raise ValidationError(f"User #{user_id} not found.")
            self.conn.execute("UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE user_id = ?", (user_id,))
            self._audit("USER_UNLOCKED", admin["user_id"], f"Unlocked '{row['username']}'")
            self.security.record_event(sec.ACCOUNT_UNLOCKED, row["username"], user_id, "info",
                                       f"Unlocked by {admin['username']}")

    def sign_out_everywhere(self, actor: Dict[str, Any], user_id: int) -> int:
        with self._lock:
            admin = self._require_admin(actor)
            return self.security.revoke_user_sessions(user_id, admin["username"])

    def change_password(self, user_id: int, current_password: str, new_password: str) -> None:
        with self._lock:
            row = self._fetch_user(user_id)
            if not row or not security.verify_password(current_password, row["password_hash"]):
                raise AuthError("Current password is incorrect.")
            self.check_password_rules(new_password, row["username"], row["full_name"])
            if current_password == new_password:
                raise ValidationError("New password must be different from the current one.")
            self._check_history(user_id, new_password)
            self._store_password(user_id, security.hash_password(new_password), 0)
            self._audit("PASSWORD_CHANGED", user_id, f"'{row['username']}' changed their password")
            self.security.record_event(sec.PASSWORD_CHANGED, row["username"], user_id)

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetch_user(user_id)
            return _public_user(row) if row else None

    # ------------------------------------------------------------------ users
    def _validate_new_user(self, username: str, full_name: str, role: str, password: str) -> None:
        problem = security.username_problems(username)
        if problem:
            raise ValidationError(problem)
        self.check_password_rules(password, username, full_name)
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
                    "INSERT INTO users (username, full_name, role, password_hash, must_change_password, password_changed_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (username, full_name.strip(), role, security.hash_password(password), int(must_change_password),
                     _now().isoformat(sep=" ")),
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
            if (ROLE_RANK.get(new_role, 0) > ROLE_RANK.get(row["role"], 0) and row["password_hash"]
                    and user_id != admin["user_id"]):
                raise ValidationError(f"A promotion to {new_role} needs {row['full_name']}'s consent. Use "
                                      "'Offer promotion': the new role starts when they accept it.")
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
            if not new_active and row["is_active"]:
                self.security.revoke_user_sessions(user_id, admin["username"], "Account disabled")
            return _public_user(self._fetch_user(user_id))

    def reset_password(self, actor: Dict[str, Any], user_id: int, new_password: str) -> None:
        """Set a temporary password; the user must change it at next sign-in."""
        with self._lock:
            admin = self._require_admin(actor)
            row = self._fetch_user(user_id)
            if not row:
                raise ValidationError(f"User #{user_id} not found.")
            self.check_password_rules(new_password, row["username"], row["full_name"])
            self._store_password(user_id, security.hash_password(new_password), int(user_id != admin["user_id"]))
            self.conn.execute("UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE user_id = ?", (user_id,))
            self._audit("PASSWORD_RESET", admin["user_id"], f"Reset password for '{row['username']}'")
            self.security.record_event(sec.PASSWORD_RESET, row["username"], user_id, "info",
                                       f"Reset by {admin['username']}")
            if user_id != admin["user_id"]:
                self.security.revoke_user_sessions(user_id, admin["username"], "Password was reset")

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
