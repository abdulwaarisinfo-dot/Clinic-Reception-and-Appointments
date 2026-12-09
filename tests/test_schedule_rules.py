from datetime import date, timedelta

from app.models import Leave, ScheduleRule
from app.services.schedules import build_preview, rules_conflict

D, A, B = "d1", "north", "johar"


def r(branch=A, weekday=4, start="10:00", end="14:00", doctor=D, **kw):
    return ScheduleRule(doctor_id=doctor, branch_id=branch, weekday=weekday, start_time=start, end_time=end, **kw)


def alt(branch, anchor, **kw):
    return r(branch=branch, recurrence="alternate", anchor_date=anchor, **kw)


def test_jamal_two_alternate_rules_do_not_conflict():
    assert not rules_conflict(alt(B, date(2026, 12, 11)), alt(A, date(2026, 12, 18)))


def test_two_alternate_rules_on_same_parity_conflict():
    assert rules_conflict(alt(B, date(2026, 12, 11)), alt(A, date(2026, 12, 25)))


def test_weekly_conflicts_with_overlapping_alternate():
    assert rules_conflict(r(), alt(B, date(2026, 12, 11)))


def test_adjacent_windows_do_not_conflict():
    assert not rules_conflict(r(start="10:00", end="12:00"), r(branch=B, start="12:00", end="14:00"))


def test_different_weekday_or_doctor_or_inactive_no_conflict():
    assert not rules_conflict(r(weekday=3), r())
    assert not rules_conflict(r(doctor="other"), r())
    assert not rules_conflict(r(active=False), r())


def test_non_overlapping_validity_ranges_no_conflict():
    a = r(valid_to=date(2026, 12, 31))
    b = r(branch=B, valid_from=date(2027, 1, 1))
    assert not rules_conflict(a, b)


def test_preview_shows_rotation_and_leave():
    today = date(2026, 12, 8)  # Tuesday
    rules = [alt(B, date(2026, 12, 11)), alt(A, date(2026, 12, 18))]
    leave = Leave(doctor_id=D, start_date=date(2026, 12, 25), end_date=date(2026, 12, 25), reason="Conf")
    p = build_preview(rules, [leave], {A: "North Nazimabad", B: "Gulistan-e-Johar"}, today, weeks=4)
    assert len(p["weeks"]) == 4 and all(len(w) == 7 for w in p["weeks"])
    assert p["weeks"][0][0]["date"] == "2026-12-07"  # Monday of current week
    fridays = [w[4] for w in p["weeks"]]
    names = [f["sessions"][0]["branch_name"] for f in fridays]
    assert names == ["Gulistan-e-Johar", "North Nazimabad", "Gulistan-e-Johar", "North Nazimabad"]
    assert fridays[2]["on_leave"] is True
    # rotation list excludes the leave day and anything past
    assert [x["date"] for x in p["rotation"]] == ["2026-12-11", "2026-12-18", "2027-01-01"]
