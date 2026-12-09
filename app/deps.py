from __future__ import annotations

from bson import ObjectId
from bson.errors import InvalidId

from fastapi import Request

from app.services.errors import NotFound


def get_database(request: Request):
    """The database for this app. The dashboard and the public API each get their own source
    (see create_app), so sample data can never be reached through the API."""
    return request.app.state.db_factory()


def oid(value: str, what: str = "record") -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise NotFound(f"That {what} could not be found.") from None


def origin(request) -> str | None:
    """Browser-tab id sent by the dashboard, echoed in live events so a tab can skip its own toast."""
    return request.headers.get("x-client-id")
