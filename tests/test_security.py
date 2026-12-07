"""Security: headers, CSRF/Origin, body size, XSS escaping, CSV injection,
image uploads, login lockout, admin access."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import images
from app.main import app
from app.routes.admin import csv_safe
from app.security import hash_password, normalize_phone
from tests.conftest import ADMIN_PASS, ADMIN_USER, get_csrf, product_id

PUBLIC_PAGES = ["/", "/products", "/kits", "/bulk", "/cart", "/order-status", "/about", "/delivery",
                "/privacy", "/terms", "/contact", "/products/sample-bucket", "/robots.txt", "/sitemap.xml"]


# ---------- Headers ----------

@pytest.mark.parametrize("path", ["/", "/products", "/admin/login", "/no-such-page"])
def test_security_headers(client, sample_db, path):
    headers = client.get(path).headers
    csp = headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "permissions-policy" in headers


def test_private_pages_not_cached(client, sample_db):
    for path in ("/cart", "/checkout", "/admin/login", "/order-status"):
        assert client.get(path).headers.get("cache-control") == "no-store", path


def test_session_cookie_flags(client, sample_db):
    response = client.get("/")
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie


def test_api_docs_are_off(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_error_pages_hide_details(client, sample_db):
    response = client.get("/products/does-not-exist")
    assert response.status_code == 404
    assert "Traceback" not in response.text


# ---------- Forms ----------

def test_referer_from_other_site_rejected(client, sample_db):
    token = get_csrf(client)
    response = client.post("/cart/add", data={"csrf_token": token, "product_id": 1},
                           headers={"Referer": "https://evil.example/page"})
    assert response.status_code == 403


def test_same_origin_post_accepted(client, sample_db):
    token = get_csrf(client)
    response = client.post("/cart/add", data={"csrf_token": token, "product_id": product_id(sample_db, "sample-bucket")},
                           headers={"Origin": "http://testserver"}, follow_redirects=False)
    assert response.status_code == 303


def test_body_too_large(client, sample_db):
    token = get_csrf(client)
    response = client.post("/bulk", data={"csrf_token": token, "needs": "x" * (7 * 1024 * 1024)})
    assert response.status_code == 413


def test_phone_validation():
    assert normalize_phone("9841234567") == "9841234567"
    assert normalize_phone("+977-9761234567") == "9761234567"
    assert normalize_phone("977 980 123 4567") == "9801234567"
    for bad in ("", "984123456", "1234567890", "9541234567", "98412345678", "phone"):
        assert normalize_phone(bad) is None, bad


# ---------- XSS ----------

def test_product_name_with_script_is_escaped(admin_client, sample_db):
    token = get_csrf(admin_client, "/admin/products/new")
    category = sample_db.execute("SELECT id FROM categories LIMIT 1").fetchone()["id"]
    response = admin_client.post("/admin/products/new", data={
        "csrf_token": token, "name_en": "<script>alert(1)</script>", "category_id": category,
        "min_qty": 1, "price": 100, "stock_qty": 5, "low_stock_threshold": 1, "is_visible": "on"},
        follow_redirects=False)
    assert response.status_code == 303
    slug = sample_db.execute("SELECT slug FROM products WHERE name_en LIKE '<script>%'").fetchone()["slug"]
    for path in ("/products", f"/products/{slug}", "/admin/products"):
        html = admin_client.get(path).text
        assert "<script>alert(1)</script>" not in html, path
        assert "&lt;script&gt;" in html, path


def test_json_ld_cannot_break_out(admin_client, sample_db):
    with sample_db.transaction():
        sample_db.execute("UPDATE products SET name_en = '</script><b>x' WHERE slug = 'sample-bucket'")
    html = admin_client.get("/products/sample-bucket").text
    assert "</script><b>x" not in html


# ---------- CSV export ----------

def test_csv_safe():
    assert csv_safe("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    for start in ("+", "-", "@", "\t", "\r"):
        assert csv_safe(start + "1").startswith("'")
    assert csv_safe("Ram") == "Ram"
    assert csv_safe(500) == "500"


def test_csv_export_neutralises_formulas(admin_client, sample_db):
    from tests.test_cart_checkout import add, checkout

    shopper = TestClient(app)
    with shopper:
        token = get_csrf(shopper)
        add(shopper, token, product_id(sample_db, "sample-bucket"), 2)
        assert checkout(shopper, sample_db, name="=cmd|' /C calc'!A0").status_code == 303
    response = admin_client.get("/admin/orders.csv")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert "'=cmd" in response.text
    assert ",=cmd" not in response.text


# ---------- Images ----------

def make_image(fmt="JPEG", size=(1600, 900), exif=True) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", size, (10, 120, 110))
    extra = {}
    if exif:
        data = Image.Exif()
        data[0x010F] = "SecretCameraMaker"  # Make
        extra["exif"] = data.tobytes()
    image.save(buffer, fmt, **extra)
    return buffer.getvalue()


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "UPLOAD_DIR", tmp_path)
    return tmp_path


def test_real_image_is_reencoded_without_exif(upload_dir):
    name = images.save_product_image(make_image())
    big, small = upload_dir / f"{name}.webp", upload_dir / f"{name}-sm.webp"
    assert big.exists() and small.exists()
    with Image.open(big) as out:
        assert out.format == "WEBP" and max(out.size) <= 1200
        assert "SecretCameraMaker" not in str(out.getexif())
    assert b"SecretCameraMaker" not in big.read_bytes()
    images.delete_product_image(name)
    assert not big.exists()


@pytest.mark.parametrize("data", [
    b"<?php echo 'hi'; ?>",
    b"GIF89a" + b"\x00" * 100,
    b"\xff\xd8\xff" + b"not really a jpeg" * 10,
    b"",
])
def test_fake_images_rejected(upload_dir, data):
    with pytest.raises(images.ImageError):
        images.save_product_image(data)
    assert list(upload_dir.iterdir()) == []


def test_too_big_file_rejected(upload_dir):
    with pytest.raises(images.ImageError):
        images.save_product_image(b"\xff" * (images.MAX_BYTES + 1))


def test_upload_through_admin_form(admin_client, sample_db, upload_dir):
    pid = product_id(sample_db, "sample-bucket")
    token = get_csrf(admin_client, f"/admin/products/{pid}")
    product = sample_db.execute("SELECT * FROM products WHERE id = %s", (pid,)).fetchone()
    form = {"csrf_token": token, "name_en": product["name_en"], "category_id": product["category_id"],
            "min_qty": 1, "price": product["price"], "stock_qty": 10, "low_stock_threshold": 1,
            "is_visible": "on"}
    bad = admin_client.post(f"/admin/products/{pid}", data=form,
                            files={"photo": ("evil.jpg", b"<script>x</script>", "image/jpeg")})
    assert bad.status_code == 400
    good = admin_client.post(f"/admin/products/{pid}", data=form,
                             files={"photo": ("p.png", make_image("PNG", exif=False), "image/png")},
                             follow_redirects=False)
    assert good.status_code == 303
    name = sample_db.execute("SELECT image_path FROM products WHERE id = %s", (pid,)).fetchone()["image_path"]
    assert name and (upload_dir / f"{name}.webp").exists()


# ---------- Admin login ----------

def login(client, username, password):
    token = get_csrf(client, "/admin/login")
    return client.post("/admin/login", data={"csrf_token": token, "username": username, "password": password},
                       follow_redirects=False)


@pytest.fixture
def admin_user(sample_db):
    with sample_db.transaction():
        sample_db.execute("INSERT INTO admins (username, password_hash) VALUES (%s, %s)",
                          (ADMIN_USER, hash_password(ADMIN_PASS)))


ADMIN_PAGES = ["/admin", "/admin/products", "/admin/products/new", "/admin/orders", "/admin/orders.csv",
               "/admin/inquiries", "/admin/kits", "/admin/kits/new", "/admin/analytics", "/admin/settings",
               "/admin/password"]


@pytest.mark.parametrize("path", ADMIN_PAGES)
def test_admin_pages_need_login(client, sample_db, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


def test_admin_post_needs_login(client, sample_db):
    token = get_csrf(client)
    response = client.post("/admin/settings", data={"csrf_token": token}, follow_redirects=False)
    assert response.headers["location"] == "/admin/login"


def test_same_message_for_every_login_failure(client, admin_user):
    wrong_user = login(client, "nobody", ADMIN_PASS)
    wrong_pass = login(client, ADMIN_USER, "wrong password 1")
    assert wrong_user.status_code == wrong_pass.status_code == 401
    message = "Wrong username or password, or too many attempts"
    assert message in wrong_user.text and message in wrong_pass.text


def test_lockout_after_five_failures(client, admin_user, sample_db):
    for _ in range(5):
        assert login(client, ADMIN_USER, "wrong password 1").status_code == 401
    # Even the right password is refused while locked, with the same message.
    locked = login(client, ADMIN_USER, ADMIN_PASS)
    assert locked.status_code == 401
    assert "Wrong username or password" in locked.text
    with sample_db.transaction():
        sample_db.execute("UPDATE admins SET locked_until = now() - interval '1 second'")
    assert login(client, ADMIN_USER, ADMIN_PASS).status_code == 303


def test_login_rate_limit(client, admin_user):
    codes = [login(client, f"user{i}", "x").status_code for i in range(12)]
    assert 429 in codes


def test_password_is_hashed(admin_user, sample_db):
    stored = sample_db.execute("SELECT password_hash FROM admins").fetchone()["password_hash"]
    assert ADMIN_PASS not in stored and stored.startswith("scrypt$")


def test_logout_kills_old_cookies(admin_client):
    old_cookie = admin_client.cookies.get("sp_session")
    token = get_csrf(admin_client, "/admin")
    admin_client.post("/admin/logout", data={"csrf_token": token})
    with TestClient(app) as thief:
        thief.cookies.set("sp_session", old_cookie)
        response = thief.get("/admin", follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == "/admin/login"


def test_session_expires(admin_client):
    import app.auth as auth

    original = auth.SESSION_SECONDS
    auth.SESSION_SECONDS = -1
    try:
        assert admin_client.get("/admin", follow_redirects=False).status_code == 303
    finally:
        auth.SESSION_SECONDS = original
