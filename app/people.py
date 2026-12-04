"""Self sign-up, role promotions that need consent, and faculty profiles.

Roles stay the three the rest of the app already knows (``Student``,
``Faculty``, ``Administrator``). ``Faculty`` is the Dr./teacher role: other
modules should use :data:`TEACHER_ROLE` rather than the string.

Schema added here (all created on start-up, existing databases are upgraded):

* ``users`` gains ``email``, ``university_id``, ``title``, ``department``,
  ``office``, ``phone`` and ``signup_status`` columns. Email and university ID
  are unique (case-insensitive for email) when set, which is what makes
  "one account per person" hold.
* ``role_offers``: a promotion an administrator offered. It only takes effect
  when the person accepts it with their password. At most one pending offer
  per person.
* ``course_instructors`` (who teaches which section) and ``office_hours`` are
  created here too and used by :mod:`app.teaching`.

Sign-up rules:

* Anyone can create a Student account if the administrator has self sign-up
  turned on (default: on). It works immediately.
* A Faculty (Dr./teacher) sign-up waits for an administrator to approve it.
* One account per person: university ID, university email and username must
  all be unused. Email must be on an allowed domain (default ``iau.edu.sa``).
"""

import datetime
import re
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from . import security
from . import sessions as sec
from .accounts import ADMIN_ROLE, ROLE_RANK, ROLES, TEACHER_ROLE, AccountService, AdminPermissionError, AuthError, ValidationError, _public_user

STUDENT_ROLE = "Student"
ROLE_LABELS = {STUDENT_ROLE: "Student", TEACHER_ROLE: "Faculty (Dr./Teacher)", ADMIN_ROLE: "Administrator"}
SIGNUP_TYPES = (STUDENT_ROLE, TEACHER_ROLE)
TITLES = ("Dr.", "Prof.", "Assoc. Prof.", "Asst. Prof.", "Eng.", "Mr.", "Ms.")

# users.signup_status: NULL (created by an admin), 'approved', 'pending' (faculty waiting for approval).
PENDING, APPROVED = "pending", "approved"
OFFER_STATUSES = ("Pending", "Accepted", "Declined", "Withdrawn", "Expired")
OFFER_DAYS = 14

SETTINGS_DEFAULTS = {"signup_enabled": "1", "signup_domains": "iau.edu.sa", "signup_faculty": "1"}

# Security event types written by this module.
ACCOUNT_CREATED = "ACCOUNT_CREATED"
ROLE_OFFERED = "ROLE_OFFERED"
ROLE_ACCEPTED = "ROLE_ACCEPTED"
ROLE_DECLINED = "ROLE_DECLINED"
sec.EVENT_LABELS.update({
    ACCOUNT_CREATED: "Account created (sign-up)",
    ROLE_OFFERED: "Promotion offered",
    ROLE_ACCEPTED: "Promotion accepted",
    ROLE_DECLINED: "Promotion declined",
})

_EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@([a-z0-9-]+\.)+[a-z]{2,}$")
_UNI_ID_RE = re.compile(r"^\d{4,10}$")
_PHONE_RE = re.compile(r"^[+0-9 ()-]{7,20}$")
_STUDENT_USERNAME = re.compile(r"^s(\d{7,10})$")

USER_COLUMNS = [
    ("email", "TEXT"),
    ("university_id", "TEXT"),
    ("title", "TEXT NOT NULL DEFAULT ''"),
    ("department", "TEXT NOT NULL DEFAULT ''"),
    ("office", "TEXT NOT NULL DEFAULT ''"),
    ("phone", "TEXT NOT NULL DEFAULT ''"),
    ("signup_status", "TEXT"),
    ("created_at", "TEXT"),
]

