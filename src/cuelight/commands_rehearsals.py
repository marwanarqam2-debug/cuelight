"""CLI commands for rehearsal rooms, sessions, calls and agendas."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import rehearsals
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp


def _room_text(room: dict[str, Any]) -> str:
    shown = dict(room)
    shown["has_piano"] = "yes" if room["has_piano"] else "no"
    shown["has_mirrors"] = "yes" if room["has_mirrors"] else "no"
    return key_values(
        shown,
        [
            ("venue_code", "Venue"),
            ("code", "Code"),
            ("name", "Name"),
            ("capacity", "Capacity"),
            ("has_piano", "Piano"),
            ("has_mirrors", "Mirrors"),
            ("status", "Status"),
        ],
    )


def _rehearsal_text(h: dict[str, Any]) -> str:
    shown = dict(h)
    if h.get("act_number") is not None:
        focus = f"Act {h['act_number']}"
        if h.get("scene_number") is not None:
            focus += f" scene {h['scene_number']}"
        shown["focus"] = focus
    else:
        shown["focus"] = ""
    return key_values(
        shown,
        [
            ("id", "Rehearsal"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("title", "Title"),
            ("venue_code", "Venue"),
            ("space", "Space"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("duration_minutes", "Minutes"),
            ("call_minutes_before", "Call before (min)"),
            ("focus", "Focus"),
            ("status", "Status"),
            ("notes", "Notes"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``room`` and ``rehearsal`` command groups."""
    room = add_group(subparsers, "room", "Rehearsal rooms")
    add = add_command(room, "add", "Add a rehearsal room", _room_add)
    add.add_argument("venue")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--capacity", type=int, default=0)
    add.add_argument("--piano", action="store_true")
    add.add_argument("--mirrors", action="store_true")
    listing = add_command(room, "list", "List rooms at a venue", _room_list)
    listing.add_argument("venue")
    show = add_command(room, "show", "Show one room", _room_show)
    show.add_argument("venue")
    show.add_argument("code")
    status = add_command(room, "status", "Move a room", _room_status)
    status.add_argument("venue")
    status.add_argument("code")
    status.add_argument("status", choices=rehearsals.ROOM_STATUSES)

    group = add_group(subparsers, "rehearsal", "Rehearsal sessions and calls")
    add = add_command(group, "add", "Schedule a rehearsal", _rehearsal_add)
    add.add_argument("production")
    add.add_argument("starts_at", help="ISO datetime, e.g. 2022-09-01T10:00")
    add.add_argument("ends_at")
    add.add_argument("--venue")
    add.add_argument("--stage")
    add.add_argument("--room")
    add.add_argument("--kind", default="blocking", choices=rehearsals.REHEARSAL_KINDS)
    add.add_argument("--title", default="")
    add.add_argument("--call-minutes", type=int, default=30)
    add.add_argument("--act", type=int)
    add.add_argument("--scene", type=int)
    add.add_argument("--notes", default="")
    listing = add_command(group, "list", "List rehearsals", _rehearsal_list)
    listing.add_argument("--production")
    listing.add_argument("--status", choices=rehearsals.REHEARSAL_STATUSES)
    listing.add_argument("--from", dest="from_at")
    listing.add_argument("--to", dest="to_at")
    show = add_command(group, "show", "Call sheet for one rehearsal", _rehearsal_show)
    show.add_argument("id", type=int)
    status = add_command(group, "status", "Confirm/complete/cancel", _rehearsal_status)
    status.add_argument("id", type=int)
    status.add_argument("status", choices=rehearsals.REHEARSAL_STATUSES)
    move = add_command(group, "reschedule", "Move a rehearsal", _rehearsal_reschedule)
    move.add_argument("id", type=int)
    move.add_argument("starts_at")
    move.add_argument("ends_at")
    call = add_command(group, "call", "Call a person", _rehearsal_call)
    call.add_argument("id", type=int)
    call.add_argument("person")
    call.add_argument("--call-minutes", type=int)
    call.add_argument("--note", default="")
    mark = add_command(group, "attendance", "Mark attendance", _rehearsal_attendance)
    mark.add_argument("id", type=int)
    mark.add_argument("person")
    mark.add_argument("attendance", choices=rehearsals.ATTENDANCE_STATUSES)
    mark.add_argument("--arrived-at")
    agenda = add_command(group, "agenda", "Calls for a person or production", _agenda)
    agenda.add_argument("--person")
    agenda.add_argument("--production")
    agenda.add_argument("--from", dest="from_at")
    agenda.add_argument("--to", dest="to_at")
    report = add_command(group, "report", "Attendance report", _attendance_report)
    report.add_argument("production")


