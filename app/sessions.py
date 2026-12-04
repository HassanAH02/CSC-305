"""Security Center back end: sign-in sessions, security events, alerts and policy.

Every sign-in opens a row in ``login_sessions``; the desktop app sends a
heartbeat once a minute and closes the session when the user signs out, is
signed out for inactivity, closes the window, or is signed out by an
administrator. Every sign-in attempt (good or bad), sign-out, lockout,
password or two-step change is written to ``security_events``.

Simple rules turn suspicious patterns into ``security_alerts``:

* several failed attempts on one account in a few minutes (password guessing),
* an account being locked,
* many attempts with usernames that don't exist (username guessing),
* a sign-in right after a run of failures,
* a sign-in from a device the account has never used,
* an administrator signing in between midnight and 5 AM,
* the same account signed in on two devices at once.

The policy (idle timeout, lockout, password rules) is stored in
``security_settings`` and edited by administrators.
"""

import datetime
import platform
import secrets
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

ADMIN_ROLE = "Administrator"

# How often the app reports that a session is still alive, and how long a
# session may stay silent before it is closed as "Connection lost".
HEARTBEAT_SECONDS = 60
STALE_AFTER_MINUTES = 5

# Detection windows.
FAILED_BURST_COUNT = 3
FAILED_BURST_MINUTES = 10
UNKNOWN_USER_BURST = 5
OFF_HOURS = (0, 5)  # 00:00 - 04:59
ALERT_DEDUPE_MINUTES = 30

# --- event types (stored) and their labels (shown) ---------------------------
SIGN_IN = "SIGN_IN"
SIGN_OUT = "SIGN_OUT"
TIMED_OUT = "TIMED_OUT"
APP_CLOSED = "APP_CLOSED"
CONNECTION_LOST = "CONNECTION_LOST"
SESSION_EXPIRED = "SESSION_EXPIRED"
SESSION_REVOKED = "SESSION_REVOKED"
SIGN_IN_FAILED = "SIGN_IN_FAILED"
ACCOUNT_LOCKED = "ACCOUNT_LOCKED"
ACCOUNT_UNLOCKED = "ACCOUNT_UNLOCKED"
DISABLED_SIGN_IN = "DISABLED_SIGN_IN"
TWO_STEP_FAILED = "TWO_STEP_FAILED"
TWO_STEP_ENABLED = "TWO_STEP_ENABLED"
TWO_STEP_DISABLED = "TWO_STEP_DISABLED"
RECOVERY_CODE_USED = "RECOVERY_CODE_USED"
PASSWORD_CHANGED = "PASSWORD_CHANGED"
PASSWORD_RESET = "PASSWORD_RESET"
PASSWORD_EXPIRED = "PASSWORD_EXPIRED"
POLICY_CHANGED = "POLICY_CHANGED"

EVENT_LABELS = {
    SIGN_IN: "Signed in",
    SIGN_OUT: "Signed out",
    TIMED_OUT: "Timed out (inactive)",
    APP_CLOSED: "Closed the app",
    CONNECTION_LOST: "Connection lost",
    SESSION_EXPIRED: "Session expired",
    SESSION_REVOKED: "Signed out by admin",
    SIGN_IN_FAILED: "Failed sign-in",
    ACCOUNT_LOCKED: "Account locked",
    ACCOUNT_UNLOCKED: "Account unlocked",
    DISABLED_SIGN_IN: "Disabled account tried",
    TWO_STEP_FAILED: "Wrong 2-step code",
    TWO_STEP_ENABLED: "2-step turned on",
    TWO_STEP_DISABLED: "2-step turned off",
    RECOVERY_CODE_USED: "Recovery code used",
    PASSWORD_CHANGED: "Password changed",
    PASSWORD_RESET: "Password reset by admin",
    PASSWORD_EXPIRED: "Password expired",
    POLICY_CHANGED: "Policy changed",
}

# Session end reasons, keyed by the event they write.
END_REASONS = {
    SIGN_OUT: "Signed out",
    TIMED_OUT: "Timed out (inactive)",
    APP_CLOSED: "Closed the app",
    CONNECTION_LOST: "Connection lost",
    SESSION_EXPIRED: "Session expired",
    SESSION_REVOKED: "Signed out by admin",
}

SEVERITIES = ("info", "warning", "critical")

