"""CLI commands for auditions: sessions, slots, applications, scores."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import auditions
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table


def _session_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("production_code", "Production"),
            ("role_code", "Role"),
            ("kind", "Kind"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("slots", "Slots"),
            ("capacity", "Capacity"),
            ("places_taken", "Taken"),
            ("checked_in", "Seen"),
            ("no_shows", "No-shows"),
            ("fill_percent", "Fill %"),
            ("status", "Status"),
        ],
    )


def _slot_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("session_code", "Session"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("room", "Room"),
            ("capacity", "Capacity"),
            ("taken", "Taken"),
            ("places_free", "Free"),
            ("checked_in", "Seen"),
            ("status", "Status"),
        ],
    )


def _application_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("applicant_name", "Applicant"),
            ("email", "Email"),
            ("production_code", "Production"),
            ("role_code", "Role"),
            ("person_code", "Person"),
            ("stage", "Stage"),
            ("status", "Status"),
            ("seen_count", "Seen"),
            ("average_score", "Avg score"),
        ],
    )


def _booking_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("application_id", "Application"),
            ("applicant_name", "Applicant"),
            ("session_code", "Session"),
            ("session_kind", "Kind"),
            ("starts_at", "Starts"),
            ("room", "Room"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``audition`` command group."""
    group = add_group(subparsers, "audition", "Audition sessions, slots, scores, decisions")

    session_add = add_command(group, "session-add", "Create an audition session", _session_add)
    session_add.add_argument("code")
    session_add.add_argument("production")
    session_add.add_argument("starts_at")
    session_add.add_argument("ends_at")
    session_add.add_argument("--kind", choices=auditions.SESSION_KINDS, default="initial")
    session_add.add_argument("--role")
    session_add.add_argument("--title", default="")
    session_add.add_argument("--location", default="")
    session_add.add_argument("--notes", default="")

    session_status = add_command(
        group, "session-status", "Move a session through its lifecycle", _session_status
    )
    session_status.add_argument("code")
    session_status.add_argument("status", choices=auditions.SESSION_STATUSES)

    session_list = add_command(group, "session-list", "List audition sessions", _session_list)
    session_list.add_argument("--production")
    session_list.add_argument("--status", choices=auditions.SESSION_STATUSES)

    slot_add = add_command(group, "slot-add", "Add a slot to a session", _slot_add)
    slot_add.add_argument("session")
    slot_add.add_argument("starts_at")
    slot_add.add_argument("ends_at")
    slot_add.add_argument("--capacity", type=int, default=1)
    slot_add.add_argument("--room", default="")

    slot_status = add_command(group, "slot-status", "Open/close/cancel a slot", _slot_status)
    slot_status.add_argument("slot_id", type=int)
    slot_status.add_argument("status", choices=auditions.SLOT_STATUSES)

    slot_list = add_command(group, "slot-list", "List a session's slots", _slot_list)
    slot_list.add_argument("session")

    apply_cmd = add_command(group, "apply", "Register an applicant", _apply)
    apply_cmd.add_argument("production")
    apply_cmd.add_argument("--name", default="")
    apply_cmd.add_argument("--email", default="")
    apply_cmd.add_argument("--role")
    apply_cmd.add_argument("--person")
    apply_cmd.add_argument("--phone", default="")
    apply_cmd.add_argument("--agent", default="")
    apply_cmd.add_argument("--notes", default="")

    application_list = add_command(
        group, "application-list", "List applications", _application_list
    )
    application_list.add_argument("--production")
    application_list.add_argument("--role")
    application_list.add_argument("--status", choices=auditions.APPLICATION_STATUSES)

    book = add_command(group, "book", "Book an application into a slot", _book)
    book.add_argument("application_id", type=int)
    book.add_argument("slot_id", type=int)

    cancel = add_command(group, "booking-cancel", "Cancel a booking", _booking_cancel)
    cancel.add_argument("booking_id", type=int)

    attendance = add_command(group, "attendance", "Check in or mark a no-show", _attendance)
    attendance.add_argument("booking_id", type=int)
    attendance.add_argument("outcome", choices=("checked_in", "no_show"))
    attendance.add_argument("--at")

    booking_list = add_command(group, "booking-list", "List bookings", _booking_list)
    booking_list.add_argument("--session")
    booking_list.add_argument("--application", type=int)

    score = add_command(group, "score", "Record a panel score", _score)
    score.add_argument("application_id", type=int)
    score.add_argument("session")
    score.add_argument("panellist")
    score.add_argument("criterion", choices=auditions.CRITERIA)
    score.add_argument("score", type=float)
    score.add_argument("--comment", default="")

    scores = add_command(group, "scores", "Show an application's panel marks", _scores)
    scores.add_argument("application_id", type=int)

    ranking = add_command(group, "ranking", "Rank applicants by average score", _ranking)
    ranking.add_argument("production")
    ranking.add_argument("--role")
    ranking.add_argument("--stage", choices=auditions.SESSION_KINDS)

    callback = add_command(group, "callback", "Invite a seen applicant to callbacks", _callback)
    callback.add_argument("application_id", type=int)

    decide = add_command(group, "decide", "Offer, waitlist or reject", _decide)
    decide.add_argument("application_id", type=int)
    decide.add_argument("decision", choices=auditions.DECISIONS)
    decide.add_argument("--note", default="")

    withdraw = add_command(group, "withdraw", "Withdraw an application", _withdraw)
    withdraw.add_argument("application_id", type=int)

    report = add_command(group, "report", "Audition reports", _report)
    report.add_argument("kind", choices=("fill", "funnel"))
    report.add_argument("production")


