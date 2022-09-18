"""CLI commands for concessions: products, batches, sales, wastage."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import concessions
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents, parse_percent_bp


def _product_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for product in rows:
        row = dict(product)
        row["price"] = format_cents(int(product["price_cents"]))
        row["cost"] = format_cents(int(product["cost_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("category", "Category"),
            ("price", "Price"),
            ("cost", "Cost"),
            ("margin_percent", "Margin %"),
            ("on_hand", "On hand"),
            ("reorder_level", "Reorder"),
            ("units_sold", "Sold"),
            ("status", "Status"),
        ],
    )


def _batch_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for batch in rows:
        row = dict(batch)
        row["unit_cost"] = format_cents(int(batch["unit_cost_cents"]))
        row["value"] = format_cents(int(batch["value_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("product_code", "Product"),
            ("batch_code", "Batch"),
            ("quantity_received", "Received"),
            ("quantity_remaining", "Remaining"),
            ("unit_cost", "Unit cost"),
            ("value", "Value"),
            ("received_on", "Received on"),
            ("expires_on", "Expires"),
            ("supplier", "Supplier"),
        ],
    )


def _sale_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for sale in rows:
        row = dict(sale)
        row["total"] = format_cents(int(sale["total_cents"]))
        row["discount"] = format_cents(int(sale["discount_cents"]))
        row["margin"] = format_cents(int(sale["margin_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("sold_on", "Sold"),
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("units", "Units"),
            ("discount", "Discount"),
            ("total", "Total"),
            ("margin", "Margin"),
            ("payment_method", "Payment"),
            ("status", "Status"),
        ],
    )


def _summary_text(summary: dict[str, Any]) -> str:
    return (
        f"{summary['transactions']} sale(s), {summary['units']} unit(s);"
        f" revenue {format_cents(int(summary['revenue_cents']))},"
        f" cost {format_cents(int(summary['cost_cents']))},"
        f" margin {format_cents(int(summary['margin_cents']))}"
        f" ({summary['margin_percent']}%)"
    )


def register(subparsers: Any) -> None:
    """Register the ``concessions`` command group."""
    group = add_group(subparsers, "concessions", "Bar/merch products, batches, sales, wastage")

    product_add = add_command(group, "product-add", "Add a product", _product_add)
    product_add.add_argument("code")
    product_add.add_argument("name")
    product_add.add_argument("category", choices=concessions.CATEGORIES)
    product_add.add_argument("price")
    product_add.add_argument("--cost", default="0")
    product_add.add_argument("--perishable", action="store_true")
    product_add.add_argument("--reorder-level", type=int, default=0)
    product_add.add_argument("--unit", default="each")

    product_status = add_command(
        group, "product-status", "Retire/reactivate a product", _product_status
    )
    product_status.add_argument("code")
    product_status.add_argument("status", choices=concessions.PRODUCT_STATUSES)

    product_price = add_command(group, "product-price", "Reprice a product", _product_price)
    product_price.add_argument("code")
    product_price.add_argument("--price")
    product_price.add_argument("--cost")
    product_price.add_argument("--reorder-level", type=int)

    product_list = add_command(group, "product-list", "List products", _product_list)
    product_list.add_argument("--category", choices=concessions.CATEGORIES)
    product_list.add_argument("--status", choices=concessions.PRODUCT_STATUSES)

    batch_add = add_command(group, "batch-add", "Receive a stock batch", _batch_add)
    batch_add.add_argument("product")
    batch_add.add_argument("batch_code")
    batch_add.add_argument("quantity", type=int)
    batch_add.add_argument("received_on")
    batch_add.add_argument("--unit-cost")
    batch_add.add_argument("--expires-on")
    batch_add.add_argument("--supplier", default="")

    batch_list = add_command(group, "batch-list", "List a product's batches", _batch_list)
    batch_list.add_argument("product")
    batch_list.add_argument("--include-empty", action="store_true")

    sell = add_command(group, "sell", "Record a sale (CODE:QTY,...)", _sell)
    sell.add_argument("items", help="comma list like WINE:2,PROG:1")
    sell.add_argument("sold_on")
    sell.add_argument("--performance", type=int)
    sell.add_argument("--payment", choices=concessions.PAYMENT_METHODS, default="card")
    sell.add_argument("--discount-percent", default="0")

    sale_list = add_command(group, "sale-list", "List sales", _sale_list)
    sale_list.add_argument("--performance", type=int)
    sale_list.add_argument("--since")
    sale_list.add_argument("--until")

    sale_refund = add_command(group, "sale-refund", "Refund and restock a sale", _sale_refund)
    sale_refund.add_argument("sale_id", type=int)
    sale_refund.add_argument("refunded_on")
    sale_refund.add_argument("--reason", default="")

    waste = add_command(group, "waste", "Write stock off", _waste)
    waste.add_argument("product")
    waste.add_argument("quantity", type=int)
    waste.add_argument("reason", choices=concessions.WASTAGE_REASONS)
    waste.add_argument("recorded_on")
    waste.add_argument("--batch")
    waste.add_argument("--note", default="")

    waste_list = add_command(group, "waste-list", "List wastage", _waste_list)
    waste_list.add_argument("--product")

    stock = add_command(group, "stock", "Stock position and low-stock alerts", _stock)
    stock.add_argument("as_of")

    expiry = add_command(group, "expiry", "Expired/expiring batches", _expiry)
    expiry.add_argument("as_of")
    expiry.add_argument("--within-days", type=int, default=7)

    report = add_command(group, "report", "Concession reports", _report)
    report.add_argument("kind", choices=("performance", "production", "period", "best"))
    report.add_argument("--performance", type=int)
    report.add_argument("--production")
    report.add_argument("--since")
    report.add_argument("--until")
    report.add_argument("--limit", type=int, default=10)


def _product_add(ctx: Context, args: argparse.Namespace) -> Result:
    product = concessions.add_product(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        category=args.category,
        price_cents=parse_cents(args.price, "price"),
        cost_cents=parse_cents(args.cost, "cost"),
        perishable=args.perishable,
        reorder_level=args.reorder_level,
        unit=args.unit,
    )
    return Result(product, _product_table([product]))


def _product_status(ctx: Context, args: argparse.Namespace) -> Result:
    product = concessions.set_product_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(product, _product_table([product]))


def _product_price(ctx: Context, args: argparse.Namespace) -> Result:
    product = concessions.set_product_price(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        price_cents=parse_cents(args.price, "price") if args.price else None,
        cost_cents=parse_cents(args.cost, "cost") if args.cost else None,
        reorder_level=args.reorder_level,
    )
    return Result(product, _product_table([product]))


def _product_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = concessions.list_products(ctx.conn, category=args.category, status=args.status)
    return Result(rows, _product_table(rows))


def _batch_add(ctx: Context, args: argparse.Namespace) -> Result:
    batch = concessions.add_batch(
        ctx.conn,
        ctx.require_actor(),
        args.product,
        batch_code=args.batch_code,
        quantity=args.quantity,
        received_on=args.received_on,
        unit_cost_cents=parse_cents(args.unit_cost, "unit cost") if args.unit_cost else None,
        expires_on=args.expires_on,
        supplier=args.supplier,
    )
    return Result(batch, _batch_table([batch]))


def _batch_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = concessions.list_batches(ctx.conn, args.product, include_empty=args.include_empty)
    return Result(rows, _batch_table(rows))


def _parse_items(text: str) -> list[tuple[str, int]]:
    items: list[tuple[str, int]] = []
    for part in text.split(","):
        code, colon, quantity = part.strip().partition(":")
        if not colon or not quantity.strip().isdigit():
            raise ValidationError("items must look like CODE:QTY,CODE:QTY", code="bad_items")
        items.append((code.strip(), int(quantity)))
    return items


def _sell(ctx: Context, args: argparse.Namespace) -> Result:
    sale = concessions.sell(
        ctx.conn,
        ctx.require_actor(),
        items=_parse_items(args.items),
        sold_on=args.sold_on,
        performance_id=args.performance,
        payment_method=args.payment,
        discount_bp=parse_percent_bp(args.discount_percent, "discount"),
    )
    return Result(sale, _sale_table([sale]))


def _sale_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = concessions.list_sales(
        ctx.conn, performance_id=args.performance, since=args.since, until=args.until
    )
    return Result(rows, _sale_table(rows))


def _sale_refund(ctx: Context, args: argparse.Namespace) -> Result:
    sale = concessions.refund_sale(
        ctx.conn,
        ctx.require_actor(),
        args.sale_id,
        refunded_on=args.refunded_on,
        reason=args.reason,
    )
    return Result(sale, _sale_table([sale]))


def _waste(ctx: Context, args: argparse.Namespace) -> Result:
    result = concessions.record_wastage(
        ctx.conn,
        ctx.require_actor(),
        args.product,
        quantity=args.quantity,
        reason=args.reason,
        recorded_on=args.recorded_on,
        batch_code=args.batch,
        note=args.note,
    )
    text = (
        f"Wasted {args.quantity} {result['code']} ({args.reason}),"
        f" cost {format_cents(int(result['wastage_cost_cents']))};"
        f" {result['on_hand']} left on hand"
    )
    return Result(result, text)


def _waste_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = concessions.list_wastage(ctx.conn, product_code=args.product)
    shown = []
    for record in rows:
        row = dict(record)
        row["cost"] = format_cents(int(record["cost_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("id", "ID"),
            ("product_code", "Product"),
            ("batch_code", "Batch"),
            ("quantity", "Qty"),
            ("reason", "Reason"),
            ("cost", "Cost"),
            ("recorded_on", "Recorded"),
        ],
    )
    return Result(rows, text)


def _stock(ctx: Context, args: argparse.Namespace) -> Result:
    report = concessions.stock_report(ctx.conn, as_of=args.as_of)
    rows = report["products"]
    text = table(
        rows,
        [
            ("code", "Code"),
            ("category", "Category"),
            ("on_hand", "On hand"),
            ("sellable", "Sellable"),
            ("expired", "Expired"),
            ("reorder_level", "Reorder"),
            ("low_stock", "Low"),
        ],
    )
    text += f"\nStock value: {format_cents(int(report['stock_value_cents']))}"
    if report["low_stock"]:
        codes = ", ".join(str(p["code"]) for p in report["low_stock"])
        text += f"\nLow stock: {codes}"
    return Result(report, text)


def _expiry(ctx: Context, args: argparse.Namespace) -> Result:
    report = concessions.expiry_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    text = _batch_table(report["batches"])
    text += f"\nAt-risk value: {format_cents(int(report['at_risk_value_cents']))}"
    return Result(report, text)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "performance":
        if args.performance is None:
            raise ValidationError("performance report needs --performance", code="id_required")
        summary = concessions.performance_report(ctx.conn, args.performance)
        return Result(summary, _summary_text(summary))
    if args.kind == "production":
        if not args.production:
            raise ValidationError("production report needs --production", code="code_required")
        summary = concessions.production_report(ctx.conn, args.production)
        text = _summary_text(summary)
        rows = []
        for performance in summary["performances"]:
            row = dict(performance)
            row["revenue"] = format_cents(int(performance["revenue_cents"]))
            rows.append(row)
        text += "\n" + table(
            rows,
            [
                ("performance_id", "Performance"),
                ("starts_at", "Starts"),
                ("transactions", "Sales"),
                ("revenue", "Revenue"),
            ],
        )
        return Result(summary, text)
    if not args.since or not args.until:
        raise ValidationError(
            "period/best reports need --since and --until", code="window_required"
        )
    if args.kind == "period":
        summary = concessions.period_report(ctx.conn, since=args.since, until=args.until)
        text = _summary_text(summary)
        text += (
            f"\nWastage {summary['wastage_units']} unit(s),"
            f" {format_cents(int(summary['wastage_cost_cents']))};"
            f" margin after wastage"
            f" {format_cents(int(summary['margin_after_wastage_cents']))}"
        )
        return Result(summary, text)
    sellers = concessions.best_sellers(
        ctx.conn, since=args.since, until=args.until, limit=args.limit
    )
    rows = []
    for seller in sellers:
        row = dict(seller)
        row["line_total"] = format_cents(int(seller["line_total_cents"]))
        row["margin"] = format_cents(int(seller["margin_cents"]))
        rows.append(row)
    text = table(
        rows,
        [
            ("product_code", "Product"),
            ("name", "Name"),
            ("category", "Category"),
            ("units", "Units"),
            ("line_total", "Line total"),
            ("margin", "Margin"),
        ],
    )
    return Result(sellers, text)
