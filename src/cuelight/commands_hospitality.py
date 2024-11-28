"""CLI commands for corporate hospitality and premium packages."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import hospitality
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _money_rows(rows: list[dict[str, Any]], fields: dict[str, str]) -> list[dict[str, Any]]:
    shown = []
    for row in rows:
        item = dict(row)
        for source, target in fields.items():
            item[target] = format_cents(int(row[source]))
        shown.append(item)
    return shown


def _booking_table(rows: list[dict[str, Any]]) -> str:
    shown = _money_rows(
        rows, {"total_cents": "total", "paid_cents": "paid", "balance_cents": "balance"}
    )
    return table(
        shown,
        [
            ("code", "Booking"),
            ("organisation", "Organisation"),
            ("space_code", "Space"),
            ("package_code", "Package"),
            ("performance_date", "Performance"),
            ("guests", "Guests"),
            ("status", "Status"),
            ("total", "Total"),
            ("paid", "Paid"),
            ("balance", "Balance"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``hospitality`` command group."""
    group = add_group(subparsers, "hospitality", "Corporate hospitality and premium packages")

    space = add_command(group, "space-add", "Register a hospitality space", _space_add)
    space.add_argument("venue")
    space.add_argument("code")
    space.add_argument("name")
    space.add_argument("capacity", type=int)
    space.add_argument("--kind", default="suite", choices=hospitality.SPACE_KINDS)
    space.add_argument("--hire-fee", default="0")

    spaces = add_command(group, "spaces", "List spaces at a venue", _space_list)
    spaces.add_argument("venue")
    spaces.add_argument("--status", choices=hospitality.SPACE_STATUSES)

    space_status = add_command(group, "space-status", "Change space status", _space_status)
    space_status.add_argument("venue")
    space_status.add_argument("code")
    space_status.add_argument("status", choices=hospitality.SPACE_STATUSES)

    space_fee = add_command(group, "space-fee", "Change space hire fee", _space_fee)
    space_fee.add_argument("venue")
    space_fee.add_argument("code")
    space_fee.add_argument("hire_fee")

    package = add_command(group, "package-add", "Register a package", _package_add)
    package.add_argument("code")
    package.add_argument("name")
    package.add_argument("price_per_person")
    package.add_argument("max_guests", type=int)
    package.add_argument("valid_from")
    package.add_argument("--tier", default="standard", choices=hospitality.PACKAGE_TIERS)
    package.add_argument("--includes", default="")
    package.add_argument("--min-guests", type=int, default=1)
    package.add_argument("--production", default="")
    package.add_argument("--valid-to", default="")
    package.add_argument("--tax-percent", default="0")

    packages = add_command(group, "packages", "List packages", _package_list)
    packages.add_argument("--status", choices=hospitality.PACKAGE_STATUSES)
    packages.add_argument("--tier", choices=hospitality.PACKAGE_TIERS)
    packages.add_argument("--production")

    package_status = add_command(group, "package-status", "Change package status", _package_status)
    package_status.add_argument("code")
    package_status.add_argument("status", choices=hospitality.PACKAGE_STATUSES)

    package_price = add_command(group, "package-price", "Change per-person price", _package_price)
    package_price.add_argument("code")
    package_price.add_argument("price_per_person")

    booking = add_command(group, "booking-add", "Open a booking enquiry", _booking_add)
    booking.add_argument("code")
    booking.add_argument("venue")
    booking.add_argument("space")
    booking.add_argument("package")
    booking.add_argument("performance_id", type=int)
    booking.add_argument("organisation")
    booking.add_argument("contact_name")
    booking.add_argument("guests", type=int)
    booking.add_argument("deposit_due_on")
    booking.add_argument("balance_due_on")
    booking.add_argument("--contact-email", default="")
    booking.add_argument("--enquiry-on")
    booking.add_argument("--deposit-percent", default="25")
    booking.add_argument("--booker", default="")
    booking.add_argument("--final-days", type=int, default=7)
    booking.add_argument("--notes", default="")

    bookings = add_command(group, "bookings", "List bookings", _booking_list)
    bookings.add_argument("--status", choices=hospitality.BOOKING_STATUSES)
    bookings.add_argument("--venue")
    bookings.add_argument("--package")
    bookings.add_argument("--organisation")

    show = add_command(group, "booking-show", "Show one booking", _booking_show)
    show.add_argument("code")

    hold = add_command(group, "hold", "Hold the space (provisional)", _hold)
    hold.add_argument("code")
    hold.add_argument("on")
    hold.add_argument("--hold-days", type=int, default=14)

    extend = add_command(group, "hold-extend", "Extend a provisional hold", _hold_extend)
    extend.add_argument("code")
    extend.add_argument("on")
    extend.add_argument("extra_days", type=int)

    expire = add_command(group, "expire-holds", "Release expired holds", _expire_holds)
    expire.add_argument("on")

    confirm = add_command(group, "confirm", "Confirm (deposit paid)", _confirm)
    confirm.add_argument("code")
    confirm.add_argument("on")

    fulfil = add_command(group, "fulfil", "Mark fulfilled", _fulfil)
    fulfil.add_argument("code")
    fulfil.add_argument("on")
    fulfil.add_argument("--actual-guests", type=int)

    no_show = add_command(group, "no-show", "Mark a no-show", _no_show)
    no_show.add_argument("code")
    no_show.add_argument("on")
    no_show.add_argument("--note", default="")

    cancel = add_command(group, "cancel", "Cancel under the refund policy", _cancel)
    cancel.add_argument("code")
    cancel.add_argument("on")
    cancel.add_argument("reason")
    cancel.add_argument("--refund-approved-by", default="")

    guests = add_command(group, "guests", "Change guest numbers", _guests)
    guests.add_argument("code")
    guests.add_argument("guests", type=int)
    guests.add_argument("on")
    guests.add_argument("--manager-override", default="")

    addon = add_command(group, "addon-add", "Add an add-on", _addon_add)
    addon.add_argument("code")
    addon.add_argument("kind", choices=hospitality.ADDON_KINDS)
    addon.add_argument("quantity", type=int)
    addon.add_argument("unit_price")
    addon.add_argument("--description", default="")
    addon.add_argument("--added-on")

    addon_remove = add_command(group, "addon-remove", "Remove an add-on", _addon_remove)
    addon_remove.add_argument("code")
    addon_remove.add_argument("addon_id", type=int)
    addon_remove.add_argument("on")
    addon_remove.add_argument("reason")

    requirement = add_command(
        group, "requirement-set", "Record a dietary/access requirement", _requirement_set
    )
    requirement.add_argument("code")
    requirement.add_argument("kind", choices=hospitality.REQUIREMENT_KINDS)
    requirement.add_argument("label")
    requirement.add_argument("guest_count", type=int)
    requirement.add_argument("--notes", default="")
    requirement.add_argument("--on")
    requirement.add_argument("--manager-override", default="")

    requirement_remove = add_command(
        group, "requirement-remove", "Drop a requirement", _requirement_remove
    )
    requirement_remove.add_argument("code")
    requirement_remove.add_argument("kind", choices=hospitality.REQUIREMENT_KINDS)
    requirement_remove.add_argument("label")
    requirement_remove.add_argument("--on")
    requirement_remove.add_argument("--manager-override", default="")

    pay = add_command(group, "pay", "Record a deposit/balance/refund", _pay)
    pay.add_argument("code")
    pay.add_argument("kind", choices=hospitality.PAYMENT_KINDS)
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("reference")
    pay.add_argument("--method", default="bank_transfer", choices=hospitality.PAYMENT_METHODS)
    pay.add_argument("--approved-by", default="")
    pay.add_argument("--reason", default="")

    payments = add_command(group, "payments", "Payment ledger for a booking", _payments)
    payments.add_argument("code")
    payments.add_argument("--kind", choices=hospitality.PAYMENT_KINDS)

    invoice = add_command(group, "invoice-issue", "Issue an invoice", _invoice_issue)
    invoice.add_argument("code")
    invoice.add_argument("issued_on")
    invoice.add_argument("due_on")

    invoice_void = add_command(group, "invoice-void", "Void an issued invoice", _invoice_void)
    invoice_void.add_argument("number")
    invoice_void.add_argument("reason")
    invoice_void.add_argument("approved_by")

    invoices = add_command(group, "invoices", "List invoices/credit notes", _invoice_list)
    invoices.add_argument("--status", choices=hospitality.INVOICE_STATUSES)
    invoices.add_argument("--kind", choices=hospitality.INVOICE_KINDS)
    invoices.add_argument("--booking")

    pipeline = add_command(group, "pipeline", "Bookings pipeline report", _pipeline)
    pipeline.add_argument("on")

    add_command(group, "revenue", "Recognised revenue report", _revenue)

    outstanding = add_command(group, "outstanding", "Deposits and overdue balances", _outstanding)
    outstanding.add_argument("on")

    utilisation = add_command(group, "utilisation", "Space utilisation", _utilisation)
    utilisation.add_argument("from_on")
    utilisation.add_argument("to_on")

    add_command(group, "refunds", "Cancellation refunds report", _refunds)

    digest = add_command(group, "digest", "Hospitality digest", _digest)
    digest.add_argument("on")


