"""CLI commands for call sheets and working rules."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import callsheet
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``callsheet`` command group."""
    group = add_group(subparsers, "callsheet", "Call sheets and working rules")

    rule = add_command(group, "rule-add", "Create a working-rules profile", _rule_add)
    rule.add_argument("code")
    rule.add_argument("name")
    rule.add_argument(
        "--turnaround-minutes", type=int, default=callsheet.DEFAULT_TURNAROUND_MINUTES
    )
    rule.add_argument(
        "--meal-after-minutes", type=int, default=callsheet.DEFAULT_MEAL_AFTER_MINUTES
    )
    rule.add_argument(
        "--meal-break-minutes", type=int, default=callsheet.DEFAULT_MEAL_BREAK_MINUTES
    )
    rule.add_argument("--meal-penalty", default="25.00")
    rule.add_argument("--daily-minutes", type=int, default=callsheet.DEFAULT_DAILY_MINUTES)
    rule.add_argument("--weekly-minutes", type=int, default=callsheet.DEFAULT_WEEKLY_MINUTES)
    rule.add_argument("--overtime-bp", type=int, default=callsheet.DEFAULT_OVERTIME_BP)
    rule.add_argument("--notes", default="")

    rules = add_command(group, "rules", "List working-rules profiles", _rule_list)
    rules.add_argument("--status", choices=callsheet.RULE_STATUSES)

    rule_show = add_command(group, "rule-show", "Show one rule profile", _rule_show)
    rule_show.add_argument("code")

    rule_amend = add_command(group, "rule-amend", "Change rule numbers", _rule_amend)
    rule_amend.add_argument("code")
    rule_amend.add_argument("--turnaround-minutes", type=int)
    rule_amend.add_argument("--meal-after-minutes", type=int)
    rule_amend.add_argument("--meal-break-minutes", type=int)
    rule_amend.add_argument("--meal-penalty")
    rule_amend.add_argument("--daily-minutes", type=int)
    rule_amend.add_argument("--weekly-minutes", type=int)
    rule_amend.add_argument("--overtime-bp", type=int)

    rule_retire = add_command(group, "rule-retire", "Retire a rule profile", _rule_retire)
    rule_retire.add_argument("code")

    term = add_command(group, "term-add", "Bind a person to rules and a rate", _term_add)
    term.add_argument("code")
    term.add_argument("person")
    term.add_argument("rule")
    term.add_argument("hourly_rate")
    term.add_argument("starts_on")
    term.add_argument("ends_on")
    term.add_argument("--production")
    term.add_argument("--notes", default="")

    terms = add_command(group, "terms", "List call terms", _term_list)
    terms.add_argument("--person")
    terms.add_argument("--production")
    terms.add_argument("--status", choices=callsheet.TERM_STATUSES)

    term_show = add_command(group, "term-show", "Show one term", _term_show)
    term_show.add_argument("code")

    term_end = add_command(group, "term-end", "End a term", _term_end)
    term_end.add_argument("code")

    sheet = add_command(group, "sheet-add", "Draft a day's call sheet", _sheet_add)
    sheet.add_argument("code")
    sheet.add_argument("production")
    sheet.add_argument("sheet_date")
    sheet.add_argument("--title", default="")
    sheet.add_argument("--notes", default="")

    sheets = add_command(group, "sheets", "List call sheets", _sheet_list)
    sheets.add_argument("--production")
    sheets.add_argument("--status", choices=callsheet.SHEET_STATUSES)
    sheets.add_argument("--from-on", dest="from_on")
    sheets.add_argument("--to-on", dest="to_on")

    sheet_show = add_command(group, "sheet-show", "Show one call sheet", _sheet_show)
    sheet_show.add_argument("code")

    issue = add_command(group, "sheet-issue", "Issue a draft sheet", _sheet_issue)
    issue.add_argument("code")
    issue.add_argument("at")

    amend = add_command(group, "sheet-amend", "Amend an issued sheet", _sheet_amend)
    amend.add_argument("code")

    cancel = add_command(group, "sheet-cancel", "Cancel a sheet", _sheet_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    call = add_command(group, "call-add", "Call one person on a draft sheet", _call_add)
    call.add_argument("code")
    call.add_argument("sheet")
    call.add_argument("person")
    call.add_argument("kind", choices=callsheet.CALL_KINDS)
    call.add_argument("starts_at")
    call.add_argument("ends_at")
    call.add_argument("--location", default="")
    call.add_argument("--turnaround-waiver", default="")
    call.add_argument("--notes", default="")

    calls = add_command(group, "calls", "List calls", _call_list)
    calls.add_argument("--sheet")
    calls.add_argument("--person")
    calls.add_argument("--kind", choices=callsheet.CALL_KINDS)
    calls.add_argument("--status", choices=callsheet.CALL_STATUSES)

    call_show = add_command(group, "call-show", "Show one call", _call_show)
    call_show.add_argument("code")

    meal = add_command(group, "call-meal-break", "Record a meal break", _call_meal_break)
    meal.add_argument("code")
    meal.add_argument("break_starts_at")
    meal.add_argument("break_minutes", type=int)

    for name, help_text, handler in (
        ("call-complete", "Complete a call", _call_complete),
        ("call-no-show", "Mark a call no-show", _call_no_show),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("code")

    call_cancel = add_command(group, "call-cancel", "Cancel a call", _call_cancel)
    call_cancel.add_argument("code")
    call_cancel.add_argument("reason")

    ack = add_command(group, "ack", "Acknowledge an issued sheet", _ack)
    ack.add_argument("sheet")
    ack.add_argument("person")
    ack.add_argument("at")

    day = add_command(group, "day-report", "One day's call sheet", _day_report)
    day.add_argument("on")
    day.add_argument("--production")

    turnaround = add_command(group, "turnaround-report", "Turnaround breaches", _turnaround_report)
    turnaround.add_argument("from_on")
    turnaround.add_argument("to_on")

    weekly = add_command(group, "weekly-report", "Weekly hours and overtime", _weekly_report)
    weekly.add_argument("week_start")
    weekly.add_argument("--person")

    digest = add_command(group, "digest", "Call-sheet digest", _digest)
    digest.add_argument("at")


def _rule_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"meal_penalty_cents": "meal_penalty"}),
        [
            ("code", "Rule"),
            ("name", "Name"),
            ("turnaround_minutes", "Turnaround min"),
            ("meal_after_minutes", "Meal after"),
            ("meal_break_minutes", "Break"),
            ("meal_penalty", "Penalty"),
            ("daily_contracted_minutes", "Day"),
            ("weekly_contracted_minutes", "Week"),
            ("overtime_multiplier_bp", "OT bp"),
            ("active_terms", "Terms"),
            ("status", "Status"),
        ],
    )


