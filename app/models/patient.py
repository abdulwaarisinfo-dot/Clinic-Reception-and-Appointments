import re

from pydantic import Field, field_validator

from .common import MongoModel


def normalize_phone(raw: str) -> str:
    """Normalize Pakistani phone numbers to E.164 (+92...).

    "0300-1234567", "92 300 1234567", "+92 (300) 1234567" -> "+923001234567".
    Landlines like "021 3456 7890" -> "+922134567890". Anything else that is
    plausibly international is kept as +digits.
    """
    s = raw.strip()
    plus = s.startswith("+")
    digits = re.sub(r"\D", "", s)
    if plus:
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = "92" + digits[1:]
    elif len(digits) == 10 and digits.startswith("3"):
        digits = "92" + digits
    if not 8 <= len(digits) <= 15:
        raise ValueError("Enter a valid phone number, e.g. 0300 1234567")
    return "+" + digits


class Patient(MongoModel):
    name: str = Field(min_length=2, max_length=80)
    phone: str
    notes: str = Field(default="", max_length=1000)

    @field_validator("phone")
    @classmethod
    def _norm(cls, v: str) -> str:
        return normalize_phone(v)
