"""Venue licensing and statutory compliance.

The premises side of the law, not performance rights: the licences a
building needs before an audience may legally be in it. A **licence**
(premises, entertainment, alcohol, late-night, pyrotechnics,
child-performance venue approval, food hygiene, music) belongs to a
venue with its issuing authority, licence number, holder, capacity
and licensed hours, and walks ``applied -> active`` on grant — fee
paid in full and number required — with ``suspended``, ``refused``,
``surrendered`` and ``revoked`` besides. Pyrotechnics permits aside,
only one licence of a kind covers a venue at a time.

**Conditions** are tracked obligations with due dates and evidence
(``open -> met/waived/breached``, breached remediable to met).
**Renewals** start after the current term ends, never overlapping
it, fee paid before approval; a gap between terms is not in force.
**Variations** (capacity, hours, holder, conditions) change the
licence only on approval and fee payment. Authorities **inspect**
and raise severity-graded **actions**; **enforcement notices**
(improvement, prohibition) restrict the venue until lifted, a
prohibition only after a clean follow-up inspection. Fees are one
integer-cent ledger, never paid beyond what is owed. Reports: the
compliance **gate** for a date, the **expiry horizon**, and the
**fee ledger** per venue and year.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from cuelight import audit, records, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_text,
    parse_date,
    parse_time,
)
from cuelight.validation import (
    choice as _choice,
)

LICENCE_KINDS = (
    "premises",
    "entertainment",
    "alcohol",
    "late_night",
    "pyrotechnics",
    "child_performance",
    "food_hygiene",
    "music",
    "other",
)
LICENCE_STATUSES = ("applied", "active", "suspended", "refused", "surrendered", "revoked")
CONDITION_KINDS = (
    "capacity",
    "hours",
    "noise",
    "age",
    "safety",
    "record_keeping",
    "staffing",
    "other",
)
CONDITION_STATUSES = ("open", "met", "waived", "breached")
APPLICATION_STATUSES = ("applied", "approved", "refused", "withdrawn")
VARIATION_KINDS = ("capacity", "hours", "holder", "conditions", "other")
INSPECTION_KINDS = ("routine", "complaint", "renewal", "incident", "follow_up")
INSPECTION_OUTCOMES = ("satisfactory", "minor_issues", "major_issues", "prohibition_recommended")
ACTION_SEVERITIES = ("low", "medium", "high", "critical")
ACTION_STATUSES = ("open", "completed", "waived")
NOTICE_KINDS = ("improvement", "prohibition")
NOTICE_STATUSES = ("in_force", "under_appeal", "lifted", "withdrawn")
FEE_KINDS = ("initial", "renewal", "variation")
# One live licence of these kinds per venue; pyrotechnics permits are
# per-production and may legitimately overlap.
EXCLUSIVE_KINDS = tuple(kind for kind in LICENCE_KINDS if kind != "pyrotechnics")
MAX_TERM_DAYS = 3653
MAX_RENEWAL_GAP_DAYS = 366


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_LIST_FROM = frozenset(
    {
        "licensing_conditions c",
        "licensing_inspection_actions a JOIN licensing_inspections i ON i.id = a.inspection_id",
        "licensing_inspections",
        "licensing_licences",
        "licensing_notices",
        "licensing_renewals",
        "licensing_variations",
    }
)
_LIST_ORDERS = frozenset(
    {
        "a.due_on, a.id",
        "c.due_on IS NULL, c.due_on, c.id",
        "code",
        "effective_on, id",
        "issued_on DESC, id DESC",
        "term_starts_on, id",
        "visited_on DESC, id DESC",
    }
)
_LIST_ID_COLUMNS = frozenset({"a.id", "c.id", "id"})


_records = records.RecordSet(
    list_from=_LIST_FROM,
    list_orders=_LIST_ORDERS,
    list_id_columns=_LIST_ID_COLUMNS,
)
_list = _records.list_views


def _hours(
    opens_at: str | None, closes_at: str | None, closes_next_day: bool
) -> tuple[str | None, str | None, int]:
    """Validate a licensed-hours pair; both ends or neither."""
    if (opens_at is None) != (closes_at is None):
        raise ValidationError("opens_at and closes_at must be given together", code="bad_hours")
    if opens_at is None or closes_at is None:
        return None, None, 0
    opens = parse_time(opens_at, "opens_at")
    closes = parse_time(closes_at, "closes_at")
    if not closes_next_day and closes <= opens:
        raise ValidationError(
            "closes_at must be after opens_at unless it falls the next day",
            code="bad_hours",
        )
    return opens.strftime("%H:%M"), closes.strftime("%H:%M"), int(closes_next_day)


def _paid_cents(
    conn: sqlite3.Connection,
    licence_id: int,
    kind: str,
    *,
    renewal_id: int | None = None,
    variation_id: int | None = None,
) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS paid FROM licensing_fee_payments"
        " WHERE licence_id = ? AND kind = ?"
        " AND renewal_id IS ? AND variation_id IS ?",
        (licence_id, kind, renewal_id, variation_id),
    ).fetchone()
    return int(row["paid"]) if row else 0


# ------------------------------------------------------------------ licences


def _licence_view(conn: sqlite3.Connection, licence_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ll.*, v.code AS venue_code, v.name AS venue_name,
               (SELECT COUNT(*) FROM licensing_conditions c
                 WHERE c.licence_id = ll.id AND c.status = 'open')
                   AS open_conditions,
               (SELECT COUNT(*) FROM licensing_conditions c
                 WHERE c.licence_id = ll.id AND c.status = 'breached')
                   AS breached_conditions,
               (SELECT COUNT(*) FROM licensing_renewals r
                 WHERE r.licence_id = ll.id AND r.status = 'applied')
                   AS pending_renewals
          FROM licensing_licences ll
          JOIN venues v ON v.id = ll.venue_id
         WHERE ll.id = ?
        """,
        (licence_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"licence #{licence_id} does not exist", code="licence_not_found")
    view["closes_next_day"] = bool(view["closes_next_day"])
    view["fee_paid_cents"] = _paid_cents(conn, licence_id, "initial")
    view["fee_outstanding_cents"] = int(view["fee_due_cents"]) - int(view["fee_paid_cents"])
    return view


