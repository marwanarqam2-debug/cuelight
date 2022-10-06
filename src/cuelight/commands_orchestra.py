"""CLI commands for the orchestra: chairs, rosters, parts."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import orchestra
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents, parse_percent_bp


def _chair_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for chair in rows:
        row = dict(chair)
        row["doubling"] = ",".join(chair["doubling"]) or "-"
        row["fee"] = format_cents(int(chair["fee_cents"]))
        row["cost"] = format_cents(int(chair["performance_cost_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("instrument", "Instrument"),
            ("chair_no", "Chair"),
            ("is_principal", "Principal"),
            ("doubling", "Doubling"),
            ("fee", "Fee"),
            ("cost", "Full cost"),
            ("regular_code", "Regular"),
            ("status", "Status"),
        ],
    )


def _roster_text(roster: dict[str, Any]) -> str:
    shown = []
    for line in roster["lines"]:
        row = dict(line)
        row["total"] = format_cents(int(line["total_cents"]))
        row["premium"] = format_cents(int(line["deputy_premium_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("instrument", "Instrument"),
            ("chair_no", "Chair"),
            ("person_code", "Player"),
            ("kind", "Kind"),
            ("premium", "Premium"),
            ("total", "Total"),
        ],
    )
    text += (
        f"\nPerformance #{roster['performance_id']} ({roster['starts_at']}),"
        f" {roster['status']}: {roster['filled']}/{roster['chairs']} chairs filled,"
        f" pit cost {format_cents(int(roster['total_cents']))}"
    )
    return text


def _part_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for part in rows:
        row = dict(part)
        row["hire"] = format_cents(int(part["hire_fee_cents"]))
        row["charges"] = format_cents(int(part["charges_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("instrument", "Instrument"),
            ("copies", "Copies"),
            ("out_count", "Out"),
            ("lost_count", "Lost"),
            ("available", "Available"),
            ("hire", "Hire"),
            ("charges", "Charges"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``orchestra`` command group."""
    group = add_group(subparsers, "orchestra", "Pit chairs, deputies, rosters, parts")

    chair_add = add_command(group, "chair-add", "Add a pit chair", _chair_add)
    chair_add.add_argument("production")
    chair_add.add_argument("instrument")
    chair_add.add_argument("chair_no", type=int)
    chair_add.add_argument("--principal", action="store_true")
    chair_add.add_argument("--doubling", default="", help="comma list, e.g. piccolo,alto-flute")
    chair_add.add_argument("--fee", default="0")
    chair_add.add_argument("--rehearsal-fee", default="0")
    chair_add.add_argument("--doubling-fee", default="0")
    chair_add.add_argument("--cartage", default="0")

    chair_status = add_command(group, "chair-status", "Cut/restore a chair", _chair_status)
    chair_status.add_argument("production")
    chair_status.add_argument("instrument")
    chair_status.add_argument("chair_no", type=int)
    chair_status.add_argument("status", choices=orchestra.CHAIR_STATUSES)

    chair_list = add_command(group, "chair-list", "List chairs", _chair_list)
    chair_list.add_argument("production")
    chair_list.add_argument("--include-cut", action="store_true")

    assign = add_command(group, "assign", "Put a player in a chair", _assign)
    assign.add_argument("production")
    assign.add_argument("instrument")
    assign.add_argument("chair_no", type=int)
    assign.add_argument("person")
    assign.add_argument("starts_on")
    assign.add_argument("--kind", choices=orchestra.ASSIGNMENT_KINDS, default="regular")
    assign.add_argument("--ends-on")

    assign_end = add_command(group, "assign-end", "End an assignment", _assign_end)
    assign_end.add_argument("assignment_id", type=int)
    assign_end.add_argument("ends_on")

    assign_list = add_command(group, "assign-list", "List assignments", _assign_list)
    assign_list.add_argument("production")

    roster_build = add_command(group, "roster-build", "Build a performance roster", _roster_build)
    roster_build.add_argument("performance_id", type=int)
    roster_build.add_argument("--deputy-premium", default="10")

    roster_show = add_command(group, "roster-show", "Show a roster", _roster_show)
    roster_show.add_argument("performance_id", type=int)

    roster_swap = add_command(group, "roster-swap", "Swap a roster player", _roster_swap)
    roster_swap.add_argument("performance_id", type=int)
    roster_swap.add_argument("instrument")
    roster_swap.add_argument("chair_no", type=int)
    roster_swap.add_argument("person")
    roster_swap.add_argument("--kind", choices=orchestra.ASSIGNMENT_KINDS, default="deputy")
    roster_swap.add_argument("--deputy-premium", default="10")

    roster_status = add_command(group, "roster-status", "Confirm/pay a roster", _roster_status)
    roster_status.add_argument("performance_id", type=int)
    roster_status.add_argument("status", choices=("confirmed", "paid"))
    roster_status.add_argument("--allow-vacant", action="store_true")
    roster_status.add_argument("--on")

    roster_delete = add_command(group, "roster-delete", "Discard a draft roster", _roster_delete)
    roster_delete.add_argument("performance_id", type=int)

    part_add = add_command(group, "part-add", "Register a music part set", _part_add)
    part_add.add_argument("production")
    part_add.add_argument("code")
    part_add.add_argument("title")
    part_add.add_argument("--instrument", default="")
    part_add.add_argument("--copies", type=int, default=1)
    part_add.add_argument("--hire-fee", default="0")
    part_add.add_argument("--replacement", default="0")

    part_list = add_command(group, "part-list", "List music parts", _part_list)
    part_list.add_argument("production")

    part_issue = add_command(group, "part-issue", "Issue a part copy", _part_issue)
    part_issue.add_argument("production")
    part_issue.add_argument("code")
    part_issue.add_argument("person")
    part_issue.add_argument("issued_on")
    part_issue.add_argument("--due-on")

    part_return = add_command(group, "part-return", "Take a part copy back", _part_return)
    part_return.add_argument("issue_id", type=int)
    part_return.add_argument("returned_on")

    part_lost = add_command(group, "part-lost", "Declare a part copy lost", _part_lost)
    part_lost.add_argument("issue_id", type=int)
    part_lost.add_argument("lost_on")

    part_set_return = add_command(
        group, "part-set-return", "Return a set to the library", _part_set_return
    )
    part_set_return.add_argument("production")
    part_set_return.add_argument("code")

    parts_out = add_command(group, "parts-out", "Part copies still out", _parts_out)
    parts_out.add_argument("--as-of")

    report = add_command(group, "report", "Orchestra reports", _report)
    report.add_argument("kind", choices=("production", "player", "vacancies"))
    report.add_argument("subject", nargs="?", help="production or person code")


