"""Flying reports and the department digest.

Split out of ``flying.py`` (the largest domain module) along the
read-only reporting seam: these builders only aggregate the views
``flying`` already exposes -- cue loads, inspection and harness
life, flight totals, and the morning digest -- and mutate nothing. They are
re-exported from ``flying`` so the public API is unchanged.

``flying`` is imported inside each builder rather than at module
level: ``flying`` imports this module to re-export the builders,
so a top-level import here would be circular. By call time both
modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import records
from cuelight.department import asset_column, certification_state
from cuelight.validation import bounded_int, parse_date


def cue_load_report(conn: sqlite3.Connection, *, plot_code: str | None = None) -> dict[str, Any]:
    """The cue load table: every cue's load against its weakest link."""
    from cuelight import flying

    cues = flying.list_cues(conn, plot_code=plot_code)
    rows: list[dict[str, Any]] = []
    for cue in cues:
        rows.append(
            {
                "plot_code": cue["plot_code"],
                "sequence": cue["sequence"],
                "description": cue["description"],
                "performer_code": cue["performer_code"],
                "system_code": cue["system_code"],
                "harness_code": cue["harness_code"],
                "flying_mass_kg_x10": cue["flying_mass_kg_x10"],
                "dynamic_factor_bp": cue["dynamic_factor_bp"],
                "dynamic_load_kg_x10": cue["dynamic_load_kg_x10"],
                "safety_factor_x10": cue["safety_factor_x10"],
                "required_rating_kg_x10": cue["required_rating_kg_x10"],
                "weakest_link": cue["weakest_link"],
                "weakest_rating_kg_x10": cue["weakest_rating_kg_x10"],
                "allowable_load_kg_x10": cue["allowable_load_kg_x10"],
                "utilisation_bp": cue["utilisation_bp"],
                "load_ok": cue["load_ok"],
            }
        )
    return {
        "plot_code": plot_code,
        "cues": rows,
        "cue_count": len(rows),
        "overloaded_count": sum(1 for row in rows if not row["load_ok"]),
        "near_limit_count": sum(
            1
            for row in rows
            if row["load_ok"] and int(row["utilisation_bp"]) > flying.LIFE_WARNING_BP
        ),
        "peak_utilisation_bp": max((int(row["utilisation_bp"]) for row in rows), default=0),
    }


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int | None = None,
) -> dict[str, Any]:
    """Inspections overdue or due inside the window, both fleets."""
    from cuelight import flying

    if within_days is None:
        within_days = flying.INSPECTION_WARNING_DAYS
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    attention: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    for system in flying.list_systems(conn):
        if system["status"] == "retired":
            continue
        due = parse_date(str(system["inspection_due_on"]))
        entry = {
            "asset_kind": "system",
            "code": system["code"],
            "kind": system["kind"],
            "status": system["status"],
            "inspection_due_on": system["inspection_due_on"],
            "days_until_due": (due - day).days,
        }
        if due < day:
            attention.append({**entry, "state": "overdue"})
        elif (due - day).days <= within_days:
            due_soon.append({**entry, "state": "due_soon"})
    for hardware in flying.list_hardware(conn, as_of=day.isoformat()):
        if hardware["status"] == "retired":
            continue
        expires = parse_date(str(hardware["inspection_expires_on"]))
        entry = {
            "asset_kind": "hardware",
            "code": hardware["code"],
            "kind": hardware["kind"],
            "status": hardware["status"],
            "inspection_due_on": hardware["inspection_expires_on"],
            "days_until_due": (expires - day).days,
        }
        if expires < day:
            attention.append({**entry, "state": "overdue"})
        elif (expires - day).days <= within_days:
            due_soon.append({**entry, "state": "due_soon"})
    attention.sort(key=lambda item: (str(item["inspection_due_on"]), str(item["code"])))
    due_soon.sort(key=lambda item: (str(item["inspection_due_on"]), str(item["code"])))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "attention": attention,
        "attention_count": len(attention),
        "due_soon": due_soon,
        "due_soon_count": len(due_soon),
    }


