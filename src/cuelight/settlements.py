"""Visiting-company box-office settlements.

A **settlement agreement** ties a visiting company to one production
run: a **guarantee** (the least the company takes home), the company's
**split** of net receipts in basis points, and the percentage
deductions taken off the top of gross box office -- VAT, card fees
and any levy. A **statement** covers one settlement period inside
the run with the gross box-office figure and performance count for
that period; periods for one agreement never overlap.

The model is split-after-deductions, exact integer cents, every
percentage step rounded half up on the gross:

* vat / card fees / levy = gross x each rate;
* net receipts = gross - vat - card fees - levy;
* split share = net x company split;
* company share = max(guarantee, split share) -- the guarantee is a
  floor, so a poor week still pays the company the guarantee and the
  venue absorbs the shortfall;
* **contra lines** (staffing, equipment, marketing and other charges
  the venue recharges to the company) come off the company share:
  payable = company share - active contra total. A statement whose
  contra exceeds the company share cannot be issued.

Statements run draft -> issued (by a second person, never the
drafter, on or after the period end) -> agreed or disputed (decided
by someone other than the issuer; a dispute needs its reason) ->
paid for exactly the payable amount under a payment reference. A
disputed statement may be reopened to draft for correction, which
unlocks its contra lines; contra lines and the gross figure are
locked in every other non-draft state. Drafts may be withdrawn.
Agreement terms may change while no statement has left draft, and
draft figures are recomputed under the new terms.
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
    clean_email,
    clean_text,
    parse_date,
    require_actor,
)

AGREEMENT_STATUSES = ("active", "closed")
STATEMENT_STATUSES = ("draft", "issued", "agreed", "disputed", "paid", "withdrawn")
CONTRA_KINDS = ("staffing", "equipment", "marketing", "other")
CONTRA_STATUSES = ("active", "void")
DECISIONS = ("agreed", "disputed")
LIVE_STATEMENT_STATUSES = ("draft", "issued", "agreed", "disputed")
MAX_GROSS_CENTS = 100_000_000_000


def compute_settlement(
    gross_cents: int,
    *,
    guarantee_cents: int,
    company_bp: int,
    vat_bp: int,
    card_fee_bp: int,
    levy_bp: int,
    contra_cents: int,
) -> dict[str, int]:
    """The exact settlement arithmetic for one statement period."""
    vat = apply_bp(gross_cents, vat_bp)
    card = apply_bp(gross_cents, card_fee_bp)
    levy = apply_bp(gross_cents, levy_bp)
    net = gross_cents - vat - card - levy
    split_share = apply_bp(net, company_bp)
    company_share = max(guarantee_cents, split_share)
    return {
        "vat_cents": vat,
        "card_fee_cents": card,
        "levy_cents": levy,
        "net_cents": net,
        "split_share_cents": split_share,
        "guarantee_cents": guarantee_cents,
        "company_share_cents": company_share,
        "contra_cents": contra_cents,
        "payable_cents": company_share - contra_cents,
        "guarantee_applied": int(guarantee_cents > split_share),
        "venue_share_cents": net - split_share,
    }


# ----------------------------------------------------------------- fetchers


def _agreement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS production_code, p.title AS production_title,"
        " p.status AS production_status"
        " FROM settlement_agreements a"
        " JOIN productions p ON p.id = a.production_id WHERE a.code = ?",
        (clean_code(code, "agreement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"agreement {code} not found", code="agreement_not_found")
    return dict(row)


def _statement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, a.code AS agreement_code, a.company_name,"
        " a.status AS agreement_status, p.code AS production_code,"
        " (SELECT COUNT(*) FROM settlement_contra_lines c"
        "   WHERE c.statement_id = s.id AND c.status = 'active')"
        "   AS contra_lines"
        " FROM settlement_statements s"
        " JOIN settlement_agreements a ON a.id = s.agreement_id"
        " JOIN productions p ON p.id = a.production_id WHERE s.code = ?",
        (clean_code(code, "statement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"statement {code} not found", code="statement_not_found")
    return dict(row)


def _contra_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, s.code AS statement_code, s.status AS statement_status"
        " FROM settlement_contra_lines c"
        " JOIN settlement_statements s ON s.id = c.statement_id"
        " WHERE c.code = ?",
        (clean_code(code, "contra code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"contra line {code} not found", code="contra_not_found")
    return dict(row)


def _contra_total(conn: sqlite3.Connection, statement_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS n"
        " FROM settlement_contra_lines"
        " WHERE statement_id = ? AND status = 'active'",
        (statement_id,),
    ).fetchone()
    return int(row["n"])


def _refresh_figures(
    conn: sqlite3.Connection, statement: dict[str, Any], agreement: dict[str, Any]
) -> dict[str, int]:
    """Recompute and store a draft statement's figures; inside mutate."""
    figures = compute_settlement(
        int(statement["gross_cents"]),
        guarantee_cents=int(agreement["guarantee_cents"]),
        company_bp=int(agreement["company_bp"]),
        vat_bp=int(agreement["vat_bp"]),
        card_fee_bp=int(agreement["card_fee_bp"]),
        levy_bp=int(agreement["levy_bp"]),
        contra_cents=_contra_total(conn, int(statement["id"])),
    )
    conn.execute(
        "UPDATE settlement_statements SET vat_cents = ?, card_fee_cents = ?,"
        " levy_cents = ?, net_cents = ?, split_share_cents = ?,"
        " guarantee_cents = ?, company_share_cents = ?, contra_cents = ?,"
        " payable_cents = ?, guarantee_applied = ? WHERE id = ?",
        (
            figures["vat_cents"],
            figures["card_fee_cents"],
            figures["levy_cents"],
            figures["net_cents"],
            figures["split_share_cents"],
            figures["guarantee_cents"],
            figures["company_share_cents"],
            figures["contra_cents"],
            figures["payable_cents"],
            figures["guarantee_applied"],
            statement["id"],
        ),
    )
    return figures


