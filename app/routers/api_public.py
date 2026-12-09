"""Public JSON API for the future WhatsApp AI agent, mounted at /api/v1.

A thin layer: every business rule lives in services/ (availability, appointments,
schedules, patients) and is shared with the dashboard. This module only
authenticates, validates input, and shapes responses.
"""
from __future__ import annotations

from datetime import date as Date
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.deps import get_database
from app.models import AppointmentCreate, AppointmentPatch
from app.models.api import (
    AppointmentResult, AvailabilityOut, BookingOut, BranchesOut, DoctorsOut, ErrorOut, LookupOut, ScheduleOut,
)
from app.models.appointment import Source
from app.security import check_api_key
from app.services import appointments as svc
from app.services import catalog, patients, schedules
from app.services.availability import get_available_slots
from app.services.errors import ServiceError

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
SLOT_LENGTH_NOTE = "Slot length comes from the doctor's schedule rule for now; the treatment does not change it."

DESCRIPTION = """
JSON API for the clinic's WhatsApp assistant. Same booking engine as the staff dashboard.

**Authentication.** Send your key in the `X-API-Key` header on every endpoint below. A missing or wrong key returns `401`.

**Times.** Slots are returned in UTC (`start`, `end`) and in clinic local time (`start_local`, `label`, Asia/Karachi).
To book, send a slot's `start` value back unchanged.

**Errors** always look like `{"error": {"code": "...", "message": "..."}}`. The message is plain English and safe to relay.
Codes: `unauthorized`, `invalid_request`, `not_found`, `slot_taken` (409, includes `alternatives`),
`slot_unavailable`, `cannot_reschedule`, `invalid_status_change`.

**Treatment and slot length.** `treatment` is accepted by `/availability` so callers can already send it, but slot
length currently comes from the doctor's schedule rule, not from the treatment.
"""

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="The API key from the server's .env (API_KEY).")


class ApiAuthError(Exception):
    pass


async def require_api_key(key: str | None = Depends(api_key_header)) -> None:
    if not check_api_key(key):
        raise ApiAuthError()


router = APIRouter(
    dependencies=[Depends(require_api_key)],
    responses={401: {"model": ErrorOut, "description": "Missing or invalid X-API-Key."}},
)


# ---- presentation helpers (no business logic) -----------------------------------------

def _label(d: Date) -> str:
    return d.strftime("%a %d %b").replace(" 0", " ")


def public_appointment(v: dict) -> dict:
    tz = get_settings().tz
    start_local = datetime.fromisoformat(v["start"].replace("Z", "+00:00")).astimezone(tz).isoformat()
    return {
        "id": v["id"], "status": v["status"], "treatment": v["treatment"],
        "start": v["start"], "end": v["end"], "start_local": start_local,
        "date": v["date"], "day": v["day_label"], "time": v["time_label"],
        "doctor": {"id": v["doctor_id"], "name": v["doctor_name"], "specialty": v["specialty"]},
        "branch": {"id": v["branch_id"], "name": v["branch_name"]},
        "patient": {"id": v["patient_id"], "name": v["patient_name"], "phone": v["patient_phone"]},
        "source": v["source"], "notes": v["notes"], "doctor_on_leave": v["on_leave"],
    }


# ---- endpoints ------------------------------------------------------------------------------

@router.get("/availability", response_model=AvailabilityOut, tags=["Availability"], summary="Free appointment slots")
async def availability(
    date: Date = Query(description="Local date to check, YYYY-MM-DD."),
    doctor_id: str | None = Query(default=None, description="Only this doctor."),
    branch_id: str | None = Query(default=None, description="Only this branch."),
    treatment: str | None = Query(default=None, description="Accepted for forward compatibility. Slot length currently comes from the schedule rule, not the treatment."),
    days: int = Query(default=1, ge=1, le=14, description="Look this many consecutive days ahead, starting at `date`."),
    db=Depends(get_database),
):
    """Free slots on `date` (or the next `days` days). Slots in the past, on leave, or already booked are never returned."""
    doctor_id, branch_id = doctor_id or None, branch_id or None
    if doctor_id:
        await catalog.get_doctor(db, doctor_id)
    if branch_id:
        await catalog.get_branch(db, branch_id)
    slots = []
    for i in range(days):
        slots += [svc.slot_dict(s) for s in await get_available_slots(date + timedelta(days=i), doctor_id, branch_id, db=db)]
    return {"date": date, "days": days, "treatment": treatment or None,
            "note": SLOT_LENGTH_NOTE if treatment else None, "count": len(slots), "slots": slots}


@router.get("/doctors", response_model=DoctorsOut, tags=["Directory"], summary="Active doctors")
async def doctors(db=Depends(get_database)):
    return {"doctors": [d.model_dump() for d in await catalog.list_doctors(db, active_only=True)]}


@router.get("/branches", response_model=BranchesOut, tags=["Directory"], summary="Active branches")
async def branches(db=Depends(get_database)):
    return {"branches": [b.model_dump() for b in await catalog.list_branches(db, active_only=True)]}


@router.get("/doctors/{doctor_id}/schedule", response_model=ScheduleOut, tags=["Directory"],
            summary="Where a doctor sits over the next weeks")
