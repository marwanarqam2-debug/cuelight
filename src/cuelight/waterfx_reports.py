"""Water-effects reports: quality, usage, and the department digest.

Split out of ``waterfx.py`` along the read-only reporting seam:
these builders only aggregate the views ``waterfx`` already exposes
-- water-quality currency per tank, usage per plan and production,
and the morning digest -- and mutate nothing. They are re-exported
from ``waterfx`` so the public API is unchanged.

``waterfx`` is imported inside each builder rather than at module
level: ``waterfx`` imports this module to re-export the builders,
so a top-level import here would be circular. By call time both
modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import records
from cuelight.department import (
    asset_column,
    certification_state,
)
from cuelight.validation import (
    bounded_int,
    parse_date,
)


def quality_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int | None = None,
) -> dict[str, Any]:
    """Water-quality state across the live tanks on ``as_of``.

    Retired tanks are excluded. A tank whose latest test is
    missing, expired, failing on cfu or in the temperature danger
    band needs attention; one expiring inside ``within_days`` is
    due soon. Days overdue count from the expiry date.
    """
    from cuelight import waterfx

    if within_days is None:
        within_days = waterfx.QUALITY_WARNING_DAYS

    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=365)
    attention: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM water_tanks WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        tank = waterfx._tank_record(conn, str(row["code"]))
        latest = waterfx._latest_quality_test(conn, int(tank["id"]))
        entry: dict[str, Any] = {
            "tank_code": tank["code"],
            "status": tank["status"],
            "latest_test_code": latest["code"] if latest is not None else None,
            "tested_on": latest["tested_on"] if latest is not None else None,
            "expires_on": latest["expires_on"] if latest is not None else None,
            "cfu_per_litre": latest["cfu_per_litre"] if latest is not None else None,
            "temperature_c_x10": (latest["temperature_c_x10"] if latest is not None else None),
            "state": "missing",
            "days_overdue": None,
            "days_until_expiry": None,
        }
        if latest is None:
            attention.append(entry)
            continue
        expires = parse_date(str(latest["expires_on"]))
        if not latest["passed"]:
            entry["state"] = "failing"
            attention.append(entry)
        elif day > expires:
            entry["state"] = "expired"
            entry["days_overdue"] = (day - expires).days
            attention.append(entry)
        elif (expires - day).days <= within_days:
            entry["state"] = "due_soon"
            entry["days_until_expiry"] = (expires - day).days
            due_soon.append(entry)
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "attention": attention,
        "due_soon": due_soon,
        "attention_count": len(attention),
        "due_soon_count": len(due_soon),
    }


def usage_report(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    production_code: str | None = None,
) -> dict[str, Any]:
    """Water used and refill cost, per performance, plan, production."""
    from cuelight import waterfx

    rows = waterfx.list_usage(conn, plan_code=plan_code, production_code=production_code)
    by_plan: dict[str, dict[str, Any]] = {}
    by_production: dict[str, dict[str, Any]] = {}
    for row in rows:
        for bucket, key in (
            (by_plan, str(row["plan_code"])),
            (by_production, str(row["production_code"])),
        ):
            entry = bucket.setdefault(
                key,
                {
                    "code": key,
                    "performances": 0,
                    "litres_used": 0,
                    "refill_cost_cents": 0,
                },
            )
            entry["litres_used"] += int(row["litres_used"])
            entry["refill_cost_cents"] += int(row["refill_cost_cents"])
    for bucket, key_field in ((by_plan, "plan_code"), (by_production, "production_code")):
        seen: dict[str, set[int]] = {}
        for row in rows:
            seen.setdefault(str(row[key_field]), set()).add(int(row["performance_id"]))
        for key, entry in bucket.items():
            entry["performances"] = len(seen.get(key, set()))
    return {
        "plan_code": plan_code.upper() if plan_code is not None else None,
        "production_code": (production_code.upper() if production_code is not None else None),
        "usage": rows,
        "by_plan": [by_plan[key] for key in sorted(by_plan)],
        "by_production": [by_production[key] for key in sorted(by_production)],
        "performance_count": len({int(row["performance_id"]) for row in rows}),
        "total_litres_used": sum(int(row["litres_used"]) for row in rows),
        "total_refill_cost_cents": sum(int(row["refill_cost_cents"]) for row in rows),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, plans, spend, usage, diary risks.

    Fleet value counts the live (non-retired) tanks, pumps and
    rigs at purchase cost. Maintenance spend is completed work
    only; chemical spend is every dose logged. Expiring
    certifications are current records running out inside 30 days;
    already-expired ones are counted separately. Plans not ready
    are live plans whose readiness gate has blockers on ``as_of``.
    Attention counts what needs a person: open critical incidents,
    tanks whose water quality needs attention, overdue hire
    returns, and approved plans that no longer pass their gate.
    """
    from cuelight import waterfx

    day = parse_date(as_of, "as_of")
    asset_counts: dict[str, dict[str, int]] = {}
    fleet_value = 0
    maintenance_value = 0
    for asset_kind, table in waterfx._ASSET_TABLES.items():
        records.require_identifier(table, frozenset(waterfx._ASSET_TABLES.values()), "table")
        counts = {status: 0 for status in waterfx.ASSET_STATUSES}
        for row in conn.execute(f"SELECT status, purchase_cost_cents FROM {table}").fetchall():
            counts[str(row["status"])] += 1
            if row["status"] != "retired":
                fleet_value += int(row["purchase_cost_cents"])
            if row["status"] == "maintenance":
                maintenance_value += int(row["purchase_cost_cents"])
        asset_counts[asset_kind] = counts
    plan_counts = {status: 0 for status in waterfx.PLAN_STATUSES}
    for row in conn.execute("SELECT status FROM water_plans").fetchall():
        plan_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM water_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in waterfx.MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM water_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    by_asset_kind = {kind: 0 for kind in waterfx.ASSET_KINDS}
    for asset_kind in waterfx.ASSET_KINDS:
        column = asset_column(waterfx._ASSET_COLUMNS, asset_kind)
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM water_maintenance"
            f" WHERE status = 'done' AND {column} IS NOT NULL"
        ).fetchone()
        by_asset_kind[asset_kind] = int(row["total"])
    chemical_by_kind = {chemical: 0 for chemical in waterfx.CHEMICALS}
    for row in conn.execute(
        "SELECT chemical, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM water_dosing GROUP BY chemical"
    ).fetchall():
        chemical_by_kind[str(row["chemical"])] = int(row["total"])
    usage = usage_report(conn)
    open_by_severity = {severity: 0 for severity in waterfx.INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM water_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    expiring: list[dict[str, Any]] = []
    expired_count = 0
    for operator in waterfx.list_operators(conn):
        state = certification_state(operator, day)
        if state == "expired":
            expired_count += 1
        elif state == "current":
            expires = parse_date(str(operator["expires_on"]))
            if (expires - day).days <= waterfx.WARNING_WINDOW_DAYS:
                expiring.append(
                    {
                        "code": operator["code"],
                        "person_code": operator["person_code"],
                        "role": operator["role"],
                        "expires_on": operator["expires_on"],
                        "days_until_expiry": (expires - day).days,
                    }
                )
    quality = quality_report(conn, as_of=day.isoformat())
    hires_out: list[dict[str, Any]] = []
    overdue_hires: list[dict[str, Any]] = []
    live_fee = 0
    live_deposit = 0
    for hire in waterfx.list_hires(conn):
        if hire["status"] in waterfx.LIVE_HIRE_STATUSES:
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
    for plan in waterfx.list_plans(conn):
        if plan["status"] not in waterfx.LIVE_PLAN_STATUSES:
            continue
        gate = waterfx.readiness(conn, str(plan["code"]), as_of=day.isoformat())
        if gate["blockers"]:
            entry = {
                "plan_code": plan["code"],
                "status": plan["status"],
                "blocker_count": gate["blocker_count"],
                "blockers": gate["blockers"],
            }
            not_ready.append(entry)
            if plan["status"] == "approved":
                approved_blocked.append(entry)
    attention = (
        open_by_severity["critical"]
        + quality["attention_count"]
        + len(overdue_hires)
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "asset_counts": asset_counts,
        "fleet_count": sum(
            sum(counts.values()) - counts["retired"] for counts in asset_counts.values()
        ),
        "fleet_value_cents": fleet_value,
        "value_in_maintenance_cents": maintenance_value,
        "plan_counts": plan_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "maintenance_by_asset_kind_cents": by_asset_kind,
        "chemical_spend_cents": sum(chemical_by_kind.values()),
        "chemical_by_kind_cents": chemical_by_kind,
        "usage_litres": usage["total_litres_used"],
        "usage_cost_cents": usage["total_refill_cost_cents"],
        "usage_performances": usage["performance_count"],
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_certifications": expiring,
        "expiring_certification_count": len(expiring),
        "expired_certification_count": expired_count,
        "quality_attention": quality["attention"],
        "quality_attention_count": quality["attention_count"],
        "quality_due_soon_count": quality["due_soon_count"],
        "hires_out": hires_out,
        "hires_out_count": len(hires_out),
        "overdue_hires": overdue_hires,
        "overdue_hire_count": len(overdue_hires),
        "live_hire_fee_cents": live_fee,
        "live_hire_deposit_cents": live_deposit,
        "plans_not_ready": not_ready,
        "plans_not_ready_count": len(not_ready),
        "approved_blocked_count": len(approved_blocked),
        "attention_count": attention,
    }
