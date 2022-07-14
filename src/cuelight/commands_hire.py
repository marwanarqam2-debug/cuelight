"""CLI commands for venue hire."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import hire
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _space_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for space in rows:
        row = dict(space)
        row["hourly"] = format_cents(int(space["hourly_rate_cents"]))
        row["day"] = format_cents(int(space["day_rate_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("venue_code", "Venue"),
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("stage_code", "Stage"),
            ("capacity", "Cap"),
            ("hourly", "Hourly"),
            ("day", "Day"),
            ("min_hours", "Min h"),
            ("live_bookings", "Live"),
            ("status", "Status"),
        ],
    )


def _client_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for client in rows:
        row = dict(client)
        row["discount"] = format_bp(int(client["discount_bp"]))
        row["completed_value"] = format_cents(int(client["completed_value_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("email", "Email"),
            ("discount", "Discount"),
            ("bookings", "Bookings"),
            ("completed_value", "Completed value"),
        ],
    )


def _booking_text(booking: dict[str, Any]) -> str:
    shown = dict(booking)
    for source, target in (
        ("gross_cents", "gross"),
        ("discount_cents", "discount"),
        ("extras_cents", "extras_total"),
        ("total_cents", "total"),
        ("deposit_due_cents", "deposit_due"),
        ("paid_cents", "paid"),
        ("balance_cents", "balance"),
        ("cancellation_fee_cents", "cancellation_fee"),
        ("refund_due_cents", "refund_due"),
    ):
        shown[target] = format_cents(int(booking[source]))
    shown["deposit_percent"] = format_bp(int(booking["deposit_bp"]))
    lines = [
        key_values(
            shown,
            [
                ("code", "Booking"),
                ("title", "Title"),
                ("venue_code", "Venue"),
                ("space_code", "Space"),
                ("client_code", "Client"),
                ("starts_at", "Starts"),
                ("ends_at", "Ends"),
                ("minutes", "Minutes"),
                ("attendees", "Attendees"),
                ("rate_basis", "Rate basis"),
                ("billable_units", "Billable units"),
                ("gross", "Gross"),
                ("discount", "Discount"),
                ("extras_total", "Extras"),
                ("total", "Total"),
                ("deposit_percent", "Deposit %"),
                ("deposit_due", "Deposit due"),
                ("paid", "Paid"),
                ("balance", "Balance"),
                ("status", "Status"),
                ("cancellation_fee", "Cancellation fee"),
                ("refund_due", "Refund due"),
                ("cancellation_reason", "Cancellation reason"),
            ],
        )
    ]
    if booking["extras"]:
        extras = []
        for extra in booking["extras"]:
            row = dict(extra)
            row["unit"] = format_cents(int(extra["unit_cents"]))
            row["line_total"] = format_cents(int(extra["line_total_cents"]))
            extras.append(row)
        lines.append(
            "\nExtras:\n"
            + table(
                extras,
                [
                    ("id", "ID"),
                    ("kind", "Kind"),
                    ("description", "Description"),
                    ("quantity", "Qty"),
                    ("unit", "Unit"),
                    ("line_total", "Total"),
                ],
            )
        )
    if booking["payments"]:
        payments = []
        for payment in booking["payments"]:
            row = dict(payment)
            row["amount"] = format_cents(int(payment["amount_cents"]))
            payments.append(row)
        lines.append(
            "\nPayments:\n"
            + table(
                payments,
                [
                    ("id", "ID"),
                    ("kind", "Kind"),
                    ("paid_on", "Paid on"),
                    ("amount", "Amount"),
                    ("method", "Method"),
                    ("reference", "Reference"),
                ],
            )
        )
    return "\n".join(lines)


def _booking_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for booking in rows:
        row = dict(booking)
        row["total"] = format_cents(int(booking["total_cents"]))
        row["paid"] = format_cents(int(booking["paid_cents"]))
        row["balance"] = format_cents(int(booking["balance_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("venue_code", "Venue"),
            ("space_code", "Space"),
            ("client_code", "Client"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("total", "Total"),
            ("paid", "Paid"),
            ("balance", "Balance"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``hire`` command group."""
    group = add_group(subparsers, "hire", "Venue hire spaces, clients and bookings")

    space_add = add_command(group, "space-add", "Create a hireable space", _space_add)
    space_add.add_argument("venue")
    space_add.add_argument("code")
    space_add.add_argument("name")
    space_add.add_argument("kind", choices=hire.SPACE_KINDS)
    space_add.add_argument("--capacity", type=int, default=0)
    space_add.add_argument("--hourly-rate", default="0")
    space_add.add_argument("--day-rate", default="0")
    space_add.add_argument("--min-hours", type=int, default=1)
    space_add.add_argument("--stage")
    space_add.add_argument("--notes", default="")

    space_list = add_command(group, "space-list", "List hire spaces", _space_list)
    space_list.add_argument("--venue")
    space_list.add_argument("--kind", choices=hire.SPACE_KINDS)

    space_status = add_command(group, "space-status", "Activate/retire a space", _space_status)
    space_status.add_argument("venue")
    space_status.add_argument("code")
    space_status.add_argument("status", choices=("active", "inactive"))

    client_add = add_command(group, "client-add", "Create a hire client", _client_add)
    client_add.add_argument("code")
    client_add.add_argument("name")
    client_add.add_argument("--kind", choices=hire.CLIENT_KINDS, default="company")
    client_add.add_argument("--email", default="")
    client_add.add_argument("--phone", default="")
    client_add.add_argument("--discount", default="0")
    client_add.add_argument("--notes", default="")

    client_list = add_command(group, "client-list", "List hire clients", _client_list)
    client_list.add_argument("--kind", choices=hire.CLIENT_KINDS)

    booking_add = add_command(group, "booking-add", "Open a hire enquiry", _booking_add)
    booking_add.add_argument("code")
    booking_add.add_argument("venue")
    booking_add.add_argument("space")
    booking_add.add_argument("client")
    booking_add.add_argument("title")
    booking_add.add_argument("starts_at")
    booking_add.add_argument("ends_at")
    booking_add.add_argument("--attendees", type=int, default=0)
    booking_add.add_argument("--rate-basis", choices=hire.RATE_BASES, default="hourly")
    booking_add.add_argument("--deposit", default="25")
    booking_add.add_argument("--notes", default="")

    booking_show = add_command(group, "booking-show", "Show one booking", _booking_show)
    booking_show.add_argument("code")

    booking_list = add_command(group, "booking-list", "List bookings", _booking_list)
    booking_list.add_argument("--status", choices=hire.BOOKING_STATUSES)
    booking_list.add_argument("--client")
    booking_list.add_argument("--venue")

    booking_status = add_command(
        group, "booking-status", "Move a booking through its lifecycle", _booking_status
    )
    booking_status.add_argument("code")
    booking_status.add_argument("status", choices=hire.BOOKING_STATUSES)
    booking_status.add_argument("--as-of")
    booking_status.add_argument("--reason", default="")

    extra_add = add_command(group, "extra-add", "Add a charged extra", _extra_add)
    extra_add.add_argument("booking")
    extra_add.add_argument("kind", choices=hire.EXTRA_KINDS)
    extra_add.add_argument("description")
    extra_add.add_argument("unit_price")
    extra_add.add_argument("--quantity", type=int, default=1)

    extra_remove = add_command(group, "extra-remove", "Remove an extra", _extra_remove)
    extra_remove.add_argument("booking")
    extra_remove.add_argument("extra_id", type=int)

    pay = add_command(group, "pay", "Take a payment for a booking", _pay)
    pay.add_argument("booking")
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("--method", choices=hire.PAYMENT_METHODS, default="card")
    pay.add_argument("--reference", default="")

    refund = add_command(group, "refund", "Refund money taken for a booking", _refund)
    refund.add_argument("booking")
    refund.add_argument("amount")
    refund.add_argument("paid_on")
    refund.add_argument("--method", choices=hire.PAYMENT_METHODS, default="card")
    refund.add_argument("--reference", default="")

    report = add_command(group, "report", "Hire reports", _report)
    report.add_argument("kind", choices=("utilisation", "outstanding", "upcoming"))
    report.add_argument("--since")
    report.add_argument("--until")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=30)


