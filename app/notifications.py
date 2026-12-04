"""In-app notifications, e-mail delivery and per-user preferences.

Every part of the system can tell a user something with one call::

    notes = NotificationService(db)
    notes.notify(user_id, "Booking confirmed", "LAB-A101 on 2026-12-06, 10:00 - 12:00",
                 link="/bookings", category="booking")

The message appears under the bell in the web app and, when the user has
added an e-mail address and turned e-mail on, is also sent by e-mail.
E-mail uses SMTP settings from the environment (nothing is sent when
``SURO_SMTP_HOST`` is unset; messages are then kept in :attr:`Mailer.outbox`):

    SURO_SMTP_HOST, SURO_SMTP_PORT (587), SURO_SMTP_USER, SURO_SMTP_PASSWORD,
    SURO_SMTP_FROM, SURO_SMTP_SSL=1 (port 465) or SURO_SMTP_STARTTLS=0
"""

from __future__ import annotations

import datetime
import logging
import os
import re
import smtplib
import threading
from email.message import EmailMessage
from typing import Any, Dict, Iterable, List, Optional

log = logging.getLogger(__name__)

CATEGORIES = ("general", "booking", "course", "account", "security", "system")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LANGUAGES = ("en", "ar")

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications (
    notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'general',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    read_at TEXT,
    emailed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, read_at);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    email TEXT NOT NULL DEFAULT '',
    email_notifications INTEGER NOT NULL DEFAULT 0,
    language TEXT NOT NULL DEFAULT 'en'
);
"""


def _stamp() -> str:
    return datetime.datetime.now().replace(microsecond=0).isoformat(sep=" ")


class Mailer:
    """Sends e-mail through SMTP in a background thread; keeps a copy of each message in ``outbox``."""

    def __init__(self, host: Optional[str] = None, port: Optional[int] = None, user: Optional[str] = None,
                 password: Optional[str] = None, sender: Optional[str] = None, use_ssl: Optional[bool] = None,
                 starttls: Optional[bool] = None, background: bool = True):
        env = os.environ.get
        self.host = host if host is not None else env("SURO_SMTP_HOST", "")
        self.use_ssl = use_ssl if use_ssl is not None else env("SURO_SMTP_SSL", "0") == "1"
        self.port = int(port or env("SURO_SMTP_PORT", "465" if self.use_ssl else "587"))
        self.user = user if user is not None else env("SURO_SMTP_USER", "")
        self.password = password if password is not None else env("SURO_SMTP_PASSWORD", "")
        self.sender = sender or env("SURO_SMTP_FROM", "") or self.user or "no-reply@university.local"
        self.starttls = starttls if starttls is not None else env("SURO_SMTP_STARTTLS", "1") != "0"
        self.background = background
        self.outbox: List[Dict[str, str]] = []

    @property
    def configured(self) -> bool:
        return bool(self.host)

    def send(self, to: str, subject: str, text: str) -> bool:
        """Queue one message. Returns True when it will go out through SMTP."""
        self.outbox.append({"to": to, "subject": subject, "text": text})
        del self.outbox[:-200]
        if not self.configured:
            return False
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
        msg.set_content(text)
        if self.background:
            threading.Thread(target=self._deliver, args=(msg,), daemon=True).start()
        else:
            self._deliver(msg)
        return True

    def _deliver(self, msg: EmailMessage) -> None:
        try:
            cls = smtplib.SMTP_SSL if self.use_ssl else smtplib.SMTP
            with cls(self.host, self.port, timeout=20) as smtp:
                if self.starttls and not self.use_ssl:
                    smtp.starttls()
                if self.user:
                    smtp.login(self.user, self.password)
                smtp.send_message(msg)
        except Exception as exc:  # noqa: BLE001 - e-mail must never break the app
            log.warning("E-mail to %s failed: %s", msg["To"], exc)


class NotificationService:
    """Notifications and user preferences stored next to the rest of the data."""

    def __init__(self, db, mailer: Optional[Mailer] = None, app_url: str = ""):
        self.db = db
        self.conn = db.conn
        self._lock = db._lock
        self.mailer = mailer or Mailer()
        self.app_url = (app_url or os.environ.get("SURO_PUBLIC_URL", "")).rstrip("/")
        with self._lock:
            self.conn.executescript(SCHEMA)

    # ------------------------------------------------------------ preferences
    def preferences(self, user_id: int) -> Dict[str, Any]:
        with self._lock:
            row = self.conn.execute("SELECT * FROM user_preferences WHERE user_id = ?", (int(user_id),)).fetchone()
        if row is None:
            return {"user_id": int(user_id), "email": "", "email_notifications": False, "language": "en"}
        d = dict(row)
        d["email_notifications"] = bool(d["email_notifications"])
        return d

    def set_preferences(self, user_id: int, email: Optional[str] = None, email_notifications: Optional[bool] = None,
                        language: Optional[str] = None) -> Dict[str, Any]:
        current = self.preferences(user_id)
        email = current["email"] if email is None else email.strip()
        if email and not EMAIL_RE.match(email):
            raise ValueError("Enter a valid e-mail address, like name@example.com.")
        enabled = current["email_notifications"] if email_notifications is None else bool(email_notifications)
        language = current["language"] if language is None else language
        if language not in LANGUAGES:
            language = "en"
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO user_preferences (user_id, email, email_notifications, language) "
                "VALUES (?, ?, ?, ?)", (int(user_id), email, int(enabled and bool(email)), language))
        return self.preferences(user_id)

    # ----------------------------------------------------------------- notify
    def notify(self, user_id: int, title: str, body: str = "", link: str = "", category: str = "general",
               email: bool = True) -> int:
        """Store a notification for one user (and e-mail it if they asked for e-mail)."""
        if category not in CATEGORIES:
            category = "general"
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO notifications (user_id, created_at, category, title, body, link) VALUES (?, ?, ?, ?, ?, ?)",
                (int(user_id), _stamp(), category, title[:200], body[:2000], link[:300]))
            nid = cur.lastrowid
            prefs = self.preferences(user_id)
            if email and prefs["email_notifications"] and prefs["email"]:
                text = body + (f"\n\nOpen: {self.app_url}{link}" if self.app_url and link else "")
                text += "\n\n-- Smart University (you can turn these e-mails off in your account settings)"
                if self.mailer.send(prefs["email"], title, text):
                    self.conn.execute("UPDATE notifications SET emailed = 1 WHERE notification_id = ?", (nid,))
        return int(nid or 0)

    def notify_many(self, user_ids: Iterable[int], title: str, body: str = "", link: str = "",
                    category: str = "general", email: bool = True) -> int:
        count = 0
        for uid in dict.fromkeys(int(u) for u in user_ids):
            self.notify(uid, title, body, link, category, email)
            count += 1
        return count

    def notify_role(self, role: str, title: str, body: str = "", link: str = "", category: str = "general",
                    email: bool = True, exclude: Optional[int] = None) -> int:
        with self._lock:
            ids = [r["user_id"] for r in self.conn.execute(
                "SELECT user_id FROM users WHERE role = ? AND is_active = 1", (role,))]
        return self.notify_many([i for i in ids if i != exclude], title, body, link, category, email)

    # ------------------------------------------------------------------ inbox
    def unread_count(self, user_id: int) -> int:
        with self._lock:
            return int(self.conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL", (int(user_id),)
            ).fetchone()[0])

    def list(self, user_id: int, limit: int = 50, unread_only: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM notifications WHERE user_id = ?"
        if unread_only:
            sql += " AND read_at IS NULL"
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                sql + " ORDER BY created_at DESC, notification_id DESC LIMIT ?", (int(user_id), int(limit)))]

    def mark_read(self, user_id: int, ids: Optional[Iterable[int]] = None) -> int:
        params: List[Any] = [_stamp(), int(user_id)]
        sql = "UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL"
        if ids is not None:
            ids = [int(i) for i in ids]
            if not ids:
                return 0
            sql += f" AND notification_id IN ({','.join('?' * len(ids))})"
            params += ids
        with self._lock:
            return self.conn.execute(sql, params).rowcount

    def delete_old(self, days: int = 180) -> int:
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=days)).isoformat(sep=" ")
        with self._lock:
            return self.conn.execute("DELETE FROM notifications WHERE created_at < ? AND read_at IS NOT NULL",
                                     (cutoff,)).rowcount

    # ------------------------------------------------------- security alerts
    def sync_security_alerts(self) -> int:
        """Tell every administrator about Security Center alerts raised since the last sync."""
        with self._lock:
            row = self.conn.execute("SELECT value FROM security_settings WHERE key = 'notified_alert_id'").fetchone()
            last = int(row["value"]) if row else None
            top = self.conn.execute("SELECT COALESCE(MAX(alert_id), 0) FROM security_alerts").fetchone()[0]
            if last is None:
                # first run: don't flood admins with the alert history
                self.conn.execute("INSERT OR REPLACE INTO security_settings (key, value) VALUES ('notified_alert_id', ?)",
                                  (str(top),))
                return 0
            alerts = self.conn.execute(
                "SELECT * FROM security_alerts WHERE alert_id > ? AND status = 'Open' ORDER BY alert_id",
                (last,)).fetchall()
            for a in alerts:
                self.notify_role("Administrator", f"Security alert ({a['severity']})", a["message"],
                                 "/security/alerts", "security", email=a["severity"] != "info")
            if top != last:
                self.conn.execute("INSERT OR REPLACE INTO security_settings (key, value) VALUES ('notified_alert_id', ?)",
                                  (str(top),))
            return len(alerts)
