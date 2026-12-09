"""Response shapes of the public API. Kept small and flat on purpose: an AI agent reads these as tool output."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["pending", "confirmed", "completed", "cancelled", "no_show"]


class SlotOut(BaseModel):
    doctor_id: str
    doctor_name: str
    branch_id: str
    branch_name: str
    start: str = Field(description="Slot start, UTC, ISO 8601 (send this back when booking).", examples=["2026-12-10T05:00:00Z"])
    end: str
    start_local: str = Field(description="Slot start in clinic local time (Asia/Karachi).", examples=["2026-12-10T10:00:00+05:00"])
    date: str = Field(description="Local date, YYYY-MM-DD.")
    label: str = Field(description="Local time for display.", examples=["10:00 AM"])


class AvailabilityOut(BaseModel):
    date: date
    days: int
    treatment: str | None = None
    note: str | None = None
    count: int
    slots: list[SlotOut]


class DoctorOut(BaseModel):
    id: str
    name: str
    specialty: str
    default_slot_minutes: int
    photo_url: str | None = None


class BranchOut(BaseModel):
    id: str
    name: str
    address: str
    city: str
    phone: str


class DoctorsOut(BaseModel):
    doctors: list[DoctorOut]


class BranchesOut(BaseModel):
    branches: list[BranchOut]


class PatientOut(BaseModel):
    id: str
    name: str
    phone: str = Field(description="Normalized E.164, e.g. +923001234567")


class DoctorRef(BaseModel):
    id: str
    name: str
    specialty: str


class BranchRef(BaseModel):
    id: str
    name: str


class AppointmentOut(BaseModel):
    id: str
    status: Status
    treatment: str
    start: str
    end: str
    start_local: str
    date: str
    day: str = Field(examples=["Thu 10 Dec"])
    time: str = Field(examples=["10:00 AM"])
    doctor: DoctorRef
    branch: BranchRef
    patient: PatientOut
    source: str
    notes: str
    doctor_on_leave: bool = Field(description="True if the doctor has since gone on leave for this date.")


class BookingOut(BaseModel):
    created: bool = Field(description="False when the same booking already existed (idempotent replay).")
    appointment: AppointmentOut


class AppointmentResult(BaseModel):
    appointment: AppointmentOut


class SessionOut(BaseModel):
    branch_id: str
    branch_name: str
    start_time: str
    end_time: str
    alternate_weeks: bool


class ScheduleDayOut(BaseModel):
    date: str
    weekday: str
    label: str
    on_leave: bool
    sessions: list[SessionOut]


class ScheduleRuleOut(BaseModel):
    weekday: str
    branch_id: str
    branch_name: str
    start_time: str
    end_time: str
    slot_minutes: int
    alternate_weeks: bool
    first_date: date | None = Field(default=None, description="Alternate-week rules: first date; repeats every 14 days.")
    valid_from: date | None = None
    valid_until: date | None = None


class RotationOut(BaseModel):
    date: str
    label: str
    branch_name: str


class ScheduleOut(BaseModel):
    doctor: DoctorOut
    rules: list[ScheduleRuleOut]
    days: list[ScheduleDayOut] = Field(description="Upcoming days with a session or leave, in date order.")
    rotation: list[RotationOut] = Field(description="Upcoming dates covered by alternate-week rules, e.g. Fri 11 Dec: Gulistan-e-Johar.")


class LookupOut(BaseModel):
    found: bool
    patient: PatientOut | None = None
    upcoming_appointments: list[AppointmentOut] = []


class ErrorDetail(BaseModel):
    code: str = Field(examples=["slot_taken"])
    message: str = Field(description="Plain-English explanation, safe to relay to the patient.")
    alternatives: list[SlotOut] | None = Field(default=None, description="Only on slot_taken: the next free slots.")
    fields: dict[str, str] | None = Field(default=None, description="Only on invalid_request: field -> problem.")


class ErrorOut(BaseModel):
    error: ErrorDetail
