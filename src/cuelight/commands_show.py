"""CLI commands for stage management: reports, incidents, calls."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import show
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp


def _report_text(report: dict[str, Any]) -> str:
    shown = dict(report)
    shown["occupancy"] = format_bp(int(report["occupancy_bp"]))
    return key_values(
        shown,
        [
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("scheduled_curtain", "Scheduled curtain"),
            ("status", "Status"),
            ("filed_by_code", "Filed by"),
            ("house_open_at", "House open"),
            ("curtain_up_at", "Curtain up"),
            ("curtain_delay_minutes", "Curtain delay (min)"),
            ("interval_start_at", "Interval start"),
            ("interval_end_at", "Interval end"),
            ("interval_minutes", "Interval (min)"),
            ("curtain_down_at", "Curtain down"),
            ("actual_runtime_minutes", "Actual runtime (min)"),
            ("expected_minutes", "Expected (min)"),
            ("variance_minutes", "Variance (min)"),
            ("audience_count", "Audience"),
            ("capacity", "Capacity"),
            ("occupancy", "Occupancy"),
            ("latecomers", "Latecomers"),
            ("walkouts", "Walkouts"),
            ("incident_count", "Incidents"),
            ("open_incident_count", "Open incidents"),
            ("open_critical_count", "Open critical"),
            ("summary", "Summary"),
            ("notes", "Notes"),
            ("filed_at", "Filed at"),
        ],
    )


def _call_table(calls: list[dict[str, Any]]) -> str:
    return table(
        calls,
        [
            ("id", "ID"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("call_kind", "Kind"),
            ("call_at", "Call"),
            ("sign_in_at", "In"),
            ("sign_out_at", "Out"),
            ("status", "Status"),
            ("late_minutes", "Late (min)"),
        ],
    )


def _incident_table(incidents: list[dict[str, Any]]) -> str:
    return table(
        incidents,
        [
            ("id", "ID"),
            ("performance_id", "Perf"),
            ("occurred_at", "Occurred"),
            ("category", "Category"),
            ("severity", "Severity"),
            ("status", "Status"),
            ("description", "Description"),
            ("resolved_at", "Resolved"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``show`` command group."""
    group = add_group(subparsers, "show", "Show reports, incidents and calls")
    report_add = add_command(group, "report-add", "Open a draft show report", _report_add)
    report_add.add_argument("performance_id", type=int)
    _report_options(report_add)
    report_show = add_command(group, "report-show", "Show one report", _report_show)
    report_show.add_argument("performance_id", type=int)
    report_update = add_command(group, "report-update", "Amend a draft report", _report_update)
    report_update.add_argument("performance_id", type=int)
    _report_options(report_update)
    report_file = add_command(group, "report-file", "File (lock) a report", _report_file)
    report_file.add_argument("performance_id", type=int)
    report_file.add_argument("--at")
    report_list = add_command(group, "report-list", "List show reports", _report_list)
    report_list.add_argument("--production")
    report_list.add_argument("--status", choices=show.REPORT_STATUSES)

    incident_add = add_command(group, "incident-add", "Log an incident", _incident_add)
    incident_add.add_argument("performance_id", type=int)
    incident_add.add_argument("occurred_at")
    incident_add.add_argument("category", choices=show.INCIDENT_CATEGORIES)
    incident_add.add_argument("severity", choices=show.INCIDENT_SEVERITIES)
    incident_add.add_argument("description")
    incident_add.add_argument("--action", default="")
    incident_add.add_argument("--follow-up", action="store_true")
    incident_resolve = add_command(
        group, "incident-resolve", "Resolve an incident", _incident_resolve
    )
    incident_resolve.add_argument("id", type=int)
    incident_resolve.add_argument("resolved_at")
    incident_resolve.add_argument("--action")
    incident_list = add_command(group, "incident-list", "List incidents", _incident_list)
    incident_list.add_argument("--performance", type=int)
    incident_list.add_argument("--status", choices=show.INCIDENT_STATUSES)
    incident_list.add_argument("--severity", choices=show.INCIDENT_SEVERITIES)

    generate = add_command(group, "call-generate", "Build the call sheet", _call_generate)
    generate.add_argument("performance_id", type=int)
    for kind in show.CALL_KINDS:
        generate.add_argument(f"--{kind}-offset", type=int)
    call_add = add_command(group, "call-add", "Add one call by hand", _call_add)
    call_add.add_argument("performance_id", type=int)
    call_add.add_argument("person")
    call_add.add_argument("kind", choices=show.CALL_KINDS)
    call_add.add_argument("--offset", type=int)
    call_add.add_argument("--note", default="")
    call_list = add_command(group, "call-list", "Show the call sheet", _call_list)
    call_list.add_argument("performance_id", type=int)
    signin = add_command(group, "call-signin", "Sign a call in", _call_signin)
    signin.add_argument("id", type=int)
    signin.add_argument("at")
    signout = add_command(group, "call-signout", "Sign a call out", _call_signout)
    signout.add_argument("id", type=int)
    signout.add_argument("at")
    absent = add_command(group, "call-absent", "Mark a call absent", _call_absent)
    absent.add_argument("id", type=int)
    absent.add_argument("now")
    excuse = add_command(group, "call-excuse", "Excuse a call", _call_excuse)
    excuse.add_argument("id", type=int)
    summary = add_command(group, "call-summary", "Attendance summary", _call_summary)
    summary.add_argument("performance_id", type=int)
    history = add_command(group, "call-history", "Person reliability", _call_history)
    history.add_argument("person")


