"""Startup hook: ping, index creation, failure path, HTML error pages."""
import os

import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

from app.db import startup_checks
from app.main import create_app


async def test_startup_checks_creates_guard_index_on_mock():
    db = AsyncMongoMockClient(tz_aware=True)["t"]
    await startup_checks(db)
    info = await db.appointments.index_information()
    assert info["uniq_doctor_start_active"]["unique"]


async def test_startup_checks_idempotent():
    db = AsyncMongoMockClient(tz_aware=True)["t"]
    await startup_checks(db)
    await startup_checks(db)


async def test_unreachable_mongo_gives_plain_error():
    class Dead:
        async def command(self, *a, **k):
            raise ConnectionError("nope")
    with pytest.raises(RuntimeError, match="Cannot reach MongoDB"):
        await startup_checks(Dead())


def test_lifespan_runs_startup_with_injected_db():
    db = AsyncMongoMockClient(tz_aware=True)["t"]
    with TestClient(create_app(db_factory=lambda: db)):
        pass


def test_app_refuses_to_boot_when_mongo_down():
    class Dead:
        async def command(self, *a, **k):
            raise ConnectionError("nope")
    with pytest.raises(RuntimeError, match="Cannot reach MongoDB"):
        with TestClient(create_app(db_factory=lambda: Dead())):
            pass


def test_html_404_is_friendly_and_json_404_stays_json():
    db = AsyncMongoMockClient(tz_aware=True)["t"]
    with TestClient(create_app(db_factory=lambda: db)) as c:
        r = c.get("/nope", headers={"accept": "text/html"})
        assert r.status_code == 404 and "Page not found" in r.text
        r = c.get("/nope", headers={"accept": "application/json"})
        assert r.status_code == 404 and "detail" in r.json()


@pytest.mark.skipif(not os.getenv("MONGO_URI"), reason="needs a real MongoDB (MONGO_URI)")
async def test_real_mongo_startup_creates_indexes():
    from app.db import get_db
    db = get_db()
    await startup_checks(db)
    info = await db.appointments.index_information()
    assert info["uniq_doctor_start_active"]["unique"]
    assert "partialFilterExpression" in info["uniq_doctor_start_active"]
