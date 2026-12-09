from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from .common import HHMM, MongoModel


class ScheduleRule(MongoModel):
    doctor_id: str
    branch_id: str
    weekday: int = Field(ge=0, le=6, description="Monday=0 ... Sunday=6")
    start_time: HHMM
    end_time: HHMM
    slot_minutes: int = Field(default=30, ge=5, le=240)
    recurrence: Literal["weekly", "alternate"] = "weekly"
    # For "alternate": first date the rule applies; it then repeats every 14 days.
    anchor_date: date | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    active: bool = True

    @model_validator(mode="after")
    def _validate(self):
        if self.end_time <= self.start_time:  # zero-padded HH:MM compares correctly as text
            raise ValueError("end_time must be after start_time")
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("valid_to must be on or after valid_from")
        if self.recurrence == "alternate":
            if self.anchor_date is None:
                raise ValueError("anchor_date is required for alternate-week rules")
            # The engine's parity formula assumes the anchor is on the rule's weekday.
            if self.anchor_date.weekday() != self.weekday:
                raise ValueError("anchor_date must fall on the rule's weekday")
        return self
