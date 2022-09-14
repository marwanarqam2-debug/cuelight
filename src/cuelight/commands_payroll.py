"""CLI commands for payroll: rates, timesheets, pay runs, payslips."""

from __future__ import annotations

import argparse
import re
from typing import Any

from cuelight import payroll
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _parse_multiplier_bp(value: str) -> int:
    """Parse an overtime percentage (``150``) into basis points."""
    text = value.strip().removesuffix("%").strip()
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        raise ValidationError("overtime must be a percentage like 150", code="bad_percent")
    whole, dot, frac = text.partition(".")
    bp = int(whole) * 100 + (int(frac.ljust(2, "0")) if dot else 0)
    if bp < 10_000 or bp > 40_000:
        raise ValidationError("overtime must be between 100% and 400%", code="bad_percent")
    return bp


def _parse_hours(value: str) -> int:
    """Parse decimal hours (``7.5``) into whole minutes."""
    text = value.strip()
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        raise ValidationError("hours must be a number like 7.5", code="bad_hours")
    minutes = round(float(text) * 60)
    if minutes < 1:
        raise ValidationError("hours must be at least one minute", code="bad_hours")
    return minutes


def _rate_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for rate in rows:
        row = dict(rate)
        row["rate"] = format_cents(int(rate["rate_cents"]))
        row["overtime"] = format_bp(int(rate["overtime_bp"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("rate", "Rate"),
            ("effective_from", "From"),
            ("effective_to", "To"),
            ("overtime", "Overtime"),
            ("min_call_minutes", "Min call min"),
        ],
    )


def _entry_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("person_code", "Person"),
            ("work_date", "Date"),
            ("kind", "Kind"),
            ("production_code", "Production"),
            ("hours", "Hours"),
            ("status", "Status"),
            ("pay_run_code", "Pay run"),
            ("note", "Note"),
        ],
    )


