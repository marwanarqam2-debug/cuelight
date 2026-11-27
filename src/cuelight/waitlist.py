"""Ticket returns pool and waitlist allocation.

Sold-out nights still move: patrons hand tickets back and other
patrons queue for them. This module runs that exchange honestly:

* A **policy** per production sets how long an offer stays open and
  the handling fee (basis points) kept from a return's credit.
* A **return** takes one sold ticket back before curtain. The seat
  leaves the original order (refunded at the credit: price paid less
  the handling fee, exact to the cent) and enters the returns pool
  for its performance and ticket class, price snapshotted.
* A **waitlist entry** is a party queuing for a performance:
  party size, an optional per-ticket price cap, an accessibility
  need, and a priority tier (member, then subscriber, then public;
  first-come-first-served inside a tier).
* **Allocation** bundles pooled returns of one class into offers:
  exact party-size fit, every seat at or under the price cap,
  accessible seats reserved for parties that need them (and a party
  that needs one must get at least one). An offer expires after the
  policy window; declining or expiring re-queues the entry and the
  seats cascade to the next party — a party is never re-offered a
  seat it already declined or let expire.
* **Accepting** sells the offered seats through the ordinary
  box-office path at the class's current price, so every seat rule
  (section, accessibility, restricted view) is re-checked by the
  same code that sells at the counter. The offer keeps its snapshot
  total so any drift from the snapshot is visible, never hidden.

Reports cover queue depth by tier and class, pool state, offer
conversion, and offers about to expire.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, boxoffice, productions, records
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, require_not_none
from cuelight.validation import (
    apply_bp,
    bounded_int,
    clean_email,
    clean_text,
    format_datetime,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)
from cuelight.validation import (
    moment as _moment,
)

TIERS = ("member", "subscriber", "public")
TIER_RANK = {"member": 0, "subscriber": 1, "public": 2}
ENTRY_STATUSES = ("waiting", "offered", "fulfilled", "cancelled")
RETURN_STATUSES = ("pooled", "offered", "allocated", "withdrawn")
OFFER_STATUSES = ("offered", "accepted", "declined", "expired")
DEFAULT_OFFER_WINDOW_MINUTES = 120
MAX_CENTS = 100_000_000


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    return boxoffice.get_performance(conn, performance_id)


def _require_open(performance: dict[str, Any], moment: datetime) -> None:
    if performance["status"] not in ("scheduled", "on_sale"):
        raise StateError(
            f"performance #{performance['id']} is {performance['status']}",
            code="performance_not_open",
        )
    if moment >= parse_datetime(str(performance["starts_at"])):
        raise StateError(
            f"performance #{performance['id']} has already started",
            code="already_started",
        )


# --------------------------------------------------------------------- policy


def _policy_view(conn: sqlite3.Connection, production_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT w.*, pr.code AS production_code FROM waitlist_policies w"
        " JOIN productions pr ON pr.id = w.production_id"
        " WHERE w.production_id = ?",
        (production_id,),
    ).fetchone()
    return row_dict(row)


def get_policy(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Waitlist policy for a production (defaults until set)."""
    production = productions.get_production(conn, production_code)
    policy = _policy_view(conn, int(production["id"]))
    if policy is None:
        return {
            "id": None,
            "production_id": int(production["id"]),
            "production_code": production["code"],
            "offer_window_minutes": DEFAULT_OFFER_WINDOW_MINUTES,
            "return_fee_bp": 0,
            "is_default": True,
        }
    policy["is_default"] = False
    return policy


def set_policy(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    offer_window_minutes: int = DEFAULT_OFFER_WINDOW_MINUTES,
    return_fee_bp: int = 0,
) -> dict[str, Any]:
    """Set (or change) a production's offer window and return fee.

    Offers already made keep the expiry they were given; only new
    offers and new returns price from the new policy.
    """
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        bounded_int(offer_window_minutes, "offer_window_minutes", minimum=5, maximum=10_080)
        bounded_int(return_fee_bp, "return_fee_bp", minimum=0, maximum=5_000)
        conn.execute(
            "INSERT INTO waitlist_policies (production_id,"
            " offer_window_minutes, return_fee_bp) VALUES (?, ?, ?)"
            " ON CONFLICT (production_id) DO UPDATE SET"
            " offer_window_minutes = excluded.offer_window_minutes,"
            " return_fee_bp = excluded.return_fee_bp",
            (int(production["id"]), offer_window_minutes, return_fee_bp),
        )
        audit.record(
            conn,
            actor,
            "waitlist.policy_set",
            "waitlist_policy",
            int(production["id"]),
            {
                "production": production["code"],
                "offer_window_minutes": offer_window_minutes,
                "return_fee_bp": return_fee_bp,
            },
        )
    return get_policy(conn, production_code)


