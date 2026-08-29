"""Education and outreach: programmes, sessions, enrolments, fees.

A **programme** is a workshop, masterclass, school visit, backstage
tour or talk — optionally tied to a production, with an age range, a
capacity and a per-seat fee — walking ``draft -> open -> closed ->
completed`` (or ``cancelled``, which cancels its sessions and live
enrolments). **Sessions** are the dated meetings of a programme, in a
rehearsal room or a named space, led by a facilitator who may not be
double-booked against other sessions, rehearsal calls, performance
calls or their recorded unavailability; a room smaller than the
programme capacity, or already in use, refuses the session.

**Enrolments** take seats against the capacity: parties that fit are
enrolled, parties that do not are waitlisted and promoted
first-come-first-served when a cancellation frees seats. The fee is
computed (fee x seats, less any concession in basis points), payments
are capped at the amount due, and a waiver needs a reason and zeroes
the outstanding balance. Attendance can only be marked once a session
has started, against an explicit ``now``. Reports cover fill rate,
revenue collected and outstanding, waitlist depth and facilitator
load.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, people, productions, rehearsals
from cuelight.db import mutate, row_dict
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

PROGRAMME_KINDS = ("workshop", "masterclass", "school_visit", "backstage_tour", "talk")
PROGRAMME_STATUSES = ("draft", "open", "closed", "cancelled", "completed")
PROGRAMME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("closed", "cancelled", "completed"),
    "closed": ("open", "completed", "cancelled"),
    "cancelled": (),
    "completed": (),
}
SESSION_STATUSES = ("scheduled", "completed", "cancelled")
ENROLMENT_STATUSES = ("enrolled", "waitlisted", "cancelled", "attended", "no_show")
PAYMENT_METHODS = ("card", "transfer", "cheque", "cash")


# --------------------------------------------------------------- programmes


def _programme_view(conn: sqlite3.Connection, programme_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ep.*, pr.code AS production_code,
               (SELECT COALESCE(SUM(seats), 0) FROM education_enrolments e
                 WHERE e.programme_id = ep.id
                   AND e.status IN ('enrolled', 'attended')) AS seats_taken,
               (SELECT COALESCE(SUM(seats), 0) FROM education_enrolments e
                 WHERE e.programme_id = ep.id AND e.status = 'waitlisted')
                   AS waitlisted_seats,
               (SELECT COUNT(*) FROM education_sessions s
                 WHERE s.programme_id = ep.id AND s.status = 'scheduled')
                   AS scheduled_sessions
          FROM education_programmes ep
          LEFT JOIN productions pr ON pr.id = ep.production_id
         WHERE ep.id = ?
        """,
        (programme_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"education programme #{programme_id} not found",
            code="programme_not_found",
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["seats_remaining"] = max(0, int(result["capacity"]) - int(result["seats_taken"]))
    result["fill_percent"] = round(100.0 * int(result["seats_taken"]) / int(result["capacity"]), 1)
    return result


def _programme_by_code(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id FROM education_programmes WHERE code = ?",
        (clean_code(code, "programme code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"programme {code} not found", code="programme_not_found")
    return _programme_view(conn, int(row["id"]))


def get_programme(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one programme by code, with seat counts."""
    return _programme_by_code(conn, code)


def add_programme(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    kind: str,
    capacity: int,
    production_code: str | None = None,
    age_min: int | None = None,
    age_max: int | None = None,
    fee_cents: int = 0,
    description: str = "",
) -> dict[str, Any]:
    """Create a draft education programme."""
    _choice(kind, PROGRAMME_KINDS, "kind")
    programme_code = clean_code(code, "programme code")
    bounded_int(capacity, "capacity", minimum=1, maximum=100_000)
    bounded_int(fee_cents, "fee", minimum=0, maximum=100_000_000)
    for value, field in ((age_min, "age_min"), (age_max, "age_max")):
        if value is not None:
            bounded_int(value, field, minimum=0, maximum=120)
    if age_min is not None and age_max is not None and age_max < age_min:
        raise ValidationError(f"age_max {age_max} is below age_min {age_min}", code="bad_age_range")
    with mutate(conn):
        production_id = (
            int(productions.get_production(conn, production_code)["id"])
            if production_code is not None
            else None
        )
        clash = conn.execute(
            "SELECT id FROM education_programmes WHERE code = ?", (programme_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"programme {programme_code} already exists (#{clash['id']})",
                code="programme_exists",
            )
        cursor = conn.execute(
            "INSERT INTO education_programmes (code, title, kind, production_id,"
            " age_min, age_max, capacity, fee_cents, description)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                programme_code,
                clean_text(title, "title"),
                kind,
                production_id,
                age_min,
                age_max,
                capacity,
                fee_cents,
                clean_text(description, "description", max_length=1000, allow_empty=True),
            ),
        )
        programme_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "education.programme_add",
            "education_programme",
            programme_id,
            {"code": programme_code, "kind": kind},
        )
    return _programme_view(conn, programme_id)


def list_programmes(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """List programmes, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        _choice(status, PROGRAMME_STATUSES, "status")
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        _choice(kind, PROGRAMME_KINDS, "kind")
        clauses.append("kind = ?")
        params.append(kind)
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM education_programmes {where} ORDER BY code", params
    ).fetchall()
    return [_programme_view(conn, int(row["id"])) for row in rows]


def set_programme_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Open, close, complete or cancel a programme.

    Completing refuses while sessions are still scheduled; cancelling
    cancels scheduled sessions and live enrolments with it.
    """
    _choice(status, PROGRAMME_STATUSES, "status")
    with mutate(conn):
        programme = _programme_by_code(conn, code)
        current = str(programme["status"])
        if status not in PROGRAMME_TRANSITIONS[current]:
            raise StateError(
                f"programme {programme['code']} is {current}; it cannot become {status}",
                code="programme_state",
            )
        if status == "completed" and int(programme["scheduled_sessions"]):
            raise StateError(
                f"programme {programme['code']} still has"
                f" {programme['scheduled_sessions']} scheduled session(s);"
                " complete or cancel them first",
                code="programme_sessions_open",
            )
        programme_id = int(programme["id"])
        conn.execute(
            "UPDATE education_programmes SET status = ? WHERE id = ?",
            (status, programme_id),
        )
        detail: dict[str, Any] = {"from": current, "to": status}
        if status == "cancelled":
            sessions = conn.execute(
                "UPDATE education_sessions SET status = 'cancelled'"
                " WHERE programme_id = ? AND status = 'scheduled'",
                (programme_id,),
            )
            enrolments = conn.execute(
                "UPDATE education_enrolments SET status = 'cancelled'"
                " WHERE programme_id = ? AND status IN ('enrolled', 'waitlisted')",
                (programme_id,),
            )
            detail["sessions_cancelled"] = sessions.rowcount
            detail["enrolments_cancelled"] = enrolments.rowcount
        audit.record(
            conn,
            actor,
            "education.programme_status",
            "education_programme",
            programme_id,
            detail,
        )
    return _programme_view(conn, programme_id)


# ----------------------------------------------------------------- sessions


def _session_view(conn: sqlite3.Connection, session_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, ep.code AS programme_code, ep.title AS programme_title,
               r.code AS room_code, r.name AS room_name, r.capacity AS room_capacity,
               v.code AS venue_code,
               p.code AS facilitator_code, p.name AS facilitator_name
          FROM education_sessions s
          JOIN education_programmes ep ON ep.id = s.programme_id
          LEFT JOIN rehearsal_rooms r ON r.id = s.room_id
          LEFT JOIN venues v ON v.id = r.venue_id
          JOIN people p ON p.id = s.facilitator_person_id
         WHERE s.id = ?
        """,
        (session_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"education session #{session_id} not found", code="session_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    minutes = parse_datetime(str(result["ends_at"])) - parse_datetime(str(result["starts_at"]))
    result["minutes"] = int(minutes.total_seconds() // 60)
    result["space"] = (
        f"{result['venue_code']}/{result['room_code']}"
        if result["room_id"] is not None
        else result["venue_name"]
    )
    return result


def get_session(conn: sqlite3.Connection, session_id: int) -> dict[str, Any]:
    """Fetch one education session."""
    return _session_view(conn, session_id)


def _check_facilitator_free(
    conn: sqlite3.Connection,
    *,
    person_id: int,
    person_code: str,
    starts_at: str,
    ends_at: str,
) -> None:
    """Refuse facilitator double-booking across the whole house diary."""
    session = conn.execute(
        "SELECT s.id, s.starts_at, s.ends_at, ep.code AS programme_code"
        " FROM education_sessions s"
        " JOIN education_programmes ep ON ep.id = s.programme_id"
        " WHERE s.facilitator_person_id = ? AND s.status = 'scheduled'"
        " AND s.starts_at < ? AND s.ends_at > ? ORDER BY s.starts_at LIMIT 1",
        (person_id, ends_at, starts_at),
    ).fetchone()
    if session is not None:
        raise ConflictError(
            f"{person_code} already facilitates {session['programme_code']}"
            f" session #{session['id']} {session['starts_at']}..{session['ends_at']}",
            code="facilitator_double_booked",
        )
    rehearsal = conn.execute(
        "SELECT h.id, h.starts_at, h.ends_at FROM rehearsal_calls rc"
        " JOIN rehearsals h ON h.id = rc.rehearsal_id"
        " WHERE rc.person_id = ? AND h.status != 'cancelled'"
        " AND rc.attendance IN ('called', 'confirmed', 'present', 'late')"
        " AND h.starts_at < ? AND h.ends_at > ? ORDER BY h.starts_at LIMIT 1",
        (person_id, ends_at, starts_at),
    ).fetchone()
    if rehearsal is not None:
        raise ConflictError(
            f"{person_code} is called to rehearsal #{rehearsal['id']}"
            f" {rehearsal['starts_at']}..{rehearsal['ends_at']}",
            code="facilitator_double_booked",
        )
    call = conn.execute(
        "SELECT c.id, c.call_kind, c.call_at, pf.starts_at AS curtain"
        " FROM performance_calls c JOIN performances pf ON pf.id = c.performance_id"
        " WHERE c.person_id = ? AND c.status IN ('expected', 'signed_in', 'late')"
        " AND c.call_at < ? AND pf.starts_at > ? ORDER BY c.call_at LIMIT 1",
        (person_id, ends_at, starts_at),
    ).fetchone()
    if call is not None:
        raise ConflictError(
            f"{person_code} has a {call['call_kind']} performance call at"
            f" {call['call_at']} (curtain {call['curtain']})",
            code="facilitator_double_booked",
        )
    away = conn.execute(
        "SELECT starts_on, ends_on, reason FROM unavailability"
        " WHERE person_id = ? AND starts_on <= ? AND ends_on >= ? LIMIT 1",
        (person_id, ends_at[:10], starts_at[:10]),
    ).fetchone()
    if away is not None:
        raise ConflictError(
            f"{person_code} is unavailable {away['starts_on']}..{away['ends_on']}"
            + (f" ({away['reason']})" if away["reason"] else ""),
            code="facilitator_unavailable",
        )


def add_session(
    conn: sqlite3.Connection,
    actor: str,
    *,
    programme_code: str,
    facilitator_code: str,
    starts_at: str,
    ends_at: str,
    venue_code: str | None = None,
    room_code: str | None = None,
    venue_name: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Schedule a session in a rehearsal room or a named space."""
    with mutate(conn):
        programme = _programme_by_code(conn, programme_code)
        if programme["status"] not in ("draft", "open"):
            raise StateError(
                f"programme {programme['code']} is {programme['status']};"
                " sessions can only be added while draft or open",
                code="programme_state",
            )
        start = parse_datetime(starts_at, "starts_at")
        end = parse_datetime(ends_at, "ends_at")
        if end <= start:
            raise ValidationError("session ends_at must follow starts_at", code="bad_time_range")
        facilitator = people.get_person(conn, facilitator_code)
        if facilitator["status"] != "active":
            raise StateError(
                f"facilitator {facilitator['code']} is inactive", code="person_inactive"
            )
        room_id: int | None = None
        space_name = clean_text(venue_name, "venue_name", allow_empty=True)
        if (venue_code is None) != (room_code is None):
            raise ValidationError(
                "give both venue and room codes, or a venue_name",
                code="session_space",
            )
        if venue_code is not None and room_code is not None:
            room = rehearsals.get_room(conn, venue_code, room_code)
            if room["status"] != "active":
                raise StateError(
                    f"room {venue_code}/{room_code} is {room['status']}",
                    code="room_not_active",
                )
            if int(room["capacity"]) and int(programme["capacity"]) > int(room["capacity"]):
                raise ConflictError(
                    f"programme {programme['code']} takes {programme['capacity']}"
                    f" but room {venue_code}/{room_code} holds {room['capacity']}",
                    code="room_too_small",
                )
            room_id = int(room["id"])
            space_name = ""
        elif not space_name:
            raise ValidationError(
                "a session needs a room (venue + room codes) or a venue_name",
                code="session_space",
            )
        start_text, end_text = format_datetime(start), format_datetime(end)
        _check_facilitator_free(
            conn,
            person_id=int(facilitator["id"]),
            person_code=str(facilitator["code"]),
            starts_at=start_text,
            ends_at=end_text,
        )
        if room_id is not None:
            clash = conn.execute(
                "SELECT id, starts_at, ends_at FROM education_sessions"
                " WHERE room_id = ? AND status = 'scheduled'"
                " AND starts_at < ? AND ends_at > ? ORDER BY starts_at LIMIT 1",
                (room_id, end_text, start_text),
            ).fetchone()
            if clash is not None:
                raise ConflictError(
                    f"room {venue_code}/{room_code} already hosts session"
                    f" #{clash['id']} {clash['starts_at']}..{clash['ends_at']}",
                    code="room_double_booked",
                )
            rehearsal = conn.execute(
                "SELECT id, starts_at, ends_at FROM rehearsals"
                " WHERE room_id = ? AND status != 'cancelled'"
                " AND starts_at < ? AND ends_at > ? ORDER BY starts_at LIMIT 1",
                (room_id, end_text, start_text),
            ).fetchone()
            if rehearsal is not None:
                raise ConflictError(
                    f"room {venue_code}/{room_code} hosts rehearsal"
                    f" #{rehearsal['id']} {rehearsal['starts_at']}.."
                    f"{rehearsal['ends_at']}",
                    code="room_double_booked",
                )
        cursor = conn.execute(
            "INSERT INTO education_sessions (programme_id, room_id, venue_name,"
            " starts_at, ends_at, facilitator_person_id, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(programme["id"]),
                room_id,
                space_name,
                start_text,
                end_text,
                int(facilitator["id"]),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        session_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "education.session_add",
            "education_session",
            session_id,
            {"programme": programme["code"], "facilitator": facilitator["code"]},
        )
    return _session_view(conn, session_id)


def list_sessions(
    conn: sqlite3.Connection,
    *,
    programme_code: str | None = None,
    facilitator_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List sessions in start order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if programme_code is not None:
        clauses.append("s.programme_id = ?")
        params.append(int(_programme_by_code(conn, programme_code)["id"]))
    if facilitator_code is not None:
        clauses.append("s.facilitator_person_id = ?")
        params.append(int(people.get_person(conn, facilitator_code)["id"]))
    if status is not None:
        _choice(status, SESSION_STATUSES, "status")
        clauses.append("s.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT s.id FROM education_sessions s {where} ORDER BY s.starts_at, s.id",
        params,
    ).fetchall()
    return [_session_view(conn, int(row["id"])) for row in rows]


def set_session_status(
    conn: sqlite3.Connection,
    actor: str,
    session_id: int,
    status: str,
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Complete or cancel a scheduled session.

    Completing with an explicit ``now`` refuses to close a session
    that has not finished yet.
    """
    _choice(status, ("completed", "cancelled"), "status")
    with mutate(conn):
        session = _session_view(conn, session_id)
        if session["status"] != "scheduled":
            raise StateError(f"session #{session_id} is {session['status']}", code="session_state")
        if status == "completed" and now is not None:
            moment = parse_datetime(now, "now")
            if moment < parse_datetime(str(session["ends_at"])):
                raise StateError(
                    f"session #{session_id} runs until {session['ends_at']};"
                    " it cannot be completed yet",
                    code="session_not_finished",
                )
        conn.execute(
            "UPDATE education_sessions SET status = ? WHERE id = ?",
            (status, session_id),
        )
        audit.record(
            conn,
            actor,
            f"education.session_{status}",
            "education_session",
            session_id,
            {},
        )
    return _session_view(conn, session_id)


# --------------------------------------------------------------- enrolments


def _enrolment_view(conn: sqlite3.Connection, enrolment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT e.*, ep.code AS programme_code, ep.title AS programme_title,
               ep.fee_cents
          FROM education_enrolments e
          JOIN education_programmes ep ON ep.id = e.programme_id
         WHERE e.id = ?
        """,
        (enrolment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"enrolment #{enrolment_id} not found", code="enrolment_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["balance_cents"] = max(
        0, int(result["amount_due_cents"]) - int(result["amount_paid_cents"])
    )
    return result


def get_enrolment(conn: sqlite3.Connection, enrolment_id: int) -> dict[str, Any]:
    """Fetch one enrolment with its balance."""
    return _enrolment_view(conn, enrolment_id)


def fee_due(fee_cents: int, seats: int, concession_bp: int) -> int:
    """Amount due: fee x seats less the concession, rounded half up."""
    gross = fee_cents * seats
    return gross - apply_bp(gross, concession_bp)


def enrol(
    conn: sqlite3.Connection,
    actor: str,
    *,
    programme_code: str,
    participant_name: str,
    seats: int = 1,
    email: str = "",
    concession_bp: int = 0,
) -> dict[str, Any]:
    """Enrol a participant (or group); waitlist when the seats run out."""
    bounded_int(seats, "seats", minimum=1, maximum=10_000)
    bounded_int(concession_bp, "concession_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        programme = _programme_by_code(conn, programme_code)
        if programme["status"] != "open":
            raise StateError(
                f"programme {programme['code']} is {programme['status']};"
                " enrolment is only open while the programme is open",
                code="programme_not_open",
            )
        clean_mail = clean_email(email) if email.strip() else ""
        due = fee_due(int(programme["fee_cents"]), seats, concession_bp)
        if clean_mail:
            clash = conn.execute(
                "SELECT id, status FROM education_enrolments"
                " WHERE programme_id = ? AND email = ?"
                " AND status IN ('enrolled', 'waitlisted', 'attended')",
                (int(programme["id"]), clean_mail),
            ).fetchone()
            if clash is not None:
                raise ConflictError(
                    f"{clean_mail} already holds enrolment #{clash['id']}"
                    f" ({clash['status']}) on {programme['code']}",
                    code="enrolment_exists",
                )
        fresh = _programme_view(conn, int(programme["id"]))
        status = "enrolled" if seats <= int(fresh["seats_remaining"]) else "waitlisted"
        cursor = conn.execute(
            "INSERT INTO education_enrolments (programme_id, participant_name,"
            " email, seats, concession_bp, amount_due_cents, status)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(programme["id"]),
                clean_text(participant_name, "participant_name"),
                clean_mail,
                seats,
                concession_bp,
                due,
                status,
            ),
        )
        enrolment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "education.enrol",
            "education_enrolment",
            enrolment_id,
            {"programme": programme["code"], "seats": seats, "status": status},
        )
    return _enrolment_view(conn, enrolment_id)


def list_enrolments(
    conn: sqlite3.Connection,
    *,
    programme_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List enrolments in arrival order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if programme_code is not None:
        clauses.append("e.programme_id = ?")
        params.append(int(_programme_by_code(conn, programme_code)["id"]))
    if status is not None:
        _choice(status, ENROLMENT_STATUSES, "status")
        clauses.append("e.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT e.id FROM education_enrolments e {where} ORDER BY e.id", params
    ).fetchall()
    return [_enrolment_view(conn, int(row["id"])) for row in rows]


def _promote_waitlist(conn: sqlite3.Connection, actor: str, programme_id: int) -> list[int]:
    """Promote waitlisted enrolments FIFO while seats allow; in mutate."""
    promoted: list[int] = []
    while True:
        programme = _programme_view(conn, programme_id)
        remaining = int(programme["seats_remaining"])
        if remaining <= 0:
            return promoted
        waiting = conn.execute(
            "SELECT id, seats FROM education_enrolments"
            " WHERE programme_id = ? AND status = 'waitlisted' ORDER BY id",
            (programme_id,),
        ).fetchall()
        candidate = next((row for row in waiting if int(row["seats"]) <= remaining), None)
        if candidate is None:
            return promoted
        conn.execute(
            "UPDATE education_enrolments SET status = 'enrolled' WHERE id = ?",
            (int(candidate["id"]),),
        )
        audit.record(
            conn,
            actor,
            "education.enrolment_promoted",
            "education_enrolment",
            int(candidate["id"]),
            {"programme_id": programme_id},
        )
        promoted.append(int(candidate["id"]))


def cancel_enrolment(conn: sqlite3.Connection, actor: str, enrolment_id: int) -> dict[str, Any]:
    """Cancel an enrolment; freed seats promote the waitlist."""
    with mutate(conn):
        enrolment = _enrolment_view(conn, enrolment_id)
        if enrolment["status"] not in ("enrolled", "waitlisted"):
            raise StateError(
                f"enrolment #{enrolment_id} is {enrolment['status']};" " it cannot be cancelled",
                code="enrolment_state",
            )
        was_enrolled = enrolment["status"] == "enrolled"
        conn.execute(
            "UPDATE education_enrolments SET status = 'cancelled' WHERE id = ?",
            (enrolment_id,),
        )
        audit.record(
            conn,
            actor,
            "education.enrolment_cancelled",
            "education_enrolment",
            enrolment_id,
            {"refund_due_cents": int(enrolment["amount_paid_cents"])},
        )
        promoted: list[int] = []
        if was_enrolled:
            promoted = _promote_waitlist(conn, actor, int(enrolment["programme_id"]))
    result = _enrolment_view(conn, enrolment_id)
    result["promoted_enrolment_ids"] = promoted
    result["refund_due_cents"] = int(enrolment["amount_paid_cents"])
    return result


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    enrolment_id: int,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "card",
    reference: str = "",
) -> dict[str, Any]:
    """Take a payment against an enrolment, capped at the balance."""
    _choice(method, PAYMENT_METHODS, "method")
    bounded_int(amount_cents, "amount", minimum=1, maximum=100_000_000)
    paid = parse_date(paid_on, "paid_on").isoformat()
    with mutate(conn):
        enrolment = _enrolment_view(conn, enrolment_id)
        if enrolment["status"] not in ("enrolled", "attended"):
            raise StateError(
                f"enrolment #{enrolment_id} is {enrolment['status']};"
                " payments are only taken for enrolled participants",
                code="enrolment_state",
            )
        if enrolment["payment_status"] == "waived":
            raise StateError(
                f"enrolment #{enrolment_id} is waived; nothing is due",
                code="enrolment_waived",
            )
        if amount_cents > int(enrolment["balance_cents"]):
            raise ConflictError(
                f"payment exceeds the balance on enrolment #{enrolment_id}"
                f" ({enrolment['balance_cents']} cents due)",
                code="payment_exceeds_balance",
            )
        cursor = conn.execute(
            "INSERT INTO education_payments (enrolment_id, paid_on,"
            " amount_cents, method, reference) VALUES (?, ?, ?, ?, ?)",
            (
                enrolment_id,
                paid,
                amount_cents,
                method,
                clean_text(reference, "reference", allow_empty=True),
            ),
        )
        new_paid = int(enrolment["amount_paid_cents"]) + amount_cents
        payment_status = "paid" if new_paid >= int(enrolment["amount_due_cents"]) else "part_paid"
        conn.execute(
            "UPDATE education_enrolments SET amount_paid_cents = ?,"
            " payment_status = ? WHERE id = ?",
            (new_paid, payment_status, enrolment_id),
        )
        audit.record(
            conn,
            actor,
            "education.payment",
            "education_enrolment",
            enrolment_id,
            {"amount_cents": amount_cents, "payment_id": int(cursor.lastrowid or 0)},
        )
    return _enrolment_view(conn, enrolment_id)


def waive_fee(
    conn: sqlite3.Connection, actor: str, enrolment_id: int, *, reason: str
) -> dict[str, Any]:
    """Waive the outstanding balance, with a recorded reason."""
    clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
    if not clean_reason:
        raise ValidationError("waiving a fee requires a reason", code="note_required")
    with mutate(conn):
        # Zero the outstanding balance: what was already paid stays paid,
        # the rest is forgiven.
        enrolment = _enrolment_view(conn, enrolment_id)
        if enrolment["status"] not in ("enrolled", "waitlisted", "attended"):
            raise StateError(
                f"enrolment #{enrolment_id} is {enrolment['status']}",
                code="enrolment_state",
            )
        if enrolment["payment_status"] == "waived":
            raise StateError(
                f"enrolment #{enrolment_id} is already waived", code="enrolment_waived"
            )
        conn.execute(
            "UPDATE education_enrolments SET amount_due_cents = amount_paid_cents,"
            " payment_status = 'waived', waive_reason = ? WHERE id = ?",
            (clean_reason, enrolment_id),
        )
        audit.record(
            conn,
            actor,
            "education.fee_waived",
            "education_enrolment",
            enrolment_id,
            {"reason": clean_reason, "balance_cents": int(enrolment["balance_cents"])},
        )
    return _enrolment_view(conn, enrolment_id)


def mark_attendance(
    conn: sqlite3.Connection,
    actor: str,
    enrolment_id: int,
    *,
    attended: bool,
    now: str,
) -> dict[str, Any]:
    """Mark an enrolled participant attended or no-show.

    Only once at least one session of the programme has started,
    judged against the explicit ``now``.
    """
    moment = parse_datetime(now, "now")
    with mutate(conn):
        enrolment = _enrolment_view(conn, enrolment_id)
        if enrolment["status"] != "enrolled":
            raise StateError(
                f"enrolment #{enrolment_id} is {enrolment['status']};"
                " only enrolled participants can be marked",
                code="enrolment_state",
            )
        started = conn.execute(
            "SELECT COUNT(*) AS n FROM education_sessions"
            " WHERE programme_id = ? AND status != 'cancelled' AND starts_at <= ?",
            (int(enrolment["programme_id"]), format_datetime(moment)),
        ).fetchone()
        if started is None or int(started["n"]) == 0:
            raise StateError(
                f"no session of {enrolment['programme_code']} has started by {now};"
                " attendance cannot be marked yet",
                code="session_not_started",
            )
        target = "attended" if attended else "no_show"
        conn.execute(
            "UPDATE education_enrolments SET status = ? WHERE id = ?",
            (target, enrolment_id),
        )
        audit.record(
            conn,
            actor,
            f"education.attendance_{target}",
            "education_enrolment",
            enrolment_id,
            {},
        )
    return _enrolment_view(conn, enrolment_id)


# ------------------------------------------------------------------ reports


def programme_report(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fill, waitlist and money for one programme."""
    programme = _programme_by_code(conn, code)
    programme_id = int(programme["id"])
    enrolments = list_enrolments(conn, programme_code=code)
    live = [e for e in enrolments if e["status"] in ("enrolled", "attended", "no_show")]
    collected = conn.execute(
        "SELECT COALESCE(SUM(p.amount_cents), 0) AS total"
        " FROM education_payments p"
        " JOIN education_enrolments e ON e.id = p.enrolment_id"
        " WHERE e.programme_id = ? AND e.status != 'cancelled'",
        (programme_id,),
    ).fetchone()
    refunds = conn.execute(
        "SELECT COALESCE(SUM(amount_paid_cents), 0) AS total"
        " FROM education_enrolments"
        " WHERE programme_id = ? AND status = 'cancelled'",
        (programme_id,),
    ).fetchone()
    sessions = list_sessions(conn, programme_code=code)
    return {
        "programme": programme,
        "sessions_total": len([s for s in sessions if s["status"] != "cancelled"]),
        "sessions_completed": len([s for s in sessions if s["status"] == "completed"]),
        "enrolments_by_status": {
            status: len([e for e in enrolments if e["status"] == status])
            for status in ENROLMENT_STATUSES
        },
        "seats_taken": int(programme["seats_taken"]),
        "capacity": int(programme["capacity"]),
        "fill_percent": programme["fill_percent"],
        "waitlisted_seats": int(programme["waitlisted_seats"]),
        "revenue_collected_cents": int(collected["total"]) if collected else 0,
        "outstanding_cents": sum(int(e["balance_cents"]) for e in live),
        "refunds_due_cents": int(refunds["total"]) if refunds else 0,
        "waived_count": len([e for e in enrolments if e["payment_status"] == "waived"]),
    }


def facilitator_load(
    conn: sqlite3.Connection,
    *,
    starts_on: str | None = None,
    ends_on: str | None = None,
) -> list[dict[str, Any]]:
    """Sessions and minutes per facilitator over an optional period."""
    clauses = ["s.status != 'cancelled'"]
    params: list[Any] = []
    if starts_on is not None:
        clauses.append("s.starts_at >= ?")
        params.append(parse_date(starts_on, "starts_on").isoformat())
    if ends_on is not None:
        clauses.append("s.starts_at < ?")
        params.append((parse_date(ends_on, "ends_on") + timedelta(days=1)).isoformat())
    rows = conn.execute(
        "SELECT s.facilitator_person_id, p.code AS facilitator_code,"
        " p.name AS facilitator_name, s.starts_at, s.ends_at,"
        " s.programme_id FROM education_sessions s"
        " JOIN people p ON p.id = s.facilitator_person_id"
        f" WHERE {' AND '.join(clauses)} ORDER BY p.code, s.starts_at",
        params,
    ).fetchall()
    load: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = load.setdefault(
            str(row["facilitator_code"]),
            {
                "facilitator_code": row["facilitator_code"],
                "facilitator_name": row["facilitator_name"],
                "sessions": 0,
                "minutes": 0,
                "programmes": set(),
            },
        )
        minutes = parse_datetime(str(row["ends_at"])) - parse_datetime(str(row["starts_at"]))
        bucket["sessions"] += 1
        bucket["minutes"] += int(minutes.total_seconds() // 60)
        bucket["programmes"].add(int(row["programme_id"]))
    result = []
    for bucket in load.values():
        bucket["programmes"] = len(bucket["programmes"])
        result.append(bucket)
    return sorted(result, key=lambda entry: (-int(entry["minutes"]), entry["facilitator_code"]))
