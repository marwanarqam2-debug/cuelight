"""CLI commands for festival programming and settlements."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import festival
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import (
    format_bp,
    format_cents,
    format_datetime,
    parse_cents,
    parse_datetime,
    parse_percent_bp,
)


def _shown(rows: list[dict[str, Any]], money: dict[str, str]) -> list[dict[str, Any]]:
    """Copies of rows with cent fields rendered for the text table."""
    rendered = []
    for row in rows:
        item = dict(row)
        for source, target in money.items():
            value = row.get(source)
            item[target] = "-" if value is None else format_cents(int(value))
        rendered.append(item)
    return rendered


def _optional_cents(value: str | None, field: str) -> int | None:
    return None if value is None else parse_cents(value, field)


def _optional_bp(value: str | None, field: str) -> int | None:
    return None if value is None else parse_percent_bp(value, field)


def _moment(value: str, field: str) -> str:
    """Validate a CLI datetime and hand the domain its canonical form."""
    return format_datetime(parse_datetime(value, field))


def register(subparsers: Any) -> None:
    """Register the ``festival`` command group."""
    group = add_group(subparsers, "festival", "Festival programming and settlements")

    add = add_command(group, "festival-add", "Register a festival edition", _festival_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("edition_year", type=int)
    add.add_argument("venue")
    add.add_argument("starts_on")
    add.add_argument("ends_on")
    add.add_argument("submission_deadline_on")
    add.add_argument("--turnaround-minutes", type=int, default=30)
    add.add_argument("--split-percent", default="70")
    add.add_argument("--slot-fee", default="0")
    add.add_argument("--notes", default="")

    festivals = add_command(group, "festivals", "List festivals", _festival_list)
    festivals.add_argument("--status", choices=festival.FESTIVAL_STATUSES)
    festivals.add_argument("--venue")

    show = add_command(group, "festival-show", "Show one festival", _festival_show)
    show.add_argument("code")

    status = add_command(group, "festival-status", "Move a festival on", _festival_status)
    status.add_argument("code")
    status.add_argument("status", choices=festival.FESTIVAL_STATUSES)
    status.add_argument("--on")
    status.add_argument("--reason", default="")

    defaults = add_command(group, "festival-defaults", "Change slot defaults", _festival_defaults)
    defaults.add_argument("code")
    defaults.add_argument("--turnaround-minutes", type=int)
    defaults.add_argument("--split-percent")
    defaults.add_argument("--slot-fee")

    company = add_command(group, "company-add", "Register a visiting company", _company_add)
    company.add_argument("code")
    company.add_argument("name")
    company.add_argument("contact_email")
    company.add_argument("--contact-name", default="")
    company.add_argument("--home-city", default="")
    company.add_argument("--home-country", default="")
    company.add_argument("--status", default="invited", choices=("invited", "applied", "confirmed"))
    company.add_argument("--notes", default="")

    companies = add_command(group, "companies", "List companies", _company_list)
    companies.add_argument("--status", choices=festival.COMPANY_STATUSES)
    companies.add_argument("--home-country")

    company_show = add_command(group, "company-show", "Show one company", _company_show)
    company_show.add_argument("code")

    company_status = add_command(group, "company-status", "Change company status", _company_status)
    company_status.add_argument("code")
    company_status.add_argument("status", choices=festival.COMPANY_STATUSES)
    company_status.add_argument("--reason", default="")

    contact = add_command(group, "company-contact", "Update company contact", _company_contact)
    contact.add_argument("code")
    contact.add_argument("--contact-name")
    contact.add_argument("--contact-email")
    contact.add_argument("--home-city")
    contact.add_argument("--home-country")

    submit = add_command(group, "submit", "Submit a show to a festival", _submit)
    submit.add_argument("code")
    submit.add_argument("festival")
    submit.add_argument("company")
    submit.add_argument("title")
    submit.add_argument("runtime_minutes", type=int)
    submit.add_argument("company_size", type=int)
    submit.add_argument("submitted_on")
    submit.add_argument("--genre", default="theatre", choices=festival.GENRES)
    submit.add_argument("--asking-guarantee", default="0")
    submit.add_argument("--synopsis", default="")

    submissions = add_command(group, "submissions", "List submissions", _submission_list)
    submissions.add_argument("--festival")
    submissions.add_argument("--company")
    submissions.add_argument("--state", choices=festival.SUBMISSION_STATES)
    submissions.add_argument("--genre", choices=festival.GENRES)

    submission_show = add_command(group, "submission-show", "Show one submission", _submission_show)
    submission_show.add_argument("code")

    decide = add_command(group, "submission-state", "Decide a submission", _submission_state)
    decide.add_argument("code")
    decide.add_argument("state", choices=festival.SUBMISSION_STATES)
    decide.add_argument("on")
    decide.add_argument("--reason", default="")
    decide.add_argument("--agreed-guarantee")

    waitlist = add_command(group, "waitlist", "Festival waitlist in order", _waitlist)
    waitlist.add_argument("festival")

    promote = add_command(group, "promote-waitlisted", "Accept the longest-waiting show", _promote)
    promote.add_argument("festival")
    promote.add_argument("on")
    promote.add_argument("--agreed-guarantee")

    slot = add_command(group, "slot-add", "Programme an accepted show", _slot_add)
    slot.add_argument("code")
    slot.add_argument("festival")
    slot.add_argument("submission")
    slot.add_argument("stage")
    slot.add_argument("starts_at")
    slot.add_argument("ends_at")
    slot.add_argument("--capacity", type=int)
    slot.add_argument("--ticket-price", default="0")
    slot.add_argument("--slot-fee")
    slot.add_argument("--split-percent")
    slot.add_argument("--turnaround-minutes", type=int)

    slots = add_command(group, "slots", "List slots", _slot_list)
    slots.add_argument("--festival")
    slots.add_argument("--stage")
    slots.add_argument("--company")
    slots.add_argument("--status", choices=festival.SLOT_STATUSES)
    slots.add_argument("--on-date")

    slot_show = add_command(group, "slot-show", "Show one slot", _slot_show)
    slot_show.add_argument("code")

    reschedule = add_command(group, "slot-reschedule", "Move a slot", _slot_reschedule)
    reschedule.add_argument("code")
    reschedule.add_argument("starts_at")
    reschedule.add_argument("ends_at")
    reschedule.add_argument("--stage")

    terms = add_command(group, "slot-terms", "Renegotiate slot terms", _slot_terms)
    terms.add_argument("code")
    terms.add_argument("--capacity", type=int)
    terms.add_argument("--ticket-price")
    terms.add_argument("--slot-fee")
    terms.add_argument("--split-percent")
    terms.add_argument("--turnaround-minutes", type=int)

    confirm = add_command(group, "slot-confirm", "Confirm a slot", _slot_confirm)
    confirm.add_argument("code")

    perform = add_command(group, "slot-perform", "Mark a slot performed", _slot_perform)
    perform.add_argument("code")
    perform.add_argument("on")

    cancel = add_command(group, "slot-cancel", "Cancel a slot", _slot_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    boxoffice = add_command(group, "boxoffice", "Record slot box office", _boxoffice)
    boxoffice.add_argument("code")
    boxoffice.add_argument("gross")
    boxoffice.add_argument("tickets_sold", type=int)
    boxoffice.add_argument("on")
    boxoffice.add_argument("--refunds", default="0")

    settle = add_command(
        group, "settlement-create", "Draft a company settlement", _settlement_create
    )
    settle.add_argument("code")
    settle.add_argument("festival")
    settle.add_argument("company")
    settle.add_argument("as_of")
    settle.add_argument("--guarantee")

    settlements = add_command(group, "settlements", "List settlements", _settlement_list)
    settlements.add_argument("--festival")
    settlements.add_argument("--company")
    settlements.add_argument("--status", choices=festival.SETTLEMENT_STATUSES)

    settlement_show = add_command(group, "settlement-show", "Show one settlement", _settlement_show)
    settlement_show.add_argument("code")

    recompute = add_command(
        group, "settlement-recompute", "Rebuild a draft settlement", _settlement_recompute
    )
    recompute.add_argument("code")
    recompute.add_argument("as_of")
    recompute.add_argument("--guarantee")

    issue = add_command(group, "settlement-issue", "Issue a settlement", _settlement_issue)
    issue.add_argument("code")
    issue.add_argument("issued_on")
    issue.add_argument("due_on")

    void = add_command(group, "settlement-void", "Void a settlement", _settlement_void)
    void.add_argument("code")
    void.add_argument("reason")
    void.add_argument("approved_by")

    pay = add_command(group, "settlement-pay", "Pay against a settlement", _settlement_pay)
    pay.add_argument("code")
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("reference")
    pay.add_argument("--method", default="bank_transfer", choices=festival.PAYMENT_METHODS)

    payments = add_command(
        group, "settlement-payments", "Settlement payment ledger", _settlement_payments
    )
    payments.add_argument("code")

    schedule = add_command(group, "schedule", "Programme by day and stage", _schedule)
    schedule.add_argument("festival")
    schedule.add_argument("--stage")
    schedule.add_argument("--on-date")
    schedule.add_argument("--include-cancelled", action="store_true")

    utilisation = add_command(group, "utilisation", "Stage utilisation", _utilisation)
    utilisation.add_argument("festival")

    summary = add_command(group, "company-summary", "Per-company position", _company_summary)
    summary.add_argument("festival")

    exposure = add_command(group, "settlement-summary", "Settlement exposure", _settlement_summary)
    exposure.add_argument("as_of")
    exposure.add_argument("--festival")

    pipeline = add_command(group, "pipeline", "Submissions pipeline", _pipeline)
    pipeline.add_argument("festival")

    digest = add_command(group, "digest", "Festival digest", _digest)
    digest.add_argument("festival")
    digest.add_argument("as_of")


def _festival_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Festival"),
            ("name", "Name"),
            ("edition_year", "Edition"),
            ("venue_code", "Venue"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("status", "Status"),
            ("slots", "Slots"),
            ("performed", "Performed"),
        ],
    )


def _festival_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.create_festival(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        edition_year=args.edition_year,
        venue_code=args.venue,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        submission_deadline_on=args.submission_deadline_on,
        default_turnaround_minutes=args.turnaround_minutes,
        default_split_bp=parse_percent_bp(args.split_percent, "split percent"),
        default_slot_fee_cents=parse_cents(args.slot_fee, "slot fee"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Festival {data['code']} ({data['edition_year']}) at {data['venue_code']}"
        f" {data['starts_on']} to {data['ends_on']}, submissions by"
        f" {data['submission_deadline_on']}; company split"
        f" {format_bp(int(data['default_split_bp']))}.",
    )


def _festival_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = festival.list_festivals(ctx.conn, status=args.status, venue_code=args.venue)
    return Result(rows, _festival_table(rows))


def _festival_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.get_festival(ctx.conn, args.code)
    lines = [
        _festival_table([data]),
        f"Submissions: {data['submissions_by_state'] or 'none'};"
        f" net box office {format_cents(int(data['net_cents']))}"
        f" from {data['tickets_sold']} tickets.",
    ]
    return Result(data, "\n".join(lines))


def _festival_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.set_festival_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, reason=args.reason
    )
    return Result(data, f"Festival {data['code']} is now {data['status']}.")


def _festival_defaults(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.set_festival_defaults(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        default_turnaround_minutes=args.turnaround_minutes,
        default_split_bp=_optional_bp(args.split_percent, "split percent"),
        default_slot_fee_cents=_optional_cents(args.slot_fee, "slot fee"),
    )
    return Result(
        data,
        f"Festival {data['code']} defaults: {data['default_turnaround_minutes']}m"
        f" turnaround, {format_bp(int(data['default_split_bp']))} company split,"
        f" {format_cents(int(data['default_slot_fee_cents']))} slot fee.",
    )


def _company_table(rows: list[dict[str, Any]]) -> str:
    shown = _shown(
        rows,
        {
            "owed_to_company_cents": "owed_to",
            "owed_by_company_cents": "owed_by",
        },
    )
    return table(
        shown,
        [
            ("code", "Company"),
            ("name", "Name"),
            ("home_city", "City"),
            ("home_country", "Country"),
            ("status", "Status"),
            ("submissions", "Subs"),
            ("performed_slots", "Performed"),
            ("owed_to", "Owed to"),
            ("owed_by", "Owed by"),
        ],
    )


def _company_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.add_company(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        contact_email=args.contact_email,
        contact_name=args.contact_name,
        home_city=args.home_city,
        home_country=args.home_country,
        status=args.status,
        notes=args.notes,
    )
    return Result(data, f"Company {data['code']} registered ({data['status']}).")


def _company_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = festival.list_companies(ctx.conn, status=args.status, home_country=args.home_country)
    return Result(rows, _company_table(rows))


def _company_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.get_company(ctx.conn, args.code)
    return Result(data, _company_table([data]))


def _company_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.set_company_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Company {data['code']} is now {data['status']}.")


def _company_contact(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.update_company_contact(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        contact_name=args.contact_name,
        contact_email=args.contact_email,
        home_city=args.home_city,
        home_country=args.home_country,
    )
    return Result(data, f"Company {data['code']} contact is {data['contact_email']}.")


def _submission_table(rows: list[dict[str, Any]]) -> str:
    shown = _shown(
        rows,
        {
            "asking_guarantee_cents": "asking",
            "agreed_guarantee_cents": "agreed",
        },
    )
    return table(
        shown,
        [
            ("code", "Submission"),
            ("festival_code", "Festival"),
            ("company_code", "Company"),
            ("title", "Title"),
            ("genre", "Genre"),
            ("runtime_minutes", "Runtime"),
            ("state", "State"),
            ("asking", "Asking"),
            ("agreed", "Agreed"),
            ("waitlist_position", "Waitlist"),
        ],
    )


def _submit(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.submit_show(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        festival_code=args.festival,
        company_code=args.company,
        title=args.title,
        genre=args.genre,
        runtime_minutes=args.runtime_minutes,
        company_size=args.company_size,
        asking_guarantee_cents=parse_cents(args.asking_guarantee, "asking guarantee"),
        synopsis=args.synopsis,
        submitted_on=args.submitted_on,
    )
    return Result(
        data,
        f"Submission {data['code']}: {data['company_code']} offers"
        f" {data['title']!r} to {data['festival_code']} ({data['state']}).",
    )


def _submission_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = festival.list_submissions(
        ctx.conn,
        festival_code=args.festival,
        company_code=args.company,
        state=args.state,
        genre=args.genre,
    )
    return Result(rows, _submission_table(rows))


def _submission_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.get_submission(ctx.conn, args.code)
    return Result(data, _submission_table([data]))


def _submission_state(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.transition_submission(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.state,
        on=args.on,
        reason=args.reason,
        agreed_guarantee_cents=_optional_cents(args.agreed_guarantee, "agreed guarantee"),
    )
    extra = ""
    if data["state"] == "accepted":
        extra = f" Guarantee {format_cents(int(data['agreed_guarantee_cents']))}."
    return Result(data, f"Submission {data['code']} is now {data['state']}.{extra}")


def _waitlist(ctx: Context, args: argparse.Namespace) -> Result:
    rows = festival.waitlist(ctx.conn, args.festival)
    return Result(rows, _submission_table(rows))


def _promote(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.promote_next_waitlisted(
        ctx.conn,
        ctx.require_actor(),
        args.festival,
        on=args.on,
        agreed_guarantee_cents=_optional_cents(args.agreed_guarantee, "agreed guarantee"),
    )
    return Result(
        data,
        f"Promoted {data['code']} ({data['company_code']}, {data['title']!r})"
        " from the waitlist to accepted.",
    )


def _slot_table(rows: list[dict[str, Any]]) -> str:
    shown = _shown(
        rows,
        {
            "ticket_price_cents": "price",
            "slot_fee_cents": "fee",
            "gross_cents": "gross",
            "net_cents": "net",
        },
    )
    for item, row in zip(shown, rows, strict=True):
        item["split"] = format_bp(int(row["split_bp"]))
    return table(
        shown,
        [
            ("code", "Slot"),
            ("stage_code", "Stage"),
            ("company_code", "Company"),
            ("show_title", "Title"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("status", "Status"),
            ("capacity", "Cap"),
            ("tickets_sold", "Sold"),
            ("price", "Price"),
            ("fee", "Fee"),
            ("split", "Split"),
            ("net", "Net"),
        ],
    )


def _slot_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.schedule_slot(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        festival_code=args.festival,
        submission_code=args.submission,
        stage_code=args.stage,
        starts_at=_moment(args.starts_at, "starts_at"),
        ends_at=_moment(args.ends_at, "ends_at"),
        capacity=args.capacity,
        ticket_price_cents=parse_cents(args.ticket_price, "ticket price"),
        slot_fee_cents=_optional_cents(args.slot_fee, "slot fee"),
        split_bp=_optional_bp(args.split_percent, "split percent"),
        turnaround_minutes=args.turnaround_minutes,
    )
    return Result(
        data,
        f"Slot {data['code']}: {data['show_title']!r} on {data['stage_code']}"
        f" {data['starts_at']} to {data['ends_at']}, capacity {data['capacity']},"
        f" fee {format_cents(int(data['slot_fee_cents']))},"
        f" split {format_bp(int(data['split_bp']))}.",
    )


def _slot_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = festival.list_slots(
        ctx.conn,
        festival_code=args.festival,
        stage_code=args.stage,
        company_code=args.company,
        status=args.status,
        on_date=args.on_date,
    )
    return Result(rows, _slot_table(rows))


def _slot_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.get_slot(ctx.conn, args.code)
    return Result(data, _slot_table([data]))


def _slot_reschedule(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.reschedule_slot(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        starts_at=_moment(args.starts_at, "starts_at"),
        ends_at=_moment(args.ends_at, "ends_at"),
        stage_code=args.stage,
    )
    return Result(
        data,
        f"Slot {data['code']} moved to {data['stage_code']}"
        f" {data['starts_at']} to {data['ends_at']}.",
    )


def _slot_terms(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.set_slot_terms(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        capacity=args.capacity,
        ticket_price_cents=_optional_cents(args.ticket_price, "ticket price"),
        slot_fee_cents=_optional_cents(args.slot_fee, "slot fee"),
        split_bp=_optional_bp(args.split_percent, "split percent"),
        turnaround_minutes=args.turnaround_minutes,
    )
    return Result(
        data,
        f"Slot {data['code']} terms: capacity {data['capacity']},"
        f" price {format_cents(int(data['ticket_price_cents']))},"
        f" fee {format_cents(int(data['slot_fee_cents']))},"
        f" split {format_bp(int(data['split_bp']))}.",
    )


def _slot_confirm(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.confirm_slot(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Slot {data['code']} is confirmed.")


def _slot_perform(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.perform_slot(
        ctx.conn, ctx.require_actor(), args.code, on=_moment(args.on, "on")
    )
    return Result(data, f"Slot {data['code']} is performed.")


def _slot_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.cancel_slot(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Slot {data['code']} cancelled: {data['cancel_reason']}.")


def _boxoffice(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.record_boxoffice(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        gross_cents=parse_cents(args.gross, "gross"),
        tickets_sold=args.tickets_sold,
        refunds_cents=parse_cents(args.refunds, "refunds"),
        on=_moment(args.on, "on"),
    )
    return Result(
        data,
        f"Slot {data['code']} box office: gross"
        f" {format_cents(int(data['gross_cents']))}, refunds"
        f" {format_cents(int(data['refunds_cents']))}, net"
        f" {format_cents(int(data['net_cents']))}, {data['tickets_sold']} tickets"
        f" ({format_bp(int(data['sell_through_bp']))} of capacity).",
    )


def _settlement_table(rows: list[dict[str, Any]]) -> str:
    shown = _shown(
        rows,
        {
            "gross_cents": "gross",
            "net_cents": "net",
            "share_cents": "share",
            "guarantee_topup_cents": "topup",
            "fees_cents": "fees",
            "amount_due_cents": "due",
            "outstanding_cents": "outstanding",
        },
    )
    return table(
        shown,
        [
            ("code", "Settlement"),
            ("festival_code", "Festival"),
            ("company_code", "Company"),
            ("status", "Status"),
            ("gross", "Gross"),
            ("net", "Net"),
            ("share", "Share"),
            ("topup", "Top-up"),
            ("fees", "Fees"),
            ("due", "Due"),
            ("outstanding", "Outstanding"),
            ("due_on", "Due on"),
        ],
    )


def _settlement_create(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.create_settlement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        festival_code=args.festival,
        company_code=args.company,
        as_of=args.as_of,
        guarantee_cents=_optional_cents(args.guarantee, "guarantee"),
    )
    return Result(
        data,
        f"Settlement {data['code']} drafted for {data['company_code']}:"
        f" due {format_cents(int(data['amount_due_cents']))}"
        f" ({data['direction']}) over {len(data['lines'])} slot(s).",
    )


def _settlement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = festival.list_settlements(
        ctx.conn, festival_code=args.festival, company_code=args.company, status=args.status
    )
    return Result(rows, _settlement_table(rows))


def _settlement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.get_settlement(ctx.conn, args.code)
    lines = [_settlement_table([data])]
    if data["lines"]:
        shown = _shown(
            data["lines"],
            {
                "gross_cents": "gross",
                "refunds_cents": "refunds",
                "net_cents": "net",
                "share_cents": "share",
                "slot_fee_cents": "fee",
                "line_due_cents": "line_due",
            },
        )
        for item, row in zip(shown, data["lines"], strict=True):
            item["split"] = format_bp(int(row["split_bp"]))
        lines.append(
            table(
                shown,
                [
                    ("slot_code", "Slot"),
                    ("show_title", "Title"),
                    ("stage_code", "Stage"),
                    ("tickets_sold", "Sold"),
                    ("gross", "Gross"),
                    ("refunds", "Refunds"),
                    ("net", "Net"),
                    ("split", "Split"),
                    ("share", "Share"),
                    ("fee", "Fee"),
                    ("line_due", "Line due"),
                ],
            )
        )
    if data["payments"]:
        lines.append(
            table(
                _shown(data["payments"], {"amount_cents": "amount"}),
                [
                    ("paid_on", "Paid"),
                    ("direction", "Direction"),
                    ("amount", "Amount"),
                    ("method", "Method"),
                    ("reference", "Reference"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _settlement_recompute(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.recompute_settlement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        as_of=args.as_of,
        guarantee_cents=_optional_cents(args.guarantee, "guarantee"),
    )
    return Result(
        data,
        f"Settlement {data['code']} recomputed: due"
        f" {format_cents(int(data['amount_due_cents']))} ({data['direction']}).",
    )


def _settlement_issue(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.issue_settlement(
        ctx.conn, ctx.require_actor(), args.code, issued_on=args.issued_on, due_on=args.due_on
    )
    return Result(
        data,
        f"Settlement {data['code']} {data['status']}: due"
        f" {format_cents(int(data['amount_due_cents']))} by {data['due_on']}.",
    )


def _settlement_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.void_settlement(
        ctx.conn, ctx.require_actor(), args.code, reason=args.reason, approved_by=args.approved_by
    )
    return Result(data, f"Settlement {data['code']} voided; the pair can be reissued.")


def _settlement_pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.record_settlement_payment(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
        method=args.method,
    )
    return Result(
        data,
        f"Settlement {data['code']} {data['status']}: outstanding"
        f" {format_cents(int(data['outstanding_cents']))}.",
    )


def _settlement_payments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = festival.list_settlement_payments(ctx.conn, args.code)
    return Result(
        rows,
        table(
            _shown(rows, {"amount_cents": "amount"}),
            [
                ("paid_on", "Paid"),
                ("direction", "Direction"),
                ("amount", "Amount"),
                ("method", "Method"),
                ("reference", "Reference"),
                ("recorded_by", "Recorded by"),
            ],
        ),
    )


def _schedule(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.schedule_report(
        ctx.conn,
        args.festival,
        stage_code=args.stage,
        on_date=args.on_date,
        include_cancelled=args.include_cancelled,
    )
    lines: list[str] = []
    for day in data["days"]:
        lines.append(str(day["date"]))
        for stage in day["stages"]:
            lines.append(f"  {stage['stage_code']}")
            lines.append(_slot_table(stage["slots"]))
    return Result(data, "\n".join(lines) if lines else "(no slots)")


def _utilisation(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.utilisation_report(ctx.conn, args.festival)
    shown = []
    for row in data["stages"]:
        item = dict(row)
        item["utilisation"] = format_bp(int(row["utilisation_bp"]))
        item["sell_through"] = format_bp(int(row["sell_through_bp"]))
        item["net"] = format_cents(int(row["net_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("stage_code", "Stage"),
            ("licensed_capacity", "Licensed"),
            ("live_slots", "Live"),
            ("performed_slots", "Performed"),
            ("minutes_used", "Minutes"),
            ("window_minutes", "Window"),
            ("utilisation", "Use"),
            ("tickets_sold", "Sold"),
            ("performed_capacity", "Capacity"),
            ("sell_through", "Sell-through"),
            ("net", "Net"),
        ],
    )
    return Result(data, text)


def _company_summary(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.company_summary(ctx.conn, args.festival)
    shown = _shown(
        data["companies"],
        {
            "net_cents": "net",
            "share_cents": "share",
            "fees_cents": "fees",
            "amount_due_cents": "due",
            "outstanding_cents": "outstanding",
        },
    )
    text = table(
        shown,
        [
            ("company_code", "Company"),
            ("company_status", "Status"),
            ("submissions", "Subs"),
            ("accepted", "Accepted"),
            ("performed", "Performed"),
            ("upcoming", "Upcoming"),
            ("tickets_sold", "Sold"),
            ("net", "Net"),
            ("share", "Share"),
            ("fees", "Fees"),
            ("settlement_status", "Settlement"),
            ("due", "Due"),
            ("outstanding", "Outstanding"),
        ],
    )
    return Result(data, text)


def _settlement_summary(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.settlement_summary(ctx.conn, festival_code=args.festival, as_of=args.as_of)
    lines = [
        f"Owed to companies {format_cents(int(data['owed_to_companies_cents']))};"
        f" owed by companies {format_cents(int(data['owed_by_companies_cents']))};"
        f" overdue {data['overdue_count']}."
    ]
    if data["overdue"]:
        lines.append(
            table(
                _shown(data["overdue"], {"outstanding_cents": "outstanding"}),
                [
                    ("code", "Settlement"),
                    ("festival_code", "Festival"),
                    ("company_code", "Company"),
                    ("due_on", "Due on"),
                    ("outstanding", "Outstanding"),
                ],
            )
        )
    return Result(data, "\n".join(lines), exit_code=1 if data["overdue_count"] else 0)


def _pipeline(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.pipeline_report(ctx.conn, args.festival)
    lines = [
        f"{data['total']} submissions for {data['festival_code']}"
        f" (deadline {data['submission_deadline_on']});"
        f" acceptance {format_bp(int(data['acceptance_bp']))} of decided."
    ]
    lines.append(
        table(
            [{"state": state, "count": count} for state, count in data["by_state"].items()],
            [("state", "State"), ("count", "Count")],
        )
    )
    if data["waitlist"]:
        lines.append(
            table(
                data["waitlist"],
                [
                    ("position", "Pos"),
                    ("code", "Submission"),
                    ("company_code", "Company"),
                    ("title", "Title"),
                    ("submitted_on", "Submitted"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = festival.digest(ctx.conn, args.festival, as_of=args.as_of)
    lines = [
        f"{data['festival_code']} {data['festival_name']} ({data['status']})"
        f" {data['starts_on']} to {data['ends_on']}:"
        f" {data['submissions']} submissions, {data['slots']} slots"
        f" ({data['performed_slots']} performed, {data['upcoming_slots']} upcoming,"
        f" {data['cancelled_slots']} cancelled).",
        f"Box office net {format_cents(int(data['net_cents']))}"
        f" from {data['tickets_sold']} tickets;"
        f" missing box office: {', '.join(data['missing_boxoffice']) or 'none'}.",
        f"Owed to companies {format_cents(int(data['owed_to_companies_cents']))};"
        f" owed by companies {format_cents(int(data['owed_by_companies_cents']))};"
        f" overdue settlements {data['overdue_settlements']}.",
    ]
    if data["next_slots"]:
        lines.append(
            table(
                data["next_slots"],
                [
                    ("starts_at", "Starts"),
                    ("code", "Slot"),
                    ("stage_code", "Stage"),
                    ("company_code", "Company"),
                    ("title", "Title"),
                    ("status", "Status"),
                ],
            )
        )
    attention = bool(data["missing_boxoffice"]) or int(data["overdue_settlements"]) > 0
    return Result(data, "\n".join(lines), exit_code=1 if attention else 0)
