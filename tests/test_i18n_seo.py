"""Language switch, Nepali rendering, translation completeness, SEO files, JSON-LD."""

import json
import re

import pytest

from app.i18n import missing_keys
from tests.test_security import PUBLIC_PAGES


@pytest.mark.parametrize("lang", ["en", "ne"])
@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_pages_load_in_both_languages(client, sample_db, path, lang):
    client.cookies.set("lang", lang)
    response = client.get(path)
    assert response.status_code == 200, (path, lang)


def test_language_switch_sets_cookie(client, sample_db):
    response = client.get("/lang/ne?next=/products", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/products"
    assert "lang=ne" in response.headers["set-cookie"]
    html = client.get("/products").text
    assert '<html lang="ne"' in html
    assert "सामानहरू" in html
    client.get("/lang/en")
    assert '<html lang="en"' in client.get("/").text


def test_unknown_language_ignored(client, sample_db):
    response = client.get("/lang/xx", follow_redirects=False)
    assert "set-cookie" not in response.headers or "lang=" not in response.headers["set-cookie"]
    client.cookies.set("lang", "<script>")
    assert '<html lang="en"' in client.get("/").text


@pytest.mark.parametrize("target", ["https://evil.example", "//evil.example", "/\\evil.example", "javascript:x"])
def test_language_redirect_stays_on_site(client, target):
    response = client.get(f"/lang/ne?next={target}", follow_redirects=False)
    assert response.headers["location"] == "/"


def test_nepali_product_names_and_currency(client, sample_db):
    client.cookies.set("lang", "ne")
    html = client.get("/products/sample-bucket").text
    name_ne = sample_db.execute("SELECT name_ne FROM products WHERE slug = 'sample-bucket'").fetchone()["name_ne"]
    assert name_ne in html
    assert "रु" in html


def test_all_translation_keys_present():
    assert all(not keys for keys in missing_keys().values()), missing_keys()


def test_robots_txt(client):
    text = client.get("/robots.txt").text
    assert "Disallow: /admin" in text and "Sitemap:" in text


def test_sitemap_lists_products(client, sample_db):
    response = client.get("/sitemap.xml")
    assert response.headers["content-type"].startswith("application/xml")
    assert "/products/sample-bucket</loc>" in response.text
    assert "/privacy</loc>" in response.text


def json_ld_blocks(html):
    return [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]


def test_product_json_ld(client, sample_db):
    blocks = json_ld_blocks(client.get("/products/sample-bucket").text)
    product = next(b for b in blocks if b.get("@type") == "Product")
    assert product["offers"]["priceCurrency"] == "NPR"
    assert str(product["offers"]["price"]) == "300"


def test_store_json_ld_and_open_graph(client, sample_db):
    html = client.get("/").text
    assert any(b.get("@type") in ("Store", "LocalBusiness") for b in json_ld_blocks(html))
    assert 'property="og:title"' in html and 'property="og:image"' in html
    assert '<link rel="canonical"' in html
