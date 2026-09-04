"""Dressing rooms: allocation, occupants, turnovers and keys.

Backstage space is finite and contested: one star room, a handful of
principal rooms, ensemble rooms with a fixed number of mirror
stations, quick-change booths in the wings. A room is **allocated**
to a production for a date range, exclusively or shared. An exclusive
allocation blocks every overlapping allocation of that room, and an
overlapping exclusive allocation blocks a new one; shared ensemble
rooms may host two productions at once, but the people in them may
not exceed the stations on any overlapping day.

**Occupants** are company members -- a confirmed casting or a
signed/active contract overlapping the allocation -- unless they are
explicitly billed as guests. Nobody occupies two rooms on overlapping
dates, principals do not get squeezed into the ensemble room by
accident (billing must fit the room kind), and station labels are
unique inside an allocation so the call-board plan is unambiguous.

Between productions a room needs a **turnover** (clean, inspect,
repair, reset). A pending or failed turnover scheduled on or before
an allocation's first day blocks confirming that allocation; waiving
one takes a written reason. Releasing an allocation can schedule the
clean automatically. **Keys** are issued only to current occupants,
against a deposit; returning a key refunds it, losing one forfeits
it, and overdue keys are listed by name.

Reports give the daily room board, a production's dressing plan
(including company members with nowhere to dress), a venue's room
utilisation over a period, the turnover queue and overdue keys.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, people, productions, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

ROOM_KINDS = ("star", "principal", "ensemble", "quick_change", "wig_makeup", "wardrobe")
ROOM_STATUSES = ("active", "maintenance", "retired")
ALLOCATION_STATUSES = ("planned", "confirmed", "released", "cancelled")
BILLINGS = ("principal", "ensemble", "creative", "crew", "guest")
TURNOVER_KINDS = ("clean", "inspect", "repair", "reset")
TURNOVER_STATUSES = ("pending", "done", "failed", "waived")

LIVE_ALLOCATIONS = ("planned", "confirmed")
# A star room is a star room: it does not hold an ensemble.
MAX_STATIONS = {"star": 2, "principal": 6, "quick_change": 8}
# Which billings may occupy which room kinds.
BILLING_ROOMS = {
    "principal": ("star", "principal", "ensemble"),
    "ensemble": ("ensemble", "principal"),
    "creative": ("principal", "ensemble", "wig_makeup", "wardrobe"),
    "crew": ("ensemble", "wardrobe", "quick_change"),
    "guest": ("star", "principal", "ensemble"),
}


def _day(value: str, field: str) -> str:
    return parse_date(value, field).isoformat()


def _range(starts_on: str, ends_on: str) -> tuple[str, str]:
    start = _day(starts_on, "starts_on")
    end = _day(ends_on, "ends_on")
    if end < start:
        raise ValidationError("ends_on is before starts_on", code="bad_date_range")
    return start, end


# -------------------------------------------------------------------- rooms


def _room_view(conn: sqlite3.Connection, room_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, v.code AS venue_code, v.name AS venue_name,
               (SELECT COUNT(*) FROM dressing_allocations a
                 WHERE a.room_id = r.id AND a.status IN ('planned', 'confirmed'))
                   AS live_allocations,
               (SELECT COUNT(*) FROM dressing_turnovers t
                 WHERE t.room_id = r.id AND t.status IN ('pending', 'failed'))
                   AS open_turnovers,
               (SELECT COUNT(*) FROM dressing_keys k
                 WHERE k.room_id = r.id AND k.status = 'issued') AS keys_out
          FROM dressing_rooms r
          JOIN venues v ON v.id = r.venue_id
         WHERE r.id = ?
        """,
        (room_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"dressing room #{room_id} does not exist", code="room_not_found")
    view["accessible"] = bool(view["accessible"])
    view["has_shower"] = bool(view["has_shower"])
    return view


