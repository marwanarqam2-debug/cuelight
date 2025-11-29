"""CLI commands for stage water effects safety and operation."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import waterfx
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``waterfx`` command group."""
    group = add_group(subparsers, "waterfx", "Stage water effects safety and operation")

    tank = add_command(group, "tank-add", "Register a tank", _tank_add)
    tank.add_argument("code")
    tank.add_argument("name")
    tank.add_argument("capacity_litres", type=int)
    tank.add_argument("--level-litres", type=int, default=0)
    tank.add_argument("--purchase-cost", default="0")
    tank.add_argument("--notes", default="")

    tanks = add_command(group, "tanks", "List tanks", _tank_list)
    tanks.add_argument("--status", choices=waterfx.ASSET_STATUSES)

    tank_show = add_command(group, "tank-show", "Show one tank", _tank_show)
    tank_show.add_argument("code")

    tank_fill = add_command(group, "tank-fill", "Fill a tank", _tank_fill)
    tank_fill.add_argument("code")
    tank_fill.add_argument("litres", type=int)

    tank_drain = add_command(group, "tank-drain", "Drain a tank", _tank_drain)
    tank_drain.add_argument("code")
    tank_drain.add_argument("litres", type=int)

    tank_retire = add_command(group, "tank-retire", "Retire a tank", _tank_retire)
    tank_retire.add_argument("code")

    pump = add_command(group, "pump-add", "Register a pump", _pump_add)
    pump.add_argument("code")
    pump.add_argument("name")
    pump.add_argument("tank")
    pump.add_argument("flow_l_min", type=int)
    pump.add_argument("pressure_bar_x10", type=int)
    pump.add_argument("--purchase-cost", default="0")
    pump.add_argument("--notes", default="")

    pumps = add_command(group, "pumps", "List pumps", _pump_list)
    pumps.add_argument("--status", choices=waterfx.ASSET_STATUSES)
    pumps.add_argument("--tank")

    pump_show = add_command(group, "pump-show", "Show one pump", _pump_show)
    pump_show.add_argument("code")

    pump_retire = add_command(group, "pump-retire", "Retire a pump", _pump_retire)
    pump_retire.add_argument("code")

    operator = add_command(group, "operator-add", "Certify an operator", _operator_add)
    operator.add_argument("code")
    operator.add_argument("person")
    operator.add_argument("role", choices=waterfx.OPERATOR_ROLES)
    operator.add_argument("certified_on")
    operator.add_argument("expires_on")
    operator.add_argument("--notes", default="")

    operators = add_command(group, "operators", "List certifications", _operator_list)
    operators.add_argument("--person")
    operators.add_argument("--role", choices=waterfx.OPERATOR_ROLES)
    operators.add_argument("--status", choices=waterfx.OPERATOR_STATUSES)

    suspend = add_command(group, "operator-suspend", "Suspend a certification", _operator_suspend)
    suspend.add_argument("code")

    reactivate = add_command(
        group, "operator-reactivate", "Reactivate a certification", _operator_reactivate
    )
    reactivate.add_argument("code")
    reactivate.add_argument("as_of")

    plan = add_command(group, "plan-add", "Open a water plan", _plan_add)
    plan.add_argument("code")
    plan.add_argument("production")
    plan.add_argument("title")
    plan.add_argument("--stage-area-m2-x10", type=int, default=1000)
    plan.add_argument("--floor-limit-kg-m2-x10", type=int, default=250)
    plan.add_argument("--drainage-l-min", type=int, default=0)
    plan.add_argument("--refill-cost-cents-per-litre", type=int, default=1)
    plan.add_argument("--operator")
    plan.add_argument("--notes", default="")

    plans = add_command(group, "plans", "List water plans", _plan_list)
    plans.add_argument("--production")
    plans.add_argument("--status", choices=waterfx.PLAN_STATUSES)

    plan_show = add_command(group, "plan-show", "Show one water plan", _plan_show)
    plan_show.add_argument("code")

    plan_operator = add_command(group, "plan-operator", "Name the plan's operator", _plan_operator)
    plan_operator.add_argument("code")
    plan_operator.add_argument("person")
    plan_operator.add_argument("--as-of")

    assess = add_command(group, "plan-assess", "Risk-assess a plan", _plan_assess)
    assess.add_argument("code")
    assess.add_argument("as_of")

    approve = add_command(group, "plan-approve", "Approve a plan (gate)", _plan_approve)
    approve.add_argument("code")
    approve.add_argument("as_of")
    approve.add_argument("--approver")

    plan_retire = add_command(group, "plan-retire", "Retire a plan", _plan_retire)
    plan_retire.add_argument("code")

    rig = add_command(group, "rig-add", "Add a rig to a plan", _rig_add)
    rig.add_argument("code")
    rig.add_argument("plan")
    rig.add_argument("name")
    rig.add_argument("kind", choices=waterfx.RIG_KINDS)
    rig.add_argument("pump")
    rig.add_argument("tank")
    rig.add_argument("max_flow_l_min", type=int)
    rig.add_argument("--purchase-cost", default="0")
    rig.add_argument("--notes", default="")

    rigs = add_command(group, "rigs", "List rigs", _rig_list)
    rigs.add_argument("--plan")
    rigs.add_argument("--kind", choices=waterfx.RIG_KINDS)
    rigs.add_argument("--status", choices=waterfx.ASSET_STATUSES)
    rigs.add_argument("--pump")
    rigs.add_argument("--tank")

    rig_show = add_command(group, "rig-show", "Show one rig", _rig_show)
    rig_show.add_argument("code")

    rig_retire = add_command(group, "rig-retire", "Retire a rig", _rig_retire)
    rig_retire.add_argument("code")

    cue = add_command(group, "cue-add", "Add a cue to a plan", _cue_add)
    cue.add_argument("plan")
    cue.add_argument("rig")
    cue.add_argument("sequence", type=int)
    cue.add_argument("description")
    cue.add_argument("flow_l_min", type=int)
    cue.add_argument("duration_seconds", type=int)
    cue.add_argument("--start-offset-seconds", type=int, default=0)
    cue.add_argument("--notes", default="")

    cues = add_command(group, "cues", "List cues", _cue_list)
    cues.add_argument("--plan")
    cues.add_argument("--rig")

    quality = add_command(group, "quality-add", "Record a quality test", _quality_add)
    quality.add_argument("code")
    quality.add_argument("tank")
    quality.add_argument("tested_on")
    quality.add_argument("tested_by")
    quality.add_argument("cfu_per_litre", type=int)
    quality.add_argument("temperature_c_x10", type=int)
    quality.add_argument("--valid-days", type=int, default=waterfx.QUALITY_INTERVAL_DAYS)
    quality.add_argument("--lab", default="")
    quality.add_argument("--notes", default="")

    quality_list = add_command(group, "quality", "List quality tests", _quality_list)
    quality_list.add_argument("--tank")

    quality_report = add_command(group, "quality-report", "Water-quality report", _quality_report)
    quality_report.add_argument("as_of")
    quality_report.add_argument("--within-days", type=int, default=waterfx.QUALITY_WARNING_DAYS)

    dosing = add_command(group, "dosing-add", "Log a chemical dose", _dosing_add)
    dosing.add_argument("code")
    dosing.add_argument("tank")
    dosing.add_argument("chemical", choices=waterfx.CHEMICALS)
    dosing.add_argument("dose_ml", type=int)
    dosing.add_argument("dosed_on")
    dosing.add_argument("dosed_by")
    dosing.add_argument("--cost", default="0")
    dosing.add_argument("--notes", default="")

    dosing_list = add_command(group, "dosing", "List dosing logs", _dosing_list)
    dosing_list.add_argument("--tank")
    dosing_list.add_argument("--chemical", choices=waterfx.CHEMICALS)

    check = add_command(group, "check-add", "Record a pre-show check", _check_add)
    check.add_argument("code")
    check.add_argument("plan")
    check.add_argument("kind", choices=waterfx.CHECK_KINDS)
    check.add_argument("result", choices=waterfx.CHECK_RESULTS)
    check.add_argument("checked_at")
    check.add_argument("checked_by")
    check.add_argument("--performance", type=int)
    check.add_argument("--notes", default="")

    checks = add_command(group, "checks", "List checks", _check_list)
    checks.add_argument("--plan")
    checks.add_argument("--performance", type=int)
    checks.add_argument("--kind", choices=waterfx.CHECK_KINDS)
    checks.add_argument("--result", choices=waterfx.CHECK_RESULTS)

    usage = add_command(group, "usage-add", "Record performance usage", _usage_add)
    usage.add_argument("code")
    usage.add_argument("plan")
    usage.add_argument("performance", type=int)
    usage.add_argument("tank")
    usage.add_argument("litres_used", type=int)
    usage.add_argument("recorded_on")
    usage.add_argument("--notes", default="")

    usage_list = add_command(group, "usage", "List usage records", _usage_list)
    usage_list.add_argument("--plan")
    usage_list.add_argument("--production")
    usage_list.add_argument("--performance", type=int)
    usage_list.add_argument("--tank")

    usage_report = add_command(group, "usage-report", "Usage and refill report", _usage_report)
    usage_report.add_argument("--plan")
    usage_report.add_argument("--production")

    incident = add_command(group, "incident-add", "Report an incident", _incident_add)
    incident.add_argument("code")
    incident.add_argument("reported_by")
    incident.add_argument("severity", choices=waterfx.INCIDENT_SEVERITIES)
    incident.add_argument("description")
    incident.add_argument("--plan")
    incident.add_argument("--asset-kind", choices=waterfx.ASSET_KINDS)
    incident.add_argument("--asset")
    incident.add_argument("--notes", default="")

    incidents = add_command(group, "incidents", "List incidents", _incident_list)
    incidents.add_argument("--plan")
    incidents.add_argument("--asset-kind", choices=waterfx.ASSET_KINDS)
    incidents.add_argument("--asset")
    incidents.add_argument("--status", choices=waterfx.INCIDENT_STATUSES)
    incidents.add_argument("--severity", choices=waterfx.INCIDENT_SEVERITIES)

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
    maintenance.add_argument("asset_kind", choices=waterfx.ASSET_KINDS)
    maintenance.add_argument("asset")
    maintenance.add_argument("kind", choices=waterfx.MAINTENANCE_KINDS)
    maintenance.add_argument("scheduled_on")
    maintenance.add_argument("--cost", default="0")
    maintenance.add_argument("--technician", default="")
    maintenance.add_argument("--notes", default="")

    maintenance_list = add_command(group, "maintenance", "List maintenance", _maintenance_list)
    maintenance_list.add_argument("--asset-kind", choices=waterfx.ASSET_KINDS)
    maintenance_list.add_argument("--asset")
    maintenance_list.add_argument("--status", choices=waterfx.MAINTENANCE_STATUSES)
    maintenance_list.add_argument("--kind", choices=waterfx.MAINTENANCE_KINDS)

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

    hire = add_command(group, "hire-add", "Book an asset hire", _hire_add)
    hire.add_argument("code")
    hire.add_argument("asset_kind", choices=waterfx.ASSET_KINDS)
    hire.add_argument("asset")
    hire.add_argument("hirer")
    hire.add_argument("starts_on")
    hire.add_argument("ends_on")
    hire.add_argument("--fee", default="0")
    hire.add_argument("--deposit", default="0")
    hire.add_argument("--condition-out", choices=waterfx.HIRE_CONDITIONS, default="good")
    hire.add_argument("--notes", default="")

    hires = add_command(group, "hires", "List hires", _hire_list)
    hires.add_argument("--asset-kind", choices=waterfx.ASSET_KINDS)
    hires.add_argument("--asset")
    hires.add_argument("--status", choices=waterfx.HIRE_STATUSES)

    hire_out = add_command(group, "hire-out", "Send a hire out", _hire_out)
    hire_out.add_argument("code")

    hire_return = add_command(group, "hire-return", "Take a hire back", _hire_return)
    hire_return.add_argument("code")
    hire_return.add_argument("condition_in", choices=waterfx.HIRE_CONDITIONS)

    hire_cancel = add_command(group, "hire-cancel", "Cancel a hire", _hire_cancel)
    hire_cancel.add_argument("code")

    readiness = add_command(group, "readiness", "Approval gate for one plan", _readiness)
    readiness.add_argument("plan")
    readiness.add_argument("as_of")

    performance = add_command(
        group,
        "performance-readiness",
        "Readiness for one performance",
        _performance_readiness,
    )
    performance.add_argument("plan")
    performance.add_argument("performance", type=int)

    digest = add_command(group, "digest", "Water effects digest", _digest)
    digest.add_argument("as_of")


