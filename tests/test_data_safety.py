"""Customer data safety: weak passwords, activity log, log out everywhere,
data download, double-order protection, rate limits on password re-checks."""

import json

from fastapi.testclient import TestClient

from app import accounts
from app.main import app
from tests.conftest import CUSTOMER_PASS, CUSTOMER_PHONE, csrf_from, get_csrf, login_customer, make_customer, product_id
from tests.test_accounts import signup
from tests.test_cart_checkout import add, area_id, place_order


def events(conn, phone=CUSTOMER_PHONE):
    return [r["event"] for r in conn.execute(
        """SELECT e.event FROM account_events e JOIN customers c ON c.id = e.customer_id
           WHERE c.phone = %s ORDER BY e.id""", (phone,)).fetchall()]


# ---------- Weak passwords ----------

def test_weak_password_rules():
    assert accounts.weak_password("password123")
    assert accounts.weak_password("Nepal@123")              # common, ignoring symbols/case
    assert accounts.weak_password("x9851112222", phone="9851112222")
    assert accounts.weak_password("sita2024", name="Sita Sharma")
    assert accounts.weak_password("aaaa1111")
    assert not accounts.weak_password("dal bhat 2025", phone="9851112222", name="Sita Sharma")


def test_signup_refuses_weak_password(client, sample_db):
    response = signup(client, password="password123", confirm="password123")
    assert response.status_code == 400
    assert not sample_db.execute("SELECT 1 FROM customers WHERE phone = '9851112222'").fetchone()


def test_password_change_refuses_weak_and_same(customer_client, sample_db):
    token = get_csrf(customer_client, "/account/password")
    for new in ("kathmandu123", CUSTOMER_PASS):
        r = customer_client.post("/account/password", data={"csrf_token": token, "current": CUSTOMER_PASS,
                                                            "new": new, "confirm": new})
        assert r.status_code == 400


# ---------- Activity log ----------

