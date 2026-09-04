"""Company travel, lodging and per-diems for touring productions.

The touring module moves freight; this module moves **people**. A
**trip** belongs to one production over a date range and walks
``draft -> confirmed -> completed`` (or ``cancelled`` from draft).
On it hang three kinds of record, each with the rules that matter
when real money and real beds are involved:

- **Travel legs** (rail, coach, flight, ferry) with a passenger
  manifest. A leg has a seat capacity; a person cannot be on two
  overlapping legs; fares are per passenger in integer cents and
  the manifest total is exact.
- **Lodging blocks** at a hotel with rooms of a capacity and a
  nightly rate. Room assignments respect room capacity per night,
  a person cannot sleep in two rooms on the same night, and the
  room cost splits between occupants per night to the cent, the
  remainder going to the first occupants deterministically.
- **Per-diems**: a daily rate on the trip, accrued per person per
  day between their first and last day present (arrival and
  departure days at half rate), with payments bounded so nobody is
  ever paid more than they have accrued.

Confirmation requires at least one leg or lodging block; completion
is refused while any manifest passenger is still merely booked
(nobody checked in or marked no-show) so a trip cannot be closed
with people unaccounted for. The trip report reconciles fares,
lodging and per-diem balances per person.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

TRIP_STATUSES = ("draft", "confirmed", "completed", "cancelled")
LEG_MODES = ("rail", "coach", "flight", "ferry", "minibus")
PASSENGER_STATUSES = ("booked", "checked_in", "no_show", "cancelled")
TRIP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "cancelled"),
    "confirmed": ("completed",),
    "completed": (),
    "cancelled": (),
}
MAX_CENTS = 100_000_000


def _trip_row(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT t.*, pr.code AS production_code FROM trips t"
        " JOIN productions pr ON pr.id = t.production_id"
        " WHERE t.production_id = ? AND t.code = ?",
        (production["id"], clean_code(code, "trip code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"trip {code} not found", code="trip_not_found")
    return dict(row)


def _require_open(trip: dict[str, Any]) -> None:
    if trip["status"] in ("completed", "cancelled"):
        raise StateError(f"trip {trip['code']} is {trip['status']}", code="trip_closed")


def add_trip(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    purpose: str,
    starts_on: str,
    ends_on: str,
    per_diem_cents: int = 0,
) -> dict[str, Any]:
    """Draft a company trip for a production."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        trip_code = clean_code(code, "trip code")
        starts = parse_date(starts_on, "starts_on")
        ends = parse_date(ends_on, "ends_on")
        if ends < starts:
            raise ValidationError("ends_on is before starts_on", code="bad_trip_dates")
        bounded_int(per_diem_cents, "per_diem_cents", minimum=0, maximum=MAX_CENTS)
        if conn.execute(
            "SELECT id FROM trips WHERE production_id = ? AND code = ?",
            (production["id"], trip_code),
        ).fetchone():
            raise ConflictError(f"trip {trip_code} already exists", code="trip_exists")
        cursor = conn.execute(
            "INSERT INTO trips (production_id, code, purpose, starts_on, ends_on,"
            " per_diem_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                trip_code,
                clean_text(purpose, "purpose", max_length=300),
                starts.isoformat(),
                ends.isoformat(),
                per_diem_cents,
            ),
        )
        audit.record(
            conn,
            actor,
            "travel.trip_add",
            "trip",
            int(cursor.lastrowid or 0),
            {"production": production_code, "code": trip_code},
        )
    return _trip_row(conn, production_code, trip_code)


