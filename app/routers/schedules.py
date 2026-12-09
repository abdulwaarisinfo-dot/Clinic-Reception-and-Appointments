from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request

from app.config import get_settings
from app.deps import get_database, oid, origin
from app.models import Leave, ScheduleRule
from app.security import require_admin
from app.services import catalog, schedules
from app.services.realtime import manager
from app.templating import page

router = APIRouter(prefix="/schedule", dependencies=[Depends(require_admin)])


@router.get("")
async def schedule_page(request: Request, doctor_id: str | None = None, db=Depends(get_database)):
    doctors = await catalog.list_doctors(db, active_only=True)
    selected = next((d for d in doctors if d.id == doctor_id), doctors[0] if doctors else None)
    branches = await catalog.list_branches(db, active_only=True)
    rules, preview = [], None
    if selected:
        rules = [r.model_dump(mode="json") for r in await schedules.list_rules(db, selected.id)]
        preview = await schedules.doctor_preview(db, selected.id)
    return await page(
        request, "schedule.html", db, "schedule",
        doctors=[d.model_dump(mode="json") for d in doctors],
        selected=selected.model_dump(mode="json") if selected else None,
        branches=[b.model_dump(mode="json") for b in branches],
        rules=rules, preview=preview,
        branch_names={b.id: b.name for b in branches},
    )


@router.get("/{doctor_id}/preview")
async def preview(doctor_id: str, weeks: int = 4, db=Depends(get_database)):
    return await schedules.doctor_preview(db, doctor_id, weeks)


@router.post("/rules", status_code=201)
async def create_rule(request: Request, body: ScheduleRule, db=Depends(get_database)):
    saved = await schedules.save_rule(db, body)
    await manager.broadcast("schedule.changed", {"doctor_id": saved.doctor_id, "origin": origin(request)})
    return saved.model_dump(mode="json")


@router.put("/rules/{rule_id}")
async def update_rule(request: Request, rule_id: str, body: ScheduleRule, db=Depends(get_database)):
    saved = await schedules.save_rule(db, body, rule_id)
    await manager.broadcast("schedule.changed", {"doctor_id": saved.doctor_id, "origin": origin(request)})
    return saved.model_dump(mode="json")


@router.delete("/rules/{rule_id}")
async def delete_rule(request: Request, rule_id: str, db=Depends(get_database)):
    doctor_id = await schedules.delete_rule(db, rule_id)
    await manager.broadcast("schedule.changed", {"doctor_id": doctor_id, "origin": origin(request)})
    return {"ok": True}
