"""Cart, checkout, order confirmation, order status, reorder, starter kits, bulk inquiry."""

import re
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app import accounts, cart, kits, orders, site_settings
from app.accounts import current_customer, require_customer
from app.db import get_conn
from app.i18n import translate
from app.routes.helpers import checked_form, flash, redirect, wants_json
from app.security import (clean_text, normalize_phone, parse_int, rate_limited, safe_next)
from app.templating import templates

router = APIRouter()

CODE_PATTERN = re.compile(r"^SP-[A-Z0-9]{6}$")
MY_ORDERS_LIMIT = 10


def _remember_order(request: Request, code: str) -> None:
    """Orders this browser placed or looked up (allows slip, reorder)."""
    codes = [c for c in request.session.get("my_orders", []) if c != code]
    request.session["my_orders"] = (codes + [code])[-MY_ORDERS_LIMIT:]


def _is_my_order(request: Request, code: str) -> bool:
    return code in request.session.get("my_orders", [])


# ---------- Cart ----------

@router.get("/cart")
def cart_page(request: Request):
    with get_conn() as conn:
        summary = cart.build(conn, cart.get_raw(request))
        areas = site_settings.delivery_areas(conn)
    return templates.TemplateResponse(request, "cart.html", {"cart": summary, "areas": areas})


@router.post("/cart/add")
async def cart_add(request: Request):
    form = await checked_form(request)
    product_id = parse_int(form.get("product_id"), default=0, low=1)
    qty = parse_int(form.get("qty"), default=1, low=1, high=cart.MAX_QTY)
    with get_conn() as conn:
        ok, message_key = cart.add(conn, request, product_id, qty)
    text = translate(message_key)
    if wants_json(request):
        return JSONResponse({"ok": ok, "message": text, "count": cart.count_items(request)},
                            status_code=200 if ok else 400)
    flash(request, message_key, "success" if ok else "error")
    return redirect(safe_next(str(form.get("next", "")), "/cart"))


@router.post("/cart/update")
async def cart_update(request: Request):
    form = await checked_form(request)
    product_id = parse_int(form.get("product_id"), default=0, low=1)
    # "qty" comes from the - / + buttons; "qty_typed" from the number box.
    qty_value = form.get("qty") if form.get("qty") is not None else form.get("qty_typed")
    qty = parse_int(qty_value, default=-1, low=0, high=cart.MAX_QTY)
    if form.get("action") == "remove":
        qty = 0
    if product_id and qty >= 0:
        cart.set_qty(request, product_id, qty)
        if qty == 0:
            flash(request, "cart.msg_removed")
    return redirect("/cart")


@router.post("/kits/{kit_id}/add")
async def kit_add(request: Request, kit_id: int):
    await checked_form(request)
    with get_conn() as conn:
        kit = kits.get_kit(conn, kit_id)
        if not kit or not kit["is_visible"]:
            raise HTTPException(status_code=404)
        added = skipped = 0
        for item in kits.kit_items(conn, kit_id):
            ok, _ = cart.add(conn, request, item["id"], item["kit_qty"]) if item["buyable"] else (False, "")
            added, skipped = (added + 1, skipped) if ok else (added, skipped + 1)
    flash(request, "kits.msg_added", count=added)
    if skipped:
        flash(request, "kits.msg_skipped", "error", count=skipped)
    return redirect("/cart")


# ---------- Checkout (customers must be logged in) ----------

NEW_ADDRESS = "new"


ORDER_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _checkout_page(request: Request, conn, customer: dict, values: dict, errors: dict, status: int = 200):
    raw = cart.get_raw(request)
    saved = accounts.addresses(conn, customer["id"])
    areas = site_settings.delivery_areas(conn)
    # Which address is chosen: the form's choice, else the default saved one, else "new".
    choice = values.get("address_id") or (str(saved[0]["id"]) if saved and saved[0]["area_active"] else NEW_ADDRESS)
    area_id = None
    chosen = next((a for a in saved if str(a["id"]) == choice), None)
    if chosen and chosen["area_active"]:
        area_id = chosen["area_id"]
    elif choice == NEW_ADDRESS:
        area_id = parse_int(values.get("area"), default=0, low=1) or None
    summary = cart.build(conn, raw, area_id)
    if choice == NEW_ADDRESS and not values.get("name"):
        values = {**values, "name": customer["name"], "phone_raw": customer["phone"]}
    # One-time key for this checkout: the same key twice = the same order (double click).
    if not ORDER_KEY_PATTERN.match(values.get("order_key") or ""):
        values = {**values, "order_key": secrets.token_urlsafe(18)}
    return templates.TemplateResponse(
        request, "checkout.html",
        {"cart": summary, "areas": areas, "saved_addresses": saved, "choice": choice,
         "values": values, "errors": errors, "customer": customer},
        status_code=status,
    )


@router.get("/checkout")
def checkout_page(request: Request):
    if not cart.get_raw(request):
        return redirect("/cart")
    customer = current_customer(request)
    if customer is None:
        flash(request, "account.login_to_order")
        return redirect("/account/login?next=/checkout")
    customer = require_customer(request)
    with get_conn() as conn:
        return _checkout_page(request, conn, customer, {}, {})


