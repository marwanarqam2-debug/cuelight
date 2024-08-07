"""Rehearsal rooms, sessions, calls and attendance.

Scheduling is where the rest of the system collides, so the rules here
are deliberately cross-entity:

* A **rehearsal room** belongs to a venue (a studio, a music room); a
  session happens either on a stage or in a room, never nowhere, and
  the space cannot be double-booked: overlapping live sessions on the
  same stage or in the same room are refused, while back-to-back
  sessions (one ending exactly when the next starts) are fine.
* A **session** belongs to a production that is past ``proposed`` and
  not frozen. It may focus on one act/scene of the script, which must
  exist. Lifecycle: ``scheduled -> confirmed -> completed``, with
  ``cancelled`` from either live state; completed and cancelled are
  terminal. Rescheduling re-runs every conflict check.
* A **call** summons one person. The person must be engaged on the
  production (a signed/active contract covering the rehearsal date, or
  a confirmed casting), must not be recorded unavailable that day, and
  must not already be called to an overlapping live session of any
  production. Call time defaults to the session's call offset and can
  be overridden per person (principals earlier, ensemble later).
* **Attendance** moves ``called -> confirmed/declined`` before the
  session and ``present/late/absent/excused`` at it. Present/late
  stamps an arrival time; a late arrival after the start is measured
  in minutes for the attendance summary.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, diary, people, productions, records, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_text,
    format_datetime,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

ROOM_STATUSES = ("active", "maintenance", "retired")
REHEARSAL_KINDS = (
    "table_read",
    "blocking",
    "music",
    "dance",
    "fight",
    "tech",
    "dress",
    "understudy",
    "notes",
)
REHEARSAL_STATUSES = ("scheduled", "confirmed", "completed", "cancelled")
REHEARSAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
ATTENDANCE_STATUSES = (
    "called",
    "confirmed",
    "declined",
    "present",
    "late",
    "absent",
    "excused",
)
# Attendance values that keep a person committed to the session, and so
# block an overlapping call elsewhere.
COMMITTED_ATTENDANCE = ("called", "confirmed", "present", "late")
MIN_MINUTES = 15
MAX_MINUTES = 12 * 60


def _check_span(starts_at: str, ends_at: str) -> tuple[datetime, datetime]:
    start = parse_datetime(starts_at, "starts_at")
    end = parse_datetime(ends_at, "ends_at")
    minutes = int((end - start).total_seconds() // 60)
    if minutes < MIN_MINUTES or minutes > MAX_MINUTES:
        raise ValidationError(
            f"a rehearsal must run {MIN_MINUTES} minutes to {MAX_MINUTES // 60} hours"
            f" (got {minutes} minutes)",
            code="bad_duration",
        )
    return start, end


# ------------------------------------------------------------------ rooms


def get_room(conn: sqlite3.Connection, venue_code: str, room_code: str) -> dict[str, Any]:
    """Fetch a rehearsal room by venue + room code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT * FROM rehearsal_rooms WHERE venue_id = ? AND code = ?",
        (venue["id"], clean_code(room_code, "room code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"room {room_code} not found at venue {venue_code}", code="room_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["venue_code"] = venue["code"]
    return result


def add_room(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    name: str,
    capacity: int = 0,
    has_piano: bool = False,
    has_mirrors: bool = False,
) -> dict[str, Any]:
    """Add a rehearsal room to a venue that is not closed."""
    bounded_int(capacity, "capacity", minimum=0, maximum=10_000)
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        room_code = clean_code(code, "room code")
        existing = conn.execute(
            "SELECT id FROM rehearsal_rooms WHERE venue_id = ? AND code = ?",
            (venue["id"], room_code),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"room {room_code} already exists at {venue['code']}", code="room_exists"
            )
        cursor = conn.execute(
            "INSERT INTO rehearsal_rooms (venue_id, code, name, capacity,"
            " has_piano, has_mirrors) VALUES (?, ?, ?, ?, ?, ?)",
            (
                venue["id"],
                room_code,
                clean_text(name, "name"),
                capacity,
                int(has_piano),
                int(has_mirrors),
            ),
        )
        audit.record(
            conn,
            actor,
            "room.add",
            "rehearsal_room",
            int(cursor.lastrowid or 0),
            {"venue": venue["code"], "code": room_code},
        )
    return get_room(conn, venue_code, room_code)


def set_room_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, room_code: str, status: str
) -> dict[str, Any]:
    """Move a room between active / maintenance / retired.

    A room with future live sessions cannot leave ``active``; cancel or
    move those sessions first so nobody is stranded.
    """
    _choice(status, ROOM_STATUSES, "status")
    with mutate(conn):
        room = get_room(conn, venue_code, room_code)
        if room["status"] == status:
            raise StateError(f"room {room['code']} is already {status}", code="no_change")
        if status != "active":
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM rehearsals WHERE room_id = ?"
                " AND status IN ('scheduled', 'confirmed')",
                (room["id"],),
            ).fetchone()["n"]
            if live:
                raise StateError(
                    f"room {room['code']} still has {live} live rehearsal(s)",
                    code="room_has_rehearsals",
                )
        conn.execute("UPDATE rehearsal_rooms SET status = ? WHERE id = ?", (status, room["id"]))
        audit.record(
            conn,
            actor,
            "room.status",
            "rehearsal_room",
            int(room["id"]),
            {"from": room["status"], "to": status},
        )
    return get_room(conn, venue_code, room_code)


