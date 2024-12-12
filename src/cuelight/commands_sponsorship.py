"""CLI commands for corporate sponsorship."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import sponsorship
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _agreement_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    shown = []
    for row in rows:
        item = dict(row)
        item["total"] = format_cents(int(row["total_cents"]))
        item["cash"] = format_cents(int(row["cash_cents"]))
        item["paid"] = format_cents(int(row["net_paid_cents"]))
        item["outstanding"] = format_cents(int(row["outstanding_cash_cents"]))
        item["fulfilment"] = format_bp(int(row["fulfilment_bp"]))
        shown.append(item)
    return shown


def _agreement_table(rows: list[dict[str, Any]]) -> str:
    return table(
        _agreement_rows(rows),
        [
            ("code", "Agreement"),
            ("sponsor_code", "Sponsor"),
            ("package_code", "Package"),
            ("term_start", "From"),
            ("term_end", "To"),
            ("status", "Status"),
            ("renewal_status", "Renewal"),
            ("total", "Total"),
            ("cash", "Cash"),
            ("paid", "Paid"),
            ("outstanding", "Outstanding"),
            ("fulfilment", "Delivered"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``sponsorship`` command group."""
    group = add_group(subparsers, "sponsorship", "Corporate sponsorship")

    sponsor = add_command(group, "sponsor-add", "Register a sponsor", _sponsor_add)
    sponsor.add_argument("code")
    sponsor.add_argument("name")
    sponsor.add_argument("--sector", default="")
    sponsor.add_argument("--contact-name", default="")
    sponsor.add_argument("--contact-email", default="")
    sponsor.add_argument("--status", default="prospect", choices=sponsorship.SPONSOR_STATUSES)
    sponsor.add_argument("--notes", default="")

    sponsors = add_command(group, "sponsors", "List sponsors", _sponsor_list)
    sponsors.add_argument("--status", choices=sponsorship.SPONSOR_STATUSES)
    sponsors.add_argument("--sector")

    sponsor_show = add_command(group, "sponsor-show", "Show one sponsor", _sponsor_show)
    sponsor_show.add_argument("code")

    sponsor_status = add_command(group, "sponsor-status", "Change sponsor status", _sponsor_status)
    sponsor_status.add_argument("code")
    sponsor_status.add_argument("status", choices=sponsorship.SPONSOR_STATUSES)
    sponsor_status.add_argument("--reason", default="")

    sponsor_contact = add_command(
        group, "sponsor-contact", "Replace sponsor contact", _sponsor_contact
    )
    sponsor_contact.add_argument("code")
    sponsor_contact.add_argument("contact_name")
    sponsor_contact.add_argument("--contact-email", default="")
    sponsor_contact.add_argument("--sector")

    package = add_command(group, "package-add", "Register a package", _package_add)
    package.add_argument("code")
    package.add_argument("name")
    package.add_argument("headline_value")
    package.add_argument("--tier", default="partner", choices=sponsorship.PACKAGE_TIERS)
    package.add_argument("--max-available", type=int, default=1)
    package.add_argument("--production", default="")
    package.add_argument("--description", default="")

    packages = add_command(group, "packages", "List packages", _package_list)
    packages.add_argument("--status", choices=sponsorship.PACKAGE_STATUSES)
    packages.add_argument("--tier", choices=sponsorship.PACKAGE_TIERS)
    packages.add_argument("--production")

    package_show = add_command(group, "package-show", "Show one package", _package_show)
    package_show.add_argument("code")

    package_status = add_command(group, "package-status", "Change package status", _package_status)
    package_status.add_argument("code")
    package_status.add_argument("status", choices=sponsorship.PACKAGE_STATUSES)

    package_headline = add_command(
        group, "package-headline", "Change headline value", _package_headline
    )
    package_headline.add_argument("code")
    package_headline.add_argument("headline_value")

    package_inventory = add_command(
        group, "package-inventory", "Change inventory cap", _package_inventory
    )
    package_inventory.add_argument("code")
    package_inventory.add_argument("max_available", type=int)

    package_benefit = add_command(
        group, "package-benefit-add", "Add a template benefit", _package_benefit_add
    )
    package_benefit.add_argument("code")
    package_benefit.add_argument("kind", choices=sponsorship.BENEFIT_KINDS)
    package_benefit.add_argument("description")
    package_benefit.add_argument("--quantity", type=int, default=1)
    package_benefit.add_argument("--unit-value", default="0")

    package_benefit_remove = add_command(
        group, "package-benefit-remove", "Remove a template benefit", _package_benefit_remove
    )
    package_benefit_remove.add_argument("code")
    package_benefit_remove.add_argument("benefit_id", type=int)

    agreement = add_command(group, "agreement-add", "Open a draft agreement", _agreement_add)
    agreement.add_argument("code")
    agreement.add_argument("sponsor")
    agreement.add_argument("package")
    agreement.add_argument("term_start")
    agreement.add_argument("term_end")
    agreement.add_argument("cash")
    agreement.add_argument("--in-kind", default="0")
    agreement.add_argument("--notes", default="")

    agreements = add_command(group, "agreements", "List agreements", _agreement_list)
    agreements.add_argument("--status", choices=sponsorship.AGREEMENT_STATUSES)
    agreements.add_argument("--sponsor")
    agreements.add_argument("--package")
    agreements.add_argument("--renewal-status", choices=sponsorship.RENEWAL_STATUSES)

    agreement_show = add_command(group, "agreement-show", "Show one agreement", _agreement_show)
    agreement_show.add_argument("code")
    agreement_show.add_argument("--as-of")

    agreement_value = add_command(
        group, "agreement-value", "Renegotiate cash/in-kind", _agreement_value
    )
    agreement_value.add_argument("code")
    agreement_value.add_argument("cash")
    agreement_value.add_argument("--in-kind", default="0")

    propose = add_command(group, "propose", "Propose a draft agreement", _propose)
    propose.add_argument("code")
    propose.add_argument("on")

    decline = add_command(group, "decline", "Record a declined agreement", _decline)
    decline.add_argument("code")
    decline.add_argument("on")
    decline.add_argument("reason")

    sign = add_command(group, "sign", "Sign a proposed agreement", _sign)
    sign.add_argument("code")
    sign.add_argument("signed_on")

    activate = add_command(group, "activate", "Activate a signed agreement", _activate)
    activate.add_argument("code")
    activate.add_argument("on")

    complete = add_command(group, "complete", "Complete after term end", _complete)
    complete.add_argument("code")
    complete.add_argument("on")

    terminate = add_command(group, "terminate", "Terminate inside the term", _terminate)
    terminate.add_argument("code")
    terminate.add_argument("on")
    terminate.add_argument("reason")

    benefit = add_command(group, "benefit-add", "Promise an ad-hoc benefit", _benefit_add)
    benefit.add_argument("code")
    benefit.add_argument("kind", choices=sponsorship.BENEFIT_KINDS)
    benefit.add_argument("description")
    benefit.add_argument("due_on")
    benefit.add_argument("--quantity", type=int, default=1)
    benefit.add_argument("--unit-value", default="0")

    benefit_remove = add_command(
        group, "benefit-remove", "Drop a promised benefit", _benefit_remove
    )
    benefit_remove.add_argument("code")
    benefit_remove.add_argument("benefit_id", type=int)

    benefits = add_command(group, "benefits", "Benefits on an agreement", _benefit_list)
    benefits.add_argument("code")
    benefits.add_argument("--status", choices=sponsorship.BENEFIT_STATUSES)

    schedule = add_command(group, "benefit-schedule", "Schedule a benefit", _benefit_schedule)
    schedule.add_argument("code")
    schedule.add_argument("benefit_id", type=int)
    schedule.add_argument("scheduled_on")
    schedule.add_argument("--due-on")

    deliver = add_command(group, "benefit-deliver", "Deliver a benefit", _benefit_deliver)
    deliver.add_argument("code")
    deliver.add_argument("benefit_id", type=int)
    deliver.add_argument("delivered_on")
    deliver.add_argument("--quantity", type=int)

    waive = add_command(group, "benefit-waive", "Waive a benefit", _benefit_waive)
    waive.add_argument("code")
    waive.add_argument("benefit_id", type=int)
    waive.add_argument("on")
    waive.add_argument("reason")

    missed = add_command(group, "benefit-missed", "Mark a benefit missed", _benefit_missed)
    missed.add_argument("code")
    missed.add_argument("benefit_id", type=int)
    missed.add_argument("on")

    instalment = add_command(group, "instalment-add", "Schedule one instalment", _instalment_add)
    instalment.add_argument("code")
    instalment.add_argument("seq", type=int)
    instalment.add_argument("due_on")
    instalment.add_argument("amount")

    instalment_remove = add_command(
        group, "instalment-remove", "Drop an instalment", _instalment_remove
    )
    instalment_remove.add_argument("code")
    instalment_remove.add_argument("seq", type=int)

    generate = add_command(
        group, "instalments-generate", "Generate equal instalments", _instalments_generate
    )
    generate.add_argument("code")
    generate.add_argument("count", type=int)
    generate.add_argument("first_due_on")
    generate.add_argument("--interval-days", type=int, default=30)
    generate.add_argument("--replace", action="store_true")

    instalments = add_command(
        group, "instalments", "Instalments with FIFO states", _instalment_list
    )
    instalments.add_argument("code")
    instalments.add_argument("--as-of")

    pay = add_command(group, "pay", "Record a payment/refund", _pay)
    pay.add_argument("code")
    pay.add_argument("kind", choices=sponsorship.PAYMENT_KINDS)
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("reference")
    pay.add_argument("--method", default="bank_transfer", choices=sponsorship.PAYMENT_METHODS)
    pay.add_argument("--approved-by", default="")
    pay.add_argument("--reason", default="")

    payments = add_command(group, "payments", "Payment ledger for an agreement", _payments)
    payments.add_argument("code")
    payments.add_argument("--kind", choices=sponsorship.PAYMENT_KINDS)

    renewal = add_command(group, "renewal-status", "Move the renewal pipeline", _renewal_status)
    renewal.add_argument("code")
    renewal.add_argument("renewal_status", choices=sponsorship.RENEWAL_STATUSES)

    renew = add_command(group, "renew", "Renew into a successor agreement", _renew)
    renew.add_argument("code")
    renew.add_argument("new_code")
    renew.add_argument("term_start")
    renew.add_argument("term_end")
    renew.add_argument("--uplift-percent", default="0")

    valuation = add_command(group, "valuation", "Valuation report", _valuation)
    valuation.add_argument("--status", choices=sponsorship.AGREEMENT_STATUSES)

    add_command(group, "pipeline", "Pipeline by status", _pipeline)

    overdue = add_command(
        group, "overdue-instalments", "Overdue instalments report", _overdue_instalments
    )
    overdue.add_argument("on")

    benefits_due = add_command(group, "benefits-due", "Overdue/due-soon benefits", _benefits_due)
    benefits_due.add_argument("on")
    benefits_due.add_argument("--within-days", type=int, default=30)

    expiry = add_command(group, "expiry", "Expiry/renewal-due report", _expiry)
    expiry.add_argument("on")
    expiry.add_argument("--within-days", type=int, default=90)

    add_command(group, "sponsor-summary", "Sponsor summary report", _sponsor_summary)

    digest = add_command(group, "digest", "Sponsorship digest", _digest)
    digest.add_argument("on")


