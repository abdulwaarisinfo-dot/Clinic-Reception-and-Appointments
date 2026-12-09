"""Branch and doctor CRUD, shared by the dashboard and the public API."""
from __future__ import annotations

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.deps import oid
from app.models import Branch, Doctor
from app.services.errors import Conflict, NotFound


def _dump(m) -> dict:
    return m.model_dump(mode="json")


# ---- branches ---------------------------------------------------------------

async def list_branches(db, active_only: bool = False) -> list[Branch]:
    q = {"active": True} if active_only else {}
    return [Branch.from_mongo(x) async for x in db.branches.find(q).sort("name", 1)]


async def save_branch(db, branch: Branch, branch_id: str | None = None) -> Branch:
    doc = branch.to_mongo()
    doc.pop("_id", None)
    try:
        if branch_id is None:
            res = await db.branches.insert_one(doc)
            doc["_id"] = res.inserted_id
        else:
            res = await db.branches.update_one({"_id": oid(branch_id, "branch")}, {"$set": doc})
            if res.matched_count == 0:
                raise NotFound("That branch could not be found.")
            doc["_id"] = ObjectId(branch_id)
    except DuplicateKeyError:
        raise Conflict("A branch with this name already exists.") from None
    return Branch.from_mongo(doc)


# ---- doctors ----------------------------------------------------------------

async def list_doctors(db, active_only: bool = False) -> list[Doctor]:
    q = {"active": True} if active_only else {}
    return [Doctor.from_mongo(x) async for x in db.doctors.find(q).sort("name", 1)]


async def get_doctor(db, doctor_id: str) -> Doctor:
    d = await db.doctors.find_one({"_id": oid(doctor_id, "doctor")})
    if not d:
        raise NotFound("That doctor could not be found.")
    return Doctor.from_mongo(d)


async def save_doctor(db, doctor: Doctor, doctor_id: str | None = None) -> Doctor:
    doc = doctor.to_mongo()
    doc.pop("_id", None)
    if doc.get("photo_url") == "":
        doc["photo_url"] = None
    if doctor_id is None:
        res = await db.doctors.insert_one(doc)
        doc["_id"] = res.inserted_id
    else:
        res = await db.doctors.update_one({"_id": oid(doctor_id, "doctor")}, {"$set": doc})
        if res.matched_count == 0:
            raise NotFound("That doctor could not be found.")
        doc["_id"] = ObjectId(doctor_id)
    return Doctor.from_mongo(doc)


async def get_branch(db, branch_id: str) -> Branch:
    b = await db.branches.find_one({"_id": oid(branch_id, "branch")})
    if not b:
        raise NotFound("That branch could not be found.")
    return Branch.from_mongo(b)
