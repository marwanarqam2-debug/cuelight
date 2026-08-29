"""Merchandise and programme retail for the front-of-house shop.

The shop sells production merchandise (programmes, shirts, posters,
recordings, souvenirs) at venue stalls. Money is integer USD cents
throughout; percentages are basis points.

**Products** belong optionally to a production and carry a category,
cost and list price, a royalty rate owed to the production/rights
holder on each sale, and a tax rate. A product is ``draft`` until it
is put ``on_sale``; it can be ``withdrawn`` (unsellable, stock kept)
or ``discontinued`` (only with no stock anywhere). Variants (sizes,
editions) are separate product lines sharing a family code, so stock
is always counted per sellable line.

**Stalls** are selling points at a venue with a float. **Stock** is
held per stall: deliveries add units at a recorded unit cost,
transfers move units between stalls, and every movement is ledgered
(delivery, transfer out/in, sale, refund, write-off, count
adjustment) so a shelf count is always explainable. Stock cannot go
negative.

**Sales** are taken at a stall, optionally against a performance,
with one or more lines. Each line snapshots price, cost, royalty and
tax rates; discounts are basis points off the line gross, capped per
line, and a sale-level discount is spread proportionally. Royalty
accrues per line on the discounted net. Payment is cash, card or
comp (complimentary, zero tendered, needs a reason and an authoriser
who is not the seller). Cash tendered must cover the total and
change is computed. **Refunds** return units to the stall shelf (or
write them off when damaged), reverse royalty and tax, and cannot
exceed the units sold on the line; a fully refunded sale closes as
``refunded``, a partial one as ``part_refunded``.

**Stock counts** reconcile a stall: counted units per product
against the ledger, variance valued at cost, and posting a count
writes the adjustment movements with an approver who did not count.
**Royalty statements** aggregate accrued royalty per production over
a period and can be marked settled with a payment reference, once.

Reports: stall takings by payment method with float reconciliation,
product margin (units, gross, discount, royalty, tax, cost, margin),
low stock per stall, and the royalty position per production.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, boxoffice, productions, venues
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_int,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import choice as _choice

PRODUCT_CATEGORIES = (
    "programme",
    "apparel",
    "poster",
    "recording",
    "book",
    "souvenir",
    "other",
)
PRODUCT_STATUSES = ("draft", "on_sale", "withdrawn", "discontinued")
STALL_STATUSES = ("open", "closed")
PAYMENT_METHODS = ("cash", "card", "comp")
SALE_STATUSES = ("completed", "part_refunded", "refunded", "void")
MOVEMENT_KINDS = (
    "delivery",
    "transfer_out",
    "transfer_in",
    "sale",
    "refund",
    "write_off",
    "count_adjustment",
)
COUNT_STATUSES = ("open", "posted", "cancelled")
MAX_LINE_DISCOUNT_BP = 5000


def _product_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, pr.code AS production_code FROM merch_products p"
        " LEFT JOIN productions pr ON pr.id = p.production_id WHERE p.code = ?",
        (clean_code(code, "product code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"merch product {code} not found", code="product_not_found")
    return dict(row)


def _stock_at(conn: sqlite3.Connection, stall_id: int, product_id: int) -> int:
    row = conn.execute(
        "SELECT units FROM merch_stock WHERE stall_id = ? AND product_id = ?",
        (stall_id, product_id),
    ).fetchone()
    return int(row["units"]) if row else 0


def _adjust_stock(
    conn: sqlite3.Connection,
    *,
    stall_id: int,
    product_id: int,
    delta: int,
    kind: str,
    moved_on: str,
    unit_cost_cents: int = 0,
    sale_id: int | None = None,
    note: str = "",
) -> int:
    """Apply a stock delta and ledger it; call inside mutate."""
    current = _stock_at(conn, stall_id, product_id)
    new_units = current + delta
    if new_units < 0:
        raise ConflictError(
            f"stock would go negative ({current} on hand, {delta} requested)",
            code="insufficient_stock",
        )
    conn.execute(
        "INSERT INTO merch_stock (stall_id, product_id, units) VALUES (?, ?, ?)"
        " ON CONFLICT (stall_id, product_id) DO UPDATE SET units = excluded.units",
        (stall_id, product_id, new_units),
    )
    conn.execute(
        "INSERT INTO merch_movements (stall_id, product_id, kind, units, moved_on,"
        " unit_cost_cents, sale_id, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (stall_id, product_id, kind, delta, moved_on, unit_cost_cents, sale_id, note),
    )
    return new_units


def add_product(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    price_cents: int,
    cost_cents: int = 0,
    production_code: str = "",
    family_code: str = "",
    variant: str = "",
    royalty_bp: int = 0,
    tax_bp: int = 0,
    reorder_level: int = 0,
) -> dict[str, Any]:
    """Register a merchandise product line (draft until put on sale)."""
    _choice(category, PRODUCT_CATEGORIES, "category")
    product_code = clean_code(code, "product code")
    bounded_int(price_cents, "price_cents", minimum=0, maximum=100_000_000)
    bounded_int(cost_cents, "cost_cents", minimum=0, maximum=100_000_000)
    bounded_int(royalty_bp, "royalty_bp", minimum=0, maximum=10_000)
    bounded_int(tax_bp, "tax_bp", minimum=0, maximum=10_000)
    bounded_int(reorder_level, "reorder_level", minimum=0, maximum=100_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code) if production_code else None
        if conn.execute("SELECT id FROM merch_products WHERE code = ?", (product_code,)).fetchone():
            raise ConflictError(f"product {product_code} already exists", code="product_exists")
        cursor = conn.execute(
            "INSERT INTO merch_products (code, name, category, production_id, family_code,"
            " variant, price_cents, cost_cents, royalty_bp, tax_bp, reorder_level)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                product_code,
                clean_text(name, "name"),
                category,
                production["id"] if production else None,
                clean_code(family_code, "family code") if family_code else product_code,
                clean_text(variant, "variant", max_length=80, allow_empty=True),
                price_cents,
                cost_cents,
                royalty_bp,
                tax_bp,
                reorder_level,
            ),
        )
        audit.record(
            conn,
            actor,
            "merch.product_add",
            "merch_product",
            int(cursor.lastrowid or 0),
            {"code": product_code, "category": category},
        )
    return get_product(conn, product_code)


def get_product(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One product with total stock across stalls."""
    row = _product_row(conn, code)
    total = conn.execute(
        "SELECT COALESCE(SUM(units), 0) AS units FROM merch_stock WHERE product_id = ?",
        (row["id"],),
    ).fetchone()["units"]
    row["total_units"] = int(total)
    row["margin_cents"] = int(row["price_cents"]) - int(row["cost_cents"])
    return row


