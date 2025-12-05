"""CLI commands for performer flying and wire-work safety."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import flying
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``flying`` command group."""
    group = add_group(subparsers, "flying", "Performer flying and wire-work safety")

    system = add_command(group, "system-add", "Register a flying system", _system_add)
    system.add_argument("code")
    system.add_argument("name")
    system.add_argument("kind", choices=flying.SYSTEM_KINDS)
    system.add_argument("rated_capacity_kg_x10", type=int)
    system.add_argument("max_speed_m_s_x100", type=int)
    system.add_argument("inspection_due_on")
    system.add_argument("--track-length-m-x10", type=int, default=0)
    system.add_argument("--drum-diameter-mm", type=int, default=0)
    system.add_argument("--purchase-cost", default="0")
    system.add_argument("--notes", default="")

    systems = add_command(group, "systems", "List flying systems", _system_list)
    systems.add_argument("--kind", choices=flying.SYSTEM_KINDS)
    systems.add_argument("--status", choices=flying.SYSTEM_STATUSES)

    system_show = add_command(group, "system-show", "Show one system", _system_show)
    system_show.add_argument("code")

    system_retire = add_command(group, "system-retire", "Retire a system", _system_retire)
    system_retire.add_argument("code")

    hardware = add_command(group, "hardware-add", "Register hardware", _hardware_add)
    hardware.add_argument("code")
    hardware.add_argument("serial")
    hardware.add_argument("kind", choices=flying.HARDWARE_KINDS)
    hardware.add_argument("rated_load_kg_x10", type=int)
    hardware.add_argument("manufactured_on")
    hardware.add_argument("inspection_expires_on")
    hardware.add_argument("--max-age-years", type=int, default=10)
    hardware.add_argument("--max-cycles", type=int, default=5000)
    hardware.add_argument("--cycles-used", type=int, default=0)
    hardware.add_argument("--size-label", default="")
    hardware.add_argument("--purchase-cost", default="0")
    hardware.add_argument("--notes", default="")

    hardware_list = add_command(group, "hardware", "List hardware", _hardware_list)
    hardware_list.add_argument("--kind", choices=flying.HARDWARE_KINDS)
    hardware_list.add_argument("--status", choices=flying.HARDWARE_STATUSES)
    hardware_list.add_argument("--as-of")

    hardware_show = add_command(group, "hardware-show", "Show one component", _hardware_show)
    hardware_show.add_argument("code")
    hardware_show.add_argument("--as-of")

    hardware_retire = add_command(group, "hardware-retire", "Retire a component", _hardware_retire)
    hardware_retire.add_argument("code")

    hardware_release = add_command(
        group, "hardware-release", "Release quarantined hardware", _hardware_release
    )
    hardware_release.add_argument("code")
    hardware_release.add_argument("as_of")

    operator = add_command(group, "operator-add", "Certify an operator/rigger", _operator_add)
    operator.add_argument("code")
    operator.add_argument("person")
    operator.add_argument("role", choices=flying.OPERATOR_ROLES)
    operator.add_argument("certified_on")
    operator.add_argument("expires_on")
    operator.add_argument("--notes", default="")

    operators = add_command(group, "operators", "List certifications", _operator_list)
    operators.add_argument("--person")
    operators.add_argument("--role", choices=flying.OPERATOR_ROLES)
    operators.add_argument("--status", choices=flying.OPERATOR_STATUSES)

    suspend = add_command(group, "operator-suspend", "Suspend a certification", _operator_suspend)
    suspend.add_argument("code")

    reactivate = add_command(
        group, "operator-reactivate", "Reactivate a certification", _operator_reactivate
    )
    reactivate.add_argument("code")
    reactivate.add_argument("as_of")

    plan = add_command(group, "plot-add", "Open a flying plot", _plot_add)
    plan.add_argument("code")
    plan.add_argument("production")
    plan.add_argument("title")
    plan.add_argument("--safety-factor-x10", type=int, default=flying.DEFAULT_SAFETY_FACTOR_X10)
    plan.add_argument("--ceiling-height-m-x10", type=int, default=150)
    plan.add_argument("--operator")
    plan.add_argument("--rigger")
    plan.add_argument("--notes", default="")

    plans = add_command(group, "plots", "List flying plots", _plot_list)
    plans.add_argument("--production")
    plans.add_argument("--status", choices=flying.PLOT_STATUSES)

    plan_show = add_command(group, "plot-show", "Show one flying plot", _plot_show)
    plan_show.add_argument("code")

    plan_crew = add_command(group, "plot-crew", "Name the operator or rigger", _plot_crew)
    plan_crew.add_argument("code")
    plan_crew.add_argument("role", choices=flying.OPERATOR_ROLES)
    plan_crew.add_argument("person")
    plan_crew.add_argument("--as-of")

    assess = add_command(group, "plot-assess", "Risk-assess a plot", _plot_assess)
    assess.add_argument("code")
    assess.add_argument("as_of")

    approve = add_command(group, "plot-approve", "Approve a plot (gate)", _plot_approve)
    approve.add_argument("code")
    approve.add_argument("as_of")
    approve.add_argument("--approver")

    plan_retire = add_command(group, "plot-retire", "Retire a plot", _plot_retire)
    plan_retire.add_argument("code")

    performer = add_command(group, "performer-add", "Cast a performer", _performer_add)
    performer.add_argument("plot")
    performer.add_argument("person")
    performer.add_argument("harness")
    performer.add_argument("weight_kg_x10", type=int)
    performer.add_argument("fit_checked_on")
    performer.add_argument("fit_checked_by")
    performer.add_argument("--costume-allowance-kg-x10", type=int, default=0)
    performer.add_argument("--fit-result", choices=flying.SIGNOFF_RESULTS, default="pass")
    performer.add_argument("--notes", default="")

    performers = add_command(group, "performers", "List performers", _performer_list)
    performers.add_argument("--plot")
    performers.add_argument("--person")
    performers.add_argument("--status", choices=flying.PERFORMER_STATUSES)

    fit = add_command(group, "fit-check", "Record a harness fit check", _fit_check)
    fit.add_argument("plot")
    fit.add_argument("person")
    fit.add_argument("fit_checked_on")
    fit.add_argument("fit_result", choices=flying.SIGNOFF_RESULTS)
    fit.add_argument("fit_checked_by")
    fit.add_argument("--weight-kg-x10", type=int)
    fit.add_argument("--costume-allowance-kg-x10", type=int)

    withdraw = add_command(group, "performer-withdraw", "Withdraw a performer", _performer_withdraw)
    withdraw.add_argument("plot")
    withdraw.add_argument("person")

    cue = add_command(group, "cue-add", "Add a flight cue", _cue_add)
    cue.add_argument("plot")
    cue.add_argument("person")
    cue.add_argument("system")
    cue.add_argument("sequence", type=int)
    cue.add_argument("description")
    cue.add_argument("travel_m_x10", type=int)
    cue.add_argument("height_m_x10", type=int)
    cue.add_argument("peak_speed_m_s_x100", type=int)
    cue.add_argument("duration_seconds", type=int)
    cue.add_argument("--ramp-seconds-x10", type=int, default=10)
    cue.add_argument("--start-offset-seconds", type=int, default=0)
    cue.add_argument("--notes", default="")

    cues = add_command(group, "cues", "List flight cues", _cue_list)
    cues.add_argument("--plot")
    cues.add_argument("--system")
    cues.add_argument("--person")

    rig = add_command(group, "cue-rig", "Rig hardware into a cue", _cue_rig)
    rig.add_argument("plot")
    rig.add_argument("sequence", type=int)
    rig.add_argument("hardware")
    rig.add_argument("--role", choices=flying.LOAD_PATH_ROLES, default="primary")

    signoff = add_command(group, "signoff-add", "Record a progression sign-off", _signoff_add)
    signoff.add_argument("code")
    signoff.add_argument("plot")
    signoff.add_argument("person")
    signoff.add_argument("stage", choices=flying.SIGNOFF_STAGES)
    signoff.add_argument("result", choices=flying.SIGNOFF_RESULTS)
    signoff.add_argument("height_m_x10", type=int)
    signoff.add_argument("signed_on")
    signoff.add_argument("signed_by")
    signoff.add_argument("--notes", default="")

    signoffs = add_command(group, "signoffs", "List sign-offs", _signoff_list)
    signoffs.add_argument("--plot")
    signoffs.add_argument("--person")
    signoffs.add_argument("--stage", choices=flying.SIGNOFF_STAGES)

    check = add_command(group, "check-add", "Record a pre-show check", _check_add)
    check.add_argument("code")
    check.add_argument("plot")
    check.add_argument("kind", choices=flying.CHECK_KINDS)
    check.add_argument("result", choices=flying.CHECK_RESULTS)
    check.add_argument("checked_at")
    check.add_argument("checked_by")
    check.add_argument("--performance", type=int)
    check.add_argument("--notes", default="")

    checks = add_command(group, "checks", "List checks", _check_list)
    checks.add_argument("--plot")
    checks.add_argument("--performance", type=int)
    checks.add_argument("--kind", choices=flying.CHECK_KINDS)
    checks.add_argument("--result", choices=flying.CHECK_RESULTS)

    flights = add_command(group, "flights-add", "Record flown cues", _flights_add)
    flights.add_argument("code")
    flights.add_argument("plot")
    flights.add_argument("performance", type=int)
    flights.add_argument("recorded_on")
    flights.add_argument("--flights-count", type=int, default=1)
    flights.add_argument("--operator-fee", default="0")
    flights.add_argument("--notes", default="")

    flights_list = add_command(group, "flights", "List flight records", _flights_list)
    flights_list.add_argument("--plot")
    flights_list.add_argument("--production")
    flights_list.add_argument("--performance", type=int)

    flight_report = add_command(group, "flight-report", "Flight totals report", _flight_report)
    flight_report.add_argument("--production")

    load_report = add_command(group, "load-report", "Cue load table", _load_report)
    load_report.add_argument("--plot")

    inspection = add_command(
        group, "inspection-report", "Inspection due report", _inspection_report
    )
    inspection.add_argument("as_of")
    inspection.add_argument("--within-days", type=int, default=flying.INSPECTION_WARNING_DAYS)

    harness_life = add_command(group, "harness-life", "Harness life report", _harness_life)
    harness_life.add_argument("as_of")

    incident = add_command(group, "incident-add", "Report an incident", _incident_add)
    incident.add_argument("code")
    incident.add_argument("reported_by")
    incident.add_argument("severity", choices=flying.INCIDENT_SEVERITIES)
    incident.add_argument("description")
    incident.add_argument("--plot")
    incident.add_argument("--asset-kind", choices=flying.ASSET_KINDS)
    incident.add_argument("--asset")
    incident.add_argument("--notes", default="")

    incidents = add_command(group, "incidents", "List incidents", _incident_list)
    incidents.add_argument("--plot")
    incidents.add_argument("--asset-kind", choices=flying.ASSET_KINDS)
    incidents.add_argument("--asset")
    incidents.add_argument("--status", choices=flying.INCIDENT_STATUSES)
    incidents.add_argument("--severity", choices=flying.INCIDENT_SEVERITIES)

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
    maintenance.add_argument("asset_kind", choices=flying.ASSET_KINDS)
    maintenance.add_argument("asset")
    maintenance.add_argument("kind", choices=flying.MAINTENANCE_KINDS)
    maintenance.add_argument("scheduled_on")
    maintenance.add_argument("--technician", default="")
    maintenance.add_argument("--notes", default="")

    maintenance_list = add_command(group, "maintenance", "List maintenance", _maintenance_list)
    maintenance_list.add_argument("--asset-kind", choices=flying.ASSET_KINDS)
    maintenance_list.add_argument("--asset")
    maintenance_list.add_argument("--status", choices=flying.MAINTENANCE_STATUSES)
    maintenance_list.add_argument("--kind", choices=flying.MAINTENANCE_KINDS)

    maintenance_start = add_command(
        group, "maintenance-start", "Start maintenance", _maintenance_start
    )
    maintenance_start.add_argument("code")

    maintenance_complete = add_command(
        group, "maintenance-complete", "Complete maintenance", _maintenance_complete
    )
    maintenance_complete.add_argument("code")
    maintenance_complete.add_argument("completed_on")
    maintenance_complete.add_argument("--cost", default="0")
    maintenance_complete.add_argument("--next-inspection-on")

    maintenance_cancel = add_command(
        group, "maintenance-cancel", "Cancel maintenance", _maintenance_cancel
    )
    maintenance_cancel.add_argument("code")

    hire = add_command(group, "hire-add", "Book an asset hire", _hire_add)
    hire.add_argument("code")
    hire.add_argument("asset_kind", choices=flying.ASSET_KINDS)
    hire.add_argument("asset")
    hire.add_argument("hirer")
    hire.add_argument("starts_on")
    hire.add_argument("ends_on")
    hire.add_argument("--fee", default="0")
    hire.add_argument("--deposit", default="0")
    hire.add_argument("--condition-out", choices=flying.HIRE_CONDITIONS, default="good")
    hire.add_argument("--notes", default="")

    hires = add_command(group, "hires", "List hires", _hire_list)
    hires.add_argument("--asset-kind", choices=flying.ASSET_KINDS)
    hires.add_argument("--asset")
    hires.add_argument("--status", choices=flying.HIRE_STATUSES)

    hire_out = add_command(group, "hire-out", "Send a hire out", _hire_out)
    hire_out.add_argument("code")

    hire_return = add_command(group, "hire-return", "Take a hire back", _hire_return)
    hire_return.add_argument("code")
    hire_return.add_argument("condition_in", choices=flying.HIRE_CONDITIONS)

    hire_cancel = add_command(group, "hire-cancel", "Cancel a hire", _hire_cancel)
    hire_cancel.add_argument("code")

    readiness = add_command(group, "readiness", "Approval gate for one plot", _readiness)
    readiness.add_argument("plot")
    readiness.add_argument("as_of")

    performance = add_command(
        group,
        "performance-readiness",
        "Readiness for one performance",
        _performance_readiness,
    )
    performance.add_argument("plot")
    performance.add_argument("performance", type=int)

    digest = add_command(group, "digest", "Flying digest", _digest)
    digest.add_argument("as_of")


