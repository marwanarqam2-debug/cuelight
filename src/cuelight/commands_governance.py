"""CLI commands for charity and board governance."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import governance
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_bp, format_cents


def register(subparsers: Any) -> None:
    """Register the ``governance`` command group."""
    group = add_group(subparsers, "governance", "Trustees, meetings, filings, risks")

    trustee = add_command(group, "trustee-add", "Appoint a trustee", _trustee_add)
    trustee.add_argument("code")
    trustee.add_argument("name")
    trustee.add_argument("email")
    trustee.add_argument("appointed_on")
    trustee.add_argument("term_ends_on")
    trustee.add_argument("--role", default="trustee", choices=governance.TRUSTEE_ROLES)
    trustee.add_argument("--not-independent", action="store_true")
    trustee.add_argument("--terms-served", type=int, default=1)
    trustee.add_argument("--max-terms", type=int, default=3)
    trustee.add_argument("--skills", default="")
    trustee.add_argument("--notes", default="")

    trustees = add_command(group, "trustees", "List trustees", _trustee_list)
    trustees.add_argument("--status", choices=governance.TRUSTEE_STATUSES)
    trustees.add_argument("--role", choices=governance.TRUSTEE_ROLES)

    trustee_show = add_command(group, "trustee-show", "Show one trustee", _trustee_show)
    trustee_show.add_argument("code")
    trustee_show.add_argument("--as-of")

    reappoint = add_command(group, "trustee-reappoint", "Reappoint a trustee", _reappoint)
    reappoint.add_argument("code")
    reappoint.add_argument("new_term_ends_on")

    role = add_command(group, "trustee-role", "Change a trustee role", _trustee_role)
    role.add_argument("code")
    role.add_argument("role", choices=governance.TRUSTEE_ROLES)

    leave = add_command(group, "trustee-leave", "Retire/resign/remove a trustee", _leave)
    leave.add_argument("code")
    leave.add_argument("status", choices=("retired", "resigned", "removed"))
    leave.add_argument("on")
    leave.add_argument("reason")

    committee = add_command(group, "committee-add", "Register a committee", _committee_add)
    committee.add_argument("code")
    committee.add_argument("name")
    committee.add_argument("--kind", default="other", choices=governance.COMMITTEE_KINDS)
    committee.add_argument("--quorum-percent", type=float, default=50.0)
    committee.add_argument("--quorum-minimum", type=int, default=2)
    committee.add_argument("--notes", default="")

    committees = add_command(group, "committees", "List committees", _committee_list)
    committees.add_argument("--status", choices=governance.COMMITTEE_STATUSES)
    committees.add_argument("--kind", choices=governance.COMMITTEE_KINDS)

    committee_show = add_command(group, "committee-show", "Show one committee", _committee_show)
    committee_show.add_argument("code")

    member = add_command(group, "committee-member-add", "Seat a trustee", _member_add)
    member.add_argument("committee")
    member.add_argument("trustee")
    member.add_argument("joined_on")
    member.add_argument("--member-role", default="member", choices=governance.MEMBER_ROLES)

    member_remove = add_command(
        group, "committee-member-remove", "Unseat a trustee", _member_remove
    )
    member_remove.add_argument("committee")
    member_remove.add_argument("trustee")
    member_remove.add_argument("on")

    dissolve = add_command(group, "committee-dissolve", "Dissolve a committee", _dissolve)
    dissolve.add_argument("code")
    dissolve.add_argument("on")
    dissolve.add_argument("reason")

    meeting = add_command(group, "meeting-add", "Schedule a meeting", _meeting_add)
    meeting.add_argument("code")
    meeting.add_argument("title")
    meeting.add_argument("scheduled_at")
    meeting.add_argument("--committee")
    meeting.add_argument("--location", default="")
    meeting.add_argument("--notes", default="")

    meetings = add_command(group, "meetings", "List meetings", _meeting_list)
    meetings.add_argument("--status", choices=governance.MEETING_STATUSES)
    meetings.add_argument("--committee")

    meeting_show = add_command(group, "meeting-show", "Show one meeting", _meeting_show)
    meeting_show.add_argument("code")

    attendance = add_command(group, "attendance", "Record attendance", _attendance)
    attendance.add_argument("meeting")
    attendance.add_argument("trustee")
    attendance.add_argument("attendance", choices=governance.ATTENDANCE_KINDS)
    attendance.add_argument("--note", default="")

    hold = add_command(group, "meeting-hold", "Mark a meeting held", _hold)
    hold.add_argument("code")
    hold.add_argument("on")

    cancel = add_command(group, "meeting-cancel", "Cancel a meeting", _cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    minutes = add_command(group, "minutes-approve", "Approve minutes", _minutes)
    minutes.add_argument("code")
    minutes.add_argument("on")

    agenda = add_command(group, "agenda-add", "Add an agenda item", _agenda_add)
    agenda.add_argument("code")
    agenda.add_argument("meeting")
    agenda.add_argument("title")
    agenda.add_argument("--kind", default="decision", choices=governance.AGENDA_KINDS)
    agenda.add_argument("--counterparty", default="")
    agenda.add_argument("--proposer")
    agenda.add_argument("--seconder")
    agenda.add_argument("--special-majority", action="store_true")

    agenda_list = add_command(group, "agenda", "List agenda items", _agenda_list)
    agenda_list.add_argument("--meeting")
    agenda_list.add_argument("--status", choices=governance.AGENDA_STATUSES)

    agenda_show = add_command(group, "agenda-show", "Show one agenda item", _agenda_show)
    agenda_show.add_argument("code")

    decide = add_command(group, "agenda-decide", "Vote a decision item", _decide)
    decide.add_argument("code")
    decide.add_argument("votes_for", type=int)
    decide.add_argument("votes_against", type=int)
    decide.add_argument("abstentions", type=int)
    decide.add_argument("on")
    decide.add_argument("--note", default="")

    settle = add_command(group, "agenda-settle", "Defer/withdraw/note an item", _settle)
    settle.add_argument("code")
    settle.add_argument("status", choices=("deferred", "withdrawn", "noted"))
    settle.add_argument("on")
    settle.add_argument("--note", default="")

    interest = add_command(group, "interest-declare", "Declare an interest", _interest_add)
    interest.add_argument("code")
    interest.add_argument("trustee")
    interest.add_argument("organisation")
    interest.add_argument("nature")
    interest.add_argument("declared_on")
    interest.add_argument("--valid-until")
    interest.add_argument("--agenda-item")

    interests = add_command(group, "interests", "Register of interests", _interest_list)
    interests.add_argument("--trustee")
    interests.add_argument("--status", choices=governance.INTEREST_STATUSES)

    withdraw = add_command(group, "interest-withdraw", "Withdraw a declaration", _withdraw)
    withdraw.add_argument("code")
    withdraw.add_argument("on")
    withdraw.add_argument("reason")

    filing = add_command(group, "filing-add", "Open a statutory filing", _filing_add)
    filing.add_argument("code")
    filing.add_argument("kind", choices=governance.FILING_KINDS)
    filing.add_argument("period_ends_on")
    filing.add_argument("--notes", default="")

    filings = add_command(group, "filings", "List filings", _filing_list)
    filings.add_argument("--status", choices=governance.FILING_STATUSES)
    filings.add_argument("--kind", choices=governance.FILING_KINDS)
    filings.add_argument("--as-of")

    filing_show = add_command(group, "filing-show", "Show one filing", _filing_show)
    filing_show.add_argument("code")
    filing_show.add_argument("--as-of")

    file_cmd = add_command(group, "filing-file", "Mark a filing submitted", _file)
    file_cmd.add_argument("code")
    file_cmd.add_argument("filed_on")
    file_cmd.add_argument("reference")

    risk = add_command(group, "risk-add", "Enter a risk", _risk_add)
    risk.add_argument("code")
    risk.add_argument("title")
    risk.add_argument("owner")
    risk.add_argument("likelihood", type=int)
    risk.add_argument("impact", type=int)
    risk.add_argument("review_due_on")
    risk.add_argument("--category", default="operational", choices=governance.RISK_CATEGORIES)
    risk.add_argument("--mitigation", default="")
    risk.add_argument("--residual-likelihood", type=int)
    risk.add_argument("--residual-impact", type=int)
    risk.add_argument("--notes", default="")

    risks = add_command(group, "risks", "List risks worst-first", _risk_list)
    risks.add_argument("--status", choices=governance.RISK_STATUSES)
    risks.add_argument("--owner")
    risks.add_argument("--as-of")

    risk_show = add_command(group, "risk-show", "Show one risk", _risk_show)
    risk_show.add_argument("code")
    risk_show.add_argument("--as-of")

    review = add_command(group, "risk-review", "Review a live risk", _risk_review)
    review.add_argument("code")
    review.add_argument("on")
    review.add_argument("next_review_due_on")
    review.add_argument("--likelihood", type=int)
    review.add_argument("--impact", type=int)
    review.add_argument("--residual-likelihood", type=int)
    review.add_argument("--residual-impact", type=int)
    review.add_argument("--mitigation")

    handover = add_command(group, "risk-handover", "Hand a risk over", _risk_handover)
    handover.add_argument("code")
    handover.add_argument("owner")

    close = add_command(group, "risk-close", "Close or accept a risk", _risk_close)
    close.add_argument("code")
    close.add_argument("status", choices=("accepted", "closed"))
    close.add_argument("on")
    close.add_argument("reason")

    board = add_command(group, "board", "Board composition and rotation", _board)
    board.add_argument("as_of")
    board.add_argument("--expiring-within-days", type=int, default=180)

    attendance_report = add_command(
        group, "attendance-report", "Attendance and quorum rates", _attendance_report
    )
    attendance_report.set_defaults()

    filings_report = add_command(group, "filings-report", "Filings due/overdue", _filings_report)
    filings_report.add_argument("as_of")
    filings_report.add_argument("--due-within-days", type=int, default=90)

    risks_report = add_command(
        group, "risks-report", "Top risks and overdue reviews", _risks_report
    )
    risks_report.add_argument("as_of")
    risks_report.add_argument("--top", type=int, default=10)

    digest = add_command(group, "digest", "Governance digest", _digest)
    digest.add_argument("as_of")


def _trustee_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Trustee"),
            ("name", "Name"),
            ("role", "Role"),
            ("independent", "Independent"),
            ("appointed_on", "Appointed"),
            ("term_ends_on", "Term ends"),
            ("terms_served", "Terms"),
            ("max_terms", "Max"),
            ("status", "Status"),
        ],
    )


def _trustee_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.appoint_trustee(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        email=args.email,
        appointed_on=args.appointed_on,
        term_ends_on=args.term_ends_on,
        role=args.role,
        independent=not args.not_independent,
        terms_served=args.terms_served,
        max_terms=args.max_terms,
        skills=args.skills,
        notes=args.notes,
    )
    return Result(
        data,
        f"Trustee {data['code']} appointed as {data['role']}," f" term to {data['term_ends_on']}.",
    )


def _trustee_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = governance.list_trustees(ctx.conn, status=args.status, role=args.role)
    return Result(rows, _trustee_table(rows))


def _trustee_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.get_trustee(ctx.conn, args.code, as_of=args.as_of)
    lines = [
        _trustee_table([data]),
        f"Committees {data['committees']}, active interests"
        f" {data['active_interests']}, live risks {data['live_risks']},"
        f" terms remaining {data['terms_remaining']}.",
    ]
    return Result(data, "\n".join(lines))


def _reappoint(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.reappoint_trustee(
        ctx.conn, ctx.require_actor(), args.code, new_term_ends_on=args.new_term_ends_on
    )
    return Result(
        data,
        f"Trustee {data['code']} reappointed to {data['term_ends_on']}"
        f" (term {data['terms_served']} of {data['max_terms']}).",
    )


def _trustee_role(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.set_trustee_role(ctx.conn, ctx.require_actor(), args.code, args.role)
    return Result(data, f"Trustee {data['code']} now serves as {data['role']}.")


def _leave(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.leave_trustee(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, reason=args.reason
    )
    return Result(data, f"Trustee {data['code']} is now {data['status']}.")


def _committee_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "quorum": format_bp(int(row["quorum_bp"]))} for row in rows]
    return table(
        shown,
        [
            ("code", "Committee"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("members", "Members"),
            ("chair_code", "Chair"),
            ("quorum", "Quorum"),
            ("quorum_minimum", "Floor"),
            ("quorum_now", "Quorum now"),
            ("status", "Status"),
        ],
    )


def _committee_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.create_committee(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        quorum_bp=round(args.quorum_percent * 100),
        quorum_minimum=args.quorum_minimum,
        notes=args.notes,
    )
    return Result(data, f"Committee {data['code']} registered ({data['kind']}).")


def _committee_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = governance.list_committees(ctx.conn, status=args.status, kind=args.kind)
    return Result(rows, _committee_table(rows))


def _committee_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.get_committee(ctx.conn, args.code)
    lines = [
        _committee_table([data]),
        table(
            data["membership"],
            [
                ("trustee_code", "Trustee"),
                ("trustee_name", "Name"),
                ("member_role", "Seat"),
                ("joined_on", "Joined"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _member_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.add_committee_member(
        ctx.conn,
        ctx.require_actor(),
        args.committee,
        args.trustee,
        joined_on=args.joined_on,
        member_role=args.member_role,
    )
    return Result(data, f"{args.trustee.upper()} seated on {data['code']} as {args.member_role}.")


def _member_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.remove_committee_member(
        ctx.conn, ctx.require_actor(), args.committee, args.trustee, on=args.on
    )
    return Result(data, f"{args.trustee.upper()} unseated from {data['code']}.")


def _dissolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.dissolve_committee(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(data, f"Committee {data['code']} dissolved.")


def _meeting_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Meeting"),
            ("body", "Body"),
            ("title", "Title"),
            ("scheduled_at", "When"),
            ("status", "Status"),
            ("serving_count", "Serving"),
            ("quorum_required", "Quorum"),
            ("present", "Present"),
            ("apologies", "Apologies"),
            ("quorate", "Quorate"),
        ],
    )


def _meeting_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.schedule_meeting(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        scheduled_at=args.scheduled_at,
        committee_code=args.committee,
        location=args.location,
        notes=args.notes,
    )
    return Result(
        data,
        f"Meeting {data['code']} ({data['body']}) scheduled {data['scheduled_at']},"
        f" quorum {data['quorum_required']} of {data['serving_count']}.",
    )


def _meeting_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = governance.list_meetings(ctx.conn, status=args.status, committee_code=args.committee)
    return Result(rows, _meeting_table(rows))


def _meeting_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.get_meeting(ctx.conn, args.code)
    lines = [
        _meeting_table([data]),
        table(
            data["attendance"],
            [
                ("trustee_code", "Trustee"),
                ("trustee_name", "Name"),
                ("attendance", "Attendance"),
                ("note", "Note"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _attendance(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.record_attendance(
        ctx.conn,
        ctx.require_actor(),
        args.meeting,
        args.trustee,
        args.attendance,
        note=args.note,
    )
    return Result(
        data,
        f"{args.trustee.upper()} marked {args.attendance} at {data['code']}"
        f" ({data['present']} present, quorum {data['quorum_required']}).",
    )


def _hold(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.hold_meeting(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Meeting {data['code']} held: {data['present']} present,"
        f" quorum {data['quorum_required']} of {data['serving_count']},"
        f" quorate {'yes' if data['quorate'] else 'no'}.",
    )


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.cancel_meeting(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Meeting {data['code']} cancelled.")


def _minutes(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.approve_minutes(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(data, f"Minutes of {data['code']} approved on {data['minutes_approved_on']}.")


def _agenda_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "conflicted": ", ".join(row["conflicted_codes"]) or "-"} for row in rows]
    return table(
        shown,
        [
            ("code", "Item"),
            ("meeting_code", "Meeting"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("proposer_code", "Proposer"),
            ("seconder_code", "Seconder"),
            ("status", "Status"),
            ("votes_for", "For"),
            ("votes_against", "Against"),
            ("abstentions", "Abstain"),
            ("eligible_voters", "Eligible"),
            ("conflicted", "Conflicted"),
        ],
    )


def _agenda_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.add_agenda_item(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        meeting_code=args.meeting,
        title=args.title,
        kind=args.kind,
        counterparty=args.counterparty,
        proposer_code=args.proposer,
        seconder_code=args.seconder,
        special_majority=args.special_majority,
    )
    return Result(data, f"Agenda item {data['code']} added to {data['meeting_code']}.")


def _agenda_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = governance.list_agenda_items(ctx.conn, meeting_code=args.meeting, status=args.status)
    return Result(rows, _agenda_table(rows))


def _agenda_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.get_agenda_item(ctx.conn, args.code)
    return Result(data, _agenda_table([data]))


def _decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.decide_agenda_item(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        votes_for=args.votes_for,
        votes_against=args.votes_against,
        abstentions=args.abstentions,
        on=args.on,
        note=args.note,
    )
    return Result(
        data,
        f"Agenda item {data['code']} {data['status']}"
        f" ({data['votes_for']} for, {data['votes_against']} against,"
        f" {data['abstentions']} abstentions of {data['eligible_voters']} eligible).",
    )


def _settle(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.settle_agenda_item(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, note=args.note
    )
    return Result(data, f"Agenda item {data['code']} is now {data['status']}.")


def _interest_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Interest"),
            ("trustee_code", "Trustee"),
            ("organisation", "Organisation"),
            ("nature", "Nature"),
            ("declared_on", "Declared"),
            ("valid_until_on", "Valid until"),
            ("agenda_item_code", "Item"),
            ("status", "Status"),
        ],
    )


def _interest_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.declare_interest(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        trustee_code=args.trustee,
        organisation=args.organisation,
        nature=args.nature,
        declared_on=args.declared_on,
        valid_until_on=args.valid_until,
        agenda_item_code=args.agenda_item,
    )
    return Result(
        data,
        f"Interest {data['code']} declared by {data['trustee_code']}"
        f" in {data['organisation']}.",
    )


def _interest_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = governance.list_interests(ctx.conn, trustee_code=args.trustee, status=args.status)
    return Result(rows, _interest_table(rows))


def _withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.withdraw_interest(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(data, f"Interest {data['code']} withdrawn.")


def _filing_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"penalty_cents": "penalty"})
    return table(
        shown,
        [
            ("code", "Filing"),
            ("kind", "Kind"),
            ("period_ends_on", "Period ends"),
            ("due_on", "Due"),
            ("status", "Status"),
            ("filed_on", "Filed"),
            ("late_days", "Late days"),
            ("penalty", "Penalty"),
            ("reference", "Reference"),
        ],
    )


def _filing_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.create_filing(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        period_ends_on=args.period_ends_on,
        notes=args.notes,
    )
    return Result(data, f"Filing {data['code']} ({data['kind']}) due {data['due_on']}.")


def _filing_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = governance.list_filings(ctx.conn, status=args.status, kind=args.kind, as_of=args.as_of)
    return Result(rows, _filing_table(rows))


def _filing_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.get_filing(ctx.conn, args.code, as_of=args.as_of)
    return Result(data, _filing_table([data]))


def _file(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.file_filing(
        ctx.conn, ctx.require_actor(), args.code, filed_on=args.filed_on, reference=args.reference
    )
    return Result(
        data,
        f"Filing {data['code']} filed {data['filed_on']},"
        f" {data['late_days']} late day(s),"
        f" penalty {format_cents(int(data['penalty_cents']))}.",
    )


def _risk_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Risk"),
            ("title", "Title"),
            ("category", "Category"),
            ("owner_code", "Owner"),
            ("score", "Score"),
            ("band", "Band"),
            ("residual_score", "Residual"),
            ("status", "Status"),
            ("review_due_on", "Review due"),
        ],
    )


def _risk_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.create_risk(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        owner_code=args.owner,
        likelihood=args.likelihood,
        impact=args.impact,
        review_due_on=args.review_due_on,
        category=args.category,
        mitigation=args.mitigation,
        residual_likelihood=args.residual_likelihood,
        residual_impact=args.residual_impact,
        notes=args.notes,
    )
    return Result(
        data,
        f"Risk {data['code']} scored {data['score']} ({data['band']}),"
        f" owned by {data['owner_code']}.",
    )


def _risk_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = governance.list_risks(
        ctx.conn, status=args.status, owner_code=args.owner, as_of=args.as_of
    )
    return Result(rows, _risk_table(rows))


def _risk_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.get_risk(ctx.conn, args.code, as_of=args.as_of)
    lines = [_risk_table([data])]
    if data["mitigation"]:
        lines.append(f"Mitigation: {data['mitigation']}")
    return Result(data, "\n".join(lines))


def _risk_review(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.review_risk(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        next_review_due_on=args.next_review_due_on,
        likelihood=args.likelihood,
        impact=args.impact,
        residual_likelihood=args.residual_likelihood,
        residual_impact=args.residual_impact,
        mitigation=args.mitigation,
    )
    return Result(
        data,
        f"Risk {data['code']} reviewed: score {data['score']} ({data['band']}),"
        f" next review {data['review_due_on']}.",
    )


def _risk_handover(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.hand_over_risk(
        ctx.conn, ctx.require_actor(), args.code, owner_code=args.owner
    )
    return Result(data, f"Risk {data['code']} now owned by {data['owner_code']}.")


def _risk_close(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.close_risk(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, reason=args.reason
    )
    return Result(data, f"Risk {data['code']} is now {data['status']}.")


def _board(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.board_composition(
        ctx.conn, as_of=args.as_of, expiring_within_days=args.expiring_within_days
    )
    lines = [
        f"As of {data['as_of']}: {data['serving']} serving trustee(s)"
        f" {data['by_role'] or 'none'}, independent"
        f" {format_bp(int(data['independent_bp']))},"
        f" quorum {data['quorum_required']},"
        f" officers missing {data['officers_missing'] or 'none'}.",
        table(
            data["terms_expiring"],
            [
                ("code", "Trustee"),
                ("name", "Name"),
                ("role", "Role"),
                ("term_ends_on", "Term ends"),
                ("days_left", "Days left"),
                ("terms_served", "Terms"),
                ("rotation_due", "Rotation due"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _attendance_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.attendance_report(ctx.conn)
    shown = [
        {**row, "attendance": format_bp(int(row["attendance_bp"]))} for row in data["by_trustee"]
    ]
    lines = [
        f"{data['quorate_meetings']} of {data['held_meetings']} held meeting(s)"
        f" quorate ({format_bp(int(data['quorum_bp']))}).",
        table(
            shown,
            [
                ("trustee_code", "Trustee"),
                ("trustee_name", "Name"),
                ("eligible_meetings", "Eligible"),
                ("present", "Present"),
                ("apologies", "Apologies"),
                ("absent", "Absent"),
                ("attendance", "Attendance"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _filings_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.filings_report(
        ctx.conn, as_of=args.as_of, due_within_days=args.due_within_days
    )
    lines = [
        f"As of {data['as_of']}: {data['pending']} pending,"
        f" {data['overdue_count']} overdue, {len(data['due_soon'])} due within"
        f" {data['due_within_days']} days, {data['filed']} filed"
        f" ({data['filed_late']} late), penalties paid"
        f" {format_cents(int(data['penalties_paid_cents']))}, exposure"
        f" {format_cents(int(data['penalty_exposure_cents']))}.",
        _filing_table(data["overdue"] + data["due_soon"]),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["overdue_count"] else 0)


def _risks_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.risks_report(ctx.conn, as_of=args.as_of, top=args.top)
    lines = [
        f"As of {data['as_of']}: {data['live_risks']} live risk(s)"
        f" {data['by_band'] or 'none'},"
        f" {data['review_overdue_count']} review(s) overdue.",
        _risk_table(data["top_risks"]),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["review_overdue_count"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = governance.digest(ctx.conn, as_of=args.as_of)
    board = data["board"]
    filings = data["filings"]
    risks = data["risks"]
    text = (
        f"As of {data['as_of']}: {board['serving']} serving trustee(s),"
        f" quorum {board['quorum_required']},"
        f" {len(board['terms_expiring'])} term(s) expiring,"
        f" {filings['overdue_count']} filing(s) overdue,"
        f" {risks['live_risks']} live risk(s)"
        f" ({risks['review_overdue_count']} review overdue),"
        f" {data['upcoming_meetings']} upcoming meeting(s),"
        f" {data['active_interests']} active interest(s),"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
