"""CLI commands for dressing rooms, allocations, turnovers and keys."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import dressing
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _room_text(room: dict[str, Any]) -> str:
    return key_values(
        room,
        [
            ("code", "Room"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("stations", "Stations"),
            ("floor_label", "Floor"),
            ("accessible", "Accessible"),
            ("has_shower", "Shower"),
            ("status", "Status"),
            ("live_allocations", "Live allocations"),
            ("open_turnovers", "Open turnovers"),
            ("keys_out", "Keys out"),
        ],
    )


def _allocation_text(allocation: dict[str, Any]) -> str:
    shown = dict(allocation)
    shown["exclusive_text"] = "exclusive" if allocation["exclusive"] else "shared"
    return key_values(
        shown,
        [
            ("id", "Allocation"),
            ("room_code", "Room"),
            ("venue_code", "Venue"),
            ("room_kind", "Room kind"),
            ("production_code", "Production"),
            ("starts_on", "From"),
            ("ends_on", "To"),
            ("exclusive_text", "Sharing"),
            ("status", "Status"),
            ("occupants", "Occupants"),
            ("stations", "Stations"),
            ("stations_free", "Stations free"),
        ],
    )


def _occupant_text(occupant: dict[str, Any]) -> str:
    return key_values(
        occupant,
        [
            ("id", "Occupant"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("billing", "Billing"),
            ("room_code", "Room"),
            ("production_code", "Production"),
            ("station_label", "Station"),
            ("starts_on", "From"),
            ("ends_on", "To"),
        ],
    )


def _turnover_text(turnover: dict[str, Any]) -> str:
    return key_values(
        turnover,
        [
            ("id", "Turnover"),
            ("room_code", "Room"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("scheduled_on", "Scheduled"),
            ("status", "Status"),
            ("completed_on", "Completed"),
            ("completed_by", "Completed by"),
            ("production_code", "After production"),
            ("notes", "Notes"),
        ],
    )


def _key_text(key: dict[str, Any]) -> str:
    shown = dict(key)
    shown["deposit"] = format_cents(int(key["deposit_cents"]))
    shown["forfeited"] = format_cents(int(key["forfeited_cents"]))
    return key_values(
        shown,
        [
            ("id", "Key"),
            ("room_code", "Room"),
            ("venue_code", "Venue"),
            ("person_code", "Holder"),
            ("person_name", "Name"),
            ("issued_on", "Issued"),
            ("due_on", "Due"),
            ("returned_on", "Returned/lost"),
            ("status", "Status"),
            ("deposit", "Deposit"),
            ("forfeited", "Forfeited"),
        ],
    )


def _room_add(ctx: Context, args: argparse.Namespace) -> Result:
    room = dressing.add_room(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        name=args.name,
        kind=args.kind,
        stations=args.stations,
        floor_label=args.floor,
        accessible=args.accessible,
        has_shower=args.shower,
    )
    return Result(room, _room_text(room))


def _room_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = dressing.list_rooms(ctx.conn, venue_code=args.venue, kind=args.kind, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("venue_code", "Venue"),
                ("code", "Room"),
                ("name", "Name"),
                ("kind", "Kind"),
                ("stations", "Stations"),
                ("status", "Status"),
                ("live_allocations", "Allocations"),
                ("keys_out", "Keys out"),
            ],
        ),
    )


def _room_status(ctx: Context, args: argparse.Namespace) -> Result:
    room = dressing.set_room_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, status=args.status
    )
    return Result(room, _room_text(room))


def _allocate(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = dressing.allocate_room(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        room_code=args.room,
        production_code=args.production,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        exclusive=args.exclusive,
        notes=args.notes,
    )
    return Result(allocation, _allocation_text(allocation))


def _allocation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = dressing.list_allocations(
        ctx.conn,
        production_code=args.production,
        venue_code=args.venue,
        room_code=args.room,
        status=args.status,
        on=args.on,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Alloc"),
                ("venue_code", "Venue"),
                ("room_code", "Room"),
                ("production_code", "Production"),
                ("starts_on", "From"),
                ("ends_on", "To"),
                ("status", "Status"),
                ("occupants", "Occupants"),
                ("stations_free", "Free"),
            ],
        ),
    )


def _allocation_show(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = dressing.get_allocation(ctx.conn, args.allocation)
    occupants = dressing.list_occupants(ctx.conn, allocation_id=args.allocation)
    text = _allocation_text(allocation)
    if occupants:
        text += "\n\n" + table(
            occupants,
            [
                ("person_code", "Person"),
                ("person_name", "Name"),
                ("billing", "Billing"),
                ("station_label", "Station"),
            ],
        )
    return Result({**allocation, "occupant_list": occupants}, text)


def _allocation_confirm(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = dressing.confirm_allocation(ctx.conn, ctx.require_actor(), args.allocation)
    return Result(allocation, _allocation_text(allocation))


def _allocation_release(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = dressing.release_allocation(
        ctx.conn, ctx.require_actor(), args.allocation, schedule_turnover=args.turnover
    )
    text = _allocation_text(allocation)
    if allocation.get("turnover_id"):
        text += f"\nTurnover #{allocation['turnover_id']} scheduled."
    return Result(allocation, text)


def _allocation_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = dressing.cancel_allocation(ctx.conn, ctx.require_actor(), args.allocation)
    return Result(allocation, _allocation_text(allocation))


def _occupant_add(ctx: Context, args: argparse.Namespace) -> Result:
    occupant = dressing.add_occupant(
        ctx.conn,
        ctx.require_actor(),
        args.allocation,
        person_code=args.person,
        billing=args.billing,
        station_label=args.station,
        notes=args.notes,
    )
    return Result(occupant, _occupant_text(occupant))


def _occupant_remove(ctx: Context, args: argparse.Namespace) -> Result:
    occupant = dressing.remove_occupant(ctx.conn, ctx.require_actor(), args.occupant)
    return Result(occupant, f"Removed {occupant['person_code']} from {occupant['room_code']}.")


def _turnover_schedule(ctx: Context, args: argparse.Namespace) -> Result:
    turnover = dressing.schedule_turnover(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        room_code=args.room,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        notes=args.notes,
    )
    return Result(turnover, _turnover_text(turnover))


def _turnover_complete(outcome: str) -> Any:
    def handler(ctx: Context, args: argparse.Namespace) -> Result:
        turnover = dressing.complete_turnover(
            ctx.conn,
            ctx.require_actor(),
            args.turnover,
            outcome=outcome,
            completed_on=args.completed_on,
            notes=args.notes,
        )
        return Result(turnover, _turnover_text(turnover))

    return handler


def _turnover_queue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = dressing.turnover_queue(ctx.conn, venue_code=args.venue)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Turnover"),
                ("venue_code", "Venue"),
                ("room_code", "Room"),
                ("kind", "Kind"),
                ("scheduled_on", "Scheduled"),
                ("status", "Status"),
            ],
        ),
    )


def _key_issue(ctx: Context, args: argparse.Namespace) -> Result:
    key = dressing.issue_key(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        room_code=args.room,
        person_code=args.person,
        issued_on=args.issued_on,
        due_on=args.due_on,
        deposit_cents=parse_cents(args.deposit, "deposit"),
    )
    return Result(key, _key_text(key))


def _key_return(ctx: Context, args: argparse.Namespace) -> Result:
    key = dressing.return_key(ctx.conn, ctx.require_actor(), args.key, returned_on=args.on)
    return Result(key, _key_text(key))


def _key_lose(ctx: Context, args: argparse.Namespace) -> Result:
    key = dressing.lose_key(ctx.conn, ctx.require_actor(), args.key, lost_on=args.on)
    return Result(key, _key_text(key))


def _keys_overdue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = dressing.overdue_keys(ctx.conn, as_of=args.as_of)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Key"),
                ("venue_code", "Venue"),
                ("room_code", "Room"),
                ("person_code", "Holder"),
                ("due_on", "Due"),
                ("days_overdue", "Days overdue"),
            ],
        ),
    )


def _board(ctx: Context, args: argparse.Namespace) -> Result:
    rows = dressing.board(ctx.conn, on=args.on, venue_code=args.venue)
    lines = [f"Dressing board for {args.on}:"]
    for room in rows:
        who = ", ".join(f"{o['person_code']} ({o['billing']})" for o in room["occupants"])
        productions = ", ".join(room["productions"]) or "-"
        lines.append(
            f"{room['venue_code']}/{room['room_code']} [{room['kind']}] {productions}:"
            f" {room['occupant_count']}/{room['stations']} stations" + (f" -- {who}" if who else "")
        )
    return Result(rows, "\n".join(lines))


def _plan(ctx: Context, args: argparse.Namespace) -> Result:
    plan = dressing.production_plan(ctx.conn, args.production)
    lines = [
        f"Dressing plan for {plan['production_code']} ({plan['title']}):"
        f" {plan['rooms']} room(s), {plan['occupants']} occupant(s),"
        f" {plan['keys_out']} key(s) out"
        f" ({format_cents(int(plan['deposits_held_cents']))} deposits held)"
    ]
    for allocation in plan["allocations"]:
        who = ", ".join(o["person_code"] for o in allocation["occupant_list"]) or "-"
        lines.append(
            f"  {allocation['venue_code']}/{allocation['room_code']}"
            f" {allocation['starts_on']}..{allocation['ends_on']}"
            f" [{allocation['status']}]: {who}"
        )
    if plan["unassigned"]:
        names = ", ".join(str(p["code"]) for p in plan["unassigned"] if p)
        lines.append(f"Nowhere to dress: {names}")
    return Result(plan, "\n".join(lines))


def _venue_report(ctx: Context, args: argparse.Namespace) -> Result:
    report = dressing.venue_report(ctx.conn, args.venue, since=args.since, until=args.until)
    lines = [
        f"Dressing rooms at {report['venue_code']}"
        f" {report['since']}..{report['until']} ({report['period_days']} days):"
    ]
    for room in report["rooms"]:
        lines.append(
            f"  {room['room_code']} [{room['kind']}/{room['status']}]:"
            f" {room['allocated_days']} allocated day(s),"
            f" {room['utilisation_pct']}% utilised,"
            f" {room['keys_out']} key(s) out,"
            f" {room['open_turnovers']} open turnover(s)"
        )
    lines.append(
        f"Lost keys: {report['lost_keys']}"
        f" ({format_cents(int(report['forfeited_cents']))} forfeited)"
    )
    return Result(report, "\n".join(lines))


def register(subparsers: Any) -> None:
    """Register the ``dressing`` command group."""
    group = add_group(subparsers, "dressing", "Dressing rooms, allocations and keys")

    room_add = add_command(group, "room-add", "Register a dressing room", _room_add)
    room_add.add_argument("venue")
    room_add.add_argument("code")
    room_add.add_argument("name")
    room_add.add_argument("kind", choices=dressing.ROOM_KINDS)
    room_add.add_argument("stations", type=int)
    room_add.add_argument("--floor", default="")
    room_add.add_argument("--accessible", action="store_true")
    room_add.add_argument("--shower", action="store_true")

    room_list = add_command(group, "room-list", "List dressing rooms", _room_list)
    room_list.add_argument("--venue")
    room_list.add_argument("--kind", choices=dressing.ROOM_KINDS)
    room_list.add_argument("--status", choices=dressing.ROOM_STATUSES)

    room_status = add_command(group, "room-status", "Set a room's status", _room_status)
    room_status.add_argument("venue")
    room_status.add_argument("code")
    room_status.add_argument("status", choices=dressing.ROOM_STATUSES)

    allocate = add_command(group, "allocate", "Allocate a room to a production", _allocate)
    allocate.add_argument("venue")
    allocate.add_argument("room")
    allocate.add_argument("production")
    allocate.add_argument("starts_on")
    allocate.add_argument("ends_on")
    allocate.add_argument("--exclusive", action="store_true")
    allocate.add_argument("--notes", default="")

    allocation_list = add_command(group, "allocation-list", "List allocations", _allocation_list)
    allocation_list.add_argument("--production")
    allocation_list.add_argument("--venue")
    allocation_list.add_argument("--room")
    allocation_list.add_argument("--status", choices=dressing.ALLOCATION_STATUSES)
    allocation_list.add_argument("--on")

    allocation_show = add_command(group, "allocation-show", "Show one allocation", _allocation_show)
    allocation_show.add_argument("allocation", type=int)

    for name, help_text, handler in (
        ("allocation-confirm", "Confirm a planned allocation", _allocation_confirm),
        ("allocation-cancel", "Cancel a live allocation", _allocation_cancel),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("allocation", type=int)

    release = add_command(
        group, "allocation-release", "Release a confirmed allocation", _allocation_release
    )
    release.add_argument("allocation", type=int)
    release.add_argument("--turnover", choices=dressing.TURNOVER_KINDS)

    occupant_add = add_command(
        group, "occupant-add", "Put a company member in a room", _occupant_add
    )
    occupant_add.add_argument("allocation", type=int)
    occupant_add.add_argument("person")
    occupant_add.add_argument("--billing", choices=dressing.BILLINGS, default="ensemble")
    occupant_add.add_argument("--station", default="")
    occupant_add.add_argument("--notes", default="")

    occupant_remove = add_command(group, "occupant-remove", "Remove an occupant", _occupant_remove)
    occupant_remove.add_argument("occupant", type=int)

    turnover = add_command(group, "turnover-schedule", "Book a room turnover", _turnover_schedule)
    turnover.add_argument("venue")
    turnover.add_argument("room")
    turnover.add_argument("kind", choices=dressing.TURNOVER_KINDS)
    turnover.add_argument("scheduled_on")
    turnover.add_argument("--notes", default="")

    for name, help_text, outcome in (
        ("turnover-done", "Mark a turnover done", "done"),
        ("turnover-failed", "Mark a turnover failed", "failed"),
        ("turnover-waive", "Waive a turnover with a reason", "waived"),
    ):
        command = add_command(group, name, help_text, _turnover_complete(outcome))
        command.add_argument("turnover", type=int)
        command.add_argument("completed_on")
        command.add_argument("--notes", default="")

    queue = add_command(group, "turnover-queue", "Open turnovers", _turnover_queue)
    queue.add_argument("--venue")

    key_issue = add_command(group, "key-issue", "Issue a room key to an occupant", _key_issue)
    key_issue.add_argument("venue")
    key_issue.add_argument("room")
    key_issue.add_argument("person")
    key_issue.add_argument("issued_on")
    key_issue.add_argument("due_on")
    key_issue.add_argument("--deposit", default="0")

    for name, help_text, handler in (
        ("key-return", "Return a key (deposit refunded)", _key_return),
        ("key-lose", "Report a key lost (deposit forfeited)", _key_lose),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("key", type=int)
        command.add_argument("on")

    overdue = add_command(group, "keys-overdue", "Keys out past their due date", _keys_overdue)
    overdue.add_argument("as_of")

    board = add_command(group, "board", "Who dresses where on a day", _board)
    board.add_argument("on")
    board.add_argument("--venue")

    plan = add_command(group, "plan", "A production's dressing plan", _plan)
    plan.add_argument("production")

    report = add_command(group, "venue-report", "Room utilisation at a venue", _venue_report)
    report.add_argument("venue")
    report.add_argument("since")
    report.add_argument("until")