def _run_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for run in rows:
        row = dict(run)
        row["gross"] = format_cents(int(run["gross_cents"]))
        row["deductions"] = format_cents(int(run["deductions_cents"]))
        row["net"] = format_cents(int(run["net_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("period_start", "From"),
            ("period_end", "To"),
            ("status", "Status"),
            ("people", "People"),
            ("entries", "Entries"),
            ("gross", "Gross"),
            ("deductions", "Deductions"),
            ("net", "Net"),
            ("pay_date", "Pay date"),
        ],
    )


def _line_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for line in rows:
        row = dict(line)
        row["gross"] = format_cents(int(line["gross_cents"]))
        row["billed_hours"] = round(int(line["billed_minutes"]) / 60, 2)
        row["overtime_hours"] = round(int(line["overtime_minutes"]) / 60, 2)
        shown.append(row)
    return table(
        shown,
        [
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("rate_kind", "Rate"),
            ("entries", "Entries"),
            ("billed_hours", "Billed h"),
            ("overtime_hours", "Overtime h"),
            ("gross", "Gross"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``payroll`` command group."""
    group = add_group(subparsers, "payroll", "Pay rates, timesheets, pay runs, payslips")

    rate_add = add_command(group, "rate-add", "Add a pay rate", _rate_add)
    rate_add.add_argument("person")
    rate_add.add_argument("kind", choices=payroll.RATE_KINDS)
    rate_add.add_argument("rate", help="hourly or weekly amount, e.g. 25.50")
    rate_add.add_argument("effective_from")
    rate_add.add_argument("--production")
    rate_add.add_argument("--effective-to")
    rate_add.add_argument("--overtime-percent", default="150")
    rate_add.add_argument("--min-call-minutes", type=int, default=180)

    rate_contract = add_command(
        group, "rate-from-contract", "Seed a weekly rate from a contract", _rate_from_contract
    )
    rate_contract.add_argument("contract_id", type=int)
    rate_contract.add_argument("--effective-from")

    rate_list = add_command(group, "rate-list", "List pay rates", _rate_list)
    rate_list.add_argument("--person")

    entry_add = add_command(group, "entry-add", "Log timesheet hours", _entry_add)
    entry_add.add_argument("person")
    entry_add.add_argument("work_date")
    entry_add.add_argument("kind", choices=payroll.ENTRY_KINDS)
    entry_add.add_argument("hours", help="decimal hours, e.g. 7.5")
    entry_add.add_argument("--production")
    entry_add.add_argument("--contract", type=int)
    entry_add.add_argument("--performance", type=int)
    entry_add.add_argument("--note", default="")

    entry_status = add_command(group, "entry-status", "Move an entry's status", _entry_status)
    entry_status.add_argument("entry_id", type=int)
    entry_status.add_argument("status", choices=payroll.ENTRY_STATUSES)

    entry_approve = add_command(
        group, "entry-approve-all", "Approve all pending entries in scope", _entry_approve_all
    )
    entry_approve.add_argument("--person")
    entry_approve.add_argument("--until")

    entry_delete = add_command(group, "entry-delete", "Delete a draft entry", _entry_delete)
    entry_delete.add_argument("entry_id", type=int)

    entry_list = add_command(group, "entry-list", "List timesheet entries", _entry_list)
    entry_list.add_argument("--person")
    entry_list.add_argument("--status", choices=payroll.ENTRY_STATUSES)
    entry_list.add_argument("--since")
    entry_list.add_argument("--until")

    week = add_command(group, "week", "A person's weekly hours and overtime", _week)
    week.add_argument("person")
    week.add_argument("date", help="any date in the week")

    run_create = add_command(group, "run-create", "Create a draft pay run", _run_create)
    run_create.add_argument("code")
    run_create.add_argument("period_start")
    run_create.add_argument("period_end")
    run_create.add_argument("--tax-percent", default="0")
    run_create.add_argument("--pension-percent", default="0")
    run_create.add_argument("--union-percent", default="0")

    run_refresh = add_command(group, "run-refresh", "Re-sweep a draft run", _run_refresh)
    run_refresh.add_argument("code")

    run_status = add_command(group, "run-status", "Approve/pay/cancel a run", _run_status)
    run_status.add_argument("code")
    run_status.add_argument("status", choices=payroll.RUN_STATUSES)
    run_status.add_argument("--pay-date")

    run_list = add_command(group, "run-list", "List pay runs", _run_list)
    run_list.add_argument("--status", choices=payroll.RUN_STATUSES)

    run_show = add_command(group, "run-show", "Show a run's gross lines", _run_show)
    run_show.add_argument("code")

    payslip = add_command(group, "payslip", "One person's payslip", _payslip)
    payslip.add_argument("code")
    payslip.add_argument("person")

    report = add_command(group, "report", "Payroll reports", _report)
    report.add_argument("kind", choices=("productions", "unpaid"))
    report.add_argument("--run", help="pay run code (productions report)")


def _rate_add(ctx: Context, args: argparse.Namespace) -> Result:
    rate = payroll.add_rate(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        kind=args.kind,
        rate_cents=parse_cents(args.rate, "rate"),
        effective_from=args.effective_from,
        production_code=args.production,
        effective_to=args.effective_to,
        overtime_bp=_parse_multiplier_bp(args.overtime_percent),
        min_call_minutes=args.min_call_minutes,
    )
    return Result(rate, _rate_table([rate]))


def _rate_from_contract(ctx: Context, args: argparse.Namespace) -> Result:
    rate = payroll.rate_from_contract(
        ctx.conn, ctx.require_actor(), args.contract_id, effective_from=args.effective_from
    )
    return Result(rate, _rate_table([rate]))


def _rate_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = payroll.list_rates(ctx.conn, person_code=args.person)
    return Result(rows, _rate_table(rows))


def _entry_add(ctx: Context, args: argparse.Namespace) -> Result:
    entry = payroll.add_entry(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        work_date=args.work_date,
        kind=args.kind,
        minutes=_parse_hours(args.hours),
        production_code=args.production,
        contract_id=args.contract,
        performance_id=args.performance,
        note=args.note,
    )
    return Result(entry, _entry_table([entry]))


def _entry_status(ctx: Context, args: argparse.Namespace) -> Result:
    entry = payroll.set_entry_status(ctx.conn, ctx.require_actor(), args.entry_id, args.status)
    return Result(entry, _entry_table([entry]))


def _entry_approve_all(ctx: Context, args: argparse.Namespace) -> Result:
    result = payroll.approve_entries(
        ctx.conn, ctx.require_actor(), person_code=args.person, until=args.until
    )
    return Result(result, f"Approved {result['approved']} entr(ies).")


def _entry_delete(ctx: Context, args: argparse.Namespace) -> Result:
    entry = payroll.delete_entry(ctx.conn, ctx.require_actor(), args.entry_id)
    return Result(entry, f"Deleted entry #{entry['id']}.")


def _entry_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = payroll.list_entries(
        ctx.conn, person_code=args.person, status=args.status, since=args.since, until=args.until
    )
    return Result(rows, _entry_table(rows))


def _week(ctx: Context, args: argparse.Namespace) -> Result:
    summary = payroll.weekly_summary(ctx.conn, args.person, any_date=args.date)
    text = (
        f"{summary['person_code']} week {summary['week_start']} to {summary['week_end']}:"
        f" worked {summary['worked_minutes'] / 60:.2f}h,"
        f" billed {summary['billed_minutes'] / 60:.2f}h"
        f" (straight {summary['straight_minutes'] / 60:.2f}h,"
        f" overtime {summary['overtime_minutes'] / 60:.2f}h)"
    )
    return Result(summary, text)


def _run_create(ctx: Context, args: argparse.Namespace) -> Result:
    run = payroll.create_run(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        period_start=args.period_start,
        period_end=args.period_end,
        tax_bp=parse_percent_bp(args.tax_percent, "tax"),
        pension_bp=parse_percent_bp(args.pension_percent, "pension"),
        union_bp=parse_percent_bp(args.union_percent, "union"),
    )
    return Result(run, _run_table([run]))


def _run_refresh(ctx: Context, args: argparse.Namespace) -> Result:
    run = payroll.refresh_run(ctx.conn, ctx.require_actor(), args.code)
    return Result(run, _run_table([run]))


def _run_status(ctx: Context, args: argparse.Namespace) -> Result:
    run = payroll.set_run_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, pay_date=args.pay_date
    )
    return Result(run, _run_table([run]))


def _run_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = payroll.list_runs(ctx.conn, status=args.status)
    return Result(rows, _run_table(rows))


def _run_show(ctx: Context, args: argparse.Namespace) -> Result:
    run = payroll.get_run(ctx.conn, args.code)
    lines = payroll.run_lines(ctx.conn, args.code)
    text = _run_table([run]) + "\n" + _line_table(lines)
    return Result({"run": run, "lines": lines}, text)


def _payslip(ctx: Context, args: argparse.Namespace) -> Result:
    slip = payroll.payslip(ctx.conn, args.code, args.person)
    text = _line_table(slip["lines"])
    text += (
        f"\n{slip['person_name']} ({slip['person_code']}) run {slip['run_code']}"
        f" {slip['period_start']} to {slip['period_end']}"
        f"\nGross {format_cents(int(slip['gross_cents']))};"
        f" tax {format_cents(int(slip['tax_cents']))};"
        f" pension {format_cents(int(slip['pension_cents']))};"
        f" union {format_cents(int(slip['union_cents']))};"
        f" net {format_cents(int(slip['net_cents']))}"
    )
    return Result(slip, text)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "productions":
        if not args.run:
            raise ValidationError("productions report needs --run", code="run_required")
        report = payroll.production_totals(ctx.conn, args.run)
        rows = []
        for production in report["productions"]:
            row = dict(production)
            row["gross"] = format_cents(int(production["gross_cents"]))
            rows.append(row)
        text = table(
            rows,
            [
                ("production_code", "Production"),
                ("people", "People"),
                ("entries", "Entries"),
                ("billed_minutes", "Billed min"),
                ("overtime_minutes", "Overtime min"),
                ("gross", "Gross"),
            ],
        )
        text += f"\nTotal gross: {format_cents(int(report['gross_cents']))}"
        return Result(report, text)
    report = payroll.unpaid_report(ctx.conn)
    text = table(
        report["people"],
        [
            ("person_code", "Person"),
            ("entries", "Entries"),
            ("minutes", "Minutes"),
            ("earliest", "Earliest"),
            ("latest", "Latest"),
        ],
    )
    text += f"\nApproved unpaid: {report['entries']} entr(ies), {report['minutes']} minutes"
    return Result(report, text)
