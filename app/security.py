"""Password hashing and validation helpers (standard library only).

Passwords are stored as PBKDF2-HMAC-SHA256 hashes with a random 16-byte salt:

    pbkdf2_sha256$<iterations>$<salt b64>$<hash b64>

The iteration count is stored with each hash, so it can be raised later
without breaking existing accounts (``needs_rehash`` reports old hashes).
"""

import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import time
from typing import List, Optional, Tuple
from urllib.parse import quote

ALGORITHM = "pbkdf2_sha256"
# OWASP (2023+) recommendation for PBKDF2-HMAC-SHA256.
DEFAULT_ITERATIONS = 600_000
# Tests may lower this through the SURO_PBKDF2_ITERATIONS environment variable.
ITERATIONS = int(os.environ.get("SURO_PBKDF2_ITERATIONS", DEFAULT_ITERATIONS))

MIN_PASSWORD_LENGTH = 8
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str, iterations: Optional[int] = None) -> str:
    """Return a salted PBKDF2 hash string for ``password``."""
    if not isinstance(password, str) or password == "":
        raise ValueError("Password must be a non-empty string.")
    iterations = iterations or ITERATIONS
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{ALGORITHM}${iterations}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    """Check ``password`` against a stored hash in constant time."""
    if not stored_hash or not isinstance(password, str):
        return False
    try:
        algorithm, iter_s, salt_b64, hash_b64 = stored_hash.split("$")
        if algorithm != ALGORITHM:
            return False
        iterations = int(iter_s)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def needs_rehash(stored_hash: Optional[str]) -> bool:
    """True if the hash uses fewer iterations than the current setting."""
    try:
        return int(stored_hash.split("$")[1]) < ITERATIONS  # type: ignore[union-attr]
    except (AttributeError, IndexError, ValueError):
        return True


# A hash of a random value, used so that logins for unknown usernames take
# as long as logins for real ones (prevents username discovery by timing).
_DUMMY_HASH = hash_password(_b64(os.urandom(12)), iterations=ITERATIONS)


