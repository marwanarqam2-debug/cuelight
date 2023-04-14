"""CLI commands for company travel, lodging and per-diems."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import travel
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``travel`` command group."""
    group = add_group(subparsers, "travel", "Company travel, lodging, per-diems")

    trip = add_command(group, "trip", "Draft a company trip", _trip_add)
    trip.add_argument("production")
    trip.add_argument("code")
    trip.add_argument("purpose")
    trip.add_argument("starts_on")
    trip.add_argument("ends_on")
    trip.add_argument("--per-diem", default="0")

    trips = add_command(group, "trips", "List trips", _trip_list)
    trips.add_argument("production")
    trips.add_argument("--status", choices=travel.TRIP_STATUSES)

    status = add_command(group, "trip-status", "Confirm/complete/cancel", _trip_status)
    status.add_argument("production")
    status.add_argument("code")
    status.add_argument("status", choices=travel.TRIP_STATUSES)

    leg = add_command(group, "leg", "Add a travel leg", _leg_add)
    leg.add_argument("production")
    leg.add_argument("trip")
    leg.add_argument("code")
    leg.add_argument("mode", choices=travel.LEG_MODES)
    leg.add_argument("from_place")
    leg.add_argument("to_place")
    leg.add_argument("departs_at")
    leg.add_argument("arrives_at")
    leg.add_argument("--capacity", type=int, default=0)
    leg.add_argument("--fare", default="0")
    leg.add_argument("--carrier", default="")
    leg.add_argument("--reference", default="")

    passenger = add_command(group, "passenger", "Add a passenger to a leg", _passenger_add)
    passenger.add_argument("production")
    passenger.add_argument("trip")
    passenger.add_argument("leg")
    passenger.add_argument("person")
    passenger.add_argument("--seat", default="")

    pstatus = add_command(
        group, "passenger-status", "Check in / no-show / cancel", _passenger_status
    )
    pstatus.add_argument("production")
    pstatus.add_argument("trip")
    pstatus.add_argument("leg")
    pstatus.add_argument("person")
    pstatus.add_argument("status", choices=travel.PASSENGER_STATUSES)

    manifest = add_command(group, "manifest", "Leg manifest", _manifest)
    manifest.add_argument("production")
    manifest.add_argument("trip")
    manifest.add_argument("leg")

    lodging = add_command(group, "lodging", "Add a hotel block", _lodging_add)
    lodging.add_argument("production")
    lodging.add_argument("trip")
    lodging.add_argument("code")
    lodging.add_argument("hotel")
    lodging.add_argument("checkin_on")
    lodging.add_argument("checkout_on")

    room = add_command(group, "room", "Add a room to a block", _room_add)
    room.add_argument("production")
    room.add_argument("trip")
    room.add_argument("block")
    room.add_argument("code")
    room.add_argument("capacity", type=int)
    room.add_argument("nightly")
    room.add_argument("--type", default="twin")

    assign = add_command(group, "assign", "Assign a person to a room", _assign)
    assign.add_argument("production")
    assign.add_argument("trip")
    assign.add_argument("block")
    assign.add_argument("room")
    assign.add_argument("person")
    assign.add_argument("--from", dest="from_on", default="")
    assign.add_argument("--to", dest="to_on", default="")

    rooming = add_command(group, "rooming", "Rooming list and cost split", _rooming)
    rooming.add_argument("production")
    rooming.add_argument("trip")
    rooming.add_argument("block")

    perdiem = add_command(group, "per-diem", "Pay per-diem", _per_diem)
    perdiem.add_argument("production")
    perdiem.add_argument("trip")
    perdiem.add_argument("person")
    perdiem.add_argument("amount")
    perdiem.add_argument("--paid-on", required=True)
    perdiem.add_argument("--reference", default="")

    report = add_command(group, "report", "Trip reconciliation report", _report)
    report.add_argument("production")
    report.add_argument("trip")


def _trip_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.add_trip(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        purpose=args.purpose,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        per_diem_cents=parse_cents(args.per_diem, "per_diem"),
    )
    return Result(data, f"Trip {data['code']} drafted for {data['production_code']}.")


def _trip_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = travel.list_trips(ctx.conn, args.production, status=args.status)
    shown = []
    for row in rows:
        item = dict(row)
        item["per_diem"] = format_cents(int(row["per_diem_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Trip"),
                ("purpose", "Purpose"),
                ("starts_on", "From"),
                ("ends_on", "To"),
                ("status", "Status"),
                ("per_diem", "Per-diem"),
            ],
        ),
    )


