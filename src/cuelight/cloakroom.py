"""Cloakroom deposits and the lost-property cupboard.

Two front-of-house money-and-trust workflows share one module because
they share staff, space and the end-of-night sweep.

**Cloakroom points** sit at a venue with a hook/rail capacity counted
in items, a separate valuables safe capacity, a per-item fee, a higher
valuables fee, a lost-ticket surcharge and a per-day storage fee with
a cap (all integer USD cents). A **deposit** takes a ticket code that
must be unique among open deposits, an item category and count, an
owner name and description, and optionally the performance the patron
is attending; capacity and safe space are enforced at the door, not
discovered at the interval. Collection needs the ticket code, and
valuables additionally need an ID-check note. A patron who has lost
their ticket goes through a claim: description on record, approval by
a named manager who is not the person who took the claim, surcharge
added, then collection. Deposits still open hours after deposit are
swept to ``uncollected`` and accrue storage per started day, capped,
settled when finally collected.

**Lost property** is the found-item register: where it was found
(venue, optionally stage/performance), category, description, finder.
Cash is counted by two people — the recorder and a different verifier
— and released exact to the cent. Identity documents and perishables
get short retention; everything else follows the per-category
retention table. A **claim** records claimant, proof description and
the ID reference seen; release needs an approved claim, and approval
is not the claimant's to give. **Disposal** needs retention elapsed
and an approver who is not the recorder, with method rules: documents
only go back to the issuing authority or are destroyed, cash is never
auctioned or destroyed here, auction proceeds are recorded in cents.

Reports: point occupancy, uncollected aging with accrued storage,
lost-property inventory by status/category, fee and proceeds totals,
and the overdue-disposal list.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, boxoffice, venues
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

POINT_STATUSES = ("open", "closed")
DEPOSIT_CATEGORIES = ("coat", "bag", "umbrella", "valuables", "other")
DEPOSIT_STATUSES = ("deposited", "lost_ticket_claim", "uncollected", "collected")
OPEN_DEPOSIT_STATUSES = ("deposited", "lost_ticket_claim", "uncollected")
FOUND_CATEGORIES = (
    "clothing",
    "bag",
    "umbrella",
    "electronics",
    "jewellery",
    "cash",
    "documents",
    "perishable",
    "other",
)
FOUND_STATUSES = ("stored", "claimed", "disposed", "donated")
CLAIM_STATUSES = ("pending", "approved", "rejected", "released")
DISPOSAL_METHODS = ("donate", "auction", "destroy", "return_to_authority")
# Days a found item is kept before it may be disposed of, by category.
RETENTION_DAYS = {
    "perishable": 1,
    "documents": 7,
    "cash": 90,
    "electronics": 60,
    "jewellery": 90,
    "clothing": 30,
    "bag": 30,
    "umbrella": 14,
    "other": 30,
}


# ------------------------------------------------------------------- points


def _point_row(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT p.*, v.code AS venue_code FROM cloakroom_points p"
        " JOIN venues v ON v.id = p.venue_id WHERE p.venue_id = ? AND p.code = ?",
        (venue["id"], clean_code(code, "point code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"cloakroom point {code} not found at venue {venue_code}",
            code="point_not_found",
        )
    return dict(row)


def _occupancy(conn: sqlite3.Connection, point_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(item_count), 0) AS items,"
        " COALESCE(SUM(CASE WHEN category = 'valuables' THEN item_count ELSE 0 END), 0)"
        " AS safe_items, COUNT(*) AS deposits FROM cloakroom_deposits"
        " WHERE point_id = ? AND status IN ('deposited', 'lost_ticket_claim',"
        " 'uncollected')",
        (point_id,),
    ).fetchone()
    return {
        "open_deposits": int(row["deposits"]),
        "items_stored": int(row["items"]),
        "safe_items_stored": int(row["safe_items"]),
    }


def _point_view(conn: sqlite3.Connection, point: dict[str, Any]) -> dict[str, Any]:
    view = dict(point)
    view.update(_occupancy(conn, int(point["id"])))
    view["items_free"] = int(point["capacity_items"]) - view["items_stored"]
    view["safe_free"] = int(point["safe_capacity"]) - view["safe_items_stored"]
    return view


def add_point(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    code: str,
    name: str,
    capacity_items: int,
    safe_capacity: int = 0,
    fee_cents: int = 0,
    valuables_fee_cents: int = 0,
    lost_ticket_surcharge_cents: int = 0,
    storage_fee_cents_per_day: int = 0,
    storage_cap_cents: int = 0,
) -> dict[str, Any]:
    """Open a cloakroom point at a venue with its fee schedule."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        point_code = clean_code(code, "point code")
        bounded_int(capacity_items, "capacity_items", minimum=1, maximum=100_000)
        bounded_int(safe_capacity, "safe_capacity", minimum=0, maximum=capacity_items)
        for field, value in (
            ("fee_cents", fee_cents),
            ("valuables_fee_cents", valuables_fee_cents),
            ("lost_ticket_surcharge_cents", lost_ticket_surcharge_cents),
            ("storage_fee_cents_per_day", storage_fee_cents_per_day),
            ("storage_cap_cents", storage_cap_cents),
        ):
            bounded_int(value, field, minimum=0, maximum=1_000_000)
        if storage_fee_cents_per_day and not storage_cap_cents:
            raise ValidationError(
                "a storage fee needs a cap (storage_cap_cents)", code="storage_cap_required"
            )
        if conn.execute(
            "SELECT id FROM cloakroom_points WHERE venue_id = ? AND code = ?",
            (venue["id"], point_code),
        ).fetchone():
            raise ConflictError(f"point {point_code} already exists", code="point_exists")
        cursor = conn.execute(
            "INSERT INTO cloakroom_points (venue_id, code, name, capacity_items,"
            " safe_capacity, fee_cents, valuables_fee_cents,"
            " lost_ticket_surcharge_cents, storage_fee_cents_per_day, storage_cap_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                venue["id"],
                point_code,
                clean_text(name, "name"),
                capacity_items,
                safe_capacity,
                fee_cents,
                valuables_fee_cents,
                lost_ticket_surcharge_cents,
                storage_fee_cents_per_day,
                storage_cap_cents,
            ),
        )
        audit.record(
            conn,
            actor,
            "cloakroom.point_add",
            "cloakroom_point",
            int(cursor.lastrowid or 0),
            {"venue": venue["code"], "code": point_code, "capacity": capacity_items},
        )
    return get_point(conn, venue_code, point_code)


