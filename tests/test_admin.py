"""Admin features: dashboard, products, orders, inquiries, kits, settings, analytics, password."""

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import ADMIN_PASS, ADMIN_USER, get_csrf, product_id
from tests.test_cart_checkout import add, checkout


def place(client_conn_pair):
    shopper, conn = client_conn_pair
    token = get_csrf(shopper)
    add(shopper, token, product_id(conn, "sample-bucket"), 2)
    return checkout(shopper, conn).headers["location"].split("/")[2]


def test_every_admin_page_loads(admin_client, sample_db):
    for path in ("/admin", "/admin/products", "/admin/products?show=low", "/admin/products/new",
                 "/admin/orders", "/admin/inquiries", "/admin/kits", "/admin/kits/new",
                 "/admin/analytics", "/admin/analytics?days=365", "/admin/settings", "/admin/password"):
        response = admin_client.get(path)
        assert response.status_code == 200, path
        assert "noindex" in response.text, path


def test_dashboard_shows_sample_warning(admin_client, sample_db):
    html = admin_client.get("/admin").text
    assert "sample" in html.lower()


def test_create_and_edit_product(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/products/new")
    category = sample_db.execute("SELECT id FROM categories LIMIT 1").fetchone()["id"]
    form = {"csrf_token": token, "name_en": "Test tray", "name_ne": "ट्रे", "category_id": category,
            "min_qty": 10, "price": 50, "stock_qty": 100, "low_stock_threshold": 5, "is_visible": "on",
            "uses": ["hotel", "nonsense"]}
    response = admin_client.post("/admin/products/new", data=form, follow_redirects=False)
    assert response.status_code == 303
    row = sample_db.execute("SELECT * FROM products WHERE name_en = 'Test tray'").fetchone()
    assert row["slug"] == "test-tray" and row["uses"] == ["hotel"] and row["min_qty"] == 10
    first_price_time = row["price_updated_at"]

    # Same price: price date unchanged. New price: date moves.
    admin_client.post(f"/admin/products/{row['id']}", data={**form, "stock_qty": 80})
    same = sample_db.execute("SELECT * FROM products WHERE id = %s", (row["id"],)).fetchone()
    assert same["stock_qty"] == 80 and same["price_updated_at"] == first_price_time
    admin_client.post(f"/admin/products/{row['id']}", data={**form, "price": 60})
    changed = sample_db.execute("SELECT * FROM products WHERE id = %s", (row["id"],)).fetchone()
    assert changed["price"] == 60 and changed["price_updated_at"] > first_price_time

    # Second product with the same name gets a unique slug.
    admin_client.post("/admin/products/new", data=form)
    slugs = [r["slug"] for r in sample_db.execute("SELECT slug FROM products WHERE name_en = 'Test tray'")]
    assert sorted(slugs) == ["test-tray", "test-tray-2"]


def test_product_validation(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/products/new")
    response = admin_client.post("/admin/products/new", data={
        "csrf_token": token, "name_en": "", "category_id": 999, "min_qty": 0, "price": -5, "stock_qty": "abc"})
    assert response.status_code == 400
    for message in ("Name is required", "Choose a category", "enter a whole number"):
        assert message in response.text


def test_hidden_product_not_public(admin_client, sample_db):
    with sample_db.transaction():
        sample_db.execute("UPDATE products SET is_visible = FALSE WHERE slug = 'sample-bucket'")
    with TestClient(app) as visitor:
        assert visitor.get("/products/sample-bucket").status_code == 404
        assert "sample-bucket" not in visitor.get("/products").text
        assert "sample-bucket" not in visitor.get("/sitemap.xml").text


def test_order_list_detail_and_status(admin_client, sample_db):
    with TestClient(app) as shopper:
        code = place((shopper, sample_db))
    html = admin_client.get("/admin/orders").text
    assert code in html
    assert code in admin_client.get(f"/admin/orders?q={code}").text
    order_id = sample_db.execute("SELECT id FROM orders WHERE code = %s", (code,)).fetchone()["id"]
    detail = admin_client.get(f"/admin/orders/{order_id}").text
    assert "9841234567" in detail and "Baneshwor" in detail
    token = get_csrf(admin_client, f"/admin/orders/{order_id}")
    admin_client.post(f"/admin/orders/{order_id}/status", data={"csrf_token": token, "status": "delivered"})
    assert sample_db.execute("SELECT status FROM orders WHERE id = %s", (order_id,)).fetchone()["status"] == "delivered"


def test_inquiry_update(admin_client, sample_db):
    with TestClient(app) as visitor:
        token = get_csrf(visitor, "/bulk")
        visitor.post("/bulk", data={"csrf_token": token, "name": "Hari", "phone": "9851234567",
                                    "needs": "Plates"})
    inquiry = sample_db.execute("SELECT id FROM inquiries").fetchone()["id"]
    assert "Hari" in admin_client.get("/admin/inquiries").text
    token = get_csrf(admin_client, f"/admin/inquiries/{inquiry}")
    admin_client.post(f"/admin/inquiries/{inquiry}", data={
        "csrf_token": token, "status": "quoted", "admin_notes": "Called, wants 500", "quotation_amount": "12000"})
    row = sample_db.execute("SELECT * FROM inquiries WHERE id = %s", (inquiry,)).fetchone()
    assert row["status"] == "quoted" and row["quotation_amount"] == 12000
    assert row["admin_notes"] == "Called, wants 500"


def test_kit_create_and_delete(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/kits/new")
    a, b = product_id(sample_db, "sample-bucket"), product_id(sample_db, "sample-storage-box")
    response = admin_client.post("/admin/kits/new", data={
        "csrf_token": token, "name_en": "Test kit", "is_visible": "on",
        "product_id": [a, b, ""], "quantity": [2, 1, ""]}, follow_redirects=False)
    assert response.status_code == 303
    kit = sample_db.execute("SELECT id FROM kits WHERE name_en = 'Test kit'").fetchone()["id"]
    assert sample_db.execute("SELECT COUNT(*) AS n FROM kit_items WHERE kit_id = %s", (kit,)).fetchone()["n"] == 2
    assert "Test kit" in admin_client.get("/kits").text
    empty = admin_client.post("/admin/kits/new", data={"csrf_token": token, "name_en": "Empty"})
    assert empty.status_code == 400
    admin_client.post(f"/admin/kits/{kit}/delete", data={"csrf_token": token})
    assert sample_db.execute("SELECT COUNT(*) AS n FROM kits WHERE id = %s", (kit,)).fetchone()["n"] == 0


def settings_form(token, **changes):
    form = {"csrf_token": token, "min_order": 800, "free_delivery_over": 0,
            "shop_legal_name": "Test Shop Pvt Ltd", "shop_pan": "000000000", "shop_address": "Test address",
            "shop_phone": "01-0000000", "shop_email": "", "whatsapp_number": "9779800000000",
            "google_maps_url": "", "google_business_url": "", "facebook_url": ""}
    form.update(changes)
    return form


def test_settings_save_and_used_in_cart(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/settings")
    response = admin_client.post("/admin/settings", data=settings_form(token), follow_redirects=False)
    assert response.status_code == 303
    html = admin_client.get("/").text
    assert "Test Shop Pvt Ltd" in html
    add(admin_client, token, product_id(sample_db, "sample-bucket"), 2)  # Rs 600 < new min Rs 800
    assert "The minimum order is Rs 800" in admin_client.get("/cart").text


def test_settings_validation(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/settings")
    response = admin_client.post("/admin/settings", data=settings_form(
        token, facebook_url="javascript:alert(1)", whatsapp_number="98-abc", shop_legal_name="",
        min_order="lots"))
    assert response.status_code == 400
    for message in ("must start with https://", "Digits only", "Required", "whole number"):
        assert message in response.text


def test_delivery_area_and_category_edit(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/settings")
    admin_client.post("/admin/settings/areas", data={"csrf_token": token, "name_en": "Kirtipur",
                                                     "fee": 150, "is_active": "on"})
    row = sample_db.execute("SELECT fee FROM delivery_areas WHERE name_en = 'Kirtipur'").fetchone()
    assert row["fee"] == 150
    cat = sample_db.execute("SELECT id FROM categories WHERE slug = 'household'").fetchone()["id"]
    admin_client.post("/admin/settings/categories", data={"csrf_token": token, "id": cat,
                                                          "name_en": "Home items", "name_ne": "घरायसी"})
    assert sample_db.execute("SELECT name_en FROM categories WHERE id = %s", (cat,)).fetchone()["name_en"] == "Home items"


def test_analytics_counts_views(admin_client, sample_db):
    admin_client.get("/products/sample-bucket")
    admin_client.get("/products/sample-bucket")
    html = admin_client.get("/admin/analytics").text
    assert "Bucket" in html


def test_password_change(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/password")
    weak = admin_client.post("/admin/password", data={"csrf_token": token, "current": ADMIN_PASS,
                                                      "new": "short", "confirm": "short"})
    assert weak.status_code == 400
    wrong = admin_client.post("/admin/password", data={"csrf_token": token, "current": "nope",
                                                       "new": "a much better pass 99", "confirm": "a much better pass 99"})
    assert wrong.status_code == 400 and "Current password is wrong" in wrong.text
    ok = admin_client.post("/admin/password", data={"csrf_token": token, "current": ADMIN_PASS,
                                                    "new": "a much better pass 99", "confirm": "a much better pass 99"},
                           follow_redirects=False)
    assert ok.headers["location"] == "/admin/login"
    assert admin_client.get("/admin", follow_redirects=False).status_code == 303
    from tests.test_security import login
    assert login(admin_client, ADMIN_USER, ADMIN_PASS).status_code == 401
    assert login(admin_client, ADMIN_USER, "a much better pass 99").status_code == 303
