"""Marketing: campaigns, spend, promo codes, press reviews, ROI.

A **campaign** promotes a production (or the house) over a window
with a budget, walking ``draft -> active -> completed`` (or
``cancelled``). **Spend lines** record what each channel actually
cost — print, outdoor, social, email, radio, partnerships — and may
not push committed spend past the budget while the campaign is live.
**Promo codes** hang off a campaign and/or a production: a percentage
or fixed discount, an optional per-redemption cap, a validity window
and a redemption limit. Redeeming a code against a basket computes
the discount (never more than the basket, never more than the cap),
counts the redemption and attributes the basket revenue to the
campaign, which is what makes return-on-spend computable.

**Press reviews** record outlet, critic, star rating (halves allowed)
and a pull-quote per production; the production's average and the
share of four-star-plus notices are derived, never typed. Reports
cover campaign performance (budget, spend, attributed revenue,
redemptions, cost per redemption, return on spend), promo code
usage, channel spend over a period and review summaries.
"""

from __future__ import annotations

import sqlite3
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
    apply_bp,
    bounded_int,
    clean_code,
    clean_text,
    parse_date,
)
from cuelight.validation import (
    choice as _choice,
)

CAMPAIGN_STATUSES = ("draft", "active", "completed", "cancelled")
CHANNELS = ("print", "outdoor", "social", "email", "radio", "tv", "partnership", "other")
DISCOUNT_KINDS = ("percent", "fixed")


# --------------------------------------------------------------- campaigns


