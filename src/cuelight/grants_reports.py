"""Grants reports: read-only aggregations split out of ``grants.py``.

These builders only aggregate the views ``grants`` already exposes
and mutate nothing. They are re-exported from ``grants`` so the
public API is unchanged. ``grants`` is imported inside each builder
rather than at module level: ``grants`` imports this module to
re-export the builders, so a top-level import here would be
circular. By call time both modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from cuelight.db import rows_list
from cuelight.validation import (
    bounded_int,
    parse_date,
)

if TYPE_CHECKING:
    pass


def pipeline_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Applications by programme and status, with requested totals."""

    rows = conn.execute(
        "SELECT p.code AS programme_code, f.code AS funder_code, a.status AS status,"
        " COUNT(*) AS applications, SUM(a.requested_cents) AS requested_cents,"
        " AVG(a.score) AS average_score"
        " FROM grant_applications a JOIN grant_programmes p ON p.id = a.programme_id"
        " JOIN grant_funders f ON f.id = p.funder_id"
        " GROUP BY p.code, f.code, a.status ORDER BY p.code, a.status"
    ).fetchall()
    result = rows_list(rows)
    for entry in result:
        entry["applications"] = int(entry["applications"])
        entry["requested_cents"] = int(entry["requested_cents"])
        entry["average_score"] = (
            round(float(entry["average_score"]), 1) if entry["average_score"] is not None else None
        )
    return result


def portfolio_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every live award with drawdown, spend, match and clawback totals."""
    from cuelight import grants as _owner

    awards = _owner.list_awards(conn)
    return [
        {
            "award_code": a["code"],
            "funder_code": a["funder_code"],
            "programme_code": a["programme_code"],
            "production_code": a["production_code"],
            "status": a["status"],
            "awarded_cents": a["awarded_cents"],
            "paid_cents": a["paid_cents"],
            "claimed_cents": a["claimed_cents"],
            "verified_spend_cents": a["verified_spend_cents"],
            "match_required_cents": a["match_required_cents"],
            "counted_match_cents": a["counted_match_cents"],
            "match_shortfall_cents": a["match_shortfall_cents"],
            "clawback_outstanding_cents": a["clawback_outstanding_cents"],
            "ends_on": a["ends_on"],
        }
        for a in awards
        if a["status"] not in ("declined",)
    ]


def obligations_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """Conditions, milestones, reports and clawbacks due or overdue."""

    day = parse_date(on, "on")
    horizon = day + timedelta(days=bounded_int(within_days, "within_days", minimum=0, maximum=3650))
    entries: list[dict[str, Any]] = []

    def add(kind: str, award_code: str, label: str, due: str) -> None:
        due_day = parse_date(due, "due_on")
        entries.append(
            {
                "kind": kind,
                "award_code": award_code,
                "label": label,
                "due_on": due,
                "days_until_due": (due_day - day).days,
                "overdue": due_day < day,
            }
        )

    for row in conn.execute(
        "SELECT w.code AS award_code, c.title AS label, c.due_on AS due_on"
        " FROM grant_conditions c JOIN grant_awards w ON w.id = c.award_id"
        " WHERE c.status = 'pending' AND c.due_on <= ?"
        " AND w.status IN ('offered', 'active', 'suspended')",
        (horizon.isoformat(),),
    ).fetchall():
        add("condition", row["award_code"], row["label"], row["due_on"])
    for row in conn.execute(
        "SELECT w.code AS award_code, m.title AS label, m.due_on AS due_on"
        " FROM grant_milestones m JOIN grant_awards w ON w.id = m.award_id"
        " WHERE m.status = 'pending' AND m.due_on <= ?"
        " AND w.status IN ('offered', 'active', 'suspended')",
        (horizon.isoformat(),),
    ).fetchall():
        add("milestone", row["award_code"], row["label"], row["due_on"])
    for row in conn.execute(
        "SELECT w.code AS award_code, r.code AS label, r.due_on AS due_on"
        " FROM grant_reports r JOIN grant_awards w ON w.id = r.award_id"
        " WHERE r.status IN ('pending', 'returned') AND r.due_on <= ?"
        " AND w.status IN ('active', 'suspended', 'completed')",
        (horizon.isoformat(),),
    ).fetchall():
        add("report", row["award_code"], row["label"], row["due_on"])
    for row in conn.execute(
        "SELECT w.code AS award_code, c.code AS label, c.due_on AS due_on"
        " FROM grant_clawbacks c JOIN grant_awards w ON w.id = c.award_id"
        " WHERE c.status IN ('demanded', 'part_paid') AND c.due_on <= ?",
        (horizon.isoformat(),),
    ).fetchall():
        add("clawback", row["award_code"], row["label"], row["due_on"])
    entries.sort(key=lambda e: (str(e["due_on"]), str(e["kind"]), str(e["award_code"])))
    return entries


def funder_summary(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Per-funder totals: programmes, applications, awards, money."""
    from cuelight import grants as _owner

    result: list[dict[str, Any]] = []
    for funder in _owner.list_funders(conn):
        awards = [
            a
            for a in _owner.list_awards(conn, funder_code=str(funder["code"]))
            if a["status"] != "declined"
        ]
        result.append(
            {
                "funder_code": funder["code"],
                "name": funder["name"],
                "kind": funder["kind"],
                "status": funder["status"],
                "programmes": funder["programmes"],
                "applications": funder["applications"],
                "awards": len(awards),
                "awarded_cents": sum(int(a["awarded_cents"]) for a in awards),
                "paid_cents": sum(int(a["paid_cents"]) for a in awards),
                "clawback_outstanding_cents": sum(
                    int(a["clawback_outstanding_cents"]) for a in awards
                ),
            }
        )
    return result
