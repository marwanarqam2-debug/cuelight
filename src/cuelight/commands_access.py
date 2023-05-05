"""CLI commands for accessibility services."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import access
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _provision_text(provision: dict[str, Any]) -> str:
    return key_values(
        provision,
        [
            ("id", "Provision"),
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("venue_code", "Venue"),
            ("curtain", "Curtain"),
            ("kind", "Kind"),
            ("starts_at", "Service starts"),
            ("provider_name", "Provider"),
            ("equipment_note", "Equipment"),
            ("capacity", "Capacity"),
            ("seats_taken", "Seats taken"),
            ("seats_remaining", "Seats remaining"),
            ("requested_count", "Requests pending"),
            ("waitlisted_count", "Waitlisted"),
            ("booking_deadline", "Booking deadline"),
            ("status", "Status"),
            ("notes", "Notes"),
        ],
    )


def _provision_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("performance_id", "Perf"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("kind", "Kind"),
            ("provider_name", "Provider"),
            ("capacity", "Cap"),
            ("seats_taken", "Taken"),
            ("seats_remaining", "Left"),
            ("waitlisted_count", "Wait"),
            ("status", "Status"),
        ],
    )


def _request_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("provision_id", "Provision"),
            ("provision_kind", "Kind"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("patron_name", "Patron"),
            ("party_size", "Party"),
            ("seats_requested", "Seats"),
            ("status", "Status"),
            ("decline_reason", "Decline reason"),
        ],
    )


def _pool_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("total_count", "Total"),
            ("allocated_total", "Allocated"),
            ("peak_allocated", "Peak"),
            ("notes", "Notes"),
        ],
    )


def _allocation_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("provision_id", "Provision"),
            ("provision_kind", "Service"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("venue_code", "Venue"),
            ("equipment_kind", "Equipment"),
            ("quantity", "Qty"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``access`` command group."""
    group = add_group(subparsers, "access", "Accessibility provisions and requests")
    add = add_command(group, "provision-add", "Plan an access provision", _provision_add)
    add.add_argument("performance_id", type=int)
    add.add_argument("kind", choices=access.PROVISION_KINDS)
    add.add_argument("capacity", type=int)
    add.add_argument("--provider", default="")
    add.add_argument("--equipment", default="")
    add.add_argument("--booking-deadline")
    add.add_argument("--start-offset-minutes", type=int)
    add.add_argument("--notes", default="")
    listing = add_command(group, "provision-list", "List provisions", _provision_list)
    listing.add_argument("--performance", type=int)
    listing.add_argument("--kind", choices=access.PROVISION_KINDS)
    listing.add_argument("--status", choices=access.PROVISION_STATUSES)
    show = add_command(group, "provision-show", "Show one provision", _provision_show)
    show.add_argument("id", type=int)
    status = add_command(group, "provision-status", "Confirm/deliver/cancel", _provision_status)
    status.add_argument("id", type=int)
    status.add_argument("status", choices=access.PROVISION_STATUSES)

    request_add = add_command(group, "request-add", "Record a patron request", _request_add)
    request_add.add_argument("provision_id", type=int)
    request_add.add_argument("patron_name")
    request_add.add_argument("--seats", type=int, default=1)
    request_add.add_argument("--party-size", type=int)
    request_add.add_argument("--email", default="")
    request_add.add_argument("--requested-at")
    request_add.add_argument("--notes", default="")
    request_list = add_command(group, "request-list", "List requests", _request_list)
    request_list.add_argument("--provision", type=int)
    request_list.add_argument("--status", choices=access.REQUEST_STATUSES)
    for name, help_text, handler in (
        ("request-approve", "Approve (or waitlist) a request", _request_approve),
        ("request-cancel", "Cancel a request, promoting the waitlist", _request_cancel),
        ("request-fulfil", "Mark an approved request fulfilled", _request_fulfil),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)
    decline = add_command(group, "request-decline", "Decline a request", _request_decline)
    decline.add_argument("id", type=int)
    decline.add_argument("--reason", required=True)

    pool_set = add_command(group, "pool-set", "Create/resize an equipment pool", _pool_set)
    pool_set.add_argument("venue")
    pool_set.add_argument("kind", choices=access.EQUIPMENT_KINDS)
    pool_set.add_argument("total_count", type=int)
    pool_set.add_argument("--notes", default="")
    pool_list = add_command(group, "pool-list", "List equipment pools", _pool_list)
    pool_list.add_argument("--venue")
    allocate = add_command(group, "allocate", "Allocate equipment to a provision", _allocate)
    allocate.add_argument("provision_id", type=int)
    allocate.add_argument("equipment_kind", choices=access.EQUIPMENT_KINDS)
    allocate.add_argument("quantity", type=int)
    release = add_command(group, "release", "Release an allocation", _release)
    release.add_argument("id", type=int)
    allocations = add_command(group, "allocations", "List allocations", _allocations)
    allocations.add_argument("--provision", type=int)
    allocations.add_argument("--status", choices=("allocated", "released"))

    coverage = add_command(group, "coverage", "Provision coverage per production", _coverage)
    coverage.add_argument("production")
    add_command(group, "unmet", "Waitlisted and declined demand", _unmet)
    upcoming = add_command(group, "upcoming", "Planned provisions awaiting confirmation", _upcoming)
    upcoming.add_argument("as_of")
    upcoming.add_argument("--within-days", type=int, default=14)

    provider_add = add_command(group, "provider-add", "Register an access provider", _provider_add)
    provider_add.add_argument("code")
    provider_add.add_argument("name")
    provider_add.add_argument("email")
    provider_add.add_argument("kinds", help="comma-separated provision kinds")
    provider_add.add_argument("--prep-minutes", type=int, default=60)
    provider_add.add_argument("--turnaround-minutes", type=int, default=30)
    provider_add.add_argument("--min-lead-days", type=int, default=7)
    provider_list = add_command(group, "provider-list", "List access providers", _provider_list)
    provider_list.add_argument("--status", choices=access.PROVIDER_STATUSES)
    provider_list.add_argument("--kind", choices=access.PROVISION_KINDS)
    provider_status = add_command(
        group, "provider-status", "Activate/deactivate a provider", _provider_status
    )
    provider_status.add_argument("code")
    provider_status.add_argument("status", choices=access.PROVIDER_STATUSES)

    book = add_command(group, "book", "Book a provider for a provision", _book)
    book.add_argument("provision_id", type=int)
    book.add_argument("provider")
    book.add_argument("fee")
    book.add_argument("--booked-at")
    bookings = add_command(group, "bookings", "List provider bookings", _bookings)
    bookings.add_argument("--provider")
    bookings.add_argument("--provision", type=int)
    bookings.add_argument("--status", choices=access.BOOKING_STATUSES)
    booking_status = add_command(
        group, "booking-status", "Confirm/deliver/cancel a booking", _booking_status
    )
    booking_status.add_argument("id", type=int)
    booking_status.add_argument("status", choices=access.BOOKING_STATUSES)
    booking_status.add_argument("--on", help="cancellation date")
    invoice = add_command(group, "booking-invoice", "Record a provider invoice", _booking_invoice)
    invoice.add_argument("id", type=int)
    invoice.add_argument("--on", required=True)
    invoice.add_argument("--reference", required=True)
    pay = add_command(group, "booking-pay", "Pay an invoiced booking", _booking_pay)
    pay.add_argument("id", type=int)
    pay.add_argument("amount")
    pay.add_argument("--paid-on", required=True)
    pay.add_argument("--reference", default="")

    target = add_command(group, "target-set", "Set a coverage target", _target_set)
    target.add_argument("production")
    target.add_argument("kind", choices=access.PROVISION_KINDS)
    target.add_argument("percent")
    gaps = add_command(group, "gaps", "Coverage against target", _gaps)
    gaps.add_argument("production")
    workload = add_command(group, "workload", "Provider workload and balances", _workload)
    workload.add_argument("--provider")
    costs = add_command(group, "costs", "Access costs per production", _costs)
    costs.add_argument("production")


