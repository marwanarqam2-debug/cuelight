"""Lasers reports: read-only aggregations split out of ``lasers.py``.

These builders only aggregate the views ``lasers`` already exposes
and mutate nothing. They are re-exported from ``lasers`` so the
public API is unchanged. ``lasers`` is imported inside each builder
rather than at module level: ``lasers`` imports this module to
re-export the builders, so a top-level import here would be
circular. By call time both modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any

from cuelight.department import (
    certification_state,
)
from cuelight.validation import (
    bounded_int,
    parse_date,
)

if TYPE_CHECKING:
    pass


def calibration_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = 30,
) -> dict[str, Any]:
    """Scan-fail calibration state across the live fleet.

    Retired units are excluded. A unit never calibrated is overdue
    with ``days_overdue`` null (there is no due date to count
    from); otherwise overdue counts whole days past the due date,
    and due-soon covers the next ``within_days`` inclusive.
    """
    from cuelight import lasers as _owner

    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM laser_units WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        unit = _owner._unit_record(conn, str(row["code"]))
        last = _owner._last_calibration_on(conn, int(unit["id"]))
        due = _owner.calibration_due_on(conn, int(unit["id"]))
        entry: dict[str, Any] = {
            "unit_code": unit["code"],
            "status": unit["status"],
            "last_calibration_on": last.isoformat() if last is not None else None,
            "due_on": due.isoformat() if due is not None else None,
            "days_overdue": None,
            "days_until_due": None,
        }
        if due is None:
            overdue.append(entry)
        elif day > due:
            entry["days_overdue"] = (day - due).days
            overdue.append(entry)
        elif (due - day).days <= within_days:
            entry["days_until_due"] = (due - day).days
            due_soon.append(entry)
    overdue.sort(key=lambda item: (item["due_on"] is not None, item["due_on"] or ""))
    due_soon.sort(key=lambda item: str(item["due_on"]))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "due_soon": due_soon,
        "overdue_count": len(overdue),
        "due_soon_count": len(due_soon),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, shows, incidents, diary risks.

    Fleet value counts the live (non-retired) fleet at purchase
    cost. Maintenance spend is completed work only. Expiring
    certifications are current records running out inside 30 days;
    already-expired ones are counted separately. Shows not ready
    are live shows whose readiness gate has blockers on ``as_of``.
    Attention counts what needs a person: open critical incidents,
    overdue calibrations, overdue hire returns, and approved shows
    that no longer pass their gate.
    """
    from cuelight import lasers as _owner

    day = parse_date(as_of, "as_of")
    unit_counts = {status: 0 for status in _owner.UNIT_STATUSES}
    fleet_value = 0
    maintenance_value = 0
    for row in conn.execute("SELECT status, purchase_cost_cents FROM laser_units").fetchall():
        unit_counts[str(row["status"])] += 1
        if row["status"] != "retired":
            fleet_value += int(row["purchase_cost_cents"])
        if row["status"] == "maintenance":
            maintenance_value += int(row["purchase_cost_cents"])
    show_counts = {status: 0 for status in _owner.SHOW_STATUSES}
    for row in conn.execute("SELECT status FROM laser_shows").fetchall():
        show_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM laser_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in _owner.MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM laser_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    open_by_severity = {severity: 0 for severity in _owner.INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM laser_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    expiring: list[dict[str, Any]] = []
    expired_count = 0
    for operator in _owner.list_operators(conn):
        state = certification_state(operator, day)
        if state == "expired":
            expired_count += 1
        elif state == "current":
            expires = parse_date(str(operator["expires_on"]))
            if (expires - day).days <= _owner.WARNING_WINDOW_DAYS:
                expiring.append(
                    {
                        "code": operator["code"],
                        "person_code": operator["person_code"],
                        "role": operator["role"],
                        "expires_on": operator["expires_on"],
                        "days_until_expiry": (expires - day).days,
                    }
                )
    calibrations = calibration_report(conn, as_of=day.isoformat())
    hires_out: list[dict[str, Any]] = []
    overdue_hires: list[dict[str, Any]] = []
    live_fee = 0
    live_deposit = 0
    for hire in _owner.list_hires(conn):
        if hire["status"] in _owner.LIVE_HIRE_STATUSES:
            live_fee += int(hire["fee_cents"])
            live_deposit += int(hire["deposit_cents"])
        if hire["status"] == "out":
            hires_out.append(hire)
            if parse_date(str(hire["ends_on"])) < day:
                overdue_hires.append(
                    {**hire, "days_overdue": (day - parse_date(str(hire["ends_on"]))).days}
                )
    not_ready: list[dict[str, Any]] = []
    approved_blocked: list[dict[str, Any]] = []
    for show in _owner.list_shows(conn):
        if show["status"] not in _owner.LIVE_SHOW_STATUSES:
            continue
        gate = _owner.readiness(conn, str(show["code"]), as_of=day.isoformat())
        if gate["blockers"]:
            entry = {
                "show_code": show["code"],
                "status": show["status"],
                "blocker_count": gate["blocker_count"],
                "blockers": gate["blockers"],
            }
            not_ready.append(entry)
            if show["status"] == "approved":
                approved_blocked.append(entry)
    attention = (
        open_by_severity["critical"]
        + calibrations["overdue_count"]
        + len(overdue_hires)
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "unit_counts": unit_counts,
        "fleet_count": sum(unit_counts.values()) - unit_counts["retired"],
        "fleet_value_cents": fleet_value,
        "value_in_maintenance_cents": maintenance_value,
        "show_counts": show_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_certifications": expiring,
        "expiring_certification_count": len(expiring),
        "expired_certification_count": expired_count,
        "overdue_calibrations": calibrations["overdue"],
        "overdue_calibration_count": calibrations["overdue_count"],
        "due_soon_calibration_count": calibrations["due_soon_count"],
        "hires_out": hires_out,
        "hires_out_count": len(hires_out),
        "overdue_hires": overdue_hires,
        "overdue_hire_count": len(overdue_hires),
        "live_hire_fee_cents": live_fee,
        "live_hire_deposit_cents": live_deposit,
        "shows_not_ready": not_ready,
        "shows_not_ready_count": len(not_ready),
        "approved_blocked_count": len(approved_blocked),
        "attention_count": attention,
    }
