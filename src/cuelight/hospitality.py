"""Corporate hospitality and premium packages.

The hospitality desk sells a **space** (suite, lounge, private bar at a
venue) bundled with a **package** (per-person price, tier, what is
included, guest limits, an optional production link and a validity
window) to a client organisation for one real box-office performance.
This is distinct from concessions (bar sales), venue hire (the room
alone), group bookings (blocks of seats) and patron giving: here the
unit sold is a hosted party around a performance, with catering-style
deadlines and corporate payment terms. Money is integer USD cents;
percentages are basis points.

A **booking** snapshots the per-person price, space hire fee and tax
rate, so later package/space price changes never reprice a sold party.
Its total is ``guests * per-person + hire fee + active add-ons`` plus
tax on that subtotal. Lifecycle: ``enquiry`` (no space held) ->
``provisional`` (space held until a hold-expiry date) -> ``confirmed``
(deposit paid in full) -> ``fulfilled`` / ``no_show``, with
``cancelled`` reachable from any live state. One space hosts at most
one held/confirmed party per performance; enquiries compete freely
and expired provisional holds stop blocking the space.

**Payments** are a ledger (deposit / balance / refund, method and
reference each). Deposit entries cannot exceed the deposit due,
balance entries wait until the deposit is met (or settle in full),
nothing overpays the total, and every refund needs a reason and an
approver who is neither the booker nor the person recording it.
Cancelling refunds a tiered share of what was paid by days before
the performance (90% at 30+ days, 50% at 14-29, 25% at 7-13, nothing
inside a week), computed exactly in cents, and raises a credit note
when money is due back.

**Add-ons** (champagne, programmes, parking passes, a host) snapshot
their unit price and reprice the booking; **dietary/access
requirements** count guests and can never exceed the party size.
Guest numbers lock a set number of days before the performance:
inside that window changes need a named manager override who is not
the booker. A price change may not drop the total below what has
already been paid -- refund the difference first (an approved
adjustment refund), then reduce. Once a live **invoice** exists the
price is frozen until the invoice is voided, so finance and the
booking can never disagree; invoice numbers sequence per year and an
invoice marks itself paid when payments cover it.

Reports: the bookings pipeline, recognised revenue by package, space
and performance month, deposits outstanding and overdue balances,
space utilisation against the venue's performances, cancellation
refunds by policy tier, and a digest.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, boxoffice, productions, records, venues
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

SPACE_KINDS = ("suite", "lounge", "private_bar", "other")
SPACE_STATUSES = ("open", "maintenance", "closed")
PACKAGE_TIERS = ("standard", "premium", "vip")
PACKAGE_STATUSES = ("draft", "on_sale", "withdrawn")
BOOKING_STATUSES = (
    "enquiry",
    "provisional",
    "confirmed",
    "fulfilled",
    "cancelled",
    "no_show",
)
PAYMENT_KINDS = ("deposit", "balance", "refund")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "other")
ADDON_KINDS = ("champagne", "programmes", "parking_passes", "host", "other")
REQUIREMENT_KINDS = ("dietary", "access", "other")
INVOICE_KINDS = ("invoice", "credit_note")
INVOICE_STATUSES = ("issued", "paid", "credited", "void")
# Cancellation refund tiers: (minimum days before performance, bp of paid).
REFUND_TIERS = ((30, 9000), (14, 5000), (7, 2500), (0, 0))
LIVE_BOOKING_STATUSES = ("enquiry", "provisional", "confirmed")
RECOGNISED_STATUSES = ("confirmed", "fulfilled", "no_show")
MAX_MONEY_CENTS = 100_000_000

# Generic row fetch is only ever used through this allowlist, so a table
# or column name can never be smuggled in from caller input.
_FETCHABLE: dict[str, frozenset[str]] = {
    "hospitality_packages": frozenset({"code"}),
    "hospitality_bookings": frozenset({"code"}),
    "hospitality_invoices": frozenset({"number"}),
}


def _row_by(conn: sqlite3.Connection, table: str, column: str, value: str) -> dict[str, Any] | None:
    """Fetch one row by an allowlisted table/column, or ``None``."""
    records.require_identifier(table, frozenset(_FETCHABLE), "table")
    records.require_identifier(column, _FETCHABLE[table], "column")
    row = conn.execute(f"SELECT * FROM {table} WHERE {column} = ?", (value,)).fetchone()
    return dict(row) if row is not None else None


def refund_policy_bp(days_before: int) -> int:
    """Share of money paid refundable when cancelling ``days_before`` out."""
    for minimum, bp in REFUND_TIERS:
        if days_before >= minimum:
            return bp
    return 0


def _space_row(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT s.*, v.code AS venue_code FROM hospitality_spaces s"
        " JOIN venues v ON v.id = s.venue_id WHERE s.venue_id = ? AND s.code = ?",
        (venue["id"], clean_code(code, "space code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"hospitality space {code} not found at venue {venue_code}",
            code="space_not_found",
        )
    return dict(row)


def _package_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = _row_by(conn, "hospitality_packages", "code", clean_code(code, "package code"))
    if row is None:
        raise NotFoundError(f"hospitality package {code} not found", code="package_not_found")
    production_code = None
    if row["production_id"] is not None:
        found = conn.execute(
            "SELECT code FROM productions WHERE id = ?", (row["production_id"],)
        ).fetchone()
        production_code = str(found["code"]) if found else None
    row["production_code"] = production_code
    return row


def _booking_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, s.code AS space_code, v.code AS venue_code,"
        " p.code AS package_code, p.tier AS package_tier,"
        " pf.starts_at AS performance_starts_at, pf.status AS performance_status,"
        " pr.code AS production_code"
        " FROM hospitality_bookings b"
        " JOIN hospitality_spaces s ON s.id = b.space_id"
        " JOIN venues v ON v.id = s.venue_id"
        " JOIN hospitality_packages p ON p.id = b.package_id"
        " JOIN performances pf ON pf.id = b.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " WHERE b.code = ?",
        (clean_code(code, "booking code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"hospitality booking {code} not found", code="booking_not_found")
    return dict(row)


def _paid_totals(conn: sqlite3.Connection, booking_id: int) -> tuple[int, int, int]:
    """(gross paid, refunds paid, net paid) for one booking, in cents."""
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind IN ('deposit', 'balance')"
        " THEN amount_cents ELSE 0 END), 0) AS gross,"
        " COALESCE(SUM(CASE WHEN kind = 'refund' THEN amount_cents ELSE 0 END), 0)"
        " AS refunds FROM hospitality_payments WHERE booking_id = ?",
        (booking_id,),
    ).fetchone()
    gross, refunds = int(row["gross"]), int(row["refunds"])
    return gross, refunds, gross - refunds


def _addons_total(conn: sqlite3.Connection, booking_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(total_cents), 0) AS total FROM hospitality_addons"
        " WHERE booking_id = ? AND status = 'active'",
        (booking_id,),
    ).fetchone()
    return int(row["total"])


def _prospective_total(
    booking: dict[str, Any], *, guests: int, addons_cents: int
) -> tuple[int, int, int]:
    """(subtotal, tax, total) a booking would carry at these numbers."""
    subtotal = (
        guests * int(booking["price_per_person_cents"])
        + int(booking["hire_fee_cents"])
        + addons_cents
    )
    tax = apply_bp(subtotal, int(booking["tax_bp"]))
    return subtotal, tax, subtotal + tax


def _reprice(conn: sqlite3.Connection, booking: dict[str, Any]) -> None:
    """Rewrite a booking's money columns from its current inputs.

    Call inside :func:`cuelight.db.mutate`, after the guest/add-on
    change that prompted it has been applied.
    """
    fresh = _booking_row(conn, str(booking["code"]))
    subtotal, tax, total = _prospective_total(
        fresh, guests=int(fresh["guests"]), addons_cents=_addons_total(conn, int(fresh["id"]))
    )
    conn.execute(
        "UPDATE hospitality_bookings SET subtotal_cents = ?, tax_cents = ?,"
        " total_cents = ? WHERE id = ?",
        (subtotal, tax, total, fresh["id"]),
    )


def _live_invoice(conn: sqlite3.Connection, booking_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM hospitality_invoices WHERE booking_id = ?"
        " AND kind = 'invoice' AND status IN ('issued', 'paid')",
        (booking_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def _performance_date(booking: dict[str, Any]) -> date:
    return parse_date(str(booking["performance_starts_at"])[:10], "performance date")


def _final_numbers_deadline(booking: dict[str, Any]) -> date:
    return _performance_date(booking) - timedelta(days=int(booking["final_numbers_days"]))


def _check_price_change_allowed(conn: sqlite3.Connection, booking: dict[str, Any]) -> None:
    if booking["status"] not in LIVE_BOOKING_STATUSES:
        raise StateError(
            f"booking {booking['code']} is {booking['status']}; its price is closed",
            code="booking_closed",
        )
    invoice = _live_invoice(conn, int(booking["id"]))
    if invoice is not None:
        raise StateError(
            f"booking {booking['code']} has live invoice {invoice['number']};"
            " void it before changing guests or add-ons",
            code="invoice_live",
        )


def _check_final_lock(booking: dict[str, Any], *, on: date, manager_override: str) -> None:
    """Inside the final-numbers window, changes need a manager override."""
    deadline = _final_numbers_deadline(booking)
    if on <= deadline:
        return
    if not manager_override.strip():
        raise StateError(
            f"final numbers locked on {deadline.isoformat()} for booking"
            f" {booking['code']}; a manager override is required",
            code="final_numbers_locked",
        )
    override = clean_text(manager_override, "manager_override")
    if override.lower() == str(booking["booked_by"]).lower():
        raise StateError("the manager override cannot be the booker", code="self_approval")


def _check_separation(approver: str, booking: dict[str, Any], actor: str, what: str) -> str:
    """An approver must be neither the booker nor the recording actor."""
    name = clean_text(approver, "approved_by")
    if name.lower() == str(booking["booked_by"]).lower():
        raise StateError(f"the {what} approver cannot be the booker", code="self_approval")
    if name.lower() == actor.strip().lower():
        raise StateError(
            f"the {what} approver cannot be the person recording it",
            code="self_approval",
        )
    return name


def _check_space_conflict(
    conn: sqlite3.Connection,
    *,
    space_id: int,
    performance_id: int,
    exclude_booking_id: int | None,
    as_of: date,
) -> None:
    """Refuse a second held/confirmed party in one space per performance.

    Enquiries never block; a provisional hold blocks only while it is
    unexpired at ``as_of``.
    """
    rows = conn.execute(
        "SELECT id, code, status, hold_expires_on FROM hospitality_bookings"
        " WHERE space_id = ? AND performance_id = ?"
        " AND status IN ('provisional', 'confirmed', 'fulfilled', 'no_show')",
        (space_id, performance_id),
    ).fetchall()
    for row in rows:
        if exclude_booking_id is not None and int(row["id"]) == exclude_booking_id:
            continue
        if row["status"] == "provisional" and str(row["hold_expires_on"]) < as_of.isoformat():
            continue
        raise ConflictError(
            f"space already held by booking {row['code']} ({row['status']})"
            " for this performance",
            code="space_double_booked",
        )


def _check_guests(package: dict[str, Any], space: dict[str, Any], guests: int) -> None:
    bounded_int(guests, "guests", minimum=1, maximum=10_000)
    if guests < int(package["min_guests"]) or guests > int(package["max_guests"]):
        raise ValidationError(
            f"package {package['code']} takes {package['min_guests']}-"
            f"{package['max_guests']} guests, not {guests}",
            code="guests_outside_package",
        )
    if guests > int(space["capacity"]):
        raise ValidationError(
            f"space {space['code']} holds {space['capacity']} guests, not {guests}",
            code="guests_over_capacity",
        )


# ------------------------------------------------------------------- spaces


def add_space(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    code: str,
    name: str,
    kind: str = "suite",
    capacity: int,
    hire_fee_cents: int = 0,
) -> dict[str, Any]:
    """Register a hospitality space at a venue."""
    choice(kind, SPACE_KINDS, "kind")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        space_code = clean_code(code, "space code")
        bounded_int(capacity, "capacity", minimum=1, maximum=10_000)
        bounded_int(hire_fee_cents, "hire_fee_cents", minimum=0, maximum=MAX_MONEY_CENTS)
        if conn.execute(
            "SELECT id FROM hospitality_spaces WHERE venue_id = ? AND code = ?",
            (venue["id"], space_code),
        ).fetchone():
            raise ConflictError(
                f"space {space_code} already exists at {venue['code']}",
                code="space_exists",
            )
        cursor = conn.execute(
            "INSERT INTO hospitality_spaces"
            " (venue_id, code, name, kind, capacity, hire_fee_cents)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (venue["id"], space_code, clean_text(name, "name"), kind, capacity, hire_fee_cents),
        )
        audit.record(
            conn,
            actor,
            "hospitality.space_add",
            "hospitality_space",
            int(cursor.lastrowid or 0),
            {"venue": venue["code"], "code": space_code, "capacity": capacity},
        )
    return get_space(conn, venue_code, space_code)


def get_space(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    """One space with its live booking count and recognised revenue."""
    row = _space_row(conn, venue_code, code)
    totals = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status IN ('enquiry', 'provisional', 'confirmed')"
        " THEN 1 ELSE 0 END), 0) AS live,"
        " COALESCE(SUM(CASE WHEN status IN ('confirmed', 'fulfilled', 'no_show')"
        " THEN total_cents ELSE 0 END), 0) AS revenue"
        " FROM hospitality_bookings WHERE space_id = ?",
        (row["id"],),
    ).fetchone()
    row["live_bookings"] = int(totals["live"])
    row["recognised_revenue_cents"] = int(totals["revenue"])
    return row


def list_spaces(
    conn: sqlite3.Connection, venue_code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Spaces at a venue, optionally filtered by status."""
    if status is not None:
        choice(status, SPACE_STATUSES, "status")
    venue = venues.get_venue(conn, venue_code)
    rows = conn.execute(
        "SELECT code FROM hospitality_spaces WHERE venue_id = ? ORDER BY code",
        (venue["id"],),
    ).fetchall()
    spaces = [get_space(conn, venue_code, str(r["code"])) for r in rows]
    if status is not None:
        spaces = [s for s in spaces if s["status"] == status]
    return spaces


