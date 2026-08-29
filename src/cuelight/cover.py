"""Understudy, alternate and swing cover for performance nights.

Casting (see :mod:`cuelight.people`) says who *could* go on; this
module runs the night itself:

* **Cover terms** are negotiated per production: the flat fee an
  understudy, alternate, swing or emergency cover earns for going
  on, how many hours' notice an assignment needs, and a rolling
  seven-day cap on how often one person may cover.
* An **absence** reports a confirmed principal out of one
  performance (illness, injury, personal, emergency, other). One
  live absence per role per performance.
* A **cover assignment** puts a person on: normally someone with
  confirmed understudy/alternate/swing casting for that role, or —
  as an *emergency* cover — any other confirmed cast member of the
  production who is not themselves a principal elsewhere. The cover
  must not be absent that night, must not already cover another
  role, must be available that date, and must hold a signed cast
  contract covering it. Assignments inside the notice window need
  the emergency flag. The fee is snapshotted from the terms.
* Assignments move ``assigned -> confirmed -> performed`` (with
  ``cancelled`` and ``no_show`` exits, both reopening the absence).
  Confirming covers the absence; performing earns the fee, which is
  then paid exactly once.

Reports: the per-performance cover board (who is on, who is out,
which absences are still uncovered), a person's cover history and
money, a production summary (cover rate, reasons, fees), and a
readiness report naming roles whose required understudy cover does
not exist yet.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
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
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)
from cuelight.validation import (
    moment as _moment,
)

ABSENCE_REASONS = ("illness", "injury", "personal", "emergency", "other")
ABSENCE_STATUSES = ("reported", "covered", "uncovered", "cancelled")
COVER_KINDS = ("understudy", "alternate", "swing", "emergency")
ASSIGNMENT_STATUSES = ("assigned", "confirmed", "performed", "cancelled", "no_show")
MAX_CENTS = 100_000_000

ASSIGNMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "assigned": ("confirmed", "cancelled"),
    "confirmed": ("performed", "cancelled", "no_show"),
    "performed": (),
    "cancelled": (),
    "no_show": (),
}

_FEE_FIELD = {
    "understudy": "understudy_fee_cents",
    "alternate": "alternate_fee_cents",
    "swing": "swing_fee_cents",
    "emergency": "emergency_fee_cents",
}


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pf.*, pr.code AS production_code FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


# ---------------------------------------------------------------------- terms


def _terms_view(conn: sqlite3.Connection, production_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT t.*, pr.code AS production_code FROM cover_terms t"
        " JOIN productions pr ON pr.id = t.production_id"
        " WHERE t.production_id = ?",
        (production_id,),
    ).fetchone()
    return row_dict(row)


def get_terms(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Cover terms for a production (must have been set)."""
    production = productions.get_production(conn, production_code)
    terms = _terms_view(conn, int(production["id"]))
    if terms is None:
        raise NotFoundError(f"no cover terms set for {production['code']}", code="no_cover_terms")
    return terms