def get_point(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    """One point with live occupancy."""
    return _point_view(conn, _point_row(conn, venue_code, code))


def list_points(conn: sqlite3.Connection, venue_code: str) -> list[dict[str, Any]]:
    """Points at a venue with occupancy."""
    venue = venues.get_venue(conn, venue_code)
    rows = conn.execute(
        "SELECT p.*, v.code AS venue_code FROM cloakroom_points p"
        " JOIN venues v ON v.id = p.venue_id WHERE p.venue_id = ? ORDER BY p.code",
        (venue["id"],),
    ).fetchall()
    return [_point_view(conn, row) for row in rows_list(rows)]


def set_point_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, code: str, status: str
) -> dict[str, Any]:
    """Open/close a point; closing needs an empty rail."""
    _choice(status, POINT_STATUSES, "status")
    with mutate(conn):
        point = _point_row(conn, venue_code, code)
        if point["status"] == status:
            raise StateError(f"point {point['code']} is already {status}", code="no_change")
        if status == "closed" and _occupancy(conn, int(point["id"]))["open_deposits"]:
            raise StateError(
                f"point {point['code']} still holds open deposits", code="point_not_empty"
            )
        conn.execute("UPDATE cloakroom_points SET status = ? WHERE id = ?", (status, point["id"]))
        audit.record(
            conn,
            actor,
            "cloakroom.point_status",
            "cloakroom_point",
            int(point["id"]),
            {"from": point["status"], "to": status},
        )
    return get_point(conn, venue_code, code)


# ----------------------------------------------------------------- deposits


def _deposit_view(row: dict[str, Any]) -> dict[str, Any]:
    view = dict(row)
    view["total_due_cents"] = (
        int(row["fee_cents"]) + int(row["surcharge_cents"]) + int(row["storage_fee_cents"])
    )
    return view


