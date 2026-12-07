"""Placing orders, looking them up, and changing their status."""

import secrets

import psycopg

STATUSES = ("new", "confirmed", "out_for_delivery", "delivered", "cancelled")
# Steps shown on the customer's tracking timeline.
TIMELINE = ("new", "confirmed", "out_for_delivery", "delivered")

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L mix-ups


def new_code() -> str:
    return "SP-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


class OrderError(Exception):
    """Raised when stock changed between the cart and placing the order."""


class DuplicateOrder(Exception):
    """This checkout key was already used: the order exists (nothing was changed)."""


def find_by_key(conn, customer_id: int, order_key: str | None) -> str | None:
    """The code of the order placed with this one-time checkout key, if any."""
    if not order_key:
        return None
    row = conn.execute("SELECT code FROM orders WHERE customer_id = %s AND order_key = %s",
                       (customer_id, order_key)).fetchone()
    return row["code"] if row else None


def place(conn, customer: dict, raw_cart: dict[int, int], area: dict, min_order: int, free_over: int) -> str:
    """Create the order in ONE transaction and return its code.

    Products are locked (FOR UPDATE) and prices/stock re-read here, so two
    customers cannot buy the last item twice, and browser prices are never used.
    """
    try:
        return _place(conn, customer, raw_cart, area, min_order, free_over)
    except psycopg.errors.UniqueViolation as error:
        # The whole transaction was rolled back (stock untouched).
        if "idx_orders_customer_key" in str(error):
            raise DuplicateOrder() from None
        raise


def _place(conn, customer: dict, raw_cart: dict[int, int], area: dict, min_order: int, free_over: int) -> str:
    from app.site_settings import delivery_fee

    with conn.transaction():
        rows = conn.execute(
            """SELECT id, name_en, unit, price, min_qty, stock_qty, bulk_only, is_visible
               FROM products WHERE id = ANY(%s) ORDER BY id FOR UPDATE""",
            (list(raw_cart.keys()),),
        ).fetchall()
        products = {row["id"]: row for row in rows}

        items = []
        for product_id, qty in raw_cart.items():
            p = products.get(product_id)
            if not p or not p["is_visible"] or p["bulk_only"]:
                raise OrderError("unavailable")
            if qty < p["min_qty"] or qty > p["stock_qty"]:
                raise OrderError("stock")
            items.append((p, qty))
        if not items:
            raise OrderError("empty")

        subtotal = sum(p["price"] * qty for p, qty in items)
        if min_order > 0 and subtotal < min_order:
            raise OrderError("minimum")
        fee = delivery_fee(area["fee"], subtotal, free_over)

        for _ in range(5):  # retry in the (very rare) case of a duplicate code
            code = new_code()
            exists = conn.execute("SELECT 1 FROM orders WHERE code = %s", (code,)).fetchone()
            if not exists:
                break
        order = conn.execute(
            """INSERT INTO orders (code, customer_name, phone, address, landmark,
                   delivery_area_id, delivery_area_name, note, subtotal, delivery_fee, total, customer_id,
                   order_key)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (code, customer["name"], customer["phone"], customer["address"], customer["landmark"],
             area["id"], area["name_en"], customer["note"], subtotal, fee, subtotal + fee,
             customer.get("customer_id"), customer.get("order_key") or None),
        ).fetchone()

        for p, qty in items:
            conn.execute(
                """INSERT INTO order_items (order_id, product_id, product_name, unit,
                       unit_price, quantity, line_total)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (order["id"], p["id"], p["name_en"], p["unit"], p["price"], qty, p["price"] * qty),
            )
            conn.execute(
                "UPDATE products SET stock_qty = stock_qty - %s, updated_at = now() WHERE id = %s",
                (qty, p["id"]),
            )
    return code


def get_by_code(conn, code: str) -> dict | None:
    return conn.execute("SELECT * FROM orders WHERE code = %s", (code,)).fetchone()


def lookup(conn, code: str, phone: str) -> dict | None:
    """Customer lookup: needs BOTH the order code and the phone number."""
    if not code or not phone:
        return None
    return conn.execute(
        "SELECT * FROM orders WHERE code = %s AND phone = %s", (code, phone)
    ).fetchone()


def items(conn, order_id: int) -> list[dict]:
    return conn.execute(
        """SELECT oi.*, p.slug, p.image_path, c.slug AS category_slug
           FROM order_items oi
           LEFT JOIN products p ON p.id = oi.product_id
           LEFT JOIN categories c ON c.id = p.category_id
           WHERE oi.order_id = %s ORDER BY oi.id""",
        (order_id,),
    ).fetchall()


def change_status(conn, order_id: int, new_status: str) -> bool:
    """Change status. Cancelling puts the stock back; un-cancelling takes it again."""
    if new_status not in STATUSES:
        return False
    with conn.transaction():
        order = conn.execute(
            "SELECT id, status FROM orders WHERE id = %s FOR UPDATE", (order_id,)
        ).fetchone()
        if not order or order["status"] == new_status:
            return bool(order)
        if new_status == "cancelled":
            sign = 1      # return items to stock
        elif order["status"] == "cancelled":
            sign = -1     # order revived: take items again
        else:
            sign = 0
        if sign:
            conn.execute(
                """UPDATE products p SET stock_qty = GREATEST(p.stock_qty + %s * oi.quantity, 0)
                   FROM order_items oi WHERE oi.order_id = %s AND oi.product_id = p.id""",
                (sign, order_id),
            )
        conn.execute(
            "UPDATE orders SET status = %s, updated_at = now() WHERE id = %s",
            (new_status, order_id),
        )
    return True


def cancel_by_customer(conn, order_id: int, customer_id: int) -> bool:
    """A customer may cancel their own order only while it is still 'new'
    (before the shop confirmed it). Stock goes back."""
    with conn.transaction():
        order = conn.execute(
            "SELECT status FROM orders WHERE id = %s AND customer_id = %s FOR UPDATE",
            (order_id, customer_id)).fetchone()
        if not order or order["status"] != "new":
            return False
        change_status(conn, order_id, "cancelled")
        conn.execute("UPDATE orders SET cancelled_by_customer = TRUE WHERE id = %s", (order_id,))
    return True


def delete_older_than(conn, days: int) -> int:
    """Privacy: delete orders (and their items) older than `days` days."""
    with conn.transaction():
        return conn.execute(
            "DELETE FROM orders WHERE created_at < now() - make_interval(days => %s)", (days,)
        ).rowcount
