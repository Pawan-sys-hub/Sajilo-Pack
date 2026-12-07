"""Shopping cart.

The browser's session only stores {product_id: quantity}. Every price,
total, delivery fee and stock check is worked out here FROM THE DATABASE,
so changing anything in the browser cannot change what the customer pays.
"""

from fastapi import Request

from app import site_settings

MAX_LINES = 50          # different products in one cart
MAX_QTY = 10_000        # per product


def get_raw(request: Request) -> dict[int, int]:
    """Cart from the session, cleaned: {product_id: qty}."""
    raw = request.session.get("cart", {})
    cart = {}
    if isinstance(raw, dict):
        for key, qty in raw.items():
            if str(key).isdigit() and isinstance(qty, int) and 0 < qty <= MAX_QTY:
                cart[int(key)] = qty
    return cart


def save_raw(request: Request, cart: dict[int, int]) -> None:
    request.session["cart"] = {str(pid): qty for pid, qty in cart.items() if qty > 0}


def count_items(request: Request) -> int:
    """Number of different products (shown on the cart badge)."""
    return len(get_raw(request))


def _load_products(conn, ids) -> dict[int, dict]:
    if not ids:
        return {}
    rows = conn.execute(
        """SELECT p.id, p.slug, p.name_en, p.name_ne, p.unit, p.size, p.price, p.min_qty,
                  p.stock_qty, p.bulk_only, p.is_visible, p.image_path, p.is_sample,
                  c.slug AS category_slug
           FROM products p JOIN categories c ON c.id = p.category_id
           WHERE p.id = ANY(%s)""",
        (list(ids),),
    ).fetchall()
    return {row["id"]: row for row in rows}


def can_buy(product: dict | None) -> bool:
    return bool(product and product["is_visible"] and not product["bulk_only"] and product["stock_qty"] > 0)


def add(conn, request: Request, product_id: int, qty: int) -> tuple[bool, str]:
    """Add qty of a product. Returns (ok, message_key).
    The quantity is raised to the minimum and capped at the stock."""
    product = _load_products(conn, [product_id]).get(product_id)
    if not can_buy(product):
        return False, "cart.msg_unavailable"
    cart = get_raw(request)
    if product_id not in cart and len(cart) >= MAX_LINES:
        return False, "cart.msg_too_many"
    new_qty = min(cart.get(product_id, 0) + max(qty, 1), MAX_QTY)
    new_qty = max(new_qty, product["min_qty"])
    message = "cart.msg_added"
    if new_qty > product["stock_qty"]:
        new_qty = product["stock_qty"]
        message = "cart.msg_limited"
        if new_qty < product["min_qty"]:
            return False, "cart.msg_unavailable"
    cart[product_id] = new_qty
    save_raw(request, cart)
    return True, message


def set_qty(request: Request, product_id: int, qty: int) -> None:
    """Change a quantity (0 removes). Limits are applied when the cart is built."""
    cart = get_raw(request)
    if qty <= 0:
        cart.pop(product_id, None)
    elif product_id in cart:
        cart[product_id] = min(qty, MAX_QTY)
    save_raw(request, cart)


def build(conn, raw: dict[int, int], area_id: int | None = None) -> dict:
    """Work out the full cart from the database.

    Returns lines, subtotal, delivery fee, total and a list of problems
    (out of stock, below minimum, ...). Unavailable products are dropped.
    """
    settings = site_settings.get_all(conn)
    products = _load_products(conn, raw.keys())
    lines, problems = [], []

    for product_id, qty in raw.items():
        product = products.get(product_id)
        if not can_buy(product):
            problems.append({"key": "cart.problem_gone", "name_en": product["name_en"] if product else "", "product": product})
            continue
        line_problem = None
        if qty < product["min_qty"]:
            line_problem = "cart.problem_min"
        elif qty > product["stock_qty"]:
            line_problem = "cart.problem_stock"
        lines.append({
            "product": product,
            "qty": qty,
            "unit_price": product["price"],
            "line_total": product["price"] * qty,
            "problem": line_problem,
        })

    subtotal = sum(line["line_total"] for line in lines)
    min_order = settings["min_order"]
    free_over = settings["free_delivery_over"]

    area = None
    if area_id is not None:
        area = next((a for a in site_settings.delivery_areas(conn) if a["id"] == area_id), None)
    fee = site_settings.delivery_fee(area["fee"], subtotal, free_over) if area else None

    return {
        "lines": lines,
        "problems": problems,
        "subtotal": subtotal,
        "min_order": min_order,
        "below_minimum": min_order > 0 and subtotal < min_order,
        "short_of_minimum": max(min_order - subtotal, 0),
        "free_over": free_over,
        "free_delivery": free_over > 0 and subtotal >= free_over,
        "short_of_free": max(free_over - subtotal, 0) if free_over > 0 else 0,
        "area": area,
        "delivery_fee": fee,
        "total": subtotal + (fee or 0),
        "has_line_problems": any(line["problem"] for line in lines),
    }
