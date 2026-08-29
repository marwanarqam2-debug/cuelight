"""Concessions and merchandise: products, batches, sales, wastage.

This is the foyer till, distinct from props/costume stock: **products**
(bar, snack, merch, programme) carry a cost and a selling price, a
reorder level and a perishable flag. Stock arrives in **batches** with
their own unit cost and, for perishables, an expiry date. Sellable
stock on a date is what remains in unexpired batches; expired stock
stays on the books until it is written off as wastage.

A **sale** is recorded against a performance (or standalone) with a
payment method and an optional percentage discount (comps are free).
Selling allocates stock first-expiry-first-out across batches, so the
cost of a sale is the real batch cost of what left the shelf, and a
sale that cannot be filled from sellable stock is refused whole —
never part-sold. Refunding a sale restocks its exact batches.

**Wastage** writes stock off by reason (spoilage, breakage, expiry,
theft) from a named batch or FIFO, valued at batch cost. Reports
cover low stock against reorder levels, expiry risk, stock
valuation, best sellers, and revenue/cost/margin per performance,
production or period, split by category and payment method.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, boxoffice, productions, records
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    apply_bp,
    bounded_int,
    clean_code,
    clean_text,
    parse_date,
)
from cuelight.validation import (
    choice as _choice,
)

CATEGORIES = ("bar", "snack", "merch", "programme", "other")
PAYMENT_METHODS = ("cash", "card", "contactless", "comp")
WASTAGE_REASONS = ("spoilage", "breakage", "expiry", "theft", "other")
PRODUCT_STATUSES = ("active", "retired")


# ----------------------------------------------------------------- products


def _product_view(conn: sqlite3.Connection, product_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT p.*,
               (SELECT COALESCE(SUM(quantity_remaining), 0) FROM concession_batches b
                 WHERE b.product_id = p.id) AS on_hand,
               (SELECT COUNT(*) FROM concession_batches b
                 WHERE b.product_id = p.id AND b.quantity_remaining > 0) AS batches,
               (SELECT COALESCE(SUM(l.quantity), 0) FROM concession_sale_lines l
                 JOIN concession_sales s ON s.id = l.sale_id
                 WHERE l.product_id = p.id AND s.status = 'completed') AS units_sold,
               (SELECT COALESCE(SUM(w.quantity), 0) FROM concession_wastage w
                 WHERE w.product_id = p.id) AS units_wasted
          FROM concession_products p WHERE p.id = ?
        """,
        (product_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"concession product #{product_id} not found", code="product_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["perishable"] = bool(result["perishable"])
    result["margin_cents"] = int(result["price_cents"]) - int(result["cost_cents"])
    result["margin_percent"] = (
        round(100.0 * int(result["margin_cents"]) / int(result["price_cents"]), 1)
        if int(result["price_cents"])
        else None
    )
    return result


def get_product(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one concession product by code with stock figures."""
    row = conn.execute(
        "SELECT id FROM concession_products WHERE code = ?",
        (clean_code(code, "product code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"concession product {code} not found", code="product_not_found")
    return _product_view(conn, int(row["id"]))


def add_product(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    price_cents: int,
    cost_cents: int = 0,
    perishable: bool = False,
    reorder_level: int = 0,
    unit: str = "each",
) -> dict[str, Any]:
    """Add a sellable product with cost/price and a reorder level."""
    _choice(category, CATEGORIES, "category")
    product_code = clean_code(code, "product code")
    bounded_int(price_cents, "price", minimum=0, maximum=100_000_000)
    bounded_int(cost_cents, "cost", minimum=0, maximum=100_000_000)
    bounded_int(reorder_level, "reorder_level", minimum=0, maximum=1_000_000)
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM concession_products WHERE code = ?", (product_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"concession product {product_code} already exists", code="product_exists"
            )
        cursor = conn.execute(
            "INSERT INTO concession_products (code, name, category, cost_cents,"
            " price_cents, perishable, reorder_level, unit)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                product_code,
                clean_text(name, "name"),
                category,
                cost_cents,
                price_cents,
                int(perishable),
                reorder_level,
                clean_text(unit, "unit", max_length=40),
            ),
        )
        product_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "concessions.product_add",
            "concession_product",
            product_id,
            {"code": product_code, "category": category},
        )
    return _product_view(conn, product_id)


def set_product_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Retire or reactivate a product; retired products do not sell."""
    _choice(status, PRODUCT_STATUSES, "status")
    with mutate(conn):
        product = get_product(conn, code)
        conn.execute(
            "UPDATE concession_products SET status = ? WHERE id = ?",
            (status, int(product["id"])),
        )
        audit.record(
            conn,
            actor,
            "concessions.product_status",
            "concession_product",
            int(product["id"]),
            {"status": status},
        )
    return _product_view(conn, int(product["id"]))


def set_product_price(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    price_cents: int | None = None,
    cost_cents: int | None = None,
    reorder_level: int | None = None,
) -> dict[str, Any]:
    """Reprice a product (future sales only; history keeps its price)."""
    if price_cents is None and cost_cents is None and reorder_level is None:
        raise ValidationError("nothing to update", code="no_change")
    with mutate(conn):
        product = get_product(conn, code)
        updates: dict[str, int] = {}
        if price_cents is not None:
            updates["price_cents"] = bounded_int(
                price_cents, "price", minimum=0, maximum=100_000_000
            )
        if cost_cents is not None:
            updates["cost_cents"] = bounded_int(cost_cents, "cost", minimum=0, maximum=100_000_000)
        if reorder_level is not None:
            updates["reorder_level"] = bounded_int(
                reorder_level, "reorder_level", minimum=0, maximum=1_000_000
            )
        assignments = records.assignments_sql(
            updates, frozenset({"cost_cents", "price_cents", "reorder_level"})
        )
        conn.execute(
            f"UPDATE concession_products SET {assignments} WHERE id = ?",
            (*updates.values(), int(product["id"])),
        )
        audit.record(
            conn,
            actor,
            "concessions.product_price",
            "concession_product",
            int(product["id"]),
            updates,
        )
    return _product_view(conn, int(product["id"]))


def list_products(
    conn: sqlite3.Connection, *, category: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List products, optionally by category/status."""
    clauses: list[str] = []
    params: list[Any] = []
    if category is not None:
        clauses.append("category = ?")
        params.append(_choice(category, CATEGORIES, "category"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, PRODUCT_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM concession_products {where} ORDER BY category, code", params
    ).fetchall()
    return [_product_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ batches


def sellable_stock(conn: sqlite3.Connection, product_id: int, as_of: str) -> int:
    """Units in unexpired batches on a date."""
    row = conn.execute(
        "SELECT COALESCE(SUM(quantity_remaining), 0) AS total FROM concession_batches"
        " WHERE product_id = ? AND (expires_on IS NULL OR expires_on >= ?)",
        (product_id, as_of),
    ).fetchone()
    return int(row["total"])


def add_batch(
    conn: sqlite3.Connection,
    actor: str,
    product_code: str,
    *,
    batch_code: str,
    quantity: int,
    received_on: str,
    unit_cost_cents: int | None = None,
    expires_on: str | None = None,
    supplier: str = "",
) -> dict[str, Any]:
    """Receive a stock batch; perishables must carry an expiry date."""
    bounded_int(quantity, "quantity", minimum=1, maximum=10_000_000)
    received = parse_date(received_on, "received_on")
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    if expires is not None and expires < received:
        raise ValidationError("expires_on is before received_on", code="bad_date_range")
    with mutate(conn):
        product = get_product(conn, product_code)
        if product["perishable"] and expires is None:
            raise ValidationError(
                f"{product['code']} is perishable; a batch needs --expires-on",
                code="expiry_required",
            )
        cost = (
            bounded_int(unit_cost_cents, "unit cost", minimum=0, maximum=100_000_000)
            if unit_cost_cents is not None
            else int(product["cost_cents"])
        )
        code = clean_code(batch_code, "batch code")
        clash = conn.execute(
            "SELECT id FROM concession_batches WHERE product_id = ? AND batch_code = ?",
            (int(product["id"]), code),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"batch {code} already exists for {product['code']}", code="batch_exists"
            )
        cursor = conn.execute(
            "INSERT INTO concession_batches (product_id, batch_code, quantity_received,"
            " quantity_remaining, unit_cost_cents, received_on, expires_on, supplier)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(product["id"]),
                code,
                quantity,
                quantity,
                cost,
                received.isoformat(),
                expires.isoformat() if expires else None,
                clean_text(supplier, "supplier", allow_empty=True),
            ),
        )
        batch_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "concessions.batch_add",
            "concession_product",
            int(product["id"]),
            {"batch_id": batch_id, "quantity": quantity},
        )
    return _batch_view(conn, batch_id)


def _batch_view(conn: sqlite3.Connection, batch_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, p.code AS product_code, p.name AS product_name"
        " FROM concession_batches b JOIN concession_products p ON p.id = b.product_id"
        " WHERE b.id = ?",
        (batch_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"concession batch #{batch_id} not found", code="batch_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["value_cents"] = int(result["quantity_remaining"]) * int(result["unit_cost_cents"])
    return result


def list_batches(
    conn: sqlite3.Connection, product_code: str, *, include_empty: bool = False
) -> list[dict[str, Any]]:
    """A product's batches in FIFO (first-expiry-first-out) order."""
    product = get_product(conn, product_code)
    where = "" if include_empty else "AND quantity_remaining > 0"
    rows = conn.execute(
        f"SELECT id FROM concession_batches WHERE product_id = ? {where}"
        " ORDER BY (expires_on IS NULL), expires_on, received_on, id",
        (int(product["id"]),),
    ).fetchall()
    return [_batch_view(conn, int(row["id"])) for row in rows]


def _fifo_batches(
    conn: sqlite3.Connection, product_id: int, *, as_of: str | None
) -> list[dict[str, Any]]:
    """Batches with stock in allocation order; ``as_of`` skips expired."""
    clauses = "product_id = ? AND quantity_remaining > 0"
    params: list[Any] = [product_id]
    if as_of is not None:
        clauses += " AND (expires_on IS NULL OR expires_on >= ?)"
        params.append(as_of)
    rows = conn.execute(
        f"SELECT * FROM concession_batches WHERE {clauses}"
        " ORDER BY (expires_on IS NULL), expires_on, received_on, id",
        params,
    ).fetchall()
    return rows_list(rows)


# -------------------------------------------------------------------- sales


def _sale_view(conn: sqlite3.Connection, sale_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code FROM concession_sales s"
        " LEFT JOIN performances pf ON pf.id = s.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE s.id = ?",
        (sale_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"concession sale #{sale_id} not found", code="sale_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    lines = conn.execute(
        "SELECT l.*, p.code AS product_code, p.name AS product_name, p.category"
        " FROM concession_sale_lines l JOIN concession_products p ON p.id = l.product_id"
        " WHERE l.sale_id = ? ORDER BY l.id",
        (sale_id,),
    ).fetchall()
    result["lines"] = rows_list(lines)
    result["units"] = sum(int(line["quantity"]) for line in result["lines"])
    result["margin_cents"] = int(result["total_cents"]) - int(result["cost_cents"])
    return result


def get_sale(conn: sqlite3.Connection, sale_id: int) -> dict[str, Any]:
    """Fetch one sale with its lines."""
    return _sale_view(conn, sale_id)


def sell(
    conn: sqlite3.Connection,
    actor: str,
    *,
    items: list[tuple[str, int]],
    sold_on: str,
    performance_id: int | None = None,
    payment_method: str = "card",
    discount_bp: int = 0,
) -> dict[str, Any]:
    """Record a sale, allocating FIFO batch stock or refusing whole."""
    _choice(payment_method, PAYMENT_METHODS, "payment_method")
    bounded_int(discount_bp, "discount", minimum=0, maximum=10_000)
    day = parse_date(sold_on, "sold_on")
    if not items:
        raise ValidationError("a sale needs at least one item", code="no_items")
    with mutate(conn):
        if performance_id is not None:
            boxoffice.get_performance(conn, performance_id)
        merged: dict[str, int] = {}
        for code, quantity in items:
            bounded_int(quantity, "quantity", minimum=1, maximum=1_000_000)
            merged[clean_code(code, "product code")] = (
                merged.get(clean_code(code, "product code"), 0) + quantity
            )
        # Plan every allocation before touching stock: all or nothing.
        plan: list[tuple[dict[str, Any], int, list[tuple[dict[str, Any], int]]]] = []
        subtotal = 0
        cost_total = 0
        for code, quantity in merged.items():
            product = get_product(conn, code)
            if product["status"] != "active":
                raise StateError(f"product {code} is retired", code="product_retired")
            available = sellable_stock(conn, int(product["id"]), day.isoformat())
            if quantity > available:
                raise ConflictError(
                    f"only {available} sellable {code} on {day.isoformat()};"
                    f" cannot sell {quantity}",
                    code="insufficient_stock",
                )
            allocations: list[tuple[dict[str, Any], int]] = []
            left = quantity
            for batch in _fifo_batches(conn, int(product["id"]), as_of=day.isoformat()):
                if left == 0:
                    break
                take = min(left, int(batch["quantity_remaining"]))
                allocations.append((batch, take))
                cost_total += take * int(batch["unit_cost_cents"])
                left -= take
            subtotal += quantity * int(product["price_cents"])
            plan.append((product, quantity, allocations))
        if payment_method == "comp":
            discount = subtotal
            discount_bp = 10_000
        else:
            discount = apply_bp(subtotal, discount_bp)
        cursor = conn.execute(
            "INSERT INTO concession_sales (performance_id, sold_on, payment_method,"
            " subtotal_cents, discount_bp, discount_cents, total_cents, cost_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                day.isoformat(),
                payment_method,
                subtotal,
                discount_bp,
                discount,
                subtotal - discount,
                cost_total,
            ),
        )
        sale_id = int(cursor.lastrowid or 0)
        for product, quantity, allocations in plan:
            line_cursor = conn.execute(
                "INSERT INTO concession_sale_lines (sale_id, product_id, quantity,"
                " unit_price_cents, line_total_cents) VALUES (?, ?, ?, ?, ?)",
                (
                    sale_id,
                    int(product["id"]),
                    quantity,
                    int(product["price_cents"]),
                    quantity * int(product["price_cents"]),
                ),
            )
            line_id = int(line_cursor.lastrowid or 0)
            for batch, take in allocations:
                conn.execute(
                    "UPDATE concession_batches"
                    " SET quantity_remaining = quantity_remaining - ? WHERE id = ?",
                    (take, int(batch["id"])),
                )
                conn.execute(
                    "INSERT INTO concession_allocations (sale_line_id, batch_id,"
                    " quantity, unit_cost_cents) VALUES (?, ?, ?, ?)",
                    (line_id, int(batch["id"]), take, int(batch["unit_cost_cents"])),
                )
        audit.record(
            conn,
            actor,
            "concessions.sell",
            "concession_sale",
            sale_id,
            {"total_cents": subtotal - discount, "items": len(plan)},
        )
    return _sale_view(conn, sale_id)


def refund_sale(
    conn: sqlite3.Connection,
    actor: str,
    sale_id: int,
    *,
    refunded_on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Refund a sale, restocking the exact batches it drew from."""
    day = parse_date(refunded_on, "refunded_on")
    with mutate(conn):
        sale = _sale_view(conn, sale_id)
        if sale["status"] != "completed":
            raise StateError(f"sale #{sale_id} is {sale['status']}", code="not_refundable")
        allocations = conn.execute(
            "SELECT a.batch_id, a.quantity FROM concession_allocations a"
            " JOIN concession_sale_lines l ON l.id = a.sale_line_id WHERE l.sale_id = ?",
            (sale_id,),
        ).fetchall()
        for allocation in allocations:
            conn.execute(
                "UPDATE concession_batches"
                " SET quantity_remaining = quantity_remaining + ? WHERE id = ?",
                (int(allocation["quantity"]), int(allocation["batch_id"])),
            )
        conn.execute(
            "UPDATE concession_sales SET status = 'refunded', refunded_on = ?,"
            " refund_reason = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(reason, "reason", max_length=500, allow_empty=True),
                sale_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "concessions.refund",
            "concession_sale",
            sale_id,
            {"total_cents": int(sale["total_cents"])},
        )
    return _sale_view(conn, sale_id)


def list_sales(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List sales in date order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    if since is not None:
        clauses.append("sold_on >= ?")
        params.append(parse_date(since, "since").isoformat())
    if until is not None:
        clauses.append("sold_on <= ?")
        params.append(parse_date(until, "until").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM concession_sales {where} ORDER BY sold_on, id", params
    ).fetchall()
    return [_sale_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ wastage


def record_wastage(
    conn: sqlite3.Connection,
    actor: str,
    product_code: str,
    *,
    quantity: int,
    reason: str,
    recorded_on: str,
    batch_code: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Write stock off, from a named batch or FIFO, valued at cost."""
    _choice(reason, WASTAGE_REASONS, "reason")
    bounded_int(quantity, "quantity", minimum=1, maximum=10_000_000)
    day = parse_date(recorded_on, "recorded_on")
    with mutate(conn):
        product = get_product(conn, product_code)
        if batch_code is not None:
            row = conn.execute(
                "SELECT * FROM concession_batches WHERE product_id = ? AND batch_code = ?",
                (int(product["id"]), clean_code(batch_code, "batch code")),
            ).fetchone()
            if row is None:
                raise NotFoundError(
                    f"batch {batch_code} not found for {product['code']}", code="batch_not_found"
                )
            found = row_dict(row)
            found = require_not_none(found, "found")
            batches: list[dict[str, Any]] = [found]
        else:
            batches = _fifo_batches(conn, int(product["id"]), as_of=None)
        on_hand = sum(int(batch["quantity_remaining"]) for batch in batches)
        if quantity > on_hand:
            raise ConflictError(
                f"only {on_hand} {product['code']} on hand; cannot waste {quantity}",
                code="insufficient_stock",
            )
        left = quantity
        cost = 0
        touched: list[int] = []
        for batch in batches:
            if left == 0:
                break
            take = min(left, int(batch["quantity_remaining"]))
            if take == 0:
                continue
            conn.execute(
                "UPDATE concession_batches"
                " SET quantity_remaining = quantity_remaining - ? WHERE id = ?",
                (take, int(batch["id"])),
            )
            cost += take * int(batch["unit_cost_cents"])
            touched.append(int(batch["id"]))
            left -= take
        cursor = conn.execute(
            "INSERT INTO concession_wastage (product_id, batch_id, quantity, reason,"
            " cost_cents, recorded_on, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(product["id"]),
                touched[0] if len(touched) == 1 else None,
                quantity,
                reason,
                cost,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
            ),
        )
        wastage_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "concessions.wastage",
            "concession_product",
            int(product["id"]),
            {"quantity": quantity, "reason": reason},
        )
    result = _product_view(conn, int(product["id"]))
    result["wastage_id"] = wastage_id
    result["wastage_cost_cents"] = cost
    return result


def list_wastage(
    conn: sqlite3.Connection, *, product_code: str | None = None
) -> list[dict[str, Any]]:
    """Wastage records, newest first."""
    params: list[Any] = []
    where = ""
    if product_code is not None:
        where = "WHERE w.product_id = ?"
        params.append(int(get_product(conn, product_code)["id"]))
    rows = conn.execute(
        "SELECT w.*, p.code AS product_code, b.batch_code FROM concession_wastage w"
        " JOIN concession_products p ON p.id = w.product_id"
        f" LEFT JOIN concession_batches b ON b.id = w.batch_id {where}"
        " ORDER BY w.recorded_on DESC, w.id DESC",
        params,
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------------ reports


def stock_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Stock position on a date: sellable, expired, value, low stock."""
    day = parse_date(as_of, "as_of")
    products = []
    for product in list_products(conn):
        sellable = sellable_stock(conn, int(product["id"]), day.isoformat())
        entry = dict(product)
        entry["sellable"] = sellable
        entry["expired"] = int(product["on_hand"]) - sellable
        entry["low_stock"] = sellable <= int(product["reorder_level"])
        products.append(entry)
    valuation = conn.execute(
        "SELECT p.category, SUM(b.quantity_remaining * b.unit_cost_cents) AS value_cents,"
        " SUM(b.quantity_remaining) AS units FROM concession_batches b"
        " JOIN concession_products p ON p.id = b.product_id"
        " WHERE b.quantity_remaining > 0 GROUP BY p.category ORDER BY p.category"
    ).fetchall()
    categories = rows_list(valuation)
    return {
        "as_of": day.isoformat(),
        "products": products,
        "low_stock": [p for p in products if p["low_stock"] and p["status"] == "active"],
        "valuation_by_category": categories,
        "stock_value_cents": sum(int(c["value_cents"]) for c in categories),
    }


def expiry_report(conn: sqlite3.Connection, *, as_of: str, within_days: int = 7) -> dict[str, Any]:
    """Batches expired or expiring within a window, soonest first."""
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=365)
    horizon = day + timedelta(days=within_days)
    rows = conn.execute(
        "SELECT b.id FROM concession_batches b"
        " WHERE b.quantity_remaining > 0 AND b.expires_on IS NOT NULL"
        " AND b.expires_on <= ? ORDER BY b.expires_on, b.id",
        (horizon.isoformat(),),
    ).fetchall()
    batches = []
    for row in rows:
        batch = _batch_view(conn, int(row["id"]))
        batch["expired"] = str(batch["expires_on"]) < day.isoformat()
        batch["days_left"] = (parse_date(str(batch["expires_on"])) - day).days
        batches.append(batch)
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "batches": batches,
        "at_risk_value_cents": sum(int(b["value_cents"]) for b in batches),
    }


def _sales_summary(conn: sqlite3.Connection, where: str, params: list[Any]) -> dict[str, Any]:
    """Aggregate completed sales matching a WHERE fragment on alias s."""
    row = conn.execute(
        "SELECT COUNT(*) AS transactions, COALESCE(SUM(s.subtotal_cents), 0) AS subtotal,"
        " COALESCE(SUM(s.discount_cents), 0) AS discount,"
        " COALESCE(SUM(s.total_cents), 0) AS revenue,"
        " COALESCE(SUM(s.cost_cents), 0) AS cost"
        f" FROM concession_sales s WHERE s.status = 'completed' AND {where}",
        params,
    ).fetchone()
    units = conn.execute(
        "SELECT COALESCE(SUM(l.quantity), 0) AS units FROM concession_sale_lines l"
        " JOIN concession_sales s ON s.id = l.sale_id"
        f" WHERE s.status = 'completed' AND {where}",
        params,
    ).fetchone()
    by_category = rows_list(
        conn.execute(
            "SELECT p.category, SUM(l.quantity) AS units,"
            " SUM(l.line_total_cents) AS line_total_cents"
            " FROM concession_sale_lines l"
            " JOIN concession_sales s ON s.id = l.sale_id"
            " JOIN concession_products p ON p.id = l.product_id"
            f" WHERE s.status = 'completed' AND {where}"
            " GROUP BY p.category ORDER BY line_total_cents DESC",
            params,
        ).fetchall()
    )
    by_payment = rows_list(
        conn.execute(
            "SELECT s.payment_method, COUNT(*) AS transactions,"
            " SUM(s.total_cents) AS revenue_cents FROM concession_sales s"
            f" WHERE s.status = 'completed' AND {where}"
            " GROUP BY s.payment_method ORDER BY revenue_cents DESC",
            params,
        ).fetchall()
    )
    revenue = int(row["revenue"])
    cost = int(row["cost"])
    return {
        "transactions": int(row["transactions"]),
        "units": int(units["units"]),
        "subtotal_cents": int(row["subtotal"]),
        "discount_cents": int(row["discount"]),
        "revenue_cents": revenue,
        "cost_cents": cost,
        "margin_cents": revenue - cost,
        "margin_percent": round(100.0 * (revenue - cost) / revenue, 1) if revenue else None,
        "average_sale_cents": revenue // int(row["transactions"])
        if int(row["transactions"])
        else None,
        "by_category": by_category,
        "by_payment": by_payment,
    }


def performance_report(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Concession takings for one performance."""
    performance = boxoffice.get_performance(conn, performance_id)
    summary = _sales_summary(conn, "s.performance_id = ?", [performance_id])
    summary["performance_id"] = performance_id
    summary["production_code"] = performance["production_code"]
    summary["starts_at"] = performance["starts_at"]
    return summary


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Concession takings across a production's performances."""
    production = productions.get_production(conn, production_code)
    summary = _sales_summary(
        conn,
        "s.performance_id IN (SELECT id FROM performances WHERE production_id = ?)",
        [int(production["id"])],
    )
    summary["production_code"] = production["code"]
    per_performance = rows_list(
        conn.execute(
            "SELECT s.performance_id, pf.starts_at, COUNT(*) AS transactions,"
            " SUM(s.total_cents) AS revenue_cents, SUM(s.cost_cents) AS cost_cents"
            " FROM concession_sales s JOIN performances pf ON pf.id = s.performance_id"
            " WHERE s.status = 'completed' AND pf.production_id = ?"
            " GROUP BY s.performance_id, pf.starts_at ORDER BY pf.starts_at",
            (int(production["id"]),),
        ).fetchall()
    )
    summary["performances"] = per_performance
    return summary


def period_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Concession takings over a period, with wastage cost."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until must not be before since", code="bad_window")
    summary = _sales_summary(
        conn, "s.sold_on BETWEEN ? AND ?", [start.isoformat(), end.isoformat()]
    )
    wastage = conn.execute(
        "SELECT COUNT(*) AS records, COALESCE(SUM(quantity), 0) AS units,"
        " COALESCE(SUM(cost_cents), 0) AS cost_cents FROM concession_wastage"
        " WHERE recorded_on BETWEEN ? AND ?",
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    summary["since"] = start.isoformat()
    summary["until"] = end.isoformat()
    summary["wastage_units"] = int(wastage["units"])
    summary["wastage_cost_cents"] = int(wastage["cost_cents"])
    summary["margin_after_wastage_cents"] = int(summary["margin_cents"]) - int(
        wastage["cost_cents"]
    )
    return summary


def best_sellers(
    conn: sqlite3.Connection, *, since: str, until: str, limit: int = 10
) -> list[dict[str, Any]]:
    """Top products by units over a period, with line margin."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until must not be before since", code="bad_window")
    bounded_int(limit, "limit", minimum=1, maximum=100)
    rows = conn.execute(
        "SELECT p.code AS product_code, p.name, p.category,"
        " SUM(l.quantity) AS units, SUM(l.line_total_cents) AS line_total_cents,"
        " (SELECT COALESCE(SUM(a.quantity * a.unit_cost_cents), 0)"
        "    FROM concession_allocations a"
        "    JOIN concession_sale_lines l2 ON l2.id = a.sale_line_id"
        "    JOIN concession_sales s2 ON s2.id = l2.sale_id"
        "   WHERE l2.product_id = p.id AND s2.status = 'completed'"
        "     AND s2.sold_on BETWEEN ? AND ?) AS cost_cents"
        " FROM concession_sale_lines l"
        " JOIN concession_sales s ON s.id = l.sale_id"
        " JOIN concession_products p ON p.id = l.product_id"
        " WHERE s.status = 'completed' AND s.sold_on BETWEEN ? AND ?"
        " GROUP BY p.code, p.name, p.category"
        " ORDER BY units DESC, line_total_cents DESC LIMIT ?",
        (start.isoformat(), end.isoformat(), start.isoformat(), end.isoformat(), limit),
    ).fetchall()
    sellers = rows_list(rows)
    for seller in sellers:
        seller["margin_cents"] = int(seller["line_total_cents"]) - int(seller["cost_cents"])
    return sellers
