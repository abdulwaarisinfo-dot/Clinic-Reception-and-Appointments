import os
import uuid

import pytest
import pytest_asyncio

# The engine/model tests need no env, but importing app.config requires secrets.
for k, v in {"SECRET_KEY": "test", "ADMIN_EMAIL": "a@b.c", "ADMIN_PASSWORD": "x", "API_KEY": "k"}.items():
    os.environ.setdefault(k, v)

requires_mongo = pytest.mark.skipif(
    not os.environ.get("MONGO_URI"),
    reason="Set MONGO_URI to a real MongoDB (local mongod or Atlas) to run DB tests",
)


@pytest_asyncio.fixture
async def db():
    """A throwaway database per test, dropped afterwards."""
    from motor.motor_asyncio import AsyncIOMotorClient

    from app.db import init_indexes

    client = AsyncIOMotorClient(os.environ["MONGO_URI"], tz_aware=True, serverSelectionTimeoutMS=3000)
    database = client[f"dental_test_{uuid.uuid4().hex[:10]}"]
    try:
        await client.admin.command("ping")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"MongoDB not reachable: {e}")
    await init_indexes(database)
    yield database
    await client.drop_database(database.name)
    client.close()
