"""CLI commands for young performers, licences and chaperones."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import young
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table


def _young_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("person_code", "Code"),
            ("person_name", "Name"),
            ("date_of_birth", "Born"),
            ("eighteenth_birthday", "Turns 18"),
            ("guardian_name", "Guardian"),
            ("school_name", "School"),
            ("granted_licences", "Licences"),
            ("performances_booked", "Perfs booked"),
        ],
    )


def _licence_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("person_code", "Performer"),
            ("production_code", "Production"),
            ("authority", "Authority"),
            ("licence_ref", "Ref"),
            ("valid_from", "From"),
            ("valid_to", "To"),
            ("max_performances", "Max perfs"),
            ("performances_used", "Used"),
            ("performances_remaining", "Left"),
            ("max_hours_per_week", "Hrs/week"),
            ("status", "Status"),
        ],
    )


def _chaperone_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("person_code", "Code"),
            ("person_name", "Name"),
            ("licence_ref", "Licence ref"),
            ("valid_from", "From"),
            ("valid_to", "To"),
            ("max_children", "Max children"),
            ("calls_booked", "Calls"),
            ("children_supervised", "Children"),
            ("status", "Status"),
        ],
    )


def _call_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("person_code", "Performer"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("minutes", "Minutes"),
            ("chaperone_code", "Chaperone"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``young`` command group."""
    group = add_group(subparsers, "young", "Young performers, licences, chaperones")

    register_cmd = add_command(group, "register", "Register a young performer", _register)
    register_cmd.add_argument("person")
    register_cmd.add_argument("date_of_birth")
    register_cmd.add_argument("guardian_name")
    register_cmd.add_argument("--guardian-contact", default="")
    register_cmd.add_argument("--school", default="")
    register_cmd.add_argument("--medical-notes", default="")

    add_command(group, "list", "List young performers", _list)

    apply_cmd = add_command(group, "licence-apply", "Apply for a licence", _licence_apply)
    apply_cmd.add_argument("person")
    apply_cmd.add_argument("production")
    apply_cmd.add_argument("authority")
    apply_cmd.add_argument("valid_from")
    apply_cmd.add_argument("valid_to")
    apply_cmd.add_argument("max_performances", type=int)
    apply_cmd.add_argument("--max-hours-per-week", type=int, default=12)
    apply_cmd.add_argument("--ref", default="")
    apply_cmd.add_argument("--conditions", default="")

    status_cmd = add_command(group, "licence-status", "Grant/refuse/revoke/expire", _licence_status)
    status_cmd.add_argument("licence_id", type=int)
    status_cmd.add_argument("status", choices=young.LICENCE_STATUSES)
    status_cmd.add_argument("--ref", default="")

    licence_list = add_command(group, "licence-list", "List licences", _licence_list)
    licence_list.add_argument("--person")
    licence_list.add_argument("--production")
    licence_list.add_argument("--status", choices=young.LICENCE_STATUSES)

    chap_add = add_command(group, "chaperone-add", "Register a chaperone", _chaperone_add)
    chap_add.add_argument("person")
    chap_add.add_argument("licence_ref")
    chap_add.add_argument("valid_from")
    chap_add.add_argument("valid_to")
    chap_add.add_argument("--max-children", type=int, default=12)

    chap_status = add_command(
        group, "chaperone-status", "Suspend/retire/reactivate", _chaperone_status
    )
    chap_status.add_argument("person")
    chap_status.add_argument("status", choices=young.CHAPERONE_STATUSES)

    add_command(group, "chaperone-list", "List chaperones", _chaperone_list)

    call_add = add_command(group, "call-add", "Schedule a licensed call", _call_add)
    call_add.add_argument("licence_id", type=int)
    call_add.add_argument("chaperone")
    call_add.add_argument("starts_at")
    call_add.add_argument("ends_at")
    call_add.add_argument("--kind", choices=young.CALL_KINDS, default="performance")
    call_add.add_argument("--performance-id", type=int)
    call_add.add_argument("--school-approved", action="store_true")
    call_add.add_argument("--notes", default="")

    call_status = add_command(group, "call-status", "Complete/no-show/cancel a call", _call_status)
    call_status.add_argument("call_id", type=int)
    call_status.add_argument("status", choices=young.CALL_STATUSES)

    call_list = add_command(group, "call-list", "List calls", _call_list)
    call_list.add_argument("--person")
    call_list.add_argument("--production")
    call_list.add_argument("--status", choices=young.CALL_STATUSES)
    call_list.add_argument("--since")
    call_list.add_argument("--until")

    report = add_command(group, "report", "Young-performer reports", _report)
    report.add_argument("kind", choices=("statement", "compliance", "production", "chaperones"))
    report.add_argument("--person")
    report.add_argument("--production")
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=30)
    report.add_argument("--since")
    report.add_argument("--until")


