"""Corporate sponsorship: sponsors, packages, agreements, benefits, money.

The sponsorship desk sells **packages** (a tier -- title, presenting,
principal, partner or supporter -- with a headline value, an inventory
cap such as a single title sponsor, an optional production link, and a
template of promised benefits: naming rights, logo placement, tickets,
hospitality, advertising, activation) to **sponsors** (organisations
tracked from prospect through active to lapsed or blocked) under
**agreements** that run for a fixed term. This is distinct from patron
giving (individual donations), grants (funder programmes with tranches
and clawback), group bookings (blocks of seats) and hospitality
(hosted parties around one performance): here the unit sold is a
term-long commercial association with deliverable benefits and a cash
schedule. Money is integer USD cents; percentages are basis points.

An agreement carries a cash amount plus an in-kind amount; the total
must be positive and at least half the package headline value (a 50%
discount cap, checked against the headline snapshotted at creation, so
later package repricing never reopens a negotiated deal). Lifecycle:
``draft`` -> ``proposed`` -> ``signed`` -> ``active`` -> ``completed``,
with ``declined`` reachable from draft/proposed and ``terminated``
from signed/active. Signing needs a ``signed_on`` date no earlier than
the proposal and no later than the term end, promotes a prospect
sponsor to active, snapshots the package benefit template into
per-agreement benefit deliverables, and enforces the package inventory
cap: signed or active agreements whose terms overlap may never exceed
``max_available`` (one title sponsor means one). Activation requires
the instalment schedule to sum **exactly** to the cash amount and may
happen at most 90 days before the term starts. Completion is only
after the term ends; undelivered benefits then fall to ``missed``.
Termination needs a reason and a date inside the term: benefits already
due become ``missed``, benefits not yet due are ``waived``.

**Benefits** are deliverables with a quantity, a unit value and a due
date inside the term: ``promised`` -> ``scheduled`` -> ``delivered``
(partial deliveries accumulate ``delivered_quantity`` and the benefit
stays scheduled until the full quantity lands), or ``waived`` with a
reason, or ``missed`` once the due date has passed. Nothing can be
scheduled or delivered outside the agreement term.

**Instalments** schedule the cash: each has a sequence number, a due
date within 90 days either side of the term and an amount; the
schedule may never exceed the cash total and is locked once the
agreement activates. A generator splits the cash into equal instalments
exact to the cent, remainder to the last. **Payments** are a ledger
(payment / refund, method and reference each) allocated to instalments
FIFO by sequence, which derives each instalment's state -- unpaid,
part-paid, paid or overdue. Nothing overpays the cash total; payments
are refused on draft, proposed and declined agreements but a terminated
agreement may still settle what it owes. Every refund needs a reason
and an approver who is neither the agreement's creator nor the person
recording it.

**Renewals** run as a pipeline on the agreement (none, in discussion,
offered, renewed, lapsed); renewing mints a new draft agreement linked
to its predecessor, starting after the old term ends, with cash and
in-kind uplifted by an exact basis-point rate. Reports: valuation
(cash plus in-kind against benefits promised and delivered, with a
fulfilment rate), the pipeline by status, overdue instalments,
overdue and due-soon benefits, expiry/renewal-due, a sponsor summary
and a digest.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, productions
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_int,
    choice,
    clean_code,
    clean_email,
    clean_text,
    moment,
    parse_date,
)

SPONSOR_STATUSES = ("prospect", "active", "lapsed", "blocked")
# A blocked sponsor re-enters only as a prospect, never straight to active.
SPONSOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "prospect": ("active", "lapsed", "blocked"),
    "active": ("lapsed", "blocked"),
    "lapsed": ("prospect", "active", "blocked"),
    "blocked": ("prospect",),
}
PACKAGE_TIERS = ("title", "presenting", "principal", "partner", "supporter")
PACKAGE_STATUSES = ("draft", "on_sale", "withdrawn")
BENEFIT_KINDS = (
    "naming_rights",
    "logo_placement",
    "tickets",
    "hospitality",
    "advertising",
    "activation",
    "other",
)
AGREEMENT_STATUSES = (
    "draft",
    "proposed",
    "signed",
    "active",
    "completed",
    "declined",
    "terminated",
)
BENEFIT_STATUSES = ("promised", "scheduled", "delivered", "waived", "missed")
RENEWAL_STATUSES = ("none", "in_discussion", "offered", "renewed", "lapsed")
# "renewed" is reachable only by actually renewing, never by hand.
RENEWAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "none": ("in_discussion", "lapsed"),
    "in_discussion": ("offered", "lapsed", "none"),
    "offered": ("in_discussion", "lapsed"),
    "renewed": (),
    "lapsed": ("in_discussion",),
}
PAYMENT_KINDS = ("payment", "refund")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "other")
# Agreements that hold inventory against a package cap.
HOLDING_STATUSES = ("signed", "active")
# Agreements whose cash may still move.
PAYABLE_STATUSES = ("signed", "active", "completed", "terminated")
MAX_MONEY_CENTS = 500_000_000
# An agreement total must reach at least this share of the headline.
MIN_TOTAL_BP = 5000
# Activation may precede the term, and instalments may sit outside it,
# by at most this many days.
TERM_WINDOW_DAYS = 90


# ------------------------------------------------------------------ fetchers
#
# Each entity has its own joined fetcher: sponsors carry their agreement
# counts, packages resolve their production, agreements resolve sponsor,
# package and predecessor codes in one query. Nothing here is a generic
# table/column lookup, so no caller input can name a table.


def _sponsor_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, COUNT(a.id) AS agreements,"
        " COALESCE(SUM(CASE WHEN a.status IN ('signed', 'active', 'completed')"
        " THEN a.total_cents ELSE 0 END), 0) AS committed_cents,"
        " COALESCE(SUM(CASE WHEN a.status IN ('draft', 'proposed')"
        " THEN a.total_cents ELSE 0 END), 0) AS pipeline_cents"
        " FROM sponsors s"
        " LEFT JOIN sponsorship_agreements a ON a.sponsor_id = s.id"
        " WHERE s.code = ? GROUP BY s.id",
        (clean_code(code, "sponsor code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"sponsor {code} not found", code="sponsor_not_found")
    return dict(row)


def _package_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, pr.code AS production_code,"
        " (SELECT COUNT(*) FROM sponsorship_package_benefits b"
        "  WHERE b.package_id = p.id) AS benefit_lines,"
        " (SELECT COALESCE(SUM(b.total_value_cents), 0)"
        "  FROM sponsorship_package_benefits b"
        "  WHERE b.package_id = p.id) AS benefit_value_cents,"
        " (SELECT COUNT(*) FROM sponsorship_agreements a"
        "  WHERE a.package_id = p.id AND a.status IN ('signed', 'active'))"
        "  AS slots_taken"
        " FROM sponsorship_packages p"
        " LEFT JOIN productions pr ON pr.id = p.production_id"
        " WHERE p.code = ?",
        (clean_code(code, "package code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"sponsorship package {code} not found", code="package_not_found")
    view = dict(row)
    headline = int(view["headline_value_cents"])
    view["benefit_value_bp"] = (
        int(view["benefit_value_cents"]) * 10_000 // headline if headline else 0
    )
    view["slots_available"] = max(0, int(view["max_available"]) - int(view["slots_taken"]))
    return view


def _agreement_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, s.code AS sponsor_code, s.name AS sponsor_name,"
        " s.status AS sponsor_status, p.code AS package_code,"
        " p.name AS package_name, p.tier AS package_tier,"
        " p.max_available AS package_max_available,"
        " prev.code AS renewed_from_code"
        " FROM sponsorship_agreements a"
        " JOIN sponsors s ON s.id = a.sponsor_id"
        " JOIN sponsorship_packages p ON p.id = a.package_id"
        " LEFT JOIN sponsorship_agreements prev ON prev.id = a.renewed_from_id"
        " WHERE a.code = ?",
        (clean_code(code, "agreement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"sponsorship agreement {code} not found", code="agreement_not_found")
    return dict(row)


def _benefit_row(conn: sqlite3.Connection, agreement_id: int, benefit_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, a.code AS agreement_code, a.term_start, a.term_end,"
        " a.status AS agreement_status"
        " FROM sponsorship_benefits b"
        " JOIN sponsorship_agreements a ON a.id = b.agreement_id"
        " WHERE b.id = ? AND b.agreement_id = ?",
        (benefit_id, agreement_id),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"benefit {benefit_id} not found on this agreement", code="benefit_not_found"
        )
    return dict(row)


def _cash_position(conn: sqlite3.Connection, agreement_id: int) -> tuple[int, int, int]:
    """(gross paid, refunds paid, net paid) against the cash amount."""
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'payment' THEN amount_cents"
        " ELSE 0 END), 0) AS gross,"
        " COALESCE(SUM(CASE WHEN kind = 'refund' THEN amount_cents ELSE 0 END), 0)"
        " AS refunds FROM sponsorship_agreement_payments WHERE agreement_id = ?",
        (agreement_id,),
    ).fetchone()
    gross, refunds = int(row["gross"]), int(row["refunds"])
    return gross, refunds, gross - refunds


def _benefit_values(conn: sqlite3.Connection, agreement_id: int) -> dict[str, int]:
    """Promised / delivered / waived / missed benefit value in cents.

    Promised value counts every benefit that was not waived (delivered
    and missed benefits were still promised); delivered value counts
    only the quantity actually delivered, so partial delivery shows up
    as a fulfilment shortfall rather than vanishing.
    """
    row = conn.execute(
        "SELECT"
        " COALESCE(SUM(CASE WHEN status <> 'waived'"
        "  THEN quantity * unit_value_cents ELSE 0 END), 0) AS promised,"
        " COALESCE(SUM(delivered_quantity * unit_value_cents), 0) AS delivered,"
        " COALESCE(SUM(CASE WHEN status = 'waived'"
        "  THEN (quantity - delivered_quantity) * unit_value_cents ELSE 0 END), 0)"
        "  AS waived,"
        " COALESCE(SUM(CASE WHEN status = 'missed'"
        "  THEN (quantity - delivered_quantity) * unit_value_cents ELSE 0 END), 0)"
        "  AS missed"
        " FROM sponsorship_benefits WHERE agreement_id = ?",
        (agreement_id,),
    ).fetchone()
    return {key: int(row[key]) for key in ("promised", "delivered", "waived", "missed")}


def _scheduled_cents(conn: sqlite3.Connection, agreement_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM sponsorship_instalments WHERE agreement_id = ?",
        (agreement_id,),
    ).fetchone()
    return int(row["total"])


def headline_floor_cents(headline_cents: int) -> int:
    """Lowest agreement total a headline allows (the 50% discount cap).

    Rounded up, so a total one cent under half the headline is refused
    even when the headline itself is an odd number of cents.
    """
    return -(-headline_cents * MIN_TOTAL_BP // 10_000)


def split_instalments(cash_cents: int, count: int) -> list[int]:
    """Split cash into ``count`` equal instalments, remainder to the last.

    The parts always sum exactly to ``cash_cents`` and every part is at
    least one cent: ``split_instalments(100_001, 3)`` is
    ``[33333, 33333, 33335]``.
    """
    bounded_int(count, "count", minimum=1, maximum=60)
    bounded_int(cash_cents, "cash_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    if count > cash_cents:
        raise ValidationError(
            "more instalments than cents of cash; each instalment needs a cent",
            code="instalments_exceed_cash",
        )
    base = cash_cents // count
    return [base] * (count - 1) + [cash_cents - base * (count - 1)]


def _term(agreement: dict[str, Any]) -> tuple[date, date]:
    return (
        parse_date(str(agreement["term_start"]), "term_start"),
        parse_date(str(agreement["term_end"]), "term_end"),
    )


def _require_inside_term(agreement: dict[str, Any], day: date, field: str) -> None:
    starts, ends = _term(agreement)
    if day < starts or day > ends:
        raise ValidationError(
            f"{field} {day.isoformat()} is outside the agreement term"
            f" ({starts.isoformat()} to {ends.isoformat()})",
            code="outside_term",
        )


def _overlapping_holders(
    conn: sqlite3.Connection, agreement: dict[str, Any]
) -> list[dict[str, Any]]:
    """Signed/active agreements on the same package overlapping this term."""
    starts, ends = _term(agreement)
    rows = conn.execute(
        "SELECT a.code, a.status, a.term_start, a.term_end, s.code AS sponsor_code"
        " FROM sponsorship_agreements a JOIN sponsors s ON s.id = a.sponsor_id"
        " WHERE a.package_id = ? AND a.id <> ?"
        " AND a.status IN ('signed', 'active')"
        " AND a.term_start <= ? AND a.term_end >= ? ORDER BY a.code",
        (agreement["package_id"], agreement["id"], ends.isoformat(), starts.isoformat()),
    ).fetchall()
    return rows_list(rows)


def _check_inventory_cap(conn: sqlite3.Connection, agreement: dict[str, Any]) -> None:
    """Refuse to sign past the package cap for overlapping terms."""
    cap = int(agreement["package_max_available"])
    holders = _overlapping_holders(conn, agreement)
    if len(holders) >= cap:
        names = ", ".join(str(h["code"]) for h in holders)
        raise ConflictError(
            f"package {agreement['package_code']} allows {cap} overlapping"
            f" signed/active agreement(s) and {names} already hold(s) it"
            f" over {agreement['term_start']} to {agreement['term_end']}",
            code="package_sold_out",
        )


def _snapshot_benefits(conn: sqlite3.Connection, agreement: dict[str, Any]) -> int:
    """Copy the package benefit template onto a signing agreement.

    Snapshotted benefits fall due at the term end until someone
    schedules them properly; later template edits never touch them.
    Call inside :func:`cuelight.db.mutate`.
    """
    template = conn.execute(
        "SELECT * FROM sponsorship_package_benefits WHERE package_id = ? ORDER BY id",
        (agreement["package_id"],),
    ).fetchall()
    for line in template:
        conn.execute(
            "INSERT INTO sponsorship_benefits"
            " (agreement_id, package_benefit_id, kind, description, quantity,"
            "  unit_value_cents, total_value_cents, due_on, source)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'package')",
            (
                agreement["id"],
                line["id"],
                line["kind"],
                line["description"],
                line["quantity"],
                line["unit_value_cents"],
                line["total_value_cents"],
                agreement["term_end"],
            ),
        )
    return len(template)


def _close_open_benefits(
    conn: sqlite3.Connection, agreement_id: int, *, on: date, reason: str
) -> tuple[int, int]:
    """Settle promised/scheduled benefits when an agreement ends early.

    Benefits already due on ``on`` were owed and not delivered, so they
    are missed; benefits due later will never fall due, so they are
    waived with the closing reason. Returns (missed, waived) counts.
    Call inside :func:`cuelight.db.mutate`.
    """
    missed = conn.execute(
        "UPDATE sponsorship_benefits SET status = 'missed', missed_on = ?"
        " WHERE agreement_id = ? AND status IN ('promised', 'scheduled')"
        " AND due_on <= ?",
        (on.isoformat(), agreement_id, on.isoformat()),
    ).rowcount
    waived = conn.execute(
        "UPDATE sponsorship_benefits SET status = 'waived', waived_on = ?,"
        " waive_reason = ?"
        " WHERE agreement_id = ? AND status IN ('promised', 'scheduled')",
        (on.isoformat(), reason, agreement_id),
    ).rowcount
    return missed, waived


# ------------------------------------------------------------------ sponsors


def add_sponsor(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    sector: str = "",
    contact_name: str = "",
    contact_email: str = "",
    status: str = "prospect",
    notes: str = "",
) -> dict[str, Any]:
    """Register a sponsor organisation (a prospect until it signs)."""
    choice(status, SPONSOR_STATUSES, "status")
    sponsor_code = clean_code(code, "sponsor code")
    with mutate(conn):
        taken = conn.execute("SELECT id FROM sponsors WHERE code = ?", (sponsor_code,)).fetchone()
        if taken is not None:
            raise ConflictError(f"sponsor {sponsor_code} already exists", code="sponsor_exists")
        cursor = conn.execute(
            "INSERT INTO sponsors"
            " (code, name, sector, contact_name, contact_email, status, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                sponsor_code,
                clean_text(name, "name"),
                clean_text(sector, "sector", allow_empty=True),
                clean_text(contact_name, "contact_name", allow_empty=True),
                clean_email(contact_email, "contact_email") if contact_email else "",
                status,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.sponsor_add",
            "sponsor",
            int(cursor.lastrowid or 0),
            {"code": sponsor_code, "status": status},
        )
    return get_sponsor(conn, sponsor_code)


def get_sponsor(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One sponsor with agreement counts and its agreement summaries."""
    view = _sponsor_row(conn, code)
    view["agreements"] = int(view["agreements"])
    view["committed_cents"] = int(view["committed_cents"])
    view["pipeline_cents"] = int(view["pipeline_cents"])
    codes = conn.execute(
        "SELECT code FROM sponsorship_agreements WHERE sponsor_id = ?" " ORDER BY term_start, code",
        (view["id"],),
    ).fetchall()
    view["agreement_list"] = [
        _agreement_summary(conn, _agreement_row(conn, str(r["code"]))) for r in codes
    ]
    return view


