"""CLI commands for literary management (new writing)."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import literary
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents, parse_percent_bp


def _writer_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("person_code", "Writer"),
            ("display_name", "Name"),
            ("agent_name", "Agent"),
            ("status", "Status"),
            ("submissions", "Subs"),
            ("active_commissions", "Commissions"),
            ("active_options", "Options"),
        ],
    )


def _submission_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("writer_code", "Writer"),
            ("title", "Title"),
            ("received_on", "Received"),
            ("status", "Status"),
            ("reader_count", "Readers"),
            ("mean_score", "Mean"),
            ("turnaround_due_on", "Due"),
        ],
    )


def _commission_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["fee"] = format_cents(int(row["fee_cents"]))
        item["paid"] = format_cents(int(row["paid_cents"]))
        item["outstanding"] = format_cents(int(row["outstanding_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Commission"),
            ("writer_code", "Writer"),
            ("working_title", "Title"),
            ("status", "Status"),
            ("fee", "Fee"),
            ("paid", "Paid"),
            ("outstanding", "Outstanding"),
        ],
    )


def _commission_text(data: dict[str, Any]) -> str:
    shown = dict(data)
    shown["fee"] = format_cents(int(data["fee_cents"]))
    head = key_values(
        shown,
        [
            ("code", "Commission"),
            ("writer_code", "Writer"),
            ("working_title", "Title"),
            ("editor_name", "Editor"),
            ("fee", "Fee"),
            ("contract_signed_on", "Signed"),
            ("status", "Status"),
        ],
    )
    milestones = []
    for milestone in data["milestones"]:
        item = dict(milestone)
        item["amount"] = format_cents(int(milestone["amount_cents"]))
        milestones.append(item)
    body = table(
        milestones,
        [
            ("kind", "Milestone"),
            ("percent_bp", "bp"),
            ("amount", "Amount"),
            ("due_on", "Due"),
            ("status", "Status"),
            ("accepted_by", "Accepted by"),
            ("paid_on", "Paid"),
        ],
    )
    return f"{head}\n{body}"


def _option_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["total_fee"] = format_cents(int(row["total_fee_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Option"),
            ("writer_code", "Writer"),
            ("title", "Title"),
            ("status", "Status"),
            ("starts_on", "Starts"),
            ("expires_on", "Expires"),
            ("total_fee", "Fees"),
            ("production_code", "Production"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``literary`` command group."""
    group = add_group(subparsers, "literary", "Literary management and new writing")

    writer = add_command(group, "writer-add", "Register a writer (person code)", _writer_add)
    writer.add_argument("person")
    writer.add_argument("--pen-name", default="")
    writer.add_argument("--notes", default="")

    writers = add_command(group, "writers", "List writers", _writer_list)
    writers.add_argument("--status", choices=literary.WRITER_STATUSES)

    writer_status = add_command(group, "writer-status", "Activate/deactivate", _writer_status)
    writer_status.add_argument("person")
    writer_status.add_argument("status", choices=literary.WRITER_STATUSES)

    history = add_command(group, "writer-history", "A writer's full history", _writer_history)
    history.add_argument("person")

    submission = add_command(group, "submission-add", "Log a script submission", _submission_add)
    submission.add_argument("writer")
    submission.add_argument("title")
    submission.add_argument("received_on")
    submission.add_argument("--genre", default="")
    submission.add_argument("--synopsis", default="")
    submission.add_argument("--pages", type=int, default=0)
    submission.add_argument("--cast-size", type=int, default=0)
    submission.add_argument("--target-days", type=int, default=literary.DEFAULT_TURNAROUND_DAYS)

    submissions = add_command(group, "submissions", "List submissions", _submission_list)
    submissions.add_argument("--status", choices=literary.SUBMISSION_STATUSES)
    submissions.add_argument("--writer")

    show = add_command(group, "submission-show", "Show one submission", _submission_show)
    show.add_argument("submission_id", type=int)

    reading = add_command(group, "submission-reading", "Start reading", _submission_reading)
    reading.add_argument("submission_id", type=int)
    reading.add_argument("started_on")

    report = add_command(group, "reader-report", "Record a reader report", _reader_report)
    report.add_argument("submission_id", type=int)
    report.add_argument("reader")
    report.add_argument("score", type=int)
    report.add_argument("recommendation", choices=literary.RECOMMENDATIONS)
    report.add_argument("reported_on")
    report.add_argument("--summary", required=True)

    shortlist = add_command(group, "submission-shortlist", "Shortlist (two readers)", _shortlist)
    shortlist.add_argument("submission_id", type=int)
    shortlist.add_argument("decided_on")

    reject = add_command(group, "submission-reject", "Reject with a category", _reject)
    reject.add_argument("submission_id", type=int)
    reject.add_argument("category", choices=literary.REJECTION_CATEGORIES)
    reject.add_argument("decided_on")
    reject.add_argument("--note", default="")

    withdraw = add_command(group, "submission-withdraw", "Writer withdraws", _withdraw)
    withdraw.add_argument("submission_id", type=int)
    withdraw.add_argument("withdrawn_on")

    commission = add_command(group, "commission-add", "Contract a writer", _commission_add)
    commission.add_argument("code")
    commission.add_argument("writer")
    commission.add_argument("title")
    commission.add_argument("fee")
    commission.add_argument("editor")
    commission.add_argument("signed_on")
    commission.add_argument("--signing-percent", default="25")
    commission.add_argument("--first-percent", default="25")
    commission.add_argument("--second-percent", default="25")
    commission.add_argument("--final-percent", default="25")
    commission.add_argument("--first-due", required=True)
    commission.add_argument("--second-due", required=True)
    commission.add_argument("--final-due", required=True)
    commission.add_argument("--submission-id", type=int)

    commissions = add_command(group, "commissions", "List commissions", _commission_list)
    commissions.add_argument("--status", choices=literary.COMMISSION_STATUSES)
    commissions.add_argument("--writer")

    commission_show = add_command(group, "commission-show", "Show a commission", _commission_show)
    commission_show.add_argument("code")

    draft = add_command(group, "draft-deliver", "Record a draft delivery", _draft_deliver)
    draft.add_argument("commission")
    draft.add_argument("submitted_on")
    draft.add_argument("pages", type=int)
    draft.add_argument("words", type=int)
    draft.add_argument("--milestone", default="", choices=("", *literary.DRAFT_MILESTONE_KINDS))
    draft.add_argument("--deadline", default="")

    drafts = add_command(group, "drafts", "List a commission's drafts", _draft_list)
    drafts.add_argument("commission")

    note = add_command(group, "draft-note", "Dramaturg note with verdict", _draft_note)
    note.add_argument("draft_id", type=int)
    note.add_argument("author")
    note.add_argument("verdict", choices=literary.NOTE_VERDICTS)
    note.add_argument("noted_on")
    note.add_argument("--note", required=True)

    accept = add_command(group, "milestone-accept", "Accept a milestone", _milestone_accept)
    accept.add_argument("commission")
    accept.add_argument("kind", choices=literary.MILESTONE_KINDS)
    accept.add_argument("accepted_by")
    accept.add_argument("accepted_on")

    pay = add_command(group, "milestone-pay", "Pay an accepted milestone", _milestone_pay)
    pay.add_argument("commission")
    pay.add_argument("kind", choices=literary.MILESTONE_KINDS)
    pay.add_argument("paid_on")
    pay.add_argument("reference")

    cancel = add_command(group, "commission-cancel", "Cancel with a kill fee", _commission_cancel)
    cancel.add_argument("commission")
    cancel.add_argument("cancelled_on")
    cancel.add_argument("kill_percent")
    cancel.add_argument("reason")

    kill = add_command(group, "kill-fee-pay", "Pay the kill fee", _kill_fee_pay)
    kill.add_argument("commission")
    kill.add_argument("paid_on")
    kill.add_argument("reference")

    reading_add = add_command(
        group, "reading-schedule", "Schedule a workshop/reading", _reading_add
    )
    reading_add.add_argument("draft_id", type=int)
    reading_add.add_argument("kind", choices=literary.READING_KINDS)
    reading_add.add_argument("scheduled_on")
    reading_add.add_argument("room")
    reading_add.add_argument("cast_size", type=int)
    reading_add.add_argument("--cost", default="0")

    readings = add_command(group, "readings", "List workshops/readings", _reading_list)
    readings.add_argument("--commission")
    readings.add_argument("--status", choices=literary.READING_STATUSES)

    complete = add_command(group, "reading-complete", "Complete with an outcome", _reading_complete)
    complete.add_argument("reading_id", type=int)
    complete.add_argument("outcome", choices=literary.READING_OUTCOMES)
    complete.add_argument("--on", default="")
    complete.add_argument("--audience", type=int, default=0)
    complete.add_argument("--notes", default="")

    reading_cancel = add_command(group, "reading-cancel", "Cancel a reading", _reading_cancel)
    reading_cancel.add_argument("reading_id", type=int)
    reading_cancel.add_argument("reason")

    option = add_command(group, "option-add", "Option a script", _option_add)
    option.add_argument("code")
    option.add_argument("writer")
    option.add_argument("fee")
    option.add_argument("starts_on")
    option.add_argument("months", type=int)
    option.add_argument("--submission-id", type=int)
    option.add_argument("--commission", default="")
    option.add_argument("--title", default="")

    options = add_command(group, "options", "List options", _option_list)
    options.add_argument("--status", choices=literary.OPTION_STATUSES)

    option_show = add_command(group, "option-show", "Show one option", _option_show)
    option_show.add_argument("code")

    renew = add_command(group, "option-renew", "Renew a live option", _option_renew)
    renew.add_argument("code")
    renew.add_argument("renewed_on")
    renew.add_argument("months", type=int)
    renew.add_argument("fee")

    exercise = add_command(group, "option-exercise", "Exercise into a production", _option_exercise)
    exercise.add_argument("code")
    exercise.add_argument("production")
    exercise.add_argument("exercised_on")

    lapse = add_command(group, "option-lapse", "Let an option lapse", _option_lapse)
    lapse.add_argument("code")
    lapse.add_argument("lapsed_on")

    pipeline = add_command(group, "pipeline", "Submission pipeline report", _pipeline)
    pipeline.add_argument("as_of")

    overdue_subs = add_command(group, "overdue-submissions", "Overdue submissions", _overdue_subs)
    overdue_subs.add_argument("as_of")

    overdue_drafts = add_command(group, "overdue-deliveries", "Overdue deliveries", _overdue_drafts)
    overdue_drafts.add_argument("as_of")

    add_command(group, "money", "Commission money report", _money_report)

    expiring = add_command(group, "options-expiring", "Options expiring soon", _options_expiring)
    expiring.add_argument("as_of")
    expiring.add_argument("--within-days", type=int, default=90)

    report_cmd = add_command(group, "report", "Literary digest", _report)
    report_cmd.add_argument("as_of")


