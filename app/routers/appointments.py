from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, Request

from app.config import get_settings
from app.deps import get_database, origin
from app.models import AppointmentCreate, AppointmentPatch, TREATMENTS
from app.security import require_admin
from app.services import appointments as svc
from app.services import catalog
from app.services.availability import get_available_slots
from app.services.errors import ServiceError
from app.templating import page

router = APIRouter(prefix="/appointments", dependencies=[Depends(require_admin)])


@router.get("")
async def appointments_page(request: Request, db=Depends(get_database)):
    today = datetime.now(timezone.utc).astimezone(get_settings().tz).date().isoformat()
    doctors = [{"id": d.id, "name": d.name} for d in await catalog.list_doctors(db, active_only=True)]
    return await page(request, "appointments.html", db, "appointments", today=today, doctors=doctors, treatments=TREATMENTS)


@router.get("/data")
async def data(
    start: date | None = None, end: date | None = None, branch_id: str | None = None,
    doctor_id: str | None = None, q: str | None = None, status: str | None = None, db=Depends(get_database),
):
    if not q and not (start and end):
        raise ServiceError("Choose a date range.")
    items = await svc.list_appointments(db, start=start, end=end, branch_id=branch_id or None,
                                        doctor_id=doctor_id or None, q=q, status=status or None)
    return {"appointments": items, "searching": bool(q)}


@router.get("/slots")
async def slots(date: date, doctor_id: str | None = None, branch_id: str | None = None,
                exclude: str | None = None, db=Depends(get_database)):
    found = await get_available_slots(date, doctor_id or None, branch_id or None, db=db, exclude_appointment_id=exclude or None)
    return {"slots": [svc.slot_dict(s) for s in found]}


@router.post("")
async def create(request: Request, body: AppointmentCreate, db=Depends(get_database)):
    view, created = await svc.book(db, body, origin=origin(request))
    return view


@router.patch("/{appointment_id}")
async def patch(request: Request, appointment_id: str, body: AppointmentPatch, db=Depends(get_database)):
    return await svc.update(db, appointment_id, body, origin=origin(request))