def list_sponsors(
    conn: sqlite3.Connection, *, status: str | None = None, sector: str | None = None
) -> list[dict[str, Any]]:
    """Sponsors with committed/pipeline totals, optionally filtered."""
    if status is not None:
        choice(status, SPONSOR_STATUSES, "status")
    rows = conn.execute("SELECT code FROM sponsors ORDER BY name, code").fetchall()
    sponsors = [_sponsor_row(conn, str(r["code"])) for r in rows]
    for sponsor in sponsors:
        sponsor["agreements"] = int(sponsor["agreements"])
        sponsor["committed_cents"] = int(sponsor["committed_cents"])
        sponsor["pipeline_cents"] = int(sponsor["pipeline_cents"])
    if status is not None:
        sponsors = [s for s in sponsors if s["status"] == status]
    if sector is not None:
        needle = sector.strip().lower()
        sponsors = [s for s in sponsors if needle in str(s["sector"]).lower()]
    return sponsors


def set_sponsor_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Move a sponsor along prospect/active/lapsed/blocked.

    Blocking or lapsing a sponsor with a signed or active agreement is
    refused: terminate or complete the agreement first, so a live deal
    never sits under a sponsor the desk has written off.
    """
    choice(status, SPONSOR_STATUSES, "status")
    sponsor = _sponsor_row(conn, code)
    if sponsor["status"] == status:
        raise StateError(f"sponsor {sponsor['code']} is already {status}", code="no_change")
    if status not in SPONSOR_TRANSITIONS[str(sponsor["status"])]:
        raise StateError(
            f"sponsor {sponsor['code']} cannot go {sponsor['status']} -> {status}",
            code="bad_transition",
        )
    if status == "blocked" and not reason.strip():
        raise ValidationError("blocking a sponsor needs a reason", code="reason_required")
    with mutate(conn):
        if status in ("lapsed", "blocked"):
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM sponsorship_agreements"
                " WHERE sponsor_id = ? AND status IN ('signed', 'active')",
                (sponsor["id"],),
            ).fetchone()["n"]
            if live:
                raise StateError(
                    f"sponsor {sponsor['code']} still holds {live} signed/active"
                    " agreement(s); terminate or complete them first",
                    code="sponsor_has_live_agreements",
                )
        conn.execute("UPDATE sponsors SET status = ? WHERE id = ?", (status, sponsor["id"]))
        audit.record(
            conn,
            actor,
            "sponsorship.sponsor_status",
            "sponsor",
            int(sponsor["id"]),
            {
                "code": sponsor["code"],
                "from": sponsor["status"],
                "to": status,
                "reason": clean_text(reason, "reason", allow_empty=True),
            },
        )
    return get_sponsor(conn, code)


def update_sponsor_contact(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    contact_name: str,
    contact_email: str = "",
    sector: str | None = None,
) -> dict[str, Any]:
    """Replace a sponsor's contact (and optionally its sector)."""
    sponsor = _sponsor_row(conn, code)
    with mutate(conn):
        conn.execute(
            "UPDATE sponsors SET contact_name = ?, contact_email = ?, sector = ?" " WHERE id = ?",
            (
                clean_text(contact_name, "contact_name"),
                clean_email(contact_email, "contact_email") if contact_email else "",
                sponsor["sector"]
                if sector is None
                else clean_text(sector, "sector", allow_empty=True),
                sponsor["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.sponsor_contact",
            "sponsor",
            int(sponsor["id"]),
            {"code": sponsor["code"], "contact_name": contact_name},
        )
    return get_sponsor(conn, code)


# ------------------------------------------------------------------ packages


def add_package(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    tier: str = "partner",
    headline_value_cents: int,
    max_available: int = 1,
    production_code: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Register a sponsorship package (draft until put on sale).

    ``max_available`` is the inventory cap: how many signed/active
    agreements with overlapping terms the package may carry at once
    (one for a title sponsor). ``production_code`` optionally ties the
    package to one production and is validated when given.
    """
    choice(tier, PACKAGE_TIERS, "tier")
    package_code = clean_code(code, "package code")
    bounded_int(headline_value_cents, "headline_value_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    bounded_int(max_available, "max_available", minimum=1, maximum=1000)
    production = productions.get_production(conn, production_code) if production_code else None
    with mutate(conn):
        taken = conn.execute(
            "SELECT id FROM sponsorship_packages WHERE code = ?", (package_code,)
        ).fetchone()
        if taken is not None:
            raise ConflictError(
                f"sponsorship package {package_code} already exists", code="package_exists"
            )
        cursor = conn.execute(
            "INSERT INTO sponsorship_packages"
            " (code, name, tier, headline_value_cents, max_available,"
            "  production_id, description) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                package_code,
                clean_text(name, "name"),
                tier,
                headline_value_cents,
                max_available,
                production["id"] if production else None,
                clean_text(description, "description", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.package_add",
            "sponsorship_package",
            int(cursor.lastrowid or 0),
            {"code": package_code, "tier": tier, "max_available": max_available},
        )
    return get_package(conn, package_code)


def get_package(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One package with its benefit template and value rollup."""
    view = _package_row(conn, code)
    view["benefits"] = rows_list(
        conn.execute(
            "SELECT * FROM sponsorship_package_benefits WHERE package_id = ? ORDER BY id",
            (view["id"],),
        ).fetchall()
    )
    return view


def list_packages(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    tier: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """Packages with benefit rollups and slot counts, optionally filtered."""
    if status is not None:
        choice(status, PACKAGE_STATUSES, "status")
    if tier is not None:
        choice(tier, PACKAGE_TIERS, "tier")
    rows = conn.execute(
        "SELECT code FROM sponsorship_packages ORDER BY headline_value_cents DESC, code"
    ).fetchall()
    packages = [_package_row(conn, str(r["code"])) for r in rows]
    if status is not None:
        packages = [p for p in packages if p["status"] == status]
    if tier is not None:
        packages = [p for p in packages if p["tier"] == tier]
    if production_code is not None:
        wanted = clean_code(production_code, "production code")
        packages = [p for p in packages if p["production_code"] == wanted]
    return packages


def _require_package_editable(package: dict[str, Any], what: str) -> None:
    if package["status"] == "on_sale":
        raise StateError(
            f"package {package['code']} is on sale; withdraw it before {what}",
            code="package_on_sale",
        )


def set_package_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Put on sale or withdraw a package; it never returns to draft.

    Going on sale requires at least one template benefit: a package
    with nothing promised in return is a donation ask, not sponsorship.
    """
    choice(status, PACKAGE_STATUSES, "status")
    package = _package_row(conn, code)
    if package["status"] == status:
        raise StateError(f"package {package['code']} is already {status}", code="no_change")
    if status == "draft":
        raise StateError("a package cannot return to draft", code="no_return_to_draft")
    if status == "on_sale" and int(package["benefit_lines"]) == 0:
        raise StateError(
            f"package {package['code']} has no template benefits; add one before selling it",
            code="package_has_no_benefits",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_packages SET status = ? WHERE id = ?", (status, package["id"])
        )
        audit.record(
            conn,
            actor,
            "sponsorship.package_status",
            "sponsorship_package",
            int(package["id"]),
            {"code": package["code"], "from": package["status"], "to": status},
        )
    return get_package(conn, code)


def set_package_headline(
    conn: sqlite3.Connection, actor: str, code: str, headline_value_cents: int
) -> dict[str, Any]:
    """Reprice the headline; existing agreements keep their snapshot."""
    bounded_int(headline_value_cents, "headline_value_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    package = _package_row(conn, code)
    _require_package_editable(package, "repricing it")
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_packages SET headline_value_cents = ? WHERE id = ?",
            (headline_value_cents, package["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.package_headline",
            "sponsorship_package",
            int(package["id"]),
            {
                "code": package["code"],
                "from": package["headline_value_cents"],
                "to": headline_value_cents,
            },
        )
    return get_package(conn, code)


def set_package_inventory(
    conn: sqlite3.Connection, actor: str, code: str, max_available: int
) -> dict[str, Any]:
    """Change the inventory cap, never below slots already held."""
    bounded_int(max_available, "max_available", minimum=1, maximum=1000)
    package = _package_row(conn, code)
    if max_available < int(package["slots_taken"]):
        raise ConflictError(
            f"package {package['code']} already has {package['slots_taken']}"
            " signed/active agreement(s); the cap cannot drop below that",
            code="cap_below_holders",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_packages SET max_available = ? WHERE id = ?",
            (max_available, package["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.package_inventory",
            "sponsorship_package",
            int(package["id"]),
            {"code": package["code"], "from": package["max_available"], "to": max_available},
        )
    return get_package(conn, code)


def add_package_benefit(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    description: str,
    quantity: int = 1,
    unit_value_cents: int = 0,
) -> dict[str, Any]:
    """Add one line to a package's benefit template.

    The template is editable only while the package is draft or
    withdrawn; agreements already signed keep their snapshot either way.
    """
    choice(kind, BENEFIT_KINDS, "kind")
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    bounded_int(unit_value_cents, "unit_value_cents", minimum=0, maximum=MAX_MONEY_CENTS)
    package = _package_row(conn, code)
    _require_package_editable(package, "editing its benefit template")
    label = clean_text(description, "description", max_length=500)
    with mutate(conn):
        duplicate = conn.execute(
            "SELECT id FROM sponsorship_package_benefits"
            " WHERE package_id = ? AND kind = ? AND description = ?",
            (package["id"], kind, label),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"package {package['code']} already promises {kind}: {label}",
                code="package_benefit_exists",
            )
        cursor = conn.execute(
            "INSERT INTO sponsorship_package_benefits"
            " (package_id, kind, description, quantity, unit_value_cents,"
            "  total_value_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (package["id"], kind, label, quantity, unit_value_cents, quantity * unit_value_cents),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.package_benefit_add",
            "sponsorship_package",
            int(package["id"]),
            {"code": package["code"], "kind": kind, "quantity": quantity},
        )
        benefit_id = int(cursor.lastrowid or 0)
    view = get_package(conn, code)
    view["benefit_id"] = benefit_id
    return view


def remove_package_benefit(
    conn: sqlite3.Connection, actor: str, code: str, benefit_id: int
) -> dict[str, Any]:
    """Drop one template line (draft/withdrawn packages only)."""
    package = _package_row(conn, code)
    _require_package_editable(package, "editing its benefit template")
    with mutate(conn):
        removed = conn.execute(
            "DELETE FROM sponsorship_package_benefits WHERE id = ? AND package_id = ?",
            (benefit_id, package["id"]),
        ).rowcount
        if not removed:
            raise NotFoundError(
                f"template benefit {benefit_id} not found on package {package['code']}",
                code="package_benefit_not_found",
            )
        audit.record(
            conn,
            actor,
            "sponsorship.package_benefit_remove",
            "sponsorship_package",
            int(package["id"]),
            {"code": package["code"], "benefit_id": benefit_id},
        )
    return get_package(conn, code)


# ---------------------------------------------------------------- agreements


def _agreement_summary(conn: sqlite3.Connection, agreement: dict[str, Any]) -> dict[str, Any]:
    """An agreement row plus its money, schedule and benefit position."""
    agreement_id = int(agreement["id"])
    gross, refunds, net = _cash_position(conn, agreement_id)
    values = _benefit_values(conn, agreement_id)
    scheduled = _scheduled_cents(conn, agreement_id)
    cash = int(agreement["cash_cents"])
    headline = int(agreement["headline_snapshot_cents"])
    total = int(agreement["total_cents"])
    view = dict(agreement)
    view["gross_paid_cents"] = gross
    view["refunds_paid_cents"] = refunds
    view["net_paid_cents"] = net
    view["outstanding_cash_cents"] = cash - net
    view["scheduled_cents"] = scheduled
    view["schedule_shortfall_cents"] = cash - scheduled
    view["benefits_promised_value_cents"] = values["promised"]
    view["benefits_delivered_value_cents"] = values["delivered"]
    view["benefits_waived_value_cents"] = values["waived"]
    view["benefits_missed_value_cents"] = values["missed"]
    view["fulfilment_bp"] = (
        values["delivered"] * 10_000 // values["promised"] if values["promised"] else 0
    )
    view["value_vs_headline_bp"] = total * 10_000 // headline if headline else 0
    view["discount_bp"] = max(0, 10_000 - view["value_vs_headline_bp"])
    return view


def get_agreement(
    conn: sqlite3.Connection, code: str, *, as_of: str | None = None
) -> dict[str, Any]:
    """One agreement with benefits, instalments (FIFO states) and payments."""
    view = _agreement_summary(conn, _agreement_row(conn, code))
    agreement_id = int(view["id"])
    view["benefits"] = rows_list(
        conn.execute(
            "SELECT * FROM sponsorship_benefits WHERE agreement_id = ?" " ORDER BY due_on, id",
            (agreement_id,),
        ).fetchall()
    )
    view["instalments"] = list_instalments(conn, code, as_of=as_of)
    view["payments"] = rows_list(
        conn.execute(
            "SELECT * FROM sponsorship_agreement_payments WHERE agreement_id = ?"
            " ORDER BY paid_on, id",
            (agreement_id,),
        ).fetchall()
    )
    return view


def list_agreements(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    sponsor_code: str | None = None,
    package_code: str | None = None,
    renewal_status: str | None = None,
) -> list[dict[str, Any]]:
    """Agreement summaries, optionally filtered, soonest term end first."""
    if status is not None:
        choice(status, AGREEMENT_STATUSES, "status")
    if renewal_status is not None:
        choice(renewal_status, RENEWAL_STATUSES, "renewal_status")
    rows = conn.execute(
        "SELECT code FROM sponsorship_agreements ORDER BY term_end, code"
    ).fetchall()
    views = [_agreement_summary(conn, _agreement_row(conn, str(r["code"]))) for r in rows]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    if sponsor_code is not None:
        wanted = clean_code(sponsor_code, "sponsor code")
        views = [v for v in views if v["sponsor_code"] == wanted]
    if package_code is not None:
        wanted_package = clean_code(package_code, "package code")
        views = [v for v in views if v["package_code"] == wanted_package]
    if renewal_status is not None:
        views = [v for v in views if v["renewal_status"] == renewal_status]
    return views


def _check_agreement_value(package: dict[str, Any], cash_cents: int, in_kind_cents: int) -> int:
    """Validate cash/in-kind against the headline floor; return the total."""
    bounded_int(cash_cents, "cash_cents", minimum=0, maximum=MAX_MONEY_CENTS)
    bounded_int(in_kind_cents, "in_kind_cents", minimum=0, maximum=MAX_MONEY_CENTS)
    total = cash_cents + in_kind_cents
    if total <= 0:
        raise ValidationError(
            "an agreement needs cash, in-kind value, or both", code="agreement_value_empty"
        )
    floor = headline_floor_cents(int(package["headline_value_cents"]))
    if total < floor:
        raise ValidationError(
            f"total is below half the {package['code']} headline value"
            " (the 50% discount cap); raise cash or in-kind",
            code="below_headline_floor",
        )
    return total


def create_agreement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    sponsor_code: str,
    package_code: str,
    term_start: str,
    term_end: str,
    cash_cents: int,
    in_kind_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Open a draft agreement between a sponsor and an on-sale package.

    The package headline is snapshotted for the discount-cap check.
    Blocked and lapsed sponsors cannot open new drafts; prospects can,
    and are promoted to active when they sign.
    """
    agreement_code = clean_code(code, "agreement code")
    sponsor = _sponsor_row(conn, sponsor_code)
    if sponsor["status"] in ("blocked", "lapsed"):
        raise StateError(
            f"sponsor {sponsor['code']} is {sponsor['status']}; no new agreements",
            code="sponsor_not_eligible",
        )
    package = _package_row(conn, package_code)
    if package["status"] != "on_sale":
        raise StateError(
            f"package {package['code']} is {package['status']}, not on sale",
            code="package_not_on_sale",
        )
    starts = parse_date(term_start, "term_start")
    ends = parse_date(term_end, "term_end")
    if ends < starts:
        raise ValidationError("term_end is before term_start", code="bad_date_range")
    if (ends - starts).days > 3653:
        raise ValidationError("a term may not exceed ten years", code="term_too_long")
    total = _check_agreement_value(package, cash_cents, in_kind_cents)
    with mutate(conn):
        taken = conn.execute(
            "SELECT id FROM sponsorship_agreements WHERE code = ?", (agreement_code,)
        ).fetchone()
        if taken is not None:
            raise ConflictError(
                f"sponsorship agreement {agreement_code} already exists",
                code="agreement_exists",
            )
        cursor = conn.execute(
            "INSERT INTO sponsorship_agreements"
            " (code, sponsor_id, package_id, term_start, term_end, cash_cents,"
            "  in_kind_cents, total_cents, headline_snapshot_cents, created_by,"
            "  notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                agreement_code,
                sponsor["id"],
                package["id"],
                starts.isoformat(),
                ends.isoformat(),
                cash_cents,
                in_kind_cents,
                total,
                package["headline_value_cents"],
                actor,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_create",
            "sponsorship_agreement",
            int(cursor.lastrowid or 0),
            {
                "code": agreement_code,
                "sponsor": sponsor["code"],
                "package": package["code"],
                "total_cents": total,
            },
        )
    return get_agreement(conn, agreement_code)


def set_agreement_value(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    cash_cents: int,
    in_kind_cents: int,
) -> dict[str, Any]:
    """Renegotiate cash/in-kind while draft or proposed.

    The headline floor still applies, and the cash may not drop below
    instalments already scheduled -- trim the schedule first.
    """
    agreement = _agreement_row(conn, code)
    if agreement["status"] not in ("draft", "proposed"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}; its value is locked",
            code="agreement_locked",
        )
    package = _package_row(conn, str(agreement["package_code"]))
    snapshot = dict(package)
    snapshot["headline_value_cents"] = agreement["headline_snapshot_cents"]
    total = _check_agreement_value(snapshot, cash_cents, in_kind_cents)
    scheduled = _scheduled_cents(conn, int(agreement["id"]))
    if cash_cents < scheduled:
        raise ConflictError(
            "cash would drop below instalments already scheduled;" " remove instalments first",
            code="cash_below_schedule",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_agreements SET cash_cents = ?, in_kind_cents = ?,"
            " total_cents = ? WHERE id = ?",
            (cash_cents, in_kind_cents, total, agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_value",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "from": agreement["total_cents"], "to": total},
        )
    return get_agreement(conn, code)


def propose_agreement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Send a draft to the sponsor: draft -> proposed."""
    agreement = _agreement_row(conn, code)
    if agreement["status"] != "draft":
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}, not a draft",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    _starts, ends = _term(agreement)
    if day > ends:
        raise ValidationError("the term has already ended", code="term_passed")
    if agreement["sponsor_status"] in ("blocked", "lapsed"):
        raise StateError(
            f"sponsor {agreement['sponsor_code']} is {agreement['sponsor_status']}",
            code="sponsor_not_eligible",
        )
    package = _package_row(conn, str(agreement["package_code"]))
    if package["status"] != "on_sale":
        raise StateError(
            f"package {package['code']} is {package['status']}, not on sale",
            code="package_not_on_sale",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_agreements SET status = 'proposed', proposed_on = ?"
            " WHERE id = ?",
            (day.isoformat(), agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_propose",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "on": day.isoformat()},
        )
    return get_agreement(conn, code)


def decline_agreement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Record the sponsor declining a draft or proposal, with a reason."""
    agreement = _agreement_row(conn, code)
    if agreement["status"] not in ("draft", "proposed"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}; only a draft"
            " or proposal can be declined",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_agreements SET status = 'declined', declined_on = ?,"
            " decline_reason = ? WHERE id = ?",
            (day.isoformat(), clean_text(reason, "reason"), agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_decline",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "on": day.isoformat()},
        )
    return get_agreement(conn, code)


def sign_agreement(
    conn: sqlite3.Connection, actor: str, code: str, *, signed_on: str
) -> dict[str, Any]:
    """Sign a proposal: inventory cap checked, benefits snapshotted.

    ``signed_on`` must not precede the proposal or fall after the term
    end. A prospect sponsor becomes active on signing. The package
    benefit template is copied onto the agreement here, once.
    """
    agreement = _agreement_row(conn, code)
    if agreement["status"] != "proposed":
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}, not proposed",
            code="bad_transition",
        )
    day = parse_date(signed_on, "signed_on")
    _starts, ends = _term(agreement)
    if agreement["proposed_on"] is not None and day.isoformat() < str(agreement["proposed_on"]):
        raise ValidationError("signed_on is before the proposal date", code="bad_date_range")
    if day > ends:
        raise ValidationError("signed_on is after the term end", code="signed_after_term")
    if agreement["sponsor_status"] in ("blocked", "lapsed"):
        raise StateError(
            f"sponsor {agreement['sponsor_code']} is {agreement['sponsor_status']}",
            code="sponsor_not_eligible",
        )
    with mutate(conn):
        _check_inventory_cap(conn, agreement)
        conn.execute(
            "UPDATE sponsorship_agreements SET status = 'signed', signed_on = ?" " WHERE id = ?",
            (day.isoformat(), agreement["id"]),
        )
        snapshotted = _snapshot_benefits(conn, agreement)
        promoted = False
        if agreement["sponsor_status"] == "prospect":
            conn.execute(
                "UPDATE sponsors SET status = 'active' WHERE id = ?",
                (agreement["sponsor_id"],),
            )
            promoted = True
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_sign",
            "sponsorship_agreement",
            int(agreement["id"]),
            {
                "code": agreement["code"],
                "signed_on": day.isoformat(),
                "benefits_snapshotted": snapshotted,
                "sponsor_promoted": promoted,
            },
        )
    view = get_agreement(conn, code)
    view["benefits_snapshotted"] = len([b for b in view["benefits"] if b["source"] == "package"])
    return view


def activate_agreement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Activate a signed agreement once its cash schedule is complete.

    Instalments must sum exactly to the cash amount (an all-in-kind
    agreement needs no schedule). Activation may happen at most 90
    days before the term starts and never after it ends, and not
    before the signing date.
    """
    agreement = _agreement_row(conn, code)
    if agreement["status"] != "signed":
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}, not signed",
            code="bad_transition",
        )
    if agreement["signed_on"] is None:
        raise StateError(f"agreement {agreement['code']} has no signed_on date", code="not_signed")
    day = parse_date(on, "on")
    starts, ends = _term(agreement)
    if day.isoformat() < str(agreement["signed_on"]):
        raise ValidationError("activation is before the signing date", code="bad_date_range")
    if day < starts - timedelta(days=TERM_WINDOW_DAYS):
        raise ValidationError(
            f"activation is more than {TERM_WINDOW_DAYS} days before the term starts",
            code="activation_too_early",
        )
    if day > ends:
        raise ValidationError("the term has already ended", code="term_passed")
    scheduled = _scheduled_cents(conn, int(agreement["id"]))
    cash = int(agreement["cash_cents"])
    if scheduled != cash:
        raise StateError(
            f"instalments schedule {scheduled} of {cash} cents of cash;"
            " they must sum exactly to the cash amount before activation",
            code="schedule_incomplete",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_agreements SET status = 'active', activated_on = ?" " WHERE id = ?",
            (day.isoformat(), agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_activate",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "on": day.isoformat()},
        )
    return get_agreement(conn, code)


def complete_agreement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Complete an active agreement after its term has ended.

    Benefits still promised or scheduled at completion were owed inside
    the term, so they are marked missed. Outstanding cash stays
    collectable on the completed agreement.
    """
    agreement = _agreement_row(conn, code)
    if agreement["status"] != "active":
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}, not active",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    _starts, ends = _term(agreement)
    if day <= ends:
        raise StateError(
            f"agreement {agreement['code']} runs to {ends.isoformat()};"
            " it can complete only after the term ends",
            code="term_not_ended",
        )
    with mutate(conn):
        missed, _waived = _close_open_benefits(
            conn, int(agreement["id"]), on=day, reason="agreement completed"
        )
        conn.execute(
            "UPDATE sponsorship_agreements SET status = 'completed', completed_on = ?"
            " WHERE id = ?",
            (day.isoformat(), agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_complete",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "on": day.isoformat(), "benefits_missed": missed},
        )
    view = get_agreement(conn, code)
    view["benefits_missed"] = missed
    return view


def terminate_agreement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Terminate a signed/active agreement inside its term, with a reason.

    Benefits already due become missed; benefits not yet due are
    waived under the termination reason. Cash already owed stays
    payable (and refundable) on the terminated agreement.
    """
    agreement = _agreement_row(conn, code)
    if agreement["status"] not in HOLDING_STATUSES:
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}; only a signed"
            " or active agreement can be terminated",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    _require_inside_term(agreement, day, "on")
    if agreement["signed_on"] is not None and day.isoformat() < str(agreement["signed_on"]):
        raise ValidationError("termination is before the signing date", code="bad_date_range")
    label = clean_text(reason, "reason")
    with mutate(conn):
        missed, waived = _close_open_benefits(
            conn, int(agreement["id"]), on=day, reason=f"agreement terminated: {label}"
        )
        conn.execute(
            "UPDATE sponsorship_agreements SET status = 'terminated',"
            " terminated_on = ?, termination_reason = ? WHERE id = ?",
            (day.isoformat(), label, agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_terminate",
            "sponsorship_agreement",
            int(agreement["id"]),
            {
                "code": agreement["code"],
                "on": day.isoformat(),
                "benefits_missed": missed,
                "benefits_waived": waived,
            },
        )
    view = get_agreement(conn, code)
    view["benefits_missed"] = missed
    view["benefits_waived"] = waived
    return view


# ------------------------------------------------------------------ benefits


def add_benefit(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    description: str,
    quantity: int = 1,
    unit_value_cents: int = 0,
    due_on: str,
) -> dict[str, Any]:
    """Promise an ad-hoc benefit on top of the package snapshot.

    Allowed while the agreement is draft, proposed, signed or active;
    the due date must fall inside the term.
    """
    choice(kind, BENEFIT_KINDS, "kind")
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    bounded_int(unit_value_cents, "unit_value_cents", minimum=0, maximum=MAX_MONEY_CENTS)
    agreement = _agreement_row(conn, code)
    if agreement["status"] not in ("draft", "proposed", "signed", "active"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']};"
            " no new benefits can be promised",
            code="agreement_closed",
        )
    due = parse_date(due_on, "due_on")
    _require_inside_term(agreement, due, "due_on")
    label = clean_text(description, "description", max_length=500)
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO sponsorship_benefits"
            " (agreement_id, kind, description, quantity, unit_value_cents,"
            "  total_value_cents, due_on, source)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'adhoc')",
            (
                agreement["id"],
                kind,
                label,
                quantity,
                unit_value_cents,
                quantity * unit_value_cents,
                due.isoformat(),
            ),
        )
        benefit_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sponsorship.benefit_add",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "benefit_id": benefit_id, "kind": kind},
        )
    view = get_agreement(conn, code)
    view["benefit_id"] = benefit_id
    return view


def remove_benefit(
    conn: sqlite3.Connection, actor: str, code: str, benefit_id: int
) -> dict[str, Any]:
    """Drop a promised benefit that nothing has been delivered against."""
    agreement = _agreement_row(conn, code)
    benefit = _benefit_row(conn, int(agreement["id"]), benefit_id)
    if benefit["status"] != "promised" or int(benefit["delivered_quantity"]) > 0:
        raise StateError(
            f"benefit {benefit_id} is {benefit['status']}; only an untouched"
            " promised benefit can be removed (waive it instead)",
            code="benefit_not_removable",
        )
    if agreement["status"] in ("completed", "declined", "terminated"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}",
            code="agreement_closed",
        )
    with mutate(conn):
        conn.execute("DELETE FROM sponsorship_benefits WHERE id = ?", (benefit_id,))
        audit.record(
            conn,
            actor,
            "sponsorship.benefit_remove",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "benefit_id": benefit_id},
        )
    return get_agreement(conn, code)


def list_benefits(
    conn: sqlite3.Connection, code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Benefits on one agreement, soonest due first."""
    if status is not None:
        choice(status, BENEFIT_STATUSES, "status")
    agreement = _agreement_row(conn, code)
    rows = rows_list(
        conn.execute(
            "SELECT b.*, a.code AS agreement_code FROM sponsorship_benefits b"
            " JOIN sponsorship_agreements a ON a.id = b.agreement_id"
            " WHERE b.agreement_id = ? ORDER BY b.due_on, b.id",
            (agreement["id"],),
        ).fetchall()
    )
    for row in rows:
        row["remaining_quantity"] = int(row["quantity"]) - int(row["delivered_quantity"])
        row["remaining_value_cents"] = row["remaining_quantity"] * int(row["unit_value_cents"])
        row["delivered_value_cents"] = int(row["delivered_quantity"]) * int(row["unit_value_cents"])
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return rows


def schedule_benefit(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    benefit_id: int,
    *,
    scheduled_on: str,
    due_on: str | None = None,
) -> dict[str, Any]:
    """Schedule (or reschedule) a benefit inside the term.

    The scheduled date must fall inside the term and no later than the
    due date; ``due_on`` may move the deadline at the same time, still
    inside the term. Only promised/scheduled benefits on a signed or
    active agreement can be scheduled.
    """
    agreement = _agreement_row(conn, code)
    benefit = _benefit_row(conn, int(agreement["id"]), benefit_id)
    if agreement["status"] not in HOLDING_STATUSES:
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}; benefits"
            " schedule once it is signed",
            code="agreement_not_signed",
        )
    if benefit["status"] not in ("promised", "scheduled"):
        raise StateError(
            f"benefit {benefit_id} is {benefit['status']}; it cannot be scheduled",
            code="bad_transition",
        )
    day = parse_date(scheduled_on, "scheduled_on")
    _require_inside_term(agreement, day, "scheduled_on")
    due = parse_date(due_on, "due_on") if due_on else parse_date(str(benefit["due_on"]), "due_on")
    _require_inside_term(agreement, due, "due_on")
    if day > due:
        raise ValidationError(
            "scheduled_on is after the benefit due date", code="scheduled_after_due"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_benefits SET status = 'scheduled', scheduled_on = ?,"
            " due_on = ? WHERE id = ?",
            (day.isoformat(), due.isoformat(), benefit_id),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.benefit_schedule",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "benefit_id": benefit_id, "on": day.isoformat()},
        )
    return get_agreement(conn, code)


