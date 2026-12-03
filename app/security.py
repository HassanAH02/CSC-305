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
from typing import Optional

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
