"""Customer accounts: sign up, log in, sessions, addresses and saved items.

Customers log in with their mobile number and a password. The session cookie
only holds {"id", "version", "login_at"}; everything else is read from the
database on each request, so a blocked account or a password change takes
effect at once.
"""

import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import Request

from app.db import get_conn
from app.security import DUMMY_HASH, clean_text, hash_password, normalize_phone, password_problem, verify_password

SESSION_SECONDS = 14 * 24 * 3600     # customers stay logged in for 14 days
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
CUSTOMER_PASSWORD_MIN = 8
MAX_ADDRESSES = 10
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EVENT_KEEP_DAYS = 365

# Passwords people pick first, which attackers try first. Passwords made only
# from the phone number, the shop name or these words are refused.
COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "passw0rd", "12345678a", "a12345678",
    "abc12345", "abcd1234", "1234abcd", "qwerty123", "qwerty12", "iloveyou1", "nepal123", "nepal1234",
    "kathmandu1", "kathmandu123", "admin123", "welcome1", "welcome123", "sajilo123", "sajilopack1",
    "sajilopack123", "asdf1234", "zxcv1234", "1q2w3e4r", "q1w2e3r4", "letmein1", "monkey123",
}


def weak_password(password: str, phone: str = "", name: str = "") -> bool:
    """True if the password is easy to guess for THIS customer."""
    low = password.lower()
    letters_digits = re.sub(r"[^a-z0-9]", "", low)
    if low in COMMON_PASSWORDS or letters_digits in COMMON_PASSWORDS:
        return True
    if phone and (phone in password or phone[-8:] in password):
        return True
    first_name = name.split()[0].lower() if name.strip() else ""
    if len(first_name) >= 3 and re.fullmatch(re.escape(first_name) + r"[0-9@#._-]*", low):
        return True
    return len(set(low)) < 4  # e.g. "aaaa1111"


# Columns that are safe to load for the logged-in customer (never the hash).
PUBLIC_COLUMNS = ("id, name, phone, email, business_name, is_active, must_change_password, "
                  "session_version, created_at, last_login_at")


class CustomerRequired(Exception):
    """Raised when a page needs a logged-in customer (main.py redirects to login)."""

    def __init__(self, next_path: str = "/account", change_password: bool = False):
        self.next_path = next_path
        self.change_password = change_password  # logged in, but must set a new password first


# ---------- Session ----------

def current_customer(request: Request) -> dict | None:
    """The logged-in customer, or None. Cached for the rest of the request."""
    if "session" not in request.scope:
        return None
    if hasattr(request.state, "customer"):
        return request.state.customer
    customer = None
    data = request.session.get("customer")
    if isinstance(data, dict) and time.time() - data.get("login_at", 0) <= SESSION_SECONDS:
        with get_conn() as conn:
            row = conn.execute(f"SELECT {PUBLIC_COLUMNS} FROM customers WHERE id = %s",
                               (data.get("id"),)).fetchone()
        # A changed session_version (password change, logout everywhere, reset
        # by the shop) or a blocked account ends the session.
        if row and row["is_active"] and row["session_version"] == data.get("version"):
            customer = row
    if customer is None and data is not None:
        request.session.pop("customer", None)
    request.state.customer = customer
    return customer


def require_customer(request: Request, allow_password_change: bool = False) -> dict:
    """Use at the top of every page that needs a logged-in customer."""
    customer = current_customer(request)
    if customer is None:
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise CustomerRequired(path if request.method == "GET" else "/account")
    if customer["must_change_password"] and not allow_password_change:
        raise CustomerRequired("/account/password", change_password=True)
    return customer


def start_session(request: Request, customer: dict) -> None:
    """Log in. The cart and language stay; the CSRF token is renewed."""
    request.session.pop("csrf", None)
    request.session.pop("admin", None)
    request.session["customer"] = {
        "id": customer["id"], "version": customer["session_version"], "login_at": int(time.time()),
    }
    if hasattr(request.state, "customer"):
        del request.state.customer  # reload on next use


def end_session(request: Request) -> None:
    """Log out on this device. The whole session is cleared (shared computers)."""
    request.session.clear()


def end_all_sessions(conn, customer_id: int) -> dict:
    """Log out every device. Returns the fresh row so the caller can keep THIS
    device logged in with start_session()."""
    with conn.transaction():
        row = conn.execute(
            f"UPDATE customers SET session_version = session_version + 1 WHERE id = %s RETURNING {PUBLIC_COLUMNS}",
            (customer_id,)).fetchone()
        log_event(conn, customer_id, "logout_everywhere")
    return row


