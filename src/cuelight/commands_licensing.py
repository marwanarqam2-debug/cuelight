"""CLI commands for venue licensing and statutory compliance."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import licensing
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _licence_text(licence: dict[str, Any]) -> str:
    shown = dict(licence)
    shown["fee_due"] = format_cents(int(licence["fee_due_cents"]))
    shown["fee_outstanding"] = format_cents(int(licence["fee_outstanding_cents"]))
    shown["hours"] = (
        f"{licence['opens_at']}-{licence['closes_at']}"
        f"{' (+1d)' if licence['closes_next_day'] else ''}"
        if licence["opens_at"]
        else None
    )
    return key_values(
        shown,
        [
            ("code", "Licence"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("authority", "Authority"),
            ("licence_number", "Number"),
            ("holder_name", "Holder"),
            ("responsible_person", "Responsible"),
            ("status", "Status"),
            ("applied_on", "Applied"),
            ("granted_on", "Granted"),
            ("current_term_starts_on", "Term from"),
            ("expires_on", "Expires"),
            ("capacity_limit", "Capacity"),
            ("hours", "Licensed hours"),
            ("fee_due", "Initial fee"),
            ("fee_outstanding", "Fee outstanding"),
            ("open_conditions", "Open conditions"),
            ("breached_conditions", "Breached conditions"),
            ("pending_renewals", "Pending renewals"),
        ],
    )


def _licence_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Licence"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("licence_number", "Number"),
            ("expires_on", "Expires"),
            ("capacity_limit", "Capacity"),
            ("open_conditions", "Open cond."),
            ("breached_conditions", "Breached"),
        ],
    )


def _application_table(rows: list[dict[str, Any]], date_key: str, label: str) -> str:
    shown = [
        {**row, "fee_outstanding": format_cents(int(row["fee_outstanding_cents"]))} for row in rows
    ]
    return table(
        shown,
        [
            ("id", "ID"),
            ("licence_code", "Licence"),
            ("status", "Status"),
            (date_key, label),
            ("fee_outstanding", "Fee owed"),
        ],
    )


def _licence_apply(ctx: Context, args: argparse.Namespace) -> Result:
    licence = licensing.apply_licence(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        kind=args.kind,
        authority=args.authority,
        holder_name=args.holder,
        applied_on=args.applied_on,
        licence_number=args.number,
        responsible_person=args.responsible,
        capacity_limit=args.capacity,
        opens_at=args.opens,
        closes_at=args.closes,
        closes_next_day=args.closes_next_day,
        fee_due_cents=parse_cents(args.fee, "fee"),
        notes=args.notes,
    )
    return Result(licence, _licence_text(licence))


def _licence_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.list_licences(
        ctx.conn, venue_code=args.venue, kind=args.kind, status=args.status
    )
    return Result(rows, _licence_table(rows))


def _licence_show(ctx: Context, args: argparse.Namespace) -> Result:
    licence = licensing.get_licence(ctx.conn, args.code)
    return Result(licence, _licence_text(licence))


def _licence_grant(ctx: Context, args: argparse.Namespace) -> Result:
    licence = licensing.grant_licence(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        granted_on=args.granted_on,
        expires_on=args.expires_on,
        licence_number=args.number,
    )
    return Result(licence, _licence_text(licence))


def _licence_status(ctx: Context, args: argparse.Namespace) -> Result:
    actions = {
        "refuse": licensing.refuse_licence,
        "suspend": licensing.suspend_licence,
        "reinstate": licensing.reinstate_licence,
        "surrender": licensing.surrender_licence,
        "revoke": licensing.revoke_licence,
    }
    licence = actions[args.action](
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(licence, f"Licence {licence['code']} is now {licence['status']}.")


def _fee_pay(ctx: Context, args: argparse.Namespace) -> Result:
    payment = licensing.pay_fee(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
        renewal_id=args.renewal,
        variation_id=args.variation,
    )
    text = (
        f"Paid {format_cents(int(payment['amount_cents']))} towards the"
        f" {payment['kind']} fee on {payment['licence_code']};"
        f" {format_cents(int(payment['fee_outstanding_cents']))} still owed."
    )
    return Result(payment, text)


def _condition_add(ctx: Context, args: argparse.Namespace) -> Result:
    condition = licensing.add_condition(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        title=args.title,
        detail=args.detail,
        due_on=args.due,
    )
    return Result(condition, _condition_table([condition]))


def _condition_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("licence_code", "Licence"),
            ("kind", "Kind"),
            ("title", "Condition"),
            ("status", "Status"),
            ("due_on", "Due"),
            ("overdue", "Overdue"),
        ],
    )


def _condition_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.list_conditions(
        ctx.conn, licence_code=args.licence, status=args.status, on=args.on
    )
    return Result(rows, _condition_table(rows))


def _condition_set(ctx: Context, args: argparse.Namespace) -> Result:
    if args.action == "meet":
        condition = licensing.meet_condition(
            ctx.conn, ctx.require_actor(), args.id, on=args.on, evidence=args.note
        )
    elif args.action == "waive":
        condition = licensing.waive_condition(
            ctx.conn, ctx.require_actor(), args.id, on=args.on, note=args.note
        )
    else:
        condition = licensing.breach_condition(
            ctx.conn, ctx.require_actor(), args.id, on=args.on, note=args.note
        )
    return Result(condition, _condition_table([condition]))


def _renewal_apply(ctx: Context, args: argparse.Namespace) -> Result:
    renewal = licensing.apply_renewal(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        applied_on=args.applied_on,
        term_starts_on=args.term_starts,
        term_expires_on=args.term_expires,
        fee_due_cents=parse_cents(args.fee, "fee"),
        new_licence_number=args.number,
    )
    return Result(renewal, _application_table([renewal], "term_starts_on", "Term from"))


def _renewal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.list_renewals(ctx.conn, licence_code=args.licence, status=args.status)
    return Result(rows, _application_table(rows, "term_starts_on", "Term from"))


def _renewal_decide(ctx: Context, args: argparse.Namespace) -> Result:
    if args.action == "approve":
        renewal = licensing.approve_renewal(
            ctx.conn, ctx.require_actor(), args.id, decided_on=args.on
        )
    elif args.action == "refuse":
        renewal = licensing.refuse_renewal(
            ctx.conn, ctx.require_actor(), args.id, decided_on=args.on, note=args.note
        )
    else:
        renewal = licensing.withdraw_renewal(
            ctx.conn, ctx.require_actor(), args.id, decided_on=args.on
        )
    return Result(renewal, _application_table([renewal], "term_starts_on", "Term from"))


def _variation_apply(ctx: Context, args: argparse.Namespace) -> Result:
    variation = licensing.apply_variation(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        description=args.description,
        applied_on=args.applied_on,
        effective_on=args.effective_on,
        fee_due_cents=parse_cents(args.fee, "fee"),
        proposed_capacity=args.capacity,
        proposed_opens_at=args.opens,
        proposed_closes_at=args.closes,
        proposed_closes_next_day=args.closes_next_day,
        proposed_holder=args.holder,
    )
    return Result(variation, _application_table([variation], "effective_on", "Effective"))


def _variation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.list_variations(ctx.conn, licence_code=args.licence, status=args.status)
    return Result(rows, _application_table(rows, "effective_on", "Effective"))


def _variation_decide(ctx: Context, args: argparse.Namespace) -> Result:
    if args.action == "approve":
        variation = licensing.approve_variation(
            ctx.conn, ctx.require_actor(), args.id, decided_on=args.on
        )
    elif args.action == "refuse":
        variation = licensing.refuse_variation(
            ctx.conn, ctx.require_actor(), args.id, decided_on=args.on, note=args.note
        )
    else:
        variation = licensing.withdraw_variation(
            ctx.conn, ctx.require_actor(), args.id, decided_on=args.on
        )
    return Result(variation, _application_table([variation], "effective_on", "Effective"))


def _inspection_record(ctx: Context, args: argparse.Namespace) -> Result:
    inspection = licensing.record_inspection(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        authority=args.authority,
        inspector=args.inspector,
        kind=args.kind,
        outcome=args.outcome,
        visited_on=args.visited_on,
        licence_code=args.licence,
        summary=args.summary,
    )
    return Result(inspection, _inspection_table([inspection]))


def _inspection_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("venue_code", "Venue"),
            ("licence_code", "Licence"),
            ("visited_on", "Visited"),
            ("kind", "Kind"),
            ("outcome", "Outcome"),
            ("status", "Status"),
            ("open_actions", "Open actions"),
            ("open_serious_actions", "Serious"),
        ],
    )


def _inspection_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.list_inspections(
        ctx.conn, venue_code=args.venue, outcome=args.outcome, status=args.status
    )
    return Result(rows, _inspection_table(rows))


def _inspection_close(ctx: Context, args: argparse.Namespace) -> Result:
    inspection = licensing.close_inspection(
        ctx.conn, ctx.require_actor(), args.id, closed_on=args.on
    )
    return Result(inspection, _inspection_table([inspection]))


def _action_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("venue_code", "Venue"),
            ("inspection_id", "Inspection"),
            ("title", "Action"),
            ("severity", "Severity"),
            ("status", "Status"),
            ("due_on", "Due"),
            ("overdue", "Overdue"),
        ],
    )


def _action_add(ctx: Context, args: argparse.Namespace) -> Result:
    action = licensing.add_inspection_action(
        ctx.conn,
        ctx.require_actor(),
        args.inspection,
        title=args.title,
        severity=args.severity,
        due_on=args.due_on,
        detail=args.detail,
    )
    return Result(action, _action_table([action]))


def _action_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.list_actions(
        ctx.conn,
        venue_code=args.venue,
        status=args.status,
        severity=args.severity,
        on=args.on,
        overdue_only=args.overdue,
    )
    return Result(rows, _action_table(rows))


def _action_set(ctx: Context, args: argparse.Namespace) -> Result:
    if args.action == "complete":
        action = licensing.complete_action(
            ctx.conn, ctx.require_actor(), args.id, on=args.on, evidence=args.note
        )
    else:
        action = licensing.waive_action(
            ctx.conn, ctx.require_actor(), args.id, on=args.on, note=args.note
        )
    return Result(action, _action_table([action]))


def _notice_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("reference", "Reference"),
            ("venue_code", "Venue"),
            ("licence_code", "Licence"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("effective_on", "Effective"),
            ("compliance_due_on", "Comply by"),
        ],
    )


def _notice_issue(ctx: Context, args: argparse.Namespace) -> Result:
    notice = licensing.issue_notice(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        kind=args.kind,
        authority=args.authority,
        reference=args.reference,
        issued_on=args.issued_on,
        effective_on=args.effective_on,
        grounds=args.grounds,
        licence_code=args.licence,
        compliance_due_on=args.due,
        required_action=args.required,
    )
    return Result(notice, _notice_table([notice]))


def _notice_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.list_notices(
        ctx.conn, venue_code=args.venue, kind=args.kind, status=args.status
    )
    return Result(rows, _notice_table(rows))


def _notice_set(ctx: Context, args: argparse.Namespace) -> Result:
    actions = {
        "appeal": licensing.appeal_notice,
        "lift": licensing.lift_notice,
        "withdraw": licensing.withdraw_notice,
    }
    notice = actions[args.action](
        ctx.conn, ctx.require_actor(), args.id, on=args.on, note=args.note
    )
    return Result(notice, _notice_table([notice]))


def _gate(ctx: Context, args: argparse.Namespace) -> Result:
    report = licensing.gate_report(
        ctx.conn,
        args.venue,
        on=args.on,
        audience=args.audience,
        finish_time=args.finish,
        finish_next_day=args.finish_next_day,
    )
    verdict = "MAY HOST" if report["may_host"] else "MAY NOT HOST"
    lines = [
        f"{report['venue_code']} on {report['on']}: {verdict}",
        f"Licences in force: {', '.join(report['licences_in_force']) or 'none'}",
        f"Capacity limit: {report['capacity_limit'] or '-'};"
        f" seats sold: {report['seats_sold']}",
    ]
    lines += [f"BLOCKER [{item['code']}] {item['message']}" for item in report["blockers"]]
    lines += [f"Warning [{item['code']}] {item['message']}" for item in report["warnings"]]
    return Result(report, "\n".join(lines), exit_code=0 if report["may_host"] else 1)


def _expiry(ctx: Context, args: argparse.Namespace) -> Result:
    rows = licensing.expiry_report(ctx.conn, on=args.on, within_days=args.within_days)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Licence"),
                ("venue_code", "Venue"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("expires_on", "Expires"),
                ("days_left", "Days left"),
                ("renewal_pending", "Renewal pending"),
            ],
        ),
    )


def _fees(ctx: Context, args: argparse.Namespace) -> Result:
    report = licensing.fee_ledger_report(ctx.conn, venue_code=args.venue, year=args.year)
    shown = [{**row, "paid": format_cents(int(row["paid_cents"]))} for row in report["rows"]]
    text = "\n".join(
        [
            table(
                shown,
                [
                    ("venue_code", "Venue"),
                    ("year", "Year"),
                    ("kind", "Fee"),
                    ("payments", "Payments"),
                    ("paid", "Paid"),
                ],
            ),
            f"Total paid: {format_cents(int(report['paid_cents']))};"
            f" outstanding: {format_cents(int(report['outstanding_cents']))}",
        ]
    )
    return Result(report, text)


def register(subparsers: Any) -> None:
    """Register the ``licensing`` command group."""
    group = add_group(subparsers, "licensing", "Venue licensing and statutory compliance")

    apply_cmd = add_command(group, "licence-apply", "Apply for a venue licence", _licence_apply)
    apply_cmd.add_argument("code")
    apply_cmd.add_argument("venue")
    apply_cmd.add_argument("kind", choices=licensing.LICENCE_KINDS)
    apply_cmd.add_argument("authority")
    apply_cmd.add_argument("holder")
    apply_cmd.add_argument("applied_on")
    apply_cmd.add_argument("--number", default="")
    apply_cmd.add_argument("--responsible", default="")
    apply_cmd.add_argument("--capacity", type=int)
    apply_cmd.add_argument("--opens")
    apply_cmd.add_argument("--closes")
    apply_cmd.add_argument("--closes-next-day", action="store_true")
    apply_cmd.add_argument("--fee", default="0")
    apply_cmd.add_argument("--notes", default="")

    listing = add_command(group, "licence-list", "List licences", _licence_list)
    listing.add_argument("--venue")
    listing.add_argument("--kind", choices=licensing.LICENCE_KINDS)
    listing.add_argument("--status", choices=licensing.LICENCE_STATUSES)

    show = add_command(group, "licence-show", "Show one licence", _licence_show)
    show.add_argument("code")

    grant = add_command(group, "licence-grant", "Grant an applied licence", _licence_grant)
    grant.add_argument("code")
    grant.add_argument("granted_on")
    grant.add_argument("expires_on")
    grant.add_argument("--number")

    for action in ("refuse", "suspend", "reinstate", "surrender", "revoke"):
        command = add_command(
            group, f"licence-{action}", f"{action.title()} a licence", _licence_status
        )
        command.add_argument("code")
        command.add_argument("on")
        command.add_argument("--note", required=True)
        command.set_defaults(action=action)

    fee = add_command(group, "fee-pay", "Pay a licence fee", _fee_pay)
    fee.add_argument("code")
    fee.add_argument("kind", choices=licensing.FEE_KINDS)
    fee.add_argument("amount")
    fee.add_argument("paid_on")
    fee.add_argument("--reference", default="")
    fee.add_argument("--renewal", type=int)
    fee.add_argument("--variation", type=int)

    condition_add = add_command(
        group, "condition-add", "Attach a licence condition", _condition_add
    )
    condition_add.add_argument("code")
    condition_add.add_argument("kind", choices=licensing.CONDITION_KINDS)
    condition_add.add_argument("title")
    condition_add.add_argument("--detail", default="")
    condition_add.add_argument("--due")

    condition_list = add_command(group, "condition-list", "List conditions", _condition_list)
    condition_list.add_argument("--licence")
    condition_list.add_argument("--status", choices=licensing.CONDITION_STATUSES)
    condition_list.add_argument("--on")

    for action in ("meet", "waive", "breach"):
        command = add_command(
            group, f"condition-{action}", f"{action.title()} a condition", _condition_set
        )
        command.add_argument("id", type=int)
        command.add_argument("on")
        command.add_argument("--note", required=True, help="evidence for meet, reason otherwise")
        command.set_defaults(action=action)

    renewal_apply = add_command(group, "renewal-apply", "Apply to renew a licence", _renewal_apply)
    renewal_apply.add_argument("code")
    renewal_apply.add_argument("applied_on")
    renewal_apply.add_argument("term_starts")
    renewal_apply.add_argument("term_expires")
    renewal_apply.add_argument("fee")
    renewal_apply.add_argument("--number", default="")

    renewal_list = add_command(group, "renewal-list", "List renewals", _renewal_list)
    renewal_list.add_argument("--licence")
    renewal_list.add_argument("--status", choices=licensing.APPLICATION_STATUSES)

    for action in ("approve", "refuse", "withdraw"):
        command = add_command(
            group, f"renewal-{action}", f"{action.title()} a renewal", _renewal_decide
        )
        command.add_argument("id", type=int)
        command.add_argument("on")
        command.add_argument("--note", default="")
        command.set_defaults(action=action)

    variation_apply = add_command(
        group, "variation-apply", "Apply to vary a licence", _variation_apply
    )
    variation_apply.add_argument("code")
    variation_apply.add_argument("kind", choices=licensing.VARIATION_KINDS)
    variation_apply.add_argument("description")
    variation_apply.add_argument("applied_on")
    variation_apply.add_argument("effective_on")
    variation_apply.add_argument("--fee", default="0")
    variation_apply.add_argument("--capacity", type=int)
    variation_apply.add_argument("--opens")
    variation_apply.add_argument("--closes")
    variation_apply.add_argument("--closes-next-day", action="store_true")
    variation_apply.add_argument("--holder", default="")

    variation_list = add_command(group, "variation-list", "List variations", _variation_list)
    variation_list.add_argument("--licence")
    variation_list.add_argument("--status", choices=licensing.APPLICATION_STATUSES)

    for action in ("approve", "refuse", "withdraw"):
        command = add_command(
            group, f"variation-{action}", f"{action.title()} a variation", _variation_decide
        )
        command.add_argument("id", type=int)
        command.add_argument("on")
        command.add_argument("--note", default="")
        command.set_defaults(action=action)

    inspection = add_command(
        group, "inspection-record", "Record an authority inspection", _inspection_record
    )
    inspection.add_argument("venue")
    inspection.add_argument("authority")
    inspection.add_argument("inspector")
    inspection.add_argument("kind", choices=licensing.INSPECTION_KINDS)
    inspection.add_argument("outcome", choices=licensing.INSPECTION_OUTCOMES)
    inspection.add_argument("visited_on")
    inspection.add_argument("--licence")
    inspection.add_argument("--summary", default="")

    inspection_list = add_command(group, "inspection-list", "List inspections", _inspection_list)
    inspection_list.add_argument("--venue")
    inspection_list.add_argument("--outcome", choices=licensing.INSPECTION_OUTCOMES)
    inspection_list.add_argument("--status", choices=("open", "closed"))

    inspection_close = add_command(
        group, "inspection-close", "Close an inspection", _inspection_close
    )
    inspection_close.add_argument("id", type=int)
    inspection_close.add_argument("on")

    action_add = add_command(group, "action-add", "Raise an inspection action", _action_add)
    action_add.add_argument("inspection", type=int)
    action_add.add_argument("title")
    action_add.add_argument("severity", choices=licensing.ACTION_SEVERITIES)
    action_add.add_argument("due_on")
    action_add.add_argument("--detail", default="")

    action_list = add_command(group, "action-list", "List inspection actions", _action_list)
    action_list.add_argument("--venue")
    action_list.add_argument("--status", choices=licensing.ACTION_STATUSES)
    action_list.add_argument("--severity", choices=licensing.ACTION_SEVERITIES)
    action_list.add_argument("--on")
    action_list.add_argument("--overdue", action="store_true")

    for action in ("complete", "waive"):
        command = add_command(
            group, f"action-{action}", f"{action.title()} an inspection action", _action_set
        )
        command.add_argument("id", type=int)
        command.add_argument("on")
        command.add_argument(
            "--note", required=True, help="evidence for complete, reason for waive"
        )
        command.set_defaults(action=action)

    notice = add_command(group, "notice-issue", "Issue an enforcement notice", _notice_issue)
    notice.add_argument("venue")
    notice.add_argument("kind", choices=licensing.NOTICE_KINDS)
    notice.add_argument("authority")
    notice.add_argument("reference")
    notice.add_argument("issued_on")
    notice.add_argument("effective_on")
    notice.add_argument("grounds")
    notice.add_argument("--licence")
    notice.add_argument("--due")
    notice.add_argument("--required", default="")

    notice_list = add_command(group, "notice-list", "List enforcement notices", _notice_list)
    notice_list.add_argument("--venue")
    notice_list.add_argument("--kind", choices=licensing.NOTICE_KINDS)
    notice_list.add_argument("--status", choices=licensing.NOTICE_STATUSES)

    for action in ("appeal", "lift", "withdraw"):
        command = add_command(group, f"notice-{action}", f"{action.title()} a notice", _notice_set)
        command.add_argument("id", type=int)
        command.add_argument("on")
        command.add_argument("--note", required=True)
        command.set_defaults(action=action)

    gate = add_command(group, "gate", "May this venue host on a date?", _gate)
    gate.add_argument("venue")
    gate.add_argument("on")
    gate.add_argument("--audience", type=int)
    gate.add_argument("--finish")
    gate.add_argument("--finish-next-day", action="store_true")

    expiry = add_command(group, "expiry", "Licences expiring inside a horizon", _expiry)
    expiry.add_argument("on")
    expiry.add_argument("--within-days", type=int, default=90)

    fees = add_command(group, "fees", "Fee ledger per venue and year", _fees)
    fees.add_argument("--venue")
    fees.add_argument("--year", type=int)
