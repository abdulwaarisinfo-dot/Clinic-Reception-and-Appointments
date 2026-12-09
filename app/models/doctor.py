from pydantic import Field

from .common import MongoModel


class Doctor(MongoModel):
    name: str = Field(min_length=2, max_length=80)
    specialty: str = Field(min_length=2, max_length=80)
    photo_url: str | None = None
    active: bool = True
    default_slot_minutes: int = Field(default=30, ge=5, le=240)
