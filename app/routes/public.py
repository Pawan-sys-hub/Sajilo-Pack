"""Customer-facing pages: home, product list, product detail."""

import re

from fastapi import APIRouter, HTTPException, Request

from app import catalog
from app.db import get_conn
from app.templating import templates

router = APIRouter()

SLUG_PATTERN = re.compile(r"^[a-z0-9-]{1,80}$")


@router.get("/")
def home(request: Request):
    with get_conn() as conn:
        categories = catalog.list_categories(conn)
        popular = catalog.popular_products(conn, limit=8)
    return templates.TemplateResponse(
        request, "home.html", {"categories": categories, "popular": popular}
    )


@router.get("/products")
def product_list(request: Request, q: str = "", category: str = "", use: str = "", page: str = "1"):
    # Clean the inputs: unknown values are ignored instead of causing errors.
    q = q.strip()[: catalog.MAX_SEARCH_LENGTH]
    category = category if SLUG_PATTERN.match(category) else ""
    use = use if use in catalog.USES else ""
    page_number = int(page) if page.isdigit() and 0 < int(page) < 1000 else 1

    with get_conn() as conn:
        categories = catalog.list_categories(conn)
        products, total = catalog.search_products(conn, q, category, use, page_number)

    page_count = max(1, -(-total // catalog.PAGE_SIZE))  # round up
    return templates.TemplateResponse(
        request,
        "products.html",
        {
            "categories": categories,
            "uses": catalog.USES,
            "products": products,
            "total": total,
            "filters": {"q": q, "category": category, "use": use},
            "page": page_number,
            "page_count": page_count,
        },
    )


@router.get("/products/{slug}")
def product_detail(request: Request, slug: str):
    if not SLUG_PATTERN.match(slug):
        raise HTTPException(status_code=404)
    with get_conn() as conn:
        product = catalog.get_product(conn, slug)
        if product is None:
            raise HTTPException(status_code=404)
        related = catalog.related_products(conn, product)
        catalog.record_view(conn, product["id"])
    return templates.TemplateResponse(
        request, "product.html", {"product": product, "related": related}
    )