# Administrator-editable policy: key -> (default, minimum, maximum, label).
POLICY_FIELDS: Dict[str, Tuple[int, int, int, str]] = {
    "idle_timeout_minutes": (15, 0, 240, "Sign out after inactivity (minutes, 0 = never)"),
    "session_max_hours": (12, 1, 72, "Longest session before signing in again (hours)"),
    "max_failed_attempts": (5, 3, 20, "Failed attempts before an account is locked"),
    "lockout_minutes": (5, 1, 1440, "Lockout length (minutes)"),
    "min_password_length": (8, 8, 64, "Minimum password length"),
    "require_mixed_case": (0, 0, 1, "Passwords need upper- and lower-case letters"),
    "require_symbol": (0, 0, 1, "Passwords need a symbol"),
    "password_history": (5, 0, 24, "Block reuse of the last N passwords (0 = off)"),
    "password_max_age_days": (0, 0, 730, "Ask for a new password after N days (0 = never)"),
}
BOOLEAN_POLICY = ("require_mixed_case", "require_symbol")


class SecurityPermissionError(PermissionError):
    """Only an active administrator may view or change security data."""


def now() -> datetime.datetime:
    return datetime.datetime.now().replace(microsecond=0)


def stamp(when: Optional[datetime.datetime] = None) -> str:
    return (when or now()).isoformat(sep=" ", timespec="seconds")


def parse(value: Optional[str]) -> Optional[datetime.datetime]:
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(str(value))
    except ValueError:
        return None


def this_device() -> str:
    """'HOSTNAME · Windows 11' style label for the computer running the app."""
    system = platform.system() or "Unknown OS"
    name = {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}.get(system, system)
    release = platform.release() if system == "Windows" else ""
    host = (platform.node() or "This computer").split(".")[0]
    return f"{host} · {name} {release}".strip()


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def ago(when: Optional[datetime.datetime], ref: Optional[datetime.datetime] = None) -> str:
    if when is None:
        return "never"
    secs = ((ref or now()) - when).total_seconds()
    if secs < 60:
        return "just now"
    return format_duration(secs) + " ago"


