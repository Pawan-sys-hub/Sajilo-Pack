"""Starter kits: ready-made bundles of products (managed in the admin panel)."""


def list_kits(conn, visible_only: bool = True) -> list[dict]:
    """Kits with their items and today's total price (from the database)."""
    sql = "SELECT * FROM kits"
    if visible_only:
        sql += " WHERE is_visible"
    kits = conn.execute(sql + " ORDER BY sort_order, name_en").fetchall()
    for kit in kits:
        kit["items"] = kit_items(conn, kit["id"])
        buyable = [i for i in kit["items"] if i["buyable"]]
        kit["total"] = sum(i["price"] * i["kit_qty"] for i in buyable)
        kit["all_available"] = len(buyable) == len(kit["items"]) and bool(buyable)
    return kits


def kit_items(conn, kit_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT p.id, p.slug, p.name_en, p.name_ne, p.unit, p.price, p.min_qty, p.stock_qty,
                  p.is_visible, p.bulk_only, p.image_path, c.slug AS category_slug,
                  ki.quantity AS kit_qty
           FROM kit_items ki
           JOIN products p ON p.id = ki.product_id
           JOIN categories c ON c.id = p.category_id
           WHERE ki.kit_id = %s ORDER BY p.name_en""",
        (kit_id,),
    ).fetchall()
    for row in rows:
        row["kit_qty"] = max(row["kit_qty"], row["min_qty"])
        row["buyable"] = (row["is_visible"] and not row["bulk_only"]
                          and row["stock_qty"] >= row["kit_qty"])
    return rows


def get_kit(conn, kit_id: int) -> dict | None:
    return conn.execute("SELECT * FROM kits WHERE id = %s", (kit_id,)).fetchone()


def save_kit(conn, kit_id: int | None, data: dict, items: list[tuple[int, int]]) -> int:
    """Create or update a kit and replace its items, in one transaction."""
    with conn.transaction():
        if kit_id is None:
            kit_id = conn.execute(
                """INSERT INTO kits (slug, name_en, name_ne, description_en, description_ne,
                       is_visible, sort_order)
                   VALUES (%(slug)s, %(name_en)s, %(name_ne)s, %(description_en)s,
                       %(description_ne)s, %(is_visible)s, %(sort_order)s) RETURNING id""",
                data,
            ).fetchone()["id"]
        else:
            conn.execute(
                """UPDATE kits SET slug = %(slug)s, name_en = %(name_en)s, name_ne = %(name_ne)s,
                       description_en = %(description_en)s, description_ne = %(description_ne)s,
                       is_visible = %(is_visible)s, sort_order = %(sort_order)s
                   WHERE id = %(id)s""",
                {**data, "id": kit_id},
            )
            conn.execute("DELETE FROM kit_items WHERE kit_id = %s", (kit_id,))
        for product_id, qty in items:
            conn.execute(
                """INSERT INTO kit_items (kit_id, product_id, quantity) VALUES (%s, %s, %s)
                   ON CONFLICT (kit_id, product_id) DO UPDATE SET quantity = EXCLUDED.quantity""",
                (kit_id, product_id, qty),
            )
    return kit_id
