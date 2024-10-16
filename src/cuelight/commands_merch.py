"""CLI commands for merchandise and programme retail."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import merch
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents, parse_percent_bp


def _product_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["price"] = format_cents(int(row["price_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Product"),
            ("name", "Name"),
            ("category", "Category"),
            ("status", "Status"),
            ("price", "Price"),
            ("total_units", "Units"),
            ("production_code", "Production"),
        ],
    )


def _sale_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["total"] = format_cents(int(row["total_cents"]))
        item["line_count"] = len(row["lines"])
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("sold_at", "Sold"),
            ("stall_code", "Stall"),
            ("payment_method", "Method"),
            ("line_count", "Lines"),
            ("total", "Total"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``merch`` command group."""
    group = add_group(subparsers, "merch", "Merchandise and programme retail")

    product = add_command(group, "product-add", "Register a product", _product_add)
    product.add_argument("code")
    product.add_argument("name")
    product.add_argument("category", choices=merch.PRODUCT_CATEGORIES)
    product.add_argument("price")
    product.add_argument("--cost", default="0")
    product.add_argument("--production", default="")
    product.add_argument("--family", default="")
    product.add_argument("--variant", default="")
    product.add_argument("--royalty-percent", default="0")
    product.add_argument("--tax-percent", default="0")
    product.add_argument("--reorder-level", type=int, default=0)

    products = add_command(group, "products", "List products", _product_list)
    products.add_argument("--status", choices=merch.PRODUCT_STATUSES)
    products.add_argument("--category", choices=merch.PRODUCT_CATEGORIES)
    products.add_argument("--production")

    product_status = add_command(group, "product-status", "Change product status", _product_status)
    product_status.add_argument("code")
    product_status.add_argument("status", choices=merch.PRODUCT_STATUSES)

    product_price = add_command(group, "product-price", "Change list price", _product_price)
    product_price.add_argument("code")
    product_price.add_argument("price")

    stall = add_command(group, "stall-add", "Open a stall", _stall_add)
    stall.add_argument("venue")
    stall.add_argument("code")
    stall.add_argument("name")
    stall.add_argument("--float", default="0")

    stalls = add_command(group, "stalls", "List stalls", _stall_list)
    stalls.add_argument("venue")

    stall_status = add_command(group, "stall-status", "Open/close a stall", _stall_status)
    stall_status.add_argument("venue")
    stall_status.add_argument("code")
    stall_status.add_argument("status", choices=merch.STALL_STATUSES)

    deliver = add_command(group, "deliver", "Deliver stock to a stall", _deliver)
    deliver.add_argument("venue")
    deliver.add_argument("stall")
    deliver.add_argument("product")
    deliver.add_argument("units", type=int)
    deliver.add_argument("delivered_on")
    deliver.add_argument("--unit-cost")
    deliver.add_argument("--note", default="")

    transfer = add_command(group, "transfer", "Move stock between stalls", _transfer)
    transfer.add_argument("venue")
    transfer.add_argument("from_stall")
    transfer.add_argument("to_stall")
    transfer.add_argument("product")
    transfer.add_argument("units", type=int)
    transfer.add_argument("moved_on")

    write_off = add_command(group, "write-off", "Write off stock", _write_off)
    write_off.add_argument("venue")
    write_off.add_argument("stall")
    write_off.add_argument("product")
    write_off.add_argument("units", type=int)
    write_off.add_argument("written_off_on")
    write_off.add_argument("reason")
    write_off.add_argument("approver")

    stock = add_command(group, "stock", "Stall shelf contents", _stock)
    stock.add_argument("venue")
    stock.add_argument("stall")

    movements = add_command(group, "movements", "Stock movement ledger", _movements)
    movements.add_argument("--product")

    sell = add_command(group, "sell", "Take a sale (lines as CODE:UNITS[:DISCOUNT%])", _sell)
    sell.add_argument("venue")
    sell.add_argument("stall")
    sell.add_argument("payment_method", choices=merch.PAYMENT_METHODS)
    sell.add_argument("sold_at")
    sell.add_argument("lines", nargs="+")
    sell.add_argument("--tendered", default="0")
    sell.add_argument("--performance-id", type=int)
    sell.add_argument("--seller", default="")
    sell.add_argument("--comp-reason", default="")
    sell.add_argument("--comp-authoriser", default="")

    sales = add_command(group, "sales", "List sales", _sale_list)
    sales.add_argument("--venue")
    sales.add_argument("--stall")
    sales.add_argument("--status", choices=merch.SALE_STATUSES)

    sale_show = add_command(group, "sale-show", "Show one sale", _sale_show)
    sale_show.add_argument("sale_id", type=int)

    refund = add_command(group, "refund", "Refund sale units", _refund)
    refund.add_argument("sale_id", type=int)
    refund.add_argument("product")
    refund.add_argument("units", type=int)
    refund.add_argument("refunded_on")
    refund.add_argument("--damaged", action="store_true")
    refund.add_argument("--reason", default="")

    void = add_command(group, "void", "Void a sale", _void)
    void.add_argument("sale_id", type=int)
    void.add_argument("reason")
    void.add_argument("authoriser")

    count = add_command(group, "count-start", "Start a stock count", _count_start)
    count.add_argument("venue")
    count.add_argument("stall")
    count.add_argument("counted_on")
    count.add_argument("counted_by")

    count_line = add_command(group, "count-line", "Record a counted line", _count_line)
    count_line.add_argument("count_id", type=int)
    count_line.add_argument("product")
    count_line.add_argument("counted_units", type=int)

    counts = add_command(group, "counts", "List stock counts", _count_list)
    counts.add_argument("--status", choices=merch.COUNT_STATUSES)

    count_post = add_command(group, "count-post", "Post a stock count", _count_post)
    count_post.add_argument("count_id", type=int)
    count_post.add_argument("approved_by")

    count_cancel = add_command(group, "count-cancel", "Cancel a stock count", _count_cancel)
    count_cancel.add_argument("count_id", type=int)

    takings = add_command(group, "takings", "Stall-day takings", _takings)
    takings.add_argument("venue")
    takings.add_argument("stall")
    takings.add_argument("on")

    add_command(group, "margin", "Product margin report", _margin)

    royalty = add_command(group, "royalty", "Royalty position", _royalty)
    royalty.add_argument("--production")

    settle = add_command(group, "royalty-settle", "Settle royalty due", _royalty_settle)
    settle.add_argument("production")
    settle.add_argument("amount")
    settle.add_argument("settled_on")
    settle.add_argument("reference")

    add_command(group, "low-stock", "Low stock report", _low_stock)