def set_space_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, code: str, status: str
) -> dict[str, Any]:
    """Open, maintain or close a space; live holds block taking it away."""
    choice(status, SPACE_STATUSES, "status")
    with mutate(conn):
        space = _space_row(conn, venue_code, code)
        if space["status"] == status:
            raise StateError(f"space {space['code']} is already {status}", code="no_change")
        if status != "open":
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM hospitality_bookings"
                " WHERE space_id = ? AND status IN ('provisional', 'confirmed')",
                (space["id"],),
            ).fetchone()["n"]
            if live:
                raise StateError(
                    f"space {space['code']} still holds {live} live booking(s);"
                    " fulfil or cancel them first",
                    code="space_has_live_bookings",
                )
        conn.execute("UPDATE hospitality_spaces SET status = ? WHERE id = ?", (status, space["id"]))
        audit.record(
            conn,
            actor,
            "hospitality.space_status",
            "hospitality_space",
            int(space["id"]),
            {"code": space["code"], "from": space["status"], "to": status},
        )
    return get_space(conn, venue_code, code)


def set_space_hire_fee(
    conn: sqlite3.Connection, actor: str, venue_code: str, code: str, hire_fee_cents: int
) -> dict[str, Any]:
    """Change the hire fee; existing bookings keep their snapshot."""
    bounded_int(hire_fee_cents, "hire_fee_cents", minimum=0, maximum=MAX_MONEY_CENTS)
    with mutate(conn):
        space = _space_row(conn, venue_code, code)
        conn.execute(
            "UPDATE hospitality_spaces SET hire_fee_cents = ? WHERE id = ?",
            (hire_fee_cents, space["id"]),
        )
        audit.record(
            conn,
            actor,
            "hospitality.space_hire_fee",
            "hospitality_space",
            int(space["id"]),
            {"code": space["code"], "from": space["hire_fee_cents"], "to": hire_fee_cents},
        )
    return get_space(conn, venue_code, code)


# ----------------------------------------------------------------- packages


def add_package(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    tier: str = "standard",
    price_per_person_cents: int,
    includes: str = "",
    min_guests: int = 1,
    max_guests: int,
    production_code: str = "",
    valid_from: str,
    valid_to: str = "",
    tax_bp: int = 0,
) -> dict[str, Any]:
    """Register a hospitality package (draft until put on sale)."""
    choice(tier, PACKAGE_TIERS, "tier")
    package_code = clean_code(code, "package code")
    bounded_int(
        price_per_person_cents, "price_per_person_cents", minimum=0, maximum=MAX_MONEY_CENTS
    )
    bounded_int(min_guests, "min_guests", minimum=1, maximum=10_000)
    bounded_int(max_guests, "max_guests", minimum=1, maximum=10_000)
    if max_guests < min_guests:
        raise ValidationError("max_guests is below min_guests", code="bad_guest_range")
    bounded_int(tax_bp, "tax_bp", minimum=0, maximum=10_000)
    starts = parse_date(valid_from, "valid_from")
    ends = parse_date(valid_to, "valid_to") if valid_to else None
    if ends is not None and ends < starts:
        raise ValidationError("valid_to is before valid_from", code="bad_date_range")
    with mutate(conn):
        production = productions.get_production(conn, production_code) if production_code else None
        if _row_by(conn, "hospitality_packages", "code", package_code) is not None:
            raise ConflictError(f"package {package_code} already exists", code="package_exists")
        cursor = conn.execute(
            "INSERT INTO hospitality_packages"
            " (code, name, tier, price_per_person_cents, includes, min_guests,"
            " max_guests, production_id, valid_from, valid_to, tax_bp)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                package_code,
                clean_text(name, "name"),
                tier,
                price_per_person_cents,
                clean_text(includes, "includes", max_length=1000, allow_empty=True),
                min_guests,
                max_guests,
                production["id"] if production else None,
                starts.isoformat(),
                ends.isoformat() if ends else None,
                tax_bp,
            ),
        )
        audit.record(
            conn,
            actor,
            "hospitality.package_add",
            "hospitality_package",
            int(cursor.lastrowid or 0),
            {"code": package_code, "tier": tier},
        )
    return get_package(conn, package_code)


