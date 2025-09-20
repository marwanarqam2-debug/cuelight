"""CLI commands for laser effects safety and operation."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import lasers
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``lasers`` command group."""
    group = add_group(subparsers, "lasers", "Laser effects safety and operation")

    unit = add_command(group, "unit-add", "Register a laser unit", _unit_add)
    unit.add_argument("code")
    unit.add_argument("name")
    unit.add_argument("laser_class", choices=lasers.LASER_CLASSES)
    unit.add_argument("wavelength_nm", type=int)
    unit.add_argument("max_power_mw", type=int)
    unit.add_argument("--no-scan", action="store_true")
    unit.add_argument("--purchase-cost", default="0")
    unit.add_argument("--notes", default="")

    units = add_command(group, "units", "List laser units", _unit_list)
    units.add_argument("--status", choices=lasers.UNIT_STATUSES)
    units.add_argument("--laser-class", choices=lasers.LASER_CLASSES)

    unit_show = add_command(group, "unit-show", "Show one laser unit", _unit_show)
    unit_show.add_argument("code")

    unit_retire = add_command(group, "unit-retire", "Retire a laser unit", _unit_retire)
    unit_retire.add_argument("code")

    operator = add_command(group, "operator-add", "Certify an LSO or operator", _operator_add)
    operator.add_argument("code")
    operator.add_argument("person")
    operator.add_argument("role", choices=lasers.OPERATOR_ROLES)
    operator.add_argument("certified_on")
    operator.add_argument("expires_on")
    operator.add_argument("--notes", default="")

    operators = add_command(group, "operators", "List certifications", _operator_list)
    operators.add_argument("--person")
    operators.add_argument("--role", choices=lasers.OPERATOR_ROLES)
    operators.add_argument("--status", choices=lasers.OPERATOR_STATUSES)

    suspend = add_command(group, "operator-suspend", "Suspend a certification", _operator_suspend)
    suspend.add_argument("code")

    reactivate = add_command(
        group, "operator-reactivate", "Reactivate a certification", _operator_reactivate
    )
    reactivate.add_argument("code")
    reactivate.add_argument("as_of")

    show = add_command(group, "show-add", "Open a laser show", _show_add)
    show.add_argument("code")
    show.add_argument("production")
    show.add_argument("title")
    show.add_argument("--audience-scanning", action="store_true")
    show.add_argument("--lso")
    show.add_argument("--notes", default="")

    shows = add_command(group, "shows", "List laser shows", _show_list)
    shows.add_argument("--production")
    shows.add_argument("--status", choices=lasers.SHOW_STATUSES)

    show_show = add_command(group, "show-show", "Show one laser show", _show_show)
    show_show.add_argument("code")

    show_lso = add_command(group, "show-lso", "Name the show's LSO", _show_lso)
    show_lso.add_argument("code")
    show_lso.add_argument("person")
    show_lso.add_argument("--as-of")

    assess = add_command(group, "show-assess", "Risk-assess a show", _show_assess)
    assess.add_argument("code")
    assess.add_argument("as_of")

    approve = add_command(group, "show-approve", "Approve a show (gate)", _show_approve)
    approve.add_argument("code")
    approve.add_argument("as_of")
    approve.add_argument("--approver")

    show_retire = add_command(group, "show-retire", "Retire a show", _show_retire)
    show_retire.add_argument("code")

    cue = add_command(group, "cue-add", "Add a cue to a show", _cue_add)
    cue.add_argument("show")
    cue.add_argument("unit")
    cue.add_argument("sequence", type=int)
    cue.add_argument("description")
    cue.add_argument("effect", choices=lasers.CUE_EFFECTS)
    cue.add_argument("power_mw", type=int)
    cue.add_argument("--scan-angle-deg", type=int, default=30)
    cue.add_argument("--dwell-ms", type=int, default=0)
    cue.add_argument("--target-zone", choices=lasers.CUE_TARGET_ZONES, default="stage")
    cue.add_argument("--notes", default="")

    cues = add_command(group, "cues", "List cues", _cue_list)
    cues.add_argument("--show")
    cues.add_argument("--unit")

    zone = add_command(group, "zone-add", "Add an exposure zone", _zone_add)
    zone.add_argument("code")
    zone.add_argument("show")
    zone.add_argument("name")
    zone.add_argument("kind", choices=lasers.ZONE_KINDS)
    zone.add_argument("min_distance_m_x10", type=int)
    zone.add_argument("--notes", default="")

    zones = add_command(group, "zones", "List zones", _zone_list)
    zones.add_argument("--show")
    zones.add_argument("--kind", choices=lasers.ZONE_KINDS)

    measurement = add_command(group, "measurement-add", "Record a measurement", _measurement_add)
    measurement.add_argument("code")
    measurement.add_argument("show")
    measurement.add_argument("measured_on")
    measurement.add_argument("measured_by")
    measurement.add_argument("irradiance_uw_cm2", type=int)
    measurement.add_argument("--cue-sequence", type=int)
    measurement.add_argument("--zone")
    measurement.add_argument("--limit-uw-cm2", type=int)
    measurement.add_argument("--instrument", default="")
    measurement.add_argument("--notes", default="")

    measurements = add_command(group, "measurements", "List measurements", _measurement_list)
    measurements.add_argument("--show")
    measurements.add_argument("--cue-sequence", type=int)
    measurements.add_argument("--zone")

    check = add_command(group, "check-add", "Record a pre-show check", _check_add)
    check.add_argument("code")
    check.add_argument("show")
    check.add_argument("kind", choices=lasers.CHECK_KINDS)
    check.add_argument("result", choices=lasers.CHECK_RESULTS)
    check.add_argument("checked_at")
    check.add_argument("checked_by")
    check.add_argument("--performance", type=int)
    check.add_argument("--notes", default="")

    checks = add_command(group, "checks", "List checks", _check_list)
    checks.add_argument("--show")
    checks.add_argument("--performance", type=int)
    checks.add_argument("--kind", choices=lasers.CHECK_KINDS)
    checks.add_argument("--result", choices=lasers.CHECK_RESULTS)

    incident = add_command(group, "incident-add", "Report an incident", _incident_add)
    incident.add_argument("code")
    incident.add_argument("reported_by")
    incident.add_argument("severity", choices=lasers.INCIDENT_SEVERITIES)
    incident.add_argument("description")
    incident.add_argument("--show")
    incident.add_argument("--unit")
    incident.add_argument("--notes", default="")

    incidents = add_command(group, "incidents", "List incidents", _incident_list)
    incidents.add_argument("--show")
    incidents.add_argument("--unit")
    incidents.add_argument("--status", choices=lasers.INCIDENT_STATUSES)
    incidents.add_argument("--severity", choices=lasers.INCIDENT_SEVERITIES)

    review = add_command(
        group, "incident-review", "Move an incident under review", _incident_review
    )
    review.add_argument("code")

    resolve = add_command(group, "incident-resolve", "Resolve an incident", _incident_resolve)
    resolve.add_argument("code")
    resolve.add_argument("resolution")
    resolve.add_argument("--resolved-by")

    maintenance = add_command(group, "maintenance-add", "Schedule maintenance", _maintenance_add)
    maintenance.add_argument("code")
    maintenance.add_argument("unit")
    maintenance.add_argument("kind", choices=lasers.MAINTENANCE_KINDS)
    maintenance.add_argument("scheduled_on")
    maintenance.add_argument("--cost", default="0")
    maintenance.add_argument("--technician", default="")
    maintenance.add_argument("--notes", default="")

    maintenance_list = add_command(group, "maintenance", "List maintenance", _maintenance_list)
    maintenance_list.add_argument("--unit")
    maintenance_list.add_argument("--status", choices=lasers.MAINTENANCE_STATUSES)
    maintenance_list.add_argument("--kind", choices=lasers.MAINTENANCE_KINDS)

    maintenance_start = add_command(
        group, "maintenance-start", "Start maintenance", _maintenance_start
    )
    maintenance_start.add_argument("code")

    maintenance_complete = add_command(
        group, "maintenance-complete", "Complete maintenance", _maintenance_complete
    )
    maintenance_complete.add_argument("code")
    maintenance_complete.add_argument("completed_on")
    maintenance_complete.add_argument("--cost")

    maintenance_cancel = add_command(
        group, "maintenance-cancel", "Cancel maintenance", _maintenance_cancel
    )
    maintenance_cancel.add_argument("code")

    hire = add_command(group, "hire-add", "Book a unit hire", _hire_add)
    hire.add_argument("code")
    hire.add_argument("unit")
    hire.add_argument("hirer")
    hire.add_argument("starts_on")
    hire.add_argument("ends_on")
    hire.add_argument("--fee", default="0")
    hire.add_argument("--deposit", default="0")
    hire.add_argument("--condition-out", choices=lasers.HIRE_CONDITIONS, default="good")
    hire.add_argument("--notes", default="")

    hires = add_command(group, "hires", "List hires", _hire_list)
    hires.add_argument("--unit")
    hires.add_argument("--status", choices=lasers.HIRE_STATUSES)

    hire_out = add_command(group, "hire-out", "Send a hire out", _hire_out)
    hire_out.add_argument("code")

    hire_return = add_command(group, "hire-return", "Take a hire back", _hire_return)
    hire_return.add_argument("code")
    hire_return.add_argument("condition_in", choices=lasers.HIRE_CONDITIONS)

    hire_cancel = add_command(group, "hire-cancel", "Cancel a hire", _hire_cancel)
    hire_cancel.add_argument("code")

    readiness = add_command(group, "readiness", "Approval gate for one show", _readiness)
    readiness.add_argument("show")
    readiness.add_argument("as_of")

    performance = add_command(
        group,
        "performance-readiness",
        "Readiness for one performance",
        _performance_readiness,
    )
    performance.add_argument("show")
    performance.add_argument("performance", type=int)

    calibration = add_command(
        group, "calibration-report", "Scan-fail calibration report", _calibration_report
    )
    calibration.add_argument("as_of")
    calibration.add_argument("--within-days", type=int, default=30)

    digest = add_command(group, "digest", "Lasers digest", _digest)
    digest.add_argument("as_of")