def _sponsor_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.add_sponsor(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        sector=args.sector,
        contact_name=args.contact_name,
        contact_email=args.contact_email,
        status=args.status,
        notes=args.notes,
    )
    return Result(data, f"Sponsor {data['code']} ({data['name']}) is {data['status']}.")


def _sponsor_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sponsorship.list_sponsors(ctx.conn, status=args.status, sector=args.sector)
    shown = []
    for row in rows:
        item = dict(row)
        item["committed"] = format_cents(int(row["committed_cents"]))
        item["pipeline"] = format_cents(int(row["pipeline_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Sponsor"),
                ("name", "Name"),
                ("sector", "Sector"),
                ("status", "Status"),
                ("agreements", "Agreements"),
                ("committed", "Committed"),
                ("pipeline", "Pipeline"),
            ],
        ),
    )


def _sponsor_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.get_sponsor(ctx.conn, args.code)
    lines = [
        f"Sponsor {data['code']} ({data['name']}), {data['status']},"
        f" committed {format_cents(int(data['committed_cents']))},"
        f" pipeline {format_cents(int(data['pipeline_cents']))}."
    ]
    if data["agreement_list"]:
        lines.append(_agreement_table(data["agreement_list"]))
    return Result(data, "\n".join(lines))


def _sponsor_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.set_sponsor_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Sponsor {data['code']} is now {data['status']}.")


