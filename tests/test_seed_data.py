"""The seed dataset is built in memory, so it can be validated without MongoDB."""
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from bson import ObjectId

import seed
from app.models import Leave, ScheduleRule
from app.models.appointment import TREATMENTS
from app.services.availability import generate_slots, rule_applies

TZ = ZoneInfo("Asia/Karachi")
NOW = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)   # Tuesday 11:00 in Karachi
TODAY = date(2026, 12, 8)
LONG_AGO = datetime(2000, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def ds():
    return seed.build_dataset(TODAY, NOW, TZ)


def local_date(a):
    return a["start_datetime"].astimezone(TZ).date()


def future(ds):
    return [a for a in ds.appointments if a["start_datetime"] > NOW]


def past(ds):
    return [a for a in ds.appointments if a["start_datetime"] <= NOW]


def doctor_name(ds):
    return {d["_id"]: d["name"] for d in ds.doctors}


def test_counts(ds):
    assert len(ds.branches) == 4 and len(ds.doctors) == 12 and len(ds.patients) == 60
    assert len(ds.leaves) == 5
    assert 240 <= len(ds.appointments) <= 260
    assert 80 <= len(future(ds)) <= 95
    today = [a for a in ds.appointments if local_date(a) == TODAY]
    assert 8 <= len(today) <= 12
    in_past_60 = [a for a in past(ds) if local_date(a) < TODAY]
    assert 140 <= len(in_past_60) <= 165
    assert all(local_date(a) >= TODAY - timedelta(days=60) for a in past(ds))
    assert all(local_date(a) <= TODAY + timedelta(days=14) for a in future(ds))


def test_branch_contacts_are_fictional(ds):
    for b in ds.branches:
        assert re.fullmatch(r"\+92 21 0000 01\d\d", b["phone"]), b["phone"]
        assert not re.search(r"\b(plot|shop|suite|house|flat)\b|\d{2,}", b["address"], re.I), b["address"]


def test_patients_are_unique_fake_and_normalised(ds):
    phones = [p["phone"] for p in ds.patients]
    assert len(set(phones)) == 60 and len({p["name"] for p in ds.patients}) == 60
    assert all(re.fullmatch(r"\+923\d\d0000\d{3}", ph) for ph in phones), phones[:3]
    assert 6 <= sum(1 for p in ds.patients if p["notes"]) <= 12


def test_doctors_cover_all_specialties(ds):
    specs = " ".join(d["specialty"] for d in ds.doctors)
    for s in ("General", "Orthodontics", "Endodontics", "Pediatric", "Oral", "Cosmetic", "Periodontics", "Prosthodontics"):
        assert s in specs


def test_every_doctor_has_rules(ds):
    assert {r["doctor_id"] for r in ds.rules} == {d["_id"] for d in ds.doctors}


def test_schedule_variety(ds):
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules]
    by_doc: dict[str, list[ScheduleRule]] = {}
    for r in rules:
        by_doc.setdefault(r.doctor_id, []).append(r)
    assert sum(1 for rs in by_doc.values() if len({r.branch_id for r in rs}) >= 2) >= 6   # several doctors at two branches
    assert not any(r.weekday == 6 for r in rules)                                         # Sunday is closed
    assert sum(1 for rs in by_doc.values()
               if any(r.recurrence == "alternate" for r in rs)) == 4                      # Jamal + three others
    differs = 0
    for rs in by_doc.values():
        fri = {(r.start_time, r.end_time) for r in rs if r.weekday == 4}
        other = {(r.start_time, r.end_time) for r in rs if r.weekday != 4 and r.recurrence == "weekly"}
        if fri and other and not fri & other:
            differs += 1
    assert differs >= 4                                                                   # Friday hours differ
    assert any(all(r.start_time >= "13:00" for r in rs) for rs in by_doc.values())        # evening-only doctor
    assert any(all(r.end_time <= "13:00" for r in rs if r.weekday != 4) for rs in by_doc.values())  # morning-only


def test_no_doctor_in_two_branches_at_once(ds):
    """No doctor has two applicable rules whose time windows overlap on any day."""
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules]
    for i in range(-60, 57):
        d = TODAY + timedelta(days=i)
        per_doc: dict[str, list[ScheduleRule]] = {}
        for r in rules:
            if rule_applies(r, d):
                per_doc.setdefault(r.doctor_id, []).append(r)
        for rs in per_doc.values():
            for x, a in enumerate(rs):
                for b in rs[x + 1:]:
                    assert a.end_time <= b.start_time or b.end_time <= a.start_time, (d, a, b)


def test_no_duplicate_doctor_slots(ds):
    keys = [(a["doctor_id"], a["start_datetime"]) for a in ds.appointments]
    assert len(keys) == len(set(keys))            # not even cancelled ones collide