def _unit_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Unit"),
            ("name", "Name"),
            ("laser_class", "Class"),
            ("wavelength_nm", "nm"),
            ("max_power_mw", "Max mW"),
            ("scan_capable", "Scans"),
            ("nohd_m_x10", "NOHD x0.1m"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("calibration_due_on", "Cal due"),
            ("open_incident_count", "Open inc"),
            ("status", "Status"),
        ],
    )


def _unit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_unit(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        laser_class=args.laser_class,
        wavelength_nm=args.wavelength_nm,
        max_power_mw=args.max_power_mw,
        scan_capable=not args.no_scan,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Laser unit {data['code']} ({data['name']}, class {data['laser_class']},"
        f" {data['max_power_mw']} mW) registered active;"
        f" NOHD {int(data['nohd_m_x10']) / 10:.1f} m.",
    )


def _unit_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_units(ctx.conn, status=args.status, laser_class=args.laser_class)
    return Result(rows, _unit_table(rows))


def _unit_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.get_unit(ctx.conn, args.code)
    by_kind = ", ".join(
        f"{kind} {format_cents(int(cents))}"
        for kind, cents in data["maintenance_by_kind_cents"].items()
        if cents
    )
    lines = [
        _unit_table([data]),
        f"Maintenance spend {format_cents(int(data['maintenance_cost_cents']))}"
        + (f" ({by_kind})" if by_kind else "")
        + f"; last scan-fail calibration {data['last_calibration_on'] or 'never'}"
        + f", due {data['calibration_due_on'] or '-'}"
        + f"; {data['open_incident_count']} open incident(s).",
    ]
    return Result(data, "\n".join(lines))


def _unit_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.retire_unit(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Laser unit {data['code']} retired.")


def _operator_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Certification"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("role", "Role"),
            ("certified_on", "Certified"),
            ("expires_on", "Expires"),
            ("status", "Status"),
        ],
    )


