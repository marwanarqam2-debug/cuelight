"""Performances, ticket classes, holds, sales, refunds and exchanges.

The box office sells physical seats for one performance at a time:

* A **performance** puts a production on a stage at a datetime. Its
  capacity is snapshotted from the stage's sellable seats, and its
  running window (advertised runtime plus 20 minutes per interval, or
  150 minutes when no runtime is advertised) cannot overlap another
  performance or a rehearsal on the same stage. Lifecycle:
  ``scheduled -> on_sale -> performed``, with ``postponed`` (then
  rescheduled) and ``cancelled`` exits. Cancelling refunds every sold
  ticket in full and voids holds.
* A **ticket class** prices a production (standard, concession, comp,
  ...), may be restricted to one seating section, and may cap how many
  one order can take.
* **Holds** reserve seats until an expiry; expired holds are released
  lazily before any sale and by an explicit sweep, and a partial
  unique index guarantees a seat is never held/sold twice for one
  performance even if a check is missed.
* **Sales** are seat-level orders. Group orders of 10+ get 10% off,
  20+ get 15% (per-ticket, rounded half up). Companion seats require
  an accessible seat in the same order; accessible and restricted-view
  seats require explicit acknowledgement. Money is integer cents:
  ``total = subtotal - discount + fee``.
* **Refunds** follow a time-to-curtain policy: 72h+ full, 24-72h 75%,
  inside 24h refused unless an override rate is given. The booking fee
  is retained. **Exchanges** move a whole order to another performance
  of the same production and settle the price difference.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, diary, pricing, productions, venues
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
    format_datetime,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)
from cuelight.validation import (
    moment as _moment,
)

PERFORMANCE_KINDS = (
    "preview",
    "regular",
    "matinee",
    "opening",
    "press",
    "charity",
    "relaxed",
)
PERFORMANCE_STATUSES = ("scheduled", "on_sale", "performed", "cancelled", "postponed")
PERFORMANCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("on_sale", "postponed", "cancelled"),
    "on_sale": ("performed", "postponed", "cancelled"),
    "postponed": ("cancelled",),
    "performed": (),
    "cancelled": (),
}
ORDER_CHANNELS = ("box_office", "online", "phone", "group", "comp")
GROUP_TIERS = ((20, 1500), (10, 1000))  # (min tickets, discount bp)
DEFAULT_RUNTIME_MINUTES = 150
INTERVAL_MINUTES = 20


def group_discount_bp(ticket_count: int) -> int:
    """Group discount rate for an order size, in basis points."""
    for minimum, bp in GROUP_TIERS:
        if ticket_count >= minimum:
            return bp
    return 0


# ------------------------------------------------------------ performances


def performance_minutes(production: dict[str, Any]) -> int:
    """Running window of a performance, intervals included."""
    runtime = int(production["runtime_minutes"]) or DEFAULT_RUNTIME_MINUTES
    return runtime + int(production["intervals"]) * INTERVAL_MINUTES


def _performance_view(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT pf.*, pr.code AS production_code, pr.title AS production_title,
               pr.runtime_minutes, pr.intervals,
               st.code AS stage_code, v.code AS venue_code
          FROM performances pf
          JOIN productions pr ON pr.id = pf.production_id
          JOIN stages st ON st.id = pf.stage_id
          JOIN venues v ON v.id = st.venue_id
         WHERE pf.id = ?
        """,
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    start = parse_datetime(str(result["starts_at"]))
    minutes = performance_minutes(result)
    result["ends_at"] = format_datetime(start + timedelta(minutes=minutes))
    result["doors_at"] = format_datetime(
        start - timedelta(minutes=int(result["doors_minutes_before"]))
    )
    return result


