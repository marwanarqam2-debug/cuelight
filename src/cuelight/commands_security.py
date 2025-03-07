"""CLI commands for venue security and patron incidents."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import security
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table


def register(subparsers: Any) -> None:
    """Register the ``security`` command group."""
    group = add_group(subparsers, "security", "Door staff, incidents, patron bans")

    staff = add_command(group, "staff-add", "Register licensed security staff", _staff_add)
    staff.add_argument("code")
    staff.add_argument("name")
    staff.add_argument("licence_kind", choices=security.LICENCE_KINDS)
    staff.add_argument("licence_number")
    staff.add_argument("licence_expires_on")
    staff.add_argument("--agency", default="")
    staff.add_argument("--notes", default="")

    staff_list = add_command(group, "staff", "List security staff", _staff_list)
    staff_list.add_argument("--licence-kind", choices=security.LICENCE_KINDS)
    staff_list.add_argument("--status", choices=security.STAFF_STATUSES)
    staff_list.add_argument("--as-of")

    staff_show = add_command(group, "staff-show", "Show one staff record", _staff_show)
    staff_show.add_argument("code")
    staff_show.add_argument("--as-of")

    staff_status = add_command(group, "staff-status", "Suspend/reinstate/mark left", _staff_status)
    staff_status.add_argument("code")
    staff_status.add_argument("status", choices=security.STAFF_STATUSES)
    staff_status.add_argument("--reason", default="")

    renew = add_command(group, "staff-renew", "Renew a licence", _staff_renew)
    renew.add_argument("code")
    renew.add_argument("licence_expires_on")
    renew.add_argument("--licence-number")

    shift = add_command(group, "shift-add", "Plan a door shift", _shift_add)
    shift.add_argument("code")
    shift.add_argument("performance", type=int)
    shift.add_argument("starts_at")
    shift.add_argument("ends_at")
    shift.add_argument("--door-supervisors", type=int, default=0)
    shift.add_argument("--security-guards", type=int, default=0)
    shift.add_argument("--cctv-operators", type=int, default=0)
    shift.add_argument("--event-stewards", type=int, default=0)
    shift.add_argument("--notes", default="")

    shifts = add_command(group, "shifts", "List door shifts", _shift_list)
    shifts.add_argument("--status", choices=security.SHIFT_STATUSES)
    shifts.add_argument("--performance", type=int)
    shifts.add_argument("--venue")

    shift_show = add_command(group, "shift-show", "Show one door shift", _shift_show)
    shift_show.add_argument("code")

    assign = add_command(group, "shift-assign", "Roster staff onto a shift", _shift_assign)
    assign.add_argument("shift")
    assign.add_argument("staff")
    assign.add_argument("--role", choices=security.LICENCE_KINDS)

    unassign = add_command(group, "shift-unassign", "Withdraw staff from a shift", _shift_unassign)
    unassign.add_argument("shift")
    unassign.add_argument("staff")

    confirm = add_command(group, "shift-confirm", "Confirm a full shift", _shift_confirm)
    confirm.add_argument("code")

    complete = add_command(group, "shift-complete", "Complete a finished shift", _shift_complete)
    complete.add_argument("code")
    complete.add_argument("at")

    cancel = add_command(group, "shift-cancel", "Cancel a shift", _shift_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    attendance = add_command(group, "shift-attendance", "Mark attended/no-show", _shift_attendance)
    attendance.add_argument("shift")
    attendance.add_argument("staff")
    attendance.add_argument("outcome", choices=("attended", "no_show"))

    incident = add_command(group, "incident-add", "Record a patron incident", _incident_add)
    incident.add_argument("code")
    incident.add_argument("venue")
    incident.add_argument("occurred_at")
    incident.add_argument("kind", choices=security.INCIDENT_KINDS)
    incident.add_argument("outcome", choices=security.OUTCOMES)
    incident.add_argument("description")
    incident.add_argument("--severity", default="low", choices=security.SEVERITIES)
    incident.add_argument("--patron", default="")
    incident.add_argument("--outcome-reason", default="")
    incident.add_argument("--performance", type=int)
    incident.add_argument("--reported-by")

    incidents = add_command(group, "incidents", "List incidents", _incident_list)
    incidents.add_argument("--venue")
    incidents.add_argument("--kind", choices=security.INCIDENT_KINDS)
    incidents.add_argument("--severity", choices=security.SEVERITIES)
    incidents.add_argument("--status", choices=security.INCIDENT_STATUSES)
    incidents.add_argument("--performance", type=int)

    incident_show = add_command(group, "incident-show", "Show one incident", _incident_show)
    incident_show.add_argument("code")

    incident_close = add_command(
        group, "incident-close", "Close a settled incident", _incident_close
    )
    incident_close.add_argument("code")
    incident_close.add_argument("on")

    ban = add_command(group, "ban-add", "Bar a patron from a venue", _ban_add)
    ban.add_argument("code")
    ban.add_argument("venue")
    ban.add_argument("patron_name")
    ban.add_argument("starts_on")
    ban.add_argument("reason")
    ban.add_argument("--expires-on")
    ban.add_argument("--review-on")
    ban.add_argument("--incident")

    bans = add_command(group, "bans", "List patron bans", _ban_list)
    bans.add_argument("--venue")
    bans.add_argument("--status", choices=security.BAN_STATUSES)
    bans.add_argument("--patron")
    bans.add_argument("--as-of")

    ban_show = add_command(group, "ban-show", "Show one ban", _ban_show)
    ban_show.add_argument("code")
    ban_show.add_argument("--as-of")

    ban_lift = add_command(group, "ban-lift", "Lift a ban", _ban_lift)
    ban_lift.add_argument("code")
    ban_lift.add_argument("on")
    ban_lift.add_argument("reason")

    check = add_command(group, "ban-check", "Is a patron barred?", _ban_check)
    check.add_argument("venue")
    check.add_argument("patron_name")
    check.add_argument("on")

    appeal = add_command(group, "appeal-add", "Appeal a ban", _appeal_add)
    appeal.add_argument("code")
    appeal.add_argument("ban")
    appeal.add_argument("appealed_on")
    appeal.add_argument("grounds")

    appeals = add_command(group, "appeals", "List ban appeals", _appeal_list)
    appeals.add_argument("--status", choices=security.APPEAL_STATUSES)
    appeals.add_argument("--ban")

    decide = add_command(group, "appeal-decide", "Decide a ban appeal", _appeal_decide)
    decide.add_argument("code")
    decide.add_argument("outcome", choices=security.APPEAL_DECISIONS)
    decide.add_argument("on")
    decide.add_argument("reason")
    decide.add_argument("--new-expires-on")

    followup = add_command(group, "followup-add", "Add an incident follow-up", _followup_add)
    followup.add_argument("code")
    followup.add_argument("incident")
    followup.add_argument("due_on")
    followup.add_argument("owner_name")
    followup.add_argument("action")

    followups = add_command(group, "followups", "List follow-ups", _followup_list)
    followups.add_argument("--status", choices=security.FOLLOWUP_STATUSES)
    followups.add_argument("--incident")
    followups.add_argument("--as-of")

    followup_done = add_command(group, "followup-done", "Mark a follow-up done", _followup_done)
    followup_done.add_argument("code")
    followup_done.add_argument("on")
    followup_done.add_argument("note")

    followup_cancel = add_command(group, "followup-cancel", "Cancel a follow-up", _followup_cancel)
    followup_cancel.add_argument("code")
    followup_cancel.add_argument("on")
    followup_cancel.add_argument("note")

    report = add_command(
        group, "incidents-report", "Incidents by kind/severity/venue", _incidents_report
    )
    report.add_argument("from_on")
    report.add_argument("to_on")
    report.add_argument("--venue")

    expiring = add_command(group, "expiring-bans", "Bans expiring soon", _expiring_bans)
    expiring.add_argument("as_of")
    expiring.add_argument("--within-days", type=int, default=30)

    unfilled = add_command(group, "unfilled", "Unfilled door shifts", _unfilled)
    unfilled.add_argument("from_on")
    unfilled.add_argument("--venue")

    overdue = add_command(group, "overdue", "Overdue follow-ups", _overdue)
    overdue.add_argument("as_of")

    digest = add_command(group, "digest", "Security digest", _digest)
    digest.add_argument("as_of")


def _staff_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Staff"),
            ("name", "Name"),
            ("licence_kind", "Licence"),
            ("licence_number", "Number"),
            ("licence_expires_on", "Expires"),
            ("agency", "Agency"),
            ("status", "Status"),
        ],
    )


def _staff_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.add_staff(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        licence_kind=args.licence_kind,
        licence_number=args.licence_number,
        licence_expires_on=args.licence_expires_on,
        agency=args.agency,
        notes=args.notes,
    )
    return Result(
        data,
        f"Security staff {data['code']} ({data['name']}, {data['licence_kind']})"
        f" licensed to {data['licence_expires_on']}.",
    )


def _staff_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = security.list_staff(
        ctx.conn,
        licence_kind=args.licence_kind,
        status=args.status,
        as_of=args.as_of,
    )
    return Result(rows, _staff_table(rows))


def _staff_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.get_staff(ctx.conn, args.code, as_of=args.as_of)
    lines = [
        _staff_table([data]),
        f"Covers posts: {', '.join(data['covers'])}.",
    ]
    if args.as_of:
        state = "live" if data["licence_live"] else "EXPIRED"
        lines.append(
            f"Licence {state} as of {args.as_of}" f" ({data['licence_days_left']} day(s) left)."
        )
    return Result(data, "\n".join(lines))


def _staff_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.set_staff_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Security staff {data['code']} is now {data['status']}.")


def _staff_renew(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.renew_licence(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        licence_expires_on=args.licence_expires_on,
        licence_number=args.licence_number,
    )
    return Result(data, f"{data['code']}'s licence now runs to {data['licence_expires_on']}.")


def _shift_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["staffing_text"] = ", ".join(
            f"{kind} {bucket['assigned']}/{bucket['required']}"
            for kind, bucket in row["staffing"].items()
        )
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Shift"),
            ("venue_code", "Venue"),
            ("production_code", "Production"),
            ("performance_starts_at", "Curtain"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("staffing_text", "Staffing"),
            ("shortfall", "Short"),
            ("status", "Status"),
        ],
    )


def _shift_add(ctx: Context, args: argparse.Namespace) -> Result:
    requirements = {}
    for kind, count in (
        ("door_supervisor", args.door_supervisors),
        ("security_guard", args.security_guards),
        ("cctv_operator", args.cctv_operators),
        ("event_steward", args.event_stewards),
    ):
        if count:
            requirements[kind] = count
    data = security.create_shift(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        performance_id=args.performance,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        requirements=requirements,
        notes=args.notes,
    )
    return Result(
        data,
        f"Door shift {data['code']} for {data['production_code']}"
        f" at {data['venue_code']}: {data['shortfall']} post(s) to fill.",
    )


def _shift_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = security.list_shifts(
        ctx.conn,
        status=args.status,
        performance_id=args.performance,
        venue_code=args.venue,
    )
    return Result(rows, _shift_table(rows))


def _shift_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.get_shift(ctx.conn, args.code)
    lines = [_shift_table([data])]
    if data["assignments"]:
        lines.append(
            table(
                data["assignments"],
                [
                    ("staff_code", "Staff"),
                    ("name", "Name"),
                    ("role_kind", "Post"),
                    ("licence_kind", "Licence"),
                    ("licence_expires_on", "Expires"),
                    ("status", "Status"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _shift_assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.assign_staff(
        ctx.conn, ctx.require_actor(), args.shift, args.staff, role_kind=args.role
    )
    return Result(
        data,
        f"{args.staff.upper()} rostered on shift {data['code']};"
        f" {data['shortfall']} post(s) still short.",
    )


def _shift_unassign(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.unassign_staff(ctx.conn, ctx.require_actor(), args.shift, args.staff)
    return Result(
        data,
        f"{args.staff.upper()} withdrawn from shift {data['code']}"
        f" ({data['status']}); {data['shortfall']} post(s) short.",
    )


def _shift_confirm(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.set_shift_status(ctx.conn, ctx.require_actor(), args.code, "confirmed")
    return Result(data, f"Door shift {data['code']} confirmed fully staffed.")


def _shift_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.set_shift_status(
        ctx.conn, ctx.require_actor(), args.code, "completed", at=args.at
    )
    return Result(data, f"Door shift {data['code']} completed.")


def _shift_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.set_shift_status(
        ctx.conn, ctx.require_actor(), args.code, "cancelled", reason=args.reason
    )
    return Result(data, f"Door shift {data['code']} cancelled.")


def _shift_attendance(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.mark_attendance(
        ctx.conn,
        ctx.require_actor(),
        args.shift,
        args.staff,
        attended=args.outcome == "attended",
    )
    return Result(data, f"{args.staff.upper()} marked {args.outcome} on shift {data['code']}.")


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Incident"),
            ("venue_code", "Venue"),
            ("occurred_at", "When"),
            ("kind", "Kind"),
            ("severity", "Severity"),
            ("patron_name", "Patron"),
            ("outcome", "Outcome"),
            ("open_followups", "Follow-ups"),
            ("status", "Status"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        occurred_at=args.occurred_at,
        kind=args.kind,
        outcome=args.outcome,
        description=args.description,
        severity=args.severity,
        patron_name=args.patron,
        outcome_reason=args.outcome_reason,
        performance_id=args.performance,
        reported_by_code=args.reported_by,
    )
    return Result(
        data,
        f"Incident {data['code']} ({data['kind']}, {data['severity']})"
        f" at {data['venue_code']}: {data['outcome']}.",
    )


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = security.list_incidents(
        ctx.conn,
        venue_code=args.venue,
        kind=args.kind,
        severity=args.severity,
        status=args.status,
        performance_id=args.performance,
    )
    return Result(rows, _incident_table(rows))


def _incident_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.get_incident(ctx.conn, args.code)
    lines = [_incident_table([data]), f"Description: {data['description']}"]
    if data["followups"]:
        lines.append(
            table(
                data["followups"],
                [
                    ("code", "Follow-up"),
                    ("action", "Action"),
                    ("owner_name", "Owner"),
                    ("due_on", "Due"),
                    ("status", "Status"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _incident_close(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.close_incident(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(data, f"Incident {data['code']} closed.")


def _ban_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["until"] = row["expires_on"] or f"indefinite, review {row['review_on']}"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Ban"),
            ("venue_code", "Venue"),
            ("patron_name", "Patron"),
            ("starts_on", "From"),
            ("until", "Until"),
            ("banned_by", "Banned by"),
            ("incident_code", "Incident"),
            ("status", "Status"),
        ],
    )


def _ban_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.create_ban(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        patron_name=args.patron_name,
        reason=args.reason,
        starts_on=args.starts_on,
        expires_on=args.expires_on,
        review_on=args.review_on,
        incident_code=args.incident,
    )
    until = data["expires_on"] or f"indefinite (review {data['review_on']})"
    return Result(
        data,
        f"Ban {data['code']}: {data['patron_name']} barred from"
        f" {data['venue_code']} from {data['starts_on']} until {until}.",
    )


def _ban_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = security.list_bans(
        ctx.conn,
        venue_code=args.venue,
        status=args.status,
        patron_name=args.patron,
        as_of=args.as_of,
    )
    return Result(rows, _ban_table(rows))


def _ban_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.get_ban(ctx.conn, args.code, as_of=args.as_of)
    lines = [_ban_table([data]), f"Reason: {data['reason']}"]
    if data["appeals"]:
        lines.append(
            table(
                data["appeals"],
                [
                    ("code", "Appeal"),
                    ("appealed_on", "Appealed"),
                    ("status", "Status"),
                    ("decided_by", "Decided by"),
                    ("new_expires_on", "New expiry"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _ban_lift(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.lift_ban(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(data, f"Ban {data['code']} lifted.")


def _ban_check(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.check_ban(
        ctx.conn, venue_code=args.venue, patron_name=args.patron_name, on=args.on
    )
    if data["banned"]:
        details = "; ".join(
            f"{ban['code']}: {ban['reason']} (until"
            f" {ban['expires_on'] or 'indefinite, review ' + str(ban['review_on'])})"
            for ban in data["bans"]
        )
        text = (
            f"{data['patron_name']} IS BANNED from {data['venue_code']}"
            f" on {data['on']}: {details}."
        )
        return Result(data, text, exit_code=1)
    return Result(
        data,
        f"{data['patron_name']} is not banned from {data['venue_code']}" f" on {data['on']}.",
    )


def _appeal_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Appeal"),
            ("ban_code", "Ban"),
            ("patron_name", "Patron"),
            ("venue_code", "Venue"),
            ("appealed_on", "Appealed"),
            ("status", "Status"),
            ("decided_by", "Decided by"),
        ],
    )


def _appeal_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.add_appeal(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        ban_code=args.ban,
        appealed_on=args.appealed_on,
        grounds=args.grounds,
    )
    return Result(data, f"Appeal {data['code']} lodged against ban {data['ban_code']}.")


def _appeal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = security.list_appeals(ctx.conn, status=args.status, ban_code=args.ban)
    return Result(rows, _appeal_table(rows))


def _appeal_decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.decide_appeal(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.outcome,
        on=args.on,
        reason=args.reason,
        new_expires_on=args.new_expires_on,
    )
    return Result(data, f"Appeal {data['code']} decided: ban {data['ban_code']} {data['status']}.")


def _followup_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Follow-up"),
            ("incident_code", "Incident"),
            ("action", "Action"),
            ("owner_name", "Owner"),
            ("due_on", "Due"),
            ("status", "Status"),
        ],
    )


def _followup_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.add_followup(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        incident_code=args.incident,
        action=args.action,
        owner_name=args.owner_name,
        due_on=args.due_on,
    )
    return Result(
        data,
        f"Follow-up {data['code']} on incident {data['incident_code']},"
        f" due {data['due_on']} ({data['owner_name']}).",
    )


def _followup_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = security.list_followups(
        ctx.conn, status=args.status, incident_code=args.incident, as_of=args.as_of
    )
    return Result(rows, _followup_table(rows))


def _followup_done(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.settle_followup(
        ctx.conn, ctx.require_actor(), args.code, "done", on=args.on, note=args.note
    )
    return Result(data, f"Follow-up {data['code']} done.")


def _followup_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.settle_followup(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        "cancelled",
        on=args.on,
        note=args.note,
    )
    return Result(data, f"Follow-up {data['code']} cancelled.")


def _incidents_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.incident_report(
        ctx.conn, from_on=args.from_on, to_on=args.to_on, venue_code=args.venue
    )
    text = (
        f"Incidents {data['from_on']} to {data['to_on']}:"
        f" {data['incidents']} total, by kind {data['by_kind'] or 'none'},"
        f" by severity {data['by_severity'] or 'none'},"
        f" by venue {data['by_venue'] or 'none'},"
        f" {data['serious']} serious, {data['ejections']} ejection(s),"
        f" {data['police_called']} police call(s), {data['open']} still open."
    )
    return Result(data, text)


def _expiring_bans(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.expiring_bans_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    lines = [
        f"As of {data['as_of']}: {data['in_force']} ban(s) in force,"
        f" {data['expiring_count']} expiring within {data['within_days']} day(s),"
        f" {data['reviews_due_count']} review(s) due.",
        _ban_table(data["expiring"]),
    ]
    if data["reviews_due"]:
        lines.append(_ban_table(data["reviews_due"]))
    return Result(data, "\n".join(lines))


def _unfilled(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.unfilled_shifts_report(ctx.conn, from_on=args.from_on, venue_code=args.venue)
    lines = [
        f"From {data['from_on']}: {data['unfilled_count']} of"
        f" {data['upcoming_shifts']} upcoming shift(s) unfilled,"
        f" shortfall {data['shortfall_by_kind'] or 'none'}.",
        _shift_table(data["unfilled"]),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["unfilled_count"] else 0)


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.overdue_followups_report(ctx.conn, as_of=args.as_of)
    lines = [
        f"As of {data['as_of']}: {data['overdue_count']} overdue follow-up(s)"
        f" by owner {data['by_owner'] or 'none'}.",
        _followup_table(data["overdue"]),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["overdue_count"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = security.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['active_staff']} active staff"
        f" ({data['expired_licence_count']} expired licence(s)),"
        f" {data['unfilled_shifts']} unfilled shift(s)"
        f" short {data['total_shortfall']} post(s),"
        f" {data['bans_in_force']} ban(s) in force"
        f" ({data['bans_expiring_soon']} expiring soon),"
        f" {data['open_incidents']} open incident(s),"
        f" {data['pending_appeals']} pending appeal(s),"
        f" {data['overdue_followups']} overdue follow-up(s),"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
