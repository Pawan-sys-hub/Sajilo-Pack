"""Cart, delivery rules, checkout, price tampering, confirmation, slip."""

import pytest

from tests.conftest import CUSTOMER_PHONE, csrf_from, get_csrf, login_customer, make_customer, product_id


@pytest.fixture
def client(client, sample_db):
    """In this file every shopper is logged in (checkout needs an account)."""
    make_customer(sample_db)
    assert login_customer(client).status_code == 303
    return client


def ensure_logged_in(client, conn):
    """Log this client in as the test customer (creating the account if needed)."""
    if not conn.execute("SELECT 1 FROM customers WHERE phone = %s", (CUSTOMER_PHONE,)).fetchone():
        make_customer(conn)
    assert login_customer(client).status_code == 303


def add(client, token, pid, qty=1, **extra):
    return client.post("/cart/add", data={"csrf_token": token, "product_id": pid, "qty": qty, **extra},
                       follow_redirects=False)


def area_id(conn, name="Kathmandu"):
    return conn.execute("SELECT id FROM delivery_areas WHERE name_en = %s", (name,)).fetchone()["id"]


def checkout(client, conn, **overrides):
    token = csrf_from(client.get("/checkout").text)
    data = {"csrf_token": token, "name": "Ram Bahadur", "phone": "9841234567",
            "address": "Baneshwor, house 12", "landmark": "near school", "note": "",
            "area": area_id(conn), **overrides}
    return client.post("/checkout", data=data, follow_redirects=False)


# ---------- Cart ----------

def test_add_to_cart_and_view(client, sample_db):
    token = get_csrf(client)
    response = add(client, token, product_id(sample_db, "sample-bucket"), 2)
    assert response.status_code == 303
    html = client.get("/cart").text
    assert "Bucket" in html
    assert "Rs 600" in html  # 2 x Rs 300 from the database


