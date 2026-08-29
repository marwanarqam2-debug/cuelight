"""Co-productions: partners, shared money and settlements.

A co-production is a production whose money is shared. **Partners**
each hold a share in basis points; shares may be built up while the
deal is draft, but activation requires at least two partners, exactly
one lead, and shares totalling precisely 10000bp — no settlement
arithmetic is meaningful on a deal that does not add up.

Money moves as **entries**: contributions (a partner puts cash in),
costs and revenues (the pool spends and earns, optionally attributed
to the partner who incurred them). Entries can be voided until a
settlement claims them; once claimed they are frozen history.

A **settlement** for a period claims every unclaimed, unvoided entry
up to its end date and splits costs and revenues by the partners'
shares using largest-remainder rounding, so the split sums to the
cent. Each partner's net is ``contributions + revenue share - cost
share``: positive means the pool owes the partner, negative means
the partner owes the pool, and the nets sum to the pool balance.
Payments settle lines in either direction until every line is paid,
which closes the settlement; the co-production itself can only close
with no unsettled entries and no open settlements.
"""

from __future__ import annotations

import sqlite3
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
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

STATUSES = ("draft", "agreed", "active", "settling", "closed", "cancelled")
ENTRY_KINDS = ("contribution", "cost", "revenue")
ENTRY_STATUSES = ("recorded", "void")
SETTLEMENT_STATUSES = ("draft", "issued", "paid", "void")
MAX_CENTS = 1_000_000_000

TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("agreed", "cancelled"),
    "agreed": ("active", "cancelled"),
    "active": ("settling",),
    "settling": ("active", "closed"),
    "closed": (),
    "cancelled": (),
}
SETTLEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("issued", "void"),
    "issued": ("paid",),
    "paid": (),
    "void": (),
}


