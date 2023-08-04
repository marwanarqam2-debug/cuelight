"""CLI commands for sound, wireless packs and RF coordination."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import sound
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents


def _pack_text(pack: dict[str, Any]) -> str:
    return key_values(
        pack,
        [
            ("code", "Pack"),
            ("serial", "Serial"),
            ("venue_code", "Venue"),
            ("band", "Band"),
            ("freq_min_khz", "Range low (kHz)"),
            ("freq_max_khz", "Range high (kHz)"),
            ("hire_cents_per_week", "Hire (cents/week)"),
            ("status", "Status"),
            ("assigned_channel", "Assigned channel"),
            ("assigned_production", "Assigned production"),
        ],
    )


def _channel_text(channel: dict[str, Any]) -> str:
    return key_values(
        channel,
        [
            ("code", "Channel"),
            ("channel_number", "Desk number"),
            ("label", "Label"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("person_code", "Wearer"),
            ("role_code", "Role"),
            ("pack_code", "Pack"),
            ("pack_venue_code", "Pack venue"),
            ("frequency_khz", "Frequency (kHz)"),
            ("open_faults", "Open faults"),
            ("checks", "Soundchecks"),
            ("planned_handoffs", "Planned handoffs"),
        ],
    )


def _pack_add(ctx: Context, args: argparse.Namespace) -> Result:
    pack = sound.add_pack(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        serial=args.serial,
        band=args.band,
        freq_min_khz=args.freq_min,
        freq_max_khz=args.freq_max,
        hire_cents_per_week=args.hire_cents,
    )
    return Result(pack, _pack_text(pack))


def _pack_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sound.list_packs(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("venue_code", "Venue"),
                ("code", "Pack"),
                ("band", "Band"),
                ("freq_min_khz", "Low"),
                ("freq_max_khz", "High"),
                ("status", "Status"),
                ("assigned_channel", "Channel"),
                ("assigned_production", "Production"),
            ],
        ),
    )


def _pack_status(ctx: Context, args: argparse.Namespace) -> Result:
    pack = sound.set_pack_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, status=args.status
    )
    return Result(pack, _pack_text(pack))


def _channel_add(ctx: Context, args: argparse.Namespace) -> Result:
    channel = sound.add_channel(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        code=args.code,
        channel_number=args.number,
        label=args.label,
        kind=args.kind,
        person_code=args.person,
        role_code=args.role,
        venue_code=args.venue,
        pack_code=args.pack,
        frequency_khz=args.frequency,
        notes=args.notes,
    )
    return Result(channel, _channel_text(channel))


def _channel_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sound.list_channels(
        ctx.conn, production_code=args.production, status=args.status, kind=args.kind
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("production_code", "Production"),
                ("channel_number", "Desk"),
                ("code", "Channel"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("person_code", "Wearer"),
                ("pack_code", "Pack"),
                ("frequency_khz", "kHz"),
            ],
        ),
    )


def _channel_show(ctx: Context, args: argparse.Namespace) -> Result:
    channel = sound.get_channel(ctx.conn, args.production, args.code)
    handoffs = [
        h
        for h in sound.list_handoffs(ctx.conn, production_code=args.production)
        if h["channel_code"] == channel["code"]
    ]
    text = _channel_text(channel)
    if handoffs:
        text += "\n\n" + table(
            handoffs,
            [
                ("id", "Handoff"),
                ("show_minute", "Minute"),
                ("from_person_code", "From"),
                ("to_person_code", "To"),
                ("cue_reference", "Cue"),
                ("status", "Status"),
            ],
        )
    return Result({**channel, "handoff_list": handoffs}, text)


def _channel_status(ctx: Context, args: argparse.Namespace) -> Result:
    channel = sound.set_channel_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, status=args.status
    )
    return Result(channel, _channel_text(channel))


def _channel_retune(ctx: Context, args: argparse.Namespace) -> Result:
    channel = sound.retune_channel(
        ctx.conn, ctx.require_actor(), args.production, args.code, frequency_khz=args.frequency
    )
    return Result(channel, _channel_text(channel))


def _channel_swap_pack(ctx: Context, args: argparse.Namespace) -> Result:
    channel = sound.swap_pack(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        venue_code=args.venue,
        pack_code=args.pack,
    )
    return Result(channel, _channel_text(channel))


def _check_record(ctx: Context, args: argparse.Namespace) -> Result:
    check = sound.record_check(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.channel,
        performance_id=args.performance,
        checked_by_code=args.checked_by,
        checked_at=args.checked_at,
        result=args.result,
        battery_percent=args.battery,
        rf_dbm=args.rf_dbm,
        notes=args.notes,
    )
    return Result(
        check,
        key_values(
            check,
            [
                ("id", "Check"),
                ("production_code", "Production"),
                ("channel_code", "Channel"),
                ("performance_id", "Performance"),
                ("checked_by_code", "Checked by"),
                ("checked_at", "Checked at"),
                ("result", "Result"),
                ("battery_percent", "Battery %"),
                ("rf_dbm", "RF dBm"),
            ],
        ),
    )


def _check_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sound.list_checks(
        ctx.conn,
        production_code=args.production,
        performance_id=args.performance,
        result=args.result,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Check"),
                ("checked_at", "Checked at"),
                ("channel_code", "Channel"),
                ("performance_id", "Performance"),
                ("result", "Result"),
                ("battery_percent", "Battery %"),
                ("rf_dbm", "RF dBm"),
            ],
        ),
    )


def _handoff_add(ctx: Context, args: argparse.Namespace) -> Result:
    handoff = sound.add_handoff(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.channel,
        from_person_code=args.from_person,
        to_person_code=args.to_person,
        show_minute=args.show_minute,
        cue_reference=args.cue,
        quick_change_seconds=args.quick_change,
    )
    return Result(handoff, _handoff_text(handoff))


def _handoff_text(handoff: dict[str, Any]) -> str:
    return key_values(
        handoff,
        [
            ("id", "Handoff"),
            ("production_code", "Production"),
            ("channel_code", "Channel"),
            ("show_minute", "Show minute"),
            ("from_person_code", "From"),
            ("to_person_code", "To"),
            ("cue_reference", "Cue"),
            ("quick_change_seconds", "Quick change (s)"),
            ("status", "Status"),
        ],
    )


def _handoff_status(ctx: Context, args: argparse.Namespace) -> Result:
    handoff = sound.set_handoff_status(
        ctx.conn, ctx.require_actor(), args.handoff, status=args.status
    )
    return Result(handoff, _handoff_text(handoff))


def _handoff_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sound.list_handoffs(ctx.conn, production_code=args.production, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Handoff"),
                ("channel_code", "Channel"),
                ("show_minute", "Minute"),
                ("from_person_code", "From"),
                ("to_person_code", "To"),
                ("status", "Status"),
            ],
        ),
    )


def _fault_report(ctx: Context, args: argparse.Namespace) -> Result:
    fault = sound.report_fault(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.channel,
        severity=args.severity,
        description=args.description,
        reported_at=args.reported_at,
        performance_id=args.performance,
    )
    return Result(fault, _fault_text(fault))


def _fault_text(fault: dict[str, Any]) -> str:
    return key_values(
        fault,
        [
            ("id", "Fault"),
            ("production_code", "Production"),
            ("channel_code", "Channel"),
            ("severity", "Severity"),
            ("description", "Description"),
            ("reported_at", "Reported"),
            ("resolved_at", "Resolved"),
            ("resolution", "Resolution"),
        ],
    )


def _fault_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    fault = sound.resolve_fault(
        ctx.conn,
        ctx.require_actor(),
        args.fault,
        resolved_at=args.resolved_at,
        resolution=args.resolution,
    )
    return Result(fault, _fault_text(fault))


def _fault_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sound.list_faults(ctx.conn, production_code=args.production, open_only=args.open)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Fault"),
                ("channel_code", "Channel"),
                ("severity", "Severity"),
                ("reported_at", "Reported"),
                ("resolved_at", "Resolved"),
            ],
        ),
    )


def _rf_plan(ctx: Context, args: argparse.Namespace) -> Result:
    plan = sound.rf_plan(ctx.conn, args.production)
    lines = [
        f"RF plan for {plan['production_code']} ({plan['title']}):"
        f" {plan['carrier_count']} carrier(s), minimum spacing"
        f" {plan['min_spacing_khz']} kHz, tightest gap"
        f" {plan['tightest_gap_khz'] if plan['tightest_gap_khz'] is not None else '-'} kHz,"
        f" span {plan['span_khz']} kHz, pack hire"
        f" {format_cents(int(plan['weekly_hire_cents']))}/week"
    ]
    for carrier in plan["carriers"]:
        lines.append(
            f"  {carrier['frequency_khz']} kHz  {carrier['code']}"
            f" [{carrier['status']}] pack {carrier['pack_code']}"
            f" worn by {carrier['person_code'] or '-'}"
        )
    return Result(plan, "\n".join(lines))


def _plot(ctx: Context, args: argparse.Namespace) -> Result:
    plot = sound.channel_plot(ctx.conn, args.production)
    lines = [
        f"Channel plot for {plot['production_code']} ({plot['title']}):"
        f" {len(plot['channels'])} channel(s), {plot['open_faults']} open fault(s),"
        f" {plot['planned_handoffs']} planned handoff(s)"
    ]
    for channel in plot["channels"]:
        lines.append(
            f"  desk {channel['channel_number']:>3}  {channel['code']}"
            f" [{channel['kind']}/{channel['status']}] {channel['label']}"
        )
    return Result(plot, "\n".join(lines))


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    report = sound.readiness(ctx.conn, args.production, performance_id=args.performance)
    verdict = "READY" if report["ready"] else "NOT READY"
    lines = [
        f"Sound readiness for {report['production_code']} performance"
        f" #{report['performance_id']} ({report['performance_starts_at']}): {verdict}"
    ]
    lines.extend(f"  blocker: {blocker}" for blocker in report["blockers"])
    return Result(report, "\n".join(lines), exit_code=0 if report["ready"] else 1)


def register(subparsers: Any) -> None:
    """Register the ``sound`` command group."""
    group = add_group(subparsers, "sound", "Sound channels, wireless packs and RF coordination")

    pack_add = add_command(group, "pack-add", "Register a wireless pack", _pack_add)
    pack_add.add_argument("venue")
    pack_add.add_argument("code")
    pack_add.add_argument("serial")
    pack_add.add_argument("band", choices=sound.PACK_BANDS)
    pack_add.add_argument("freq_min", type=int)
    pack_add.add_argument("freq_max", type=int)
    pack_add.add_argument("--hire-cents", type=int, default=0)

    pack_list = add_command(group, "pack-list", "List wireless packs", _pack_list)
    pack_list.add_argument("--venue")
    pack_list.add_argument("--status", choices=sound.PACK_STATUSES)

    pack_status = add_command(group, "pack-status", "Set a pack's status", _pack_status)
    pack_status.add_argument("venue")
    pack_status.add_argument("code")
    pack_status.add_argument("status", choices=sound.PACK_STATUSES)

    channel_add = add_command(group, "channel-add", "Add a desk channel", _channel_add)
    channel_add.add_argument("production")
    channel_add.add_argument("code")
    channel_add.add_argument("number", type=int)
    channel_add.add_argument("label")
    channel_add.add_argument("kind", choices=sound.CHANNEL_KINDS)
    channel_add.add_argument("--person")
    channel_add.add_argument("--role")
    channel_add.add_argument("--venue")
    channel_add.add_argument("--pack")
    channel_add.add_argument("--frequency", type=int)
    channel_add.add_argument("--notes", default="")

    channel_list = add_command(group, "channel-list", "List desk channels", _channel_list)
    channel_list.add_argument("--production")
    channel_list.add_argument("--status", choices=sound.CHANNEL_STATUSES)
    channel_list.add_argument("--kind", choices=sound.CHANNEL_KINDS)

    channel_show = add_command(group, "channel-show", "Show one channel", _channel_show)
    channel_show.add_argument("production")
    channel_show.add_argument("code")

    channel_status = add_command(
        group, "channel-status", "Patch, take live, fail or retire", _channel_status
    )
    channel_status.add_argument("production")
    channel_status.add_argument("code")
    channel_status.add_argument("status", choices=sound.CHANNEL_STATUSES)

    channel_retune = add_command(
        group, "channel-retune", "Move a wireless carrier", _channel_retune
    )
    channel_retune.add_argument("production")
    channel_retune.add_argument("code")
    channel_retune.add_argument("frequency", type=int)

    channel_swap = add_command(
        group, "channel-swap-pack", "Put a spare pack on", _channel_swap_pack
    )
    channel_swap.add_argument("production")
    channel_swap.add_argument("code")
    channel_swap.add_argument("venue")
    channel_swap.add_argument("pack")

    check_record = add_command(group, "check-record", "Record a soundcheck", _check_record)
    check_record.add_argument("production")
    check_record.add_argument("channel")
    check_record.add_argument("performance", type=int)
    check_record.add_argument("checked_by")
    check_record.add_argument("checked_at")
    check_record.add_argument("result", choices=sound.CHECK_RESULTS)
    check_record.add_argument("--battery", type=int)
    check_record.add_argument("--rf-dbm", type=int)
    check_record.add_argument("--notes", default="")

    check_list = add_command(group, "check-list", "List soundchecks", _check_list)
    check_list.add_argument("--production")
    check_list.add_argument("--performance", type=int)
    check_list.add_argument("--result", choices=sound.CHECK_RESULTS)

    handoff_add = add_command(group, "handoff-add", "Plan a pack handoff", _handoff_add)
    handoff_add.add_argument("production")
    handoff_add.add_argument("channel")
    handoff_add.add_argument("from_person")
    handoff_add.add_argument("to_person")
    handoff_add.add_argument("show_minute", type=int)
    handoff_add.add_argument("--cue", default="")
    handoff_add.add_argument("--quick-change", type=int, default=0)

    handoff_status = add_command(
        group, "handoff-status", "Complete or cancel a handoff", _handoff_status
    )
    handoff_status.add_argument("handoff", type=int)
    handoff_status.add_argument("status", choices=sound.HANDOFF_STATUSES)

    handoff_list = add_command(group, "handoff-list", "List pack handoffs", _handoff_list)
    handoff_list.add_argument("--production")
    handoff_list.add_argument("--status", choices=sound.HANDOFF_STATUSES)

    fault_report = add_command(group, "fault-report", "Open a sound fault", _fault_report)
    fault_report.add_argument("production")
    fault_report.add_argument("channel")
    fault_report.add_argument("severity", choices=sound.FAULT_SEVERITIES)
    fault_report.add_argument("description")
    fault_report.add_argument("reported_at")
    fault_report.add_argument("--performance", type=int)

    fault_resolve = add_command(group, "fault-resolve", "Resolve a sound fault", _fault_resolve)
    fault_resolve.add_argument("fault", type=int)
    fault_resolve.add_argument("resolved_at")
    fault_resolve.add_argument("resolution")

    fault_list = add_command(group, "fault-list", "List sound faults", _fault_list)
    fault_list.add_argument("--production")
    fault_list.add_argument("--open", action="store_true")

    rf_plan = add_command(group, "rf-plan", "A production's RF plan", _rf_plan)
    rf_plan.add_argument("production")

    plot = add_command(group, "plot", "A production's channel plot", _plot)
    plot.add_argument("production")

    readiness = add_command(group, "readiness", "Sound readiness for a performance", _readiness)
    readiness.add_argument("production")
    readiness.add_argument("performance", type=int)
