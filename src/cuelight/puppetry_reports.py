"""Puppetry reports: read-only aggregations split out of ``puppetry.py``.

These builders only aggregate the views ``puppetry`` already exposes
and mutate nothing. They are re-exported from ``puppetry`` so the
public API is unchanged. ``puppetry`` is imported inside each builder
rather than at module level: ``puppetry`` imports this module to
re-export the builders, so a top-level import here would be
circular. By call time both modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from cuelight.validation import (
    bounded_int,
    format_datetime,
    parse_date,
)

if TYPE_CHECKING:
    pass


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = 14,
) -> dict[str, Any]:
    """Overdue and soon-due inspections across the live fleet.

    Retired puppets are excluded. A puppet never inspected is
    overdue with ``days_overdue`` null (there is no due date to
    count from); otherwise overdue counts whole days past the due
    date, and due-soon covers the next ``within_days`` inclusive.
    """
    from cuelight import puppetry as _owner

    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM puppets WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        puppet = _owner._puppet_record(conn, str(row["code"]))
        due = _owner.inspection_due_on(puppet)
        entry: dict[str, Any] = {
            "puppet_code": puppet["code"],
            "puppet_name": puppet["name"],
            "status": puppet["status"],
            "last_inspected_on": puppet["last_inspected_on"],
            "inspection_interval_days": puppet["inspection_interval_days"],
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
    """Fleet digest: value, spend, damage, inspections, diary risks.

    Fleet value counts the live (non-retired) fleet. Maintenance
    spend is completed work only. Upcoming transports depart inside
    the next fourteen days; unconfirmed assignments are planned
    assignments to performances starting inside the next seven days.
    Confirmed assignments are flagged at risk when later events --
    the puppet leaving ``ready``, broken controls, open
    major/critical damage -- put the booking in doubt.
    """
    from cuelight import puppetry as _owner

    day = parse_date(as_of, "as_of")
    counts = {status: 0 for status in _owner.PUPPET_STATUSES}
    total_value = 0
    repair_value = 0
    for row in conn.execute("SELECT status, value_cents FROM puppets").fetchall():
        counts[str(row["status"])] += 1
        if row["status"] != "retired":
            total_value += int(row["value_cents"])
        if row["status"] == "in_repair":
            repair_value += int(row["value_cents"])
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM puppet_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in _owner.MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM puppet_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    open_by_severity = {severity: 0 for severity in _owner.DAMAGE_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM puppet_damage"
        " WHERE status IN ('open', 'in_repair') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    inspections = inspection_report(conn, as_of=day.isoformat())
    horizon = day + timedelta(days=14)
    upcoming = [
        transport
        for transport in _owner.list_transports(conn)
        if transport["status"] in _owner.LIVE_TRANSPORT_STATUSES
        and day.isoformat() <= str(transport["departs_at"])[:10] < horizon.isoformat()
    ]
    week_end = format_datetime(datetime(day.year, day.month, day.day) + timedelta(days=7))
    day_start = f"{day.isoformat()}T00:00"
    unconfirmed = []
    at_risk = []
    for assignment in _owner.list_assignments(conn):
        if assignment["performance_status"] in ("cancelled", "performed"):
            continue
        if (
            assignment["status"] == "planned"
            and day_start <= str(assignment["window_starts_at"]) < week_end
        ):
            unconfirmed.append(assignment)
        if assignment["status"] == "confirmed":
            puppet = _owner._puppet_by_id(conn, int(assignment["puppet_id"]))
            reasons: list[str] = []
            if puppet["status"] != "ready":
                reasons.append(f"puppet is {puppet['status']}")
            broken = _owner._controls_by_status(conn, int(puppet["id"]), "broken")
            if broken:
                reasons.append(f"broken control(s): {', '.join(broken)}")
            serious = _owner._open_damage(conn, int(puppet["id"]), ("major", "critical"))
            if serious:
                named = ", ".join(f"{row['code']} ({row['severity']})" for row in serious)
                reasons.append(f"open major/critical damage: {named}")
            if reasons:
                at_risk.append({**assignment, "risk_reasons": reasons})
    attention = inspections["overdue_count"] + open_by_severity["critical"] + len(at_risk)
    return {
        "as_of": day.isoformat(),
        "puppet_counts": counts,
        "fleet_count": sum(counts.values()) - counts["retired"],
        "total_value_cents": total_value,
        "value_in_repair_cents": repair_value,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "open_damage_by_severity": open_by_severity,
        "open_damage_count": sum(open_by_severity.values()),
        "overdue_inspections": inspections["overdue"],
        "overdue_inspection_count": inspections["overdue_count"],
        "due_soon_inspection_count": inspections["due_soon_count"],
        "upcoming_transports": upcoming,
        "upcoming_transport_count": len(upcoming),
        "unconfirmed_assignments": unconfirmed,
        "unconfirmed_count": len(unconfirmed),
        "confirmed_at_risk": at_risk,
        "confirmed_at_risk_count": len(at_risk),
        "attention_count": attention,
    }
