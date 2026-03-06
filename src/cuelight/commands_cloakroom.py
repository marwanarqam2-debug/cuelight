"""CLI commands for cloakroom deposits and lost property."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import cloakroom
from cuelight.cli_common import (
    Context,
    Result,
    add_command,
    add_group,
    money_report_handler,
)
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _point_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["occupancy"] = f"{row['items_stored']}/{row['capacity_items']}"
        item["safe"] = f"{row['safe_items_stored']}/{row['safe_capacity']}"
        item["fee"] = format_cents(int(row["fee_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Point"),
            ("name", "Name"),
            ("status", "Status"),
            ("occupancy", "Items"),
            ("safe", "Safe"),
            ("open_deposits", "Open"),
            ("fee", "Fee/item"),
        ],
    )


def _deposit_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["total"] = format_cents(int(row["total_due_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("ticket_code", "Ticket"),
            ("category", "Category"),
            ("item_count", "Items"),
            ("owner_name", "Owner"),
            ("deposited_at", "Deposited"),
            ("status", "Status"),
            ("total", "Total due"),
        ],
    )


def _found_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["cash"] = format_cents(int(row["cash_cents"])) if row["cash_cents"] else "-"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Item"),
            ("category", "Category"),
            ("venue_code", "Venue"),
            ("found_on", "Found"),
            ("retention_until", "Keep until"),
            ("cash", "Cash"),
            ("status", "Status"),
            ("description", "Description"),
        ],
    )


def _claim_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("item_code", "Item"),
            ("claimant_name", "Claimant"),
            ("status", "Status"),
            ("decided_by", "Decided by"),
            ("released_on", "Released"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``cloakroom`` command group."""
    group = add_group(subparsers, "cloakroom", "Cloakroom deposits and lost property")

    point = add_command(group, "point-add", "Open a cloakroom point", _point_add)
    point.add_argument("venue")
    point.add_argument("code")
    point.add_argument("name")
    point.add_argument("capacity", type=int)
    point.add_argument("--safe-capacity", type=int, default=0)
    point.add_argument("--fee", default="0")
    point.add_argument("--valuables-fee", default="0")
    point.add_argument("--surcharge", default="0")
    point.add_argument("--storage-per-day", default="0")
    point.add_argument("--storage-cap", default="0")

    points = add_command(group, "points", "List cloakroom points", _point_list)
    points.add_argument("venue")

    point_status = add_command(group, "point-status", "Open/close a point", _point_status)
    point_status.add_argument("venue")
    point_status.add_argument("code")
    point_status.add_argument("status", choices=cloakroom.POINT_STATUSES)

    deposit = add_command(group, "deposit", "Take items against a ticket", _deposit)
    deposit.add_argument("venue")
    deposit.add_argument("point")
    deposit.add_argument("ticket")
    deposit.add_argument("category", choices=cloakroom.DEPOSIT_CATEGORIES)
    deposit.add_argument("deposited_at")
    deposit.add_argument("--items", type=int, default=1)
    deposit.add_argument("--owner", default="")
    deposit.add_argument("--description", default="")
    deposit.add_argument("--performance-id", type=int)

    deposits = add_command(group, "deposits", "List deposits at a point", _deposit_list)
    deposits.add_argument("venue")
    deposits.add_argument("point")
    deposits.add_argument("--status", choices=cloakroom.DEPOSIT_STATUSES)

    collect = add_command(group, "collect", "Collect against a ticket", _collect)
    collect.add_argument("venue")
    collect.add_argument("point")
    collect.add_argument("ticket")
    collect.add_argument("collected_at")
    collect.add_argument("--id-check", default="")

    claim = add_command(group, "lost-ticket", "Open a lost-ticket claim", _lost_ticket)
    claim.add_argument("venue")
    claim.add_argument("point")
    claim.add_argument("ticket")
    claim.add_argument("claimant")
    claim.add_argument("description")

    decide = add_command(
        group, "lost-ticket-decide", "Manager decision on a lost ticket", _lost_ticket_decide
    )
    decide.add_argument("deposit_id", type=int)
    decide.add_argument("decision", choices=("approve", "reject"))
    decide.add_argument("manager")

    sweep = add_command(group, "sweep", "Sweep stale deposits to uncollected", _sweep)
    sweep.add_argument("as_of")
    sweep.add_argument("--older-than-hours", type=int, default=12)

    found = add_command(group, "found-add", "Register a found item", _found_add)
    found.add_argument("venue")
    found.add_argument("code")
    found.add_argument("category", choices=cloakroom.FOUND_CATEGORIES)
    found.add_argument("description")
    found.add_argument("found_on")
    found.add_argument("--finder", default="")
    found.add_argument("--stage", default="")
    found.add_argument("--performance-id", type=int)
    found.add_argument("--cash", default="0")
    found.add_argument("--cash-verified-by", default="")

    found_list = add_command(group, "found", "List found items", _found_list)
    found_list.add_argument("--status", choices=cloakroom.FOUND_STATUSES)
    found_list.add_argument("--category", choices=cloakroom.FOUND_CATEGORIES)
    found_list.add_argument("--venue")

    found_show = add_command(group, "found-show", "Show one found item", _found_show)
    found_show.add_argument("code")

    claim_add = add_command(group, "claim-add", "Claim a found item", _claim_add)
    claim_add.add_argument("item")
    claim_add.add_argument("claimant")
    claim_add.add_argument("proof")
    claim_add.add_argument("id_reference")

    claims = add_command(group, "claims", "List claims", _claim_list)
    claims.add_argument("--status", choices=cloakroom.CLAIM_STATUSES)

    claim_decide = add_command(group, "claim-decide", "Decide a claim", _claim_decide)
    claim_decide.add_argument("claim_id", type=int)
    claim_decide.add_argument("decision", choices=("approve", "reject"))
    claim_decide.add_argument("decided_by")
    claim_decide.add_argument("decided_on")

    claim_release = add_command(group, "claim-release", "Release a claimed item", _claim_release)
    claim_release.add_argument("claim_id", type=int)
    claim_release.add_argument("released_on")

    dispose = add_command(group, "dispose", "Dispose of a retained item", _dispose)
    dispose.add_argument("item")
    dispose.add_argument("method", choices=cloakroom.DISPOSAL_METHODS)
    dispose.add_argument("approver")
    dispose.add_argument("disposed_on")
    dispose.add_argument("--proceeds", default="0")

    occupancy = add_command(group, "occupancy", "Point occupancy report", _occupancy)
    occupancy.add_argument("venue")

    aging = add_command(group, "aging", "Uncollected aging report", _aging)
    aging.add_argument("as_of")

    inventory = add_command(group, "inventory", "Lost-property inventory", _inventory)
    inventory.add_argument("as_of")

    add_command(group, "money", "Fees and proceeds report", _money_report)