def _provision_add(ctx: Context, args: argparse.Namespace) -> Result:
    provision = access.add_provision(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        kind=args.kind,
        capacity=args.capacity,
        provider_name=args.provider,
        equipment_note=args.equipment,
        booking_deadline=args.booking_deadline,
        start_offset_minutes=args.start_offset_minutes,
        notes=args.notes,
    )
    return Result(provision, _provision_text(provision))


def _provision_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.list_provisions(
        ctx.conn, performance_id=args.performance, kind=args.kind, status=args.status
    )
    return Result(rows, _provision_table(rows))


def _provision_show(ctx: Context, args: argparse.Namespace) -> Result:
    provision = access.get_provision(ctx.conn, args.id)
    requests = access.list_requests(ctx.conn, provision_id=args.id)
    text = _provision_text(provision)
    if requests:
        text += "\n\n" + _request_table(requests)
    return Result({**provision, "requests": requests}, text)


def _provision_status(ctx: Context, args: argparse.Namespace) -> Result:
    provision = access.set_provision_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(provision, _provision_text(provision))


def _request_add(ctx: Context, args: argparse.Namespace) -> Result:
    request = access.add_request(
        ctx.conn,
        ctx.require_actor(),
        provision_id=args.provision_id,
        patron_name=args.patron_name,
        seats_requested=args.seats,
        party_size=args.party_size,
        patron_email=args.email,
        requested_at=args.requested_at,
        notes=args.notes,
    )
    return Result(request, _request_table([request]))


