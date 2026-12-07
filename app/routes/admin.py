"""Admin panel (login required). Every page starts with require_admin(request)."""

import csv
import io
import re
from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app import auth, catalog, images, kits, orders, site_settings
from app.auth import require_admin
from app.db import get_conn
from app.routes.helpers import checked_form, flash, redirect
from app.security import (clean_text, hash_password, parse_int, password_problem,
                          rate_limited, verify_password)
from app.templating import NEPAL_TZ, templates

router = APIRouter(prefix="/admin")

INQUIRY_STATUSES = ("new", "called", "quoted", "closed")


def page(request: Request, name: str, admin: dict, status_code: int = 200, **context):
    """Render templates/admin/<name>.html with the logged-in admin."""
    return templates.TemplateResponse(request, f"admin/{name}.html", {"admin": admin, **context},
                                      status_code=status_code)


def make_slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:70] or "item"


def unique_slug(conn, table: str, base: str, own_id: int | None) -> str:
    """base, base-2, base-3 ... whichever is free. `table` is a fixed name from this file."""
    assert table in ("products", "kits")
    slug, n = base, 2
    while True:
        row = conn.execute(f"SELECT id FROM {table} WHERE slug = %s", (slug,)).fetchone()
        if not row or row["id"] == own_id:
            return slug
        slug, n = f"{base}-{n}", n + 1


# ---------- Login / logout ----------

@router.get("/login")
def login_form(request: Request):
    return templates.TemplateResponse(request, "admin/login.html", {"error": None})


@router.post("/login")
async def login_submit(request: Request):
    form = await checked_form(request)
    username = clean_text(form.get("username"), 40).lower()
    password = str(form.get("password", ""))[:200]
    error = "Wrong username or password, or too many attempts. Please wait and try again."

    if rate_limited(request, "login"):
        return templates.TemplateResponse(request, "admin/login.html", {"error": error}, status_code=429)
    with get_conn() as conn:
        admin = auth.attempt_login(conn, username, password)
    if not admin:
        return templates.TemplateResponse(request, "admin/login.html", {"error": error}, status_code=401)
    auth.start_session(request, admin)
    return redirect("/admin")


@router.post("/logout")
async def logout(request: Request):
    admin = require_admin(request)
    await checked_form(request)
    with get_conn() as conn:
        auth.end_all_sessions(conn, admin["id"])
    request.session.clear()
    return redirect("/admin/login")


# ---------- Dashboard ----------

@router.get("")
def dashboard(request: Request):
    admin = require_admin(request)
    with get_conn() as conn:
        stats = conn.execute(
            """SELECT
                 COUNT(*) FILTER (WHERE status = 'new') AS new_orders,
                 COUNT(*) FILTER (WHERE (created_at AT TIME ZONE 'Asia/Kathmandu')::date
                                        = (now() AT TIME ZONE 'Asia/Kathmandu')::date) AS today_orders,
                 COALESCE(SUM(total) FILTER (WHERE status <> 'cancelled'
                     AND (created_at AT TIME ZONE 'Asia/Kathmandu')::date
                         = (now() AT TIME ZONE 'Asia/Kathmandu')::date), 0) AS today_value,
                 COUNT(*) FILTER (WHERE status IN ('confirmed', 'out_for_delivery')) AS in_progress
               FROM orders"""
        ).fetchone()
        stats["pending_inquiries"] = conn.execute(
            "SELECT COUNT(*) AS n FROM inquiries WHERE status = 'new'").fetchone()["n"]
        low_stock = conn.execute(
            """SELECT id, name_en, stock_qty, low_stock_threshold, unit FROM products
               WHERE stock_qty <= low_stock_threshold AND is_visible
               ORDER BY stock_qty, name_en LIMIT 20"""
        ).fetchall()
        recent = conn.execute(
            "SELECT id, code, customer_name, total, status, created_at FROM orders ORDER BY id DESC LIMIT 8"
        ).fetchall()
        sample_count = conn.execute("SELECT COUNT(*) AS n FROM products WHERE is_sample").fetchone()["n"]
    return page(request, "dashboard", admin, stats=stats, low_stock=low_stock, recent=recent,
                sample_count=sample_count)