def _operator_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_operator(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        person_code=args.person,
        role=args.role,
        certified_on=args.certified_on,
        expires_on=args.expires_on,
        notes=args.notes,
    )
    return Result(
        data,
        f"{data['person_code']} certified as {data['role']} ({data['code']})"
        f" until {data['expires_on']}.",
    )


def _operator_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_operators(
        ctx.conn, person_code=args.person, role=args.role, status=args.status
    )
    return Result(rows, _operator_table(rows))


def _operator_suspend(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.suspend_operator(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Certification {data['code']} suspended.")


def _operator_reactivate(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.reactivate_operator(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Certification {data['code']} active again.")


def _show_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Show"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("lso_code", "LSO"),
            ("audience_scanning", "Aud scan"),
            ("cue_count", "Cues"),
            ("zone_count", "Zones"),
            ("open_incident_count", "Open inc"),
            ("approved_by", "Approved by"),
            ("status", "Status"),
        ],
    )


def _cue_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("show_code", "Show"),
            ("sequence", "Seq"),
            ("unit_code", "Unit"),
            ("description", "Description"),
            ("effect", "Effect"),
            ("power_mw", "mW"),
            ("scan_angle_deg", "Angle"),
            ("dwell_ms", "Dwell ms"),
            ("target_zone", "Target"),
            ("static_beam", "Static"),
        ],
    )


