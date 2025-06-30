"""CLI commands for licensed spectrum and RF coordination."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import rf
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table


def register(subparsers: Any) -> None:
    """Register the ``rf`` command group."""
    group = add_group(subparsers, "rf", "Licensed spectrum and RF coordination")

    licence = add_command(group, "licence-add", "Record a spectrum licence", _licence_add)
    licence.add_argument("code")
    licence.add_argument("holder")
    licence.add_argument("authority")
    licence.add_argument("licence_number")
    licence.add_argument("band_low_khz", type=int)
    licence.add_argument("band_high_khz", type=int)
    licence.add_argument("valid_from_on")
    licence.add_argument("valid_to_on")
    licence.add_argument("max_channels", type=int)
    licence.add_argument("--notes", default="")

    licences = add_command(group, "licences", "List spectrum licences", _licence_list)
    licences.add_argument("--status", choices=rf.LICENCE_STATUSES)

    licence_show = add_command(group, "licence-show", "Show one licence", _licence_show)
    licence_show.add_argument("code")

    licence_status = add_command(
        group, "licence-status", "Suspend/reactivate/revoke a licence", _licence_status
    )
    licence_status.add_argument("code")
    licence_status.add_argument("status", choices=rf.LICENCE_STATUSES)

    channel = add_command(group, "channel-add", "Coordinate a channel in a band", _channel_add)
    channel.add_argument("code")
    channel.add_argument("licence")
    channel.add_argument("frequency_khz", type=int)
    channel.add_argument("--label", default="")

    channels = add_command(group, "channels", "List coordinated channels", _channel_list)
    channels.add_argument("--licence")
    channels.add_argument("--status", choices=rf.CHANNEL_STATUSES)

    channel_show = add_command(group, "channel-show", "Show one channel", _channel_show)
    channel_show.add_argument("code")

    channel_status = add_command(
        group, "channel-status", "Activate/retire a channel", _channel_status
    )
    channel_status.add_argument("code")
    channel_status.add_argument("status", choices=rf.CHANNEL_STATUSES)

    device = add_command(group, "device-add", "Register an RF device", _device_add)
    device.add_argument("code")
    device.add_argument("kind", choices=rf.DEVICE_KINDS)
    device.add_argument("serial")
    device.add_argument("--battery-type", default="")
    device.add_argument("--notes", default="")

    devices = add_command(group, "devices", "List RF devices", _device_list)
    devices.add_argument("--kind", choices=rf.DEVICE_KINDS)
    devices.add_argument("--status", choices=rf.DEVICE_STATUSES)

    device_show = add_command(group, "device-show", "Show one device", _device_show)
    device_show.add_argument("code")

    device_status = add_command(group, "device-status", "Move a device's status", _device_status)
    device_status.add_argument("code")
    device_status.add_argument("status", choices=rf.DEVICE_STATUSES)

    assign = add_command(group, "assign", "Assign a device on a channel", _assign)
    assign.add_argument("code")
    assign.add_argument("device")
    assign.add_argument("channel")
    assign.add_argument("production")
    assign.add_argument("wearer")
    assign.add_argument("starts_at")
    assign.add_argument("ends_at")
    assign.add_argument("--role-label", default="")

    assignments = add_command(group, "assignments", "List RF assignments", _assignment_list)
    assignments.add_argument("--device")
    assignments.add_argument("--channel")
    assignments.add_argument("--production")
    assignments.add_argument("--status", choices=rf.ASSIGNMENT_STATUSES)

    assignment_show = add_command(group, "assignment-show", "Show one assignment", _assignment_show)
    assignment_show.add_argument("code")

    cancel = add_command(group, "assignment-cancel", "Cancel an assignment", _cancel)
    cancel.add_argument("code")
    cancel.add_argument("--reason", default="")

    complete = add_command(group, "assignment-complete", "Complete an assignment", _complete)
    complete.add_argument("code")
    complete.add_argument("at")

    no_show = add_command(group, "no-show", "Mark an assignment no-show", _no_show)
    no_show.add_argument("code")
    no_show.add_argument("at")

    incident = add_command(group, "incident-add", "Log interference", _incident_add)
    incident.add_argument("code")
    incident.add_argument("channel")
    incident.add_argument("severity", choices=rf.INCIDENT_SEVERITIES)
    incident.add_argument("description")
    incident.add_argument("reported_at")
    incident.add_argument("--assignment")

    incidents = add_command(group, "incidents", "List interference incidents", _incident_list)
    incidents.add_argument("--channel")
    incidents.add_argument("--status", choices=rf.INCIDENT_STATUSES)
    incidents.add_argument("--severity", choices=rf.INCIDENT_SEVERITIES)

    incident_show = add_command(group, "incident-show", "Show one incident", _incident_show)
    incident_show.add_argument("code")

    investigate = add_command(
        group, "incident-investigate", "Investigate an incident", _investigate
    )
    investigate.add_argument("code")

    resolve = add_command(group, "incident-resolve", "Resolve an incident", _resolve)
    resolve.add_argument("code")
    resolve.add_argument("resolution")
    resolve.add_argument("at")

    expiry = add_command(group, "expiry-report", "Licence expiries", _expiry_report)
    expiry.add_argument("as_of")
    expiry.add_argument("--within-days", type=int, default=30)

    plan = add_command(group, "channel-plan", "A production's carriers for a date", _channel_plan)
    plan.add_argument("production")
    plan.add_argument("on")

    utilisation = add_command(
        group, "utilisation-report", "Licence load against its cap", _utilisation_report
    )
    utilisation.add_argument("from_on")
    utilisation.add_argument("to_on")

    digest = add_command(group, "digest", "Licensed-spectrum digest", _digest)
    digest.add_argument("as_of")


def _licence_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Licence"),
            ("holder", "Holder"),
            ("authority", "Authority"),
            ("licence_number", "Number"),
            ("band_low", "Band low"),
            ("band_high", "Band high"),
            ("valid_from_on", "From"),
            ("valid_to_on", "To"),
            ("max_channels", "Max chan"),
            ("active_channels", "Active"),
            ("status", "Status"),
        ],
    )


def _licence_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.add_licence(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        holder=args.holder,
        authority=args.authority,
        licence_number=args.licence_number,
        band_low_khz=args.band_low_khz,
        band_high_khz=args.band_high_khz,
        valid_from_on=args.valid_from_on,
        valid_to_on=args.valid_to_on,
        max_channels=args.max_channels,
        notes=args.notes,
    )
    return Result(
        data,
        f"RF licence {data['code']} ({data['holder']}):"
        f" {data['band_low']} to {data['band_high']},"
        f" at most {data['max_channels']} simultaneous channel(s),"
        f" {data['valid_from_on']} to {data['valid_to_on']}.",
    )


def _licence_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rf.list_licences(ctx.conn, status=args.status)
    return Result(rows, _licence_table(rows))


def _licence_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.get_licence(ctx.conn, args.code)
    lines = [
        _licence_table([data]),
        f"Band width {data['band_width_khz']} kHz fits"
        f" {data['spacing_capacity']} carrier(s) at"
        f" {rf.MIN_SPACING_KHZ} kHz spacing; effective capacity"
        f" {data['effective_capacity']}; {data['assignments']}"
        f" assignment(s), {data['open_incidents']} open incident(s).",
    ]
    if data["notes"]:
        lines.append(f"Notes: {data['notes']}")
    return Result(data, "\n".join(lines))


def _licence_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.set_licence_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"RF licence {data['code']} is now {data['status']}.")


def _channel_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Channel"),
            ("licence_code", "Licence"),
            ("frequency", "Frequency"),
            ("label", "Label"),
            ("assignments", "Assignments"),
            ("open_incidents", "Incidents"),
            ("status", "Status"),
        ],
    )


def _channel_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.add_channel(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        licence_code=args.licence,
        frequency_khz=args.frequency_khz,
        label=args.label,
    )
    return Result(
        data,
        f"Channel {data['code']} coordinated at {data['frequency']}"
        f" under licence {data['licence_code']} ({data['status']}).",
    )


def _channel_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rf.list_channels(ctx.conn, licence_code=args.licence, status=args.status)
    return Result(rows, _channel_table(rows))


def _channel_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.get_channel(ctx.conn, args.code)
    return Result(data, _channel_table([data]))


def _channel_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.set_channel_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Channel {data['code']} is now {data['status']}.")


def _device_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Device"),
            ("kind", "Kind"),
            ("serial", "Serial"),
            ("battery_type", "Battery"),
            ("assignments", "Assignments"),
            ("status", "Status"),
        ],
    )


def _device_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.add_device(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        serial=args.serial,
        battery_type=args.battery_type,
        notes=args.notes,
    )
    return Result(
        data,
        f"Device {data['code']} ({data['kind']}, serial {data['serial']})"
        f" registered {data['status']}.",
    )


def _device_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rf.list_devices(ctx.conn, kind=args.kind, status=args.status)
    return Result(rows, _device_table(rows))


def _device_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.get_device(ctx.conn, args.code)
    lines = [_device_table([data])]
    if data["notes"]:
        lines.append(f"Notes: {data['notes']}")
    return Result(data, "\n".join(lines))


def _device_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.set_device_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Device {data['code']} is now {data['status']}.")


def _assignment_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Assignment"),
            ("device_code", "Device"),
            ("channel_code", "Channel"),
            ("frequency", "Frequency"),
            ("production_code", "Production"),
            ("wearer", "Wearer"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("minutes", "Minutes"),
            ("status", "Status"),
        ],
    )


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.add_assignment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        device_code=args.device,
        channel_code=args.channel,
        production_code=args.production,
        wearer=args.wearer,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        role_label=args.role_label,
    )
    return Result(
        data,
        f"Assignment {data['code']}: {data['wearer']} on device"
        f" {data['device_code']} at {data['frequency']}"
        f" ({data['channel_code']}) for {data['production_code']},"
        f" {data['starts_at']} to {data['ends_at']}"
        f" ({data['minutes']} minutes).",
    )


def _assignment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rf.list_assignments(
        ctx.conn,
        device_code=args.device,
        channel_code=args.channel,
        production_code=args.production,
        status=args.status,
    )
    return Result(rows, _assignment_table(rows))


def _assignment_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.get_assignment(ctx.conn, args.code)
    lines = [
        _assignment_table([data]),
        f"Licence {data['licence_code']} ({data['licence_status']});"
        f" role {data['role_label'] or '-'};"
        f" {data['incidents']} incident(s) logged.",
    ]
    return Result(data, "\n".join(lines))


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.cancel_assignment(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Assignment {data['code']} cancelled.")


def _complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.complete_assignment(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(data, f"Assignment {data['code']} completed at {data['closed_at']}.")


def _no_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.mark_no_show(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(data, f"Assignment {data['code']} marked no-show.")


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Incident"),
            ("channel_code", "Channel"),
            ("frequency", "Frequency"),
            ("assignment_code", "Assignment"),
            ("severity", "Severity"),
            ("reported_at", "Reported"),
            ("status", "Status"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        channel_code=args.channel,
        severity=args.severity,
        description=args.description,
        reported_at=args.reported_at,
        assignment_code=args.assignment,
    )
    return Result(
        data,
        f"Incident {data['code']} ({data['severity']}) logged on channel"
        f" {data['channel_code']} at {data['frequency']}.",
    )


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = rf.list_incidents(
        ctx.conn, channel_code=args.channel, status=args.status, severity=args.severity
    )
    return Result(rows, _incident_table(rows))


def _incident_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.get_incident(ctx.conn, args.code)
    lines = [_incident_table([data]), f"Description: {data['description']}"]
    if data["resolution"]:
        lines.append(f"Resolution ({data['resolved_at']}): {data['resolution']}")
    return Result(data, "\n".join(lines))


def _investigate(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.investigate_incident(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Incident {data['code']} is now investigating.")


def _resolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.resolve_incident(
        ctx.conn, ctx.require_actor(), args.code, resolution=args.resolution, at=args.at
    )
    return Result(data, f"Incident {data['code']} resolved at {data['resolved_at']}.")


def _expiry_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.expiry_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    lines = [
        f"As of {data['as_of']}, within {data['within_days']} day(s):"
        f" {data['licence_count']} RF licence(s) expiring"
        f" ({data['expired_count']} already expired).",
        table(
            data["licences"],
            [
                ("code", "Licence"),
                ("holder", "Holder"),
                ("valid_to_on", "Expires"),
                ("days_left", "Days left"),
                ("status", "Status"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["licence_count"] else 0)


def _channel_plan(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.channel_plan(ctx.conn, production_code=args.production, on=args.on)
    lines = [
        f"{data['production_code']} on {data['on']}:"
        f" {data['assignment_count']} carrier(s) on"
        f" {data['distinct_channels']} channel(s),"
        f" {data['spacing_clashes']} spacing clash(es)"
        f" under {data['min_spacing_khz']} kHz.",
        table(
            data["assignments"],
            [
                ("frequency", "Frequency"),
                ("channel_code", "Channel"),
                ("device_code", "Device"),
                ("wearer", "Wearer"),
                ("starts_at", "Starts"),
                ("ends_at", "Ends"),
                ("spacing_to_next_khz", "Gap to next (kHz)"),
                ("spacing_ok", "Spacing OK"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["spacing_clashes"] else 0)


def _utilisation_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.utilisation_report(ctx.conn, from_on=args.from_on, to_on=args.to_on)
    lines = [
        f"{data['from_on']} to {data['to_on']}: {data['assignments']}"
        f" assignment(s) across {data['licence_count']} licence(s),"
        f" {data['at_capacity']} at capacity.",
        table(
            data["licences"],
            [
                ("licence_code", "Licence"),
                ("channels", "Channels"),
                ("active_channels", "Active"),
                ("assignments", "Assignments"),
                ("assignment_minutes", "Minutes"),
                ("peak_simultaneous", "Peak"),
                ("max_channels", "Cap"),
                ("at_capacity", "At capacity"),
                ("open_incidents", "Incidents"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = rf.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['active_licences']} active"
        f" licence(s), {data['active_channels']} active channel(s),"
        f" {data['devices']} device(s);"
        f" {data['expiring_licences']} licence(s) expiring within"
        f" 30 days ({data['expired_licences']} expired),"
        f" {data['open_incidents']} open incident(s)"
        f" ({data['critical_incidents']} critical),"
        f" {data['faulty_devices']} faulty device(s),"
        f" {data['stranded_assignments']} assignment(s) stranded on"
        f" non-active licences, {data['assignments_today']}"
        f" assignment(s) today, {data['attention_count']} item(s)"
        " needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
