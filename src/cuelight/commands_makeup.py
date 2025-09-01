"""CLI commands for makeup and prosthetics."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import makeup
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``makeup`` command group."""
    group = add_group(subparsers, "makeup", "Makeup and prosthetics")

    design = add_command(group, "design-add", "Draft a makeup design", _design_add)
    design.add_argument("code")
    design.add_argument("production")
    design.add_argument("character")
    design.add_argument("application_minutes", type=int)
    design.add_argument("--role")
    design.add_argument("--designer")
    design.add_argument("--removal-minutes", type=int, default=0)
    design.add_argument("--prosthetic", action="store_true")
    design.add_argument("--allergen-notes", default="")
    design.add_argument("--notes", default="")

    designs = add_command(group, "designs", "List makeup designs", _design_list)
    designs.add_argument("--production")
    designs.add_argument("--status", choices=makeup.DESIGN_STATUSES)

    design_show = add_command(group, "design-show", "Show one design", _design_show)
    design_show.add_argument("code")

    approve = add_command(group, "design-approve", "Approve a design", _design_approve)
    approve.add_argument("code")

    archive = add_command(group, "design-archive", "Archive a design", _design_archive)
    archive.add_argument("code")

    product = add_command(group, "product-add", "Register a makeup product", _product_add)
    product.add_argument("code")
    product.add_argument("name")
    product.add_argument("category", choices=makeup.PRODUCT_CATEGORIES)
    product.add_argument("--unit", default="unit")
    product.add_argument("--patch-test", action="store_true")
    product.add_argument("--single-use", action="store_true")
    product.add_argument("--reorder-level", type=int, default=0)
    product.add_argument("--notes", default="")

    products = add_command(group, "products", "List makeup products", _product_list)
    products.add_argument("--category", choices=makeup.PRODUCT_CATEGORIES)
    products.add_argument("--status", choices=makeup.PRODUCT_STATUSES)

    product_show = add_command(group, "product-show", "Show one product", _product_show)
    product_show.add_argument("code")

    discontinue = add_command(
        group, "product-discontinue", "Discontinue a product", _product_discontinue
    )
    discontinue.add_argument("code")

    batch = add_command(group, "batch-add", "Receive a batch/lot", _batch_add)
    batch.add_argument("code")
    batch.add_argument("product")
    batch.add_argument("lot")
    batch.add_argument("received_on")
    batch.add_argument("expires_on")
    batch.add_argument("quantity", type=int)
    batch.add_argument("--unit-cost", default="0")
    batch.add_argument("--notes", default="")

    batches = add_command(group, "batches", "List batches", _batch_list)
    batches.add_argument("--product")
    batches.add_argument("--status", choices=makeup.BATCH_STATUSES)

    batch_show = add_command(group, "batch-show", "Show one batch", _batch_show)
    batch_show.add_argument("code")

    batch_status = add_command(group, "batch-status", "Quarantine/release/discard", _batch_status)
    batch_status.add_argument("code")
    batch_status.add_argument("status", choices=makeup.BATCH_STATUSES)

    patch = add_command(group, "patch-test", "Record a patch test", _patch_add)
    patch.add_argument("code")
    patch.add_argument("person")
    patch.add_argument("product")
    patch.add_argument("tested_on")
    patch.add_argument("result", choices=makeup.PATCH_RESULTS)
    patch.add_argument("--valid-days", type=int, default=makeup.PATCH_TEST_VALID_DAYS)
    patch.add_argument("--tester", default="")
    patch.add_argument("--notes", default="")

    patches = add_command(group, "patch-tests", "List patch tests", _patch_list)
    patches.add_argument("--person")
    patches.add_argument("--product")
    patches.add_argument("--result", choices=makeup.PATCH_RESULTS)

    patch_show = add_command(group, "patch-show", "Show one patch test", _patch_show)
    patch_show.add_argument("code")

    session = add_command(group, "session-add", "Book a makeup session", _session_add)
    session.add_argument("code")
    session.add_argument("production")
    session.add_argument("person")
    session.add_argument("artist")
    session.add_argument("chair")
    session.add_argument("starts_at")
    session.add_argument("ends_at")
    session.add_argument("--design")
    session.add_argument("--performance", type=int)
    session.add_argument("--notes", default="")

    sessions = add_command(group, "sessions", "List makeup sessions", _session_list)
    sessions.add_argument("--production")
    sessions.add_argument("--person")
    sessions.add_argument("--artist")
    sessions.add_argument("--status", choices=makeup.SESSION_STATUSES)
    sessions.add_argument("--performance", type=int)

    session_show = add_command(group, "session-show", "Show one session", _session_show)
    session_show.add_argument("code")

    start = add_command(group, "session-start", "Start a session", _session_start)
    start.add_argument("code")
    start.add_argument("at")

    complete = add_command(group, "session-complete", "Complete a session", _session_complete)
    complete.add_argument("code")
    complete.add_argument("at")

    cancel = add_command(group, "session-cancel", "Cancel a session", _session_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    no_show = add_command(group, "session-no-show", "Mark a session no-show", _session_no_show)
    no_show.add_argument("code")

    apply_ = add_command(group, "apply", "Apply product in a session", _apply)
    apply_.add_argument("session")
    apply_.add_argument("product")
    apply_.add_argument("quantity", type=int)
    apply_.add_argument("at")

    return_ = add_command(group, "return-product", "Return unused product", _return_product)
    return_.add_argument("session")
    return_.add_argument("product")
    return_.add_argument("quantity", type=int)

    tool = add_command(group, "tool-add", "Register a makeup tool", _tool_add)
    tool.add_argument("code")
    tool.add_argument("name")
    tool.add_argument("kind", choices=makeup.TOOL_KINDS)
    tool.add_argument("--single-use", action="store_true")
    tool.add_argument("--notes", default="")

    tools = add_command(group, "tools", "List makeup tools", _tool_list)
    tools.add_argument("--kind", choices=makeup.TOOL_KINDS)
    tools.add_argument("--status", choices=makeup.TOOL_STATUSES)

    tool_show = add_command(group, "tool-show", "Show one tool", _tool_show)
    tool_show.add_argument("code")

    checkout = add_command(group, "tool-checkout", "Check a tool out", _tool_checkout)
    checkout.add_argument("session")
    checkout.add_argument("tool")
    checkout.add_argument("at")

    tool_return = add_command(group, "tool-return", "Return a tool", _tool_return)
    tool_return.add_argument("session")
    tool_return.add_argument("tool")
    tool_return.add_argument("at")

    clean = add_command(group, "tool-clean", "Log a tool cleaning", _tool_clean)
    clean.add_argument("tool")
    clean.add_argument("at")
    clean.add_argument("method")
    clean.add_argument("result", choices=makeup.CLEANING_RESULTS)

    retire = add_command(group, "tool-retire", "Retire a tool", _tool_retire)
    retire.add_argument("code")

    change = add_command(group, "change-add", "Plot a quick change", _change_add)
    change.add_argument("code")
    change.add_argument("production")
    change.add_argument("person")
    change.add_argument("from_label")
    change.add_argument("to_label")
    change.add_argument("starts_at")
    change.add_argument("available_seconds", type=int)
    change.add_argument("--performance", type=int)
    change.add_argument("--notes", default="")

    changes = add_command(group, "changes", "List quick changes", _change_list)
    changes.add_argument("--production")
    changes.add_argument("--status", choices=makeup.QUICK_CHANGE_STATUSES)
    changes.add_argument("--performance", type=int)

    change_show = add_command(group, "change-show", "Show one quick change", _change_show)
    change_show.add_argument("code")

    step = add_command(group, "change-step", "Add a quick-change step", _change_step)
    step.add_argument("change")
    step.add_argument("sequence", type=int)
    step.add_argument("description")
    step.add_argument("seconds", type=int)
    step.add_argument("--artist")

    verify = add_command(group, "change-verify", "Verify a quick change", _change_verify)
    verify.add_argument("code")

    change_cancel = add_command(group, "change-cancel", "Cancel a quick change", _change_cancel)
    change_cancel.add_argument("code")

    patch_report = add_command(
        group, "patch-report", "Patch-test expiries and failures", _patch_report
    )
    patch_report.add_argument("as_of")
    patch_report.add_argument("--within-days", type=int, default=30)

    stock = add_command(group, "stock-report", "Stock expiry and low stock", _stock_report)
    stock.add_argument("as_of")
    stock.add_argument("--within-days", type=int, default=30)

    plot = add_command(group, "plot", "Makeup plot for a performance", _plot)
    plot.add_argument("performance", type=int)

    digest = add_command(group, "digest", "Makeup digest", _digest)
    digest.add_argument("at")


def _design_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Design"),
            ("production_code", "Production"),
            ("character_name", "Character"),
            ("role_code", "Role"),
            ("designer_code", "Designer"),
            ("application_minutes", "Apply min"),
            ("removal_minutes", "Remove min"),
            ("prosthetic", "Prosthetic"),
            ("sessions", "Sessions"),
            ("status", "Status"),
        ],
    )


