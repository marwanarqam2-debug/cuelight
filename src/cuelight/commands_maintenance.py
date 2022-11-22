"""CLI commands for facilities maintenance."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import maintenance
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _asset_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("venue_code", "Venue"),
            ("code", "Code"),
            ("name", "Name"),
            ("category", "Category"),
            ("criticality", "Criticality"),
            ("last_serviced_on", "Last serviced"),
            ("next_due_on", "Next due"),
            ("open_work_orders", "Open WOs"),
            ("status", "Status"),
        ],
    )


def _contract_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for contract in rows:
        row = dict(contract)
        row["annual"] = format_cents(int(contract["annual_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("contractor", "Contractor"),
            ("category", "Category"),
            ("starts_on", "From"),
            ("ends_on", "To"),
            ("annual", "Annual"),
            ("visits_included", "Visits"),
            ("visits_used", "Used"),
            ("visits_remaining", "Left"),
            ("status", "Status"),
        ],
    )


def _order_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for order in rows:
        row = dict(order)
        row["estimated"] = format_cents(int(order["estimated_cents"]))
        row["actual"] = format_cents(int(order["actual_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("venue_code", "Venue"),
            ("asset_code", "Asset"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("priority", "Priority"),
            ("status", "Status"),
            ("reported_on", "Reported"),
            ("scheduled_on", "Scheduled"),
            ("estimated", "Estimate"),
            ("actual", "Actual"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``maintenance`` command group."""
    group = add_group(subparsers, "maintenance", "Assets, service compliance, work orders")

    asset_add = add_command(group, "asset-add", "Register an asset", _asset_add)
    asset_add.add_argument("venue")
    asset_add.add_argument("code")
    asset_add.add_argument("name")
    asset_add.add_argument("category", choices=maintenance.CATEGORIES)
    asset_add.add_argument("--location", default="")
    asset_add.add_argument("--installed-on")
    asset_add.add_argument("--interval-days", type=int, default=365)
    asset_add.add_argument("--last-serviced-on")
    asset_add.add_argument("--criticality", choices=maintenance.CRITICALITIES, default="normal")
    asset_add.add_argument("--replacement", default="0")

    asset_status = add_command(group, "asset-status", "Retire/reactivate", _asset_status)
    asset_status.add_argument("venue")
    asset_status.add_argument("code")
    asset_status.add_argument("status", choices=maintenance.ASSET_STATUSES)

    asset_list = add_command(group, "asset-list", "List assets", _asset_list)
    asset_list.add_argument("venue")
    asset_list.add_argument("--category", choices=maintenance.CATEGORIES)
    asset_list.add_argument("--status", choices=maintenance.ASSET_STATUSES)

    contract_add = add_command(group, "contract-add", "Add a service contract", _contract_add)
    contract_add.add_argument("venue")
    contract_add.add_argument("code")
    contract_add.add_argument("contractor")
    contract_add.add_argument("category", choices=maintenance.CATEGORIES)
    contract_add.add_argument("starts_on")
    contract_add.add_argument("ends_on")
    contract_add.add_argument("--annual", default="0")
    contract_add.add_argument("--visits", type=int, default=0)
    contract_add.add_argument("--response-hours", type=int, default=0)

    contract_status = add_command(
        group, "contract-status", "End/reactivate a contract", _contract_status
    )
    contract_status.add_argument("venue")
    contract_status.add_argument("code")
    contract_status.add_argument("status", choices=maintenance.CONTRACT_STATUSES)

    contract_list = add_command(group, "contract-list", "List contracts", _contract_list)
    contract_list.add_argument("venue")

    service = add_command(group, "service", "Record a service visit", _service)
    service.add_argument("venue")
    service.add_argument("code")
    service.add_argument("serviced_on")
    service.add_argument("--contractor", default="")
    service.add_argument("--result", choices=maintenance.SERVICE_RESULTS, default="pass")
    service.add_argument("--cost", default="0")
    service.add_argument("--certificate", default="")
    service.add_argument("--notes", default="")

    services = add_command(group, "services", "An asset's service history", _services)
    services.add_argument("venue")
    services.add_argument("code")

    wo_add = add_command(group, "wo-add", "Raise a work order", _wo_add)
    wo_add.add_argument("venue")
    wo_add.add_argument("title")
    wo_add.add_argument("reported_on")
    wo_add.add_argument("--kind", choices=maintenance.WORK_ORDER_KINDS, default="reactive")
    wo_add.add_argument("--priority", choices=maintenance.PRIORITIES, default="normal")
    wo_add.add_argument("--asset")
    wo_add.add_argument("--scheduled-on")
    wo_add.add_argument("--contractor", default="")
    wo_add.add_argument("--estimate", default="0")
    wo_add.add_argument("--notes", default="")

    wo_status = add_command(group, "wo-status", "Move a work order", _wo_status)
    wo_status.add_argument("work_order_id", type=int)
    wo_status.add_argument("status", choices=maintenance.WORK_ORDER_STATUSES)
    wo_status.add_argument("--on", help="completion date")
    wo_status.add_argument("--scheduled-on")
    wo_status.add_argument("--actual")
    wo_status.add_argument("--downtime-minutes", type=int)
    wo_status.add_argument("--service-result", choices=maintenance.SERVICE_RESULTS, default="pass")
    wo_status.add_argument("--certificate", default="")

    wo_list = add_command(group, "wo-list", "List work orders", _wo_list)
    wo_list.add_argument("venue")
    wo_list.add_argument("--status", choices=maintenance.WORK_ORDER_STATUSES)
    wo_list.add_argument("--priority", choices=maintenance.PRIORITIES)
    wo_list.add_argument("--open", action="store_true", dest="open_only")

    report = add_command(group, "report", "Maintenance reports", _report)
    report.add_argument("kind", choices=("due", "backlog", "spend", "compliance"))
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=30)
    report.add_argument("--since")
    report.add_argument("--until")


