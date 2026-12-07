"""Jinja2 setup. Autoescape is ON for .html files (Starlette default),
so user text is always escaped. Never use |safe on user content."""

import json
from datetime import datetime
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from app import accounts, cart, site_settings
from app.catalog import list_categories, stock_status
from app.config import BASE_DIR, settings
from app.db import get_conn
from app.i18n import current_lang, translate
from app.security import csrf_token

NEPAL_TZ = ZoneInfo("Asia/Kathmandu")

# Category-specific drawings shown when a product has no photo yet.
PLACEHOLDERS = {
    "packaging": "/static/img/placeholder-packaging.svg",
    "hotel-kitchen": "/static/img/placeholder-kitchen.svg",
    "household": "/static/img/placeholder-household.svg",
}
DEFAULT_PLACEHOLDER = "/static/img/placeholder.svg"


def site_context(request: Request) -> dict:
    """Values every page needs: shop details, settings, cart count, CSRF token."""
    customer, saved = None, set()
    try:
        with get_conn() as conn:
            shop = site_settings.get_all(conn)
            nav_categories = list_categories(conn)
        if "session" in request.scope and not request.url.path.startswith("/admin"):
            customer = accounts.current_customer(request)
            if customer:
                with get_conn() as conn:
                    saved = accounts.saved_ids(conn, customer["id"])
    except Exception:
        # Database down: still render the page (e.g. an error page) with .env values.
        shop, nav_categories = site_settings.fallback(), []
    flashes = request.session.pop("flash", []) if "session" in request.scope else []
    return {
        "shop": shop,
        "nav_categories": nav_categories,
        "customer": customer,          # logged-in customer (None if not logged in)
        "saved_ids": saved,            # product ids the customer saved
        "lang": current_lang.get(),
        "cart_count": cart.count_items(request) if "session" in request.scope else 0,
        "csrf_token": csrf_token(request) if "session" in request.scope else "",
        "flashes": flashes,
        "current_path": request.url.path,
        # path + query, so "add to cart" can return to the same filtered list
        "current_full_path": request.url.path + (f"?{request.url.query}" if request.url.query else ""),
    }


templates = Jinja2Templates(directory=str(BASE_DIR / "templates"), context_processors=[site_context])
env = templates.env

# The logo is referenced from this ONE place. Replace static/img/logo.svg
# (or change this path) when the final logo is ready.
env.globals["LOGO_URL"] = "/static/img/logo.svg"
env.globals["SITE_URL"] = settings.site_url


# ---------- Helpers available in every template ----------

def t(key: str, **values) -> str:
    """Text in the visitor's language: {{ t('nav.home') }}"""
    return translate(key, **values)


def loc(row: dict, field: str) -> str:
    """The field in the current language, e.g. loc(product, 'name') gives
    name_ne for Nepali visitors if it is filled in, otherwise name_en."""
    return row.get(f"{field}_{current_lang.get()}") or row.get(f"{field}_en") or ""


def url_with(path: str, current: dict, **changes) -> str:
    """Link that keeps the current filters but changes some (empty values dropped)."""
    params = {**current, **changes}
    params = {k: v for k, v in params.items() if v not in ("", None, False)}
    return path + ("?" + urlencode(params) if params else "")


def whatsapp_link(number: str, message: str) -> str:
    """wa.me link with a prefilled message, or '' if no number is set."""
    if not number:
        return ""
    return f"https://wa.me/{number}?text={quote(message)}"


def product_image(p: dict, small: bool = True) -> str:
    """Photo URL for a product, or its category's placeholder drawing."""
    if p.get("image_path"):
        return f"/static/uploads/{p['image_path']}{'-sm' if small else ''}.webp"
    return PLACEHOLDERS.get(p.get("category_slug", ""), DEFAULT_PLACEHOLDER)


def rupees(amount) -> str:
    """1200 -> 'Rs 1,200' (or 'रु 1,200' in Nepali)."""
    prefix = "रु" if current_lang.get() == "ne" else "Rs"
    return f"{prefix} {int(amount or 0):,}"


def nepal_date(value: datetime, with_time: bool = False) -> str:
    """Show a UTC timestamp in Nepal time."""
    local = value.astimezone(NEPAL_TZ)
    return local.strftime("%d %b %Y, %I:%M %p" if with_time else "%d %b %Y")


def json_ld(data: dict) -> Markup:
    """JSON for <script type="application/ld+json">, with <, > and & escaped
    so no text inside can ever close the script tag."""
    text = json.dumps(data, ensure_ascii=False)
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return Markup(text)


def other_lang_link(path: str) -> str:
    target = "en" if current_lang.get() == "ne" else "ne"
    return f"/lang/{target}?next={quote(path)}"


env.globals.update(
    t=t, loc=loc, url_with=url_with, whatsapp_link=whatsapp_link,
    stock_status=stock_status, product_image=product_image, other_lang_link=other_lang_link,
)
env.filters.update(rupees=rupees, nepal_date=nepal_date, json_ld=json_ld)