# -------------------------------------------------------------------- returns


def _return_view(conn: sqlite3.Connection, return_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, tc.code AS ticket_class_code,
               s.label AS seat_label, sec.code AS section_code,
               s.accessible AS seat_accessible,
               s.restricted_view AS seat_restricted_view,
               pf.starts_at AS performance_starts_at,
               pr.code AS production_code
          FROM ticket_returns r
          JOIN ticket_classes tc ON tc.id = r.ticket_class_id
          JOIN seats s ON s.id = r.seat_id
          JOIN seating_sections sec ON sec.id = s.section_id
          JOIN performances pf ON pf.id = r.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE r.id = ?
        """,
        (return_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"ticket return #{return_id} not found", code="return_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["seat_ref"] = f"{result['section_code']}:{result['seat_label']}"
    return result


def get_return(conn: sqlite3.Connection, return_id: int) -> dict[str, Any]:
    """Fetch one pooled return."""
    return _return_view(conn, return_id)


def return_ticket(
    conn: sqlite3.Connection,
    actor: str,
    ticket_id: int,
    *,
    now: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Take one sold ticket back into the returns pool.

    The original order is refunded the credit (price paid less the
    policy handling fee) and the seat is immediately offered to the
    waitlist by the allocation engine.
    """
    with mutate(conn):
        ticket_row = conn.execute(
            "SELECT t.*, o.status AS order_status FROM tickets t"
            " JOIN orders o ON o.id = t.order_id WHERE t.id = ?",
            (ticket_id,),
        ).fetchone()
        if ticket_row is None:
            raise NotFoundError(f"ticket #{ticket_id} not found", code="ticket_not_found")
        ticket = row_dict(ticket_row)
        ticket = require_not_none(ticket, "ticket")
        if ticket["status"] != "sold":
            raise StateError(
                f"ticket #{ticket_id} is {ticket['status']}; only a sold ticket can be returned",
                code="ticket_not_sold",
            )
        performance = _performance(conn, int(ticket["performance_id"]))
        moment = _moment(now)
        _require_open(performance, moment)
        policy = get_policy(conn, str(performance["production_code"]))
        paid = int(ticket["price_cents"]) - int(ticket["discount_cents"])
        fee = apply_bp(paid, int(policy["return_fee_bp"]))
        credit = paid - fee
        already = conn.execute(
            "SELECT id FROM ticket_returns WHERE source_ticket_id = ?", (ticket_id,)
        ).fetchone()
        if already is not None:
            raise ConflictError(
                f"ticket #{ticket_id} was already returned (#{already['id']})",
                code="already_returned",
            )
        conn.execute(
            "UPDATE tickets SET status = 'refunded', refunded_cents = ? WHERE id = ?",
            (credit, ticket_id),
        )
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM tickets WHERE order_id = ? AND status = 'sold'",
            (int(ticket["order_id"]),),
        ).fetchone()["n"]
        conn.execute(
            "UPDATE orders SET status = ?, refunded_cents = refunded_cents + ? WHERE id = ?",
            (
                "partially_refunded" if remaining else "refunded",
                credit,
                int(ticket["order_id"]),
            ),
        )
        cursor = conn.execute(
            "INSERT INTO ticket_returns (performance_id, ticket_class_id,"
            " seat_id, source_ticket_id, source_order_id, price_cents,"
            " credit_cents, returned_by, returned_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(ticket["performance_id"]),
                int(ticket["ticket_class_id"]),
                int(ticket["seat_id"]),
                ticket_id,
                int(ticket["order_id"]),
                paid,
                credit,
                actor,
                format_datetime(moment),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        return_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "waitlist.return",
            "ticket_return",
            return_id,
            {
                "performance": int(ticket["performance_id"]),
                "ticket": ticket_id,
                "price_cents": paid,
                "credit_cents": credit,
                "fee_cents": fee,
            },
        )
    result = _return_view(conn, return_id)
    result["offers_made"] = allocate(conn, actor, int(ticket["performance_id"]), now=now)
    return result