def get_performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Fetch one performance with production/stage codes resolved."""
    return _performance_view(conn, performance_id)


def _check_stage_window(
    conn: sqlite3.Connection,
    *,
    stage_id: int,
    stage_code: str,
    production_id: int,
    start: datetime,
    end: datetime,
    exclude_performance: int | None = None,
) -> None:
    # A performance window is at most 24h runtime + 5 intervals
    # (bounded at production creation), so nothing starting more
    # than two days before the window can overlap it; the lower
    # bound keeps this an indexed range scan, not a stage history
    # scan filtered in Python.
    query = (
        "SELECT pf.id, pf.starts_at, pr.code AS production_code, pr.runtime_minutes,"
        " pr.intervals FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id"
        " WHERE pf.stage_id = ? AND pf.status NOT IN ('cancelled', 'postponed')"
        " AND pf.starts_at < ? AND pf.starts_at > ?"
    )
    params: list[Any] = [stage_id, format_datetime(end), format_datetime(start - timedelta(days=2))]
    if exclude_performance is not None:
        query += " AND pf.id != ?"
        params.append(exclude_performance)
    for other in conn.execute(query, params).fetchall():
        other_start = parse_datetime(str(other["starts_at"]))
        other_end = other_start + timedelta(minutes=performance_minutes(dict(other)))
        if start < other_end and other_start < end:
            raise ConflictError(
                f"stage {stage_code} already hosts {other['production_code']} performance"
                f" #{other['id']} at {other['starts_at']}",
                code="stage_double_booked",
            )
    rehearsal = conn.execute(
        "SELECT h.id, h.starts_at, h.ends_at, pr.code AS production_code"
        " FROM rehearsals h JOIN productions pr ON pr.id = h.production_id"
        " WHERE h.stage_id = ? AND h.status != 'cancelled'"
        " AND h.starts_at < ? AND h.ends_at > ? ORDER BY h.starts_at LIMIT 1",
        (stage_id, format_datetime(end), format_datetime(start)),
    ).fetchone()
    if rehearsal is not None:
        raise ConflictError(
            f"stage {stage_code} has {rehearsal['production_code']} rehearsal"
            f" #{rehearsal['id']} ({rehearsal['starts_at']} to {rehearsal['ends_at']})",
            code="stage_double_booked",
        )
    diary.check_stage_free(
        conn,
        stage_id=stage_id,
        stage_code=stage_code,
        production_id=production_id,
        start=start,
        end=end,
    )


def add_performance(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    venue_code: str,
    stage_code: str,
    starts_at: str,
    kind: str = "regular",
    doors_minutes_before: int = 45,
    notes: str = "",
) -> dict[str, Any]:
    """Schedule one performance; capacity snapshots the sellable seats."""
    _choice(kind, PERFORMANCE_KINDS, "kind")
    bounded_int(doors_minutes_before, "doors_minutes_before", minimum=0, maximum=24 * 60)
    start = parse_datetime(starts_at, "starts_at")
    with mutate(conn):
        # Guard reads and the capacity snapshot happen inside the
        # write transaction (BEGIN IMMEDIATE serialises writers),
        # so the state checked is the state the insert commits
        # against -- no TOCTOU window between check and insert.
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        if production["status"] == "proposed":
            raise StateError(
                f"production {production['code']} is still proposed; approve it first",
                code="production_not_approved",
            )
        if kind == "preview" and production["status"] not in ("tech", "previews", "running"):
            raise StateError(
                "a preview needs the production in tech, previews or running"
                f" (it is {production['status']})",
                code="production_not_in_tech",
            )
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        stage = venues.get_stage(conn, venue_code, stage_code)
        if stage["status"] != "active":
            raise StateError(f"stage {stage['code']} is {stage['status']}", code="stage_not_active")
        capacity = venues.stage_seat_count(conn, int(stage["id"]))
        end = start + timedelta(minutes=performance_minutes(production))
        duplicate = conn.execute(
            "SELECT id FROM performances WHERE production_id = ? AND starts_at = ?",
            (production["id"], format_datetime(start)),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"{production['code']} already has a performance at {format_datetime(start)}",
                code="performance_exists",
            )
        _check_stage_window(
            conn,
            stage_id=int(stage["id"]),
            stage_code=str(stage["code"]),
            production_id=int(production["id"]),
            start=start,
            end=end,
        )
        cursor = conn.execute(
            "INSERT INTO performances (production_id, stage_id, starts_at,"
            " doors_minutes_before, kind, capacity, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                stage["id"],
                format_datetime(start),
                doors_minutes_before,
                kind,
                capacity,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        performance_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "performance.add",
            "performance",
            performance_id,
            {
                "production": production["code"],
                "starts_at": format_datetime(start),
                "kind": kind,
                "capacity": capacity,
            },
        )
    return _performance_view(conn, performance_id)


def set_performance_status(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    status: str,
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Move a performance through its lifecycle.

    Going on sale requires an active ticket class and sellable seats.
    Cancelling refunds sold tickets in full (fee included, since the
    house cancelled) and voids holds. Marking performed requires the
    curtain time to have passed.
    """
    _choice(status, PERFORMANCE_STATUSES, "status")
    with mutate(conn):
        performance = _performance_view(conn, performance_id)
        allowed = PERFORMANCE_TRANSITIONS[str(performance["status"])]
        if status not in allowed:
            raise StateError(
                f"performance #{performance_id} cannot move from {performance['status']}"
                f" to {status}"
                + (f" (allowed: {', '.join(allowed)})" if allowed else " (terminal)"),
                code="bad_transition",
            )
        moment = _moment(now)
        refunded_total = 0
        if status == "on_sale":
            classes = conn.execute(
                "SELECT COUNT(*) AS n FROM ticket_classes WHERE production_id = ?"
                " AND status = 'active'",
                (performance["production_id"],),
            ).fetchone()["n"]
            if not classes:
                raise StateError(
                    "add an active ticket class before going on sale", code="no_ticket_classes"
                )
            if not int(performance["capacity"]):
                raise StateError("the stage has no sellable seats", code="no_capacity")
        if status == "performed" and moment < parse_datetime(str(performance["starts_at"])):
            raise StateError(
                f"performance #{performance_id} has not started yet"
                f" (curtain {performance['starts_at']})",
                code="not_started",
            )
        if status == "cancelled":
            refunded_total = cancel_performance_tickets(conn, performance_id)
        conn.execute("UPDATE performances SET status = ? WHERE id = ?", (status, performance_id))
        audit.record(
            conn,
            actor,
            "performance.status",
            "performance",
            performance_id,
            {
                "from": performance["status"],
                "to": status,
                "refunded_cents": refunded_total,
            },
        )
    result = _performance_view(conn, performance_id)
    result["refunded_cents"] = refunded_total
    return result


def cancel_performance_tickets(conn: sqlite3.Connection, performance_id: int) -> int:
    """Refund a cancelled performance's tickets in full; return cents.

    The shared cancellation primitive for every path that cancels a
    performance (the box-office lifecycle and the weather decision
    alike): sold tickets refund price less discount, holds void, open
    orders cancel, and completed orders refund with the booking fee
    returned once, because the house cancelled. The caller owns the
    surrounding transaction (``db.mutate``), the performance's own
    status change, and the audit row; this function only settles the
    orders and tickets.
    """
    total = 0
    orders = rows_list(
        conn.execute(
            "SELECT * FROM orders WHERE performance_id = ?"
            " AND status IN ('open', 'completed', 'partially_refunded')",
            (performance_id,),
        ).fetchall()
    )
    for order in orders:
        tickets = rows_list(
            conn.execute(
                "SELECT * FROM tickets WHERE order_id = ? AND status IN ('held', 'sold')",
                (order["id"],),
            ).fetchall()
        )
        order_refund = 0
        for ticket in tickets:
            if ticket["status"] == "sold":
                amount = int(ticket["price_cents"]) - int(ticket["discount_cents"])
                order_refund += amount
                conn.execute(
                    "UPDATE tickets SET status = 'refunded', refunded_cents = ? WHERE id = ?",
                    (amount, ticket["id"]),
                )
            else:
                conn.execute("UPDATE tickets SET status = 'void' WHERE id = ?", (ticket["id"],))
        if order["status"] == "open":
            conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order["id"],))
        else:
            # The house cancelled: the booking fee comes back too, once.
            order_refund += int(order["fee_cents"])
            conn.execute(
                "UPDATE orders SET status = 'refunded',"
                " refunded_cents = refunded_cents + ? WHERE id = ?",
                (order_refund, order["id"]),
            )
        total += order_refund
    return total