def deliver_benefit(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    benefit_id: int,
    *,
    delivered_on: str,
    quantity: int | None = None,
) -> dict[str, Any]:
    """Deliver some or all of a scheduled benefit, inside the term.

    ``quantity`` defaults to everything remaining and may never exceed
    it. A partial delivery keeps the benefit scheduled with its
    delivered quantity raised; delivering the last unit marks it
    delivered. Delivery outside the term is refused outright.
    """
    agreement = _agreement_row(conn, code)
    benefit = _benefit_row(conn, int(agreement["id"]), benefit_id)
    if agreement["status"] not in HOLDING_STATUSES:
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}; benefits"
            " deliver only while it is signed or active",
            code="agreement_not_signed",
        )
    if benefit["status"] != "scheduled":
        raise StateError(
            f"benefit {benefit_id} is {benefit['status']}; schedule it before delivering",
            code="bad_transition",
        )
    day = parse_date(delivered_on, "delivered_on")
    _require_inside_term(agreement, day, "delivered_on")
    remaining = int(benefit["quantity"]) - int(benefit["delivered_quantity"])
    delivered_now = remaining if quantity is None else quantity
    bounded_int(delivered_now, "quantity", minimum=1, maximum=100_000)
    if delivered_now > remaining:
        raise ValidationError(
            f"only {remaining} of benefit {benefit_id} remain undelivered",
            code="delivery_exceeds_promise",
        )
    new_delivered = int(benefit["delivered_quantity"]) + delivered_now
    complete = new_delivered == int(benefit["quantity"])
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_benefits SET delivered_quantity = ?,"
            " last_delivered_on = ?, status = ?, delivered_on = ? WHERE id = ?",
            (
                new_delivered,
                day.isoformat(),
                "delivered" if complete else "scheduled",
                day.isoformat() if complete else benefit["delivered_on"],
                benefit_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.benefit_deliver",
            "sponsorship_agreement",
            int(agreement["id"]),
            {
                "code": agreement["code"],
                "benefit_id": benefit_id,
                "quantity": delivered_now,
                "complete": complete,
            },
        )
    view = get_agreement(conn, code)
    view["benefit_id"] = benefit_id
    view["benefit_complete"] = complete
    return view


