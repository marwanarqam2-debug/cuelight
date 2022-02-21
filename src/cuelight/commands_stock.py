"""CLI commands for props and costume stock."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import stock
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _item_text(item: dict[str, Any]) -> str:
    shown = dict(item)
    shown["replacement_value"] = format_cents(int(item["replacement_value_cents"]))
    assignment = item.get("assignment")
    shown["assigned_to"] = (
        f"{assignment['production_code']}"
        + (f" / {assignment['role_code']}" if assignment.get("role_code") else "")
        + (f" / {assignment['person_code']}" if assignment.get("person_code") else "")
        if assignment
        else ""
    )
    shown["laundry_due"] = "yes" if item.get("laundry_due") else "no"
    return key_values(
        shown,
        [
            ("code", "Code"),
            ("kind", "Kind"),
            ("name", "Name"),
            ("category", "Category"),
            ("size_label", "Size"),
            ("chest_cm", "Chest (cm)"),
            ("waist_cm", "Waist (cm)"),
            ("hip_cm", "Hip (cm)"),
            ("inseam_cm", "Inseam (cm)"),
            ("condition", "Condition"),
            ("status", "Status"),
            ("assigned_to", "Assigned to"),
            ("replacement_value", "Replacement"),
            ("location", "Location"),
            ("wears_since_laundry", "Wears"),
            ("laundry_due", "Laundry due"),
            ("last_laundered_on", "Last laundered"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``stock`` command group."""
    group = add_group(subparsers, "stock", "Props and costume stock")
    add = add_command(group, "add", "Add a prop or costume", _add)
    add.add_argument("code")
    add.add_argument("kind", choices=stock.ITEM_KINDS)
    add.add_argument("name")
    add.add_argument("--description", default="")
    add.add_argument("--category", default="")
    add.add_argument("--size", default="")
    add.add_argument("--chest", type=int)
    add.add_argument("--waist", type=int)
    add.add_argument("--hip", type=int)
    add.add_argument("--inseam", type=int)
    add.add_argument("--condition", default="good", choices=stock.CONDITIONS)
    add.add_argument("--replacement-value", default="0")
    add.add_argument("--location", default="")
    add.add_argument("--laundry-after-wears", type=int, default=3)
    listing = add_command(group, "list", "List stock", _list)
    listing.add_argument("--kind", choices=stock.ITEM_KINDS)
    listing.add_argument("--status", choices=stock.ITEM_STATUSES)
    listing.add_argument("--category")
    show = add_command(group, "show", "Show one item", _show)
    show.add_argument("code")
    status = add_command(group, "status", "Retire / report found or lost", _status)
    status.add_argument("code")
    status.add_argument("status", choices=stock.ITEM_STATUSES)
    assign = add_command(group, "assign", "Assign to a production", _assign)
    assign.add_argument("code")
    assign.add_argument("production")
    assign.add_argument("--role")
    assign.add_argument("--person")
    assign.add_argument("--on", required=True, help="assigned date YYYY-MM-DD")
    assign.add_argument("--due")
    assign.add_argument("--notes", default="")
    give_back = add_command(group, "return", "Return an assigned item", _return)
    give_back.add_argument("code")
    give_back.add_argument("--on", required=True)
    give_back.add_argument("--condition", choices=stock.CONDITIONS)
    assignments = add_command(group, "assignments", "List assignments", _assignments)
    assignments.add_argument("--production")
    assignments.add_argument("--all", action="store_true")
    fitting = add_command(group, "fitting", "Book a costume fitting", _fitting)
    fitting.add_argument("code")
    fitting.add_argument("person")
    fitting.add_argument("scheduled_at")
    fitting.add_argument("--production")
    fittings = add_command(group, "fittings", "List fittings", _fittings)
    fittings.add_argument("--item")
    fittings.add_argument("--person")
    fittings.add_argument("--status")
    complete = add_command(group, "fitting-complete", "Complete a fitting", _fitting_complete)
    complete.add_argument("id", type=int)
    complete.add_argument("--chest", type=int)
    complete.add_argument("--waist", type=int)
    complete.add_argument("--hip", type=int)
    complete.add_argument("--result", choices=stock.FIT_RESULTS)
    complete.add_argument("--alteration-notes", default="")
    complete.add_argument("--alteration-cost", default="0")
    complete.add_argument("--at")
    fitting_status = add_command(
        group, "fitting-status", "Cancel / no-show a fitting", _fitting_status
    )
    fitting_status.add_argument("id", type=int)
    fitting_status.add_argument("status", choices=("cancelled", "no_show"))
    care = add_command(group, "care", "Send an item into care", _care)
    care.add_argument("code")
    care.add_argument("kind", choices=stock.CARE_KINDS)
    care.add_argument("--on", required=True)
    care.add_argument("--cost", default="0")
    care.add_argument("--notes", default="")
    care_done = add_command(group, "care-done", "Finish a care event", _care_done)
    care_done.add_argument("id", type=int)
    care_done.add_argument("--on", required=True)
    care_done.add_argument("--cost")
    care_done.add_argument("--condition-after", choices=stock.CONDITIONS)
    care_done.add_argument("--cancel", action="store_true")
    care_list = add_command(group, "care-list", "List care events", _care_list)
    care_list.add_argument("--item")
    care_list.add_argument("--status")
    checkout = add_command(group, "checkout", "Check out for a performance", _checkout)
    checkout.add_argument("code")
    checkout.add_argument("performance", type=int)
    checkout.add_argument("--person")
    checkout.add_argument("--at", required=True)
    checkout.add_argument("--due")
    checkout.add_argument("--notes", default="")
    checkin = add_command(group, "checkin", "Check an item back in", _checkin)
    checkin.add_argument("code")
    checkin.add_argument("--at", required=True)
    checkin.add_argument("--condition", default="good", choices=(*stock.CONDITIONS, "lost"))
    checkin.add_argument("--charge")
    checkouts = add_command(group, "checkouts", "List checkouts", _checkouts)
    checkouts.add_argument("--performance", type=int)
    checkouts.add_argument("--status")
    overdue = add_command(group, "overdue", "Overdue and laundry-due report", _overdue)
    overdue.add_argument("--as-of", required=True)
    add_command(group, "report", "Stock summary", _report)
    charges = add_command(group, "charges", "Damage/care charges by production", _charges)
    charges.add_argument("production")


