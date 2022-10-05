"""CLI commands for gift vouchers: designs, issue, spend, reports."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import vouchers
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _design_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for design in rows:
        row = dict(design)
        row["face"] = (
            "open" if design["open_amount"] else format_cents(int(design["face_value_cents"]))
        )
        row["band"] = (
            f"{format_cents(int(design['min_value_cents']))}-"
            f"{format_cents(int(design['max_value_cents']))}"
            if design["open_amount"]
            else "-"
        )
        row["outstanding"] = format_cents(int(design["outstanding_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("face", "Face"),
            ("band", "Band"),
            ("validity_days", "Valid days"),
            ("allow_partial", "Partial"),
            ("transferable", "Transfer"),
            ("vouchers_active", "Active"),
            ("outstanding", "Outstanding"),
            ("status", "Status"),
        ],
    )


def _voucher_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for voucher in rows:
        row = dict(voucher)
        row["loaded"] = format_cents(int(voucher["loaded_cents"]))
        row["balance"] = format_cents(int(voucher["balance_cents"]))
        row["paid"] = format_cents(int(voucher["paid_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("design_code", "Design"),
            ("loaded", "Loaded"),
            ("balance", "Balance"),
            ("paid", "Paid"),
            ("channel", "Channel"),
            ("issued_on", "Issued"),
            ("expires_on", "Expires"),
            ("recipient_name", "Recipient"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``voucher`` command group."""
    group = add_group(subparsers, "voucher", "Gift vouchers: issue, redeem, liability")

    design_add = add_command(group, "design-add", "Add a voucher design", _design_add)
    design_add.add_argument("code")
    design_add.add_argument("name")
    design_add.add_argument("--face", help="fixed denomination, e.g. 25")
    design_add.add_argument("--min", dest="min_value", help="open-amount minimum")
    design_add.add_argument("--max", dest="max_value", help="open-amount maximum")
    design_add.add_argument("--validity-days", type=int, default=365)
    design_add.add_argument("--no-partial", action="store_true")
    design_add.add_argument("--no-transfer", action="store_true")

    design_status = add_command(
        group, "design-status", "Retire/reactivate a design", _design_status
    )
    design_status.add_argument("code")
    design_status.add_argument("status", choices=vouchers.DESIGN_STATUSES)

    design_list = add_command(group, "design-list", "List designs", _design_list)
    design_list.add_argument("--status", choices=vouchers.DESIGN_STATUSES)

    issue = add_command(group, "issue", "Issue a voucher", _issue)
    issue.add_argument("design")
    issue.add_argument("issued_on")
    issue.add_argument("--amount", help="face value for open-amount designs")
    issue.add_argument("--paid", help="amount actually paid (default: face, comp: 0)")
    issue.add_argument("--code", help="printed code (default: generated)")
    issue.add_argument("--channel", choices=vouchers.CHANNELS, default="box_office")
    issue.add_argument("--purchaser", default="")
    issue.add_argument("--purchaser-email", default="")
    issue.add_argument("--recipient", default="")
    issue.add_argument("--recipient-email", default="")
    issue.add_argument("--message", default="")

    show = add_command(group, "show", "Show one voucher", _show)
    show.add_argument("code")

    listing = add_command(group, "list", "List vouchers", _list)
    listing.add_argument("--design")
    listing.add_argument("--status", choices=vouchers.VOUCHER_STATUSES)
    listing.add_argument("--recipient-email")

    redeem = add_command(group, "redeem", "Spend voucher balance", _redeem)
    redeem.add_argument("code")
    redeem.add_argument("amount")
    redeem.add_argument("redeemed_on")
    redeem.add_argument("--purpose", choices=vouchers.PURPOSES, default="tickets")
    redeem.add_argument("--order", type=int)
    redeem.add_argument("--performance", type=int)
    redeem.add_argument("--note", default="")

    redemptions = add_command(group, "redemptions", "List redemptions", _redemptions)
    redemptions.add_argument("code", nargs="?")

    reverse = add_command(group, "reverse", "Reverse a redemption", _reverse)
    reverse.add_argument("redemption_id", type=int)
    reverse.add_argument("reversed_on")
    reverse.add_argument("--reason", default="")

    topup = add_command(group, "topup", "Load more value onto a voucher", _topup)
    topup.add_argument("code")
    topup.add_argument("amount")
    topup.add_argument("topped_on")
    topup.add_argument("--paid")
    topup.add_argument("--payment", choices=vouchers.PAYMENT_METHODS, default="card")

    transfer = add_command(group, "transfer", "Hand a voucher to someone else", _transfer)
    transfer.add_argument("code")
    transfer.add_argument("recipient")
    transfer.add_argument("--recipient-email", default="")

    void = add_command(group, "void", "Void an unspent voucher", _void)
    void.add_argument("code")
    void.add_argument("voided_on")
    void.add_argument("--reason", default="")

    refund = add_command(group, "refund", "Refund the unspent paid share", _refund)
    refund.add_argument("code")
    refund.add_argument("refunded_on")
    refund.add_argument("--reason", default="")

    sweep = add_command(group, "expire-sweep", "Close lapsed vouchers", _sweep)
    sweep.add_argument("as_of")

    report = add_command(group, "report", "Voucher reports", _report)
    report.add_argument("kind", choices=("liability", "period", "expiring"))
    report.add_argument("--since")
    report.add_argument("--until")
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=30)


