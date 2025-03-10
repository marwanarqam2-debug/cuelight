"""CLI commands for artist agents and commissions."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import agents
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def register(subparsers: Any) -> None:
    """Register the ``agents`` command group."""
    group = add_group(subparsers, "agents", "Artist agents, representation, commissions")

    agency = add_command(group, "agency-add", "Register an agency", _agency_add)
    agency.add_argument("code")
    agency.add_argument("name")
    agency.add_argument("--contact-email", default="")
    agency.add_argument("--notes", default="")

    agencies = add_command(group, "agencies", "List agencies", _agency_list)
    agencies.add_argument("--status", choices=agents.AGENCY_STATUSES)

    agency_show = add_command(group, "agency-show", "Show one agency", _agency_show)
    agency_show.add_argument("code")

    agency_status = add_command(group, "agency-status", "Suspend/reactivate/close", _agency_status)
    agency_status.add_argument("code")
    agency_status.add_argument("status", choices=agents.AGENCY_STATUSES)
    agency_status.add_argument("--reason", default="")

    agent = add_command(group, "agent-add", "Register an agent", _agent_add)
    agent.add_argument("code")
    agent.add_argument("agency")
    agent.add_argument("name")
    agent.add_argument("email")
    agent.add_argument("--notes", default="")

    agent_list = add_command(group, "agent-list", "List agents", _agent_list)
    agent_list.add_argument("--agency")
    agent_list.add_argument("--status", choices=agents.AGENT_STATUSES)

    agent_show = add_command(group, "agent-show", "Show one agent", _agent_show)
    agent_show.add_argument("code")

    agent_status = add_command(group, "agent-status", "Suspend/reinstate/mark left", _agent_status)
    agent_status.add_argument("code")
    agent_status.add_argument("status", choices=agents.AGENT_STATUSES)
    agent_status.add_argument("--reason", default="")

    agreement = add_command(
        group, "agreement-add", "Sign a representation agreement", _agreement_add
    )
    agreement.add_argument("code")
    agreement.add_argument("agent")
    agreement.add_argument("artist")
    agreement.add_argument("scope", choices=agents.SCOPES)
    agreement.add_argument("commission_percent")
    agreement.add_argument("starts_on")
    agreement.add_argument("--ends-on")
    agreement.add_argument("--non-exclusive", action="store_true")
    agreement.add_argument("--vat-percent", default="0")
    agreement.add_argument("--withholding-percent", default="0")
    agreement.add_argument("--runoff-days", type=int, default=180)
    agreement.add_argument("--notes", default="")

    agreements = add_command(group, "agreements", "List agreements", _agreement_list)
    agreements.add_argument("--agent")
    agreements.add_argument("--artist")
    agreements.add_argument("--agency")
    agreements.add_argument("--scope", choices=agents.SCOPES)
    agreements.add_argument("--status", choices=agents.AGREEMENT_STATUSES)
    agreements.add_argument("--as-of")

    agreement_show = add_command(group, "agreement-show", "Show one agreement", _agreement_show)
    agreement_show.add_argument("code")
    agreement_show.add_argument("--as-of")

    terminate = add_command(
        group, "agreement-terminate", "Terminate an agreement", _agreement_terminate
    )
    terminate.add_argument("code")
    terminate.add_argument("on")
    terminate.add_argument("reason")

    engagement = add_command(group, "engagement-add", "Book an engagement", _engagement_add)
    engagement.add_argument("code")
    engagement.add_argument("agreement")
    engagement.add_argument("title")
    engagement.add_argument("engager")
    engagement.add_argument("scope", choices=agents.ENGAGEMENT_SCOPES)
    engagement.add_argument("booked_on")
    engagement.add_argument("starts_on")
    engagement.add_argument("ends_on")
    engagement.add_argument("fee")
    engagement.add_argument("--notes", default="")

    engagements = add_command(group, "engagements", "List engagements", _engagement_list)
    engagements.add_argument("--agreement")
    engagements.add_argument("--artist")
    engagements.add_argument("--agency")
    engagements.add_argument("--status", choices=agents.ENGAGEMENT_STATUSES)
    engagements.add_argument("--scope", choices=agents.ENGAGEMENT_SCOPES)

    engagement_show = add_command(group, "engagement-show", "Show one engagement", _engagement_show)
    engagement_show.add_argument("code")

    complete = add_command(
        group, "engagement-complete", "Complete an engagement", _engagement_complete
    )
    complete.add_argument("code")
    complete.add_argument("on")

    cancel = add_command(group, "engagement-cancel", "Cancel an engagement", _engagement_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    statement = add_command(group, "statement-add", "Draft a commission statement", _statement_add)
    statement.add_argument("code")
    statement.add_argument("agency")
    statement.add_argument("period_from_on")
    statement.add_argument("period_to_on")
    statement.add_argument("--notes", default="")

    statements = add_command(group, "statements", "List statements", _statement_list)
    statements.add_argument("--agency")
    statements.add_argument("--status", choices=agents.STATEMENT_STATUSES)

    statement_show = add_command(group, "statement-show", "Show one statement", _statement_show)
    statement_show.add_argument("code")

    issue = add_command(
        group, "statement-issue", "Issue a statement (second person)", _statement_issue
    )
    issue.add_argument("code")
    issue.add_argument("on")

    void = add_command(group, "statement-void", "Void a statement", _statement_void)
    void.add_argument("code")
    void.add_argument("reason")

    payment = add_command(group, "payment-add", "Record a payment", _payment_add)
    payment.add_argument("code")
    payment.add_argument("statement")
    payment.add_argument("paid_on")
    payment.add_argument("amount")
    payment.add_argument("--method", default="transfer", choices=agents.PAYMENT_METHODS)
    payment.add_argument("--reference", default="")
    payment.add_argument("--notes", default="")

    top = add_command(group, "top-earners", "Top-earning artists", _top_earners)
    top.add_argument("from_on")
    top.add_argument("to_on")
    top.add_argument("--limit", type=int, default=10)

    add_command(group, "outstanding", "Outstanding by agency", _outstanding)

    expiring = add_command(group, "expiring", "Expiring agreements", _expiring)
    expiring.add_argument("as_of")
    expiring.add_argument("--within-days", type=int, default=90)

    digest = add_command(group, "digest", "Agents digest", _digest)
    digest.add_argument("as_of")


def _agency_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"outstanding_cents": "outstanding"}),
        [
            ("code", "Agency"),
            ("name", "Name"),
            ("agents", "Agents"),
            ("live_agreements", "Live agreements"),
            ("outstanding", "Outstanding"),
            ("status", "Status"),
        ],
    )


def _agency_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.add_agency(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        contact_email=args.contact_email,
        notes=args.notes,
    )
    return Result(data, f"Agency {data['code']} ({data['name']}) registered.")


def _agency_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = agents.list_agencies(ctx.conn, status=args.status)
    return Result(rows, _agency_table(rows))


def _agency_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.get_agency(ctx.conn, args.code)
    return Result(data, _agency_table([data]))


def _agency_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.set_agency_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Agency {data['code']} is now {data['status']}.")


def _agent_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"commission_cents": "commission"}),
        [
            ("code", "Agent"),
            ("agency_code", "Agency"),
            ("name", "Name"),
            ("email", "Email"),
            ("live_agreements", "Live agreements"),
            ("commission", "Commission"),
            ("status", "Status"),
        ],
    )


def _agent_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.add_agent(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        agency_code=args.agency,
        name=args.name,
        email=args.email,
        notes=args.notes,
    )
    return Result(data, f"Agent {data['code']} ({data['name']}) at {data['agency_code']}.")


def _agent_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = agents.list_agents(ctx.conn, agency_code=args.agency, status=args.status)
    return Result(rows, _agent_table(rows))


def _agent_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.get_agent(ctx.conn, args.code)
    return Result(data, _agent_table([data]))


def _agent_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.set_agent_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Agent {data['code']} is now {data['status']}.")


def _agreement_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["commission_rate"] = format_bp(int(row["commission_bp"]))
        item["term"] = f"{row['starts_on']} to {row['ends_on'] or 'open'}"
        shown.append(item)
    return table(
        money_rows(shown, {"commission_cents": "commission"}),
        [
            ("code", "Agreement"),
            ("artist_code", "Artist"),
            ("agent_code", "Agent"),
            ("agency_code", "Agency"),
            ("scope", "Scope"),
            ("exclusive", "Exclusive"),
            ("commission_rate", "Rate"),
            ("term", "Term"),
            ("engagements", "Engagements"),
            ("commission", "Commission"),
            ("status", "Status"),
        ],
    )


def _agreement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.add_agreement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        agent_code=args.agent,
        artist_code=args.artist,
        scope=args.scope,
        commission_bp=parse_percent_bp(args.commission_percent, "commission_percent"),
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        exclusive=not args.non_exclusive,
        vat_bp=parse_percent_bp(args.vat_percent, "vat_percent"),
        withholding_bp=parse_percent_bp(args.withholding_percent, "withholding_percent"),
        runoff_days=args.runoff_days,
        notes=args.notes,
    )
    return Result(
        data,
        f"Agreement {data['code']}: {data['agent_code']} represents"
        f" {data['artist_code']} for {data['scope']} at"
        f" {format_bp(int(data['commission_bp']))}"
        f" ({'exclusive' if data['exclusive'] else 'non-exclusive'}).",
    )


def _agreement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = agents.list_agreements(
        ctx.conn,
        agent_code=args.agent,
        artist_code=args.artist,
        agency_code=args.agency,
        scope=args.scope,
        status=args.status,
        as_of=args.as_of,
    )
    return Result(rows, _agreement_table(rows))


def _agreement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.get_agreement(ctx.conn, args.code, as_of=args.as_of)
    lines = [_agreement_table([data])]
    if data["status"] == "terminated":
        lines.append(
            f"Terminated {data['terminated_on']}: {data['termination_reason']}"
            f" (run-off {data['runoff_days']} day(s),"
            f" {format_cents(int(data['runoff_commission_cents']))}"
            " run-off commission)."
        )
    return Result(data, "\n".join(lines))


def _agreement_terminate(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.terminate_agreement(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(
        data,
        f"Agreement {data['code']} terminated {data['terminated_on']};"
        f" booked work runs off for {data['runoff_days']} day(s).",
    )


def _engagement_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(
            rows,
            {
                "fee_cents": "fee",
                "commission_cents": "commission",
                "total_due_cents": "due",
                "artist_net_cents": "artist_net",
            },
        ),
        [
            ("code", "Engagement"),
            ("artist_code", "Artist"),
            ("title", "Title"),
            ("engager", "Engager"),
            ("scope", "Scope"),
            ("booked_on", "Booked"),
            ("starts_on", "Starts"),
            ("fee", "Fee"),
            ("commission", "Commission"),
            ("due", "Due"),
            ("artist_net", "Artist net"),
            ("runoff", "Run-off"),
            ("status", "Status"),
        ],
    )


def _engagement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.add_engagement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        agreement_code=args.agreement,
        title=args.title,
        engager=args.engager,
        scope=args.scope,
        booked_on=args.booked_on,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        fee_cents=parse_cents(args.fee, "fee"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Engagement {data['code']} ({data['title']}) booked for"
        f" {data['artist_code']}: fee {format_cents(int(data['fee_cents']))},"
        f" commission {format_cents(int(data['commission_cents']))},"
        f" due {format_cents(int(data['total_due_cents']))}"
        f"{' (run-off)' if data['runoff'] else ''}.",
    )


def _engagement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = agents.list_engagements(
        ctx.conn,
        agreement_code=args.agreement,
        artist_code=args.artist,
        agency_code=args.agency,
        status=args.status,
        scope=args.scope,
    )
    return Result(rows, _engagement_table(rows))


def _engagement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.get_engagement(ctx.conn, args.code)
    lines = [_engagement_table([data])]
    lines.append(
        f"VAT {format_cents(int(data['vat_cents']))}, withholding"
        f" {format_cents(int(data['withholding_cents']))}, statement"
        f" {data['statement_code'] or 'none'}."
    )
    return Result(data, "\n".join(lines))


def _engagement_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.set_engagement_status(
        ctx.conn, ctx.require_actor(), args.code, "completed", on=args.on
    )
    return Result(data, f"Engagement {data['code']} completed {data['completed_on']}.")


def _engagement_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.set_engagement_status(
        ctx.conn, ctx.require_actor(), args.code, "cancelled", reason=args.reason
    )
    return Result(data, f"Engagement {data['code']} cancelled.")


def _statement_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(
            rows,
            {
                "fee_cents": "fees",
                "commission_cents": "commission",
                "total_due_cents": "due",
                "paid_cents": "paid",
                "outstanding_cents": "outstanding",
            },
        ),
        [
            ("code", "Statement"),
            ("agency_code", "Agency"),
            ("period_from_on", "From"),
            ("period_to_on", "To"),
            ("line_count", "Lines"),
            ("fees", "Fees"),
            ("commission", "Commission"),
            ("due", "Due"),
            ("paid", "Paid"),
            ("outstanding", "Outstanding"),
            ("status", "Status"),
        ],
    )


def _statement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.create_statement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        agency_code=args.agency,
        period_from_on=args.period_from_on,
        period_to_on=args.period_to_on,
        notes=args.notes,
    )
    return Result(
        data,
        f"Statement {data['code']} drafted for {data['agency_code']}:"
        f" {data['line_count']} line(s),"
        f" {format_cents(int(data['total_due_cents']))} due.",
    )


def _statement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = agents.list_statements(ctx.conn, agency_code=args.agency, status=args.status)
    return Result(rows, _statement_table(rows))


def _statement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.get_statement(ctx.conn, args.code)
    lines = [_statement_table([data])]
    if data["lines"]:
        lines.append(
            table(
                money_rows(
                    data["lines"],
                    {"fee_cents": "fee", "total_due_cents": "due"},
                ),
                [
                    ("engagement_code", "Engagement"),
                    ("artist_code", "Artist"),
                    ("agent_code", "Agent"),
                    ("booked_on", "Booked"),
                    ("fee", "Fee"),
                    ("due", "Due"),
                    ("runoff", "Run-off"),
                ],
            )
        )
    if data["payments"]:
        lines.append(
            table(
                money_rows(data["payments"], {"amount_cents": "amount"}),
                [
                    ("code", "Payment"),
                    ("paid_on", "Paid"),
                    ("amount", "Amount"),
                    ("method", "Method"),
                    ("reference", "Reference"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _statement_issue(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.issue_statement(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Statement {data['code']} issued by {data['issued_by']}:"
        f" {format_cents(int(data['total_due_cents']))} due.",
    )


def _statement_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.void_statement(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Statement {data['code']} voided; its lines are free again.")


def _payment_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.record_payment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        statement_code=args.statement,
        paid_on=args.paid_on,
        amount_cents=parse_cents(args.amount, "amount"),
        method=args.method,
        reference=args.reference,
        notes=args.notes,
    )
    return Result(
        data,
        f"Payment {args.code.upper()} recorded on statement {data['code']}:"
        f" {format_cents(int(data['paid_cents']))} paid,"
        f" {format_cents(int(data['outstanding_cents']))} outstanding"
        f" ({data['status']}).",
    )


def _top_earners(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.top_earners_report(
        ctx.conn, from_on=args.from_on, to_on=args.to_on, limit=args.limit
    )
    lines = [
        f"Top earners {data['from_on']} to {data['to_on']}:"
        f" {data['engagements']} engagement(s),"
        f" {format_cents(int(data['fee_cents']))} in fees,"
        f" {format_cents(int(data['commission_cents']))} commission.",
        table(
            money_rows(
                data["artists"],
                {
                    "fee_cents": "fees",
                    "commission_cents": "commission",
                    "artist_net_cents": "net",
                },
            ),
            [
                ("artist_code", "Artist"),
                ("artist_name", "Name"),
                ("engagements", "Engagements"),
                ("fees", "Fees"),
                ("commission", "Commission"),
                ("net", "Artist net"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _outstanding(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.outstanding_report(ctx.conn)
    lines = [
        f"{format_cents(int(data['outstanding_cents']))} outstanding across"
        f" {data['statement_count']} issued statement(s)"
        f" at {data['agency_count']} agency(ies).",
        table(
            money_rows(data["agencies"], {"outstanding_cents": "outstanding"}),
            [
                ("agency_code", "Agency"),
                ("agency_name", "Name"),
                ("statements", "Statements"),
                ("outstanding", "Outstanding"),
                ("oldest_issued_on", "Oldest issued"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["outstanding_cents"] else 0)


def _expiring(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.expiring_agreements_report(
        ctx.conn, as_of=args.as_of, within_days=args.within_days
    )
    lines = [
        f"As of {data['as_of']}: {data['agreement_count']} agreement(s)"
        f" end within {data['within_days']} day(s)"
        f" ({data['lapsed']} already lapsed),"
        f" {data['open_ended']} open-ended.",
        _agreement_table(data["agreements"]),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["lapsed"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = agents.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['active_agencies']} active agency(ies),"
        f" {data['active_agents']} agent(s),"
        f" {data['live_agreements']} live agreement(s)"
        f" ({data['lapsed_agreements']} lapsed),"
        f" {data['booked_engagements']} booked engagement(s)"
        f" ({data['overdue_completions']} overdue completion(s)),"
        f" {data['unstatemented_completed']} unstatemented completed"
        f" ({format_cents(int(data['unstatemented_commission_cents']))}),"
        f" {data['draft_statements']} draft statement(s),"
        f" {format_cents(int(data['outstanding_cents']))} outstanding,"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
