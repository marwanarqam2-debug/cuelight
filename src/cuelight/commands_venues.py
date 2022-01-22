"""CLI commands for venues, stages, sections and seats."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import venues
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import key_values, table


def _venue_text(venue: dict[str, Any]) -> str:
    return key_values(
        venue,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("city", "City"),
            ("address", "Address"),
            ("timezone", "Timezone"),
            ("status", "Status"),
        ],
    )


def _stage_text(stage: dict[str, Any]) -> str:
    return key_values(
        stage,
        [
            ("venue_code", "Venue"),
            ("code", "Code"),
            ("name", "Name"),
            ("stage_type", "Type"),
            ("width_cm", "Width (cm)"),
            ("depth_cm", "Depth (cm)"),
            ("licensed_capacity", "Licensed capacity"),
            ("status", "Status"),
        ],
    )


def _parse_numbers(value: str | None, field: str) -> tuple[int, ...]:
    if not value:
        return ()
    numbers: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if not part.isdigit():
            raise ValidationError(
                f"{field} must be comma-separated seat numbers", code="bad_seat_numbers"
            )
        numbers.append(int(part))
    return tuple(numbers)


def register(subparsers: Any) -> None:
    """Register the ``venue``, ``stage``, ``section`` and ``seat`` groups."""
    venue = add_group(subparsers, "venue", "Manage venues")
    add = add_command(venue, "add", "Add a venue", _venue_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--city", default="")
    add.add_argument("--address", default="")
    add.add_argument("--timezone", default="UTC")
    add_command(venue, "list", "List venues", _venue_list)
    show = add_command(venue, "show", "Show one venue", _venue_show)
    show.add_argument("code")
    status = add_command(venue, "status", "Set venue status", _venue_status)
    status.add_argument("code")
    status.add_argument("status", choices=venues.VENUE_STATUSES)

    stage = add_group(subparsers, "stage", "Manage stages within a venue")
    add = add_command(stage, "add", "Add a stage", _stage_add)
    add.add_argument("venue")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--type", dest="stage_type", default="proscenium", choices=venues.STAGE_TYPES)
    add.add_argument("--width-cm", type=int, default=0)
    add.add_argument("--depth-cm", type=int, default=0)
    add.add_argument("--licensed-capacity", type=int, default=0)
    listing = add_command(stage, "list", "List a venue's stages", _stage_list)
    listing.add_argument("venue")
    status = add_command(stage, "status", "Set stage status", _stage_status)
    status.add_argument("venue")
    status.add_argument("code")
    status.add_argument("status", choices=venues.STAGE_STATUSES)

    section = add_group(subparsers, "section", "Manage seating sections")
    add = add_command(section, "add", "Add a seating section", _section_add)
    add.add_argument("venue")
    add.add_argument("stage")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", default="stalls", choices=venues.SECTION_KINDS)
    add.add_argument("--sort-order", type=int, default=0)
    listing = add_command(section, "list", "List a stage's sections", _section_list)
    listing.add_argument("venue")
    listing.add_argument("stage")

    seat = add_group(subparsers, "seat", "Manage physical seats")
    add = add_command(seat, "add-row", "Generate a row of seats", _seat_add_row)
    add.add_argument("venue")
    add.add_argument("stage")
    add.add_argument("section")
    add.add_argument("row_label")
    add.add_argument("seats", type=int)
    add.add_argument("--start-number", type=int, default=1)
    add.add_argument("--accessible", help="comma-separated seat numbers")
    add.add_argument("--companion", help="comma-separated seat numbers")
    add.add_argument("--restricted", help="comma-separated seat numbers")
    listing = add_command(seat, "list", "List seats in a section", _seat_list)
    listing.add_argument("venue")
    listing.add_argument("stage")
    listing.add_argument("section")
    listing.add_argument("--status", choices=venues.SEAT_STATUSES)
    status = add_command(seat, "status", "Set a seat's status", _seat_status)
    status.add_argument("venue")
    status.add_argument("stage")
    status.add_argument("section")
    status.add_argument("label")
    status.add_argument("status", choices=venues.SEAT_STATUSES)


def _venue_add(ctx: Context, args: argparse.Namespace) -> Result:
    venue = venues.add_venue(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        city=args.city,
        address=args.address,
        timezone=args.timezone,
    )
    return Result(venue, _venue_text(venue))


def _venue_list(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = venues.list_venues(ctx.conn)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("city", "City"),
            ("status", "Status"),
            ("stages", "Stages"),
            ("seats", "Seats"),
        ],
    )
    return Result(rows, text)


def _venue_show(ctx: Context, args: argparse.Namespace) -> Result:
    venue = venues.get_venue(ctx.conn, args.code)
    return Result(venue, _venue_text(venue))


def _venue_status(ctx: Context, args: argparse.Namespace) -> Result:
    venue = venues.set_venue_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(venue, _venue_text(venue))


def _stage_add(ctx: Context, args: argparse.Namespace) -> Result:
    stage = venues.add_stage(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        name=args.name,
        stage_type=args.stage_type,
        width_cm=args.width_cm,
        depth_cm=args.depth_cm,
        licensed_capacity=args.licensed_capacity,
    )
    return Result(stage, _stage_text(stage))


def _stage_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = venues.list_stages(ctx.conn, args.venue)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("stage_type", "Type"),
            ("status", "Status"),
            ("licensed_capacity", "Licensed"),
            ("seats", "Seats"),
        ],
    )
    return Result(rows, text)


def _stage_status(ctx: Context, args: argparse.Namespace) -> Result:
    stage = venues.set_stage_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, args.status
    )
    return Result(stage, _stage_text(stage))


def _section_add(ctx: Context, args: argparse.Namespace) -> Result:
    section = venues.add_section(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        code=args.code,
        name=args.name,
        kind=args.kind,
        sort_order=args.sort_order,
    )
    text = key_values(
        section,
        [
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
        ],
    )
    return Result(section, text)


def _section_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = venues.list_sections(ctx.conn, args.venue, args.stage)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("seats", "Seats"),
            ("accessible_seats", "Accessible"),
        ],
    )
    return Result(rows, text)


def _seat_add_row(ctx: Context, args: argparse.Namespace) -> Result:
    result = venues.add_seat_row(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        section_code=args.section,
        row_label=args.row_label,
        seats=args.seats,
        start_number=args.start_number,
        accessible_numbers=_parse_numbers(args.accessible, "--accessible"),
        companion_numbers=_parse_numbers(args.companion, "--companion"),
        restricted_numbers=_parse_numbers(args.restricted, "--restricted"),
    )
    text = (
        f"Added {result['seats_added']} seats in row {result['row_label']} "
        f"({result['section_code']}); stage now has {result['stage_seats']} seats."
    )
    return Result(result, text)


def _seat_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = venues.list_seats(ctx.conn, args.venue, args.stage, args.section, status=args.status)
    for row in rows:
        row["flags"] = ",".join(
            name
            for name, key in (
                ("accessible", "accessible"),
                ("companion", "companion"),
                ("restricted", "restricted_view"),
            )
            if row[key]
        )
    text = table(rows, [("label", "Seat"), ("status", "Status"), ("flags", "Flags")])
    return Result(rows, text)


def _seat_status(ctx: Context, args: argparse.Namespace) -> Result:
    seat = venues.set_seat_status(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        section_code=args.section,
        seat_label=args.label,
        status=args.status,
    )
    return Result(seat, f"Seat {seat['label']} is now {seat['status']}.")
