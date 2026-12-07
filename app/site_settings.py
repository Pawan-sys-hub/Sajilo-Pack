"""Shop settings that can be changed in the admin panel.

Values are stored in the `settings` table. Anything not saved there yet
falls back to the value from .env (shop details) or a safe default.
"""

import re
import time

from app.config import settings as env

# Number settings (whole rupees). 0 means "off".
NUMBER_KEYS = ("min_order", "free_delivery_over")

# Shop detail settings, defaulting to .env.
TEXT_KEYS = (
    "shop_legal_name", "shop_pan", "shop_address", "shop_phone", "shop_email",
    "whatsapp_number", "google_maps_url", "google_business_url", "facebook_url",
)


def _defaults() -> dict:
    return {
        "min_order": "0",
        "free_delivery_over": "0",
        "shop_legal_name": env.shop_legal_name,
        "shop_pan": env.shop_pan,
        "shop_address": env.shop_address,
        "shop_phone": env.shop_phone,
        "shop_email": env.shop_email,
        "whatsapp_number": env.whatsapp_number,
        "google_maps_url": env.google_maps_url,
        "google_business_url": env.google_business_url,
        "facebook_url": env.facebook_url,
    }


# Small cache so every page view does not re-read settings.
_CACHE_SECONDS = 30
_cache: dict = {"at": 0.0, "values": None}


def clear_cache() -> None:
    _cache["values"] = None


def get_all(conn) -> dict:
    """All settings as a dict. Numbers are ints, the rest are strings."""
    if _cache["values"] is not None and time.monotonic() - _cache["at"] < _CACHE_SECONDS:
        return _cache["values"]
    values = _defaults()
    for row in conn.execute("SELECT key, value FROM settings").fetchall():
        if row["key"] in values:
            values[row["key"]] = row["value"]
    for key in NUMBER_KEYS:
        values[key] = int(values[key]) if str(values[key]).isdigit() else 0
    # Only a digits-only WhatsApp number is usable in wa.me links.
    if not re.fullmatch(r"[0-9]{10,15}", values["whatsapp_number"] or ""):
        values["whatsapp_number"] = ""
    _cache.update(at=time.monotonic(), values=values)
    return values


def fallback() -> dict:
    """Settings from .env only (used when the database cannot be reached)."""
    values = _defaults()
    for key in NUMBER_KEYS:
        values[key] = 0
    if not re.fullmatch(r"[0-9]{10,15}", values["whatsapp_number"] or ""):
        values["whatsapp_number"] = ""
    return values


def save(conn, new_values: dict) -> None:
    with conn.transaction():
        for key, value in new_values.items():
            if key not in NUMBER_KEYS and key not in TEXT_KEYS:
                continue
            conn.execute(
                """INSERT INTO settings (key, value) VALUES (%s, %s)
                   ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()""",
                (key, str(value)),
            )
    clear_cache()


def validate(form) -> tuple[dict, dict]:
    """Check the admin settings form. Returns (clean values, errors by field)."""
    from app.security import clean_text, parse_int

    values, errors = {}, {}
    for key in NUMBER_KEYS:
        number = parse_int(form.get(key), default=-1, low=0, high=10_000_000)
        if number < 0:
            errors[key] = "Enter a whole number (0 or more)."
        values[key] = max(number, 0)
    for key in TEXT_KEYS:
        values[key] = clean_text(form.get(key), 300)
    for key in ("google_maps_url", "google_business_url", "facebook_url"):
        if values[key] and not values[key].startswith("https://"):
            errors[key] = "Link must start with https://"
    if values["whatsapp_number"] and not re.fullmatch(r"[0-9]{10,15}", values["whatsapp_number"]):
        errors["whatsapp_number"] = "Digits only with country code, e.g. 9779800000000"
    if values["shop_email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["shop_email"]):
        errors["shop_email"] = "Enter a valid email address or leave empty."
    if not values["shop_legal_name"]:
        errors["shop_legal_name"] = "Required (shown in the footer of every page)."
    return values, errors


# ---------- Delivery areas ----------

def delivery_areas(conn, active_only: bool = True) -> list[dict]:
    sql = "SELECT id, name_en, name_ne, fee, is_active, sort_order FROM delivery_areas"
    if active_only:
        sql += " WHERE is_active"
    return conn.execute(sql + " ORDER BY sort_order, name_en").fetchall()


def delivery_fee(area_fee: int, subtotal: int, free_over: int) -> int:
    """Delivery is free when the subtotal reaches the free-delivery limit (if set)."""
    if free_over > 0 and subtotal >= free_over:
        return 0
    return area_fee