def _add(ctx: Context, args: argparse.Namespace) -> Result:
    item = stock.add_item(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        name=args.name,
        description=args.description,
        category=args.category,
        size_label=args.size,
        chest_cm=args.chest,
        waist_cm=args.waist,
        hip_cm=args.hip,
        inseam_cm=args.inseam,
        condition=args.condition,
        replacement_value_cents=parse_cents(args.replacement_value, "replacement_value"),
        location=args.location,
        laundry_after_wears=args.laundry_after_wears,
    )
    return Result(item, _item_text(item))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = stock.list_items(ctx.conn, kind=args.kind, status=args.status, category=args.category)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("kind", "Kind"),
            ("name", "Name"),
            ("size_label", "Size"),
            ("condition", "Condition"),
            ("status", "Status"),
            ("assigned_production", "Production"),
            ("location", "Location"),
        ],
    )
    return Result(rows, text)


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    item = stock.get_item(ctx.conn, args.code)
    return Result(item, _item_text(item))


def _status(ctx: Context, args: argparse.Namespace) -> Result:
    item = stock.set_item_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(item, _item_text(item))


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = stock.assign_item(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        production_code=args.production,
        role_code=args.role,
        person_code=args.person,
        assigned_on=args.on,
        due_back_on=args.due,
        notes=args.notes,
    )
    return Result(
        assignment,
        f"{assignment['item_code']} assigned to {assignment['production_code']}"
        f" (assignment #{assignment['id']}).",
    )


def _return(ctx: Context, args: argparse.Namespace) -> Result:
    assignment = stock.return_item(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        returned_on=args.on,
        condition=args.condition,
    )
    return Result(
        assignment,
        f"{assignment['item_code']} returned; item is now {assignment['item_status']}.",
    )