def _design_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.add_design(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        character_name=args.character,
        application_minutes=args.application_minutes,
        role_code=args.role,
        designer_code=args.designer,
        removal_minutes=args.removal_minutes,
        prosthetic=args.prosthetic,
        allergen_notes=args.allergen_notes,
        notes=args.notes,
    )
    return Result(data, f"Makeup design {data['code']} drafted for {data['character_name']}.")


def _design_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = makeup.list_designs(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _design_table(rows))


def _design_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.get_design(ctx.conn, args.code)
    return Result(data, _design_table([data]))


def _design_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.approve_design(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Makeup design {data['code']} approved by {data['approved_by']}.")


def _design_archive(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.archive_design(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Makeup design {data['code']} archived.")


def _product_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Product"),
            ("name", "Name"),
            ("category", "Category"),
            ("unit", "Unit"),
            ("on_hand", "On hand"),
            ("reorder_level", "Reorder"),
            ("low_stock", "Low"),
            ("requires_patch_test", "Patch test"),
            ("single_use", "Single use"),
            ("status", "Status"),
        ],
    )


def _product_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.add_product(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        category=args.category,
        unit=args.unit,
        requires_patch_test=args.patch_test,
        single_use=args.single_use,
        reorder_level=args.reorder_level,
        notes=args.notes,
    )
    return Result(data, f"Makeup product {data['code']} ({data['name']}) registered.")


def _product_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = makeup.list_products(ctx.conn, category=args.category, status=args.status)
    return Result(rows, _product_table(rows))


def _product_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.get_product(ctx.conn, args.code)
    return Result(data, _product_table([data]))


def _product_discontinue(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.discontinue_product(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Makeup product {data['code']} discontinued.")


def _batch_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"unit_cost_cents": "unit_cost", "value_cents": "value"}),
        [
            ("code", "Batch"),
            ("product_code", "Product"),
            ("lot", "Lot"),
            ("received_on", "Received"),
            ("expires_on", "Expires"),
            ("quantity_on_hand", "On hand"),
            ("unit_cost", "Unit cost"),
            ("value", "Value"),
            ("status", "Status"),
        ],
    )


