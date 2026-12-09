from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .common import MongoModel, UTCDateTime
from .patient import normalize_phone

TREATMENTS = [
    "Routine checkup", "Scaling and polishing", "Root canal treatment", "Tooth extraction",
    "Braces adjustment", "Teeth whitening", "Dental filling", "Crown fitting",
    "Pediatric checkup", "Implant consultation", "Gum treatment", "Wisdom tooth review",
]

Status = Literal["pending", "confirmed", "completed", "cancelled", "no_show"]
Source = Literal["dashboard", "whatsapp", "website", "phone"]


class Appointment(MongoModel):
    patient_id: str
    doctor_id: str
    branch_id: str
    treatment: str = Field(min_length=2, max_length=120)
    start_datetime: UTCDateTime
    end_datetime: UTCDateTime
    status: Status = "pending"
    source: Source = "dashboard"
    notes: str = Field(default="", max_length=1000)
    created_at: UTCDateTime | None = None
    updated_at: UTCDateTime | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.end_datetime <= self.start_datetime:
            raise ValueError("end_datetime must be after start_datetime")
        return self


class AppointmentCreate(BaseModel):
    """Request body for booking (dashboard and public API share it)."""
    patient_id: str | None = None
    patient_name: str | None = Field(default=None, min_length=2, max_length=80)
    patient_phone: str | None = None
    doctor_id: str
    branch_id: str
    treatment: str = Field(min_length=2, max_length=120)
    start: UTCDateTime
    source: Source = "dashboard"
    notes: str = Field(default="", max_length=1000)
    status: Literal["pending", "confirmed"] = "pending"

    @field_validator("patient_phone")
    @classmethod
    def _phone(cls, v):
        return normalize_phone(v) if v else v

    @model_validator(mode="after")
    def _patient(self):
        if not self.patient_id and not (self.patient_name and self.patient_phone):
            raise ValueError("Enter the patient's name and phone number.")
        return self


class AppointmentPatch(BaseModel):
    """Partial update: reschedule (start/doctor/branch), status change, or notes."""
    start: UTCDateTime | None = None
    doctor_id: str | None = None
    branch_id: str | None = None
    status: Status | None = None
    treatment: str | None = Field(default=None, min_length=2, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)
