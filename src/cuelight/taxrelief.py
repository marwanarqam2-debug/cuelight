"""Theatre production tax relief: qualifying spend and claims.

A **qualifying production** wraps one production on the books with
the relief company's name, the accounting period the spend must
fall in, an **enhancement rate** and a **relief rate** (both basis
points), and the **surrenderable loss** cap. **Expenditure
categories** (cast wages, set build, venue hire...) each carry the
percentage of their spend that qualifies; **expenditure lines**
record dated spend against a category, and a line outside the
production period is refused.

The arithmetic is exact integer cents, every step rounded half up:

* qualifying spend = sum over lines of amount x category rate;
* enhanced deduction = qualifying + qualifying x enhancement rate;
* surrenderable amount = the smaller of the enhanced deduction and
  the surrenderable-loss cap;
* relief = surrenderable amount x relief rate.

A **claim** snapshots the live expenditure lines and the computed
figures at creation, so later edits never rewrite a filed claim.
The lifecycle is draft -> submitted (by a second person, never the
creator) -> accepted or rejected (decided by someone other than
the submitter) -> paid for exactly the relief amount under a
payment reference. Expenditure is locked while a claim is
submitted, accepted or paid; an **amendment** drafts a new version
superseding the old claim, unlocking the lines, and the old claim
is superseded the moment the amendment is submitted. The relief
delta against the superseded claim is reported on the amendment.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, productions
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_text,
    parse_date,
    require_actor,
)

PRODUCTION_STATUSES = ("active", "closed")
CATEGORY_STATUSES = ("active", "retired")
EXPENDITURE_STATUSES = ("active", "void")
CLAIM_STATUSES = (
    "draft",
    "submitted",
    "accepted",
    "paid",
    "rejected",
    "superseded",
    "withdrawn",
)
DECISIONS = ("accepted", "rejected")
LIVE_CLAIM_STATUSES = ("submitted", "accepted", "paid")


def compute_relief(
    lines: list[tuple[int, int]],
    *,
    enhancement_bp: int,
    relief_rate_bp: int,
    surrenderable_loss_cents: int,
) -> dict[str, int]:
    """The exact relief arithmetic for a set of expenditure lines.

    ``lines`` is ``(amount_cents, qualifying_bp)`` per line. Each
    line's qualifying part rounds half up on its own; the
    enhancement and relief steps round half up once each.
    """
    total = sum(amount for amount, _bp in lines)
    qualifying = sum(apply_bp(amount, bp) for amount, bp in lines)
    enhanced = qualifying + apply_bp(qualifying, enhancement_bp)
    surrenderable = min(enhanced, surrenderable_loss_cents)
    relief = apply_bp(surrenderable, relief_rate_bp)
    return {
        "total_spend_cents": total,
        "qualifying_spend_cents": qualifying,
        "enhanced_deduction_cents": enhanced,
        "surrenderable_cents": surrenderable,
        "relief_cents": relief,
        "capped_by_loss": int(enhanced > surrenderable_loss_cents),
    }


# ----------------------------------------------------------------- fetchers


def _production_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, p.code AS production_code, p.title AS production_title,"
        " p.status AS production_status"
        " FROM taxrelief_productions t"
        " JOIN productions p ON p.id = t.production_id WHERE t.code = ?",
        (clean_code(code, "qualifying production code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"qualifying production {code} not found", code="relief_production_not_found"
        )
    return dict(row)


def _category_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM taxrelief_categories WHERE code = ?",
        (clean_code(code, "category code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"category {code} not found", code="category_not_found")
    return dict(row)


def _expenditure_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, t.code AS relief_production_code,"
        " c.code AS category_code, c.name AS category_name, c.qualifying_bp"
        " FROM taxrelief_expenditure e"
        " JOIN taxrelief_productions t ON t.id = e.relief_production_id"
        " JOIN taxrelief_categories c ON c.id = e.category_id"
        " WHERE e.code = ?",
        (clean_code(code, "expenditure code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"expenditure {code} not found", code="expenditure_not_found")
    return dict(row)


def _claim_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, t.code AS relief_production_code, t.company_name,"
        " p.code AS production_code,"
        " s.code AS supersedes_code, s.relief_cents AS superseded_relief_cents,"
        " s.status AS superseded_status,"
        " (SELECT COUNT(*) FROM taxrelief_claim_lines l"
        "   WHERE l.claim_id = c.id) AS line_count"
        " FROM taxrelief_claims c"
        " JOIN taxrelief_productions t ON t.id = c.relief_production_id"
        " JOIN productions p ON p.id = t.production_id"
        " LEFT JOIN taxrelief_claims s ON s.id = c.supersedes_id"
        " WHERE c.code = ?",
        (clean_code(code, "claim code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"claim {code} not found", code="claim_not_found")
    return dict(row)


def _live_lines(conn: sqlite3.Connection, relief_production_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT e.*, c.code AS category_code, c.qualifying_bp"
        " FROM taxrelief_expenditure e"
        " JOIN taxrelief_categories c ON c.id = e.category_id"
        " WHERE e.relief_production_id = ? AND e.status = 'active'"
        " ORDER BY e.spent_on, e.code",
        (relief_production_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _figures(
    conn: sqlite3.Connection, production: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    lines = _live_lines(conn, int(production["id"]))
    figures = compute_relief(
        [(int(line["amount_cents"]), int(line["qualifying_bp"])) for line in lines],
        enhancement_bp=int(production["enhancement_bp"]),
        relief_rate_bp=int(production["relief_rate_bp"]),
        surrenderable_loss_cents=int(production["surrenderable_loss_cents"]),
    )
    return lines, figures


def _lines_locked(conn: sqlite3.Connection, relief_production_id: int) -> bool:
    """Expenditure locks under a live claim, until an amendment drafts."""
    row = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM taxrelief_claims"
        "   WHERE relief_production_id = ?"
        "   AND status IN ('submitted', 'accepted', 'paid')) AS live,"
        " (SELECT COUNT(*) FROM taxrelief_claims"
        "   WHERE relief_production_id = ? AND status = 'draft') AS drafts",
        (relief_production_id, relief_production_id),
    ).fetchone()
    return int(row["live"]) > 0 and int(row["drafts"]) == 0


def _require_unlocked(conn: sqlite3.Connection, production: dict[str, Any]) -> None:
    if production["status"] != "active":
        raise StateError(
            f"qualifying production {production['code']} is closed",
            code="relief_production_closed",
        )
    if _lines_locked(conn, int(production["id"])):
        raise StateError(
            f"expenditure for {production['code']} is locked under a live"
            " claim; draft an amendment to change it",
            code="expenditure_locked",
        )


# ------------------------------------------------------------- productions


def add_relief_production(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    company_name: str,
    period_from_on: str,
    period_to_on: str,
    enhancement_bp: int,
    relief_rate_bp: int,
    surrenderable_loss_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register a production as qualifying for tax relief."""
    actor = require_actor(actor)
    relief_code = clean_code(code, "qualifying production code")
    bounded_int(enhancement_bp, "enhancement_bp", minimum=0, maximum=10_000)
    bounded_int(relief_rate_bp, "relief_rate_bp", minimum=1, maximum=10_000)
    bounded_cents(
        surrenderable_loss_cents,
        "surrenderable_loss_cents",
        minimum=0,
        maximum=10_000_000_000,
    )
    start = parse_date(period_from_on, "period_from_on")
    end = parse_date(period_to_on, "period_to_on")
    if end < start:
        raise ValidationError(
            "period_to_on must not precede period_from_on", code="bad_period_dates"
        )
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] == "cancelled":
            raise StateError(
                f"production {production['code']} is cancelled",
                code="production_cancelled",
            )
        if conn.execute(
            "SELECT id FROM taxrelief_productions WHERE code = ?", (relief_code,)
        ).fetchone():
            raise ConflictError(
                f"qualifying production {relief_code} already exists",
                code="relief_production_exists",
            )
        clash = conn.execute(
            "SELECT code FROM taxrelief_productions WHERE production_id = ?",
            (production["id"],),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"production {production['code']} already qualifies as" f" {clash['code']}",
                code="production_already_qualifying",
            )
        cursor = conn.execute(
            "INSERT INTO taxrelief_productions (code, production_id,"
            " company_name, period_from_on, period_to_on, enhancement_bp,"
            " relief_rate_bp, surrenderable_loss_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                relief_code,
                production["id"],
                clean_text(company_name, "company_name"),
                start.isoformat(),
                end.isoformat(),
                enhancement_bp,
                relief_rate_bp,
                surrenderable_loss_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.production_add",
            "taxrelief_production",
            int(cursor.lastrowid or 0),
            {"code": relief_code, "production": production["code"]},
        )
    return get_relief_production(conn, relief_code)


