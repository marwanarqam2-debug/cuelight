"""Festival programming: submissions, slots, box office, settlements.

A **festival** is one edition of a programmed season at one venue: it
opens for submissions, programmes accepted work onto that venue's
stages, sells, runs live and completes. Visiting **companies** submit
shows; each **submission** moves ``submitted`` -> ``under_review`` ->
``shortlisted`` -> ``accepted`` (or ``rejected`` / ``waitlisted`` /
``withdrawn``) and acceptance fixes an agreed guarantee in cents.

An accepted submission is scheduled into **slots**: one stage, one
start/end window. The window must fit the show's runtime plus the
slot's turnaround, must sit fully inside the festival dates, and its
protected interval -- the window extended by the turnaround on both
sides, so changeover crews are never double-booked -- may not overlap
another live slot on the same stage, nor any other live slot of the
same company on any stage. Touching protected intervals are allowed;
one minute inside is a conflict. Capacity may not exceed the stage's
licensed capacity when one is set. Slot fee and the company's
box-office split (basis points) snapshot from the festival defaults
unless overridden per slot, so later festival-default changes never
reprice a programmed slot.

**Box office** is recorded per slot once the performance is over:
only a performed slot, or a confirmed slot whose end has passed
(recording then marks it performed), can take gross, refunds and
tickets sold; refunds never exceed gross and tickets never exceed
capacity. A slot frozen into an issued settlement can no longer be
re-recorded.

A **settlement** closes one company at one festival. It can be
drafted only once the festival is over, or every slot of that company
is performed or cancelled, and every performed slot must have box
office recorded. Each performed slot contributes a line: ``net =
gross - refunds``, the company share is ``apply_bp(net, split_bp)``
(half-up, exact to the cent) and the slot fee is deducted. A
guarantee floors the company's share before fees: the top-up is
``max(0, guarantee - share)``. The amount due is therefore
``share + top-up - fees`` and is *signed*: positive means the festival
owes the company, negative means slot fees outran the share and the
company owes the festival. Payments are ledgered in the direction the
sign dictates and can never overpay the absolute amount due. Issuing
freezes the lines; only a draft recomputes. One live settlement per
company per festival; a voided settlement (second approver, no
payments yet) frees the pair for reissue under a new code.

Money is integer USD cents throughout; splits are basis points.
Reports cover the schedule by day and stage, stage utilisation,
per-company position, settlement exposure, the submissions pipeline
and a digest.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, records, venues
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_email,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
)

FESTIVAL_STATUSES = (
    "draft",
    "open_for_submissions",
    "programming",
    "on_sale",
    "live",
    "completed",
    "cancelled",
)
FESTIVAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open_for_submissions", "cancelled"),
    "open_for_submissions": ("programming", "cancelled"),
    "programming": ("open_for_submissions", "on_sale", "cancelled"),
    "on_sale": ("programming", "live", "cancelled"),
    "live": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
COMPANY_STATUSES = ("invited", "applied", "confirmed", "withdrawn", "blacklisted")
COMPANY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "invited": ("applied", "confirmed", "withdrawn", "blacklisted"),
    "applied": ("confirmed", "withdrawn", "blacklisted"),
    "confirmed": ("withdrawn", "blacklisted"),
    "withdrawn": ("invited", "applied"),
    "blacklisted": ("invited",),
}
GENRES = (
    "theatre",
    "dance",
    "music",
    "comedy",
    "circus",
    "spoken_word",
    "family",
    "immersive",
    "other",
)
SUBMISSION_STATES = (
    "submitted",
    "under_review",
    "shortlisted",
    "accepted",
    "rejected",
    "waitlisted",
    "withdrawn",
)
SUBMISSION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "submitted": ("under_review", "waitlisted", "rejected", "withdrawn"),
    "under_review": ("shortlisted", "waitlisted", "rejected", "withdrawn"),
    "shortlisted": ("accepted", "waitlisted", "rejected", "withdrawn"),
    "waitlisted": ("under_review", "shortlisted", "accepted", "rejected", "withdrawn"),
    "accepted": ("withdrawn",),
    "rejected": (),
    "withdrawn": (),
}
LIVE_SUBMISSION_STATES = ("submitted", "under_review", "shortlisted", "accepted", "waitlisted")
SLOT_STATUSES = ("scheduled", "confirmed", "performed", "cancelled")
LIVE_SLOT_STATUSES = ("scheduled", "confirmed", "performed")
SETTLEMENT_STATUSES = ("draft", "issued", "part_paid", "paid", "void")
LIVE_SETTLEMENT_STATUSES = ("draft", "issued", "part_paid", "paid")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "other")
MAX_MONEY_CENTS = 100_000_000
MAX_SLOT_MINUTES = 12 * 60


# ------------------------------------------------------------- fetchers
# Each entity has its own joined fetcher: codes of the things it points
# at travel with the row, so callers never re-query for a label.


def _festival_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, v.code AS venue_code, v.name AS venue_name,"
        " v.status AS venue_status FROM festivals f"
        " JOIN venues v ON v.id = f.venue_id WHERE f.code = ?",
        (clean_code(code, "festival code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"festival {code} not found", code="festival_not_found")
    return dict(row)


def _company_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*,"
        " (SELECT COUNT(*) FROM festival_submissions s"
        "   WHERE s.company_id = c.id) AS submissions,"
        " (SELECT COUNT(*) FROM festival_slots sl"
        "   WHERE sl.company_id = c.id AND sl.status = 'performed')"
        "   AS performed_slots"
        " FROM festival_companies c WHERE c.code = ?",
        (clean_code(code, "company code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"festival company {code} not found", code="company_not_found")
    return dict(row)


def _submission_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, f.code AS festival_code, f.status AS festival_status,"
        " f.starts_on AS festival_starts_on, f.ends_on AS festival_ends_on,"
        " c.code AS company_code, c.name AS company_name,"
        " c.status AS company_status,"
        " (SELECT COUNT(*) FROM festival_slots sl"
        "   WHERE sl.submission_id = s.id"
        "     AND sl.status IN ('scheduled', 'confirmed')) AS live_slots,"
        " (SELECT COUNT(*) FROM festival_slots sl"
        "   WHERE sl.submission_id = s.id AND sl.status = 'performed')"
        "   AS performed_slots"
        " FROM festival_submissions s"
        " JOIN festivals f ON f.id = s.festival_id"
        " JOIN festival_companies c ON c.id = s.company_id"
        " WHERE s.code = ?",
        (clean_code(code, "submission code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"festival submission {code} not found", code="submission_not_found")
    return dict(row)


def _slot_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT sl.*, f.code AS festival_code, f.status AS festival_status,"
        " f.starts_on AS festival_starts_on, f.ends_on AS festival_ends_on,"
        " f.venue_id AS venue_id, v.code AS venue_code,"
        " st.code AS stage_code, st.name AS stage_name,"
        " st.licensed_capacity AS licensed_capacity,"
        " st.status AS stage_status,"
        " sub.code AS submission_code, sub.title AS show_title,"
        " sub.genre AS genre, sub.runtime_minutes AS runtime_minutes,"
        " c.code AS company_code, c.name AS company_name"
        " FROM festival_slots sl"
        " JOIN festivals f ON f.id = sl.festival_id"
        " JOIN venues v ON v.id = f.venue_id"
        " JOIN stages st ON st.id = sl.stage_id"
        " JOIN festival_submissions sub ON sub.id = sl.submission_id"
        " JOIN festival_companies c ON c.id = sl.company_id"
        " WHERE sl.code = ?",
        (clean_code(code, "slot code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"festival slot {code} not found", code="slot_not_found")
    return dict(row)


def _settlement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT se.*, f.code AS festival_code, f.status AS festival_status,"
        " f.ends_on AS festival_ends_on, c.code AS company_code,"
        " c.name AS company_name"
        " FROM festival_settlements se"
        " JOIN festivals f ON f.id = se.festival_id"
        " JOIN festival_companies c ON c.id = se.company_id"
        " WHERE se.code = ?",
        (clean_code(code, "settlement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"festival settlement {code} not found", code="settlement_not_found")
    return dict(row)


def _slot_minutes(starts: datetime, ends: datetime) -> int:
    return int((ends - starts).total_seconds()) // 60


def _protected(
    starts: datetime, ends: datetime, turnaround_minutes: int
) -> tuple[datetime, datetime]:
    """The interval a slot keeps clear: window plus turnaround both sides."""
    buffer = timedelta(minutes=turnaround_minutes)
    return starts - buffer, ends + buffer


def _outstanding(settlement: dict[str, Any]) -> int:
    """Signed cents still to move; sign follows ``amount_due_cents``."""
    due = int(settlement["amount_due_cents"])
    paid = int(settlement["paid_cents"])
    if due > 0:
        return due - paid
    if due < 0:
        return due + paid
    return 0


# -------------------------------------------------------------- festivals


def create_festival(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    edition_year: int,
    venue_code: str,
    starts_on: str,
    ends_on: str,
    submission_deadline_on: str,
    default_turnaround_minutes: int = 30,
    default_split_bp: int = 7000,
    default_slot_fee_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one festival edition at a venue, in ``draft``.

    The submission deadline must fall on or before opening day, the
    default split is the company's share of net box office, and the
    default turnaround / slot fee are snapshotted onto slots as they
    are programmed.
    """
    actor = require_actor(actor)
    venue = venues.get_venue(conn, venue_code)
    if venue["status"] == "closed":
        raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
    festival_code = clean_code(code, "festival code")
    bounded_int(edition_year, "edition_year", minimum=2000, maximum=2100)
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    deadline = parse_date(submission_deadline_on, "submission_deadline_on")
    if ends < starts:
        raise ValidationError("ends_on must not be before starts_on", code="bad_festival_dates")
    if deadline > starts:
        raise ValidationError(
            "submission_deadline_on must fall on or before starts_on", code="deadline_after_opening"
        )
    bounded_int(default_turnaround_minutes, "default_turnaround_minutes", minimum=0, maximum=480)
    bounded_int(default_split_bp, "default_split_bp", minimum=0, maximum=10_000)
    bounded_cents(default_slot_fee_cents, "default_slot_fee_cents", maximum=MAX_MONEY_CENTS)
    with mutate(conn):
        if conn.execute("SELECT id FROM festivals WHERE code = ?", (festival_code,)).fetchone():
            raise ConflictError(f"festival {festival_code} already exists", code="festival_exists")
        cursor = conn.execute(
            "INSERT INTO festivals (code, name, edition_year, venue_id, starts_on,"
            " ends_on, submission_deadline_on, default_turnaround_minutes,"
            " default_split_bp, default_slot_fee_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                festival_code,
                clean_text(name, "name"),
                edition_year,
                venue["id"],
                starts.isoformat(),
                ends.isoformat(),
                deadline.isoformat(),
                default_turnaround_minutes,
                default_split_bp,
                default_slot_fee_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "festival.create",
            "festival",
            int(cursor.lastrowid or 0),
            {"code": festival_code, "venue": venue["code"], "edition_year": edition_year},
        )
    return get_festival(conn, festival_code)


