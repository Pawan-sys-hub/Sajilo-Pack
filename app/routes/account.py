"""Customer account pages: sign up, log in, my orders, addresses, saved items, profile."""

import json
from datetime import date, datetime
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app import accounts, orders, site_settings
from app.accounts import current_customer, require_customer
from app.db import get_conn
from app.i18n import translate
from app.routes.helpers import checked_form, flash, redirect, wants_json
from app.security import clean_text, normalize_phone, password_problem, rate_limited, safe_next, verify_password
from app.templating import templates

router = APIRouter()


def page(request: Request, name: str, status_code: int = 200, **context):
    return templates.TemplateResponse(request, f"account/{name}.html", context, status_code=status_code)


def _next(request: Request, value: str | None = None) -> str:
    return safe_next(value if value is not None else request.query_params.get("next", ""), "/account")


# ---------- Sign up ----------

@router.get("/account/signup")
def signup_form(request: Request):
    if current_customer(request):
        return redirect(_next(request))
    return page(request, "signup", values={}, errors={}, next=_next(request))


@router.post("/account/signup")
async def signup_submit(request: Request):
    form = await checked_form(request)
    next_path = _next(request, str(form.get("next", "")))
    if form.get("website"):  # honeypot
        return redirect("/")
    if rate_limited(request, "signup"):
        raise HTTPException(status_code=429)
    values, errors = accounts.validate_signup(form)
    customer = None
    if not errors:
        with get_conn() as conn:
            customer = accounts.create_customer(conn, values)
        if customer is None:
            errors["phone"] = "account.err_phone_taken"
    if errors:
        values.pop("password", None)
        return page(request, "signup", status_code=400, values=values, errors=errors, next=next_path)
    accounts.start_session(request, customer)
    flash(request, "account.msg_welcome", name=customer["name"])
    return redirect(next_path)


# ---------- Log in / out ----------

@router.get("/account/login")
def login_form(request: Request):
    if current_customer(request):
        return redirect(_next(request))
    return page(request, "login", values={}, error=None, next=_next(request))


@router.post("/account/login")
async def login_submit(request: Request):
    form = await checked_form(request)
    next_path = _next(request, str(form.get("next", "")))
    phone_raw = clean_text(form.get("phone"), 20)
    password = str(form.get("password", ""))[:200]
    if rate_limited(request, "customer_login"):
        return page(request, "login", status_code=429, values={"phone_raw": phone_raw},
                    error="account.err_login", next=next_path)
    with get_conn() as conn:
        customer = accounts.attempt_login(conn, normalize_phone(phone_raw), password)
    if not customer:
        return page(request, "login", status_code=401, values={"phone_raw": phone_raw},
                    error="account.err_login", next=next_path)
    accounts.start_session(request, customer)
    if customer["must_change_password"]:
        flash(request, "account.msg_set_new_password", "error")
        return redirect("/account/password")
    if customer.get("failed_since_last"):
        # Someone typed a wrong password since the last visit: tell the owner.
        flash(request, "account.msg_failed_attempts", "error", count=customer["failed_since_last"])
    else:
        flash(request, "account.msg_logged_in", name=customer["name"])
    return redirect(next_path)


@router.post("/account/logout")
async def logout(request: Request):
    await checked_form(request)
    accounts.end_session(request)
    return redirect("/")


@router.get("/account/forgot")
def forgot(request: Request):
    return page(request, "forgot")


# ---------- Overview ----------

@router.get("/account")
def overview(request: Request):
    customer = require_customer(request)
    with get_conn() as conn:
        stats = accounts.order_stats(conn, customer["id"])
        recent = accounts.customer_orders(conn, customer["id"], limit=3)
        addresses = accounts.addresses(conn, customer["id"])
        saved_count = len(accounts.saved_ids(conn, customer["id"]))
    return page(request, "overview", customer=customer, stats=stats, recent=recent,
                default_address=addresses[0] if addresses else None, address_count=len(addresses),
                saved_count=saved_count, section="overview")


# ---------- Orders ----------

@router.get("/account/orders")
def my_orders(request: Request):
    customer = require_customer(request)
    with get_conn() as conn:
        rows = accounts.customer_orders(conn, customer["id"])
    return page(request, "orders", customer=customer, orders=rows, section="orders")


def _own_order(conn, customer: dict, code: str) -> dict:
    order = orders.get_by_code(conn, code.upper()[:20])
    if not order or order["customer_id"] != customer["id"]:
        raise HTTPException(status_code=404)
    return order


@router.get("/account/orders/{code}")
def my_order(request: Request, code: str):
    customer = require_customer(request)
    with get_conn() as conn:
        order = _own_order(conn, customer, code)
        items = orders.items(conn, order["id"])
    return page(request, "order", customer=customer, order=order, items=items,
                timeline=orders.TIMELINE, section="orders")