def _batch_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.add_batch(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        product_code=args.product,
        lot=args.lot,
        received_on=args.received_on,
        expires_on=args.expires_on,
        quantity=args.quantity,
        unit_cost_cents=parse_cents(args.unit_cost, "unit_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Batch {data['code']} (lot {data['lot']}) of {data['product_code']}"
        f" received: {data['quantity_on_hand']} on hand.",
    )


def _batch_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = makeup.list_batches(ctx.conn, product_code=args.product, status=args.status)
    return Result(rows, _batch_table(rows))


def _batch_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.get_batch(ctx.conn, args.code)
    return Result(data, _batch_table([data]))


def _batch_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.set_batch_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Batch {data['code']} is now {data['status']}.")


def _patch_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Test"),
            ("person_code", "Person"),
            ("product_code", "Product"),
            ("tested_on", "Tested"),
            ("result", "Result"),
            ("expires_on", "Expires"),
            ("tester", "Tester"),
        ],
    )


def _patch_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.record_patch_test(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        person_code=args.person,
        product_code=args.product,
        tested_on=args.tested_on,
        result=args.result,
        valid_days=args.valid_days,
        tester=args.tester,
        notes=args.notes,
    )
    return Result(
        data,
        f"Patch test {data['code']}: {data['person_code']} on {data['product_code']}"
        f" {data['result']}, expires {data['expires_on']}.",
    )


def _patch_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = makeup.list_patch_tests(
        ctx.conn, person_code=args.person, product_code=args.product, result=args.result
    )
    return Result(rows, _patch_table(rows))


def _patch_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.get_patch_test(ctx.conn, args.code)
    return Result(data, _patch_table([data]))


def _session_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"product_cost_cents": "product_cost"}),
        [
            ("code", "Session"),
            ("production_code", "Production"),
            ("person_code", "Subject"),
            ("artist_code", "Artist"),
            ("chair", "Chair"),
            ("design_code", "Design"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("product_cost", "Product cost"),
            ("tools_out", "Tools out"),
            ("status", "Status"),
        ],
    )


