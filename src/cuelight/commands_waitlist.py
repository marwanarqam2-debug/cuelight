"""CLI commands for the ticket returns pool and waitlist."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import waitlist
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _policy_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["fee"] = format_bp(int(row["return_fee_bp"]))
        shown.append(item)
    return table(
        shown,
        [
            ("production_code", "Production"),
            ("offer_window_minutes", "Offer window (min)"),
            ("fee", "Return fee"),
            ("is_default", "Default"),
        ],
    )


def _return_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["price"] = format_cents(int(row["price_cents"]))
        item["credit"] = format_cents(int(row["credit_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("performance_id", "Performance"),
            ("ticket_class_code", "Class"),
            ("seat_ref", "Seat"),
            ("price", "Price"),
            ("credit", "Credit"),
            ("status", "Status"),
            ("returned_at", "Returned"),
        ],
    )


def _entry_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["cap"] = (
            format_cents(int(row["max_price_cents"]))
            if row["max_price_cents"] is not None
            else "any"
        )
        item["ticket_class_code"] = row["ticket_class_code"] or "ANY"
        item["needs_accessible"] = bool(row["needs_accessible"])
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("performance_id", "Performance"),
            ("patron_name", "Patron"),
            ("tier", "Tier"),
            ("party_size", "Party"),
            ("ticket_class_code", "Class"),
            ("cap", "Max/ticket"),
            ("needs_accessible", "Accessible"),
            ("status", "Status"),
            ("joined_at", "Joined"),
        ],
    )


def _offer_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["total"] = format_cents(int(row["total_cents"]))
        item["seats"] = ",".join(row["seat_refs"])
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("entry_id", "Entry"),
            ("patron_name", "Patron"),
            ("tier", "Tier"),
            ("ticket_class_code", "Class"),
            ("seats", "Seats"),
            ("total", "Total"),
            ("status", "Status"),
            ("expires_at", "Expires"),
            ("order_id", "Order"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``waitlist`` command group."""
    group = add_group(subparsers, "waitlist", "Ticket returns pool and waitlist offers")

    policy_set = add_command(group, "policy-set", "Set offer window and return fee", _policy_set)
    policy_set.add_argument("production")
    policy_set.add_argument("--offer-window-minutes", type=int, default=120)
    policy_set.add_argument("--return-fee-percent", default="0")

    policy_show = add_command(group, "policy-show", "Show waitlist policy", _policy_show)
    policy_show.add_argument("production")

    join = add_command(group, "join", "Join a performance waitlist", _join)
    join.add_argument("performance_id", type=int)
    join.add_argument("patron_name")
    join.add_argument("--email", default="")
    join.add_argument("--ticket-class")
    join.add_argument("--party-size", type=int, default=2)
    join.add_argument("--max-price")
    join.add_argument("--needs-accessible", action="store_true")
    join.add_argument("--tier", choices=waitlist.TIERS, default="public")
    join.add_argument("--joined-at")
    join.add_argument("--notes", default="")

    entries = add_command(group, "entries", "List waitlist entries in queue order", _entries)
    entries.add_argument("--performance-id", type=int)
    entries.add_argument("--status", choices=waitlist.ENTRY_STATUSES)
    entries.add_argument("--tier", choices=waitlist.TIERS)

    cancel = add_command(group, "cancel", "Leave the waitlist", _cancel)
    cancel.add_argument("entry_id", type=int)

    ret = add_command(group, "return", "Return a sold ticket to the pool", _return)
    ret.add_argument("ticket_id", type=int)
    ret.add_argument("--now")
    ret.add_argument("--notes", default="")

    returns = add_command(group, "returns", "List pooled returns", _returns)
    returns.add_argument("--performance-id", type=int)
    returns.add_argument("--status", choices=waitlist.RETURN_STATUSES)

    withdraw = add_command(group, "withdraw", "Withdraw a pooled return", _withdraw)
    withdraw.add_argument("return_id", type=int)

    allocate = add_command(group, "allocate", "Offer pooled seats to the queue", _allocate)
    allocate.add_argument("performance_id", type=int)
    allocate.add_argument("--now")

    offers = add_command(group, "offers", "List waitlist offers", _offers)
    offers.add_argument("--performance-id", type=int)
    offers.add_argument("--status", choices=waitlist.OFFER_STATUSES)

    accept = add_command(group, "accept", "Accept an offer (sells the seats)", _accept)
    accept.add_argument("offer_id", type=int)
    accept.add_argument("--now")
    accept.add_argument("--fee", default="0")

    decline = add_command(group, "decline", "Decline an offer", _decline)
    decline.add_argument("offer_id", type=int)
    decline.add_argument("--now")

    expire = add_command(group, "expire", "Expire overdue offers and cascade", _expire)
    expire.add_argument("--performance-id", type=int)
    expire.add_argument("--now")

    report = add_command(group, "report", "Queue depth and conversion report", _report)
    report.add_argument("performance_id", type=int)
    report.add_argument("--now")
    report.add_argument("--expiring-within-minutes", type=int, default=60)


