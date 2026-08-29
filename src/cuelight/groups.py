"""Group sales contracts: block bookings with deposits and attrition.

Ordinary group orders (see :mod:`cuelight.boxoffice`) sell seats in
one go with a size discount. A **group contract** is the slower,
paperwork-heavy sale a school, tour operator or corporate party
signs weeks ahead:

* The contract names an organisation and contact, a ticket class,
  a contracted seat count (at least :data:`MIN_GROUP_SEATS`) and a
  contracted price per seat, which may not exceed the class price —
  the group rate is a discount, never a surcharge.
* Seats are **allocated** across one or more performances of the
  production while the contract is a ``draft``. Drafts hold no
  inventory; signing checks every allocation against the house
  (sold/held tickets plus seats committed to other live contracts)
  so two groups cannot be promised the same seats.
* A **deposit** (a percentage of the contracted total) must be paid
  before signing. The balance falls due by the **final-count
  deadline**, which must precede every allocated performance.
* The organisation reports a **final count** per performance.
  Finalising before the deadline requires every count; finalising
  on or after it treats unreported allocations as taken in full —
  seats not released by the deadline are paid for. Released seats
  (allocated minus final) return to general sale.
* An **attrition clause** floors the bill: settlement charges
  ``max(final count, attrition floor)`` seats at the contracted
  price, so a group that shrinks below the agreed percentage still
  pays for the floor. Overpayment is refunded, underpayment topped
  up, and only an exactly-settled contract can close.
* **Cancellation** of a signed contract forfeits money on a tiered
  scale by days before the earliest performance: 60+ days free,
  30-59 half the deposit, 7-29 the whole deposit, inside a week
  the deposit plus half the remaining contract value. Drafts cancel
  free. Any excess paid over the fee is refundable; any shortfall
  remains payable.

All money is integer cents; percentages are basis points.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, boxoffice, productions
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

CONTRACT_STATUSES = ("draft", "signed", "finalised", "settled", "cancelled")
CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("signed", "cancelled"),
    "signed": ("finalised", "cancelled"),
    "finalised": ("settled",),
    "settled": (),
    "cancelled": (),
}
PAYMENT_METHODS = ("card", "bank_transfer", "cash", "cheque", "other")
MIN_GROUP_SEATS = 10
DEFAULT_DEPOSIT_BP = 2_500
DEFAULT_ATTRITION_BP = 8_000
MAX_CENTS = 100_000_000


def attrition_floor_seats(seats_contracted: int, attrition_bp: int) -> int:
    """Seats the group pays for at minimum, rounded up in the house's favour."""
    return -(-seats_contracted * attrition_bp // 10_000)


def cancellation_fee_cents(
    *, contracted_total_cents: int, deposit_due_cents: int, days_before: int
) -> int:
    """Tiered forfeit for cancelling a signed contract.

    ``days_before`` is whole days from cancellation to the earliest
    allocated performance; cancelling after curtain forfeits the
    deposit plus half the remaining value, like the inside-a-week tier.
    """
    if days_before >= 60:
        return 0
    if days_before >= 30:
        return apply_bp(deposit_due_cents, 5_000)
    if days_before >= 7:
        return deposit_due_cents
    return deposit_due_cents + apply_bp(contracted_total_cents - deposit_due_cents, 5_000)


def _contract_row(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT gc.*, pr.code AS production_code, tc.code AS ticket_class_code,"
        " tc.price_cents AS ticket_class_price_cents FROM group_contracts gc"
        " JOIN productions pr ON pr.id = gc.production_id"
        " JOIN ticket_classes tc ON tc.id = gc.ticket_class_id"
        " WHERE gc.production_id = ? AND gc.code = ?",
        (production["id"], clean_code(code, "contract code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"group contract {code} not found", code="contract_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def _allocations(conn: sqlite3.Connection, contract_id: int) -> list[dict[str, Any]]:
    return rows_list(
        conn.execute(
            "SELECT a.*, pf.starts_at AS curtain, pf.status AS performance_status,"
            " pf.capacity AS performance_capacity FROM group_contract_performances a"
            " JOIN performances pf ON pf.id = a.performance_id"
            " WHERE a.contract_id = ? ORDER BY pf.starts_at, a.id",
            (contract_id,),
        ).fetchall()
    )


def _money_totals(conn: sqlite3.Connection, contract_id: int) -> tuple[int, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'payment' THEN amount_cents END), 0) AS paid,"
        " COALESCE(SUM(CASE WHEN kind = 'refund' THEN amount_cents END), 0) AS refunded"
        " FROM group_payments WHERE contract_id = ?",
        (contract_id,),
    ).fetchone()
    return int(row["paid"]), int(row["refunded"])


def _view(conn: sqlite3.Connection, contract: dict[str, Any], *, detail: bool) -> dict[str, Any]:
    allocations = _allocations(conn, int(contract["id"]))
    paid, refunded = _money_totals(conn, int(contract["id"]))
    net_paid = paid - refunded
    contracted_total = int(contract["seats_contracted"]) * int(contract["price_per_seat_cents"])
    deposit_due = apply_bp(contracted_total, int(contract["deposit_bp"]))
    floor = attrition_floor_seats(int(contract["seats_contracted"]), int(contract["attrition_bp"]))
    allocated = sum(int(a["seats_allocated"]) for a in allocations)
    counts_given = all(a["final_seats"] is not None for a in allocations) and bool(allocations)
    final_count = sum(int(a["final_seats"]) for a in allocations) if counts_given else None
    status = str(contract["status"])
    amount_due: int | None = None
    if status in ("finalised", "settled") and final_count is not None:
        amount_due = max(final_count, floor) * int(contract["price_per_seat_cents"])
    elif status == "cancelled":
        amount_due = int(contract["cancellation_fee_cents"])
    obligation = amount_due if amount_due is not None else contracted_total
    view = dict(contract)
    view.update(
        {
            "contracted_total_cents": contracted_total,
            "deposit_due_cents": deposit_due,
            "deposit_paid_cents": min(net_paid, deposit_due),
            "attrition_floor_seats": floor,
            "allocated_seats": allocated,
            "final_count": final_count,
            "released_seats": (allocated - final_count) if final_count is not None else None,
            "amount_due_cents": amount_due,
            "paid_cents": paid,
            "refunded_cents": refunded,
            "net_paid_cents": net_paid,
            "balance_cents": max(0, obligation - net_paid),
            "refund_due_cents": (
                max(0, net_paid - obligation) if status in ("finalised", "cancelled") else 0
            ),
            "allocations": allocations,
        }
    )
    if detail:
        view["payments"] = rows_list(
            conn.execute(
                "SELECT * FROM group_payments WHERE contract_id = ? ORDER BY paid_on, id",
                (contract["id"],),
            ).fetchall()
        )
    return view


def get_contract(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """One contract with allocations, payments and every computed amount."""
    return _view(conn, _contract_row(conn, production_code, code), detail=True)


def list_contracts(
    conn: sqlite3.Connection, production_code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Contracts for a production, optionally filtered by status."""
    production = productions.get_production(conn, production_code)
    query = "SELECT gc.id FROM group_contracts gc WHERE gc.production_id = ?"
    params: list[Any] = [production["id"]]
    if status is not None:
        query += " AND gc.status = ?"
        params.append(_choice(status, CONTRACT_STATUSES, "status"))
    query += " ORDER BY gc.final_count_deadline, gc.code"
    rows = conn.execute(query, params).fetchall()
    contracts = []
    for row in rows:
        full = conn.execute(
            "SELECT gc.*, pr.code AS production_code, tc.code AS ticket_class_code,"
            " tc.price_cents AS ticket_class_price_cents FROM group_contracts gc"
            " JOIN productions pr ON pr.id = gc.production_id"
            " JOIN ticket_classes tc ON tc.id = gc.ticket_class_id WHERE gc.id = ?",
            (row["id"],),
        ).fetchone()
        contracts.append(_view(conn, dict(full), detail=False))
    return contracts


def add_contract(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    organisation: str,
    contact_name: str,
    contact_email: str,
    ticket_class_code: str,
    seats_contracted: int,
    price_per_seat_cents: int,
    final_count_deadline: str,
    deposit_bp: int = DEFAULT_DEPOSIT_BP,
    attrition_bp: int = DEFAULT_ATTRITION_BP,
) -> dict[str, Any]:
    """Draft a group contract; no inventory is held until signing."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        contract_code = clean_code(code, "contract code")
        bounded_int(seats_contracted, "seats_contracted", minimum=MIN_GROUP_SEATS, maximum=100_000)
        bounded_int(price_per_seat_cents, "price_per_seat_cents", minimum=1, maximum=MAX_CENTS)
        bounded_int(deposit_bp, "deposit_bp", minimum=0, maximum=10_000)
        bounded_int(attrition_bp, "attrition_bp", minimum=0, maximum=10_000)
        deadline = parse_date(final_count_deadline, "final_count_deadline")
        ticket_class = boxoffice.get_ticket_class(conn, production_code, ticket_class_code)
        if price_per_seat_cents > int(ticket_class["price_cents"]):
            raise ValidationError(
                f"contracted price exceeds the {ticket_class['code']} class price;"
                " a group rate is a discount, not a surcharge",
                code="price_above_class",
            )
        if conn.execute(
            "SELECT id FROM group_contracts WHERE production_id = ? AND code = ?",
            (production["id"], contract_code),
        ).fetchone():
            raise ConflictError(
                f"group contract {contract_code} already exists", code="contract_exists"
            )
        cursor = conn.execute(
            "INSERT INTO group_contracts (production_id, code, organisation,"
            " contact_name, contact_email, ticket_class_id, seats_contracted,"
            " price_per_seat_cents, deposit_bp, attrition_bp, final_count_deadline)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                contract_code,
                clean_text(organisation, "organisation"),
                clean_text(contact_name, "contact_name"),
                clean_email(contact_email, "contact_email"),
                ticket_class["id"],
                seats_contracted,
                price_per_seat_cents,
                deposit_bp,
                attrition_bp,
                deadline.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "group.contract_add",
            "group_contract",
            int(cursor.lastrowid or 0),
            {
                "production": production_code,
                "code": contract_code,
                "seats": seats_contracted,
                "price_per_seat_cents": price_per_seat_cents,
            },
        )
    return get_contract(conn, production_code, contract_code)


def allocate_performance(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    performance_id: int,
    seats: int,
) -> dict[str, Any]:
    """Allocate part of the contracted seats to one performance (draft only)."""
    with mutate(conn):
        contract = _contract_row(conn, production_code, code)
        if contract["status"] != "draft":
            raise StateError(
                f"contract {contract['code']} is {contract['status']};"
                " allocations are fixed at signing",
                code="contract_not_draft",
            )
        bounded_int(seats, "seats", minimum=1, maximum=100_000)
        performance = boxoffice.get_performance(conn, performance_id)
        if int(performance["production_id"]) != int(contract["production_id"]):
            raise ValidationError(
                f"performance #{performance_id} is not a {production_code} performance",
                code="wrong_production",
            )
        if performance["status"] not in ("scheduled", "on_sale"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_not_open",
            )
        curtain_day = date.fromisoformat(str(performance["starts_at"])[:10])
        if parse_date(str(contract["final_count_deadline"])) >= curtain_day:
            raise ValidationError(
                "the final-count deadline must fall before every allocated performance",
                code="deadline_after_curtain",
            )
        allocations = _allocations(conn, int(contract["id"]))
        if any(int(a["performance_id"]) == performance_id for a in allocations):
            raise ConflictError(
                f"performance #{performance_id} already has an allocation;"
                " allocations are one per performance",
                code="allocation_exists",
            )
        allocated = sum(int(a["seats_allocated"]) for a in allocations)
        if allocated + seats > int(contract["seats_contracted"]):
            raise ConflictError(
                f"allocating {seats} would take the contract to {allocated + seats}"
                f" of {contract['seats_contracted']} contracted seats",
                code="over_allocated",
            )
        cursor = conn.execute(
            "INSERT INTO group_contract_performances (contract_id, performance_id,"
            " seats_allocated) VALUES (?, ?, ?)",
            (contract["id"], performance_id, seats),
        )
        audit.record(
            conn,
            actor,
            "group.allocate",
            "group_contract",
            int(contract["id"]),
            {"code": contract["code"], "performance": performance_id, "seats": seats},
        )
        allocation_id = int(cursor.lastrowid or 0)
    view = get_contract(conn, production_code, code)
    view["allocation_id"] = allocation_id
    return view


def _committed_elsewhere(conn: sqlite3.Connection, contract_id: int, performance_id: int) -> int:
    """Seats already promised on a performance outside this contract.

    Sold/held tickets plus live contracts' commitments; a finalised
    contract only commits its final count, its released seats are free.
    """
    tickets = int(
        conn.execute(
            "SELECT COUNT(*) AS n FROM tickets WHERE performance_id = ?"
            " AND status IN ('sold', 'held')",
            (performance_id,),
        ).fetchone()["n"]
    )
    groups = int(
        conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN gc.status = 'finalised'"
            " THEN a.final_seats ELSE a.seats_allocated END), 0) AS n"
            " FROM group_contract_performances a"
            " JOIN group_contracts gc ON gc.id = a.contract_id"
            " WHERE a.performance_id = ? AND a.contract_id != ?"
            " AND gc.status IN ('signed', 'finalised')",
            (performance_id, contract_id),
        ).fetchone()["n"]
    )
    return tickets + groups


def sign_contract(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, *, signed_on: str
) -> dict[str, Any]:
    """Sign a draft: allocations complete, deposit paid, house can hold it."""
    with mutate(conn):
        contract = _contract_row(conn, production_code, code)
        if contract["status"] != "draft":
            raise StateError(
                f"contract {contract['code']} is {contract['status']}; only a draft can sign",
                code="bad_contract_transition",
            )
        signed = parse_date(signed_on, "signed_on")
        if signed > parse_date(str(contract["final_count_deadline"])):
            raise ValidationError(
                "signed_on is after the final-count deadline", code="signed_after_deadline"
            )
        view = _view(conn, contract, detail=False)
        if int(view["allocated_seats"]) != int(contract["seats_contracted"]):
            raise StateError(
                f"{view['allocated_seats']} of {contract['seats_contracted']} seats allocated;"
                " allocate every contracted seat before signing",
                code="allocations_incomplete",
            )
        if int(view["net_paid_cents"]) < int(view["deposit_due_cents"]):
            raise StateError(
                f"deposit of {view['deposit_due_cents']}c is not paid"
                f" ({view['net_paid_cents']}c received)",
                code="deposit_unpaid",
            )
        for allocation in view["allocations"]:
            capacity = int(allocation["performance_capacity"])
            committed = _committed_elsewhere(
                conn, int(contract["id"]), int(allocation["performance_id"])
            )
            if committed + int(allocation["seats_allocated"]) > capacity:
                raise ConflictError(
                    f"performance #{allocation['performance_id']} holds {capacity} seats,"
                    f" {committed} already committed; {allocation['seats_allocated']}"
                    " group seats do not fit",
                    code="house_too_small",
                )
        conn.execute(
            "UPDATE group_contracts SET status = 'signed', signed_on = ? WHERE id = ?",
            (signed.isoformat(), contract["id"]),
        )
        audit.record(
            conn,
            actor,
            "group.contract_sign",
            "group_contract",
            int(contract["id"]),
            {"code": contract["code"], "signed_on": signed.isoformat()},
        )
    return get_contract(conn, production_code, code)


def _record_money(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    paid_on: str,
    method: str,
    reference: str,
) -> dict[str, Any]:
    with mutate(conn):
        contract = _contract_row(conn, production_code, code)
        _choice(method, PAYMENT_METHODS, "method")
        bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_CENTS)
        paid = parse_date(paid_on, "paid_on")
        view = _view(conn, contract, detail=False)
        status = str(contract["status"])
        if kind == "payment":
            if status == "settled":
                raise StateError(f"contract {contract['code']} is settled", code="contract_settled")
            cap = (
                int(view["amount_due_cents"])
                if view["amount_due_cents"] is not None
                else int(view["contracted_total_cents"])
            )
            if int(view["net_paid_cents"]) + amount_cents > cap:
                raise ConflictError(
                    f"payment would take receipts to"
                    f" {int(view['net_paid_cents']) + amount_cents}c, over the"
                    f" {cap}c owed",
                    code="overpayment",
                )
        else:
            if amount_cents > int(view["refund_due_cents"]):
                raise ConflictError(
                    f"only {view['refund_due_cents']}c is refundable on"
                    f" contract {contract['code']}",
                    code="refund_too_large",
                )
        cursor = conn.execute(
            "INSERT INTO group_payments (contract_id, kind, amount_cents, paid_on,"
            " method, reference) VALUES (?, ?, ?, ?, ?, ?)",
            (
                contract["id"],
                kind,
                amount_cents,
                paid.isoformat(),
                method,
                clean_text(reference, "reference", max_length=60, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            f"group.{kind}",
            "group_contract",
            int(contract["id"]),
            {"code": contract["code"], "amount_cents": amount_cents},
        )
        payment_id = int(cursor.lastrowid or 0)
    result = get_contract(conn, production_code, code)
    result["payment_id"] = payment_id
    return result


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "bank_transfer",
    reference: str = "",
) -> dict[str, Any]:
    """Record money received, never beyond what the contract can owe."""
    return _record_money(
        conn,
        actor,
        production_code,
        code,
        kind="payment",
        amount_cents=amount_cents,
        paid_on=paid_on,
        method=method,
        reference=reference,
    )


def record_refund(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "bank_transfer",
    reference: str = "",
) -> dict[str, Any]:
    """Refund an overpayment or a cancelled contract's excess, bounded exactly."""
    return _record_money(
        conn,
        actor,
        production_code,
        code,
        kind="refund",
        amount_cents=amount_cents,
        paid_on=paid_on,
        method=method,
        reference=reference,
    )


def set_final_count(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    performance_id: int,
    seats: int,
) -> dict[str, Any]:
    """Report the group's final seat count for one performance."""
    with mutate(conn):
        contract = _contract_row(conn, production_code, code)
        if contract["status"] != "signed":
            raise StateError(
                f"contract {contract['code']} is {contract['status']};"
                " final counts belong to a signed contract",
                code="contract_not_signed",
            )
        bounded_int(seats, "seats", minimum=0, maximum=100_000)
        allocation = conn.execute(
            "SELECT * FROM group_contract_performances"
            " WHERE contract_id = ? AND performance_id = ?",
            (contract["id"], performance_id),
        ).fetchone()
        if allocation is None:
            raise NotFoundError(
                f"performance #{performance_id} has no allocation on"
                f" contract {contract['code']}",
                code="allocation_not_found",
            )
        if seats > int(allocation["seats_allocated"]):
            raise ConflictError(
                f"final count {seats} exceeds the {allocation['seats_allocated']}"
                " seats allocated; extra seats go through the box office",
                code="final_count_over_allocation",
            )
        conn.execute(
            "UPDATE group_contract_performances SET final_seats = ? WHERE id = ?",
            (seats, allocation["id"]),
        )
        audit.record(
            conn,
            actor,
            "group.final_count",
            "group_contract",
            int(contract["id"]),
            {"code": contract["code"], "performance": performance_id, "seats": seats},
        )
    return get_contract(conn, production_code, code)


def finalise_contract(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, *, finalised_on: str
) -> dict[str, Any]:
    """Lock the final count and price the bill, attrition floor included.

    Before the deadline every allocation needs a reported count; on
    or after it, unreported allocations count as taken in full.
    """
    with mutate(conn):
        contract = _contract_row(conn, production_code, code)
        if contract["status"] != "signed":
            raise StateError(
                f"contract {contract['code']} is {contract['status']};"
                " only a signed contract can finalise",
                code="bad_contract_transition",
            )
        finalised = parse_date(finalised_on, "finalised_on")
        deadline = parse_date(str(contract["final_count_deadline"]))
        allocations = _allocations(conn, int(contract["id"]))
        missing = [a for a in allocations if a["final_seats"] is None]
        if missing and finalised < deadline:
            raise StateError(
                f"{len(missing)} allocation(s) have no final count and the deadline"
                f" {deadline.isoformat()} has not passed",
                code="final_count_incomplete",
            )
        if missing:
            conn.execute(
                "UPDATE group_contract_performances SET final_seats = seats_allocated"
                " WHERE contract_id = ? AND final_seats IS NULL",
                (contract["id"],),
            )
        conn.execute(
            "UPDATE group_contracts SET status = 'finalised', finalised_on = ? WHERE id = ?",
            (finalised.isoformat(), contract["id"]),
        )
        audit.record(
            conn,
            actor,
            "group.contract_finalise",
            "group_contract",
            int(contract["id"]),
            {"code": contract["code"], "defaulted_allocations": len(missing)},
        )
    return get_contract(conn, production_code, code)


def settle_contract(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, *, settled_on: str
) -> dict[str, Any]:
    """Close a finalised contract once receipts match the bill to the cent."""
    with mutate(conn):
        contract = _contract_row(conn, production_code, code)
        if contract["status"] != "finalised":
            raise StateError(
                f"contract {contract['code']} is {contract['status']};"
                " only a finalised contract can settle",
                code="bad_contract_transition",
            )
        settled = parse_date(settled_on, "settled_on")
        view = _view(conn, contract, detail=False)
        if int(view["net_paid_cents"]) != int(view["amount_due_cents"] or 0):
            raise StateError(
                f"bill is {view['amount_due_cents']}c and {view['net_paid_cents']}c"
                " has been received; top up or refund before settling",
                code="settlement_balance",
            )
        conn.execute(
            "UPDATE group_contracts SET status = 'settled', settled_on = ? WHERE id = ?",
            (settled.isoformat(), contract["id"]),
        )
        audit.record(
            conn,
            actor,
            "group.contract_settle",
            "group_contract",
            int(contract["id"]),
            {"code": contract["code"], "amount_due_cents": view["amount_due_cents"]},
        )
    return get_contract(conn, production_code, code)


def cancel_contract(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, *, cancelled_on: str
) -> dict[str, Any]:
    """Cancel a draft free, or a signed contract on the tiered forfeit scale."""
    with mutate(conn):
        contract = _contract_row(conn, production_code, code)
        if contract["status"] not in ("draft", "signed"):
            raise StateError(
                f"contract {contract['code']} is {contract['status']}; it cannot cancel",
                code="bad_contract_transition",
            )
        cancelled = parse_date(cancelled_on, "cancelled_on")
        view = _view(conn, contract, detail=False)
        fee = 0
        if contract["status"] == "signed" and view["allocations"]:
            earliest = min(date.fromisoformat(str(a["curtain"])[:10]) for a in view["allocations"])
            fee = cancellation_fee_cents(
                contracted_total_cents=int(view["contracted_total_cents"]),
                deposit_due_cents=int(view["deposit_due_cents"]),
                days_before=(earliest - cancelled).days,
            )
        conn.execute(
            "UPDATE group_contracts SET status = 'cancelled', cancelled_on = ?,"
            " cancellation_fee_cents = ? WHERE id = ?",
            (cancelled.isoformat(), fee, contract["id"]),
        )
        audit.record(
            conn,
            actor,
            "group.contract_cancel",
            "group_contract",
            int(contract["id"]),
            {"code": contract["code"], "cancellation_fee_cents": fee},
        )
    return get_contract(conn, production_code, code)


# ------------------------------------------------------------------ reports


def deadlines(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 30
) -> list[dict[str, Any]]:
    """Contracts needing money or a final count soon, overdue first.

    Drafts appear while their deposit is unpaid (they cannot sign);
    signed contracts appear once their final-count deadline falls
    inside the window, and stay listed while it is overdue.
    """
    moment = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    horizon = moment + timedelta(days=within_days)
    rows = conn.execute(
        "SELECT gc.id FROM group_contracts gc"
        " WHERE gc.status IN ('draft', 'signed')"
        " ORDER BY gc.final_count_deadline, gc.code"
    ).fetchall()
    report: list[dict[str, Any]] = []
    for row in rows:
        full = conn.execute(
            "SELECT gc.*, pr.code AS production_code, tc.code AS ticket_class_code,"
            " tc.price_cents AS ticket_class_price_cents FROM group_contracts gc"
            " JOIN productions pr ON pr.id = gc.production_id"
            " JOIN ticket_classes tc ON tc.id = gc.ticket_class_id WHERE gc.id = ?",
            (row["id"],),
        ).fetchone()
        view = _view(conn, dict(full), detail=False)
        deadline = parse_date(str(view["final_count_deadline"]))
        deposit_outstanding = int(view["deposit_due_cents"]) - int(view["net_paid_cents"])
        reasons: list[str] = []
        if view["status"] == "draft" and deposit_outstanding > 0:
            reasons.append("deposit_unpaid")
        if view["status"] == "signed" and deadline <= horizon:
            reasons.append("final_count_overdue" if deadline < moment else "final_count_due")
            if int(view["balance_cents"]) > 0 and deadline < moment:
                reasons.append("balance_overdue")
        if not reasons:
            continue
        report.append(
            {
                "production_code": view["production_code"],
                "code": view["code"],
                "organisation": view["organisation"],
                "status": view["status"],
                "final_count_deadline": view["final_count_deadline"],
                "days_to_deadline": (deadline - moment).days,
                "deposit_due_cents": view["deposit_due_cents"],
                "deposit_outstanding_cents": max(0, deposit_outstanding),
                "balance_cents": view["balance_cents"],
                "reasons": reasons,
            }
        )
    report.sort(key=lambda item: (int(item["days_to_deadline"]), str(item["code"])))
    return report


def production_revenue(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Group-sales revenue for one production, by contract and in total."""
    contracts = list_contracts(conn, production_code)
    rows = [
        {
            "code": c["code"],
            "organisation": c["organisation"],
            "status": c["status"],
            "seats_contracted": c["seats_contracted"],
            "final_count": c["final_count"],
            "released_seats": c["released_seats"],
            "contracted_total_cents": c["contracted_total_cents"],
            "amount_due_cents": c["amount_due_cents"],
            "net_paid_cents": c["net_paid_cents"],
            "balance_cents": c["balance_cents"],
            "refund_due_cents": c["refund_due_cents"],
        }
        for c in contracts
    ]
    live = [c for c in contracts if c["status"] != "cancelled"]
    return {
        "production_code": production_code.upper(),
        "contracts": rows,
        "contract_count": len(contracts),
        "seats_contracted": sum(int(c["seats_contracted"]) for c in live),
        "seats_final": sum(int(c["final_count"] or 0) for c in live),
        "contracted_total_cents": sum(int(c["contracted_total_cents"]) for c in live),
        "billed_cents": sum(int(c["amount_due_cents"] or 0) for c in contracts),
        "collected_cents": sum(int(c["net_paid_cents"]) for c in contracts),
        "outstanding_cents": sum(int(c["balance_cents"]) for c in contracts),
        "refund_due_cents": sum(int(c["refund_due_cents"]) for c in contracts),
    }
