"""Shared input validation helpers.

Every value that crosses the CLI boundary is normalised here so domain
modules can assume clean data: trimmed text, real calendar dates, integer
cents for money, and bounded integers.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time

from cuelight.errors import ValidationError

_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def require_actor(actor: str | None) -> str:
    """Return the acting user, refusing anonymous mutations."""
    if actor is None or not actor.strip():
        raise ValidationError("an actor is required: pass --actor NAME", code="actor_required")
    return actor.strip()


def choice(value: str, allowed: tuple[str, ...], field: str) -> str:
    """Return ``value`` if it is one of ``allowed``, else refuse it."""
    if value not in allowed:
        raise ValidationError(f"{field} must be one of: {', '.join(allowed)}", code="bad_choice")
    return value


def moment(value: str | None, field: str = "now") -> datetime:
    """Parse an ISO timestamp, defaulting to the current local minute."""
    if value is None:
        return datetime.now().replace(second=0, microsecond=0)
    return parse_datetime(value, field)


def clean_text(value: str, field: str, *, max_length: int = 200, allow_empty: bool = False) -> str:
    """Trim and bound a free-text field."""
    text = " ".join(value.split())
    if not text and not allow_empty:
        raise ValidationError(f"{field} must not be empty", code="empty_field")
    if len(text) > max_length:
        raise ValidationError(
            f"{field} must be at most {max_length} characters", code="field_too_long"
        )
    return text


def clean_code(value: str, field: str = "code") -> str:
    """Normalise a short identifier code to upper case."""
    code = value.strip().upper()
    if not _CODE_RE.match(code):
        raise ValidationError(
            f"{field} must be 1-32 letters, digits, '-' or '_' starting alphanumeric",
            code="bad_code",
        )
    return code


def clean_email(value: str, field: str = "email") -> str:
    """Validate and lower-case an email address."""
    email = value.strip().lower()
    if not _EMAIL_RE.match(email):
        raise ValidationError(f"{field} is not a valid email address", code="bad_email")
    return email


def parse_date(value: str, field: str = "date") -> date:
    """Parse an ISO ``YYYY-MM-DD`` date."""
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(
            f"{field} must be an ISO date (YYYY-MM-DD)", code="bad_date"
        ) from None


def parse_time(value: str, field: str = "time") -> time:
    """Parse an ``HH:MM`` (24-hour) time of day."""
    try:
        parsed = time.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(f"{field} must be HH:MM (24-hour)", code="bad_time") from None
    return parsed.replace(second=0, microsecond=0)


def parse_datetime(value: str, field: str = "datetime") -> datetime:
    """Parse an ISO datetime; a space may separate date and time."""
    text = value.strip().replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValidationError(
            f"{field} must be an ISO datetime (YYYY-MM-DDTHH:MM)", code="bad_datetime"
        ) from None
    if parsed.tzinfo is not None:
        raise ValidationError(f"{field} must not carry a timezone offset", code="bad_datetime")
    return parsed.replace(second=0, microsecond=0)


def format_datetime(value: datetime) -> str:
    """Serialise a naive datetime at minute precision."""
    return value.strftime("%Y-%m-%dT%H:%M")


def bounded_int(value: int, field: str, *, minimum: int, maximum: int) -> int:
    """Check an integer sits inside an inclusive range."""
    if value < minimum or value > maximum:
        raise ValidationError(
            f"{field} must be between {minimum} and {maximum}", code="out_of_range"
        )
    return value


def parse_cents(value: str, field: str = "amount") -> int:
    """Parse a money amount into integer USD cents.

    Accepts ``12``, ``12.5`` and ``12.50``; rejects more than two decimal
    places, thousands separators and negative amounts.
    """
    text = value.strip()
    if text.startswith("$"):
        text = text[1:].strip()
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        raise ValidationError(
            f"{field} must be a non-negative amount like 12 or 12.50", code="bad_money"
        )
    whole, dot, frac = text.partition(".")
    cents = int(whole) * 100
    if dot:
        cents += int(frac.ljust(2, "0"))
    return cents


def format_cents(cents: int) -> str:
    """Render integer cents as a dollar string, e.g. ``$12.50``."""
    sign = "-" if cents < 0 else ""
    absolute = abs(cents)
    return f"{sign}${absolute // 100}.{absolute % 100:02d}"


def parse_percent_bp(value: str, field: str = "percent") -> int:
    """Parse a percentage into basis points (``7.5`` -> ``750``)."""
    text = value.strip().removesuffix("%").strip()
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        raise ValidationError(f"{field} must be a percentage like 7.5", code="bad_percent")
    whole, dot, frac = text.partition(".")
    bp = int(whole) * 100
    if dot:
        bp += int(frac.ljust(2, "0"))
    if bp > 10_000:
        raise ValidationError(f"{field} must not exceed 100%", code="bad_percent")
    return bp


def format_bp(bp: int) -> str:
    """Render basis points as a percentage string."""
    return f"{bp // 100}.{bp % 100:02d}%"


def apply_bp(cents: int, bp: int) -> int:
    """Apply a basis-point rate to cents, rounding half up."""
    return (cents * bp + 5_000) // 10_000


def bounded_cents(value: int, field: str, *, minimum: int = 0, maximum: int = 100_000_000) -> int:
    """Bound one integer-cents amount; the shared money range check.

    Domain modules pass their own ceiling when it differs instead of
    copying a private ``_money`` wrapper around :func:`bounded_int`.
    """
    return bounded_int(value, field, minimum=minimum, maximum=maximum)


def round_half_up(numerator: int, denominator: int) -> int:
    """Exact integer division rounding half up, sign-aware.

    Money and measurement arithmetic stays in integers; this is the
    one rounding rule the departments share instead of each keeping
    a private copy. ``denominator`` must be positive.
    """
    if denominator <= 0:
        raise ValidationError("denominator must be positive", code="bad_denominator")
    if numerator >= 0:
        return (2 * numerator + denominator) // (2 * denominator)
    return -((2 * -numerator + denominator) // (2 * denominator))