def _product_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.add_product(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        category=args.category,
        price_cents=parse_cents(args.price, "price"),
        cost_cents=parse_cents(args.cost, "cost"),
        production_code=args.production,
        family_code=args.family,
        variant=args.variant,
        royalty_bp=parse_percent_bp(args.royalty_percent, "royalty percent"),
        tax_bp=parse_percent_bp(args.tax_percent, "tax percent"),
        reorder_level=args.reorder_level,
    )
    return Result(data, f"Product {data['code']} registered (draft).")


def _product_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = merch.list_products(
        ctx.conn, status=args.status, category=args.category, production_code=args.production
    )
    return Result(rows, _product_table(rows))


def _product_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.set_product_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Product {data['code']} is now {data['status']}.")


def _product_price(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.set_product_price(
        ctx.conn, ctx.require_actor(), args.code, parse_cents(args.price, "price")
    )
    return Result(data, f"Product {data['code']} now {format_cents(int(data['price_cents']))}.")


def _stall_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.add_stall(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        code=args.code,
        name=args.name,
        float_cents=parse_cents(args.float, "float"),
    )
    return Result(data, f"Stall {data['code']} open at {data['venue_code']}.")


def _stall_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = merch.list_stalls(ctx.conn, args.venue)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Stall"),
                ("name", "Name"),
                ("status", "Status"),
                ("units_on_shelf", "Units"),
                ("stock_value_cents", "Stock value (cents)"),
            ],
        ),
    )