def _report_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--filed-by")
    parser.add_argument("--house-open")
    parser.add_argument("--curtain-up")
    parser.add_argument("--interval-start")
    parser.add_argument("--interval-end")
    parser.add_argument("--curtain-down")
    parser.add_argument("--audience", type=int)
    parser.add_argument("--latecomers", type=int)
    parser.add_argument("--walkouts", type=int)
    parser.add_argument("--summary")
    parser.add_argument("--notes")


def _report_add(ctx: Context, args: argparse.Namespace) -> Result:
    report = show.add_report(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        filed_by_code=args.filed_by,
        house_open_at=args.house_open,
        curtain_up_at=args.curtain_up,
        interval_start_at=args.interval_start,
        interval_end_at=args.interval_end,
        curtain_down_at=args.curtain_down,
        audience_count=args.audience or 0,
        latecomers=args.latecomers or 0,
        walkouts=args.walkouts or 0,
        summary=args.summary or "",
        notes=args.notes or "",
    )
    return Result(report, _report_text(report))


def _report_show(ctx: Context, args: argparse.Namespace) -> Result:
    report = show.get_report(ctx.conn, args.performance_id)
    return Result(report, _report_text(report))


def _report_update(ctx: Context, args: argparse.Namespace) -> Result:
    report = show.update_report(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        house_open_at=args.house_open,
        curtain_up_at=args.curtain_up,
        interval_start_at=args.interval_start,
        interval_end_at=args.interval_end,
        curtain_down_at=args.curtain_down,
        audience_count=args.audience,
        latecomers=args.latecomers,
        walkouts=args.walkouts,
        summary=args.summary,
        notes=args.notes,
    )
    return Result(report, _report_text(report))


def _report_file(ctx: Context, args: argparse.Namespace) -> Result:
    report = show.file_report(ctx.conn, ctx.require_actor(), args.performance_id, filed_at=args.at)
    return Result(report, _report_text(report))


