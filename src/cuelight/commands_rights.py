"""CLI commands for rights licences and royalties."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import rights
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _licence_text(licence: dict[str, Any]) -> str:
    shown = dict(licence)
    shown["royalty_rate"] = format_bp(int(licence["royalty_bp"]))
    for key in (
        "minimum_per_performance_cents",
        "advance_cents",
        "advance_remaining_cents",
        "royalties_cents",
        "paid_cents",
        "outstanding_cents",
    ):
        shown[key.removesuffix("_cents")] = format_cents(int(licence[key]))
    return key_values(
        shown,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("licensor_code", "Licensor"),
            ("kind", "Right"),
            ("territory", "Territory"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("status", "Status"),
            ("royalty_rate", "Royalty"),
            ("minimum_per_performance", "Minimum / perf"),
            ("advance", "Advance"),
            ("advance_remaining", "Advance left"),
            ("max_performances", "Performance cap"),
            ("performances_used", "Performed"),
            ("performances_remaining", "Cap remaining"),
            ("royalties", "Royalties"),
            ("paid", "Paid"),
            ("outstanding", "Outstanding"),
        ],
    )


def _statement_text(statement: dict[str, Any]) -> str:
    shown = dict(statement)
    for key in (
        "gross_cents",
        "royalty_cents",
        "advance_recouped_cents",
        "amount_due_cents",
        "paid_cents",
        "balance_cents",
    ):
        shown[key.removesuffix("_cents")] = format_cents(int(statement[key]))
    lines = [
        key_values(
            shown,
            [
                ("id", "Statement"),
                ("production_code", "Production"),
                ("licensor_code", "Licensor"),
                ("licence_kind", "Right"),
                ("period_start", "Period start"),
                ("period_end", "Period end"),
                ("status", "Status"),
                ("performances_count", "Performances"),
                ("gross", "Net gross"),
                ("royalty", "Royalty"),
                ("minimum_applied_count", "Minimums applied"),
                ("advance_recouped", "Advance recouped"),
                ("amount_due", "Amount due"),
                ("paid", "Paid"),
                ("balance", "Balance"),
                ("issued_on", "Issued"),
                ("due_on", "Due"),
            ],
        )
    ]
    if statement["lines"]:
        line_rows = []
        for line in statement["lines"]:
            row = dict(line)
            row["gross"] = format_cents(int(line["gross_cents"]))
            row["royalty"] = format_cents(int(line["royalty_cents"]))
            row["minimum"] = "yes" if line["minimum_applied"] else "no"
            line_rows.append(row)
        lines.append(
            table(
                line_rows,
                [
                    ("performance_id", "Perf"),
                    ("starts_at", "Curtain"),
                    ("gross", "Gross"),
                    ("royalty", "Royalty"),
                    ("minimum", "Minimum"),
                ],
            )
        )
    return "\n".join(lines)


def register(subparsers: Any) -> None:
    """Register the ``rights`` command group."""
    group = add_group(subparsers, "rights", "Rights licences and royalties")
    licensor_add = add_command(group, "licensor-add", "Register a rights holder", _licensor_add)
    licensor_add.add_argument("code")
    licensor_add.add_argument("name")
    licensor_add.add_argument("--kind", default="estate", choices=rights.LICENSOR_KINDS)
    licensor_add.add_argument("--email", default="")
    licensor_add.add_argument("--agent", default="")
    add_command(group, "licensors", "List rights holders", _licensors)
    licensor_show = add_command(group, "licensor-show", "Show a rights holder", _licensor_show)
    licensor_show.add_argument("code")
    licence_add = add_command(group, "licence-add", "Draft a licence", _licence_add)
    licence_add.add_argument("production")
    licence_add.add_argument("licensor")
    licence_add.add_argument("kind", choices=rights.LICENCE_KINDS)
    licence_add.add_argument("starts_on")
    licence_add.add_argument("ends_on")
    licence_add.add_argument("--territory", default="")
    licence_add.add_argument("--royalty-percent", default="0")
    licence_add.add_argument("--minimum", default="0")
    licence_add.add_argument("--advance", default="0")
    licence_add.add_argument("--max-performances", type=int)
    licence_add.add_argument("--non-exclusive", action="store_true")
    licence_add.add_argument("--notes", default="")
    licences = add_command(group, "licences", "List licences", _licences)
    licences.add_argument("--production")
    licences.add_argument("--licensor")
    licences.add_argument("--status", choices=rights.LICENCE_STATUSES)
    licence_show = add_command(group, "licence-show", "Show one licence", _licence_show)
    licence_show.add_argument("id", type=int)
    licence_status = add_command(
        group, "licence-status", "Activate / expire / terminate", _licence_status
    )
    licence_status.add_argument("id", type=int)
    licence_status.add_argument("status", choices=rights.LICENCE_STATUSES)
    statement = add_command(group, "statement", "Generate a royalty statement", _statement)
    statement.add_argument("licence_id", type=int)
    statement.add_argument("period_start")
    statement.add_argument("period_end")
    statements = add_command(group, "statements", "List statements", _statements)
    statements.add_argument("--licence", type=int)
    statements.add_argument("--status", choices=rights.STATEMENT_STATUSES)
    statement_show = add_command(group, "statement-show", "Show one statement", _statement_show)
    statement_show.add_argument("id", type=int)
    issue = add_command(group, "issue", "Issue a draft statement", _issue)
    issue.add_argument("id", type=int)
    issue.add_argument("issued_on")
    issue.add_argument("--due-days", type=int, default=30)
    void = add_command(group, "void", "Void a statement", _void)
    void.add_argument("id", type=int)
    pay = add_command(group, "pay", "Record a royalty payment", _pay)
    pay.add_argument("id", type=int)
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("--method", default="transfer", choices=rights.PAYMENT_METHODS)
    pay.add_argument("--reference", default="")
    report = add_command(group, "report", "Royalty report for a production", _report)
    report.add_argument("production")


def _licensor_add(ctx: Context, args: argparse.Namespace) -> Result:
    licensor = rights.add_licensor(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        email=args.email,
        agent_name=args.agent,
    )
    return Result(licensor, f"Licensor {licensor['code']} ({licensor['name']}) registered.")


def _licensors(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = rights.list_licensors(ctx.conn)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("active_licences", "Active licences"),
        ],
    )
    return Result(rows, text)


def _licensor_show(ctx: Context, args: argparse.Namespace) -> Result:
    licensor = rights.get_licensor(ctx.conn, args.code)
    text = key_values(
        licensor,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("email", "Email"),
            ("agent_name", "Agent"),
            ("status", "Status"),
            ("active_licences", "Active licences"),
        ],
    )
    return Result(licensor, text)


def _licence_add(ctx: Context, args: argparse.Namespace) -> Result:
    licence = rights.add_licence(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        licensor_code=args.licensor,
        kind=args.kind,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        territory=args.territory,
        royalty_bp=parse_percent_bp(args.royalty_percent, "royalty_percent"),
        minimum_per_performance_cents=parse_cents(args.minimum, "minimum"),
        advance_cents=parse_cents(args.advance, "advance"),
        max_performances=args.max_performances,
        exclusive=not args.non_exclusive,
        notes=args.notes,
    )
    return Result(licence, _licence_text(licence))


def _licences(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rights.list_licences(
        ctx.conn,
        production_code=args.production,
        licensor_code=args.licensor,
        status=args.status,
    )
    shown = []
    for licence in rows:
        row = dict(licence)
        row["royalty_rate"] = format_bp(int(licence["royalty_bp"]))
        row["outstanding"] = format_cents(int(licence["outstanding_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("licensor_code", "Licensor"),
            ("kind", "Right"),
            ("status", "Status"),
            ("royalty_rate", "Royalty"),
            ("performances_used", "Performed"),
            ("outstanding", "Outstanding"),
        ],
    )
    return Result(rows, text)


def _licence_show(ctx: Context, args: argparse.Namespace) -> Result:
    licence = rights.get_licence(ctx.conn, args.id)
    return Result(licence, _licence_text(licence))


def _licence_status(ctx: Context, args: argparse.Namespace) -> Result:
    licence = rights.set_licence_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(licence, _licence_text(licence))


def _statement(ctx: Context, args: argparse.Namespace) -> Result:
    statement = rights.generate_statement(
        ctx.conn,
        ctx.require_actor(),
        args.licence_id,
        period_start=args.period_start,
        period_end=args.period_end,
    )
    return Result(statement, _statement_text(statement))


def _statements(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rights.list_statements(ctx.conn, licence_id=args.licence, status=args.status)
    shown = []
    for statement in rows:
        row = dict(statement)
        row["due"] = format_cents(int(statement["amount_due_cents"]))
        row["balance"] = format_cents(int(statement["balance_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("licensor_code", "Licensor"),
            ("period_start", "From"),
            ("period_end", "To"),
            ("status", "Status"),
            ("performances_count", "Perfs"),
            ("due", "Due"),
            ("balance", "Balance"),
        ],
    )
    return Result(rows, text)


def _statement_show(ctx: Context, args: argparse.Namespace) -> Result:
    statement = rights.get_statement(ctx.conn, args.id)
    return Result(statement, _statement_text(statement))


def _issue(ctx: Context, args: argparse.Namespace) -> Result:
    statement = rights.issue_statement(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        issued_on=args.issued_on,
        due_days=args.due_days,
    )
    return Result(statement, _statement_text(statement))


def _void(ctx: Context, args: argparse.Namespace) -> Result:
    statement = rights.void_statement(ctx.conn, ctx.require_actor(), args.id)
    return Result(statement, f"Statement {statement['id']} voided.")


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    statement = rights.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(statement, _statement_text(statement))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = rights.production_royalty_report(ctx.conn, args.production)
    totals = report["totals"]
    lines = [
        f"Royalties for {report['production_code']}: {totals['licences']} licence(s)",
        f"Royalties earned: {format_cents(int(totals['royalties_cents']))};"
        f" paid: {format_cents(int(totals['paid_cents']))};"
        f" outstanding: {format_cents(int(totals['outstanding_cents']))};"
        f" advance unrecouped: {format_cents(int(totals['advance_remaining_cents']))}",
    ]
    for licence in report["licences"]:
        lines.append(
            f"  #{licence['id']} {licence['kind']} to {licence['licensor_code']}"
            f" ({licence['status']}, {format_bp(int(licence['royalty_bp']))}):"
            f" performed {licence['performances_used']},"
            f" outstanding {format_cents(int(licence['outstanding_cents']))}"
        )
    lines.extend(f"WARNING: {warning}" for warning in report["warnings"])
    return Result(report, "\n".join(lines))