def _asset_add(ctx: Context, args: argparse.Namespace) -> Result:
    asset = maintenance.add_asset(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        code=args.code,
        name=args.name,
        category=args.category,
        location=args.location,
        installed_on=args.installed_on,
        service_interval_days=args.interval_days,
        last_serviced_on=args.last_serviced_on,
        criticality=args.criticality,
        replacement_cents=parse_cents(args.replacement, "replacement"),
    )
    return Result(asset, _asset_table([asset]))


def _asset_status(ctx: Context, args: argparse.Namespace) -> Result:
    asset = maintenance.set_asset_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, args.status
    )
    return Result(asset, _asset_table([asset]))


def _asset_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = maintenance.list_assets(ctx.conn, args.venue, category=args.category, status=args.status)
    return Result(rows, _asset_table(rows))


def _contract_add(ctx: Context, args: argparse.Namespace) -> Result:
    contract = maintenance.add_contract(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        code=args.code,
        contractor=args.contractor,
        category=args.category,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        annual_cents=parse_cents(args.annual, "annual cost"),
        visits_included=args.visits,
        response_hours=args.response_hours,
    )
    return Result(contract, _contract_table([contract]))


def _contract_status(ctx: Context, args: argparse.Namespace) -> Result:
    contract = maintenance.set_contract_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, args.status
    )
    return Result(contract, _contract_table([contract]))


def _contract_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = maintenance.list_contracts(ctx.conn, args.venue)
    return Result(rows, _contract_table(rows))


def _service(ctx: Context, args: argparse.Namespace) -> Result:
    asset = maintenance.record_service(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.code,
        serviced_on=args.serviced_on,
        contractor=args.contractor,
        result=args.result,
        cost_cents=parse_cents(args.cost, "cost"),
        certificate_ref=args.certificate,
        notes=args.notes,
    )
    text = _asset_table([asset])
    covered = " (covered by contract)" if asset["covered_by_contract"] else ""
    text += (
        f"\nService {asset['service_result']},"
        f" charged {format_cents(int(asset['charged_cents']))}{covered};"
        f" next due {asset['next_due_on']}"
    )
    return Result(asset, text)


