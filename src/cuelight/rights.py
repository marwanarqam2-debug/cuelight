"""Rights licences and royalty accounting.

A production rarely owns what it stages: the play, the music, the
choreography and the translation are licensed from authors, estates,
publishers and agencies, and every performed night earns them a
royalty. This module keeps that money honest:

* A **licensor** is who gets paid; a **licence** ties one licensor to
  one production for one kind of right (play, musical book, music,
  lyrics, choreography, design, translation) over a date range, with a
  royalty rate in basis points of net box-office gross, an optional
  per-performance minimum guarantee, an optional advance to recoup,
  and an optional cap on the number of performances.
* Two *exclusive* active licences for the same production and kind may
  not overlap in time -- the house cannot promise the same right to
  two estates at once.
* A **royalty statement** covers a period and is computed from the
  performances actually performed inside it (and inside the licence
  term): per performance, royalty is ``max(rate x net gross, minimum)``
  where net gross is ticket price less discounts less refunds, comps
  contributing zero. Statement periods for one licence may not overlap,
  so a performance can never be royalty-counted twice.
* The **advance** recoups against royalties statement by statement:
  each statement first absorbs royalties up to the unrecouped advance,
  and only the remainder is payable. Voiding a statement releases its
  recoupment back into the pool.
* Statements move ``draft -> issued -> paid`` (or ``void`` from draft
  or issued-before-payment). Payments may be partial; overpayment is
  refused; the statement flips to paid exactly when covered.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, productions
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

LICENSOR_KINDS = (
    "author",
    "estate",
    "publisher",
    "agency",
    "composer",
    "choreographer",
    "designer",
)
LICENCE_KINDS = (
    "play",
    "musical_book",
    "music",
    "lyrics",
    "choreography",
    "design",
    "translation",
)
LICENCE_STATUSES = ("draft", "active", "expired", "terminated")
STATEMENT_STATUSES = ("draft", "issued", "paid", "void")
PAYMENT_METHODS = ("transfer", "cheque", "cash", "card")
LICENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("expired", "terminated"),
    "expired": (),
    "terminated": (),
}


def _overlaps(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return a_start <= b_end and b_start <= a_end


# --------------------------------------------------------------- licensors


def get_licensor(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a licensor by code, with licence counts."""
    row = conn.execute(
        "SELECT l.*, (SELECT COUNT(*) FROM licences li WHERE li.licensor_id = l.id"
        " AND li.status = 'active') AS active_licences"
        " FROM licensors l WHERE l.code = ?",
        (clean_code(code, "licensor code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"licensor {code} not found", code="licensor_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def add_licensor(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "estate",
    email: str = "",
    agent_name: str = "",
) -> dict[str, Any]:
    """Register a rights holder."""
    _choice(kind, LICENSOR_KINDS, "kind")
    licensor_code = clean_code(code, "licensor code")
    clean_name = clean_text(name, "name", max_length=120)
    clean_mail = clean_email(email) if email.strip() else ""
    with mutate(conn):
        if conn.execute("SELECT id FROM licensors WHERE code = ?", (licensor_code,)).fetchone():
            raise ConflictError(f"licensor {licensor_code} already exists", code="licensor_exists")
        cursor = conn.execute(
            "INSERT INTO licensors (code, name, kind, email, agent_name)" " VALUES (?, ?, ?, ?, ?)",
            (
                licensor_code,
                clean_name,
                kind,
                clean_mail,
                clean_text(agent_name, "agent_name", max_length=120, allow_empty=True),
            ),
        )
        licensor_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensor.add",
            "licensor",
            licensor_id,
            {"code": licensor_code, "kind": kind},
        )
    return get_licensor(conn, licensor_code)


def list_licensors(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List licensors with active licence counts."""
    rows = conn.execute(
        "SELECT l.*, (SELECT COUNT(*) FROM licences li WHERE li.licensor_id = l.id"
        " AND li.status = 'active') AS active_licences"
        " FROM licensors l ORDER BY l.code"
    ).fetchall()
    return rows_list(rows)


# ---------------------------------------------------------------- licences


def _licence_view(conn: sqlite3.Connection, licence_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT li.*, p.code AS production_code, l.code AS licensor_code,"
        " l.name AS licensor_name"
        " FROM licences li JOIN productions p ON p.id = li.production_id"
        " JOIN licensors l ON l.id = li.licensor_id WHERE li.id = ?",
        (licence_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"licence {licence_id} not found", code="licence_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    performed = conn.execute(
        "SELECT COUNT(*) AS n FROM performances"
        " WHERE production_id = ? AND status = 'performed'"
        " AND date(starts_at) BETWEEN ? AND ?",
        (result["production_id"], result["starts_on"], result["ends_on"]),
    ).fetchone()["n"]
    result["performances_used"] = int(performed)
    cap = result["max_performances"]
    result["performances_remaining"] = (
        max(0, int(cap) - int(performed)) if cap is not None else None
    )
    result["cap_exceeded"] = cap is not None and int(performed) > int(cap)
    sums = conn.execute(
        "SELECT COALESCE(SUM(royalty_cents), 0) AS royalties,"
        " COALESCE(SUM(advance_recouped_cents), 0) AS recouped,"
        " COALESCE(SUM(CASE WHEN status IN ('issued', 'paid')"
        "   THEN amount_due_cents ELSE 0 END), 0) AS due"
        " FROM royalty_statements WHERE licence_id = ? AND status != 'void'",
        (licence_id,),
    ).fetchone()
    paid = conn.execute(
        "SELECT COALESCE(SUM(p.amount_cents), 0) AS paid FROM royalty_payments p"
        " JOIN royalty_statements s ON s.id = p.statement_id"
        " WHERE s.licence_id = ? AND s.status != 'void'",
        (licence_id,),
    ).fetchone()["paid"]
    result["royalties_cents"] = int(sums["royalties"])
    result["advance_recouped_cents"] = int(sums["recouped"])
    result["advance_remaining_cents"] = max(0, int(result["advance_cents"]) - int(sums["recouped"]))
    result["amount_due_cents"] = int(sums["due"])
    result["paid_cents"] = int(paid)
    result["outstanding_cents"] = int(sums["due"]) - int(paid)
    return result


def get_licence(conn: sqlite3.Connection, licence_id: int) -> dict[str, Any]:
    """Fetch one licence with usage, recoupment and outstanding money."""
    return _licence_view(conn, licence_id)


def _check_exclusive_overlap(
    conn: sqlite3.Connection,
    *,
    production_id: int,
    kind: str,
    starts_on: str,
    ends_on: str,
    exclude_id: int | None,
) -> None:
    rows = conn.execute(
        "SELECT id, starts_on, ends_on FROM licences"
        " WHERE production_id = ? AND kind = ? AND status = 'active'"
        " AND exclusive = 1 AND id != ?",
        (production_id, kind, exclude_id or -1),
    ).fetchall()
    for row in rows:
        if _overlaps(starts_on, ends_on, str(row["starts_on"]), str(row["ends_on"])):
            raise ConflictError(
                f"exclusive {kind} licence {row['id']} already covers"
                f" {row['starts_on']}..{row['ends_on']}",
                code="licence_overlap",
            )


def add_licence(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    licensor_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    territory: str = "",
    royalty_bp: int = 0,
    minimum_per_performance_cents: int = 0,
    advance_cents: int = 0,
    max_performances: int | None = None,
    exclusive: bool = True,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a licence; activation is a separate, checked step."""
    _choice(kind, LICENCE_KINDS, "kind")
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("ends_on must not precede starts_on", code="bad_date_range")
    bounded_int(royalty_bp, "royalty_bp", minimum=0, maximum=10_000)
    bounded_int(minimum_per_performance_cents, "minimum", minimum=0, maximum=100_000_000)
    bounded_int(advance_cents, "advance", minimum=0, maximum=1_000_000_000)
    if max_performances is not None:
        bounded_int(max_performances, "max_performances", minimum=1, maximum=100_000)
    if royalty_bp == 0 and minimum_per_performance_cents == 0:
        raise ValidationError(
            "a licence needs a royalty rate or a per-performance minimum",
            code="licence_no_terms",
        )
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        licensor = get_licensor(conn, licensor_code)
        if licensor["status"] != "active":
            raise StateError(f"licensor {licensor['code']} is inactive", code="licensor_inactive")
        cursor = conn.execute(
            "INSERT INTO licences (production_id, licensor_id, kind, territory,"
            " starts_on, ends_on, royalty_bp, minimum_per_performance_cents,"
            " advance_cents, max_performances, exclusive, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                licensor["id"],
                kind,
                clean_text(territory, "territory", max_length=80, allow_empty=True),
                start.isoformat(),
                end.isoformat(),
                royalty_bp,
                minimum_per_performance_cents,
                advance_cents,
                max_performances,
                1 if exclusive else 0,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        licence_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licence.add",
            "licence",
            licence_id,
            {
                "production": production["code"],
                "licensor": licensor["code"],
                "kind": kind,
                "royalty_bp": royalty_bp,
            },
        )
    return _licence_view(conn, licence_id)


def set_licence_status(
    conn: sqlite3.Connection, actor: str, licence_id: int, status: str
) -> dict[str, Any]:
    """Activate, expire or terminate a licence.

    Activation re-checks the exclusive-overlap rule against licences
    activated since this one was drafted. Terminating a licence with
    issued-but-unpaid statements is refused: the money is still owed.
    """
    _choice(status, LICENCE_STATUSES, "status")
    with mutate(conn):
        licence = _licence_view(conn, licence_id)
        current = str(licence["status"])
        if status not in LICENCE_TRANSITIONS[current]:
            allowed = ", ".join(LICENCE_TRANSITIONS[current]) or "none (terminal)"
            raise StateError(
                f"licence {licence_id} cannot move from {current} to {status}"
                f" (allowed: {allowed})",
                code="licence_transition",
            )
        if status == "active" and int(licence["exclusive"]):
            _check_exclusive_overlap(
                conn,
                production_id=int(licence["production_id"]),
                kind=str(licence["kind"]),
                starts_on=str(licence["starts_on"]),
                ends_on=str(licence["ends_on"]),
                exclude_id=licence_id,
            )
        if status == "terminated" and int(licence["outstanding_cents"]) > 0:
            raise StateError(
                f"licence {licence_id} still owes"
                f" {licence['outstanding_cents']} cents on issued statements",
                code="licence_outstanding",
            )
        conn.execute("UPDATE licences SET status = ? WHERE id = ?", (status, licence_id))
        audit.record(
            conn,
            actor,
            "licence.status",
            "licence",
            licence_id,
            {"from": current, "to": status},
        )
    return _licence_view(conn, licence_id)


def list_licences(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    licensor_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List licences, optionally filtered, each with money roll-ups."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        production = productions.get_production(conn, production_code)
        clauses.append("li.production_id = ?")
        params.append(production["id"])
    if licensor_code is not None:
        licensor = get_licensor(conn, licensor_code)
        clauses.append("li.licensor_id = ?")
        params.append(licensor["id"])
    if status is not None:
        _choice(status, LICENCE_STATUSES, "status")
        clauses.append("li.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT li.id FROM licences li {where} ORDER BY li.starts_on, li.id", params
    ).fetchall()
    return [_licence_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------- statements


def _statement_view(conn: sqlite3.Connection, statement_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, li.kind AS licence_kind, li.royalty_bp,"
        " p.code AS production_code, l.code AS licensor_code"
        " FROM royalty_statements s JOIN licences li ON li.id = s.licence_id"
        " JOIN productions p ON p.id = li.production_id"
        " JOIN licensors l ON l.id = li.licensor_id WHERE s.id = ?",
        (statement_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"royalty statement {statement_id} not found", code="statement_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    lines = conn.execute(
        "SELECT sl.*, pf.starts_at FROM royalty_statement_lines sl"
        " JOIN performances pf ON pf.id = sl.performance_id"
        " WHERE sl.statement_id = ? ORDER BY pf.starts_at",
        (statement_id,),
    ).fetchall()
    result["lines"] = rows_list(lines)
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS paid FROM royalty_payments"
        " WHERE statement_id = ?",
        (statement_id,),
    ).fetchone()["paid"]
    result["paid_cents"] = int(paid)
    result["balance_cents"] = int(result["amount_due_cents"]) - int(paid)
    return result


def get_statement(conn: sqlite3.Connection, statement_id: int) -> dict[str, Any]:
    """Fetch one statement with per-performance lines and balance."""
    return _statement_view(conn, statement_id)


def performance_gross_cents(conn: sqlite3.Connection, performance_id: int) -> int:
    """Net box-office gross of one performance, in cents.

    Ticket price less discount less refunds; held, expired, void and
    exchanged-away tickets contribute nothing, comps contribute zero
    because their price is zero.
    """
    row = conn.execute(
        "SELECT COALESCE(SUM(price_cents - discount_cents - refunded_cents), 0)"
        " AS gross FROM tickets WHERE performance_id = ?"
        " AND status IN ('sold', 'refunded')",
        (performance_id,),
    ).fetchone()
    return int(row["gross"])


def generate_statement(
    conn: sqlite3.Connection,
    actor: str,
    licence_id: int,
    *,
    period_start: str,
    period_end: str,
) -> dict[str, Any]:
    """Compute a draft royalty statement for a period.

    Only performances performed inside both the period and the licence
    term count. The period must not overlap any non-void statement of
    the same licence. Advance recoupment is applied against the
    unrecouped balance at generation time.
    """
    start = parse_date(period_start, "period_start")
    end = parse_date(period_end, "period_end")
    if end < start:
        raise ValidationError("period_end must not precede period_start", code="bad_date_range")
    with mutate(conn):
        licence = _licence_view(conn, licence_id)
        if licence["status"] not in ("active", "expired"):
            raise StateError(
                f"licence {licence_id} is {licence['status']};"
                " statements need an active or expired licence",
                code="licence_not_active",
            )
        clash = conn.execute(
            "SELECT id, period_start, period_end FROM royalty_statements"
            " WHERE licence_id = ? AND status != 'void'",
            (licence_id,),
        ).fetchall()
        for row in clash:
            if _overlaps(
                start.isoformat(),
                end.isoformat(),
                str(row["period_start"]),
                str(row["period_end"]),
            ):
                raise ConflictError(
                    f"statement {row['id']} already covers"
                    f" {row['period_start']}..{row['period_end']}",
                    code="statement_overlap",
                )
        window_start = max(start.isoformat(), str(licence["starts_on"]))
        window_end = min(end.isoformat(), str(licence["ends_on"]))
        performances = conn.execute(
            "SELECT id, starts_at FROM performances"
            " WHERE production_id = ? AND status = 'performed'"
            " AND date(starts_at) BETWEEN ? AND ? ORDER BY starts_at",
            (licence["production_id"], window_start, window_end),
        ).fetchall()
        lines: list[tuple[int, int, int, int]] = []
        gross_total = 0
        royalty_total = 0
        minimum_count = 0
        for performance in performances:
            gross = performance_gross_cents(conn, int(performance["id"]))
            by_rate = apply_bp(max(gross, 0), int(licence["royalty_bp"]))
            minimum = int(licence["minimum_per_performance_cents"])
            royalty = max(by_rate, minimum)
            applied = 1 if minimum > by_rate else 0
            minimum_count += applied
            gross_total += gross
            royalty_total += royalty
            lines.append((int(performance["id"]), gross, royalty, applied))
        recouped = min(int(licence["advance_remaining_cents"]), royalty_total)
        due = royalty_total - recouped
        cursor = conn.execute(
            "INSERT INTO royalty_statements (licence_id, period_start, period_end,"
            " performances_count, gross_cents, royalty_cents,"
            " minimum_applied_count, advance_recouped_cents, amount_due_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                licence_id,
                start.isoformat(),
                end.isoformat(),
                len(lines),
                gross_total,
                royalty_total,
                minimum_count,
                recouped,
                due,
            ),
        )
        statement_id = int(cursor.lastrowid or 0)
        for performance_id, gross, royalty, applied in lines:
            conn.execute(
                "INSERT INTO royalty_statement_lines (statement_id, performance_id,"
                " gross_cents, royalty_cents, minimum_applied) VALUES (?, ?, ?, ?, ?)",
                (statement_id, performance_id, gross, royalty, applied),
            )
        audit.record(
            conn,
            actor,
            "royalty.statement",
            "royalty_statement",
            statement_id,
            {
                "licence": licence_id,
                "period": f"{start.isoformat()}..{end.isoformat()}",
                "performances": len(lines),
                "royalty_cents": royalty_total,
                "due_cents": due,
            },
        )
    return _statement_view(conn, statement_id)


def issue_statement(
    conn: sqlite3.Connection,
    actor: str,
    statement_id: int,
    *,
    issued_on: str,
    due_days: int = 30,
) -> dict[str, Any]:
    """Issue a draft statement, fixing its due date."""
    issued = parse_date(issued_on, "issued_on")
    bounded_int(due_days, "due_days", minimum=0, maximum=365)
    with mutate(conn):
        statement = _statement_view(conn, statement_id)
        if statement["status"] != "draft":
            raise StateError(
                f"statement {statement_id} is {statement['status']}, not draft",
                code="statement_state",
            )
        due = issued + timedelta(days=due_days)
        conn.execute(
            "UPDATE royalty_statements SET status = 'issued', issued_on = ?,"
            " due_on = ? WHERE id = ?",
            (issued.isoformat(), due.isoformat(), statement_id),
        )
        audit.record(
            conn,
            actor,
            "royalty.issue",
            "royalty_statement",
            statement_id,
            {"issued_on": issued.isoformat(), "due_on": due.isoformat()},
        )
    return _statement_view(conn, statement_id)


def void_statement(conn: sqlite3.Connection, actor: str, statement_id: int) -> dict[str, Any]:
    """Void a draft or issued-but-unpaid statement.

    Voiding releases the statement's advance recoupment and frees its
    period for a corrected statement. A statement with payments, or a
    paid one, cannot be voided.
    """
    with mutate(conn):
        statement = _statement_view(conn, statement_id)
        if statement["status"] in ("paid", "void"):
            raise StateError(
                f"statement {statement_id} is {statement['status']} and cannot be voided",
                code="statement_state",
            )
        if int(statement["paid_cents"]) > 0:
            raise StateError(
                f"statement {statement_id} has payments and cannot be voided",
                code="statement_has_payments",
            )
        conn.execute("UPDATE royalty_statements SET status = 'void' WHERE id = ?", (statement_id,))
        audit.record(
            conn,
            actor,
            "royalty.void",
            "royalty_statement",
            statement_id,
            {"released_recoupment_cents": statement["advance_recouped_cents"]},
        )
    return _statement_view(conn, statement_id)


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    statement_id: int,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "transfer",
    reference: str = "",
) -> dict[str, Any]:
    """Record a (possibly partial) payment against an issued statement."""
    _choice(method, PAYMENT_METHODS, "method")
    bounded_int(amount_cents, "amount", minimum=1, maximum=1_000_000_000)
    paid_date: date = parse_date(paid_on, "paid_on")
    with mutate(conn):
        statement = _statement_view(conn, statement_id)
        if statement["status"] != "issued":
            raise StateError(
                f"statement {statement_id} is {statement['status']};"
                " only issued statements take payments",
                code="statement_state",
            )
        if amount_cents > int(statement["balance_cents"]):
            raise ConflictError(
                f"payment exceeds the outstanding balance of"
                f" {statement['balance_cents']} cents",
                code="royalty_overpayment",
            )
        cursor = conn.execute(
            "INSERT INTO royalty_payments (statement_id, amount_cents, paid_on,"
            " method, reference) VALUES (?, ?, ?, ?, ?)",
            (
                statement_id,
                amount_cents,
                paid_date.isoformat(),
                method,
                clean_text(reference, "reference", max_length=80, allow_empty=True),
            ),
        )
        payment_id = int(cursor.lastrowid or 0)
        settled = amount_cents == int(statement["balance_cents"])
        if settled:
            conn.execute(
                "UPDATE royalty_statements SET status = 'paid' WHERE id = ?",
                (statement_id,),
            )
        audit.record(
            conn,
            actor,
            "royalty.payment",
            "royalty_statement",
            statement_id,
            {"payment": payment_id, "amount_cents": amount_cents, "settled": settled},
        )
    return _statement_view(conn, statement_id)


def list_statements(
    conn: sqlite3.Connection,
    *,
    licence_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List statements, optionally filtered, newest period first."""
    clauses: list[str] = []
    params: list[Any] = []
    if licence_id is not None:
        _licence_view(conn, licence_id)
        clauses.append("licence_id = ?")
        params.append(licence_id)
    if status is not None:
        _choice(status, STATEMENT_STATUSES, "status")
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM royalty_statements {where} ORDER BY period_start DESC, id DESC",
        params,
    ).fetchall()
    return [_statement_view(conn, int(row["id"])) for row in rows]


def production_royalty_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """All licences of a production with totals and cap warnings."""
    production = productions.get_production(conn, production_code)
    licences = list_licences(conn, production_code=production_code)
    totals = {
        "licences": len(licences),
        "royalties_cents": sum(int(item["royalties_cents"]) for item in licences),
        "paid_cents": sum(int(item["paid_cents"]) for item in licences),
        "outstanding_cents": sum(int(item["outstanding_cents"]) for item in licences),
        "advance_remaining_cents": sum(int(item["advance_remaining_cents"]) for item in licences),
    }
    warnings = [
        f"licence {item['id']} ({item['kind']}) performed"
        f" {item['performances_used']} times, over its cap of"
        f" {item['max_performances']}"
        for item in licences
        if item["cap_exceeded"]
    ]
    return {
        "production_code": production["code"],
        "licences": licences,
        "totals": totals,
        "warnings": warnings,
    }