def _policy_set(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.set_policy(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        offer_window_minutes=args.offer_window_minutes,
        return_fee_bp=parse_percent_bp(args.return_fee_percent, "return-fee-percent"),
    )
    return Result(row, _policy_table([row]))


def _policy_show(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.get_policy(ctx.conn, args.production)
    return Result(row, _policy_table([row]))


def _join(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.join(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        patron_name=args.patron_name,
        patron_email=args.email,
        ticket_class_code=args.ticket_class,
        party_size=args.party_size,
        max_price_cents=parse_cents(args.max_price, "max-price") if args.max_price else None,
        needs_accessible=args.needs_accessible,
        tier=args.tier,
        joined_at=args.joined_at,
        notes=args.notes,
    )
    text = _entry_table([row])
    if row["offers_made"]:
        text += f"\n{row['offers_made']} offer(s) made from the pool."
    return Result(row, text)


def _entries(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waitlist.list_entries(
        ctx.conn, performance_id=args.performance_id, status=args.status, tier=args.tier
    )
    return Result(rows, _entry_table(rows))


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.cancel_entry(ctx.conn, ctx.require_actor(), args.entry_id)
    return Result(row, _entry_table([row]))


def _return(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.return_ticket(
        ctx.conn, ctx.require_actor(), args.ticket_id, now=args.now, notes=args.notes
    )
    text = _return_table([row])
    if row["offers_made"]:
        text += f"\n{row['offers_made']} offer(s) made from the pool."
    return Result(row, text)


def _returns(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waitlist.list_returns(ctx.conn, performance_id=args.performance_id, status=args.status)
    return Result(rows, _return_table(rows))


def _withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.withdraw_return(ctx.conn, ctx.require_actor(), args.return_id)
    return Result(row, _return_table([row]))


def _allocate(ctx: Context, args: argparse.Namespace) -> Result:
    made = waitlist.allocate(ctx.conn, ctx.require_actor(), args.performance_id, now=args.now)
    data = {"performance_id": args.performance_id, "offers_made": made}
    return Result(data, f"{made} offer(s) made for performance #{args.performance_id}.")


def _offers(ctx: Context, args: argparse.Namespace) -> Result:
    rows = waitlist.list_offers(ctx.conn, performance_id=args.performance_id, status=args.status)
    return Result(rows, _offer_table(rows))


def _accept(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.accept_offer(
        ctx.conn,
        ctx.require_actor(),
        args.offer_id,
        now=args.now,
        fee_cents=parse_cents(args.fee, "fee"),
    )
    text = _offer_table([row])
    text += (
        f"\nSold as order #{row['order']['id']} for"
        f" {format_cents(int(row['order']['total_cents']))}"
        f" (snapshot {format_cents(int(row['total_cents']))})."
    )
    return Result(row, text)


def _decline(ctx: Context, args: argparse.Namespace) -> Result:
    row = waitlist.decline_offer(ctx.conn, ctx.require_actor(), args.offer_id, now=args.now)
    text = _offer_table([row])
    if row["offers_made"]:
        text += f"\nSeats cascaded: {row['offers_made']} new offer(s) made."
    return Result(row, text)


def _expire(ctx: Context, args: argparse.Namespace) -> Result:
    result = waitlist.expire_offers(
        ctx.conn, ctx.require_actor(), performance_id=args.performance_id, now=args.now
    )
    return Result(
        result,
        f"{result['expired']} offer(s) expired; {result['offers_made']} new offer(s) made.",
    )


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = waitlist.depth_report(
        ctx.conn,
        args.performance_id,
        now=args.now,
        expiring_within_minutes=args.expiring_within_minutes,
    )
    pool = report["pool"]
    lines = [
        f"Performance #{report['performance_id']} ({report['production_code']},"
        f" {report['starts_at']}): {report['waiting_entries']} entr(ies) waiting"
        f" for {report['waiting_seats']} seat(s)",
        "  by tier: "
        + ", ".join(
            f"{tier} {bucket['entries']}/{bucket['seats']}"
            for tier, bucket in report["by_tier"].items()
        ),
        f"  pool: {pool['pooled']} pooled ({format_cents(int(report['pool_value_cents']))}),"
        f" {pool['offered']} offered, {pool['allocated']} allocated,"
        f" {pool['withdrawn']} withdrawn",
        f"  offers: {report['offers_made']} made, {report['offers_accepted']} accepted,"
        f" {report['offers_declined']} declined, {report['offers_expired']} expired"
        + (
            f" (conversion {format_bp(int(report['conversion_bp']))})"
            if report["conversion_bp"] is not None
            else ""
        ),
        f"  credits {format_cents(int(report['credits_cents']))},"
        f" fees kept {format_cents(int(report['fees_kept_cents']))}",
    ]
    if report["expiring_offers"]:
        lines.append("Expiring soon:")
        lines.append(_offer_table(report["expiring_offers"]))
    if report["overdue_offers"]:
        lines.append("Overdue (run waitlist expire):")
        lines.append(_offer_table(report["overdue_offers"]))
    if report["entries"]:
        lines.append(_entry_table(report["entries"]))
    return Result(report, "\n".join(lines))
