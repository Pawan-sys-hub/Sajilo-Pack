"""Security helpers: password hashing, CSRF tokens, rate limits, input checks."""

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

# ---------- Passwords (scrypt, from Python's standard library) ----------

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128


def hash_password(password: str) -> str:
    """Returns 'scrypt$n$r$p$salt$hash' (salt and hash in base64)."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt_b64, hash_b64 = stored.split("$")
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(hash_b64)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


# Used when the username does not exist, so a wrong username takes the same
# time as a wrong password (timing does not reveal valid usernames).
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def password_problem(password: str, username: str = "", min_length: int = PASSWORD_MIN_LENGTH) -> str | None:
    """Returns an error message, or None if the password is strong enough."""
    if len(password) < min_length:
        return f"Password must be at least {min_length} characters."
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"[0-9]", password):
        return "Password must contain both letters and numbers."
    if username and username.lower() in password.lower():
        return "Password must not contain the username."
    return None


# ---------- CSRF ----------

def csrf_token(request: Request) -> str:
    """The session's CSRF token (created the first time it is needed)."""
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, form) -> None:
    """Stop the request (403) unless the form carries the session's token."""
    sent = str(form.get("csrf_token", ""))
    expected = request.session.get("csrf", "")
    if not sent or not expected or not hmac.compare_digest(sent, expected):
        raise HTTPException(status_code=403, detail="csrf")


# ---------- Rate limiting (in memory, per process) ----------

class RateLimiter:
    """Allows at most `limit` hits per `window` seconds for each key."""

    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window: int) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - window:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            if len(self._hits) > 10000:  # keep memory small
                for k in [k for k, v in self._hits.items() if not v]:
                    del self._hits[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()

# (max hits, window in seconds) for each protected action, per IP address.
LIMITS = {
    "checkout": (10, 600),
    "inquiry": (5, 600),
    "status": (10, 600),
    "login": (10, 900),
    "customer_login": (10, 900),
    "signup": (5, 3600),
    "password_check": (8, 900),   # change password / delete account re-checks
    "data_export": (5, 3600),
}


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate_limited(request: Request, action: str) -> bool:
    """True if this IP has done `action` too often (and should be refused)."""
    limit, window = LIMITS[action]
    return not limiter.allow(f"{action}:{client_ip(request)}", limit, window)


# ---------- Input validation ----------

PHONE_PATTERN = re.compile(r"^9[678][0-9]{8}$")


def normalize_phone(raw: str) -> str | None:
    """Nepali mobile: 10 digits starting with 96, 97 or 98.
    Accepts spaces, dashes and a +977 / 977 prefix. Returns digits or None."""
    digits = re.sub(r"[\s\-()]", "", raw or "")
    if digits.startswith("+977"):
        digits = digits[4:]
    elif digits.startswith("977") and len(digits) == 13:
        digits = digits[3:]
    return digits if PHONE_PATTERN.match(digits) else None


def clean_text(value, max_length: int) -> str:
    """Trim, drop control characters (except new lines), cut to max length."""
    text = str(value or "").replace("\r\n", "\n").strip()
    text = "".join(ch for ch in text if ch == "\n" or ch >= " ")
    return text[:max_length]


def parse_int(value, default: int = 0, low: int = 0, high: int = 10_000_000) -> int:
    """Whole number in [low, high], or `default` if it is not a valid number."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return number if low <= number <= high else default


def safe_next(path: str, fallback: str = "/") -> str:
    """Only allow redirects to our own pages (blocks //evil.com and https://...)."""
    if (path and path.startswith("/") and not path.startswith("//") and "\\" not in path
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in path)):  # tabs/newlines: "/\t/evil"
        return path
    return fallback