def set_terms(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    understudy_fee_cents: int = 0,
    alternate_fee_cents: int = 0,
    swing_fee_cents: int = 0,
    emergency_fee_cents: int = 0,
    notice_hours: int = 0,
    max_covers_per_week: int = 0,
) -> dict[str, Any]:
    """Set (or renegotiate) a production's cover terms.

    Fees already snapshotted on assignments never move; only future
    assignments price from the new terms. ``max_covers_per_week`` of
    zero means no cap.
    """
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        for field, value in (
            ("understudy_fee", understudy_fee_cents),
            ("alternate_fee", alternate_fee_cents),
            ("swing_fee", swing_fee_cents),
            ("emergency_fee", emergency_fee_cents),
        ):
            bounded_int(value, field, minimum=0, maximum=MAX_CENTS)
        bounded_int(notice_hours, "notice_hours", minimum=0, maximum=24 * 30)
        bounded_int(max_covers_per_week, "max_covers_per_week", minimum=0, maximum=50)
        conn.execute(
            "INSERT INTO cover_terms (production_id, understudy_fee_cents,"
            " alternate_fee_cents, swing_fee_cents, emergency_fee_cents,"
            " notice_hours, max_covers_per_week)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (production_id) DO UPDATE SET"
            " understudy_fee_cents = excluded.understudy_fee_cents,"
            " alternate_fee_cents = excluded.alternate_fee_cents,"
            " swing_fee_cents = excluded.swing_fee_cents,"
            " emergency_fee_cents = excluded.emergency_fee_cents,"
            " notice_hours = excluded.notice_hours,"
            " max_covers_per_week = excluded.max_covers_per_week",
            (
                int(production["id"]),
                understudy_fee_cents,
                alternate_fee_cents,
                swing_fee_cents,
                emergency_fee_cents,
                notice_hours,
                max_covers_per_week,
            ),
        )
        terms = _terms_view(conn, int(production["id"]))
        terms = require_not_none(terms, "terms")
        audit.record(
            conn,
            actor,
            "cover.terms_set",
            "cover_terms",
            int(terms["id"]),
            {"production": production["code"], "notice_hours": notice_hours},
        )
    return terms


# ------------------------------------------------------------------- absences


def _absence_view(conn: sqlite3.Connection, absence_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, r.code AS role_code, r.name AS role_name,
               p.code AS person_code, p.name AS person_name,
               pf.starts_at AS performance_starts_at,
               pr.code AS production_code,
               (SELECT ca.id FROM cover_assignments ca
                 WHERE ca.absence_id = a.id
                   AND ca.status IN ('assigned', 'confirmed', 'performed'))
                   AS live_assignment_id
          FROM cover_absences a
          JOIN roles r ON r.id = a.role_id
          JOIN people p ON p.id = a.person_id
          JOIN performances pf ON pf.id = a.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE a.id = ?
        """,
        (absence_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"absence #{absence_id} not found", code="absence_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_absence(conn: sqlite3.Connection, absence_id: int) -> dict[str, Any]:
    """Fetch one absence."""
    return _absence_view(conn, absence_id)


def report_absence(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    role_code: str,
    reason: str = "illness",
    reported_at: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Report the confirmed principal of a role out of a performance."""
    _choice(reason, ABSENCE_REASONS, "reason")
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] not in ("scheduled", "on_sale"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_not_open",
            )
        role = productions.get_role(conn, str(performance["production_code"]), role_code)
        principal = conn.execute(
            "SELECT ca.person_id, p.code AS person_code FROM casting ca"
            " JOIN people p ON p.id = ca.person_id"
            " WHERE ca.role_id = ? AND ca.kind = 'principal'"
            " AND ca.status = 'confirmed' ORDER BY ca.id LIMIT 1",
            (int(role["id"]),),
        ).fetchone()
        if principal is None:
            raise StateError(
                f"role {role['code']} has no confirmed principal to be absent",
                code="no_principal",
            )
        moment = _moment(reported_at, "reported_at")
        live = conn.execute(
            "SELECT id FROM cover_absences WHERE performance_id = ?"
            " AND role_id = ? AND status != 'cancelled'",
            (performance_id, int(role["id"])),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"{role['code']} already has a live absence"
                f" (#{live['id']}) for performance #{performance_id}",
                code="absence_exists",
            )
        cursor = conn.execute(
            "INSERT INTO cover_absences (performance_id, role_id, person_id,"
            " reason, reported_by, reported_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                int(role["id"]),
                int(principal["person_id"]),
                reason,
                actor,
                format_datetime(moment),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        absence_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "cover.absence_report",
            "cover_absence",
            absence_id,
            {
                "performance": performance_id,
                "role": role["code"],
                "person": principal["person_code"],
                "reason": reason,
            },
        )
    return _absence_view(conn, absence_id)