def _deposit_row(conn: sqlite3.Connection, deposit_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, p.code AS point_code, v.code AS venue_code"
        " FROM cloakroom_deposits d JOIN cloakroom_points p ON p.id = d.point_id"
        " JOIN venues v ON v.id = p.venue_id WHERE d.id = ?",
        (deposit_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"deposit {deposit_id} not found", code="deposit_not_found")
    return _deposit_view(dict(row))


def get_deposit(conn: sqlite3.Connection, deposit_id: int) -> dict[str, Any]:
    """One deposit with its total due."""
    return _deposit_row(conn, deposit_id)


def deposit(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    point_code: str,
    *,
    ticket_code: str,
    category: str,
    item_count: int = 1,
    owner_name: str = "",
    description: str = "",
    performance_id: int | None = None,
    deposited_at: str,
) -> dict[str, Any]:
    """Take items into the cloakroom against a ticket."""
    with mutate(conn):
        point = _point_row(conn, venue_code, point_code)
        if point["status"] != "open":
            raise StateError(f"point {point['code']} is closed", code="point_closed")
        _choice(category, DEPOSIT_CATEGORIES, "category")
        bounded_int(item_count, "item_count", minimum=1, maximum=100)
        ticket = clean_code(ticket_code, "ticket code")
        when = parse_datetime(deposited_at, "deposited_at")
        if performance_id is not None:
            performance = boxoffice.get_performance(conn, performance_id)
            if str(performance["venue_code"]) != str(point["venue_code"]):
                raise ValidationError(
                    "performance is at a different venue than the cloakroom point",
                    code="performance_venue_mismatch",
                )
        fee = (
            int(point["valuables_fee_cents"])
            if category == "valuables"
            else int(point["fee_cents"])
        ) * item_count
        occupancy = _occupancy(conn, int(point["id"]))
        if occupancy["items_stored"] + item_count > int(point["capacity_items"]):
            raise ConflictError(
                f"point {point['code']} is full"
                f" ({occupancy['items_stored']}/{point['capacity_items']} items)",
                code="cloakroom_full",
            )
        if category == "valuables" and (
            occupancy["safe_items_stored"] + item_count > int(point["safe_capacity"])
        ):
            raise ConflictError(
                f"safe at {point['code']} is full"
                f" ({occupancy['safe_items_stored']}/{point['safe_capacity']})",
                code="safe_full",
            )
        clash = conn.execute(
            "SELECT id FROM cloakroom_deposits WHERE point_id = ? AND ticket_code = ?"
            " AND status IN ('deposited', 'lost_ticket_claim', 'uncollected')",
            (point["id"], ticket),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"ticket {ticket} is already open at {point['code']}",
                code="ticket_in_use",
            )
        cursor = conn.execute(
            "INSERT INTO cloakroom_deposits (point_id, ticket_code, performance_id,"
            " category, item_count, owner_name, description, fee_cents, deposited_at,"
            " taken_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                point["id"],
                ticket,
                performance_id,
                category,
                item_count,
                clean_text(owner_name, "owner_name", allow_empty=True),
                clean_text(description, "description", max_length=300, allow_empty=True),
                fee,
                format_datetime(when),
                actor,
            ),
        )
        deposit_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "cloakroom.deposit",
            "cloakroom_deposit",
            deposit_id,
            {"point": point["code"], "ticket": ticket, "category": category, "fee_cents": fee},
        )
    return get_deposit(conn, deposit_id)


