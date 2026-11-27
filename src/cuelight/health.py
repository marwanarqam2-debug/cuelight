"""Company health: practitioners, episodes, appointments, fitness.

The company keeps bodies and voices working. **Practitioners** —
physiotherapists, osteopaths, vocal coaches, doctors, psychologists,
massage therapists — carry a session fee and length. An **episode**
is one person's injury, illness, vocal or mental-health problem,
optionally tied to the production it happened on, with a fitness
state that stage management actually uses: ``fit``, ``modified``
(light duties, no lifts, mark the dance) or ``unfit``. An episode
walks ``open -> under_treatment -> cleared -> closed``; clearing
requires the person to be back to ``fit`` and a written clearance
note, so nobody returns to full duties on a verbal nod.

**Appointments** book a person with a practitioner, optionally
against an episode. Neither side may double-book: overlapping live
appointments for the practitioner or the person are refused, an
inactive practitioner takes no new bookings, and an appointment
against a closed episode is refused. Appointments walk ``booked ->
attended`` (or ``no_show`` / ``cancelled``; cancelling inside 24
hours still charges half the fee). Attended appointments — and late
cancellations, at their charge — are invoiced once and paid against
that invoice, never beyond what is owed.

Reports answer the questions a company manager asks on Monday:
who is unfit or modified on a given date (so cover can be planned),
what treatment cost each production, each practitioner's workload
and no-show rate, and which episodes have run long without review.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, people, records
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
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

PRACTITIONER_KINDS = (
    "physio",
    "osteopath",
    "vocal_coach",
    "doctor",
    "psychologist",
    "massage",
)
EPISODE_KINDS = ("injury", "illness", "vocal", "mental_health", "other")
FITNESS_STATES = ("fit", "modified", "unfit")
EPISODE_STATUSES = ("open", "under_treatment", "cleared", "closed")
APPOINTMENT_STATUSES = ("booked", "attended", "no_show", "cancelled")
LATE_CANCEL_HOURS = 24


# ------------------------------------------------------------ practitioners


def _practitioner_view(conn: sqlite3.Connection, practitioner_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT hp.*,
               (SELECT COUNT(*) FROM health_appointments a
                 WHERE a.practitioner_id = hp.id AND a.status = 'booked')
                   AS booked_count,
               (SELECT COUNT(*) FROM health_appointments a
                 WHERE a.practitioner_id = hp.id AND a.status = 'attended')
                   AS attended_count
          FROM health_practitioners hp WHERE hp.id = ?
        """,
        (practitioner_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"practitioner #{practitioner_id} does not exist", code="practitioner_not_found"
        )
    return view


