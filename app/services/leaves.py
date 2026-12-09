"""Doctor leave management. Adding leave flags (never silently cancels) affected appointments."""
from __future__ import annotations

from datetime import date, datetime, timezone

from app.deps import oid
from app.models import Leave
from app.services.appointments import build_views, local_day_bounds
from app.services.errors import NotFound
from app.services.realtime import manager

UTC = timezone.utc


async def affected_appointments(db, doctor_id: str, start: date, end: date) -> list[dict]:
    """Pending/confirmed future appointments of this doctor inside the leave range."""
    s, _ = local_day_bounds(start)
    _, e = local_day_bounds(end)
    docs = [a async for a in db.appointments.find({
        "doctor_id": oid(doctor_id, "doctor"), "status": {"$in": ["pending", "confirmed"]},
        "start_datetime": {"$gte": max(s, datetime.now(UTC)), "$lt": e},
    }).sort("start_datetime", 1)]
    return await build_views(db, docs)


async def list_leaves(db) -> list[dict]:
    doctors = {d["_id"]: d async for d in db.doctors.find({})}
    out = []
    async for x in db.leaves.find({}).sort("start_date", -1):
        lv = Leave.from_mongo(x)
        affected = await affected_appointments(db, lv.doctor_id, lv.start_date, lv.end_date)
        out.append({**lv.model_dump(mode="json"), "doctor_name": doctors.get(x["doctor_id"], {}).get("name", "Unknown doctor"),
                    "affected": affected, "is_past": lv.end_date < datetime.now(UTC).date()})
    return out


async def add_leave(db, leave: Leave, *, origin: str | None = None) -> tuple[Leave, list[dict]]:
    if not await db.doctors.find_one({"_id": oid(leave.doctor_id, "doctor")}):
        raise NotFound("That doctor could not be found.")
    doc = leave.to_mongo()
    doc.pop("_id", None)
    res = await db.leaves.insert_one(doc)
    doc["_id"] = res.inserted_id
    saved = Leave.from_mongo(doc)
    affected = await affected_appointments(db, saved.doctor_id, saved.start_date, saved.end_date)
    await manager.broadcast("leave.changed", {"doctor_id": saved.doctor_id, "affected": len(affected), "origin": origin})
    return saved, affected


async def remove_leave(db, leave_id: str, *, origin: str | None = None) -> None:
    doc = await db.leaves.find_one_and_delete({"_id": oid(leave_id, "leave")})
    if not doc:
        raise NotFound("That leave could not be found.")
    await manager.broadcast("leave.changed", {"doctor_id": str(doc["doctor_id"]), "affected": 0, "origin": origin})
