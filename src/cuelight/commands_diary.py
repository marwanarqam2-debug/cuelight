"""CLI commands for the stage diary: holds, options and blackouts."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import diary
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table


def _hold_text(hold: dict[str, Any]) -> str:
    shown = dict(hold)
    shown["production"] = hold["production_code"] or "(house)"
    text = key_values(
        shown,
        [
            ("id", "Hold"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("kind", "Kind"),
            ("production", "Production"),
            ("title", "Title"),
            ("starts_at", "From"),
            ("ends_at", "To"),
            ("hours", "Hours"),
            ("status", "Status"),
            ("option_rank", "Option rank"),
            ("expires_at", "Option expires"),
        ],
    )
    waiting = hold.get("first_refusal") or []
    if waiting:
        lines = ["First refusal on the freed time:"]
        for entry in waiting:
            lines.append(
                f"  #{entry['id']} {entry['kind']}"
                f" {entry['production_code'] or '(house)'}"
                f" (rank {entry['option_rank']})"
                f" {entry['starts_at']}..{entry['ends_at']}"
            )
        text += "\n" + "\n".join(lines)
    return text


def _hold_add(ctx: Context, args: argparse.Namespace) -> Result:
    hold = diary.add_hold(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        kind=args.kind,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        production_code=args.production,
        title=args.title,
        status=args.status,
        option_rank=args.rank,
        expires_at=args.expires,
        notes=args.notes,
    )
    return Result(hold, _hold_text(hold))


def _hold_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = diary.list_holds(
        ctx.conn,
        venue_code=args.venue,
        stage_code=args.stage,
        production_code=args.production,
        status=args.status,
        since=args.since,
        until=args.until,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Hold"),
                ("venue_code", "Venue"),
                ("stage_code", "Stage"),
                ("kind", "Kind"),
                ("production_code", "Production"),
                ("starts_at", "From"),
                ("ends_at", "To"),
                ("status", "Status"),
                ("option_rank", "Rank"),
            ],
        ),
    )


def _hold_show(ctx: Context, args: argparse.Namespace) -> Result:
    hold = diary.get_hold(ctx.conn, args.hold)
    clashes = diary.hold_clashes(ctx.conn, hold)
    text = _hold_text(hold)
    if clashes:
        text += "\nClashes with:\n" + table(
            clashes,
            [
                ("type", "Type"),
                ("id", "ID"),
                ("kind", "Kind"),
                ("production_code", "Production"),
                ("starts_at", "From"),
                ("ends_at", "To"),
            ],
        )
    return Result({**hold, "clashes": clashes}, text)


def _hold_status(status: str) -> Any:
    def handler(ctx: Context, args: argparse.Namespace) -> Result:
        hold = diary.set_hold_status(ctx.conn, ctx.require_actor(), args.hold, status=status)
        return Result(hold, _hold_text(hold))

    return handler


def _sweep(ctx: Context, args: argparse.Namespace) -> Result:
    rows = diary.sweep_expired(ctx.conn, ctx.require_actor(), as_of=args.as_of)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Hold"),
                ("stage_code", "Stage"),
                ("kind", "Kind"),
                ("production_code", "Production"),
                ("expires_at", "Expired"),
            ],
        ),
    )


def _timeline(ctx: Context, args: argparse.Namespace) -> Result:
    report = diary.timeline(ctx.conn, args.venue, args.stage, since=args.since, until=args.until)
    lines = [
        f"Diary for {report['venue_code']}/{report['stage_code']}"
        f" {report['since']}..{report['until']}:"
    ]
    for entry in report["entries"]:
        lines.append(
            f"  {entry['starts_at']}..{entry['ends_at']}"
            f" [{entry['type']}/{entry['kind']}/{entry['status']}]"
            f" {entry['production_code'] or '(house)'}"
            + (f" -- {entry['title']}" if entry["title"] else "")
        )
    return Result(report, "\n".join(lines))


def _contention(ctx: Context, args: argparse.Namespace) -> Result:
    rows = diary.contention(ctx.conn, venue_code=args.venue)
    lines = ["Contended diary entries:"]
    for row in rows:
        detail = []
        if row["clashes"]:
            detail.append(f"{len(row['clashes'])} clash(es)")
        if row["rival_options"]:
            rivals = ", ".join(f"#{rival}" for rival in row["rival_options"])
            detail.append(f"rival options {rivals}")
        lines.append(
            f"  #{row['hold_id']} {row['venue_code']}/{row['stage_code']}"
            f" {row['kind']} {row['production_code'] or '(house)'}"
            f" [{row['status']}] {row['starts_at']}..{row['ends_at']}:"
            f" {'; '.join(detail)}"
        )
    if not rows:
        lines.append("  (none)")
    return Result(rows, "\n".join(lines))


def _utilisation(ctx: Context, args: argparse.Namespace) -> Result:
    report = diary.utilisation(ctx.conn, args.venue, args.stage, since=args.since, until=args.until)
    lines = [
        f"Diary utilisation {report['venue_code']}/{report['stage_code']}"
        f" {report['since']}..{report['until']}:"
        f" {report['booked_hours']} of {report['period_hours']} hours"
        f" confirmed ({report['booked_pct']}%),"
        f" {report['confirmed_holds']} hold(s),"
        f" {report['performances']} performance(s)"
    ]
    for kind, hours in sorted(report["by_kind"].items()):
        lines.append(f"  {kind}: {hours} hours")
    return Result(report, "\n".join(lines))


def register(subparsers: Any) -> None:
    """Register the ``diary`` command group."""
    group = add_group(subparsers, "diary", "Stage diary holds, options and blackouts")

    hold_add = add_command(group, "hold-add", "Pencil/hold/confirm stage time", _hold_add)
    hold_add.add_argument("venue")
    hold_add.add_argument("stage")
    hold_add.add_argument("kind", choices=diary.HOLD_KINDS)
    hold_add.add_argument("starts_at")
    hold_add.add_argument("ends_at")
    hold_add.add_argument("--production")
    hold_add.add_argument("--title", default="")
    hold_add.add_argument(
        "--status", choices=("pencilled", "held", "confirmed"), default="pencilled"
    )
    hold_add.add_argument("--rank", type=int, default=1)
    hold_add.add_argument("--expires")
    hold_add.add_argument("--notes", default="")

    hold_list = add_command(group, "hold-list", "List diary holds", _hold_list)
    hold_list.add_argument("--venue")
    hold_list.add_argument("--stage")
    hold_list.add_argument("--production")
    hold_list.add_argument("--status", choices=diary.HOLD_STATUSES)
    hold_list.add_argument("--since")
    hold_list.add_argument("--until")

    hold_show = add_command(group, "hold-show", "Show a hold and its clashes", _hold_show)
    hold_show.add_argument("hold", type=int)

    for name, help_text, status in (
        ("hold-hold", "Strengthen a pencil to a hold", "held"),
        ("hold-confirm", "Confirm a hold (diary must be clear)", "confirmed"),
        ("hold-release", "Release a hold, naming first refusal", "released"),
        ("hold-cancel", "Cancel a hold", "cancelled"),
    ):
        command = add_command(group, name, help_text, _hold_status(status))
        command.add_argument("hold", type=int)

    sweep = add_command(group, "sweep-expired", "Expire lapsed options", _sweep)
    sweep.add_argument("as_of")

    timeline = add_command(group, "timeline", "Merged stage diary", _timeline)
    timeline.add_argument("venue")
    timeline.add_argument("stage")
    timeline.add_argument("since")
    timeline.add_argument("until")

    contention = add_command(group, "contention", "Contended diary entries", _contention)
    contention.add_argument("--venue")

    utilisation = add_command(group, "utilisation", "Confirmed diary hours", _utilisation)
    utilisation.add_argument("venue")
    utilisation.add_argument("stage")
    utilisation.add_argument("since")
    utilisation.add_argument("until")
