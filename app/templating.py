"""Jinja2 environment with timezone-aware filters (store UTC, display clinic-local)."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import get_settings

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

NAV = [
    ("overview", "/", "layout-dashboard", "Overview"),
    ("appointments", "/appointments", "calendar-check", "Appointments"),
    ("doctors", "/doctors", "stethoscope", "Doctors"),
    ("schedule", "/schedule", "calendar-clock", "Doctor schedule"),
    ("branches", "/branches", "building-2", "Branches"),
    ("leaves", "/leaves", "plane", "Leaves"),
    ("patients", "/patients", "users", "Patients"),
]


def _local(dt: datetime) -> datetime:
    return dt.astimezone(get_settings().tz)


def local_dt(dt: datetime | None, fmt: str = "%a %d %b, %I:%M %p") -> str:
    return _local(dt).strftime(fmt).replace(" 0", " ") if dt else ""


def local_time(dt: datetime | None) -> str:
    return _local(dt).strftime("%I:%M %p").lstrip("0") if dt else ""


def hhmm12(s: str) -> str:
    h, m = map(int, s.split(":"))
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def range12(start: str, end: str) -> str:
    """'15:00','19:00' -> '3:00 – 7:00 PM' (meridiem shown once when shared)."""
    a, b = hhmm12(start), hhmm12(end)
    return f"{a[:-3]} – {b}" if a[-2:] == b[-2:] else f"{a} – {b}"


def short_date(d: date | str) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return d.strftime("%a %d %b").replace(" 0", " ")


templates.env.filters.update(local_dt=local_dt, local_time=local_time, hhmm12=hhmm12, range12=range12, short_date=short_date)


async def page(request: Request, template: str, db, active: str, **ctx):
    """Render a full page with the shared layout context (nav, branch filter, user)."""
    branches = [
        {"id": str(b["_id"]), "name": b["name"]}
        async for b in db.branches.find({"active": True}).sort("name", 1)
    ]
    return templates.TemplateResponse(
        request,
        template,
        {"nav": NAV, "active": active, "nav_branches": branches, "user_email": request.session.get("admin", ""), **ctx},
    )