def get_practitioner(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one practitioner by code."""
    row = conn.execute(
        "SELECT id FROM health_practitioners WHERE code = ?",
        (clean_code(code, "practitioner code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"practitioner {code} does not exist", code="practitioner_not_found")
    return _practitioner_view(conn, int(row["id"]))


def add_practitioner(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    email: str,
    session_fee_cents: int = 0,
    session_minutes: int = 45,
) -> dict[str, Any]:
    """Register a practitioner the company can book."""
    practitioner_code = clean_code(code, "practitioner code")
    kind = _choice(kind, PRACTITIONER_KINDS, "kind")
    fee = bounded_int(session_fee_cents, "session_fee_cents", minimum=0, maximum=10_000_000)
    minutes = bounded_int(session_minutes, "session_minutes", minimum=5, maximum=480)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM health_practitioners WHERE code = ?", (practitioner_code,)
        ).fetchone():
            raise ConflictError(
                f"practitioner {practitioner_code} already exists", code="practitioner_exists"
            )
        cursor = conn.execute(
            "INSERT INTO health_practitioners (code, name, kind, email,"
            " session_fee_cents, session_minutes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                practitioner_code,
                clean_text(name, "name"),
                kind,
                clean_email(email),
                fee,
                minutes,
            ),
        )
        practitioner_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "health.practitioner_add",
            "health_practitioner",
            practitioner_id,
            {"code": practitioner_code, "kind": kind},
        )
    return _practitioner_view(conn, practitioner_id)


def set_practitioner_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Activate/deactivate a practitioner; booked sessions block it."""
    status = _choice(status, ("active", "inactive"), "status")
    with mutate(conn):
        practitioner = get_practitioner(conn, code)
        if status == "inactive" and int(practitioner["booked_count"]) > 0:
            raise StateError(
                f"{practitioner['code']} still has {practitioner['booked_count']}"
                " booked appointment(s)",
                code="practitioner_booked",
            )
        conn.execute(
            "UPDATE health_practitioners SET status = ? WHERE id = ?",
            (status, practitioner["id"]),
        )
        audit.record(
            conn,
            actor,
            "health.practitioner_status",
            "health_practitioner",
            int(practitioner["id"]),
            {"status": status},
        )
    return _practitioner_view(conn, int(practitioner["id"]))


def list_practitioners(
    conn: sqlite3.Connection, *, kind: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List practitioners, optionally by kind or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, PRACTITIONER_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("active", "inactive"), "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM health_practitioners {where} ORDER BY code", params
    ).fetchall()
    return [_practitioner_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- episodes


def _episode_view(conn: sqlite3.Connection, episode_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT he.*, pe.code AS person_code, pe.name AS person_name,
               pr.code AS production_code,
               (SELECT COUNT(*) FROM health_appointments a
                 WHERE a.episode_id = he.id AND a.status = 'attended')
                   AS attended_count,
               (SELECT COUNT(*) FROM health_appointments a
                 WHERE a.episode_id = he.id AND a.status = 'booked')
                   AS booked_count
          FROM health_episodes he
          JOIN people pe ON pe.id = he.person_id
          LEFT JOIN productions pr ON pr.id = he.production_id
         WHERE he.id = ?
        """,
        (episode_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"health episode #{episode_id} does not exist", code="episode_not_found"
        )
    return view


def get_episode(conn: sqlite3.Connection, episode_id: int) -> dict[str, Any]:
    """Fetch one episode by id."""
    return _episode_view(conn, episode_id)


def add_episode(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    kind: str,
    description: str,
    started_on: str,
    body_area: str = "",
    fitness: str = "modified",
    production_code: str | None = None,
    expected_return_on: str | None = None,
) -> dict[str, Any]:
    """Open a health episode for a company member."""
    kind = _choice(kind, EPISODE_KINDS, "kind")
    fitness = _choice(fitness, FITNESS_STATES, "fitness")
    with mutate(conn):
        person = people.get_person(conn, person_code)
        started = parse_date(started_on, "started_on")
        expected: date | None = None
        if expected_return_on is not None:
            expected = parse_date(expected_return_on, "expected_return_on")
            if expected < started:
                raise ValidationError(
                    "expected return cannot precede the episode start", code="bad_range"
                )
        production_id: int | None = None
        if production_code is not None:
            production = conn.execute(
                "SELECT id FROM productions WHERE code = ?",
                (clean_code(production_code, "production code"),),
            ).fetchone()
            if production is None:
                raise NotFoundError(
                    f"production {production_code} does not exist", code="production_not_found"
                )
            production_id = int(production["id"])
        cursor = conn.execute(
            "INSERT INTO health_episodes (person_id, production_id, kind,"
            " body_area, description, fitness, status, started_on,"
            " expected_return_on) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                person["id"],
                production_id,
                kind,
                clean_text(body_area, "body_area", max_length=80, allow_empty=True),
                clean_text(description, "description", max_length=1000),
                fitness,
                started.isoformat(),
                expected.isoformat() if expected else None,
            ),
        )
        episode_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "health.episode_open",
            "health_episode",
            episode_id,
            {"person": person["code"], "kind": kind, "fitness": fitness},
        )
    return _episode_view(conn, episode_id)


def list_episodes(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    status: str | None = None,
    fitness: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """List episodes, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("he.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if status is not None:
        clauses.append("he.status = ?")
        params.append(_choice(status, EPISODE_STATUSES, "status"))
    if fitness is not None:
        clauses.append("he.fitness = ?")
        params.append(_choice(fitness, FITNESS_STATES, "fitness"))
    if production_code is not None:
        production = conn.execute(
            "SELECT id FROM productions WHERE code = ?",
            (clean_code(production_code, "production code"),),
        ).fetchone()
        if production is None:
            raise NotFoundError(
                f"production {production_code} does not exist", code="production_not_found"
            )
        clauses.append("he.production_id = ?")
        params.append(int(production["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT he.id FROM health_episodes he {where}" " ORDER BY he.started_on DESC, he.id DESC",
        params,
    ).fetchall()
    return [_episode_view(conn, int(row["id"])) for row in rows]


def set_fitness(
    conn: sqlite3.Connection,
    actor: str,
    episode_id: int,
    *,
    fitness: str,
    note: str = "",
    expected_return_on: str | None = None,
) -> dict[str, Any]:
    """Record a fitness change on a live episode."""
    fitness = _choice(fitness, FITNESS_STATES, "fitness")
    with mutate(conn):
        episode = _episode_view(conn, episode_id)
        if episode["status"] in ("cleared", "closed"):
            raise StateError(
                f"episode #{episode_id} is {episode['status']}; fitness is settled",
                code="episode_settled",
            )
        expected: str | None = episode["expected_return_on"]
        if expected_return_on is not None:
            parsed = parse_date(expected_return_on, "expected_return_on")
            if parsed.isoformat() < episode["started_on"]:
                raise ValidationError(
                    "expected return cannot precede the episode start", code="bad_range"
                )
            expected = parsed.isoformat()
        status = "under_treatment" if episode["status"] == "open" else episode["status"]
        conn.execute(
            "UPDATE health_episodes SET fitness = ?, status = ?,"
            " expected_return_on = ? WHERE id = ?",
            (fitness, status, expected, episode_id),
        )
        audit.record(
            conn,
            actor,
            "health.episode_fitness",
            "health_episode",
            episode_id,
            {
                "fitness": fitness,
                "note": clean_text(note, "note", max_length=500, allow_empty=True),
            },
        )
    return _episode_view(conn, episode_id)


def clear_episode(
    conn: sqlite3.Connection, actor: str, episode_id: int, *, cleared_on: str, note: str
) -> dict[str, Any]:
    """Clear a person back to full duties; requires fit + a note."""
    with mutate(conn):
        episode = _episode_view(conn, episode_id)
        if episode["status"] not in ("open", "under_treatment"):
            raise StateError(
                f"episode #{episode_id} is {episode['status']}; it cannot be cleared",
                code="bad_transition",
            )
        if episode["fitness"] != "fit":
            raise StateError(
                f"{episode['person_code']} is {episode['fitness']};"
                " clearance requires fitness 'fit' first",
                code="not_fit",
            )
        cleared = parse_date(cleared_on, "cleared_on")
        if cleared.isoformat() < episode["started_on"]:
            raise ValidationError("clearance cannot precede the episode start", code="bad_range")
        conn.execute(
            "UPDATE health_episodes SET status = 'cleared', cleared_on = ?,"
            " clearance_note = ? WHERE id = ?",
            (cleared.isoformat(), clean_text(note, "note", max_length=1000), episode_id),
        )
        audit.record(conn, actor, "health.episode_clear", "health_episode", episode_id, {})
    return _episode_view(conn, episode_id)


def close_episode(conn: sqlite3.Connection, actor: str, episode_id: int) -> dict[str, Any]:
    """Close a cleared episode once no appointments remain booked."""
    with mutate(conn):
        episode = _episode_view(conn, episode_id)
        if episode["status"] != "cleared":
            raise StateError(
                f"episode #{episode_id} is {episode['status']}; only cleared" " episodes close",
                code="bad_transition",
            )
        if int(episode["booked_count"]) > 0:
            raise StateError(
                f"episode #{episode_id} still has booked appointments",
                code="episode_booked",
            )
        conn.execute("UPDATE health_episodes SET status = 'closed' WHERE id = ?", (episode_id,))
        audit.record(conn, actor, "health.episode_close", "health_episode", episode_id, {})
    return _episode_view(conn, episode_id)


# -------------------------------------------------------------- appointments


def _appointment_view(conn: sqlite3.Connection, appointment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ha.*, hp.code AS practitioner_code, hp.name AS practitioner_name,
               pe.code AS person_code, pe.name AS person_name,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM health_payments p
                 WHERE p.appointment_id = ha.id) AS paid_cents
          FROM health_appointments ha
          JOIN health_practitioners hp ON hp.id = ha.practitioner_id
          JOIN people pe ON pe.id = ha.person_id
         WHERE ha.id = ?
        """,
        (appointment_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"appointment #{appointment_id} does not exist", code="appointment_not_found"
        )
    view["owed_cents"] = int(view["charge_cents"]) - int(view["paid_cents"])
    return view


def get_appointment(conn: sqlite3.Connection, appointment_id: int) -> dict[str, Any]:
    """Fetch one appointment by id."""
    return _appointment_view(conn, appointment_id)


def _clash(
    conn: sqlite3.Connection,
    *,
    column: str,
    owner_id: int,
    starts: datetime,
    ends: datetime,
) -> bool:
    records.require_identifier(column, frozenset({"person_id", "practitioner_id"}), "column")
    rows = conn.execute(
        f"SELECT starts_at, minutes FROM health_appointments"
        f" WHERE {column} = ? AND status = 'booked'",
        (owner_id,),
    ).fetchall()
    for row in rows:
        other_start = parse_datetime(str(row["starts_at"]), "starts_at")
        other_end = other_start + timedelta(minutes=int(row["minutes"]))
        if starts < other_end and other_start < ends:
            return True
    return False


def book_appointment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    practitioner_code: str,
    person_code: str,
    starts_at: str,
    minutes: int | None = None,
    episode_id: int | None = None,
    fee_cents: int | None = None,
) -> dict[str, Any]:
    """Book a person with a practitioner, clash-checked both ways."""
    with mutate(conn):
        practitioner = get_practitioner(conn, practitioner_code)
        if practitioner["status"] != "active":
            raise StateError(
                f"{practitioner['code']} is inactive and takes no bookings",
                code="practitioner_inactive",
            )
        person = people.get_person(conn, person_code)
        starts = parse_datetime(starts_at, "starts_at")
        length = bounded_int(
            minutes if minutes is not None else int(practitioner["session_minutes"]),
            "minutes",
            minimum=5,
            maximum=480,
        )
        fee = bounded_int(
            fee_cents if fee_cents is not None else int(practitioner["session_fee_cents"]),
            "fee_cents",
            minimum=0,
            maximum=10_000_000,
        )
        if episode_id is not None:
            episode = _episode_view(conn, episode_id)
            if int(episode["person_id"]) != int(person["id"]):
                raise ValidationError(
                    f"episode #{episode_id} belongs to {episode['person_code']},"
                    f" not {person['code']}",
                    code="episode_person_mismatch",
                )
            if episode["status"] == "closed":
                raise StateError(f"episode #{episode_id} is closed", code="episode_closed")
        ends = starts + timedelta(minutes=length)
        if _clash(
            conn,
            column="practitioner_id",
            owner_id=int(practitioner["id"]),
            starts=starts,
            ends=ends,
        ):
            raise ConflictError(
                f"{practitioner['code']} already has an appointment overlapping"
                f" {format_datetime(starts)}",
                code="practitioner_clash",
            )
        if _clash(conn, column="person_id", owner_id=int(person["id"]), starts=starts, ends=ends):
            raise ConflictError(
                f"{person['code']} already has an appointment overlapping"
                f" {format_datetime(starts)}",
                code="person_clash",
            )
        cursor = conn.execute(
            "INSERT INTO health_appointments (practitioner_id, person_id,"
            " episode_id, starts_at, minutes, fee_cents, charge_cents, status)"
            " VALUES (?, ?, ?, ?, ?, ?, 0, 'booked')",
            (
                practitioner["id"],
                person["id"],
                episode_id,
                format_datetime(starts),
                length,
                fee,
            ),
        )
        appointment_id = int(cursor.lastrowid or 0)
        if episode_id is not None:
            conn.execute(
                "UPDATE health_episodes SET status = 'under_treatment'"
                " WHERE id = ? AND status = 'open'",
                (episode_id,),
            )
        audit.record(
            conn,
            actor,
            "health.appointment_book",
            "health_appointment",
            appointment_id,
            {"practitioner": practitioner["code"], "person": person["code"]},
        )
    return _appointment_view(conn, appointment_id)


def list_appointments(
    conn: sqlite3.Connection,
    *,
    practitioner_code: str | None = None,
    person_code: str | None = None,
    episode_id: int | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List appointments in time order."""
    clauses: list[str] = []
    params: list[Any] = []
    if practitioner_code is not None:
        clauses.append("ha.practitioner_id = ?")
        params.append(get_practitioner(conn, practitioner_code)["id"])
    if person_code is not None:
        clauses.append("ha.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if episode_id is not None:
        clauses.append("ha.episode_id = ?")
        params.append(episode_id)
    if status is not None:
        clauses.append("ha.status = ?")
        params.append(_choice(status, APPOINTMENT_STATUSES, "status"))
    if since is not None:
        clauses.append("ha.starts_at >= ?")
        params.append(format_datetime(parse_datetime(since, "since")))
    if until is not None:
        clauses.append("ha.starts_at <= ?")
        params.append(format_datetime(parse_datetime(until, "until")))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT ha.id FROM health_appointments ha {where}" " ORDER BY ha.starts_at, ha.id",
        params,
    ).fetchall()
    return [_appointment_view(conn, int(row["id"])) for row in rows]


def _settle_appointment(
    conn: sqlite3.Connection,
    actor: str,
    appointment_id: int,
    *,
    status: str,
    charge: Callable[[dict[str, Any]], int],
    action: str,
) -> dict[str, Any]:
    # ``charge`` derives the amount from the appointment as read
    # inside the write transaction, so the fee charged is the fee
    # on record when the settlement commits.
    with mutate(conn):
        appointment = _appointment_view(conn, appointment_id)
        if appointment["status"] != "booked":
            raise StateError(
                f"appointment #{appointment_id} is {appointment['status']};"
                f" it cannot become {status}",
                code="bad_transition",
            )
        charge_cents = charge(appointment)
        conn.execute(
            "UPDATE health_appointments SET status = ?, charge_cents = ?" " WHERE id = ?",
            (status, charge_cents, appointment_id),
        )
        audit.record(
            conn,
            actor,
            action,
            "health_appointment",
            appointment_id,
            {"status": status, "charge_cents": charge_cents},
        )
    return _appointment_view(conn, appointment_id)


def attend_appointment(conn: sqlite3.Connection, actor: str, appointment_id: int) -> dict[str, Any]:
    """Mark an appointment attended; the full fee is charged."""
    _appointment_view(conn, appointment_id)
    return _settle_appointment(
        conn,
        actor,
        appointment_id,
        status="attended",
        charge=lambda appointment: int(appointment["fee_cents"]),
        action="health.appointment_attend",
    )


def no_show_appointment(
    conn: sqlite3.Connection, actor: str, appointment_id: int
) -> dict[str, Any]:
    """Mark a no-show; the full fee is still charged."""
    _appointment_view(conn, appointment_id)
    return _settle_appointment(
        conn,
        actor,
        appointment_id,
        status="no_show",
        charge=lambda appointment: int(appointment["fee_cents"]),
        action="health.appointment_no_show",
    )


def cancel_appointment(
    conn: sqlite3.Connection, actor: str, appointment_id: int, *, cancelled_at: str
) -> dict[str, Any]:
    """Cancel an appointment; inside 24 hours half the fee is charged."""
    appointment = _appointment_view(conn, appointment_id)
    cancelled = parse_datetime(cancelled_at, "cancelled_at")

    def charge(current: dict[str, Any]) -> int:
        starts = parse_datetime(str(current["starts_at"]), "starts_at")
        late = starts - cancelled < timedelta(hours=LATE_CANCEL_HOURS)
        return (int(current["fee_cents"]) + 1) // 2 if late else 0

    charge(appointment)  # surface input errors in the original order
    return _settle_appointment(
        conn,
        actor,
        appointment_id,
        status="cancelled",
        charge=charge,
        action="health.appointment_cancel",
    )


def invoice_appointment(
    conn: sqlite3.Connection,
    actor: str,
    appointment_id: int,
    *,
    invoiced_on: str,
    reference: str,
) -> dict[str, Any]:
    """Record the practitioner's invoice for a charged appointment."""
    with mutate(conn):
        appointment = _appointment_view(conn, appointment_id)
        if appointment["invoiced_on"] is not None:
            raise StateError(
                f"appointment #{appointment_id} is already invoiced", code="already_invoiced"
            )
        if appointment["status"] == "booked" or int(appointment["charge_cents"]) <= 0:
            raise StateError(
                f"appointment #{appointment_id} has no charge to invoice",
                code="not_invoiceable",
            )
        invoiced = parse_date(invoiced_on, "invoiced_on")
        conn.execute(
            "UPDATE health_appointments SET invoiced_on = ?," " invoice_reference = ? WHERE id = ?",
            (
                invoiced.isoformat(),
                clean_text(reference, "reference", max_length=60),
                appointment_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "health.appointment_invoice",
            "health_appointment",
            appointment_id,
            {"owed_cents": appointment["owed_cents"]},
        )
    return _appointment_view(conn, appointment_id)


def pay_appointment(
    conn: sqlite3.Connection,
    actor: str,
    appointment_id: int,
    *,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Pay against an invoiced appointment, never beyond what is owed."""
    with mutate(conn):
        appointment = _appointment_view(conn, appointment_id)
        if appointment["invoiced_on"] is None:
            raise StateError(
                f"appointment #{appointment_id} is not invoiced yet", code="not_invoiced"
            )
        amount = bounded_int(amount_cents, "amount_cents", minimum=1, maximum=10_000_000)
        if amount > int(appointment["owed_cents"]):
            raise ValidationError(
                f"payment exceeds the {appointment['owed_cents']} cents owed",
                code="overpayment",
            )
        paid = parse_date(paid_on, "paid_on")
        conn.execute(
            "INSERT INTO health_payments (appointment_id, amount_cents,"
            " paid_on, reference) VALUES (?, ?, ?, ?)",
            (
                appointment_id,
                amount,
                paid.isoformat(),
                clean_text(reference, "reference", max_length=60, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "health.appointment_pay",
            "health_appointment",
            appointment_id,
            {"amount_cents": amount},
        )
    return _appointment_view(conn, appointment_id)


# ----------------------------------------------------------------- reports


def fitness_report(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """Who is unfit or modified on a date, for cover planning."""
    day = parse_date(on, "on").isoformat()
    rows = conn.execute(
        """
        SELECT he.id FROM health_episodes he
         WHERE he.status IN ('open', 'under_treatment')
           AND he.fitness IN ('modified', 'unfit')
           AND he.started_on <= ?
           AND (he.cleared_on IS NULL OR he.cleared_on > ?)
         ORDER BY he.fitness = 'modified', he.started_on, he.id
        """,
        (day, day),
    ).fetchall()
    episodes = [_episode_view(conn, int(row["id"])) for row in rows]
    return {
        "on": day,
        "unfit": [e for e in episodes if e["fitness"] == "unfit"],
        "modified": [e for e in episodes if e["fitness"] == "modified"],
    }


def practitioner_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Workload, charges and no-show rate per practitioner."""
    rows = conn.execute(
        """
        SELECT hp.code AS practitioner_code, hp.name AS practitioner_name,
               hp.kind,
               SUM(ha.status = 'booked') AS booked,
               SUM(ha.status = 'attended') AS attended,
               SUM(ha.status = 'no_show') AS no_shows,
               SUM(ha.status = 'cancelled') AS cancelled,
               COALESCE(SUM(ha.charge_cents), 0) AS charged_cents,
               COALESCE(SUM(CASE WHEN ha.invoiced_on IS NOT NULL
                                 THEN ha.charge_cents ELSE 0 END), 0)
                   AS invoiced_cents
          FROM health_practitioners hp
          LEFT JOIN health_appointments ha ON ha.practitioner_id = hp.id
         GROUP BY hp.id
         ORDER BY hp.code
        """
    ).fetchall()
    report = rows_list(rows)
    for row in report:
        settled = int(row["attended"] or 0) + int(row["no_shows"] or 0)
        row["no_show_pct"] = (
            round(100.0 * int(row["no_shows"] or 0) / settled, 1) if settled else None
        )
        for key in ("booked", "attended", "no_shows", "cancelled"):
            row[key] = int(row[key] or 0)
    return report


def production_cost_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Treatment charges attributed to one production's episodes."""
    code = clean_code(production_code, "production code")
    production = conn.execute(
        "SELECT id, code, title FROM productions WHERE code = ?", (code,)
    ).fetchone()
    if production is None:
        raise NotFoundError(f"production {code} does not exist", code="production_not_found")
    row = conn.execute(
        """
        SELECT COUNT(DISTINCT he.id) AS episodes,
               COUNT(ha.id) AS appointments,
               COALESCE(SUM(ha.charge_cents), 0) AS charged_cents,
               COALESCE(SUM(CASE WHEN ha.status = 'attended'
                                 THEN ha.charge_cents ELSE 0 END), 0)
                   AS attended_cents
          FROM health_episodes he
          LEFT JOIN health_appointments ha ON ha.episode_id = he.id
         WHERE he.production_id = ?
        """,
        (production["id"],),
    ).fetchone()
    result = row_dict(row) or {}
    return {
        "production_code": production["code"],
        "title": production["title"],
        "episodes": int(result.get("episodes") or 0),
        "appointments": int(result.get("appointments") or 0),
        "charged_cents": int(result.get("charged_cents") or 0),
        "attended_cents": int(result.get("attended_cents") or 0),
    }


def long_episodes_report(
    conn: sqlite3.Connection, *, on: str, min_days: int = 28
) -> list[dict[str, Any]]:
    """Live episodes open at least ``min_days``, oldest first."""
    day = parse_date(on, "on")
    threshold = bounded_int(min_days, "min_days", minimum=1, maximum=3650)
    rows = conn.execute(
        "SELECT id, started_on FROM health_episodes"
        " WHERE status IN ('open', 'under_treatment') ORDER BY started_on, id"
    ).fetchall()
    report: list[dict[str, Any]] = []
    for row in rows:
        started = parse_date(str(row["started_on"]), "started_on")
        age = (day - started).days
        if age >= threshold:
            episode = _episode_view(conn, int(row["id"]))
            episode["age_days"] = age
            report.append(episode)
    return report


def outstanding_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Invoiced-but-unpaid and charged-but-uninvoiced totals."""
    row = conn.execute(
        """
        SELECT COALESCE(SUM(CASE WHEN invoiced_on IS NULL
                                 THEN charge_cents ELSE 0 END), 0)
                   AS uninvoiced_cents,
               COALESCE(SUM(CASE WHEN invoiced_on IS NOT NULL
                                 THEN charge_cents ELSE 0 END), 0)
                   AS invoiced_cents
          FROM health_appointments WHERE charge_cents > 0
        """
    ).fetchone()
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS paid FROM health_payments"
    ).fetchone()
    invoiced = int(row["invoiced_cents"]) if row else 0
    paid_cents = int(paid["paid"]) if paid else 0
    return {
        "uninvoiced_cents": int(row["uninvoiced_cents"]) if row else 0,
        "invoiced_cents": invoiced,
        "paid_cents": paid_cents,
        "outstanding_cents": invoiced - paid_cents,
    }
