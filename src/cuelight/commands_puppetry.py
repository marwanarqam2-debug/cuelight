"""CLI commands for the puppetry department."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import puppetry
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``puppetry`` command group."""
    group = add_group(subparsers, "puppetry", "Puppetry department")

    puppet = add_command(group, "puppet-add", "Register a puppet", _puppet_add)
    puppet.add_argument("code")
    puppet.add_argument("name")
    puppet.add_argument("kind", choices=puppetry.PUPPET_KINDS)
    puppet.add_argument("--production")
    puppet.add_argument("--builder")
    puppet.add_argument("--operators-required", type=int, default=1)
    puppet.add_argument("--weight-grams", type=int, default=0)
    puppet.add_argument("--value", default="0")
    puppet.add_argument("--inspection-interval-days", type=int, default=90)
    puppet.add_argument("--last-inspected-on")
    puppet.add_argument("--notes", default="")

    puppets = add_command(group, "puppets", "List puppets", _puppet_list)
    puppets.add_argument("--production")
    puppets.add_argument("--kind", choices=puppetry.PUPPET_KINDS)
    puppets.add_argument("--status", choices=puppetry.PUPPET_STATUSES)

    puppet_show = add_command(group, "puppet-show", "Show one puppet", _puppet_show)
    puppet_show.add_argument("code")

    ready = add_command(group, "puppet-ready", "Mark a puppet ready (gate)", _puppet_ready)
    ready.add_argument("code")
    ready.add_argument("as_of")

    repair = add_command(group, "puppet-repair", "Send a puppet to repair", _puppet_repair)
    repair.add_argument("code")

    retire = add_command(group, "puppet-retire", "Retire a puppet", _puppet_retire)
    retire.add_argument("code")

    operator = add_command(group, "operator-add", "Attach an operator", _operator_add)
    operator.add_argument("puppet")
    operator.add_argument("person")
    operator.add_argument("role", choices=puppetry.OPERATOR_ROLES)
    operator.add_argument("--trained-on")
    operator.add_argument("--certified", action="store_true")
    operator.add_argument("--notes", default="")

    operators = add_command(group, "operators", "List operators", _operator_list)
    operators.add_argument("--puppet")
    operators.add_argument("--person")
    operators.add_argument("--role", choices=puppetry.OPERATOR_ROLES)
    operators.add_argument("--certified", action="store_true", default=None)

    certify = add_command(group, "operator-certify", "Certify an operator", _operator_certify)
    certify.add_argument("puppet")
    certify.add_argument("person")
    certify.add_argument("role", choices=puppetry.OPERATOR_ROLES)
    certify.add_argument("--trained-on")

    control = add_command(group, "control-add", "Register a control", _control_add)
    control.add_argument("puppet")
    control.add_argument("name")
    control.add_argument("kind", choices=puppetry.CONTROL_KINDS)
    control.add_argument("--status", choices=puppetry.CONTROL_STATUSES, default="ok")
    control.add_argument("--notes", default="")

    controls = add_command(group, "controls", "List controls", _control_list)
    controls.add_argument("--puppet")
    controls.add_argument("--status", choices=puppetry.CONTROL_STATUSES)
    controls.add_argument("--kind", choices=puppetry.CONTROL_KINDS)

    control_status = add_command(
        group, "control-status", "Record a control's state", _control_status
    )
    control_status.add_argument("puppet")
    control_status.add_argument("name")
    control_status.add_argument("status", choices=puppetry.CONTROL_STATUSES)

    assignment = add_command(
        group, "assignment-add", "Plan a puppet into a performance", _assignment_add
    )
    assignment.add_argument("code")
    assignment.add_argument("puppet")
    assignment.add_argument("performance", type=int)
    assignment.add_argument("--lead")
    assignment.add_argument("--notes", default="")

    assignments = add_command(group, "assignments", "List assignments", _assignment_list)
    assignments.add_argument("--puppet")
    assignments.add_argument("--performance", type=int)
    assignments.add_argument("--status", choices=puppetry.ASSIGNMENT_STATUSES)
    assignments.add_argument("--lead")

    confirm = add_command(group, "assignment-confirm", "Confirm an assignment", _assignment_confirm)
    confirm.add_argument("code")
    confirm.add_argument("--lead")

    assignment_cancel = add_command(
        group, "assignment-cancel", "Cancel an assignment", _assignment_cancel
    )
    assignment_cancel.add_argument("code")

    performed = add_command(
        group,
        "assignment-performed",
        "Mark an assignment performed",
        _assignment_performed,
    )
    performed.add_argument("code")

    maintenance = add_command(group, "maintenance-add", "Schedule maintenance", _maintenance_add)
    maintenance.add_argument("code")
    maintenance.add_argument("puppet")
    maintenance.add_argument("kind", choices=puppetry.MAINTENANCE_KINDS)
    maintenance.add_argument("scheduled_on")
    maintenance.add_argument("--technician")
    maintenance.add_argument("--cost", default="0")
    maintenance.add_argument("--notes", default="")

    maintenance_list = add_command(group, "maintenance", "List maintenance", _maintenance_list)
    maintenance_list.add_argument("--puppet")
    maintenance_list.add_argument("--status", choices=puppetry.MAINTENANCE_STATUSES)
    maintenance_list.add_argument("--kind", choices=puppetry.MAINTENANCE_KINDS)

    maintenance_start = add_command(
        group, "maintenance-start", "Start maintenance", _maintenance_start
    )
    maintenance_start.add_argument("code")
    maintenance_start.add_argument("started_on")

    maintenance_complete = add_command(
        group, "maintenance-complete", "Complete maintenance", _maintenance_complete
    )
    maintenance_complete.add_argument("code")
    maintenance_complete.add_argument("completed_on")
    maintenance_complete.add_argument("--cost")

    maintenance_cancel = add_command(
        group, "maintenance-cancel", "Cancel maintenance", _maintenance_cancel
    )
    maintenance_cancel.add_argument("code")

    rehearsal = add_command(group, "rehearsal-add", "Book a rehearsal", _rehearsal_add)
    rehearsal.add_argument("code")
    rehearsal.add_argument("puppet")
    rehearsal.add_argument("starts_at")
    rehearsal.add_argument("ends_at")
    rehearsal.add_argument("room")
    rehearsal.add_argument("--focus", choices=puppetry.REHEARSAL_FOCUSES, default="manipulation")
    rehearsal.add_argument("--notes", default="")

    rehearsals = add_command(group, "rehearsals", "List rehearsals", _rehearsal_list)
    rehearsals.add_argument("--puppet")
    rehearsals.add_argument("--status", choices=puppetry.REHEARSAL_STATUSES)
    rehearsals.add_argument("--room")

    attendee = add_command(
        group, "rehearsal-attendee-add", "Add a rehearsal attendee", _attendee_add
    )
    attendee.add_argument("rehearsal")
    attendee.add_argument("person")
    attendee.add_argument("--notes", default="")

    rehearsal_complete = add_command(
        group, "rehearsal-complete", "Complete a rehearsal", _rehearsal_complete
    )
    rehearsal_complete.add_argument("code")

    rehearsal_cancel = add_command(
        group, "rehearsal-cancel", "Cancel a rehearsal", _rehearsal_cancel
    )
    rehearsal_cancel.add_argument("code")
    rehearsal_cancel.add_argument("reason")

    damage = add_command(group, "damage-add", "Report damage", _damage_add)
    damage.add_argument("code")
    damage.add_argument("puppet")
    damage.add_argument("reported_by")
    damage.add_argument("severity", choices=puppetry.DAMAGE_SEVERITIES)
    damage.add_argument("description")
    damage.add_argument("--performance", type=int)
    damage.add_argument("--cost", default="0")
    damage.add_argument("--notes", default="")

    damage_list = add_command(group, "damage", "List damage reports", _damage_list)
    damage_list.add_argument("--puppet")
    damage_list.add_argument("--status", choices=puppetry.DAMAGE_STATUSES)
    damage_list.add_argument("--severity", choices=puppetry.DAMAGE_SEVERITIES)

    damage_repair = add_command(group, "damage-repair", "Mark damage repaired", _damage_repair)
    damage_repair.add_argument("code")
    damage_repair.add_argument("resolved_on")
    damage_repair.add_argument("--cost")

    damage_write_off = add_command(
        group,
        "damage-write-off",
        "Write damage off (retires puppet)",
        _damage_write_off,
    )
    damage_write_off.add_argument("code")
    damage_write_off.add_argument("resolved_on")
    damage_write_off.add_argument("--cost")

    transport = add_command(group, "transport-add", "Plan a transport", _transport_add)
    transport.add_argument("code")
    transport.add_argument("puppet")
    transport.add_argument("from_location")
    transport.add_argument("to_location")
    transport.add_argument("departs_at")
    transport.add_argument("arrives_at")
    transport.add_argument("--crate")
    transport.add_argument("--condition-out", choices=puppetry.TRANSPORT_CONDITIONS, default="good")
    transport.add_argument("--notes", default="")

    transports = add_command(group, "transports", "List transports", _transport_list)
    transports.add_argument("--puppet")
    transports.add_argument("--status", choices=puppetry.TRANSPORT_STATUSES)

    depart = add_command(group, "transport-depart", "Depart a transport", _transport_depart)
    depart.add_argument("code")

    arrive = add_command(group, "transport-arrive", "Arrive a transport", _transport_arrive)
    arrive.add_argument("code")
    arrive.add_argument("condition_in", choices=puppetry.TRANSPORT_CONDITIONS)

    transport_cancel = add_command(
        group, "transport-cancel", "Cancel a transport", _transport_cancel
    )
    transport_cancel.add_argument("code")

    readiness = add_command(group, "readiness", "Readiness for one performance", _readiness)
    readiness.add_argument("performance", type=int)

    inspection = add_command(
        group, "inspection-report", "Inspection due/overdue report", _inspection_report
    )
    inspection.add_argument("as_of")
    inspection.add_argument("--within-days", type=int, default=14)

    digest = add_command(group, "digest", "Puppetry digest", _digest)
    digest.add_argument("as_of")


