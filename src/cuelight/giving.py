"""Fundraising: donors, campaigns, donations, pledges, sponsorships.

The development office runs on five records. A **donor** (individual,
household, company, trust or foundation) accumulates lifetime giving
and a recognition tier derived from it — supporter, friend, patron,
benefactor, founder. A **campaign** has a target and a window and
walks ``draft -> open -> closed`` (or ``cancelled``); only open
campaigns accept money. A **donation** lands against a donor and
optionally a campaign or production, may be anonymous, and may carry
a tax-reclaim declaration (gift aid) whose reclaim is computed at a
basis-point rate and totalled per period for the claim. Refunded
donations leave every total.

A **pledge** promises a total in equal instalments — monthly or
quarterly from a start date, remainder cents loaded onto the first
instalment — with a computed schedule; payments are capped at the
pledged total, arrears are derived against an explicit ``as_of``
date, and a cancelled pledge keeps what was paid. A **sponsorship**
ties a donor to a production for an agreed sum with named benefits,
walking ``proposed -> agreed -> active -> fulfilled``; fulfilment
needs payment in full. Reports cover campaign progress against
target, donor tiers, pledge arrears, the reclaim claim for a period
and top donors.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date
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
    clean_email,
    clean_text,
    parse_date,
)
from cuelight.validation import (
    choice as _choice,
)

DONOR_KINDS = ("individual", "household", "company", "trust", "foundation")
CAMPAIGN_STATUSES = ("draft", "open", "closed", "cancelled")
DONATION_METHODS = ("card", "transfer", "cheque", "cash", "direct_debit")
FREQUENCIES = ("monthly", "quarterly", "annual")
SPONSORSHIP_STATUSES = ("proposed", "agreed", "active", "fulfilled", "cancelled")
# (threshold cents, tier name), highest first.
TIERS: tuple[tuple[int, str], ...] = (
    (1_000_000, "founder"),
    (250_000, "benefactor"),
    (50_000, "patron"),
    (10_000, "friend"),
    (0, "supporter"),
)
DEFAULT_RECLAIM_BP = 2500


def tier_for(lifetime_cents: int) -> str:
    """Recognition tier for a lifetime giving total."""
    for threshold, name in TIERS:
        if lifetime_cents >= threshold:
            return name
    return "supporter"  # pragma: no cover - thresholds end at zero


def _add_months(day: date, months: int) -> date:
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


# ------------------------------------------------------------------ donors


def _donor_view(conn: sqlite3.Connection, donor_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT d.*,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM donations dn
                 WHERE dn.donor_id = d.id AND dn.status = 'received')
                   AS donations_cents,
               (SELECT COUNT(*) FROM donations dn
                 WHERE dn.donor_id = d.id AND dn.status = 'received')
                   AS donation_count,
               (SELECT COALESCE(SUM(pp.amount_cents), 0) FROM pledge_payments pp
                 JOIN pledges p ON p.id = pp.pledge_id
                 WHERE p.donor_id = d.id) AS pledge_paid_cents,
               (SELECT COALESCE(SUM(sp.amount_cents), 0)
                  FROM sponsorship_payments sp
                  JOIN sponsorships s ON s.id = sp.sponsorship_id
                 WHERE s.donor_id = d.id) AS sponsorship_paid_cents,
               (SELECT MAX(dn.given_on) FROM donations dn
                 WHERE dn.donor_id = d.id AND dn.status = 'received')
                   AS last_gift_on
          FROM donors d WHERE d.id = ?
        """,
        (donor_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"donor #{donor_id} not found", code="donor_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    lifetime = (
        int(result["donations_cents"])
        + int(result["pledge_paid_cents"])
        + int(result["sponsorship_paid_cents"])
    )
    result["lifetime_cents"] = lifetime
    result["tier"] = tier_for(lifetime)
    return result


