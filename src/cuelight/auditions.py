"""Auditions: sessions, slots, applications, panel scores, decisions.

An **audition session** belongs to a production (and optionally one
role) and is either an ``initial`` call or a ``callback``; it walks
``draft -> open -> closed -> completed`` (or ``cancelled``). Inside a
session, **slots** carry a room, a window and a capacity; overlapping
slots in the same room of one session clash. An **application** is one
person's candidacy for a production/role — linked to a roster person
when known, otherwise a name and email — and walks a state machine::

    applied -> booked -> seen -> callback -> booked -> seen
    seen/callback/waitlisted -> offered / waitlisted / rejected
    any live state -> withdrawn

**Bookings** put an application into a slot. A slot may not exceed its
capacity, an applicant may hold only one live booking per session, and
live bookings may not overlap in time across sessions. Check-in marks
the applicant seen; a no-show frees the seat and returns the
application to ``applied`` (or ``callback``) so it can rebook.

**Panel scores** are recorded per panellist and criterion (acting,
singing, dancing, presence, suitability) in half points from 0 to 10,
only for applicants actually seen in that session. Re-scoring the same
criterion by the same panellist replaces the earlier mark. Rankings
average every mark; the funnel report shows how a production's
applications convert stage by stage.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, people, productions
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
    clean_email,
    clean_text,
    format_datetime,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

SESSION_KINDS = ("initial", "callback")
SESSION_STATUSES = ("draft", "open", "closed", "completed", "cancelled")
SLOT_STATUSES = ("open", "closed", "cancelled")
CRITERIA = ("acting", "singing", "dancing", "presence", "suitability")
DECISIONS = ("offered", "waitlisted", "rejected")
APPLICATION_STATUSES = (
    "applied",
    "booked",
    "seen",
    "callback",
    "offered",
    "waitlisted",
    "rejected",
    "withdrawn",
)
_LIVE_BOOKING = ("booked", "checked_in")


# ---------------------------------------------------------------- sessions


def _session_view(conn: sqlite3.Connection, session_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, pr.code AS production_code, r.code AS role_code,
               (SELECT COUNT(*) FROM audition_slots sl
                 WHERE sl.session_id = s.id AND sl.status != 'cancelled') AS slots,
               (SELECT COALESCE(SUM(sl.capacity), 0) FROM audition_slots sl
                 WHERE sl.session_id = s.id AND sl.status != 'cancelled') AS capacity,
               (SELECT COUNT(*) FROM audition_bookings b
                 JOIN audition_slots sl ON sl.id = b.slot_id
                 WHERE sl.session_id = s.id AND b.status = 'booked') AS booked,
               (SELECT COUNT(*) FROM audition_bookings b
                 JOIN audition_slots sl ON sl.id = b.slot_id
                 WHERE sl.session_id = s.id AND b.status = 'checked_in') AS checked_in,
               (SELECT COUNT(*) FROM audition_bookings b
                 JOIN audition_slots sl ON sl.id = b.slot_id
                 WHERE sl.session_id = s.id AND b.status = 'no_show') AS no_shows
          FROM audition_sessions s
          JOIN productions pr ON pr.id = s.production_id
          LEFT JOIN roles r ON r.id = s.role_id
         WHERE s.id = ?
        """,
        (session_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"audition session #{session_id} not found", code="session_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    taken = int(result["booked"]) + int(result["checked_in"])
    result["places_taken"] = taken
    result["places_free"] = max(0, int(result["capacity"]) - taken)
    result["fill_percent"] = (
        round(100.0 * taken / int(result["capacity"]), 1) if int(result["capacity"]) else None
    )
    return result


def get_session(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one audition session by code, with fill figures."""
    row = conn.execute(
        "SELECT id FROM audition_sessions WHERE code = ?",
        (clean_code(code, "session code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"audition session {code} not found", code="session_not_found")
    return _session_view(conn, int(row["id"]))


def add_session(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    starts_at: str,
    ends_at: str,
    kind: str = "initial",
    role_code: str | None = None,
    title: str = "",
    location: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Create a draft audition session for a production."""
    _choice(kind, SESSION_KINDS, "kind")
    session_code = clean_code(code, "session code")
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_window")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        role_id = (
            int(productions.get_role(conn, production_code, role_code)["id"])
            if role_code is not None
            else None
        )
        clash = conn.execute(
            "SELECT id FROM audition_sessions WHERE code = ?", (session_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"audition session {session_code} already exists", code="session_exists"
            )
        cursor = conn.execute(
            "INSERT INTO audition_sessions (code, production_id, role_id, kind, title,"
            " location, starts_at, ends_at, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_code,
                int(production["id"]),
                role_id,
                kind,
                clean_text(title, "title", allow_empty=True),
                clean_text(location, "location", allow_empty=True),
                format_datetime(starts),
                format_datetime(ends),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        session_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "audition.session_add",
            "audition_session",
            session_id,
            {"code": session_code, "production": production["code"], "kind": kind},
        )
    return _session_view(conn, session_id)


def set_session_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a session draft -> open -> closed -> completed, or cancel."""
    _choice(status, SESSION_STATUSES, "status")
    with mutate(conn):
        session = get_session(conn, code)
        allowed: dict[str, tuple[str, ...]] = {
            "draft": ("open", "cancelled"),
            "open": ("closed", "cancelled"),
            "closed": ("completed", "open"),
            "completed": (),
            "cancelled": (),
        }
        if status not in allowed[str(session["status"])]:
            raise StateError(
                f"session {code} is {session['status']}; cannot become {status}",
                code="bad_transition",
            )
        conn.execute(
            "UPDATE audition_sessions SET status = ? WHERE id = ?", (status, int(session["id"]))
        )
        if status == "cancelled":
            # Live bookings die with the session; applicants fall back.
            rows = conn.execute(
                "SELECT b.id, b.application_id FROM audition_bookings b"
                " JOIN audition_slots sl ON sl.id = b.slot_id"
                " WHERE sl.session_id = ? AND b.status = 'booked'",
                (int(session["id"]),),
            ).fetchall()
            for booking in rows:
                conn.execute(
                    "UPDATE audition_bookings SET status = 'cancelled' WHERE id = ?",
                    (int(booking["id"]),),
                )
                _release_application(conn, int(booking["application_id"]))
        audit.record(
            conn,
            actor,
            "audition.session_status",
            "audition_session",
            int(session["id"]),
            {"from": session["status"], "to": status},
        )
    return _session_view(conn, int(session["id"]))


def list_sessions(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List audition sessions, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, SESSION_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM audition_sessions {where} ORDER BY starts_at, code", params
    ).fetchall()
    return [_session_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- slots


def _slot_view(conn: sqlite3.Connection, slot_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT sl.*, s.code AS session_code,
               (SELECT COUNT(*) FROM audition_bookings b
                 WHERE b.slot_id = sl.id AND b.status IN ('booked', 'checked_in'))
                   AS taken,
               (SELECT COUNT(*) FROM audition_bookings b
                 WHERE b.slot_id = sl.id AND b.status = 'checked_in') AS checked_in,
               (SELECT COUNT(*) FROM audition_bookings b
                 WHERE b.slot_id = sl.id AND b.status = 'no_show') AS no_shows
          FROM audition_slots sl
          JOIN audition_sessions s ON s.id = sl.session_id
         WHERE sl.id = ?
        """,
        (slot_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"audition slot #{slot_id} not found", code="slot_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["places_free"] = max(0, int(result["capacity"]) - int(result["taken"]))
    return result


def add_slot(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    *,
    starts_at: str,
    ends_at: str,
    capacity: int = 1,
    room: str = "",
) -> dict[str, Any]:
    """Add a slot inside a session window; same-room overlaps clash."""
    bounded_int(capacity, "capacity", minimum=1, maximum=10_000)
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_window")
    with mutate(conn):
        session = get_session(conn, session_code)
        if session["status"] in ("completed", "cancelled"):
            raise StateError(
                f"session {session_code} is {session['status']}; slots are closed",
                code="session_closed",
            )
        if format_datetime(starts) < str(session["starts_at"]) or format_datetime(ends) > str(
            session["ends_at"]
        ):
            raise ValidationError("slot must sit inside the session window", code="slot_outside")
        room_name = clean_text(room, "room", allow_empty=True)
        clash = conn.execute(
            "SELECT id FROM audition_slots WHERE session_id = ? AND room = ?"
            " AND status != 'cancelled' AND starts_at < ? AND ends_at > ?",
            (
                int(session["id"]),
                room_name,
                format_datetime(ends),
                format_datetime(starts),
            ),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                "an overlapping slot already uses that room in this session",
                code="slot_clash",
            )
        cursor = conn.execute(
            "INSERT INTO audition_slots (session_id, starts_at, ends_at, room, capacity)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                int(session["id"]),
                format_datetime(starts),
                format_datetime(ends),
                room_name,
                capacity,
            ),
        )
        slot_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "audition.slot_add",
            "audition_session",
            int(session["id"]),
            {"slot_id": slot_id, "capacity": capacity},
        )
    return _slot_view(conn, slot_id)


def set_slot_status(
    conn: sqlite3.Connection, actor: str, slot_id: int, status: str
) -> dict[str, Any]:
    """Open, close or cancel a slot; cancelling releases its bookings."""
    _choice(status, SLOT_STATUSES, "status")
    with mutate(conn):
        slot = _slot_view(conn, slot_id)
        if slot["status"] == "cancelled":
            raise StateError(f"slot #{slot_id} is cancelled", code="slot_cancelled")
        conn.execute("UPDATE audition_slots SET status = ? WHERE id = ?", (status, slot_id))
        if status == "cancelled":
            rows = conn.execute(
                "SELECT id, application_id FROM audition_bookings"
                " WHERE slot_id = ? AND status = 'booked'",
                (slot_id,),
            ).fetchall()
            for booking in rows:
                conn.execute(
                    "UPDATE audition_bookings SET status = 'cancelled' WHERE id = ?",
                    (int(booking["id"]),),
                )
                _release_application(conn, int(booking["application_id"]))
        audit.record(
            conn,
            actor,
            "audition.slot_status",
            "audition_slot",
            slot_id,
            {"from": slot["status"], "to": status},
        )
    return _slot_view(conn, slot_id)


def list_slots(conn: sqlite3.Connection, session_code: str) -> list[dict[str, Any]]:
    """List a session's slots in time order with fill figures."""
    session = get_session(conn, session_code)
    rows = conn.execute(
        "SELECT id FROM audition_slots WHERE session_id = ? ORDER BY starts_at, room, id",
        (int(session["id"]),),
    ).fetchall()
    return [_slot_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------- applications


def _application_view(conn: sqlite3.Connection, application_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, pr.code AS production_code, r.code AS role_code,
               p.code AS person_code,
               (SELECT COUNT(*) FROM audition_bookings b
                 WHERE b.application_id = a.id AND b.status = 'checked_in') AS seen_count,
               (SELECT COUNT(*) FROM audition_scores sc
                 WHERE sc.application_id = a.id) AS score_count,
               (SELECT AVG(sc.score_x2) FROM audition_scores sc
                 WHERE sc.application_id = a.id) AS average_x2
          FROM audition_applications a
          JOIN productions pr ON pr.id = a.production_id
          LEFT JOIN roles r ON r.id = a.role_id
          LEFT JOIN people p ON p.id = a.person_id
         WHERE a.id = ?
        """,
        (application_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"audition application #{application_id} not found", code="application_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    average = result.pop("average_x2")
    result["average_score"] = round(float(average) / 2, 2) if average is not None else None
    return result


def get_application(conn: sqlite3.Connection, application_id: int) -> dict[str, Any]:
    """Fetch one application with seen/score figures."""
    return _application_view(conn, application_id)


def apply(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    applicant_name: str = "",
    email: str = "",
    role_code: str | None = None,
    person_code: str | None = None,
    phone: str = "",
    agent_name: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register an applicant for a production (and optionally a role).

    A roster ``person_code`` supplies name/email when omitted. One live
    application per email per production and role.
    """
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        role_id = (
            int(productions.get_role(conn, production_code, role_code)["id"])
            if role_code is not None
            else None
        )
        person_id: int | None = None
        name = applicant_name
        address = email
        if person_code is not None:
            person = people.get_person(conn, person_code)
            person_id = int(person["id"])
            name = name or str(person["name"])
            address = address or str(person["email"])
        clean_name = clean_text(name, "applicant_name")
        clean_address = clean_email(address)
        clash = conn.execute(
            "SELECT id FROM audition_applications WHERE production_id = ? AND email = ?"
            " AND COALESCE(role_id, 0) = COALESCE(?, 0)"
            " AND status NOT IN ('rejected', 'withdrawn')",
            (int(production["id"]), clean_address, role_id),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{clean_address} already has a live application for this role",
                code="application_exists",
            )
        cursor = conn.execute(
            "INSERT INTO audition_applications (production_id, role_id, person_id,"
            " applicant_name, email, phone, agent_name, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(production["id"]),
                role_id,
                person_id,
                clean_name,
                clean_address,
                clean_text(phone, "phone", max_length=40, allow_empty=True),
                clean_text(agent_name, "agent_name", allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        application_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "audition.apply",
            "audition_application",
            application_id,
            {"production": production["code"], "email": clean_address},
        )
    return _application_view(conn, application_id)


def list_applications(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    role_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List applications, best average score first within a status."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
        if role_code is not None:
            clauses.append("role_id = ?")
            params.append(int(productions.get_role(conn, production_code, role_code)["id"]))
    elif role_code is not None:
        raise ValidationError("role filter needs a production", code="production_required")
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, APPLICATION_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM audition_applications {where} ORDER BY applicant_name, id", params
    ).fetchall()
    return [_application_view(conn, int(row["id"])) for row in rows]


def _release_application(conn: sqlite3.Connection, application_id: int) -> None:
    """After a booking dies, drop a booked application back a stage.

    Call inside :func:`mutate`. Only ``booked`` applications with no
    other live booking move: to ``callback`` when awaiting a callback
    slot, else ``applied``.
    """
    row = conn.execute(
        "SELECT status, stage FROM audition_applications WHERE id = ?", (application_id,)
    ).fetchone()
    if row is None or row["status"] != "booked":
        return
    live = conn.execute(
        "SELECT COUNT(*) AS n FROM audition_bookings"
        " WHERE application_id = ? AND status = 'booked'",
        (application_id,),
    ).fetchone()
    if int(live["n"]):
        return
    fallback = "callback" if row["stage"] == "callback" else "applied"
    conn.execute(
        "UPDATE audition_applications SET status = ? WHERE id = ?", (fallback, application_id)
    )


# ----------------------------------------------------------------- bookings


def _booking_view(conn: sqlite3.Connection, booking_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT b.*, sl.session_id, sl.starts_at, sl.ends_at, sl.room,
               s.code AS session_code, s.kind AS session_kind,
               a.applicant_name, a.email, a.status AS application_status,
               pr.code AS production_code, r.code AS role_code
          FROM audition_bookings b
          JOIN audition_slots sl ON sl.id = b.slot_id
          JOIN audition_sessions s ON s.id = sl.session_id
          JOIN audition_applications a ON a.id = b.application_id
          JOIN productions pr ON pr.id = a.production_id
          LEFT JOIN roles r ON r.id = a.role_id
         WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"audition booking #{booking_id} not found", code="booking_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def book(conn: sqlite3.Connection, actor: str, application_id: int, slot_id: int) -> dict[str, Any]:
    """Book an application into a slot, enforcing every conflict rule."""
    with mutate(conn):
        application = _application_view(conn, application_id)
        slot = _slot_view(conn, slot_id)
        session = _session_view(conn, int(slot["session_id"]))
        if session["status"] != "open":
            raise StateError(
                f"session {session['code']} is {session['status']}; booking needs open",
                code="session_not_open",
            )
        if slot["status"] != "open":
            raise StateError(f"slot #{slot_id} is {slot['status']}", code="slot_not_open")
        if int(session["production_id"]) != int(application["production_id"]):
            raise ConflictError(
                "session and application are for different productions", code="wrong_production"
            )
        if (
            session["role_id"] is not None
            and application["role_id"] is not None
            and int(session["role_id"]) != int(application["role_id"])
        ):
            raise ConflictError("session is for a different role", code="wrong_role")
        status = str(application["status"])
        kind = str(session["kind"])
        if kind == "callback" and status not in ("callback", "booked"):
            raise StateError(
                f"application is {status}; a callback slot needs a callback invitation",
                code="not_invited",
            )
        if kind == "initial" and status not in ("applied", "booked"):
            raise StateError(
                f"application is {status}; it cannot book an initial slot", code="not_bookable"
            )
        same_session = conn.execute(
            "SELECT b.id FROM audition_bookings b JOIN audition_slots sl ON sl.id = b.slot_id"
            " WHERE b.application_id = ? AND sl.session_id = ?"
            " AND b.status IN ('booked', 'checked_in')",
            (application_id, int(session["id"])),
        ).fetchone()
        if same_session is not None:
            raise ConflictError(
                "applicant already holds a place in this session", code="already_booked"
            )
        overlap = conn.execute(
            "SELECT b.id FROM audition_bookings b JOIN audition_slots sl ON sl.id = b.slot_id"
            " WHERE b.application_id = ? AND b.status IN ('booked', 'checked_in')"
            " AND sl.starts_at < ? AND sl.ends_at > ?",
            (application_id, slot["ends_at"], slot["starts_at"]),
        ).fetchone()
        if overlap is not None:
            raise ConflictError(
                "applicant already has a booking overlapping that time", code="time_clash"
            )
        taken = conn.execute(
            "SELECT COUNT(*) AS n FROM audition_bookings"
            " WHERE slot_id = ? AND status IN ('booked', 'checked_in')",
            (slot_id,),
        ).fetchone()
        if int(taken["n"]) >= int(slot["capacity"]):
            raise ConflictError(f"slot #{slot_id} is full", code="slot_full")
        cursor = conn.execute(
            "INSERT INTO audition_bookings (application_id, slot_id) VALUES (?, ?)",
            (application_id, slot_id),
        )
        booking_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE audition_applications SET status = 'booked', stage = ? WHERE id = ?",
            (kind, application_id),
        )
        audit.record(
            conn,
            actor,
            "audition.book",
            "audition_booking",
            booking_id,
            {"application_id": application_id, "slot_id": slot_id},
        )
    return _booking_view(conn, booking_id)


def cancel_booking(conn: sqlite3.Connection, actor: str, booking_id: int) -> dict[str, Any]:
    """Cancel a live booking, freeing the seat and the applicant."""
    with mutate(conn):
        booking = _booking_view(conn, booking_id)
        if booking["status"] != "booked":
            raise StateError(
                f"booking #{booking_id} is {booking['status']}", code="not_cancellable"
            )
        conn.execute(
            "UPDATE audition_bookings SET status = 'cancelled' WHERE id = ?", (booking_id,)
        )
        _release_application(conn, int(booking["application_id"]))
        audit.record(
            conn,
            actor,
            "audition.booking_cancel",
            "audition_booking",
            booking_id,
            {"application_id": int(booking["application_id"])},
        )
    return _booking_view(conn, booking_id)


def mark_attendance(
    conn: sqlite3.Connection,
    actor: str,
    booking_id: int,
    outcome: str,
    *,
    at: str | None = None,
) -> dict[str, Any]:
    """Check an applicant in (``checked_in``) or mark a ``no_show``."""
    _choice(outcome, ("checked_in", "no_show"), "outcome")
    with mutate(conn):
        booking = _booking_view(conn, booking_id)
        if booking["status"] != "booked":
            raise StateError(
                f"booking #{booking_id} is {booking['status']}; attendance needs booked",
                code="not_booked",
            )
        stamp = format_datetime(parse_datetime(at, "at")) if at else str(booking["starts_at"])
        conn.execute(
            "UPDATE audition_bookings SET status = ?, checked_in_at = ? WHERE id = ?",
            (outcome, stamp if outcome == "checked_in" else None, booking_id),
        )
        if outcome == "checked_in":
            conn.execute(
                "UPDATE audition_applications SET status = 'seen' WHERE id = ?",
                (int(booking["application_id"]),),
            )
        else:
            _release_application(conn, int(booking["application_id"]))
        audit.record(
            conn,
            actor,
            f"audition.{outcome}",
            "audition_booking",
            booking_id,
            {"application_id": int(booking["application_id"])},
        )
    return _booking_view(conn, booking_id)


def list_bookings(
    conn: sqlite3.Connection,
    *,
    session_code: str | None = None,
    application_id: int | None = None,
) -> list[dict[str, Any]]:
    """List bookings for a session or an application, in time order."""
    clauses: list[str] = []
    params: list[Any] = []
    if session_code is not None:
        clauses.append("sl.session_id = ?")
        params.append(int(get_session(conn, session_code)["id"]))
    if application_id is not None:
        _application_view(conn, application_id)
        clauses.append("b.application_id = ?")
        params.append(application_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT b.id FROM audition_bookings b JOIN audition_slots sl ON sl.id = b.slot_id"
        f" {where} ORDER BY sl.starts_at, b.id",
        params,
    ).fetchall()
    return [_booking_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- scores


def add_score(
    conn: sqlite3.Connection,
    actor: str,
    application_id: int,
    *,
    session_code: str,
    panellist: str,
    criterion: str,
    score: float,
    comment: str = "",
) -> dict[str, Any]:
    """Record (or replace) one panellist's criterion score, 0-10 halves."""
    _choice(criterion, CRITERIA, "criterion")
    score_x2 = round(score * 2)
    if score < 0 or score > 10 or abs(score * 2 - score_x2) > 1e-9:
        raise ValidationError("score must be between 0 and 10 in half steps", code="bad_score")
    with mutate(conn):
        application = _application_view(conn, application_id)
        session = get_session(conn, session_code)
        seen = conn.execute(
            "SELECT b.id FROM audition_bookings b JOIN audition_slots sl ON sl.id = b.slot_id"
            " WHERE b.application_id = ? AND sl.session_id = ? AND b.status = 'checked_in'",
            (application_id, int(session["id"])),
        ).fetchone()
        if seen is None:
            raise StateError(
                "applicant was not seen in that session; scores need a check-in",
                code="not_seen",
            )
        judge = clean_text(panellist, "panellist")
        conn.execute(
            "INSERT INTO audition_scores (application_id, session_id, panellist,"
            " criterion, score_x2, comment) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (application_id, session_id, panellist, criterion)"
            " DO UPDATE SET score_x2 = excluded.score_x2, comment = excluded.comment",
            (
                application_id,
                int(session["id"]),
                judge,
                criterion,
                score_x2,
                clean_text(comment, "comment", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "audition.score",
            "audition_application",
            application_id,
            {"session": session["code"], "panellist": judge, "criterion": criterion},
        )
    result = _application_view(conn, application_id)
    result["session_code"] = session["code"]
    result["application_status"] = application["status"]
    return result


def list_scores(conn: sqlite3.Connection, application_id: int) -> list[dict[str, Any]]:
    """Every panel mark for an application, grouped by session."""
    _application_view(conn, application_id)
    rows = conn.execute(
        "SELECT sc.*, s.code AS session_code, s.kind AS session_kind"
        " FROM audition_scores sc JOIN audition_sessions s ON s.id = sc.session_id"
        " WHERE sc.application_id = ? ORDER BY s.starts_at, sc.panellist, sc.criterion",
        (application_id,),
    ).fetchall()
    scores = rows_list(rows)
    for entry in scores:
        entry["score"] = int(entry["score_x2"]) / 2
    return scores


def ranking(
    conn: sqlite3.Connection,
    production_code: str,
    *,
    role_code: str | None = None,
    stage: str | None = None,
) -> list[dict[str, Any]]:
    """Applicants ranked by average panel score, with criterion means."""
    production = productions.get_production(conn, production_code)
    clauses = ["a.production_id = ?"]
    params: list[Any] = [int(production["id"])]
    if role_code is not None:
        clauses.append("a.role_id = ?")
        params.append(int(productions.get_role(conn, production_code, role_code)["id"]))
    if stage is not None:
        clauses.append("a.stage = ?")
        params.append(_choice(stage, SESSION_KINDS, "stage"))
    rows = conn.execute(
        f"SELECT a.id FROM audition_applications a WHERE {' AND '.join(clauses)}", params
    ).fetchall()
    ranked: list[dict[str, Any]] = []
    for row in rows:
        application = _application_view(conn, int(row["id"]))
        marks = conn.execute(
            "SELECT criterion, AVG(score_x2) AS mean_x2, COUNT(*) AS marks,"
            " COUNT(DISTINCT panellist) AS panellists FROM audition_scores"
            " WHERE application_id = ? GROUP BY criterion",
            (int(row["id"]),),
        ).fetchall()
        application["criteria"] = {
            str(mark["criterion"]): round(float(mark["mean_x2"]) / 2, 2) for mark in marks
        }
        judges = conn.execute(
            "SELECT COUNT(DISTINCT panellist) AS n FROM audition_scores"
            " WHERE application_id = ?",
            (int(row["id"]),),
        ).fetchone()
        application["panellists"] = int(judges["n"])
        ranked.append(application)
    ranked.sort(
        key=lambda a: (
            a["average_score"] is None,
            -(a["average_score"] or 0),
            str(a["applicant_name"]),
        )
    )
    for position, application in enumerate(ranked, start=1):
        application["rank"] = position
    return ranked


# ---------------------------------------------------------------- decisions


def invite_callback(conn: sqlite3.Connection, actor: str, application_id: int) -> dict[str, Any]:
    """Invite a seen applicant to callbacks."""
    with mutate(conn):
        application = _application_view(conn, application_id)
        if application["status"] != "seen":
            raise StateError(
                f"application is {application['status']}; callbacks need a seen applicant",
                code="not_seen",
            )
        conn.execute(
            "UPDATE audition_applications SET status = 'callback', stage = 'callback'"
            " WHERE id = ?",
            (application_id,),
        )
        audit.record(conn, actor, "audition.callback", "audition_application", application_id, {})
    return _application_view(conn, application_id)


def decide(
    conn: sqlite3.Connection,
    actor: str,
    application_id: int,
    decision: str,
    *,
    note: str = "",
) -> dict[str, Any]:
    """Offer, waitlist or reject a seen/callback/waitlisted applicant."""
    _choice(decision, DECISIONS, "decision")
    with mutate(conn):
        application = _application_view(conn, application_id)
        allowed = ("seen", "callback", "waitlisted")
        if application["status"] not in allowed or application["status"] == decision:
            raise StateError(
                f"application is {application['status']}; cannot decide {decision}",
                code="bad_transition",
            )
        conn.execute(
            "UPDATE audition_applications SET status = ?, decision_note = ? WHERE id = ?",
            (
                decision,
                clean_text(note, "note", max_length=1000, allow_empty=True),
                application_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "audition.decide",
            "audition_application",
            application_id,
            {"from": application["status"], "to": decision},
        )
    return _application_view(conn, application_id)


def withdraw(conn: sqlite3.Connection, actor: str, application_id: int) -> dict[str, Any]:
    """Withdraw a live application, cancelling any live booking."""
    with mutate(conn):
        application = _application_view(conn, application_id)
        if application["status"] in ("rejected", "withdrawn"):
            raise StateError(
                f"application is already {application['status']}", code="bad_transition"
            )
        conn.execute(
            "UPDATE audition_bookings SET status = 'cancelled'"
            " WHERE application_id = ? AND status = 'booked'",
            (application_id,),
        )
        conn.execute(
            "UPDATE audition_applications SET status = 'withdrawn' WHERE id = ?",
            (application_id,),
        )
        audit.record(conn, actor, "audition.withdraw", "audition_application", application_id, {})
    return _application_view(conn, application_id)


# ------------------------------------------------------------------ reports


def fill_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Session fill for a production: capacity, taken, no-shows."""
    sessions = list_sessions(conn, production_code=production_code)
    capacity = sum(int(s["capacity"]) for s in sessions)
    taken = sum(int(s["places_taken"]) for s in sessions)
    return {
        "production_code": productions.get_production(conn, production_code)["code"],
        "sessions": sessions,
        "capacity": capacity,
        "places_taken": taken,
        "checked_in": sum(int(s["checked_in"]) for s in sessions),
        "no_shows": sum(int(s["no_shows"]) for s in sessions),
        "fill_percent": round(100.0 * taken / capacity, 1) if capacity else None,
    }


def funnel_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Conversion funnel: applied -> seen -> callback -> offered."""
    production = productions.get_production(conn, production_code)
    pid = int(production["id"])

    def count(sql: str) -> int:
        return int(conn.execute(sql, (pid,)).fetchone()["n"])

    total = count("SELECT COUNT(*) AS n FROM audition_applications WHERE production_id = ?")
    booked = count(
        "SELECT COUNT(DISTINCT a.id) AS n FROM audition_applications a"
        " JOIN audition_bookings b ON b.application_id = a.id"
        " WHERE a.production_id = ? AND b.status IN ('booked', 'checked_in', 'no_show')"
    )
    seen = count(
        "SELECT COUNT(DISTINCT a.id) AS n FROM audition_applications a"
        " JOIN audition_bookings b ON b.application_id = a.id"
        " WHERE a.production_id = ? AND b.status = 'checked_in'"
    )
    callback = count(
        "SELECT COUNT(*) AS n FROM audition_applications"
        " WHERE production_id = ? AND stage = 'callback'"
    )
    offered = count(
        "SELECT COUNT(*) AS n FROM audition_applications"
        " WHERE production_id = ? AND status = 'offered'"
    )
    by_status = {
        str(row["status"]): int(row["n"])
        for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM audition_applications"
            " WHERE production_id = ? GROUP BY status",
            (pid,),
        ).fetchall()
    }
    stages = [
        ("applications", total),
        ("booked", booked),
        ("seen", seen),
        ("callback", callback),
        ("offered", offered),
    ]
    funnel = []
    previous: int | None = None
    for name, value in stages:
        funnel.append(
            {
                "stage": name,
                "count": value,
                "conversion_percent": (round(100.0 * value / previous, 1) if previous else None),
            }
        )
        previous = value
    return {
        "production_code": production["code"],
        "funnel": funnel,
        "by_status": by_status,
        "offer_rate_percent": round(100.0 * offered / total, 1) if total else None,
    }