def _check_terms(
    guarantee_cents: int, company_bp: int, vat_bp: int, card_fee_bp: int, levy_bp: int
) -> None:
    bounded_cents(guarantee_cents, "guarantee_cents", minimum=0, maximum=10_000_000_000)
    bounded_int(company_bp, "company_bp", minimum=1, maximum=10_000)
    for field, value in (
        ("vat_bp", vat_bp),
        ("card_fee_bp", card_fee_bp),
        ("levy_bp", levy_bp),
    ):
        bounded_int(value, field, minimum=0, maximum=10_000)
    if vat_bp + card_fee_bp + levy_bp > 10_000:
        raise ValidationError(
            "vat, card-fee and levy rates together must not exceed 100%",
            code="deductions_exceed_gross",
        )


def _require_draft(statement: dict[str, Any], action: str) -> None:
    if statement["status"] != "draft":
        raise StateError(
            f"statement {statement['code']} is {statement['status']};"
            f" {action} is locked once issued",
            code="statement_locked",
        )


# --------------------------------------------------------------- agreements


def add_agreement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    company_name: str,
    run_from_on: str,
    run_to_on: str,
    guarantee_cents: int = 0,
    company_bp: int,
    vat_bp: int = 0,
    card_fee_bp: int = 0,
    levy_bp: int = 0,
    contact_email: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a visiting-company settlement agreement for a run."""
    actor = require_actor(actor)
    agreement_code = clean_code(code, "agreement code")
    _check_terms(guarantee_cents, company_bp, vat_bp, card_fee_bp, levy_bp)
    start = parse_date(run_from_on, "run_from_on")
    end = parse_date(run_to_on, "run_to_on")
    if end < start:
        raise ValidationError("run_to_on must not precede run_from_on", code="bad_run_dates")
    email = clean_email(contact_email, "contact_email") if contact_email.strip() else ""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] == "cancelled":
            raise StateError(
                f"production {production['code']} is cancelled", code="production_cancelled"
            )
        if conn.execute(
            "SELECT id FROM settlement_agreements WHERE code = ?", (agreement_code,)
        ).fetchone():
            raise ConflictError(
                f"agreement {agreement_code} already exists", code="agreement_exists"
            )
        cursor = conn.execute(
            "INSERT INTO settlement_agreements (code, production_id,"
            " company_name, contact_email, run_from_on, run_to_on,"
            " guarantee_cents, company_bp, vat_bp, card_fee_bp, levy_bp,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                agreement_code,
                production["id"],
                clean_text(company_name, "company_name"),
                email,
                start.isoformat(),
                end.isoformat(),
                guarantee_cents,
                company_bp,
                vat_bp,
                card_fee_bp,
                levy_bp,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "settlements.agreement_add",
            "settlement_agreement",
            int(cursor.lastrowid or 0),
            {"code": agreement_code, "production": production["code"]},
        )
    return get_agreement(conn, agreement_code)


def get_agreement(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One agreement with its statement position."""
    agreement = _agreement_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS statements,"
        " COALESCE(SUM(CASE WHEN status <> 'withdrawn'"
        "   THEN gross_cents END), 0) AS gross_cents,"
        " COALESCE(SUM(CASE WHEN status <> 'withdrawn'"
        "   THEN net_cents END), 0) AS net_cents,"
        " COALESCE(SUM(CASE WHEN status IN ('issued', 'agreed', 'disputed')"
        "   THEN payable_cents END), 0) AS outstanding_cents,"
        " COALESCE(SUM(CASE WHEN status = 'paid'"
        "   THEN paid_cents END), 0) AS paid_cents"
        " FROM settlement_statements WHERE agreement_id = ?",
        (agreement["id"],),
    ).fetchone()
    for key in ("statements", "gross_cents", "net_cents", "outstanding_cents", "paid_cents"):
        agreement[key] = int(row[key])
    return agreement


