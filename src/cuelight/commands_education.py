"""CLI commands for education and outreach."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import education
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _programme_text(programme: dict[str, Any]) -> str:
    shown = dict(programme)
    shown["fee"] = format_cents(int(programme["fee_cents"]))
    if programme["age_min"] is not None or programme["age_max"] is not None:
        shown["ages"] = f"{programme['age_min'] or 0}-{programme['age_max'] or '+'}"
    else:
        shown["ages"] = "all"
    return key_values(
        shown,
        [
            ("id", "Programme"),
            ("code", "Code"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("production_code", "Production"),
            ("ages", "Ages"),
            ("capacity", "Capacity"),
            ("seats_taken", "Seats taken"),
            ("seats_remaining", "Seats remaining"),
            ("fill_percent", "Fill %"),
            ("waitlisted_seats", "Waitlisted seats"),
            ("fee", "Fee per seat"),
            ("scheduled_sessions", "Scheduled sessions"),
            ("status", "Status"),
            ("description", "Description"),
        ],
    )


def _programme_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for programme in rows:
        row = dict(programme)
        row["fee"] = format_cents(int(programme["fee_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("production_code", "Production"),
            ("capacity", "Cap"),
            ("seats_taken", "Taken"),
            ("fill_percent", "Fill %"),
            ("waitlisted_seats", "Wait"),
            ("fee", "Fee"),
            ("status", "Status"),
        ],
    )


def _session_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("programme_code", "Programme"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("minutes", "Min"),
            ("space", "Space"),
            ("facilitator_code", "Facilitator"),
            ("status", "Status"),
        ],
    )


def _enrolment_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for enrolment in rows:
        row = dict(enrolment)
        row["due"] = format_cents(int(enrolment["amount_due_cents"]))
        row["paid"] = format_cents(int(enrolment["amount_paid_cents"]))
        row["balance"] = format_cents(int(enrolment["balance_cents"]))
        row["concession"] = format_bp(int(enrolment["concession_bp"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("programme_code", "Programme"),
            ("participant_name", "Participant"),
            ("seats", "Seats"),
            ("concession", "Concession"),
            ("due", "Due"),
            ("paid", "Paid"),
            ("balance", "Balance"),
            ("payment_status", "Payment"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``education`` command group."""
    group = add_group(subparsers, "education", "Education and outreach programmes")
    add = add_command(group, "programme-add", "Create a programme", _programme_add)
    add.add_argument("code")
    add.add_argument("title")
    add.add_argument("kind", choices=education.PROGRAMME_KINDS)
    add.add_argument("capacity", type=int)
    add.add_argument("--production")
    add.add_argument("--age-min", type=int)
    add.add_argument("--age-max", type=int)
    add.add_argument("--fee", default="0")
    add.add_argument("--description", default="")
    listing = add_command(group, "programme-list", "List programmes", _programme_list)
    listing.add_argument("--status", choices=education.PROGRAMME_STATUSES)
    listing.add_argument("--kind", choices=education.PROGRAMME_KINDS)
    listing.add_argument("--production")
    show = add_command(group, "programme-show", "Show one programme", _programme_show)
    show.add_argument("code")
    status = add_command(group, "programme-status", "Open/close/complete/cancel", _programme_status)
    status.add_argument("code")
    status.add_argument("status", choices=education.PROGRAMME_STATUSES)

    session_add = add_command(group, "session-add", "Schedule a session", _session_add)
    session_add.add_argument("programme")
    session_add.add_argument("facilitator")
    session_add.add_argument("starts_at")
    session_add.add_argument("ends_at")
    session_add.add_argument("--venue")
    session_add.add_argument("--room")
    session_add.add_argument("--venue-name", default="")
    session_add.add_argument("--notes", default="")
    session_list = add_command(group, "session-list", "List sessions", _session_list)
    session_list.add_argument("--programme")
    session_list.add_argument("--facilitator")
    session_list.add_argument("--status", choices=education.SESSION_STATUSES)
    for name, help_text, handler in (
        ("session-complete", "Complete a session", _session_complete),
        ("session-cancel", "Cancel a session", _session_cancel),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)
        if name == "session-complete":
            command.add_argument("--now")

    enrol = add_command(group, "enrol", "Enrol a participant", _enrol)
    enrol.add_argument("programme")
    enrol.add_argument("participant_name")
    enrol.add_argument("--seats", type=int, default=1)
    enrol.add_argument("--email", default="")
    enrol.add_argument("--concession", default="0", help="concession percent, e.g. 25")
    enrolments = add_command(group, "enrolments", "List enrolments", _enrolments)
    enrolments.add_argument("--programme")
    enrolments.add_argument("--status", choices=education.ENROLMENT_STATUSES)
    cancel = add_command(group, "enrolment-cancel", "Cancel an enrolment", _enrolment_cancel)
    cancel.add_argument("id", type=int)
    pay = add_command(group, "pay", "Take a fee payment", _pay)
    pay.add_argument("id", type=int)
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("--method", choices=education.PAYMENT_METHODS, default="card")
    pay.add_argument("--reference", default="")
    waive = add_command(group, "waive", "Waive the outstanding balance", _waive)
    waive.add_argument("id", type=int)
    waive.add_argument("--reason", required=True)
    for name, help_text, handler in (
        ("attend", "Mark attended", _attend),
        ("no-show", "Mark no-show", _no_show),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)
        command.add_argument("--now", required=True)

    report = add_command(group, "report", "Programme fill and money report", _report)
    report.add_argument("programme")
    facilitators = add_command(group, "facilitators", "Facilitator load", _facilitators)
    facilitators.add_argument("--starts-on")
    facilitators.add_argument("--ends-on")


