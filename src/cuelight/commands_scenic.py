"""CLI commands for scenic workshops, elements, tasks and moves."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import scenic
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _workshop_text(workshop: dict[str, Any]) -> str:
    return key_values(
        workshop,
        [
            ("code", "Workshop"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("bench_capacity", "Benches"),
            ("in_shop", "In shop"),
            ("benches_free", "Benches free"),
            ("status", "Status"),
        ],
    )


def _element_text(element: dict[str, Any]) -> str:
    shown = dict(element)
    shown["estimated"] = format_cents(int(element["estimated_cents"]))
    shown["actual"] = format_cents(int(element["actual_cents"]))
    shown["variance"] = format_cents(int(element["variance_cents"]))
    shown["signoffs"] = ", ".join(element["required_signoffs"])
    return key_values(
        shown,
        [
            ("code", "Element"),
            ("name", "Name"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("workshop_code", "Workshop"),
            ("fire_rating", "Fire rating"),
            ("weight_grams", "Weight (g)"),
            ("tasks_done", "Tasks done"),
            ("tasks", "Tasks"),
            ("estimated", "Estimated"),
            ("actual", "Actual"),
            ("variance", "Variance"),
            ("signoffs", "Sign-offs needed"),
            ("storage_location", "Stored at"),
        ],
    )


def _task_text(task: dict[str, Any]) -> str:
    return key_values(
        task,
        [
            ("id", "Task"),
            ("production_code", "Production"),
            ("element_code", "Element"),
            ("kind", "Kind"),
            ("title", "Title"),
            ("assignee_code", "Assignee"),
            ("planned_minutes", "Planned minutes"),
            ("actual_minutes", "Actual minutes"),
            ("due_on", "Due"),
            ("completed_on", "Completed"),
            ("status", "Status"),
            ("notes", "Notes"),
        ],
    )


def _move_text(move: dict[str, Any]) -> str:
    return key_values(
        move,
        [
            ("id", "Move"),
            ("production_code", "Production"),
            ("element_code", "Element"),
            ("kind", "Kind"),
            ("scheduled_at", "Scheduled"),
            ("completed_at", "Completed"),
            ("from_location", "From"),
            ("to_location", "To"),
            ("crew_size", "Crew"),
            ("status", "Status"),
            ("element_status", "Element now"),
        ],
    )


def _workshop_add(ctx: Context, args: argparse.Namespace) -> Result:
    workshop = scenic.add_workshop(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        name=args.name,
        kind=args.kind,
        bench_capacity=args.benches,
    )
    return Result(workshop, _workshop_text(workshop))


def _workshop_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = scenic.list_workshops(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("venue_code", "Venue"),
                ("code", "Workshop"),
                ("name", "Name"),
                ("kind", "Kind"),
                ("bench_capacity", "Benches"),
                ("in_shop", "In shop"),
                ("benches_free", "Free"),
                ("status", "Status"),
            ],
        ),
    )


def _workshop_status(ctx: Context, args: argparse.Namespace) -> Result:
    workshop = scenic.set_workshop_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, status=args.status
    )
    return Result(workshop, _workshop_text(workshop))


def _element_add(ctx: Context, args: argparse.Namespace) -> Result:
    element = scenic.add_element(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        code=args.code,
        name=args.name,
        kind=args.kind,
        estimated_cents=parse_cents(args.estimate, "estimate"),
        width_mm=args.width_mm,
        depth_mm=args.depth_mm,
        height_mm=args.height_mm,
        weight_grams=args.weight_grams,
        fire_rating=args.fire_rating,
        notes=args.notes,
    )
    return Result(element, _element_text(element))


def _element_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = scenic.list_elements(
        ctx.conn, production_code=args.production, status=args.status, kind=args.kind
    )
    shown = [
        {
            **row,
            "estimated": format_cents(int(row["estimated_cents"])),
            "actual": format_cents(int(row["actual_cents"])),
        }
        for row in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("production_code", "Production"),
                ("code", "Element"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("workshop_code", "Workshop"),
                ("estimated", "Estimated"),
                ("actual", "Actual"),
            ],
        ),
    )


def _element_show(ctx: Context, args: argparse.Namespace) -> Result:
    element = scenic.get_element(ctx.conn, args.production, args.code)
    tasks = scenic.list_tasks(ctx.conn, production_code=args.production, element_code=args.code)
    signoffs = scenic.list_signoffs(
        ctx.conn, production_code=args.production, element_code=args.code
    )
    text = _element_text(element)
    if tasks:
        text += "\n\n" + table(
            tasks,
            [
                ("id", "Task"),
                ("kind", "Kind"),
                ("title", "Title"),
                ("assignee_code", "Assignee"),
                ("due_on", "Due"),
                ("status", "Status"),
            ],
        )
    if signoffs:
        text += "\n\n" + table(
            signoffs,
            [
                ("kind", "Sign-off"),
                ("result", "Result"),
                ("signer_code", "Signer"),
                ("signed_on", "Signed"),
                ("expires_on", "Expires"),
            ],
        )
    return Result({**element, "task_list": tasks, "signoff_list": signoffs}, text)


def _element_workshop(ctx: Context, args: argparse.Namespace) -> Result:
    element = scenic.assign_workshop(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        venue_code=args.venue,
        workshop_code=args.workshop,
    )
    return Result(element, _element_text(element))


def _element_status(ctx: Context, args: argparse.Namespace) -> Result:
    element = scenic.set_element_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, status=args.status
    )
    return Result(element, _element_text(element))


def _task_add(ctx: Context, args: argparse.Namespace) -> Result:
    task = scenic.add_task(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.element,
        kind=args.kind,
        title=args.title,
        assignee_code=args.assignee,
        planned_minutes=args.planned_minutes,
        due_on=args.due,
    )
    return Result(task, _task_text(task))


def _task_status(status: str) -> Any:
    def handler(ctx: Context, args: argparse.Namespace) -> Result:
        task = scenic.set_task_status(
            ctx.conn,
            ctx.require_actor(),
            args.task,
            status=status,
            completed_on=getattr(args, "completed_on", None),
            actual_minutes=getattr(args, "actual_minutes", None),
            notes=args.notes,
        )
        return Result(task, _task_text(task))

    return handler


def _task_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = scenic.list_tasks(
        ctx.conn,
        production_code=args.production,
        element_code=args.element,
        status=args.status,
        overdue_as_of=args.overdue_as_of,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Task"),
                ("production_code", "Production"),
                ("element_code", "Element"),
                ("kind", "Kind"),
                ("title", "Title"),
                ("assignee_code", "Assignee"),
                ("due_on", "Due"),
                ("status", "Status"),
            ],
        ),
    )


def _cost_add(ctx: Context, args: argparse.Namespace) -> Result:
    cost = scenic.add_cost(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.element,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        spent_on=args.spent_on,
        reference=args.reference,
        notes=args.notes,
    )
    shown = {**cost, "amount": format_cents(int(cost["amount_cents"]))}
    return Result(
        cost,
        key_values(
            shown,
            [
                ("id", "Cost"),
                ("production_code", "Production"),
                ("element_code", "Element"),
                ("kind", "Kind"),
                ("amount", "Amount"),
                ("spent_on", "Spent"),
                ("reference", "Reference"),
            ],
        ),
    )


def _cost_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = scenic.list_costs(ctx.conn, production_code=args.production, element_code=args.element)
    shown = [{**row, "amount": format_cents(int(row["amount_cents"]))} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("spent_on", "Spent"),
                ("production_code", "Production"),
                ("element_code", "Element"),
                ("kind", "Kind"),
                ("amount", "Amount"),
                ("reference", "Reference"),
            ],
        ),
    )


def _signoff_add(ctx: Context, args: argparse.Namespace) -> Result:
    signoff = scenic.add_signoff(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.element,
        kind=args.kind,
        signer_code=args.signer,
        result=args.result,
        signed_on=args.signed_on,
        expires_on=args.expires,
        notes=args.notes,
    )
    return Result(
        signoff,
        key_values(
            signoff,
            [
                ("id", "Sign-off"),
                ("production_code", "Production"),
                ("element_code", "Element"),
                ("kind", "Kind"),
                ("result", "Result"),
                ("signer_code", "Signer"),
                ("signed_on", "Signed"),
                ("expires_on", "Expires"),
            ],
        ),
    )


def _move_plan(ctx: Context, args: argparse.Namespace) -> Result:
    move = scenic.plan_move(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.element,
        kind=args.kind,
        scheduled_at=args.scheduled_at,
        from_location=args.from_location,
        to_location=args.to_location,
        crew_size=args.crew,
        notes=args.notes,
    )
    return Result(move, _move_text(move))


def _move_complete(ctx: Context, args: argparse.Namespace) -> Result:
    move = scenic.complete_move(ctx.conn, ctx.require_actor(), args.move, completed_at=args.at)
    return Result(move, _move_text(move))


def _move_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    move = scenic.cancel_move(ctx.conn, ctx.require_actor(), args.move)
    return Result(move, _move_text(move))


def _move_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = scenic.list_moves(ctx.conn, production_code=args.production, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Move"),
                ("scheduled_at", "Scheduled"),
                ("production_code", "Production"),
                ("element_code", "Element"),
                ("kind", "Kind"),
                ("to_location", "To"),
                ("crew_size", "Crew"),
                ("status", "Status"),
            ],
        ),
    )


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = scenic.production_report(ctx.conn, args.production, as_of=args.as_of)
    lines = [
        f"Scenic build for {report['production_code']} ({report['title']})"
        f" as of {report['as_of']}: {report['elements']} element(s),"
        f" tasks {report['tasks_done']}/{report['tasks']}",
        f"Estimated {format_cents(int(report['estimated_cents']))},"
        f" actual {format_cents(int(report['actual_cents']))},"
        f" variance {format_cents(int(report['variance_cents']))}",
    ]
    for status, count in sorted(report["by_status"].items()):
        lines.append(f"  {status}: {count}")
    for task in report["overdue_tasks"]:
        lines.append(
            f"Overdue task #{task['id']} ({task['element_code']}):"
            f" {task['title']} due {task['due_on']}"
        )
    for entry in report["unsigned"]:
        lines.append(f"Unsigned {entry['element_code']}: {'; '.join(entry['gaps'])}")
    return Result(report, "\n".join(lines))


def _workshop_report(ctx: Context, args: argparse.Namespace) -> Result:
    report = scenic.workshop_report(ctx.conn, args.venue)
    lines = [f"Workshops at {report['venue_code']}:"]
    for workshop in report["workshops"]:
        lines.append(
            f"  {workshop['code']} [{workshop['kind']}/{workshop['status']}]:"
            f" {workshop['in_shop']}/{workshop['bench_capacity']} benches in use"
        )
        for element in workshop["elements"]:
            lines.append(
                f"    {element['production_code']}/{element['code']}"
                f" [{element['status']}] tasks"
                f" {element['tasks_done']}/{element['tasks']}"
            )
    return Result(report, "\n".join(lines))


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    report = scenic.readiness(ctx.conn, args.production, on=args.on)
    lines = [
        f"Fit-up readiness for {report['production_code']} on {report['on']}:"
        f" {report['ready_count']} ready, {report['blocked_count']} blocked"
    ]
    for entry in report["elements"]:
        state = "ready" if entry["fit_up_ready"] else "blocked"
        detail = f" ({'; '.join(entry['gaps'])})" if entry["gaps"] else ""
        lines.append(
            f"  {entry['element_code']} [{entry['kind']}/{entry['status']}]"
            f" tasks {entry['tasks_done']}/{entry['tasks']}: {state}{detail}"
        )
    return Result(report, "\n".join(lines))


def _storage(ctx: Context, args: argparse.Namespace) -> Result:
    rows = scenic.storage_report(ctx.conn)
    return Result(
        rows,
        table(
            rows,
            [
                ("production_code", "Production"),
                ("code", "Element"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("storage_location", "Stored at"),
            ],
        ),
    )


def register(subparsers: Any) -> None:
    """Register the ``scenic`` command group."""
    group = add_group(subparsers, "scenic", "Scenic builds, workshops and sign-offs")

    workshop_add = add_command(group, "workshop-add", "Register a workshop", _workshop_add)
    workshop_add.add_argument("venue")
    workshop_add.add_argument("code")
    workshop_add.add_argument("name")
    workshop_add.add_argument("kind", choices=scenic.WORKSHOP_KINDS)
    workshop_add.add_argument("benches", type=int)

    workshop_list = add_command(group, "workshop-list", "List workshops", _workshop_list)
    workshop_list.add_argument("--venue")
    workshop_list.add_argument("--status", choices=scenic.WORKSHOP_STATUSES)

    workshop_status = add_command(
        group, "workshop-status", "Set a workshop's status", _workshop_status
    )
    workshop_status.add_argument("venue")
    workshop_status.add_argument("code")
    workshop_status.add_argument("status", choices=scenic.WORKSHOP_STATUSES)

    element_add = add_command(group, "element-add", "Register a set element", _element_add)
    element_add.add_argument("production")
    element_add.add_argument("code")
    element_add.add_argument("name")
    element_add.add_argument("kind", choices=scenic.ELEMENT_KINDS)
    element_add.add_argument("--estimate", default="0")
    element_add.add_argument("--width-mm", type=int, default=0)
    element_add.add_argument("--depth-mm", type=int, default=0)
    element_add.add_argument("--height-mm", type=int, default=0)
    element_add.add_argument("--weight-grams", type=int, default=0)
    element_add.add_argument("--fire-rating", choices=scenic.FIRE_RATINGS, default="none")
    element_add.add_argument("--notes", default="")

    element_list = add_command(group, "element-list", "List set elements", _element_list)
    element_list.add_argument("--production")
    element_list.add_argument("--status", choices=scenic.ELEMENT_STATUSES)
    element_list.add_argument("--kind", choices=scenic.ELEMENT_KINDS)

    element_show = add_command(group, "element-show", "Show one element", _element_show)
    element_show.add_argument("production")
    element_show.add_argument("code")

    element_workshop = add_command(
        group, "element-workshop", "Send an element to a workshop", _element_workshop
    )
    element_workshop.add_argument("production")
    element_workshop.add_argument("code")
    element_workshop.add_argument("venue")
    element_workshop.add_argument("workshop")

    element_status = add_command(
        group, "element-status", "Walk an element's lifecycle", _element_status
    )
    element_status.add_argument("production")
    element_status.add_argument("code")
    element_status.add_argument("status", choices=scenic.ELEMENT_STATUSES)

    task_add = add_command(group, "task-add", "Add a build task", _task_add)
    task_add.add_argument("production")
    task_add.add_argument("element")
    task_add.add_argument("kind", choices=scenic.TASK_KINDS)
    task_add.add_argument("title")
    task_add.add_argument("--assignee")
    task_add.add_argument("--planned-minutes", type=int, default=0)
    task_add.add_argument("--due")

    for name, help_text, status in (
        ("task-start", "Start a build task", "in_progress"),
        ("task-block", "Block a build task with a reason", "blocked"),
        ("task-cancel", "Cancel a build task", "cancelled"),
    ):
        command = add_command(group, name, help_text, _task_status(status))
        command.add_argument("task", type=int)
        command.add_argument("--notes", default="")

    task_done = add_command(group, "task-done", "Finish a build task", _task_status("done"))
    task_done.add_argument("task", type=int)
    task_done.add_argument("completed_on")
    task_done.add_argument("--actual-minutes", type=int)
    task_done.add_argument("--notes", default="")

    task_list = add_command(group, "task-list", "List build tasks", _task_list)
    task_list.add_argument("--production")
    task_list.add_argument("--element")
    task_list.add_argument("--status", choices=scenic.TASK_STATUSES)
    task_list.add_argument("--overdue-as-of", dest="overdue_as_of")

    cost_add = add_command(group, "cost-add", "Record actual spend", _cost_add)
    cost_add.add_argument("production")
    cost_add.add_argument("element")
    cost_add.add_argument("kind", choices=scenic.COST_KINDS)
    cost_add.add_argument("amount")
    cost_add.add_argument("spent_on")
    cost_add.add_argument("--reference", default="")
    cost_add.add_argument("--notes", default="")

    cost_list = add_command(group, "cost-list", "List recorded costs", _cost_list)
    cost_list.add_argument("--production")
    cost_list.add_argument("--element")

    signoff_add = add_command(group, "signoff-add", "Record a safety sign-off", _signoff_add)
    signoff_add.add_argument("production")
    signoff_add.add_argument("element")
    signoff_add.add_argument("kind", choices=scenic.SIGNOFF_KINDS)
    signoff_add.add_argument("signer")
    signoff_add.add_argument("result", choices=scenic.SIGNOFF_RESULTS)
    signoff_add.add_argument("signed_on")
    signoff_add.add_argument("--expires")
    signoff_add.add_argument("--notes", default="")

    move_plan = add_command(group, "move-plan", "Plan a fit-up/strike/store move", _move_plan)
    move_plan.add_argument("production")
    move_plan.add_argument("element")
    move_plan.add_argument("kind", choices=scenic.MOVE_KINDS)
    move_plan.add_argument("scheduled_at")
    move_plan.add_argument("--from-location", default="")
    move_plan.add_argument("--to-location", default="")
    move_plan.add_argument("--crew", type=int, default=1)
    move_plan.add_argument("--notes", default="")

    move_complete = add_command(group, "move-complete", "Complete a move", _move_complete)
    move_complete.add_argument("move", type=int)
    move_complete.add_argument("at")

    move_cancel = add_command(group, "move-cancel", "Cancel a planned move", _move_cancel)
    move_cancel.add_argument("move", type=int)

    move_list = add_command(group, "move-list", "List moves", _move_list)
    move_list.add_argument("--production")
    move_list.add_argument("--status", choices=scenic.MOVE_STATUSES)

    report = add_command(group, "report", "A production's build report", _report)
    report.add_argument("production")
    report.add_argument("as_of")

    workshop_report = add_command(
        group, "workshop-report", "Bench load at a venue", _workshop_report
    )
    workshop_report.add_argument("venue")

    readiness = add_command(group, "readiness", "Fit-up readiness", _readiness)
    readiness.add_argument("production")
    readiness.add_argument("on")

    add_command(group, "storage", "Where struck/stored elements sit", _storage)
