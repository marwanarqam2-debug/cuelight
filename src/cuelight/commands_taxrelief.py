"""CLI commands for theatre production tax relief."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import taxrelief
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def register(subparsers: Any) -> None:
    """Register the ``taxrelief`` command group."""
    group = add_group(subparsers, "taxrelief", "Production tax relief claims")

    production = add_command(
        group, "production-add", "Register a qualifying production", _production_add
    )
    production.add_argument("code")
    production.add_argument("production")
    production.add_argument("company_name")
    production.add_argument("period_from_on")
    production.add_argument("period_to_on")
    production.add_argument("enhancement_percent")
    production.add_argument("relief_percent")
    production.add_argument("--surrenderable-loss", default="0")
    production.add_argument("--notes", default="")

    productions = add_command(group, "productions", "List qualifying productions", _production_list)
    productions.add_argument("--status", choices=taxrelief.PRODUCTION_STATUSES)

    production_show = add_command(
        group, "production-show", "Show one qualifying production", _production_show
    )
    production_show.add_argument("code")

    terms = add_command(group, "production-terms", "Adjust rates/loss cap", _production_terms)
    terms.add_argument("code")
    terms.add_argument("--enhancement-percent")
    terms.add_argument("--relief-percent")
    terms.add_argument("--surrenderable-loss")

    close = add_command(group, "production-close", "Close a production", _production_close)
    close.add_argument("code")

    category = add_command(group, "category-add", "Define a category", _category_add)
    category.add_argument("code")
    category.add_argument("name")
    category.add_argument("qualifying_percent")
    category.add_argument("--description", default="")

    categories = add_command(group, "categories", "List categories", _category_list)
    categories.add_argument("--status", choices=taxrelief.CATEGORY_STATUSES)

    category_show = add_command(group, "category-show", "Show one category", _category_show)
    category_show.add_argument("code")

    category_rate = add_command(group, "category-rate", "Change a qualifying rate", _category_rate)
    category_rate.add_argument("code")
    category_rate.add_argument("qualifying_percent")

    category_status = add_command(
        group, "category-status", "Retire/reactivate a category", _category_status
    )
    category_status.add_argument("code")
    category_status.add_argument("status", choices=taxrelief.CATEGORY_STATUSES)

    spend = add_command(group, "spend-add", "Record expenditure", _spend_add)
    spend.add_argument("code")
    spend.add_argument("relief_production")
    spend.add_argument("category")
    spend.add_argument("description")
    spend.add_argument("spent_on")
    spend.add_argument("amount")
    spend.add_argument("--supplier", default="")

    spend_list = add_command(group, "spend", "List expenditure", _spend_list)
    spend_list.add_argument("--production")
    spend_list.add_argument("--category")
    spend_list.add_argument("--status", choices=taxrelief.EXPENDITURE_STATUSES)

    spend_show = add_command(group, "spend-show", "Show one line", _spend_show)
    spend_show.add_argument("code")

    spend_void = add_command(group, "spend-void", "Void a line", _spend_void)
    spend_void.add_argument("code")
    spend_void.add_argument("reason")

    claim = add_command(group, "claim-add", "Draft a claim", _claim_add)
    claim.add_argument("code")
    claim.add_argument("relief_production")
    claim.add_argument("--notes", default="")

    amend = add_command(group, "claim-amend", "Amend a claim", _claim_amend)
    amend.add_argument("code")
    amend.add_argument("supersedes")
    amend.add_argument("--notes", default="")

    claims = add_command(group, "claims", "List claims", _claim_list)
    claims.add_argument("--production")
    claims.add_argument("--status", choices=taxrelief.CLAIM_STATUSES)

    claim_show = add_command(group, "claim-show", "Show one claim", _claim_show)
    claim_show.add_argument("code")

    refresh = add_command(group, "claim-refresh", "Re-snapshot a draft", _claim_refresh)
    refresh.add_argument("code")

    submit = add_command(group, "claim-submit", "Submit a claim (second person)", _claim_submit)
    submit.add_argument("code")
    submit.add_argument("on")

    withdraw = add_command(group, "claim-withdraw", "Withdraw a draft", _claim_withdraw)
    withdraw.add_argument("code")

    decide = add_command(group, "claim-decide", "Accept/reject a claim", _claim_decide)
    decide.add_argument("code")
    decide.add_argument("outcome", choices=taxrelief.DECISIONS)
    decide.add_argument("on")
    decide.add_argument("--reason", default="")

    pay = add_command(group, "claim-pay", "Pay an accepted claim", _claim_pay)
    pay.add_argument("code")
    pay.add_argument("on")
    pay.add_argument("amount")
    pay.add_argument("reference")

    category_report = add_command(group, "category-report", "Spend by category", _category_report)
    category_report.add_argument("--production")

    period = add_command(group, "period-report", "Claims by period", _period_report)
    period.add_argument("from_on")
    period.add_argument("to_on")

    digest = add_command(group, "digest", "Tax-relief digest", _digest)
    digest.add_argument("as_of")


def _production_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(
            rows,
            {
                "total_spend_cents": "spend",
                "qualifying_spend_cents": "qualifying",
                "relief_cents": "relief",
                "relief_paid_cents": "paid",
            },
        ),
        [
            ("code", "Qualifying"),
            ("production_code", "Production"),
            ("company_name", "Company"),
            ("period_from_on", "From"),
            ("period_to_on", "To"),
            ("expenditure_lines", "Lines"),
            ("spend", "Spend"),
            ("qualifying", "Qualifying"),
            ("relief", "Relief"),
            ("paid", "Paid"),
            ("latest_claim_status", "Latest claim"),
            ("status", "Status"),
        ],
    )


def _production_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.add_relief_production(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        company_name=args.company_name,
        period_from_on=args.period_from_on,
        period_to_on=args.period_to_on,
        enhancement_bp=parse_percent_bp(args.enhancement_percent, "enhancement_percent"),
        relief_rate_bp=parse_percent_bp(args.relief_percent, "relief_percent"),
        surrenderable_loss_cents=parse_cents(args.surrenderable_loss, "surrenderable_loss"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Qualifying production {data['code']} for {data['production_code']}"
        f" ({data['company_name']}), enhancement"
        f" {format_bp(int(data['enhancement_bp']))}, relief rate"
        f" {format_bp(int(data['relief_rate_bp']))}.",
    )


def _production_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = taxrelief.list_relief_productions(ctx.conn, status=args.status)
    return Result(rows, _production_table(rows))


def _production_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.get_relief_production(ctx.conn, args.code)
    lines = [
        _production_table([data]),
        f"Enhanced deduction {format_cents(int(data['enhanced_deduction_cents']))},"
        f" surrenderable {format_cents(int(data['surrenderable_cents']))}"
        f"{' (capped by loss)' if data['capped_by_loss'] else ''},"
        f" expenditure {'locked' if data['expenditure_locked'] else 'open'}.",
    ]
    return Result(data, "\n".join(lines))


def _production_terms(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.update_relief_terms(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        enhancement_bp=(
            parse_percent_bp(args.enhancement_percent, "enhancement_percent")
            if args.enhancement_percent
            else None
        ),
        relief_rate_bp=(
            parse_percent_bp(args.relief_percent, "relief_percent") if args.relief_percent else None
        ),
        surrenderable_loss_cents=(
            parse_cents(args.surrenderable_loss, "surrenderable_loss")
            if args.surrenderable_loss
            else None
        ),
    )
    return Result(
        data,
        f"{data['code']} terms updated: potential relief"
        f" {format_cents(int(data['relief_cents']))}.",
    )


def _production_close(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.close_relief_production(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Qualifying production {data['code']} closed.")


def _category_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["rate"] = format_bp(int(row["qualifying_bp"]))
        shown.append(item)
    return table(
        money_rows(shown, {"spend_cents": "spend", "qualifying_cents": "qualifying"}),
        [
            ("code", "Category"),
            ("name", "Name"),
            ("rate", "Qualifying"),
            ("expenditure_lines", "Lines"),
            ("spend", "Spend"),
            ("qualifying", "Qualifying spend"),
            ("status", "Status"),
        ],
    )


def _category_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.add_category(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        qualifying_bp=parse_percent_bp(args.qualifying_percent, "qualifying_percent"),
        description=args.description,
    )
    return Result(
        data,
        f"Category {data['code']} ({data['name']}) qualifies at"
        f" {format_bp(int(data['qualifying_bp']))}.",
    )


def _category_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = taxrelief.list_categories(ctx.conn, status=args.status)
    return Result(rows, _category_table(rows))


def _category_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.get_category(ctx.conn, args.code)
    return Result(data, _category_table([data]))


def _category_rate(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.set_category_rate(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        parse_percent_bp(args.qualifying_percent, "qualifying_percent"),
    )
    return Result(
        data,
        f"Category {data['code']} now qualifies at" f" {format_bp(int(data['qualifying_bp']))}.",
    )


def _category_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.set_category_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Category {data['code']} is now {data['status']}.")


def _spend_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"amount_cents": "amount", "qualifying_cents": "qualifying"}),
        [
            ("code", "Line"),
            ("relief_production_code", "Production"),
            ("category_code", "Category"),
            ("description", "Description"),
            ("supplier", "Supplier"),
            ("spent_on", "Spent"),
            ("amount", "Amount"),
            ("qualifying", "Qualifying"),
            ("status", "Status"),
        ],
    )


def _spend_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.add_expenditure(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        relief_production_code=args.relief_production,
        category_code=args.category,
        description=args.description,
        spent_on=args.spent_on,
        amount_cents=parse_cents(args.amount, "amount"),
        supplier=args.supplier,
    )
    return Result(
        data,
        f"Expenditure {data['code']}: {format_cents(int(data['amount_cents']))}"
        f" on {data['category_code']},"
        f" {format_cents(int(data['qualifying_cents']))} qualifying.",
    )


def _spend_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = taxrelief.list_expenditure(
        ctx.conn,
        relief_production_code=args.production,
        category_code=args.category,
        status=args.status,
    )
    return Result(rows, _spend_table(rows))


def _spend_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.get_expenditure(ctx.conn, args.code)
    return Result(data, _spend_table([data]))


def _spend_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.void_expenditure(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Expenditure {data['code']} voided.")


def _claim_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(
            rows,
            {
                "qualifying_spend_cents": "qualifying",
                "enhanced_deduction_cents": "enhanced",
                "relief_cents": "relief",
                "paid_cents": "paid",
            },
        ),
        [
            ("code", "Claim"),
            ("relief_production_code", "Production"),
            ("version", "Version"),
            ("line_count", "Lines"),
            ("qualifying", "Qualifying"),
            ("enhanced", "Enhanced"),
            ("relief", "Relief"),
            ("paid", "Paid"),
            ("supersedes_code", "Supersedes"),
            ("status", "Status"),
        ],
    )


def _claim_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.create_claim(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        relief_production_code=args.relief_production,
        notes=args.notes,
    )
    return Result(
        data,
        f"Claim {data['code']} drafted for {data['relief_production_code']}:"
        f" relief {format_cents(int(data['relief_cents']))}"
        f" on {format_cents(int(data['qualifying_spend_cents']))} qualifying.",
    )


def _claim_amend(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.amend_claim(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        supersedes_code=args.supersedes,
        notes=args.notes,
    )
    return Result(
        data,
        f"Amendment {data['code']} drafted superseding {data['supersedes_code']}:"
        f" relief {format_cents(int(data['relief_cents']))}"
        f" (delta {format_cents(int(data['relief_delta_cents'] or 0))}).",
    )


def _claim_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = taxrelief.list_claims(
        ctx.conn, relief_production_code=args.production, status=args.status
    )
    return Result(rows, _claim_table(rows))


def _claim_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.get_claim(ctx.conn, args.code)
    lines = [_claim_table([data])]
    if data["lines"]:
        shown = []
        for line in data["lines"]:
            item = dict(line)
            item["rate"] = format_bp(int(line["qualifying_bp"]))
            shown.append(item)
        lines.append(
            table(
                money_rows(
                    shown,
                    {"amount_cents": "amount", "qualifying_cents": "qualifying"},
                ),
                [
                    ("expenditure_code", "Line"),
                    ("category_code", "Category"),
                    ("spent_on", "Spent"),
                    ("amount", "Amount"),
                    ("rate", "Rate"),
                    ("qualifying", "Qualifying"),
                ],
            )
        )
    if data["decision_reason"]:
        lines.append(f"Decision: {data['decision_reason']}")
    return Result(data, "\n".join(lines))


def _claim_refresh(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.refresh_claim(ctx.conn, ctx.require_actor(), args.code)
    return Result(
        data,
        f"Claim {data['code']} refreshed: relief" f" {format_cents(int(data['relief_cents']))}.",
    )


def _claim_submit(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.submit_claim(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Claim {data['code']} submitted by {data['submitted_by']}:"
        f" relief {format_cents(int(data['relief_cents']))}.",
    )


def _claim_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.withdraw_claim(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Claim {data['code']} withdrawn.")


def _claim_decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.decide_claim(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.outcome,
        on=args.on,
        reason=args.reason,
    )
    return Result(data, f"Claim {data['code']} {data['status']} by {data['decided_by']}.")


def _claim_pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.pay_claim(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        amount_cents=parse_cents(args.amount, "amount"),
        reference=args.reference,
    )
    return Result(
        data,
        f"Claim {data['code']} paid {format_cents(int(data['paid_cents']))}"
        f" under {data['payment_reference']}.",
    )


def _category_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.category_report(ctx.conn, relief_production_code=args.production)
    lines = [
        f"Spend {format_cents(int(data['spend_cents']))}, qualifying"
        f" {format_cents(int(data['qualifying_cents']))}"
        f" across {data['category_count']} category(ies).",
        table(
            money_rows(
                data["categories"],
                {"spend_cents": "spend", "qualifying_cents": "qualifying"},
            ),
            [
                ("category_code", "Category"),
                ("category_name", "Name"),
                ("lines", "Lines"),
                ("spend", "Spend"),
                ("qualifying", "Qualifying"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _period_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.period_report(ctx.conn, from_on=args.from_on, to_on=args.to_on)
    text = (
        f"Claims submitted {data['from_on']} to {data['to_on']}:"
        f" {data['claim_count']} claim(s) by status"
        f" { {k: v['claims'] for k, v in data['by_status'].items()} or 'none' },"
        f" relief claimed {format_cents(int(data['relief_claimed_cents']))},"
        f" paid {format_cents(int(data['relief_paid_cents']))},"
        f" qualifying spend"
        f" {format_cents(int(data['qualifying_spend_cents']))}."
    )
    return Result(data, text)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = taxrelief.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['active_productions']} qualifying"
        f" production(s), qualifying spend"
        f" {format_cents(int(data['qualifying_spend_cents']))},"
        f" potential relief {format_cents(int(data['potential_relief_cents']))},"
        f" {data['draft_claims']} draft claim(s),"
        f" {data['submitted_claims']} submitted"
        f" ({data['stale_submitted_claims']} stale),"
        f" {data['accepted_unpaid_claims']} accepted unpaid"
        f" ({format_cents(int(data['accepted_unpaid_cents']))}),"
        f" {format_cents(int(data['relief_paid_cents']))} paid,"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