SCHEMA = """
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_email ON users(email) WHERE email IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_university_id ON users(university_id) WHERE university_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS role_offers (
    offer_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    from_role TEXT NOT NULL,
    to_role TEXT NOT NULL CHECK(to_role IN ('Student', 'Faculty', 'Administrator')),
    message TEXT NOT NULL DEFAULT '',
    offered_by INTEGER,
    offered_by_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'Pending'
        CHECK(status IN ('Pending', 'Accepted', 'Declined', 'Withdrawn', 'Expired')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    responded_at TEXT,
    response_note TEXT NOT NULL DEFAULT ''
);
-- at most one open offer per person
CREATE UNIQUE INDEX IF NOT EXISTS ux_role_offers_pending ON role_offers(user_id) WHERE status = 'Pending';

-- Who teaches which section (the authoritative link; courses.instructor stays the display text).
CREATE TABLE IF NOT EXISTS course_instructors (
    course_id INTEGER NOT NULL REFERENCES courses(course_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    PRIMARY KEY (course_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_course_instructors_user ON course_instructors(user_id);

CREATE TABLE IF NOT EXISTS office_hours (
    office_hour_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'In person' CHECK(mode IN ('In person', 'Online', 'In person or online')),
    note TEXT NOT NULL DEFAULT '',
    CHECK (start_time < end_time)
);
"""

MYSQL_SCHEMA = """
-- Added by app/people.py: sign-up identity, faculty profile, promotions, teaching.
ALTER TABLE users
    ADD COLUMN email VARCHAR(190) NULL UNIQUE,
    ADD COLUMN university_id VARCHAR(16) NULL UNIQUE,
    ADD COLUMN title VARCHAR(20) NOT NULL DEFAULT '',
    ADD COLUMN department VARCHAR(120) NOT NULL DEFAULT '',
    ADD COLUMN office VARCHAR(120) NOT NULL DEFAULT '',
    ADD COLUMN phone VARCHAR(20) NOT NULL DEFAULT '',
    ADD COLUMN signup_status ENUM('pending', 'approved') NULL,
    ADD COLUMN created_at DATETIME NULL;

CREATE TABLE IF NOT EXISTS role_offers (
    offer_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    from_role ENUM('Student', 'Faculty', 'Administrator') NOT NULL,
    to_role ENUM('Student', 'Faculty', 'Administrator') NOT NULL,
    message VARCHAR(255) NOT NULL DEFAULT '',
    offered_by INT NULL,
    offered_by_name VARCHAR(160) NOT NULL DEFAULT '',
    status ENUM('Pending', 'Accepted', 'Declined', 'Withdrawn', 'Expired') NOT NULL DEFAULT 'Pending',
    created_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    responded_at DATETIME NULL,
    response_note VARCHAR(255) NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS course_instructors (
    course_id INT NOT NULL,
    user_id INT NOT NULL,
    PRIMARY KEY (course_id, user_id),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS office_hours (
    office_hour_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    weekday TINYINT NOT NULL,
    start_time CHAR(5) NOT NULL,
    end_time CHAR(5) NOT NULL,
    location VARCHAR(120) NOT NULL DEFAULT '',
    mode ENUM('In person', 'Online', 'In person or online') NOT NULL DEFAULT 'In person',
    note VARCHAR(255) NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;
"""


def _now() -> datetime.datetime:
    return datetime.datetime.now().replace(microsecond=0)


def _stamp(at: Optional[datetime.datetime] = None) -> str:
    return (at or _now()).isoformat(sep=" ")


def ensure_schema(db) -> None:
    """Add the columns, indexes and tables above. Safe to run on every start."""
    with db._lock:
        conn = db.conn
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
        for name, decl in USER_COLUMNS:
            if name not in existing:
                conn.execute(f"ALTER TABLE users ADD COLUMN {name} {decl}")
        conn.executescript(SCHEMA)
        # Sample students are named s<ID>: give them their university ID and email,
        # so they can't sign up a second time with the same ID.
        for row in conn.execute("SELECT user_id, username FROM users WHERE university_id IS NULL "
                                "AND username GLOB 's[0-9]*'").fetchall():
            m = _STUDENT_USERNAME.match(row["username"])
            if m:
                conn.execute("UPDATE OR IGNORE users SET university_id = ?, email = COALESCE(email, ?) WHERE user_id = ?",
                             (m.group(1), f"{m.group(1)}@iau.edu.sa", row["user_id"]))


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role, role)


