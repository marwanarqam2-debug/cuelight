"""CLI commands for cue sheets and show calling."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import cues
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp


def _list_text(cue_list: dict[str, Any]) -> str:
    return key_values(
        cue_list,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("department", "Department"),
            ("name", "Name"),
            ("status", "Status"),
            ("revision", "Revision"),
            ("active_cues", "Active cues"),
            ("cut_cues", "Cut cues"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``cue`` command group."""
    group = add_group(subparsers, "cue", "Cue sheets and show calling")
    list_add = add_command(group, "list-add", "Start a department cue list", _list_add)
    list_add.add_argument("production")
    list_add.add_argument("department", choices=cues.DEPARTMENTS)
    list_add.add_argument("name")
    lists = add_command(group, "lists", "List cue lists", _lists)
    lists.add_argument("--production")
    lists.add_argument("--department", choices=cues.DEPARTMENTS)
    lists.add_argument("--status", choices=cues.LIST_STATUSES)
    show = add_command(group, "list-show", "Show one cue list", _list_show)
    show.add_argument("id", type=int)
    status = add_command(group, "list-status", "Lock / unlock / archive a list", _list_status)
    status.add_argument("id", type=int)
    status.add_argument("status", choices=cues.LIST_STATUSES)
    add = add_command(group, "add", "Add a cue to a draft list", _add)
    add.add_argument("list_id", type=int)
    add.add_argument("number", help="cue number, e.g. 12 or 12.5")
    add.add_argument("label")
    add.add_argument("--act", type=int)
    add.add_argument("--scene", type=int)
    add.add_argument("--trigger", default="manual", choices=cues.TRIGGERS)
    add.add_argument("--follow-seconds", type=int, default=0)
    add.add_argument("--timecode", default="")
    add.add_argument("--fade-seconds", type=int, default=0)
    add.add_argument("--warn-seconds", type=int, default=30)
    add.add_argument("--standby", default="")
    add.add_argument("--description", default="")
    cut = add_command(group, "cut", "Cut a cue from a draft list", _cut)
    cut.add_argument("list_id", type=int)
    cut.add_argument("number")
    sheet = add_command(group, "sheet", "Print the calling sheet", _sheet)
    sheet.add_argument("list_id", type=int)
    renumber = add_command(group, "renumber", "Renumber cues sequentially", _renumber)
    renumber.add_argument("list_id", type=int)
    renumber.add_argument("--start", type=int, default=1)
    renumber.add_argument("--step", type=int, default=1)
    execute = add_command(group, "execute", "Record a cue execution", _execute)
    execute.add_argument("performance_id", type=int)
    execute.add_argument("list_id", type=int)
    execute.add_argument("number")
    execute.add_argument("executed_at", help="ISO datetime")
    execute.add_argument("--result", default="go", choices=cues.RESULTS)
    execute.add_argument("--called-by", default="")
    execute.add_argument("--note", default="")
    report = add_command(group, "report", "Calling accuracy for a performance", _report)
    report.add_argument("performance_id", type=int)


def _list_add(ctx: Context, args: argparse.Namespace) -> Result:
    cue_list = cues.add_cue_list(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        department=args.department,
        name=args.name,
    )
    return Result(cue_list, _list_text(cue_list))


def _lists(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cues.list_cue_lists(
        ctx.conn,
        production_code=args.production,
        department=args.department,
        status=args.status,
    )
    text = table(
        rows,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("department", "Department"),
            ("name", "Name"),
            ("status", "Status"),
            ("revision", "Rev"),
            ("active_cues", "Cues"),
        ],
    )
    return Result(rows, text)


def _list_show(ctx: Context, args: argparse.Namespace) -> Result:
    cue_list = cues.get_cue_list(ctx.conn, args.id)
    return Result(cue_list, _list_text(cue_list))


def _list_status(ctx: Context, args: argparse.Namespace) -> Result:
    cue_list = cues.set_cue_list_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(cue_list, _list_text(cue_list))