def _zone_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Zone"),
            ("show_code", "Show"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("min_distance_m_x10", "Min x0.1m"),
            ("house_limit_uw_cm2", "Limit uW/cm2"),
        ],
    )


def _show_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_show(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        title=args.title,
        audience_scanning=args.audience_scanning,
        lso_code=args.lso,
        notes=args.notes,
    )
    return Result(
        data,
        f"Laser show {data['code']} ({data['title']}) opened in draft"
        f" for {data['production_code']}.",
    )


def _show_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_shows(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _show_table(rows))


def _show_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.get_show(ctx.conn, args.code)
    lines = [_show_table([data])]
    if data["cues"]:
        lines += ["", _cue_table(data["cues"])]
    if data["zones"]:
        lines += ["", _zone_table(data["zones"])]
    return Result(data, "\n".join(lines))


def _show_lso(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.set_show_lso(
        ctx.conn, ctx.require_actor(), args.code, args.person, as_of=args.as_of
    )
    return Result(data, f"{data['lso_code']} is LSO of laser show {data['code']}.")


def _show_assess(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.assess_show(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Laser show {data['code']} risk assessed as of {args.as_of}.")


def _show_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.approve_show(
        ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of, approver=args.approver
    )
    return Result(
        data, f"Laser show {data['code']} approved by {data['approved_by']} as of {args.as_of}."
    )


def _show_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.retire_show(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Laser show {data['code']} retired.")


def _cue_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_cue(
        ctx.conn,
        ctx.require_actor(),
        show_code=args.show,
        unit_code=args.unit,
        sequence=args.sequence,
        description=args.description,
        effect=args.effect,
        power_mw=args.power_mw,
        scan_angle_deg=args.scan_angle_deg,
        dwell_ms=args.dwell_ms,
        target_zone=args.target_zone,
        notes=args.notes,
    )
    return Result(
        data,
        f"Cue {data['sequence']} on {data['show_code']}: {data['unit_code']}"
        f" {data['effect']} at {data['power_mw']} mW into {data['target_zone']}.",
    )


def _cue_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_cues(ctx.conn, show_code=args.show, unit_code=args.unit)
    return Result(rows, _cue_table(rows))


def _zone_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_zone(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        show_code=args.show,
        name=args.name,
        kind=args.kind,
        min_distance_m_x10=args.min_distance_m_x10,
        notes=args.notes,
    )
    return Result(
        data,
        f"Zone {data['code']} ({data['kind']}) on {data['show_code']},"
        f" closest {int(data['min_distance_m_x10']) / 10:.1f} m.",
    )


def _zone_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_zones(ctx.conn, show_code=args.show, kind=args.kind)
    return Result(rows, _zone_table(rows))


def _measurement_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Measurement"),
            ("show_code", "Show"),
            ("cue_sequence", "Cue"),
            ("zone_code", "Zone"),
            ("measured_on", "Measured"),
            ("measured_by", "By"),
            ("irradiance_uw_cm2", "uW/cm2"),
            ("limit_uw_cm2", "Limit"),
            ("passed", "Passed"),
        ],
    )


def _measurement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_measurement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        show_code=args.show,
        measured_on=args.measured_on,
        measured_by=args.measured_by,
        irradiance_uw_cm2_value=args.irradiance_uw_cm2,
        cue_sequence=args.cue_sequence,
        zone_code=args.zone,
        limit_uw_cm2=args.limit_uw_cm2,
        instrument=args.instrument,
        notes=args.notes,
    )
    text = (
        f"Measurement {data['code']}: {data['irradiance_uw_cm2']} uW/cm2 against"
        f" limit {data['limit_uw_cm2']} -- {'PASS' if data['passed'] else 'FAIL'}."
    )
    if data["dropped_approval"]:
        text += f" Show {data['show_code']} dropped to risk_assessed."
    return Result(data, text)


def _measurement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_measurements(
        ctx.conn, show_code=args.show, cue_sequence=args.cue_sequence, zone_code=args.zone
    )
    return Result(rows, _measurement_table(rows))


def _check_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Check"),
            ("show_code", "Show"),
            ("performance_id", "Perf"),
            ("kind", "Kind"),
            ("result", "Result"),
            ("checked_at", "Checked"),
            ("checked_by", "By"),
        ],
    )