def is_promotion(old_role: str, new_role: str) -> bool:
    return ROLE_RANK.get(new_role, 0) > ROLE_RANK.get(old_role, 0)


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def display_name(user: Dict[str, Any]) -> str:
    """'Dr. Lama Alghamdi': the title in front unless the name already has it."""
    name = (user.get("full_name") or "").strip()
    title = (user.get("title") or "").strip()
    if title and not name.lower().startswith(title.lower()):
        return f"{title} {name}"
    return name


def profile_of(row: sqlite3.Row) -> Dict[str, Any]:
    """Public user dict plus the profile columns added here."""
    user = _public_user(row)
    keys = row.keys()
    for key in ("email", "university_id", "title", "department", "office", "phone", "signup_status", "created_at"):
        user[key] = row[key] if key in keys else None
    user["display_name"] = display_name(user)
    user["role_label"] = role_label(user["role"])
    return user


class PeopleService:
    """Sign-up, sign-up approval, promotion offers and profile editing."""

    def __init__(self, accounts: AccountService):
        self.accounts = accounts
        self.db = accounts.db
        self.conn = accounts.conn
        self._lock = accounts._lock
        ensure_schema(self.db)

    # ------------------------------------------------------------- settings
    def settings(self) -> Dict[str, Any]:
        with self._lock:
            stored = {r["key"]: r["value"] for r in self.conn.execute(
                "SELECT key, value FROM security_settings WHERE key IN (?, ?, ?)", tuple(SETTINGS_DEFAULTS))}
        values = {k: stored.get(k, v) for k, v in SETTINGS_DEFAULTS.items()}
        return {
            "signup_enabled": values["signup_enabled"] == "1",
            "signup_faculty": values["signup_faculty"] == "1",
            "signup_domains": [d.strip().lower().lstrip("@") for d in values["signup_domains"].split(",") if d.strip()],
        }

    def update_settings(self, actor: Dict[str, Any], signup_enabled: bool, signup_faculty: bool,
                        signup_domains: str) -> Dict[str, Any]:
        with self._lock:
            admin = self.accounts._require_admin(actor)
            domains = [d.strip().lower().lstrip("@") for d in (signup_domains or "").split(",") if d.strip()]
            for d in domains:
                if not re.match(r"^([a-z0-9-]+\.)+[a-z]{2,}$", d):
                    raise ValidationError(f"'{d}' is not a valid email domain (for example iau.edu.sa).")
            new = {"signup_enabled": "1" if signup_enabled else "0", "signup_faculty": "1" if signup_faculty else "0",
                   "signup_domains": ", ".join(domains)}
            for key, value in new.items():
                self.conn.execute("INSERT INTO security_settings (key, value) VALUES (?, ?) "
                                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
            self.accounts._audit("SIGNUP_SETTINGS", admin["user_id"],
                                 f"Sign-up {'on' if signup_enabled else 'off'}, faculty sign-up "
                                 f"{'on' if signup_faculty else 'off'}, domains: {new['signup_domains'] or 'any'}")
        return self.settings()

    def signup_open(self) -> bool:
        return self.settings()["signup_enabled"] and not self.accounts.needs_setup()

    # -------------------------------------------------------------- sign-up
    def _check_identity(self, email: str, university_id: str, exclude_user_id: Optional[int] = None) -> None:
        """One account per person: email and university ID must be unused."""
        params: List[Any] = [email]
        extra = ""
        if exclude_user_id is not None:
            extra = " AND user_id != ?"
            params.append(exclude_user_id)
        if email and self.conn.execute(f"SELECT 1 FROM users WHERE email = ?{extra}", params).fetchone():
            raise ValidationError("An account already exists for this email. Each person can have only one account: "
                                  "sign in instead, or ask an administrator to reset your password.")
        params[0] = university_id
        if university_id and self.conn.execute(f"SELECT 1 FROM users WHERE university_id = ?{extra}",
                                               params).fetchone():
            raise ValidationError("An account already exists for this university ID. Each person can have only one "
                                  "account: sign in instead, or ask an administrator to reset your password.")

    def _clean_email(self, email: str, enforce_domain: bool) -> str:
        email = normalize_email(email)
        if not _EMAIL_RE.match(email):
            raise ValidationError("Enter a valid email address.")
        domains = self.settings()["signup_domains"]
        if enforce_domain and domains:
            host = email.split("@", 1)[1]
            if not any(host == d or host.endswith("." + d) for d in domains):
                raise ValidationError(f"Use your university email (@{' or @'.join(domains)}).")
        return email

    @staticmethod
    def _clean_university_id(university_id: str) -> str:
        uid = (university_id or "").strip()
        if not _UNI_ID_RE.match(uid):
            raise ValidationError("University ID must be 4 to 10 digits (the number on your university card).")
        return uid

    def sign_up(self, *, full_name: str, username: str, email: str, university_id: str, password: str,
                account_type: str = STUDENT_ROLE, title: str = "", department: str = "") -> Dict[str, Any]:
        """Create your own account. Students can sign in right away; faculty wait for approval."""
        with self._lock:
            settings = self.settings()
            if self.accounts.needs_setup():
                raise ValidationError("The administrator account has to be created first.")
            if not settings["signup_enabled"]:
                raise ValidationError("Creating accounts is turned off. Ask an administrator for an account.")
            if account_type not in SIGNUP_TYPES:
                raise ValidationError("You can sign up as a Student or as Faculty (Dr./Teacher).")
            if account_type == TEACHER_ROLE and not settings["signup_faculty"]:
                raise ValidationError("Faculty sign-up is turned off. Ask an administrator to create your account.")
            username = security.normalize_username(username)
            full_name = " ".join((full_name or "").split())
            if len(full_name.split()) < 2:
                raise ValidationError("Enter your full name (first and family name).")
            email = self._clean_email(email, enforce_domain=True)
            university_id = self._clean_university_id(university_id)
            title = (title or "").strip()
            if account_type == TEACHER_ROLE:
                if title and title not in TITLES:
                    raise ValidationError(f"Title must be one of: {', '.join(TITLES)}.")
                if not (department or "").strip():
                    raise ValidationError("Enter your department.")
            else:
                title, department = "", ""
            self.accounts._validate_new_user(username, full_name, account_type, password)
            if self.conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                raise ValidationError(f"Username '{username}' is already taken. Choose another one.")
            self._check_identity(email, university_id)
            status = PENDING if account_type == TEACHER_ROLE else APPROVED
            try:
                cur = self.conn.execute(
                    "INSERT INTO users (username, full_name, role, password_hash, is_active, must_change_password, "
                    "password_changed_at, email, university_id, title, department, signup_status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)",
                    (username, full_name, account_type, security.hash_password(password),
                     int(status == APPROVED), _stamp(), email, university_id, title, (department or "").strip(),
                     status, _stamp()))
            except sqlite3.IntegrityError:
                # Lost a race with another sign-up for the same person.
                raise ValidationError("An account already exists for this person. Each person can have only one.")
            user_id = cur.lastrowid
            if account_type == STUDENT_ROLE:
                self.conn.execute("INSERT OR IGNORE INTO student_programs (user_id, program) VALUES (?, 'CS')",
                                  (user_id,))
            self.accounts._audit("SELF_SIGNUP", user_id, f"'{username}' created a {account_type} account"
                                 + (" (waiting for approval)" if status == PENDING else ""))
            self.accounts.security.record_event(ACCOUNT_CREATED, username, user_id, "info",
                                                f"{role_label(account_type)} sign-up"
                                                + (", waiting for approval" if status == PENDING else ""))
            if status == PENDING:
                self.accounts.security.raise_alert(
                    "FACULTY_SIGNUP", "info", f"{full_name} ({email}) asked for a faculty account. "
                    "Approve or reject it under Accounts > Sign-up requests.", user_id, username)
            return profile_of(self._row(user_id))

    def pending_signups(self, actor: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self._lock:
            self.accounts._require_admin(actor)
            rows = self.conn.execute("SELECT * FROM users WHERE signup_status = ? ORDER BY created_at",
                                     (PENDING,)).fetchall()
            return [profile_of(r) for r in rows]

    def approve_signup(self, actor: Dict[str, Any], user_id: int) -> Dict[str, Any]:
        with self._lock:
            admin = self.accounts._require_admin(actor)
            row = self._row(user_id)
            if not row or row["signup_status"] != PENDING:
                raise ValidationError("This sign-up request is no longer waiting for approval.")
            self.conn.execute("UPDATE users SET signup_status = ?, is_active = 1 WHERE user_id = ?", (APPROVED, user_id))
            self.accounts._audit("SIGNUP_APPROVED", admin["user_id"],
                                 f"Approved {row['role']} account '{row['username']}'")
            return profile_of(self._row(user_id))

    def reject_signup(self, actor: Dict[str, Any], user_id: int) -> None:
        """Delete a sign-up that was never approved (the person can sign up again)."""
        with self._lock:
            admin = self.accounts._require_admin(actor)
            row = self._row(user_id)
            if not row or row["signup_status"] != PENDING:
                raise ValidationError("This sign-up request is no longer waiting for approval.")
            self.conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
            self.accounts._audit("SIGNUP_REJECTED", admin["user_id"],
                                 f"Rejected {row['role']} sign-up '{row['username']}' ({row['email']})")

    # -------------------------------------------------------------- profiles
    def _row(self, user_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()

    def get_profile(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._row(user_id)
            return profile_of(row) if row else None

    def list_people(self, actor: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Every account with its profile (admins only)."""
        with self._lock:
            self.accounts._require_admin(actor)
            rows = self.conn.execute("SELECT * FROM users ORDER BY is_active DESC, role, full_name").fetchall()
            return [profile_of(r) for r in rows]

    def update_profile(self, actor: Dict[str, Any], user_id: int, **fields: Any) -> Dict[str, Any]:
        """Edit email, university ID, title, department, office or phone.

        People can edit their own title, department, office and phone. Email and
        university ID identify the person, so only an administrator changes them.
        """
        allowed_self = {"title", "department", "office", "phone"}
        allowed_admin = allowed_self | {"email", "university_id"}
        with self._lock:
            me = self.accounts._fetch_user(int((actor or {}).get("user_id", 0)))
            if not me or not me["is_active"]:
                raise AdminPermissionError("Sign in again to edit profiles.")
            is_admin = me["role"] == ADMIN_ROLE
            if not is_admin and me["user_id"] != user_id:
                raise AdminPermissionError("You can only edit your own profile.")
            row = self._row(user_id)
            if not row:
                raise ValidationError(f"User #{user_id} not found.")
            allowed = allowed_admin if is_admin else allowed_self
            bad = set(fields) - allowed
            if bad:
                raise AdminPermissionError(f"You can't change {', '.join(sorted(bad))}.")
            clean: Dict[str, Any] = {}
            for key, value in fields.items():
                value = (value or "").strip() if isinstance(value, str) or value is None else value
                if key == "email":
                    clean[key] = self._clean_email(value, enforce_domain=False) if value else None
                elif key == "university_id":
                    clean[key] = self._clean_university_id(value) if value else None
                elif key == "title":
                    if value and value not in TITLES:
                        raise ValidationError(f"Title must be one of: {', '.join(TITLES)}.")
                    clean[key] = value
                elif key == "phone":
                    if value and not _PHONE_RE.match(value):
                        raise ValidationError("Phone number can only contain digits, spaces, +, - and brackets.")
                    clean[key] = value
                else:
                    if len(value) > 120:
                        raise ValidationError(f"{key.title()} is too long.")
                    clean[key] = value
            self._check_identity(clean.get("email") or "", clean.get("university_id") or "", exclude_user_id=user_id)
            if clean:
                sets = ", ".join(f"{k} = ?" for k in clean)
                self.conn.execute(f"UPDATE users SET {sets} WHERE user_id = ?", (*clean.values(), user_id))
                who = "their own" if me["user_id"] == user_id else f"'{row['username']}'s"
                self.accounts._audit("PROFILE_UPDATED", me["user_id"],
                                     f"'{me['username']}' updated {who} profile: {', '.join(clean)}")
            return profile_of(self._row(user_id))

    # ------------------------------------------------------------ promotions
    def _expire_old(self) -> None:
        self.conn.execute("UPDATE role_offers SET status = 'Expired', responded_at = ? "
                          "WHERE status = 'Pending' AND expires_at < ?", (_stamp(), _stamp()))

    def offer_role(self, actor: Dict[str, Any], user_id: int, to_role: str, message: str = "",
                   days: int = OFFER_DAYS) -> Dict[str, Any]:
        """Offer someone a higher role. It only applies once they accept."""
        with self._lock:
            admin = self.accounts._require_admin(actor)
            self._expire_old()
            row = self._row(user_id)
            if not row:
                raise ValidationError(f"User #{user_id} not found.")
            if row["user_id"] == admin["user_id"]:
                raise ValidationError("You can't offer yourself a promotion.")
            if to_role not in ROLES:
                raise ValidationError(f"Role must be one of: {', '.join(ROLES)}.")
            if not is_promotion(row["role"], to_role):
                raise ValidationError(f"{row['full_name']} is already {role_label(row['role'])}. Offers are only for "
                                      "a higher role; to lower a role, edit the user.")
            if not row["is_active"] or not row["password_hash"]:
                raise ValidationError("The account must be active and have a password to receive an offer.")
            if row["signup_status"] == PENDING:
                raise ValidationError("Approve this sign-up first.")
            if not 1 <= int(days) <= 90:
                raise ValidationError("An offer can stay open for 1 to 90 days.")
            message = (message or "").strip()[:255]
            try:
                cur = self.conn.execute(
                    "INSERT INTO role_offers (user_id, from_role, to_role, message, offered_by, offered_by_name, "
                    "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (user_id, row["role"], to_role, message, admin["user_id"], admin["full_name"], _stamp(),
                     _stamp(_now() + datetime.timedelta(days=int(days)))))
            except sqlite3.IntegrityError:
                raise ValidationError(f"{row['full_name']} already has an open offer. Withdraw it first.")
            self.accounts._audit("ROLE_OFFERED", admin["user_id"],
                                 f"Offered '{row['username']}' promotion {row['role']} -> {to_role}")
            self.accounts.security.record_event(ROLE_OFFERED, row["username"], user_id, "info",
                                                f"{row['role']} -> {to_role}, offered by {admin['username']}")
            return self._offer(cur.lastrowid)

    def _offer(self, offer_id: int) -> Dict[str, Any]:
        row = self.conn.execute(
            "SELECT o.*, u.username, u.full_name FROM role_offers o JOIN users u ON u.user_id = o.user_id "
            "WHERE o.offer_id = ?", (offer_id,)).fetchone()
        return dict(row) if row else {}

    def list_offers(self, actor: Dict[str, Any], status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            self.accounts._require_admin(actor)
            self._expire_old()
            sql = ("SELECT o.*, u.username, u.full_name FROM role_offers o JOIN users u ON u.user_id = o.user_id")
            params: Sequence[Any] = ()
            if status:
                sql += " WHERE o.status = ?"
                params = (status,)
            sql += " ORDER BY o.status = 'Pending' DESC, o.created_at DESC, o.offer_id DESC"
            return [dict(r) for r in self.conn.execute(sql, params)]

    def pending_offer(self, user_id: int) -> Optional[Dict[str, Any]]:
        """The open offer for this person, if any."""
        with self._lock:
            self._expire_old()
            row = self.conn.execute("SELECT offer_id FROM role_offers WHERE user_id = ? AND status = 'Pending'",
                                    (user_id,)).fetchone()
            return self._offer(row["offer_id"]) if row else None

    def my_offers(self, user_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            self._expire_old()
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM role_offers WHERE user_id = ? ORDER BY created_at DESC, offer_id DESC", (user_id,))]

    def withdraw_offer(self, actor: Dict[str, Any], offer_id: int) -> None:
        with self._lock:
            admin = self.accounts._require_admin(actor)
            offer = self._offer(offer_id)
            if not offer or offer["status"] != "Pending":
                raise ValidationError("Only an open offer can be withdrawn.")
            self.conn.execute("UPDATE role_offers SET status = 'Withdrawn', responded_at = ?, response_note = ? "
                              "WHERE offer_id = ?", (_stamp(), f"Withdrawn by {admin['username']}", offer_id))
            self.accounts._audit("ROLE_OFFER_WITHDRAWN", admin["user_id"],
                                 f"Withdrew {offer['to_role']} offer to '{offer['username']}'")

    def respond_to_offer(self, user_id: int, offer_id: int, accept: bool, password: str = "",
                         note: str = "") -> Dict[str, Any]:
        """Accept (needs your password) or decline your own offer. Returns your updated profile."""
        with self._lock:
            self._expire_old()
            offer = self._offer(offer_id)
            if not offer or offer["user_id"] != user_id:
                raise AdminPermissionError("This offer isn't yours.")
            if offer["status"] != "Pending":
                raise ValidationError(f"This offer is {offer['status'].lower()} and can't be answered any more.")
            row = self._row(user_id)
            if not row or not row["is_active"]:
                raise AuthError("This account is disabled.")
            note = (note or "").strip()[:255]
            if not accept:
                self.conn.execute("UPDATE role_offers SET status = 'Declined', responded_at = ?, response_note = ? "
                                  "WHERE offer_id = ?", (_stamp(), note, offer_id))
                self.accounts._audit("ROLE_DECLINED", user_id,
                                     f"'{row['username']}' declined the {offer['to_role']} role")
                self.accounts.security.record_event(ROLE_DECLINED, row["username"], user_id, "info",
                                                    f"Declined {offer['to_role']}")
                return profile_of(row)
            self.accounts._confirm_password(row, password)
            if row["role"] != offer["from_role"]:
                self.conn.execute("UPDATE role_offers SET status = 'Expired', responded_at = ?, response_note = ? "
                                  "WHERE offer_id = ?", (_stamp(), "Role changed since the offer", offer_id))
                raise ValidationError("Your role changed since this offer was made, so it no longer applies.")
            self.conn.execute("UPDATE users SET role = ? WHERE user_id = ?", (offer["to_role"], user_id))
            self.conn.execute("UPDATE role_offers SET status = 'Accepted', responded_at = ?, response_note = ? "
                              "WHERE offer_id = ?", (_stamp(), note, offer_id))
            self.accounts._audit("ROLE_ACCEPTED", user_id,
                                 f"'{row['username']}' accepted promotion {offer['from_role']} -> {offer['to_role']}")
            self.accounts.security.record_event(ROLE_ACCEPTED, row["username"], user_id,
                                                "warning" if offer["to_role"] == ADMIN_ROLE else "info",
                                                f"{offer['from_role']} -> {offer['to_role']}")
            return profile_of(self._row(user_id))
