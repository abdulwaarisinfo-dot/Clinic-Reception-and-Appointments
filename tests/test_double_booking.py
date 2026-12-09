"""Double-booking prevention. Requires a real MongoDB: set MONGO_URI.

These exercise the partial unique index directly, because it is the last line
of defence under concurrent requests. Service-level tests join in phase (c).
"""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.models import Appointment
from app.services.availability import get_available_slots
from tests.conftest import requires_mongo

pytestmark = requires_mongo
UTC = timezone.utc


def appt(doctor_id, start, status="pending", patient_id=None):
    return Appointment(
        patient_id=patient_id or str(ObjectId()), doctor_id=doctor_id, branch_id=str(ObjectId()),
        treatment="Checkup", start_datetime=start, end_datetime=start + timedelta(minutes=30),
        status=status,
    ).to_mongo()


START = datetime(2030, 1, 7, 5, 0, tzinfo=UTC)


async def test_second_booking_same_doctor_same_start_rejected(db):
    doc = str(ObjectId())
    await db.appointments.insert_one(appt(doc, START))
    with pytest.raises(DuplicateKeyError):
        await db.appointments.insert_one(appt(doc, START))


async def test_same_start_different_doctor_allowed(db):
    await db.appointments.insert_one(appt(str(ObjectId()), START))
    await db.appointments.insert_one(appt(str(ObjectId()), START))


async def test_cancelled_booking_frees_the_slot(db):
    doc = str(ObjectId())
    await db.appointments.insert_one(appt(doc, START, status="cancelled"))
    await db.appointments.insert_one(appt(doc, START))  # allowed
    await db.appointments.insert_one(appt(doc, START, status="cancelled"))  # many cancelled rows fine
    with pytest.raises(DuplicateKeyError):
        await db.appointments.insert_one(appt(doc, START, status="confirmed"))


async def test_concurrent_requests_exactly_one_wins(db):
    doc = str(ObjectId())

    async def attempt():
        try:
            await db.appointments.insert_one(appt(doc, START))
            return True
        except DuplicateKeyError:
            return False

    results = await asyncio.gather(*(attempt() for _ in range(25)))
    assert results.count(True) == 1
    assert await db.appointments.count_documents({"doctor_id": ObjectId(doc)}) == 1


async def test_uncancelling_into_taken_slot_rejected(db):
    doc = str(ObjectId())
    first = await db.appointments.insert_one(appt(doc, START, status="cancelled"))
    await db.appointments.insert_one(appt(doc, START))
    with pytest.raises(DuplicateKeyError):
        await db.appointments.update_one({"_id": first.inserted_id}, {"$set": {"status": "pending"}})


# --- loader against a real DB ------------------------------------------------

async def test_loader_end_to_end_with_booking_and_leave(db):
    from app.config import get_settings
    tz = get_settings().tz
    d = date(2030, 1, 7)  # a Monday
    doc = (await db.doctors.insert_one({"name": "Dr T", "specialty": "x", "active": True, "default_slot_minutes": 30})).inserted_id
    br = (await db.branches.insert_one({"name": "B", "address": "a", "city": "K", "phone": "1", "active": True})).inserted_id
    await db.schedule_rules.insert_one({
        "doctor_id": doc, "branch_id": br, "weekday": 0, "start_time": "10:00", "end_time": "12:00",
        "slot_minutes": 30, "recurrence": "weekly", "anchor_date": None, "valid_from": None,
        "valid_to": None, "active": True})
    now = datetime(2029, 1, 1, tzinfo=UTC)

    slots = await get_available_slots(d, db=db, now=now)
    assert len(slots) == 4 and slots[0].doctor_name == "Dr T" and slots[0].branch_name == "B"
    assert len(await get_available_slots(d, branch_id=str(ObjectId()), db=db, now=now)) == 0

    await db.appointments.insert_one({
        "patient_id": ObjectId(), "doctor_id": doc, "branch_id": br, "treatment": "x",
        "start_datetime": slots[0].start, "end_datetime": slots[0].end, "status": "confirmed"})
    assert len(await get_available_slots(d, db=db, now=now)) == 3

    await db.leaves.insert_one({"doctor_id": doc, "start_date": "2030-01-07", "end_date": "2030-01-07", "reason": ""})
    assert await get_available_slots(d, db=db, now=now) == []


# --- service-level concurrency against the real unique index ---------------------------

async def _clinic(db):
    doc = (await db.doctors.insert_one({"name": "Dr C", "specialty": "x", "active": True, "default_slot_minutes": 30})).inserted_id
    br = (await db.branches.insert_one({"name": "Br", "address": "a", "city": "K", "phone": "1", "active": True})).inserted_id
    for wd in range(7):
        await db.schedule_rules.insert_one({
            "doctor_id": doc, "branch_id": br, "weekday": wd, "start_time": "10:00", "end_time": "12:00", "slot_minutes": 30,
            "recurrence": "weekly", "anchor_date": None, "valid_from": None, "valid_to": None, "active": True})
    return str(doc), str(br)


def _first_slot_start():
    from app.config import get_settings
    from datetime import time
    day = datetime.now(UTC).astimezone(get_settings().tz).date() + timedelta(days=2)
    return datetime.combine(day, time(10), tzinfo=get_settings().tz).astimezone(UTC)


async def test_service_concurrent_bookings_different_patients_exactly_one_wins(db):
    from app.models import AppointmentCreate
    from app.services import appointments as svc
    from app.services.errors import Conflict
    doc, br = await _clinic(db)
    start = _first_slot_start()

    async def attempt(i):
        try:
            _, created = await svc.book(db, AppointmentCreate(patient_name=f"Patient {i}", patient_phone=f"0345 55500{i:02d}",
                                                              doctor_id=doc, branch_id=br, treatment="Checkup", start=start))
            return "created" if created else "replay"
        except Conflict as e:
            assert e.code == "slot_taken"
            return "conflict"

    results = await asyncio.gather(*(attempt(i) for i in range(20)))
    assert results.count("created") == 1 and results.count("conflict") == 19
    assert await db.appointments.count_documents({"doctor_id": ObjectId(doc)}) == 1


async def test_service_concurrent_double_send_same_patient_yields_one_booking(db):
    from app.models import AppointmentCreate
    from app.services import appointments as svc
    doc, br = await _clinic(db)
    start = _first_slot_start()
    req = AppointmentCreate(patient_name="Same Person", patient_phone="0345 5550001", doctor_id=doc, branch_id=br, treatment="Checkup", start=start)
    out = await asyncio.gather(*(svc.book(db, req) for _ in range(15)))
    assert sum(1 for _, created in out if created) == 1          # exactly one real creation
    assert len({v["id"] for v, _ in out}) == 1                    # everyone got the same appointment back
    assert await db.appointments.count_documents({"doctor_id": ObjectId(doc)}) == 1