def _tank_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Tank"),
            ("name", "Name"),
            ("capacity_litres", "Capacity L"),
            ("level_litres", "Level L"),
            ("available_litres", "Avail L"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("latest_quality_expires_on", "Quality exp"),
            ("open_incident_count", "Open inc"),
            ("status", "Status"),
        ],
    )


def _tank_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_tank(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        capacity_litres=args.capacity_litres,
        level_litres=args.level_litres,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Tank {data['code']} ({data['name']}) registered active at"
        f" {data['level_litres']} of {data['capacity_litres']} litres;"
        f" {data['available_litres']} litres available above the reserve.",
    )


def _tank_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_tanks(ctx.conn, status=args.status)
    return Result(rows, _tank_table(rows))


def _tank_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.get_tank(ctx.conn, args.code)
    lines = [
        _tank_table([data]),
        f"Reserve {data['reserve_litres']} litres, usable capacity"
        f" {data['usable_capacity_litres']} litres; maintenance spend"
        f" {format_cents(int(data['maintenance_cost_cents']))}, dosing spend"
        f" {format_cents(int(data['dosing_cost_cents']))}; latest quality test"
        f" {data['latest_quality_test_code'] or 'none'}"
        f" ({data['latest_cfu_per_litre']} cfu/L,"
        f" expires {data['latest_quality_expires_on'] or '-'});"
        f" {data['open_incident_count']} open incident(s).",
    ]
    return Result(data, "\n".join(lines))