def harness_life_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Age and cycle life of every harness, worst first."""
    from cuelight import flying

    day = parse_date(as_of, "as_of")
    rows: list[dict[str, Any]] = []
    for hardware in flying.list_hardware(conn, kind="harness", as_of=day.isoformat()):
        rows.append(
            {
                "code": hardware["code"],
                "serial": hardware["serial"],
                "size_label": hardware["size_label"],
                "status": hardware["status"],
                "rated_load_kg_x10": hardware["rated_load_kg_x10"],
                "manufactured_on": hardware["manufactured_on"],
                "retires_on": hardware["retires_on"],
                "age_life_bp": hardware["age_life_bp"],
                "cycles_used": hardware["cycles_used"],
                "max_cycles": hardware["max_cycles"],
                "cycles_remaining": hardware["cycles_remaining"],
                "cycle_life_bp": hardware["cycle_life_bp"],
                "inspection_expires_on": hardware["inspection_expires_on"],
                "life_state": hardware["life_state"],
            }
        )
    rows.sort(
        key=lambda item: (
            -max(int(item["age_life_bp"]), int(item["cycle_life_bp"])),
            str(item["code"]),
        )
    )
    return {
        "as_of": day.isoformat(),
        "harnesses": rows,
        "harness_count": len(rows),
        "attention_count": sum(
            1
            for row in rows
            if row["status"] != "retired"
            and row["life_state"] in ("retired_by_age", "retired_by_cycles", "inspection_expired")
        ),
        "near_limit_count": sum(1 for row in rows if row["life_state"] == "near_limit"),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, plots, spend, flights, diary risks.

    Fleet value counts the live (non-retired) systems and
    hardware at purchase cost. Maintenance spend is completed
    work only; flight fees are every recorded performance.
    Expiring certifications are current records running out
    inside 30 days; already-expired ones are counted separately.
    Plots not ready are live plots whose flying.readiness gate has
    blockers on ``as_of``. Attention counts what needs a person:
    open critical incidents, overdue inspections, harnesses at
    the end of their life, overdue hire returns, and approved
    plots that no longer pass their gate.
    """
    from cuelight import flying

    day = parse_date(as_of, "as_of")
    asset_counts: dict[str, dict[str, int]] = {}
    fleet_value = 0
    quarantined_value = 0
    for asset_kind, table in flying._ASSET_TABLES.items():
        records.require_identifier(table, frozenset(flying._ASSET_TABLES.values()), "table")
        statuses = flying.SYSTEM_STATUSES if asset_kind == "system" else flying.HARDWARE_STATUSES
        counts = {status: 0 for status in statuses}
        for row in conn.execute(f"SELECT status, purchase_cost_cents FROM {table}").fetchall():
            counts[str(row["status"])] += 1
            if row["status"] != "retired":
                fleet_value += int(row["purchase_cost_cents"])
            if row["status"] == "quarantined":
                quarantined_value += int(row["purchase_cost_cents"])
        asset_counts[asset_kind] = counts
    plot_counts = {status: 0 for status in flying.PLOT_STATUSES}
    for row in conn.execute("SELECT status FROM flying_plots").fetchall():
        plot_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM flying_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in flying.MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM flying_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    by_asset_kind = {kind: 0 for kind in flying.ASSET_KINDS}
    for asset_kind in flying.ASSET_KINDS:
        column = asset_column(flying._ASSET_COLUMNS, asset_kind)
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM flying_maintenance"
            f" WHERE status = 'done' AND {column} IS NOT NULL"
        ).fetchone()
        by_asset_kind[asset_kind] = int(row["total"])
    flights = flying.flight_report(conn)
    open_by_severity = {severity: 0 for severity in flying.INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM flying_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    expiring: list[dict[str, Any]] = []
    expired_count = 0
    for operator in flying.list_operators(conn):
        state = certification_state(operator, day)
        if state == "expired":
            expired_count += 1
        elif state == "current":
            expires = parse_date(str(operator["expires_on"]))
            if (expires - day).days <= flying.WARNING_WINDOW_DAYS:
                expiring.append(
                    {
                        "code": operator["code"],
                        "person_code": operator["person_code"],
                        "role": operator["role"],
                        "expires_on": operator["expires_on"],
                        "days_until_expiry": (expires - day).days,
                    }
                )
    inspections = inspection_report(conn, as_of=day.isoformat())
    harness_life = harness_life_report(conn, as_of=day.isoformat())
    loads = cue_load_report(conn)
    hires_out: list[dict[str, Any]] = []
    overdue_hires: list[dict[str, Any]] = []
    live_fee = 0
    live_deposit = 0
    for hire in flying.list_hires(conn):
        if hire["status"] in flying.LIVE_HIRE_STATUSES:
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
    for plot in flying.list_plots(conn):
        if plot["status"] not in flying.LIVE_PLOT_STATUSES:
            continue
        gate = flying.readiness(conn, str(plot["code"]), as_of=day.isoformat())
        if gate["blockers"]:
            entry = {
                "plot_code": plot["code"],
                "status": plot["status"],
                "blocker_count": gate["blocker_count"],
                "blockers": gate["blockers"],
            }
            not_ready.append(entry)
            if plot["status"] == "approved":
                approved_blocked.append(entry)
    attention = (
        open_by_severity["critical"]
        + inspections["attention_count"]
        + harness_life["attention_count"]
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
        "value_quarantined_cents": quarantined_value,
        "plot_counts": plot_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "maintenance_by_asset_kind_cents": by_asset_kind,
        "flights_count": flights["total_flights"],
        "flight_performances": flights["performance_count"],
        "flight_fee_cents": flights["total_operator_fee_cents"],
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_certifications": expiring,
        "expiring_certification_count": len(expiring),
        "expired_certification_count": expired_count,
        "inspection_attention": inspections["attention"],
        "inspection_attention_count": inspections["attention_count"],
        "inspection_due_soon_count": inspections["due_soon_count"],
        "harness_attention_count": harness_life["attention_count"],
        "harness_near_limit_count": harness_life["near_limit_count"],
        "overloaded_cue_count": loads["overloaded_count"],
        "hires_out": hires_out,
        "hires_out_count": len(hires_out),
        "overdue_hires": overdue_hires,
        "overdue_hire_count": len(overdue_hires),
        "live_hire_fee_cents": live_fee,
        "live_hire_deposit_cents": live_deposit,
        "plots_not_ready": not_ready,
        "plots_not_ready_count": len(not_ready),
        "approved_blocked_count": len(approved_blocked),
        "attention_count": attention,
    }


def flight_report(
    conn: sqlite3.Connection, *, production_code: str | None = None
) -> dict[str, Any]:
    """Flight totals per plot and production, fees exact cents."""
    from cuelight import flying

    flights = flying.list_flights(conn, production_code=production_code)
    per_plot: dict[str, dict[str, Any]] = {}
    per_production: dict[str, dict[str, Any]] = {}
    for flight in flights:
        for bucket, key in (
            (per_plot, str(flight["plot_code"])),
            (per_production, str(flight["production_code"])),
        ):
            entry = bucket.setdefault(
                key,
                {
                    "code": key,
                    "performances": 0,
                    "flights_count": 0,
                    "operator_fee_cents": 0,
                },
            )
            entry["performances"] += 1
            entry["flights_count"] += int(flight["flights_count"])
            entry["operator_fee_cents"] += int(flight["operator_fee_cents"])
    return {
        "production_code": production_code,
        "plots": [per_plot[key] for key in sorted(per_plot)],
        "productions": [per_production[key] for key in sorted(per_production)],
        "performance_count": len(flights),
        "total_flights": sum(int(flight["flights_count"]) for flight in flights),
        "total_operator_fee_cents": sum(int(flight["operator_fee_cents"]) for flight in flights),
    }
