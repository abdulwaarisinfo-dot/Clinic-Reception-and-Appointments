"""FastAPI app factory."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from urllib.parse import quote
import logging
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import HTMLResponse

from app.config import get_settings
from app.db import close_client, get_db, startup_checks
from app.routers.api_public import create_api_app
from app.routers import appointments, auth, branches, dashboard, doctors, leaves, patients, schedules, ws
from app.security import AuthRequired
from app.services.errors import ServiceError
from app.validation import friendly

BASE = Path(__file__).parent


def _error_page(code: int, title: str, body: str) -> HTMLResponse:
    html = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{title} · Clinic Admin</title>"
        '<style>body{font-family:Inter,system-ui,sans-serif;background:#f9fafb;color:#111827;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0}'
        '.c{background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:32px;max-width:380px;text-align:center}'
        'p{color:#6b7280;font-size:14px}a{display:inline-block;margin-top:8px;background:#0d9488;color:#fff;padding:8px 16px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:500}</style>'
        f'</head><body><div class="c"><h1 style="font-size:20px;margin:0 0 8px">{title}</h1><p>{body}</p><a href="/">Back to overview</a></div></body></html>'
    )
    return HTMLResponse(html, status_code=code)


def create_app(db_factory=get_db) -> FastAPI:
    """db_factory is injectable so startup can be tested against a mock or a real Mongo."""
    s = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await startup_checks(db_factory())
        yield
        close_client()

    # The dashboard has no public docs; the API (mounted below) serves its own /api/v1/docs.
    app = FastAPI(title="Dental Clinic Admin", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        SessionMiddleware, secret_key=s.SECRET_KEY, session_cookie="clinic_session",
        max_age=60 * 60 * 10, same_site="lax", https_only=False,
    )
    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

    @app.exception_handler(AuthRequired)
    async def _auth(request: Request, exc: AuthRequired):
        if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
            return RedirectResponse(f"/login?next={quote(request.url.path)}", status_code=303)
        return JSONResponse({"detail": "Please sign in again."}, status_code=401)

    @app.exception_handler(ServiceError)
    async def _service(request: Request, exc: ServiceError):
        return JSONResponse({"detail": exc.message, **exc.extra}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        errors = dict(friendly(e) for e in exc.errors())
        return JSONResponse({"detail": "Please check the highlighted fields.", "errors": errors}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        if "text/html" in request.headers.get("accept", "") and exc.status_code in (404, 405):
            return _error_page(404, "Page not found", "That page does not exist. Use the menu to get back on track.")
        return JSONResponse({"detail": exc.detail if isinstance(exc.detail, str) else "Request failed."}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _crash(request: Request, exc: Exception):
        logging.getLogger("clinic").exception("Unhandled error on %s", request.url.path)
        if "text/html" in request.headers.get("accept", ""):
            return _error_page(500, "Something went wrong", "The error has been logged. Please try again in a moment.")
        return JSONResponse({"detail": "Something went wrong on our side. Please try again."}, status_code=500)

    for r in (auth.router, dashboard.router, appointments.router, branches.router, doctors.router,
              schedules.router, leaves.router, patients.router, ws.router):
        app.include_router(r)
    app.state.api_app = create_api_app()
    app.mount("/api/v1", app.state.api_app)
    return app


app = create_app()