def reschedule_performance(
    conn: sqlite3.Connection, actor: str, performance_id: int, *, starts_at: str
) -> dict[str, Any]:
    """Move a scheduled/on-sale/postponed performance to a new curtain.

    Tickets and holds travel with it. A postponed performance returns
    to on sale if it has sold tickets, otherwise to scheduled.
    """
    with mutate(conn):
        performance = _performance_view(conn, performance_id)
        if performance["status"] not in ("scheduled", "on_sale", "postponed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']} and cannot move",
                code="performance_final",
            )
        start = parse_datetime(starts_at, "starts_at")
        if (
            format_datetime(start) == performance["starts_at"]
            and performance["status"] != "postponed"
        ):
            raise StateError(f"performance #{performance_id} already starts then", code="no_change")
        end = start + timedelta(minutes=performance_minutes(performance))
        new_status = str(performance["status"])
        duplicate = conn.execute(
            "SELECT id FROM performances WHERE production_id = ? AND starts_at = ? AND id != ?",
            (performance["production_id"], format_datetime(start), performance_id),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"{performance['production_code']} already has a performance"
                f" at {format_datetime(start)}",
                code="performance_exists",
            )
        _check_stage_window(
            conn,
            stage_id=int(performance["stage_id"]),
            stage_code=str(performance["stage_code"]),
            production_id=int(performance["production_id"]),
            start=start,
            end=end,
            exclude_performance=performance_id,
        )
        if new_status == "postponed":
            sold = conn.execute(
                "SELECT COUNT(*) AS n FROM tickets WHERE performance_id = ?" " AND status = 'sold'",
                (performance_id,),
            ).fetchone()["n"]
            new_status = "on_sale" if sold else "scheduled"
        conn.execute(
            "UPDATE performances SET starts_at = ?, status = ? WHERE id = ?",
            (format_datetime(start), new_status, performance_id),
        )
        audit.record(
            conn,
            actor,
            "performance.reschedule",
            "performance",
            performance_id,
            {"from": performance["starts_at"], "to": format_datetime(start)},
        )
    return _performance_view(conn, performance_id)