def _check_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_check(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        show_code=args.show,
        kind=args.kind,
        result=args.result,
        checked_at=args.checked_at,
        checked_by=args.checked_by,
        performance_id=args.performance,
        notes=args.notes,
    )
    text = f"Check {data['code']} ({data['kind']}): {data['result']}."
    if data["dropped_approval"]:
        text += f" Show {data['show_code']} dropped to risk_assessed."
    return Result(data, text)


def _check_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_checks(
        ctx.conn,
        show_code=args.show,
        performance_id=args.performance,
        kind=args.kind,
        result=args.result,
    )
    return Result(rows, _check_table(rows))


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Incident"),
            ("show_code", "Show"),
            ("unit_code", "Unit"),
            ("severity", "Severity"),
            ("reported_by", "Reported by"),
            ("description", "Description"),
            ("resolved_by", "Resolved by"),
            ("status", "Status"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        reported_by=args.reported_by,
        severity=args.severity,
        description=args.description,
        show_code=args.show,
        unit_code=args.unit,
        notes=args.notes,
    )
    text = f"Incident {data['code']} ({data['severity']}) opened."
    if data["dropped_shows"]:
        text += f" Dropped to risk_assessed: {', '.join(data['dropped_shows'])}."
    return Result(data, text)


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_incidents(
        ctx.conn,
        show_code=args.show,
        unit_code=args.unit,
        status=args.status,
        severity=args.severity,
    )
    return Result(rows, _incident_table(rows))


