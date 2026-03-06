"""CLI commands for the wig, hair and makeup department."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import wigs
from cuelight.cli_common import (
    Context,
    Result,
    add_command,
    add_group,
    money_report_handler,
)
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _piece_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["wear"] = f"{row['uses_count']}/{row['lifespan_uses']}"
        item["clean"] = "due" if row["clean_due"] else f"{row['uses_since_clean']} used"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Piece"),
            ("kind", "Kind"),
            ("name", "Name"),
            ("status", "Status"),
            ("wear", "Uses"),
            ("clean", "Since clean"),
            ("production_code", "Production"),
        ],
    )


def _assignment_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("piece_code", "Piece"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("role_name", "Role"),
            ("starts_on", "From"),
            ("ends_on", "To"),
            ("status", "Status"),
        ],
    )


def _stock_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["flag"] = "LOW" if row["low_stock"] else ""
        item["patch"] = "yes" if row["requires_patch_test"] else "no"
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Stock"),
            ("product", "Product"),
            ("category", "Category"),
            ("quantity_units", "Units"),
            ("reorder_level", "Reorder"),
            ("expiry_on", "Expiry"),
            ("patch", "Patch test"),
            ("flag", "Flag"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``wig`` command group."""
    group = add_group(subparsers, "wig", "Wig, hair and makeup department")

    piece = add_command(group, "piece-add", "Register a wig/hair piece", _piece_add)
    piece.add_argument("code")
    piece.add_argument("kind", choices=wigs.PIECE_KINDS)
    piece.add_argument("name")
    piece.add_argument("base_material", choices=wigs.BASE_MATERIALS)
    piece.add_argument("acquired_on")
    piece.add_argument("--colour", default="")
    piece.add_argument("--lace-type", default="")
    piece.add_argument("--production", default="")
    piece.add_argument("--purchase", default="0")
    piece.add_argument("--hire-per-week", default="0")
    piece.add_argument("--lifespan-uses", type=int, default=100)
    piece.add_argument("--cleaning-interval", type=int, default=8)

    pieces = add_command(group, "pieces", "List pieces", _piece_list)
    pieces.add_argument("--status", choices=wigs.PIECE_STATUSES)
    pieces.add_argument("--kind", choices=wigs.PIECE_KINDS)
    pieces.add_argument("--production")

    piece_show = add_command(group, "piece-show", "Show one piece", _piece_show)
    piece_show.add_argument("code")

    piece_status = add_command(group, "piece-status", "Move a piece", _piece_status)
    piece_status.add_argument("code")
    piece_status.add_argument("status", choices=wigs.PIECE_STATUSES)

    assign = add_command(group, "assign", "Reserve a piece for a performer", _assign)
    assign.add_argument("piece")
    assign.add_argument("person")
    assign.add_argument("production")
    assign.add_argument("role")
    assign.add_argument("starts_on")
    assign.add_argument("ends_on")

    assignments = add_command(group, "assignments", "List assignments", _assignment_list)
    assignments.add_argument("--production")
    assignments.add_argument("--status", choices=wigs.ASSIGNMENT_STATUSES)

    fitting = add_command(group, "fitting", "Record a fitting", _fitting)
    fitting.add_argument("assignment_id", type=int)
    fitting.add_argument("fitted_on")
    fitting.add_argument("head_mm", type=int)
    fitting.add_argument("--notes", default="")

    activate = add_command(group, "activate", "Put a fitted piece into use", _activate)
    activate.add_argument("assignment_id", type=int)

    ret = add_command(group, "return", "Return a piece", _return)
    ret.add_argument("assignment_id", type=int)
    ret.add_argument("returned_on")
    ret.add_argument("--uses", type=int, default=1)
    ret.add_argument("--condition", default="")

    cancel = add_command(group, "cancel", "Cancel an assignment", _cancel)
    cancel.add_argument("assignment_id", type=int)

    design = add_command(group, "design-add", "Draft a makeup design", _design_add)
    design.add_argument("production")
    design.add_argument("person")
    design.add_argument("role")
    design.add_argument("designer")
    design.add_argument("application_minutes", type=int)
    design.add_argument("--removal-minutes", type=int, default=10)
    design.add_argument("--allergen-notes", default="")
    design.add_argument("--products", default="")

    designs = add_command(group, "designs", "List makeup designs", _design_list)
    designs.add_argument("--production")
    designs.add_argument("--status", choices=wigs.DESIGN_STATUSES)

    decide = add_command(group, "design-decide", "Approve/archive a design", _design_decide)
    decide.add_argument("design_id", type=int)
    decide.add_argument("decision", choices=("approve", "archive"))
    decide.add_argument("decided_by")

    archive = add_command(group, "design-archive", "Archive a design", _design_archive)
    archive.add_argument("design_id", type=int)

    stock = add_command(group, "stock-add", "Register makeup stock", _stock_add)
    stock.add_argument("code")
    stock.add_argument("product")
    stock.add_argument("category", choices=wigs.STOCK_CATEGORIES)
    stock.add_argument("--unit-cost", default="0")
    stock.add_argument("--reorder-level", type=int, default=0)
    stock.add_argument("--expiry", default="")
    stock.add_argument("--requires-patch-test", action="store_true")
    stock.add_argument("--allergen-flags", default="")

    stock_list = add_command(group, "stock", "List makeup stock", _stock_list)
    stock_list.add_argument("--category", choices=wigs.STOCK_CATEGORIES)

    patch = add_command(group, "patch-test", "Record a patch test", _patch_test)
    patch.add_argument("stock")
    patch.add_argument("person")
    patch.add_argument("tested_on")
    patch.add_argument("result", choices=wigs.PATCH_RESULTS)
    patch.add_argument("tested_by")

    move = add_command(group, "stock-move", "Ledger a stock movement", _stock_move)
    move.add_argument("stock")
    move.add_argument("kind", choices=wigs.MOVEMENT_KINDS)
    move.add_argument("units", type=int)
    move.add_argument("moved_on")
    move.add_argument("--person", default="")
    move.add_argument("--production", default="")
    move.add_argument("--note", default="")

    movements = add_command(group, "movements", "Stock movement ledger", _movement_list)
    movements.add_argument("--stock")

    care = add_command(group, "care-add", "Schedule a care job", _care_add)
    care.add_argument("piece")
    care.add_argument("kind", choices=wigs.CARE_KINDS)
    care.add_argument("due_on")
    care.add_argument("--vendor", default="")
    care.add_argument("--cost", default="0")

    care_list = add_command(group, "care", "List care jobs", _care_list)
    care_list.add_argument("--status", choices=wigs.CARE_STATUSES)

    care_done = add_command(group, "care-done", "Complete a care job", _care_done)
    care_done.add_argument("care_id", type=int)
    care_done.add_argument("done_on")
    care_done.add_argument("--lifespan-extension", type=int, default=0)

    care_cancel = add_command(group, "care-cancel", "Cancel a care job", _care_cancel)
    care_cancel.add_argument("care_id", type=int)

    readiness = add_command(group, "readiness", "Production readiness", _readiness)
    readiness.add_argument("production")

    hygiene = add_command(group, "hygiene", "Hygiene report", _hygiene)
    hygiene.add_argument("as_of")

    add_command(group, "money", "Wig & makeup money report", _money_report)