@router.post("/account/orders/{code}/cancel")
async def cancel_order(request: Request, code: str):
    customer = require_customer(request)
    await checked_form(request)
    with get_conn() as conn:
        order = _own_order(conn, customer, code)
        if orders.cancel_by_customer(conn, order["id"], customer["id"]):
            flash(request, "account.msg_cancelled")
        else:
            flash(request, "account.err_cannot_cancel", "error")
    return redirect(f"/account/orders/{order['code']}")


# ---------- Addresses ----------

@router.get("/account/addresses")
def address_list(request: Request):
    customer = require_customer(request)
    with get_conn() as conn:
        rows = accounts.addresses(conn, customer["id"])
    return page(request, "addresses", customer=customer, addresses=rows, max_addresses=accounts.MAX_ADDRESSES,
                section="addresses")


def _address_form(request, conn, customer, address, values, errors, status_code=200):
    return page(request, "address_form", status_code=status_code, customer=customer, address=address,
                values=values, errors=errors, areas=site_settings.delivery_areas(conn), section="addresses",
                next=_next(request, request.query_params.get("next", "/account/addresses")))


@router.get("/account/addresses/new")
def address_new(request: Request):
    customer = require_customer(request)
    with get_conn() as conn:
        values = {"recipient": customer["name"], "phone_raw": customer["phone"], "is_default": False}
        return _address_form(request, conn, customer, None, values, {})


@router.get("/account/addresses/{address_id}")
def address_edit(request: Request, address_id: int):
    customer = require_customer(request)
    with get_conn() as conn:
        address = accounts.get_address(conn, customer["id"], address_id)
        if not address:
            raise HTTPException(status_code=404)
        values = {**address, "phone_raw": address["phone"], "area": str(address["area_id"] or "")}
        return _address_form(request, conn, customer, address, values, {})


async def _address_save(request: Request, address_id: int | None):
    customer = require_customer(request)
    form = await checked_form(request)
    next_path = safe_next(str(form.get("next", "")), "/account/addresses")
    with get_conn() as conn:
        address = None
        if address_id:
            address = accounts.get_address(conn, customer["id"], address_id)
            if not address:
                raise HTTPException(status_code=404)
        values, errors = accounts.validate_address(form, site_settings.delivery_areas(conn))
        if errors:
            return _address_form(request, conn, customer, address, values, errors, status_code=400)
        saved = accounts.save_address(conn, customer["id"], values, address_id)
    if saved is None:
        flash(request, "account.err_too_many_addresses", "error")
    else:
        flash(request, "account.msg_address_saved")
    return redirect(next_path)


@router.post("/account/addresses/new")
async def address_create(request: Request):
    return await _address_save(request, None)


@router.post("/account/addresses/{address_id}")
async def address_update(request: Request, address_id: int):
    return await _address_save(request, address_id)


@router.post("/account/addresses/{address_id}/delete")
async def address_delete(request: Request, address_id: int):
    customer = require_customer(request)
    await checked_form(request)
    with get_conn() as conn:
        accounts.delete_address(conn, customer["id"], address_id)
    flash(request, "account.msg_address_deleted")
    return redirect("/account/addresses")


@router.post("/account/addresses/{address_id}/default")
async def address_default(request: Request, address_id: int):
    customer = require_customer(request)
    await checked_form(request)
    with get_conn() as conn:
        accounts.set_default_address(conn, customer["id"], address_id)
    flash(request, "account.msg_address_saved")
    return redirect("/account/addresses")


# ---------- Saved items ----------

@router.get("/account/saved")
def saved_list(request: Request):
    customer = require_customer(request)
    with get_conn() as conn:
        products = accounts.saved_products(conn, customer["id"])
    return page(request, "saved", customer=customer, products=products, section="saved")


@router.post("/saved/{product_id}")
async def saved_toggle(request: Request, product_id: int):
    form = await checked_form(request)
    customer = current_customer(request)
    next_path = safe_next(str(form.get("next", "")), "/account/saved")
    if customer is None:
        if wants_json(request):
            return JSONResponse({"ok": False, "login": "/account/login?next=" + quote(next_path, safe="/"),
                                 "message": translate("account.login_to_save")}, status_code=401)
        flash(request, "account.login_to_save", "error")
        return redirect("/account/login?next=" + quote(next_path, safe="/"))
    with get_conn() as conn:
        now_saved = accounts.toggle_saved(conn, customer["id"], product_id)
    key = "account.msg_saved" if now_saved else "account.msg_unsaved"
    if wants_json(request):
        return JSONResponse({"ok": True, "saved": now_saved, "message": translate(key)})
    flash(request, key)
    return redirect(next_path)


# ---------- Profile, password, delete ----------

def _profile_page(request, customer, values, errors, status_code=200):
    with get_conn() as conn:
        events = accounts.recent_events(conn, customer["id"])
    return page(request, "profile", status_code=status_code, customer=customer, values=values,
                errors=errors, events=events, section="profile")