def test_activity_is_logged_without_personal_data(client, sample_db):
    make_customer(sample_db)
    assert login_customer(client, password="wrong one 1").status_code != 303
    assert login_customer(client).status_code == 303
    assert events(sample_db) == ["login_failed", "login"]
    columns = {r["column_name"] for r in sample_db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'account_events'").fetchall()}
    assert columns == {"id", "customer_id", "event", "by_shop", "created_at"}  # no IP, phone or password


def test_failed_attempts_are_reported_at_next_login(client, sample_db):
    make_customer(sample_db)
    login_customer(client, password="wrong one 1")
    login_customer(client, password="wrong one 2")
    response = login_customer(client)
    assert response.status_code == 303
    page = client.get(response.headers["location"]).text
    assert "2 wrong password attempts" in page
    # Only once: the next login has nothing to report.
    client.post("/account/logout", data={"csrf_token": csrf_from(page)})
    login_customer(client)
    assert "wrong password attempts" not in client.get("/account").text


def test_profile_shows_activity_and_admin_actions_name_the_staff(admin_client, sample_db):
    cid = make_customer(sample_db)
    token = get_csrf(admin_client, f"/admin/customers/{cid}")
    admin_client.post(f"/admin/customers/{cid}/toggle-active", data={"csrf_token": token})
    admin_client.post(f"/admin/customers/{cid}/toggle-active", data={"csrf_token": token})
    rows = sample_db.execute("SELECT event, by_shop FROM account_events WHERE customer_id = %s ORDER BY id",
                             (cid,)).fetchall()
    assert [(r["event"], r["by_shop"] != "") for r in rows] == [("blocked", True), ("unblocked", True)]
    assert "Account activity" in admin_client.get(f"/admin/customers/{cid}").text
    with TestClient(app) as phone:
        login_customer(phone)
        html = phone.get("/account/profile").text
        assert "Account blocked by the shop" in html and "Logged in" in html


def test_old_events_are_trimmed(sample_db):
    cid = make_customer(sample_db)
    sample_db.execute("INSERT INTO account_events (customer_id, event, created_at) VALUES (%s, 'login', now() - interval '400 days')", (cid,))
    accounts.log_event(sample_db, cid, "login")
    assert len(events(sample_db)) == 1


# ---------- Log out everywhere ----------

def test_logout_everywhere_keeps_this_device(customer_client, sample_db):
    with TestClient(app) as other:
        login_customer(other)
        token = get_csrf(customer_client, "/account/profile")
        r = customer_client.post("/account/logout-everywhere", data={"csrf_token": token}, follow_redirects=False)
        assert r.status_code == 303
        assert customer_client.get("/account").status_code == 200
        assert other.get("/account", follow_redirects=False).status_code == 303
    assert "logout_everywhere" in events(sample_db)


# ---------- Download my data ----------

def test_download_my_data(customer_client, sample_db):
    code = place_order(customer_client, sample_db)
    token = get_csrf(customer_client, "/account/profile")
    r = customer_client.post("/account/data", data={"csrf_token": token})
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"
    data = json.loads(r.text)
    assert data["profile"]["phone"] == CUSTOMER_PHONE
    assert data["orders"][0]["code"] == code and data["orders"][0]["items"]
    assert "scrypt" not in r.text and "password_hash" not in r.text
    assert "data_download" in events(sample_db)


def test_download_needs_login_and_csrf(client, customer_client, sample_db):
    assert client.post("/account/data", data={"csrf_token": "x"}, follow_redirects=False).status_code in (303, 403)
    assert customer_client.post("/account/data", data={"csrf_token": "bad"}).status_code == 403


# ---------- Double orders ----------

def test_same_checkout_key_never_makes_two_orders(customer_client, sample_db):
    token = get_csrf(customer_client)
    add(customer_client, token, product_id(sample_db, "sample-bucket"), 2)
    page = customer_client.get("/checkout").text
    key = page.split('name="order_key" value="')[1].split('"')[0]
    data = {"csrf_token": csrf_from(page), "order_key": key, "name": "Ram Bahadur", "phone": CUSTOMER_PHONE,
            "address": "Baneshwor, house 12", "landmark": "", "note": "", "area": area_id(sample_db)}
    first = customer_client.post("/checkout", data=data, follow_redirects=False)
    # Second press (cart now empty, then even with a new cart): same order, no second one.
    add(customer_client, token, product_id(sample_db, "sample-bucket"), 2)
    second = customer_client.post("/checkout", data=data, follow_redirects=False)
    assert first.status_code == second.status_code == 303
    assert first.headers["location"] == second.headers["location"]
    assert sample_db.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] == 1


def test_duplicate_key_inside_place_is_caught(sample_db):
    from app import orders, site_settings
    cid = make_customer(sample_db)
    area = site_settings.delivery_areas(sample_db)[0]
    pid = product_id(sample_db, "sample-bucket")
    who = {"name": "Ram", "phone": CUSTOMER_PHONE, "address": "Baneshwor", "landmark": "", "note": "",
           "customer_id": cid, "order_key": "k" * 20}
    orders.place(sample_db, who, {pid: 2}, area, 0, 0)
    stock = sample_db.execute("SELECT stock_qty FROM products WHERE id = %s", (pid,)).fetchone()["stock_qty"]
    try:
        orders.place(sample_db, who, {pid: 2}, area, 0, 0)
        raise AssertionError("expected DuplicateOrder")
    except orders.DuplicateOrder:
        pass
    # Rolled back: stock not taken twice.
    assert sample_db.execute("SELECT stock_qty FROM products WHERE id = %s", (pid,)).fetchone()["stock_qty"] == stock


# ---------- Rate limit on password re-checks ----------

def test_password_rechecks_are_rate_limited(customer_client, sample_db):
    token = get_csrf(customer_client, "/account/password")
    codes = [customer_client.post("/account/password", data={"csrf_token": token, "current": f"guess {i}x",
                                                             "new": "fresh words 77", "confirm": "fresh words 77"}).status_code
             for i in range(10)]
    assert codes[-1] == 429
