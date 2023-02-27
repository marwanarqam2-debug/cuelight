"""CLI commands for fight/intimacy/stunt choreography safety."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import choreo
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table


def _sequence_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["people"] = ",".join(
            f"{p['person_code']}({p['consent']})" for p in row["participants"]
        )
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("risk", "Risk"),
            ("status", "Status"),
            ("coordinator_code", "Coordinator"),
            ("people", "Participants (consent)"),
        ],
    )


def _check_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("sequence_code", "Sequence"),
            ("performance_id", "Performance"),
            ("scheduled_for", "Scheduled"),
            ("status", "Status"),
            ("checked_by_code", "Checked by"),
            ("checked_at", "Checked"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``choreo`` command group."""
    group = add_group(subparsers, "choreo", "Fight/intimacy/stunt choreography safety")

    certify = add_command(group, "certify", "Certify a coordinator", _certify)
    certify.add_argument("person")
    certify.add_argument("kind", choices=choreo.KINDS)
    certify.add_argument("certified_on")
    certify.add_argument("expires_on")
    certify.add_argument("--body", default="")

    coordinators = add_command(group, "coordinators", "List certifications", _coordinators)
    coordinators.add_argument("--kind", choices=choreo.KINDS)
    coordinators.add_argument("--as-of")

    add = add_command(group, "add", "Add a choreographed sequence", _add)
    add.add_argument("production")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", choices=choreo.KINDS, required=True)
    add.add_argument("--risk", choices=choreo.RISKS, default="medium")
    add.add_argument("--coordinator")
    add.add_argument("--check-window-days", type=int, default=7)
    add.add_argument("--notes", default="")

    show = add_command(group, "show", "Show one sequence", _show)
    show.add_argument("production")
    show.add_argument("code")

    listing = add_command(group, "list", "List sequences", _list)
    listing.add_argument("production")
    listing.add_argument("--status", choices=choreo.SEQUENCE_STATUSES)

    coordinator = add_command(group, "coordinator", "Set/clear coordinator", _coordinator)
    coordinator.add_argument("production")
    coordinator.add_argument("code")
    coordinator.add_argument("person", nargs="?", help="omit to clear")

    participant = add_command(group, "participant", "Add a participant", _participant)
    participant.add_argument("production")
    participant.add_argument("code")
    participant.add_argument("person")
    participant.add_argument("--role")

    remove = add_command(group, "remove", "Remove a participant", _remove)
    remove.add_argument("production")
    remove.add_argument("code")
    remove.add_argument("person")

    consent = add_command(group, "consent", "Grant consent", _consent)
    consent.add_argument("production")
    consent.add_argument("code")
    consent.add_argument("person")
    consent.add_argument("--granted-at", required=True)
    consent.add_argument("--witness", default="")
    consent.add_argument("--notes", default="")

    withdraw = add_command(group, "withdraw", "Withdraw consent", _withdraw)
    withdraw.add_argument("production")
    withdraw.add_argument("code")
    withdraw.add_argument("person")
    withdraw.add_argument("--withdrawn-at", required=True)
    withdraw.add_argument("--notes", default="")

    status = add_command(group, "status", "Activate/suspend/retire", _status)
    status.add_argument("production")
    status.add_argument("code")
    status.add_argument("status", choices=choreo.SEQUENCE_STATUSES)
    status.add_argument("--as-of")

    check = add_command(group, "check", "Schedule a check call", _check)
    check.add_argument("production")
    check.add_argument("code")
    check.add_argument("--scheduled-for", required=True)
    check.add_argument("--performance-id", type=int)
    check.add_argument("--notes", default="")

    record = add_command(group, "check-record", "Record a check result", _record)
    record.add_argument("check_id", type=int)
    record.add_argument("result", choices=("passed", "failed"))
    record.add_argument("--checked-by", required=True)
    record.add_argument("--checked-at", required=True)
    record.add_argument("--notes", default="")

    check_cancel = add_command(group, "check-cancel", "Cancel a check call", _check_cancel)
    check_cancel.add_argument("check_id", type=int)

    checks = add_command(group, "checks", "List check calls", _checks)
    checks.add_argument("--production")
    checks.add_argument("--performance-id", type=int)
    checks.add_argument("--status", choices=choreo.CHECK_STATUSES)

    incident = add_command(group, "incident", "Log an incident", _incident)
    incident.add_argument("production")
    incident.add_argument("code")
    incident.add_argument("description")
    incident.add_argument("--occurred-at", required=True)
    incident.add_argument("--severity", choices=choreo.SEVERITIES, default="minor")
    incident.add_argument("--performance-id", type=int)

    incident_close = add_command(group, "incident-close", "Close an incident", _incident_close)
    incident_close.add_argument("incident_id", type=int)
    incident_close.add_argument("resolution")

    incidents = add_command(group, "incidents", "List incidents", _incidents)
    incidents.add_argument("--production")
    incidents.add_argument("--status", choices=("open", "closed"))

    clearance = add_command(group, "clearance", "Clearance for a performance", _clearance)
    clearance.add_argument("performance_id", type=int)

    report = add_command(group, "report", "Production choreography report", _report)
    report.add_argument("production")