def _campaign_view(conn: sqlite3.Connection, campaign_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT mc.*, pr.code AS production_code,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM marketing_spend ms
                 WHERE ms.campaign_id = mc.id) AS spend_cents,
               (SELECT COUNT(*) FROM promo_redemptions r
                 JOIN promo_codes pc ON pc.id = r.promo_code_id
                 WHERE pc.campaign_id = mc.id) AS redemptions,
               (SELECT COALESCE(SUM(r.basket_cents), 0) FROM promo_redemptions r
                 JOIN promo_codes pc ON pc.id = r.promo_code_id
                 WHERE pc.campaign_id = mc.id) AS attributed_cents,
               (SELECT COALESCE(SUM(r.discount_cents), 0) FROM promo_redemptions r
                 JOIN promo_codes pc ON pc.id = r.promo_code_id
                 WHERE pc.campaign_id = mc.id) AS discount_cents
          FROM marketing_campaigns mc
          LEFT JOIN productions pr ON pr.id = mc.production_id
         WHERE mc.id = ?
        """,
        (campaign_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"marketing campaign #{campaign_id} not found", code="campaign_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    spend = int(result["spend_cents"])
    attributed = int(result["attributed_cents"])
    redemptions = int(result["redemptions"])
    result["budget_remaining_cents"] = int(result["budget_cents"]) - spend
    result["net_cents"] = attributed - int(result["discount_cents"]) - spend
    result["cost_per_redemption_cents"] = spend // redemptions if redemptions else None
    result["return_on_spend"] = round(attributed / spend, 2) if spend else None
    return result


def get_campaign(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one marketing campaign by code, with performance figures."""
    row = conn.execute(
        "SELECT id FROM marketing_campaigns WHERE code = ?",
        (clean_code(code, "campaign code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"marketing campaign {code} not found", code="campaign_not_found")
    return _campaign_view(conn, int(row["id"]))


def add_campaign(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    budget_cents: int,
    starts_on: str,
    ends_on: str,
    production_code: str | None = None,
    objective: str = "",
) -> dict[str, Any]:
    """Create a draft marketing campaign."""
    campaign_code = clean_code(code, "campaign code")
    bounded_int(budget_cents, "budget", minimum=0, maximum=10_000_000_000)
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on is before starts_on", code="bad_date_range")
    with mutate(conn):
        production_id = (
            int(productions.get_production(conn, production_code)["id"])
            if production_code is not None
            else None
        )
        clash = conn.execute(
            "SELECT id FROM marketing_campaigns WHERE code = ?", (campaign_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"marketing campaign {campaign_code} already exists", code="campaign_exists"
            )
        cursor = conn.execute(
            "INSERT INTO marketing_campaigns (code, title, production_id, budget_cents,"
            " starts_on, ends_on, objective) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                campaign_code,
                clean_text(title, "title"),
                production_id,
                budget_cents,
                starts.isoformat(),
                ends.isoformat(),
                clean_text(objective, "objective", max_length=1000, allow_empty=True),
            ),
        )
        campaign_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "marketing.campaign_add",
            "marketing_campaign",
            campaign_id,
            {"code": campaign_code},
        )
    return _campaign_view(conn, campaign_id)


def set_campaign_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a campaign draft -> active -> completed, or cancel it."""
    _choice(status, CAMPAIGN_STATUSES, "status")
    with mutate(conn):
        campaign = get_campaign(conn, code)
        allowed: dict[str, tuple[str, ...]] = {
            "draft": ("active", "cancelled"),
            "active": ("completed", "cancelled"),
            "completed": (),
            "cancelled": (),
        }
        if status not in allowed[str(campaign["status"])]:
            raise StateError(
                f"campaign {code} is {campaign['status']}; cannot become {status}",
                code="bad_transition",
            )
        conn.execute(
            "UPDATE marketing_campaigns SET status = ? WHERE id = ?",
            (status, int(campaign["id"])),
        )
        audit.record(
            conn,
            actor,
            "marketing.campaign_status",
            "marketing_campaign",
            int(campaign["id"]),
            {"from": campaign["status"], "to": status},
        )
    return _campaign_view(conn, int(campaign["id"]))


def list_campaigns(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List marketing campaigns, optionally filtered by status."""
    params: list[Any] = []
    where = ""
    if status is not None:
        where = "WHERE status = ?"
        params.append(_choice(status, CAMPAIGN_STATUSES, "status"))
    rows = conn.execute(
        f"SELECT id FROM marketing_campaigns {where} ORDER BY starts_on, code", params
    ).fetchall()
    return [_campaign_view(conn, int(row["id"])) for row in rows]


def add_spend(
    conn: sqlite3.Connection,
    actor: str,
    campaign_code: str,
    *,
    channel: str,
    amount_cents: int,
    spent_on: str,
    description: str = "",
    supplier: str = "",
) -> dict[str, Any]:
    """Record channel spend; live campaigns may not overspend budget."""
    _choice(channel, CHANNELS, "channel")
    bounded_int(amount_cents, "amount", minimum=1, maximum=10_000_000_000)
    day = parse_date(spent_on, "spent_on")
    with mutate(conn):
        campaign = get_campaign(conn, campaign_code)
        if campaign["status"] in ("completed", "cancelled"):
            raise StateError(
                f"campaign {campaign_code} is {campaign['status']}; spend is closed",
                code="campaign_closed",
            )
        if amount_cents > int(campaign["budget_remaining_cents"]):
            raise ConflictError("spend exceeds the remaining campaign budget", code="over_budget")
        cursor = conn.execute(
            "INSERT INTO marketing_spend (campaign_id, channel, amount_cents, spent_on,"
            " description, supplier) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(campaign["id"]),
                channel,
                amount_cents,
                day.isoformat(),
                clean_text(description, "description", max_length=500, allow_empty=True),
                clean_text(supplier, "supplier", max_length=200, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "marketing.spend_add",
            "marketing_campaign",
            int(campaign["id"]),
            {"spend_id": int(cursor.lastrowid or 0), "channel": channel},
        )
    return _campaign_view(conn, int(campaign["id"]))


def list_spend(conn: sqlite3.Connection, campaign_code: str) -> list[dict[str, Any]]:
    """List a campaign's spend lines in date order."""
    campaign = get_campaign(conn, campaign_code)
    rows = conn.execute(
        "SELECT * FROM marketing_spend WHERE campaign_id = ? ORDER BY spent_on, id",
        (int(campaign["id"]),),
    ).fetchall()
    return rows_list(rows)


# -------------------------------------------------------------- promo codes


def _promo_view(conn: sqlite3.Connection, promo_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT pc.*, mc.code AS campaign_code, pr.code AS production_code,
               (SELECT COUNT(*) FROM promo_redemptions r
                 WHERE r.promo_code_id = pc.id) AS redemptions,
               (SELECT COALESCE(SUM(r.basket_cents), 0) FROM promo_redemptions r
                 WHERE r.promo_code_id = pc.id) AS basket_cents,
               (SELECT COALESCE(SUM(r.discount_cents), 0) FROM promo_redemptions r
                 WHERE r.promo_code_id = pc.id) AS discount_total_cents
          FROM promo_codes pc
          LEFT JOIN marketing_campaigns mc ON mc.id = pc.campaign_id
          LEFT JOIN productions pr ON pr.id = pc.production_id
         WHERE pc.id = ?
        """,
        (promo_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"promo code #{promo_id} not found", code="promo_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    limit = result["max_redemptions"]
    result["redemptions_remaining"] = (
        max(0, int(limit) - int(result["redemptions"])) if limit is not None else None
    )
    return result


def get_promo(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one promo code with usage figures."""
    row = conn.execute(
        "SELECT id FROM promo_codes WHERE code = ?", (clean_code(code, "promo code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"promo code {code} not found", code="promo_not_found")
    return _promo_view(conn, int(row["id"]))


def add_promo(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    discount_kind: str,
    discount_bp: int = 0,
    discount_cents: int = 0,
    cap_cents: int | None = None,
    campaign_code: str | None = None,
    production_code: str | None = None,
    valid_from: str | None = None,
    valid_until: str | None = None,
    max_redemptions: int | None = None,
    min_basket_cents: int = 0,
) -> dict[str, Any]:
    """Create a promo code: percentage or fixed, capped, windowed."""
    _choice(discount_kind, DISCOUNT_KINDS, "discount_kind")
    promo_code = clean_code(code, "promo code")
    if discount_kind == "percent":
        bounded_int(discount_bp, "discount", minimum=1, maximum=10_000)
    else:
        bounded_int(discount_cents, "discount", minimum=1, maximum=10_000_000_000)
    if cap_cents is not None:
        bounded_int(cap_cents, "cap", minimum=1, maximum=10_000_000_000)
    if max_redemptions is not None:
        bounded_int(max_redemptions, "max_redemptions", minimum=1, maximum=10_000_000)
    bounded_int(min_basket_cents, "minimum basket", minimum=0, maximum=10_000_000_000)
    starts = parse_date(valid_from, "valid_from") if valid_from else None
    ends = parse_date(valid_until, "valid_until") if valid_until else None
    if starts and ends and ends < starts:
        raise ValidationError("valid_until is before valid_from", code="bad_date_range")
    with mutate(conn):
        campaign_id = (
            int(get_campaign(conn, campaign_code)["id"]) if campaign_code is not None else None
        )
        production_id = (
            int(productions.get_production(conn, production_code)["id"])
            if production_code is not None
            else None
        )
        clash = conn.execute("SELECT id FROM promo_codes WHERE code = ?", (promo_code,)).fetchone()
        if clash is not None:
            raise ConflictError(f"promo code {promo_code} already exists", code="promo_exists")
        cursor = conn.execute(
            "INSERT INTO promo_codes (code, campaign_id, production_id, discount_kind,"
            " discount_bp, discount_cents, cap_cents, valid_from, valid_until,"
            " max_redemptions, min_basket_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                promo_code,
                campaign_id,
                production_id,
                discount_kind,
                discount_bp if discount_kind == "percent" else 0,
                discount_cents if discount_kind == "fixed" else 0,
                cap_cents,
                starts.isoformat() if starts else None,
                ends.isoformat() if ends else None,
                max_redemptions,
                min_basket_cents,
            ),
        )
        promo_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "marketing.promo_add", "promo_code", promo_id, {"code": promo_code}
        )
    return _promo_view(conn, promo_id)


def set_promo_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Activate or retire a promo code."""
    _choice(status, ("active", "retired"), "status")
    with mutate(conn):
        promo = get_promo(conn, code)
        conn.execute("UPDATE promo_codes SET status = ? WHERE id = ?", (status, int(promo["id"])))
        audit.record(
            conn,
            actor,
            "marketing.promo_status",
            "promo_code",
            int(promo["id"]),
            {"status": status},
        )
    return _promo_view(conn, int(promo["id"]))


def quote_discount(promo: dict[str, Any], basket_cents: int) -> int:
    """Discount a promo gives on a basket: kind, cap, basket floor."""
    if promo["discount_kind"] == "percent":
        discount = apply_bp(basket_cents, int(promo["discount_bp"]))
    else:
        discount = int(promo["discount_cents"])
    if promo["cap_cents"] is not None:
        discount = min(discount, int(promo["cap_cents"]))
    return min(discount, basket_cents)


def redeem_promo(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    basket_cents: int,
    redeemed_on: str,
    production_code: str | None = None,
    order_reference: str = "",
) -> dict[str, Any]:
    """Redeem a promo code against a basket, attributing the revenue."""
    bounded_int(basket_cents, "basket", minimum=1, maximum=10_000_000_000)
    day = parse_date(redeemed_on, "redeemed_on")
    with mutate(conn):
        promo = get_promo(conn, code)
        if promo["status"] != "active":
            raise StateError(f"promo code {code} is retired", code="promo_retired")
        if promo["valid_from"] and day.isoformat() < str(promo["valid_from"]):
            raise StateError(f"promo code {code} is not valid yet", code="promo_not_started")
        if promo["valid_until"] and day.isoformat() > str(promo["valid_until"]):
            raise StateError(f"promo code {code} has expired", code="promo_expired")
        if basket_cents < int(promo["min_basket_cents"]):
            raise ConflictError("basket is below the promo minimum", code="basket_too_small")
        if (
            promo["production_code"] is not None
            and production_code is not None
            and clean_code(production_code, "production code") != promo["production_code"]
        ):
            raise ConflictError(
                f"promo code {code} only applies to {promo['production_code']}",
                code="promo_wrong_production",
            )
        if promo["max_redemptions"] is not None and int(promo["redemptions"]) >= int(
            promo["max_redemptions"]
        ):
            raise ConflictError(
                f"promo code {code} has reached its redemption limit",
                code="promo_exhausted",
            )
        discount = quote_discount(promo, basket_cents)
        cursor = conn.execute(
            "INSERT INTO promo_redemptions (promo_code_id, redeemed_on, basket_cents,"
            " discount_cents, order_reference) VALUES (?, ?, ?, ?, ?)",
            (
                int(promo["id"]),
                day.isoformat(),
                basket_cents,
                discount,
                clean_text(order_reference, "order_reference", max_length=100, allow_empty=True),
            ),
        )
        redemption_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "marketing.promo_redeem",
            "promo_code",
            int(promo["id"]),
            {"discount_cents": discount, "basket_cents": basket_cents},
        )
    result = _promo_view(conn, int(promo["id"]))
    result["redemption_id"] = redemption_id
    result["discount_cents"] = discount
    result["payable_cents"] = basket_cents - discount
    return result


def list_promos(
    conn: sqlite3.Connection, *, campaign_code: str | None = None
) -> list[dict[str, Any]]:
    """List promo codes by attributed basket value."""
    params: list[Any] = []
    where = ""
    if campaign_code is not None:
        where = "WHERE campaign_id = ?"
        params.append(int(get_campaign(conn, campaign_code)["id"]))
    rows = conn.execute(f"SELECT id FROM promo_codes {where}", params).fetchall()
    promos = [_promo_view(conn, int(row["id"])) for row in rows]
    promos.sort(key=lambda p: (-int(p["basket_cents"]), str(p["code"])))
    return promos


# ------------------------------------------------------------------ reviews


def _review_view(conn: sqlite3.Connection, review_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, pr.code AS production_code
          FROM press_reviews r
          JOIN productions pr ON pr.id = r.production_id
         WHERE r.id = ?
        """,
        (review_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"review #{review_id} not found", code="review_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["stars"] = int(result["stars_x2"]) / 2
    return result


def add_review(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    outlet: str,
    stars: float,
    published_on: str,
    critic: str = "",
    quote: str = "",
    url: str = "",
) -> dict[str, Any]:
    """Record a press review; stars in halves from 0 to 5."""
    stars_x2 = round(stars * 2)
    if stars < 0 or stars > 5 or abs(stars * 2 - stars_x2) > 1e-9:
        raise ValidationError("stars must be between 0 and 5 in half steps", code="bad_stars")
    day = parse_date(published_on, "published_on")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        cursor = conn.execute(
            "INSERT INTO press_reviews (production_id, outlet, critic, stars_x2,"
            " published_on, quote, url) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(production["id"]),
                clean_text(outlet, "outlet"),
                clean_text(critic, "critic", allow_empty=True),
                stars_x2,
                day.isoformat(),
                clean_text(quote, "quote", max_length=1000, allow_empty=True),
                clean_text(url, "url", max_length=500, allow_empty=True),
            ),
        )
        review_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "marketing.review_add",
            "press_review",
            review_id,
            {"production": production_code, "stars": stars},
        )
    return _review_view(conn, review_id)


def list_reviews(
    conn: sqlite3.Connection, *, production_code: str | None = None
) -> list[dict[str, Any]]:
    """List press reviews, best first."""
    params: list[Any] = []
    where = ""
    if production_code is not None:
        where = "WHERE production_id = ?"
        params.append(int(productions.get_production(conn, production_code)["id"]))
    rows = conn.execute(
        f"SELECT id FROM press_reviews {where}" " ORDER BY stars_x2 DESC, published_on DESC, id",
        params,
    ).fetchall()
    return [_review_view(conn, int(row["id"])) for row in rows]


def review_summary(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Average stars and four-star share for one production."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT COUNT(*) AS reviews, COALESCE(SUM(stars_x2), 0) AS stars_x2_total,"
        " COALESCE(SUM(CASE WHEN stars_x2 >= 8 THEN 1 ELSE 0 END), 0) AS four_plus"
        " FROM press_reviews WHERE production_id = ?",
        (int(production["id"]),),
    ).fetchone()
    reviews = int(row["reviews"])
    return {
        "production_code": production["code"],
        "reviews": reviews,
        "average_stars": round(int(row["stars_x2_total"]) / 2 / reviews, 2) if reviews else None,
        "four_star_plus": int(row["four_plus"]),
        "four_star_percent": round(100.0 * int(row["four_plus"]) / reviews, 1) if reviews else None,
    }


# ----------------------------------------------------------------- reports


def channel_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Marketing spend by channel over a period."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until must not be before since", code="bad_window")
    rows = conn.execute(
        "SELECT channel, COUNT(*) AS lines, SUM(amount_cents) AS spend_cents"
        " FROM marketing_spend WHERE spent_on BETWEEN ? AND ?"
        " GROUP BY channel ORDER BY spend_cents DESC, channel",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    channels = rows_list(rows)
    total = sum(int(c["spend_cents"]) for c in channels)
    for channel in channels:
        channel["share_percent"] = (
            round(100.0 * int(channel["spend_cents"]) / total, 1) if total else 0.0
        )
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "channels": channels,
        "total_spend_cents": total,
    }


def performance_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Every campaign's spend against attributed revenue, best net first."""
    campaigns = list_campaigns(conn)
    campaigns.sort(key=lambda c: -int(c["net_cents"]))
    return {
        "campaigns": campaigns,
        "total_spend_cents": sum(int(c["spend_cents"]) for c in campaigns),
        "total_attributed_cents": sum(int(c["attributed_cents"]) for c in campaigns),
        "total_net_cents": sum(int(c["net_cents"]) for c in campaigns),
    }