def _tank_fill(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.fill_tank(ctx.conn, ctx.require_actor(), args.code, litres=args.litres)
    return Result(
        data,
        f"Tank {data['code']} filled by {args.litres} litres to"
        f" {data['level_litres']} of {data['capacity_litres']} litres.",
    )


def _tank_drain(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.drain_tank(ctx.conn, ctx.require_actor(), args.code, litres=args.litres)
    return Result(
        data,
        f"Tank {data['code']} drained by {args.litres} litres to"
        f" {data['level_litres']} of {data['capacity_litres']} litres.",
    )


def _tank_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.retire_tank(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Tank {data['code']} retired.")


def _pump_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["pressure_bar"] = f"{int(row['pressure_bar_x10']) / 10:.1f}"
        shown.append(item)
    return table(
        money_rows(shown, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Pump"),
            ("name", "Name"),
            ("tank_code", "Tank"),
            ("flow_l_min", "Flow L/min"),
            ("pressure_bar", "Bar"),
            ("rig_count", "Rigs"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("open_incident_count", "Open inc"),
            ("status", "Status"),
        ],
    )


def _pump_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_pump(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        tank_code=args.tank,
        flow_l_min=args.flow_l_min,
        pressure_bar_x10=args.pressure_bar_x10,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Pump {data['code']} ({data['name']}) registered active on tank"
        f" {data['tank_code']}: {data['flow_l_min']} L/min at"
        f" {int(data['pressure_bar_x10']) / 10:.1f} bar.",
    )


def _pump_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_pumps(ctx.conn, status=args.status, tank_code=args.tank)
    return Result(rows, _pump_table(rows))


def _pump_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.get_pump(ctx.conn, args.code)
    return Result(data, _pump_table([data]))


def _pump_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.retire_pump(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Pump {data['code']} retired.")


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
    data = waterfx.add_operator(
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
    rows = waterfx.list_operators(
        ctx.conn, person_code=args.person, role=args.role, status=args.status
    )
    return Result(rows, _operator_table(rows))


def _operator_suspend(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.suspend_operator(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Certification {data['code']} suspended.")


def _operator_reactivate(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.reactivate_operator(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Certification {data['code']} active again.")


def _plan_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["area_m2"] = f"{int(row['stage_area_m2_x10']) / 10:.1f}"
        item["floor_limit"] = f"{int(row['floor_limit_kg_m2_x10']) / 10:.1f}"
        item["peak_litres"] = f"{int(row['peak_standing_ml']) / 1000:.1f}"
        item["floor_load"] = f"{int(row['floor_load_kg_m2_x100']) / 100:.2f}"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Plan"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("operator_code", "Operator"),
            ("area_m2", "Area m2"),
            ("floor_limit", "Limit kg/m2"),
            ("drainage_l_min", "Drain L/min"),
            ("rig_count", "Rigs"),
            ("cue_count", "Cues"),
            ("peak_litres", "Peak L"),
            ("floor_load", "Load kg/m2"),
            ("open_incident_count", "Open inc"),
            ("approved_by", "Approved by"),
            ("status", "Status"),
        ],
    )


def _rig_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Rig"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("plan_code", "Plan"),
            ("pump_code", "Pump"),
            ("tank_code", "Tank"),
            ("max_flow_l_min", "Max L/min"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("status", "Status"),
        ],
    )


def _cue_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["volume_l"] = f"{int(row['volume_ml']) / 1000:.1f}"
        shown.append(item)
    return table(
        shown,
        [
            ("plan_code", "Plan"),
            ("sequence", "Seq"),
            ("rig_code", "Rig"),
            ("description", "Description"),
            ("flow_l_min", "L/min"),
            ("duration_seconds", "Seconds"),
            ("start_offset_seconds", "Start s"),
            ("volume_l", "Volume L"),
        ],
    )


def _plan_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_plan(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        title=args.title,
        stage_area_m2_x10=args.stage_area_m2_x10,
        floor_limit_kg_m2_x10=args.floor_limit_kg_m2_x10,
        drainage_l_min=args.drainage_l_min,
        refill_cost_cents_per_litre=args.refill_cost_cents_per_litre,
        operator_code=args.operator,
        notes=args.notes,
    )
    return Result(
        data,
        f"Water plan {data['code']} ({data['title']}) opened in draft"
        f" for {data['production_code']}.",
    )


def _plan_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_plans(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _plan_table(rows))


def _plan_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.get_plan(ctx.conn, args.code)
    lines = [_plan_table([data])]
    if data["rigs"]:
        lines += ["", _rig_table(data["rigs"])]
    if data["cues"]:
        lines += ["", _cue_table(data["cues"])]
    lines.append(
        f"Total cue volume {int(data['total_volume_ml']) / 1000:.1f} litres;"
        f" peak standing {int(data['peak_standing_ml']) / 1000:.1f} litres at"
        f" {data['peak_at_seconds']}s, floor load"
        f" {int(data['floor_load_kg_m2_x100']) / 100:.2f} kg/m2, depth"
        f" {int(data['depth_mm_x100']) / 100:.2f} mm; usage so far"
        f" {data['usage_litres']} litres at"
        f" {format_cents(int(data['usage_cost_cents']))}."
    )
    return Result(data, "\n".join(lines))


def _plan_operator(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.set_plan_operator(
        ctx.conn, ctx.require_actor(), args.code, args.person, as_of=args.as_of
    )
    return Result(data, f"{data['operator_code']} is operator of water plan {data['code']}.")


def _plan_assess(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.assess_plan(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Water plan {data['code']} risk assessed as of {args.as_of}.")


def _plan_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.approve_plan(
        ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of, approver=args.approver
    )
    return Result(
        data, f"Water plan {data['code']} approved by {data['approved_by']} as of {args.as_of}."
    )


def _plan_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.retire_plan(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Water plan {data['code']} retired.")


def _rig_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_rig(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plan_code=args.plan,
        name=args.name,
        kind=args.kind,
        pump_code=args.pump,
        tank_code=args.tank,
        max_flow_l_min=args.max_flow_l_min,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Rig {data['code']} ({data['kind']}) added to plan {data['plan_code']},"
        f" fed by pump {data['pump_code']} from tank {data['tank_code']}"
        f" at up to {data['max_flow_l_min']} L/min.",
    )


def _rig_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_rigs(
        ctx.conn,
        plan_code=args.plan,
        kind=args.kind,
        status=args.status,
        pump_code=args.pump,
        tank_code=args.tank,
    )
    return Result(rows, _rig_table(rows))


def _rig_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.get_rig(ctx.conn, args.code)
    return Result(data, _rig_table([data]))


def _rig_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.retire_rig(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Rig {data['code']} retired.")


def _cue_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_cue(
        ctx.conn,
        ctx.require_actor(),
        plan_code=args.plan,
        rig_code=args.rig,
        sequence=args.sequence,
        description=args.description,
        flow_l_min=args.flow_l_min,
        duration_seconds=args.duration_seconds,
        start_offset_seconds=args.start_offset_seconds,
        notes=args.notes,
    )
    return Result(
        data,
        f"Cue {data['sequence']} on {data['plan_code']}: {data['rig_code']}"
        f" at {data['flow_l_min']} L/min for {data['duration_seconds']}s"
        f" from {data['start_offset_seconds']}s"
        f" ({int(data['volume_ml']) / 1000:.1f} litres).",
    )


def _cue_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_cues(ctx.conn, plan_code=args.plan, rig_code=args.rig)
    return Result(rows, _cue_table(rows))


def _quality_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["temperature_c"] = f"{int(row['temperature_c_x10']) / 10:.1f}"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Test"),
            ("tank_code", "Tank"),
            ("tested_on", "Tested"),
            ("expires_on", "Expires"),
            ("tested_by", "By"),
            ("cfu_per_litre", "cfu/L"),
            ("cfu_state", "cfu state"),
            ("temperature_c", "Temp C"),
            ("temperature_state", "Temp state"),
            ("passed", "Passed"),
        ],
    )


def _quality_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_quality_test(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        tank_code=args.tank,
        tested_on=args.tested_on,
        tested_by=args.tested_by,
        cfu_per_litre=args.cfu_per_litre,
        temperature_c_x10=args.temperature_c_x10,
        valid_days=args.valid_days,
        lab=args.lab,
        notes=args.notes,
    )
    text = (
        f"Quality test {data['code']} on tank {data['tank_code']}:"
        f" {data['cfu_per_litre']} cfu/L at"
        f" {int(data['temperature_c_x10']) / 10:.1f} C --"
        f" {'PASS' if data['passed'] else 'FAIL'}, expires {data['expires_on']}."
    )
    if data["dropped_plans"]:
        text += f" Dropped to risk_assessed: {', '.join(data['dropped_plans'])}."
    return Result(data, text)


def _quality_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_quality_tests(ctx.conn, tank_code=args.tank)
    return Result(rows, _quality_table(rows))


def _quality_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.quality_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = data["attention"] + data["due_soon"]
    shown = []
    for row in rows:
        item = dict(row)
        temperature = row["temperature_c_x10"]
        item["temperature_c"] = f"{int(temperature) / 10:.1f}" if temperature is not None else None
        shown.append(item)
    text = table(
        shown,
        [
            ("tank_code", "Tank"),
            ("status", "Tank state"),
            ("latest_test_code", "Latest test"),
            ("tested_on", "Tested"),
            ("expires_on", "Expires"),
            ("cfu_per_litre", "cfu/L"),
            ("temperature_c", "Temp C"),
            ("days_overdue", "Days overdue"),
            ("days_until_expiry", "Days left"),
            ("state", "Quality"),
        ],
    )
    text += (
        f"\n{data['attention_count']} tank(s) need attention,"
        f" {data['due_soon_count']} due within {data['within_days']} day(s)"
        f" of {data['as_of']}."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)


def _dosing_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["ppm"] = f"{int(row['concentration_ppm_x100']) / 100:.2f}"
        shown.append(item)
    return table(
        money_rows(shown, {"cost_cents": "cost"}),
        [
            ("code", "Dose"),
            ("tank_code", "Tank"),
            ("chemical", "Chemical"),
            ("dose_ml", "Dose ml"),
            ("tank_volume_litres", "Tank L"),
            ("ppm", "ppm"),
            ("band_state", "Band"),
            ("dosed_on", "Dosed"),
            ("dosed_by", "By"),
            ("cost", "Cost"),
        ],
    )


def _dosing_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_dosing(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        tank_code=args.tank,
        chemical=args.chemical,
        dose_ml=args.dose_ml,
        dosed_on=args.dosed_on,
        dosed_by=args.dosed_by,
        cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Dose {data['code']}: {data['dose_ml']} ml {data['chemical']} into tank"
        f" {data['tank_code']} ({data['tank_volume_litres']} litres) ="
        f" {int(data['concentration_ppm_x100']) / 100:.2f} ppm"
        f" ({str(data['band_state']).replace('_', ' ')}),"
        f" {format_cents(int(data['cost_cents']))}.",
    )


def _dosing_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_dosing(ctx.conn, tank_code=args.tank, chemical=args.chemical)
    return Result(rows, _dosing_table(rows))


def _check_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Check"),
            ("plan_code", "Plan"),
            ("performance_id", "Perf"),
            ("kind", "Kind"),
            ("result", "Result"),
            ("checked_at", "Checked"),
            ("checked_by", "By"),
        ],
    )


def _check_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_check(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plan_code=args.plan,
        kind=args.kind,
        result=args.result,
        checked_at=args.checked_at,
        checked_by=args.checked_by,
        performance_id=args.performance,
        notes=args.notes,
    )
    text = f"Check {data['code']} ({data['kind']}): {data['result']}."
    if data["dropped_approval"]:
        text += f" Plan {data['plan_code']} dropped to risk_assessed."
    return Result(data, text)


def _check_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_checks(
        ctx.conn,
        plan_code=args.plan,
        performance_id=args.performance,
        kind=args.kind,
        result=args.result,
    )
    return Result(rows, _check_table(rows))


def _usage_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"refill_cost_cents": "refill"}),
        [
            ("code", "Usage"),
            ("plan_code", "Plan"),
            ("production_code", "Production"),
            ("performance_id", "Perf"),
            ("performance_starts_at", "Starts"),
            ("tank_code", "Tank"),
            ("litres_used", "Litres"),
            ("refill", "Refill cost"),
            ("tank_level_after_litres", "Tank after L"),
            ("recorded_on", "Recorded"),
        ],
    )


def _usage_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.record_usage(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plan_code=args.plan,
        performance_id=args.performance,
        tank_code=args.tank,
        litres_used=args.litres_used,
        recorded_on=args.recorded_on,
        notes=args.notes,
    )
    return Result(
        data,
        f"Usage {data['code']}: {data['litres_used']} litres from tank"
        f" {data['tank_code']} at performance #{data['performance_id']},"
        f" refill {format_cents(int(data['refill_cost_cents']))}; tank at"
        f" {data['tank_level_after_litres']} litres.",
    )


def _usage_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_usage(
        ctx.conn,
        plan_code=args.plan,
        production_code=args.production,
        performance_id=args.performance,
        tank_code=args.tank,
    )
    return Result(rows, _usage_table(rows))


def _usage_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.usage_report(ctx.conn, plan_code=args.plan, production_code=args.production)
    lines = [_usage_table(data["usage"])]
    for entry in data["by_production"]:
        lines.append(
            f"{entry['code']}: {entry['litres_used']} litres over"
            f" {entry['performances']} performance(s), refill"
            f" {format_cents(int(entry['refill_cost_cents']))}."
        )
    lines.append(
        f"Total {data['total_litres_used']} litres over"
        f" {data['performance_count']} performance(s), refill"
        f" {format_cents(int(data['total_refill_cost_cents']))}."
    )
    return Result(data, "\n".join(lines))


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Incident"),
            ("plan_code", "Plan"),
            ("asset_kind", "Asset kind"),
            ("asset_code", "Asset"),
            ("severity", "Severity"),
            ("reported_by", "Reported by"),
            ("description", "Description"),
            ("resolved_by", "Resolved by"),
            ("status", "Status"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        reported_by=args.reported_by,
        severity=args.severity,
        description=args.description,
        plan_code=args.plan,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        notes=args.notes,
    )
    text = f"Incident {data['code']} ({data['severity']}) opened."
    if data["dropped_plans"]:
        text += f" Dropped to risk_assessed: {', '.join(data['dropped_plans'])}."
    return Result(data, text)


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_incidents(
        ctx.conn,
        plan_code=args.plan,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        status=args.status,
        severity=args.severity,
    )
    return Result(rows, _incident_table(rows))


def _incident_review(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.review_incident(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Incident {data['code']} under review.")


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.resolve_incident(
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
            ("technician", "Technician"),
            ("scheduled_on", "Scheduled"),
            ("completed_on", "Completed"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )


def _maintenance_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.add_maintenance(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        cost_cents=parse_cents(args.cost, "cost"),
        technician=args.technician,
        notes=args.notes,
    )
    return Result(
        data,
        f"Maintenance {data['code']} ({data['kind']}) on {data['asset_kind']}"
        f" {data['asset_code']} scheduled {data['scheduled_on']}, estimate"
        f" {format_cents(int(data['cost_cents']))}.",
    )


def _maintenance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waterfx.list_maintenance(
        ctx.conn,
        asset_kind=args.asset_kind,
        asset_code=args.asset,
        status=args.status,
        kind=args.kind,
    )
    return Result(rows, _maintenance_table(rows))


def _maintenance_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.start_maintenance(ctx.conn, ctx.require_actor(), args.code)
    text = f"Maintenance {data['code']} started."
    asset_status = data[f"{data['asset_kind']}_status"]
    if asset_status == "maintenance":
        text += f" {str(data['asset_kind']).capitalize()} {data['asset_code']} is in maintenance."
    return Result(data, text)


def _maintenance_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.complete_maintenance(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        completed_on=args.completed_on,
        cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    asset_status = data[f"{data['asset_kind']}_status"]
    return Result(
        data,
        f"Maintenance {data['code']} completed {data['completed_on']} at"
        f" {format_cents(int(data['cost_cents']))}; {data['asset_kind']}"
        f" {data['asset_code']} is {asset_status}.",
    )


def _maintenance_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.cancel_maintenance(ctx.conn, ctx.require_actor(), args.code)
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
    data = waterfx.add_hire(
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
    rows = waterfx.list_hires(
        ctx.conn, asset_kind=args.asset_kind, asset_code=args.asset, status=args.status
    )
    return Result(rows, _hire_table(rows))


def _hire_out(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.hire_out(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} out with {data['asset_kind']} {data['asset_code']}.")


def _hire_return(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.hire_return(
        ctx.conn, ctx.require_actor(), args.code, condition_in=args.condition_in
    )
    text = (
        f"Hire {data['code']} returned; {data['asset_kind']} {data['asset_code']}"
        f" condition in: {data['condition_in']}."
    )
    if data["incident_code"]:
        asset_status = data[f"{data['asset_kind']}_status"]
        text += f" Incident {data['incident_code']} opened; asset is {asset_status}."
    return Result(data, text)


def _hire_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.hire_cancel(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} cancelled.")


def _gate_lines(data: dict[str, Any], heading: str) -> list[str]:
    lines = [heading]
    if data["cues"]:
        lines.append(
            table(
                [
                    {
                        **cue,
                        "volume_l": f"{int(cue['volume_ml']) / 1000:.1f}",
                        "cumulative_l": f"{int(cue['cumulative_volume_ml']) / 1000:.1f}",
                    }
                    for cue in data["cues"]
                ],
                [
                    ("sequence", "Seq"),
                    ("rig_code", "Rig"),
                    ("flow_l_min", "L/min"),
                    ("start_offset_seconds", "Start s"),
                    ("duration_seconds", "Seconds"),
                    ("volume_l", "Volume L"),
                    ("cumulative_l", "Cumulative L"),
                ],
            )
        )
    lines.append(
        f"Total volume {int(data['total_volume_ml']) / 1000:.1f} litres;"
        f" peak standing {int(data['peak_standing_ml']) / 1000:.1f} litres at"
        f" {data['peak_at_seconds']}s, floor load"
        f" {int(data['floor_load_kg_m2_x100']) / 100:.2f} kg/m2, depth"
        f" {int(data['depth_mm_x100']) / 100:.2f} mm."
    )
    for tank in data["tanks"]:
        lines.append(
            f"Tank {tank['tank_code']}: demand {int(tank['demand_ml']) / 1000:.1f}"
            f" litres, {tank['available_litres']} litres available,"
            f" quality expires {tank['latest_quality_expires_on'] or 'never'}."
        )
    for pump in data["pumps"]:
        lines.append(
            f"Pump {pump['pump_code']}: peak simultaneous"
            f" {pump['peak_simultaneous_flow_l_min']} of {pump['flow_l_min']} L/min."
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
    data = waterfx.readiness(ctx.conn, args.plan, as_of=args.as_of)
    heading = (
        f"Water readiness for {data['plan_code']} ({data['production_code']},"
        f" {data['status']}) as of {data['as_of']}"
    )
    return Result(data, "\n".join(_gate_lines(data, heading)), exit_code=0 if data["ready"] else 1)


def _performance_readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = waterfx.performance_readiness(ctx.conn, args.plan, args.performance)
    lines = [
        f"Water readiness for {data['plan_code']} at {data['production_code']}"
        f" performance #{data['performance_id']} at {data['performance_starts_at']}"
        f" (plan {data['plan_status']})",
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
    data = waterfx.digest(ctx.conn, as_of=args.as_of)
    counts = data["asset_counts"]
    plans = data["plan_counts"]
    incidents = data["open_incidents_by_severity"]
    lines = [
        f"Tanks: {counts['tank']['active']} active,"
        f" {counts['tank']['maintenance']} in maintenance,"
        f" {counts['tank']['retired']} retired;"
        f" pumps: {counts['pump']['active']} active,"
        f" {counts['pump']['maintenance']} in maintenance,"
        f" {counts['pump']['retired']} retired;"
        f" rigs: {counts['rig']['active']} active,"
        f" {counts['rig']['maintenance']} in maintenance,"
        f" {counts['rig']['retired']} retired; live fleet value"
        f" {format_cents(int(data['fleet_value_cents']))}, in maintenance"
        f" {format_cents(int(data['value_in_maintenance_cents']))}.",
        f"Plans: {plans['draft']} draft, {plans['risk_assessed']} risk assessed,"
        f" {plans['approved']} approved, {plans['retired']} retired;"
        f" {data['plans_not_ready_count']} not ready,"
        f" {data['approved_blocked_count']} approved but blocked.",
        f"Maintenance spend {format_cents(int(data['maintenance_spend_cents']))};"
        f" chemical spend {format_cents(int(data['chemical_spend_cents']))};"
        f" usage {data['usage_litres']} litres over"
        f" {data['usage_performances']} performance(s) at"
        f" {format_cents(int(data['usage_cost_cents']))}.",
        f"Open incidents {incidents['low']} low, {incidents['medium']} medium,"
        f" {incidents['high']} high, {incidents['critical']} critical.",
        f"Certifications: {data['expiring_certification_count']} expiring within"
        f" 30 days, {data['expired_certification_count']} expired."
        f" Water quality: {data['quality_attention_count']} tank(s) need"
        f" attention, {data['quality_due_soon_count']} due soon.",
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
    for entry in data["plans_not_ready"]:
        lines.append(
            f"Not ready {entry['plan_code']} ({entry['status']}):"
            f" {entry['blocker_count']} blocker(s)."
        )
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)