def _incident_review(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.review_incident(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Incident {data['code']} under review.")


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.resolve_incident(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        resolution=args.resolution,
        resolved_by=args.resolved_by,
    )
    return Result(data, f"Incident {data['code']} resolved by {data['resolved_by']}.")


def _maintenance_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"cost_cents": "cost"}),
        [
            ("code", "Job"),
            ("unit_code", "Unit"),
            ("kind", "Kind"),
            ("technician", "Technician"),
            ("scheduled_on", "Scheduled"),
            ("completed_on", "Completed"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )


def _maintenance_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_maintenance(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        unit_code=args.unit,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        cost_cents=parse_cents(args.cost, "cost"),
        technician=args.technician,
        notes=args.notes,
    )
    return Result(
        data,
        f"Maintenance {data['code']} ({data['kind']}) on {data['unit_code']}"
        f" scheduled {data['scheduled_on']}, estimate"
        f" {format_cents(int(data['cost_cents']))}.",
    )


def _maintenance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_maintenance(
        ctx.conn, unit_code=args.unit, status=args.status, kind=args.kind
    )
    return Result(rows, _maintenance_table(rows))


def _maintenance_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.start_maintenance(ctx.conn, ctx.require_actor(), args.code)
    text = f"Maintenance {data['code']} started."
    if data["unit_status"] == "maintenance":
        text += f" Unit {data['unit_code']} is in maintenance."
    return Result(data, text)


def _maintenance_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.complete_maintenance(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        completed_on=args.completed_on,
        cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    return Result(
        data,
        f"Maintenance {data['code']} completed {data['completed_on']} at"
        f" {format_cents(int(data['cost_cents']))}; unit {data['unit_code']}"
        f" is {data['unit_status']}.",
    )


def _maintenance_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.cancel_maintenance(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Maintenance {data['code']} cancelled.")


def _hire_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"fee_cents": "fee", "deposit_cents": "deposit"}),
        [
            ("code", "Hire"),
            ("unit_code", "Unit"),
            ("hirer", "Hirer"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("fee", "Fee"),
            ("deposit", "Deposit"),
            ("condition_out", "Out"),
            ("condition_in", "In"),
            ("status", "Status"),
        ],
    )


def _hire_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.add_hire(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        unit_code=args.unit,
        hirer=args.hirer,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        fee_cents=parse_cents(args.fee, "fee"),
        deposit_cents=parse_cents(args.deposit, "deposit"),
        condition_out=args.condition_out,
        notes=args.notes,
    )
    return Result(
        data,
        f"Hire {data['code']}: {data['unit_code']} to {data['hirer']}"
        f" {data['starts_on']} to {data['ends_on']}, fee"
        f" {format_cents(int(data['fee_cents']))}.",
    )


def _hire_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = lasers.list_hires(ctx.conn, unit_code=args.unit, status=args.status)
    return Result(rows, _hire_table(rows))


def _hire_out(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.hire_out(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} out with {data['unit_code']}.")


def _hire_return(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.hire_return(
        ctx.conn, ctx.require_actor(), args.code, condition_in=args.condition_in
    )
    text = (
        f"Hire {data['code']} returned; {data['unit_code']}"
        f" condition in: {data['condition_in']}."
    )
    if data["incident_code"]:
        text += f" Incident {data['incident_code']} opened;" f" unit is {data['unit_status']}."
    return Result(data, text)


def _hire_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.hire_cancel(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} cancelled.")


def _gate_lines(data: dict[str, Any], heading: str) -> list[str]:
    lines = [heading]
    if data["cues"]:
        lines.append(
            table(
                data["cues"],
                [
                    ("sequence", "Seq"),
                    ("unit_code", "Unit"),
                    ("power_mw", "mW"),
                    ("target_zone", "Target"),
                    ("computed_audience_uw_cm2", "Computed uW/cm2"),
                    ("latest_measurement_code", "Measurement"),
                    ("latest_measurement_passed", "Passed"),
                ],
            )
        )
    for blocker in data["blockers"]:
        lines.append(f"BLOCKER {blocker['code']}: {blocker['message']}")
    for warning in data["warnings"]:
        lines.append(f"warning {warning['code']}: {warning['message']}")
    lines.append(
        f"{data['blocker_count']} blocker(s), {data['warning_count']} warning(s);"
        f" overall {'READY' if data['ready'] else 'NOT READY'}."
    )
    return lines


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.readiness(ctx.conn, args.show, as_of=args.as_of)
    heading = (
        f"Laser readiness for {data['show_code']} ({data['production_code']},"
        f" {data['status']}) as of {data['as_of']}"
    )
    return Result(data, "\n".join(_gate_lines(data, heading)), exit_code=0 if data["ready"] else 1)


def _performance_readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.performance_readiness(ctx.conn, args.show, args.performance)
    lines = [
        f"Laser readiness for {data['show_code']} at {data['production_code']}"
        f" performance #{data['performance_id']} at {data['performance_starts_at']}"
        f" (show {data['show_status']})",
        table(
            data["checks"],
            [
                ("kind", "Check"),
                ("result", "Result"),
                ("code", "Record"),
                ("checked_at", "Checked"),
            ],
        ),
    ]
    for blocker in data["blockers"]:
        lines.append(f"BLOCKER {blocker['code']}: {blocker['message']}")
    for warning in data["warnings"]:
        lines.append(f"warning {warning['code']}: {warning['message']}")
    lines.append(
        f"{data['blocker_count']} blocker(s), {data['warning_count']} warning(s);"
        f" overall {'READY' if data['ready'] else 'NOT READY'}."
    )
    return Result(data, "\n".join(lines), exit_code=0 if data["ready"] else 1)


def _calibration_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.calibration_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = [{**row, "state": "overdue"} for row in data["overdue"]] + [
        {**row, "state": "due soon"} for row in data["due_soon"]
    ]
    text = table(
        rows,
        [
            ("unit_code", "Unit"),
            ("status", "State"),
            ("last_calibration_on", "Last calibrated"),
            ("due_on", "Due"),
            ("days_overdue", "Days overdue"),
            ("days_until_due", "Days left"),
            ("state", "Calibration"),
        ],
    )
    text += (
        f"\n{data['overdue_count']} overdue, {data['due_soon_count']} due within"
        f" {data['within_days']} day(s) of {data['as_of']}."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = lasers.digest(ctx.conn, as_of=args.as_of)
    units = data["unit_counts"]
    shows = data["show_counts"]
    incidents = data["open_incidents_by_severity"]
    lines = [
        f"Units: {units['active']} active, {units['maintenance']} in maintenance,"
        f" {units['retired']} retired; live fleet value"
        f" {format_cents(int(data['fleet_value_cents']))}, in maintenance"
        f" {format_cents(int(data['value_in_maintenance_cents']))}.",
        f"Shows: {shows['draft']} draft, {shows['risk_assessed']} risk assessed,"
        f" {shows['approved']} approved, {shows['retired']} retired;"
        f" {data['shows_not_ready_count']} not ready,"
        f" {data['approved_blocked_count']} approved but blocked.",
        f"Maintenance spend {format_cents(int(data['maintenance_spend_cents']))};"
        f" open incidents {incidents['low']} low, {incidents['medium']} medium,"
        f" {incidents['high']} high, {incidents['critical']} critical.",
        f"Certifications: {data['expiring_certification_count']} expiring within"
        f" 30 days, {data['expired_certification_count']} expired."
        f" Calibrations: {data['overdue_calibration_count']} overdue,"
        f" {data['due_soon_calibration_count']} due soon.",
        f"Hires: {data['hires_out_count']} out, {data['overdue_hire_count']} overdue;"
        f" live fees {format_cents(int(data['live_hire_fee_cents']))}, deposits"
        f" {format_cents(int(data['live_hire_deposit_cents']))}.",
    ]
    if data["overdue_hires"]:
        lines += ["", _hire_table(data["overdue_hires"])]
    if data["expiring_certifications"]:
        lines += [
            "",
            table(
                data["expiring_certifications"],
                [
                    ("code", "Certification"),
                    ("person_code", "Person"),
                    ("role", "Role"),
                    ("expires_on", "Expires"),
                    ("days_until_expiry", "Days left"),
                ],
            ),
        ]
    for entry in data["shows_not_ready"]:
        lines.append(
            f"Not ready {entry['show_code']} ({entry['status']}):"
            f" {entry['blocker_count']} blocker(s)."
        )
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)
