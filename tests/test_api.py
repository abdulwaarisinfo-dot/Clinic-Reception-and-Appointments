"""Public API tests (/api/v1). Uses an in-memory Mongo mock; the unique-index race is in test_double_booking.py."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

import seed
from app.config import get_settings
from app.deps import get_database
from app.main import create_app

KEY = {"X-API-Key": "k"}  # conftest sets API_KEY=k
V1 = "/api/v1"


@pytest.fixture(scope="module")
def env():
    db = AsyncMongoMockClient(tz_aware=True)["api_t"]
    tz = get_settings().tz
    now = datetime.now(timezone.utc)
    ds = seed.build_dataset(now.astimezone(tz).date(), now, tz)

    async def load():
        for name, rows in (("branches", ds.branches), ("doctors", ds.doctors), ("schedule_rules", ds.rules),
                           ("leaves", ds.leaves), ("patients", ds.patients), ("appointments", ds.appointments)):
            await db[name].insert_many(rows)
    asyncio.new_event_loop().run_until_complete(load())

    app = create_app()
    app.dependency_overrides[get_database] = lambda: db           # dashboard routes
    app.state.api_app.dependency_overrides[get_database] = lambda: db  # the mounted API app has its own overrides
    return TestClient(app, follow_redirects=False), ds


@pytest.fixture
def c(env):
    client, _ = env
    client.cookies.clear()
    return client


@pytest.fixture
def ds(env):
    return env[1]


def tomorrow():
    return (datetime.now(timezone.utc).astimezone(get_settings().tz).date() + timedelta(days=1)).isoformat()


def free_slots(c, **params):
    q = {"date": tomorrow(), "days": 14, **params}
    r = c.get(V1 + "/availability", params=q, headers=KEY)
    assert r.status_code == 200, r.text
    return r.json()["slots"]


def booking(slot, name="Api Patient", phone="0345 1230001", **kw):
    return {"patient_name": name, "patient_phone": phone, "doctor_id": slot["doctor_id"], "branch_id": slot["branch_id"],
            "start": slot["start"], "treatment": "Routine checkup", **kw}


# ---- authentication -------------------------------------------------------------------------------

ENDPOINTS = [
    ("GET", "/availability?date=2030-01-07"), ("GET", "/doctors"), ("GET", "/branches"),
    ("GET", "/doctors/abc/schedule"), ("POST", "/appointments"), ("GET", "/appointments/abc"),
    ("PATCH", "/appointments/abc"), ("GET", "/patients/lookup?phone=0300111"),
]


@pytest.mark.parametrize("method,path", ENDPOINTS)
def test_every_endpoint_rejects_missing_or_wrong_key(c, method, path):
    for headers in ({}, {"X-API-Key": "wrong"}, {"X-API-Key": ""}, {"Authorization": "Bearer k"}):
        r = c.request(method, V1 + path, headers=headers, json={} if method != "GET" else None)
        assert r.status_code == 401, (headers, r.text)
        assert r.json()["error"]["code"] == "unauthorized" and "X-API-Key" in r.json()["error"]["message"]


def test_dashboard_login_does_not_grant_api_access(c):
    assert c.post("/login", data={"email": "a@b.c", "password": "x"}).status_code == 303
    assert c.get(V1 + "/doctors").status_code == 401


def test_docs_and_openapi_are_published_and_describe_the_key(c):
    assert c.get(V1 + "/docs").status_code == 200
    spec = c.get(V1 + "/openapi.json").json()
    assert {"/availability", "/doctors", "/branches", "/doctors/{doctor_id}/schedule", "/appointments",
            "/appointments/{appointment_id}", "/patients/lookup"} <= set(spec["paths"])
    assert spec["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-API-Key"
    assert "treatment" in spec["paths"]["/availability"]["get"]["parameters"][3]["name"]


def test_unknown_route_uses_error_shape(c):
    r = c.get(V1 + "/nope", headers=KEY)
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


# ---- directory ------------------------------------------------------------------------------------

def test_doctors_and_branches_shapes(c, ds):
    d = c.get(V1 + "/doctors", headers=KEY).json()["doctors"]
    assert len(d) == len(ds.doctors) and set(d[0]) == {"id", "name", "specialty", "default_slot_minutes", "photo_url"}
    b = c.get(V1 + "/branches", headers=KEY).json()["branches"]
    assert len(b) == len(ds.branches) and set(b[0]) == {"id", "name", "address", "city", "phone"}


def test_doctor_schedule_shows_jamal_rotation(c, ds):
    jamal = str(next(d["_id"] for d in ds.doctors if d["name"] == "Dr. Jamal Ahmed"))
    r = c.get(f"{V1}/doctors/{jamal}/schedule?weeks=6", headers=KEY)
    assert r.status_code == 200
    body = r.json()
    assert body["doctor"]["name"] == "Dr. Jamal Ahmed"
    alt = [x for x in body["rules"] if x["alternate_weeks"]]
    assert {x["branch_name"] for x in alt} == {"North Nazimabad", "Gulistan-e-Johar"} and all(x["weekday"] == "Friday" for x in alt)
    names = [x["branch_name"] for x in body["rotation"]]
    assert len(names) >= 2 and all(a != b for a, b in zip(names, names[1:]))  # strictly alternating Fridays
    assert all(x["label"].startswith("Fri") for x in body["rotation"])
    assert all(d["sessions"] or d["on_leave"] for d in body["days"])


def test_doctor_schedule_validation_and_unknown_doctor(c):
    assert c.get(V1 + "/doctors/not-an-id/schedule", headers=KEY).json()["error"]["code"] == "not_found"
    bad = c.get(V1 + "/doctors/not-an-id/schedule?weeks=99", headers=KEY)
    assert bad.status_code == 422 and "at most 12" in bad.json()["error"]["message"]


# ---- availability -----------------------------------------------------------------------------------

def test_availability_shape_filters_and_treatment_note(c, ds):
    slots = free_slots(c)
    assert slots and set(slots[0]) == {"doctor_id", "doctor_name", "branch_id", "branch_name", "start", "end", "start_local", "date", "label"}
    assert slots[0]["start"].endswith("Z") and slots[0]["start_local"].endswith("+05:00")
    doc = slots[0]["doctor_id"]
    only = free_slots(c, doctor_id=doc)
    assert only and {s["doctor_id"] for s in only} == {doc}
    br = slots[0]["branch_id"]
    assert {s["branch_id"] for s in free_slots(c, branch_id=br)} == {br}

    r = c.get(V1 + "/availability", params={"date": slots[0]["date"], "treatment": "Root canal treatment"}, headers=KEY).json()
    assert r["treatment"] == "Root canal treatment" and "schedule rule" in r["note"]
    plain = c.get(V1 + "/availability", params={"date": slots[0]["date"]}, headers=KEY).json()
    assert plain["note"] is None and plain["treatment"] is None and plain["count"] == len(plain["slots"])


def test_availability_days_window_and_past_date(c):
    one = c.get(V1 + "/availability", params={"date": tomorrow(), "days": 1}, headers=KEY).json()
    many = c.get(V1 + "/availability", params={"date": tomorrow(), "days": 7}, headers=KEY).json()
    assert many["count"] >= one["count"] and many["days"] == 7
    past = c.get(V1 + "/availability", params={"date": "2020-01-06"}, headers=KEY).json()
    assert past["slots"] == [] and past["count"] == 0


def test_availability_plain_english_errors(c):
    r = c.get(V1 + "/availability", params={"date": "10-12-2026"}, headers=KEY)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_request"
    assert "YYYY-MM-DD" in r.json()["error"]["fields"]["date"]
    assert c.get(V1 + "/availability", headers=KEY).json()["error"]["fields"]["date"] == "This field is required."
    assert "at most 14" in c.get(V1 + "/availability", params={"date": tomorrow(), "days": 30}, headers=KEY).json()["error"]["message"]
    nf = c.get(V1 + "/availability", params={"date": tomorrow(), "doctor_id": "zzz"}, headers=KEY)
    assert nf.status_code == 404 and nf.json()["error"]["message"] == "That doctor could not be found."


# ---- booking: creation, idempotency, 409 --------------------------------------------------------------

def test_book_creates_with_stable_shape_and_whatsapp_source(c):
    slot = free_slots(c)[0]
    r = c.post(V1 + "/appointments", json=booking(slot, name="Shape Patient", phone="0345 9990001"), headers=KEY)
    assert r.status_code == 201
    body = r.json()
    assert body["created"] is True and set(body) == {"created", "appointment"}
    a = body["appointment"]
    assert set(a) == {"id", "status", "treatment", "start", "end", "start_local", "date", "day", "time", "doctor", "branch",
                      "patient", "source", "notes", "doctor_on_leave"}
    assert a["status"] == "pending" and a["source"] == "whatsapp" and a["start"] == slot["start"]
    assert a["patient"]["phone"] == "+923459990001" and a["doctor"]["id"] == slot["doctor_id"] and a["branch"]["id"] == slot["branch_id"]
    assert slot["start"] not in [s["start"] for s in free_slots(c, doctor_id=slot["doctor_id"]) if s["doctor_id"] == slot["doctor_id"]]


def test_same_booking_reposted_returns_existing_with_200(c):
    slot = free_slots(c)[0]
    first = c.post(V1 + "/appointments", json=booking(slot, name="Idem Patient", phone="0345 9990002"), headers=KEY)
    again = c.post(V1 + "/appointments", json=booking(slot, name="Idem Patient", phone="0345 9990002"), headers=KEY)
    reformatted = c.post(V1 + "/appointments", json=booking(slot, name="Idem Patient", phone="+92 345 9990002"), headers=KEY)
    assert first.status_code == 201 and again.status_code == 200 and reformatted.status_code == 200
    assert again.json()["created"] is False
    assert again.json()["appointment"]["id"] == first.json()["appointment"]["id"] == reformatted.json()["appointment"]["id"]
    got = c.get(f"{V1}/patients/lookup", params={"phone": "0345 9990002"}, headers=KEY).json()
    assert [x["id"] for x in got["upcoming_appointments"]].count(first.json()["appointment"]["id"]) == 1  # exactly one booking


def test_slot_held_by_someone_else_gives_409_with_next_slots(c):
    slot = free_slots(c)[0]
    assert c.post(V1 + "/appointments", json=booking(slot, name="First Patient", phone="0345 9990003"), headers=KEY).status_code == 201
    r = c.post(V1 + "/appointments", json=booking(slot, name="Second Patient", phone="0345 9990004"), headers=KEY)
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "slot_taken" and "taken" in err["message"]
    alts = err["alternatives"]
    assert 1 <= len(alts) <= 5
    assert all(a["doctor_id"] == slot["doctor_id"] and a["start"] != slot["start"] for a in alts)
    assert set(alts[0]) == {"doctor_id", "doctor_name", "branch_id", "branch_name", "start", "end", "start_local", "date", "label"}
    # the loser can immediately book the first alternative
    ok = c.post(V1 + "/appointments", json={**booking(slot, name="Second Patient", phone="0345 9990004"),
                                            "doctor_id": alts[0]["doctor_id"], "branch_id": alts[0]["branch_id"], "start": alts[0]["start"]}, headers=KEY)
    assert ok.status_code == 201


def test_booking_errors_are_plain_english(c):
    slot = free_slots(c)[0]
    off = c.post(V1 + "/appointments", json={**booking(slot), "start": "2030-01-07T00:00:00Z"}, headers=KEY)
    assert off.status_code == 400 and off.json()["error"]["code"] == "slot_unavailable"
    assert "not available" in off.json()["error"]["message"]

    naive = c.post(V1 + "/appointments", json={**booking(slot), "start": "2030-01-07T10:00:00"}, headers=KEY)
    assert naive.status_code == 422 and "timezone offset" in naive.json()["error"]["fields"]["start"]

    nopat = c.post(V1 + "/appointments", json={k: v for k, v in booking(slot).items() if not k.startswith("patient_")}, headers=KEY)
    assert nopat.status_code == 422 and "name and phone" in nopat.json()["error"]["message"]

    badphone = c.post(V1 + "/appointments", json=booking(slot, phone="12"), headers=KEY)
    assert badphone.status_code == 422 and "valid phone" in badphone.json()["error"]["fields"]["patient_phone"]

    nodoc = c.post(V1 + "/appointments", json={**booking(slot), "doctor_id": "6b18330c2ac671e1f1d04c42"}, headers=KEY)
    assert nodoc.status_code == 404 and nodoc.json()["error"]["code"] == "not_found"


# ---- appointments: get, reschedule, confirm, cancel ---------------------------------------------------

def test_get_appointment_and_unknown_id(c):
    slot = free_slots(c)[0]
    created = c.post(V1 + "/appointments", json=booking(slot, name="Get Patient", phone="0345 9990005"), headers=KEY).json()["appointment"]
    got = c.get(f"{V1}/appointments/{created['id']}", headers=KEY)
    assert got.status_code == 200 and got.json()["appointment"] == created
    assert c.get(V1 + "/appointments/6b18330c2ac671e1f1d04c42", headers=KEY).status_code == 404
    assert c.get(V1 + "/appointments/garbage", headers=KEY).json()["error"]["message"] == "That appointment could not be found."


def test_reschedule_confirm_and_cancel_flow(c):
    slots = free_slots(c)
    a, b = slots[0], next(s for s in slots if s["doctor_id"] == slots[0]["doctor_id"] and s["start"] != slots[0]["start"])
    created = c.post(V1 + "/appointments", json=booking(a, name="Flow Patient", phone="0345 9990006"), headers=KEY).json()["appointment"]
    aid = created["id"]

    moved = c.patch(f"{V1}/appointments/{aid}", json={"start": b["start"], "branch_id": b["branch_id"]}, headers=KEY)
    assert moved.status_code == 200 and moved.json()["appointment"]["start"] == b["start"]
    free_after = [s["start"] for s in free_slots(c, doctor_id=a["doctor_id"])]
    assert a["start"] in free_after and b["start"] not in free_after  # old slot released, new slot held

    conf = c.patch(f"{V1}/appointments/{aid}", json={"status": "confirmed"}, headers=KEY)
    assert conf.json()["appointment"]["status"] == "confirmed"

    cancel = c.patch(f"{V1}/appointments/{aid}", json={"status": "cancelled"}, headers=KEY)
    assert cancel.status_code == 200 and cancel.json()["appointment"]["status"] == "cancelled"
    assert b["start"] in [s["start"] for s in free_slots(c, doctor_id=a["doctor_id"])]  # slot is bookable again

    again = c.patch(f"{V1}/appointments/{aid}", json={"status": "confirmed"}, headers=KEY)
    assert again.status_code == 400 and again.json()["error"]["code"] == "invalid_status_change"
    assert "cancelled appointment cannot be marked confirmed" in again.json()["error"]["message"]
    resched = c.patch(f"{V1}/appointments/{aid}", json={"start": a["start"]}, headers=KEY)
    assert resched.status_code == 400 and resched.json()["error"]["code"] == "cannot_reschedule"


def test_reschedule_onto_taken_slot_is_409(c):
    slots = free_slots(c)
    a = slots[0]
    b = next(s for s in slots if s["doctor_id"] == a["doctor_id"] and s["start"] != a["start"])
    mine = c.post(V1 + "/appointments", json=booking(a, name="Mover", phone="0345 9990007"), headers=KEY).json()["appointment"]
    c.post(V1 + "/appointments", json=booking(b, name="Holder", phone="0345 9990008"), headers=KEY)
    r = c.patch(f"{V1}/appointments/{mine['id']}", json={"start": b["start"]}, headers=KEY)
    assert r.status_code == 409 and r.json()["error"]["code"] == "slot_taken" and r.json()["error"]["alternatives"]
    assert c.get(f"{V1}/appointments/{mine['id']}", headers=KEY).json()["appointment"]["start"] == a["start"]  # unchanged


# ---- patients lookup ----------------------------------------------------------------------------------

def test_patient_lookup(c, ds):
    known = ds.patients[0]
    r = c.get(V1 + "/patients/lookup", params={"phone": known["phone"].replace("+92", "0")}, headers=KEY).json()
    assert r["found"] is True and r["patient"]["name"] == known["name"] and r["patient"]["phone"] == known["phone"]
    assert all(a["status"] in ("pending", "confirmed") for a in r["upcoming_appointments"])
    missing = c.get(V1 + "/patients/lookup", params={"phone": "0300 0000000"}, headers=KEY).json()
    assert missing == {"found": False, "patient": None, "upcoming_appointments": []}
    bad = c.get(V1 + "/patients/lookup", params={"phone": "abc"}, headers=KEY)
    assert bad.status_code == 400 and "valid phone" in bad.json()["error"]["message"]


# ---- the dashboard sees API bookings live ---------------------------------------------------------------

def test_api_booking_is_broadcast_to_dashboard_websocket(c):
    c.post("/login", data={"email": "a@b.c", "password": "x"})
    slot = free_slots(c)[0]
    with c.websocket_connect("/ws") as ws:
        r = c.post(V1 + "/appointments", json=booking(slot, name="Whatsapp Live", phone="0345 9990009"), headers=KEY)
        assert r.status_code == 201
        msg = ws.receive_json()
        assert msg["event"] == "appointment.created" and msg["data"]["origin"] == "api"
        assert msg["data"]["appointment"]["patient_name"] == "Whatsapp Live" and msg["data"]["appointment"]["source"] == "whatsapp"
        # idempotent replay must not broadcast a second "created"
        c.post(V1 + "/appointments", json=booking(slot, name="Whatsapp Live", phone="0345 9990009"), headers=KEY)
        c.patch(f"{V1}/appointments/{r.json()['appointment']['id']}", json={"status": "cancelled"}, headers=KEY)
        assert ws.receive_json()["event"] == "appointment.cancelled"