def _space_add(ctx: Context, args: argparse.Namespace) -> Result:
    space = hire.add_space(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        name=args.name,
        kind=args.kind,
        capacity=args.capacity,
        hourly_rate_cents=parse_cents(args.hourly_rate, "hourly rate"),
        day_rate_cents=parse_cents(args.day_rate, "day rate"),
        min_hours=args.min_hours,
        stage_code=args.stage,
        notes=args.notes,
    )
    return Result(space, _space_table([space]))


def _space_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hire.list_spaces(ctx.conn, venue_code=args.venue, kind=args.kind)
    return Result(rows, _space_table(rows))


def _space_status(ctx: Context, args: argparse.Namespace) -> Result:
    space = hire.set_space_status(ctx.conn, ctx.require_actor(), args.venue, args.code, args.status)
    return Result(space, _space_table([space]))


def _client_add(ctx: Context, args: argparse.Namespace) -> Result:
    client = hire.add_client(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        email=args.email,
        phone=args.phone,
        discount_bp=parse_percent_bp(args.discount, "discount"),
        notes=args.notes,
    )
    return Result(client, _client_table([client]))


def _client_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hire.list_clients(ctx.conn, kind=args.kind)
    return Result(rows, _client_table(rows))


def _booking_add(ctx: Context, args: argparse.Namespace) -> Result:
    booking = hire.add_booking(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        space_code=args.space,
        client_code=args.client,
        title=args.title,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        attendees=args.attendees,
        rate_basis=args.rate_basis,
        deposit_bp=parse_percent_bp(args.deposit, "deposit"),
        notes=args.notes,
    )
    return Result(booking, _booking_text(booking))