def _request_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.list_requests(ctx.conn, provision_id=args.provision, status=args.status)
    return Result(rows, _request_table(rows))


def _request_approve(ctx: Context, args: argparse.Namespace) -> Result:
    request = access.approve_request(ctx.conn, ctx.require_actor(), args.id)
    return Result(request, _request_table([request]))


def _request_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    request = access.cancel_request(ctx.conn, ctx.require_actor(), args.id)
    text = _request_table([request])
    if request["promoted_request_ids"]:
        promoted = ", ".join(f"#{pid}" for pid in request["promoted_request_ids"])
        text += f"\nPromoted from the waitlist: {promoted}."
    return Result(request, text)


def _request_decline(ctx: Context, args: argparse.Namespace) -> Result:
    request = access.decline_request(ctx.conn, ctx.require_actor(), args.id, reason=args.reason)
    return Result(request, _request_table([request]))


def _request_fulfil(ctx: Context, args: argparse.Namespace) -> Result:
    request = access.fulfil_request(ctx.conn, ctx.require_actor(), args.id)
    return Result(request, _request_table([request]))


def _pool_set(ctx: Context, args: argparse.Namespace) -> Result:
    pool = access.set_pool(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        kind=args.kind,
        total_count=args.total_count,
        notes=args.notes,
    )
    return Result(pool, _pool_table([{**pool, "peak_allocated": pool["allocated_total"]}]))


def _pool_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.list_pools(ctx.conn, venue_code=args.venue)
    return Result(rows, _pool_table(rows))


