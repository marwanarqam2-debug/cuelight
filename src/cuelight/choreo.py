"""Fight, intimacy and stunt choreography safety.

A **sequence** is a choreographed moment in a production — a fight,
an intimacy beat, a stunt — with a risk level and a lifecycle
``draft -> active -> retired`` (with ``suspended`` when safety
conditions break). **Participants** are the people in it; each must
hold a signed contract on the production and give explicit
**consent**, which can be withdrawn at any time. Withdrawal
suspends an active sequence immediately: nobody performs a moment
a participant no longer consents to.

High-risk sequences need a **certified coordinator** for that kind
of work, certification current on the performance date, and the
coordinator may not also be a participant in their own sequence.
Before performances, **check calls** rehearse the sequence and
record pass or fail; a fail, a stale check, missing consent, an
uncertified coordinator, or an open major **incident** each block
clearance. The clearance report answers, for one performance,
exactly which sequences may go on and why the others may not.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, boxoffice, people, productions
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
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

KINDS = ("fight", "intimacy", "stunt")
RISKS = ("low", "medium", "high")
SEQUENCE_STATUSES = ("draft", "active", "suspended", "retired")
CHECK_STATUSES = ("scheduled", "passed", "failed", "cancelled")
SEVERITIES = ("minor", "major")
MIN_PARTICIPANTS = {"fight": 2, "intimacy": 2, "stunt": 1}

SEQUENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}


# -------------------------------------------------------------- coordinators


def _coordinator_view(conn: sqlite3.Connection, row_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, p.code AS person_code, p.name AS person_name"
        " FROM choreo_coordinators c JOIN people p ON p.id = c.person_id"
        " WHERE c.id = ?",
        (row_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"certification #{row_id} not found", code="certification_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def certify_coordinator(
    conn: sqlite3.Connection,
    actor: str,
    person_code: str,
    *,
    kind: str,
    certified_on: str,
    expires_on: str,
    certifying_body: str = "",
) -> dict[str, Any]:
    """Record a coordinator certification for one kind of sequence."""
    _choice(kind, KINDS, "kind")
    with mutate(conn):
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        start = parse_date(certified_on, "certified_on")
        end = parse_date(expires_on, "expires_on")
        if end < start:
            raise ValidationError("expires_on is before certified_on", code="bad_range")
        overlap = conn.execute(
            "SELECT id FROM choreo_coordinators WHERE person_id = ? AND kind = ?"
            " AND certified_on <= ? AND expires_on >= ?",
            (int(person["id"]), kind, end.isoformat(), start.isoformat()),
        ).fetchone()
        if overlap is not None:
            raise ConflictError(
                f"{person['code']} already holds an overlapping {kind} certification"
                f" (#{overlap['id']})",
                code="certification_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO choreo_coordinators (person_id, kind, certified_on,"
            " expires_on, certifying_body) VALUES (?, ?, ?, ?, ?)",
            (
                int(person["id"]),
                kind,
                start.isoformat(),
                end.isoformat(),
                clean_text(certifying_body, "certifying_body", allow_empty=True),
            ),
        )
        row_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "choreo.certify",
            "choreo_coordinator",
            row_id,
            {"person": person["code"], "kind": kind, "expires_on": end.isoformat()},
        )
    return _coordinator_view(conn, row_id)


def list_coordinators(
    conn: sqlite3.Connection, *, kind: str | None = None, as_of: str | None = None
) -> list[dict[str, Any]]:
    """Certifications, optionally only those current on a date."""
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, KINDS, "kind"))
    if as_of is not None:
        day = parse_date(as_of, "as_of").isoformat()
        clauses.append("certified_on <= ? AND expires_on >= ?")
        params += [day, day]
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM choreo_coordinators {where} ORDER BY kind, expires_on, id", params
    ).fetchall()
    return [_coordinator_view(conn, int(row["id"])) for row in rows]


def _certified_on(
    conn: sqlite3.Connection, person_id: int, kind: str, day: date
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM choreo_coordinators WHERE person_id = ? AND kind = ?"
        " AND certified_on <= ? AND expires_on >= ? ORDER BY expires_on DESC LIMIT 1",
        (person_id, kind, day.isoformat(), day.isoformat()),
    ).fetchone()
    return row_dict(row)


# ----------------------------------------------------------------- sequences


def _sequence_view(conn: sqlite3.Connection, sequence_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, pr.code AS production_code,
               cp.code AS coordinator_code, cp.name AS coordinator_name
          FROM choreo_sequences s
          JOIN productions pr ON pr.id = s.production_id
          LEFT JOIN people cp ON cp.id = s.coordinator_person_id
         WHERE s.id = ?
        """,
        (sequence_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"sequence #{sequence_id} not found", code="sequence_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["participants"] = _participants(conn, sequence_id)
    return result


def _participants(conn: sqlite3.Connection, sequence_id: int) -> list[dict[str, Any]]:
    rows = rows_list(
        conn.execute(
            """
            SELECT pt.*, p.code AS person_code, p.name AS person_name,
                   r.code AS role_code
              FROM choreo_participants pt
              JOIN people p ON p.id = pt.person_id
              LEFT JOIN roles r ON r.id = pt.role_id
             WHERE pt.sequence_id = ? AND pt.status = 'active'
             ORDER BY p.code
            """,
            (sequence_id,),
        ).fetchall()
    )
    for row in rows:
        consent = _current_consent(conn, sequence_id, int(row["person_id"]))
        row["consent"] = consent["status"] if consent else "missing"
    return rows


def _current_consent(
    conn: sqlite3.Connection, sequence_id: int, person_id: int
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM choreo_consents WHERE sequence_id = ? AND person_id = ?"
        " ORDER BY id DESC LIMIT 1",
        (sequence_id, person_id),
    ).fetchone()
    return row_dict(row)


def get_sequence(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """Fetch one sequence by production and code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM choreo_sequences WHERE production_id = ? AND code = ?",
        (int(production["id"]), clean_code(code, "sequence code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"sequence {code.upper()} not found in {production['code']}",
            code="sequence_not_found",
        )
    return _sequence_view(conn, int(row["id"]))


def add_sequence(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    name: str,
    kind: str,
    risk: str = "medium",
    coordinator_code: str | None = None,
    check_window_days: int = 7,
    notes: str = "",
) -> dict[str, Any]:
    """Create a draft sequence; activation enforces the safety gates."""
    _choice(kind, KINDS, "kind")
    _choice(risk, RISKS, "risk")
    bounded_int(check_window_days, "check_window_days", minimum=1, maximum=90)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        sequence_code = clean_code(code, "sequence code")
        coordinator_id: int | None = None
        if coordinator_code is not None:
            coordinator = people.get_person(conn, coordinator_code)
            coordinator_id = int(coordinator["id"])
        clash = conn.execute(
            "SELECT id FROM choreo_sequences WHERE production_id = ? AND code = ?",
            (int(production["id"]), sequence_code),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"sequence {sequence_code} already exists in {production['code']}",
                code="sequence_exists",
            )
        cursor = conn.execute(
            "INSERT INTO choreo_sequences (production_id, code, name, kind,"
            " risk, coordinator_person_id, check_window_days, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(production["id"]),
                sequence_code,
                clean_text(name, "name"),
                kind,
                risk,
                coordinator_id,
                check_window_days,
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        sequence_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "choreo.sequence_add",
            "choreo_sequence",
            sequence_id,
            {"production": production["code"], "code": sequence_code, "kind": kind, "risk": risk},
        )
    return _sequence_view(conn, sequence_id)


def set_coordinator(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    coordinator_code: str | None,
) -> dict[str, Any]:
    """Assign or clear a sequence's coordinator (never a participant)."""
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        if sequence["status"] == "retired":
            raise StateError("sequence is retired", code="sequence_final")
        coordinator_id: int | None = None
        if coordinator_code is not None:
            coordinator = people.get_person(conn, coordinator_code)
            if any(int(p["person_id"]) == int(coordinator["id"]) for p in sequence["participants"]):
                raise StateError(
                    "the coordinator cannot participate in their own sequence",
                    code="coordinator_is_participant",
                )
            coordinator_id = int(coordinator["id"])
        if sequence["risk"] == "high" and coordinator_id is None and sequence["status"] == "active":
            raise StateError(
                "a high-risk active sequence cannot lose its coordinator",
                code="coordinator_required",
            )
        conn.execute(
            "UPDATE choreo_sequences SET coordinator_person_id = ? WHERE id = ?",
            (coordinator_id, int(sequence["id"])),
        )
        audit.record(
            conn,
            actor,
            "choreo.coordinator_set",
            "choreo_sequence",
            int(sequence["id"]),
            {"coordinator": coordinator_code},
        )
    return _sequence_view(conn, int(sequence["id"]))


def list_sequences(
    conn: sqlite3.Connection, production_code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Sequences of a production, by code."""
    production = productions.get_production(conn, production_code)
    clauses = ["production_id = ?"]
    params: list[Any] = [int(production["id"])]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, SEQUENCE_STATUSES, "status"))
    rows = conn.execute(
        f"SELECT id FROM choreo_sequences WHERE {' AND '.join(clauses)} ORDER BY code",
        params,
    ).fetchall()
    return [_sequence_view(conn, int(row["id"])) for row in rows]


def add_participant(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    person_code: str,
    *,
    role_code: str | None = None,
) -> dict[str, Any]:
    """Add a participant: active person, signed contract, not coordinator."""
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        if sequence["status"] == "retired":
            raise StateError("sequence is retired", code="sequence_final")
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        if sequence["coordinator_person_id"] is not None and int(
            sequence["coordinator_person_id"]
        ) == int(person["id"]):
            raise StateError(
                "the coordinator cannot participate in their own sequence",
                code="coordinator_is_participant",
            )
        role_id: int | None = None
        if role_code is not None:
            role_id = int(productions.get_role(conn, production_code, role_code)["id"])
        contract = conn.execute(
            "SELECT id FROM contracts WHERE person_id = ? AND production_id = ?"
            " AND status IN ('signed', 'active') LIMIT 1",
            (int(person["id"]), int(sequence["production_id"])),
        ).fetchone()
        if contract is None:
            raise StateError(
                f"{person['code']} has no signed contract on {production_code.upper()}",
                code="no_signed_contract",
            )
        live = conn.execute(
            "SELECT id FROM choreo_participants WHERE sequence_id = ?"
            " AND person_id = ? AND status = 'active'",
            (int(sequence["id"]), int(person["id"])),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"{person['code']} already participates in {sequence['code']}",
                code="already_participant",
            )
        conn.execute(
            "INSERT INTO choreo_participants (sequence_id, person_id, role_id)" " VALUES (?, ?, ?)",
            (int(sequence["id"]), int(person["id"]), role_id),
        )
        audit.record(
            conn,
            actor,
            "choreo.participant_add",
            "choreo_sequence",
            int(sequence["id"]),
            {"person": person["code"], "role": role_code},
        )
    return _sequence_view(conn, int(sequence["id"]))


def remove_participant(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, person_code: str
) -> dict[str, Any]:
    """Remove a participant; an active sequence below strength suspends."""
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        person = people.get_person(conn, person_code)
        cursor = conn.execute(
            "UPDATE choreo_participants SET status = 'removed'"
            " WHERE sequence_id = ? AND person_id = ? AND status = 'active'",
            (int(sequence["id"]), int(person["id"])),
        )
        if not cursor.rowcount:
            raise NotFoundError(
                f"{person['code']} does not participate in {sequence['code']}",
                code="participant_not_found",
            )
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM choreo_participants"
            " WHERE sequence_id = ? AND status = 'active'",
            (int(sequence["id"]),),
        ).fetchone()["n"]
        suspended = False
        if (
            sequence["status"] == "active"
            and int(remaining) < MIN_PARTICIPANTS[str(sequence["kind"])]
        ):
            conn.execute(
                "UPDATE choreo_sequences SET status = 'suspended' WHERE id = ?",
                (int(sequence["id"]),),
            )
            suspended = True
        audit.record(
            conn,
            actor,
            "choreo.participant_remove",
            "choreo_sequence",
            int(sequence["id"]),
            {"person": person["code"], "suspended": suspended},
        )
    return _sequence_view(conn, int(sequence["id"]))


# -------------------------------------------------------------------- consent


def grant_consent(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    person_code: str,
    *,
    granted_at: str,
    witness: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record a participant's consent (witness required for intimacy)."""
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        person = people.get_person(conn, person_code)
        if not any(int(p["person_id"]) == int(person["id"]) for p in sequence["participants"]):
            raise StateError(
                f"{person['code']} does not participate in {sequence['code']}",
                code="not_participant",
            )
        if sequence["kind"] == "intimacy" and not witness.strip():
            raise ValidationError("intimacy consent needs a named witness", code="witness_required")
        current = _current_consent(conn, int(sequence["id"]), int(person["id"]))
        if current is not None and current["status"] == "granted":
            raise StateError(
                f"{person['code']} has already consented to {sequence['code']}",
                code="already_consented",
            )
        moment = parse_datetime(granted_at, "granted_at")
        cursor = conn.execute(
            "INSERT INTO choreo_consents (sequence_id, person_id, status,"
            " granted_at, witness, notes) VALUES (?, ?, 'granted', ?, ?, ?)",
            (
                int(sequence["id"]),
                int(person["id"]),
                format_datetime(moment),
                clean_text(witness, "witness", allow_empty=True),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        consent_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "choreo.consent_grant",
            "choreo_sequence",
            int(sequence["id"]),
            {"person": person["code"], "consent": consent_id},
        )
    return _sequence_view(conn, int(sequence["id"]))


def withdraw_consent(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    person_code: str,
    *,
    withdrawn_at: str,
    notes: str = "",
) -> dict[str, Any]:
    """Withdraw consent; an active sequence suspends immediately."""
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        person = people.get_person(conn, person_code)
        current = _current_consent(conn, int(sequence["id"]), int(person["id"]))
        if current is None or current["status"] != "granted":
            raise StateError(
                f"{person['code']} has no live consent to withdraw", code="no_live_consent"
            )
        moment = parse_datetime(withdrawn_at, "withdrawn_at")
        if moment < parse_datetime(str(current["granted_at"])):
            raise ValidationError("withdrawn_at is before the grant", code="bad_range")
        conn.execute(
            "UPDATE choreo_consents SET status = 'withdrawn', withdrawn_at = ?,"
            " notes = ? WHERE id = ?",
            (
                format_datetime(moment),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
                int(current["id"]),
            ),
        )
        suspended = sequence["status"] == "active"
        if suspended:
            conn.execute(
                "UPDATE choreo_sequences SET status = 'suspended' WHERE id = ?",
                (int(sequence["id"]),),
            )
        audit.record(
            conn,
            actor,
            "choreo.consent_withdraw",
            "choreo_sequence",
            int(sequence["id"]),
            {"person": person["code"], "suspended": suspended},
        )
    return _sequence_view(conn, int(sequence["id"]))


# ----------------------------------------------------------------- activation


def _activation_blockers(
    conn: sqlite3.Connection, sequence: dict[str, Any], as_of: date
) -> list[str]:
    blockers: list[str] = []
    participants = sequence["participants"]
    needed = MIN_PARTICIPANTS[str(sequence["kind"])]
    if len(participants) < needed:
        blockers.append(f"needs {needed} participant(s), has {len(participants)}")
    for participant in participants:
        if participant["consent"] != "granted":
            blockers.append(f"{participant['person_code']} consent is {participant['consent']}")
    if sequence["risk"] == "high":
        if sequence["coordinator_person_id"] is None:
            blockers.append("high risk needs a certified coordinator")
        elif (
            _certified_on(
                conn,
                int(sequence["coordinator_person_id"]),
                str(sequence["kind"]),
                as_of,
            )
            is None
        ):
            blockers.append(
                f"coordinator {sequence['coordinator_code']} is not certified"
                f" for {sequence['kind']} on {as_of.isoformat()}"
            )
    return blockers


def set_sequence_status(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    status: str,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Activate (gates enforced), suspend or retire a sequence."""
    _choice(status, SEQUENCE_STATUSES, "status")
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        current = str(sequence["status"])
        if status not in SEQUENCE_TRANSITIONS[current]:
            raise StateError(
                f"sequence cannot go from {current} to {status}", code="bad_transition"
            )
        if status == "active":
            day = parse_date(as_of, "as_of") if as_of else date.today()
            blockers = _activation_blockers(conn, sequence, day)
            if blockers:
                raise StateError(
                    "sequence is not safe to activate: " + "; ".join(blockers),
                    code="activation_blocked",
                )
        conn.execute(
            "UPDATE choreo_sequences SET status = ? WHERE id = ?",
            (status, int(sequence["id"])),
        )
        audit.record(
            conn,
            actor,
            "choreo.sequence_status",
            "choreo_sequence",
            int(sequence["id"]),
            {"from": current, "to": status},
        )
    return _sequence_view(conn, int(sequence["id"]))


# --------------------------------------------------------------------- checks


def _check_view(conn: sqlite3.Connection, check_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, s.code AS sequence_code, pr.code AS production_code,
               p.code AS checked_by_code
          FROM choreo_checks c
          JOIN choreo_sequences s ON s.id = c.sequence_id
          JOIN productions pr ON pr.id = s.production_id
          LEFT JOIN people p ON p.id = c.checked_by_person_id
         WHERE c.id = ?
        """,
        (check_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"check #{check_id} not found", code="check_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def schedule_check(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    scheduled_for: str,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Schedule a fight/intimacy check call before a performance.

    Consent is the gate: a sequence with a participant whose consent
    is missing or withdrawn cannot even be called to check.
    """
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        if sequence["status"] not in ("active", "suspended"):
            raise StateError(
                f"sequence is {sequence['status']}; only active/suspended sequences are checked",
                code="sequence_not_active",
            )
        missing = [p["person_code"] for p in sequence["participants"] if p["consent"] != "granted"]
        if missing:
            raise StateError(
                f"consent not current for: {', '.join(missing)}", code="consent_missing"
            )
        moment = parse_datetime(scheduled_for, "scheduled_for")
        if performance_id is not None:
            performance = boxoffice.get_performance(conn, performance_id)
            if int(performance["production_id"]) != int(sequence["production_id"]):
                raise ValidationError(
                    "performance belongs to another production", code="wrong_production"
                )
            if moment >= parse_datetime(str(performance["starts_at"])):
                raise ValidationError(
                    "a check call must be before curtain", code="check_after_curtain"
                )
        cursor = conn.execute(
            "INSERT INTO choreo_checks (sequence_id, performance_id,"
            " scheduled_for, notes) VALUES (?, ?, ?, ?)",
            (
                int(sequence["id"]),
                performance_id,
                format_datetime(moment),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "choreo.check_schedule",
            "choreo_check",
            check_id,
            {"sequence": sequence["code"], "performance": performance_id},
        )
    return _check_view(conn, check_id)


def record_check(
    conn: sqlite3.Connection,
    actor: str,
    check_id: int,
    *,
    result: str,
    checked_by_code: str,
    checked_at: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record a check call's pass/fail; a fail suspends the sequence."""
    _choice(result, ("passed", "failed"), "result")
    with mutate(conn):
        check = _check_view(conn, check_id)
        if check["status"] != "scheduled":
            raise StateError(f"check #{check_id} is {check['status']}", code="check_final")
        checker = people.get_person(conn, checked_by_code)
        sequence = _sequence_view(conn, int(check["sequence_id"]))
        if any(int(p["person_id"]) == int(checker["id"]) for p in sequence["participants"]):
            raise StateError(
                "a participant cannot check their own sequence", code="checker_is_participant"
            )
        moment = parse_datetime(checked_at, "checked_at")
        conn.execute(
            "UPDATE choreo_checks SET status = ?, checked_by_person_id = ?,"
            " checked_at = ?, notes = ? WHERE id = ?",
            (
                result,
                int(checker["id"]),
                format_datetime(moment),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
                check_id,
            ),
        )
        suspended = result == "failed" and sequence["status"] == "active"
        if suspended:
            conn.execute(
                "UPDATE choreo_sequences SET status = 'suspended' WHERE id = ?",
                (int(sequence["id"]),),
            )
        audit.record(
            conn,
            actor,
            "choreo.check_record",
            "choreo_check",
            check_id,
            {"sequence": sequence["code"], "result": result, "suspended": suspended},
        )
    return _check_view(conn, check_id)


def cancel_check(conn: sqlite3.Connection, actor: str, check_id: int) -> dict[str, Any]:
    """Cancel a scheduled check call."""
    with mutate(conn):
        check = _check_view(conn, check_id)
        if check["status"] != "scheduled":
            raise StateError(f"check #{check_id} is {check['status']}", code="check_final")
        conn.execute("UPDATE choreo_checks SET status = 'cancelled' WHERE id = ?", (check_id,))
        audit.record(conn, actor, "choreo.check_cancel", "choreo_check", check_id, {})
    return _check_view(conn, check_id)


def list_checks(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Check calls, soonest first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("s.production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        clauses.append("c.performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("c.status = ?")
        params.append(_choice(status, CHECK_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.id FROM choreo_checks c"
        f" JOIN choreo_sequences s ON s.id = c.sequence_id {where}"
        " ORDER BY c.scheduled_for, c.id",
        params,
    ).fetchall()
    return [_check_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ incidents


def _incident_view(conn: sqlite3.Connection, incident_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT i.*, s.code AS sequence_code, pr.code AS production_code
          FROM choreo_incidents i
          JOIN choreo_sequences s ON s.id = i.sequence_id
          JOIN productions pr ON pr.id = s.production_id
         WHERE i.id = ?
        """,
        (incident_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"incident #{incident_id} not found", code="incident_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def log_incident(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    occurred_at: str,
    severity: str = "minor",
    description: str,
    performance_id: int | None = None,
) -> dict[str, Any]:
    """Log an incident; a major one suspends an active sequence."""
    _choice(severity, SEVERITIES, "severity")
    with mutate(conn):
        sequence = get_sequence(conn, production_code, code)
        moment = parse_datetime(occurred_at, "occurred_at")
        if performance_id is not None:
            performance = boxoffice.get_performance(conn, performance_id)
            if int(performance["production_id"]) != int(sequence["production_id"]):
                raise ValidationError(
                    "performance belongs to another production", code="wrong_production"
                )
        cursor = conn.execute(
            "INSERT INTO choreo_incidents (sequence_id, performance_id,"
            " occurred_at, severity, description, reported_by)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(sequence["id"]),
                performance_id,
                format_datetime(moment),
                severity,
                clean_text(description, "description", max_length=1000),
                actor,
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        suspended = severity == "major" and sequence["status"] == "active"
        if suspended:
            conn.execute(
                "UPDATE choreo_sequences SET status = 'suspended' WHERE id = ?",
                (int(sequence["id"]),),
            )
        audit.record(
            conn,
            actor,
            "choreo.incident_log",
            "choreo_incident",
            incident_id,
            {"sequence": sequence["code"], "severity": severity, "suspended": suspended},
        )
    return _incident_view(conn, incident_id)


def close_incident(
    conn: sqlite3.Connection, actor: str, incident_id: int, *, resolution: str
) -> dict[str, Any]:
    """Close an incident with a recorded resolution."""
    with mutate(conn):
        incident = _incident_view(conn, incident_id)
        if incident["status"] != "open":
            raise StateError(
                f"incident #{incident_id} is {incident['status']}", code="incident_final"
            )
        conn.execute(
            "UPDATE choreo_incidents SET status = 'closed', resolution = ?,"
            " closed_by = ? WHERE id = ?",
            (clean_text(resolution, "resolution", max_length=1000), actor, incident_id),
        )
        audit.record(conn, actor, "choreo.incident_close", "choreo_incident", incident_id, {})
    return _incident_view(conn, incident_id)


def list_incidents(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Incidents, most recent first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("s.production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("i.status = ?")
        params.append(_choice(status, ("open", "closed"), "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT i.id FROM choreo_incidents i"
        f" JOIN choreo_sequences s ON s.id = i.sequence_id {where}"
        " ORDER BY i.occurred_at DESC, i.id DESC",
        params,
    ).fetchall()
    return [_incident_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ clearance


def clearance_report(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Which sequences may go on at this performance, and why not.

    A sequence is cleared when it is active, every participant's
    consent is current, a high-risk sequence's coordinator is
    certified on the performance date, the latest check inside the
    check window before curtain passed, and no major incident is
    open against it.
    """
    performance = boxoffice.get_performance(conn, performance_id)
    curtain = parse_datetime(str(performance["starts_at"]))
    day = curtain.date()
    detail = []
    for sequence in list_sequences(conn, str(performance["production_code"])):
        if sequence["status"] == "retired":
            continue
        blockers: list[str] = []
        if sequence["status"] != "active":
            blockers.append(f"sequence is {sequence['status']}")
        blockers += [
            b for b in _activation_blockers(conn, sequence, day) if "participant(s)" not in b
        ]
        if len(sequence["participants"]) < MIN_PARTICIPANTS[str(sequence["kind"])]:
            blockers.append("below minimum participants")
        window_start = curtain - timedelta(days=int(sequence["check_window_days"]))
        latest = conn.execute(
            "SELECT * FROM choreo_checks WHERE sequence_id = ?"
            " AND status IN ('passed', 'failed') AND checked_at <= ?"
            " ORDER BY checked_at DESC, id DESC LIMIT 1",
            (int(sequence["id"]), format_datetime(curtain)),
        ).fetchone()
        last_check = row_dict(latest)
        if last_check is None:
            blockers.append("no check recorded before curtain")
        elif parse_datetime(str(last_check["checked_at"])) < window_start:
            blockers.append(
                f"last check {last_check['checked_at']} is outside the"
                f" {sequence['check_window_days']}-day window"
            )
        elif last_check["status"] == "failed":
            blockers.append(f"last check failed at {last_check['checked_at']}")
        open_major = conn.execute(
            "SELECT COUNT(*) AS n FROM choreo_incidents WHERE sequence_id = ?"
            " AND status = 'open' AND severity = 'major'",
            (int(sequence["id"]),),
        ).fetchone()["n"]
        if open_major:
            blockers.append(f"{open_major} open major incident(s)")
        detail.append(
            {
                "sequence_code": sequence["code"],
                "name": sequence["name"],
                "kind": sequence["kind"],
                "risk": sequence["risk"],
                "status": sequence["status"],
                "coordinator_code": sequence["coordinator_code"],
                "participants": [
                    {"person_code": p["person_code"], "consent": p["consent"]}
                    for p in sequence["participants"]
                ],
                "last_check": last_check,
                "cleared": not blockers,
                "blockers": blockers,
            }
        )
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "sequences": detail,
        "cleared": sum(1 for d in detail if d["cleared"]),
        "blocked": sum(1 for d in detail if not d["cleared"]),
        "all_cleared": all(d["cleared"] for d in detail),
    }


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Sequences, consent gaps, checks and incidents for a production."""
    production = productions.get_production(conn, production_code)
    sequences = list_sequences(conn, production_code)
    by_status: dict[str, int] = {}
    consent_gaps = []
    for sequence in sequences:
        by_status[str(sequence["status"])] = by_status.get(str(sequence["status"]), 0) + 1
        for participant in sequence["participants"]:
            if participant["consent"] != "granted":
                consent_gaps.append(
                    {
                        "sequence_code": sequence["code"],
                        "person_code": participant["person_code"],
                        "consent": participant["consent"],
                    }
                )
    checks = list_checks(conn, production_code=production_code)
    incidents = list_incidents(conn, production_code=production_code)
    return {
        "production_code": production["code"],
        "sequences": len(sequences),
        "by_status": by_status,
        "consent_gaps": consent_gaps,
        "checks_passed": sum(1 for c in checks if c["status"] == "passed"),
        "checks_failed": sum(1 for c in checks if c["status"] == "failed"),
        "checks_scheduled": sum(1 for c in checks if c["status"] == "scheduled"),
        "incidents_open": sum(1 for i in incidents if i["status"] == "open"),
        "incidents_major_open": sum(
            1 for i in incidents if i["status"] == "open" and i["severity"] == "major"
        ),
        "sequence_detail": sequences,
    }