# ---------- Account activity ----------

def log_event(conn, customer_id: int, event: str, by_shop: str = "") -> None:
    """Record what happened to an account (no IP, phone or password is stored).
    Old rows are trimmed here, so the table never grows without limit."""
    conn.execute("INSERT INTO account_events (customer_id, event, by_shop) VALUES (%s, %s, %s)",
                 (customer_id, event, by_shop[:40]))
    conn.execute("DELETE FROM account_events WHERE customer_id = %s AND created_at < now() - make_interval(days => %s)",
                 (customer_id, EVENT_KEEP_DAYS))


def recent_events(conn, customer_id: int, limit: int = 12) -> list[dict]:
    return conn.execute(
        "SELECT event, by_shop, created_at FROM account_events WHERE customer_id = %s "
        "ORDER BY created_at DESC, id DESC LIMIT %s", (customer_id, limit)).fetchall()


def export_data(conn, customer_id: int) -> dict:
    """Everything the shop keeps about this customer, for "Download my data".
    Never includes the password hash or internal security counters."""
    profile = conn.execute(
        "SELECT name, phone, email, business_name, created_at, last_login_at FROM customers WHERE id = %s",
        (customer_id,)).fetchone()
    order_rows = conn.execute(
        """SELECT id, code, status, customer_name, phone, address, landmark, delivery_area_name, note,
                  subtotal, delivery_fee, total, created_at
           FROM orders WHERE customer_id = %s ORDER BY created_at DESC""", (customer_id,)).fetchall()
    items = {}
    if order_rows:
        for item in conn.execute(
                """SELECT order_id, product_name, unit, unit_price, quantity, line_total FROM order_items
                   WHERE order_id = ANY(%s) ORDER BY id""", ([o["id"] for o in order_rows],)).fetchall():
            items.setdefault(item.pop("order_id"), []).append(item)
    orders_out = []
    for o in order_rows:
        o = dict(o)
        o["items"] = items.get(o.pop("id"), [])
        orders_out.append(o)
    return {
        "about": "Your data at Sajilo Pack. Your password is stored only as a one-way hash and is not included.",
        "exported_at": datetime.now(timezone.utc),
        "profile": profile,
        "addresses": [{k: a[k] for k in ("label", "recipient", "phone", "address", "landmark", "area_name_en", "is_default")}
                      for a in addresses(conn, customer_id)],
        "saved_products": [p["name_en"] for p in saved_products(conn, customer_id)],
        "orders": orders_out,
        "account_activity": recent_events(conn, customer_id, limit=200),
    }


# ---------- Sign up / log in ----------

def validate_signup(form) -> tuple[dict, dict]:
    """Check the sign-up form. Returns (clean values, errors as translation keys)."""
    values = {
        "name": clean_text(form.get("name"), 80),
        "phone_raw": clean_text(form.get("phone"), 20),
        "email": clean_text(form.get("email"), 120).lower(),
        "business_name": clean_text(form.get("business_name"), 120),
    }
    password = str(form.get("password", ""))[:200]
    confirm = str(form.get("confirm", ""))[:200]
    errors = {}
    if len(values["name"]) < 2:
        errors["name"] = "checkout.err_name"
    values["phone"] = normalize_phone(values["phone_raw"]) or ""
    if not values["phone"]:
        errors["phone"] = "checkout.err_phone"
    if values["email"] and not EMAIL_PATTERN.match(values["email"]):
        errors["email"] = "account.err_email"
    if password_problem(password, min_length=CUSTOMER_PASSWORD_MIN):
        errors["password"] = "account.err_password"
    elif weak_password(password, values["phone"], values["name"]):
        errors["password"] = "account.err_password_weak"
    elif password != confirm:
        errors["confirm"] = "account.err_confirm"
    if form.get("agree") != "on":
        errors["agree"] = "account.err_agree"
    values["password"] = password
    return values, errors


def create_customer(conn, values: dict) -> dict | None:
    """Create the account. Returns None if the phone number is already registered."""
    with conn.transaction():
        row = conn.execute(
            f"""INSERT INTO customers (name, phone, email, business_name, password_hash)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (phone) DO NOTHING
                RETURNING {PUBLIC_COLUMNS}""",
            (values["name"], values["phone"], values["email"], values["business_name"],
             hash_password(values["password"])),
        ).fetchone()
        if row:
            log_event(conn, row["id"], "signup")
    return row


