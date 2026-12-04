"""Sample sign-in history for the demo campus.

Gives the sample accounts about a month of realistic sign-ins and sign-outs
(students in the evening, staff in office hours, lab PCs and laptops), the
odd mistyped password, and a few security incidents for the Security Center
to show: a password-guessing attack that locked an account, someone trying
usernames like ``admin`` and ``root`` at night, an administrator signing in
after midnight and a sign-in from a new device.

Only sample accounts are touched (accounts that have never changed their
password in the app), and the history always ends before "now".
"""

import datetime
import random
from typing import Any, Dict, List, Optional, Tuple

from . import sessions as sec
from .academics import TEACHING_DAYS

DAYS = 30
LAB_PCS = ["LAB-A101", "LAB-A102", "LAB-B201", "AI-C110", "SR-D301"]
LAPTOPS = [("LAPTOP-{tag}", "Windows 11"), ("MacBook-Air-{tag}", "macOS"), ("DESKTOP-{tag}", "Windows 11"),
           ("ubuntu-{tag}", "Linux"), ("MacBook-Pro-{tag}", "macOS")]
UNKNOWN_NAMES = ["admin", "root", "test", "administrator", "guest", "user", "support", "it"]


def _device(name: str, os_name: str) -> str:
    return f"{name} · {os_name}"


def _devices_for(rng: random.Random, role: str, username: str) -> List[str]:
    tag = "".join(rng.choice("0123456789ABCDEF") for _ in range(4))
    laptop_name, laptop_os = rng.choice(LAPTOPS)
    laptop = _device(laptop_name.format(tag=tag), laptop_os)
    if role == "Student":
        lab = _device(f"{rng.choice(LAB_PCS)}-PC{rng.randint(1, 24):02d}", "Windows 11")
        return [laptop, lab] if rng.random() < 0.7 else [laptop]
    if role == "Administrator":
        return [_device(f"CCSIT-ADMIN-{rng.randint(1, 4):02d}", "Windows 11"), laptop]
    return [_device(f"CCSIT-OFF-{rng.randint(101, 340)}", "Windows 11"), laptop]


def _start_time(rng: random.Random, role: str, day: datetime.date) -> datetime.datetime:
    if role == "Student":
        hour = rng.choice([8, 9, 10, 11, 12, 13, 14, 15, 16, 19, 20, 20, 21, 21, 22])
    elif role == "Administrator":
        hour = rng.choice([7, 8, 8, 9, 10, 11, 13, 14, 15, 16])
    else:
        hour = rng.choice([7, 8, 9, 9, 10, 11, 12, 13, 14, 15, 16])
    return datetime.datetime.combine(day, datetime.time(hour, rng.randint(0, 59), rng.randint(0, 59)))


def _length(rng: random.Random) -> datetime.timedelta:
    r = rng.random()
    if r < 0.4:
        minutes = rng.randint(3, 25)
    elif r < 0.85:
        minutes = rng.randint(25, 90)
    else:
        minutes = rng.randint(90, 240)
    return datetime.timedelta(minutes=minutes, seconds=rng.randint(0, 59))


def has_sign_in_history(db) -> bool:
    with db._lock:
        return db.conn.execute("SELECT 1 FROM login_sessions LIMIT 1").fetchone() is not None