def allocate(total_cents: int, shares_bp: list[int]) -> list[int]:
    """Split cents by basis-point shares, largest remainder, exact sum."""
    if not shares_bp:
        return []
    exact = [total_cents * share for share in shares_bp]
    floors = [value // 10_000 for value in exact]
    remainder = total_cents - sum(floors)
    order = sorted(range(len(shares_bp)), key=lambda i: (-(exact[i] % 10_000), i))
    for index in order[:remainder]:
        floors[index] += 1
    return floors


# -------------------------------------------------------------- co-production


def _view(conn: sqlite3.Connection, coproduction_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, pr.code AS production_code, pr.title AS production_title,
               (SELECT COUNT(*) FROM coproduction_partners p
                 WHERE p.coproduction_id = c.id) AS partners,
               (SELECT COALESCE(SUM(share_bp), 0) FROM coproduction_partners p
                 WHERE p.coproduction_id = c.id) AS shares_bp,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM coproduction_entries e
                 WHERE e.coproduction_id = c.id AND e.status = 'recorded'
                   AND e.kind = 'contribution') AS contributions_cents,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM coproduction_entries e
                 WHERE e.coproduction_id = c.id AND e.status = 'recorded'
                   AND e.kind = 'cost') AS costs_cents,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM coproduction_entries e
                 WHERE e.coproduction_id = c.id AND e.status = 'recorded'
                   AND e.kind = 'revenue') AS revenues_cents,
               (SELECT COUNT(*) FROM coproduction_entries e
                 WHERE e.coproduction_id = c.id AND e.status = 'recorded'
                   AND e.settlement_id IS NULL) AS unsettled_entries
          FROM coproductions c
          JOIN productions pr ON pr.id = c.production_id
         WHERE c.id = ?
        """,
        (coproduction_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"co-production #{coproduction_id} not found", code="coproduction_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["pool_balance_cents"] = (
        int(result["contributions_cents"])
        + int(result["revenues_cents"])
        - int(result["costs_cents"])
    )
    return result


def get_coproduction(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one co-production by code."""
    row = conn.execute(
        "SELECT id FROM coproductions WHERE code = ?", (clean_code(code, "co-production code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"co-production {code} not found", code="coproduction_not_found")
    return _view(conn, int(row["id"]))


def add_coproduction(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    title: str = "",
    agreement_ref: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Open a co-production deal around one production."""
    deal_code = clean_code(code, "co-production code")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if conn.execute("SELECT id FROM coproductions WHERE code = ?", (deal_code,)).fetchone():
            raise ConflictError(
                f"co-production {deal_code} already exists", code="coproduction_exists"
            )
        live = conn.execute(
            "SELECT code FROM coproductions WHERE production_id = ?"
            " AND status NOT IN ('closed', 'cancelled')",
            (int(production["id"]),),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"production already has live co-production {live['code']}",
                code="production_already_shared",
            )
        cursor = conn.execute(
            "INSERT INTO coproductions (code, production_id, title,"
            " agreement_ref, notes) VALUES (?, ?, ?, ?, ?)",
            (
                deal_code,
                int(production["id"]),
                clean_text(title, "title", allow_empty=True) or str(production["title"]),
                clean_text(agreement_ref, "agreement_ref", allow_empty=True),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        coproduction_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "coproduction.add",
            "coproduction",
            coproduction_id,
            {"code": deal_code, "production": production["code"]},
        )
    return _view(conn, coproduction_id)


def list_coproductions(
    conn: sqlite3.Connection, *, status: str | None = None
) -> list[dict[str, Any]]:
    """List co-productions, optionally by status."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM coproductions {where} ORDER BY code", params).fetchall()
    return [_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- partners


def _partner_view(conn: sqlite3.Connection, partner_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT p.*, c.code AS coproduction_code,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM coproduction_entries e
                 WHERE e.partner_id = p.id AND e.status = 'recorded'
                   AND e.kind = 'contribution') AS contributions_cents,
               (SELECT COALESCE(SUM(net_cents), 0) FROM settlement_lines l
                 WHERE l.partner_id = p.id) AS settled_net_cents,
               (SELECT COALESCE(SUM(paid_cents), 0) FROM settlement_lines l
                 WHERE l.partner_id = p.id) AS settled_paid_cents
          FROM coproduction_partners p
          JOIN coproductions c ON c.id = p.coproduction_id
         WHERE p.id = ?
        """,
        (partner_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"partner #{partner_id} not found", code="partner_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["is_lead"] = bool(result["is_lead"])
    return result


def get_partner(
    conn: sqlite3.Connection, coproduction_code: str, partner_code: str
) -> dict[str, Any]:
    """Fetch one partner of a co-production."""
    deal = get_coproduction(conn, coproduction_code)
    row = conn.execute(
        "SELECT id FROM coproduction_partners WHERE coproduction_id = ? AND code = ?",
        (int(deal["id"]), clean_code(partner_code, "partner code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"partner {partner_code} not found in {deal['code']}", code="partner_not_found"
        )
    return _partner_view(conn, int(row["id"]))


def list_partners(conn: sqlite3.Connection, coproduction_code: str) -> list[dict[str, Any]]:
    """A deal's partners, lead first then by share."""
    deal = get_coproduction(conn, coproduction_code)
    rows = conn.execute(
        "SELECT id FROM coproduction_partners WHERE coproduction_id = ?"
        " ORDER BY is_lead DESC, share_bp DESC, code",
        (int(deal["id"]),),
    ).fetchall()
    return [_partner_view(conn, int(row["id"])) for row in rows]


def add_partner(
    conn: sqlite3.Connection,
    actor: str,
    coproduction_code: str,
    *,
    code: str,
    name: str,
    share_bp: int,
    is_lead: bool = False,
    contact_email: str = "",
) -> dict[str, Any]:
    """Add a partner while the deal is draft; shares may not exceed 100%."""
    with mutate(conn):
        deal = get_coproduction(conn, coproduction_code)
        if deal["status"] != "draft":
            raise StateError(
                f"partners can only change while draft (deal is {deal['status']})",
                code="deal_not_draft",
            )
        partner_code = clean_code(code, "partner code")
        bounded_int(share_bp, "share_bp", minimum=1, maximum=10_000)
        if int(deal["shares_bp"]) + share_bp > 10_000:
            raise ValidationError(
                f"shares would total {int(deal['shares_bp']) + share_bp}bp, over 10000bp",
                code="shares_over_100",
            )
        if conn.execute(
            "SELECT id FROM coproduction_partners WHERE coproduction_id = ? AND code = ?",
            (int(deal["id"]), partner_code),
        ).fetchone():
            raise ConflictError(f"partner {partner_code} already exists", code="partner_exists")
        if (
            is_lead
            and conn.execute(
                "SELECT id FROM coproduction_partners WHERE coproduction_id = ? AND is_lead = 1",
                (int(deal["id"]),),
            ).fetchone()
        ):
            raise ConflictError("deal already has a lead partner", code="lead_exists")
        cursor = conn.execute(
            "INSERT INTO coproduction_partners (coproduction_id, code, name,"
            " share_bp, is_lead, contact_email) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(deal["id"]),
                partner_code,
                clean_text(name, "name"),
                share_bp,
                int(is_lead),
                clean_text(contact_email, "contact_email", allow_empty=True),
            ),
        )
        partner_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "coproduction.partner_add",
            "coproduction_partner",
            partner_id,
            {"coproduction": deal["code"], "partner": partner_code, "share_bp": share_bp},
        )
    return _partner_view(conn, partner_id)


def set_share(
    conn: sqlite3.Connection,
    actor: str,
    coproduction_code: str,
    partner_code: str,
    share_bp: int,
) -> dict[str, Any]:
    """Re-cut a partner's share while the deal is still draft."""
    with mutate(conn):
        deal = get_coproduction(conn, coproduction_code)
        if deal["status"] != "draft":
            raise StateError("shares are fixed once the deal leaves draft", code="deal_not_draft")
        partner = get_partner(conn, coproduction_code, partner_code)
        bounded_int(share_bp, "share_bp", minimum=1, maximum=10_000)
        others = int(deal["shares_bp"]) - int(partner["share_bp"])
        if others + share_bp > 10_000:
            raise ValidationError("shares would exceed 10000bp", code="shares_over_100")
        conn.execute(
            "UPDATE coproduction_partners SET share_bp = ? WHERE id = ?",
            (share_bp, int(partner["id"])),
        )
        audit.record(
            conn,
            actor,
            "coproduction.share",
            "coproduction_partner",
            int(partner["id"]),
            {"partner": partner["code"], "share_bp": share_bp},
        )
    return _partner_view(conn, int(partner["id"]))


def set_status(conn: sqlite3.Connection, actor: str, code: str, status: str) -> dict[str, Any]:
    """Move a deal through its lifecycle, guarding each gate.

    agreed/active need shares totalling 10000bp, at least two
    partners and a lead; closing needs every entry settled and no
    draft/issued settlements.
    """
    _choice(status, STATUSES, "status")
    with mutate(conn):
        deal = get_coproduction(conn, code)
        current = str(deal["status"])
        if status not in TRANSITIONS[current]:
            raise StateError(f"deal cannot go from {current} to {status}", code="bad_transition")
        if status in ("agreed", "active"):
            partners = list_partners(conn, code)
            if len(partners) < 2:
                raise StateError(
                    "a co-production needs at least two partners", code="partners_required"
                )
            if not any(p["is_lead"] for p in partners):
                raise StateError("a co-production needs a lead partner", code="lead_required")
            if int(deal["shares_bp"]) != 10_000:
                raise StateError(
                    f"shares total {deal['shares_bp']}bp, not 10000bp", code="shares_not_100"
                )
        if status == "closed":
            if int(deal["unsettled_entries"]) > 0:
                raise StateError(
                    f"{deal['unsettled_entries']} entr(ies) are still unsettled",
                    code="unsettled_entries",
                )
            open_settlements = conn.execute(
                "SELECT COUNT(*) AS n FROM coproduction_settlements"
                " WHERE coproduction_id = ? AND status IN ('draft', 'issued')",
                (int(deal["id"]),),
            ).fetchone()
            if int(open_settlements["n"]) > 0:
                raise StateError("open settlements remain", code="open_settlements")
        conn.execute("UPDATE coproductions SET status = ? WHERE id = ?", (status, int(deal["id"])))
        audit.record(
            conn,
            actor,
            "coproduction.status",
            "coproduction",
            int(deal["id"]),
            {"code": deal["code"], "status": status},
        )
    return _view(conn, int(deal["id"]))


# -------------------------------------------------------------------- entries


def _entry_view(conn: sqlite3.Connection, entry_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT e.*, c.code AS coproduction_code, p.code AS partner_code
          FROM coproduction_entries e
          JOIN coproductions c ON c.id = e.coproduction_id
          LEFT JOIN coproduction_partners p ON p.id = e.partner_id
         WHERE e.id = ?
        """,
        (entry_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"entry #{entry_id} not found", code="entry_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def add_entry(
    conn: sqlite3.Connection,
    actor: str,
    coproduction_code: str,
    *,
    kind: str,
    amount_cents: int,
    occurred_on: str,
    partner_code: str | None = None,
    category: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Record a contribution, cost or revenue against the pool.

    Contributions must name the contributing partner; costs and
    revenues may name who incurred them. Money only moves once the
    deal is agreed, active or settling.
    """
    _choice(kind, ENTRY_KINDS, "kind")
    with mutate(conn):
        deal = get_coproduction(conn, coproduction_code)
        if deal["status"] not in ("agreed", "active", "settling"):
            raise StateError(
                f"deal is {deal['status']}; money cannot move yet", code="deal_not_live"
            )
        bounded_int(amount_cents, "amount", minimum=1, maximum=MAX_CENTS)
        day = parse_date(occurred_on, "occurred_on")
        partner = get_partner(conn, coproduction_code, partner_code) if partner_code else None
        if kind == "contribution" and partner is None:
            raise ValidationError("a contribution must name its partner", code="partner_required")
        cursor = conn.execute(
            "INSERT INTO coproduction_entries (coproduction_id, partner_id,"
            " kind, category, amount_cents, occurred_on, description)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(deal["id"]),
                int(partner["id"]) if partner else None,
                kind,
                clean_text(category, "category", allow_empty=True),
                amount_cents,
                day.isoformat(),
                clean_text(description, "description", allow_empty=True, max_length=500),
            ),
        )
        entry_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "coproduction.entry_add",
            "coproduction_entry",
            entry_id,
            {
                "coproduction": deal["code"],
                "kind": kind,
                "amount_cents": amount_cents,
                "partner": partner["code"] if partner else None,
            },
        )
    return _entry_view(conn, entry_id)


def void_entry(conn: sqlite3.Connection, actor: str, entry_id: int) -> dict[str, Any]:
    """Void an entry that no settlement has claimed yet."""
    with mutate(conn):
        entry = _entry_view(conn, entry_id)
        if entry["status"] == "void":
            raise StateError("entry is already void", code="already_void")
        if entry["settlement_id"] is not None:
            raise StateError("entry is claimed by a settlement and frozen", code="entry_settled")
        conn.execute("UPDATE coproduction_entries SET status = 'void' WHERE id = ?", (entry_id,))
        audit.record(
            conn,
            actor,
            "coproduction.entry_void",
            "coproduction_entry",
            entry_id,
            {"coproduction": entry["coproduction_code"], "kind": entry["kind"]},
        )
    return _entry_view(conn, entry_id)


def list_entries(
    conn: sqlite3.Connection,
    coproduction_code: str,
    *,
    kind: str | None = None,
    unsettled_only: bool = False,
) -> list[dict[str, Any]]:
    """A deal's entries in date order."""
    deal = get_coproduction(conn, coproduction_code)
    clauses = ["e.coproduction_id = ?"]
    params: list[Any] = [int(deal["id"])]
    if kind is not None:
        clauses.append("e.kind = ?")
        params.append(_choice(kind, ENTRY_KINDS, "kind"))
    if unsettled_only:
        clauses.append("e.status = 'recorded' AND e.settlement_id IS NULL")
    rows = conn.execute(
        f"SELECT e.id FROM coproduction_entries e WHERE {' AND '.join(clauses)}"
        " ORDER BY e.occurred_on, e.id",
        params,
    ).fetchall()
    return [_entry_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- settlements


def _settlement_view(conn: sqlite3.Connection, settlement_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, c.code AS coproduction_code
          FROM coproduction_settlements s
          JOIN coproductions c ON c.id = s.coproduction_id
         WHERE s.id = ?
        """,
        (settlement_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"settlement #{settlement_id} not found", code="settlement_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    lines = conn.execute(
        """
        SELECT l.*, p.code AS partner_code, p.name AS partner_name
          FROM settlement_lines l
          JOIN coproduction_partners p ON p.id = l.partner_id
         WHERE l.settlement_id = ? ORDER BY p.is_lead DESC, p.code
        """,
        (settlement_id,),
    ).fetchall()
    result["lines"] = rows_list(lines)
    for line in result["lines"]:
        line["outstanding_cents"] = abs(int(line["net_cents"])) - int(line["paid_cents"])
        line["direction"] = "to_partner" if int(line["net_cents"]) >= 0 else "from_partner"
    return result


def get_settlement(conn: sqlite3.Connection, settlement_id: int) -> dict[str, Any]:
    """Fetch one settlement with its partner lines."""
    return _settlement_view(conn, settlement_id)


def create_settlement(
    conn: sqlite3.Connection,
    actor: str,
    coproduction_code: str,
    *,
    period_from: str,
    period_to: str,
) -> dict[str, Any]:
    """Settle every unclaimed entry in a period by partner shares."""
    with mutate(conn):
        deal = get_coproduction(conn, coproduction_code)
        if deal["status"] not in ("active", "settling"):
            raise StateError(f"deal is {deal['status']}; cannot settle yet", code="deal_not_live")
        start = parse_date(period_from, "period_from")
        end = parse_date(period_to, "period_to")
        if end < start:
            raise ValidationError("period_to is before period_from", code="bad_range")
        partners = list_partners(conn, coproduction_code)
        entries = conn.execute(
            "SELECT * FROM coproduction_entries WHERE coproduction_id = ?"
            " AND status = 'recorded' AND settlement_id IS NULL"
            " AND occurred_on BETWEEN ? AND ? ORDER BY occurred_on, id",
            (int(deal["id"]), start.isoformat(), end.isoformat()),
        ).fetchall()
        if not entries:
            raise StateError("no unsettled entries in that period", code="nothing_to_settle")
        costs = sum(int(e["amount_cents"]) for e in entries if e["kind"] == "cost")
        revenues = sum(int(e["amount_cents"]) for e in entries if e["kind"] == "revenue")
        contributions = {
            int(p["id"]): sum(
                int(e["amount_cents"])
                for e in entries
                if e["kind"] == "contribution" and int(e["partner_id"] or 0) == int(p["id"])
            )
            for p in partners
        }
        shares = [int(p["share_bp"]) for p in partners]
        cost_shares = allocate(costs, shares)
        revenue_shares = allocate(revenues, shares)
        cursor = conn.execute(
            "INSERT INTO coproduction_settlements (coproduction_id,"
            " period_from, period_to, costs_cents, revenues_cents,"
            " contributions_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(deal["id"]),
                start.isoformat(),
                end.isoformat(),
                costs,
                revenues,
                sum(contributions.values()),
            ),
        )
        settlement_id = int(cursor.lastrowid or 0)
        for partner, cost_share, revenue_share in zip(
            partners, cost_shares, revenue_shares, strict=True
        ):
            contributed = contributions[int(partner["id"])]
            net = contributed + revenue_share - cost_share
            conn.execute(
                "INSERT INTO settlement_lines (settlement_id, partner_id,"
                " share_bp, contributions_cents, cost_share_cents,"
                " revenue_share_cents, net_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    settlement_id,
                    int(partner["id"]),
                    int(partner["share_bp"]),
                    contributed,
                    cost_share,
                    revenue_share,
                    net,
                ),
            )
        conn.execute(
            "UPDATE coproduction_entries SET settlement_id = ?"
            " WHERE coproduction_id = ? AND status = 'recorded'"
            " AND settlement_id IS NULL AND occurred_on BETWEEN ? AND ?",
            (settlement_id, int(deal["id"]), start.isoformat(), end.isoformat()),
        )
        audit.record(
            conn,
            actor,
            "coproduction.settlement_create",
            "coproduction_settlement",
            settlement_id,
            {
                "coproduction": deal["code"],
                "entries": len(entries),
                "costs_cents": costs,
                "revenues_cents": revenues,
            },
        )
    return _settlement_view(conn, settlement_id)


def set_settlement_status(
    conn: sqlite3.Connection, actor: str, settlement_id: int, status: str
) -> dict[str, Any]:
    """Issue a draft settlement, or void it (releasing its entries)."""
    _choice(status, SETTLEMENT_STATUSES, "status")
    with mutate(conn):
        settlement = _settlement_view(conn, settlement_id)
        current = str(settlement["status"])
        if status not in SETTLEMENT_TRANSITIONS[current]:
            raise StateError(
                f"settlement cannot go from {current} to {status}", code="bad_transition"
            )
        if status == "paid":
            raise StateError(
                "a settlement becomes paid by paying its lines", code="pay_lines_instead"
            )
        if status == "void":
            conn.execute(
                "UPDATE coproduction_entries SET settlement_id = NULL" " WHERE settlement_id = ?",
                (settlement_id,),
            )
            conn.execute("DELETE FROM settlement_lines WHERE settlement_id = ?", (settlement_id,))
        conn.execute(
            "UPDATE coproduction_settlements SET status = ? WHERE id = ?",
            (status, settlement_id),
        )
        audit.record(
            conn,
            actor,
            "coproduction.settlement_status",
            "coproduction_settlement",
            settlement_id,
            {"status": status, "coproduction": settlement["coproduction_code"]},
        )
    return _settlement_view(conn, settlement_id)


def pay_line(
    conn: sqlite3.Connection,
    actor: str,
    settlement_id: int,
    partner_code: str,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "",
) -> dict[str, Any]:
    """Pay (or collect) against one partner line of an issued settlement."""
    with mutate(conn):
        settlement = _settlement_view(conn, settlement_id)
        if settlement["status"] != "issued":
            raise StateError(
                f"settlement is {settlement['status']}, not issued", code="settlement_not_issued"
            )
        bounded_int(amount_cents, "amount", minimum=1, maximum=MAX_CENTS)
        day = parse_date(paid_on, "paid_on")
        partner = get_partner(conn, str(settlement["coproduction_code"]), partner_code)
        line = next(
            (item for item in settlement["lines"] if int(item["partner_id"]) == int(partner["id"])),
            None,
        )
        if line is None:
            raise NotFoundError("partner has no line on this settlement", code="line_not_found")
        if amount_cents > int(line["outstanding_cents"]):
            raise ValidationError(
                f"payment exceeds the outstanding {line['outstanding_cents']} cents",
                code="overpayment",
            )
        conn.execute(
            "INSERT INTO settlement_payments (settlement_id, partner_id,"
            " amount_cents, paid_on, method) VALUES (?, ?, ?, ?, ?)",
            (
                settlement_id,
                int(partner["id"]),
                amount_cents,
                day.isoformat(),
                clean_text(method, "method", allow_empty=True),
            ),
        )
        conn.execute(
            "UPDATE settlement_lines SET paid_cents = paid_cents + ? WHERE id = ?",
            (amount_cents, int(line["id"])),
        )
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM settlement_lines WHERE settlement_id = ?"
            " AND paid_cents < ABS(net_cents)",
            (settlement_id,),
        ).fetchone()
        if int(remaining["n"]) == 0:
            conn.execute(
                "UPDATE coproduction_settlements SET status = 'paid' WHERE id = ?",
                (settlement_id,),
            )
        audit.record(
            conn,
            actor,
            "coproduction.settlement_pay",
            "coproduction_settlement",
            settlement_id,
            {"partner": partner["code"], "amount_cents": amount_cents},
        )
    return _settlement_view(conn, settlement_id)


def list_settlements(conn: sqlite3.Connection, coproduction_code: str) -> list[dict[str, Any]]:
    """A deal's settlements, oldest first."""
    deal = get_coproduction(conn, coproduction_code)
    rows = conn.execute(
        "SELECT id FROM coproduction_settlements WHERE coproduction_id = ?"
        " ORDER BY period_from, id",
        (int(deal["id"]),),
    ).fetchall()
    return [_settlement_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- reports


def partner_statement(
    conn: sqlite3.Connection, coproduction_code: str, partner_code: str
) -> dict[str, Any]:
    """One partner's whole position: share, contributions, settlements."""
    deal = get_coproduction(conn, coproduction_code)
    partner = get_partner(conn, coproduction_code, partner_code)
    entries = [
        e
        for e in list_entries(conn, coproduction_code)
        if e["partner_code"] == partner["code"] and e["status"] == "recorded"
    ]
    lines = conn.execute(
        """
        SELECT l.*, s.period_from, s.period_to, s.status AS settlement_status
          FROM settlement_lines l
          JOIN coproduction_settlements s ON s.id = l.settlement_id
         WHERE l.partner_id = ? ORDER BY s.period_from, s.id
        """,
        (int(partner["id"]),),
    ).fetchall()
    line_rows = rows_list(lines)
    outstanding = sum(
        abs(int(line["net_cents"])) - int(line["paid_cents"])
        for line in line_rows
        if line["settlement_status"] == "issued"
    )
    return {
        "coproduction_code": deal["code"],
        "partner_code": partner["code"],
        "partner_name": partner["name"],
        "share_bp": partner["share_bp"],
        "is_lead": partner["is_lead"],
        "contributions_cents": partner["contributions_cents"],
        "entries": entries,
        "settlement_lines": line_rows,
        "outstanding_cents": outstanding,
    }


def deal_report(conn: sqlite3.Connection, coproduction_code: str) -> dict[str, Any]:
    """Pool position, category split and settlement state for a deal."""
    deal = get_coproduction(conn, coproduction_code)
    partners = list_partners(conn, coproduction_code)
    settlements = list_settlements(conn, coproduction_code)
    category_rows = conn.execute(
        """
        SELECT kind, category, COUNT(*) AS n,
               COALESCE(SUM(amount_cents), 0) AS amount
          FROM coproduction_entries
         WHERE coproduction_id = ? AND status = 'recorded'
         GROUP BY kind, category ORDER BY kind, category
        """,
        (int(deal["id"]),),
    ).fetchall()
    outstanding = sum(
        int(line["outstanding_cents"])
        for settlement in settlements
        if settlement["status"] == "issued"
        for line in settlement["lines"]
    )
    return {
        "coproduction_code": deal["code"],
        "production_code": deal["production_code"],
        "status": deal["status"],
        "shares_bp": deal["shares_bp"],
        "partners": partners,
        "contributions_cents": deal["contributions_cents"],
        "costs_cents": deal["costs_cents"],
        "revenues_cents": deal["revenues_cents"],
        "pool_balance_cents": deal["pool_balance_cents"],
        "unsettled_entries": deal["unsettled_entries"],
        "settlements": [
            {
                key: s[key]
                for key in (
                    "id",
                    "period_from",
                    "period_to",
                    "status",
                    "costs_cents",
                    "revenues_cents",
                    "contributions_cents",
                )
            }
            for s in settlements
        ],
        "outstanding_cents": outstanding,
        "by_category": rows_list(category_rows),
    }