def get_licence(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one licence by code."""
    row = conn.execute(
        "SELECT id FROM licensing_licences WHERE code = ?",
        (clean_code(code, "licence code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"licence {code} does not exist", code="licence_not_found")
    return _licence_view(conn, int(row["id"]))


def apply_licence(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    kind: str,
    authority: str,
    holder_name: str,
    applied_on: str,
    licence_number: str = "",
    responsible_person: str = "",
    capacity_limit: int | None = None,
    opens_at: str | None = None,
    closes_at: str | None = None,
    closes_next_day: bool = False,
    fee_due_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Record an application for a venue licence."""
    licence_code = clean_code(code, "licence code")
    kind = _choice(kind, LICENCE_KINDS, "kind")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        applied = parse_date(applied_on, "applied_on")
        capacity = (
            bounded_int(capacity_limit, "capacity_limit", minimum=1, maximum=100_000)
            if capacity_limit is not None
            else None
        )
        opens, closes, next_day = _hours(opens_at, closes_at, closes_next_day)
        fee = bounded_int(fee_due_cents, "fee_due_cents", minimum=0, maximum=100_000_000)
        if conn.execute(
            "SELECT id FROM licensing_licences WHERE code = ?", (licence_code,)
        ).fetchone():
            raise ConflictError(f"licence {licence_code} already exists", code="licence_exists")
        cursor = conn.execute(
            "INSERT INTO licensing_licences (code, venue_id, kind, authority,"
            " licence_number, holder_name, responsible_person, status,"
            " applied_on, capacity_limit, opens_at, closes_at,"
            " closes_next_day, fee_due_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'applied', ?, ?, ?, ?, ?, ?, ?)",
            (
                licence_code,
                venue["id"],
                kind,
                clean_text(authority, "authority", max_length=120),
                clean_text(licence_number, "licence_number", max_length=60, allow_empty=True),
                clean_text(holder_name, "holder_name", max_length=120),
                clean_text(
                    responsible_person, "responsible_person", max_length=120, allow_empty=True
                ),
                applied.isoformat(),
                capacity,
                opens,
                closes,
                next_day,
                fee,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        licence_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.licence_apply",
            "licensing_licence",
            licence_id,
            {"code": licence_code, "venue": venue["code"], "kind": kind},
        )
    return _licence_view(conn, licence_id)


def _check_number_free(conn: sqlite3.Connection, licence: dict[str, Any], number: str) -> None:
    clash = conn.execute(
        "SELECT code FROM licensing_licences"
        " WHERE authority = ? AND licence_number = ? AND id <> ?",
        (licence["authority"], number, licence["id"]),
    ).fetchone()
    if clash is not None:
        raise ConflictError(
            f"licence number {number} is already held by {clash['code']}"
            f" under {licence['authority']}",
            code="licence_number_taken",
        )


def _check_no_overlap(
    conn: sqlite3.Connection, licence: dict[str, Any], starts: date, expires: date
) -> None:
    """Exclusive kinds: one live licence per venue and kind at a time."""
    if licence["kind"] not in EXCLUSIVE_KINDS:
        return
    clash = conn.execute(
        "SELECT code, granted_on, expires_on FROM licensing_licences"
        " WHERE venue_id = ? AND kind = ? AND id <> ?"
        " AND status IN ('active', 'suspended')"
        " AND granted_on <= ? AND expires_on >= ?",
        (
            licence["venue_id"],
            licence["kind"],
            licence["id"],
            expires.isoformat(),
            starts.isoformat(),
        ),
    ).fetchone()
    if clash is not None:
        raise ConflictError(
            f"{clash['code']} already covers {licence['venue_code']} for"
            f" {licence['kind']} from {clash['granted_on']}"
            f" to {clash['expires_on']}",
            code="licence_overlap",
        )


def grant_licence(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    granted_on: str,
    expires_on: str,
    licence_number: str | None = None,
) -> dict[str, Any]:
    """Grant an applied licence; fee paid and number required."""
    with mutate(conn):
        licence = get_licence(conn, code)
        if licence["status"] != "applied":
            raise StateError(
                f"{licence['code']} is {licence['status']}; only an application" " can be granted",
                code="bad_transition",
            )
        granted = parse_date(granted_on, "granted_on")
        expires = parse_date(expires_on, "expires_on")
        if granted.isoformat() < licence["applied_on"]:
            raise ValidationError("grant cannot precede the application", code="bad_range")
        if expires < granted:
            raise ValidationError("expiry cannot precede the grant", code="bad_range")
        if (expires - granted).days > MAX_TERM_DAYS:
            raise ValidationError("a licence term may not exceed ten years", code="bad_range")
        number = clean_text(
            licence_number if licence_number is not None else str(licence["licence_number"]),
            "licence_number",
            max_length=60,
        )
        if int(licence["fee_outstanding_cents"]) > 0:
            raise StateError(
                f"{licence['code']} still owes {licence['fee_outstanding_cents']}"
                " cents of its initial fee",
                code="fee_unpaid",
            )
        _check_number_free(conn, licence, number)
        _check_no_overlap(conn, licence, granted, expires)
        conn.execute(
            "UPDATE licensing_licences SET status = 'active', licence_number = ?,"
            " granted_on = ?, current_term_starts_on = ?, expires_on = ?,"
            " status_on = ?, status_note = '' WHERE id = ?",
            (
                number,
                granted.isoformat(),
                granted.isoformat(),
                expires.isoformat(),
                granted.isoformat(),
                licence["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "licensing.licence_grant",
            "licensing_licence",
            int(licence["id"]),
            {"expires_on": expires.isoformat(), "licence_number": number},
        )
    return _licence_view(conn, int(licence["id"]))


def _set_licence_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    status: str,
    allowed_from: tuple[str, ...],
    on: str,
    note: str,
    action: str,
    guard: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    # ``guard`` re-runs the caller's licence checks against the
    # licence as read inside the write transaction.
    with mutate(conn):
        licence = get_licence(conn, code)
        if guard is not None:
            guard(licence)
        if licence["status"] not in allowed_from:
            raise StateError(
                f"{licence['code']} is {licence['status']}; it cannot become {status}",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day.isoformat() < licence["applied_on"]:
            raise ValidationError("status date cannot precede the application", code="bad_range")
        conn.execute(
            "UPDATE licensing_licences SET status = ?, status_on = ?,"
            " status_note = ? WHERE id = ?",
            (
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=1000),
                licence["id"],
            ),
        )
        audit.record(
            conn, actor, action, "licensing_licence", int(licence["id"]), {"status": status}
        )
    return _licence_view(conn, int(licence["id"]))


def refuse_licence(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Refuse an application, with the authority's reasons."""
    return _set_licence_status(
        conn,
        actor,
        code,
        status="refused",
        allowed_from=("applied",),
        on=on,
        note=note,
        action="licensing.licence_refuse",
    )


def suspend_licence(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Suspend an active licence; the venue may not rely on it."""
    return _set_licence_status(
        conn,
        actor,
        code,
        status="suspended",
        allowed_from=("active",),
        on=on,
        note=note,
        action="licensing.licence_suspend",
    )


def reinstate_licence(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Reinstate a suspended licence inside its term."""

    def guard(licence: dict[str, Any]) -> None:
        day = parse_date(on, "on")
        if licence["expires_on"] is not None and day.isoformat() > licence["expires_on"]:
            raise StateError(
                f"{licence['code']} expired on {licence['expires_on']};" " it cannot be reinstated",
                code="licence_expired",
            )

    guard(get_licence(conn, code))
    return _set_licence_status(
        conn,
        actor,
        code,
        status="active",
        allowed_from=("suspended",),
        on=on,
        note=note,
        action="licensing.licence_reinstate",
        guard=guard,
    )


def surrender_licence(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Surrender a live licence back to the authority."""
    return _set_licence_status(
        conn,
        actor,
        code,
        status="surrendered",
        allowed_from=("active", "suspended"),
        on=on,
        note=note,
        action="licensing.licence_surrender",
    )


def revoke_licence(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Revoke a live licence, with the authority's grounds."""
    return _set_licence_status(
        conn,
        actor,
        code,
        status="revoked",
        allowed_from=("active", "suspended"),
        on=on,
        note=note,
        action="licensing.licence_revoke",
    )


def list_licences(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List licences, optionally by venue, kind or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, LICENCE_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, LICENCE_STATUSES, "status"))
    return _list(
        conn,
        "licensing_licences",
        clauses,
        params,
        "code",
        lambda i: _licence_view(conn, i),
    )


def _in_force(conn: sqlite3.Connection, licence: dict[str, Any], day: date) -> bool:
    """Active, inside the granted span, and not in a renewal gap."""
    if licence["status"] != "active" or licence["granted_on"] is None:
        return False
    if not licence["granted_on"] <= day.isoformat() <= licence["expires_on"]:
        return False
    gap = conn.execute(
        "SELECT id FROM licensing_renewals WHERE licence_id = ?"
        " AND status = 'approved' AND gap_from_on IS NOT NULL"
        " AND gap_from_on <= ? AND term_starts_on > ?",
        (licence["id"], day.isoformat(), day.isoformat()),
    ).fetchone()
    return gap is None


# ---------------------------------------------------------------------- fees


def _renewal_view(conn: sqlite3.Connection, renewal_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, ll.code AS licence_code, v.code AS venue_code"
        " FROM licensing_renewals r"
        " JOIN licensing_licences ll ON ll.id = r.licence_id"
        " JOIN venues v ON v.id = ll.venue_id WHERE r.id = ?",
        (renewal_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"renewal #{renewal_id} does not exist", code="renewal_not_found")
    view["fee_paid_cents"] = _paid_cents(
        conn, int(view["licence_id"]), "renewal", renewal_id=renewal_id
    )
    view["fee_outstanding_cents"] = int(view["fee_due_cents"]) - int(view["fee_paid_cents"])
    return view


def _variation_view(conn: sqlite3.Connection, variation_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT x.*, ll.code AS licence_code, v.code AS venue_code"
        " FROM licensing_variations x"
        " JOIN licensing_licences ll ON ll.id = x.licence_id"
        " JOIN venues v ON v.id = ll.venue_id WHERE x.id = ?",
        (variation_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"variation #{variation_id} does not exist", code="variation_not_found")
    view["proposed_closes_next_day"] = bool(view["proposed_closes_next_day"])
    view["fee_paid_cents"] = _paid_cents(
        conn, int(view["licence_id"]), "variation", variation_id=variation_id
    )
    view["fee_outstanding_cents"] = int(view["fee_due_cents"]) - int(view["fee_paid_cents"])
    return view


def pay_fee(
    conn: sqlite3.Connection,
    actor: str,
    licence_code: str,
    *,
    kind: str,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
    renewal_id: int | None = None,
    variation_id: int | None = None,
) -> dict[str, Any]:
    """Pay an initial, renewal or variation fee, never beyond what is owed."""
    kind = _choice(kind, FEE_KINDS, "kind")
    with mutate(conn):
        licence = get_licence(conn, licence_code)
        amount = bounded_int(amount_cents, "amount_cents", minimum=1, maximum=100_000_000)
        paid = parse_date(paid_on, "paid_on")
        if kind == "initial":
            if renewal_id is not None or variation_id is not None:
                raise ValidationError(
                    "an initial fee takes no renewal or variation", code="bad_fee_target"
                )
            if licence["status"] in ("refused", "surrendered", "revoked"):
                raise StateError(
                    f"{licence['code']} is {licence['status']}; no fee is payable",
                    code="bad_transition",
                )
            due = int(licence["fee_outstanding_cents"])
            applied_on = str(licence["applied_on"])
        elif kind == "renewal":
            if renewal_id is None or variation_id is not None:
                raise ValidationError(
                    "a renewal fee needs exactly a renewal id", code="bad_fee_target"
                )
            renewal = _renewal_view(conn, renewal_id)
            if int(renewal["licence_id"]) != int(licence["id"]):
                raise ValidationError(
                    f"renewal #{renewal_id} belongs to {renewal['licence_code']}",
                    code="fee_target_mismatch",
                )
            if renewal["status"] != "applied":
                raise StateError(
                    f"renewal #{renewal_id} is {renewal['status']}; its fee is settled",
                    code="bad_transition",
                )
            due = int(renewal["fee_outstanding_cents"])
            applied_on = str(renewal["applied_on"])
        else:
            if variation_id is None or renewal_id is not None:
                raise ValidationError(
                    "a variation fee needs exactly a variation id", code="bad_fee_target"
                )
            variation = _variation_view(conn, variation_id)
            if int(variation["licence_id"]) != int(licence["id"]):
                raise ValidationError(
                    f"variation #{variation_id} belongs to {variation['licence_code']}",
                    code="fee_target_mismatch",
                )
            if variation["status"] != "applied":
                raise StateError(
                    f"variation #{variation_id} is {variation['status']};" " its fee is settled",
                    code="bad_transition",
                )
            due = int(variation["fee_outstanding_cents"])
            applied_on = str(variation["applied_on"])
        if amount > due:
            raise ValidationError(
                f"payment exceeds the {due} cents owed on this {kind} fee",
                code="overpayment",
            )
        if paid.isoformat() < applied_on:
            raise ValidationError("payment cannot precede the application", code="bad_range")
        cursor = conn.execute(
            "INSERT INTO licensing_fee_payments (licence_id, renewal_id,"
            " variation_id, kind, amount_cents, paid_on, reference)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                licence["id"],
                renewal_id,
                variation_id,
                kind,
                amount,
                paid.isoformat(),
                clean_text(reference, "reference", max_length=60, allow_empty=True),
            ),
        )
        payment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.fee_pay",
            "licensing_licence",
            int(licence["id"]),
            {"kind": kind, "amount_cents": amount},
        )
    row = conn.execute(
        "SELECT * FROM licensing_fee_payments WHERE id = ?", (payment_id,)
    ).fetchone()
    payment = row_dict(row) or {}
    payment["licence_code"] = licence["code"]
    payment["fee_outstanding_cents"] = due - amount
    return payment


# ---------------------------------------------------------------- conditions


def _condition_view(
    conn: sqlite3.Connection, condition_id: int, *, on: date | None = None
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, ll.code AS licence_code, v.code AS venue_code"
        " FROM licensing_conditions c"
        " JOIN licensing_licences ll ON ll.id = c.licence_id"
        " JOIN venues v ON v.id = ll.venue_id WHERE c.id = ?",
        (condition_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"condition #{condition_id} does not exist", code="condition_not_found")
    view["overdue"] = bool(
        on is not None
        and view["status"] in ("open", "breached")
        and view["due_on"] is not None
        and view["due_on"] < on.isoformat()
    )
    return view


def add_condition(
    conn: sqlite3.Connection,
    actor: str,
    licence_code: str,
    *,
    kind: str,
    title: str,
    detail: str = "",
    due_on: str | None = None,
) -> dict[str, Any]:
    """Attach a tracked condition to a licence."""
    kind = _choice(kind, CONDITION_KINDS, "kind")
    with mutate(conn):
        licence = get_licence(conn, licence_code)
        if licence["status"] in ("refused", "surrendered", "revoked"):
            raise StateError(
                f"{licence['code']} is {licence['status']}; conditions are closed",
                code="bad_transition",
            )
        due = parse_date(due_on, "due_on") if due_on is not None else None
        cursor = conn.execute(
            "INSERT INTO licensing_conditions (licence_id, kind, title,"
            " detail, status, due_on) VALUES (?, ?, ?, ?, 'open', ?)",
            (
                licence["id"],
                kind,
                clean_text(title, "title", max_length=200),
                clean_text(detail, "detail", max_length=1000, allow_empty=True),
                due.isoformat() if due else None,
            ),
        )
        condition_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.condition_add",
            "licensing_condition",
            condition_id,
            {"licence": licence["code"], "kind": kind},
        )
    return _condition_view(conn, condition_id)


def _set_condition(
    conn: sqlite3.Connection,
    actor: str,
    condition_id: int,
    *,
    status: str,
    allowed_from: tuple[str, ...],
    on: str,
    note: str,
    evidence: str = "",
    action: str,
) -> dict[str, Any]:
    with mutate(conn):
        condition = _condition_view(conn, condition_id)
        if condition["status"] not in allowed_from:
            raise StateError(
                f"condition #{condition_id} is {condition['status']};"
                f" it cannot become {status}",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE licensing_conditions SET status = ?,"
            " met_on = CASE WHEN ? = 'met' THEN ? ELSE met_on END,"
            " evidence = CASE WHEN ? <> '' THEN ? ELSE evidence END,"
            " decided_on = ?, decision_note = ? WHERE id = ?",
            (
                status,
                status,
                day.isoformat(),
                evidence,
                clean_text(evidence, "evidence", max_length=1000, allow_empty=True),
                day.isoformat(),
                clean_text(note, "note", max_length=1000, allow_empty=True),
                condition_id,
            ),
        )
        audit.record(conn, actor, action, "licensing_condition", condition_id, {"status": status})
    return _condition_view(conn, condition_id)


def meet_condition(
    conn: sqlite3.Connection,
    actor: str,
    condition_id: int,
    *,
    on: str,
    evidence: str,
) -> dict[str, Any]:
    """Mark a condition met (or remedied) on written evidence."""
    return _set_condition(
        conn,
        actor,
        condition_id,
        status="met",
        allowed_from=("open", "breached"),
        on=on,
        note="",
        evidence=clean_text(evidence, "evidence", max_length=1000),
        action="licensing.condition_meet",
    )


def waive_condition(
    conn: sqlite3.Connection, actor: str, condition_id: int, *, on: str, note: str
) -> dict[str, Any]:
    """Waive an open condition, with the authority's reason."""
    return _set_condition(
        conn,
        actor,
        condition_id,
        status="waived",
        allowed_from=("open",),
        on=on,
        note=clean_text(note, "note", max_length=1000),
        action="licensing.condition_waive",
    )


def breach_condition(
    conn: sqlite3.Connection, actor: str, condition_id: int, *, on: str, note: str
) -> dict[str, Any]:
    """Record a breach of an open or previously met condition."""
    return _set_condition(
        conn,
        actor,
        condition_id,
        status="breached",
        allowed_from=("open", "met"),
        on=on,
        note=clean_text(note, "note", max_length=1000),
        action="licensing.condition_breach",
    )


def list_conditions(
    conn: sqlite3.Connection,
    *,
    licence_code: str | None = None,
    status: str | None = None,
    on: str | None = None,
) -> list[dict[str, Any]]:
    """List conditions, flagging overdue ones as of a date."""
    day = parse_date(on, "on") if on is not None else None
    clauses: list[str] = []
    params: list[Any] = []
    if licence_code is not None:
        clauses.append("c.licence_id = ?")
        params.append(get_licence(conn, licence_code)["id"])
    if status is not None:
        clauses.append("c.status = ?")
        params.append(_choice(status, CONDITION_STATUSES, "status"))
    return _list(
        conn,
        "licensing_conditions c",
        clauses,
        params,
        "c.due_on IS NULL, c.due_on, c.id",
        lambda i: _condition_view(conn, i, on=day),
        id_column="c.id",
    )


# ------------------------------------------------------------------ renewals


def apply_renewal(
    conn: sqlite3.Connection,
    actor: str,
    licence_code: str,
    *,
    applied_on: str,
    term_starts_on: str,
    term_expires_on: str,
    fee_due_cents: int,
    new_licence_number: str = "",
) -> dict[str, Any]:
    """Apply to renew a licence for a term after the current one."""
    with mutate(conn):
        licence = get_licence(conn, licence_code)
        if licence["status"] not in ("active", "suspended"):
            raise StateError(
                f"{licence['code']} is {licence['status']}; only a live licence renews",
                code="bad_transition",
            )
        applied = parse_date(applied_on, "applied_on")
        starts = parse_date(term_starts_on, "term_starts_on")
        expires = parse_date(term_expires_on, "term_expires_on")
        fee = bounded_int(fee_due_cents, "fee_due_cents", minimum=1, maximum=100_000_000)
        current_expiry = parse_date(str(licence["expires_on"]), "expires_on")
        if starts <= current_expiry:
            raise ConflictError(
                f"renewal term overlaps the current term, which runs to"
                f" {licence['expires_on']}",
                code="renewal_overlap",
            )
        if (starts - current_expiry).days > MAX_RENEWAL_GAP_DAYS:
            raise ValidationError(
                "renewal starts over a year after expiry; apply afresh",
                code="renewal_gap",
            )
        if expires < starts or (expires - starts).days > MAX_TERM_DAYS:
            raise ValidationError(
                "renewal term must end after it starts, within ten years",
                code="bad_range",
            )
        if int(licence["pending_renewals"]) > 0:
            raise ConflictError(
                f"{licence['code']} already has a renewal awaiting decision",
                code="renewal_pending",
            )
        cursor = conn.execute(
            "INSERT INTO licensing_renewals (licence_id, status, applied_on,"
            " term_starts_on, term_expires_on, fee_due_cents,"
            " new_licence_number) VALUES (?, 'applied', ?, ?, ?, ?, ?)",
            (
                licence["id"],
                applied.isoformat(),
                starts.isoformat(),
                expires.isoformat(),
                fee,
                clean_text(
                    new_licence_number, "new_licence_number", max_length=60, allow_empty=True
                ),
            ),
        )
        renewal_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.renewal_apply",
            "licensing_renewal",
            renewal_id,
            {"licence": licence["code"], "term_starts_on": starts.isoformat()},
        )
    return _renewal_view(conn, renewal_id)


def approve_renewal(
    conn: sqlite3.Connection, actor: str, renewal_id: int, *, decided_on: str
) -> dict[str, Any]:
    """Approve a renewal once its fee is paid; the term rolls forward."""
    with mutate(conn):
        renewal = _renewal_view(conn, renewal_id)
        if renewal["status"] != "applied":
            raise StateError(
                f"renewal #{renewal_id} is {renewal['status']}; it cannot be approved",
                code="bad_transition",
            )
        licence = _licence_view(conn, int(renewal["licence_id"]))
        if licence["status"] not in ("active", "suspended"):
            raise StateError(
                f"{licence['code']} is {licence['status']}; the renewal cannot land",
                code="bad_transition",
            )
        if int(renewal["fee_outstanding_cents"]) > 0:
            raise StateError(
                f"renewal #{renewal_id} still owes"
                f" {renewal['fee_outstanding_cents']} cents of its fee",
                code="fee_unpaid",
            )
        decided = parse_date(decided_on, "decided_on")
        if decided.isoformat() < renewal["applied_on"]:
            raise ValidationError("decision cannot precede the application", code="bad_range")
        starts = parse_date(str(renewal["term_starts_on"]), "term_starts_on")
        expires = parse_date(str(renewal["term_expires_on"]), "term_expires_on")
        if starts.isoformat() <= str(licence["expires_on"]):
            raise ConflictError(
                "renewal term now overlaps the licence's current term",
                code="renewal_overlap",
            )
        number = str(renewal["new_licence_number"]) or str(licence["licence_number"])
        _check_number_free(conn, licence, number)
        _check_no_overlap(conn, licence, starts, expires)
        old_expiry = parse_date(str(licence["expires_on"]), "expires_on")
        gap_from = (
            (old_expiry + timedelta(days=1)).isoformat()
            if starts > old_expiry + timedelta(days=1)
            else None
        )
        conn.execute(
            "UPDATE licensing_renewals SET status = 'approved', decided_on = ?,"
            " gap_from_on = ? WHERE id = ?",
            (decided.isoformat(), gap_from, renewal_id),
        )
        conn.execute(
            "UPDATE licensing_licences SET current_term_starts_on = ?,"
            " expires_on = ?, licence_number = ? WHERE id = ?",
            (starts.isoformat(), expires.isoformat(), number, licence["id"]),
        )
        audit.record(
            conn,
            actor,
            "licensing.renewal_approve",
            "licensing_renewal",
            renewal_id,
            {"licence": licence["code"], "expires_on": expires.isoformat()},
        )
    return _renewal_view(conn, renewal_id)


def _close_application(
    conn: sqlite3.Connection,
    actor: str,
    table: str,
    entity: str,
    row_id: int,
    *,
    status: str,
    decided_on: str,
    note: str,
    action: str,
) -> None:
    records.require_identifier(
        table, frozenset({"licensing_renewals", "licensing_variations"}), "table"
    )
    with mutate(conn):
        view = (
            _renewal_view(conn, row_id)
            if table == "licensing_renewals"
            else _variation_view(conn, row_id)
        )
        if view["status"] != "applied":
            raise StateError(
                f"{entity} #{row_id} is {view['status']}; it cannot become {status}",
                code="bad_transition",
            )
        decided = parse_date(decided_on, "decided_on")
        if decided.isoformat() < view["applied_on"]:
            raise ValidationError("decision cannot precede the application", code="bad_range")
        conn.execute(
            f"UPDATE {table} SET status = ?, decided_on = ?, decision_note = ?" " WHERE id = ?",
            (
                status,
                decided.isoformat(),
                clean_text(note, "note", max_length=1000, allow_empty=True),
                row_id,
            ),
        )
        audit.record(conn, actor, action, entity, row_id, {"status": status})


def refuse_renewal(
    conn: sqlite3.Connection, actor: str, renewal_id: int, *, decided_on: str, note: str
) -> dict[str, Any]:
    """Refuse a renewal application, with reasons."""
    _close_application(
        conn,
        actor,
        "licensing_renewals",
        "licensing_renewal",
        renewal_id,
        status="refused",
        decided_on=decided_on,
        note=clean_text(note, "note", max_length=1000),
        action="licensing.renewal_refuse",
    )
    return _renewal_view(conn, renewal_id)


def withdraw_renewal(
    conn: sqlite3.Connection, actor: str, renewal_id: int, *, decided_on: str
) -> dict[str, Any]:
    """Withdraw a pending renewal application."""
    _close_application(
        conn,
        actor,
        "licensing_renewals",
        "licensing_renewal",
        renewal_id,
        status="withdrawn",
        decided_on=decided_on,
        note="",
        action="licensing.renewal_withdraw",
    )
    return _renewal_view(conn, renewal_id)


def list_renewals(
    conn: sqlite3.Connection,
    *,
    licence_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List renewal applications."""
    clauses: list[str] = []
    params: list[Any] = []
    if licence_code is not None:
        clauses.append("licence_id = ?")
        params.append(get_licence(conn, licence_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, APPLICATION_STATUSES, "status"))
    return _list(
        conn,
        "licensing_renewals",
        clauses,
        params,
        "term_starts_on, id",
        lambda i: _renewal_view(conn, i),
    )


# ---------------------------------------------------------------- variations


def apply_variation(
    conn: sqlite3.Connection,
    actor: str,
    licence_code: str,
    *,
    kind: str,
    description: str,
    applied_on: str,
    effective_on: str,
    fee_due_cents: int = 0,
    proposed_capacity: int | None = None,
    proposed_opens_at: str | None = None,
    proposed_closes_at: str | None = None,
    proposed_closes_next_day: bool = False,
    proposed_holder: str = "",
) -> dict[str, Any]:
    """Apply to vary a licence; nothing changes until approval."""
    kind = _choice(kind, VARIATION_KINDS, "kind")
    with mutate(conn):
        licence = get_licence(conn, licence_code)
        if licence["status"] != "active":
            raise StateError(
                f"{licence['code']} is {licence['status']}; only an active"
                " licence can be varied",
                code="bad_transition",
            )
        applied = parse_date(applied_on, "applied_on")
        effective = parse_date(effective_on, "effective_on")
        if effective < applied:
            raise ValidationError("variation cannot take effect before applying", code="bad_range")
        if not (str(licence["granted_on"]) <= effective.isoformat() <= str(licence["expires_on"])):
            raise ValidationError(
                "variation must take effect inside the licence term", code="bad_range"
            )
        fee = bounded_int(fee_due_cents, "fee_due_cents", minimum=0, maximum=100_000_000)
        capacity: int | None = None
        opens: str | None = None
        closes: str | None = None
        next_day = 0
        holder = ""
        if kind == "capacity":
            if proposed_capacity is None:
                raise ValidationError(
                    "a capacity variation needs a proposed capacity", code="bad_variation"
                )
            capacity = bounded_int(
                proposed_capacity, "proposed_capacity", minimum=1, maximum=100_000
            )
            if capacity == licence["capacity_limit"]:
                raise ValidationError(
                    "proposed capacity matches the licence as it stands",
                    code="no_change",
                )
        elif kind == "hours":
            opens, closes, next_day = _hours(
                proposed_opens_at, proposed_closes_at, proposed_closes_next_day
            )
            if opens is None:
                raise ValidationError(
                    "an hours variation needs proposed hours", code="bad_variation"
                )
            if (opens, closes, next_day) == (
                licence["opens_at"],
                licence["closes_at"],
                int(bool(licence["closes_next_day"])),
            ):
                raise ValidationError(
                    "proposed hours match the licence as it stands", code="no_change"
                )
        elif kind == "holder":
            holder = clean_text(proposed_holder, "proposed_holder", max_length=120)
            if holder == licence["holder_name"]:
                raise ValidationError(
                    "proposed holder matches the licence as it stands", code="no_change"
                )
        pending = conn.execute(
            "SELECT id FROM licensing_variations"
            " WHERE licence_id = ? AND kind = ? AND status = 'applied'",
            (licence["id"], kind),
        ).fetchone()
        if pending is not None:
            raise ConflictError(
                f"{licence['code']} already has a {kind} variation awaiting decision",
                code="variation_pending",
            )
        cursor = conn.execute(
            "INSERT INTO licensing_variations (licence_id, kind, description,"
            " status, applied_on, effective_on, fee_due_cents,"
            " proposed_capacity, proposed_opens_at, proposed_closes_at,"
            " proposed_closes_next_day, proposed_holder)"
            " VALUES (?, ?, ?, 'applied', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                licence["id"],
                kind,
                clean_text(description, "description", max_length=1000),
                applied.isoformat(),
                effective.isoformat(),
                fee,
                capacity,
                opens,
                closes,
                next_day,
                holder,
            ),
        )
        variation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.variation_apply",
            "licensing_variation",
            variation_id,
            {"licence": licence["code"], "kind": kind},
        )
    return _variation_view(conn, variation_id)


def approve_variation(
    conn: sqlite3.Connection, actor: str, variation_id: int, *, decided_on: str
) -> dict[str, Any]:
    """Approve a variation once its fee is paid; the licence changes."""
    with mutate(conn):
        variation = _variation_view(conn, variation_id)
        if variation["status"] != "applied":
            raise StateError(
                f"variation #{variation_id} is {variation['status']};" " it cannot be approved",
                code="bad_transition",
            )
        licence = _licence_view(conn, int(variation["licence_id"]))
        if licence["status"] != "active":
            raise StateError(
                f"{licence['code']} is {licence['status']}; the variation cannot land",
                code="bad_transition",
            )
        if int(variation["fee_outstanding_cents"]) > 0:
            raise StateError(
                f"variation #{variation_id} still owes"
                f" {variation['fee_outstanding_cents']} cents of its fee",
                code="fee_unpaid",
            )
        decided = parse_date(decided_on, "decided_on")
        if decided.isoformat() < variation["applied_on"]:
            raise ValidationError("decision cannot precede the application", code="bad_range")
        updates: dict[str, Any] = {}
        if variation["kind"] == "capacity":
            if variation["proposed_capacity"] == licence["capacity_limit"]:
                raise StateError("capacity already matches the variation", code="no_change")
            updates["capacity_limit"] = variation["proposed_capacity"]
        elif variation["kind"] == "hours":
            updates["opens_at"] = variation["proposed_opens_at"]
            updates["closes_at"] = variation["proposed_closes_at"]
            updates["closes_next_day"] = int(bool(variation["proposed_closes_next_day"]))
        elif variation["kind"] == "holder":
            updates["holder_name"] = variation["proposed_holder"]
        conn.execute(
            "UPDATE licensing_variations SET status = 'approved', decided_on = ?" " WHERE id = ?",
            (decided.isoformat(), variation_id),
        )
        if updates:
            assignments = records.assignments_sql(
                updates,
                frozenset(
                    {"capacity_limit", "closes_at", "closes_next_day", "holder_name", "opens_at"}
                ),
            )
            conn.execute(
                f"UPDATE licensing_licences SET {assignments} WHERE id = ?",
                (*updates.values(), licence["id"]),
            )
        audit.record(
            conn,
            actor,
            "licensing.variation_approve",
            "licensing_variation",
            variation_id,
            {"licence": licence["code"], "kind": variation["kind"]},
        )
    return _variation_view(conn, variation_id)


def refuse_variation(
    conn: sqlite3.Connection, actor: str, variation_id: int, *, decided_on: str, note: str
) -> dict[str, Any]:
    """Refuse a variation application, with reasons."""
    _close_application(
        conn,
        actor,
        "licensing_variations",
        "licensing_variation",
        variation_id,
        status="refused",
        decided_on=decided_on,
        note=clean_text(note, "note", max_length=1000),
        action="licensing.variation_refuse",
    )
    return _variation_view(conn, variation_id)


def withdraw_variation(
    conn: sqlite3.Connection, actor: str, variation_id: int, *, decided_on: str
) -> dict[str, Any]:
    """Withdraw a pending variation application."""
    _close_application(
        conn,
        actor,
        "licensing_variations",
        "licensing_variation",
        variation_id,
        status="withdrawn",
        decided_on=decided_on,
        note="",
        action="licensing.variation_withdraw",
    )
    return _variation_view(conn, variation_id)


def list_variations(
    conn: sqlite3.Connection,
    *,
    licence_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List variation applications."""
    clauses: list[str] = []
    params: list[Any] = []
    if licence_code is not None:
        clauses.append("licence_id = ?")
        params.append(get_licence(conn, licence_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, APPLICATION_STATUSES, "status"))
    return _list(
        conn,
        "licensing_variations",
        clauses,
        params,
        "effective_on, id",
        lambda i: _variation_view(conn, i),
    )


# --------------------------------------------------------------- inspections


def _inspection_view(conn: sqlite3.Connection, inspection_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT i.*, v.code AS venue_code, ll.code AS licence_code,
               (SELECT COUNT(*) FROM licensing_inspection_actions a
                 WHERE a.inspection_id = i.id AND a.status = 'open')
                   AS open_actions,
               (SELECT COUNT(*) FROM licensing_inspection_actions a
                 WHERE a.inspection_id = i.id AND a.status = 'open'
                   AND a.severity IN ('high', 'critical'))
                   AS open_serious_actions
          FROM licensing_inspections i
          JOIN venues v ON v.id = i.venue_id
          LEFT JOIN licensing_licences ll ON ll.id = i.licence_id
         WHERE i.id = ?
        """,
        (inspection_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"inspection #{inspection_id} does not exist", code="inspection_not_found"
        )
    return view


def _venue_licence(
    conn: sqlite3.Connection, venue: dict[str, Any], licence_code: str | None
) -> dict[str, Any] | None:
    if licence_code is None:
        return None
    licence = get_licence(conn, licence_code)
    if int(licence["venue_id"]) != int(venue["id"]):
        raise ValidationError(
            f"{licence['code']} belongs to {licence['venue_code']}," f" not {venue['code']}",
            code="licence_venue_mismatch",
        )
    return licence


def record_inspection(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    authority: str,
    inspector: str,
    kind: str,
    outcome: str,
    visited_on: str,
    licence_code: str | None = None,
    summary: str = "",
) -> dict[str, Any]:
    """Record an authority inspection visit to a venue."""
    kind = _choice(kind, INSPECTION_KINDS, "kind")
    outcome = _choice(outcome, INSPECTION_OUTCOMES, "outcome")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        licence = _venue_licence(conn, venue, licence_code)
        visited = parse_date(visited_on, "visited_on")
        cursor = conn.execute(
            "INSERT INTO licensing_inspections (venue_id, licence_id,"
            " authority, inspector, kind, outcome, status, visited_on,"
            " summary) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                venue["id"],
                licence["id"] if licence else None,
                clean_text(authority, "authority", max_length=120),
                clean_text(inspector, "inspector", max_length=120),
                kind,
                outcome,
                visited.isoformat(),
                clean_text(summary, "summary", max_length=1000, allow_empty=True),
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.inspection_record",
            "licensing_inspection",
            inspection_id,
            {"venue": venue["code"], "kind": kind, "outcome": outcome},
        )
    return _inspection_view(conn, inspection_id)


def close_inspection(
    conn: sqlite3.Connection, actor: str, inspection_id: int, *, closed_on: str
) -> dict[str, Any]:
    """Close an inspection once serious actions are settled."""
    with mutate(conn):
        inspection = _inspection_view(conn, inspection_id)
        if inspection["status"] != "open":
            raise StateError(
                f"inspection #{inspection_id} is already closed", code="bad_transition"
            )
        if int(inspection["open_serious_actions"]) > 0:
            raise StateError(
                f"inspection #{inspection_id} still has"
                f" {inspection['open_serious_actions']} open high/critical action(s)",
                code="actions_open",
            )
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM licensing_inspection_actions" " WHERE inspection_id = ?",
            (inspection_id,),
        ).fetchone()
        if inspection["outcome"] in ("major_issues", "prohibition_recommended") and (
            total is None or int(total["n"]) == 0
        ):
            raise StateError(
                f"inspection #{inspection_id} found {inspection['outcome']}"
                " but raised no actions to track",
                code="actions_missing",
            )
        closed = parse_date(closed_on, "closed_on")
        if closed.isoformat() < inspection["visited_on"]:
            raise ValidationError("closure cannot precede the visit", code="bad_range")
        conn.execute(
            "UPDATE licensing_inspections SET status = 'closed', closed_on = ?" " WHERE id = ?",
            (closed.isoformat(), inspection_id),
        )
        audit.record(
            conn,
            actor,
            "licensing.inspection_close",
            "licensing_inspection",
            inspection_id,
            {},
        )
    return _inspection_view(conn, inspection_id)


def list_inspections(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    outcome: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List inspections, newest visit first."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if outcome is not None:
        clauses.append("outcome = ?")
        params.append(_choice(outcome, INSPECTION_OUTCOMES, "outcome"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("open", "closed"), "status"))
    return _list(
        conn,
        "licensing_inspections",
        clauses,
        params,
        "visited_on DESC, id DESC",
        lambda i: _inspection_view(conn, i),
    )


def _action_view(
    conn: sqlite3.Connection, action_id: int, *, on: date | None = None
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, i.venue_id, v.code AS venue_code, i.visited_on"
        " FROM licensing_inspection_actions a"
        " JOIN licensing_inspections i ON i.id = a.inspection_id"
        " JOIN venues v ON v.id = i.venue_id WHERE a.id = ?",
        (action_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"inspection action #{action_id} does not exist", code="action_not_found"
        )
    view["overdue"] = bool(
        on is not None and view["status"] == "open" and view["due_on"] < on.isoformat()
    )
    return view


def add_inspection_action(
    conn: sqlite3.Connection,
    actor: str,
    inspection_id: int,
    *,
    title: str,
    severity: str,
    due_on: str,
    detail: str = "",
) -> dict[str, Any]:
    """Raise a required action from an open inspection."""
    severity = _choice(severity, ACTION_SEVERITIES, "severity")
    with mutate(conn):
        inspection = _inspection_view(conn, inspection_id)
        if inspection["status"] != "open":
            raise StateError(
                f"inspection #{inspection_id} is closed; actions are settled",
                code="bad_transition",
            )
        due = parse_date(due_on, "due_on")
        if due.isoformat() < inspection["visited_on"]:
            raise ValidationError("action deadline cannot precede the visit", code="bad_range")
        cursor = conn.execute(
            "INSERT INTO licensing_inspection_actions (inspection_id, title,"
            " detail, severity, status, due_on)"
            " VALUES (?, ?, ?, ?, 'open', ?)",
            (
                inspection_id,
                clean_text(title, "title", max_length=200),
                clean_text(detail, "detail", max_length=1000, allow_empty=True),
                severity,
                due.isoformat(),
            ),
        )
        action_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.action_add",
            "licensing_inspection_action",
            action_id,
            {"inspection": inspection_id, "severity": severity},
        )
    return _action_view(conn, action_id)


def _set_action(
    conn: sqlite3.Connection,
    actor: str,
    action_id: int,
    *,
    status: str,
    on: str,
    evidence: str = "",
    note: str = "",
) -> dict[str, Any]:
    with mutate(conn):
        action = _action_view(conn, action_id)
        if action["status"] != "open":
            raise StateError(
                f"action #{action_id} is {action['status']}; it cannot become {status}",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day.isoformat() < action["visited_on"]:
            raise ValidationError("action cannot settle before the visit", code="bad_range")
        conn.execute(
            "UPDATE licensing_inspection_actions SET status = ?,"
            " completed_on = CASE WHEN ? = 'completed' THEN ? ELSE NULL END,"
            " evidence = ?, decision_note = ? WHERE id = ?",
            (
                status,
                status,
                day.isoformat(),
                clean_text(evidence, "evidence", max_length=1000, allow_empty=True),
                clean_text(note, "note", max_length=1000, allow_empty=True),
                action_id,
            ),
        )
        audit.record(
            conn,
            actor,
            f"licensing.action_{status}",
            "licensing_inspection_action",
            action_id,
            {"status": status},
        )
    return _action_view(conn, action_id)


def complete_action(
    conn: sqlite3.Connection, actor: str, action_id: int, *, on: str, evidence: str
) -> dict[str, Any]:
    """Complete an inspection action on written evidence."""
    return _set_action(
        conn,
        actor,
        action_id,
        status="completed",
        on=on,
        evidence=clean_text(evidence, "evidence", max_length=1000),
    )


def waive_action(
    conn: sqlite3.Connection, actor: str, action_id: int, *, on: str, note: str
) -> dict[str, Any]:
    """Waive an inspection action, with the authority's reason."""
    return _set_action(
        conn,
        actor,
        action_id,
        status="waived",
        on=on,
        note=clean_text(note, "note", max_length=1000),
    )


def list_actions(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    on: str | None = None,
    overdue_only: bool = False,
) -> list[dict[str, Any]]:
    """List inspection actions, flagging (or filtering) overdue ones."""
    day = parse_date(on, "on") if on is not None else None
    if overdue_only and day is None:
        raise ValidationError("overdue_only needs an 'on' date", code="bad_range")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("i.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("a.status = ?")
        params.append(_choice(status, ACTION_STATUSES, "status"))
    if severity is not None:
        clauses.append("a.severity = ?")
        params.append(_choice(severity, ACTION_SEVERITIES, "severity"))
    if overdue_only and day is not None:
        clauses.append("a.status = 'open' AND a.due_on < ?")
        params.append(day.isoformat())
    return _list(
        conn,
        "licensing_inspection_actions a" " JOIN licensing_inspections i ON i.id = a.inspection_id",
        clauses,
        params,
        "a.due_on, a.id",
        lambda i: _action_view(conn, i, on=day),
        id_column="a.id",
    )


# -------------------------------------------------------------------- notices


def _notice_view(conn: sqlite3.Connection, notice_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT n.*, v.code AS venue_code, ll.code AS licence_code"
        " FROM licensing_notices n"
        " JOIN venues v ON v.id = n.venue_id"
        " LEFT JOIN licensing_licences ll ON ll.id = n.licence_id"
        " WHERE n.id = ?",
        (notice_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"notice #{notice_id} does not exist", code="notice_not_found")
    return view


def issue_notice(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    kind: str,
    authority: str,
    reference: str,
    issued_on: str,
    effective_on: str,
    grounds: str,
    licence_code: str | None = None,
    compliance_due_on: str | None = None,
    required_action: str = "",
) -> dict[str, Any]:
    """Record an improvement or prohibition notice against a venue."""
    kind = _choice(kind, NOTICE_KINDS, "kind")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        licence = _venue_licence(conn, venue, licence_code)
        issued = parse_date(issued_on, "issued_on")
        effective = parse_date(effective_on, "effective_on")
        if effective < issued:
            raise ValidationError("notice cannot bite before it is issued", code="bad_range")
        due = parse_date(compliance_due_on, "compliance_due_on") if compliance_due_on else None
        if kind == "improvement" and due is None:
            raise ValidationError(
                "an improvement notice needs a compliance deadline", code="bad_notice"
            )
        if due is not None and due < effective:
            raise ValidationError(
                "compliance deadline cannot precede the notice taking effect",
                code="bad_range",
            )
        ref = clean_text(reference, "reference", max_length=60)
        if conn.execute("SELECT id FROM licensing_notices WHERE reference = ?", (ref,)).fetchone():
            raise ConflictError(f"notice reference {ref} already exists", code="notice_exists")
        cursor = conn.execute(
            "INSERT INTO licensing_notices (venue_id, licence_id, kind,"
            " authority, reference, status, issued_on, effective_on,"
            " compliance_due_on, grounds, required_action)"
            " VALUES (?, ?, ?, ?, ?, 'in_force', ?, ?, ?, ?, ?)",
            (
                venue["id"],
                licence["id"] if licence else None,
                kind,
                clean_text(authority, "authority", max_length=120),
                ref,
                issued.isoformat(),
                effective.isoformat(),
                due.isoformat() if due else None,
                clean_text(grounds, "grounds", max_length=1000),
                clean_text(required_action, "required_action", max_length=1000, allow_empty=True),
            ),
        )
        notice_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "licensing.notice_issue",
            "licensing_notice",
            notice_id,
            {"venue": venue["code"], "kind": kind, "reference": ref},
        )
    return _notice_view(conn, notice_id)


def _set_notice(
    conn: sqlite3.Connection,
    actor: str,
    notice_id: int,
    *,
    status: str,
    allowed_from: tuple[str, ...],
    on: str,
    note: str,
    action: str,
    guard: Callable[[dict[str, Any]], str] | None = None,
) -> dict[str, Any]:
    # ``guard`` re-runs the caller's notice checks against the
    # notice as read inside the write transaction and returns the
    # note to store.
    with mutate(conn):
        notice = _notice_view(conn, notice_id)
        if guard is not None:
            note = guard(notice)
        if notice["status"] not in allowed_from:
            raise StateError(
                f"notice #{notice_id} is {notice['status']}; it cannot become {status}",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day.isoformat() < notice["effective_on"]:
            raise ValidationError(
                "notice cannot change state before it takes effect", code="bad_range"
            )
        conn.execute(
            "UPDATE licensing_notices SET status = ?,"
            " lifted_on = CASE WHEN ? IN ('lifted', 'withdrawn')"
            " THEN ? ELSE lifted_on END,"
            " decision_note = ? WHERE id = ?",
            (
                status,
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=1000, allow_empty=True),
                notice_id,
            ),
        )
        audit.record(conn, actor, action, "licensing_notice", notice_id, {"status": status})
    return _notice_view(conn, notice_id)


def appeal_notice(
    conn: sqlite3.Connection, actor: str, notice_id: int, *, on: str, note: str
) -> dict[str, Any]:
    """Mark a notice under appeal; it still restricts the venue."""
    return _set_notice(
        conn,
        actor,
        notice_id,
        status="under_appeal",
        allowed_from=("in_force",),
        on=on,
        note=clean_text(note, "note", max_length=1000),
        action="licensing.notice_appeal",
    )


def lift_notice(
    conn: sqlite3.Connection, actor: str, notice_id: int, *, on: str, note: str
) -> dict[str, Any]:
    """Lift a notice; a prohibition needs a clean follow-up visit."""

    def guard(notice: dict[str, Any]) -> str:
        if notice["kind"] == "prohibition" and notice["status"] in (
            "in_force",
            "under_appeal",
        ):
            follow_up = conn.execute(
                "SELECT i.id FROM licensing_inspections i"
                " WHERE i.venue_id = ? AND i.kind = 'follow_up'"
                " AND i.visited_on >= ?"
                " AND i.outcome IN ('satisfactory', 'minor_issues')"
                " AND NOT EXISTS (SELECT 1 FROM licensing_inspection_actions a"
                "   WHERE a.inspection_id = i.id AND a.status = 'open'"
                "   AND a.severity IN ('high', 'critical'))"
                " ORDER BY i.visited_on DESC, i.id DESC LIMIT 1",
                (notice["venue_id"], notice["issued_on"]),
            ).fetchone()
            if follow_up is None:
                raise StateError(
                    "a prohibition lifts only after a follow-up inspection"
                    " with a satisfactory or minor outcome and no open"
                    " high/critical actions",
                    code="follow_up_required",
                )
        return clean_text(note, "note", max_length=1000)

    guard(_notice_view(conn, notice_id))
    return _set_notice(
        conn,
        actor,
        notice_id,
        status="lifted",
        allowed_from=("in_force", "under_appeal"),
        on=on,
        note=note,
        action="licensing.notice_lift",
        guard=guard,
    )


def withdraw_notice(
    conn: sqlite3.Connection, actor: str, notice_id: int, *, on: str, note: str
) -> dict[str, Any]:
    """Withdraw a notice issued in error."""
    return _set_notice(
        conn,
        actor,
        notice_id,
        status="withdrawn",
        allowed_from=("in_force", "under_appeal"),
        on=on,
        note=clean_text(note, "note", max_length=1000),
        action="licensing.notice_withdraw",
    )


def list_notices(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List enforcement notices, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, NOTICE_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, NOTICE_STATUSES, "status"))
    return _list(
        conn,
        "licensing_notices",
        clauses,
        params,
        "issued_on DESC, id DESC",
        lambda i: _notice_view(conn, i),
    )


# ------------------------------------------------------------------- reports


def _seats_sold(conn: sqlite3.Connection, venue_id: int, day: date) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM tickets t"
        " JOIN performances p ON p.id = t.performance_id"
        " JOIN stages s ON s.id = p.stage_id"
        " WHERE s.venue_id = ? AND substr(p.starts_at, 1, 10) = ?"
        " AND p.status IN ('scheduled', 'on_sale', 'performed')"
        " AND t.status IN ('held', 'sold')",
        (venue_id, day.isoformat()),
    ).fetchone()
    return int(row["n"]) if row else 0


def _minutes(clock: str, next_day: bool) -> int:
    parsed = parse_time(clock, "time")
    return parsed.hour * 60 + parsed.minute + (1440 if next_day else 0)


def gate_report(
    conn: sqlite3.Connection,
    venue_code: str,
    *,
    on: str,
    audience: int | None = None,
    finish_time: str | None = None,
    finish_next_day: bool = False,
) -> dict[str, Any]:
    """May this venue legally host a performance on a date?"""
    venue = venues.get_venue(conn, venue_code)
    day = parse_date(on, "on")
    expected = (
        bounded_int(audience, "audience", minimum=0, maximum=100_000)
        if audience is not None
        else None
    )
    licences = list_licences(conn, venue_code=str(venue["code"]))
    in_force = [licence for licence in licences if _in_force(conn, licence, day)]
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def block(code: str, message: str) -> None:
        blockers.append({"code": code, "message": message})

    def warn(code: str, message: str) -> None:
        warnings.append({"code": code, "message": message})

    if venue["status"] != "open":
        block("venue_not_open", f"{venue['code']} is {venue['status']}")
    premises = [licence for licence in licences if licence["kind"] == "premises"]
    premises_live = [licence for licence in in_force if licence["kind"] == "premises"]
    if not premises_live:
        suspended = [licence for licence in premises if licence["status"] == "suspended"]
        if suspended:
            block(
                "premises_suspended",
                f"premises licence {suspended[0]['code']} is suspended",
            )
        elif premises:
            block(
                "premises_not_in_force",
                f"no premises licence covers {venue['code']} on {day.isoformat()}",
            )
        else:
            block(
                "premises_missing",
                f"{venue['code']} has no premises licence at all",
            )
    for licence in in_force:
        expires = parse_date(str(licence["expires_on"]), "expires_on")
        if 0 <= (expires - day).days <= 30:
            warn(
                "licence_expiring",
                f"{licence['code']} ({licence['kind']}) expires" f" {licence['expires_on']}",
            )
        if int(licence["breached_conditions"]) > 0:
            block(
                "condition_breached",
                f"{licence['code']} has {licence['breached_conditions']}" " breached condition(s)",
            )
    overdue_conditions = [
        condition
        for condition in list_conditions(conn, on=day.isoformat())
        if condition["overdue"] and condition["venue_code"] == venue["code"]
    ]
    for condition in overdue_conditions:
        warn(
            "condition_overdue",
            f"condition #{condition['id']} on {condition['licence_code']}"
            f" was due {condition['due_on']}",
        )
    for notice in list_notices(conn, venue_code=str(venue["code"])):
        if notice["status"] not in ("in_force", "under_appeal"):
            continue
        if notice["effective_on"] > day.isoformat():
            continue
        if notice["lifted_on"] is not None and notice["lifted_on"] <= day.isoformat():
            continue
        if notice["kind"] == "prohibition":
            block(
                "prohibition_in_force",
                f"prohibition notice {notice['reference']} is in force",
            )
        elif (
            notice["compliance_due_on"] is not None
            and notice["compliance_due_on"] < day.isoformat()
        ):
            block(
                "improvement_overdue",
                f"improvement notice {notice['reference']} was due"
                f" {notice['compliance_due_on']}",
            )
        else:
            warn(
                "improvement_in_force",
                f"improvement notice {notice['reference']} is in force"
                f" until {notice['compliance_due_on']}",
            )
    for action in list_actions(
        conn, venue_code=str(venue["code"]), on=day.isoformat(), overdue_only=True
    ):
        message = (
            f"{action['severity']} inspection action #{action['id']}" f" was due {action['due_on']}"
        )
        if action["severity"] in ("high", "critical"):
            block("action_overdue", message)
        else:
            warn("action_overdue", message)
    capacities = [
        int(licence["capacity_limit"])
        for licence in in_force
        if licence["capacity_limit"] is not None
    ]
    capacity_limit = min(capacities) if capacities else None
    sold = _seats_sold(conn, int(venue["id"]), day)
    crowd = max(expected or 0, sold)
    if capacity_limit is not None and crowd > capacity_limit:
        block(
            "capacity_exceeded",
            f"audience of {crowd} exceeds the licensed capacity" f" of {capacity_limit}",
        )
    if finish_time is not None:
        finish = _minutes(finish_time, finish_next_day)
        for licence in premises_live:
            if licence["closes_at"] is None:
                warn(
                    "hours_unset",
                    f"{licence['code']} sets no licensed closing time",
                )
            elif finish > _minutes(str(licence["closes_at"]), bool(licence["closes_next_day"])):
                block(
                    "past_licensed_hours",
                    f"finishing at {finish_time} is past the licensed"
                    f" close of {licence['closes_at']}"
                    f"{' next day' if licence['closes_next_day'] else ''}"
                    f" on {licence['code']}",
                )
    return {
        "venue_code": venue["code"],
        "on": day.isoformat(),
        "may_host": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "licences_in_force": [licence["code"] for licence in in_force],
        "capacity_limit": capacity_limit,
        "audience": expected,
        "seats_sold": sold,
    }


def expiry_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """Live licences expired or expiring inside the horizon."""
    day = parse_date(on, "on")
    horizon = bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    rows: list[dict[str, Any]] = []
    for licence in list_licences(conn):
        if licence["status"] not in ("active", "suspended"):
            continue
        expires = parse_date(str(licence["expires_on"]), "expires_on")
        days_left = (expires - day).days
        if days_left <= horizon:
            rows.append(
                {
                    **licence,
                    "days_left": days_left,
                    "renewal_pending": int(licence["pending_renewals"]) > 0,
                }
            )
    rows.sort(key=lambda row: (int(row["days_left"]), str(row["code"])))
    return rows


def fee_ledger_report(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    """Fees paid per venue, year and kind, plus what is still owed."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("ll.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if year is not None:
        bounded_int(year, "year", minimum=1900, maximum=2100)
        clauses.append("substr(p.paid_on, 1, 4) = ?")
        params.append(f"{year:04d}")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = rows_list(
        conn.execute(
            f"""
            SELECT v.code AS venue_code,
                   CAST(substr(p.paid_on, 1, 4) AS INTEGER) AS year,
                   p.kind, COUNT(*) AS payments,
                   SUM(p.amount_cents) AS paid_cents
              FROM licensing_fee_payments p
              JOIN licensing_licences ll ON ll.id = p.licence_id
              JOIN venues v ON v.id = ll.venue_id
              {where}
             GROUP BY v.code, year, p.kind
             ORDER BY v.code, year, p.kind
            """,
            params,
        ).fetchall()
    )
    outstanding = 0
    for licence in list_licences(conn, venue_code=venue_code):
        if licence["status"] in ("applied", "active", "suspended"):
            outstanding += int(licence["fee_outstanding_cents"])
    for renewal in list_renewals(conn, status="applied"):
        if venue_code is None or renewal["venue_code"] == venue_code.upper():
            outstanding += int(renewal["fee_outstanding_cents"])
    for variation in list_variations(conn, status="applied"):
        if venue_code is None or variation["venue_code"] == venue_code.upper():
            outstanding += int(variation["fee_outstanding_cents"])
    return {
        "rows": rows,
        "paid_cents": sum(int(row["paid_cents"]) for row in rows),
        "outstanding_cents": outstanding,
    }
