"""Customer accounts: sign up, log in, login required to order, my orders,
cancel, addresses, saved items, profile, password, delete, security."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import (CUSTOMER_PASS, CUSTOMER_PHONE, get_csrf, login_customer, make_customer,
                            product_id)
from tests.test_cart_checkout import add, area_id, checkout, place_order


def signup(client, **overrides):
    token = get_csrf(client, "/account/signup")
    data = {"csrf_token": token, "name": "Sita Sharma", "phone": "9851112222", "email": "",
            "business_name": "Sita Kitchen", "password": "dal bhat 2025", "confirm": "dal bhat 2025",
            "agree": "on", "next": "/account", **overrides}
    return client.post("/account/signup", data=data, follow_redirects=False)


# ---------- Sign up ----------

def test_signup_creates_account_and_logs_in(client, sample_db):
    response = signup(client)
    assert response.status_code == 303 and response.headers["location"] == "/account"
    row = sample_db.execute("SELECT * FROM customers WHERE phone = '9851112222'").fetchone()
    assert row["name"] == "Sita Sharma" and row["business_name"] == "Sita Kitchen"
    assert row["password_hash"].startswith("scrypt$") and "dal bhat" not in row["password_hash"]
    assert "Namaste, Sita" in client.get("/account").text


def test_signup_validation(client, sample_db):
    response = signup(client, name="", phone="12345", email="not-an-email", password="short",
                      confirm="other", agree="")
    assert response.status_code == 400
    for text in ("10-digit mobile number", "valid email", "at least 8 characters", "accept the terms"):
        assert text in response.text
    assert 'value="dal bhat' not in response.text  # passwords are never sent back
    assert sample_db.execute("SELECT COUNT(*) AS n FROM customers").fetchone()["n"] == 0


def test_signup_password_mismatch(client, sample_db):
    response = signup(client, confirm="dal bhat 2026")
    assert response.status_code == 400 and "do not match" in response.text


def test_signup_duplicate_phone(client, sample_db):
    make_customer(sample_db, phone="9851112222")
    response = signup(client, phone="+977 985-111-2222")
    assert response.status_code == 400 and "already has an account" in response.text


def test_signup_honeypot_and_rate_limit(client, sample_db):
    signup(client, website="spam")
    assert sample_db.execute("SELECT COUNT(*) AS n FROM customers").fetchone()["n"] == 0
    codes = [signup(client, phone=f"98000000{i:02d}").status_code for i in range(8)]
    assert 429 in codes


def test_signup_next_must_be_local(client, sample_db):
    response = signup(client, next="https://evil.example")
    assert response.headers["location"] == "/account"


# ---------- Log in ----------

def test_login_and_logout(client, sample_db):
    make_customer(sample_db)
    response = login_customer(client)
    assert response.status_code == 303
    assert "Ram" in client.get("/account").text
    token = get_csrf(client, "/account")
    client.post("/account/logout", data={"csrf_token": token})
    assert client.get("/account", follow_redirects=False).status_code == 303


def test_same_error_for_unknown_phone_and_wrong_password(client, sample_db):
    make_customer(sample_db)
    unknown = login_customer(client, phone="9800000001")
    wrong = login_customer(client, password="wrong pass 1")
    assert unknown.status_code == wrong.status_code == 401
    message = "Wrong mobile number or password"
    assert message in unknown.text and message in wrong.text


def test_customer_lockout(client, sample_db):
    make_customer(sample_db)
    for _ in range(5):
        login_customer(client, password="wrong pass 1")
    assert login_customer(client).status_code == 401  # right password, but locked


def test_blocked_account_cannot_log_in_and_is_logged_out(customer_client, sample_db):
    with sample_db.transaction():
        sample_db.execute("UPDATE customers SET is_active = FALSE")
    assert customer_client.get("/account", follow_redirects=False).status_code == 303
    assert login_customer(customer_client).status_code == 401


def test_login_keeps_the_cart(client, sample_db):
    make_customer(sample_db)
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    login_customer(client)
    assert "Bucket" in client.get("/cart").text


def test_login_redirects_back(client, sample_db):
    make_customer(sample_db)
    token = get_csrf(client, "/account/login")
    response = client.post("/account/login", data={"csrf_token": token, "phone": CUSTOMER_PHONE,
                                                   "password": CUSTOMER_PASS, "next": "/checkout"},
                           follow_redirects=False)
    assert response.headers["location"] == "/checkout"


def test_login_renews_csrf_token(client, sample_db):
    make_customer(sample_db)
    before = get_csrf(client, "/account/login")
    login_customer(client)
    assert get_csrf(client, "/account") != before


# ---------- Ordering needs an account ----------

def test_checkout_requires_login(client, sample_db):
    token = get_csrf(client)
    add(client, token, product_id(sample_db, "sample-bucket"), 2)
    response = client.get("/checkout", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/account/login?next=/checkout"
    post = client.post("/checkout", data={"csrf_token": token, "name": "X", "phone": CUSTOMER_PHONE,
                                          "address": "Somewhere 1", "area": area_id(sample_db)},
                       follow_redirects=False)
    assert post.status_code == 303 and post.headers["location"].startswith("/account/login")
    assert sample_db.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] == 0
    assert "Log in to checkout" in client.get("/cart").text


def test_order_is_linked_to_account_and_address_saved(customer_client, sample_db):
    code = place_order(customer_client, sample_db, save_address="on")
    order = sample_db.execute("SELECT * FROM orders WHERE code = %s", (code,)).fetchone()
    customer = sample_db.execute("SELECT id FROM customers").fetchone()
    assert order["customer_id"] == customer["id"]
    address = sample_db.execute("SELECT * FROM customer_addresses").fetchone()
    assert address["address"] == "Baneshwor, house 12" and address["is_default"]


def test_checkout_with_saved_address(customer_client, sample_db):
    place_order(customer_client, sample_db, save_address="on")
    saved = sample_db.execute("SELECT id FROM customer_addresses").fetchone()["id"]
    token = get_csrf(customer_client)
    add(customer_client, token, product_id(sample_db, "sample-bucket"), 2)
    html = customer_client.get("/checkout").text
    assert "Baneshwor, house 12" in html
    token = get_csrf(customer_client, "/checkout")
    response = customer_client.post("/checkout", data={"csrf_token": token, "address_id": saved, "note": "ring bell"},
                                    follow_redirects=False)
    assert response.status_code == 303
    newest = sample_db.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 1").fetchone()
    assert newest["address"] == "Baneshwor, house 12" and newest["note"] == "ring bell"


def test_cannot_use_someone_elses_address(customer_client, sample_db):
    other = make_customer(sample_db, phone="9800000009")
    area = area_id(sample_db)
    with sample_db.transaction():
        theirs = sample_db.execute(
            """INSERT INTO customer_addresses (customer_id, recipient, phone, area_id, address)
               VALUES (%s, 'Other', '9800000009', %s, 'Secret street 9') RETURNING id""", (other, area)).fetchone()["id"]
    token = get_csrf(customer_client)
    add(customer_client, token, product_id(sample_db, "sample-bucket"), 2)
    token = get_csrf(customer_client, "/checkout")
    response = customer_client.post("/checkout", data={"csrf_token": token, "address_id": theirs})
    assert response.status_code == 400
    assert "Secret street" not in response.text
    assert sample_db.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] == 0


# ---------- My orders ----------

def test_my_orders_and_detail(customer_client, sample_db):
    code = place_order(customer_client, sample_db)
    assert code in customer_client.get("/account/orders").text
    html = customer_client.get(f"/account/orders/{code}").text
    assert "Bucket" in html and "Cancel order" in html


def test_cannot_see_other_customers_orders(customer_client, sample_db):
    code = place_order(customer_client, sample_db)
    make_customer(sample_db, phone="9800000009")
    with TestClient(app) as other:
        login_customer(other, phone="9800000009")
        assert other.get(f"/account/orders/{code}").status_code == 404
        assert other.get(f"/order/{code}/slip").status_code == 404
        assert code not in other.get("/account/orders").text


def test_order_pages_work_from_another_device_when_logged_in(customer_client, sample_db):
    code = place_order(customer_client, sample_db)
    with TestClient(app) as phone:
        login_customer(phone)
        assert phone.get(f"/order/{code}/slip").status_code == 200


def test_customer_can_cancel_new_order_only(customer_client, sample_db):
    code = place_order(customer_client, sample_db)
    stock = lambda: sample_db.execute(  # noqa: E731
        "SELECT stock_qty FROM products WHERE slug = 'sample-bucket'").fetchone()["stock_qty"]
    before = stock()
    token = get_csrf(customer_client, f"/account/orders/{code}")
    customer_client.post(f"/account/orders/{code}/cancel", data={"csrf_token": token})
    order = sample_db.execute("SELECT status, cancelled_by_customer FROM orders WHERE code = %s", (code,)).fetchone()
    assert order["status"] == "cancelled" and order["cancelled_by_customer"]
    assert stock() == before + 2

    code2 = place_order(customer_client, sample_db)
    with sample_db.transaction():
        sample_db.execute("UPDATE orders SET status = 'confirmed' WHERE code = %s", (code2,))
    customer_client.post(f"/account/orders/{code2}/cancel", data={"csrf_token": token})
    assert sample_db.execute("SELECT status FROM orders WHERE code = %s", (code2,)).fetchone()["status"] == "confirmed"


# ---------- Addresses ----------

def address_form(token, **overrides):
    return {"csrf_token": token, "label": "Shop", "recipient": "Ram", "phone": "9841234567",
            "address": "New Road, shop 4", "landmark": "", "area": "", **overrides}


def test_add_edit_default_delete_address(customer_client, sample_db):
    area = area_id(sample_db)
    token = get_csrf(customer_client, "/account/addresses/new")
    customer_client.post("/account/addresses/new", data=address_form(token, area=area))
    customer_client.post("/account/addresses/new", data=address_form(token, area=area, label="Home", address="Patan 7"))
    rows = sample_db.execute("SELECT * FROM customer_addresses ORDER BY id").fetchall()
    assert len(rows) == 2 and rows[0]["is_default"] and not rows[1]["is_default"]
    customer_client.post(f"/account/addresses/{rows[1]['id']}/default", data={"csrf_token": token})
    assert sample_db.execute("SELECT is_default FROM customer_addresses WHERE id = %s",
                             (rows[1]["id"],)).fetchone()["is_default"]
    customer_client.post(f"/account/addresses/{rows[0]['id']}", data=address_form(token, area=area, address="Changed 1"))
    assert sample_db.execute("SELECT address FROM customer_addresses WHERE id = %s",
                             (rows[0]["id"],)).fetchone()["address"] == "Changed 1"
    customer_client.post(f"/account/addresses/{rows[1]['id']}/delete", data={"csrf_token": token})
    left = sample_db.execute("SELECT * FROM customer_addresses").fetchall()
    assert len(left) == 1 and left[0]["is_default"]  # a default is kept


def test_address_validation(customer_client, sample_db):
    token = get_csrf(customer_client, "/account/addresses/new")
    response = customer_client.post("/account/addresses/new", data=address_form(token, phone="1", address="x", area="999"))
    assert response.status_code == 400


def test_cannot_edit_someone_elses_address(customer_client, sample_db):
    other = make_customer(sample_db, phone="9800000009")
    with sample_db.transaction():
        theirs = sample_db.execute(
            """INSERT INTO customer_addresses (customer_id, recipient, phone, address)
               VALUES (%s, 'Other', '9800000009', 'Secret street 9') RETURNING id""", (other,)).fetchone()["id"]
    assert customer_client.get(f"/account/addresses/{theirs}").status_code == 404
    token = get_csrf(customer_client, "/account")
    customer_client.post(f"/account/addresses/{theirs}/delete", data={"csrf_token": token})
    assert sample_db.execute("SELECT COUNT(*) AS n FROM customer_addresses").fetchone()["n"] == 1


# ---------- Saved items ----------

def test_save_and_unsave(customer_client, sample_db):
    pid = product_id(sample_db, "sample-bucket")
    token = get_csrf(customer_client)
    r = customer_client.post(f"/saved/{pid}", data={"csrf_token": token}, headers={"X-Requested-With": "fetch"})
    assert r.json()["saved"] is True
    assert "Bucket" in customer_client.get("/account/saved").text
    assert 'aria-pressed="true"' in customer_client.get("/products/sample-bucket").text
    r = customer_client.post(f"/saved/{pid}", data={"csrf_token": token}, headers={"X-Requested-With": "fetch"})
    assert r.json()["saved"] is False


def test_save_needs_login(client, sample_db):
    token = get_csrf(client)
    r = client.post(f"/saved/{product_id(sample_db, 'sample-bucket')}", data={"csrf_token": token},
                    headers={"X-Requested-With": "fetch"})
    assert r.status_code == 401 and r.json()["login"].startswith("/account/login")


# ---------- Profile, password, delete ----------

def test_profile_update(customer_client, sample_db):
    token = get_csrf(customer_client, "/account/profile")
    customer_client.post("/account/profile", data={"csrf_token": token, "name": "Ram B. Thapa",
                                                   "email": "RAM@EXAMPLE.COM", "business_name": "Thapa Hotel"})
    row = sample_db.execute("SELECT name, email, business_name, phone FROM customers").fetchone()
    assert row["name"] == "Ram B. Thapa" and row["email"] == "ram@example.com" and row["phone"] == CUSTOMER_PHONE


def test_password_change_logs_out_other_devices(customer_client, sample_db):
    with TestClient(app) as laptop:
        login_customer(laptop)
        token = get_csrf(customer_client, "/account/password")
        bad = customer_client.post("/account/password", data={"csrf_token": token, "current": "nope",
                                                              "new": "new pass 999", "confirm": "new pass 999"})
        assert bad.status_code == 400
        ok = customer_client.post("/account/password", data={"csrf_token": token, "current": CUSTOMER_PASS,
                                                             "new": "new pass 999", "confirm": "new pass 999"},
                                  follow_redirects=False)
        assert ok.status_code == 303
        assert customer_client.get("/account").status_code == 200        # this device stays in
        assert laptop.get("/account", follow_redirects=False).status_code == 303  # other device out
    assert login_customer(customer_client, password="new pass 999").status_code == 303


def test_delete_account_keeps_orders_unlinked(customer_client, sample_db):
    code = place_order(customer_client, sample_db)
    token = get_csrf(customer_client, "/account/profile")
    wrong = customer_client.post("/account/delete", data={"csrf_token": token, "password": "nope"},
                                 follow_redirects=False)
    assert wrong.headers["location"].startswith("/account/profile")
    assert sample_db.execute("SELECT COUNT(*) AS n FROM customers").fetchone()["n"] == 1
    customer_client.post("/account/delete", data={"csrf_token": token, "password": CUSTOMER_PASS})
    assert sample_db.execute("SELECT COUNT(*) AS n FROM customers").fetchone()["n"] == 0
    order = sample_db.execute("SELECT customer_id FROM orders WHERE code = %s", (code,)).fetchone()
    assert order["customer_id"] is None
    assert customer_client.get("/account", follow_redirects=False).status_code == 303


# ---------- Shop resets a forgotten password ----------

def test_shop_reset_forces_new_password(admin_client, sample_db):
    customer = make_customer(sample_db)
    token = get_csrf(admin_client, f"/admin/customers/{customer}")
    html = admin_client.post(f"/admin/customers/{customer}/reset-password", data={"csrf_token": token}).text
    import re
    temp = re.search(r"<code>([0-9a-f-]+)</code>", html).group(1)
    assert temp not in str(admin_client.cookies.get("sp_session"))  # never stored in the session
    with TestClient(app) as shopper:
        assert login_customer(shopper).status_code == 401  # old password no longer works
        response = login_customer(shopper, password=temp)
        assert response.headers["location"] == "/account/password"
        # Every account page sends them to choose a password first.
        assert shopper.get("/account", follow_redirects=False).headers["location"] == "/account/password"
        token = get_csrf(shopper, "/account/password")
        shopper.post("/account/password", data={"csrf_token": token, "current": temp,
                                               "new": "fresh pass 77", "confirm": "fresh pass 77"})
        assert shopper.get("/account").status_code == 200


# ---------- Pages ----------

@pytest.mark.parametrize("path", ["/account", "/account/orders", "/account/addresses", "/account/addresses/new",
                                  "/account/saved", "/account/profile", "/account/password"])
def test_account_pages_need_login(client, sample_db, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/account/login?next=")


@pytest.mark.parametrize("lang", ["en", "ne"])
def test_account_pages_render(customer_client, sample_db, lang):
    customer_client.cookies.set("lang", lang)
    for path in ("/account", "/account/orders", "/account/addresses", "/account/addresses/new",
                 "/account/saved", "/account/profile", "/account/password"):
        response = customer_client.get(path)
        assert response.status_code == 200, path
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("path", ["/account/login", "/account/signup", "/account/forgot"])
def test_public_account_pages(client, sample_db, path):
    assert client.get(path).status_code == 200
