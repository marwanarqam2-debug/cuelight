"""CLI commands for performances, ticket classes and orders."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import boxoffice
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents


def _performance_text(p: dict[str, Any]) -> str:
    return key_values(
        p,
        [
            ("id", "Performance"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("doors_at", "Doors"),
            ("starts_at", "Curtain"),
            ("ends_at", "Ends"),
            ("capacity", "Capacity"),
            ("status", "Status"),
            ("notes", "Notes"),
        ],
    )


def _order_text(order: dict[str, Any]) -> str:
    shown = dict(order)
    for field in ("subtotal", "discount", "fee", "total", "refunded"):
        shown[field] = format_cents(int(order[f"{field}_cents"]))
    lines = [
        key_values(
            shown,
            [
                ("id", "Order"),
                ("production_code", "Production"),
                ("performance_id", "Performance"),
                ("buyer_name", "Buyer"),
                ("buyer_email", "Email"),
                ("channel", "Channel"),
                ("group_name", "Group"),
                ("status", "Status"),
                ("subtotal", "Subtotal"),
                ("discount", "Discount"),
                ("fee", "Fee"),
                ("total", "Total"),
                ("refunded", "Refunded"),
            ],
        ),
        "",
        "Tickets:",
    ]
    tickets = []
    for ticket in order["tickets"]:
        shown_ticket = dict(ticket)
        shown_ticket["seat"] = f"{ticket['section_code']}:{ticket['seat_label']}"
        shown_ticket["paid"] = format_cents(
            int(ticket["price_cents"]) - int(ticket["discount_cents"])
        )
        tickets.append(shown_ticket)
    lines.append(
        table(
            tickets,
            [
                ("id", "ID"),
                ("seat", "Seat"),
                ("ticket_class_code", "Class"),
                ("paid", "Paid"),
                ("status", "Status"),
                ("hold_expires_at", "Hold until"),
            ],
        )
    )
    if "refund_cents" in order:
        lines.append(
            f"Refunded now: {format_cents(int(order['refund_cents']))}"
            f" at {format_bp(int(order['refund_bp']))}"
        )
    if "balance_cents" in order:
        balance = int(order["balance_cents"])
        if balance > 0:
            lines.append(f"Balance due from buyer: {format_cents(balance)}")
        elif balance < 0:
            lines.append(f"Refund due to buyer: {format_cents(-balance)}")
        else:
            lines.append("No balance due.")
    return "\n".join(lines)


def _seat_refs(value: str) -> tuple[str, ...]:
    refs = tuple(part.strip() for part in value.split(",") if part.strip())
    if not refs:
        raise ValidationError("give seats as SECTION:LABEL,SECTION:LABEL", code="no_seats")
    return refs


def register(subparsers: Any) -> None:
    """Register ``performance``, ``ticketclass``, ``order``, ``boxoffice``."""
    performance = add_group(subparsers, "performance", "Performances")
    add = add_command(performance, "add", "Schedule a performance", _performance_add)
    add.add_argument("production")
    add.add_argument("venue")
    add.add_argument("stage")
    add.add_argument("starts_at", help="curtain, e.g. 2022-10-01T19:30")
    add.add_argument("--kind", default="regular", choices=boxoffice.PERFORMANCE_KINDS)
    add.add_argument("--doors-minutes", type=int, default=45)
    add.add_argument("--notes", default="")
    listing = add_command(performance, "list", "List performances", _performance_list)
    listing.add_argument("--production")
    listing.add_argument("--status", choices=boxoffice.PERFORMANCE_STATUSES)
    listing.add_argument("--from", dest="from_at")
    listing.add_argument("--to", dest="to_at")
    show = add_command(performance, "show", "Show one performance", _performance_show)
    show.add_argument("id", type=int)
    status = add_command(performance, "status", "Move a performance", _performance_status)
    status.add_argument("id", type=int)
    status.add_argument("status", choices=boxoffice.PERFORMANCE_STATUSES)
    status.add_argument("--now")
    move = add_command(performance, "reschedule", "Move the curtain", _performance_reschedule)
    move.add_argument("id", type=int)
    move.add_argument("starts_at")
    house = add_command(performance, "house", "House report", _house)
    house.add_argument("id", type=int)
    house.add_argument("--now")

    ticketclass = add_group(subparsers, "ticketclass", "Ticket classes")
    add = add_command(ticketclass, "add", "Price a ticket class", _class_add)
    add.add_argument("production")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("price")
    add.add_argument("--venue")
    add.add_argument("--stage")
    add.add_argument("--section")
    add.add_argument("--max-per-order", type=int, default=0)
    listing = add_command(ticketclass, "list", "List ticket classes", _class_list)
    listing.add_argument("production")
    status = add_command(ticketclass, "status", "Retire/reactivate", _class_status)
    status.add_argument("production")
    status.add_argument("code")
    status.add_argument("status", choices=("active", "retired"))
    price = add_command(ticketclass, "price", "Reprice a class", _class_price)
    price.add_argument("production")
    price.add_argument("code")
    price.add_argument("price")

    order = add_group(subparsers, "order", "Box-office orders")
    for name, help_text, handler in (
        ("sell", "Sell seats", _order_sell),
        ("hold", "Hold seats", _order_hold),
    ):
        command = add_command(order, name, help_text, handler)
        command.add_argument("performance", type=int)
        command.add_argument("ticket_class")
        command.add_argument("seats", help="SECTION:LABEL,SECTION:LABEL")
        command.add_argument("--buyer", required=True)
        command.add_argument("--email", default="")
        command.add_argument("--channel", default="box_office", choices=boxoffice.ORDER_CHANNELS)
        command.add_argument("--group", default="")
        command.add_argument("--fee", default="0")
        command.add_argument("--accessible-confirmed", action="store_true")
        command.add_argument("--restricted-ack", action="store_true")
        command.add_argument("--now")
        if name == "hold":
            command.add_argument("--minutes", type=int, default=60)
    show = add_command(order, "show", "Show one order", _order_show)
    show.add_argument("id", type=int)
    listing = add_command(order, "list", "List orders", _order_list)
    listing.add_argument("--performance", type=int)
    listing.add_argument("--status")
    confirm = add_command(order, "confirm", "Confirm a hold as a sale", _order_confirm)
    confirm.add_argument("id", type=int)
    confirm.add_argument("--now")
    release = add_command(order, "release", "Release a hold", _order_release)
    release.add_argument("id", type=int)
    refund = add_command(order, "refund", "Refund sold tickets", _order_refund)
    refund.add_argument("id", type=int)
    refund.add_argument("--tickets", help="comma-separated ticket ids (default: all)")
    refund.add_argument("--override-percent")
    refund.add_argument("--now")
    exchange = add_command(order, "exchange", "Exchange to another performance", _order_exchange)
    exchange.add_argument("id", type=int)
    exchange.add_argument("to_performance", type=int)
    exchange.add_argument("--seats")
    exchange.add_argument("--now")

    office = add_group(subparsers, "boxoffice", "Box-office tools")
    expire = add_command(office, "expire-holds", "Sweep expired holds", _expire)
    expire.add_argument("--performance", type=int)
    expire.add_argument("--now")
    best = add_command(office, "best", "Best contiguous seats", _best)
    best.add_argument("performance", type=int)
    best.add_argument("count", type=int)
    best.add_argument("--section")
    best.add_argument("--now")
    summary = add_command(office, "summary", "Sales summary for a production", _summary)
    summary.add_argument("production")


def _performance_add(ctx: Context, args: argparse.Namespace) -> Result:
    performance = boxoffice.add_performance(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        venue_code=args.venue,
        stage_code=args.stage,
        starts_at=args.starts_at,
        kind=args.kind,
        doors_minutes_before=args.doors_minutes,
        notes=args.notes,
    )
    return Result(performance, _performance_text(performance))


def _performance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = boxoffice.list_performances(
        ctx.conn,
        production_code=args.production,
        status=args.status,
        from_at=args.from_at,
        to_at=args.to_at,
    )
    text = table(
        rows,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("stage_code", "Stage"),
            ("starts_at", "Curtain"),
            ("capacity", "Capacity"),
            ("sold", "Sold"),
            ("held", "Held"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _performance_show(ctx: Context, args: argparse.Namespace) -> Result:
    performance = boxoffice.get_performance(ctx.conn, args.id)
    return Result(performance, _performance_text(performance))


def _performance_status(ctx: Context, args: argparse.Namespace) -> Result:
    performance = boxoffice.set_performance_status(
        ctx.conn, ctx.require_actor(), args.id, args.status, now=args.now
    )
    text = _performance_text(performance)
    if performance.get("refunded_cents"):
        text += f"\nRefunded on cancellation: {format_cents(int(performance['refunded_cents']))}"
    return Result(performance, text)


def _performance_reschedule(ctx: Context, args: argparse.Namespace) -> Result:
    performance = boxoffice.reschedule_performance(
        ctx.conn, ctx.require_actor(), args.id, starts_at=args.starts_at
    )
    return Result(performance, _performance_text(performance))


def _house(ctx: Context, args: argparse.Namespace) -> Result:
    report = boxoffice.house_report(ctx.conn, args.id, now=args.now)
    shown = dict(report)
    shown["gross"] = format_cents(int(report["gross_cents"]))
    shown["refunded"] = format_cents(int(report["refunded_cents"]))
    bp = report["occupancy_bp"]
    shown["occupancy"] = format_bp(int(bp)) if bp is not None else "-"
    text = key_values(
        shown,
        [
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("starts_at", "Curtain"),
            ("status", "Status"),
            ("capacity", "Capacity"),
            ("sold", "Sold"),
            ("held", "Held"),
            ("available", "Available"),
            ("gross", "Gross"),
            ("refunded", "Refunded"),
            ("occupancy", "Occupancy"),
        ],
    )
    sections = [
        {"section": code, **values} for code, values in sorted(report["by_section"].items())
    ]
    for entry in sections:
        entry["gross"] = format_cents(int(entry["gross_cents"]))
    if sections:
        text += "\n\n" + table(
            sections,
            [("section", "Section"), ("sold", "Sold"), ("held", "Held"), ("gross", "Gross")],
        )
    return Result(report, text)


def _class_add(ctx: Context, args: argparse.Namespace) -> Result:
    ticket_class = boxoffice.add_ticket_class(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        code=args.code,
        name=args.name,
        price_cents=parse_cents(args.price, "price"),
        venue_code=args.venue,
        stage_code=args.stage,
        section_code=args.section,
        max_per_order=args.max_per_order,
    )
    shown = dict(ticket_class)
    shown["price"] = format_cents(int(ticket_class["price_cents"]))
    text = key_values(
        shown,
        [
            ("production_code", "Production"),
            ("code", "Code"),
            ("name", "Name"),
            ("price", "Price"),
            ("section_code", "Section"),
            ("max_per_order", "Max/order"),
            ("status", "Status"),
        ],
    )
    return Result(ticket_class, text)


def _class_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = boxoffice.list_ticket_classes(ctx.conn, args.production)
    for row in rows:
        row["price"] = format_cents(int(row["price_cents"]))
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("price", "Price"),
            ("section_code", "Section"),
            ("max_per_order", "Max/order"),
            ("sold", "Sold"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _class_status(ctx: Context, args: argparse.Namespace) -> Result:
    ticket_class = boxoffice.set_ticket_class_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.status
    )
    return Result(
        ticket_class,
        f"Ticket class {ticket_class['code']} is now {ticket_class['status']}.",
    )


def _class_price(ctx: Context, args: argparse.Namespace) -> Result:
    ticket_class = boxoffice.set_ticket_class_price(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        parse_cents(args.price, "price"),
    )
    return Result(
        ticket_class,
        f"Ticket class {ticket_class['code']} now"
        f" {format_cents(int(ticket_class['price_cents']))}.",
    )


def _order_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "performance_id": args.performance,
        "ticket_class_code": args.ticket_class,
        "seat_refs": _seat_refs(args.seats),
        "buyer_name": args.buyer,
        "buyer_email": args.email,
        "channel": args.channel,
        "group_name": args.group,
        "fee_cents": parse_cents(args.fee, "fee"),
        "accessible_confirmed": args.accessible_confirmed,
        "restricted_ack": args.restricted_ack,
        "now": args.now,
    }


def _order_sell(ctx: Context, args: argparse.Namespace) -> Result:
    order = boxoffice.sell(ctx.conn, ctx.require_actor(), **_order_kwargs(args))
    return Result(order, _order_text(order))


def _order_hold(ctx: Context, args: argparse.Namespace) -> Result:
    order = boxoffice.hold(
        ctx.conn, ctx.require_actor(), hold_minutes=args.minutes, **_order_kwargs(args)
    )
    return Result(order, _order_text(order))


def _order_show(ctx: Context, args: argparse.Namespace) -> Result:
    order = boxoffice.get_order(ctx.conn, args.id)
    return Result(order, _order_text(order))


def _order_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = boxoffice.list_orders(ctx.conn, performance_id=args.performance, status=args.status)
    for row in rows:
        row["total"] = format_cents(int(row["total_cents"]))
    text = table(
        rows,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("performance_id", "Perf"),
            ("buyer_name", "Buyer"),
            ("channel", "Channel"),
            ("tickets", "Tickets"),
            ("total", "Total"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _order_confirm(ctx: Context, args: argparse.Namespace) -> Result:
    order = boxoffice.confirm_hold(ctx.conn, ctx.require_actor(), args.id, now=args.now)
    return Result(order, _order_text(order))


def _order_release(ctx: Context, args: argparse.Namespace) -> Result:
    order = boxoffice.release_hold(ctx.conn, ctx.require_actor(), args.id)
    return Result(order, _order_text(order))


def _order_refund(ctx: Context, args: argparse.Namespace) -> Result:
    ticket_ids: tuple[int, ...] = ()
    if args.tickets:
        try:
            ticket_ids = tuple(int(part) for part in args.tickets.split(",") if part.strip())
        except ValueError:
            raise ValidationError(
                "--tickets must be comma-separated ticket ids", code="bad_ticket_ids"
            ) from None
    override_bp = None
    if args.override_percent:
        from cuelight.validation import parse_percent_bp

        override_bp = parse_percent_bp(args.override_percent, "override_percent")
    order = boxoffice.refund(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        ticket_ids=ticket_ids,
        override_bp=override_bp,
        now=args.now,
    )
    return Result(order, _order_text(order))


def _order_exchange(ctx: Context, args: argparse.Namespace) -> Result:
    order = boxoffice.exchange(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        to_performance_id=args.to_performance,
        seat_refs=_seat_refs(args.seats) if args.seats else (),
        now=args.now,
    )
    return Result(order, _order_text(order))


def _expire(ctx: Context, args: argparse.Namespace) -> Result:
    result = boxoffice.release_expired_holds(
        ctx.conn, ctx.require_actor(), now=args.now, performance_id=args.performance
    )
    return Result(result, f"Released {result['released']} expired hold(s).")


def _best(ctx: Context, args: argparse.Namespace) -> Result:
    seats = boxoffice.best_available(
        ctx.conn, args.performance, args.count, section_code=args.section, now=args.now
    )
    refs = ",".join(str(seat["ref"]) for seat in seats)
    return Result({"seats": seats, "refs": refs}, f"Best {args.count}: {refs}")


def _summary(ctx: Context, args: argparse.Namespace) -> Result:
    summary = boxoffice.sales_summary(ctx.conn, args.production)
    shown = dict(summary)
    shown["gross"] = format_cents(int(summary["gross_cents"]))
    shown["refunded"] = format_cents(int(summary["refunded_cents"]))
    bp = summary["occupancy_bp"]
    shown["occupancy"] = format_bp(int(bp)) if bp is not None else "-"
    text = key_values(
        shown,
        [
            ("production_code", "Production"),
            ("performances", "Performances"),
            ("capacity", "Capacity"),
            ("sold", "Sold"),
            ("held", "Held"),
            ("gross", "Gross"),
            ("refunded", "Refunded"),
            ("occupancy", "Occupancy"),
        ],
    )
    return Result(summary, text)
