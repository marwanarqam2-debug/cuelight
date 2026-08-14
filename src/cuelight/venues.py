"""Venues, stages, seating sections and seats.

A venue holds one or more stages (a main house, a studio space). Each
stage has seating sections; each section has physical seats generated
row by row. Rules enforced here:

* Venue codes are unique; stage codes are unique within a venue;
  section codes are unique within a stage; seat labels are unique
  within a section.
* A closed venue cannot gain stages; a retired stage cannot gain
  sections or seats.
* The number of sellable seats on a stage may not exceed its licensed
  capacity when one is set (fire-licence rule).
* Seat generation refuses to overwrite an existing row label, so a
  seating plan is built additively and mistakes surface as conflicts.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_code, clean_text
from cuelight.validation import choice as _choice

VENUE_STATUSES = ("open", "dark", "closed")
STAGE_TYPES = ("proscenium", "thrust", "in_the_round", "black_box", "outdoor")
STAGE_STATUSES = ("active", "maintenance", "retired")
SECTION_KINDS = ("stalls", "circle", "balcony", "box", "gallery", "standing")
SEAT_STATUSES = ("available", "out_of_service", "removed")


def get_venue(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a venue by code or raise :class:`NotFoundError`."""
    row = conn.execute("SELECT * FROM venues WHERE code = ?", (clean_code(code),)).fetchone()
    if row is None:
        raise NotFoundError(f"venue {code} not found", code="venue_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_stage(conn: sqlite3.Connection, venue_code: str, stage_code: str) -> dict[str, Any]:
    """Fetch a stage by venue + stage code."""
    venue = get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT * FROM stages WHERE venue_id = ? AND code = ?",
        (venue["id"], clean_code(stage_code, "stage code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"stage {stage_code} not found at venue {venue_code}", code="stage_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["venue_code"] = venue["code"]
    return result


def get_section(
    conn: sqlite3.Connection, venue_code: str, stage_code: str, section_code: str
) -> dict[str, Any]:
    """Fetch a seating section by venue + stage + section code."""
    stage = get_stage(conn, venue_code, stage_code)
    row = conn.execute(
        "SELECT * FROM seating_sections WHERE stage_id = ? AND code = ?",
        (stage["id"], clean_code(section_code, "section code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"section {section_code} not found on stage {stage_code}",
            code="section_not_found",
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["venue_code"] = venue_code.upper()
    result["stage_code"] = stage["code"]
    return result


def add_venue(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    city: str = "",
    address: str = "",
    timezone: str = "UTC",
) -> dict[str, Any]:
    """Create a venue."""
    venue_code = clean_code(code)
    venue_name = clean_text(name, "name")
    with mutate(conn):
        existing = conn.execute("SELECT id FROM venues WHERE code = ?", (venue_code,)).fetchone()
        if existing is not None:
            raise ConflictError(f"venue {venue_code} already exists", code="venue_exists")
        cursor = conn.execute(
            "INSERT INTO venues (code, name, city, address, timezone) VALUES (?, ?, ?, ?, ?)",
            (
                venue_code,
                venue_name,
                clean_text(city, "city", allow_empty=True),
                clean_text(address, "address", max_length=300, allow_empty=True),
                clean_text(timezone, "timezone", max_length=64),
            ),
        )
        venue_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "venue.add", "venue", venue_id, {"code": venue_code})
    return get_venue(conn, venue_code)


def set_venue_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a venue between open / dark / closed.

    A venue with active stages cannot be closed outright; darken it or
    retire the stages first, so performances are never stranded silently.
    """
    _choice(status, VENUE_STATUSES, "status")
    with mutate(conn):
        # Guard reads happen inside the write transaction, so a
        # concurrent writer cannot change the venue between the
        # check and the update (BEGIN IMMEDIATE serialises writers).
        venue = get_venue(conn, code)
        if venue["status"] == status:
            raise StateError(f"venue {venue['code']} is already {status}", code="no_change")
        if status == "closed":
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM stages WHERE venue_id = ? AND status = 'active'",
                (venue["id"],),
            ).fetchone()["n"]
            if active:
                raise StateError(
                    f"venue {venue['code']} still has {active} active stage(s); "
                    "retire them before closing",
                    code="venue_has_active_stages",
                )
        conn.execute("UPDATE venues SET status = ? WHERE id = ?", (status, venue["id"]))
        audit.record(
            conn,
            actor,
            "venue.status",
            "venue",
            int(venue["id"]),
            {"from": venue["status"], "to": status},
        )
    return get_venue(conn, code)


def list_venues(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List venues with stage and seat counts."""
    rows = conn.execute(
        """
        SELECT v.*,
               (SELECT COUNT(*) FROM stages s WHERE s.venue_id = v.id) AS stages,
               (SELECT COUNT(*) FROM seats seat
                  JOIN seating_sections sec ON sec.id = seat.section_id
                  JOIN stages s2 ON s2.id = sec.stage_id
                 WHERE s2.venue_id = v.id AND seat.status = 'available') AS seats
          FROM venues v ORDER BY v.code
        """
    ).fetchall()
    return rows_list(rows)


def add_stage(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    name: str,
    stage_type: str = "proscenium",
    width_cm: int = 0,
    depth_cm: int = 0,
    licensed_capacity: int = 0,
) -> dict[str, Any]:
    """Add a stage to an open or dark venue."""
    _choice(stage_type, STAGE_TYPES, "stage type")
    bounded_int(width_cm, "width_cm", minimum=0, maximum=10_000)
    bounded_int(depth_cm, "depth_cm", minimum=0, maximum=10_000)
    bounded_int(licensed_capacity, "licensed_capacity", minimum=0, maximum=100_000)
    with mutate(conn):
        # Guard read inside the write transaction: a venue closed by
        # a concurrent writer after any earlier read is still seen.
        venue = get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        stage_code = clean_code(code, "stage code")
        existing = conn.execute(
            "SELECT id FROM stages WHERE venue_id = ? AND code = ?",
            (venue["id"], stage_code),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"stage {stage_code} already exists at {venue['code']}", code="stage_exists"
            )
        cursor = conn.execute(
            "INSERT INTO stages (venue_id, code, name, stage_type, width_cm, depth_cm,"
            " licensed_capacity) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                venue["id"],
                stage_code,
                clean_text(name, "name"),
                stage_type,
                width_cm,
                depth_cm,
                licensed_capacity,
            ),
        )
        audit.record(
            conn,
            actor,
            "stage.add",
            "stage",
            int(cursor.lastrowid or 0),
            {"venue": venue["code"], "code": stage_code},
        )
    return get_stage(conn, venue_code, stage_code)


def set_stage_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, stage_code: str, status: str
) -> dict[str, Any]:
    """Move a stage between active / maintenance / retired."""
    _choice(status, STAGE_STATUSES, "status")
    with mutate(conn):
        stage = get_stage(conn, venue_code, stage_code)
        if stage["status"] == status:
            raise StateError(f"stage {stage['code']} is already {status}", code="no_change")
        if stage["status"] == "retired" and status != "maintenance":
            raise StateError(
                "a retired stage must pass through maintenance before returning to active",
                code="stage_retired",
            )
        conn.execute("UPDATE stages SET status = ? WHERE id = ?", (status, stage["id"]))
        audit.record(
            conn,
            actor,
            "stage.status",
            "stage",
            int(stage["id"]),
            {"from": stage["status"], "to": status},
        )
    return get_stage(conn, venue_code, stage_code)


def list_stages(conn: sqlite3.Connection, venue_code: str) -> list[dict[str, Any]]:
    """List a venue's stages with sellable seat counts."""
    venue = get_venue(conn, venue_code)
    rows = conn.execute(
        """
        SELECT s.*,
               (SELECT COUNT(*) FROM seats seat
                  JOIN seating_sections sec ON sec.id = seat.section_id
                 WHERE sec.stage_id = s.id AND seat.status = 'available') AS seats
          FROM stages s WHERE s.venue_id = ? ORDER BY s.code
        """,
        (venue["id"],),
    ).fetchall()
    result = rows_list(rows)
    for entry in result:
        entry["venue_code"] = venue["code"]
    return result


def add_section(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    stage_code: str,
    code: str,
    name: str,
    kind: str = "stalls",
    sort_order: int = 0,
) -> dict[str, Any]:
    """Add a seating section to a stage."""
    _choice(kind, SECTION_KINDS, "section kind")
    bounded_int(sort_order, "sort_order", minimum=-1000, maximum=1000)
    with mutate(conn):
        stage = get_stage(conn, venue_code, stage_code)
        if stage["status"] == "retired":
            raise StateError(f"stage {stage['code']} is retired", code="stage_retired")
        section_code = clean_code(code, "section code")
        existing = conn.execute(
            "SELECT id FROM seating_sections WHERE stage_id = ? AND code = ?",
            (stage["id"], section_code),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"section {section_code} already exists on stage {stage['code']}",
                code="section_exists",
            )
        cursor = conn.execute(
            "INSERT INTO seating_sections (stage_id, code, name, kind, sort_order)"
            " VALUES (?, ?, ?, ?, ?)",
            (stage["id"], section_code, clean_text(name, "name"), kind, sort_order),
        )
        audit.record(
            conn,
            actor,
            "section.add",
            "seating_section",
            int(cursor.lastrowid or 0),
            {"stage": stage["code"], "code": section_code},
        )
    return get_section(conn, venue_code, stage_code, section_code)


def list_sections(
    conn: sqlite3.Connection, venue_code: str, stage_code: str
) -> list[dict[str, Any]]:
    """List a stage's sections with seat counts by status."""
    stage = get_stage(conn, venue_code, stage_code)
    rows = conn.execute(
        """
        SELECT sec.*,
               (SELECT COUNT(*) FROM seats WHERE section_id = sec.id
                  AND status = 'available') AS seats,
               (SELECT COUNT(*) FROM seats WHERE section_id = sec.id
                  AND status = 'available' AND accessible = 1) AS accessible_seats
          FROM seating_sections sec WHERE sec.stage_id = ?
         ORDER BY sec.sort_order, sec.code
        """,
        (stage["id"],),
    ).fetchall()
    return rows_list(rows)


def stage_seat_count(conn: sqlite3.Connection, stage_id: int) -> int:
    """Count sellable (available) seats on a stage."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM seats seat"
        " JOIN seating_sections sec ON sec.id = seat.section_id"
        " WHERE sec.stage_id = ? AND seat.status = 'available'",
        (stage_id,),
    ).fetchone()
    return int(row["n"])


def add_seat_row(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    stage_code: str,
    section_code: str,
    row_label: str,
    seats: int,
    start_number: int = 1,
    accessible_numbers: tuple[int, ...] = (),
    companion_numbers: tuple[int, ...] = (),
    restricted_numbers: tuple[int, ...] = (),
) -> dict[str, Any]:
    """Generate one row of seats in a section.

    Seat numbers run from ``start_number``; named numbers can be flagged
    accessible (wheelchair space), companion, or restricted-view. The
    licensed-capacity rule is checked against the whole stage.
    """
    bounded_int(seats, "seats", minimum=1, maximum=500)
    bounded_int(start_number, "start_number", minimum=1, maximum=10_000)
    label = clean_text(row_label, "row_label", max_length=8).upper()
    numbers = list(range(start_number, start_number + seats))
    for field, flagged in (
        ("accessible", accessible_numbers),
        ("companion", companion_numbers),
        ("restricted", restricted_numbers),
    ):
        outside = [n for n in flagged if n not in numbers]
        if outside:
            raise ValidationError(
                f"{field} seat numbers {outside} are outside row {label} "
                f"({numbers[0]}-{numbers[-1]})",
                code="seat_flag_outside_row",
            )
    overlap = set(accessible_numbers) & set(companion_numbers)
    if overlap:
        raise ValidationError(
            f"seats {sorted(overlap)} cannot be both accessible and companion",
            code="seat_flag_overlap",
        )
    with mutate(conn):
        # Stage/section reads (incl. the licensed capacity checked
        # below) are the in-transaction snapshot.
        stage = get_stage(conn, venue_code, stage_code)
        if stage["status"] == "retired":
            raise StateError(f"stage {stage['code']} is retired", code="stage_retired")
        section = get_section(conn, venue_code, stage_code, section_code)
        existing = conn.execute(
            "SELECT COUNT(*) AS n FROM seats WHERE section_id = ? AND row_label = ?",
            (section["id"], label),
        ).fetchone()["n"]
        if existing:
            raise ConflictError(
                f"row {label} already exists in section {section['code']}",
                code="row_exists",
            )
        licensed = int(stage["licensed_capacity"])
        if licensed and stage_seat_count(conn, int(stage["id"])) + seats > licensed:
            raise ConflictError(
                f"adding {seats} seats would exceed the licensed capacity "
                f"of {licensed} for stage {stage['code']}",
                code="over_licensed_capacity",
            )
        for number in numbers:
            conn.execute(
                "INSERT INTO seats (section_id, row_label, seat_number, label,"
                " accessible, companion, restricted_view) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    section["id"],
                    label,
                    number,
                    f"{label}{number}",
                    1 if number in accessible_numbers else 0,
                    1 if number in companion_numbers else 0,
                    1 if number in restricted_numbers else 0,
                ),
            )
        audit.record(
            conn,
            actor,
            "seats.add_row",
            "seating_section",
            int(section["id"]),
            {"row": label, "seats": seats},
        )
    return {
        "venue_code": venue_code.upper(),
        "stage_code": stage["code"],
        "section_code": section["code"],
        "row_label": label,
        "seats_added": seats,
        "stage_seats": stage_seat_count(conn, int(stage["id"])),
    }


def set_seat_status(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    stage_code: str,
    section_code: str,
    seat_label: str,
    status: str,
) -> dict[str, Any]:
    """Take a seat out of service, remove it, or return it to sale.

    The seat, stage and licensed-capacity reads all happen inside
    the ``BEGIN IMMEDIATE`` transaction, so the capacity check and
    the update it guards are atomic against concurrent writers.
    """
    _choice(status, SEAT_STATUSES, "status")
    label = clean_text(seat_label, "seat_label", max_length=16).upper()
    with mutate(conn):
        section = get_section(conn, venue_code, stage_code, section_code)
        row = conn.execute(
            "SELECT * FROM seats WHERE section_id = ? AND label = ?", (section["id"], label)
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"seat {label} not found in section {section['code']}", code="seat_not_found"
            )
        seat = row_dict(row)
        seat = require_not_none(seat, "seat")
        if seat["status"] == status:
            raise StateError(f"seat {label} is already {status}", code="no_change")
        if status == "available":
            stage = get_stage(conn, venue_code, stage_code)
            licensed = int(stage["licensed_capacity"])
            if licensed and stage_seat_count(conn, int(stage["id"])) + 1 > licensed:
                raise ConflictError(
                    f"returning seat {label} would exceed the licensed capacity " f"of {licensed}",
                    code="over_licensed_capacity",
                )
        conn.execute("UPDATE seats SET status = ? WHERE id = ?", (status, seat["id"]))
        audit.record(
            conn,
            actor,
            "seat.status",
            "seat",
            int(seat["id"]),
            {"label": label, "from": seat["status"], "to": status},
        )
    updated = conn.execute("SELECT * FROM seats WHERE id = ?", (seat["id"],)).fetchone()
    result = row_dict(updated)
    result = require_not_none(result, "result")
    result["section_code"] = section["code"]
    return result


def list_seats(
    conn: sqlite3.Connection,
    venue_code: str,
    stage_code: str,
    section_code: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List seats in a section, optionally filtered by status."""
    if status is not None:
        _choice(status, SEAT_STATUSES, "status")
    section = get_section(conn, venue_code, stage_code, section_code)
    query = "SELECT * FROM seats WHERE section_id = ?"
    params: list[Any] = [section["id"]]
    if status is not None:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY row_label, seat_number"
    return rows_list(conn.execute(query, params).fetchall())