def _space_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.add_space(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        code=args.code,
        name=args.name,
        kind=args.kind,
        capacity=args.capacity,
        hire_fee_cents=parse_cents(args.hire_fee, "hire fee"),
    )
    return Result(
        data,
        f"Space {data['code']} at {data['venue_code']} holds {data['capacity']},"
        f" hire fee {format_cents(int(data['hire_fee_cents']))}.",
    )


def _space_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hospitality.list_spaces(ctx.conn, args.venue, status=args.status)
    shown = _money_rows(rows, {"hire_fee_cents": "hire_fee", "recognised_revenue_cents": "revenue"})
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Space"),
                ("name", "Name"),
                ("kind", "Kind"),
                ("capacity", "Capacity"),
                ("hire_fee", "Hire fee"),
                ("status", "Status"),
                ("live_bookings", "Live"),
                ("revenue", "Revenue"),
            ],
        ),
    )


def _space_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.set_space_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, args.status
    )
    return Result(data, f"Space {data['code']} is now {data['status']}.")


def _space_fee(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.set_space_hire_fee(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.code,
        parse_cents(args.hire_fee, "hire fee"),
    )
    return Result(
        data, f"Space {data['code']} hire fee now" f" {format_cents(int(data['hire_fee_cents']))}."
    )


def _package_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.add_package(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        tier=args.tier,
        price_per_person_cents=parse_cents(args.price_per_person, "price per person"),
        includes=args.includes,
        min_guests=args.min_guests,
        max_guests=args.max_guests,
        production_code=args.production,
        valid_from=args.valid_from,
        valid_to=args.valid_to,
        tax_bp=parse_percent_bp(args.tax_percent, "tax percent"),
    )
    return Result(data, f"Package {data['code']} registered (draft).")


def _package_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hospitality.list_packages(
        ctx.conn, status=args.status, tier=args.tier, production_code=args.production
    )
    shown = _money_rows(
        rows, {"price_per_person_cents": "price", "recognised_revenue_cents": "revenue"}
    )
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Package"),
                ("name", "Name"),
                ("tier", "Tier"),
                ("price", "Per person"),
                ("min_guests", "Min"),
                ("max_guests", "Max"),
                ("status", "Status"),
                ("production_code", "Production"),
                ("revenue", "Revenue"),
            ],
        ),
    )


