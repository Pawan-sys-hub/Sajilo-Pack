"""Admin login: sessions, lockout and the `require_admin` check."""

import time
from datetime import datetime, timedelta, timezone

from fastapi import Request

from app.db import get_conn
from app.security import DUMMY_HASH, verify_password

SESSION_SECONDS = 2 * 3600      # admin is logged out after 2 hours
MAX_FAILED_LOGINS = 5           # then the account is locked ...
LOCK_MINUTES = 15               # ... for this long


class AdminRequired(Exception):
    """Raised when a page needs a logged-in admin (main.py redirects to login)."""


def require_admin(request: Request) -> dict:
    """Use at the top of every admin page. Returns the admin row."""
    data = request.session.get("admin")
    if not isinstance(data, dict):
        raise AdminRequired()
    if time.time() - data.get("login_at", 0) > SESSION_SECONDS:
        request.session.pop("admin", None)
        raise AdminRequired()
    with get_conn() as conn:
        admin = conn.execute(
            "SELECT id, username, session_version FROM admins WHERE id = %s", (data.get("id"),)
        ).fetchone()
    # session_version changes on logout / password change: old sessions stop working.
    if not admin or admin["session_version"] != data.get("version"):
        request.session.pop("admin", None)
        raise AdminRequired()
    return admin


def attempt_login(conn, username: str, password: str) -> dict | None:
    """Check a login. Returns the admin row, or None (same result for every failure)."""
    admin = conn.execute(
        "SELECT id, username, password_hash, failed_logins, locked_until, session_version "
        "FROM admins WHERE username = %s",
        (username,),
    ).fetchone()
    if admin is None:
        verify_password(password, DUMMY_HASH)  # same time cost as a real check
        return None

    now = datetime.now(timezone.utc)
    if admin["locked_until"] and admin["locked_until"] > now:
        verify_password(password, DUMMY_HASH)
        return None

    if not verify_password(password, admin["password_hash"]):
        failed = admin["failed_logins"] + 1
        locked_until = now + timedelta(minutes=LOCK_MINUTES) if failed >= MAX_FAILED_LOGINS else None
        with conn.transaction():
            conn.execute(
                "UPDATE admins SET failed_logins = %s, locked_until = %s WHERE id = %s",
                (0 if locked_until else failed, locked_until, admin["id"]),
            )
        return None

    with conn.transaction():
        conn.execute(
            "UPDATE admins SET failed_logins = 0, locked_until = NULL, last_login_at = now() WHERE id = %s",
            (admin["id"],),
        )
    return admin


def start_session(request: Request, admin: dict) -> None:
    """Fresh session after login (old session data, incl. CSRF token, is dropped)."""
    request.session.clear()
    request.session["admin"] = {
        "id": admin["id"], "version": admin["session_version"], "login_at": int(time.time()),
    }


def end_all_sessions(conn, admin_id: int) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE admins SET session_version = session_version + 1 WHERE id = %s", (admin_id,)
        )