def _rule_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.add_rule(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        turnaround_minutes=args.turnaround_minutes,
        meal_after_minutes=args.meal_after_minutes,
        meal_break_minutes=args.meal_break_minutes,
        meal_penalty_cents=parse_cents(args.meal_penalty, "meal_penalty"),
        daily_contracted_minutes=args.daily_minutes,
        weekly_contracted_minutes=args.weekly_minutes,
        overtime_multiplier_bp=args.overtime_bp,
        notes=args.notes,
    )
    return Result(data, f"Working rule {data['code']} ({data['name']}) created.")


def _rule_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = callsheet.list_rules(ctx.conn, status=args.status)
    return Result(rows, _rule_table(rows))


def _rule_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.get_rule(ctx.conn, args.code)
    return Result(data, _rule_table([data]))


def _rule_amend(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.amend_rule(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        turnaround_minutes=args.turnaround_minutes,
        meal_after_minutes=args.meal_after_minutes,
        meal_break_minutes=args.meal_break_minutes,
        meal_penalty_cents=(
            parse_cents(args.meal_penalty, "meal_penalty")
            if args.meal_penalty is not None
            else None
        ),
        daily_contracted_minutes=args.daily_minutes,
        weekly_contracted_minutes=args.weekly_minutes,
        overtime_multiplier_bp=args.overtime_bp,
    )
    return Result(data, f"Working rule {data['code']} amended.")


def _rule_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.retire_rule(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Working rule {data['code']} retired.")


def _term_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"hourly_rate_cents": "hourly_rate"}),
        [
            ("code", "Term"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("rule_code", "Rule"),
            ("hourly_rate", "Hourly"),
            ("starts_on", "From"),
            ("ends_on", "To"),
            ("status", "Status"),
        ],
    )


