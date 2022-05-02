"""CLI commands for front-of-house staffing."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import foh
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _shift_text(shift: dict[str, Any]) -> str:
    shown = dict(shift)
    shown["rate"] = format_cents(int(shift["hourly_rate_cents"]))
    return key_values(
        shown,
        [
            ("id", "Shift"),
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("role", "Role"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("planned_minutes", "Planned (min)"),
            ("needed_count", "Needed"),
            ("assigned_count", "Assigned"),
            ("confirmed_count", "Confirmed"),
            ("completed_count", "Completed"),
            ("shortfall", "Shortfall"),
            ("rate", "Hourly rate"),
            ("status", "Status"),
            ("notes", "Notes"),
        ],
    )


def _shift_table(shifts: list[dict[str, Any]]) -> str:
    shown = []
    for shift in shifts:
        row = dict(shift)
        row["rate"] = format_cents(int(shift["hourly_rate_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("performance_id", "Perf"),
            ("production_code", "Production"),
            ("role", "Role"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("needed_count", "Need"),
            ("confirmed_count", "Conf"),
            ("shortfall", "Short"),
            ("rate", "Rate"),
            ("status", "Status"),
        ],
    )


def _assignment_table(assignments: list[dict[str, Any]]) -> str:
    shown = []
    for assignment in assignments:
        row = dict(assignment)
        row["pay"] = format_cents(int(assignment["pay_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("shift_id", "Shift"),
            ("person_code", "Person"),
            ("role", "Role"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("status", "Status"),
            ("hours_worked_minutes", "Worked (min)"),
            ("pay", "Pay"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``foh`` command group."""
    group = add_group(subparsers, "foh", "Front-of-house staffing")
    shift_add = add_command(group, "shift-add", "Plan a shift", _shift_add)
    shift_add.add_argument("performance_id", type=int)
    shift_add.add_argument("role", choices=foh.FOH_ROLES)
    shift_add.add_argument("starts_at")
    shift_add.add_argument("ends_at")
    shift_add.add_argument("--needed", type=int, default=1)
    shift_add.add_argument("--rate", default="0")
    shift_add.add_argument("--notes", default="")
    shift_list = add_command(group, "shift-list", "List shifts", _shift_list)
    shift_list.add_argument("--performance", type=int)
    shift_list.add_argument("--role", choices=foh.FOH_ROLES)
    shift_list.add_argument("--status", choices=foh.SHIFT_STATUSES)
    shift_show = add_command(group, "shift-show", "Show one shift", _shift_show)
    shift_show.add_argument("id", type=int)
    shift_cancel = add_command(group, "shift-cancel", "Cancel a shift", _shift_cancel)
    shift_cancel.add_argument("id", type=int)
    shift_close = add_command(group, "shift-close", "Close a settled shift", _shift_close)
    shift_close.add_argument("id", type=int)

    assign = add_command(group, "assign", "Assign a person to a shift", _assign)
    assign.add_argument("shift_id", type=int)
    assign.add_argument("person")
    assign.add_argument("--note", default="")
    for name, help_text, handler in (
        ("confirm", "Confirm an assignment", _confirm),
        ("decline", "Decline an assignment", _decline),
        ("no-show", "Mark an assignment no-show", _no_show),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)
    complete = add_command(group, "complete", "Complete and pay an assignment", _complete)
    complete.add_argument("id", type=int)
    complete.add_argument("--worked-minutes", type=int)
    assignments = add_command(group, "assignments", "List assignments", _assignments)
    assignments.add_argument("--shift", type=int)
    assignments.add_argument("--person")
    assignments.add_argument("--status", choices=foh.ASSIGNMENT_STATUSES)

    coverage = add_command(group, "coverage", "Coverage for a performance", _coverage)
    coverage.add_argument("performance_id", type=int)
    payroll = add_command(group, "payroll", "Payroll over a period", _payroll)
    payroll.add_argument("starts_on")
    payroll.add_argument("ends_on")
    payroll.add_argument("--person")
    understaffed = add_command(
        group, "understaffed", "Upcoming understaffed performances", _understaffed
    )
    understaffed.add_argument("as_of")


def _shift_add(ctx: Context, args: argparse.Namespace) -> Result:
    shift = foh.add_shift(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        role=args.role,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        needed_count=args.needed,
        hourly_rate_cents=parse_cents(args.rate, "rate"),
        notes=args.notes,
    )
    return Result(shift, _shift_text(shift))


