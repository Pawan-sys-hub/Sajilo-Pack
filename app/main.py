"""Creates the FastAPI app: sessions, security checks and headers, routes, error pages."""

import logging
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import db
from app.accounts import CustomerRequired
from app.auth import AdminRequired
from app.config import BASE_DIR, check_secret_key, settings
from app.i18n import LANG_COOKIE, current_lang, pick_lang
from app.routes import account, admin, public, shop
from app.templating import templates

log = logging.getLogger("sajilopack")

# Content Security Policy: only our own files. No inline scripts or styles,
# no outside fonts, no third-party trackers.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), interest-cohort=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}

# Pages with personal data or admin content must never be cached.
PRIVATE_PREFIXES = ("/admin", "/cart", "/checkout", "/order", "/bulk", "/account", "/saved")
MAX_BODY_BYTES = 6 * 1024 * 1024  # biggest allowed request (photo upload + form)
UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_secret_key()
    db.open_pool()
    yield
    db.close_pool()


# docs_url/redoc_url/openapi_url = None: no public API docs. debug stays off.
app = FastAPI(
    title="Sajilo Pack", docs_url=None, redoc_url=None, openapi_url=None,
    debug=False, lifespan=lifespan,
)


def _origin_allowed(request: Request) -> bool:
    """For form posts: the Origin (or Referer) must be this site.
    Browsers always send Origin on cross-site posts, so attacks are blocked;
    the CSRF token in each form is the second layer."""
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer")
        if not referer:
            return True  # no header at all: rely on the CSRF token
        parts = urlsplit(referer)
        origin = f"{parts.scheme}://{parts.netloc}"
    own = {f"{request.url.scheme}://{request.headers.get('host', '')}", settings.site_url}
    return origin in own


@app.middleware("http")
async def site_middleware(request: Request, call_next):
    # 1. Language for this request (from the cookie).
    current_lang.set(pick_lang(request.cookies.get(LANG_COOKIE)))

    # 2. Refuse oversized bodies and cross-site form posts.
    if request.method in UNSAFE_METHODS:
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > MAX_BODY_BYTES:
            response = PlainTextResponse("Request too large.", status_code=413)
        elif not _origin_allowed(request):
            response = PlainTextResponse("Cross-site request refused.", status_code=403)
        else:
            response = await call_next(request)
    else:
        response = await call_next(request)

    # 3. Security headers on every response.
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if settings.cookie_secure:  # HSTS only when the site is on HTTPS
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith(PRIVATE_PREFIXES):
        response.headers["Cache-Control"] = "no-store"
    return response


# Signed (not encrypted) cookie session: holds the cart, CSRF token and admin login.
# HttpOnly is always on. SameSite=Lax. Secure when COOKIE_SECURE=true.
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key or "not-set",
    session_cookie="sp_session",
    max_age=14 * 24 * 3600,
    same_site="lax",
    https_only=settings.cookie_secure,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(public.router)
app.include_router(shop.router)
app.include_router(account.router)
app.include_router(admin.router)


# ---------- Error pages (never show internal details) ----------

@app.exception_handler(AdminRequired)
async def admin_required(request: Request, exc: AdminRequired):
    return RedirectResponse("/admin/login", status_code=303)


@app.exception_handler(CustomerRequired)
async def customer_required(request: Request, exc: CustomerRequired):
    if exc.change_password:
        return RedirectResponse("/account/password", status_code=303)
    return RedirectResponse("/account/login?next=" + quote(exc.next_path, safe="/"), status_code=303)


@app.exception_handler(RequestValidationError)
async def bad_input(request: Request, exc: RequestValidationError):
    # e.g. /admin/orders/abc: answer "not found" instead of a JSON error description.
    return templates.TemplateResponse(request, "errors/404.html", status_code=404)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return templates.TemplateResponse(request, "errors/404.html", status_code=404)
    kind = "csrf" if exc.detail == "csrf" else ("busy" if exc.status_code == 429 else "other")
    return templates.TemplateResponse(
        request, "errors/error.html", {"status_code": exc.status_code, "kind": kind},
        status_code=exc.status_code,
    )


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    # Log the error type and path only: no form data, so no phone/address in logs.
    log.error("Unhandled %s on %s", type(exc).__name__, request.url.path)
    response = templates.TemplateResponse(
        request, "errors/error.html", {"status_code": 500, "kind": "other"}, status_code=500
    )
    response.headers.update(SECURITY_HEADERS)  # this handler runs outside the middleware
    return response
