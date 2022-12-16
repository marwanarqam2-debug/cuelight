"""CLI commands for co-productions and settlements."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import coproduction
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _money(row: dict[str, Any], *fields: str) -> dict[str, Any]:
    shown = dict(row)
    for field in fields:
        shown[field.removesuffix("_cents")] = format_cents(int(row[field]))
    return shown


def _deal_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        _money(r, "contributions_cents", "costs_cents", "revenues_cents", "pool_balance_cents")
        for r in rows
    ]
    return table(
        shown,
        [
            ("code", "Code"),
            ("production_code", "Production"),
            ("title", "Title"),
            ("status", "Status"),
            ("partners", "Partners"),
            ("shares_bp", "Shares bp"),
            ("contributions", "Contributed"),
            ("costs", "Costs"),
            ("revenues", "Revenues"),
            ("pool_balance", "Pool"),
            ("unsettled_entries", "Unsettled"),
        ],
    )


def _partner_table(rows: list[dict[str, Any]]) -> str:
    shown = [_money(r, "contributions_cents") for r in rows]
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("share_bp", "Share bp"),
            ("is_lead", "Lead"),
            ("contributions", "Contributed"),
        ],
    )


def _entry_table(rows: list[dict[str, Any]]) -> str:
    shown = [_money(r, "amount_cents") for r in rows]
    return table(
        shown,
        [
            ("id", "ID"),
            ("occurred_on", "On"),
            ("kind", "Kind"),
            ("partner_code", "Partner"),
            ("category", "Category"),
            ("amount", "Amount"),
            ("settlement_id", "Settlement"),
            ("status", "Status"),
            ("description", "Description"),
        ],
    )


def _settlement_text(settlement: dict[str, Any]) -> str:
    head = (
        f"Settlement #{settlement['id']} {settlement['coproduction_code']}"
        f" {settlement['period_from']}..{settlement['period_to']}"
        f" [{settlement['status']}]: costs"
        f" {format_cents(int(settlement['costs_cents']))}, revenues"
        f" {format_cents(int(settlement['revenues_cents']))}, contributions"
        f" {format_cents(int(settlement['contributions_cents']))}"
    )
    if not settlement["lines"]:
        return head
    shown = []
    for line in settlement["lines"]:
        row = _money(
            line,
            "contributions_cents",
            "cost_share_cents",
            "revenue_share_cents",
            "net_cents",
            "paid_cents",
            "outstanding_cents",
        )
        shown.append(row)
    body = table(
        shown,
        [
            ("partner_code", "Partner"),
            ("share_bp", "Share bp"),
            ("contributions", "Contributed"),
            ("cost_share", "Cost share"),
            ("revenue_share", "Revenue share"),
            ("net", "Net"),
            ("direction", "Direction"),
            ("paid", "Paid"),
            ("outstanding", "Outstanding"),
        ],
    )
    return head + "\n" + body


def register(subparsers: Any) -> None:
    """Register the ``coprod`` command group."""
    group = add_group(subparsers, "coprod", "Co-production partners, pool money, settlements")

    add = add_command(group, "add", "Open a co-production deal", _add)
    add.add_argument("code")
    add.add_argument("production")
    add.add_argument("--title", default="")
    add.add_argument("--agreement-ref", default="")
    add.add_argument("--notes", default="")

    listing = add_command(group, "list", "List co-productions", _list)
    listing.add_argument("--status", choices=coproduction.STATUSES)

    show = add_command(group, "show", "Show one deal", _show)
    show.add_argument("code")

    status = add_command(group, "status", "Move a deal through its lifecycle", _status)
    status.add_argument("code")
    status.add_argument("status", choices=coproduction.STATUSES)

    partner_add = add_command(group, "partner-add", "Add a partner (draft only)", _partner_add)
    partner_add.add_argument("code")
    partner_add.add_argument("partner")
    partner_add.add_argument("name")
    partner_add.add_argument("share_bp", type=int)
    partner_add.add_argument("--lead", action="store_true")
    partner_add.add_argument("--email", default="")

    partner_list = add_command(group, "partner-list", "List partners", _partner_list)
    partner_list.add_argument("code")

    share = add_command(group, "share", "Re-cut a share (draft only)", _share)
    share.add_argument("code")
    share.add_argument("partner")
    share.add_argument("share_bp", type=int)

    entry_add = add_command(group, "entry-add", "Record pool money", _entry_add)
    entry_add.add_argument("code")
    entry_add.add_argument("kind", choices=coproduction.ENTRY_KINDS)
    entry_add.add_argument("amount")
    entry_add.add_argument("occurred_on")
    entry_add.add_argument("--partner")
    entry_add.add_argument("--category", default="")
    entry_add.add_argument("--description", default="")

    entry_void = add_command(group, "entry-void", "Void an unclaimed entry", _entry_void)
    entry_void.add_argument("entry_id", type=int)

    entry_list = add_command(group, "entry-list", "List entries", _entry_list)
    entry_list.add_argument("code")
    entry_list.add_argument("--kind", choices=coproduction.ENTRY_KINDS)
    entry_list.add_argument("--unsettled", action="store_true")

    settle = add_command(group, "settle", "Create a period settlement", _settle)
    settle.add_argument("code")
    settle.add_argument("period_from")
    settle.add_argument("period_to")

    settle_list = add_command(group, "settlement-list", "List settlements", _settlement_list)
    settle_list.add_argument("code")

    settle_show = add_command(group, "settlement-show", "Show a settlement", _settlement_show)
    settle_show.add_argument("settlement_id", type=int)

    settle_status = add_command(
        group, "settlement-status", "Issue or void a settlement", _settlement_status
    )
    settle_status.add_argument("settlement_id", type=int)
    settle_status.add_argument("status", choices=coproduction.SETTLEMENT_STATUSES)

    pay = add_command(group, "pay", "Pay/collect a partner line", _pay)
    pay.add_argument("settlement_id", type=int)
    pay.add_argument("partner")
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("--method", default="")

    report = add_command(group, "report", "Deal and partner reports", _report)
    report.add_argument("kind", choices=("deal", "partner"))
    report.add_argument("code")
    report.add_argument("--partner")


def _add(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.add_coproduction(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        title=args.title,
        agreement_ref=args.agreement_ref,
        notes=args.notes,
    )
    return Result(row, _deal_table([row]))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = coproduction.list_coproductions(ctx.conn, status=args.status)
    return Result(rows, _deal_table(rows))


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.get_coproduction(ctx.conn, args.code)
    return Result(row, _deal_table([row]))


def _status(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.set_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(row, _deal_table([row]))


def _partner_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.add_partner(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        code=args.partner,
        name=args.name,
        share_bp=args.share_bp,
        is_lead=args.lead,
        contact_email=args.email,
    )
    return Result(row, _partner_table([row]))


def _partner_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = coproduction.list_partners(ctx.conn, args.code)
    return Result(rows, _partner_table(rows))


def _share(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.set_share(
        ctx.conn, ctx.require_actor(), args.code, args.partner, args.share_bp
    )
    return Result(row, _partner_table([row]))


def _entry_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.add_entry(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        occurred_on=args.occurred_on,
        partner_code=args.partner,
        category=args.category,
        description=args.description,
    )
    return Result(row, _entry_table([row]))


def _entry_void(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.void_entry(ctx.conn, ctx.require_actor(), args.entry_id)
    return Result(row, _entry_table([row]))


def _entry_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = coproduction.list_entries(
        ctx.conn, args.code, kind=args.kind, unsettled_only=args.unsettled
    )
    return Result(rows, _entry_table(rows))


def _settle(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.create_settlement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        period_from=args.period_from,
        period_to=args.period_to,
    )
    return Result(row, _settlement_text(row))


def _settlement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = coproduction.list_settlements(ctx.conn, args.code)
    text = "\n".join(_settlement_text(row) for row in rows) or "(none)"
    return Result(rows, text)


def _settlement_show(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.get_settlement(ctx.conn, args.settlement_id)
    return Result(row, _settlement_text(row))


def _settlement_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.set_settlement_status(
        ctx.conn, ctx.require_actor(), args.settlement_id, args.status
    )
    return Result(row, _settlement_text(row))


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    row = coproduction.pay_line(
        ctx.conn,
        ctx.require_actor(),
        args.settlement_id,
        args.partner,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        method=args.method,
    )
    return Result(row, _settlement_text(row))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "partner":
        if not args.partner:
            raise ValidationError("partner report needs --partner", code="args_required")
        report = coproduction.partner_statement(ctx.conn, args.code, args.partner)
        text = (
            f"{report['partner_name']} ({report['partner_code']}) in"
            f" {report['coproduction_code']}: share {report['share_bp']}bp"
            f"{' (lead)' if report['is_lead'] else ''}, contributed"
            f" {format_cents(int(report['contributions_cents']))}, outstanding"
            f" {format_cents(int(report['outstanding_cents']))}"
        )
        if report["entries"]:
            text += "\n" + _entry_table(report["entries"])
        return Result(report, text)
    report = coproduction.deal_report(ctx.conn, args.code)
    text = (
        f"{report['coproduction_code']} ({report['production_code']})"
        f" [{report['status']}]: pool"
        f" {format_cents(int(report['pool_balance_cents']))}"
        f" (contributed {format_cents(int(report['contributions_cents']))},"
        f" costs {format_cents(int(report['costs_cents']))},"
        f" revenues {format_cents(int(report['revenues_cents']))}),"
        f" {report['unsettled_entries']} unsettled entr(ies), outstanding"
        f" {format_cents(int(report['outstanding_cents']))}\n" + _partner_table(report["partners"])
    )
    return Result(report, text)