def list_rooms(conn: sqlite3.Connection, venue_code: str) -> list[dict[str, Any]]:
    """List a venue's rehearsal rooms with live session counts."""
    venue = venues.get_venue(conn, venue_code)
    rows = conn.execute(
        """
        SELECT r.*,
               (SELECT COUNT(*) FROM rehearsals h WHERE h.room_id = r.id
                 AND h.status IN ('scheduled', 'confirmed')) AS live_rehearsals
          FROM rehearsal_rooms r WHERE r.venue_id = ? ORDER BY r.code
        """,
        (venue["id"],),
    ).fetchall()
    result = rows_list(rows)
    for entry in result:
        entry["venue_code"] = venue["code"]
    return result


# -------------------------------------------------------------- rehearsals


def _rehearsal_view(conn: sqlite3.Connection, rehearsal_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT h.*, pr.code AS production_code, pr.title AS production_title,
               st.code AS stage_code, rm.code AS room_code,
               v.code AS venue_code
          FROM rehearsals h
          JOIN productions pr ON pr.id = h.production_id
          LEFT JOIN stages st ON st.id = h.stage_id
          LEFT JOIN rehearsal_rooms rm ON rm.id = h.room_id
          LEFT JOIN venues v ON v.id = COALESCE(st.venue_id, rm.venue_id)
         WHERE h.id = ?
        """,
        (rehearsal_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"rehearsal #{rehearsal_id} not found", code="rehearsal_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    start = parse_datetime(str(result["starts_at"]))
    end = parse_datetime(str(result["ends_at"]))
    result["duration_minutes"] = int((end - start).total_seconds() // 60)
    result["space"] = result["stage_code"] or result["room_code"]
    return result


def get_rehearsal(conn: sqlite3.Connection, rehearsal_id: int) -> dict[str, Any]:
    """Fetch one rehearsal with production/space codes resolved."""
    return _rehearsal_view(conn, rehearsal_id)


def _space_clash(
    conn: sqlite3.Connection,
    *,
    stage_id: int | None,
    room_id: int | None,
    start: datetime,
    end: datetime,
    exclude_id: int | None = None,
) -> sqlite3.Row | None:
    """First live session overlapping ``[start, end)`` in the same space."""
    column = records.require_identifier(
        "stage_id" if stage_id is not None else "room_id",
        frozenset({"room_id", "stage_id"}),
        "column",
    )
    space_id = stage_id if stage_id is not None else room_id
    query = (
        f"SELECT h.id, h.starts_at, h.ends_at, pr.code AS production_code"
        f" FROM rehearsals h JOIN productions pr ON pr.id = h.production_id"
        f" WHERE h.{column} = ? AND h.status != 'cancelled'"
        f" AND h.starts_at < ? AND h.ends_at > ?"
    )
    params: list[Any] = [space_id, format_datetime(end), format_datetime(start)]
    if exclude_id is not None:
        query += " AND h.id != ?"
        params.append(exclude_id)
    query += " ORDER BY h.starts_at LIMIT 1"
    row: sqlite3.Row | None = conn.execute(query, params).fetchone()
    return row


def _check_space_free(
    conn: sqlite3.Connection,
    *,
    stage_id: int | None,
    room_id: int | None,
    space_label: str,
    production_id: int,
    start: datetime,
    end: datetime,
    exclude_id: int | None = None,
) -> None:
    clash = _space_clash(
        conn, stage_id=stage_id, room_id=room_id, start=start, end=end, exclude_id=exclude_id
    )
    if clash is not None:
        raise ConflictError(
            f"{space_label} is already booked by {clash['production_code']} rehearsal"
            f" #{clash['id']} ({clash['starts_at']} to {clash['ends_at']})",
            code="space_double_booked",
        )
    if stage_id is not None:
        diary.check_stage_free(
            conn,
            stage_id=stage_id,
            stage_code=space_label.removeprefix("stage "),
            production_id=production_id,
            start=start,
            end=end,
        )


def _resolve_space(
    conn: sqlite3.Connection,
    venue_code: str | None,
    stage_code: str | None,
    room_code: str | None,
) -> tuple[int | None, int | None, str]:
    if bool(stage_code) == bool(room_code):
        raise ValidationError(
            "give exactly one of a stage or a rehearsal room", code="space_required"
        )
    if venue_code is None:
        raise ValidationError("a venue is required to locate the space", code="venue_required")
    venue = venues.get_venue(conn, venue_code)
    if venue["status"] == "closed":
        raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
    if stage_code:
        stage = venues.get_stage(conn, venue_code, stage_code)
        if stage["status"] != "active":
            raise StateError(f"stage {stage['code']} is {stage['status']}", code="stage_not_active")
        return int(stage["id"]), None, f"stage {stage['code']}"
    room_code = require_not_none(room_code, "room_code")
    room = get_room(conn, venue_code, room_code)
    if room["status"] != "active":
        raise StateError(f"room {room['code']} is {room['status']}", code="room_not_active")
    return None, int(room["id"]), f"room {room['code']}"


def add_rehearsal(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    starts_at: str,
    ends_at: str,
    venue_code: str | None = None,
    stage_code: str | None = None,
    room_code: str | None = None,
    kind: str = "blocking",
    title: str = "",
    call_minutes_before: int = 30,
    act_number: int | None = None,
    scene_number: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Schedule a rehearsal session on a stage or in a room.

    The production must be approved or later (a merely proposed show
    has no company to call) and not frozen; a dance call needs mirrors
    and a music call needs a piano when it is held in a room, because
    those are the constraints that bite in practice.
    """
    _choice(kind, REHEARSAL_KINDS, "kind")
    bounded_int(call_minutes_before, "call_minutes_before", minimum=0, maximum=24 * 60)
    start, end = _check_span(starts_at, ends_at)
    if scene_number is not None and act_number is None:
        raise ValidationError("scene_number needs act_number", code="scene_without_act")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        if production["status"] == "proposed":
            raise StateError(
                f"production {production['code']} is still proposed; approve it first",
                code="production_not_approved",
            )
        if act_number is not None:
            act = conn.execute(
                "SELECT id FROM acts WHERE production_id = ? AND act_number = ?",
                (production["id"], act_number),
            ).fetchone()
            if act is None:
                raise NotFoundError(
                    f"act {act_number} not found in {production['code']}", code="act_not_found"
                )
            if scene_number is not None:
                scene = conn.execute(
                    "SELECT id FROM scenes WHERE act_id = ? AND scene_number = ?",
                    (act["id"], scene_number),
                ).fetchone()
                if scene is None:
                    raise NotFoundError(
                        f"scene {act_number}.{scene_number} not found in {production['code']}",
                        code="scene_not_found",
                    )
        stage_id, room_id, space_label = _resolve_space(conn, venue_code, stage_code, room_code)
        if room_id is not None and kind in ("dance", "music"):
            room = get_room(conn, str(venue_code), str(room_code))
            if kind == "dance" and not room["has_mirrors"]:
                raise StateError(
                    f"room {room['code']} has no mirrors for a dance call",
                    code="room_lacks_mirrors",
                )
            if kind == "music" and not room["has_piano"]:
                raise StateError(
                    f"room {room['code']} has no piano for a music call", code="room_lacks_piano"
                )
        _check_space_free(
            conn,
            stage_id=stage_id,
            room_id=room_id,
            space_label=space_label,
            production_id=int(production["id"]),
            start=start,
            end=end,
        )
        cursor = conn.execute(
            "INSERT INTO rehearsals (production_id, stage_id, room_id, kind, title,"
            " starts_at, ends_at, call_minutes_before, act_number, scene_number, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                stage_id,
                room_id,
                kind,
                clean_text(title, "title", allow_empty=True),
                format_datetime(start),
                format_datetime(end),
                call_minutes_before,
                act_number,
                scene_number,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        rehearsal_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "rehearsal.add",
            "rehearsal",
            rehearsal_id,
            {
                "production": production["code"],
                "kind": kind,
                "starts_at": format_datetime(start),
                "space": space_label,
            },
        )
    return _rehearsal_view(conn, rehearsal_id)


def set_rehearsal_status(
    conn: sqlite3.Connection, actor: str, rehearsal_id: int, status: str
) -> dict[str, Any]:
    """Move a session through scheduled/confirmed/completed/cancelled.

    Completing requires at least one person called (an empty session
    that "happened" is a bookkeeping error worth surfacing), and
    cancelling keeps the calls for history while freeing the space and
    the people.
    """
    _choice(status, REHEARSAL_STATUSES, "status")
    with mutate(conn):
        rehearsal = _rehearsal_view(conn, rehearsal_id)
        allowed = REHEARSAL_TRANSITIONS[str(rehearsal["status"])]
        if status not in allowed:
            raise StateError(
                f"rehearsal #{rehearsal_id} cannot move from {rehearsal['status']} to {status}"
                + (f" (allowed: {', '.join(allowed)})" if allowed else " (terminal)"),
                code="bad_transition",
            )
        if status == "completed":
            called = conn.execute(
                "SELECT COUNT(*) AS n FROM rehearsal_calls WHERE rehearsal_id = ?",
                (rehearsal_id,),
            ).fetchone()["n"]
            if not called:
                raise StateError(
                    f"rehearsal #{rehearsal_id} has nobody called; cancel it instead",
                    code="no_calls",
                )
        conn.execute("UPDATE rehearsals SET status = ? WHERE id = ?", (status, rehearsal_id))
        audit.record(
            conn,
            actor,
            "rehearsal.status",
            "rehearsal",
            rehearsal_id,
            {"from": rehearsal["status"], "to": status},
        )
    return _rehearsal_view(conn, rehearsal_id)


def reschedule_rehearsal(
    conn: sqlite3.Connection,
    actor: str,
    rehearsal_id: int,
    *,
    starts_at: str,
    ends_at: str,
) -> dict[str, Any]:
    """Move a live session, re-checking space and every called person.

    Each call keeps its own offset before the start, so principals
    called an hour early stay an hour early at the new time.
    """
    with mutate(conn):
        rehearsal = _rehearsal_view(conn, rehearsal_id)
        if rehearsal["status"] not in ("scheduled", "confirmed"):
            raise StateError(
                f"rehearsal #{rehearsal_id} is {rehearsal['status']} and cannot move",
                code="rehearsal_final",
            )
        start, end = _check_span(starts_at, ends_at)
        if (
            format_datetime(start) == rehearsal["starts_at"]
            and format_datetime(end) == rehearsal["ends_at"]
        ):
            raise StateError(f"rehearsal #{rehearsal_id} already runs then", code="no_change")
        calls = rows_list(
            conn.execute(
                "SELECT c.*, p.code AS person_code FROM rehearsal_calls c"
                " JOIN people p ON p.id = c.person_id WHERE c.rehearsal_id = ?",
                (rehearsal_id,),
            ).fetchall()
        )
        _check_space_free(
            conn,
            stage_id=rehearsal["stage_id"],
            room_id=rehearsal["room_id"],
            space_label=f"space {rehearsal['space']}",
            production_id=int(rehearsal["production_id"]),
            start=start,
            end=end,
            exclude_id=rehearsal_id,
        )
        for call in calls:
            if call["attendance"] in COMMITTED_ATTENDANCE:
                _check_person_free(
                    conn,
                    person_id=int(call["person_id"]),
                    person_code=str(call["person_code"]),
                    start=start,
                    end=end,
                    exclude_rehearsal=rehearsal_id,
                )
                _check_person_available(
                    conn,
                    person_id=int(call["person_id"]),
                    person_code=str(call["person_code"]),
                    day=start.date().isoformat(),
                )
        conn.execute(
            "UPDATE rehearsals SET starts_at = ?, ends_at = ? WHERE id = ?",
            (format_datetime(start), format_datetime(end), rehearsal_id),
        )
        for call in calls:
            call_at = start - timedelta(minutes=int(call["call_minutes_before"]))
            conn.execute(
                "UPDATE rehearsal_calls SET call_at = ? WHERE id = ?",
                (format_datetime(call_at), call["id"]),
            )
        audit.record(
            conn,
            actor,
            "rehearsal.reschedule",
            "rehearsal",
            rehearsal_id,
            {
                "from": [rehearsal["starts_at"], rehearsal["ends_at"]],
                "to": [format_datetime(start), format_datetime(end)],
                "calls_moved": len(calls),
            },
        )
    return _rehearsal_view(conn, rehearsal_id)


def list_rehearsals(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    from_at: str | None = None,
    to_at: str | None = None,
) -> list[dict[str, Any]]:
    """List sessions, optionally for one production / status / window."""
    if status is not None:
        _choice(status, REHEARSAL_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("h.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("h.status = ?")
        params.append(status)
    if from_at is not None:
        clauses.append("h.ends_at > ?")
        params.append(format_datetime(parse_datetime(from_at, "from")))
    if to_at is not None:
        clauses.append("h.starts_at < ?")
        params.append(format_datetime(parse_datetime(to_at, "to")))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT h.*, pr.code AS production_code, st.code AS stage_code,
               rm.code AS room_code,
               (SELECT COUNT(*) FROM rehearsal_calls c
                 WHERE c.rehearsal_id = h.id) AS called
          FROM rehearsals h
          JOIN productions pr ON pr.id = h.production_id
          LEFT JOIN stages st ON st.id = h.stage_id
          LEFT JOIN rehearsal_rooms rm ON rm.id = h.room_id
          {where}
         ORDER BY h.starts_at, h.id
        """,
        params,
    ).fetchall()
    result = rows_list(rows)
    for entry in result:
        entry["space"] = entry["stage_code"] or entry["room_code"]
    return result


# ------------------------------------------------------------------- calls


def _check_person_available(
    conn: sqlite3.Connection, *, person_id: int, person_code: str, day: str
) -> None:
    blocked = conn.execute(
        "SELECT * FROM unavailability WHERE person_id = ? AND starts_on <= ? AND ends_on >= ?"
        " ORDER BY starts_on LIMIT 1",
        (person_id, day, day),
    ).fetchone()
    if blocked is not None:
        raise ConflictError(
            f"{person_code} is unavailable {blocked['starts_on']} to {blocked['ends_on']}"
            + (f" ({blocked['reason']})" if blocked["reason"] else ""),
            code="person_unavailable",
        )


def _check_person_free(
    conn: sqlite3.Connection,
    *,
    person_id: int,
    person_code: str,
    start: datetime,
    end: datetime,
    exclude_rehearsal: int | None = None,
) -> None:
    placeholders = ", ".join("?" for _ in COMMITTED_ATTENDANCE)
    query = (
        f"SELECT h.id, h.starts_at, h.ends_at, pr.code AS production_code"
        f" FROM rehearsal_calls c"
        f" JOIN rehearsals h ON h.id = c.rehearsal_id"
        f" JOIN productions pr ON pr.id = h.production_id"
        f" WHERE c.person_id = ? AND c.attendance IN ({placeholders})"
        f" AND h.status != 'cancelled' AND h.starts_at < ? AND h.ends_at > ?"
    )
    params: list[Any] = [
        person_id,
        *COMMITTED_ATTENDANCE,
        format_datetime(end),
        format_datetime(start),
    ]
    if exclude_rehearsal is not None:
        query += " AND h.id != ?"
        params.append(exclude_rehearsal)
    query += " ORDER BY h.starts_at LIMIT 1"
    clash = conn.execute(query, params).fetchone()
    if clash is not None:
        raise ConflictError(
            f"{person_code} is already called to {clash['production_code']} rehearsal"
            f" #{clash['id']} ({clash['starts_at']} to {clash['ends_at']})",
            code="person_double_booked",
        )


def _check_engaged(
    conn: sqlite3.Connection,
    *,
    person: dict[str, Any],
    production: dict[str, Any],
    day: str,
) -> None:
    contract = conn.execute(
        "SELECT id FROM contracts WHERE person_id = ? AND production_id = ?"
        " AND status IN ('signed', 'active') AND starts_on <= ? AND ends_on >= ?",
        (person["id"], production["id"], day, day),
    ).fetchone()
    if contract is not None:
        return
    casting = conn.execute(
        "SELECT ca.id FROM casting ca JOIN roles r ON r.id = ca.role_id"
        " WHERE ca.person_id = ? AND r.production_id = ? AND ca.status = 'confirmed'",
        (person["id"], production["id"]),
    ).fetchone()
    if casting is not None:
        return
    raise StateError(
        f"{person['code']} has no signed contract or confirmed casting on"
        f" {production['code']} covering {day}",
        code="person_not_engaged",
    )


def call_person(
    conn: sqlite3.Connection,
    actor: str,
    rehearsal_id: int,
    person_code: str,
    *,
    call_minutes_before: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Call one engaged, available, unclashed person to a session."""
    with mutate(conn):
        rehearsal = _rehearsal_view(conn, rehearsal_id)
        if rehearsal["status"] not in ("scheduled", "confirmed"):
            raise StateError(
                f"rehearsal #{rehearsal_id} is {rehearsal['status']}; calls are closed",
                code="rehearsal_final",
            )
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        offset = (
            int(rehearsal["call_minutes_before"])
            if call_minutes_before is None
            else bounded_int(call_minutes_before, "call_minutes_before", minimum=0, maximum=24 * 60)
        )
        start = parse_datetime(str(rehearsal["starts_at"]))
        end = parse_datetime(str(rehearsal["ends_at"]))
        production = productions.get_production(conn, str(rehearsal["production_code"]))
        existing = conn.execute(
            "SELECT id FROM rehearsal_calls WHERE rehearsal_id = ? AND person_id = ?",
            (rehearsal_id, person["id"]),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"{person['code']} is already called to rehearsal #{rehearsal_id}",
                code="already_called",
            )
        _check_engaged(conn, person=person, production=production, day=start.date().isoformat())
        _check_person_available(
            conn,
            person_id=int(person["id"]),
            person_code=str(person["code"]),
            day=start.date().isoformat(),
        )
        _check_person_free(
            conn,
            person_id=int(person["id"]),
            person_code=str(person["code"]),
            start=start,
            end=end,
        )
        if rehearsal["room_id"] is not None:
            room_row = conn.execute(
                "SELECT capacity FROM rehearsal_rooms WHERE id = ?", (rehearsal["room_id"],)
            ).fetchone()
            capacity = int(room_row["capacity"]) if room_row else 0
            if capacity:
                called = conn.execute(
                    "SELECT COUNT(*) AS n FROM rehearsal_calls WHERE rehearsal_id = ?"
                    " AND attendance != 'declined'",
                    (rehearsal_id,),
                ).fetchone()["n"]
                if called + 1 > capacity:
                    raise ConflictError(
                        f"room holds {capacity} and {called} are already called",
                        code="room_over_capacity",
                    )
        call_at = start - timedelta(minutes=offset)
        cursor = conn.execute(
            "INSERT INTO rehearsal_calls (rehearsal_id, person_id,"
            " call_minutes_before, call_at, note) VALUES (?, ?, ?, ?, ?)",
            (
                rehearsal_id,
                person["id"],
                offset,
                format_datetime(call_at),
                clean_text(note, "note", allow_empty=True),
            ),
        )
        call_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "rehearsal.call",
            "rehearsal",
            rehearsal_id,
            {"person": person["code"], "call_at": format_datetime(call_at)},
        )
    return _call_view(conn, call_id)


def _call_view(conn: sqlite3.Connection, call_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, p.code AS person_code, p.name AS person_name,
               h.starts_at, h.ends_at, h.kind, h.status AS rehearsal_status,
               pr.code AS production_code
          FROM rehearsal_calls c
          JOIN people p ON p.id = c.person_id
          JOIN rehearsals h ON h.id = c.rehearsal_id
          JOIN productions pr ON pr.id = h.production_id
         WHERE c.id = ?
        """,
        (call_id,),
    ).fetchone()
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def list_calls(conn: sqlite3.Connection, rehearsal_id: int) -> list[dict[str, Any]]:
    """The call sheet for one session, earliest call first."""
    _rehearsal_view(conn, rehearsal_id)
    rows = conn.execute(
        """
        SELECT c.*, p.code AS person_code, p.name AS person_name
          FROM rehearsal_calls c JOIN people p ON p.id = c.person_id
         WHERE c.rehearsal_id = ? ORDER BY c.call_at, p.name
        """,
        (rehearsal_id,),
    ).fetchall()
    return rows_list(rows)


def mark_attendance(
    conn: sqlite3.Connection,
    actor: str,
    rehearsal_id: int,
    person_code: str,
    attendance: str,
    *,
    arrived_at: str | None = None,
) -> dict[str, Any]:
    """Record one person's attendance state for a session.

    ``confirmed``/``declined`` are replies before the session;
    ``present``/``late``/``absent`` are taken at it (the session must
    be confirmed or completed); ``excused`` can be granted any time
    before completion. Arrival defaults to the call time for present
    and must be after the start for late, so lateness is measurable.
    """
    _choice(attendance, ATTENDANCE_STATUSES, "attendance")
    if attendance == "called":
        raise ValidationError("attendance cannot move back to 'called'", code="bad_attendance")
    with mutate(conn):
        rehearsal = _rehearsal_view(conn, rehearsal_id)
        if rehearsal["status"] == "cancelled":
            raise StateError(f"rehearsal #{rehearsal_id} is cancelled", code="rehearsal_final")
        person = people.get_person(conn, person_code)
        row = conn.execute(
            "SELECT * FROM rehearsal_calls WHERE rehearsal_id = ? AND person_id = ?",
            (rehearsal_id, person["id"]),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"{person['code']} is not called to rehearsal #{rehearsal_id}",
                code="call_not_found",
            )
        call = row_dict(row)
        call = require_not_none(call, "call")
        if call["attendance"] == attendance:
            raise StateError(f"{person['code']} is already marked {attendance}", code="no_change")
        if attendance in ("present", "late", "absent") and rehearsal["status"] == "scheduled":
            raise StateError(
                "confirm the rehearsal before taking attendance", code="rehearsal_not_confirmed"
            )
        if attendance in ("confirmed", "declined") and rehearsal["status"] == "completed":
            raise StateError(
                f"rehearsal #{rehearsal_id} is completed; replies are closed",
                code="rehearsal_final",
            )
        start = parse_datetime(str(rehearsal["starts_at"]))
        arrival: str | None = None
        if attendance in ("present", "late"):
            if arrived_at is not None:
                moment = parse_datetime(arrived_at, "arrived_at")
            elif attendance == "present":
                moment = parse_datetime(str(call["call_at"]))
            else:
                raise ValidationError(
                    "a late marking needs --arrived-at so lateness is recorded",
                    code="arrival_required",
                )
            if attendance == "late" and moment <= start:
                raise ValidationError(
                    f"arrived_at {format_datetime(moment)} is not after the start"
                    f" {rehearsal['starts_at']}; mark present instead",
                    code="not_late",
                )
            if attendance == "present" and moment > start:
                raise ValidationError(
                    f"arrived_at {format_datetime(moment)} is after the start"
                    f" {rehearsal['starts_at']}; mark late instead",
                    code="arrived_late",
                )
            arrival = format_datetime(moment)
        conn.execute(
            "UPDATE rehearsal_calls SET attendance = ?, arrived_at = ? WHERE id = ?",
            (attendance, arrival, call["id"]),
        )
        audit.record(
            conn,
            actor,
            "rehearsal.attendance",
            "rehearsal",
            rehearsal_id,
            {"person": person["code"], "from": call["attendance"], "to": attendance},
        )
    return _call_view(conn, int(call["id"]))


def call_sheet(conn: sqlite3.Connection, rehearsal_id: int) -> dict[str, Any]:
    """One session with its calls and attendance counts."""
    rehearsal = _rehearsal_view(conn, rehearsal_id)
    calls = list_calls(conn, rehearsal_id)
    counts = {status: 0 for status in ATTENDANCE_STATUSES}
    late_minutes = 0
    start = parse_datetime(str(rehearsal["starts_at"]))
    for call in calls:
        counts[str(call["attendance"])] += 1
        if call["attendance"] == "late" and call["arrived_at"]:
            arrived = parse_datetime(str(call["arrived_at"]))
            late_minutes += int((arrived - start).total_seconds() // 60)
    return {
        "rehearsal": rehearsal,
        "calls": calls,
        "counts": counts,
        "called": len(calls),
        "late_minutes_total": late_minutes,
    }


def agenda(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    production_code: str | None = None,
    from_at: str | None = None,
    to_at: str | None = None,
) -> list[dict[str, Any]]:
    """Upcoming calls for one person, or a production's sessions.

    Exactly one of ``person_code`` / ``production_code`` is required.
    Cancelled sessions never appear; declined calls are dropped from a
    person's agenda because they no longer owe the time.
    """
    if bool(person_code) == bool(production_code):
        raise ValidationError("give exactly one of a person or a production", code="agenda_scope")
    clauses = ["h.status != 'cancelled'"]
    params: list[Any] = []
    if person_code is not None:
        person = people.get_person(conn, person_code)
        clauses.append("c.person_id = ? AND c.attendance != 'declined'")
        params.append(person["id"])
    if production_code is not None:
        production = productions.get_production(conn, production_code)
        clauses.append("h.production_id = ?")
        params.append(production["id"])
    if from_at is not None:
        clauses.append("h.ends_at > ?")
        params.append(format_datetime(parse_datetime(from_at, "from")))
    if to_at is not None:
        clauses.append("h.starts_at < ?")
        params.append(format_datetime(parse_datetime(to_at, "to")))
    rows = conn.execute(
        f"""
        SELECT c.id AS call_id, c.call_at, c.attendance,
               p.code AS person_code, p.name AS person_name,
               h.id AS rehearsal_id, h.kind, h.title, h.starts_at, h.ends_at,
               h.status AS rehearsal_status, pr.code AS production_code,
               st.code AS stage_code, rm.code AS room_code
          FROM rehearsal_calls c
          JOIN people p ON p.id = c.person_id
          JOIN rehearsals h ON h.id = c.rehearsal_id
          JOIN productions pr ON pr.id = h.production_id
          LEFT JOIN stages st ON st.id = h.stage_id
          LEFT JOIN rehearsal_rooms rm ON rm.id = h.room_id
         WHERE {" AND ".join(clauses)}
         ORDER BY c.call_at, p.name
        """,
        params,
    ).fetchall()
    result = rows_list(rows)
    for entry in result:
        entry["space"] = entry["stage_code"] or entry["room_code"]
    return result


def attendance_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Per-person attendance record across a production's sessions."""
    production = productions.get_production(conn, production_code)
    rows = rows_list(
        conn.execute(
            """
            SELECT p.code AS person_code, p.name AS person_name,
                   c.attendance, c.arrived_at, h.starts_at
              FROM rehearsal_calls c
              JOIN people p ON p.id = c.person_id
              JOIN rehearsals h ON h.id = c.rehearsal_id
             WHERE h.production_id = ? AND h.status != 'cancelled'
             ORDER BY p.name, h.starts_at
            """,
            (production["id"],),
        ).fetchall()
    )
    people_rows: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = people_rows.setdefault(
            str(row["person_code"]),
            {
                "person_code": row["person_code"],
                "person_name": row["person_name"],
                "called": 0,
                "present": 0,
                "late": 0,
                "absent": 0,
                "excused": 0,
                "declined": 0,
                "late_minutes": 0,
            },
        )
        entry["called"] += 1
        attendance = str(row["attendance"])
        if attendance in ("present", "late", "absent", "excused", "declined"):
            entry[attendance] += 1
        if attendance == "late" and row["arrived_at"]:
            start = parse_datetime(str(row["starts_at"]))
            arrived = parse_datetime(str(row["arrived_at"]))
            entry["late_minutes"] += int((arrived - start).total_seconds() // 60)
    summary = sorted(people_rows.values(), key=lambda e: str(e["person_name"]))
    for entry in summary:
        attended = int(entry["present"]) + int(entry["late"])
        decided = attended + int(entry["absent"])
        entry["attendance_bp"] = (attended * 10_000 // decided) if decided else None
    return {"production_code": production["code"], "people": summary}
