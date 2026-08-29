"""Front of house: staffing shifts, assignments, coverage and payroll.

Every performance needs a house team — ushers, box office, bar,
programmes, cloakroom, an access host and exactly one house manager.
A **shift** states how many people of one role a performance needs,
the window they work and the hourly rate. An **assignment** puts a
person on a shift and walks ``assigned -> confirmed -> completed``
(or ``declined`` / ``no_show``).

The rules that keep a house staffed and a payroll honest:

* A shift window must be sane against the performance it serves:
  house-facing roles (usher, house manager, access host) start no
  later than doors and finish no earlier than curtain; every shift
  overlaps the performance evening and cannot end before doors.
* Nobody is double-booked: an assigned/confirmed assignment may not
  overlap another of the person's live FOH assignments, nor a
  performance call they are expected at, nor a rehearsal call.
* Capacity is real: assigned + confirmed never exceeds the shift's
  needed count, a house-manager shift needs exactly one person, and
  a performance may carry at most one live house-manager shift.
  Shift status (``planned``/``filled``) follows the confirmed count.
* Pay is computed, not typed: actual minutes at the hourly rate,
  rounded half up, with minutes beyond the planned window paid at
  time-and-a-half. Completing an assignment records the minutes.
* Reports answer the house manager's questions: coverage per
  performance (needed vs confirmed per role, shortfalls, a missing
  house manager), payroll per person over a period, and upcoming
  performances that are still understaffed.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, boxoffice, people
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

FOH_ROLES = (
    "usher",
    "box_office",
    "bar",
    "programmes",
    "cloakroom",
    "house_manager",
    "access_host",
)
HOUSE_FACING_ROLES = ("usher", "house_manager", "access_host")
SHIFT_STATUSES = ("planned", "filled", "closed", "cancelled")
ASSIGNMENT_STATUSES = ("assigned", "confirmed", "declined", "completed", "no_show")
LIVE_ASSIGNMENT_STATUSES = ("assigned", "confirmed")
OVERTIME_NUMERATOR = 3  # time-and-a-half beyond the planned window
OVERTIME_DENOMINATOR = 2


def pay_for_minutes(
    hourly_rate_cents: int, planned_minutes: int, worked_minutes: int
) -> dict[str, int]:
    """Pay for worked minutes: straight time, then 1.5x overtime.

    Minutes up to the planned window pay at the hourly rate; minutes
    beyond it pay time-and-a-half. The total rounds half up to whole
    cents.
    """
    straight = min(worked_minutes, planned_minutes)
    overtime = max(0, worked_minutes - planned_minutes)
    # Work in half-cents-per-minute units to keep the 1.5x exact:
    # pay = rate * (straight + 1.5 * overtime) / 60, rounded half up.
    numerator = hourly_rate_cents * (2 * straight + 3 * overtime)
    denominator = 2 * 60
    pay = (numerator + denominator // 2) // denominator
    return {
        "straight_minutes": straight,
        "overtime_minutes": overtime,
        "pay_cents": pay,
    }


# ------------------------------------------------------------------- shifts


def _shift_view(conn: sqlite3.Connection, shift_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, pf.production_id, pf.starts_at AS curtain,
               pf.doors_minutes_before, pr.code AS production_code,
               (SELECT COUNT(*) FROM foh_assignments a
                 WHERE a.shift_id = s.id AND a.status = 'assigned')
                   AS assigned_count,
               (SELECT COUNT(*) FROM foh_assignments a
                 WHERE a.shift_id = s.id AND a.status = 'confirmed')
                   AS confirmed_count,
               (SELECT COUNT(*) FROM foh_assignments a
                 WHERE a.shift_id = s.id AND a.status = 'completed')
                   AS completed_count
          FROM foh_shifts s
          JOIN performances pf ON pf.id = s.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE s.id = ?
        """,
        (shift_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"FOH shift {shift_id} not found", code="shift_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    planned = parse_datetime(str(result["ends_at"])) - parse_datetime(str(result["starts_at"]))
    result["planned_minutes"] = int(planned.total_seconds() // 60)
    result["shortfall"] = max(0, int(result["needed_count"]) - int(result["confirmed_count"]))
    return result


def get_shift(conn: sqlite3.Connection, shift_id: int) -> dict[str, Any]:
    """Fetch one FOH shift with its staffing counts."""
    return _shift_view(conn, shift_id)


def add_shift(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    role: str,
    starts_at: str,
    ends_at: str,
    needed_count: int = 1,
    hourly_rate_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Plan a front-of-house shift for one performance."""
    _choice(role, FOH_ROLES, "role")
    bounded_int(needed_count, "needed_count", minimum=1, maximum=200)
    bounded_int(hourly_rate_cents, "hourly_rate", minimum=0, maximum=1_000_000)
    if role == "house_manager" and needed_count != 1:
        raise ValidationError(
            "a house-manager shift needs exactly one person", code="house_manager_count"
        )
    start = parse_datetime(starts_at, "starts_at")
    end = parse_datetime(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("shift ends_at must follow starts_at", code="bad_time_range")
    with mutate(conn):
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] in ("cancelled", "postponed", "performed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']};"
                " its house staffing is closed",
                code="performance_not_staffable",
            )
        curtain = parse_datetime(str(performance["starts_at"]))
        doors = curtain - timedelta(minutes=int(performance["doors_minutes_before"]))
        show_end = parse_datetime(str(performance["ends_at"]))
        if end <= doors or start >= show_end + timedelta(hours=2):
            raise ValidationError(
                f"shift {starts_at}..{ends_at} does not overlap the performance"
                f" evening (doors {format_datetime(doors)}, curtain"
                f" {performance['starts_at']})",
                code="shift_outside_performance",
            )
        if role in HOUSE_FACING_ROLES and (start > doors or end < curtain):
            raise ValidationError(
                f"a {role} shift must cover doors ({format_datetime(doors)})"
                f" through curtain ({performance['starts_at']})",
                code="shift_misses_doors",
            )
        if role == "house_manager":
            clash = conn.execute(
                "SELECT id FROM foh_shifts WHERE performance_id = ?"
                " AND role = 'house_manager' AND status IN ('planned', 'filled')",
                (performance_id,),
            ).fetchone()
            if clash is not None:
                raise ConflictError(
                    f"performance #{performance_id} already has a house-manager"
                    f" shift (#{clash['id']})",
                    code="house_manager_exists",
                )
        cursor = conn.execute(
            "INSERT INTO foh_shifts (performance_id, role, needed_count,"
            " starts_at, ends_at, hourly_rate_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                role,
                needed_count,
                format_datetime(start),
                format_datetime(end),
                hourly_rate_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        shift_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "foh.shift_add",
            "foh_shift",
            shift_id,
            {"performance": performance_id, "role": role, "needed": needed_count},
        )
    return _shift_view(conn, shift_id)


def list_shifts(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    role: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List FOH shifts, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        clauses.append("s.performance_id = ?")
        params.append(performance_id)
    if role is not None:
        _choice(role, FOH_ROLES, "role")
        clauses.append("s.role = ?")
        params.append(role)
    if status is not None:
        _choice(status, SHIFT_STATUSES, "status")
        clauses.append("s.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT s.id FROM foh_shifts s {where} ORDER BY s.starts_at, s.role, s.id",
        params,
    ).fetchall()
    return [_shift_view(conn, int(row["id"])) for row in rows]


def _refresh_shift_status(conn: sqlite3.Connection, shift_id: int) -> None:
    """planned <-> filled follows the confirmed count; closed/cancelled stick."""
    shift = _shift_view(conn, shift_id)
    if shift["status"] not in ("planned", "filled"):
        return
    new_status = (
        "filled" if int(shift["confirmed_count"]) >= int(shift["needed_count"]) else "planned"
    )
    if new_status != shift["status"]:
        conn.execute("UPDATE foh_shifts SET status = ? WHERE id = ?", (new_status, shift_id))


def cancel_shift(conn: sqlite3.Connection, actor: str, shift_id: int) -> dict[str, Any]:
    """Cancel a shift; live assignments are declined with it."""
    with mutate(conn):
        shift = _shift_view(conn, shift_id)
        if shift["status"] in ("cancelled", "closed"):
            raise StateError(f"shift {shift_id} is {shift['status']}", code="shift_state")
        if int(shift["completed_count"]):
            raise StateError(
                f"shift {shift_id} has completed assignments and cannot be cancelled",
                code="shift_state",
            )
        conn.execute(
            "UPDATE foh_assignments SET status = 'declined'"
            " WHERE shift_id = ? AND status IN ('assigned', 'confirmed')",
            (shift_id,),
        )
        conn.execute("UPDATE foh_shifts SET status = 'cancelled' WHERE id = ?", (shift_id,))
        audit.record(conn, actor, "foh.shift_cancel", "foh_shift", shift_id, {})
    return _shift_view(conn, shift_id)


def close_shift(conn: sqlite3.Connection, actor: str, shift_id: int) -> dict[str, Any]:
    """Close a shift after the performance; live assignments must settle."""
    with mutate(conn):
        shift = _shift_view(conn, shift_id)
        if shift["status"] in ("cancelled", "closed"):
            raise StateError(f"shift {shift_id} is {shift['status']}", code="shift_state")
        if int(shift["assigned_count"]) or int(shift["confirmed_count"]):
            raise StateError(
                f"shift {shift_id} still has unsettled assignments;"
                " complete, decline or no-show them first",
                code="shift_unsettled",
            )
        conn.execute("UPDATE foh_shifts SET status = 'closed' WHERE id = ?", (shift_id,))
        audit.record(conn, actor, "foh.shift_close", "foh_shift", shift_id, {})
    return _shift_view(conn, shift_id)


# -------------------------------------------------------------- assignments


def _assignment_view(conn: sqlite3.Connection, assignment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, p.code AS person_code, p.name AS person_name,
               s.performance_id, s.role, s.starts_at, s.ends_at,
               s.hourly_rate_cents, s.needed_count, pf.starts_at AS curtain,
               pr.code AS production_code
          FROM foh_assignments a
          JOIN people p ON p.id = a.person_id
          JOIN foh_shifts s ON s.id = a.shift_id
          JOIN performances pf ON pf.id = s.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE a.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"FOH assignment {assignment_id} not found", code="assignment_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    planned = parse_datetime(str(result["ends_at"])) - parse_datetime(str(result["starts_at"]))
    result["planned_minutes"] = int(planned.total_seconds() // 60)
    return result


def _check_person_free(
    conn: sqlite3.Connection,
    *,
    person_id: int,
    person_code: str,
    starts_at: str,
    ends_at: str,
    exclude_assignment: int | None = None,
) -> None:
    """Refuse double-booking across FOH shifts, performance and rehearsal calls."""
    query = (
        "SELECT a.id, s.role, s.starts_at, s.ends_at FROM foh_assignments a"
        " JOIN foh_shifts s ON s.id = a.shift_id"
        " WHERE a.person_id = ? AND a.status IN ('assigned', 'confirmed')"
        " AND s.starts_at < ? AND s.ends_at > ?"
    )
    params: list[Any] = [person_id, ends_at, starts_at]
    if exclude_assignment is not None:
        query += " AND a.id != ?"
        params.append(exclude_assignment)
    clash = conn.execute(query + " ORDER BY s.starts_at LIMIT 1", params).fetchone()
    if clash is not None:
        raise ConflictError(
            f"{person_code} already works a {clash['role']} shift"
            f" {clash['starts_at']}..{clash['ends_at']}",
            code="person_double_booked",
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
            code="person_double_booked",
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
            code="person_double_booked",
        )


def assign(
    conn: sqlite3.Connection,
    actor: str,
    *,
    shift_id: int,
    person_code: str,
    note: str = "",
) -> dict[str, Any]:
    """Put a person on a shift (status ``assigned`` until they confirm)."""
    with mutate(conn):
        shift = _shift_view(conn, shift_id)
        if shift["status"] in ("cancelled", "closed"):
            raise StateError(f"shift {shift_id} is {shift['status']}", code="shift_state")
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        existing = conn.execute(
            "SELECT id, status FROM foh_assignments WHERE shift_id = ? AND person_id = ?",
            (shift_id, person["id"]),
        ).fetchone()
        if existing is not None and existing["status"] in LIVE_ASSIGNMENT_STATUSES:
            raise ConflictError(
                f"{person['code']} is already on shift {shift_id}",
                code="assignment_exists",
            )
        live = int(shift["assigned_count"]) + int(shift["confirmed_count"])
        if live >= int(shift["needed_count"]):
            raise ConflictError(
                f"shift {shift_id} is full ({live}/{shift['needed_count']})",
                code="shift_full",
            )
        _check_person_free(
            conn,
            person_id=int(person["id"]),
            person_code=str(person["code"]),
            starts_at=str(shift["starts_at"]),
            ends_at=str(shift["ends_at"]),
        )
        if existing is not None:
            # A declined/no-show row is revived rather than duplicated.
            assignment_id = int(existing["id"])
            conn.execute(
                "UPDATE foh_assignments SET status = 'assigned',"
                " hours_worked_minutes = NULL, pay_cents = 0, note = ? WHERE id = ?",
                (clean_text(note, "note", max_length=300, allow_empty=True), assignment_id),
            )
        else:
            cursor = conn.execute(
                "INSERT INTO foh_assignments (shift_id, person_id, note)" " VALUES (?, ?, ?)",
                (
                    shift_id,
                    person["id"],
                    clean_text(note, "note", max_length=300, allow_empty=True),
                ),
            )
            assignment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "foh.assign",
            "foh_assignment",
            assignment_id,
            {"shift": shift_id, "person": person["code"], "role": shift["role"]},
        )
    return _assignment_view(conn, assignment_id)


def _set_assignment_status(
    conn: sqlite3.Connection,
    actor: str,
    assignment_id: int,
    *,
    allowed_from: tuple[str, ...],
    to_status: str,
    action: str,
) -> dict[str, Any]:
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        if assignment["status"] not in allowed_from:
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']};"
                f" it cannot become {to_status}",
                code="assignment_state",
            )
        if to_status == "confirmed":
            _check_person_free(
                conn,
                person_id=int(assignment["person_id"]),
                person_code=str(assignment["person_code"]),
                starts_at=str(assignment["starts_at"]),
                ends_at=str(assignment["ends_at"]),
                exclude_assignment=assignment_id,
            )
        conn.execute(
            "UPDATE foh_assignments SET status = ? WHERE id = ?",
            (to_status, assignment_id),
        )
        _refresh_shift_status(conn, int(assignment["shift_id"]))
        audit.record(conn, actor, action, "foh_assignment", assignment_id, {})
    return _assignment_view(conn, assignment_id)


def confirm(conn: sqlite3.Connection, actor: str, assignment_id: int) -> dict[str, Any]:
    """Confirm an assignment; re-checks the person is still free."""
    return _set_assignment_status(
        conn,
        actor,
        assignment_id,
        allowed_from=("assigned",),
        to_status="confirmed",
        action="foh.confirm",
    )


def decline(conn: sqlite3.Connection, actor: str, assignment_id: int) -> dict[str, Any]:
    """Decline an assignment, freeing the slot for someone else."""
    return _set_assignment_status(
        conn,
        actor,
        assignment_id,
        allowed_from=LIVE_ASSIGNMENT_STATUSES,
        to_status="declined",
        action="foh.decline",
    )


def no_show(conn: sqlite3.Connection, actor: str, assignment_id: int) -> dict[str, Any]:
    """Mark a confirmed assignment as a no-show (no pay)."""
    return _set_assignment_status(
        conn,
        actor,
        assignment_id,
        allowed_from=("confirmed",),
        to_status="no_show",
        action="foh.no_show",
    )


def complete(
    conn: sqlite3.Connection,
    actor: str,
    assignment_id: int,
    *,
    worked_minutes: int | None = None,
) -> dict[str, Any]:
    """Complete a confirmed assignment and compute its pay.

    Without ``worked_minutes`` the planned window is assumed worked.
    Minutes beyond the planned window earn time-and-a-half.
    """
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        if assignment["status"] != "confirmed":
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']};"
                " only a confirmed assignment completes",
                code="assignment_state",
            )
        planned = int(assignment["planned_minutes"])
        worked = planned if worked_minutes is None else worked_minutes
        bounded_int(worked, "worked_minutes", minimum=0, maximum=24 * 60)
        pay = pay_for_minutes(int(assignment["hourly_rate_cents"]), planned, worked)
        conn.execute(
            "UPDATE foh_assignments SET status = 'completed',"
            " hours_worked_minutes = ?, pay_cents = ? WHERE id = ?",
            (worked, pay["pay_cents"], assignment_id),
        )
        _refresh_shift_status(conn, int(assignment["shift_id"]))
        audit.record(
            conn,
            actor,
            "foh.complete",
            "foh_assignment",
            assignment_id,
            {"worked_minutes": worked, "pay_cents": pay["pay_cents"]},
        )
    result = _assignment_view(conn, assignment_id)
    result.update(pay)
    return result


def list_assignments(
    conn: sqlite3.Connection,
    *,
    shift_id: int | None = None,
    person_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List assignments, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if shift_id is not None:
        _shift_view(conn, shift_id)
        clauses.append("a.shift_id = ?")
        params.append(shift_id)
    if person_code is not None:
        clauses.append("a.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if status is not None:
        _choice(status, ASSIGNMENT_STATUSES, "status")
        clauses.append("a.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT a.id FROM foh_assignments a JOIN foh_shifts s ON s.id = a.shift_id"
        f" {where} ORDER BY s.starts_at, a.id",
        params,
    ).fetchall()
    return [_assignment_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def coverage(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Needed vs confirmed per role for one performance, with shortfalls."""
    performance = boxoffice.get_performance(conn, performance_id)
    shifts = [
        shift
        for shift in list_shifts(conn, performance_id=performance_id)
        if shift["status"] != "cancelled"
    ]
    roles: dict[str, dict[str, Any]] = {}
    for shift in shifts:
        entry = roles.setdefault(
            str(shift["role"]),
            {"role": shift["role"], "needed": 0, "assigned": 0, "confirmed": 0, "shifts": 0},
        )
        entry["needed"] += int(shift["needed_count"])
        entry["assigned"] += int(shift["assigned_count"])
        entry["confirmed"] += int(shift["confirmed_count"])
        entry["shifts"] += 1
    for entry in roles.values():
        entry["shortfall"] = max(0, int(entry["needed"]) - int(entry["confirmed"]))
    house_manager = roles.get("house_manager")
    warnings: list[str] = []
    if house_manager is None:
        warnings.append("no house-manager shift planned")
    elif int(house_manager["confirmed"]) == 0:
        warnings.append("house manager not confirmed")
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "curtain": performance["starts_at"],
        "doors_at": performance["doors_at"],
        "roles": [roles[role] for role in FOH_ROLES if role in roles],
        "needed_total": sum(int(e["needed"]) for e in roles.values()),
        "confirmed_total": sum(int(e["confirmed"]) for e in roles.values()),
        "shortfall_total": sum(int(e["shortfall"]) for e in roles.values()),
        "house_manager_confirmed": bool(house_manager and int(house_manager["confirmed"]) >= 1),
        "warnings": warnings,
        "shifts": shifts,
    }


def payroll(
    conn: sqlite3.Connection,
    *,
    starts_on: str,
    ends_on: str,
    person_code: str | None = None,
) -> dict[str, Any]:
    """Completed-assignment pay per person over a date period.

    The period matches the shift's start date, inclusive at both ends.
    """
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("ends_on is before starts_on", code="bad_date_range")
    clauses = ["a.status = 'completed'", "substr(s.starts_at, 1, 10) BETWEEN ? AND ?"]
    params: list[Any] = [start.isoformat(), end.isoformat()]
    if person_code is not None:
        clauses.append("a.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    rows = conn.execute(
        """
        SELECT p.code AS person_code, p.name AS person_name,
               COUNT(*) AS shifts,
               COALESCE(SUM(a.hours_worked_minutes), 0) AS worked_minutes,
               COALESCE(SUM(a.pay_cents), 0) AS pay_cents
          FROM foh_assignments a
          JOIN foh_shifts s ON s.id = a.shift_id
          JOIN people p ON p.id = a.person_id
         WHERE """
        + " AND ".join(clauses)
        + " GROUP BY p.id ORDER BY p.code",
        params,
    ).fetchall()
    people_rows = rows_list(rows)
    return {
        "starts_on": start.isoformat(),
        "ends_on": end.isoformat(),
        "people": people_rows,
        "shifts_total": sum(int(r["shifts"]) for r in people_rows),
        "worked_minutes_total": sum(int(r["worked_minutes"]) for r in people_rows),
        "pay_total_cents": sum(int(r["pay_cents"]) for r in people_rows),
    }


def understaffed(conn: sqlite3.Connection, *, as_of: str) -> list[dict[str, Any]]:
    """Upcoming performances whose confirmed FOH cover is short.

    A performance counts when it starts at or after ``as_of``, is not
    cancelled/postponed/performed, and either has shifts with a
    confirmed shortfall or has no house-manager cover at all.
    """
    moment = parse_datetime(as_of, "as_of")
    rows = conn.execute(
        "SELECT id FROM performances WHERE starts_at >= ?"
        " AND status IN ('scheduled', 'on_sale') ORDER BY starts_at, id",
        (format_datetime(moment),),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        report = coverage(conn, int(row["id"]))
        if int(report["shortfall_total"]) or not report["house_manager_confirmed"]:
            result.append(
                {
                    "performance_id": report["performance_id"],
                    "production_code": report["production_code"],
                    "curtain": report["curtain"],
                    "needed_total": report["needed_total"],
                    "confirmed_total": report["confirmed_total"],
                    "shortfall_total": report["shortfall_total"],
                    "house_manager_confirmed": report["house_manager_confirmed"],
                    "warnings": report["warnings"],
                }
            )
    return result


__all__ = [
    "ASSIGNMENT_STATUSES",
    "FOH_ROLES",
    "HOUSE_FACING_ROLES",
    "SHIFT_STATUSES",
    "add_shift",
    "assign",
    "cancel_shift",
    "close_shift",
    "complete",
    "confirm",
    "coverage",
    "decline",
    "get_shift",
    "list_assignments",
    "list_shifts",
    "no_show",
    "pay_for_minutes",
    "payroll",
    "understaffed",
]
