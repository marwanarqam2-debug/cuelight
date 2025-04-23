"""CLI commands for child performance licensing and chaperones."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import childlicence
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table


def register(subparsers: Any) -> None:
    """Register the ``childlicence`` command group."""
    group = add_group(subparsers, "childlicence", "Child licensing and chaperones")

    child = add_command(group, "child-add", "Register a child performer", _child_add)
    child.add_argument("code")
    child.add_argument("name")
    child.add_argument("date_of_birth")
    child.add_argument("registered_on")
    child.add_argument("--guardian-name", default="")
    child.add_argument("--guardian-contact", default="")

    children = add_command(group, "children", "List child performers", _child_list)
    children.add_argument("--status", choices=childlicence.CHILD_STATUSES)
    children.add_argument("--as-of")

    child_show = add_command(group, "child-show", "Show one child performer", _child_show)
    child_show.add_argument("code")
    child_show.add_argument("--as-of")

    child_status = add_command(group, "child-status", "Activate/deactivate a child", _child_status)
    child_status.add_argument("code")
    child_status.add_argument("status", choices=childlicence.CHILD_STATUSES)

    licence = add_command(group, "licence-add", "Record a child licence", _licence_add)
    licence.add_argument("code")
    licence.add_argument("child")
    licence.add_argument("authority")
    licence.add_argument("licence_number")
    licence.add_argument("valid_from_on")
    licence.add_argument("valid_to_on")
    licence.add_argument("max_minutes_per_day", type=int)
    licence.add_argument("max_days_per_week", type=int)
    licence.add_argument("--conditions", default="")

    licences = add_command(group, "licences", "List licences", _licence_list)
    licences.add_argument("--child")
    licences.add_argument("--status", choices=childlicence.LICENCE_STATUSES)

    licence_show = add_command(group, "licence-show", "Show one licence", _licence_show)
    licence_show.add_argument("code")

    licence_status = add_command(
        group, "licence-status", "Suspend/reactivate/revoke a licence", _licence_status
    )
    licence_status.add_argument("code")
    licence_status.add_argument("status", choices=childlicence.LICENCE_STATUSES)

    chaperone = add_command(group, "chaperone-add", "Register a chaperone", _chaperone_add)
    chaperone.add_argument("code")
    chaperone.add_argument("name")
    chaperone.add_argument("licence_number")
    chaperone.add_argument("valid_from_on")
    chaperone.add_argument("valid_to_on")
    chaperone.add_argument("--max-children", type=int, default=12)

    chaperones = add_command(group, "chaperones", "List chaperones", _chaperone_list)
    chaperones.add_argument("--status", choices=childlicence.CHAPERONE_STATUSES)

    chaperone_show = add_command(group, "chaperone-show", "Show one chaperone", _chaperone_show)
    chaperone_show.add_argument("code")

    chaperone_status = add_command(
        group, "chaperone-status", "Suspend/reactivate/retire a chaperone", _chaperone_status
    )
    chaperone_status.add_argument("code")
    chaperone_status.add_argument("status", choices=childlicence.CHAPERONE_STATUSES)

    assign = add_command(group, "assign", "Assign a child to a call", _assign)
    assign.add_argument("code")
    assign.add_argument("child")
    assign.add_argument("licence")
    assign.add_argument("chaperone")
    assign.add_argument("production")
    assign.add_argument("kind", choices=childlicence.ASSIGNMENT_KINDS)
    assign.add_argument("starts_at")
    assign.add_argument("ends_at")

    assignments = add_command(group, "assignments", "List assignments", _assignment_list)
    assignments.add_argument("--child")
    assignments.add_argument("--chaperone")
    assignments.add_argument("--production")
    assignments.add_argument("--kind", choices=childlicence.ASSIGNMENT_KINDS)
    assignments.add_argument("--status", choices=childlicence.ASSIGNMENT_STATUSES)

    assignment_show = add_command(group, "assignment-show", "Show one assignment", _assignment_show)
    assignment_show.add_argument("code")

    cancel = add_command(group, "assignment-cancel", "Cancel an assignment", _cancel)
    cancel.add_argument("code")
    cancel.add_argument("--reason", default="")

    sign_in = add_command(group, "sign-in", "Sign a child in", _sign_in)
    sign_in.add_argument("code")
    sign_in.add_argument("at")

    sign_out = add_command(group, "sign-out", "Sign a child out", _sign_out)
    sign_out.add_argument("code")
    sign_out.add_argument("at")

    no_show = add_command(group, "no-show", "Mark a no-show", _no_show)
    no_show.add_argument("code")
    no_show.add_argument("at")

    expiry = add_command(group, "expiry-report", "Licence expiries", _expiry_report)
    expiry.add_argument("as_of")
    expiry.add_argument("--within-days", type=int, default=30)

    hours = add_command(group, "hours-report", "Hours by child for a week", _hours_report)
    hours.add_argument("week_from_on")

    digest = add_command(group, "digest", "Compliance digest", _digest)
    digest.add_argument("as_of")


def _child_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Child"),
            ("name", "Name"),
            ("date_of_birth", "Born"),
            ("age", "Age"),
            ("latest_finish", "Latest finish"),
            ("active_licences", "Licences"),
            ("assignments", "Assignments"),
            ("status", "Status"),
        ],
    )


def _child_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.add_child(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        date_of_birth=args.date_of_birth,
        registered_on=args.registered_on,
        guardian_name=args.guardian_name,
        guardian_contact=args.guardian_contact,
    )
    return Result(
        data,
        f"Child performer {data['code']} ({data['name']}), age {data['age']},"
        f" latest finish {data['latest_finish']}.",
    )


def _child_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = childlicence.list_children(ctx.conn, status=args.status, as_of=args.as_of)
    return Result(rows, _child_table(rows))


def _child_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.get_child(ctx.conn, args.code, as_of=args.as_of)
    return Result(data, _child_table([data]))


def _child_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.set_child_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Child performer {data['code']} is now {data['status']}.")


def _licence_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Licence"),
            ("child_code", "Child"),
            ("authority", "Authority"),
            ("licence_number", "Number"),
            ("valid_from_on", "From"),
            ("valid_to_on", "To"),
            ("max_minutes_per_day", "Min/day"),
            ("max_days_per_week", "Days/week"),
            ("assignments", "Assignments"),
            ("status", "Status"),
        ],
    )


def _licence_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.add_licence(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        child_code=args.child,
        authority=args.authority,
        licence_number=args.licence_number,
        valid_from_on=args.valid_from_on,
        valid_to_on=args.valid_to_on,
        max_minutes_per_day=args.max_minutes_per_day,
        max_days_per_week=args.max_days_per_week,
        conditions=args.conditions,
    )
    return Result(
        data,
        f"Licence {data['code']} for {data['child_code']}:"
        f" {data['max_minutes_per_day']} minutes/day,"
        f" {data['max_days_per_week']} day(s)/week,"
        f" {data['valid_from_on']} to {data['valid_to_on']}.",
    )


def _licence_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = childlicence.list_licences(ctx.conn, child_code=args.child, status=args.status)
    return Result(rows, _licence_table(rows))


def _licence_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.get_licence(ctx.conn, args.code)
    lines = [_licence_table([data])]
    if data["conditions"]:
        lines.append(f"Conditions: {data['conditions']}")
    return Result(data, "\n".join(lines))


def _licence_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.set_licence_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Licence {data['code']} is now {data['status']}.")


def _chaperone_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Chaperone"),
            ("name", "Name"),
            ("licence_number", "Licence"),
            ("valid_from_on", "From"),
            ("valid_to_on", "To"),
            ("max_children", "Ratio cap"),
            ("assignments", "Assignments"),
            ("children", "Children"),
            ("status", "Status"),
        ],
    )


def _chaperone_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.add_chaperone(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        licence_number=args.licence_number,
        valid_from_on=args.valid_from_on,
        valid_to_on=args.valid_to_on,
        max_children=args.max_children,
    )
    return Result(
        data,
        f"Chaperone {data['code']} ({data['name']}), ratio capacity"
        f" 1:{data['max_children']}, licensed to {data['valid_to_on']}.",
    )


def _chaperone_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = childlicence.list_chaperones(ctx.conn, status=args.status)
    return Result(rows, _chaperone_table(rows))


def _chaperone_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.get_chaperone(ctx.conn, args.code)
    return Result(data, _chaperone_table([data]))


def _chaperone_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.set_chaperone_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Chaperone {data['code']} is now {data['status']}.")


def _assignment_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Assignment"),
            ("child_code", "Child"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("scheduled_minutes", "Minutes"),
            ("actual_minutes", "Actual"),
            ("chaperone_code", "Chaperone"),
            ("status", "Status"),
        ],
    )


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.add_assignment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        child_code=args.child,
        licence_code=args.licence,
        chaperone_code=args.chaperone,
        production_code=args.production,
        kind=args.kind,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
    )
    return Result(
        data,
        f"Assignment {data['code']}: {data['child_code']} {data['kind']}"
        f" {data['starts_at']} to {data['ends_at']}"
        f" ({data['scheduled_minutes']} minutes), chaperone"
        f" {data['chaperone_code']}.",
    )


def _assignment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = childlicence.list_assignments(
        ctx.conn,
        child_code=args.child,
        chaperone_code=args.chaperone,
        production_code=args.production,
        kind=args.kind,
        status=args.status,
    )
    return Result(rows, _assignment_table(rows))


def _assignment_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.get_assignment(ctx.conn, args.code)
    lines = [
        _assignment_table([data]),
        f"Age {data['age']}, latest finish {data['latest_finish']};"
        f" signed in {data['signed_in_at'] or '-'},"
        f" signed out {data['signed_out_at'] or '-'}.",
    ]
    return Result(data, "\n".join(lines))


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.cancel_assignment(
        ctx.conn, ctx.require_actor(), args.code, reason=args.reason
    )
    return Result(data, f"Assignment {data['code']} cancelled.")


def _sign_in(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.sign_in(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(
        data, f"{data['child_code']} signed in at {data['signed_in_at']} for {data['code']}."
    )


def _sign_out(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.sign_out(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(
        data,
        f"{data['child_code']} signed out at {data['signed_out_at']}:"
        f" {data['actual_minutes']} actual minutes.",
    )


def _no_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.mark_no_show(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(data, f"Assignment {data['code']} marked no-show.")


def _expiry_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.expiry_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    lines = [
        f"As of {data['as_of']}, within {data['within_days']} day(s):"
        f" {data['licence_count']} child licence(s) and"
        f" {data['chaperone_count']} chaperone licence(s) expiring"
        f" ({data['expired_count']} already expired).",
        table(
            data["licences"],
            [
                ("code", "Licence"),
                ("child_code", "Child"),
                ("valid_to_on", "Expires"),
                ("days_left", "Days left"),
            ],
        ),
        table(
            data["chaperones"],
            [
                ("code", "Chaperone"),
                ("name", "Name"),
                ("valid_to_on", "Expires"),
                ("days_left", "Days left"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _hours_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.hours_report(ctx.conn, week_from_on=args.week_from_on)
    lines = [
        f"Week {data['week_from_on']} to {data['week_to_on']}:"
        f" {data['scheduled_minutes']} scheduled minute(s),"
        f" {data['actual_minutes']} actual, across"
        f" {data['child_count']} child(ren)"
        f" ({data['near_cap_children']} near cap).",
        table(
            data["children"],
            [
                ("child_code", "Child"),
                ("days_worked", "Days"),
                ("assignments", "Calls"),
                ("scheduled_minutes", "Scheduled"),
                ("actual_minutes", "Actual"),
                ("weekly_allowance_minutes", "Allowance"),
                ("near_cap", "Near cap"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = childlicence.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['active_children']} active child(ren),"
        f" {data['active_licences']} licence(s),"
        f" {data['active_chaperones']} chaperone(s);"
        f" {data['expiring_licences']} licence(s) and"
        f" {data['expiring_chaperone_licences']} chaperone licence(s)"
        f" expiring within 30 days ({data['expired_licences']} expired),"
        f" {data['near_cap_children']} child(ren) near cap this week,"
        f" {data['unsigned_finished_calls']} unsigned finished call(s),"
        f" {data['open_sign_ins']} open sign-in(s),"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
