"""Test setup. Runs BEFORE the app is imported, so the app uses the
TEST database (sajilopack_test), never the real one."""

import os

os.environ["DB_NAME"] = "sajilopack_test"
os.environ.setdefault("SECRET_KEY", "test-secret-key-only-for-tests-0123456789abcdef")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_conn():
    """A connection to the test database, with all tables created.
    Skips the test (with a reason) if the test database is not reachable."""
    ok, message = db.check_connection()
    if not ok:
        pytest.skip(message)
    with db.connect_direct() as conn:
        db.init_schema(conn)
        yield conn
