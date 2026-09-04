"""Subscriptions, flex passes and memberships.

Houses sell commitment: a flex pass is a bundle of ticket credits, a
fixed series is credits tied to one season, and a membership trades a
fee for a standing discount (and sometimes credits too). The rules
that keep the liability honest:

* A **plan** fixes price, credits, member discount, a per-performance
  seat cap, a validity window and optionally the season it belongs
  to. Retired plans keep their subscribers but take no new ones.
* A **subscriber** snapshots the plan's credits at purchase; the
  subscription window is the plan window clipped to start no earlier
  than the purchase date. One active subscription per email per plan.
* **Redemption** spends credits on a performance: the subscriber must
  be active, the performance must fall inside the subscription window
  and (for season plans) belong to a production of that season, the
  per-performance cap must hold across all live redemptions, and
  enough credits must remain. Cancelling a redemption before the
  performance returns the credits; after curtain it is a no-show and
  the credits stay spent.
* **Renewal** extends the window by the plan's validity length from
  the later of the current end and the renewal date, tops credits back
  up by the plan amount, and records the fee. Cancelled subscriptions
  cannot renew; suspended ones must be reinstated first.
* Reports surface the outstanding credit liability (credits sold but
  not yet redeemed), redemption rate and subscriptions expiring soon,
  because unredeemed credits are money the house still owes in seats.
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
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

PLAN_KINDS = ("flex_pass", "fixed_series", "membership")
PLAN_STATUSES = ("active", "retired")
SUBSCRIBER_STATUSES = ("active", "suspended", "expired", "cancelled")
REDEMPTION_STATUSES = ("redeemed", "cancelled", "attended", "no_show")


# ------------------------------------------------------------------- plans


def _plan_view(conn: sqlite3.Connection, plan_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pl.*, s.code AS season_code,"
        " (SELECT COUNT(*) FROM subscribers sb WHERE sb.plan_id = pl.id"
        "   AND sb.status = 'active') AS active_subscribers"
        " FROM subscription_plans pl LEFT JOIN seasons s ON s.id = pl.season_id"
        " WHERE pl.id = ?",
        (plan_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"subscription plan {plan_id} not found", code="plan_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_plan(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a plan by code."""
    row = conn.execute(
        "SELECT id FROM subscription_plans WHERE code = ?",
        (clean_code(code, "plan code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"subscription plan {code} not found", code="plan_not_found")
    return _plan_view(conn, int(row["id"]))


def add_plan(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    price_cents: int,
    valid_from: str,
    valid_to: str,
    season_code: str | None = None,
    credits: int = 0,
    discount_bp: int = 0,
    max_per_performance: int = 0,
    transferable: bool = False,
) -> dict[str, Any]:
    """Define a subscription plan."""
    _choice(kind, PLAN_KINDS, "kind")
    plan_code = clean_code(code, "plan code")
    start = parse_date(valid_from, "valid_from")
    end = parse_date(valid_to, "valid_to")
    if end < start:
        raise ValidationError("valid_to must not precede valid_from", code="bad_date_range")
    bounded_int(price_cents, "price", minimum=0, maximum=100_000_000)
    bounded_int(credits, "credits", minimum=0, maximum=10_000)
    bounded_int(discount_bp, "discount_bp", minimum=0, maximum=10_000)
    bounded_int(max_per_performance, "max_per_performance", minimum=0, maximum=1_000)
    if kind != "membership" and credits == 0:
        raise ValidationError(f"a {kind} plan needs ticket credits", code="plan_no_credits")
    if kind == "membership" and discount_bp == 0 and credits == 0:
        raise ValidationError("a membership needs a discount or credits", code="plan_no_benefit")
    if kind == "fixed_series" and season_code is None:
        raise ValidationError("a fixed series belongs to a season", code="plan_no_season")
    season_id: int | None = None
    with mutate(conn):
        if season_code is not None:
            season_id = int(productions.get_season(conn, season_code)["id"])
        if conn.execute(
            "SELECT id FROM subscription_plans WHERE code = ?", (plan_code,)
        ).fetchone():
            raise ConflictError(f"plan {plan_code} already exists", code="plan_exists")
        cursor = conn.execute(
            "INSERT INTO subscription_plans (code, name, kind, season_id, price_cents,"
            " credits, discount_bp, max_per_performance, valid_from, valid_to,"
            " transferable) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_code,
                clean_text(name, "name", max_length=120),
                kind,
                season_id,
                price_cents,
                credits,
                discount_bp,
                max_per_performance,
                start.isoformat(),
                end.isoformat(),
                1 if transferable else 0,
            ),
        )
        plan_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "plan.add",
            "subscription_plan",
            plan_id,
            {"code": plan_code, "kind": kind, "credits": credits},
        )
    return _plan_view(conn, plan_id)


def set_plan_status(conn: sqlite3.Connection, actor: str, code: str, status: str) -> dict[str, Any]:
    """Retire or reactivate a plan; subscribers are unaffected."""
    _choice(status, PLAN_STATUSES, "status")
    with mutate(conn):
        plan = get_plan(conn, code)
        if plan["status"] == status:
            raise StateError(f"plan {plan['code']} is already {status}", code="plan_state")
        conn.execute("UPDATE subscription_plans SET status = ? WHERE id = ?", (status, plan["id"]))
        audit.record(
            conn,
            actor,
            "plan.status",
            "subscription_plan",
            int(plan["id"]),
            {"from": plan["status"], "to": status},
        )
    return _plan_view(conn, int(plan["id"]))


def list_plans(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List plans with active subscriber counts."""
    clauses = ""
    params: list[Any] = []
    if status is not None:
        _choice(status, PLAN_STATUSES, "status")
        clauses = "WHERE pl.status = ?"
        params.append(status)
    rows = conn.execute(
        "SELECT pl.id FROM subscription_plans pl " f"{clauses} ORDER BY pl.code",
        params,
    ).fetchall()
    return [_plan_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------- subscribers


def _subscriber_view(conn: sqlite3.Connection, subscriber_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT sb.*, pl.code AS plan_code, pl.kind AS plan_kind,"
        " pl.discount_bp, pl.max_per_performance, pl.season_id AS plan_season_id,"
        " pl.valid_from AS plan_valid_from, pl.valid_to AS plan_valid_to,"
        " pl.price_cents AS plan_price_cents, pl.credits AS plan_credits"
        " FROM subscribers sb JOIN subscription_plans pl ON pl.id = sb.plan_id"
        " WHERE sb.id = ?",
        (subscriber_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"subscriber {subscriber_id} not found", code="subscriber_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["credits_remaining"] = int(result["credits_total"]) - int(result["credits_used"])
    return result


def get_subscriber(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a subscriber by code, with credits remaining."""
    row = conn.execute(
        "SELECT id FROM subscribers WHERE code = ?",
        (clean_code(code, "subscriber code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"subscriber {code} not found", code="subscriber_not_found")
    return _subscriber_view(conn, int(row["id"]))


def subscribe(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plan_code: str,
    name: str,
    email: str,
    starts_on: str,
) -> dict[str, Any]:
    """Sell a plan to a patron, snapshotting its credits.

    The window runs from the later of the plan start and the purchase
    date to the plan end; buying after the plan window has closed is
    refused, as is a second active subscription for the same email on
    the same plan.
    """
    subscriber_code = clean_code(code, "subscriber code")
    clean_mail = clean_email(email)
    start = parse_date(starts_on, "starts_on")
    with mutate(conn):
        plan = get_plan(conn, plan_code)
        if plan["status"] != "active":
            raise StateError(f"plan {plan['code']} is retired", code="plan_retired")
        plan_end = parse_date(str(plan["valid_to"]))
        if start > plan_end:
            raise StateError(
                f"plan {plan['code']} stopped being valid on {plan['valid_to']}",
                code="plan_window_closed",
            )
        window_start = max(start, parse_date(str(plan["valid_from"])))
        if conn.execute("SELECT id FROM subscribers WHERE code = ?", (subscriber_code,)).fetchone():
            raise ConflictError(
                f"subscriber {subscriber_code} already exists", code="subscriber_exists"
            )
        clash = conn.execute(
            "SELECT id FROM subscribers WHERE plan_id = ? AND email = ?" " AND status = 'active'",
            (plan["id"], clean_mail),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{clean_mail} already holds an active {plan['code']} subscription",
                code="subscriber_duplicate",
            )
        cursor = conn.execute(
            "INSERT INTO subscribers (code, plan_id, name, email, starts_on, ends_on,"
            " credits_total, paid_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                subscriber_code,
                plan["id"],
                clean_text(name, "name", max_length=120),
                clean_mail,
                window_start.isoformat(),
                plan_end.isoformat(),
                plan["credits"],
                plan["price_cents"],
            ),
        )
        subscriber_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "subscriber.add",
            "subscriber",
            subscriber_id,
            {"code": subscriber_code, "plan": plan["code"], "email": clean_mail},
        )
    return _subscriber_view(conn, subscriber_id)


def set_subscriber_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Suspend, reinstate, expire or cancel a subscription.

    Cancelled is terminal. Expiring early forfeits remaining credits
    (they stay on the record as the house's released liability).
    """
    _choice(status, SUBSCRIBER_STATUSES, "status")
    with mutate(conn):
        subscriber = get_subscriber(conn, code)
        current = str(subscriber["status"])
        allowed: dict[str, tuple[str, ...]] = {
            "active": ("suspended", "expired", "cancelled"),
            "suspended": ("active", "cancelled"),
            "expired": ("cancelled",),
            "cancelled": (),
        }
        if status not in allowed[current]:
            raise StateError(
                f"subscriber {subscriber['code']} cannot move from {current} to {status}",
                code="subscriber_transition",
            )
        conn.execute(
            "UPDATE subscribers SET status = ? WHERE id = ?",
            (status, subscriber["id"]),
        )
        audit.record(
            conn,
            actor,
            "subscriber.status",
            "subscriber",
            int(subscriber["id"]),
            {"from": current, "to": status},
        )
    return _subscriber_view(conn, int(subscriber["id"]))


def list_subscribers(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List subscribers, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if plan_code is not None:
        plan = get_plan(conn, plan_code)
        clauses.append("plan_id = ?")
        params.append(plan["id"])
    if status is not None:
        _choice(status, SUBSCRIBER_STATUSES, "status")
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM subscribers {where} ORDER BY code", params).fetchall()
    return [_subscriber_view(conn, int(row["id"])) for row in rows]


def member_price_cents(
    conn: sqlite3.Connection, subscriber_code: str, price_cents: int
) -> dict[str, Any]:
    """Quote a member-discounted price for an active subscriber."""
    bounded_int(price_cents, "price", minimum=0, maximum=100_000_000)
    subscriber = get_subscriber(conn, subscriber_code)
    if subscriber["status"] != "active":
        raise StateError(
            f"subscriber {subscriber['code']} is {subscriber['status']}",
            code="subscriber_not_active",
        )
    discount = apply_bp(price_cents, int(subscriber["discount_bp"]))
    return {
        "subscriber_code": subscriber["code"],
        "price_cents": price_cents,
        "discount_bp": subscriber["discount_bp"],
        "discount_cents": discount,
        "member_price_cents": price_cents - discount,
    }


# -------------------------------------------------------------- redemptions


def redeem(
    conn: sqlite3.Connection,
    actor: str,
    *,
    subscriber_code: str,
    performance_id: int,
    seats: int,
    redeemed_at: str,
    order_id: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Spend credits on seats at one performance."""
    bounded_int(seats, "seats", minimum=1, maximum=1_000)
    moment = parse_datetime(redeemed_at, "redeemed_at")
    with mutate(conn):
        subscriber = get_subscriber(conn, subscriber_code)
        if subscriber["status"] != "active":
            raise StateError(
                f"subscriber {subscriber['code']} is {subscriber['status']}",
                code="subscriber_not_active",
            )
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] not in ("scheduled", "on_sale"):
            raise StateError(
                f"performance {performance_id} is {performance['status']};"
                " credits redeem against future performances",
                code="performance_not_bookable",
            )
        curtain_date = str(performance["starts_at"])[:10]
        if not (str(subscriber["starts_on"]) <= curtain_date <= str(subscriber["ends_on"])):
            raise StateError(
                f"performance on {curtain_date} is outside the subscription window"
                f" {subscriber['starts_on']}..{subscriber['ends_on']}",
                code="outside_subscription_window",
            )
        if subscriber["plan_season_id"] is not None:
            production = productions.get_production(conn, str(performance["production_code"]))
            if production["season_id"] != subscriber["plan_season_id"]:
                raise StateError(
                    f"{performance['production_code']} is not in the plan's season",
                    code="wrong_season",
                )
        if seats > int(subscriber["credits_remaining"]):
            raise ConflictError(
                f"subscriber {subscriber['code']} has"
                f" {subscriber['credits_remaining']} credit(s) left, {seats} requested",
                code="insufficient_credits",
            )
        cap = int(subscriber["max_per_performance"])
        if cap:
            already = conn.execute(
                "SELECT COALESCE(SUM(seats), 0) AS n FROM credit_redemptions"
                " WHERE subscriber_id = ? AND performance_id = ?"
                " AND status = 'redeemed'",
                (subscriber["id"], performance_id),
            ).fetchone()["n"]
            if int(already) + seats > cap:
                raise ConflictError(
                    f"plan allows at most {cap} seat(s) per performance;"
                    f" {already} already redeemed",
                    code="per_performance_cap",
                )
        if order_id is not None:
            order = conn.execute(
                "SELECT performance_id FROM orders WHERE id = ?", (order_id,)
            ).fetchone()
            if order is None:
                raise NotFoundError(f"order {order_id} not found", code="order_not_found")
            if int(order["performance_id"]) != performance_id:
                raise ConflictError(
                    f"order {order_id} is for a different performance",
                    code="order_performance_mismatch",
                )
        cursor = conn.execute(
            "INSERT INTO credit_redemptions (subscriber_id, performance_id, order_id,"
            " seats, redeemed_at, note) VALUES (?, ?, ?, ?, ?, ?)",
            (
                subscriber["id"],
                performance_id,
                order_id,
                seats,
                format_datetime(moment),
                clean_text(note, "note", max_length=300, allow_empty=True),
            ),
        )
        redemption_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE subscribers SET credits_used = credits_used + ? WHERE id = ?",
            (seats, subscriber["id"]),
        )
        audit.record(
            conn,
            actor,
            "subscriber.redeem",
            "credit_redemption",
            redemption_id,
            {
                "subscriber": subscriber["code"],
                "performance": performance_id,
                "seats": seats,
            },
        )
    return _redemption_view(conn, redemption_id)


def _redemption_view(conn: sqlite3.Connection, redemption_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, sb.code AS subscriber_code, pf.starts_at AS curtain,"
        " p.code AS production_code"
        " FROM credit_redemptions r JOIN subscribers sb ON sb.id = r.subscriber_id"
        " JOIN performances pf ON pf.id = r.performance_id"
        " JOIN productions p ON p.id = pf.production_id WHERE r.id = ?",
        (redemption_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"redemption {redemption_id} not found", code="redemption_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def cancel_redemption(
    conn: sqlite3.Connection, actor: str, redemption_id: int, *, now: str
) -> dict[str, Any]:
    """Cancel a redemption before curtain, returning its credits.

    Once the performance has started (or been performed/cancelled by
    the house) the credits are spent: a house-cancelled performance is
    the one exception, returning credits even after the fact.
    """
    moment = parse_datetime(now, "now")
    with mutate(conn):
        redemption = _redemption_view(conn, redemption_id)
        if redemption["status"] != "redeemed":
            raise StateError(
                f"redemption {redemption_id} is {redemption['status']}",
                code="redemption_state",
            )
        performance = boxoffice.get_performance(conn, int(redemption["performance_id"]))
        curtain = parse_datetime(str(performance["starts_at"]))
        if performance["status"] != "cancelled" and moment >= curtain:
            raise StateError(
                "curtain has passed; unredeemed seats are a no-show, not a refund",
                code="redemption_too_late",
            )
        conn.execute(
            "UPDATE credit_redemptions SET status = 'cancelled' WHERE id = ?",
            (redemption_id,),
        )
        conn.execute(
            "UPDATE subscribers SET credits_used = credits_used - ? WHERE id = ?",
            (redemption["seats"], redemption["subscriber_id"]),
        )
        audit.record(
            conn,
            actor,
            "subscriber.redemption_cancel",
            "credit_redemption",
            redemption_id,
            {"seats_returned": redemption["seats"]},
        )
    return _redemption_view(conn, redemption_id)


def list_redemptions(
    conn: sqlite3.Connection,
    *,
    subscriber_code: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """List redemptions, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if subscriber_code is not None:
        subscriber = get_subscriber(conn, subscriber_code)
        clauses.append("r.subscriber_id = ?")
        params.append(subscriber["id"])
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        clauses.append("r.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT r.id FROM credit_redemptions r " f"{where} ORDER BY r.redeemed_at, r.id",
        params,
    ).fetchall()
    return [_redemption_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ renewal


def renew(
    conn: sqlite3.Connection, actor: str, subscriber_code: str, *, renewed_on: str
) -> dict[str, Any]:
    """Renew a subscription for another plan-length term.

    The new window starts where the old one ended (or on the renewal
    date if that is later, so late renewals do not backdate), credits
    top up by the plan amount, and the plan price is charged again.
    Expired subscriptions may renew; cancelled and suspended may not.
    """
    renewed = parse_date(renewed_on, "renewed_on")
    with mutate(conn):
        subscriber = get_subscriber(conn, subscriber_code)
        if subscriber["status"] in ("cancelled", "suspended"):
            raise StateError(
                f"a {subscriber['status']} subscription cannot renew",
                code="subscriber_transition",
            )
        plan_start = parse_date(str(subscriber["plan_valid_from"]))
        plan_end = parse_date(str(subscriber["plan_valid_to"]))
        term_days = (plan_end - plan_start).days
        previous_end = parse_date(str(subscriber["ends_on"]))
        base = max(previous_end, renewed)
        new_end: date = base + timedelta(days=term_days)
        cursor = conn.execute(
            "INSERT INTO subscription_renewals (subscriber_id, renewed_on,"
            " previous_ends_on, new_ends_on, credits_added, amount_cents)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                subscriber["id"],
                renewed.isoformat(),
                previous_end.isoformat(),
                new_end.isoformat(),
                subscriber["plan_credits"],
                subscriber["plan_price_cents"],
            ),
        )
        renewal_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE subscribers SET status = 'active', ends_on = ?,"
            " credits_total = credits_total + ?, paid_cents = paid_cents + ?,"
            " renewals = renewals + 1 WHERE id = ?",
            (
                new_end.isoformat(),
                subscriber["plan_credits"],
                subscriber["plan_price_cents"],
                subscriber["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "subscriber.renew",
            "subscriber",
            int(subscriber["id"]),
            {"renewal": renewal_id, "new_ends_on": new_end.isoformat()},
        )
    return _subscriber_view(conn, int(subscriber["id"]))


def subscription_report(
    conn: sqlite3.Connection, *, as_of: str, expiring_days: int = 30
) -> dict[str, Any]:
    """Credit liability, redemption rate and near-term expiries."""
    today = parse_date(as_of, "as_of")
    bounded_int(expiring_days, "expiring_days", minimum=0, maximum=365)
    plans = list_plans(conn)
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(credits_total), 0) AS total,"
        " COALESCE(SUM(credits_used), 0) AS used,"
        " COALESCE(SUM(paid_cents), 0) AS paid FROM subscribers GROUP BY status"
    ).fetchall()
    by_status = {str(row["status"]): dict(row) for row in rows}
    active = by_status.get("active", {"n": 0, "total": 0, "used": 0, "paid": 0})
    credits_total = sum(int(row["total"]) for row in by_status.values())
    credits_used = sum(int(row["used"]) for row in by_status.values())
    horizon = (today + timedelta(days=expiring_days)).isoformat()
    expiring = conn.execute(
        "SELECT sb.code, sb.ends_on, pl.code AS plan_code,"
        " sb.credits_total - sb.credits_used AS credits_remaining"
        " FROM subscribers sb JOIN subscription_plans pl ON pl.id = sb.plan_id"
        " WHERE sb.status = 'active' AND sb.ends_on BETWEEN ? AND ?"
        " ORDER BY sb.ends_on",
        (today.isoformat(), horizon),
    ).fetchall()
    return {
        "as_of": today.isoformat(),
        "plans": len(plans),
        "active_subscribers": int(active["n"]),
        "credits_sold": credits_total,
        "credits_redeemed": credits_used,
        "credits_outstanding": int(active["total"]) - int(active["used"]),
        "redemption_rate_bp": (credits_used * 10_000 // credits_total if credits_total else 0),
        "revenue_cents": sum(int(row["paid"]) for row in by_status.values()),
        "expiring": rows_list(expiring),
    }
