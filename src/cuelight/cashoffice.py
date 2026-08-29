"""Box-office cash office: tills, banking and card settlement.

A **till session** is one operator's shift on one till at one venue,
optionally tied to a performance, opened with a cash float. During
the shift the operator records **movements** by tender (cash, card,
voucher, other): pay-ins (takings and change brought to the till),
pay-outs, refund payouts and safe drops (cash only, into the safe).
Box-office orders carry no tender field, so expected money is
derived from the float plus recorded movements alone; a linked
performance's order total is reported alongside for eyeballing, but
never folded into the expected figures.

At the end of the shift the operator **counts** each tender. The
variance per tender is counted minus expected. A session whose
largest tender variance (or total variance) exceeds its threshold
cannot close until a written explanation is recorded and a second
person -- never the operator -- signs the count off. Banking
**batches** sweep closed sessions' counted cash less the float
retained in the safe; a session is banked once only. **Card
settlements** price an acquirer period: gross, a fee in basis
points, and any pending **chargebacks** from earlier settlements of
the same venue and provider, giving the net actually paid.
Money is integer USD cents throughout.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from cuelight import audit, venues
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
)

TENDERS = ("cash", "card", "voucher", "other")
MOVEMENT_KINDS = ("pay_in", "pay_out", "refund_payout", "safe_drop")
MOVEMENT_SIGN = {"pay_in": 1, "pay_out": -1, "refund_payout": -1, "safe_drop": -1}
SESSION_STATUSES = ("open", "counted", "closed", "void")
SETTLEMENT_STATUSES = ("pending", "settled", "void")
CHARGEBACK_STATUSES = ("pending", "applied", "void")
DEFAULT_THRESHOLD_CENTS = 500


def compute_expected(opening_float_cents: int, movements: list[dict[str, Any]]) -> dict[str, int]:
    """Expected money per tender: float (cash) plus signed movements."""
    expected = {tender: 0 for tender in TENDERS}
    expected["cash"] = opening_float_cents
    for movement in movements:
        kind = choice(str(movement["kind"]), MOVEMENT_KINDS, "kind")
        tender = choice(str(movement["tender"]), TENDERS, "tender")
        expected[tender] += MOVEMENT_SIGN[kind] * int(movement["amount_cents"])
    return expected


def compute_variance(
    expected: dict[str, int], counted: dict[str, int], threshold_cents: int
) -> dict[str, Any]:
    """Counted-minus-expected per tender, with the threshold verdict."""
    by_tender = {tender: counted.get(tender, 0) - expected.get(tender, 0) for tender in TENDERS}
    total = sum(by_tender.values())
    largest = max((abs(value) for value in by_tender.values()), default=0)
    return {
        "by_tender": by_tender,
        "total_cents": total,
        "largest_tender_cents": largest,
        "threshold_cents": threshold_cents,
        "over_threshold": largest > threshold_cents or abs(total) > threshold_cents,
    }


def settlement_figures(gross_cents: int, fee_bp: int, chargeback_cents: int) -> dict[str, int]:
    """Price one settlement: fee in basis points, net after chargebacks."""
    bounded_cents(gross_cents, "gross_cents", maximum=1_000_000_000)
    bounded_int(fee_bp, "fee_bp", minimum=0, maximum=10_000)
    bounded_cents(chargeback_cents, "chargeback_cents", maximum=1_000_000_000)
    fee = apply_bp(gross_cents, fee_bp)
    return {
        "gross_cents": gross_cents,
        "fee_bp": fee_bp,
        "fee_cents": fee,
        "chargeback_cents": chargeback_cents,
        "net_cents": gross_cents - fee - chargeback_cents,
    }


# ----------------------------------------------------------------- fetchers


def _session_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, v.code AS venue_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code,"
        " (SELECT COUNT(*) FROM till_movements m WHERE m.session_id = s.id)"
        "   AS movement_count,"
        " b.code AS banking_batch_code, bs.banked_cents, bs.retained_float_cents"
        " FROM till_sessions s JOIN venues v ON v.id = s.venue_id"
        " LEFT JOIN performances pf ON pf.id = s.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id"
        " LEFT JOIN banking_batch_sessions bs ON bs.session_id = s.id"
        " LEFT JOIN banking_batches b ON b.id = bs.batch_id"
        " WHERE s.code = ?",
        (clean_code(code, "till session code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"till session {code} not found", code="till_session_not_found")
    return dict(row)


def _batch_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, v.code AS venue_code,"
        " (SELECT COUNT(*) FROM banking_batch_sessions bs WHERE bs.batch_id = b.id)"
        "   AS session_count"
        " FROM banking_batches b JOIN venues v ON v.id = b.venue_id WHERE b.code = ?",
        (clean_code(code, "banking batch code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"banking batch {code} not found", code="banking_batch_not_found")
    return dict(row)


def _settlement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, v.code AS venue_code,"
        " (SELECT COUNT(*) FROM card_chargebacks c"
        "   WHERE c.applied_settlement_id = s.id AND c.status = 'applied')"
        "   AS applied_chargebacks,"
        " (SELECT COUNT(*) FROM card_chargebacks c"
        "   WHERE c.settlement_id = s.id AND c.status = 'pending')"
        "   AS pending_chargebacks"
        " FROM card_settlements s JOIN venues v ON v.id = s.venue_id WHERE s.code = ?",
        (clean_code(code, "card settlement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"card settlement {code} not found", code="card_settlement_not_found")
    return dict(row)


def _chargeback_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, s.code AS settlement_code, s.provider, v.code AS venue_code,"
        " a.code AS applied_settlement_code"
        " FROM card_chargebacks c"
        " JOIN card_settlements s ON s.id = c.settlement_id"
        " JOIN venues v ON v.id = s.venue_id"
        " LEFT JOIN card_settlements a ON a.id = c.applied_settlement_id"
        " WHERE c.code = ?",
        (clean_code(code, "chargeback code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"chargeback {code} not found", code="chargeback_not_found")
    return dict(row)


def _movements(conn: sqlite3.Connection, session_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT m.*, s.code AS session_code FROM till_movements m"
        " JOIN till_sessions s ON s.id = m.session_id"
        " WHERE m.session_id = ? ORDER BY m.occurred_at, m.id",
        (session_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _counts(conn: sqlite3.Connection, session_id: int) -> dict[str, int] | None:
    rows = conn.execute(
        "SELECT tender, counted_cents FROM till_counts WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    if not rows:
        return None
    found = {str(row["tender"]): int(row["counted_cents"]) for row in rows}
    return {tender: found.get(tender, 0) for tender in TENDERS}


def _boxoffice_sales_cents(conn: sqlite3.Connection, performance_id: int | None) -> int | None:
    """Order money for a performance, informational only (no tender split)."""
    if performance_id is None:
        return None
    row = conn.execute(
        "SELECT COALESCE(SUM(total_cents - refunded_cents), 0) AS cents,"
        " COUNT(*) AS n FROM orders WHERE performance_id = ?"
        " AND status IN ('completed', 'partially_refunded')",
        (performance_id,),
    ).fetchone()
    return int(row["cents"])


# --------------------------------------------------------------- sessions


def open_session(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    operator_name: str,
    till_label: str,
    business_on: str,
    opened_at: str,
    opening_float_cents: int = 0,
    variance_threshold_cents: int = DEFAULT_THRESHOLD_CENTS,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Open one operator's till session with its cash float."""
    actor = require_actor(actor)
    session_code = clean_code(code, "till session code")
    operator = clean_text(operator_name, "operator_name")
    till = clean_text(till_label, "till_label", max_length=64)
    business = parse_date(business_on, "business_on")
    opened = parse_datetime(opened_at, "opened_at")
    if opened.date() != business:
        raise ValidationError("opened_at must fall on the business date", code="bad_business_date")
    bounded_cents(opening_float_cents, "opening_float_cents")
    bounded_cents(variance_threshold_cents, "variance_threshold_cents", maximum=10_000_000)
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        if performance_id is not None:
            row = conn.execute(
                "SELECT pf.starts_at, pf.status, st.venue_id FROM performances pf"
                " JOIN stages st ON st.id = pf.stage_id WHERE pf.id = ?",
                (performance_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(
                    f"performance #{performance_id} not found", code="performance_not_found"
                )
            if int(row["venue_id"]) != int(venue["id"]):
                raise ValidationError(
                    "performance is at a different venue", code="performance_venue_mismatch"
                )
            if parse_datetime(str(row["starts_at"]), "starts_at").date() != business:
                raise ValidationError(
                    "performance does not fall on the business date",
                    code="performance_date_mismatch",
                )
            if row["status"] == "cancelled":
                raise StateError("performance is cancelled", code="performance_cancelled")
        if conn.execute("SELECT id FROM till_sessions WHERE code = ?", (session_code,)).fetchone():
            raise ConflictError(
                f"till session {session_code} already exists", code="till_session_exists"
            )
        clash = conn.execute(
            "SELECT code, operator_name, till_label FROM till_sessions"
            " WHERE venue_id = ? AND status IN ('open', 'counted')"
            " AND (operator_name = ? COLLATE NOCASE OR till_label = ? COLLATE NOCASE)",
            (venue["id"], operator, till),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"session {clash['code']} is still live for operator"
                f" {clash['operator_name']} on till {clash['till_label']}",
                code="till_session_live",
            )
        cursor = conn.execute(
            "INSERT INTO till_sessions (code, venue_id, performance_id,"
            " operator_name, till_label, business_on, opened_at,"
            " opening_float_cents, variance_threshold_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_code,
                venue["id"],
                performance_id,
                operator,
                till,
                business.isoformat(),
                format_datetime(opened),
                opening_float_cents,
                variance_threshold_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.session_open",
            "till_session",
            int(cursor.lastrowid or 0),
            {
                "code": session_code,
                "venue": venue["code"],
                "operator": operator,
                "till": till,
                "float_cents": opening_float_cents,
            },
        )
    return get_session(conn, session_code)


def get_session(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One session with expected, counted and variance by tender."""
    session = _session_record(conn, code)
    movements = _movements(conn, int(session["id"]))
    expected = compute_expected(int(session["opening_float_cents"]), movements)
    counted = _counts(conn, int(session["id"]))
    session["expected_cents"] = expected
    session["counted_cents"] = counted
    session["variance"] = (
        compute_variance(expected, counted, int(session["variance_threshold_cents"]))
        if counted is not None
        else None
    )
    summary: dict[str, dict[str, int]] = {}
    for movement in movements:
        bucket = summary.setdefault(str(movement["kind"]), {"count": 0, "amount_cents": 0})
        bucket["count"] += 1
        bucket["amount_cents"] += int(movement["amount_cents"])
    session["movements_by_kind"] = summary
    session["boxoffice_sales_cents"] = _boxoffice_sales_cents(conn, session["performance_id"])
    session["bankable_cash_cents"] = (
        max(0, counted["cash"] - int(session["opening_float_cents"]))
        if counted is not None
        else None
    )
    return session


def list_sessions(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
    operator_name: str | None = None,
    business_on: str | None = None,
) -> list[dict[str, Any]]:
    """Till sessions in business-date order, optionally filtered."""
    if status is not None:
        choice(status, SESSION_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if operator_name is not None:
        clauses.append("operator_name = ? COLLATE NOCASE")
        params.append(clean_text(operator_name, "operator_name"))
    if business_on is not None:
        clauses.append("business_on = ?")
        params.append(parse_date(business_on, "business_on").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM till_sessions {where} ORDER BY business_on, opened_at, code",
        params,
    ).fetchall()
    return [get_session(conn, str(row["code"])) for row in rows]


def add_movement(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    *,
    code: str,
    kind: str,
    amount_cents: int,
    occurred_at: str,
    tender: str = "cash",
    reference: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Record one cash movement; expected tender money may not go negative."""
    actor = require_actor(actor)
    movement_code = clean_code(code, "movement code")
    choice(kind, MOVEMENT_KINDS, "kind")
    choice(tender, TENDERS, "tender")
    bounded_cents(amount_cents, "amount_cents", minimum=1)
    occurred = parse_datetime(occurred_at, "occurred_at")
    if kind == "safe_drop" and tender != "cash":
        raise ValidationError("a safe drop is cash only", code="safe_drop_tender")
    clean_reference = clean_text(reference, "reference", allow_empty=True)
    if kind in ("refund_payout", "safe_drop") and not clean_reference:
        raise ValidationError(f"a {kind} needs a reference", code="movement_reference_required")
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] != "open":
            raise StateError(
                f"till session {session['code']} is {session['status']};"
                " movements need an open session",
                code="bad_till_transition",
            )
        if occurred < parse_datetime(str(session["opened_at"]), "opened_at"):
            raise ValidationError(
                "a movement cannot predate the session opening", code="bad_movement_time"
            )
        if conn.execute(
            "SELECT id FROM till_movements WHERE code = ?", (movement_code,)
        ).fetchone():
            raise ConflictError(f"movement {movement_code} already exists", code="movement_exists")
        movements = _movements(conn, int(session["id"]))
        expected = compute_expected(int(session["opening_float_cents"]), movements)
        after = expected[tender] + MOVEMENT_SIGN[kind] * amount_cents
        if after < 0:
            raise ConflictError(
                f"expected {tender} is {expected[tender]} cents;"
                f" a {kind} of {amount_cents} would take it below zero",
                code="movement_exceeds_expected",
            )
        cursor = conn.execute(
            "INSERT INTO till_movements (code, session_id, kind, tender,"
            " amount_cents, reference, note, occurred_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                movement_code,
                session["id"],
                kind,
                tender,
                amount_cents,
                clean_reference,
                clean_text(note, "note", max_length=500, allow_empty=True),
                format_datetime(occurred),
            ),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.movement_add",
            "till_movement",
            int(cursor.lastrowid or 0),
            {
                "code": movement_code,
                "session": session["code"],
                "kind": kind,
                "tender": tender,
                "amount_cents": amount_cents,
            },
        )
    return get_session(conn, session_code)


def list_movements(conn: sqlite3.Connection, session_code: str) -> list[dict[str, Any]]:
    """Every movement of one session, in time order."""
    session = _session_record(conn, session_code)
    return _movements(conn, int(session["id"]))


def count_session(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    *,
    counted_cents: dict[str, int],
    counted_at: str,
    explanation: str = "",
) -> dict[str, Any]:
    """Count each tender; a recount clears any earlier sign-off."""
    actor = require_actor(actor)
    for tender, amount in counted_cents.items():
        choice(tender, TENDERS, "tender")
        bounded_cents(amount, f"{tender} counted_cents")
    counted_moment = parse_datetime(counted_at, "counted_at")
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] not in ("open", "counted"):
            raise StateError(
                f"till session {session['code']} is {session['status']} and cannot be counted",
                code="bad_till_transition",
            )
        if counted_moment < parse_datetime(str(session["opened_at"]), "opened_at"):
            raise ValidationError(
                "a count cannot predate the session opening", code="bad_count_time"
            )
        clean_explanation = clean_text(
            explanation, "explanation", max_length=1000, allow_empty=True
        )
        conn.execute("DELETE FROM till_counts WHERE session_id = ?", (session["id"],))
        for tender in TENDERS:
            conn.execute(
                "INSERT INTO till_counts (session_id, tender, counted_cents)" " VALUES (?, ?, ?)",
                (session["id"], tender, counted_cents.get(tender, 0)),
            )
        conn.execute(
            "UPDATE till_sessions SET status = 'counted', counted_at = ?,"
            " variance_explanation = ?, signer_name = '', signed_off_at = NULL"
            " WHERE id = ?",
            (format_datetime(counted_moment), clean_explanation, session["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.session_count",
            "till_session",
            int(session["id"]),
            {"code": session["code"], "counted_cents": counted_cents},
        )
    return get_session(conn, session_code)


def explain_variance(
    conn: sqlite3.Connection, actor: str, session_code: str, *, explanation: str
) -> dict[str, Any]:
    """Record the written explanation for an over-threshold variance."""
    actor = require_actor(actor)
    clean_explanation = clean_text(explanation, "explanation", max_length=1000)
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] != "counted":
            raise StateError(
                f"till session {session['code']} is {session['status']};"
                " count it before explaining a variance",
                code="bad_till_transition",
            )
        conn.execute(
            "UPDATE till_sessions SET variance_explanation = ? WHERE id = ?",
            (clean_explanation, session["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.session_explain",
            "till_session",
            int(session["id"]),
            {"code": session["code"]},
        )
    return get_session(conn, session_code)


def sign_off_session(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    *,
    signer_name: str,
    signed_off_at: str,
) -> dict[str, Any]:
    """Second-person sign-off of a count; never the operator."""
    actor = require_actor(actor)
    signer = clean_text(signer_name, "signer_name")
    moment = parse_datetime(signed_off_at, "signed_off_at")
    with mutate(conn):
        view = get_session(conn, session_code)
        if view["status"] != "counted":
            raise StateError(
                f"till session {view['code']} is {view['status']};"
                " only a counted session can be signed off",
                code="bad_till_transition",
            )
        if signer.casefold() == str(view["operator_name"]).casefold():
            raise ConflictError(
                "the operator cannot sign off their own count", code="signer_is_operator"
            )
        variance = view["variance"]
        if variance and variance["over_threshold"] and not view["variance_explanation"]:
            raise StateError(
                "an over-threshold variance needs a written explanation" " before sign-off",
                code="variance_unexplained",
            )
        if moment < parse_datetime(str(view["counted_at"]), "counted_at"):
            raise ValidationError("sign-off cannot predate the count", code="bad_signoff_time")
        conn.execute(
            "UPDATE till_sessions SET signer_name = ?, signed_off_at = ? WHERE id = ?",
            (signer, format_datetime(moment), view["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.session_signoff",
            "till_session",
            int(view["id"]),
            {"code": view["code"], "signer": signer},
        )
    return get_session(conn, session_code)


def close_session(
    conn: sqlite3.Connection, actor: str, session_code: str, *, closed_at: str
) -> dict[str, Any]:
    """Close a counted session, gated on explanation and sign-off."""
    actor = require_actor(actor)
    closed = parse_datetime(closed_at, "closed_at")
    with mutate(conn):
        view = get_session(conn, session_code)
        if view["status"] != "counted":
            raise StateError(
                f"till session {view['code']} is {view['status']};" " count it before closing",
                code="bad_till_transition",
            )
        if closed < parse_datetime(str(view["counted_at"]), "counted_at"):
            raise ValidationError("closing cannot predate the count", code="bad_close_time")
        variance = view["variance"]
        if variance and variance["over_threshold"]:
            if not view["variance_explanation"]:
                raise StateError(
                    f"variance of {variance['total_cents']} cents exceeds the"
                    f" {variance['threshold_cents']} cent threshold and is unexplained",
                    code="variance_unexplained",
                )
            if not view["signer_name"]:
                raise StateError(
                    "an over-threshold variance needs a second-person sign-off" " before closing",
                    code="signoff_required",
                )
        conn.execute(
            "UPDATE till_sessions SET status = 'closed', closed_at = ? WHERE id = ?",
            (format_datetime(closed), view["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.session_close",
            "till_session",
            int(view["id"]),
            {
                "code": view["code"],
                "variance_cents": variance["total_cents"] if variance else 0,
                "over_threshold": bool(variance and variance["over_threshold"]),
            },
        )
    return get_session(conn, session_code)


def void_session(
    conn: sqlite3.Connection, actor: str, session_code: str, *, reason: str
) -> dict[str, Any]:
    """Void an open session opened in error; movements forbid it."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] != "open":
            raise StateError(
                f"till session {session['code']} is {session['status']} and cannot be voided",
                code="bad_till_transition",
            )
        if int(session["movement_count"]) > 0:
            raise StateError(
                "a session with movements cannot be voided; count and close it",
                code="session_has_movements",
            )
        conn.execute(
            "UPDATE till_sessions SET status = 'void', void_reason = ? WHERE id = ?",
            (clean_reason, session["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.session_void",
            "till_session",
            int(session["id"]),
            {"code": session["code"], "reason": clean_reason},
        )
    return get_session(conn, session_code)


# ---------------------------------------------------------------- banking


def create_banking_batch(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    bank_reference: str,
    deposit_on: str,
    session_codes: list[str],
    notes: str = "",
) -> dict[str, Any]:
    """Sweep closed sessions' bankable cash into one bank deposit."""
    actor = require_actor(actor)
    batch_code = clean_code(code, "banking batch code")
    reference = clean_text(bank_reference, "bank_reference")
    deposit = parse_date(deposit_on, "deposit_on")
    if not session_codes:
        raise ValidationError("a banking batch needs sessions", code="no_sessions")
    cleaned = [clean_code(item, "till session code") for item in session_codes]
    if len(set(cleaned)) != len(cleaned):
        raise ValidationError("a session is listed twice", code="duplicate_session")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        views = [get_session(conn, item) for item in cleaned]
        for view in views:
            if int(view["venue_id"]) != int(venue["id"]):
                raise ValidationError(
                    f"session {view['code']} is at {view['venue_code']}," f" not {venue['code']}",
                    code="session_venue_mismatch",
                )
            if view["status"] != "closed":
                raise StateError(
                    f"till session {view['code']} is {view['status']};"
                    " only closed sessions bank",
                    code="session_not_closed",
                )
            if view["banking_batch_code"]:
                raise ConflictError(
                    f"till session {view['code']} was already banked in"
                    f" {view['banking_batch_code']}",
                    code="session_already_banked",
                )
            if not view["bankable_cash_cents"]:
                raise ConflictError(
                    f"till session {view['code']} has no bankable cash" " above its retained float",
                    code="nothing_to_bank",
                )
            if deposit < parse_date(str(view["business_on"]), "business_on"):
                raise ValidationError(
                    "the deposit cannot predate a session's business date",
                    code="bad_deposit_date",
                )
        total = sum(int(view["bankable_cash_cents"]) for view in views)
        if conn.execute("SELECT id FROM banking_batches WHERE code = ?", (batch_code,)).fetchone():
            raise ConflictError(
                f"banking batch {batch_code} already exists", code="banking_batch_exists"
            )
        if conn.execute(
            "SELECT id FROM banking_batches WHERE venue_id = ? AND bank_reference = ?",
            (venue["id"], reference),
        ).fetchone():
            raise ConflictError(
                f"bank reference {reference} is already used at {venue['code']}",
                code="bank_reference_exists",
            )
        cursor = conn.execute(
            "INSERT INTO banking_batches (code, venue_id, bank_reference,"
            " deposit_on, total_cents, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                batch_code,
                venue["id"],
                reference,
                deposit.isoformat(),
                total,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        batch_id = int(cursor.lastrowid or 0)
        for view in views:
            counted = view["counted_cents"] or {}
            conn.execute(
                "INSERT INTO banking_batch_sessions (session_id, batch_id,"
                " banked_cents, retained_float_cents) VALUES (?, ?, ?, ?)",
                (
                    view["id"],
                    batch_id,
                    int(view["bankable_cash_cents"]),
                    int(counted.get("cash", 0)) - int(view["bankable_cash_cents"]),
                ),
            )
        audit.record(
            conn,
            actor,
            "cashoffice.banking_create",
            "banking_batch",
            batch_id,
            {
                "code": batch_code,
                "venue": venue["code"],
                "reference": reference,
                "total_cents": total,
                "sessions": cleaned,
            },
        )
    return get_banking_batch(conn, batch_code)


def get_banking_batch(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One banking batch with its swept sessions."""
    batch = _batch_record(conn, code)
    rows = conn.execute(
        "SELECT s.code AS session_code, s.operator_name, s.business_on,"
        " bs.banked_cents, bs.retained_float_cents"
        " FROM banking_batch_sessions bs"
        " JOIN till_sessions s ON s.id = bs.session_id"
        " WHERE bs.batch_id = ? ORDER BY s.business_on, s.code",
        (batch["id"],),
    ).fetchall()
    batch["sessions"] = [dict(row) for row in rows]
    return batch


def list_banking_batches(
    conn: sqlite3.Connection, *, venue_code: str | None = None
) -> list[dict[str, Any]]:
    """Banking batches in deposit order."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM banking_batches {where} ORDER BY deposit_on, code", params
    ).fetchall()
    return [get_banking_batch(conn, str(row["code"])) for row in rows]


# ------------------------------------------------------------- settlements


def create_settlement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    provider: str,
    period_from_on: str,
    period_to_on: str,
    gross_cents: int,
    fee_bp: int = 0,
    apply_chargebacks: bool = True,
    notes: str = "",
) -> dict[str, Any]:
    """Open an acquirer settlement, sweeping pending chargebacks in."""
    actor = require_actor(actor)
    settlement_code = clean_code(code, "card settlement code")
    clean_provider = clean_text(provider, "provider", max_length=64)
    start = parse_date(period_from_on, "period_from_on")
    end = parse_date(period_to_on, "period_to_on")
    if end < start:
        raise ValidationError(
            "period_to_on must not precede period_from_on", code="bad_period_dates"
        )
    bounded_cents(gross_cents, "gross_cents", maximum=1_000_000_000)
    bounded_int(fee_bp, "fee_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if conn.execute(
            "SELECT id FROM card_settlements WHERE code = ?", (settlement_code,)
        ).fetchone():
            raise ConflictError(
                f"card settlement {settlement_code} already exists",
                code="card_settlement_exists",
            )
        overlap = conn.execute(
            "SELECT code FROM card_settlements WHERE venue_id = ?"
            " AND provider = ? COLLATE NOCASE AND status != 'void'"
            " AND period_from_on <= ? AND period_to_on >= ?",
            (venue["id"], clean_provider, end.isoformat(), start.isoformat()),
        ).fetchone()
        if overlap is not None:
            raise ConflictError(
                f"settlement {overlap['code']} already covers part of"
                f" {start.isoformat()} to {end.isoformat()} for {clean_provider}",
                code="settlement_period_overlap",
            )
        pending: list[dict[str, Any]] = []
        if apply_chargebacks:
            rows = conn.execute(
                "SELECT c.id, c.code, c.amount_cents FROM card_chargebacks c"
                " JOIN card_settlements s ON s.id = c.settlement_id"
                " WHERE s.venue_id = ? AND s.provider = ? COLLATE NOCASE"
                " AND c.status = 'pending' ORDER BY c.received_on, c.id",
                (venue["id"], clean_provider),
            ).fetchall()
            pending = [dict(row) for row in rows]
        chargeback_total = sum(int(item["amount_cents"]) for item in pending)
        figures = settlement_figures(gross_cents, fee_bp, chargeback_total)
        cursor = conn.execute(
            "INSERT INTO card_settlements (code, venue_id, provider,"
            " period_from_on, period_to_on, gross_cents, fee_bp, fee_cents,"
            " chargeback_cents, net_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                settlement_code,
                venue["id"],
                clean_provider,
                start.isoformat(),
                end.isoformat(),
                figures["gross_cents"],
                figures["fee_bp"],
                figures["fee_cents"],
                figures["chargeback_cents"],
                figures["net_cents"],
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        settlement_id = int(cursor.lastrowid or 0)
        for item in pending:
            conn.execute(
                "UPDATE card_chargebacks SET status = 'applied',"
                " applied_settlement_id = ? WHERE id = ?",
                (settlement_id, item["id"]),
            )
        audit.record(
            conn,
            actor,
            "cashoffice.settlement_create",
            "card_settlement",
            settlement_id,
            {
                "code": settlement_code,
                "venue": venue["code"],
                "provider": clean_provider,
                **figures,
                "chargebacks_applied": [item["code"] for item in pending],
            },
        )
    return get_settlement(conn, settlement_code)


def get_settlement(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One settlement with the chargebacks applied to it."""
    settlement = _settlement_record(conn, code)
    rows = conn.execute(
        "SELECT code, amount_cents, reason, received_on, status"
        " FROM card_chargebacks WHERE applied_settlement_id = ?"
        " ORDER BY received_on, code",
        (settlement["id"],),
    ).fetchall()
    settlement["chargebacks"] = [dict(row) for row in rows]
    return settlement


def list_settlements(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
    provider: str | None = None,
) -> list[dict[str, Any]]:
    """Card settlements in period order, optionally filtered."""
    if status is not None:
        choice(status, SETTLEMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if provider is not None:
        clauses.append("provider = ? COLLATE NOCASE")
        params.append(clean_text(provider, "provider", max_length=64))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM card_settlements {where}" " ORDER BY period_from_on, provider, code",
        params,
    ).fetchall()
    return [get_settlement(conn, str(row["code"])) for row in rows]


def settle_settlement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    settled_on: str,
    reference: str,
) -> dict[str, Any]:
    """Mark a pending settlement paid by the acquirer."""
    actor = require_actor(actor)
    settled = parse_date(settled_on, "settled_on")
    clean_reference = clean_text(reference, "reference")
    with mutate(conn):
        settlement = _settlement_record(conn, code)
        if settlement["status"] != "pending":
            raise StateError(
                f"card settlement {settlement['code']} is {settlement['status']}",
                code="bad_settlement_transition",
            )
        if settled < parse_date(str(settlement["period_to_on"]), "period_to_on"):
            raise ValidationError(
                "a settlement cannot settle before its period ends",
                code="bad_settlement_date",
            )
        conn.execute(
            "UPDATE card_settlements SET status = 'settled', settled_on = ?,"
            " settlement_reference = ? WHERE id = ?",
            (settled.isoformat(), clean_reference, settlement["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.settlement_settle",
            "card_settlement",
            int(settlement["id"]),
            {
                "code": settlement["code"],
                "net_cents": int(settlement["net_cents"]),
                "reference": clean_reference,
            },
        )
    return get_settlement(conn, code)


def void_settlement(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Void a pending settlement; its chargebacks return to pending."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        settlement = _settlement_record(conn, code)
        if settlement["status"] != "pending":
            raise StateError(
                f"card settlement {settlement['code']} is {settlement['status']}"
                " and cannot be voided",
                code="bad_settlement_transition",
            )
        released = conn.execute(
            "UPDATE card_chargebacks SET status = 'pending',"
            " applied_settlement_id = NULL"
            " WHERE applied_settlement_id = ? AND status = 'applied'",
            (settlement["id"],),
        ).rowcount
        conn.execute(
            "UPDATE card_settlements SET status = 'void', void_reason = ?" " WHERE id = ?",
            (clean_reason, settlement["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.settlement_void",
            "card_settlement",
            int(settlement["id"]),
            {"code": settlement["code"], "chargebacks_released": released},
        )
    return get_settlement(conn, code)


def add_chargeback(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    settlement_code: str,
    amount_cents: int,
    reason: str,
    received_on: str,
) -> dict[str, Any]:
    """Record a chargeback against an earlier settlement, pending deduction."""
    actor = require_actor(actor)
    chargeback_code = clean_code(code, "chargeback code")
    bounded_cents(amount_cents, "amount_cents", minimum=1)
    clean_reason = clean_text(reason, "reason", max_length=500)
    received = parse_date(received_on, "received_on")
    with mutate(conn):
        settlement = _settlement_record(conn, settlement_code)
        if settlement["status"] == "void":
            raise StateError(
                f"card settlement {settlement['code']} is void",
                code="bad_settlement_transition",
            )
        if received < parse_date(str(settlement["period_from_on"]), "period_from_on"):
            raise ValidationError(
                "a chargeback cannot predate the settlement period",
                code="bad_chargeback_date",
            )
        if conn.execute(
            "SELECT id FROM card_chargebacks WHERE code = ?", (chargeback_code,)
        ).fetchone():
            raise ConflictError(
                f"chargeback {chargeback_code} already exists", code="chargeback_exists"
            )
        already = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS cents FROM card_chargebacks"
            " WHERE settlement_id = ? AND status != 'void'",
            (settlement["id"],),
        ).fetchone()
        if int(already["cents"]) + amount_cents > int(settlement["gross_cents"]):
            raise ConflictError(
                f"chargebacks against {settlement['code']} would exceed"
                f" its gross of {settlement['gross_cents']} cents",
                code="chargeback_exceeds_gross",
            )
        cursor = conn.execute(
            "INSERT INTO card_chargebacks (code, settlement_id, amount_cents,"
            " reason, received_on) VALUES (?, ?, ?, ?, ?)",
            (
                chargeback_code,
                settlement["id"],
                amount_cents,
                clean_reason,
                received.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.chargeback_add",
            "card_chargeback",
            int(cursor.lastrowid or 0),
            {
                "code": chargeback_code,
                "settlement": settlement["code"],
                "amount_cents": amount_cents,
            },
        )
    return get_chargeback(conn, chargeback_code)


def get_chargeback(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One chargeback with its settlements resolved."""
    return _chargeback_record(conn, code)


def list_chargebacks(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    settlement_code: str | None = None,
) -> list[dict[str, Any]]:
    """Chargebacks in received order, optionally filtered."""
    if status is not None:
        choice(status, CHARGEBACK_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("c.status = ?")
        params.append(status)
    if settlement_code is not None:
        clauses.append("c.settlement_id = ?")
        params.append(_settlement_record(conn, settlement_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.code FROM card_chargebacks c {where}" " ORDER BY c.received_on, c.code",
        params,
    ).fetchall()
    return [get_chargeback(conn, str(row["code"])) for row in rows]


def void_chargeback(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Void a pending chargeback (for example one won on representment)."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        chargeback = _chargeback_record(conn, code)
        if chargeback["status"] != "pending":
            raise StateError(
                f"chargeback {chargeback['code']} is {chargeback['status']}"
                " and cannot be voided",
                code="bad_chargeback_transition",
            )
        conn.execute(
            "UPDATE card_chargebacks SET status = 'void', void_reason = ?" " WHERE id = ?",
            (clean_reason, chargeback["id"]),
        )
        audit.record(
            conn,
            actor,
            "cashoffice.chargeback_void",
            "card_chargeback",
            int(chargeback["id"]),
            {"code": chargeback["code"], "reason": clean_reason},
        )
    return get_chargeback(conn, code)


# ---------------------------------------------------------------- reports


def unbanked_report(conn: sqlite3.Connection, *, venue_code: str | None = None) -> dict[str, Any]:
    """Closed-but-unbanked cash by venue, plus money still in live tills."""
    sessions = list_sessions(conn, venue_code=venue_code)
    by_venue: dict[str, dict[str, Any]] = {}
    for session in sessions:
        bucket = by_venue.setdefault(
            str(session["venue_code"]),
            {
                "venue_code": session["venue_code"],
                "unbanked_sessions": 0,
                "unbanked_cash_cents": 0,
                "oldest_business_on": None,
                "live_sessions": 0,
                "live_expected_cash_cents": 0,
            },
        )
        if session["status"] == "closed" and not session["banking_batch_code"]:
            bucket["unbanked_sessions"] += 1
            bucket["unbanked_cash_cents"] += int(session["bankable_cash_cents"] or 0)
            oldest = bucket["oldest_business_on"]
            if oldest is None or str(session["business_on"]) < str(oldest):
                bucket["oldest_business_on"] = session["business_on"]
        elif session["status"] in ("open", "counted"):
            bucket["live_sessions"] += 1
            bucket["live_expected_cash_cents"] += int(session["expected_cents"]["cash"])
    rows = [by_venue[key] for key in sorted(by_venue)]
    return {
        "venue_code": venue_code.upper() if venue_code else None,
        "by_venue": rows,
        "unbanked_sessions": sum(int(row["unbanked_sessions"]) for row in rows),
        "unbanked_cash_cents": sum(int(row["unbanked_cash_cents"]) for row in rows),
        "live_sessions": sum(int(row["live_sessions"]) for row in rows),
        "live_expected_cash_cents": sum(int(row["live_expected_cash_cents"]) for row in rows),
    }


def variance_report(
    conn: sqlite3.Connection,
    *,
    from_on: str,
    to_on: str,
    operator_name: str | None = None,
) -> dict[str, Any]:
    """Variance history by operator over a business-date period."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_report_dates")
    sessions = [
        session
        for session in list_sessions(conn, operator_name=operator_name)
        if session["status"] in ("counted", "closed")
        and start.isoformat() <= str(session["business_on"]) <= end.isoformat()
    ]
    by_operator: dict[str, dict[str, Any]] = {}
    for session in sessions:
        variance = session["variance"] or {}
        bucket = by_operator.setdefault(
            str(session["operator_name"]),
            {
                "operator_name": session["operator_name"],
                "sessions": 0,
                "net_variance_cents": 0,
                "absolute_variance_cents": 0,
                "over_threshold": 0,
                "worst_session": None,
                "worst_variance_cents": 0,
            },
        )
        total = int(variance.get("total_cents", 0))
        bucket["sessions"] += 1
        bucket["net_variance_cents"] += total
        bucket["absolute_variance_cents"] += int(variance.get("largest_tender_cents", 0))
        if variance.get("over_threshold"):
            bucket["over_threshold"] += 1
        if abs(total) > abs(int(bucket["worst_variance_cents"])):
            bucket["worst_session"] = session["code"]
            bucket["worst_variance_cents"] = total
    rows = sorted(
        by_operator.values(),
        key=lambda row: -int(row["absolute_variance_cents"]),
    )
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "operator_name": operator_name,
        "by_operator": rows,
        "sessions": len(sessions),
        "net_variance_cents": sum(int(row["net_variance_cents"]) for row in rows),
        "over_threshold": sum(int(row["over_threshold"]) for row in rows),
    }


def unsettled_report(conn: sqlite3.Connection, *, venue_code: str | None = None) -> dict[str, Any]:
    """Card money not yet settled: pending settlements and chargebacks."""
    settlements = list_settlements(conn, venue_code=venue_code, status="pending")
    chargebacks = [
        item
        for item in list_chargebacks(conn, status="pending")
        if venue_code is None or item["venue_code"] == venue_code.upper()
    ]
    by_provider: dict[str, dict[str, Any]] = {}
    for settlement in settlements:
        key = f"{settlement['venue_code']}/{settlement['provider']}"
        bucket = by_provider.setdefault(
            key,
            {
                "venue_code": settlement["venue_code"],
                "provider": settlement["provider"],
                "settlements": 0,
                "gross_cents": 0,
                "fee_cents": 0,
                "chargeback_cents": 0,
                "net_cents": 0,
            },
        )
        bucket["settlements"] += 1
        for field in ("gross_cents", "fee_cents", "chargeback_cents", "net_cents"):
            bucket[field] += int(settlement[field])
    return {
        "venue_code": venue_code.upper() if venue_code else None,
        "by_provider": [by_provider[key] for key in sorted(by_provider)],
        "pending_settlements": len(settlements),
        "gross_cents": sum(int(item["gross_cents"]) for item in settlements),
        "fee_cents": sum(int(item["fee_cents"]) for item in settlements),
        "net_cents": sum(int(item["net_cents"]) for item in settlements),
        "pending_chargebacks": len(chargebacks),
        "pending_chargeback_cents": sum(int(item["amount_cents"]) for item in chargebacks),
        "chargebacks": chargebacks,
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Cash-office position: stale tills, unbanked cash, unsettled cards."""
    on: date = parse_date(as_of, "as_of")
    live = [session for session in list_sessions(conn) if session["status"] in ("open", "counted")]
    stale = []
    for session in live:
        performance_date = (
            str(session["performance_starts_at"])[:10]
            if session["performance_starts_at"]
            else str(session["business_on"])
        )
        if performance_date < on.isoformat():
            stale.append(
                {
                    **session,
                    "performance_date": performance_date,
                    "days_stale": (on - parse_date(performance_date, "date")).days,
                }
            )
    unbanked = unbanked_report(conn)
    unsettled = unsettled_report(conn)
    attention = (
        len(stale) + int(unbanked["unbanked_sessions"]) + int(unsettled["pending_chargebacks"])
    )
    return {
        "as_of": on.isoformat(),
        "live_sessions": len(live),
        "stale_sessions": stale,
        "stale_count": len(stale),
        "unbanked": unbanked,
        "unsettled": unsettled,
        "attention_count": attention,
    }