def _point_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.add_point(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        code=args.code,
        name=args.name,
        capacity_items=args.capacity,
        safe_capacity=args.safe_capacity,
        fee_cents=parse_cents(args.fee, "fee"),
        valuables_fee_cents=parse_cents(args.valuables_fee, "valuables fee"),
        lost_ticket_surcharge_cents=parse_cents(args.surcharge, "surcharge"),
        storage_fee_cents_per_day=parse_cents(args.storage_per_day, "storage per day"),
        storage_cap_cents=parse_cents(args.storage_cap, "storage cap"),
    )
    return Result(data, f"Cloakroom point {data['code']} opened at {data['venue_code']}.")


def _point_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cloakroom.list_points(ctx.conn, args.venue)
    return Result(rows, _point_table(rows))


def _point_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.set_point_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, args.status
    )
    return Result(data, f"Point {data['code']} is now {data['status']}.")


def _deposit(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.deposit(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.point,
        ticket_code=args.ticket,
        category=args.category,
        item_count=args.items,
        owner_name=args.owner,
        description=args.description,
        performance_id=args.performance_id,
        deposited_at=args.deposited_at,
    )
    return Result(
        data,
        f"Ticket {data['ticket_code']}: {data['item_count']} {data['category']}"
        f" item(s), fee {format_cents(int(data['fee_cents']))}.",
    )


def _deposit_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cloakroom.list_deposits(ctx.conn, args.venue, args.point, status=args.status)
    return Result(rows, _deposit_table(rows))


def _collect(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.collect(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.point,
        args.ticket,
        collected_at=args.collected_at,
        id_check_note=args.id_check,
    )
    return Result(
        data,
        f"Ticket {data['ticket_code']} collected;"
        f" total {format_cents(int(data['total_due_cents']))}"
        f" (storage {format_cents(int(data['storage_fee_cents']))}).",
    )


def _lost_ticket(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.lost_ticket_claim(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.point,
        args.ticket,
        claimant_name=args.claimant,
        description=args.description,
    )
    return Result(data, f"Lost-ticket claim opened on deposit {data['id']}.")


def _lost_ticket_decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.decide_lost_ticket(
        ctx.conn,
        ctx.require_actor(),
        args.deposit_id,
        approve=args.decision == "approve",
        manager=args.manager,
    )
    return Result(
        data,
        f"Deposit {data['id']} claim {args.decision}d;"
        f" surcharge {format_cents(int(data['surcharge_cents']))}.",
    )


def _sweep(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.sweep_uncollected(
        ctx.conn, ctx.require_actor(), as_of=args.as_of, older_than_hours=args.older_than_hours
    )
    return Result(
        data,
        f"Swept {data['swept']} deposit(s); {data['uncollected_deposits']}"
        f" uncollected holding {data['uncollected_items']} item(s).",
    )


def _found_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.record_found(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        code=args.code,
        category=args.category,
        description=args.description,
        found_on=args.found_on,
        finder_name=args.finder,
        stage_code=args.stage,
        performance_id=args.performance_id,
        cash_cents=parse_cents(args.cash, "cash"),
        cash_verified_by=args.cash_verified_by,
    )
    return Result(
        data,
        f"Item {data['code']} ({data['category']}) stored until {data['retention_until']}.",
    )


def _found_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cloakroom.list_found(
        ctx.conn, status=args.status, category=args.category, venue_code=args.venue
    )
    return Result(rows, _found_table(rows))


def _found_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.get_found(ctx.conn, args.code)
    return Result(data, _found_table([data]))


def _claim_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.add_claim(
        ctx.conn,
        ctx.require_actor(),
        args.item,
        claimant_name=args.claimant,
        proof_description=args.proof,
        id_reference=args.id_reference,
    )
    return Result(data, f"Claim {data['id']} recorded for item {data['item_code']}.")


def _claim_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cloakroom.list_claims(ctx.conn, status=args.status)
    return Result(rows, _claim_table(rows))


def _claim_decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.decide_claim(
        ctx.conn,
        ctx.require_actor(),
        args.claim_id,
        approve=args.decision == "approve",
        decided_by=args.decided_by,
        decided_on=args.decided_on,
    )
    return Result(data, f"Claim {data['id']} is now {data['status']}.")


def _claim_release(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.release_claim(
        ctx.conn, ctx.require_actor(), args.claim_id, released_on=args.released_on
    )
    cash = (
        f" Cash released {format_cents(int(data['cash_released_cents']))}."
        if data["cash_released_cents"]
        else ""
    )
    return Result(data, f"Item {data['item_code']} released to {data['claimant_name']}.{cash}")


def _dispose(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.dispose(
        ctx.conn,
        ctx.require_actor(),
        args.item,
        method=args.method,
        approver=args.approver,
        disposed_on=args.disposed_on,
        proceeds_cents=parse_cents(args.proceeds, "proceeds"),
    )
    return Result(
        data,
        f"Item {data['code']} {data['status']} via {data['disposal_method']}"
        f" (proceeds {format_cents(int(data['proceeds_cents']))}).",
    )


def _occupancy(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.occupancy_report(ctx.conn, args.venue)
    text = (
        f"{data['venue_code']}: {data['items_stored']}/{data['capacity_items']} items,"
        f" {data['open_deposits']} open deposit(s).\n" + _point_table(data["points"])
    )
    return Result(data, text)


def _aging(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.aging_report(ctx.conn, as_of=args.as_of)
    text = (
        f"{data['uncollected']} uncollected deposit(s), accrued storage"
        f" {format_cents(int(data['accrued_storage_cents']))}.\n" + _deposit_table(data["deposits"])
    )
    return Result(data, text, exit_code=1 if data["uncollected"] else 0)


def _inventory(ctx: Context, args: argparse.Namespace) -> Result:
    data = cloakroom.inventory_report(ctx.conn, as_of=args.as_of)
    text = (
        f"Stored by category: {data['stored_by_category'] or 'none'};"
        f" cash held {format_cents(int(data['cash_held_cents']))};"
        f" {data['overdue_count']} overdue for disposal.\n" + _found_table(data["overdue_disposal"])
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)


def _money_report_text(data: dict[str, Any]) -> str:
    return (
        f"Collected fees {format_cents(int(data['collected_fee_cents']))},"
        f" surcharges {format_cents(int(data['collected_surcharge_cents']))},"
        f" storage {format_cents(int(data['collected_storage_cents']))};"
        f" auction proceeds {format_cents(int(data['auction_proceeds_cents']))},"
        f" cash released {format_cents(int(data['cash_released_cents']))}."
    )


_money_report = money_report_handler(cloakroom.money_report, _money_report_text)
