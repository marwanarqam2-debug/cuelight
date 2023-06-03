"""CLI commands for patron services cases."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import patron
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _case_id(ctx: Context, reference: str) -> int:
    return int(patron.get_case(ctx.conn, reference)["id"])


def _case_text(case: dict[str, Any]) -> str:
    shown = dict(case)
    shown["compensation"] = (
        f"{format_cents(int(case['compensation_cents']))} ({case['compensation_kind']})"
        if int(case["compensation_cents"]) > 0
        else "-"
    )
    return key_values(
        shown,
        [
            ("reference", "Case"),
            ("kind", "Kind"),
            ("category", "Category"),
            ("channel", "Channel"),
            ("severity", "Severity"),
            ("status", "Status"),
            ("patron_name", "Patron"),
            ("patron_email", "Email"),
            ("subject", "Subject"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("order_reference", "Order"),
            ("assignee_code", "Assignee"),
            ("opened_at", "Opened"),
            ("first_response_due", "First response due"),
            ("first_responded_at", "First responded"),
            ("resolution_due", "Resolution due"),
            ("resolved_at", "Resolved"),
            ("closed_at", "Closed"),
            ("compensation", "Compensation"),
            ("reopened_count", "Reopened"),
            ("satisfaction_score", "Satisfaction"),
            ("event_count", "Timeline events"),
        ],
    )


def _case_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("reference", "Case"),
            ("kind", "Kind"),
            ("category", "Category"),
            ("severity", "Severity"),
            ("status", "Status"),
            ("patron_name", "Patron"),
            ("production_code", "Production"),
            ("assignee_code", "Assignee"),
            ("resolution_due", "Resolve by"),
        ],
    )


def _case_add(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.add_case(
        ctx.conn,
        ctx.require_actor(),
        kind=args.kind,
        category=args.category,
        channel=args.channel,
        patron_name=args.patron_name,
        patron_email=args.patron_email,
        subject=args.subject,
        detail=args.detail,
        severity=args.severity,
        performance_id=args.performance,
        order_reference=args.order,
        opened_at=args.opened_at,
        allow_duplicate=args.allow_duplicate,
    )
    return Result(case, _case_text(case))


def _case_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = patron.list_cases(
        ctx.conn,
        status=args.status,
        kind=args.kind,
        category=args.category,
        severity=args.severity,
        assignee_code=args.assignee,
        performance_id=args.performance,
        open_only=args.open_only,
    )
    return Result(rows, _case_table(rows))


def _case_show(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.get_case(ctx.conn, args.reference)
    events = patron.list_events(ctx.conn, int(case["id"]))
    text = _case_text(case)
    if events:
        text += "\n\n" + table(
            events,
            [("at", "At"), ("kind", "Kind"), ("author", "Author"), ("body", "Detail")],
        )
    return Result({**case, "events": events}, text)


def _case_assign(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.assign_case(
        ctx.conn,
        ctx.require_actor(),
        _case_id(ctx, args.reference),
        person_code=args.person,
        at=args.at,
    )
    return Result(case, _case_text(case))


def _case_ack(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.acknowledge_case(
        ctx.conn, ctx.require_actor(), _case_id(ctx, args.reference), at=args.at
    )
    return Result(case, _case_text(case))


def _case_start(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.start_case(
        ctx.conn, ctx.require_actor(), _case_id(ctx, args.reference), at=args.at
    )
    return Result(case, _case_text(case))


def _case_event(kind: str) -> Any:
    def handler(ctx: Context, args: argparse.Namespace) -> Result:
        case = patron.add_event(
            ctx.conn,
            ctx.require_actor(),
            _case_id(ctx, args.reference),
            kind=kind,
            body=args.body,
            at=args.at,
        )
        return Result(case, _case_text(case))

    return handler


def _case_escalate(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.escalate_case(
        ctx.conn,
        ctx.require_actor(),
        _case_id(ctx, args.reference),
        at=args.at,
        reason=args.reason,
    )
    return Result(case, _case_text(case))


def _case_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.resolve_case(
        ctx.conn,
        ctx.require_actor(),
        _case_id(ctx, args.reference),
        at=args.at,
        summary=args.summary,
        compensation_kind=args.compensation_kind,
        compensation_cents=parse_cents(args.compensation, "compensation"),
    )
    return Result(case, _case_text(case))


def _case_close(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.close_case(
        ctx.conn,
        ctx.require_actor(),
        _case_id(ctx, args.reference),
        at=args.at,
        satisfaction_score=args.satisfaction,
    )
    return Result(case, _case_text(case))


def _case_reopen(ctx: Context, args: argparse.Namespace) -> Result:
    case = patron.reopen_case(
        ctx.conn,
        ctx.require_actor(),
        _case_id(ctx, args.reference),
        at=args.at,
        reason=args.reason,
    )
    return Result(case, _case_text(case))


def _sweep(ctx: Context, args: argparse.Namespace) -> Result:
    report = patron.sweep_breaches(ctx.conn, ctx.require_actor(), now=args.now)
    lines = [
        f"SLA sweep at {report['as_of']}: {report['breached']} breached case(s),"
        f" {len(report['escalated'])} escalated."
    ]
    if report["escalated"]:
        lines.append("Escalated: " + ", ".join(report["escalated"]))
    if report["already_critical"]:
        lines.append("Already critical: " + ", ".join(report["already_critical"]))
    return Result(report, "\n".join(lines))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = patron.summary_report(ctx.conn, since=args.since, until=args.until)
    lines = [
        f"Patron cases {report['since']} to {report['until']}: {report['cases']}",
        f"First response SLA met: {report['first_response_met_pct']}%",
        f"Resolution SLA met: {report['resolution_met_pct']}%",
        f"Average resolution: {report['avg_resolution_hours']} hours",
        f"Compensation: {format_cents(int(report['compensation_cents']))}",
        f"Reopenings: {report['reopened']}",
        f"Average satisfaction: {report['avg_satisfaction']}",
    ]
    for label, key in (
        ("Kind", "by_kind"),
        ("Category", "by_category"),
        ("Severity", "by_severity"),
        ("Status", "by_status"),
    ):
        split = ", ".join(f"{name} {count}" for name, count in report[key].items())
        lines.append(f"{label}: {split or '-'}")
    return Result(report, "\n".join(lines))


def _ageing(ctx: Context, args: argparse.Namespace) -> Result:
    report = patron.ageing_report(ctx.conn, now=args.now)
    buckets = report["buckets"]
    lines = [
        f"Open patron cases at {report['as_of']}: {report['open_cases']}"
        f" ({report['unassigned']} unassigned)",
        f"Under 1d: {buckets['under_1d']}  1-3d: {buckets['1_to_3d']}"
        f"  3-7d: {buckets['3_to_7d']}  Over 7d: {buckets['over_7d']}",
    ]
    if report["breached_first_response"]:
        lines.append("First-response breaches: " + ", ".join(report["breached_first_response"]))
    if report["breached_resolution"]:
        lines.append("Resolution breaches: " + ", ".join(report["breached_resolution"]))
    return Result(report, "\n".join(lines))


def _workload(ctx: Context, args: argparse.Namespace) -> Result:
    rows = patron.workload_report(ctx.conn)
    return Result(
        rows,
        table(
            rows,
            [
                ("assignee_code", "Assignee"),
                ("assignee_name", "Name"),
                ("open_cases", "Open"),
                ("urgent_open", "Urgent open"),
                ("finished_cases", "Finished"),
            ],
        ),
    )


def _production(ctx: Context, args: argparse.Namespace) -> Result:
    report = patron.production_report(ctx.conn, args.production)
    lines = [
        f"Patron cases for {report['production_code']} ({report['title']}):"
        f" {report['cases']} ({report['open_cases']} open)",
        "Kind: " + (", ".join(f"{k} {v}" for k, v in report["by_kind"].items()) or "-"),
        "Category: " + (", ".join(f"{k} {v}" for k, v in report["by_category"].items()) or "-"),
        f"Compensation: {format_cents(int(report['compensation_cents']))}",
    ]
    return Result(report, "\n".join(lines))


def register(subparsers: Any) -> None:
    """Register the ``patron`` command group."""
    group = add_group(subparsers, "patron", "Patron services cases and SLA")
    add = add_command(group, "case-add", "Open a patron case", _case_add)
    add.add_argument("kind", choices=patron.CASE_KINDS)
    add.add_argument("category", choices=patron.CASE_CATEGORIES)
    add.add_argument("channel", choices=patron.CASE_CHANNELS)
    add.add_argument("patron_name")
    add.add_argument("patron_email")
    add.add_argument("subject")
    add.add_argument("opened_at", help="ISO datetime the case arrived")
    add.add_argument("--detail", default="")
    add.add_argument("--severity", choices=patron.SEVERITIES, default="normal")
    add.add_argument("--performance", type=int)
    add.add_argument("--order", default="")
    add.add_argument("--allow-duplicate", action="store_true")

    listing = add_command(group, "case-list", "List patron cases", _case_list)
    listing.add_argument("--status", choices=patron.CASE_STATUSES)
    listing.add_argument("--kind", choices=patron.CASE_KINDS)
    listing.add_argument("--category", choices=patron.CASE_CATEGORIES)
    listing.add_argument("--severity", choices=patron.SEVERITIES)
    listing.add_argument("--assignee")
    listing.add_argument("--performance", type=int)
    listing.add_argument("--open-only", action="store_true")

    show = add_command(group, "case-show", "Show one case and its timeline", _case_show)
    show.add_argument("reference")

    assign = add_command(group, "case-assign", "Assign a case to staff", _case_assign)
    assign.add_argument("reference")
    assign.add_argument("person")
    assign.add_argument("at")

    for name, help_text, handler in (
        ("case-ack", "Acknowledge a case", _case_ack),
        ("case-start", "Start work on a case", _case_start),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("reference")
        command.add_argument("at")

    for name, help_text, kind in (
        ("case-note", "Add an internal note", "note"),
        ("case-respond", "Record a response to the patron", "response"),
    ):
        command = add_command(group, name, help_text, _case_event(kind))
        command.add_argument("reference")
        command.add_argument("body")
        command.add_argument("at")

    escalate = add_command(group, "case-escalate", "Raise severity one step", _case_escalate)
    escalate.add_argument("reference")
    escalate.add_argument("at")
    escalate.add_argument("--reason", default="")

    resolve = add_command(group, "case-resolve", "Resolve a case", _case_resolve)
    resolve.add_argument("reference")
    resolve.add_argument("at")
    resolve.add_argument("--summary", required=True)
    resolve.add_argument("--compensation-kind", choices=patron.COMPENSATION_KINDS, default="none")
    resolve.add_argument("--compensation", default="0")

    close = add_command(group, "case-close", "Close a resolved case", _case_close)
    close.add_argument("reference")
    close.add_argument("at")
    close.add_argument("--satisfaction", type=int)

    reopen = add_command(group, "case-reopen", "Reopen a resolved/closed case", _case_reopen)
    reopen.add_argument("reference")
    reopen.add_argument("at")
    reopen.add_argument("--reason", required=True)

    sweep = add_command(group, "sweep", "Escalate SLA-breached open cases", _sweep)
    sweep.add_argument("now")

    report = add_command(group, "report", "SLA and compensation summary", _report)
    report.add_argument("since")
    report.add_argument("until")

    ageing = add_command(group, "ageing", "Open queue ageing and breaches", _ageing)
    ageing.add_argument("now")

    add_command(group, "workload", "Case counts per assignee", _workload)

    production = add_command(group, "production", "Cases for one production", _production)
    production.add_argument("production")