def set_absence_status(
    conn: sqlite3.Connection, actor: str, absence_id: int, status: str
) -> dict[str, Any]:
    """Cancel an absence (principal recovered) or declare it uncovered.

    A covered absence cannot be cancelled under its assignment;
    cancel the assignment first, which reopens the absence.
    """
    _choice(status, ("cancelled", "uncovered"), "status")
    with mutate(conn):
        absence = _absence_view(conn, absence_id)
        if absence["status"] == "cancelled":
            raise StateError(f"absence #{absence_id} is cancelled", code="absence_final")
        if absence["status"] == status:
            raise StateError(f"absence #{absence_id} is already {status}", code="no_change")
        if absence["live_assignment_id"] is not None:
            raise StateError(
                "a live cover assignment exists; cancel it first",
                code="absence_covered",
            )
        conn.execute("UPDATE cover_absences SET status = ? WHERE id = ?", (status, absence_id))
        audit.record(
            conn,
            actor,
            "cover.absence_status",
            "cover_absence",
            absence_id,
            {"from": absence["status"], "to": status},
        )
    return _absence_view(conn, absence_id)


def list_absences(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Absences, soonest performance first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("a.performance_id = ?")
        params.append(performance_id)
    if production_code is not None:
        clauses.append("pf.production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("a.status = ?")
        params.append(_choice(status, ABSENCE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT a.id FROM cover_absences a"
        f" JOIN performances pf ON pf.id = a.performance_id {where}"
        " ORDER BY pf.starts_at, a.id",
        params,
    ).fetchall()
    return [_absence_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- assignments


def _assignment_view(conn: sqlite3.Connection, assignment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ca.*, r.code AS role_code, r.name AS role_name,
               p.code AS person_code, p.name AS person_name,
               ap.code AS absent_person_code,
               pf.starts_at AS performance_starts_at,
               pr.code AS production_code, a.reason AS absence_reason,
               a.status AS absence_status
          FROM cover_assignments ca
          JOIN cover_absences a ON a.id = ca.absence_id
          JOIN roles r ON r.id = ca.role_id
          JOIN people p ON p.id = ca.person_id
          JOIN people ap ON ap.id = a.person_id
          JOIN performances pf ON pf.id = ca.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE ca.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"cover assignment #{assignment_id} not found",
            code="assignment_not_found",
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["paid"] = result["paid_on"] is not None
    return result


def get_assignment(conn: sqlite3.Connection, assignment_id: int) -> dict[str, Any]:
    """Fetch one cover assignment."""
    return _assignment_view(conn, assignment_id)


def assign_cover(
    conn: sqlite3.Connection,
    actor: str,
    absence_id: int,
    person_code: str,
    *,
    kind: str | None = None,
    assigned_at: str | None = None,
    emergency: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Put a person on for an absence, snapshotting the cover fee.

    ``kind`` defaults to the person's confirmed cover casting for the
    role; ``emergency`` kind (or the emergency flag for a late call)
    is the escape hatch, never a way around eligibility.
    """
    if kind is not None:
        _choice(kind, COVER_KINDS, "kind")
    with mutate(conn):
        absence = _absence_view(conn, absence_id)
        if absence["status"] not in ("reported", "uncovered"):
            raise StateError(
                f"absence #{absence_id} is {absence['status']}",
                code="absence_not_open",
            )
        performance = _performance(conn, int(absence["performance_id"]))
        if performance["status"] not in ("scheduled", "on_sale"):
            raise StateError(
                f"performance #{performance['id']} is {performance['status']}",
                code="performance_not_open",
            )
        terms = get_terms(conn, str(performance["production_code"]))
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        if int(person["id"]) == int(absence["person_id"]):
            raise ValidationError("the absent principal cannot cover themselves", code="self_cover")
        moment = _moment(assigned_at, "assigned_at")
        curtain = parse_datetime(str(performance["starts_at"]))
        curtain_date = curtain.date()

        casting_rows = rows_list(
            conn.execute(
                "SELECT ca.*, r.code AS role_code, r.is_ensemble FROM casting ca"
                " JOIN roles r ON r.id = ca.role_id"
                " WHERE ca.person_id = ? AND r.production_id = ?"
                " AND ca.status = 'confirmed'",
                (int(person["id"]), int(performance["production_id"])),
            ).fetchall()
        )
        cover_casting = [
            row
            for row in casting_rows
            if int(row["role_id"]) == int(absence["role_id"])
            and row["kind"] in ("understudy", "alternate", "swing")
        ]
        if kind is None:
            if not cover_casting:
                raise StateError(
                    f"{person['code']} has no confirmed cover casting for"
                    f" {absence['role_code']}; pass kind=emergency if they"
                    " are stepping up",
                    code="not_cast_as_cover",
                )
            # Prefer understudy, then alternate, then swing.
            order = {"understudy": 0, "alternate": 1, "swing": 2}
            cover_casting.sort(key=lambda row: order[str(row["kind"])])
            kind = str(cover_casting[0]["kind"])
        casting_id: int | None = None
        if kind == "emergency":
            if not casting_rows:
                raise StateError(
                    f"{person['code']} is not confirmed cast on"
                    f" {performance['production_code']}",
                    code="not_in_company",
                )
        else:
            match = [row for row in cover_casting if row["kind"] == kind]
            if not match:
                raise StateError(
                    f"{person['code']} is not a confirmed {kind} for" f" {absence['role_code']}",
                    code="not_cast_as_cover",
                )
            casting_id = int(match[0]["id"])
        principal_elsewhere = [
            row
            for row in casting_rows
            if row["kind"] == "principal"
            and int(row["role_id"]) != int(absence["role_id"])
            and not row["is_ensemble"]
        ]
        if principal_elsewhere:
            raise StateError(
                f"{person['code']} principals {principal_elsewhere[0]['role_code']}"
                " that night; covering would leave that role empty",
                code="principal_elsewhere",
            )
        notice_deadline = curtain - timedelta(hours=int(terms["notice_hours"]))
        if moment > notice_deadline and not emergency and kind != "emergency":
            raise StateError(
                f"assignment is inside the {terms['notice_hours']}h notice"
                " window; flag it emergency to proceed",
                code="inside_notice_window",
            )
        fee = int(terms[_FEE_FIELD[kind]])
        absent = conn.execute(
            "SELECT id FROM cover_absences WHERE performance_id = ?"
            " AND person_id = ? AND status != 'cancelled'",
            (int(performance["id"]), int(person["id"])),
        ).fetchone()
        if absent is not None:
            raise StateError(
                f"{person['code']} is themselves absent that performance",
                code="cover_absent",
            )
        busy = conn.execute(
            "SELECT id, role_id FROM cover_assignments"
            " WHERE performance_id = ? AND person_id = ?"
            " AND status IN ('assigned', 'confirmed', 'performed')",
            (int(performance["id"]), int(person["id"])),
        ).fetchone()
        if busy is not None:
            raise ConflictError(
                f"{person['code']} already covers another role that"
                f" performance (assignment #{busy['id']})",
                code="already_covering",
            )
        unavailable = conn.execute(
            "SELECT id FROM unavailability WHERE person_id = ?"
            " AND starts_on <= ? AND ends_on >= ?",
            (int(person["id"]), curtain_date.isoformat(), curtain_date.isoformat()),
        ).fetchone()
        if unavailable is not None:
            raise StateError(
                f"{person['code']} is unavailable on {curtain_date.isoformat()}",
                code="person_unavailable",
            )
        contract = conn.execute(
            "SELECT id FROM contracts WHERE person_id = ?"
            " AND production_id = ? AND engagement = 'cast'"
            " AND status IN ('signed', 'active')"
            " AND starts_on <= ? AND ends_on >= ?",
            (
                int(person["id"]),
                int(performance["production_id"]),
                curtain_date.isoformat(),
                curtain_date.isoformat(),
            ),
        ).fetchone()
        if contract is None:
            raise StateError(
                f"{person['code']} has no signed cast contract covering"
                f" {curtain_date.isoformat()}",
                code="no_signed_contract",
            )
        cap = int(terms["max_covers_per_week"])
        if cap:
            week_start = (curtain_date - timedelta(days=6)).isoformat()
            recent = conn.execute(
                "SELECT COUNT(*) AS n FROM cover_assignments ca"
                " JOIN performances pf ON pf.id = ca.performance_id"
                " WHERE ca.person_id = ?"
                " AND ca.status IN ('assigned', 'confirmed', 'performed')"
                " AND date(pf.starts_at) BETWEEN ? AND ?",
                (int(person["id"]), week_start, curtain_date.isoformat()),
            ).fetchone()["n"]
            if int(recent) >= cap:
                raise StateError(
                    f"{person['code']} already covers {recent} time(s) in"
                    f" the seven days to {curtain_date.isoformat()}"
                    f" (cap {cap})",
                    code="cover_cap_reached",
                )
        cursor = conn.execute(
            "INSERT INTO cover_assignments (absence_id, performance_id,"
            " role_id, person_id, casting_id, kind, fee_cents, emergency,"
            " assigned_by, assigned_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                absence_id,
                int(performance["id"]),
                int(absence["role_id"]),
                int(person["id"]),
                casting_id,
                kind,
                fee,
                int(emergency or kind == "emergency"),
                actor,
                format_datetime(moment),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        assignment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "cover.assign",
            "cover_assignment",
            assignment_id,
            {
                "absence": absence_id,
                "role": absence["role_code"],
                "person": person["code"],
                "kind": kind,
                "fee_cents": fee,
                "emergency": bool(emergency or kind == "emergency"),
            },
        )
    return _assignment_view(conn, assignment_id)


def set_assignment_status(
    conn: sqlite3.Connection,
    actor: str,
    assignment_id: int,
    status: str,
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Confirm, perform, cancel or no-show a cover assignment.

    Confirming marks the absence covered; cancelling or a no-show
    reopens it. Performing needs the curtain to have passed (or the
    performance already marked performed).
    """
    _choice(status, ASSIGNMENT_STATUSES, "status")
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        current = str(assignment["status"])
        if status not in ASSIGNMENT_TRANSITIONS[current]:
            raise StateError(
                f"assignment cannot go from {current} to {status}",
                code="bad_transition",
            )
        moment = _moment(now)
        if status == "performed":
            performance = _performance(conn, int(assignment["performance_id"]))
            if performance["status"] == "cancelled":
                raise StateError(
                    "the performance was cancelled; nobody went on",
                    code="performance_cancelled",
                )
            if performance["status"] != "performed" and moment < parse_datetime(
                str(performance["starts_at"])
            ):
                raise StateError("the curtain has not gone up yet", code="not_started")
        if status == "confirmed":
            conn.execute(
                "UPDATE cover_assignments SET status = 'confirmed',"
                " confirmed_at = ? WHERE id = ?",
                (format_datetime(moment), assignment_id),
            )
            conn.execute(
                "UPDATE cover_absences SET status = 'covered' WHERE id = ?",
                (int(assignment["absence_id"]),),
            )
        elif status in ("cancelled", "no_show"):
            conn.execute(
                "UPDATE cover_assignments SET status = ? WHERE id = ?",
                (status, assignment_id),
            )
            conn.execute(
                "UPDATE cover_absences SET status = 'reported'"
                " WHERE id = ? AND status = 'covered'",
                (int(assignment["absence_id"]),),
            )
        else:  # performed
            conn.execute(
                "UPDATE cover_assignments SET status = 'performed'" " WHERE id = ?",
                (assignment_id,),
            )
        audit.record(
            conn,
            actor,
            "cover.assignment_status",
            "cover_assignment",
            assignment_id,
            {"from": current, "to": status, "role": assignment["role_code"]},
        )
    return _assignment_view(conn, assignment_id)


def pay_cover(
    conn: sqlite3.Connection, actor: str, assignment_id: int, *, paid_on: str
) -> dict[str, Any]:
    """Pay the snapshotted fee for a performed cover, exactly once."""
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        if assignment["status"] != "performed":
            raise StateError(
                f"assignment is {assignment['status']}; only a performed" " cover earns the fee",
                code="not_performed",
            )
        if assignment["paid_on"] is not None:
            raise StateError(
                f"assignment #{assignment_id} was already paid on" f" {assignment['paid_on']}",
                code="already_paid",
            )
        day = parse_date(paid_on, "paid_on")
        curtain_date = parse_datetime(str(assignment["performance_starts_at"])).date()
        if day < curtain_date:
            raise ValidationError(
                "paid_on is before the performance", code="paid_before_performance"
            )
        conn.execute(
            "UPDATE cover_assignments SET paid_on = ?, paid_by = ?" " WHERE id = ?",
            (day.isoformat(), actor, assignment_id),
        )
        audit.record(
            conn,
            actor,
            "cover.pay",
            "cover_assignment",
            assignment_id,
            {"person": assignment["person_code"], "fee_cents": assignment["fee_cents"]},
        )
    return _assignment_view(conn, assignment_id)


def list_assignments(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    person_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Cover assignments, soonest performance first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("ca.performance_id = ?")
        params.append(performance_id)
    if person_code is not None:
        clauses.append("ca.person_id = ?")
        params.append(int(people.get_person(conn, person_code)["id"]))
    if status is not None:
        clauses.append("ca.status = ?")
        params.append(_choice(status, ASSIGNMENT_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT ca.id FROM cover_assignments ca"
        f" JOIN performances pf ON pf.id = ca.performance_id {where}"
        " ORDER BY pf.starts_at, ca.id",
        params,
    ).fetchall()
    return [_assignment_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- reports


def cover_board(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Who is on, who is out, and what is still uncovered tonight."""
    performance = _performance(conn, performance_id)
    roles = productions.list_roles(conn, str(performance["production_code"]))
    absences = {
        int(a["role_id"]): a
        for a in list_absences(conn, performance_id=performance_id)
        if a["status"] != "cancelled"
    }
    assignments = {
        int(a["role_id"]): a
        for a in list_assignments(conn, performance_id=performance_id)
        if a["status"] in ("assigned", "confirmed", "performed")
    }
    detail = []
    uncovered = []
    for role in roles:
        principals = rows_list(
            conn.execute(
                "SELECT p.code AS person_code, p.name AS person_name"
                " FROM casting ca JOIN people p ON p.id = ca.person_id"
                " WHERE ca.role_id = ? AND ca.kind = 'principal'"
                " AND ca.status = 'confirmed' ORDER BY p.code",
                (int(role["id"]),),
            ).fetchall()
        )
        absence = absences.get(int(role["id"]))
        assignment = assignments.get(int(role["id"]))
        if absence is not None and assignment is None:
            uncovered.append(str(role["code"]))
        detail.append(
            {
                "role_code": role["code"],
                "role_name": role["name"],
                "is_ensemble": bool(role["is_ensemble"]),
                "understudy_required": bool(role["understudy_required"]),
                "principals": principals,
                "absence": absence,
                "cover": assignment,
                "on_tonight": (
                    assignment["person_code"]
                    if assignment is not None and assignment["status"] in ("confirmed", "performed")
                    else (
                        None
                        if absence is not None
                        else (principals[0]["person_code"] if principals else None)
                    )
                ),
            }
        )
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "status": performance["status"],
        "roles": detail,
        "absences": len(absences),
        "covered": sum(
            1 for a in assignments.values() if a["status"] in ("confirmed", "performed")
        ),
        "uncovered_roles": uncovered,
    }


def person_report(
    conn: sqlite3.Connection,
    person_code: str,
    *,
    since: str | None = None,
    until: str | None = None,
) -> dict[str, Any]:
    """One person's cover history and money in a window."""
    person = people.get_person(conn, person_code)
    start = parse_date(since, "since") if since else None
    end = parse_date(until, "until") if until else None
    if start and end and end < start:
        raise ValidationError("until is before since", code="bad_window")
    assignments = []
    for assignment in list_assignments(conn, person_code=person_code):
        day = parse_datetime(str(assignment["performance_starts_at"])).date()
        if start and day < start:
            continue
        if end and day > end:
            continue
        assignments.append(assignment)
    performed = [a for a in assignments if a["status"] == "performed"]
    by_kind: dict[str, int] = {}
    for assignment in performed:
        by_kind[str(assignment["kind"])] = by_kind.get(str(assignment["kind"]), 0) + 1
    return {
        "person_code": person["code"],
        "person_name": person["name"],
        "since": start.isoformat() if start else None,
        "until": end.isoformat() if end else None,
        "assignments": assignments,
        "performed": len(performed),
        "by_kind": by_kind,
        "earned_cents": sum(int(a["fee_cents"]) for a in performed),
        "paid_cents": sum(int(a["fee_cents"]) for a in performed if a["paid_on"]),
        "unpaid_cents": sum(int(a["fee_cents"]) for a in performed if not a["paid_on"]),
        "no_shows": sum(1 for a in assignments if a["status"] == "no_show"),
    }


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Absences, cover rate, reasons and fees across a production."""
    production = productions.get_production(conn, production_code)
    absences = [
        a
        for a in list_absences(conn, production_code=production_code)
        if a["status"] != "cancelled"
    ]
    rows = conn.execute(
        "SELECT ca.id FROM cover_assignments ca"
        " JOIN performances pf ON pf.id = ca.performance_id"
        " WHERE pf.production_id = ? ORDER BY pf.starts_at, ca.id",
        (int(production["id"]),),
    ).fetchall()
    assignments = [_assignment_view(conn, int(row["id"])) for row in rows]
    performed = [a for a in assignments if a["status"] == "performed"]
    covered = [a for a in absences if a["status"] == "covered"]
    by_reason: dict[str, int] = {}
    for absence in absences:
        by_reason[str(absence["reason"])] = by_reason.get(str(absence["reason"]), 0) + 1
    busiest: dict[str, int] = {}
    for assignment in performed:
        busiest[str(assignment["person_code"])] = busiest.get(str(assignment["person_code"]), 0) + 1
    return {
        "production_code": production["code"],
        "absences": len(absences),
        "covered": len(covered),
        "uncovered": sum(1 for a in absences if a["status"] in ("reported", "uncovered")),
        "cover_rate_bp": (len(covered) * 10_000 // len(absences)) if absences else None,
        "by_reason": by_reason,
        "performed_covers": len(performed),
        "emergency_covers": sum(1 for a in performed if a["emergency"]),
        "fees_earned_cents": sum(int(a["fee_cents"]) for a in performed),
        "fees_paid_cents": sum(int(a["fee_cents"]) for a in performed if a["paid_on"]),
        "fees_unpaid_cents": sum(int(a["fee_cents"]) for a in performed if not a["paid_on"]),
        "busiest_covers": dict(sorted(busiest.items(), key=lambda item: -item[1])),
    }


def readiness_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Which roles could actually be covered tonight, and which could not."""
    production = productions.get_production(conn, production_code)
    detail = []
    gaps = []
    for role in productions.list_roles(conn, production_code):
        rows = rows_list(
            conn.execute(
                "SELECT ca.kind, p.code AS person_code FROM casting ca"
                " JOIN people p ON p.id = ca.person_id"
                " WHERE ca.role_id = ? AND ca.status = 'confirmed'"
                " ORDER BY ca.kind, p.code",
                (int(role["id"]),),
            ).fetchall()
        )
        principals = [r["person_code"] for r in rows if r["kind"] == "principal"]
        covers = [r for r in rows if r["kind"] in ("understudy", "alternate", "swing")]
        gap = None
        if not principals and not role["is_ensemble"]:
            gap = "no_principal"
        elif role["understudy_required"] and not covers:
            gap = "no_cover_cast"
        if gap:
            gaps.append({"role_code": role["code"], "gap": gap})
        detail.append(
            {
                "role_code": role["code"],
                "role_name": role["name"],
                "is_ensemble": bool(role["is_ensemble"]),
                "understudy_required": bool(role["understudy_required"]),
                "principals": principals,
                "covers": covers,
                "gap": gap,
            }
        )
    return {
        "production_code": production["code"],
        "roles": detail,
        "gaps": gaps,
        "ready": not gaps,
    }
