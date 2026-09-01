"""Dynamic (yield) pricing for the box office.

A **pricing policy** belongs to one production and carries the
guardrails a house is willing to sell inside: an effective window
(performance dates), a maximum uplift and maximum discount in basis
points, and optional absolute floor/ceiling prices. It moves
``draft -> approved -> active -> retired``. Rules may only be edited
in draft; approval requires at least one rule and a different actor
than the creator (separation of duties); only one policy per
production may be active over an overlapping window.

A **rule** says: when a performance's occupancy (sold plus live-held
seats over its snapshotted capacity) sits inside a band, adjust the
ticket-class price by a signed basis-point amount. A rule may target
one ticket class or every class, carries a priority, and may clamp
its own result with a floor/cap. Two rules of the same scope, same
priority and overlapping bands are ambiguous and refused; otherwise
precedence is priority, then class-specific over generic, then age.

Applying a policy to a performance **snapshots** the adjusted price
per ticket class as a price adjustment. The box office sells (and
exchanges) at the snapshot while its policy stays active; tickets
already sold keep their price. Re-applying supersedes the previous
snapshot, reverting drops back to the class price, and retiring the
policy stops every snapshot from applying. A **quote** computes the
same arithmetic without writing anything, so a policy can be
previewed in draft before anyone approves it.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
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
from cuelight.validation import (
    moment as _moment,
)

POLICY_STATUSES = ("draft", "approved", "active", "retired")
ADJUSTMENT_STATUSES = ("applied", "superseded", "reverted")
MAX_CENTS = 100_000_000

POLICY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}


def adjust_cents(base_cents: int, adjustment_bp: int) -> int:
    """Apply a signed basis-point adjustment, rounding half up.

    ``apply_bp`` in validation assumes a non-negative rate; a discount
    must round symmetrically, so the sign is handled explicitly.
    """
    magnitude = (base_cents * abs(adjustment_bp) + 5_000) // 10_000
    if adjustment_bp < 0:
        return base_cents - magnitude
    return base_cents + magnitude


# ------------------------------------------------------------------- policies


def _policy_view(conn: sqlite3.Connection, policy_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT pp.*, pr.code AS production_code, pr.title AS production_title,
               (SELECT COUNT(*) FROM pricing_rules r
                 WHERE r.policy_id = pp.id) AS rules,
               (SELECT COUNT(*) FROM price_adjustments a
                 WHERE a.policy_id = pp.id AND a.status = 'applied')
                   AS applied_adjustments,
               (SELECT COUNT(DISTINCT a.performance_id)
                  FROM price_adjustments a
                 WHERE a.policy_id = pp.id AND a.status = 'applied')
                   AS performances_priced
          FROM pricing_policies pp
          JOIN productions pr ON pr.id = pp.production_id
         WHERE pp.id = ?
        """,
        (policy_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"pricing policy #{policy_id} not found", code="policy_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_policy(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one pricing policy by code."""
    row = conn.execute(
        "SELECT id FROM pricing_policies WHERE code = ?",
        (clean_code(code, "policy code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"pricing policy {code} not found", code="policy_not_found")
    return _policy_view(conn, int(row["id"]))


def add_policy(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    effective_from: str,
    effective_to: str,
    name: str = "",
    max_uplift_bp: int = 5_000,
    max_discount_bp: int = 5_000,
    min_price_cents: int | None = None,
    max_price_cents: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a pricing policy with its guardrails for one production."""
    policy_code = clean_code(code, "policy code")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        start = parse_date(effective_from, "effective_from")
        end = parse_date(effective_to, "effective_to")
        if end < start:
            raise ValidationError("effective_to is before effective_from", code="bad_range")
        bounded_int(max_uplift_bp, "max_uplift_bp", minimum=0, maximum=20_000)
        bounded_int(max_discount_bp, "max_discount_bp", minimum=0, maximum=10_000)
        if min_price_cents is not None:
            bounded_int(min_price_cents, "min_price", minimum=0, maximum=MAX_CENTS)
        if max_price_cents is not None:
            bounded_int(max_price_cents, "max_price", minimum=0, maximum=MAX_CENTS)
        if (
            min_price_cents is not None
            and max_price_cents is not None
            and max_price_cents < min_price_cents
        ):
            raise ValidationError("max_price is below min_price", code="bad_range")
        if conn.execute(
            "SELECT id FROM pricing_policies WHERE code = ?", (policy_code,)
        ).fetchone():
            raise ConflictError(
                f"pricing policy {policy_code} already exists", code="policy_exists"
            )
        cursor = conn.execute(
            "INSERT INTO pricing_policies (code, production_id, name,"
            " effective_from, effective_to, max_uplift_bp, max_discount_bp,"
            " min_price_cents, max_price_cents, created_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                policy_code,
                int(production["id"]),
                clean_text(name, "name", allow_empty=True),
                start.isoformat(),
                end.isoformat(),
                max_uplift_bp,
                max_discount_bp,
                min_price_cents,
                max_price_cents,
                actor,
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        policy_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "pricing.policy_add",
            "pricing_policy",
            policy_id,
            {"code": policy_code, "production": production["code"]},
        )
    return _policy_view(conn, policy_id)


def set_policy_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Approve, activate or retire a policy.

    Approval needs rules and a second pair of eyes; activation needs
    the effective window to cover ``as_of`` (when given) and no other
    active policy overlapping it for the same production.
    """
    _choice(status, POLICY_STATUSES, "status")
    with mutate(conn):
        policy = get_policy(conn, code)
        current = str(policy["status"])
        if status not in POLICY_TRANSITIONS[current]:
            raise StateError(f"policy cannot go from {current} to {status}", code="bad_transition")
        day = parse_date(as_of, "as_of") if as_of else None
        if status == "approved":
            if int(policy["rules"]) == 0:
                raise StateError(
                    "a policy needs at least one rule before approval",
                    code="no_rules",
                )
            if actor == policy["created_by"]:
                raise StateError(
                    "the creator cannot approve their own policy",
                    code="separation_of_duties",
                )
            conn.execute(
                "UPDATE pricing_policies SET status = 'approved'," " approved_by = ? WHERE id = ?",
                (actor, int(policy["id"])),
            )
        elif status == "active":
            if day is not None and not (
                str(policy["effective_from"]) <= day.isoformat() <= str(policy["effective_to"])
            ):
                raise StateError(
                    f"policy is not effective on {day.isoformat()}"
                    f" ({policy['effective_from']}..{policy['effective_to']})",
                    code="outside_effective_window",
                )
            clash = conn.execute(
                "SELECT code FROM pricing_policies WHERE production_id = ?"
                " AND status = 'active' AND id != ?"
                " AND effective_from <= ? AND effective_to >= ?",
                (
                    int(policy["production_id"]),
                    int(policy["id"]),
                    str(policy["effective_to"]),
                    str(policy["effective_from"]),
                ),
            ).fetchone()
            if clash is not None:
                raise ConflictError(
                    f"policy {clash['code']} is already active for"
                    f" {policy['production_code']} then",
                    code="active_policy_exists",
                )
            conn.execute(
                "UPDATE pricing_policies SET status = 'active' WHERE id = ?",
                (int(policy["id"]),),
            )
        else:  # retired
            conn.execute(
                "UPDATE pricing_policies SET status = 'retired' WHERE id = ?",
                (int(policy["id"]),),
            )
        audit.record(
            conn,
            actor,
            "pricing.policy_status",
            "pricing_policy",
            int(policy["id"]),
            {"code": policy["code"], "from": current, "to": status},
        )
    return _policy_view(conn, int(policy["id"]))


def list_policies(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List policies, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, POLICY_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM pricing_policies {where} ORDER BY code", params).fetchall()
    return [_policy_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------------- rules


def _ticket_class(
    conn: sqlite3.Connection, production_id: int, production_code: str, code: str
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM ticket_classes WHERE production_id = ? AND code = ?",
        (production_id, clean_code(code, "ticket class code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"ticket class {code} not found for {production_code}",
            code="ticket_class_not_found",
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def _rule_view(conn: sqlite3.Connection, rule_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, pp.code AS policy_code, tc.code AS ticket_class_code
          FROM pricing_rules r
          JOIN pricing_policies pp ON pp.id = r.policy_id
          LEFT JOIN ticket_classes tc ON tc.id = r.ticket_class_id
         WHERE r.id = ?
        """,
        (rule_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"pricing rule #{rule_id} not found", code="rule_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def add_rule(
    conn: sqlite3.Connection,
    actor: str,
    policy_code: str,
    *,
    min_occupancy_bp: int,
    adjustment_bp: int,
    ticket_class_code: str | None = None,
    max_occupancy_bp: int | None = None,
    priority: int = 0,
    floor_cents: int | None = None,
    cap_cents: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Add an occupancy-band rule to a draft policy.

    The adjustment must sit inside the policy guardrails; a rule that
    would be ambiguous with an existing one (same scope, same
    priority, overlapping band) is refused.
    """
    with mutate(conn):
        policy = get_policy(conn, policy_code)
        if policy["status"] != "draft":
            raise StateError(
                f"policy is {policy['status']}; rules are editable in draft only",
                code="policy_not_draft",
            )
        bounded_int(min_occupancy_bp, "min_occupancy_bp", minimum=0, maximum=10_000)
        if max_occupancy_bp is not None:
            bounded_int(max_occupancy_bp, "max_occupancy_bp", minimum=0, maximum=10_000)
            if max_occupancy_bp < min_occupancy_bp:
                raise ValidationError("max_occupancy is below min_occupancy", code="bad_range")
        bounded_int(adjustment_bp, "adjustment_bp", minimum=-10_000, maximum=20_000)
        if adjustment_bp == 0:
            raise ValidationError("adjustment must not be zero", code="zero_adjustment")
        if adjustment_bp > int(policy["max_uplift_bp"]):
            raise ValidationError(
                f"adjustment exceeds the policy max uplift" f" ({policy['max_uplift_bp']}bp)",
                code="adjustment_over_guardrail",
            )
        if adjustment_bp < -int(policy["max_discount_bp"]):
            raise ValidationError(
                f"adjustment exceeds the policy max discount" f" ({policy['max_discount_bp']}bp)",
                code="adjustment_over_guardrail",
            )
        bounded_int(priority, "priority", minimum=-1_000, maximum=1_000)
        if floor_cents is not None:
            bounded_int(floor_cents, "floor", minimum=0, maximum=MAX_CENTS)
        if cap_cents is not None:
            bounded_int(cap_cents, "cap", minimum=0, maximum=MAX_CENTS)
        if floor_cents is not None and cap_cents is not None and cap_cents < floor_cents:
            raise ValidationError("cap is below floor", code="bad_range")
        ticket_class_id: int | None = None
        if ticket_class_code is not None:
            ticket_class = _ticket_class(
                conn,
                int(policy["production_id"]),
                str(policy["production_code"]),
                ticket_class_code,
            )
            if ticket_class["status"] != "active":
                raise StateError(
                    f"ticket class {ticket_class['code']} is retired",
                    code="ticket_class_retired",
                )
            ticket_class_id = int(ticket_class["id"])
        band_end = max_occupancy_bp if max_occupancy_bp is not None else 10_000
        clash = conn.execute(
            "SELECT id FROM pricing_rules WHERE policy_id = ?"
            " AND priority = ?"
            " AND ((ticket_class_id IS NULL AND ? IS NULL)"
            "      OR ticket_class_id = ?)"
            " AND min_occupancy_bp <= ?"
            " AND COALESCE(max_occupancy_bp, 10000) >= ?",
            (
                int(policy["id"]),
                priority,
                ticket_class_id,
                ticket_class_id,
                band_end,
                min_occupancy_bp,
            ),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"rule #{clash['id']} already covers that occupancy at"
                " the same priority and scope",
                code="ambiguous_rule",
            )
        cursor = conn.execute(
            "INSERT INTO pricing_rules (policy_id, ticket_class_id,"
            " min_occupancy_bp, max_occupancy_bp, adjustment_bp, priority,"
            " floor_cents, cap_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(policy["id"]),
                ticket_class_id,
                min_occupancy_bp,
                max_occupancy_bp,
                adjustment_bp,
                priority,
                floor_cents,
                cap_cents,
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        rule_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "pricing.rule_add",
            "pricing_rule",
            rule_id,
            {
                "policy": policy["code"],
                "ticket_class": ticket_class_code,
                "min_occupancy_bp": min_occupancy_bp,
                "adjustment_bp": adjustment_bp,
            },
        )
    return _rule_view(conn, rule_id)


def remove_rule(conn: sqlite3.Connection, actor: str, rule_id: int) -> dict[str, Any]:
    """Remove a rule from a draft policy."""
    with mutate(conn):
        rule = _rule_view(conn, rule_id)
        policy = get_policy(conn, str(rule["policy_code"]))
        if policy["status"] != "draft":
            raise StateError(
                f"policy is {policy['status']}; rules are editable in draft only",
                code="policy_not_draft",
            )
        conn.execute("DELETE FROM pricing_rules WHERE id = ?", (rule_id,))
        audit.record(
            conn,
            actor,
            "pricing.rule_remove",
            "pricing_rule",
            rule_id,
            {"policy": policy["code"]},
        )
    return rule


def list_rules(conn: sqlite3.Connection, policy_code: str) -> list[dict[str, Any]]:
    """A policy's rules, highest precedence first."""
    policy = get_policy(conn, policy_code)
    rows = conn.execute(
        "SELECT id FROM pricing_rules WHERE policy_id = ?"
        " ORDER BY priority DESC, ticket_class_id IS NULL, id",
        (int(policy["id"]),),
    ).fetchall()
    return [_rule_view(conn, int(row["id"])) for row in rows]


# --------------------------------------------------------------------- quotes


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pf.*, pr.code AS production_code FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def occupancy(
    conn: sqlite3.Connection, performance_id: int, *, now: str | None = None
) -> dict[str, Any]:
    """Sold plus live-held seats over capacity, in basis points."""
    performance = _performance(conn, performance_id)
    moment = _moment(now)
    rows = conn.execute(
        "SELECT status, hold_expires_at FROM tickets WHERE performance_id = ?"
        " AND status IN ('sold', 'held')",
        (performance_id,),
    ).fetchall()
    sold = held = 0
    for row in rows:
        if row["status"] == "sold":
            sold += 1
        elif row["hold_expires_at"] is None or parse_datetime(str(row["hold_expires_at"])) > moment:
            held += 1
    capacity = int(performance["capacity"])
    return {
        "performance_id": performance_id,
        "capacity": capacity,
        "sold": sold,
        "held": held,
        "available": max(capacity - sold - held, 0),
        "occupancy_bp": ((sold + held) * 10_000 // capacity) if capacity else None,
    }


def _clamp(value: int, floor: int | None, cap: int | None) -> int:
    if floor is not None:
        value = max(value, floor)
    if cap is not None:
        value = min(value, cap)
    return max(value, 0)


def quote(
    conn: sqlite3.Connection,
    policy_code: str,
    performance_id: int,
    ticket_class_code: str,
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Price one class for one performance under a policy, writing nothing.

    Works in any policy status so drafts can be previewed. The result
    names the winning rule (or ``None`` when no band matches, leaving
    the class price untouched) and whether a floor/cap clamped it.
    """
    policy = get_policy(conn, policy_code)
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(policy["production_id"]):
        raise ValidationError(
            "performance belongs to a different production than the policy",
            code="wrong_production",
        )
    ticket_class = _ticket_class(
        conn,
        int(policy["production_id"]),
        str(policy["production_code"]),
        ticket_class_code,
    )
    house = occupancy(conn, performance_id, now=now)
    if house["occupancy_bp"] is None:
        raise StateError("the performance has no sellable capacity", code="no_capacity")
    occ = int(house["occupancy_bp"])
    rules = [
        rule
        for rule in list_rules(conn, str(policy["code"]))
        if rule["ticket_class_id"] is None
        or int(rule["ticket_class_id"]) == int(ticket_class["id"])
    ]
    matched = [
        rule
        for rule in rules
        if int(rule["min_occupancy_bp"]) <= occ
        and (rule["max_occupancy_bp"] is None or occ <= int(rule["max_occupancy_bp"]))
    ]
    base = int(ticket_class["price_cents"])
    result: dict[str, Any] = {
        "policy_code": policy["code"],
        "policy_status": policy["status"],
        "performance_id": performance_id,
        "production_code": policy["production_code"],
        "ticket_class_code": ticket_class["code"],
        "base_price_cents": base,
        "occupancy_bp": occ,
        "sold": house["sold"],
        "held": house["held"],
        "capacity": house["capacity"],
        "rule_id": None,
        "adjustment_bp": 0,
        "adjusted_price_cents": base,
        "change_cents": 0,
        "clamped": False,
    }
    if not matched:
        return result
    # list_rules is already in precedence order.
    rule = matched[0]
    raw = adjust_cents(base, int(rule["adjustment_bp"]))
    adjusted = _clamp(
        raw,
        int(rule["floor_cents"]) if rule["floor_cents"] is not None else None,
        int(rule["cap_cents"]) if rule["cap_cents"] is not None else None,
    )
    adjusted = _clamp(
        adjusted,
        int(policy["min_price_cents"]) if policy["min_price_cents"] is not None else None,
        int(policy["max_price_cents"]) if policy["max_price_cents"] is not None else None,
    )
    result.update(
        {
            "rule_id": int(rule["id"]),
            "adjustment_bp": int(rule["adjustment_bp"]),
            "adjusted_price_cents": adjusted,
            "change_cents": adjusted - base,
            "clamped": adjusted != raw,
        }
    )
    return result


# ------------------------------------------------------------------ applying


def _adjustment_view(conn: sqlite3.Connection, adjustment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, pp.code AS policy_code, pp.status AS policy_status,
               tc.code AS ticket_class_code, pr.code AS production_code,
               pf.starts_at AS performance_starts_at
          FROM price_adjustments a
          JOIN pricing_policies pp ON pp.id = a.policy_id
          JOIN ticket_classes tc ON tc.id = a.ticket_class_id
          JOIN performances pf ON pf.id = a.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE a.id = ?
        """,
        (adjustment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"price adjustment #{adjustment_id} not found",
            code="adjustment_not_found",
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["change_cents"] = int(result["adjusted_price_cents"]) - int(result["base_price_cents"])
    return result


def get_adjustment(conn: sqlite3.Connection, adjustment_id: int) -> dict[str, Any]:
    """Fetch one price adjustment."""
    return _adjustment_view(conn, adjustment_id)


def _apply_one(
    conn: sqlite3.Connection,
    actor: str,
    policy: dict[str, Any],
    performance: dict[str, Any],
    ticket_class_code: str,
    moment: datetime,
) -> dict[str, Any]:
    """Snapshot one adjusted price; caller owns the transaction."""
    priced = quote(
        conn,
        str(policy["code"]),
        int(performance["id"]),
        ticket_class_code,
        now=format_datetime(moment),
    )
    if priced["rule_id"] is None:
        raise StateError(
            f"no rule matches occupancy {priced['occupancy_bp']}bp for" f" {ticket_class_code}",
            code="no_matching_rule",
        )
    ticket_class = _ticket_class(
        conn, int(policy["production_id"]), str(policy["production_code"]), ticket_class_code
    )
    live = conn.execute(
        "SELECT * FROM price_adjustments WHERE performance_id = ?"
        " AND ticket_class_id = ? AND status = 'applied'",
        (int(performance["id"]), int(ticket_class["id"])),
    ).fetchone()
    if (
        live is not None
        and int(live["policy_id"]) == int(policy["id"])
        and int(live["adjusted_price_cents"]) == int(priced["adjusted_price_cents"])
    ):
        raise StateError(
            "that price is already applied for this performance and class",
            code="no_change",
        )
    if live is not None:
        conn.execute(
            "UPDATE price_adjustments SET status = 'superseded' WHERE id = ?",
            (int(live["id"]),),
        )
    cursor = conn.execute(
        "INSERT INTO price_adjustments (policy_id, rule_id, performance_id,"
        " ticket_class_id, base_price_cents, adjusted_price_cents,"
        " occupancy_bp, applied_by, applied_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(policy["id"]),
            int(priced["rule_id"]),
            int(performance["id"]),
            int(ticket_class["id"]),
            int(priced["base_price_cents"]),
            int(priced["adjusted_price_cents"]),
            int(priced["occupancy_bp"]),
            actor,
            format_datetime(moment),
        ),
    )
    adjustment_id = int(cursor.lastrowid or 0)
    audit.record(
        conn,
        actor,
        "pricing.apply",
        "price_adjustment",
        adjustment_id,
        {
            "policy": policy["code"],
            "performance": int(performance["id"]),
            "ticket_class": ticket_class["code"],
            "base_price_cents": int(priced["base_price_cents"]),
            "adjusted_price_cents": int(priced["adjusted_price_cents"]),
            "occupancy_bp": int(priced["occupancy_bp"]),
        },
    )
    return _adjustment_view(conn, adjustment_id)


def _check_applicable(
    policy: dict[str, Any], performance: dict[str, Any], moment: datetime
) -> None:
    if policy["status"] != "active":
        raise StateError(
            f"policy is {policy['status']}; only an active policy prices the house",
            code="policy_not_active",
        )
    if int(performance["production_id"]) != int(policy["production_id"]):
        raise ValidationError(
            "performance belongs to a different production than the policy",
            code="wrong_production",
        )
    if performance["status"] not in ("scheduled", "on_sale"):
        raise StateError(
            f"performance #{performance['id']} is {performance['status']}",
            code="performance_not_open",
        )
    starts = parse_datetime(str(performance["starts_at"]))
    if moment >= starts:
        raise StateError(
            f"performance #{performance['id']} has already started",
            code="already_started",
        )
    day = starts.date().isoformat()
    if not (str(policy["effective_from"]) <= day <= str(policy["effective_to"])):
        raise StateError(
            f"performance date {day} is outside the policy window"
            f" ({policy['effective_from']}..{policy['effective_to']})",
            code="outside_effective_window",
        )


def apply_price(
    conn: sqlite3.Connection,
    actor: str,
    policy_code: str,
    performance_id: int,
    ticket_class_code: str,
    *,
    now: str | None = None,
) -> dict[str, Any]:
    """Snapshot the policy price for one performance and ticket class."""
    with mutate(conn):
        policy = get_policy(conn, policy_code)
        performance = _performance(conn, performance_id)
        moment = _moment(now)
        _check_applicable(policy, performance, moment)
        applied = _apply_one(conn, actor, policy, performance, ticket_class_code, moment)
    return applied


def apply_policy(
    conn: sqlite3.Connection,
    actor: str,
    policy_code: str,
    *,
    performance_id: int | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Reprice every open performance (or one) under an active policy.

    Classes whose occupancy matches no rule, or whose price would not
    change, are skipped rather than failing the run; every skip and
    every excluded performance is reported with its reason code and
    message in the result, so nothing is silently dropped.
    """
    with mutate(conn):
        policy = get_policy(conn, policy_code)
        if policy["status"] != "active":
            raise StateError(
                f"policy is {policy['status']}; only an active policy prices the house",
                code="policy_not_active",
            )
        moment = _moment(now)
        excluded: list[dict[str, Any]] = []
        if performance_id is not None:
            performances = [_performance(conn, performance_id)]
            _check_applicable(policy, performances[0], moment)
        else:
            rows = conn.execute(
                "SELECT pf.*, pr.code AS production_code FROM performances pf"
                " JOIN productions pr ON pr.id = pf.production_id"
                " WHERE pf.production_id = ? AND pf.status IN ('scheduled', 'on_sale')"
                " ORDER BY pf.starts_at, pf.id",
                (int(policy["production_id"]),),
            ).fetchall()
            performances = []
            for row in rows:
                performance = row_dict(row)
                performance = require_not_none(performance, "performance")
                try:
                    _check_applicable(policy, performance, moment)
                except (StateError, ValidationError) as exc:
                    excluded.append(
                        {
                            "performance_id": int(performance["id"]),
                            "production_code": performance.get("production_code"),
                            "reason_code": exc.code,
                            "reason": str(exc),
                        }
                    )
                    continue
                performances.append(performance)
        classes = rows_list(
            conn.execute(
                "SELECT * FROM ticket_classes WHERE production_id = ?"
                " AND status = 'active' ORDER BY code",
                (int(policy["production_id"]),),
            ).fetchall()
        )
        applied: list[dict[str, Any]] = []
        skipped_details: list[dict[str, Any]] = []
        for performance in performances:
            for ticket_class in classes:
                try:
                    applied.append(
                        _apply_one(
                            conn,
                            actor,
                            policy,
                            performance,
                            str(ticket_class["code"]),
                            moment,
                        )
                    )
                except StateError as exc:
                    if exc.code not in ("no_matching_rule", "no_change"):
                        raise
                    skipped_details.append(
                        {
                            "performance_id": int(performance["id"]),
                            "ticket_class_code": str(ticket_class["code"]),
                            "reason_code": exc.code,
                            "reason": str(exc),
                        }
                    )
    return {
        "policy_code": policy["code"],
        "performances": len(performances),
        "excluded_performances": excluded,
        "applied": applied,
        "applied_count": len(applied),
        "skipped": len(skipped_details),
        "skipped_details": skipped_details,
    }


def revert_adjustment(
    conn: sqlite3.Connection, actor: str, adjustment_id: int, *, now: str | None = None
) -> dict[str, Any]:
    """Drop an applied snapshot; the class price applies again."""
    with mutate(conn):
        adjustment = _adjustment_view(conn, adjustment_id)
        if adjustment["status"] != "applied":
            raise StateError(
                f"adjustment #{adjustment_id} is {adjustment['status']}",
                code="adjustment_not_applied",
            )
        moment = _moment(now)
        conn.execute(
            "UPDATE price_adjustments SET status = 'reverted',"
            " reverted_by = ?, reverted_at = ? WHERE id = ?",
            (actor, format_datetime(moment), adjustment_id),
        )
        audit.record(
            conn,
            actor,
            "pricing.revert",
            "price_adjustment",
            adjustment_id,
            {"policy": adjustment["policy_code"]},
        )
    return _adjustment_view(conn, adjustment_id)


def list_adjustments(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    policy_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Price adjustments, newest first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("a.performance_id = ?")
        params.append(performance_id)
    if policy_code is not None:
        clauses.append("a.policy_id = ?")
        params.append(int(get_policy(conn, policy_code)["id"]))
    if status is not None:
        clauses.append("a.status = ?")
        params.append(_choice(status, ADJUSTMENT_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT a.id FROM price_adjustments a {where} ORDER BY a.id DESC", params
    ).fetchall()
    return [_adjustment_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------- effective price


def effective_price(
    conn: sqlite3.Connection, performance_id: int, ticket_class_id: int
) -> dict[str, Any]:
    """What the box office charges now for a class at a performance.

    The applied snapshot wins while its policy is active; otherwise
    the ticket-class price stands. This is the single lookup sales
    and exchanges price through.
    """
    row = conn.execute(
        "SELECT price_cents, code FROM ticket_classes WHERE id = ?",
        (ticket_class_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"ticket class #{ticket_class_id} not found", code="ticket_class_not_found"
        )
    base = int(row["price_cents"])
    live = conn.execute(
        "SELECT a.id, a.adjusted_price_cents, pp.code AS policy_code"
        " FROM price_adjustments a"
        " JOIN pricing_policies pp ON pp.id = a.policy_id"
        " WHERE a.performance_id = ? AND a.ticket_class_id = ?"
        " AND a.status = 'applied' AND pp.status = 'active'",
        (performance_id, ticket_class_id),
    ).fetchone()
    if live is None:
        return {
            "base_price_cents": base,
            "effective_price_cents": base,
            "adjustment_id": None,
            "policy_code": None,
        }
    return {
        "base_price_cents": base,
        "effective_price_cents": int(live["adjusted_price_cents"]),
        "adjustment_id": int(live["id"]),
        "policy_code": str(live["policy_code"]),
    }


def performance_pricing(
    conn: sqlite3.Connection, performance_id: int, *, now: str | None = None
) -> dict[str, Any]:
    """Base vs effective price for every active class at a performance."""
    performance = _performance(conn, performance_id)
    house = occupancy(conn, performance_id, now=now)
    classes = rows_list(
        conn.execute(
            "SELECT * FROM ticket_classes WHERE production_id = ?"
            " AND status = 'active' ORDER BY price_cents DESC, code",
            (int(performance["production_id"]),),
        ).fetchall()
    )
    detail = []
    for ticket_class in classes:
        priced = effective_price(conn, performance_id, int(ticket_class["id"]))
        detail.append(
            {
                "ticket_class_code": ticket_class["code"],
                "name": ticket_class["name"],
                **priced,
                "change_cents": priced["effective_price_cents"] - priced["base_price_cents"],
            }
        )
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "status": performance["status"],
        **{k: house[k] for k in ("capacity", "sold", "held", "available", "occupancy_bp")},
        "classes": detail,
    }


# -------------------------------------------------------------------- reports


def policy_report(conn: sqlite3.Connection, policy_code: str) -> dict[str, Any]:
    """A policy's rules and what its snapshots have done."""
    policy = get_policy(conn, policy_code)
    adjustments = list_adjustments(conn, policy_code=policy_code)
    applied = [a for a in adjustments if a["status"] == "applied"]
    changes = [int(a["change_cents"]) for a in applied]
    return {
        "policy": policy,
        "rules": list_rules(conn, policy_code),
        "adjustments_total": len(adjustments),
        "applied": len(applied),
        "superseded": sum(1 for a in adjustments if a["status"] == "superseded"),
        "reverted": sum(1 for a in adjustments if a["status"] == "reverted"),
        "performances_priced": len({int(a["performance_id"]) for a in applied}),
        "average_change_cents": (sum(changes) // len(changes)) if changes else 0,
        "largest_uplift_cents": max(changes, default=0),
        "largest_discount_cents": min(changes, default=0),
        "adjustments": adjustments,
    }


def yield_report(
    conn: sqlite3.Connection, production_code: str, *, now: str | None = None
) -> dict[str, Any]:
    """Where dynamic pricing stands across a production's run.

    For each open performance: occupancy, the effective price of each
    class against its base, and the remaining uplift still on the
    table — the per-seat change times the seats still available.
    """
    production = productions.get_production(conn, production_code)
    rows = conn.execute(
        "SELECT id FROM performances WHERE production_id = ?"
        " AND status IN ('scheduled', 'on_sale') ORDER BY starts_at, id",
        (int(production["id"]),),
    ).fetchall()
    houses = [performance_pricing(conn, int(row["id"]), now=now) for row in rows]
    remaining_uplift = 0
    priced_classes = 0
    for house in houses:
        for klass in house["classes"]:
            if klass["adjustment_id"] is not None:
                priced_classes += 1
                remaining_uplift += int(klass["change_cents"]) * int(house["available"])
    policies = list_policies(conn, production_code=production_code)
    return {
        "production_code": production["code"],
        "active_policies": [p["code"] for p in policies if p["status"] == "active"],
        "open_performances": len(houses),
        "priced_classes": priced_classes,
        "remaining_uplift_cents": remaining_uplift,
        "performances": houses,
    }
