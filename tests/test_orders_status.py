"""Order status lookup (code AND phone), reorder, stock on cancel, bulk inquiry."""

from fastapi.testclient import TestClient

from app import orders
from app.main import app
from tests.conftest import get_csrf
from tests.test_cart_checkout import place_order


def lookup(client, code, phone):
    token = get_csrf(client, "/order-status")
    return client.post("/order-status", data={"csrf_token": token, "code": code, "phone": phone})


def test_lookup_needs_code_and_phone(client, sample_db):
    code = place_order(client, sample_db)
    with TestClient(app) as other:
        assert lookup(other, code, "9841234567").status_code == 200
        assert lookup(other, code, "9800000000").status_code == 404   # wrong phone
        assert lookup(other, "", "9841234567").status_code == 404     # phone alone
        assert lookup(other, code, "").status_code == 404             # code alone
        assert lookup(other, "SP-ZZZZZZ", "9841234567").status_code == 404


def test_lookup_shows_status_timeline(client, sample_db):
    code = place_order(client, sample_db)
    html = lookup(client, code, "984-1234567").text
    assert "We received your order" in html
    assert "Reorder these items" in html


def test_lookup_without_prefix(client, sample_db):
    code = place_order(client, sample_db)
    assert lookup(client, code.replace("SP-", "").lower(), "9841234567").status_code == 200


def test_status_lookup_is_rate_limited(client, sample_db):
    codes = [lookup(client, "SP-AAAAAA", "9841234567").status_code for _ in range(12)]
    assert 429 in codes


def test_reorder_uses_todays_prices(client, sample_db):
    code = place_order(client, sample_db)  # 2 buckets at Rs 300
    with sample_db.transaction():
        sample_db.execute("UPDATE products SET price = 350 WHERE slug = 'sample-bucket'")
    with TestClient(app) as other:
        lookup(other, code, "9841234567")  # looking it up makes it "my order" in this browser
        token = get_csrf(other, "/order-status")
        other.post(f"/order/{code}/reorder", data={"csrf_token": token})
        html = other.get("/cart").text
        assert "Rs 700" in html  # 2 x Rs 350, today's price


def test_reorder_needs_lookup_first(client, sample_db):
    code = place_order(client, sample_db)
    with TestClient(app) as stranger:
        token = get_csrf(stranger, "/order-status")
        response = stranger.post(f"/order/{code}/reorder", data={"csrf_token": token})
        assert response.status_code == 404


def test_cancel_returns_stock_and_revive_takes_it(client, sample_db):
    code = place_order(client, sample_db)
    stock = lambda: sample_db.execute(  # noqa: E731
        "SELECT stock_qty FROM products WHERE slug = 'sample-bucket'").fetchone()["stock_qty"]
    order_id = sample_db.execute("SELECT id FROM orders WHERE code = %s", (code,)).fetchone()["id"]
    after_order = stock()
    orders.change_status(sample_db, order_id, "cancelled")
    assert stock() == after_order + 2
    orders.change_status(sample_db, order_id, "confirmed")
    assert stock() == after_order


def test_invalid_status_is_refused(sample_db):
    assert orders.change_status(sample_db, 1, "stolen") is False


def test_bulk_inquiry_saved(client, sample_db):
    token = get_csrf(client, "/bulk")
    response = client.post("/bulk", data={
        "csrf_token": token, "name": "Hotel Owner", "business_name": "Hotel Test",
        "phone": "9801234567", "needs": "Food containers", "rough_quantity": "500/month",
        "preferred_time": "morning"})
    assert response.status_code == 200
    assert "We will call you" in response.text
    row = sample_db.execute("SELECT * FROM inquiries").fetchone()
    assert row["phone"] == "9801234567" and row["preferred_time"] == "morning"


def test_bulk_inquiry_validation_and_bad_select_value(client, sample_db):
    token = get_csrf(client, "/bulk")
    bad = client.post("/bulk", data={"csrf_token": token, "name": "A", "phone": "1", "needs": ""})
    assert bad.status_code == 400
    ok = client.post("/bulk", data={"csrf_token": token, "name": "Sita", "phone": "9761234567",
                                    "needs": "Cups", "preferred_time": "midnight<script>"})
    assert ok.status_code == 200
    assert sample_db.execute("SELECT preferred_time FROM inquiries").fetchone()["preferred_time"] == "any"


def test_bulk_honeypot(client, sample_db):
    token = get_csrf(client, "/bulk")
    client.post("/bulk", data={"csrf_token": token, "name": "Bot", "phone": "9801234567",
                               "needs": "spam", "website": "x"})
    assert sample_db.execute("SELECT COUNT(*) AS n FROM inquiries").fetchone()["n"] == 0
