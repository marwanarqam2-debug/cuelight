"""Accessibility services: provisions, patron requests, equipment.

A **provision** is one access service attached to one performance —
captioning, audio description, sign language, a relaxed performance,
a touch tour, large-print programmes, a hearing loop. A performance
carries at most one live provision of each kind, and a provision
walks ``planned -> confirmed -> delivered`` (or ``cancelled``, which
cancels its open requests and releases its equipment). Captioning and
audio description need a named provider or an equipment note, a touch
tour must start before curtain, and a booking deadline must fall
before curtain too.

Patron **requests** ask for seats against a provision's capacity.
Approval is capacity-checked: a request that fits is approved, one
that does not is waitlisted, and when an approved request cancels the
waitlist is promoted first-come-first-served, skipping parties too
large for the seats that freed up. Declining requires a reason, so
unmet demand is explainable rather than silent.

**Equipment pools** (headsets, receivers, caption units) belong to a
venue and are allocated to provisions; an allocation may not exceed
the pool once allocations to overlapping performances at that venue
are counted, using each production's runtime for the window. Reports
cover provision coverage per production, unmet demand, and upcoming
provisions still awaiting confirmation.

**Providers** are the people behind the provisions — captioners,
audio describers, sign-language interpreters. A provider covers
named kinds, needs prep time before the service and turnaround
after the show, and accepts bookings only with a minimum lead time.
A **provider booking** (``requested -> confirmed -> delivered``, or
``cancelled``) may not overlap the provider's other live bookings
once prep and turnaround are counted; confirming follows the
provision's own confirmation, delivering follows its delivery.
Cancelling a confirmed booking forfeits a tiered share of the fee.
Delivered (or forfeited) bookings are invoiced once and paid against
that invoice, never beyond what is owed. **Coverage targets** set
the share of a production's performances that should carry each
kind, and the gaps report shows the shortfall in performances.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, boxoffice, productions, venues
from cuelight.db import mutate, row_dict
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
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

PROVISION_KINDS = (
    "captioned",
    "audio_described",
    "sign_language",
    "relaxed",
    "touch_tour",
    "large_print",
    "hearing_loop",
)
PROVISION_STATUSES = ("planned", "confirmed", "delivered", "cancelled")
PROVISION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("delivered", "cancelled"),
    "delivered": (),
    "cancelled": (),
}
REQUEST_STATUSES = (
    "requested",
    "approved",
    "waitlisted",
    "fulfilled",
    "declined",
    "cancelled",
)
EQUIPMENT_KINDS = ("headset", "receiver", "caption_unit", "hearing_loop_unit", "other")
PROVIDER_REQUIRED_KINDS = ("captioned", "audio_described")


# --------------------------------------------------------------- provisions


def _provision_view(conn: sqlite3.Connection, provision_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ap.*, pf.starts_at AS curtain, pf.production_id,
               pr.code AS production_code, st.code AS stage_code,
               v.code AS venue_code, v.id AS venue_id,
               (SELECT COALESCE(SUM(seats_requested), 0) FROM access_requests r
                 WHERE r.provision_id = ap.id
                   AND r.status IN ('approved', 'fulfilled')) AS seats_taken,
               (SELECT COUNT(*) FROM access_requests r
                 WHERE r.provision_id = ap.id AND r.status = 'waitlisted')
                   AS waitlisted_count,
               (SELECT COUNT(*) FROM access_requests r
                 WHERE r.provision_id = ap.id AND r.status = 'requested')
                   AS requested_count
          FROM access_provisions ap
          JOIN performances pf ON pf.id = ap.performance_id
          JOIN productions pr ON pr.id = pf.production_id
          JOIN stages st ON st.id = pf.stage_id
          JOIN venues v ON v.id = st.venue_id
         WHERE ap.id = ?
        """,
        (provision_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"access provision #{provision_id} not found", code="provision_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["seats_remaining"] = max(0, int(result["capacity"]) - int(result["seats_taken"]))
    if result["start_offset_minutes"] is not None:
        curtain = parse_datetime(str(result["curtain"]))
        result["starts_at"] = format_datetime(
            curtain - timedelta(minutes=int(result["start_offset_minutes"]))
        )
    else:
        result["starts_at"] = result["curtain"]
    return result


def get_provision(conn: sqlite3.Connection, provision_id: int) -> dict[str, Any]:
    """Fetch one provision with capacity and request counts."""
    return _provision_view(conn, provision_id)


def add_provision(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    kind: str,
    capacity: int,
    provider_name: str = "",
    equipment_note: str = "",
    booking_deadline: str | None = None,
    start_offset_minutes: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Plan an access provision for a performance."""
    _choice(kind, PROVISION_KINDS, "kind")
    bounded_int(capacity, "capacity", minimum=1, maximum=100_000)
    provider = clean_text(provider_name, "provider_name", allow_empty=True)
    equipment = clean_text(equipment_note, "equipment_note", max_length=500, allow_empty=True)
    if kind in PROVIDER_REQUIRED_KINDS and not provider and not equipment:
        raise ValidationError(
            f"a {kind} provision needs a provider name or an equipment note",
            code="provider_required",
        )
    if kind == "touch_tour" and (start_offset_minutes is None or start_offset_minutes <= 0):
        raise ValidationError(
            "a touch tour must start before curtain: give"
            " start_offset_minutes (minutes before curtain)",
            code="touch_tour_offset",
        )
    if start_offset_minutes is not None:
        bounded_int(start_offset_minutes, "start_offset_minutes", minimum=0, maximum=720)
    with mutate(conn):
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] in ("cancelled", "postponed", "performed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']};"
                " access provision is closed for it",
                code="performance_not_open",
            )
        curtain = parse_datetime(str(performance["starts_at"]))
        deadline = None
        if booking_deadline is not None:
            deadline_moment = parse_datetime(booking_deadline, "booking_deadline")
            if deadline_moment >= curtain:
                raise ValidationError(
                    f"booking deadline {booking_deadline} must be before curtain"
                    f" {performance['starts_at']}",
                    code="deadline_after_curtain",
                )
            deadline = format_datetime(deadline_moment)
        clash = conn.execute(
            "SELECT id FROM access_provisions WHERE performance_id = ?"
            " AND kind = ? AND status != 'cancelled'",
            (performance_id, kind),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"performance #{performance_id} already has a live {kind}"
                f" provision (#{clash['id']})",
                code="provision_exists",
            )
        cursor = conn.execute(
            "INSERT INTO access_provisions (performance_id, kind, provider_name,"
            " equipment_note, capacity, booking_deadline, start_offset_minutes,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                kind,
                provider,
                equipment,
                capacity,
                deadline,
                start_offset_minutes,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        provision_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "access.provision_add",
            "access_provision",
            provision_id,
            {"performance": performance_id, "kind": kind, "capacity": capacity},
        )
    return _provision_view(conn, provision_id)


def list_provisions(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List provisions, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        clauses.append("ap.performance_id = ?")
        params.append(performance_id)
    if kind is not None:
        _choice(kind, PROVISION_KINDS, "kind")
        clauses.append("ap.kind = ?")
        params.append(kind)
    if status is not None:
        _choice(status, PROVISION_STATUSES, "status")
        clauses.append("ap.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT ap.id FROM access_provisions ap"
        " JOIN performances pf ON pf.id = ap.performance_id"
        f" {where} ORDER BY pf.starts_at, ap.kind, ap.id",
        params,
    ).fetchall()
    return [_provision_view(conn, int(row["id"])) for row in rows]


def set_provision_status(
    conn: sqlite3.Connection, actor: str, provision_id: int, status: str
) -> dict[str, Any]:
    """Confirm, deliver or cancel a provision.

    Cancelling cascades: open requests are cancelled with it and
    equipment allocations are released back to their pools.
    """
    _choice(status, PROVISION_STATUSES, "status")
    with mutate(conn):
        provision = _provision_view(conn, provision_id)
        current = str(provision["status"])
        if status not in PROVISION_TRANSITIONS[current]:
            raise StateError(
                f"provision #{provision_id} is {current}; it cannot become {status}",
                code="provision_state",
            )
        conn.execute(
            "UPDATE access_provisions SET status = ? WHERE id = ?",
            (status, provision_id),
        )
        detail: dict[str, Any] = {"from": current, "to": status}
        if status == "cancelled":
            cancelled = conn.execute(
                "UPDATE access_requests SET status = 'cancelled'"
                " WHERE provision_id = ?"
                " AND status IN ('requested', 'approved', 'waitlisted')",
                (provision_id,),
            )
            released = conn.execute(
                "UPDATE access_equipment_allocations SET status = 'released'"
                " WHERE provision_id = ? AND status = 'allocated'",
                (provision_id,),
            )
            bookings = conn.execute(
                "UPDATE access_provider_bookings SET status = 'cancelled'"
                " WHERE provision_id = ?"
                " AND status IN ('requested', 'confirmed')",
                (provision_id,),
            )
            detail["requests_cancelled"] = cancelled.rowcount
            detail["allocations_released"] = released.rowcount
            detail["provider_bookings_cancelled"] = bookings.rowcount
        audit.record(
            conn,
            actor,
            "access.provision_status",
            "access_provision",
            provision_id,
            detail,
        )
    return _provision_view(conn, provision_id)


# ----------------------------------------------------------------- requests


def _request_view(conn: sqlite3.Connection, request_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, ap.kind AS provision_kind, ap.performance_id,
               ap.status AS provision_status, pf.starts_at AS curtain,
               pr.code AS production_code
          FROM access_requests r
          JOIN access_provisions ap ON ap.id = r.provision_id
          JOIN performances pf ON pf.id = ap.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE r.id = ?
        """,
        (request_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"access request #{request_id} not found", code="request_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_request(conn: sqlite3.Connection, request_id: int) -> dict[str, Any]:
    """Fetch one access request."""
    return _request_view(conn, request_id)


def add_request(
    conn: sqlite3.Connection,
    actor: str,
    *,
    provision_id: int,
    patron_name: str,
    seats_requested: int = 1,
    party_size: int | None = None,
    patron_email: str = "",
    requested_at: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a patron's request against a live provision."""
    bounded_int(seats_requested, "seats_requested", minimum=1, maximum=10_000)
    party = party_size if party_size is not None else seats_requested
    bounded_int(party, "party_size", minimum=1, maximum=10_000)
    with mutate(conn):
        provision = _provision_view(conn, provision_id)
        if provision["status"] not in ("planned", "confirmed"):
            raise StateError(
                f"provision #{provision_id} is {provision['status']};" " it is not taking requests",
                code="provision_state",
            )
        if requested_at is not None and provision["booking_deadline"]:
            moment = parse_datetime(requested_at, "requested_at")
            if moment > parse_datetime(str(provision["booking_deadline"])):
                raise ConflictError(
                    f"booking for provision #{provision_id} closed at"
                    f" {provision['booking_deadline']}",
                    code="booking_closed",
                )
        email = clean_email(patron_email) if patron_email.strip() else ""
        cursor = conn.execute(
            "INSERT INTO access_requests (provision_id, patron_name, patron_email,"
            " party_size, seats_requested, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                provision_id,
                clean_text(patron_name, "patron_name"),
                email,
                party,
                seats_requested,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        request_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "access.request_add",
            "access_request",
            request_id,
            {"provision": provision_id, "seats": seats_requested},
        )
    return _request_view(conn, request_id)


def list_requests(
    conn: sqlite3.Connection,
    *,
    provision_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List requests in arrival order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if provision_id is not None:
        _provision_view(conn, provision_id)
        clauses.append("r.provision_id = ?")
        params.append(provision_id)
    if status is not None:
        _choice(status, REQUEST_STATUSES, "status")
        clauses.append("r.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT r.id FROM access_requests r {where} ORDER BY r.id", params
    ).fetchall()
    return [_request_view(conn, int(row["id"])) for row in rows]


def approve_request(conn: sqlite3.Connection, actor: str, request_id: int) -> dict[str, Any]:
    """Approve a request if capacity allows; otherwise waitlist it.

    The returned request says which happened. Approving an already
    waitlisted request re-checks capacity, so staff can retry after
    seats free up outside the automatic promotion path.
    """
    with mutate(conn):
        request = _request_view(conn, request_id)
        if request["status"] not in ("requested", "waitlisted"):
            raise StateError(
                f"request #{request_id} is {request['status']}; it cannot be approved",
                code="request_state",
            )
        if request["provision_status"] not in ("planned", "confirmed"):
            raise StateError(
                f"provision #{request['provision_id']} is"
                f" {request['provision_status']}; requests cannot be approved",
                code="provision_state",
            )
        provision = _provision_view(conn, int(request["provision_id"]))
        fits = int(request["seats_requested"]) <= int(provision["seats_remaining"])
        target = "approved" if fits else "waitlisted"
        conn.execute("UPDATE access_requests SET status = ? WHERE id = ?", (target, request_id))
        audit.record(
            conn,
            actor,
            f"access.request_{target}",
            "access_request",
            request_id,
            {"seats": int(request["seats_requested"])},
        )
    return _request_view(conn, request_id)


def _promote_waitlist(conn: sqlite3.Connection, actor: str, provision_id: int) -> list[int]:
    """Promote waitlisted requests FIFO while seats allow; call in mutate."""
    promoted: list[int] = []
    while True:
        provision = _provision_view(conn, provision_id)
        remaining = int(provision["seats_remaining"])
        if remaining <= 0:
            return promoted
        waiting = conn.execute(
            "SELECT id, seats_requested FROM access_requests"
            " WHERE provision_id = ? AND status = 'waitlisted' ORDER BY id",
            (provision_id,),
        ).fetchall()
        candidate = next((row for row in waiting if int(row["seats_requested"]) <= remaining), None)
        if candidate is None:
            return promoted
        conn.execute(
            "UPDATE access_requests SET status = 'approved' WHERE id = ?",
            (int(candidate["id"]),),
        )
        audit.record(
            conn,
            actor,
            "access.request_promoted",
            "access_request",
            int(candidate["id"]),
            {"provision": provision_id},
        )
        promoted.append(int(candidate["id"]))


def cancel_request(conn: sqlite3.Connection, actor: str, request_id: int) -> dict[str, Any]:
    """Cancel a request; freed approved seats promote the waitlist."""
    with mutate(conn):
        request = _request_view(conn, request_id)
        if request["status"] not in ("requested", "approved", "waitlisted"):
            raise StateError(
                f"request #{request_id} is {request['status']}; it cannot be cancelled",
                code="request_state",
            )
        was_approved = request["status"] == "approved"
        conn.execute(
            "UPDATE access_requests SET status = 'cancelled' WHERE id = ?",
            (request_id,),
        )
        audit.record(conn, actor, "access.request_cancelled", "access_request", request_id, {})
        promoted: list[int] = []
        if was_approved:
            promoted = _promote_waitlist(conn, actor, int(request["provision_id"]))
    result = _request_view(conn, request_id)
    result["promoted_request_ids"] = promoted
    return result


def decline_request(
    conn: sqlite3.Connection, actor: str, request_id: int, *, reason: str
) -> dict[str, Any]:
    """Decline a requested/waitlisted request, with a recorded reason."""
    clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
    if not clean_reason:
        raise ValidationError("declining a request requires a reason", code="note_required")
    with mutate(conn):
        request = _request_view(conn, request_id)
        if request["status"] not in ("requested", "waitlisted"):
            raise StateError(
                f"request #{request_id} is {request['status']}; it cannot be declined"
                " (cancel an approved request instead)",
                code="request_state",
            )
        conn.execute(
            "UPDATE access_requests SET status = 'declined', decline_reason = ?" " WHERE id = ?",
            (clean_reason, request_id),
        )
        audit.record(
            conn,
            actor,
            "access.request_declined",
            "access_request",
            request_id,
            {"reason": clean_reason},
        )
    return _request_view(conn, request_id)


def fulfil_request(conn: sqlite3.Connection, actor: str, request_id: int) -> dict[str, Any]:
    """Mark an approved request fulfilled on the day."""
    with mutate(conn):
        request = _request_view(conn, request_id)
        if request["status"] != "approved":
            raise StateError(
                f"request #{request_id} is {request['status']};"
                " only an approved request can be fulfilled",
                code="request_state",
            )
        if request["provision_status"] not in ("confirmed", "delivered"):
            raise StateError(
                f"provision #{request['provision_id']} is"
                f" {request['provision_status']}; confirm it before fulfilling",
                code="provision_state",
            )
        conn.execute(
            "UPDATE access_requests SET status = 'fulfilled' WHERE id = ?",
            (request_id,),
        )
        audit.record(conn, actor, "access.request_fulfilled", "access_request", request_id, {})
    return _request_view(conn, request_id)


# ---------------------------------------------------------------- equipment


def _pool_view(conn: sqlite3.Connection, pool_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT p.*, v.code AS venue_code,
               (SELECT COALESCE(SUM(quantity), 0)
                  FROM access_equipment_allocations a
                 WHERE a.pool_id = p.id AND a.status = 'allocated')
                   AS allocated_total
          FROM access_equipment_pools p
          JOIN venues v ON v.id = p.venue_id
         WHERE p.id = ?
        """,
        (pool_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"equipment pool #{pool_id} not found", code="pool_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def _performance_window(performance: dict[str, Any]) -> tuple[datetime, datetime]:
    start = parse_datetime(str(performance["starts_at"]))
    minutes = boxoffice.performance_minutes(performance)
    return start, start + timedelta(minutes=minutes)


def _allocation_windows(
    conn: sqlite3.Connection, pool_id: int
) -> list[tuple[datetime, datetime, int]]:
    rows = conn.execute(
        """
        SELECT a.quantity, pf.starts_at, pr.runtime_minutes, pr.intervals
          FROM access_equipment_allocations a
          JOIN access_provisions ap ON ap.id = a.provision_id
          JOIN performances pf ON pf.id = ap.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE a.pool_id = ? AND a.status = 'allocated'
        """,
        (pool_id,),
    ).fetchall()
    windows = []
    for row in rows:
        start = parse_datetime(str(row["starts_at"]))
        minutes = boxoffice.performance_minutes(dict(row))
        windows.append((start, start + timedelta(minutes=minutes), int(row["quantity"])))
    return windows


def _peak_allocated(conn: sqlite3.Connection, pool_id: int) -> int:
    """Largest number of pool units committed at any one moment."""
    events: list[tuple[datetime, int]] = []
    for start, end, quantity in _allocation_windows(conn, pool_id):
        events.append((start, quantity))
        events.append((end, -quantity))
    peak = current = 0
    # Ends sort before starts at the same minute: back-to-back shows
    # can share the same headsets.
    for _moment, delta in sorted(events, key=lambda event: (event[0], event[1])):
        current += delta
        peak = max(peak, current)
    return peak


def set_pool(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    kind: str,
    total_count: int,
    notes: str = "",
) -> dict[str, Any]:
    """Create or resize a venue's equipment pool of one kind.

    A pool cannot shrink below the peak already allocated to
    overlapping performances, or those shows would be promised
    equipment that no longer exists.
    """
    _choice(kind, EQUIPMENT_KINDS, "kind")
    bounded_int(total_count, "total_count", minimum=0, maximum=100_000)
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        existing = conn.execute(
            "SELECT id FROM access_equipment_pools WHERE venue_id = ? AND kind = ?",
            (int(venue["id"]), kind),
        ).fetchone()
        if existing is None:
            cursor = conn.execute(
                "INSERT INTO access_equipment_pools (venue_id, kind, total_count,"
                " notes) VALUES (?, ?, ?, ?)",
                (
                    int(venue["id"]),
                    kind,
                    total_count,
                    clean_text(notes, "notes", max_length=500, allow_empty=True),
                ),
            )
            pool_id = int(cursor.lastrowid or 0)
        else:
            pool_id = int(existing["id"])
            peak = _peak_allocated(conn, pool_id)
            if total_count < peak:
                raise ConflictError(
                    f"{venue_code} {kind} pool has {peak} unit(s) allocated at"
                    f" peak; it cannot shrink to {total_count}",
                    code="pool_below_allocations",
                )
            conn.execute(
                "UPDATE access_equipment_pools SET total_count = ?, notes = ?" " WHERE id = ?",
                (
                    total_count,
                    clean_text(notes, "notes", max_length=500, allow_empty=True),
                    pool_id,
                ),
            )
        audit.record(
            conn,
            actor,
            "access.pool_set",
            "access_equipment_pool",
            pool_id,
            {"venue": venue_code, "kind": kind, "total": total_count},
        )
    return _pool_view(conn, pool_id)


def list_pools(conn: sqlite3.Connection, *, venue_code: str | None = None) -> list[dict[str, Any]]:
    """List equipment pools with their peak committed allocation."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM access_equipment_pools {where} ORDER BY venue_id, kind",
        params,
    ).fetchall()
    pools = []
    for row in rows:
        pool = _pool_view(conn, int(row["id"]))
        pool["peak_allocated"] = _peak_allocated(conn, int(row["id"]))
        pools.append(pool)
    return pools


def _allocation_view(conn: sqlite3.Connection, allocation_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, p.kind AS equipment_kind, v.code AS venue_code,
               ap.kind AS provision_kind, ap.performance_id,
               pf.starts_at AS curtain, pr.code AS production_code
          FROM access_equipment_allocations a
          JOIN access_equipment_pools p ON p.id = a.pool_id
          JOIN venues v ON v.id = p.venue_id
          JOIN access_provisions ap ON ap.id = a.provision_id
          JOIN performances pf ON pf.id = ap.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE a.id = ?
        """,
        (allocation_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"equipment allocation #{allocation_id} not found",
            code="allocation_not_found",
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def allocate_equipment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    provision_id: int,
    equipment_kind: str,
    quantity: int,
) -> dict[str, Any]:
    """Allocate pool units to a provision, honouring overlaps.

    The pool is the one at the performance's venue. Units committed
    to provisions whose performance windows overlap this one (runtime
    plus intervals) count against the pool; back-to-back performances
    can reuse the same units.
    """
    _choice(equipment_kind, EQUIPMENT_KINDS, "equipment_kind")
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    with mutate(conn):
        provision = _provision_view(conn, provision_id)
        if provision["status"] not in ("planned", "confirmed"):
            raise StateError(
                f"provision #{provision_id} is {provision['status']};"
                " equipment cannot be allocated to it",
                code="provision_state",
            )
        performance = boxoffice.get_performance(conn, int(provision["performance_id"]))
        start, end = _performance_window(performance)
        pool_row = conn.execute(
            "SELECT id, total_count FROM access_equipment_pools" " WHERE venue_id = ? AND kind = ?",
            (int(provision["venue_id"]), equipment_kind),
        ).fetchone()
        if pool_row is None:
            raise NotFoundError(
                f"venue {provision['venue_code']} has no {equipment_kind} pool",
                code="pool_not_found",
            )
        pool_id = int(pool_row["id"])
        existing = conn.execute(
            "SELECT id FROM access_equipment_allocations"
            " WHERE provision_id = ? AND pool_id = ? AND status = 'allocated'",
            (provision_id, pool_id),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"provision #{provision_id} already holds {equipment_kind}"
                f" allocation #{existing['id']}; release it first",
                code="allocation_exists",
            )
        committed = sum(
            units
            for other_start, other_end, units in _allocation_windows(conn, pool_id)
            if other_start < end and start < other_end
        )
        if committed + quantity > int(pool_row["total_count"]):
            raise ConflictError(
                f"{provision['venue_code']} {equipment_kind} pool holds"
                f" {pool_row['total_count']} unit(s); {committed} are committed"
                f" to overlapping performances, so {quantity} more do not fit",
                code="equipment_shortage",
            )
        cursor = conn.execute(
            "INSERT INTO access_equipment_allocations (provision_id, pool_id,"
            " quantity) VALUES (?, ?, ?)",
            (provision_id, pool_id, quantity),
        )
        allocation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "access.equipment_allocate",
            "access_equipment_allocation",
            allocation_id,
            {"provision": provision_id, "kind": equipment_kind, "quantity": quantity},
        )
    return _allocation_view(conn, allocation_id)


def release_equipment(conn: sqlite3.Connection, actor: str, allocation_id: int) -> dict[str, Any]:
    """Release an allocation back to its pool."""
    with mutate(conn):
        allocation = _allocation_view(conn, allocation_id)
        if allocation["status"] != "allocated":
            raise StateError(
                f"allocation #{allocation_id} is {allocation['status']}",
                code="allocation_state",
            )
        conn.execute(
            "UPDATE access_equipment_allocations SET status = 'released'" " WHERE id = ?",
            (allocation_id,),
        )
        audit.record(
            conn,
            actor,
            "access.equipment_release",
            "access_equipment_allocation",
            allocation_id,
            {},
        )
    return _allocation_view(conn, allocation_id)


def list_allocations(
    conn: sqlite3.Connection,
    *,
    provision_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List equipment allocations, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if provision_id is not None:
        _provision_view(conn, provision_id)
        clauses.append("a.provision_id = ?")
        params.append(provision_id)
    if status is not None:
        _choice(status, ("allocated", "released"), "status")
        clauses.append("a.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT a.id FROM access_equipment_allocations a {where} ORDER BY a.id",
        params,
    ).fetchall()
    return [_allocation_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def coverage(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Which performances of a production carry which access kinds."""
    production = productions.get_production(conn, production_code)
    performances = conn.execute(
        "SELECT id, starts_at, kind, status FROM performances"
        " WHERE production_id = ? AND status != 'cancelled' ORDER BY starts_at",
        (int(production["id"]),),
    ).fetchall()
    rows: list[dict[str, Any]] = []
    counts = {kind: 0 for kind in PROVISION_KINDS}
    for performance in performances:
        kinds = [
            str(row["kind"])
            for row in conn.execute(
                "SELECT kind FROM access_provisions WHERE performance_id = ?"
                " AND status != 'cancelled' ORDER BY kind",
                (int(performance["id"]),),
            ).fetchall()
        ]
        for kind in kinds:
            counts[kind] += 1
        rows.append(
            {
                "performance_id": int(performance["id"]),
                "curtain": performance["starts_at"],
                "performance_kind": performance["kind"],
                "status": performance["status"],
                "provision_kinds": kinds,
            }
        )
    total = len(rows)
    percentages = {
        kind: (round(100.0 * count / total, 1) if total else 0.0) for kind, count in counts.items()
    }
    return {
        "production_code": production["code"],
        "performances_total": total,
        "performances": rows,
        "counts_by_kind": counts,
        "percent_by_kind": percentages,
    }


def unmet_demand(conn: sqlite3.Connection) -> dict[str, Any]:
    """Waitlisted and declined demand, by kind, with the requests."""
    rows = conn.execute(
        """
        SELECT r.id FROM access_requests r
         WHERE r.status IN ('waitlisted', 'declined') ORDER BY r.id
        """
    ).fetchall()
    requests = [_request_view(conn, int(row["id"])) for row in rows]
    by_kind: dict[str, dict[str, int]] = {}
    for request in requests:
        bucket = by_kind.setdefault(
            str(request["provision_kind"]),
            {"waitlisted_requests": 0, "waitlisted_seats": 0, "declined_requests": 0},
        )
        if request["status"] == "waitlisted":
            bucket["waitlisted_requests"] += 1
            bucket["waitlisted_seats"] += int(request["seats_requested"])
        else:
            bucket["declined_requests"] += 1
    return {"by_kind": by_kind, "requests": requests}


def upcoming_unconfirmed(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 14
) -> list[dict[str, Any]]:
    """Planned provisions whose curtain falls in the window from as_of."""
    moment = parse_datetime(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    horizon = moment + timedelta(days=within_days)
    rows = conn.execute(
        """
        SELECT ap.id FROM access_provisions ap
          JOIN performances pf ON pf.id = ap.performance_id
         WHERE ap.status = 'planned' AND pf.status != 'cancelled'
           AND pf.starts_at >= ? AND pf.starts_at <= ?
         ORDER BY pf.starts_at, ap.kind
        """,
        (format_datetime(moment), format_datetime(horizon)),
    ).fetchall()
    return [_provision_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------- providers and bookings

PROVIDER_STATUSES = ("active", "inactive")
BOOKING_STATUSES = ("requested", "confirmed", "delivered", "cancelled")
BOOKING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("confirmed", "cancelled"),
    "confirmed": ("delivered", "cancelled"),
    "delivered": (),
    "cancelled": (),
}
MAX_FEE_CENTS = 100_000_000


def booking_cancellation_fee_cents(fee_cents: int, days_before: int, *, confirmed: bool) -> int:
    """Forfeit for cancelling a provider booking.

    A merely requested booking cancels free. A confirmed one: 14+
    days before curtain free, 7-13 half the fee, inside a week the
    whole fee — the provider turned other work away.
    """
    if not confirmed or days_before >= 14:
        return 0
    if days_before >= 7:
        return apply_bp(fee_cents, 5_000)
    return fee_cents


def _provider_view(conn: sqlite3.Connection, provider_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM access_providers WHERE id = ?", (provider_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"access provider #{provider_id} not found", code="provider_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["kinds"] = [
        str(r["kind"])
        for r in conn.execute(
            "SELECT kind FROM access_provider_kinds WHERE provider_id = ? ORDER BY kind",
            (provider_id,),
        ).fetchall()
    ]
    return result


def get_provider(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one access provider by code, with the kinds they cover."""
    row = conn.execute(
        "SELECT id FROM access_providers WHERE code = ?", (clean_code(code, "provider code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"access provider {code} not found", code="provider_not_found")
    return _provider_view(conn, int(row["id"]))


def add_provider(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    email: str,
    kinds: tuple[str, ...],
    prep_minutes: int = 60,
    turnaround_minutes: int = 30,
    min_lead_days: int = 7,
) -> dict[str, Any]:
    """Register an access provider (captioner, interpreter, describer...).

    ``prep_minutes`` is how long before the service starts they must
    be in the building, ``turnaround_minutes`` how long after the
    performance ends before they can start elsewhere, and
    ``min_lead_days`` the shortest notice they accept a booking at.
    """
    provider_code = clean_code(code, "provider code")
    if not kinds:
        raise ValidationError("a provider must cover at least one kind", code="no_kinds")
    for kind in kinds:
        _choice(kind, PROVISION_KINDS, "kind")
    bounded_int(prep_minutes, "prep_minutes", minimum=0, maximum=720)
    bounded_int(turnaround_minutes, "turnaround_minutes", minimum=0, maximum=720)
    bounded_int(min_lead_days, "min_lead_days", minimum=0, maximum=365)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM access_providers WHERE code = ?", (provider_code,)
        ).fetchone():
            raise ConflictError(f"provider {provider_code} already exists", code="provider_exists")
        cursor = conn.execute(
            "INSERT INTO access_providers (code, name, email, prep_minutes,"
            " turnaround_minutes, min_lead_days) VALUES (?, ?, ?, ?, ?, ?)",
            (
                provider_code,
                clean_text(name, "name"),
                clean_email(email, "email"),
                prep_minutes,
                turnaround_minutes,
                min_lead_days,
            ),
        )
        provider_id = int(cursor.lastrowid or 0)
        for kind in sorted(set(kinds)):
            conn.execute(
                "INSERT INTO access_provider_kinds (provider_id, kind) VALUES (?, ?)",
                (provider_id, kind),
            )
        audit.record(
            conn,
            actor,
            "access.provider_add",
            "access_provider",
            provider_id,
            {"code": provider_code, "kinds": sorted(set(kinds))},
        )
    return _provider_view(conn, provider_id)


def list_providers(
    conn: sqlite3.Connection, *, status: str | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    """Providers, optionally filtered by status or covered kind."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("p.status = ?")
        params.append(_choice(status, PROVIDER_STATUSES, "status"))
    if kind is not None:
        _choice(kind, PROVISION_KINDS, "kind")
        clauses.append(
            "EXISTS (SELECT 1 FROM access_provider_kinds k"
            " WHERE k.provider_id = p.id AND k.kind = ?)"
        )
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT p.id FROM access_providers p {where} ORDER BY p.code", params
    ).fetchall()
    return [_provider_view(conn, int(row["id"])) for row in rows]


def set_provider_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Activate/deactivate a provider; deactivation refuses live bookings."""
    _choice(status, PROVIDER_STATUSES, "status")
    with mutate(conn):
        provider = get_provider(conn, code)
        if provider["status"] == status:
            raise StateError(f"provider {provider['code']} is already {status}", code="no_change")
        if status == "inactive":
            live = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM access_provider_bookings"
                    " WHERE provider_id = ? AND status IN ('requested', 'confirmed')",
                    (provider["id"],),
                ).fetchone()["n"]
            )
            if live:
                raise StateError(
                    f"provider {provider['code']} has {live} live booking(s);"
                    " cancel or deliver them first",
                    code="provider_has_bookings",
                )
        conn.execute(
            "UPDATE access_providers SET status = ? WHERE id = ?", (status, provider["id"])
        )
        audit.record(
            conn,
            actor,
            "access.provider_status",
            "access_provider",
            int(provider["id"]),
            {"code": provider["code"], "status": status},
        )
    return _provider_view(conn, int(provider["id"]))


def _booking_view(conn: sqlite3.Connection, booking_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT b.*, p.code AS provider_code, p.name AS provider_name,
               ap.kind AS provision_kind, ap.performance_id,
               pf.starts_at AS curtain, pr.code AS production_code,
               (SELECT COALESCE(SUM(amount_cents), 0)
                  FROM access_provider_payments pay
                 WHERE pay.booking_id = b.id) AS paid_cents
          FROM access_provider_bookings b
          JOIN access_providers p ON p.id = b.provider_id
          JOIN access_provisions ap ON ap.id = b.provision_id
          JOIN performances pf ON pf.id = ap.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"provider booking #{booking_id} not found", code="booking_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    owed = (
        int(result["cancellation_fee_cents"])
        if result["status"] == "cancelled"
        else int(result["fee_cents"])
    )
    result["owed_cents"] = owed
    result["balance_cents"] = owed - int(result["paid_cents"])
    return result


def get_booking(conn: sqlite3.Connection, booking_id: int) -> dict[str, Any]:
    """Fetch one provider booking with its payment balance."""
    return _booking_view(conn, booking_id)


def _booking_window(
    provider: dict[str, Any], provision: dict[str, Any], performance: dict[str, Any]
) -> tuple[datetime, datetime]:
    """When the provider is committed: prep before, turnaround after."""
    service_start = parse_datetime(str(provision["starts_at"]))
    _curtain, show_end = _performance_window(performance)
    return (
        service_start - timedelta(minutes=int(provider["prep_minutes"])),
        show_end + timedelta(minutes=int(provider["turnaround_minutes"])),
    )


def book_provider(
    conn: sqlite3.Connection,
    actor: str,
    *,
    provision_id: int,
    provider_code: str,
    fee_cents: int,
    booked_at: str | None = None,
) -> dict[str, Any]:
    """Request a provider for a provision, checking skill, lead and clashes.

    The provider must cover the provision's kind, be active, and be
    booked at least their minimum lead time before curtain. Their
    committed window (prep before the service, turnaround after the
    show) may not overlap any other live booking — a requested
    booking already holds the provider, so nobody is double-promised.
    """
    bounded_int(fee_cents, "fee_cents", minimum=0, maximum=MAX_FEE_CENTS)
    with mutate(conn):
        provision = _provision_view(conn, provision_id)
        if provision["status"] not in ("planned", "confirmed"):
            raise StateError(
                f"provision #{provision_id} is {provision['status']};"
                " providers cannot be booked for it",
                code="provision_state",
            )
        provider = get_provider(conn, provider_code)
        if provider["status"] != "active":
            raise StateError(f"provider {provider['code']} is inactive", code="provider_inactive")
        if provision["kind"] not in provider["kinds"]:
            raise ValidationError(
                f"provider {provider['code']} does not cover {provision['kind']}"
                f" (covers: {', '.join(provider['kinds'])})",
                code="kind_not_covered",
            )
        moment = (
            parse_datetime(booked_at, "booked_at")
            if booked_at is not None
            else datetime.now().replace(second=0, microsecond=0)
        )
        curtain = parse_datetime(str(provision["curtain"]))
        lead_deadline = curtain - timedelta(days=int(provider["min_lead_days"]))
        if moment > lead_deadline:
            raise ConflictError(
                f"provider {provider['code']} needs {provider['min_lead_days']} day(s)"
                f" notice; curtain {provision['curtain']} is too soon",
                code="lead_time",
            )
        performance = boxoffice.get_performance(conn, int(provision["performance_id"]))
        start, end = _booking_window(provider, provision, performance)
        duplicate = conn.execute(
            "SELECT id FROM access_provider_bookings WHERE provision_id = ?"
            " AND provider_id = ? AND status IN ('requested', 'confirmed')",
            (provision_id, provider["id"]),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"provider {provider['code']} already holds booking"
                f" #{duplicate['id']} on provision #{provision_id}",
                code="booking_exists",
            )
        others = conn.execute(
            "SELECT b.id, ap.start_offset_minutes, pf.starts_at AS curtain,"
            " pr.runtime_minutes, pr.intervals"
            " FROM access_provider_bookings b"
            " JOIN access_provisions ap ON ap.id = b.provision_id"
            " JOIN performances pf ON pf.id = ap.performance_id"
            " JOIN productions pr ON pr.id = pf.production_id"
            " WHERE b.provider_id = ? AND b.status IN ('requested', 'confirmed')",
            (provider["id"],),
        ).fetchall()
        for other in others:
            other_curtain = parse_datetime(str(other["curtain"]))
            offset = other["start_offset_minutes"]
            service_start = (
                other_curtain - timedelta(minutes=int(offset))
                if offset is not None
                else other_curtain
            )
            other_start = service_start - timedelta(minutes=int(provider["prep_minutes"]))
            minutes = boxoffice.performance_minutes(dict(other))
            other_end = (
                other_curtain
                + timedelta(minutes=minutes)
                + timedelta(minutes=int(provider["turnaround_minutes"]))
            )
            if start < other_end and other_start < end:
                raise ConflictError(
                    f"provider {provider['code']} is already committed to booking"
                    f" #{other['id']} at that time (prep and turnaround included)",
                    code="provider_clash",
                )
        cursor = conn.execute(
            "INSERT INTO access_provider_bookings (provision_id, provider_id,"
            " fee_cents, booked_at) VALUES (?, ?, ?, ?)",
            (provision_id, provider["id"], fee_cents, format_datetime(moment)),
        )
        booking_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "access.provider_book",
            "access_provider_booking",
            booking_id,
            {"provision": provision_id, "provider": provider["code"], "fee_cents": fee_cents},
        )
    return _booking_view(conn, booking_id)


def list_bookings(
    conn: sqlite3.Connection,
    *,
    provider_code: str | None = None,
    provision_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Provider bookings, optionally filtered, in curtain order."""
    clauses: list[str] = []
    params: list[Any] = []
    if provider_code is not None:
        clauses.append("b.provider_id = ?")
        params.append(int(get_provider(conn, provider_code)["id"]))
    if provision_id is not None:
        _provision_view(conn, provision_id)
        clauses.append("b.provision_id = ?")
        params.append(provision_id)
    if status is not None:
        clauses.append("b.status = ?")
        params.append(_choice(status, BOOKING_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT b.id FROM access_provider_bookings b"
        " JOIN access_provisions ap ON ap.id = b.provision_id"
        " JOIN performances pf ON pf.id = ap.performance_id"
        f" {where} ORDER BY pf.starts_at, b.id",
        params,
    ).fetchall()
    return [_booking_view(conn, int(row["id"])) for row in rows]


def set_booking_status(
    conn: sqlite3.Connection,
    actor: str,
    booking_id: int,
    status: str,
    *,
    on: str | None = None,
) -> dict[str, Any]:
    """Confirm, deliver or cancel a provider booking.

    Confirming requires the provision itself confirmed; delivering
    requires it delivered, so the paperwork follows the show.
    Cancelling a confirmed booking forfeits on the tiered scale by
    days before curtain (``on`` is the cancellation date).
    """
    _choice(status, BOOKING_STATUSES, "status")
    with mutate(conn):
        booking = _booking_view(conn, booking_id)
        current = str(booking["status"])
        if status not in BOOKING_TRANSITIONS[current]:
            raise StateError(
                f"booking #{booking_id} is {current}; it cannot become {status}",
                code="booking_state",
            )
        provision = _provision_view(conn, int(booking["provision_id"]))
        fee = 0
        if status == "confirmed" and provision["status"] != "confirmed":
            raise StateError(
                f"provision #{provision['id']} is {provision['status']};"
                " confirm the provision before its provider",
                code="provision_not_confirmed",
            )
        if status == "delivered" and provision["status"] != "delivered":
            raise StateError(
                f"provision #{provision['id']} is {provision['status']};"
                " deliver the provision before its provider booking",
                code="provision_not_delivered",
            )
        if status == "cancelled":
            if on is None:
                raise ValidationError(
                    "cancelling a booking needs the cancellation date (on)",
                    code="cancel_date_required",
                )
            cancelled_on = parse_date(on, "on")
            curtain_day = date.fromisoformat(str(booking["curtain"])[:10])
            fee = booking_cancellation_fee_cents(
                int(booking["fee_cents"]),
                (curtain_day - cancelled_on).days,
                confirmed=current == "confirmed",
            )
        conn.execute(
            "UPDATE access_provider_bookings SET status = ?,"
            " cancellation_fee_cents = ? WHERE id = ?",
            (status, fee, booking_id),
        )
        audit.record(
            conn,
            actor,
            "access.booking_status",
            "access_provider_booking",
            booking_id,
            {"from": current, "to": status, "cancellation_fee_cents": fee},
        )
    return _booking_view(conn, booking_id)


def invoice_booking(
    conn: sqlite3.Connection, actor: str, booking_id: int, *, invoiced_on: str, reference: str
) -> dict[str, Any]:
    """Record the provider's invoice for a delivered or forfeited booking."""
    with mutate(conn):
        booking = _booking_view(conn, booking_id)
        if booking["invoiced_on"] is not None:
            raise StateError(f"booking #{booking_id} is already invoiced", code="already_invoiced")
        invoiceable = booking["status"] == "delivered" or (
            booking["status"] == "cancelled" and int(booking["cancellation_fee_cents"]) > 0
        )
        if not invoiceable:
            raise StateError(
                f"booking #{booking_id} is {booking['status']}; only delivered"
                " bookings (or cancelled ones with a forfeit) can be invoiced",
                code="not_invoiceable",
            )
        invoiced = parse_date(invoiced_on, "invoiced_on")
        conn.execute(
            "UPDATE access_provider_bookings SET invoiced_on = ?,"
            " invoice_reference = ? WHERE id = ?",
            (
                invoiced.isoformat(),
                clean_text(reference, "reference", max_length=60),
                booking_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "access.booking_invoice",
            "access_provider_booking",
            booking_id,
            {"owed_cents": booking["owed_cents"]},
        )
    return _booking_view(conn, booking_id)


def pay_booking(
    conn: sqlite3.Connection,
    actor: str,
    booking_id: int,
    *,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Pay an invoiced booking, never beyond what is owed."""
    with mutate(conn):
        booking = _booking_view(conn, booking_id)
        bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_FEE_CENTS)
        paid = parse_date(paid_on, "paid_on")
        if booking["invoiced_on"] is None:
            raise StateError(
                f"booking #{booking_id} has no invoice yet; invoice before paying",
                code="not_invoiced",
            )
        if amount_cents > int(booking["balance_cents"]):
            raise ConflictError(
                f"booking #{booking_id} has {booking['balance_cents']}c outstanding;"
                f" {amount_cents}c overpays it",
                code="overpayment",
            )
        cursor = conn.execute(
            "INSERT INTO access_provider_payments (booking_id, amount_cents,"
            " paid_on, reference) VALUES (?, ?, ?, ?)",
            (
                booking_id,
                amount_cents,
                paid.isoformat(),
                clean_text(reference, "reference", max_length=60, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "access.booking_pay",
            "access_provider_booking",
            booking_id,
            {"amount_cents": amount_cents},
        )
        payment_id = int(cursor.lastrowid or 0)
    result = _booking_view(conn, booking_id)
    result["payment_id"] = payment_id
    return result


# ------------------------------------------------------- targets and costs


def set_coverage_target(
    conn: sqlite3.Connection, actor: str, production_code: str, kind: str, target_bp: int
) -> dict[str, Any]:
    """Set the share of a production's performances that should carry a kind."""
    _choice(kind, PROVISION_KINDS, "kind")
    bounded_int(target_bp, "target_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        conn.execute(
            "INSERT INTO access_coverage_targets (production_id, kind, target_bp)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT (production_id, kind) DO UPDATE SET target_bp = excluded.target_bp",
            (production["id"], kind, target_bp),
        )
        audit.record(
            conn,
            actor,
            "access.coverage_target",
            "production",
            int(production["id"]),
            {"kind": kind, "target_bp": target_bp},
        )
    return {
        "production_code": production["code"],
        "kind": kind,
        "target_bp": target_bp,
    }


def coverage_gaps(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Coverage against target per kind, with the shortfall in performances."""
    report = coverage(conn, production_code)
    production = productions.get_production(conn, production_code)
    targets = {
        str(row["kind"]): int(row["target_bp"])
        for row in conn.execute(
            "SELECT kind, target_bp FROM access_coverage_targets WHERE production_id = ?",
            (production["id"],),
        ).fetchall()
    }
    total = int(report["performances_total"])
    rows: list[dict[str, Any]] = []
    for kind in PROVISION_KINDS:
        count = int(report["counts_by_kind"][kind])
        target_bp = targets.get(kind)
        needed = None
        shortfall = None
        if target_bp is not None:
            needed = -(-total * target_bp // 10_000)
            shortfall = max(0, needed - count)
        rows.append(
            {
                "kind": kind,
                "performances_with": count,
                "performances_total": total,
                "percent": report["percent_by_kind"][kind],
                "target_bp": target_bp,
                "performances_needed": needed,
                "shortfall": shortfall,
            }
        )
    return {
        "production_code": report["production_code"],
        "performances_total": total,
        "kinds": rows,
    }


def provider_workload(
    conn: sqlite3.Connection, *, provider_code: str | None = None
) -> list[dict[str, Any]]:
    """Per-provider bookings, fees invoiced/paid and what is outstanding."""
    providers = [get_provider(conn, provider_code)] if provider_code else list_providers(conn)
    report: list[dict[str, Any]] = []
    for provider in providers:
        bookings = list_bookings(conn, provider_code=str(provider["code"]))
        by_status = {status: 0 for status in BOOKING_STATUSES}
        for booking in bookings:
            by_status[str(booking["status"])] += 1
        invoiced = [b for b in bookings if b["invoiced_on"] is not None]
        report.append(
            {
                "provider_code": provider["code"],
                "provider_name": provider["name"],
                "status": provider["status"],
                "kinds": provider["kinds"],
                "bookings_by_status": by_status,
                "fees_owed_cents": sum(int(b["owed_cents"]) for b in invoiced),
                "paid_cents": sum(int(b["paid_cents"]) for b in bookings),
                "outstanding_cents": sum(int(b["balance_cents"]) for b in invoiced),
                "upcoming_confirmed": [
                    {
                        "booking_id": b["id"],
                        "provision_kind": b["provision_kind"],
                        "production_code": b["production_code"],
                        "curtain": b["curtain"],
                        "fee_cents": b["fee_cents"],
                    }
                    for b in bookings
                    if b["status"] == "confirmed"
                ],
            }
        )
    return report


def production_costs(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """What access provision costs one production, by kind and in total."""
    production = productions.get_production(conn, production_code)
    rows = conn.execute(
        "SELECT b.id FROM access_provider_bookings b"
        " JOIN access_provisions ap ON ap.id = b.provision_id"
        " JOIN performances pf ON pf.id = ap.performance_id"
        " WHERE pf.production_id = ? ORDER BY pf.starts_at, b.id",
        (production["id"],),
    ).fetchall()
    bookings = [_booking_view(conn, int(row["id"])) for row in rows]
    by_kind: dict[str, dict[str, int]] = {}
    for booking in bookings:
        bucket = by_kind.setdefault(
            str(booking["provision_kind"]),
            {"bookings": 0, "owed_cents": 0, "paid_cents": 0, "outstanding_cents": 0},
        )
        bucket["bookings"] += 1
        if booking["invoiced_on"] is not None:
            bucket["owed_cents"] += int(booking["owed_cents"])
            bucket["outstanding_cents"] += int(booking["balance_cents"])
        bucket["paid_cents"] += int(booking["paid_cents"])
    invoiced = [b for b in bookings if b["invoiced_on"] is not None]
    return {
        "production_code": production["code"],
        "bookings": bookings,
        "by_kind": by_kind,
        "owed_cents": sum(int(b["owed_cents"]) for b in invoiced),
        "paid_cents": sum(int(b["paid_cents"]) for b in bookings),
        "outstanding_cents": sum(int(b["balance_cents"]) for b in invoiced),
        "committed_cents": sum(
            int(b["fee_cents"]) for b in bookings if b["status"] in ("requested", "confirmed")
        ),
    }
