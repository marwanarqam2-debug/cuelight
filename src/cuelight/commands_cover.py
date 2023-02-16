"""CLI commands for understudy/alternate/swing cover."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import cover
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_bp, format_cents, parse_cents


def _terms_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        for field in ("understudy", "alternate", "swing", "emergency"):
            item[field] = format_cents(int(row[f"{field}_fee_cents"]))
        item["cap"] = row["max_covers_per_week"] or "none"
        shown.append(item)
    return table(
        shown,
        [
            ("production_code", "Production"),
            ("understudy", "Understudy fee"),
            ("alternate", "Alternate fee"),
            ("swing", "Swing fee"),
            ("emergency", "Emergency fee"),
            ("notice_hours", "Notice (h)"),
            ("cap", "Max/week"),
        ],
    )


def _absence_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("performance_id", "Performance"),
            ("performance_starts_at", "Curtain"),
            ("role_code", "Role"),
            ("person_code", "Absent"),
            ("reason", "Reason"),
            ("status", "Status"),
            ("reported_at", "Reported"),
        ],
    )


def _assignment_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["fee"] = format_cents(int(row["fee_cents"]))
        item["emergency"] = bool(row["emergency"])
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("performance_id", "Performance"),
            ("role_code", "Role"),
            ("absent_person_code", "For"),
            ("person_code", "Cover"),
            ("kind", "Kind"),
            ("fee", "Fee"),
            ("emergency", "Emergency"),
            ("status", "Status"),
            ("paid_on", "Paid"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``cover`` command group."""
    group = add_group(subparsers, "cover", "Understudy/swing cover and absences")

    terms_set = add_command(group, "terms-set", "Set cover fees and rules", _terms_set)
    terms_set.add_argument("production")
    terms_set.add_argument("--understudy-fee", default="0")
    terms_set.add_argument("--alternate-fee", default="0")
    terms_set.add_argument("--swing-fee", default="0")
    terms_set.add_argument("--emergency-fee", default="0")
    terms_set.add_argument("--notice-hours", type=int, default=0)
    terms_set.add_argument("--max-per-week", type=int, default=0)

    terms_show = add_command(group, "terms-show", "Show cover terms", _terms_show)
    terms_show.add_argument("production")

    absence = add_command(group, "absence", "Report a principal out", _absence)
    absence.add_argument("performance_id", type=int)
    absence.add_argument("role")
    absence.add_argument("--reason", choices=cover.ABSENCE_REASONS, default="illness")
    absence.add_argument("--reported-at")
    absence.add_argument("--notes", default="")

    absence_list = add_command(group, "absence-list", "List absences", _absence_list)
    absence_list.add_argument("--performance-id", type=int)
    absence_list.add_argument("--production")
    absence_list.add_argument("--status", choices=cover.ABSENCE_STATUSES)

    absence_status = add_command(
        group, "absence-status", "Cancel or declare uncovered", _absence_status
    )
    absence_status.add_argument("absence_id", type=int)
    absence_status.add_argument("status", choices=("cancelled", "uncovered"))

    assign = add_command(group, "assign", "Put a cover on", _assign)
    assign.add_argument("absence_id", type=int)
    assign.add_argument("person")
    assign.add_argument("--kind", choices=cover.COVER_KINDS)
    assign.add_argument("--assigned-at")
    assign.add_argument("--emergency", action="store_true")
    assign.add_argument("--notes", default="")

    status = add_command(group, "status", "Confirm/perform/cancel a cover", _status)
    status.add_argument("assignment_id", type=int)
    status.add_argument("status", choices=cover.ASSIGNMENT_STATUSES)
    status.add_argument("--now")

    pay = add_command(group, "pay", "Pay a performed cover's fee", _pay)
    pay.add_argument("assignment_id", type=int)
    pay.add_argument("paid_on")

    assignments = add_command(group, "assignments", "List cover assignments", _assignments)
    assignments.add_argument("--performance-id", type=int)
    assignments.add_argument("--person")
    assignments.add_argument("--status", choices=cover.ASSIGNMENT_STATUSES)

    board = add_command(group, "board", "Tonight's cover board", _board)
    board.add_argument("performance_id", type=int)

    report = add_command(group, "report", "Cover reports", _report)
    report.add_argument("kind", choices=("person", "production", "readiness"))
    report.add_argument("target", help="person or production code")
    report.add_argument("--since")
    report.add_argument("--until")


def _terms_set(ctx: Context, args: argparse.Namespace) -> Result:
    row = cover.set_terms(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        understudy_fee_cents=parse_cents(args.understudy_fee, "understudy-fee"),
        alternate_fee_cents=parse_cents(args.alternate_fee, "alternate-fee"),
        swing_fee_cents=parse_cents(args.swing_fee, "swing-fee"),
        emergency_fee_cents=parse_cents(args.emergency_fee, "emergency-fee"),
        notice_hours=args.notice_hours,
        max_covers_per_week=args.max_per_week,
    )
    return Result(row, _terms_table([row]))


