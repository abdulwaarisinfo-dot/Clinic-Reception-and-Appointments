"""Seed realistic Karachi dental-clinic demo data.

    python seed.py            # seed only if the database is empty
    python seed.py --reset    # drop all clinic collections, then seed
    python seed.py --clear    # drop all clinic collections and stop (empty clinic, ready for real data)

The dataset is built in memory by `build_dataset()` (pure, unit-tested) and then
inserted through the same Pydantic models the app uses, so demo rows are
indistinguishable from real ones. Dates are relative to today, so "the coming two
weeks" is always fresh. A fixed random seed (and ids derived from it) means every
reset produces the same demo, shifted to the current date.

All names, phone numbers and addresses are fictional. Patient phones follow the
pattern 03XX-0000nnn and branch phones +92 21 0000 01nn: ranges that are not
assigned to real subscribers or businesses.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bson import ObjectId

from app.models import Appointment, Branch, Doctor, Leave, Patient, ScheduleRule

UTC = timezone.utc
COLLECTIONS = ["appointments", "leaves", "schedule_rules", "patients", "doctors", "branches"]

# How many appointments to generate (about 250 in total).
PAST_TARGET = 155      # the 60 days before today
TODAY_TARGET = 10      # today: some already done, some still to come
FUTURE_TARGET = 90     # the next 14 days
PAST_DAYS = 60
FUTURE_DAYS = 14

# Busier Mon, Tue and Sat, lighter Friday, closed Sunday (no Sunday rules exist).
WEEKDAY_WEIGHT = {0: 1.2, 1: 1.2, 2: 1.0, 3: 1.0, 4: 0.55, 5: 1.3, 6: 1.0}

# Area names only, no street numbers. Phones are in an unassigned range.
BRANCHES = [
    ("North Nazimabad", "Hyderi area, North Nazimabad", "+92 21 0000 0101"),
    ("Gulistan-e-Johar", "University Road area, Gulistan-e-Johar", "+92 21 0000 0102"),
    ("DHA Phase 5", "Khayaban-e-Shahbaz area, DHA Phase 5", "+92 21 0000 0103"),
    ("Clifton", "Boat Basin area, Clifton", "+92 21 0000 0104"),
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
    ("Dr. Kashif Mehmood", "General Dentistry", 30),
    ("Dr. Sumaira Ansari", "Pediatric Dentistry", 20),
    ("Dr. Rashid Chaudhry", "Endodontics", 45),
    ("Dr. Mariam Zaidi", "Orthodontics", 30),
]

# Weekly rules: (doctor, branch, weekdays(Mon=0), start, end). Sunday is closed. No doctor
# is at two branches at once (checked by tests). Dr. Jamal's rows are unchanged; his
# alternate Fridays are added below. Mix: morning-only, evening-only, two-branch doctors,
# and Friday hours that differ from the rest of the week.
WEEKLY = [
    # General dentistry (mornings, Friday evening)
    ("Dr. Ayesha Siddiqui", "North Nazimabad", [0, 1, 2, 3], "09:00", "14:00"),
    ("Dr. Ayesha Siddiqui", "North Nazimabad", [5], "09:00", "13:00"),
    ("Dr. Ayesha Siddiqui", "North Nazimabad", [4], "16:00", "19:00"),
    # Dr. Jamal Ahmed: unchanged
    ("Dr. Jamal Ahmed", "North Nazimabad", [0], "15:00", "19:00"),
    ("Dr. Jamal Ahmed", "Gulistan-e-Johar", [2], "15:00", "19:00"),
    # Pediatric (two branches)
    ("Dr. Farah Khan", "Gulistan-e-Johar", [0, 1, 3], "10:00", "15:00"),
    ("Dr. Farah Khan", "Gulistan-e-Johar", [5], "10:00", "14:00"),
    ("Dr. Farah Khan", "DHA Phase 5", [2], "10:00", "15:00"),
    ("Dr. Farah Khan", "DHA Phase 5", [4], "09:00", "12:00"),
    # Endodontics (two branches)
    ("Dr. Imran Qureshi", "DHA Phase 5", [0, 2], "11:00", "17:00"),
    ("Dr. Imran Qureshi", "Clifton", [1, 3], "11:00", "17:00"),
    ("Dr. Imran Qureshi", "DHA Phase 5", [4], "15:00", "19:00"),
    # Cosmetic (evening-only)
    ("Dr. Sana Malik", "Clifton", [0, 1, 2, 3], "14:00", "19:00"),
    ("Dr. Sana Malik", "Clifton", [4], "16:00", "20:00"),
    ("Dr. Sana Malik", "Clifton", [5], "15:00", "19:00"),
    # Oral surgery (evenings, Saturday morning, Friday morning)
    ("Dr. Bilal Hussain", "Gulistan-e-Johar", [1, 3], "16:00", "20:00"),
    ("Dr. Bilal Hussain", "North Nazimabad", [5], "10:00", "14:00"),
    ("Dr. Bilal Hussain", "North Nazimabad", [4], "09:00", "12:00"),
    # Periodontics (morning-only, two branches)
    ("Dr. Nadia Rehman", "DHA Phase 5", [1, 3, 5], "09:00", "13:00"),
    ("Dr. Nadia Rehman", "Clifton", [0, 2], "09:00", "13:00"),
    ("Dr. Nadia Rehman", "Clifton", [4], "09:00", "12:00"),
    # Prosthodontics (two branches)
    ("Dr. Hassan Raza", "Clifton", [0, 2, 5], "10:00", "16:00"),
    ("Dr. Hassan Raza", "DHA Phase 5", [1, 3], "12:00", "18:00"),
    ("Dr. Hassan Raza", "Clifton", [4], "16:00", "19:00"),
    # General dentistry (evening-only), plus alternate Saturdays below
    ("Dr. Kashif Mehmood", "DHA Phase 5", [0, 1, 3], "16:00", "20:00"),
    # Pediatric (morning-only, two branches)
    ("Dr. Sumaira Ansari", "North Nazimabad", [0, 2, 3], "09:00", "13:00"),
    ("Dr. Sumaira Ansari", "Clifton", [1, 5], "09:00", "13:00"),
    ("Dr. Sumaira Ansari", "North Nazimabad", [4], "09:00", "12:00"),
    # Endodontics, plus alternate Fridays below
    ("Dr. Rashid Chaudhry", "Gulistan-e-Johar", [0, 2], "10:00", "16:00"),
    ("Dr. Rashid Chaudhry", "North Nazimabad", [1, 3], "10:00", "16:00"),
    # Orthodontics, plus alternate Thursdays below
    ("Dr. Mariam Zaidi", "Gulistan-e-Johar", [1], "14:00", "19:00"),
    ("Dr. Mariam Zaidi", "Gulistan-e-Johar", [4], "15:00", "19:00"),
    ("Dr. Mariam Zaidi", "North Nazimabad", [5], "10:00", "14:00"),
]

# Alternate-week rotations besides Dr. Jamal: (doctor, weekday, start, end, first branch, second branch).
# The first branch runs on the next upcoming such weekday, the second the week after, and so on.
ROTATIONS = [
    ("Dr. Kashif Mehmood", 5, "10:00", "15:00", "DHA Phase 5", "Clifton"),
    ("Dr. Mariam Zaidi", 3, "14:00", "19:00", "North Nazimabad", "Gulistan-e-Johar"),
    ("Dr. Rashid Chaudhry", 4, "09:00", "13:00", "DHA Phase 5", "Clifton"),
]
ROTATION_ANCHOR_WEEKS_BACK = 10  # even, so the first branch is next, and the 60-day history is covered

# Each specialty's typical work. All names exist in app.models.appointment.TREATMENTS.
TREATMENTS_BY_SPECIALTY = {
    "General Dentistry": ["Routine checkup"] * 3 + ["Scaling and polishing"] * 3 + ["Dental filling"] * 3
                         + ["Tooth extraction", "Teeth whitening"],
    "Orthodontics": ["Braces adjustment"] * 6 + ["Routine checkup"],
    "Pediatric Dentistry": ["Pediatric checkup"] * 5 + ["Dental filling", "Scaling and polishing"],
    "Endodontics": ["Root canal treatment"] * 6 + ["Dental filling", "Crown fitting"],
    "Cosmetic Dentistry": ["Teeth whitening"] * 4 + ["Scaling and polishing", "Crown fitting", "Routine checkup"],
    "Oral & Maxillofacial Surgery": ["Tooth extraction"] * 4 + ["Wisdom tooth review"] * 3 + ["Implant consultation"],
    "Periodontics": ["Gum treatment"] * 4 + ["Scaling and polishing"] * 3,
    "Prosthodontics & Implants": ["Crown fitting"] * 3 + ["Implant consultation"] * 3 + ["Dental filling"],
}

APPT_NOTES = [
    "Prefers evening slot", "Please call before the visit", "Bringing previous X-rays",
    "Anxious patient, allow extra time", "Follow-up from last visit", "Parent will accompany",
    "Sensitivity on the lower left side", "Wants a cost estimate first", "Reminder sent on WhatsApp",
]
CANCEL_NOTES = ["Cancelled by patient by phone", "Patient travelling, will rebook", "Asked to reschedule next week"]
TREATMENT_NOTES = {
    "Root canal treatment": ["Second visit, temporary filling in place", "Pain reported on call"],
    "Braces adjustment": ["Monthly wire change", "Broken bracket reported"],
    "Teeth whitening": ["Wants shade comparison first"],
    "Implant consultation": ["Bring recent OPG if available"],
    "Tooth extraction": ["Wisdom tooth, lower right"],
}

SOURCES = ["whatsapp", "dashboard", "phone", "website"]
SOURCE_WEIGHTS = [40, 22, 22, 16]

# 60 fictional patients, mixed male and female. Phones are 03XX-0000nnn.
PATIENT_NAMES = [
    "Ali Raza", "Fatima Noor", "Usman Tariq", "Hira Baig", "Zain Abbas", "Maryam Saleem",
    "Hamza Sheikh", "Sadia Anwar", "Owais Qadir", "Rabia Farooq", "Danish Memon", "Iqra Javed",
    "Kamran Lodhi", "Mehwish Aslam", "Talha Siddiqui", "Anum Tariq", "Faisal Mehmood", "Nimra Shahid",
    "Arslan Butt", "Zainab Hussain", "Saad Hashmi", "Komal Rafiq", "Junaid Iqbal", "Areeba Siddiqui",
    "Waqas Ahmed", "Laiba Qureshi", "Shahzaib Khan", "Mahnoor Ali", "Adnan Baloch", "Sidra Parveen",
    "Rizwan Ansari", "Amna Kazmi", "Hassaan Javed", "Saima Bukhari", "Taimoor Malik", "Bushra Memon",
    "Yasir Chandio", "Hina Rauf", "Noman Rajput", "Noor ul Ain", "Fahad Qureshi", "Farzana Begum",
    "Bilal Ashraf", "Tooba Mansoor", "Asad Mirza", "Mehreen Saeed", "Haider Zaidi", "Kinza Ahmed",
    "Salman Dar", "Rida Fatima", "Ahsan Naqvi", "Samina Akhtar", "Moiz Lakhani", "Uzma Gul",
    "Shayan Hussain", "Palwasha Khan", "Umair Shaikh", "Shumaila Dawood", "Rehan Bhatti", "Aleena Chaudhry",
]
PHONE_PREFIXES = ["00", "01", "02", "03", "21", "22", "23", "33", "34", "35", "45", "46"]
# Plain notes for a handful of patients (index into PATIENT_NAMES).
PATIENT_NOTES = {
    2: "Prefers evening appointments",
    5: "Anxious patient, needs extra time",
    9: "Allergic to penicillin (patient-reported)",
    14: "Prefers WhatsApp for reminders",
    21: "Anxious patient, needs extra time",
    27: "Allergic to penicillin (patient-reported)",
    33: "Prefers evening appointments",
    41: "Brings retainer to every visit",
    50: "Prefers morning appointments",
    55: "Parent attends with this patient",
}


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


def _oid(kind: str, key: object) -> str:
    """Deterministic ObjectId string, so a reset recreates the same ids."""
    return str(ObjectId(hashlib.sha1(f"{kind}|{key}".encode()).digest()[:12]))


def _weighted_sample(rng: random.Random, items: list, weight, k: int) -> list:
    """k items without replacement, biased by weight(item) (Efraimidis-Spirakis)."""
    keyed = sorted(items, key=lambda it: rng.random() ** (1.0 / weight(it)), reverse=True)
    return keyed[:k]


def build_dataset(today: date, now: datetime, tz: ZoneInfo, seed: int = 7) -> Dataset:
    # Imported here so `seed.py --help` works without app settings configured.
    from app.services.availability import generate_slots

    rng = random.Random(seed)
    ds = Dataset()

    branch_ids: dict[str, str] = {}
    for name, addr, phone in BRANCHES:
        b = Branch(id=_oid("branch", name), name=name, address=addr, phone=phone)
        branch_ids[name] = b.id  # type: ignore[assignment]
        ds.branches.append(b.to_mongo())

    doctor_ids: dict[str, str] = {}
    specialty: dict[str, str] = {}
    slot_len: dict[str, int] = {}
    for name, spec, slot in DOCTORS:
        d = Doctor(id=_oid("doctor", name), name=name, specialty=spec, default_slot_minutes=slot)
        doctor_ids[name] = d.id  # type: ignore[assignment]
        specialty[d.id] = spec  # type: ignore[index]
        slot_len[name] = slot
        ds.doctors.append(d.to_mongo())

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

    # Other alternate-week rotations, anchored far enough back to cover the history.
    for doc, wd, start, end, first, second in ROTATIONS:
        anchor = next_weekday(today, wd) - timedelta(weeks=ROTATION_ANCHOR_WEEKS_BACK)
        for br, a in ((first, anchor), (second, anchor + timedelta(weeks=1))):
            rules.append(ScheduleRule(
                doctor_id=doctor_ids[doc], branch_id=branch_ids[br], weekday=wd,
                start_time=start, end_time=end, slot_minutes=slot_len[doc],
                recurrence="alternate", anchor_date=a))
    ds.rules = [r.to_mongo() for r in rules]

    # Leaves: one past, one current, three upcoming. Two upcoming leaves (the "attention"
    # ones) are added AFTER bookings exist in their range, like a real doctor announcing
    # leave late, so the app flags those bookings. The other three block booking normally.
    blocking = [
        Leave(doctor_id=doctor_ids["Dr. Hassan Raza"], start_date=today - timedelta(days=40),
              end_date=today - timedelta(days=38), reason="Medical leave"),
        Leave(doctor_id=doctor_ids["Dr. Sumaira Ansari"], start_date=today - timedelta(days=1),
              end_date=today + timedelta(days=1), reason="Medical leave"),
        Leave(doctor_id=doctor_ids["Dr. Kashif Mehmood"], start_date=today + timedelta(days=11),
              end_date=today + timedelta(days=13), reason="Family wedding"),
    ]
    attention = [
        Leave(doctor_id=doctor_ids["Dr. Nadia Rehman"], start_date=today + timedelta(days=3),
              end_date=today + timedelta(days=5), reason="Dental conference, Lahore"),
        Leave(doctor_id=doctor_ids["Dr. Imran Qureshi"], start_date=today + timedelta(days=8),
              end_date=today + timedelta(days=10), reason="Personal leave"),
    ]
    ds.leaves = [lv.to_mongo() for lv in blocking + attention]

    patient_ids: list[str] = []
    for i, name in enumerate(PATIENT_NAMES):
        phone = f"03{PHONE_PREFIXES[i % len(PHONE_PREFIXES)]}-0000{i + 1:03d}"
        p = Patient(id=_oid("patient", name), name=name, phone=phone, notes=PATIENT_NOTES.get(i, ""))
        patient_ids.append(p.id)  # type: ignore[arg-type]
        ds.patients.append(p.to_mongo())
    patient_weight = [3.0 if i < 14 else 1.0 for i in range(len(patient_ids))]  # some regulars

    rules_by_wd = {wd: [r for r in rules if r.weekday == wd] for wd in range(7)}
    long_ago = datetime(2000, 1, 1, tzinfo=UTC)

    def day_slots(d: date) -> list:
        # Only the blocking leaves are applied: attention leaves come later by design.
        return generate_slots(d, rules_by_wd[d.weekday()], blocking, [], long_ago, tz)

    used: set[tuple[str, datetime]] = set()           # (doctor, start): never collide, cancelled or not
    busy: dict[str, list[tuple[datetime, datetime]]] = {}  # a patient is never double-booked

    def pick_patient(slot, active: bool) -> str | None:
        for _ in range(40):
            pid = rng.choices(patient_ids, weights=patient_weight)[0]
            if not active or all(not (slot.start < e and slot.end > s) for s, e in busy.get(pid, [])):
                return pid
        return None

    def note_for(treatment: str, status: str) -> str:
        if rng.random() >= 0.20:
            return ""
        if status == "cancelled" and rng.random() < 0.6:
            return rng.choice(CANCEL_NOTES)
        return rng.choice(TREATMENT_NOTES.get(treatment, []) + APPT_NOTES)

    def add(slot, status: str, created: datetime, updated: datetime) -> bool:
        key = (slot.doctor_id, slot.start)
        if key in used:
            return False
        pid = pick_patient(slot, status != "cancelled")
        if pid is None:
            return False
        treatment = rng.choice(TREATMENTS_BY_SPECIALTY[specialty[slot.doctor_id]])
        a = Appointment(
            patient_id=pid, doctor_id=slot.doctor_id, branch_id=slot.branch_id, treatment=treatment,
            start_datetime=slot.start, end_datetime=slot.end, status=status,
            source=rng.choices(SOURCES, weights=SOURCE_WEIGHTS)[0], notes=note_for(treatment, status),
            created_at=created, updated_at=updated)
        used.add(key)
        if status != "cancelled":
            busy.setdefault(pid, []).append((slot.start, slot.end))
        ds.appointments.append(a.to_mongo())
        return True

    def done_status() -> str:
        r = rng.random()
        return "completed" if r < 0.82 else "no_show" if r < 0.91 else "cancelled"

    # ---- Past 60 days: history inserted directly (no availability check needed), but
    # every time still comes from a real rule, and weekdays follow the busy/quiet pattern.
    past_pool = [(s, today - timedelta(days=i)) for i in range(1, PAST_DAYS + 1) for s in day_slots(today - timedelta(days=i))]
    for s, d in _weighted_sample(rng, past_pool, lambda it: WEEKDAY_WEIGHT[it[1].weekday()], PAST_TARGET):
        status = done_status()
        created = s.start - timedelta(days=rng.randint(1, 10), hours=rng.randint(0, 8))
        updated = created + timedelta(hours=3) if status == "cancelled" else s.start + timedelta(hours=1)
        add(s, status, created, updated)

    # ---- Today: slots already over are completed (or occasionally no-show/cancelled),
    # the rest confirmed or pending. Always a mix once the day has started.
    today_slots = day_slots(today)
    over = [s for s in today_slots if s.end <= now]
    later = [s for s in today_slots if s.end > now]
    n_over = min(4, len(over))
    for s in rng.sample(over, n_over):
        r = rng.random()
        status = "completed" if r < 0.86 else "no_show" if r < 0.94 else "cancelled"
        created = s.start - timedelta(days=rng.randint(1, 4), hours=rng.randint(0, 6))
        add(s, status, created, created + timedelta(hours=3) if status == "cancelled" else s.start + timedelta(minutes=45))
    for s in rng.sample(later, min(TODAY_TARGET - n_over, len(later))):
        r = rng.random()
        status = "cancelled" if r < 0.05 else "pending" if r < 0.30 else "confirmed"
        if s.start < now:
            status = "confirmed"  # in progress right now
        created = min(now, s.start) - timedelta(hours=rng.randint(3, 60))
        add(s, status, created, created + timedelta(hours=2) if status == "cancelled" else created)

    # ---- Next 14 days, drawn from the engine's own free slots, so they are valid by construction.
    future_pool = [(s, today + timedelta(days=i)) for i in range(1, FUTURE_DAYS + 1) for s in day_slots(today + timedelta(days=i))]

    def book_future(s, d: date, forced: bool = False) -> bool:
        ahead = (d - today).days
        pend_p = 0.12 if ahead <= 3 else 0.25 if ahead <= 7 else 0.40
        r = rng.random()
        if forced:  # never cancelled, so the leave flag has something to show
            status = "pending" if r < 0.4 else "confirmed"
        else:
            status = "cancelled" if r < 0.08 else "pending" if r < 0.08 + pend_p else "confirmed"
        created = now - timedelta(hours=rng.randint(2, 24 * 10))
        return add(s, status, created, created + timedelta(hours=rng.randint(1, 6)) if status == "cancelled" else created)

    # Make sure each "attention" leave really overlaps live bookings.
    for lv in attention:
        in_window = [(s, d) for s, d in future_pool
                     if s.doctor_id == lv.doctor_id and lv.start_date <= d <= lv.end_date and (s.doctor_id, s.start) not in used]
        for s, d in rng.sample(in_window, min(4, len(in_window))):
            book_future(s, d, forced=True)

    remaining = FUTURE_TARGET - sum(1 for a in ds.appointments if a["start_datetime"] > now)
    rest = [(s, d) for s, d in future_pool if (s.doctor_id, s.start) not in used]
    for s, d in _weighted_sample(rng, rest, lambda it: WEEKDAY_WEIGHT[it[1].weekday()], max(remaining, 0)):
        book_future(s, d)

    ds.appointments.sort(key=lambda a: (a["start_datetime"], str(a["doctor_id"])))
    for i, a in enumerate(ds.appointments):
        a["_id"] = ObjectId(_oid("appointment", i))
    return ds


def summarize(ds: Dataset) -> str:
    """Counts per collection and per appointment status, for the seed output."""
    lines = [
        f"branches: {len(ds.branches)}", f"doctors: {len(ds.doctors)}",
        f"schedule_rules: {len(ds.rules)}", f"leaves: {len(ds.leaves)}",
        f"patients: {len(ds.patients)}", f"appointments: {len(ds.appointments)}",
    ]
    by_status = Counter(a["status"] for a in ds.appointments)
    lines.append("appointments by status: " + ", ".join(f"{k} {v}" for k, v in sorted(by_status.items())))
    by_source = Counter(a["source"] for a in ds.appointments)
    lines.append("appointments by source: " + ", ".join(f"{k} {v}" for k, v in by_source.most_common()))
    return "\n".join(lines)


async def run(reset: bool, clear: bool = False, db=None) -> None:
    """`db` can be injected (tests use a mock); by default the app's configured database is used."""
    from app.config import get_settings
    from app.db import close_client, get_db, init_indexes

    own_client = db is None
    settings = get_settings()
    if db is None:
        db = get_db()

    def finish() -> None:
        if own_client:
            close_client()

    if reset or clear:
        for c in COLLECTIONS:
            await db[c].drop()
        print(f"Dropped collections in '{settings.DB_NAME}'.")
    if clear:
        await init_indexes(db)  # keep the double-booking index in place for real data
        finish()
        return
    if reset:
        pass
    elif await db.branches.count_documents({}) or await db.doctors.count_documents({}):
        print("Database already has data. Nothing seeded. Use --reset to wipe and re-seed.")
        finish()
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
    print("Seeded:\n" + summarize(ds))
    finish()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Seed demo data")
    ap.add_argument("--reset", action="store_true", help="drop all clinic collections, then seed")
    ap.add_argument("--clear", action="store_true", help="drop all clinic collections and do not seed")
    args = ap.parse_args()
    asyncio.run(run(args.reset, args.clear))
