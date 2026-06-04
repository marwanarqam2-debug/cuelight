"""Sponsorship reports: read-only aggregations split out of ``sponsorship.py``.

These builders only aggregate the views ``sponsorship`` already exposes
and mutate nothing. They are re-exported from ``sponsorship`` so the
public API is unchanged. ``sponsorship`` is imported inside each builder
rather than at module level: ``sponsorship`` imports this module to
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


def pipeline_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Agreement count and value by lifecycle status, zero-filled."""
    from cuelight import sponsorship as _owner

    by_status: dict[str, dict[str, int]] = {
        status: {"agreements": 0, "cash_cents": 0, "in_kind_cents": 0, "total_cents": 0}
        for status in _owner.AGREEMENT_STATUSES
    }
    for agreement in _owner.list_agreements(conn):
        bucket = by_status[str(agreement["status"])]
        bucket["agreements"] += 1
        bucket["cash_cents"] += int(agreement["cash_cents"])
        bucket["in_kind_cents"] += int(agreement["in_kind_cents"])
        bucket["total_cents"] += int(agreement["total_cents"])
    return {
        "by_status": by_status,
        "pipeline_value_cents": by_status["draft"]["total_cents"]
        + by_status["proposed"]["total_cents"],
        "committed_value_cents": by_status["signed"]["total_cents"]
        + by_status["active"]["total_cents"],
        "completed_value_cents": by_status["completed"]["total_cents"],
    }


def overdue_instalments_report(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """Instalments past due with money owing, FIFO allocation applied.

    Only signed/active/completed/terminated agreements can be chased;
    a draft's schedule is still a negotiation, not a debt.
    """
    from cuelight import sponsorship as _owner

    day = parse_date(on, "on")
    rows: list[dict[str, Any]] = []
    for agreement in _owner.list_agreements(conn):
        if agreement["status"] not in _owner.PAYABLE_STATUSES:
            continue
        for instalment in _owner.list_instalments(conn, str(agreement["code"]), as_of=on):
            if instalment["state"] != "overdue":
                continue
            rows.append(
                {
                    "agreement_code": agreement["code"],
                    "sponsor_code": agreement["sponsor_code"],
                    "package_code": agreement["package_code"],
                    "agreement_status": agreement["status"],
                    "seq": instalment["seq"],
                    "due_on": instalment["due_on"],
                    "amount_cents": instalment["amount_cents"],
                    "allocated_cents": instalment["allocated_cents"],
                    "outstanding_cents": instalment["outstanding_cents"],
                    "days_overdue": instalment["days_overdue"],
                }
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["agreement_code"]), int(r["seq"])))
    return {
        "on": day.isoformat(),
        "rows": rows,
        "overdue_count": len(rows),
        "overdue_cents": sum(int(r["outstanding_cents"]) for r in rows),
    }


def benefits_due_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 30
) -> dict[str, Any]:
    """Overdue benefits and benefits falling due soon, on live agreements."""

    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    day = parse_date(on, "on")
    horizon = day + timedelta(days=within_days)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = rows_list(
        conn.execute(
            "SELECT b.*, a.code AS agreement_code, a.status AS agreement_status,"
            " s.code AS sponsor_code"
            " FROM sponsorship_benefits b"
            " JOIN sponsorship_agreements a ON a.id = b.agreement_id"
            " JOIN sponsors s ON s.id = a.sponsor_id"
            " WHERE b.status IN ('promised', 'scheduled')"
            " AND a.status IN ('signed', 'active')"
            " ORDER BY b.due_on, b.id"
        ).fetchall()
    )
    for row in rows:
        due = parse_date(str(row["due_on"]), "due_on")
        remaining = int(row["quantity"]) - int(row["delivered_quantity"])
        entry = {
            "benefit_id": row["id"],
            "agreement_code": row["agreement_code"],
            "sponsor_code": row["sponsor_code"],
            "kind": row["kind"],
            "description": row["description"],
            "status": row["status"],
            "due_on": row["due_on"],
            "scheduled_on": row["scheduled_on"],
            "remaining_quantity": remaining,
            "remaining_value_cents": remaining * int(row["unit_value_cents"]),
        }
        if due < day:
            entry["days_overdue"] = (day - due).days
            overdue.append(entry)
        elif due <= horizon:
            entry["days_until_due"] = (due - day).days
            due_soon.append(entry)
    return {
        "on": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "due_soon": due_soon,
        "overdue_count": len(overdue),
        "overdue_value_cents": sum(int(r["remaining_value_cents"]) for r in overdue),
        "due_soon_count": len(due_soon),
    }