def list_agreements(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Agreements in run order, optionally filtered."""
    if status is not None:
        choice(status, AGREEMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM settlement_agreements {where} ORDER BY run_from_on, code",
        params,
    ).fetchall()
    return [get_agreement(conn, str(row["code"])) for row in rows]


def update_agreement_terms(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    guarantee_cents: int | None = None,
    company_bp: int | None = None,
    vat_bp: int | None = None,
    card_fee_bp: int | None = None,
    levy_bp: int | None = None,
) -> dict[str, Any]:
    """Adjust terms while no statement has left draft; drafts recompute."""
    actor = require_actor(actor)
    with mutate(conn):
        agreement = _agreement_record(conn, code)
        if agreement["status"] != "active":
            raise StateError(f"agreement {agreement['code']} is closed", code="agreement_closed")
        terms = {
            "guarantee_cents": (
                guarantee_cents
                if guarantee_cents is not None
                else int(agreement["guarantee_cents"])
            ),
            "company_bp": company_bp if company_bp is not None else int(agreement["company_bp"]),
            "vat_bp": vat_bp if vat_bp is not None else int(agreement["vat_bp"]),
            "card_fee_bp": (
                card_fee_bp if card_fee_bp is not None else int(agreement["card_fee_bp"])
            ),
            "levy_bp": levy_bp if levy_bp is not None else int(agreement["levy_bp"]),
        }
        _check_terms(
            terms["guarantee_cents"],
            terms["company_bp"],
            terms["vat_bp"],
            terms["card_fee_bp"],
            terms["levy_bp"],
        )
        live = conn.execute(
            "SELECT code, status FROM settlement_statements"
            " WHERE agreement_id = ?"
            " AND status IN ('issued', 'agreed', 'disputed', 'paid')"
            " ORDER BY period_from_on LIMIT 1",
            (agreement["id"],),
        ).fetchone()
        if live is not None:
            raise StateError(
                f"statement {live['code']} is {live['status']};" " agreement terms are locked",
                code="terms_locked",
            )
        conn.execute(
            "UPDATE settlement_agreements SET guarantee_cents = ?,"
            " company_bp = ?, vat_bp = ?, card_fee_bp = ?, levy_bp = ?"
            " WHERE id = ?",
            (
                terms["guarantee_cents"],
                terms["company_bp"],
                terms["vat_bp"],
                terms["card_fee_bp"],
                terms["levy_bp"],
                agreement["id"],
            ),
        )
        updated = _agreement_record(conn, code)
        drafts = conn.execute(
            "SELECT * FROM settlement_statements" " WHERE agreement_id = ? AND status = 'draft'",
            (agreement["id"],),
        ).fetchall()
        for draft in drafts:
            _refresh_figures(conn, dict(draft), updated)
        audit.record(
            conn,
            actor,
            "settlements.agreement_terms",
            "settlement_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], **terms},
        )
    return get_agreement(conn, code)


def close_agreement(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Close an agreement once no statement is in flight."""
    actor = require_actor(actor)
    with mutate(conn):
        agreement = _agreement_record(conn, code)
        if agreement["status"] == "closed":
            raise StateError(f"agreement {agreement['code']} is closed", code="agreement_closed")
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM settlement_statements"
            " WHERE agreement_id = ?"
            " AND status IN ('draft', 'issued', 'agreed', 'disputed')",
            (agreement["id"],),
        ).fetchone()
        if int(row["n"]) > 0:
            raise StateError(
                f"{agreement['code']} has a statement in flight; settle it first",
                code="statement_in_flight",
            )
        conn.execute(
            "UPDATE settlement_agreements SET status = 'closed' WHERE id = ?",
            (agreement["id"],),
        )
        audit.record(
            conn,
            actor,
            "settlements.agreement_close",
            "settlement_agreement",
            int(agreement["id"]),
            {"code": agreement["code"]},
        )
    return get_agreement(conn, code)


