"""Seed realistic Karachi dental-clinic demo data.

    python seed.py            # seed only if the database is empty
    python seed.py --reset    # drop all clinic collections, then seed
    python seed.py --clear    # drop all clinic collections and stop (empty clinic, ready for real data)

The dataset is built in memory by `build_dataset()` (pure, unit-tested) and then
inserted through the same Pydantic models the app uses, so demo rows are
indistinguishable from real ones. Dates are relative to today, so "the coming two
weeks" is always fresh.
"""
from __future__ import annotations

import argparse
import asyncio
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bson import ObjectId

from app.models import Appointment, Branch, Doctor, Leave, Patient, ScheduleRule

UTC = timezone.utc
COLLECTIONS = ["appointments", "leaves", "schedule_rules", "patients", "doctors", "branches"]

BRANCHES = [
    ("North Nazimabad", "Shop 4, Hyderi Market, Block B, North Nazimabad", "+92 21 3672 0101"),
    ("Gulistan-e-Johar", "Plot 12, Block 15, University Road, Gulistan-e-Johar", "+92 21 3402 0102"),
    ("DHA Phase 5", "12-C, Khayaban-e-Shahbaz, Phase 5, DHA", "+92 21 3587 0103"),
    ("Clifton", "Suite 3, Boat Basin, Block 5, Clifton", "+92 21 3530 0104"),
]

# name, specialty, default slot minutes
DOCTORS = [
    ("Dr. Ayesha Siddiqui", "General Dentistry", 30),
    ("Dr. Jamal Ahmed", "Orthodontics", 30),
    ("Dr. Farah Khan", "Pediatric Dentistry", 20),
    ("Dr. Imran Qureshi", "Endodontics", 45),
    ("Dr. Sana Malik", "Cosmetic Dentistry", 30),
    ("Dr. Bilal Hussain", "Oral & Maxillofacial Surgery", 30),
    ("Dr. Nadia Rehman", "Periodontics", 30),
    ("Dr. Hassan Raza", "Prosthodontics & Implants", 30),
]

# Weekly rules: (doctor, branch, weekdays(Mon=0), start, end). Hand-checked so no
# doctor is at two branches at once; Dr. Jamal's Friday rotation is added separately.
WEEKLY = [
    ("Dr. Ayesha Siddiqui", "North Nazimabad", [0, 1, 2, 3, 5], "09:00", "14:00"),
    ("Dr. Jamal Ahmed", "North Nazimabad", [0], "15:00", "19:00"),
    ("Dr. Jamal Ahmed", "Gulistan-e-Johar", [2], "15:00", "19:00"),
    ("Dr. Farah Khan", "Gulistan-e-Johar", [0, 1, 3, 5], "10:00", "15:00"),
    ("Dr. Farah Khan", "DHA Phase 5", [2], "10:00", "15:00"),
    ("Dr. Imran Qureshi", "DHA Phase 5", [0, 2, 4], "11:00", "17:00"),
    ("Dr. Imran Qureshi", "Clifton", [1, 3], "11:00", "17:00"),
    ("Dr. Sana Malik", "Clifton", [0, 1, 2, 3, 4], "14:00", "19:00"),
    ("Dr. Bilal Hussain", "Gulistan-e-Johar", [1, 3], "16:00", "20:00"),
    ("Dr. Bilal Hussain", "North Nazimabad", [5], "10:00", "14:00"),
    ("Dr. Nadia Rehman", "DHA Phase 5", [1, 3, 5], "09:00", "13:00"),
    ("Dr. Hassan Raza", "Clifton", [0, 2, 5], "10:00", "16:00"),
]

TREATMENTS = [
    "Routine checkup", "Scaling and polishing", "Root canal treatment", "Tooth extraction",
    "Braces adjustment", "Teeth whitening", "Dental filling", "Crown fitting",
    "Pediatric checkup", "Implant consultation", "Gum treatment", "Wisdom tooth review",
]