def withdraw_return(conn: sqlite3.Connection, actor: str, return_id: int) -> dict[str, Any]:
    """Pull a pooled return out of the pool back to general sale."""
    with mutate(conn):
        pooled = _return_view(conn, return_id)
        if pooled["status"] != "pooled":
            raise StateError(
                f"return #{return_id} is {pooled['status']}; only a pooled return can be withdrawn",
                code="return_not_pooled",
            )
        conn.execute("UPDATE ticket_returns SET status = 'withdrawn' WHERE id = ?", (return_id,))
        audit.record(
            conn,
            actor,
            "waitlist.return_withdraw",
            "ticket_return",
            return_id,
            {"seat": pooled["seat_ref"]},
        )
    return _return_view(conn, return_id)


def list_returns(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Returns, oldest first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, RETURN_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM ticket_returns {where} ORDER BY returned_at, id", params
    ).fetchall()
    return [_return_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- entries


def _entry_view(conn: sqlite3.Connection, entry_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT e.*, tc.code AS ticket_class_code,
               pf.starts_at AS performance_starts_at,
               pr.code AS production_code,
               (SELECT o.id FROM waitlist_offers o
                 WHERE o.entry_id = e.id AND o.status = 'offered')
                   AS live_offer_id
          FROM waitlist_entries e
          LEFT JOIN ticket_classes tc ON tc.id = e.ticket_class_id
          JOIN performances pf ON pf.id = e.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE e.id = ?
        """,
        (entry_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"waitlist entry #{entry_id} not found", code="entry_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_entry(conn: sqlite3.Connection, entry_id: int) -> dict[str, Any]:
    """Fetch one waitlist entry."""
    return _entry_view(conn, entry_id)


def join(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    patron_name: str,
    patron_email: str = "",
    ticket_class_code: str | None = None,
    party_size: int = 2,
    max_price_cents: int | None = None,
    needs_accessible: bool = False,
    tier: str = "public",
    joined_at: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Join the waitlist for a performance, then try allocation."""
    _choice(tier, TIERS, "tier")
    bounded_int(party_size, "party_size", minimum=1, maximum=20)
    if max_price_cents is not None:
        bounded_int(max_price_cents, "max_price", minimum=0, maximum=MAX_CENTS)
    with mutate(conn):
        performance = _performance(conn, performance_id)
        moment = _moment(joined_at, "joined_at")
        _require_open(performance, moment)
        ticket_class_id: int | None = None
        if ticket_class_code is not None:
            ticket_class = boxoffice.get_ticket_class(
                conn, str(performance["production_code"]), ticket_class_code
            )
            ticket_class_id = int(ticket_class["id"])
        email = clean_email(patron_email, "patron_email") if patron_email else ""
        if email:
            duplicate = conn.execute(
                "SELECT id FROM waitlist_entries WHERE performance_id = ?"
                " AND patron_email = ? AND status IN ('waiting', 'offered')"
                " AND ticket_class_id IS ?",
                (performance_id, email, ticket_class_id),
            ).fetchone()
            if duplicate is not None:
                raise ConflictError(
                    f"{email} already queues for this performance" f" (entry #{duplicate['id']})",
                    code="already_waiting",
                )
        cursor = conn.execute(
            "INSERT INTO waitlist_entries (performance_id, ticket_class_id,"
            " patron_name, patron_email, party_size, max_price_cents,"
            " needs_accessible, tier, joined_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                ticket_class_id,
                clean_text(patron_name, "patron_name"),
                email,
                party_size,
                max_price_cents,
                int(needs_accessible),
                tier,
                format_datetime(moment),
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        entry_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "waitlist.join",
            "waitlist_entry",
            entry_id,
            {
                "performance": performance_id,
                "party_size": party_size,
                "tier": tier,
                "needs_accessible": needs_accessible,
            },
        )
    result = _entry_view(conn, entry_id)
    result["offers_made"] = allocate(conn, actor, performance_id, now=joined_at)
    return _entry_view(conn, entry_id) | {"offers_made": result["offers_made"]}


def cancel_entry(conn: sqlite3.Connection, actor: str, entry_id: int) -> dict[str, Any]:
    """Leave the waitlist; an entry holding an offer must decline it."""
    with mutate(conn):
        entry = _entry_view(conn, entry_id)
        if entry["status"] == "offered":
            raise StateError(
                "entry holds a live offer; decline the offer first", code="entry_offered"
            )
        if entry["status"] != "waiting":
            raise StateError(f"entry #{entry_id} is {entry['status']}", code="entry_final")
        conn.execute("UPDATE waitlist_entries SET status = 'cancelled' WHERE id = ?", (entry_id,))
        audit.record(conn, actor, "waitlist.cancel", "waitlist_entry", entry_id, {})
    return _entry_view(conn, entry_id)


def list_entries(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
    tier: str | None = None,
) -> list[dict[str, Any]]:
    """Entries in queue order (tier, then joined), optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("e.performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("e.status = ?")
        params.append(_choice(status, ENTRY_STATUSES, "status"))
    if tier is not None:
        clauses.append("e.tier = ?")
        params.append(_choice(tier, TIERS, "tier"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT e.id FROM waitlist_entries e {where}"
        " ORDER BY CASE e.tier WHEN 'member' THEN 0"
        " WHEN 'subscriber' THEN 1 ELSE 2 END, e.joined_at, e.id",
        params,
    ).fetchall()
    return [_entry_view(conn, int(row["id"])) for row in rows]


# --------------------------------------------------------------------- offers


def _offer_view(conn: sqlite3.Connection, offer_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT o.*, e.patron_name, e.patron_email, e.party_size, e.tier,
               tc.code AS ticket_class_code,
               pf.starts_at AS performance_starts_at,
               pr.code AS production_code
          FROM waitlist_offers o
          JOIN waitlist_entries e ON e.id = o.entry_id
          JOIN ticket_classes tc ON tc.id = o.ticket_class_id
          JOIN performances pf ON pf.id = o.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE o.id = ?
        """,
        (offer_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"waitlist offer #{offer_id} not found", code="offer_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["returns"] = [
        _return_view(conn, int(r["return_id"]))
        for r in conn.execute(
            "SELECT return_id FROM waitlist_offer_returns" " WHERE offer_id = ? ORDER BY return_id",
            (offer_id,),
        ).fetchall()
    ]
    result["seat_refs"] = [r["seat_ref"] for r in result["returns"]]
    return result


def get_offer(conn: sqlite3.Connection, offer_id: int) -> dict[str, Any]:
    """Fetch one offer with its seats."""
    return _offer_view(conn, offer_id)


def list_offers(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Offers, soonest expiry first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, OFFER_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM waitlist_offers {where} ORDER BY expires_at, id", params
    ).fetchall()
    return [_offer_view(conn, int(row["id"])) for row in rows]


def _bundle_for(
    conn: sqlite3.Connection, entry: dict[str, Any]
) -> tuple[int, list[dict[str, Any]]] | None:
    """Pooled returns that exactly fit an entry, or None.

    One ticket class per bundle (a sale is one class), every seat at
    or under the price cap, accessible seats only for parties that
    need them, and never a seat this entry already passed on.
    """
    rows = rows_list(
        conn.execute(
            """
            SELECT r.*, s.accessible AS seat_accessible
              FROM ticket_returns r JOIN seats s ON s.id = r.seat_id
             WHERE r.performance_id = ? AND r.status = 'pooled'
               AND NOT EXISTS (
                   SELECT 1 FROM waitlist_offer_returns wor
                   JOIN waitlist_offers wo ON wo.id = wor.offer_id
                    WHERE wor.return_id = r.id AND wo.entry_id = ?
                      AND wo.status IN ('declined', 'expired'))
             ORDER BY r.returned_at, r.id
            """,
            (int(entry["performance_id"]), int(entry["id"])),
        ).fetchall()
    )
    party = int(entry["party_size"])
    cap = entry["max_price_cents"]
    by_class: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        if entry["ticket_class_id"] is not None and int(row["ticket_class_id"]) != int(
            entry["ticket_class_id"]
        ):
            continue
        if cap is not None and int(row["price_cents"]) > int(cap):
            continue
        if row["seat_accessible"] and not entry["needs_accessible"]:
            continue
        by_class.setdefault(int(row["ticket_class_id"]), []).append(row)
    for class_id in sorted(by_class):
        pool = by_class[class_id]
        if len(pool) < party:
            continue
        if entry["needs_accessible"]:
            accessible = [r for r in pool if r["seat_accessible"]]
            if not accessible:
                continue
            rest = [r for r in pool if not r["seat_accessible"]]
            bundle = [accessible[0], *rest[: party - 1]]
            if len(bundle) < party:  # more accessible seats than needed
                bundle += [r for r in accessible[1:] if r not in bundle]
                bundle = bundle[:party]
        else:
            bundle = pool[:party]
        if len(bundle) == party:
            return class_id, bundle
    return None


def _allocate(conn: sqlite3.Connection, actor: str, performance_id: int, moment: datetime) -> int:
    """Make every offer the pool currently supports; inside mutate."""
    performance = _performance(conn, performance_id)
    if performance["status"] not in ("scheduled", "on_sale"):
        return 0
    if moment >= parse_datetime(str(performance["starts_at"])):
        return 0
    policy = get_policy(conn, str(performance["production_code"]))
    window = int(policy["offer_window_minutes"])
    made = 0
    waiting = rows_list(
        conn.execute(
            "SELECT * FROM waitlist_entries WHERE performance_id = ?"
            " AND status = 'waiting'"
            " ORDER BY CASE tier WHEN 'member' THEN 0"
            " WHEN 'subscriber' THEN 1 ELSE 2 END, joined_at, id",
            (performance_id,),
        ).fetchall()
    )
    for entry in waiting:
        found = _bundle_for(conn, entry)
        if found is None:
            continue
        class_id, bundle = found
        total = sum(int(r["price_cents"]) for r in bundle)
        expires = moment + timedelta(minutes=window)
        cursor = conn.execute(
            "INSERT INTO waitlist_offers (entry_id, performance_id,"
            " ticket_class_id, total_cents, offered_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(entry["id"]),
                performance_id,
                class_id,
                total,
                format_datetime(moment),
                format_datetime(expires),
            ),
        )
        offer_id = int(cursor.lastrowid or 0)
        for pooled in bundle:
            conn.execute(
                "INSERT INTO waitlist_offer_returns (offer_id, return_id) VALUES (?, ?)",
                (offer_id, int(pooled["id"])),
            )
            conn.execute(
                "UPDATE ticket_returns SET status = 'offered' WHERE id = ?",
                (int(pooled["id"]),),
            )
        conn.execute(
            "UPDATE waitlist_entries SET status = 'offered' WHERE id = ?",
            (int(entry["id"]),),
        )
        audit.record(
            conn,
            actor,
            "waitlist.offer",
            "waitlist_offer",
            offer_id,
            {
                "entry": int(entry["id"]),
                "returns": [int(r["id"]) for r in bundle],
                "total_cents": total,
                "expires_at": format_datetime(expires),
            },
        )
        made += 1
    return made


def allocate(
    conn: sqlite3.Connection, actor: str, performance_id: int, *, now: str | None = None
) -> int:
    """Run the allocation engine for one performance; offers made."""
    with mutate(conn):
        _performance(conn, performance_id)
        moment = _moment(now)
        return _allocate(conn, actor, performance_id, moment)


def _release_offer(
    conn: sqlite3.Connection, actor: str, offer: dict[str, Any], status: str, moment: datetime
) -> None:
    """Decline/expire an offer inside mutate: seats pool, entry re-queues."""
    conn.execute(
        "UPDATE waitlist_offers SET status = ?, responded_at = ? WHERE id = ?",
        (status, format_datetime(moment), int(offer["id"])),
    )
    conn.execute(
        "UPDATE ticket_returns SET status = 'pooled' WHERE id IN"
        " (SELECT return_id FROM waitlist_offer_returns WHERE offer_id = ?)"
        " AND status = 'offered'",
        (int(offer["id"]),),
    )
    counter = records.require_identifier(
        "declines" if status == "declined" else "expiries",
        frozenset({"declines", "expiries"}),
        "column",
    )
    conn.execute(
        f"UPDATE waitlist_entries SET status = 'waiting',"
        f" {counter} = {counter} + 1 WHERE id = ?",
        (int(offer["entry_id"]),),
    )
    audit.record(
        conn,
        actor,
        f"waitlist.offer_{status}",
        "waitlist_offer",
        int(offer["id"]),
        {"entry": int(offer["entry_id"])},
    )


def decline_offer(
    conn: sqlite3.Connection, actor: str, offer_id: int, *, now: str | None = None
) -> dict[str, Any]:
    """Decline a live offer; the seats cascade to the next party."""
    with mutate(conn):
        offer = _offer_view(conn, offer_id)
        if offer["status"] != "offered":
            raise StateError(f"offer #{offer_id} is {offer['status']}", code="offer_final")
        moment = _moment(now)
        _release_offer(conn, actor, offer, "declined", moment)
        made = _allocate(conn, actor, int(offer["performance_id"]), moment)
    result = _offer_view(conn, offer_id)
    result["offers_made"] = made
    return result


def expire_offers(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Expire every offer past its window, cascading seats onwards."""
    moment = _moment(now)
    clauses = ["status = 'offered'", "expires_at <= ?"]
    params: list[Any] = [format_datetime(moment)]
    with mutate(conn):
        if performance_id is not None:
            _performance(conn, performance_id)
            clauses.append("performance_id = ?")
            params.append(performance_id)
        rows = conn.execute(
            f"SELECT id, performance_id FROM waitlist_offers"
            f" WHERE {' AND '.join(clauses)} ORDER BY expires_at, id",
            params,
        ).fetchall()
        expired: list[int] = []
        made = 0
        performances: set[int] = set()
        for row in rows:
            offer = _offer_view(conn, int(row["id"]))
            _release_offer(conn, actor, offer, "expired", moment)
            expired.append(int(row["id"]))
            performances.add(int(row["performance_id"]))
        for perf_id in sorted(performances):
            made += _allocate(conn, actor, perf_id, moment)
    return {"expired_offer_ids": expired, "expired": len(expired), "offers_made": made}


def accept_offer(
    conn: sqlite3.Connection,
    actor: str,
    offer_id: int,
    *,
    now: str | None = None,
    fee_cents: int = 0,
) -> dict[str, Any]:
    """Accept a live offer, selling its seats through the box office.

    An offer past its window is expired (and cascaded) instead of
    sold. The sale prices at the ticket class's current price; the
    offer's snapshot total stays on record beside the order total.
    """
    offer = _offer_view(conn, offer_id)
    if offer["status"] != "offered":
        raise StateError(f"offer #{offer_id} is {offer['status']}", code="offer_final")
    moment = _moment(now)
    if moment >= parse_datetime(str(offer["expires_at"])):
        expire_offers(conn, actor, performance_id=int(offer["performance_id"]), now=now)
        raise StateError(
            f"offer #{offer_id} expired at {offer['expires_at']}", code="offer_expired"
        )
    entry = _entry_view(conn, int(offer["entry_id"]))
    order = boxoffice.sell(
        conn,
        actor,
        performance_id=int(offer["performance_id"]),
        ticket_class_code=str(offer["ticket_class_code"]),
        seat_refs=tuple(offer["seat_refs"]),
        buyer_name=str(entry["patron_name"]),
        buyer_email=str(entry["patron_email"]),
        fee_cents=fee_cents,
        accessible_confirmed=bool(entry["needs_accessible"]),
        restricted_ack=any(r["seat_restricted_view"] for r in offer["returns"]),
        now=now,
    )
    with mutate(conn):
        # The sale above committed in the box office's own
        # transaction; this acceptance is a compare-and-swap so an
        # offer settled by another writer in between is refused
        # here instead of silently overwritten.
        cursor = conn.execute(
            "UPDATE waitlist_offers SET status = 'accepted',"
            " responded_at = ?, order_id = ? WHERE id = ? AND status = 'offered'",
            (format_datetime(moment), int(order["id"]), offer_id),
        )
        if cursor.rowcount == 0:
            current = _offer_view(conn, offer_id)
            raise StateError(f"offer #{offer_id} is {current['status']}", code="offer_final")
        conn.execute(
            "UPDATE ticket_returns SET status = 'allocated' WHERE id IN"
            " (SELECT return_id FROM waitlist_offer_returns WHERE offer_id = ?)",
            (offer_id,),
        )
        conn.execute(
            "UPDATE waitlist_entries SET status = 'fulfilled' WHERE id = ?",
            (int(offer["entry_id"]),),
        )
        audit.record(
            conn,
            actor,
            "waitlist.offer_accepted",
            "waitlist_offer",
            offer_id,
            {
                "entry": int(offer["entry_id"]),
                "order": int(order["id"]),
                "snapshot_total_cents": int(offer["total_cents"]),
                "order_total_cents": int(order["total_cents"]),
            },
        )
    result = _offer_view(conn, offer_id)
    result["order"] = order
    result["price_drift_cents"] = int(order["total_cents"]) - fee_cents - int(offer["total_cents"])
    return result


# -------------------------------------------------------------------- reports


def depth_report(
    conn: sqlite3.Connection,
    performance_id: int,
    *,
    now: str | None = None,
    expiring_within_minutes: int = 60,
) -> dict[str, Any]:
    """Queue depth, pool state, conversion and expiring offers."""
    performance = _performance(conn, performance_id)
    bounded_int(expiring_within_minutes, "expiring_within_minutes", minimum=0, maximum=10_080)
    moment = _moment(now)
    entries = list_entries(conn, performance_id=performance_id)
    waiting = [e for e in entries if e["status"] in ("waiting", "offered")]
    by_tier: dict[str, dict[str, int]] = {tier: {"entries": 0, "seats": 0} for tier in TIERS}
    by_class: dict[str, dict[str, int]] = {}
    for entry in waiting:
        bucket = by_tier[str(entry["tier"])]
        bucket["entries"] += 1
        bucket["seats"] += int(entry["party_size"])
        key = str(entry["ticket_class_code"] or "ANY")
        class_bucket = by_class.setdefault(key, {"entries": 0, "seats": 0})
        class_bucket["entries"] += 1
        class_bucket["seats"] += int(entry["party_size"])
    returns = list_returns(conn, performance_id=performance_id)
    pool = {status: 0 for status in RETURN_STATUSES}
    for pooled in returns:
        pool[str(pooled["status"])] += 1
    offers = list_offers(conn, performance_id=performance_id)
    decided = [o for o in offers if o["status"] in ("accepted", "declined", "expired")]
    accepted = [o for o in offers if o["status"] == "accepted"]
    horizon = moment + timedelta(minutes=expiring_within_minutes)
    expiring = [
        o
        for o in offers
        if o["status"] == "offered" and moment <= parse_datetime(str(o["expires_at"])) <= horizon
    ]
    overdue = [
        o
        for o in offers
        if o["status"] == "offered" and parse_datetime(str(o["expires_at"])) <= moment
    ]
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "waiting_entries": len(waiting),
        "waiting_seats": sum(int(e["party_size"]) for e in waiting),
        "by_tier": by_tier,
        "by_class": by_class,
        "pool": pool,
        "pool_value_cents": sum(int(r["price_cents"]) for r in returns if r["status"] == "pooled"),
        "credits_cents": sum(int(r["credit_cents"]) for r in returns),
        "fees_kept_cents": sum(int(r["price_cents"]) - int(r["credit_cents"]) for r in returns),
        "offers_made": len(offers),
        "offers_accepted": len(accepted),
        "offers_declined": sum(1 for o in offers if o["status"] == "declined"),
        "offers_expired": sum(1 for o in offers if o["status"] == "expired"),
        "conversion_bp": (len(accepted) * 10_000 // len(decided)) if decided else None,
        "expiring_offers": expiring,
        "overdue_offers": overdue,
        "entries": entries,
    }