def get_room(conn: sqlite3.Connection, venue_code: str, room_code: str) -> dict[str, Any]:
    """Fetch one dressing room by venue + room code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM dressing_rooms WHERE venue_id = ? AND code = ?",
        (venue["id"], clean_code(room_code, "room code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"dressing room {room_code} does not exist at {venue['code']}", code="room_not_found"
        )
    return _room_view(conn, int(row["id"]))


def add_room(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    name: str,
    kind: str,
    stations: int,
    floor_label: str = "",
    accessible: bool = False,
    has_shower: bool = False,
) -> dict[str, Any]:
    """Register a dressing room with its mirror-station capacity."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        code = clean_code(code, "room code")
        kind = _choice(kind, ROOM_KINDS, "kind")
        stations = bounded_int(stations, "stations", minimum=1, maximum=60)
        cap = MAX_STATIONS.get(kind)
        if cap is not None and stations > cap:
            raise ValidationError(
                f"a {kind} room holds at most {cap} stations, not {stations}",
                code="stations_over_kind_cap",
            )
        if conn.execute(
            "SELECT 1 FROM dressing_rooms WHERE venue_id = ? AND code = ?", (venue["id"], code)
        ).fetchone():
            raise ConflictError(
                f"room {code} already exists at {venue['code']}", code="duplicate_room"
            )
        cursor = conn.execute(
            "INSERT INTO dressing_rooms (venue_id, code, name, kind, stations,"
            " floor_label, accessible, has_shower) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                venue["id"],
                code,
                clean_text(name, "name"),
                kind,
                stations,
                clean_text(floor_label, "floor_label", max_length=60, allow_empty=True),
                int(accessible),
                int(has_shower),
            ),
        )
        room_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "dressing.room_add", "dressing_room", room_id, {"code": code, "kind": kind}
        )
    return _room_view(conn, room_id)


def set_room_status(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    room_code: str,
    *,
    status: str,
) -> dict[str, Any]:
    """Move a room to maintenance/retired (or back to active).

    A room with live allocations cannot be retired from under a
    company; maintenance is allowed but blocks confirming new
    allocations until it returns to active.
    """
    status = _choice(status, ROOM_STATUSES, "status")
    with mutate(conn):
        room = get_room(conn, venue_code, room_code)
        if room["status"] == status:
            raise StateError(f"room {room['code']} is already {status}", code="bad_transition")
        if status == "retired" and int(room["live_allocations"]) > 0:
            raise StateError(
                f"room {room['code']} still has {room['live_allocations']} live allocation(s)",
                code="room_in_use",
            )
        conn.execute("UPDATE dressing_rooms SET status = ? WHERE id = ?", (status, room["id"]))
        audit.record(
            conn,
            actor,
            "dressing.room_status",
            "dressing_room",
            int(room["id"]),
            {"status": status},
        )
    return _room_view(conn, int(room["id"]))