def list_deposits(
    conn: sqlite3.Connection,
    venue_code: str,
    point_code: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Deposits at a point, oldest first."""
    point = _point_row(conn, venue_code, point_code)
    query = (
        "SELECT d.*, p.code AS point_code, v.code AS venue_code"
        " FROM cloakroom_deposits d JOIN cloakroom_points p ON p.id = d.point_id"
        " JOIN venues v ON v.id = p.venue_id WHERE d.point_id = ?"
    )
    params: list[Any] = [point["id"]]
    if status is not None:
        query += " AND d.status = ?"
        params.append(_choice(status, DEPOSIT_STATUSES, "status"))
    query += " ORDER BY d.deposited_at, d.id"
    return [_deposit_view(row) for row in rows_list(conn.execute(query, params).fetchall())]


def _storage_accrued(point: dict[str, Any], deposited_at: str, as_of: datetime) -> int:
    """Storage fee for whole started days beyond the deposit day, capped."""
    deposited = parse_datetime(deposited_at)
    days = (as_of.date() - deposited.date()).days
    if days <= 0:
        return 0
    return min(days * int(point["storage_fee_cents_per_day"]), int(point["storage_cap_cents"]))


def collect(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    point_code: str,
    ticket_code: str,
    *,
    collected_at: str,
    id_check_note: str = "",
) -> dict[str, Any]:
    """Hand items back against their ticket (or an approved lost-ticket claim)."""
    with mutate(conn):
        point = _point_row(conn, venue_code, point_code)
        ticket = clean_code(ticket_code, "ticket code")
        when = parse_datetime(collected_at, "collected_at")
        row = conn.execute(
            "SELECT * FROM cloakroom_deposits WHERE point_id = ? AND ticket_code = ?"
            " AND status IN ('deposited', 'lost_ticket_claim', 'uncollected')"
            " ORDER BY id DESC LIMIT 1",
            (point["id"], ticket),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"no open deposit for ticket {ticket} at {point['code']}",
                code="ticket_not_found",
            )
        found = dict(row)
        if found["status"] == "lost_ticket_claim" and not found["claim_approved_by"]:
            raise StateError(
                "lost-ticket claim is awaiting manager approval", code="claim_not_approved"
            )
        if found["category"] == "valuables" and not id_check_note.strip():
            raise ValidationError(
                "valuables collection needs an ID-check note", code="id_check_required"
            )
        if format_datetime(when) < str(found["deposited_at"]):
            raise ValidationError("collected_at is before deposited_at", code="bad_date_range")
        storage = _storage_accrued(point, str(found["deposited_at"]), when)
        conn.execute(
            "UPDATE cloakroom_deposits SET status = 'collected', collected_at = ?,"
            " id_check_note = ?, storage_fee_cents = ? WHERE id = ?",
            (
                format_datetime(when),
                clean_text(id_check_note, "id_check_note", max_length=300, allow_empty=True),
                storage,
                found["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "cloakroom.collect",
            "cloakroom_deposit",
            int(found["id"]),
            {"ticket": ticket, "storage_fee_cents": storage},
        )
    return get_deposit(conn, int(found["id"]))


def lost_ticket_claim(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    point_code: str,
    ticket_code: str,
    *,
    claimant_name: str,
    description: str,
) -> dict[str, Any]:
    """Open a lost-ticket claim against an open deposit."""
    with mutate(conn):
        point = _point_row(conn, venue_code, point_code)
        ticket = clean_code(ticket_code, "ticket code")
        row = conn.execute(
            "SELECT * FROM cloakroom_deposits WHERE point_id = ? AND ticket_code = ?"
            " AND status IN ('deposited', 'uncollected') ORDER BY id DESC LIMIT 1",
            (point["id"], ticket),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"no open deposit for ticket {ticket} at {point['code']}",
                code="ticket_not_found",
            )
        conn.execute(
            "UPDATE cloakroom_deposits SET status = 'lost_ticket_claim',"
            " claim_claimant = ?, claim_description = ?, claim_taken_by = ?,"
            " claim_approved_by = '' WHERE id = ?",
            (
                clean_text(claimant_name, "claimant_name"),
                clean_text(description, "description", max_length=500),
                actor,
                row["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "cloakroom.lost_ticket_claim",
            "cloakroom_deposit",
            int(row["id"]),
            {"ticket": ticket},
        )
    return get_deposit(conn, int(row["id"]))


def decide_lost_ticket(
    conn: sqlite3.Connection,
    actor: str,
    deposit_id: int,
    *,
    approve: bool,
    manager: str,
) -> dict[str, Any]:
    """Manager decision on a lost-ticket claim; approval adds the surcharge."""
    with mutate(conn):
        found = _deposit_row(conn, deposit_id)
        if found["status"] != "lost_ticket_claim" or found["claim_approved_by"]:
            raise StateError(
                f"deposit {deposit_id} has no undecided lost-ticket claim",
                code="no_pending_claim",
            )
        manager_name = clean_text(manager, "manager")
        if manager_name.casefold() == str(found["claim_taken_by"]).casefold():
            raise StateError(
                "the manager approving a lost-ticket claim cannot be who took it",
                code="separation_of_duties",
            )
        if manager_name.casefold() == str(found["claim_claimant"]).casefold():
            raise StateError(
                "the claimant cannot approve their own claim", code="separation_of_duties"
            )
        point = _point_row(conn, str(found["venue_code"]), str(found["point_code"]))
        if approve:
            conn.execute(
                "UPDATE cloakroom_deposits SET claim_approved_by = ?,"
                " surcharge_cents = surcharge_cents + ? WHERE id = ?",
                (manager_name, int(point["lost_ticket_surcharge_cents"]), deposit_id),
            )
        else:
            conn.execute(
                "UPDATE cloakroom_deposits SET status = 'deposited', claim_claimant = '',"
                " claim_description = '', claim_taken_by = '' WHERE id = ?",
                (deposit_id,),
            )
        audit.record(
            conn,
            actor,
            "cloakroom.lost_ticket_decide",
            "cloakroom_deposit",
            deposit_id,
            {"approve": approve, "manager": manager_name},
        )
    return get_deposit(conn, deposit_id)


def sweep_uncollected(
    conn: sqlite3.Connection, actor: str, *, as_of: str, older_than_hours: int = 12
) -> dict[str, Any]:
    """Move stale deposits to uncollected; report what is now held."""
    when = parse_datetime(as_of, "as_of")
    bounded_int(older_than_hours, "older_than_hours", minimum=1, maximum=24 * 30)
    cutoff = format_datetime(when - timedelta(hours=older_than_hours))
    with mutate(conn):
        cursor = conn.execute(
            "UPDATE cloakroom_deposits SET status = 'uncollected'"
            " WHERE status = 'deposited' AND deposited_at <= ?",
            (cutoff,),
        )
        swept = cursor.rowcount
        audit.record(
            conn,
            actor,
            "cloakroom.sweep",
            "cloakroom_deposit",
            None,
            {"as_of": format_datetime(when), "swept": swept},
        )
    held = conn.execute(
        "SELECT COUNT(*) AS deposits, COALESCE(SUM(item_count), 0) AS items"
        " FROM cloakroom_deposits WHERE status = 'uncollected'"
    ).fetchone()
    return {
        "as_of": format_datetime(when),
        "older_than_hours": older_than_hours,
        "swept": swept,
        "uncollected_deposits": int(held["deposits"]),
        "uncollected_items": int(held["items"]),
    }


# ------------------------------------------------------------- lost property


def _found_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, v.code AS venue_code, st.code AS stage_code"
        " FROM lost_property_items f JOIN venues v ON v.id = f.venue_id"
        " LEFT JOIN stages st ON st.id = f.stage_id WHERE f.code = ?",
        (clean_code(code, "item code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"lost-property item {code} not found", code="item_not_found")
    return dict(row)


def _found_view(row: dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
    view = dict(row)
    if as_of is not None:
        view["retention_elapsed"] = as_of.isoformat() >= str(row["retention_until"])
        view["days_stored"] = (as_of - parse_date(str(row["found_on"]))).days
    return view


def record_found(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    code: str,
    category: str,
    description: str,
    found_on: str,
    finder_name: str = "",
    stage_code: str = "",
    performance_id: int | None = None,
    cash_cents: int = 0,
    cash_verified_by: str = "",
) -> dict[str, Any]:
    """Register a found item; cash needs a second counter."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        item_code = clean_code(code, "item code")
        _choice(category, FOUND_CATEGORIES, "category")
        found = parse_date(found_on, "found_on")
        bounded_int(cash_cents, "cash_cents", minimum=0, maximum=100_000_000)
        if category == "cash":
            if cash_cents <= 0:
                raise ValidationError("cash items need cash_cents", code="cash_amount_required")
            verifier = clean_text(cash_verified_by, "cash_verified_by")
            if verifier.casefold() == actor.strip().casefold():
                raise StateError(
                    "cash must be counted by two people: verifier differs from recorder",
                    code="separation_of_duties",
                )
        else:
            if cash_cents:
                raise ValidationError(
                    "cash_cents only applies to the cash category", code="cash_amount_mismatch"
                )
            verifier = ""
        stage_id: int | None = None
        if stage_code:
            stage_id = int(venues.get_stage(conn, venue_code, stage_code)["id"])
        if performance_id is not None:
            performance = boxoffice.get_performance(conn, performance_id)
            if str(performance["venue_code"]) != str(venue["code"]):
                raise ValidationError(
                    "performance is at a different venue", code="performance_venue_mismatch"
                )
        retention_until = found + timedelta(days=RETENTION_DAYS[category])
        if conn.execute(
            "SELECT id FROM lost_property_items WHERE code = ?", (item_code,)
        ).fetchone():
            raise ConflictError(f"item {item_code} already exists", code="item_exists")
        cursor = conn.execute(
            "INSERT INTO lost_property_items (venue_id, stage_id, performance_id, code,"
            " category, description, found_on, finder_name, cash_cents,"
            " cash_verified_by, retention_until, recorded_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                venue["id"],
                stage_id,
                performance_id,
                item_code,
                category,
                clean_text(description, "description", max_length=500),
                found.isoformat(),
                clean_text(finder_name, "finder_name", allow_empty=True),
                cash_cents,
                verifier,
                retention_until.isoformat(),
                actor,
            ),
        )
        audit.record(
            conn,
            actor,
            "cloakroom.found_record",
            "lost_property_item",
            int(cursor.lastrowid or 0),
            {"code": item_code, "category": category, "cash_cents": cash_cents},
        )
    return get_found(conn, item_code)