def get_festival(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One festival with submission, slot and box-office tallies."""
    festival = _festival_record(conn, code)
    submissions = conn.execute(
        "SELECT state, COUNT(*) AS n FROM festival_submissions"
        " WHERE festival_id = ? GROUP BY state",
        (festival["id"],),
    ).fetchall()
    festival["submissions_by_state"] = {str(row["state"]): int(row["n"]) for row in submissions}
    slots = conn.execute(
        "SELECT COUNT(*) AS slots,"
        " COALESCE(SUM(status = 'performed'), 0) AS performed,"
        " COALESCE(SUM(status IN ('scheduled', 'confirmed')), 0) AS upcoming,"
        " COALESCE(SUM(status = 'cancelled'), 0) AS cancelled,"
        " COALESCE(SUM(CASE WHEN status = 'performed' THEN gross_cents ELSE 0 END), 0)"
        "   AS gross_cents,"
        " COALESCE(SUM(CASE WHEN status = 'performed' THEN refunds_cents ELSE 0 END), 0)"
        "   AS refunds_cents,"
        " COALESCE(SUM(CASE WHEN status = 'performed' THEN tickets_sold ELSE 0 END), 0)"
        "   AS tickets_sold"
        " FROM festival_slots WHERE festival_id = ?",
        (festival["id"],),
    ).fetchone()
    for key in (
        "slots",
        "performed",
        "upcoming",
        "cancelled",
        "gross_cents",
        "refunds_cents",
        "tickets_sold",
    ):
        festival[key] = int(slots[key])
    festival["net_cents"] = festival["gross_cents"] - festival["refunds_cents"]
    days = (
        parse_date(str(festival["ends_on"]), "ends_on")
        - parse_date(str(festival["starts_on"]), "starts_on")
    ).days + 1
    festival["festival_days"] = days
    return festival


def list_festivals(
    conn: sqlite3.Connection, *, status: str | None = None, venue_code: str | None = None
) -> list[dict[str, Any]]:
    """Festivals in date order, optionally filtered."""
    if status is not None:
        choice(status, FESTIVAL_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("f.status = ?")
        params.append(status)
    if venue_code is not None:
        clauses.append("f.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT f.code FROM festivals f " f"{where} ORDER BY f.starts_on, f.code", params
    ).fetchall()
    return [get_festival(conn, str(row["code"])) for row in rows]


def set_festival_defaults(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    default_turnaround_minutes: int | None = None,
    default_split_bp: int | None = None,
    default_slot_fee_cents: int | None = None,
) -> dict[str, Any]:
    """Change the defaults future slots snapshot; programmed slots keep theirs."""
    actor = require_actor(actor)
    festival = _festival_record(conn, code)
    if festival["status"] not in ("draft", "open_for_submissions", "programming"):
        raise StateError(
            f"festival {festival['code']} is {festival['status']}; defaults are frozen",
            code="festival_defaults_frozen",
        )
    updates: dict[str, int] = {}
    if default_turnaround_minutes is not None:
        updates["default_turnaround_minutes"] = bounded_int(
            default_turnaround_minutes, "default_turnaround_minutes", minimum=0, maximum=480
        )
    if default_split_bp is not None:
        updates["default_split_bp"] = bounded_int(
            default_split_bp, "default_split_bp", minimum=0, maximum=10_000
        )
    if default_slot_fee_cents is not None:
        updates["default_slot_fee_cents"] = bounded_cents(
            default_slot_fee_cents, "default_slot_fee_cents", maximum=MAX_MONEY_CENTS
        )
    if not updates:
        raise ValidationError("nothing to change", code="no_change_requested")
    with mutate(conn):
        assignments = records.assignments_sql(
            updates,
            frozenset({"default_slot_fee_cents", "default_split_bp", "default_turnaround_minutes"}),
        )
        conn.execute(
            f"UPDATE festivals SET {assignments} WHERE id = ?", (*updates.values(), festival["id"])
        )
        audit.record(
            conn, actor, "festival.defaults", "festival", int(festival["id"]), dict(updates)
        )
    return get_festival(conn, code)


def set_festival_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Move a festival along its lifecycle, guarding each gate.

    Going on sale needs at least one programmed slot; going live must
    fall inside the festival dates when ``on`` is given; completing
    needs no slot still scheduled or confirmed. Cancelling is refused
    once anything has performed or a settlement has been issued, and
    otherwise cancels every upcoming slot with it.
    """
    actor = require_actor(actor)
    choice(status, FESTIVAL_STATUSES, "status")
    festival = _festival_record(conn, code)
    current = str(festival["status"])
    if status == current:
        raise StateError(f"festival {festival['code']} is already {status}", code="no_change")
    if status not in FESTIVAL_TRANSITIONS[current]:
        raise StateError(
            f"festival {festival['code']} cannot move {current} -> {status}",
            code="bad_festival_transition",
        )
    on_date = parse_date(on, "on") if on else None
    starts = parse_date(str(festival["starts_on"]), "starts_on")
    ends = parse_date(str(festival["ends_on"]), "ends_on")
    cancelled_slots = 0
    with mutate(conn):
        if status == "on_sale":
            programmed = conn.execute(
                "SELECT COUNT(*) AS n FROM festival_slots WHERE festival_id = ?"
                " AND status IN ('scheduled', 'confirmed')",
                (festival["id"],),
            ).fetchone()["n"]
            if not programmed:
                raise StateError(
                    "programme at least one slot before going on sale", code="nothing_programmed"
                )
        if status == "live" and on_date is not None and not starts <= on_date <= ends:
            raise StateError(
                f"festival {festival['code']} runs {starts} to {ends};"
                f" it cannot go live on {on_date}",
                code="live_outside_dates",
            )
        if status == "completed":
            upcoming = conn.execute(
                "SELECT code FROM festival_slots WHERE festival_id = ?"
                " AND status IN ('scheduled', 'confirmed') ORDER BY starts_at",
                (festival["id"],),
            ).fetchall()
            if upcoming:
                codes = ", ".join(str(row["code"]) for row in upcoming)
                raise StateError(
                    f"slots still upcoming: {codes}; perform or cancel them first",
                    code="slots_upcoming",
                )
            if on_date is not None and on_date <= ends:
                raise StateError(
                    f"festival {festival['code']} ends {ends};" " it cannot complete before then",
                    code="complete_before_end",
                )
        if status == "cancelled":
            performed = conn.execute(
                "SELECT COUNT(*) AS n FROM festival_slots WHERE festival_id = ?"
                " AND status = 'performed'",
                (festival["id"],),
            ).fetchone()["n"]
            issued = conn.execute(
                "SELECT COUNT(*) AS n FROM festival_settlements WHERE festival_id = ?"
                " AND status IN ('issued', 'part_paid', 'paid')",
                (festival["id"],),
            ).fetchone()["n"]
            if performed or issued:
                raise StateError(
                    "a festival with performed slots or issued settlements" " cannot be cancelled",
                    code="festival_has_history",
                )
            note = clean_text(reason, "reason", allow_empty=True) or "festival cancelled"
            cursor = conn.execute(
                "UPDATE festival_slots SET status = 'cancelled', cancel_reason = ?"
                " WHERE festival_id = ? AND status IN ('scheduled', 'confirmed')",
                (note, festival["id"]),
            )
            cancelled_slots = int(cursor.rowcount)
        conn.execute("UPDATE festivals SET status = ? WHERE id = ?", (status, festival["id"]))
        audit.record(
            conn,
            actor,
            "festival.status",
            "festival",
            int(festival["id"]),
            {"from": current, "to": status, "cancelled_slots": cancelled_slots},
        )
    return get_festival(conn, code)


# -------------------------------------------------------------- companies


def add_company(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    contact_email: str,
    contact_name: str = "",
    home_city: str = "",
    home_country: str = "",
    status: str = "invited",
    notes: str = "",
) -> dict[str, Any]:
    """Register a visiting company; codes are unique across festivals."""
    actor = require_actor(actor)
    choice(status, ("invited", "applied", "confirmed"), "status")
    company_code = clean_code(code, "company code")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM festival_companies WHERE code = ?", (company_code,)
        ).fetchone():
            raise ConflictError(
                f"festival company {company_code} already exists", code="company_exists"
            )
        cursor = conn.execute(
            "INSERT INTO festival_companies (code, name, contact_name, contact_email,"
            " home_city, home_country, status, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                company_code,
                clean_text(name, "name"),
                clean_text(contact_name, "contact_name", allow_empty=True),
                clean_email(contact_email, "contact_email"),
                clean_text(home_city, "home_city", allow_empty=True),
                clean_text(home_country, "home_country", max_length=64, allow_empty=True),
                status,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "festival.company_add",
            "festival_company",
            int(cursor.lastrowid or 0),
            {"code": company_code, "status": status},
        )
    return get_company(conn, company_code)


