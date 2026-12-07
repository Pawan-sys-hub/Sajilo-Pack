"""Test setup. Runs BEFORE the app is imported, so the app uses the
TEST database (sajilopack_test), never the real one."""

import os
import re

os.environ["DB_NAME"] = "sajilopack_test"
os.environ["SECRET_KEY"] = "test-secret-key-only-for-tests-0123456789abcdef"
os.environ["COOKIE_SECURE"] = "false"
os.environ["WHATSAPP_NUMBER"] = "9779800000000"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, site_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_password, limiter  # noqa: E402

ALL_TABLES = (
    "account_events, saved_items, customer_addresses, order_items, orders, customers, kit_items, kits, "
    "product_views, products, categories, delivery_areas, settings, inquiries, admins"
)
CUSTOMER_PHONE = "9841234567"
CUSTOMER_PASS = "momo and tea 2024"
ADMIN_USER = "owner"
ADMIN_PASS = "correct horse battery 42"


@pytest.fixture(autouse=True)
def fresh_limits():
    """Every test starts with empty rate-limit counters and settings cache."""
    limiter.reset()
    site_settings.clear_cache()
    yield
    limiter.reset()
    site_settings.clear_cache()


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
        # Autocommit: plain SELECTs in tests must not keep a transaction
        # (and its table locks) open while the app works on the same tables.
        conn.autocommit = True
        yield conn


@pytest.fixture
def sample_db(db_conn):
    """Empty the TEST database, then load the sample catalog, areas, rules and kits."""
    from app.config import settings
    from scripts.sample_data import add_sample_extras, add_samples

    # Safety: never empty a database that is not the test database.
    assert settings.db_name.endswith("_test"), "Refusing to TRUNCATE a non-test database"
    with db_conn.transaction():
        db_conn.execute(f"TRUNCATE {ALL_TABLES} RESTART IDENTITY CASCADE")
    add_samples(db_conn)
    add_sample_extras(db_conn)
    site_settings.clear_cache()
    return db_conn


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no CSRF token on the page"
    return match.group(1)


def get_csrf(client, path: str = "/") -> str:
    return csrf_from(client.get(path).text)


def product_id(conn, slug: str) -> int:
    return conn.execute("SELECT id FROM products WHERE slug = %s", (slug,)).fetchone()["id"]


@pytest.fixture
def admin_client(client, sample_db):
    """A client logged in as an admin."""
    with sample_db.transaction():
        sample_db.execute("INSERT INTO admins (username, password_hash) VALUES (%s, %s)",
                          (ADMIN_USER, hash_password(ADMIN_PASS)))
    token = get_csrf(client, "/admin/login")
    response = client.post("/admin/login", data={"csrf_token": token, "username": ADMIN_USER,
                                                 "password": ADMIN_PASS}, follow_redirects=False)
    assert response.status_code == 303
    return client


def make_customer(conn, phone: str = CUSTOMER_PHONE, name: str = "Ram Bahadur", password: str = CUSTOMER_PASS) -> int:
    """Create a customer account directly in the database. Returns its id."""
    with conn.transaction():
        return conn.execute(
            "INSERT INTO customers (name, phone, password_hash) VALUES (%s, %s, %s) RETURNING id",
            (name, phone, hash_password(password))).fetchone()["id"]


def login_customer(client, phone: str = CUSTOMER_PHONE, password: str = CUSTOMER_PASS):
    token = get_csrf(client, "/account/login")
    return client.post("/account/login", data={"csrf_token": token, "phone": phone, "password": password},
                       follow_redirects=False)


@pytest.fixture
def customer_client(client, sample_db):
    """A client logged in as a customer (needed to check out)."""
    make_customer(sample_db)
    response = login_customer(client)
    assert response.status_code == 303, response.text[:300]
    return client