def _puppet_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"value_cents": "value", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Puppet"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("production_code", "Production"),
            ("builder_code", "Builder"),
            ("operators_required", "Ops req"),
            ("certified_operators", "Cert ops"),
            ("certified_leads", "Cert leads"),
            ("value", "Value"),
            ("maint_cost", "Maint spend"),
            ("inspection_due_on", "Insp due"),
            ("open_damage_count", "Open dmg"),
            ("status", "Status"),
        ],
    )


def _puppet_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_puppet(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        production_code=args.production,
        builder_code=args.builder,
        operators_required=args.operators_required,
        weight_grams=args.weight_grams,
        value_cents=parse_cents(args.value, "value"),
        inspection_interval_days=args.inspection_interval_days,
        last_inspected_on=args.last_inspected_on,
        notes=args.notes,
    )
    return Result(
        data,
        f"Puppet {data['code']} ({data['name']}, {data['kind']}) registered in build;"
        f" value {format_cents(int(data['value_cents']))}.",
    )


def _puppet_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_puppets(
        ctx.conn, production_code=args.production, kind=args.kind, status=args.status
    )
    return Result(rows, _puppet_table(rows))


def _puppet_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.get_puppet(ctx.conn, args.code)
    lines = [_puppet_table([data])]
    if data["operators"]:
        lines += ["", _operator_table(data["operators"])]
    if data["controls"]:
        lines += ["", _control_table(data["controls"])]
    by_kind = ", ".join(
        f"{kind} {format_cents(int(cents))}"
        for kind, cents in data["maintenance_by_kind_cents"].items()
        if cents
    )
    lines.append(
        f"Maintenance spend {format_cents(int(data['maintenance_cost_cents']))}"
        + (f" ({by_kind})" if by_kind else "")
        + f"; broken: {', '.join(data['broken_controls']) or 'none'}"
        + f"; worn: {', '.join(data['worn_controls']) or 'none'}."
    )
    return Result(data, "\n".join(lines))