def _session_add(ctx: Context, args: argparse.Namespace) -> Result:
    session = auditions.add_session(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        kind=args.kind,
        role_code=args.role,
        title=args.title,
        location=args.location,
        notes=args.notes,
    )
    return Result(session, _session_table([session]))


def _session_status(ctx: Context, args: argparse.Namespace) -> Result:
    session = auditions.set_session_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(session, _session_table([session]))


def _session_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = auditions.list_sessions(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _session_table(rows))


def _slot_add(ctx: Context, args: argparse.Namespace) -> Result:
    slot = auditions.add_slot(
        ctx.conn,
        ctx.require_actor(),
        args.session,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        capacity=args.capacity,
        room=args.room,
    )
    return Result(slot, _slot_table([slot]))


def _slot_status(ctx: Context, args: argparse.Namespace) -> Result:
    slot = auditions.set_slot_status(ctx.conn, ctx.require_actor(), args.slot_id, args.status)
    return Result(slot, _slot_table([slot]))


def _slot_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = auditions.list_slots(ctx.conn, args.session)
    return Result(rows, _slot_table(rows))


def _apply(ctx: Context, args: argparse.Namespace) -> Result:
    application = auditions.apply(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        applicant_name=args.name,
        email=args.email,
        role_code=args.role,
        person_code=args.person,
        phone=args.phone,
        agent_name=args.agent,
        notes=args.notes,
    )
    return Result(application, _application_table([application]))


def _application_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = auditions.list_applications(
        ctx.conn, production_code=args.production, role_code=args.role, status=args.status
    )
    return Result(rows, _application_table(rows))


def _book(ctx: Context, args: argparse.Namespace) -> Result:
    booking = auditions.book(ctx.conn, ctx.require_actor(), args.application_id, args.slot_id)
    return Result(booking, _booking_table([booking]))


def _booking_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    booking = auditions.cancel_booking(ctx.conn, ctx.require_actor(), args.booking_id)
    return Result(booking, _booking_table([booking]))


def _attendance(ctx: Context, args: argparse.Namespace) -> Result:
    booking = auditions.mark_attendance(
        ctx.conn, ctx.require_actor(), args.booking_id, args.outcome, at=args.at
    )
    return Result(booking, _booking_table([booking]))


def _booking_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = auditions.list_bookings(
        ctx.conn, session_code=args.session, application_id=args.application
    )
    return Result(rows, _booking_table(rows))


def _score(ctx: Context, args: argparse.Namespace) -> Result:
    result = auditions.add_score(
        ctx.conn,
        ctx.require_actor(),
        args.application_id,
        session_code=args.session,
        panellist=args.panellist,
        criterion=args.criterion,
        score=args.score,
        comment=args.comment,
    )
    text = (
        f"{result['applicant_name']}: {result['score_count']} mark(s),"
        f" average {result['average_score']}"
    )
    return Result(result, text)


def _scores(ctx: Context, args: argparse.Namespace) -> Result:
    rows = auditions.list_scores(ctx.conn, args.application_id)
    text = table(
        rows,
        [
            ("session_code", "Session"),
            ("session_kind", "Kind"),
            ("panellist", "Panellist"),
            ("criterion", "Criterion"),
            ("score", "Score"),
            ("comment", "Comment"),
        ],
    )
    return Result(rows, text)


def _ranking(ctx: Context, args: argparse.Namespace) -> Result:
    rows = auditions.ranking(ctx.conn, args.production, role_code=args.role, stage=args.stage)
    text = table(
        rows,
        [
            ("rank", "Rank"),
            ("id", "ID"),
            ("applicant_name", "Applicant"),
            ("role_code", "Role"),
            ("stage", "Stage"),
            ("status", "Status"),
            ("panellists", "Panellists"),
            ("score_count", "Marks"),
            ("average_score", "Average"),
        ],
    )
    return Result(rows, text)


def _callback(ctx: Context, args: argparse.Namespace) -> Result:
    application = auditions.invite_callback(ctx.conn, ctx.require_actor(), args.application_id)
    return Result(application, _application_table([application]))


def _decide(ctx: Context, args: argparse.Namespace) -> Result:
    application = auditions.decide(
        ctx.conn, ctx.require_actor(), args.application_id, args.decision, note=args.note
    )
    return Result(application, _application_table([application]))


def _withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    application = auditions.withdraw(ctx.conn, ctx.require_actor(), args.application_id)
    return Result(application, _application_table([application]))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "fill":
        report = auditions.fill_report(ctx.conn, args.production)
        text = _session_table(report["sessions"])
        text += (
            f"\nCapacity {report['capacity']}, taken {report['places_taken']},"
            f" seen {report['checked_in']}, no-shows {report['no_shows']},"
            f" fill {report['fill_percent']}%"
        )
        return Result(report, text)
    report = auditions.funnel_report(ctx.conn, args.production)
    text = table(
        report["funnel"],
        [("stage", "Stage"), ("count", "Count"), ("conversion_percent", "Conversion %")],
    )
    text += f"\nOffer rate: {report['offer_rate_percent']}%"
    return Result(report, text)