def _register(ctx: Context, args: argparse.Namespace) -> Result:
    row = young.register_young(
        ctx.conn,
        ctx.require_actor(),
        args.person,
        date_of_birth=args.date_of_birth,
        guardian_name=args.guardian_name,
        guardian_contact=args.guardian_contact,
        school_name=args.school,
        medical_notes=args.medical_notes,
    )
    return Result(row, _young_table([row]))


def _list(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = young.list_young(ctx.conn)
    return Result(rows, _young_table(rows))


def _licence_apply(ctx: Context, args: argparse.Namespace) -> Result:
    row = young.apply_licence(
        ctx.conn,
        ctx.require_actor(),
        args.person,
        args.production,
        authority=args.authority,
        valid_from=args.valid_from,
        valid_to=args.valid_to,
        max_performances=args.max_performances,
        max_hours_per_week=args.max_hours_per_week,
        licence_ref=args.ref,
        conditions=args.conditions,
    )
    return Result(row, _licence_table([row]))


def _licence_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = young.set_licence_status(
        ctx.conn, ctx.require_actor(), args.licence_id, args.status, licence_ref=args.ref
    )
    return Result(row, _licence_table([row]))


def _licence_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = young.list_licences(
        ctx.conn, person_code=args.person, production_code=args.production, status=args.status
    )
    return Result(rows, _licence_table(rows))


def _chaperone_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = young.register_chaperone(
        ctx.conn,
        ctx.require_actor(),
        args.person,
        licence_ref=args.licence_ref,
        valid_from=args.valid_from,
        valid_to=args.valid_to,
        max_children=args.max_children,
    )
    return Result(row, _chaperone_table([row]))


def _chaperone_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = young.set_chaperone_status(ctx.conn, ctx.require_actor(), args.person, args.status)
    return Result(row, _chaperone_table([row]))


def _chaperone_list(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = young.list_chaperones(ctx.conn)
    return Result(rows, _chaperone_table(rows))


def _call_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = young.schedule_call(
        ctx.conn,
        ctx.require_actor(),
        args.licence_id,
        args.chaperone,
        kind=args.kind,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        performance_id=args.performance_id,
        school_absence_approved=args.school_approved,
        notes=args.notes,
    )
    return Result(row, _call_table([row]))


def _call_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = young.set_call_status(ctx.conn, ctx.require_actor(), args.call_id, args.status)
    return Result(row, _call_table([row]))


def _call_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = young.list_calls(
        ctx.conn,
        person_code=args.person,
        production_code=args.production,
        status=args.status,
        since=args.since,
        until=args.until,
    )
    return Result(rows, _call_table(rows))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "statement":
        if not args.person or not args.as_of:
            raise ValidationError("statement needs --person and --as-of", code="args_required")
        report = young.performer_statement(ctx.conn, args.person, as_of=args.as_of)
        text = (
            f"{report['person_name']} ({report['person_code']}), age {report['age']},"
            f" turns 18 {report['eighteenth_birthday']};"
            f" {report['performances_booked']} performance(s) booked,"
            f" {report['week_minutes_booked']} minute(s) this week\n"
            + _licence_table(report["licences"])
        )
        return Result(report, text)
    if args.kind == "compliance":
        if not args.as_of:
            raise ValidationError("compliance needs --as-of", code="date_required")
        report = young.compliance_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
        text = (
            f"As of {report['as_of']}: {len(report['licences_expiring'])} licence(s)"
            f" expiring within {report['within_days']}d,"
            f" {len(report['licences_lapsed_but_granted'])} lapsed,"
            f" {len(report['licences_near_performance_cap'])} near cap,"
            f" {len(report['chaperones_expiring'])} chaperone licence(s) expiring;"
            f" {report['upcoming_calls']} upcoming call(s)"
            f" ({report['upcoming_performances']} performances)"
        )
        if report["licences_expiring"]:
            text += "\n" + _licence_table(report["licences_expiring"])
        return Result(report, text)
    if args.kind == "production":
        if not args.production:
            raise ValidationError("production report needs --production", code="args_required")
        report = young.production_report(ctx.conn, args.production)
        kinds = ", ".join(f"{k} {v}" for k, v in report["calls_by_kind"].items())
        text = (
            f"{report['production_code']}: {report['young_performers']} young"
            f" performer(s), {report['granted']} granted licence(s),"
            f" {report['calls_booked']} call(s) booked"
            f" ({report['minutes_booked']} minutes)"
        )
        if kinds:
            text += f"\nBy kind: {kinds}"
        if report["licences"]:
            text += "\n" + _licence_table(report["licences"])
        return Result(report, text)
    if not args.since or not args.until:
        raise ValidationError("chaperones report needs --since and --until", code="window_required")
    report = young.chaperone_load(ctx.conn, since=args.since, until=args.until)
    text = table(
        report["chaperones"],
        [
            ("person_code", "Code"),
            ("person_name", "Name"),
            ("max_children", "Max children"),
            ("calls", "Calls"),
            ("children", "Children"),
        ],
    )
    return Result(report, text)