def waive_benefit(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    benefit_id: int,
    *,
    on: str,
    reason: str,
) -> dict[str, Any]:
    """Waive the undelivered remainder of a benefit, with a reason."""
    agreement = _agreement_row(conn, code)
    benefit = _benefit_row(conn, int(agreement["id"]), benefit_id)
    if benefit["status"] not in ("promised", "scheduled"):
        raise StateError(
            f"benefit {benefit_id} is {benefit['status']}; it cannot be waived",
            code="bad_transition",
        )
    if agreement["status"] in ("completed", "declined", "terminated"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}",
            code="agreement_closed",
        )
    day = parse_date(on, "on")
    label = clean_text(reason, "reason")
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_benefits SET status = 'waived', waived_on = ?,"
            " waive_reason = ? WHERE id = ?",
            (day.isoformat(), label, benefit_id),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.benefit_waive",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "benefit_id": benefit_id},
        )
    return get_agreement(conn, code)


def mark_benefit_missed(
    conn: sqlite3.Connection, actor: str, code: str, benefit_id: int, *, on: str
) -> dict[str, Any]:
    """Mark a benefit missed once its due date has passed undelivered."""
    agreement = _agreement_row(conn, code)
    benefit = _benefit_row(conn, int(agreement["id"]), benefit_id)
    if benefit["status"] not in ("promised", "scheduled"):
        raise StateError(
            f"benefit {benefit_id} is {benefit['status']}; it cannot be missed",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    if day.isoformat() <= str(benefit["due_on"]):
        raise StateError(
            f"benefit {benefit_id} is due {benefit['due_on']}; it is not missed yet",
            code="benefit_not_overdue",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_benefits SET status = 'missed', missed_on = ? WHERE id = ?",
            (day.isoformat(), benefit_id),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.benefit_missed",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "benefit_id": benefit_id, "on": day.isoformat()},
        )
    return get_agreement(conn, code)


# ------------------------------------------------------- instalments/payments


def _require_schedule_editable(agreement: dict[str, Any]) -> None:
    if agreement["status"] not in ("draft", "proposed", "signed"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']};"
            " its instalment schedule is locked",
            code="schedule_locked",
        )


def _require_instalment_window(agreement: dict[str, Any], due: date) -> None:
    starts, ends = _term(agreement)
    if due < starts - timedelta(days=TERM_WINDOW_DAYS) or due > ends + timedelta(
        days=TERM_WINDOW_DAYS
    ):
        raise ValidationError(
            f"instalment due {due.isoformat()} is more than {TERM_WINDOW_DAYS} days"
            f" outside the term ({starts.isoformat()} to {ends.isoformat()})",
            code="instalment_outside_window",
        )


def add_instalment(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    seq: int,
    due_on: str,
    amount_cents: int,
) -> dict[str, Any]:
    """Schedule one cash instalment; the schedule may not exceed the cash."""
    bounded_int(seq, "seq", minimum=1, maximum=1000)
    bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    agreement = _agreement_row(conn, code)
    _require_schedule_editable(agreement)
    due = parse_date(due_on, "due_on")
    _require_instalment_window(agreement, due)
    scheduled = _scheduled_cents(conn, int(agreement["id"]))
    if scheduled + amount_cents > int(agreement["cash_cents"]):
        raise ConflictError(
            "instalments would exceed the cash amount", code="schedule_exceeds_cash"
        )
    with mutate(conn):
        duplicate = conn.execute(
            "SELECT id FROM sponsorship_instalments WHERE agreement_id = ? AND seq = ?",
            (agreement["id"], seq),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"agreement {agreement['code']} already has instalment {seq}",
                code="instalment_exists",
            )
        conn.execute(
            "INSERT INTO sponsorship_instalments (agreement_id, seq, due_on, amount_cents)"
            " VALUES (?, ?, ?, ?)",
            (agreement["id"], seq, due.isoformat(), amount_cents),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.instalment_add",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "seq": seq, "amount_cents": amount_cents},
        )
    return get_agreement(conn, code)


def remove_instalment(conn: sqlite3.Connection, actor: str, code: str, seq: int) -> dict[str, Any]:
    """Drop one scheduled instalment before activation locks the schedule."""
    agreement = _agreement_row(conn, code)
    _require_schedule_editable(agreement)
    with mutate(conn):
        removed = conn.execute(
            "DELETE FROM sponsorship_instalments WHERE agreement_id = ? AND seq = ?",
            (agreement["id"], seq),
        ).rowcount
        if not removed:
            raise NotFoundError(
                f"agreement {agreement['code']} has no instalment {seq}",
                code="instalment_not_found",
            )
        audit.record(
            conn,
            actor,
            "sponsorship.instalment_remove",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "seq": seq},
        )
    return get_agreement(conn, code)