def test_every_appointment_is_a_real_slot(ds):
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules]
    by_wd = {wd: [r for r in rules if r.weekday == wd] for wd in range(7)}
    cache: dict[date, set] = {}
    for a in ds.appointments:
        d = local_date(a)
        if d not in cache:
            cache[d] = {(s.doctor_id, s.branch_id, s.start, s.end)
                        for s in generate_slots(d, by_wd[d.weekday()], [], [], LONG_AGO, TZ)}
        assert (str(a["doctor_id"]), str(a["branch_id"]), a["start_datetime"], a["end_datetime"]) in cache[d], a


def test_no_patient_is_in_two_places_at_once(ds):
    by_patient: dict = {}
    for a in ds.appointments:
        if a["status"] != "cancelled":
            by_patient.setdefault(a["patient_id"], []).append((a["start_datetime"], a["end_datetime"]))
    for ivs in by_patient.values():
        ivs.sort()
        for (s1, e1), (s2, e2) in zip(ivs, ivs[1:]):
            assert e1 <= s2


def test_status_mix(ds):
    p = [a for a in past(ds) if local_date(a) < TODAY]
    c = Counter(a["status"] for a in p)
    assert set(c) == {"completed", "no_show", "cancelled"}
    assert c["completed"] / len(p) > 0.7
    assert not any(a["status"] in ("completed", "no_show") for a in future(ds))
    fc = Counter(a["status"] for a in future(ds))
    assert fc["confirmed"] > fc["pending"] > 0 and 0 < fc["cancelled"] <= 12
    today = Counter(a["status"] for a in ds.appointments if local_date(a) == TODAY)
    assert today["completed"] >= 1 and today["confirmed"] + today["pending"] >= 1


def test_weekday_pattern_busier_mon_tue_sat_lighter_fri(ds):
    wd = Counter(local_date(a).weekday() for a in past(ds) if local_date(a) < TODAY)
    assert wd[4] < (wd[0] + wd[1] + wd[5]) / 3 * 0.6
    assert wd[6] == 0


def test_sources_and_treatments(ds):
    src = Counter(a["source"] for a in ds.appointments)
    assert src.most_common(1)[0][0] == "whatsapp" and len(src) == 4
    tr = {a["treatment"] for a in ds.appointments}
    assert len(tr) >= 10 and tr <= set(TREATMENTS)
    spec = {d["_id"]: d["specialty"] for d in ds.doctors}
    for a in ds.appointments:   # treatments fit the specialty
        if a["treatment"] == "Root canal treatment":
            assert spec[a["doctor_id"]] == "Endodontics"
        if a["treatment"] == "Braces adjustment":
            assert spec[a["doctor_id"]] == "Orthodontics"
        if a["treatment"] == "Pediatric checkup":
            assert spec[a["doctor_id"]] == "Pediatric Dentistry"


def test_about_a_fifth_of_appointments_have_notes(ds):
    share = sum(1 for a in ds.appointments if a["notes"]) / len(ds.appointments)
    assert 0.14 <= share <= 0.27


def test_leaves_past_current_upcoming_and_two_flag_bookings(ds):
    leaves = [Leave.from_mongo(x) for x in ds.leaves]
    assert all(lv.reason for lv in leaves)
    assert sum(1 for lv in leaves if lv.end_date < TODAY) == 1
    assert sum(1 for lv in leaves if lv.start_date <= TODAY <= lv.end_date) == 1
    upcoming = [lv for lv in leaves if lv.start_date > TODAY]
    assert len(upcoming) == 3

    def live_inside(lv):   # what the app's "needs attention" flag counts
        return [a for a in future(ds)
                if str(a["doctor_id"]) == lv.doctor_id and a["status"] in ("pending", "confirmed")
                and lv.start_date <= local_date(a) <= lv.end_date]

    flagged = [lv for lv in upcoming if live_inside(lv)]
    assert len(flagged) == 2 and all(len(live_inside(lv)) >= 2 for lv in flagged)
    # The other leaves block booking, so nothing sits inside them.
    for lv in leaves:
        if lv not in flagged:
            assert not [a for a in ds.appointments if str(a["doctor_id"]) == lv.doctor_id
                        and lv.start_date <= local_date(a) <= lv.end_date], lv


def _rotation_branches(ds, doctor_id, weekday, weeks):
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules if str(r["doctor_id"]) == doctor_id and r["weekday"] == weekday]
    start = TODAY - timedelta(days=60)
    first = start + timedelta(days=(weekday - start.weekday()) % 7)
    out = []
    for w in range(weeks):
        d = first + timedelta(weeks=w)
        s = generate_slots(d, rules, [], [], LONG_AGO, TZ)
        assert len({x.branch_id for x in s}) == 1, d
        out.append(s[0].branch_id)
    return out


def test_jamal_alternates_branch_on_upcoming_fridays(ds):
    jamal = next(d["_id"] for d in ds.doctors if d["name"] == "Dr. Jamal Ahmed")
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules if r["doctor_id"] == jamal]
    branch = {b["_id"]: b["name"] for b in ds.branches}
    fri = TODAY + timedelta(days=(4 - TODAY.weekday()) % 7)
    seen = []
    for w in range(8):
        d = fri + timedelta(weeks=w)
        s = generate_slots(d, [r for r in rules if r.weekday == 4], [], [], LONG_AGO, TZ)
        assert len({x.branch_id for x in s}) == 1
        seen.append(branch[ObjectId(s[0].branch_id)])
    assert seen == ["Gulistan-e-Johar", "North Nazimabad"] * 4


