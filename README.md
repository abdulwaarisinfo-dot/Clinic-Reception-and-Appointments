# Clinic Reception and Appointments

Admin dashboard and JSON API for a multi-branch dental clinic. FastAPI, Jinja2, Tailwind (CDN), Alpine.js,
MongoDB (Motor), WebSockets. No build step.

All business logic lives in `app/services/` (availability engine, booking, schedules, leaves). The dashboard and
the public API are thin layers over the same services, so a booking made from WhatsApp behaves exactly like one made at
the front desk, and shows up live on every open dashboard.

## Quick start

Requires Python 3.11+ and a MongoDB (local `mongod` or a free MongoDB Atlas cluster).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then edit .env (see below)
python seed.py              # demo data (only if the database is empty)
uvicorn app.main:app --reload
```

Open http://localhost:8000 and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `.env`.

### Configuration (`.env`)

| Variable | Meaning |
| --- | --- |
| `MONGO_URI` | e.g. `mongodb://localhost:27017` or your Atlas `mongodb+srv://...` string |
| `DB_NAME` | database name, e.g. `dental_clinic` |
| `SECRET_KEY` | long random string; signs the session cookie |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the single admin login (the password is hashed in memory with bcrypt) |
| `API_KEY` | key the WhatsApp agent sends in the `X-API-Key` header |
| `TIMEZONE` | `Asia/Karachi`. Times are stored in UTC and displayed in this zone |

The app refuses to start if a secret is missing. Nothing secret is hardcoded. Generate keys with
`python -c "import secrets; print(secrets.token_urlsafe(32))"`.

## Demo data

`seed.py` loads a busy, fictional multi-branch Karachi clinic:

| What | Count |
|---|---|
| Branches | 4 (North Nazimabad, Gulistan-e-Johar, DHA Phase 5, Clifton) |
| Doctors | 12, across 8 specialties |
| Schedule rules | 65 (some doctors at two branches, some morning-only or evening-only, different Friday hours) |
| Alternate-week rotations | 4 doctors: Dr. Jamal Ahmed (Fridays, Gulistan-e-Johar / North Nazimabad), Dr. Kashif Mehmood (Saturdays), Dr. Mariam Zaidi (Thursdays), Dr. Rashid Chaudhry (Fridays) |
| Leaves | 5: one past, one current, three upcoming. Two upcoming leaves (Dr. Nadia Rehman, Dr. Imran Qureshi) overlap existing bookings, so Leaves shows "need attention" |
| Patients | 60, with fake phones `03XX-0000nnn`; about 10 have a plain note |
| Appointments | about 250: ~155 in the past 60 days, ~10 today, ~90 in the next 14 days |

Appointment statuses follow real life: past ones are mostly completed, with some no-show and cancelled; today mixes
completed (slots already over), confirmed and pending; upcoming ones are mostly confirmed and pending, with a few
cancelled. WhatsApp is the largest source. Mon, Tue and Sat are busier, Friday is lighter, Sunday is closed. About 20% of
appointments carry a note. Upcoming appointments come from the availability engine's free slots, so they are valid by
construction.

All names, phone numbers (patients `03XX-0000nnn`, branches `+92 21 0000 01nn`) and addresses (area names only) are
fictional. The generator uses a fixed random seed, so every reset gives the same demo, shifted to today's date.
Run it on a day other than Sunday: Overview "today" is empty on Sundays.

```bash
python seed.py            # seed only if the database is empty
python seed.py --reset    # wipe all clinic collections, then re-seed (fresh demo)
python seed.py --clear    # wipe everything and stop: an empty clinic for real data
```

Demo rows are ordinary rows, stored through the same models as real data. Add real branches, doctors and bookings in the
UI at any time. To go live, run `--clear` once and start entering real data.

## Tests

```bash
pytest                                    # logic, services, dashboard routes, API (in-memory Mongo mock)
MONGO_URI=mongodb://localhost:27017 pytest   # additionally runs the real-database tests
```

The double-booking guarantee depends on a MongoDB partial unique index, which the in-memory mock does not enforce.
`tests/test_double_booking.py` tests it (including 25 concurrent inserts) and is **skipped unless `MONGO_URI` is set**.
It uses a throwaway database and drops it afterwards.

## Public API (`/api/v1`)

Interactive docs (OpenAPI): **http://localhost:8000/api/v1/docs** (spec at `/api/v1/openapi.json`). Use the Authorize
button to paste your key.

Every endpoint needs the header `X-API-Key: <API_KEY>`. A missing or wrong key returns `401`. The dashboard login does
not grant API access.

| Method and path | Purpose |
| --- | --- |
| `GET /availability?date=&doctor_id=&branch_id=&treatment=&days=` | Free slots (`days` 1 to 14 looks ahead) |
| `GET /doctors`, `GET /branches` | Active doctors and branches |
| `GET /doctors/{id}/schedule?weeks=4` | Weekly rules, upcoming days, alternate-week rotation |
| `POST /appointments` | Book. Idempotent. `409` if someone else holds the slot |
| `GET /appointments/{id}` | One appointment |
| `PATCH /appointments/{id}` | Reschedule (`start`), confirm or cancel (`status`) |
| `GET /patients/lookup?phone=` | Patient and their upcoming appointments |

**Slot length and `treatment`.** `/availability` accepts `treatment` so callers can send it already, but for now slot
length comes from the doctor's schedule rule, not from the treatment. The response says so in `note`.

