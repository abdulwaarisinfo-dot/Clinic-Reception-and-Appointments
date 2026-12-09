from __future__ import annotations

from datetime import datetime, timezone

from app.deps import oid
from app.models import Patient, normalize_phone
from app.config import get_settings
from app.services.appointments import _utc, build_views
from app.services.errors import NotFound, ServiceError


async def lookup_by_phone(db, phone: str) -> Patient | None:
    try:
        norm = normalize_phone(phone)
    except ValueError as e:
        raise ServiceError(str(e)) from None
    doc = await db.patients.find_one({"phone": norm})
    return Patient.from_mongo(doc) if doc else None


async def list_patients(db) -> list[dict]:
    stats = {}
    async for r in db.appointments.aggregate([
        {"$group": {"_id": "$patient_id", "n": {"$sum": 1}, "last": {"$max": "$start_datetime"}}}
    ]):
        stats[r["_id"]] = r
    out = []
    async for p in db.patients.find({}).sort("name", 1):
        st = stats.get(p["_id"], {})
        out.append({**Patient.from_mongo(p).model_dump(mode="json"), "appointment_count": st.get("n", 0),
                    "last_appointment": _utc(st["last"]).astimezone(get_settings().tz).date().isoformat() if st.get("last") else None})
    return out


async def history(db, patient_id: str) -> dict:
    pdoc = await db.patients.find_one({"_id": oid(patient_id, "patient")})
    if not pdoc:
        raise NotFound("That patient could not be found.")
    docs = [a async for a in db.appointments.find({"patient_id": pdoc["_id"]}).sort("start_datetime", -1)]
    return {"patient": Patient.from_mongo(pdoc).model_dump(mode="json"), "appointments": await build_views(db, docs)}


async def upcoming_appointments(db, patient_id: str) -> list[dict]:
    """Pending/confirmed appointments from now on, soonest first."""
    docs = [a async for a in db.appointments.find({
        "patient_id": oid(patient_id, "patient"), "status": {"$in": ["pending", "confirmed"]},
        "start_datetime": {"$gte": datetime.now(timezone.utc)},
    }).sort("start_datetime", 1).limit(20)]
    return await build_views(db, docs)
