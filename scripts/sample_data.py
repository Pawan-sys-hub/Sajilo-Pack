"""SAMPLE DATA for trying the site. NOT real products, prices or stock.

Prices are fake round numbers (100, 200, 500...) and stock counts are made up.
Every sample product has is_sample = TRUE and shows a "Sample" badge.

Usage (virtual environment active, from the project folder):
    python -m scripts.sample_data            # add sample categories and products
    python -m scripts.sample_data --remove   # delete ALL sample products again
"""

import sys

from app import db

# The shop's three real product groups (from the business description).
CATEGORIES = [
    # slug, English name, Nepali name (needs review), sort order
    ("packaging", "Packaging items", "प्याकेजिङ सामान", 1),
    ("hotel-kitchen", "Hotel and kitchen plastics", "होटल र भान्साका प्लास्टिक", 2),
    ("household", "Household plastics", "घरायसी प्लास्टिक", 3),
]

# slug, category slug, name, uses, size, material, unit, min qty, FAKE price, FAKE stock, bulk only
PRODUCTS = [
    ("sample-carry-bag-medium", "packaging", "Carry bag (medium)", ["packaging"], "Medium", "Plastic", "pack", 1, 100, 40, False),
    ("sample-zip-lock-bag", "packaging", "Zip lock bag", ["packaging", "storage"], "Small", "Plastic", "pack", 1, 200, 25, False),
    ("sample-cling-film-roll", "packaging", "Cling film roll", ["packaging", "kitchen"], "Standard roll", "Plastic film", "roll", 1, 500, 3, False),
    ("sample-packing-tape", "packaging", "Packing tape", ["packaging"], "Standard", "Plastic", "roll", 2, 100, 0, False),
    ("sample-food-container-500", "hotel-kitchen", "Food container with lid", ["kitchen", "hotel", "packaging"], "500 ml", "Plastic", "pack", 1, 300, 30, False),
    ("sample-disposable-cup", "hotel-kitchen", "Disposable cup", ["hotel"], "Small", "Paper", "pack", 1, 200, 50, False),
    ("sample-serving-tray", "hotel-kitchen", "Serving tray", ["hotel", "kitchen"], "Large", "Plastic", "piece", 1, 500, 12, False),
    ("sample-kitchen-strainer", "hotel-kitchen", "Kitchen strainer", ["kitchen"], "Medium", "Plastic", "piece", 1, 100, 4, False),
    ("sample-food-container-bulk", "hotel-kitchen", "Food container (bulk carton)", ["hotel", "packaging"], "Carton", "Plastic", "carton", 1, 1000, 8, True),
    ("sample-storage-box", "household", "Storage box with lid", ["storage"], "Medium", "Plastic", "piece", 1, 500, 15, False),
    ("sample-bucket", "household", "Bucket", ["cleaning", "storage"], "Medium", "Plastic", "piece", 1, 300, 20, False),
    ("sample-dustbin", "household", "Dustbin with lid", ["cleaning"], "Small", "Plastic", "piece", 1, 400, 0, False),
]

SAMPLE_NOTE = "SAMPLE DATA: replace with the real product description, price and stock."

# SAMPLE delivery areas: the place names are real, the FEES ARE FAKE round numbers.
AREAS = [
    # English name, Nepali name (needs review), FAKE fee, sort order
    ("Kathmandu", "काठमाडौं", 100, 1),
    ("Lalitpur", "ललितपुर", 100, 2),
    ("Bhaktapur", "भक्तपुर", 200, 3),
]

# SAMPLE order rules (fake round numbers): minimum order and free-delivery limit.
SAMPLE_SETTINGS = {"min_order": "500", "free_delivery_over": "5000"}

# SAMPLE starter kits made from the sample products above: (slug, en, ne, [(product slug, qty)])
KITS = [
    ("sample-small-restaurant-kit", "Small restaurant kit (sample)", "सानो रेस्टुरेन्ट किट (नमुना)",
     [("sample-food-container-500", 2), ("sample-disposable-cup", 2), ("sample-cling-film-roll", 1),
      ("sample-carry-bag-medium", 2)]),
    ("sample-home-kitchen-kit", "Home kitchen kit (sample)", "घरको भान्सा किट (नमुना)",
     [("sample-storage-box", 2), ("sample-kitchen-strainer", 1), ("sample-zip-lock-bag", 1),
      ("sample-bucket", 1)]),
]


def add_samples(conn) -> None:
    with conn.transaction():
        for slug, name_en, name_ne, order in CATEGORIES:
            conn.execute(
                """INSERT INTO categories (slug, name_en, name_ne, sort_order)
                   VALUES (%s, %s, %s, %s) ON CONFLICT (slug) DO NOTHING""",
                (slug, name_en, name_ne, order),
            )
        for (slug, cat, name, uses, size, material, unit, min_qty,
             price, stock, bulk_only) in PRODUCTS:
            conn.execute(
                """INSERT INTO products (slug, category_id, name_en, description_en, uses,
                       size, material, unit, min_qty, price, stock_qty, bulk_only, is_sample)
                   VALUES (%s, (SELECT id FROM categories WHERE slug = %s), %s, %s, %s,
                       %s, %s, %s, %s, %s, %s, %s, TRUE)
                   ON CONFLICT (slug) DO NOTHING""",
                (slug, cat, name, SAMPLE_NOTE, uses, size, material, unit, min_qty,
                 price, stock, bulk_only),
            )


def add_sample_extras(conn) -> None:
    """Sample delivery areas, order rules and kits (only fills what is empty)."""
    with conn.transaction():
        if not conn.execute("SELECT 1 FROM delivery_areas LIMIT 1").fetchone():
            for name_en, name_ne, fee, order in AREAS:
                conn.execute(
                    "INSERT INTO delivery_areas (name_en, name_ne, fee, sort_order) VALUES (%s, %s, %s, %s)",
                    (name_en, name_ne, fee, order))
        for key, value in SAMPLE_SETTINGS.items():
            conn.execute("INSERT INTO settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
                         (key, value))
        for slug, name_en, name_ne, items in KITS:
            kit = conn.execute(
                """INSERT INTO kits (slug, name_en, name_ne, description_en) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (slug) DO NOTHING RETURNING id""",
                (slug, name_en, name_ne, SAMPLE_NOTE.replace("product", "kit"))).fetchone()
            if not kit:
                continue
            for product_slug, qty in items:
                conn.execute(
                    """INSERT INTO kit_items (kit_id, product_id, quantity)
                       SELECT %s, id, %s FROM products WHERE slug = %s
                       ON CONFLICT DO NOTHING""", (kit["id"], qty, product_slug))


def remove_samples(conn) -> int:
    """Deletes sample products and sample kits. Delivery areas and order rules
    stay (edit them in Admin > Settings)."""
    with conn.transaction():
        conn.execute("DELETE FROM kits WHERE slug LIKE 'sample-%'")
        return conn.execute("DELETE FROM products WHERE is_sample").rowcount


def main() -> int:
    ok, message = db.check_connection()
    print(message)
    if not ok:
        return 1
    with db.connect_direct() as conn:
        db.init_schema(conn)
        if "--remove" in sys.argv:
            print(f"Removed {remove_samples(conn)} sample products.")
        else:
            add_samples(conn)
            add_sample_extras(conn)
            print(f"Sample data added: {len(PRODUCTS)} products, {len(KITS)} kits, delivery areas"
                  " and order rules. ALL prices and fees are FAKE round numbers.")
            print("Remove sample products and kits with: python -m scripts.sample_data --remove")
            print("Change delivery fees and order rules in Admin > Settings.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
