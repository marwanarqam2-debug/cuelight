"""CLI commands for touring legs, freight and company rosters."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import touring
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _money(row: dict[str, Any], *fields: str) -> dict[str, Any]:
    shown = dict(row)
    for field in fields:
        shown[field.removesuffix("_cents")] = format_cents(int(row[field]))
    return shown


def _leg_text(leg: dict[str, Any]) -> str:
    shown = _money(
        leg,
        "venue_fee_cents",
        "guarantee_cents",
        "freight_cents",
        "allowance_cents",
        "total_cost_cents",
        "net_cents",
    )
    lines = [
        key_values(
            shown,
            [
                ("code", "Leg"),
                ("production_code", "Production"),
                ("venue_code", "Venue"),
                ("venue_city", "City"),
                ("starts_on", "Starts"),
                ("ends_on", "Ends"),
                ("days", "Days"),
                ("status", "Status"),
                ("company_capacity", "Capacity"),
                ("confirmed_count", "Confirmed company"),
                ("venue_fee", "Venue fee"),
                ("freight", "Inbound freight"),
                ("allowance", "Allowances"),
                ("total_cost", "Total cost"),
                ("guarantee", "Guarantee"),
                ("net", "Net"),
            ],
        )
    ]
    if leg.get("roster"):
        rows = [_money(r, "daily_allowance_cents", "allowance_total_cents") for r in leg["roster"]]
        lines.append(
            table(
                rows,
                [
                    ("id", "ID"),
                    ("person_code", "Person"),
                    ("role", "Role"),
                    ("status", "Status"),
                    ("daily_allowance", "Daily"),
                    ("allowance_total", "Allowance"),
                    ("accommodation", "Accommodation"),
                ],
            )
        )
    if leg.get("freight"):
        lines.append(_freight_table(leg["freight"]))
    return "\n".join(lines)


def _freight_table(rows: list[dict[str, Any]]) -> str:
    shown = [_money(r, "cost_cents") for r in rows]
    for row in shown:
        row["weight_kg"] = f"{int(row['weight_grams']) / 1000:.1f}"
    return table(
        shown,
        [
            ("code", "Freight"),
            ("from_venue_code", "From"),
            ("to_venue_code", "To"),
            ("carrier", "Carrier"),
            ("ship_on", "Ship"),
            ("arrive_by", "Arrive by"),
            ("status", "Status"),
            ("pieces", "Pieces"),
            ("weight_kg", "Kg"),
            ("cost", "Cost"),
        ],
    )


def _shipment_text(shipment: dict[str, Any]) -> str:
    shown = _money(shipment, "cost_cents")
    shown["weight_kg"] = f"{int(shipment['weight_grams']) / 1000:.1f}"
    lines = [
        key_values(
            shown,
            [
                ("code", "Freight"),
                ("production_code", "Production"),
                ("from_venue_code", "From"),
                ("to_venue_code", "To"),
                ("from_leg_code", "From leg"),
                ("to_leg_code", "To leg"),
                ("carrier", "Carrier"),
                ("ship_on", "Ship on"),
                ("arrive_by", "Arrive by"),
                ("shipped_on", "Shipped"),
                ("delivered_on", "Delivered"),
                ("status", "Status"),
                ("pieces", "Pieces"),
                ("weight_kg", "Weight kg"),
                ("volume_litres", "Volume litres"),
                ("cost", "Cost"),
                ("late", "Late"),
            ],
        )
    ]
    if shipment.get("items"):
        lines.append(
            table(
                shipment["items"],
                [
                    ("id", "ID"),
                    ("description", "Item"),
                    ("category", "Category"),
                    ("quantity", "Qty"),
                    ("weight_grams", "Grams each"),
                    ("volume_litres", "Litres each"),
                    ("fragile", "Fragile"),
                ],
            )
        )
    return "\n".join(lines)


def register(subparsers: Any) -> None:
    """Register the ``tour`` command group."""
    group = add_group(subparsers, "tour", "Touring legs, freight and company")
    leg_add = add_command(group, "leg-add", "Plan a tour leg", _leg_add)
    leg_add.add_argument("code")
    leg_add.add_argument("production")
    leg_add.add_argument("venue")
    leg_add.add_argument("starts_on")
    leg_add.add_argument("ends_on")
    leg_add.add_argument("--capacity", type=int, default=0)
    leg_add.add_argument("--venue-fee", default="0")
    leg_add.add_argument("--guarantee", default="0")
    leg_add.add_argument("--notes", default="")
    leg_list = add_command(group, "leg-list", "List tour legs", _leg_list)
    leg_list.add_argument("--production")
    leg_list.add_argument("--venue")
    leg_list.add_argument("--status", choices=touring.LEG_STATUSES)
    leg_show = add_command(group, "leg-show", "Show one tour leg", _leg_show)
    leg_show.add_argument("code")
    leg_status = add_command(group, "leg-status", "Move a leg's status", _leg_status)
    leg_status.add_argument("code")
    leg_status.add_argument("status", choices=touring.LEG_STATUSES)
    leg_move = add_command(group, "leg-reschedule", "Move a planned leg", _leg_reschedule)
    leg_move.add_argument("code")
    leg_move.add_argument("starts_on")
    leg_move.add_argument("ends_on")
    leg_move.add_argument("--venue")

    freight_add = add_command(group, "freight-add", "Plan a freight shipment", _freight_add)
    freight_add.add_argument("code")
    freight_add.add_argument("production")
    freight_add.add_argument("from_venue")
    freight_add.add_argument("to_venue")
    freight_add.add_argument("ship_on")
    freight_add.add_argument("--arrive-by")
    freight_add.add_argument("--from-leg")
    freight_add.add_argument("--to-leg")
    freight_add.add_argument("--carrier", default="")
    freight_add.add_argument("--cost", default="0")
    freight_add.add_argument("--notes", default="")
    item_add = add_command(group, "freight-item-add", "Add a freight item", _freight_item_add)
    item_add.add_argument("shipment")
    item_add.add_argument("description")
    item_add.add_argument("--category", choices=touring.FREIGHT_CATEGORIES, default="set")
    item_add.add_argument("--quantity", type=int, default=1)
    item_add.add_argument("--weight-grams", type=int, default=0)
    item_add.add_argument("--volume-litres", type=int, default=0)
    item_add.add_argument("--fragile", action="store_true")
    freight_status = add_command(
        group, "freight-status", "Move a shipment's status", _freight_status
    )
    freight_status.add_argument("code")
    freight_status.add_argument("status", choices=touring.FREIGHT_STATUSES)
    freight_status.add_argument("--on")
    freight_status.add_argument("--carrier")
    freight_status.add_argument("--cost")
    freight_list = add_command(group, "freight-list", "List shipments", _freight_list)
    freight_list.add_argument("--production")
    freight_list.add_argument("--status", choices=touring.FREIGHT_STATUSES)
    freight_show = add_command(group, "freight-show", "Show one shipment", _freight_show)
    freight_show.add_argument("code")

    roster_add = add_command(group, "roster-add", "Put a person on a leg", _roster_add)
    roster_add.add_argument("leg")
    roster_add.add_argument("person")
    roster_add.add_argument("--role", choices=touring.ROSTER_ROLES, default="cast")
    roster_add.add_argument("--daily-allowance", default="0")
    roster_add.add_argument("--accommodation", default="")
    roster_add.add_argument("--note", default="")
    roster_status = add_command(group, "roster-status", "Move a roster entry", _roster_status)
    roster_status.add_argument("id", type=int)
    roster_status.add_argument("status", choices=touring.ROSTER_STATUSES)
    roster_list = add_command(group, "roster-list", "List a leg's company", _roster_list)
    roster_list.add_argument("leg")
    summary = add_command(group, "summary", "Tour summary for a production", _summary)
    summary.add_argument("production")


def _leg_add(ctx: Context, args: argparse.Namespace) -> Result:
    leg = touring.add_leg(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        venue_code=args.venue,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        company_capacity=args.capacity,
        venue_fee_cents=parse_cents(args.venue_fee, "venue_fee"),
        guarantee_cents=parse_cents(args.guarantee, "guarantee"),
        notes=args.notes,
    )
    return Result(leg, _leg_text(leg))


def _leg_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = touring.list_legs(
        ctx.conn, production_code=args.production, venue_code=args.venue, status=args.status
    )
    shown = [_money(r, "total_cost_cents", "net_cents") for r in rows]
    text = table(
        shown,
        [
            ("code", "Leg"),
            ("production_code", "Production"),
            ("venue_code", "Venue"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("status", "Status"),
            ("confirmed_count", "Company"),
            ("total_cost", "Cost"),
            ("net", "Net"),
        ],
    )
    return Result(rows, text)


def _leg_show(ctx: Context, args: argparse.Namespace) -> Result:
    leg = touring.get_leg(ctx.conn, args.code)
    return Result(leg, _leg_text(leg))


def _leg_status(ctx: Context, args: argparse.Namespace) -> Result:
    leg = touring.set_leg_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(leg, _leg_text(leg))


def _leg_reschedule(ctx: Context, args: argparse.Namespace) -> Result:
    leg = touring.reschedule_leg(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        venue_code=args.venue,
    )
    return Result(leg, _leg_text(leg))


def _freight_add(ctx: Context, args: argparse.Namespace) -> Result:
    shipment = touring.add_shipment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        from_venue_code=args.from_venue,
        to_venue_code=args.to_venue,
        ship_on=args.ship_on,
        arrive_by=args.arrive_by,
        from_leg_code=args.from_leg,
        to_leg_code=args.to_leg,
        carrier=args.carrier,
        cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(shipment, _shipment_text(shipment))


def _freight_item_add(ctx: Context, args: argparse.Namespace) -> Result:
    shipment = touring.add_freight_item(
        ctx.conn,
        ctx.require_actor(),
        shipment_code=args.shipment,
        description=args.description,
        category=args.category,
        quantity=args.quantity,
        weight_grams=args.weight_grams,
        volume_litres=args.volume_litres,
        fragile=args.fragile,
    )
    return Result(shipment, _shipment_text(shipment))


def _freight_status(ctx: Context, args: argparse.Namespace) -> Result:
    shipment = touring.set_shipment_status(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.status,
        on=args.on,
        carrier=args.carrier,
        cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    return Result(shipment, _shipment_text(shipment))


def _freight_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = touring.list_shipments(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _freight_table(rows))


def _freight_show(ctx: Context, args: argparse.Namespace) -> Result:
    shipment = touring.get_shipment(ctx.conn, args.code)
    return Result(shipment, _shipment_text(shipment))


def _roster_add(ctx: Context, args: argparse.Namespace) -> Result:
    member = touring.add_roster_member(
        ctx.conn,
        ctx.require_actor(),
        leg_code=args.leg,
        person_code=args.person,
        role=args.role,
        daily_allowance_cents=parse_cents(args.daily_allowance, "daily_allowance"),
        accommodation=args.accommodation,
        note=args.note,
    )
    shown = _money(member, "daily_allowance_cents", "allowance_total_cents")
    text = key_values(
        shown,
        [
            ("id", "ID"),
            ("leg_code", "Leg"),
            ("person_code", "Person"),
            ("role", "Role"),
            ("status", "Status"),
            ("daily_allowance", "Daily allowance"),
            ("allowance_total", "Allowance total"),
        ],
    )
    return Result(member, text)


def _roster_status(ctx: Context, args: argparse.Namespace) -> Result:
    member = touring.set_roster_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(member, f"{member['person_code']} on {member['leg_code']}: {member['status']}")


def _roster_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = touring.list_roster(ctx.conn, args.leg)
    shown = [_money(r, "daily_allowance_cents", "allowance_total_cents") for r in rows]
    text = table(
        shown,
        [
            ("id", "ID"),
            ("person_code", "Person"),
            ("role", "Role"),
            ("status", "Status"),
            ("daily_allowance", "Daily"),
            ("allowance_total", "Allowance"),
            ("accommodation", "Accommodation"),
        ],
    )
    return Result(rows, text)


def _summary(ctx: Context, args: argparse.Namespace) -> Result:
    summary = touring.tour_summary(ctx.conn, args.production)
    shown = _money(
        summary,
        "venue_fees_cents",
        "allowances_cents",
        "freight_cents",
        "guarantees_cents",
        "total_cost_cents",
        "net_cents",
    )
    shown["cities"] = ", ".join(summary["cities"]) or "-"
    shown["freight_weight_kg"] = f"{int(summary['freight_weight_grams']) / 1000:.1f}"
    lines = [
        key_values(
            shown,
            [
                ("production_code", "Production"),
                ("leg_count", "Legs"),
                ("cities", "Cities"),
                ("tour_days", "Tour days"),
                ("first_leg_on", "First leg"),
                ("last_leg_on", "Last leg"),
                ("company_peak", "Peak company"),
                ("freight_shipments", "Shipments"),
                ("freight_weight_kg", "Freight kg"),
                ("venue_fees", "Venue fees"),
                ("allowances", "Allowances"),
                ("freight", "Freight"),
                ("total_cost", "Total cost"),
                ("guarantees", "Guarantees"),
                ("net", "Net"),
            ],
        )
    ]
    if summary["legs"]:
        rows = [_money(leg, "total_cost_cents", "net_cents") for leg in summary["legs"]]
        lines.append(
            table(
                rows,
                [
                    ("code", "Leg"),
                    ("venue_code", "Venue"),
                    ("starts_on", "Starts"),
                    ("ends_on", "Ends"),
                    ("status", "Status"),
                    ("total_cost", "Cost"),
                    ("net", "Net"),
                ],
            )
        )
    return Result(summary, "\n".join(lines))