PATIENTS = [
    ("Ali Raza", "0300 1110001"), ("Fatima Noor", "0321 1110002"), ("Usman Tariq", "0333 1110003"),
    ("Hira Baig", "0345 1110004"), ("Zain Abbas", "0301 1110005"), ("Maryam Saleem", "0322 1110006"),
    ("Hamza Sheikh", "0334 1110007"), ("Sadia Anwar", "0346 1110008"), ("Owais Qadir", "0302 1110009"),
    ("Rabia Farooq", "0323 1110010"), ("Danish Memon", "0335 1110011"), ("Iqra Javed", "0347 1110012"),
    ("Kamran Lodhi", "0303 1110013"), ("Mehwish Aslam", "0324 1110014"), ("Talha Siddiqui", "0336 1110015"),
]


@dataclass
class Dataset:
    branches: list[dict] = field(default_factory=list)
    doctors: list[dict] = field(default_factory=list)
    rules: list[dict] = field(default_factory=list)
    leaves: list[dict] = field(default_factory=list)
    patients: list[dict] = field(default_factory=list)
    appointments: list[dict] = field(default_factory=list)


def next_weekday(d: date, weekday: int) -> date:
    return d + timedelta(days=(weekday - d.weekday()) % 7)


def build_dataset(today: date, now: datetime, tz: ZoneInfo, seed: int = 7) -> Dataset:
    # Imported here so `seed.py --help` works without app settings configured.
    from app.services.availability import Booked, generate_slots

    rng = random.Random(seed)
    ds = Dataset()

    branch_ids: dict[str, str] = {}
    for name, addr, phone in BRANCHES:
        b = Branch(id=str(ObjectId()), name=name, address=addr, phone=phone)
        branch_ids[name] = b.id  # type: ignore[assignment]
        ds.branches.append(b.to_mongo())

    doctor_ids: dict[str, str] = {}
    for name, spec, slot in DOCTORS:
        d = Doctor(id=str(ObjectId()), name=name, specialty=spec, default_slot_minutes=slot)
        doctor_ids[name] = d.id  # type: ignore[assignment]
        ds.doctors.append(d.to_mongo())
    slot_len = {name: slot for name, _, slot in DOCTORS}

    rules: list[ScheduleRule] = []
    for doc, br, weekdays, start, end in WEEKLY:
        for wd in weekdays:
            rules.append(ScheduleRule(
                doctor_id=doctor_ids[doc], branch_id=branch_ids[br], weekday=wd,
                start_time=start, end_time=end, slot_minutes=slot_len[doc]))

    # Dr. Jamal's rotating Fridays. Anchors sit 4 weeks back so the rotation is
    # already "running"; the next upcoming Friday is Gulistan-e-Johar, then North.
    base = next_weekday(today, 4) - timedelta(weeks=4)
    for br, anchor in (("Gulistan-e-Johar", base), ("North Nazimabad", base + timedelta(weeks=1))):
        rules.append(ScheduleRule(
            doctor_id=doctor_ids["Dr. Jamal Ahmed"], branch_id=branch_ids[br], weekday=4,
            start_time="10:00", end_time="14:00", slot_minutes=30,
            recurrence="alternate", anchor_date=anchor))
    ds.rules = [r.to_mongo() for r in rules]

    leaves = [
        Leave(doctor_id=doctor_ids["Dr. Nadia Rehman"], start_date=today + timedelta(days=3),
              end_date=today + timedelta(days=5), reason="Dental conference, Lahore"),
        Leave(doctor_id=doctor_ids["Dr. Imran Qureshi"], start_date=today + timedelta(days=9),
              end_date=today + timedelta(days=10), reason="Personal leave"),
    ]
    ds.leaves = [lv.to_mongo() for lv in leaves]

    patient_ids = []
    for name, phone in PATIENTS:
        p = Patient(id=str(ObjectId()), name=name, phone=phone)
        patient_ids.append(p.id)
        ds.patients.append(p.to_mongo())

    # ~40 appointments over the next 14 days, drawn from the engine's own free
    # slots (so they are valid by construction) and removed from availability as
    # we go (so there are no double bookings).
    booked: list[Booked] = []
    rules_by_wd = {wd: [r for r in rules if r.weekday == wd] for wd in range(7)}
    pool = []
    for i in range(0, 14):
        d = today + timedelta(days=i)
        for s in generate_slots(d, rules_by_wd[d.weekday()], leaves, [], now, tz):
            pool.append(s)
    rng.shuffle(pool)

    statuses = ["confirmed"] * 5 + ["pending"] * 3 + ["cancelled"] * 2 + ["completed", "no_show"]
    sources = ["dashboard", "whatsapp", "whatsapp", "phone", "website"]
    for s in pool:
        if len(ds.appointments) >= 40:
            break
        if any(b.doctor_id == s.doctor_id and s.start < b.end and s.end > b.start for b in booked):
            continue
        status = rng.choice(statuses)
        # completed / no_show only make sense for slots that are already over; future
        # slots can't have them, so degrade to confirmed (the past block below covers those).
        if status in ("completed", "no_show"):
            status = "confirmed"
        a = Appointment(
            patient_id=rng.choice(patient_ids), doctor_id=s.doctor_id, branch_id=s.branch_id,
            treatment=rng.choice(TREATMENTS), start_datetime=s.start, end_datetime=s.end,
            status=status, source=rng.choice(sources),
            created_at=now, updated_at=now)
        if status != "cancelled":
            booked.append(Booked(s.doctor_id, s.start, s.end))
        ds.appointments.append(a.to_mongo())

    # Past 7 days (and earlier today): completed / no_show / cancelled history so stats and badges look lived-in.
    # Inserted directly (no availability check needed), but times still come from real rules.
    long_ago = datetime(2000, 1, 1, tzinfo=UTC)
    past_pool = []
    for i in range(0, 8):  # i=0: today's slots that are already over, so "today" is never empty
        d = today - timedelta(days=i)
        past_pool += [s for s in generate_slots(d, rules_by_wd[d.weekday()], leaves, [], long_ago, tz) if s.start <= now]
    rng.shuffle(past_pool)
    past_statuses = ["completed"] * 9 + ["no_show"] * 3 + ["cancelled"] * 2
    rng.shuffle(past_statuses)
    past_booked: list[Booked] = []
    for s in past_pool:
        if not past_statuses:
            break
        if any(b.doctor_id == s.doctor_id and s.start < b.end and s.end > b.start for b in past_booked):
            continue
        status = past_statuses.pop()
        created = s.start - timedelta(days=rng.randint(1, 5), hours=rng.randint(0, 6))
        a = Appointment(
            patient_id=rng.choice(patient_ids), doctor_id=s.doctor_id, branch_id=s.branch_id,
            treatment=rng.choice(TREATMENTS), start_datetime=s.start, end_datetime=s.end,
            status=status, source=rng.choice(sources), created_at=created,
            updated_at=s.start + timedelta(hours=1) if status != "cancelled" else created + timedelta(hours=3))
        if status != "cancelled":
            past_booked.append(Booked(s.doctor_id, s.start, s.end))
        ds.appointments.append(a.to_mongo())
    ds.appointments.sort(key=lambda a: a["start_datetime"])
    return ds