def get_company(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One company with its settlement exposure across festivals."""
    company = _company_record(conn, code)
    money = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status IN ('issued', 'part_paid')"
        "  AND amount_due_cents > 0 THEN amount_due_cents - paid_cents ELSE 0 END), 0)"
        "   AS owed_to_company_cents,"
        " COALESCE(SUM(CASE WHEN status IN ('issued', 'part_paid')"
        "  AND amount_due_cents < 0 THEN -amount_due_cents - paid_cents ELSE 0 END), 0)"
        "   AS owed_by_company_cents,"
        " COALESCE(SUM(CASE WHEN status = 'paid' AND amount_due_cents > 0"
        "  THEN paid_cents ELSE 0 END), 0) AS paid_to_company_cents"
        " FROM festival_settlements WHERE company_id = ?",
        (company["id"],),
    ).fetchone()
    for key in ("owed_to_company_cents", "owed_by_company_cents", "paid_to_company_cents"):
        company[key] = int(money[key])
    return company


def list_companies(
    conn: sqlite3.Connection, *, status: str | None = None, home_country: str | None = None
) -> list[dict[str, Any]]:
    """Companies by name, optionally filtered by status or home country."""
    if status is not None:
        choice(status, COMPANY_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if home_country is not None:
        clauses.append("lower(home_country) = lower(?)")
        params.append(clean_text(home_country, "home_country", max_length=64))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM festival_companies {where} ORDER BY name, code", params
    ).fetchall()
    return [get_company(conn, str(row["code"])) for row in rows]


def set_company_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Move a company between invited/applied/confirmed/withdrawn/blacklisted.

    Blacklisting needs a reason. A company with upcoming slots cannot
    withdraw or be blacklisted -- cancel its slots first, so a
    programme never silently loses a performer.
    """
    actor = require_actor(actor)
    choice(status, COMPANY_STATUSES, "status")
    company = _company_record(conn, code)
    current = str(company["status"])
    if status == current:
        raise StateError(f"company {company['code']} is already {status}", code="no_change")
    if status not in COMPANY_TRANSITIONS[current]:
        raise StateError(
            f"company {company['code']} cannot move {current} -> {status}",
            code="bad_company_transition",
        )
    note = clean_text(reason, "reason", allow_empty=True)
    if status == "blacklisted" and not note:
        raise ValidationError("blacklisting a company needs a reason", code="reason_required")
    with mutate(conn):
        if status in ("withdrawn", "blacklisted"):
            upcoming = conn.execute(
                "SELECT code FROM festival_slots WHERE company_id = ?"
                " AND status IN ('scheduled', 'confirmed') ORDER BY starts_at",
                (company["id"],),
            ).fetchall()
            if upcoming:
                codes = ", ".join(str(row["code"]) for row in upcoming)
                raise StateError(
                    f"company {company['code']} still has upcoming slots: {codes}",
                    code="company_has_slots",
                )
        conn.execute(
            "UPDATE festival_companies SET status = ?, status_reason = ? WHERE id = ?",
            (status, note, company["id"]),
        )
        audit.record(
            conn,
            actor,
            "festival.company_status",
            "festival_company",
            int(company["id"]),
            {"from": current, "to": status, "reason": note},
        )
    return get_company(conn, code)


def update_company_contact(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    contact_name: str | None = None,
    contact_email: str | None = None,
    home_city: str | None = None,
    home_country: str | None = None,
) -> dict[str, Any]:
    """Correct a company's contact details without touching its status."""
    actor = require_actor(actor)
    company = _company_record(conn, code)
    updates: dict[str, str] = {}
    if contact_name is not None:
        updates["contact_name"] = clean_text(contact_name, "contact_name", allow_empty=True)
    if contact_email is not None:
        updates["contact_email"] = clean_email(contact_email, "contact_email")
    if home_city is not None:
        updates["home_city"] = clean_text(home_city, "home_city", allow_empty=True)
    if home_country is not None:
        updates["home_country"] = clean_text(
            home_country, "home_country", max_length=64, allow_empty=True
        )
    if not updates:
        raise ValidationError("nothing to change", code="no_change_requested")
    with mutate(conn):
        assignments = records.assignments_sql(
            updates, frozenset({"contact_email", "contact_name", "home_city", "home_country"})
        )
        conn.execute(
            f"UPDATE festival_companies SET {assignments} WHERE id = ?",
            (*updates.values(), company["id"]),
        )
        audit.record(
            conn,
            actor,
            "festival.company_contact",
            "festival_company",
            int(company["id"]),
            {"fields": sorted(updates)},
        )
    return get_company(conn, code)


# ------------------------------------------------------------ submissions


def submit_show(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    festival_code: str,
    company_code: str,
    title: str,
    genre: str = "theatre",
    runtime_minutes: int,
    company_size: int,
    asking_guarantee_cents: int = 0,
    synopsis: str = "",
    submitted_on: str,
) -> dict[str, Any]:
    """Enter one show for one festival while submissions are open.

    Refused after the deadline, while the festival is in any other
    state, from a withdrawn or blacklisted company, and when the same
    company already has a live submission of the same title at this
    festival (a rejected or withdrawn entry may be resubmitted under
    a new code). An invited company that submits becomes ``applied``.
    """
    actor = require_actor(actor)
    choice(genre, GENRES, "genre")
    festival = _festival_record(conn, festival_code)
    company = _company_record(conn, company_code)
    if festival["status"] != "open_for_submissions":
        raise StateError(
            f"festival {festival['code']} is {festival['status']};" " submissions are not open",
            code="submissions_closed",
        )
    submitted = parse_date(submitted_on, "submitted_on")
    deadline = parse_date(str(festival["submission_deadline_on"]), "submission_deadline_on")
    if submitted > deadline:
        raise StateError(
            f"submissions for {festival['code']} closed on {deadline};" f" {submitted} is too late",
            code="submission_deadline_passed",
        )
    if company["status"] in ("withdrawn", "blacklisted"):
        raise StateError(
            f"company {company['code']} is {company['status']} and cannot submit",
            code="company_cannot_submit",
        )
    submission_code = clean_code(code, "submission code")
    show_title = clean_text(title, "title")
    bounded_int(runtime_minutes, "runtime_minutes", minimum=1, maximum=720)
    bounded_int(company_size, "company_size", minimum=1, maximum=500)
    bounded_cents(asking_guarantee_cents, "asking_guarantee_cents", maximum=MAX_MONEY_CENTS)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM festival_submissions WHERE code = ?", (submission_code,)
        ).fetchone():
            raise ConflictError(
                f"submission {submission_code} already exists", code="submission_exists"
            )
        duplicate = conn.execute(
            "SELECT code FROM festival_submissions WHERE festival_id = ?"
            " AND company_id = ? AND lower(title) = lower(?)"
            " AND state NOT IN ('rejected', 'withdrawn')",
            (festival["id"], company["id"], show_title),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"company {company['code']} already has live submission"
                f" {duplicate['code']} for {show_title!r} at {festival['code']}",
                code="duplicate_submission",
            )
        cursor = conn.execute(
            "INSERT INTO festival_submissions (code, festival_id, company_id, title,"
            " genre, runtime_minutes, company_size, asking_guarantee_cents,"
            " synopsis, submitted_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                submission_code,
                festival["id"],
                company["id"],
                show_title,
                genre,
                runtime_minutes,
                company_size,
                asking_guarantee_cents,
                clean_text(synopsis, "synopsis", max_length=1000, allow_empty=True),
                submitted.isoformat(),
            ),
        )
        if company["status"] == "invited":
            conn.execute(
                "UPDATE festival_companies SET status = 'applied' WHERE id = ?", (company["id"],)
            )
        audit.record(
            conn,
            actor,
            "festival.submit",
            "festival_submission",
            int(cursor.lastrowid or 0),
            {
                "code": submission_code,
                "festival": festival["code"],
                "company": company["code"],
                "title": show_title,
            },
        )
    return get_submission(conn, submission_code)