def seed_sign_in_history(db, seed: int = 305, ref: Optional[datetime.datetime] = None) -> Dict[str, int]:
    """Generate the sample history. Does nothing if any session already exists."""
    if has_sign_in_history(db):
        return {}
    rng = random.Random(seed)
    ref = (ref or sec.now()) - datetime.timedelta(minutes=20)
    first_day = (ref - datetime.timedelta(days=DAYS)).date()
    conn = db.conn
    with db._lock:
        users = [dict(r) for r in conn.execute(
            "SELECT user_id, username, role FROM users WHERE is_active = 1 AND password_hash IS NOT NULL "
            "AND password_changed_at IS NULL ORDER BY user_id")]
    if not users:
        return {}
    idle = sec.SecurityService(db).policy()["idle_timeout_minutes"] or 15
    sessions: List[Tuple[Any, ...]] = []
    events: List[Tuple[Any, ...]] = []
    alerts: List[Tuple[Any, ...]] = []
    devices: Dict[int, List[str]] = {}
    last_seen: Dict[int, datetime.datetime] = {}

    def event(when: datetime.datetime, u: Optional[Dict[str, Any]], kind: str, severity: str, device: str,
              details: str, username: str = "") -> None:
        events.append((sec.stamp(when), u["user_id"] if u else None, u["username"] if u else username, kind,
                       severity, device, details))

    for u in users:
        devices[u["user_id"]] = _devices_for(rng, u["role"], u["username"])
        p_day = {"Student": 0.42, "Faculty": 0.7, "Administrator": 0.9}.get(u["role"], 0.5)
        day = first_day
        busy_until = datetime.datetime.min
        while day <= ref.date():
            chance = p_day if day.weekday() in TEACHING_DAYS else p_day * 0.15
            for _ in range(2 if rng.random() < 0.15 else 1):
                if rng.random() > chance:
                    continue
                start = _start_time(rng, u["role"], day)
                if start <= busy_until or start >= ref:
                    continue
                device = devices[u["user_id"]][0 if rng.random() < 0.7 else -1]
                if rng.random() < 0.07:  # a mistyped password first
                    for k in range(1 + (rng.random() < 0.25)):
                        event(start - datetime.timedelta(seconds=40 * (k + 1)), u, sec.SIGN_IN_FAILED, "warning",
                              device, "Wrong password")
                active = _length(rng)
                r = rng.random()
                if r < 0.62:
                    kind, end = sec.SIGN_OUT, start + active
                elif r < 0.87:
                    kind, end = sec.TIMED_OUT, start + active + datetime.timedelta(minutes=idle)
                elif r < 0.97:
                    kind, end = sec.APP_CLOSED, start + active
                else:
                    kind, end = sec.CONNECTION_LOST, start + active
                if end >= ref:
                    kind, end = sec.SIGN_OUT, min(end, ref - datetime.timedelta(minutes=1))
                sessions.append((u["user_id"], sec.stamp(start), sec.stamp(end), sec.stamp(end),
                                 sec.END_REASONS[kind], device))
                event(start, u, sec.SIGN_IN, "info", device, "Password")
                event(end, u, kind, "info", device, f"Session lasted {sec.format_duration((end - start).total_seconds())}")
                busy_until = end
                last_seen[u["user_id"]] = start
            day += datetime.timedelta(days=1)

    # --- incidents -----------------------------------------------------------
    students = [u for u in users if u["role"] == "Student"]
    admins = [u for u in users if u["role"] == "Administrator"]
    with db._lock:
        real_admin = conn.execute("SELECT username FROM users WHERE role = 'Administrator' AND is_active = 1 "
                                  "ORDER BY user_id LIMIT 1").fetchone()
    reviewer = real_admin["username"] if real_admin else "admin"
    victims = rng.sample(students, min(3, len(students)))

    def alert(when: datetime.datetime, kind: str, severity: str, message: str, u: Optional[Dict[str, Any]],
              reviewed: bool) -> None:
        alerts.append((sec.stamp(when), u["user_id"] if u else None, u["username"] if u else "", kind, severity,
                       message, "Acknowledged" if reviewed else "Open", reviewer if reviewed else None,
                       sec.stamp(when + datetime.timedelta(hours=2)) if reviewed else None))

    # 1. Password guessing that locked a student's account (a week ago, reviewed) and one yesterday (open).
    for (days_ago, reviewed), victim in zip(((8, True), (1, False)), victims):
        t = datetime.datetime.combine(ref.date() - datetime.timedelta(days=days_ago), datetime.time(23, 41, 5))
        attacker = _device(f"DESKTOP-{rng.randint(1000, 9999)}", "Windows 10")
        for k in range(5):
            event(t + datetime.timedelta(seconds=17 * k), victim, sec.SIGN_IN_FAILED, "warning", attacker,
                  "Wrong password")
        lock_at = t + datetime.timedelta(seconds=17 * 4 + 1)
        event(lock_at, victim, sec.ACCOUNT_LOCKED, "critical", attacker, "Locked for 5 min after repeated failures")
        alert(t + datetime.timedelta(seconds=34), "PASSWORD_GUESSING", "warning",
              f"3 failed sign-in attempts for '{victim['username']}' in the last 10 minutes.", victim, reviewed)
        alert(lock_at, "ACCOUNT_LOCKED", "critical",
              f"'{victim['username']}' was locked after 5 failed attempts in a row.", victim, reviewed)

    # 2. Username guessing at night (3 days ago, open).
    t = datetime.datetime.combine(ref.date() - datetime.timedelta(days=3), datetime.time(2, 13, 40))
    bot = _device("kali", "Linux")
    for k, name in enumerate(UNKNOWN_NAMES[:6]):
        event(t + datetime.timedelta(seconds=9 * k), None, sec.SIGN_IN_FAILED, "warning", bot, "Unknown username",
              username=name)
    alert(t + datetime.timedelta(seconds=45), "USERNAME_GUESSING", "warning",
          "6 sign-in attempts with usernames that don't exist in 10 minutes (someone may be guessing usernames).",
          None, False)

    # 3. An administrator signing in after midnight (5 days ago, reviewed) from a new laptop (open, 2 days ago).
    if admins:
        a = admins[-1]
        t = datetime.datetime.combine(ref.date() - datetime.timedelta(days=5), datetime.time(1, 37, 12))
        dev = devices[a["user_id"]][-1]
        end = t + datetime.timedelta(minutes=22)
        sessions.append((a["user_id"], sec.stamp(t), sec.stamp(end), sec.stamp(end), "Signed out", dev))
        event(t, a, sec.SIGN_IN, "info", dev, "Password")
        event(end, a, sec.SIGN_OUT, "info", dev, "Session lasted 22 min")
        alert(t, "OFF_HOURS_ADMIN", "warning",
              f"Administrator '{a['username']}' signed in at {t:%H:%M}, outside normal hours.", a, True)
    if len(victims) == 3:
        s = victims[2]
        t = datetime.datetime.combine(ref.date() - datetime.timedelta(days=2), datetime.time(20, 5, 9))
        if t < ref:
            dev = _device(f"iPad-{rng.randint(10, 99)}", "iPadOS")
            end = t + datetime.timedelta(minutes=34)
            for k in range(3):
                event(t - datetime.timedelta(minutes=3, seconds=-20 * k), s, sec.SIGN_IN_FAILED, "warning", dev,
                      "Wrong password")
            sessions.append((s["user_id"], sec.stamp(t), sec.stamp(end), sec.stamp(end), "Signed out", dev))
            event(t, s, sec.SIGN_IN, "info", dev, "Password")
            event(end, s, sec.SIGN_OUT, "info", dev, "Session lasted 34 min")
            alert(t, "NEW_DEVICE", "info", f"'{s['username']}' signed in from a new device: {dev}.", s, False)
            alert(t, "SIGN_IN_AFTER_FAILURES", "warning",
                  f"'{s['username']}' signed in after 3 failed attempts. Check that it was really them.", s, False)
            last_seen[s["user_id"]] = max(last_seen.get(s["user_id"], t), t)

    with db._lock:
        conn.execute("BEGIN")
        try:
            for i, (uid, start, end, seen, reason, dev) in enumerate(sessions):
                conn.execute(
                    "INSERT INTO login_sessions (token, user_id, started_at, last_seen, ended_at, end_reason, device) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", (f"sample-{seed}-{i}", uid, start, seen, end, reason, dev))
            conn.executemany(
                "INSERT INTO security_events (occurred_at, user_id, username, event_type, severity, device, details) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", sorted(events))
            conn.executemany(
                "INSERT INTO security_alerts (created_at, user_id, username, alert_type, severity, message, status, "
                "acknowledged_by, acknowledged_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", sorted(alerts, key=lambda a: a[0]))
            for uid, when in last_seen.items():
                conn.execute("UPDATE users SET last_login = ? WHERE user_id = ?", (sec.stamp(when), uid))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return {"sessions": len(sessions), "events": len(events), "alerts": len(alerts)}
