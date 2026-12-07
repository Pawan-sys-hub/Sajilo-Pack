"""Start Sajilo Pack locally:  python run.py

1. Checks settings (.env) and the PostgreSQL connection.
2. Creates the tables if they do not exist.
3. Creates the first admin account (only if there is none yet).
4. Starts the website at http://127.0.0.1:8000
"""

import sys

try:
    import uvicorn
    from app import config, db
except ImportError:
    print("Packages are missing. Activate the virtual environment first:")
    print("    source .venv/bin/activate")
    print("    pip install -r requirements.txt")
    sys.exit(1)


def main() -> int:
    try:
        config.check_secret_key()
    except RuntimeError as error:
        print(f"Setup problem: {error}")
        return 1

    ok, message = db.check_connection()
    print(message)
    if not ok:
        print("Check DB_HOST, DB_PORT, DB_NAME, DB_USER and DB_PASSWORD in .env.")
        print("Is PostgreSQL running?  sudo systemctl status postgresql")
        return 1

    from scripts.create_admin import ensure_admin

    with db.connect_direct() as conn:
        db.init_schema(conn)
        print("Tables are ready.")
        ensure_admin(conn)

    print("Starting Sajilo Pack at http://127.0.0.1:8000  (admin: /admin, press Ctrl+C to stop)")
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",   # only this laptop can reach it
        port=8000,
        server_header=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
