"""CLI commands for stage automation."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import automation
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _axis_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {**row, "limits": f"{row['min_position']}..{row['max_position']} {row['unit']}"}
        for row in rows
    ]
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("limits", "Travel"),
            ("home_position", "Home"),
            ("max_speed", "Max speed"),
            ("load_capacity_grams", "Capacity g"),
            ("status", "Status"),
            ("inspection_expires_on", "Inspection to"),
            ("live_move_count", "Live moves"),
        ],
    )


def _axis_text(axis: dict[str, Any]) -> str:
    shown = dict(axis)
    shown["limits"] = f"{axis['min_position']}..{axis['max_position']} {axis['unit']}"
    shown["speed"] = f"{axis['max_speed']} {axis['unit']}/s"
    return key_values(
        shown,
        [
            ("code", "Axis"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("limits", "Travel limits"),
            ("home_position", "Home position"),
            ("speed", "Max speed"),
            ("load_capacity_grams", "Capacity (g)"),
            ("service_interval_days", "Service interval (days)"),
            ("status", "Status"),
            ("last_inspection_result", "Last inspection"),
            ("inspection_expires_on", "Inspection expires"),
            ("live_move_count", "Live moves"),
            ("fault_count", "Faults logged"),
        ],
    )


def _inspection_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "cost": format_cents(int(row["cost_cents"]))} for row in rows]
    return table(
        shown,
        [
            ("id", "ID"),
            ("axis_code", "Axis"),
            ("inspected_on", "Inspected"),
            ("inspector_code", "Inspector"),
            ("result", "Result"),
            ("expires_on", "Expires"),
            ("cost", "Cost"),
            ("notes", "Notes"),
        ],
    )


def _certification_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("axis_code", "Axis"),
            ("person_code", "Operator"),
            ("level", "Level"),
            ("certified_on", "Certified"),
            ("expires_on", "Expires"),
            ("revoked_on", "Revoked"),
        ],
    )


def _move_text(move: dict[str, Any]) -> str:
    shown = dict(move)
    shown["travel"] = (
        f"{move['from_position']} -> {move['to_position']} {move['axis_unit']}"
        f" ({move['distance']} {move['axis_unit']})"
    )
    shown["window"] = f"{move['cue_seconds']}s..{move['ends_seconds']}s"
    return key_values(
        shown,
        [
            ("id", "Move"),
            ("production_code", "Production"),
            ("axis_code", "Axis"),
            ("cue_label", "Cue"),
            ("window", "Cue window"),
            ("travel", "Travel"),
            ("duration_seconds", "Duration (s)"),
            ("load_grams", "Load (g)"),
            ("operator_code", "Operator"),
            ("status", "Status"),
            ("execution_count", "Times run"),
            ("notes", "Notes"),
        ],
    )


def _move_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "travel": f"{row['from_position']}->{row['to_position']} {row['axis_unit']}",
            "window": f"{row['cue_seconds']}..{row['ends_seconds']}s",
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("id", "ID"),
            ("cue_label", "Cue"),
            ("window", "Window"),
            ("axis_code", "Axis"),
            ("travel", "Travel"),
            ("duration_seconds", "Dur s"),
            ("load_grams", "Load g"),
            ("operator_code", "Operator"),
            ("status", "Status"),
        ],
    )


def _execution_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "repair": format_cents(int(row["repair_cost_cents"]))} for row in rows]
    return table(
        shown,
        [
            ("id", "ID"),
            ("executed_at", "Ran at"),
            ("performance_id", "Perf"),
            ("axis_code", "Axis"),
            ("cue_label", "Cue"),
            ("operator_code", "Operator"),
            ("outcome", "Outcome"),
            ("actual_duration_seconds", "Actual s"),
            ("repair", "Repair"),
            ("notes", "Notes"),
        ],
    )


def _axis_add(ctx: Context, args: argparse.Namespace) -> Result:
    axis = automation.add_axis(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        code=args.code,
        name=args.name,
        kind=args.kind,
        min_position=args.min_position,
        max_position=args.max_position,
        max_speed=args.max_speed,
        load_capacity_grams=args.capacity_grams,
        unit=args.unit,
        home_position=args.home,
        service_interval_days=args.service_days,
    )
    return Result(axis, _axis_text(axis))


def _axis_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = automation.list_axes(
        ctx.conn,
        venue_code=args.venue,
        stage_code=args.stage,
        kind=args.kind,
        status=args.status,
    )
    return Result(rows, _axis_table(rows))


def _axis_show(ctx: Context, args: argparse.Namespace) -> Result:
    axis = automation.get_axis(ctx.conn, args.code)
    return Result(axis, _axis_text(axis))


def _axis_status(ctx: Context, args: argparse.Namespace) -> Result:
    axis = automation.set_axis_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on
    )
    return Result(axis, f"Axis {axis['code']} is now {axis['status']}.")


def _inspection_add(ctx: Context, args: argparse.Namespace) -> Result:
    inspection = automation.add_inspection(
        ctx.conn,
        ctx.require_actor(),
        axis_code=args.axis,
        inspector_code=args.inspector,
        inspected_on=args.inspected_on,
        result=args.result,
        cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(inspection, _inspection_table([inspection]))


def _inspection_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = automation.list_inspections(ctx.conn, axis_code=args.axis, result=args.result)
    return Result(rows, _inspection_table(rows))


def _certify(ctx: Context, args: argparse.Namespace) -> Result:
    certification = automation.certify_operator(
        ctx.conn,
        ctx.require_actor(),
        axis_code=args.axis,
        person_code=args.person,
        certified_on=args.certified_on,
        expires_on=args.expires_on,
        level=args.level,
    )
    return Result(certification, _certification_table([certification]))


def _certification_revoke(ctx: Context, args: argparse.Namespace) -> Result:
    certification = automation.revoke_certification(
        ctx.conn, ctx.require_actor(), args.id, revoked_on=args.revoked_on
    )
    return Result(certification, _certification_table([certification]))


def _certification_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = automation.list_certifications(ctx.conn, axis_code=args.axis, person_code=args.person)
    return Result(rows, _certification_table(rows))


def _move_add(ctx: Context, args: argparse.Namespace) -> Result:
    move = automation.add_move(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        axis_code=args.axis,
        cue_label=args.cue_label,
        cue_seconds=args.cue_seconds,
        from_position=args.from_position,
        to_position=args.to_position,
        duration_seconds=args.duration,
        load_grams=args.load_grams,
        operator_code=args.operator,
        notes=args.notes,
    )
    return Result(move, _move_text(move))


def _move_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = automation.list_moves(
        ctx.conn,
        production_code=args.production,
        axis_code=args.axis,
        status=args.status,
    )
    return Result(rows, _move_table(rows))


def _move_show(ctx: Context, args: argparse.Namespace) -> Result:
    move = automation.get_move(ctx.conn, args.id)
    return Result(move, _move_text(move))


def _move_status(ctx: Context, args: argparse.Namespace) -> Result:
    move = automation.set_move_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(move, _move_text(move))


def _move_operator(ctx: Context, args: argparse.Namespace) -> Result:
    move = automation.assign_operator(ctx.conn, ctx.require_actor(), args.id, args.person)
    return Result(move, _move_text(move))


def _execute(ctx: Context, args: argparse.Namespace) -> Result:
    execution = automation.log_execution(
        ctx.conn,
        ctx.require_actor(),
        move_id=args.move,
        performance_id=args.performance,
        executed_at=args.executed_at,
        outcome=args.outcome,
        operator_code=args.operator,
        actual_duration_seconds=args.actual_duration,
        repair_cost_cents=parse_cents(args.repair_cost, "repair_cost"),
        notes=args.notes,
    )
    return Result(execution, _execution_table([execution]))


def _execution_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = automation.list_executions(
        ctx.conn,
        performance_id=args.performance,
        move_id=args.move,
        outcome=args.outcome,
    )
    return Result(rows, _execution_table(rows))


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    report = automation.readiness_report(ctx.conn, args.performance)
    lines = [
        f"Automation readiness for {report['production_code']}"
        f" performance #{report['performance_id']} ({report['starts_at']}):"
        f" {'READY' if report['ready'] else 'NOT READY'}"
        f" ({report['approved_moves']} approved move(s))"
    ]
    lines.extend(f"- {blocker}" for blocker in report["blockers"])
    if report["moves"]:
        lines.append(_move_table(report["moves"]))
    return Result(report, "\n".join(lines))


def _utilisation(ctx: Context, args: argparse.Namespace) -> Result:
    rows = automation.utilisation_report(ctx.conn)
    shown = [
        {
            **row,
            "travel": f"{row['travel_units']} {row['unit']}",
            "total_cost": format_cents(int(row["total_cost_cents"])),
        }
        for row in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("axis_code", "Axis"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("plotted_moves", "Plotted"),
                ("approved_moves", "Approved"),
                ("planned_seconds", "Planned s"),
                ("executions", "Runs"),
                ("completed", "Done"),
                ("faulted", "Faults"),
                ("fault_rate_pct", "Fault %"),
                ("travel", "Travel run"),
                ("total_cost", "Insp+repair"),
            ],
        ),
    )


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = automation.overdue_inspections_report(ctx.conn, on=args.on)
    return Result(
        rows,
        table(
            rows,
            [
                ("axis_code", "Axis"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("last_result", "Last result"),
                ("last_inspected_on", "Inspected"),
                ("expires_on", "Expired"),
                ("days_overdue", "Days overdue"),
                ("reason", "Why it may not run"),
            ],
        ),
    )


def register(subparsers: Any) -> None:
    """Register the ``automation`` command group."""
    group = add_group(subparsers, "automation", "Stage automation and machinery")

    axis_add = add_command(group, "axis-add", "Register a driven axis", _axis_add)
    axis_add.add_argument("venue")
    axis_add.add_argument("stage")
    axis_add.add_argument("code")
    axis_add.add_argument("name")
    axis_add.add_argument("kind", choices=automation.AXIS_KINDS)
    axis_add.add_argument("--unit", choices=automation.AXIS_UNITS, default="mm")
    axis_add.add_argument("--min", dest="min_position", type=int, required=True)
    axis_add.add_argument("--max", dest="max_position", type=int, required=True)
    axis_add.add_argument("--home", type=int)
    axis_add.add_argument("--max-speed", type=int, required=True)
    axis_add.add_argument("--capacity-grams", type=int, required=True)
    axis_add.add_argument("--service-days", type=int, default=180)

    axis_list = add_command(group, "axis-list", "List axes", _axis_list)
    axis_list.add_argument("--venue")
    axis_list.add_argument("--stage")
    axis_list.add_argument("--kind", choices=automation.AXIS_KINDS)
    axis_list.add_argument("--status", choices=automation.AXIS_STATUSES)

    axis_show = add_command(group, "axis-show", "Show one axis", _axis_show)
    axis_show.add_argument("code")

    axis_status = add_command(group, "axis-status", "Set active/maintenance/retired", _axis_status)
    axis_status.add_argument("code")
    axis_status.add_argument("status", choices=automation.AXIS_STATUSES)
    axis_status.add_argument("--on", help="date to check inspection against")

    inspection_add = add_command(
        group, "inspection-add", "Record a safety inspection", _inspection_add
    )
    inspection_add.add_argument("axis")
    inspection_add.add_argument("inspector")
    inspection_add.add_argument("inspected_on")
    inspection_add.add_argument("result", choices=automation.INSPECTION_RESULTS)
    inspection_add.add_argument("--cost", default="0")
    inspection_add.add_argument("--notes", default="")

    inspection_list = add_command(group, "inspection-list", "List inspections", _inspection_list)
    inspection_list.add_argument("--axis")
    inspection_list.add_argument("--result", choices=automation.INSPECTION_RESULTS)

    certify = add_command(group, "certify", "Certify an operator on an axis", _certify)
    certify.add_argument("axis")
    certify.add_argument("person")
    certify.add_argument("certified_on")
    certify.add_argument("expires_on")
    certify.add_argument("--level", choices=automation.CERTIFICATION_LEVELS, default="operator")

    revoke = add_command(
        group, "certification-revoke", "Revoke a certification", _certification_revoke
    )
    revoke.add_argument("id", type=int)
    revoke.add_argument("revoked_on")

    certifications = add_command(
        group, "certification-list", "List certifications", _certification_list
    )
    certifications.add_argument("--axis")
    certifications.add_argument("--person")

    move_add = add_command(group, "move-add", "Plot a move for a production", _move_add)
    move_add.add_argument("production")
    move_add.add_argument("axis")
    move_add.add_argument("cue_label")
    move_add.add_argument("cue_seconds", type=int)
    move_add.add_argument("from_position", type=int)
    move_add.add_argument("to_position", type=int)
    move_add.add_argument("--duration", type=int)
    move_add.add_argument("--load-grams", type=int, default=0)
    move_add.add_argument("--operator")
    move_add.add_argument("--notes", default="")

    move_list = add_command(group, "move-list", "Plot sheet in cue order", _move_list)
    move_list.add_argument("--production")
    move_list.add_argument("--axis")
    move_list.add_argument("--status", choices=automation.MOVE_STATUSES)

    move_show = add_command(group, "move-show", "Show one move", _move_show)
    move_show.add_argument("id", type=int)

    move_status = add_command(group, "move-status", "Draft/plotted/approved/cut", _move_status)
    move_status.add_argument("id", type=int)
    move_status.add_argument("status", choices=automation.MOVE_STATUSES)

    move_operator = add_command(
        group, "move-operator", "Assign a certified operator", _move_operator
    )
    move_operator.add_argument("id", type=int)
    move_operator.add_argument("person")

    execute = add_command(group, "execute", "Log a move as run", _execute)
    execute.add_argument("move", type=int)
    execute.add_argument("performance", type=int)
    execute.add_argument("executed_at")
    execute.add_argument("outcome", choices=automation.EXECUTION_OUTCOMES)
    execute.add_argument("--operator")
    execute.add_argument("--actual-duration", type=int)
    execute.add_argument("--repair-cost", default="0")
    execute.add_argument("--notes", default="")

    executions = add_command(group, "execution-list", "Show log", _execution_list)
    executions.add_argument("--performance", type=int)
    executions.add_argument("--move", type=int)
    executions.add_argument("--outcome", choices=automation.EXECUTION_OUTCOMES)

    readiness = add_command(group, "readiness", "Pre-show blockers for a performance", _readiness)
    readiness.add_argument("performance", type=int)

    add_command(group, "utilisation", "Moves, faults and costs per axis", _utilisation)

    overdue = add_command(group, "overdue", "Axes that may not run on a date", _overdue)
    overdue.add_argument("on")