def _design_add(ctx: Context, args: argparse.Namespace) -> Result:
    design = vouchers.add_design(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        face_value_cents=parse_cents(args.face, "face") if args.face else 0,
        min_value_cents=parse_cents(args.min_value, "minimum") if args.min_value else 0,
        max_value_cents=parse_cents(args.max_value, "maximum") if args.max_value else 0,
        validity_days=args.validity_days,
        allow_partial=not args.no_partial,
        transferable=not args.no_transfer,
    )
    return Result(design, _design_table([design]))


def _design_status(ctx: Context, args: argparse.Namespace) -> Result:
    design = vouchers.set_design_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(design, _design_table([design]))


def _design_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = vouchers.list_designs(ctx.conn, status=args.status)
    return Result(rows, _design_table(rows))


def _issue(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.issue(
        ctx.conn,
        ctx.require_actor(),
        args.design,
        issued_on=args.issued_on,
        amount_cents=parse_cents(args.amount, "amount") if args.amount else None,
        paid_cents=parse_cents(args.paid, "paid") if args.paid else None,
        code=args.code,
        channel=args.channel,
        purchaser_name=args.purchaser,
        purchaser_email=args.purchaser_email,
        recipient_name=args.recipient,
        recipient_email=args.recipient_email,
        message=args.message,
    )
    return Result(voucher, _voucher_table([voucher]))


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.get_voucher(ctx.conn, args.code)
    return Result(voucher, _voucher_table([voucher]))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = vouchers.list_vouchers(
        ctx.conn,
        design_code=args.design,
        status=args.status,
        recipient_email=args.recipient_email,
    )
    return Result(rows, _voucher_table(rows))


def _redeem(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.redeem(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        redeemed_on=args.redeemed_on,
        purpose=args.purpose,
        order_id=args.order,
        performance_id=args.performance,
        note=args.note,
    )
    text = _voucher_table([voucher])
    text += (
        f"\nRedeemed {format_cents(int(voucher['redeemed_now_cents']))}"
        f" (redemption #{voucher['redemption_id']});"
        f" balance {format_cents(int(voucher['balance_cents']))}"
    )
    return Result(voucher, text)


def _redemptions(ctx: Context, args: argparse.Namespace) -> Result:
    rows = vouchers.list_redemptions(ctx.conn, args.code)
    shown = []
    for redemption in rows:
        row = dict(redemption)
        row["amount"] = format_cents(int(redemption["amount_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("id", "ID"),
            ("voucher_code", "Voucher"),
            ("redeemed_on", "Redeemed"),
            ("amount", "Amount"),
            ("purpose", "Purpose"),
            ("order_id", "Order"),
            ("performance_id", "Performance"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _reverse(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.reverse_redemption(
        ctx.conn,
        ctx.require_actor(),
        args.redemption_id,
        reversed_on=args.reversed_on,
        reason=args.reason,
    )
    return Result(voucher, _voucher_table([voucher]))


def _topup(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.topup(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        topped_on=args.topped_on,
        paid_cents=parse_cents(args.paid, "paid") if args.paid else None,
        payment_method=args.payment,
    )
    return Result(voucher, _voucher_table([voucher]))


def _transfer(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.transfer(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        recipient_name=args.recipient,
        recipient_email=args.recipient_email,
    )
    return Result(voucher, _voucher_table([voucher]))


def _void(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.void(
        ctx.conn, ctx.require_actor(), args.code, voided_on=args.voided_on, reason=args.reason
    )
    return Result(voucher, _voucher_table([voucher]))


def _refund(ctx: Context, args: argparse.Namespace) -> Result:
    voucher = vouchers.refund(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        refunded_on=args.refunded_on,
        reason=args.reason,
    )
    text = _voucher_table([voucher])
    text += f"\nRefunded {format_cents(int(voucher['refund_cents']))}"
    return Result(voucher, text)


def _sweep(ctx: Context, args: argparse.Namespace) -> Result:
    result = vouchers.expire_sweep(ctx.conn, ctx.require_actor(), as_of=args.as_of)
    text = (
        f"Expired {result['expired']} voucher(s) as of {result['as_of']};"
        f" breakage {format_cents(int(result['breakage_cents']))}"
    )
    if result["codes"]:
        text += f"\nCodes: {', '.join(result['codes'])}"
    return Result(result, text)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "liability":
        report = vouchers.liability_report(ctx.conn)
        text = _design_table(report["designs"])
        text += (
            f"\nOutstanding {format_cents(int(report['outstanding_cents']))}"
            f" across {report['active']} active voucher(s);"
            f" loaded {format_cents(int(report['loaded_cents']))},"
            f" paid {format_cents(int(report['paid_cents']))},"
            f" redeemed {format_cents(int(report['redeemed_cents']))},"
            f" breakage {format_cents(int(report['breakage_cents']))},"
            f" refunded {format_cents(int(report['refunded_cents']))}"
        )
        return Result(report, text)
    if args.kind == "period":
        if not args.since or not args.until:
            raise ValidationError("period report needs --since and --until", code="window_required")
        report = vouchers.period_report(ctx.conn, since=args.since, until=args.until)
        purposes = ", ".join(
            f"{purpose} {format_cents(int(amount))}"
            for purpose, amount in report["redeemed_by_purpose"].items()
        )
        text = (
            f"{report['since']} to {report['until']}: issued {report['issued_count']}"
            f" ({format_cents(int(report['issued_face_cents']))} face,"
            f" {format_cents(int(report['issued_paid_cents']))} paid),"
            f" top-ups {format_cents(int(report['topup_cents']))},"
            f" redeemed {format_cents(int(report['redeemed_cents']))}"
            f" in {report['redeemed_count']} redemption(s)"
        )
        if purposes:
            text += f"\nBy purpose: {purposes}"
        text += (
            f"\nBreakage {format_cents(int(report['breakage_cents']))},"
            f" refunded {format_cents(int(report['refunded_cents']))},"
            f" voided {report['voided_count']}"
        )
        return Result(report, text)
    if not args.as_of:
        raise ValidationError("expiring report needs --as-of", code="date_required")
    report = vouchers.expiring_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    text = _voucher_table(report["vouchers"])
    text += (
        f"\n{report['count']} voucher(s) expiring within {report['within_days']} day(s),"
        f" balance {format_cents(int(report['balance_cents']))}"
    )
    return Result(report, text)