def expiry_report(conn: sqlite3.Connection, *, on: str, within_days: int = 90) -> dict[str, Any]:
    """Signed/active agreements ending within N days, renewal not secured.

    Agreements already past their term end but still marked active are
    included with a negative ``days_to_end`` -- they need completing or
    renewing, not silence.
    """
    from cuelight import sponsorship as _owner

    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    day = parse_date(on, "on")
    horizon = day + timedelta(days=within_days)
    rows: list[dict[str, Any]] = []
    for agreement in _owner.list_agreements(conn):
        if agreement["status"] not in _owner.HOLDING_STATUSES:
            continue
        if agreement["renewal_status"] == "renewed":
            continue
        _starts, ends = _owner._term(agreement)
        if ends > horizon:
            continue
        rows.append(
            {
                "code": agreement["code"],
                "sponsor_code": agreement["sponsor_code"],
                "package_code": agreement["package_code"],
                "package_tier": agreement["package_tier"],
                "status": agreement["status"],
                "term_start": agreement["term_start"],
                "term_end": agreement["term_end"],
                "days_to_end": (ends - day).days,
                "total_cents": agreement["total_cents"],
                "renewal_status": agreement["renewal_status"],
            }
        )
    rows.sort(key=lambda r: (str(r["term_end"]), str(r["code"])))
    return {
        "on": day.isoformat(),
        "within_days": within_days,
        "rows": rows,
        "expiring_count": len(rows),
        "expiring_value_cents": sum(int(r["total_cents"]) for r in rows),
    }


def sponsor_summary_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Every sponsor with committed, pipeline, paid and outstanding money."""
    from cuelight import sponsorship as _owner

    rows: list[dict[str, Any]] = []
    for sponsor in _owner.list_sponsors(conn):
        agreements = [
            a for a in _owner.list_agreements(conn) if a["sponsor_code"] == sponsor["code"]
        ]
        live = [a for a in agreements if a["status"] in ("signed", "active", "completed")]
        rows.append(
            {
                "code": sponsor["code"],
                "name": sponsor["name"],
                "sector": sponsor["sector"],
                "status": sponsor["status"],
                "agreements": sponsor["agreements"],
                "live_agreements": len(
                    [a for a in agreements if a["status"] in _owner.HOLDING_STATUSES]
                ),
                "committed_cents": sponsor["committed_cents"],
                "pipeline_cents": sponsor["pipeline_cents"],
                "net_paid_cents": sum(int(a["net_paid_cents"]) for a in live),
                "outstanding_cash_cents": sum(int(a["outstanding_cash_cents"]) for a in live),
                "benefits_delivered_value_cents": sum(
                    int(a["benefits_delivered_value_cents"]) for a in live
                ),
                "benefits_promised_value_cents": sum(
                    int(a["benefits_promised_value_cents"]) for a in live
                ),
            }
        )
    return {
        "rows": rows,
        "sponsors": len(rows),
        "committed_cents": sum(int(r["committed_cents"]) for r in rows),
        "pipeline_cents": sum(int(r["pipeline_cents"]) for r in rows),
        "outstanding_cash_cents": sum(int(r["outstanding_cash_cents"]) for r in rows),
    }


def digest(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """One-screen sponsorship position as of a date."""
    from cuelight import sponsorship as _owner

    day = parse_date(on, "on")
    pipeline = pipeline_report(conn)
    overdue = overdue_instalments_report(conn, on=on)
    benefits = benefits_due_report(conn, on=on, within_days=30)
    expiry = expiry_report(conn, on=on, within_days=90)
    valuation = _owner.valuation_report(conn, status="active")
    signed = _owner.valuation_report(conn, status="signed")
    promised = int(valuation["benefits_promised_value_cents"]) + int(
        signed["benefits_promised_value_cents"]
    )
    delivered = int(valuation["benefits_delivered_value_cents"]) + int(
        signed["benefits_delivered_value_cents"]
    )
    return {
        "on": day.isoformat(),
        "by_status": pipeline["by_status"],
        "pipeline_value_cents": pipeline["pipeline_value_cents"],
        "committed_value_cents": pipeline["committed_value_cents"],
        "overdue_instalment_count": overdue["overdue_count"],
        "overdue_instalment_cents": overdue["overdue_cents"],
        "overdue_benefit_count": benefits["overdue_count"],
        "overdue_benefit_value_cents": benefits["overdue_value_cents"],
        "benefits_due_soon_count": benefits["due_soon_count"],
        "expiring_90d_count": expiry["expiring_count"],
        "expiring_90d_value_cents": expiry["expiring_value_cents"],
        "live_fulfilment_bp": delivered * 10_000 // promised if promised else 0,
    }