def _term_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.add_term(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        person_code=args.person,
        rule_code=args.rule,
        hourly_rate_cents=parse_cents(args.hourly_rate, "hourly_rate"),
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        production_code=args.production,
        notes=args.notes,
    )
    return Result(
        data,
        f"Term {data['code']}: {data['person_code']} under {data['rule_code']}"
        f" at {format_cents(int(data['hourly_rate_cents']))}/hour.",
    )


def _term_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = callsheet.list_terms(
        ctx.conn, person_code=args.person, production_code=args.production, status=args.status
    )
    return Result(rows, _term_table(rows))


def _term_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.get_term(ctx.conn, args.code)
    return Result(data, _term_table([data]))


def _term_end(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.end_term(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Term {data['code']} ended.")


def _sheet_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Sheet"),
            ("production_code", "Production"),
            ("sheet_date", "Date"),
            ("title", "Title"),
            ("status", "Status"),
            ("revision", "Rev"),
            ("live_calls", "Calls"),
            ("people_called", "People"),
            ("pending_acknowledgements", "Pending acks"),
        ],
    )


def _sheet_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.add_sheet(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        sheet_date=args.sheet_date,
        title=args.title,
        notes=args.notes,
    )
    return Result(
        data,
        f"Call sheet {data['code']} drafted for {data['production_code']}"
        f" on {data['sheet_date']}.",
    )


def _sheet_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = callsheet.list_sheets(
        ctx.conn,
        production_code=args.production,
        status=args.status,
        from_on=args.from_on,
        to_on=args.to_on,
    )
    return Result(rows, _sheet_table(rows))


def _sheet_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.get_sheet(ctx.conn, args.code)
    lines = [_sheet_table([data]), "", _call_table(data["calls"])]
    if data["acknowledgements"]:
        lines += [
            "",
            table(
                data["acknowledgements"],
                [
                    ("person_code", "Person"),
                    ("person_name", "Name"),
                    ("revision", "Rev"),
                    ("status", "Ack"),
                    ("acknowledged_at", "At"),
                ],
            ),
        ]
    return Result(data, "\n".join(lines))