class SecurityService:
    """Sessions, events, alerts and the security policy."""

    def __init__(self, db):
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        self._lock = db._lock

    # ------------------------------------------------------------------ access
    def _require_admin(self, actor: Optional[Dict[str, Any]]) -> sqlite3.Row:
        row = None
        if actor and actor.get("user_id") is not None:
            row = self.conn.execute("SELECT * FROM users WHERE user_id = ?", (int(actor["user_id"]),)).fetchone()
        if not row or not row["is_active"] or row["role"] != ADMIN_ROLE:
            raise SecurityPermissionError("Only an active Administrator can open the Security Center.")
        return row

    # ------------------------------------------------------------------ policy
    def policy(self) -> Dict[str, int]:
        with self._lock:
            stored = {r["key"]: r["value"] for r in self.conn.execute("SELECT key, value FROM security_settings")}
        result: Dict[str, int] = {}
        for key, (default, low, high, _label) in POLICY_FIELDS.items():
            try:
                result[key] = min(high, max(low, int(stored.get(key, default))))
            except (TypeError, ValueError):
                result[key] = default
        return result

    def password_policy(self) -> Dict[str, Any]:
        p = self.policy()
        return {"min_length": p["min_password_length"], "require_mixed_case": bool(p["require_mixed_case"]),
                "require_symbol": bool(p["require_symbol"])}

    def policy_summary(self) -> str:
        p = self.policy()
        parts = [f"at least {p['min_password_length']} characters with a letter and a number"]
        if p["require_mixed_case"]:
            parts.append("upper- and lower-case letters")
        if p["require_symbol"]:
            parts.append("a symbol")
        return "Use " + ", ".join(parts) + "."

    def update_policy(self, actor: Dict[str, Any], values: Dict[str, Any]) -> Dict[str, int]:
        from .accounts import ValidationError

        with self._lock:
            admin = self._require_admin(actor)
            current = self.policy()
            clean: Dict[str, int] = {}
            for key, raw in values.items():
                if key not in POLICY_FIELDS:
                    continue
                default, low, high, label = POLICY_FIELDS[key]
                if key in BOOLEAN_POLICY:
                    clean[key] = 1 if raw in (True, 1, "1", "true", "True", "yes") else 0
                    continue
                try:
                    value = int(str(raw).strip())
                except (TypeError, ValueError):
                    raise ValidationError(f"{label}: enter a whole number.")
                if not low <= value <= high:
                    raise ValidationError(f"{label}: must be between {low} and {high}.")
                clean[key] = value
            changed = [k for k, v in clean.items() if current.get(k) != v]
            for key in changed:
                self.conn.execute("INSERT INTO security_settings (key, value) VALUES (?, ?) "
                                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(clean[key])))
            if changed:
                desc = ", ".join(f"{k} {current[k]} -> {clean[k]}" for k in changed)
                self.record_event(POLICY_CHANGED, admin["username"], admin["user_id"], "info", desc)
                self.conn.execute(
                    "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, ?, ?)",
                    ("SECURITY_POLICY", admin["user_id"], f"Security policy changed: {desc}"[:255]))
            return self.policy()

    # ------------------------------------------------------------------ events
    def record_event(self, event_type: str, username: str, user_id: Optional[int] = None, severity: str = "info",
                     details: str = "", session_id: Optional[int] = None, device: Optional[str] = None,
                     at: Optional[datetime.datetime] = None) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO security_events (occurred_at, user_id, username, event_type, severity, device, details, "
                "session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (stamp(at), user_id, (username or "")[:64], event_type, severity,
                 this_device() if device is None else device, (details or "")[:255], session_id))

    def raise_alert(self, alert_type: str, severity: str, message: str, user_id: Optional[int] = None,
                    username: str = "", at: Optional[datetime.datetime] = None,
                    dedupe_minutes: int = ALERT_DEDUPE_MINUTES) -> bool:
        """Open an alert unless the same one is already open for this user recently."""
        when = at or now()
        with self._lock:
            dup = self.conn.execute(
                "SELECT 1 FROM security_alerts WHERE alert_type = ? AND username = ? AND status = 'Open' "
                "AND created_at >= ? LIMIT 1",
                (alert_type, username or "", stamp(when - datetime.timedelta(minutes=dedupe_minutes)))).fetchone()
            if dup:
                return False
            self.conn.execute(
                "INSERT INTO security_alerts (created_at, user_id, username, alert_type, severity, message) "
                "VALUES (?, ?, ?, ?, ?, ?)", (stamp(when), user_id, username or "", alert_type, severity, message[:255]))
            return True

    def _count_events(self, event_types: Tuple[str, ...], since: datetime.datetime, username: Optional[str] = None,
                      unknown_only: bool = False) -> int:
        sql = (f"SELECT COUNT(*) FROM security_events WHERE event_type IN ({','.join('?' * len(event_types))}) "
               "AND occurred_at >= ?")
        params: List[Any] = list(event_types) + [stamp(since)]
        if username is not None:
            sql += " AND username = ?"
            params.append(username)
        if unknown_only:
            sql += " AND user_id IS NULL"
        return self.conn.execute(sql, params).fetchone()[0]

    # -------------------------------------------------- hooks used by accounts
    def on_failed_sign_in(self, username: str, user_id: Optional[int], reason: str, locked: bool = False,
                          two_step: bool = False) -> None:
        when = now()
        with self._lock:
            event = TWO_STEP_FAILED if two_step else SIGN_IN_FAILED
            self.record_event(event, username, user_id, "warning", reason)
            if user_id is None:
                n = self._count_events((SIGN_IN_FAILED,), when - datetime.timedelta(minutes=FAILED_BURST_MINUTES),
                                       unknown_only=True)
                if n >= UNKNOWN_USER_BURST:
                    self.raise_alert("USERNAME_GUESSING", "warning",
                                     f"{n} sign-in attempts with usernames that don't exist in "
                                     f"{FAILED_BURST_MINUTES} minutes (someone may be guessing usernames).")
                return
            if locked:
                self.record_event(ACCOUNT_LOCKED, username, user_id, "critical",
                                  f"Locked for {self.policy()['lockout_minutes']} min after repeated failures")
                self.raise_alert("ACCOUNT_LOCKED", "critical",
                                 f"'{username}' was locked after {self.policy()['max_failed_attempts']} failed "
                                 "attempts in a row.", user_id, username, dedupe_minutes=1)
                return
            n = self._count_events((SIGN_IN_FAILED, TWO_STEP_FAILED),
                                   when - datetime.timedelta(minutes=FAILED_BURST_MINUTES), username=username)
            if n >= FAILED_BURST_COUNT:
                self.raise_alert("PASSWORD_GUESSING", "warning",
                                 f"{n} failed sign-in attempts for '{username}' in the last "
                                 f"{FAILED_BURST_MINUTES} minutes.", user_id, username)

    def on_disabled_sign_in(self, username: str, user_id: int) -> None:
        self.record_event(DISABLED_SIGN_IN, username, user_id, "warning", "Correct password, but the account is disabled")
        self.raise_alert("DISABLED_ACCOUNT_USED", "warning",
                         f"Someone signed in with the correct password for the disabled account '{username}'.",
                         user_id, username)

    def sign_in_summary(self, user_id: int, username: str) -> Dict[str, Any]:
        """What to tell a user right after they sign in (call before the new session starts)."""
        with self._lock:
            prev = self.conn.execute(
                "SELECT started_at, device FROM login_sessions WHERE user_id = ? ORDER BY started_at DESC LIMIT 1",
                (user_id,)).fetchone()
            since = prev["started_at"] if prev else "0000"
            failed = self.conn.execute(
                "SELECT COUNT(*) FROM security_events WHERE username = ? AND event_type IN (?, ?) AND occurred_at >= ?",
                (username, SIGN_IN_FAILED, TWO_STEP_FAILED, since)).fetchone()[0]
        return {"previous_sign_in": prev["started_at"] if prev else None,
                "previous_device": prev["device"] if prev else None, "failed_since_last": failed}

    # ---------------------------------------------------------------- sessions
    def start_session(self, user: Dict[str, Any], used_2fa: bool = False, device: Optional[str] = None,
                      at: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        """Open a session for a user who has just signed in; returns it with its token."""
        when = at or now()
        device = this_device() if device is None else device
        token = secrets.token_urlsafe(24)
        with self._lock:
            self.sweep_stale()
            uid, username = int(user["user_id"]), user["username"]
            role = user.get("role") or ""
            prior_devices = {r["device"] for r in self.conn.execute(
                "SELECT DISTINCT device FROM login_sessions WHERE user_id = ?", (uid,))}
            others = self.conn.execute(
                "SELECT device FROM login_sessions WHERE user_id = ? AND ended_at IS NULL", (uid,)).fetchall()
            recent_failed = self._count_events((SIGN_IN_FAILED, TWO_STEP_FAILED),
                                               when - datetime.timedelta(minutes=30), username=username)
            cur = self.conn.execute(
                "INSERT INTO login_sessions (token, user_id, started_at, last_seen, device, used_2fa) "
                "VALUES (?, ?, ?, ?, ?, ?)", (token, uid, stamp(when), stamp(when), device, int(used_2fa)))
            sid = cur.lastrowid
            self.record_event(SIGN_IN, username, uid, "info", "With 2-step verification" if used_2fa else "Password",
                              session_id=sid, device=device, at=when)
            if prior_devices and device not in prior_devices:
                self.raise_alert("NEW_DEVICE", "info", f"'{username}' signed in from a new device: {device}.",
                                 uid, username, at=when)
            if role == ADMIN_ROLE and OFF_HOURS[0] <= when.hour < OFF_HOURS[1]:
                self.raise_alert("OFF_HOURS_ADMIN", "warning",
                                 f"Administrator '{username}' signed in at {when:%H:%M}, outside normal hours.",
                                 uid, username, at=when)
            if any(r["device"] != device for r in others):
                self.raise_alert("CONCURRENT_SESSIONS", "warning",
                                 f"'{username}' is signed in on two devices at once.", uid, username, at=when)
            if recent_failed >= FAILED_BURST_COUNT:
                self.raise_alert("SIGN_IN_AFTER_FAILURES", "warning",
                                 f"'{username}' signed in after {recent_failed} failed attempts. "
                                 "Check that it was really them.", uid, username, at=when)
            return {"session_id": sid, "token": token, "user_id": uid, "username": username,
                    "started_at": stamp(when), "device": device}

    def heartbeat(self, token: str) -> Tuple[bool, str]:
        """Mark a session alive. Returns (still_active, end_reason)."""
        with self._lock:
            row = self.conn.execute(
                "SELECT s.*, u.username, u.is_active FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
                "WHERE s.token = ?", (token,)).fetchone()
            if row is None:
                return False, "Session not found"
            if row["ended_at"]:
                return False, row["end_reason"] or "Signed out"
            if not row["is_active"]:
                self._close(row, SESSION_REVOKED, "Account disabled")
                return False, "Your account was disabled"
            started = parse(row["started_at"]) or now()
            if now() - started > datetime.timedelta(hours=self.policy()["session_max_hours"]):
                self._close(row, SESSION_EXPIRED)
                return False, END_REASONS[SESSION_EXPIRED]
            self.conn.execute("UPDATE login_sessions SET last_seen = ? WHERE session_id = ?",
                              (stamp(), row["session_id"]))
            return True, ""

    def end_session(self, token: str, event: str = SIGN_OUT, details: str = "") -> bool:
        """Close the caller's own session (sign-out, timeout, window closed)."""
        with self._lock:
            row = self.conn.execute(
                "SELECT s.*, u.username FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
                "WHERE s.token = ? AND s.ended_at IS NULL", (token,)).fetchone()
            if row is None:
                return False
            self._close(row, event, details)
            return True

    def _close(self, row: sqlite3.Row, event: str, details: str = "",
               at: Optional[datetime.datetime] = None) -> None:
        when = at or now()
        started = parse(row["started_at"]) or when
        reason = END_REASONS.get(event, EVENT_LABELS.get(event, event))
        self.conn.execute("UPDATE login_sessions SET ended_at = ?, end_reason = ?, last_seen = ? "
                          "WHERE session_id = ? AND ended_at IS NULL",
                          (stamp(when), reason, stamp(when), row["session_id"]))
        username = row["username"] if "username" in row.keys() else ""
        self.record_event(event, username, row["user_id"], "warning" if event == SESSION_REVOKED else "info",
                          details or f"Session lasted {format_duration((when - started).total_seconds())}",
                          session_id=row["session_id"], device=row["device"], at=when)

    def sweep_stale(self) -> int:
        """Close sessions whose app stopped sending heartbeats (crash, power cut)."""
        cutoff = stamp(now() - datetime.timedelta(minutes=STALE_AFTER_MINUTES))
        with self._lock:
            rows = self.conn.execute(
                "SELECT s.*, u.username FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
                "WHERE s.ended_at IS NULL AND s.last_seen < ?", (cutoff,)).fetchall()
            for row in rows:
                self._close(row, CONNECTION_LOST, "The app stopped responding", at=parse(row["last_seen"]))
            return len(rows)

    def revoke_session(self, actor: Dict[str, Any], session_id: int) -> str:
        with self._lock:
            admin = self._require_admin(actor)
            row = self.conn.execute(
                "SELECT s.*, u.username FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
                "WHERE s.session_id = ? AND s.ended_at IS NULL", (session_id,)).fetchone()
            if row is None:
                from .accounts import ValidationError

                raise ValidationError("That session has already ended.")
            self._close(row, SESSION_REVOKED, f"Signed out by {admin['username']}")
            return row["username"]

    def revoke_user_sessions(self, user_id: int, by: str, reason: str = "") -> int:
        """End every open session of a user (used when an account is disabled or reset)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT s.*, u.username FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
                "WHERE s.user_id = ? AND s.ended_at IS NULL", (user_id,)).fetchall()
            for row in rows:
                self._close(row, SESSION_REVOKED, reason or f"Signed out by {by}")
            return len(rows)

    def end_other_sessions(self, user_id: int, keep_token: str) -> int:
        """'Sign out everywhere else' for the signed-in user."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT s.*, u.username FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
                "WHERE s.user_id = ? AND s.ended_at IS NULL AND s.token != ?", (user_id, keep_token)).fetchall()
            for row in rows:
                self._close(row, SESSION_REVOKED, "Signed out from another device by the user")
            return len(rows)

    # ----------------------------------------------------------------- reports
    def _session_rows(self, where: str, params: List[Any], limit: int) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT s.session_id, s.user_id, s.started_at, s.last_seen, s.ended_at, s.end_reason, s.device, "
            "s.used_2fa, u.username, u.full_name, u.role FROM login_sessions s JOIN users u ON u.user_id = s.user_id "
            f"WHERE {where} ORDER BY s.started_at DESC LIMIT ?", params + [limit]).fetchall()
        ref = now()
        out = []
        for r in rows:
            d = dict(r)
            start, end = parse(r["started_at"]), parse(r["ended_at"]) or ref
            d["duration_s"] = (end - start).total_seconds() if start else None
            d["duration"] = format_duration(d["duration_s"])
            d["idle"] = ago(parse(r["last_seen"]), ref)
            out.append(d)
        return out

    def active_sessions(self, actor: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self._lock:
            self._require_admin(actor)
            self.sweep_stale()
            return self._session_rows("s.ended_at IS NULL", [], 1000)

    def session_history(self, actor: Dict[str, Any], days: Optional[int] = 30, search: str = "",
                        limit: int = 3000) -> List[Dict[str, Any]]:
        with self._lock:
            self._require_admin(actor)
            self.sweep_stale()
            where, params = "1 = 1", []  # type: Tuple[str, List[Any]]
            if days:
                where += " AND s.started_at >= ?"
                params.append(stamp(now() - datetime.timedelta(days=days)))
            if search.strip():
                like = f"%{search.strip().lower()}%"
                where += " AND (LOWER(u.username) LIKE ? OR LOWER(u.full_name) LIKE ? OR LOWER(s.device) LIKE ?)"
                params += [like, like, like]
            return self._session_rows(where, params, limit)

    def events(self, actor: Dict[str, Any], days: Optional[int] = 30, event_types: Optional[List[str]] = None,
               search: str = "", limit: int = 3000) -> List[Dict[str, Any]]:
        with self._lock:
            self._require_admin(actor)
            sql = ("SELECT e.*, COALESCE(u.full_name, '') AS full_name, COALESCE(u.role, '') AS role "
                   "FROM security_events e LEFT JOIN users u ON u.user_id = e.user_id WHERE 1 = 1")
            params: List[Any] = []
            if days:
                sql += " AND e.occurred_at >= ?"
                params.append(stamp(now() - datetime.timedelta(days=days)))
            if event_types:
                sql += f" AND e.event_type IN ({','.join('?' * len(event_types))})"
                params += list(event_types)
            if search.strip():
                like = f"%{search.strip().lower()}%"
                sql += (" AND (LOWER(e.username) LIKE ? OR LOWER(COALESCE(u.full_name, '')) LIKE ? "
                        "OR LOWER(e.details) LIKE ? OR LOWER(e.device) LIKE ?)")
                params += [like] * 4
            sql += " ORDER BY e.occurred_at DESC, e.event_id DESC LIMIT ?"
            rows = [dict(r) for r in self.conn.execute(sql, params + [limit])]
            for r in rows:
                r["label"] = EVENT_LABELS.get(r["event_type"], r["event_type"])
            return rows

    def alerts(self, actor: Dict[str, Any], status: Optional[str] = None, limit: int = 1000) -> List[Dict[str, Any]]:
        with self._lock:
            self._require_admin(actor)
            sql = "SELECT * FROM security_alerts"
            params: List[Any] = []
            if status:
                sql += " WHERE status = ?"
                params.append(status)
            sql += (" ORDER BY CASE status WHEN 'Open' THEN 0 ELSE 1 END, "
                    "CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, created_at DESC LIMIT ?")
            return [dict(r) for r in self.conn.execute(sql, params + [limit])]

    def acknowledge_alerts(self, actor: Dict[str, Any], alert_ids: Optional[List[int]] = None) -> int:
        """Mark alerts as reviewed; ``None`` acknowledges every open alert."""
        with self._lock:
            admin = self._require_admin(actor)
            sql = "UPDATE security_alerts SET status = 'Acknowledged', acknowledged_by = ?, acknowledged_at = ? " \
                  "WHERE status = 'Open'"
            params: List[Any] = [admin["username"], stamp()]
            if alert_ids is not None:
                if not alert_ids:
                    return 0
                sql += f" AND alert_id IN ({','.join('?' * len(alert_ids))})"
                params += [int(a) for a in alert_ids]
            return self.conn.execute(sql, params).rowcount

    def overview(self, actor: Dict[str, Any], days: int = 14) -> Dict[str, Any]:
        """Numbers and series for the Security Center dashboard."""
        with self._lock:
            self._require_admin(actor)
            self.sweep_stale()
            ref = now()
            today = ref.replace(hour=0, minute=0, second=0)
            day_ago = ref - datetime.timedelta(days=1)
            q = self.conn.execute
            active = q("SELECT COUNT(*), COUNT(DISTINCT user_id) FROM login_sessions WHERE ended_at IS NULL").fetchone()
            out: Dict[str, Any] = {
                "active_sessions": active[0],
                "active_users": active[1],
                "sign_ins_today": q("SELECT COUNT(*) FROM security_events WHERE event_type = ? AND occurred_at >= ?",
                                    (SIGN_IN, stamp(today))).fetchone()[0],
                "users_today": q("SELECT COUNT(DISTINCT user_id) FROM security_events WHERE event_type = ? "
                                 "AND occurred_at >= ?", (SIGN_IN, stamp(today))).fetchone()[0],
                "failed_24h": q("SELECT COUNT(*) FROM security_events WHERE event_type IN (?, ?) AND occurred_at >= ?",
                                (SIGN_IN_FAILED, TWO_STEP_FAILED, stamp(day_ago))).fetchone()[0],
                "locked_now": q("SELECT COUNT(*) FROM users WHERE locked_until IS NOT NULL AND locked_until > ?",
                                (ref.isoformat(),)).fetchone()[0],
                "open_alerts": q("SELECT COUNT(*) FROM security_alerts WHERE status = 'Open'").fetchone()[0],
                "critical_alerts": q("SELECT COUNT(*) FROM security_alerts WHERE status = 'Open' AND severity = 'critical'"
                                     ).fetchone()[0],
            }
            users = q("SELECT COUNT(*), SUM(totp_enabled) FROM users WHERE is_active = 1 AND password_hash IS NOT NULL"
                      ).fetchone()
            out["accounts"] = users[0] or 0
            out["two_step_users"] = users[1] or 0
            admins = q("SELECT COUNT(*), SUM(totp_enabled) FROM users WHERE is_active = 1 AND role = ?",
                       (ADMIN_ROLE,)).fetchone()
            out["admins"], out["admins_two_step"] = admins[0] or 0, admins[1] or 0
            avg = q("SELECT AVG((julianday(ended_at) - julianday(started_at)) * 1440) FROM login_sessions "
                    "WHERE ended_at IS NOT NULL AND started_at >= ?",
                    (stamp(ref - datetime.timedelta(days=days)),)).fetchone()[0]
            out["avg_session_minutes"] = round(avg or 0)
            series = []
            for i in range(days - 1, -1, -1):
                d0 = today - datetime.timedelta(days=i)
                d1 = d0 + datetime.timedelta(days=1)
                counts = dict(q(
                    "SELECT CASE WHEN event_type = ? THEN 'ok' ELSE 'bad' END AS k, COUNT(*) FROM security_events "
                    "WHERE event_type IN (?, ?, ?) AND occurred_at >= ? AND occurred_at < ? GROUP BY k",
                    (SIGN_IN, SIGN_IN, SIGN_IN_FAILED, TWO_STEP_FAILED, stamp(d0), stamp(d1))).fetchall())
                series.append((d0.date(), counts.get("ok", 0), counts.get("bad", 0)))
            out["daily"] = series
            hours = [0] * 24
            for r in q("SELECT CAST(strftime('%H', occurred_at) AS INTEGER) AS h, COUNT(*) AS n FROM security_events "
                       "WHERE event_type = ? AND occurred_at >= ? GROUP BY h",
                       (SIGN_IN, stamp(ref - datetime.timedelta(days=days)))):
                if r["h"] is not None:
                    hours[r["h"]] = r["n"]
            out["by_hour"] = hours
            out["end_reasons"] = [(r[0], r[1]) for r in q(
                "SELECT end_reason, COUNT(*) FROM login_sessions WHERE ended_at IS NOT NULL AND started_at >= ? "
                "GROUP BY end_reason ORDER BY COUNT(*) DESC", (stamp(ref - datetime.timedelta(days=days)),))]
            out["top_failed"] = [(r[0], r[1]) for r in q(
                "SELECT username, COUNT(*) FROM security_events WHERE event_type IN (?, ?) AND occurred_at >= ? "
                "GROUP BY username ORDER BY COUNT(*) DESC LIMIT 5",
                (SIGN_IN_FAILED, TWO_STEP_FAILED, stamp(day_ago)))]
            return out

    # ------------------------------------------------------------ self-service
    def my_activity(self, user_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            row = self.conn.execute("SELECT username FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if row is None:
                return []
            rows = [dict(r) for r in self.conn.execute(
                "SELECT * FROM security_events WHERE user_id = ? OR (user_id IS NULL AND username = ?) "
                "ORDER BY occurred_at DESC, event_id DESC LIMIT ?", (user_id, row["username"], limit))]
            for r in rows:
                r["label"] = EVENT_LABELS.get(r["event_type"], r["event_type"])
            return rows

    def my_sessions(self, user_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            self.sweep_stale()
            return self._session_rows("s.user_id = ? AND s.ended_at IS NULL", [user_id], 50)
