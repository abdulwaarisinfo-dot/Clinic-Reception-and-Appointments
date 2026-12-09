"""Appointment booking, rescheduling and status changes.

Single entry point for the dashboard AND the public API. Each mutation:
  1. validates against the availability engine,
  2. relies on the partial unique index as the final double-booking guard,
  3. broadcasts a live event.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.config import get_settings
from app.db import ACTIVE_STATUSES
from app.deps import oid
from app.models import Appointment, AppointmentCreate, AppointmentPatch, Patient
from app.services.availability import Slot, get_available_slots
from app.services.errors import Conflict, NotFound, ServiceError
from app.services.realtime import manager

UTC = timezone.utc

# Allowed status moves. Cancelled / completed / no_show are final: to undo, book again.
TRANSITIONS = {
    "pending": {"confirmed", "cancelled"},
    "confirmed": {"completed", "no_show", "cancelled"},
}


# ---- time helpers -------------------------------------------------------------

def local_day_bounds(d: date) -> tuple[datetime, datetime]:
    tz = get_settings().tz
    s = datetime.combine(d, time.min, tzinfo=tz).astimezone(UTC)
    e = datetime.combine(d + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    return s, e


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _label(dt: datetime) -> str:
    return dt.astimezone(get_settings().tz).strftime("%I:%M %p").lstrip("0")


def slot_dict(s: Slot) -> dict[str, Any]:
    local = s.start.astimezone(get_settings().tz)
    return {
        "doctor_id": s.doctor_id, "doctor_name": s.doctor_name,
        "branch_id": s.branch_id, "branch_name": s.branch_name,
        "start": s.start.isoformat().replace("+00:00", "Z"),
        "end": s.end.isoformat().replace("+00:00", "Z"),
        "start_local": local.isoformat(),
        "date": local.date().isoformat(), "label": _label(s.start),
    }


# ---- views ---------------------------------------------------------------------

async def build_views(db, docs: list[dict]) -> list[dict]:
    """Attach patient/doctor/branch names and an on-leave flag to raw appointment docs."""
    if not docs:
        return []
    async def by_id(coll, key):
        ids = list({d[key] for d in docs})
        return {x["_id"]: x async for x in db[coll].find({"_id": {"$in": ids}})}
    patients, doctors, branches = await by_id("patients", "patient_id"), await by_id("doctors", "doctor_id"), await by_id("branches", "branch_id")
    leaves = [x async for x in db.leaves.find({"doctor_id": {"$in": list({d["doctor_id"] for d in docs})}})]
    tz = get_settings().tz
    out = []
    for d in docs:
        start, end = _utc(d["start_datetime"]), _utc(d["end_datetime"])
        local_date = start.astimezone(tz).date()
        p, doc, br = patients.get(d["patient_id"], {}), doctors.get(d["doctor_id"], {}), branches.get(d["branch_id"], {})
        active_future = d["status"] in ("pending", "confirmed") and start > datetime.now(UTC)
        on_leave = active_future and any(
            lv["doctor_id"] == d["doctor_id"] and lv["start_date"] <= local_date.isoformat() <= lv["end_date"] for lv in leaves
        )
        out.append({
            "id": str(d["_id"]),
            "patient_id": str(d["patient_id"]), "patient_name": p.get("name", "Unknown patient"), "patient_phone": p.get("phone", ""),
            "doctor_id": str(d["doctor_id"]), "doctor_name": doc.get("name", "Unknown doctor"), "specialty": doc.get("specialty", ""),
            "branch_id": str(d["branch_id"]), "branch_name": br.get("name", "Unknown branch"),
            "treatment": d["treatment"], "status": d["status"], "source": d["source"], "notes": d.get("notes", ""),
            "start": start.isoformat().replace("+00:00", "Z"), "end": end.isoformat().replace("+00:00", "Z"),
            "date": local_date.isoformat(), "day_label": start.astimezone(tz).strftime("%a %d %b").replace(" 0", " "),
            "time_label": _label(start), "end_label": _label(end),
            "on_leave": bool(on_leave),
            "created_at": _utc(d["created_at"]).isoformat() if d.get("created_at") else None,
            "updated_at": _utc(d["updated_at"]).isoformat() if d.get("updated_at") else None,
        })
    return out


async def get_view(db, appt_id: str) -> dict:
    doc = await db.appointments.find_one({"_id": oid(appt_id, "appointment")})
    if not doc:
        raise NotFound("That appointment could not be found.")
    return (await build_views(db, [doc]))[0]


async def list_appointments(
    db, *, start: date | None = None, end: date | None = None, branch_id: str | None = None,
    doctor_id: str | None = None, q: str | None = None, status: str | None = None, limit: int = 300,
) -> list[dict]:
    """Appointments by local date range (inclusive). With `q`, searches name/phone across all dates."""
    query: dict[str, Any] = {}
    q = (q or "").strip()
    if q:
        ors: list[dict] = [{"name": {"$regex": re.escape(q), "$options": "i"}}]
        digits = re.sub(r"\D", "", q)
        if len(digits) >= 3:
            ors.append({"phone": {"$regex": re.escape(digits.lstrip("0") or digits)}})
        ids = [p["_id"] async for p in db.patients.find({"$or": ors}, {"_id": 1})]
        query["patient_id"] = {"$in": ids}
    elif start and end:
        query["start_datetime"] = {"$gte": local_day_bounds(start)[0], "$lt": local_day_bounds(end)[1]}
    if branch_id:
        query["branch_id"] = oid(branch_id, "branch")
    if doctor_id:
        query["doctor_id"] = oid(doctor_id, "doctor")
    if status:
        query["status"] = status
    docs = [d async for d in db.appointments.find(query).sort("start_datetime", -1 if q else 1).limit(limit)]
    return await build_views(db, docs)


# ---- patients ------------------------------------------------------------------

async def get_or_create_patient(db, name: str, phone: str) -> Patient:
    existing = await db.patients.find_one({"phone": phone})
    if existing:
        return Patient.from_mongo(existing)  # keep the stored name: staff may have corrected it
    p = Patient(name=name, phone=phone)
    doc = p.to_mongo()
    try:
        res = await db.patients.insert_one(doc)
        doc["_id"] = res.inserted_id
    except DuplicateKeyError:  # created concurrently
        doc = await db.patients.find_one({"phone": phone})
    return Patient.from_mongo(doc)


# ---- slot validation -------------------------------------------------------------

async def _alternatives(db, doctor_id: str, branch_id: str | None, after: datetime, limit: int = 5) -> list[dict]:
    """Next free slots for this doctor (any branch if branch_id is None), up to a week ahead."""
    tz = get_settings().tz
    d0 = max(after, datetime.now(UTC)).astimezone(tz).date()
    out: list[dict] = []
    for i in range(8):
        for s in await get_available_slots(d0 + timedelta(days=i), doctor_id, None, db=db):
            if s.start != after:
                out.append(slot_dict(s))
            if len(out) >= limit:
                return out
    return out


async def _find_slot(db, doctor_id: str, branch_id: str, start: datetime, exclude: str | None = None) -> Slot:
    """Return the engine slot for exactly (doctor, branch, start) or raise Conflict / ServiceError."""
    day = start.astimezone(get_settings().tz).date()
    for s in await get_available_slots(day, doctor_id, branch_id, db=db, exclude_appointment_id=exclude):
        if s.start == start:
            return s
    # Not offered: is it because somebody holds it (409) or because it is not a working slot (422)?
    q: dict[str, Any] = {
        "doctor_id": ObjectId(doctor_id), "status": {"$in": list(ACTIVE_STATUSES)},
        "start_datetime": {"$lte": start}, "end_datetime": {"$gt": start},
    }
    if exclude:
        q["_id"] = {"$ne": ObjectId(exclude)}
    if await db.appointments.find_one(q):
        raise Conflict("That slot has just been taken. Please choose another time.", code="slot_taken",
                       alternatives=await _alternatives(db, doctor_id, branch_id, start))
    raise ServiceError("The doctor is not available at that time and branch. Please pick one of the listed slots.", code="slot_unavailable")


# ---- mutations -------------------------------------------------------------------

async def book(db, data: AppointmentCreate, *, origin: str | None = None) -> tuple[dict, bool]:
    """Book a slot. Returns (appointment_view, created).

    Idempotent: re-sending the same patient/doctor/start returns the existing booking
    with created=False. A different patient on a taken slot raises Conflict (HTTP 409).
    """
    if not await db.doctors.find_one({"_id": oid(data.doctor_id, "doctor"), "active": True}):
        raise NotFound("That doctor could not be found or is not active.")
    if not await db.branches.find_one({"_id": oid(data.branch_id, "branch"), "active": True}):
        raise NotFound("That branch could not be found or is not active.")

    if data.patient_id:
        pdoc = await db.patients.find_one({"_id": oid(data.patient_id, "patient")})
        if not pdoc:
            raise NotFound("That patient could not be found.")
        patient = Patient.from_mongo(pdoc)
    else:
        patient = await get_or_create_patient(db, data.patient_name or "", data.patient_phone or "")

    replay_q = {
        "patient_id": ObjectId(patient.id), "doctor_id": ObjectId(data.doctor_id),
        "start_datetime": data.start, "status": {"$in": list(ACTIVE_STATUSES)},
    }
    replay = await db.appointments.find_one(replay_q)
    if replay:
        return (await build_views(db, [replay]))[0], False

    slot = await _find_slot(db, data.doctor_id, data.branch_id, data.start)
    now = datetime.now(UTC)
    doc = Appointment(
        patient_id=patient.id, doctor_id=data.doctor_id, branch_id=data.branch_id, treatment=data.treatment,
        start_datetime=slot.start, end_datetime=slot.end, status=data.status, source=data.source,
        notes=data.notes, created_at=now, updated_at=now,
    ).to_mongo()
    try:
        res = await db.appointments.insert_one(doc)  # unique index = last line of defence under concurrency
    except DuplicateKeyError:
        # Lost a race. If the winner is the SAME patient (a client double-send), this is an
        # idempotent replay, not a conflict.
        winner = await db.appointments.find_one(replay_q)
        if winner:
            return (await build_views(db, [winner]))[0], False
        raise Conflict("That slot has just been taken. Please choose another time.", code="slot_taken",
                       alternatives=await _alternatives(db, data.doctor_id, data.branch_id, data.start)) from None
    doc["_id"] = res.inserted_id
    view = (await build_views(db, [doc]))[0]
    await manager.broadcast("appointment.created", {"action": "created", "appointment": view, "origin": origin})
    return view, True


async def update(db, appt_id: str, patch: AppointmentPatch, *, origin: str | None = None) -> dict:
    cur = await db.appointments.find_one({"_id": oid(appt_id, "appointment")})
    if not cur:
        raise NotFound("That appointment could not be found.")
    changes: dict[str, Any] = {}
    action = "updated"

    if patch.start or patch.doctor_id or patch.branch_id:
        if cur["status"] not in ("pending", "confirmed"):
            raise ServiceError(f"A {cur['status'].replace('_', ' ')} appointment cannot be rescheduled.", code="cannot_reschedule")
        doctor_id = patch.doctor_id or str(cur["doctor_id"])
        branch_id = patch.branch_id or str(cur["branch_id"])
        start = patch.start or _utc(cur["start_datetime"])
        if (doctor_id, branch_id, start) != (str(cur["doctor_id"]), str(cur["branch_id"]), _utc(cur["start_datetime"])):
            slot = await _find_slot(db, doctor_id, branch_id, start, exclude=appt_id)
            changes.update(doctor_id=ObjectId(doctor_id), branch_id=ObjectId(branch_id),
                           start_datetime=slot.start, end_datetime=slot.end)
            action = "rescheduled"

    if patch.status and patch.status != cur["status"]:
        if patch.status not in TRANSITIONS.get(cur["status"], set()):
            raise ServiceError(f"A {cur['status'].replace('_', ' ')} appointment cannot be marked {patch.status.replace('_', ' ')}.", code="invalid_status_change")
        changes["status"] = patch.status
        action = patch.status
    if patch.notes is not None and patch.notes != cur.get("notes", ""):
        changes["notes"] = patch.notes
    if patch.treatment and patch.treatment != cur["treatment"]:
        changes["treatment"] = patch.treatment

    if not changes:
        return (await build_views(db, [cur]))[0]
    changes["updated_at"] = datetime.now(UTC)
    try:
        await db.appointments.update_one({"_id": cur["_id"]}, {"$set": changes})
    except DuplicateKeyError:
        raise Conflict("That slot has just been taken. Please choose another time.", code="slot_taken") from None
    view = await get_view(db, appt_id)
    event = "appointment.cancelled" if view["status"] == "cancelled" else "appointment.updated"
    await manager.broadcast(event, {"action": action, "appointment": view, "origin": origin})
    return view