**Errors** always have the same shape, with a plain-English `message` that is safe to relay to a patient:

```json
{"error": {"code": "slot_taken", "message": "That slot has just been taken. Please choose another time.", "alternatives": [ ... ]}}
```

Codes: `unauthorized` (401), `invalid_request` (422, with `fields`), `not_found` (404), `slot_taken` (409, with
`alternatives`), `slot_unavailable`, `cannot_reschedule`, `invalid_status_change` (400).

### curl examples

```bash
export KEY=your-api-key          # the API_KEY from .env
export API=http://localhost:8000/api/v1
```

Free slots for a date (the `start` of a slot is what you send back to book it):

```bash
curl -s -H "X-API-Key: $KEY" "$API/availability?date=2026-12-10&treatment=Root%20canal%20treatment"
```

Book a slot. A new booking returns `201`. Sending the same patient, doctor and slot again returns `200` with
`"created": false` and the existing appointment:

```bash
curl -s -X POST "$API/appointments" -H "X-API-Key: $KEY" -H "Content-Type: application/json" -d '{
  "patient_name": "Sara Khan", "patient_phone": "0300 5550101",
  "doctor_id": "<doctor_id>", "branch_id": "<branch_id>",
  "start": "2026-12-10T04:00:00Z", "treatment": "Routine checkup"
}'
```

If a different patient asks for a slot that is already held, the response is `409` and lists the next free slots in
`error.alternatives`; offer one of them and book it with the same call.

Reschedule, confirm, cancel:

```bash
curl -s -X PATCH "$API/appointments/<id>" -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"start": "2026-12-10T05:00:00Z"}'
curl -s -X PATCH "$API/appointments/<id>" -H "X-API-Key: $KEY" -H "Content-Type: application/json" -d '{"status": "confirmed"}'
curl -s -X PATCH "$API/appointments/<id>" -H "X-API-Key: $KEY" -H "Content-Type: application/json" -d '{"status": "cancelled"}'
```

Find a patient and their upcoming appointments by phone (any common format):

```bash
curl -s -H "X-API-Key: $KEY" "$API/patients/lookup?phone=0300%205550101"
curl -s -H "X-API-Key: $KEY" "$API/doctors/<doctor_id>/schedule?weeks=4"
```

API bookings default to `"source": "whatsapp"` and appear on the dashboard immediately, with a toast.

## Startup behaviour

On boot the app pings MongoDB, creates all indexes (idempotent) and checks that the double-booking index
`uniq_doctor_start_active` exists and is unique. If MongoDB is unreachable it exits with
`Cannot reach MongoDB ... Check MONGO_URI in .env`, so a bad connection string fails at boot, not on the first booking.
The Mongo server-selection timeout is 5 seconds.

## Deployment

- Run **one worker**: `uvicorn app.main:app --host 0.0.0.0 --port 8000` (no `--workers`). Live updates are broadcast in
  process memory, so a second worker would not see events from the first.
- To scale out later, replace `app/services/realtime.py`'s in-process broadcaster with Redis pub/sub (each worker
  subscribes and forwards to its own WebSocket clients). Nothing else needs to change.
- Put it behind HTTPS (a reverse proxy such as Caddy or nginx). The proxy must pass WebSocket upgrades on `/ws`.
  Set `https_only` on the session cookie in `app/main.py` once you serve over HTTPS.
- Use a long random `SECRET_KEY`, a strong `ADMIN_PASSWORD` and a random `API_KEY`. The app will not start without them.
- The UI loads Tailwind, Alpine.js, Lucide and Inter from public CDNs. The browser used for the demo needs internet access.

## Demo script (5 minutes)

Prepare with `python seed.py --reset`. Open two browser windows side by side, both signed in.

1. **Rotation preview (60s).** Doctor schedule, pick Dr. Jamal Ahmed. Show the weekly pattern (Mon/Wed fixed, Fri alternating)
   and the "Next 4 weeks" grid: Fridays alternate Gulistan-e-Johar and North Nazimabad.
2. **Create a booking (90s).** Window A, Appointments, New appointment. Pick a branch, doctor, date, then a slot from
   the slot picker; enter a patient name and phone; save.
3. **Live update (45s).** Window B (Overview or Appointments) shows the new row, the counters change and a toast appears,
   with no refresh. Cancel it in window A and watch B update again.
4. **API booking (60s).** In a terminal, run the `POST /api/v1/appointments` curl example from the API section.
   Window B updates again, with a toast. The booking is labelled as coming from the API.
5. **409 case (45s).** Run the same curl with a different patient phone for the same doctor and slot. The API answers
   `409 slot_taken` with the next available slots. Re-posting the original request returns `200` with `created: false`.

## Clearing demo data

```bash
python seed.py --reset   # wipe and re-seed a fresh demo
python seed.py --clear   # wipe everything and leave an empty clinic (do this before real use)
```

## Notes and limits

- **Live updates** (WebSockets) are in-process. They work with one server process. Running several workers would need
  a shared broadcaster such as Redis pub/sub.
- **Double booking** is prevented by the availability check plus a partial unique index on
  `(doctor_id, start_datetime)` for non-cancelled appointments. The index is the final guard under concurrency.
- The dashboard login has no rate limiting or CSRF token (JSON endpoints require `application/json`, and the session
  cookie is `SameSite=Lax`). Put it behind HTTPS and add rate limiting before exposing it publicly.
- The API has no rate limiting. Run it behind a gateway if the key could leak.
