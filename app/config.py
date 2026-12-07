"""Reads settings from the .env file into one Settings object.

Real environment variables win over .env, so tests can point the app
at the test database by setting DB_NAME before importing the app.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# override=False: values already in the environment are kept.
load_dotenv(BASE_DIR / ".env", override=False)


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _get_bool(name: str, default: bool = False) -> bool:
    value = _get(name, str(default)).lower()
    return value in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # Database
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str

    # Security
    secret_key: str
    cookie_secure: bool

    # Site and shop details
    site_url: str
    shop_legal_name: str
    shop_pan: str
    shop_address: str
    shop_phone: str
    shop_email: str
    whatsapp_number: str
    google_maps_url: str
    google_business_url: str
    facebook_url: str

    # First admin (phase 4)
    admin_username: str
    admin_password: str

    def db_kwargs(self) -> dict:
        """Connection settings for psycopg, passed as keyword arguments."""
        return {
            "host": self.db_host,
            "port": self.db_port,
            "dbname": self.db_name,
            "user": self.db_user,
            "password": self.db_password,
        }


def load_settings() -> Settings:
    return Settings(
        db_host=_get("DB_HOST", "localhost"),
        db_port=int(_get("DB_PORT", "5432")),
        db_name=_get("DB_NAME", "sajilopack"),
        db_user=_get("DB_USER", "sajilo"),
        db_password=os.environ.get("DB_PASSWORD", ""),  # not stripped: spaces may be real
        secret_key=_get("SECRET_KEY"),
        cookie_secure=_get_bool("COOKIE_SECURE", False),
        site_url=_get("SITE_URL", "http://127.0.0.1:8000").rstrip("/"),
        shop_legal_name=_get("SHOP_LEGAL_NAME", "[Shop legal name]"),
        shop_pan=_get("SHOP_PAN", "[PAN number]"),
        shop_address=_get("SHOP_ADDRESS", "[Shop address]"),
        shop_phone=_get("SHOP_PHONE", "[Shop phone]"),
        shop_email=_get("SHOP_EMAIL"),
        whatsapp_number=_get("WHATSAPP_NUMBER"),
        google_maps_url=_get("GOOGLE_MAPS_URL"),
        google_business_url=_get("GOOGLE_BUSINESS_URL"),
        facebook_url=_get("FACEBOOK_URL"),
        admin_username=_get("ADMIN_USERNAME", "admin"),
        admin_password=os.environ.get("ADMIN_PASSWORD", ""),
    )


settings = load_settings()


def check_secret_key() -> None:
    """Stop early with a clear message if SECRET_KEY is missing or weak."""
    if len(settings.secret_key) < 32:
        raise RuntimeError(
            "SECRET_KEY in .env is missing or too short (need 32+ characters). "
            'Generate one with: python3 -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