def _trip_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.set_trip_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.status
    )
    return Result(data, f"Trip {data['code']} is now {data['status']}.")


def _leg_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.add_leg(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.trip,
        code=args.code,
        mode=args.mode,
        from_place=args.from_place,
        to_place=args.to_place,
        departs_at=args.departs_at,
        arrives_at=args.arrives_at,
        capacity=args.capacity,
        fare_cents=parse_cents(args.fare, "fare"),
        carrier=args.carrier,
        reference=args.reference,
    )
    return Result(
        data,
        f"Leg {data['code']}: {data['from_place']} -> {data['to_place']}" f" {data['departs_at']}.",
    )


def _passenger_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.add_passenger(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.trip,
        args.leg,
        args.person,
        seat=args.seat,
    )
    return Result(data, f"{data['person_code']} booked on leg {data['leg_code']}.")


def _passenger_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.set_passenger_status(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.trip,
        args.leg,
        args.person,
        args.status,
    )
    return Result(data, f"{data['person_code']} on {data['leg_code']}: {data['status']}.")


def _manifest(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.manifest(ctx.conn, args.production, args.trip, args.leg)
    text = (
        f"Leg {data['code']} {data['from_place']} -> {data['to_place']}:"
        f" {data['passenger_count']} passenger(s),"
        f" fares {format_cents(int(data['fares_cents']))}.\n"
        + table(
            data["passengers"],
            [("person_code", "Person"), ("name", "Name"), ("seat", "Seat"), ("status", "Status")],
        )
    )
    return Result(data, text)


def _lodging_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.add_lodging(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.trip,
        code=args.code,
        hotel=args.hotel,
        checkin_on=args.checkin_on,
        checkout_on=args.checkout_on,
    )
    return Result(
        data,
        f"Lodging {data['code']} at {data['hotel']}"
        f" {data['checkin_on']} -> {data['checkout_on']}.",
    )


def _room_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.add_room(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.trip,
        args.block,
        code=args.code,
        capacity=args.capacity,
        nightly_cents=parse_cents(args.nightly, "nightly"),
        room_type=args.type,
    )
    return Result(
        data,
        f"Room {data['code']} (sleeps {data['capacity']})"
        f" at {format_cents(int(data['nightly_cents']))}/night.",
    )


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.assign_room(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.trip,
        args.block,
        args.room,
        args.person,
        from_on=args.from_on,
        to_on=args.to_on,
    )
    return Result(
        data,
        f"{data['person_code']} in room {data['room_code']}" f" for {data['nights']} night(s).",
    )


def _rooming(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.rooming_list(ctx.conn, args.production, args.trip, args.block)
    lines = [
        f"{data['hotel']}: {data['nights']} night(s),"
        f" total {format_cents(int(data['total_cents']))}."
    ]
    for room in data["rooms"]:
        occupants = ", ".join(a["person_code"] for a in room["assignments"]) or "-"
        lines.append(
            f"Room {room['code']} ({room['room_type']}, sleeps {room['capacity']}):"
            f" {occupants} — {format_cents(int(room['total_cents']))}"
        )
    for code, cents in data["shares_cents"].items():
        lines.append(f"Share {code}: {format_cents(int(cents))}")
    return Result(data, "\n".join(lines))


def _per_diem(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.pay_per_diem(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.trip,
        args.person,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(
        data,
        f"Per-diem {data['person_code']}: paid"
        f" {format_cents(int(data['paid_cents']))} of"
        f" {format_cents(int(data['accrued_cents']))} accrued.",
    )


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    data = travel.trip_report(ctx.conn, args.production, args.trip)
    shown = []
    for row in data["per_diem"]:
        item = dict(row)
        item["accrued"] = format_cents(int(row["accrued_cents"]))
        item["paid"] = format_cents(int(row["paid_cents"]))
        item["balance"] = format_cents(int(row["balance_cents"]))
        item["lodging"] = format_cents(int(row["lodging_share_cents"]))
        shown.append(item)
    text = (
        f"Trip {data['trip']['code']} ({data['trip']['status']}):"
        f" fares {format_cents(int(data['fares_cents']))},"
        f" lodging {format_cents(int(data['lodging_cents']))}.\n"
        + table(
            shown,
            [
                ("person_code", "Person"),
                ("accrued", "Accrued"),
                ("paid", "Paid"),
                ("balance", "Balance"),
                ("lodging", "Lodging share"),
            ],
        )
    )
    return Result(data, text)
