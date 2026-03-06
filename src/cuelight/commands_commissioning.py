"""CLI commands for new-work commissioning."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import commissioning
from cuelight.cli_common import (
    Context,
    Result,
    add_command,
    add_group,
    money_report_handler,
)
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def _optional_cents(value: str | None, field: str) -> int | None:
    return None if value is None else parse_cents(value, field)


def register(subparsers: Any) -> None:
    """Register the ``commissioning`` command group."""
    group = add_group(subparsers, "commissioning", "New-work commissions and premieres")

    commissioner = add_command(
        group, "commissioner-add", "Register a commissioner", _commissioner_add
    )
    commissioner.add_argument("code")
    commissioner.add_argument("name")
    commissioner.add_argument("contact_email")
    commissioner.add_argument("--kind", default="venue", choices=commissioning.COMMISSIONER_KINDS)
    commissioner.add_argument("--contact-name", default="")
    commissioner.add_argument("--home-city", default="")
    commissioner.add_argument("--home-country", default="")
    commissioner.add_argument("--notes", default="")

    commissioners = add_command(group, "commissioners", "List commissioners", _commissioner_list)
    commissioners.add_argument("--status", choices=commissioning.PARTY_STATUSES)
    commissioners.add_argument("--kind", choices=commissioning.COMMISSIONER_KINDS)

    commissioner_show = add_command(
        group, "commissioner-show", "Show one commissioner", _commissioner_show
    )
    commissioner_show.add_argument("code")

    commissioner_status = add_command(
        group, "commissioner-status", "Change commissioner status", _commissioner_status
    )
    commissioner_status.add_argument("code")
    commissioner_status.add_argument("status", choices=commissioning.PARTY_STATUSES)
    commissioner_status.add_argument("--reason", default="")

    artist = add_command(group, "artist-add", "Register a commissioned artist", _artist_add)
    artist.add_argument("code")
    artist.add_argument("name")
    artist.add_argument("contact_email")
    artist.add_argument("--kind", default="individual", choices=commissioning.ARTIST_KINDS)
    artist.add_argument("--person")
    artist.add_argument("--home-city", default="")
    artist.add_argument("--home-country", default="")
    artist.add_argument("--notes", default="")

    artists = add_command(group, "artists", "List commissioned artists", _artist_list)
    artists.add_argument("--status", choices=commissioning.PARTY_STATUSES)
    artists.add_argument("--kind", choices=commissioning.ARTIST_KINDS)

    artist_show = add_command(group, "artist-show", "Show one artist", _artist_show)
    artist_show.add_argument("code")

    artist_status = add_command(group, "artist-status", "Change artist status", _artist_status)
    artist_status.add_argument("code")
    artist_status.add_argument("status", choices=commissioning.PARTY_STATUSES)
    artist_status.add_argument("--reason", default="")

    create = add_command(group, "create", "Propose a commission", _create)
    create.add_argument("code")
    create.add_argument("title")
    create.add_argument("commissioner")
    create.add_argument("artist")
    create.add_argument("brief")
    create.add_argument("fee")
    create.add_argument("proposed_on")
    create.add_argument("--form", default="play", choices=commissioning.FORMS)
    create.add_argument("--premiere-venue")
    create.add_argument("--exclusivity-starts")
    create.add_argument("--exclusivity-ends")
    create.add_argument("--notes", default="")

    commissions = add_command(group, "commissions", "List commissions", _commission_list)
    commissions.add_argument("--status", choices=commissioning.COMMISSION_STATUSES)
    commissions.add_argument("--commissioner")
    commissions.add_argument("--artist")
    commissions.add_argument("--form", choices=commissioning.FORMS)

    show = add_command(group, "show", "Show one commission", _commission_show)
    show.add_argument("code")

    terms = add_command(group, "terms", "Renegotiate proposed terms", _terms)
    terms.add_argument("code")
    terms.add_argument("--fee")
    terms.add_argument("--brief")
    terms.add_argument("--form", choices=commissioning.FORMS)

    premiere = add_command(group, "premiere", "Set/clear the premiere promise", _premiere)
    premiere.add_argument("code")
    premiere.add_argument("--venue")
    premiere.add_argument("--exclusivity-starts")
    premiere.add_argument("--exclusivity-ends")
    premiere.add_argument("--clear", action="store_true")

    transition = add_command(group, "transition", "Move a commission on", _transition)
    transition.add_argument("code")
    transition.add_argument("status", choices=commissioning.COMMISSION_STATUSES)
    transition.add_argument("on")
    transition.add_argument("--reason", default="")
    transition.add_argument("--approved-by", default="")

    milestone = add_command(group, "milestone-add", "Schedule a draft milestone", _milestone_add)
    milestone.add_argument("code")
    milestone.add_argument("commission")
    milestone.add_argument("seq", type=int)
    milestone.add_argument("title")
    milestone.add_argument("due_on")
    milestone.add_argument("amount")
    milestone.add_argument("--kind", default="draft", choices=commissioning.MILESTONE_KINDS)

    milestones = add_command(group, "milestones", "List milestones", _milestone_list)
    milestones.add_argument("--commission")
    milestones.add_argument("--state", choices=commissioning.MILESTONE_STATES)

    milestone_show = add_command(group, "milestone-show", "Show one milestone", _milestone_show)
    milestone_show.add_argument("code")

    milestone_state = add_command(
        group, "milestone-state", "Submit/approve/reject/waive a milestone", _milestone_state
    )
    milestone_state.add_argument("code")
    milestone_state.add_argument("state", choices=commissioning.MILESTONE_STATES)
    milestone_state.add_argument("on")
    milestone_state.add_argument("--reason", default="")

    pay = add_command(group, "pay", "Pay an approved milestone tranche", _pay)
    pay.add_argument("milestone")
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("reference")
    pay.add_argument("--method", default="bank_transfer", choices=commissioning.PAYMENT_METHODS)

    payments = add_command(group, "payments", "Commission payment ledger", _payments)
    payments.add_argument("commission")

    reading = add_command(group, "reading-add", "Schedule a workshop reading", _reading_add)
    reading.add_argument("code")
    reading.add_argument("commission")
    reading.add_argument("scheduled_at")
    reading.add_argument("--venue")
    reading.add_argument("--duration-minutes", type=int, default=120)
    reading.add_argument("--kind", default="workshop", choices=commissioning.READING_KINDS)
    reading.add_argument("--facilitator", default="")
    reading.add_argument("--audience-capacity", type=int, default=0)

    readings = add_command(group, "readings", "List workshop readings", _reading_list)
    readings.add_argument("--commission")
    readings.add_argument("--status", choices=commissioning.READING_STATUSES)

    reading_show = add_command(group, "reading-show", "Show one reading", _reading_show)
    reading_show.add_argument("code")

    reschedule = add_command(group, "reading-reschedule", "Move a reading", _reading_reschedule)
    reschedule.add_argument("code")
    reschedule.add_argument("scheduled_at")
    reschedule.add_argument("--venue")
    reschedule.add_argument("--duration-minutes", type=int)

    complete = add_command(group, "reading-complete", "Complete a reading", _reading_complete)
    complete.add_argument("code")
    complete.add_argument("audience_count", type=int)
    complete.add_argument("outcome")

    cancel = add_command(group, "reading-cancel", "Cancel a reading", _reading_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    add_command(group, "pipeline", "Commissions pipeline by state", _pipeline)

    overdue = add_command(group, "overdue", "Overdue milestones", _overdue)
    overdue.add_argument("as_of")

    add_command(group, "money", "Committed vs approved vs paid", _money_report)

    digest = add_command(group, "digest", "Commissioning digest", _digest)
    digest.add_argument("as_of")


def _party_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("home_city", "City"),
            ("home_country", "Country"),
            ("status", "Status"),
            ("commissions", "Commissions"),
            ("live_commissions", "Live"),
        ],
    )


def _commissioner_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.create_commissioner(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        contact_email=args.contact_email,
        kind=args.kind,
        contact_name=args.contact_name,
        home_city=args.home_city,
        home_country=args.home_country,
        notes=args.notes,
    )
    return Result(data, f"Commissioner {data['code']} registered ({data['kind']}).")


def _commissioner_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = commissioning.list_commissioners(ctx.conn, status=args.status, kind=args.kind)
    return Result(rows, _party_table(rows))


def _commissioner_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.get_commissioner(ctx.conn, args.code)
    return Result(data, _party_table([data]))


def _commissioner_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.set_commissioner_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Commissioner {data['code']} is now {data['status']}.")


def _artist_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.create_artist(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        contact_email=args.contact_email,
        kind=args.kind,
        person_code=args.person,
        home_city=args.home_city,
        home_country=args.home_country,
        notes=args.notes,
    )
    return Result(data, f"Artist {data['code']} registered ({data['kind']}).")


def _artist_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = commissioning.list_artists(ctx.conn, status=args.status, kind=args.kind)
    return Result(rows, _party_table(rows))


def _artist_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.get_artist(ctx.conn, args.code)
    return Result(data, _party_table([data]))


def _artist_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.set_artist_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Artist {data['code']} is now {data['status']}.")


def _commission_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows,
        {"fee_cents": "fee", "paid_cents": "paid", "remaining_cents": "remaining"},
    )
    return table(
        shown,
        [
            ("code", "Commission"),
            ("title", "Work"),
            ("commissioner_code", "Commissioner"),
            ("artist_code", "Artist"),
            ("form", "Form"),
            ("status", "Status"),
            ("fee", "Fee"),
            ("paid", "Paid"),
            ("remaining", "Remaining"),
            ("premiere_venue_code", "Premiere"),
        ],
    )


def _create(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.create_commission(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        commissioner_code=args.commissioner,
        artist_code=args.artist,
        brief=args.brief,
        fee_cents=parse_cents(args.fee, "fee"),
        proposed_on=args.proposed_on,
        form=args.form,
        premiere_venue_code=args.premiere_venue,
        exclusivity_starts_on=args.exclusivity_starts,
        exclusivity_ends_on=args.exclusivity_ends,
        notes=args.notes,
    )
    return Result(
        data,
        f"Commission {data['code']} proposed: {data['title']!r} by"
        f" {data['artist_code']} for {data['commissioner_code']}, fee"
        f" {format_cents(int(data['fee_cents']))}.",
    )


def _commission_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = commissioning.list_commissions(
        ctx.conn,
        status=args.status,
        commissioner_code=args.commissioner,
        artist_code=args.artist,
        form=args.form,
    )
    return Result(rows, _commission_table(rows))


def _commission_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.get_commission(ctx.conn, args.code)
    lines = [
        _commission_table([data]),
        f"Brief: {data['brief']}",
        f"Milestones: {data['milestones_by_state'] or 'none'};"
        f" scheduled {format_cents(int(data['scheduled_cents']))},"
        f" approved {format_cents(int(data['approved_cents']))},"
        f" approved unpaid {format_cents(int(data['approved_unpaid_cents']))};"
        f" readings {data['completed_readings']}/{data['readings']} completed.",
    ]
    if data["exclusivity_starts_on"]:
        lines.append(
            f"Exclusivity: {data['premiere_venue_code']}"
            f" {data['exclusivity_starts_on']} to {data['exclusivity_ends_on']}."
        )
    return Result(data, "\n".join(lines))


def _terms(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.update_commission_terms(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        fee_cents=_optional_cents(args.fee, "fee"),
        brief=args.brief,
        form=args.form,
    )
    return Result(
        data, f"Commission {data['code']} fee is now {format_cents(int(data['fee_cents']))}."
    )


def _premiere(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.set_premiere_promise(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        venue_code=None if args.clear else args.venue,
        exclusivity_starts_on=None if args.clear else args.exclusivity_starts,
        exclusivity_ends_on=None if args.clear else args.exclusivity_ends,
    )
    if data["premiere_venue_code"]:
        text = (
            f"Commission {data['code']} premiere promised to"
            f" {data['premiere_venue_code']}"
            f" ({data['exclusivity_starts_on']} to {data['exclusivity_ends_on']})."
        )
    else:
        text = f"Commission {data['code']} premiere promise cleared."
    return Result(data, text)


def _transition(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.transition_commission(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.status,
        on=args.on,
        reason=args.reason,
        approved_by=args.approved_by,
    )
    return Result(data, f"Commission {data['code']} is now {data['status']}.")


def _milestone_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows, {"amount_cents": "amount", "paid_cents": "paid", "unpaid_cents": "unpaid"}
    )
    return table(
        shown,
        [
            ("code", "Milestone"),
            ("commission_code", "Commission"),
            ("seq", "Seq"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("due_on", "Due"),
            ("state", "State"),
            ("amount", "Tranche"),
            ("paid", "Paid"),
            ("unpaid", "Unpaid"),
        ],
    )


def _milestone_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.add_milestone(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        commission_code=args.commission,
        seq=args.seq,
        title=args.title,
        due_on=args.due_on,
        amount_cents=parse_cents(args.amount, "amount"),
        kind=args.kind,
    )
    return Result(
        data,
        f"Milestone {data['code']} scheduled on {data['commission_code']}:"
        f" {format_cents(int(data['amount_cents']))} due {data['due_on']}.",
    )


def _milestone_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = commissioning.list_milestones(
        ctx.conn, commission_code=args.commission, state=args.state
    )
    return Result(rows, _milestone_table(rows))


def _milestone_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.get_milestone(ctx.conn, args.code)
    return Result(data, _milestone_table([data]))


def _milestone_state(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.transition_milestone(
        ctx.conn, ctx.require_actor(), args.code, args.state, on=args.on, reason=args.reason
    )
    return Result(data, f"Milestone {data['code']} is now {data['state']}.")


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.record_payment(
        ctx.conn,
        ctx.require_actor(),
        milestone_code=args.milestone,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
        method=args.method,
    )
    return Result(
        data,
        f"Paid {format_cents(parse_cents(args.amount, 'amount'))} on"
        f" {data['code']}; {format_cents(int(data['paid_cents']))} of"
        f" {format_cents(int(data['fee_cents']))} paid in total.",
    )


def _payments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = commissioning.list_payments(ctx.conn, args.commission)
    shown = money_rows(rows, {"amount_cents": "amount"})
    text = table(
        shown,
        [
            ("milestone_code", "Milestone"),
            ("paid_on", "Paid"),
            ("amount", "Amount"),
            ("method", "Method"),
            ("reference", "Reference"),
            ("recorded_by", "Recorded by"),
        ],
    )
    return Result(rows, text)


def _reading_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Reading"),
            ("commission_code", "Commission"),
            ("artist_code", "Artist"),
            ("venue_code", "Venue"),
            ("scheduled_at", "When"),
            ("duration_minutes", "Mins"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("audience_count", "Audience"),
        ],
    )


def _reading_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.add_reading(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        commission_code=args.commission,
        scheduled_at=args.scheduled_at,
        venue_code=args.venue,
        duration_minutes=args.duration_minutes,
        kind=args.kind,
        facilitator=args.facilitator,
        audience_capacity=args.audience_capacity,
    )
    return Result(
        data,
        f"Reading {data['code']} scheduled {data['scheduled_at']}"
        f" for {data['commission_code']}.",
    )


def _reading_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = commissioning.list_readings(
        ctx.conn, commission_code=args.commission, status=args.status
    )
    return Result(rows, _reading_table(rows))


def _reading_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.get_reading(ctx.conn, args.code)
    lines = [_reading_table([data])]
    if data["outcome"]:
        lines.append(f"Outcome: {data['outcome']}")
    return Result(data, "\n".join(lines))


def _reading_reschedule(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.reschedule_reading(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        scheduled_at=args.scheduled_at,
        venue_code=args.venue,
        duration_minutes=args.duration_minutes,
    )
    return Result(data, f"Reading {data['code']} moved to {data['scheduled_at']}.")


def _reading_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.complete_reading(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        audience_count=args.audience_count,
        outcome=args.outcome,
    )
    return Result(data, f"Reading {data['code']} completed before {data['audience_count']} people.")


def _reading_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.cancel_reading(
        ctx.conn, ctx.require_actor(), args.code, reason=args.reason
    )
    return Result(data, f"Reading {data['code']} cancelled.")


def _pipeline(ctx: Context, _args: argparse.Namespace) -> Result:
    data = commissioning.pipeline(ctx.conn)
    rows = [{"status": status, **values} for status, values in sorted(data["by_status"].items())]
    shown = money_rows(rows, {"fee_cents": "fee"})
    text = table(
        shown, [("status", "Status"), ("commissions", "Commissions"), ("fee", "Fee weight")]
    )
    return Result(data, text)


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = commissioning.overdue_milestones(ctx.conn, as_of=args.as_of)
    shown = money_rows(rows, {"amount_cents": "amount"})
    text = table(
        shown,
        [
            ("code", "Milestone"),
            ("commission_code", "Commission"),
            ("due_on", "Due"),
            ("days_overdue", "Days overdue"),
            ("state", "State"),
            ("amount", "Tranche"),
        ],
    )
    return Result(rows, text, exit_code=1 if rows else 0)


def _money_report_text(data: dict[str, Any]) -> str:
    shown = money_rows(
        data["by_commissioner"],
        {
            "committed_cents": "committed",
            "paid_cents": "paid",
            "outstanding_cents": "outstanding",
        },
    )
    lines = [
        f"Committed {format_cents(int(data['committed_cents']))};"
        f" approved {format_cents(int(data['approved_cents']))};"
        f" paid {format_cents(int(data['paid_cents']))};"
        f" approved unpaid {format_cents(int(data['approved_unpaid_cents']))};"
        f" proposed {format_cents(int(data['proposed_cents']))}.",
        table(
            shown,
            [
                ("commissioner_code", "Commissioner"),
                ("commissions", "Commissions"),
                ("committed", "Committed"),
                ("paid", "Paid"),
                ("outstanding", "Outstanding"),
            ],
        ),
    ]
    return "\n".join(lines)


_money_report = money_report_handler(commissioning.money_report, _money_report_text)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = commissioning.digest(ctx.conn, as_of=args.as_of)
    money = data["money"]
    text = (
        f"As of {data['as_of']}: {data['pipeline']['total']} commission(s),"
        f" committed {format_cents(int(money['committed_cents']))},"
        f" paid {format_cents(int(money['paid_cents']))},"
        f" {data['overdue_count']} overdue milestone(s),"
        f" {data['readings_next_30_days']} reading(s) in 30 days,"
        f" {data['premiere_windows_next_90_days']} premiere window(s) in 90 days."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)