def _puppet_ready(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.mark_ready(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Puppet {data['code']} is ready as of {args.as_of}.")


def _puppet_repair(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.mark_repair(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Puppet {data['code']} is in repair.")


def _puppet_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.retire_puppet(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Puppet {data['code']} retired.")


def _operator_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("puppet_code", "Puppet"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("role", "Role"),
            ("trained_on", "Trained"),
            ("certified", "Certified"),
        ],
    )


def _operator_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_operator(
        ctx.conn,
        ctx.require_actor(),
        puppet_code=args.puppet,
        person_code=args.person,
        role=args.role,
        trained_on=args.trained_on,
        certified=args.certified,
        notes=args.notes,
    )
    return Result(
        data,
        f"{data['person_code']} attached to {data['puppet_code']} as {data['role']}"
        + (" (certified)." if data["certified"] else "."),
    )


def _operator_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_operators(
        ctx.conn,
        puppet_code=args.puppet,
        person_code=args.person,
        role=args.role,
        certified=True if args.certified else None,
    )
    return Result(rows, _operator_table(rows))


def _operator_certify(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.certify_operator(
        ctx.conn,
        ctx.require_actor(),
        args.puppet,
        args.person,
        args.role,
        trained_on=args.trained_on,
    )
    return Result(
        data,
        f"{data['person_code']} certified as {data['role']} on {data['puppet_code']}"
        f" (trained {data['trained_on']}).",
    )


def _control_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("puppet_code", "Puppet"),
            ("name", "Control"),
            ("kind", "Kind"),
            ("status", "Status"),
        ],
    )


def _control_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_control(
        ctx.conn,
        ctx.require_actor(),
        puppet_code=args.puppet,
        name=args.name,
        kind=args.kind,
        status=args.status,
        notes=args.notes,
    )
    return Result(
        data,
        f"Control {data['name']} ({data['kind']}) on {data['puppet_code']}: {data['status']}.",
    )


def _control_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_controls(
        ctx.conn, puppet_code=args.puppet, status=args.status, kind=args.kind
    )
    return Result(rows, _control_table(rows))


def _control_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.set_control_status(
        ctx.conn, ctx.require_actor(), args.puppet, args.name, args.status
    )
    return Result(
        data,
        f"Control {data['name']} on {data['puppet_code']} is now {data['status']}.",
    )


def _assignment_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Assignment"),
            ("puppet_code", "Puppet"),
            ("production_code", "Production"),
            ("performance_id", "Perf"),
            ("window_starts_at", "Curtain"),
            ("window_ends_at", "Window ends"),
            ("lead_operator_code", "Lead"),
            ("status", "Status"),
        ],
    )


def _assignment_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_assignment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        puppet_code=args.puppet,
        performance_id=args.performance,
        lead_operator_code=args.lead,
        notes=args.notes,
    )
    return Result(
        data,
        f"Assignment {data['code']}: {data['puppet_code']} planned for"
        f" {data['production_code']} performance #{data['performance_id']}"
        f" at {data['window_starts_at']}.",
    )