def generate_instalments(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    count: int,
    first_due_on: str,
    interval_days: int = 30,
    replace: bool = False,
) -> dict[str, Any]:
    """Generate an equal instalment schedule summing exactly to the cash.

    Remainder cents land on the last instalment (see
    :func:`split_instalments`). Refuses to overwrite an existing
    schedule unless ``replace`` is set; every generated due date must
    sit within the instalment window around the term.
    """
    bounded_int(interval_days, "interval_days", minimum=1, maximum=366)
    agreement = _agreement_row(conn, code)
    _require_schedule_editable(agreement)
    cash = int(agreement["cash_cents"])
    if cash <= 0:
        raise StateError(
            f"agreement {agreement['code']} is all in-kind; no cash to schedule",
            code="no_cash_to_schedule",
        )
    amounts = split_instalments(cash, count)
    first = parse_date(first_due_on, "first_due_on")
    dues = [first + timedelta(days=interval_days * index) for index in range(count)]
    for due in dues:
        _require_instalment_window(agreement, due)
    existing = _scheduled_cents(conn, int(agreement["id"]))
    if existing and not replace:
        raise ConflictError(
            f"agreement {agreement['code']} already has a schedule;"
            " pass replace to regenerate it",
            code="schedule_exists",
        )
    with mutate(conn):
        conn.execute(
            "DELETE FROM sponsorship_instalments WHERE agreement_id = ?", (agreement["id"],)
        )
        for index, (due, amount) in enumerate(zip(dues, amounts, strict=True), start=1):
            conn.execute(
                "INSERT INTO sponsorship_instalments"
                " (agreement_id, seq, due_on, amount_cents) VALUES (?, ?, ?, ?)",
                (agreement["id"], index, due.isoformat(), amount),
            )
        audit.record(
            conn,
            actor,
            "sponsorship.instalments_generate",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "count": count, "cash_cents": cash},
        )
    return get_agreement(conn, code)