async def doctor_schedule(doctor_id: str, weeks: int = Query(default=4, ge=1, le=12), db=Depends(get_database)):
    """Weekly rules plus the upcoming calendar. Alternate-week rotations are listed under `rotation`."""
    doctor = await catalog.get_doctor(db, doctor_id)
    preview = await schedules.doctor_preview(db, doctor_id, weeks)
    names = {b.id: b.name for b in await catalog.list_branches(db)}
    rules = [
        {"weekday": WEEKDAYS[r.weekday], "branch_id": r.branch_id, "branch_name": names.get(r.branch_id, "Unknown branch"),
         "start_time": r.start_time, "end_time": r.end_time, "slot_minutes": r.slot_minutes,
         "alternate_weeks": r.recurrence == "alternate", "first_date": r.anchor_date,
         "valid_from": r.valid_from, "valid_until": r.valid_to}
        for r in await schedules.list_rules(db, doctor_id) if r.active
    ]
    days = [
        {"date": d["date"], "weekday": WEEKDAYS[Date.fromisoformat(d["date"]).weekday()], "label": _label(Date.fromisoformat(d["date"])),
         "on_leave": d["on_leave"],
         "sessions": [{**s, "alternate_weeks": s["recurrence"] == "alternate"} for s in d["sessions"]]}
        for week in preview["weeks"] for d in week if not d["is_past"] and (d["sessions"] or d["on_leave"])
    ]
    rotation = [{**x, "label": _label(Date.fromisoformat(x["date"]))} for x in preview["rotation"]]
    return {"doctor": doctor.model_dump(), "rules": rules, "days": days, "rotation": rotation}


class ApiBooking(AppointmentCreate):
    """Booking request. Identify the patient by `patient_id`, or by `patient_name` + `patient_phone` (created if new)."""
    source: Source = "whatsapp"


@router.post(
    "/appointments", response_model=BookingOut, status_code=201, tags=["Appointments"], summary="Book a slot",
    responses={
        200: {"model": BookingOut, "description": "The same patient already holds this exact slot; returned unchanged (`created: false`)."},
        409: {"model": ErrorOut, "description": "Someone else holds the slot. `error.alternatives` lists the next free slots."},
        404: {"model": ErrorOut}, 422: {"model": ErrorOut},
    },
)
async def book(body: ApiBooking, response: Response, db=Depends(get_database)):
    """Idempotent: re-sending the same patient + doctor + start returns the existing booking with HTTP 200."""
    view, created = await svc.book(db, body, origin="api")
    if not created:
        response.status_code = 200
    return {"created": created, "appointment": public_appointment(view)}


@router.get("/appointments/{appointment_id}", response_model=AppointmentResult, tags=["Appointments"], summary="Look up one appointment",
            responses={404: {"model": ErrorOut}})
async def get_appointment(appointment_id: str, db=Depends(get_database)):
    return {"appointment": public_appointment(await svc.get_view(db, appointment_id))}


@router.patch(
    "/appointments/{appointment_id}", response_model=AppointmentResult, tags=["Appointments"],
    summary="Reschedule, confirm or cancel",
    responses={409: {"model": ErrorOut, "description": "The new slot is taken."}, 404: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
async def patch_appointment(appointment_id: str, body: AppointmentPatch, db=Depends(get_database)):
    """Send `start` (and optionally `doctor_id` / `branch_id`) to reschedule, or `status` to confirm or cancel (`"cancelled"`)."""
    return {"appointment": public_appointment(await svc.update(db, appointment_id, body, origin="api"))}


@router.get("/patients/lookup", response_model=LookupOut, tags=["Patients"], summary="Find a patient by phone number")
async def patient_lookup(phone: str = Query(min_length=3, description="Any common format, e.g. 0300 1234567 or +92 300 1234567."),
                         db=Depends(get_database)):
    p = await patients.lookup_by_phone(db, phone)
    if not p:
        return {"found": False, "patient": None, "upcoming_appointments": []}
    upcoming = await patients.upcoming_appointments(db, p.id)
    return {"found": True, "patient": {"id": p.id, "name": p.name, "phone": p.phone},
            "upcoming_appointments": [public_appointment(v) for v in upcoming]}


# ---- app factory --------------------------------------------------------------------------------

def _error(status: int, code: str, message: str, **extra) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)


def create_api_app() -> FastAPI:
    """Own FastAPI app (own docs, own error format) mounted by app.main at /api/v1."""
    from app.validation import friendly

    api = FastAPI(title="Clinic Reception API", version="1.0.0", description=DESCRIPTION,
                  docs_url="/docs", redoc_url=None, openapi_url="/openapi.json")
    api.include_router(router)

    @api.exception_handler(ApiAuthError)
    async def _auth(request: Request, exc: ApiAuthError):
        r = _error(401, "unauthorized", "Missing or invalid API key. Send it in the X-API-Key header.")
        r.headers["WWW-Authenticate"] = "ApiKey"
        return r

    @api.exception_handler(ServiceError)
    async def _service(request: Request, exc: ServiceError):
        return _error(exc.status_code, exc.code, exc.message, **exc.extra)

    @api.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = dict(friendly(e) for e in exc.errors())
        message = "Some details are missing or not valid: " + "; ".join(f"{k}: {v}" for k, v in fields.items())
        return _error(422, "invalid_request", message, fields=fields)

    @api.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        text = {404: "That endpoint does not exist.", 405: "That HTTP method is not allowed here."}.get(exc.status_code, str(exc.detail))
        return _error(exc.status_code, {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error"), text)

    @api.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        return _error(500, "internal_error", "Something went wrong on our side. Please try again in a moment.")

    return api
