"""Core scheduling engine.

Split in two layers so the logic is testable without a database:

  * `generate_slots(...)`  pure function: rules + leaves + booked intervals -> slots
  * `get_available_slots`  thin async loader that fetches those inputs from MongoDB

Time handling: rules are expressed in clinic-local wall time (settings.TIMEZONE).
Slots are returned as aware UTC datetimes; convert for display only.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from bson import ObjectId

from app.config import get_settings
from app.db import ACTIVE_STATUSES, get_db
from app.models import Leave, ScheduleRule

UTC = timezone.utc


@dataclass(frozen=True)
class Slot:
    doctor_id: str
    branch_id: str
    start: datetime  # aware, UTC
    end: datetime  # aware, UTC
    doctor_name: str = ""
    branch_name: str = ""


@dataclass(frozen=True)
class Booked:
    """An occupied interval for one doctor (from a non-cancelled appointment)."""
    doctor_id: str
    start: datetime
    end: datetime


def rule_applies(rule: ScheduleRule, d: date) -> bool:
    """Does `rule` generate slots on local date `d`?"""
    if not rule.active or d.weekday() != rule.weekday:
        return False
    if rule.valid_from and d < rule.valid_from:
        return False
    if rule.valid_to and d > rule.valid_to:
        return False
    if rule.recurrence == "alternate":
        assert rule.anchor_date is not None  # guaranteed by model validation
        if d < rule.anchor_date:  # anchor is the first date the rule applies
            return False
        # Weekday matches the anchor's, so the day delta is a multiple of 7;
        # even week-number => on-week, odd => off-week.
        return ((d - rule.anchor_date).days // 7) % 2 == 0
    return True


def _parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def generate_slots(
    d: date,
    rules: list[ScheduleRule],
    leaves: list[Leave],
    booked: list[Booked],
    now: datetime,
    tz: ZoneInfo,
) -> list[Slot]:
    """Pure slot generation for one local date. Output is sorted and de-duplicated."""
    on_leave = {lv.doctor_id for lv in leaves if lv.start_date <= d <= lv.end_date}
    booked_by_doc: dict[str, list[Booked]] = {}
    for b in booked:
        booked_by_doc.setdefault(b.doctor_id, []).append(b)

    seen: set[tuple[str, datetime]] = set()
    out: list[Slot] = []
    for rule in rules:
        if rule.doctor_id in on_leave or not rule_applies(rule, d):
            continue
        step = timedelta(minutes=rule.slot_minutes)
        cur = datetime.combine(d, _parse_hhmm(rule.start_time), tzinfo=tz)
        stop = datetime.combine(d, _parse_hhmm(rule.end_time), tzinfo=tz)
        while cur + step <= stop:  # a slot must fit entirely inside the window
            s, e = cur.astimezone(UTC), (cur + step).astimezone(UTC)
            cur += step
            if s <= now:  # in the past (or starting right now)
                continue
            # Overlap test (not just equal start) so rules with different slot
            # lengths cannot offer a slot that clashes with an existing booking.
            if any(s < b.end and e > b.start for b in booked_by_doc.get(rule.doctor_id, [])):
                continue
            key = (rule.doctor_id, s)
            if key in seen:
                continue
            seen.add(key)
            out.append(Slot(rule.doctor_id, rule.branch_id, s, e))
    out.sort(key=lambda x: (x.start, x.doctor_id))
    return out


async def get_available_slots(
    date: date,  # noqa: A002  (name fixed by the spec)
    doctor_id: str | None = None,
    branch_id: str | None = None,
    *,
    db=None,
    now: datetime | None = None,
    exclude_appointment_id: str | None = None,
) -> list[Slot]:
    """Free slots on a clinic-local `date`, optionally filtered by doctor/branch."""
    db = db if db is not None else get_db()
    tz = get_settings().tz
    now = now or datetime.now(UTC)
    d = date

    # Only active doctors and branches can offer slots.
    doctors = {str(x["_id"]): x async for x in db.doctors.find({"active": True})}
    branches = {str(x["_id"]): x async for x in db.branches.find({"active": True})}

    q: dict = {"active": True, "weekday": d.weekday()}
    if doctor_id:
        q["doctor_id"] = ObjectId(doctor_id)
    if branch_id:
        q["branch_id"] = ObjectId(branch_id)
    rules = [ScheduleRule.from_mongo(r) async for r in db.schedule_rules.find(q)]
    rules = [r for r in rules if r.doctor_id in doctors and r.branch_id in branches]
    if not rules:
        return []

    doc_oids = list({ObjectId(r.doctor_id) for r in rules})
    iso = d.isoformat()
    leaves = [
        Leave.from_mongo(x)
        async for x in db.leaves.find(
            {"doctor_id": {"$in": doc_oids}, "start_date": {"$lte": iso}, "end_date": {"$gte": iso}}
        )
    ]

    # Booked intervals for the whole local day, regardless of branch: a doctor
    # cannot be in two places at once.
    day_start = datetime.combine(d, time.min, tzinfo=tz).astimezone(UTC)
    day_end = day_start + timedelta(days=1)
    bq: dict = {
        "doctor_id": {"$in": doc_oids},
        "status": {"$in": list(ACTIVE_STATUSES)},
        "start_datetime": {"$gte": day_start - timedelta(hours=6), "$lt": day_end},
    }
    if exclude_appointment_id:  # rescheduling: the appointment must not block its own new slot
        bq["_id"] = {"$ne": ObjectId(exclude_appointment_id)}
    booked = [
        Booked(str(a["doctor_id"]), a["start_datetime"], a["end_datetime"])
        async for a in db.appointments.find(bq)
    ]

    slots = generate_slots(d, rules, leaves, booked, now, tz)
    return [
        replace(
            s,
            doctor_name=doctors[s.doctor_id]["name"],
            branch_name=branches[s.branch_id]["name"],
        )
        for s in slots
    ]
