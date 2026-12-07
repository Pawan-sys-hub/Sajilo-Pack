"""PostgreSQL connection pool and schema setup.

Rules used everywhere in this project:
- Always use parameterized queries:  conn.execute("... WHERE id = %s", (product_id,))
- Never build SQL by adding strings together with user input.
"""

from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

_pool: ConnectionPool | None = None


def open_pool() -> None:
    """Open the shared pool. Called once when the web app starts."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            kwargs={**settings.db_kwargs(), "row_factory": dict_row},
            min_size=1,
            max_size=10,
            timeout=5,  # seconds to wait for a connection before giving up
            open=False,
        )
        # wait=False: the site can still start (and show static pages)
        # if the database is briefly unavailable.
        _pool.open(wait=False)


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn():
    """Borrow a connection: `with get_conn() as conn: conn.execute(...)`.

    The block runs in a transaction that commits on success and rolls
    back if an error happens.
    """
    if _pool is None:
        open_pool()
    with _pool.connection() as conn:
        yield conn


def connect_direct() -> psycopg.Connection:
    """A single connection outside the pool (used by run.py and scripts)."""
    return psycopg.connect(**settings.db_kwargs(), connect_timeout=5, row_factory=dict_row)


def check_connection() -> tuple[bool, str]:
    """Try to connect. Returns (ok, message). Never includes the password."""
    if not settings.db_password:
        return False, "DB_PASSWORD is empty in .env. Open .env and fill it in."
    try:
        with connect_direct() as conn:
            row = conn.execute(
                "SELECT current_user AS who, current_database() AS db, "
                "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS is_super"
            ).fetchone()
    except psycopg.OperationalError as error:
        # psycopg error text names the host/user/database, not the password.
        first_line = str(error).strip().splitlines()[-1] if str(error).strip() else "unknown error"
        return False, f"Could not connect to PostgreSQL: {first_line}"
    if row["is_super"]:
        return False, (
            f"User '{row['who']}' is a PostgreSQL superuser. For safety the app "
            "must use a normal user that only owns the shop database."
        )
    return True, f"Connected to database '{row['db']}' as '{row['who']}'."


def init_schema(conn: psycopg.Connection) -> None:
    """Create all tables in ONE transaction (all or nothing)."""
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    with conn.transaction():
        conn.execute(sql)  # no parameters, so several statements are allowed
