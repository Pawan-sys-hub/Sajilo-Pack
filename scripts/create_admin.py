"""Create the first admin, or reset an admin's password.

    python -m scripts.create_admin            # create first admin if none exists (run.py does this)
    python -m scripts.create_admin --reset    # set a new password for ADMIN_USERNAME

The password comes from ADMIN_PASSWORD in .env. If that is empty, a strong
one-time password is generated and printed ONCE to this console.
Change it after the first login (Admin > Password).
"""

import secrets
import sys

from app import db
from app.config import settings
from app.security import hash_password, password_problem


def _choose_password(username: str) -> tuple[str, bool]:
    """Returns (password, was_generated)."""
    if settings.admin_password:
        problem = password_problem(settings.admin_password, username)
        if problem:
            raise SystemExit(f"ADMIN_PASSWORD in .env is too weak: {problem}")
        return settings.admin_password, False
    # e.g. 'k3Vq-...': letters + digits guaranteed, 20+ characters
    return secrets.token_urlsafe(15) + str(secrets.randbelow(10)), True


def ensure_admin(conn) -> None:
    """Create the first admin if the admins table is empty."""
    if conn.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
        return
    username = settings.admin_username.lower()
    password, generated = _choose_password(username)
    with conn.transaction():
        conn.execute("INSERT INTO admins (username, password_hash) VALUES (%s, %s)",
                     (username, hash_password(password)))
    print(f"Admin account '{username}' created.")
    if generated:
        print("=" * 60)
        print(f"  One-time admin password:  {password}")
        print("  Write it down now. It will NOT be shown again.")
        print("  Log in at http://127.0.0.1:8000/admin and change it.")
        print("=" * 60)


def reset_password(conn) -> None:
    username = settings.admin_username.lower()
    password, generated = _choose_password(username)
    with conn.transaction():
        updated = conn.execute(
            """UPDATE admins SET password_hash = %s, failed_logins = 0, locked_until = NULL,
                   session_version = session_version + 1, password_changed_at = now()
               WHERE username = %s""",
            (hash_password(password), username),
        ).rowcount
    if not updated:
        raise SystemExit(f"No admin called '{username}'.")
    print(f"Password for '{username}' was reset. All its sessions are logged out.")
    if generated:
        print(f"  New one-time password:  {password}")


def main() -> int:
    ok, message = db.check_connection()
    print(message)
    if not ok:
        return 1
    with db.connect_direct() as conn:
        db.init_schema(conn)
        if "--reset" in sys.argv:
            reset_password(conn)
        else:
            ensure_admin(conn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
