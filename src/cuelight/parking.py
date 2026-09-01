"""Venue car-park operations: permits, sessions, enforcement, EV.

A **car park** sits at one venue with capacity split by bay type
(standard, accessible, EV, coach, staff) and a tariff in integer USD
cents: an hourly rate, a daily cap, an event flat rate, a grace
period and a maximum stay. A **permit** binds one vehicle plate to
one car park for a validity window -- one live permit per plate --
and carries a discount; accessible and staff bays are only open to
the permit kinds entitled to them.

A **parking session** opens at entry, when the bay-type capacity is
checked against the sessions already open, and closes at exit, when
the charge is computed from the tariff: free inside grace, hourly
rounded up and capped per day, the event flat rate replacing the
hourly charge for the first twelve hours, then the permit discount.
Stays beyond the maximum stay are flagged as overstays. An **EV
charging session** hangs off an EV-bay session: energy is priced per
kWh and idle fees accrue per minute once charging has completed and
the grace for unplugging has passed; the car cannot leave while a
charge is unfinished.

**Enforcement notices** price overstays, missing permits, accessible
misuse and unpaid parking on a fixed fine scale, halve for payment
within fourteen days, accept appeals within twenty-eight, and double
when escalated after the deadline. Reports cover occupancy by bay
type, revenue by tariff and permit, the enforcement pipeline, and a
digest. Money is integer USD cents throughout.
"""

from __future__ import annotations

import math
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, venues
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
)

BAY_TYPES = ("standard", "accessible", "ev", "coach", "staff")
LOT_STATUSES = ("open", "closed")
PERMIT_KINDS = ("staff", "artist", "visitor", "accessible")
PERMIT_STATUSES = ("active", "suspended", "revoked")
PERMIT_BAYS: dict[str, tuple[str, ...]] = {
    "staff": ("staff", "standard", "ev"),
    "artist": ("staff", "standard", "ev"),
    "visitor": ("standard", "ev", "coach"),
    "accessible": ("accessible", "standard", "ev"),
}
PERMIT_DEFAULT_DISCOUNT_BP = {
    "staff": 10_000,
    "artist": 10_000,
    "visitor": 5_000,
    "accessible": 10_000,
}
SESSION_STATUSES = ("open", "closed", "void")
TARIFF_KINDS = ("grace", "hourly", "daily_cap", "event", "permit")
PAYMENT_STATUSES = ("unpaid", "paid", "waived")
NOTICE_KINDS = ("overstay", "no_permit", "accessible_misuse", "unpaid")
NOTICE_STATUSES = ("issued", "appealed", "upheld", "cancelled", "paid", "escalated")
NOTICE_FINES_CENTS = {
    "overstay": 5_000,
    "no_permit": 7_000,
    "accessible_misuse": 15_000,
    "unpaid": 6_000,
}
EARLY_PAYMENT_DAYS = 14
APPEAL_DAYS = 28
EVENT_FLAT_MINUTES = 720
EV_STATUSES = ("charging", "completed", "finished")
_PLATE_RE = re.compile(r"^[A-Z0-9]{2,12}$")
_KWH_RE = re.compile(r"^(\d+)(?:\.(\d{1,3}))?$")


def clean_plate(value: str) -> str:
    """Normalise a vehicle plate: upper case, no spaces or hyphens."""
    plate = re.sub(r"[\s-]", "", value.strip().upper())
    if not _PLATE_RE.match(plate):
        raise ValidationError("plate must be 2-12 letters and digits", code="bad_plate")
    return plate


def parse_kwh_milli(value: str) -> int:
    """Parse a kWh amount into integer milli-kWh (``12.5`` -> 12500)."""
    match = _KWH_RE.match(value.strip())
    if match is None:
        raise ValidationError("kwh must be a non-negative amount like 12 or 12.5", code="bad_kwh")
    whole = int(match.group(1)) * 1000
    frac = match.group(2)
    return whole + (int(frac.ljust(3, "0")) if frac else 0)


def format_kwh(kwh_milli: int) -> str:
    """Render milli-kWh as a kWh string with three decimals trimmed."""
    text = f"{kwh_milli // 1000}.{kwh_milli % 1000:03d}".rstrip("0").rstrip(".")
    return f"{text} kWh"


