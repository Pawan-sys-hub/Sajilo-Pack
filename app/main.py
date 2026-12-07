"""Creates the FastAPI app: routes, static files, security headers, error pages."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import db
from app.config import BASE_DIR, check_secret_key, settings
from app.routes import public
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_secret_key()
    db.open_pool()
    yield
    db.close_pool()


# docs_url/redoc_url/openapi_url = None: no public API docs. debug stays off.
app = FastAPI(
    title="Sajilo Pack",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    debug=False,
    lifespan=lifespan,
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    # HSTS only makes sense (and is only safe) when the site is on HTTPS.
    if settings.cookie_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(public.router)


# ---------- Generic error pages (never show internal details) ----------

@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return templates.TemplateResponse(request, "errors/404.html", status_code=404)
    return templates.TemplateResponse(
        request, "errors/error.html", {"status_code": exc.status_code}, status_code=exc.status_code
    )


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    # Log the error type and path only: no request body, so no phone/address in logs.
    log.error("Unhandled %s on %s", type(exc).__name__, request.url.path)
    response = templates.TemplateResponse(
        request, "errors/error.html", {"status_code": 500}, status_code=500
    )
    # This handler runs outside the header middleware, so add headers here too.
    response.headers.update(SECURITY_HEADERS)
    return response