def get_relief_production(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One qualifying production with its live relief position."""
    production = _production_record(conn, code)
    lines, figures = _figures(conn, production)
    production["expenditure_lines"] = len(lines)
    production.update(figures)
    production["capped_by_loss"] = bool(figures["capped_by_loss"])
    production["expenditure_locked"] = _lines_locked(conn, int(production["id"]))
    row = conn.execute(
        "SELECT code, status, version FROM taxrelief_claims"
        " WHERE relief_production_id = ? ORDER BY version DESC LIMIT 1",
        (production["id"],),
    ).fetchone()
    production["latest_claim_code"] = row["code"] if row else None
    production["latest_claim_status"] = row["status"] if row else None
    paid = conn.execute(
        "SELECT COALESCE(SUM(paid_cents), 0) AS n FROM taxrelief_claims"
        " WHERE relief_production_id = ? AND status = 'paid'",
        (production["id"],),
    ).fetchone()
    production["relief_paid_cents"] = int(paid["n"])
    return production


def list_relief_productions(
    conn: sqlite3.Connection, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Qualifying productions in period order, optionally filtered."""
    if status is not None:
        choice(status, PRODUCTION_STATUSES, "status")
    where = "WHERE status = ?" if status else ""
    params = [status] if status else []
    rows = conn.execute(
        f"SELECT code FROM taxrelief_productions {where}" " ORDER BY period_from_on, code",
        params,
    ).fetchall()
    return [get_relief_production(conn, str(row["code"])) for row in rows]


def update_relief_terms(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    enhancement_bp: int | None = None,
    relief_rate_bp: int | None = None,
    surrenderable_loss_cents: int | None = None,
) -> dict[str, Any]:
    """Adjust rates or the loss cap while no live claim relies on them."""
    actor = require_actor(actor)
    if enhancement_bp is not None:
        bounded_int(enhancement_bp, "enhancement_bp", minimum=0, maximum=10_000)
    if relief_rate_bp is not None:
        bounded_int(relief_rate_bp, "relief_rate_bp", minimum=1, maximum=10_000)
    if surrenderable_loss_cents is not None:
        bounded_cents(
            surrenderable_loss_cents,
            "surrenderable_loss_cents",
            minimum=0,
            maximum=10_000_000_000,
        )
    with mutate(conn):
        production = _production_record(conn, code)
        _require_unlocked(conn, production)
        conn.execute(
            "UPDATE taxrelief_productions SET enhancement_bp = ?,"
            " relief_rate_bp = ?, surrenderable_loss_cents = ? WHERE id = ?",
            (
                enhancement_bp if enhancement_bp is not None else int(production["enhancement_bp"]),
                relief_rate_bp if relief_rate_bp is not None else int(production["relief_rate_bp"]),
                surrenderable_loss_cents
                if surrenderable_loss_cents is not None
                else int(production["surrenderable_loss_cents"]),
                production["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.production_terms",
            "taxrelief_production",
            int(production["id"]),
            {"code": production["code"]},
        )
    return get_relief_production(conn, code)


def close_relief_production(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Close a qualifying production once no claim is in flight."""
    actor = require_actor(actor)
    with mutate(conn):
        production = _production_record(conn, code)
        if production["status"] == "closed":
            raise StateError(
                f"qualifying production {production['code']} is closed",
                code="relief_production_closed",
            )
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM taxrelief_claims"
            " WHERE relief_production_id = ?"
            " AND status IN ('draft', 'submitted', 'accepted')",
            (production["id"],),
        ).fetchone()
        if int(row["n"]) > 0:
            raise StateError(
                f"{production['code']} has a claim in flight; settle it first",
                code="claim_in_flight",
            )
        conn.execute(
            "UPDATE taxrelief_productions SET status = 'closed' WHERE id = ?",
            (production["id"],),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.production_close",
            "taxrelief_production",
            int(production["id"]),
            {"code": production["code"]},
        )
    return get_relief_production(conn, code)


# -------------------------------------------------------------- categories


def add_category(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    qualifying_bp: int,
    description: str = "",
) -> dict[str, Any]:
    """Define an expenditure category and its qualifying percentage."""
    actor = require_actor(actor)
    category_code = clean_code(code, "category code")
    bounded_int(qualifying_bp, "qualifying_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM taxrelief_categories WHERE code = ?", (category_code,)
        ).fetchone():
            raise ConflictError(f"category {category_code} already exists", code="category_exists")
        cursor = conn.execute(
            "INSERT INTO taxrelief_categories (code, name, qualifying_bp,"
            " description) VALUES (?, ?, ?, ?)",
            (
                category_code,
                clean_text(name, "name"),
                qualifying_bp,
                clean_text(description, "description", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.category_add",
            "taxrelief_category",
            int(cursor.lastrowid or 0),
            {"code": category_code, "qualifying_bp": qualifying_bp},
        )
    return get_category(conn, category_code)


def get_category(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One category with its live spend across productions."""
    category = _category_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS lines,"
        " COALESCE(SUM(amount_cents), 0) AS spend_cents"
        " FROM taxrelief_expenditure"
        " WHERE category_id = ? AND status = 'active'",
        (category["id"],),
    ).fetchone()
    category["expenditure_lines"] = int(row["lines"])
    category["spend_cents"] = int(row["spend_cents"])
    category["qualifying_cents"] = apply_bp(int(row["spend_cents"]), int(category["qualifying_bp"]))
    return category


def list_categories(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Expenditure categories by name, optionally filtered."""
    if status is not None:
        choice(status, CATEGORY_STATUSES, "status")
    where = "WHERE status = ?" if status else ""
    params = [status] if status else []
    rows = conn.execute(
        f"SELECT code FROM taxrelief_categories {where} ORDER BY name, code", params
    ).fetchall()
    return [get_category(conn, str(row["code"])) for row in rows]


def set_category_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Retire a category (existing lines keep their snapshot rates)."""
    actor = require_actor(actor)
    choice(status, CATEGORY_STATUSES, "status")
    with mutate(conn):
        category = _category_record(conn, code)
        if status == category["status"]:
            raise StateError(
                f"category {category['code']} is already {status}", code="no_transition"
            )
        conn.execute(
            "UPDATE taxrelief_categories SET status = ? WHERE id = ?",
            (status, category["id"]),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.category_status",
            "taxrelief_category",
            int(category["id"]),
            {"code": category["code"], "to": status},
        )
    return get_category(conn, code)


def set_category_rate(
    conn: sqlite3.Connection, actor: str, code: str, qualifying_bp: int
) -> dict[str, Any]:
    """Change a qualifying percentage for future claims."""
    actor = require_actor(actor)
    bounded_int(qualifying_bp, "qualifying_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        category = _category_record(conn, code)
        conn.execute(
            "UPDATE taxrelief_categories SET qualifying_bp = ? WHERE id = ?",
            (qualifying_bp, category["id"]),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.category_rate",
            "taxrelief_category",
            int(category["id"]),
            {"code": category["code"], "from": int(category["qualifying_bp"]), "to": qualifying_bp},
        )
    return get_category(conn, code)


# ------------------------------------------------------------- expenditure


def add_expenditure(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    relief_production_code: str,
    category_code: str,
    description: str,
    spent_on: str,
    amount_cents: int,
    supplier: str = "",
) -> dict[str, Any]:
    """Record one expenditure line inside the production period."""
    actor = require_actor(actor)
    expenditure_code = clean_code(code, "expenditure code")
    bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=10_000_000_000)
    spent = parse_date(spent_on, "spent_on")
    with mutate(conn):
        production = _production_record(conn, relief_production_code)
        _require_unlocked(conn, production)
        start = parse_date(str(production["period_from_on"]), "period_from_on")
        end = parse_date(str(production["period_to_on"]), "period_to_on")
        if not start <= spent <= end:
            raise ValidationError(
                f"spent {spent_on} outside the production period"
                f" {production['period_from_on']} to {production['period_to_on']}",
                code="spent_outside_period",
            )
        category = _category_record(conn, category_code)
        if category["status"] != "active":
            raise StateError(f"category {category['code']} is retired", code="category_retired")
        if conn.execute(
            "SELECT id FROM taxrelief_expenditure WHERE code = ?",
            (expenditure_code,),
        ).fetchone():
            raise ConflictError(
                f"expenditure {expenditure_code} already exists", code="expenditure_exists"
            )
        cursor = conn.execute(
            "INSERT INTO taxrelief_expenditure (code, relief_production_id,"
            " category_id, description, supplier, spent_on, amount_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                expenditure_code,
                production["id"],
                category["id"],
                clean_text(description, "description", max_length=500),
                clean_text(supplier, "supplier", allow_empty=True),
                spent.isoformat(),
                amount_cents,
            ),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.expenditure_add",
            "taxrelief_expenditure",
            int(cursor.lastrowid or 0),
            {
                "code": expenditure_code,
                "production": production["code"],
                "category": category["code"],
                "amount_cents": amount_cents,
            },
        )
    return get_expenditure(conn, expenditure_code)


def get_expenditure(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One expenditure line with its qualifying part at today's rate."""
    line = _expenditure_record(conn, code)
    line["qualifying_cents"] = apply_bp(int(line["amount_cents"]), int(line["qualifying_bp"]))
    return line


def list_expenditure(
    conn: sqlite3.Connection,
    *,
    relief_production_code: str | None = None,
    category_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Expenditure lines in spend order, optionally filtered."""
    if status is not None:
        choice(status, EXPENDITURE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if relief_production_code is not None:
        clauses.append("e.relief_production_id = ?")
        params.append(_production_record(conn, relief_production_code)["id"])
    if category_code is not None:
        clauses.append("e.category_id = ?")
        params.append(_category_record(conn, category_code)["id"])
    if status is not None:
        clauses.append("e.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT e.code FROM taxrelief_expenditure e {where}" " ORDER BY e.spent_on, e.code",
        params,
    ).fetchall()
    return [get_expenditure(conn, str(row["code"])) for row in rows]


def void_expenditure(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Void one expenditure line (filed claims keep their snapshot)."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        line = _expenditure_record(conn, code)
        if line["status"] != "active":
            raise StateError(
                f"expenditure {line['code']} is {line['status']}", code="bad_expenditure_transition"
            )
        production = _production_record(conn, str(line["relief_production_code"]))
        _require_unlocked(conn, production)
        conn.execute(
            "UPDATE taxrelief_expenditure SET status = 'void'," " void_reason = ? WHERE id = ?",
            (clean_reason, line["id"]),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.expenditure_void",
            "taxrelief_expenditure",
            int(line["id"]),
            {"code": line["code"], "reason": clean_reason},
        )
    return get_expenditure(conn, code)


# ------------------------------------------------------------------- claims


def _snapshot_claim(
    conn: sqlite3.Connection,
    actor: str,
    *,
    claim_code: str,
    production: dict[str, Any],
    supersedes: dict[str, Any] | None,
    notes: str,
) -> dict[str, Any]:
    """Insert a draft claim snapshotting the live lines; inside mutate."""
    lines, figures = _figures(conn, production)
    if not lines:
        raise StateError(
            f"{production['code']} has no live expenditure to claim",
            code="claim_empty",
        )
    if figures["qualifying_spend_cents"] == 0:
        raise StateError(
            f"{production['code']} has no qualifying spend to claim",
            code="claim_no_qualifying_spend",
        )
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM taxrelief_claims"
        " WHERE relief_production_id = ?",
        (production["id"],),
    ).fetchone()
    version = int(row["v"]) + 1
    cursor = conn.execute(
        "INSERT INTO taxrelief_claims (code, relief_production_id, version,"
        " supersedes_id, total_spend_cents, qualifying_spend_cents,"
        " enhanced_deduction_cents, surrenderable_cents, relief_cents,"
        " created_by, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            claim_code,
            production["id"],
            version,
            int(supersedes["id"]) if supersedes else None,
            figures["total_spend_cents"],
            figures["qualifying_spend_cents"],
            figures["enhanced_deduction_cents"],
            figures["surrenderable_cents"],
            figures["relief_cents"],
            actor,
            clean_text(notes, "notes", max_length=500, allow_empty=True),
        ),
    )
    claim_id = int(cursor.lastrowid or 0)
    for line in lines:
        conn.execute(
            "INSERT INTO taxrelief_claim_lines (claim_id, expenditure_id,"
            " category_code, amount_cents, qualifying_bp, qualifying_cents)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                claim_id,
                line["id"],
                line["category_code"],
                line["amount_cents"],
                line["qualifying_bp"],
                apply_bp(int(line["amount_cents"]), int(line["qualifying_bp"])),
            ),
        )
    audit.record(
        conn,
        actor,
        "taxrelief.claim_create",
        "taxrelief_claim",
        claim_id,
        {
            "code": claim_code,
            "production": production["code"],
            "version": version,
            "relief_cents": figures["relief_cents"],
            "supersedes": supersedes["code"] if supersedes else None,
        },
    )
    return get_claim(conn, claim_code)


def create_claim(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    relief_production_code: str,
    notes: str = "",
) -> dict[str, Any]:
    """Draft the first claim (or a fresh one after a rejection)."""
    actor = require_actor(actor)
    claim_code = clean_code(code, "claim code")
    with mutate(conn):
        production = _production_record(conn, relief_production_code)
        if production["status"] != "active":
            raise StateError(
                f"qualifying production {production['code']} is closed",
                code="relief_production_closed",
            )
        if conn.execute("SELECT id FROM taxrelief_claims WHERE code = ?", (claim_code,)).fetchone():
            raise ConflictError(f"claim {claim_code} already exists", code="claim_exists")
        draft = conn.execute(
            "SELECT code FROM taxrelief_claims"
            " WHERE relief_production_id = ? AND status = 'draft'",
            (production["id"],),
        ).fetchone()
        if draft is not None:
            raise ConflictError(
                f"{production['code']} already has draft claim {draft['code']}",
                code="draft_claim_exists",
            )
        live = conn.execute(
            "SELECT code, status FROM taxrelief_claims"
            " WHERE relief_production_id = ?"
            " AND status IN ('submitted', 'accepted', 'paid')"
            " ORDER BY version DESC LIMIT 1",
            (production["id"],),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"claim {live['code']} is {live['status']}; amend it instead" " of drafting afresh",
                code="live_claim_exists",
            )
        rejected = conn.execute(
            "SELECT * FROM taxrelief_claims"
            " WHERE relief_production_id = ? AND status = 'rejected'"
            " ORDER BY version DESC LIMIT 1",
            (production["id"],),
        ).fetchone()
        return _snapshot_claim(
            conn,
            actor,
            claim_code=claim_code,
            production=production,
            supersedes=dict(rejected) if rejected else None,
            notes=notes,
        )


def amend_claim(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    supersedes_code: str,
    notes: str = "",
) -> dict[str, Any]:
    """Draft an amendment superseding a live or rejected claim."""
    actor = require_actor(actor)
    claim_code = clean_code(code, "claim code")
    with mutate(conn):
        source = _claim_record(conn, supersedes_code)
        if source["status"] not in (*LIVE_CLAIM_STATUSES, "rejected"):
            raise StateError(
                f"claim {source['code']} is {source['status']} and cannot be amended",
                code="bad_claim_transition",
            )
        production = _production_record(conn, str(source["relief_production_code"]))
        if production["status"] != "active":
            raise StateError(
                f"qualifying production {production['code']} is closed",
                code="relief_production_closed",
            )
        if conn.execute("SELECT id FROM taxrelief_claims WHERE code = ?", (claim_code,)).fetchone():
            raise ConflictError(f"claim {claim_code} already exists", code="claim_exists")
        draft = conn.execute(
            "SELECT code FROM taxrelief_claims"
            " WHERE relief_production_id = ? AND status = 'draft'",
            (production["id"],),
        ).fetchone()
        if draft is not None:
            raise ConflictError(
                f"{production['code']} already has draft claim {draft['code']}",
                code="draft_claim_exists",
            )
        return _snapshot_claim(
            conn,
            actor,
            claim_code=claim_code,
            production=production,
            supersedes=source,
            notes=notes,
        )


def refresh_claim(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Re-snapshot a draft claim after expenditure or terms changed."""
    actor = require_actor(actor)
    with mutate(conn):
        claim = _claim_record(conn, code)
        if claim["status"] != "draft":
            raise StateError(
                f"claim {claim['code']} is {claim['status']}; drafts only",
                code="bad_claim_transition",
            )
        production = _production_record(conn, str(claim["relief_production_code"]))
        lines, figures = _figures(conn, production)
        if not lines or figures["qualifying_spend_cents"] == 0:
            raise StateError(
                f"{production['code']} has no qualifying spend to claim",
                code="claim_no_qualifying_spend",
            )
        conn.execute("DELETE FROM taxrelief_claim_lines WHERE claim_id = ?", (claim["id"],))
        for line in lines:
            conn.execute(
                "INSERT INTO taxrelief_claim_lines (claim_id, expenditure_id,"
                " category_code, amount_cents, qualifying_bp, qualifying_cents)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    claim["id"],
                    line["id"],
                    line["category_code"],
                    line["amount_cents"],
                    line["qualifying_bp"],
                    apply_bp(int(line["amount_cents"]), int(line["qualifying_bp"])),
                ),
            )
        conn.execute(
            "UPDATE taxrelief_claims SET total_spend_cents = ?,"
            " qualifying_spend_cents = ?, enhanced_deduction_cents = ?,"
            " surrenderable_cents = ?, relief_cents = ? WHERE id = ?",
            (
                figures["total_spend_cents"],
                figures["qualifying_spend_cents"],
                figures["enhanced_deduction_cents"],
                figures["surrenderable_cents"],
                figures["relief_cents"],
                claim["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.claim_refresh",
            "taxrelief_claim",
            int(claim["id"]),
            {"code": claim["code"], "relief_cents": figures["relief_cents"]},
        )
    return get_claim(conn, code)


def get_claim(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One claim with its snapshotted lines and amendment delta."""
    claim = _claim_record(conn, code)
    rows = conn.execute(
        "SELECT l.*, e.code AS expenditure_code, e.description, e.spent_on"
        " FROM taxrelief_claim_lines l"
        " JOIN taxrelief_expenditure e ON e.id = l.expenditure_id"
        " WHERE l.claim_id = ? ORDER BY e.spent_on, e.code",
        (claim["id"],),
    ).fetchall()
    claim["lines"] = [dict(row) for row in rows]
    claim["relief_delta_cents"] = (
        int(claim["relief_cents"]) - int(claim["superseded_relief_cents"])
        if claim["superseded_relief_cents"] is not None
        else None
    )
    return claim


def list_claims(
    conn: sqlite3.Connection,
    *,
    relief_production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Claims in production/version order, optionally filtered."""
    if status is not None:
        choice(status, CLAIM_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if relief_production_code is not None:
        clauses.append("c.relief_production_id = ?")
        params.append(_production_record(conn, relief_production_code)["id"])
    if status is not None:
        clauses.append("c.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.code FROM taxrelief_claims c {where}"
        " ORDER BY c.relief_production_id, c.version",
        params,
    ).fetchall()
    return [get_claim(conn, str(row["code"])) for row in rows]


def submit_claim(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Submit a draft claim; the submitter is never its creator.

    Submitting an amendment supersedes the claim it replaces.
    """
    actor = require_actor(actor)
    submitted = parse_date(on, "on")
    with mutate(conn):
        claim = _claim_record(conn, code)
        if claim["status"] != "draft":
            raise StateError(
                f"claim {claim['code']} is {claim['status']}", code="bad_claim_transition"
            )
        if actor.casefold() == str(claim["created_by"]).casefold():
            raise ConflictError(
                f"{claim['created_by']} drafted claim {claim['code']}" " and cannot submit it",
                code="submitter_is_creator",
            )
        production = _production_record(conn, str(claim["relief_production_code"]))
        if submitted < parse_date(str(production["period_from_on"]), "period_from_on"):
            raise ValidationError(
                "a claim submits inside or after its period", code="bad_submit_date"
            )
        conn.execute(
            "UPDATE taxrelief_claims SET status = 'submitted',"
            " submitted_by = ?, submitted_on = ? WHERE id = ?",
            (actor, submitted.isoformat(), claim["id"]),
        )
        if claim["supersedes_id"] is not None and claim["superseded_status"] in (
            *LIVE_CLAIM_STATUSES,
            "rejected",
        ):
            conn.execute(
                "UPDATE taxrelief_claims SET status = 'superseded' WHERE id = ?",
                (claim["supersedes_id"],),
            )
        audit.record(
            conn,
            actor,
            "taxrelief.claim_submit",
            "taxrelief_claim",
            int(claim["id"]),
            {
                "code": claim["code"],
                "relief_cents": int(claim["relief_cents"]),
                "supersedes": claim["supersedes_code"],
            },
        )
    return get_claim(conn, code)


def withdraw_claim(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Withdraw a draft claim that will not be filed."""
    actor = require_actor(actor)
    with mutate(conn):
        claim = _claim_record(conn, code)
        if claim["status"] != "draft":
            raise StateError(
                f"claim {claim['code']} is {claim['status']}; drafts only",
                code="bad_claim_transition",
            )
        conn.execute(
            "UPDATE taxrelief_claims SET status = 'withdrawn' WHERE id = ?",
            (claim["id"],),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.claim_withdraw",
            "taxrelief_claim",
            int(claim["id"]),
            {"code": claim["code"]},
        )
    return get_claim(conn, code)


def decide_claim(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    outcome: str,
    *,
    on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Accept or reject a submitted claim; never by its submitter."""
    actor = require_actor(actor)
    choice(outcome, DECISIONS, "outcome")
    decided = parse_date(on, "on")
    clean_reason = clean_text(reason, "reason", max_length=1000, allow_empty=True)
    if outcome == "rejected" and not clean_reason:
        raise ValidationError("rejecting a claim needs a reason", code="reason_required")
    with mutate(conn):
        claim = _claim_record(conn, code)
        if claim["status"] != "submitted":
            raise StateError(
                f"claim {claim['code']} is {claim['status']}; no claim is awaiting" " a decision",
                code="bad_claim_transition",
            )
        if actor.casefold() == str(claim["submitted_by"]).casefold():
            raise ConflictError(
                f"{claim['submitted_by']} submitted claim {claim['code']}" " and cannot decide it",
                code="decider_is_submitter",
            )
        if decided < parse_date(str(claim["submitted_on"]), "submitted_on"):
            raise ValidationError(
                "a claim cannot be decided before it was submitted", code="bad_decision_date"
            )
        conn.execute(
            "UPDATE taxrelief_claims SET status = ?, decided_by = ?,"
            " decided_on = ?, decision_reason = ? WHERE id = ?",
            (outcome, actor, decided.isoformat(), clean_reason, claim["id"]),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.claim_decide",
            "taxrelief_claim",
            int(claim["id"]),
            {"code": claim["code"], "outcome": outcome},
        )
    return get_claim(conn, code)


def pay_claim(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    amount_cents: int,
    reference: str,
) -> dict[str, Any]:
    """Pay an accepted claim for exactly its relief amount."""
    actor = require_actor(actor)
    paid = parse_date(on, "on")
    bounded_cents(amount_cents, "amount_cents", minimum=0, maximum=10_000_000_000)
    clean_reference = clean_text(reference, "reference", max_length=128)
    with mutate(conn):
        claim = _claim_record(conn, code)
        if claim["status"] != "accepted":
            raise StateError(
                f"claim {claim['code']} is {claim['status']}; only an accepted" " claim is paid",
                code="bad_claim_transition",
            )
        if amount_cents != int(claim["relief_cents"]):
            raise ConflictError(
                f"claim {claim['code']} relief is {claim['relief_cents']} cent(s),"
                f" not {amount_cents}",
                code="payment_mismatch",
            )
        if paid < parse_date(str(claim["decided_on"]), "decided_on"):
            raise ValidationError(
                "a claim cannot be paid before it was accepted", code="bad_payment_date"
            )
        conn.execute(
            "UPDATE taxrelief_claims SET status = 'paid', paid_on = ?,"
            " paid_cents = ?, payment_reference = ? WHERE id = ?",
            (paid.isoformat(), amount_cents, clean_reference, claim["id"]),
        )
        audit.record(
            conn,
            actor,
            "taxrelief.claim_pay",
            "taxrelief_claim",
            int(claim["id"]),
            {"code": claim["code"], "amount_cents": amount_cents, "reference": clean_reference},
        )
    return get_claim(conn, code)


# ------------------------------------------------------------------ reports


def category_report(
    conn: sqlite3.Connection, *, relief_production_code: str | None = None
) -> dict[str, Any]:
    """Live spend and qualifying spend by category."""
    lines = list_expenditure(conn, relief_production_code=relief_production_code, status="active")
    by_category: dict[str, dict[str, Any]] = {}
    for line in lines:
        bucket = by_category.setdefault(
            str(line["category_code"]),
            {
                "category_code": line["category_code"],
                "category_name": line["category_name"],
                "qualifying_bp": int(line["qualifying_bp"]),
                "lines": 0,
                "spend_cents": 0,
                "qualifying_cents": 0,
            },
        )
        bucket["lines"] += 1
        bucket["spend_cents"] += int(line["amount_cents"])
        bucket["qualifying_cents"] += int(line["qualifying_cents"])
    categories = sorted(
        by_category.values(),
        key=lambda bucket: (-int(bucket["spend_cents"]), str(bucket["category_code"])),
    )
    return {
        "relief_production_code": (
            relief_production_code.upper() if relief_production_code else None
        ),
        "categories": categories,
        "category_count": len(categories),
        "spend_cents": sum(int(item["spend_cents"]) for item in categories),
        "qualifying_cents": sum(int(item["qualifying_cents"]) for item in categories),
    }


def period_report(conn: sqlite3.Connection, *, from_on: str, to_on: str) -> dict[str, Any]:
    """Claims submitted in a period, by status, with relief totals."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_report_dates")
    claims = [
        claim
        for claim in list_claims(conn)
        if claim["submitted_on"]
        and start.isoformat() <= str(claim["submitted_on"]) <= end.isoformat()
    ]
    by_status: dict[str, dict[str, int]] = {}
    for claim in claims:
        bucket = by_status.setdefault(str(claim["status"]), {"claims": 0, "relief_cents": 0})
        bucket["claims"] += 1
        bucket["relief_cents"] += int(claim["relief_cents"])
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "claims": claims,
        "claim_count": len(claims),
        "by_status": by_status,
        "relief_claimed_cents": sum(int(item["relief_cents"]) for item in claims),
        "relief_paid_cents": sum(
            int(item["paid_cents"]) for item in claims if item["status"] == "paid"
        ),
        "qualifying_spend_cents": sum(int(item["qualifying_spend_cents"]) for item in claims),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen tax-relief position: productions, claims, money."""
    on = parse_date(as_of, "as_of")
    productions_list = list_relief_productions(conn, status="active")
    claims = list_claims(conn)
    drafts = [item for item in claims if item["status"] == "draft"]
    submitted = [item for item in claims if item["status"] == "submitted"]
    accepted = [item for item in claims if item["status"] == "accepted"]
    stale_submitted = [
        item
        for item in submitted
        if parse_date(str(item["submitted_on"]), "submitted_on") < on - timedelta(days=90)
    ]
    attention = len(drafts) + len(accepted) + len(stale_submitted)
    return {
        "as_of": on.isoformat(),
        "active_productions": len(productions_list),
        "qualifying_spend_cents": sum(
            int(item["qualifying_spend_cents"]) for item in productions_list
        ),
        "potential_relief_cents": sum(int(item["relief_cents"]) for item in productions_list),
        "draft_claims": len(drafts),
        "submitted_claims": len(submitted),
        "stale_submitted_claims": len(stale_submitted),
        "accepted_unpaid_claims": len(accepted),
        "accepted_unpaid_cents": sum(int(item["relief_cents"]) for item in accepted),
        "relief_paid_cents": sum(
            int(item["paid_cents"]) for item in claims if item["status"] == "paid"
        ),
        "rejected_claims": sum(1 for item in claims if item["status"] == "rejected"),
        "attention_count": attention,
    }
