"""Schedule rule management and the rotation preview."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from bson import ObjectId

from app.config import get_settings
from app.deps import oid
from app.models import Leave, ScheduleRule
from app.services.availability import rule_applies
from app.services.errors import Conflict, NotFound, ServiceError


def rules_conflict(a: ScheduleRule, b: ScheduleRule) -> bool:
    """True if two rules of the same doctor could put them in two places at once.

    Needs: same weekday, overlapping time windows, overlapping validity ranges, and
    recurrences that can fall on the same date:
      weekly vs anything       -> same dates
      alternate vs alternate   -> same dates only when on the same 14-day parity
    """
    if not (a.active and b.active) or a.doctor_id != b.doctor_id or a.weekday != b.weekday:
        return False
    if not (a.start_time < b.end_time and b.start_time < a.end_time):
        return False
    a_from, a_to = a.valid_from or date.min, a.valid_to or date.max
    b_from, b_to = b.valid_from or date.min, b.valid_to or date.max
    if a_to < b_from or b_to < a_from:
        return False
    if a.recurrence == "alternate" and b.recurrence == "alternate":
        assert a.anchor_date and b.anchor_date
        return ((a.anchor_date - b.anchor_date).days // 7) % 2 == 0
    return True


async def list_rules(db, doctor_id: str | None = None) -> list[ScheduleRule]:
    q = {"doctor_id": oid(doctor_id, "doctor")} if doctor_id else {}
    rules = [ScheduleRule.from_mongo(x) async for x in db.schedule_rules.find(q)]
    rules.sort(key=lambda r: (r.weekday, r.start_time))
    return rules


async def save_rule(db, rule: ScheduleRule, rule_id: str | None = None) -> ScheduleRule:
    if not await db.doctors.find_one({"_id": oid(rule.doctor_id, "doctor")}):
        raise NotFound("That doctor could not be found.")
    if not await db.branches.find_one({"_id": oid(rule.branch_id, "branch")}):
        raise NotFound("That branch could not be found.")

    for other in await list_rules(db, rule.doctor_id):
        if other.id != rule_id and rules_conflict(rule, other):
            branch = await db.branches.find_one({"_id": ObjectId(other.branch_id)})
            raise Conflict(
                f"This overlaps another rule for this doctor ({branch['name'] if branch else 'another branch'}, "
                f"{other.start_time}-{other.end_time}"
                f"{', alternate weeks' if other.recurrence == 'alternate' else ''}). "
                "A doctor cannot be at two places at once.",
                conflicting_rule_id=other.id,
            )

    doc = rule.to_mongo()
    doc.pop("_id", None)
    if rule_id is None:
        res = await db.schedule_rules.insert_one(doc)
        doc["_id"] = res.inserted_id
    else:
        res = await db.schedule_rules.update_one({"_id": oid(rule_id, "rule")}, {"$set": doc})
        if res.matched_count == 0:
            raise NotFound("That schedule rule could not be found.")
        doc["_id"] = ObjectId(rule_id)
    return ScheduleRule.from_mongo(doc)


async def delete_rule(db, rule_id: str) -> str:
    doc = await db.schedule_rules.find_one_and_delete({"_id": oid(rule_id, "rule")})
    if not doc:
        raise NotFound("That schedule rule could not be found.")
    return str(doc["doctor_id"])


def build_preview(
    rules: list[ScheduleRule],
    leaves: list[Leave],
    branch_names: dict[str, str],
    today: date,
    weeks: int = 4,
) -> dict:
    """Calendar-style preview of where a doctor sits, `weeks` rows starting at this week's Monday.

    Returns {"weeks": [[day, ...7], ...], "rotation": [...]}, where `rotation` lists the
    upcoming dates governed by alternate-week rules, e.g. "Fri 12 Dec: Gulistan-e-Johar".
    """
    if not 1 <= weeks <= 12:
        raise ServiceError("weeks must be between 1 and 12")
    monday = today - timedelta(days=today.weekday())
    out_weeks, rotation = [], []
    for w in range(weeks):
        row = []
        for i in range(7):
            d = monday + timedelta(days=7 * w + i)
            leave = next((lv for lv in leaves if lv.start_date <= d <= lv.end_date), None)
            sessions = []
            for r in sorted((r for r in rules if rule_applies(r, d)), key=lambda r: r.start_time):
                sess = {
                    "branch_id": r.branch_id,
                    "branch_name": branch_names.get(r.branch_id, "Unknown branch"),
                    "start_time": r.start_time,
                    "end_time": r.end_time,
                    "recurrence": r.recurrence,
                }
                sessions.append(sess)
                if r.recurrence == "alternate" and d >= today and not leave:
                    rotation.append({"date": d.isoformat(), "branch_name": sess["branch_name"]})
            row.append({
                "date": d.isoformat(),
                "is_today": d == today,
                "is_past": d < today,
                "on_leave": leave is not None,
                "leave_reason": leave.reason if leave else "",
                "sessions": sessions,
            })
        out_weeks.append(row)
    rotation.sort(key=lambda x: x["date"])
    return {"weeks": out_weeks, "rotation": rotation}


async def doctor_preview(db, doctor_id: str, weeks: int = 4) -> dict:
    """Preview for one doctor starting this week (clinic-local). Used by the dashboard and the API."""
    from app.services.catalog import list_branches  # local import: catalog does not depend on us

    rules = await list_rules(db, doctor_id)
    leaves = [Leave.from_mongo(x) async for x in db.leaves.find({"doctor_id": oid(doctor_id)})]
    names = {b.id: b.name for b in await list_branches(db)}
    today = datetime.now(timezone.utc).astimezone(get_settings().tz).date()
    return build_preview(rules, leaves, names, today, weeks)