async def run(reset: bool, clear: bool = False) -> None:
    from app.config import get_settings
    from app.db import get_db, init_indexes, close_client

    settings = get_settings()
    db = get_db()
    if reset or clear:
        for c in COLLECTIONS:
            await db[c].drop()
        print(f"Dropped collections in '{settings.DB_NAME}'.")
    if clear:
        await init_indexes(db)  # keep the double-booking index in place for real data
        close_client()
        return
    if reset:
        pass
    elif await db.branches.count_documents({}) or await db.doctors.count_documents({}):
        print("Database already has data. Nothing seeded. Use --reset to wipe and re-seed.")
        close_client()
        return

    await init_indexes(db)
    tz = settings.tz
    now = datetime.now(UTC)
    ds = build_dataset(now.astimezone(tz).date(), now, tz)
    await db.branches.insert_many(ds.branches)
    await db.doctors.insert_many(ds.doctors)
    await db.schedule_rules.insert_many(ds.rules)
    await db.leaves.insert_many(ds.leaves)
    await db.patients.insert_many(ds.patients)
    await db.appointments.insert_many(ds.appointments)
    print(f"Seeded {len(ds.branches)} branches, {len(ds.doctors)} doctors, {len(ds.rules)} schedule rules, "
          f"{len(ds.leaves)} leaves, {len(ds.patients)} patients, {len(ds.appointments)} appointments.")
    close_client()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Seed demo data")
    ap.add_argument("--reset", action="store_true", help="drop all clinic collections, then seed")
    ap.add_argument("--clear", action="store_true", help="drop all clinic collections and do not seed")
    args = ap.parse_args()
    asyncio.run(run(args.reset, args.clear))