def test_add_to_cart_json_for_javascript(client, sample_db):
    token = get_csrf(client)
    response = client.post("/cart/add", data={"csrf_token": token, "product_id": product_id(sample_db, "sample-bucket"),
                                              "qty": 1}, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["count"] == 1


def test_cannot_add_out_of_stock_or_bulk_only(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-packing-tape"))       # stock 0
    add(client, token, product_id(sample_db, "sample-food-container-bulk"))  # bulk only
    html = client.get("/cart").text
    assert "Your cart is empty" in html


def test_quantity_is_capped_at_stock(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-cling-film-roll"), 50)  # only 3 in stock
    html = client.get("/cart").text
    assert 'value="3"' in html


def test_update_and_remove(client, sample_db):
    token = get_csrf(client)
    pid = product_id(sample_db, "sample-bucket")
    add(client, token, pid, 1)
    client.post("/cart/update", data={"csrf_token": token, "product_id": pid, "qty": 4})
    assert "Rs 1,200" in client.get("/cart").text
    client.post("/cart/update", data={"csrf_token": token, "product_id": pid, "action": "remove"})
    assert "Your cart is empty" in client.get("/cart").text


def test_cart_post_without_csrf_is_rejected(client, sample_db):
    response = client.post("/cart/add", data={"product_id": product_id(sample_db, "sample-bucket"), "qty": 1})
    assert response.status_code == 403
    assert "expired" in response.text


def test_cart_post_with_wrong_csrf_is_rejected(client, sample_db):
    get_csrf(client)
    response = client.post("/cart/add", data={"csrf_token": "forged", "product_id": 1, "qty": 1})
    assert response.status_code == 403


def test_cross_site_origin_is_rejected(client, sample_db):
    token = get_csrf(client)
    response = client.post("/cart/add", data={"csrf_token": token, "product_id": 1, "qty": 1},
                           headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


# ---------- Delivery rules ----------

def test_minimum_order_blocks_checkout(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-kitchen-strainer"), 1)  # Rs 100 < min Rs 500
    html = client.get("/cart").text
    assert "The minimum order is Rs 500" in html
    response = checkout(client, sample_db)
    assert response.status_code == 400
    assert sample_db.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] == 0


def test_delivery_fee_comes_from_area(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)  # Rs 600
    response = checkout(client, sample_db, area=area_id(sample_db, "Bhaktapur"))
    assert response.status_code == 303
    order = sample_db.execute("SELECT * FROM orders").fetchone()
    assert (order["subtotal"], order["delivery_fee"], order["total"]) == (600, 200, 800)


def test_free_delivery_over_limit(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-storage-box"), 10)  # 10 x 500 = 5000
    assert "You get free delivery" in client.get("/cart").text
    checkout(client, sample_db)
    order = sample_db.execute("SELECT * FROM orders").fetchone()
    assert order["delivery_fee"] == 0 and order["total"] == 5000


def test_free_delivery_progress_message(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)  # Rs 600
    assert "Add Rs 4,400 more for free delivery" in client.get("/cart").text


# ---------- Checkout ----------

def test_price_tampering_is_ignored(client, sample_db):
    """The browser sends fake prices and totals; the order must use database prices."""
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2, price=1, unit_price=1, total=1)
    response = checkout(client, sample_db, subtotal=1, total=1, delivery_fee=0, price=1, unit_price=1)
    assert response.status_code == 303
    order = sample_db.execute("SELECT * FROM orders").fetchone()
    item = sample_db.execute("SELECT * FROM order_items").fetchone()
    assert item["unit_price"] == 300 and item["line_total"] == 600
    assert order["subtotal"] == 600 and order["delivery_fee"] == 100 and order["total"] == 700


def test_cart_cookie_cannot_carry_prices(client, sample_db):
    """Even a hand-made cart in the session only holds product ids and quantities."""
    from app import cart

    class FakeRequest:
        session = {"cart": {"1": 2, "x": 5, "2": -4, "3": "9", "4": 10**9}}
    assert cart.get_raw(FakeRequest()) == {1: 2}


def test_checkout_creates_order_and_reduces_stock(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 3)
    before = sample_db.execute("SELECT stock_qty FROM products WHERE slug = 'sample-bucket'").fetchone()["stock_qty"]
    response = checkout(client, sample_db)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/order/SP-")
    after = sample_db.execute("SELECT stock_qty FROM products WHERE slug = 'sample-bucket'").fetchone()["stock_qty"]
    assert after == before - 3
    assert "Your cart is empty" in client.get("/cart").text


def test_invalid_phone_is_rejected(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    for bad in ("12345", "9541234567", "98412345678", "abcdefghij", ""):
        response = checkout(client, sample_db, phone=bad)
        assert response.status_code == 400, bad
        assert "10-digit mobile number" in response.text
    assert sample_db.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] == 0


def test_phone_with_country_code_and_spaces_is_accepted(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    assert checkout(client, sample_db, phone="+977 984-123 4567").status_code == 303
    assert sample_db.execute("SELECT phone FROM orders").fetchone()["phone"] == "9841234567"


def test_invalid_area_is_rejected(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    assert checkout(client, sample_db, area="99999").status_code == 400


def test_long_input_is_cut_to_max_length(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    checkout(client, sample_db, note="x" * 5000, name="N" * 500)
    order = sample_db.execute("SELECT customer_name, note FROM orders").fetchone()
    assert len(order["note"]) == 500 and len(order["customer_name"]) == 80


def test_honeypot_blocks_bots(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    response = checkout(client, sample_db, website="http://spam.example")
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert sample_db.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] == 0


def test_checkout_rate_limit(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    codes = [checkout(client, sample_db, phone="123").status_code for _ in range(12)]
    assert 429 in codes


def test_stock_change_before_order_is_caught(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 5)
    with sample_db.transaction():
        sample_db.execute("UPDATE products SET stock_qty = 2 WHERE slug = 'sample-bucket'")
    response = checkout(client, sample_db)
    assert response.status_code == 400
    assert sample_db.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] == 0


# ---------- After the order ----------

def place_order(client, conn, **overrides):
    """Log in (if needed), put 2 buckets in the cart and check out. Returns the order code."""
    ensure_logged_in(client, conn)
    token = get_csrf(client)
    add(client, token, product_id(conn, "sample-bucket"), 2)
    response = checkout(client, conn, **overrides)
    assert response.status_code == 303, response.text[:500]
    return response.headers["location"].split("/")[2]


def test_confirmation_page_and_whatsapp(client, sample_db):
    code = place_order(client, sample_db)
    html = client.get(f"/order/{code}/thanks").text
    assert code in html
    assert "wa.me/9779800000000" in html
    assert "Send my order on WhatsApp" in html


def test_order_slip_is_not_a_tax_invoice(client, sample_db):
    code = place_order(client, sample_db)
    html = client.get(f"/order/{code}/slip").text
    assert "This is not a tax invoice" in html
    assert "Rs 700" in html


def test_other_browsers_cannot_open_confirmation(client, sample_db):
    from fastapi.testclient import TestClient
    from app.main import app

    code = place_order(client, sample_db)
    with TestClient(app) as stranger:
        assert stranger.get(f"/order/{code}/thanks").status_code == 404
        assert stranger.get(f"/order/{code}/slip").status_code == 404


def test_kit_adds_all_items(client, sample_db):
    token = get_csrf(client, "/kits")
    kit = sample_db.execute("SELECT id FROM kits WHERE slug = 'sample-small-restaurant-kit'").fetchone()
    client.post(f"/kits/{kit['id']}/add", data={"csrf_token": token})
    html = client.get("/cart").text
    for name in ("Food container with lid", "Disposable cup", "Cling film roll", "Carry bag"):
        assert name in html