def attempt_login(conn, phone: str | None, password: str) -> dict | None:
    """Check a login. Returns the customer, or None (same answer for every failure)."""
    row = None
    if phone:
        row = conn.execute(
            f"SELECT {PUBLIC_COLUMNS}, password_hash, failed_logins, locked_until FROM customers WHERE phone = %s",
            (phone,)).fetchone()
    now = datetime.now(timezone.utc)
    if row is None or not row["is_active"] or (row["locked_until"] and row["locked_until"] > now):
        verify_password(password, DUMMY_HASH)  # same time cost as a real check
        return None
    if not verify_password(password, row["password_hash"]):
        failed = row["failed_logins"] + 1
        locked_until = now + timedelta(minutes=LOCK_MINUTES) if failed >= MAX_FAILED_LOGINS else None
        with conn.transaction():
            conn.execute("UPDATE customers SET failed_logins = %s, locked_until = %s WHERE id = %s",
                         (0 if locked_until else failed, locked_until, row["id"]))
            log_event(conn, row["id"], "locked" if locked_until else "login_failed")
        return None
    with conn.transaction():
        # Failed attempts since the last good login: shown to the customer once.
        row["failed_since_last"] = conn.execute(
            """SELECT COUNT(*) AS n FROM account_events
               WHERE customer_id = %s AND event IN ('login_failed', 'locked')
                 AND created_at > COALESCE(%s, '-infinity'::timestamptz)""",
            (row["id"], row["last_login_at"])).fetchone()["n"]
        conn.execute("UPDATE customers SET failed_logins = 0, locked_until = NULL, last_login_at = now() "
                     "WHERE id = %s", (row["id"],))
        log_event(conn, row["id"], "login")
    return row


def change_password(conn, customer_id: int, new_password: str) -> None:
    """New password; every other session (other phones, computers) is logged out."""
    with conn.transaction():
        conn.execute(
            """UPDATE customers SET password_hash = %s, must_change_password = FALSE,
                   session_version = session_version + 1 WHERE id = %s""",
            (hash_password(new_password), customer_id))
        log_event(conn, customer_id, "password_changed")


def reset_password_by_shop(conn, customer_id: int, by_shop: str = "shop") -> str:
    """The shop resets a forgotten password: returns a one-time password to tell
    the customer by phone. They must choose a new one after logging in."""
    temp = "-".join(secrets.token_hex(2) for _ in range(3))  # e.g. 4f2a-9c1e-07bd
    with conn.transaction():
        conn.execute(
            """UPDATE customers SET password_hash = %s, must_change_password = TRUE,
                   failed_logins = 0, locked_until = NULL,
                   session_version = session_version + 1 WHERE id = %s""",
            (hash_password(temp), customer_id))
        log_event(conn, customer_id, "password_reset", by_shop)
    return temp


def delete_account(conn, customer_id: int) -> None:
    """Delete the account, its addresses and saved items. Past orders stay with
    the shop (needed for its records) but are no longer linked to the account."""
    with conn.transaction():
        conn.execute("DELETE FROM customers WHERE id = %s", (customer_id,))


# ---------- Addresses ----------

def addresses(conn, customer_id: int) -> list[dict]:
    return conn.execute(
        """SELECT a.*, d.name_en AS area_name_en, d.name_ne AS area_name_ne, d.fee AS area_fee,
                  COALESCE(d.is_active, FALSE) AS area_active
           FROM customer_addresses a LEFT JOIN delivery_areas d ON d.id = a.area_id
           WHERE a.customer_id = %s ORDER BY a.is_default DESC, a.id""",
        (customer_id,)).fetchall()


def get_address(conn, customer_id: int, address_id: int) -> dict | None:
    """Only ever returns an address that belongs to this customer."""
    return conn.execute("SELECT * FROM customer_addresses WHERE id = %s AND customer_id = %s",
                        (address_id, customer_id)).fetchone()


def validate_address(form, areas: list[dict]) -> tuple[dict, dict]:
    values = {
        "label": clean_text(form.get("label"), 40),
        "recipient": clean_text(form.get("recipient"), 80),
        "phone_raw": clean_text(form.get("phone"), 20),
        "address": clean_text(form.get("address"), 300),
        "landmark": clean_text(form.get("landmark"), 150),
        "area": clean_text(form.get("area"), 10),
        "is_default": form.get("is_default") == "on",
    }
    errors = {}
    if len(values["recipient"]) < 2:
        errors["recipient"] = "checkout.err_name"
    values["phone"] = normalize_phone(values["phone_raw"]) or ""
    if not values["phone"]:
        errors["phone"] = "checkout.err_phone"
    if len(values["address"]) < 5:
        errors["address"] = "checkout.err_address"
    area_id = int(values["area"]) if values["area"].isdigit() else 0
    values["area_id"] = area_id if any(a["id"] == area_id for a in areas) else None
    if values["area_id"] is None:
        errors["area"] = "checkout.err_area"
    return values, errors


