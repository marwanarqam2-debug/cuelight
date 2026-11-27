"""Insurance policies, premium finance and claims.

The risk-transfer side of running a house. A **policy** (public and
employers liability, property, business interruption, cancellation /
non-appearance, equipment, motor, cyber, trustee, other) covers one
venue or the whole organisation (no venue), with its insurer, broker,
policy number, period, sum insured and excess. It is quoted, then
bound ``quoted -> active`` once a policy number exists and the first
premium instalment is paid; no two bound policies of a kind may cover
the same venue (an organisation-wide policy overlaps every venue) at
once. The **premium** is an integer-cent instalment schedule -- split
monthly, remainder cents on the earliest instalments -- paid into one
ledger, never beyond what is owed, allocated first-in-first-out
across the schedule. **Endorsements** change the sum insured, the
excess or the annual premium rate mid-term; the premium adjustment is
pro-rata for the days remaining, extra premium becoming a new
instalment and a reduction shrinking the latest instalments first.
Cancellation earns premium pro-rata (insurer) or short-rate -- pro-rata
plus a tenth of the unearned premium -- when the insured cancels,
with a fourteen-day cooling-off full refund while no claim has been
made; non-payment lapses the policy after a fourteen-day grace.
Renewal is a successor policy starting after the current term, bound
in its turn, when the old policy is marked renewed.

A **claim** is occurrence-based: the incident must fall inside the
policy period (and before any cancellation or lapse took effect),
notification is due within the policy's notification window or a late
reason is recorded, and the claim walks ``notified -> investigating
-> reserved -> settled`` with ``denied``, ``withdrawn`` and
``reopened`` besides. The **reserve** is the gross outstanding loss
estimate; every movement is ledgered. The excess is absorbed once,
out of the first settlement payment, so insurer settlement payments
are capped at the reserve less any excess still to absorb and at the
sum insured overall. Claim **costs** and **recoveries** (subrogation
receipts, never more than has been paid out) sit in the same ledger.
Incurred is paid plus reserve less recoveries. Reports: the **cover
gate** for a venue, date and kind, the **expiry horizon**, the
**premium ledger** per year, and the **claims summary** with the loss
ratio against premium.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from cuelight import audit, records, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import bounded_cents, bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

POLICY_KINDS = (
    "public_liability",
    "employers_liability",
    "property",
    "business_interruption",
    "cancellation",
    "equipment",
    "motor",
    "cyber",
    "trustee",
    "other",
)
POLICY_STATUSES = (
    "quoted",
    "active",
    "cancelled",
    "lapsed",
    "expired",
    "renewed",
    "declined",
)
CANCELLATION_KINDS = ("insured", "insurer")
CLAIM_STATUSES = (
    "notified",
    "investigating",
    "reserved",
    "settled",
    "denied",
    "withdrawn",
    "reopened",
)
CLAIM_PAYMENT_KINDS = ("settlement", "costs", "recovery")
OPEN_CLAIM_STATUSES = ("notified", "investigating", "reserved", "reopened")
MAX_PERIOD_DAYS = 1827
MAX_MONEY_CENTS = 10_000_000_000
COOLING_OFF_DAYS = 14
LAPSE_GRACE_DAYS = 14
REOPEN_WINDOW_DAYS = 366


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_LIST_FROM = frozenset({"insurance_claims", "insurance_endorsements", "insurance_policies"})
_LIST_ORDERS = frozenset({"effective_on, id", "incident_on, code", "starts_on, code"})
_LIST_ID_COLUMNS = frozenset({"id"})


_records = records.RecordSet(
    list_from=_LIST_FROM,
    list_orders=_LIST_ORDERS,
    list_id_columns=_LIST_ID_COLUMNS,
)
_list = _records.list_views


def _add_months(day: date, months: int) -> date:
    """Add calendar months, clamping the day to the target month."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last_day = (next_month - timedelta(days=1)).day
    return date(year, month, min(day.day, last_day))


def _period_days(starts: date, ends: date) -> int:
    """Inclusive length of a policy period in days."""
    return (ends - starts).days + 1


def _pro_rata(amount_cents: int, days: int, total_days: int) -> int:
    """A day-count share of an amount, rounding half up (sign-aware)."""
    if amount_cents >= 0:
        return (amount_cents * days * 2 + total_days) // (2 * total_days)
    return -_pro_rata(-amount_cents, days, total_days)


def _split_instalments(premium_cents: int, count: int) -> list[int]:
    """Split a premium; remainder cents land on the earliest instalments."""
    base, remainder = divmod(premium_cents, count)
    return [base + (1 if index < remainder else 0) for index in range(count)]


# ------------------------------------------------------------------- policies


def _premium_sums(conn: sqlite3.Connection, policy_id: int) -> tuple[int, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'premium' THEN amount_cents END), 0)"
        " AS paid,"
        " COALESCE(SUM(CASE WHEN kind = 'refund' THEN amount_cents END), 0)"
        " AS refunded"
        " FROM insurance_premium_payments WHERE policy_id = ?",
        (policy_id,),
    ).fetchone()
    return int(row["paid"]), int(row["refunded"])


def _owed_cents(policy: dict[str, Any]) -> int:
    """Premium actually owed given the policy's state.

    A declined quote owes nothing (any deposit is refundable); a
    cancelled or lapsed policy owes its earned premium; every other
    state owes the full current premium.
    """
    if policy["status"] == "declined":
        return 0
    if policy["status"] in ("cancelled", "lapsed"):
        return int(policy["earned_premium_cents"] or 0)
    return int(policy["premium_cents"])


def _claim_totals(conn: sqlite3.Connection, policy_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COUNT(*) AS claims,"
        " COALESCE(SUM(c.status IN ('notified', 'investigating',"
        " 'reserved', 'reopened')), 0) AS open_claims,"
        " COALESCE(SUM(c.reserve_cents), 0) AS reserve_cents"
        " FROM insurance_claims c WHERE c.policy_id = ?",
        (policy_id,),
    ).fetchone()
    paid = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN p.kind IN ('settlement', 'costs')"
        " THEN p.amount_cents END), 0) AS paid_cents,"
        " COALESCE(SUM(CASE WHEN p.kind = 'recovery' THEN p.amount_cents END), 0)"
        " AS recovery_cents"
        " FROM insurance_claim_payments p"
        " JOIN insurance_claims c ON c.id = p.claim_id"
        " WHERE c.policy_id = ?",
        (policy_id,),
    ).fetchone()
    reserve = int(row["reserve_cents"])
    paid_cents = int(paid["paid_cents"])
    recovery = int(paid["recovery_cents"])
    return {
        "claims": int(row["claims"]),
        "open_claims": int(row["open_claims"]),
        "reserve_cents": reserve,
        "claims_paid_cents": paid_cents,
        "claims_recovery_cents": recovery,
        "claims_incurred_cents": paid_cents + reserve - recovery,
    }