def _stall_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.set_stall_status(ctx.conn, ctx.require_actor(), args.venue, args.code, args.status)
    return Result(data, f"Stall {data['code']} is now {data['status']}.")


def _deliver(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.deliver_stock(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.stall,
        args.product,
        units=args.units,
        delivered_on=args.delivered_on,
        unit_cost_cents=(parse_cents(args.unit_cost, "unit cost") if args.unit_cost else None),
        note=args.note,
    )
    return Result(
        data,
        f"Delivered {data['units']} x {data['product_code']} to {data['stall_code']};"
        f" {data['on_hand']} on hand.",
    )


def _transfer(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.transfer_stock(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.from_stall,
        args.to_stall,
        args.product,
        units=args.units,
        moved_on=args.moved_on,
    )
    return Result(
        data,
        f"Moved {data['units']} x {data['product_code']}"
        f" {data['from_stall']} -> {data['to_stall']}.",
    )


def _write_off(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.write_off_stock(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.stall,
        args.product,
        units=args.units,
        written_off_on=args.written_off_on,
        reason=args.reason,
        approver=args.approver,
    )
    return Result(
        data,
        f"Wrote off {data['units']} x {data['product_code']}"
        f" ({format_cents(int(data['value_cents']))} at cost).",
    )


def _stock(ctx: Context, args: argparse.Namespace) -> Result:
    rows = merch.stall_stock(ctx.conn, args.venue, args.stall)
    return Result(
        rows,
        table(
            rows,
            [
                ("product_code", "Product"),
                ("name", "Name"),
                ("units", "Units"),
                ("reorder_level", "Reorder"),
                ("low_stock", "Low"),
                ("status", "Status"),
            ],
        ),
    )


def _movements(ctx: Context, args: argparse.Namespace) -> Result:
    rows = merch.list_movements(ctx.conn, product_code=args.product)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("moved_on", "On"),
                ("stall_code", "Stall"),
                ("product_code", "Product"),
                ("kind", "Kind"),
                ("units", "Units"),
                ("note", "Note"),
            ],
        ),
    )