def _session_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.add_session(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        person_code=args.person,
        artist_code=args.artist,
        chair=args.chair,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        design_code=args.design,
        performance_id=args.performance,
        notes=args.notes,
    )
    return Result(
        data,
        f"Makeup session {data['code']}: {data['person_code']} with"
        f" {data['artist_code']} in chair {data['chair']} at {data['starts_at']}.",
    )


def _session_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = makeup.list_sessions(
        ctx.conn,
        production_code=args.production,
        person_code=args.person,
        artist_code=args.artist,
        status=args.status,
        performance_id=args.performance,
    )
    return Result(rows, _session_table(rows))


def _session_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.get_session(ctx.conn, args.code)
    lines = [_session_table([data])]
    if data["applications"]:
        lines += [
            "",
            table(
                money_rows(data["applications"], {"cost_cents": "cost"}),
                [
                    ("product_code", "Product"),
                    ("batch_code", "Batch"),
                    ("lot", "Lot"),
                    ("quantity", "Applied"),
                    ("returned_quantity", "Returned"),
                    ("used_quantity", "Used"),
                    ("cost", "Cost"),
                ],
            ),
        ]
    if data["tools"]:
        lines += [
            "",
            table(
                data["tools"],
                [
                    ("tool_code", "Tool"),
                    ("kind", "Kind"),
                    ("checked_out_at", "Out"),
                    ("returned_at", "Back"),
                    ("tool_status", "Tool status"),
                ],
            ),
        ]
    return Result(data, "\n".join(lines))


