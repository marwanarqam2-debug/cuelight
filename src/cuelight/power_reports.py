"""Power reports: fuel, load schedule, shed plan, inspections, digest.

Split out of ``power.py`` along the read-only reporting seam: these
builders only aggregate the views ``power`` already exposes -- fuel
burn and stock, the per-board load schedule and shed plan, inspection
currency, and the morning digest -- and mutate nothing. They are
re-exported from ``power`` so the public API is unchanged.

``power`` is imported inside each builder rather than at module
level: ``power`` imports this module to re-export the builders, so a
top-level import here would be circular. By call time both modules
are fully loaded.
"""

from __future__ import annotations

import math
import sqlite3
from typing import Any

from cuelight.department import asset_column
from cuelight.errors import ValidationError
from cuelight.validation import (
    bounded_int,
    parse_date,
)


def fuel_report(conn: sqlite3.Connection, *, generator_code: str | None = None) -> dict[str, Any]:
    """Fuel totals, burn rate and cost per performance, per generator.

    Cost per performance divides only performance-attributed fuel
    cost by the distinct performances it was attributed to, half
    up to whole cents; unattributed fuel still counts in totals.
    Retired generators are excluded unless named explicitly.
    """
    from cuelight import power

    if generator_code is not None:
        generators = [power.get_generator(conn, generator_code)]
    else:
        generators = [g for g in power.list_generators(conn) if g["status"] != "retired"]
    entries: list[dict[str, Any]] = []
    for generator in generators:
        logs = power.list_fuel(conn, generator_code=str(generator["code"]))
        litres = sum(int(log["litres_x10"]) for log in logs)
        hours = sum(int(log["hours_run_x10"]) for log in logs)
        cost = sum(int(log["cost_cents"]) for log in logs)
        attributed = [log for log in logs if log["performance_id"] is not None]
        performances = {int(log["performance_id"]) for log in attributed}
        attributed_cost = sum(int(log["cost_cents"]) for log in attributed)
        entries.append(
            {
                "generator_code": generator["code"],
                "status": generator["status"],
                "fuel_type": generator["fuel_type"],
                "log_count": len(logs),
                "total_litres_x10": litres,
                "total_hours_run_x10": hours,
                "total_cost_cents": cost,
                "litres_per_hour_x100": power.consumption_litres_per_hour_x100(litres, hours),
                "cost_per_litre_cents": (power._half_up(cost * 10 / litres) if litres else None),
                "performance_count": len(performances),
                "performance_fuel_cost_cents": attributed_cost,
                "cost_per_performance_cents": (
                    power._half_up(attributed_cost / len(performances)) if performances else None
                ),
                "tank_litres_x10": generator["tank_litres_x10"],
                "fuel_litres_x10": generator["fuel_litres_x10"],
                "fuel_percent_bp": generator["fuel_percent_bp"],
                "low_fuel": generator["low_fuel"],
            }
        )
    return {
        "generators": entries,
        "generator_count": len(entries),
        "total_litres_x10": sum(int(e["total_litres_x10"]) for e in entries),
        "total_cost_cents": sum(int(e["total_cost_cents"]) for e in entries),
        "low_fuel_generators": [e["generator_code"] for e in entries if e["low_fuel"]],
        "low_fuel_count": sum(1 for e in entries if e["low_fuel"]),
    }


def _schedule_loads(conn: sqlite3.Connection, plan_code: str | None) -> list[dict[str, Any]]:
    """Loads a schedule counts: one plan's, or every live plan's."""
    from cuelight import power

    if plan_code is not None:
        return power.list_loads(conn, plan_code=plan_code)
    return [
        load
        for load in power.list_loads(conn)
        if power._plan_record(conn, str(load["plan_code"]))["status"] in power.LIVE_PLAN_STATUSES
    ]