def get_submission(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One submission, with its waitlist position when waitlisted."""
    submission = _submission_record(conn, code)
    submission["waitlist_position"] = None
    if submission["state"] == "waitlisted":
        ahead = conn.execute(
            "SELECT COUNT(*) AS n FROM festival_submissions"
            " WHERE festival_id = ? AND state = 'waitlisted'"
            " AND (submitted_on < ? OR (submitted_on = ? AND id < ?))",
            (
                submission["festival_id"],
                submission["submitted_on"],
                submission["submitted_on"],
                submission["id"],
            ),
        ).fetchone()["n"]
        submission["waitlist_position"] = int(ahead) + 1
    return submission


def list_submissions(
    conn: sqlite3.Connection,
    *,
    festival_code: str | None = None,
    company_code: str | None = None,
    state: str | None = None,
    genre: str | None = None,
) -> list[dict[str, Any]]:
    """Submissions in arrival order, optionally filtered."""
    if state is not None:
        choice(state, SUBMISSION_STATES, "state")
    if genre is not None:
        choice(genre, GENRES, "genre")
    clauses: list[str] = []
    params: list[Any] = []
    if festival_code is not None:
        clauses.append("s.festival_id = ?")
        params.append(_festival_record(conn, festival_code)["id"])
    if company_code is not None:
        clauses.append("s.company_id = ?")
        params.append(_company_record(conn, company_code)["id"])
    if state is not None:
        clauses.append("s.state = ?")
        params.append(state)
    if genre is not None:
        clauses.append("s.genre = ?")
        params.append(genre)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT s.code FROM festival_submissions s {where}" " ORDER BY s.submitted_on, s.id",
        params,
    ).fetchall()
    return [get_submission(conn, str(row["code"])) for row in rows]


def transition_submission(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    state: str,
    *,
    on: str,
    reason: str = "",
    agreed_guarantee_cents: int | None = None,
) -> dict[str, Any]:
    """Decide a submission: review, shortlist, accept, reject, waitlist.

    Acceptance is possible while the festival is open, programming or
    on sale; it fixes the agreed guarantee (defaulting to the asking
    guarantee) and confirms the company. Rejection needs a reason.
    Withdrawing an accepted show is refused while it still holds
    upcoming slots. Decisions cannot predate the submission.
    """
    actor = require_actor(actor)
    choice(state, SUBMISSION_STATES, "state")
    submission = _submission_record(conn, code)
    current = str(submission["state"])
    if state == current:
        raise StateError(f"submission {submission['code']} is already {state}", code="no_change")
    if state not in SUBMISSION_TRANSITIONS[current]:
        raise StateError(
            f"submission {submission['code']} cannot move {current} -> {state}",
            code="bad_submission_transition",
        )
    decided = parse_date(on, "on")
    if decided < parse_date(str(submission["submitted_on"]), "submitted_on"):
        raise ValidationError("a decision cannot predate the submission", code="decision_too_early")
    note = clean_text(reason, "reason", allow_empty=True)
    if state == "rejected" and not note:
        raise ValidationError("rejecting a submission needs a reason", code="reason_required")
    agreed: int | None = None
    if state == "accepted":
        if submission["festival_status"] not in ("open_for_submissions", "programming", "on_sale"):
            raise StateError(
                f"festival {submission['festival_code']} is"
                f" {submission['festival_status']}; shows can no longer be accepted",
                code="acceptance_closed",
            )
        if submission["company_status"] in ("withdrawn", "blacklisted"):
            raise StateError(
                f"company {submission['company_code']} is"
                f" {submission['company_status']} and cannot be accepted",
                code="company_cannot_be_accepted",
            )
        agreed = (
            int(submission["asking_guarantee_cents"])
            if agreed_guarantee_cents is None
            else bounded_cents(
                agreed_guarantee_cents, "agreed_guarantee_cents", maximum=MAX_MONEY_CENTS
            )
        )
    with mutate(conn):
        if state == "withdrawn" and int(submission["live_slots"]):
            raise StateError(
                f"submission {submission['code']} still holds"
                f" {submission['live_slots']} upcoming slot(s); cancel them first",
                code="submission_has_slots",
            )
        conn.execute(
            "UPDATE festival_submissions SET state = ?, decided_on = ?,"
            " decision_reason = ?, agreed_guarantee_cents ="
            "   CASE WHEN ? IS NULL THEN agreed_guarantee_cents ELSE ? END"
            " WHERE id = ?",
            (state, decided.isoformat(), note, agreed, agreed, submission["id"]),
        )
        if state == "accepted" and submission["company_status"] in ("invited", "applied"):
            conn.execute(
                "UPDATE festival_companies SET status = 'confirmed' WHERE id = ?",
                (submission["company_id"],),
            )
        audit.record(
            conn,
            actor,
            "festival.submission_state",
            "festival_submission",
            int(submission["id"]),
            {"from": current, "to": state, "agreed_guarantee_cents": agreed},
        )
    return get_submission(conn, code)


def waitlist(conn: sqlite3.Connection, festival_code: str) -> list[dict[str, Any]]:
    """The festival waitlist in promotion order (earliest submission first)."""
    return list_submissions(conn, festival_code=festival_code, state="waitlisted")


def promote_next_waitlisted(
    conn: sqlite3.Connection,
    actor: str,
    festival_code: str,
    *,
    on: str,
    agreed_guarantee_cents: int | None = None,
) -> dict[str, Any]:
    """Accept the longest-waiting waitlisted show, e.g. after a withdrawal.

    Promotion order is submission date, then arrival; a waitlisted
    company that has since withdrawn or been blacklisted is skipped
    only by failing loudly, so the programmer decides explicitly.
    """
    actor = require_actor(actor)
    queue = waitlist(conn, festival_code)
    if not queue:
        raise StateError(
            f"festival {festival_code.upper()} has no waitlisted submissions", code="waitlist_empty"
        )
    head = queue[0]
    promoted = transition_submission(
        conn,
        actor,
        str(head["code"]),
        "accepted",
        on=on,
        reason="promoted from waitlist",
        agreed_guarantee_cents=agreed_guarantee_cents,
    )
    return promoted


# ------------------------------------------------------------------ slots


def _check_slot_window(
    festival: dict[str, Any],
    submission: dict[str, Any],
    starts: datetime,
    ends: datetime,
    turnaround_minutes: int,
) -> None:
    """Window rules that need no other slot: dates, length, runtime fit."""
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_slot_window")
    minutes = _slot_minutes(starts, ends)
    if minutes > MAX_SLOT_MINUTES:
        raise ValidationError(
            f"a slot may run at most {MAX_SLOT_MINUTES} minutes, not {minutes}",
            code="slot_too_long",
        )
    first_day = parse_date(str(festival["starts_on"]), "starts_on")
    last_day = parse_date(str(festival["ends_on"]), "ends_on")
    if starts.date() < first_day or ends.date() > last_day:
        raise ValidationError(
            f"slot {format_datetime(starts)} to {format_datetime(ends)} falls"
            f" outside festival {festival['code']} ({first_day} to {last_day})",
            code="slot_outside_festival",
        )
    needed = int(submission["runtime_minutes"]) + turnaround_minutes
    if minutes < needed:
        raise ValidationError(
            f"slot is {minutes} minutes but {submission['title']!r} runs"
            f" {submission['runtime_minutes']} plus {turnaround_minutes}"
            f" turnaround ({needed} needed)",
            code="slot_too_short",
        )


def _check_slot_conflicts(
    conn: sqlite3.Connection,
    *,
    stage_id: int,
    stage_code: str,
    company_id: int,
    company_code: str,
    starts: datetime,
    ends: datetime,
    turnaround_minutes: int,
    exclude_slot_id: int | None,
) -> None:
    """Refuse protected-interval overlaps on the stage or for the company.

    Every live slot (scheduled, confirmed or performed -- a performed
    slot still occupied its stage) protects its window extended by
    its own turnaround on both sides. The candidate protects likewise,
    so back-to-back slots need a gap of at least the sum of both
    turnarounds; exactly that gap is allowed.
    """
    candidate_start, candidate_end = _protected(starts, ends, turnaround_minutes)
    rows = conn.execute(
        "SELECT sl.id, sl.code, sl.stage_id, sl.company_id, sl.starts_at,"
        " sl.ends_at, sl.turnaround_minutes, st.code AS stage_code,"
        " c.code AS company_code"
        " FROM festival_slots sl"
        " JOIN stages st ON st.id = sl.stage_id"
        " JOIN festival_companies c ON c.id = sl.company_id"
        " WHERE sl.status IN ('scheduled', 'confirmed', 'performed')"
        "   AND (sl.stage_id = ? OR sl.company_id = ?)",
        (stage_id, company_id),
    ).fetchall()
    for row in rows:
        if exclude_slot_id is not None and int(row["id"]) == exclude_slot_id:
            continue
        other_start, other_end = _protected(
            parse_datetime(str(row["starts_at"]), "starts_at"),
            parse_datetime(str(row["ends_at"]), "ends_at"),
            int(row["turnaround_minutes"]),
        )
        if candidate_start >= other_end or other_start >= candidate_end:
            continue
        if int(row["stage_id"]) == stage_id:
            raise ConflictError(
                f"stage {stage_code} is already occupied by slot {row['code']}"
                f" ({row['starts_at']} to {row['ends_at']},"
                f" {row['turnaround_minutes']}m turnaround)",
                code="stage_double_booked",
            )
        raise ConflictError(
            f"company {company_code} already performs in slot {row['code']}"
            f" on stage {row['stage_code']} ({row['starts_at']} to"
            f" {row['ends_at']}, {row['turnaround_minutes']}m turnaround)",
            code="company_double_booked",
        )


def _resolve_capacity(capacity: int | None, stage: dict[str, Any]) -> int:
    licensed = int(stage["licensed_capacity"])
    if capacity is None:
        if not licensed:
            raise ValidationError(
                f"stage {stage['code']} has no licensed capacity;"
                " pass an explicit slot capacity",
                code="capacity_required",
            )
        return licensed
    bounded_int(capacity, "capacity", minimum=1, maximum=100_000)
    if licensed and capacity > licensed:
        raise ValidationError(
            f"capacity {capacity} exceeds the licensed capacity {licensed}"
            f" of stage {stage['code']}",
            code="capacity_over_licensed",
        )
    return capacity


def schedule_slot(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    festival_code: str,
    submission_code: str,
    stage_code: str,
    starts_at: str,
    ends_at: str,
    capacity: int | None = None,
    ticket_price_cents: int = 0,
    slot_fee_cents: int | None = None,
    split_bp: int | None = None,
    turnaround_minutes: int | None = None,
) -> dict[str, Any]:
    """Programme one accepted show onto one of the festival venue's stages.

    Fee, split and turnaround default from the festival and snapshot
    onto the slot. Capacity defaults to the stage's licensed capacity
    and may never exceed it. Programming happens while the festival
    is ``programming``, ``on_sale`` or ``live`` (late additions).
    """
    actor = require_actor(actor)
    festival = _festival_record(conn, festival_code)
    submission = _submission_record(conn, submission_code)
    if int(submission["festival_id"]) != int(festival["id"]):
        raise ConflictError(
            f"submission {submission['code']} belongs to festival"
            f" {submission['festival_code']}, not {festival['code']}",
            code="submission_wrong_festival",
        )
    if submission["state"] != "accepted":
        raise StateError(
            f"submission {submission['code']} is {submission['state']};"
            " only accepted shows can be scheduled",
            code="submission_not_accepted",
        )
    if festival["status"] not in ("programming", "on_sale", "live"):
        raise StateError(
            f"festival {festival['code']} is {festival['status']};"
            " slots are programmed from the programming phase",
            code="festival_not_programming",
        )
    stage = venues.get_stage(conn, str(festival["venue_code"]), stage_code)
    if stage["status"] != "active":
        raise StateError(
            f"stage {stage['code']} is {stage['status']} and cannot host slots",
            code="stage_not_active",
        )
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    turnaround = (
        int(festival["default_turnaround_minutes"])
        if turnaround_minutes is None
        else bounded_int(turnaround_minutes, "turnaround_minutes", minimum=0, maximum=480)
    )
    _check_slot_window(festival, submission, starts, ends, turnaround)
    resolved_capacity = _resolve_capacity(capacity, stage)
    bounded_cents(ticket_price_cents, "ticket_price_cents", maximum=MAX_MONEY_CENTS)
    fee = (
        int(festival["default_slot_fee_cents"])
        if slot_fee_cents is None
        else bounded_cents(slot_fee_cents, "slot_fee_cents", maximum=MAX_MONEY_CENTS)
    )
    split = (
        int(festival["default_split_bp"])
        if split_bp is None
        else bounded_int(split_bp, "split_bp", minimum=0, maximum=10_000)
    )
    slot_code = clean_code(code, "slot code")
    with mutate(conn):
        if conn.execute("SELECT id FROM festival_slots WHERE code = ?", (slot_code,)).fetchone():
            raise ConflictError(f"slot {slot_code} already exists", code="slot_exists")
        _check_slot_conflicts(
            conn,
            stage_id=int(stage["id"]),
            stage_code=str(stage["code"]),
            company_id=int(submission["company_id"]),
            company_code=str(submission["company_code"]),
            starts=starts,
            ends=ends,
            turnaround_minutes=turnaround,
            exclude_slot_id=None,
        )
        cursor = conn.execute(
            "INSERT INTO festival_slots (code, festival_id, submission_id, company_id,"
            " stage_id, starts_at, ends_at, turnaround_minutes, capacity,"
            " ticket_price_cents, slot_fee_cents, split_bp)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                slot_code,
                festival["id"],
                submission["id"],
                submission["company_id"],
                stage["id"],
                format_datetime(starts),
                format_datetime(ends),
                turnaround,
                resolved_capacity,
                ticket_price_cents,
                fee,
                split,
            ),
        )
        audit.record(
            conn,
            actor,
            "festival.slot_schedule",
            "festival_slot",
            int(cursor.lastrowid or 0),
            {
                "code": slot_code,
                "festival": festival["code"],
                "submission": submission["code"],
                "stage": stage["code"],
                "starts_at": format_datetime(starts),
            },
        )
    return get_slot(conn, slot_code)


def get_slot(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One slot with duration, net box office and sell-through."""
    slot = _slot_record(conn, code)
    starts = parse_datetime(str(slot["starts_at"]), "starts_at")
    ends = parse_datetime(str(slot["ends_at"]), "ends_at")
    slot["duration_minutes"] = _slot_minutes(starts, ends)
    slot["net_cents"] = int(slot["gross_cents"]) - int(slot["refunds_cents"])
    slot["company_share_cents"] = apply_bp(slot["net_cents"], int(slot["split_bp"]))
    capacity = int(slot["capacity"])
    slot["sell_through_bp"] = (
        (int(slot["tickets_sold"]) * 10_000 + capacity // 2) // capacity if capacity else 0
    )
    return slot


def list_slots(
    conn: sqlite3.Connection,
    *,
    festival_code: str | None = None,
    stage_code: str | None = None,
    company_code: str | None = None,
    status: str | None = None,
    on_date: str | None = None,
) -> list[dict[str, Any]]:
    """Slots chronologically, optionally filtered (stage needs a festival)."""
    if status is not None:
        choice(status, SLOT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    festival: dict[str, Any] | None = None
    if festival_code is not None:
        festival = _festival_record(conn, festival_code)
        clauses.append("sl.festival_id = ?")
        params.append(festival["id"])
    if stage_code is not None:
        if festival is None:
            raise ValidationError(
                "filtering slots by stage needs a festival", code="festival_required"
            )
        stage = venues.get_stage(conn, str(festival["venue_code"]), stage_code)
        clauses.append("sl.stage_id = ?")
        params.append(stage["id"])
    if company_code is not None:
        clauses.append("sl.company_id = ?")
        params.append(_company_record(conn, company_code)["id"])
    if status is not None:
        clauses.append("sl.status = ?")
        params.append(status)
    if on_date is not None:
        day = parse_date(on_date, "on_date")
        clauses.append("substr(sl.starts_at, 1, 10) = ?")
        params.append(day.isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT sl.code FROM festival_slots sl {where}" " ORDER BY sl.starts_at, sl.code", params
    ).fetchall()
    return [get_slot(conn, str(row["code"])) for row in rows]


def reschedule_slot(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    starts_at: str,
    ends_at: str,
    stage_code: str | None = None,
) -> dict[str, Any]:
    """Move an upcoming slot, re-validating window, capacity and conflicts.

    Performed and cancelled slots are history and cannot move. Moving
    to another stage re-checks that stage's licence against the
    slot's existing capacity.
    """
    actor = require_actor(actor)
    slot = _slot_record(conn, code)
    if slot["status"] not in ("scheduled", "confirmed"):
        raise StateError(
            f"slot {slot['code']} is {slot['status']} and cannot be rescheduled",
            code="slot_not_reschedulable",
        )
    festival = _festival_record(conn, str(slot["festival_code"]))
    submission = _submission_record(conn, str(slot["submission_code"]))
    stage = venues.get_stage(
        conn, str(festival["venue_code"]), stage_code or str(slot["stage_code"])
    )
    if stage["status"] != "active":
        raise StateError(
            f"stage {stage['code']} is {stage['status']} and cannot host slots",
            code="stage_not_active",
        )
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    _check_slot_window(festival, submission, starts, ends, int(slot["turnaround_minutes"]))
    _resolve_capacity(int(slot["capacity"]), stage)
    with mutate(conn):
        _check_slot_conflicts(
            conn,
            stage_id=int(stage["id"]),
            stage_code=str(stage["code"]),
            company_id=int(slot["company_id"]),
            company_code=str(slot["company_code"]),
            starts=starts,
            ends=ends,
            turnaround_minutes=int(slot["turnaround_minutes"]),
            exclude_slot_id=int(slot["id"]),
        )
        conn.execute(
            "UPDATE festival_slots SET starts_at = ?, ends_at = ?, stage_id = ?" " WHERE id = ?",
            (format_datetime(starts), format_datetime(ends), stage["id"], slot["id"]),
        )
        audit.record(
            conn,
            actor,
            "festival.slot_reschedule",
            "festival_slot",
            int(slot["id"]),
            {
                "from": slot["starts_at"],
                "to": format_datetime(starts),
                "stage": stage["code"],
            },
        )
    return get_slot(conn, code)


def set_slot_terms(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    capacity: int | None = None,
    ticket_price_cents: int | None = None,
    slot_fee_cents: int | None = None,
    split_bp: int | None = None,
    turnaround_minutes: int | None = None,
) -> dict[str, Any]:
    """Renegotiate an upcoming slot's commercial terms.

    Capacity stays within the stage licence; a longer turnaround must
    still fit the window and keep the protected interval clear of
    neighbours on the stage and of the company's other slots.
    """
    actor = require_actor(actor)
    slot = _slot_record(conn, code)
    if slot["status"] not in ("scheduled", "confirmed"):
        raise StateError(
            f"slot {slot['code']} is {slot['status']}; its terms are closed",
            code="slot_terms_closed",
        )
    updates: dict[str, int] = {}
    if capacity is not None:
        stage = venues.get_stage(conn, str(slot["venue_code"]), str(slot["stage_code"]))
        updates["capacity"] = _resolve_capacity(capacity, stage)
    if ticket_price_cents is not None:
        updates["ticket_price_cents"] = bounded_cents(
            ticket_price_cents, "ticket_price_cents", maximum=MAX_MONEY_CENTS
        )
    if slot_fee_cents is not None:
        updates["slot_fee_cents"] = bounded_cents(
            slot_fee_cents, "slot_fee_cents", maximum=MAX_MONEY_CENTS
        )
    if split_bp is not None:
        updates["split_bp"] = bounded_int(split_bp, "split_bp", minimum=0, maximum=10_000)
    new_turnaround = int(slot["turnaround_minutes"])
    if turnaround_minutes is not None:
        new_turnaround = bounded_int(
            turnaround_minutes, "turnaround_minutes", minimum=0, maximum=480
        )
        updates["turnaround_minutes"] = new_turnaround
    if not updates:
        raise ValidationError("nothing to change", code="no_change_requested")
    starts = parse_datetime(str(slot["starts_at"]), "starts_at")
    ends = parse_datetime(str(slot["ends_at"]), "ends_at")
    if turnaround_minutes is not None:
        festival = _festival_record(conn, str(slot["festival_code"]))
        submission = _submission_record(conn, str(slot["submission_code"]))
        _check_slot_window(festival, submission, starts, ends, new_turnaround)
    with mutate(conn):
        if turnaround_minutes is not None:
            _check_slot_conflicts(
                conn,
                stage_id=int(slot["stage_id"]),
                stage_code=str(slot["stage_code"]),
                company_id=int(slot["company_id"]),
                company_code=str(slot["company_code"]),
                starts=starts,
                ends=ends,
                turnaround_minutes=new_turnaround,
                exclude_slot_id=int(slot["id"]),
            )
        assignments = records.assignments_sql(
            updates,
            frozenset(
                {
                    "capacity",
                    "slot_fee_cents",
                    "split_bp",
                    "ticket_price_cents",
                    "turnaround_minutes",
                }
            ),
        )
        conn.execute(
            f"UPDATE festival_slots SET {assignments} WHERE id = ?", (*updates.values(), slot["id"])
        )
        audit.record(
            conn, actor, "festival.slot_terms", "festival_slot", int(slot["id"]), dict(updates)
        )
    return get_slot(conn, code)


def confirm_slot(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Confirm a scheduled slot (contract signed, ready to sell/run)."""
    actor = require_actor(actor)
    slot = _slot_record(conn, code)
    if slot["status"] != "scheduled":
        raise StateError(
            f"slot {slot['code']} is {slot['status']}; only scheduled slots confirm",
            code="slot_not_scheduled",
        )
    with mutate(conn):
        conn.execute("UPDATE festival_slots SET status = 'confirmed' WHERE id = ?", (slot["id"],))
        audit.record(conn, actor, "festival.slot_confirm", "festival_slot", int(slot["id"]), {})
    return get_slot(conn, code)


def perform_slot(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Mark a confirmed slot performed once its window has ended."""
    actor = require_actor(actor)
    slot = _slot_record(conn, code)
    if slot["status"] != "confirmed":
        raise StateError(
            f"slot {slot['code']} is {slot['status']}; only confirmed slots perform",
            code="slot_not_confirmed",
        )
    moment = parse_datetime(on, "on")
    ends = parse_datetime(str(slot["ends_at"]), "ends_at")
    if moment < ends:
        raise StateError(
            f"slot {slot['code']} ends {slot['ends_at']};" " it cannot be performed before then",
            code="slot_not_finished",
        )
    with mutate(conn):
        conn.execute("UPDATE festival_slots SET status = 'performed' WHERE id = ?", (slot["id"],))
        audit.record(
            conn,
            actor,
            "festival.slot_perform",
            "festival_slot",
            int(slot["id"]),
            {"on": format_datetime(moment)},
        )
    return get_slot(conn, code)


def cancel_slot(conn: sqlite3.Connection, actor: str, code: str, *, reason: str) -> dict[str, Any]:
    """Cancel an upcoming slot, freeing its stage and the company.

    Performed slots and slots with box office recorded are history;
    cancelling needs a reason, which the schedule keeps visible.
    """
    actor = require_actor(actor)
    slot = _slot_record(conn, code)
    if slot["status"] not in ("scheduled", "confirmed"):
        raise StateError(
            f"slot {slot['code']} is {slot['status']} and cannot be cancelled",
            code="slot_not_cancellable",
        )
    note = clean_text(reason, "reason")
    with mutate(conn):
        conn.execute(
            "UPDATE festival_slots SET status = 'cancelled', cancel_reason = ?" " WHERE id = ?",
            (note, slot["id"]),
        )
        audit.record(
            conn, actor, "festival.slot_cancel", "festival_slot", int(slot["id"]), {"reason": note}
        )
    return get_slot(conn, code)


def record_boxoffice(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    gross_cents: int,
    tickets_sold: int,
    refunds_cents: int = 0,
    on: str,
) -> dict[str, Any]:
    """Record (or correct) one slot's final box office.

    The slot must be performed, or confirmed with its end already
    passed at ``on`` -- recording then marks it performed, which is
    how a live festival closes each show. Tickets may not exceed
    capacity, refunds may not exceed gross, and a slot already frozen
    into an issued settlement refuses correction (void and reissue).
    A draft settlement simply recomputes from the corrected figures.
    """
    actor = require_actor(actor)
    slot = _slot_record(conn, code)
    moment = parse_datetime(on, "on")
    ends = parse_datetime(str(slot["ends_at"]), "ends_at")
    if slot["status"] == "confirmed" and moment < ends:
        raise StateError(
            f"slot {slot['code']} ends {slot['ends_at']};"
            " box office is recorded after the performance",
            code="slot_not_finished",
        )
    if slot["status"] not in ("confirmed", "performed"):
        raise StateError(
            f"slot {slot['code']} is {slot['status']};"
            " box office needs a confirmed or performed slot",
            code="slot_not_performed",
        )
    bounded_cents(gross_cents, "gross_cents", maximum=MAX_MONEY_CENTS)
    bounded_cents(refunds_cents, "refunds_cents", maximum=MAX_MONEY_CENTS)
    bounded_int(tickets_sold, "tickets_sold", minimum=0, maximum=100_000)
    if tickets_sold > int(slot["capacity"]):
        raise ValidationError(
            f"tickets_sold {tickets_sold} exceeds slot capacity {slot['capacity']}",
            code="tickets_over_capacity",
        )
    if refunds_cents > gross_cents:
        raise ValidationError(
            f"refunds {refunds_cents} exceed gross {gross_cents}", code="refunds_over_gross"
        )
    with mutate(conn):
        frozen = conn.execute(
            "SELECT se.code FROM festival_settlement_lines line"
            " JOIN festival_settlements se ON se.id = line.settlement_id"
            " WHERE line.slot_id = ?"
            "   AND se.status IN ('issued', 'part_paid', 'paid')",
            (slot["id"],),
        ).fetchone()
        if frozen is not None:
            raise StateError(
                f"slot {slot['code']} is frozen into settlement {frozen['code']};"
                " void it before correcting box office",
                code="slot_settled",
            )
        conn.execute(
            "UPDATE festival_slots SET status = 'performed', gross_cents = ?,"
            " refunds_cents = ?, tickets_sold = ?, boxoffice_on = ? WHERE id = ?",
            (gross_cents, refunds_cents, tickets_sold, format_datetime(moment), slot["id"]),
        )
        audit.record(
            conn,
            actor,
            "festival.boxoffice",
            "festival_slot",
            int(slot["id"]),
            {
                "gross_cents": gross_cents,
                "refunds_cents": refunds_cents,
                "tickets_sold": tickets_sold,
            },
        )
    return get_slot(conn, code)


# ------------------------------------------------------------- settlements


def _settlement_lines(
    conn: sqlite3.Connection, festival_id: int, company_id: int
) -> list[dict[str, Any]]:
    """Computed lines for every performed slot of a company at a festival."""
    rows = conn.execute(
        "SELECT sl.id AS slot_id, sl.code AS slot_code, sl.starts_at,"
        " sl.tickets_sold, sl.gross_cents, sl.refunds_cents, sl.split_bp,"
        " sl.slot_fee_cents, sub.title AS show_title, st.code AS stage_code"
        " FROM festival_slots sl"
        " JOIN festival_submissions sub ON sub.id = sl.submission_id"
        " JOIN stages st ON st.id = sl.stage_id"
        " WHERE sl.festival_id = ? AND sl.company_id = ?"
        "   AND sl.status = 'performed' ORDER BY sl.starts_at, sl.code",
        (festival_id, company_id),
    ).fetchall()
    lines: list[dict[str, Any]] = []
    for row in rows:
        net = int(row["gross_cents"]) - int(row["refunds_cents"])
        share = apply_bp(net, int(row["split_bp"]))
        lines.append(
            {
                "slot_id": int(row["slot_id"]),
                "slot_code": str(row["slot_code"]),
                "show_title": str(row["show_title"]),
                "stage_code": str(row["stage_code"]),
                "starts_at": str(row["starts_at"]),
                "tickets_sold": int(row["tickets_sold"]),
                "gross_cents": int(row["gross_cents"]),
                "refunds_cents": int(row["refunds_cents"]),
                "net_cents": net,
                "split_bp": int(row["split_bp"]),
                "share_cents": share,
                "slot_fee_cents": int(row["slot_fee_cents"]),
                "line_due_cents": share - int(row["slot_fee_cents"]),
            }
        )
    return lines


def _check_settleable(
    conn: sqlite3.Connection, festival: dict[str, Any], company: dict[str, Any], as_of: date
) -> None:
    """Timing gate: festival over, or this company's run is finished."""
    slots = conn.execute(
        "SELECT code, status, boxoffice_on FROM festival_slots"
        " WHERE festival_id = ? AND company_id = ? ORDER BY starts_at",
        (festival["id"], company["id"]),
    ).fetchall()
    if not slots:
        raise StateError(
            f"company {company['code']} has no slots at festival {festival['code']}",
            code="nothing_to_settle",
        )
    performed = [row for row in slots if row["status"] == "performed"]
    if not performed:
        raise StateError(
            f"company {company['code']} performed nothing at"
            f" festival {festival['code']}; there is nothing to settle",
            code="nothing_to_settle",
        )
    upcoming = [row for row in slots if row["status"] in ("scheduled", "confirmed")]
    festival_over = as_of > parse_date(str(festival["ends_on"]), "ends_on")
    if upcoming and not festival_over:
        codes = ", ".join(str(row["code"]) for row in upcoming)
        raise StateError(
            f"company {company['code']} still has upcoming slots at"
            f" {festival['code']}: {codes}; settle after the festival"
            f" ends ({festival['ends_on']}) or once its run is finished",
            code="settlement_too_early",
        )
    if upcoming and festival_over:
        codes = ", ".join(str(row["code"]) for row in upcoming)
        raise StateError(
            f"slots {codes} never performed or cancelled;" " resolve them before settling",
            code="slots_unresolved",
        )
    missing = [str(row["code"]) for row in performed if row["boxoffice_on"] is None]
    if missing:
        raise StateError(
            f"box office not recorded for performed slot(s): {', '.join(missing)}",
            code="boxoffice_missing",
        )


def _default_guarantee(conn: sqlite3.Connection, festival_id: int, company_id: int) -> int:
    """Sum of agreed guarantees for shows that actually performed."""
    row = conn.execute(
        "SELECT COALESCE(SUM(agreed), 0) AS total FROM ("
        " SELECT DISTINCT sub.id, sub.agreed_guarantee_cents AS agreed"
        " FROM festival_submissions sub"
        " JOIN festival_slots sl ON sl.submission_id = sub.id"
        " WHERE sub.festival_id = ? AND sub.company_id = ?"
        "   AND sl.status = 'performed')",
        (festival_id, company_id),
    ).fetchone()
    return int(row["total"])


def _write_settlement_figures(
    conn: sqlite3.Connection, settlement_id: int, lines: list[dict[str, Any]], guarantee_cents: int
) -> dict[str, int]:
    """Replace a draft's lines and totals; returns the totals written."""
    conn.execute("DELETE FROM festival_settlement_lines WHERE settlement_id = ?", (settlement_id,))
    for line in lines:
        conn.execute(
            "INSERT INTO festival_settlement_lines (settlement_id, slot_id,"
            " tickets_sold, gross_cents, refunds_cents, net_cents, split_bp,"
            " share_cents, slot_fee_cents, line_due_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                settlement_id,
                line["slot_id"],
                line["tickets_sold"],
                line["gross_cents"],
                line["refunds_cents"],
                line["net_cents"],
                line["split_bp"],
                line["share_cents"],
                line["slot_fee_cents"],
                line["line_due_cents"],
            ),
        )
    gross = sum(int(line["gross_cents"]) for line in lines)
    refunds = sum(int(line["refunds_cents"]) for line in lines)
    share = sum(int(line["share_cents"]) for line in lines)
    fees = sum(int(line["slot_fee_cents"]) for line in lines)
    topup = max(0, guarantee_cents - share)
    totals = {
        "gross_cents": gross,
        "refunds_cents": refunds,
        "net_cents": gross - refunds,
        "share_cents": share,
        "guarantee_topup_cents": topup,
        "fees_cents": fees,
        "amount_due_cents": share + topup - fees,
    }
    conn.execute(
        "UPDATE festival_settlements SET gross_cents = ?, refunds_cents = ?,"
        " net_cents = ?, share_cents = ?, guarantee_topup_cents = ?,"
        " fees_cents = ?, amount_due_cents = ? WHERE id = ?",
        (
            totals["gross_cents"],
            totals["refunds_cents"],
            totals["net_cents"],
            totals["share_cents"],
            totals["guarantee_topup_cents"],
            totals["fees_cents"],
            totals["amount_due_cents"],
            settlement_id,
        ),
    )
    return totals


def create_settlement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    festival_code: str,
    company_code: str,
    as_of: str,
    guarantee_cents: int | None = None,
) -> dict[str, Any]:
    """Draft one company's settlement for one festival.

    The guarantee defaults to the agreed guarantees of the company's
    performed shows; pass it explicitly (including zero) to override.
    One live settlement per company per festival.
    """
    actor = require_actor(actor)
    festival = _festival_record(conn, festival_code)
    company = _company_record(conn, company_code)
    as_of_date = parse_date(as_of, "as_of")
    guarantee = (
        _default_guarantee(conn, int(festival["id"]), int(company["id"]))
        if guarantee_cents is None
        else bounded_cents(guarantee_cents, "guarantee_cents", maximum=MAX_MONEY_CENTS)
    )
    settlement_code = clean_code(code, "settlement code")
    with mutate(conn):
        _check_settleable(conn, festival, company, as_of_date)
        if conn.execute(
            "SELECT id FROM festival_settlements WHERE code = ?", (settlement_code,)
        ).fetchone():
            raise ConflictError(
                f"settlement {settlement_code} already exists", code="settlement_exists"
            )
        live = conn.execute(
            "SELECT code FROM festival_settlements WHERE festival_id = ?"
            " AND company_id = ? AND status IN ('draft', 'issued', 'part_paid', 'paid')",
            (festival["id"], company["id"]),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"company {company['code']} already has live settlement"
                f" {live['code']} at {festival['code']}; void it to reissue",
                code="settlement_exists",
            )
        cursor = conn.execute(
            "INSERT INTO festival_settlements (code, festival_id, company_id,"
            " as_of, guarantee_cents, created_by) VALUES (?, ?, ?, ?, ?, ?)",
            (
                settlement_code,
                festival["id"],
                company["id"],
                as_of_date.isoformat(),
                guarantee,
                actor,
            ),
        )
        settlement_id = int(cursor.lastrowid or 0)
        lines = _settlement_lines(conn, int(festival["id"]), int(company["id"]))
        totals = _write_settlement_figures(conn, settlement_id, lines, guarantee)
        audit.record(
            conn,
            actor,
            "festival.settlement_create",
            "festival_settlement",
            settlement_id,
            {
                "code": settlement_code,
                "festival": festival["code"],
                "company": company["code"],
                "amount_due_cents": totals["amount_due_cents"],
            },
        )
    return get_settlement(conn, settlement_code)


def get_settlement(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One settlement with its lines, payments and signed outstanding."""
    settlement = _settlement_record(conn, code)
    lines = conn.execute(
        "SELECT line.*, sl.code AS slot_code, sl.starts_at,"
        " sub.title AS show_title, st.code AS stage_code"
        " FROM festival_settlement_lines line"
        " JOIN festival_slots sl ON sl.id = line.slot_id"
        " JOIN festival_submissions sub ON sub.id = sl.submission_id"
        " JOIN stages st ON st.id = sl.stage_id"
        " WHERE line.settlement_id = ? ORDER BY sl.starts_at, sl.code",
        (settlement["id"],),
    ).fetchall()
    settlement["lines"] = rows_list(lines)
    payments = conn.execute(
        "SELECT * FROM festival_payments WHERE settlement_id = ?" " ORDER BY paid_on, id",
        (settlement["id"],),
    ).fetchall()
    settlement["payments"] = rows_list(payments)
    settlement["outstanding_cents"] = _outstanding(settlement)
    due = int(settlement["amount_due_cents"])
    settlement["direction"] = "to_company" if due > 0 else "from_company" if due < 0 else "settled"
    return settlement


def list_settlements(
    conn: sqlite3.Connection,
    *,
    festival_code: str | None = None,
    company_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Settlements by festival and company, optionally filtered."""
    if status is not None:
        choice(status, SETTLEMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if festival_code is not None:
        clauses.append("se.festival_id = ?")
        params.append(_festival_record(conn, festival_code)["id"])
    if company_code is not None:
        clauses.append("se.company_id = ?")
        params.append(_company_record(conn, company_code)["id"])
    if status is not None:
        clauses.append("se.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT se.code FROM festival_settlements se"
        " JOIN festivals f ON f.id = se.festival_id"
        " JOIN festival_companies c ON c.id = se.company_id "
        f"{where} ORDER BY f.starts_on, c.name, se.code",
        params,
    ).fetchall()
    return [get_settlement(conn, str(row["code"])) for row in rows]


def recompute_settlement(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    as_of: str,
    guarantee_cents: int | None = None,
) -> dict[str, Any]:
    """Rebuild a draft settlement's lines from current box office.

    Issued settlements are frozen statements; correcting one means
    voiding and reissuing, never quietly recomputing under a company.
    """
    actor = require_actor(actor)
    settlement = _settlement_record(conn, code)
    if settlement["status"] != "draft":
        raise StateError(
            f"settlement {settlement['code']} is {settlement['status']};" " only drafts recompute",
            code="settlement_frozen",
        )
    festival = _festival_record(conn, str(settlement["festival_code"]))
    company = _company_record(conn, str(settlement["company_code"]))
    as_of_date = parse_date(as_of, "as_of")
    guarantee = (
        int(settlement["guarantee_cents"])
        if guarantee_cents is None
        else bounded_cents(guarantee_cents, "guarantee_cents", maximum=MAX_MONEY_CENTS)
    )
    with mutate(conn):
        _check_settleable(conn, festival, company, as_of_date)
        conn.execute(
            "UPDATE festival_settlements SET as_of = ?, guarantee_cents = ? WHERE id = ?",
            (as_of_date.isoformat(), guarantee, settlement["id"]),
        )
        lines = _settlement_lines(conn, int(festival["id"]), int(company["id"]))
        totals = _write_settlement_figures(conn, int(settlement["id"]), lines, guarantee)
        audit.record(
            conn,
            actor,
            "festival.settlement_recompute",
            "festival_settlement",
            int(settlement["id"]),
            {"amount_due_cents": totals["amount_due_cents"]},
        )
    return get_settlement(conn, code)


def issue_settlement(
    conn: sqlite3.Connection, actor: str, code: str, *, issued_on: str, due_on: str
) -> dict[str, Any]:
    """Issue a draft settlement, freezing its lines.

    A zero amount due issues straight to ``paid`` -- there is nothing
    to move in either direction.
    """
    actor = require_actor(actor)
    settlement = _settlement_record(conn, code)
    if settlement["status"] != "draft":
        raise StateError(
            f"settlement {settlement['code']} is {settlement['status']};" " only drafts issue",
            code="settlement_not_draft",
        )
    issued = parse_date(issued_on, "issued_on")
    due = parse_date(due_on, "due_on")
    if due < issued:
        raise ValidationError("due_on must not be before issued_on", code="bad_due_date")
    if issued < parse_date(str(settlement["as_of"]), "as_of"):
        raise ValidationError(
            "a settlement cannot issue before its as-of date", code="issue_before_as_of"
        )
    zero = int(settlement["amount_due_cents"]) == 0
    with mutate(conn):
        conn.execute(
            "UPDATE festival_settlements SET status = ?, issued_on = ?,"
            " due_on = ?, issued_by = ?, paid_on = ? WHERE id = ?",
            (
                "paid" if zero else "issued",
                issued.isoformat(),
                due.isoformat(),
                actor,
                issued.isoformat() if zero else None,
                settlement["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "festival.settlement_issue",
            "festival_settlement",
            int(settlement["id"]),
            {"amount_due_cents": int(settlement["amount_due_cents"]), "due_on": due.isoformat()},
        )
    return get_settlement(conn, code)


def void_settlement(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str, approved_by: str
) -> dict[str, Any]:
    """Void a draft or issued settlement so the pair can be reissued.

    The approver must be neither the settlement's creator nor the
    person recording the void, and a settlement with payments against
    it can never be voided -- money already moved is history.
    """
    actor = require_actor(actor)
    settlement = _settlement_record(conn, code)
    if settlement["status"] not in ("draft", "issued"):
        raise StateError(
            f"settlement {settlement['code']} is {settlement['status']}" " and cannot be voided",
            code="settlement_not_voidable",
        )
    note = clean_text(reason, "reason")
    approver = clean_text(approved_by, "approved_by")
    if approver.lower() == str(settlement["created_by"]).lower():
        raise StateError("the void approver cannot be the creator", code="self_approval")
    if approver.lower() == actor.lower():
        raise StateError(
            "the void approver cannot be the person recording it", code="self_approval"
        )
    with mutate(conn):
        if int(settlement["paid_cents"]):
            raise StateError(
                f"settlement {settlement['code']} already has payments;" " it cannot be voided",
                code="settlement_has_payments",
            )
        conn.execute(
            "UPDATE festival_settlements SET status = 'void', void_reason = ?,"
            " void_approved_by = ? WHERE id = ?",
            (note, approver, settlement["id"]),
        )
        audit.record(
            conn,
            actor,
            "festival.settlement_void",
            "festival_settlement",
            int(settlement["id"]),
            {"reason": note, "approved_by": approver},
        )
    return get_settlement(conn, code)


def record_settlement_payment(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    reference: str,
    method: str = "bank_transfer",
) -> dict[str, Any]:
    """Ledger one payment against an issued settlement.

    Direction follows the sign of the amount due: positive settles
    festival-to-company, negative is the company repaying fees that
    outran its share. Overpaying the absolute outstanding is refused;
    the settlement moves ``issued`` -> ``part_paid`` -> ``paid``.
    """
    actor = require_actor(actor)
    choice(method, PAYMENT_METHODS, "method")
    settlement = _settlement_record(conn, code)
    if settlement["status"] not in ("issued", "part_paid"):
        raise StateError(
            f"settlement {settlement['code']} is {settlement['status']};"
            " payments need an issued settlement",
            code="settlement_not_issued",
        )
    bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    paid_date = parse_date(paid_on, "paid_on")
    if paid_date < parse_date(str(settlement["issued_on"]), "issued_on"):
        raise ValidationError(
            "a payment cannot predate the settlement issue", code="payment_before_issue"
        )
    outstanding = abs(_outstanding(settlement))
    if amount_cents > outstanding:
        raise ConflictError(
            f"payment {amount_cents} exceeds the outstanding {outstanding}"
            f" on settlement {settlement['code']}",
            code="settlement_overpaid",
        )
    due = int(settlement["amount_due_cents"])
    direction = "to_company" if due > 0 else "from_company"
    new_paid = int(settlement["paid_cents"]) + amount_cents
    settled = new_paid == abs(due)
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO festival_payments (settlement_id, direction, amount_cents,"
            " method, reference, paid_on, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                settlement["id"],
                direction,
                amount_cents,
                method,
                clean_text(reference, "reference", max_length=128),
                paid_date.isoformat(),
                actor,
            ),
        )
        conn.execute(
            "UPDATE festival_settlements SET paid_cents = ?, status = ?,"
            " paid_on = ? WHERE id = ?",
            (
                new_paid,
                "paid" if settled else "part_paid",
                paid_date.isoformat() if settled else None,
                settlement["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "festival.settlement_payment",
            "festival_settlement",
            int(settlement["id"]),
            {
                "payment_id": int(cursor.lastrowid or 0),
                "direction": direction,
                "amount_cents": amount_cents,
                "settled": settled,
            },
        )
    return get_settlement(conn, code)


def list_settlement_payments(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """The payment ledger for one settlement, oldest first."""
    settlement = get_settlement(conn, code)
    payments: list[dict[str, Any]] = settlement["payments"]
    return payments


# ---------------------------------------------------------------- reports


def schedule_report(
    conn: sqlite3.Connection,
    festival_code: str,
    *,
    stage_code: str | None = None,
    on_date: str | None = None,
    include_cancelled: bool = False,
) -> dict[str, Any]:
    """The programme grouped by day, then stage, chronologically."""
    festival = get_festival(conn, festival_code)
    slots = list_slots(conn, festival_code=festival_code, stage_code=stage_code, on_date=on_date)
    if not include_cancelled:
        slots = [slot for slot in slots if slot["status"] != "cancelled"]
    days: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for slot in slots:
        day = str(slot["starts_at"])[:10]
        days.setdefault(day, {}).setdefault(str(slot["stage_code"]), []).append(slot)
    return {
        "festival_code": festival["code"],
        "festival_name": festival["name"],
        "status": festival["status"],
        "starts_on": festival["starts_on"],
        "ends_on": festival["ends_on"],
        "slot_count": len(slots),
        "days": [
            {
                "date": day,
                "stages": [
                    {"stage_code": stage, "slots": stage_slots}
                    for stage, stage_slots in sorted(stages.items())
                ],
            }
            for day, stages in sorted(days.items())
        ],
    }


def utilisation_report(conn: sqlite3.Connection, festival_code: str) -> dict[str, Any]:
    """Per-stage use of the festival window and of seat capacity.

    Minutes used counts live slots (scheduled, confirmed, performed)
    against the whole festival window in minutes; tickets compare
    performed sales with the capacity those performed slots offered.
    Stages at the venue with no slots still appear, at zero.
    """
    festival = get_festival(conn, festival_code)
    window_minutes = int(festival["festival_days"]) * 24 * 60
    rows = conn.execute(
        "SELECT st.code AS stage_code, st.name AS stage_name,"
        " st.licensed_capacity,"
        " COALESCE(SUM(sl.status IN ('scheduled', 'confirmed', 'performed')), 0)"
        "   AS live_slots,"
        " COALESCE(SUM(sl.status = 'performed'), 0) AS performed_slots,"
        " COALESCE(SUM(sl.status = 'cancelled'), 0) AS cancelled_slots,"
        " COALESCE(SUM(CASE WHEN sl.status = 'performed'"
        "   THEN sl.capacity ELSE 0 END), 0) AS performed_capacity,"
        " COALESCE(SUM(CASE WHEN sl.status = 'performed'"
        "   THEN sl.tickets_sold ELSE 0 END), 0) AS tickets_sold,"
        " COALESCE(SUM(CASE WHEN sl.status = 'performed'"
        "   THEN sl.gross_cents - sl.refunds_cents ELSE 0 END), 0) AS net_cents"
        " FROM stages st"
        " LEFT JOIN festival_slots sl"
        "   ON sl.stage_id = st.id AND sl.festival_id = ?"
        " WHERE st.venue_id = ? GROUP BY st.id ORDER BY st.code",
        (festival["id"], festival["venue_id"]),
    ).fetchall()
    minutes: dict[str, int] = {}
    for slot in list_slots(conn, festival_code=festival_code):
        if slot["status"] in LIVE_SLOT_STATUSES:
            stage = str(slot["stage_code"])
            minutes[stage] = minutes.get(stage, 0) + int(slot["duration_minutes"])
    stages: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        used = minutes.get(str(entry["stage_code"]), 0)
        entry["minutes_used"] = used
        entry["window_minutes"] = window_minutes
        entry["utilisation_bp"] = (
            (used * 10_000 + window_minutes // 2) // window_minutes if window_minutes else 0
        )
        capacity = int(entry["performed_capacity"])
        entry["sell_through_bp"] = (
            (int(entry["tickets_sold"]) * 10_000 + capacity // 2) // capacity if capacity else 0
        )
        for key in (
            "licensed_capacity",
            "live_slots",
            "performed_slots",
            "cancelled_slots",
            "performed_capacity",
            "tickets_sold",
            "net_cents",
        ):
            entry[key] = int(entry[key])
        stages.append(entry)
    return {
        "festival_code": festival["code"],
        "festival_days": festival["festival_days"],
        "window_minutes": window_minutes,
        "stages": stages,
    }


def company_summary(conn: sqlite3.Connection, festival_code: str) -> dict[str, Any]:
    """Every company that submitted, with slots, box office, settlement."""
    festival = get_festival(conn, festival_code)
    rows = conn.execute(
        "SELECT c.code AS company_code, c.name AS company_name,"
        " c.status AS company_status,"
        " COUNT(DISTINCT sub.id) AS submissions,"
        " COALESCE(SUM(sub.state = 'accepted'), 0) AS accepted,"
        " COALESCE(SUM(sub.state = 'waitlisted'), 0) AS waitlisted"
        " FROM festival_companies c"
        " JOIN festival_submissions sub"
        "   ON sub.company_id = c.id AND sub.festival_id = ?"
        " GROUP BY c.id ORDER BY c.name, c.code",
        (festival["id"],),
    ).fetchall()
    companies: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        slots = conn.execute(
            "SELECT COUNT(*) AS slots,"
            " COALESCE(SUM(status = 'performed'), 0) AS performed,"
            " COALESCE(SUM(status IN ('scheduled', 'confirmed')), 0) AS upcoming,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN tickets_sold ELSE 0 END), 0) AS tickets_sold,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN gross_cents ELSE 0 END), 0) AS gross_cents,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN refunds_cents ELSE 0 END), 0) AS refunds_cents,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN slot_fee_cents ELSE 0 END), 0) AS fees_cents"
            " FROM festival_slots WHERE festival_id = ?"
            "   AND company_id = (SELECT id FROM festival_companies"
            "                      WHERE code = ?)",
            (festival["id"], entry["company_code"]),
        ).fetchone()
        for key in (
            "slots",
            "performed",
            "upcoming",
            "tickets_sold",
            "gross_cents",
            "refunds_cents",
            "fees_cents",
        ):
            entry[key] = int(slots[key])
        entry["net_cents"] = entry["gross_cents"] - entry["refunds_cents"]
        share = 0
        for slot in list_slots(
            conn, festival_code=festival_code, company_code=str(entry["company_code"])
        ):
            if slot["status"] == "performed":
                share += int(slot["company_share_cents"])
        entry["share_cents"] = share
        entry["submissions"] = int(entry["submissions"])
        entry["accepted"] = int(entry["accepted"])
        entry["waitlisted"] = int(entry["waitlisted"])
        live = conn.execute(
            "SELECT code, status, amount_due_cents, paid_cents"
            " FROM festival_settlements WHERE festival_id = ?"
            "   AND company_id = (SELECT id FROM festival_companies"
            "                      WHERE code = ?)"
            "   AND status IN ('draft', 'issued', 'part_paid', 'paid')",
            (festival["id"], entry["company_code"]),
        ).fetchone()
        if live is None:
            entry["settlement_code"] = None
            entry["settlement_status"] = None
            entry["amount_due_cents"] = None
            entry["outstanding_cents"] = None
        else:
            entry["settlement_code"] = str(live["code"])
            entry["settlement_status"] = str(live["status"])
            entry["amount_due_cents"] = int(live["amount_due_cents"])
            entry["outstanding_cents"] = _outstanding(dict(live))
        companies.append(entry)
    return {"festival_code": festival["code"], "companies": companies}


def settlement_summary(
    conn: sqlite3.Connection, *, festival_code: str | None = None, as_of: str
) -> dict[str, Any]:
    """Settlement exposure: what is owed each way, and what is overdue."""
    as_of_date = parse_date(as_of, "as_of")
    settlements = list_settlements(conn, festival_code=festival_code)
    by_status: dict[str, dict[str, int]] = {}
    owed_to_companies = 0
    owed_by_companies = 0
    overdue: list[dict[str, Any]] = []
    for settlement in settlements:
        bucket = by_status.setdefault(
            str(settlement["status"]), {"count": 0, "amount_due_cents": 0}
        )
        bucket["count"] += 1
        bucket["amount_due_cents"] += int(settlement["amount_due_cents"])
        if settlement["status"] in ("issued", "part_paid"):
            outstanding = int(settlement["outstanding_cents"])
            if outstanding > 0:
                owed_to_companies += outstanding
            elif outstanding < 0:
                owed_by_companies += -outstanding
            due_on = settlement["due_on"]
            if due_on is not None and parse_date(str(due_on), "due_on") < as_of_date:
                overdue.append(
                    {
                        "code": settlement["code"],
                        "festival_code": settlement["festival_code"],
                        "company_code": settlement["company_code"],
                        "due_on": due_on,
                        "outstanding_cents": outstanding,
                    }
                )
    return {
        "festival_code": festival_code.upper() if festival_code else None,
        "as_of": as_of_date.isoformat(),
        "by_status": by_status,
        "owed_to_companies_cents": owed_to_companies,
        "owed_by_companies_cents": owed_by_companies,
        "overdue": overdue,
        "overdue_count": len(overdue),
    }


def pipeline_report(conn: sqlite3.Connection, festival_code: str) -> dict[str, Any]:
    """Submissions by state and genre, acceptance rate and the waitlist."""
    festival = get_festival(conn, festival_code)
    submissions = list_submissions(conn, festival_code=festival_code)
    by_state = {state: 0 for state in SUBMISSION_STATES}
    by_genre: dict[str, int] = {}
    for submission in submissions:
        by_state[str(submission["state"])] += 1
        genre = str(submission["genre"])
        by_genre[genre] = by_genre.get(genre, 0) + 1
    decided = by_state["accepted"] + by_state["rejected"]
    return {
        "festival_code": festival["code"],
        "festival_status": festival["status"],
        "submission_deadline_on": festival["submission_deadline_on"],
        "total": len(submissions),
        "by_state": by_state,
        "by_genre": by_genre,
        "acceptance_bp": (
            (by_state["accepted"] * 10_000 + decided // 2) // decided if decided else 0
        ),
        "waitlist": [
            {
                "position": entry["waitlist_position"],
                "code": entry["code"],
                "company_code": entry["company_code"],
                "title": entry["title"],
                "submitted_on": entry["submitted_on"],
            }
            for entry in submissions
            if entry["state"] == "waitlisted"
        ],
    }


def digest(conn: sqlite3.Connection, festival_code: str, *, as_of: str) -> dict[str, Any]:
    """One-screen position: programme, box office, money, loose ends."""
    as_of_date = parse_date(as_of, "as_of")
    festival = get_festival(conn, festival_code)
    slots = list_slots(conn, festival_code=festival_code)
    missing_boxoffice = [
        str(slot["code"])
        for slot in slots
        if slot["status"] == "performed" and slot["boxoffice_on"] is None
    ]
    next_slots = [
        {
            "code": slot["code"],
            "stage_code": slot["stage_code"],
            "company_code": slot["company_code"],
            "title": slot["show_title"],
            "starts_at": slot["starts_at"],
            "status": slot["status"],
        }
        for slot in slots
        if slot["status"] in ("scheduled", "confirmed")
        and str(slot["starts_at"])[:10] >= as_of_date.isoformat()
    ][:10]
    summary = settlement_summary(conn, festival_code=festival_code, as_of=as_of)
    pipeline = pipeline_report(conn, festival_code)
    return {
        "festival_code": festival["code"],
        "festival_name": festival["name"],
        "status": festival["status"],
        "as_of": as_of_date.isoformat(),
        "starts_on": festival["starts_on"],
        "ends_on": festival["ends_on"],
        "submissions": pipeline["total"],
        "submissions_by_state": pipeline["by_state"],
        "slots": festival["slots"],
        "performed_slots": festival["performed"],
        "upcoming_slots": festival["upcoming"],
        "cancelled_slots": festival["cancelled"],
        "tickets_sold": festival["tickets_sold"],
        "gross_cents": festival["gross_cents"],
        "refunds_cents": festival["refunds_cents"],
        "net_cents": festival["net_cents"],
        "missing_boxoffice": missing_boxoffice,
        "owed_to_companies_cents": summary["owed_to_companies_cents"],
        "owed_by_companies_cents": summary["owed_by_companies_cents"],
        "overdue_settlements": summary["overdue_count"],
        "next_slots": next_slots,
    }