def _programme_add(ctx: Context, args: argparse.Namespace) -> Result:
    programme = education.add_programme(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        kind=args.kind,
        capacity=args.capacity,
        production_code=args.production,
        age_min=args.age_min,
        age_max=args.age_max,
        fee_cents=parse_cents(args.fee, "fee"),
        description=args.description,
    )
    return Result(programme, _programme_text(programme))


def _programme_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = education.list_programmes(
        ctx.conn, status=args.status, kind=args.kind, production_code=args.production
    )
    return Result(rows, _programme_table(rows))


def _programme_show(ctx: Context, args: argparse.Namespace) -> Result:
    programme = education.get_programme(ctx.conn, args.code)
    sessions = education.list_sessions(ctx.conn, programme_code=args.code)
    text = _programme_text(programme)
    if sessions:
        text += "\n\n" + _session_table(sessions)
    return Result({**programme, "sessions": sessions}, text)


def _programme_status(ctx: Context, args: argparse.Namespace) -> Result:
    programme = education.set_programme_status(
        ctx.conn, ctx.require_actor(), args.code, args.status
    )
    return Result(programme, _programme_text(programme))


def _session_add(ctx: Context, args: argparse.Namespace) -> Result:
    session = education.add_session(
        ctx.conn,
        ctx.require_actor(),
        programme_code=args.programme,
        facilitator_code=args.facilitator,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        venue_code=args.venue,
        room_code=args.room,
        venue_name=args.venue_name,
        notes=args.notes,
    )
    return Result(session, _session_table([session]))


def _session_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = education.list_sessions(
        ctx.conn,
        programme_code=args.programme,
        facilitator_code=args.facilitator,
        status=args.status,
    )
    return Result(rows, _session_table(rows))


def _session_complete(ctx: Context, args: argparse.Namespace) -> Result:
    session = education.set_session_status(
        ctx.conn, ctx.require_actor(), args.id, "completed", now=args.now
    )
    return Result(session, _session_table([session]))


def _session_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    session = education.set_session_status(ctx.conn, ctx.require_actor(), args.id, "cancelled")
    return Result(session, _session_table([session]))


def _enrol(ctx: Context, args: argparse.Namespace) -> Result:
    enrolment = education.enrol(
        ctx.conn,
        ctx.require_actor(),
        programme_code=args.programme,
        participant_name=args.participant_name,
        seats=args.seats,
        email=args.email,
        concession_bp=parse_percent_bp(args.concession, "concession"),
    )
    return Result(enrolment, _enrolment_table([enrolment]))


def _enrolments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = education.list_enrolments(ctx.conn, programme_code=args.programme, status=args.status)
    return Result(rows, _enrolment_table(rows))


def _enrolment_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    enrolment = education.cancel_enrolment(ctx.conn, ctx.require_actor(), args.id)
    text = _enrolment_table([enrolment])
    if enrolment["promoted_enrolment_ids"]:
        promoted = ", ".join(f"#{pid}" for pid in enrolment["promoted_enrolment_ids"])
        text += f"\nPromoted from the waitlist: {promoted}."
    if enrolment["refund_due_cents"]:
        text += f"\nRefund due: {format_cents(int(enrolment['refund_due_cents']))}."
    return Result(enrolment, text)


def _pay(ctx: Context, args: argparse.Namespace) -> Result:
    enrolment = education.record_payment(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(enrolment, _enrolment_table([enrolment]))


def _waive(ctx: Context, args: argparse.Namespace) -> Result:
    enrolment = education.waive_fee(ctx.conn, ctx.require_actor(), args.id, reason=args.reason)
    return Result(enrolment, _enrolment_table([enrolment]))


def _attend(ctx: Context, args: argparse.Namespace) -> Result:
    enrolment = education.mark_attendance(
        ctx.conn, ctx.require_actor(), args.id, attended=True, now=args.now
    )
    return Result(enrolment, _enrolment_table([enrolment]))


def _no_show(ctx: Context, args: argparse.Namespace) -> Result:
    enrolment = education.mark_attendance(
        ctx.conn, ctx.require_actor(), args.id, attended=False, now=args.now
    )
    return Result(enrolment, _enrolment_table([enrolment]))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = education.programme_report(ctx.conn, args.programme)
    programme = report["programme"]
    lines = [
        f"{programme['code']} ({programme['title']}): {report['seats_taken']}/"
        f"{report['capacity']} seats ({report['fill_percent']}% full),"
        f" {report['waitlisted_seats']} waitlisted seat(s),"
        f" {report['sessions_completed']}/{report['sessions_total']}"
        " session(s) completed.",
        "Enrolments: "
        + ", ".join(
            f"{status} {count}" for status, count in report["enrolments_by_status"].items()
        ),
        f"Collected {format_cents(int(report['revenue_collected_cents']))},"
        f" outstanding {format_cents(int(report['outstanding_cents']))},"
        f" refunds due {format_cents(int(report['refunds_due_cents']))},"
        f" {report['waived_count']} waived.",
    ]
    return Result(report, "\n".join(lines))


def _facilitators(ctx: Context, args: argparse.Namespace) -> Result:
    rows = education.facilitator_load(ctx.conn, starts_on=args.starts_on, ends_on=args.ends_on)
    text = table(
        rows,
        [
            ("facilitator_code", "Facilitator"),
            ("facilitator_name", "Name"),
            ("sessions", "Sessions"),
            ("minutes", "Minutes"),
            ("programmes", "Programmes"),
        ],
    )
    return Result(rows, text)
