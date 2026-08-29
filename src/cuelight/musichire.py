"""Orchestral music hire agreements: publisher money, exactly.

The orchestra module already tracks the physical parts — copies,
issues to players, returns, losses. This module is the commercial
layer above it: the **hire agreement** with the publisher.

An agreement for one production carries a per-performance fee, a
flat parts-rental charge, and a refundable deposit, over a date
range. It walks ``draft -> active -> closed`` (or ``cancelled``
from draft). Activation needs at least one linked part set and the
deposit held in full. **Charges** accrue from reality: one
per-performance charge for each performance actually performed in
the window (never twice), the rental charge once, and damage/loss
charges tied to part issues. **Payments** are deposit lodgements,
ordinary payments, deposit applied against the balance, and deposit
refunded — every movement bounded so the arithmetic can never go
negative or overpay, exact to the cent.

Closure is blocked while any linked copy is still out with a
player, while a balance is owing, or while deposit money is still
held — the deposit must be applied or refunded first, so closing
an agreement always means the publisher account is truly settled.
Reports give the full statement and every overdue unreturned part.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, orchestra, productions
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

STATUSES = ("draft", "active", "closed", "cancelled")
CHARGE_KINDS = ("per_performance", "parts_rental", "damage", "loss", "other")
PAYMENT_KINDS = ("deposit", "payment", "deposit_applied", "deposit_refund")
MAX_CENTS = 100_000_000

TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("closed",),
    "closed": (),
    "cancelled": (),
}


def _totals(conn: sqlite3.Connection, agreement_id: int) -> dict[str, int]:
    charges = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM music_hire_charges"
        " WHERE agreement_id = ?",
        (agreement_id,),
    ).fetchone()["total"]
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM music_hire_payments"
        " WHERE agreement_id = ? AND kind IN ('payment', 'deposit_applied')",
        (agreement_id,),
    ).fetchone()["total"]
    lodged = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM music_hire_payments"
        " WHERE agreement_id = ? AND kind = 'deposit'",
        (agreement_id,),
    ).fetchone()["total"]
    applied = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM music_hire_payments"
        " WHERE agreement_id = ? AND kind = 'deposit_applied'",
        (agreement_id,),
    ).fetchone()["total"]
    refunded = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM music_hire_payments"
        " WHERE agreement_id = ? AND kind = 'deposit_refund'",
        (agreement_id,),
    ).fetchone()["total"]
    held = int(lodged) - int(applied) - int(refunded)
    balance = int(charges) - int(paid)
    return {
        "charges_cents": int(charges),
        "paid_cents": int(paid),
        "deposit_lodged_cents": int(lodged),
        "deposit_applied_cents": int(applied),
        "deposit_refunded_cents": int(refunded),
        "deposit_held_cents": held,
        "balance_due_cents": balance,
        "refundable_cents": max(0, held - max(0, balance)),
    }


def _parts_out(conn: sqlite3.Connection, agreement_id: int) -> list[dict[str, Any]]:
    return rows_list(
        conn.execute(
            """
            SELECT i.id AS issue_id, mp.code AS part_code, mp.title,
                   p.code AS person_code, i.issued_on, i.due_on
              FROM music_hire_parts hp
              JOIN music_parts mp ON mp.id = hp.part_id
              JOIN music_part_issues i ON i.part_id = mp.id AND i.status = 'out'
              JOIN people p ON p.id = i.person_id
             WHERE hp.agreement_id = ?
             ORDER BY i.due_on, i.id
            """,
            (agreement_id,),
        ).fetchall()
    )


def _agreement_view(conn: sqlite3.Connection, agreement_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, pr.code AS production_code FROM music_hire_agreements a"
        " JOIN productions pr ON pr.id = a.production_id WHERE a.id = ?",
        (agreement_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"music hire agreement #{agreement_id} not found", code="agreement_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result.update(_totals(conn, agreement_id))
    result["parts"] = rows_list(
        conn.execute(
            "SELECT mp.id AS part_id, mp.code, mp.title, mp.instrument,"
            " mp.copies, mp.status FROM music_hire_parts hp"
            " JOIN music_parts mp ON mp.id = hp.part_id"
            " WHERE hp.agreement_id = ? ORDER BY mp.code",
            (agreement_id,),
        ).fetchall()
    )
    result["parts_out"] = _parts_out(conn, agreement_id)
    return result


def get_agreement(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """Fetch one agreement by production and code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM music_hire_agreements WHERE production_id = ? AND code = ?",
        (int(production["id"]), clean_code(code, "agreement code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"agreement {code.upper()} not found in {production['code']}",
            code="agreement_not_found",
        )
    return _agreement_view(conn, int(row["id"]))


def add_agreement(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    publisher: str,
    per_performance_fee_cents: int = 0,
    parts_rental_cents: int = 0,
    deposit_cents: int = 0,
    starts_on: str,
    ends_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a hire agreement with a publisher for one production."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        for field, value in (
            ("per_performance_fee", per_performance_fee_cents),
            ("parts_rental", parts_rental_cents),
            ("deposit", deposit_cents),
        ):
            bounded_int(value, field, minimum=0, maximum=MAX_CENTS)
        start = parse_date(starts_on, "starts_on")
        end = parse_date(ends_on, "ends_on")
        if end < start:
            raise ValidationError("ends_on is before starts_on", code="bad_range")
        agreement_code = clean_code(code, "agreement code")
        clash = conn.execute(
            "SELECT id FROM music_hire_agreements WHERE production_id = ? AND code = ?",
            (int(production["id"]), agreement_code),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"agreement {agreement_code} already exists in {production['code']}",
                code="agreement_exists",
            )
        cursor = conn.execute(
            "INSERT INTO music_hire_agreements (production_id, code, publisher,"
            " per_performance_fee_cents, parts_rental_cents, deposit_cents,"
            " starts_on, ends_on, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(production["id"]),
                agreement_code,
                clean_text(publisher, "publisher"),
                per_performance_fee_cents,
                parts_rental_cents,
                deposit_cents,
                start.isoformat(),
                end.isoformat(),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        agreement_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "musichire.agreement_add",
            "music_hire_agreement",
            agreement_id,
            {"production": production["code"], "code": agreement_code},
        )
    return _agreement_view(conn, agreement_id)


def list_agreements(
    conn: sqlite3.Connection, production_code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Agreements of a production, by code."""
    production = productions.get_production(conn, production_code)
    clauses = ["production_id = ?"]
    params: list[Any] = [int(production["id"])]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, STATUSES, "status"))
    rows = conn.execute(
        f"SELECT id FROM music_hire_agreements WHERE {' AND '.join(clauses)} ORDER BY code",
        params,
    ).fetchall()
    return [_agreement_view(conn, int(row["id"])) for row in rows]


def link_part(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, part_code: str
) -> dict[str, Any]:
    """Link an existing music part set into an agreement.

    A part set belongs to at most one live (draft/active) agreement,
    so its charges can never be billed to two publishers.
    """
    with mutate(conn):
        agreement = get_agreement(conn, production_code, code)
        if agreement["status"] not in ("draft", "active"):
            raise StateError(f"agreement is {agreement['status']}", code="agreement_final")
        part = orchestra.get_part(conn, production_code, part_code)
        live = conn.execute(
            "SELECT a.code FROM music_hire_parts hp"
            " JOIN music_hire_agreements a ON a.id = hp.agreement_id"
            " WHERE hp.part_id = ? AND a.status IN ('draft', 'active')",
            (int(part["id"]),),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"part {part['code']} already belongs to live agreement {live['code']}",
                code="part_already_linked",
            )
        conn.execute(
            "INSERT INTO music_hire_parts (agreement_id, part_id) VALUES (?, ?)",
            (int(agreement["id"]), int(part["id"])),
        )
        audit.record(
            conn,
            actor,
            "musichire.part_link",
            "music_hire_agreement",
            int(agreement["id"]),
            {"part": part["code"]},
        )
    return _agreement_view(conn, int(agreement["id"]))


def set_agreement_status(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, status: str
) -> dict[str, Any]:
    """Activate, cancel or close an agreement, gates enforced.

    Activation needs a linked part and the deposit held in full.
    Closure needs every copy back, no balance owing and no deposit
    still held.
    """
    _choice(status, STATUSES, "status")
    with mutate(conn):
        agreement = get_agreement(conn, production_code, code)
        current = str(agreement["status"])
        if status not in TRANSITIONS[current]:
            raise StateError(
                f"agreement cannot go from {current} to {status}", code="bad_transition"
            )
        if status == "active":
            if not agreement["parts"]:
                raise StateError(
                    "link at least one part set before activating", code="no_parts_linked"
                )
            if int(agreement["deposit_held_cents"]) < int(agreement["deposit_cents"]):
                raise StateError(
                    "deposit is not held in full:"
                    f" {agreement['deposit_held_cents']} of {agreement['deposit_cents']} cents",
                    code="deposit_not_held",
                )
        if status == "closed":
            blockers = []
            if agreement["parts_out"]:
                blockers.append(f"{len(agreement['parts_out'])} part copy(ies) still out")
            if int(agreement["balance_due_cents"]) > 0:
                blockers.append(f"balance owing {agreement['balance_due_cents']} cents")
            if int(agreement["deposit_held_cents"]) > 0:
                blockers.append(
                    f"deposit still held {agreement['deposit_held_cents']} cents"
                    " (apply or refund it first)"
                )
            if blockers:
                raise StateError(
                    "agreement cannot close: " + "; ".join(blockers), code="closure_blocked"
                )
        if status == "cancelled" and int(agreement["deposit_held_cents"]) > 0:
            raise StateError("refund the held deposit before cancelling", code="deposit_held")
        conn.execute(
            "UPDATE music_hire_agreements SET status = ? WHERE id = ?",
            (status, int(agreement["id"])),
        )
        audit.record(
            conn,
            actor,
            "musichire.agreement_status",
            "music_hire_agreement",
            int(agreement["id"]),
            {"from": current, "to": status},
        )
    return _agreement_view(conn, int(agreement["id"]))


# -------------------------------------------------------------------- charges


def accrue(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, *, charged_on: str
) -> dict[str, Any]:
    """Accrue rental (once) and per-performance fees for performances
    actually performed inside the agreement window, never twice."""
    with mutate(conn):
        agreement = get_agreement(conn, production_code, code)
        if agreement["status"] != "active":
            raise StateError(
                f"agreement is {agreement['status']}; only active agreements accrue",
                code="agreement_not_active",
            )
        day = parse_date(charged_on, "charged_on")
        created: list[dict[str, Any]] = []
        rental = conn.execute(
            "SELECT id FROM music_hire_charges WHERE agreement_id = ?" " AND kind = 'parts_rental'",
            (int(agreement["id"]),),
        ).fetchone()
        if rental is None and int(agreement["parts_rental_cents"]) > 0:
            cursor = conn.execute(
                "INSERT INTO music_hire_charges (agreement_id, kind,"
                " amount_cents, charged_on, description)"
                " VALUES (?, 'parts_rental', ?, ?, 'Parts rental')",
                (int(agreement["id"]), int(agreement["parts_rental_cents"]), day.isoformat()),
            )
            created.append(
                {
                    "id": int(cursor.lastrowid or 0),
                    "kind": "parts_rental",
                    "amount_cents": int(agreement["parts_rental_cents"]),
                }
            )
        performances = rows_list(
            conn.execute(
                "SELECT id, starts_at FROM performances WHERE production_id = ?"
                " AND status = 'performed'"
                " AND date(starts_at) BETWEEN ? AND ? ORDER BY starts_at",
                (
                    int(agreement["production_id"]),
                    agreement["starts_on"],
                    agreement["ends_on"],
                ),
            ).fetchall()
        )
        for performance in performances:
            already = conn.execute(
                "SELECT id FROM music_hire_charges WHERE agreement_id = ?"
                " AND kind = 'per_performance' AND performance_id = ?",
                (int(agreement["id"]), int(performance["id"])),
            ).fetchone()
            if already is not None:
                continue
            if int(agreement["per_performance_fee_cents"]) == 0:
                continue
            cursor = conn.execute(
                "INSERT INTO music_hire_charges (agreement_id, kind,"
                " performance_id, amount_cents, charged_on, description)"
                " VALUES (?, 'per_performance', ?, ?, ?, ?)",
                (
                    int(agreement["id"]),
                    int(performance["id"]),
                    int(agreement["per_performance_fee_cents"]),
                    day.isoformat(),
                    f"Performance {performance['starts_at']}",
                ),
            )
            created.append(
                {
                    "id": int(cursor.lastrowid or 0),
                    "kind": "per_performance",
                    "performance_id": int(performance["id"]),
                    "amount_cents": int(agreement["per_performance_fee_cents"]),
                }
            )
        audit.record(
            conn,
            actor,
            "musichire.accrue",
            "music_hire_agreement",
            int(agreement["id"]),
            {"charges_created": len(created)},
        )
    result = _agreement_view(conn, int(agreement["id"]))
    result["charges_created"] = created
    return result


def record_charge(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    charged_on: str,
    description: str = "",
    issue_id: int | None = None,
) -> dict[str, Any]:
    """Record a damage/loss/other charge, tied to a part issue if given."""
    _choice(kind, CHARGE_KINDS, "kind")
    if kind in ("per_performance", "parts_rental"):
        raise ValidationError(
            f"{kind} charges accrue automatically; record damage/loss/other",
            code="charge_accrues",
        )
    bounded_int(amount_cents, "amount", minimum=1, maximum=MAX_CENTS)
    with mutate(conn):
        agreement = get_agreement(conn, production_code, code)
        if agreement["status"] != "active":
            raise StateError(
                f"agreement is {agreement['status']}; charges need an active agreement",
                code="agreement_not_active",
            )
        day = parse_date(charged_on, "charged_on")
        if issue_id is not None:
            issue = conn.execute(
                "SELECT i.id FROM music_part_issues i"
                " JOIN music_hire_parts hp ON hp.part_id = i.part_id"
                " WHERE i.id = ? AND hp.agreement_id = ?",
                (issue_id, int(agreement["id"])),
            ).fetchone()
            if issue is None:
                raise ValidationError(
                    "issue does not belong to a part linked to this agreement",
                    code="issue_not_linked",
                )
        cursor = conn.execute(
            "INSERT INTO music_hire_charges (agreement_id, kind, issue_id,"
            " amount_cents, charged_on, description) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(agreement["id"]),
                kind,
                issue_id,
                amount_cents,
                day.isoformat(),
                clean_text(description, "description", allow_empty=True, max_length=500),
            ),
        )
        charge_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "musichire.charge",
            "music_hire_agreement",
            int(agreement["id"]),
            {"kind": kind, "amount_cents": amount_cents, "issue": issue_id},
        )
    result = _agreement_view(conn, int(agreement["id"]))
    result["charge_id"] = charge_id
    return result


# ------------------------------------------------------------------- payments


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Move money, bounded so no balance can ever go negative.

    ``deposit`` lodges up to the agreed deposit; ``payment`` pays up
    to the balance owing; ``deposit_applied`` settles balance from
    held deposit; ``deposit_refund`` returns only the excess of held
    deposit over any balance still owing.
    """
    _choice(kind, PAYMENT_KINDS, "kind")
    bounded_int(amount_cents, "amount", minimum=1, maximum=MAX_CENTS)
    with mutate(conn):
        agreement = get_agreement(conn, production_code, code)
        if agreement["status"] in ("closed", "cancelled"):
            raise StateError(f"agreement is {agreement['status']}", code="agreement_final")
        if kind not in ("deposit", "deposit_refund") and agreement["status"] != "active":
            raise StateError(
                "only deposit lodgements are taken before activation",
                code="agreement_not_active",
            )
        day = parse_date(paid_on, "paid_on")
        held = int(agreement["deposit_held_cents"])
        balance = int(agreement["balance_due_cents"])
        if kind == "deposit":
            room = int(agreement["deposit_cents"]) - int(agreement["deposit_lodged_cents"])
            if amount_cents > room:
                raise StateError(
                    f"deposit would exceed the agreed deposit by {amount_cents - room} cents",
                    code="deposit_overpaid",
                )
        elif kind == "payment":
            if amount_cents > balance:
                raise StateError(
                    f"payment exceeds the balance owing ({balance} cents)",
                    code="overpayment",
                )
        elif kind == "deposit_applied":
            if amount_cents > held:
                raise StateError(
                    f"only {held} cents of deposit are held", code="deposit_insufficient"
                )
            if amount_cents > balance:
                raise StateError(
                    f"applying more than the balance owing ({balance} cents)",
                    code="overpayment",
                )
        else:  # deposit_refund
            refundable = int(agreement["refundable_cents"])
            if agreement["status"] == "draft":
                refundable = held
            if amount_cents > refundable:
                raise StateError(
                    f"only {refundable} cents of deposit are refundable"
                    " (the rest covers the balance owing)",
                    code="deposit_not_refundable",
                )
        cursor = conn.execute(
            "INSERT INTO music_hire_payments (agreement_id, kind, amount_cents,"
            " paid_on, reference) VALUES (?, ?, ?, ?, ?)",
            (
                int(agreement["id"]),
                kind,
                amount_cents,
                day.isoformat(),
                clean_text(reference, "reference", allow_empty=True),
            ),
        )
        payment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "musichire.payment",
            "music_hire_agreement",
            int(agreement["id"]),
            {"kind": kind, "amount_cents": amount_cents},
        )
    result = _agreement_view(conn, int(agreement["id"]))
    result["payment_id"] = payment_id
    return result


# -------------------------------------------------------------------- reports


def statement(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """Full publisher statement: charges, payments and the balance."""
    agreement = get_agreement(conn, production_code, code)
    charges = rows_list(
        conn.execute(
            "SELECT * FROM music_hire_charges WHERE agreement_id = ?" " ORDER BY charged_on, id",
            (int(agreement["id"]),),
        ).fetchall()
    )
    payments = rows_list(
        conn.execute(
            "SELECT * FROM music_hire_payments WHERE agreement_id = ?" " ORDER BY paid_on, id",
            (int(agreement["id"]),),
        ).fetchall()
    )
    by_kind: dict[str, int] = {}
    for charge in charges:
        by_kind[str(charge["kind"])] = by_kind.get(str(charge["kind"]), 0) + int(
            charge["amount_cents"]
        )
    return {
        "agreement": agreement,
        "charges": charges,
        "payments": payments,
        "charges_by_kind": by_kind,
        "performances_charged": sum(1 for c in charges if c["kind"] == "per_performance"),
    }


def overdue_report(
    conn: sqlite3.Connection, *, as_of: str, production_code: str | None = None
) -> dict[str, Any]:
    """Unreturned part copies past their due date or agreement end."""
    day = parse_date(as_of, "as_of")
    clauses = ["a.status IN ('draft', 'active')"]
    params: list[Any] = []
    if production_code is not None:
        clauses.append("a.production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    rows = rows_list(
        conn.execute(
            f"""
            SELECT a.code AS agreement_code, pr.code AS production_code,
                   a.publisher, a.ends_on, mp.code AS part_code, mp.title,
                   i.id AS issue_id, p.code AS person_code,
                   i.issued_on, i.due_on
              FROM music_hire_agreements a
              JOIN productions pr ON pr.id = a.production_id
              JOIN music_hire_parts hp ON hp.agreement_id = a.id
              JOIN music_parts mp ON mp.id = hp.part_id
              JOIN music_part_issues i ON i.part_id = mp.id AND i.status = 'out'
              JOIN people p ON p.id = i.person_id
             WHERE {' AND '.join(clauses)}
             ORDER BY i.due_on, i.id
            """,
            params,
        ).fetchall()
    )
    overdue = []
    for row in rows:
        due = row["due_on"] or row["ends_on"]
        if due < day.isoformat():
            row = dict(row)
            row["days_overdue"] = (day - parse_date(str(due), "due")).days
            overdue.append(row)
    return {"as_of": day.isoformat(), "overdue": overdue, "count": len(overdue)}


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """All agreements of a production with their money totals."""
    production = productions.get_production(conn, production_code)
    agreements = list_agreements(conn, production_code)
    return {
        "production_code": production["code"],
        "agreements": agreements,
        "charges_cents": sum(int(a["charges_cents"]) for a in agreements),
        "paid_cents": sum(int(a["paid_cents"]) for a in agreements),
        "balance_due_cents": sum(int(a["balance_due_cents"]) for a in agreements),
        "deposit_held_cents": sum(int(a["deposit_held_cents"]) for a in agreements),
        "parts_out": sum(len(a["parts_out"]) for a in agreements),
    }
