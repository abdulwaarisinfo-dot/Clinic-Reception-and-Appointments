"""Pure-logic tests for the availability engine (no database needed)."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.models import Leave, ScheduleRule
from app.services.availability import Booked, generate_slots, rule_applies

TZ = ZoneInfo("Asia/Karachi")
UTC = timezone.utc
JAMAL, OTHER = "doc_jamal", "doc_other"
NORTH, JOHAR, DHA = "br_north", "br_johar", "br_dha"
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)  # "now" far in the past: nothing is filtered as past


def rule(doctor=JAMAL, branch=NORTH, weekday=4, start="10:00", end="12:00", slot=30, **kw):
    return ScheduleRule(doctor_id=doctor, branch_id=branch, weekday=weekday,
                        start_time=start, end_time=end, slot_minutes=slot, **kw)


def jamal_rules():
    """Dr. Jamal: Fridays alternate between Gulistan-e-Johar and North Nazimabad.

    2026-12-11 is a Friday. Johar is anchored there, North one week later.
    """
    return [
        rule(branch=JOHAR, recurrence="alternate", anchor_date=date(2026, 12, 11)),
        rule(branch=NORTH, recurrence="alternate", anchor_date=date(2026, 12, 18)),
    ]


# --- The key demo scenario ---------------------------------------------------

# Hardcoded on purpose (not derived from the formula under test).
EXPECTED_FRIDAYS = [
    (date(2026, 12, 11), JOHAR),
    (date(2026, 12, 18), NORTH),
    (date(2026, 12, 25), JOHAR),
    (date(2027, 1, 1), NORTH),
    (date(2027, 1, 8), JOHAR),
    (date(2027, 1, 15), NORTH),
    (date(2027, 1, 22), JOHAR),
    (date(2027, 1, 29), NORTH),
]


def test_expected_dates_really_are_consecutive_fridays():
    assert all(d.weekday() == 4 for d, _ in EXPECTED_FRIDAYS)
    assert all((b[0] - a[0]).days == 7 for a, b in zip(EXPECTED_FRIDAYS, EXPECTED_FRIDAYS[1:]))


@pytest.mark.parametrize("friday,branch", EXPECTED_FRIDAYS)
def test_jamal_rotation_gives_correct_branch_each_friday(friday, branch):
    slots = generate_slots(friday, jamal_rules(), [], [], LONG_AGO, TZ)
    assert len(slots) == 4  # 10:00-12:00 in 30-min slots
    assert {s.doctor_id for s in slots} == {JAMAL}
    assert {s.branch_id for s in slots} == {branch}  # exactly one branch, the right one


def test_jamal_never_sits_in_two_branches_on_one_day():
    for friday, _ in EXPECTED_FRIDAYS:
        slots = generate_slots(friday, jamal_rules(), [], [], LONG_AGO, TZ)
        assert len({s.branch_id for s in slots}) == 1


def test_jamal_has_no_friday_slots_on_other_weekdays():
    for offset in (1, 2, 3, 4, 5, 6):  # Sat..Thu after the first Friday
        d = date(2026, 12, 11) + timedelta(days=offset)
        assert generate_slots(d, jamal_rules(), [], [], LONG_AGO, TZ) == []


def test_alternate_rule_not_active_before_its_anchor():
    r = rule(branch=JOHAR, recurrence="alternate", anchor_date=date(2026, 12, 11))
    assert not rule_applies(r, date(2026, 12, 4))   # week -1
    assert not rule_applies(r, date(2026, 11, 27))  # week -2 (would be even if mirrored)
    assert rule_applies(r, date(2026, 12, 11))
    assert not rule_applies(r, date(2026, 12, 18))
    assert rule_applies(r, date(2026, 12, 25))


# --- Rule validation ---------------------------------------------------------

def test_alternate_requires_anchor():
    with pytest.raises(ValidationError):
        rule(recurrence="alternate")


def test_anchor_must_match_weekday():
    with pytest.raises(ValidationError):
        rule(recurrence="alternate", anchor_date=date(2026, 12, 12))  # a Saturday


def test_end_must_be_after_start():
    with pytest.raises(ValidationError):
        rule(start="12:00", end="10:00")


# --- Weekly rules, validity window ------------------------------------------

def test_weekly_rule_applies_every_matching_weekday():
    r = rule(recurrence="weekly")
    assert all(rule_applies(r, date(2026, 12, 11) + timedelta(weeks=i)) for i in range(6))


def test_valid_from_and_valid_to_are_inclusive():
    r = rule(valid_from=date(2026, 12, 18), valid_to=date(2026, 12, 25))
    assert not rule_applies(r, date(2026, 12, 11))
    assert rule_applies(r, date(2026, 12, 18))
    assert rule_applies(r, date(2026, 12, 25))
    assert not rule_applies(r, date(2027, 1, 1))


def test_inactive_rule_generates_nothing():
    assert generate_slots(date(2026, 12, 11), [rule(active=False)], [], [], LONG_AGO, TZ) == []


# --- Slot generation ---------------------------------------------------------

def test_slots_returned_as_utc_with_karachi_offset():
    slots = generate_slots(date(2026, 12, 11), [rule()], [], [], LONG_AGO, TZ)
    assert slots[0].start == datetime(2026, 12, 11, 5, 0, tzinfo=UTC)  # 10:00 PKT = 05:00 UTC
    assert slots[0].end == datetime(2026, 12, 11, 5, 30, tzinfo=UTC)
    assert slots[0].start.tzinfo == UTC


def test_slot_must_fit_inside_window():
    # 10:00-11:10 with 30-min slots -> only 10:00 and 10:30 fit.
    slots = generate_slots(date(2026, 12, 11), [rule(end="11:10")], [], [], LONG_AGO, TZ)
    assert len(slots) == 2


# --- Leave -------------------------------------------------------------------

def test_leave_blocks_all_slots_in_range_inclusive():
    leave = Leave(doctor_id=JAMAL, start_date=date(2026, 12, 11), end_date=date(2026, 12, 18))
    r = [rule(branch=NORTH)]
    assert generate_slots(date(2026, 12, 11), r, [leave], [], LONG_AGO, TZ) == []
    assert generate_slots(date(2026, 12, 18), r, [leave], [], LONG_AGO, TZ) == []
    assert len(generate_slots(date(2026, 12, 25), r, [leave], [], LONG_AGO, TZ)) == 4


def test_leave_only_affects_that_doctor():
    leave = Leave(doctor_id=JAMAL, start_date=date(2026, 12, 11), end_date=date(2026, 12, 11))
    rules = [rule(doctor=JAMAL), rule(doctor=OTHER, branch=DHA)]
    slots = generate_slots(date(2026, 12, 11), rules, [leave], [], LONG_AGO, TZ)
    assert {s.doctor_id for s in slots} == {OTHER}


# --- Booked / past -----------------------------------------------------------

def test_booked_slot_removed_but_others_remain():
    start = datetime(2026, 12, 11, 5, 30, tzinfo=UTC)  # 10:30 PKT
    booked = [Booked(JAMAL, start, start + timedelta(minutes=30))]
    slots = generate_slots(date(2026, 12, 11), [rule()], [], booked, LONG_AGO, TZ)
    assert start not in {s.start for s in slots}
    assert len(slots) == 3


def test_booking_for_another_doctor_does_not_block():
    start = datetime(2026, 12, 11, 5, 30, tzinfo=UTC)
    booked = [Booked(OTHER, start, start + timedelta(minutes=30))]
    assert len(generate_slots(date(2026, 12, 11), [rule()], [], booked, LONG_AGO, TZ)) == 4


def test_overlapping_booking_with_different_length_blocks_slots():
    # A 60-min booking at 10:00 blocks both 10:00 and 10:30 slots.
    start = datetime(2026, 12, 11, 5, 0, tzinfo=UTC)
    booked = [Booked(JAMAL, start, start + timedelta(minutes=60))]
    slots = generate_slots(date(2026, 12, 11), [rule()], [], booked, LONG_AGO, TZ)
    assert [s.start.hour for s in slots] == [6, 6] and len(slots) == 2


def test_past_slots_removed():
    now = datetime(2026, 12, 11, 5, 45, tzinfo=UTC)  # 10:45 PKT
    slots = generate_slots(date(2026, 12, 11), [rule()], [], [], now, TZ)
    assert [s.start for s in slots] == [datetime(2026, 12, 11, 6, 0, tzinfo=UTC),
                                        datetime(2026, 12, 11, 6, 30, tzinfo=UTC)]


def test_slot_starting_exactly_now_is_excluded():
    now = datetime(2026, 12, 11, 5, 0, tzinfo=UTC)
    slots = generate_slots(date(2026, 12, 11), [rule()], [], [], now, TZ)
    assert datetime(2026, 12, 11, 5, 0, tzinfo=UTC) not in {s.start for s in slots}


def test_duplicate_rules_do_not_duplicate_slots():
    slots = generate_slots(date(2026, 12, 11), [rule(), rule()], [], [], LONG_AGO, TZ)
    assert len(slots) == 4


def test_output_sorted_across_doctors():
    rules = [rule(doctor=OTHER, branch=DHA, start="09:00", end="10:00"), rule()]
    slots = generate_slots(date(2026, 12, 11), rules, [], [], LONG_AGO, TZ)
    assert [s.start for s in slots] == sorted(s.start for s in slots)