def _piece_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.add_piece(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        name=args.name,
        base_material=args.base_material,
        colour=args.colour,
        lace_type=args.lace_type,
        production_code=args.production,
        purchase_cents=parse_cents(args.purchase, "purchase"),
        hire_fee_cents_per_week=parse_cents(args.hire_per_week, "hire per week"),
        acquired_on=args.acquired_on,
        lifespan_uses=args.lifespan_uses,
        cleaning_interval_uses=args.cleaning_interval,
    )
    return Result(data, f"Piece {data['code']} ({data['kind']}) in stock.")


def _piece_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = wigs.list_pieces(
        ctx.conn, status=args.status, kind=args.kind, production_code=args.production
    )
    return Result(rows, _piece_table(rows))


def _piece_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.get_piece(ctx.conn, args.code)
    return Result(data, _piece_table([data]))


def _piece_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.set_piece_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Piece {data['code']} is now {data['status']}.")


def _assign(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.assign_piece(
        ctx.conn,
        ctx.require_actor(),
        args.piece,
        person_code=args.person,
        production_code=args.production,
        role_name=args.role,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
    )
    return Result(
        data,
        f"Assignment {data['id']}: {data['piece_code']} reserved for"
        f" {data['person_code']} as {data['role_name']}.",
    )


def _assignment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = wigs.list_assignments(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _assignment_table(rows))


def _fitting(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.record_fitting(
        ctx.conn,
        ctx.require_actor(),
        args.assignment_id,
        fitted_on=args.fitted_on,
        head_circumference_mm=args.head_mm,
        notes=args.notes,
    )
    return Result(data, f"Assignment {data['id']} fitted ({data['head_circumference_mm']} mm).")


def _activate(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.activate_assignment(ctx.conn, ctx.require_actor(), args.assignment_id)
    return Result(data, f"Assignment {data['id']} active; {data['piece_code']} in use.")


def _return(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.return_piece(
        ctx.conn,
        ctx.require_actor(),
        args.assignment_id,
        returned_on=args.returned_on,
        uses=args.uses,
        condition_note=args.condition,
    )
    return Result(
        data,
        f"{data['piece_code']} returned to {data['piece_status']};"
        f" hire {format_cents(int(data['hire_fee_cents']))}"
        f" for {data['hire_weeks']} week(s).",
    )


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.cancel_assignment(ctx.conn, ctx.require_actor(), args.assignment_id)
    return Result(data, f"Assignment {data['id']} cancelled.")


def _design_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.add_design(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        person_code=args.person,
        role_name=args.role,
        designer=args.designer,
        application_minutes=args.application_minutes,
        removal_minutes=args.removal_minutes,
        allergen_notes=args.allergen_notes,
        products=args.products,
    )
    return Result(
        data,
        f"Design {data['id']} drafted for {data['person_code']}"
        f" ({data['application_minutes']} min application).",
    )


def _design_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = wigs.list_designs(ctx.conn, production_code=args.production, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("production_code", "Production"),
                ("person_code", "Person"),
                ("role_name", "Role"),
                ("designer", "Designer"),
                ("application_minutes", "Apply min"),
                ("status", "Status"),
            ],
        ),
    )


def _design_decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.decide_design(
        ctx.conn,
        ctx.require_actor(),
        args.design_id,
        approve=args.decision == "approve",
        decided_by=args.decided_by,
    )
    return Result(data, f"Design {data['id']} is now {data['status']}.")


def _design_archive(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.archive_design(ctx.conn, ctx.require_actor(), args.design_id)
    return Result(data, f"Design {data['id']} archived.")


def _stock_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.add_stock(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        product=args.product,
        category=args.category,
        unit_cost_cents=parse_cents(args.unit_cost, "unit cost"),
        reorder_level=args.reorder_level,
        expiry_on=args.expiry,
        requires_patch_test=args.requires_patch_test,
        allergen_flags=args.allergen_flags,
    )
    return Result(data, f"Stock {data['code']} ({data['product']}) registered.")


def _stock_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = wigs.list_stock(ctx.conn, category=args.category)
    return Result(rows, _stock_table(rows))


def _patch_test(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.record_patch_test(
        ctx.conn,
        ctx.require_actor(),
        args.stock,
        person_code=args.person,
        tested_on=args.tested_on,
        result=args.result,
        tested_by=args.tested_by,
    )
    return Result(
        data,
        f"Patch test {data['result']} for {data['person_code']}"
        f" on {data['stock_code']}, valid until {data['valid_until']}.",
    )


def _stock_move(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.move_stock(
        ctx.conn,
        ctx.require_actor(),
        args.stock,
        kind=args.kind,
        units=args.units,
        moved_on=args.moved_on,
        person_code=args.person,
        production_code=args.production,
        note=args.note,
    )
    return Result(
        data,
        f"{data['stock_code']} {data['kind']} {data['units']} unit(s);"
        f" {data['quantity_units']} on the shelf.",
    )


def _movement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = wigs.list_movements(ctx.conn, stock_code=args.stock)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("stock_code", "Stock"),
                ("kind", "Kind"),
                ("units", "Units"),
                ("moved_on", "On"),
                ("person_code", "Person"),
                ("production_code", "Production"),
            ],
        ),
    )


def _care_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.schedule_care(
        ctx.conn,
        ctx.require_actor(),
        args.piece,
        kind=args.kind,
        due_on=args.due_on,
        vendor=args.vendor,
        cost_cents=parse_cents(args.cost, "cost"),
    )
    return Result(data, f"Care job {data['id']}: {data['kind']} {data['piece_code']}.")


def _care_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = wigs.list_care(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("piece_code", "Piece"),
                ("kind", "Kind"),
                ("due_on", "Due"),
                ("vendor", "Vendor"),
                ("status", "Status"),
            ],
        ),
    )


