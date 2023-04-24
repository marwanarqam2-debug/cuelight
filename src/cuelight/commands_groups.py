"""CLI commands for group sales contracts."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import groups
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def register(subparsers: Any) -> None:
    """Register the ``group`` command group."""
    group = add_group(subparsers, "group", "Group sales contracts")

    add = add_command(group, "contract-add", "Draft a group contract", _contract_add)
    add.add_argument("production")
    add.add_argument("code")
    add.add_argument("organisation")
    add.add_argument("contact_name")
    add.add_argument("contact_email")
    add.add_argument("ticket_class")
    add.add_argument("seats", type=int)
    add.add_argument("price_per_seat")
    add.add_argument("final_count_deadline")
    add.add_argument("--deposit-percent", default="25")
    add.add_argument("--attrition-percent", default="80")

    listing = add_command(group, "list", "List group contracts", _list)
    listing.add_argument("production")
    listing.add_argument("--status", choices=groups.CONTRACT_STATUSES)

    show = add_command(group, "show", "Contract summary with allocations", _show)
    show.add_argument("production")
    show.add_argument("code")

    allocate = add_command(group, "allocate", "Allocate seats to a performance", _allocate)
    allocate.add_argument("production")
    allocate.add_argument("code")
    allocate.add_argument("performance_id", type=int)
    allocate.add_argument("seats", type=int)

    sign = add_command(group, "sign", "Sign (deposit paid, house checked)", _sign)
    sign.add_argument("production")
    sign.add_argument("code")
    sign.add_argument("--on", required=True)

    pay = add_command(group, "pay", "Record a payment", _pay)
    pay.add_argument("production")
    pay.add_argument("code")
    pay.add_argument("amount")
    pay.add_argument("--paid-on", required=True)
    pay.add_argument("--method", choices=groups.PAYMENT_METHODS, default="bank_transfer")
    pay.add_argument("--reference", default="")

    refund = add_command(group, "refund", "Refund an overpayment", _refund)
    refund.add_argument("production")
    refund.add_argument("code")
    refund.add_argument("amount")
    refund.add_argument("--paid-on", required=True)
    refund.add_argument("--method", choices=groups.PAYMENT_METHODS, default="bank_transfer")
    refund.add_argument("--reference", default="")

    final_count = add_command(group, "final-count", "Report a final count", _final_count)
    final_count.add_argument("production")
    final_count.add_argument("code")
    final_count.add_argument("performance_id", type=int)
    final_count.add_argument("seats", type=int)

    finalise = add_command(group, "finalise", "Finalise and price the bill", _finalise)
    finalise.add_argument("production")
    finalise.add_argument("code")
    finalise.add_argument("--on", required=True)

    settle = add_command(group, "settle", "Settle an exactly-paid bill", _settle)
    settle.add_argument("production")
    settle.add_argument("code")
    settle.add_argument("--on", required=True)

    cancel = add_command(group, "cancel", "Cancel on the forfeit scale", _cancel)
    cancel.add_argument("production")
    cancel.add_argument("code")
    cancel.add_argument("--on", required=True)

    deadlines = add_command(group, "deadlines", "Deposits and final counts due", _deadlines)
    deadlines.add_argument("--as-of", required=True)
    deadlines.add_argument("--within-days", type=int, default=30)

    revenue = add_command(group, "revenue", "Group revenue per production", _revenue)
    revenue.add_argument("production")


def _summary_text(data: dict[str, Any]) -> str:
    shown = dict(data)
    shown["price_per_seat"] = format_cents(int(data["price_per_seat_cents"]))
    shown["contracted_total"] = format_cents(int(data["contracted_total_cents"]))
    shown["deposit"] = (
        f"{format_cents(int(data['deposit_paid_cents']))} of"
        f" {format_cents(int(data['deposit_due_cents']))}"
        f" ({format_bp(int(data['deposit_bp']))})"
    )
    shown["attrition"] = (
        f"{format_bp(int(data['attrition_bp']))} (floor {data['attrition_floor_seats']} seats)"
    )
    shown["amount_due"] = (
        format_cents(int(data["amount_due_cents"])) if data["amount_due_cents"] is not None else "-"
    )
    shown["net_paid"] = format_cents(int(data["net_paid_cents"]))
    shown["balance"] = format_cents(int(data["balance_cents"]))
    shown["refund_due"] = format_cents(int(data["refund_due_cents"]))
    text = key_values(
        shown,
        [
            ("code", "Contract"),
            ("production_code", "Production"),
            ("organisation", "Organisation"),
            ("contact_name", "Contact"),
            ("contact_email", "Email"),
            ("ticket_class_code", "Ticket class"),
            ("status", "Status"),
            ("seats_contracted", "Seats contracted"),
            ("allocated_seats", "Seats allocated"),
            ("final_count", "Final count"),
            ("released_seats", "Seats released"),
            ("price_per_seat", "Price per seat"),
            ("contracted_total", "Contracted total"),
            ("deposit", "Deposit paid"),
            ("attrition", "Attrition"),
            ("final_count_deadline", "Final-count deadline"),
            ("amount_due", "Amount due"),
            ("net_paid", "Net paid"),
            ("balance", "Balance"),
            ("refund_due", "Refund due"),
        ],
    )
    allocations = [
        {
            **a,
            "final": a["final_seats"] if a["final_seats"] is not None else "-",
        }
        for a in data["allocations"]
    ]
    text += "\n" + table(
        allocations,
        [
            ("performance_id", "Perf"),
            ("curtain", "Curtain"),
            ("seats_allocated", "Allocated"),
            ("final", "Final"),
        ],
    )
    return text


def _contract_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.add_contract(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        organisation=args.organisation,
        contact_name=args.contact_name,
        contact_email=args.contact_email,
        ticket_class_code=args.ticket_class,
        seats_contracted=args.seats,
        price_per_seat_cents=parse_cents(args.price_per_seat, "price_per_seat"),
        final_count_deadline=args.final_count_deadline,
        deposit_bp=parse_percent_bp(args.deposit_percent, "deposit_percent"),
        attrition_bp=parse_percent_bp(args.attrition_percent, "attrition_percent"),
    )
    return Result(
        data,
        f"Group contract {data['code']} drafted for {data['organisation']}:"
        f" {data['seats_contracted']} seats,"
        f" {format_cents(int(data['contracted_total_cents']))} contracted,"
        f" deposit {format_cents(int(data['deposit_due_cents']))}.",
    )


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = groups.list_contracts(ctx.conn, args.production, status=args.status)
    shown = []
    for row in rows:
        item = dict(row)
        item["total"] = format_cents(int(row["contracted_total_cents"]))
        item["balance"] = format_cents(int(row["balance_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Contract"),
                ("organisation", "Organisation"),
                ("status", "Status"),
                ("seats_contracted", "Seats"),
                ("final_count", "Final"),
                ("total", "Contracted"),
                ("balance", "Balance"),
                ("final_count_deadline", "Deadline"),
            ],
        ),
    )


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.get_contract(ctx.conn, args.production, args.code)
    return Result(data, _summary_text(data))


def _allocate(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.allocate_performance(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.performance_id, args.seats
    )
    return Result(
        data,
        f"{args.seats} seats allocated to performance #{args.performance_id}"
        f" ({data['allocated_seats']} of {data['seats_contracted']}).",
    )


def _sign(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.sign_contract(
        ctx.conn, ctx.require_actor(), args.production, args.code, signed_on=args.on
    )
    return Result(data, f"Contract {data['code']} signed on {data['signed_on']}.")


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(
        data,
        f"Payment recorded: net paid {format_cents(int(data['net_paid_cents']))},"
        f" balance {format_cents(int(data['balance_cents']))}.",
    )


def _refund(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.record_refund(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(
        data,
        f"Refund recorded: refund still due" f" {format_cents(int(data['refund_due_cents']))}.",
    )


def _final_count(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.set_final_count(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.performance_id, args.seats
    )
    return Result(
        data,
        f"Final count for performance #{args.performance_id}: {args.seats} seats.",
    )


def _finalise(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.finalise_contract(
        ctx.conn, ctx.require_actor(), args.production, args.code, finalised_on=args.on
    )
    return Result(
        data,
        f"Contract {data['code']} finalised: final count {data['final_count']},"
        f" released {data['released_seats']},"
        f" bill {format_cents(int(data['amount_due_cents']))},"
        f" balance {format_cents(int(data['balance_cents']))},"
        f" refund due {format_cents(int(data['refund_due_cents']))}.",
    )


def _settle(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.settle_contract(
        ctx.conn, ctx.require_actor(), args.production, args.code, settled_on=args.on
    )
    return Result(
        data,
        f"Contract {data['code']} settled at" f" {format_cents(int(data['amount_due_cents']))}.",
    )


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.cancel_contract(
        ctx.conn, ctx.require_actor(), args.production, args.code, cancelled_on=args.on
    )
    return Result(
        data,
        f"Contract {data['code']} cancelled: forfeit"
        f" {format_cents(int(data['cancellation_fee_cents']))},"
        f" refund due {format_cents(int(data['refund_due_cents']))},"
        f" balance {format_cents(int(data['balance_cents']))}.",
    )


def _deadlines(ctx: Context, args: argparse.Namespace) -> Result:
    rows = groups.deadlines(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    shown = []
    for row in rows:
        item = dict(row)
        item["deposit_outstanding"] = format_cents(int(row["deposit_outstanding_cents"]))
        item["balance"] = format_cents(int(row["balance_cents"]))
        item["reasons"] = ", ".join(row["reasons"])
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("production_code", "Production"),
                ("code", "Contract"),
                ("organisation", "Organisation"),
                ("status", "Status"),
                ("final_count_deadline", "Deadline"),
                ("days_to_deadline", "Days"),
                ("deposit_outstanding", "Deposit out"),
                ("balance", "Balance"),
                ("reasons", "Why"),
            ],
        ),
    )


def _revenue(ctx: Context, args: argparse.Namespace) -> Result:
    data = groups.production_revenue(ctx.conn, args.production)
    shown = []
    for row in data["contracts"]:
        item = dict(row)
        item["contracted"] = format_cents(int(row["contracted_total_cents"]))
        item["billed"] = (
            format_cents(int(row["amount_due_cents"]))
            if row["amount_due_cents"] is not None
            else "-"
        )
        item["collected"] = format_cents(int(row["net_paid_cents"]))
        shown.append(item)
    text = (
        f"Group revenue {data['production_code']}: {data['contract_count']} contract(s),"
        f" contracted {format_cents(int(data['contracted_total_cents']))},"
        f" billed {format_cents(int(data['billed_cents']))},"
        f" collected {format_cents(int(data['collected_cents']))},"
        f" outstanding {format_cents(int(data['outstanding_cents']))}.\n"
        + table(
            shown,
            [
                ("code", "Contract"),
                ("organisation", "Organisation"),
                ("status", "Status"),
                ("seats_contracted", "Seats"),
                ("final_count", "Final"),
                ("contracted", "Contracted"),
                ("billed", "Billed"),
                ("collected", "Collected"),
            ],
        )
    )
    return Result(data, text)
