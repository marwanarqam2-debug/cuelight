"""CLI commands for artist immigration and work permits."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import immigration
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _money(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    shown = dict(row)
    for key in keys:
        if shown.get(key) is not None:
            shown[key] = format_cents(int(shown[key]))
    return shown


def _licence_text(licence: dict[str, Any]) -> str:
    return key_values(
        licence,
        [
            ("code", "Licence"),
            ("holder_name", "Holder"),
            ("licence_number", "Number"),
            ("status", "Status"),
            ("rating", "Rating"),
            ("issued_on", "Issued"),
            ("expires_on", "Expires"),
            ("allocation_total", "Allocation"),
            ("allocation_used", "Used"),
            ("allocation_left", "Left"),
            ("authorising_officer", "Authorising officer"),
        ],
    )


def _application_text(application: dict[str, Any]) -> str:
    shown = _money(
        application,
        "salary_cents",
        "fees_due_cents",
        "fees_paid_cents",
        "fees_refund_pending_cents",
        "fees_refunded_cents",
    )
    shown["gaps"] = "; ".join(application["coverage_gaps"]) or "-"
    return key_values(
        shown,
        [
            ("code", "Application"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("production_code", "Production"),
            ("route", "Route"),
            ("status", "Status"),
            ("job_title", "Job"),
            ("salary_cents", "Salary"),
            ("engagement_starts_on", "Engagement starts"),
            ("engagement_ends_on", "Engagement ends"),
            ("licence_code", "Sponsor licence"),
            ("certificate_code", "Certificate"),
            ("certificate_reference", "Certificate ref"),
            ("passport_country", "Passport"),
            ("passport_expires_on", "Passport expires"),
            ("submitted_on", "Submitted"),
            ("decided_on", "Decided"),
            ("valid_from", "Valid from"),
            ("valid_until", "Valid until"),
            ("gaps", "Coverage gaps"),
            ("appeal_by_on", "Appeal by"),
            ("entered_on", "Entered"),
            ("dependants", "Dependants"),
            ("fees_due_cents", "Fees due"),
            ("fees_paid_cents", "Fees paid"),
            ("fees_refund_pending_cents", "Refunds pending"),
        ],
    )


def _licence_add(ctx: Context, args: argparse.Namespace) -> Result:
    licence = immigration.create_licence(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        holder_name=args.holder_name,
        licence_number=args.licence_number,
        allocation_total=args.allocation,
        authorising_officer=args.officer,
        notes=args.notes,
    )
    return Result(licence, _licence_text(licence))


def _licence_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.list_licences(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Licence"),
                ("holder_name", "Holder"),
                ("status", "Status"),
                ("rating", "Rating"),
                ("expires_on", "Expires"),
                ("allocation_total", "Allocation"),
                ("allocation_left", "Left"),
            ],
        ),
    )


def _licence_show(ctx: Context, args: argparse.Namespace) -> Result:
    licence = immigration.get_licence(ctx.conn, args.code)
    return Result(licence, _licence_text(licence))


def _licence_status(ctx: Context, args: argparse.Namespace) -> Result:
    licence = immigration.set_licence_status(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.status,
        on=args.on,
        licence_number=args.licence_number,
        issued_on=args.issued_on,
        expires_on=args.expires_on,
        rating=args.rating,
        allocation_total=args.allocation,
        note=args.note,
    )
    return Result(licence, _licence_text(licence))


def _licence_allocation(ctx: Context, args: argparse.Namespace) -> Result:
    licence = immigration.set_licence_allocation(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        allocation_total=args.allocation,
        on=args.on,
    )
    return Result(licence, _licence_text(licence))


def _application_add(ctx: Context, args: argparse.Namespace) -> Result:
    application = immigration.create_application(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        person_code=args.person,
        route=args.route,
        engagement_starts_on=args.starts_on,
        engagement_ends_on=args.ends_on,
        production_code=args.production,
        licence_code=args.licence,
        job_title=args.job_title,
        salary_cents=parse_cents(args.salary, "salary"),
        passport_country=args.passport_country,
        passport_expires_on=args.passport_expires,
        in_country=args.in_country,
        notes=args.notes,
    )
    return Result(application, _application_text(application))


def _application_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.list_applications(
        ctx.conn,
        person_code=args.person,
        production_code=args.production,
        status=args.status,
        route=args.route,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Application"),
                ("person_code", "Person"),
                ("route", "Route"),
                ("status", "Status"),
                ("engagement_starts_on", "Starts"),
                ("engagement_ends_on", "Ends"),
                ("valid_until", "Valid until"),
            ],
        ),
    )


def _application_show(ctx: Context, args: argparse.Namespace) -> Result:
    application = immigration.get_application(ctx.conn, args.code)
    return Result(application, _application_text(application))


def _quote(ctx: Context, args: argparse.Namespace) -> Result:
    quote = immigration.quote_fees(ctx.conn, args.code)
    shown = [_money(line, "amount_cents") for line in quote["lines"]]
    text = table(shown, [("kind", "Fee"), ("amount_cents", "Amount")])
    text += f"\nTotal: {format_cents(int(quote['total_cents']))}"
    return Result(quote, text)


def _check_submission(ctx: Context, args: argparse.Namespace) -> Result:
    answer = immigration.check_submission(ctx.conn, args.code, on=args.on)
    if answer["ready"]:
        return Result(answer, f"{answer['application_code']} is ready to submit.")
    reasons = "; ".join(str(r) for r in answer["reasons"])
    return Result(answer, f"{answer['application_code']} is not ready: {reasons}.", exit_code=1)


def _certificate_assign(ctx: Context, args: argparse.Namespace) -> Result:
    certificate = immigration.assign_certificate(
        ctx.conn,
        ctx.require_actor(),
        args.application,
        code=args.code,
        reference=args.reference,
        assigned_on=args.assigned_on,
    )
    return Result(
        certificate,
        f"Certificate {certificate['code']} ({certificate['reference']}) assigned"
        f" to {certificate['application_code']}, valid to {certificate['valid_until']}.",
    )


def _certificate_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    certificate = immigration.withdraw_certificate(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(certificate, f"Certificate {certificate['code']} withdrawn.")


def _certificate_expire(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.expire_certificates(ctx.conn, ctx.require_actor(), on=args.on)
    return Result(rows, f"Expired {len(rows)} certificate(s).")


def _certificate_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.list_certificates(ctx.conn, licence_code=args.licence, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Certificate"),
                ("reference", "Reference"),
                ("application_code", "Application"),
                ("person_code", "Person"),
                ("status", "Status"),
                ("assigned_on", "Assigned"),
                ("valid_until", "Valid until"),
            ],
        ),
    )


def _dependant_add(ctx: Context, args: argparse.Namespace) -> Result:
    dependant = immigration.add_dependant(
        ctx.conn,
        ctx.require_actor(),
        args.application,
        full_name=args.full_name,
        relation=args.relation,
        date_of_birth=args.date_of_birth,
        passport_expires_on=args.passport_expires,
    )
    return Result(
        dependant,
        f"Dependant #{dependant['id']} {dependant['full_name']}"
        f" ({dependant['relation']}) on {dependant['application_code']}.",
    )


def _dependant_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    dependant = immigration.withdraw_dependant(
        ctx.conn, ctx.require_actor(), args.dependant_id, on=args.on
    )
    return Result(dependant, f"Dependant #{dependant['id']} withdrawn.")


def _dependant_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.list_dependants(ctx.conn, args.application)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("full_name", "Name"),
                ("relation", "Relation"),
                ("date_of_birth", "Born"),
                ("status", "Status"),
            ],
        ),
    )


def _fee_add(ctx: Context, args: argparse.Namespace) -> Result:
    fee = immigration.record_fee(
        ctx.conn,
        ctx.require_actor(),
        args.application,
        code=args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        due_on=args.due_on,
        notes=args.notes,
    )
    return Result(
        fee,
        f"Fee {fee['code']} {format_cents(int(fee['amount_cents']))}"
        f" ({fee['kind']}) due {fee['due_on']}.",
    )


def _fees_charge(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.charge_quoted_fees(
        ctx.conn, ctx.require_actor(), args.application, due_on=args.due_on
    )
    shown = [_money(r, "amount_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Fee"),
                ("kind", "Kind"),
                ("amount_cents", "Amount"),
                ("due_on", "Due"),
                ("status", "Status"),
            ],
        ),
    )


def _fee_advance(ctx: Context, args: argparse.Namespace) -> Result:
    fee = immigration.advance_fee(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        outcome=args.outcome,
        on=args.on,
        reference=args.reference,
        note=args.note,
    )
    return Result(fee, f"Fee {fee['code']} is {fee['status']}.")


def _fee_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.list_fees(ctx.conn, args.application, status=args.status)
    shown = [_money(r, "amount_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Fee"),
                ("kind", "Kind"),
                ("amount_cents", "Amount"),
                ("due_on", "Due"),
                ("status", "Status"),
                ("paid_on", "Paid"),
            ],
        ),
    )


def _application_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "submit":
        application = immigration.submit_application(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "biometrics":
        application = immigration.record_biometrics(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "withdraw":
        application = immigration.withdraw_application(
            ctx.conn, actor, args.code, on=args.on, note=args.note
        )
    elif args.action == "arrival":
        application = immigration.record_arrival(ctx.conn, actor, args.code, entered_on=args.on)
    else:  # appeal-lodge
        application = immigration.lodge_appeal(
            ctx.conn, actor, args.code, on=args.on, grounds=args.note
        )
    return Result(application, _application_text(application))


def _application_decide(ctx: Context, args: argparse.Namespace) -> Result:
    application = immigration.decide_application(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        outcome=args.outcome,
        on=args.on,
        valid_from=args.valid_from,
        valid_until=args.valid_until,
        conditions=args.conditions,
        refusal_reasons=args.reasons,
    )
    return Result(application, _application_text(application))


def _appeal_decide(ctx: Context, args: argparse.Namespace) -> Result:
    application = immigration.decide_appeal(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        outcome=args.outcome,
        on=args.on,
        note=args.note,
    )
    return Result(application, _application_text(application))


def _application_curtail(ctx: Context, args: argparse.Namespace) -> Result:
    application = immigration.curtail_application(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        new_valid_until=args.new_valid_until,
        reason=args.reason,
    )
    return Result(application, _application_text(application))


def _applications_expire(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.expire_applications(ctx.conn, ctx.require_actor(), on=args.on)
    return Result(rows, f"Expired {len(rows)} application(s).")


def _check_record(ctx: Context, args: argparse.Namespace) -> Result:
    check = immigration.record_check(
        ctx.conn,
        ctx.require_actor(),
        args.person,
        kind=args.kind,
        outcome=args.outcome,
        checked_on=args.checked_on,
        permission_until=args.permission_until,
        follow_up_on=args.follow_up_on,
        application_code=args.application,
        notes=args.notes,
    )
    return Result(
        check,
        f"Right-to-work check #{check['id']} for {check['person_code']}:"
        f" {check['outcome']} to {check['permission_until'] or '-'}.",
    )


def _check_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.list_checks(ctx.conn, args.person, outcome=args.outcome)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("person_code", "Person"),
                ("kind", "Kind"),
                ("outcome", "Outcome"),
                ("checked_on", "Checked"),
                ("permission_until", "Permission to"),
                ("follow_up_on", "Follow up"),
            ],
        ),
    )


def _cover(ctx: Context, args: argparse.Namespace) -> Result:
    answer = immigration.cover_check(
        ctx.conn, args.person, starts_on=args.starts_on, ends_on=args.ends_on
    )
    if answer["covered"]:
        return Result(
            answer,
            f"{answer['person_code']} is covered {answer['starts_on']}"
            f" to {answer['ends_on']} ({answer['application_code']}).",
        )
    reasons = "; ".join(str(r) for r in answer["reasons"])
    return Result(answer, f"{answer['person_code']} is not covered: {reasons}.", exit_code=1)


def _event_record(ctx: Context, args: argparse.Namespace) -> Result:
    event = immigration.record_event(
        ctx.conn,
        ctx.require_actor(),
        kind=args.kind,
        occurred_on=args.occurred_on,
        application_code=args.application,
        licence_code=args.licence,
        notes=args.notes,
    )
    return Result(
        event,
        f"Event #{event['id']} ({event['kind']}) due {event['due_on']}.",
    )


def _event_report(ctx: Context, args: argparse.Namespace) -> Result:
    event = immigration.report_event(ctx.conn, ctx.require_actor(), args.event_id, on=args.on)
    late = int(event["late_days"])
    suffix = f" ({late} day(s) late)" if late else ""
    return Result(event, f"Event #{event['id']} reported{suffix}.")


def _event_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.list_events(
        ctx.conn,
        application_code=args.application,
        overdue_on=args.overdue_on,
        unreported=args.unreported,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("kind", "Kind"),
                ("application_code", "Application"),
                ("licence_code", "Licence"),
                ("occurred_on", "Occurred"),
                ("due_on", "Due"),
                ("reported_on", "Reported"),
                ("late_days", "Late"),
            ],
        ),
    )


def _horizon(ctx: Context, args: argparse.Namespace) -> Result:
    rows = immigration.expiry_horizon(ctx.conn, on=args.on, within_days=args.within_days)
    return Result(
        rows,
        table(
            rows,
            [
                ("kind", "Kind"),
                ("label", "Item"),
                ("expires_on", "Expires"),
                ("days_until_expiry", "Days"),
                ("expired", "Expired"),
            ],
        ),
    )


def _pipeline(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = immigration.pipeline_report(ctx.conn)
    return Result(
        rows,
        table(
            rows,
            [
                ("route", "Route"),
                ("status", "Status"),
                ("applications", "Applications"),
            ],
        ),
    )


def _costs(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = immigration.costs_report(ctx.conn)
    shown = [_money(r, "paid_cents", "refunded_cents", "due_cents", "net_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("production_code", "Production"),
                ("paid_cents", "Paid"),
                ("refunded_cents", "Refunded"),
                ("due_cents", "Due"),
                ("net_cents", "Net"),
            ],
        ),
    )


def _allocation(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = immigration.allocation_report(ctx.conn)
    return Result(
        rows,
        table(
            rows,
            [
                ("licence_code", "Licence"),
                ("status", "Status"),
                ("rating", "Rating"),
                ("allocation_total", "Allocation"),
                ("allocation_used", "Used"),
                ("allocation_left", "Left"),
                ("expires_on", "Expires"),
            ],
        ),
    )


def register(subparsers: Any) -> None:
    """Register the ``immigration`` command group."""
    group = add_group(subparsers, "immigration", "Artist immigration and work permits")

    licence_add = add_command(group, "licence-add", "Record a sponsor licence", _licence_add)
    licence_add.add_argument("code")
    licence_add.add_argument("holder_name")
    licence_add.add_argument("--licence-number", default="")
    licence_add.add_argument("--allocation", type=int, default=0)
    licence_add.add_argument("--officer", default="")
    licence_add.add_argument("--notes", default="")

    licence_list = add_command(group, "licence-list", "List sponsor licences", _licence_list)
    licence_list.add_argument("--status", choices=immigration.LICENCE_STATUSES)

    licence_show = add_command(group, "licence-show", "Show one licence", _licence_show)
    licence_show.add_argument("code")

    licence_status = add_command(group, "licence-status", "Change licence status", _licence_status)
    licence_status.add_argument("code")
    licence_status.add_argument("status", choices=immigration.LICENCE_STATUSES)
    licence_status.add_argument("on")
    licence_status.add_argument("--licence-number")
    licence_status.add_argument("--issued-on")
    licence_status.add_argument("--expires-on")
    licence_status.add_argument("--rating", choices=immigration.LICENCE_RATINGS)
    licence_status.add_argument("--allocation", type=int)
    licence_status.add_argument("--note", default="")

    licence_allocation = add_command(
        group, "licence-allocation", "Resize certificate allocation", _licence_allocation
    )
    licence_allocation.add_argument("code")
    licence_allocation.add_argument("allocation", type=int)
    licence_allocation.add_argument("on")

    application_add = add_command(
        group, "application-add", "Draft an application", _application_add
    )
    application_add.add_argument("code")
    application_add.add_argument("person")
    application_add.add_argument("route", choices=immigration.ROUTES)
    application_add.add_argument("starts_on")
    application_add.add_argument("ends_on")
    application_add.add_argument("--production")
    application_add.add_argument("--licence")
    application_add.add_argument("--job-title", default="")
    application_add.add_argument("--salary", default="0")
    application_add.add_argument("--passport-country", default="")
    application_add.add_argument("--passport-expires")
    application_add.add_argument("--in-country", action="store_true")
    application_add.add_argument("--notes", default="")

    application_list = add_command(
        group, "application-list", "List applications", _application_list
    )
    application_list.add_argument("--person")
    application_list.add_argument("--production")
    application_list.add_argument("--status", choices=immigration.APPLICATION_STATUSES)
    application_list.add_argument("--route", choices=immigration.ROUTES)

    application_show = add_command(
        group, "application-show", "Show one application", _application_show
    )
    application_show.add_argument("code")

    quote = add_command(group, "quote", "Quote application fees", _quote)
    quote.add_argument("code")

    check = add_command(group, "check-submission", "May an application submit?", _check_submission)
    check.add_argument("code")
    check.add_argument("on")

    certificate_assign = add_command(
        group, "certificate-assign", "Assign a certificate of sponsorship", _certificate_assign
    )
    certificate_assign.add_argument("application")
    certificate_assign.add_argument("code")
    certificate_assign.add_argument("reference")
    certificate_assign.add_argument("assigned_on")

    certificate_withdraw = add_command(
        group, "certificate-withdraw", "Withdraw a certificate", _certificate_withdraw
    )
    certificate_withdraw.add_argument("code")
    certificate_withdraw.add_argument("on")
    certificate_withdraw.add_argument("--note", required=True)

    certificate_expire = add_command(
        group, "certificate-expire", "Expire stale certificates", _certificate_expire
    )
    certificate_expire.add_argument("on")

    certificate_list = add_command(
        group, "certificate-list", "List certificates", _certificate_list
    )
    certificate_list.add_argument("--licence")
    certificate_list.add_argument("--status", choices=immigration.CERTIFICATE_STATUSES)

    dependant_add = add_command(group, "dependant-add", "Add a dependant", _dependant_add)
    dependant_add.add_argument("application")
    dependant_add.add_argument("full_name")
    dependant_add.add_argument("relation", choices=immigration.DEPENDANT_RELATIONS)
    dependant_add.add_argument("date_of_birth")
    dependant_add.add_argument("--passport-expires")

    dependant_withdraw = add_command(
        group, "dependant-withdraw", "Withdraw a dependant", _dependant_withdraw
    )
    dependant_withdraw.add_argument("dependant_id", type=int)
    dependant_withdraw.add_argument("on")

    dependant_list = add_command(group, "dependant-list", "List dependants", _dependant_list)
    dependant_list.add_argument("application")

    fee_add = add_command(group, "fee-add", "Record a fee", _fee_add)
    fee_add.add_argument("application")
    fee_add.add_argument("code")
    fee_add.add_argument("kind", choices=immigration.FEE_KINDS)
    fee_add.add_argument("amount")
    fee_add.add_argument("due_on")
    fee_add.add_argument("--notes", default="")

    fees_charge = add_command(group, "fees-charge", "Charge quoted fees", _fees_charge)
    fees_charge.add_argument("application")
    fees_charge.add_argument("due_on")

    fee_advance = add_command(group, "fee-advance", "Pay/waive/refund a fee", _fee_advance)
    fee_advance.add_argument("code")
    fee_advance.add_argument("outcome", choices=("paid", "waived", "refunded"))
    fee_advance.add_argument("on")
    fee_advance.add_argument("--reference", default="")
    fee_advance.add_argument("--note", default="")

    fee_list = add_command(group, "fee-list", "List fees", _fee_list)
    fee_list.add_argument("application")
    fee_list.add_argument("--status", choices=immigration.FEE_STATUSES)

    for action, help_text in (
        ("application-submit", "Submit an application"),
        ("application-biometrics", "Record biometrics"),
        ("application-withdraw", "Withdraw an application"),
        ("application-arrival", "Record arrival on a grant"),
        ("appeal-lodge", "Lodge an appeal"),
    ):
        command = add_command(group, action, help_text, _application_action)
        command.add_argument("code")
        command.add_argument("on")
        if action == "appeal-lodge":
            command.add_argument("--note", required=True, help="appeal grounds")
            command.set_defaults(action="appeal")
        elif action == "application-withdraw":
            command.add_argument("--note", default="")
            command.set_defaults(action="withdraw")
        else:
            command.set_defaults(note="", action=action.removeprefix("application-"))

    decide = add_command(group, "application-decide", "Grant or refuse", _application_decide)
    decide.add_argument("code")
    decide.add_argument("outcome", choices=("granted", "refused"))
    decide.add_argument("on")
    decide.add_argument("--valid-from")
    decide.add_argument("--valid-until")
    decide.add_argument("--conditions", default="")
    decide.add_argument("--reasons", default="")

    appeal_decide = add_command(group, "appeal-decide", "Decide an appeal", _appeal_decide)
    appeal_decide.add_argument("code")
    appeal_decide.add_argument("outcome", choices=immigration.APPEAL_OUTCOMES)
    appeal_decide.add_argument("on")
    appeal_decide.add_argument("--note", default="")

    curtail = add_command(group, "application-curtail", "Curtail a grant", _application_curtail)
    curtail.add_argument("code")
    curtail.add_argument("on")
    curtail.add_argument("new_valid_until")
    curtail.add_argument("--reason", required=True)

    expire = add_command(group, "applications-expire", "Expire ended grants", _applications_expire)
    expire.add_argument("on")

    check_record = add_command(group, "rtw-record", "Record a right-to-work check", _check_record)
    check_record.add_argument("person")
    check_record.add_argument("kind", choices=immigration.CHECK_KINDS)
    check_record.add_argument("outcome", choices=immigration.CHECK_OUTCOMES)
    check_record.add_argument("checked_on")
    check_record.add_argument("--permission-until")
    check_record.add_argument("--follow-up-on")
    check_record.add_argument("--application")
    check_record.add_argument("--notes", default="")

    check_list = add_command(group, "rtw-list", "List right-to-work checks", _check_list)
    check_list.add_argument("--person")
    check_list.add_argument("--outcome", choices=immigration.CHECK_OUTCOMES)

    cover = add_command(group, "cover", "May a person work a window?", _cover)
    cover.add_argument("person")
    cover.add_argument("starts_on")
    cover.add_argument("ends_on")

    event_record = add_command(group, "event-record", "Record a sponsor event", _event_record)
    event_record.add_argument("kind", choices=immigration.EVENT_KINDS)
    event_record.add_argument("occurred_on")
    event_record.add_argument("--application")
    event_record.add_argument("--licence")
    event_record.add_argument("--notes", default="")

    event_report = add_command(group, "event-report", "Report a sponsor event", _event_report)
    event_report.add_argument("event_id", type=int)
    event_report.add_argument("on")

    event_list = add_command(group, "event-list", "List sponsor events", _event_list)
    event_list.add_argument("--application")
    event_list.add_argument("--overdue-on")
    event_list.add_argument("--unreported", action="store_true")

    horizon = add_command(group, "horizon", "Expiry horizon", _horizon)
    horizon.add_argument("on")
    horizon.add_argument("--within-days", type=int, default=180)

    add_command(group, "pipeline", "Application pipeline", _pipeline)
    add_command(group, "costs", "Fee costs by production", _costs)
    add_command(group, "allocation", "Certificate allocation usage", _allocation)