# ---------- Products ----------

@router.get("/products")
def product_list(request: Request, q: str = "", show: str = ""):
    admin = require_admin(request)
    where, params = ["TRUE"], []
    if q:
        where.append("(p.name_en ILIKE %s OR p.slug ILIKE %s)")
        pattern = "%" + catalog.escape_like(q[:80]) + "%"
        params += [pattern, pattern]
    if show == "low":
        where.append("p.stock_qty <= p.low_stock_threshold")
    elif show == "hidden":
        where.append("NOT p.is_visible")
    elif show == "sample":
        where.append("p.is_sample")
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT p.*, c.name_en AS category_name, c.slug AS category_slug
                FROM products p JOIN categories c ON c.id = p.category_id
                WHERE {" AND ".join(where)} ORDER BY c.sort_order, p.name_en""",
            params,
        ).fetchall()
    return page(request, "products", admin, products=rows, q=q, show=show)


def _product_form_page(request, admin, conn, product, values, errors, status_code=200):
    return templates.TemplateResponse(request, "admin/product_form.html", {
        "admin": admin, "product": product, "values": values, "errors": errors,
        "categories": catalog.list_categories(conn), "uses": catalog.USES,
    }, status_code=status_code)


@router.get("/products/new")
def product_new(request: Request):
    admin = require_admin(request)
    with get_conn() as conn:
        # Every field the form shows, so the template never meets a missing value.
        defaults = {"name_en": "", "name_ne": "", "slug": "", "category_id": 0, "uses": [],
                    "size": "", "material": "", "unit": "piece", "min_qty": 1, "price": None,
                    "stock_qty": 0, "low_stock_threshold": 5, "description_en": "", "description_ne": "",
                    "is_visible": True, "bulk_only": False, "is_sample": False}
        return _product_form_page(request, admin, conn, None, defaults, {})


@router.get("/products/{product_id}")
def product_edit(request: Request, product_id: int):
    admin = require_admin(request)
    with get_conn() as conn:
        product = conn.execute("SELECT * FROM products WHERE id = %s", (product_id,)).fetchone()
        if not product:
            raise HTTPException(status_code=404)
        return _product_form_page(request, admin, conn, product, dict(product), {})


def _validate_product(form, categories) -> tuple[dict, dict]:
    v = {
        "name_en": clean_text(form.get("name_en"), 120),
        "name_ne": clean_text(form.get("name_ne"), 120),
        "slug": make_slug(clean_text(form.get("slug"), 80)) if form.get("slug") else "",
        "category_id": parse_int(form.get("category_id"), default=0, low=1),
        "uses": [u for u in form.getlist("uses") if u in catalog.USES],
        "size": clean_text(form.get("size"), 80),
        "material": clean_text(form.get("material"), 80),
        "unit": clean_text(form.get("unit"), 40) or "piece",
        "min_qty": parse_int(form.get("min_qty"), default=-1, low=1, high=10000),
        "price": parse_int(form.get("price"), default=-1, low=0, high=10_000_000),
        "stock_qty": parse_int(form.get("stock_qty"), default=-1, low=0, high=10_000_000),
        "low_stock_threshold": parse_int(form.get("low_stock_threshold"), default=-1, low=0, high=100000),
        "description_en": clean_text(form.get("description_en"), 2000),
        "description_ne": clean_text(form.get("description_ne"), 2000),
        "is_visible": form.get("is_visible") == "on",
        "bulk_only": form.get("bulk_only") == "on",
        "is_sample": form.get("is_sample") == "on",
    }
    e = {}
    if not v["name_en"]:
        e["name_en"] = "Name is required."
    if v["category_id"] not in {c["id"] for c in categories}:
        e["category_id"] = "Choose a category."
    for key, label in (("min_qty", "Minimum quantity (1 to 10000)"), ("price", "Price (whole rupees)"),
                       ("stock_qty", "Stock (0 or more)"), ("low_stock_threshold", "Low-stock alert (0 or more)")):
        if v[key] < 0:
            e[key] = f"{label}: enter a whole number."
    return v, e


async def _save_product(request: Request, product_id: int | None):
    admin = require_admin(request)
    form = await checked_form(request, max_part_size=6 * 1024 * 1024)
    with get_conn() as conn:
        product = None
        if product_id is not None:
            product = conn.execute("SELECT * FROM products WHERE id = %s", (product_id,)).fetchone()
            if not product:
                raise HTTPException(status_code=404)
        values, errors = _validate_product(form, catalog.list_categories(conn))

        # Photo (optional). Checked and re-encoded before anything is saved.
        new_image = None
        upload = form.get("photo")
        if upload is not None and hasattr(upload, "read") and getattr(upload, "filename", ""):
            data = await upload.read(images.MAX_BYTES + 1)
            try:
                new_image = images.save_product_image(data)
            except images.ImageError as error:
                errors["photo"] = str(error)
        if errors:
            if new_image:
                images.delete_product_image(new_image)
            return _product_form_page(request, admin, conn, product, values, errors, status_code=400)

        values["slug"] = unique_slug(conn, "products", values["slug"] or make_slug(values["name_en"]), product_id)
        old_image = product["image_path"] if product else None
        remove_photo = form.get("remove_photo") == "on"
        values["image_path"] = new_image or (None if remove_photo else old_image)

        with conn.transaction():
            if product is None:
                product_id = conn.execute(
                    """INSERT INTO products (slug, category_id, name_en, name_ne, description_en,
                           description_ne, uses, size, material, unit, min_qty, price, stock_qty,
                           low_stock_threshold, image_path, is_visible, bulk_only, is_sample)
                       VALUES (%(slug)s, %(category_id)s, %(name_en)s, %(name_ne)s, %(description_en)s,
                           %(description_ne)s, %(uses)s, %(size)s, %(material)s, %(unit)s, %(min_qty)s,
                           %(price)s, %(stock_qty)s, %(low_stock_threshold)s, %(image_path)s,
                           %(is_visible)s, %(bulk_only)s, %(is_sample)s)
                       RETURNING id""",
                    values,
                ).fetchone()["id"]
            else:
                conn.execute(
                    """UPDATE products SET slug = %(slug)s, category_id = %(category_id)s,
                           name_en = %(name_en)s, name_ne = %(name_ne)s,
                           description_en = %(description_en)s, description_ne = %(description_ne)s,
                           uses = %(uses)s, size = %(size)s, material = %(material)s, unit = %(unit)s,
                           min_qty = %(min_qty)s, stock_qty = %(stock_qty)s,
                           low_stock_threshold = %(low_stock_threshold)s, image_path = %(image_path)s,
                           is_visible = %(is_visible)s, bulk_only = %(bulk_only)s, is_sample = %(is_sample)s,
                           price_updated_at = CASE WHEN price <> %(price)s THEN now() ELSE price_updated_at END,
                           price = %(price)s, updated_at = now()
                       WHERE id = %(id)s""",
                    {**values, "id": product_id},
                )
        if old_image and old_image != values["image_path"]:
            images.delete_product_image(old_image)

    flash(request, "admin.saved")
    return redirect(f"/admin/products/{product_id}")


@router.post("/products/new")
async def product_create(request: Request):
    return await _save_product(request, None)


@router.post("/products/{product_id}")
async def product_update(request: Request, product_id: int):
    return await _save_product(request, product_id)


# ---------- Orders ----------

def _order_filters(status: str, q: str, date_from: str, date_to: str):
    where, params = ["TRUE"], []
    if status in orders.STATUSES:
        where.append("o.status = %s")
        params.append(status)
    if q:
        where.append("(o.code ILIKE %s OR o.customer_name ILIKE %s OR o.phone LIKE %s)")
        pattern = "%" + catalog.escape_like(q[:40]) + "%"
        params += [pattern, pattern, pattern]
    for value, op in ((date_from, ">="), (date_to, "<=")):
        try:
            day = date.fromisoformat(value)
        except ValueError:
            continue
        where.append(f"(o.created_at AT TIME ZONE 'Asia/Kathmandu')::date {op} %s")
        params.append(day)
    return " AND ".join(where), params


@router.get("/orders")
def order_list(request: Request, status: str = "", q: str = "", date_from: str = "", date_to: str = ""):
    admin = require_admin(request)
    where, params = _order_filters(status, q, date_from, date_to)
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT o.id, o.code, o.customer_name, o.phone, o.delivery_area_name, o.total,
                       o.status, o.created_at
                FROM orders o WHERE {where} ORDER BY o.id DESC LIMIT 500""",
            params,
        ).fetchall()
    filters = {"status": status, "q": q, "date_from": date_from, "date_to": date_to}
    return page(request, "orders", admin, orders=rows, filters=filters, statuses=orders.STATUSES)


