"""DATA_SOURCE: live (real MongoDB) or sample (in-memory, built in code, never persisted)."""
import logging
import random
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient
from pydantic import ValidationError

import app.db as dbmod
import app.sample_data as sample_data
from app.config import get_settings
from app.main import create_app

TZ = ZoneInfo("Asia/Karachi")
NOW = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 8)
LOGIN = {"email": "a@b.c", "password": "x"}
PAGES = ["/", "/appointments", "/schedule", "/doctors", "/branches", "/leaves", "/patients"]


@pytest.fixture
def sample_mode(monkeypatch):
    """A process configured for sample data, with a Motor client forbidden outright."""
    monkeypatch.setenv("DATA_SOURCE", "sample")
    monkeypatch.setenv("MONGO_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=100")  # must be ignored
    get_settings.cache_clear()
    monkeypatch.setattr(dbmod, "_client", None)

    def forbidden(*a, **k):
        raise AssertionError("a Motor client was created in sample mode")
    monkeypatch.setattr(dbmod, "AsyncIOMotorClient", forbidden)
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def logged_in(c: TestClient) -> TestClient:
    assert c.post("/login", data=LOGIN, follow_redirects=False).status_code == 303
    return c


# ---- the builder is pure --------------------------------------------------------------------

def test_build_dataset_is_pure_and_deterministic(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("the builder touched the database layer")
    monkeypatch.setattr(dbmod, "get_client", forbidden)
    monkeypatch.setattr(dbmod, "get_db", forbidden)
    state = random.getstate()
    a = sample_data.build_dataset(TODAY, NOW, TZ)
    assert random.getstate() == state                      # the global random generator is untouched
    b = sample_data.build_dataset(TODAY, NOW, TZ)
    assert a == b                                          # same inputs, identical output (ids included)
    assert sample_data.build_dataset(TODAY, NOW, TZ, seed=8) != a
    assert list(a.as_collections()) == ["branches", "doctors", "schedule_rules", "leaves", "patients", "appointments"]
    assert [len(v) for v in a.as_collections().values()][:5] == [4, 12, 65, 5, 60]
    assert sample_data.build_for_today(TZ, now=NOW) == a   # the clock wrapper only supplies "now"


def test_seed_cli_module_still_exposes_the_builder():
    import seed
    assert seed.build_dataset is sample_data.build_dataset and seed.COLLECTIONS == sample_data.COLLECTIONS


# ---- sample mode ------------------------------------------------------------------------------

@pytest.mark.parametrize("mongo_uri", [None, "mongodb://127.0.0.1:1"])
def test_sample_mode_starts_without_mongodb(sample_mode, monkeypatch, caplog, mongo_uri):
    if mongo_uri is None:
        monkeypatch.delenv("MONGO_URI")
    else:
        monkeypatch.setenv("MONGO_URI", mongo_uri)
    get_settings.cache_clear()
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    with TestClient(create_app()) as c:
        logged_in(c)
        for url in PAGES:
            assert c.get(url).status_code == 200, url
        assert len(c.get("/appointments/data?q=Raza").json()["appointments"]) >= 1
    assert "DATA_SOURCE=sample, in-memory" in caplog.text
    assert dbmod._client is None                           # no client object, anywhere


def test_sample_mode_cannot_reach_the_real_database(sample_mode):
    with pytest.raises(RuntimeError, match="DATA_SOURCE=sample"):
        dbmod.get_client()
    with pytest.raises(RuntimeError, match="DATA_SOURCE=sample"):
        dbmod.get_db()


def test_sample_mode_api_answers_503_in_the_normal_error_format(sample_mode):
    with TestClient(create_app()) as c:
        for method, url in (("get", "/api/v1/doctors"), ("post", "/api/v1/appointments"), ("get", "/api/v1/nope"),
                            ("get", "/api/v1/docs")):
            r = getattr(c, method)(url, headers={"X-API-Key": "k"})
            assert r.status_code == 503, url
            assert r.json() == {"error": {"code": "unavailable",
                                          "message": "The booking service is not available on this server."}}


def test_sample_mode_booking_works_and_is_never_persisted(sample_mode):
    def all_appointments(c):
        start, end = TODAY_LOCAL - timedelta(days=70), TODAY_LOCAL + timedelta(days=30)
        return c.get(f"/appointments/data?start={start}&end={end}").json()["appointments"]

    TODAY_LOCAL = datetime.now(timezone.utc).astimezone(TZ).date()
    with TestClient(create_app()) as c:
        logged_in(c)
        before = len(all_appointments(c))
        day = slot = None
        for i in range(2, 16):
            d = (TODAY_LOCAL + timedelta(days=i)).isoformat()
            slots = c.get(f"/appointments/slots?date={d}").json()["slots"]
            if slots:
                day, slot = d, slots[0]
                break
        assert slot, "no free slot in the next two weeks"
        body = {"patient_name": "Memory Patient", "patient_phone": "0345 7770009", "doctor_id": slot["doctor_id"],
                "branch_id": slot["branch_id"], "start": slot["start"], "treatment": "Routine checkup"}
        made = c.post("/appointments", json=body)
        assert made.status_code == 200 and made.json()["status"] == "pending"
        assert c.post("/appointments", json={**body, "patient_name": "Other Person",
                                             "patient_phone": "0345 7770008"}).status_code == 409   # slot protection works
        aid = made.json()["id"]
        assert len(all_appointments(c)) == before + 1
        assert c.patch(f"/appointments/{aid}", json={"status": "confirmed"}).json()["status"] == "confirmed"
        assert c.patch(f"/appointments/{aid}", json={"status": "cancelled"}).json()["status"] == "cancelled"
        assert c.post("/appointments", json={**body, "patient_name": "Third Person",
                                             "patient_phone": "0345 7770007"}).status_code == 200   # cancelled slot is free again
    # A new process (new app) starts from the clean sample data: nothing was saved anywhere.
    with TestClient(create_app()) as c2:
        logged_in(c2)
        assert not any(a["patient_name"] in ("Memory Patient", "Third Person") for a in all_appointments(c2))
        assert len(all_appointments(c2)) == before
    assert dbmod._client is None


# ---- live mode --------------------------------------------------------------------------------

def test_live_mode_never_builds_sample_data(monkeypatch, caplog):
    def forbidden(*a, **k):
        raise AssertionError("the sample builder ran in live mode")
    monkeypatch.setattr(sample_data, "build_dataset", forbidden)
    monkeypatch.setattr(sample_data, "build_for_today", forbidden)
    monkeypatch.setattr(dbmod, "create_sample_db", forbidden)
    import app.main as main
    monkeypatch.setattr(main, "create_sample_db", forbidden)
    assert get_settings().DATA_SOURCE == "live"            # the default
    live = AsyncMongoMockClient(tz_aware=True)["live"]
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    with TestClient(create_app(db_factory=lambda: live)) as c:
        logged_in(c)
        assert c.get("/branches").status_code == 200
        assert "Gulistan" not in c.get("/branches").text   # the real (here: empty) database is what is shown
    assert "DATA_SOURCE=live" in caplog.text and "sample" not in caplog.text


def test_live_mode_api_uses_the_live_database(monkeypatch):
    live = AsyncMongoMockClient(tz_aware=True)["live"]
    with TestClient(create_app(db_factory=lambda: live)) as c:
        r = c.get("/api/v1/branches", headers={"X-API-Key": "k"})
        assert r.status_code == 200 and r.json() == {"branches": []}


def test_invalid_data_source_refuses_to_start(monkeypatch):
    monkeypatch.setenv("DATA_SOURCE", "sampel")
    get_settings.cache_clear()
    with pytest.raises(ValidationError):
        get_settings()
