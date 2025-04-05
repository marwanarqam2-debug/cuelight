"""CLI commands for visiting-company box-office settlements."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import settlements
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def register(subparsers: Any) -> None:
    """Register the ``settlements`` command group."""
    group = add_group(subparsers, "settlements", "Visiting-company settlements")

    agreement = add_command(
        group, "agreement-add", "Register a settlement agreement", _agreement_add
    )
    agreement.add_argument("code")
    agreement.add_argument("production")
    agreement.add_argument("company_name")
    agreement.add_argument("run_from_on")
    agreement.add_argument("run_to_on")
    agreement.add_argument("company_percent")
    agreement.add_argument("--guarantee", default="0")
    agreement.add_argument("--vat-percent", default="0")
    agreement.add_argument("--card-fee-percent", default="0")
    agreement.add_argument("--levy-percent", default="0")
    agreement.add_argument("--contact-email", default="")
    agreement.add_argument("--notes", default="")

    agreements = add_command(group, "agreements", "List agreements", _agreement_list)
    agreements.add_argument("--production")
    agreements.add_argument("--status", choices=settlements.AGREEMENT_STATUSES)

    agreement_show = add_command(group, "agreement-show", "Show one agreement", _agreement_show)
    agreement_show.add_argument("code")

    terms = add_command(group, "agreement-terms", "Adjust agreement terms", _agreement_terms)
    terms.add_argument("code")
    terms.add_argument("--guarantee")
    terms.add_argument("--company-percent")
    terms.add_argument("--vat-percent")
    terms.add_argument("--card-fee-percent")
    terms.add_argument("--levy-percent")

    close = add_command(group, "agreement-close", "Close an agreement", _agreement_close)
    close.add_argument("code")

    statement = add_command(group, "statement-add", "Draft a settlement statement", _statement_add)
    statement.add_argument("code")
    statement.add_argument("agreement")
    statement.add_argument("period_from_on")
    statement.add_argument("period_to_on")
    statement.add_argument("performances", type=int)
    statement.add_argument("gross")
    statement.add_argument("--notes", default="")

    statements = add_command(group, "statements", "List statements", _statement_list)
    statements.add_argument("--agreement")
    statements.add_argument("--status", choices=settlements.STATEMENT_STATUSES)

    statement_show = add_command(group, "statement-show", "Show one statement", _statement_show)
    statement_show.add_argument("code")

    gross = add_command(group, "statement-gross", "Correct a draft gross figure", _statement_gross)
    gross.add_argument("code")
    gross.add_argument("gross")
    gross.add_argument("--performances", type=int)

    contra = add_command(group, "contra-add", "Add a contra charge", _contra_add)
    contra.add_argument("code")
    contra.add_argument("statement")
    contra.add_argument("kind", choices=settlements.CONTRA_KINDS)
    contra.add_argument("description")
    contra.add_argument("amount")

    contra_list = add_command(group, "contra", "List contra lines", _contra_list)
    contra_list.add_argument("--statement")
    contra_list.add_argument("--kind", choices=settlements.CONTRA_KINDS)
    contra_list.add_argument("--status", choices=settlements.CONTRA_STATUSES)

    contra_void = add_command(group, "contra-void", "Void a contra line", _contra_void)
    contra_void.add_argument("code")
    contra_void.add_argument("reason")

    issue = add_command(
        group, "statement-issue", "Issue a statement (second person)", _statement_issue
    )
    issue.add_argument("code")
    issue.add_argument("on")

    decide = add_command(group, "statement-decide", "Record agreed/disputed", _statement_decide)
    decide.add_argument("code")
    decide.add_argument("outcome", choices=settlements.DECISIONS)
    decide.add_argument("on")
    decide.add_argument("--reason", default="")

    reopen = add_command(
        group, "statement-reopen", "Reopen a disputed statement", _statement_reopen
    )
    reopen.add_argument("code")

    withdraw = add_command(
        group, "statement-withdraw", "Withdraw a draft statement", _statement_withdraw
    )
    withdraw.add_argument("code")

    pay = add_command(group, "statement-pay", "Pay an agreed statement", _statement_pay)
    pay.add_argument("code")
    pay.add_argument("on")
    pay.add_argument("amount")
    pay.add_argument("reference")

    production = add_command(
        group, "production-report", "Settlements by production", _production_report
    )
    production.add_argument("--production")

    add_command(group, "outstanding-report", "Outstanding balances", _outstanding_report)

    digest = add_command(group, "digest", "Settlements digest", _digest)
    digest.add_argument("as_of")


def _agreement_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["split"] = format_bp(int(row["company_bp"]))
        shown.append(item)
    return table(
        money_rows(
            shown,
            {
                "guarantee_cents": "guarantee",
                "gross_cents": "gross",
                "outstanding_cents": "outstanding",
                "paid_cents": "paid",
            },
        ),
        [
            ("code", "Agreement"),
            ("production_code", "Production"),
            ("company_name", "Company"),
            ("run_from_on", "From"),
            ("run_to_on", "To"),
            ("guarantee", "Guarantee"),
            ("split", "Split"),
            ("statements", "Statements"),
            ("gross", "Gross"),
            ("outstanding", "Outstanding"),
            ("paid", "Paid"),
            ("status", "Status"),
        ],
    )


def _agreement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.add_agreement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        company_name=args.company_name,
        run_from_on=args.run_from_on,
        run_to_on=args.run_to_on,
        guarantee_cents=parse_cents(args.guarantee, "guarantee"),
        company_bp=parse_percent_bp(args.company_percent, "company_percent"),
        vat_bp=parse_percent_bp(args.vat_percent, "vat_percent"),
        card_fee_bp=parse_percent_bp(args.card_fee_percent, "card_fee_percent"),
        levy_bp=parse_percent_bp(args.levy_percent, "levy_percent"),
        contact_email=args.contact_email,
        notes=args.notes,
    )
    return Result(
        data,
        f"Agreement {data['code']} for {data['company_name']}"
        f" on {data['production_code']}: guarantee"
        f" {format_cents(int(data['guarantee_cents']))} vs"
        f" {format_bp(int(data['company_bp']))} of net.",
    )


def _agreement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = settlements.list_agreements(
        ctx.conn, production_code=args.production, status=args.status
    )
    return Result(rows, _agreement_table(rows))


def _agreement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.get_agreement(ctx.conn, args.code)
    lines = [
        _agreement_table([data]),
        f"Deductions: VAT {format_bp(int(data['vat_bp']))}, card fees"
        f" {format_bp(int(data['card_fee_bp']))}, levy"
        f" {format_bp(int(data['levy_bp']))}; net"
        f" {format_cents(int(data['net_cents']))} so far.",
    ]
    return Result(data, "\n".join(lines))


def _agreement_terms(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.update_agreement_terms(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        guarantee_cents=(parse_cents(args.guarantee, "guarantee") if args.guarantee else None),
        company_bp=(
            parse_percent_bp(args.company_percent, "company_percent")
            if args.company_percent
            else None
        ),
        vat_bp=(parse_percent_bp(args.vat_percent, "vat_percent") if args.vat_percent else None),
        card_fee_bp=(
            parse_percent_bp(args.card_fee_percent, "card_fee_percent")
            if args.card_fee_percent
            else None
        ),
        levy_bp=(
            parse_percent_bp(args.levy_percent, "levy_percent") if args.levy_percent else None
        ),
    )
    return Result(
        data,
        f"{data['code']} terms updated: guarantee"
        f" {format_cents(int(data['guarantee_cents']))}, split"
        f" {format_bp(int(data['company_bp']))}.",
    )


def _agreement_close(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.close_agreement(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Agreement {data['code']} closed.")


def _statement_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(
            rows,
            {
                "gross_cents": "gross",
                "net_cents": "net",
                "company_share_cents": "share",
                "contra_cents": "contra",
                "payable_cents": "payable",
                "paid_cents": "paid",
            },
        ),
        [
            ("code", "Statement"),
            ("agreement_code", "Agreement"),
            ("period_from_on", "From"),
            ("period_to_on", "To"),
            ("performances", "Perfs"),
            ("gross", "Gross"),
            ("net", "Net"),
            ("share", "Company share"),
            ("contra", "Contra"),
            ("payable", "Payable"),
            ("guarantee_applied", "Guarantee"),
            ("status", "Status"),
        ],
    )


def _statement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.add_statement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        agreement_code=args.agreement,
        period_from_on=args.period_from_on,
        period_to_on=args.period_to_on,
        performances=args.performances,
        gross_cents=parse_cents(args.gross, "gross"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Statement {data['code']} drafted for {data['agreement_code']}:"
        f" gross {format_cents(int(data['gross_cents']))}, net"
        f" {format_cents(int(data['net_cents']))}, payable"
        f" {format_cents(int(data['payable_cents']))}"
        f"{' (guarantee applied)' if data['guarantee_applied'] else ''}.",
    )


def _statement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = settlements.list_statements(ctx.conn, agreement_code=args.agreement, status=args.status)
    return Result(rows, _statement_table(rows))


def _statement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.get_statement(ctx.conn, args.code)
    lines = [
        _statement_table([data]),
        f"VAT {format_cents(int(data['vat_cents']))}, card fees"
        f" {format_cents(int(data['card_fee_cents']))}, levy"
        f" {format_cents(int(data['levy_cents']))}; split share"
        f" {format_cents(int(data['split_share_cents']))}, venue share"
        f" {format_cents(int(data['venue_share_cents']))}.",
    ]
    if data["contra"]:
        lines.append(
            table(
                money_rows(data["contra"], {"amount_cents": "amount"}),
                [
                    ("code", "Contra"),
                    ("kind", "Kind"),
                    ("description", "Description"),
                    ("amount", "Amount"),
                    ("status", "Status"),
                ],
            )
        )
    if data["dispute_reason"]:
        lines.append(f"Dispute: {data['dispute_reason']}")
    return Result(data, "\n".join(lines))


def _statement_gross(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.update_statement_gross(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        gross_cents=parse_cents(args.gross, "gross"),
        performances=args.performances,
    )
    return Result(
        data,
        f"Statement {data['code']} gross"
        f" {format_cents(int(data['gross_cents']))}, payable"
        f" {format_cents(int(data['payable_cents']))}.",
    )


def _contra_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"amount_cents": "amount"}),
        [
            ("code", "Contra"),
            ("statement_code", "Statement"),
            ("kind", "Kind"),
            ("description", "Description"),
            ("amount", "Amount"),
            ("status", "Status"),
        ],
    )


def _contra_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.add_contra(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        statement_code=args.statement,
        kind=args.kind,
        description=args.description,
        amount_cents=parse_cents(args.amount, "amount"),
    )
    return Result(
        data,
        f"Contra {data['code']} ({data['kind']})"
        f" {format_cents(int(data['amount_cents']))}"
        f" on statement {data['statement_code']}.",
    )


def _contra_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = settlements.list_contra(
        ctx.conn, statement_code=args.statement, kind=args.kind, status=args.status
    )
    return Result(rows, _contra_table(rows))


def _contra_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.void_contra(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Contra {data['code']} voided.")


def _statement_issue(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.issue_statement(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Statement {data['code']} issued by {data['issued_by']}: payable"
        f" {format_cents(int(data['payable_cents']))}.",
    )


def _statement_decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.decide_statement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.outcome,
        on=args.on,
        reason=args.reason,
    )
    return Result(data, f"Statement {data['code']} {data['status']} by {data['decided_by']}.")


def _statement_reopen(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.reopen_statement(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Statement {data['code']} reopened as a draft.")


def _statement_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.withdraw_statement(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Statement {data['code']} withdrawn.")


def _statement_pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.pay_statement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        amount_cents=parse_cents(args.amount, "amount"),
        reference=args.reference,
    )
    return Result(
        data,
        f"Statement {data['code']} paid {format_cents(int(data['paid_cents']))}"
        f" under {data['payment_reference']}.",
    )


def _production_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.production_report(ctx.conn, production_code=args.production)
    lines = [
        f"Gross {format_cents(int(data['gross_cents']))}, net"
        f" {format_cents(int(data['net_cents']))}, outstanding"
        f" {format_cents(int(data['outstanding_cents']))}, paid"
        f" {format_cents(int(data['paid_cents']))}"
        f" across {data['production_count']} production(s).",
        table(
            money_rows(
                data["productions"],
                {
                    "gross_cents": "gross",
                    "net_cents": "net",
                    "outstanding_cents": "outstanding",
                    "paid_cents": "paid",
                },
            ),
            [
                ("production_code", "Production"),
                ("agreements", "Agreements"),
                ("statements", "Statements"),
                ("gross", "Gross"),
                ("net", "Net"),
                ("outstanding", "Outstanding"),
                ("paid", "Paid"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _outstanding_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.outstanding_report(ctx.conn)
    lines = [
        f"Outstanding {format_cents(int(data['outstanding_cents']))}"
        f" on {data['statement_count']} statement(s): agreed"
        f" {format_cents(int(data['agreed_cents']))}, disputed"
        f" {format_cents(int(data['disputed_cents']))}.",
        table(
            money_rows(
                data["companies"],
                {
                    "issued_cents": "issued",
                    "agreed_cents": "agreed",
                    "disputed_cents": "disputed",
                    "outstanding_cents": "outstanding",
                },
            ),
            [
                ("agreement_code", "Agreement"),
                ("company_name", "Company"),
                ("production_code", "Production"),
                ("statements", "Statements"),
                ("issued", "Issued"),
                ("agreed", "Agreed"),
                ("disputed", "Disputed"),
                ("outstanding", "Outstanding"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = settlements.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['active_agreements']} active"
        f" agreement(s), {data['draft_statements']} draft statement(s)"
        f" ({data['stale_draft_statements']} stale),"
        f" {data['issued_statements']} issued"
        f" ({format_cents(int(data['issued_cents']))}),"
        f" {data['disputed_statements']} disputed"
        f" ({data['stale_disputed_statements']} stale),"
        f" {data['agreed_unpaid_statements']} agreed unpaid"
        f" ({format_cents(int(data['agreed_unpaid_cents']))}),"
        f" outstanding {format_cents(int(data['outstanding_cents']))},"
        f" {format_cents(int(data['paid_cents']))} paid,"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