def _room_add(ctx: Context, args: argparse.Namespace) -> Result:
    room = rehearsals.add_room(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        name=args.name,
        capacity=args.capacity,
        has_piano=args.piano,
        has_mirrors=args.mirrors,
    )
    return Result(room, _room_text(room))


def _room_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rehearsals.list_rooms(ctx.conn, args.venue)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("capacity", "Capacity"),
            ("live_rehearsals", "Live"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _room_show(ctx: Context, args: argparse.Namespace) -> Result:
    room = rehearsals.get_room(ctx.conn, args.venue, args.code)
    return Result(room, _room_text(room))


def _room_status(ctx: Context, args: argparse.Namespace) -> Result:
    room = rehearsals.set_room_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, args.status
    )
    return Result(room, _room_text(room))


def _rehearsal_add(ctx: Context, args: argparse.Namespace) -> Result:
    rehearsal = rehearsals.add_rehearsal(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        venue_code=args.venue,
        stage_code=args.stage,
        room_code=args.room,
        kind=args.kind,
        title=args.title,
        call_minutes_before=args.call_minutes,
        act_number=args.act,
        scene_number=args.scene,
        notes=args.notes,
    )
    return Result(rehearsal, _rehearsal_text(rehearsal))


def _rehearsal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rehearsals.list_rehearsals(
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
            ("space", "Space"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("called", "Called"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _rehearsal_show(ctx: Context, args: argparse.Namespace) -> Result:
    sheet = rehearsals.call_sheet(ctx.conn, args.id)
    lines = [_rehearsal_text(sheet["rehearsal"]), "", "Calls:"]
    if not sheet["calls"]:
        lines.append("(nobody called yet)")
    else:
        lines.append(
            table(
                sheet["calls"],
                [
                    ("person_code", "Person"),
                    ("person_name", "Name"),
                    ("call_at", "Call"),
                    ("attendance", "Attendance"),
                    ("arrived_at", "Arrived"),
                    ("note", "Note"),
                ],
            )
        )
    counts = ", ".join(f"{k} {v}" for k, v in sheet["counts"].items() if v)
    lines.append(f"Counts: {counts or 'none'}")
    if sheet["late_minutes_total"]:
        lines.append(f"Late minutes total: {sheet['late_minutes_total']}")
    return Result(sheet, "\n".join(lines))


def _rehearsal_status(ctx: Context, args: argparse.Namespace) -> Result:
    rehearsal = rehearsals.set_rehearsal_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(rehearsal, _rehearsal_text(rehearsal))


def _rehearsal_reschedule(ctx: Context, args: argparse.Namespace) -> Result:
    rehearsal = rehearsals.reschedule_rehearsal(
        ctx.conn, ctx.require_actor(), args.id, starts_at=args.starts_at, ends_at=args.ends_at
    )
    return Result(rehearsal, _rehearsal_text(rehearsal))


def _rehearsal_call(ctx: Context, args: argparse.Namespace) -> Result:
    call = rehearsals.call_person(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        args.person,
        call_minutes_before=args.call_minutes,
        note=args.note,
    )
    return Result(
        call,
        f"{call['person_code']} called to {call['production_code']} rehearsal"
        f" #{call['rehearsal_id']} at {call['call_at']}.",
    )


def _rehearsal_attendance(ctx: Context, args: argparse.Namespace) -> Result:
    call = rehearsals.mark_attendance(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        args.person,
        args.attendance,
        arrived_at=args.arrived_at,
    )
    return Result(
        call,
        f"{call['person_code']} marked {call['attendance']}"
        f" for rehearsal #{call['rehearsal_id']}.",
    )


def _agenda(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rehearsals.agenda(
        ctx.conn,
        person_code=args.person,
        production_code=args.production,
        from_at=args.from_at,
        to_at=args.to_at,
    )
    text = table(
        rows,
        [
            ("call_at", "Call"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("space", "Space"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("attendance", "Attendance"),
        ],
    )
    return Result(rows, text)


def _attendance_report(ctx: Context, args: argparse.Namespace) -> Result:
    report = rehearsals.attendance_report(ctx.conn, args.production)
    rows = []
    for entry in report["people"]:
        shown = dict(entry)
        bp = entry["attendance_bp"]
        shown["attendance"] = format_bp(int(bp)) if bp is not None else "-"
        rows.append(shown)
    text = table(
        rows,
        [
            ("person_code", "Person"),
            ("called", "Called"),
            ("present", "Present"),
            ("late", "Late"),
            ("absent", "Absent"),
            ("excused", "Excused"),
            ("declined", "Declined"),
            ("late_minutes", "Late min"),
            ("attendance", "Attendance"),
        ],
    )
    return Result(report, f"Attendance: {report['production_code']}\n{text}")
