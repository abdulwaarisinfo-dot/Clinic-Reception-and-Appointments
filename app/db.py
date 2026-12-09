"""Motor connection and index creation."""
from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.config import get_settings

# Statuses that occupy a slot. Cancelled appointments free it up.
ACTIVE_STATUSES = ("pending", "confirmed", "completed", "no_show")

_client: AsyncIOMotorClient | None = None


def get_client() -> AsyncIOMotorClient:
    global _client
    if get_settings().DATA_SOURCE == "sample":
        # Structural guard: nothing in a sample process can reach the real database, even by accident.
        raise RuntimeError("DATA_SOURCE=sample: this process has no connection to the real database.")
    if _client is None:
        # tz_aware=True: datetimes come back as aware UTC, never naive.
        _client = AsyncIOMotorClient(get_settings().MONGO_URI, tz_aware=True, serverSelectionTimeoutMS=5000)
    return _client


def get_db() -> AsyncIOMotorDatabase:
    return get_client()[get_settings().DB_NAME]


def close_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


async def init_indexes(db: AsyncIOMotorDatabase) -> None:
    """Idempotent. Safe to call on every startup."""
    await db.branches.create_index("name", unique=True)
    await db.doctors.create_index("name")
    await db.schedule_rules.create_index([("doctor_id", 1), ("weekday", 1)])
    await db.schedule_rules.create_index([("branch_id", 1), ("weekday", 1)])
    await db.leaves.create_index([("doctor_id", 1), ("start_date", 1), ("end_date", 1)])
    await db.patients.create_index("phone", unique=True)

    # Double-booking guard. MongoDB partial indexes do not support $ne, so we list
    # the occupying statuses explicitly. Cancelled rows are excluded, so a cancelled
    # slot can be rebooked. This index is the final arbiter under concurrency.
    await db.appointments.create_index(
        [("doctor_id", 1), ("start_datetime", 1)],
        unique=True,
        name="uniq_doctor_start_active",
        partialFilterExpression={"status": {"$in": list(ACTIVE_STATUSES)}},
    )
    await db.appointments.create_index([("branch_id", 1), ("start_datetime", 1)])
    await db.appointments.create_index([("patient_id", 1), ("start_datetime", -1)])
    await db.appointments.create_index("start_datetime")


async def startup_checks(db) -> None:
    """Run at app startup: prove Mongo is reachable, create indexes, verify the double-booking guard.

    Raises RuntimeError with a plain-English message so a bad MONGO_URI fails loudly at boot,
    not on the first booking.
    """
    try:
        await db.command("ping")
    except Exception as exc:  # pymongo raises several distinct types here
        raise RuntimeError(
            f"Cannot reach MongoDB ({type(exc).__name__}). Check MONGO_URI in .env and that the server is running."
        ) from exc
    await init_indexes(db)
    info = await db.appointments.index_information()
    guard = info.get("uniq_doctor_start_active")
    if not guard or not guard.get("unique"):
        raise RuntimeError("The double-booking index 'uniq_doctor_start_active' is missing or not unique.")


async def create_sample_db():
    """In-memory database filled from the sample dataset. Nothing is written anywhere else.

    Imports are local so that live mode never loads the in-memory driver or the sample builder.
    """
    from mongomock_motor import AsyncMongoMockClient

    from app.sample_data import build_for_today

    db = AsyncMongoMockClient(tz_aware=True)[get_settings().DB_NAME]
    await init_indexes(db)
    for name, rows in build_for_today(get_settings().tz).as_collections().items():
        await db[name].insert_many(rows)
    return db
