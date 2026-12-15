"""Single-user sign-in, for when the app is reachable from the internet.

On your own computer (no `COACH_PASSWORD_HASH` set) there is no login and nothing here runs.
Hosted, one password protects everything under /api and /strava:

* The password is never stored: only an scrypt hash, supplied through the environment.
  Make one with `python3 -m coach.auth`.
* Signing in creates a random session token. The browser holds it in a `__Host-` cookie
  (Secure, HttpOnly, SameSite=Lax); the database holds only its SHA-256.
* Failed attempts are rate-limited per address and overall.
"""
from base64 import b64decode, b64encode
from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import secrets
import threading
import time

COOKIE = "__Host-session"
SESSION_DAYS = 30
# OWASP Password Storage Cheat Sheet: an scrypt configuration of N=2^15, r=8, p=3 (about 32 MiB per hash),
# equivalent in strength to the larger-memory settings and safe on a 256 MB server.
SCRYPT_N, SCRYPT_R, SCRYPT_P, KEY_BYTES = 2 ** 15, 8, 3, 32
MIN_PASSWORD = 12
ATTEMPTS_PER_ADDRESS, ATTEMPTS_OVERALL, WINDOW_S = 5, 30, 15 * 60
SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY, created_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
"""


def password_hash_setting():
    return os.environ.get("COACH_PASSWORD_HASH", "").strip()


def enabled():
    return bool(password_hash_setting())


def hash_password(password, *, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P):
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Use at least {MIN_PASSWORD} characters.")
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=KEY_BYTES, maxmem=256 * 1024 * 1024)
    return f"scrypt${n}${r}${p}${b64encode(salt).decode()}${b64encode(key).decode()}"


def verify_password(password, stored):
    """Constant-time check of a password against a `hash_password` string. Malformed hashes never match."""
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        expected, salt = b64decode(key, validate=True), b64decode(salt, validate=True)
        # Only the exact shape hash_password writes, with sane costs, can ever match.
        if (scheme != "scrypt" or len(expected) != KEY_BYTES or len(salt) < 16 or n < 2 ** 14 or n > 2 ** 20
                or n & (n - 1) or not 1 <= r <= 32 or not 1 <= p <= 16):
            return False
        actual = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=KEY_BYTES, maxmem=256 * 1024 * 1024)
    except (ValueError, TypeError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


# ---------------------------------------------------------------- sessions

def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc)


def create_session(db):
    db.executescript(SCHEMA)
    token = secrets.token_urlsafe(32)
    now = _now()
    db.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now.isoformat(),))
    db.execute("INSERT INTO auth_sessions VALUES (?,?,?)",
               (_digest(token), now.isoformat(), (now + timedelta(days=SESSION_DAYS)).isoformat()))
    return token


def valid_session(db, token):
    if not token or len(token) > 200:
        return False
    db.executescript(SCHEMA)
    row = db.execute("SELECT expires_at FROM auth_sessions WHERE token_hash=?", (_digest(token),)).fetchone()
    return bool(row) and datetime.fromisoformat(row["expires_at"]) > _now()


def renew_session(db, token):
    """Push a session's expiry back to 30 days from now, at most once a day. True when it was renewed."""
    now = _now()
    row = db.execute("SELECT expires_at FROM auth_sessions WHERE token_hash=?", (_digest(token),)).fetchone()
    if not row or datetime.fromisoformat(row["expires_at"]) - now > timedelta(days=SESSION_DAYS - 1):
        return False
    db.execute("UPDATE auth_sessions SET expires_at=? WHERE token_hash=?",
               ((now + timedelta(days=SESSION_DAYS)).isoformat(), _digest(token)))
    return True


def end_session(db, token):
    if token:
        db.executescript(SCHEMA)
        db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (_digest(token),))


def end_all_sessions(db):
    db.executescript(SCHEMA)
    db.execute("DELETE FROM auth_sessions")


# ---------------------------------------------------------------- slowing down guesses

class Attempts:
    """Failed sign-ins in the last 15 minutes: five per address, thirty overall."""

    def __init__(self):
        self._lock = threading.Lock()
        self._by_address = {}
        self._all = deque()

    def _trim(self, queue, now):
        while queue and queue[0] <= now - WINDOW_S:
            queue.popleft()

    def wait_seconds(self, address, now=None):
        """Seconds until this address may try again, or 0."""
        now = now or time.monotonic()
        with self._lock:
            mine = self._by_address.get(address, deque())
            self._trim(mine, now)
            self._trim(self._all, now)
            if len(mine) >= ATTEMPTS_PER_ADDRESS:
                return int(mine[0] + WINDOW_S - now) + 1
            if len(self._all) >= ATTEMPTS_OVERALL:
                return int(self._all[0] + WINDOW_S - now) + 1
            return 0

    def failed(self, address, now=None):
        now = now or time.monotonic()
        with self._lock:
            self._by_address.setdefault(address, deque()).append(now)
            self._all.append(now)
            for key in [k for k, queue in self._by_address.items() if not queue or queue[-1] <= now - WINDOW_S]:
                del self._by_address[key]

    def succeeded(self, address):
        with self._lock:
            self._by_address.pop(address, None)


def cookie_header(token, *, clear=False):
    """Set-Cookie value. `__Host-` requires Secure, Path=/ and no Domain, so it cannot leak to other hosts."""
    age = 0 if clear else SESSION_DAYS * 86400
    return f"{COOKIE}={'' if clear else token}; Max-Age={age}; Path=/; Secure; HttpOnly; SameSite=Lax"


if __name__ == "__main__":
    from getpass import getpass
    first = getpass(f"Choose a password (at least {MIN_PASSWORD} characters): ")
    if first != getpass("Type it again: "):
        raise SystemExit("The two entries did not match.")
    try:
        print("\nSet this as the COACH_PASSWORD_HASH secret on your host:\n\n" + hash_password(first))
    except ValueError as problem:
        raise SystemExit(str(problem)) from None
