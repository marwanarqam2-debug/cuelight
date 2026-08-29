"""Venue hire: spaces, clients, bookings, extras, deposits, refunds.

The house earns dark-night money by hiring its spaces out. A **space**
(a stage, foyer, studio, bar or meeting room, optionally linked to a
real stage) carries an hourly and a day rate and a minimum booking
length. A **client** may carry a standing discount. A **booking**
walks ``enquiry -> provisional -> confirmed -> completed`` (or
``cancelled`` from any live state): enquiries hold nothing, but a
provisional or confirmed booking blocks its space against other
bookings and — when the space is a stage — against performances,
whose occupied window runs from doors-open to curtain-down (the
production runtime, or two hours when no runtime is recorded).

The quote is computed, never typed: billable hours (rounded up,
floored at the space minimum) times the hourly rate, or part-days of
twelve hours times the day rate, less the client's discount, plus any
**extras** (staffing, equipment, catering, cleaning, security). A
deposit percentage of the total must be paid before confirmation.
Payments are capped at the outstanding balance; refunds return money
already taken. Cancellation charges a fee scaled by notice given —
free at thirty days, then a quarter, a half, and the full total
inside a week — and reports what is refundable. Completion needs the
booking to be over and paid in full. Reports cover space utilisation
and revenue over a window, outstanding balances and what is coming
up.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    apply_bp,
    bounded_int,
    clean_code,
    clean_email,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

SPACE_KINDS = ("stage", "foyer", "studio", "bar", "meeting", "other")
CLIENT_KINDS = ("company", "individual", "charity", "public", "other")
BOOKING_STATUSES = ("enquiry", "provisional", "confirmed", "completed", "cancelled")
RATE_BASES = ("hourly", "day")
EXTRA_KINDS = ("staffing", "equipment", "catering", "cleaning", "security", "other")
PAYMENT_METHODS = ("card", "transfer", "cheque", "cash")
LIVE_STATUSES = ("provisional", "confirmed")
DAY_MINUTES = 12 * 60
DEFAULT_RUNTIME_MINUTES = 120


# ------------------------------------------------------------------ spaces


def _space_view(conn: sqlite3.Connection, space_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT hs.*, v.code AS venue_code, st.code AS stage_code,
               (SELECT COUNT(*) FROM hire_bookings b
                 WHERE b.space_id = hs.id
                   AND b.status IN ('provisional', 'confirmed')) AS live_bookings
          FROM hire_spaces hs
          JOIN venues v ON v.id = hs.venue_id
          LEFT JOIN stages st ON st.id = hs.stage_id
         WHERE hs.id = ?
        """,
        (space_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"hire space #{space_id} not found", code="hire_space_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_space(conn: sqlite3.Connection, venue_code: str, space_code: str) -> dict[str, Any]:
    """Fetch one hire space by venue and space code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM hire_spaces WHERE venue_id = ? AND code = ?",
        (int(venue["id"]), clean_code(space_code, "space code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"hire space {space_code} not found at {venue_code}",
            code="hire_space_not_found",
        )
    return _space_view(conn, int(row["id"]))


def add_space(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    name: str,
    kind: str,
    capacity: int = 0,
    hourly_rate_cents: int = 0,
    day_rate_cents: int = 0,
    min_hours: int = 1,
    stage_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Create a hireable space at a venue, optionally tied to a stage."""
    _choice(kind, SPACE_KINDS, "kind")
    space_code = clean_code(code, "space code")
    bounded_int(capacity, "capacity", minimum=0, maximum=1_000_000)
    bounded_int(hourly_rate_cents, "hourly rate", minimum=0, maximum=100_000_000)
    bounded_int(day_rate_cents, "day rate", minimum=0, maximum=100_000_000)
    bounded_int(min_hours, "min_hours", minimum=1, maximum=24 * 7)
    if hourly_rate_cents == 0 and day_rate_cents == 0:
        raise ValidationError(
            "a hire space needs an hourly rate, a day rate, or both",
            code="no_rate",
        )
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        stage_id: int | None = None
        if stage_code is not None:
            stage_id = int(venues.get_stage(conn, venue_code, stage_code)["id"])
        clash = conn.execute(
            "SELECT id FROM hire_spaces WHERE venue_id = ? AND code = ?",
            (int(venue["id"]), space_code),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"hire space {space_code} already exists at {venue_code}",
                code="hire_space_exists",
            )
        cursor = conn.execute(
            "INSERT INTO hire_spaces (venue_id, stage_id, code, name, kind, capacity,"
            " hourly_rate_cents, day_rate_cents, min_hours, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(venue["id"]),
                stage_id,
                space_code,
                clean_text(name, "name"),
                kind,
                capacity,
                hourly_rate_cents,
                day_rate_cents,
                min_hours,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        space_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "hire.space_add", "hire_space", space_id, {"code": space_code})
    return _space_view(conn, space_id)


def set_space_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, space_code: str, status: str
) -> dict[str, Any]:
    """Activate or retire a hire space; live bookings block retiring."""
    _choice(status, ("active", "inactive"), "status")
    with mutate(conn):
        space = get_space(conn, venue_code, space_code)
        if status == "inactive" and int(space["live_bookings"]) > 0:
            raise ConflictError(
                f"space {space_code} has {space['live_bookings']} live booking(s)",
                code="space_in_use",
            )
        conn.execute("UPDATE hire_spaces SET status = ? WHERE id = ?", (status, int(space["id"])))
        audit.record(
            conn, actor, "hire.space_status", "hire_space", int(space["id"]), {"status": status}
        )
    return _space_view(conn, int(space["id"]))


