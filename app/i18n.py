"""Text lookup for the site.

All visible text lives in locales/<lang>.json so the site can be
translated without touching templates. Phase 6 adds Nepali and the
language switch; for now only English is loaded.
"""

import json

from app.config import BASE_DIR

LOCALES_DIR = BASE_DIR / "locales"
SUPPORTED_LANGS = ("en",)
DEFAULT_LANG = "en"


def _load(lang: str) -> dict[str, str]:
    with open(LOCALES_DIR / f"{lang}.json", encoding="utf-8") as f:
        return json.load(f)


_TEXTS = {lang: _load(lang) for lang in SUPPORTED_LANGS}


def translate(key: str, lang: str = DEFAULT_LANG, **values) -> str:
    """Return the text for `key`. Falls back to English, then to the key itself."""
    text = _TEXTS.get(lang, {}).get(key) or _TEXTS[DEFAULT_LANG].get(key) or key
    return text.format(**values) if values else text
