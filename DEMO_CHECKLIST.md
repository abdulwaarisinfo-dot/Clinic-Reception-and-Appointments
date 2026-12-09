# Demo checklist (30 minutes before)

The client-facing dashboard runs on the **sample instance**: `DATA_SOURCE=sample` (in memory, no MongoDB). The API and
WhatsApp agent run on a separate **live instance**. See "Data source" in the README.

## Sample instance (the dashboard you show)

- [ ] **Restart it now**: `DATA_SOURCE=sample uvicorn app.main:app --port 8000 --workers 1`. Dates are built at startup, so a process left running for days shows a stale "today", and a restart also undoes anything a previous visitor changed. Always `--workers 1`.
- [ ] The server log shows `DATA_SOURCE=sample, in-memory` (and nothing about MongoDB). No `MONGO_URI` is needed.
- [ ] **Internet works** on the demo machine. Tailwind, Alpine, Lucide and the Inter font load from CDNs.
- [ ] **Do not demo on a Sunday; Overview 'today' will be empty.**
- [ ] **Slots depend on today's date.** On a Saturday evening or late at night, the next day's slots may be few or none. Pick a weekday date with sessions, and rehearse with the same date you will use.
- [ ] Sign in in **two browser windows**. Both show the green **Live** dot top right (amber "Reconnecting..." means the WebSocket is down).
- [ ] Overview is full (about 10 appointments today, a mix of completed, confirmed, pending and cancelled).
- [ ] Rotation preview: Doctor schedule, Dr. Jamal Ahmed shows alternating Fridays for the next 4 weeks.
- [ ] Leaves page: Dr. Nadia Rehman and Dr. Imran Qureshi each show "need attention" bookings.
- [ ] Book, reschedule and cancel one appointment on the sample instance, and watch the second window update. Restart again afterwards to put the data back.
- [ ] Browser zoom 100%, laptop width 1366 or wider, notifications off.
- [ ] If the data gets messy during the day, restart the sample instance. There is nothing to clean up in any database.

## Live instance (API and WhatsApp agent only)

- [ ] `.env` is set (`MONGO_URI`, `SECRET_KEY`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `API_KEY`) and `DATA_SOURCE` is `live` or unset. Atlas: your IP is on the access list. It starts cleanly (it fails fast if Mongo is unreachable).
- [ ] **The sample instance answers `503` on `/api/v1` by design.** Never point the API demo at it.
- [ ] Rehearse the API steps against a **throwaway database**, never the clinic's real data: for example `DB_NAME=dental_rehearsal`, filled with `python seed.py --reset` (that command drops every clinic collection in the database it points at, so check `DB_NAME` first).
- [ ] Dry run the API call from the README with that instance's `API_KEY`. Expect `201`, then `200 created:false` on a repeat, then `409` for a different phone at the same slot.
