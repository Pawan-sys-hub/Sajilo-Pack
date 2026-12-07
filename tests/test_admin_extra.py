"""New admin features: customers, team logins, search, quick stock, order notes,
next-step buttons, print slip, sidebar counters."""

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import ADMIN_USER, get_csrf, make_customer, product_id
from tests.test_cart_checkout import place_order
from tests.test_security import login


def test_new_admin_pages_load(admin_client, sample_db):
    customer = make_customer(sample_db)
    for path in ("/admin/customers", f"/admin/customers/{customer}", "/admin/customers?sort=spent&q=Ram",
                 "/admin/team", "/admin/search?q=bucket", "/admin/search", "/admin/products?show=out",
                 "/admin/orders?status=new"):
        assert admin_client.get(path).status_code == 200, path


def test_new_admin_pages_need_login(client, sample_db):
    for path in ("/admin/customers", "/admin/customers/1", "/admin/team", "/admin/search?q=x"):
        assert client.get(path, follow_redirects=False).headers["location"] == "/admin/login"


def test_customer_list_shows_totals(admin_client, sample_db):
    with TestClient(app) as shopper:
        place_order(shopper, sample_db)
    html = admin_client.get("/admin/customers").text
    assert "Ram Bahadur" in html and "Rs 700" in html


def test_block_customer(admin_client, sample_db):
    customer = make_customer(sample_db)
    token = get_csrf(admin_client, f"/admin/customers/{customer}")
    admin_client.post(f"/admin/customers/{customer}/toggle-active", data={"csrf_token": token})
    assert sample_db.execute("SELECT is_active FROM customers").fetchone()["is_active"] is False


def test_next_step_button_and_badge(admin_client, sample_db):
    with TestClient(app) as shopper:
        code = place_order(shopper, sample_db)
    order_id = sample_db.execute("SELECT id FROM orders WHERE code = %s", (code,)).fetchone()["id"]
    html = admin_client.get("/admin/orders").text
    assert '<span class="adm-count">1</span>' in html  # one new order in the sidebar
    token = get_csrf(admin_client, "/admin/orders")
    response = admin_client.post(f"/admin/orders/{order_id}/status",
                                 data={"csrf_token": token, "status": "confirmed", "next": "/admin/orders?status=new"},
                                 follow_redirects=False)
    assert response.headers["location"] == "/admin/orders?status=new"
    assert sample_db.execute("SELECT status FROM orders WHERE id = %s", (order_id,)).fetchone()["status"] == "confirmed"
    bad_next = admin_client.post(f"/admin/orders/{order_id}/status",
                                 data={"csrf_token": token, "status": "delivered", "next": "//evil.example"},
                                 follow_redirects=False)
    assert bad_next.headers["location"] == f"/admin/orders/{order_id}"


def test_order_note_and_slip(admin_client, sample_db):
    with TestClient(app) as shopper:
        code = place_order(shopper, sample_db)
    order_id = sample_db.execute("SELECT id FROM orders WHERE code = %s", (code,)).fetchone()["id"]
    token = get_csrf(admin_client, f"/admin/orders/{order_id}")
    admin_client.post(f"/admin/orders/{order_id}/note", data={"csrf_token": token, "admin_note": "Deliver after 4pm"})
    assert "Deliver after 4pm" in admin_client.get(f"/admin/orders/{order_id}").text
    slip = admin_client.get(f"/admin/orders/{order_id}/slip").text
    assert code in slip and "not a tax invoice" in slip
    with TestClient(app) as shopper:  # the note is staff-only
        place_order(shopper, sample_db)
        assert "Deliver after 4pm" not in shopper.get(f"/account/orders/{code}").text


def test_quick_stock_and_visibility(admin_client, sample_db):
    pid = product_id(sample_db, "sample-bucket")
    token = get_csrf(admin_client, "/admin/products")
    admin_client.post(f"/admin/products/{pid}/quick", data={"csrf_token": token, "action": "stock", "stock_qty": "77"})
    assert sample_db.execute("SELECT stock_qty FROM products WHERE id = %s", (pid,)).fetchone()["stock_qty"] == 77
    admin_client.post(f"/admin/products/{pid}/quick", data={"csrf_token": token, "action": "stock", "stock_qty": "-3"})
    assert sample_db.execute("SELECT stock_qty FROM products WHERE id = %s", (pid,)).fetchone()["stock_qty"] == 77
    admin_client.post(f"/admin/products/{pid}/quick", data={"csrf_token": token, "action": "toggle_visible"})
    assert sample_db.execute("SELECT is_visible FROM products WHERE id = %s", (pid,)).fetchone()["is_visible"] is False


def test_search_finds_and_jumps_to_order(admin_client, sample_db):
    with TestClient(app) as shopper:
        code = place_order(shopper, sample_db)
    html = admin_client.get("/admin/search?q=984123").text
    assert code in html and "Ram Bahadur" in html
    jump = admin_client.get(f"/admin/search?q={code}", follow_redirects=False)
    assert jump.status_code == 303 and jump.headers["location"].startswith("/admin/orders/")
    assert "<script>" not in admin_client.get("/admin/search?q=<script>").text.split("</head>")[1].replace(
        '<script src="/static/js/main.js" defer></script>', "")


def test_team_add_and_remove(admin_client, sample_db):
    import re
    token = get_csrf(admin_client, "/admin/team")
    html = admin_client.post("/admin/team", data={"csrf_token": token, "username": "Sita"}).text
    temp = re.search(r"<code>([^<]+)</code>", html).group(1)
    assert sample_db.execute("SELECT 1 FROM admins WHERE username = 'sita'").fetchone()
    with TestClient(app) as sita:
        assert login(sita, "sita", temp).status_code == 303
    dup = admin_client.post("/admin/team", data={"csrf_token": token, "username": "sita"})
    assert dup.status_code == 400 and "already taken" in dup.text
    bad = admin_client.post("/admin/team", data={"csrf_token": token, "username": "a b<"})
    assert bad.status_code == 400
    me = sample_db.execute("SELECT id FROM admins WHERE username = %s", (ADMIN_USER,)).fetchone()["id"]
    admin_client.post(f"/admin/team/{me}/delete", data={"csrf_token": token})
    assert sample_db.execute("SELECT 1 FROM admins WHERE id = %s", (me,)).fetchone()  # cannot remove self
    sita_id = sample_db.execute("SELECT id FROM admins WHERE username = 'sita'").fetchone()["id"]
    admin_client.post(f"/admin/team/{sita_id}/delete", data={"csrf_token": token})
    assert not sample_db.execute("SELECT 1 FROM admins WHERE username = 'sita'").fetchone()


def test_dashboard_numbers(admin_client, sample_db):
    with TestClient(app) as shopper:
        place_order(shopper, sample_db)
    html = admin_client.get("/admin").text
    assert "New orders to confirm" in html and "Rs 700" in html
    assert "Getting the shop ready" in html  # sample products are still there