# --------------------------------------------------------------- statements


def add_statement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    agreement_code: str,
    period_from_on: str,
    period_to_on: str,
    performances: int,
    gross_cents: int,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a settlement statement for one period of the run."""
    actor = require_actor(actor)
    statement_code = clean_code(code, "statement code")
    bounded_int(performances, "performances", minimum=1, maximum=1000)
    bounded_cents(gross_cents, "gross_cents", minimum=0, maximum=MAX_GROSS_CENTS)
    start = parse_date(period_from_on, "period_from_on")
    end = parse_date(period_to_on, "period_to_on")
    if end < start:
        raise ValidationError(
            "period_to_on must not precede period_from_on", code="bad_period_dates"
        )
    with mutate(conn):
        agreement = _agreement_record(conn, agreement_code)
        if agreement["status"] != "active":
            raise StateError(f"agreement {agreement['code']} is closed", code="agreement_closed")
        if start < parse_date(str(agreement["run_from_on"]), "run_from_on") or end > parse_date(
            str(agreement["run_to_on"]), "run_to_on"
        ):
            raise ValidationError(
                f"period {period_from_on} to {period_to_on} lies outside the run"
                f" {agreement['run_from_on']} to {agreement['run_to_on']}",
                code="period_outside_run",
            )
        figures = compute_settlement(
            gross_cents,
            guarantee_cents=int(agreement["guarantee_cents"]),
            company_bp=int(agreement["company_bp"]),
            vat_bp=int(agreement["vat_bp"]),
            card_fee_bp=int(agreement["card_fee_bp"]),
            levy_bp=int(agreement["levy_bp"]),
            contra_cents=0,
        )
        if conn.execute(
            "SELECT id FROM settlement_statements WHERE code = ?", (statement_code,)
        ).fetchone():
            raise ConflictError(
                f"statement {statement_code} already exists", code="statement_exists"
            )
        clash = conn.execute(
            "SELECT code FROM settlement_statements"
            " WHERE agreement_id = ? AND status <> 'withdrawn'"
            " AND period_from_on <= ? AND period_to_on >= ?"
            " ORDER BY period_from_on LIMIT 1",
            (agreement["id"], end.isoformat(), start.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"period overlaps statement {clash['code']} for {agreement['code']}",
                code="period_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO settlement_statements (code, agreement_id,"
            " period_from_on, period_to_on, performances, gross_cents,"
            " vat_cents, card_fee_cents, levy_cents, net_cents,"
            " split_share_cents, guarantee_cents, company_share_cents,"
            " contra_cents, payable_cents, guarantee_applied, created_by,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?)",
            (
                statement_code,
                agreement["id"],
                start.isoformat(),
                end.isoformat(),
                performances,
                gross_cents,
                figures["vat_cents"],
                figures["card_fee_cents"],
                figures["levy_cents"],
                figures["net_cents"],
                figures["split_share_cents"],
                figures["guarantee_cents"],
                figures["company_share_cents"],
                figures["contra_cents"],
                figures["payable_cents"],
                figures["guarantee_applied"],
                actor,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "settlements.statement_add",
            "settlement_statement",
            int(cursor.lastrowid or 0),
            {
                "code": statement_code,
                "agreement": agreement["code"],
                "gross_cents": gross_cents,
                "payable_cents": figures["payable_cents"],
            },
        )
    return get_statement(conn, statement_code)


def get_statement(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One statement with its contra lines and venue share."""
    statement = _statement_record(conn, code)
    rows = conn.execute(
        "SELECT * FROM settlement_contra_lines WHERE statement_id = ?" " ORDER BY kind, code",
        (statement["id"],),
    ).fetchall()
    statement["contra"] = [dict(row) for row in rows]
    statement["guarantee_applied"] = bool(statement["guarantee_applied"])
    statement["venue_share_cents"] = int(statement["net_cents"]) - int(
        statement["split_share_cents"]
    )
    statement["outstanding_cents"] = (
        int(statement["payable_cents"])
        if statement["status"] in ("issued", "agreed", "disputed")
        else 0
    )
    return statement


