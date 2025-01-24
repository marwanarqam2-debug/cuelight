"""CLI commands for artist and company residencies."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import residency
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_bp, format_cents, parse_cents


def _optional_cents(value: str | None, field: str) -> int | None:
    return None if value is None else parse_cents(value, field)


def register(subparsers: Any) -> None:
    """Register the ``residency`` command group."""
    group = add_group(subparsers, "residency", "Artist and company residencies")

    programme = add_command(group, "programme-add", "Register a programme", _programme_add)
    programme.add_argument("code")
    programme.add_argument("name")
    programme.add_argument("venue")
    programme.add_argument("capacity", type=int)
    programme.add_argument("starts_on")
    programme.add_argument("ends_on")
    programme.add_argument("application_deadline_on")
    programme.add_argument("--stipend", default="0")
    programme.add_argument("--materials", default="0")
    programme.add_argument("--notes", default="")

    programmes = add_command(group, "programmes", "List programmes", _programme_list)
    programmes.add_argument("--status", choices=residency.PROGRAMME_STATUSES)
    programmes.add_argument("--venue")

    programme_show = add_command(group, "programme-show", "Show one programme", _programme_show)
    programme_show.add_argument("code")

    programme_status = add_command(
        group, "programme-status", "Move a programme on", _programme_status
    )
    programme_status.add_argument("code")
    programme_status.add_argument("status", choices=residency.PROGRAMME_STATUSES)
    programme_status.add_argument("on")
    programme_status.add_argument("--reason", default="")

    space = add_command(group, "space-add", "Register a residency space", _space_add)
    space.add_argument("code")
    space.add_argument("venue")
    space.add_argument("name")
    space.add_argument("--kind", default="studio", choices=residency.SPACE_KINDS)
    space.add_argument("--capacity-people", type=int, default=1)
    space.add_argument("--notes", default="")

    spaces = add_command(group, "spaces", "List residency spaces", _space_list)
    spaces.add_argument("--venue")
    spaces.add_argument("--status", choices=residency.SPACE_STATUSES)

    space_show = add_command(group, "space-show", "Show one space", _space_show)
    space_show.add_argument("code")

    space_status = add_command(group, "space-status", "Change space status", _space_status)
    space_status.add_argument("code")
    space_status.add_argument("status", choices=residency.SPACE_STATUSES)
    space_status.add_argument("--reason", default="")

    apply_cmd = add_command(group, "apply", "Enter a residency application", _apply)
    apply_cmd.add_argument("code")
    apply_cmd.add_argument("programme")
    apply_cmd.add_argument("artist_name")
    apply_cmd.add_argument("contact_email")
    apply_cmd.add_argument("project_title")
    apply_cmd.add_argument("applied_on")
    apply_cmd.add_argument("starts_on")
    apply_cmd.add_argument("ends_on")
    apply_cmd.add_argument("--artist-kind", default="individual", choices=residency.ARTIST_KINDS)
    apply_cmd.add_argument("--stipend")
    apply_cmd.add_argument("--materials")
    apply_cmd.add_argument("--notes", default="")

    residencies = add_command(group, "residencies", "List residencies", _residency_list)
    residencies.add_argument("--programme")
    residencies.add_argument("--state", choices=residency.RESIDENCY_STATES)
    residencies.add_argument("--space")
    residencies.add_argument("--mentor")

    show = add_command(group, "show", "Show one residency", _residency_show)
    show.add_argument("code")

    transition = add_command(group, "transition", "Move a residency on", _transition)
    transition.add_argument("code")
    transition.add_argument("state", choices=residency.RESIDENCY_STATES)
    transition.add_argument("on")
    transition.add_argument("--reason", default="")

    allocate = add_command(group, "allocate", "Allocate a space", _allocate)
    allocate.add_argument("code")
    allocate.add_argument("space")

    mentor = add_command(group, "mentor", "Assign/clear a mentor", _mentor)
    mentor.add_argument("code")
    mentor.add_argument("--person")
    mentor.add_argument("--clear", action="store_true")

    budget = add_command(group, "budget", "Renegotiate budgets", _budget)
    budget.add_argument("code")
    budget.add_argument("--stipend")
    budget.add_argument("--materials")

    spend = add_command(group, "spend", "Ledger budget spend", _spend)
    spend.add_argument("code")
    spend.add_argument("category", choices=residency.SPEND_CATEGORIES)
    spend.add_argument("amount")
    spend.add_argument("description")
    spend.add_argument("reference")
    spend.add_argument("spent_on")

    spend_list = add_command(group, "spend-list", "Residency spend ledger", _spend_list)
    spend_list.add_argument("code")

    event = add_command(group, "event-add", "Schedule an outcome event", _event_add)
    event.add_argument("code")
    event.add_argument("residency")
    event.add_argument("title")
    event.add_argument("scheduled_at")
    event.add_argument("--kind", default="sharing", choices=residency.EVENT_KINDS)
    event.add_argument("--space")
    event.add_argument("--duration-minutes", type=int, default=90)
    event.add_argument("--audience-capacity", type=int, default=0)

    events = add_command(group, "events", "List outcome events", _event_list)
    events.add_argument("--residency")
    events.add_argument("--status", choices=residency.EVENT_STATUSES)

    event_show = add_command(group, "event-show", "Show one outcome event", _event_show)
    event_show.add_argument("code")

    event_complete = add_command(group, "event-complete", "Complete an event", _event_complete)
    event_complete.add_argument("code")
    event_complete.add_argument("audience_count", type=int)
    event_complete.add_argument("outcome")

    event_cancel = add_command(group, "event-cancel", "Cancel an event", _event_cancel)
    event_cancel.add_argument("code")
    event_cancel.add_argument("reason")

    pipeline = add_command(group, "pipeline", "Selection pipeline", _pipeline)
    pipeline.add_argument("programme")

    occupancy = add_command(group, "occupancy", "Space occupancy", _occupancy)
    occupancy.add_argument("programme")

    budget_report = add_command(group, "budget-report", "Committed vs spent", _budget_report)
    budget_report.add_argument("--programme")

    arrivals = add_command(group, "arrivals", "Upcoming arrivals", _arrivals)
    arrivals.add_argument("as_of")
    arrivals.add_argument("--within-days", type=int, default=30)

    digest = add_command(group, "digest", "Residency digest", _digest)
    digest.add_argument("as_of")


def _programme_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows,
        {
            "default_stipend_cents": "stipend",
            "default_materials_cents": "materials",
        },
    )
    return table(
        shown,
        [
            ("code", "Programme"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("capacity", "Capacity"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("application_deadline_on", "Deadline"),
            ("status", "Status"),
            ("applications", "Applications"),
            ("placed", "Placed"),
            ("stipend", "Stipend"),
            ("materials", "Materials"),
        ],
    )


def _programme_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.create_programme(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        venue_code=args.venue,
        capacity=args.capacity,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        application_deadline_on=args.application_deadline_on,
        default_stipend_cents=parse_cents(args.stipend, "stipend"),
        default_materials_cents=parse_cents(args.materials, "materials"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Programme {data['code']} at {data['venue_code']}, capacity"
        f" {data['capacity']}, {data['starts_on']} to {data['ends_on']}.",
    )


def _programme_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = residency.list_programmes(ctx.conn, status=args.status, venue_code=args.venue)
    return Result(rows, _programme_table(rows))


def _programme_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.get_programme(ctx.conn, args.code)
    lines = [
        _programme_table([data]),
        f"Residencies by state: {data['residencies_by_state'] or 'none'}"
        f" over {data['programme_days']} programme days.",
    ]
    return Result(data, "\n".join(lines))


def _programme_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.transition_programme(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, reason=args.reason
    )
    return Result(data, f"Programme {data['code']} is now {data['status']}.")


def _space_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Space"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("capacity_people", "People"),
            ("status", "Status"),
            ("live_residencies", "Live"),
        ],
    )


def _space_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.create_space(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        name=args.name,
        kind=args.kind,
        capacity_people=args.capacity_people,
        notes=args.notes,
    )
    return Result(data, f"Space {data['code']} registered at {data['venue_code']}.")


def _space_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = residency.list_spaces(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(rows, _space_table(rows))


def _space_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.get_space(ctx.conn, args.code)
    return Result(data, _space_table([data]))


def _space_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.set_space_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Space {data['code']} is now {data['status']}.")


def _residency_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"budget_cents": "budget", "spent_cents": "spent"})
    return table(
        shown,
        [
            ("code", "Residency"),
            ("artist_name", "Artist"),
            ("project_title", "Project"),
            ("programme_code", "Programme"),
            ("state", "State"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("space_code", "Space"),
            ("mentor_code", "Mentor"),
            ("budget", "Budget"),
            ("spent", "Spent"),
        ],
    )


def _apply(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.apply_residency(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        programme_code=args.programme,
        artist_name=args.artist_name,
        contact_email=args.contact_email,
        project_title=args.project_title,
        applied_on=args.applied_on,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        artist_kind=args.artist_kind,
        stipend_cents=_optional_cents(args.stipend, "stipend"),
        materials_cents=_optional_cents(args.materials, "materials"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Application {data['code']} entered for {data['programme_code']}:"
        f" {data['artist_name']}, {data['starts_on']} to {data['ends_on']},"
        f" budget {format_cents(int(data['budget_cents']))}.",
    )


def _residency_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = residency.list_residencies(
        ctx.conn,
        programme_code=args.programme,
        state=args.state,
        space_code=args.space,
        mentor_code=args.mentor,
    )
    return Result(rows, _residency_table(rows))


def _residency_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.get_residency(ctx.conn, args.code)
    lines = [
        _residency_table([data]),
        f"Stipend {format_cents(int(data['stipend_spent_cents']))} of"
        f" {format_cents(int(data['stipend_cents']))} spent; materials"
        f" {format_cents(int(data['materials_spent_cents']))} of"
        f" {format_cents(int(data['materials_cents']))};"
        f" events {data['completed_events']}/{data['events']} completed"
        f" over a {data['stay_days']}-day stay.",
    ]
    return Result(data, "\n".join(lines))


def _transition(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.transition_residency(
        ctx.conn, ctx.require_actor(), args.code, args.state, on=args.on, reason=args.reason
    )
    return Result(data, f"Residency {data['code']} is now {data['state']}.")


def _allocate(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.allocate_space(ctx.conn, ctx.require_actor(), args.code, space_code=args.space)
    return Result(data, f"Residency {data['code']} allocated to {data['space_code']}.")


def _mentor(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.assign_mentor(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        mentor_code=None if args.clear else args.person,
    )
    if data["mentor_code"]:
        text = f"Residency {data['code']} mentor is {data['mentor_code']}."
    else:
        text = f"Residency {data['code']} mentor cleared."
    return Result(data, text)


def _budget(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.update_budget(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        stipend_cents=_optional_cents(args.stipend, "stipend"),
        materials_cents=_optional_cents(args.materials, "materials"),
    )
    return Result(
        data,
        f"Residency {data['code']} budget is now" f" {format_cents(int(data['budget_cents']))}.",
    )


def _spend(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.record_spend(
        ctx.conn,
        ctx.require_actor(),
        residency_code=args.code,
        category=args.category,
        amount_cents=parse_cents(args.amount, "amount"),
        description=args.description,
        reference=args.reference,
        spent_on=args.spent_on,
    )
    return Result(
        data,
        f"Spent {format_cents(parse_cents(args.amount, 'amount'))} of"
        f" {args.category} on {data['code']};"
        f" {format_cents(int(data['spent_cents']))} of"
        f" {format_cents(int(data['budget_cents']))} spent in total.",
    )


def _spend_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = residency.list_spend(ctx.conn, args.code)
    shown = money_rows(rows, {"amount_cents": "amount"})
    text = table(
        shown,
        [
            ("spent_on", "Spent"),
            ("category", "Category"),
            ("amount", "Amount"),
            ("description", "Description"),
            ("reference", "Reference"),
            ("recorded_by", "Recorded by"),
        ],
    )
    return Result(rows, text)


def _event_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Event"),
            ("residency_code", "Residency"),
            ("artist_name", "Artist"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("space_code", "Space"),
            ("scheduled_at", "When"),
            ("status", "Status"),
            ("audience_count", "Audience"),
        ],
    )


def _event_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.add_event(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        residency_code=args.residency,
        title=args.title,
        scheduled_at=args.scheduled_at,
        kind=args.kind,
        space_code=args.space,
        duration_minutes=args.duration_minutes,
        audience_capacity=args.audience_capacity,
    )
    return Result(
        data, f"Event {data['code']} scheduled {data['scheduled_at']} for {data['residency_code']}."
    )


def _event_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = residency.list_events(ctx.conn, residency_code=args.residency, status=args.status)
    return Result(rows, _event_table(rows))


def _event_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.get_event(ctx.conn, args.code)
    lines = [_event_table([data])]
    if data["outcome"]:
        lines.append(f"Outcome: {data['outcome']}")
    return Result(data, "\n".join(lines))


def _event_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.complete_event(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        audience_count=args.audience_count,
        outcome=args.outcome,
    )
    return Result(data, f"Event {data['code']} completed before {data['audience_count']} people.")


def _event_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.cancel_event(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Event {data['code']} cancelled.")


def _pipeline(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.pipeline(ctx.conn, args.programme)
    rows = [
        {"state": state, "residencies": count} for state, count in sorted(data["by_state"].items())
    ]
    lines = [
        table(rows, [("state", "State"), ("residencies", "Residencies")]),
        f"{data['placed']} placed of {data['applications']} application(s);"
        f" acceptance rate {format_bp(int(data['acceptance_rate_bp']))};"
        f" capacity {data['capacity']}.",
    ]
    return Result(data, "\n".join(lines))


def _occupancy(ctx: Context, args: argparse.Namespace) -> Result:
    rows = residency.occupancy(ctx.conn, args.programme)
    shown = [{**row, "occupancy": format_bp(int(row["occupancy_bp"]))} for row in rows]
    text = table(
        shown,
        [
            ("space_code", "Space"),
            ("space_name", "Name"),
            ("kind", "Kind"),
            ("residencies", "Residencies"),
            ("booked_days", "Booked days"),
            ("window_days", "Window days"),
            ("occupancy", "Occupancy"),
        ],
    )
    return Result(rows, text)


def _budget_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.budget_report(ctx.conn, programme_code=args.programme)
    shown = money_rows(
        data["by_residency"],
        {
            "budget_cents": "budget",
            "spent_cents": "spent",
            "remaining_cents": "remaining",
        },
    )
    lines = [
        f"Committed {format_cents(int(data['committed_cents']))}"
        f" (stipend {format_cents(int(data['stipend_committed_cents']))},"
        f" materials {format_cents(int(data['materials_committed_cents']))});"
        f" spent {format_cents(int(data['spent_cents']))};"
        f" remaining {format_cents(int(data['remaining_cents']))};"
        f" offered {format_cents(int(data['offered_cents']))}.",
        table(
            shown,
            [
                ("residency_code", "Residency"),
                ("artist_name", "Artist"),
                ("state", "State"),
                ("budget", "Budget"),
                ("spent", "Spent"),
                ("remaining", "Remaining"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _arrivals(ctx: Context, args: argparse.Namespace) -> Result:
    rows = residency.upcoming_arrivals(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    text = table(
        rows,
        [
            ("code", "Residency"),
            ("artist_name", "Artist"),
            ("programme_code", "Programme"),
            ("starts_on", "Arrives"),
            ("days_until_arrival", "In days"),
            ("space_code", "Space"),
            ("mentor_code", "Mentor"),
        ],
    )
    return Result(rows, text)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = residency.digest(ctx.conn, as_of=args.as_of)
    budget = data["budget"]
    text = (
        f"As of {data['as_of']}: programmes {data['programmes_by_status'] or 'none'},"
        f" committed {format_cents(int(budget['committed_cents']))},"
        f" spent {format_cents(int(budget['spent_cents']))},"
        f" {len(data['arrivals_next_30_days'])} arrival(s) in 30 days,"
        f" {data['overdue_count']} overdue completion(s),"
        f" {data['events_next_30_days']} event(s) in 30 days."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)