def list_rooms(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List dressing rooms, star rooms first."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("r.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if kind is not None:
        clauses.append("r.kind = ?")
        params.append(_choice(kind, ROOM_KINDS, "kind"))
    if status is not None:
        clauses.append("r.status = ?")
        params.append(_choice(status, ROOM_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT r.id FROM dressing_rooms r {where}
         ORDER BY CASE r.kind WHEN 'star' THEN 0 WHEN 'principal' THEN 1
                  WHEN 'ensemble' THEN 2 WHEN 'quick_change' THEN 3
                  WHEN 'wig_makeup' THEN 4 ELSE 5 END, r.code
        """,
        params,
    ).fetchall()
    return [_room_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------- allocations


def _allocation_view(conn: sqlite3.Connection, allocation_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, r.code AS room_code, r.name AS room_name, r.kind AS room_kind,
               r.stations, r.status AS room_status, v.code AS venue_code,
               pr.code AS production_code, pr.title AS production_title,
               (SELECT COUNT(*) FROM dressing_occupants o
                 WHERE o.allocation_id = a.id) AS occupants
          FROM dressing_allocations a
          JOIN dressing_rooms r ON r.id = a.room_id
          JOIN venues v ON v.id = r.venue_id
          JOIN productions pr ON pr.id = a.production_id
         WHERE a.id = ?
        """,
        (allocation_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"dressing allocation #{allocation_id} does not exist", code="allocation_not_found"
        )
    view["exclusive"] = bool(view["exclusive"])
    view["stations_free"] = int(view["stations"]) - _room_load(
        conn, int(view["room_id"]), str(view["starts_on"]), str(view["ends_on"])
    )
    return view


def get_allocation(conn: sqlite3.Connection, allocation_id: int) -> dict[str, Any]:
    """Fetch one allocation with its occupant count."""
    return _allocation_view(conn, allocation_id)


def _overlapping_allocations(
    conn: sqlite3.Connection, room_id: int, starts_on: str, ends_on: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.*, pr.code AS production_code FROM dressing_allocations a
          JOIN productions pr ON pr.id = a.production_id
         WHERE a.room_id = ? AND a.status IN ('planned', 'confirmed')
           AND a.starts_on <= ? AND a.ends_on >= ?
         ORDER BY a.starts_on, a.id
        """,
        (room_id, ends_on, starts_on),
    ).fetchall()
    return rows_list(rows)


def _room_load(conn: sqlite3.Connection, room_id: int, starts_on: str, ends_on: str) -> int:
    """Peak occupants in a room across allocations overlapping a range."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM dressing_occupants o
          JOIN dressing_allocations a ON a.id = o.allocation_id
         WHERE a.room_id = ? AND a.status IN ('planned', 'confirmed')
           AND a.starts_on <= ? AND a.ends_on >= ?
        """,
        (room_id, ends_on, starts_on),
    ).fetchone()
    return int(row["n"]) if row is not None else 0


def allocate_room(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    room_code: str,
    production_code: str,
    starts_on: str,
    ends_on: str,
    exclusive: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Allocate a room to a production for a date range.

    Exclusive allocations clash with any overlapping live allocation;
    shared allocations may overlap each other (capacity is enforced
    when occupants are added).
    """
    with mutate(conn):
        room = get_room(conn, venue_code, room_code)
        if room["status"] == "retired":
            raise StateError(f"room {room['code']} is retired", code="room_retired")
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        start, end = _range(starts_on, ends_on)
        for other in _overlapping_allocations(conn, int(room["id"]), start, end):
            if exclusive or other["exclusive"]:
                raise ConflictError(
                    f"room {room['code']} is already allocated to"
                    f" {other['production_code']} {other['starts_on']}..{other['ends_on']}"
                    f" ({'exclusive' if other['exclusive'] else 'shared'})",
                    code="room_clash",
                )
            if other["production_id"] == production["id"]:
                raise ConflictError(
                    f"{production['code']} already holds room {room['code']}"
                    f" {other['starts_on']}..{other['ends_on']}",
                    code="duplicate_allocation",
                )
        cursor = conn.execute(
            "INSERT INTO dressing_allocations (room_id, production_id, starts_on,"
            " ends_on, exclusive, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                room["id"],
                production["id"],
                start,
                end,
                int(exclusive),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        allocation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "dressing.allocate",
            "dressing_allocation",
            allocation_id,
            {"room": room["code"], "production": production["code"], "exclusive": exclusive},
        )
    return _allocation_view(conn, allocation_id)


def _blocking_turnovers(
    conn: sqlite3.Connection, allocation: dict[str, Any]
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM dressing_turnovers
         WHERE room_id = ? AND status IN ('pending', 'failed')
           AND scheduled_on <= ?
         ORDER BY scheduled_on, id
        """,
        (allocation["room_id"], allocation["starts_on"]),
    ).fetchall()
    return rows_list(rows)


def confirm_allocation(conn: sqlite3.Connection, actor: str, allocation_id: int) -> dict[str, Any]:
    """Confirm a planned allocation once the room is ready for it."""
    with mutate(conn):
        allocation = _allocation_view(conn, allocation_id)
        if allocation["status"] != "planned":
            raise StateError(
                f"allocation #{allocation_id} is {allocation['status']}; only planned confirms",
                code="bad_transition",
            )
        if allocation["room_status"] != "active":
            raise StateError(
                f"room {allocation['room_code']} is {allocation['room_status']}",
                code="room_not_active",
            )
        blockers = _blocking_turnovers(conn, allocation)
        if blockers:
            first = blockers[0]
            raise StateError(
                f"turnover #{first['id']} ({first['kind']}, {first['status']},"
                f" scheduled {first['scheduled_on']}) blocks room {allocation['room_code']}",
                code="turnover_blocking",
            )
        conn.execute(
            "UPDATE dressing_allocations SET status = 'confirmed' WHERE id = ?", (allocation_id,)
        )
        audit.record(
            conn, actor, "dressing.allocation_confirm", "dressing_allocation", allocation_id, {}
        )
    return _allocation_view(conn, allocation_id)


def release_allocation(
    conn: sqlite3.Connection,
    actor: str,
    allocation_id: int,
    *,
    schedule_turnover: str | None = None,
) -> dict[str, Any]:
    """Release a confirmed allocation, optionally booking the clean."""
    with mutate(conn):
        allocation = _allocation_view(conn, allocation_id)
        if allocation["status"] != "confirmed":
            raise StateError(
                f"allocation #{allocation_id} is {allocation['status']}; only confirmed releases",
                code="bad_transition",
            )
        turnover_kind = (
            _choice(schedule_turnover, TURNOVER_KINDS, "schedule_turnover")
            if schedule_turnover is not None
            else None
        )
        conn.execute(
            "UPDATE dressing_allocations SET status = 'released' WHERE id = ?", (allocation_id,)
        )
        turnover_id = None
        if turnover_kind is not None:
            day_after = (
                parse_date(str(allocation["ends_on"]), "ends_on") + timedelta(days=1)
            ).isoformat()
            cursor = conn.execute(
                "INSERT INTO dressing_turnovers (room_id, allocation_id, kind, scheduled_on)"
                " VALUES (?, ?, ?, ?)",
                (allocation["room_id"], allocation_id, turnover_kind, day_after),
            )
            turnover_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "dressing.allocation_release",
            "dressing_allocation",
            allocation_id,
            {"turnover_id": turnover_id},
        )
    result = _allocation_view(conn, allocation_id)
    result["turnover_id"] = turnover_id
    return result


def cancel_allocation(conn: sqlite3.Connection, actor: str, allocation_id: int) -> dict[str, Any]:
    """Cancel a planned/confirmed allocation, freeing the room."""
    with mutate(conn):
        allocation = _allocation_view(conn, allocation_id)
        if allocation["status"] not in LIVE_ALLOCATIONS:
            raise StateError(
                f"allocation #{allocation_id} is {allocation['status']}; it cannot cancel",
                code="bad_transition",
            )
        conn.execute(
            "UPDATE dressing_allocations SET status = 'cancelled' WHERE id = ?", (allocation_id,)
        )
        audit.record(
            conn, actor, "dressing.allocation_cancel", "dressing_allocation", allocation_id, {}
        )
    return _allocation_view(conn, allocation_id)


def list_allocations(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    venue_code: str | None = None,
    room_code: str | None = None,
    status: str | None = None,
    on: str | None = None,
) -> list[dict[str, Any]]:
    """List allocations, earliest first, optionally covering one day."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("a.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if venue_code is not None:
        clauses.append("r.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if room_code is not None:
        clauses.append("r.code = ?")
        params.append(clean_code(room_code, "room code"))
    if status is not None:
        clauses.append("a.status = ?")
        params.append(_choice(status, ALLOCATION_STATUSES, "status"))
    if on is not None:
        day = _day(on, "on")
        clauses.append("a.starts_on <= ? AND a.ends_on >= ?")
        params.extend([day, day])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT a.id FROM dressing_allocations a
          JOIN dressing_rooms r ON r.id = a.room_id {where}
         ORDER BY a.starts_on, a.id
        """,
        params,
    ).fetchall()
    return [_allocation_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- occupants


def _is_company_member(
    conn: sqlite3.Connection, person_id: int, allocation: dict[str, Any]
) -> bool:
    cast = conn.execute(
        """
        SELECT 1 FROM casting ca JOIN roles r ON r.id = ca.role_id
         WHERE ca.person_id = ? AND r.production_id = ? AND ca.status = 'confirmed'
        """,
        (person_id, allocation["production_id"]),
    ).fetchone()
    if cast is not None:
        return True
    contract = conn.execute(
        """
        SELECT 1 FROM contracts
         WHERE person_id = ? AND production_id = ?
           AND status IN ('signed', 'active')
           AND starts_on <= ? AND ends_on >= ?
        """,
        (person_id, allocation["production_id"], allocation["ends_on"], allocation["starts_on"]),
    ).fetchone()
    return contract is not None


def _occupant_view(conn: sqlite3.Connection, occupant_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT o.*, p.code AS person_code, p.name AS person_name,
               a.room_id, a.production_id, a.starts_on, a.ends_on,
               a.status AS allocation_status, r.code AS room_code,
               r.kind AS room_kind, pr.code AS production_code
          FROM dressing_occupants o
          JOIN people p ON p.id = o.person_id
          JOIN dressing_allocations a ON a.id = o.allocation_id
          JOIN dressing_rooms r ON r.id = a.room_id
          JOIN productions pr ON pr.id = a.production_id
         WHERE o.id = ?
        """,
        (occupant_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"occupant #{occupant_id} does not exist", code="occupant_not_found")
    return view


def add_occupant(
    conn: sqlite3.Connection,
    actor: str,
    allocation_id: int,
    *,
    person_code: str,
    billing: str = "ensemble",
    station_label: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Put a company member (or billed guest) into an allocated room."""
    with mutate(conn):
        allocation = _allocation_view(conn, allocation_id)
        if allocation["status"] not in LIVE_ALLOCATIONS:
            raise StateError(
                f"allocation #{allocation_id} is {allocation['status']}", code="allocation_closed"
            )
        billing = _choice(billing, BILLINGS, "billing")
        if allocation["room_kind"] not in BILLING_ROOMS[billing]:
            raise ValidationError(
                f"a {billing} does not dress in a {allocation['room_kind']} room",
                code="billing_room_mismatch",
            )
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"{person['code']} is inactive", code="person_inactive")
        if billing != "guest" and not _is_company_member(conn, int(person["id"]), allocation):
            raise StateError(
                f"{person['code']} is not cast or contracted on"
                f" {allocation['production_code']}; bill them as a guest if they are visiting",
                code="not_company_member",
            )
        clash = conn.execute(
            """
        SELECT o.id, r.code AS room_code FROM dressing_occupants o
          JOIN dressing_allocations a ON a.id = o.allocation_id
          JOIN dressing_rooms r ON r.id = a.room_id
         WHERE o.person_id = ? AND a.status IN ('planned', 'confirmed')
           AND a.starts_on <= ? AND a.ends_on >= ?
        """,
            (person["id"], allocation["ends_on"], allocation["starts_on"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already dresses in room {clash['room_code']}"
                " on overlapping dates",
                code="occupant_clash",
            )
        label = clean_text(station_label, "station_label", max_length=40, allow_empty=True)
        if (
            label
            and conn.execute(
                "SELECT 1 FROM dressing_occupants WHERE allocation_id = ? AND station_label = ?",
                (allocation_id, label),
            ).fetchone()
        ):
            raise ConflictError(
                f"station {label} is already taken in this allocation", code="station_taken"
            )
        load = _room_load(
            conn,
            int(allocation["room_id"]),
            str(allocation["starts_on"]),
            str(allocation["ends_on"]),
        )
        if load >= int(allocation["stations"]):
            raise ConflictError(
                f"room {allocation['room_code']} is full:"
                f" {load} occupants for {allocation['stations']} stations",
                code="room_full",
            )
        cursor = conn.execute(
            "INSERT INTO dressing_occupants (allocation_id, person_id, billing,"
            " station_label, notes) VALUES (?, ?, ?, ?, ?)",
            (
                allocation_id,
                person["id"],
                billing,
                label,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        occupant_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "dressing.occupant_add",
            "dressing_occupant",
            occupant_id,
            {"person": person["code"], "billing": billing},
        )
    return _occupant_view(conn, occupant_id)


def remove_occupant(conn: sqlite3.Connection, actor: str, occupant_id: int) -> dict[str, Any]:
    """Remove an occupant from a live allocation."""
    with mutate(conn):
        occupant = _occupant_view(conn, occupant_id)
        if occupant["allocation_status"] not in LIVE_ALLOCATIONS:
            raise StateError(
                f"allocation #{occupant['allocation_id']} is {occupant['allocation_status']}",
                code="allocation_closed",
            )
        conn.execute("DELETE FROM dressing_occupants WHERE id = ?", (occupant_id,))
        audit.record(
            conn,
            actor,
            "dressing.occupant_remove",
            "dressing_occupant",
            occupant_id,
            {"person": occupant["person_code"]},
        )
    return occupant


def list_occupants(
    conn: sqlite3.Connection, *, allocation_id: int | None = None, person_code: str | None = None
) -> list[dict[str, Any]]:
    """List occupants, principals first."""
    clauses: list[str] = []
    params: list[Any] = []
    if allocation_id is not None:
        clauses.append("o.allocation_id = ?")
        params.append(allocation_id)
    if person_code is not None:
        clauses.append("o.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT o.id FROM dressing_occupants o {where}
         ORDER BY CASE o.billing WHEN 'principal' THEN 0 WHEN 'guest' THEN 1
                  WHEN 'creative' THEN 2 WHEN 'ensemble' THEN 3 ELSE 4 END, o.id
        """,
        params,
    ).fetchall()
    return [_occupant_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- turnovers


def _turnover_view(conn: sqlite3.Connection, turnover_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT t.*, r.code AS room_code, v.code AS venue_code,
               pr.code AS production_code
          FROM dressing_turnovers t
          JOIN dressing_rooms r ON r.id = t.room_id
          JOIN venues v ON v.id = r.venue_id
          LEFT JOIN dressing_allocations a ON a.id = t.allocation_id
          LEFT JOIN productions pr ON pr.id = a.production_id
         WHERE t.id = ?
        """,
        (turnover_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"turnover #{turnover_id} does not exist", code="turnover_not_found")
    return view


def schedule_turnover(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    room_code: str,
    kind: str,
    scheduled_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Book a clean/inspect/repair/reset for a room."""
    with mutate(conn):
        room = get_room(conn, venue_code, room_code)
        kind = _choice(kind, TURNOVER_KINDS, "kind")
        day = _day(scheduled_on, "scheduled_on")
        cursor = conn.execute(
            "INSERT INTO dressing_turnovers (room_id, kind, scheduled_on, notes)"
            " VALUES (?, ?, ?, ?)",
            (room["id"], kind, day, clean_text(notes, "notes", max_length=500, allow_empty=True)),
        )
        turnover_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "dressing.turnover_schedule",
            "dressing_turnover",
            turnover_id,
            {"kind": kind},
        )
    return _turnover_view(conn, turnover_id)


def complete_turnover(
    conn: sqlite3.Connection,
    actor: str,
    turnover_id: int,
    *,
    outcome: str,
    completed_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record a turnover done or failed; waiving needs a reason."""
    outcome = _choice(outcome, ("done", "failed", "waived"), "outcome")
    with mutate(conn):
        turnover = _turnover_view(conn, turnover_id)
        if turnover["status"] not in ("pending", "failed"):
            raise StateError(
                f"turnover #{turnover_id} is {turnover['status']}", code="bad_transition"
            )
        day = _day(completed_on, "completed_on")
        if day < str(turnover["scheduled_on"]):
            raise ValidationError("completion cannot predate the schedule", code="bad_time")
        clean_notes = clean_text(notes, "notes", max_length=500, allow_empty=True)
        if outcome == "waived" and not clean_notes:
            raise ValidationError(
                "waiving a turnover needs a reason in notes", code="reason_required"
            )
        conn.execute(
            "UPDATE dressing_turnovers SET status = ?, completed_on = ?,"
            " completed_by = ?, notes = ? WHERE id = ?",
            (outcome, day, actor, clean_notes or turnover["notes"], turnover_id),
        )
        audit.record(
            conn,
            actor,
            "dressing.turnover_complete",
            "dressing_turnover",
            turnover_id,
            {"outcome": outcome},
        )
    return _turnover_view(conn, turnover_id)


def turnover_queue(
    conn: sqlite3.Connection, *, venue_code: str | None = None
) -> list[dict[str, Any]]:
    """Pending/failed turnovers, earliest first."""
    clauses = ["t.status IN ('pending', 'failed')"]
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("r.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    rows = conn.execute(
        f"""
        SELECT t.id FROM dressing_turnovers t
          JOIN dressing_rooms r ON r.id = t.room_id
         WHERE {' AND '.join(clauses)}
         ORDER BY t.scheduled_on, t.id
        """,
        params,
    ).fetchall()
    return [_turnover_view(conn, int(row["id"])) for row in rows]


# --------------------------------------------------------------------- keys


def _key_view(conn: sqlite3.Connection, key_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT k.*, r.code AS room_code, v.code AS venue_code,
               p.code AS person_code, p.name AS person_name
          FROM dressing_keys k
          JOIN dressing_rooms r ON r.id = k.room_id
          JOIN venues v ON v.id = r.venue_id
          JOIN people p ON p.id = k.person_id
         WHERE k.id = ?
        """,
        (key_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"dressing key #{key_id} does not exist", code="key_not_found")
    return view


def issue_key(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    room_code: str,
    person_code: str,
    issued_on: str,
    due_on: str,
    deposit_cents: int = 0,
) -> dict[str, Any]:
    """Issue a room key to a current occupant, against a deposit."""
    with mutate(conn):
        room = get_room(conn, venue_code, room_code)
        person = people.get_person(conn, person_code)
        issued, due = _range(issued_on, due_on)
        deposit_cents = bounded_int(deposit_cents, "deposit_cents", minimum=0, maximum=1_000_000)
        occupant = conn.execute(
            """
        SELECT o.id FROM dressing_occupants o
          JOIN dressing_allocations a ON a.id = o.allocation_id
         WHERE o.person_id = ? AND a.room_id = ?
           AND a.status IN ('planned', 'confirmed')
           AND a.starts_on <= ? AND a.ends_on >= ?
        """,
            (person["id"], room["id"], due, issued),
        ).fetchone()
        if occupant is None:
            raise StateError(
                f"{person['code']} does not dress in room {room['code']} over those dates;"
                " keys go to occupants only",
                code="not_occupant",
            )
        held = conn.execute(
            "SELECT id FROM dressing_keys WHERE room_id = ? AND person_id = ?"
            " AND status = 'issued'",
            (room["id"], person["id"]),
        ).fetchone()
        if held is not None:
            raise ConflictError(
                f"{person['code']} already holds key #{held['id']} for room {room['code']}",
                code="key_already_held",
            )
        cursor = conn.execute(
            "INSERT INTO dressing_keys (room_id, person_id, issued_on, due_on, deposit_cents)"
            " VALUES (?, ?, ?, ?, ?)",
            (room["id"], person["id"], issued, due, deposit_cents),
        )
        key_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "dressing.key_issue",
            "dressing_key",
            key_id,
            {"person": person["code"], "room": room["code"], "deposit_cents": deposit_cents},
        )
    return _key_view(conn, key_id)


def return_key(
    conn: sqlite3.Connection, actor: str, key_id: int, *, returned_on: str
) -> dict[str, Any]:
    """Return a key; the deposit is refunded in full."""
    with mutate(conn):
        key = _key_view(conn, key_id)
        if key["status"] != "issued":
            raise StateError(f"key #{key_id} is {key['status']}", code="bad_transition")
        day = _day(returned_on, "returned_on")
        if day < str(key["issued_on"]):
            raise ValidationError("return cannot predate issue", code="bad_time")
        conn.execute(
            "UPDATE dressing_keys SET status = 'returned', returned_on = ? WHERE id = ?",
            (day, key_id),
        )
        audit.record(conn, actor, "dressing.key_return", "dressing_key", key_id, {})
    return _key_view(conn, key_id)


def lose_key(conn: sqlite3.Connection, actor: str, key_id: int, *, lost_on: str) -> dict[str, Any]:
    """Report a key lost; the deposit is forfeited toward re-keying."""
    with mutate(conn):
        key = _key_view(conn, key_id)
        if key["status"] != "issued":
            raise StateError(f"key #{key_id} is {key['status']}", code="bad_transition")
        day = _day(lost_on, "lost_on")
        if day < str(key["issued_on"]):
            raise ValidationError("loss cannot predate issue", code="bad_time")
        conn.execute(
            "UPDATE dressing_keys SET status = 'lost', returned_on = ?,"
            " forfeited_cents = deposit_cents WHERE id = ?",
            (day, key_id),
        )
        audit.record(
            conn,
            actor,
            "dressing.key_lost",
            "dressing_key",
            key_id,
            {"forfeited_cents": key["deposit_cents"]},
        )
    return _key_view(conn, key_id)


def overdue_keys(conn: sqlite3.Connection, *, as_of: str) -> list[dict[str, Any]]:
    """Keys still out past their due date, most overdue first."""
    day = _day(as_of, "as_of")
    rows = conn.execute(
        "SELECT id FROM dressing_keys WHERE status = 'issued' AND due_on < ?"
        " ORDER BY due_on, id",
        (day,),
    ).fetchall()
    result = []
    for row in rows:
        view = _key_view(conn, int(row["id"]))
        view["days_overdue"] = (
            parse_date(day, "as_of") - parse_date(str(view["due_on"]), "due_on")
        ).days
        result.append(view)
    return result


# ------------------------------------------------------------------ reports


def board(
    conn: sqlite3.Connection, *, on: str, venue_code: str | None = None
) -> list[dict[str, Any]]:
    """The room board for one day: who dresses where."""
    day = _day(on, "on")
    rooms = list_rooms(conn, venue_code=venue_code)
    result = []
    for room in rooms:
        allocations = [
            allocation
            for allocation in list_allocations(conn, room_code=str(room["code"]), on=day)
            if allocation["status"] in LIVE_ALLOCATIONS
            and allocation["venue_code"] == room["venue_code"]
        ]
        occupants: list[dict[str, Any]] = []
        for allocation in allocations:
            occupants.extend(list_occupants(conn, allocation_id=int(allocation["id"])))
        result.append(
            {
                "venue_code": room["venue_code"],
                "room_code": room["code"],
                "room_name": room["name"],
                "kind": room["kind"],
                "status": room["status"],
                "stations": room["stations"],
                "productions": sorted({str(a["production_code"]) for a in allocations}),
                "occupants": occupants,
                "occupant_count": len(occupants),
                "stations_free": int(room["stations"]) - len(occupants),
            }
        )
    return result


def production_plan(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """A production's dressing plan and who still has nowhere to dress."""
    production = productions.get_production(conn, production_code)
    allocations = [
        allocation
        for allocation in list_allocations(conn, production_code=production_code)
        if allocation["status"] in LIVE_ALLOCATIONS
    ]
    housed: set[int] = set()
    plan = []
    for allocation in allocations:
        occupants = list_occupants(conn, allocation_id=int(allocation["id"]))
        housed.update(int(o["person_id"]) for o in occupants)
        plan.append({**allocation, "occupant_list": occupants})
    company_rows = conn.execute(
        """
        SELECT DISTINCT p.id, p.code, p.name FROM people p
         WHERE p.status = 'active' AND (
            EXISTS (SELECT 1 FROM casting ca JOIN roles r ON r.id = ca.role_id
                     WHERE ca.person_id = p.id AND r.production_id = ?
                       AND ca.status = 'confirmed')
            OR EXISTS (SELECT 1 FROM contracts c
                        WHERE c.person_id = p.id AND c.production_id = ?
                          AND c.status IN ('signed', 'active')))
         ORDER BY p.name
        """,
        (production["id"], production["id"]),
    ).fetchall()
    unassigned = [row_dict(row) for row in company_rows if int(row["id"]) not in housed]
    keys_out = conn.execute(
        """
        SELECT COUNT(*) AS n, COALESCE(SUM(k.deposit_cents), 0) AS deposits
          FROM dressing_keys k
          JOIN dressing_occupants o ON o.person_id = k.person_id
          JOIN dressing_allocations a ON a.id = o.allocation_id
         WHERE k.status = 'issued' AND a.production_id = ?
           AND a.status IN ('planned', 'confirmed')
        """,
        (production["id"],),
    ).fetchone()
    return {
        "production_code": production["code"],
        "title": production["title"],
        "allocations": plan,
        "rooms": len({int(a["room_id"]) for a in allocations}),
        "occupants": len(housed),
        "unassigned": unassigned,
        "keys_out": int(keys_out["n"]) if keys_out is not None else 0,
        "deposits_held_cents": int(keys_out["deposits"]) if keys_out is not None else 0,
    }


def venue_report(
    conn: sqlite3.Connection, venue_code: str, *, since: str, until: str
) -> dict[str, Any]:
    """Room utilisation at a venue over a period."""
    venue = venues.get_venue(conn, venue_code)
    start, end = _range(since, until)
    period_days = (parse_date(end, "until") - parse_date(start, "since")).days + 1
    rooms = []
    for room in list_rooms(conn, venue_code=venue_code):
        allocations = [
            allocation
            for allocation in list_allocations(
                conn, venue_code=venue_code, room_code=str(room["code"])
            )
            if allocation["status"] in ("planned", "confirmed", "released")
            and str(allocation["starts_on"]) <= end
            and str(allocation["ends_on"]) >= start
        ]
        allocated_days = 0
        for allocation in allocations:
            first = max(str(allocation["starts_on"]), start)
            last = min(str(allocation["ends_on"]), end)
            allocated_days += (
                parse_date(last, "ends_on") - parse_date(first, "starts_on")
            ).days + 1
        rooms.append(
            {
                "room_code": room["code"],
                "kind": room["kind"],
                "status": room["status"],
                "stations": room["stations"],
                "allocations": len(allocations),
                "allocated_days": allocated_days,
                "utilisation_pct": round(min(allocated_days, period_days) * 100.0 / period_days, 1),
                "keys_out": room["keys_out"],
                "open_turnovers": room["open_turnovers"],
            }
        )
    lost = conn.execute(
        """
        SELECT COUNT(*) AS n, COALESCE(SUM(k.forfeited_cents), 0) AS forfeited
          FROM dressing_keys k JOIN dressing_rooms r ON r.id = k.room_id
         WHERE r.venue_id = ? AND k.status = 'lost'
        """,
        (venue["id"],),
    ).fetchone()
    return {
        "venue_code": venue["code"],
        "since": start,
        "until": end,
        "period_days": period_days,
        "rooms": rooms,
        "lost_keys": int(lost["n"]) if lost is not None else 0,
        "forfeited_cents": int(lost["forfeited"]) if lost is not None else 0,
    }