def test_jamal_is_unchanged(ds):
    jamal = next(d["_id"] for d in ds.doctors if d["name"] == "Dr. Jamal Ahmed")
    rows = sorted((r["weekday"], r["recurrence"], r["start_time"], r["end_time"], r["slot_minutes"])
                  for r in ds.rules if r["doctor_id"] == jamal)
    assert rows == [(0, "weekly", "15:00", "19:00", 30), (2, "weekly", "15:00", "19:00", 30),
                    (4, "alternate", "10:00", "14:00", 30), (4, "alternate", "10:00", "14:00", 30)]
    anchors = sorted(r["anchor_date"] for r in ds.rules if r["doctor_id"] == jamal and r["recurrence"] == "alternate")
    assert anchors[0] == (TODAY + timedelta(days=(4 - TODAY.weekday()) % 7) - timedelta(weeks=4)).isoformat()
    assert date.fromisoformat(anchors[1]) - date.fromisoformat(anchors[0]) == timedelta(weeks=1)


@pytest.mark.parametrize("doctor,weekday,first,second", [
    ("Dr. Kashif Mehmood", 5, "DHA Phase 5", "Clifton"),
    ("Dr. Mariam Zaidi", 3, "North Nazimabad", "Gulistan-e-Johar"),
    ("Dr. Rashid Chaudhry", 4, "DHA Phase 5", "Clifton"),
])
def test_other_rotations_alternate_across_the_whole_window(ds, doctor, weekday, first, second):
    did = next(d["_id"] for d in ds.doctors if d["name"] == doctor)
    names = {str(b["_id"]): b["name"] for b in ds.branches}
    got = [names[b] for b in _rotation_branches(ds, str(did), weekday, 17)]   # ~60 days back to ~8 weeks ahead
    assert all(got[i] != got[i + 1] for i in range(len(got) - 1))
    assert {first, second} == set(got)
    # The first-named branch is the next upcoming one (the rotation is already running).
    nxt = TODAY + timedelta(days=(weekday - TODAY.weekday()) % 7)
    rules = [ScheduleRule.from_mongo(r) for r in ds.rules if str(r["doctor_id"]) == str(did) and r["weekday"] == weekday]
    slots = generate_slots(nxt, rules, [], [], LONG_AGO, TZ)
    assert names[slots[0].branch_id] == first


def test_build_is_deterministic():
    a = seed.build_dataset(TODAY, NOW, TZ)
    b = seed.build_dataset(TODAY, NOW, TZ)
    assert a.appointments == b.appointments and a.patients == b.patients and a.leaves == b.leaves
    assert a.doctors == b.doctors and a.rules == b.rules and a.branches == b.branches


def test_dates_follow_today():
    later = seed.build_dataset(TODAY + timedelta(days=30), NOW + timedelta(days=30), TZ)
    assert min(a["start_datetime"] for a in later.appointments) > NOW - timedelta(days=61) + timedelta(days=30) - timedelta(days=1)


# ---- Running the seed itself (re-runnable, against an in-memory MongoDB) --------------------------------

@pytest.fixture
def mock_db():
    from mongomock_motor import AsyncMongoMockClient
    return AsyncMongoMockClient(tz_aware=True)["seedtest"]


async def _counts(db):
    return {c: await db[c].count_documents({}) for c in seed.COLLECTIONS}


async def test_seed_runs_and_is_a_noop_when_data_exists(mock_db):
    await seed.run(False, db=mock_db)
    first = await _counts(mock_db)
    assert first["doctors"] == 12 and first["patients"] == 60 and first["leaves"] == 5 and first["appointments"] >= 200
    await seed.run(False, db=mock_db)          # second plain run changes nothing
    assert await _counts(mock_db) == first


async def test_reset_reseeds_and_clear_empties(mock_db):
    await seed.run(False, db=mock_db)
    first = await _counts(mock_db)
    await seed.run(True, db=mock_db)
    assert await _counts(mock_db) == first     # same demo after a reset
    await seed.run(False, clear=True, db=mock_db)
    assert all(v == 0 for v in (await _counts(mock_db)).values())
    info = await mock_db.appointments.index_information()
    assert info["uniq_doctor_start_active"]["unique"]  # real data keeps the double-booking guard
    await seed.run(False, db=mock_db)          # and a clear clinic can be seeded again
    assert (await _counts(mock_db))["doctors"] == 12


async def test_seeded_rows_load_through_the_app_models(mock_db):
    from app.models import Appointment, Branch, Doctor, Patient
    await seed.run(False, db=mock_db)
    for model, coll in ((Branch, "branches"), (Doctor, "doctors"), (Patient, "patients"), (Appointment, "appointments")):
        async for doc in mock_db[coll].find({}):
            model.from_mongo(doc)
