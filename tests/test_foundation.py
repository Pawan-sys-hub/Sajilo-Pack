"""Phase 1 tests: pages load, headers are set, docs are off, DB schema works."""

from app.config import settings


def test_tests_use_test_database():
    assert settings.db_name == "sajilopack_test"


def test_home_page_loads(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Sajilo Pack" in response.text


def test_footer_shows_shop_details(client):
    html = client.get("/").text
    assert settings.shop_legal_name in html or "[Shop legal name]" in html
    assert "PAN" in html


def test_security_headers_present(client):
    headers = client.get("/").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "'unsafe-inline'" not in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert "referrer-policy" in headers
    assert "permissions-policy" in headers


def test_api_docs_are_off(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_404_page_is_generic(client):
    response = client.get("/this-page-does-not-exist")
    assert response.status_code == 404
    assert "Page not found" in response.text
    assert "Traceback" not in response.text


def test_no_inline_scripts_or_styles(client):
    html = client.get("/").text
    assert "<script>" not in html
    assert "style=" not in html


def test_schema_creates_all_tables(db_conn):
    db_conn.execute("SELECT 1")  # init_schema already ran in the fixture
    rows = db_conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
    ).fetchall()
    names = {row["table_name"] for row in rows}
    expected = {
        "categories", "products", "product_views", "kits", "kit_items",
        "delivery_areas", "settings", "orders", "order_items", "inquiries", "admins",
    }
    assert expected <= names


def test_schema_is_safe_to_run_twice(db_conn):
    from app import db
    db.init_schema(db_conn)  # second run must not fail
