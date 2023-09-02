"""CLI commands for projection surfaces, media, playback and cues."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import projection
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents


def _surface_text(surface: dict[str, Any]) -> str:
    return key_values(
        surface,
        [
            ("code", "Surface"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("kind", "Kind"),
            ("width_cm", "Width (cm)"),
            ("height_cm", "Height (cm)"),
            ("required_lumens", "Lumens needed"),
            ("status", "Status"),
            ("live_outputs", "Live outputs"),
        ],
    )


def _server_text(server: dict[str, Any]) -> str:
    return key_values(
        server,
        [
            ("code", "Server"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("output_capacity", "Outputs"),
            ("outputs_used", "Outputs used"),
            ("outputs_free", "Outputs free"),
            ("hire_cents_per_week", "Hire (cents/week)"),
            ("status", "Status"),
        ],
    )


def _asset_text(asset: dict[str, Any]) -> str:
    return key_values(
        asset,
        [
            ("code", "Asset"),
            ("version", "Version"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("checksum", "Checksum"),
            ("width_px", "Width (px)"),
            ("height_px", "Height (px)"),
            ("duration_seconds", "Duration (s)"),
            ("rights_from", "Rights from"),
            ("rights_until", "Rights until"),
            ("licence_cents", "Licence (cents)"),
            ("approver_code", "Approver"),
            ("cues", "Cues"),
        ],
    )


def _output_text(output: dict[str, Any]) -> str:
    return key_values(
        output,
        [
            ("code", "Output"),
            ("production_code", "Production"),
            ("surface_code", "Surface"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("server_code", "Server"),
            ("output_number", "Server output"),
            ("projector_lumens", "Projector lumens"),
            ("required_lumens", "Lumens needed"),
            ("status", "Status"),
            ("open_faults", "Open faults"),
            ("cues", "Cues"),
            ("calibrations", "Calibrations"),
        ],
    )


def _cue_text(cue: dict[str, Any]) -> str:
    return key_values(
        cue,
        [
            ("code", "Cue"),
            ("production_code", "Production"),
            ("output_code", "Output"),
            ("surface_code", "Surface"),
            ("asset_code", "Asset"),
            ("asset_version", "Asset version"),
            ("start_second", "Starts (s)"),
            ("duration_seconds", "Duration (s)"),
            ("fade_seconds", "Fade (s)"),
            ("ends_second", "Ends (s)"),
            ("layer", "Layer"),
            ("cue_reference", "Reference"),
            ("status", "Status"),
            ("executions", "Executions"),
        ],
    )


def _surface_add(ctx: Context, args: argparse.Namespace) -> Result:
    surface = projection.add_surface(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        code=args.code,
        name=args.name,
        kind=args.kind,
        width_cm=args.width_cm,
        height_cm=args.height_cm,
    )
    return Result(surface, _surface_text(surface))


def _surface_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_surfaces(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("venue_code", "Venue"),
                ("stage_code", "Stage"),
                ("code", "Surface"),
                ("kind", "Kind"),
                ("width_cm", "W cm"),
                ("height_cm", "H cm"),
                ("required_lumens", "Lumens"),
                ("status", "Status"),
            ],
        ),
    )


def _surface_status(ctx: Context, args: argparse.Namespace) -> Result:
    surface = projection.set_surface_status(
        ctx.conn, ctx.require_actor(), args.venue, args.stage, args.code, status=args.status
    )
    return Result(surface, _surface_text(surface))


def _server_add(ctx: Context, args: argparse.Namespace) -> Result:
    server = projection.add_server(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        name=args.name,
        output_capacity=args.outputs,
        hire_cents_per_week=args.hire_cents,
    )
    return Result(server, _server_text(server))


def _server_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_servers(ctx.conn, venue_code=args.venue)
    return Result(
        rows,
        table(
            rows,
            [
                ("venue_code", "Venue"),
                ("code", "Server"),
                ("output_capacity", "Outputs"),
                ("outputs_used", "Used"),
                ("outputs_free", "Free"),
                ("status", "Status"),
            ],
        ),
    )


def _server_status(ctx: Context, args: argparse.Namespace) -> Result:
    server = projection.set_server_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, status=args.status
    )
    return Result(server, _server_text(server))


def _asset_add(ctx: Context, args: argparse.Namespace) -> Result:
    asset = projection.add_asset(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        code=args.code,
        title=args.title,
        kind=args.kind,
        checksum=args.checksum,
        width_px=args.width_px,
        height_px=args.height_px,
        duration_seconds=args.duration,
        rights_from=args.rights_from,
        rights_until=args.rights_until,
        licence_cents=args.licence_cents,
    )
    return Result(asset, _asset_text(asset))


def _asset_revise(ctx: Context, args: argparse.Namespace) -> Result:
    asset = projection.revise_asset(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        checksum=args.checksum,
        width_px=args.width_px,
        height_px=args.height_px,
        duration_seconds=args.duration,
        rights_from=args.rights_from,
        rights_until=args.rights_until,
        licence_cents=args.licence_cents,
        title=args.title,
    )
    return Result(asset, _asset_text(asset))


def _asset_approve(ctx: Context, args: argparse.Namespace) -> Result:
    asset = projection.approve_asset(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        approver_code=args.approver,
        approved_on=args.approved_on,
    )
    return Result(asset, _asset_text(asset))


def _asset_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    asset = projection.withdraw_asset(ctx.conn, ctx.require_actor(), args.production, args.code)
    return Result(asset, _asset_text(asset))


def _asset_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_assets(ctx.conn, production_code=args.production, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("production_code", "Production"),
                ("code", "Asset"),
                ("version", "Ver"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("rights_until", "Rights until"),
                ("cues", "Cues"),
            ],
        ),
    )


def _asset_show(ctx: Context, args: argparse.Namespace) -> Result:
    asset = projection.get_asset(ctx.conn, args.production, args.code, version=args.version)
    return Result(asset, _asset_text(asset))


def _output_add(ctx: Context, args: argparse.Namespace) -> Result:
    output = projection.add_output(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        code=args.code,
        venue_code=args.venue,
        stage_code=args.stage,
        surface_code=args.surface,
        server_code=args.server,
        output_number=args.output_number,
        projector_lumens=args.lumens,
    )
    return Result(output, _output_text(output))


def _output_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_outputs(ctx.conn, production_code=args.production, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("production_code", "Production"),
                ("code", "Output"),
                ("surface_code", "Surface"),
                ("server_code", "Server"),
                ("output_number", "Out"),
                ("status", "Status"),
                ("cues", "Cues"),
            ],
        ),
    )


def _output_show(ctx: Context, args: argparse.Namespace) -> Result:
    output = projection.get_output(ctx.conn, args.production, args.code)
    cues = [
        cue
        for cue in projection.list_cues(ctx.conn, production_code=args.production)
        if cue["output_code"] == output["code"]
    ]
    text = _output_text(output)
    if cues:
        text += "\n\n" + table(
            cues,
            [
                ("code", "Cue"),
                ("start_second", "Starts"),
                ("duration_seconds", "Duration"),
                ("layer", "Layer"),
                ("asset_code", "Asset"),
                ("status", "Status"),
            ],
        )
    return Result({**output, "cue_list": cues}, text)


def _output_status(ctx: Context, args: argparse.Namespace) -> Result:
    output = projection.set_output_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, status=args.status
    )
    return Result(output, _output_text(output))


def _cue_add(ctx: Context, args: argparse.Namespace) -> Result:
    cue = projection.add_cue(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        code=args.code,
        output_code=args.output,
        asset_code=args.asset,
        start_second=args.start_second,
        duration_seconds=args.duration,
        layer=args.layer,
        fade_seconds=args.fade,
        cue_reference=args.reference,
        asset_version=args.asset_version,
    )
    return Result(cue, _cue_text(cue))


def _cue_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_cues(ctx.conn, production_code=args.production, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Cue"),
                ("output_code", "Output"),
                ("start_second", "Starts"),
                ("duration_seconds", "Duration"),
                ("layer", "Layer"),
                ("asset_code", "Asset"),
                ("status", "Status"),
            ],
        ),
    )


def _cue_status(ctx: Context, args: argparse.Namespace) -> Result:
    cue = projection.set_cue_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, status=args.status
    )
    return Result(cue, _cue_text(cue))


def _calibration_record(ctx: Context, args: argparse.Namespace) -> Result:
    calibration = projection.record_calibration(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.output,
        calibrated_by_code=args.calibrated_by,
        calibrated_at=args.calibrated_at,
        result=args.result,
        brightness_percent=args.brightness,
        focus_percent=args.focus,
        alignment_percent=args.alignment,
        notes=args.notes,
    )
    return Result(
        calibration,
        key_values(
            calibration,
            [
                ("id", "Calibration"),
                ("production_code", "Production"),
                ("output_code", "Output"),
                ("calibrated_by_code", "Calibrated by"),
                ("calibrated_at", "Calibrated at"),
                ("result", "Result"),
                ("brightness_percent", "Brightness %"),
                ("focus_percent", "Focus %"),
                ("alignment_percent", "Alignment %"),
            ],
        ),
    )


def _calibration_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_calibrations(ctx.conn, production_code=args.production)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Calibration"),
                ("calibrated_at", "At"),
                ("output_code", "Output"),
                ("result", "Result"),
                ("brightness_percent", "Bright %"),
                ("alignment_percent", "Align %"),
            ],
        ),
    )


def _fault_report(ctx: Context, args: argparse.Namespace) -> Result:
    fault = projection.report_fault(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.output,
        severity=args.severity,
        description=args.description,
        reported_at=args.reported_at,
        performance_id=args.performance,
    )
    return Result(fault, _fault_text(fault))


def _fault_text(fault: dict[str, Any]) -> str:
    return key_values(
        fault,
        [
            ("id", "Fault"),
            ("production_code", "Production"),
            ("output_code", "Output"),
            ("severity", "Severity"),
            ("description", "Description"),
            ("reported_at", "Reported"),
            ("resolved_at", "Resolved"),
            ("resolution", "Resolution"),
        ],
    )


def _fault_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    fault = projection.resolve_fault(
        ctx.conn,
        ctx.require_actor(),
        args.fault,
        resolved_at=args.resolved_at,
        resolution=args.resolution,
    )
    return Result(fault, _fault_text(fault))


def _fault_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_faults(ctx.conn, production_code=args.production, open_only=args.open)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Fault"),
                ("output_code", "Output"),
                ("severity", "Severity"),
                ("reported_at", "Reported"),
                ("resolved_at", "Resolved"),
            ],
        ),
    )


def _execution_log(ctx: Context, args: argparse.Namespace) -> Result:
    entry = projection.log_execution(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.cue,
        performance_id=args.performance,
        outcome=args.outcome,
        executed_at=args.executed_at,
        notes=args.notes,
    )
    text = key_values(
        entry,
        [
            ("id", "Log entry"),
            ("production_code", "Production"),
            ("cue_code", "Cue"),
            ("output_code", "Output"),
            ("performance_id", "Performance"),
            ("outcome", "Outcome"),
            ("executed_at", "Executed at"),
        ],
    )
    if entry.get("fault_id"):
        text += f"\nFault #{entry['fault_id']} opened; the output is failed."
    return Result(entry, text)


def _execution_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = projection.list_executions(
        ctx.conn, production_code=args.production, outcome=args.outcome
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Entry"),
                ("executed_at", "At"),
                ("cue_code", "Cue"),
                ("performance_id", "Performance"),
                ("outcome", "Outcome"),
            ],
        ),
    )


def _plan(ctx: Context, args: argparse.Namespace) -> Result:
    plan = projection.production_plan(ctx.conn, args.production)
    lines = [
        f"Video plan for {plan['production_code']} ({plan['title']}):"
        f" {len(plan['outputs'])} output(s), {plan['approved_assets']} approved asset(s),"
        f" {len(plan['cues'])} cue(s) covering {plan['show_seconds_covered']}s,"
        f" licence {format_cents(int(plan['licence_cents']))},"
        f" server hire {format_cents(int(plan['weekly_hire_cents']))}/week,"
        f" {plan['open_faults']} open fault(s)"
    ]
    for output in plan["outputs"]:
        lines.append(
            f"  {output['code']} [{output['status']}] {output['surface_code']}"
            f" via {output['server_code']} out {output['output_number']},"
            f" {output['cues']} cue(s)"
        )
    for stale in plan["superseded_assets_with_cues"]:
        lines.append(f"Superseded media still plotted: {stale}")
    return Result(plan, "\n".join(lines))


def _server_load(ctx: Context, args: argparse.Namespace) -> Result:
    load = projection.server_load(ctx.conn, venue_code=args.venue)
    lines = [
        f"Playback load: {load['outputs_used']} of {load['outputs_capacity']} output(s) used,"
        f" hire {format_cents(int(load['weekly_hire_cents']))}/week"
    ]
    for server in load["servers"]:
        lines.append(
            f"  {server['venue_code']}/{server['code']} [{server['status']}]:"
            f" {server['outputs_used']}/{server['output_capacity']} outputs"
        )
    if load["full_servers"]:
        lines.append(f"Full: {', '.join(load['full_servers'])}")
    return Result(load, "\n".join(lines))


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    report = projection.readiness(ctx.conn, args.production, performance_id=args.performance)
    verdict = "READY" if report["ready"] else "NOT READY"
    lines = [
        f"Video readiness for {report['production_code']} performance"
        f" #{report['performance_id']} ({report['performance_starts_at']}): {verdict}"
    ]
    lines.extend(f"  blocker: {blocker}" for blocker in report["blockers"])
    return Result(report, "\n".join(lines), exit_code=0 if report["ready"] else 1)


def register(subparsers: Any) -> None:
    """Register the ``projection`` command group."""
    group = add_group(
        subparsers, "projection", "Projection surfaces, media assets, playback and cues"
    )

    surface_add = add_command(group, "surface-add", "Register a surface", _surface_add)
    surface_add.add_argument("venue")
    surface_add.add_argument("stage")
    surface_add.add_argument("code")
    surface_add.add_argument("name")
    surface_add.add_argument("kind", choices=projection.SURFACE_KINDS)
    surface_add.add_argument("width_cm", type=int)
    surface_add.add_argument("height_cm", type=int)

    surface_list = add_command(group, "surface-list", "List surfaces", _surface_list)
    surface_list.add_argument("--venue")
    surface_list.add_argument("--status", choices=projection.SURFACE_STATUSES)

    surface_status = add_command(group, "surface-status", "Set a surface's status", _surface_status)
    surface_status.add_argument("venue")
    surface_status.add_argument("stage")
    surface_status.add_argument("code")
    surface_status.add_argument("status", choices=projection.SURFACE_STATUSES)

    server_add = add_command(group, "server-add", "Register a playback server", _server_add)
    server_add.add_argument("venue")
    server_add.add_argument("code")
    server_add.add_argument("name")
    server_add.add_argument("outputs", type=int)
    server_add.add_argument("--hire-cents", type=int, default=0)

    server_list = add_command(group, "server-list", "List playback servers", _server_list)
    server_list.add_argument("--venue")

    server_status = add_command(group, "server-status", "Set a server's status", _server_status)
    server_status.add_argument("venue")
    server_status.add_argument("code")
    server_status.add_argument("status", choices=projection.SERVER_STATUSES)

    asset_add = add_command(group, "asset-add", "Register a media asset", _asset_add)
    asset_add.add_argument("production")
    asset_add.add_argument("code")
    asset_add.add_argument("title")
    asset_add.add_argument("kind", choices=projection.ASSET_KINDS)
    asset_add.add_argument("checksum")
    asset_add.add_argument("width_px", type=int)
    asset_add.add_argument("height_px", type=int)
    asset_add.add_argument("rights_from")
    asset_add.add_argument("rights_until")
    asset_add.add_argument("--duration", type=int, default=0)
    asset_add.add_argument("--licence-cents", type=int, default=0)

    asset_revise = add_command(group, "asset-revise", "Cut a new asset version", _asset_revise)
    asset_revise.add_argument("production")
    asset_revise.add_argument("code")
    asset_revise.add_argument("checksum")
    asset_revise.add_argument("width_px", type=int)
    asset_revise.add_argument("height_px", type=int)
    asset_revise.add_argument("rights_from")
    asset_revise.add_argument("rights_until")
    asset_revise.add_argument("--duration", type=int, default=0)
    asset_revise.add_argument("--licence-cents", type=int, default=0)
    asset_revise.add_argument("--title")

    asset_approve = add_command(group, "asset-approve", "Sign off an asset", _asset_approve)
    asset_approve.add_argument("production")
    asset_approve.add_argument("code")
    asset_approve.add_argument("approver")
    asset_approve.add_argument("approved_on")

    asset_withdraw = add_command(group, "asset-withdraw", "Withdraw an asset", _asset_withdraw)
    asset_withdraw.add_argument("production")
    asset_withdraw.add_argument("code")

    asset_list = add_command(group, "asset-list", "List media assets", _asset_list)
    asset_list.add_argument("--production")
    asset_list.add_argument("--status", choices=projection.ASSET_STATUSES)

    asset_show = add_command(group, "asset-show", "Show one media asset", _asset_show)
    asset_show.add_argument("production")
    asset_show.add_argument("code")
    asset_show.add_argument("--version", type=int)

    output_add = add_command(group, "output-add", "Map a surface to a server output", _output_add)
    output_add.add_argument("production")
    output_add.add_argument("code")
    output_add.add_argument("venue")
    output_add.add_argument("stage")
    output_add.add_argument("surface")
    output_add.add_argument("server")
    output_add.add_argument("output_number", type=int)
    output_add.add_argument("lumens", type=int)

    output_list = add_command(group, "output-list", "List output mappings", _output_list)
    output_list.add_argument("--production")
    output_list.add_argument("--status", choices=projection.OUTPUT_STATUSES)

    output_show = add_command(group, "output-show", "Show one output mapping", _output_show)
    output_show.add_argument("production")
    output_show.add_argument("code")

    output_status = add_command(
        group, "output-status", "Take live, fail or retire an output", _output_status
    )
    output_status.add_argument("production")
    output_status.add_argument("code")
    output_status.add_argument("status", choices=projection.OUTPUT_STATUSES)

    cue_add = add_command(group, "cue-add", "Plot a content cue", _cue_add)
    cue_add.add_argument("production")
    cue_add.add_argument("code")
    cue_add.add_argument("output")
    cue_add.add_argument("asset")
    cue_add.add_argument("start_second", type=int)
    cue_add.add_argument("duration", type=int)
    cue_add.add_argument("--layer", type=int, default=1)
    cue_add.add_argument("--fade", type=int, default=0)
    cue_add.add_argument("--reference", default="")
    cue_add.add_argument("--asset-version", type=int)

    cue_list = add_command(group, "cue-list", "List content cues", _cue_list)
    cue_list.add_argument("--production")
    cue_list.add_argument("--status", choices=projection.CUE_STATUSES)

    cue_status = add_command(group, "cue-status", "Lock or cancel a cue", _cue_status)
    cue_status.add_argument("production")
    cue_status.add_argument("code")
    cue_status.add_argument("status", choices=projection.CUE_STATUSES)

    calibration = add_command(
        group, "calibration-record", "Record a calibration", _calibration_record
    )
    calibration.add_argument("production")
    calibration.add_argument("output")
    calibration.add_argument("calibrated_by")
    calibration.add_argument("calibrated_at")
    calibration.add_argument("result", choices=projection.CALIBRATION_RESULTS)
    calibration.add_argument("brightness", type=int)
    calibration.add_argument("focus", type=int)
    calibration.add_argument("alignment", type=int)
    calibration.add_argument("--notes", default="")

    calibration_list = add_command(
        group, "calibration-list", "List calibrations", _calibration_list
    )
    calibration_list.add_argument("--production")

    fault_report = add_command(group, "fault-report", "Open a video fault", _fault_report)
    fault_report.add_argument("production")
    fault_report.add_argument("output")
    fault_report.add_argument("severity", choices=projection.FAULT_SEVERITIES)
    fault_report.add_argument("description")
    fault_report.add_argument("reported_at")
    fault_report.add_argument("--performance", type=int)

    fault_resolve = add_command(group, "fault-resolve", "Resolve a video fault", _fault_resolve)
    fault_resolve.add_argument("fault", type=int)
    fault_resolve.add_argument("resolved_at")
    fault_resolve.add_argument("resolution")

    fault_list = add_command(group, "fault-list", "List video faults", _fault_list)
    fault_list.add_argument("--production")
    fault_list.add_argument("--open", action="store_true")

    execution_log = add_command(group, "execution-log", "Log a cue execution", _execution_log)
    execution_log.add_argument("production")
    execution_log.add_argument("cue")
    execution_log.add_argument("performance", type=int)
    execution_log.add_argument("outcome", choices=projection.EXECUTION_OUTCOMES)
    execution_log.add_argument("executed_at")
    execution_log.add_argument("--notes", default="")

    execution_list = add_command(group, "execution-list", "List cue executions", _execution_list)
    execution_list.add_argument("--production")
    execution_list.add_argument("--outcome", choices=projection.EXECUTION_OUTCOMES)

    plan = add_command(group, "plan", "A production's video plan", _plan)
    plan.add_argument("production")

    load = add_command(group, "server-load", "Playback servers against capacity", _server_load)
    load.add_argument("--venue")

    readiness = add_command(group, "readiness", "Video readiness for a performance", _readiness)
    readiness.add_argument("production")
    readiness.add_argument("performance", type=int)
