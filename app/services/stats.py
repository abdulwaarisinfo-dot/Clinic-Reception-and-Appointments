"""Overview dashboard numbers."""
from __future__ import annotations

from datetime import datetime, timezone

from app.config import get_settings
from app.deps import oid
from app.services.appointments import build_views, local_day_bounds

UTC = timezone.utc


async def overview(db, branch_id: str | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    today = now.astimezone(get_settings().tz).date()
    s, e = local_day_bounds(today)
    base: dict = {}
    if branch_id:
        base["branch_id"] = oid(branch_id, "branch")

    todays = [a async for a in db.appointments.find({**base, "start_datetime": {"$gte": s, "$lt": e}})]
    count = lambda st: sum(1 for a in todays if a["status"] == st)  # noqa: E731
    stats = {
        "total": len(todays), "pending": count("pending"), "confirmed": count("confirmed"),
        "cancelled": count("cancelled"), "completed": count("completed"), "no_show": count("no_show"),
    }

    branches = [b async for b in db.branches.find({"active": True, **({"_id": oid(branch_id)} if branch_id else {})}).sort("name", 1)]
    per_branch = []
    for b in branches:
        mine = [a for a in todays if a["branch_id"] == b["_id"]]
        per_branch.append({
            "id": str(b["_id"]), "name": b["name"],
            "total": sum(1 for a in mine if a["status"] != "cancelled"),
            "pending": sum(1 for a in mine if a["status"] == "pending"),
        })

    upcoming_docs = [a async for a in db.appointments.find(
        {**base, "status": {"$in": ["pending", "confirmed"]}, "start_datetime": {"$gte": now}}
    ).sort("start_datetime", 1).limit(8)]

    recent_docs = [a async for a in db.appointments.find({**base, "updated_at": {"$exists": True}}).sort("updated_at", -1).limit(8)]
    activity = []
    for v in await build_views(db, recent_docs):
        created = v["created_at"] and v["updated_at"] and abs(
            (datetime.fromisoformat(v["updated_at"]) - datetime.fromisoformat(v["created_at"])).total_seconds()) < 2
        v["action"] = "created" if created else {"confirmed": "confirmed", "cancelled": "cancelled", "completed": "completed", "no_show": "no_show"}.get(v["status"], "updated")
        activity.append(v)
    activity.sort(key=lambda v: v["updated_at"] or "", reverse=True)

    return {
        "today": today.isoformat(), "stats": stats, "per_branch": per_branch,
        "upcoming": await build_views(db, upcoming_docs), "activity": activity,
    }
