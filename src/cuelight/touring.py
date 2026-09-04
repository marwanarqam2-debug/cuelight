"""Touring and freight: taking a production on the road.

A **tour leg** is one production visiting one venue over a date range.
Legs of the same production may not overlap, the venue must be open,
and a leg walks ``planned -> confirmed -> completed`` (or is cancelled
from planned/confirmed, unless freight is already on a truck). A leg
carries a venue fee, an optional box-office guarantee and a company
capacity (0 means uncapped).

**Freight** moves the physical show between venues, optionally tied to
the leg it leaves and the leg it serves. A shipment walks
``planned -> booked -> in_transit -> delivered``; booking needs at
least one item and a carrier, it cannot be delivered before it ships,
and once it is in transit it cannot be cancelled. Items carry quantity,
weight and volume so a truck can be planned, not just priced.

The **company roster** puts people on a leg with a daily allowance.
Assigning checks the leg capacity, the person's other tour legs,
recorded unavailability, and rehearsal/performance calls for *other*
productions inside the leg window (calls for the touring production
itself are the point of the leg). Per-leg cost rolls inbound freight,
confirmed allowances and the venue fee together, against the guarantee.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from cuelight import audit, people, productions, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

LEG_STATUSES = ("planned", "confirmed", "completed", "cancelled")
LEG_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
FREIGHT_STATUSES = ("planned", "booked", "in_transit", "delivered", "cancelled")
FREIGHT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("booked", "cancelled"),
    "booked": ("in_transit", "cancelled"),
    "in_transit": ("delivered",),
    "delivered": (),
    "cancelled": (),
}
FREIGHT_CATEGORIES = ("set", "props", "costume", "lighting", "sound", "backline", "other")
ROSTER_ROLES = ("cast", "crew", "creative", "musician", "front_of_house", "company_manager")
ROSTER_STATUSES = ("invited", "confirmed", "declined", "withdrawn")
ROSTER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "invited": ("confirmed", "declined", "withdrawn"),
    "confirmed": ("withdrawn",),
    "declined": ("invited",),
    "withdrawn": ("invited",),
}
_LIVE_ROSTER = ("invited", "confirmed")


def _days(starts_on: str, ends_on: str) -> int:
    return (date.fromisoformat(ends_on) - date.fromisoformat(starts_on)).days + 1


# --------------------------------------------------------------------- legs


def _leg_view(conn: sqlite3.Connection, leg_id: int, *, detail: bool = False) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT l.*, pr.code AS production_code, v.code AS venue_code,
               v.name AS venue_name, v.city AS venue_city
          FROM tour_legs l
          JOIN productions pr ON pr.id = l.production_id
          JOIN venues v ON v.id = l.venue_id
         WHERE l.id = ?
        """,
        (leg_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"tour leg {leg_id} not found", code="tour_leg_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["days"] = _days(str(result["starts_on"]), str(result["ends_on"]))
    roster = _roster_rows(conn, leg_id)
    result["roster_count"] = sum(1 for r in roster if r["status"] in _LIVE_ROSTER)
    result["confirmed_count"] = sum(1 for r in roster if r["status"] == "confirmed")
    result["allowance_cents"] = sum(
        int(r["allowance_total_cents"]) for r in roster if r["status"] == "confirmed"
    )
    freight = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cents"
        " FROM freight_shipments WHERE to_leg_id = ? AND status != 'cancelled'",
        (leg_id,),
    ).fetchone()
    result["inbound_freight_count"] = int(freight["n"])
    result["freight_cents"] = int(freight["cents"])
    result["total_cost_cents"] = (
        int(result["venue_fee_cents"])
        + int(result["freight_cents"])
        + int(result["allowance_cents"])
    )
    result["net_cents"] = int(result["guarantee_cents"]) - int(result["total_cost_cents"])
    if detail:
        result["roster"] = roster
        result["freight"] = [
            _shipment_view(conn, int(r["id"]))
            for r in conn.execute(
                "SELECT id FROM freight_shipments WHERE to_leg_id = ? OR from_leg_id = ?"
                " ORDER BY ship_on, id",
                (leg_id, leg_id),
            ).fetchall()
        ]
    return result