def _allocate(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = access.allocate_equipment(
        ctx.conn,
        ctx.require_actor(),
        provision_id=args.provision_id,
        equipment_kind=args.equipment_kind,
        quantity=args.quantity,
    )
    return Result(allocation, _allocation_table([allocation]))


def _release(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = access.release_equipment(ctx.conn, ctx.require_actor(), args.id)
    return Result(allocation, _allocation_table([allocation]))


def _allocations(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.list_allocations(ctx.conn, provision_id=args.provision, status=args.status)
    return Result(rows, _allocation_table(rows))


def _coverage(ctx: Context, args: argparse.Namespace) -> Result:
    report = access.coverage(ctx.conn, args.production)
    lines = [
        f"Access coverage for {report['production_code']}:"
        f" {report['performances_total']} performance(s)."
    ]
    for kind in access.PROVISION_KINDS:
        lines.append(
            f"  {kind}: {report['counts_by_kind'][kind]}" f" ({report['percent_by_kind'][kind]}%)"
        )
    shown = [
        {**row, "kinds": ", ".join(row["provision_kinds"]) or "-"} for row in report["performances"]
    ]
    if shown:
        lines.append(
            table(
                shown,
                [
                    ("performance_id", "Perf"),
                    ("curtain", "Curtain"),
                    ("performance_kind", "Kind"),
                    ("kinds", "Access provisions"),
                ],
            )
        )
    return Result(report, "\n".join(lines))


def _unmet(ctx: Context, args: argparse.Namespace) -> Result:
    report = access.unmet_demand(ctx.conn)
    if not report["requests"]:
        return Result(report, "No unmet access demand.")
    lines = ["Unmet access demand:"]
    for kind, bucket in sorted(report["by_kind"].items()):
        lines.append(
            f"  {kind}: {bucket['waitlisted_requests']} waitlisted"
            f" ({bucket['waitlisted_seats']} seat(s)),"
            f" {bucket['declined_requests']} declined"
        )
    lines.append(_request_table(report["requests"]))
    return Result(report, "\n".join(lines))


def _upcoming(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.upcoming_unconfirmed(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    return Result(rows, _provision_table(rows))


def _provider_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "kinds": ", ".join(row["kinds"])} for row in rows]
    return table(
        shown,
        [
            ("code", "Provider"),
            ("name", "Name"),
            ("kinds", "Covers"),
            ("prep_minutes", "Prep"),
            ("turnaround_minutes", "Turnaround"),
            ("min_lead_days", "Lead days"),
            ("status", "Status"),
        ],
    )


def _booking_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["fee"] = format_cents(int(row["fee_cents"]))
        item["owed"] = format_cents(int(row["owed_cents"]))
        item["paid"] = format_cents(int(row["paid_cents"]))
        item["balance"] = format_cents(int(row["balance_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("provider_code", "Provider"),
            ("provision_kind", "Service"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("status", "Status"),
            ("fee", "Fee"),
            ("owed", "Owed"),
            ("paid", "Paid"),
            ("balance", "Balance"),
            ("invoice_reference", "Invoice"),
        ],
    )


def _provider_add(ctx: Context, args: argparse.Namespace) -> Result:
    kinds = tuple(part.strip() for part in args.kinds.split(",") if part.strip())
    provider = access.add_provider(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        email=args.email,
        kinds=kinds,
        prep_minutes=args.prep_minutes,
        turnaround_minutes=args.turnaround_minutes,
        min_lead_days=args.min_lead_days,
    )
    return Result(provider, _provider_table([provider]))


def _provider_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.list_providers(ctx.conn, status=args.status, kind=args.kind)
    return Result(rows, _provider_table(rows))


def _provider_status(ctx: Context, args: argparse.Namespace) -> Result:
    provider = access.set_provider_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(provider, f"Provider {provider['code']} is now {provider['status']}.")


def _book(ctx: Context, args: argparse.Namespace) -> Result:
    booking = access.book_provider(
        ctx.conn,
        ctx.require_actor(),
        provision_id=args.provision_id,
        provider_code=args.provider,
        fee_cents=parse_cents(args.fee, "fee"),
        booked_at=args.booked_at,
    )
    return Result(booking, _booking_table([booking]))


def _bookings(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.list_bookings(
        ctx.conn, provider_code=args.provider, provision_id=args.provision, status=args.status
    )
    return Result(rows, _booking_table(rows))


def _booking_status(ctx: Context, args: argparse.Namespace) -> Result:
    booking = access.set_booking_status(
        ctx.conn, ctx.require_actor(), args.id, args.status, on=args.on
    )
    text = f"Booking #{booking['id']} is now {booking['status']}."
    if booking["status"] == "cancelled":
        text += f" Forfeit {format_cents(int(booking['cancellation_fee_cents']))}."
    return Result(booking, text)


def _booking_invoice(ctx: Context, args: argparse.Namespace) -> Result:
    booking = access.invoice_booking(
        ctx.conn, ctx.require_actor(), args.id, invoiced_on=args.on, reference=args.reference
    )
    return Result(
        booking,
        f"Booking #{booking['id']} invoiced ({args.reference}):"
        f" {format_cents(int(booking['owed_cents']))} owed.",
    )


def _booking_pay(ctx: Context, args: argparse.Namespace) -> Result:
    booking = access.pay_booking(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(
        booking,
        f"Booking #{booking['id']}: paid {format_cents(int(booking['paid_cents']))} of"
        f" {format_cents(int(booking['owed_cents']))}.",
    )


def _target_set(ctx: Context, args: argparse.Namespace) -> Result:
    data = access.set_coverage_target(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.kind,
        parse_percent_bp(args.percent, "percent"),
    )
    return Result(
        data,
        f"Coverage target {data['production_code']} {data['kind']}:"
        f" {format_bp(int(data['target_bp']))} of performances.",
    )


def _gaps(ctx: Context, args: argparse.Namespace) -> Result:
    report = access.coverage_gaps(ctx.conn, args.production)
    shown = []
    for row in report["kinds"]:
        item = dict(row)
        item["target"] = format_bp(int(row["target_bp"])) if row["target_bp"] is not None else "-"
        item["actual"] = f"{row['percent']}%"
        shown.append(item)
    text = (
        f"Access coverage gaps for {report['production_code']}:"
        f" {report['performances_total']} performance(s).\n"
        + table(
            shown,
            [
                ("kind", "Kind"),
                ("performances_with", "With"),
                ("actual", "Actual"),
                ("target", "Target"),
                ("performances_needed", "Needed"),
                ("shortfall", "Shortfall"),
            ],
        )
    )
    return Result(report, text)


def _workload(ctx: Context, args: argparse.Namespace) -> Result:
    rows = access.provider_workload(ctx.conn, provider_code=args.provider)
    shown = []
    for row in rows:
        item = dict(row)
        item["kinds"] = ", ".join(row["kinds"])
        item["delivered"] = row["bookings_by_status"]["delivered"]
        item["confirmed"] = row["bookings_by_status"]["confirmed"]
        item["owed"] = format_cents(int(row["fees_owed_cents"]))
        item["paid"] = format_cents(int(row["paid_cents"]))
        item["outstanding"] = format_cents(int(row["outstanding_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("provider_code", "Provider"),
                ("kinds", "Covers"),
                ("confirmed", "Confirmed"),
                ("delivered", "Delivered"),
                ("owed", "Invoiced"),
                ("paid", "Paid"),
                ("outstanding", "Outstanding"),
            ],
        ),
    )


def _costs(ctx: Context, args: argparse.Namespace) -> Result:
    report = access.production_costs(ctx.conn, args.production)
    text = (
        f"Access costs {report['production_code']}:"
        f" committed {format_cents(int(report['committed_cents']))},"
        f" invoiced {format_cents(int(report['owed_cents']))},"
        f" paid {format_cents(int(report['paid_cents']))},"
        f" outstanding {format_cents(int(report['outstanding_cents']))}.\n"
        + _booking_table(report["bookings"])
    )
    return Result(report, text)