def compute_charge(
    lot: dict[str, Any],
    entered: datetime,
    exited: datetime,
    *,
    event: bool = False,
    discount_bp: int = 0,
) -> dict[str, Any]:
    """Price one stay from a car park's tariff.

    Free inside the grace period; otherwise hourly rounded up to the
    next hour and capped per 24-hour block by the daily cap. The
    event flat rate replaces the hourly charge for the first twelve
    hours, with capped hourly charges beyond. The permit discount
    applies last, in basis points.
    """
    minutes = int((exited - entered).total_seconds() // 60)
    if minutes <= 0:
        raise ValidationError("exited_at must fall after entered_at", code="bad_session_times")
    bounded_int(discount_bp, "discount_bp", minimum=0, maximum=10_000)
    hourly = int(lot["hourly_cents"])
    cap = int(lot["daily_cap_cents"])
    grace = int(lot["grace_minutes"])
    max_stay = int(lot["max_stay_minutes"])
    overstay = max_stay > 0 and minutes > max_stay
    if minutes <= grace:
        gross, kind = 0, "grace"
    elif event and int(lot["event_flat_cents"]) > 0:
        gross = int(lot["event_flat_cents"])
        if minutes > EVENT_FLAT_MINUTES:
            extra = math.ceil((minutes - EVENT_FLAT_MINUTES) / 60) * hourly
            gross += min(extra, cap) if cap > 0 else extra
        kind = "event"
    else:
        uncapped = math.ceil(minutes / 60) * hourly
        days, remainder = divmod(minutes, 1440)
        remainder_charge = math.ceil(remainder / 60) * hourly if remainder else 0
        if cap > 0:
            gross = days * cap + min(remainder_charge, cap)
        else:
            gross = days * 24 * hourly + remainder_charge
        kind = "daily_cap" if cap > 0 and gross < uncapped else "hourly"
    discount = apply_bp(gross, discount_bp)
    charge = gross - discount
    if charge == 0 and gross > 0 and discount_bp > 0:
        kind = "permit"
    return {
        "minutes": minutes,
        "tariff_kind": kind,
        "gross_cents": gross,
        "discount_bp": discount_bp,
        "discount_cents": discount,
        "charge_cents": charge,
        "overstay": overstay,
    }


# ----------------------------------------------------------------- fetchers


def _lot_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT l.*, v.code AS venue_code, v.status AS venue_status,"
        " (SELECT COALESCE(SUM(capacity), 0) FROM parking_capacities c"
        "   WHERE c.lot_id = l.id) AS total_capacity,"
        " (SELECT COUNT(*) FROM parking_sessions s"
        "   WHERE s.lot_id = l.id AND s.status = 'open') AS open_sessions"
        " FROM parking_lots l JOIN venues v ON v.id = l.venue_id"
        " WHERE l.code = ?",
        (clean_code(code, "car park code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"car park {code} not found", code="lot_not_found")
    return dict(row)


def _permit_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, l.code AS lot_code FROM parking_permits p"
        " JOIN parking_lots l ON l.id = p.lot_id WHERE p.code = ?",
        (clean_code(code, "permit code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"permit {code} not found", code="permit_not_found")
    return dict(row)


def _session_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, l.code AS lot_code, l.name AS lot_name,"
        " p.code AS permit_code, p.kind AS permit_kind,"
        " (SELECT COUNT(*) FROM parking_notices n"
        "   WHERE n.session_id = s.id) AS notices,"
        " (SELECT COALESCE(SUM(total_cents), 0) FROM ev_charging e"
        "   WHERE e.session_id = s.id AND e.status = 'finished') AS ev_total_cents"
        " FROM parking_sessions s JOIN parking_lots l ON l.id = s.lot_id"
        " LEFT JOIN parking_permits p ON p.id = s.permit_id"
        " WHERE s.code = ?",
        (clean_code(code, "session code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"parking session {code} not found", code="session_not_found")
    return dict(row)


def _notice_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT n.*, l.code AS lot_code, s.code AS session_code"
        " FROM parking_notices n JOIN parking_lots l ON l.id = n.lot_id"
        " LEFT JOIN parking_sessions s ON s.id = n.session_id"
        " WHERE n.code = ?",
        (clean_code(code, "notice code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"notice {code} not found", code="notice_not_found")
    return dict(row)


def _ev_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, s.code AS session_code, s.plate, l.code AS lot_code"
        " FROM ev_charging e JOIN parking_sessions s ON s.id = e.session_id"
        " JOIN parking_lots l ON l.id = s.lot_id WHERE e.code = ?",
        (clean_code(code, "charging code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"EV charging {code} not found", code="ev_not_found")
    return dict(row)


def _capacities(conn: sqlite3.Connection, lot_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT bay_type, capacity FROM parking_capacities WHERE lot_id = ?",
        (lot_id,),
    ).fetchall()
    found = {str(row["bay_type"]): int(row["capacity"]) for row in rows}
    return {bay: found.get(bay, 0) for bay in BAY_TYPES}


def _open_counts(conn: sqlite3.Connection, lot_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT bay_type, COUNT(*) AS n FROM parking_sessions"
        " WHERE lot_id = ? AND status = 'open' GROUP BY bay_type",
        (lot_id,),
    ).fetchall()
    found = {str(row["bay_type"]): int(row["n"]) for row in rows}
    return {bay: found.get(bay, 0) for bay in BAY_TYPES}


def _permit_covering(
    conn: sqlite3.Connection, lot_id: int, plate: str, on: date
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT p.*, l.code AS lot_code FROM parking_permits p"
        " JOIN parking_lots l ON l.id = p.lot_id"
        " WHERE p.lot_id = ? AND p.plate = ? AND p.status = 'active'"
        " AND p.valid_from_on <= ? AND p.valid_until_on >= ?",
        (lot_id, plate, on.isoformat(), on.isoformat()),
    ).fetchone()
    return dict(row) if row is not None else None


# ---------------------------------------------------------------- car parks


def create_lot(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    name: str,
    capacities: dict[str, int],
    hourly_cents: int,
    daily_cap_cents: int = 0,
    event_flat_cents: int = 0,
    grace_minutes: int = 15,
    max_stay_minutes: int = 0,
    ev_price_cents: int = 0,
    idle_fee_cents_per_minute: int = 0,
    idle_grace_minutes: int = 15,
    notes: str = "",
) -> dict[str, Any]:
    """Register a car park at a venue with bay capacities and a tariff."""
    actor = require_actor(actor)
    lot_code = clean_code(code, "car park code")
    for bay, capacity in capacities.items():
        choice(bay, BAY_TYPES, "bay_type")
        bounded_int(capacity, f"{bay} capacity", minimum=0, maximum=100_000)
    if sum(capacities.values()) <= 0:
        raise ValidationError("a car park needs at least one bay", code="no_bays")
    bounded_cents(hourly_cents, "hourly_cents", maximum=1_000_000)
    bounded_cents(daily_cap_cents, "daily_cap_cents", maximum=10_000_000)
    bounded_cents(event_flat_cents, "event_flat_cents", maximum=10_000_000)
    bounded_cents(ev_price_cents, "ev_price_cents", maximum=1_000_000)
    bounded_cents(idle_fee_cents_per_minute, "idle_fee_cents_per_minute", maximum=100_000)
    bounded_int(grace_minutes, "grace_minutes", minimum=0, maximum=1440)
    bounded_int(max_stay_minutes, "max_stay_minutes", minimum=0, maximum=525_600)
    bounded_int(idle_grace_minutes, "idle_grace_minutes", minimum=0, maximum=1440)
    if capacities.get("ev", 0) > 0 and ev_price_cents <= 0:
        raise ValidationError("EV bays need a per-kWh price", code="ev_price_required")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        if conn.execute("SELECT id FROM parking_lots WHERE code = ?", (lot_code,)).fetchone():
            raise ConflictError(f"car park {lot_code} already exists", code="lot_exists")
        cursor = conn.execute(
            "INSERT INTO parking_lots (code, venue_id, name, hourly_cents,"
            " daily_cap_cents, event_flat_cents, grace_minutes, max_stay_minutes,"
            " ev_price_cents, idle_fee_cents_per_minute, idle_grace_minutes, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lot_code,
                venue["id"],
                clean_text(name, "name"),
                hourly_cents,
                daily_cap_cents,
                event_flat_cents,
                grace_minutes,
                max_stay_minutes,
                ev_price_cents,
                idle_fee_cents_per_minute,
                idle_grace_minutes,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        lot_id = int(cursor.lastrowid or 0)
        for bay in BAY_TYPES:
            conn.execute(
                "INSERT INTO parking_capacities (lot_id, bay_type, capacity)" " VALUES (?, ?, ?)",
                (lot_id, bay, capacities.get(bay, 0)),
            )
        audit.record(
            conn,
            actor,
            "parking.lot_create",
            "parking_lot",
            lot_id,
            {"code": lot_code, "venue": venue["code"], "capacities": capacities},
        )
    return get_lot(conn, lot_code)


def get_lot(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One car park with capacities and live occupancy by bay type."""
    lot = _lot_record(conn, code)
    capacities = _capacities(conn, int(lot["id"]))
    open_counts = _open_counts(conn, int(lot["id"]))
    lot["capacities"] = capacities
    lot["occupancy"] = {
        bay: {
            "capacity": capacities[bay],
            "open": open_counts[bay],
            "free": capacities[bay] - open_counts[bay],
            "occupancy_bp": (
                open_counts[bay] * 10_000 // capacities[bay] if capacities[bay] else 0
            ),
        }
        for bay in BAY_TYPES
    }
    return lot


def list_lots(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Car parks in name order, optionally filtered."""
    if status is not None:
        choice(status, LOT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM parking_lots {where} ORDER BY name, code", params
    ).fetchall()
    return [get_lot(conn, str(row["code"])) for row in rows]


def set_lot_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Open or close a car park; closing needs no cars inside."""
    actor = require_actor(actor)
    choice(status, LOT_STATUSES, "status")
    with mutate(conn):
        lot = _lot_record(conn, code)
        if status == lot["status"]:
            raise StateError(f"car park {lot['code']} is already {status}", code="no_transition")
        if status == "closed" and int(lot["open_sessions"]) > 0:
            raise StateError(
                f"{lot['open_sessions']} session(s) are still open in {lot['code']}",
                code="lot_has_open_sessions",
            )
        conn.execute("UPDATE parking_lots SET status = ? WHERE id = ?", (status, lot["id"]))
        audit.record(
            conn,
            actor,
            "parking.lot_status",
            "parking_lot",
            int(lot["id"]),
            {"code": lot["code"], "from": lot["status"], "to": status, "reason": reason},
        )
    return get_lot(conn, code)


def set_capacity(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    bay_type: str,
    capacity: int,
) -> dict[str, Any]:
    """Resize one bay type, never below the cars already in it."""
    actor = require_actor(actor)
    choice(bay_type, BAY_TYPES, "bay_type")
    bounded_int(capacity, "capacity", minimum=0, maximum=100_000)
    with mutate(conn):
        lot = _lot_record(conn, code)
        open_now = _open_counts(conn, int(lot["id"]))[bay_type]
        if capacity < open_now:
            raise ConflictError(
                f"{open_now} {bay_type} session(s) are open; capacity cannot"
                f" fall to {capacity}",
                code="capacity_below_occupancy",
            )
        conn.execute(
            "UPDATE parking_capacities SET capacity = ?" " WHERE lot_id = ? AND bay_type = ?",
            (capacity, lot["id"], bay_type),
        )
        audit.record(
            conn,
            actor,
            "parking.lot_capacity",
            "parking_lot",
            int(lot["id"]),
            {"code": lot["code"], "bay_type": bay_type, "capacity": capacity},
        )
    return get_lot(conn, code)


# ------------------------------------------------------------------ permits


def _check_permit_overlap(
    conn: sqlite3.Connection,
    plate: str,
    valid_from: date,
    valid_until: date,
) -> None:
    rows = conn.execute(
        "SELECT code, valid_from_on, valid_until_on FROM parking_permits"
        " WHERE plate = ? AND status IN ('active', 'suspended')",
        (plate,),
    ).fetchall()
    for row in rows:
        other_from = parse_date(str(row["valid_from_on"]), "valid_from_on")
        other_until = parse_date(str(row["valid_until_on"]), "valid_until_on")
        if valid_from <= other_until and other_from <= valid_until:
            raise ConflictError(
                f"plate {plate} already holds permit {row['code']}"
                f" ({row['valid_from_on']} to {row['valid_until_on']})",
                code="permit_plate_exists",
            )


def create_permit(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    lot_code: str,
    plate: str,
    holder_name: str,
    kind: str,
    valid_from_on: str,
    valid_until_on: str,
    discount_bp: int | None = None,
    price_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Issue a permit: one live permit per plate, bay kinds by kind."""
    actor = require_actor(actor)
    permit_code = clean_code(code, "permit code")
    choice(kind, PERMIT_KINDS, "kind")
    clean = clean_plate(plate)
    valid_from = parse_date(valid_from_on, "valid_from_on")
    valid_until = parse_date(valid_until_on, "valid_until_on")
    if valid_until < valid_from:
        raise ValidationError(
            "valid_until_on must not precede valid_from_on", code="bad_permit_dates"
        )
    if (valid_until - valid_from).days > 366:
        raise ValidationError(
            "a permit may run at most a year; renew it instead", code="permit_too_long"
        )
    discount = PERMIT_DEFAULT_DISCOUNT_BP[kind] if discount_bp is None else discount_bp
    bounded_int(discount, "discount_bp", minimum=0, maximum=10_000)
    bounded_cents(price_cents, "price_cents", maximum=10_000_000)
    with mutate(conn):
        lot = _lot_record(conn, lot_code)
        if conn.execute("SELECT id FROM parking_permits WHERE code = ?", (permit_code,)).fetchone():
            raise ConflictError(f"permit {permit_code} already exists", code="permit_exists")
        _check_permit_overlap(conn, clean, valid_from, valid_until)
        cursor = conn.execute(
            "INSERT INTO parking_permits (code, lot_id, plate, holder_name, kind,"
            " valid_from_on, valid_until_on, discount_bp, price_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                permit_code,
                lot["id"],
                clean,
                clean_text(holder_name, "holder_name"),
                kind,
                valid_from.isoformat(),
                valid_until.isoformat(),
                discount,
                price_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "parking.permit_create",
            "parking_permit",
            int(cursor.lastrowid or 0),
            {
                "code": permit_code,
                "lot": lot["code"],
                "plate": clean,
                "kind": kind,
                "discount_bp": discount,
            },
        )
    return get_permit(conn, permit_code)


def get_permit(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One permit with its entitled bay types."""
    permit = _permit_record(conn, code)
    permit["entitled_bays"] = list(PERMIT_BAYS[str(permit["kind"])])
    if as_of is not None:
        on = parse_date(as_of, "as_of")
        permit["valid_on_as_of"] = permit["status"] == "active" and parse_date(
            str(permit["valid_from_on"]), "valid_from_on"
        ) <= on <= parse_date(str(permit["valid_until_on"]), "valid_until_on")
        permit["days_left"] = (
            parse_date(str(permit["valid_until_on"]), "valid_until_on") - on
        ).days
    return permit


def list_permits(
    conn: sqlite3.Connection,
    *,
    lot_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    plate: str | None = None,
) -> list[dict[str, Any]]:
    """Permits in expiry order, optionally filtered."""
    if kind is not None:
        choice(kind, PERMIT_KINDS, "kind")
    if status is not None:
        choice(status, PERMIT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if lot_code is not None:
        clauses.append("lot_id = ?")
        params.append(_lot_record(conn, lot_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if plate is not None:
        clauses.append("plate = ?")
        params.append(clean_plate(plate))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM parking_permits {where}" " ORDER BY valid_until_on, code",
        params,
    ).fetchall()
    return [get_permit(conn, str(row["code"])) for row in rows]


def set_permit_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Suspend, reinstate or revoke a permit."""
    actor = require_actor(actor)
    choice(status, PERMIT_STATUSES, "status")
    with mutate(conn):
        permit = _permit_record(conn, code)
        if permit["status"] == "revoked":
            raise StateError(f"permit {permit['code']} is revoked", code="permit_revoked")
        if status == permit["status"]:
            raise StateError(f"permit {permit['code']} is already {status}", code="no_transition")
        if status == "revoked" and not reason.strip():
            raise ValidationError("revoking a permit needs a reason", code="reason_required")
        conn.execute("UPDATE parking_permits SET status = ? WHERE id = ?", (status, permit["id"]))
        audit.record(
            conn,
            actor,
            "parking.permit_status",
            "parking_permit",
            int(permit["id"]),
            {
                "code": permit["code"],
                "from": permit["status"],
                "to": status,
                "reason": reason,
            },
        )
    return get_permit(conn, code)


def renew_permit(
    conn: sqlite3.Connection, actor: str, code: str, *, new_valid_until_on: str
) -> dict[str, Any]:
    """Extend an active permit's validity, within a year of its start."""
    actor = require_actor(actor)
    with mutate(conn):
        permit = _permit_record(conn, code)
        if permit["status"] != "active":
            raise StateError(
                f"permit {permit['code']} is {permit['status']}", code="permit_not_active"
            )
        valid_from = parse_date(str(permit["valid_from_on"]), "valid_from_on")
        current_until = parse_date(str(permit["valid_until_on"]), "valid_until_on")
        new_until = parse_date(new_valid_until_on, "new_valid_until_on")
        if new_until <= current_until:
            raise ValidationError(
                "new_valid_until_on must fall after the current expiry",
                code="bad_permit_dates",
            )
        if (new_until - valid_from).days > 366:
            raise ValidationError(
                "a permit may run at most a year from its start", code="permit_too_long"
            )
        rows = conn.execute(
            "SELECT code, valid_from_on, valid_until_on FROM parking_permits"
            " WHERE plate = ? AND status IN ('active', 'suspended') AND id <> ?",
            (permit["plate"], permit["id"]),
        ).fetchall()
        for row in rows:
            other_from = parse_date(str(row["valid_from_on"]), "valid_from_on")
            other_until = parse_date(str(row["valid_until_on"]), "valid_until_on")
            if valid_from <= other_until and other_from <= new_until:
                raise ConflictError(
                    f"plate {permit['plate']} already holds permit {row['code']}",
                    code="permit_plate_exists",
                )
        conn.execute(
            "UPDATE parking_permits SET valid_until_on = ? WHERE id = ?",
            (new_until.isoformat(), permit["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.permit_renew",
            "parking_permit",
            int(permit["id"]),
            {"code": permit["code"], "valid_until_on": new_until.isoformat()},
        )
    return get_permit(conn, code)


# ----------------------------------------------------------------- sessions


def enter_session(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    lot_code: str,
    plate: str,
    entered_at: str,
    bay_type: str = "standard",
    permit_code: str | None = None,
    event: bool = False,
    event_name: str = "",
) -> dict[str, Any]:
    """Open a parking session, checking capacity and bay entitlement.

    The bay type must have a free bay, accessible and staff bays need
    an entitled permit covering the entry date, and one plate may be
    inside a car park only once. A covering permit is found by plate
    when not named, and its discount snapshots onto the session.
    """
    actor = require_actor(actor)
    session_code = clean_code(code, "session code")
    choice(bay_type, BAY_TYPES, "bay_type")
    clean = clean_plate(plate)
    entered = parse_datetime(entered_at, "entered_at")
    with mutate(conn):
        lot = _lot_record(conn, lot_code)
        if lot["status"] != "open":
            raise StateError(f"car park {lot['code']} is closed", code="lot_closed")
        permit: dict[str, Any] | None = None
        if permit_code is not None:
            permit = _permit_record(conn, permit_code)
            if int(permit["lot_id"]) != int(lot["id"]):
                raise ConflictError(
                    f"permit {permit['code']} belongs to {permit['lot_code']},"
                    f" not {lot['code']}",
                    code="permit_wrong_lot",
                )
            if permit["plate"] != clean:
                raise ConflictError(
                    f"permit {permit['code']} is for plate {permit['plate']}, not {clean}",
                    code="permit_plate_mismatch",
                )
            if permit["status"] != "active":
                raise StateError(
                    f"permit {permit['code']} is {permit['status']}",
                    code="permit_not_active",
                )
            if not (
                parse_date(str(permit["valid_from_on"]), "valid_from_on")
                <= entered.date()
                <= parse_date(str(permit["valid_until_on"]), "valid_until_on")
            ):
                raise ConflictError(
                    f"permit {permit['code']} does not cover {entered.date().isoformat()}",
                    code="permit_not_valid",
                )
        else:
            permit = _permit_covering(conn, int(lot["id"]), clean, entered.date())
        if bay_type == "accessible" and (permit is None or permit["kind"] != "accessible"):
            raise ConflictError(
                "accessible bays need an accessible permit covering the entry date",
                code="accessible_permit_required",
            )
        if bay_type == "staff" and (permit is None or permit["kind"] not in ("staff", "artist")):
            raise ConflictError(
                "staff bays need a staff or artist permit covering the entry date",
                code="staff_permit_required",
            )
        if permit is not None and bay_type not in PERMIT_BAYS[str(permit["kind"])]:
            raise ConflictError(
                f"a {permit['kind']} permit does not entitle plate {clean}" f" to a {bay_type} bay",
                code="permit_bay_not_entitled",
            )
        capacities = _capacities(conn, int(lot["id"]))
        if capacities[bay_type] <= 0:
            raise ConflictError(
                f"car park {lot['code']} has no {bay_type} bays", code="no_bays_of_type"
            )
        if conn.execute(
            "SELECT id FROM parking_sessions WHERE code = ?", (session_code,)
        ).fetchone():
            raise ConflictError(f"session {session_code} already exists", code="session_exists")
        inside = conn.execute(
            "SELECT code FROM parking_sessions WHERE lot_id = ? AND plate = ?"
            " AND status = 'open'",
            (lot["id"], clean),
        ).fetchone()
        if inside is not None:
            raise ConflictError(
                f"plate {clean} is already inside {lot['code']} as {inside['code']}",
                code="plate_already_inside",
            )
        open_now = _open_counts(conn, int(lot["id"]))[bay_type]
        if open_now >= capacities[bay_type]:
            raise ConflictError(
                f"all {capacities[bay_type]} {bay_type} bay(s) in {lot['code']}" " are occupied",
                code="bay_type_full",
            )
        cursor = conn.execute(
            "INSERT INTO parking_sessions (code, lot_id, plate, bay_type, permit_id,"
            " discount_bp, entered_at, event, event_name)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_code,
                lot["id"],
                clean,
                bay_type,
                None if permit is None else permit["id"],
                0 if permit is None else int(permit["discount_bp"]),
                format_datetime(entered),
                1 if event else 0,
                clean_text(event_name, "event_name", allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "parking.session_enter",
            "parking_session",
            int(cursor.lastrowid or 0),
            {
                "code": session_code,
                "lot": lot["code"],
                "plate": clean,
                "bay_type": bay_type,
                "permit": None if permit is None else permit["code"],
            },
        )
    return get_session(conn, session_code)


def get_session(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One session; open sessions price the stay so far at ``as_of``."""
    session = _session_record(conn, code)
    session["event"] = bool(session["event"])
    session["overstay"] = bool(session["overstay"])
    if session["status"] == "open" and as_of is not None:
        lot = _lot_record(conn, str(session["lot_code"]))
        entered = parse_datetime(str(session["entered_at"]), "entered_at")
        at = parse_datetime(as_of, "as_of")
        if at > entered:
            quote = compute_charge(
                lot,
                entered,
                at,
                event=bool(session["event"]),
                discount_bp=int(session["discount_bp"]),
            )
            session["minutes_so_far"] = quote["minutes"]
            session["charge_so_far_cents"] = quote["charge_cents"]
            session["overstay"] = quote["overstay"]
    return session


def list_sessions(
    conn: sqlite3.Connection,
    *,
    lot_code: str | None = None,
    status: str | None = None,
    plate: str | None = None,
    bay_type: str | None = None,
) -> list[dict[str, Any]]:
    """Sessions in entry order, optionally filtered."""
    if status is not None:
        choice(status, SESSION_STATUSES, "status")
    if bay_type is not None:
        choice(bay_type, BAY_TYPES, "bay_type")
    clauses: list[str] = []
    params: list[Any] = []
    if lot_code is not None:
        clauses.append("lot_id = ?")
        params.append(_lot_record(conn, lot_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if plate is not None:
        clauses.append("plate = ?")
        params.append(clean_plate(plate))
    if bay_type is not None:
        clauses.append("bay_type = ?")
        params.append(bay_type)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM parking_sessions {where} ORDER BY entered_at, code",
        params,
    ).fetchall()
    return [get_session(conn, str(row["code"])) for row in rows]


def exit_session(
    conn: sqlite3.Connection, actor: str, code: str, *, exited_at: str
) -> dict[str, Any]:
    """Close a session at exit and price the stay from the tariff.

    A car with an unfinished EV charge cannot leave: the charge is
    finished (and its idle fees settled) first.
    """
    actor = require_actor(actor)
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "open":
            raise StateError(
                f"session {session['code']} is {session['status']}",
                code="session_not_open",
            )
        exited = parse_datetime(exited_at, "exited_at")
        entered = parse_datetime(str(session["entered_at"]), "entered_at")
        lot = _lot_record(conn, str(session["lot_code"]))
        quote = compute_charge(
            lot,
            entered,
            exited,
            event=bool(session["event"]),
            discount_bp=int(session["discount_bp"]),
        )
        unfinished = conn.execute(
            "SELECT code FROM ev_charging WHERE session_id = ?"
            " AND status IN ('charging', 'completed')",
            (session["id"],),
        ).fetchone()
        if unfinished is not None:
            raise StateError(
                f"EV charge {unfinished['code']} is unfinished; finish it" " before the car leaves",
                code="ev_charge_unfinished",
            )
        payment_status = "paid" if quote["charge_cents"] == 0 else "unpaid"
        conn.execute(
            "UPDATE parking_sessions SET status = 'closed', exited_at = ?,"
            " minutes = ?, tariff_kind = ?, gross_cents = ?, discount_cents = ?,"
            " charge_cents = ?, overstay = ?, payment_status = ? WHERE id = ?",
            (
                format_datetime(exited),
                quote["minutes"],
                quote["tariff_kind"],
                quote["gross_cents"],
                quote["discount_cents"],
                quote["charge_cents"],
                1 if quote["overstay"] else 0,
                payment_status,
                session["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "parking.session_exit",
            "parking_session",
            int(session["id"]),
            {
                "code": session["code"],
                "minutes": quote["minutes"],
                "tariff_kind": quote["tariff_kind"],
                "charge_cents": quote["charge_cents"],
                "overstay": quote["overstay"],
            },
        )
    return get_session(conn, code)


def pay_session(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    reference: str,
    on: str,
) -> dict[str, Any]:
    """Take payment for a closed session, exactly the charge due."""
    actor = require_actor(actor)
    bounded_cents(amount_cents, "amount_cents", maximum=10_000_000)
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "closed":
            raise StateError(
                f"session {session['code']} is {session['status']}; only a closed"
                " session is paid",
                code="session_not_closed",
            )
        if session["payment_status"] != "unpaid":
            raise StateError(
                f"session {session['code']} is already {session['payment_status']}",
                code="session_already_paid",
            )
        if amount_cents != int(session["charge_cents"]):
            raise ConflictError(
                f"session {session['code']} owes {session['charge_cents']} cents,"
                f" not {amount_cents}",
                code="payment_amount_mismatch",
            )
        paid_on = parse_date(on, "on")
        conn.execute(
            "UPDATE parking_sessions SET payment_status = 'paid', paid_cents = ?,"
            " payment_reference = ?, paid_on = ? WHERE id = ?",
            (
                amount_cents,
                clean_text(reference, "reference"),
                paid_on.isoformat(),
                session["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "parking.session_pay",
            "parking_session",
            int(session["id"]),
            {"code": session["code"], "amount_cents": amount_cents},
        )
    return get_session(conn, code)


def waive_session(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Waive a closed session's charge with a recorded reason."""
    actor = require_actor(actor)
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "closed" or session["payment_status"] != "unpaid":
            raise StateError(
                f"session {session['code']} has no unpaid charge to waive",
                code="nothing_to_waive",
            )
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE parking_sessions SET payment_status = 'waived',"
            " payment_reference = ? WHERE id = ?",
            (f"waived: {clean_reason}", session["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.session_waive",
            "parking_session",
            int(session["id"]),
            {"code": session["code"], "reason": clean_reason},
        )
    return get_session(conn, code)


def void_session(conn: sqlite3.Connection, actor: str, code: str, *, reason: str) -> dict[str, Any]:
    """Void an open session entered in error, freeing its bay."""
    actor = require_actor(actor)
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "open":
            raise StateError(
                f"session {session['code']} is {session['status']}",
                code="session_not_open",
            )
        clean_reason = clean_text(reason, "reason", max_length=500)
        live_ev = conn.execute(
            "SELECT code FROM ev_charging WHERE session_id = ?"
            " AND status IN ('charging', 'completed')",
            (session["id"],),
        ).fetchone()
        if live_ev is not None:
            raise StateError(
                f"EV charge {live_ev['code']} is unfinished", code="ev_charge_unfinished"
            )
        conn.execute(
            "UPDATE parking_sessions SET status = 'void', payment_reference = ?" " WHERE id = ?",
            (f"void: {clean_reason}", session["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.session_void",
            "parking_session",
            int(session["id"]),
            {"code": session["code"], "reason": clean_reason},
        )
    return get_session(conn, code)


# ----------------------------------------------------------------------- EV


def start_ev_charge(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    session_code: str,
    started_at: str,
) -> dict[str, Any]:
    """Start charging on an open EV-bay session, one charge at a time."""
    actor = require_actor(actor)
    ev_code = clean_code(code, "charging code")
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] != "open":
            raise StateError(
                f"session {session['code']} is {session['status']}",
                code="session_not_open",
            )
        if session["bay_type"] != "ev":
            raise ConflictError(
                f"session {session['code']} is in a {session['bay_type']} bay," " not an EV bay",
                code="not_an_ev_bay",
            )
        started = parse_datetime(started_at, "started_at")
        if started < parse_datetime(str(session["entered_at"]), "entered_at"):
            raise ValidationError(
                "charging cannot start before the car entered", code="bad_ev_times"
            )
        lot = _lot_record(conn, str(session["lot_code"]))
        if conn.execute("SELECT id FROM ev_charging WHERE code = ?", (ev_code,)).fetchone():
            raise ConflictError(f"EV charging {ev_code} already exists", code="ev_exists")
        live = conn.execute(
            "SELECT code FROM ev_charging WHERE session_id = ?"
            " AND status IN ('charging', 'completed')",
            (session["id"],),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"charge {live['code']} is already live on {session['code']}",
                code="ev_charge_live",
            )
        cursor = conn.execute(
            "INSERT INTO ev_charging (code, session_id, started_at,"
            " price_per_kwh_cents, idle_fee_cents_per_minute, idle_grace_minutes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                ev_code,
                session["id"],
                format_datetime(started),
                int(lot["ev_price_cents"]),
                int(lot["idle_fee_cents_per_minute"]),
                int(lot["idle_grace_minutes"]),
            ),
        )
        audit.record(
            conn,
            actor,
            "parking.ev_start",
            "ev_charging",
            int(cursor.lastrowid or 0),
            {"code": ev_code, "session": session["code"]},
        )
    return get_ev_charge(conn, ev_code)


def get_ev_charge(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One EV charging session with its energy rendered."""
    charge = _ev_record(conn, code)
    charge["kwh"] = format_kwh(int(charge["kwh_milli"]))
    return charge


def list_ev_charges(
    conn: sqlite3.Connection,
    *,
    session_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """EV charges in start order, optionally filtered."""
    if status is not None:
        choice(status, EV_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if session_code is not None:
        clauses.append("session_id = ?")
        params.append(_session_record(conn, session_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM ev_charging {where} ORDER BY started_at, code", params
    ).fetchall()
    return [get_ev_charge(conn, str(row["code"])) for row in rows]


def complete_ev_charge(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kwh_milli: int,
    completed_at: str,
) -> dict[str, Any]:
    """Record charging complete: energy delivered, priced per kWh."""
    actor = require_actor(actor)
    bounded_int(kwh_milli, "kwh_milli", minimum=1, maximum=10_000_000)
    with mutate(conn):
        charge = _ev_record(conn, code)
        if charge["status"] != "charging":
            raise StateError(
                f"EV charge {charge['code']} is {charge['status']}",
                code="bad_ev_transition",
            )
        completed = parse_datetime(completed_at, "completed_at")
        if completed < parse_datetime(str(charge["started_at"]), "started_at"):
            raise ValidationError("charging cannot complete before it started", code="bad_ev_times")
        energy_cents = (kwh_milli * int(charge["price_per_kwh_cents"]) + 500) // 1000
        conn.execute(
            "UPDATE ev_charging SET status = 'completed', kwh_milli = ?,"
            " energy_cents = ?, completed_at = ? WHERE id = ?",
            (kwh_milli, energy_cents, format_datetime(completed), charge["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.ev_complete",
            "ev_charging",
            int(charge["id"]),
            {"code": charge["code"], "kwh_milli": kwh_milli, "energy_cents": energy_cents},
        )
    return get_ev_charge(conn, code)


def finish_ev_charge(
    conn: sqlite3.Connection, actor: str, code: str, *, ended_at: str
) -> dict[str, Any]:
    """Unplug: idle fees accrue past the grace after completion."""
    actor = require_actor(actor)
    with mutate(conn):
        charge = _ev_record(conn, code)
        if charge["status"] != "completed":
            raise StateError(
                f"EV charge {charge['code']} is {charge['status']}; complete it"
                " before unplugging",
                code="bad_ev_transition",
            )
        ended = parse_datetime(ended_at, "ended_at")
        completed = parse_datetime(str(charge["completed_at"]), "completed_at")
        if ended < completed:
            raise ValidationError("unplugging cannot precede completion", code="bad_ev_times")
        idle_minutes = max(
            0, int((ended - completed).total_seconds() // 60) - int(charge["idle_grace_minutes"])
        )
        idle_cents = idle_minutes * int(charge["idle_fee_cents_per_minute"])
        total = int(charge["energy_cents"]) + idle_cents
        conn.execute(
            "UPDATE ev_charging SET status = 'finished', ended_at = ?,"
            " idle_minutes = ?, idle_cents = ?, total_cents = ? WHERE id = ?",
            (format_datetime(ended), idle_minutes, idle_cents, total, charge["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.ev_finish",
            "ev_charging",
            int(charge["id"]),
            {
                "code": charge["code"],
                "idle_minutes": idle_minutes,
                "idle_cents": idle_cents,
                "total_cents": total,
            },
        )
    return get_ev_charge(conn, code)


# -------------------------------------------------------------- enforcement


def notice_amount_due_cents(notice: dict[str, Any], as_of: date) -> int:
    """What a notice costs if paid on ``as_of``.

    Half the fine inside the early-payment window, the full fine
    after it or once an appeal is upheld, double once escalated, and
    nothing once paid or cancelled.
    """
    status = str(notice["status"])
    if status in ("paid", "cancelled"):
        return 0
    if status == "escalated":
        return int(notice["fine_cents"]) * 2
    if status == "issued":
        issued = parse_datetime(str(notice["issued_at"]), "issued_at").date()
        if as_of <= issued + timedelta(days=EARLY_PAYMENT_DAYS):
            return (int(notice["fine_cents"]) + 1) // 2
    return int(notice["fine_cents"])


def _notice_view(notice: dict[str, Any], as_of: date | None) -> dict[str, Any]:
    view = dict(notice)
    issued = parse_datetime(str(notice["issued_at"]), "issued_at").date()
    view["early_payment_until"] = (issued + timedelta(days=EARLY_PAYMENT_DAYS)).isoformat()
    view["appeal_until"] = (issued + timedelta(days=APPEAL_DAYS)).isoformat()
    if as_of is not None:
        view["amount_due_cents"] = notice_amount_due_cents(notice, as_of)
        view["appeal_overdue"] = notice["status"] in (
            "issued",
            "upheld",
        ) and as_of > issued + timedelta(days=APPEAL_DAYS)
    return view


def issue_notice(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    lot_code: str,
    plate: str,
    kind: str,
    issued_at: str,
    session_code: str | None = None,
    fine_cents: int | None = None,
    detail: str = "",
) -> dict[str, Any]:
    """Issue an enforcement notice on the fixed fine scale.

    An overstay notice tied to a session must be earned: the session
    either closed as an overstay or is still open past the maximum
    stay at the issue time. One live notice per session and kind.
    """
    actor = require_actor(actor)
    notice_code = clean_code(code, "notice code")
    choice(kind, NOTICE_KINDS, "kind")
    clean = clean_plate(plate)
    issued = parse_datetime(issued_at, "issued_at")
    with mutate(conn):
        lot = _lot_record(conn, lot_code)
        fine = NOTICE_FINES_CENTS[kind] if fine_cents is None else fine_cents
        bounded_cents(fine, "fine_cents", minimum=1, maximum=10_000_000)
        session: dict[str, Any] | None = None
        if session_code is not None:
            session = _session_record(conn, session_code)
            if int(session["lot_id"]) != int(lot["id"]) or session["plate"] != clean:
                raise ConflictError(
                    f"session {session['code']} is not plate {clean} in {lot['code']}",
                    code="notice_session_mismatch",
                )
            if kind == "overstay":
                max_stay = int(lot["max_stay_minutes"])
                entered = parse_datetime(str(session["entered_at"]), "entered_at")
                still_over = (
                    session["status"] == "open"
                    and max_stay > 0
                    and (issued - entered).total_seconds() // 60 > max_stay
                )
                if not (bool(session["overstay"]) or still_over):
                    raise ConflictError(
                        f"session {session['code']} has not overstayed",
                        code="not_an_overstay",
                    )
            if kind == "unpaid" and not (
                session["status"] == "closed" and session["payment_status"] == "unpaid"
            ):
                raise ConflictError(
                    f"session {session['code']} has no unpaid charge",
                    code="not_unpaid",
                )
        if conn.execute("SELECT id FROM parking_notices WHERE code = ?", (notice_code,)).fetchone():
            raise ConflictError(f"notice {notice_code} already exists", code="notice_exists")
        if session is not None:
            live = conn.execute(
                "SELECT code FROM parking_notices WHERE session_id = ? AND kind = ?"
                " AND status NOT IN ('paid', 'cancelled')",
                (session["id"], kind),
            ).fetchone()
            if live is not None:
                raise ConflictError(
                    f"notice {live['code']} already covers this {kind}",
                    code="notice_exists",
                )
        cursor = conn.execute(
            "INSERT INTO parking_notices (code, lot_id, session_id, plate, kind,"
            " issued_at, fine_cents, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                notice_code,
                lot["id"],
                None if session is None else session["id"],
                clean,
                kind,
                format_datetime(issued),
                fine,
                clean_text(detail, "detail", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "parking.notice_issue",
            "parking_notice",
            int(cursor.lastrowid or 0),
            {"code": notice_code, "lot": lot["code"], "plate": clean, "kind": kind},
        )
    return get_notice(conn, notice_code)


def get_notice(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One notice with its deadlines and amount due."""
    return _notice_view(_notice_record(conn, code), parse_date(as_of, "as_of") if as_of else None)


def list_notices(
    conn: sqlite3.Connection,
    *,
    lot_code: str | None = None,
    status: str | None = None,
    plate: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Notices in issue order, optionally filtered."""
    if status is not None:
        choice(status, NOTICE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if lot_code is not None:
        clauses.append("lot_id = ?")
        params.append(_lot_record(conn, lot_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if plate is not None:
        clauses.append("plate = ?")
        params.append(clean_plate(plate))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM parking_notices {where} ORDER BY issued_at, code", params
    ).fetchall()
    return [get_notice(conn, str(row["code"]), as_of=as_of) for row in rows]


def appeal_notice(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, grounds: str
) -> dict[str, Any]:
    """Appeal an issued notice inside the twenty-eight-day window."""
    actor = require_actor(actor)
    with mutate(conn):
        notice = _notice_record(conn, code)
        if notice["status"] != "issued":
            raise StateError(
                f"notice {notice['code']} is {notice['status']}; only an issued"
                " notice can be appealed",
                code="bad_notice_transition",
            )
        appealed = parse_date(on, "on")
        issued = parse_datetime(str(notice["issued_at"]), "issued_at").date()
        if appealed < issued:
            raise ValidationError("an appeal cannot predate the notice", code="bad_appeal_date")
        if appealed > issued + timedelta(days=APPEAL_DAYS):
            raise ConflictError(
                f"the appeal window for {notice['code']} closed on"
                f" {(issued + timedelta(days=APPEAL_DAYS)).isoformat()}",
                code="appeal_window_closed",
            )
        clean_grounds = clean_text(grounds, "grounds", max_length=1000)
        conn.execute(
            "UPDATE parking_notices SET status = 'appealed', appealed_on = ?,"
            " appeal_grounds = ? WHERE id = ?",
            (appealed.isoformat(), clean_grounds, notice["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.notice_appeal",
            "parking_notice",
            int(notice["id"]),
            {"code": notice["code"], "on": on},
        )
    return get_notice(conn, code)


def decide_appeal(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    outcome: str,
    *,
    on: str,
    reason: str,
) -> dict[str, Any]:
    """Uphold or cancel an appealed notice, with reasons."""
    actor = require_actor(actor)
    choice(outcome, ("upheld", "cancelled"), "outcome")
    with mutate(conn):
        notice = _notice_record(conn, code)
        if notice["status"] != "appealed":
            raise StateError(
                f"notice {notice['code']} is {notice['status']}; no appeal is open",
                code="bad_notice_transition",
            )
        decided = parse_date(on, "on")
        if decided < parse_date(str(notice["appealed_on"]), "appealed_on"):
            raise ValidationError(
                "an appeal cannot be decided before it was made", code="bad_appeal_date"
            )
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE parking_notices SET status = ?, decided_on = ?,"
            " decision_reason = ? WHERE id = ?",
            (outcome, decided.isoformat(), clean_reason, notice["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.notice_decide",
            "parking_notice",
            int(notice["id"]),
            {"code": notice["code"], "outcome": outcome, "on": on},
        )
    return get_notice(conn, code)


def cancel_notice(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Cancel a live notice outright, with a reason."""
    actor = require_actor(actor)
    with mutate(conn):
        notice = _notice_record(conn, code)
        if notice["status"] not in ("issued", "appealed", "upheld", "escalated"):
            raise StateError(
                f"notice {notice['code']} is {notice['status']}",
                code="bad_notice_transition",
            )
        decided = parse_date(on, "on")
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE parking_notices SET status = 'cancelled', decided_on = ?,"
            " decision_reason = ? WHERE id = ?",
            (decided.isoformat(), clean_reason, notice["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.notice_cancel",
            "parking_notice",
            int(notice["id"]),
            {"code": notice["code"], "on": on},
        )
    return get_notice(conn, code)


def escalate_notice(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Escalate an unpaid notice past its deadline; the fine doubles."""
    actor = require_actor(actor)
    with mutate(conn):
        notice = _notice_record(conn, code)
        if notice["status"] not in ("issued", "upheld"):
            raise StateError(
                f"notice {notice['code']} is {notice['status']}; only an issued or"
                " upheld notice escalates",
                code="bad_notice_transition",
            )
        escalated = parse_date(on, "on")
        if notice["status"] == "upheld":
            deadline = parse_date(str(notice["decided_on"]), "decided_on") + timedelta(
                days=APPEAL_DAYS
            )
        else:
            issued = parse_datetime(str(notice["issued_at"]), "issued_at").date()
            deadline = issued + timedelta(days=APPEAL_DAYS)
        if escalated <= deadline:
            raise ConflictError(
                f"notice {notice['code']} cannot escalate until after" f" {deadline.isoformat()}",
                code="escalation_too_early",
            )
        conn.execute(
            "UPDATE parking_notices SET status = 'escalated', escalated_on = ?" " WHERE id = ?",
            (escalated.isoformat(), notice["id"]),
        )
        audit.record(
            conn,
            actor,
            "parking.notice_escalate",
            "parking_notice",
            int(notice["id"]),
            {
                "code": notice["code"],
                "on": on,
                "amount_due_cents": int(notice["fine_cents"]) * 2,
            },
        )
    return get_notice(conn, code, as_of=on)


def pay_notice(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    reference: str,
    on: str,
) -> dict[str, Any]:
    """Pay a notice at exactly the amount due on the payment date."""
    actor = require_actor(actor)
    bounded_cents(amount_cents, "amount_cents", maximum=10_000_000)
    with mutate(conn):
        notice = _notice_record(conn, code)
        if notice["status"] == "appealed":
            raise StateError(
                f"notice {notice['code']} is under appeal; decide it first",
                code="notice_under_appeal",
            )
        if notice["status"] not in ("issued", "upheld", "escalated"):
            raise StateError(
                f"notice {notice['code']} is {notice['status']}",
                code="bad_notice_transition",
            )
        paid_on = parse_date(on, "on")
        issued = parse_datetime(str(notice["issued_at"]), "issued_at").date()
        if paid_on < issued:
            raise ValidationError("payment cannot predate the notice", code="bad_payment_date")
        due = notice_amount_due_cents(notice, paid_on)
        if amount_cents != due:
            raise ConflictError(
                f"notice {notice['code']} owes {due} cents on {paid_on.isoformat()},"
                f" not {amount_cents}",
                code="payment_amount_mismatch",
            )
        conn.execute(
            "UPDATE parking_notices SET status = 'paid', paid_on = ?,"
            " paid_cents = ?, payment_reference = ? WHERE id = ?",
            (
                paid_on.isoformat(),
                amount_cents,
                clean_text(reference, "reference"),
                notice["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "parking.notice_pay",
            "parking_notice",
            int(notice["id"]),
            {"code": notice["code"], "amount_cents": amount_cents},
        )
    return get_notice(conn, code)


# ----------------------------------------------------------------- reports


def occupancy_report(conn: sqlite3.Connection, lot_code: str) -> dict[str, Any]:
    """Live occupancy of one car park by bay type."""
    lot = get_lot(conn, lot_code)
    rows = [{"bay_type": bay, **lot["occupancy"][bay]} for bay in BAY_TYPES]
    return {
        "lot_code": lot["code"],
        "status": lot["status"],
        "total_capacity": int(lot["total_capacity"]),
        "open_sessions": int(lot["open_sessions"]),
        "by_bay_type": rows,
    }


def revenue_report(
    conn: sqlite3.Connection,
    *,
    from_on: str,
    to_on: str,
    lot_code: str | None = None,
) -> dict[str, Any]:
    """Parking money between two dates, by tariff, permit and source."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_report_dates")
    lot_id = _lot_record(conn, lot_code)["id"] if lot_code else None
    lot_clause = " AND lot_id = ?" if lot_id is not None else ""
    lot_params: list[Any] = [lot_id] if lot_id is not None else []
    sessions = conn.execute(
        "SELECT tariff_kind, COUNT(*) AS n, COALESCE(SUM(charge_cents), 0) AS cents,"
        " COALESCE(SUM(discount_cents), 0) AS discount"
        " FROM parking_sessions WHERE status = 'closed'"
        " AND date(exited_at) BETWEEN ? AND ?" + lot_clause + " GROUP BY tariff_kind",
        [start.isoformat(), end.isoformat(), *lot_params],
    ).fetchall()
    by_tariff = {
        str(row["tariff_kind"]): {
            "sessions": int(row["n"]),
            "charge_cents": int(row["cents"]),
            "discount_cents": int(row["discount"]),
        }
        for row in sessions
    }
    permit_rows = conn.execute(
        "SELECT p.kind AS kind, COUNT(*) AS n,"
        " COALESCE(SUM(s.charge_cents), 0) AS cents"
        " FROM parking_sessions s JOIN parking_permits p ON p.id = s.permit_id"
        " WHERE s.status = 'closed' AND date(s.exited_at) BETWEEN ? AND ?"
        + (" AND s.lot_id = ?" if lot_id is not None else "")
        + " GROUP BY p.kind",
        [start.isoformat(), end.isoformat(), *lot_params],
    ).fetchall()
    by_permit = {
        str(row["kind"]): {"sessions": int(row["n"]), "charge_cents": int(row["cents"])}
        for row in permit_rows
    }
    unpaid = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(charge_cents), 0) AS cents"
        " FROM parking_sessions WHERE status = 'closed'"
        " AND payment_status = 'unpaid' AND date(exited_at) BETWEEN ? AND ?" + lot_clause,
        [start.isoformat(), end.isoformat(), *lot_params],
    ).fetchone()
    notices = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(paid_cents), 0) AS cents"
        " FROM parking_notices WHERE status = 'paid'"
        " AND paid_on BETWEEN ? AND ?" + lot_clause,
        [start.isoformat(), end.isoformat(), *lot_params],
    ).fetchone()
    ev = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(e.energy_cents), 0) AS energy,"
        " COALESCE(SUM(e.idle_cents), 0) AS idle,"
        " COALESCE(SUM(e.total_cents), 0) AS total,"
        " COALESCE(SUM(e.kwh_milli), 0) AS kwh_milli"
        " FROM ev_charging e JOIN parking_sessions s ON s.id = e.session_id"
        " WHERE e.status = 'finished' AND date(e.ended_at) BETWEEN ? AND ?"
        + (" AND s.lot_id = ?" if lot_id is not None else ""),
        [start.isoformat(), end.isoformat(), *lot_params],
    ).fetchone()
    permits = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(price_cents), 0) AS cents"
        " FROM parking_permits WHERE valid_from_on BETWEEN ? AND ?" + lot_clause,
        [start.isoformat(), end.isoformat(), *lot_params],
    ).fetchone()
    session_cents = sum(v["charge_cents"] for v in by_tariff.values())
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "lot_code": lot_code.upper() if lot_code else None,
        "by_tariff": by_tariff,
        "by_permit_kind": by_permit,
        "session_charge_cents": session_cents,
        "unpaid_sessions": int(unpaid["n"]),
        "unpaid_cents": int(unpaid["cents"]),
        "notices_paid": int(notices["n"]),
        "notice_cents": int(notices["cents"]),
        "ev_charges": int(ev["n"]),
        "ev_energy_cents": int(ev["energy"]),
        "ev_idle_cents": int(ev["idle"]),
        "ev_total_cents": int(ev["total"]),
        "ev_kwh_milli": int(ev["kwh_milli"]),
        "permits_issued": int(permits["n"]),
        "permit_cents": int(permits["cents"]),
        "total_cents": session_cents
        + int(notices["cents"])
        + int(ev["total"])
        + int(permits["cents"]),
    }


def enforcement_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """The enforcement pipeline: counts and money outstanding."""
    on = parse_date(as_of, "as_of")
    notices = list_notices(conn, as_of=as_of)
    by_status: dict[str, int] = {}
    for notice in notices:
        by_status[str(notice["status"])] = by_status.get(str(notice["status"]), 0) + 1
    live = [n for n in notices if n["status"] in ("issued", "appealed", "upheld", "escalated")]
    return {
        "as_of": on.isoformat(),
        "by_status": by_status,
        "live_notices": len(live),
        "outstanding_cents": sum(int(n["amount_due_cents"]) for n in live),
        "appeal_overdue": [n for n in live if n["appeal_overdue"]],
        "appeal_overdue_count": sum(1 for n in live if n["appeal_overdue"]),
        "paid_cents": sum(int(n["paid_cents"]) for n in notices if n["status"] == "paid"),
    }


def digest(conn: sqlite3.Connection, *, at: str) -> dict[str, Any]:
    """One-screen car-park position at a moment."""
    moment = parse_datetime(at, "at")
    lots = list_lots(conn)
    open_sessions = list_sessions(conn, status="open")
    overstays = []
    for session in open_sessions:
        view = get_session(conn, str(session["code"]), as_of=at)
        if view.get("overstay"):
            overstays.append(view)
    enforcement = enforcement_report(conn, as_of=moment.date().isoformat())
    revenue = revenue_report(
        conn,
        from_on=moment.date().isoformat(),
        to_on=moment.date().isoformat(),
    )
    return {
        "at": format_datetime(moment),
        "lots": [
            {
                "code": lot["code"],
                "status": lot["status"],
                "total_capacity": int(lot["total_capacity"]),
                "open_sessions": int(lot["open_sessions"]),
            }
            for lot in lots
        ],
        "open_sessions": len(open_sessions),
        "overstays_now": overstays,
        "overstay_count": len(overstays),
        "enforcement": enforcement,
        "revenue_today_cents": revenue["total_cents"],
        "attention_count": len(overstays) + int(enforcement["appeal_overdue_count"]),
    }