def _certify(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.certify_coordinator(
        ctx.conn,
        ctx.require_actor(),
        args.person,
        kind=args.kind,
        certified_on=args.certified_on,
        expires_on=args.expires_on,
        certifying_body=args.body,
    )
    return Result(
        row,
        table(
            [row],
            [
                ("person_code", "Person"),
                ("kind", "Kind"),
                ("certified_on", "Certified"),
                ("expires_on", "Expires"),
                ("certifying_body", "Body"),
            ],
        ),
    )


def _coordinators(ctx: Context, args: argparse.Namespace) -> Result:
    rows = choreo.list_coordinators(ctx.conn, kind=args.kind, as_of=args.as_of)
    return Result(
        rows,
        table(
            rows,
            [
                ("person_code", "Person"),
                ("kind", "Kind"),
                ("certified_on", "Certified"),
                ("expires_on", "Expires"),
                ("certifying_body", "Body"),
            ],
        ),
    )


def _add(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.add_sequence(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        name=args.name,
        kind=args.kind,
        risk=args.risk,
        coordinator_code=args.coordinator,
        check_window_days=args.check_window_days,
        notes=args.notes,
    )
    return Result(row, _sequence_table([row]))


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.get_sequence(ctx.conn, args.production, args.code)
    return Result(row, _sequence_table([row]))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = choreo.list_sequences(ctx.conn, args.production, status=args.status)
    return Result(rows, _sequence_table(rows))


def _coordinator(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.set_coordinator(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.person
    )
    return Result(row, _sequence_table([row]))


def _participant(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.add_participant(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.person,
        role_code=args.role,
    )
    return Result(row, _sequence_table([row]))


def _remove(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.remove_participant(
        ctx.conn, ctx.require_actor(), args.production, args.code, args.person
    )
    return Result(row, _sequence_table([row]))


def _consent(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.grant_consent(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.person,
        granted_at=args.granted_at,
        witness=args.witness,
        notes=args.notes,
    )
    return Result(row, _sequence_table([row]))


def _withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.withdraw_consent(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.person,
        withdrawn_at=args.withdrawn_at,
        notes=args.notes,
    )
    return Result(row, _sequence_table([row]))


def _status(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.set_sequence_status(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        args.status,
        as_of=args.as_of,
    )
    return Result(row, _sequence_table([row]))


def _check(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.schedule_check(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        scheduled_for=args.scheduled_for,
        performance_id=args.performance_id,
        notes=args.notes,
    )
    return Result(row, _check_table([row]))


def _record(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.record_check(
        ctx.conn,
        ctx.require_actor(),
        args.check_id,
        result=args.result,
        checked_by_code=args.checked_by,
        checked_at=args.checked_at,
        notes=args.notes,
    )
    return Result(row, _check_table([row]))


def _check_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.cancel_check(ctx.conn, ctx.require_actor(), args.check_id)
    return Result(row, _check_table([row]))


def _checks(ctx: Context, args: argparse.Namespace) -> Result:
    rows = choreo.list_checks(
        ctx.conn,
        production_code=args.production,
        performance_id=args.performance_id,
        status=args.status,
    )
    return Result(rows, _check_table(rows))


def _incident(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.log_incident(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        occurred_at=args.occurred_at,
        severity=args.severity,
        description=args.description,
        performance_id=args.performance_id,
    )
    return Result(
        row,
        table(
            [row],
            [
                ("id", "ID"),
                ("sequence_code", "Sequence"),
                ("severity", "Severity"),
                ("status", "Status"),
                ("occurred_at", "Occurred"),
                ("description", "Description"),
            ],
        ),
    )


def _incident_close(ctx: Context, args: argparse.Namespace) -> Result:
    row = choreo.close_incident(
        ctx.conn, ctx.require_actor(), args.incident_id, resolution=args.resolution
    )
    return Result(
        row,
        table(
            [row],
            [
                ("id", "ID"),
                ("sequence_code", "Sequence"),
                ("status", "Status"),
                ("resolution", "Resolution"),
            ],
        ),
    )


def _incidents(ctx: Context, args: argparse.Namespace) -> Result:
    rows = choreo.list_incidents(ctx.conn, production_code=args.production, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("sequence_code", "Sequence"),
                ("severity", "Severity"),
                ("status", "Status"),
                ("occurred_at", "Occurred"),
                ("description", "Description"),
            ],
        ),
    )


def _clearance(ctx: Context, args: argparse.Namespace) -> Result:
    report = choreo.clearance_report(ctx.conn, args.performance_id)
    lines = [
        f"Performance #{report['performance_id']} ({report['production_code']},"
        f" {report['starts_at']}): {report['cleared']} cleared, {report['blocked']} blocked"
    ]
    for detail in report["sequences"]:
        line = f"  {detail['sequence_code']} ({detail['kind']}/{detail['risk']}): " + (
            "CLEARED" if detail["cleared"] else "BLOCKED"
        )
        if detail["blockers"]:
            line += " — " + "; ".join(detail["blockers"])
        lines.append(line)
    return Result(report, "\n".join(lines))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = choreo.production_report(ctx.conn, args.production)
    lines = [
        f"{report['production_code']}: {report['sequences']} sequence(s)"
        f" {report['by_status']}, checks {report['checks_passed']} passed/"
        f"{report['checks_failed']} failed/{report['checks_scheduled']} scheduled,"
        f" incidents {report['incidents_open']} open"
        f" ({report['incidents_major_open']} major)"
    ]
    for gap in report["consent_gaps"]:
        lines.append(
            f"  consent gap: {gap['sequence_code']} {gap['person_code']} ({gap['consent']})"
        )
    if report["sequence_detail"]:
        lines.append(_sequence_table(report["sequence_detail"]))
    return Result(report, "\n".join(lines))
