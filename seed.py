"""Write the sample clinic dataset into a real MongoDB (optional).

    python seed.py            # seed only if the database is empty
    python seed.py --reset    # drop all clinic collections, then seed
    python seed.py --clear    # drop all clinic collections and stop (empty clinic, ready for real data)

The deployed app does not need this: with DATA_SOURCE=sample it builds the same dataset in
memory (see app/sample_data.py) and never writes it anywhere. Use this script only if you
deliberately want the data in a database. Rows are inserted through the same Pydantic models the
app uses, so they are ordinary rows.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone

from app.sample_data import COLLECTIONS, Dataset, build_dataset, build_for_today, summarize  # noqa: F401  (re-exported)

UTC = timezone.utc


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
    # This script writes to the real database in MONGO_URI, whatever DATA_SOURCE says.
    import os
    os.environ["DATA_SOURCE"] = "live"
    asyncio.run(run(args.reset, args.clear))