def _parse_lines(specs: list[str]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for spec in specs:
        parts = spec.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(f"line {spec!r} must be CODE:UNITS[:DISCOUNT%]")
        line: dict[str, Any] = {"product_code": parts[0], "units": int(parts[1])}
        if len(parts) == 3:
            line["discount_bp"] = parse_percent_bp(parts[2], "discount percent")
        lines.append(line)
    return lines


def _sell(ctx: Context, args: argparse.Namespace) -> Result:
    try:
        lines = _parse_lines(args.lines)
    except ValueError as exc:
        from cuelight.errors import ValidationError

        raise ValidationError(str(exc), code="bad_sale_line") from None
    data = merch.sell(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.stall,
        lines=lines,
        payment_method=args.payment_method,
        sold_at=args.sold_at,
        tendered_cents=parse_cents(args.tendered, "tendered"),
        performance_id=args.performance_id,
        seller=args.seller,
        comp_reason=args.comp_reason,
        comp_authoriser=args.comp_authoriser,
    )
    return Result(
        data,
        f"Sale {data['id']}: {format_cents(int(data['total_cents']))}"
        f" by {data['payment_method']}, change"
        f" {format_cents(int(data['change_cents']))}.",
    )


def _sale_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = merch.list_sales(
        ctx.conn, venue_code=args.venue, stall_code=args.stall, status=args.status
    )
    return Result(rows, _sale_table(rows))


def _sale_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.get_sale(ctx.conn, args.sale_id)
    return Result(data, _sale_table([data]))


def _refund(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.refund_line(
        ctx.conn,
        ctx.require_actor(),
        args.sale_id,
        args.product,
        units=args.units,
        refunded_on=args.refunded_on,
        damaged=args.damaged,
        reason=args.reason,
    )
    return Result(
        data,
        f"Refunded {data['units']} x {data['product_code']}:"
        f" {format_cents(int(data['refund_cents']))}; sale {data['sale_status']}.",
    )


def _void(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.void_sale(
        ctx.conn,
        ctx.require_actor(),
        args.sale_id,
        reason=args.reason,
        authoriser=args.authoriser,
    )
    return Result(data, f"Sale {data['id']} voided.")


def _count_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.start_count(
        ctx.conn,
        ctx.require_actor(),
        args.venue,
        args.stall,
        counted_on=args.counted_on,
        counted_by=args.counted_by,
    )
    return Result(
        data, f"Count {data['id']} open at {data['stall_code']} ({len(data['lines'])} lines)."
    )


def _count_line(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.record_count_line(
        ctx.conn,
        ctx.require_actor(),
        args.count_id,
        args.product,
        counted_units=args.counted_units,
    )
    return Result(
        data,
        f"Count {data['id']}: variance {data['variance_units']} unit(s),"
        f" {format_cents(int(data['variance_value_cents']))} at cost.",
    )


def _count_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = merch.list_counts(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("stall_code", "Stall"),
                ("counted_on", "On"),
                ("counted_by", "Counted by"),
                ("variance_units", "Variance"),
                ("status", "Status"),
            ],
        ),
    )


def _count_post(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.post_count(
        ctx.conn, ctx.require_actor(), args.count_id, approved_by=args.approved_by
    )
    return Result(
        data,
        f"Count {data['id']} posted; variance {data['variance_units']} unit(s).",
    )


def _count_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.cancel_count(ctx.conn, ctx.require_actor(), args.count_id)
    return Result(data, f"Count {data['id']} cancelled.")


def _takings(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.takings_report(ctx.conn, args.venue, args.stall, on=args.on)
    methods = (
        ", ".join(
            f"{name} {format_cents(int(v['total_cents']))}"
            for name, v in sorted(data["by_method"].items())
        )
        or "no sales"
    )
    return Result(
        data,
        f"{data['stall_code']} {data['on']}: {methods}; refunds"
        f" {format_cents(int(data['refunds_cents']))}; expected cash"
        f" {format_cents(int(data['expected_cash_cents']))}"
        f" (float {format_cents(int(data['float_cents']))}).",
    )


def _margin(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.margin_report(ctx.conn)
    shown = []
    for row in data["products"]:
        item = dict(row)
        item["net"] = format_cents(int(row["net_kept_cents"]))
        item["margin"] = format_cents(int(row["margin_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("product_code", "Product"),
            ("units_kept", "Kept"),
            ("net", "Net kept"),
            ("margin", "Margin"),
        ],
    )
    return Result(data, text)


def _royalty(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.royalty_report(ctx.conn, production_code=args.production)
    shown = []
    for row in data["productions"]:
        item = dict(row)
        item["due"] = format_cents(int(row["due_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("production_code", "Production"),
            ("accrued_cents", "Accrued (cents)"),
            ("settled_cents", "Settled (cents)"),
            ("due", "Due"),
        ],
    )
    return Result(data, text, exit_code=1 if data["due_cents"] > 0 else 0)


def _royalty_settle(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.settle_royalty(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        amount_cents=parse_cents(args.amount, "amount"),
        settled_on=args.settled_on,
        reference=args.reference,
    )
    return Result(
        data,
        f"Royalty settled {format_cents(int(data['amount_cents']))}"
        f" for {data['production_code']};"
        f" {format_cents(int(data['due_after_cents']))} still due.",
    )


def _low_stock(ctx: Context, args: argparse.Namespace) -> Result:
    data = merch.low_stock_report(ctx.conn)
    text = table(
        data["low"],
        [
            ("venue_code", "Venue"),
            ("stall_code", "Stall"),
            ("product_code", "Product"),
            ("units", "Units"),
            ("reorder_level", "Reorder"),
        ],
    )
    return Result(data, text, exit_code=1 if data["count"] else 0)