def _package_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.set_package_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Package {data['code']} is now {data['status']}.")


def _package_price(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.set_package_price(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        parse_cents(args.price_per_person, "price per person"),
    )
    return Result(
        data,
        f"Package {data['code']} now"
        f" {format_cents(int(data['price_per_person_cents']))} per person.",
    )


def _booking_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.create_booking(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        space_code=args.space,
        package_code=args.package,
        performance_id=args.performance_id,
        organisation=args.organisation,
        contact_name=args.contact_name,
        contact_email=args.contact_email,
        guests=args.guests,
        enquiry_on=args.enquiry_on,
        deposit_bp=parse_percent_bp(args.deposit_percent, "deposit percent"),
        deposit_due_on=args.deposit_due_on,
        balance_due_on=args.balance_due_on,
        booked_by=args.booker,
        final_numbers_days=args.final_days,
        notes=args.notes,
    )
    return Result(
        data,
        f"Booking {data['code']} enquiry for {data['organisation']}:"
        f" {data['guests']} guests, total {format_cents(int(data['total_cents']))},"
        f" deposit {format_cents(int(data['deposit_due_cents']))}"
        f" due {data['deposit_due_on']}.",
    )


def _booking_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hospitality.list_bookings(
        ctx.conn,
        status=args.status,
        venue_code=args.venue,
        package_code=args.package,
        organisation=args.organisation,
    )
    return Result(rows, _booking_table(rows))


def _booking_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.get_booking(ctx.conn, args.code)
    lines = [_booking_table([data])]
    if data["addons"]:
        lines.append(
            table(
                _money_rows(data["addons"], {"total_cents": "total"}),
                [
                    ("id", "Add-on"),
                    ("kind", "Kind"),
                    ("quantity", "Qty"),
                    ("total", "Total"),
                    ("status", "Status"),
                ],
            )
        )
    if data["requirements"]:
        lines.append(
            table(
                data["requirements"],
                [("kind", "Requirement"), ("label", "Label"), ("guest_count", "Guests")],
            )
        )
    if data["payments"]:
        lines.append(
            table(
                _money_rows(data["payments"], {"amount_cents": "amount"}),
                [
                    ("paid_on", "Paid"),
                    ("kind", "Kind"),
                    ("amount", "Amount"),
                    ("method", "Method"),
                    ("reference", "Reference"),
                ],
            )
        )
    if data["invoices"]:
        lines.append(
            table(
                _money_rows(data["invoices"], {"total_cents": "total"}),
                [
                    ("number", "Document"),
                    ("kind", "Kind"),
                    ("total", "Total"),
                    ("status", "Status"),
                    ("due_on", "Due"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _hold(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.hold_booking(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, hold_days=args.hold_days
    )
    return Result(
        data, f"Booking {data['code']} provisional; hold expires {data['hold_expires_on']}."
    )


def _hold_extend(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.extend_hold(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, extra_days=args.extra_days
    )
    return Result(data, f"Booking {data['code']} hold now expires {data['hold_expires_on']}.")


def _expire_holds(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.expire_holds(ctx.conn, ctx.require_actor(), on=args.on)
    names = ", ".join(data["expired"]) or "none"
    return Result(data, f"Expired holds released: {names}.", exit_code=1 if data["count"] else 0)


def _confirm(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.confirm_booking(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Booking {data['code']} confirmed; balance"
        f" {format_cents(int(data['balance_cents']))} due {data['balance_due_on']}.",
    )


def _fulfil(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.fulfil_booking(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        actual_guests=args.actual_guests,
    )
    return Result(data, f"Booking {data['code']} fulfilled with {data['actual_guests']} guests.")


def _no_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.mark_no_show(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(
        data,
        f"Booking {data['code']} no-show; balance"
        f" {format_cents(int(data['balance_cents']))} still collectable.",
        exit_code=1 if int(data["balance_cents"]) > 0 else 0,
    )


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.cancel_booking(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        reason=args.reason,
        refund_approved_by=args.refund_approved_by,
    )
    return Result(
        data,
        f"Booking {data['code']} cancelled {data['days_before_performance']} days out;"
        f" refund {format_bp(int(data['refund_bp']))} of paid ="
        f" {format_cents(int(data['refund_due_cents']))} due back.",
    )


def _guests(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.set_guests(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        guests=args.guests,
        on=args.on,
        manager_override=args.manager_override,
    )
    return Result(
        data,
        f"Booking {data['code']} now {data['guests']} guests, total"
        f" {format_cents(int(data['total_cents']))}.",
    )


def _addon_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.add_addon(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        quantity=args.quantity,
        unit_price_cents=parse_cents(args.unit_price, "unit price"),
        description=args.description,
        added_on=args.added_on,
    )
    return Result(
        data,
        f"Add-on {data['addon_id']} added to {data['code']}; total now"
        f" {format_cents(int(data['total_cents']))}.",
    )


def _addon_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.remove_addon(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.addon_id,
        on=args.on,
        reason=args.reason,
    )
    return Result(
        data,
        f"Add-on removed from {data['code']}; total now"
        f" {format_cents(int(data['total_cents']))}.",
    )


def _requirement_set(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.set_requirement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        label=args.label,
        guest_count=args.guest_count,
        notes=args.notes,
        on=args.on,
        manager_override=args.manager_override,
    )
    return Result(
        data,
        f"Requirement recorded on {data['code']}: {args.kind} {args.label}"
        f" x{args.guest_count}.",
    )


def _requirement_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.remove_requirement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        label=args.label,
        on=args.on,
        manager_override=args.manager_override,
    )
    return Result(data, f"Requirement dropped from {data['code']}.")


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
        method=args.method,
        approved_by=args.approved_by,
        reason=args.reason,
    )
    return Result(
        data,
        f"{args.kind} recorded on {data['code']}; paid"
        f" {format_cents(int(data['paid_cents']))} of"
        f" {format_cents(int(data['total_cents']))}.",
    )


def _payments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hospitality.list_payments(ctx.conn, args.code, kind=args.kind)
    shown = _money_rows(rows, {"amount_cents": "amount"})
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("paid_on", "Paid"),
                ("kind", "Kind"),
                ("amount", "Amount"),
                ("method", "Method"),
                ("reference", "Reference"),
                ("approved_by", "Approved by"),
            ],
        ),
    )


def _invoice_issue(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.issue_invoice(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        issued_on=args.issued_on,
        due_on=args.due_on,
    )
    return Result(
        data,
        f"Invoice {data['number']} for {data['booking_code']}:"
        f" {format_cents(int(data['total_cents']))} ({data['status']}),"
        f" due {data['due_on']}.",
    )


def _invoice_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.void_invoice(
        ctx.conn,
        ctx.require_actor(),
        args.number,
        reason=args.reason,
        approved_by=args.approved_by,
    )
    return Result(data, f"Invoice {data['number']} voided.")


def _invoice_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = hospitality.list_invoices(
        ctx.conn, status=args.status, kind=args.kind, booking_code=args.booking
    )
    shown = _money_rows(rows, {"total_cents": "total"})
    return Result(
        rows,
        table(
            shown,
            [
                ("number", "Document"),
                ("kind", "Kind"),
                ("booking_code", "Booking"),
                ("organisation", "Organisation"),
                ("total", "Total"),
                ("status", "Status"),
                ("issued_on", "Issued"),
                ("due_on", "Due"),
            ],
        ),
    )


def _pipeline(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.pipeline_report(ctx.conn, on=args.on)
    rows = [
        {"status": status, **values, "total": format_cents(int(values["total_cents"]))}
        for status, values in data["by_status"].items()
    ]
    text = table(
        rows,
        [("status", "Status"), ("bookings", "Bookings"), ("guests", "Guests"), ("total", "Value")],
    )
    text += (
        f"\nPipeline value {format_cents(int(data['pipeline_value_cents']))};"
        f" holds expiring {len(data['holds_expiring_within_7d'])},"
        f" expired {len(data['holds_expired'])},"
        f" stale enquiries {len(data['stale_enquiries'])}."
    )
    return Result(data, text, exit_code=1 if data["holds_expired"] else 0)


def _revenue(ctx: Context, _args: argparse.Namespace) -> Result:
    data = hospitality.revenue_report(ctx.conn)
    shown = _money_rows(data["by_month"], {"total_cents": "total", "paid_cents": "paid"})
    text = table(
        shown,
        [
            ("month", "Month"),
            ("bookings", "Bookings"),
            ("guests", "Guests"),
            ("total", "Recognised"),
            ("paid", "Paid"),
        ],
    )
    text += (
        f"\nRecognised {format_cents(int(data['recognised_cents']))},"
        f" pipeline {format_cents(int(data['pipeline_value_cents']))}."
    )
    return Result(data, text)


def _outstanding(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.outstanding_report(ctx.conn, on=args.on)
    shown = _money_rows(
        data["rows"],
        {"deposit_shortfall_cents": "deposit_short", "balance_cents": "balance"},
    )
    text = table(
        shown,
        [
            ("code", "Booking"),
            ("organisation", "Organisation"),
            ("status", "Status"),
            ("deposit_short", "Deposit short"),
            ("deposit_due_on", "Deposit due"),
            ("balance", "Balance"),
            ("balance_due_on", "Balance due"),
            ("balance_overdue", "Overdue"),
        ],
    )
    text += (
        f"\nOverdue balances {format_cents(int(data['overdue_balance_cents']))}"
        f" across {data['overdue_balance_count']} booking(s);"
        f" overdue deposits {format_cents(int(data['overdue_deposit_cents']))}."
    )
    return Result(data, text, exit_code=1 if data["overdue_balance_count"] else 0)


def _utilisation(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.utilisation_report(ctx.conn, from_on=args.from_on, to_on=args.to_on)
    shown = []
    for row in data["spaces"]:
        item = dict(row)
        item["utilisation"] = format_bp(int(row["utilisation_bp"]))
        item["revenue"] = format_cents(int(row["revenue_cents"]))
        shown.append(item)
    return Result(
        data,
        table(
            shown,
            [
                ("venue_code", "Venue"),
                ("space_code", "Space"),
                ("available_performances", "Available"),
                ("booked_performances", "Booked"),
                ("utilisation", "Utilisation"),
                ("guests", "Guests"),
                ("revenue", "Revenue"),
            ],
        ),
    )


def _refunds(ctx: Context, _args: argparse.Namespace) -> Result:
    data = hospitality.refunds_report(ctx.conn)
    shown = []
    for row in data["by_tier"]:
        item = dict(row)
        item["tier"] = format_bp(int(row["refund_bp"]))
        item["due"] = format_cents(int(row["refund_due_cents"]))
        item["outstanding"] = format_cents(int(row["refund_outstanding_cents"]))
        item["retained"] = format_cents(int(row["retained_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("tier", "Tier"),
            ("cancellations", "Cancelled"),
            ("due", "Refund due"),
            ("outstanding", "Outstanding"),
            ("retained", "Retained"),
        ],
    )
    return Result(data, text, exit_code=1 if int(data["refund_outstanding_cents"]) > 0 else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = hospitality.digest(ctx.conn, on=args.on)
    counts = (
        ", ".join(
            f"{status} {values['bookings']}"
            for status, values in data["by_status"].items()
            if values["bookings"]
        )
        or "no bookings"
    )
    text = (
        f"Hospitality {data['on']}: {counts}. Recognised"
        f" {format_cents(int(data['recognised_cents']))}, pipeline"
        f" {format_cents(int(data['pipeline_value_cents']))}, overdue balances"
        f" {format_cents(int(data['overdue_balance_cents']))}"
        f" ({data['overdue_balance_count']}), refunds outstanding"
        f" {format_cents(int(data['refund_outstanding_cents']))},"
        f" {len(data['upcoming_30d'])} party(ies) in the next 30 days."
    )
    return Result(data, text, exit_code=1 if data["overdue_balance_count"] else 0)