def list_performances(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    from_at: str | None = None,
    to_at: str | None = None,
) -> list[dict[str, Any]]:
    """List performances with sold counts, optionally filtered."""
    if status is not None:
        _choice(status, PERFORMANCE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("pf.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("pf.status = ?")
        params.append(status)
    if from_at is not None:
        clauses.append("pf.starts_at >= ?")
        params.append(format_datetime(parse_datetime(from_at, "from")))
    if to_at is not None:
        clauses.append("pf.starts_at < ?")
        params.append(format_datetime(parse_datetime(to_at, "to")))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT pf.*, pr.code AS production_code, st.code AS stage_code,
               (SELECT COUNT(*) FROM tickets t WHERE t.performance_id = pf.id
                 AND t.status = 'sold') AS sold,
               (SELECT COUNT(*) FROM tickets t WHERE t.performance_id = pf.id
                 AND t.status = 'held') AS held
          FROM performances pf
          JOIN productions pr ON pr.id = pf.production_id
          JOIN stages st ON st.id = pf.stage_id
          {where}
         ORDER BY pf.starts_at, pf.id
        """,
        params,
    ).fetchall()
    return rows_list(rows)


# ----------------------------------------------------------- ticket classes


def add_ticket_class(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    code: str,
    name: str,
    price_cents: int,
    venue_code: str | None = None,
    stage_code: str | None = None,
    section_code: str | None = None,
    max_per_order: int = 0,
) -> dict[str, Any]:
    """Price one ticket class for a production, optionally per section."""
    bounded_int(price_cents, "price", minimum=0, maximum=100_000_000)
    bounded_int(max_per_order, "max_per_order", minimum=0, maximum=10_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        class_code = clean_code(code, "ticket class code")
        section_id: int | None = None
        if section_code is not None:
            if not venue_code or not stage_code:
                raise ValidationError(
                    "a section restriction needs the venue and stage too",
                    code="section_scope",
                )
            section_id = int(venues.get_section(conn, venue_code, stage_code, section_code)["id"])
        existing = conn.execute(
            "SELECT id FROM ticket_classes WHERE production_id = ? AND code = ?",
            (production["id"], class_code),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"ticket class {class_code} already exists for {production['code']}",
                code="ticket_class_exists",
            )
        cursor = conn.execute(
            "INSERT INTO ticket_classes (production_id, code, name, price_cents,"
            " section_id, max_per_order) VALUES (?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                class_code,
                clean_text(name, "name"),
                price_cents,
                section_id,
                max_per_order,
            ),
        )
        class_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "ticket_class.add",
            "ticket_class",
            class_id,
            {"production": production["code"], "code": class_code, "price_cents": price_cents},
        )
    return get_ticket_class(conn, production_code, class_code)


def get_ticket_class(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """Fetch one ticket class of a production."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT tc.*, sec.code AS section_code FROM ticket_classes tc"
        " LEFT JOIN seating_sections sec ON sec.id = tc.section_id"
        " WHERE tc.production_id = ? AND tc.code = ?",
        (production["id"], clean_code(code, "ticket class code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"ticket class {code} not found for {production['code']}",
            code="ticket_class_not_found",
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["production_code"] = production["code"]
    return result


def set_ticket_class_status(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, status: str
) -> dict[str, Any]:
    """Retire or reactivate a ticket class; sold tickets keep their price."""
    _choice(status, ("active", "retired"), "status")
    with mutate(conn):
        ticket_class = get_ticket_class(conn, production_code, code)
        if ticket_class["status"] == status:
            raise StateError(
                f"ticket class {ticket_class['code']} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE ticket_classes SET status = ? WHERE id = ?", (status, ticket_class["id"])
        )
        audit.record(
            conn,
            actor,
            "ticket_class.status",
            "ticket_class",
            int(ticket_class["id"]),
            {"from": ticket_class["status"], "to": status},
        )
    return get_ticket_class(conn, production_code, code)


def set_ticket_class_price(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, price_cents: int
) -> dict[str, Any]:
    """Reprice a class; tickets already sold keep their snapshot price."""
    bounded_int(price_cents, "price", minimum=0, maximum=100_000_000)
    with mutate(conn):
        ticket_class = get_ticket_class(conn, production_code, code)
        if int(ticket_class["price_cents"]) == price_cents:
            raise StateError(
                f"ticket class {ticket_class['code']} already costs that", code="no_change"
            )
        conn.execute(
            "UPDATE ticket_classes SET price_cents = ? WHERE id = ?",
            (price_cents, ticket_class["id"]),
        )
        audit.record(
            conn,
            actor,
            "ticket_class.price",
            "ticket_class",
            int(ticket_class["id"]),
            {"from_cents": ticket_class["price_cents"], "to_cents": price_cents},
        )
    return get_ticket_class(conn, production_code, code)


def list_ticket_classes(conn: sqlite3.Connection, production_code: str) -> list[dict[str, Any]]:
    """List a production's ticket classes with sold counts."""
    production = productions.get_production(conn, production_code)
    rows = conn.execute(
        """
        SELECT tc.*, sec.code AS section_code,
               (SELECT COUNT(*) FROM tickets t WHERE t.ticket_class_id = tc.id
                 AND t.status = 'sold') AS sold
          FROM ticket_classes tc
          LEFT JOIN seating_sections sec ON sec.id = tc.section_id
         WHERE tc.production_id = ? ORDER BY tc.price_cents DESC, tc.code
        """,
        (production["id"],),
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------------- seats


def _resolve_seats(
    conn: sqlite3.Connection, performance: dict[str, Any], seat_refs: tuple[str, ...]
) -> list[dict[str, Any]]:
    """Resolve ``SECTION:LABEL`` references to seat rows on the stage."""
    if not seat_refs:
        raise ValidationError("at least one seat is required", code="no_seats")
    if len(set(seat_refs)) != len(seat_refs):
        raise ValidationError("the same seat appears twice in the order", code="duplicate_seat")
    seats: list[dict[str, Any]] = []
    for ref in seat_refs:
        section_code, colon, label = ref.partition(":")
        if not colon or not section_code.strip() or not label.strip():
            raise ValidationError(
                f"seat {ref!r} must look like SECTION:LABEL (e.g. STALLS:A1)",
                code="bad_seat_ref",
            )
        row = conn.execute(
            "SELECT seat.*, sec.code AS section_code FROM seats seat"
            " JOIN seating_sections sec ON sec.id = seat.section_id"
            " WHERE sec.stage_id = ? AND sec.code = ? AND seat.label = ?",
            (
                performance["stage_id"],
                clean_code(section_code, "section code"),
                label.strip().upper(),
            ),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"seat {ref} not found on stage {performance['stage_code']}",
                code="seat_not_found",
            )
        seat = row_dict(row)
        seat = require_not_none(seat, "seat")
        if seat["status"] != "available":
            raise StateError(f"seat {ref} is {seat['status']}", code="seat_unavailable")
        seats.append(seat)
    return seats


def release_expired_holds(
    conn: sqlite3.Connection,
    actor: str,
    *,
    now: str | None = None,
    performance_id: int | None = None,
) -> dict[str, Any]:
    """Expire holds past their deadline, freeing their seats."""
    moment = _moment(now)
    with mutate(conn):
        released = _expire_holds(conn, moment, performance_id)
        if released:
            audit.record(
                conn,
                actor,
                "boxoffice.expire_holds",
                "performance",
                performance_id,
                {"released": released, "as_of": format_datetime(moment)},
            )
    return {"released": released, "as_of": format_datetime(moment)}


def _expire_holds(conn: sqlite3.Connection, moment: datetime, performance_id: int | None) -> int:
    query = (
        "SELECT id, order_id FROM tickets WHERE status = 'held'"
        " AND hold_expires_at IS NOT NULL AND hold_expires_at <= ?"
    )
    params: list[Any] = [format_datetime(moment)]
    if performance_id is not None:
        query += " AND performance_id = ?"
        params.append(performance_id)
    expired = conn.execute(query, params).fetchall()
    order_ids = set()
    for ticket in expired:
        conn.execute("UPDATE tickets SET status = 'expired' WHERE id = ?", (ticket["id"],))
        order_ids.add(int(ticket["order_id"]))
    for order_id in order_ids:
        live = conn.execute(
            "SELECT COUNT(*) AS n FROM tickets WHERE order_id = ? AND status = 'held'",
            (order_id,),
        ).fetchone()["n"]
        if not live:
            conn.execute(
                "UPDATE orders SET status = 'cancelled' WHERE id = ? AND status = 'open'",
                (order_id,),
            )
    return len(expired)


def best_available(
    conn: sqlite3.Connection,
    performance_id: int,
    count: int,
    *,
    section_code: str | None = None,
    now: str | None = None,
) -> list[dict[str, Any]]:
    """Find the best contiguous run of free seats in one row.

    Rows are preferred front-to-back by section sort order then row
    label; within a row the run closest to the centre wins. Expired
    holds count as free as of ``now`` without being swept.
    """
    bounded_int(count, "count", minimum=1, maximum=500)
    performance = _performance_view(conn, performance_id)
    moment = _moment(now)
    query = (
        "SELECT seat.*, sec.code AS section_code, sec.sort_order FROM seats seat"
        " JOIN seating_sections sec ON sec.id = seat.section_id"
        " WHERE sec.stage_id = ? AND seat.status = 'available'"
    )
    params: list[Any] = [performance["stage_id"]]
    if section_code is not None:
        query += " AND sec.code = ?"
        params.append(clean_code(section_code, "section code"))
    query += " ORDER BY sec.sort_order, sec.code, seat.row_label, seat.seat_number"
    taken = {
        int(row["seat_id"])
        for row in conn.execute(
            "SELECT seat_id FROM tickets WHERE performance_id = ?"
            " AND (status = 'sold' OR (status = 'held'"
            "      AND (hold_expires_at IS NULL OR hold_expires_at > ?)))",
            (performance_id, format_datetime(moment)),
        ).fetchall()
    }
    rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for seat in rows_list(conn.execute(query, params).fetchall()):
        if int(seat["id"]) in taken:
            continue
        rows.setdefault((str(seat["section_code"]), str(seat["row_label"])), []).append(seat)
    # Row order encodes preference (section sort, then row label), so
    # the earliest row with a run wins; inside that row the run closest
    # to the centre of the free seats wins.
    best: list[dict[str, Any]] | None = None
    for seats in rows.values():
        numbers = [int(s["seat_number"]) for s in seats]
        centre = (numbers[0] + numbers[-1]) / 2
        row_best: list[dict[str, Any]] | None = None
        row_distance: float | None = None
        for index in range(len(seats) - count + 1):
            if numbers[index + count - 1] - numbers[index] != count - 1:
                continue
            distance = abs((numbers[index] + numbers[index + count - 1]) / 2 - centre)
            if row_distance is None or distance < row_distance:
                row_best, row_distance = seats[index : index + count], distance
        if row_best is not None:
            best = row_best
            break
    if best is None:
        raise NotFoundError(
            f"no contiguous run of {count} free seats for performance #{performance_id}",
            code="no_contiguous_seats",
        )
    return [
        {
            "section_code": seat["section_code"],
            "label": seat["label"],
            "ref": f"{seat['section_code']}:{seat['label']}",
            "accessible": bool(seat["accessible"]),
            "restricted_view": bool(seat["restricted_view"]),
        }
        for seat in best
    ]


# ------------------------------------------------------------------ orders


def _order_view(conn: sqlite3.Connection, order_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, pr.code AS production_code FROM orders o"
        " JOIN performances pf ON pf.id = o.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id WHERE o.id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"order #{order_id} not found", code="order_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["tickets"] = rows_list(
        conn.execute(
            "SELECT t.*, seat.label AS seat_label, sec.code AS section_code,"
            " tc.code AS ticket_class_code FROM tickets t"
            " JOIN seats seat ON seat.id = t.seat_id"
            " JOIN seating_sections sec ON sec.id = seat.section_id"
            " JOIN ticket_classes tc ON tc.id = t.ticket_class_id"
            " WHERE t.order_id = ? ORDER BY sec.code, seat.row_label, seat.seat_number",
            (order_id,),
        ).fetchall()
    )
    return result


def get_order(conn: sqlite3.Connection, order_id: int) -> dict[str, Any]:
    """Fetch one order with its tickets."""
    return _order_view(conn, order_id)


def list_orders(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List orders, optionally for one performance / status."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance_view(conn, performance_id)
        clauses.append("o.performance_id = ?")
        params.append(performance_id)
    if status is not None:
        _choice(
            status,
            ("open", "completed", "partially_refunded", "refunded", "exchanged", "cancelled"),
            "status",
        )
        clauses.append("o.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT o.*, pr.code AS production_code,
               (SELECT COUNT(*) FROM tickets t WHERE t.order_id = o.id) AS tickets
          FROM orders o
          JOIN performances pf ON pf.id = o.performance_id
          JOIN productions pr ON pr.id = pf.production_id
          {where}
         ORDER BY o.id DESC
        """,
        params,
    ).fetchall()
    return rows_list(rows)


def _create_order(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    ticket_class_code: str,
    seat_refs: tuple[str, ...],
    buyer_name: str,
    buyer_email: str,
    channel: str,
    group_name: str,
    fee_cents: int,
    hold_minutes: int | None,
    accessible_confirmed: bool,
    restricted_ack: bool,
    now: str | None,
) -> dict[str, Any]:
    _choice(channel, ORDER_CHANNELS, "channel")
    bounded_int(fee_cents, "fee", minimum=0, maximum=100_000_000)
    with mutate(conn):
        # Every guard read (performance, ticket class, pricing,
        # seats) happens inside the write transaction, so the
        # state checked is the state the order commits against;
        # only pure input validation above stays outside.
        performance = _performance_view(conn, performance_id)
        if performance["status"] != "on_sale":
            raise StateError(
                f"performance #{performance_id} is {performance['status']}, not on sale",
                code="not_on_sale",
            )
        moment = _moment(now)
        if moment >= parse_datetime(str(performance["starts_at"])):
            raise StateError(
                f"performance #{performance_id} has already started", code="already_started"
            )
        ticket_class = get_ticket_class(
            conn, str(performance["production_code"]), ticket_class_code
        )
        if ticket_class["status"] != "active":
            raise StateError(
                f"ticket class {ticket_class['code']} is retired", code="ticket_class_retired"
            )
        if channel == "group":
            if not group_name.strip():
                raise ValidationError(
                    "a group order needs a group name", code="group_name_required"
                )
            if len(seat_refs) < 10:
                raise ValidationError(
                    "a group order needs at least 10 seats", code="group_too_small"
                )
        priced = pricing.effective_price(conn, performance_id, int(ticket_class["id"]))
        if channel == "comp" and priced["effective_price_cents"] != 0:
            raise ValidationError(
                "comp orders need a zero-price ticket class", code="comp_needs_free_class"
            )
        max_per_order = int(ticket_class["max_per_order"])
        if max_per_order and len(seat_refs) > max_per_order:
            raise ValidationError(
                f"ticket class {ticket_class['code']} allows at most {max_per_order} per order",
                code="over_max_per_order",
            )
        seats = _resolve_seats(conn, performance, seat_refs)
        if ticket_class["section_id"] is not None:
            wrong = [s for s in seats if int(s["section_id"]) != int(ticket_class["section_id"])]
            if wrong:
                raise ValidationError(
                    f"ticket class {ticket_class['code']} is restricted to section"
                    f" {ticket_class['section_code']}",
                    code="wrong_section",
                )
        if any(s["accessible"] for s in seats) and not accessible_confirmed:
            raise ValidationError(
                "accessible seats need confirmation the buyer requires one",
                code="accessible_unconfirmed",
            )
        if any(s["companion"] for s in seats) and not any(s["accessible"] for s in seats):
            raise ValidationError(
                "a companion seat needs an accessible seat in the same order",
                code="companion_without_accessible",
            )
        if any(s["restricted_view"] for s in seats) and not restricted_ack:
            raise ValidationError(
                "restricted-view seats need explicit acknowledgement",
                code="restricted_unacknowledged",
            )
        email = clean_email(buyer_email, "buyer_email") if buyer_email else ""
        discount_bp = group_discount_bp(len(seats)) if channel == "group" else 0
        # Dynamic pricing: an applied policy snapshot prices the sale;
        # otherwise the ticket-class price stands.
        price = int(priced["effective_price_cents"])
        per_ticket_discount = apply_bp(price, discount_bp)
        subtotal = price * len(seats)
        discount = per_ticket_discount * len(seats)
        total = subtotal - discount + fee_cents
        expires = (
            format_datetime(moment + timedelta(minutes=hold_minutes))
            if hold_minutes is not None
            else None
        )
        _expire_holds(conn, moment, performance_id)
        for seat in seats:
            taken = conn.execute(
                "SELECT t.id, t.status FROM tickets t WHERE t.performance_id = ?"
                " AND t.seat_id = ? AND t.status IN ('held', 'sold')",
                (performance_id, seat["id"]),
            ).fetchone()
            if taken is not None:
                raise ConflictError(
                    f"seat {seat['section_code']}:{seat['label']} is already {taken['status']}",
                    code="seat_taken",
                )
        cursor = conn.execute(
            "INSERT INTO orders (performance_id, buyer_name, buyer_email, channel,"
            " group_name, status, subtotal_cents, discount_cents, fee_cents, total_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                clean_text(buyer_name, "buyer_name"),
                email,
                channel,
                clean_text(group_name, "group_name", allow_empty=True),
                "open" if hold_minutes is not None else "completed",
                subtotal,
                discount,
                fee_cents,
                total,
            ),
        )
        order_id = int(cursor.lastrowid or 0)
        for seat in seats:
            conn.execute(
                "INSERT INTO tickets (order_id, performance_id, seat_id,"
                " ticket_class_id, price_cents, discount_cents, status,"
                " hold_expires_at, holder_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    performance_id,
                    seat["id"],
                    ticket_class["id"],
                    price,
                    per_ticket_discount,
                    "held" if hold_minutes is not None else "sold",
                    expires,
                    clean_text(buyer_name, "buyer_name"),
                ),
            )
        audit.record(
            conn,
            actor,
            "order.hold" if hold_minutes is not None else "order.sell",
            "order",
            order_id,
            {
                "performance": performance_id,
                "seats": [f"{s['section_code']}:{s['label']}" for s in seats],
                "total_cents": total,
                "channel": channel,
                "base_price_cents": priced["base_price_cents"],
                "price_cents": price,
                "pricing_policy": priced["policy_code"],
            },
        )
    return _order_view(conn, order_id)


def sell(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    ticket_class_code: str,
    seat_refs: tuple[str, ...],
    buyer_name: str,
    buyer_email: str = "",
    channel: str = "box_office",
    group_name: str = "",
    fee_cents: int = 0,
    accessible_confirmed: bool = False,
    restricted_ack: bool = False,
    now: str | None = None,
) -> dict[str, Any]:
    """Sell seats for a performance in one completed order."""
    return _create_order(
        conn,
        actor,
        performance_id=performance_id,
        ticket_class_code=ticket_class_code,
        seat_refs=seat_refs,
        buyer_name=buyer_name,
        buyer_email=buyer_email,
        channel=channel,
        group_name=group_name,
        fee_cents=fee_cents,
        hold_minutes=None,
        accessible_confirmed=accessible_confirmed,
        restricted_ack=restricted_ack,
        now=now,
    )


def hold(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    ticket_class_code: str,
    seat_refs: tuple[str, ...],
    buyer_name: str,
    buyer_email: str = "",
    channel: str = "box_office",
    group_name: str = "",
    fee_cents: int = 0,
    hold_minutes: int = 60,
    accessible_confirmed: bool = False,
    restricted_ack: bool = False,
    now: str | None = None,
) -> dict[str, Any]:
    """Hold seats until ``now + hold_minutes`` in an open order."""
    bounded_int(hold_minutes, "hold_minutes", minimum=5, maximum=7 * 24 * 60)
    return _create_order(
        conn,
        actor,
        performance_id=performance_id,
        ticket_class_code=ticket_class_code,
        seat_refs=seat_refs,
        buyer_name=buyer_name,
        buyer_email=buyer_email,
        channel=channel,
        group_name=group_name,
        fee_cents=fee_cents,
        hold_minutes=hold_minutes,
        accessible_confirmed=accessible_confirmed,
        restricted_ack=restricted_ack,
        now=now,
    )


def confirm_hold(
    conn: sqlite3.Connection, actor: str, order_id: int, *, now: str | None = None
) -> dict[str, Any]:
    """Convert an open hold order into a completed sale."""
    with mutate(conn):
        order = _order_view(conn, order_id)
        if order["status"] != "open":
            raise StateError(
                f"order #{order_id} is {order['status']}, not an open hold", code="not_open"
            )
        moment = _moment(now)
        _expire_holds(conn, moment, int(order["performance_id"]))
        held = conn.execute(
            "SELECT COUNT(*) AS n FROM tickets WHERE order_id = ? AND status = 'held'",
            (order_id,),
        ).fetchone()["n"]
        if not held:
            raise StateError(
                f"hold #{order_id} has expired; the seats are released", code="hold_expired"
            )
        conn.execute(
            "UPDATE tickets SET status = 'sold', hold_expires_at = NULL"
            " WHERE order_id = ? AND status = 'held'",
            (order_id,),
        )
        conn.execute("UPDATE orders SET status = 'completed' WHERE id = ?", (order_id,))
        audit.record(
            conn,
            actor,
            "order.confirm_hold",
            "order",
            order_id,
            {"total_cents": order["total_cents"]},
        )
    return _order_view(conn, order_id)


def release_hold(conn: sqlite3.Connection, actor: str, order_id: int) -> dict[str, Any]:
    """Release an open hold, freeing its seats immediately."""
    with mutate(conn):
        order = _order_view(conn, order_id)
        if order["status"] != "open":
            raise StateError(
                f"order #{order_id} is {order['status']}, not an open hold", code="not_open"
            )
        conn.execute(
            "UPDATE tickets SET status = 'void' WHERE order_id = ? AND status = 'held'",
            (order_id,),
        )
        conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,))
        audit.record(conn, actor, "order.release_hold", "order", order_id, {})
    return _order_view(conn, order_id)


def refund_policy_bp(hours_to_curtain: float) -> int:
    """Refund rate by time to curtain: 72h+ full, 24-72h 75%, else 0."""
    if hours_to_curtain >= 72:
        return 10_000
    if hours_to_curtain >= 24:
        return 7_500
    return 0


def refund(
    conn: sqlite3.Connection,
    actor: str,
    order_id: int,
    *,
    ticket_ids: tuple[int, ...] = (),
    override_bp: int | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Refund sold tickets of an order under the time-to-curtain policy.

    The booking fee is retained. ``override_bp`` (a manager decision)
    replaces the policy rate. Refunded seats return to sale.
    """
    if override_bp is not None:
        bounded_int(override_bp, "override_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        order = _order_view(conn, order_id)
        if order["status"] not in ("completed", "partially_refunded"):
            raise StateError(
                f"order #{order_id} is {order['status']}; nothing to refund", code="not_refundable"
            )
        performance = _performance_view(conn, int(order["performance_id"]))
        moment = _moment(now)
        curtain = parse_datetime(str(performance["starts_at"]))
        hours = (curtain - moment).total_seconds() / 3600
        bp = override_bp if override_bp is not None else refund_policy_bp(hours)
        if bp == 0:
            raise StateError(
                "inside 24 hours of curtain the policy refunds nothing;"
                " pass an override rate for a manager decision",
                code="refund_window_closed",
            )
        sold = [t for t in order["tickets"] if t["status"] == "sold"]
        if ticket_ids:
            wanted = set(ticket_ids)
            chosen = [t for t in sold if int(t["id"]) in wanted]
            if len(chosen) != len(wanted):
                raise NotFoundError(
                    "some ticket ids are not sold tickets of this order",
                    code="ticket_not_found",
                )
        else:
            chosen = sold
        if not chosen:
            raise StateError(f"order #{order_id} has no sold tickets left", code="not_refundable")
        refunded = 0
        for ticket in chosen:
            paid = int(ticket["price_cents"]) - int(ticket["discount_cents"])
            amount = apply_bp(paid, bp)
            refunded += amount
            conn.execute(
                "UPDATE tickets SET status = 'refunded', refunded_cents = ? WHERE id = ?",
                (amount, ticket["id"]),
            )
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM tickets WHERE order_id = ? AND status = 'sold'",
            (order_id,),
        ).fetchone()["n"]
        new_status = "partially_refunded" if remaining else "refunded"
        conn.execute(
            "UPDATE orders SET status = ?, refunded_cents = refunded_cents + ? WHERE id = ?",
            (new_status, refunded, order_id),
        )
        audit.record(
            conn,
            actor,
            "order.refund",
            "order",
            order_id,
            {"tickets": [int(t["id"]) for t in chosen], "bp": bp, "refunded_cents": refunded},
        )
    result = _order_view(conn, order_id)
    result["refund_cents"] = refunded
    result["refund_bp"] = bp
    return result


def exchange(
    conn: sqlite3.Connection,
    actor: str,
    order_id: int,
    *,
    to_performance_id: int,
    seat_refs: tuple[str, ...] = (),
    now: str | None = None,
) -> dict[str, Any]:
    """Move a whole sold order to another performance of the production.

    Seats default to the same section/label at the new performance.
    The new order is priced at the current class price with group
    discount re-applied; ``balance_cents`` is positive when the buyer
    owes the difference and negative when a refund is due.
    """
    with mutate(conn):
        order = _order_view(conn, order_id)
        if order["status"] not in ("completed", "partially_refunded"):
            raise StateError(
                f"order #{order_id} is {order['status']}; only sold orders exchange",
                code="not_exchangeable",
            )
        sold = [t for t in order["tickets"] if t["status"] == "sold"]
        if not sold:
            raise StateError(f"order #{order_id} has no sold tickets left", code="not_exchangeable")
        source = _performance_view(conn, int(order["performance_id"]))
        target = _performance_view(conn, to_performance_id)
        if target["production_id"] != source["production_id"]:
            raise ValidationError(
                "exchanges stay within the same production", code="exchange_other_production"
            )
        if to_performance_id == int(order["performance_id"]):
            raise ValidationError("the target is the same performance", code="exchange_same")
        if target["status"] != "on_sale":
            raise StateError(
                f"performance #{to_performance_id} is {target['status']}, not on sale",
                code="not_on_sale",
            )
        moment = _moment(now)
        if moment >= parse_datetime(str(source["starts_at"])):
            raise StateError("the original performance has already started", code="already_started")
        if moment >= parse_datetime(str(target["starts_at"])):
            raise StateError("the target performance has already started", code="already_started")
        refs = seat_refs or tuple(f"{t['section_code']}:{t['seat_label']}" for t in sold)
        if len(refs) != len(sold):
            raise ValidationError(
                f"exchange needs {len(sold)} seats, got {len(refs)}", code="exchange_seat_count"
            )
        seats = _resolve_seats(conn, target, refs)
        class_ids = {int(t["ticket_class_id"]) for t in sold}
        if len(class_ids) != 1:
            raise StateError("mixed-class orders cannot exchange as one", code="mixed_classes")
        ticket_class = get_ticket_class(
            conn, str(target["production_code"]), str(sold[0]["ticket_class_code"])
        )
        # The target performance's effective (possibly dynamic) price.
        price = int(
            pricing.effective_price(conn, to_performance_id, int(ticket_class["id"]))[
                "effective_price_cents"
            ]
        )
        discount_bp = group_discount_bp(len(seats)) if order["channel"] == "group" else 0
        per_ticket_discount = apply_bp(price, discount_bp)
        subtotal = price * len(seats)
        discount = per_ticket_discount * len(seats)
        new_total = subtotal - discount + int(order["fee_cents"])
        paid_before = int(order["total_cents"]) - int(order["refunded_cents"])
        balance = new_total - paid_before
        _expire_holds(conn, moment, to_performance_id)
        for seat in seats:
            taken = conn.execute(
                "SELECT id FROM tickets WHERE performance_id = ? AND seat_id = ?"
                " AND status IN ('held', 'sold')",
                (to_performance_id, seat["id"]),
            ).fetchone()
            if taken is not None:
                raise ConflictError(
                    f"seat {seat['section_code']}:{seat['label']} is taken"
                    f" at performance #{to_performance_id}",
                    code="seat_taken",
                )
        cursor = conn.execute(
            "INSERT INTO orders (performance_id, buyer_name, buyer_email, channel,"
            " group_name, status, subtotal_cents, discount_cents, fee_cents,"
            " total_cents, exchanged_from_order_id)"
            " VALUES (?, ?, ?, ?, ?, 'completed', ?, ?, ?, ?, ?)",
            (
                to_performance_id,
                order["buyer_name"],
                order["buyer_email"],
                order["channel"],
                order["group_name"],
                subtotal,
                discount,
                order["fee_cents"],
                new_total,
                order_id,
            ),
        )
        new_order_id = int(cursor.lastrowid or 0)
        for seat in seats:
            conn.execute(
                "INSERT INTO tickets (order_id, performance_id, seat_id,"
                " ticket_class_id, price_cents, discount_cents, status, holder_name)"
                " VALUES (?, ?, ?, ?, ?, ?, 'sold', ?)",
                (
                    new_order_id,
                    to_performance_id,
                    seat["id"],
                    ticket_class["id"],
                    price,
                    per_ticket_discount,
                    order["buyer_name"],
                ),
            )
        for ticket in sold:
            conn.execute("UPDATE tickets SET status = 'exchanged' WHERE id = ?", (ticket["id"],))
        conn.execute("UPDATE orders SET status = 'exchanged' WHERE id = ?", (order_id,))
        audit.record(
            conn,
            actor,
            "order.exchange",
            "order",
            new_order_id,
            {"from_order": order_id, "to_performance": to_performance_id, "balance_cents": balance},
        )
    result = _order_view(conn, new_order_id)
    result["balance_cents"] = balance
    result["exchanged_from_order_id"] = order_id
    return result


# ----------------------------------------------------------------- reports


def house_report(
    conn: sqlite3.Connection, performance_id: int, *, now: str | None = None
) -> dict[str, Any]:
    """Sold/held/available, gross and occupancy for one performance.

    Expired holds count as available as of ``now`` (no sweep needed).
    """
    performance = _performance_view(conn, performance_id)
    moment = _moment(now)
    rows = rows_list(
        conn.execute(
            """
            SELECT t.status, t.price_cents, t.discount_cents, t.refunded_cents,
                   t.hold_expires_at, sec.code AS section_code,
                   tc.code AS ticket_class_code
              FROM tickets t
              JOIN seats seat ON seat.id = t.seat_id
              JOIN seating_sections sec ON sec.id = seat.section_id
              JOIN ticket_classes tc ON tc.id = t.ticket_class_id
             WHERE t.performance_id = ?
            """,
            (performance_id,),
        ).fetchall()
    )
    sold = held = 0
    gross = refunded = 0
    by_section: dict[str, dict[str, int]] = {}
    by_class: dict[str, dict[str, int]] = {}
    for row in rows:
        section = by_section.setdefault(
            str(row["section_code"]), {"sold": 0, "held": 0, "gross_cents": 0}
        )
        klass = by_class.setdefault(
            str(row["ticket_class_code"]), {"sold": 0, "held": 0, "gross_cents": 0}
        )
        live_hold = row["status"] == "held" and (
            row["hold_expires_at"] is None or parse_datetime(str(row["hold_expires_at"])) > moment
        )
        if row["status"] == "sold":
            sold += 1
            paid = int(row["price_cents"]) - int(row["discount_cents"])
            gross += paid
            section["sold"] += 1
            section["gross_cents"] += paid
            klass["sold"] += 1
            klass["gross_cents"] += paid
        elif live_hold:
            held += 1
            section["held"] += 1
            klass["held"] += 1
        refunded += int(row["refunded_cents"])
    capacity = int(performance["capacity"])
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "status": performance["status"],
        "capacity": capacity,
        "sold": sold,
        "held": held,
        "available": max(capacity - sold - held, 0),
        "gross_cents": gross,
        "refunded_cents": refunded,
        "net_cents": gross,
        "occupancy_bp": (sold * 10_000 // capacity) if capacity else None,
        "by_section": by_section,
        "by_class": by_class,
    }


def sales_summary(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Run-to-date box-office summary across a production's performances."""
    production = productions.get_production(conn, production_code)
    performances = list_performances(conn, production_code=production_code)
    reports = [house_report(conn, int(p["id"])) for p in performances]
    capacity = sum(int(r["capacity"]) for r in reports)
    sold = sum(int(r["sold"]) for r in reports)
    return {
        "production_code": production["code"],
        "performances": len(reports),
        "capacity": capacity,
        "sold": sold,
        "held": sum(int(r["held"]) for r in reports),
        "gross_cents": sum(int(r["gross_cents"]) for r in reports),
        "refunded_cents": sum(int(r["refunded_cents"]) for r in reports),
        "occupancy_bp": (sold * 10_000 // capacity) if capacity else None,
        "houses": reports,
    }
