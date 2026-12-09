"""Route-level smoke tests using an in-memory Mongo mock (no real MongoDB needed).

The mock does not enforce partial unique indexes, so double-booking is covered by
tests/test_double_booking.py against a real MongoDB.
"""
import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

import seed
from app.config import get_settings
from app.deps import get_database
from app.main import create_app


@pytest.fixture(scope="module")
def env():
    mongo = AsyncMongoMockClient(tz_aware=True)
    db = mongo["t"]
    tz = get_settings().tz
    now = datetime.now(timezone.utc)
    ds = seed.build_dataset(now.astimezone(tz).date(), now, tz)

    async def load():
        for name, rows in (("branches", ds.branches), ("doctors", ds.doctors), ("schedule_rules", ds.rules),
                           ("leaves", ds.leaves), ("patients", ds.patients), ("appointments", ds.appointments)):
            await db[name].insert_many(rows)
    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(load())

    app = create_app()
    app.dependency_overrides[get_database] = lambda: db
    return TestClient(app, follow_redirects=False), ds


@pytest.fixture
def client(env):
    c, _ = env
    c.cookies.clear()
    return c


@pytest.fixture
def authed(env):
    c, ds = env
    c.cookies.clear()
    r = c.post("/login", data={"email": "a@b.c", "password": "x"})
    assert r.status_code == 303
    return c, ds


def test_pages_redirect_to_login_when_anonymous(client):
    r = client.get("/branches", headers={"accept": "text/html"})
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert client.post("/branches", json={}).status_code == 401


def test_bad_login_rejected_with_friendly_message(client):
    r = client.post("/login", data={"email": "a@b.c", "password": "nope"})
    assert r.status_code == 401 and "not correct" in r.text


def test_open_redirect_blocked(client):
    r = client.post("/login", data={"email": "a@b.c", "password": "x", "next": "//evil.com"})
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_pages_render(authed):
    c, ds = authed
    for url, needle in (("/branches", "Gulistan-e-Johar"), ("/doctors", "Dr. Jamal Ahmed"), ("/schedule", "Weekly pattern")):
        r = c.get(url)
        assert r.status_code == 200 and needle in r.text, url


def test_schedule_page_shows_alternate_badge_and_rotation(authed):
    c, ds = authed
    jamal = next(d["_id"] for d in ds.doctors if d["name"] == "Dr. Jamal Ahmed")
    r = c.get(f"/schedule?doctor_id={jamal}")
    assert r.status_code == 200
    assert "Alternate weeks" in r.text and "Next 4 weeks" in r.text
    assert "Gulistan-e-Johar" in r.text and "North Nazimabad" in r.text


def test_preview_endpoint_alternates_fridays(authed):
    c, ds = authed
    jamal = next(str(d["_id"]) for d in ds.doctors if d["name"] == "Dr. Jamal Ahmed")
    data = c.get(f"/schedule/{jamal}/preview?weeks=4").json()
    names = [w[4]["sessions"][0]["branch_name"] for w in data["weeks"]]
    assert names[0] != names[1] and names[0] == names[2] and names[1] == names[3]


def test_branch_create_validation_and_duplicate(authed):
    c, _ = authed
    r = c.post("/branches", json={"name": "X", "address": "", "phone": ""})
    assert r.status_code == 422 and "name" in r.json()["errors"]
    ok = c.post("/branches", json={"name": "Saddar", "address": "Zaibunnisa St", "phone": "+92 21 111"})
    assert ok.status_code == 201 and ok.json()["id"]


def test_rule_validation_wrong_anchor_weekday(authed):
    c, ds = authed
    body = {"doctor_id": str(ds.doctors[0]["_id"]), "branch_id": str(ds.branches[0]["_id"]), "weekday": 4,
            "start_time": "08:00", "end_time": "09:00", "recurrence": "alternate", "anchor_date": "2030-01-05"}  # Saturday
    r = c.post("/schedule/rules", json=body)
    assert r.status_code == 422 and "anchor_date" in str(r.json()["errors"]) or "weekday" in str(r.json())


def test_rule_overlap_returns_409_and_adjacent_ok(authed):
    c, ds = authed
    jamal = str(next(d["_id"] for d in ds.doctors if d["name"] == "Dr. Jamal Ahmed"))
    johar = str(next(b["_id"] for b in ds.branches if b["name"] == "Gulistan-e-Johar"))
    base = {"doctor_id": jamal, "branch_id": johar, "weekday": 0, "end_time": "20:00"}
    # Jamal sits Mondays 15:00-19:00 at North: overlapping window at another branch must be refused
    r = c.post("/schedule/rules", json={**base, "start_time": "16:00"})
    assert r.status_code == 409 and "two places" in r.json()["detail"]
    ok = c.post("/schedule/rules", json={**base, "start_time": "19:00"})
    assert ok.status_code == 201
    assert c.delete(f"/schedule/rules/{ok.json()['id']}").status_code == 200
    assert c.delete(f"/schedule/rules/{ok.json()['id']}").status_code == 404


