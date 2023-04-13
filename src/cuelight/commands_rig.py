"""CLI commands for the lighting rig and patch."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import rig
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table


def _item_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["dmx"] = (
            f"{row['universe']}/{row['dmx_address']}-{row['dmx_end']}"
            if row["dmx_address"] is not None
            else "-"
        )
        item["circuit"] = row["circuit_code"] or "-"
        shown.append(item)
    return table(
        shown,
        [
            ("channel", "Ch"),
            ("fixture_code", "Fixture"),
            ("fixture_type", "Type"),
            ("position_code", "Position"),
            ("dmx", "DMX"),
            ("circuit", "Circuit"),
            ("colour", "Colour"),
            ("purpose", "Purpose"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``rig`` command group."""
    group = add_group(subparsers, "rig", "Lighting rig, patch and dimmer loads")

    position = add_command(group, "position", "Add a hanging position", _position_add)
    position.add_argument("venue")
    position.add_argument("stage")
    position.add_argument("code")
    position.add_argument("name")
    position.add_argument("--kind", choices=rig.POSITION_KINDS, default="lx_bar")
    position.add_argument("--capacity", type=int, default=0)
    position.add_argument("--max-load-grams", type=int, default=0)

    positions = add_command(group, "positions", "List positions", _position_list)
    positions.add_argument("venue")
    positions.add_argument("stage")

    fixture = add_command(group, "fixture", "Add a fixture to stock", _fixture_add)
    fixture.add_argument("code")
    fixture.add_argument("fixture_type", choices=rig.FIXTURE_TYPES)
    fixture.add_argument("wattage", type=int)
    fixture.add_argument("--weight-grams", type=int, default=0)
    fixture.add_argument("--dmx-footprint", type=int, default=1)
    fixture.add_argument("--make-model", default="")

    fixtures = add_command(group, "fixtures", "List fixture stock", _fixture_list)
    fixtures.add_argument("--status", choices=rig.FIXTURE_STATUSES)

    fixture_status = add_command(
        group, "fixture-status", "Mark fixture available/faulty/retired", _fixture_status
    )
    fixture_status.add_argument("code")
    fixture_status.add_argument("status", choices=rig.FIXTURE_STATUSES)
    fixture_status.add_argument("--note", default="")

    circuit = add_command(group, "circuit", "Add a dimmer circuit", _circuit_add)
    circuit.add_argument("venue")
    circuit.add_argument("stage")
    circuit.add_argument("code")
    circuit.add_argument("amp_rating", type=int)
    circuit.add_argument("--voltage", type=int, default=230)

    hang = add_command(group, "hang", "Hang and patch a fixture", _hang)
    hang.add_argument("production")
    hang.add_argument("venue")
    hang.add_argument("stage")
    hang.add_argument("fixture")
    hang.add_argument("position")
    hang.add_argument("channel", type=int)
    hang.add_argument("--universe", type=int, default=1)
    hang.add_argument("--dmx", type=int)
    hang.add_argument("--circuit", default="")
    hang.add_argument("--colour", default="")
    hang.add_argument("--purpose", default="")

    unrig = add_command(group, "unrig", "Take a channel down", _unrig)
    unrig.add_argument("production")
    unrig.add_argument("channel", type=int)

    channels = add_command(group, "channels", "Channel list", _channels)
    channels.add_argument("production")

    patch = add_command(group, "patch", "Patch sheet", _patch)
    patch.add_argument("production")

    focus = add_command(group, "focus", "Record a focus check", _focus)
    focus.add_argument("production")
    focus.add_argument("channel", type=int)
    focus.add_argument("--checked-on", required=True)
    focus.add_argument("--result", choices=("ok", "adjusted", "faulty"), default="ok")
    focus.add_argument("--note", default="")

    report = add_command(group, "report", "Rig readiness report", _report)
    report.add_argument("production")


def _position_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = rig.add_position(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.stage,
        code=args.code,
        name=args.name,
        kind=args.kind,
        capacity=args.capacity,
        max_load_grams=args.max_load_grams,
    )
    return Result(data, f"Position {data['code']} added on {data['stage_code']}.")


def _position_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rig.list_positions(ctx.conn, args.venue, args.stage)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Position"),
                ("name", "Name"),
                ("kind", "Kind"),
                ("capacity", "Capacity"),
                ("max_load_grams", "Max load g"),
            ],
        ),
    )


def _fixture_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = rig.add_fixture(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        fixture_type=args.fixture_type,
        wattage=args.wattage,
        weight_grams=args.weight_grams,
        dmx_footprint=args.dmx_footprint,
        make_model=args.make_model,
    )
    return Result(data, f"Fixture {data['code']} ({data['fixture_type']}) in stock.")


def _fixture_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rig.list_fixtures(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Fixture"),
                ("fixture_type", "Type"),
                ("wattage", "W"),
                ("weight_grams", "Weight g"),
                ("dmx_footprint", "DMX ch"),
                ("status", "Status"),
            ],
        ),
    )


def _fixture_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = rig.set_fixture_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, note=args.note
    )
    return Result(data, f"Fixture {data['code']} is now {data['status']}.")


def _circuit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = rig.add_circuit(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.stage,
        code=args.code,
        amp_rating=args.amp_rating,
        voltage=args.voltage,
    )
    usable = rig.circuit_capacity_watts(data)
    return Result(
        data,
        f"Circuit {data['code']}: {data['amp_rating']}A at {data['voltage']}V"
        f" ({usable}W usable at 80%).",
    )


def _hang(ctx: Context, args: argparse.Namespace) -> Result:
    data = rig.rig_fixture(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.venue,
        args.stage,
        fixture=args.fixture,
        position=args.position,
        channel=args.channel,
        universe=args.universe,
        dmx_address=args.dmx,
        circuit=args.circuit,
        colour=args.colour,
        purpose=args.purpose,
    )
    return Result(data, _item_table([data]))


def _unrig(ctx: Context, args: argparse.Namespace) -> Result:
    rig.unrig(ctx.conn, ctx.require_actor(), args.production, args.channel)
    return Result(
        {"production_code": args.production, "channel": args.channel},
        f"Channel {args.channel} taken down.",
    )


def _channels(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rig.list_rig(ctx.conn, args.production)
    return Result(rows, _item_table(rows))


def _patch(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rig.patch_sheet(ctx.conn, args.production)
    return Result(rows, _item_table(rows))


def _focus(ctx: Context, args: argparse.Namespace) -> Result:
    data = rig.record_focus_check(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.channel,
        checked_on=args.checked_on,
        result=args.result,
        note=args.note,
    )
    return Result(data, f"Channel {args.channel} focus check: {data['result']}.")


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    data = rig.rig_report(ctx.conn, args.production)
    lines = [
        f"{data['production_code']}: {data['channels']} channel(s),"
        f" {data['total_watts']}W connected.",
        f"Unpatched: {data['unpatched'] or 'none'};"
        f" unfocused: {data['unfocused'] or 'none'};"
        f" faulty rigged: {data['faulty_rigged'] or 'none'}.",
        table(
            data["circuits"],
            [
                ("circuit_code", "Circuit"),
                ("load_watts", "Load W"),
                ("usable_watts", "Usable W"),
                ("headroom_watts", "Headroom W"),
            ],
        ),
    ]
    ready = not (data["unpatched"] or data["unfocused"] or data["faulty_rigged"])
    return Result(data, "\n".join(lines), exit_code=0 if ready else 1)