@router.get("/account/profile")
def profile(request: Request):
    customer = require_customer(request)
    return _profile_page(request, customer, customer, {})


@router.post("/account/profile")
async def profile_save(request: Request):
    customer = require_customer(request)
    form = await checked_form(request)
    values = {
        "name": clean_text(form.get("name"), 80),
        "email": clean_text(form.get("email"), 120).lower(),
        "business_name": clean_text(form.get("business_name"), 120),
    }
    errors = {}
    if len(values["name"]) < 2:
        errors["name"] = "checkout.err_name"
    if values["email"] and not accounts.EMAIL_PATTERN.match(values["email"]):
        errors["email"] = "account.err_email"
    if errors:
        return _profile_page(request, customer, {**customer, **values}, errors, status_code=400)
    with get_conn() as conn, conn.transaction():
        conn.execute("UPDATE customers SET name = %s, email = %s, business_name = %s WHERE id = %s",
                     (values["name"], values["email"], values["business_name"], customer["id"]))
        accounts.log_event(conn, customer["id"], "profile_updated")
    flash(request, "account.msg_profile_saved")
    return redirect("/account/profile")


@router.get("/account/password")
def password_form(request: Request):
    customer = require_customer(request, allow_password_change=True)
    return page(request, "password", customer=customer, error=None, section="profile")


@router.post("/account/password")
async def password_save(request: Request):
    customer = require_customer(request, allow_password_change=True)
    form = await checked_form(request)
    current = str(form.get("current", ""))[:200]
    new = str(form.get("new", ""))[:200]
    confirm = str(form.get("confirm", ""))[:200]
    if rate_limited(request, "password_check"):
        return page(request, "password", status_code=429, customer=customer,
                    error="account.err_too_many", section="profile")
    with get_conn() as conn:
        row = conn.execute("SELECT password_hash FROM customers WHERE id = %s", (customer["id"],)).fetchone()
        error = None
        if not verify_password(current, row["password_hash"]):
            error = "account.err_current_password"
        elif password_problem(new, min_length=accounts.CUSTOMER_PASSWORD_MIN):
            error = "account.err_password"
        elif accounts.weak_password(new, customer["phone"], customer["name"]):
            error = "account.err_password_weak"
        elif new == current:
            error = "account.err_password_same"
        elif new != confirm:
            error = "account.err_confirm"
        if error:
            return page(request, "password", status_code=400, customer=customer, error=error, section="profile")
        accounts.change_password(conn, customer["id"], new)
        fresh = conn.execute(f"SELECT {accounts.PUBLIC_COLUMNS} FROM customers WHERE id = %s",
                             (customer["id"],)).fetchone()
    # Other devices are logged out; this one stays logged in with the new version.
    accounts.start_session(request, fresh)
    flash(request, "account.msg_password_changed")
    return redirect("/account")


@router.post("/account/delete")
async def delete_account(request: Request):
    customer = require_customer(request)
    form = await checked_form(request)
    password = str(form.get("password", ""))[:200]
    if rate_limited(request, "password_check"):
        flash(request, "account.err_too_many", "error")
        return redirect("/account/profile#delete")
    with get_conn() as conn:
        row = conn.execute("SELECT password_hash FROM customers WHERE id = %s", (customer["id"],)).fetchone()
        if not verify_password(password, row["password_hash"]):
            flash(request, "account.err_current_password", "error")
            return redirect("/account/profile#delete")
        accounts.delete_account(conn, customer["id"])
    accounts.end_session(request)
    flash(request, "account.msg_deleted")
    return redirect("/")


# ---------- Security: log out other devices, download my data ----------

@router.post("/account/logout-everywhere")
async def logout_everywhere(request: Request):
    """Lost phone or used a shared computer: end every other session.
    This device stays logged in."""
    customer = require_customer(request)
    await checked_form(request)
    with get_conn() as conn:
        fresh = accounts.end_all_sessions(conn, customer["id"])
    accounts.start_session(request, fresh)
    flash(request, "account.msg_logged_out_everywhere")
    return redirect("/account/profile#security")


def _json_default(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(type(value).__name__)


@router.post("/account/data")
async def download_data(request: Request):
    """Everything the shop keeps about this customer, as a JSON file.
    POST (with the CSRF token) so another site cannot trigger the download."""
    customer = require_customer(request)
    await checked_form(request)
    if rate_limited(request, "data_export"):
        raise HTTPException(status_code=429)
    with get_conn() as conn, conn.transaction():
        data = accounts.export_data(conn, customer["id"])
        accounts.log_event(conn, customer["id"], "data_download")
    body = json.dumps(data, default=_json_default, ensure_ascii=False, indent=2)
    return Response(body, media_type="application/json", headers={
        "Content-Disposition": 'attachment; filename="sajilo-pack-my-data.json"',
        "Cache-Control": "no-store",
    })