def validate_customer(form, areas: list[dict]) -> tuple[dict, dict]:
    """Check a new delivery address typed at checkout. Returns (clean values, errors by field)."""
    values = {
        "name": clean_text(form.get("name"), 80),
        "phone_raw": clean_text(form.get("phone"), 20),
        "address": clean_text(form.get("address"), 300),
        "landmark": clean_text(form.get("landmark"), 150),
        "note": clean_text(form.get("note"), 500),
        "area": clean_text(form.get("area"), 10),
    }
    errors = {}
    if len(values["name"]) < 2:
        errors["name"] = "checkout.err_name"
    phone = normalize_phone(values["phone_raw"])
    if not phone:
        errors["phone"] = "checkout.err_phone"
    values["phone"] = phone or ""
    if len(values["address"]) < 5:
        errors["address"] = "checkout.err_address"
    area_id = parse_int(values["area"], default=0, low=1)
    area = next((a for a in areas if a["id"] == area_id), None)
    if not area:
        errors["area"] = "checkout.err_area"
    return {**values, "area_row": area}, errors


@router.post("/checkout")
async def checkout_submit(request: Request):
    customer = require_customer(request)
    form = await checked_form(request)

    # Honeypot: real people never see or fill the "website" field; bots do.
    if form.get("website"):
        return redirect("/")
    if rate_limited(request, "checkout"):
        raise HTTPException(status_code=429)

    order_key = clean_text(form.get("order_key"), 64)
    order_key = order_key if ORDER_KEY_PATTERN.match(order_key) else None

    with get_conn() as conn:
        # Already placed with this key (double click, or "Place order" pressed
        # again after going back): show that order instead of making a second one.
        existing = orders.find_by_key(conn, customer["id"], order_key)
        if existing:
            cart.save_raw(request, {})
            _remember_order(request, existing)
            return redirect(f"/order/{existing}/thanks")

    raw = cart.get_raw(request)
    if not raw:
        return redirect("/cart")

    with get_conn() as conn:
        areas = site_settings.delivery_areas(conn)
        choice = clean_text(form.get("address_id"), 12) or NEW_ADDRESS
        if choice == NEW_ADDRESS:
            values, errors = validate_customer(form, areas)
        else:
            # A saved address: it must belong to THIS customer and its area must still be served.
            saved = accounts.get_address(conn, customer["id"], parse_int(choice, default=0, low=1))
            area = next((a for a in areas if saved and a["id"] == saved["area_id"]), None)
            values = {"note": clean_text(form.get("note"), 500), "area_row": area}
            errors = {}
            if not saved:
                errors["address_id"] = "checkout.err_address"
            elif not area:
                errors["address_id"] = "checkout.err_area"
            else:
                values.update(name=saved["recipient"], phone=saved["phone"], address=saved["address"],
                              landmark=saved["landmark"])
        values["address_id"] = choice
        values["order_key"] = order_key or ""
        shop = site_settings.get_all(conn)
        summary = cart.build(conn, raw, values["area_row"]["id"] if values["area_row"] else None)
        if summary["problems"] or summary["has_line_problems"]:
            errors["cart"] = "checkout.err_cart"
        elif summary["below_minimum"]:
            errors["cart"] = "checkout.err_minimum"
        if errors:
            return _checkout_page(request, conn, customer, values, errors, status=400)

        try:
            # NOTE: only the cart quantities and customer details are passed in.
            # Prices, totals and the delivery fee are calculated inside place().
            code = orders.place(conn, {**values, "customer_id": customer["id"]}, raw, values["area_row"],
                                shop["min_order"], shop["free_delivery_over"])
        except orders.DuplicateOrder:
            # Two clicks arrived at the same moment; the other one made the order.
            code = orders.find_by_key(conn, customer["id"], order_key)
            cart.save_raw(request, {})
            _remember_order(request, code)
            return redirect(f"/order/{code}/thanks")
        except orders.OrderError:
            errors["cart"] = "checkout.err_cart"
            return _checkout_page(request, conn, customer, values, errors, status=400)

        if choice == NEW_ADDRESS and form.get("save_address") == "on":
            accounts.save_address(conn, customer["id"], {
                "label": "", "recipient": values["name"], "phone": values["phone"],
                "area_id": values["area_row"]["id"], "address": values["address"],
                "landmark": values["landmark"], "is_default": False})

    cart.save_raw(request, {})
    _remember_order(request, code)
    return redirect(f"/order/{code}/thanks")


# ---------- After the order ----------

def _my_order_or_404(request: Request, conn, code: str) -> tuple[dict, list[dict]]:
    """Only the browser that placed (or looked up) an order can see its pages."""
    if not CODE_PATTERN.match(code):
        raise HTTPException(status_code=404)
    order = orders.get_by_code(conn, code)
    customer = current_customer(request)
    mine = _is_my_order(request, code) or (customer and order and order["customer_id"] == customer["id"])
    if not order or not mine:
        raise HTTPException(status_code=404)
    return order, orders.items(conn, order["id"])