def _assignments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = stock.list_assignments(
        ctx.conn, production_code=args.production, active_only=not args.all
    )
    text = table(
        rows,
        [
            ("id", "ID"),
            ("item_code", "Item"),
            ("production_code", "Production"),
            ("role_code", "Role"),
            ("person_code", "Person"),
            ("assigned_on", "From"),
            ("due_back_on", "Due"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _fitting(ctx: Context, args: argparse.Namespace) -> Result:
    fitting = stock.schedule_fitting(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        person_code=args.person,
        scheduled_at=args.scheduled_at,
        production_code=args.production,
    )
    return Result(
        fitting,
        f"Fitting #{fitting['id']}: {fitting['item_code']} for"
        f" {fitting['person_code']} at {fitting['scheduled_at']}.",
    )


def _fittings(ctx: Context, args: argparse.Namespace) -> Result:
    rows = stock.list_fittings(
        ctx.conn, item_code=args.item, person_code=args.person, status=args.status
    )
    text = table(
        rows,
        [
            ("id", "ID"),
            ("item_code", "Item"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("scheduled_at", "When"),
            ("status", "Status"),
            ("fit_result", "Fit"),
        ],
    )
    return Result(rows, text)


def _fitting_complete(ctx: Context, args: argparse.Namespace) -> Result:
    fitting = stock.complete_fitting(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        chest_cm=args.chest,
        waist_cm=args.waist,
        hip_cm=args.hip,
        fit_result=args.result,
        alteration_notes=args.alteration_notes,
        alteration_cost_cents=parse_cents(args.alteration_cost, "alteration_cost"),
        completed_at=args.at,
    )
    return Result(
        fitting,
        f"Fitting #{fitting['id']} completed: {fitting['fit_result']}"
        f" ({fitting['item_code']} for {fitting['person_code']}).",
    )


def _fitting_status(ctx: Context, args: argparse.Namespace) -> Result:
    fitting = stock.set_fitting_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(fitting, f"Fitting #{fitting['id']} is now {fitting['status']}.")


def _care(ctx: Context, args: argparse.Namespace) -> Result:
    care = stock.start_care(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        started_on=args.on,
        cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(care, f"{care['item_code']} into {care['kind']} (care #{care['id']}).")


def _care_done(ctx: Context, args: argparse.Namespace) -> Result:
    care = stock.finish_care(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        finished_on=args.on,
        cost_cents=parse_cents(args.cost, "cost") if args.cost else None,
        condition_after=args.condition_after,
        cancel=args.cancel,
    )
    return Result(care, f"Care #{care['id']} ({care['item_code']}) is {care['status']}.")


def _care_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = stock.list_care(ctx.conn, item_code=args.item, status=args.status)
    for row in rows:
        row["cost"] = format_cents(int(row["cost_cents"]))
    text = table(
        rows,
        [
            ("id", "ID"),
            ("item_code", "Item"),
            ("kind", "Kind"),
            ("started_on", "From"),
            ("finished_on", "To"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _checkout(ctx: Context, args: argparse.Namespace) -> Result:
    checkout = stock.checkout_item(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        performance_id=args.performance,
        person_code=args.person,
        checked_out_at=args.at,
        due_back_at=args.due,
        notes=args.notes,
    )
    return Result(
        checkout,
        f"{checkout['item_code']} checked out for performance"
        f" #{checkout['performance_id']}, due {checkout['due_back_at']}.",
    )


def _checkin(ctx: Context, args: argparse.Namespace) -> Result:
    checkout = stock.checkin_item(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        returned_at=args.at,
        condition=args.condition,
        charge_cents=parse_cents(args.charge, "charge") if args.charge else None,
    )
    text = (
        f"{checkout['item_code']} checked in ({checkout['condition_on_return']});"
        f" item is now {checkout['item_status']}."
    )
    if int(checkout["charge_cents"]):
        text += f" Charge: {format_cents(int(checkout['charge_cents']))}."
    return Result(checkout, text)


def _checkouts(ctx: Context, args: argparse.Namespace) -> Result:
    rows = stock.list_checkouts(ctx.conn, performance_id=args.performance, status=args.status)
    for row in rows:
        row["charge"] = format_cents(int(row["charge_cents"]))
    text = table(
        rows,
        [
            ("id", "ID"),
            ("item_code", "Item"),
            ("performance_id", "Perf"),
            ("person_code", "Person"),
            ("checked_out_at", "Out"),
            ("due_back_at", "Due"),
            ("returned_at", "Back"),
            ("charge", "Charge"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    report = stock.overdue_report(ctx.conn, as_of=args.as_of)
    lines = [f"Overdue as of {report['as_of']}:"]
    lines.append(f"Assignments: {len(report['overdue_assignments'])}")
    for entry in report["overdue_assignments"]:
        lines.append(
            f"  {entry['item_code']} to {entry['production_code']}" f" due {entry['due_back_on']}"
        )
    lines.append(f"Checkouts: {len(report['overdue_checkouts'])}")
    for entry in report["overdue_checkouts"]:
        lines.append(
            f"  {entry['item_code']} for performance #{entry['performance_id']}"
            f" due {entry['due_back_at']}"
        )
    lines.append(f"Laundry due: {len(report['laundry_due'])}")
    for entry in report["laundry_due"]:
        lines.append(f"  {entry['code']} ({entry['wears_since_laundry']} wears, {entry['status']})")
    return Result(report, "\n".join(lines))


def _report(ctx: Context, _args: argparse.Namespace) -> Result:
    report = stock.stock_report(ctx.conn)
    shown = dict(report)
    shown["replacement_value"] = format_cents(int(report["replacement_value_cents"]))
    shown["by_kind_text"] = ", ".join(f"{k} {v}" for k, v in sorted(report["by_kind"].items()))
    shown["by_status_text"] = ", ".join(f"{k} {v}" for k, v in sorted(report["by_status"].items()))
    text = key_values(
        shown,
        [
            ("items", "Items"),
            ("by_kind_text", "By kind"),
            ("by_status_text", "By status"),
            ("replacement_value", "Replacement value"),
            ("open_care_events", "Open care"),
        ],
    )
    return Result(report, text)


def _charges(ctx: Context, args: argparse.Namespace) -> Result:
    report = stock.charges_report(ctx.conn, args.production)
    lines = [f"Charges: {report['production_code']}"]
    for entry in report["damage_charges"]:
        lines.append(
            f"  {entry['item_code']} {entry['condition_on_return']}:"
            f" {format_cents(int(entry['charge_cents']))}"
        )
    lines.append(f"Damage/loss total: {format_cents(int(report['damage_total_cents']))}")
    for entry in report["care_costs"]:
        lines.append(
            f"  care {entry['item_code']} {entry['kind']}:"
            f" {format_cents(int(entry['cost_cents']))} ({entry['status']})"
        )
    lines.append(f"Care total: {format_cents(int(report['care_total_cents']))}")
    return Result(report, "\n".join(lines))