def _care_done(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.complete_care(
        ctx.conn,
        ctx.require_actor(),
        args.care_id,
        done_on=args.done_on,
        lifespan_extension_uses=args.lifespan_extension,
    )
    return Result(data, f"Care job {data['id']} ({data['kind']} {data['piece_code']}) done.")


def _care_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.cancel_care(ctx.conn, ctx.require_actor(), args.care_id)
    return Result(data, f"Care job {data['id']} cancelled.")


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.readiness_report(ctx.conn, args.production)
    text = (
        f"{data['production_code']}: {'ready' if data['ready'] else 'NOT ready'}"
        f" — {data['live_assignments']} live assignment(s),"
        f" {data['unfitted']} unfitted, {data['unapproved_designs']} unapproved"
        f" design(s), clean due: {data['clean_due_pieces'] or 'none'},"
        f" without approved design:"
        f" {data['performers_without_approved_design'] or 'none'}."
    )
    return Result(data, text, exit_code=0 if data["ready"] else 1)


def _hygiene(ctx: Context, args: argparse.Namespace) -> Result:
    data = wigs.hygiene_report(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['clean_due_count']} piece(s) due a clean,"
        f" {len(data['worn_out'])} worn out, {len(data['expired_stock'])} expired"
        f" stock line(s), {len(data['low_stock'])} low, "
        f"{len(data['patch_tests_expiring_30d'])} patch test(s) expiring in 30d,"
        f" {len(data['overdue_care'])} overdue care job(s)."
    )
    problems = data["clean_due_count"] + len(data["expired_stock"]) + len(data["overdue_care"])
    return Result(data, text, exit_code=1 if problems else 0)


def _money_report_text(data: dict[str, Any]) -> str:
    return (
        f"{data['pieces']} piece(s) bought for"
        f" {format_cents(int(data['purchase_cents']))}; hire fees"
        f" {format_cents(int(data['hire_fee_cents']))}, care"
        f" {format_cents(int(data['care_cost_cents']))}, makeup shelf"
        f" {format_cents(int(data['makeup_shelf_value_cents']))}."
    )


_money_report = money_report_handler(wigs.money_report, _money_report_text)
