# Demo checklist (30 minutes before)

- [ ] **Internet works** on the demo machine. Tailwind, Alpine, Lucide and the Inter font load from CDNs.
- [ ] `.env` is set (MONGO_URI, SECRET_KEY, ADMIN_EMAIL, ADMIN_PASSWORD, API_KEY). Atlas: your IP is on the access list.
- [ ] `python seed.py --reset` for fresh, predictable data. Expect 4 branches, 12 doctors, 60 patients, 5 leaves and about 250 appointments in the output.
- [ ] Start with one worker: `uvicorn app.main:app --port 8000`. It must start cleanly (it fails fast if Mongo is unreachable).
- [ ] Sign in in **two browser windows**. Both show the green **Live** dot top right (amber "Reconnecting..." means the WebSocket is down).
- [ ] Rotation preview: Doctor schedule, Dr. Jamal Ahmed shows alternating Fridays for the next 4 weeks.
- [ ] Leaves page: Dr. Nadia Rehman and Dr. Imran Qureshi each show "need attention" bookings.
- [ ] Dry run the API call from the README with your real `API_KEY`. Expect `201`, then `200 created:false` on a repeat, then `409` for a different phone at the same slot.
- [ ] **Do not demo on a Sunday; Overview 'today' will be empty.**
- [ ] **Slots depend on today's date.** On a Sunday, or late evening, the next day's slots may be few or none. Pick a weekday date with sessions, and rehearse with the same date you will use.
- [ ] Browser zoom 100%, laptop width 1366 or wider, notifications off.
- [ ] Keep `python seed.py --reset` ready in a terminal in case the demo data gets messy.