def _services(ctx: Context, args: argparse.Namespace) -> Result:
    rows = maintenance.list_services(ctx.conn, args.venue, args.code)
    shown = []
    for record in rows:
        row = dict(record)
        row["cost"] = format_cents(int(record["cost_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("id", "ID"),
            ("serviced_on", "Serviced"),
            ("contractor", "Contractor"),
            ("result", "Result"),
            ("cost", "Charged"),
            ("covered_by_contract", "Covered"),
            ("certificate_ref", "Certificate"),
        ],
    )
    return Result(rows, text)


def _wo_add(ctx: Context, args: argparse.Namespace) -> Result:
    order = maintenance.add_work_order(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        title=args.title,
        kind=args.kind,
        priority=args.priority,
        reported_on=args.reported_on,
        asset_code=args.asset,
        scheduled_on=args.scheduled_on,
        contractor=args.contractor,
        estimated_cents=parse_cents(args.estimate, "estimate"),
        notes=args.notes,
    )
    return Result(order, _order_table([order]))


def _wo_status(ctx: Context, args: argparse.Namespace) -> Result:
    order = maintenance.set_work_order_status(
        ctx.conn,
        ctx.require_actor(),
        args.work_order_id,
        args.status,
        on=args.on,
        scheduled_on=args.scheduled_on,
        actual_cents=parse_cents(args.actual, "actual cost") if args.actual else None,
        downtime_minutes=args.downtime_minutes,
        service_result=args.service_result,
        certificate_ref=args.certificate,
    )
    return Result(order, _order_table([order]))


def _wo_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = maintenance.list_work_orders(
        ctx.conn,
        args.venue,
        status=args.status,
        priority=args.priority,
        open_only=args.open_only,
    )
    return Result(rows, _order_table(rows))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "spend":
        if not args.since or not args.until:
            raise ValidationError("spend report needs --since and --until", code="window_required")
        report = maintenance.spend_report(ctx.conn, since=args.since, until=args.until)
        categories = ", ".join(
            f"{name} {format_cents(int(amount))}" for name, amount in report["by_category"].items()
        )
        text = (
            f"{report['since']} to {report['until']}:"
            f" {report['service_visits']} service visit(s)"
            f" ({report['covered_visits']} covered),"
            f" charged {format_cents(int(report['service_charged_cents']))};"
            f" reactive {report['reactive_jobs']} job(s)"
            f" {format_cents(int(report['reactive_cents']))},"
            f" downtime {report['downtime_minutes']} min"
        )
        if categories:
            text += f"\nBy category: {categories}"
        return Result(report, text)
    if not args.as_of:
        raise ValidationError(f"{args.kind} report needs --as-of", code="date_required")
    if args.kind == "due":
        report = maintenance.due_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
        text = _asset_table(report["assets"])
        text += (
            f"\n{report['overdue']} overdue ({report['safety_overdue']} safety),"
            f" {report['due_soon']} due within {report['within_days']} day(s)"
        )
        return Result(report, text)
    if args.kind == "backlog":
        report = maintenance.backlog_report(ctx.conn, as_of=args.as_of)
        text = _order_table(report["orders"])
        priorities = ", ".join(
            f"{name} {bucket['count']} (oldest {bucket['oldest_days']}d)"
            for name, bucket in report["by_priority"].items()
        )
        text += (
            f"\n{report['open']} open, estimated" f" {format_cents(int(report['estimated_cents']))}"
        )
        if priorities:
            text += f"\nBy priority: {priorities}"
        return Result(report, text)
    report = maintenance.compliance_report(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {report['as_of']}: {report['compliant']}/{report['assets']} assets"
        f" compliant ({report['compliance_percent']}%),"
        f" {report['overdue']} overdue ({report['safety_overdue']} safety),"
        f" {report['unscheduled']} unscheduled"
    )
    return Result(report, text)