def _add(ctx: Context, args: argparse.Namespace) -> Result:
    cue = cues.add_cue(
        ctx.conn,
        ctx.require_actor(),
        args.list_id,
        number=args.number,
        label=args.label,
        act_number=args.act,
        scene_number=args.scene,
        trigger_kind=args.trigger,
        follow_seconds=args.follow_seconds,
        timecode=args.timecode,
        fade_seconds=args.fade_seconds,
        warn_seconds=args.warn_seconds,
        standby_text=args.standby,
        description=args.description,
    )
    text = key_values(
        cue,
        [
            ("number", "Cue"),
            ("label", "Label"),
            ("act_number", "Act"),
            ("scene_number", "Scene"),
            ("trigger_kind", "Trigger"),
            ("follow_seconds", "Follow (s)"),
            ("timecode", "Timecode"),
            ("fade_seconds", "Fade (s)"),
            ("warn_seconds", "Warn (s)"),
            ("status", "Status"),
        ],
    )
    return Result(cue, text)


def _cut(ctx: Context, args: argparse.Namespace) -> Result:
    cue = cues.cut_cue(ctx.conn, ctx.require_actor(), args.list_id, args.number)
    return Result(cue, f"Cue {cue['number']} ({cue['label']}) cut.")


def _sheet(ctx: Context, args: argparse.Namespace) -> Result:
    sheet = cues.cue_sheet(ctx.conn, args.list_id)
    cue_list = sheet["list"]
    lines = [
        f"{cue_list['production_code']} {cue_list['department']} cues"
        f" - {cue_list['name']} ({cue_list['status']}, revision {cue_list['revision']})",
        table(
            sheet["cues"],
            [
                ("number", "Cue"),
                ("anchor", "Anchor"),
                ("label", "Label"),
                ("trigger_kind", "Trigger"),
                ("follow_seconds", "Follow"),
                ("timecode", "Timecode"),
                ("fade_seconds", "Fade"),
                ("warn_seconds", "Warn"),
            ],
        ),
        f"Cues: {sheet['cue_count']} (manual {sheet['manual_cues']},"
        f" auto-follow {sheet['auto_follow_cues']}, timecode {sheet['timecode_cues']})",
        f"Gaps: {', '.join(str(gap) for gap in sheet['gaps']) or 'none'}",
        f"Unanchored: {', '.join(sheet['unanchored']) or 'none'}",
        f"Total fade: {sheet['total_fade_seconds']}s;"
        f" longest auto chain: {sheet['longest_auto_chain_seconds']}s",
    ]
    return Result(sheet, "\n".join(lines))


def _renumber(ctx: Context, args: argparse.Namespace) -> Result:
    result = cues.renumber_cues(
        ctx.conn, ctx.require_actor(), args.list_id, start=args.start, step=args.step
    )
    text = table(result["renumbered"], [("from", "From"), ("to", "To")])
    return Result(result, text)


def _execute(ctx: Context, args: argparse.Namespace) -> Result:
    execution = cues.record_execution(
        ctx.conn,
        ctx.require_actor(),
        performance_id=args.performance_id,
        list_id=args.list_id,
        number=args.number,
        executed_at=args.executed_at,
        result=args.result,
        called_by=args.called_by,
        note=args.note,
    )
    return Result(
        execution,
        f"{execution['department']} cue {execution['number']}: {execution['result']}"
        f" at {execution['executed_at']}.",
    )


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = cues.execution_report(ctx.conn, args.performance_id)
    totals = report["totals"]
    lines = [
        f"Performance {report['performance_id']} ({report['production_code']}) calling",
        table(
            report["lists"],
            [
                ("department", "Department"),
                ("name", "List"),
                ("active_cues", "Cues"),
                ("recorded", "Recorded"),
                ("go_count", "GO"),
                ("late_count", "Late"),
                ("missed_count", "Missed"),
                ("held_count", "Held"),
                ("unrecorded", "Unrecorded"),
            ],
        ),
        f"Accuracy: {format_bp(int(totals['accuracy_bp']))}"
        f" ({totals['go_count']}/{totals['recorded']} clean GOs)",
    ]
    if report["problems"]:
        lines.append("Problems:")
        lines.append(
            table(
                report["problems"],
                [
                    ("department", "Department"),
                    ("number", "Cue"),
                    ("label", "Label"),
                    ("result", "Result"),
                    ("note", "Note"),
                ],
            )
        )
    return Result(report, "\n".join(lines))
