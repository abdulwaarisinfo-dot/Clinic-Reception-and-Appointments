from fastapi import APIRouter, Depends, Request

from app.deps import get_database, origin
from app.models import Doctor
from app.security import require_admin
from app.services import catalog
from app.services.realtime import manager
from app.templating import page

router = APIRouter(prefix="/doctors", dependencies=[Depends(require_admin)])


@router.get("")
async def doctors_page(request: Request, db=Depends(get_database)):
    doctors = [d.model_dump(mode="json") for d in await catalog.list_doctors(db)]
    counts = {}
    async for row in db.schedule_rules.aggregate([{"$match": {"active": True}}, {"$group": {"_id": "$doctor_id", "n": {"$sum": 1}}}]):
        counts[str(row["_id"])] = row["n"]
    for d in doctors:
        d["rule_count"] = counts.get(d["id"], 0)
    return await page(request, "doctors.html", db, "doctors", doctors=doctors)


@router.post("", status_code=201)
async def create_doctor(request: Request, body: Doctor, db=Depends(get_database)):
    saved = await catalog.save_doctor(db, body)
    await manager.broadcast("doctor.changed", {"id": saved.id, "origin": origin(request)})
    return saved.model_dump(mode="json")


@router.put("/{doctor_id}")
async def update_doctor(request: Request, doctor_id: str, body: Doctor, db=Depends(get_database)):
    saved = await catalog.save_doctor(db, body, doctor_id)
    await manager.broadcast("doctor.changed", {"id": saved.id, "origin": origin(request)})
    return saved.model_dump(mode="json")
