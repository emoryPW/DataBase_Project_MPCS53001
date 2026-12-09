"""Strict parsers for everything a user can type. Messages are shown to the user as written."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

MAX_VALUE = Decimal("9999999999.9999")
MAX_ID = 18446744073709551615
FUTURE_TOLERANCE = timedelta(minutes=5)
EARLIEST = datetime(2000, 1, 1)

MAX_ID_DIGITS = len(str(MAX_ID))

_VALUE_RE = re.compile(r"[0-9]+(\.[0-9]{1,4})?")
_TOO_MANY_DECIMALS_RE = re.compile(r"[0-9]+\.[0-9]{5,}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIME_RE = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_ID_RE = re.compile(r"[0-9]+")


class ValidationError(ValueError):
    """User input problem. `fields` maps a field name to the message shown next to it."""

    def __init__(self, fields: dict, title: str = "Not saved. Fix the highlighted fields."):
        super().__init__(title)
        self.fields = dict(fields)
        self.title = title


def utc_now() -> datetime:
    """Current UTC time as a naive datetime (the database stores naive UTC)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_value(text: str) -> Decimal:
    """Parse a reading value. Raises ValueError with the message to show."""
    text = text.strip()
    if not text:
        raise ValueError("Enter a value.")
    if text.startswith("-"):
        raise ValueError("The value cannot be negative.")
    if re.search(r"[eE]", text) or text.lower().lstrip("+") in ("nan", "inf", "infinity"):
        raise ValueError("Enter a plain number such as 120 or 72.5 (no exponent, NaN or infinity).")
    if not _VALUE_RE.fullmatch(text):
        if _TOO_MANY_DECIMALS_RE.fullmatch(text):
            raise ValueError("Use at most 4 digits after the decimal point.")
        raise ValueError("Enter a plain number such as 120 or 72.5.")
    value = Decimal(text)
    if value > MAX_VALUE:
        raise ValueError("That number is too large to store (maximum 9999999999.9999).")
    return value


def parse_date(text: str, *, empty_msg: str,
               format_msg: str = "Enter the date as YYYY-MM-DD, for example 2026-01-05.") -> date:
    text = text.strip()
    if not text:
        raise ValueError(empty_msg)
    if not _DATE_RE.fullmatch(text):
        raise ValueError(format_msg)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{text} is not a real calendar date.") from None


def parse_time(text: str) -> time:
    text = text.strip()
    if not text:
        raise ValueError("Enter the observation time.")
    if not _TIME_RE.fullmatch(text):
        raise ValueError("Enter the time as HH:MM on a 24-hour clock, for example 08:30 (UTC).")
    return time(int(text[:2]), int(text[3:]))


def check_observed_range(observed_at: datetime, now: datetime | None = None) -> None:
    """Allowed: 2000-01-01 00:00 up to now + 5 minutes (UTC)."""
    now = now or utc_now()
    if observed_at < EARLIEST:
        raise ValueError("The observation time must be on or after 2000-01-01 00:00 UTC.")
    if observed_at > now + FUTURE_TOLERANCE:
        raise ValueError("The observation time can't be more than 5 minutes in the future "
                         f"(times are UTC; it is now {now:%Y-%m-%d %H:%M} UTC).")


def parse_id(value, message: str) -> int:
    """A positive id from a JSON int (not a bool) or a string of ASCII digits."""
    if isinstance(value, bool):
        raise ValueError(message)
    if isinstance(value, str):
        text = value.strip()
        if not _ID_RE.fullmatch(text):
            raise ValueError(message)
        if len(text) > MAX_ID_DIGITS:
            raise ValueError(message)
        value = int(text)
    elif not isinstance(value, int):
        raise ValueError(message)
    if not 1 <= value <= MAX_ID:
        raise ValueError(message)
    return value


class BadRequest(Exception):
    """The request is structurally wrong (a missing key, a wrong JSON type). Mapped to HTTP 400."""
