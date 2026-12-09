"""Turn Pydantic validation errors into short plain-English messages (dashboard and API)."""
from __future__ import annotations


def friendly(err: dict) -> tuple[str, str]:
    """Return (field, message) for one Pydantic error dict."""
    loc = [str(x) for x in err.get("loc", ()) if x not in ("body", "query", "path")]
    field = loc[-1] if loc else "form"
    kind, ctx = err.get("type", ""), err.get("ctx") or {}
    msg = err.get("msg", "Invalid value").removeprefix("Value error, ")
    if kind == "missing":
        msg = "This field is required."
    elif kind == "string_too_short":
        msg = f"Please enter at least {ctx.get('min_length')} characters."
    elif kind == "string_too_long":
        msg = f"Please use at most {ctx.get('max_length')} characters."
    elif kind == "string_pattern_mismatch":
        msg = "Please use the format HH:MM."
    elif kind.startswith("date_") and not kind.startswith("datetime"):
        msg = "Use the format YYYY-MM-DD, for example 2026-12-10."
    elif kind.startswith("datetime") or kind == "timezone_aware":
        msg = "Use an ISO 8601 date and time with a timezone, for example 2026-12-10T10:00:00+05:00."
    elif kind in ("int_parsing", "int_type"):
        msg = "Must be a whole number."
    elif kind == "greater_than_equal":
        msg = f"Must be at least {ctx.get('ge')}."
    elif kind == "less_than_equal":
        msg = f"Must be at most {ctx.get('le')}."
    elif kind == "literal_error":
        msg = f"Must be one of: {ctx.get('expected')}."
    elif kind == "bool_parsing":
        msg = "Must be true or false."
    return field, msg