def _policy_view(conn: sqlite3.Connection, policy_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT p.*, v.code AS venue_code, v.name AS venue_name,
               old.code AS renewed_from_code
          FROM insurance_policies p
          LEFT JOIN venues v ON v.id = p.venue_id
          LEFT JOIN insurance_policies old ON old.id = p.renewed_from_id
         WHERE p.id = ?
        """,
        (policy_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"policy #{policy_id} does not exist", code="policy_not_found")
    paid, refunded = _premium_sums(conn, policy_id)
    view["premium_paid_cents"] = paid
    view["premium_refunded_cents"] = refunded
    view["premium_net_paid_cents"] = paid - refunded
    view["premium_owed_cents"] = _owed_cents(view)
    view["premium_outstanding_cents"] = max(view["premium_owed_cents"] - (paid - refunded), 0)
    view["premium_refundable_cents"] = max((paid - refunded) - view["premium_owed_cents"], 0)
    view.update(_claim_totals(conn, policy_id))
    return view


def get_policy(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one policy by code."""
    row = conn.execute(
        "SELECT id FROM insurance_policies WHERE code = ?",
        (clean_code(code, "policy code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"policy {code} does not exist", code="policy_not_found")
    return _policy_view(conn, int(row["id"]))


def _check_period(starts: date, ends: date) -> None:
    if ends < starts:
        raise ValidationError("policy end cannot precede its start", code="bad_range")
    if _period_days(starts, ends) > MAX_PERIOD_DAYS:
        raise ValidationError("a policy period may not exceed five years", code="bad_range")


def _schedule(
    conn: sqlite3.Connection,
    policy_id: int,
    *,
    starts: date,
    ends: date,
    premium_cents: int,
    instalment_count: int,
) -> None:
    """Write the initial monthly instalment schedule for a policy."""
    amounts = _split_instalments(premium_cents, instalment_count)
    for index, amount in enumerate(amounts):
        due = _add_months(starts, index)
        if due > ends:
            raise ValidationError(
                "the instalment schedule runs past the policy end;" " use fewer instalments",
                code="bad_schedule",
            )
        conn.execute(
            "INSERT INTO insurance_instalments (policy_id, sequence, kind,"
            " due_on, amount_cents) VALUES (?, ?, 'initial', ?, ?)",
            (policy_id, index + 1, due.isoformat(), amount),
        )


def _create_policy(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str | None,
    kind: str,
    insurer: str,
    starts_on: str,
    ends_on: str,
    sum_insured_cents: int,
    premium_cents: int,
    broker: str,
    policy_number: str,
    excess_cents: int,
    instalment_count: int,
    notification_days: int,
    notes: str,
    renewed_from_id: int | None,
    action: str,
) -> dict[str, Any]:
    policy_code = clean_code(code, "policy code")
    kind = _choice(kind, POLICY_KINDS, "kind")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code) if venue_code is not None else None
        starts = parse_date(starts_on, "starts_on")
        ends = parse_date(ends_on, "ends_on")
        _check_period(starts, ends)
        sum_insured = bounded_cents(
            sum_insured_cents, "sum_insured_cents", minimum=1, maximum=MAX_MONEY_CENTS
        )
        excess = bounded_cents(excess_cents, "excess_cents", maximum=MAX_MONEY_CENTS)
        if excess > sum_insured:
            raise ValidationError("the excess cannot exceed the sum insured", code="bad_excess")
        premium = bounded_cents(premium_cents, "premium_cents", minimum=1, maximum=MAX_MONEY_CENTS)
        count = bounded_int(instalment_count, "instalment_count", minimum=1, maximum=24)
        window = bounded_int(notification_days, "notification_days", minimum=1, maximum=365)
        insurer_name = clean_text(insurer, "insurer", max_length=120)
        number = clean_text(policy_number, "policy_number", max_length=60, allow_empty=True)
        if conn.execute(
            "SELECT id FROM insurance_policies WHERE code = ?", (policy_code,)
        ).fetchone():
            raise ConflictError(f"policy {policy_code} already exists", code="policy_exists")
        if (
            number
            and conn.execute(
                "SELECT id FROM insurance_policies WHERE insurer = ? AND policy_number = ?",
                (insurer_name, number),
            ).fetchone()
        ):
            raise ConflictError(
                f"policy number {number} is already held under {insurer_name}",
                code="policy_number_taken",
            )
        cursor = conn.execute(
            "INSERT INTO insurance_policies (code, venue_id, renewed_from_id,"
            " kind, insurer, broker, policy_number, status, starts_on,"
            " ends_on, sum_insured_cents, excess_cents, premium_cents,"
            " original_premium_cents, instalment_count, notification_days,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, 'quoted', ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?)",
            (
                policy_code,
                int(venue["id"]) if venue is not None else None,
                renewed_from_id,
                kind,
                insurer_name,
                clean_text(broker, "broker", max_length=120, allow_empty=True),
                number,
                starts.isoformat(),
                ends.isoformat(),
                sum_insured,
                excess,
                premium,
                premium,
                count,
                window,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        policy_id = int(cursor.lastrowid or 0)
        _schedule(
            conn,
            policy_id,
            starts=starts,
            ends=ends,
            premium_cents=premium,
            instalment_count=count,
        )
        audit.record(
            conn,
            actor,
            action,
            "insurance_policy",
            policy_id,
            {
                "code": policy_code,
                "kind": kind,
                "venue": venue["code"] if venue is not None else None,
                "premium_cents": premium,
            },
        )
    return _policy_view(conn, policy_id)


def create_policy(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str,
    insurer: str,
    starts_on: str,
    ends_on: str,
    sum_insured_cents: int,
    premium_cents: int,
    venue_code: str | None = None,
    broker: str = "",
    policy_number: str = "",
    excess_cents: int = 0,
    instalment_count: int = 1,
    notification_days: int = 30,
    notes: str = "",
) -> dict[str, Any]:
    """Quote a policy for one venue, or organisation-wide if no venue."""
    return _create_policy(
        conn,
        actor,
        code=code,
        venue_code=venue_code,
        kind=kind,
        insurer=insurer,
        starts_on=starts_on,
        ends_on=ends_on,
        sum_insured_cents=sum_insured_cents,
        premium_cents=premium_cents,
        broker=broker,
        policy_number=policy_number,
        excess_cents=excess_cents,
        instalment_count=instalment_count,
        notification_days=notification_days,
        notes=notes,
        renewed_from_id=None,
        action="insurance.policy_create",
    )


def list_policies(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    organisation_wide: bool = False,
) -> list[dict[str, Any]]:
    """List policies, optionally by venue, kind, status or scope."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None and organisation_wide:
        raise ValidationError("name a venue or organisation-wide cover, not both", code="bad_scope")
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if organisation_wide:
        clauses.append("venue_id IS NULL")
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, POLICY_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, POLICY_STATUSES, "status"))
    return _list(
        conn,
        "insurance_policies",
        clauses,
        params,
        "starts_on, code",
        lambda i: _policy_view(conn, i),
    )


def _cover_interval(policy: dict[str, Any]) -> tuple[date, date] | None:
    """The span a bound policy actually covered, or None if never bound.

    Cancellation and lapse take effect at the start of their date, so
    the last covered day is the day before.
    """
    if policy["bound_on"] is None:
        return None
    starts = parse_date(str(policy["starts_on"]), "starts_on")
    ends = parse_date(str(policy["ends_on"]), "ends_on")
    if policy["status"] in ("cancelled", "lapsed") and policy["status_on"]:
        ends = min(ends, parse_date(str(policy["status_on"]), "status_on") - timedelta(days=1))
    if ends < starts:
        return None
    return starts, ends


def _in_force(policy: dict[str, Any], day: date) -> bool:
    interval = _cover_interval(policy)
    return interval is not None and interval[0] <= day <= interval[1]


def _check_no_overlap(conn: sqlite3.Connection, policy: dict[str, Any]) -> None:
    """One bound policy of a kind per venue at a time.

    An organisation-wide policy overlaps every venue-specific policy of
    the kind, and two organisation-wide policies overlap each other.
    """
    starts = parse_date(str(policy["starts_on"]), "starts_on")
    ends = parse_date(str(policy["ends_on"]), "ends_on")
    rows = conn.execute(
        "SELECT id FROM insurance_policies WHERE kind = ? AND id <> ?" " AND bound_on IS NOT NULL",
        (policy["kind"], policy["id"]),
    ).fetchall()
    for row in rows:
        other = _policy_view(conn, int(row["id"]))
        if (
            policy["venue_id"] is not None
            and other["venue_id"] is not None
            and int(policy["venue_id"]) != int(other["venue_id"])
        ):
            continue
        interval = _cover_interval(other)
        if interval is not None and interval[0] <= ends and starts <= interval[1]:
            scope = other["venue_code"] or "the whole organisation"
            raise ConflictError(
                f"{other['code']} already covers {scope} for {policy['kind']}"
                f" from {interval[0].isoformat()} to {interval[1].isoformat()}",
                code="policy_overlap",
            )


def bind_policy(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    policy_number: str | None = None,
) -> dict[str, Any]:
    """Bind a quoted policy: number issued, first instalment paid."""
    with mutate(conn):
        policy = get_policy(conn, code)
        if policy["status"] != "quoted":
            raise StateError(
                f"{policy['code']} is {policy['status']}; only a quote can be bound",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day.isoformat() > policy["ends_on"]:
            raise ValidationError("a policy cannot be bound after it ends", code="bad_range")
        number = clean_text(
            policy_number if policy_number is not None else str(policy["policy_number"]),
            "policy_number",
            max_length=60,
        )
        first = conn.execute(
            "SELECT amount_cents FROM insurance_instalments WHERE policy_id = ?"
            " AND status = 'scheduled' ORDER BY due_on, sequence LIMIT 1",
            (policy["id"],),
        ).fetchone()
        first_due = int(first["amount_cents"]) if first else 0
        if int(policy["premium_net_paid_cents"]) < first_due:
            raise StateError(
                f"{policy['code']} still owes {first_due - int(policy['premium_net_paid_cents'])}"
                " cents of its first instalment",
                code="premium_unpaid",
            )
        clash = conn.execute(
            "SELECT code FROM insurance_policies WHERE insurer = ?"
            " AND policy_number = ? AND id <> ?",
            (policy["insurer"], number, policy["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"policy number {number} is already held by {clash['code']}"
                f" under {policy['insurer']}",
                code="policy_number_taken",
            )
        _check_no_overlap(conn, policy)
        conn.execute(
            "UPDATE insurance_policies SET status = 'active', policy_number = ?,"
            " bound_on = ?, status_on = ?, status_note = '' WHERE id = ?",
            (number, day.isoformat(), day.isoformat(), policy["id"]),
        )
        if policy["renewed_from_id"] is not None:
            conn.execute(
                "UPDATE insurance_policies SET status = 'renewed'"
                " WHERE id = ? AND status IN ('active', 'expired')",
                (policy["renewed_from_id"],),
            )
        audit.record(
            conn,
            actor,
            "insurance.policy_bind",
            "insurance_policy",
            int(policy["id"]),
            {"policy_number": number, "bound_on": day.isoformat()},
        )
    return _policy_view(conn, int(policy["id"]))


def decline_policy(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Decline a quote; any deposit paid becomes refundable."""
    with mutate(conn):
        policy = get_policy(conn, code)
        if policy["status"] != "quoted":
            raise StateError(
                f"{policy['code']} is {policy['status']}; only a quote can be declined",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE insurance_policies SET status = 'declined', status_on = ?,"
            " status_note = ? WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=1000), policy["id"]),
        )
        audit.record(
            conn,
            actor,
            "insurance.policy_decline",
            "insurance_policy",
            int(policy["id"]),
            {"status": "declined"},
        )
    return _policy_view(conn, int(policy["id"]))


# -------------------------------------------------------------------- premium


def _instalment_rows(conn: sqlite3.Connection, policy_id: int) -> list[dict[str, Any]]:
    """Schedule rows with the net premium allocated first-in-first-out."""
    policy = _policy_view(conn, policy_id)
    pool = max(int(policy["premium_net_paid_cents"]), 0)
    rows = rows_list(
        conn.execute(
            "SELECT * FROM insurance_instalments WHERE policy_id = ?" " ORDER BY due_on, sequence",
            (policy_id,),
        ).fetchall()
    )
    for row in rows:
        row["policy_code"] = policy["code"]
        if row["status"] == "void":
            row["paid_cents"] = 0
        else:
            allocated = min(pool, int(row["amount_cents"]))
            row["paid_cents"] = allocated
            pool -= allocated
        row["outstanding_cents"] = (
            0 if row["status"] == "void" else int(row["amount_cents"]) - int(row["paid_cents"])
        )
    return rows


def list_instalments(
    conn: sqlite3.Connection,
    code: str,
    *,
    on: str | None = None,
    overdue_only: bool = False,
) -> list[dict[str, Any]]:
    """The premium schedule with allocation and overdue flags."""
    policy = get_policy(conn, code)
    day = parse_date(on, "on") if on is not None else None
    rows = _instalment_rows(conn, int(policy["id"]))
    for row in rows:
        row["overdue"] = bool(
            day is not None
            and row["status"] == "scheduled"
            and int(row["outstanding_cents"]) > 0
            and str(row["due_on"]) < day.isoformat()
        )
    if overdue_only:
        rows = [row for row in rows if row["overdue"]]
    return rows


def _premium_entry(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    paid_on: str,
    reference: str,
) -> dict[str, Any]:
    with mutate(conn):
        policy = get_policy(conn, code)
        amount = bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
        paid = parse_date(paid_on, "paid_on")
        if kind == "premium":
            if policy["status"] == "declined":
                raise StateError(
                    f"{policy['code']} was declined; no premium is payable",
                    code="bad_transition",
                )
            cap = int(policy["premium_outstanding_cents"])
            if amount > cap:
                raise ValidationError(
                    f"payment exceeds the {cap} cents of premium owed",
                    code="overpayment",
                )
        else:
            cap = int(policy["premium_refundable_cents"])
            if amount > cap:
                raise ValidationError(
                    f"refund exceeds the {cap} cents refundable",
                    code="over_refund",
                )
        cursor = conn.execute(
            "INSERT INTO insurance_premium_payments (policy_id, kind,"
            " amount_cents, paid_on, reference) VALUES (?, ?, ?, ?, ?)",
            (
                policy["id"],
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
            f"insurance.premium_{kind}",
            "insurance_policy",
            int(policy["id"]),
            {"amount_cents": amount},
        )
    row = conn.execute(
        "SELECT * FROM insurance_premium_payments WHERE id = ?", (payment_id,)
    ).fetchone()
    entry = row_dict(row) or {}
    refreshed = _policy_view(conn, int(policy["id"]))
    entry["policy_code"] = policy["code"]
    entry["premium_outstanding_cents"] = refreshed["premium_outstanding_cents"]
    entry["premium_refundable_cents"] = refreshed["premium_refundable_cents"]
    return entry


def pay_premium(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Pay premium, never beyond what is owed on the policy."""
    return _premium_entry(
        conn,
        actor,
        code,
        kind="premium",
        amount_cents=amount_cents,
        paid_on=paid_on,
        reference=reference,
    )


def refund_premium(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Refund premium, never beyond the refundable balance."""
    return _premium_entry(
        conn,
        actor,
        code,
        kind="refund",
        amount_cents=amount_cents,
        paid_on=paid_on,
        reference=reference,
    )


def list_premium_payments(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """Premium payments and refunds for one policy, oldest first."""
    policy = get_policy(conn, code)
    rows = rows_list(
        conn.execute(
            "SELECT * FROM insurance_premium_payments WHERE policy_id = ?" " ORDER BY paid_on, id",
            (policy["id"],),
        ).fetchall()
    )
    for row in rows:
        row["policy_code"] = policy["code"]
    return rows


# --------------------------------------------------------------- endorsements


def _endorsement_view(conn: sqlite3.Connection, endorsement_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, p.code AS policy_code FROM insurance_endorsements e"
        " JOIN insurance_policies p ON p.id = e.policy_id WHERE e.id = ?",
        (endorsement_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"endorsement #{endorsement_id} does not exist", code="endorsement_not_found"
        )
    return view


def endorse_policy(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    effective_on: str,
    description: str,
    annual_premium_delta_cents: int = 0,
    new_sum_insured_cents: int | None = None,
    new_excess_cents: int | None = None,
) -> dict[str, Any]:
    """Endorse a live policy mid-term, premium adjusted pro-rata.

    ``annual_premium_delta_cents`` is the change in the annual rate
    (signed); the amount actually charged or credited is that rate
    pro-rata for the days from the effective date to the policy end,
    inclusive. Extra premium becomes an instalment due on the
    effective date; a credit shrinks the latest scheduled instalments
    first, never below what has already been allocated to them, and
    any remainder is refundable. The sum insured may not be cut below
    what open claims have already paid out and reserved.
    """
    with mutate(conn):
        policy = get_policy(conn, code)
        if policy["status"] != "active":
            raise StateError(
                f"{policy['code']} is {policy['status']}; only a live policy" " can be endorsed",
                code="bad_transition",
            )
        effective = parse_date(effective_on, "effective_on")
        starts = parse_date(str(policy["starts_on"]), "starts_on")
        ends = parse_date(str(policy["ends_on"]), "ends_on")
        if not starts <= effective <= ends:
            raise ValidationError(
                "an endorsement must take effect inside the policy period",
                code="bad_range",
            )
        delta = bounded_int(
            annual_premium_delta_cents,
            "annual_premium_delta_cents",
            minimum=-MAX_MONEY_CENTS,
            maximum=MAX_MONEY_CENTS,
        )
        old_sum = int(policy["sum_insured_cents"])
        old_excess = int(policy["excess_cents"])
        new_sum = (
            bounded_cents(
                new_sum_insured_cents, "new_sum_insured_cents", minimum=1, maximum=MAX_MONEY_CENTS
            )
            if new_sum_insured_cents is not None
            else old_sum
        )
        new_excess = (
            bounded_cents(new_excess_cents, "new_excess_cents", maximum=MAX_MONEY_CENTS)
            if new_excess_cents is not None
            else old_excess
        )
        if new_excess > new_sum:
            raise ValidationError("the excess cannot exceed the sum insured", code="bad_excess")
        if delta == 0 and new_sum == old_sum and new_excess == old_excess:
            raise ValidationError("the endorsement changes nothing", code="no_change")
        committed = int(policy["claims_paid_cents"]) + int(policy["reserve_cents"])
        if new_sum < committed:
            raise ValidationError(
                f"the sum insured cannot fall below the {committed} cents"
                " already paid and reserved on claims",
                code="sum_below_claims",
            )
        remaining_days = (ends - effective).days + 1
        adjustment = _pro_rata(delta, remaining_days, _period_days(starts, ends))
        new_premium = int(policy["premium_cents"]) + adjustment
        if new_premium < 0:
            raise ValidationError(
                "the endorsement would take the premium below zero", code="bad_premium"
            )
        cursor = conn.execute(
            "INSERT INTO insurance_endorsements (policy_id, effective_on,"
            " description, annual_premium_delta_cents, adjustment_cents,"
            " old_sum_insured_cents, new_sum_insured_cents,"
            " old_excess_cents, new_excess_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                policy["id"],
                effective.isoformat(),
                clean_text(description, "description", max_length=500),
                delta,
                adjustment,
                old_sum,
                new_sum,
                old_excess,
                new_excess,
            ),
        )
        endorsement_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE insurance_policies SET sum_insured_cents = ?,"
            " excess_cents = ?, premium_cents = ? WHERE id = ?",
            (new_sum, new_excess, new_premium, policy["id"]),
        )
        if adjustment > 0:
            sequence = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 AS next"
                " FROM insurance_instalments WHERE policy_id = ?",
                (policy["id"],),
            ).fetchone()
            conn.execute(
                "INSERT INTO insurance_instalments (policy_id, endorsement_id,"
                " sequence, kind, due_on, amount_cents)"
                " VALUES (?, ?, ?, 'endorsement', ?, ?)",
                (
                    policy["id"],
                    endorsement_id,
                    int(sequence["next"]),
                    effective.isoformat(),
                    adjustment,
                ),
            )
        elif adjustment < 0:
            credit = -adjustment
            for row in reversed(_instalment_rows(conn, int(policy["id"]))):
                if credit == 0:
                    break
                if row["status"] != "scheduled":
                    continue
                reducible = int(row["amount_cents"]) - int(row["paid_cents"])
                cut = min(credit, reducible)
                if cut:
                    conn.execute(
                        "UPDATE insurance_instalments SET amount_cents = ?" " WHERE id = ?",
                        (int(row["amount_cents"]) - cut, row["id"]),
                    )
                    credit -= cut
        audit.record(
            conn,
            actor,
            "insurance.policy_endorse",
            "insurance_policy",
            int(policy["id"]),
            {"adjustment_cents": adjustment, "effective_on": effective.isoformat()},
        )
    view = _endorsement_view(conn, endorsement_id)
    refreshed = _policy_view(conn, int(policy["id"]))
    view["premium_cents"] = refreshed["premium_cents"]
    view["premium_outstanding_cents"] = refreshed["premium_outstanding_cents"]
    view["premium_refundable_cents"] = refreshed["premium_refundable_cents"]
    return view


def list_endorsements(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """Endorsements on one policy, in effective order."""
    policy = get_policy(conn, code)
    return _list(
        conn,
        "insurance_endorsements",
        ["policy_id = ?"],
        [policy["id"]],
        "effective_on, id",
        lambda i: _endorsement_view(conn, i),
    )


# ------------------------------------------------- cancel, lapse, expire, renew


def _earned_premium(policy: dict[str, Any], effective: date, *, short_rate: bool) -> int:
    """Premium earned up to (not including) an effective date."""
    starts = parse_date(str(policy["starts_on"]), "starts_on")
    ends = parse_date(str(policy["ends_on"]), "ends_on")
    total_days = _period_days(starts, ends)
    cover_days = max((effective - starts).days, 0)
    premium = int(policy["premium_cents"])
    unearned = _pro_rata(premium, total_days - cover_days, total_days)
    earned = premium - unearned
    if short_rate:
        earned = min(premium, earned + _pro_rata(unearned, 1, 10))
    return earned


def _void_future_instalments(conn: sqlite3.Connection, policy_id: int, effective: date) -> None:
    conn.execute(
        "UPDATE insurance_instalments SET status = 'void'"
        " WHERE policy_id = ? AND status = 'scheduled' AND due_on >= ?",
        (policy_id, effective.isoformat()),
    )


def cancel_policy(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    kind: str,
    note: str,
) -> dict[str, Any]:
    """Cancel a live policy; cover ends at the start of ``on``.

    The insurer cancelling earns premium straight pro-rata; the
    insured cancelling is short-rate (pro-rata plus a tenth of the
    unearned premium), except inside the fourteen-day cooling-off
    window with no claim made, when nothing is earned. Unearned
    premium already paid becomes refundable; earned premium still
    unpaid stays payable.
    """
    with mutate(conn):
        policy = get_policy(conn, code)
        kind = _choice(kind, CANCELLATION_KINDS, "kind")
        if policy["status"] != "active":
            raise StateError(
                f"{policy['code']} is {policy['status']}; only a live policy" " can be cancelled",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        starts = parse_date(str(policy["starts_on"]), "starts_on")
        ends = parse_date(str(policy["ends_on"]), "ends_on")
        if not starts <= day <= ends:
            raise ValidationError(
                "cancellation must take effect inside the policy period",
                code="bad_range",
            )
        cooling_off = (
            kind == "insured"
            and (day - starts).days < COOLING_OFF_DAYS
            and int(policy["claims"]) == 0
        )
        earned = 0 if cooling_off else _earned_premium(policy, day, short_rate=kind == "insured")
        conn.execute(
            "UPDATE insurance_policies SET status = 'cancelled', status_on = ?,"
            " status_note = ?, cancellation_kind = ?,"
            " earned_premium_cents = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(note, "note", max_length=1000),
                kind,
                earned,
                policy["id"],
            ),
        )
        _void_future_instalments(conn, int(policy["id"]), day)
        audit.record(
            conn,
            actor,
            "insurance.policy_cancel",
            "insurance_policy",
            int(policy["id"]),
            {"kind": kind, "earned_premium_cents": earned},
        )
    return _policy_view(conn, int(policy["id"]))


def lapse_policy(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Lapse a live policy for non-payment after the grace period.

    Some scheduled instalment must still be outstanding fourteen days
    or more after its due date; earned premium is straight pro-rata
    to the lapse date.
    """
    with mutate(conn):
        policy = get_policy(conn, code)
        if policy["status"] != "active":
            raise StateError(
                f"{policy['code']} is {policy['status']}; only a live policy can lapse",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        starts = parse_date(str(policy["starts_on"]), "starts_on")
        ends = parse_date(str(policy["ends_on"]), "ends_on")
        if not starts < day <= ends:
            raise ValidationError(
                "lapse must take effect inside the policy period", code="bad_range"
            )
        grace_cutoff = (day - timedelta(days=LAPSE_GRACE_DAYS)).isoformat()
        overdue = [
            row
            for row in _instalment_rows(conn, int(policy["id"]))
            if row["status"] == "scheduled"
            and int(row["outstanding_cents"]) > 0
            and str(row["due_on"]) <= grace_cutoff
        ]
        if not overdue:
            raise StateError(
                f"{policy['code']} has no instalment {LAPSE_GRACE_DAYS} days"
                " or more overdue; it cannot lapse yet",
                code="not_overdue",
            )
        earned = _earned_premium(policy, day, short_rate=False)
        conn.execute(
            "UPDATE insurance_policies SET status = 'lapsed', status_on = ?,"
            " status_note = ?, earned_premium_cents = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(note, "note", max_length=1000),
                earned,
                policy["id"],
            ),
        )
        _void_future_instalments(conn, int(policy["id"]), day)
        audit.record(
            conn,
            actor,
            "insurance.policy_lapse",
            "insurance_policy",
            int(policy["id"]),
            {"earned_premium_cents": earned, "overdue_instalments": len(overdue)},
        )
    return _policy_view(conn, int(policy["id"]))


def expire_policy(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Mark a live policy expired once its period has run out."""
    with mutate(conn):
        policy = get_policy(conn, code)
        if policy["status"] != "active":
            raise StateError(
                f"{policy['code']} is {policy['status']}; only a live policy can expire",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day.isoformat() <= policy["ends_on"]:
            raise ValidationError(
                f"{policy['code']} runs to {policy['ends_on']}; it has not expired",
                code="bad_range",
            )
        conn.execute(
            "UPDATE insurance_policies SET status = 'expired', status_on = ?" " WHERE id = ?",
            (day.isoformat(), policy["id"]),
        )
        audit.record(
            conn,
            actor,
            "insurance.policy_expire",
            "insurance_policy",
            int(policy["id"]),
            {"status": "expired"},
        )
    return _policy_view(conn, int(policy["id"]))


def renew_policy(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    new_code: str,
    starts_on: str,
    ends_on: str,
    premium_cents: int,
    sum_insured_cents: int | None = None,
    excess_cents: int | None = None,
    insurer: str | None = None,
    broker: str | None = None,
    policy_number: str = "",
    instalment_count: int = 1,
    notification_days: int | None = None,
) -> dict[str, Any]:
    """Quote the successor policy; binding it marks the old one renewed.

    The new period must start after the current term ends (a gap is
    allowed and shows in the cover gate). Venue, kind and -- unless
    overridden -- sum insured, excess, insurer, broker and the
    notification window carry over.
    """
    policy = get_policy(conn, code)
    if policy["status"] not in ("active", "expired", "lapsed"):
        raise StateError(
            f"{policy['code']} is {policy['status']}; it cannot be renewed",
            code="bad_transition",
        )
    starts = parse_date(starts_on, "starts_on")
    if starts.isoformat() <= policy["ends_on"]:
        raise ValidationError(
            f"the renewal must start after {policy['code']} ends" f" ({policy['ends_on']})",
            code="bad_range",
        )
    return _create_policy(
        conn,
        actor,
        code=new_code,
        venue_code=policy["venue_code"],
        kind=str(policy["kind"]),
        insurer=insurer if insurer is not None else str(policy["insurer"]),
        starts_on=starts_on,
        ends_on=ends_on,
        sum_insured_cents=(
            sum_insured_cents if sum_insured_cents is not None else int(policy["sum_insured_cents"])
        ),
        premium_cents=premium_cents,
        broker=broker if broker is not None else str(policy["broker"]),
        policy_number=policy_number,
        excess_cents=(excess_cents if excess_cents is not None else int(policy["excess_cents"])),
        instalment_count=instalment_count,
        notification_days=(
            notification_days if notification_days is not None else int(policy["notification_days"])
        ),
        notes="",
        renewed_from_id=int(policy["id"]),
        action="insurance.policy_renew",
    )


# --------------------------------------------------------------------- claims


def _claim_sums(conn: sqlite3.Connection, claim_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'settlement'"
        " THEN amount_cents END), 0) AS settlement_cents,"
        " COALESCE(SUM(CASE WHEN kind = 'costs' THEN amount_cents END), 0)"
        " AS costs_cents,"
        " COALESCE(SUM(CASE WHEN kind = 'recovery' THEN amount_cents END), 0)"
        " AS recovery_cents"
        " FROM insurance_claim_payments WHERE claim_id = ?",
        (claim_id,),
    ).fetchone()
    return {
        "settlement_paid_cents": int(row["settlement_cents"]),
        "costs_paid_cents": int(row["costs_cents"]),
        "recovery_cents": int(row["recovery_cents"]),
    }


def _claim_view(conn: sqlite3.Connection, claim_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, p.code AS policy_code, p.kind AS policy_kind,
               p.venue_id AS policy_venue_id, v.code AS venue_code
          FROM insurance_claims c
          JOIN insurance_policies p ON p.id = c.policy_id
          LEFT JOIN venues v ON v.id = c.venue_id
         WHERE c.id = ?
        """,
        (claim_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"claim #{claim_id} does not exist", code="claim_not_found")
    view["late_notification"] = bool(view["late_notification"])
    view.update(_claim_sums(conn, claim_id))
    view["paid_cents"] = view["settlement_paid_cents"] + view["costs_paid_cents"]
    view["incurred_cents"] = (
        view["paid_cents"] + int(view["reserve_cents"]) - view["recovery_cents"]
    )
    view["excess_remaining_cents"] = int(view["excess_cents"]) - int(view["excess_applied_cents"])
    return view


def get_claim(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one claim by code."""
    row = conn.execute(
        "SELECT id FROM insurance_claims WHERE code = ?",
        (clean_code(code, "claim code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"claim {code} does not exist", code="claim_not_found")
    return _claim_view(conn, int(row["id"]))


def notify_claim(
    conn: sqlite3.Connection,
    actor: str,
    policy_code: str,
    *,
    code: str,
    incident_on: str,
    notified_on: str,
    claimant: str,
    description: str,
    estimated_cents: int = 0,
    venue_code: str | None = None,
    claimant_contact: str = "",
    late_reason: str = "",
) -> dict[str, Any]:
    """Notify a claim under a bound policy.

    Occurrence-based: the incident must fall inside the period the
    policy actually covered, so an incident after cancellation or
    lapse took effect is refused however promptly it is notified.
    Notification is due within the policy's window of the incident;
    later notification is accepted only with a recorded reason and is
    flagged late. The policy excess is snapshotted onto the claim, so
    a later endorsement does not move it.
    """
    with mutate(conn):
        policy = get_policy(conn, policy_code)
        claim_code = clean_code(code, "claim code")
        incident = parse_date(incident_on, "incident_on")
        notified = parse_date(notified_on, "notified_on")
        if notified < incident:
            raise ValidationError(
                "a claim cannot be notified before the incident", code="bad_range"
            )
        if not _in_force(policy, incident):
            raise StateError(
                f"{policy['code']} was not in force on {incident.isoformat()};"
                " the incident is not covered",
                code="not_covered",
            )
        if venue_code is not None:
            venue = venues.get_venue(conn, venue_code)
            if policy["venue_id"] is not None and int(venue["id"]) != int(policy["venue_id"]):
                raise ValidationError(
                    f"{policy['code']} covers {policy['venue_code']}," f" not {venue['code']}",
                    code="venue_mismatch",
                )
            claim_venue_id: int | None = int(venue["id"])
        else:
            claim_venue_id = int(policy["venue_id"]) if policy["venue_id"] is not None else None
        deadline = incident + timedelta(days=int(policy["notification_days"]))
        late = notified > deadline
        reason = clean_text(late_reason, "late_reason", max_length=500, allow_empty=True)
        if late and not reason:
            raise ValidationError(
                f"notification was due by {deadline.isoformat()};" " a late_reason is required",
                code="late_notification",
            )
        estimated = bounded_cents(estimated_cents, "estimated_cents", maximum=MAX_MONEY_CENTS)
        if conn.execute("SELECT id FROM insurance_claims WHERE code = ?", (claim_code,)).fetchone():
            raise ConflictError(f"claim {claim_code} already exists", code="claim_exists")
        cursor = conn.execute(
            "INSERT INTO insurance_claims (code, policy_id, venue_id,"
            " claimant, claimant_contact, description, status, incident_on,"
            " notified_on, notification_deadline_on, late_notification,"
            " late_reason, estimated_cents, excess_cents, status_on)"
            " VALUES (?, ?, ?, ?, ?, ?, 'notified', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                claim_code,
                policy["id"],
                claim_venue_id,
                clean_text(claimant, "claimant", max_length=120),
                clean_text(claimant_contact, "claimant_contact", max_length=120, allow_empty=True),
                clean_text(description, "description", max_length=1000),
                incident.isoformat(),
                notified.isoformat(),
                deadline.isoformat(),
                int(late),
                reason,
                estimated,
                int(policy["excess_cents"]),
                notified.isoformat(),
            ),
        )
        claim_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "insurance.claim_notify",
            "insurance_claim",
            claim_id,
            {
                "code": claim_code,
                "policy": policy["code"],
                "incident_on": incident.isoformat(),
                "late": late,
            },
        )
    return _claim_view(conn, claim_id)


def list_claims(
    conn: sqlite3.Connection,
    *,
    policy_code: str | None = None,
    venue_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List claims, optionally by policy, venue or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if policy_code is not None:
        clauses.append("policy_id = ?")
        params.append(get_policy(conn, policy_code)["id"])
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, CLAIM_STATUSES, "status"))
    return _list(
        conn,
        "insurance_claims",
        clauses,
        params,
        "incident_on, code",
        lambda i: _claim_view(conn, i),
    )


def _claim_day(claim: dict[str, Any], on: str) -> date:
    day = parse_date(on, "on")
    if day.isoformat() < claim["notified_on"]:
        raise ValidationError("claim activity cannot precede notification", code="bad_range")
    return day


def _set_claim_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    status: str,
    allowed_from: tuple[str, ...],
    on: str,
    note: str,
    action: str,
    close: bool = False,
    guard: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    # ``guard`` re-runs the caller's claim checks against the claim
    # as read inside the write transaction.
    with mutate(conn):
        claim = get_claim(conn, code)
        if guard is not None:
            guard(claim)
        if claim["status"] not in allowed_from:
            raise StateError(
                f"{claim['code']} is {claim['status']}; it cannot become {status}",
                code="bad_transition",
            )
        day = _claim_day(claim, on)
        note_text = clean_text(note, "note", max_length=1000, allow_empty=not close)
        if close and int(claim["reserve_cents"]) > 0:
            conn.execute(
                "INSERT INTO insurance_claim_reserves (claim_id, kind,"
                " delta_cents, reserve_after_cents, moved_on, reason)"
                " VALUES (?, 'release', ?, 0, ?, ?)",
                (
                    claim["id"],
                    -int(claim["reserve_cents"]),
                    day.isoformat(),
                    note_text or f"reserve released on {status}",
                ),
            )
        conn.execute(
            "UPDATE insurance_claims SET status = ?, status_on = ?,"
            " status_note = ?, reserve_cents = ?, closed_on = ? WHERE id = ?",
            (
                status,
                day.isoformat(),
                note_text,
                0 if close else int(claim["reserve_cents"]),
                day.isoformat() if close else None,
                claim["id"],
            ),
        )
        audit.record(conn, actor, action, "insurance_claim", int(claim["id"]), {"status": status})
    return _claim_view(conn, int(claim["id"]))


def investigate_claim(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Open investigation on a notified or reopened claim."""
    return _set_claim_status(
        conn,
        actor,
        code,
        status="investigating",
        allowed_from=("notified", "reopened"),
        on=on,
        note=note,
        action="insurance.claim_investigate",
    )


def deny_claim(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Deny a claim, releasing any reserve, with the insurer's reasons."""
    return _set_claim_status(
        conn,
        actor,
        code,
        status="denied",
        allowed_from=OPEN_CLAIM_STATUSES,
        on=on,
        note=note,
        action="insurance.claim_deny",
        close=True,
    )


def withdraw_claim(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Withdraw a claim, releasing any reserve."""
    return _set_claim_status(
        conn,
        actor,
        code,
        status="withdrawn",
        allowed_from=OPEN_CLAIM_STATUSES,
        on=on,
        note=note,
        action="insurance.claim_withdraw",
        close=True,
    )


def settle_claim(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Close a reserved claim as settled once its reserve is exhausted."""

    def guard(claim: dict[str, Any]) -> None:
        if claim["status"] != "reserved":
            raise StateError(
                f"{claim['code']} is {claim['status']}; only a reserved claim" " can settle",
                code="bad_transition",
            )
        if int(claim["reserve_cents"]) > 0:
            raise StateError(
                f"{claim['code']} still carries a reserve of"
                f" {claim['reserve_cents']} cents; pay it out or release it"
                " before settling",
                code="reserve_open",
            )

    guard(get_claim(conn, code))
    return _set_claim_status(
        conn,
        actor,
        code,
        status="settled",
        allowed_from=("reserved",),
        on=on,
        note=note,
        action="insurance.claim_settle",
        close=True,
        guard=guard,
    )


def reopen_claim(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Reopen a closed claim within a year of its closure."""

    def guard(claim: dict[str, Any]) -> None:
        if claim["status"] not in ("settled", "denied", "withdrawn"):
            raise StateError(
                f"{claim['code']} is {claim['status']}; only a closed claim" " can reopen",
                code="bad_transition",
            )
        day = _claim_day(claim, on)
        closed = parse_date(str(claim["closed_on"]), "closed_on")
        if day < closed:
            raise ValidationError("reopening cannot precede closure", code="bad_range")
        if (day - closed).days > REOPEN_WINDOW_DAYS:
            raise StateError(
                f"{claim['code']} closed on {claim['closed_on']}; the reopen" " window has passed",
                code="reopen_window_passed",
            )

    guard(get_claim(conn, code))
    return _set_claim_status(
        conn,
        actor,
        code,
        status="reopened",
        allowed_from=("settled", "denied", "withdrawn"),
        on=on,
        note=note,
        action="insurance.claim_reopen",
        guard=guard,
    )


def set_reserve(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    reserve_cents: int,
    on: str,
    reason: str,
) -> dict[str, Any]:
    """Set the gross outstanding reserve on an open claim.

    The reserve plus what has already been paid in settlement (and
    the excess already absorbed) may not exceed the sum insured plus
    the excess: the insurer never carries more than its limit.
    Setting the reserve moves an investigating or reopened claim to
    ``reserved``; every movement is ledgered with its reason.
    """
    with mutate(conn):
        claim = get_claim(conn, code)
        if claim["status"] not in ("investigating", "reserved", "reopened"):
            raise StateError(
                f"{claim['code']} is {claim['status']}; investigate it before" " reserving",
                code="bad_transition",
            )
        day = _claim_day(claim, on)
        reserve = bounded_cents(reserve_cents, "reserve_cents", maximum=MAX_MONEY_CENTS)
        policy = _policy_view(conn, int(claim["policy_id"]))
        ceiling = (
            int(policy["sum_insured_cents"])
            + int(claim["excess_cents"])
            - int(claim["settlement_paid_cents"])
            - int(claim["excess_applied_cents"])
        )
        if reserve > ceiling:
            raise ValidationError(
                f"the reserve cannot exceed {ceiling} cents: the sum insured"
                " plus excess, less settlement already paid",
                code="reserve_over_limit",
            )
        delta = reserve - int(claim["reserve_cents"])
        if delta == 0:
            raise ValidationError("the reserve is already at that figure", code="no_change")
        conn.execute(
            "INSERT INTO insurance_claim_reserves (claim_id, kind,"
            " delta_cents, reserve_after_cents, moved_on, reason)"
            " VALUES (?, 'reserve', ?, ?, ?, ?)",
            (
                claim["id"],
                delta,
                reserve,
                day.isoformat(),
                clean_text(reason, "reason", max_length=500),
            ),
        )
        conn.execute(
            "UPDATE insurance_claims SET reserve_cents = ?,"
            " status = 'reserved', status_on = ? WHERE id = ?",
            (reserve, day.isoformat(), claim["id"]),
        )
        audit.record(
            conn,
            actor,
            "insurance.claim_reserve",
            "insurance_claim",
            int(claim["id"]),
            {"reserve_cents": reserve, "delta_cents": delta},
        )
    return _claim_view(conn, int(claim["id"]))


def list_reserve_movements(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """Reserve movements on one claim, oldest first."""
    claim = get_claim(conn, code)
    rows = rows_list(
        conn.execute(
            "SELECT * FROM insurance_claim_reserves WHERE claim_id = ?" " ORDER BY moved_on, id",
            (claim["id"],),
        ).fetchall()
    )
    for row in rows:
        row["claim_code"] = claim["code"]
    return rows


def _claim_payment(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    paid_on: str,
    party: str,
    reference: str,
) -> dict[str, Any]:
    with mutate(conn):
        claim = get_claim(conn, code)
        amount = bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
        paid = parse_date(paid_on, "paid_on")
        if paid.isoformat() < claim["incident_on"]:
            raise ValidationError("claim money cannot move before the incident", code="bad_range")
        excess_absorbed = 0
        if kind == "settlement":
            if claim["status"] != "reserved":
                raise StateError(
                    f"{claim['code']} is {claim['status']}; settlement needs"
                    " a reserve to pay against",
                    code="bad_transition",
                )
            excess_remaining = int(claim["excess_remaining_cents"])
            cap = int(claim["reserve_cents"]) - excess_remaining
            if amount > cap:
                raise ValidationError(
                    f"settlement exceeds the {cap} cents payable: the reserve"
                    " less excess still to absorb",
                    code="overpayment",
                )
            excess_absorbed = excess_remaining
        elif kind == "costs":
            if claim["status"] not in ("investigating", "reserved", "reopened"):
                raise StateError(
                    f"{claim['code']} is {claim['status']}; no costs are payable",
                    code="bad_transition",
                )
        else:  # recovery
            if claim["status"] not in ("investigating", "reserved", "settled", "reopened"):
                raise StateError(
                    f"{claim['code']} is {claim['status']}; no recovery is due",
                    code="bad_transition",
                )
            cap = int(claim["paid_cents"]) - int(claim["recovery_cents"])
            if amount > cap:
                raise ValidationError(
                    f"recovery exceeds the {cap} cents paid out and not yet" " recovered",
                    code="over_recovery",
                )
        cursor = conn.execute(
            "INSERT INTO insurance_claim_payments (claim_id, kind,"
            " amount_cents, paid_on, party, reference)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                claim["id"],
                kind,
                amount,
                paid.isoformat(),
                clean_text(party, "party", max_length=120, allow_empty=True),
                clean_text(reference, "reference", max_length=60, allow_empty=True),
            ),
        )
        payment_id = int(cursor.lastrowid or 0)
        if kind == "settlement":
            reserve_after = int(claim["reserve_cents"]) - amount - excess_absorbed
            conn.execute(
                "INSERT INTO insurance_claim_reserves (claim_id, kind,"
                " delta_cents, reserve_after_cents, moved_on, reason)"
                " VALUES (?, 'settlement', ?, ?, ?, ?)",
                (
                    claim["id"],
                    -(amount + excess_absorbed),
                    reserve_after,
                    paid.isoformat(),
                    "settlement payment"
                    + (f" absorbing {excess_absorbed} cents excess" if excess_absorbed else ""),
                ),
            )
            conn.execute(
                "UPDATE insurance_claims SET reserve_cents = ?,"
                " excess_applied_cents = excess_applied_cents + ?"
                " WHERE id = ?",
                (reserve_after, excess_absorbed, claim["id"]),
            )
        audit.record(
            conn,
            actor,
            f"insurance.claim_{kind}",
            "insurance_claim",
            int(claim["id"]),
            {"amount_cents": amount, "excess_absorbed_cents": excess_absorbed},
        )
    row = conn.execute(
        "SELECT * FROM insurance_claim_payments WHERE id = ?", (payment_id,)
    ).fetchone()
    entry = row_dict(row) or {}
    refreshed = _claim_view(conn, int(claim["id"]))
    entry["claim_code"] = claim["code"]
    entry["reserve_cents"] = refreshed["reserve_cents"]
    entry["incurred_cents"] = refreshed["incurred_cents"]
    return entry


def pay_settlement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    payee: str = "",
    reference: str = "",
) -> dict[str, Any]:
    """Pay settlement against the reserve, excess absorbed once.

    The first settlement payment also consumes the claim's excess:
    the reserve falls by the payment plus the excess still to absorb,
    and no payment may exceed the reserve less that excess.
    """
    return _claim_payment(
        conn,
        actor,
        code,
        kind="settlement",
        amount_cents=amount_cents,
        paid_on=paid_on,
        party=payee,
        reference=reference,
    )


def pay_claim_costs(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    payee: str = "",
    reference: str = "",
) -> dict[str, Any]:
    """Pay claim costs (legal, adjuster, medical) outside the reserve."""
    return _claim_payment(
        conn,
        actor,
        code,
        kind="costs",
        amount_cents=amount_cents,
        paid_on=paid_on,
        party=payee,
        reference=reference,
    )


def record_recovery(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    received_on: str,
    source: str = "",
    reference: str = "",
) -> dict[str, Any]:
    """Record a recovery receipt, capped at what has been paid out."""
    return _claim_payment(
        conn,
        actor,
        code,
        kind="recovery",
        amount_cents=amount_cents,
        paid_on=received_on,
        party=source,
        reference=reference,
    )


def list_claim_payments(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """Settlement, costs and recovery entries on one claim."""
    claim = get_claim(conn, code)
    rows = rows_list(
        conn.execute(
            "SELECT * FROM insurance_claim_payments WHERE claim_id = ?" " ORDER BY paid_on, id",
            (claim["id"],),
        ).fetchall()
    )
    for row in rows:
        row["claim_code"] = claim["code"]
    return rows


# -------------------------------------------------------------------- reports


def cover_gate(
    conn: sqlite3.Connection,
    venue_code: str,
    *,
    on: str,
    kind: str,
    minimum_sum_insured_cents: int | None = None,
) -> dict[str, Any]:
    """Is cover of a kind in force for a venue on a date?

    A venue-specific policy and an organisation-wide policy both
    count; the venue-specific one is preferred, then the larger sum
    insured. Blockers: no cover in force, or cover below a required
    minimum sum. Warnings: the covering policy expires within thirty
    days, premium instalments stand overdue, or claims are open
    against it.
    """
    venue = venues.get_venue(conn, venue_code)
    day = parse_date(on, "on")
    kind = _choice(kind, POLICY_KINDS, "kind")
    minimum = (
        bounded_cents(
            minimum_sum_insured_cents,
            "minimum_sum_insured_cents",
            minimum=1,
            maximum=MAX_MONEY_CENTS,
        )
        if minimum_sum_insured_cents is not None
        else None
    )
    candidates = [
        policy
        for policy in list_policies(conn, kind=kind)
        if policy["venue_id"] is None or int(policy["venue_id"]) == int(venue["id"])
    ]
    in_force = [policy for policy in candidates if _in_force(policy, day)]
    in_force.sort(
        key=lambda policy: (
            policy["venue_id"] is None,
            -int(policy["sum_insured_cents"]),
            str(policy["code"]),
        )
    )
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def block(code: str, message: str) -> None:
        blockers.append({"code": code, "message": message})

    def warn(code: str, message: str) -> None:
        warnings.append({"code": code, "message": message})

    covering = in_force[0] if in_force else None
    if covering is None:
        if candidates:
            block(
                "cover_not_in_force",
                f"no {kind} policy covers {venue['code']}" f" on {day.isoformat()}",
            )
        else:
            block(
                "cover_missing",
                f"{venue['code']} has no {kind} policy at all",
            )
    else:
        if minimum is not None and int(covering["sum_insured_cents"]) < minimum:
            block(
                "sum_insured_below_minimum",
                f"{covering['code']} insures {covering['sum_insured_cents']}"
                f" cents, below the {minimum} cents required",
            )
        expires = parse_date(str(covering["ends_on"]), "ends_on")
        if 0 <= (expires - day).days <= 30:
            warn(
                "policy_expiring",
                f"{covering['code']} ({kind}) expires {covering['ends_on']}",
            )
        overdue = [
            row
            for row in _instalment_rows(conn, int(covering["id"]))
            if row["status"] == "scheduled"
            and int(row["outstanding_cents"]) > 0
            and str(row["due_on"]) < day.isoformat()
        ]
        if overdue:
            owed = sum(int(row["outstanding_cents"]) for row in overdue)
            warn(
                "premium_overdue",
                f"{covering['code']} has {len(overdue)} overdue"
                f" instalment(s) totalling {owed} cents",
            )
        if int(covering["open_claims"]) > 0:
            warn(
                "open_claims",
                f"{covering['code']} carries {covering['open_claims']}" " open claim(s)",
            )
    return {
        "venue_code": venue["code"],
        "on": day.isoformat(),
        "kind": kind,
        "covered": not blockers,
        "policy_code": covering["code"] if covering else None,
        "organisation_wide": bool(covering and covering["venue_id"] is None),
        "sum_insured_cents": (int(covering["sum_insured_cents"]) if covering else None),
        "excess_cents": int(covering["excess_cents"]) if covering else None,
        "minimum_sum_insured_cents": minimum,
        "blockers": blockers,
        "warnings": warnings,
    }


def expiry_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """Live policies expired or expiring inside the horizon."""
    day = parse_date(on, "on")
    horizon = bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    successors = {
        int(policy["renewed_from_id"])
        for policy in list_policies(conn, status="quoted")
        if policy["renewed_from_id"] is not None
    }
    rows: list[dict[str, Any]] = []
    for policy in list_policies(conn, status="active"):
        expires = parse_date(str(policy["ends_on"]), "ends_on")
        days_left = (expires - day).days
        if days_left <= horizon:
            rows.append(
                {
                    **policy,
                    "days_left": days_left,
                    "renewal_pending": int(policy["id"]) in successors,
                }
            )
    rows.sort(key=lambda row: (int(row["days_left"]), str(row["code"])))
    return rows


def premium_ledger_report(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    """Premium paid and refunded per venue, year and kind.

    Organisation-wide policies report under a null venue. Outstanding
    and refundable balances are the live position across the policies
    in scope, whatever year the money moved in.
    """
    clauses: list[str] = []
    params: list[Any] = []
    venue = venues.get_venue(conn, venue_code) if venue_code is not None else None
    if venue is not None:
        clauses.append("(p.venue_id = ? OR p.venue_id IS NULL)")
        params.append(venue["id"])
    if year is not None:
        bounded_int(year, "year", minimum=1900, maximum=2100)
        clauses.append("substr(x.paid_on, 1, 4) = ?")
        params.append(f"{year:04d}")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = rows_list(
        conn.execute(
            f"""
            SELECT v.code AS venue_code,
                   CAST(substr(x.paid_on, 1, 4) AS INTEGER) AS year,
                   p.kind AS policy_kind, x.kind, COUNT(*) AS entries,
                   SUM(x.amount_cents) AS amount_cents
              FROM insurance_premium_payments x
              JOIN insurance_policies p ON p.id = x.policy_id
              LEFT JOIN venues v ON v.id = p.venue_id
              {where}
             GROUP BY v.code, year, p.kind, x.kind
             ORDER BY v.code, year, p.kind, x.kind
            """,
            params,
        ).fetchall()
    )
    paid = sum(int(row["amount_cents"]) for row in rows if row["kind"] == "premium")
    refunded = sum(int(row["amount_cents"]) for row in rows if row["kind"] == "refund")
    scoped = [
        policy
        for policy in list_policies(conn)
        if venue is None
        or policy["venue_id"] is None
        or int(policy["venue_id"]) == int(venue["id"])
    ]
    return {
        "rows": rows,
        "paid_cents": paid,
        "refunded_cents": refunded,
        "net_paid_cents": paid - refunded,
        "outstanding_cents": sum(int(policy["premium_outstanding_cents"]) for policy in scoped),
        "refundable_cents": sum(int(policy["premium_refundable_cents"]) for policy in scoped),
    }


def claims_summary_report(
    conn: sqlite3.Connection,
    *,
    policy_code: str | None = None,
    venue_code: str | None = None,
    kind: str | None = None,
) -> dict[str, Any]:
    """Incurred claims and loss ratio per policy.

    Incurred is paid (settlement plus costs) plus the outstanding
    reserve less recoveries; the loss ratio is incurred against the
    policy's current premium, in basis points, rounding half up.
    Only policies carrying at least one claim appear, unless a single
    policy is named.
    """
    policies = list_policies(conn, kind=kind)
    if policy_code is not None:
        wanted = get_policy(conn, policy_code)
        policies = [policy for policy in policies if policy["id"] == wanted["id"]]
    if venue_code is not None:
        venue = venues.get_venue(conn, venue_code)
        policies = [
            policy
            for policy in policies
            if policy["venue_id"] is None or int(policy["venue_id"]) == int(venue["id"])
        ]
    rows: list[dict[str, Any]] = []
    for policy in policies:
        if int(policy["claims"]) == 0 and policy_code is None:
            continue
        premium = int(policy["premium_cents"])
        incurred = int(policy["claims_incurred_cents"])
        rows.append(
            {
                "policy_code": policy["code"],
                "venue_code": policy["venue_code"],
                "kind": policy["kind"],
                "status": policy["status"],
                "claims": int(policy["claims"]),
                "open_claims": int(policy["open_claims"]),
                "premium_cents": premium,
                "paid_cents": int(policy["claims_paid_cents"]),
                "reserve_cents": int(policy["reserve_cents"]),
                "recovery_cents": int(policy["claims_recovery_cents"]),
                "incurred_cents": incurred,
                "loss_ratio_bp": (
                    (incurred * 20_000 + premium) // (2 * premium)
                    if premium > 0 and incurred >= 0
                    else None
                ),
            }
        )
    rows.sort(key=lambda row: (str(row["kind"]), str(row["policy_code"])))
    premium_total = sum(int(row["premium_cents"]) for row in rows)
    incurred_total = sum(int(row["incurred_cents"]) for row in rows)
    return {
        "rows": rows,
        "claims": sum(int(row["claims"]) for row in rows),
        "open_claims": sum(int(row["open_claims"]) for row in rows),
        "premium_cents": premium_total,
        "paid_cents": sum(int(row["paid_cents"]) for row in rows),
        "reserve_cents": sum(int(row["reserve_cents"]) for row in rows),
        "recovery_cents": sum(int(row["recovery_cents"]) for row in rows),
        "incurred_cents": incurred_total,
        "loss_ratio_bp": (
            (incurred_total * 20_000 + premium_total) // (2 * premium_total)
            if premium_total > 0 and incurred_total >= 0
            else None
        ),
    }
