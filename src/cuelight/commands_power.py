"""CLI commands for temporary electrical power distribution."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import power
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def _equipment_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--generator")
    parser.add_argument("--board")
    parser.add_argument("--cable")


def register(subparsers: Any) -> None:
    """Register the ``power`` command group."""
    group = add_group(subparsers, "power", "Temporary electrical power distribution")

    generator = add_command(group, "generator-add", "Register a generator", _generator_add)
    generator.add_argument("code")
    generator.add_argument("name")
    generator.add_argument("kva_x10", type=int)
    generator.add_argument("--fuel-type", choices=power.FUEL_TYPES, default="diesel")
    generator.add_argument("--reserve-percent", type=int, default=20)
    generator.add_argument("--tank-litres-x10", type=int, default=0)
    generator.add_argument("--fuel-litres-x10", type=int, default=0)
    generator.add_argument("--purchase-cost", default="0")
    generator.add_argument("--notes", default="")

    generators = add_command(group, "generators", "List generators", _generator_list)
    generators.add_argument("--status", choices=power.EQUIPMENT_STATUSES)
    generators.add_argument("--fuel-type", choices=power.FUEL_TYPES)

    generator_show = add_command(group, "generator-show", "Show one generator", _generator_show)
    generator_show.add_argument("code")

    generator_retire = add_command(
        group, "generator-retire", "Retire a generator", _generator_retire
    )
    generator_retire.add_argument("code")

    board = add_command(group, "board-add", "Register a distribution board", _board_add)
    board.add_argument("code")
    board.add_argument("name")
    board.add_argument("rating_amps", type=int)
    board.add_argument("--generator")
    board.add_argument("--purchase-cost", default="0")
    board.add_argument("--notes", default="")

    boards = add_command(group, "boards", "List boards", _board_list)
    boards.add_argument("--status", choices=power.EQUIPMENT_STATUSES)
    boards.add_argument("--generator")
    boards.add_argument("--mains-only", action="store_true")

    board_show = add_command(group, "board-show", "Show one board", _board_show)
    board_show.add_argument("code")

    board_retire = add_command(group, "board-retire", "Retire a board", _board_retire)
    board_retire.add_argument("code")

    cable = add_command(group, "cable-add", "Register a cable run", _cable_add)
    cable.add_argument("code")
    cable.add_argument("name")
    cable.add_argument("length_m_x10", type=int)
    cable.add_argument("cross_section_mm2_x10", type=int)
    cable.add_argument("--purchase-cost", default="0")
    cable.add_argument("--notes", default="")

    cables = add_command(group, "cables", "List cables", _cable_list)
    cables.add_argument("--status", choices=power.EQUIPMENT_STATUSES)
    cables.add_argument("--cross-section-mm2-x10", type=int)

    cable_show = add_command(group, "cable-show", "Show one cable", _cable_show)
    cable_show.add_argument("code")

    cable_retire = add_command(group, "cable-retire", "Retire a cable", _cable_retire)
    cable_retire.add_argument("code")

    circuit = add_command(group, "circuit-add", "Add a circuit to a board", _circuit_add)
    circuit.add_argument("code")
    circuit.add_argument("board")
    circuit.add_argument("name")
    circuit.add_argument("breaker_amps", type=int)
    circuit.add_argument("--phase", choices=power.PHASES, default="L1")
    circuit.add_argument("--cable")
    circuit.add_argument("--notes", default="")

    circuits = add_command(group, "circuits", "List circuits", _circuit_list)
    circuits.add_argument("--board")
    circuits.add_argument("--phase", choices=power.PHASES)
    circuits.add_argument("--cable")

    plan = add_command(group, "plan-add", "Open a power plan", _plan_add)
    plan.add_argument("code")
    plan.add_argument("production")
    plan.add_argument("title")
    plan.add_argument("planner")
    plan.add_argument("--notes", default="")

    plans = add_command(group, "plans", "List power plans", _plan_list)
    plans.add_argument("--production")
    plans.add_argument("--status", choices=power.PLAN_STATUSES)

    plan_show = add_command(group, "plan-show", "Show one power plan", _plan_show)
    plan_show.add_argument("code")

    assess = add_command(group, "plan-assess", "Assess a power plan", _plan_assess)
    assess.add_argument("code")
    assess.add_argument("as_of")

    approve = add_command(group, "plan-approve", "Approve a power plan (gate)", _plan_approve)
    approve.add_argument("code")
    approve.add_argument("as_of")
    approve.add_argument("--approver")

    plan_retire = add_command(group, "plan-retire", "Retire a power plan", _plan_retire)
    plan_retire.add_argument("code")

    load = add_command(group, "load-add", "Add a load to a plan", _load_add)
    load.add_argument("code")
    load.add_argument("plan")
    load.add_argument("circuit")
    load.add_argument("description")
    load.add_argument("watts", type=int)
    load.add_argument("--pf-x100", type=int, default=100)
    load.add_argument("--quantity", type=int, default=1)
    load.add_argument("--priority", choices=power.LOAD_PRIORITIES, default="important")
    load.add_argument("--performance", type=int)
    load.add_argument("--notes", default="")

    loads = add_command(group, "loads", "List loads", _load_list)
    loads.add_argument("--plan")
    loads.add_argument("--circuit")
    loads.add_argument("--priority", choices=power.LOAD_PRIORITIES)
    loads.add_argument("--performance", type=int)

    inspection = add_command(
        group, "inspection-add", "Record an equipment inspection", _inspection_add
    )
    inspection.add_argument("code")
    inspection.add_argument("tested_on")
    inspection.add_argument("expires_on")
    inspection.add_argument("result", choices=power.INSPECTION_RESULTS)
    inspection.add_argument("tester")
    inspection.add_argument("--kind", choices=power.INSPECTION_KINDS, default="pat")
    _equipment_options(inspection)
    inspection.add_argument("--notes", default="")

    inspections = add_command(group, "inspections", "List inspections", _inspection_list)
    _equipment_options(inspections)
    inspections.add_argument("--result", choices=power.INSPECTION_RESULTS)

    test = add_command(group, "test-add", "Record an earth or RCD test", _test_add)
    test.add_argument("code")
    test.add_argument("board")
    test.add_argument("kind", choices=power.TEST_KINDS)
    test.add_argument("tested_on")
    test.add_argument("expires_on")
    test.add_argument("tester")
    test.add_argument("--rcd-trip-ms", type=int)
    test.add_argument("--rcd-trip-ma", type=int)
    test.add_argument("--earth-ohms-x100", type=int)
    test.add_argument("--notes", default="")

    tests = add_command(group, "tests", "List earth/RCD tests", _test_list)
    tests.add_argument("--board")
    tests.add_argument("--kind", choices=power.TEST_KINDS)

    fuel = add_command(group, "fuel-add", "Log a refuel", _fuel_add)
    fuel.add_argument("code")
    fuel.add_argument("generator")
    fuel.add_argument("logged_on")
    fuel.add_argument("litres_x10", type=int)
    fuel.add_argument("--cost", default="0")
    fuel.add_argument("--hours-run-x10", type=int, default=0)
    fuel.add_argument("--performance", type=int)
    fuel.add_argument("--notes", default="")

    fuel_list = add_command(group, "fuel", "List fuel logs", _fuel_list)
    fuel_list.add_argument("--generator")
    fuel_list.add_argument("--performance", type=int)

    check = add_command(group, "check-add", "Record a pre-show check", _check_add)
    check.add_argument("code")
    check.add_argument("plan")
    check.add_argument("kind", choices=power.CHECK_KINDS)
    check.add_argument("result", choices=power.CHECK_RESULTS)
    check.add_argument("checked_at")
    check.add_argument("checked_by")
    check.add_argument("--performance", type=int)
    check.add_argument("--notes", default="")

    checks = add_command(group, "checks", "List checks", _check_list)
    checks.add_argument("--plan")
    checks.add_argument("--performance", type=int)
    checks.add_argument("--kind", choices=power.CHECK_KINDS)
    checks.add_argument("--result", choices=power.CHECK_RESULTS)

    incident = add_command(group, "incident-add", "Report an incident", _incident_add)
    incident.add_argument("code")
    incident.add_argument("reported_by")
    incident.add_argument("severity", choices=power.INCIDENT_SEVERITIES)
    incident.add_argument("description")
    incident.add_argument("--plan")
    _equipment_options(incident)
    incident.add_argument("--notes", default="")

    incidents = add_command(group, "incidents", "List incidents", _incident_list)
    incidents.add_argument("--plan")
    _equipment_options(incidents)
    incidents.add_argument("--status", choices=power.INCIDENT_STATUSES)
    incidents.add_argument("--severity", choices=power.INCIDENT_SEVERITIES)

    review = add_command(
        group, "incident-review", "Move an incident under review", _incident_review
    )
    review.add_argument("code")

    resolve = add_command(group, "incident-resolve", "Resolve an incident", _incident_resolve)
    resolve.add_argument("code")
    resolve.add_argument("resolution")
    resolve.add_argument("--resolved-by")

    maintenance = add_command(group, "maintenance-add", "Schedule maintenance", _maintenance_add)
    maintenance.add_argument("code")
    maintenance.add_argument("kind", choices=power.MAINTENANCE_KINDS)
    maintenance.add_argument("scheduled_on")
    _equipment_options(maintenance)
    maintenance.add_argument("--cost", default="0")
    maintenance.add_argument("--technician", default="")
    maintenance.add_argument("--notes", default="")

    maintenance_list = add_command(group, "maintenance", "List maintenance", _maintenance_list)
    _equipment_options(maintenance_list)
    maintenance_list.add_argument("--status", choices=power.MAINTENANCE_STATUSES)
    maintenance_list.add_argument("--kind", choices=power.MAINTENANCE_KINDS)

    maintenance_start = add_command(
        group, "maintenance-start", "Start maintenance", _maintenance_start
    )
    maintenance_start.add_argument("code")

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

    hire = add_command(group, "hire-add", "Book an equipment hire", _hire_add)
    hire.add_argument("code")
    hire.add_argument("hirer")
    hire.add_argument("starts_on")
    hire.add_argument("ends_on")
    _equipment_options(hire)
    hire.add_argument("--fee", default="0")
    hire.add_argument("--deposit", default="0")
    hire.add_argument("--condition-out", choices=power.HIRE_CONDITIONS, default="good")
    hire.add_argument("--notes", default="")

    hires = add_command(group, "hires", "List hires", _hire_list)
    _equipment_options(hires)
    hires.add_argument("--status", choices=power.HIRE_STATUSES)

    hire_out = add_command(group, "hire-out", "Send a hire out", _hire_out)
    hire_out.add_argument("code")

    hire_return = add_command(group, "hire-return", "Take a hire back", _hire_return)
    hire_return.add_argument("code")
    hire_return.add_argument("condition_in", choices=power.HIRE_CONDITIONS)

    hire_cancel = add_command(group, "hire-cancel", "Cancel a hire", _hire_cancel)
    hire_cancel.add_argument("code")

    readiness = add_command(group, "readiness", "Approval gate for one plan", _readiness)
    readiness.add_argument("plan")
    readiness.add_argument("as_of")

    performance = add_command(
        group,
        "performance-readiness",
        "Readiness for one performance",
        _performance_readiness,
    )
    performance.add_argument("plan")
    performance.add_argument("performance", type=int)

    schedule = add_command(group, "load-schedule", "Load schedule", _load_schedule)
    schedule.add_argument("--board")
    schedule.add_argument("--generator")
    schedule.add_argument("--plan")

    shed = add_command(group, "shed-plan", "Load-shed plan", _shed_plan)
    shed.add_argument("plan")
    shed.add_argument("--target-kva-x10", type=int)

    fuel_report = add_command(group, "fuel-report", "Fuel report", _fuel_report)
    fuel_report.add_argument("--generator")

    inspection_report = add_command(
        group, "inspection-report", "Inspection expiry report", _inspection_report
    )
    inspection_report.add_argument("as_of")
    inspection_report.add_argument("--within-days", type=int, default=30)

    digest = add_command(group, "digest", "Power digest", _digest)
    digest.add_argument("as_of")


def _generator_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Generator"),
            ("name", "Name"),
            ("kva_x10", "kVA x10"),
            ("usable_kva_x10", "Usable x10"),
            ("fuel_type", "Fuel"),
            ("reserve_percent", "Reserve %"),
            ("fuel_litres_x10", "Fuel x0.1L"),
            ("tank_litres_x10", "Tank x0.1L"),
            ("low_fuel", "Low fuel"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("open_incident_count", "Open inc"),
            ("status", "Status"),
        ],
    )


def _generator_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_generator(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kva_x10=args.kva_x10,
        fuel_type=args.fuel_type,
        reserve_percent=args.reserve_percent,
        tank_litres_x10=args.tank_litres_x10,
        fuel_litres_x10=args.fuel_litres_x10,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Generator {data['code']} ({data['name']}, {int(data['kva_x10']) / 10:.1f} kVA,"
        f" usable {int(data['usable_va']) / 1000:.2f} kVA after"
        f" {data['reserve_percent']}% reserve) registered active.",
    )


def _generator_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_generators(ctx.conn, status=args.status, fuel_type=args.fuel_type)
    return Result(rows, _generator_table(rows))


def _generator_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.get_generator(ctx.conn, args.code)
    lines = [
        _generator_table([data]),
        f"Maintenance spend {format_cents(int(data['maintenance_cost_cents']))};"
        f" latest inspection {data['latest_inspection_code'] or 'none'}"
        f" ({data['latest_inspection_result'] or '-'}, expires"
        f" {data['latest_inspection_expires_on'] or '-'});"
        f" {data['board_count']} board(s), {data['open_incident_count']} open incident(s).",
    ]
    return Result(data, "\n".join(lines))


def _generator_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.retire_generator(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Generator {data['code']} retired.")


def _board_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Board"),
            ("name", "Name"),
            ("generator_code", "Generator"),
            ("rating_amps", "Rating A/phase"),
            ("capacity_va", "Capacity VA"),
            ("circuit_count", "Circuits"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("open_incident_count", "Open inc"),
            ("status", "Status"),
        ],
    )


def _board_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_board(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        rating_amps=args.rating_amps,
        generator_code=args.generator,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    feed = data["generator_code"] or "mains"
    return Result(
        data,
        f"Board {data['code']} ({data['name']}, {data['rating_amps']} A per phase)"
        f" fed by {feed} registered active.",
    )


def _board_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_boards(
        ctx.conn,
        status=args.status,
        generator_code=args.generator,
        mains_only=args.mains_only,
    )
    return Result(rows, _board_table(rows))


def _board_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.get_board(ctx.conn, args.code)
    lines = [
        _board_table([data]),
        f"Latest inspection {data['latest_inspection_code'] or 'none'}"
        f" ({data['latest_inspection_result'] or '-'}, expires"
        f" {data['latest_inspection_expires_on'] or '-'}).",
    ]
    return Result(data, "\n".join(lines))


def _board_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.retire_board(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Board {data['code']} retired.")


def _cable_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}),
        [
            ("code", "Cable"),
            ("name", "Name"),
            ("length_m_x10", "Length x0.1m"),
            ("cross_section_mm2_x10", "mm2 x10"),
            ("rating_amps", "Rating A"),
            ("circuit_count", "Circuits"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("status", "Status"),
        ],
    )


def _cable_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_cable(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        length_m_x10=args.length_m_x10,
        cross_section_mm2_x10=args.cross_section_mm2_x10,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Cable {data['code']} ({int(data['length_m_x10']) / 10:.1f} m,"
        f" {int(data['cross_section_mm2_x10']) / 10:.1f} mm2, rated"
        f" {data['rating_amps']} A) registered active.",
    )


def _cable_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_cables(
        ctx.conn, status=args.status, cross_section_mm2_x10=args.cross_section_mm2_x10
    )
    return Result(rows, _cable_table(rows))


def _cable_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.get_cable(ctx.conn, args.code)
    return Result(data, _cable_table([data]))


def _cable_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.retire_cable(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Cable {data['code']} retired.")


def _circuit_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Circuit"),
            ("board_code", "Board"),
            ("generator_code", "Generator"),
            ("name", "Name"),
            ("phase", "Phase"),
            ("breaker_amps", "Breaker A"),
            ("cable_code", "Cable"),
        ],
    )


def _circuit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_circuit(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        board_code=args.board,
        name=args.name,
        phase=args.phase,
        breaker_amps=args.breaker_amps,
        cable_code=args.cable,
        notes=args.notes,
    )
    return Result(
        data,
        f"Circuit {data['code']} on board {data['board_code']}, phase {data['phase']},"
        f" breaker {data['breaker_amps']} A.",
    )


def _circuit_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_circuits(
        ctx.conn, board_code=args.board, phase=args.phase, cable_code=args.cable
    )
    return Result(rows, _circuit_table(rows))


def _plan_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Plan"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("planner", "Planner"),
            ("load_count", "Loads"),
            ("total_watts", "Watts"),
            ("total_kva_x100", "kVA x100"),
            ("open_incident_count", "Open inc"),
            ("approved_by", "Approved by"),
            ("status", "Status"),
        ],
    )


def _load_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Load"),
            ("plan_code", "Plan"),
            ("circuit_code", "Circuit"),
            ("phase", "Phase"),
            ("description", "Description"),
            ("watts", "W each"),
            ("quantity", "Qty"),
            ("pf_x100", "pf x100"),
            ("amps_x100", "Amps x100"),
            ("va", "VA"),
            ("priority", "Priority"),
            ("performance_id", "Perf"),
        ],
    )


def _plan_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_plan(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        title=args.title,
        planner=args.planner,
        notes=args.notes,
    )
    return Result(
        data,
        f"Power plan {data['code']} ({data['title']}) opened in draft"
        f" for {data['production_code']}, planner {data['planner']}.",
    )


def _plan_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_plans(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _plan_table(rows))


def _plan_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.get_plan(ctx.conn, args.code)
    lines = [_plan_table([data])]
    if data["loads"]:
        lines += ["", _load_table(data["loads"])]
    return Result(data, "\n".join(lines))


def _plan_assess(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.assess_plan(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Power plan {data['code']} assessed as of {args.as_of}.")


def _plan_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.approve_plan(
        ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of, approver=args.approver
    )
    return Result(
        data, f"Power plan {data['code']} approved by {data['approved_by']} as of {args.as_of}."
    )


def _plan_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.retire_plan(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Power plan {data['code']} retired.")


def _load_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_load(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plan_code=args.plan,
        circuit_code=args.circuit,
        description=args.description,
        watts=args.watts,
        pf_x100=args.pf_x100,
        quantity=args.quantity,
        priority=args.priority,
        performance_id=args.performance,
        notes=args.notes,
    )
    return Result(
        data,
        f"Load {data['code']} on {data['circuit_code']} ({data['phase']}):"
        f" {data['quantity']} x {data['watts']} W at pf {int(data['pf_x100']) / 100:.2f}"
        f" = {int(data['amps_x100']) / 100:.2f} A, {data['va']} VA ({data['priority']}).",
    )


def _load_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_loads(
        ctx.conn,
        plan_code=args.plan,
        circuit_code=args.circuit,
        priority=args.priority,
        performance_id=args.performance,
    )
    return Result(rows, _load_table(rows))


def _inspection_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Inspection"),
            ("equipment_kind", "Kind of item"),
            ("equipment_code", "Equipment"),
            ("kind", "Kind"),
            ("tested_on", "Tested"),
            ("expires_on", "Expires"),
            ("result", "Result"),
            ("tester", "Tester"),
        ],
    )


def _inspection_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_inspection(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        tested_on=args.tested_on,
        expires_on=args.expires_on,
        result=args.result,
        tester=args.tester,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        notes=args.notes,
    )
    text = (
        f"Inspection {data['code']} ({data['kind']}) on {data['equipment_code']}:"
        f" {data['result']}, expires {data['expires_on']}."
    )
    if data["dropped_plans"]:
        text += f" Dropped to assessed: {', '.join(data['dropped_plans'])}."
    return Result(data, text)


def _inspection_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_inspections(
        ctx.conn,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        result=args.result,
    )
    return Result(rows, _inspection_table(rows))


def _test_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Test"),
            ("board_code", "Board"),
            ("kind", "Kind"),
            ("tested_on", "Tested"),
            ("expires_on", "Expires"),
            ("rcd_trip_ms", "Trip ms"),
            ("rcd_trip_ma", "Trip mA"),
            ("earth_ohms_x100", "Earth ohms x100"),
            ("passed", "Passed"),
            ("tester", "Tester"),
        ],
    )


def _test_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_test(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        board_code=args.board,
        kind=args.kind,
        tested_on=args.tested_on,
        expires_on=args.expires_on,
        tester=args.tester,
        rcd_trip_ms=args.rcd_trip_ms,
        rcd_trip_ma=args.rcd_trip_ma,
        earth_ohms_x100=args.earth_ohms_x100,
        notes=args.notes,
    )
    text = (
        f"Test {data['code']} ({data['kind']}) on board {data['board_code']}:"
        f" {'PASS' if data['passed'] else 'FAIL'}, expires {data['expires_on']}."
    )
    if data["dropped_plans"]:
        text += f" Dropped to assessed: {', '.join(data['dropped_plans'])}."
    return Result(data, text)


def _test_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_tests(ctx.conn, board_code=args.board, kind=args.kind)
    return Result(rows, _test_table(rows))


def _fuel_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"cost_cents": "cost"}),
        [
            ("code", "Fuel log"),
            ("generator_code", "Generator"),
            ("logged_on", "Logged"),
            ("litres_x10", "Litres x10"),
            ("cost", "Cost"),
            ("hours_run_x10", "Hours x10"),
            ("litres_per_hour_x100", "L/h x100"),
            ("performance_id", "Perf"),
        ],
    )


def _fuel_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_fuel(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        generator_code=args.generator,
        logged_on=args.logged_on,
        litres_x10=args.litres_x10,
        cost_cents=parse_cents(args.cost, "cost"),
        hours_run_x10=args.hours_run_x10,
        performance_id=args.performance,
        notes=args.notes,
    )
    rate = data["litres_per_hour_x100"]
    rate_text = f"{int(rate) / 100:.2f} L/h" if rate is not None else "rate unknown"
    text = (
        f"Fuel {data['code']}: {int(data['litres_x10']) / 10:.1f} L into"
        f" {data['generator_code']} for {format_cents(int(data['cost_cents']))}"
        f" ({rate_text}); tank now {int(data['fuel_level_x10']) / 10:.1f} L."
    )
    if data["low_fuel"]:
        text += " Low fuel."
    return Result(data, text)


def _fuel_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_fuel(ctx.conn, generator_code=args.generator, performance_id=args.performance)
    return Result(rows, _fuel_table(rows))


def _check_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Check"),
            ("plan_code", "Plan"),
            ("performance_id", "Perf"),
            ("kind", "Kind"),
            ("result", "Result"),
            ("checked_at", "Checked"),
            ("checked_by", "By"),
        ],
    )


def _check_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_check(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plan_code=args.plan,
        kind=args.kind,
        result=args.result,
        checked_at=args.checked_at,
        checked_by=args.checked_by,
        performance_id=args.performance,
        notes=args.notes,
    )
    text = f"Check {data['code']} ({data['kind']}): {data['result']}."
    if data["dropped_approval"]:
        text += f" Plan {data['plan_code']} dropped to assessed."
    return Result(data, text)


def _check_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_checks(
        ctx.conn,
        plan_code=args.plan,
        performance_id=args.performance,
        kind=args.kind,
        result=args.result,
    )
    return Result(rows, _check_table(rows))


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Incident"),
            ("plan_code", "Plan"),
            ("generator_code", "Generator"),
            ("board_code", "Board"),
            ("cable_code", "Cable"),
            ("severity", "Severity"),
            ("reported_by", "Reported by"),
            ("description", "Description"),
            ("resolved_by", "Resolved by"),
            ("status", "Status"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        reported_by=args.reported_by,
        severity=args.severity,
        description=args.description,
        plan_code=args.plan,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        notes=args.notes,
    )
    text = f"Incident {data['code']} ({data['severity']}) opened."
    if data["dropped_plans"]:
        text += f" Dropped to assessed: {', '.join(data['dropped_plans'])}."
    return Result(data, text)


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_incidents(
        ctx.conn,
        plan_code=args.plan,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        status=args.status,
        severity=args.severity,
    )
    return Result(rows, _incident_table(rows))


def _incident_review(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.review_incident(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Incident {data['code']} under review.")


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.resolve_incident(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        resolution=args.resolution,
        resolved_by=args.resolved_by,
    )
    return Result(data, f"Incident {data['code']} resolved by {data['resolved_by']}.")


def _maintenance_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"cost_cents": "cost"}),
        [
            ("code", "Job"),
            ("equipment_kind", "Kind of item"),
            ("equipment_code", "Equipment"),
            ("kind", "Kind"),
            ("technician", "Technician"),
            ("scheduled_on", "Scheduled"),
            ("completed_on", "Completed"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )


def _maintenance_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_maintenance(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        cost_cents=parse_cents(args.cost, "cost"),
        technician=args.technician,
        notes=args.notes,
    )
    return Result(
        data,
        f"Maintenance {data['code']} ({data['kind']}) on {data['equipment_code']}"
        f" scheduled {data['scheduled_on']}, estimate"
        f" {format_cents(int(data['cost_cents']))}.",
    )


def _maintenance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_maintenance(
        ctx.conn,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        status=args.status,
        kind=args.kind,
    )
    return Result(rows, _maintenance_table(rows))


def _maintenance_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.start_maintenance(ctx.conn, ctx.require_actor(), args.code)
    text = f"Maintenance {data['code']} started."
    if data["equipment_status"] == "maintenance":
        text += f" {data['equipment_code']} is in maintenance."
    return Result(data, text)


def _maintenance_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.complete_maintenance(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        completed_on=args.completed_on,
        cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    return Result(
        data,
        f"Maintenance {data['code']} completed {data['completed_on']} at"
        f" {format_cents(int(data['cost_cents']))}; {data['equipment_code']}"
        f" is {data['equipment_status']}.",
    )


def _maintenance_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.cancel_maintenance(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Maintenance {data['code']} cancelled.")


def _hire_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"fee_cents": "fee", "deposit_cents": "deposit"}),
        [
            ("code", "Hire"),
            ("equipment_kind", "Kind of item"),
            ("equipment_code", "Equipment"),
            ("hirer", "Hirer"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("fee", "Fee"),
            ("deposit", "Deposit"),
            ("condition_out", "Out"),
            ("condition_in", "In"),
            ("status", "Status"),
        ],
    )


def _hire_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.add_hire(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        hirer=args.hirer,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        fee_cents=parse_cents(args.fee, "fee"),
        deposit_cents=parse_cents(args.deposit, "deposit"),
        condition_out=args.condition_out,
        notes=args.notes,
    )
    return Result(
        data,
        f"Hire {data['code']}: {data['equipment_code']} to {data['hirer']}"
        f" {data['starts_on']} to {data['ends_on']}, fee"
        f" {format_cents(int(data['fee_cents']))}.",
    )


def _hire_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = power.list_hires(
        ctx.conn,
        generator_code=args.generator,
        board_code=args.board,
        cable_code=args.cable,
        status=args.status,
    )
    return Result(rows, _hire_table(rows))


def _hire_out(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.hire_out(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} out with {data['equipment_code']}.")


def _hire_return(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.hire_return(
        ctx.conn, ctx.require_actor(), args.code, condition_in=args.condition_in
    )
    text = (
        f"Hire {data['code']} returned; {data['equipment_code']}"
        f" condition in: {data['condition_in']}."
    )
    if data["incident_code"]:
        text += f" Incident {data['incident_code']} opened; item is {data['equipment_status']}."
    return Result(data, text)


def _hire_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.hire_cancel(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} cancelled.")


def _gate_lines(data: dict[str, Any], heading: str) -> list[str]:
    lines = [heading]
    if data["circuits"]:
        lines.append(
            table(
                data["circuits"],
                [
                    ("circuit_code", "Circuit"),
                    ("board_code", "Board"),
                    ("phase", "Phase"),
                    ("amps_x100", "Amps x100"),
                    ("breaker_amps", "Breaker A"),
                    ("load_percent_bp", "Load bp"),
                    ("cable_code", "Cable"),
                    ("voltage_drop_bp", "Drop bp"),
                ],
            )
        )
    for blocker in data["blockers"]:
        lines.append(f"BLOCKER {blocker['code']}: {blocker['message']}")
    for warning in data["warnings"]:
        lines.append(f"warning {warning['code']}: {warning['message']}")
    lines.append(
        f"{data['blocker_count']} blocker(s), {data['warning_count']} warning(s);"
        f" overall {'READY' if data['ready'] else 'NOT READY'}."
    )
    return lines


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.readiness(ctx.conn, args.plan, as_of=args.as_of)
    heading = (
        f"Power readiness for {data['plan_code']} ({data['production_code']},"
        f" {data['status']}) as of {data['as_of']}:"
        f" {int(data['total_kva_x100']) / 100:.2f} kVA over {data['load_count']} load(s)"
    )
    return Result(data, "\n".join(_gate_lines(data, heading)), exit_code=0 if data["ready"] else 1)


def _performance_readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.performance_readiness(ctx.conn, args.plan, args.performance)
    lines = [
        f"Power readiness for {data['plan_code']} at {data['production_code']}"
        f" performance #{data['performance_id']} at {data['performance_starts_at']}"
        f" (plan {data['plan_status']})",
        table(
            data["checks"],
            [
                ("kind", "Check"),
                ("result", "Result"),
                ("code", "Record"),
                ("checked_at", "Checked"),
            ],
        ),
    ]
    for blocker in data["blockers"]:
        lines.append(f"BLOCKER {blocker['code']}: {blocker['message']}")
    for warning in data["warnings"]:
        lines.append(f"warning {warning['code']}: {warning['message']}")
    lines.append(
        f"{data['blocker_count']} blocker(s), {data['warning_count']} warning(s);"
        f" overall {'READY' if data['ready'] else 'NOT READY'}."
    )
    return Result(data, "\n".join(lines), exit_code=0 if data["ready"] else 1)


def _load_schedule(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.load_schedule(
        ctx.conn, board_code=args.board, generator_code=args.generator, plan_code=args.plan
    )
    phases = data["phase_amps_x100"]
    scope = data.get("board_code") or data.get("generator_code")
    lines = [
        f"Load schedule for {data['scope']} {scope}:"
        f" {int(data['total_kva_x100']) / 100:.2f} kVA"
        f" ({data['total_watts']} W), {int(data['load_percent_bp']) / 100:.2f}% loaded,"
        f" imbalance {int(data['imbalance_bp']) / 100:.2f}%.",
        f"Phases: L1 {int(phases['L1']) / 100:.2f} A, L2 {int(phases['L2']) / 100:.2f} A,"
        f" L3 {int(phases['L3']) / 100:.2f} A.",
    ]
    if data["circuits"]:
        lines.append(
            table(
                data["circuits"],
                [
                    ("circuit_code", "Circuit"),
                    ("board_code", "Board"),
                    ("phase", "Phase"),
                    ("amps_x100", "Amps x100"),
                    ("breaker_amps", "Breaker A"),
                    ("load_percent_bp", "Load bp"),
                    ("voltage_drop_bp", "Drop bp"),
                    ("va", "VA"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _shed_plan(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.shed_plan(ctx.conn, args.plan, target_kva_x10=args.target_kva_x10)
    lines = [
        f"Shed plan for {data['plan_code']}: demand"
        f" {int(data['demand_kva_x100']) / 100:.2f} kVA, target"
        f" {int(data['target_kva_x100']) / 100:.2f} kVA, critical"
        f" {int(data['critical_kva_x100']) / 100:.2f} kVA."
    ]
    if data["steps"]:
        lines.append(
            table(
                data["steps"],
                [
                    ("load_code", "Shed"),
                    ("priority", "Priority"),
                    ("circuit_code", "Circuit"),
                    ("kva_x100", "kVA x100"),
                    ("cumulative_shed_kva_x100", "Shed total x100"),
                    ("remaining_kva_x100", "Remaining x100"),
                ],
            )
        )
    lines.append(
        "Already under target."
        if data["already_under"]
        else (
            f"Shedding {data['shed_count']} load(s) reaches the target."
            if data["reaches_target"]
            else "Shedding everything sheddable still misses the target."
        )
    )
    return Result(data, "\n".join(lines), exit_code=0 if data["reaches_target"] else 1)


def _fuel_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.fuel_report(ctx.conn, generator_code=args.generator)
    rows = []
    for entry in data["generators"]:
        row = dict(entry)
        row["total_cost"] = format_cents(int(entry["total_cost_cents"]))
        per_perf = entry["cost_per_performance_cents"]
        row["cost_per_performance"] = format_cents(int(per_perf)) if per_perf is not None else "-"
        rows.append(row)
    text = table(
        rows,
        [
            ("generator_code", "Generator"),
            ("log_count", "Logs"),
            ("total_litres_x10", "Litres x10"),
            ("total_hours_run_x10", "Hours x10"),
            ("litres_per_hour_x100", "L/h x100"),
            ("total_cost", "Fuel cost"),
            ("performance_count", "Perfs"),
            ("cost_per_performance", "Cost/perf"),
            ("fuel_percent_bp", "Tank bp"),
            ("low_fuel", "Low fuel"),
        ],
    )
    text += (
        f"\nTotal {int(data['total_litres_x10']) / 10:.1f} L,"
        f" {format_cents(int(data['total_cost_cents']))};"
        f" {data['low_fuel_count']} generator(s) low on fuel."
    )
    return Result(data, text, exit_code=1 if data["low_fuel_count"] else 0)


def _inspection_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.inspection_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = [{**row, "state": "overdue"} for row in data["overdue"]] + [
        {**row, "state": "due soon"} for row in data["due_soon"]
    ]
    text = table(
        rows,
        [
            ("equipment_kind", "Kind of item"),
            ("equipment_code", "Equipment"),
            ("status", "State"),
            ("inspection_code", "Inspection"),
            ("result", "Result"),
            ("expires_on", "Expires"),
            ("days_overdue", "Days overdue"),
            ("days_until_expiry", "Days left"),
            ("state", "Inspection"),
        ],
    )
    text += (
        f"\n{data['overdue_count']} overdue, {data['due_soon_count']} due within"
        f" {data['within_days']} day(s) of {data['as_of']}."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = power.digest(ctx.conn, as_of=args.as_of)
    plans = data["plan_counts"]
    incidents = data["open_incidents_by_severity"]
    lines = [
        f"Fleet: {data['fleet_count']} live item(s) worth"
        f" {format_cents(int(data['fleet_value_cents']))}, in maintenance"
        f" {format_cents(int(data['value_in_maintenance_cents']))}.",
        f"Plans: {plans['draft']} draft, {plans['assessed']} assessed,"
        f" {plans['approved']} approved, {plans['retired']} retired;"
        f" {data['plans_not_ready_count']} not ready,"
        f" {data['approved_blocked_count']} approved but blocked.",
        f"Maintenance spend {format_cents(int(data['maintenance_spend_cents']))};"
        f" fuel {int(data['fuel_litres_x10']) / 10:.1f} L for"
        f" {format_cents(int(data['fuel_spend_cents']))},"
        f" {data['low_fuel_count']} generator(s) low on fuel.",
        f"Open incidents {incidents['low']} low, {incidents['medium']} medium,"
        f" {incidents['high']} high, {incidents['critical']} critical.",
        f"Inspections: {data['overdue_inspection_count']} overdue,"
        f" {data['expiring_inspection_count']} expiring within 30 days."
        f" Hires: {data['hires_out_count']} out, {data['overdue_hire_count']} overdue;"
        f" live fees {format_cents(int(data['live_hire_fee_cents']))}, deposits"
        f" {format_cents(int(data['live_hire_deposit_cents']))}.",
    ]
    if data["overdue_hires"]:
        lines += ["", _hire_table(data["overdue_hires"])]
    if data["expiring_inspections"]:
        lines += [
            "",
            table(
                data["expiring_inspections"],
                [
                    ("equipment_kind", "Kind of item"),
                    ("equipment_code", "Equipment"),
                    ("inspection_code", "Inspection"),
                    ("expires_on", "Expires"),
                    ("days_until_expiry", "Days left"),
                ],
            ),
        ]
    for entry in data["plans_not_ready"]:
        lines.append(
            f"Not ready {entry['plan_code']} ({entry['status']}):"
            f" {entry['blocker_count']} blocker(s)."
        )
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)
