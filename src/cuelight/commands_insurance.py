"""CLI commands for insurance policies, premium and claims."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import insurance
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents


def _policy_text(policy: dict[str, Any]) -> str:
    shown = dict(policy)
    for key in (
        "sum_insured",
        "excess",
        "premium",
        "premium_outstanding",
        "premium_refundable",
        "claims_incurred",
    ):
        shown[key] = format_cents(int(policy[f"{key}_cents"]))
    shown["scope"] = policy["venue_code"] or "organisation-wide"
    return key_values(
        shown,
        [
            ("code", "Policy"),
            ("scope", "Scope"),
            ("kind", "Kind"),
            ("insurer", "Insurer"),
            ("broker", "Broker"),
            ("policy_number", "Number"),
            ("status", "Status"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("bound_on", "Bound"),
            ("sum_insured", "Sum insured"),
            ("excess", "Excess"),
            ("premium", "Premium"),
            ("premium_outstanding", "Premium outstanding"),
            ("premium_refundable", "Premium refundable"),
            ("earned_premium_cents", "Earned premium (cents)"),
            ("renewed_from_code", "Renewed from"),
            ("open_claims", "Open claims"),
            ("claims_incurred", "Claims incurred"),
        ],
    )


def _policy_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "scope": row["venue_code"] or "ORG",
            "sum_insured": format_cents(int(row["sum_insured_cents"])),
            "outstanding": format_cents(int(row["premium_outstanding_cents"])),
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("code", "Policy"),
            ("scope", "Scope"),
            ("kind", "Kind"),
            ("insurer", "Insurer"),
            ("status", "Status"),
            ("ends_on", "Ends"),
            ("sum_insured", "Sum insured"),
            ("outstanding", "Premium owed"),
            ("open_claims", "Open claims"),
        ],
    )


def _claim_text(claim: dict[str, Any]) -> str:
    shown = dict(claim)
    for key in ("estimated", "excess", "reserve", "paid", "recovery", "incurred"):
        shown[key] = format_cents(int(claim[f"{key}_cents"]))
    return key_values(
        shown,
        [
            ("code", "Claim"),
            ("policy_code", "Policy"),
            ("venue_code", "Venue"),
            ("claimant", "Claimant"),
            ("status", "Status"),
            ("incident_on", "Incident"),
            ("notified_on", "Notified"),
            ("notification_deadline_on", "Notify by"),
            ("late_notification", "Late notification"),
            ("estimated", "Estimated"),
            ("excess", "Excess"),
            ("excess_applied_cents", "Excess applied (cents)"),
            ("reserve", "Reserve"),
            ("paid", "Paid (settlement+costs)"),
            ("recovery", "Recoveries"),
            ("incurred", "Incurred"),
            ("closed_on", "Closed"),
        ],
    )


def _claim_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "reserve": format_cents(int(row["reserve_cents"])),
            "incurred": format_cents(int(row["incurred_cents"])),
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("code", "Claim"),
            ("policy_code", "Policy"),
            ("venue_code", "Venue"),
            ("claimant", "Claimant"),
            ("status", "Status"),
            ("incident_on", "Incident"),
            ("reserve", "Reserve"),
            ("incurred", "Incurred"),
            ("late_notification", "Late"),
        ],
    )


def _policy_create(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.create_policy(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        insurer=args.insurer,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        sum_insured_cents=parse_cents(args.sum_insured, "sum_insured"),
        premium_cents=parse_cents(args.premium, "premium"),
        venue_code=args.venue,
        broker=args.broker,
        policy_number=args.number,
        excess_cents=parse_cents(args.excess, "excess"),
        instalment_count=args.instalments,
        notification_days=args.notification_days,
        notes=args.notes,
    )
    return Result(policy, _policy_text(policy))


def _policy_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.list_policies(
        ctx.conn,
        venue_code=args.venue,
        kind=args.kind,
        status=args.status,
        organisation_wide=args.organisation_wide,
    )
    return Result(rows, _policy_table(rows))


def _policy_show(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.get_policy(ctx.conn, args.code)
    return Result(policy, _policy_text(policy))


def _policy_bind(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.bind_policy(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, policy_number=args.number
    )
    return Result(policy, _policy_text(policy))


def _policy_decline(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.decline_policy(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(policy, _policy_text(policy))


def _policy_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.cancel_policy(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        kind=args.kind,
        note=args.note,
    )
    text = (
        f"Policy {policy['code']} cancelled from {args.on}; earned"
        f" {format_cents(int(policy['earned_premium_cents'] or 0))},"
        f" refundable {format_cents(int(policy['premium_refundable_cents']))},"
        f" still owed {format_cents(int(policy['premium_outstanding_cents']))}."
    )
    return Result(policy, text)


def _policy_lapse(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.lapse_policy(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(policy, _policy_text(policy))


def _policy_expire(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.expire_policy(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(policy, _policy_text(policy))


def _policy_renew(ctx: Context, args: argparse.Namespace) -> Result:
    policy = insurance.renew_policy(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        new_code=args.new_code,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        premium_cents=parse_cents(args.premium, "premium"),
        sum_insured_cents=(
            parse_cents(args.sum_insured, "sum_insured") if args.sum_insured else None
        ),
        excess_cents=parse_cents(args.excess, "excess") if args.excess else None,
        insurer=args.insurer,
        broker=args.broker,
        policy_number=args.number,
        instalment_count=args.instalments,
        notification_days=args.notification_days,
    )
    return Result(policy, _policy_text(policy))


def _premium_pay(ctx: Context, args: argparse.Namespace) -> Result:
    entry = insurance.pay_premium(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
    )
    text = (
        f"Paid {format_cents(int(entry['amount_cents']))} premium on"
        f" {entry['policy_code']};"
        f" {format_cents(int(entry['premium_outstanding_cents']))} still owed."
    )
    return Result(entry, text)


def _premium_refund(ctx: Context, args: argparse.Namespace) -> Result:
    entry = insurance.refund_premium(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
    )
    text = (
        f"Refunded {format_cents(int(entry['amount_cents']))} premium on"
        f" {entry['policy_code']};"
        f" {format_cents(int(entry['premium_refundable_cents']))} still refundable."
    )
    return Result(entry, text)


def _instalment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.list_instalments(ctx.conn, args.code, on=args.on, overdue_only=args.overdue)
    shown = [
        {
            **row,
            "amount": format_cents(int(row["amount_cents"])),
            "paid": format_cents(int(row["paid_cents"])),
            "outstanding": format_cents(int(row["outstanding_cents"])),
        }
        for row in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("sequence", "#"),
                ("kind", "Kind"),
                ("due_on", "Due"),
                ("amount", "Amount"),
                ("paid", "Paid"),
                ("outstanding", "Outstanding"),
                ("status", "Status"),
                ("overdue", "Overdue"),
            ],
        ),
    )


def _premium_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.list_premium_payments(ctx.conn, args.code)
    shown = [{**row, "amount": format_cents(int(row["amount_cents"]))} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("policy_code", "Policy"),
                ("kind", "Kind"),
                ("paid_on", "Paid"),
                ("amount", "Amount"),
                ("reference", "Reference"),
            ],
        ),
    )


def _signed_cents(value: str | None, field: str) -> int:
    """Parse a possibly negative money amount into signed cents."""
    if value is None:
        return 0
    text = value.strip()
    if text.startswith("-"):
        return -parse_cents(text[1:], field)
    return parse_cents(text, field)


def _policy_endorse(ctx: Context, args: argparse.Namespace) -> Result:
    endorsement = insurance.endorse_policy(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        effective_on=args.effective_on,
        description=args.description,
        annual_premium_delta_cents=_signed_cents(args.annual_delta, "annual_delta"),
        new_sum_insured_cents=(
            parse_cents(args.sum_insured, "sum_insured") if args.sum_insured else None
        ),
        new_excess_cents=parse_cents(args.excess, "excess") if args.excess else None,
    )
    text = (
        f"Endorsement #{endorsement['id']} on {endorsement['policy_code']}"
        f" from {endorsement['effective_on']}: premium adjustment"
        f" {format_cents(int(endorsement['adjustment_cents']))}, premium now"
        f" {format_cents(int(endorsement['premium_cents']))}."
    )
    return Result(endorsement, text)


def _endorsement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.list_endorsements(ctx.conn, args.code)
    shown = [{**row, "adjustment": format_cents(int(row["adjustment_cents"]))} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("policy_code", "Policy"),
                ("effective_on", "Effective"),
                ("description", "Description"),
                ("adjustment", "Adjustment"),
                ("new_sum_insured_cents", "Sum insured (cents)"),
                ("new_excess_cents", "Excess (cents)"),
            ],
        ),
    )


def _claim_notify(ctx: Context, args: argparse.Namespace) -> Result:
    claim = insurance.notify_claim(
        ctx.conn,
        ctx.require_actor(),
        args.policy,
        code=args.code,
        incident_on=args.incident_on,
        notified_on=args.notified_on,
        claimant=args.claimant,
        description=args.description,
        estimated_cents=parse_cents(args.estimated, "estimated"),
        venue_code=args.venue,
        claimant_contact=args.contact,
        late_reason=args.late_reason,
    )
    return Result(claim, _claim_text(claim))


def _claim_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.list_claims(
        ctx.conn, policy_code=args.policy, venue_code=args.venue, status=args.status
    )
    return Result(rows, _claim_table(rows))


def _claim_show(ctx: Context, args: argparse.Namespace) -> Result:
    claim = insurance.get_claim(ctx.conn, args.code)
    return Result(claim, _claim_text(claim))


def _claim_set(ctx: Context, args: argparse.Namespace) -> Result:
    actions = {
        "investigate": insurance.investigate_claim,
        "settle": insurance.settle_claim,
        "deny": insurance.deny_claim,
        "withdraw": insurance.withdraw_claim,
        "reopen": insurance.reopen_claim,
    }
    claim = actions[args.action](
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(claim, _claim_table([claim]))


def _claim_reserve(ctx: Context, args: argparse.Namespace) -> Result:
    claim = insurance.set_reserve(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        reserve_cents=parse_cents(args.reserve, "reserve"),
        on=args.on,
        reason=args.reason,
    )
    return Result(claim, _claim_table([claim]))


def _reserve_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.list_reserve_movements(ctx.conn, args.code)
    shown = [
        {
            **row,
            "delta": format_cents(int(row["delta_cents"])),
            "after": format_cents(int(row["reserve_after_cents"])),
        }
        for row in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("claim_code", "Claim"),
                ("kind", "Kind"),
                ("moved_on", "Moved"),
                ("delta", "Delta"),
                ("after", "Reserve after"),
                ("reason", "Reason"),
            ],
        ),
    )


def _claim_money(ctx: Context, args: argparse.Namespace) -> Result:
    if args.action == "settlement":
        entry = insurance.pay_settlement(
            ctx.conn,
            ctx.require_actor(),
            args.code,
            amount_cents=parse_cents(args.amount, "amount"),
            paid_on=args.paid_on,
            payee=args.party,
            reference=args.reference,
        )
    elif args.action == "costs":
        entry = insurance.pay_claim_costs(
            ctx.conn,
            ctx.require_actor(),
            args.code,
            amount_cents=parse_cents(args.amount, "amount"),
            paid_on=args.paid_on,
            payee=args.party,
            reference=args.reference,
        )
    else:
        entry = insurance.record_recovery(
            ctx.conn,
            ctx.require_actor(),
            args.code,
            amount_cents=parse_cents(args.amount, "amount"),
            received_on=args.paid_on,
            source=args.party,
            reference=args.reference,
        )
    text = (
        f"{entry['kind'].title()} {format_cents(int(entry['amount_cents']))}"
        f" on claim {entry['claim_code']}; reserve"
        f" {format_cents(int(entry['reserve_cents']))}, incurred"
        f" {format_cents(int(entry['incurred_cents']))}."
    )
    return Result(entry, text)


def _claim_payments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.list_claim_payments(ctx.conn, args.code)
    shown = [{**row, "amount": format_cents(int(row["amount_cents"]))} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("claim_code", "Claim"),
                ("kind", "Kind"),
                ("paid_on", "Paid"),
                ("amount", "Amount"),
                ("party", "Party"),
                ("reference", "Reference"),
            ],
        ),
    )


def _gate(ctx: Context, args: argparse.Namespace) -> Result:
    report = insurance.cover_gate(
        ctx.conn,
        args.venue,
        on=args.on,
        kind=args.kind,
        minimum_sum_insured_cents=(
            parse_cents(args.minimum_sum, "minimum_sum") if args.minimum_sum else None
        ),
    )
    verdict = "COVERED" if report["covered"] else "NOT COVERED"
    lines = [f"{report['venue_code']} {report['kind']} on {report['on']}: {verdict}"]
    if report["policy_code"]:
        lines.append(
            f"Policy {report['policy_code']}"
            f"{' (organisation-wide)' if report['organisation_wide'] else ''}:"
            f" sum insured {format_cents(int(report['sum_insured_cents']))},"
            f" excess {format_cents(int(report['excess_cents']))}"
        )
    lines += [f"BLOCKER [{item['code']}] {item['message']}" for item in report["blockers"]]
    lines += [f"Warning [{item['code']}] {item['message']}" for item in report["warnings"]]
    return Result(report, "\n".join(lines), exit_code=0 if report["covered"] else 1)


def _expiry(ctx: Context, args: argparse.Namespace) -> Result:
    rows = insurance.expiry_report(ctx.conn, on=args.on, within_days=args.within_days)
    shown = [{**row, "scope": row["venue_code"] or "ORG"} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Policy"),
                ("scope", "Scope"),
                ("kind", "Kind"),
                ("insurer", "Insurer"),
                ("ends_on", "Ends"),
                ("days_left", "Days left"),
                ("renewal_pending", "Renewal pending"),
            ],
        ),
    )


def _premium_ledger(ctx: Context, args: argparse.Namespace) -> Result:
    report = insurance.premium_ledger_report(ctx.conn, venue_code=args.venue, year=args.year)
    shown = [{**row, "amount": format_cents(int(row["amount_cents"]))} for row in report["rows"]]
    text = "\n".join(
        [
            table(
                shown,
                [
                    ("venue_code", "Venue"),
                    ("year", "Year"),
                    ("policy_kind", "Cover"),
                    ("kind", "Entry"),
                    ("entries", "Entries"),
                    ("amount", "Amount"),
                ],
            ),
            f"Net paid: {format_cents(int(report['net_paid_cents']))};"
            f" outstanding: {format_cents(int(report['outstanding_cents']))};"
            f" refundable: {format_cents(int(report['refundable_cents']))}",
        ]
    )
    return Result(report, text)


def _claims_summary(ctx: Context, args: argparse.Namespace) -> Result:
    report = insurance.claims_summary_report(
        ctx.conn, policy_code=args.policy, venue_code=args.venue, kind=args.kind
    )
    shown = [
        {
            **row,
            "scope": row["venue_code"] or "ORG",
            "premium": format_cents(int(row["premium_cents"])),
            "incurred": format_cents(int(row["incurred_cents"])),
            "loss_ratio": (
                format_bp(int(row["loss_ratio_bp"])) if row["loss_ratio_bp"] is not None else None
            ),
        }
        for row in report["rows"]
    ]
    ratio = format_bp(int(report["loss_ratio_bp"])) if report["loss_ratio_bp"] is not None else "-"
    text = "\n".join(
        [
            table(
                shown,
                [
                    ("policy_code", "Policy"),
                    ("scope", "Scope"),
                    ("kind", "Cover"),
                    ("claims", "Claims"),
                    ("open_claims", "Open"),
                    ("premium", "Premium"),
                    ("incurred", "Incurred"),
                    ("loss_ratio", "Loss ratio"),
                ],
            ),
            f"Total incurred: {format_cents(int(report['incurred_cents']))}"
            f" on premium {format_cents(int(report['premium_cents']))}"
            f" (loss ratio {ratio})",
        ]
    )
    return Result(report, text)


def register(subparsers: Any) -> None:
    """Register the ``insurance`` command group."""
    group = add_group(subparsers, "insurance", "Insurance policies, premium and claims")

    create = add_command(group, "policy-create", "Quote an insurance policy", _policy_create)
    create.add_argument("code")
    create.add_argument("kind", choices=insurance.POLICY_KINDS)
    create.add_argument("insurer")
    create.add_argument("starts_on")
    create.add_argument("ends_on")
    create.add_argument("sum_insured")
    create.add_argument("premium")
    create.add_argument("--venue", help="omit for organisation-wide cover")
    create.add_argument("--broker", default="")
    create.add_argument("--number", default="")
    create.add_argument("--excess", default="0")
    create.add_argument("--instalments", type=int, default=1)
    create.add_argument("--notification-days", type=int, default=30)
    create.add_argument("--notes", default="")

    listing = add_command(group, "policy-list", "List policies", _policy_list)
    listing.add_argument("--venue")
    listing.add_argument("--kind", choices=insurance.POLICY_KINDS)
    listing.add_argument("--status", choices=insurance.POLICY_STATUSES)
    listing.add_argument("--organisation-wide", action="store_true")

    show = add_command(group, "policy-show", "Show one policy", _policy_show)
    show.add_argument("code")

    bind = add_command(group, "policy-bind", "Bind a quoted policy", _policy_bind)
    bind.add_argument("code")
    bind.add_argument("on")
    bind.add_argument("--number")

    decline = add_command(group, "policy-decline", "Decline a quote", _policy_decline)
    decline.add_argument("code")
    decline.add_argument("on")
    decline.add_argument("--note", required=True)

    cancel = add_command(group, "policy-cancel", "Cancel a live policy", _policy_cancel)
    cancel.add_argument("code")
    cancel.add_argument("on")
    cancel.add_argument("kind", choices=insurance.CANCELLATION_KINDS)
    cancel.add_argument("--note", required=True)

    lapse = add_command(group, "policy-lapse", "Lapse for non-payment", _policy_lapse)
    lapse.add_argument("code")
    lapse.add_argument("on")
    lapse.add_argument("--note", required=True)

    expire = add_command(group, "policy-expire", "Mark a policy expired", _policy_expire)
    expire.add_argument("code")
    expire.add_argument("on")

    renew = add_command(group, "policy-renew", "Quote the renewal policy", _policy_renew)
    renew.add_argument("code")
    renew.add_argument("new_code")
    renew.add_argument("starts_on")
    renew.add_argument("ends_on")
    renew.add_argument("premium")
    renew.add_argument("--sum-insured")
    renew.add_argument("--excess")
    renew.add_argument("--insurer")
    renew.add_argument("--broker")
    renew.add_argument("--number", default="")
    renew.add_argument("--instalments", type=int, default=1)
    renew.add_argument("--notification-days", type=int)

    pay = add_command(group, "premium-pay", "Pay premium", _premium_pay)
    pay.add_argument("code")
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("--reference", default="")

    refund = add_command(group, "premium-refund", "Refund premium", _premium_refund)
    refund.add_argument("code")
    refund.add_argument("amount")
    refund.add_argument("paid_on")
    refund.add_argument("--reference", default="")

    instalments = add_command(
        group, "instalment-list", "Premium instalment schedule", _instalment_list
    )
    instalments.add_argument("code")
    instalments.add_argument("--on")
    instalments.add_argument("--overdue", action="store_true")

    premium_list = add_command(group, "premium-list", "Premium payments and refunds", _premium_list)
    premium_list.add_argument("code")

    endorse = add_command(group, "policy-endorse", "Endorse a live policy", _policy_endorse)
    endorse.add_argument("code")
    endorse.add_argument("effective_on")
    endorse.add_argument("description")
    endorse.add_argument("--annual-delta", help="signed change in the annual premium rate")
    endorse.add_argument("--sum-insured")
    endorse.add_argument("--excess")

    endorsements = add_command(
        group, "endorsement-list", "List policy endorsements", _endorsement_list
    )
    endorsements.add_argument("code")

    notify = add_command(group, "claim-notify", "Notify a claim", _claim_notify)
    notify.add_argument("policy")
    notify.add_argument("code")
    notify.add_argument("incident_on")
    notify.add_argument("notified_on")
    notify.add_argument("claimant")
    notify.add_argument("description")
    notify.add_argument("--estimated", default="0")
    notify.add_argument("--venue")
    notify.add_argument("--contact", default="")
    notify.add_argument("--late-reason", default="")

    claim_list = add_command(group, "claim-list", "List claims", _claim_list)
    claim_list.add_argument("--policy")
    claim_list.add_argument("--venue")
    claim_list.add_argument("--status", choices=insurance.CLAIM_STATUSES)

    claim_show = add_command(group, "claim-show", "Show one claim", _claim_show)
    claim_show.add_argument("code")

    for action in ("investigate", "settle", "deny", "withdraw", "reopen"):
        command = add_command(group, f"claim-{action}", f"{action.title()} a claim", _claim_set)
        command.add_argument("code")
        command.add_argument("on")
        command.add_argument(
            "--note",
            default="" if action == "investigate" else None,
            required=action != "investigate",
        )
        command.set_defaults(action=action)

    reserve = add_command(group, "claim-reserve", "Set the claim reserve", _claim_reserve)
    reserve.add_argument("code")
    reserve.add_argument("reserve")
    reserve.add_argument("on")
    reserve.add_argument("--reason", required=True)

    reserves = add_command(group, "reserve-list", "Claim reserve movements", _reserve_list)
    reserves.add_argument("code")

    for action, help_text in (
        ("settlement", "Pay settlement against the reserve"),
        ("costs", "Pay claim costs"),
        ("recovery", "Record a recovery receipt"),
    ):
        command = add_command(group, f"claim-{action}", help_text, _claim_money)
        command.add_argument("code")
        command.add_argument("amount")
        command.add_argument("paid_on")
        command.add_argument("--party", default="", help="payee, or recovery source")
        command.add_argument("--reference", default="")
        command.set_defaults(action=action)

    payments = add_command(group, "claim-payments", "Claim money ledger", _claim_payments)
    payments.add_argument("code")

    gate = add_command(group, "gate", "Is cover in force for a venue?", _gate)
    gate.add_argument("venue")
    gate.add_argument("on")
    gate.add_argument("kind", choices=insurance.POLICY_KINDS)
    gate.add_argument("--minimum-sum")

    expiry = add_command(group, "expiry", "Policies expiring inside a horizon", _expiry)
    expiry.add_argument("on")
    expiry.add_argument("--within-days", type=int, default=90)

    ledger = add_command(group, "premium-ledger", "Premium ledger per year", _premium_ledger)
    ledger.add_argument("--venue")
    ledger.add_argument("--year", type=int)

    summary = add_command(
        group, "claims-summary", "Incurred claims and loss ratio", _claims_summary
    )
    summary.add_argument("--policy")
    summary.add_argument("--venue")
    summary.add_argument("--kind", choices=insurance.POLICY_KINDS)