def list_products(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    category: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """Products, optionally filtered."""
    if status is not None:
        _choice(status, PRODUCT_STATUSES, "status")
    if category is not None:
        _choice(category, PRODUCT_CATEGORIES, "category")
    rows = conn.execute(
        "SELECT p.*, pr.code AS production_code,"
        " COALESCE((SELECT SUM(units) FROM merch_stock s WHERE s.product_id = p.id), 0)"
        " AS total_units FROM merch_products p"
        " LEFT JOIN productions pr ON pr.id = p.production_id ORDER BY p.code"
    ).fetchall()
    views = rows_list(rows)
    if status is not None:
        views = [v for v in views if v["status"] == status]
    if category is not None:
        views = [v for v in views if v["category"] == category]
    if production_code is not None:
        wanted = clean_code(production_code, "production code")
        views = [v for v in views if v["production_code"] == wanted]
    return views


def set_product_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Put on sale, withdraw or discontinue a product."""
    _choice(status, PRODUCT_STATUSES, "status")
    with mutate(conn):
        product = _product_row(conn, code)
        if product["status"] == status:
            raise StateError(f"product {product['code']} is already {status}", code="no_change")
        if product["status"] == "discontinued":
            raise StateError(
                f"product {product['code']} is discontinued", code="product_discontinued"
            )
        if status == "draft":
            raise StateError("a product cannot return to draft", code="no_return_to_draft")
        if status == "discontinued":
            units = conn.execute(
                "SELECT COALESCE(SUM(units), 0) AS units FROM merch_stock" " WHERE product_id = ?",
                (product["id"],),
            ).fetchone()["units"]
            if int(units) > 0:
                raise StateError(
                    f"product {product['code']} still holds {units} unit(s);"
                    " sell, transfer or write them off first",
                    code="product_has_stock",
                )
        conn.execute("UPDATE merch_products SET status = ? WHERE id = ?", (status, product["id"]))
        audit.record(
            conn,
            actor,
            "merch.product_status",
            "merch_product",
            int(product["id"]),
            {"code": product["code"], "from": product["status"], "to": status},
        )
    return get_product(conn, code)


def set_product_price(
    conn: sqlite3.Connection, actor: str, code: str, price_cents: int
) -> dict[str, Any]:
    """Change the list price; past sales keep their snapshot."""
    bounded_int(price_cents, "price_cents", minimum=0, maximum=100_000_000)
    with mutate(conn):
        product = _product_row(conn, code)
        if product["status"] == "discontinued":
            raise StateError(
                f"product {product['code']} is discontinued", code="product_discontinued"
            )
        conn.execute(
            "UPDATE merch_products SET price_cents = ? WHERE id = ?",
            (price_cents, product["id"]),
        )
        audit.record(
            conn,
            actor,
            "merch.product_price",
            "merch_product",
            int(product["id"]),
            {"code": product["code"], "from": product["price_cents"], "to": price_cents},
        )
    return get_product(conn, code)


# ------------------------------------------------------------------- stalls


def _stall_row(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT s.*, v.code AS venue_code FROM merch_stalls s"
        " JOIN venues v ON v.id = s.venue_id WHERE s.venue_id = ? AND s.code = ?",
        (venue["id"], clean_code(code, "stall code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"merch stall {code} not found at venue {venue_code}", code="stall_not_found"
        )
    return dict(row)


def add_stall(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    code: str,
    name: str,
    float_cents: int = 0,
) -> dict[str, Any]:
    """Open a merchandise stall at a venue with its cash float."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        stall_code = clean_code(code, "stall code")
        bounded_int(float_cents, "float_cents", minimum=0, maximum=10_000_000)
        if conn.execute(
            "SELECT id FROM merch_stalls WHERE venue_id = ? AND code = ?",
            (venue["id"], stall_code),
        ).fetchone():
            raise ConflictError(f"stall {stall_code} already exists", code="stall_exists")
        cursor = conn.execute(
            "INSERT INTO merch_stalls (venue_id, code, name, float_cents) VALUES (?, ?, ?, ?)",
            (venue["id"], stall_code, clean_text(name, "name"), float_cents),
        )
        audit.record(
            conn,
            actor,
            "merch.stall_add",
            "merch_stall",
            int(cursor.lastrowid or 0),
            {"venue": venue["code"], "code": stall_code},
        )
    return get_stall(conn, venue_code, stall_code)


def get_stall(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    """One stall with stock value on the shelf."""
    row = _stall_row(conn, venue_code, code)
    totals = conn.execute(
        "SELECT COALESCE(SUM(s.units), 0) AS units,"
        " COALESCE(SUM(s.units * p.cost_cents), 0) AS value"
        " FROM merch_stock s JOIN merch_products p ON p.id = s.product_id"
        " WHERE s.stall_id = ?",
        (row["id"],),
    ).fetchone()
    row["units_on_shelf"] = int(totals["units"])
    row["stock_value_cents"] = int(totals["value"])
    return row


def list_stalls(conn: sqlite3.Connection, venue_code: str) -> list[dict[str, Any]]:
    """Stalls at a venue."""
    venue = venues.get_venue(conn, venue_code)
    rows = conn.execute(
        "SELECT code FROM merch_stalls WHERE venue_id = ? ORDER BY code", (venue["id"],)
    ).fetchall()
    return [get_stall(conn, venue_code, str(r["code"])) for r in rows]


def set_stall_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, code: str, status: str
) -> dict[str, Any]:
    """Open or close a stall; closing with stock needs it moved or counted."""
    _choice(status, STALL_STATUSES, "status")
    with mutate(conn):
        stall = _stall_row(conn, venue_code, code)
        if stall["status"] == status:
            raise StateError(f"stall {stall['code']} is already {status}", code="no_change")
        conn.execute("UPDATE merch_stalls SET status = ? WHERE id = ?", (status, stall["id"]))
        audit.record(
            conn,
            actor,
            "merch.stall_status",
            "merch_stall",
            int(stall["id"]),
            {"code": stall["code"], "to": status},
        )
    return get_stall(conn, venue_code, code)


# -------------------------------------------------------------- stock moves


def deliver_stock(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    stall_code: str,
    product_code: str,
    *,
    units: int,
    delivered_on: str,
    unit_cost_cents: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Deliver units to a stall shelf."""
    bounded_int(units, "units", minimum=1, maximum=1_000_000)
    with mutate(conn):
        stall = _stall_row(conn, venue_code, stall_code)
        product = _product_row(conn, product_code)
        if product["status"] == "discontinued":
            raise StateError(
                f"product {product['code']} is discontinued", code="product_discontinued"
            )
        cost = int(product["cost_cents"]) if unit_cost_cents is None else unit_cost_cents
        bounded_int(cost, "unit_cost_cents", minimum=0, maximum=100_000_000)
        day = parse_date(delivered_on, "delivered_on").isoformat()
        on_hand = _adjust_stock(
            conn,
            stall_id=int(stall["id"]),
            product_id=int(product["id"]),
            delta=units,
            kind="delivery",
            moved_on=day,
            unit_cost_cents=cost,
            note=clean_text(note, "note", max_length=500, allow_empty=True),
        )
        audit.record(
            conn,
            actor,
            "merch.delivery",
            "merch_product",
            int(product["id"]),
            {"stall": stall["code"], "units": units, "unit_cost_cents": cost},
        )
    return {
        "stall_code": stall["code"],
        "product_code": product["code"],
        "units": units,
        "on_hand": on_hand,
        "value_cents": units * cost,
    }


def transfer_stock(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    from_stall_code: str,
    to_stall_code: str,
    product_code: str,
    *,
    units: int,
    moved_on: str,
) -> dict[str, Any]:
    """Move units between two stalls at the same venue."""
    bounded_int(units, "units", minimum=1, maximum=1_000_000)
    with mutate(conn):
        source = _stall_row(conn, venue_code, from_stall_code)
        target = _stall_row(conn, venue_code, to_stall_code)
        if source["id"] == target["id"]:
            raise ValidationError("source and target stall are the same", code="same_stall")
        product = _product_row(conn, product_code)
        day = parse_date(moved_on, "moved_on").isoformat()
        source_on_hand = _adjust_stock(
            conn,
            stall_id=int(source["id"]),
            product_id=int(product["id"]),
            delta=-units,
            kind="transfer_out",
            moved_on=day,
            note=f"to {target['code']}",
        )
        target_on_hand = _adjust_stock(
            conn,
            stall_id=int(target["id"]),
            product_id=int(product["id"]),
            delta=units,
            kind="transfer_in",
            moved_on=day,
            note=f"from {source['code']}",
        )
        audit.record(
            conn,
            actor,
            "merch.transfer",
            "merch_product",
            int(product["id"]),
            {"from": source["code"], "to": target["code"], "units": units},
        )
    return {
        "product_code": product["code"],
        "from_stall": source["code"],
        "to_stall": target["code"],
        "units": units,
        "source_on_hand": source_on_hand,
        "target_on_hand": target_on_hand,
    }


def write_off_stock(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    stall_code: str,
    product_code: str,
    *,
    units: int,
    written_off_on: str,
    reason: str,
    approver: str,
) -> dict[str, Any]:
    """Write off damaged/shrunk units with a second person's approval."""
    bounded_int(units, "units", minimum=1, maximum=1_000_000)
    with mutate(conn):
        stall = _stall_row(conn, venue_code, stall_code)
        product = _product_row(conn, product_code)
        day = parse_date(written_off_on, "written_off_on").isoformat()
        clean_reason = clean_text(reason, "reason", max_length=500)
        clean_approver = clean_text(approver, "approver")
        if clean_approver.lower() == actor.strip().lower():
            raise StateError("the approver cannot be the person writing off", code="self_approval")
        on_hand = _adjust_stock(
            conn,
            stall_id=int(stall["id"]),
            product_id=int(product["id"]),
            delta=-units,
            kind="write_off",
            moved_on=day,
            unit_cost_cents=int(product["cost_cents"]),
            note=f"{clean_reason} (approved {clean_approver})",
        )
        audit.record(
            conn,
            actor,
            "merch.write_off",
            "merch_product",
            int(product["id"]),
            {"stall": stall["code"], "units": units, "approver": clean_approver},
        )
    return {
        "stall_code": stall["code"],
        "product_code": product["code"],
        "units": units,
        "on_hand": on_hand,
        "value_cents": units * int(product["cost_cents"]),
    }


def stall_stock(conn: sqlite3.Connection, venue_code: str, stall_code: str) -> list[dict[str, Any]]:
    """Shelf contents of a stall with low-stock flags."""
    stall = _stall_row(conn, venue_code, stall_code)
    rows = conn.execute(
        "SELECT p.code AS product_code, p.name, p.status, p.price_cents, p.cost_cents,"
        " p.reorder_level, s.units FROM merch_stock s"
        " JOIN merch_products p ON p.id = s.product_id WHERE s.stall_id = ?"
        " ORDER BY p.code",
        (stall["id"],),
    ).fetchall()
    views = rows_list(rows)
    for view in views:
        view["low_stock"] = int(view["units"]) <= int(view["reorder_level"])
        view["value_cents"] = int(view["units"]) * int(view["cost_cents"])
    return views


def list_movements(
    conn: sqlite3.Connection, *, product_code: str | None = None
) -> list[dict[str, Any]]:
    """Stock movement ledger, optionally for one product."""
    rows = conn.execute(
        "SELECT m.*, p.code AS product_code, s.code AS stall_code"
        " FROM merch_movements m JOIN merch_products p ON p.id = m.product_id"
        " JOIN merch_stalls s ON s.id = m.stall_id ORDER BY m.moved_on, m.id"
    ).fetchall()
    views = rows_list(rows)
    if product_code is not None:
        wanted = clean_code(product_code, "product code")
        views = [v for v in views if v["product_code"] == wanted]
    return views


# -------------------------------------------------------------------- sales


def _sale_view(conn: sqlite3.Connection, sale_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, st.code AS stall_code, v.code AS venue_code"
        " FROM merch_sales s JOIN merch_stalls st ON st.id = s.stall_id"
        " JOIN venues v ON v.id = st.venue_id WHERE s.id = ?",
        (sale_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"merch sale {sale_id} not found", code="sale_not_found")
    view = dict(row)
    lines = conn.execute(
        "SELECT l.*, p.code AS product_code FROM merch_sale_lines l"
        " JOIN merch_products p ON p.id = l.product_id WHERE l.sale_id = ? ORDER BY l.id",
        (sale_id,),
    ).fetchall()
    view["lines"] = rows_list(lines)
    return view


def get_sale(conn: sqlite3.Connection, sale_id: int) -> dict[str, Any]:
    """One sale with its lines."""
    return _sale_view(conn, sale_id)


def sell(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    stall_code: str,
    *,
    lines: list[dict[str, Any]],
    payment_method: str,
    sold_at: str,
    tendered_cents: int = 0,
    performance_id: int | None = None,
    seller: str = "",
    comp_reason: str = "",
    comp_authoriser: str = "",
) -> dict[str, Any]:
    """Take a sale: snapshot prices, accrue royalty/tax, move stock.

    Each line is ``{product_code, units, discount_bp?}``.
    """
    _choice(payment_method, PAYMENT_METHODS, "payment_method")
    if not lines:
        raise ValidationError("a sale needs at least one line", code="empty_sale")
    with mutate(conn):
        stall = _stall_row(conn, venue_code, stall_code)
        if stall["status"] != "open":
            raise StateError(f"stall {stall['code']} is closed", code="stall_closed")
        moment = parse_datetime(sold_at, "sold_at")
        performance = boxoffice.get_performance(conn, performance_id) if performance_id else None
        seller_name = clean_text(seller, "seller", allow_empty=True) or actor
        prepared: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in lines:
            product = _product_row(conn, str(raw.get("product_code", "")))
            if product["code"] in seen:
                raise ValidationError(
                    f"product {product['code']} appears twice; combine the lines",
                    code="duplicate_line",
                )
            seen.add(str(product["code"]))
            if product["status"] != "on_sale":
                raise StateError(
                    f"product {product['code']} is {product['status']}, not on sale",
                    code="product_not_on_sale",
                )
            units = int(raw.get("units", 0))
            bounded_int(units, "units", minimum=1, maximum=100_000)
            discount_bp = int(raw.get("discount_bp", 0))
            bounded_int(discount_bp, "discount_bp", minimum=0, maximum=MAX_LINE_DISCOUNT_BP)
            gross = units * int(product["price_cents"])
            discount = apply_bp(gross, discount_bp)
            net = gross - discount
            prepared.append(
                {
                    "product": product,
                    "units": units,
                    "discount_bp": discount_bp,
                    "gross_cents": gross,
                    "discount_cents": discount,
                    "net_cents": net,
                    "royalty_cents": apply_bp(net, int(product["royalty_bp"])),
                    "tax_cents": apply_bp(net, int(product["tax_bp"])),
                    "cost_cents": units * int(product["cost_cents"]),
                }
            )
        total = sum(p["net_cents"] for p in prepared)
        if payment_method == "cash":
            bounded_int(tendered_cents, "tendered_cents", minimum=0, maximum=100_000_000)
            if tendered_cents < total:
                raise ValidationError(
                    f"tendered {tendered_cents} is less than the total {total}",
                    code="under_tendered",
                )
            change = tendered_cents - total
        elif payment_method == "card":
            tendered_cents = total
            change = 0
        else:  # comp
            if not comp_reason.strip():
                raise ValidationError("a comp sale needs a reason", code="comp_reason_required")
            authoriser = clean_text(comp_authoriser, "comp_authoriser")
            if authoriser.lower() == seller_name.lower():
                raise StateError("the comp authoriser cannot be the seller", code="self_approval")
            tendered_cents = 0
            change = 0
        cursor = conn.execute(
            "INSERT INTO merch_sales (stall_id, performance_id, sold_at, seller,"
            " payment_method, total_cents, tendered_cents, change_cents, comp_reason,"
            " comp_authoriser) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stall["id"],
                performance["id"] if performance else None,
                format_datetime(moment),
                seller_name,
                payment_method,
                total,
                tendered_cents,
                change,
                clean_text(comp_reason, "comp_reason", max_length=500, allow_empty=True),
                clean_text(comp_authoriser, "comp_authoriser", allow_empty=True),
            ),
        )
        sale_id = int(cursor.lastrowid or 0)
        for item in prepared:
            product = item["product"]
            conn.execute(
                "INSERT INTO merch_sale_lines (sale_id, product_id, units, price_cents,"
                " cost_cents, discount_bp, gross_cents, discount_cents, net_cents,"
                " royalty_bp, royalty_cents, tax_bp, tax_cents)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sale_id,
                    product["id"],
                    item["units"],
                    product["price_cents"],
                    product["cost_cents"],
                    item["discount_bp"],
                    item["gross_cents"],
                    item["discount_cents"],
                    item["net_cents"],
                    product["royalty_bp"],
                    item["royalty_cents"],
                    product["tax_bp"],
                    item["tax_cents"],
                ),
            )
            _adjust_stock(
                conn,
                stall_id=int(stall["id"]),
                product_id=int(product["id"]),
                delta=-int(item["units"]),
                kind="sale",
                moved_on=moment.date().isoformat(),
                sale_id=sale_id,
            )
        audit.record(
            conn,
            actor,
            "merch.sale",
            "merch_sale",
            sale_id,
            {"stall": stall["code"], "total_cents": total, "method": payment_method},
        )
    return _sale_view(conn, sale_id)


def list_sales(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    stall_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Sales, optionally filtered."""
    if status is not None:
        _choice(status, SALE_STATUSES, "status")
    rows = conn.execute(
        "SELECT s.id FROM merch_sales s JOIN merch_stalls st ON st.id = s.stall_id"
        " JOIN venues v ON v.id = st.venue_id ORDER BY s.sold_at, s.id"
    ).fetchall()
    views = [_sale_view(conn, int(r["id"])) for r in rows]
    if venue_code is not None:
        wanted = clean_code(venue_code, "venue code")
        views = [v for v in views if v["venue_code"] == wanted]
    if stall_code is not None:
        wanted_stall = clean_code(stall_code, "stall code")
        views = [v for v in views if v["stall_code"] == wanted_stall]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


def refund_line(
    conn: sqlite3.Connection,
    actor: str,
    sale_id: int,
    product_code: str,
    *,
    units: int,
    refunded_on: str,
    damaged: bool = False,
    reason: str = "",
) -> dict[str, Any]:
    """Refund units from one sale line, reversing royalty and tax."""
    bounded_int(units, "units", minimum=1, maximum=100_000)
    with mutate(conn):
        sale = _sale_view(conn, sale_id)
        if sale["status"] in ("refunded", "void"):
            raise StateError(f"sale {sale_id} is {sale['status']}", code="sale_closed")
        if sale["payment_method"] == "comp":
            raise StateError("a comp sale cannot be refunded", code="comp_refund")
        product = _product_row(conn, product_code)
        line = next((item for item in sale["lines"] if item["product_id"] == product["id"]), None)
        if line is None:
            raise NotFoundError(
                f"product {product['code']} is not on sale {sale_id}", code="line_not_found"
            )
        refundable = int(line["units"]) - int(line["refunded_units"])
        if units > refundable:
            raise ConflictError(
                f"only {refundable} unit(s) of {product['code']} remain refundable",
                code="refund_exceeds_sale",
            )
        day = parse_date(refunded_on, "refunded_on").isoformat()
        # Pro-rate the line money by units, exact on the final refund.
        if units == refundable:
            already = conn.execute(
                "SELECT COALESCE(SUM(refund_cents), 0) AS r,"
                " COALESCE(SUM(royalty_reversed_cents), 0) AS roy,"
                " COALESCE(SUM(tax_reversed_cents), 0) AS tax FROM merch_refunds"
                " WHERE sale_line_id = ?",
                (line["id"],),
            ).fetchone()
            refund_cents = int(line["net_cents"]) - int(already["r"])
            royalty_reversed = int(line["royalty_cents"]) - int(already["roy"])
            tax_reversed = int(line["tax_cents"]) - int(already["tax"])
        else:
            refund_cents = int(line["net_cents"]) * units // int(line["units"])
            royalty_reversed = int(line["royalty_cents"]) * units // int(line["units"])
            tax_reversed = int(line["tax_cents"]) * units // int(line["units"])
        cursor = conn.execute(
            "INSERT INTO merch_refunds (sale_id, sale_line_id, units, refund_cents,"
            " royalty_reversed_cents, tax_reversed_cents, damaged, refunded_on, reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sale_id,
                line["id"],
                units,
                refund_cents,
                royalty_reversed,
                tax_reversed,
                int(damaged),
                day,
                clean_text(reason, "reason", max_length=500, allow_empty=True),
            ),
        )
        conn.execute(
            "UPDATE merch_sale_lines SET refunded_units = refunded_units + ? WHERE id = ?",
            (units, line["id"]),
        )
        if not damaged:
            _adjust_stock(
                conn,
                stall_id=int(sale["stall_id"]),
                product_id=int(product["id"]),
                delta=units,
                kind="refund",
                moved_on=day,
                sale_id=sale_id,
            )
        else:
            conn.execute(
                "INSERT INTO merch_movements (stall_id, product_id, kind, units,"
                " moved_on, unit_cost_cents, sale_id, note)"
                " VALUES (?, ?, 'write_off', 0, ?, ?, ?, 'damaged refund')",
                (sale["stall_id"], product["id"], day, product["cost_cents"], sale_id),
            )
        remaining = conn.execute(
            "SELECT COALESCE(SUM(units - refunded_units), 0) AS left"
            " FROM merch_sale_lines WHERE sale_id = ?",
            (sale_id,),
        ).fetchone()["left"]
        new_status = "refunded" if int(remaining) == 0 else "part_refunded"
        conn.execute("UPDATE merch_sales SET status = ? WHERE id = ?", (new_status, sale_id))
        audit.record(
            conn,
            actor,
            "merch.refund",
            "merch_sale",
            sale_id,
            {"product": product["code"], "units": units, "refund_cents": refund_cents},
        )
        refund_id = int(cursor.lastrowid or 0)
    row = conn.execute(
        "SELECT r.*, p.code AS product_code FROM merch_refunds r"
        " JOIN merch_sale_lines l ON l.id = r.sale_line_id"
        " JOIN merch_products p ON p.id = l.product_id WHERE r.id = ?",
        (refund_id,),
    ).fetchone()
    view = dict(row)
    view["sale_status"] = new_status
    return view


def void_sale(
    conn: sqlite3.Connection, actor: str, sale_id: int, *, reason: str, authoriser: str
) -> dict[str, Any]:
    """Void a same-day mistake: all units back, no money kept."""
    with mutate(conn):
        sale = _sale_view(conn, sale_id)
        if sale["status"] != "completed":
            raise StateError(f"sale {sale_id} is {sale['status']}", code="sale_not_voidable")
        clean_authoriser = clean_text(authoriser, "authoriser")
        if clean_authoriser.lower() == str(sale["seller"]).lower():
            raise StateError("the void authoriser cannot be the seller", code="self_approval")
        day = str(sale["sold_at"])[:10]
        for line in sale["lines"]:
            _adjust_stock(
                conn,
                stall_id=int(sale["stall_id"]),
                product_id=int(line["product_id"]),
                delta=int(line["units"]),
                kind="refund",
                moved_on=day,
                sale_id=sale_id,
                note="void",
            )
            conn.execute(
                "UPDATE merch_sale_lines SET refunded_units = units WHERE id = ?",
                (line["id"],),
            )
        conn.execute(
            "UPDATE merch_sales SET status = 'void', void_reason = ?,"
            " void_authoriser = ? WHERE id = ?",
            (clean_text(reason, "reason", max_length=500), clean_authoriser, sale_id),
        )
        audit.record(
            conn,
            actor,
            "merch.void",
            "merch_sale",
            sale_id,
            {"authoriser": clean_authoriser},
        )
    return _sale_view(conn, sale_id)


# ------------------------------------------------------------------- counts


def _count_view(conn: sqlite3.Connection, count_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, s.code AS stall_code, v.code AS venue_code"
        " FROM merch_counts c JOIN merch_stalls s ON s.id = c.stall_id"
        " JOIN venues v ON v.id = s.venue_id WHERE c.id = ?",
        (count_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"stock count {count_id} not found", code="count_not_found")
    view = dict(row)
    lines = conn.execute(
        "SELECT l.*, p.code AS product_code FROM merch_count_lines l"
        " JOIN merch_products p ON p.id = l.product_id WHERE l.count_id = ?"
        " ORDER BY p.code",
        (count_id,),
    ).fetchall()
    view["lines"] = rows_list(lines)
    view["variance_units"] = sum(
        int(item["counted_units"]) - int(item["ledger_units"]) for item in view["lines"]
    )
    view["variance_value_cents"] = sum(
        (int(item["counted_units"]) - int(item["ledger_units"])) * int(item["unit_cost_cents"])
        for item in view["lines"]
    )
    return view


def start_count(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    stall_code: str,
    *,
    counted_on: str,
    counted_by: str,
) -> dict[str, Any]:
    """Open a stock count, snapshotting the ledger for every stocked line."""
    with mutate(conn):
        stall = _stall_row(conn, venue_code, stall_code)
        day = parse_date(counted_on, "counted_on").isoformat()
        open_count = conn.execute(
            "SELECT id FROM merch_counts WHERE stall_id = ? AND status = 'open'",
            (stall["id"],),
        ).fetchone()
        if open_count:
            raise ConflictError(
                f"stall {stall['code']} already has an open count", code="count_already_open"
            )
        cursor = conn.execute(
            "INSERT INTO merch_counts (stall_id, counted_on, counted_by) VALUES (?, ?, ?)",
            (stall["id"], day, clean_text(counted_by, "counted_by")),
        )
        count_id = int(cursor.lastrowid or 0)
        stocked = conn.execute(
            "SELECT s.product_id, s.units, p.cost_cents FROM merch_stock s"
            " JOIN merch_products p ON p.id = s.product_id WHERE s.stall_id = ?",
            (stall["id"],),
        ).fetchall()
        for item in stocked:
            conn.execute(
                "INSERT INTO merch_count_lines (count_id, product_id, ledger_units,"
                " counted_units, unit_cost_cents) VALUES (?, ?, ?, ?, ?)",
                (count_id, item["product_id"], item["units"], item["units"], item["cost_cents"]),
            )
        audit.record(
            conn,
            actor,
            "merch.count_start",
            "merch_count",
            count_id,
            {"stall": stall["code"], "lines": len(stocked)},
        )
    return _count_view(conn, count_id)


def record_count_line(
    conn: sqlite3.Connection,
    actor: str,
    count_id: int,
    product_code: str,
    *,
    counted_units: int,
) -> dict[str, Any]:
    """Record the physical count for one product (adds lines not stocked)."""
    bounded_int(counted_units, "counted_units", minimum=0, maximum=1_000_000)
    with mutate(conn):
        count = _count_view(conn, count_id)
        if count["status"] != "open":
            raise StateError(f"count {count_id} is {count['status']}", code="count_not_open")
        product = _product_row(conn, product_code)
        existing = conn.execute(
            "SELECT id FROM merch_count_lines WHERE count_id = ? AND product_id = ?",
            (count_id, product["id"]),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE merch_count_lines SET counted_units = ? WHERE id = ?",
                (counted_units, existing["id"]),
            )
        else:
            ledger = _stock_at(conn, int(count["stall_id"]), int(product["id"]))
            conn.execute(
                "INSERT INTO merch_count_lines (count_id, product_id, ledger_units,"
                " counted_units, unit_cost_cents) VALUES (?, ?, ?, ?, ?)",
                (count_id, product["id"], ledger, counted_units, product["cost_cents"]),
            )
        audit.record(
            conn,
            actor,
            "merch.count_line",
            "merch_count",
            count_id,
            {"product": product["code"], "counted": counted_units},
        )
    return _count_view(conn, count_id)


def post_count(
    conn: sqlite3.Connection, actor: str, count_id: int, *, approved_by: str
) -> dict[str, Any]:
    """Post count adjustments; the approver cannot be the counter."""
    with mutate(conn):
        count = _count_view(conn, count_id)
        if count["status"] != "open":
            raise StateError(f"count {count_id} is {count['status']}", code="count_not_open")
        approver = clean_text(approved_by, "approved_by")
        if approver.lower() == str(count["counted_by"]).lower():
            raise StateError("the count approver cannot be the counter", code="self_approval")
        for line in count["lines"]:
            delta = int(line["counted_units"]) - int(line["ledger_units"])
            if delta:
                _adjust_stock(
                    conn,
                    stall_id=int(count["stall_id"]),
                    product_id=int(line["product_id"]),
                    delta=delta,
                    kind="count_adjustment",
                    moved_on=str(count["counted_on"]),
                    unit_cost_cents=int(line["unit_cost_cents"]),
                    note=f"count {count_id}",
                )
        conn.execute(
            "UPDATE merch_counts SET status = 'posted', approved_by = ? WHERE id = ?",
            (approver, count_id),
        )
        audit.record(
            conn,
            actor,
            "merch.count_post",
            "merch_count",
            count_id,
            {"approver": approver, "variance_units": count["variance_units"]},
        )
    return _count_view(conn, count_id)


def cancel_count(conn: sqlite3.Connection, actor: str, count_id: int) -> dict[str, Any]:
    """Cancel an open count without touching stock."""
    with mutate(conn):
        count = _count_view(conn, count_id)
        if count["status"] != "open":
            raise StateError(f"count {count_id} is {count['status']}", code="count_not_open")
        conn.execute("UPDATE merch_counts SET status = 'cancelled' WHERE id = ?", (count_id,))
        audit.record(conn, actor, "merch.count_cancel", "merch_count", count_id, {})
    return _count_view(conn, count_id)


def list_counts(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Stock counts, optionally filtered."""
    if status is not None:
        _choice(status, COUNT_STATUSES, "status")
    rows = conn.execute("SELECT id FROM merch_counts ORDER BY counted_on, id").fetchall()
    views = [_count_view(conn, int(r["id"])) for r in rows]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


# ------------------------------------------------------------------ reports


def takings_report(
    conn: sqlite3.Connection, venue_code: str, stall_code: str, *, on: str
) -> dict[str, Any]:
    """One stall-day: takings by method, refunds, expected cash in till."""
    stall = _stall_row(conn, venue_code, stall_code)
    day = parse_date(on, "on").isoformat()
    sales = conn.execute(
        "SELECT payment_method, COUNT(*) AS n, COALESCE(SUM(total_cents), 0) AS total"
        " FROM merch_sales WHERE stall_id = ? AND substr(sold_at, 1, 10) = ?"
        " AND status <> 'void' GROUP BY payment_method",
        (stall["id"], day),
    ).fetchall()
    by_method = {
        str(r["payment_method"]): {"sales": int(r["n"]), "total_cents": int(r["total"])}
        for r in sales
    }
    refunds = conn.execute(
        "SELECT COALESCE(SUM(r.refund_cents), 0) AS total FROM merch_refunds r"
        " JOIN merch_sales s ON s.id = r.sale_id"
        " WHERE s.stall_id = ? AND r.refunded_on = ?",
        (stall["id"], day),
    ).fetchone()["total"]
    cash = by_method.get("cash", {"total_cents": 0})["total_cents"]
    return {
        "venue_code": stall["venue_code"],
        "stall_code": stall["code"],
        "on": day,
        "by_method": by_method,
        "gross_cents": sum(v["total_cents"] for v in by_method.values()),
        "refunds_cents": int(refunds),
        "float_cents": int(stall["float_cents"]),
        "expected_cash_cents": int(stall["float_cents"]) + cash - int(refunds),
    }


def margin_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Per-product trading margin across all sales net of refunds."""
    rows = conn.execute(
        "SELECT p.code AS product_code, p.name,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0"
        " ELSE l.units - l.refunded_units END), 0) AS units_kept,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0 ELSE l.gross_cents END), 0) AS gross,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0 ELSE l.discount_cents END), 0) AS discount,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0 ELSE l.net_cents END), 0) AS net,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0 ELSE l.royalty_cents END), 0) AS royalty,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0 ELSE l.tax_cents END), 0) AS tax,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0"
        " ELSE (l.units - l.refunded_units) * l.cost_cents END), 0) AS cost"
        " FROM merch_products p LEFT JOIN merch_sale_lines l ON l.product_id = p.id"
        " LEFT JOIN merch_sales s ON s.id = l.sale_id AND s.status <> 'void'"
        " GROUP BY p.id ORDER BY p.code"
    ).fetchall()
    products = []
    for row in rows_list(rows):
        refunded = conn.execute(
            "SELECT COALESCE(SUM(r.refund_cents), 0) AS r,"
            " COALESCE(SUM(r.royalty_reversed_cents), 0) AS roy,"
            " COALESCE(SUM(r.tax_reversed_cents), 0) AS tax FROM merch_refunds r"
            " JOIN merch_sale_lines l ON l.id = r.sale_line_id"
            " JOIN merch_products p ON p.id = l.product_id WHERE p.code = ?",
            (row["product_code"],),
        ).fetchone()
        net_kept = int(row["net"]) - int(refunded["r"])
        royalty_kept = int(row["royalty"]) - int(refunded["roy"])
        tax_kept = int(row["tax"]) - int(refunded["tax"])
        products.append(
            {
                "product_code": row["product_code"],
                "name": row["name"],
                "units_kept": int(row["units_kept"]),
                "gross_cents": int(row["gross"]),
                "discount_cents": int(row["discount"]),
                "net_kept_cents": net_kept,
                "royalty_cents": royalty_kept,
                "tax_cents": tax_kept,
                "cost_cents": int(row["cost"]),
                "margin_cents": net_kept - royalty_kept - tax_kept - int(row["cost"]),
            }
        )
    return {
        "products": products,
        "net_kept_cents": sum(p["net_kept_cents"] for p in products),
        "margin_cents": sum(p["margin_cents"] for p in products),
    }


def royalty_report(
    conn: sqlite3.Connection, *, production_code: str | None = None
) -> dict[str, Any]:
    """Accrued royalty per production, net of refund reversals."""
    rows = conn.execute(
        "SELECT pr.code AS production_code,"
        " COALESCE(SUM(CASE WHEN s.id IS NULL THEN 0 ELSE l.royalty_cents END), 0) AS accrued"
        " FROM productions pr"
        " JOIN merch_products p ON p.production_id = pr.id"
        " LEFT JOIN merch_sale_lines l ON l.product_id = p.id"
        " LEFT JOIN merch_sales s ON s.id = l.sale_id AND s.status <> 'void'"
        " GROUP BY pr.id ORDER BY pr.code"
    ).fetchall()
    productions_out = []
    for row in rows_list(rows):
        reversed_cents = conn.execute(
            "SELECT COALESCE(SUM(r.royalty_reversed_cents), 0) AS total"
            " FROM merch_refunds r JOIN merch_sale_lines l ON l.id = r.sale_line_id"
            " JOIN merch_products p ON p.id = l.product_id"
            " JOIN productions pr ON pr.id = p.production_id WHERE pr.code = ?",
            (row["production_code"],),
        ).fetchone()["total"]
        settled = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total"
            " FROM merch_royalty_settlements st"
            " JOIN productions pr ON pr.id = st.production_id WHERE pr.code = ?",
            (row["production_code"],),
        ).fetchone()["total"]
        due = int(row["accrued"]) - int(reversed_cents) - int(settled)
        productions_out.append(
            {
                "production_code": row["production_code"],
                "accrued_cents": int(row["accrued"]),
                "reversed_cents": int(reversed_cents),
                "settled_cents": int(settled),
                "due_cents": due,
            }
        )
    if production_code is not None:
        wanted = clean_code(production_code, "production code")
        productions_out = [p for p in productions_out if p["production_code"] == wanted]
    return {
        "productions": productions_out,
        "due_cents": sum(p["due_cents"] for p in productions_out),
    }


def settle_royalty(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    amount_cents: int,
    settled_on: str,
    reference: str,
) -> dict[str, Any]:
    """Record a royalty settlement payment; cannot overpay what is due."""
    bounded_int(amount_cents, "amount_cents", minimum=1, maximum=100_000_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        report = royalty_report(conn, production_code=production_code)
        due = report["due_cents"]
        if amount_cents > due:
            raise ConflictError(
                f"settlement {amount_cents} exceeds royalty due {due} for" f" {production['code']}",
                code="royalty_overpay",
            )
        day = parse_date(settled_on, "settled_on").isoformat()
        cursor = conn.execute(
            "INSERT INTO merch_royalty_settlements (production_id, amount_cents,"
            " settled_on, reference) VALUES (?, ?, ?, ?)",
            (production["id"], amount_cents, day, clean_text(reference, "reference")),
        )
        audit.record(
            conn,
            actor,
            "merch.royalty_settle",
            "production",
            int(production["id"]),
            {"amount_cents": amount_cents, "reference": reference},
        )
        settlement_id = int(cursor.lastrowid or 0)
    return {
        "id": settlement_id,
        "production_code": production["code"],
        "amount_cents": amount_cents,
        "settled_on": day,
        "reference": reference,
        "due_after_cents": due - amount_cents,
    }


def low_stock_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Every stall shelf at or below its product reorder level."""
    rows = conn.execute(
        "SELECT v.code AS venue_code, s.code AS stall_code, p.code AS product_code,"
        " st.units, p.reorder_level FROM merch_stock st"
        " JOIN merch_stalls s ON s.id = st.stall_id"
        " JOIN venues v ON v.id = s.venue_id"
        " JOIN merch_products p ON p.id = st.product_id"
        " WHERE p.status = 'on_sale' AND st.units <= p.reorder_level"
        " ORDER BY v.code, s.code, p.code"
    ).fetchall()
    low = rows_list(rows)
    return {"low": low, "count": len(low)}
