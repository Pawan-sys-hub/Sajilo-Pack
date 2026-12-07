"""Text lookup in English and Nepali.

All visible customer text lives in locales/en.json and locales/ne.json.
The chosen language is kept in the `lang` cookie and set for each request
by a middleware in main.py (stored in a context variable, so templates and
macros can all use t() without passing the language around).

NOTE: every Nepali string needs review by a native speaker before going live.
"""

import json
from contextvars import ContextVar

from app.config import BASE_DIR

LOCALES_DIR = BASE_DIR / "locales"
SUPPORTED_LANGS = ("en", "ne")
DEFAULT_LANG = "en"
LANG_COOKIE = "lang"

current_lang: ContextVar[str] = ContextVar("current_lang", default=DEFAULT_LANG)


def _load(lang: str) -> dict[str, str]:
    with open(LOCALES_DIR / f"{lang}.json", encoding="utf-8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


_TEXTS = {lang: _load(lang) for lang in SUPPORTED_LANGS}


def pick_lang(cookie_value: str | None) -> str:
    return cookie_value if cookie_value in SUPPORTED_LANGS else DEFAULT_LANG


def translate(key: str, lang: str | None = None, **values) -> str:
    """Text for `key` in `lang` (default: this request's language).
    Falls back to English, then to the key itself."""
    lang = lang or current_lang.get()
    text = _TEXTS.get(lang, {}).get(key) or _TEXTS[DEFAULT_LANG].get(key) or key
    return text.format(**values) if values else text


def missing_keys() -> dict[str, list[str]]:
    """Keys present in English but missing in another language (used by tests)."""
    english = set(_TEXTS[DEFAULT_LANG])
    return {lang: sorted(english - set(texts)) for lang, texts in _TEXTS.items() if lang != DEFAULT_LANG}
