"""Budgets and invoicing: planned money, committed money, paid money.

A **budget** belongs to a production and breaks its money into
category lines, each carrying three numbers that must never be
confused: *planned* (what we said), *committed* (what we have signed
up to) and *actual* (what has really been spent). A contingency
percentage rides on top of the planned total. Budgets walk
``draft -> approved -> locked -> closed``: approval freezes planned
amounts (committed/actual may still move), locking freezes
everything, and the variance report shows per-category remaining
headroom and over-budget flags.

An **invoice** is a bill from a payee, optionally charged against a
budget (and through its lines, against specific budget lines) and/or
a production. Lines are quantity x unit price; tax is a basis-point
rate on the subtotal, rounded half up. Issuing requires at least one
line and a positive total, and posts each linked line's amount into
that budget line's *actual* exactly once (guarded per line, reversed
if the invoice is voided). Payments cannot exceed the balance,
partial payments move the invoice to ``partially_paid``, and an
invoice past its due date can be swept to ``overdue`` — where it
stays, even after a part payment, until it is paid in full. Voiding
is only possible before any payment.

Reports: an aging report buckets outstanding balances
(current / 1-30 / 31-60 / over 60 days past due), and a production
cost summary brings budget actuals, invoice balances, royalty
statement balances, contract fee estimates and front-of-house payroll
together — as components, since they can overlap (a royalty may also
sit in a budget line) and must not be silently double-counted.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, people, productions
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
    clean_email,
    clean_text,
    parse_date,
)
from cuelight.validation import (
    choice as _choice,
)

BUDGET_STATUSES = ("draft", "approved", "locked", "closed")
BUDGET_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "closed"),
    "approved": ("locked", "closed"),
    "locked": ("closed",),
    "closed": (),
}
BUDGET_CATEGORIES = (
    "cast_fees",
    "crew_fees",
    "venue",
    "set",
    "costume",
    "props",
    "lighting",
    "sound",
    "marketing",
    "royalties",
    "other",
)
INVOICE_STATUSES = ("draft", "issued", "partially_paid", "paid", "overdue", "void")
PAYMENT_METHODS = ("transfer", "cheque", "cash", "card")
DEFAULT_TERMS_DAYS = 30


# ------------------------------------------------------------------ budgets


def _budget_view(
    conn: sqlite3.Connection, budget_id: int, *, detail: bool = False
) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT b.*, pr.code AS production_code,
               (SELECT COUNT(*) FROM budget_lines l WHERE l.budget_id = b.id)
                   AS line_count,
               (SELECT COALESCE(SUM(planned_cents), 0) FROM budget_lines l
                 WHERE l.budget_id = b.id) AS planned_cents,
               (SELECT COALESCE(SUM(committed_cents), 0) FROM budget_lines l
                 WHERE l.budget_id = b.id) AS committed_cents,
               (SELECT COALESCE(SUM(actual_cents), 0) FROM budget_lines l
                 WHERE l.budget_id = b.id) AS actual_cents
          FROM budgets b JOIN productions pr ON pr.id = b.production_id
         WHERE b.id = ?
        """,
        (budget_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"budget {budget_id} not found", code="budget_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    planned = int(result["planned_cents"])
    contingency = apply_bp(planned, int(result["contingency_bp"]))
    result["contingency_cents"] = contingency
    result["planned_with_contingency_cents"] = planned + contingency
    result["remaining_cents"] = planned + contingency - int(result["actual_cents"])
    if detail:
        result["lines"] = _budget_lines(conn, budget_id)
    return result


def _budget_lines(conn: sqlite3.Connection, budget_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM budget_lines WHERE budget_id = ? ORDER BY category, id",
        (budget_id,),
    ).fetchall()
    lines = rows_list(rows)
    for line in lines:
        line["remaining_cents"] = int(line["planned_cents"]) - int(line["actual_cents"])
        line["over_budget"] = int(line["actual_cents"]) > int(line["planned_cents"])
    return lines


def get_budget(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a budget by code, with its lines and rolled-up totals."""
    row = conn.execute(
        "SELECT id FROM budgets WHERE code = ?", (clean_code(code, "budget code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"budget {code} not found", code="budget_not_found")
    return _budget_view(conn, int(row["id"]), detail=True)


def add_budget(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    name: str,
    contingency_bp: int = 0,
) -> dict[str, Any]:
    """Open a draft budget for a production."""
    budget_code = clean_code(code, "budget code")
    bounded_int(contingency_bp, "contingency_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if conn.execute("SELECT id FROM budgets WHERE code = ?", (budget_code,)).fetchone():
            raise ConflictError(f"budget {budget_code} already exists", code="budget_exists")
        cursor = conn.execute(
            "INSERT INTO budgets (code, production_id, name, contingency_bp)"
            " VALUES (?, ?, ?, ?)",
            (
                budget_code,
                production["id"],
                clean_text(name, "name", max_length=160),
                contingency_bp,
            ),
        )
        budget_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "finance.budget_add",
            "budget",
            budget_id,
            {"code": budget_code, "production": production["code"]},
        )
    return _budget_view(conn, budget_id, detail=True)


def list_budgets(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List budgets with rolled-up totals, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("b.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        _choice(status, BUDGET_STATUSES, "status")
        clauses.append("b.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT b.id FROM budgets b {where} ORDER BY b.code", params).fetchall()
    return [_budget_view(conn, int(row["id"])) for row in rows]


def update_budget(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    name: str | None = None,
    contingency_bp: int | None = None,
) -> dict[str, Any]:
    """Rename a budget or (in draft only) change its contingency."""
    with mutate(conn):
        budget = get_budget(conn, code)
        if budget["status"] in ("locked", "closed"):
            raise StateError(f"budget {budget['code']} is {budget['status']}", code="budget_locked")
        if contingency_bp is not None:
            bounded_int(contingency_bp, "contingency_bp", minimum=0, maximum=10_000)
            if budget["status"] != "draft":
                raise StateError(
                    "contingency is frozen once the budget is approved",
                    code="budget_approved",
                )
        new_name = str(budget["name"]) if name is None else clean_text(name, "name", max_length=160)
        new_contingency = (
            int(budget["contingency_bp"]) if contingency_bp is None else contingency_bp
        )
        conn.execute(
            "UPDATE budgets SET name = ?, contingency_bp = ? WHERE id = ?",
            (new_name, new_contingency, budget["id"]),
        )
        audit.record(
            conn,
            actor,
            "finance.budget_update",
            "budget",
            int(budget["id"]),
            {"contingency_bp": new_contingency},
        )
    return _budget_view(conn, int(budget["id"]), detail=True)


def set_budget_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a budget through draft/approved/locked/closed.

    Approving requires at least one line with planned money; after
    approval planned amounts freeze, after locking everything does.
    """
    _choice(status, BUDGET_STATUSES, "status")
    with mutate(conn):
        budget = get_budget(conn, code)
        allowed = BUDGET_TRANSITIONS[str(budget["status"])]
        if status not in allowed:
            raise StateError(
                f"budget {budget['code']} cannot move from {budget['status']} to {status}",
                code="budget_transition",
            )
        if status == "approved" and (
            int(budget["line_count"]) == 0 or int(budget["planned_cents"]) == 0
        ):
            raise StateError(
                "approving needs at least one line with planned money",
                code="budget_empty",
            )
        conn.execute("UPDATE budgets SET status = ? WHERE id = ?", (status, budget["id"]))
        audit.record(
            conn,
            actor,
            "finance.budget_status",
            "budget",
            int(budget["id"]),
            {"from": budget["status"], "to": status},
        )
    return _budget_view(conn, int(budget["id"]), detail=True)


def add_budget_line(
    conn: sqlite3.Connection,
    actor: str,
    *,
    budget_code: str,
    category: str,
    planned_cents: int = 0,
    committed_cents: int = 0,
    actual_cents: int = 0,
    description: str = "",
) -> dict[str, Any]:
    """Add a category line to a draft budget."""
    _choice(category, BUDGET_CATEGORIES, "category")
    for field, value in (
        ("planned", planned_cents),
        ("committed", committed_cents),
        ("actual", actual_cents),
    ):
        bounded_int(value, field, minimum=0, maximum=1_000_000_000)
    with mutate(conn):
        budget = get_budget(conn, budget_code)
        if budget["status"] != "draft":
            raise StateError(
                f"budget {budget['code']} is {budget['status']};"
                " lines are added while it is a draft",
                code="budget_not_draft",
            )
        cursor = conn.execute(
            "INSERT INTO budget_lines (budget_id, category, description,"
            " planned_cents, committed_cents, actual_cents)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                budget["id"],
                category,
                clean_text(description, "description", max_length=300, allow_empty=True),
                planned_cents,
                committed_cents,
                actual_cents,
            ),
        )
        line_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "finance.budget_line_add",
            "budget_line",
            line_id,
            {"budget": budget["code"], "category": category, "planned_cents": planned_cents},
        )
    return _budget_line_view(conn, line_id)


