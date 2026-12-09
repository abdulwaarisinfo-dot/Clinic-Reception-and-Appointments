from urllib.parse import urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app.security import verify_login
from app.templating import templates

router = APIRouter()


def _safe_next(url: str) -> str:
    # Only allow same-site relative paths (no open redirect).
    p = urlparse(url)
    return url if url.startswith("/") and not url.startswith("//") and not p.netloc else "/"


@router.get("/login")
async def login_page(request: Request, next: str = "/"):
    if request.session.get("admin"):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"next": _safe_next(next), "error": None, "email": ""})


@router.post("/login")
async def login(request: Request, email: str = Form(""), password: str = Form(""), next: str = Form("/")):
    if verify_login(email, password):
        request.session.clear()
        request.session["admin"] = email.strip().lower()
        return RedirectResponse(_safe_next(next), status_code=303)
    return templates.TemplateResponse(
        request, "login.html",
        {"next": _safe_next(next), "error": "That email or password is not correct.", "email": email},
        status_code=401,
    )


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
