from datetime import date

from pydantic import Field, model_validator

from .common import MongoModel


class Leave(MongoModel):
    doctor_id: str
    start_date: date
    end_date: date
    reason: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def _check_range(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self