def csv_safe(value) -> str:
    """Stop spreadsheet formula injection: a cell starting with = + - @ (or tab / CR)
    would be run as a formula by Excel, so prefix it with an apostrophe."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get("/orders.csv")
def order_csv(request: Request, status: str = "", q: str = "", date_from: str = "", date_to: str = ""):
    require_admin(request)
    where, params = _order_filters(status, q, date_from, date_to)
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT o.*, (SELECT string_agg(oi.product_name || ' x ' || oi.quantity, '; ' ORDER BY oi.id)
                             FROM order_items oi WHERE oi.order_id = o.id) AS item_list
                FROM orders o WHERE {where} ORDER BY o.id DESC""",
            params,
        ).fetchall()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Order code", "Date (Nepal)", "Status", "Customer", "Phone", "Address", "Landmark",
                     "Area", "Items", "Subtotal", "Delivery fee", "Total", "Note"])
    for o in rows:
        writer.writerow([csv_safe(v) for v in (
            o["code"], o["created_at"].astimezone(NEPAL_TZ).strftime("%Y-%m-%d %H:%M"), o["status"],
            o["customer_name"], o["phone"], o["address"], o["landmark"], o["delivery_area_name"],
            o["item_list"], o["subtotal"], o["delivery_fee"], o["total"], o["note"],
        )])
    filename = f"orders-{datetime.now(NEPAL_TZ):%Y%m%d-%H%M}.csv"
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/orders/{order_id}")
def order_detail(request: Request, order_id: int):
    admin = require_admin(request)
    with get_conn() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id = %s", (order_id,)).fetchone()
        if not order:
            raise HTTPException(status_code=404)
        items = orders.items(conn, order_id)
    return page(request, "order_detail", admin, order=order, items=items, statuses=orders.STATUSES)