def _report_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = show.list_reports(ctx.conn, production_code=args.production, status=args.status)
    text = table(
        rows,
        [
            ("performance_id", "Perf"),
            ("production_code", "Production"),
            ("scheduled_curtain", "Curtain"),
            ("status", "Status"),
            ("audience_count", "Audience"),
            ("actual_runtime_minutes", "Runtime"),
            ("variance_minutes", "Variance"),
            ("open_incident_count", "Open inc."),
        ],
    )
    return Result(rows, text)


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    incident = show.add_incident(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        occurred_at=args.occurred_at,
        category=args.category,
        severity=args.severity,
        description=args.description,
        action_taken=args.action,
        follow_up_required=args.follow_up,
    )
    return Result(incident, _incident_table([incident]))


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    incident = show.resolve_incident(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        resolved_at=args.resolved_at,
        action_taken=args.action,
    )
    return Result(incident, _incident_table([incident]))


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = show.list_incidents(
        ctx.conn,
        performance_id=args.performance,
        status=args.status,
        severity=args.severity,
    )
    return Result(rows, _incident_table(rows))


def _call_generate(ctx: Context, args: argparse.Namespace) -> Result:
    offsets = {
        kind: getattr(args, f"{kind}_offset")
        for kind in show.CALL_KINDS
        if getattr(args, f"{kind}_offset") is not None
    }
    result = show.generate_calls(
        ctx.conn, ctx.require_actor(), args.performance_id, offsets=offsets
    )
    text = (
        f"Call sheet for {result['production_code']} performance"
        f" #{result['performance_id']} (curtain {result['curtain']}):"
        f" {result['created']} created, {result['existing']} already present.\n"
        + _call_table(result["calls"])
    )
    return Result(result, text)


def _call_add(ctx: Context, args: argparse.Namespace) -> Result:
    call = show.add_call(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        person_code=args.person,
        call_kind=args.kind,
        offset_minutes=args.offset,
        note=args.note,
    )
    return Result(call, _call_table([call]))


def _call_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = show.list_calls(ctx.conn, args.performance_id)
    return Result(rows, _call_table(rows))


def _call_signin(ctx: Context, args: argparse.Namespace) -> Result:
    call = show.sign_in(ctx.conn, ctx.require_actor(), args.id, at=args.at)
    return Result(call, _call_table([call]))


def _call_signout(ctx: Context, args: argparse.Namespace) -> Result:
    call = show.sign_out(ctx.conn, ctx.require_actor(), args.id, at=args.at)
    return Result(call, _call_table([call]))


def _call_absent(ctx: Context, args: argparse.Namespace) -> Result:
    call = show.mark_absent(ctx.conn, ctx.require_actor(), args.id, now=args.now)
    return Result(call, _call_table([call]))


def _call_excuse(ctx: Context, args: argparse.Namespace) -> Result:
    call = show.excuse_call(ctx.conn, ctx.require_actor(), args.id)
    return Result(call, _call_table([call]))


def _call_summary(ctx: Context, args: argparse.Namespace) -> Result:
    summary = show.call_summary(ctx.conn, args.performance_id)
    lines = [
        f"Calls for {summary['production_code']} performance"
        f" #{summary['performance_id']} (curtain {summary['curtain']}):"
        f" {summary['total_calls']} called, {summary['present']} present"
        f" ({summary['late']} late, {summary['late_minutes_total']} late minutes),"
        f" {summary['absent']} absent, {summary['excused']} excused,"
        f" {summary['expected']} still expected.",
        _call_table(summary["calls"]),
    ]
    return Result(summary, "\n".join(lines))


def _call_history(ctx: Context, args: argparse.Namespace) -> Result:
    history = show.person_reliability(ctx.conn, args.person)
    lines = [
        f"{history['person_code']} ({history['person_name']}):"
        f" {history['total_calls']} call(s), {history['present']} present,"
        f" {history['late']} late ({format_bp(int(history['late_rate_bp']))}),"
        f" {history['absent']} absent"
        f" ({format_bp(int(history['absence_rate_bp']))}),"
        f" {history['excused']} excused, {history['pending']} pending;"
        f" average lateness {history['average_late_minutes']} min.",
        _call_table(history["calls"]),
    ]
    return Result(history, "\n".join(lines))
