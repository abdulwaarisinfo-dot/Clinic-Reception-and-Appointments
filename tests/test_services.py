"""Service-level tests for booking, conflicts, reschedule, cancel (no real MongoDB needed).

mongomock does not enforce the partial unique index, so sequential conflicts are
caught by the availability check here; the index-level race is covered by
tests/test_double_booking.py (needs MONGO_URI) and by simulating DuplicateKeyError below.
"""
from datetime import date, datetime, time, timedelta, timezone

import pytest
from bson import ObjectId
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import DuplicateKeyError

from app.config import get_settings
from app.models import AppointmentCreate, AppointmentPatch, Leave
from app.services import appointments as svc
from app.services import leaves, stats
from app.services.errors import Conflict, NotFound, ServiceError
from app.services.realtime import manager

UTC = timezone.utc
TZ = get_settings().tz


def local_start(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(d, time(hh, mm), tzinfo=TZ).astimezone(UTC)


@pytest.fixture
def events(monkeypatch):
    seen = []

    async def fake(event, data=None):
        seen.append((event, data or {}))
    monkeypatch.setattr(manager, "broadcast", fake)
    return seen


@pytest.fixture
async def env():
    """One doctor, one branch, Mondays-to-Sundays 10:00-12:00 (30-min slots)."""
    db = AsyncMongoMockClient(tz_aware=True)["t"]
    doc = (await db.doctors.insert_one({"name": "Dr. Test", "specialty": "General", "active": True, "default_slot_minutes": 30})).inserted_id
    br = (await db.branches.insert_one({"name": "North", "address": "x", "city": "K", "phone": "1", "active": True})).inserted_id
    for wd in range(7):
        await db.schedule_rules.insert_one({
            "doctor_id": doc, "branch_id": br, "weekday": wd, "start_time": "10:00", "end_time": "12:00",
            "slot_minutes": 30, "recurrence": "weekly", "anchor_date": None, "valid_from": None, "valid_to": None, "active": True})
    day = datetime.now(UTC).astimezone(TZ).date() + timedelta(days=3)
    return db, str(doc), str(br), day


def req(doctor, branch, start, name="Ali Raza", phone="0300 1112223", **kw):
    return AppointmentCreate(patient_name=name, patient_phone=phone, doctor_id=doctor, branch_id=branch,
                             treatment="Checkup", start=start, **kw)


# ---- booking -----------------------------------------------------------------

async def test_book_creates_patient_and_pending_appointment(env, events):
    db, doc, br, day = env
    view, created = await svc.book(db, req(doc, br, local_start(day, 10)), origin="tabA")
    assert created and view["status"] == "pending" and view["patient_phone"] == "+923001112223"
    assert view["time_label"] == "10:00 AM" and view["end_label"] == "10:30 AM" and view["branch_name"] == "North"
    assert await db.patients.count_documents({}) == 1 and await db.appointments.count_documents({}) == 1
    assert events == [("appointment.created", {"action": "created", "appointment": view, "origin": "tabA"})]


async def test_same_patient_by_different_phone_format_is_one_patient(env, events):
    db, doc, br, day = env
    await svc.book(db, req(doc, br, local_start(day, 10), phone="0300-1112223"))
    await svc.book(db, req(doc, br, local_start(day, 10, 30), phone="+92 300 1112223"))
    assert await db.patients.count_documents({}) == 1


async def test_taken_slot_gives_conflict_with_alternatives(env, events):
    db, doc, br, day = env
    start = local_start(day, 10)
    await svc.book(db, req(doc, br, start))
    with pytest.raises(Conflict) as e:
        await svc.book(db, req(doc, br, start, name="Sara Khan", phone="0301 5550000"))
    assert e.value.status_code == 409 and "taken" in e.value.message
    alts = e.value.extra["alternatives"]
    assert alts and all(a["start"] != start.isoformat().replace("+00:00", "Z") for a in alts)
    assert await db.appointments.count_documents({}) == 1  # nothing was written for the loser


async def test_rebooking_same_slot_same_patient_is_idempotent(env, events):
    db, doc, br, day = env
    first, c1 = await svc.book(db, req(doc, br, local_start(day, 10)))
    again, c2 = await svc.book(db, req(doc, br, local_start(day, 10)))
    assert (c1, c2) == (True, False) and again["id"] == first["id"]
    assert await db.appointments.count_documents({}) == 1
    assert len(events) == 1  # no second "created" broadcast for a replay


async def test_unoffered_times_are_rejected(env, events):
    db, doc, br, day = env
    for bad in (local_start(day, 9), local_start(day, 10, 15), local_start(day, 12)):  # before, off-grid, after
        with pytest.raises(ServiceError) as e:
            await svc.book(db, req(doc, br, bad))
        assert not isinstance(e.value, Conflict)
    past = local_start(datetime.now(UTC).astimezone(TZ).date() - timedelta(days=1), 10)
    with pytest.raises(ServiceError):
        await svc.book(db, req(doc, br, past))


async def test_booking_on_leave_day_rejected(env, events):
    db, doc, br, day = env
    await db.leaves.insert_one({"doctor_id": ObjectId(doc), "start_date": day.isoformat(), "end_date": day.isoformat(), "reason": ""})
    with pytest.raises(ServiceError):
        await svc.book(db, req(doc, br, local_start(day, 10)))


async def test_wrong_branch_rejected_and_unknown_ids_404(env, events):
    db, doc, br, day = env
    other = str((await db.branches.insert_one({"name": "Other", "address": "x", "city": "K", "phone": "1", "active": True})).inserted_id)
    with pytest.raises(ServiceError):
        await svc.book(db, req(doc, other, local_start(day, 10)))  # doctor has no rule at that branch
    with pytest.raises(NotFound):
        await svc.book(db, req(str(ObjectId()), br, local_start(day, 10)))
    with pytest.raises(NotFound):
        await svc.book(db, req(doc, "not-an-id", local_start(day, 10)))


async def test_index_race_is_reported_as_conflict(env, events):
    """If another request wins between the check and the insert, the unique index raises."""
    db, doc, br, day = env

    class RacingAppointments:
        def __init__(self, real):
            self._real = real

        async def insert_one(self, *a, **k):
            raise DuplicateKeyError("E11000 duplicate key")

        def __getattr__(self, name):
            return getattr(self._real, name)

    class RacingDB:  # delegates everything except appointments.insert_one
        appointments = property(lambda self: RacingAppointments(db.appointments))

        def __getattr__(self, name):
            return getattr(db, name)

    with pytest.raises(Conflict) as e:
        await svc.book(RacingDB(), req(doc, br, local_start(day, 10)))
    assert e.value.status_code == 409
    assert events == []  # nothing broadcast for the loser


async def test_double_send_race_by_same_patient_is_a_replay_not_a_conflict(env, events):
    """Two identical requests race: one inserts, the other hits the unique index. The loser must
    get the winner's appointment back (created=False), not a 409."""
    db, doc, br, day = env
    start = local_start(day, 10)
    patient = await svc.get_or_create_patient(db, "Ali Raza", "+923001112223")
    winner = {"patient_id": ObjectId(patient.id), "doctor_id": ObjectId(doc), "branch_id": ObjectId(br), "treatment": "Checkup",
              "start_datetime": start, "end_datetime": start + timedelta(minutes=30), "status": "pending", "source": "whatsapp",
              "notes": "", "created_at": datetime.now(UTC), "updated_at": datetime.now(UTC)}

    class WinnerInsertsFirst:
        """Hides the winner from the pre-checks, then 'inserts' it and raises, like the real index would."""
        def __init__(self, real):
            self._real, self.inserted = real, False

        async def find_one(self, *a, **k):
            return await self._real.find_one(*a, **k)

        async def insert_one(self, *a, **k):
            await self._real.insert_one(dict(winner))
            raise DuplicateKeyError("E11000 duplicate key")

        def __getattr__(self, name):
            return getattr(self._real, name)

    class RacingDB:
        appointments = property(lambda self: WinnerInsertsFirst(db.appointments))

        def __getitem__(self, name):
            return db[name]

        def __getattr__(self, name):
            return getattr(db, name)

    view, created = await svc.book(RacingDB(), req(doc, br, start))
    assert created is False and view["patient_id"] == patient.id and view["status"] == "pending"
    assert await db.appointments.count_documents({}) == 1
    assert events == []  # the loser must not broadcast a second "created"


# ---- reschedule ----------------------------------------------------------------

async def test_reschedule_moves_and_frees_old_slot(env, events):
    db, doc, br, day = env
    view, _ = await svc.book(db, req(doc, br, local_start(day, 10)))
    events.clear()
    moved = await svc.update(db, view["id"], AppointmentPatch(start=local_start(day, 11)), origin="tabA")
    assert moved["time_label"] == "11:00 AM"
    assert events[0][0] == "appointment.updated" and events[0][1]["action"] == "rescheduled"
    # old 10:00 is free again for someone else
    again, created = await svc.book(db, req(doc, br, local_start(day, 10), name="Sara Khan", phone="0301 5550000"))
    assert created


async def test_reschedule_onto_taken_slot_conflicts_and_changes_nothing(env, events):
    db, doc, br, day = env
    a, _ = await svc.book(db, req(doc, br, local_start(day, 10)))
    await svc.book(db, req(doc, br, local_start(day, 11), name="Sara Khan", phone="0301 5550000"))
    with pytest.raises(Conflict):
        await svc.update(db, a["id"], AppointmentPatch(start=local_start(day, 11)))
    assert (await svc.get_view(db, a["id"]))["time_label"] == "10:00 AM"


async def test_reschedule_to_same_time_is_noop(env, events):
    db, doc, br, day = env
    a, _ = await svc.book(db, req(doc, br, local_start(day, 10)))
    events.clear()
    await svc.update(db, a["id"], AppointmentPatch(start=local_start(day, 10)))
    assert events == []


async def test_reschedule_requires_active_appointment(env, events):
    db, doc, br, day = env
    a, _ = await svc.book(db, req(doc, br, local_start(day, 10)))
    await svc.update(db, a["id"], AppointmentPatch(status="cancelled"))
    with pytest.raises(ServiceError):
        await svc.update(db, a["id"], AppointmentPatch(start=local_start(day, 11)))


# ---- cancel / status -------------------------------------------------------------

async def test_cancel_frees_slot_and_broadcasts_cancelled(env, events):
    db, doc, br, day = env
    a, _ = await svc.book(db, req(doc, br, local_start(day, 10)))
    events.clear()
    out = await svc.update(db, a["id"], AppointmentPatch(status="cancelled"), origin="tabA")
    assert out["status"] == "cancelled" and events[0][0] == "appointment.cancelled"
    _, created = await svc.book(db, req(doc, br, local_start(day, 10), name="Sara Khan", phone="0301 5550000"))
    assert created


async def test_status_transitions(env, events):
    db, doc, br, day = env
    a, _ = await svc.book(db, req(doc, br, local_start(day, 10)))
    with pytest.raises(ServiceError):                        # pending cannot jump to completed
        await svc.update(db, a["id"], AppointmentPatch(status="completed"))
    assert (await svc.update(db, a["id"], AppointmentPatch(status="confirmed")))["status"] == "confirmed"
    assert (await svc.update(db, a["id"], AppointmentPatch(status="no_show")))["status"] == "no_show"
    with pytest.raises(ServiceError):                        # final states stay final
        await svc.update(db, a["id"], AppointmentPatch(status="cancelled"))
    with pytest.raises(NotFound):
        await svc.update(db, str(ObjectId()), AppointmentPatch(status="confirmed"))


# ---- listing / search / stats ----------------------------------------------------

async def test_list_filters_search_and_branch(env, events):
    db, doc, br, day = env
    await svc.book(db, req(doc, br, local_start(day, 10), name="Ali Raza", phone="0300 1112223"))
    await svc.book(db, req(doc, br, local_start(day, 10, 30), name="Sara Khan", phone="0301 5550000"))
    assert len(await svc.list_appointments(db, start=day, end=day)) == 2
    assert len(await svc.list_appointments(db, start=day + timedelta(days=1), end=day + timedelta(days=1))) == 0
    assert [a["patient_name"] for a in await svc.list_appointments(db, q="sara")] == ["Sara Khan"]
    assert [a["patient_name"] for a in await svc.list_appointments(db, q="0300 111")] == ["Ali Raza"]
    assert len(await svc.list_appointments(db, start=day, end=day, branch_id=br)) == 2
    assert len(await svc.list_appointments(db, start=day, end=day, branch_id=str(ObjectId()))) == 0


async def test_overview_counts_today_and_respects_branch(env, events):
    db, doc, br, _ = env
    now = datetime.now(UTC)
    p = (await db.patients.insert_one({"name": "P", "phone": "+923000000000", "notes": ""})).inserted_id
    other_br = ObjectId()
    base = dict(patient_id=p, doctor_id=ObjectId(doc), treatment="x", source="phone", notes="", created_at=now, updated_at=now)
    t0 = datetime.combine(now.astimezone(TZ).date(), time(10), tzinfo=TZ).astimezone(UTC)
    for i, (status, branch) in enumerate([("pending", br), ("confirmed", br), ("cancelled", br), ("completed", other_br)]):
        await db.appointments.insert_one({**base, "branch_id": ObjectId(branch), "status": status,
                                          "start_datetime": t0 + timedelta(minutes=30 * i), "end_datetime": t0 + timedelta(minutes=30 * i + 30)})
    all_ = await stats.overview(db, now=now)
    assert all_["stats"] == {"total": 4, "pending": 1, "confirmed": 1, "cancelled": 1, "completed": 1, "no_show": 0}
    one = await stats.overview(db, branch_id=br, now=now)
    assert one["stats"]["total"] == 3 and one["stats"]["completed"] == 0
    assert [b["name"] for b in one["per_branch"]] == ["North"] and one["per_branch"][0]["total"] == 2


# ---- leave flags affected appointments ---------------------------------------------

async def test_adding_leave_flags_affected_appointments_without_cancelling(env, events):
    db, doc, br, day = env
    a, _ = await svc.book(db, req(doc, br, local_start(day, 10)))
    _, affected = await leaves.add_leave(db, Leave(doctor_id=doc, start_date=day, end_date=day, reason="Conference"), origin="tabA")
    assert [x["id"] for x in affected] == [a["id"]]
    view = await svc.get_view(db, a["id"])
    assert view["on_leave"] is True and view["status"] == "pending"  # flagged, not cancelled
    assert events[-1][0] == "leave.changed" and events[-1][1]["affected"] == 1