def test_bad_ids_give_404_not_500(authed):
    c, _ = authed
    assert c.put("/branches/not-an-id", json={"name": "Abc", "address": "abc", "phone": "12345"}).status_code == 404



def first_free_slot(c, start_offset=2, doctor_id=None):
    """First free slot on the first day (from today+offset) that has any; avoids weekday-dependent tests."""
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone.utc).astimezone(get_settings().tz).date()
    for i in range(start_offset, start_offset + 14):
        day = (today + timedelta(days=i)).isoformat()
        q = f"/appointments/slots?date={day}" + (f"&doctor_id={doctor_id}" if doctor_id else "")
        slots = c.get(q).json()["slots"]
        if slots:
            return day, slots[0]
    raise AssertionError("no free slot in the next two weeks")


# ---- phase (c) pages and live updates ----------------------------------------------

def test_phase_c_pages_render(authed):
    c, _ = authed
    for url, needle in (("/", "Total today"), ("/appointments", "New appointment"), ("/leaves", "Leaves"), ("/patients", "Ali Raza")):
        r = c.get(url)
        assert r.status_code == 200 and needle in r.text, url


def test_appointments_data_slots_book_conflict_cancel_over_http(authed):
    c, ds = authed
    day, s = first_free_slot(c)
    body = {"patient_name": "Http Patient", "patient_phone": "0345 7770001", "doctor_id": s["doctor_id"],
            "branch_id": s["branch_id"], "start": s["start"], "treatment": "Checkup"}
    ok = c.post("/appointments", json=body)
    assert ok.status_code == 200 and ok.json()["status"] == "pending"
    clash = c.post("/appointments", json={**body, "patient_name": "Other Person", "patient_phone": "0345 7770002"})
    assert clash.status_code == 409 and clash.json()["alternatives"]
    bad = c.post("/appointments", json={**body, "patient_phone": "12"})
    assert bad.status_code == 422 and "patient_phone" in bad.json()["errors"]
    got = c.get(f"/appointments/data?start={day}&end={day}").json()["appointments"]
    assert any(a["patient_name"] == "Http Patient" for a in got)
    assert c.get("/appointments/data").status_code == 400  # no range, no search
    aid = ok.json()["id"]
    assert c.patch(f"/appointments/{aid}", json={"status": "confirmed"}).json()["status"] == "confirmed"
    assert c.patch(f"/appointments/{aid}", json={"status": "cancelled"}).json()["status"] == "cancelled"
    assert c.patch(f"/appointments/{aid}", json={"status": "confirmed"}).status_code == 400
    assert c.get("/patients/lookup?phone=0345-7770001").json()["found"] is True
    assert c.get("/patients/lookup?phone=0345-9999999").json()["found"] is False


def test_leave_add_and_remove(authed):
    c, ds = authed
    doc = str(ds.doctors[0]["_id"])
    bad = c.post("/leaves", json={"doctor_id": doc, "start_date": "2030-02-05", "end_date": "2030-02-01"})
    assert bad.status_code == 422
    ok = c.post("/leaves", json={"doctor_id": doc, "start_date": "2030-02-01", "end_date": "2030-02-03", "reason": "Test"})
    assert ok.status_code == 201 and ok.json()["affected_count"] == 0
    assert c.delete(f"/leaves/{ok.json()['id']}").status_code == 200
    assert c.delete(f"/leaves/{ok.json()['id']}").status_code == 404


def test_patient_history(authed):
    c, ds = authed
    pid = str(ds.patients[0]["_id"])
    r = c.get(f"/patients/{pid}")
    assert r.status_code == 200 and r.json()["patient"]["name"] == ds.patients[0]["name"]
    assert c.get("/patients/zzz").status_code == 404


def test_websocket_requires_login_and_receives_booking_events(env):
    from starlette.websockets import WebSocketDisconnect
    c, ds = env
    c.cookies.clear()
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws"):
            pass
    c.post("/login", data={"email": "a@b.c", "password": "x"})
    _, s = first_free_slot(c, start_offset=4)
    with c.websocket_connect("/ws") as ws:
        r = c.post("/appointments", headers={"x-client-id": "tab-1"}, json={
            "patient_name": "Socket Patient", "patient_phone": "0345 8880001", "doctor_id": s["doctor_id"],
            "branch_id": s["branch_id"], "start": s["start"], "treatment": "Checkup"})
        assert r.status_code == 200
        msg = ws.receive_json()
        assert msg["event"] == "appointment.created"
        assert msg["data"]["appointment"]["patient_name"] == "Socket Patient" and msg["data"]["origin"] == "tab-1"
        c.patch(f"/appointments/{r.json()['id']}", json={"status": "cancelled"})
        assert ws.receive_json()["event"] == "appointment.cancelled"
