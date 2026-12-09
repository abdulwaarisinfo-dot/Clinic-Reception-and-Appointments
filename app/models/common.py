"""Shared model plumbing: Mongo <-> Pydantic conversion.

Conventions for storage:
  * `*_id` reference fields are ObjectId in Mongo, str in Python.
  * date fields are ISO strings "YYYY-MM-DD" (Mongo has no date-only type; these sort correctly).
  * times of day are "HH:MM" strings in the clinic timezone.
  * datetimes are aware UTC.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Annotated, Any, Self

from bson import ObjectId
from pydantic import AfterValidator, BaseModel, StringConstraints

HHMM = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


def _to_utc(v: datetime) -> datetime:
    if v.tzinfo is None:
        raise ValueError("Include a timezone offset, e.g. 2026-12-10T10:00:00+05:00")
    return v.astimezone(timezone.utc)


UTCDateTime = Annotated[datetime, AfterValidator(_to_utc)]


class MongoModel(BaseModel):
    id: str | None = None

    @classmethod
    def from_mongo(cls, doc: dict[str, Any]) -> Self:
        data = {}
        for k, v in doc.items():
            if k == "_id":
                data["id"] = str(v)
            elif isinstance(v, ObjectId):
                data[k] = str(v)
            else:
                data[k] = v
        return cls.model_validate(data)

    def to_mongo(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in self.model_dump().items():
            if k == "id":
                continue
            if isinstance(v, datetime):
                pass  # keep datetimes (checked aware by UTCDateTime)
            elif isinstance(v, date):
                v = v.isoformat()
            if k.endswith("_id") and isinstance(v, str):
                v = ObjectId(v)
            out[k] = v
        if self.id:
            out["_id"] = ObjectId(self.id)
        return out