def order_whatsapp_text(order: dict, items: list[dict]) -> str:
    """Prefilled WhatsApp message with the order summary (the customer sends it)."""
    lines = "\n".join(f"- {i['product_name']} x {i['quantity']} = Rs {i['line_total']:,}" for i in items)
    return translate("thanks.wa_message", code=order["code"], name=order["customer_name"],
                     items=lines, total=f"Rs {order['total']:,}", area=order["delivery_area_name"])


@router.get("/order/{code}/thanks")
def order_thanks(request: Request, code: str):
    with get_conn() as conn:
        order, items = _my_order_or_404(request, conn, code)
    return templates.TemplateResponse(request, "order_thanks.html", {
        "order": order, "items": items, "wa_text": order_whatsapp_text(order, items)})


@router.get("/order/{code}/slip")
def order_slip(request: Request, code: str):
    with get_conn() as conn:
        order, items = _my_order_or_404(request, conn, code)
    return templates.TemplateResponse(request, "order_slip.html", {"order": order, "items": items})


@router.get("/order-status")
def status_form(request: Request):
    return templates.TemplateResponse(request, "order_status.html", {"order": None, "values": {}, "error": None})


@router.post("/order-status")
async def status_lookup(request: Request):
    form = await checked_form(request)
    if form.get("website"):
        return redirect("/")
    if rate_limited(request, "status"):
        raise HTTPException(status_code=429)
    code = clean_text(form.get("code"), 20).upper().replace(" ", "")
    if code and not code.startswith("SP-") and len(code) == 6:
        code = "SP-" + code
    phone = normalize_phone(clean_text(form.get("phone"), 20))
    values = {"code": code, "phone": clean_text(form.get("phone"), 20)}

    order = items = None
    # BOTH code and phone must match. Never look up by phone alone.
    if CODE_PATTERN.match(code) and phone:
        with get_conn() as conn:
            order = orders.lookup(conn, code, phone)
            if order:
                items = orders.items(conn, order["id"])
    if not order:
        return templates.TemplateResponse(
            request, "order_status.html",
            {"order": None, "values": values, "error": "status.not_found"}, status_code=404,
        )
    _remember_order(request, code)
    return templates.TemplateResponse(
        request, "order_status.html",
        {"order": order, "items": items, "values": values, "error": None, "timeline": orders.TIMELINE},
    )


@router.post("/order/{code}/reorder")
async def reorder(request: Request, code: str):
    """Put the items of an old order back in the cart, at TODAY's prices."""
    await checked_form(request)
    with get_conn() as conn:
        order, items = _my_order_or_404(request, conn, code)
        added = skipped = 0
        for item in items:
            ok = False
            if item["product_id"]:
                ok, _ = cart.add(conn, request, item["product_id"], item["quantity"])
            added, skipped = (added + 1, skipped) if ok else (added, skipped + 1)
    flash(request, "reorder.msg_added", count=added)
    if skipped:
        flash(request, "reorder.msg_skipped", "error", count=skipped)
    return redirect("/cart")


# ---------- Hotel and bulk inquiry ----------

PREFERRED_TIMES = ("any", "morning", "afternoon", "evening")


@router.get("/bulk")
def bulk_form(request: Request):
    return templates.TemplateResponse(request, "bulk.html", {"values": {}, "errors": {}, "times": PREFERRED_TIMES})


@router.post("/bulk")
async def bulk_submit(request: Request):
    form = await checked_form(request)
    if form.get("website"):
        return redirect("/")
    if rate_limited(request, "inquiry"):
        raise HTTPException(status_code=429)

    values = {
        "name": clean_text(form.get("name"), 80),
        "business_name": clean_text(form.get("business_name"), 120),
        "phone_raw": clean_text(form.get("phone"), 20),
        "needs": clean_text(form.get("needs"), 1000),
        "rough_quantity": clean_text(form.get("rough_quantity"), 200),
        "preferred_time": str(form.get("preferred_time", "any")),
    }
    errors = {}
    if len(values["name"]) < 2:
        errors["name"] = "checkout.err_name"
    phone = normalize_phone(values["phone_raw"])
    if not phone:
        errors["phone"] = "checkout.err_phone"
    if len(values["needs"]) < 3:
        errors["needs"] = "bulk.err_needs"
    if values["preferred_time"] not in PREFERRED_TIMES:
        values["preferred_time"] = "any"
    if errors:
        return templates.TemplateResponse(
            request, "bulk.html", {"values": values, "errors": errors, "times": PREFERRED_TIMES},
            status_code=400,
        )
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO inquiries (name, business_name, phone, needs, rough_quantity, preferred_time)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (values["name"], values["business_name"], phone, values["needs"],
             values["rough_quantity"], values["preferred_time"]),
        )
    return templates.TemplateResponse(request, "bulk_thanks.html", {"name": values["name"]})
