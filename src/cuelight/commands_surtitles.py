"""CLI commands for surtitles, captions, boards and show runs."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import surtitles
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _script_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["locked"] = row["locked_revision"] or "-"
        item["revision_total"] = row["revisions"]["total"]
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Script"),
            ("language", "Lang"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("revision_total", "Revisions"),
            ("locked", "Locked"),
        ],
    )


def _revision_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("script_code", "Script"),
            ("revision_number", "Rev"),
            ("status", "Status"),
            ("cues", "Cues"),
            ("over_speed_cues", "Fast"),
            ("avg_chars_per_second", "Avg cps"),
            ("reviewer_code", "Reviewer"),
        ],
    )


def _cue_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["scene"] = (
            f"{row['act_number']}.{row['scene_number']}"
            if row.get("act_number") is not None
            else "-"
        )
        item["fast"] = "FAST" if row["over_speed"] else ""
        shown.append(item)
    return table(
        shown,
        [
            ("sequence", "#"),
            ("offset_seconds", "Offset"),
            ("duration_seconds", "Secs"),
            ("scene", "Scene"),
            ("speaker", "Speaker"),
            ("chars_per_second", "cps"),
            ("fast", ""),
            ("text", "Text"),
        ],
    )


def _translation_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["fee"] = format_cents(int(row["fee_cents"]))
        item["late_flag"] = "LATE" if row["late"] else ""
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("script_code", "Script"),
            ("revision_number", "Rev"),
            ("translator_code", "Translator"),
            ("fee", "Fee"),
            ("deadline_on", "Deadline"),
            ("status", "Status"),
            ("late_flag", ""),
        ],
    )


def _board_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["capacity"] = f"{row['lines']}x{row['chars_per_line']}"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Board"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("stage_code", "Stage"),
            ("capacity", "Lines x chars"),
            ("status", "Status"),
        ],
    )


def _assignment_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("performance_id", "Perf"),
            ("performance_starts_at", "Starts"),
            ("script_code", "Script"),
            ("language", "Lang"),
            ("revision_number", "Rev"),
            ("board_code", "Board"),
            ("operator_code", "Operator"),
            ("status", "Status"),
        ],
    )


def _run_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["progress"] = f"{row['cues_advanced']}/{row['total_cues']}"
        shown.append(item)
    return table(
        shown,
        [
            ("id", "Run"),
            ("performance_id", "Perf"),
            ("script_code", "Script"),
            ("operator_code", "Operator"),
            ("started_at", "Started"),
            ("progress", "Cues"),
            ("incidents", "Incidents"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``surtitle`` command group."""
    group = add_group(subparsers, "surtitle", "Surtitles, captions, boards and operators")

    script = add_command(group, "script-add", "Open a surtitle/caption script", _script_add)
    script.add_argument("production")
    script.add_argument("code")
    script.add_argument("language")
    script.add_argument("--kind", choices=surtitles.SCRIPT_KINDS, default="surtitle")
    script.add_argument("--title", default="")

    scripts = add_command(group, "scripts", "List scripts", _script_list)
    scripts.add_argument("production")
    scripts.add_argument("--status", choices=surtitles.SCRIPT_STATUSES)
    scripts.add_argument("--kind", choices=surtitles.SCRIPT_KINDS)

    show = add_command(group, "script", "Show one script", _script_show)
    show.add_argument("production")
    show.add_argument("code")

    archive = add_command(group, "script-archive", "Archive a script", _script_archive)
    archive.add_argument("production")
    archive.add_argument("code")

    revision = add_command(group, "revision-add", "Start a draft revision", _revision_add)
    revision.add_argument("production")
    revision.add_argument("code")
    revision.add_argument("--notes", default="")
    revision.add_argument("--copy-from", type=int)

    revisions = add_command(group, "revisions", "List revisions", _revision_list)
    revisions.add_argument("production")
    revisions.add_argument("code")

    status = add_command(
        group, "revision-status", "Review/approve/lock a revision", _revision_status
    )
    status.add_argument("production")
    status.add_argument("code")
    status.add_argument("revision", type=int)
    status.add_argument("status", choices=surtitles.REVISION_STATUSES)
    status.add_argument("--on", required=True)
    status.add_argument("--reviewer", default="")

    cue = add_command(group, "cue-add", "Add a cue line", _cue_add)
    cue.add_argument("production")
    cue.add_argument("code")
    cue.add_argument("revision", type=int)
    cue.add_argument("sequence", type=int)
    cue.add_argument("text")
    cue.add_argument("--offset", type=int, default=0)
    cue.add_argument("--duration", type=int, default=4)
    cue.add_argument("--act", type=int)
    cue.add_argument("--scene", type=int)
    cue.add_argument("--speaker", default="")

    cues = add_command(group, "cues", "List cue lines", _cue_list)
    cues.add_argument("production")
    cues.add_argument("code")
    cues.add_argument("revision", type=int)
    cues.add_argument("--over-speed", action="store_true")

    remove = add_command(group, "cue-remove", "Remove a cue line", _cue_remove)
    remove.add_argument("production")
    remove.add_argument("code")
    remove.add_argument("revision", type=int)
    remove.add_argument("sequence", type=int)

    translate = add_command(
        group, "translate-assign", "Commission a translation", _translation_assign
    )
    translate.add_argument("production")
    translate.add_argument("code")
    translate.add_argument("revision", type=int)
    translate.add_argument("translator")
    translate.add_argument("fee", help="fee like 450 or 450.00")
    translate.add_argument("deadline")

    translations = add_command(group, "translations", "List translations", _translation_list)
    translations.add_argument("--production")
    translations.add_argument("--status", choices=surtitles.TRANSLATION_STATUSES)

    deliver = add_command(
        group, "translate-deliver", "Record translation delivery", _translation_deliver
    )
    deliver.add_argument("translation_id", type=int)
    deliver.add_argument("delivered_on")

    accept = add_command(
        group, "translate-accept", "Accept a delivered translation", _translation_accept
    )
    accept.add_argument("translation_id", type=int)
    accept.add_argument("accepted_by")

    cancel_t = add_command(group, "translate-cancel", "Cancel a translation", _translation_cancel)
    cancel_t.add_argument("translation_id", type=int)

    board = add_command(group, "board-add", "Register display hardware", _board_add)
    board.add_argument("venue")
    board.add_argument("code")
    board.add_argument("name")
    board.add_argument("--kind", choices=surtitles.BOARD_KINDS, default="led")
    board.add_argument("--lines", type=int, default=2)
    board.add_argument("--chars", type=int, default=42)
    board.add_argument("--stage", default="")

    boards = add_command(group, "boards", "List boards at a venue", _board_list)
    boards.add_argument("venue")
    boards.add_argument("--status", choices=surtitles.BOARD_STATUSES)

    board_status = add_command(group, "board-status", "Set board status", _board_status)
    board_status.add_argument("venue")
    board_status.add_argument("code")
    board_status.add_argument("status", choices=surtitles.BOARD_STATUSES)

    check = add_command(group, "board-check", "Check cues fit a board", _board_check)
    check.add_argument("venue")
    check.add_argument("board")
    check.add_argument("production")
    check.add_argument("code")
    check.add_argument("revision", type=int)

    assign = add_command(group, "assign", "Assign script/board/operator to a performance", _assign)
    assign.add_argument("performance_id", type=int)
    assign.add_argument("production")
    assign.add_argument("code")
    assign.add_argument("revision", type=int)
    assign.add_argument("venue")
    assign.add_argument("board")
    assign.add_argument("operator")

    assignments = add_command(group, "assignments", "List assignments", _assignment_list)
    assignments.add_argument("--performance-id", type=int)
    assignments.add_argument("--status", choices=surtitles.ASSIGNMENT_STATUSES)

    cancel_a = add_command(group, "assignment-cancel", "Cancel an assignment", _assignment_cancel)
    cancel_a.add_argument("assignment_id", type=int)
    cancel_a.add_argument("reason")

    start = add_command(group, "run-start", "Start operating a performance", _run_start)
    start.add_argument("assignment_id", type=int)
    start.add_argument("started_at")

    advance = add_command(group, "run-advance", "Record cues advanced", _run_advance)
    advance.add_argument("run_id", type=int)
    advance.add_argument("cues_advanced", type=int)

    incident = add_command(group, "run-incident", "Log a show incident", _run_incident)
    incident.add_argument("run_id", type=int)
    incident.add_argument("kind", choices=surtitles.INCIDENT_KINDS)
    incident.add_argument("detail")
    incident.add_argument("--severity", choices=surtitles.SEVERITIES, default="minor")
    incident.add_argument("--at-offset", type=int, default=0)
    incident.add_argument("--resolved", action="store_true")

    finish = add_command(group, "run-finish", "Finish a run", _run_finish)
    finish.add_argument("run_id", type=int)
    finish.add_argument("ended_at")
    finish.add_argument("--status", choices=("completed", "abandoned"), default="completed")
    finish.add_argument("--note", default="")

    runs = add_command(group, "runs", "List runs", _run_list)
    runs.add_argument("--status", choices=surtitles.RUN_STATUSES)

    readiness = add_command(group, "readiness", "Upcoming readiness report", _readiness)
    readiness.add_argument("--as-of", required=True)
    readiness.add_argument("--days", type=int, default=14)

    coverage = add_command(group, "coverage", "Script coverage report", _coverage)
    coverage.add_argument("production")

    fees = add_command(group, "fees", "Translation fees report", _fees)
    fees.add_argument("--production")

    add_command(group, "incidents", "Incident totals report", _incidents)