def _kg(value: Any) -> str:
    return f"{int(value) / 10:.1f}"


def _system_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["rated_kg"] = _kg(row["rated_capacity_kg_x10"])
        item["max_speed"] = f"{int(row['max_speed_m_s_x100']) / 100:.2f}"
        shown.append(item)
    return table(
        money_rows(shown, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "System"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("rated_kg", "Rated kg"),
            ("max_speed", "Max m/s"),
            ("inspection_due_on", "Insp due"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("open_incident_count", "Open inc"),
            ("status", "Status"),
        ],
    )


def _system_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_system(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        track_length_m_x10=args.track_length_m_x10,
        drum_diameter_mm=args.drum_diameter_mm,
        rated_capacity_kg_x10=args.rated_capacity_kg_x10,
        max_speed_m_s_x100=args.max_speed_m_s_x100,
        inspection_due_on=args.inspection_due_on,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"System {data['code']} ({data['name']}, {data['kind']}) registered"
        f" active, rated {_kg(data['rated_capacity_kg_x10'])} kg, max speed"
        f" {int(data['max_speed_m_s_x100']) / 100:.2f} m/s, inspection due"
        f" {data['inspection_due_on']}.",
    )


def _system_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_systems(ctx.conn, kind=args.kind, status=args.status)
    return Result(rows, _system_table(rows))


def _system_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.get_system(ctx.conn, args.code)
    lines = [
        _system_table([data]),
        f"Track {int(data['track_length_m_x10']) / 10:.1f} m, drum"
        f" {data['drum_diameter_mm']} mm; allowable dynamic load at safety"
        f" factor 5.0 is {_kg(data['allowable_at_default_factor_kg_x10'])} kg;"
        f" {data['cue_count']} cue(s) in {data['plot_count']} plot(s);"
        f" maintenance spend {format_cents(int(data['maintenance_cost_cents']))};"
        f" {data['open_incident_count']} open incident(s).",
    ]
    return Result(data, "\n".join(lines))


def _system_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.retire_system(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"System {data['code']} retired.")


def _hardware_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["rated_kg"] = _kg(row["rated_load_kg_x10"])
        item["cycles"] = f"{row['cycles_used']}/{row['max_cycles']}"
        shown.append(item)
    return table(
        money_rows(shown, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Hardware"),
            ("serial", "Serial"),
            ("kind", "Kind"),
            ("size_label", "Size"),
            ("rated_kg", "Rated kg"),
            ("cycles", "Cycles"),
            ("retires_on", "Retires"),
            ("inspection_expires_on", "Insp exp"),
            ("life_state", "Life"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )


def _hardware_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_hardware(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        serial=args.serial,
        kind=args.kind,
        rated_load_kg_x10=args.rated_load_kg_x10,
        manufactured_on=args.manufactured_on,
        max_age_years=args.max_age_years,
        max_cycles=args.max_cycles,
        cycles_used=args.cycles_used,
        inspection_expires_on=args.inspection_expires_on,
        size_label=args.size_label,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Hardware {data['code']} ({data['kind']}, serial {data['serial']})"
        f" registered active, rated {_kg(data['rated_load_kg_x10'])} kg,"
        f" retires {data['retires_on']}, inspection expires"
        f" {data['inspection_expires_on']}.",
    )


def _hardware_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_hardware(ctx.conn, kind=args.kind, status=args.status, as_of=args.as_of)
    return Result(rows, _hardware_table(rows))


def _hardware_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.get_hardware(ctx.conn, args.code, as_of=args.as_of)
    lines = [
        _hardware_table([data]),
        f"Age life {int(data['age_life_bp']) / 100:.2f}%, cycle life"
        f" {int(data['cycle_life_bp']) / 100:.2f}%"
        f" ({data['cycles_remaining']} cycle(s) left); maintenance spend"
        f" {format_cents(int(data['maintenance_cost_cents']))};"
        f" {data['open_incident_count']} open incident(s).",
    ]
    return Result(data, "\n".join(lines))


def _hardware_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.retire_hardware(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hardware {data['code']} retired.")


def _hardware_release(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.release_hardware(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Hardware {data['code']} released from quarantine, active again.")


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
    data = flying.add_operator(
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
        f"{data['person_name']} certified as flying {data['role']}"
        f" {data['certified_on']} to {data['expires_on']} ({data['code']}).",
    )


def _operator_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_operators(
        ctx.conn, person_code=args.person, role=args.role, status=args.status
    )
    return Result(rows, _operator_table(rows))


def _operator_suspend(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.suspend_operator(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Certification {data['code']} suspended.")


def _operator_reactivate(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.reactivate_operator(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Certification {data['code']} active again.")


def _plot_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["factor"] = f"{int(row['safety_factor_x10']) / 10:.1f}"
        item["peak_load_kg"] = _kg(row["peak_dynamic_load_kg_x10"])
        item["peak_util"] = f"{int(row['peak_utilisation_bp']) / 100:.2f}%"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Plot"),
            ("production_code", "Production"),
            ("title", "Title"),
            ("operator_code", "Operator"),
            ("rigger_code", "Rigger"),
            ("factor", "SF"),
            ("performer_count", "Performers"),
            ("cue_count", "Cues"),
            ("peak_load_kg", "Peak kg"),
            ("peak_util", "Peak util"),
            ("status", "Status"),
        ],
    )


def _cue_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["mass_kg"] = _kg(row["flying_mass_kg_x10"])
        item["dynamic_kg"] = _kg(row["dynamic_load_kg_x10"])
        item["required_kg"] = _kg(row["required_rating_kg_x10"])
        item["weakest_kg"] = _kg(row["weakest_rating_kg_x10"])
        item["util"] = f"{int(row['utilisation_bp']) / 100:.2f}%"
        item["height_m"] = f"{int(row['height_m_x10']) / 10:.1f}"
        shown.append(item)
    return table(
        shown,
        [
            ("plot_code", "Plot"),
            ("sequence", "Seq"),
            ("performer_code", "Performer"),
            ("system_code", "System"),
            ("height_m", "Height m"),
            ("mass_kg", "Mass kg"),
            ("dynamic_kg", "Dynamic kg"),
            ("required_kg", "Req kg"),
            ("weakest_link", "Weakest link"),
            ("weakest_kg", "Weak kg"),
            ("util", "Util"),
            ("load_ok", "Load ok"),
        ],
    )


def _plot_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_plot(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        title=args.title,
        safety_factor_x10=args.safety_factor_x10,
        ceiling_height_m_x10=args.ceiling_height_m_x10,
        operator_code=args.operator,
        rigger_code=args.rigger,
        notes=args.notes,
    )
    return Result(
        data,
        f"Flying plot {data['code']} ({data['title']}) opened in draft for"
        f" {data['production_code']}, safety factor"
        f" {int(data['safety_factor_x10']) / 10:.1f}, ceiling"
        f" {int(data['ceiling_height_m_x10']) / 10:.1f} m.",
    )


def _plot_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_plots(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _plot_table(rows))


def _plot_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.get_plot(ctx.conn, args.code)
    lines = [
        _plot_table([data]),
        f"Operator {data['operator_code'] or 'none'}, rigger"
        f" {data['rigger_code'] or 'none'}, approved by"
        f" {data['approved_by'] or '-'}; {data['flights_count']} flight(s)"
        f" recorded at {format_cents(int(data['flight_fee_cents']))};"
        f" {data['open_incident_count']} open incident(s).",
    ]
    if data["performers"]:
        lines.append(_performer_table(data["performers"]))
    if data["cues"]:
        lines.append(_cue_table(data["cues"]))
    return Result(data, "\n".join(lines))


def _plot_crew(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.set_plot_crew(
        ctx.conn, ctx.require_actor(), args.code, args.role, args.person, as_of=args.as_of
    )
    person = data["operator_code"] if args.role == "operator" else data["rigger_code"]
    return Result(data, f"{person} is {args.role} of flying plot {data['code']}.")


def _plot_assess(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.assess_plot(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Flying plot {data['code']} risk assessed as of {args.as_of}.")


def _plot_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.approve_plot(
        ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of, approver=args.approver
    )
    return Result(
        data,
        f"Flying plot {data['code']} approved by {data['approved_by']}"
        f" as of {args.as_of}; peak utilisation"
        f" {int(data['peak_utilisation_bp']) / 100:.2f}%.",
    )


def _plot_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.retire_plot(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Flying plot {data['code']} retired.")


def _performer_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["mass_kg"] = _kg(row["flying_mass_kg_x10"])
        shown.append(item)
    return table(
        shown,
        [
            ("plot_code", "Plot"),
            ("person_code", "Performer"),
            ("harness_code", "Harness"),
            ("mass_kg", "Mass kg"),
            ("fit_result", "Fit"),
            ("fit_expires_on", "Fit exp"),
            ("progression", "Progression"),
            ("cue_count", "Cues"),
            ("status", "Status"),
        ],
    )


def _performer_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_performer(
        ctx.conn,
        ctx.require_actor(),
        plot_code=args.plot,
        person_code=args.person,
        harness_code=args.harness,
        weight_kg_x10=args.weight_kg_x10,
        costume_allowance_kg_x10=args.costume_allowance_kg_x10,
        fit_checked_on=args.fit_checked_on,
        fit_result=args.fit_result,
        fit_checked_by=args.fit_checked_by,
        notes=args.notes,
    )
    return Result(
        data,
        f"{data['person_code']} flies in {data['plot_code']} on harness"
        f" {data['harness_code']} at {_kg(data['flying_mass_kg_x10'])} kg"
        f" flying mass; fit {data['fit_result']}, expires {data['fit_expires_on']}.",
    )


def _performer_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_performers(
        ctx.conn, plot_code=args.plot, person_code=args.person, status=args.status
    )
    return Result(rows, _performer_table(rows))


def _fit_check(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.record_fit_check(
        ctx.conn,
        ctx.require_actor(),
        args.plot,
        args.person,
        weight_kg_x10=args.weight_kg_x10,
        costume_allowance_kg_x10=args.costume_allowance_kg_x10,
        fit_checked_on=args.fit_checked_on,
        fit_result=args.fit_result,
        fit_checked_by=args.fit_checked_by,
    )
    return Result(
        data,
        f"Fit check for {data['person_code']} in {data['plot_code']}:"
        f" {data['fit_result']} on {data['fit_checked_on']}, flying mass"
        f" {_kg(data['flying_mass_kg_x10'])} kg.",
    )


def _performer_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.withdraw_performer(ctx.conn, ctx.require_actor(), args.plot, args.person)
    return Result(data, f"{data['person_code']} withdrawn from {data['plot_code']}.")


def _cue_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_cue(
        ctx.conn,
        ctx.require_actor(),
        plot_code=args.plot,
        person_code=args.person,
        system_code=args.system,
        sequence=args.sequence,
        description=args.description,
        travel_m_x10=args.travel_m_x10,
        height_m_x10=args.height_m_x10,
        peak_speed_m_s_x100=args.peak_speed_m_s_x100,
        ramp_seconds_x10=args.ramp_seconds_x10,
        duration_seconds=args.duration_seconds,
        start_offset_seconds=args.start_offset_seconds,
        notes=args.notes,
    )
    return Result(
        data,
        f"Cue {data['sequence']} in {data['plot_code']}: {data['performer_code']}"
        f" on {data['system_code']}, dynamic load"
        f" {_kg(data['dynamic_load_kg_x10'])} kg, required rating"
        f" {_kg(data['required_rating_kg_x10'])} kg against weakest link"
        f" {data['weakest_link']} at {_kg(data['weakest_rating_kg_x10'])} kg"
        f" ({int(data['utilisation_bp']) / 100:.2f}%).",
    )


def _cue_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_cues(
        ctx.conn, plot_code=args.plot, system_code=args.system, person_code=args.person
    )
    return Result(rows, _cue_table(rows))


def _cue_rig(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.rig_cue_hardware(
        ctx.conn,
        ctx.require_actor(),
        plot_code=args.plot,
        sequence=args.sequence,
        hardware_code=args.hardware,
        role=args.role,
    )
    return Result(
        data,
        f"{args.hardware.upper()} rigged as {args.role} into cue"
        f" {data['sequence']} of {data['plot_code']}; weakest link now"
        f" {data['weakest_link']} at {_kg(data['weakest_rating_kg_x10'])} kg"
        f" ({int(data['utilisation_bp']) / 100:.2f}% utilised).",
    )


def _signoff_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["height_m"] = f"{int(row['height_m_x10']) / 10:.1f}"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Sign-off"),
            ("plot_code", "Plot"),
            ("performer_code", "Performer"),
            ("stage", "Stage"),
            ("result", "Result"),
            ("height_m", "Height m"),
            ("signed_on", "Signed"),
            ("signed_by", "Signed by"),
        ],
    )


def _signoff_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_signoff(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plot_code=args.plot,
        person_code=args.person,
        stage=args.stage,
        result=args.result,
        height_m_x10=args.height_m_x10,
        signed_on=args.signed_on,
        signed_by_code=args.signed_by,
        notes=args.notes,
    )
    return Result(
        data,
        f"{data['performer_code']} {data['stage']} sign-off {data['result']}"
        f" in {data['plot_code']} at {int(data['height_m_x10']) / 10:.1f} m,"
        f" signed by {data['signed_by']} ({data['code']}).",
    )


def _signoff_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_signoffs(
        ctx.conn, plot_code=args.plot, person_code=args.person, stage=args.stage
    )
    return Result(rows, _signoff_table(rows))


def _check_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Check"),
            ("plot_code", "Plot"),
            ("performance_id", "Perf"),
            ("kind", "Kind"),
            ("result", "Result"),
            ("checked_at", "Checked"),
            ("checked_by", "Checked by"),
        ],
    )


def _check_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_check(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plot_code=args.plot,
        kind=args.kind,
        result=args.result,
        checked_at=args.checked_at,
        checked_by=args.checked_by,
        performance_id=args.performance,
        notes=args.notes,
    )
    text = f"Check {data['code']} ({data['kind']}) {data['result']}" f" for {data['plot_code']}."
    if data["plots_unapproved"]:
        text += f" Approval dropped for {', '.join(data['plots_unapproved'])}."
    return Result(data, text)


def _check_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_checks(
        ctx.conn,
        plot_code=args.plot,
        performance_id=args.performance,
        kind=args.kind,
        result=args.result,
    )
    return Result(rows, _check_table(rows))


def _flights_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"operator_fee_cents": "fee"}),
        [
            ("code", "Record"),
            ("plot_code", "Plot"),
            ("production_code", "Production"),
            ("performance_id", "Perf"),
            ("flights_count", "Flights"),
            ("fee", "Operator fee"),
            ("recorded_on", "Recorded"),
        ],
    )


def _flights_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.record_flights(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plot_code=args.plot,
        performance_id=args.performance,
        flights_count=args.flights_count,
        operator_fee_cents=parse_cents(args.operator_fee, "operator_fee"),
        recorded_on=args.recorded_on,
        notes=args.notes,
    )
    cycles = ", ".join(f"{code} +{count}" for code, count in sorted(data["cycles_added"].items()))
    return Result(
        data,
        f"Flights {data['code']}: {data['plot_code']} flown"
        f" {data['flights_count']} time(s) at performance"
        f" #{data['performance_id']}, operator fee"
        f" {format_cents(int(data['operator_fee_cents']))}; cycles {cycles}.",
    )


def _flights_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_flights(
        ctx.conn,
        plot_code=args.plot,
        production_code=args.production,
        performance_id=args.performance,
    )
    return Result(rows, _flights_table(rows))


def _flight_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.flight_report(ctx.conn, production_code=args.production)
    lines = [
        table(
            money_rows(data["plots"], {"operator_fee_cents": "fees"}),
            [
                ("code", "Plot"),
                ("performances", "Perfs"),
                ("flights_count", "Flights"),
                ("fees", "Operator fees"),
            ],
        ),
        f"Total {data['total_flights']} flight(s) over"
        f" {data['performance_count']} performance(s), operator fees"
        f" {format_cents(int(data['total_operator_fee_cents']))}.",
    ]
    return Result(data, "\n".join(lines))


def _load_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.cue_load_report(ctx.conn, plot_code=args.plot)
    shown = []
    for row in data["cues"]:
        item = dict(row)
        item["mass_kg"] = _kg(row["flying_mass_kg_x10"])
        item["dynamic_kg"] = _kg(row["dynamic_load_kg_x10"])
        item["required_kg"] = _kg(row["required_rating_kg_x10"])
        item["weakest_kg"] = _kg(row["weakest_rating_kg_x10"])
        item["allowable_kg"] = _kg(row["allowable_load_kg_x10"])
        item["util"] = f"{int(row['utilisation_bp']) / 100:.2f}%"
        shown.append(item)
    lines = [
        table(
            shown,
            [
                ("plot_code", "Plot"),
                ("sequence", "Seq"),
                ("performer_code", "Performer"),
                ("mass_kg", "Mass kg"),
                ("dynamic_kg", "Dynamic kg"),
                ("required_kg", "Req kg"),
                ("weakest_link", "Weakest link"),
                ("weakest_kg", "Weak kg"),
                ("allowable_kg", "Allow kg"),
                ("util", "Util"),
                ("load_ok", "Load ok"),
            ],
        ),
        f"{data['cue_count']} cue(s), {data['overloaded_count']} overloaded,"
        f" {data['near_limit_count']} near the limit, peak utilisation"
        f" {int(data['peak_utilisation_bp']) / 100:.2f}%.",
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["overloaded_count"] else 0)


def _inspection_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.inspection_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = data["attention"] + data["due_soon"]
    lines = [
        table(
            rows,
            [
                ("asset_kind", "Asset kind"),
                ("code", "Asset"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("inspection_due_on", "Due"),
                ("days_until_due", "Days"),
                ("state", "State"),
            ],
        ),
        f"{data['attention_count']} inspection(s) overdue,"
        f" {data['due_soon_count']} due within {data['within_days']} day(s)"
        f" of {data['as_of']}.",
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)


def _harness_life(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.harness_life_report(ctx.conn, as_of=args.as_of)
    shown = []
    for row in data["harnesses"]:
        item = dict(row)
        item["age_life"] = f"{int(row['age_life_bp']) / 100:.2f}%"
        item["cycle_life"] = f"{int(row['cycle_life_bp']) / 100:.2f}%"
        item["cycles"] = f"{row['cycles_used']}/{row['max_cycles']}"
        shown.append(item)
    lines = [
        table(
            shown,
            [
                ("code", "Harness"),
                ("serial", "Serial"),
                ("size_label", "Size"),
                ("retires_on", "Retires"),
                ("age_life", "Age life"),
                ("cycles", "Cycles"),
                ("cycle_life", "Cycle life"),
                ("inspection_expires_on", "Insp exp"),
                ("life_state", "Life"),
                ("status", "Status"),
            ],
        ),
        f"{data['harness_count']} harness(es), {data['attention_count']} at"
        f" the end of life or inspection, {data['near_limit_count']} near"
        f" the limit, as of {data['as_of']}.",
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Incident"),
            ("plot_code", "Plot"),
            ("asset_kind", "Asset kind"),
            ("asset_code", "Asset"),
            ("severity", "Severity"),
            ("reported_by", "Reported by"),
            ("status", "Status"),
            ("resolved_by", "Resolved by"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plot_code=args.plot,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        reported_by=args.reported_by,
        severity=args.severity,
        description=args.description,
        notes=args.notes,
    )
    text = f"Incident {data['code']} ({data['severity']}) opened."
    if data["quarantined"]:
        text += f" Hardware {data['asset_code']} quarantined."
    if data["plots_unapproved"]:
        text += f" Approval dropped for {', '.join(data['plots_unapproved'])}."
    return Result(data, text)


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_incidents(
        ctx.conn,
        plot_code=args.plot,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        status=args.status,
        severity=args.severity,
    )
    return Result(rows, _incident_table(rows))


def _incident_review(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.review_incident(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Incident {data['code']} under review.")


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.resolve_incident(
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
            ("asset_kind", "Asset kind"),
            ("asset_code", "Asset"),
            ("kind", "Kind"),
            ("scheduled_on", "Scheduled"),
            ("completed_on", "Completed"),
            ("cost", "Cost"),
            ("technician", "Technician"),
            ("status", "Status"),
        ],
    )


def _maintenance_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.add_maintenance(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        technician=args.technician,
        notes=args.notes,
    )
    return Result(
        data,
        f"Maintenance {data['code']} ({data['kind']}) scheduled"
        f" {data['scheduled_on']} for {data['asset_kind']} {data['asset_code']}.",
    )


def _maintenance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_maintenance(
        ctx.conn,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        kind=args.kind,
        status=args.status,
    )
    return Result(rows, _maintenance_table(rows))


def _maintenance_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.start_maintenance(ctx.conn, ctx.require_actor(), args.code)
    text = f"Maintenance {data['code']} started."
    if data["asset_downed"]:
        text += f" {str(data['asset_kind']).capitalize()} {data['asset_code']} is in maintenance."
    if data["plots_unapproved"]:
        text += f" Approval dropped for {', '.join(data['plots_unapproved'])}."
    return Result(data, text)


def _maintenance_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.complete_maintenance(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        completed_on=args.completed_on,
        cost_cents=parse_cents(args.cost, "cost"),
        next_inspection_on=args.next_inspection_on,
    )
    text = (
        f"Maintenance {data['code']} completed {data['completed_on']} at"
        f" {format_cents(int(data['cost_cents']))}."
    )
    if data["asset_released"]:
        text += f" {str(data['asset_kind']).capitalize()} {data['asset_code']} is active again."
    return Result(data, text)


def _maintenance_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.cancel_maintenance(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Maintenance {data['code']} cancelled.")


def _hire_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"fee_cents": "fee", "deposit_cents": "deposit"}),
        [
            ("code", "Hire"),
            ("asset_kind", "Asset kind"),
            ("asset_code", "Asset"),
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
    data = flying.add_hire(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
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
        f"Hire {data['code']}: {data['asset_kind']} {data['asset_code']}"
        f" to {data['hirer']} {data['starts_on']} to {data['ends_on']}, fee"
        f" {format_cents(int(data['fee_cents']))}.",
    )


def _hire_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = flying.list_hires(
        ctx.conn, asset_kind=args.asset_kind, asset_code=args.asset, status=args.status
    )
    return Result(rows, _hire_table(rows))


def _hire_out(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.hire_out(ctx.conn, ctx.require_actor(), args.code)
    text = f"Hire {data['code']} out with {data['asset_kind']} {data['asset_code']}."
    if data["plots_unapproved"]:
        text += f" Approval dropped for {', '.join(data['plots_unapproved'])}."
    return Result(data, text)


def _hire_return(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.hire_return(
        ctx.conn, ctx.require_actor(), args.code, condition_in=args.condition_in
    )
    text = (
        f"Hire {data['code']} returned; {data['asset_kind']} {data['asset_code']}"
        f" condition in: {data['condition_in']}."
    )
    if data["incident_code"]:
        text += f" Incident {data['incident_code']} opened."
    return Result(data, text)


def _hire_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.hire_cancel(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} cancelled.")


def _gate_lines(data: dict[str, Any], heading: str) -> list[str]:
    lines = [heading]
    if data["performers"]:
        lines.append(
            table(
                [{**row, "mass_kg": _kg(row["flying_mass_kg_x10"])} for row in data["performers"]],
                [
                    ("person_code", "Performer"),
                    ("harness_code", "Harness"),
                    ("mass_kg", "Mass kg"),
                    ("fit_result", "Fit"),
                    ("fit_expires_on", "Fit exp"),
                    ("progression", "Progression"),
                    ("cue_count", "Cues"),
                ],
            )
        )
    if data["cues"]:
        lines.append(
            table(
                [
                    {
                        **cue,
                        "dynamic_kg": _kg(cue["dynamic_load_kg_x10"]),
                        "required_kg": _kg(cue["required_rating_kg_x10"]),
                        "weakest_kg": _kg(cue["weakest_rating_kg_x10"]),
                        "util": f"{int(cue['utilisation_bp']) / 100:.2f}%",
                    }
                    for cue in data["cues"]
                ],
                [
                    ("sequence", "Seq"),
                    ("performer_code", "Performer"),
                    ("system_code", "System"),
                    ("dynamic_kg", "Dynamic kg"),
                    ("required_kg", "Req kg"),
                    ("weakest_link", "Weakest link"),
                    ("weakest_kg", "Weak kg"),
                    ("util", "Util"),
                    ("load_ok", "Load ok"),
                ],
            )
        )
    lines.append(
        f"Peak dynamic load {_kg(data['peak_dynamic_load_kg_x10'])} kg, peak"
        f" utilisation {int(data['peak_utilisation_bp']) / 100:.2f}% at safety"
        f" factor {int(data['safety_factor_x10']) / 10:.1f}."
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
    data = flying.readiness(ctx.conn, args.plot, as_of=args.as_of)
    heading = (
        f"Flying readiness for {data['plot_code']} ({data['production_code']},"
        f" {data['status']}) as of {data['as_of']}"
    )
    return Result(data, "\n".join(_gate_lines(data, heading)), exit_code=0 if data["ready"] else 1)


def _performance_readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.performance_readiness(ctx.conn, args.plot, args.performance)
    lines = [
        f"Flying readiness for {data['plot_code']} at {data['production_code']}"
        f" performance #{data['performance_id']} at {data['performance_starts_at']}"
        f" (plot {data['plot_status']})",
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


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = flying.digest(ctx.conn, as_of=args.as_of)
    counts = data["asset_counts"]
    plots = data["plot_counts"]
    incidents = data["open_incidents_by_severity"]
    lines = [
        f"Systems: {counts['system']['active']} active,"
        f" {counts['system']['maintenance']} in maintenance,"
        f" {counts['system']['quarantined']} quarantined,"
        f" {counts['system']['retired']} retired;"
        f" hardware: {counts['hardware']['active']} active,"
        f" {counts['hardware']['maintenance']} in maintenance,"
        f" {counts['hardware']['quarantined']} quarantined,"
        f" {counts['hardware']['retired']} retired; live fleet value"
        f" {format_cents(int(data['fleet_value_cents']))}, quarantined"
        f" {format_cents(int(data['value_quarantined_cents']))}.",
        f"Plots: {plots['draft']} draft, {plots['risk_assessed']} risk assessed,"
        f" {plots['approved']} approved, {plots['retired']} retired;"
        f" {data['plots_not_ready_count']} not ready,"
        f" {data['approved_blocked_count']} approved but blocked;"
        f" {data['overloaded_cue_count']} overloaded cue(s).",
        f"Maintenance spend {format_cents(int(data['maintenance_spend_cents']))};"
        f" {data['flights_count']} flight(s) over"
        f" {data['flight_performances']} performance(s) at"
        f" {format_cents(int(data['flight_fee_cents']))} operator fees.",
        f"Open incidents {incidents['low']} low, {incidents['medium']} medium,"
        f" {incidents['high']} high, {incidents['critical']} critical.",
        f"Certifications: {data['expiring_certification_count']} expiring within"
        f" 30 days, {data['expired_certification_count']} expired."
        f" Inspections: {data['inspection_attention_count']} overdue,"
        f" {data['inspection_due_soon_count']} due soon."
        f" Harnesses: {data['harness_attention_count']} need attention,"
        f" {data['harness_near_limit_count']} near the limit.",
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
    for entry in data["plots_not_ready"]:
        lines.append(
            f"Not ready {entry['plot_code']} ({entry['status']}):"
            f" {entry['blocker_count']} blocker(s)."
        )
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)