def save_address(conn, customer_id: int, values: dict, address_id: int | None = None) -> int | None:
    """Add or update an address. Returns its id (None if the limit is reached)."""
    with conn.transaction():
        count = conn.execute("SELECT COUNT(*) AS n FROM customer_addresses WHERE customer_id = %s",
                             (customer_id,)).fetchone()["n"]
        make_default = values["is_default"] or count == 0
        if make_default:
            conn.execute("UPDATE customer_addresses SET is_default = FALSE WHERE customer_id = %s", (customer_id,))
        params = (values["label"], values["recipient"], values["phone"], values["area_id"],
                  values["address"], values["landmark"])
        if address_id:
            conn.execute(
                """UPDATE customer_addresses SET label = %s, recipient = %s, phone = %s, area_id = %s,
                       address = %s, landmark = %s, is_default = is_default OR %s
                   WHERE id = %s AND customer_id = %s""",
                (*params, make_default, address_id, customer_id))
            return address_id
        if count >= MAX_ADDRESSES:
            return None
        return conn.execute(
            """INSERT INTO customer_addresses (label, recipient, phone, area_id, address, landmark,
                   is_default, customer_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (*params, make_default, customer_id)).fetchone()["id"]


def delete_address(conn, customer_id: int, address_id: int) -> None:
    with conn.transaction():
        row = conn.execute("DELETE FROM customer_addresses WHERE id = %s AND customer_id = %s RETURNING is_default",
                           (address_id, customer_id)).fetchone()
        if row and row["is_default"]:  # keep one default address if any are left
            conn.execute(
                """UPDATE customer_addresses SET is_default = TRUE WHERE id = (
                       SELECT id FROM customer_addresses WHERE customer_id = %s ORDER BY id LIMIT 1)""",
                (customer_id,))


def set_default_address(conn, customer_id: int, address_id: int) -> None:
    with conn.transaction():
        if get_address(conn, customer_id, address_id):
            conn.execute("UPDATE customer_addresses SET is_default = (id = %s) WHERE customer_id = %s",
                         (address_id, customer_id))


# ---------- Saved items ----------

def saved_ids(conn, customer_id: int) -> set[int]:
    rows = conn.execute("SELECT product_id FROM saved_items WHERE customer_id = %s", (customer_id,)).fetchall()
    return {r["product_id"] for r in rows}


def toggle_saved(conn, customer_id: int, product_id: int) -> bool:
    """Save or unsave a product. Returns True if it is now saved."""
    with conn.transaction():
        removed = conn.execute("DELETE FROM saved_items WHERE customer_id = %s AND product_id = %s RETURNING 1",
                               (customer_id, product_id)).fetchone()
        if removed:
            return False
        exists = conn.execute("SELECT 1 FROM products WHERE id = %s AND is_visible", (product_id,)).fetchone()
        if not exists:
            return False
        conn.execute("INSERT INTO saved_items (customer_id, product_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                     (customer_id, product_id))
        return True


def saved_products(conn, customer_id: int) -> list[dict]:
    return conn.execute(
        """SELECT p.*, c.slug AS category_slug, c.name_en AS category_name_en, c.name_ne AS category_name_ne
           FROM saved_items s JOIN products p ON p.id = s.product_id JOIN categories c ON c.id = p.category_id
           WHERE s.customer_id = %s AND p.is_visible ORDER BY s.created_at DESC""",
        (customer_id,)).fetchall()


# ---------- Orders ----------

def order_stats(conn, customer_id: int) -> dict:
    return conn.execute(
        """SELECT COUNT(*) AS orders,
                  COUNT(*) FILTER (WHERE status IN ('new', 'confirmed', 'out_for_delivery')) AS active,
                  COALESCE(SUM(total) FILTER (WHERE status <> 'cancelled'), 0) AS spent
           FROM orders WHERE customer_id = %s""", (customer_id,)).fetchone()


def customer_orders(conn, customer_id: int, limit: int = 100) -> list[dict]:
    return conn.execute(
        """SELECT o.*, (SELECT COUNT(*) FROM order_items oi WHERE oi.order_id = o.id) AS item_count
           FROM orders o WHERE o.customer_id = %s ORDER BY o.id DESC LIMIT %s""",
        (customer_id, limit)).fetchall()