def list_trips(
    conn: sqlite3.Connection, production_code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Trips for a production."""
    production = productions.get_production(conn, production_code)
    query = (
        "SELECT t.*, pr.code AS production_code FROM trips t"
        " JOIN productions pr ON pr.id = t.production_id WHERE t.production_id = ?"
    )
    params: list[Any] = [production["id"]]
    if status is not None:
        query += " AND t.status = ?"
        params.append(_choice(status, TRIP_STATUSES, "status"))
    query += " ORDER BY t.starts_on, t.code"
    return rows_list(conn.execute(query, params).fetchall())


def set_trip_status(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, status: str
) -> dict[str, Any]:
    """Confirm/complete/cancel a trip with its guard rules."""
    _choice(status, TRIP_STATUSES, "status")
    with mutate(conn):
        trip = _trip_row(conn, production_code, code)
        if status not in TRIP_TRANSITIONS[str(trip["status"])]:
            raise StateError(
                f"trip {code} cannot move {trip['status']} -> {status}",
                code="bad_trip_transition",
            )
        if status == "confirmed":
            legs = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM travel_legs WHERE trip_id = ?",
                    (trip["id"],),
                ).fetchone()["n"]
            )
            blocks = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM lodging_blocks WHERE trip_id = ?",
                    (trip["id"],),
                ).fetchone()["n"]
            )
            if legs + blocks == 0:
                raise StateError("cannot confirm a trip with no legs or lodging", code="trip_empty")
        if status == "completed":
            unaccounted = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM leg_passengers lp"
                    " JOIN travel_legs l ON l.id = lp.leg_id"
                    " WHERE l.trip_id = ? AND lp.status = 'booked'",
                    (trip["id"],),
                ).fetchone()["n"]
            )
            if unaccounted:
                raise StateError(
                    f"{unaccounted} passenger(s) still only booked;"
                    " check them in or mark no-show",
                    code="passengers_unaccounted",
                )
        conn.execute("UPDATE trips SET status = ? WHERE id = ?", (status, trip["id"]))
        audit.record(
            conn,
            actor,
            "travel.trip_status",
            "trip",
            int(trip["id"]),
            {"code": trip["code"], "status": status},
        )
    return _trip_row(conn, production_code, code)


# --------------------------------------------------------------------- legs


def _leg_row(conn: sqlite3.Connection, trip_id: int, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM travel_legs WHERE trip_id = ? AND code = ?",
        (trip_id, clean_code(code, "leg code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"travel leg {code} not found", code="leg_not_found")
    return dict(row)


def add_leg(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    trip_code: str,
    *,
    code: str,
    mode: str,
    from_place: str,
    to_place: str,
    departs_at: str,
    arrives_at: str,
    capacity: int = 0,
    fare_cents: int = 0,
    carrier: str = "",
    reference: str = "",
) -> dict[str, Any]:
    """Add a travel leg to a trip."""
    with mutate(conn):
        trip = _trip_row(conn, production_code, trip_code)
        _require_open(trip)
        leg_code = clean_code(code, "leg code")
        _choice(mode, LEG_MODES, "mode")
        departs = parse_datetime(departs_at, "departs_at")
        arrives = parse_datetime(arrives_at, "arrives_at")
        if arrives <= departs:
            raise ValidationError("arrives_at must be after departs_at", code="bad_leg_times")
        bounded_int(capacity, "capacity", minimum=0, maximum=2000)
        bounded_int(fare_cents, "fare_cents", minimum=0, maximum=MAX_CENTS)
        if conn.execute(
            "SELECT id FROM travel_legs WHERE trip_id = ? AND code = ?",
            (trip["id"], leg_code),
        ).fetchone():
            raise ConflictError(f"leg {leg_code} already exists", code="leg_exists")
        cursor = conn.execute(
            "INSERT INTO travel_legs (trip_id, code, mode, from_place, to_place,"
            " departs_at, arrives_at, capacity, fare_cents, carrier, reference)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trip["id"],
                leg_code,
                mode,
                clean_text(from_place, "from_place"),
                clean_text(to_place, "to_place"),
                format_datetime(departs),
                format_datetime(arrives),
                capacity,
                fare_cents,
                clean_text(carrier, "carrier", allow_empty=True),
                clean_text(reference, "reference", max_length=60, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "travel.leg_add",
            "travel_leg",
            int(cursor.lastrowid or 0),
            {"trip": trip["code"], "code": leg_code, "mode": mode},
        )
    return _leg_row(conn, int(trip["id"]), leg_code)


def add_passenger(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    trip_code: str,
    leg_code: str,
    person_code: str,
    *,
    seat: str = "",
) -> dict[str, Any]:
    """Put a person on a leg's manifest, checking capacity and clashes."""
    with mutate(conn):
        trip = _trip_row(conn, production_code, trip_code)
        _require_open(trip)
        leg = _leg_row(conn, int(trip["id"]), leg_code)
        person = people.get_person(conn, person_code)
        if conn.execute(
            "SELECT id FROM leg_passengers WHERE leg_id = ? AND person_id = ?"
            " AND status != 'cancelled'",
            (leg["id"], person["id"]),
        ).fetchone():
            raise ConflictError(
                f"{person['code']} is already on leg {leg['code']}",
                code="passenger_exists",
            )
        if leg["capacity"]:
            aboard = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM leg_passengers WHERE leg_id = ?"
                    " AND status != 'cancelled'",
                    (leg["id"],),
                ).fetchone()["n"]
            )
            if aboard >= int(leg["capacity"]):
                raise ConflictError(f"leg {leg['code']} is full", code="leg_full")
        clash = conn.execute(
            "SELECT l.code FROM leg_passengers lp JOIN travel_legs l ON l.id = lp.leg_id"
            " WHERE lp.person_id = ? AND lp.status != 'cancelled' AND l.id != ?"
            " AND l.departs_at < ? AND l.arrives_at > ?",
            (person["id"], leg["id"], leg["arrives_at"], leg["departs_at"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} is already travelling on leg {clash['code']}" " at that time",
                code="passenger_clash",
            )
        cursor = conn.execute(
            "INSERT INTO leg_passengers (leg_id, person_id, seat) VALUES (?, ?, ?)",
            (leg["id"], person["id"], clean_text(seat, "seat", max_length=20, allow_empty=True)),
        )
        audit.record(
            conn,
            actor,
            "travel.passenger_add",
            "travel_leg",
            int(leg["id"]),
            {"trip": trip["code"], "leg": leg["code"], "person": person["code"]},
        )
        passenger_id = int(cursor.lastrowid or 0)
    row = conn.execute(
        "SELECT lp.*, p.code AS person_code, l.code AS leg_code FROM leg_passengers lp"
        " JOIN people p ON p.id = lp.person_id JOIN travel_legs l ON l.id = lp.leg_id"
        " WHERE lp.id = ?",
        (passenger_id,),
    ).fetchone()
    return dict(row)


def set_passenger_status(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    trip_code: str,
    leg_code: str,
    person_code: str,
    status: str,
) -> dict[str, Any]:
    """Check a passenger in, mark no-show or cancel their seat."""
    _choice(status, PASSENGER_STATUSES, "status")
    with mutate(conn):
        trip = _trip_row(conn, production_code, trip_code)
        leg = _leg_row(conn, int(trip["id"]), leg_code)
        person = people.get_person(conn, person_code)
        row = conn.execute(
            "SELECT * FROM leg_passengers WHERE leg_id = ? AND person_id = ?" " ORDER BY id DESC",
            (leg["id"], person["id"]),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"{person['code']} is not on leg {leg['code']}", code="passenger_not_found"
            )
        if row["status"] in ("checked_in", "no_show") and status == "booked":
            raise StateError("passenger outcome already recorded", code="passenger_final")
        conn.execute("UPDATE leg_passengers SET status = ? WHERE id = ?", (status, row["id"]))
        audit.record(
            conn,
            actor,
            "travel.passenger_status",
            "travel_leg",
            int(leg["id"]),
            {"leg": leg["code"], "person": person["code"], "status": status},
        )
    return {
        "leg_code": leg["code"],
        "person_code": person["code"],
        "status": status,
        "seat": row["seat"],
    }


def manifest(
    conn: sqlite3.Connection, production_code: str, trip_code: str, leg_code: str
) -> dict[str, Any]:
    """One leg with its manifest and fare total."""
    trip = _trip_row(conn, production_code, trip_code)
    leg = _leg_row(conn, int(trip["id"]), leg_code)
    passengers = rows_list(
        conn.execute(
            "SELECT lp.status, lp.seat, p.code AS person_code, p.name"
            " FROM leg_passengers lp JOIN people p ON p.id = lp.person_id"
            " WHERE lp.leg_id = ? ORDER BY p.code",
            (leg["id"],),
        ).fetchall()
    )
    paying = sum(1 for p in passengers if p["status"] != "cancelled")
    leg["passengers"] = passengers
    leg["passenger_count"] = paying
    leg["fares_cents"] = paying * int(leg["fare_cents"])
    return leg


# ------------------------------------------------------------------ lodging


def _block_row(conn: sqlite3.Connection, trip_id: int, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM lodging_blocks WHERE trip_id = ? AND code = ?",
        (trip_id, clean_code(code, "block code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"lodging block {code} not found", code="block_not_found")
    return dict(row)


def add_lodging(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    trip_code: str,
    *,
    code: str,
    hotel: str,
    checkin_on: str,
    checkout_on: str,
) -> dict[str, Any]:
    """Add a hotel block to a trip."""
    with mutate(conn):
        trip = _trip_row(conn, production_code, trip_code)
        _require_open(trip)
        block_code = clean_code(code, "block code")
        checkin = parse_date(checkin_on, "checkin_on")
        checkout = parse_date(checkout_on, "checkout_on")
        if checkout <= checkin:
            raise ValidationError("checkout_on must be after checkin_on", code="bad_lodging_dates")
        if conn.execute(
            "SELECT id FROM lodging_blocks WHERE trip_id = ? AND code = ?",
            (trip["id"], block_code),
        ).fetchone():
            raise ConflictError(f"block {block_code} already exists", code="block_exists")
        cursor = conn.execute(
            "INSERT INTO lodging_blocks (trip_id, code, hotel, checkin_on, checkout_on)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                trip["id"],
                block_code,
                clean_text(hotel, "hotel"),
                checkin.isoformat(),
                checkout.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "travel.lodging_add",
            "lodging_block",
            int(cursor.lastrowid or 0),
            {"trip": trip["code"], "code": block_code},
        )
    return _block_row(conn, int(trip["id"]), block_code)


def _room_row(conn: sqlite3.Connection, block_id: int, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM lodging_rooms WHERE block_id = ? AND code = ?",
        (block_id, clean_code(code, "room code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"room {code} not found", code="room_not_found")
    return dict(row)


def add_room(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    trip_code: str,
    block_code: str,
    *,
    code: str,
    capacity: int,
    nightly_cents: int,
    room_type: str = "twin",
) -> dict[str, Any]:
    """Add a room to a lodging block."""
    with mutate(conn):
        trip = _trip_row(conn, production_code, trip_code)
        _require_open(trip)
        block = _block_row(conn, int(trip["id"]), block_code)
        room_code = clean_code(code, "room code")
        bounded_int(capacity, "capacity", minimum=1, maximum=20)
        bounded_int(nightly_cents, "nightly_cents", minimum=0, maximum=MAX_CENTS)
        if conn.execute(
            "SELECT id FROM lodging_rooms WHERE block_id = ? AND code = ?",
            (block["id"], room_code),
        ).fetchone():
            raise ConflictError(f"room {room_code} already exists", code="room_exists")
        cursor = conn.execute(
            "INSERT INTO lodging_rooms (block_id, code, capacity, nightly_cents,"
            " room_type) VALUES (?, ?, ?, ?, ?)",
            (
                block["id"],
                room_code,
                capacity,
                nightly_cents,
                clean_text(room_type, "room_type", max_length=40),
            ),
        )
        audit.record(
            conn,
            actor,
            "travel.room_add",
            "lodging_room",
            int(cursor.lastrowid or 0),
            {"block": block["code"], "code": room_code},
        )
    return _room_row(conn, int(block["id"]), room_code)


def _nights(checkin: date, checkout: date) -> list[date]:
    return [checkin + timedelta(days=i) for i in range((checkout - checkin).days)]


def assign_room(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    trip_code: str,
    block_code: str,
    room_code: str,
    person_code: str,
    *,
    from_on: str = "",
    to_on: str = "",
) -> dict[str, Any]:
    """Assign a person to a room for some or all nights of the block."""
    with mutate(conn):
        trip = _trip_row(conn, production_code, trip_code)
        _require_open(trip)
        block = _block_row(conn, int(trip["id"]), block_code)
        room = _room_row(conn, int(block["id"]), room_code)
        person = people.get_person(conn, person_code)
        block_in = date.fromisoformat(str(block["checkin_on"]))
        block_out = date.fromisoformat(str(block["checkout_on"]))
        start = parse_date(from_on, "from_on") if from_on else block_in
        end = parse_date(to_on, "to_on") if to_on else block_out
        if end <= start or start < block_in or end > block_out:
            raise ValidationError(
                "assignment nights must sit inside the block", code="bad_assignment_dates"
            )
        for night in _nights(start, end):
            occupants = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM room_assignments"
                    " WHERE room_id = ? AND from_on <= ? AND to_on > ?",
                    (room["id"], night.isoformat(), night.isoformat()),
                ).fetchone()["n"]
            )
            if occupants >= int(room["capacity"]):
                raise ConflictError(
                    f"room {room['code']} is full on {night.isoformat()}",
                    code="room_full",
                )
            elsewhere = conn.execute(
                "SELECT r.code FROM room_assignments ra"
                " JOIN lodging_rooms r ON r.id = ra.room_id"
                " WHERE ra.person_id = ? AND ra.from_on <= ? AND ra.to_on > ?",
                (person["id"], night.isoformat(), night.isoformat()),
            ).fetchone()
            if elsewhere is not None:
                raise ConflictError(
                    f"{person['code']} already sleeps in room {elsewhere['code']}"
                    f" on {night.isoformat()}",
                    code="person_double_roomed",
                )
        cursor = conn.execute(
            "INSERT INTO room_assignments (room_id, person_id, from_on, to_on)"
            " VALUES (?, ?, ?, ?)",
            (room["id"], person["id"], start.isoformat(), end.isoformat()),
        )
        audit.record(
            conn,
            actor,
            "travel.room_assign",
            "lodging_room",
            int(room["id"]),
            {
                "room": room["code"],
                "person": person["code"],
                "from_on": start.isoformat(),
                "to_on": end.isoformat(),
            },
        )
        assignment_id = int(cursor.lastrowid or 0)
    return {
        "id": assignment_id,
        "room_code": room["code"],
        "person_code": person["code"],
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "nights": (end - start).days,
    }


def rooming_list(
    conn: sqlite3.Connection, production_code: str, trip_code: str, block_code: str
) -> dict[str, Any]:
    """Rooms, occupants per night and the exact cost split per person."""
    trip = _trip_row(conn, production_code, trip_code)
    block = _block_row(conn, int(trip["id"]), block_code)
    block_in = date.fromisoformat(str(block["checkin_on"]))
    block_out = date.fromisoformat(str(block["checkout_on"]))
    rooms = rows_list(
        conn.execute(
            "SELECT * FROM lodging_rooms WHERE block_id = ? ORDER BY code",
            (block["id"],),
        ).fetchall()
    )
    shares: dict[str, int] = {}
    total = 0
    for room in rooms:
        assignments = rows_list(
            conn.execute(
                "SELECT ra.from_on, ra.to_on, p.code AS person_code"
                " FROM room_assignments ra JOIN people p ON p.id = ra.person_id"
                " WHERE ra.room_id = ? ORDER BY p.code",
                (room["id"],),
            ).fetchall()
        )
        room["assignments"] = assignments
        room_total = 0
        for night in _nights(block_in, block_out):
            present = [
                a["person_code"]
                for a in assignments
                if str(a["from_on"]) <= night.isoformat() < str(a["to_on"])
            ]
            if not present:
                continue
            nightly = int(room["nightly_cents"])
            room_total += nightly
            base, remainder = divmod(nightly, len(present))
            for index, person_code in enumerate(sorted(present)):
                shares[person_code] = (
                    shares.get(person_code, 0) + base + (1 if index < remainder else 0)
                )
        room["total_cents"] = room_total
        total += room_total
    block["rooms"] = rooms
    block["nights"] = (block_out - block_in).days
    block["total_cents"] = total
    block["shares_cents"] = dict(sorted(shares.items()))
    return block


# ----------------------------------------------------------------- per-diem


def _presence(conn: sqlite3.Connection, trip: dict[str, Any]) -> dict[str, tuple[date, date]]:
    """First/last day each person is present, from legs and rooms."""
    presence: dict[str, list[date]] = {}
    for row in conn.execute(
        "SELECT p.code AS person_code, l.departs_at, l.arrives_at"
        " FROM leg_passengers lp JOIN travel_legs l ON l.id = lp.leg_id"
        " JOIN people p ON p.id = lp.person_id"
        " WHERE l.trip_id = ? AND lp.status != 'cancelled'",
        (trip["id"],),
    ).fetchall():
        days = presence.setdefault(str(row["person_code"]), [])
        days.append(date.fromisoformat(str(row["departs_at"])[:10]))
        days.append(date.fromisoformat(str(row["arrives_at"])[:10]))
    for row in conn.execute(
        "SELECT p.code AS person_code, ra.from_on, ra.to_on"
        " FROM room_assignments ra JOIN lodging_rooms r ON r.id = ra.room_id"
        " JOIN lodging_blocks b ON b.id = r.block_id"
        " JOIN people p ON p.id = ra.person_id WHERE b.trip_id = ?",
        (trip["id"],),
    ).fetchall():
        days = presence.setdefault(str(row["person_code"]), [])
        days.append(date.fromisoformat(str(row["from_on"])))
        days.append(date.fromisoformat(str(row["to_on"])) - timedelta(days=1))
    return {code: (min(days), max(days)) for code, days in presence.items()}


def per_diem_accrual(conn: sqlite3.Connection, trip: dict[str, Any]) -> dict[str, int]:
    """Accrued per-diem cents per person: half rate on travel days."""
    rate = int(trip["per_diem_cents"])
    accrual: dict[str, int] = {}
    for code, (first, last) in _presence(conn, trip).items():
        days = (last - first).days + 1
        if days == 1:
            accrual[code] = rate // 2
        else:
            # Arrival and departure days at half rate, full days between.
            accrual[code] = rate * (days - 2) + rate
    return accrual


def pay_per_diem(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    trip_code: str,
    person_code: str,
    *,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Pay per-diem, bounded by what the person has accrued."""
    with mutate(conn):
        trip = _trip_row(conn, production_code, trip_code)
        person = people.get_person(conn, person_code)
        bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_CENTS)
        paid = parse_date(paid_on, "paid_on")
        accrued = per_diem_accrual(conn, trip).get(str(person["code"]), 0)
        already = int(
            conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM per_diem_payments"
                " WHERE trip_id = ? AND person_id = ?",
                (trip["id"], person["id"]),
            ).fetchone()["total"]
        )
        if already + amount_cents > accrued:
            raise ConflictError(
                f"{person['code']} has accrued {accrued}c, already paid {already}c",
                code="per_diem_overpay",
            )
        cursor = conn.execute(
            "INSERT INTO per_diem_payments (trip_id, person_id, amount_cents,"
            " paid_on, reference) VALUES (?, ?, ?, ?, ?)",
            (
                trip["id"],
                person["id"],
                amount_cents,
                paid.isoformat(),
                clean_text(reference, "reference", max_length=60, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "travel.per_diem_pay",
            "trip",
            int(trip["id"]),
            {"trip": trip["code"], "person": person["code"], "amount_cents": amount_cents},
        )
        payment_id = int(cursor.lastrowid or 0)
    return {
        "id": payment_id,
        "person_code": person["code"],
        "amount_cents": amount_cents,
        "accrued_cents": accrued,
        "paid_cents": already + amount_cents,
        "balance_cents": accrued - already - amount_cents,
    }


def trip_report(conn: sqlite3.Connection, production_code: str, trip_code: str) -> dict[str, Any]:
    """Reconcile fares, lodging shares and per-diem balances per person."""
    trip = _trip_row(conn, production_code, trip_code)
    legs = rows_list(
        conn.execute(
            "SELECT code FROM travel_legs WHERE trip_id = ? ORDER BY departs_at",
            (trip["id"],),
        ).fetchall()
    )
    leg_views = [manifest(conn, production_code, trip_code, str(leg["code"])) for leg in legs]
    blocks = rows_list(
        conn.execute(
            "SELECT code FROM lodging_blocks WHERE trip_id = ? ORDER BY checkin_on",
            (trip["id"],),
        ).fetchall()
    )
    block_views = [rooming_list(conn, production_code, trip_code, str(b["code"])) for b in blocks]
    accrual = per_diem_accrual(conn, trip)
    paid_rows = rows_list(
        conn.execute(
            "SELECT p.code AS person_code, SUM(pd.amount_cents) AS total"
            " FROM per_diem_payments pd JOIN people p ON p.id = pd.person_id"
            " WHERE pd.trip_id = ? GROUP BY p.code",
            (trip["id"],),
        ).fetchall()
    )
    paid = {str(r["person_code"]): int(r["total"]) for r in paid_rows}
    lodging_shares: dict[str, int] = {}
    for block in block_views:
        for code, cents in block["shares_cents"].items():
            lodging_shares[code] = lodging_shares.get(code, 0) + int(cents)
    people_codes = sorted(set(accrual) | set(paid) | set(lodging_shares))
    return {
        "trip": trip,
        "legs": leg_views,
        "lodging": block_views,
        "fares_cents": sum(int(leg["fares_cents"]) for leg in leg_views),
        "lodging_cents": sum(int(b["total_cents"]) for b in block_views),
        "per_diem": [
            {
                "person_code": code,
                "accrued_cents": accrual.get(code, 0),
                "paid_cents": paid.get(code, 0),
                "balance_cents": accrual.get(code, 0) - paid.get(code, 0),
                "lodging_share_cents": lodging_shares.get(code, 0),
            }
            for code in people_codes
        ],
    }