def _budget_line_view(conn: sqlite3.Connection, line_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT l.*, b.code AS budget_code, b.status AS budget_status"
        " FROM budget_lines l JOIN budgets b ON b.id = l.budget_id WHERE l.id = ?",
        (line_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"budget line {line_id} not found", code="budget_line_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["remaining_cents"] = int(result["planned_cents"]) - int(result["actual_cents"])
    result["over_budget"] = int(result["actual_cents"]) > int(result["planned_cents"])
    return result


def update_budget_line(
    conn: sqlite3.Connection,
    actor: str,
    line_id: int,
    *,
    planned_cents: int | None = None,
    committed_cents: int | None = None,
    actual_cents: int | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """Update a line's money, honouring the budget's freeze state.

    Draft: anything moves. Approved: planned is frozen, committed and
    actual may move. Locked/closed: nothing moves.
    """
    with mutate(conn):
        line = _budget_line_view(conn, line_id)
        status = str(line["budget_status"])
        if status in ("locked", "closed"):
            raise StateError(
                f"budget {line['budget_code']} is {status}; its lines are frozen",
                code="budget_locked",
            )
        if (
            status == "approved"
            and planned_cents is not None
            and planned_cents != int(line["planned_cents"])
        ):
            raise StateError(
                "planned amounts are frozen once the budget is approved",
                code="budget_approved",
            )
        values: dict[str, int] = {}
        for field, value in (
            ("planned_cents", planned_cents),
            ("committed_cents", committed_cents),
            ("actual_cents", actual_cents),
        ):
            chosen = int(line[field]) if value is None else value
            bounded_int(chosen, field, minimum=0, maximum=1_000_000_000)
            values[field] = chosen
        new_description = (
            str(line["description"])
            if description is None
            else clean_text(description, "description", max_length=300, allow_empty=True)
        )
        conn.execute(
            "UPDATE budget_lines SET planned_cents = ?, committed_cents = ?,"
            " actual_cents = ?, description = ? WHERE id = ?",
            (
                values["planned_cents"],
                values["committed_cents"],
                values["actual_cents"],
                new_description,
                line_id,
            ),
        )
        audit.record(conn, actor, "finance.budget_line_update", "budget_line", line_id, values)
    return _budget_line_view(conn, line_id)


def budget_variance(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Per-category planned/committed/actual with headroom and flags."""
    budget = get_budget(conn, code)
    categories: dict[str, dict[str, Any]] = {}
    for line in budget["lines"]:
        entry = categories.setdefault(
            str(line["category"]),
            {
                "category": line["category"],
                "planned_cents": 0,
                "committed_cents": 0,
                "actual_cents": 0,
                "lines": 0,
            },
        )
        entry["planned_cents"] += int(line["planned_cents"])
        entry["committed_cents"] += int(line["committed_cents"])
        entry["actual_cents"] += int(line["actual_cents"])
        entry["lines"] += 1
    rows: list[dict[str, Any]] = []
    for category in BUDGET_CATEGORIES:
        if category not in categories:
            continue
        entry = categories[category]
        planned = int(entry["planned_cents"])
        actual = int(entry["actual_cents"])
        entry["remaining_cents"] = planned - actual
        entry["spent_bp"] = actual * 10_000 // planned if planned else 0
        entry["over_budget"] = actual > planned
        entry["committed_over_planned"] = int(entry["committed_cents"]) > planned
        rows.append(entry)
    return {
        "budget_code": budget["code"],
        "production_code": budget["production_code"],
        "status": budget["status"],
        "categories": rows,
        "planned_cents": budget["planned_cents"],
        "contingency_cents": budget["contingency_cents"],
        "planned_with_contingency_cents": budget["planned_with_contingency_cents"],
        "committed_cents": budget["committed_cents"],
        "actual_cents": budget["actual_cents"],
        "remaining_cents": budget["remaining_cents"],
        "spent_bp": (
            int(budget["actual_cents"]) * 10_000 // int(budget["planned_cents"])
            if int(budget["planned_cents"])
            else 0
        ),
        "over_budget_categories": [r["category"] for r in rows if r["over_budget"]],
    }


# ----------------------------------------------------------------- invoices


def _invoice_view(
    conn: sqlite3.Connection, invoice_id: int, *, detail: bool = False
) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT i.*, b.code AS budget_code, pr.code AS production_code,
               (SELECT COUNT(*) FROM invoice_lines l WHERE l.invoice_id = i.id)
                   AS line_count
          FROM invoices i
          LEFT JOIN budgets b ON b.id = i.budget_id
          LEFT JOIN productions pr ON pr.id = i.production_id
         WHERE i.id = ?
        """,
        (invoice_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"invoice {invoice_id} not found", code="invoice_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["balance_cents"] = int(result["total_cents"]) - int(result["paid_cents"])
    if detail:
        result["lines"] = rows_list(
            conn.execute(
                "SELECT l.*, bl.category AS budget_category"
                " FROM invoice_lines l"
                " LEFT JOIN budget_lines bl ON bl.id = l.budget_line_id"
                " WHERE l.invoice_id = ? ORDER BY l.id",
                (invoice_id,),
            ).fetchall()
        )
        result["payments"] = rows_list(
            conn.execute(
                "SELECT * FROM invoice_payments WHERE invoice_id = ?" " ORDER BY paid_on, id",
                (invoice_id,),
            ).fetchall()
        )
    return result


def get_invoice(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch an invoice by code, with lines and payments."""
    row = conn.execute(
        "SELECT id FROM invoices WHERE code = ?", (clean_code(code, "invoice code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"invoice {code} not found", code="invoice_not_found")
    return _invoice_view(conn, int(row["id"]), detail=True)


def _recompute_totals(conn: sqlite3.Connection, invoice_id: int) -> None:
    invoice = _invoice_view(conn, invoice_id)
    subtotal = int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS n FROM invoice_lines" " WHERE invoice_id = ?",
            (invoice_id,),
        ).fetchone()["n"]
    )
    tax = apply_bp(subtotal, int(invoice["tax_bp"]))
    conn.execute(
        "UPDATE invoices SET subtotal_cents = ?, tax_cents = ?, total_cents = ?" " WHERE id = ?",
        (subtotal, tax, subtotal + tax, invoice_id),
    )


def add_invoice(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    payee_name: str,
    payee_email: str = "",
    budget_code: str | None = None,
    production_code: str | None = None,
    tax_bp: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Open a draft invoice from a payee.

    Charged against a budget, a production, both (they must agree) or
    neither (a house overhead bill). A locked/closed budget takes no
    new invoices.
    """
    invoice_code = clean_code(code, "invoice code")
    bounded_int(tax_bp, "tax_bp", minimum=0, maximum=10_000)
    email = clean_email(payee_email) if payee_email else ""
    budget: dict[str, Any] | None = None
    production_id: int | None = None
    with mutate(conn):
        if budget_code is not None:
            budget = get_budget(conn, budget_code)
            if budget["status"] in ("locked", "closed"):
                raise StateError(
                    f"budget {budget['code']} is {budget['status']};" " it takes no new invoices",
                    code="budget_locked",
                )
            production_id = int(budget["production_id"])
        if production_code is not None:
            production = productions.get_production(conn, production_code)
            if production_id is not None and production_id != int(production["id"]):
                raise ConflictError(
                    f"budget {budget_code} belongs to"
                    f" {budget['production_code'] if budget else ''},"
                    f" not {production['code']}",
                    code="invoice_production_mismatch",
                )
            production_id = int(production["id"])
        if conn.execute("SELECT id FROM invoices WHERE code = ?", (invoice_code,)).fetchone():
            raise ConflictError(f"invoice {invoice_code} already exists", code="invoice_exists")
        cursor = conn.execute(
            "INSERT INTO invoices (code, budget_id, production_id, payee_name,"
            " payee_email, tax_bp, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                invoice_code,
                int(budget["id"]) if budget else None,
                production_id,
                clean_text(payee_name, "payee_name", max_length=160),
                email,
                tax_bp,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        invoice_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "finance.invoice_add",
            "invoice",
            invoice_id,
            {"code": invoice_code, "payee": payee_name},
        )
    return _invoice_view(conn, invoice_id, detail=True)


def add_invoice_line(
    conn: sqlite3.Connection,
    actor: str,
    *,
    invoice_code: str,
    description: str,
    unit_cents: int,
    quantity: int = 1,
    budget_line_id: int | None = None,
) -> dict[str, Any]:
    """Add a quantity x unit-price line to a draft invoice."""
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    bounded_int(unit_cents, "unit_price", minimum=0, maximum=1_000_000_000)
    with mutate(conn):
        invoice = get_invoice(conn, invoice_code)
        if invoice["status"] != "draft":
            raise StateError(
                f"invoice {invoice['code']} is {invoice['status']};"
                " lines are added while it is a draft",
                code="invoice_not_draft",
            )
        if budget_line_id is not None:
            line = _budget_line_view(conn, budget_line_id)
            if invoice["budget_id"] is None or int(line["budget_id"]) != int(invoice["budget_id"]):
                raise ConflictError(
                    f"budget line {budget_line_id} does not belong to invoice"
                    f" {invoice['code']}'s budget",
                    code="invoice_budget_line_mismatch",
                )
        amount = quantity * unit_cents
        cursor = conn.execute(
            "INSERT INTO invoice_lines (invoice_id, budget_line_id, description,"
            " quantity, unit_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                invoice["id"],
                budget_line_id,
                clean_text(description, "description", max_length=300),
                quantity,
                unit_cents,
                amount,
            ),
        )
        line_id = int(cursor.lastrowid or 0)
        _recompute_totals(conn, int(invoice["id"]))
        audit.record(
            conn,
            actor,
            "finance.invoice_line_add",
            "invoice_line",
            line_id,
            {"invoice": invoice["code"], "amount_cents": amount},
        )
    return _invoice_view(conn, int(invoice["id"]), detail=True)


def issue_invoice(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    issued_on: str,
    due_on: str | None = None,
) -> dict[str, Any]:
    """Issue a draft invoice and post linked lines to budget actuals.

    Needs at least one line and a positive total. Each linked line's
    amount lands in its budget line's actual exactly once; voiding
    the invoice (before any payment) reverses the posting.
    """
    issued = parse_date(issued_on, "issued_on")
    due = parse_date(due_on, "due_on") if due_on else issued + timedelta(days=DEFAULT_TERMS_DAYS)
    if due < issued:
        raise ValidationError("due_on is before issued_on", code="bad_date_range")
    with mutate(conn):
        invoice = get_invoice(conn, code)
        if invoice["status"] != "draft":
            raise StateError(
                f"invoice {invoice['code']} is {invoice['status']}; only a draft issues",
                code="invoice_state",
            )
        if int(invoice["line_count"]) == 0:
            raise StateError(f"invoice {invoice['code']} has no lines", code="invoice_empty")
        if int(invoice["total_cents"]) <= 0:
            raise StateError(
                f"invoice {invoice['code']} totals zero; nothing to issue",
                code="invoice_zero_total",
            )
        if invoice["budget_id"] is not None:
            budget = _budget_view(conn, int(invoice["budget_id"]))
            if budget["status"] in ("locked", "closed"):
                raise StateError(
                    f"budget {budget['code']} is {budget['status']};"
                    " actuals can no longer post to it",
                    code="budget_locked",
                )
        for line in invoice["lines"]:
            if line["budget_line_id"] is not None and not int(line["actual_posted"]):
                conn.execute(
                    "UPDATE budget_lines SET actual_cents = actual_cents + ?" " WHERE id = ?",
                    (line["amount_cents"], line["budget_line_id"]),
                )
                conn.execute(
                    "UPDATE invoice_lines SET actual_posted = 1 WHERE id = ?",
                    (line["id"],),
                )
        conn.execute(
            "UPDATE invoices SET status = 'issued', issued_on = ?, due_on = ?" " WHERE id = ?",
            (issued.isoformat(), due.isoformat(), invoice["id"]),
        )
        audit.record(
            conn,
            actor,
            "finance.invoice_issue",
            "invoice",
            int(invoice["id"]),
            {"total_cents": invoice["total_cents"], "due_on": due.isoformat()},
        )
    return _invoice_view(conn, int(invoice["id"]), detail=True)


def pay_invoice(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "transfer",
    reference: str = "",
) -> dict[str, Any]:
    """Record a payment; it cannot exceed the outstanding balance.

    Paying in full settles the invoice. A part payment moves it to
    ``partially_paid`` — unless it is already ``overdue``, where it
    stays until settled.
    """
    _choice(method, PAYMENT_METHODS, "method")
    bounded_int(amount_cents, "amount", minimum=1, maximum=1_000_000_000)
    paid = parse_date(paid_on, "paid_on")
    with mutate(conn):
        invoice = get_invoice(conn, code)
        if invoice["status"] not in ("issued", "partially_paid", "overdue"):
            raise StateError(
                f"invoice {invoice['code']} is {invoice['status']}; it cannot take a payment",
                code="invoice_state",
            )
        if invoice["issued_on"] and paid < parse_date(str(invoice["issued_on"])):
            raise ValidationError("paid_on precedes the issue date", code="bad_date_range")
        balance = int(invoice["balance_cents"])
        if amount_cents > balance:
            raise ConflictError(
                f"payment exceeds the outstanding balance of {balance} cents",
                code="invoice_overpayment",
            )
        new_paid = int(invoice["paid_cents"]) + amount_cents
        if new_paid == int(invoice["total_cents"]):
            new_status = "paid"
        elif invoice["status"] == "overdue":
            new_status = "overdue"
        else:
            new_status = "partially_paid"
        cursor = conn.execute(
            "INSERT INTO invoice_payments (invoice_id, paid_on, amount_cents,"
            " method, reference) VALUES (?, ?, ?, ?, ?)",
            (
                invoice["id"],
                paid.isoformat(),
                amount_cents,
                method,
                clean_text(reference, "reference", max_length=120, allow_empty=True),
            ),
        )
        payment_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE invoices SET paid_cents = ?, status = ? WHERE id = ?",
            (new_paid, new_status, invoice["id"]),
        )
        audit.record(
            conn,
            actor,
            "finance.invoice_pay",
            "invoice",
            int(invoice["id"]),
            {"payment": payment_id, "amount_cents": amount_cents, "status": new_status},
        )
    return _invoice_view(conn, int(invoice["id"]), detail=True)


def void_invoice(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Void an invoice before any payment, reversing budget actuals."""
    with mutate(conn):
        invoice = get_invoice(conn, code)
        if invoice["status"] in ("paid", "void"):
            raise StateError(
                f"invoice {invoice['code']} is {invoice['status']}", code="invoice_state"
            )
        if int(invoice["paid_cents"]) > 0:
            raise StateError(
                f"invoice {invoice['code']} has payments; it cannot be voided",
                code="invoice_has_payments",
            )
        for line in invoice["lines"]:
            if line["budget_line_id"] is not None and int(line["actual_posted"]):
                conn.execute(
                    "UPDATE budget_lines SET actual_cents = actual_cents - ?" " WHERE id = ?",
                    (line["amount_cents"], line["budget_line_id"]),
                )
                conn.execute(
                    "UPDATE invoice_lines SET actual_posted = 0 WHERE id = ?",
                    (line["id"],),
                )
        conn.execute("UPDATE invoices SET status = 'void' WHERE id = ?", (invoice["id"],))
        audit.record(conn, actor, "finance.invoice_void", "invoice", int(invoice["id"]), {})
    return _invoice_view(conn, int(invoice["id"]), detail=True)


def list_invoices(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    production_code: str | None = None,
    budget_code: str | None = None,
) -> list[dict[str, Any]]:
    """List invoices, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        _choice(status, INVOICE_STATUSES, "status")
        clauses.append("i.status = ?")
        params.append(status)
    if production_code is not None:
        clauses.append("i.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if budget_code is not None:
        clauses.append("i.budget_id = ?")
        params.append(get_budget(conn, budget_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT i.id FROM invoices i {where} ORDER BY i.due_on, i.code", params
    ).fetchall()
    return [_invoice_view(conn, int(row["id"])) for row in rows]


def mark_overdue(conn: sqlite3.Connection, actor: str, *, as_of: str) -> list[dict[str, Any]]:
    """Sweep issued/partly-paid invoices past due into ``overdue``."""
    today = parse_date(as_of, "as_of")
    with mutate(conn):
        rows = conn.execute(
            "SELECT id, code FROM invoices"
            " WHERE status IN ('issued', 'partially_paid')"
            " AND due_on IS NOT NULL AND due_on < ? ORDER BY due_on, code",
            (today.isoformat(),),
        ).fetchall()
        for row in rows:
            conn.execute("UPDATE invoices SET status = 'overdue' WHERE id = ?", (row["id"],))
            audit.record(
                conn,
                actor,
                "finance.invoice_overdue",
                "invoice",
                int(row["id"]),
                {"as_of": today.isoformat()},
            )
    return [_invoice_view(conn, int(row["id"])) for row in rows]


def aging_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Outstanding balances bucketed by days past due."""
    today = parse_date(as_of, "as_of")
    rows = conn.execute(
        "SELECT id FROM invoices WHERE status IN ('issued', 'partially_paid', 'overdue')"
        " ORDER BY due_on, code"
    ).fetchall()
    buckets: dict[str, dict[str, Any]] = {
        name: {"bucket": name, "invoices": 0, "balance_cents": 0}
        for name in ("current", "1_30", "31_60", "over_60")
    }
    entries: list[dict[str, Any]] = []
    for row in rows:
        invoice = _invoice_view(conn, int(row["id"]))
        due = parse_date(str(invoice["due_on"])) if invoice["due_on"] else today
        days = (today - due).days
        if days <= 0:
            bucket = "current"
        elif days <= 30:
            bucket = "1_30"
        elif days <= 60:
            bucket = "31_60"
        else:
            bucket = "over_60"
        buckets[bucket]["invoices"] += 1
        buckets[bucket]["balance_cents"] += int(invoice["balance_cents"])
        entries.append(
            {
                "code": invoice["code"],
                "payee_name": invoice["payee_name"],
                "production_code": invoice["production_code"],
                "status": invoice["status"],
                "due_on": invoice["due_on"],
                "days_overdue": max(0, days),
                "bucket": bucket,
                "balance_cents": invoice["balance_cents"],
            }
        )
    return {
        "as_of": today.isoformat(),
        "buckets": list(buckets.values()),
        "outstanding_cents": sum(int(b["balance_cents"]) for b in buckets.values()),
        "invoices": entries,
    }


# ------------------------------------------------------------------ summary


def production_cost(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Cost components for one production, kept separate on purpose.

    Budget actuals, outstanding invoice balances, royalty statement
    balances, contract fee estimates (weekly fees over the contract
    span plus per-performance fees for performed nights) and completed
    front-of-house payroll. Components can overlap — a royalty may
    also sit in a budget line — so no single grand total is claimed.
    """
    production = productions.get_production(conn, production_code)
    budgets = list_budgets(conn, production_code=production_code)
    invoices = [
        invoice
        for invoice in list_invoices(conn, production_code=production_code)
        if invoice["status"] not in ("draft", "void")
    ]
    royalty_row = conn.execute(
        """
        SELECT COALESCE(SUM(s.amount_due_cents), 0) AS due,
               COALESCE((SELECT SUM(p.amount_cents) FROM royalty_payments p
                          JOIN royalty_statements s2 ON s2.id = p.statement_id
                          JOIN licences li2 ON li2.id = s2.licence_id
                         WHERE li2.production_id = ? AND s2.status != 'void'), 0)
                   AS paid
          FROM royalty_statements s
          JOIN licences li ON li.id = s.licence_id
         WHERE li.production_id = ? AND s.status IN ('issued', 'paid')
        """,
        (production["id"], production["id"]),
    ).fetchone()
    royalty_due = int(royalty_row["due"])
    royalty_paid = int(royalty_row["paid"])
    performed = int(
        conn.execute(
            "SELECT COUNT(*) AS n FROM performances"
            " WHERE production_id = ? AND status = 'performed'",
            (production["id"],),
        ).fetchone()["n"]
    )
    contract_rows = conn.execute(
        "SELECT * FROM contracts WHERE production_id = ?"
        " AND status IN ('signed', 'active') ORDER BY id",
        (production["id"],),
    ).fetchall()
    contract_estimates = [
        people.contract_cost_estimate(dict(row), performed) for row in contract_rows
    ]
    foh_row = conn.execute(
        """
        SELECT COALESCE(SUM(a.pay_cents), 0) AS pay,
               COALESCE(SUM(a.hours_worked_minutes), 0) AS minutes,
               COUNT(*) AS shifts
          FROM foh_assignments a
          JOIN foh_shifts s ON s.id = a.shift_id
          JOIN performances pf ON pf.id = s.performance_id
         WHERE pf.production_id = ? AND a.status = 'completed'
        """,
        (production["id"],),
    ).fetchone()
    return {
        "production_code": production["code"],
        "performed_performances": performed,
        "budgets": [
            {
                "code": b["code"],
                "status": b["status"],
                "planned_cents": b["planned_cents"],
                "contingency_cents": b["contingency_cents"],
                "committed_cents": b["committed_cents"],
                "actual_cents": b["actual_cents"],
            }
            for b in budgets
        ],
        "budget_planned_cents": sum(int(b["planned_cents"]) for b in budgets),
        "budget_actual_cents": sum(int(b["actual_cents"]) for b in budgets),
        "invoices_outstanding_cents": sum(int(i["balance_cents"]) for i in invoices),
        "invoices_paid_cents": sum(int(i["paid_cents"]) for i in invoices),
        "royalty_due_cents": royalty_due,
        "royalty_paid_cents": royalty_paid,
        "royalty_balance_cents": royalty_due - royalty_paid,
        "contract_estimate_cents": sum(int(e["total_cents"]) for e in contract_estimates),
        "contracts": contract_estimates,
        "foh_payroll_cents": int(foh_row["pay"]),
        "foh_worked_minutes": int(foh_row["minutes"]),
        "foh_completed_shifts": int(foh_row["shifts"]),
        "outstanding_cents": sum(int(i["balance_cents"]) for i in invoices)
        + (royalty_due - royalty_paid),
    }


__all__ = [
    "BUDGET_CATEGORIES",
    "BUDGET_STATUSES",
    "INVOICE_STATUSES",
    "PAYMENT_METHODS",
    "add_budget",
    "add_budget_line",
    "add_invoice",
    "add_invoice_line",
    "aging_report",
    "budget_variance",
    "get_budget",
    "get_invoice",
    "issue_invoice",
    "list_budgets",
    "list_invoices",
    "mark_overdue",
    "pay_invoice",
    "production_cost",
    "set_budget_status",
    "update_budget",
    "update_budget_line",
    "void_invoice",
]