def get_found(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One found item."""
    return _found_view(_found_row(conn, code))


def list_found(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    category: str | None = None,
    venue_code: str | None = None,
) -> list[dict[str, Any]]:
    """Found items, oldest first."""
    query = (
        "SELECT f.*, v.code AS venue_code, st.code AS stage_code"
        " FROM lost_property_items f JOIN venues v ON v.id = f.venue_id"
        " LEFT JOIN stages st ON st.id = f.stage_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if status is not None:
        query += " AND f.status = ?"
        params.append(_choice(status, FOUND_STATUSES, "status"))
    if category is not None:
        query += " AND f.category = ?"
        params.append(_choice(category, FOUND_CATEGORIES, "category"))
    if venue_code is not None:
        query += " AND v.id = ?"
        params.append(venues.get_venue(conn, venue_code)["id"])
    query += " ORDER BY f.found_on, f.id"
    return [_found_view(row) for row in rows_list(conn.execute(query, params).fetchall())]


def _claim_view(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)


def add_claim(
    conn: sqlite3.Connection,
    actor: str,
    item_code: str,
    *,
    claimant_name: str,
    proof_description: str,
    id_reference: str,
) -> dict[str, Any]:
    """Record a claim against a stored item."""
    with mutate(conn):
        item = _found_row(conn, item_code)
        if item["status"] != "stored":
            raise StateError(
                f"item {item['code']} is {item['status']}, not stored", code="item_not_stored"
            )
        live = conn.execute(
            "SELECT id FROM lost_property_claims WHERE item_id = ?"
            " AND status IN ('pending', 'approved')",
            (item["id"],),
        ).fetchone()
        if live:
            raise ConflictError(
                f"item {item['code']} already has a live claim", code="claim_exists"
            )
        cursor = conn.execute(
            "INSERT INTO lost_property_claims (item_id, claimant_name, proof_description,"
            " id_reference) VALUES (?, ?, ?, ?)",
            (
                item["id"],
                clean_text(claimant_name, "claimant_name"),
                clean_text(proof_description, "proof_description", max_length=500),
                clean_text(id_reference, "id_reference", max_length=120),
            ),
        )
        claim_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "cloakroom.claim_add",
            "lost_property_claim",
            claim_id,
            {"item": item["code"]},
        )
    return get_claim(conn, claim_id)


def get_claim(conn: sqlite3.Connection, claim_id: int) -> dict[str, Any]:
    """One claim with its item code."""
    row = conn.execute(
        "SELECT c.*, f.code AS item_code, f.category AS item_category,"
        " f.cash_cents AS item_cash_cents FROM lost_property_claims c"
        " JOIN lost_property_items f ON f.id = c.item_id WHERE c.id = ?",
        (claim_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"claim {claim_id} not found", code="claim_not_found")
    return _claim_view(dict(row))


def list_claims(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Claims, oldest first."""
    query = "SELECT id FROM lost_property_claims WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        query += " AND status = ?"
        params.append(_choice(status, CLAIM_STATUSES, "status"))
    query += " ORDER BY id"
    return [get_claim(conn, int(row["id"])) for row in conn.execute(query, params)]


def decide_claim(
    conn: sqlite3.Connection,
    actor: str,
    claim_id: int,
    *,
    approve: bool,
    decided_by: str,
    decided_on: str,
) -> dict[str, Any]:
    """Approve/reject a claim on the strength of the proof description."""
    with mutate(conn):
        claim = get_claim(conn, claim_id)
        if claim["status"] != "pending":
            raise StateError(f"claim {claim_id} is {claim['status']}", code="bad_transition")
        decider = clean_text(decided_by, "decided_by")
        if decider.casefold() == str(claim["claimant_name"]).casefold():
            raise StateError(
                "the claimant cannot decide their own claim", code="separation_of_duties"
            )
        when = parse_date(decided_on, "decided_on")
        conn.execute(
            "UPDATE lost_property_claims SET status = ?, decided_by = ?, decided_on = ?"
            " WHERE id = ?",
            ("approved" if approve else "rejected", decider, when.isoformat(), claim_id),
        )
        audit.record(
            conn,
            actor,
            "cloakroom.claim_decide",
            "lost_property_claim",
            claim_id,
            {"approve": approve, "decided_by": decider},
        )
    return get_claim(conn, claim_id)


def release_claim(
    conn: sqlite3.Connection, actor: str, claim_id: int, *, released_on: str
) -> dict[str, Any]:
    """Release the item to an approved claimant; cash goes exact."""
    with mutate(conn):
        claim = get_claim(conn, claim_id)
        if claim["status"] != "approved":
            raise StateError(
                f"claim {claim_id} is {claim['status']}, not approved", code="claim_not_approved"
            )
        when = parse_date(released_on, "released_on")
        if claim["decided_on"] and when.isoformat() < str(claim["decided_on"]):
            raise ValidationError("released_on is before decided_on", code="bad_date_range")
        cash = int(claim["item_cash_cents"]) if claim["item_category"] == "cash" else 0
        item = conn.execute(
            "SELECT status FROM lost_property_items WHERE id = ?", (claim["item_id"],)
        ).fetchone()
        if item["status"] != "stored":
            raise StateError(
                f"item {claim['item_code']} is {item['status']}", code="item_not_stored"
            )
        conn.execute(
            "UPDATE lost_property_claims SET status = 'released', released_on = ?,"
            " cash_released_cents = ? WHERE id = ?",
            (when.isoformat(), cash, claim_id),
        )
        conn.execute(
            "UPDATE lost_property_items SET status = 'claimed' WHERE id = ?",
            (claim["item_id"],),
        )
        audit.record(
            conn,
            actor,
            "cloakroom.claim_release",
            "lost_property_claim",
            claim_id,
            {"item": claim["item_code"], "cash_released_cents": cash},
        )
    return get_claim(conn, claim_id)


def dispose(
    conn: sqlite3.Connection,
    actor: str,
    item_code: str,
    *,
    method: str,
    approver: str,
    disposed_on: str,
    proceeds_cents: int = 0,
) -> dict[str, Any]:
    """Dispose of a stored item once retention has elapsed."""
    _choice(method, DISPOSAL_METHODS, "method")
    with mutate(conn):
        item = _found_row(conn, item_code)
        if item["status"] != "stored":
            raise StateError(
                f"item {item['code']} is {item['status']}, not stored", code="item_not_stored"
            )
        when = parse_date(disposed_on, "disposed_on")
        if when.isoformat() < str(item["retention_until"]):
            raise StateError(
                f"item {item['code']} is retained until {item['retention_until']}",
                code="retention_not_elapsed",
            )
        approver_name = clean_text(approver, "approver")
        if approver_name.casefold() == str(item["recorded_by"]).casefold():
            raise StateError(
                "disposal approver cannot be who recorded the item",
                code="separation_of_duties",
            )
        bounded_int(proceeds_cents, "proceeds_cents", minimum=0, maximum=100_000_000)
        category = str(item["category"])
        if category == "documents" and method not in ("return_to_authority", "destroy"):
            raise ValidationError(
                "identity documents only return to the authority or are destroyed",
                code="disposal_method_not_allowed",
            )
        if category == "cash" and method in ("auction", "destroy", "donate"):
            raise ValidationError(
                "unclaimed cash is not auctioned, donated or destroyed here",
                code="disposal_method_not_allowed",
            )
        if category == "perishable" and method == "auction":
            raise ValidationError(
                "perishables cannot be auctioned", code="disposal_method_not_allowed"
            )
        if method == "auction" and proceeds_cents <= 0:
            raise ValidationError("an auction records its proceeds", code="proceeds_required")
        if method != "auction" and proceeds_cents:
            raise ValidationError("proceeds only apply to auctions", code="proceeds_not_allowed")
        live = conn.execute(
            "SELECT id FROM lost_property_claims WHERE item_id = ?"
            " AND status IN ('pending', 'approved')",
            (item["id"],),
        ).fetchone()
        if live:
            raise StateError(f"item {item['code']} has a live claim", code="claim_in_progress")
        new_status = "donated" if method == "donate" else "disposed"
        conn.execute(
            "UPDATE lost_property_items SET status = ?, disposal_method = ?,"
            " disposal_approver = ?, disposed_on = ?, proceeds_cents = ? WHERE id = ?",
            (new_status, method, approver_name, when.isoformat(), proceeds_cents, item["id"]),
        )
        audit.record(
            conn,
            actor,
            "cloakroom.dispose",
            "lost_property_item",
            int(item["id"]),
            {"method": method, "proceeds_cents": proceeds_cents},
        )
    return get_found(conn, item_code)


# ------------------------------------------------------------------ reports


def occupancy_report(conn: sqlite3.Connection, venue_code: str) -> dict[str, Any]:
    """Occupancy per point at a venue."""
    points = list_points(conn, venue_code)
    return {
        "venue_code": venue_code.upper(),
        "points": points,
        "items_stored": sum(int(point["items_stored"]) for point in points),
        "capacity_items": sum(int(point["capacity_items"]) for point in points),
        "open_deposits": sum(int(point["open_deposits"]) for point in points),
    }


def aging_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Uncollected deposits with age and accrued storage, oldest first."""
    when = parse_datetime(as_of, "as_of")
    rows = conn.execute(
        "SELECT d.*, p.code AS point_code, v.code AS venue_code,"
        " p.storage_fee_cents_per_day, p.storage_cap_cents"
        " FROM cloakroom_deposits d JOIN cloakroom_points p ON p.id = d.point_id"
        " JOIN venues v ON v.id = p.venue_id"
        " WHERE d.status IN ('uncollected', 'lost_ticket_claim')"
        " ORDER BY d.deposited_at, d.id"
    ).fetchall()
    deposits = []
    for row in rows_list(rows):
        deposited = parse_datetime(str(row["deposited_at"]))
        entry = _deposit_view(row)
        entry["age_hours"] = round((when - deposited).total_seconds() / 3600, 1)
        entry["accrued_storage_cents"] = _storage_accrued(row, str(row["deposited_at"]), when)
        deposits.append(entry)
    return {
        "as_of": format_datetime(when),
        "uncollected": len(deposits),
        "accrued_storage_cents": sum(int(d["accrued_storage_cents"]) for d in deposits),
        "deposits": deposits,
    }


def inventory_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Lost-property inventory by status/category plus overdue disposals."""
    when = parse_date(as_of, "as_of")
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    cash_held = 0
    overdue = []
    for item in list_found(conn):
        by_status[str(item["status"])] = by_status.get(str(item["status"]), 0) + 1
        if item["status"] == "stored":
            by_category[str(item["category"])] = by_category.get(str(item["category"]), 0) + 1
            if item["category"] == "cash":
                cash_held += int(item["cash_cents"])
            if when.isoformat() >= str(item["retention_until"]):
                overdue.append(_found_view(item, when))
    return {
        "as_of": when.isoformat(),
        "by_status": by_status,
        "stored_by_category": by_category,
        "cash_held_cents": cash_held,
        "overdue_disposal": overdue,
        "overdue_count": len(overdue),
    }


def money_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Cloakroom fees, surcharges, storage and auction proceeds."""
    deposits = conn.execute(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(fee_cents), 0) AS fees,"
        " COALESCE(SUM(surcharge_cents), 0) AS surcharges,"
        " COALESCE(SUM(storage_fee_cents), 0) AS storage"
        " FROM cloakroom_deposits GROUP BY status"
    ).fetchall()
    by_status = {
        str(row["status"]): {
            "count": int(row["n"]),
            "fee_cents": int(row["fees"]),
            "surcharge_cents": int(row["surcharges"]),
            "storage_fee_cents": int(row["storage"]),
        }
        for row in deposits
    }
    proceeds = conn.execute(
        "SELECT COALESCE(SUM(proceeds_cents), 0) AS total FROM lost_property_items"
        " WHERE disposal_method = 'auction'"
    ).fetchone()["total"]
    cash_released = conn.execute(
        "SELECT COALESCE(SUM(cash_released_cents), 0) AS total"
        " FROM lost_property_claims WHERE status = 'released'"
    ).fetchone()["total"]
    collected = by_status.get("collected", {})
    return {
        "deposits_by_status": by_status,
        "collected_fee_cents": collected.get("fee_cents", 0),
        "collected_surcharge_cents": collected.get("surcharge_cents", 0),
        "collected_storage_cents": collected.get("storage_fee_cents", 0),
        "auction_proceeds_cents": int(proceeds),
        "cash_released_cents": int(cash_released),
    }
