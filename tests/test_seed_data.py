"""The seed dataset is built in memory, so it can be validated without MongoDB."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import seed
from app.models import ScheduleRule
from app.services.availability import generate_slots, rule_applies

TZ = ZoneInfo("Asia/Karachi")
NOW = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 8)


@pytest.fixture(scope="module")
def ds():
    return seed.build_dataset(TODAY, NOW, TZ)


def test_counts(ds):
    assert len(ds.branches) == 4 and len(ds.doctors) == 8 and len(ds.patients) == 15
    assert len(ds.leaves) == 2
    future = [a for a in ds.appointments if a["start_datetime"] > NOW]
    past = [a for a in ds.appointments if a["start_datetime"] <= NOW]
    assert len(future) == 40
    assert 10 <= len(past) <= 14


def test_past_week_has_completed_and_no_show(ds):
    past = [a for a in ds.appointments if a["start_datetime"] <= NOW]
    assert {a["status"] for a in past} >= {"completed", "no_show"}
    assert all(a["start_datetime"] >= NOW - timedelta(days=8) for a in past)
    assert not any(a["status"] in ("completed", "no_show") for a in ds.appointments if a["start_datetime"] > NOW)


def test_every_doctor_has_rules(ds):
    assert {r["doctor_id"] for r in ds.rules} == {d["_id"] for d in ds.doctors}


def test_no_doctor_in_two_branches_at_once(ds):
    """No doctor has two applicable rules whose time windows overlap on any day."""
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules]
    for i in range(28):
        d = TODAY + timedelta(days=i)
        per_doc: dict[str, list[ScheduleRule]] = {}
        for r in rules:
            if rule_applies(r, d):
                per_doc.setdefault(r.doctor_id, []).append(r)
        for rs in per_doc.values():
            for x, a in enumerate(rs):
                for b in rs[x + 1:]:
                    assert a.end_time <= b.start_time or b.end_time <= a.start_time, (d, a, b)


def test_no_duplicate_active_bookings(ds):
    active = [(a["doctor_id"], a["start_datetime"]) for a in ds.appointments if a["status"] != "cancelled"]
    assert len(active) == len(set(active))


def test_mixed_statuses_and_sources(ds):
    assert len({a["status"] for a in ds.appointments}) >= 3
    assert len({a["source"] for a in ds.appointments}) >= 3


def test_jamal_alternates_branch_on_upcoming_fridays(ds):
    jamal = next(d["_id"] for d in ds.doctors if d["name"] == "Dr. Jamal Ahmed")
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules if r["doctor_id"] == jamal]
    branch = {b["_id"]: b["name"] for b in ds.branches}
    fri = TODAY + timedelta(days=(4 - TODAY.weekday()) % 7)
    seen = []
    for w in range(6):
        d = fri + timedelta(weeks=w)
        s = generate_slots(d, [r for r in rules if r.weekday == 4], [], [], datetime(2020, 1, 1, tzinfo=timezone.utc), TZ)
        assert len({x.branch_id for x in s}) == 1
        seen.append(branch[__import__("bson").ObjectId(s[0].branch_id)])
    assert seen == ["Gulistan-e-Johar", "North Nazimabad"] * 3
