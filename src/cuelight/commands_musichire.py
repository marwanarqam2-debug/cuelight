"""CLI commands for orchestral music hire agreements."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import musichire
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _agreement_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["balance"] = format_cents(int(row["balance_due_cents"]))
        item["held"] = format_cents(int(row["deposit_held_cents"]))
        item["parts_out_count"] = len(row["parts_out"])
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Code"),
            ("publisher", "Publisher"),
            ("status", "Status"),
            ("starts_on", "From"),
            ("ends_on", "To"),
            ("balance", "Balance due"),
            ("held", "Deposit held"),
            ("parts_out_count", "Copies out"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``musichire`` command group."""
    group = add_group(subparsers, "musichire", "Music hire agreements with publishers")

    add = add_command(group, "add", "Draft a hire agreement", _add)
    add.add_argument("production")
    add.add_argument("code")
    add.add_argument("publisher")
    add.add_argument("starts_on")
    add.add_argument("ends_on")
    add.add_argument("--per-performance-fee", default="0")
    add.add_argument("--parts-rental", default="0")
    add.add_argument("--deposit", default="0")
    add.add_argument("--notes", default="")

    show = add_command(group, "show", "Show one agreement", _show)
    show.add_argument("production")
    show.add_argument("code")

    listing = add_command(group, "list", "List agreements", _list)
    listing.add_argument("production")
    listing.add_argument("--status", choices=musichire.STATUSES)

    link = add_command(group, "link", "Link a music part set", _link)
    link.add_argument("production")
    link.add_argument("code")
    link.add_argument("part")

    status = add_command(group, "status", "Activate/cancel/close", _status)
    status.add_argument("production")
    status.add_argument("code")
    status.add_argument("status", choices=musichire.STATUSES)

    accrue = add_command(group, "accrue", "Accrue rental and performance fees", _accrue)
    accrue.add_argument("production")
    accrue.add_argument("code")
    accrue.add_argument("--charged-on", required=True)

    charge = add_command(group, "charge", "Record a damage/loss/other charge", _charge)
    charge.add_argument("production")
    charge.add_argument("code")
    charge.add_argument("kind", choices=("damage", "loss", "other"))
    charge.add_argument("amount")
    charge.add_argument("--charged-on", required=True)
    charge.add_argument("--description", default="")
    charge.add_argument("--issue-id", type=int)

    pay = add_command(group, "pay", "Record a payment or deposit movement", _pay)
    pay.add_argument("production")
    pay.add_argument("code")
    pay.add_argument("kind", choices=musichire.PAYMENT_KINDS)
    pay.add_argument("amount")
    pay.add_argument("--paid-on", required=True)
    pay.add_argument("--reference", default="")

    statement = add_command(group, "statement", "Publisher statement", _statement)
    statement.add_argument("production")
    statement.add_argument("code")

    overdue = add_command(group, "overdue", "Overdue unreturned parts", _overdue)
    overdue.add_argument("--as-of", required=True)
    overdue.add_argument("--production")

    report = add_command(group, "report", "Production hire report", _report)
    report.add_argument("production")


def _add(ctx: Context, args: argparse.Namespace) -> Result:
    row = musichire.add_agreement(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        publisher=args.publisher,
        per_performance_fee_cents=parse_cents(args.per_performance_fee, "per-performance-fee"),
        parts_rental_cents=parse_cents(args.parts_rental, "parts-rental"),
        deposit_cents=parse_cents(args.deposit, "deposit"),
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        notes=args.notes,
    )
    return Result(row, _agreement_table([row]))


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    row = musichire.get_agreement(ctx.conn, args.production, args.code)
    return Result(row, _agreement_table([row]))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = musichire.list_agreements(ctx.conn, args.production, status=args.status)
    return Result(rows, _agreement_table(rows))


def _link(ctx: Context, args: argparse.Namespace) -> Result:
    row = musichire.link_part(ctx.conn, ctx.require_actor(), args.production, args.code, args.part)
    return Result(row, _agreement_table([row]))


def _status(ctx: Context, args: argparse.Namespace) -> Result:
    row = musichire.set_agreement_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.status
    )
    return Result(row, _agreement_table([row]))


def _accrue(ctx: Context, args: argparse.Namespace) -> Result:
    row = musichire.accrue(
        ctx.conn, ctx.require_actor(), args.production, args.code, charged_on=args.charged_on
    )
    text = _agreement_table([row])
    created = row["charges_created"]
    total = sum(int(c["amount_cents"]) for c in created)
    text += f"\n{len(created)} charge(s) accrued, {format_cents(total)}."
    return Result(row, text)


def _charge(ctx: Context, args: argparse.Namespace) -> Result:
    row = musichire.record_charge(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        charged_on=args.charged_on,
        description=args.description,
        issue_id=args.issue_id,
    )
    return Result(row, _agreement_table([row]))


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    row = musichire.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(row, _agreement_table([row]))


def _statement(ctx: Context, args: argparse.Namespace) -> Result:
    statement = musichire.statement(ctx.conn, args.production, args.code)
    agreement = statement["agreement"]
    lines = [
        f"{agreement['code']} ({agreement['publisher']}, {agreement['status']}):"
        f" charges {format_cents(int(agreement['charges_cents']))},"
        f" paid {format_cents(int(agreement['paid_cents']))},"
        f" balance due {format_cents(int(agreement['balance_due_cents']))},"
        f" deposit held {format_cents(int(agreement['deposit_held_cents']))}"
        f" (refundable {format_cents(int(agreement['refundable_cents']))})",
        f"  {statement['performances_charged']} performance(s) charged;"
        f" by kind {statement['charges_by_kind']}",
    ]
    if statement["charges"]:
        shown = []
        for charge in statement["charges"]:
            item = dict(charge)
            item["amount"] = format_cents(int(charge["amount_cents"]))
            shown.append(item)
        lines.append(
            table(
                shown,
                [
                    ("charged_on", "Charged"),
                    ("kind", "Kind"),
                    ("amount", "Amount"),
                    ("description", "Description"),
                ],
            )
        )
    if statement["payments"]:
        shown = []
        for payment in statement["payments"]:
            item = dict(payment)
            item["amount"] = format_cents(int(payment["amount_cents"]))
            shown.append(item)
        lines.append(
            table(
                shown,
                [
                    ("paid_on", "Paid"),
                    ("kind", "Kind"),
                    ("amount", "Amount"),
                    ("reference", "Reference"),
                ],
            )
        )
    return Result(statement, "\n".join(lines))


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    report = musichire.overdue_report(ctx.conn, as_of=args.as_of, production_code=args.production)
    lines = [f"{report['count']} overdue part copy(ies) as of {report['as_of']}"]
    if report["overdue"]:
        lines.append(
            table(
                report["overdue"],
                [
                    ("agreement_code", "Agreement"),
                    ("part_code", "Part"),
                    ("person_code", "With"),
                    ("issued_on", "Issued"),
                    ("due_on", "Due"),
                    ("days_overdue", "Days overdue"),
                ],
            )
        )
    return Result(report, "\n".join(lines))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = musichire.production_report(ctx.conn, args.production)
    lines = [
        f"{report['production_code']}: charges"
        f" {format_cents(int(report['charges_cents']))}, paid"
        f" {format_cents(int(report['paid_cents']))}, balance due"
        f" {format_cents(int(report['balance_due_cents']))}, deposit held"
        f" {format_cents(int(report['deposit_held_cents']))},"
        f" {report['parts_out']} copy(ies) out"
    ]
    if report["agreements"]:
        lines.append(_agreement_table(report["agreements"]))
    return Result(report, "\n".join(lines))
