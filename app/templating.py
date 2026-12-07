"""Jinja2 setup. Autoescape is ON for .html files (Starlette default),
so user text is always escaped. Never use |safe on user content."""

from datetime import datetime
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from fastapi.templating import Jinja2Templates

from app.catalog import stock_status
from app.config import BASE_DIR, settings
from app.i18n import DEFAULT_LANG, translate

NEPAL_TZ = ZoneInfo("Asia/Kathmandu")

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
env = templates.env

# The logo is referenced from this ONE place. Replace static/img/logo.svg
# (or change this path) when the final logo is ready.
env.globals["LOGO_URL"] = "/static/img/logo.svg"
env.globals["PLACEHOLDER_IMG"] = "/static/img/placeholder.svg"
env.globals["SITE_URL"] = settings.site_url

# Only use the WhatsApp number if it is a real number (digits only).
_whatsapp = settings.whatsapp_number if settings.whatsapp_number.isdigit() else ""

# Shop details for the header, footer and (later) JSON-LD. From .env.
env.globals["shop"] = {
    "legal_name": settings.shop_legal_name,
    "pan": settings.shop_pan,
    "address": settings.shop_address,
    "phone": settings.shop_phone,
    "email": settings.shop_email,
    "whatsapp": _whatsapp,
    "maps_url": settings.google_maps_url,
    "business_url": settings.google_business_url,
    "facebook_url": settings.facebook_url,
}


# ---------- Helpers available in every template ----------

def t(key: str, **values) -> str:
    """Text lookup: {{ t('nav.home') }}. Language switch comes in phase 6."""
    return translate(key, DEFAULT_LANG, **values)


def loc(row: dict, field: str) -> str:
    """Pick the field in the current language, e.g. loc(product, 'name')
    gives name_ne in Nepali if filled in, otherwise name_en."""
    lang = DEFAULT_LANG
    return row.get(f"{field}_{lang}") or row.get(f"{field}_en") or ""


def url_with(path: str, current: dict, **changes) -> str:
    """Build a link that keeps the current filters but changes some.
    Empty values are left out. Example: url_with('/products', filters, use='hotel')."""
    params = {**current, **changes}
    params = {key: value for key, value in params.items() if value not in ("", None)}
    return path + ("?" + urlencode(params) if params else "")


def whatsapp_link(message: str) -> str:
    """wa.me link with a prefilled message, or '' if no WhatsApp number is set."""
    if not _whatsapp:
        return ""
    return f"https://wa.me/{_whatsapp}?text={quote(message)}"


def rupees(amount: int) -> str:
    """1200 -> 'Rs 1,200'"""
    return f"Rs {amount:,}"


def nepal_date(value: datetime) -> str:
    """Show a UTC timestamp as a Nepal date, e.g. '07 Dec 2026'."""
    return value.astimezone(NEPAL_TZ).strftime("%d %b %Y")


env.globals.update(
    t=t, loc=loc, url_with=url_with, whatsapp_link=whatsapp_link,
    stock_status=stock_status, lang=DEFAULT_LANG,
)
env.filters.update(rupees=rupees, nepal_date=nepal_date)