def _sponsor_contact(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.update_sponsor_contact(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        contact_name=args.contact_name,
        contact_email=args.contact_email,
        sector=args.sector,
    )
    return Result(data, f"Sponsor {data['code']} contact is now {data['contact_name']}.")


def _package_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.add_package(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        tier=args.tier,
        headline_value_cents=parse_cents(args.headline_value, "headline value"),
        max_available=args.max_available,
        production_code=args.production,
        description=args.description,
    )
    return Result(
        data,
        f"Package {data['code']} ({data['tier']}) registered (draft), headline"
        f" {format_cents(int(data['headline_value_cents']))},"
        f" at most {data['max_available']} overlapping.",
    )


def _package_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sponsorship.list_packages(
        ctx.conn, status=args.status, tier=args.tier, production_code=args.production
    )
    shown = []
    for row in rows:
        item = dict(row)
        item["headline"] = format_cents(int(row["headline_value_cents"]))
        item["benefit_value"] = format_cents(int(row["benefit_value_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Package"),
                ("name", "Name"),
                ("tier", "Tier"),
                ("headline", "Headline"),
                ("benefit_value", "Benefits"),
                ("max_available", "Cap"),
                ("slots_taken", "Taken"),
                ("slots_available", "Free"),
                ("status", "Status"),
                ("production_code", "Production"),
            ],
        ),
    )


