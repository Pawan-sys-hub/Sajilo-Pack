"""Small helpers shared by the route files."""

from fastapi import Request
from fastapi.responses import RedirectResponse

from app.i18n import translate
from app.security import check_csrf


async def checked_form(request: Request, **limits):
    """Read a POSTed form and check its CSRF token (403 if wrong)."""
    form = await request.form(**limits)
    check_csrf(request, form)
    return form


def flash(request: Request, key: str, kind: str = "success", **values) -> None:
    """Message shown once on the next page (toast at the top)."""
    messages = request.session.get("flash", [])
    messages.append({"text": translate(key, **values), "kind": kind})
    request.session["flash"] = messages[-3:]


def wants_json(request: Request) -> bool:
    """True for our own JavaScript 'add to cart' requests."""
    return request.headers.get("x-requested-with") == "fetch"


def redirect(path: str) -> RedirectResponse:
    """303 redirect: after a POST, the browser loads the next page with GET."""
    return RedirectResponse(path, status_code=303)