def list_statements(
    conn: sqlite3.Connection,
    *,
    agreement_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Statements in period order, optionally filtered."""
    if status is not None:
        choice(status, STATEMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if agreement_code is not None:
        clauses.append("agreement_id = ?")
        params.append(_agreement_record(conn, agreement_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM settlement_statements {where}" " ORDER BY period_from_on, code",
        params,
    ).fetchall()
    return [get_statement(conn, str(row["code"])) for row in rows]


def update_statement_gross(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    gross_cents: int,
    performances: int | None = None,
) -> dict[str, Any]:
    """Correct a draft statement's gross figure; figures recompute."""
    actor = require_actor(actor)
    bounded_cents(gross_cents, "gross_cents", minimum=0, maximum=MAX_GROSS_CENTS)
    if performances is not None:
        bounded_int(performances, "performances", minimum=1, maximum=1000)
    with mutate(conn):
        statement = _statement_record(conn, code)
        _require_draft(statement, "the gross figure")
        agreement = _agreement_record(conn, str(statement["agreement_code"]))
        figures = compute_settlement(
            gross_cents,
            guarantee_cents=int(agreement["guarantee_cents"]),
            company_bp=int(agreement["company_bp"]),
            vat_bp=int(agreement["vat_bp"]),
            card_fee_bp=int(agreement["card_fee_bp"]),
            levy_bp=int(agreement["levy_bp"]),
            contra_cents=_contra_total(conn, int(statement["id"])),
        )
        conn.execute(
            "UPDATE settlement_statements SET gross_cents = ?,"
            " performances = ?, vat_cents = ?, card_fee_cents = ?,"
            " levy_cents = ?, net_cents = ?, split_share_cents = ?,"
            " guarantee_cents = ?, company_share_cents = ?,"
            " contra_cents = ?, payable_cents = ?, guarantee_applied = ?"
            " WHERE id = ?",
            (
                gross_cents,
                performances if performances is not None else int(statement["performances"]),
                figures["vat_cents"],
                figures["card_fee_cents"],
                figures["levy_cents"],
                figures["net_cents"],
                figures["split_share_cents"],
                figures["guarantee_cents"],
                figures["company_share_cents"],
                figures["contra_cents"],
                figures["payable_cents"],
                figures["guarantee_applied"],
                statement["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "settlements.statement_gross",
            "settlement_statement",
            int(statement["id"]),
            {
                "code": statement["code"],
                "gross_cents": gross_cents,
                "payable_cents": figures["payable_cents"],
            },
        )
    return get_statement(conn, code)


# ------------------------------------------------------------------- contra


def add_contra(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    statement_code: str,
    kind: str,
    description: str,
    amount_cents: int,
) -> dict[str, Any]:
    """Add a contra charge to a draft statement."""
    actor = require_actor(actor)
    contra_code = clean_code(code, "contra code")
    choice(kind, CONTRA_KINDS, "kind")
    bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=10_000_000_000)
    with mutate(conn):
        statement = _statement_record(conn, statement_code)
        _require_draft(statement, "contra lines")
        agreement = _agreement_record(conn, str(statement["agreement_code"]))
        if conn.execute(
            "SELECT id FROM settlement_contra_lines WHERE code = ?", (contra_code,)
        ).fetchone():
            raise ConflictError(f"contra line {contra_code} already exists", code="contra_exists")
        cursor = conn.execute(
            "INSERT INTO settlement_contra_lines (code, statement_id, kind,"
            " description, amount_cents) VALUES (?, ?, ?, ?, ?)",
            (
                contra_code,
                statement["id"],
                kind,
                clean_text(description, "description", max_length=500),
                amount_cents,
            ),
        )
        figures = _refresh_figures(conn, statement, agreement)
        audit.record(
            conn,
            actor,
            "settlements.contra_add",
            "settlement_contra_line",
            int(cursor.lastrowid or 0),
            {
                "code": contra_code,
                "statement": statement["code"],
                "kind": kind,
                "amount_cents": amount_cents,
                "payable_cents": figures["payable_cents"],
            },
        )
    return get_contra(conn, contra_code)


def get_contra(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One contra line."""
    return _contra_record(conn, code)


def list_contra(
    conn: sqlite3.Connection,
    *,
    statement_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Contra lines in statement order, optionally filtered."""
    if kind is not None:
        choice(kind, CONTRA_KINDS, "kind")
    if status is not None:
        choice(status, CONTRA_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if statement_code is not None:
        clauses.append("c.statement_id = ?")
        params.append(_statement_record(conn, statement_code)["id"])
    if kind is not None:
        clauses.append("c.kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("c.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.code FROM settlement_contra_lines c {where}"
        " ORDER BY c.statement_id, c.kind, c.code",
        params,
    ).fetchall()
    return [get_contra(conn, str(row["code"])) for row in rows]


def void_contra(conn: sqlite3.Connection, actor: str, code: str, *, reason: str) -> dict[str, Any]:
    """Void a contra line on a draft statement."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        line = _contra_record(conn, code)
        if line["status"] != "active":
            raise StateError(f"contra line {line['code']} is void", code="bad_contra_transition")
        statement = _statement_record(conn, str(line["statement_code"]))
        _require_draft(statement, "contra lines")
        agreement = _agreement_record(conn, str(statement["agreement_code"]))
        conn.execute(
            "UPDATE settlement_contra_lines SET status = 'void'," " void_reason = ? WHERE id = ?",
            (clean_reason, line["id"]),
        )
        figures = _refresh_figures(conn, statement, agreement)
        audit.record(
            conn,
            actor,
            "settlements.contra_void",
            "settlement_contra_line",
            int(line["id"]),
            {
                "code": line["code"],
                "reason": clean_reason,
                "payable_cents": figures["payable_cents"],
            },
        )
    return get_contra(conn, code)


# ------------------------------------------------------------ state machine


def issue_statement(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Issue a draft statement; the issuer is never its drafter."""
    actor = require_actor(actor)
    issued = parse_date(on, "on")
    with mutate(conn):
        statement = _statement_record(conn, code)
        if statement["status"] != "draft":
            raise StateError(
                f"statement {statement['code']} is {statement['status']}",
                code="bad_statement_transition",
            )
        if actor.casefold() == str(statement["created_by"]).casefold():
            raise ConflictError(
                f"{statement['created_by']} drafted statement {statement['code']}"
                " and cannot issue it",
                code="issuer_is_creator",
            )
        if issued < parse_date(str(statement["period_to_on"]), "period_to_on"):
            raise ValidationError(
                "a statement issues on or after its period end", code="bad_issue_date"
            )
        if int(statement["payable_cents"]) < 0:
            raise StateError(
                f"contra charges exceed the company share on {statement['code']}"
                f" by {-int(statement['payable_cents'])} cent(s)",
                code="contra_exceeds_share",
            )
        conn.execute(
            "UPDATE settlement_statements SET status = 'issued',"
            " issued_by = ?, issued_on = ?, decided_by = '',"
            " decided_on = NULL, dispute_reason = '' WHERE id = ?",
            (actor, issued.isoformat(), statement["id"]),
        )
        audit.record(
            conn,
            actor,
            "settlements.statement_issue",
            "settlement_statement",
            int(statement["id"]),
            {"code": statement["code"], "payable_cents": int(statement["payable_cents"])},
        )
    return get_statement(conn, code)


def decide_statement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    outcome: str,
    *,
    on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Record the company agreeing or disputing an issued statement."""
    actor = require_actor(actor)
    choice(outcome, DECISIONS, "outcome")
    decided = parse_date(on, "on")
    clean_reason = clean_text(reason, "reason", max_length=1000, allow_empty=True)
    if outcome == "disputed" and not clean_reason:
        raise ValidationError("disputing a statement needs a reason", code="reason_required")
    with mutate(conn):
        statement = _statement_record(conn, code)
        if statement["status"] != "issued":
            raise StateError(
                f"statement {statement['code']} is {statement['status']};"
                " no statement is awaiting a decision",
                code="bad_statement_transition",
            )
        if actor.casefold() == str(statement["issued_by"]).casefold():
            raise ConflictError(
                f"{statement['issued_by']} issued statement {statement['code']}"
                " and cannot record its decision",
                code="decider_is_issuer",
            )
        if decided < parse_date(str(statement["issued_on"]), "issued_on"):
            raise ValidationError(
                "a statement cannot be decided before it was issued", code="bad_decision_date"
            )
        conn.execute(
            "UPDATE settlement_statements SET status = ?, decided_by = ?,"
            " decided_on = ?, dispute_reason = ? WHERE id = ?",
            (
                outcome,
                actor,
                decided.isoformat(),
                clean_reason if outcome == "disputed" else "",
                statement["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "settlements.statement_decide",
            "settlement_statement",
            int(statement["id"]),
            {"code": statement["code"], "outcome": outcome},
        )
    return get_statement(conn, code)


def reopen_statement(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Return a disputed statement to draft so it can be corrected."""
    actor = require_actor(actor)
    with mutate(conn):
        statement = _statement_record(conn, code)
        if statement["status"] != "disputed":
            raise StateError(
                f"statement {statement['code']} is {statement['status']};"
                " only a disputed statement reopens",
                code="bad_statement_transition",
            )
        conn.execute(
            "UPDATE settlement_statements SET status = 'draft',"
            " issued_by = '', issued_on = NULL, decided_by = '',"
            " decided_on = NULL, dispute_reason = '' WHERE id = ?",
            (statement["id"],),
        )
        audit.record(
            conn,
            actor,
            "settlements.statement_reopen",
            "settlement_statement",
            int(statement["id"]),
            {"code": statement["code"]},
        )
    return get_statement(conn, code)


def withdraw_statement(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Withdraw a draft statement that will not be issued."""
    actor = require_actor(actor)
    with mutate(conn):
        statement = _statement_record(conn, code)
        if statement["status"] != "draft":
            raise StateError(
                f"statement {statement['code']} is {statement['status']}; drafts only",
                code="bad_statement_transition",
            )
        conn.execute(
            "UPDATE settlement_statements SET status = 'withdrawn' WHERE id = ?",
            (statement["id"],),
        )
        audit.record(
            conn,
            actor,
            "settlements.statement_withdraw",
            "settlement_statement",
            int(statement["id"]),
            {"code": statement["code"]},
        )
    return get_statement(conn, code)


def pay_statement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    amount_cents: int,
    reference: str,
) -> dict[str, Any]:
    """Pay an agreed statement for exactly its payable amount."""
    actor = require_actor(actor)
    paid = parse_date(on, "on")
    bounded_cents(amount_cents, "amount_cents", minimum=0, maximum=MAX_GROSS_CENTS)
    clean_reference = clean_text(reference, "reference", max_length=128)
    with mutate(conn):
        statement = _statement_record(conn, code)
        if statement["status"] != "agreed":
            raise StateError(
                f"statement {statement['code']} is {statement['status']};"
                " only an agreed statement is paid",
                code="bad_statement_transition",
            )
        if amount_cents != int(statement["payable_cents"]):
            raise ConflictError(
                f"statement {statement['code']} payable is"
                f" {statement['payable_cents']} cent(s), not {amount_cents}",
                code="payment_mismatch",
            )
        if paid < parse_date(str(statement["decided_on"]), "decided_on"):
            raise ValidationError(
                "a statement cannot be paid before it was agreed", code="bad_payment_date"
            )
        conn.execute(
            "UPDATE settlement_statements SET status = 'paid', paid_on = ?,"
            " paid_cents = ?, payment_reference = ? WHERE id = ?",
            (paid.isoformat(), amount_cents, clean_reference, statement["id"]),
        )
        audit.record(
            conn,
            actor,
            "settlements.statement_pay",
            "settlement_statement",
            int(statement["id"]),
            {"code": statement["code"], "amount_cents": amount_cents, "reference": clean_reference},
        )
    return get_statement(conn, code)


# ------------------------------------------------------------------ reports


def production_report(
    conn: sqlite3.Connection, *, production_code: str | None = None
) -> dict[str, Any]:
    """Settlement money by production and visiting company."""
    agreements = list_agreements(conn, production_code=production_code)
    by_production: dict[str, dict[str, Any]] = {}
    for agreement in agreements:
        bucket = by_production.setdefault(
            str(agreement["production_code"]),
            {
                "production_code": agreement["production_code"],
                "production_title": agreement["production_title"],
                "agreements": 0,
                "statements": 0,
                "gross_cents": 0,
                "net_cents": 0,
                "outstanding_cents": 0,
                "paid_cents": 0,
                "companies": [],
            },
        )
        bucket["agreements"] += 1
        bucket["statements"] += int(agreement["statements"])
        bucket["gross_cents"] += int(agreement["gross_cents"])
        bucket["net_cents"] += int(agreement["net_cents"])
        bucket["outstanding_cents"] += int(agreement["outstanding_cents"])
        bucket["paid_cents"] += int(agreement["paid_cents"])
        bucket["companies"].append(
            {
                "agreement_code": agreement["code"],
                "company_name": agreement["company_name"],
                "statements": int(agreement["statements"]),
                "gross_cents": int(agreement["gross_cents"]),
                "net_cents": int(agreement["net_cents"]),
                "outstanding_cents": int(agreement["outstanding_cents"]),
                "paid_cents": int(agreement["paid_cents"]),
            }
        )
    rows = sorted(by_production.values(), key=lambda item: str(item["production_code"]))
    return {
        "production_code": production_code.upper() if production_code else None,
        "productions": rows,
        "production_count": len(rows),
        "gross_cents": sum(int(item["gross_cents"]) for item in rows),
        "net_cents": sum(int(item["net_cents"]) for item in rows),
        "outstanding_cents": sum(int(item["outstanding_cents"]) for item in rows),
        "paid_cents": sum(int(item["paid_cents"]) for item in rows),
    }


def outstanding_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Every issued, agreed or disputed balance still to settle."""
    statements = [
        item for item in list_statements(conn) if item["status"] in ("issued", "agreed", "disputed")
    ]
    by_company: dict[str, dict[str, Any]] = {}
    for statement in statements:
        bucket = by_company.setdefault(
            str(statement["agreement_code"]),
            {
                "agreement_code": statement["agreement_code"],
                "company_name": statement["company_name"],
                "production_code": statement["production_code"],
                "statements": 0,
                "issued_cents": 0,
                "agreed_cents": 0,
                "disputed_cents": 0,
                "outstanding_cents": 0,
            },
        )
        bucket["statements"] += 1
        bucket[f"{statement['status']}_cents"] += int(statement["payable_cents"])
        bucket["outstanding_cents"] += int(statement["payable_cents"])
    companies = sorted(
        by_company.values(),
        key=lambda item: (-int(item["outstanding_cents"]), str(item["agreement_code"])),
    )
    return {
        "statements": statements,
        "statement_count": len(statements),
        "companies": companies,
        "outstanding_cents": sum(int(item["payable_cents"]) for item in statements),
        "agreed_cents": sum(
            int(item["payable_cents"]) for item in statements if item["status"] == "agreed"
        ),
        "disputed_cents": sum(
            int(item["payable_cents"]) for item in statements if item["status"] == "disputed"
        ),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen settlements position, flagging stale work."""
    on = parse_date(as_of, "as_of")
    agreements = list_agreements(conn, status="active")
    statements = list_statements(conn)
    drafts = [item for item in statements if item["status"] == "draft"]
    stale_drafts = [
        item
        for item in drafts
        if parse_date(str(item["period_to_on"]), "period_to_on") < on - timedelta(days=14)
    ]
    issued = [item for item in statements if item["status"] == "issued"]
    disputed = [item for item in statements if item["status"] == "disputed"]
    stale_disputes = [
        item
        for item in disputed
        if parse_date(str(item["decided_on"]), "decided_on") < on - timedelta(days=14)
    ]
    agreed = [item for item in statements if item["status"] == "agreed"]
    attention = len(stale_drafts) + len(stale_disputes) + len(agreed)
    return {
        "as_of": on.isoformat(),
        "active_agreements": len(agreements),
        "draft_statements": len(drafts),
        "stale_draft_statements": len(stale_drafts),
        "issued_statements": len(issued),
        "issued_cents": sum(int(item["payable_cents"]) for item in issued),
        "disputed_statements": len(disputed),
        "stale_disputed_statements": len(stale_disputes),
        "disputed_cents": sum(int(item["payable_cents"]) for item in disputed),
        "agreed_unpaid_statements": len(agreed),
        "agreed_unpaid_cents": sum(int(item["payable_cents"]) for item in agreed),
        "outstanding_cents": sum(
            int(item["payable_cents"])
            for item in statements
            if item["status"] in ("issued", "agreed", "disputed")
        ),
        "paid_cents": sum(
            int(item["paid_cents"]) for item in statements if item["status"] == "paid"
        ),
        "guarantee_statements": sum(
            1 for item in statements if item["guarantee_applied"] and item["status"] != "withdrawn"
        ),
        "attention_count": attention,
    }