def _shift_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = foh.list_shifts(
        ctx.conn, performance_id=args.performance, role=args.role, status=args.status
    )
    return Result(rows, _shift_table(rows))


def _shift_show(ctx: Context, args: argparse.Namespace) -> Result:
    shift = foh.get_shift(ctx.conn, args.id)
    return Result(shift, _shift_text(shift))


def _shift_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    shift = foh.cancel_shift(ctx.conn, ctx.require_actor(), args.id)
    return Result(shift, _shift_text(shift))


def _shift_close(ctx: Context, args: argparse.Namespace) -> Result:
    shift = foh.close_shift(ctx.conn, ctx.require_actor(), args.id)
    return Result(shift, _shift_text(shift))


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = foh.assign(
        ctx.conn,
        ctx.require_actor(),
        shift_id=args.shift_id,
        person_code=args.person,
        note=args.note,
    )
    return Result(assignment, _assignment_table([assignment]))


def _confirm(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = foh.confirm(ctx.conn, ctx.require_actor(), args.id)
    return Result(assignment, _assignment_table([assignment]))


def _decline(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = foh.decline(ctx.conn, ctx.require_actor(), args.id)
    return Result(assignment, _assignment_table([assignment]))


def _no_show(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = foh.no_show(ctx.conn, ctx.require_actor(), args.id)
    return Result(assignment, _assignment_table([assignment]))


def _complete(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = foh.complete(
        ctx.conn, ctx.require_actor(), args.id, worked_minutes=args.worked_minutes
    )
    text = (
        _assignment_table([assignment]) + f"\nPay {format_cents(int(assignment['pay_cents']))}:"
        f" {assignment['straight_minutes']} straight minute(s),"
        f" {assignment['overtime_minutes']} overtime minute(s) at time-and-a-half."
    )
    return Result(assignment, text)


def _assignments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = foh.list_assignments(
        ctx.conn, shift_id=args.shift, person_code=args.person, status=args.status
    )
    return Result(rows, _assignment_table(rows))


def _coverage(ctx: Context, args: argparse.Namespace) -> Result:
    report = foh.coverage(ctx.conn, args.performance_id)
    lines = [
        f"FOH coverage for {report['production_code']} performance"
        f" #{report['performance_id']} (doors {report['doors_at']},"
        f" curtain {report['curtain']}): {report['confirmed_total']}/"
        f"{report['needed_total']} confirmed,"
        f" shortfall {report['shortfall_total']}."
    ]
    if report["roles"]:
        lines.append(
            table(
                report["roles"],
                [
                    ("role", "Role"),
                    ("needed", "Needed"),
                    ("assigned", "Assigned"),
                    ("confirmed", "Confirmed"),
                    ("shortfall", "Shortfall"),
                ],
            )
        )
    lines.extend(f"warning: {warning}" for warning in report["warnings"])
    return Result(report, "\n".join(lines))


def _payroll(ctx: Context, args: argparse.Namespace) -> Result:
    report = foh.payroll(
        ctx.conn, starts_on=args.starts_on, ends_on=args.ends_on, person_code=args.person
    )
    shown = []
    for row in report["people"]:
        entry = dict(row)
        entry["pay"] = format_cents(int(row["pay_cents"]))
        shown.append(entry)
    lines = [
        f"FOH payroll {report['starts_on']}..{report['ends_on']}:"
        f" {report['shifts_total']} shift(s),"
        f" {report['worked_minutes_total']} worked minute(s),"
        f" {format_cents(int(report['pay_total_cents']))} total.",
        table(
            shown,
            [
                ("person_code", "Person"),
                ("person_name", "Name"),
                ("shifts", "Shifts"),
                ("worked_minutes", "Worked (min)"),
                ("pay", "Pay"),
            ],
        ),
    ]
    return Result(report, "\n".join(lines))


def _understaffed(ctx: Context, args: argparse.Namespace) -> Result:
    rows = foh.understaffed(ctx.conn, as_of=args.as_of)
    text = table(
        rows,
        [
            ("performance_id", "Perf"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("needed_total", "Needed"),
            ("confirmed_total", "Confirmed"),
            ("shortfall_total", "Shortfall"),
            ("house_manager_confirmed", "House mgr"),
        ],
    )
    return Result(rows, text)