def get_leg(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a tour leg by code, with roster and freight detail."""
    row = conn.execute(
        "SELECT id FROM tour_legs WHERE code = ?", (clean_code(code, "leg code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"tour leg {code} not found", code="tour_leg_not_found")
    return _leg_view(conn, int(row["id"]), detail=True)


def _check_leg_window(
    conn: sqlite3.Connection,
    production_id: int,
    starts_on: str,
    ends_on: str,
    *,
    exclude_leg_id: int | None = None,
) -> None:
    rows = conn.execute(
        "SELECT code, starts_on, ends_on FROM tour_legs"
        " WHERE production_id = ? AND status != 'cancelled' AND id IS NOT ?",
        (production_id, exclude_leg_id),
    ).fetchall()
    for row in rows:
        if starts_on <= str(row["ends_on"]) and str(row["starts_on"]) <= ends_on:
            raise ConflictError(
                f"leg overlaps {row['code']} ({row['starts_on']} to {row['ends_on']})"
                " for this production",
                code="tour_leg_overlap",
            )


def _require_open_venue(venue: dict[str, Any]) -> None:
    if venue["status"] != "open":
        raise StateError(
            f"venue {venue['code']} is {venue['status']}; tour legs need an open venue",
            code="venue_not_open",
        )


def add_leg(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    venue_code: str,
    starts_on: str,
    ends_on: str,
    company_capacity: int = 0,
    venue_fee_cents: int = 0,
    guarantee_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Plan a tour leg; the venue must be open and dates must not clash."""
    leg_code = clean_code(code, "leg code")
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("ends_on must not be before starts_on", code="bad_date_range")
    bounded_int(company_capacity, "company_capacity", minimum=0, maximum=10_000)
    bounded_int(venue_fee_cents, "venue_fee", minimum=0, maximum=1_000_000_000)
    bounded_int(guarantee_cents, "guarantee", minimum=0, maximum=1_000_000_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in ("closed", "cancelled"):
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_closed",
            )
        venue = venues.get_venue(conn, venue_code)
        _require_open_venue(venue)
        if conn.execute("SELECT id FROM tour_legs WHERE code = ?", (leg_code,)).fetchone():
            raise ConflictError(f"tour leg {leg_code} already exists", code="tour_leg_exists")
        _check_leg_window(conn, int(production["id"]), start.isoformat(), end.isoformat())
        cursor = conn.execute(
            "INSERT INTO tour_legs (code, production_id, venue_id, starts_on, ends_on,"
            " company_capacity, venue_fee_cents, guarantee_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                leg_code,
                production["id"],
                venue["id"],
                start.isoformat(),
                end.isoformat(),
                company_capacity,
                venue_fee_cents,
                guarantee_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        leg_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "touring.leg_add",
            "tour_leg",
            leg_id,
            {"code": leg_code, "production": production["code"], "venue": venue["code"]},
        )
    return _leg_view(conn, leg_id, detail=True)


def list_legs(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    venue_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List tour legs in date order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        _choice(status, LEG_STATUSES, "status")
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM tour_legs {where} ORDER BY starts_on, code", params
    ).fetchall()
    return [_leg_view(conn, int(row["id"])) for row in rows]


def reschedule_leg(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    starts_on: str,
    ends_on: str,
    venue_code: str | None = None,
) -> dict[str, Any]:
    """Move a planned leg to new dates (and optionally a new venue)."""
    with mutate(conn):
        leg = get_leg(conn, code)
        if leg["status"] != "planned":
            raise StateError(
                f"leg {leg['code']} is {leg['status']}; only planned legs move",
                code="tour_leg_not_planned",
            )
        start = parse_date(starts_on, "starts_on")
        end = parse_date(ends_on, "ends_on")
        if end < start:
            raise ValidationError("ends_on must not be before starts_on", code="bad_date_range")
        venue_id = int(leg["venue_id"])
        if venue_code is not None:
            venue = venues.get_venue(conn, venue_code)
            _require_open_venue(venue)
            venue_id = int(venue["id"])
        _check_leg_window(
            conn,
            int(leg["production_id"]),
            start.isoformat(),
            end.isoformat(),
            exclude_leg_id=int(leg["id"]),
        )
        # Roster conflicts were checked against the old window; re-check
        # every live member against the new one before committing.
        for member in leg["roster"]:
            if member["status"] in _LIVE_ROSTER:
                _check_person_window(
                    conn,
                    int(member["person_id"]),
                    int(leg["production_id"]),
                    start.isoformat(),
                    end.isoformat(),
                    exclude_leg_id=int(leg["id"]),
                )
        conn.execute(
            "UPDATE tour_legs SET starts_on = ?, ends_on = ?, venue_id = ? WHERE id = ?",
            (start.isoformat(), end.isoformat(), venue_id, leg["id"]),
        )
        audit.record(
            conn,
            actor,
            "touring.leg_reschedule",
            "tour_leg",
            int(leg["id"]),
            {
                "from": [leg["starts_on"], leg["ends_on"]],
                "to": [start.isoformat(), end.isoformat()],
            },
        )
    return _leg_view(conn, int(leg["id"]), detail=True)


def set_leg_status(conn: sqlite3.Connection, actor: str, code: str, status: str) -> dict[str, Any]:
    """Move a leg through planned/confirmed/completed/cancelled.

    Cancelling is refused while freight tied to the leg is in transit,
    and completing is refused while inbound freight is undelivered.
    """
    _choice(status, LEG_STATUSES, "status")
    with mutate(conn):
        leg = get_leg(conn, code)
        if status not in LEG_TRANSITIONS[str(leg["status"])]:
            raise StateError(
                f"leg {leg['code']} cannot move from {leg['status']} to {status}",
                code="tour_leg_transition",
            )
        if status == "cancelled":
            moving = conn.execute(
                "SELECT code FROM freight_shipments WHERE status = 'in_transit'"
                " AND (to_leg_id = ? OR from_leg_id = ?)",
                (leg["id"], leg["id"]),
            ).fetchone()
            if moving is not None:
                raise StateError(
                    f"freight {moving['code']} is in transit for this leg; it cannot cancel",
                    code="freight_in_transit",
                )
        if status == "completed":
            pending = conn.execute(
                "SELECT code FROM freight_shipments WHERE to_leg_id = ?"
                " AND status IN ('planned', 'booked', 'in_transit')",
                (leg["id"],),
            ).fetchone()
            if pending is not None:
                raise StateError(
                    f"inbound freight {pending['code']} is not delivered yet",
                    code="freight_undelivered",
                )
        conn.execute("UPDATE tour_legs SET status = ? WHERE id = ?", (status, leg["id"]))
        audit.record(
            conn,
            actor,
            "touring.leg_status",
            "tour_leg",
            int(leg["id"]),
            {"from": leg["status"], "to": status},
        )
    return _leg_view(conn, int(leg["id"]), detail=True)


# ------------------------------------------------------------------ freight


def _shipment_view(
    conn: sqlite3.Connection, shipment_id: int, *, detail: bool = False
) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, pr.code AS production_code,
               fv.code AS from_venue_code, tv.code AS to_venue_code,
               fl.code AS from_leg_code, tl.code AS to_leg_code
          FROM freight_shipments s
          JOIN productions pr ON pr.id = s.production_id
          JOIN venues fv ON fv.id = s.from_venue_id
          JOIN venues tv ON tv.id = s.to_venue_id
          LEFT JOIN tour_legs fl ON fl.id = s.from_leg_id
          LEFT JOIN tour_legs tl ON tl.id = s.to_leg_id
         WHERE s.id = ?
        """,
        (shipment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"freight shipment {shipment_id} not found", code="freight_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    items = rows_list(
        conn.execute(
            "SELECT * FROM freight_items WHERE shipment_id = ? ORDER BY category, id",
            (shipment_id,),
        ).fetchall()
    )
    result["item_count"] = len(items)
    result["pieces"] = sum(int(i["quantity"]) for i in items)
    result["weight_grams"] = sum(int(i["quantity"]) * int(i["weight_grams"]) for i in items)
    result["volume_litres"] = sum(int(i["quantity"]) * int(i["volume_litres"]) for i in items)
    result["fragile_pieces"] = sum(int(i["quantity"]) for i in items if i["fragile"])
    result["late"] = bool(
        result["arrive_by"]
        and result["delivered_on"]
        and str(result["delivered_on"]) > str(result["arrive_by"])
    )
    if detail:
        result["items"] = items
    return result


def get_shipment(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a freight shipment by code, with its items."""
    row = conn.execute(
        "SELECT id FROM freight_shipments WHERE code = ?", (clean_code(code, "freight code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"freight shipment {code} not found", code="freight_not_found")
    return _shipment_view(conn, int(row["id"]), detail=True)


def _resolve_leg_for_freight(
    conn: sqlite3.Connection,
    leg_code: str | None,
    *,
    production_id: int,
    venue_id: int,
    field: str,
) -> int | None:
    if leg_code is None:
        return None
    leg = get_leg(conn, leg_code)
    if int(leg["production_id"]) != production_id:
        raise ConflictError(
            f"{field} leg {leg['code']} belongs to another production", code="freight_leg_mismatch"
        )
    if int(leg["venue_id"]) != venue_id:
        raise ConflictError(
            f"{field} leg {leg['code']} is at {leg['venue_code']}, not the named venue",
            code="freight_leg_mismatch",
        )
    if leg["status"] == "cancelled":
        raise StateError(f"leg {leg['code']} is cancelled", code="tour_leg_cancelled")
    return int(leg["id"])


def add_shipment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    from_venue_code: str,
    to_venue_code: str,
    ship_on: str,
    arrive_by: str | None = None,
    from_leg_code: str | None = None,
    to_leg_code: str | None = None,
    carrier: str = "",
    cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Plan a freight shipment between two venues for a production."""
    shipment_code = clean_code(code, "freight code")
    ship = parse_date(ship_on, "ship_on")
    arrive = parse_date(arrive_by, "arrive_by") if arrive_by else None
    if arrive is not None and arrive < ship:
        raise ValidationError("arrive_by must not be before ship_on", code="bad_date_range")
    bounded_int(cost_cents, "cost", minimum=0, maximum=1_000_000_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        from_venue = venues.get_venue(conn, from_venue_code)
        to_venue = venues.get_venue(conn, to_venue_code)
        if from_venue["id"] == to_venue["id"]:
            raise ValidationError(
                "freight must move between two different venues", code="freight_same_venue"
            )
        _require_open_venue(to_venue)
        from_leg_id = _resolve_leg_for_freight(
            conn,
            from_leg_code,
            production_id=int(production["id"]),
            venue_id=int(from_venue["id"]),
            field="from",
        )
        to_leg_id = _resolve_leg_for_freight(
            conn,
            to_leg_code,
            production_id=int(production["id"]),
            venue_id=int(to_venue["id"]),
            field="to",
        )
        if to_leg_code is not None:
            leg = get_leg(conn, to_leg_code)
            if arrive is not None and arrive.isoformat() > str(leg["starts_on"]):
                raise ConflictError(
                    f"freight arrives {arrive.isoformat()} after leg {leg['code']}"
                    f" opens {leg['starts_on']}",
                    code="freight_arrives_late",
                )
        if conn.execute(
            "SELECT id FROM freight_shipments WHERE code = ?", (shipment_code,)
        ).fetchone():
            raise ConflictError(
                f"freight shipment {shipment_code} already exists", code="freight_exists"
            )
        cursor = conn.execute(
            "INSERT INTO freight_shipments (code, production_id, from_venue_id, to_venue_id,"
            " from_leg_id, to_leg_id, carrier, ship_on, arrive_by, cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                shipment_code,
                production["id"],
                from_venue["id"],
                to_venue["id"],
                from_leg_id,
                to_leg_id,
                clean_text(carrier, "carrier", max_length=120, allow_empty=True),
                ship.isoformat(),
                arrive.isoformat() if arrive else None,
                cost_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        shipment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "touring.freight_add",
            "freight_shipment",
            shipment_id,
            {"code": shipment_code, "from": from_venue["code"], "to": to_venue["code"]},
        )
    return _shipment_view(conn, shipment_id, detail=True)


def add_freight_item(
    conn: sqlite3.Connection,
    actor: str,
    *,
    shipment_code: str,
    description: str,
    category: str = "set",
    quantity: int = 1,
    weight_grams: int = 0,
    volume_litres: int = 0,
    fragile: bool = False,
) -> dict[str, Any]:
    """Add an item line to a planned or booked shipment."""
    _choice(category, FREIGHT_CATEGORIES, "category")
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    bounded_int(weight_grams, "weight_grams", minimum=0, maximum=100_000_000)
    bounded_int(volume_litres, "volume_litres", minimum=0, maximum=1_000_000)
    with mutate(conn):
        shipment = get_shipment(conn, shipment_code)
        if shipment["status"] not in ("planned", "booked"):
            raise StateError(
                f"shipment {shipment['code']} is {shipment['status']}; items are fixed",
                code="freight_locked",
            )
        cursor = conn.execute(
            "INSERT INTO freight_items (shipment_id, description, category, quantity,"
            " weight_grams, volume_litres, fragile) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                shipment["id"],
                clean_text(description, "description", max_length=200),
                category,
                quantity,
                weight_grams,
                volume_litres,
                1 if fragile else 0,
            ),
        )
        item_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "touring.freight_item_add",
            "freight_item",
            item_id,
            {"shipment": shipment["code"], "category": category, "quantity": quantity},
        )
    return _shipment_view(conn, int(shipment["id"]), detail=True)


def set_shipment_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    carrier: str | None = None,
    cost_cents: int | None = None,
) -> dict[str, Any]:
    """Move a shipment through its state machine.

    Booking needs items and a carrier (which may be supplied here).
    Shipping records ``shipped_on`` (defaulting to the planned date,
    never before it); delivery records ``delivered_on`` and cannot
    predate shipping. In-transit freight cannot be cancelled.
    """
    _choice(status, FREIGHT_STATUSES, "status")
    with mutate(conn):
        shipment = get_shipment(conn, code)
        if status not in FREIGHT_TRANSITIONS[str(shipment["status"])]:
            raise StateError(
                f"shipment {shipment['code']} cannot move from {shipment['status']} to {status}",
                code="freight_transition",
            )
        when = parse_date(on, "on") if on else None
        new_carrier = (
            str(shipment["carrier"])
            if carrier is None
            else clean_text(carrier, "carrier", max_length=120, allow_empty=True)
        )
        new_cost = int(shipment["cost_cents"]) if cost_cents is None else cost_cents
        bounded_int(new_cost, "cost", minimum=0, maximum=1_000_000_000)
        shipped_on = shipment["shipped_on"]
        delivered_on = shipment["delivered_on"]
        if status == "booked":
            if int(shipment["item_count"]) == 0:
                raise StateError("booking needs at least one freight item", code="freight_empty")
            if not new_carrier:
                raise StateError("booking needs a carrier", code="freight_no_carrier")
        if status == "in_transit":
            shipped = when or date.fromisoformat(str(shipment["ship_on"]))
            if shipped.isoformat() < str(shipment["ship_on"]):
                raise ValidationError(
                    "shipped date must not be before the planned ship_on", code="bad_date_range"
                )
            shipped_on = shipped.isoformat()
        if status == "delivered":
            delivered = when or date.fromisoformat(
                str(shipment["arrive_by"] or shipment["ship_on"])
            )
            if str(shipment["shipped_on"]) and delivered.isoformat() < str(shipment["shipped_on"]):
                raise ValidationError(
                    "delivered date must not be before the shipped date", code="bad_date_range"
                )
            delivered_on = delivered.isoformat()
        conn.execute(
            "UPDATE freight_shipments SET status = ?, carrier = ?, cost_cents = ?,"
            " shipped_on = ?, delivered_on = ? WHERE id = ?",
            (status, new_carrier, new_cost, shipped_on, delivered_on, shipment["id"]),
        )
        audit.record(
            conn,
            actor,
            "touring.freight_status",
            "freight_shipment",
            int(shipment["id"]),
            {"from": shipment["status"], "to": status, "on": when.isoformat() if when else None},
        )
    return _shipment_view(conn, int(shipment["id"]), detail=True)


def list_shipments(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List freight shipments in ship-date order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        _choice(status, FREIGHT_STATUSES, "status")
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM freight_shipments {where} ORDER BY ship_on, code", params
    ).fetchall()
    return [_shipment_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- roster


def _roster_rows(conn: sqlite3.Connection, leg_id: int) -> list[dict[str, Any]]:
    leg = conn.execute(
        "SELECT starts_on, ends_on FROM tour_legs WHERE id = ?", (leg_id,)
    ).fetchone()
    days = _days(str(leg["starts_on"]), str(leg["ends_on"])) if leg else 0
    rows = rows_list(
        conn.execute(
            "SELECT r.*, p.code AS person_code, p.name AS person_name"
            " FROM tour_roster r JOIN people p ON p.id = r.person_id"
            " WHERE r.leg_id = ? ORDER BY r.role, p.code",
            (leg_id,),
        ).fetchall()
    )
    for row in rows:
        row["days"] = days
        row["allowance_total_cents"] = int(row["daily_allowance_cents"]) * days
    return rows


def _check_person_window(
    conn: sqlite3.Connection,
    person_id: int,
    production_id: int,
    starts_on: str,
    ends_on: str,
    *,
    exclude_leg_id: int | None = None,
) -> None:
    """Refuse a person who is otherwise committed inside the window."""
    other_leg = conn.execute(
        "SELECT l.code FROM tour_roster r JOIN tour_legs l ON l.id = r.leg_id"
        " WHERE r.person_id = ? AND r.status IN ('invited', 'confirmed')"
        " AND l.status != 'cancelled' AND l.id IS NOT ?"
        " AND l.starts_on <= ? AND ? <= l.ends_on LIMIT 1",
        (person_id, exclude_leg_id, ends_on, starts_on),
    ).fetchone()
    if other_leg is not None:
        raise ConflictError(
            f"person is already on tour leg {other_leg['code']} in that window",
            code="tour_roster_conflict",
        )
    away = conn.execute(
        "SELECT id FROM unavailability WHERE person_id = ?"
        " AND starts_on <= ? AND ? <= ends_on LIMIT 1",
        (person_id, ends_on, starts_on),
    ).fetchone()
    if away is not None:
        raise ConflictError(
            "person has recorded unavailability in that window", code="person_unavailable"
        )
    rehearsal = conn.execute(
        "SELECT rh.id FROM rehearsal_calls rc JOIN rehearsals rh ON rh.id = rc.rehearsal_id"
        " WHERE rc.person_id = ? AND rc.attendance NOT IN ('declined', 'excused', 'absent')"
        " AND rh.status != 'cancelled' AND rh.production_id != ?"
        " AND date(rh.starts_at) BETWEEN ? AND ? LIMIT 1",
        (person_id, production_id, starts_on, ends_on),
    ).fetchone()
    if rehearsal is not None:
        raise ConflictError(
            "person has a rehearsal call for another production in that window",
            code="tour_call_conflict",
        )
    performance = conn.execute(
        "SELECT pc.id FROM performance_calls pc"
        " JOIN performances pf ON pf.id = pc.performance_id"
        " WHERE pc.person_id = ? AND pc.status != 'excused'"
        " AND pf.status NOT IN ('cancelled', 'postponed') AND pf.production_id != ?"
        " AND date(pf.starts_at) BETWEEN ? AND ? LIMIT 1",
        (person_id, production_id, starts_on, ends_on),
    ).fetchone()
    if performance is not None:
        raise ConflictError(
            "person has a performance call for another production in that window",
            code="tour_call_conflict",
        )


def add_roster_member(
    conn: sqlite3.Connection,
    actor: str,
    *,
    leg_code: str,
    person_code: str,
    role: str = "cast",
    daily_allowance_cents: int = 0,
    accommodation: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Put a person on a leg's company roster (invited)."""
    _choice(role, ROSTER_ROLES, "role")
    bounded_int(daily_allowance_cents, "daily_allowance", minimum=0, maximum=1_000_000)
    with mutate(conn):
        leg = get_leg(conn, leg_code)
        if leg["status"] in ("completed", "cancelled"):
            raise StateError(f"leg {leg['code']} is {leg['status']}", code="tour_leg_closed")
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(
                f"person {person['code']} is {person['status']}", code="person_inactive"
            )
        existing = conn.execute(
            "SELECT id, status FROM tour_roster WHERE leg_id = ? AND person_id = ?",
            (leg["id"], person["id"]),
        ).fetchone()
        if existing is not None and str(existing["status"]) in _LIVE_ROSTER:
            raise ConflictError(
                f"{person['code']} is already on leg {leg['code']}", code="tour_roster_exists"
            )
        capacity = int(leg["company_capacity"])
        if capacity and int(leg["roster_count"]) >= capacity:
            raise ConflictError(
                f"leg {leg['code']} company is full ({capacity})", code="tour_leg_full"
            )
        _check_person_window(
            conn,
            int(person["id"]),
            int(leg["production_id"]),
            str(leg["starts_on"]),
            str(leg["ends_on"]),
            exclude_leg_id=int(leg["id"]),
        )
        if existing is not None:
            roster_id = int(existing["id"])
            conn.execute(
                "UPDATE tour_roster SET role = ?, status = 'invited',"
                " daily_allowance_cents = ?, accommodation = ?, note = ? WHERE id = ?",
                (
                    role,
                    daily_allowance_cents,
                    clean_text(accommodation, "accommodation", max_length=200, allow_empty=True),
                    clean_text(note, "note", max_length=300, allow_empty=True),
                    roster_id,
                ),
            )
        else:
            cursor = conn.execute(
                "INSERT INTO tour_roster (leg_id, person_id, role, daily_allowance_cents,"
                " accommodation, note) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    leg["id"],
                    person["id"],
                    role,
                    daily_allowance_cents,
                    clean_text(accommodation, "accommodation", max_length=200, allow_empty=True),
                    clean_text(note, "note", max_length=300, allow_empty=True),
                ),
            )
            roster_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "touring.roster_add",
            "tour_roster",
            roster_id,
            {"leg": leg["code"], "person": person["code"], "role": role},
        )
    return _roster_view(conn, roster_id)


def _roster_view(conn: sqlite3.Connection, roster_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT leg_id FROM tour_roster WHERE id = ?", (roster_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"roster entry {roster_id} not found", code="tour_roster_not_found")
    for member in _roster_rows(conn, int(row["leg_id"])):
        if int(member["id"]) == roster_id:
            leg = conn.execute(
                "SELECT code FROM tour_legs WHERE id = ?", (row["leg_id"],)
            ).fetchone()
            member["leg_code"] = leg["code"] if leg else None
            return member
    raise NotFoundError(f"roster entry {roster_id} not found", code="tour_roster_not_found")


def set_roster_status(
    conn: sqlite3.Connection, actor: str, roster_id: int, status: str
) -> dict[str, Any]:
    """Move a roster entry; re-inviting re-checks capacity and conflicts."""
    _choice(status, ROSTER_STATUSES, "status")
    with mutate(conn):
        member = _roster_view(conn, roster_id)
        if status not in ROSTER_TRANSITIONS[str(member["status"])]:
            raise StateError(
                f"roster entry cannot move from {member['status']} to {status}",
                code="tour_roster_transition",
            )
        leg = _leg_view(conn, int(member["leg_id"]))
        if status == "confirmed" and leg["status"] in ("completed", "cancelled"):
            raise StateError(f"leg {leg['code']} is {leg['status']}", code="tour_leg_closed")
        if status == "invited":  # re-invite after decline/withdrawal
            capacity = int(leg["company_capacity"])
            if capacity and int(leg["roster_count"]) >= capacity:
                raise ConflictError(f"leg {leg['code']} company is full", code="tour_leg_full")
            _check_person_window(
                conn,
                int(member["person_id"]),
                int(leg["production_id"]),
                str(leg["starts_on"]),
                str(leg["ends_on"]),
                exclude_leg_id=int(leg["id"]),
            )
        conn.execute("UPDATE tour_roster SET status = ? WHERE id = ?", (status, roster_id))
        audit.record(
            conn,
            actor,
            "touring.roster_status",
            "tour_roster",
            roster_id,
            {"from": member["status"], "to": status},
        )
    return _roster_view(conn, roster_id)


def list_roster(conn: sqlite3.Connection, leg_code: str) -> list[dict[str, Any]]:
    """List one leg's company roster."""
    leg = get_leg(conn, leg_code)
    return _roster_rows(conn, int(leg["id"]))


# ------------------------------------------------------------------ summary


def tour_summary(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Roll a production's whole tour up: legs, freight, people, money."""
    production = productions.get_production(conn, production_code)
    legs = [
        leg
        for leg in list_legs(conn, production_code=production_code)
        if leg["status"] != "cancelled"
    ]
    shipments = [
        s
        for s in list_shipments(conn, production_code=production_code)
        if s["status"] != "cancelled"
    ]
    by_status: dict[str, int] = {}
    for shipment in shipments:
        by_status[str(shipment["status"])] = by_status.get(str(shipment["status"]), 0) + 1
    venue_fees = sum(int(leg["venue_fee_cents"]) for leg in legs)
    allowances = sum(int(leg["allowance_cents"]) for leg in legs)
    # Freight is counted once here from the shipments themselves; the
    # per-leg figure attributes inbound freight to its destination leg,
    # so the two views agree when every shipment names a destination.
    freight_cents = sum(int(s["cost_cents"]) for s in shipments)
    guarantees = sum(int(leg["guarantee_cents"]) for leg in legs)
    total = venue_fees + allowances + freight_cents
    return {
        "production_code": production["code"],
        "title": production["title"],
        "leg_count": len(legs),
        "cities": sorted({str(leg["venue_city"]) for leg in legs if leg["venue_city"]}),
        "tour_days": sum(int(leg["days"]) for leg in legs),
        "first_leg_on": legs[0]["starts_on"] if legs else None,
        "last_leg_on": legs[-1]["ends_on"] if legs else None,
        "company_peak": max((int(leg["confirmed_count"]) for leg in legs), default=0),
        "freight_shipments": len(shipments),
        "freight_by_status": by_status,
        "freight_weight_grams": sum(int(s["weight_grams"]) for s in shipments),
        "freight_volume_litres": sum(int(s["volume_litres"]) for s in shipments),
        "venue_fees_cents": venue_fees,
        "allowances_cents": allowances,
        "freight_cents": freight_cents,
        "guarantees_cents": guarantees,
        "total_cost_cents": total,
        "net_cents": guarantees - total,
        "legs": legs,
    }


__all__ = [
    "FREIGHT_CATEGORIES",
    "FREIGHT_STATUSES",
    "LEG_STATUSES",
    "ROSTER_ROLES",
    "ROSTER_STATUSES",
    "add_freight_item",
    "add_leg",
    "add_roster_member",
    "add_shipment",
    "get_leg",
    "get_shipment",
    "list_legs",
    "list_roster",
    "list_shipments",
    "reschedule_leg",
    "set_leg_status",
    "set_roster_status",
    "set_shipment_status",
    "tour_summary",
]
