"""Database queries for categories and products (read-only, customer side).

All queries are parameterized (%s placeholders). Where a query is built from
pieces, the pieces are fixed SQL text written here; user input only ever goes
into the params list.
"""

USES = ("kitchen", "packaging", "hotel", "storage", "cleaning")
PAGE_SIZE = 24
MAX_SEARCH_LENGTH = 80

# Sort options for the product list: key -> fixed ORDER BY text.
SORTS = {
    "popular": "COALESCE(v.views, 0) DESC, p.name_en",
    "price_low": "p.bulk_only, p.price, p.name_en",
    "price_high": "p.bulk_only, p.price DESC, p.name_en",
    "newest": "p.created_at DESC, p.id DESC",
    "name": "p.name_en",
}
DEFAULT_SORT = "c.sort_order, p.name_en"

# Views in the last 30 days, joined in for "popular" sorting.
RECENT_VIEWS_JOIN = """
    LEFT JOIN (
        SELECT product_id, SUM(view_count) AS views
        FROM product_views WHERE view_date >= CURRENT_DATE - 30
        GROUP BY product_id
    ) v ON v.product_id = p.id
"""

# Columns shown on product cards and detail pages.
PRODUCT_COLUMNS = """
    p.id, p.slug, p.name_en, p.name_ne, p.description_en, p.description_ne,
    p.uses, p.size, p.material, p.unit, p.min_qty, p.price, p.price_updated_at,
    p.stock_qty, p.low_stock_threshold, p.image_path, p.bulk_only, p.is_sample,
    c.slug AS category_slug, c.name_en AS category_name_en, c.name_ne AS category_name_ne
"""


def escape_like(text: str) -> str:
    """Make % and _ in a search term match literally, not as wildcards."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_categories(conn) -> list[dict]:
    return conn.execute(
        "SELECT id, slug, name_en, name_ne, sort_order FROM categories ORDER BY sort_order, name_en"
    ).fetchall()


def categories_with_counts(conn) -> list[dict]:
    """Categories with the number of visible products in each."""
    return conn.execute(
        """SELECT c.id, c.slug, c.name_en, c.name_ne,
                  COUNT(p.id) FILTER (WHERE p.is_visible) AS product_count
           FROM categories c LEFT JOIN products p ON p.category_id = c.id
           GROUP BY c.id ORDER BY c.sort_order, c.name_en"""
    ).fetchall()


def search_products(conn, q: str = "", category: str = "", use: str = "", page: int = 1,
                    sort: str = "", in_stock: bool = False):
    """Return (products, total_count) for the product list page."""
    where = ["p.is_visible"]
    params: list = []
    if in_stock:
        where.append("p.stock_qty > 0")

    if category:
        where.append("c.slug = %s")
        params.append(category)
    if use in USES:
        where.append("%s = ANY(p.uses)")
        params.append(use)
    if q:
        pattern = "%" + escape_like(q[:MAX_SEARCH_LENGTH]) + "%"
        where.append(
            "(p.name_en ILIKE %s OR p.name_ne ILIKE %s OR p.description_en ILIKE %s"
            " OR p.material ILIKE %s OR p.size ILIKE %s)"
        )
        params += [pattern] * 5

    page = max(page, 1)
    params += [PAGE_SIZE, (page - 1) * PAGE_SIZE]

    rows = conn.execute(
        f"""
        SELECT {PRODUCT_COLUMNS}, COUNT(*) OVER () AS total_count
        FROM products p
        JOIN categories c ON c.id = p.category_id
        {RECENT_VIEWS_JOIN}
        WHERE {" AND ".join(where)}
        ORDER BY {SORTS.get(sort, DEFAULT_SORT)}
        LIMIT %s OFFSET %s
        """,
        params,
    ).fetchall()
    total = rows[0]["total_count"] if rows else 0
    return rows, total


def get_product(conn, slug: str) -> dict | None:
    """A visible product by its slug, or None."""
    return conn.execute(
        f"""
        SELECT {PRODUCT_COLUMNS}, p.category_id
        FROM products p JOIN categories c ON c.id = p.category_id
        WHERE p.slug = %s AND p.is_visible
        """,
        (slug,),
    ).fetchone()


def related_products(conn, product: dict, limit: int = 4) -> list[dict]:
    """Other visible products from the same category."""
    return conn.execute(
        f"""
        SELECT {PRODUCT_COLUMNS}
        FROM products p JOIN categories c ON c.id = p.category_id
        WHERE p.category_id = %s AND p.id <> %s AND p.is_visible
        ORDER BY p.name_en
        LIMIT %s
        """,
        (product["category_id"], product["id"], limit),
    ).fetchall()


def popular_products(conn, limit: int = 8) -> list[dict]:
    """Most viewed in the last 30 days. With no views yet, falls back to name order."""
    return conn.execute(
        f"""
        SELECT {PRODUCT_COLUMNS}
        FROM products p
        JOIN categories c ON c.id = p.category_id
        LEFT JOIN (
            SELECT product_id, SUM(view_count) AS views
            FROM product_views
            WHERE view_date >= CURRENT_DATE - 30
            GROUP BY product_id
        ) v ON v.product_id = p.id
        WHERE p.is_visible
        ORDER BY COALESCE(v.views, 0) DESC, p.name_en
        LIMIT %s
        """,
        (limit,),
    ).fetchall()


def newest_products(conn, limit: int = 4) -> list[dict]:
    return conn.execute(
        f"""SELECT {PRODUCT_COLUMNS} FROM products p JOIN categories c ON c.id = p.category_id
            WHERE p.is_visible ORDER BY p.created_at DESC, p.id DESC LIMIT %s""",
        (limit,),
    ).fetchall()


def record_view(conn, product_id: int) -> None:
    """Add 1 to today's view counter (Nepal date). No IP or visitor id is stored."""
    conn.execute(
        """
        INSERT INTO product_views (product_id, view_date, view_count)
        VALUES (%s, (now() AT TIME ZONE 'Asia/Kathmandu')::date, 1)
        ON CONFLICT (product_id, view_date)
        DO UPDATE SET view_count = product_views.view_count + 1
        """,
        (product_id,),
    )


def stock_status(product: dict) -> str:
    """'out', 'low' or 'in', used for the stock badge."""
    if product["stock_qty"] <= 0:
        return "out"
    if product["stock_qty"] <= product["low_stock_threshold"]:
        return "low"
    return "in"