def get_package(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One package with booking counts by recognition."""
    row = _package_row(conn, code)
    totals = conn.execute(
        "SELECT COUNT(*) AS bookings,"
        " COALESCE(SUM(CASE WHEN status IN ('confirmed', 'fulfilled', 'no_show')"
        " THEN total_cents ELSE 0 END), 0) AS revenue"
        " FROM hospitality_bookings WHERE package_id = ?",
        (row["id"],),
    ).fetchone()
    row["bookings"] = int(totals["bookings"])
    row["recognised_revenue_cents"] = int(totals["revenue"])
    return row


def list_packages(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    tier: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """Packages, optionally filtered."""
    if status is not None:
        choice(status, PACKAGE_STATUSES, "status")
    if tier is not None:
        choice(tier, PACKAGE_TIERS, "tier")
    rows = conn.execute("SELECT code FROM hospitality_packages ORDER BY code").fetchall()
    packages = [get_package(conn, str(r["code"])) for r in rows]
    if status is not None:
        packages = [p for p in packages if p["status"] == status]
    if tier is not None:
        packages = [p for p in packages if p["tier"] == tier]
    if production_code is not None:
        wanted = clean_code(production_code, "production code")
        packages = [p for p in packages if p["production_code"] == wanted]
    return packages


def set_package_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Put on sale or withdraw a package; it never returns to draft."""
    choice(status, PACKAGE_STATUSES, "status")
    with mutate(conn):
        package = _package_row(conn, code)
        if package["status"] == status:
            raise StateError(f"package {package['code']} is already {status}", code="no_change")
        if status == "draft":
            raise StateError("a package cannot return to draft", code="no_return_to_draft")
        conn.execute(
            "UPDATE hospitality_packages SET status = ? WHERE id = ?", (status, package["id"])
        )
        audit.record(
            conn,
            actor,
            "hospitality.package_status",
            "hospitality_package",
            int(package["id"]),
            {"code": package["code"], "from": package["status"], "to": status},
        )
    return get_package(conn, code)


def set_package_price(
    conn: sqlite3.Connection, actor: str, code: str, price_per_person_cents: int
) -> dict[str, Any]:
    """Change the per-person price; existing bookings keep their snapshot."""
    bounded_int(
        price_per_person_cents, "price_per_person_cents", minimum=0, maximum=MAX_MONEY_CENTS
    )
    with mutate(conn):
        package = _package_row(conn, code)
        conn.execute(
            "UPDATE hospitality_packages SET price_per_person_cents = ? WHERE id = ?",
            (price_per_person_cents, package["id"]),
        )
        audit.record(
            conn,
            actor,
            "hospitality.package_price",
            "hospitality_package",
            int(package["id"]),
            {
                "code": package["code"],
                "from": package["price_per_person_cents"],
                "to": price_per_person_cents,
            },
        )
    return get_package(conn, code)


# ----------------------------------------------------------------- bookings


def _booking_summary(conn: sqlite3.Connection, booking: dict[str, Any]) -> dict[str, Any]:
    """A booking row plus its computed money and deadline fields."""
    gross, refunds, net = _paid_totals(conn, int(booking["id"]))
    view = dict(booking)
    view["performance_date"] = _performance_date(booking).isoformat()
    view["final_numbers_deadline"] = _final_numbers_deadline(booking).isoformat()
    view["addons_cents"] = _addons_total(conn, int(booking["id"]))
    view["deposit_due_cents"] = apply_bp(int(booking["total_cents"]), int(booking["deposit_bp"]))
    view["gross_paid_cents"] = gross
    view["refunds_paid_cents"] = refunds
    view["paid_cents"] = net
    view["balance_cents"] = int(booking["total_cents"]) - net
    view["deposit_shortfall_cents"] = max(0, view["deposit_due_cents"] - net)
    view["refund_outstanding_cents"] = max(0, int(booking["refund_due_cents"]) - refunds)
    return view


def get_booking(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One booking with add-ons, requirements, payments and invoices."""
    view = _booking_summary(conn, _booking_row(conn, code))
    booking_id = int(view["id"])
    view["addons"] = rows_list(
        conn.execute(
            "SELECT * FROM hospitality_addons WHERE booking_id = ? ORDER BY id",
            (booking_id,),
        ).fetchall()
    )
    view["requirements"] = rows_list(
        conn.execute(
            "SELECT * FROM hospitality_requirements WHERE booking_id = ?" " ORDER BY kind, label",
            (booking_id,),
        ).fetchall()
    )
    view["payments"] = rows_list(
        conn.execute(
            "SELECT * FROM hospitality_payments WHERE booking_id = ?" " ORDER BY paid_on, id",
            (booking_id,),
        ).fetchall()
    )
    view["invoices"] = rows_list(
        conn.execute(
            "SELECT * FROM hospitality_invoices WHERE booking_id = ? ORDER BY id",
            (booking_id,),
        ).fetchall()
    )
    return view


def list_bookings(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    venue_code: str | None = None,
    package_code: str | None = None,
    organisation: str | None = None,
) -> list[dict[str, Any]]:
    """Booking summaries, optionally filtered (organisation is a substring)."""
    if status is not None:
        choice(status, BOOKING_STATUSES, "status")
    rows = conn.execute(
        "SELECT code FROM hospitality_bookings ORDER BY balance_due_on, code"
    ).fetchall()
    views = [_booking_summary(conn, _booking_row(conn, str(r["code"]))) for r in rows]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    if venue_code is not None:
        wanted = clean_code(venue_code, "venue code")
        views = [v for v in views if v["venue_code"] == wanted]
    if package_code is not None:
        wanted_package = clean_code(package_code, "package code")
        views = [v for v in views if v["package_code"] == wanted_package]
    if organisation is not None:
        needle = organisation.strip().lower()
        views = [v for v in views if needle in str(v["organisation"]).lower()]
    return views


def create_booking(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    space_code: str,
    package_code: str,
    performance_id: int,
    organisation: str,
    contact_name: str,
    guests: int,
    deposit_due_on: str,
    balance_due_on: str,
    contact_email: str = "",
    enquiry_on: str | None = None,
    deposit_bp: int = 2500,
    booked_by: str = "",
    final_numbers_days: int = 7,
    notes: str = "",
) -> dict[str, Any]:
    """Open an enquiry: price snapshotted, space not yet held.

    The performance is a real box-office performance (integer id); the
    space must sit at that performance's venue, a production-linked
    package must match the performance's production, and the
    performance date must fall inside the package validity window.
    Deposit and balance deadlines must run in order and the balance
    must fall due before the performance.
    """
    booking_code = clean_code(code, "booking code")
    with mutate(conn):
        space = _space_row(conn, venue_code, space_code)
        if space["status"] != "open":
            raise StateError(f"space {space['code']} is {space['status']}", code="space_not_open")
        package = _package_row(conn, package_code)
        if package["status"] != "on_sale":
            raise StateError(
                f"package {package['code']} is {package['status']}, not on sale",
                code="package_not_on_sale",
            )
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] not in ("scheduled", "on_sale"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_not_bookable",
            )
        if performance["venue_code"] != space["venue_code"]:
            raise ConflictError(
                f"space {space['code']} is at {space['venue_code']} but performance"
                f" #{performance_id} plays {performance['venue_code']}",
                code="space_venue_mismatch",
            )
        if package["production_id"] is not None and int(package["production_id"]) != int(
            performance["production_id"]
        ):
            raise ConflictError(
                f"package {package['code']} is tied to {package['production_code']},"
                f" not {performance['production_code']}",
                code="package_production_mismatch",
            )
        performance_day = parse_date(str(performance["starts_at"])[:10], "performance date")
        if performance_day.isoformat() < str(package["valid_from"]) or (
            package["valid_to"] is not None
            and performance_day.isoformat() > str(package["valid_to"])
        ):
            raise ValidationError(
                f"performance on {performance_day.isoformat()} is outside package"
                f" {package['code']} validity ({package['valid_from']} to"
                f" {package['valid_to'] or 'open'})",
                code="outside_package_validity",
            )
        _check_guests(package, space, guests)
        bounded_int(deposit_bp, "deposit_bp", minimum=0, maximum=10_000)
        bounded_int(final_numbers_days, "final_numbers_days", minimum=0, maximum=90)
        enquired = parse_date(enquiry_on, "enquiry_on") if enquiry_on else moment(None).date()
        deposit_due = parse_date(deposit_due_on, "deposit_due_on")
        balance_due = parse_date(balance_due_on, "balance_due_on")
        if enquired > performance_day:
            raise ValidationError(
                "enquiry_on is after the performance", code="enquiry_after_performance"
            )
        if deposit_due < enquired:
            raise ValidationError("deposit_due_on is before the enquiry", code="bad_date_range")
        if balance_due < deposit_due:
            raise ValidationError("balance_due_on is before deposit_due_on", code="bad_date_range")
        if balance_due >= performance_day:
            raise ValidationError(
                "balance must fall due before the performance date",
                code="balance_due_too_late",
            )
        snapshot = {
            "price_per_person_cents": int(package["price_per_person_cents"]),
            "hire_fee_cents": int(space["hire_fee_cents"]),
            "tax_bp": int(package["tax_bp"]),
        }
        subtotal, tax, total = _prospective_total(snapshot, guests=guests, addons_cents=0)
        booker = clean_text(booked_by, "booked_by", allow_empty=True) or actor
        if _row_by(conn, "hospitality_bookings", "code", booking_code) is not None:
            raise ConflictError(f"booking {booking_code} already exists", code="booking_exists")
        cursor = conn.execute(
            "INSERT INTO hospitality_bookings"
            " (code, space_id, package_id, performance_id, organisation,"
            " contact_name, contact_email, guests, booked_by, enquiry_on,"
            " deposit_bp, deposit_due_on, balance_due_on,"
            " price_per_person_cents, hire_fee_cents, tax_bp,"
            " subtotal_cents, tax_cents, total_cents, final_numbers_days, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                booking_code,
                space["id"],
                package["id"],
                performance_id,
                clean_text(organisation, "organisation"),
                clean_text(contact_name, "contact_name"),
                clean_email(contact_email, "contact_email") if contact_email else "",
                guests,
                booker,
                enquired.isoformat(),
                deposit_bp,
                deposit_due.isoformat(),
                balance_due.isoformat(),
                snapshot["price_per_person_cents"],
                snapshot["hire_fee_cents"],
                snapshot["tax_bp"],
                subtotal,
                tax,
                total,
                final_numbers_days,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "hospitality.booking_enquiry",
            "hospitality_booking",
            int(cursor.lastrowid or 0),
            {
                "code": booking_code,
                "space": space["code"],
                "package": package["code"],
                "performance_id": performance_id,
                "guests": guests,
                "total_cents": total,
            },
        )
    return get_booking(conn, booking_code)


def _check_still_bookable(conn: sqlite3.Connection, booking: dict[str, Any]) -> None:
    """Space open, package on sale and performance live, at hold/confirm."""
    space = _space_row(conn, str(booking["venue_code"]), str(booking["space_code"]))
    if space["status"] != "open":
        raise StateError(f"space {space['code']} is {space['status']}", code="space_not_open")
    package = _package_row(conn, str(booking["package_code"]))
    if package["status"] != "on_sale":
        raise StateError(
            f"package {package['code']} is {package['status']}, not on sale",
            code="package_not_on_sale",
        )
    performance = boxoffice.get_performance(conn, int(booking["performance_id"]))
    if performance["status"] not in ("scheduled", "on_sale"):
        raise StateError(
            f"performance #{booking['performance_id']} is {performance['status']}",
            code="performance_not_bookable",
        )


def hold_booking(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    hold_days: int = 14,
) -> dict[str, Any]:
    """Move an enquiry to provisional, holding the space for ``hold_days``."""
    bounded_int(hold_days, "hold_days", minimum=1, maximum=180)
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] != "enquiry":
            raise StateError(
                f"booking {booking['code']} is {booking['status']}, not an enquiry",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        performance_day = _performance_date(booking)
        if day > performance_day:
            raise ValidationError("the performance has already passed", code="performance_passed")
        expires = day + timedelta(days=hold_days)
        if expires >= performance_day:
            raise ValidationError(
                "the hold would run to the performance date; shorten it or confirm",
                code="hold_too_long",
            )
        _check_still_bookable(conn, booking)
        _check_space_conflict(
            conn,
            space_id=int(booking["space_id"]),
            performance_id=int(booking["performance_id"]),
            exclude_booking_id=int(booking["id"]),
            as_of=day,
        )
        conn.execute(
            "UPDATE hospitality_bookings SET status = 'provisional',"
            " hold_expires_on = ? WHERE id = ?",
            (expires.isoformat(), booking["id"]),
        )
        audit.record(
            conn,
            actor,
            "hospitality.booking_hold",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "hold_expires_on": expires.isoformat()},
        )
    return get_booking(conn, code)


def extend_hold(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, extra_days: int
) -> dict[str, Any]:
    """Extend a live provisional hold, still ending before the performance."""
    bounded_int(extra_days, "extra_days", minimum=1, maximum=180)
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] != "provisional":
            raise StateError(
                f"booking {booking['code']} is {booking['status']}, not provisional",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        current = parse_date(str(booking["hold_expires_on"]), "hold_expires_on")
        if day > current:
            raise StateError(
                f"the hold on booking {booking['code']} expired on {current.isoformat()}",
                code="hold_expired",
            )
        expires = current + timedelta(days=extra_days)
        if expires >= _performance_date(booking):
            raise ValidationError(
                "the hold would run to the performance date", code="hold_too_long"
            )
        _check_space_conflict(
            conn,
            space_id=int(booking["space_id"]),
            performance_id=int(booking["performance_id"]),
            exclude_booking_id=int(booking["id"]),
            as_of=day,
        )
        conn.execute(
            "UPDATE hospitality_bookings SET hold_expires_on = ? WHERE id = ?",
            (expires.isoformat(), booking["id"]),
        )
        audit.record(
            conn,
            actor,
            "hospitality.booking_hold_extend",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "hold_expires_on": expires.isoformat()},
        )
    return get_booking(conn, code)


def expire_holds(conn: sqlite3.Connection, actor: str, *, on: str) -> dict[str, Any]:
    """Release every provisional hold that expired before ``on`` to enquiry."""
    day = parse_date(on, "on")
    with mutate(conn):
        rows = conn.execute(
            "SELECT id, code FROM hospitality_bookings"
            " WHERE status = 'provisional' AND hold_expires_on < ? ORDER BY code",
            (day.isoformat(),),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE hospitality_bookings SET status = 'enquiry',"
                " hold_expires_on = NULL WHERE id = ?",
                (row["id"],),
            )
            audit.record(
                conn,
                actor,
                "hospitality.booking_hold_expired",
                "hospitality_booking",
                int(row["id"]),
                {"code": row["code"], "on": day.isoformat()},
            )
    return {"on": day.isoformat(), "expired": [str(r["code"]) for r in rows], "count": len(rows)}


def confirm_booking(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Confirm a provisional booking once its deposit is paid in full."""
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] != "provisional":
            raise StateError(
                f"booking {booking['code']} is {booking['status']}, not provisional",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day > parse_date(str(booking["hold_expires_on"]), "hold_expires_on"):
            raise StateError(
                f"the hold on booking {booking['code']} expired on"
                f" {booking['hold_expires_on']}; hold it again first",
                code="hold_expired",
            )
        summary = _booking_summary(conn, booking)
        if int(summary["deposit_shortfall_cents"]) > 0:
            raise StateError(
                f"deposit short by {summary['deposit_shortfall_cents']} cents"
                f" (due {summary['deposit_due_cents']}, paid {summary['paid_cents']})",
                code="deposit_outstanding",
            )
        _check_still_bookable(conn, booking)
        _check_space_conflict(
            conn,
            space_id=int(booking["space_id"]),
            performance_id=int(booking["performance_id"]),
            exclude_booking_id=int(booking["id"]),
            as_of=day,
        )
        conn.execute(
            "UPDATE hospitality_bookings SET status = 'confirmed',"
            " hold_expires_on = NULL WHERE id = ?",
            (booking["id"],),
        )
        audit.record(
            conn,
            actor,
            "hospitality.booking_confirm",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "on": day.isoformat()},
        )
    return get_booking(conn, code)


def fulfil_booking(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    actual_guests: int | None = None,
) -> dict[str, Any]:
    """Mark a confirmed party fulfilled on/after the performance date.

    The balance must be settled first; the actual headcount is
    recorded and may differ from the booked number but never exceeds
    the space capacity.
    """
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] != "confirmed":
            raise StateError(
                f"booking {booking['code']} is {booking['status']}, not confirmed",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day < _performance_date(booking):
            raise StateError("the performance has not happened yet", code="performance_not_yet")
        summary = _booking_summary(conn, booking)
        if int(summary["balance_cents"]) > 0:
            raise StateError(
                f"balance of {summary['balance_cents']} cents is still outstanding",
                code="balance_outstanding",
            )
        attended = int(booking["guests"]) if actual_guests is None else actual_guests
        space = _space_row(conn, str(booking["venue_code"]), str(booking["space_code"]))
        bounded_int(attended, "actual_guests", minimum=0, maximum=int(space["capacity"]))
        conn.execute(
            "UPDATE hospitality_bookings SET status = 'fulfilled',"
            " fulfilled_on = ?, actual_guests = ? WHERE id = ?",
            (day.isoformat(), attended, booking["id"]),
        )
        audit.record(
            conn,
            actor,
            "hospitality.booking_fulfil",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "actual_guests": attended},
        )
    return get_booking(conn, code)