def _chair_add(ctx: Context, args: argparse.Namespace) -> Result:
    chair = orchestra.add_chair(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        instrument=args.instrument,
        chair_no=args.chair_no,
        is_principal=args.principal,
        doubling=args.doubling,
        fee_cents=parse_cents(args.fee, "fee"),
        rehearsal_fee_cents=parse_cents(args.rehearsal_fee, "rehearsal fee"),
        doubling_fee_cents=parse_cents(args.doubling_fee, "doubling fee"),
        cartage_cents=parse_cents(args.cartage, "cartage"),
    )
    return Result(chair, _chair_table([chair]))


def _chair_status(ctx: Context, args: argparse.Namespace) -> Result:
    chair = orchestra.set_chair_status(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.instrument,
        args.chair_no,
        args.status,
    )
    return Result(chair, _chair_table([chair]))


def _chair_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = orchestra.list_chairs(ctx.conn, args.production, include_cut=args.include_cut)
    return Result(rows, _chair_table(rows))


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = orchestra.assign(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.instrument,
        args.chair_no,
        args.person,
        kind=args.kind,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
    )
    text = (
        f"Assignment #{assignment['id']}: {assignment['person_code']} as"
        f" {assignment['kind']} {assignment['instrument']} chair"
        f" {assignment['chair_no']} from {assignment['starts_on']}"
    )
    return Result(assignment, text)