def _allocate_instalments(
    instalments: list[dict[str, Any]], net_paid_cents: int, as_of: date
) -> list[dict[str, Any]]:
    """Allocate net payments FIFO by sequence and derive instalment states.

    State priority: paid (fully allocated), then overdue (due date
    passed with money still owing, even if part-paid), then part_paid,
    then unpaid. Days overdue counts only while money is owing.
    """
    remaining = net_paid_cents
    allocated_rows: list[dict[str, Any]] = []
    for instalment in instalments:
        amount = int(instalment["amount_cents"])
        allocated = min(amount, max(0, remaining))
        remaining -= allocated
        outstanding = amount - allocated
        due = parse_date(str(instalment["due_on"]), "due_on")
        if outstanding == 0:
            state = "paid"
        elif due < as_of:
            state = "overdue"
        elif allocated > 0:
            state = "part_paid"
        else:
            state = "unpaid"
        row = dict(instalment)
        row["allocated_cents"] = allocated
        row["outstanding_cents"] = outstanding
        row["state"] = state
        row["days_overdue"] = (as_of - due).days if outstanding > 0 and due < as_of else 0
        allocated_rows.append(row)
    return allocated_rows


def list_instalments(
    conn: sqlite3.Connection, code: str, *, as_of: str | None = None
) -> list[dict[str, Any]]:
    """Instalments with FIFO payment allocation as of a date (default today)."""
    agreement = _agreement_row(conn, code)
    day = parse_date(as_of, "as_of") if as_of else moment(None).date()
    rows = rows_list(
        conn.execute(
            "SELECT i.*, a.code AS agreement_code FROM sponsorship_instalments i"
            " JOIN sponsorship_agreements a ON a.id = i.agreement_id"
            " WHERE i.agreement_id = ? ORDER BY i.seq",
            (agreement["id"],),
        ).fetchall()
    )
    _gross, _refunds, net = _cash_position(conn, int(agreement["id"]))
    return _allocate_instalments(rows, net, day)


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str = "payment",
    amount_cents: int,
    paid_on: str,
    reference: str,
    method: str = "bank_transfer",
    approved_by: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """Ledger a cash payment or an approved refund against an agreement.

    Payments land on signed, active, completed or terminated agreements
    (a terminated deal may still settle); draft, proposed and declined
    agreements take no money. Nothing overpays the cash total and a
    refund may not exceed net money paid. Refunds need a reason and an
    approver who is neither the agreement's creator nor the recorder.
    References are unique per agreement.
    """
    choice(kind, PAYMENT_KINDS, "kind")
    choice(method, PAYMENT_METHODS, "method")
    bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    agreement = _agreement_row(conn, code)
    if agreement["status"] not in PAYABLE_STATUSES:
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']};"
            " money moves only once it is signed",
            code="agreement_not_payable",
        )
    day = parse_date(paid_on, "paid_on")
    if agreement["signed_on"] is not None and day.isoformat() < str(agreement["signed_on"]):
        raise ValidationError("paid_on is before the signing date", code="bad_date_range")
    reference_label = clean_text(reference, "reference")
    _gross, _refunds, net = _cash_position(conn, int(agreement["id"]))
    approver = ""
    refund_reason = ""
    if kind == "payment":
        if net + amount_cents > int(agreement["cash_cents"]):
            raise ConflictError("payment would overpay the cash amount", code="overpayment")
    else:
        if amount_cents > net:
            raise ConflictError(
                "refund exceeds net money paid on this agreement", code="refund_exceeds_paid"
            )
        refund_reason = clean_text(reason, "reason")
        approver = clean_text(approved_by, "approved_by")
        if approver.lower() == str(agreement["created_by"]).lower():
            raise StateError(
                "the refund approver cannot be the agreement creator", code="self_approval"
            )
        if approver.lower() == actor.strip().lower():
            raise StateError(
                "the refund approver cannot be the person recording it",
                code="self_approval",
            )
    with mutate(conn):
        duplicate = conn.execute(
            "SELECT id FROM sponsorship_agreement_payments"
            " WHERE agreement_id = ? AND reference = ?",
            (agreement["id"], reference_label),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"reference {reference_label} is already ledgered on"
                f" agreement {agreement['code']}",
                code="payment_reference_exists",
            )
        cursor = conn.execute(
            "INSERT INTO sponsorship_agreement_payments"
            " (agreement_id, kind, amount_cents, method, reference, paid_on,"
            "  recorded_by, approved_by, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                agreement["id"],
                kind,
                amount_cents,
                method,
                reference_label,
                day.isoformat(),
                actor,
                approver,
                refund_reason,
            ),
        )
        audit.record(
            conn,
            actor,
            f"sponsorship.payment_{kind}",
            "sponsorship_agreement",
            int(agreement["id"]),
            {
                "code": agreement["code"],
                "payment_id": int(cursor.lastrowid or 0),
                "amount_cents": amount_cents,
                "reference": reference_label,
            },
        )
    return get_agreement(conn, code)