def _sheet_issue(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.issue_sheet(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(
        data,
        f"Call sheet {data['code']} revision {data['revision']} issued;"
        f" {data['pending_acknowledgements']} acknowledgement(s) pending.",
    )


def _sheet_amend(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.amend_sheet(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Call sheet {data['code']} back to draft at revision {data['revision']}.")


def _sheet_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.cancel_sheet(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Call sheet {data['code']} cancelled.")


def _call_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Call"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("kind", "Kind"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("location", "Location"),
            ("meal_break_minutes", "Meal"),
            ("worked_minutes", "Worked min"),
            ("status", "Status"),
        ],
    )


def _call_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.add_call(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        sheet_code=args.sheet,
        person_code=args.person,
        kind=args.kind,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        location=args.location,
        turnaround_waiver_reason=args.turnaround_waiver,
        notes=args.notes,
    )
    return Result(
        data,
        f"Call {data['code']}: {data['person_code']} {data['kind']}"
        f" {data['starts_at']} to {data['ends_at']}.",
    )


def _call_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = callsheet.list_calls(
        ctx.conn,
        sheet_code=args.sheet,
        person_code=args.person,
        kind=args.kind,
        status=args.status,
    )
    return Result(rows, _call_table(rows))


def _call_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.get_call(ctx.conn, args.code)
    return Result(data, _call_table([data]))


def _call_meal_break(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.record_meal_break(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        break_starts_at=args.break_starts_at,
        break_minutes=args.break_minutes,
    )
    return Result(
        data,
        f"Meal break of {data['meal_break_minutes']} minutes recorded on {data['code']}.",
    )


def _call_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.set_call_status(ctx.conn, ctx.require_actor(), args.code, "completed")
    return Result(data, f"Call {data['code']} completed.")


def _call_no_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.set_call_status(ctx.conn, ctx.require_actor(), args.code, "no_show")
    return Result(data, f"Call {data['code']} marked no-show.")


def _call_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.set_call_status(
        ctx.conn, ctx.require_actor(), args.code, "cancelled", reason=args.reason
    )
    return Result(data, f"Call {data['code']} cancelled.")


def _ack(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.acknowledge(ctx.conn, ctx.require_actor(), args.sheet, args.person, at=args.at)
    return Result(
        data,
        f"{args.person.upper()} acknowledged sheet {data['code']}"
        f" revision {data['revision']};"
        f" {data['pending_acknowledgements']} still pending.",
    )


def _day_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.day_report(ctx.conn, on=args.on, production_code=args.production)
    rows = money_rows(data["people"], {"meal_penalty_cents": "meal_penalty"})
    text = table(
        rows,
        [
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("worked_minutes", "Worked min"),
            ("longest_stretch_minutes", "Longest stretch"),
            ("meal_penalty", "Meal penalty"),
            ("acknowledgement", "Ack"),
            ("contracted", "Contracted"),
        ],
    )
    text += (
        f"\n{data['people_called']} people, {data['total_worked_minutes']} worked"
        f" minutes, meal penalties {format_cents(int(data['total_meal_penalty_cents']))},"
        f" {data['unacknowledged']} unacknowledged, {data['uncontracted']} uncontracted."
    )
    return Result(data, text)


def _turnaround_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.turnaround_report(ctx.conn, from_on=args.from_on, to_on=args.to_on)
    text = table(
        data["breaches"],
        [
            ("person_code", "Person"),
            ("from_date", "From"),
            ("to_date", "To"),
            ("last_call_code", "Last call"),
            ("first_call_code", "First call"),
            ("rest_minutes", "Rest min"),
            ("required_minutes", "Required"),
            ("shortfall_minutes", "Short"),
            ("waived", "Waived"),
        ],
    )
    text += (
        f"\n{data['breach_count']} breach(es): {data['waived_count']} waived,"
        f" {data['unwaived_count']} unwaived."
    )
    return Result(data, text)


def _weekly_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.weekly_summary(ctx.conn, week_start=args.week_start, person_code=args.person)
    rows = money_rows(
        data["people"],
        {
            "straight_cents": "straight",
            "overtime_cents": "overtime_pay",
            "meal_penalty_cents": "meal_penalty",
            "total_cents": "total",
        },
    )
    text = table(
        rows,
        [
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("days_worked", "Days"),
            ("worked_minutes", "Worked min"),
            ("overtime_minutes", "OT min"),
            ("straight", "Straight"),
            ("overtime_pay", "OT pay"),
            ("meal_penalty", "Meal penalty"),
            ("total", "Total"),
            ("has_terms", "Terms"),
        ],
    )
    text += (
        f"\nWeek {data['week_start']} to {data['week_end']}:"
        f" {data['total_worked_minutes']} worked minutes,"
        f" {data['total_overtime_minutes']} overtime minutes,"
        f" pay {format_cents(int(data['total_pay_cents']))},"
        f" {data['people_without_terms']} without terms."
    )
    return Result(data, text)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = callsheet.digest(ctx.conn, at=args.at)
    lines = [
        table(
            data["unacknowledged_sheets"],
            [
                ("code", "Sheet"),
                ("production_code", "Production"),
                ("sheet_date", "Date"),
                ("revision", "Rev"),
                ("pending", "Pending acks"),
            ],
        ),
        f"{data['pending_acknowledgements']} pending acknowledgement(s);"
        f" {data['upcoming_breach_count']} upcoming turnaround breach(es)"
        f" ({data['upcoming_unwaived_count']} unwaived);"
        f" recent meal penalties"
        f" {format_cents(int(data['recent_meal_penalty_cents']))};"
        f" {data['draft_sheets_next_7_days']} draft sheet(s) in the next week.",
    ]
    return Result(data, "\n".join(lines))