def _assign_end(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = orchestra.end_assignment(
        ctx.conn, ctx.require_actor(), args.assignment_id, ends_on=args.ends_on
    )
    return Result(
        assignment,
        f"Assignment #{args.assignment_id} ({assignment['person_code']})"
        f" ended {assignment['ends_on']}",
    )


def _assign_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = orchestra.list_assignments(ctx.conn, args.production)
    text = table(
        rows,
        [
            ("id", "ID"),
            ("instrument", "Instrument"),
            ("chair_no", "Chair"),
            ("person_code", "Player"),
            ("kind", "Kind"),
            ("starts_on", "From"),
            ("ends_on", "To"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _roster_build(ctx: Context, args: argparse.Namespace) -> Result:
    roster = orchestra.build_roster(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        deputy_premium_bp=parse_percent_bp(args.deputy_premium, "deputy premium"),
    )
    return Result(roster, _roster_text(roster))


def _roster_show(ctx: Context, args: argparse.Namespace) -> Result:
    roster = orchestra.get_roster(ctx.conn, args.performance_id)
    return Result(roster, _roster_text(roster))


def _roster_swap(ctx: Context, args: argparse.Namespace) -> Result:
    roster = orchestra.swap_player(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        args.instrument,
        args.chair_no,
        args.person,
        kind=args.kind,
        deputy_premium_bp=parse_percent_bp(args.deputy_premium, "deputy premium"),
    )
    return Result(roster, _roster_text(roster))


def _roster_status(ctx: Context, args: argparse.Namespace) -> Result:
    roster = orchestra.set_roster_status(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        args.status,
        allow_vacant=args.allow_vacant,
        on=args.on,
    )
    return Result(roster, _roster_text(roster))


def _roster_delete(ctx: Context, args: argparse.Namespace) -> Result:
    result = orchestra.delete_roster(ctx.conn, ctx.require_actor(), args.performance_id)
    return Result(result, f"Draft roster for performance #{args.performance_id} discarded")


def _part_add(ctx: Context, args: argparse.Namespace) -> Result:
    part = orchestra.add_part(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        title=args.title,
        instrument=args.instrument,
        copies=args.copies,
        hire_fee_cents=parse_cents(args.hire_fee, "hire fee"),
        replacement_cents=parse_cents(args.replacement, "replacement"),
    )
    return Result(part, _part_table([part]))


def _part_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = orchestra.list_parts(ctx.conn, args.production)
    return Result(rows, _part_table(rows))


def _part_issue(ctx: Context, args: argparse.Namespace) -> Result:
    part = orchestra.issue_part(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.person,
        issued_on=args.issued_on,
        due_on=args.due_on,
    )
    return Result(part, f"Issue #{part['issue_id']}\n" + _part_table([part]))


def _part_return(ctx: Context, args: argparse.Namespace) -> Result:
    part = orchestra.return_part(
        ctx.conn, ctx.require_actor(), args.issue_id, returned_on=args.returned_on
    )
    return Result(part, _part_table([part]))


def _part_lost(ctx: Context, args: argparse.Namespace) -> Result:
    part = orchestra.lose_part(ctx.conn, ctx.require_actor(), args.issue_id, lost_on=args.lost_on)
    text = _part_table([part])
    text += f"\nReplacement charge {format_cents(int(part['charge_cents']))}"
    return Result(part, text)


def _part_set_return(ctx: Context, args: argparse.Namespace) -> Result:
    part = orchestra.return_part_set(ctx.conn, ctx.require_actor(), args.production, args.code)
    return Result(part, _part_table([part]))


def _parts_out(ctx: Context, args: argparse.Namespace) -> Result:
    rows = orchestra.parts_out(ctx.conn, as_of=args.as_of)
    text = table(
        rows,
        [
            ("id", "Issue"),
            ("production_code", "Production"),
            ("part_code", "Part"),
            ("person_code", "Player"),
            ("issued_on", "Issued"),
            ("due_on", "Due"),
            ("overdue", "Overdue"),
        ],
    )
    return Result(rows, text)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "vacancies":
        rows = orchestra.vacancy_report(ctx.conn)
        text = table(
            rows,
            [
                ("performance_id", "Performance"),
                ("starts_at", "Starts"),
                ("production_code", "Production"),
                ("instrument", "Instrument"),
                ("chair_no", "Chair"),
                ("is_principal", "Principal"),
                ("roster_status", "Roster"),
            ],
        )
        return Result(rows, text)
    if not args.subject:
        raise ValidationError(f"{args.kind} report needs a code", code="code_required")
    if args.kind == "production":
        report = orchestra.production_report(ctx.conn, args.subject)
        shown = []
        for roster in report["rosters"]:
            row = dict(roster)
            row["total"] = format_cents(int(roster["total_cents"]))
            shown.append(row)
        text = table(
            shown,
            [
                ("performance_id", "Performance"),
                ("starts_at", "Starts"),
                ("status", "Roster"),
                ("lines", "Chairs"),
                ("vacant", "Vacant"),
                ("total", "Pit cost"),
            ],
        )
        text += (
            f"\n{report['production_code']}: {report['chairs']} chairs"
            f" ({', '.join(report['sections'])}),"
            f" full pit {format_cents(int(report['full_pit_cost_cents']))} a performance;"
            f" parts hire {format_cents(int(report['parts_hire_cents']))},"
            f" charges {format_cents(int(report['parts_charges_cents']))},"
            f" {report['parts_out']} copy(ies) out"
        )
        return Result(report, text)
    statement = orchestra.player_statement(ctx.conn, args.subject)
    shown = []
    for line in statement["lines"]:
        row = dict(line)
        row["total"] = format_cents(int(line["total_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("starts_at", "Starts"),
            ("production_code", "Production"),
            ("instrument", "Instrument"),
            ("chair_no", "Chair"),
            ("kind", "Kind"),
            ("roster_status", "Roster"),
            ("total", "Fee"),
        ],
    )
    text += (
        f"\n{statement['person_code']}: {statement['performances']} performance(s)"
        f" ({statement['as_deputy']} as deputy),"
        f" earned {format_cents(int(statement['earned_cents']))},"
        f" paid {format_cents(int(statement['paid_cents']))}"
    )
    return Result(statement, text)