def list_payments(
    conn: sqlite3.Connection, code: str, *, kind: str | None = None
) -> list[dict[str, Any]]:
    """The payment ledger for one agreement, oldest first."""
    if kind is not None:
        choice(kind, PAYMENT_KINDS, "kind")
    agreement = _agreement_row(conn, code)
    rows = rows_list(
        conn.execute(
            "SELECT p.*, a.code AS agreement_code FROM sponsorship_agreement_payments p"
            " JOIN sponsorship_agreements a ON a.id = p.agreement_id"
            " WHERE p.agreement_id = ? ORDER BY p.paid_on, p.id",
            (agreement["id"],),
        ).fetchall()
    )
    if kind is not None:
        rows = [r for r in rows if r["kind"] == kind]
    return rows


# ------------------------------------------------------------------ renewals


def set_renewal_status(
    conn: sqlite3.Connection, actor: str, code: str, renewal_status: str
) -> dict[str, Any]:
    """Move an agreement along the renewal pipeline by hand.

    ``renewed`` is never set here -- only :func:`renew_agreement` sets
    it, by actually minting the successor. Draft/proposed/declined/
    terminated agreements have no renewal conversation to track.
    """
    choice(renewal_status, RENEWAL_STATUSES, "renewal_status")
    agreement = _agreement_row(conn, code)
    if agreement["status"] not in ("signed", "active", "completed"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']};"
            " renewal tracking starts once it is signed",
            code="renewal_not_applicable",
        )
    current = str(agreement["renewal_status"])
    if current == renewal_status:
        raise StateError(
            f"agreement {agreement['code']} renewal is already {renewal_status}",
            code="no_change",
        )
    if renewal_status == "renewed":
        raise StateError(
            "renewal_status 'renewed' is set by renewing, not by hand",
            code="renewed_by_hand",
        )
    if renewal_status not in RENEWAL_TRANSITIONS[current]:
        raise StateError(f"renewal cannot go {current} -> {renewal_status}", code="bad_transition")
    with mutate(conn):
        conn.execute(
            "UPDATE sponsorship_agreements SET renewal_status = ? WHERE id = ?",
            (renewal_status, agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.renewal_status",
            "sponsorship_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "from": current, "to": renewal_status},
        )
    return get_agreement(conn, code)


def renew_agreement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    new_code: str,
    term_start: str,
    term_end: str,
    uplift_bp: int = 0,
) -> dict[str, Any]:
    """Renew an agreement into a new draft successor with an uplift.

    The old agreement must be signed, active or completed and already
    in the renewal pipeline (in discussion or offered); it is marked
    renewed and can never renew twice. The new term must start after
    the old term ends. Cash and in-kind each rise by ``uplift_bp``
    (basis points, exact via :func:`apply_bp`), the headline floor is
    rechecked against the package's current headline, and the successor
    links back through ``renewed_from_id``. A withdrawn package is
    grandfathered for its own renewal; a blocked/lapsed sponsor is not.
    """
    bounded_int(uplift_bp, "uplift_bp", minimum=0, maximum=10_000)
    agreement = _agreement_row(conn, code)
    if agreement["status"] not in ("signed", "active", "completed"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']};"
            " only a signed, active or completed agreement renews",
            code="bad_transition",
        )
    if agreement["renewal_status"] not in ("in_discussion", "offered"):
        raise StateError(
            f"agreement {agreement['code']} renewal is {agreement['renewal_status']};"
            " put it in discussion or offer it before renewing",
            code="renewal_not_in_pipeline",
        )
    if agreement["sponsor_status"] in ("blocked", "lapsed"):
        raise StateError(
            f"sponsor {agreement['sponsor_code']} is {agreement['sponsor_status']}",
            code="sponsor_not_eligible",
        )
    successor_code = clean_code(new_code, "new agreement code")
    starts = parse_date(term_start, "term_start")
    ends = parse_date(term_end, "term_end")
    _old_starts, old_ends = _term(agreement)
    if starts <= old_ends:
        raise ValidationError(
            f"the renewal term must start after the old term ends ({old_ends.isoformat()})",
            code="renewal_term_overlaps",
        )
    if ends < starts:
        raise ValidationError("term_end is before term_start", code="bad_date_range")
    if (ends - starts).days > 3653:
        raise ValidationError("a term may not exceed ten years", code="term_too_long")
    package = _package_row(conn, str(agreement["package_code"]))
    cash = int(agreement["cash_cents"]) + apply_bp(int(agreement["cash_cents"]), uplift_bp)
    in_kind = int(agreement["in_kind_cents"]) + apply_bp(int(agreement["in_kind_cents"]), uplift_bp)
    total = _check_agreement_value(package, cash, in_kind)
    with mutate(conn):
        taken = conn.execute(
            "SELECT id FROM sponsorship_agreements WHERE code = ?", (successor_code,)
        ).fetchone()
        if taken is not None:
            raise ConflictError(
                f"sponsorship agreement {successor_code} already exists",
                code="agreement_exists",
            )
        cursor = conn.execute(
            "INSERT INTO sponsorship_agreements"
            " (code, sponsor_id, package_id, term_start, term_end, cash_cents,"
            "  in_kind_cents, total_cents, headline_snapshot_cents, created_by,"
            "  renewed_from_id, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                successor_code,
                agreement["sponsor_id"],
                agreement["package_id"],
                starts.isoformat(),
                ends.isoformat(),
                cash,
                in_kind,
                total,
                package["headline_value_cents"],
                actor,
                agreement["id"],
                f"Renewal of {agreement['code']}",
            ),
        )
        conn.execute(
            "UPDATE sponsorship_agreements SET renewal_status = 'renewed' WHERE id = ?",
            (agreement["id"],),
        )
        audit.record(
            conn,
            actor,
            "sponsorship.agreement_renew",
            "sponsorship_agreement",
            int(cursor.lastrowid or 0),
            {
                "code": successor_code,
                "renewed_from": agreement["code"],
                "uplift_bp": uplift_bp,
                "total_cents": total,
            },
        )
    view = get_agreement(conn, successor_code)
    view["uplift_bp"] = uplift_bp
    return view


# ------------------------------------------------------------------- reports


def valuation_report(conn: sqlite3.Connection, *, status: str | None = None) -> dict[str, Any]:
    """Cash + in-kind against benefits promised/delivered, per agreement.

    Rows carry the headline snapshot, discount against it, promised and
    delivered benefit value and the fulfilment rate; ``by_sponsor``
    rolls the same numbers up per sponsor. Declined agreements are
    excluded unless explicitly requested by status.
    """
    agreements = list_agreements(conn, status=status)
    if status is None:
        agreements = [a for a in agreements if a["status"] != "declined"]
    rows: list[dict[str, Any]] = []
    for agreement in agreements:
        rows.append(
            {
                "code": agreement["code"],
                "sponsor_code": agreement["sponsor_code"],
                "package_code": agreement["package_code"],
                "package_tier": agreement["package_tier"],
                "status": agreement["status"],
                "term_start": agreement["term_start"],
                "term_end": agreement["term_end"],
                "cash_cents": agreement["cash_cents"],
                "in_kind_cents": agreement["in_kind_cents"],
                "total_cents": agreement["total_cents"],
                "headline_snapshot_cents": agreement["headline_snapshot_cents"],
                "discount_bp": agreement["discount_bp"],
                "net_paid_cents": agreement["net_paid_cents"],
                "outstanding_cash_cents": agreement["outstanding_cash_cents"],
                "benefits_promised_value_cents": agreement["benefits_promised_value_cents"],
                "benefits_delivered_value_cents": agreement["benefits_delivered_value_cents"],
                "benefits_waived_value_cents": agreement["benefits_waived_value_cents"],
                "benefits_missed_value_cents": agreement["benefits_missed_value_cents"],
                "fulfilment_bp": agreement["fulfilment_bp"],
            }
        )
    by_sponsor: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = by_sponsor.setdefault(
            str(row["sponsor_code"]),
            {
                "sponsor_code": row["sponsor_code"],
                "agreements": 0,
                "total_cents": 0,
                "cash_cents": 0,
                "in_kind_cents": 0,
                "net_paid_cents": 0,
                "outstanding_cash_cents": 0,
                "benefits_promised_value_cents": 0,
                "benefits_delivered_value_cents": 0,
            },
        )
        bucket["agreements"] += 1
        for key in (
            "total_cents",
            "cash_cents",
            "in_kind_cents",
            "net_paid_cents",
            "outstanding_cash_cents",
            "benefits_promised_value_cents",
            "benefits_delivered_value_cents",
        ):
            bucket[key] += int(row[key])
    sponsor_rows = sorted(by_sponsor.values(), key=lambda b: str(b["sponsor_code"]))
    for bucket in sponsor_rows:
        promised = int(bucket["benefits_promised_value_cents"])
        bucket["fulfilment_bp"] = (
            int(bucket["benefits_delivered_value_cents"]) * 10_000 // promised if promised else 0
        )
    promised_total = sum(int(r["benefits_promised_value_cents"]) for r in rows)
    delivered_total = sum(int(r["benefits_delivered_value_cents"]) for r in rows)
    return {
        "rows": rows,
        "by_sponsor": sponsor_rows,
        "total_cents": sum(int(r["total_cents"]) for r in rows),
        "cash_cents": sum(int(r["cash_cents"]) for r in rows),
        "in_kind_cents": sum(int(r["in_kind_cents"]) for r in rows),
        "net_paid_cents": sum(int(r["net_paid_cents"]) for r in rows),
        "outstanding_cash_cents": sum(int(r["outstanding_cash_cents"]) for r in rows),
        "benefits_promised_value_cents": promised_total,
        "benefits_delivered_value_cents": delivered_total,
        "fulfilment_bp": delivered_total * 10_000 // promised_total if promised_total else 0,
    }


