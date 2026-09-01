"""Stage management: show reports, incidents and performance calls.

The show report is the stage manager's record of a night that actually
happened, so it can only be opened for a *performed* performance. It
captures the running clock (house open, curtain up, interval, curtain
down), the house count and what went wrong. The rules that keep it
honest:

* Timings must run in order and an interval is recorded as a pair or
  not at all; the actual runtime (curtain to curtain less the
  interval) and its variance against the advertised runtime plus
  intervals are computed, never typed in.
* The audience count cannot exceed the performance's capacity
  snapshot, and latecomers/walkouts are subsets of that audience.
* A report is a draft until filed. Filing needs both curtain times
  and is refused while a *critical* incident is still open; once
  filed the report is locked — the only later change allowed is
  resolving an incident's follow-up.
* Incidents hang off the report with category and severity; a
  critical incident always requires follow-up, and resolution cannot
  predate the incident.

Performance calls are the call sheet for one night. Generation pulls
confirmed casting (as ``cast``) plus signed/active contracts covering
the performance date (cast/crew/creative/musician/front-of-house
engagements mapped to call kinds), de-duplicated per person and kind,
with per-kind call offsets before curtain that can be overridden.
Sign-in more than fifteen minutes after the call is recorded as
``late`` with the minutes kept; absence can only be marked once
curtain time has passed; sign-out must follow sign-in. Attendance
summaries and a per-person reliability report (late rate, absence
rate) fall out of the same rows.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any

from cuelight import audit, boxoffice, people, productions
from cuelight.db import mutate, row_dict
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
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)
from cuelight.validation import (
    moment as _moment,
)

REPORT_STATUSES = ("draft", "filed")
INCIDENT_CATEGORIES = ("technical", "medical", "audience", "safety", "performance", "other")
INCIDENT_SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("open", "resolved")
CALL_KINDS = ("cast", "crew", "foh", "musician")
CALL_STATUSES = ("expected", "signed_in", "late", "absent", "excused")
DEFAULT_CALL_OFFSETS = {"cast": 90, "crew": 120, "foh": 60, "musician": 75}
LATE_GRACE_MINUTES = 15
EARLY_SIGN_IN_MINUTES = 360
_ENGAGEMENT_TO_KIND = {
    "cast": "cast",
    "crew": "crew",
    "creative": "crew",
    "musician": "musician",
    "front_of_house": "foh",
}


def _minutes_between(start: str | None, end: str | None) -> int | None:
    if start is None or end is None:
        return None
    delta = parse_datetime(end) - parse_datetime(start)
    return int(delta.total_seconds() // 60)


# ------------------------------------------------------------------ reports


def _validate_timings(values: dict[str, str | None]) -> dict[str, str | None]:
    """Parse the five clock fields and enforce their running order."""
    parsed: dict[str, datetime | None] = {}
    for field in (
        "house_open_at",
        "curtain_up_at",
        "interval_start_at",
        "interval_end_at",
        "curtain_down_at",
    ):
        raw = values.get(field)
        parsed[field] = parse_datetime(raw, field) if raw else None
    if (parsed["interval_start_at"] is None) != (parsed["interval_end_at"] is None):
        raise ValidationError(
            "an interval needs both a start and an end", code="interval_incomplete"
        )
    order = [
        "house_open_at",
        "curtain_up_at",
        "interval_start_at",
        "interval_end_at",
        "curtain_down_at",
    ]
    present = [(field, parsed[field]) for field in order if parsed[field] is not None]
    for (earlier_field, earlier), (later_field, later) in pairwise(present):
        earlier = require_not_none(earlier, "earlier")
        later = require_not_none(later, "later")
        if later < earlier:
            raise ValidationError(
                f"{later_field} must not precede {earlier_field}", code="bad_timing_order"
            )
    return {
        field: (format_datetime(moment) if moment is not None else None)
        for field, moment in parsed.items()
    }


def _validate_house(
    performance: dict[str, Any], audience_count: int, latecomers: int, walkouts: int
) -> None:
    bounded_int(audience_count, "audience_count", minimum=0, maximum=1_000_000)
    bounded_int(latecomers, "latecomers", minimum=0, maximum=1_000_000)
    bounded_int(walkouts, "walkouts", minimum=0, maximum=1_000_000)
    capacity = int(performance["capacity"])
    if capacity and audience_count > capacity:
        raise ConflictError(
            f"audience {audience_count} exceeds the house capacity {capacity}",
            code="audience_over_capacity",
        )
    if latecomers > audience_count or walkouts > audience_count:
        raise ValidationError(
            "latecomers and walkouts are subsets of the audience",
            code="house_count_inconsistent",
        )


def _report_view(conn: sqlite3.Connection, report_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, pf.production_id, pf.starts_at AS scheduled_curtain,
               pf.capacity, pr.code AS production_code, pr.title AS production_title,
               pr.runtime_minutes, pr.intervals,
               p.code AS filed_by_code, p.name AS filed_by_name,
               (SELECT COUNT(*) FROM show_incidents i WHERE i.report_id = r.id)
                   AS incident_count,
               (SELECT COUNT(*) FROM show_incidents i
                 WHERE i.report_id = r.id AND i.status = 'open')
                   AS open_incident_count,
               (SELECT COUNT(*) FROM show_incidents i
                 WHERE i.report_id = r.id AND i.status = 'open'
                   AND i.severity = 'critical') AS open_critical_count
          FROM show_reports r
          JOIN performances pf ON pf.id = r.performance_id
          JOIN productions pr ON pr.id = pf.production_id
          LEFT JOIN people p ON p.id = r.filed_by_person_id
         WHERE r.id = ?
        """,
        (report_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"show report {report_id} not found", code="report_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    interval = _minutes_between(result["interval_start_at"], result["interval_end_at"])
    gross = _minutes_between(result["curtain_up_at"], result["curtain_down_at"])
    result["interval_minutes"] = interval
    result["gross_minutes"] = gross
    result["actual_runtime_minutes"] = gross - (interval or 0) if gross is not None else None
    result["house_open_to_curtain_minutes"] = _minutes_between(
        result["house_open_at"], result["curtain_up_at"]
    )
    result["curtain_delay_minutes"] = _minutes_between(
        result["scheduled_curtain"], result["curtain_up_at"]
    )
    expected = boxoffice.performance_minutes(result)
    result["expected_minutes"] = expected
    result["variance_minutes"] = gross - expected if gross is not None else None
    capacity = int(result["capacity"])
    result["occupancy_bp"] = int(result["audience_count"]) * 10_000 // capacity if capacity else 0
    return result


def get_report(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Fetch the show report for one performance."""
    boxoffice.get_performance(conn, performance_id)
    row = conn.execute(
        "SELECT id FROM show_reports WHERE performance_id = ?", (performance_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} has no show report", code="report_not_found"
        )
    return _report_view(conn, int(row["id"]))


def add_report(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    filed_by_code: str | None = None,
    house_open_at: str | None = None,
    curtain_up_at: str | None = None,
    interval_start_at: str | None = None,
    interval_end_at: str | None = None,
    curtain_down_at: str | None = None,
    audience_count: int = 0,
    latecomers: int = 0,
    walkouts: int = 0,
    summary: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Open a draft show report for a performed performance."""
    with mutate(conn):
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] != "performed":
            raise StateError(
                f"performance #{performance_id} is {performance['status']};"
                " a show report records a night that was performed",
                code="performance_not_performed",
            )
        timings = _validate_timings(
            {
                "house_open_at": house_open_at,
                "curtain_up_at": curtain_up_at,
                "interval_start_at": interval_start_at,
                "interval_end_at": interval_end_at,
                "curtain_down_at": curtain_down_at,
            }
        )
        _validate_house(performance, audience_count, latecomers, walkouts)
        filed_by_id: int | None = None
        if filed_by_code is not None:
            filed_by_id = int(people.get_person(conn, filed_by_code)["id"])
        if conn.execute(
            "SELECT id FROM show_reports WHERE performance_id = ?", (performance_id,)
        ).fetchone():
            raise ConflictError(
                f"performance #{performance_id} already has a show report",
                code="report_exists",
            )
        cursor = conn.execute(
            "INSERT INTO show_reports (performance_id, filed_by_person_id,"
            " house_open_at, curtain_up_at, interval_start_at, interval_end_at,"
            " curtain_down_at, audience_count, latecomers, walkouts, summary, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                filed_by_id,
                timings["house_open_at"],
                timings["curtain_up_at"],
                timings["interval_start_at"],
                timings["interval_end_at"],
                timings["curtain_down_at"],
                audience_count,
                latecomers,
                walkouts,
                clean_text(summary, "summary", max_length=1000, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        report_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "show.report_add",
            "show_report",
            report_id,
            {"performance": performance_id, "audience": audience_count},
        )
    return _report_view(conn, report_id)


def update_report(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    house_open_at: str | None = None,
    curtain_up_at: str | None = None,
    interval_start_at: str | None = None,
    interval_end_at: str | None = None,
    curtain_down_at: str | None = None,
    audience_count: int | None = None,
    latecomers: int | None = None,
    walkouts: int | None = None,
    summary: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Amend a draft report; a filed report is locked."""
    with mutate(conn):
        report = get_report(conn, performance_id)
        if report["status"] == "filed":
            raise StateError(
                f"show report for performance #{performance_id} is filed and locked",
                code="report_locked",
            )
        performance = boxoffice.get_performance(conn, performance_id)
        merged: dict[str, str | None] = {
            "house_open_at": house_open_at or report["house_open_at"],
            "curtain_up_at": curtain_up_at or report["curtain_up_at"],
            "interval_start_at": interval_start_at or report["interval_start_at"],
            "interval_end_at": interval_end_at or report["interval_end_at"],
            "curtain_down_at": curtain_down_at or report["curtain_down_at"],
        }
        timings = _validate_timings(merged)
        audience = int(report["audience_count"]) if audience_count is None else audience_count
        late = int(report["latecomers"]) if latecomers is None else latecomers
        walked = int(report["walkouts"]) if walkouts is None else walkouts
        _validate_house(performance, audience, late, walked)
        new_summary = (
            str(report["summary"])
            if summary is None
            else clean_text(summary, "summary", max_length=1000, allow_empty=True)
        )
        new_notes = (
            str(report["notes"])
            if notes is None
            else clean_text(notes, "notes", max_length=1000, allow_empty=True)
        )
        conn.execute(
            "UPDATE show_reports SET house_open_at = ?, curtain_up_at = ?,"
            " interval_start_at = ?, interval_end_at = ?, curtain_down_at = ?,"
            " audience_count = ?, latecomers = ?, walkouts = ?, summary = ?,"
            " notes = ? WHERE id = ?",
            (
                timings["house_open_at"],
                timings["curtain_up_at"],
                timings["interval_start_at"],
                timings["interval_end_at"],
                timings["curtain_down_at"],
                audience,
                late,
                walked,
                new_summary,
                new_notes,
                report["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "show.report_update",
            "show_report",
            int(report["id"]),
            {"performance": performance_id},
        )
    return _report_view(conn, int(report["id"]))


def file_report(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    filed_at: str | None = None,
) -> dict[str, Any]:
    """File (lock) a draft report once the night is fully recorded.

    Both curtain times must be present and no critical incident may
    still be open — a serious unresolved problem keeps the report in
    draft until its follow-up is resolved.
    """
    with mutate(conn):
        report = get_report(conn, performance_id)
        if report["status"] == "filed":
            raise StateError(
                f"show report for performance #{performance_id} is already filed",
                code="report_locked",
            )
        if not report["curtain_up_at"] or not report["curtain_down_at"]:
            raise StateError(
                "filing needs both curtain-up and curtain-down times",
                code="report_incomplete",
            )
        if int(report["open_critical_count"]):
            raise StateError(
                f"{report['open_critical_count']} critical incident(s) still open;"
                " resolve the follow-up before filing",
                code="open_critical_incident",
            )
        moment = _moment(filed_at, "filed_at")
        conn.execute(
            "UPDATE show_reports SET status = 'filed', filed_at = ? WHERE id = ?",
            (format_datetime(moment), report["id"]),
        )
        audit.record(
            conn,
            actor,
            "show.report_file",
            "show_report",
            int(report["id"]),
            {"performance": performance_id, "filed_at": format_datetime(moment)},
        )
    return _report_view(conn, int(report["id"]))


def list_reports(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List show reports, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        production = productions.get_production(conn, production_code)
        clauses.append("pf.production_id = ?")
        params.append(production["id"])
    if status is not None:
        _choice(status, REPORT_STATUSES, "status")
        clauses.append("r.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT r.id FROM show_reports r JOIN performances pf"
        f" ON pf.id = r.performance_id {where} ORDER BY pf.starts_at, r.id",
        params,
    ).fetchall()
    return [_report_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- incidents


def _incident_view(conn: sqlite3.Connection, incident_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT i.*, r.performance_id, pr.code AS production_code
          FROM show_incidents i
          JOIN show_reports r ON r.id = i.report_id
          JOIN performances pf ON pf.id = r.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE i.id = ?
        """,
        (incident_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"incident {incident_id} not found", code="incident_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["follow_up_required"] = bool(result["follow_up_required"])
    result["resolution_minutes"] = _minutes_between(result["occurred_at"], result["resolved_at"])
    return result


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    occurred_at: str,
    category: str,
    severity: str,
    description: str,
    action_taken: str = "",
    follow_up_required: bool = False,
) -> dict[str, Any]:
    """Log an incident against a draft show report.

    A critical incident always requires follow-up, whatever the caller
    asked for. Incidents cannot be added once the report is filed.
    """
    _choice(category, INCIDENT_CATEGORIES, "category")
    _choice(severity, INCIDENT_SEVERITIES, "severity")
    occurred = parse_datetime(occurred_at, "occurred_at")
    with mutate(conn):
        report = get_report(conn, performance_id)
        if report["status"] == "filed":
            raise StateError(
                "the show report is filed; incidents can no longer be added",
                code="report_locked",
            )
        follow_up = follow_up_required or severity == "critical"
        cursor = conn.execute(
            "INSERT INTO show_incidents (report_id, occurred_at, category,"
            " severity, description, action_taken, follow_up_required)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                report["id"],
                format_datetime(occurred),
                category,
                severity,
                clean_text(description, "description", max_length=1000),
                clean_text(action_taken, "action_taken", max_length=1000, allow_empty=True),
                1 if follow_up else 0,
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "show.incident_add",
            "show_incident",
            incident_id,
            {"performance": performance_id, "category": category, "severity": severity},
        )
    return _incident_view(conn, incident_id)


def resolve_incident(
    conn: sqlite3.Connection,
    actor: str,
    incident_id: int,
    *,
    resolved_at: str,
    action_taken: str | None = None,
) -> dict[str, Any]:
    """Resolve an open incident; allowed even after the report is filed."""
    resolved = parse_datetime(resolved_at, "resolved_at")
    with mutate(conn):
        incident = _incident_view(conn, incident_id)
        if incident["status"] == "resolved":
            raise StateError(f"incident {incident_id} is already resolved", code="incident_state")
        if resolved < parse_datetime(str(incident["occurred_at"])):
            raise ValidationError(
                "resolved_at must not precede occurred_at", code="bad_timing_order"
            )
        new_action = (
            str(incident["action_taken"])
            if action_taken is None
            else clean_text(action_taken, "action_taken", max_length=1000, allow_empty=True)
        )
        conn.execute(
            "UPDATE show_incidents SET status = 'resolved', resolved_at = ?,"
            " action_taken = ? WHERE id = ?",
            (format_datetime(resolved), new_action, incident_id),
        )
        audit.record(
            conn,
            actor,
            "show.incident_resolve",
            "show_incident",
            incident_id,
            {"resolved_at": format_datetime(resolved)},
        )
    return _incident_view(conn, incident_id)


def list_incidents(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    """List incidents, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        clauses.append("r.performance_id = ?")
        params.append(performance_id)
    if status is not None:
        _choice(status, INCIDENT_STATUSES, "status")
        clauses.append("i.status = ?")
        params.append(status)
    if severity is not None:
        _choice(severity, INCIDENT_SEVERITIES, "severity")
        clauses.append("i.severity = ?")
        params.append(severity)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT i.id FROM show_incidents i JOIN show_reports r ON r.id = i.report_id"
        f" {where} ORDER BY i.occurred_at, i.id",
        params,
    ).fetchall()
    return [_incident_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- calls


def _call_view(conn: sqlite3.Connection, call_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, p.code AS person_code, p.name AS person_name,
               pf.starts_at AS curtain, pr.code AS production_code
          FROM performance_calls c
          JOIN people p ON p.id = c.person_id
          JOIN performances pf ON pf.id = c.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE c.id = ?
        """,
        (call_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"performance call {call_id} not found", code="call_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    late = _minutes_between(result["call_at"], result["sign_in_at"])
    result["late_minutes"] = max(0, late) if late is not None else None
    result["worked_minutes"] = _minutes_between(result["sign_in_at"], result["sign_out_at"])
    return result


def _check_callable(performance: dict[str, Any]) -> None:
    if performance["status"] in ("cancelled", "postponed", "performed"):
        raise StateError(
            f"performance #{performance['id']} is {performance['status']};"
            " its call sheet is closed",
            code="performance_not_callable",
        )


def generate_calls(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    offsets: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build the call sheet from confirmed casting and live contracts.

    Casting contributes ``cast`` calls; signed/active contracts whose
    span covers the performance date contribute their engagement's
    kind. Existing calls are left untouched, so generation is safe to
    re-run after late casting or contract changes.
    """
    with mutate(conn):
        performance = boxoffice.get_performance(conn, performance_id)
        _check_callable(performance)
        merged = dict(DEFAULT_CALL_OFFSETS)
        for kind, offset in (offsets or {}).items():
            _choice(kind, CALL_KINDS, "call kind")
            bounded_int(offset, f"{kind} offset", minimum=0, maximum=24 * 60)
            merged[kind] = offset
        curtain = parse_datetime(str(performance["starts_at"]))
        curtain_date = curtain.date().isoformat()
        wanted: set[tuple[int, str]] = set()
        cast_rows = conn.execute(
            "SELECT ca.person_id FROM casting ca JOIN roles r ON r.id = ca.role_id"
            " WHERE r.production_id = ? AND ca.status = 'confirmed'",
            (performance["production_id"],),
        ).fetchall()
        for row in cast_rows:
            wanted.add((int(row["person_id"]), "cast"))
        contract_rows = conn.execute(
            "SELECT person_id, engagement FROM contracts"
            " WHERE production_id = ? AND status IN ('signed', 'active')"
            " AND starts_on <= ? AND ends_on >= ?",
            (performance["production_id"], curtain_date, curtain_date),
        ).fetchall()
        for row in contract_rows:
            wanted.add((int(row["person_id"]), _ENGAGEMENT_TO_KIND[str(row["engagement"])]))
        created = 0
        existing = 0
        for person_id, kind in sorted(wanted):
            call_at = curtain - timedelta(minutes=merged[kind])
            cursor = conn.execute(
                "INSERT OR IGNORE INTO performance_calls"
                " (performance_id, person_id, call_kind, call_at) VALUES (?, ?, ?, ?)",
                (performance_id, person_id, kind, format_datetime(call_at)),
            )
            if cursor.rowcount:
                created += 1
            else:
                existing += 1
        audit.record(
            conn,
            actor,
            "show.call_generate",
            "performance",
            performance_id,
            {"created": created, "existing": existing},
        )
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "curtain": performance["starts_at"],
        "created": created,
        "existing": existing,
        "calls": list_calls(conn, performance_id),
    }


def add_call(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    person_code: str,
    call_kind: str,
    offset_minutes: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Add one person to a call sheet by hand (e.g. a dep or a guest)."""
    _choice(call_kind, CALL_KINDS, "call_kind")
    with mutate(conn):
        performance = boxoffice.get_performance(conn, performance_id)
        _check_callable(performance)
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        offset = DEFAULT_CALL_OFFSETS[call_kind] if offset_minutes is None else offset_minutes
        bounded_int(offset, "offset_minutes", minimum=0, maximum=24 * 60)
        call_at = parse_datetime(str(performance["starts_at"])) - timedelta(minutes=offset)
        clash = conn.execute(
            "SELECT id FROM performance_calls WHERE performance_id = ?"
            " AND person_id = ? AND call_kind = ?",
            (performance_id, person["id"], call_kind),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already has a {call_kind} call for"
                f" performance #{performance_id}",
                code="call_exists",
            )
        cursor = conn.execute(
            "INSERT INTO performance_calls (performance_id, person_id, call_kind,"
            " call_at, note) VALUES (?, ?, ?, ?, ?)",
            (
                performance_id,
                person["id"],
                call_kind,
                format_datetime(call_at),
                clean_text(note, "note", max_length=300, allow_empty=True),
            ),
        )
        call_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "show.call_add",
            "performance_call",
            call_id,
            {"performance": performance_id, "person": person["code"], "kind": call_kind},
        )
    return _call_view(conn, call_id)


def list_calls(conn: sqlite3.Connection, performance_id: int) -> list[dict[str, Any]]:
    """The call sheet for one performance, earliest call first."""
    boxoffice.get_performance(conn, performance_id)
    rows = conn.execute(
        "SELECT id FROM performance_calls WHERE performance_id = ?"
        " ORDER BY call_at, call_kind, id",
        (performance_id,),
    ).fetchall()
    return [_call_view(conn, int(row["id"])) for row in rows]


def sign_in(conn: sqlite3.Connection, actor: str, call_id: int, *, at: str) -> dict[str, Any]:
    """Sign a called person in; >15 minutes after the call is ``late``."""
    moment = parse_datetime(at, "at")
    with mutate(conn):
        call = _call_view(conn, call_id)
        if call["status"] != "expected":
            raise StateError(
                f"call {call_id} is {call['status']}; only an expected call signs in",
                code="call_state",
            )
        call_at = parse_datetime(str(call["call_at"]))
        if moment < call_at - timedelta(minutes=EARLY_SIGN_IN_MINUTES):
            raise StateError(
                f"sign-in at {at} is more than {EARLY_SIGN_IN_MINUTES} minutes"
                f" before the {call['call_at']} call",
                code="signin_too_early",
            )
        late_minutes = int((moment - call_at).total_seconds() // 60)
        status = "late" if late_minutes > LATE_GRACE_MINUTES else "signed_in"
        conn.execute(
            "UPDATE performance_calls SET status = ?, sign_in_at = ? WHERE id = ?",
            (status, format_datetime(moment), call_id),
        )
        audit.record(
            conn,
            actor,
            "show.call_signin",
            "performance_call",
            call_id,
            {"status": status, "late_minutes": max(0, late_minutes)},
        )
    return _call_view(conn, call_id)


def sign_out(conn: sqlite3.Connection, actor: str, call_id: int, *, at: str) -> dict[str, Any]:
    """Sign a person out after the show; the attendance outcome stands."""
    moment = parse_datetime(at, "at")
    with mutate(conn):
        call = _call_view(conn, call_id)
        if call["status"] not in ("signed_in", "late"):
            raise StateError(
                f"call {call_id} is {call['status']}; only a signed-in call signs out",
                code="call_state",
            )
        if call["sign_out_at"]:
            raise StateError(f"call {call_id} already signed out", code="call_state")
        if moment <= parse_datetime(str(call["sign_in_at"])):
            raise ValidationError("sign-out must follow sign-in", code="bad_timing_order")
        conn.execute(
            "UPDATE performance_calls SET sign_out_at = ? WHERE id = ?",
            (format_datetime(moment), call_id),
        )
        audit.record(
            conn,
            actor,
            "show.call_signout",
            "performance_call",
            call_id,
            {"sign_out_at": format_datetime(moment)},
        )
    return _call_view(conn, call_id)


def mark_absent(conn: sqlite3.Connection, actor: str, call_id: int, *, now: str) -> dict[str, Any]:
    """Mark an expected call absent; only once curtain time has passed."""
    moment = parse_datetime(now, "now")
    with mutate(conn):
        call = _call_view(conn, call_id)
        if call["status"] != "expected":
            raise StateError(
                f"call {call_id} is {call['status']}; only an expected call can be absent",
                code="call_state",
            )
        if moment < parse_datetime(str(call["curtain"])):
            raise StateError(
                f"curtain is {call['curtain']}; absence is marked after curtain",
                code="absent_too_early",
            )
        conn.execute("UPDATE performance_calls SET status = 'absent' WHERE id = ?", (call_id,))
        audit.record(conn, actor, "show.call_absent", "performance_call", call_id, {})
    return _call_view(conn, call_id)


def excuse_call(conn: sqlite3.Connection, actor: str, call_id: int) -> dict[str, Any]:
    """Excuse an expected call in advance (illness, agreed dep, ...)."""
    with mutate(conn):
        call = _call_view(conn, call_id)
        if call["status"] != "expected":
            raise StateError(
                f"call {call_id} is {call['status']}; only an expected call can be excused",
                code="call_state",
            )
        conn.execute("UPDATE performance_calls SET status = 'excused' WHERE id = ?", (call_id,))
        audit.record(conn, actor, "show.call_excuse", "performance_call", call_id, {})
    return _call_view(conn, call_id)


def call_summary(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Attendance roll-up for one performance's call sheet."""
    performance = boxoffice.get_performance(conn, performance_id)
    calls = list_calls(conn, performance_id)
    counts = {status: 0 for status in CALL_STATUSES}
    by_kind: dict[str, dict[str, int]] = {}
    late_minutes_total = 0
    for call in calls:
        status = str(call["status"])
        counts[status] += 1
        kind_counts = by_kind.setdefault(
            str(call["call_kind"]), {name: 0 for name in CALL_STATUSES}
        )
        kind_counts[status] += 1
        if status == "late":
            late_minutes_total += int(call["late_minutes"] or 0)
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "curtain": performance["starts_at"],
        "total_calls": len(calls),
        "expected": counts["expected"],
        "present": counts["signed_in"] + counts["late"],
        "signed_in": counts["signed_in"],
        "late": counts["late"],
        "absent": counts["absent"],
        "excused": counts["excused"],
        "late_minutes_total": late_minutes_total,
        "by_kind": by_kind,
        "calls": calls,
    }


def person_reliability(conn: sqlite3.Connection, person_code: str) -> dict[str, Any]:
    """One person's call history: late rate, absence rate, late minutes."""
    person = people.get_person(conn, person_code)
    rows = conn.execute(
        "SELECT c.id FROM performance_calls c JOIN performances pf"
        " ON pf.id = c.performance_id WHERE c.person_id = ?"
        " ORDER BY pf.starts_at, c.id",
        (person["id"],),
    ).fetchall()
    calls = [_call_view(conn, int(row["id"])) for row in rows]
    counts = {status: 0 for status in CALL_STATUSES}
    late_minutes = [int(c["late_minutes"] or 0) for c in calls if c["status"] == "late"]
    for call in calls:
        counts[str(call["status"])] += 1
    present = counts["signed_in"] + counts["late"]
    decided = present + counts["absent"]
    return {
        "person_code": person["code"],
        "person_name": person["name"],
        "total_calls": len(calls),
        "present": present,
        "signed_in": counts["signed_in"],
        "late": counts["late"],
        "absent": counts["absent"],
        "excused": counts["excused"],
        "pending": counts["expected"],
        "late_rate_bp": counts["late"] * 10_000 // present if present else 0,
        "absence_rate_bp": counts["absent"] * 10_000 // decided if decided else 0,
        "late_minutes_total": sum(late_minutes),
        "average_late_minutes": sum(late_minutes) // len(late_minutes) if late_minutes else 0,
        "calls": calls,
    }


__all__ = [
    "CALL_KINDS",
    "CALL_STATUSES",
    "DEFAULT_CALL_OFFSETS",
    "INCIDENT_CATEGORIES",
    "INCIDENT_SEVERITIES",
    "INCIDENT_STATUSES",
    "REPORT_STATUSES",
    "add_call",
    "add_incident",
    "add_report",
    "call_summary",
    "excuse_call",
    "file_report",
    "generate_calls",
    "get_report",
    "list_calls",
    "list_incidents",
    "list_reports",
    "mark_absent",
    "person_reliability",
    "resolve_incident",
    "sign_in",
    "sign_out",
    "update_report",
]