def get_donor(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one donor by code, with lifetime giving and tier."""
    row = conn.execute(
        "SELECT id FROM donors WHERE code = ?", (clean_code(code, "donor code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"donor {code} not found", code="donor_not_found")
    return _donor_view(conn, int(row["id"]))


def add_donor(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "individual",
    email: str = "",
    anonymous_default: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Register a donor."""
    _choice(kind, DONOR_KINDS, "kind")
    donor_code = clean_code(code, "donor code")
    with mutate(conn):
        clash = conn.execute("SELECT id FROM donors WHERE code = ?", (donor_code,)).fetchone()
        if clash is not None:
            raise ConflictError(f"donor {donor_code} already exists", code="donor_exists")
        cursor = conn.execute(
            "INSERT INTO donors (code, name, kind, email, anonymous_default, notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                donor_code,
                clean_text(name, "name"),
                kind,
                clean_email(email) if email.strip() else "",
                1 if anonymous_default else 0,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        donor_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "giving.donor_add", "donor", donor_id, {"code": donor_code})
    return _donor_view(conn, donor_id)


def list_donors(
    conn: sqlite3.Connection, *, kind: str | None = None, tier: str | None = None
) -> list[dict[str, Any]]:
    """List donors by lifetime giving, optionally filtered."""
    params: list[Any] = []
    where = ""
    if kind is not None:
        where = "WHERE kind = ?"
        params.append(_choice(kind, DONOR_KINDS, "kind"))
    rows = conn.execute(f"SELECT id FROM donors {where}", params).fetchall()
    donors = [_donor_view(conn, int(row["id"])) for row in rows]
    if tier is not None:
        _choice(tier, tuple(name for _t, name in TIERS), "tier")
        donors = [d for d in donors if d["tier"] == tier]
    donors.sort(key=lambda d: (-int(d["lifetime_cents"]), str(d["code"])))
    return donors


# --------------------------------------------------------------- campaigns


def _campaign_view(conn: sqlite3.Connection, campaign_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM donations dn
                 WHERE dn.campaign_id = c.id AND dn.status = 'received')
                   AS donated_cents,
               (SELECT COUNT(*) FROM donations dn
                 WHERE dn.campaign_id = c.id AND dn.status = 'received')
                   AS donation_count,
               (SELECT COALESCE(SUM(pp.amount_cents), 0) FROM pledge_payments pp
                 JOIN pledges p ON p.id = pp.pledge_id
                 WHERE p.campaign_id = c.id) AS pledge_paid_cents,
               (SELECT COALESCE(SUM(p.total_cents), 0) FROM pledges p
                 WHERE p.campaign_id = c.id AND p.status = 'active')
                   AS pledged_cents
          FROM giving_campaigns c WHERE c.id = ?
        """,
        (campaign_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"campaign #{campaign_id} not found", code="campaign_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    raised = int(result["donated_cents"]) + int(result["pledge_paid_cents"])
    result["raised_cents"] = raised
    target = int(result["target_cents"])
    result["percent_of_target"] = round(100.0 * raised / target, 1) if target else 0.0
    result["remaining_cents"] = max(0, target - raised)
    return result


def get_campaign(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one campaign by code, with progress against target."""
    row = conn.execute(
        "SELECT id FROM giving_campaigns WHERE code = ?",
        (clean_code(code, "campaign code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"campaign {code} not found", code="campaign_not_found")
    return _campaign_view(conn, int(row["id"]))


def add_campaign(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    target_cents: int,
    starts_on: str,
    ends_on: str,
    production_code: str | None = None,
    description: str = "",
) -> dict[str, Any]:
    """Create a draft fundraising campaign."""
    campaign_code = clean_code(code, "campaign code")
    bounded_int(target_cents, "target", minimum=1, maximum=10_000_000_000)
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
            "SELECT id FROM giving_campaigns WHERE code = ?", (campaign_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(f"campaign {campaign_code} already exists", code="campaign_exists")
        cursor = conn.execute(
            "INSERT INTO giving_campaigns (code, title, production_id, target_cents,"
            " starts_on, ends_on, description) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                campaign_code,
                clean_text(title, "title"),
                production_id,
                target_cents,
                starts.isoformat(),
                ends.isoformat(),
                clean_text(description, "description", max_length=1000, allow_empty=True),
            ),
        )
        campaign_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "giving.campaign_add", "campaign", campaign_id, {"code": campaign_code}
        )
    return _campaign_view(conn, campaign_id)


def set_campaign_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a campaign draft -> open -> closed, or cancel it."""
    _choice(status, CAMPAIGN_STATUSES, "status")
    with mutate(conn):
        campaign = get_campaign(conn, code)
        allowed: dict[str, tuple[str, ...]] = {
            "draft": ("open", "cancelled"),
            "open": ("closed", "cancelled"),
            "closed": (),
            "cancelled": (),
        }
        if status not in allowed[str(campaign["status"])]:
            raise StateError(
                f"campaign {code} is {campaign['status']}; cannot become {status}",
                code="bad_transition",
            )
        conn.execute(
            "UPDATE giving_campaigns SET status = ? WHERE id = ?",
            (status, int(campaign["id"])),
        )
        audit.record(
            conn,
            actor,
            "giving.campaign_status",
            "campaign",
            int(campaign["id"]),
            {"from": campaign["status"], "to": status},
        )
    return _campaign_view(conn, int(campaign["id"]))


def list_campaigns(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List campaigns, optionally filtered by status."""
    params: list[Any] = []
    where = ""
    if status is not None:
        where = "WHERE status = ?"
        params.append(_choice(status, CAMPAIGN_STATUSES, "status"))
    rows = conn.execute(
        f"SELECT id FROM giving_campaigns {where} ORDER BY starts_on, code", params
    ).fetchall()
    return [_campaign_view(conn, int(row["id"])) for row in rows]


def _open_campaign(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    campaign = get_campaign(conn, code)
    if campaign["status"] != "open":
        raise StateError(
            f"campaign {code} is {campaign['status']}; it accepts no money",
            code="campaign_not_open",
        )
    return campaign


# --------------------------------------------------------------- donations


def _donation_view(conn: sqlite3.Connection, donation_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT dn.*, d.code AS donor_code, c.code AS campaign_code,
               pr.code AS production_code
          FROM donations dn
          JOIN donors d ON d.id = dn.donor_id
          LEFT JOIN giving_campaigns c ON c.id = dn.campaign_id
          LEFT JOIN productions pr ON pr.id = dn.production_id
         WHERE dn.id = ?
        """,
        (donation_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"donation #{donation_id} not found", code="donation_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["reclaim_cents"] = (
        apply_bp(int(result["amount_cents"]), int(result["reclaim_bp"]))
        if int(result["gift_aid"])
        else 0
    )
    return result


def add_donation(
    conn: sqlite3.Connection,
    actor: str,
    *,
    donor_code: str,
    amount_cents: int,
    given_on: str,
    campaign_code: str | None = None,
    production_code: str | None = None,
    method: str = "card",
    gift_aid: bool = False,
    reclaim_bp: int = DEFAULT_RECLAIM_BP,
    anonymous: bool | None = None,
    reference: str = "",
) -> dict[str, Any]:
    """Record a donation against a donor and optional campaign."""
    _choice(method, DONATION_METHODS, "method")
    bounded_int(amount_cents, "amount", minimum=1, maximum=10_000_000_000)
    bounded_int(reclaim_bp, "reclaim rate", minimum=0, maximum=10_000)
    day = parse_date(given_on, "given_on")
    with mutate(conn):
        donor = get_donor(conn, donor_code)
        campaign_id = (
            int(_open_campaign(conn, campaign_code)["id"]) if campaign_code is not None else None
        )
        production_id = (
            int(productions.get_production(conn, production_code)["id"])
            if production_code is not None
            else None
        )
        is_anonymous = bool(donor["anonymous_default"]) if anonymous is None else anonymous
        cursor = conn.execute(
            "INSERT INTO donations (donor_id, campaign_id, production_id, amount_cents,"
            " given_on, method, gift_aid, reclaim_bp, anonymous, reference)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(donor["id"]),
                campaign_id,
                production_id,
                amount_cents,
                day.isoformat(),
                method,
                1 if gift_aid else 0,
                reclaim_bp,
                1 if is_anonymous else 0,
                clean_text(reference, "reference", max_length=100, allow_empty=True),
            ),
        )
        donation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "giving.donation_add",
            "donation",
            donation_id,
            {"donor": donor_code, "amount_cents": amount_cents},
        )
    return _donation_view(conn, donation_id)


def refund_donation(
    conn: sqlite3.Connection, actor: str, donation_id: int, *, reason: str
) -> dict[str, Any]:
    """Refund a donation; it leaves every total and the reclaim claim."""
    with mutate(conn):
        donation = _donation_view(conn, donation_id)
        if donation["status"] != "received":
            raise StateError(
                f"donation #{donation_id} is already {donation['status']}",
                code="bad_transition",
            )
        conn.execute(
            "UPDATE donations SET status = 'refunded', refund_reason = ? WHERE id = ?",
            (clean_text(reason, "reason"), donation_id),
        )
        audit.record(conn, actor, "giving.donation_refund", "donation", donation_id, {})
    return _donation_view(conn, donation_id)


def list_donations(
    conn: sqlite3.Connection,
    *,
    donor_code: str | None = None,
    campaign_code: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List donations, newest first, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if donor_code is not None:
        clauses.append("dn.donor_id = ?")
        params.append(int(get_donor(conn, donor_code)["id"]))
    if campaign_code is not None:
        clauses.append("dn.campaign_id = ?")
        params.append(int(get_campaign(conn, campaign_code)["id"]))
    if since is not None:
        clauses.append("dn.given_on >= ?")
        params.append(parse_date(since, "since").isoformat())
    if until is not None:
        clauses.append("dn.given_on <= ?")
        params.append(parse_date(until, "until").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT dn.id FROM donations dn {where} ORDER BY dn.given_on DESC, dn.id DESC",
        params,
    ).fetchall()
    return [_donation_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- pledges


def _schedule(
    total_cents: int, instalments: int, frequency: str, starts_on: date
) -> list[dict[str, Any]]:
    months = {"monthly": 1, "quarterly": 3, "annual": 12}[frequency]
    base, remainder = divmod(total_cents, instalments)
    schedule = []
    for index in range(instalments):
        amount = base + (remainder if index == 0 else 0)
        schedule.append(
            {
                "instalment": index + 1,
                "due_on": _add_months(starts_on, index * months).isoformat(),
                "amount_cents": amount,
            }
        )
    return schedule


def _pledge_view(
    conn: sqlite3.Connection, pledge_id: int, *, as_of: date | None = None
) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT p.*, d.code AS donor_code, c.code AS campaign_code,
               (SELECT COALESCE(SUM(amount_cents), 0) FROM pledge_payments pp
                 WHERE pp.pledge_id = p.id) AS paid_cents
          FROM pledges p
          JOIN donors d ON d.id = p.donor_id
          LEFT JOIN giving_campaigns c ON c.id = p.campaign_id
         WHERE p.id = ?
        """,
        (pledge_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"pledge #{pledge_id} not found", code="pledge_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    schedule = _schedule(
        int(result["total_cents"]),
        int(result["instalments"]),
        str(result["frequency"]),
        parse_date(str(result["starts_on"])),
    )
    paid = int(result["paid_cents"])
    covered = 0
    for entry in schedule:
        covered += int(entry["amount_cents"])
        entry["covered"] = paid >= covered
    result["schedule"] = schedule
    result["balance_cents"] = int(result["total_cents"]) - paid
    if as_of is not None:
        due = sum(
            int(entry["amount_cents"])
            for entry in schedule
            if parse_date(str(entry["due_on"])) <= as_of
        )
        result["due_cents"] = due
        result["arrears_cents"] = max(0, due - paid)
    payments = conn.execute(
        "SELECT * FROM pledge_payments WHERE pledge_id = ? ORDER BY paid_on, id",
        (pledge_id,),
    ).fetchall()
    result["payments"] = rows_list(payments)
    return result


def get_pledge(
    conn: sqlite3.Connection, pledge_id: int, *, as_of: str | None = None
) -> dict[str, Any]:
    """Fetch one pledge with its schedule and arrears at ``as_of``."""
    return _pledge_view(conn, pledge_id, as_of=parse_date(as_of, "as_of") if as_of else None)


def add_pledge(
    conn: sqlite3.Connection,
    actor: str,
    *,
    donor_code: str,
    total_cents: int,
    instalments: int,
    starts_on: str,
    frequency: str = "monthly",
    campaign_code: str | None = None,
    gift_aid: bool = False,
) -> dict[str, Any]:
    """Record a pledge paid in equal instalments from a start date."""
    _choice(frequency, FREQUENCIES, "frequency")
    bounded_int(total_cents, "total", minimum=1, maximum=10_000_000_000)
    bounded_int(instalments, "instalments", minimum=1, maximum=120)
    if total_cents < instalments:
        raise ValidationError(
            "each instalment must be at least one cent", code="instalment_too_small"
        )
    starts = parse_date(starts_on, "starts_on")
    with mutate(conn):
        donor = get_donor(conn, donor_code)
        campaign_id = (
            int(_open_campaign(conn, campaign_code)["id"]) if campaign_code is not None else None
        )
        cursor = conn.execute(
            "INSERT INTO pledges (donor_id, campaign_id, total_cents, instalments,"
            " frequency, starts_on, gift_aid) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(donor["id"]),
                campaign_id,
                total_cents,
                instalments,
                frequency,
                starts.isoformat(),
                1 if gift_aid else 0,
            ),
        )
        pledge_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "giving.pledge_add",
            "pledge",
            pledge_id,
            {"donor": donor_code, "total_cents": total_cents},
        )
    return _pledge_view(conn, pledge_id)


def pay_pledge(
    conn: sqlite3.Connection,
    actor: str,
    pledge_id: int,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "direct_debit",
    reference: str = "",
) -> dict[str, Any]:
    """Take an instalment payment, capped at the pledged balance."""
    _choice(method, DONATION_METHODS, "method")
    bounded_int(amount_cents, "amount", minimum=1, maximum=10_000_000_000)
    day = parse_date(paid_on, "paid_on")
    with mutate(conn):
        pledge = _pledge_view(conn, pledge_id)
        if pledge["status"] != "active":
            raise StateError(f"pledge #{pledge_id} is {pledge['status']}", code="pledge_closed")
        if amount_cents > int(pledge["balance_cents"]):
            raise ConflictError("payment exceeds the pledged balance", code="overpayment")
        conn.execute(
            "INSERT INTO pledge_payments (pledge_id, paid_on, amount_cents, method,"
            " reference) VALUES (?, ?, ?, ?, ?)",
            (
                pledge_id,
                day.isoformat(),
                amount_cents,
                method,
                clean_text(reference, "reference", max_length=100, allow_empty=True),
            ),
        )
        if amount_cents == int(pledge["balance_cents"]):
            conn.execute("UPDATE pledges SET status = 'fulfilled' WHERE id = ?", (pledge_id,))
        audit.record(
            conn,
            actor,
            "giving.pledge_payment",
            "pledge",
            pledge_id,
            {"amount_cents": amount_cents},
        )
    return _pledge_view(conn, pledge_id)


def cancel_pledge(
    conn: sqlite3.Connection, actor: str, pledge_id: int, *, reason: str
) -> dict[str, Any]:
    """Cancel an active pledge; money already paid stays given."""
    with mutate(conn):
        pledge = _pledge_view(conn, pledge_id)
        if pledge["status"] != "active":
            raise StateError(f"pledge #{pledge_id} is {pledge['status']}", code="pledge_closed")
        conn.execute(
            "UPDATE pledges SET status = 'cancelled', cancel_reason = ? WHERE id = ?",
            (clean_text(reason, "reason"), pledge_id),
        )
        audit.record(conn, actor, "giving.pledge_cancel", "pledge", pledge_id, {})
    return _pledge_view(conn, pledge_id)


def list_pledges(
    conn: sqlite3.Connection,
    *,
    donor_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """List pledges, optionally filtered, with arrears at ``as_of``."""
    clauses: list[str] = []
    params: list[Any] = []
    if donor_code is not None:
        clauses.append("donor_id = ?")
        params.append(int(get_donor(conn, donor_code)["id"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("active", "fulfilled", "cancelled"), "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM pledges {where} ORDER BY starts_on, id", params).fetchall()
    moment = parse_date(as_of, "as_of") if as_of else None
    return [_pledge_view(conn, int(row["id"]), as_of=moment) for row in rows]


# ------------------------------------------------------------ sponsorships


def _sponsorship_view(conn: sqlite3.Connection, sponsorship_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, d.code AS donor_code, d.name AS donor_name,
               pr.code AS production_code,
               (SELECT COALESCE(SUM(amount_cents), 0)
                  FROM sponsorship_payments sp
                 WHERE sp.sponsorship_id = s.id) AS paid_cents
          FROM sponsorships s
          JOIN donors d ON d.id = s.donor_id
          JOIN productions pr ON pr.id = s.production_id
         WHERE s.id = ?
        """,
        (sponsorship_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"sponsorship #{sponsorship_id} not found", code="sponsorship_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["balance_cents"] = int(result["amount_cents"]) - int(result["paid_cents"])
    payments = conn.execute(
        "SELECT * FROM sponsorship_payments WHERE sponsorship_id = ?" " ORDER BY paid_on, id",
        (sponsorship_id,),
    ).fetchall()
    result["payments"] = rows_list(payments)
    return result


def get_sponsorship(conn: sqlite3.Connection, sponsorship_id: int) -> dict[str, Any]:
    """Fetch one sponsorship with its payments."""
    return _sponsorship_view(conn, sponsorship_id)


def add_sponsorship(
    conn: sqlite3.Connection,
    actor: str,
    *,
    donor_code: str,
    production_code: str,
    amount_cents: int,
    benefits: str = "",
    starts_on: str | None = None,
    ends_on: str | None = None,
) -> dict[str, Any]:
    """Propose a production sponsorship for an agreed sum."""
    bounded_int(amount_cents, "amount", minimum=1, maximum=10_000_000_000)
    starts = parse_date(starts_on, "starts_on") if starts_on else None
    ends = parse_date(ends_on, "ends_on") if ends_on else None
    if starts and ends and ends < starts:
        raise ValidationError("ends_on is before starts_on", code="bad_date_range")
    with mutate(conn):
        donor = get_donor(conn, donor_code)
        production = productions.get_production(conn, production_code)
        cursor = conn.execute(
            "INSERT INTO sponsorships (donor_id, production_id, amount_cents, benefits,"
            " starts_on, ends_on) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(donor["id"]),
                int(production["id"]),
                amount_cents,
                clean_text(benefits, "benefits", max_length=1000, allow_empty=True),
                starts.isoformat() if starts else None,
                ends.isoformat() if ends else None,
            ),
        )
        sponsorship_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "giving.sponsorship_add",
            "sponsorship",
            sponsorship_id,
            {"donor": donor_code, "production": production_code},
        )
    return _sponsorship_view(conn, sponsorship_id)


def set_sponsorship_status(
    conn: sqlite3.Connection, actor: str, sponsorship_id: int, status: str
) -> dict[str, Any]:
    """Move a sponsorship through its lifecycle."""
    _choice(status, SPONSORSHIP_STATUSES, "status")
    with mutate(conn):
        sponsorship = _sponsorship_view(conn, sponsorship_id)
        allowed: dict[str, tuple[str, ...]] = {
            "proposed": ("agreed", "cancelled"),
            "agreed": ("active", "cancelled"),
            "active": ("fulfilled", "cancelled"),
            "fulfilled": (),
            "cancelled": (),
        }
        if status not in allowed[str(sponsorship["status"])]:
            raise StateError(
                f"sponsorship #{sponsorship_id} is {sponsorship['status']};"
                f" cannot become {status}",
                code="bad_transition",
            )
        if status == "fulfilled" and int(sponsorship["balance_cents"]) > 0:
            raise StateError(
                "sponsorship is not paid in full; cannot fulfil", code="balance_outstanding"
            )
        conn.execute("UPDATE sponsorships SET status = ? WHERE id = ?", (status, sponsorship_id))
        audit.record(
            conn,
            actor,
            "giving.sponsorship_status",
            "sponsorship",
            sponsorship_id,
            {"from": sponsorship["status"], "to": status},
        )
    return _sponsorship_view(conn, sponsorship_id)


def pay_sponsorship(
    conn: sqlite3.Connection,
    actor: str,
    sponsorship_id: int,
    *,
    amount_cents: int,
    paid_on: str,
    method: str = "transfer",
    reference: str = "",
) -> dict[str, Any]:
    """Take a sponsorship payment, capped at the agreed balance."""
    _choice(method, DONATION_METHODS, "method")
    bounded_int(amount_cents, "amount", minimum=1, maximum=10_000_000_000)
    day = parse_date(paid_on, "paid_on")
    with mutate(conn):
        sponsorship = _sponsorship_view(conn, sponsorship_id)
        if sponsorship["status"] not in ("agreed", "active"):
            raise StateError(
                f"sponsorship #{sponsorship_id} is {sponsorship['status']};"
                " payments need agreed or active",
                code="sponsorship_closed",
            )
        if amount_cents > int(sponsorship["balance_cents"]):
            raise ConflictError("payment exceeds the sponsorship balance", code="overpayment")
        conn.execute(
            "INSERT INTO sponsorship_payments (sponsorship_id, paid_on, amount_cents,"
            " method, reference) VALUES (?, ?, ?, ?, ?)",
            (
                sponsorship_id,
                day.isoformat(),
                amount_cents,
                method,
                clean_text(reference, "reference", max_length=100, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "giving.sponsorship_payment",
            "sponsorship",
            sponsorship_id,
            {"amount_cents": amount_cents},
        )
    return _sponsorship_view(conn, sponsorship_id)


def list_sponsorships(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List sponsorships, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, SPONSORSHIP_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM sponsorships {where} ORDER BY id", params).fetchall()
    return [_sponsorship_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- reports


def reclaim_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Tax-reclaim (gift aid) claim for donations in a period."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until must not be before since", code="bad_window")
    donations = [
        d
        for d in list_donations(conn, since=start.isoformat(), until=end.isoformat())
        if int(d["gift_aid"]) and d["status"] == "received"
    ]
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "donations": donations,
        "donation_count": len(donations),
        "gifted_cents": sum(int(d["amount_cents"]) for d in donations),
        "reclaim_cents": sum(int(d["reclaim_cents"]) for d in donations),
    }


def arrears_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Active pledges behind their schedule at ``as_of``."""
    moment = parse_date(as_of, "as_of")
    pledges = [
        p
        for p in list_pledges(conn, status="active", as_of=moment.isoformat())
        if int(p.get("arrears_cents", 0)) > 0
    ]
    pledges.sort(key=lambda p: -int(p["arrears_cents"]))
    return {
        "as_of": moment.isoformat(),
        "pledges": pledges,
        "total_arrears_cents": sum(int(p["arrears_cents"]) for p in pledges),
    }


def tier_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Donor counts and lifetime giving per recognition tier."""
    donors = list_donors(conn)
    tiers = []
    for _threshold, name in reversed(TIERS):
        members = [d for d in donors if d["tier"] == name]
        tiers.append(
            {
                "tier": name,
                "donors": len(members),
                "lifetime_cents": sum(int(d["lifetime_cents"]) for d in members),
            }
        )
    return {
        "tiers": tiers,
        "total_donors": len(donors),
        "total_lifetime_cents": sum(int(d["lifetime_cents"]) for d in donors),
    }


def top_donors(conn: sqlite3.Connection, *, limit: int = 10) -> dict[str, Any]:
    """The largest lifetime givers, honouring anonymity defaults."""
    bounded_int(limit, "limit", minimum=1, maximum=100)
    donors = list_donors(conn)[:limit]
    shown = []
    for donor in donors:
        entry = dict(donor)
        if int(donor["anonymous_default"]):
            entry["name"] = "Anonymous"
            entry["email"] = ""
        shown.append(entry)
    return {"donors": shown}