def load_schedule(
    conn: sqlite3.Connection,
    *,
    board_code: str | None = None,
    generator_code: str | None = None,
    plan_code: str | None = None,
) -> dict[str, Any]:
    """Load schedule for one board or one generator.

    Per-circuit amps against breaker, per-phase amps, total watts
    and VA/kVA, percent of board rating (worst phase) or of
    generator usable rating, and phase imbalance. Without
    ``plan_code`` every live (non-retired) plan's loads count.
    Exactly one of ``board_code`` / ``generator_code`` is required.
    """
    from cuelight import power

    if (board_code is None) == (generator_code is None):
        raise ValidationError(
            "exactly one of board or generator is required", code="schedule_scope"
        )
    loads = _schedule_loads(conn, plan_code)
    if board_code is not None:
        board = power._board_record(conn, board_code)
        scoped = [load for load in loads if int(load["board_id"]) == int(board["id"])]
        phases = power._phase_amps(scoped)
        rating_x100 = int(board["rating_amps"]) * 100
        worst = max(phases.values()) if phases else 0
        return {
            "scope": "board",
            "board_code": board["code"],
            "generator_code": board["generator_code"],
            "plan_code": plan_code,
            "rating_amps": board["rating_amps"],
            "capacity_va": power._half_up(
                math.sqrt(3) * power.THREE_PHASE_VOLTS * int(board["rating_amps"])
            ),
            "circuits": _circuit_schedule(conn, scoped),
            "loads": scoped,
            "phase_amps_x100": phases,
            "imbalance_bp": power.phase_imbalance_bp(phases["L1"], phases["L2"], phases["L3"]),
            "total_watts": sum(int(load["total_watts"]) for load in scoped),
            "total_va": sum(int(load["va"]) for load in scoped),
            "total_kva_x100": power._half_up(sum(int(load["va"]) for load in scoped) / 10),
            "load_percent_bp": power._percent_bp(worst, rating_x100),
        }
    generator = power._generator_record(conn, str(generator_code))
    scoped = [
        load
        for load in loads
        if load["generator_id"] is not None and int(load["generator_id"]) == int(generator["id"])
    ]
    phases = power._phase_amps(scoped)
    usable = power.generator_usable_va(int(generator["kva_x10"]), int(generator["reserve_percent"]))
    demand = sum(int(load["va"]) for load in scoped)
    boards = []
    for board in power.list_boards(conn, generator_code=str(generator["code"])):
        board_loads = [load for load in scoped if int(load["board_id"]) == int(board["id"])]
        board_phases = power._phase_amps(board_loads)
        boards.append(
            {
                "board_code": board["code"],
                "rating_amps": board["rating_amps"],
                "phase_amps_x100": board_phases,
                "imbalance_bp": power.phase_imbalance_bp(
                    board_phases["L1"], board_phases["L2"], board_phases["L3"]
                ),
                "va": sum(int(load["va"]) for load in board_loads),
            }
        )
    return {
        "scope": "generator",
        "generator_code": generator["code"],
        "plan_code": plan_code,
        "kva_x10": generator["kva_x10"],
        "reserve_percent": generator["reserve_percent"],
        "rating_va": power.generator_rating_va(int(generator["kva_x10"])),
        "usable_va": usable,
        "boards": boards,
        "circuits": _circuit_schedule(conn, scoped),
        "loads": scoped,
        "phase_amps_x100": phases,
        "imbalance_bp": power.phase_imbalance_bp(phases["L1"], phases["L2"], phases["L3"]),
        "total_watts": sum(int(load["total_watts"]) for load in scoped),
        "total_va": demand,
        "total_kva_x100": power._half_up(demand / 10),
        "load_percent_bp": power._percent_bp(demand, usable),
    }