def _script_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.add_script(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        language=args.language,
        kind=args.kind,
        title=args.title,
    )
    return Result(
        data,
        f"Script {data['code']} ({data['language']} {data['kind']})"
        f" opened for {data['production_code']}.",
    )


def _script_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = surtitles.list_scripts(ctx.conn, args.production, status=args.status, kind=args.kind)
    return Result(rows, _script_table(rows))


def _script_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.get_script(ctx.conn, args.production, args.code)
    return Result(data, _script_table([data]))


def _script_archive(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.archive_script(ctx.conn, ctx.require_actor(), args.production, args.code)
    return Result(data, f"Script {data['code']} archived.")


def _revision_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.add_revision(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        notes=args.notes,
        copy_from=args.copy_from,
    )
    return Result(
        data,
        f"Revision {data['revision_number']} of {data['script_code']} drafted"
        f" with {data['cues']} cue(s).",
    )


def _revision_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = surtitles.list_revisions(ctx.conn, args.production, args.code)
    return Result(rows, _revision_table(rows))


def _revision_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.set_revision_status(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.revision,
        args.status,
        on=args.on,
        reviewer=args.reviewer,
    )
    return Result(data, f"Revision {data['revision_number']} is now {data['status']}.")


def _cue_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.add_cue(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.revision,
        sequence=args.sequence,
        text=args.text,
        offset_seconds=args.offset,
        duration_seconds=args.duration,
        act_number=args.act,
        scene_number=args.scene,
        speaker=args.speaker,
    )
    flag = " (over reading speed)" if data["over_speed"] else ""
    return Result(data, f"Cue {data['sequence']} added at {data['chars_per_second']} cps{flag}.")


def _cue_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = surtitles.list_cues(
        ctx.conn, args.production, args.code, args.revision, over_speed_only=args.over_speed
    )
    return Result(rows, _cue_table(rows))


def _cue_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.remove_cue(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.revision, args.sequence
    )
    return Result(data, f"Cue {data['removed']} removed from revision {data['revision']}.")


def _translation_assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.assign_translation(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.revision,
        translator=args.translator,
        fee_cents=parse_cents(args.fee, "fee"),
        deadline_on=args.deadline,
    )
    return Result(
        data,
        f"Translation {data['id']} assigned to {data['translator_code']}"
        f" for {format_cents(int(data['fee_cents']))}, due {data['deadline_on']}.",
    )


def _translation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = surtitles.list_translations(ctx.conn, args.production, status=args.status)
    return Result(rows, _translation_table(rows))


def _translation_deliver(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.deliver_translation(
        ctx.conn, ctx.require_actor(), args.translation_id, delivered_on=args.delivered_on
    )
    late = " (late)" if data["late"] else ""
    return Result(data, f"Translation {data['id']} delivered {data['delivered_on']}{late}.")


def _translation_accept(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.accept_translation(
        ctx.conn, ctx.require_actor(), args.translation_id, accepted_by=args.accepted_by
    )
    return Result(data, f"Translation {data['id']} accepted by {data['accepted_by_code']}.")


def _translation_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.cancel_translation(ctx.conn, ctx.require_actor(), args.translation_id)
    return Result(data, f"Translation {data['id']} cancelled.")


def _board_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.add_board(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        code=args.code,
        name=args.name,
        kind=args.kind,
        lines=args.lines,
        chars_per_line=args.chars,
        stage_code=args.stage,
    )
    return Result(
        data,
        f"Board {data['code']} ({data['lines']}x{data['chars_per_line']})"
        f" registered at {data['venue_code']}.",
    )


def _board_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = surtitles.list_boards(ctx.conn, args.venue, status=args.status)
    return Result(rows, _board_table(rows))


def _board_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.set_board_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, args.status
    )
    return Result(data, f"Board {data['code']} is now {data['status']}.")


def _board_check(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.board_check(
        ctx.conn, args.venue, args.board, args.production, args.code, args.revision
    )
    if data["fits"]:
        text = f"All {data['cues']} cue(s) fit board {data['board_code']}."
    else:
        text = (
            f"{data['overflow_cues']} of {data['cues']} cue(s) overflow"
            f" board {data['board_code']}:\n"
            + table(
                data["overflow"],
                [("sequence", "#"), ("lines_needed", "Lines"), ("text", "Text")],
            )
        )
    return Result(data, text, exit_code=0 if data["fits"] else 1)


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.assign_performance(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        args.production,
        args.code,
        args.revision,
        venue_code=args.venue,
        board_code=args.board,
        operator=args.operator,
    )
    return Result(
        data,
        f"Assignment {data['id']}: {data['language']} {data['kind']} revision"
        f" {data['revision_number']} on board {data['board_code']},"
        f" operator {data['operator_code']}.",
    )


def _assignment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = surtitles.list_assignments(
        ctx.conn, performance_id=args.performance_id, status=args.status
    )
    return Result(rows, _assignment_table(rows))


def _assignment_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.cancel_assignment(
        ctx.conn, ctx.require_actor(), args.assignment_id, reason=args.reason
    )
    return Result(data, f"Assignment {data['id']} cancelled.")


def _run_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.start_run(
        ctx.conn, ctx.require_actor(), args.assignment_id, started_at=args.started_at
    )
    return Result(data, f"Run {data['id']} started for performance #{data['performance_id']}.")


def _run_advance(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.advance_run(
        ctx.conn, ctx.require_actor(), args.run_id, cues_advanced=args.cues_advanced
    )
    return Result(
        data,
        f"Run {data['id']} at cue {data['cues_advanced']}/{data['total_cues']}"
        f" ({data['completion_percent']}%).",
    )


def _run_incident(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.add_incident(
        ctx.conn,
        ctx.require_actor(),
        args.run_id,
        kind=args.kind,
        detail=args.detail,
        severity=args.severity,
        at_offset_seconds=args.at_offset,
        resolved=args.resolved,
    )
    return Result(data, f"Incident {data['id']} ({data['kind']}, {data['severity']}) logged.")


def _run_finish(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.finish_run(
        ctx.conn,
        ctx.require_actor(),
        args.run_id,
        ended_at=args.ended_at,
        status=args.status,
        note=args.note,
    )
    return Result(
        data,
        f"Run {data['id']} {data['status']} at {data['cues_advanced']}/"
        f"{data['total_cues']} cues with {data['incidents']} incident(s).",
    )


def _run_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = surtitles.list_runs(ctx.conn, status=args.status)
    return Result(rows, _run_table(rows))


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.readiness_report(ctx.conn, as_of=args.as_of, days=args.days)
    lines = [
        f"{data['ready']} of {data['performances_checked']} performance(s) ready"
        f" in the next {data['days']} day(s)."
    ]
    if data["problems"]:
        shown = []
        for problem in data["problems"]:
            item = dict(problem)
            item["missing_text"] = ", ".join(problem["missing"])
            shown.append(item)
        lines.append(
            table(
                shown,
                [
                    ("performance_id", "Perf"),
                    ("production_code", "Production"),
                    ("starts_at", "Starts"),
                    ("script_code", "Script"),
                    ("missing_text", "Missing"),
                ],
            )
        )
    return Result(data, "\n".join(lines), exit_code=1 if data["not_ready"] else 0)


def _coverage(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.coverage_report(ctx.conn, args.production)
    text = (
        f"{data['production_code']}: {data['locked_scripts']} locked script(s),"
        f" languages {', '.join(data['languages']) or '-'}.\n"
        + table(
            data["scripts"],
            [
                ("script_code", "Script"),
                ("language", "Lang"),
                ("kind", "Kind"),
                ("revision_status", "Revision"),
                ("cues", "Cues"),
                ("over_speed_cues", "Fast"),
                ("runtime_coverage_percent", "Runtime %"),
            ],
        )
    )
    return Result(data, text)


def _fees(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.fees_report(ctx.conn, args.production)
    text = (
        f"{data['translations']} translation(s): accepted"
        f" {format_cents(int(data['accepted_fee_cents']))}, outstanding"
        f" {format_cents(int(data['outstanding_fee_cents']))},"
        f" {data['late_deliveries']} late.\n"
        + table(
            data["by_translator"],
            [
                ("translator_code", "Translator"),
                ("assignments", "Jobs"),
                ("fee_cents", "Fee cents"),
                ("late", "Late"),
                ("accepted", "Accepted"),
            ],
        )
    )
    return Result(data, text)


def _incidents(ctx: Context, args: argparse.Namespace) -> Result:
    data = surtitles.incident_report(ctx.conn)
    kinds = ", ".join(f"{kind} {count}" for kind, count in sorted(data["by_kind"].items()))
    return Result(
        data,
        f"{data['incidents']} incident(s) across {data['runs']} run(s),"
        f" {data['unresolved']} unresolved. {kinds or 'No incidents yet.'}",
    )