def _booking_show(ctx: Context, args: argparse.Namespace) -> Result:
    booking = hire.get_booking(ctx.conn, args.code)
    return Result(booking, _booking_text(booking))


def _booking_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hire.list_bookings(
        ctx.conn, status=args.status, client_code=args.client, venue_code=args.venue
    )
    return Result(rows, _booking_table(rows))


def _booking_status(ctx: Context, args: argparse.Namespace) -> Result:
    booking = hire.set_booking_status(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.status,
        as_of=args.as_of,
        reason=args.reason,
    )
    return Result(booking, _booking_text(booking))


def _extra_add(ctx: Context, args: argparse.Namespace) -> Result:
    booking = hire.add_extra(
        ctx.conn,
        ctx.require_actor(),
        args.booking,
        kind=args.kind,
        description=args.description,
        quantity=args.quantity,
        unit_cents=parse_cents(args.unit_price, "unit price"),
    )
    return Result(booking, _booking_text(booking))


def _extra_remove(ctx: Context, args: argparse.Namespace) -> Result:
    booking = hire.remove_extra(ctx.conn, ctx.require_actor(), args.booking, args.extra_id)
    return Result(booking, _booking_text(booking))


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    booking = hire.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.booking,
        amount_cents=parse_cents(args.amount),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(booking, _booking_text(booking))


def _refund(ctx: Context, args: argparse.Namespace) -> Result:
    booking = hire.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.booking,
        amount_cents=parse_cents(args.amount),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
        refund=True,
    )
    return Result(booking, _booking_text(booking))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "utilisation":
        if not args.since or not args.until:
            raise ValidationError("utilisation needs --since and --until", code="window_required")
        report = hire.utilisation_report(ctx.conn, since=args.since, until=args.until)
        rows = []
        for space in report["spaces"]:
            row = dict(space)
            row["revenue"] = format_cents(int(space["revenue_cents"]))
            rows.append(row)
        text = table(
            rows,
            [
                ("venue_code", "Venue"),
                ("space_code", "Space"),
                ("kind", "Kind"),
                ("bookings", "Bookings"),
                ("booked_hours", "Hours"),
                ("revenue", "Revenue"),
            ],
        )
        text += f"\nTotal revenue: {format_cents(int(report['total_revenue_cents']))}"
        return Result(report, text)
    if args.kind == "outstanding":
        report = hire.outstanding_report(ctx.conn)
        text = _booking_table(report["bookings"])
        text += (
            f"\nTotal outstanding: {format_cents(int(report['total_outstanding_cents']))}"
            f" (deposits {format_cents(int(report['deposit_outstanding_cents']))})"
        )
        return Result(report, text)
    if not args.as_of:
        raise ValidationError("upcoming needs --as-of", code="as_of_required")
    report = hire.upcoming_report(ctx.conn, as_of=args.as_of, days=args.days)
    text = _booking_table(report["bookings"])
    text += f"\nExpected revenue: {format_cents(int(report['expected_revenue_cents']))}"
    return Result(report, text)
