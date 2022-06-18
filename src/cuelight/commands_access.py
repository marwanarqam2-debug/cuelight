"""CLI commands for accessibility services."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import access
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table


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
