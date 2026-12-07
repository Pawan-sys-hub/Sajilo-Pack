"""Customer-facing pages. Phase 1: home page only."""

from fastapi import APIRouter, Request

from app.templating import templates

router = APIRouter()


@router.get("/")
def home(request: Request):
    return templates.TemplateResponse(request, "home.html")
