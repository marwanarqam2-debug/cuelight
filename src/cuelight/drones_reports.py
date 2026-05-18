"""Drone reports: inspections, batteries, flight time, digest.

Split out of ``drones.py`` along the read-only reporting seam:
these builders only aggregate the views ``drones`` already exposes
-- inspection currency, battery health, flight-time totals, and the
morning digest -- and mutate nothing. They are re-exported from
``drones`` so the public API is unchanged.

``drones`` is imported inside each builder rather than at module
level: ``drones`` imports this module to re-export the builders, so
a top-level import here would be circular. By call time both
modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight.validation import (
    bounded_int,
    parse_date,
)


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int | None = None,
) -> dict[str, Any]:
    """Inspection/calibration state across the live fleet.

    Retired units are excluded. A unit never inspected is overdue
    with ``days_overdue`` null (there is no due date to count
    from); otherwise overdue counts whole days past the due date,
    and due-soon covers the next ``within_days`` inclusive.
    """
    from cuelight import drones

    if within_days is None:
        within_days = drones.WARNING_WINDOW_DAYS

    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM drone_units WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        unit = drones._unit_record(conn, str(row["code"]))
        last = drones._last_inspection_on(conn, int(unit["id"]))
        due = drones.inspection_due_on(conn, int(unit["id"]))
        entry: dict[str, Any] = {
            "unit_code": unit["code"],
            "status": unit["status"],
            "aircraft_class": unit["aircraft_class"],
            "last_inspection_on": last.isoformat() if last is not None else None,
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


def battery_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Battery fleet state: counts, health, charge and retirement.

    Average health and charge cover live (non-retired) packs and
    are reported in tenths of a percent so the arithmetic stays
    integer-exact. Retirement-due packs are live packs already
    past the health floor or cycle ceiling.
    """
    from cuelight import drones

    counts = {status: 0 for status in drones.BATTERY_STATUSES}
    live = 0
    health_total = 0
    charge_total = 0
    cycles_total = 0
    value = 0
    retirement_due: list[dict[str, Any]] = []
    low_charge: list[dict[str, Any]] = []
    for battery in drones.list_batteries(conn):
        counts[str(battery["status"])] += 1
        if battery["status"] == "retired":
            continue
        live += 1
        health_total += int(battery["health_pct"])
        charge_total += int(battery["charge_pct"])
        cycles_total += int(battery["cycles"])
        value += int(battery["purchase_cost_cents"])
        if battery["retirement_due"]:
            retirement_due.append(battery)
        if int(battery["charge_pct"]) < drones.MIN_TAKEOFF_CHARGE_PCT:
            low_charge.append(battery)
    return {
        "counts": counts,
        "live_count": live,
        "live_value_cents": value,
        "average_health_pct_x10": (health_total * 10 // live) if live else 0,
        "average_charge_pct_x10": (charge_total * 10 // live) if live else 0,
        "total_cycles": cycles_total,
        "retirement_due": retirement_due,
        "retirement_due_count": len(retirement_due),
        "low_charge": low_charge,
        "low_charge_count": len(low_charge),
        "usable_count": len([b for b in drones.list_batteries(conn) if b["usable"]]),
    }


def flight_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Flight-time totals per unit, per pilot and per show.

    Unit and pilot totals are the accumulated minutes logged by
    sortie completion; show totals split planned from flown.
    Hours are tenths of an hour, rounded half up.
    """
    from cuelight import drones

    units = [
        {
            "unit_code": unit["code"],
            "aircraft_class": unit["aircraft_class"],
            "status": unit["status"],
            "flight_minutes": unit["flight_minutes"],
            "flight_hours_x10": unit["flight_hours_x10"],
            "flown_sortie_count": unit["flown_sortie_count"],
        }
        for unit in drones.list_units(conn)
    ]
    pilots = [
        {
            "pilot_code": pilot["code"],
            "person_code": pilot["person_code"],
            "licence_class": pilot["licence_class"],
            "status": pilot["status"],
            "flight_minutes": pilot["flight_minutes"],
            "flight_hours_x10": pilot["flight_hours_x10"],
        }
        for pilot in drones.list_pilots(conn)
    ]
    shows = [
        {
            "show_code": show["code"],
            "production_code": show["production_code"],
            "status": show["status"],
            "planned_minutes": show["planned_minutes"],
            "flown_minutes": show["flown_minutes"],
            "flown_hours_x10": drones.flight_hours_x10(int(show["flown_minutes"])),
        }
        for show in drones.list_shows(conn)
    ]
    total_minutes = sum(int(unit["flight_minutes"]) for unit in units)
    return {
        "units": units,
        "pilots": pilots,
        "shows": shows,
        "total_flight_minutes": total_minutes,
        "total_flight_hours_x10": drones.flight_hours_x10(total_minutes),
        "total_pilot_minutes": sum(int(pilot["flight_minutes"]) for pilot in pilots),
        "total_flown_show_minutes": sum(int(show["flown_minutes"]) for show in shows),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, shows, incidents, diary risks.

    Fleet value counts the live (non-retired) aircraft at purchase
    cost. Maintenance spend is completed work only. Expiring
    licences are current records running out inside 30 days;
    already-expired ones are counted separately. Shows not ready
    are live shows whose readiness gate has blockers on ``as_of``.
    Attention counts what needs a person: open critical incidents,
    overdue inspections, overdue hire returns, batteries due
    retirement, and approved shows that no longer pass their gate.
    """
    from cuelight import drones

    day = parse_date(as_of, "as_of")
    unit_counts = {status: 0 for status in drones.UNIT_STATUSES}
    fleet_value = 0
    maintenance_value = 0
    total_flight_minutes = 0
    for row in conn.execute(
        "SELECT status, purchase_cost_cents, flight_minutes FROM drone_units"
    ).fetchall():
        unit_counts[str(row["status"])] += 1
        total_flight_minutes += int(row["flight_minutes"])
        if row["status"] != "retired":
            fleet_value += int(row["purchase_cost_cents"])
        if row["status"] == "maintenance":
            maintenance_value += int(row["purchase_cost_cents"])
    show_counts = {status: 0 for status in drones.SHOW_STATUSES}
    for row in conn.execute("SELECT status FROM drone_shows").fetchall():
        show_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM drone_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in drones.MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM drone_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    open_by_severity = {severity: 0 for severity in drones.INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM drone_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    expiring: list[dict[str, Any]] = []
    expired_count = 0
    for pilot in drones.list_pilots(conn):
        state = drones._licence_state(pilot, day)
        if state == "expired":
            expired_count += 1
        elif state == "current":
            expires = parse_date(str(pilot["expires_on"]))
            if (expires - day).days <= drones.WARNING_WINDOW_DAYS:
                expiring.append(
                    {
                        "code": pilot["code"],
                        "person_code": pilot["person_code"],
                        "licence_class": pilot["licence_class"],
                        "expires_on": pilot["expires_on"],
                        "days_until_expiry": (expires - day).days,
                    }
                )
    inspections = inspection_report(conn, as_of=day.isoformat())
    batteries = battery_report(conn)
    hires_out: list[dict[str, Any]] = []
    overdue_hires: list[dict[str, Any]] = []
    live_fee = 0
    live_deposit = 0
    for hire in drones.list_hires(conn):
        if hire["status"] in drones.LIVE_HIRE_STATUSES:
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
    for show in drones.list_shows(conn):
        if show["status"] not in drones.LIVE_SHOW_STATUSES:
            continue
        gate = drones.readiness(conn, str(show["code"]), as_of=day.isoformat())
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
        + inspections["overdue_count"]
        + len(overdue_hires)
        + batteries["retirement_due_count"]
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "unit_counts": unit_counts,
        "fleet_count": sum(unit_counts.values()) - unit_counts["retired"],
        "fleet_value_cents": fleet_value,
        "value_in_maintenance_cents": maintenance_value,
        "total_flight_minutes": total_flight_minutes,
        "total_flight_hours_x10": drones.flight_hours_x10(total_flight_minutes),
        "show_counts": show_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_licences": expiring,
        "expiring_licence_count": len(expiring),
        "expired_licence_count": expired_count,
        "overdue_inspections": inspections["overdue"],
        "overdue_inspection_count": inspections["overdue_count"],
        "due_soon_inspection_count": inspections["due_soon_count"],
        "battery_counts": batteries["counts"],
        "battery_live_count": batteries["live_count"],
        "battery_value_cents": batteries["live_value_cents"],
        "battery_average_health_pct_x10": batteries["average_health_pct_x10"],
        "battery_average_charge_pct_x10": batteries["average_charge_pct_x10"],
        "battery_retirement_due_count": batteries["retirement_due_count"],
        "battery_low_charge_count": batteries["low_charge_count"],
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