def _package_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.get_package(ctx.conn, args.code)
    lines = [
        f"Package {data['code']} ({data['tier']}, {data['status']}), headline"
        f" {format_cents(int(data['headline_value_cents']))}, benefit template"
        f" {format_cents(int(data['benefit_value_cents']))}"
        f" ({format_bp(int(data['benefit_value_bp']))} of headline),"
        f" {data['slots_taken']}/{data['max_available']} slots taken."
    ]
    if data["benefits"]:
        shown = []
        for row in data["benefits"]:
            item = dict(row)
            item["unit_value"] = format_cents(int(row["unit_value_cents"]))
            item["total_value"] = format_cents(int(row["total_value_cents"]))
            shown.append(item)
        lines.append(
            table(
                shown,
                [
                    ("id", "ID"),
                    ("kind", "Kind"),
                    ("description", "Benefit"),
                    ("quantity", "Qty"),
                    ("unit_value", "Unit"),
                    ("total_value", "Value"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _package_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.set_package_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Package {data['code']} is now {data['status']}.")


def _package_headline(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.set_package_headline(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        parse_cents(args.headline_value, "headline value"),
    )
    return Result(
        data,
        f"Package {data['code']} headline now"
        f" {format_cents(int(data['headline_value_cents']))}.",
    )


def _package_inventory(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.set_package_inventory(
        ctx.conn, ctx.require_actor(), args.code, args.max_available
    )
    return Result(
        data, f"Package {data['code']} allows {data['max_available']} overlapping agreement(s)."
    )


def _package_benefit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.add_package_benefit(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        description=args.description,
        quantity=args.quantity,
        unit_value_cents=parse_cents(args.unit_value, "unit value"),
    )
    return Result(
        data,
        f"Template benefit {data['benefit_id']} added to {data['code']}; template now"
        f" {format_cents(int(data['benefit_value_cents']))}.",
    )


def _package_benefit_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.remove_package_benefit(
        ctx.conn, ctx.require_actor(), args.code, args.benefit_id
    )
    return Result(data, f"Template benefit removed from {data['code']}.")


def _agreement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.create_agreement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        sponsor_code=args.sponsor,
        package_code=args.package,
        term_start=args.term_start,
        term_end=args.term_end,
        cash_cents=parse_cents(args.cash, "cash"),
        in_kind_cents=parse_cents(args.in_kind, "in-kind"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Agreement {data['code']} draft: {data['sponsor_code']} on"
        f" {data['package_code']}, total {format_cents(int(data['total_cents']))}"
        f" (cash {format_cents(int(data['cash_cents']))}, in-kind"
        f" {format_cents(int(data['in_kind_cents']))}),"
        f" {data['term_start']} to {data['term_end']}.",
    )


def _agreement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sponsorship.list_agreements(
        ctx.conn,
        status=args.status,
        sponsor_code=args.sponsor,
        package_code=args.package,
        renewal_status=args.renewal_status,
    )
    return Result(rows, _agreement_table(rows))


def _agreement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.get_agreement(ctx.conn, args.code, as_of=args.as_of)
    lines = [_agreement_table([data])]
    if data["benefits"]:
        shown = []
        for row in data["benefits"]:
            item = dict(row)
            item["total_value"] = format_cents(int(row["total_value_cents"]))
            shown.append(item)
        lines.append(
            table(
                shown,
                [
                    ("id", "Benefit"),
                    ("kind", "Kind"),
                    ("description", "Description"),
                    ("quantity", "Qty"),
                    ("delivered_quantity", "Delivered"),
                    ("total_value", "Value"),
                    ("due_on", "Due"),
                    ("status", "Status"),
                ],
            )
        )
    if data["instalments"]:
        shown = []
        for row in data["instalments"]:
            item = dict(row)
            item["amount"] = format_cents(int(row["amount_cents"]))
            item["outstanding"] = format_cents(int(row["outstanding_cents"]))
            shown.append(item)
        lines.append(
            table(
                shown,
                [
                    ("seq", "Seq"),
                    ("due_on", "Due"),
                    ("amount", "Amount"),
                    ("outstanding", "Outstanding"),
                    ("state", "State"),
                ],
            )
        )
    if data["payments"]:
        shown = []
        for row in data["payments"]:
            item = dict(row)
            item["amount"] = format_cents(int(row["amount_cents"]))
            shown.append(item)
        lines.append(
            table(
                shown,
                [
                    ("paid_on", "Paid"),
                    ("kind", "Kind"),
                    ("amount", "Amount"),
                    ("method", "Method"),
                    ("reference", "Reference"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _agreement_value(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.set_agreement_value(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        cash_cents=parse_cents(args.cash, "cash"),
        in_kind_cents=parse_cents(args.in_kind, "in-kind"),
    )
    return Result(
        data, f"Agreement {data['code']} total now {format_cents(int(data['total_cents']))}."
    )


def _propose(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.propose_agreement(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(data, f"Agreement {data['code']} proposed on {data['proposed_on']}.")


def _decline(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.decline_agreement(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(data, f"Agreement {data['code']} declined: {data['decline_reason']}.")


def _sign(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.sign_agreement(
        ctx.conn, ctx.require_actor(), args.code, signed_on=args.signed_on
    )
    return Result(
        data,
        f"Agreement {data['code']} signed {data['signed_on']};"
        f" {data['benefits_snapshotted']} benefit(s) snapshotted.",
    )


def _activate(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.activate_agreement(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(data, f"Agreement {data['code']} active from {data['activated_on']}.")


def _complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.complete_agreement(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Agreement {data['code']} completed; {data['benefits_missed']} benefit(s) missed,"
        f" outstanding cash {format_cents(int(data['outstanding_cash_cents']))}.",
        exit_code=1 if int(data["outstanding_cash_cents"]) > 0 else 0,
    )


def _terminate(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.terminate_agreement(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(
        data,
        f"Agreement {data['code']} terminated {data['terminated_on']};"
        f" {data['benefits_missed']} benefit(s) missed,"
        f" {data['benefits_waived']} waived.",
    )


def _benefit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.add_benefit(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        description=args.description,
        quantity=args.quantity,
        unit_value_cents=parse_cents(args.unit_value, "unit value"),
        due_on=args.due_on,
    )
    return Result(data, f"Benefit {data['benefit_id']} promised on {data['code']}.")


def _benefit_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.remove_benefit(ctx.conn, ctx.require_actor(), args.code, args.benefit_id)
    return Result(data, f"Benefit removed from {data['code']}.")


def _benefit_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sponsorship.list_benefits(ctx.conn, args.code, status=args.status)
    shown = []
    for row in rows:
        item = dict(row)
        item["remaining_value"] = format_cents(int(row["remaining_value_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "Benefit"),
                ("kind", "Kind"),
                ("description", "Description"),
                ("quantity", "Qty"),
                ("delivered_quantity", "Delivered"),
                ("remaining_value", "Owing value"),
                ("due_on", "Due"),
                ("status", "Status"),
            ],
        ),
    )


def _benefit_schedule(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.schedule_benefit(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.benefit_id,
        scheduled_on=args.scheduled_on,
        due_on=args.due_on,
    )
    return Result(data, f"Benefit {args.benefit_id} scheduled {args.scheduled_on}.")


def _benefit_deliver(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.deliver_benefit(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.benefit_id,
        delivered_on=args.delivered_on,
        quantity=args.quantity,
    )
    state = "fully delivered" if data["benefit_complete"] else "partly delivered"
    return Result(
        data,
        f"Benefit {args.benefit_id} {state}; fulfilment"
        f" {format_bp(int(data['fulfilment_bp']))}.",
    )


def _benefit_waive(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.waive_benefit(
        ctx.conn, ctx.require_actor(), args.code, args.benefit_id, on=args.on, reason=args.reason
    )
    return Result(data, f"Benefit {args.benefit_id} waived on {data['code']}.")


def _benefit_missed(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.mark_benefit_missed(
        ctx.conn, ctx.require_actor(), args.code, args.benefit_id, on=args.on
    )
    return Result(data, f"Benefit {args.benefit_id} marked missed on {data['code']}.", exit_code=1)


def _instalment_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.add_instalment(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        seq=args.seq,
        due_on=args.due_on,
        amount_cents=parse_cents(args.amount, "amount"),
    )
    return Result(
        data,
        f"Instalment {args.seq} scheduled on {data['code']}; schedule"
        f" {format_cents(int(data['scheduled_cents']))} of"
        f" {format_cents(int(data['cash_cents']))} cash.",
    )


def _instalment_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.remove_instalment(ctx.conn, ctx.require_actor(), args.code, args.seq)
    return Result(data, f"Instalment {args.seq} dropped from {data['code']}.")


def _instalments_generate(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.generate_instalments(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        count=args.count,
        first_due_on=args.first_due_on,
        interval_days=args.interval_days,
        replace=args.replace,
    )
    return Result(
        data,
        f"{args.count} instalment(s) generated on {data['code']} totalling"
        f" {format_cents(int(data['scheduled_cents']))}.",
    )


def _instalment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sponsorship.list_instalments(ctx.conn, args.code, as_of=args.as_of)
    shown = []
    for row in rows:
        item = dict(row)
        item["amount"] = format_cents(int(row["amount_cents"]))
        item["allocated"] = format_cents(int(row["allocated_cents"]))
        item["outstanding"] = format_cents(int(row["outstanding_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("seq", "Seq"),
                ("due_on", "Due"),
                ("amount", "Amount"),
                ("allocated", "Allocated"),
                ("outstanding", "Outstanding"),
                ("state", "State"),
                ("days_overdue", "Days overdue"),
            ],
        ),
        exit_code=1 if any(r["state"] == "overdue" for r in rows) else 0,
    )


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
        method=args.method,
        approved_by=args.approved_by,
        reason=args.reason,
    )
    return Result(
        data,
        f"{args.kind} recorded on {data['code']}; net paid"
        f" {format_cents(int(data['net_paid_cents']))} of"
        f" {format_cents(int(data['cash_cents']))} cash.",
    )


def _payments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sponsorship.list_payments(ctx.conn, args.code, kind=args.kind)
    shown = []
    for row in rows:
        item = dict(row)
        item["amount"] = format_cents(int(row["amount_cents"]))
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("paid_on", "Paid"),
                ("kind", "Kind"),
                ("amount", "Amount"),
                ("method", "Method"),
                ("reference", "Reference"),
                ("approved_by", "Approved by"),
            ],
        ),
    )


def _renewal_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.set_renewal_status(
        ctx.conn, ctx.require_actor(), args.code, args.renewal_status
    )
    return Result(data, f"Agreement {data['code']} renewal is {data['renewal_status']}.")


def _renew(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.renew_agreement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        new_code=args.new_code,
        term_start=args.term_start,
        term_end=args.term_end,
        uplift_bp=parse_percent_bp(args.uplift_percent, "uplift percent"),
    )
    return Result(
        data,
        f"Agreement {args.code} renewed as {data['code']}: total"
        f" {format_cents(int(data['total_cents']))},"
        f" {data['term_start']} to {data['term_end']} (draft).",
    )


def _valuation(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.valuation_report(ctx.conn, status=args.status)
    shown = []
    for row in data["rows"]:
        item = dict(row)
        item["total"] = format_cents(int(row["total_cents"]))
        item["promised"] = format_cents(int(row["benefits_promised_value_cents"]))
        item["delivered"] = format_cents(int(row["benefits_delivered_value_cents"]))
        item["fulfilment"] = format_bp(int(row["fulfilment_bp"]))
        item["discount"] = format_bp(int(row["discount_bp"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("code", "Agreement"),
            ("sponsor_code", "Sponsor"),
            ("package_code", "Package"),
            ("status", "Status"),
            ("total", "Total"),
            ("discount", "Discount"),
            ("promised", "Promised"),
            ("delivered", "Delivered"),
            ("fulfilment", "Fulfilment"),
        ],
    )
    text += (
        f"\nTotal {format_cents(int(data['total_cents']))} (cash"
        f" {format_cents(int(data['cash_cents']))}, in-kind"
        f" {format_cents(int(data['in_kind_cents']))}); fulfilment"
        f" {format_bp(int(data['fulfilment_bp']))}."
    )
    return Result(data, text)


def _pipeline(ctx: Context, _args: argparse.Namespace) -> Result:
    data = sponsorship.pipeline_report(ctx.conn)
    rows = []
    for status, values in data["by_status"].items():
        rows.append({"status": status, **values, "total": format_cents(int(values["total_cents"]))})
    text = table(
        rows,
        [("status", "Status"), ("agreements", "Agreements"), ("total", "Value")],
    )
    text += (
        f"\nPipeline {format_cents(int(data['pipeline_value_cents']))}; committed"
        f" {format_cents(int(data['committed_value_cents']))}."
    )
    return Result(data, text)


def _overdue_instalments(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.overdue_instalments_report(ctx.conn, on=args.on)
    shown = []
    for row in data["rows"]:
        item = dict(row)
        item["outstanding"] = format_cents(int(row["outstanding_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("agreement_code", "Agreement"),
            ("sponsor_code", "Sponsor"),
            ("seq", "Seq"),
            ("due_on", "Due"),
            ("outstanding", "Outstanding"),
            ("days_overdue", "Days overdue"),
        ],
    )
    text += (
        f"\n{data['overdue_count']} overdue instalment(s) totalling"
        f" {format_cents(int(data['overdue_cents']))}."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)


def _benefits_due(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.benefits_due_report(ctx.conn, on=args.on, within_days=args.within_days)
    shown = []
    for row in data["overdue"] + data["due_soon"]:
        item = dict(row)
        item["remaining_value"] = format_cents(int(row["remaining_value_cents"]))
        item["when"] = (
            f"{row['days_overdue']}d overdue"
            if "days_overdue" in row
            else f"due in {row['days_until_due']}d"
        )
        shown.append(item)
    text = table(
        shown,
        [
            ("agreement_code", "Agreement"),
            ("sponsor_code", "Sponsor"),
            ("kind", "Kind"),
            ("description", "Benefit"),
            ("due_on", "Due"),
            ("when", "When"),
            ("remaining_value", "Owing value"),
        ],
    )
    text += (
        f"\n{data['overdue_count']} overdue benefit(s) worth"
        f" {format_cents(int(data['overdue_value_cents']))};"
        f" {data['due_soon_count']} due within {data['within_days']} days."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)


def _expiry(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.expiry_report(ctx.conn, on=args.on, within_days=args.within_days)
    shown = []
    for row in data["rows"]:
        item = dict(row)
        item["total"] = format_cents(int(row["total_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("code", "Agreement"),
            ("sponsor_code", "Sponsor"),
            ("package_code", "Package"),
            ("term_end", "Ends"),
            ("days_to_end", "Days left"),
            ("total", "Total"),
            ("renewal_status", "Renewal"),
        ],
    )
    text += (
        f"\n{data['expiring_count']} agreement(s) expiring within"
        f" {data['within_days']} days, worth"
        f" {format_cents(int(data['expiring_value_cents']))}."
    )
    return Result(data, text)


def _sponsor_summary(ctx: Context, _args: argparse.Namespace) -> Result:
    data = sponsorship.sponsor_summary_report(ctx.conn)
    shown = []
    for row in data["rows"]:
        item = dict(row)
        item["committed"] = format_cents(int(row["committed_cents"]))
        item["pipeline"] = format_cents(int(row["pipeline_cents"]))
        item["outstanding"] = format_cents(int(row["outstanding_cash_cents"]))
        shown.append(item)
    return Result(
        data,
        table(
            shown,
            [
                ("code", "Sponsor"),
                ("name", "Name"),
                ("status", "Status"),
                ("live_agreements", "Live"),
                ("committed", "Committed"),
                ("pipeline", "Pipeline"),
                ("outstanding", "Outstanding"),
            ],
        ),
    )


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = sponsorship.digest(ctx.conn, on=args.on)
    counts = (
        ", ".join(
            f"{status} {values['agreements']}"
            for status, values in data["by_status"].items()
            if values["agreements"]
        )
        or "no agreements"
    )
    text = (
        f"Sponsorship {data['on']}: {counts}. Pipeline"
        f" {format_cents(int(data['pipeline_value_cents']))}, committed"
        f" {format_cents(int(data['committed_value_cents']))}, overdue instalments"
        f" {format_cents(int(data['overdue_instalment_cents']))}"
        f" ({data['overdue_instalment_count']}), overdue benefits"
        f" {data['overdue_benefit_count']}, expiring in 90 days"
        f" {data['expiring_90d_count']}, live fulfilment"
        f" {format_bp(int(data['live_fulfilment_bp']))}."
    )
    return Result(
        data,
        text,
        exit_code=1 if data["overdue_instalment_count"] or data["overdue_benefit_count"] else 0,
    )