def mark_no_show(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Mark a confirmed party a no-show; the balance stays collectable."""
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] != "confirmed":
            raise StateError(
                f"booking {booking['code']} is {booking['status']}, not confirmed",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if day < _performance_date(booking):
            raise StateError("the performance has not happened yet", code="performance_not_yet")
        conn.execute(
            "UPDATE hospitality_bookings SET status = 'no_show',"
            " actual_guests = 0, notes = ? WHERE id = ?",
            (
                clean_text(note, "note", max_length=1000, allow_empty=True)
                or str(booking["notes"]),
                booking["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "hospitality.booking_no_show",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "on": day.isoformat()},
        )
    return get_booking(conn, code)


def cancel_booking(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    reason: str,
    refund_approved_by: str = "",
) -> dict[str, Any]:
    """Cancel a live booking under the tiered refund policy.

    The refund due is the policy share of net money paid, exact in
    cents. When money is due back an approver who is neither the
    booker nor the actor must approve it, and a credit note is raised;
    an unpaid live invoice is voided by the cancellation, a paid one
    is marked credited when a refund is due and otherwise stands
    (the house keeps the money inside the no-refund window).
    """
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] not in LIVE_BOOKING_STATUSES:
            raise StateError(
                f"booking {booking['code']} is {booking['status']} and cannot cancel",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        performance_day = _performance_date(booking)
        if day > performance_day:
            raise StateError(
                "the performance has passed; mark a no-show instead",
                code="performance_passed",
            )
        clean_reason = clean_text(reason, "reason", max_length=500)
        _gross, _refunds, net_paid = _paid_totals(conn, int(booking["id"]))
        days_before = (performance_day - day).days
        bp = refund_policy_bp(days_before)
        refund_due = apply_bp(net_paid, bp)
        approver = ""
        if refund_due > 0:
            if not refund_approved_by.strip():
                raise ValidationError(
                    "a refund is due; refund_approved_by is required",
                    code="refund_approval_required",
                )
            approver = _check_separation(refund_approved_by, booking, actor, "refund")
        conn.execute(
            "UPDATE hospitality_bookings SET status = 'cancelled',"
            " hold_expires_on = NULL, cancelled_on = ?, cancel_reason = ?,"
            " refund_bp = ?, refund_due_cents = ?, refund_approved_by = ?"
            " WHERE id = ?",
            (
                day.isoformat(),
                clean_reason,
                bp,
                refund_due,
                approver,
                booking["id"],
            ),
        )
        invoice = _live_invoice(conn, int(booking["id"]))
        if refund_due > 0:
            _raise_credit_note(conn, booking, refund_due=refund_due, on=day, actor=actor)
            if invoice is not None:
                conn.execute(
                    "UPDATE hospitality_invoices SET status = 'credited' WHERE id = ?",
                    (invoice["id"],),
                )
        elif invoice is not None and invoice["status"] == "issued":
            conn.execute(
                "UPDATE hospitality_invoices SET status = 'void'," " void_reason = ? WHERE id = ?",
                (f"booking cancelled: {clean_reason}", invoice["id"]),
            )
        audit.record(
            conn,
            actor,
            "hospitality.booking_cancel",
            "hospitality_booking",
            int(booking["id"]),
            {
                "code": booking["code"],
                "days_before": days_before,
                "refund_bp": bp,
                "refund_due_cents": refund_due,
                "approved_by": approver,
            },
        )
    view = get_booking(conn, code)
    view["days_before_performance"] = days_before
    return view


# ------------------------------------------------------- guests and add-ons


def set_guests(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    guests: int,
    on: str,
    manager_override: str = "",
) -> dict[str, Any]:
    """Change the party size, repricing the per-person total.

    The new total may not drop below net money already paid (refund
    the difference first), requirement counts must still fit, and
    inside the final-numbers window a manager override is required.
    """
    with mutate(conn):
        booking = _booking_row(conn, code)
        _check_price_change_allowed(conn, booking)
        day = parse_date(on, "on")
        _check_final_lock(booking, on=day, manager_override=manager_override)
        package = _package_row(conn, str(booking["package_code"]))
        space = _space_row(conn, str(booking["venue_code"]), str(booking["space_code"]))
        _check_guests(package, space, guests)
        if guests == int(booking["guests"]):
            raise StateError(
                f"booking {booking['code']} already has {guests} guests", code="no_change"
            )
        largest = conn.execute(
            "SELECT COALESCE(MAX(guest_count), 0) AS n FROM hospitality_requirements"
            " WHERE booking_id = ?",
            (booking["id"],),
        ).fetchone()["n"]
        if guests < int(largest):
            raise ConflictError(
                f"a requirement already counts {largest} guests; reduce it first",
                code="requirement_exceeds_guests",
            )
        _gross, _refunds, net_paid = _paid_totals(conn, int(booking["id"]))
        _subtotal, _tax, new_total = _prospective_total(
            booking, guests=guests, addons_cents=_addons_total(conn, int(booking["id"]))
        )
        if new_total < net_paid:
            raise ConflictError(
                f"new total {new_total} is below {net_paid} already paid;"
                " record an approved refund first",
                code="total_below_paid",
            )
        conn.execute(
            "UPDATE hospitality_bookings SET guests = ? WHERE id = ?",
            (guests, booking["id"]),
        )
        _reprice(conn, booking)
        audit.record(
            conn,
            actor,
            "hospitality.booking_guests",
            "hospitality_booking",
            int(booking["id"]),
            {
                "code": booking["code"],
                "from": booking["guests"],
                "to": guests,
                "manager_override": manager_override.strip(),
            },
        )
    return get_booking(conn, code)


def add_addon(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    quantity: int,
    unit_price_cents: int,
    description: str = "",
    added_on: str | None = None,
) -> dict[str, Any]:
    """Add an extra to a live booking at a snapshotted unit price."""
    choice(kind, ADDON_KINDS, "kind")
    with mutate(conn):
        booking = _booking_row(conn, code)
        _check_price_change_allowed(conn, booking)
        bounded_int(quantity, "quantity", minimum=1, maximum=10_000)
        bounded_int(unit_price_cents, "unit_price_cents", minimum=0, maximum=MAX_MONEY_CENTS)
        day = parse_date(added_on, "added_on") if added_on else moment(None).date()
        cursor = conn.execute(
            "INSERT INTO hospitality_addons"
            " (booking_id, kind, description, quantity, unit_price_cents,"
            " total_cents, added_on) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                booking["id"],
                kind,
                clean_text(description, "description", max_length=500, allow_empty=True),
                quantity,
                unit_price_cents,
                quantity * unit_price_cents,
                day.isoformat(),
            ),
        )
        _reprice(conn, booking)
        audit.record(
            conn,
            actor,
            "hospitality.addon_add",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "kind": kind, "quantity": quantity},
        )
        addon_id = int(cursor.lastrowid or 0)
    view = get_booking(conn, code)
    view["addon_id"] = addon_id
    return view


def remove_addon(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    addon_id: int,
    *,
    on: str,
    reason: str,
) -> dict[str, Any]:
    """Remove an active add-on; the total may not drop below money paid."""
    with mutate(conn):
        booking = _booking_row(conn, code)
        _check_price_change_allowed(conn, booking)
        day = parse_date(on, "on")
        clean_reason = clean_text(reason, "reason", max_length=500)
        row = conn.execute(
            "SELECT * FROM hospitality_addons WHERE id = ? AND booking_id = ?",
            (addon_id, booking["id"]),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"add-on {addon_id} not found on booking {booking['code']}",
                code="addon_not_found",
            )
        if row["status"] != "active":
            raise StateError(f"add-on {addon_id} is already removed", code="addon_removed")
        _gross, _refunds, net_paid = _paid_totals(conn, int(booking["id"]))
        remaining = _addons_total(conn, int(booking["id"])) - int(row["total_cents"])
        _subtotal, _tax, new_total = _prospective_total(
            booking, guests=int(booking["guests"]), addons_cents=remaining
        )
        if new_total < net_paid:
            raise ConflictError(
                f"new total {new_total} is below {net_paid} already paid;"
                " record an approved refund first",
                code="total_below_paid",
            )
        conn.execute(
            "UPDATE hospitality_addons SET status = 'removed', removed_on = ?,"
            " remove_reason = ? WHERE id = ?",
            (day.isoformat(), clean_reason, addon_id),
        )
        _reprice(conn, booking)
        audit.record(
            conn,
            actor,
            "hospitality.addon_remove",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "addon_id": addon_id, "kind": row["kind"]},
        )
    return get_booking(conn, code)


def set_requirement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    label: str,
    guest_count: int,
    notes: str = "",
    on: str | None = None,
    manager_override: str = "",
) -> dict[str, Any]:
    """Record (or update) a dietary/access requirement for some guests.

    Each requirement counts at most the whole party; requirements for
    different needs may overlap, so counts are not summed. Inside the
    final-numbers window a manager override is required, as catering
    and access provision are already ordered.
    """
    choice(kind, REQUIREMENT_KINDS, "kind")
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] not in LIVE_BOOKING_STATUSES:
            raise StateError(
                f"booking {booking['code']} is {booking['status']}; requirements are closed",
                code="booking_closed",
            )
        day = parse_date(on, "on") if on else moment(None).date()
        _check_final_lock(booking, on=day, manager_override=manager_override)
        bounded_int(guest_count, "guest_count", minimum=1, maximum=10_000)
        if guest_count > int(booking["guests"]):
            raise ValidationError(
                f"requirement counts {guest_count} of {booking['guests']} guests",
                code="requirement_exceeds_guests",
            )
        clean_label = clean_text(label, "label", max_length=120)
        conn.execute(
            "INSERT INTO hospitality_requirements"
            " (booking_id, kind, label, guest_count, notes) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT (booking_id, kind, label) DO UPDATE SET"
            " guest_count = excluded.guest_count, notes = excluded.notes",
            (
                booking["id"],
                kind,
                clean_label,
                guest_count,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "hospitality.requirement_set",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "kind": kind, "label": clean_label},
        )
    return get_booking(conn, code)


def remove_requirement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    label: str,
    on: str | None = None,
    manager_override: str = "",
) -> dict[str, Any]:
    """Drop a requirement from a live booking."""
    choice(kind, REQUIREMENT_KINDS, "kind")
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] not in LIVE_BOOKING_STATUSES:
            raise StateError(
                f"booking {booking['code']} is {booking['status']}; requirements are closed",
                code="booking_closed",
            )
        day = parse_date(on, "on") if on else moment(None).date()
        _check_final_lock(booking, on=day, manager_override=manager_override)
        clean_label = clean_text(label, "label", max_length=120)
        cursor = conn.execute(
            "DELETE FROM hospitality_requirements"
            " WHERE booking_id = ? AND kind = ? AND label = ?",
            (booking["id"], kind, clean_label),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"no {kind} requirement {clean_label!r} on booking {booking['code']}",
                code="requirement_not_found",
            )
        audit.record(
            conn,
            actor,
            "hospitality.requirement_remove",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "kind": kind, "label": clean_label},
        )
    return get_booking(conn, code)


# ------------------------------------------------------- payments/invoices


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    paid_on: str,
    reference: str,
    method: str = "bank_transfer",
    approved_by: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """Ledger one deposit, balance or refund entry against a booking.

    Deposits need a provisional/confirmed booking and cannot exceed
    the deposit due in aggregate; balances wait for the deposit unless
    they settle the booking in full, and stay collectable after a
    no-show. Nothing overpays the total. A refund on a live booking is
    an approved adjustment (never dropping a confirmed booking below
    its deposit); a refund on a cancelled booking pays down the
    policy refund due. Every refund needs a reason and an approver
    who is neither booker nor recorder. When payments cover a live
    issued invoice, the invoice marks itself paid.
    """
    choice(kind, PAYMENT_KINDS, "kind")
    choice(method, PAYMENT_METHODS, "method")
    bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    with mutate(conn):
        booking = _booking_row(conn, code)
        summary = _booking_summary(conn, booking)
        day = parse_date(paid_on, "paid_on")
        clean_reference = clean_text(reference, "reference", max_length=120)
        approver = ""
        clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
        if kind == "deposit":
            if booking["status"] not in ("provisional", "confirmed"):
                raise StateError(
                    f"booking {booking['code']} is {booking['status']};"
                    " deposits need a provisional or confirmed booking",
                    code="bad_transition",
                )
            already = conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS total"
                " FROM hospitality_payments WHERE booking_id = ? AND kind = 'deposit'",
                (booking["id"],),
            ).fetchone()["total"]
            if int(already) + amount_cents > int(summary["deposit_due_cents"]):
                raise ConflictError(
                    f"deposit entries would reach {int(already) + amount_cents},"
                    f" above the {summary['deposit_due_cents']} deposit due;"
                    " record the excess as balance",
                    code="deposit_overpay",
                )
        elif kind == "balance":
            if booking["status"] not in ("provisional", "confirmed", "no_show"):
                raise StateError(
                    f"booking {booking['code']} is {booking['status']};"
                    " no balance is collectable",
                    code="bad_transition",
                )
            settles = amount_cents >= int(summary["balance_cents"])
            if int(summary["deposit_shortfall_cents"]) > 0 and not settles:
                raise StateError(
                    f"deposit short by {summary['deposit_shortfall_cents']} cents;"
                    " take the deposit before the balance",
                    code="deposit_outstanding",
                )
        else:  # refund
            if not clean_reason:
                raise ValidationError("a refund needs a reason", code="refund_reason_required")
            if not approved_by.strip():
                raise ValidationError("a refund needs an approver", code="refund_approval_required")
            approver = _check_separation(approved_by, booking, actor, "refund")
            if booking["status"] == "cancelled":
                if amount_cents > int(summary["refund_outstanding_cents"]):
                    raise ConflictError(
                        f"refund {amount_cents} exceeds the"
                        f" {summary['refund_outstanding_cents']} still due back",
                        code="refund_overpay",
                    )
            elif booking["status"] in ("provisional", "confirmed"):
                if amount_cents > int(summary["paid_cents"]):
                    raise ConflictError(
                        f"refund {amount_cents} exceeds {summary['paid_cents']} paid",
                        code="refund_overpay",
                    )
                if booking["status"] == "confirmed" and int(
                    summary["paid_cents"]
                ) - amount_cents < int(summary["deposit_due_cents"]):
                    raise ConflictError(
                        "the refund would drop a confirmed booking below its deposit",
                        code="deposit_shortfall",
                    )
            else:
                raise StateError(
                    f"booking {booking['code']} is {booking['status']}; nothing to refund",
                    code="bad_transition",
                )
        if kind in ("deposit", "balance") and amount_cents > int(summary["balance_cents"]):
            raise ConflictError(
                f"payment {amount_cents} overpays the {summary['balance_cents']}"
                " balance outstanding",
                code="overpayment",
            )
        cursor = conn.execute(
            "INSERT INTO hospitality_payments"
            " (booking_id, kind, amount_cents, method, reference, paid_on,"
            " recorded_by, approved_by, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                booking["id"],
                kind,
                amount_cents,
                method,
                clean_reference,
                day.isoformat(),
                actor,
                approver,
                clean_reason,
            ),
        )
        if kind in ("deposit", "balance"):
            invoice = _live_invoice(conn, int(booking["id"]))
            _gross, _refunds, net_paid = _paid_totals(conn, int(booking["id"]))
            if (
                invoice is not None
                and invoice["status"] == "issued"
                and net_paid >= int(invoice["total_cents"])
            ):
                conn.execute(
                    "UPDATE hospitality_invoices SET status = 'paid', paid_on = ?" " WHERE id = ?",
                    (day.isoformat(), invoice["id"]),
                )
        audit.record(
            conn,
            actor,
            f"hospitality.payment_{kind}",
            "hospitality_booking",
            int(booking["id"]),
            {
                "code": booking["code"],
                "amount_cents": amount_cents,
                "reference": clean_reference,
                "approved_by": approver,
            },
        )
        payment_id = int(cursor.lastrowid or 0)
    view = get_booking(conn, code)
    view["payment_id"] = payment_id
    return view


def list_payments(
    conn: sqlite3.Connection, code: str, *, kind: str | None = None
) -> list[dict[str, Any]]:
    """The payment ledger for one booking, optionally one kind."""
    if kind is not None:
        choice(kind, PAYMENT_KINDS, "kind")
    booking = _booking_row(conn, code)
    rows = conn.execute(
        "SELECT * FROM hospitality_payments WHERE booking_id = ? ORDER BY paid_on, id",
        (booking["id"],),
    ).fetchall()
    payments = rows_list(rows)
    if kind is not None:
        payments = [p for p in payments if p["kind"] == kind]
    return payments


def _next_invoice_number(conn: sqlite3.Connection, kind: str, year: int) -> tuple[str, int]:
    """Next per-year sequence for a document kind; call inside mutate."""
    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) AS top FROM hospitality_invoices"
        " WHERE kind = ? AND year = ?",
        (kind, year),
    ).fetchone()
    sequence = int(row["top"]) + 1
    prefix = "INV" if kind == "invoice" else "CN"
    return f"{prefix}-{year}-{sequence:04d}", sequence


def _raise_credit_note(
    conn: sqlite3.Connection,
    booking: dict[str, Any],
    *,
    refund_due: int,
    on: date,
    actor: str,
) -> dict[str, Any]:
    """Raise the cancellation credit note; call inside mutate.

    The gross refund splits back into net and tax at the booking's
    snapshotted rate, exact to the cent (tax takes the remainder).
    """
    number, sequence = _next_invoice_number(conn, "credit_note", on.year)
    tax_bp = int(booking["tax_bp"])
    subtotal = (refund_due * 10_000 + (10_000 + tax_bp) // 2) // (10_000 + tax_bp)
    tax = refund_due - subtotal
    cursor = conn.execute(
        "INSERT INTO hospitality_invoices"
        " (booking_id, kind, number, year, sequence, subtotal_cents, tax_bp,"
        " tax_cents, total_cents, issued_on, due_on, issued_by)"
        " VALUES (?, 'credit_note', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            booking["id"],
            number,
            on.year,
            sequence,
            subtotal,
            tax_bp,
            tax,
            refund_due,
            on.isoformat(),
            on.isoformat(),
            actor,
        ),
    )
    audit.record(
        conn,
        actor,
        "hospitality.credit_note",
        "hospitality_booking",
        int(booking["id"]),
        {"code": booking["code"], "number": number, "total_cents": refund_due},
    )
    row = conn.execute(
        "SELECT * FROM hospitality_invoices WHERE id = ?", (cursor.lastrowid,)
    ).fetchone()
    return dict(row)


def issue_invoice(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    issued_on: str,
    due_on: str,
) -> dict[str, Any]:
    """Invoice a provisional/confirmed (or no-show) booking in full.

    The invoice mirrors the booking's subtotal, tax and total; while
    it is live the booking price is frozen. Numbers sequence per
    calendar year of issue. A booking already paid in full invoices
    as paid on the issue date.
    """
    with mutate(conn):
        booking = _booking_row(conn, code)
        if booking["status"] not in ("provisional", "confirmed", "fulfilled", "no_show"):
            raise StateError(
                f"booking {booking['code']} is {booking['status']}; it cannot be invoiced",
                code="bad_transition",
            )
        issued = parse_date(issued_on, "issued_on")
        due = parse_date(due_on, "due_on")
        if due < issued:
            raise ValidationError("due_on is before issued_on", code="bad_date_range")
        if booking["status"] in ("provisional", "confirmed") and due.isoformat() > str(
            booking["balance_due_on"]
        ):
            raise ValidationError(
                "invoice due date is after the balance due date", code="invoice_due_too_late"
            )
        if _live_invoice(conn, int(booking["id"])) is not None:
            raise ConflictError(
                f"booking {booking['code']} already has a live invoice",
                code="invoice_exists",
            )
        _gross, _refunds, net_paid = _paid_totals(conn, int(booking["id"]))
        already_paid = net_paid >= int(booking["total_cents"])
        number, sequence = _next_invoice_number(conn, "invoice", issued.year)
        cursor = conn.execute(
            "INSERT INTO hospitality_invoices"
            " (booking_id, kind, number, year, sequence, subtotal_cents, tax_bp,"
            " tax_cents, total_cents, issued_on, due_on, issued_by, status, paid_on)"
            " VALUES (?, 'invoice', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                booking["id"],
                number,
                issued.year,
                sequence,
                booking["subtotal_cents"],
                booking["tax_bp"],
                booking["tax_cents"],
                booking["total_cents"],
                issued.isoformat(),
                due.isoformat(),
                actor,
                "paid" if already_paid else "issued",
                issued.isoformat() if already_paid else None,
            ),
        )
        audit.record(
            conn,
            actor,
            "hospitality.invoice_issue",
            "hospitality_booking",
            int(booking["id"]),
            {"code": booking["code"], "number": number, "total_cents": booking["total_cents"]},
        )
        invoice_id = int(cursor.lastrowid or 0)
    row = conn.execute(
        "SELECT i.*, b.code AS booking_code FROM hospitality_invoices i"
        " JOIN hospitality_bookings b ON b.id = i.booking_id WHERE i.id = ?",
        (invoice_id,),
    ).fetchone()
    return dict(row)


def void_invoice(
    conn: sqlite3.Connection,
    actor: str,
    number: str,
    *,
    reason: str,
    approved_by: str,
) -> dict[str, Any]:
    """Void an issued (unpaid) invoice so the booking can reprice.

    The approver is neither the issuer nor the person voiding it.
    Paid invoices and credit notes cannot be voided.
    """
    with mutate(conn):
        invoice = _row_by(conn, "hospitality_invoices", "number", number.strip().upper())
        if invoice is None:
            raise NotFoundError(f"invoice {number} not found", code="invoice_not_found")
        if invoice["kind"] != "invoice" or invoice["status"] != "issued":
            raise StateError(
                f"{invoice['number']} is a {invoice['kind']} with status"
                f" {invoice['status']}; only an issued invoice can be voided",
                code="invoice_not_voidable",
            )
        approver = clean_text(approved_by, "approved_by")
        if approver.lower() in (str(invoice["issued_by"]).lower(), actor.strip().lower()):
            raise StateError(
                "the void approver cannot be the issuer or the person voiding it",
                code="self_approval",
            )
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE hospitality_invoices SET status = 'void', void_reason = ?" " WHERE id = ?",
            (clean_reason, invoice["id"]),
        )
        audit.record(
            conn,
            actor,
            "hospitality.invoice_void",
            "hospitality_booking",
            int(invoice["booking_id"]),
            {"number": invoice["number"], "approved_by": approver},
        )
    return get_invoice(conn, str(invoice["number"]))


def get_invoice(conn: sqlite3.Connection, number: str) -> dict[str, Any]:
    """One invoice or credit note by document number."""
    row = conn.execute(
        "SELECT i.*, b.code AS booking_code, b.organisation"
        " FROM hospitality_invoices i"
        " JOIN hospitality_bookings b ON b.id = i.booking_id WHERE i.number = ?",
        (number.strip().upper(),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"invoice {number} not found", code="invoice_not_found")
    return dict(row)


def list_invoices(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    booking_code: str | None = None,
) -> list[dict[str, Any]]:
    """Invoices and credit notes, optionally filtered."""
    if status is not None:
        choice(status, INVOICE_STATUSES, "status")
    if kind is not None:
        choice(kind, INVOICE_KINDS, "kind")
    rows = conn.execute(
        "SELECT i.*, b.code AS booking_code, b.organisation"
        " FROM hospitality_invoices i"
        " JOIN hospitality_bookings b ON b.id = i.booking_id"
        " ORDER BY i.issued_on, i.id"
    ).fetchall()
    invoices = rows_list(rows)
    if status is not None:
        invoices = [i for i in invoices if i["status"] == status]
    if kind is not None:
        invoices = [i for i in invoices if i["kind"] == kind]
    if booking_code is not None:
        wanted = clean_code(booking_code, "booking code")
        invoices = [i for i in invoices if i["booking_code"] == wanted]
    return invoices


# ------------------------------------------------------------------ reports


def pipeline_report(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """Bookings by status with value, plus hold and enquiry ageing."""
    day = parse_date(on, "on")
    views = list_bookings(conn)
    by_status: dict[str, dict[str, int]] = {}
    for status in BOOKING_STATUSES:
        rows = [v for v in views if v["status"] == status]
        by_status[status] = {
            "bookings": len(rows),
            "guests": sum(int(v["guests"]) for v in rows),
            "total_cents": sum(int(v["total_cents"]) for v in rows),
            "paid_cents": sum(int(v["paid_cents"]) for v in rows),
        }
    horizon = (day + timedelta(days=7)).isoformat()
    expiring = [
        v["code"]
        for v in views
        if v["status"] == "provisional" and day.isoformat() <= str(v["hold_expires_on"]) <= horizon
    ]
    expired = [
        v["code"]
        for v in views
        if v["status"] == "provisional" and str(v["hold_expires_on"]) < day.isoformat()
    ]
    stale = [
        v["code"]
        for v in views
        if v["status"] == "enquiry"
        and str(v["enquiry_on"]) < (day - timedelta(days=30)).isoformat()
    ]
    return {
        "on": day.isoformat(),
        "by_status": by_status,
        "pipeline_value_cents": by_status["enquiry"]["total_cents"]
        + by_status["provisional"]["total_cents"],
        "holds_expiring_within_7d": expiring,
        "holds_expired": expired,
        "stale_enquiries": stale,
    }


def revenue_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Recognised revenue (confirmed/fulfilled/no-show) three ways.

    Grouped by package, by space and by performance month. Paid is
    net of refunds; the pipeline value of enquiries and provisional
    holds is reported separately and never counted as revenue.
    """
    views = list_bookings(conn)
    recognised = [v for v in views if v["status"] in RECOGNISED_STATUSES]

    def grouped(key: str) -> list[dict[str, Any]]:
        buckets: dict[str, dict[str, Any]] = {}
        for view in recognised:
            name = str(view[key])
            bucket = buckets.setdefault(
                name,
                {
                    key: name,
                    "bookings": 0,
                    "guests": 0,
                    "total_cents": 0,
                    "paid_cents": 0,
                    "balance_cents": 0,
                },
            )
            bucket["bookings"] += 1
            bucket["guests"] += int(view["guests"])
            bucket["total_cents"] += int(view["total_cents"])
            bucket["paid_cents"] += int(view["paid_cents"])
            bucket["balance_cents"] += int(view["balance_cents"])
        return [buckets[name] for name in sorted(buckets)]

    by_month = grouped("performance_date")
    for bucket in by_month:
        bucket["month"] = str(bucket.pop("performance_date"))[:7]
    months: dict[str, dict[str, Any]] = {}
    for bucket in by_month:
        merged = months.setdefault(
            bucket["month"],
            {
                "month": bucket["month"],
                "bookings": 0,
                "guests": 0,
                "total_cents": 0,
                "paid_cents": 0,
                "balance_cents": 0,
            },
        )
        for field in ("bookings", "guests", "total_cents", "paid_cents", "balance_cents"):
            merged[field] += int(bucket[field])
    return {
        "by_package": grouped("package_code"),
        "by_space": grouped("space_code"),
        "by_month": [months[name] for name in sorted(months)],
        "recognised_cents": sum(int(v["total_cents"]) for v in recognised),
        "paid_cents": sum(int(v["paid_cents"]) for v in recognised),
        "pipeline_value_cents": sum(
            int(v["total_cents"]) for v in views if v["status"] in ("enquiry", "provisional")
        ),
    }


def outstanding_report(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """Deposits outstanding and overdue balances as of a date."""
    day = parse_date(on, "on")
    rows: list[dict[str, Any]] = []
    for view in list_bookings(conn):
        if view["status"] not in ("provisional", "confirmed", "no_show"):
            continue
        if int(view["balance_cents"]) <= 0 and int(view["deposit_shortfall_cents"]) <= 0:
            continue
        deposit_overdue = (
            int(view["deposit_shortfall_cents"]) > 0
            and str(view["deposit_due_on"]) < day.isoformat()
        )
        balance_overdue = (
            int(view["balance_cents"]) > 0 and str(view["balance_due_on"]) < day.isoformat()
        )
        rows.append(
            {
                "code": view["code"],
                "organisation": view["organisation"],
                "status": view["status"],
                "performance_date": view["performance_date"],
                "total_cents": view["total_cents"],
                "paid_cents": view["paid_cents"],
                "deposit_shortfall_cents": view["deposit_shortfall_cents"],
                "deposit_due_on": view["deposit_due_on"],
                "deposit_overdue": deposit_overdue,
                "balance_cents": view["balance_cents"],
                "balance_due_on": view["balance_due_on"],
                "balance_overdue": balance_overdue,
            }
        )
    overdue = [r for r in rows if r["balance_overdue"]]
    return {
        "on": day.isoformat(),
        "rows": rows,
        "deposit_outstanding_cents": sum(int(r["deposit_shortfall_cents"]) for r in rows),
        "overdue_deposit_cents": sum(
            int(r["deposit_shortfall_cents"]) for r in rows if r["deposit_overdue"]
        ),
        "balance_outstanding_cents": sum(int(r["balance_cents"]) for r in rows),
        "overdue_balance_cents": sum(int(r["balance_cents"]) for r in overdue),
        "overdue_balance_count": len(overdue),
    }


def utilisation_report(conn: sqlite3.Connection, *, from_on: str, to_on: str) -> dict[str, Any]:
    """Per-space utilisation against the venue's performances in a window.

    A space could in principle host a party at every performance its
    venue stages in the window, so available slots are the venue's
    scheduled/on-sale/performed performances; booked slots are
    confirmed/fulfilled/no-show bookings whose performance falls in
    the window. Utilisation is basis points of available slots.
    """
    starts = parse_date(from_on, "from_on")
    ends = parse_date(to_on, "to_on")
    if ends < starts:
        raise ValidationError("to_on is before from_on", code="bad_date_range")
    spaces = conn.execute(
        "SELECT s.id, s.code, s.capacity, v.code AS venue_code, s.venue_id"
        " FROM hospitality_spaces s JOIN venues v ON v.id = s.venue_id"
        " ORDER BY v.code, s.code"
    ).fetchall()
    rows: list[dict[str, Any]] = []
    for space in spaces:
        available = conn.execute(
            "SELECT COUNT(*) AS n FROM performances pf"
            " JOIN stages st ON st.id = pf.stage_id"
            " WHERE st.venue_id = ?"
            " AND pf.status IN ('scheduled', 'on_sale', 'performed')"
            " AND substr(pf.starts_at, 1, 10) BETWEEN ? AND ?",
            (space["venue_id"], starts.isoformat(), ends.isoformat()),
        ).fetchone()["n"]
        booked = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(b.guests), 0) AS guests,"
            " COALESCE(SUM(b.total_cents), 0) AS revenue"
            " FROM hospitality_bookings b"
            " JOIN performances pf ON pf.id = b.performance_id"
            " WHERE b.space_id = ?"
            " AND b.status IN ('confirmed', 'fulfilled', 'no_show')"
            " AND substr(pf.starts_at, 1, 10) BETWEEN ? AND ?",
            (space["id"], starts.isoformat(), ends.isoformat()),
        ).fetchone()
        rows.append(
            {
                "venue_code": space["venue_code"],
                "space_code": space["code"],
                "capacity": int(space["capacity"]),
                "available_performances": int(available),
                "booked_performances": int(booked["n"]),
                "utilisation_bp": (int(booked["n"]) * 10_000 // int(available) if available else 0),
                "guests": int(booked["guests"]),
                "revenue_cents": int(booked["revenue"]),
            }
        )
    return {"from_on": starts.isoformat(), "to_on": ends.isoformat(), "spaces": rows}


def refunds_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Cancellation refunds grouped by policy tier."""
    views = [v for v in list_bookings(conn) if v["status"] == "cancelled"]
    by_tier: dict[int, dict[str, Any]] = {}
    for view in views:
        bp = int(view["refund_bp"])
        bucket = by_tier.setdefault(
            bp,
            {
                "refund_bp": bp,
                "cancellations": 0,
                "gross_paid_cents": 0,
                "refund_due_cents": 0,
                "refund_paid_cents": 0,
                "refund_outstanding_cents": 0,
                "retained_cents": 0,
            },
        )
        bucket["cancellations"] += 1
        bucket["gross_paid_cents"] += int(view["gross_paid_cents"])
        bucket["refund_due_cents"] += int(view["refund_due_cents"])
        bucket["refund_paid_cents"] += int(view["refunds_paid_cents"])
        bucket["refund_outstanding_cents"] += int(view["refund_outstanding_cents"])
        bucket["retained_cents"] += int(view["gross_paid_cents"]) - int(view["refund_due_cents"])
    return {
        "by_tier": [by_tier[bp] for bp in sorted(by_tier, reverse=True)],
        "cancellations": len(views),
        "refund_due_cents": sum(int(v["refund_due_cents"]) for v in views),
        "refund_outstanding_cents": sum(int(v["refund_outstanding_cents"]) for v in views),
        "retained_cents": sum(
            int(v["gross_paid_cents"]) - int(v["refund_due_cents"]) for v in views
        ),
    }


def digest(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """One-screen hospitality position: pipeline, money, deadlines."""
    day = parse_date(on, "on")
    pipeline = pipeline_report(conn, on=on)
    outstanding = outstanding_report(conn, on=on)
    revenue = revenue_report(conn)
    refunds = refunds_report(conn)
    horizon = (day + timedelta(days=30)).isoformat()
    upcoming = [
        {
            "code": v["code"],
            "organisation": v["organisation"],
            "space_code": v["space_code"],
            "performance_date": v["performance_date"],
            "guests": v["guests"],
            "status": v["status"],
        }
        for v in list_bookings(conn)
        if v["status"] in ("provisional", "confirmed")
        and day.isoformat() <= str(v["performance_date"]) <= horizon
    ]
    deposit_horizon = (day + timedelta(days=14)).isoformat()
    deposits_due_soon = [
        r["code"]
        for r in outstanding["rows"]
        if int(r["deposit_shortfall_cents"]) > 0
        and day.isoformat() <= str(r["deposit_due_on"]) <= deposit_horizon
    ]
    return {
        "on": day.isoformat(),
        "by_status": pipeline["by_status"],
        "pipeline_value_cents": pipeline["pipeline_value_cents"],
        "recognised_cents": revenue["recognised_cents"],
        "paid_cents": revenue["paid_cents"],
        "overdue_balance_cents": outstanding["overdue_balance_cents"],
        "overdue_balance_count": outstanding["overdue_balance_count"],
        "overdue_deposit_cents": outstanding["overdue_deposit_cents"],
        "refund_outstanding_cents": refunds["refund_outstanding_cents"],
        "holds_expired": pipeline["holds_expired"],
        "holds_expiring_within_7d": pipeline["holds_expiring_within_7d"],
        "deposits_due_within_14d": deposits_due_soon,
        "upcoming_30d": upcoming,
    }