def burn_time(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


def password_problems(password: str) -> Optional[str]:
    """Return a human-readable reason the password is too weak, or None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "Password must contain at least one letter and one number."
    return None


def normalize_username(username: str) -> str:
    return (username or "").strip().lower()


def username_problems(username: str) -> Optional[str]:
    if not USERNAME_RE.match(username):
        return "Username must be 3-32 characters: lowercase letters, digits, '.', '_' or '-'."
    return None


# =============================================================================
# Password policy (configurable by administrators)
# =============================================================================

# Passwords that pass the letter + number rule but are among the most
# commonly breached. Checked case-insensitively.
COMMON_PASSWORDS = frozenset(p.lower() for p in (
    "password1", "password12", "password123", "passw0rd", "passw0rd1", "p@ssw0rd", "p@ssword1",
    "qwerty123", "qwerty12", "qwertyuiop1", "abc12345", "abcd1234", "abc123456", "1q2w3e4r", "1qaz2wsx",
    "12345678a", "a12345678", "123456789a", "admin123", "admin1234", "administrator1", "letmein1",
    "welcome1", "welcome123", "iloveyou1", "monkey123", "dragon123", "football1", "baseball1",
    "sunshine1", "princess1", "trustno1", "master123", "superman1", "batman123", "starwars1",
    "changeme1", "changeme123", "student1", "student123", "university1", "summer2024", "winter2024",
    "summer2025", "winter2025", "summer2026", "winter2026", "test1234", "testing123", "login123",
))

DEFAULT_POLICY = {
    "min_length": MIN_PASSWORD_LENGTH,
    "require_mixed_case": False,
    "require_symbol": False,
}


def password_problems_for(password: str, policy: Optional[dict] = None, username: str = "",
                          full_name: str = "") -> Optional[str]:
    """Like :func:`password_problems` but applies an administrator policy and
    rejects common passwords and passwords built from the user's own name."""
    policy = {**DEFAULT_POLICY, **(policy or {})}
    min_len = max(MIN_PASSWORD_LENGTH, int(policy.get("min_length") or MIN_PASSWORD_LENGTH))
    if len(password) < min_len:
        return f"Password must be at least {min_len} characters long."
    basic = password_problems(password)
    if basic:
        return basic
    if policy.get("require_mixed_case") and not (re.search(r"[a-z]", password) and re.search(r"[A-Z]", password)):
        return "Password must mix upper-case and lower-case letters."
    if policy.get("require_symbol") and not re.search(r"[^A-Za-z0-9]", password):
        return "Password must contain at least one symbol, such as ! @ # or $."
    if password.lower() in COMMON_PASSWORDS:
        return "That password is too common. Choose something harder to guess."
    lowered = password.lower()
    names = [username] + (full_name or "").split(" (")[0].split()
    for name in names:
        name = (name or "").lower()
        if len(name) >= 4 and name in lowered:
            return "Password must not contain your name or username."
    return None


def password_strength(password: str) -> Tuple[int, str]:
    """Rough strength score 0-4 with a label, for the strength meter."""
    if not password:
        return 0, ""
    pools = sum(bool(re.search(rx, password)) for rx in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    score = 0
    if len(password) >= MIN_PASSWORD_LENGTH:
        score += 1
    if len(password) >= 12:
        score += 1
    if pools >= 3:
        score += 1
    if pools == 4 or len(password) >= 16:
        score += 1
    if password.lower() in COMMON_PASSWORDS or len(set(password)) <= 3:
        score = 0
    if password_problems(password):
        score = min(score, 1)
    return score, ("Very weak", "Weak", "Fair", "Good", "Strong")[score]


# =============================================================================
# Two-step verification: TOTP (RFC 6238), works with Google / Microsoft
# Authenticator, Authy, 1Password and similar apps.
# =============================================================================

TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_ISSUER = "Smart University"


def generate_totp_secret() -> str:
    """A random 160-bit base32 secret (the length authenticator apps expect)."""
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def format_secret(secret: str) -> str:
    """Group the key in fours so it is easy to type: ABCD EFGH ..."""
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


def _b32decode(secret: str) -> bytes:
    clean = secret.replace(" ", "").upper()
    return base64.b32decode(clean + "=" * (-len(clean) % 8))


def totp_code(secret: str, at: Optional[float] = None) -> str:
    """The TOTP code for ``secret`` at unix time ``at`` (default now)."""
    counter = int((time.time() if at is None else at) // TOTP_PERIOD)
    digest = hmac.new(_b32decode(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** TOTP_DIGITS).zfill(TOTP_DIGITS)


def verify_totp(secret: Optional[str], code: str, at: Optional[float] = None, window: int = 1) -> bool:
    """Accept the current code and ``window`` periods either side (clock drift)."""
    code = re.sub(r"\s", "", code or "")
    if not secret or not re.fullmatch(r"\d{%d}" % TOTP_DIGITS, code):
        return False
    now = time.time() if at is None else at
    try:
        return any(hmac.compare_digest(totp_code(secret, now + step * TOTP_PERIOD), code)
                   for step in range(-window, window + 1))
    except (ValueError, TypeError):
        return False


def provisioning_uri(secret: str, username: str, issuer: str = TOTP_ISSUER) -> str:
    """otpauth:// link that authenticator apps understand."""
    label = quote(f"{issuer}:{username}")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD}")


def generate_recovery_codes(count: int = 8) -> List[str]:
    """One-time backup codes like ``7K3Q-M9XP`` (no 0/O/1/I to avoid confusion)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(alphabet) for _ in range(8))
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes


def hash_recovery_code(code: str) -> str:
    """Recovery codes are random and long, so a plain SHA-256 is enough."""
    clean = re.sub(r"[\s-]", "", code or "").upper()
    return hashlib.sha256(clean.encode("ascii", "ignore")).hexdigest()
