"""Flying readiness: the per-plot and per-performance gates.

Split out of ``flying.py`` (the largest domain module) along the
read-only assessment seam: ``readiness`` is the gate plot approval
and performance readiness both check -- blockers and warnings over
cues, load paths, harness life, sign-offs, checks and incidents --
and it mutates nothing. Both builders are re-exported from
``flying`` so the public API (and the approval gate's own call) is
unchanged.

``flying`` is imported inside each builder rather than at module
level: ``flying`` imports this module to re-export the builders, so
a top-level import here would be circular. By call time both
modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight.department import (
    asset_column,
    certification_state,
    performance_record,
)
from cuelight.errors import ValidationError
from cuelight.validation import (
    parse_date,
    parse_datetime,
)


def readiness(conn: sqlite3.Connection, code: str, *, as_of: str) -> dict[str, Any]:
    """Approval gate for one plot on ``as_of``: blockers and warnings.

    Blockers: the plot retired or still in draft, no current
    certified operator or rigger (or one person in both roles),
    no performers or cues, cue sequences not contiguous from 1,
    a performer withdrawn, inactive, without a current passing
    fit check, or without a full-height sign-off, a harness or
    rigged component not active, inspection-expired or at the
    end of its age or cycle life, a system not active or past
    its inspection date, an asset out on hire that day, a cue
    whose dynamic load times the safety factor exceeds the
    weakest rating in its load path, and open incidents on the
    plot or its assets. Warnings never block: utilisation over
    80% of the weakest rating, peak speed over 80% of a system
    maximum, average speed over 80% of peak, hardware past 80%
    of its age or cycle life, fit checks, certifications or
    inspections running out inside their warning windows.
    Approval enforces exactly this gate.
    """
    from cuelight import flying

    day = parse_date(as_of, "as_of")
    plot = flying._plot_record(conn, code)
    performers = flying.list_performers(conn, plot_code=str(plot["code"]))
    cues = flying.list_cues(conn, plot_code=str(plot["code"]))
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if plot["status"] == "retired":
        blockers.append({"code": "plot_retired", "message": "plot is retired"})
    elif plot["status"] == "draft":
        blockers.append({"code": "plot_not_assessed", "message": "plot has not been risk assessed"})
    blockers.extend(flying._crew_blockers(conn, plot, day))
    for role, person_id in (
        ("operator", plot["operator_person_id"]),
        ("rigger", plot["rigger_person_id"]),
    ):
        if person_id is None:
            continue
        record = flying._certification(conn, int(person_id), role)
        if record is not None and certification_state(record, day) == "current":
            expires = parse_date(str(record["expires_on"]))
            if (expires - day).days <= flying.WARNING_WINDOW_DAYS:
                warnings.append(
                    {
                        "code": f"{role}_certification_expiring",
                        "message": (
                            f"{role} certification expires {record['expires_on']}"
                            f" ({(expires - day).days} day(s) after {day.isoformat()})"
                        ),
                    }
                )
    if not performers:
        blockers.append({"code": "no_performers", "message": "no performers"})
    if not cues:
        blockers.append({"code": "no_cues", "message": "no cues"})
    sequences = [int(cue["sequence"]) for cue in cues]
    if sequences and sequences != list(range(1, len(sequences) + 1)):
        blockers.append(
            {
                "code": "cue_sequence_gap",
                "message": f"cue sequences {sequences} are not contiguous from 1",
            }
        )
    cued_performer_ids = {int(cue["performer_id"]) for cue in cues}
    performer_reports: list[dict[str, Any]] = []
    for performer in performers:
        label = f"performer {performer['person_code']}"
        cued = int(performer["id"]) in cued_performer_ids
        if performer["status"] != "active":
            if cued:
                blockers.append(
                    {
                        "code": "performer_withdrawn",
                        "message": f"{label} is withdrawn but flies cues",
                    }
                )
            performer_reports.append(
                {
                    "person_code": performer["person_code"],
                    "status": performer["status"],
                    "harness_code": performer["harness_code"],
                    "flying_mass_kg_x10": performer["flying_mass_kg_x10"],
                    "progression": performer["progression"],
                    "cue_count": performer["cue_count"],
                }
            )
            continue
        if performer["person_status"] != "active":
            blockers.append({"code": "performer_inactive", "message": f"{label} is inactive"})
        fit_expires = parse_date(str(performer["fit_expires_on"]))
        if performer["fit_result"] != "pass":
            blockers.append(
                {
                    "code": "fit_check_failed",
                    "message": (
                        f"{label}: latest harness fit check"
                        f" {performer['fit_checked_on']} failed"
                    ),
                }
            )
        elif day > fit_expires:
            blockers.append(
                {
                    "code": "fit_check_stale",
                    "message": (
                        f"{label}: harness fit check {performer['fit_checked_on']}"
                        f" is stale after {performer['fit_expires_on']}"
                    ),
                }
            )
        elif (fit_expires - day).days <= flying.FIT_WARNING_DAYS:
            warnings.append(
                {
                    "code": "fit_check_expiring",
                    "message": (
                        f"{label}: harness fit check runs out" f" {performer['fit_expires_on']}"
                    ),
                }
            )
        if cued and performer["progression"] != "full":
            blockers.append(
                {
                    "code": "signoff_incomplete",
                    "message": (
                        f"{label} progression is {performer['progression']};"
                        " a full-height sign-off is required to fly cues"
                    ),
                }
            )
        performer_reports.append(
            {
                "person_code": performer["person_code"],
                "status": performer["status"],
                "harness_code": performer["harness_code"],
                "harness_status": performer["harness_status"],
                "weight_kg_x10": performer["weight_kg_x10"],
                "costume_allowance_kg_x10": performer["costume_allowance_kg_x10"],
                "flying_mass_kg_x10": performer["flying_mass_kg_x10"],
                "fit_checked_on": performer["fit_checked_on"],
                "fit_result": performer["fit_result"],
                "fit_expires_on": performer["fit_expires_on"],
                "progression": performer["progression"],
                "cue_count": performer["cue_count"],
            }
        )
    cue_reports: list[dict[str, Any]] = []
    for cue in cues:
        label = f"cue {cue['sequence']} ({cue['performer_code']} on {cue['system_code']})"
        if not cue["load_ok"]:
            blockers.append(
                {
                    "code": "load_over_weakest_rating",
                    "message": (
                        f"{label}: dynamic load"
                        f" {int(cue['dynamic_load_kg_x10']) / 10:.1f} kg at safety"
                        f" factor {int(plot['safety_factor_x10']) / 10:.1f} needs"
                        f" {int(cue['required_rating_kg_x10']) / 10:.1f} kg;"
                        f" weakest link {cue['weakest_link']} is rated"
                        f" {int(cue['weakest_rating_kg_x10']) / 10:.1f} kg"
                    ),
                }
            )
        elif int(cue["utilisation_bp"]) > flying.LIFE_WARNING_BP:
            warnings.append(
                {
                    "code": "load_near_weakest_rating",
                    "message": (
                        f"{label}: required rating is"
                        f" {int(cue['utilisation_bp']) / 100:.2f}% of weakest link"
                        f" {cue['weakest_link']}"
                    ),
                }
            )
        if int(cue["peak_speed_m_s_x100"]) * 5 > int(cue["system_max_speed_m_s_x100"]) * 4:
            warnings.append(
                {
                    "code": "speed_near_system_max",
                    "message": (
                        f"{label}: peak speed"
                        f" {int(cue['peak_speed_m_s_x100']) / 100:.2f} m/s is over"
                        f" 80% of system maximum"
                        f" {int(cue['system_max_speed_m_s_x100']) / 100:.2f} m/s"
                    ),
                }
            )
        if int(cue["average_speed_m_s_x100"]) * 5 > int(cue["peak_speed_m_s_x100"]) * 4:
            warnings.append(
                {
                    "code": "average_speed_near_peak",
                    "message": (
                        f"{label}: average speed"
                        f" {int(cue['average_speed_m_s_x100']) / 100:.2f} m/s leaves"
                        f" little ramp inside peak"
                        f" {int(cue['peak_speed_m_s_x100']) / 100:.2f} m/s"
                    ),
                }
            )
        cue_reports.append(
            {
                "sequence": cue["sequence"],
                "performer_code": cue["performer_code"],
                "system_code": cue["system_code"],
                "harness_code": cue["harness_code"],
                "travel_m_x10": cue["travel_m_x10"],
                "height_m_x10": cue["height_m_x10"],
                "peak_speed_m_s_x100": cue["peak_speed_m_s_x100"],
                "average_speed_m_s_x100": cue["average_speed_m_s_x100"],
                "flying_mass_kg_x10": cue["flying_mass_kg_x10"],
                "dynamic_load_kg_x10": cue["dynamic_load_kg_x10"],
                "required_rating_kg_x10": cue["required_rating_kg_x10"],
                "weakest_link": cue["weakest_link"],
                "weakest_rating_kg_x10": cue["weakest_rating_kg_x10"],
                "allowable_load_kg_x10": cue["allowable_load_kg_x10"],
                "utilisation_bp": cue["utilisation_bp"],
                "load_ok": cue["load_ok"],
            }
        )
    # Assets: status, inspection, life and hires.
    systems_seen: dict[int, dict[str, Any]] = {}
    for cue in cues:
        systems_seen[int(cue["system_id"])] = cue
    system_reports: list[dict[str, Any]] = []
    for system_id, cue in sorted(
        systems_seen.items(), key=lambda item: str(item[1]["system_code"])
    ):
        system = flying.get_system(conn, str(cue["system_code"]))
        if system["status"] != "active":
            blockers.append(
                {
                    "code": "system_not_active",
                    "message": f"system {system['code']} is {system['status']}",
                }
            )
        due = parse_date(str(system["inspection_due_on"]))
        if day > due:
            blockers.append(
                {
                    "code": "system_inspection_overdue",
                    "message": (
                        f"system {system['code']} inspection was due"
                        f" {system['inspection_due_on']}"
                    ),
                }
            )
        elif (due - day).days <= flying.INSPECTION_WARNING_DAYS:
            warnings.append(
                {
                    "code": "system_inspection_due_soon",
                    "message": (
                        f"system {system['code']} inspection due" f" {system['inspection_due_on']}"
                    ),
                }
            )
        system_reports.append(
            {
                "system_code": system["code"],
                "kind": system["kind"],
                "status": system["status"],
                "rated_capacity_kg_x10": system["rated_capacity_kg_x10"],
                "max_speed_m_s_x100": system["max_speed_m_s_x100"],
                "inspection_due_on": system["inspection_due_on"],
            }
        )
        _ = system_id
    hardware_reports: list[dict[str, Any]] = []
    for hardware_id in sorted(flying._load_path_hardware_ids(conn, int(plot["id"]))):
        row = conn.execute(
            "SELECT code FROM flying_hardware WHERE id = ?", (hardware_id,)
        ).fetchone()
        hardware = flying.get_hardware(conn, str(row["code"]), as_of=day.isoformat())
        if hardware["status"] != "active":
            blockers.append(
                {
                    "code": "hardware_not_active",
                    "message": (
                        f"{hardware['kind']} {hardware['code']}" f" is {hardware['status']}"
                    ),
                }
            )
        if hardware["age_expired"]:
            blockers.append(
                {
                    "code": "hardware_retired_by_age",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} aged out"
                        f" {hardware['retires_on']}"
                    ),
                }
            )
        if hardware["cycles_exhausted"]:
            blockers.append(
                {
                    "code": "hardware_retired_by_cycles",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} has used"
                        f" {hardware['cycles_used']}/{hardware['max_cycles']} cycles"
                    ),
                }
            )
        if hardware["inspection_expired"]:
            blockers.append(
                {
                    "code": "hardware_inspection_expired",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} inspection"
                        f" expired {hardware['inspection_expires_on']}"
                    ),
                }
            )
        else:
            expires = parse_date(str(hardware["inspection_expires_on"]))
            if (expires - day).days <= flying.INSPECTION_WARNING_DAYS:
                warnings.append(
                    {
                        "code": "hardware_inspection_expiring",
                        "message": (
                            f"{hardware['kind']} {hardware['code']} inspection"
                            f" expires {hardware['inspection_expires_on']}"
                        ),
                    }
                )
        if hardware["life_state"] == "near_limit":
            warnings.append(
                {
                    "code": "hardware_life_near_limit",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} is past 80% of"
                        f" its life (age {int(hardware['age_life_bp']) / 100:.2f}%,"
                        f" cycles {int(hardware['cycle_life_bp']) / 100:.2f}%)"
                    ),
                }
            )
        hardware_reports.append(
            {
                "hardware_code": hardware["code"],
                "kind": hardware["kind"],
                "status": hardware["status"],
                "rated_load_kg_x10": hardware["rated_load_kg_x10"],
                "inspection_expires_on": hardware["inspection_expires_on"],
                "retires_on": hardware["retires_on"],
                "cycles_used": hardware["cycles_used"],
                "max_cycles": hardware["max_cycles"],
                "life_state": hardware["life_state"],
            }
        )
    asset_refs: list[tuple[str, int, str]] = [
        ("system", system_id, str(cue["system_code"])) for system_id, cue in systems_seen.items()
    ] + [
        ("hardware", hardware_id, str(report["hardware_code"]))
        for hardware_id, report in zip(
            sorted(flying._load_path_hardware_ids(conn, int(plot["id"]))),
            hardware_reports,
            strict=False,
        )
    ]
    for asset_kind, asset_id, asset_code in asset_refs:
        hire = conn.execute(
            "SELECT code FROM flying_hires WHERE "
            f"{asset_column(flying._ASSET_COLUMNS, asset_kind)} = ?"
            " AND status = 'out' AND starts_on <= ? AND ends_on >= ? ORDER BY code",
            (asset_id, day.isoformat(), day.isoformat()),
        ).fetchone()
        if hire is not None:
            blockers.append(
                {
                    "code": f"{asset_kind}_on_hire",
                    "message": f"{asset_kind} {asset_code} is out on hire {hire['code']}",
                }
            )
    incidents = flying._open_incidents_for_plot(conn, plot, cues)
    if incidents:
        named = ", ".join(
            f"{row['code']} ({row['severity']}, {row['status']})" for row in incidents
        )
        blockers.append({"code": "open_incidents", "message": f"open incident(s): {named}"})
    return {
        "plot_code": plot["code"],
        "title": plot["title"],
        "production_code": plot["production_code"],
        "status": plot["status"],
        "as_of": day.isoformat(),
        "operator_code": plot["operator_code"],
        "rigger_code": plot["rigger_code"],
        "safety_factor_x10": plot["safety_factor_x10"],
        "ceiling_height_m_x10": plot["ceiling_height_m_x10"],
        "performers": performer_reports,
        "cues": cue_reports,
        "systems": system_reports,
        "hardware": hardware_reports,
        "peak_dynamic_load_kg_x10": max(
            (int(cue["dynamic_load_kg_x10"]) for cue in cues), default=0
        ),
        "peak_utilisation_bp": max((int(cue["utilisation_bp"]) for cue in cues), default=0),
        "blockers": blockers,
        "warnings": warnings,
        "blocker_count": len(blockers),
        "warning_count": len(warnings),
        "ready": not blockers,
    }


def performance_readiness(
    conn: sqlite3.Connection, code: str, performance_id: int
) -> dict[str, Any]:
    """Whether one plot may fly at one performance.

    The plot must be approved and still pass the readiness gate
    on the performance date, and the latest check of every one
    of the six kinds for that performance must be a pass. A
    missing kind blocks exactly like a failing one: unchecked
    is not checked.
    """
    from cuelight import flying

    plot = flying._plot_record(conn, code)
    performance = performance_record(conn, performance_id)
    if int(performance["production_id"]) != int(plot["production_id"]):
        raise ValidationError(
            f"performance #{performance_id} belongs to"
            f" {performance['production_code']}, not {plot['production_code']}",
            code="performance_plot_mismatch",
        )
    starts = parse_datetime(str(performance["starts_at"]))
    blockers: list[dict[str, str]] = []
    if plot["status"] != "approved":
        blockers.append(
            {
                "code": "plot_not_approved",
                "message": f"plot is {plot['status']}, not approved",
            }
        )
    gate = readiness(conn, str(plot["code"]), as_of=starts.date().isoformat())
    blockers.extend(gate["blockers"])
    latest = flying._latest_checks(conn, int(plot["id"]), performance_id)
    check_reports: list[dict[str, Any]] = []
    for kind in flying.CHECK_KINDS:
        check = latest.get(kind)
        if check is None:
            blockers.append(
                {"code": "check_missing", "message": f"no {kind} check for this performance"}
            )
            check_reports.append({"kind": kind, "result": None, "code": None, "checked_at": None})
        else:
            if check["result"] != "pass":
                blockers.append(
                    {
                        "code": "check_failing",
                        "message": f"latest {kind} check {check['code']} failed",
                    }
                )
            check_reports.append(
                {
                    "kind": kind,
                    "result": check["result"],
                    "code": check["code"],
                    "checked_at": check["checked_at"],
                    "checked_by": check["checked_by"],
                }
            )
    if performance["status"] in ("cancelled", "performed"):
        blockers.append(
            {
                "code": "performance_not_live",
                "message": f"performance is {performance['status']}",
            }
        )
    return {
        "plot_code": plot["code"],
        "production_code": plot["production_code"],
        "performance_id": performance_id,
        "performance_starts_at": performance["starts_at"],
        "performance_status": performance["status"],
        "plot_status": plot["status"],
        "checks": check_reports,
        "peak_dynamic_load_kg_x10": gate["peak_dynamic_load_kg_x10"],
        "peak_utilisation_bp": gate["peak_utilisation_bp"],
        "blockers": blockers,
        "warnings": gate["warnings"],
        "blocker_count": len(blockers),
        "warning_count": len(gate["warnings"]),
        "ready": not blockers,
    }
