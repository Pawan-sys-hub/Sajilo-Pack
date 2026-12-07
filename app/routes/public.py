"""Public pages: home, products, product detail, kits, info pages, language, SEO files."""

import re
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response

from app import catalog, kits, site_settings
from app.config import settings
from app.db import get_conn
from app.i18n import LANG_COOKIE, SUPPORTED_LANGS
from app.routes.helpers import redirect
from app.security import safe_next
from app.templating import templates

router = APIRouter()

SLUG_PATTERN = re.compile(r"^[a-z0-9-]{1,80}$")
INFO_PAGES = ("about", "delivery", "privacy", "terms", "contact")


@router.get("/")
def home(request: Request):
    with get_conn() as conn:
        context = {
            "categories": catalog.categories_with_counts(conn),
            "popular": catalog.popular_products(conn, limit=8),
            "newest": catalog.newest_products(conn, limit=4),
            "kits": kits.list_kits(conn)[:3],
            "areas": site_settings.delivery_areas(conn),
        }
    return templates.TemplateResponse(request, "home.html", context)


@router.get("/products")
def product_list(request: Request, q: str = "", category: str = "", use: str = "",
                 sort: str = "", stock: str = "", page: str = "1"):
    # Clean the inputs: unknown values are ignored instead of causing errors.
    q = q.strip()[: catalog.MAX_SEARCH_LENGTH]
    category = category if SLUG_PATTERN.match(category) else ""
    use = use if use in catalog.USES else ""
    sort = sort if sort in catalog.SORTS else ""
    in_stock = stock == "1"
    page_number = int(page) if page.isdigit() and 0 < int(page) < 1000 else 1

    with get_conn() as conn:
        categories = catalog.categories_with_counts(conn)
        products, total = catalog.search_products(conn, q, category, use, page_number, sort, in_stock)

    page_count = max(1, -(-total // catalog.PAGE_SIZE))  # round up
    current_category = next((c for c in categories if c["slug"] == category), None)
    return templates.TemplateResponse(request, "products.html", {
        "categories": categories, "current_category": current_category,
        "uses": catalog.USES, "sorts": catalog.SORTS,
        "products": products, "total": total,
        "filters": {"q": q, "category": category, "use": use, "sort": sort, "stock": "1" if in_stock else ""},
        "page": page_number, "page_count": page_count,
    })


@router.get("/products/{slug}")
def product_detail(request: Request, slug: str):
    if not SLUG_PATTERN.match(slug):
        raise HTTPException(status_code=404)
    with get_conn() as conn:
        product = catalog.get_product(conn, slug)
        if product is None:
            raise HTTPException(status_code=404)
        related = catalog.related_products(conn, product)
        areas = site_settings.delivery_areas(conn)
        catalog.record_view(conn, product["id"])
    return templates.TemplateResponse(
        request, "product.html", {"product": product, "related": related, "areas": areas}
    )


@router.get("/kits")
def kit_list(request: Request):
    with get_conn() as conn:
        kit_rows = kits.list_kits(conn)
    return templates.TemplateResponse(request, "kits.html", {"kits": kit_rows})


@router.get("/pages/{name}")
def info_page(request: Request, name: str):
    if name not in INFO_PAGES:
        raise HTTPException(status_code=404)
    with get_conn() as conn:
        areas = site_settings.delivery_areas(conn)
    return templates.TemplateResponse(request, f"pages/{name}.html", {"page": name, "areas": areas})


# Short links used in the footer: /about, /delivery, /privacy, /terms, /contact.
# (Registered one by one: a catch-all "/{name}" would swallow /cart and others.)
def _make_short_route(name: str):
    def page(request: Request):
        return info_page(request, name)
    return page


for _name in INFO_PAGES:
    router.add_api_route(f"/{_name}", _make_short_route(_name), methods=["GET"], name=f"page_{_name}")


@router.get("/lang/{code}")
def switch_language(code: str, next: str = "/"):
    """Remember the chosen language in a cookie for one year."""
    response = redirect(safe_next(next))
    if code in SUPPORTED_LANGS:
        response.set_cookie(LANG_COOKIE, code, max_age=365 * 24 * 3600, samesite="lax",
                            httponly=True, secure=settings.cookie_secure)
    return response


# ---------- SEO files ----------

@router.get("/robots.txt", include_in_schema=False)
def robots_txt():
    lines = [
        "User-agent: *",
        "Disallow: /admin",
        "Disallow: /cart",
        "Disallow: /checkout",
        "Disallow: /order",
        "Disallow: /lang/",
        f"Sitemap: {settings.site_url}/sitemap.xml",
    ]
    return PlainTextResponse("\n".join(lines) + "\n")


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml():
    with get_conn() as conn:
        products = conn.execute(
            "SELECT slug, updated_at FROM products WHERE is_visible ORDER BY id"
        ).fetchall()
    base = settings.site_url
    today = datetime.now(timezone.utc).date().isoformat()
    urls = [(f"{base}/", today), (f"{base}/products", today), (f"{base}/kits", today), (f"{base}/bulk", today)]
    urls += [(f"{base}/{name}", today) for name in INFO_PAGES]
    urls += [(f"{base}/products/{p['slug']}", p["updated_at"].date().isoformat()) for p in products]
    body = ['<?xml version="1.0" encoding="UTF-8"?>',
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    # Slugs are [a-z0-9-] only, so no XML escaping is needed.
    body += [f"  <url><loc>{loc}</loc><lastmod>{mod}</lastmod></url>" for loc, mod in urls]
    body.append("</urlset>")
    return Response("\n".join(body) + "\n", media_type="application/xml")