def _circuit_schedule(
    conn: sqlite3.Connection, loads: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Per-circuit totals for a load set, by circuit code."""
    from cuelight import power

    entries: list[dict[str, Any]] = []
    for circuit_code in sorted({str(load["circuit_code"]) for load in loads}):
        circuit = power._circuit_record(conn, circuit_code)
        scoped = [load for load in loads if load["circuit_code"] == circuit_code]
        amps = sum(int(load["amps_x100"]) for load in scoped)
        drop_bp: int | None = None
        if circuit["cable_id"] is not None:
            cable = power._cable_record(conn, str(circuit["cable_code"]))
            drop_bp = power.voltage_drop_bp(
                int(cable["length_m_x10"]),
                int(cable["cross_section_mm2_x10"]),
                amps,
                str(circuit["phase"]),
            )
        entries.append(
            {
                "circuit_code": circuit_code,
                "board_code": circuit["board_code"],
                "phase": circuit["phase"],
                "breaker_amps": circuit["breaker_amps"],
                "amps_x100": amps,
                "load_percent_bp": power._percent_bp(amps, int(circuit["breaker_amps"]) * 100),
                "cable_code": circuit["cable_code"],
                "voltage_drop_bp": drop_bp,
                "va": sum(int(load["va"]) for load in scoped),
            }
        )
    return entries


def shed_plan(
    conn: sqlite3.Connection,
    code: str,
    *,
    target_kva_x10: int | None = None,
) -> dict[str, Any]:
    """What to shed, in order, to get a plan under a kVA target.

    Loads shed ``shed_first`` before ``important``, largest VA
    first within a priority; ``critical`` loads never shed. The
    default target is the summed usable rating of the generators
    the plan uses (the plan's own demand for a mains-only plan,
    so nothing needs shedding). Each step carries the cumulative
    kVA shed and what remains; ``reaches_target`` is false when
    even shedding everything sheddable leaves critical load over
    the target.
    """
    from cuelight import power

    plan = power._plan_record(conn, code)
    loads = power.list_loads(conn, plan_code=str(plan["code"]))
    demand_va = sum(int(load["va"]) for load in loads)
    if target_kva_x10 is not None:
        bounded_int(target_kva_x10, "target_kva_x10", minimum=0, maximum=10_000_000)
        target_va = target_kva_x10 * 100
    else:
        used = power._equipment_used(conn, loads)
        if used["generator"]:
            target_va = sum(
                power.generator_usable_va(int(g["kva_x10"]), int(g["reserve_percent"]))
                for g in used["generator"].values()
            )
        else:
            target_va = demand_va
    sheddable = [load for load in loads if load["priority"] in power.SHED_ORDER]
    sheddable.sort(
        key=lambda load: (
            power.SHED_ORDER.index(str(load["priority"])),
            -int(load["va"]),
            load["code"],
        )
    )
    steps: list[dict[str, Any]] = []
    shed_va = 0
    for load in sheddable:
        if demand_va - shed_va <= target_va:
            break
        shed_va += int(load["va"])
        steps.append(
            {
                "load_code": load["code"],
                "description": load["description"],
                "priority": load["priority"],
                "circuit_code": load["circuit_code"],
                "va": load["va"],
                "kva_x100": load["kva_x100"],
                "cumulative_shed_va": shed_va,
                "cumulative_shed_kva_x100": power._half_up(shed_va / 10),
                "remaining_va": demand_va - shed_va,
                "remaining_kva_x100": power._half_up((demand_va - shed_va) / 10),
            }
        )
    critical_va = sum(int(load["va"]) for load in loads if load["priority"] == "critical")
    return {
        "plan_code": plan["code"],
        "status": plan["status"],
        "demand_va": demand_va,
        "demand_kva_x100": power._half_up(demand_va / 10),
        "target_va": target_va,
        "target_kva_x100": power._half_up(target_va / 10),
        "critical_va": critical_va,
        "critical_kva_x100": power._half_up(critical_va / 10),
        "steps": steps,
        "shed_count": len(steps),
        "shed_va": shed_va,
        "remaining_va": demand_va - shed_va,
        "reaches_target": demand_va - shed_va <= target_va,
        "already_under": demand_va <= target_va,
    }


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int | None = None,
) -> dict[str, Any]:
    """Latest-inspection state across the live fleet.

    Retired items are excluded. An item with no inspection, a
    failing latest inspection or an expired one is overdue;
    due-soon covers passing inspections expiring inside
    ``within_days`` inclusive.
    """
    from cuelight import power

    if within_days is None:
        within_days = power.WARNING_WINDOW_DAYS

    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    fleet: list[tuple[str, dict[str, Any]]] = []
    for generator in power.list_generators(conn):
        fleet.append(("generator", generator))
    for board in power.list_boards(conn):
        fleet.append(("board", board))
    for cable in power.list_cables(conn):
        fleet.append(("cable", cable))
    for kind, item in fleet:
        if item["status"] == "retired":
            continue
        latest = power._latest_inspection(conn, kind, int(item["id"]))
        entry: dict[str, Any] = {
            "equipment_kind": kind,
            "equipment_code": item["code"],
            "status": item["status"],
            "inspection_code": latest["code"] if latest is not None else None,
            "result": latest["result"] if latest is not None else None,
            "expires_on": latest["expires_on"] if latest is not None else None,
            "days_overdue": None,
            "days_until_expiry": None,
        }
        if latest is None or latest["result"] != "pass":
            overdue.append(entry)
        elif parse_date(str(latest["expires_on"])) < day:
            entry["days_overdue"] = (day - parse_date(str(latest["expires_on"]))).days
            overdue.append(entry)
        elif (parse_date(str(latest["expires_on"])) - day).days <= within_days:
            entry["days_until_expiry"] = (parse_date(str(latest["expires_on"])) - day).days
            due_soon.append(entry)
    overdue.sort(
        key=lambda e: (e["expires_on"] is not None, e["expires_on"] or "", e["equipment_code"])
    )
    due_soon.sort(key=lambda e: (str(e["expires_on"]), str(e["equipment_code"])))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "due_soon": due_soon,
        "overdue_count": len(overdue),
        "due_soon_count": len(due_soon),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, plans, incidents, diary risks.

    Fleet value counts the live (non-retired) generators, boards
    and cables at purchase cost. Maintenance spend is completed
    work only; fuel spend is every log. Expiring inspections are
    passing latest inspections running out inside 30 days;
    overdue ones (missing, failing or expired) count separately.
    Plans not ready are live plans whose readiness gate has
    blockers on ``as_of``. Attention counts what needs a person:
    open critical incidents, overdue inspections, overdue hire
    returns, low-fuel generators, and approved plans that no
    longer pass their gate.
    """
    from cuelight import power

    day = parse_date(as_of, "as_of")
    counts: dict[str, dict[str, int]] = {}
    fleet_value = 0
    maintenance_value = 0
    for kind in power.EQUIPMENT_KINDS:
        kind_counts = {status: 0 for status in power.EQUIPMENT_STATUSES}
        for row in conn.execute(
            f"SELECT status, purchase_cost_cents FROM {asset_column(power._TABLES, kind)}"
        ).fetchall():
            kind_counts[str(row["status"])] += 1
            if row["status"] != "retired":
                fleet_value += int(row["purchase_cost_cents"])
            if row["status"] == "maintenance":
                maintenance_value += int(row["purchase_cost_cents"])
        counts[kind] = kind_counts
    plan_counts = {status: 0 for status in power.PLAN_STATUSES}
    for row in conn.execute("SELECT status FROM power_plans").fetchall():
        plan_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM power_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in power.MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM power_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    fuel = fuel_report(conn)
    open_by_severity = {severity: 0 for severity in power.INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM power_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    inspections = inspection_report(conn, as_of=day.isoformat())
    hires_out: list[dict[str, Any]] = []
    overdue_hires: list[dict[str, Any]] = []
    live_fee = 0
    live_deposit = 0
    for hire in power.list_hires(conn):
        if hire["status"] in power.LIVE_HIRE_STATUSES:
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
    for plan in power.list_plans(conn):
        if plan["status"] not in power.LIVE_PLAN_STATUSES:
            continue
        gate = power.readiness(conn, str(plan["code"]), as_of=day.isoformat())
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
        + inspections["overdue_count"]
        + len(overdue_hires)
        + fuel["low_fuel_count"]
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "generator_counts": counts["generator"],
        "board_counts": counts["board"],
        "cable_counts": counts["cable"],
        "fleet_count": sum(
            sum(kind_counts.values()) - kind_counts["retired"] for kind_counts in counts.values()
        ),
        "fleet_value_cents": fleet_value,
        "value_in_maintenance_cents": maintenance_value,
        "plan_counts": plan_counts,
        "maintenance_spend_cents": int(spend_row["total"]) if spend_row is not None else 0,
        "maintenance_by_kind_cents": by_kind,
        "fuel_spend_cents": fuel["total_cost_cents"],
        "fuel_litres_x10": fuel["total_litres_x10"],
        "low_fuel_generators": fuel["low_fuel_generators"],
        "low_fuel_count": fuel["low_fuel_count"],
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "overdue_inspections": inspections["overdue"],
        "overdue_inspection_count": inspections["overdue_count"],
        "expiring_inspections": inspections["due_soon"],
        "expiring_inspection_count": inspections["due_soon_count"],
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
