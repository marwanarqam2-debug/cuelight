"""Volunteers reports: read-only aggregations split out of ``volunteers.py``.

These builders only aggregate the views ``volunteers`` already exposes
and mutate nothing. They are re-exported from ``volunteers`` so the
public API is unchanged. ``volunteers`` is imported inside each builder
rather than at module level: ``volunteers`` imports this module to
re-export the builders, so a top-level import here would be
circular. By call time both modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from cuelight import venues
from cuelight.errors import ValidationError
from cuelight.validation import (
    bounded_int,
    parse_date,
)

if TYPE_CHECKING:
    pass


def coverage_report(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    venue_code: str | None = None,
) -> list[dict[str, Any]]:
    """Roster coverage per opportunity role, shortfalls first."""

    clauses = ["o.status IN ('open', 'closed', 'completed')"]
    params: list[Any] = []
    if performance_id is not None:
        clauses.append("o.performance_id = ?")
        params.append(performance_id)
    if venue_code is not None:
        clauses.append("o.venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    rows = conn.execute(
        "SELECT o.code AS opportunity_code, o.title, o.starts_at,"
        " o.performance_id, pr.code AS production_code, r.role, r.capacity,"
        " COALESCE(SUM(s.status = 'signed_up'), 0) AS signed_up,"
        " COALESCE(SUM(s.status = 'waitlisted'), 0) AS waitlisted,"
        " COALESCE(SUM(s.attendance IN ('attended', 'late')), 0) AS attended,"
        " COALESCE(SUM(s.attendance = 'no_show'), 0) AS no_shows"
        " FROM volunteer_opportunities o"
        " JOIN volunteer_opportunity_roles r ON r.opportunity_id = o.id"
        " LEFT JOIN volunteer_signups s ON s.opportunity_role_id = r.id"
        " LEFT JOIN performances pf ON pf.id = o.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id"
        f" WHERE {' AND '.join(clauses)}"
        " GROUP BY r.id ORDER BY o.starts_at, o.code, r.role",
        params,
    ).fetchall()
    report: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        capacity = int(entry["capacity"])
        signed = int(entry["signed_up"])
        entry["shortfall"] = max(capacity - signed, 0)
        entry["coverage_bp"] = signed * 10_000 // capacity if capacity else 0
        report.append(entry)
    report.sort(key=lambda e: (-int(e["shortfall"]), str(e["starts_at"])))
    return report


def expiry_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """Checks and training expiring inside a horizon, overdue included."""

    day = parse_date(on, "on")
    horizon = bounded_int(within_days, "within_days", minimum=0, maximum=730)
    until = (day + timedelta(days=horizon)).isoformat()
    report: list[dict[str, Any]] = []
    checks = conn.execute(
        "SELECT code, full_name, check_kind, check_expires_on FROM volunteers"
        " WHERE check_status = 'clear' AND check_expires_on IS NOT NULL"
        " AND check_expires_on <= ? AND status NOT IN ('left', 'rejected')"
        " ORDER BY check_expires_on, code",
        (until,),
    ).fetchall()
    for row in checks:
        expires = parse_date(str(row["check_expires_on"]), "check_expires_on")
        report.append(
            {
                "volunteer_code": row["code"],
                "volunteer_name": row["full_name"],
                "item": f"check:{row['check_kind']}",
                "expires_on": row["check_expires_on"],
                "days_left": (expires - day).days,
                "overdue": expires < day,
            }
        )
    training = conn.execute(
        "SELECT v.code, v.full_name, t.kind, MAX(c.expires_on) AS expires_on"
        " FROM volunteer_training_completions c"
        " JOIN volunteers v ON v.id = c.volunteer_id"
        " JOIN volunteer_training_courses t ON t.id = c.course_id"
        " WHERE c.outcome = 'passed' AND c.expires_on IS NOT NULL"
        " AND v.status NOT IN ('left', 'rejected')"
        " GROUP BY v.id, t.kind HAVING MAX(c.expires_on) <= ?"
        " ORDER BY expires_on, v.code",
        (until,),
    ).fetchall()
    for row in training:
        expires = parse_date(str(row["expires_on"]), "expires_on")
        report.append(
            {
                "volunteer_code": row["code"],
                "volunteer_name": row["full_name"],
                "item": f"training:{row['kind']}",
                "expires_on": row["expires_on"],
                "days_left": (expires - day).days,
                "overdue": expires < day,
            }
        )
    report.sort(key=lambda e: (str(e["expires_on"]), str(e["volunteer_code"]), str(e["item"])))
    return report


def hours_report(conn: sqlite3.Connection, *, starts_on: str, ends_on: str) -> list[dict[str, Any]]:
    """Credited hours, shifts and paid expenses per volunteer/period."""

    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("period end cannot precede its start", code="bad_range")
    rows = conn.execute(
        "SELECT v.code AS volunteer_code, v.full_name AS volunteer_name,"
        " v.status, COUNT(s.id) AS shifts,"
        " COALESCE(SUM(s.credited_minutes), 0) AS credited_minutes"
        " FROM volunteers v LEFT JOIN volunteer_signups s"
        " ON s.volunteer_id = v.id AND s.attendance IN ('attended', 'late')"
        " AND date(s.attendance_on) BETWEEN ? AND ?"
        " GROUP BY v.id ORDER BY credited_minutes DESC, v.code",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    expenses = conn.execute(
        "SELECT s.volunteer_id, COALESCE(SUM(c.amount_cents), 0) AS paid_cents"
        " FROM volunteer_expense_claims c JOIN volunteer_signups s ON s.id = c.signup_id"
        " WHERE c.status = 'paid' AND c.paid_on BETWEEN ? AND ?"
        " GROUP BY s.volunteer_id",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    paid = {int(r["volunteer_id"]): int(r["paid_cents"]) for r in expenses}
    ids = {
        str(r["code"]): int(r["id"])
        for r in conn.execute("SELECT id, code FROM volunteers").fetchall()
    }
    report: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        entry["credited_hours"] = int(entry["credited_minutes"]) // 60
        entry["expenses_paid_cents"] = paid.get(ids[str(entry["volunteer_code"])], 0)
        entry["starts_on"] = start.isoformat()
        entry["ends_on"] = end.isoformat()
        report.append(entry)
    return report


def reliability_report(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Attendance outcomes and live strikes per volunteer."""
    from cuelight import volunteers as _owner

    day = parse_date(on, "on")
    rows = conn.execute(
        "SELECT v.id, v.code AS volunteer_code, v.full_name AS volunteer_name,"
        " v.status,"
        " COALESCE(SUM(s.attendance IN ('attended', 'late')), 0) AS attended,"
        " COALESCE(SUM(s.attendance = 'late'), 0) AS late,"
        " COALESCE(SUM(s.attendance = 'no_show'), 0) AS no_shows,"
        " COALESCE(SUM(s.attendance = 'excused'), 0) AS excused,"
        " COALESCE(SUM(s.status = 'cancelled' AND s.strikes > 0"
        "              AND s.strike_voided = 0), 0) AS late_cancels"
        " FROM volunteers v LEFT JOIN volunteer_signups s ON s.volunteer_id = v.id"
        " GROUP BY v.id ORDER BY v.code"
    ).fetchall()
    report: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        volunteer_id = int(entry.pop("id"))
        due = int(entry["attended"]) + int(entry["no_shows"]) + int(entry["excused"])
        entry["due_shifts"] = due
        entry["attendance_bp"] = int(entry["attended"]) * 10_000 // due if due else None
        entry["live_strikes"] = _owner._live_strikes(conn, volunteer_id, day)
        entry["strike_limit"] = _owner.STRIKE_LIMIT
        report.append(entry)
    report.sort(key=lambda e: (-int(e["live_strikes"]), str(e["volunteer_code"])))
    return report