def list_spaces(
    conn: sqlite3.Connection, *, venue_code: str | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    """List hire spaces, optionally filtered by venue or kind."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("hs.venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    if kind is not None:
        clauses.append("hs.kind = ?")
        params.append(_choice(kind, SPACE_KINDS, "kind"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT hs.id FROM hire_spaces hs {where} ORDER BY hs.venue_id, hs.code", params
    ).fetchall()
    return [_space_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- clients


def _client_view(conn: sqlite3.Connection, client_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*,
               (SELECT COUNT(*) FROM hire_bookings b WHERE b.client_id = c.id)
                   AS bookings,
               (SELECT COALESCE(SUM(b.total_cents), 0) FROM hire_bookings b
                 WHERE b.client_id = c.id AND b.status = 'completed')
                   AS completed_value_cents
          FROM hire_clients c WHERE c.id = ?
        """,
        (client_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"hire client #{client_id} not found", code="hire_client_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_client(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one hire client by code."""
    row = conn.execute(
        "SELECT id FROM hire_clients WHERE code = ?", (clean_code(code, "client code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"hire client {code} not found", code="hire_client_not_found")
    return _client_view(conn, int(row["id"]))


def add_client(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "company",
    email: str = "",
    phone: str = "",
    discount_bp: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Create a hire client with an optional standing discount."""
    _choice(kind, CLIENT_KINDS, "kind")
    client_code = clean_code(code, "client code")
    bounded_int(discount_bp, "discount", minimum=0, maximum=10_000)
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM hire_clients WHERE code = ?", (client_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(f"hire client {client_code} already exists", code="client_exists")
        cursor = conn.execute(
            "INSERT INTO hire_clients (code, name, kind, email, phone, discount_bp, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                client_code,
                clean_text(name, "name"),
                kind,
                clean_email(email) if email.strip() else "",
                clean_text(phone, "phone", max_length=40, allow_empty=True),
                discount_bp,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        client_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "hire.client_add", "hire_client", client_id, {"code": client_code}
        )
    return _client_view(conn, client_id)


def list_clients(conn: sqlite3.Connection, *, kind: str | None = None) -> list[dict[str, Any]]:
    """List hire clients, optionally filtered by kind."""
    params: list[Any] = []
    where = ""
    if kind is not None:
        where = "WHERE kind = ?"
        params.append(_choice(kind, CLIENT_KINDS, "kind"))
    rows = conn.execute(f"SELECT id FROM hire_clients {where} ORDER BY code", params).fetchall()
    return [_client_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- bookings


def _quote(
    space: dict[str, Any], client: dict[str, Any], starts: datetime, ends: datetime, basis: str
) -> tuple[int, int, int]:
    """Return (billable_units, gross_cents, discount_cents) for a window."""
    minutes = int((ends - starts).total_seconds() // 60)
    if basis == "hourly":
        rate = int(space["hourly_rate_cents"])
        if rate == 0:
            raise ValidationError("space has no hourly rate", code="no_rate")
        units = max(math.ceil(minutes / 60), int(space["min_hours"]))
    else:
        rate = int(space["day_rate_cents"])
        if rate == 0:
            raise ValidationError("space has no day rate", code="no_rate")
        units = max(math.ceil(minutes / DAY_MINUTES), 1)
    gross = units * rate
    discount = apply_bp(gross, int(client["discount_bp"]))
    return units, gross, discount


def _extras_total(conn: sqlite3.Connection, booking_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(quantity * unit_cents), 0) AS total"
        " FROM hire_extras WHERE booking_id = ?",
        (booking_id,),
    ).fetchone()
    return int(row["total"])


def _paid_total(conn: sqlite3.Connection, booking_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'refund' THEN -amount_cents"
        " ELSE amount_cents END), 0) AS paid FROM hire_payments WHERE booking_id = ?",
        (booking_id,),
    ).fetchone()
    return int(row["paid"])


def _recompute(conn: sqlite3.Connection, booking_id: int) -> None:
    """Refresh total and deposit-due from quote, discount and extras."""
    row = conn.execute(
        "SELECT gross_cents, discount_cents, deposit_bp FROM hire_bookings WHERE id = ?",
        (booking_id,),
    ).fetchone()
    total = int(row["gross_cents"]) - int(row["discount_cents"]) + _extras_total(conn, booking_id)
    deposit_due = apply_bp(total, int(row["deposit_bp"]))
    conn.execute(
        "UPDATE hire_bookings SET total_cents = ?, deposit_due_cents = ? WHERE id = ?",
        (total, deposit_due, booking_id),
    )


def _booking_view(conn: sqlite3.Connection, booking_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT b.*, hs.code AS space_code, v.code AS venue_code,
               c.code AS client_code, c.name AS client_name
          FROM hire_bookings b
          JOIN hire_spaces hs ON hs.id = b.space_id
          JOIN venues v ON v.id = hs.venue_id
          JOIN hire_clients c ON c.id = b.client_id
         WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"hire booking #{booking_id} not found", code="booking_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["extras_cents"] = _extras_total(conn, booking_id)
    result["paid_cents"] = _paid_total(conn, booking_id)
    result["balance_cents"] = int(result["total_cents"]) - int(result["paid_cents"])
    result["deposit_outstanding_cents"] = max(
        0, int(result["deposit_due_cents"]) - int(result["paid_cents"])
    )
    starts = parse_datetime(str(result["starts_at"]))
    ends = parse_datetime(str(result["ends_at"]))
    result["minutes"] = int((ends - starts).total_seconds() // 60)
    extras = conn.execute(
        "SELECT *, quantity * unit_cents AS line_total_cents FROM hire_extras"
        " WHERE booking_id = ? ORDER BY id",
        (booking_id,),
    ).fetchall()
    result["extras"] = rows_list(extras)
    payments = conn.execute(
        "SELECT * FROM hire_payments WHERE booking_id = ? ORDER BY paid_on, id",
        (booking_id,),
    ).fetchall()
    result["payments"] = rows_list(payments)
    return result


def get_booking(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one hire booking by code, with extras and payments."""
    row = conn.execute(
        "SELECT id FROM hire_bookings WHERE code = ?", (clean_code(code, "booking code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"hire booking {code} not found", code="booking_not_found")
    return _booking_view(conn, int(row["id"]))


def _check_conflicts(
    conn: sqlite3.Connection, booking: dict[str, Any], starts: datetime, ends: datetime
) -> None:
    """Refuse a live booking that clashes with bookings or performances."""
    space = _space_view(conn, int(booking["space_id"]))
    clash = conn.execute(
        "SELECT code FROM hire_bookings WHERE space_id = ? AND id != ?"
        " AND status IN ('provisional', 'confirmed')"
        " AND starts_at < ? AND ends_at > ? ORDER BY starts_at LIMIT 1",
        (
            int(booking["space_id"]),
            int(booking["id"]),
            format_datetime(ends),
            format_datetime(starts),
        ),
    ).fetchone()
    if clash is not None:
        raise ConflictError(
            f"space {space['code']} is already booked by {clash['code']} in that window",
            code="space_clash",
        )
    if space["stage_id"] is not None:
        performances = conn.execute(
            "SELECT p.starts_at, p.doors_minutes_before, p.status,"
            " pr.code AS production_code, pr.runtime_minutes"
            " FROM performances p JOIN productions pr ON pr.id = p.production_id"
            " WHERE p.stage_id = ? AND p.status IN ('scheduled', 'on_sale')"
            " AND p.starts_at >= ? AND p.starts_at <= ?",
            (
                int(space["stage_id"]),
                format_datetime(starts - timedelta(days=1)),
                format_datetime(ends + timedelta(days=1)),
            ),
        ).fetchall()
        for perf in performances:
            perf_start = parse_datetime(str(perf["starts_at"]))
            occupied_from = perf_start - timedelta(minutes=int(perf["doors_minutes_before"]))
            runtime = int(perf["runtime_minutes"]) or DEFAULT_RUNTIME_MINUTES
            occupied_until = perf_start + timedelta(minutes=runtime)
            if starts < occupied_until and occupied_from < ends:
                raise ConflictError(
                    f"stage is in use by {perf['production_code']} "
                    f"({format_datetime(occupied_from)} to {format_datetime(occupied_until)})",
                    code="performance_clash",
                )


def add_booking(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    space_code: str,
    client_code: str,
    title: str,
    starts_at: str,
    ends_at: str,
    attendees: int = 0,
    rate_basis: str = "hourly",
    deposit_bp: int = 2500,
    notes: str = "",
) -> dict[str, Any]:
    """Open a hire enquiry with a computed quote; it holds nothing yet."""
    _choice(rate_basis, RATE_BASES, "rate_basis")
    booking_code = clean_code(code, "booking code")
    bounded_int(attendees, "attendees", minimum=0, maximum=1_000_000)
    bounded_int(deposit_bp, "deposit", minimum=0, maximum=10_000)
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_window")
    with mutate(conn):
        space = get_space(conn, venue_code, space_code)
        if space["status"] != "active":
            raise StateError(f"hire space {space_code} is inactive", code="space_inactive")
        if int(space["capacity"]) > 0 and attendees > int(space["capacity"]):
            raise ConflictError(
                f"{attendees} attendees exceed space capacity {space['capacity']}",
                code="over_capacity",
            )
        client = get_client(conn, client_code)
        units, gross, discount = _quote(space, client, starts, ends, rate_basis)
        clash = conn.execute(
            "SELECT id FROM hire_bookings WHERE code = ?", (booking_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"hire booking {booking_code} already exists", code="booking_exists"
            )
        cursor = conn.execute(
            "INSERT INTO hire_bookings (code, space_id, client_id, title, starts_at, ends_at,"
            " attendees, rate_basis, billable_units, gross_cents, discount_cents,"
            " deposit_bp, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                booking_code,
                int(space["id"]),
                int(client["id"]),
                clean_text(title, "title"),
                format_datetime(starts),
                format_datetime(ends),
                attendees,
                rate_basis,
                units,
                gross,
                discount,
                deposit_bp,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        booking_id = int(cursor.lastrowid or 0)
        _recompute(conn, booking_id)
        audit.record(
            conn, actor, "hire.booking_add", "hire_booking", booking_id, {"code": booking_code}
        )
    return _booking_view(conn, booking_id)


def list_bookings(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    client_code: str | None = None,
    venue_code: str | None = None,
) -> list[dict[str, Any]]:
    """List hire bookings, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("b.status = ?")
        params.append(_choice(status, BOOKING_STATUSES, "status"))
    if client_code is not None:
        clauses.append("b.client_id = ?")
        params.append(int(get_client(conn, client_code)["id"]))
    if venue_code is not None:
        clauses.append("hs.venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT b.id FROM hire_bookings b JOIN hire_spaces hs ON hs.id = b.space_id"
        f" {where} ORDER BY b.starts_at, b.code",
        params,
    ).fetchall()
    return [_booking_view(conn, int(row["id"])) for row in rows]


def _cancellation_fee_bp(notice: timedelta) -> int:
    if notice >= timedelta(days=30):
        return 0
    if notice >= timedelta(days=14):
        return 2500
    if notice >= timedelta(days=7):
        return 5000
    return 10_000


def set_booking_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    as_of: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Move a booking through its lifecycle, enforcing each gate."""
    _choice(status, BOOKING_STATUSES, "status")
    with mutate(conn):
        booking = get_booking(conn, code)
        current = str(booking["status"])
        allowed: dict[str, tuple[str, ...]] = {
            "enquiry": ("provisional", "cancelled"),
            "provisional": ("confirmed", "cancelled"),
            "confirmed": ("completed", "cancelled"),
            "completed": (),
            "cancelled": (),
        }
        if status not in allowed[current]:
            raise StateError(
                f"booking {code} is {current}; cannot become {status}", code="bad_transition"
            )
        starts = parse_datetime(str(booking["starts_at"]))
        ends = parse_datetime(str(booking["ends_at"]))
        moment = parse_datetime(as_of, "as_of") if as_of else None
        if status in LIVE_STATUSES:
            _check_conflicts(conn, booking, starts, ends)
            venue = venues.get_venue(conn, str(booking["venue_code"]))
            if venue["status"] == "closed":
                raise StateError(f"venue {booking['venue_code']} is closed", code="venue_closed")
        if status == "confirmed" and int(booking["deposit_outstanding_cents"]) > 0:
            raise StateError(
                "deposit is not paid in full; booking cannot confirm",
                code="deposit_unpaid",
            )
        if status == "completed":
            if moment is None:
                raise ValidationError("completing a booking needs --as-of", code="as_of_required")
            if moment < ends:
                raise StateError("booking has not finished yet", code="not_finished")
            if int(booking["balance_cents"]) > 0:
                raise StateError(
                    "booking is not paid in full; cannot complete", code="balance_outstanding"
                )
        fee_cents = int(booking["cancellation_fee_cents"])
        refund_due = int(booking["refund_due_cents"])
        cancel_reason = str(booking["cancellation_reason"])
        if status == "cancelled":
            cancel_reason = clean_text(reason, "reason")
            if moment is None:
                raise ValidationError("cancelling a booking needs --as-of", code="as_of_required")
            if current == "enquiry":
                fee_cents = 0
            else:
                fee_cents = apply_bp(
                    int(booking["total_cents"]), _cancellation_fee_bp(starts - moment)
                )
            refund_due = max(0, int(booking["paid_cents"]) - fee_cents)
        conn.execute(
            "UPDATE hire_bookings SET status = ?, cancellation_fee_cents = ?,"
            " refund_due_cents = ?, cancellation_reason = ? WHERE id = ?",
            (status, fee_cents, refund_due, cancel_reason, int(booking["id"])),
        )
        audit.record(
            conn,
            actor,
            "hire.booking_status",
            "hire_booking",
            int(booking["id"]),
            {"from": current, "to": status, "fee_cents": fee_cents},
        )
    return _booking_view(conn, int(booking["id"]))


# ------------------------------------------------------------------ extras


def add_extra(
    conn: sqlite3.Connection,
    actor: str,
    booking_code: str,
    *,
    kind: str,
    description: str,
    quantity: int = 1,
    unit_cents: int,
) -> dict[str, Any]:
    """Add a charged extra to a live booking and refresh its total."""
    _choice(kind, EXTRA_KINDS, "kind")
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    bounded_int(unit_cents, "unit price", minimum=0, maximum=100_000_000)
    with mutate(conn):
        booking = get_booking(conn, booking_code)
        if booking["status"] in ("completed", "cancelled"):
            raise StateError(
                f"booking {booking_code} is {booking['status']}; extras are closed",
                code="booking_closed",
            )
        cursor = conn.execute(
            "INSERT INTO hire_extras (booking_id, kind, description, quantity, unit_cents)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                int(booking["id"]),
                kind,
                clean_text(description, "description"),
                quantity,
                unit_cents,
            ),
        )
        _recompute(conn, int(booking["id"]))
        audit.record(
            conn,
            actor,
            "hire.extra_add",
            "hire_booking",
            int(booking["id"]),
            {"extra_id": int(cursor.lastrowid or 0), "kind": kind},
        )
    return _booking_view(conn, int(booking["id"]))


def remove_extra(
    conn: sqlite3.Connection, actor: str, booking_code: str, extra_id: int
) -> dict[str, Any]:
    """Remove an extra from a live booking and refresh its total."""
    with mutate(conn):
        booking = get_booking(conn, booking_code)
        if booking["status"] in ("completed", "cancelled"):
            raise StateError(
                f"booking {booking_code} is {booking['status']}; extras are closed",
                code="booking_closed",
            )
        cursor = conn.execute(
            "DELETE FROM hire_extras WHERE id = ? AND booking_id = ?",
            (extra_id, int(booking["id"])),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"extra #{extra_id} not found on booking {booking_code}",
                code="extra_not_found",
            )
        _recompute(conn, int(booking["id"]))
        audit.record(
            conn,
            actor,
            "hire.extra_remove",
            "hire_booking",
            int(booking["id"]),
            {"extra_id": extra_id},
        )
    return _booking_view(conn, int(booking["id"]))


# ---------------------------------------------------------------- payments


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    booking_code: str,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "card",
    reference: str = "",
    refund: bool = False,
) -> dict[str, Any]:
    """Take a deposit/balance payment, or refund money already taken."""
    _choice(method, PAYMENT_METHODS, "method")
    bounded_int(amount_cents, "amount", minimum=1, maximum=1_000_000_000)
    day = parse_date(paid_on, "paid_on")
    with mutate(conn):
        booking = get_booking(conn, booking_code)
        if booking["status"] == "cancelled" and not refund:
            raise StateError("a cancelled booking takes no payments", code="booking_closed")
        if refund:
            if amount_cents > int(booking["paid_cents"]):
                raise ConflictError(
                    "refund exceeds money taken for this booking", code="refund_too_large"
                )
            kind = "refund"
        else:
            if amount_cents > int(booking["balance_cents"]):
                raise ConflictError("payment exceeds the outstanding balance", code="overpayment")
            kind = (
                "deposit"
                if int(booking["paid_cents"]) < int(booking["deposit_due_cents"])
                else "balance"
            )
        conn.execute(
            "INSERT INTO hire_payments (booking_id, kind, paid_on, amount_cents, method,"
            " reference) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(booking["id"]),
                kind,
                day.isoformat(),
                amount_cents,
                method,
                clean_text(reference, "reference", max_length=100, allow_empty=True),
            ),
        )
        if refund and booking["status"] == "cancelled":
            conn.execute(
                "UPDATE hire_bookings SET refund_due_cents = MAX(0, refund_due_cents - ?)"
                " WHERE id = ?",
                (amount_cents, int(booking["id"])),
            )
        audit.record(
            conn,
            actor,
            "hire.refund" if refund else "hire.payment",
            "hire_booking",
            int(booking["id"]),
            {"amount_cents": amount_cents, "kind": kind},
        )
    return _booking_view(conn, int(booking["id"]))


# ----------------------------------------------------------------- reports


def utilisation_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Booked hours, bookings and revenue per space over a window."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until must not be before since", code="bad_window")
    rows = conn.execute(
        """
        SELECT hs.code AS space_code, v.code AS venue_code, hs.kind,
               COUNT(b.id) AS bookings,
               COALESCE(SUM((julianday(b.ends_at) - julianday(b.starts_at)) * 24), 0)
                   AS booked_hours,
               COALESCE(SUM(b.total_cents), 0) AS revenue_cents
          FROM hire_spaces hs
          JOIN venues v ON v.id = hs.venue_id
          LEFT JOIN hire_bookings b
            ON b.space_id = hs.id
           AND b.status IN ('provisional', 'confirmed', 'completed')
           AND date(b.starts_at) BETWEEN ? AND ?
         GROUP BY hs.id
         ORDER BY revenue_cents DESC, hs.code
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    spaces = rows_list(rows)
    for space in spaces:
        space["booked_hours"] = round(float(space["booked_hours"]), 2)
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "spaces": spaces,
        "total_bookings": sum(int(s["bookings"]) for s in spaces),
        "total_revenue_cents": sum(int(s["revenue_cents"]) for s in spaces),
    }


def outstanding_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Live bookings still owing money, soonest first."""
    rows = conn.execute(
        "SELECT id FROM hire_bookings WHERE status IN ('provisional', 'confirmed')"
        " ORDER BY starts_at, code"
    ).fetchall()
    owing = [
        booking
        for booking in (_booking_view(conn, int(row["id"])) for row in rows)
        if int(booking["balance_cents"]) > 0
    ]
    return {
        "bookings": owing,
        "total_outstanding_cents": sum(int(b["balance_cents"]) for b in owing),
        "deposit_outstanding_cents": sum(int(b["deposit_outstanding_cents"]) for b in owing),
    }


def upcoming_report(conn: sqlite3.Connection, *, as_of: str, days: int = 30) -> dict[str, Any]:
    """Provisional and confirmed bookings starting in the next window."""
    moment = parse_datetime(as_of, "as_of")
    bounded_int(days, "days", minimum=1, maximum=365)
    rows = conn.execute(
        "SELECT id FROM hire_bookings WHERE status IN ('provisional', 'confirmed')"
        " AND starts_at >= ? AND starts_at < ? ORDER BY starts_at, code",
        (format_datetime(moment), format_datetime(moment + timedelta(days=days))),
    ).fetchall()
    bookings = [_booking_view(conn, int(row["id"])) for row in rows]
    return {
        "as_of": format_datetime(moment),
        "days": days,
        "bookings": bookings,
        "expected_revenue_cents": sum(int(b["total_cents"]) for b in bookings),
    }
