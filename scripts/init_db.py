"""Create all tables (safe to run again).

Usage (from the project folder, with the virtual environment active):
    python -m scripts.init_db
"""

import sys

from app import db


def main() -> int:
    ok, message = db.check_connection()
    print(message)
    if not ok:
        return 1
    with db.connect_direct() as conn:
        db.init_schema(conn)
    print("Tables are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