@router.post("/orders/{order_id}/status")
async def order_status(request: Request, order_id: int):
    require_admin(request)
    form = await checked_form(request)
    new_status = str(form.get("status", ""))
    with get_conn() as conn:
        if not orders.change_status(conn, order_id, new_status):
            raise HTTPException(status_code=400)
    flash(request, "admin.saved")
    return redirect(f"/admin/orders/{order_id}")


# ---------- Bulk inquiries ----------

@router.get("/inquiries")
def inquiry_list(request: Request, status: str = ""):
    admin = require_admin(request)
    with get_conn() as conn:
        if status in INQUIRY_STATUSES:
            rows = conn.execute("SELECT * FROM inquiries WHERE status = %s ORDER BY id DESC", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM inquiries ORDER BY (status = 'new') DESC, id DESC LIMIT 500").fetchall()
    return page(request, "inquiries", admin, inquiries=rows, status=status, statuses=INQUIRY_STATUSES)


@router.get("/inquiries/{inquiry_id}")
def inquiry_detail(request: Request, inquiry_id: int):
    admin = require_admin(request)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM inquiries WHERE id = %s", (inquiry_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404)
    return page(request, "inquiry_detail", admin, inquiry=row, statuses=INQUIRY_STATUSES, errors={})


@router.post("/inquiries/{inquiry_id}")
async def inquiry_update(request: Request, inquiry_id: int):
    require_admin(request)
    form = await checked_form(request)
    status = str(form.get("status", ""))
    if status not in INQUIRY_STATUSES:
        raise HTTPException(status_code=400)
    notes = clean_text(form.get("admin_notes"), 2000)
    amount_text = clean_text(form.get("quotation_amount"), 12)
    amount = parse_int(amount_text, default=-1, low=0) if amount_text else None
    if amount == -1:
        amount = None
    with get_conn() as conn:
        conn.execute(
            """UPDATE inquiries SET status = %s, admin_notes = %s, quotation_amount = %s,
                   called_at = CASE WHEN %s IN ('called', 'quoted') AND called_at IS NULL
                                    THEN now() ELSE called_at END,
                   updated_at = now()
               WHERE id = %s""",
            (status, notes, amount, status, inquiry_id),
        )
    flash(request, "admin.saved")
    return redirect(f"/admin/inquiries/{inquiry_id}")


# ---------- Starter kits ----------

KIT_ROWS = 12  # product rows shown on the kit form


@router.get("/kits")
def kit_list(request: Request):
    admin = require_admin(request)
    with get_conn() as conn:
        rows = kits.list_kits(conn, visible_only=False)
    return page(request, "kits", admin, kits=rows)


def _kit_form(request, admin, conn, kit, values, items, errors, status_code=200):
    products = conn.execute(
        "SELECT id, name_en, unit, price FROM products ORDER BY name_en").fetchall()
    rows = list(items) + [(None, 1)] * max(KIT_ROWS - len(items), 0)
    return templates.TemplateResponse(request, "admin/kit_form.html", {
        "admin": admin, "kit": kit, "values": values, "rows": rows,
        "products": products, "errors": errors,
    }, status_code=status_code)


@router.get("/kits/new")
def kit_new(request: Request):
    admin = require_admin(request)
    with get_conn() as conn:
        return _kit_form(request, admin, conn, None, {
            "name_en": "", "name_ne": "", "description_en": "", "description_ne": "",
            "is_visible": True, "sort_order": 0}, [], {})


@router.get("/kits/{kit_id}")
def kit_edit(request: Request, kit_id: int):
    admin = require_admin(request)
    with get_conn() as conn:
        kit = kits.get_kit(conn, kit_id)
        if not kit:
            raise HTTPException(status_code=404)
        items = [(r["product_id"], r["quantity"]) for r in conn.execute(
            "SELECT product_id, quantity FROM kit_items WHERE kit_id = %s", (kit_id,)).fetchall()]
        return _kit_form(request, admin, conn, kit, dict(kit), items, {})


async def _save_kit(request: Request, kit_id: int | None):
    admin = require_admin(request)
    form = await checked_form(request)
    values = {
        "name_en": clean_text(form.get("name_en"), 120),
        "name_ne": clean_text(form.get("name_ne"), 120),
        "description_en": clean_text(form.get("description_en"), 2000),
        "description_ne": clean_text(form.get("description_ne"), 2000),
        "is_visible": form.get("is_visible") == "on",
        "sort_order": parse_int(form.get("sort_order"), default=0, low=-1000, high=1000),
    }
    product_ids = form.getlist("product_id")
    quantities = form.getlist("quantity")
    items = {}
    for pid, qty in zip(product_ids, quantities):
        pid_n = parse_int(pid, default=0, low=1)
        qty_n = parse_int(qty, default=0, low=1, high=10000)
        if pid_n and qty_n:
            items[pid_n] = qty_n
    errors = {}
    if not values["name_en"]:
        errors["name_en"] = "Name is required."
    with get_conn() as conn:
        valid_ids = {r["id"] for r in conn.execute("SELECT id FROM products").fetchall()}
        items = {pid: q for pid, q in items.items() if pid in valid_ids}
        if not items:
            errors["items"] = "Add at least one product."
        kit = kits.get_kit(conn, kit_id) if kit_id else None
        if kit_id and not kit:
            raise HTTPException(status_code=404)
        if errors:
            return _kit_form(request, admin, conn, kit, values, list(items.items()), errors, status_code=400)
        values["slug"] = unique_slug(conn, "kits", make_slug(values["name_en"]), kit_id)
        kit_id = kits.save_kit(conn, kit_id, values, list(items.items()))
    flash(request, "admin.saved")
    return redirect(f"/admin/kits/{kit_id}")


@router.post("/kits/new")
async def kit_create(request: Request):
    return await _save_kit(request, None)


@router.post("/kits/{kit_id}")
async def kit_update(request: Request, kit_id: int):
    return await _save_kit(request, kit_id)


@router.post("/kits/{kit_id}/delete")
async def kit_delete(request: Request, kit_id: int):
    require_admin(request)
    await checked_form(request)
    with get_conn() as conn:
        conn.execute("DELETE FROM kits WHERE id = %s", (kit_id,))
    flash(request, "admin.deleted")
    return redirect("/admin/kits")


# ---------- Analytics (own data only, no third-party trackers) ----------

@router.get("/analytics")
def analytics(request: Request, days: str = "30"):
    admin = require_admin(request)
    period = int(days) if days in ("7", "30", "90", "365") else 30
    with get_conn() as conn:
        viewed = conn.execute(
            """SELECT p.id, p.name_en, SUM(v.view_count) AS views
               FROM product_views v JOIN products p ON p.id = v.product_id
               WHERE v.view_date > CURRENT_DATE - %s
               GROUP BY p.id ORDER BY views DESC LIMIT 10""", (period,)).fetchall()
        ordered = conn.execute(
            """SELECT oi.product_name, SUM(oi.quantity) AS qty, SUM(oi.line_total) AS value,
                      COUNT(DISTINCT oi.order_id) AS orders
               FROM order_items oi JOIN orders o ON o.id = oi.order_id
               WHERE o.status <> 'cancelled' AND o.created_at > now() - make_interval(days => %s)
               GROUP BY oi.product_name ORDER BY qty DESC LIMIT 10""", (period,)).fetchall()
        by_area = conn.execute(
            """SELECT delivery_area_name AS area, COUNT(*) AS orders, SUM(total) AS value
               FROM orders WHERE status <> 'cancelled' AND created_at > now() - make_interval(days => %s)
               GROUP BY delivery_area_name ORDER BY orders DESC""", (period,)).fetchall()
        per_day_rows = conn.execute(
            """SELECT (created_at AT TIME ZONE 'Asia/Kathmandu')::date AS day, COUNT(*) AS orders,
                      SUM(total) AS value
               FROM orders WHERE status <> 'cancelled' AND created_at > now() - make_interval(days => %s)
               GROUP BY day ORDER BY day""", (min(period, 90),)).fetchall()
        totals = conn.execute(
            """SELECT COUNT(*) AS orders, COALESCE(SUM(total), 0) AS value,
                      COALESCE(ROUND(AVG(total)), 0) AS average
               FROM orders WHERE status <> 'cancelled' AND created_at > now() - make_interval(days => %s)""",
            (period,)).fetchone()

    # Fill in days with no orders so the chart has no gaps.
    by_day = {r["day"]: r for r in per_day_rows}
    today = datetime.now(NEPAL_TZ).date()
    chart_days = min(period, 90)
    per_day = [{"day": d, "orders": by_day[d]["orders"] if d in by_day else 0}
               for d in (today - timedelta(days=i) for i in range(chart_days - 1, -1, -1))]
    max_day = max((d["orders"] for d in per_day), default=0) or 1

    return page(request, "analytics", admin, viewed=viewed, ordered=ordered, by_area=by_area,
                per_day=per_day, max_day=max_day, totals=totals, period=period,
                max_views=max((r["views"] for r in viewed), default=1) or 1,
                max_qty=max((r["qty"] for r in ordered), default=1) or 1,
                max_area=max((r["orders"] for r in by_area), default=1) or 1)


# ---------- Settings ----------

@router.get("/settings")
def settings_page(request: Request):
    admin = require_admin(request)
    with get_conn() as conn:
        site_settings.clear_cache()
        values = site_settings.get_all(conn)
        raw_whatsapp = conn.execute("SELECT value FROM settings WHERE key = 'whatsapp_number'").fetchone()
        if raw_whatsapp:
            values = {**values, "whatsapp_number": raw_whatsapp["value"]}
        areas = site_settings.delivery_areas(conn, active_only=False)
        categories = catalog.categories_with_counts(conn)
    return page(request, "settings", admin, values=values, errors={}, areas=areas, categories=categories)


@router.post("/settings")
async def settings_save(request: Request):
    admin = require_admin(request)
    form = await checked_form(request)
    values, errors = site_settings.validate(form)
    with get_conn() as conn:
        if errors:
            areas = site_settings.delivery_areas(conn, active_only=False)
            categories = catalog.categories_with_counts(conn)
            return templates.TemplateResponse(request, "admin/settings.html", {
                "admin": admin, "values": values, "errors": errors, "areas": areas,
                "categories": categories}, status_code=400)
        site_settings.save(conn, values)
    flash(request, "admin.saved")
    return redirect("/admin/settings")


@router.post("/settings/areas")
async def area_save(request: Request):
    require_admin(request)
    form = await checked_form(request)
    area_id = parse_int(form.get("id"), default=0, low=1)
    name_en = clean_text(form.get("name_en"), 80)
    name_ne = clean_text(form.get("name_ne"), 80)
    fee = parse_int(form.get("fee"), default=-1, low=0, high=100000)
    sort_order = parse_int(form.get("sort_order"), default=0, low=-1000, high=1000)
    is_active = form.get("is_active") == "on"
    if not name_en or fee < 0:
        flash(request, "admin.area_error", "error")
        return redirect("/admin/settings#areas")
    with get_conn() as conn:
        if area_id:
            conn.execute(
                """UPDATE delivery_areas SET name_en = %s, name_ne = %s, fee = %s, sort_order = %s,
                       is_active = %s WHERE id = %s""",
                (name_en, name_ne, fee, sort_order, is_active, area_id))
        else:
            conn.execute(
                """INSERT INTO delivery_areas (name_en, name_ne, fee, sort_order, is_active)
                   VALUES (%s, %s, %s, %s, %s) ON CONFLICT (name_en) DO NOTHING""",
                (name_en, name_ne, fee, sort_order, is_active))
    flash(request, "admin.saved")
    return redirect("/admin/settings#areas")


@router.post("/settings/categories")
async def category_save(request: Request):
    require_admin(request)
    form = await checked_form(request)
    cat_id = parse_int(form.get("id"), default=0, low=1)
    name_en = clean_text(form.get("name_en"), 80)
    name_ne = clean_text(form.get("name_ne"), 80)
    sort_order = parse_int(form.get("sort_order"), default=0, low=-1000, high=1000)
    if not name_en:
        flash(request, "admin.category_error", "error")
        return redirect("/admin/settings#categories")
    with get_conn() as conn:
        if cat_id:
            conn.execute("UPDATE categories SET name_en = %s, name_ne = %s, sort_order = %s WHERE id = %s",
                         (name_en, name_ne, sort_order, cat_id))
        else:
            slug = make_slug(name_en)[:60]
            conn.execute(
                """INSERT INTO categories (slug, name_en, name_ne, sort_order) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (slug) DO NOTHING""", (slug, name_en, name_ne, sort_order))
    flash(request, "admin.saved")
    return redirect("/admin/settings#categories")


# ---------- Change password ----------

@router.get("/password")
def password_form(request: Request):
    admin = require_admin(request)
    return page(request, "password", admin, error=None)


@router.post("/password")
async def password_save(request: Request):
    admin = require_admin(request)
    form = await checked_form(request)
    current = str(form.get("current", ""))[:200]
    new = str(form.get("new", ""))[:200]
    confirm = str(form.get("confirm", ""))[:200]
    with get_conn() as conn:
        row = conn.execute("SELECT password_hash FROM admins WHERE id = %s", (admin["id"],)).fetchone()
        error = None
        if not verify_password(current, row["password_hash"]):
            error = "Current password is wrong."
        elif new != confirm:
            error = "The two new passwords do not match."
        else:
            error = password_problem(new, admin["username"])
        if error:
            return templates.TemplateResponse(request, "admin/password.html",
                                              {"admin": admin, "error": error}, status_code=400)
        with conn.transaction():
            conn.execute(
                """UPDATE admins SET password_hash = %s, password_changed_at = now(),
                       session_version = session_version + 1 WHERE id = %s""",
                (hash_password(new), admin["id"]))
    # All sessions (including this one) are now invalid: log in again.
    request.session.clear()
    return redirect("/admin/login")