def _session_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.start_session(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(data, f"Makeup session {data['code']} started.")


def _session_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.complete_session(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(
        data,
        f"Makeup session {data['code']} completed; product cost"
        f" {format_cents(int(data['product_cost_cents']))}.",
    )


def _session_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.cancel_session(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Makeup session {data['code']} cancelled.")


def _session_no_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.no_show_session(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Makeup session {data['code']} marked no-show.")


def _apply(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.apply_product(
        ctx.conn,
        ctx.require_actor(),
        args.session,
        args.product,
        quantity=args.quantity,
        at=args.at,
    )
    return Result(
        data,
        f"Applied {args.quantity} of {args.product.upper()} in session"
        f" {data['code']}; product cost so far"
        f" {format_cents(int(data['product_cost_cents']))}.",
    )


def _return_product(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.return_product(
        ctx.conn,
        ctx.require_actor(),
        args.session,
        args.product,
        quantity=args.quantity,
    )
    return Result(
        data, f"Returned {args.quantity} of {args.product.upper()} from session {data['code']}."
    )


def _tool_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Tool"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("single_use", "Single use"),
            ("uses", "Uses"),
            ("cleanings", "Cleanings"),
            ("last_cleaned_at", "Last cleaned"),
            ("status", "Status"),
        ],
    )


def _tool_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.add_tool(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        single_use=args.single_use,
        notes=args.notes,
    )
    return Result(data, f"Makeup tool {data['code']} ({data['name']}) registered clean.")


def _tool_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = makeup.list_tools(ctx.conn, kind=args.kind, status=args.status)
    return Result(rows, _tool_table(rows))


def _tool_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.get_tool(ctx.conn, args.code)
    return Result(data, _tool_table([data]))


def _tool_checkout(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.checkout_tool(ctx.conn, ctx.require_actor(), args.session, args.tool, at=args.at)
    return Result(data, f"Tool {data['code']} checked out to session {args.session.upper()}.")


def _tool_return(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.return_tool(ctx.conn, ctx.require_actor(), args.session, args.tool, at=args.at)
    return Result(data, f"Tool {data['code']} returned; now {data['status']}.")


def _tool_clean(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.clean_tool(
        ctx.conn,
        ctx.require_actor(),
        args.tool,
        at=args.at,
        method=args.method,
        result=args.result,
    )
    return Result(data, f"Tool {data['code']} cleaning {args.result}; now {data['status']}.")


def _tool_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.retire_tool(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Tool {data['code']} retired.")


def _change_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Change"),
            ("person_code", "Person"),
            ("from_label", "From"),
            ("to_label", "To"),
            ("starts_at", "Starts"),
            ("available_seconds", "Window s"),
            ("required_seconds", "Needed s"),
            ("margin_seconds", "Margin s"),
            ("feasible", "Feasible"),
            ("status", "Status"),
        ],
    )


def _change_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.add_quick_change(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        person_code=args.person,
        from_label=args.from_label,
        to_label=args.to_label,
        starts_at=args.starts_at,
        available_seconds=args.available_seconds,
        performance_id=args.performance,
        notes=args.notes,
    )
    return Result(
        data,
        f"Quick change {data['code']} plotted: {data['from_label']} to"
        f" {data['to_label']} in {data['available_seconds']}s.",
    )


def _change_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = makeup.list_quick_changes(
        ctx.conn,
        production_code=args.production,
        status=args.status,
        performance_id=args.performance,
    )
    return Result(rows, _change_table(rows))


def _change_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.get_quick_change(ctx.conn, args.code)
    lines = [_change_table([data])]
    if data["steps"]:
        lines += [
            "",
            table(
                data["steps"],
                [
                    ("sequence", "#"),
                    ("description", "Step"),
                    ("seconds", "Seconds"),
                    ("artist_code", "Artist"),
                ],
            ),
        ]
    return Result(data, "\n".join(lines))


def _change_step(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.add_quick_change_step(
        ctx.conn,
        ctx.require_actor(),
        args.change,
        sequence=args.sequence,
        description=args.description,
        seconds=args.seconds,
        artist_code=args.artist,
    )
    return Result(
        data,
        f"Step {args.sequence} added to {data['code']};"
        f" {data['required_seconds']}s of {data['available_seconds']}s plotted.",
    )


def _change_verify(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.verify_quick_change(ctx.conn, ctx.require_actor(), args.code)
    return Result(
        data,
        f"Quick change {data['code']} verified with {data['margin_seconds']}s to spare.",
    )


def _change_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.cancel_quick_change(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Quick change {data['code']} cancelled.")


def _patch_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.patch_expiry_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = (
        [{**row, "state": "expiring"} for row in data["expiring"]]
        + [{**row, "state": "expired"} for row in data["expired"]]
        + [{**row, "state": "failed"} for row in data["failed"]]
    )
    text = table(
        rows,
        [
            ("person_code", "Person"),
            ("product_code", "Product"),
            ("result", "Result"),
            ("expires_on", "Expires"),
            ("state", "State"),
        ],
    )
    text += (
        f"\n{data['expiring_count']} expiring, {data['expired_count']} expired,"
        f" {data['failed_count']} failed (governing tests only)."
    )
    return Result(data, text)


def _stock_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.stock_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = [{**row, "state": "expired"} for row in data["expired_batches"]] + [
        {**row, "state": "expiring"} for row in data["expiring_batches"]
    ]
    text = table(
        rows,
        [
            ("code", "Batch"),
            ("product_code", "Product"),
            ("lot", "Lot"),
            ("expires_on", "Expires"),
            ("quantity_on_hand", "On hand"),
            ("state", "State"),
        ],
    )
    text += (
        f"\n{data['expired_count']} expired batch(es), {data['expiring_count']}"
        f" expiring, {data['low_stock_count']} product(s) low;"
        f" shelf value {format_cents(int(data['shelf_value_cents']))},"
        f" usable {format_cents(int(data['usable_value_cents']))}."
    )
    return Result(data, text)


def _plot(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.performance_plot(ctx.conn, args.performance)
    lines = [
        f"Makeup plot for {data['production_code']} performance"
        f" #{data['performance_id']} at {data['starts_at']} ({data['status']})",
        _session_table(data["sessions"]),
    ]
    if data["quick_changes"]:
        lines += ["", _change_table(data["quick_changes"])]
    lines.append(
        f"Product cost {format_cents(int(data['total_product_cost_cents']))};"
        f" {data['infeasible_changes']} infeasible change(s);"
        f" {len(data['chair_overlaps'])} chair overlap(s)."
    )
    return Result(data, "\n".join(lines))


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = makeup.digest(ctx.conn, at=args.at)
    lines = [
        f"Patch tests: {data['patch_expiring_count']} expiring,"
        f" {data['patch_expired_count']} expired, {data['patch_failed_count']} failed.",
        f"Stock: {data['stock_expired_count']} expired batch(es),"
        f" {data['stock_expiring_count']} expiring, {data['low_stock_count']} low;"
        f" shelf value {format_cents(int(data['shelf_value_cents']))}.",
        f"{data['dirty_tool_count']} dirty tool(s);"
        f" {data['infeasible_count']} infeasible quick change(s);"
        f" {data['sessions_next_24h']} session(s) in the next 24 hours.",
    ]
    if data["dirty_tools"]:
        lines += ["", _tool_table(data["dirty_tools"])]
    return Result(data, "\n".join(lines))