def _assignment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_assignments(
        ctx.conn,
        puppet_code=args.puppet,
        performance_id=args.performance,
        status=args.status,
        lead_operator_code=args.lead,
    )
    return Result(rows, _assignment_table(rows))


def _assignment_confirm(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.confirm_assignment(
        ctx.conn, ctx.require_actor(), args.code, lead_operator_code=args.lead
    )
    return Result(
        data,
        f"Assignment {data['code']} confirmed: {data['puppet_code']} led by"
        f" {data['lead_operator_code']}.",
    )


def _assignment_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.cancel_assignment(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Assignment {data['code']} cancelled.")


def _assignment_performed(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.mark_assignment_performed(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Assignment {data['code']} marked performed.")


def _maintenance_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"cost_cents": "cost"}),
        [
            ("code", "Job"),
            ("puppet_code", "Puppet"),
            ("kind", "Kind"),
            ("technician_code", "Technician"),
            ("scheduled_on", "Scheduled"),
            ("started_on", "Started"),
            ("completed_on", "Completed"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )


def _maintenance_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_maintenance(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        puppet_code=args.puppet,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        technician_code=args.technician,
        cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Maintenance {data['code']} ({data['kind']}) on {data['puppet_code']}"
        f" scheduled {data['scheduled_on']}, estimate"
        f" {format_cents(int(data['cost_cents']))}.",
    )


def _maintenance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_maintenance(
        ctx.conn, puppet_code=args.puppet, status=args.status, kind=args.kind
    )
    return Result(rows, _maintenance_table(rows))


def _maintenance_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.start_maintenance(
        ctx.conn, ctx.require_actor(), args.code, started_on=args.started_on
    )
    return Result(data, f"Maintenance {data['code']} started {data['started_on']}.")


def _maintenance_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.complete_maintenance(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        completed_on=args.completed_on,
        cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    return Result(
        data,
        f"Maintenance {data['code']} completed {data['completed_on']} at"
        f" {format_cents(int(data['cost_cents']))}.",
    )


def _maintenance_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.cancel_maintenance(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Maintenance {data['code']} cancelled.")


def _rehearsal_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Rehearsal"),
            ("puppet_code", "Puppet"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("room", "Room"),
            ("focus", "Focus"),
            ("attendee_count", "Attendees"),
            ("status", "Status"),
        ],
    )


def _rehearsal_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_rehearsal(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        puppet_code=args.puppet,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        room=args.room,
        focus=args.focus,
        notes=args.notes,
    )
    return Result(
        data,
        f"Rehearsal {data['code']}: {data['puppet_code']} in {data['room']}"
        f" {data['starts_at']} to {data['ends_at']} ({data['focus']}).",
    )


def _rehearsal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_rehearsals(
        ctx.conn, puppet_code=args.puppet, status=args.status, room=args.room
    )
    return Result(rows, _rehearsal_table(rows))


def _attendee_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_rehearsal_attendee(
        ctx.conn, ctx.require_actor(), args.rehearsal, args.person, notes=args.notes
    )
    return Result(
        data,
        f"{args.person.upper()} added to rehearsal {data['code']}"
        f" ({data['attendee_count']} attendee(s)).",
    )


def _rehearsal_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.complete_rehearsal(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Rehearsal {data['code']} completed.")


def _rehearsal_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.cancel_rehearsal(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Rehearsal {data['code']} cancelled.")


def _damage_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"repair_cost_cents": "repair_cost"}),
        [
            ("code", "Damage"),
            ("puppet_code", "Puppet"),
            ("severity", "Severity"),
            ("reported_by", "Reported by"),
            ("description", "Description"),
            ("repair_cost", "Repair cost"),
            ("resolved_on", "Resolved"),
            ("status", "Status"),
        ],
    )


def _damage_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_damage(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        puppet_code=args.puppet,
        reported_by=args.reported_by,
        severity=args.severity,
        description=args.description,
        performance_id=args.performance,
        repair_cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Damage {data['code']} ({data['severity']}) reported on"
        f" {data['puppet_code']} by {data['reported_by']}.",
    )


def _damage_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_damage(
        ctx.conn, puppet_code=args.puppet, status=args.status, severity=args.severity
    )
    return Result(rows, _damage_table(rows))


def _damage_repair(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.repair_damage(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        resolved_on=args.resolved_on,
        repair_cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    return Result(
        data,
        f"Damage {data['code']} repaired {data['resolved_on']} at"
        f" {format_cents(int(data['repair_cost_cents']))}.",
    )


def _damage_write_off(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.write_off_damage(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        resolved_on=args.resolved_on,
        repair_cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    return Result(
        data,
        f"Damage {data['code']} written off; puppet {data['puppet_code']} retired.",
    )


def _transport_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Transport"),
            ("puppet_code", "Puppet"),
            ("from_location", "From"),
            ("to_location", "To"),
            ("crate_code", "Crate"),
            ("departs_at", "Departs"),
            ("arrives_at", "Arrives"),
            ("condition_out", "Out"),
            ("condition_in", "In"),
            ("status", "Status"),
        ],
    )


def _transport_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.add_transport(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        puppet_code=args.puppet,
        from_location=args.from_location,
        to_location=args.to_location,
        departs_at=args.departs_at,
        arrives_at=args.arrives_at,
        crate_code=args.crate or "",
        condition_out=args.condition_out,
        notes=args.notes,
    )
    return Result(
        data,
        f"Transport {data['code']}: {data['puppet_code']} {data['from_location']}"
        f" to {data['to_location']}, departs {data['departs_at']}.",
    )


def _transport_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = puppetry.list_transports(ctx.conn, puppet_code=args.puppet, status=args.status)
    return Result(rows, _transport_table(rows))


def _transport_depart(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.depart_transport(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Transport {data['code']} departed with {data['puppet_code']}.")


def _transport_arrive(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.arrive_transport(
        ctx.conn, ctx.require_actor(), args.code, condition_in=args.condition_in
    )
    text = (
        f"Transport {data['code']} arrived; {data['puppet_code']}"
        f" condition in: {data['condition_in']}."
    )
    if data["damage_code"]:
        text += (
            f" Damage report {data['damage_code']} opened;" f" puppet is {data['puppet_status']}."
        )
    return Result(data, text)


def _transport_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.cancel_transport(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Transport {data['code']} cancelled.")


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.readiness(ctx.conn, args.performance)
    rows = [
        {
            **entry,
            "blocker_text": "; ".join(b["message"] for b in entry["blockers"]) or "-",
            "warning_text": "; ".join(w["message"] for w in entry["warnings"]) or "-",
        }
        for entry in data["assignments"]
    ]
    lines = [
        f"Puppetry readiness for {data['production_code']} performance"
        f" #{data['performance_id']} at {data['starts_at']} ({data['performance_status']})",
        table(
            rows,
            [
                ("assignment_code", "Assignment"),
                ("puppet_code", "Puppet"),
                ("puppet_status", "Puppet state"),
                ("lead_operator_code", "Lead"),
                ("ready", "Ready"),
                ("blocker_text", "Blockers"),
                ("warning_text", "Warnings"),
            ],
        ),
        f"{data['assigned_count']} assigned, {data['blocked_count']} blocked,"
        f" {data['warning_count']} warning(s); overall"
        f" {'READY' if data['ready'] else 'NOT READY'}.",
    ]
    return Result(data, "\n".join(lines), exit_code=0 if data["ready"] else 1)


def _inspection_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.inspection_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = [{**row, "state": "overdue"} for row in data["overdue"]] + [
        {**row, "state": "due soon"} for row in data["due_soon"]
    ]
    text = table(
        rows,
        [
            ("puppet_code", "Puppet"),
            ("status", "State"),
            ("last_inspected_on", "Last inspected"),
            ("due_on", "Due"),
            ("days_overdue", "Days overdue"),
            ("days_until_due", "Days left"),
            ("state", "Inspection"),
        ],
    )
    text += (
        f"\n{data['overdue_count']} overdue, {data['due_soon_count']} due within"
        f" {data['within_days']} day(s) of {data['as_of']}."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = puppetry.digest(ctx.conn, as_of=args.as_of)
    counts = data["puppet_counts"]
    damage = data["open_damage_by_severity"]
    lines = [
        f"Fleet: {counts['in_build']} in build, {counts['ready']} ready,"
        f" {counts['in_repair']} in repair, {counts['retired']} retired;"
        f" live value {format_cents(int(data['total_value_cents']))},"
        f" in repair {format_cents(int(data['value_in_repair_cents']))}.",
        f"Maintenance spend {format_cents(int(data['maintenance_spend_cents']))};"
        f" open damage {damage['minor']} minor, {damage['major']} major,"
        f" {damage['critical']} critical.",
        f"Inspections: {data['overdue_inspection_count']} overdue,"
        f" {data['due_soon_inspection_count']} due soon."
        f" {data['upcoming_transport_count']} transport(s) in the next 14 days;"
        f" {data['unconfirmed_count']} unconfirmed assignment(s) in the next 7 days;"
        f" {data['confirmed_at_risk_count']} confirmed assignment(s) at risk.",
    ]
    if data["upcoming_transports"]:
        lines += ["", _transport_table(data["upcoming_transports"])]
    if data["confirmed_at_risk"]:
        lines += ["", _assignment_table(data["confirmed_at_risk"])]
        for entry in data["confirmed_at_risk"]:
            lines.append(f"At risk {entry['code']}: {'; '.join(entry['risk_reasons'])}.")
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)