def pipeline_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Agreement count and value by lifecycle status, zero-filled."""
    by_status: dict[str, dict[str, int]] = {
        status: {"agreements": 0, "cash_cents": 0, "in_kind_cents": 0, "total_cents": 0}
        for status in AGREEMENT_STATUSES
    }
    for agreement in list_agreements(conn):
        bucket = by_status[str(agreement["status"])]
        bucket["agreements"] += 1
        bucket["cash_cents"] += int(agreement["cash_cents"])
        bucket["in_kind_cents"] += int(agreement["in_kind_cents"])
        bucket["total_cents"] += int(agreement["total_cents"])
    return {
        "by_status": by_status,
        "pipeline_value_cents": by_status["draft"]["total_cents"]
        + by_status["proposed"]["total_cents"],
        "committed_value_cents": by_status["signed"]["total_cents"]
        + by_status["active"]["total_cents"],
        "completed_value_cents": by_status["completed"]["total_cents"],
    }


def overdue_instalments_report(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """Instalments past due with money owing, FIFO allocation applied.

    Only signed/active/completed/terminated agreements can be chased;
    a draft's schedule is still a negotiation, not a debt.
    """
    day = parse_date(on, "on")
    rows: list[dict[str, Any]] = []
    for agreement in list_agreements(conn):
        if agreement["status"] not in PAYABLE_STATUSES:
            continue
        for instalment in list_instalments(conn, str(agreement["code"]), as_of=on):
            if instalment["state"] != "overdue":
                continue
            rows.append(
                {
                    "agreement_code": agreement["code"],
                    "sponsor_code": agreement["sponsor_code"],
                    "package_code": agreement["package_code"],
                    "agreement_status": agreement["status"],
                    "seq": instalment["seq"],
                    "due_on": instalment["due_on"],
                    "amount_cents": instalment["amount_cents"],
                    "allocated_cents": instalment["allocated_cents"],
                    "outstanding_cents": instalment["outstanding_cents"],
                    "days_overdue": instalment["days_overdue"],
                }
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["agreement_code"]), int(r["seq"])))
    return {
        "on": day.isoformat(),
        "rows": rows,
        "overdue_count": len(rows),
        "overdue_cents": sum(int(r["outstanding_cents"]) for r in rows),
    }


def benefits_due_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 30
) -> dict[str, Any]:
    """Overdue benefits and benefits falling due soon, on live agreements."""
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    day = parse_date(on, "on")
    horizon = day + timedelta(days=within_days)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = rows_list(
        conn.execute(
            "SELECT b.*, a.code AS agreement_code, a.status AS agreement_status,"
            " s.code AS sponsor_code"
            " FROM sponsorship_benefits b"
            " JOIN sponsorship_agreements a ON a.id = b.agreement_id"
            " JOIN sponsors s ON s.id = a.sponsor_id"
            " WHERE b.status IN ('promised', 'scheduled')"
            " AND a.status IN ('signed', 'active')"
            " ORDER BY b.due_on, b.id"
        ).fetchall()
    )
    for row in rows:
        due = parse_date(str(row["due_on"]), "due_on")
        remaining = int(row["quantity"]) - int(row["delivered_quantity"])
        entry = {
            "benefit_id": row["id"],
            "agreement_code": row["agreement_code"],
            "sponsor_code": row["sponsor_code"],
            "kind": row["kind"],
            "description": row["description"],
            "status": row["status"],
            "due_on": row["due_on"],
            "scheduled_on": row["scheduled_on"],
            "remaining_quantity": remaining,
            "remaining_value_cents": remaining * int(row["unit_value_cents"]),
        }
        if due < day:
            entry["days_overdue"] = (day - due).days
            overdue.append(entry)
        elif due <= horizon:
            entry["days_until_due"] = (due - day).days
            due_soon.append(entry)
    return {
        "on": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "due_soon": due_soon,
        "overdue_count": len(overdue),
        "overdue_value_cents": sum(int(r["remaining_value_cents"]) for r in overdue),
        "due_soon_count": len(due_soon),
    }


def expiry_report(conn: sqlite3.Connection, *, on: str, within_days: int = 90) -> dict[str, Any]:
    """Signed/active agreements ending within N days, renewal not secured.

    Agreements already past their term end but still marked active are
    included with a negative ``days_to_end`` -- they need completing or
    renewing, not silence.
    """
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    day = parse_date(on, "on")
    horizon = day + timedelta(days=within_days)
    rows: list[dict[str, Any]] = []
    for agreement in list_agreements(conn):
        if agreement["status"] not in HOLDING_STATUSES:
            continue
        if agreement["renewal_status"] == "renewed":
            continue
        _starts, ends = _term(agreement)
        if ends > horizon:
            continue
        rows.append(
            {
                "code": agreement["code"],
                "sponsor_code": agreement["sponsor_code"],
                "package_code": agreement["package_code"],
                "package_tier": agreement["package_tier"],
                "status": agreement["status"],
                "term_start": agreement["term_start"],
                "term_end": agreement["term_end"],
                "days_to_end": (ends - day).days,
                "total_cents": agreement["total_cents"],
                "renewal_status": agreement["renewal_status"],
            }
        )
    rows.sort(key=lambda r: (str(r["term_end"]), str(r["code"])))
    return {
        "on": day.isoformat(),
        "within_days": within_days,
        "rows": rows,
        "expiring_count": len(rows),
        "expiring_value_cents": sum(int(r["total_cents"]) for r in rows),
    }


def sponsor_summary_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Every sponsor with committed, pipeline, paid and outstanding money."""
    rows: list[dict[str, Any]] = []
    for sponsor in list_sponsors(conn):
        agreements = [a for a in list_agreements(conn) if a["sponsor_code"] == sponsor["code"]]
        live = [a for a in agreements if a["status"] in ("signed", "active", "completed")]
        rows.append(
            {
                "code": sponsor["code"],
                "name": sponsor["name"],
                "sector": sponsor["sector"],
                "status": sponsor["status"],
                "agreements": sponsor["agreements"],
                "live_agreements": len([a for a in agreements if a["status"] in HOLDING_STATUSES]),
                "committed_cents": sponsor["committed_cents"],
                "pipeline_cents": sponsor["pipeline_cents"],
                "net_paid_cents": sum(int(a["net_paid_cents"]) for a in live),
                "outstanding_cash_cents": sum(int(a["outstanding_cash_cents"]) for a in live),
                "benefits_delivered_value_cents": sum(
                    int(a["benefits_delivered_value_cents"]) for a in live
                ),
                "benefits_promised_value_cents": sum(
                    int(a["benefits_promised_value_cents"]) for a in live
                ),
            }
        )
    return {
        "rows": rows,
        "sponsors": len(rows),
        "committed_cents": sum(int(r["committed_cents"]) for r in rows),
        "pipeline_cents": sum(int(r["pipeline_cents"]) for r in rows),
        "outstanding_cash_cents": sum(int(r["outstanding_cash_cents"]) for r in rows),
    }


def digest(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """One-screen sponsorship position as of a date."""
    day = parse_date(on, "on")
    pipeline = pipeline_report(conn)
    overdue = overdue_instalments_report(conn, on=on)
    benefits = benefits_due_report(conn, on=on, within_days=30)
    expiry = expiry_report(conn, on=on, within_days=90)
    valuation = valuation_report(conn, status="active")
    signed = valuation_report(conn, status="signed")
    promised = int(valuation["benefits_promised_value_cents"]) + int(
        signed["benefits_promised_value_cents"]
    )
    delivered = int(valuation["benefits_delivered_value_cents"]) + int(
        signed["benefits_delivered_value_cents"]
    )
    return {
        "on": day.isoformat(),
        "by_status": pipeline["by_status"],
        "pipeline_value_cents": pipeline["pipeline_value_cents"],
        "committed_value_cents": pipeline["committed_value_cents"],
        "overdue_instalment_count": overdue["overdue_count"],
        "overdue_instalment_cents": overdue["overdue_cents"],
        "overdue_benefit_count": benefits["overdue_count"],
        "overdue_benefit_value_cents": benefits["overdue_value_cents"],
        "benefits_due_soon_count": benefits["due_soon_count"],
        "expiring_90d_count": expiry["expiring_count"],
        "expiring_90d_value_cents": expiry["expiring_value_cents"],
        "live_fulfilment_bp": delivered * 10_000 // promised if promised else 0,
    }