def _terms_show(ctx: Context, args: argparse.Namespace) -> Result:
    row = cover.get_terms(ctx.conn, args.production)
    return Result(row, _terms_table([row]))


def _absence(ctx: Context, args: argparse.Namespace) -> Result:
    row = cover.report_absence(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        role_code=args.role,
        reason=args.reason,
        reported_at=args.reported_at,
        notes=args.notes,
    )
    return Result(row, _absence_table([row]))


def _absence_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cover.list_absences(
        ctx.conn,
        performance_id=args.performance_id,
        production_code=args.production,
        status=args.status,
    )
    return Result(rows, _absence_table(rows))


def _absence_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = cover.set_absence_status(ctx.conn, ctx.require_actor(), args.absence_id, args.status)
    return Result(row, _absence_table([row]))


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    row = cover.assign_cover(
        ctx.conn,
        ctx.require_actor(),
        args.absence_id,
        args.person,
        kind=args.kind,
        assigned_at=args.assigned_at,
        emergency=args.emergency,
        notes=args.notes,
    )
    return Result(row, _assignment_table([row]))


def _status(ctx: Context, args: argparse.Namespace) -> Result:
    row = cover.set_assignment_status(
        ctx.conn, ctx.require_actor(), args.assignment_id, args.status, now=args.now
    )
    return Result(row, _assignment_table([row]))


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    row = cover.pay_cover(ctx.conn, ctx.require_actor(), args.assignment_id, paid_on=args.paid_on)
    return Result(row, _assignment_table([row]))


def _assignments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cover.list_assignments(
        ctx.conn,
        performance_id=args.performance_id,
        person_code=args.person,
        status=args.status,
    )
    return Result(rows, _assignment_table(rows))


def _board(ctx: Context, args: argparse.Namespace) -> Result:
    board = cover.cover_board(ctx.conn, args.performance_id)
    lines = [
        f"Performance #{board['performance_id']} ({board['production_code']},"
        f" {board['starts_at']}): {board['absences']} absence(s),"
        f" {board['covered']} covered"
    ]
    for role in board["roles"]:
        principals = ", ".join(p["person_code"] for p in role["principals"]) or "-"
        line = f"  {role['role_code']}: principal {principals}"
        if role["absence"] is not None:
            line += f", OUT ({role['absence']['reason']})"
            if role["cover"] is not None:
                line += (
                    f", cover {role['cover']['person_code']}"
                    f" ({role['cover']['kind']}, {role['cover']['status']})"
                )
            else:
                line += ", NO COVER"
        lines.append(line)
    if board["uncovered_roles"]:
        lines.append(f"Uncovered: {', '.join(board['uncovered_roles'])}")
    return Result(board, "\n".join(lines))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "person":
        report = cover.person_report(ctx.conn, args.target, since=args.since, until=args.until)
        text = (
            f"{report['person_code']} ({report['person_name']}):"
            f" {report['performed']} cover(s) performed, earned"
            f" {format_cents(int(report['earned_cents']))}, paid"
            f" {format_cents(int(report['paid_cents']))}, unpaid"
            f" {format_cents(int(report['unpaid_cents']))},"
            f" {report['no_shows']} no-show(s)"
        )
        if report["assignments"]:
            text += "\n" + _assignment_table(report["assignments"])
        return Result(report, text)
    if args.kind == "production":
        report = cover.production_report(ctx.conn, args.target)
        rate = report["cover_rate_bp"]
        text = (
            f"{report['production_code']}: {report['absences']} absence(s),"
            f" {report['covered']} covered"
            + (f" ({format_bp(int(rate))})" if rate is not None else "")
            + f", {report['uncovered']} uncovered;"
            f" {report['performed_covers']} cover(s) performed"
            f" ({report['emergency_covers']} emergency), fees earned"
            f" {format_cents(int(report['fees_earned_cents']))}, unpaid"
            f" {format_cents(int(report['fees_unpaid_cents']))}"
        )
        return Result(report, text)
    report = cover.readiness_report(ctx.conn, args.target)
    lines = [
        f"{report['production_code']}: "
        + ("ready — every required role can be covered" if report["ready"] else "NOT ready")
    ]
    for role in report["roles"]:
        covers = ", ".join(f"{c['person_code']} ({c['kind']})" for c in role["covers"]) or "none"
        principals = ", ".join(role["principals"]) or "none"
        line = f"  {role['role_code']}: principal {principals}; cover {covers}"
        if role["gap"]:
            line += f"  [{role['gap']}]"
        lines.append(line)
    return Result(report, "\n".join(lines))
