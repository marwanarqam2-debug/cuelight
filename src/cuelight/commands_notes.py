"""CLI commands for production notes sessions."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import notes
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table


def _session_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["notes"] = row["counts"]["total"]
        item["unresolved"] = row["counts"]["unresolved"]
        item["blocking"] = row["counts"]["blocking"]
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Session"),
            ("kind", "Kind"),
            ("held_on", "Held"),
            ("status", "Status"),
            ("notes", "Notes"),
            ("unresolved", "Unresolved"),
            ("blocking", "Blocking"),
        ],
    )


def _note_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["scene"] = (
            f"{row['act_number']}.{row['scene_number']}"
            if row.get("act_number") is not None
            else "-"
        )
        item["assignee"] = row.get("assignee_code") or "-"
        shown.append(item)
    return table(
        shown,
        [
            ("session_code", "Session"),
            ("number", "#"),
            ("department", "Department"),
            ("severity", "Severity"),
            ("scene", "Scene"),
            ("assignee", "Assignee"),
            ("due_on", "Due"),
            ("status", "Status"),
            ("text", "Note"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``notes`` command group."""
    group = add_group(subparsers, "notes", "Director/DSM production notes")

    session = add_command(group, "session", "Open a notes session", _session_add)
    session.add_argument("production")
    session.add_argument("code")
    session.add_argument("--kind", choices=notes.SESSION_KINDS, default="rehearsal")
    session.add_argument("--held-on", required=True)
    session.add_argument("--performance-id", type=int)
    session.add_argument("--led-by", default="")
    session.add_argument("--summary", default="")

    sessions = add_command(group, "sessions", "List notes sessions", _session_list)
    sessions.add_argument("production")
    sessions.add_argument("--status", choices=notes.SESSION_STATUSES)

    status = add_command(group, "session-status", "Issue/close a session", _session_status)
    status.add_argument("production")
    status.add_argument("code")
    status.add_argument("status", choices=notes.SESSION_STATUSES)

    add = add_command(group, "add", "Raise a note", _note_add)
    add.add_argument("production")
    add.add_argument("session")
    add.add_argument("department", choices=notes.DEPARTMENTS)
    add.add_argument("text")
    add.add_argument("--severity", choices=notes.SEVERITIES, default="minor")
    add.add_argument("--assignee", default="")
    add.add_argument("--act", type=int)
    add.add_argument("--scene", type=int)
    add.add_argument("--due-on", default="")

    listing = add_command(group, "list", "List notes", _note_list)
    listing.add_argument("production")
    listing.add_argument("--session")
    listing.add_argument("--status", choices=notes.NOTE_STATUSES)
    listing.add_argument("--department", choices=notes.DEPARTMENTS)
    listing.add_argument("--assignee")

    show = add_command(group, "show", "Show one note", _note_show)
    show.add_argument("production")
    show.add_argument("session")
    show.add_argument("number", type=int)

    advance = add_command(group, "advance", "Advance a note's status", _note_advance)
    advance.add_argument("production")
    advance.add_argument("session")
    advance.add_argument("number", type=int)
    advance.add_argument("status", choices=notes.NOTE_STATUSES)
    advance.add_argument("--on", required=True)
    advance.add_argument("--resolution", default="")

    assign = add_command(group, "assign", "Assign a note", _note_assign)
    assign.add_argument("production")
    assign.add_argument("session")
    assign.add_argument("number", type=int)
    assign.add_argument("assignee")

    overdue = add_command(group, "overdue", "Overdue notes report", _overdue)
    overdue.add_argument("production")
    overdue.add_argument("--as-of", required=True)

    report = add_command(group, "report", "Production notes report", _report)
    report.add_argument("production")

    sheet = add_command(group, "sheet", "Session call sheet", _sheet)
    sheet.add_argument("production")
    sheet.add_argument("session")


def _session_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.add_session(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        kind=args.kind,
        held_on=args.held_on,
        performance_id=args.performance_id,
        led_by=args.led_by,
        summary=args.summary,
    )
    return Result(data, f"Notes session {data['code']} opened for {data['production_code']}.")


def _session_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = notes.list_sessions(ctx.conn, args.production, status=args.status)
    return Result(rows, _session_table(rows))


def _session_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.set_session_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.status
    )
    return Result(data, f"Session {data['code']} is now {data['status']}.")


def _note_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.add_note(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.session,
        department=args.department,
        text=args.text,
        severity=args.severity,
        assignee=args.assignee,
        act_number=args.act,
        scene_number=args.scene,
        due_on=args.due_on,
    )
    return Result(
        data,
        f"Note {data['number']} ({data['department']}, {data['severity']})"
        f" due {data['due_on']}.",
    )


def _note_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = notes.list_notes(
        ctx.conn,
        args.production,
        args.session,
        status=args.status,
        department=args.department,
        assignee=args.assignee,
    )
    return Result(rows, _note_table(rows))


def _note_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.get_note(ctx.conn, args.production, args.session, args.number)
    return Result(data, _note_table([data]))


def _note_advance(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.set_note_status(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.session,
        args.number,
        args.status,
        on=args.on,
        resolution=args.resolution,
    )
    return Result(data, f"Note {data['number']} is now {data['status']}.")


def _note_assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.assign_note(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.session,
        args.number,
        args.assignee,
    )
    return Result(data, f"Note {data['number']} assigned to {data['assignee_code']}.")


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.overdue_report(ctx.conn, args.production, as_of=args.as_of)
    text = (
        f"{data['overdue']} overdue note(s) as of {data['as_of']}"
        f" ({data['show_stoppers']} show-stopper(s)).\n" + _note_table(data["notes"])
    )
    return Result(data, text, exit_code=1 if data["show_stoppers"] else 0)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.production_report(ctx.conn, args.production)
    lines = [
        f"{data['production_code']}: {data['sessions']} session(s),"
        f" {data['open_sessions']} open, {data['unassigned_unresolved']}"
        " unassigned unresolved note(s).",
        table(
            data["by_department"],
            [
                ("department", "Department"),
                ("total", "Total"),
                ("unresolved", "Unresolved"),
                ("blocking", "Blocking"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _sheet(ctx: Context, args: argparse.Namespace) -> Result:
    data = notes.session_report(ctx.conn, args.production, args.session)
    text = (
        f"Session {data['code']} ({data['kind']}, {data['held_on']}, {data['status']}):"
        f" {data['counts']['unresolved']} unresolved of {data['counts']['total']}.\n"
        + _note_table(data["notes"])
    )
    return Result(data, text)
