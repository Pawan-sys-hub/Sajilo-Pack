"""Jinja2 setup. Autoescape is ON for .html files (Starlette default),
so user text is always escaped. Never use |safe on user content."""

from fastapi.templating import Jinja2Templates

from app.config import BASE_DIR, settings
from app.i18n import DEFAULT_LANG, translate

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
env = templates.env

# The logo is referenced from this ONE place. Replace static/img/logo.svg
# (or change this path) when the final logo is ready.
env.globals["LOGO_URL"] = "/static/img/logo.svg"

# Shop details for the header, footer and (later) JSON-LD. From .env.
env.globals["shop"] = {
    "legal_name": settings.shop_legal_name,
    "pan": settings.shop_pan,
    "address": settings.shop_address,
    "phone": settings.shop_phone,
    "email": settings.shop_email,
    "whatsapp": settings.whatsapp_number,
    "maps_url": settings.google_maps_url,
    "business_url": settings.google_business_url,
    "facebook_url": settings.facebook_url,
}


def t(key: str, **values) -> str:
    """Template helper: {{ t('nav.home') }}. Language switch comes in phase 6."""
    return translate(key, DEFAULT_LANG, **values)


env.globals["t"] = t
env.globals["lang"] = DEFAULT_LANG