def _writer_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.add_writer(
        ctx.conn, ctx.require_actor(), args.person, pen_name=args.pen_name, notes=args.notes
    )
    return Result(data, f"Writer {data['person_code']} ({data['display_name']}) registered.")


def _writer_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = literary.list_writers(ctx.conn, status=args.status)
    return Result(rows, _writer_table(rows))


def _writer_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.set_writer_status(ctx.conn, ctx.require_actor(), args.person, args.status)
    return Result(data, f"Writer {data['person_code']} is now {data['status']}.")


def _writer_history(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.writer_history(ctx.conn, args.person)
    writer = data["writer"]
    text = (
        f"{writer['person_code']} ({writer['display_name']}):"
        f" {data['submission_count']} submission(s),"
        f" {data['commission_count']} commission(s),"
        f" {data['option_count']} option(s);"
        f" paid {format_cents(int(data['paid_cents']))},"
        f" outstanding {format_cents(int(data['outstanding_cents']))},"
        f" option fees {format_cents(int(data['option_fees_cents']))}."
    )
    return Result(data, text)


def _submission_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.add_submission(
        ctx.conn,
        ctx.require_actor(),
        args.writer,
        title=args.title,
        received_on=args.received_on,
        genre=args.genre,
        synopsis=args.synopsis,
        page_count=args.pages,
        cast_size=args.cast_size,
        turnaround_target_days=args.target_days,
    )
    return Result(
        data,
        f"Submission {data['id']}: {data['title']!r} from {data['writer_code']}"
        f" (turnaround due {data['turnaround_due_on']}).",
    )


def _submission_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = literary.list_submissions(ctx.conn, status=args.status, writer_code=args.writer)
    return Result(rows, _submission_table(rows))


def _submission_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.get_submission(ctx.conn, args.submission_id)
    return Result(data, _submission_table([data]))


def _submission_reading(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.start_reading(
        ctx.conn, ctx.require_actor(), args.submission_id, started_on=args.started_on
    )
    return Result(data, f"Submission {data['id']} is now in reading.")


def _reader_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.add_reader_report(
        ctx.conn,
        ctx.require_actor(),
        args.submission_id,
        reader=args.reader,
        score=args.score,
        recommendation=args.recommendation,
        summary=args.summary,
        reported_on=args.reported_on,
    )
    return Result(
        data,
        f"Report recorded on submission {data['id']}:"
        f" {data['reader_count']} reader(s), mean {data['mean_score']}.",
    )


def _shortlist(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.shortlist_submission(
        ctx.conn, ctx.require_actor(), args.submission_id, decided_on=args.decided_on
    )
    return Result(
        data,
        f"Submission {data['id']} shortlisted after {data['turnaround_days']} day(s).",
    )


def _reject(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.reject_submission(
        ctx.conn,
        ctx.require_actor(),
        args.submission_id,
        category=args.category,
        decided_on=args.decided_on,
        note=args.note,
    )
    return Result(data, f"Submission {data['id']} rejected ({data['rejection_category']}).")


def _withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.withdraw_submission(
        ctx.conn, ctx.require_actor(), args.submission_id, withdrawn_on=args.withdrawn_on
    )
    return Result(data, f"Submission {data['id']} withdrawn.")


def _commission_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.add_commission(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        writer_code=args.writer,
        working_title=args.title,
        editor=args.editor,
        fee_cents=parse_cents(args.fee, "fee"),
        contract_signed_on=args.signed_on,
        signing_bp=parse_percent_bp(args.signing_percent, "signing percent"),
        first_draft_bp=parse_percent_bp(args.first_percent, "first draft percent"),
        second_draft_bp=parse_percent_bp(args.second_percent, "second draft percent"),
        final_bp=parse_percent_bp(args.final_percent, "final percent"),
        first_draft_due_on=args.first_due,
        second_draft_due_on=args.second_due,
        final_due_on=args.final_due,
        submission_id=args.submission_id,
    )
    return Result(
        data,
        f"Commission {data['code']}: {format_cents(int(data['fee_cents']))}"
        f" to {data['writer_code']} over four milestones.",
    )


def _commission_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = literary.list_commissions(ctx.conn, status=args.status, writer_code=args.writer)
    return Result(rows, _commission_table(rows))


def _commission_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.get_commission(ctx.conn, args.code)
    return Result(data, _commission_text(data))


def _draft_deliver(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.deliver_draft(
        ctx.conn,
        ctx.require_actor(),
        args.commission,
        submitted_on=args.submitted_on,
        page_count=args.pages,
        word_count=args.words,
        milestone_kind=args.milestone,
        deadline_on=args.deadline,
    )
    late = f", {data['days_late']} day(s) late" if data["days_late"] else ""
    return Result(
        data,
        f"Draft {data['draft_number']} (#{data['id']}) delivered for"
        f" {data['commission_code']}{late}.",
    )


def _draft_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = literary.list_drafts(ctx.conn, args.commission)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("draft_number", "Draft"),
                ("milestone_kind", "Milestone"),
                ("submitted_on", "Submitted"),
                ("deadline_on", "Deadline"),
                ("days_late", "Days late"),
                ("page_count", "Pages"),
                ("word_count", "Words"),
            ],
        ),
    )


def _draft_note(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.add_draft_note(
        ctx.conn,
        ctx.require_actor(),
        args.draft_id,
        author=args.author,
        verdict=args.verdict,
        note=args.note,
        noted_on=args.noted_on,
    )
    return Result(data, f"Note recorded on draft {data['id']} (verdict {args.verdict}).")


def _milestone_accept(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.accept_milestone(
        ctx.conn,
        ctx.require_actor(),
        args.commission,
        args.kind,
        accepted_by=args.accepted_by,
        accepted_on=args.accepted_on,
    )
    return Result(data, f"Milestone {args.kind} of {data['code']} accepted.")


def _milestone_pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.pay_milestone(
        ctx.conn,
        ctx.require_actor(),
        args.commission,
        args.kind,
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(
        data,
        f"Milestone {args.kind} of {data['code']} paid;"
        f" {format_cents(int(data['outstanding_cents']))} outstanding"
        f" (commission {data['status']}).",
    )


def _commission_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.cancel_commission(
        ctx.conn,
        ctx.require_actor(),
        args.commission,
        cancelled_on=args.cancelled_on,
        kill_fee_bp=parse_percent_bp(args.kill_percent, "kill fee percent"),
        reason=args.reason,
    )
    return Result(
        data,
        f"Commission {data['code']} cancelled; kill fee"
        f" {format_cents(int(data['kill_fee_cents']))}.",
    )


def _kill_fee_pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.pay_kill_fee(
        ctx.conn,
        ctx.require_actor(),
        args.commission,
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(
        data,
        f"Kill fee of {format_cents(int(data['kill_fee_cents']))}" f" paid for {data['code']}.",
    )


def _reading_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.schedule_reading(
        ctx.conn,
        ctx.require_actor(),
        args.draft_id,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        room=args.room,
        cast_size=args.cast_size,
        cost_cents=parse_cents(args.cost, "cost"),
    )
    return Result(
        data,
        f"{data['kind'].title()} {data['id']} scheduled {data['scheduled_on']}"
        f" in {data['room']} for draft {data['draft_number']}"
        f" of {data['commission_code']}.",
    )


def _reading_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = literary.list_readings(ctx.conn, commission_code=args.commission, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("commission_code", "Commission"),
                ("draft_number", "Draft"),
                ("kind", "Kind"),
                ("scheduled_on", "On"),
                ("room", "Room"),
                ("cast_size", "Cast"),
                ("status", "Status"),
                ("outcome", "Outcome"),
            ],
        ),
    )


def _reading_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.complete_reading(
        ctx.conn,
        ctx.require_actor(),
        args.reading_id,
        outcome=args.outcome,
        completed_on=args.on,
        audience_size=args.audience,
        notes=args.notes,
    )
    return Result(data, f"Reading {data['id']} completed: {data['outcome']}.")


def _reading_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.cancel_reading(
        ctx.conn, ctx.require_actor(), args.reading_id, reason=args.reason
    )
    return Result(data, f"Reading {data['id']} cancelled.")


def _option_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.add_option(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        writer_code=args.writer,
        fee_cents=parse_cents(args.fee, "fee"),
        starts_on=args.starts_on,
        period_months=args.months,
        submission_id=args.submission_id,
        commission_code=args.commission,
        title=args.title,
    )
    return Result(
        data,
        f"Option {data['code']} on {data['title']!r} until {data['expires_on']}.",
    )


def _option_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = literary.list_options(ctx.conn, status=args.status)
    return Result(rows, _option_table(rows))


def _option_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.get_option(ctx.conn, args.code)
    return Result(data, _option_table([data]))


def _option_renew(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.renew_option(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        renewed_on=args.renewed_on,
        extra_months=args.months,
        fee_cents=parse_cents(args.fee, "fee"),
    )
    return Result(data, f"Option {data['code']} renewed until {data['expires_on']}.")


def _option_exercise(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.exercise_option(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        production_code=args.production,
        exercised_on=args.exercised_on,
    )
    return Result(
        data, f"Option {data['code']} exercised into production {data['production_code']}."
    )


def _option_lapse(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.lapse_option(ctx.conn, ctx.require_actor(), args.code, lapsed_on=args.lapsed_on)
    return Result(data, f"Option {data['code']} lapsed.")


def _pipeline(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.pipeline_report(ctx.conn, as_of=args.as_of)
    counts = ", ".join(f"{k} {v}" for k, v in data["by_status"].items() if v) or "none"
    return Result(
        data,
        f"Pipeline {data['as_of']}: {counts}; median turnaround"
        f" {data['median_turnaround_days']} day(s), {data['overdue']} overdue.",
    )


def _overdue_subs(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.overdue_submissions(ctx.conn, as_of=args.as_of)
    text = table(
        data["overdue"],
        [
            ("id", "ID"),
            ("writer_code", "Writer"),
            ("title", "Title"),
            ("received_on", "Received"),
            ("turnaround_due_on", "Due"),
            ("days_overdue", "Days overdue"),
            ("status", "Status"),
        ],
    )
    return Result(data, text, exit_code=1 if data["count"] else 0)


def _overdue_drafts(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.overdue_deliveries(ctx.conn, as_of=args.as_of)
    text = table(
        data["overdue"],
        [
            ("commission_code", "Commission"),
            ("writer_code", "Writer"),
            ("kind", "Milestone"),
            ("due_on", "Due"),
            ("days_overdue", "Days overdue"),
        ],
    )
    return Result(data, text, exit_code=1 if data["count"] else 0)


def _money_report(ctx: Context, _args: argparse.Namespace) -> Result:
    data = literary.commission_money_report(ctx.conn)
    shown = []
    for row in data["commissions"]:
        item = dict(row)
        item["committed"] = format_cents(int(row["committed_cents"]))
        item["paid"] = format_cents(int(row["paid_cents"]))
        item["outstanding"] = format_cents(int(row["outstanding_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("commission_code", "Commission"),
            ("writer_code", "Writer"),
            ("status", "Status"),
            ("committed", "Committed"),
            ("paid", "Paid"),
            ("outstanding", "Outstanding"),
        ],
    )
    text += (
        f"\nCommitted {format_cents(int(data['committed_cents']))},"
        f" paid {format_cents(int(data['paid_cents']))},"
        f" outstanding {format_cents(int(data['outstanding_cents']))}"
        f" (kill fees outstanding"
        f" {format_cents(int(data['kill_fees_outstanding_cents']))})."
    )
    return Result(data, text, exit_code=1 if data["outstanding_cents"] > 0 else 0)


def _options_expiring(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.options_expiring(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = [*data["expired_active"], *data["expiring"]]
    text = table(
        rows,
        [
            ("code", "Option"),
            ("writer_code", "Writer"),
            ("title", "Title"),
            ("expires_on", "Expires"),
            ("days_left", "Days left"),
        ],
    )
    return Result(data, text, exit_code=1 if rows else 0)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    data = literary.summary_report(ctx.conn, as_of=args.as_of)
    pipeline = data["pipeline"]
    text = (
        f"Literary {data['as_of']}: {data['writers']} writer(s),"
        f" {pipeline['total']} submission(s) ({pipeline['overdue']} overdue),"
        f" {data['overdue_deliveries']} overdue deliver(ies),"
        f" committed {format_cents(int(data['committed_cents']))},"
        f" outstanding {format_cents(int(data['outstanding_cents']))},"
        f" {data['options_expiring_90d']} option(s) expiring in 90 days."
    )
    return Result(data, text)
